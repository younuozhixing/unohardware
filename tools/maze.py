"""Close the last connections an autorouted board is left with, one at a time, by maze search.

Freerouting leaves a dense board a handful of connections short, a different handful on every run,
and more passes do not close them. Each is a pad or a track end with a legal path to the rest of its
net that the router's rip-up order never found. This module finds that path on the finished board:
a search over a 0.05 mm grid on every signal layer, with through vias and, where the board is
already built with them, blind vias, against the copper that is really there.

A connection is open between two pieces of one net, not between two points: the search starts from
all the copper already joined to one end and stops on any copper of the net that is not, so it
takes the shortest way between the two pieces wherever that is. A via the net already has is copper
like any other, on every layer it spans: a fine-pitch ball's only way off the top layer is its
fanout via, and no second via fits beside that one.

Where no path exists, the search can be told which of the other nets' copper may be moved (`rip`):
that copper is then not forbidden but dear, and the path found names the pieces it runs through.
The caller takes those away and routes their nets again.

Nothing found here is trusted. route.finish() adds one link, runs KiCad's rule check on the file and
keeps the link only if no rule is broken and the connection count went down; otherwise the board is
put back as it was.
"""
import heapq
import math

import numpy as np
import pcbnew

GRID = 0.05                 # mm
MARGIN = 0.01               # mm kept beyond the rule's clearance: a diagonal step can clip a corner
REACH = 3.0                 # mm searched around the two ends at first
WIDE = 60.0                 # mm: and then, which is the whole of any of these boards
VIA_COST = 30               # a via costs as much as this many grid steps of track
OWN_PAD_KEEP = 0.1          # mm between a via and a pad of its own net (other nets' pads: route.PAD_KEEP)
PLANE_COST = 4              # a step on a plane layer costs this many, where a caller allows tracks there at all
ESCAPE = 2.0                # mm: how far a straight exit from the far pad may run before it joins the grid
NODES = 1_500_000           # give up on a search that has expanded this many cells
SAMPLE = 0.1                # mm between the points of the net's own copper a path may start or end on
JOIN = 0.1                  # mm: a path joins such a point from a grid cell no further away than this
RIP_COST = 40               # a step through copper that may be moved costs this many: 2 mm of detour first
RIP_VIA = 200               # and a via where such copper is, on any of its layers
BUCKET = 0.5                # mm: cell of the index the exact tests look copper up in


def _bounds(shape):
    if shape[0] == "c":
        return (shape[1] - shape[3], shape[2] - shape[3]), (shape[1] + shape[3], shape[2] + shape[3])
    if shape[0] == "s":
        (ax, ay), (bx, by), hw = shape[1], shape[2], shape[3]
        return (min(ax, bx) - hw, min(ay, by) - hw), (max(ax, bx) + hw, max(ay, by) + hw)
    cx, cy, w, h = shape[1][:4]
    d = math.hypot(w, h) / 2
    return (cx - d, cy - d), (cx + d, cy + d)


def _mark(grid, x0, y0, shape, reach):
    """Set the cells of grid whose centre is nearer than `reach` to the edge of a copper shape
    ('c', x, y, r), ('s', a, b, half width) or ('r', (cx, cy, w, h, cos, sin))."""
    lo, hi = _bounds(shape)
    nx, ny = grid.shape
    i0, i1 = max(0, int((lo[0] - reach - x0) / GRID)), min(nx, int((hi[0] + reach - x0) / GRID) + 2)
    j0, j1 = max(0, int((lo[1] - reach - y0) / GRID)), min(ny, int((hi[1] + reach - y0) / GRID) + 2)
    if i0 >= i1 or j0 >= j1:
        return
    x = (x0 + GRID * np.arange(i0, i1))[:, None]
    y = (y0 + GRID * np.arange(j0, j1))[None, :]
    if shape[0] == "c":
        dist = np.hypot(x - shape[1], y - shape[2]) - shape[3]
    elif shape[0] == "s":
        (ax, ay), (bx, by), hw = shape[1], shape[2], shape[3]
        dx, dy = bx - ax, by - ay
        l2 = dx * dx + dy * dy
        t = np.zeros_like(x + y) if l2 == 0 else np.clip(((x - ax) * dx + (y - ay) * dy) / l2, 0.0, 1.0)
        dist = np.hypot(x - (ax + t * dx), y - (ay + t * dy)) - hw
    else:
        cx, cy, w, h, cos, sin = shape[1]
        qx = np.abs((x - cx) * cos + (y - cy) * sin) - w / 2
        qy = np.abs((y - cy) * cos - (x - cx) * sin) - h / 2
        dist = np.hypot(np.maximum(qx, 0), np.maximum(qy, 0))
    grid[i0:i1, j0:j1] |= dist < reach


class _Near:
    """Copper shapes per layer, looked up by place: the exact track test against the handful of
    shapes around a point instead of every shape in the search window."""

    def __init__(self, by_layer):
        self.cells = {}
        for layer, shapes in by_layer.items():
            for shape in shapes:
                lo, hi = _bounds(shape)
                for i in range(math.floor((lo[0] - BUCKET) / BUCKET), math.floor((hi[0] + BUCKET) / BUCKET) + 1):
                    for j in range(math.floor((lo[1] - BUCKET) / BUCKET), math.floor((hi[1] + BUCKET) / BUCKET) + 1):
                        self.cells.setdefault((layer, i, j), []).append(shape)

    def around(self, layer, p, q):
        """Every shape on layer within BUCKET of the segment p-q (and some further away)."""
        n = int(math.hypot(q[0] - p[0], q[1] - p[1]) / (BUCKET / 2)) + 1
        keys = {(layer, math.floor((p[0] + (q[0] - p[0]) * k / n) / BUCKET),
                 math.floor((p[1] + (q[1] - p[1]) * k / n) / BUCKET)) for k in range(n + 1)}
        if len(keys) == 1:
            return self.cells.get(keys.pop(), ())
        return list({id(s): s for key in keys for s in self.cells.get(key, ())}.values())


def _rule_areas(board):
    """Like route.keepouts(), with each area's copper layers: a connector's keep-out under its body is
    on its own side only, and a track on the other side or inside the board may pass beneath it."""
    out = []
    zones = list(board.Zones())
    for fp in board.GetFootprints():
        zones += list(fp.Zones())
    for z in zones:
        if z.GetIsRuleArea():
            box = z.GetBoundingBox()
            out.append(((box.GetLeft() / 1e6, box.GetTop() / 1e6, box.GetRight() / 1e6, box.GetBottom() / 1e6),
                        z.GetDoNotAllowVias(), z.GetDoNotAllowTracks(), set(z.GetLayerSet().CuStack())))
    return out


def _on(areas, layer):
    return [area[:3] for area in areas if layer in area[3]]


def _keepouts(grid, x0, y0, areas, kind, half):
    for (ax0, ay0, ax1, ay1), no_via, no_track in areas:
        if no_via if kind == "via" else no_track:
            _mark(grid, x0, y0, ("r", ((ax0 + ax1) / 2, (ay0 + ay1) / 2, ax1 - ax0, ay1 - ay0, 1.0, 0.0)), half)


def _points(item):
    """Where a path may join a piece of its own net: [(x, y)] along a track, the centre of a via, the
    centre of a pad and the rest of a long pad's centre line. Then its copper layers."""
    if isinstance(item, pcbnew.PAD):
        c, w, h = item.GetPosition(), item.GetSizeX() / 1e6, item.GetSizeY() / 1e6
        a = math.radians(item.GetOrientationDegrees())
        ux, uy = (math.cos(a), -math.sin(a)) if w >= h else (math.sin(a), math.cos(a))
        n = int((abs(w - h) / 2) / SAMPLE)
        return [(c.x / 1e6 + ux * k * SAMPLE, c.y / 1e6 + uy * k * SAMPLE) for k in range(-n, n + 1)], \
            list(item.GetLayerSet().CuStack())
    if item.Type() == pcbnew.PCB_VIA_T:
        c = item.GetPosition()
        return [(c.x / 1e6, c.y / 1e6)], list(item.GetLayerSet().CuStack())
    s, e = item.GetStart(), item.GetEnd()
    (ax, ay), (bx, by) = (s.x / 1e6, s.y / 1e6), (e.x / 1e6, e.y / 1e6)
    n = max(1, int(math.ceil(math.hypot(bx - ax, by - ay) / SAMPLE)))
    return [(ax + (bx - ax) * k / n, ay + (by - ay) * k / n) for k in range(n + 1)], [item.GetLayer()]


def _pieces(board, net, end):
    """The net's pads, vias and tracks in two lists: those joined by copper to `end`, and those of
    its other pieces that hold a pad or a filled plane. A piece that holds neither is a stub the
    router left behind: reaching it joins nothing, and the connection would still be open. Third,
    the filled planes the end is joined to already. (None, [], []) if nothing of the net is at `end`."""
    items = {}
    for f in board.GetFootprints():
        for p in f.Pads():
            if p.GetNetname() == net and p.GetNumber():
                items[p.m_Uuid.AsString()] = p
    for t in board.GetTracks():
        if t.GetNetname() == net and t.Type() in (pcbnew.PCB_VIA_T, pcbnew.PCB_TRACE_T):
            items[t.m_Uuid.AsString()] = t
    seed = None
    for item in items.values():
        pts, layers = _points(item)
        if isinstance(item, pcbnew.PCB_TRACK) and item.Type() == pcbnew.PCB_TRACE_T:
            pts = [pts[0], pts[-1]]
        elif isinstance(item, pcbnew.PAD):
            pts = [(item.GetPosition().x / 1e6, item.GetPosition().y / 1e6)]
        if set(layers) & set(end[2]) and any(math.hypot(x - end[0], y - end[1]) < 2e-3 for x, y in pts):
            seed = item
            break
    if seed is None:
        return None, [], []
    board.BuildConnectivity()
    conn = board.GetConnectivity()
    joined = list(conn.GetConnectedItems(seed))
    mine = {c.m_Uuid.AsString() for c in joined} | {seed.m_Uuid.AsString()}
    worth = {}
    for uuid, item in items.items():
        if uuid not in mine and uuid not in worth:
            cluster = list(conn.GetConnectedItems(item)) + [item]
            held = any(isinstance(c, (pcbnew.PAD, pcbnew.ZONE)) for c in cluster)
            worth.update({c.m_Uuid.AsString(): held for c in cluster})
    return ([item for uuid, item in items.items() if uuid in mine],
            [item for uuid, item in items.items() if uuid not in mine and worth[uuid]],
            [c.m_Uuid.AsString() for c in joined if isinstance(c, pcbnew.ZONE)])


def _soft(board, net, box, rip):
    """Other nets' tracks and vias in box that the caller allows to be moved: {layer: [shape]},
    {id(shape): item} and the vias' centres as (x, y, item)."""
    x0, y0, x1, y1 = box
    inside = lambda x, y: x0 - 0.5 <= x <= x1 + 0.5 and y0 - 0.5 <= y <= y1 + 0.5
    shapes, items, centres = {}, {}, []
    for t in board.GetTracks():
        if t.GetNetname() == net or not rip(t):
            continue
        if t.Type() == pcbnew.PCB_VIA_T:
            c = t.GetPosition()
            if inside(c.x / 1e6, c.y / 1e6):
                centres.append((c.x / 1e6, c.y / 1e6, t))
                for layer in t.GetLayerSet().CuStack():
                    shape = ("c", c.x / 1e6, c.y / 1e6, t.GetFrontWidth() / 2e6)
                    shapes.setdefault(layer, []).append(shape)
                    items[id(shape)] = t
        elif t.Type() == pcbnew.PCB_TRACE_T:
            s, e = t.GetStart(), t.GetEnd()
            a, b = (s.x / 1e6, s.y / 1e6), (e.x / 1e6, e.y / 1e6)
            if inside(*a) or inside(*b) or inside((a[0] + b[0]) / 2, (a[1] + b[1]) / 2):
                shape = ("s", a, b, t.GetWidth() / 2e6)
                shapes.setdefault(t.GetLayer(), []).append(shape)
                items[id(shape)] = t
    return shapes, items, centres


def _width(width, layer=None):
    """A path's width on a layer. `width` is one number, or {layer id: mm} for a net whose impedance
    needs another width on each layer; a layer it does not name (a plane) takes the narrowest, and
    with no layer asked for the answer is the widest."""
    if not isinstance(width, dict):
        return width
    return max(width.values()) if layer is None else width.get(layer, min(width.values()))


def find(board, net, a, b, width, rules, plane_layers, helpers, margin=MARGIN, stats=None,
         blind=(), rip=None, ripped=None, reach=REACH, nodes=NODES, plane_stub=0.0):
    """A path for `net` that joins the copper at end a to the rest of the net, each end (x, y,
    [layer ids]) in mm, as a list of (x, y, layer) points with a via wherever the layer changes; None
    if the search finds none. The path starts on the piece of the net that a belongs to and ends on
    any other piece, b first of all. `helpers` is tools/route.py: its copper model and its exact
    track test are reused.

    `blind` is the span of the board's blind vias, as layer ids: a layer change inside the span is
    made with one, which needs room on those layers only. `rip(item)` says which tracks and vias of
    other nets may be moved; the ones the path runs through are appended to `ripped`. `reach` is
    how far around the two ends the search looks, in mm, and `nodes` how many cells it may expand.

    A plane layer carries no track: a path may pass through it in a via, or end in it on the plane of
    its own net, and nothing else. `plane_stub` (mm) lifts that within that distance of the two ends
    only, for the stub that gets a boxed-in pad to where a via fits; a step there costs PLANE_COST."""
    edges = helpers.board_edges(board)
    widest = _width(width)
    x0 = max(edges[0] + helpers.EDGE_TRACK + widest / 2, min(a[0], b[0]) - reach)
    y0 = max(edges[1] + helpers.EDGE_TRACK + widest / 2, min(a[1], b[1]) - reach)
    x1 = min(edges[2] - helpers.EDGE_TRACK - widest / 2, max(a[0], b[0]) + reach)
    y1 = min(edges[3] - helpers.EDGE_TRACK - widest / 2, max(a[1], b[1]) + reach)
    # the grid passes exactly through end a, so a track leaves a fine-pitch pad on its centre line
    x0 = a[0] - GRID * math.floor((a[0] - x0) / GRID)
    y0 = a[1] - GRID * math.floor((a[1] - y0) / GRID)
    nx, ny = int((x1 - x0) / GRID) + 1, int((y1 - y0) / GRID) + 1
    if nx < 2 or ny < 2:
        return None
    layers = list(board.GetEnabledLayers().CuStack())
    box = (x0 - 1, y0 - 1, x1 + 1, y1 + 1)
    movable = (lambda t: t.GetNetname() != net and rip(t)) if rip else None
    copper = helpers._copper(board, net, box, rules, skip=movable)
    foreign, _, vias = copper
    soft, soft_item, soft_vias = _soft(board, net, box, rip) if rip else ({}, {}, [])
    areas = _rule_areas(board)
    span = [layer for layer in layers if layer in blind]
    pads = []                                             # (shape, its copper layers, of this net)
    for f in board.GetFootprints():
        for p in f.Pads():
            c, size = p.GetPosition(), max(p.GetSizeX(), p.GetSizeY()) / 1e6
            if p.GetNumber() and box[0] - size <= c.x / 1e6 <= box[2] + size and box[1] - size <= c.y / 1e6 <= box[3] + size:
                pads.append((helpers._pad_shape(p), set(p.GetLayerSet().CuStack()), p.GetNetname() == net))

    near_track = {layer: _width(width, layer) / 2 + rules.clear + margin for layer in layers}
    keep = max(rules.via_d / 2 + rules.clear, rules.via_drill / 2 + rules.hole_clear) + margin
    xs, ys = x0 + GRID * np.arange(nx), y0 + GRID * np.arange(ny)

    def new():
        return np.zeros((nx, ny), dtype=bool)

    def via_grids(shapes, centres, fixed):
        """Where a via may not stand: (blind, through). A blind via meets only the layers of its
        span; a through via meets every layer, planes included."""
        top, rest = new(), new()
        for layer in layers:
            for shape in shapes.get(layer, []):
                _mark(top if layer in span else rest, x0, y0, shape, keep)
        for vx, vy in centres:                            # two drills, whatever their nets and spans
            _mark(top, x0, y0, ("c", vx, vy, 0.0), rules.hole_to_hole + margin)
        if fixed:
            for shape, on, own in pads:                   # no via in a pad, whatever its net
                _mark(top if on & set(span) else rest, x0, y0, shape,
                      rules.via_d / 2 + (OWN_PAD_KEEP if own else helpers.PAD_KEEP))
            _keepouts(top, x0, y0, [ar[:3] for ar in areas if ar[3] & set(span)], "via", rules.via_d / 2)
            _keepouts(rest, x0, y0, [ar[:3] for ar in areas if not ar[3] & set(span)], "via", rules.via_d / 2)
            top[(xs < edges[0] + helpers.EDGE_KEEP) | (xs > edges[2] - helpers.EDGE_KEEP), :] = True
            top[:, (ys < edges[1] + helpers.EDGE_KEEP) | (ys > edges[3] - helpers.EDGE_KEEP)] = True
        return top.tobytes(), (top | rest).tobytes()

    block, hard, dear = {}, [], []
    for layer in layers:
        grid = new()
        for shape in foreign.get(layer, []):
            _mark(grid, x0, y0, shape, near_track[layer])
        # A diagonal step between two cells that both clear a keep-out's corner sags towards it by
        # up to half the step; against copper MARGIN covers that, here the track's own half-width
        # is all there is, and KiCad forbids a track that so much as touches the area.
        _keepouts(grid, x0, y0, _on(areas, layer), "track", math.hypot(_width(width, layer) / 2, GRID * 0.7072) + margin)
        block[layer] = grid
        hard.append(grid.tobytes())
        grid = new()
        for shape in soft.get(layer, []):
            _mark(grid, x0, y0, shape, near_track[layer])
        dear.append(grid.tobytes() if rip else None)
    no_blind, no_via = via_grids(foreign, vias, True)
    dear_blind, dear_via = via_grids(soft, [v[:2] for v in soft_vias], False) if rip else (None, None)

    def cell(x, y):
        return int(round((x - x0) / GRID)), int(round((y - y0) / GRID))

    def at(i, j):
        return round(x0 + i * GRID, 4), round(y0 + j * GRID, 4)

    index = {layer: n for n, layer in enumerate(layers)}
    near = _Near(foreign)
    exact = {layer: rules._replace(track_w=_width(width, layer), clear=rules.clear + margin / 2) for layer in layers}
    on_layer = {layer: _on(areas, layer) for layer in layers}

    def fits(p, q, layer):
        return helpers.track_fits(p, q, layer, ({layer: near.around(layer, p, q)},), exact[layer], on_layer[layer])

    def attach(p, layer, into):
        """The free cells within JOIN of point p of the net's copper, each with p as its exact end:
        that copper is rarely on the grid, and between two neighbours at the rule's clearance its
        own centre line is the only place a track fits."""
        i0, j0 = cell(*p)
        n = int(JOIN / GRID)
        for i in range(max(0, i0 - n), min(nx, i0 + n + 1)):
            for j in range(max(0, j0 - n), min(ny, j0 + n + 1)):
                c = at(i, j)
                d = math.hypot(c[0] - p[0], c[1] - p[1])
                key = (index[layer], i, j)
                if d > JOIN + 1e-9 or hard[index[layer]][i * ny + j] or (key in into and into[key][1] <= d):
                    continue
                if fits(p, c, layer):
                    into[key] = (p, d)

    def inside(p):
        return x0 <= p[0] <= x0 + (nx - 1) * GRID and y0 <= p[1] <= y0 + (ny - 1) * GRID

    starts, goals = {}, {}
    si, sj = cell(a[0], a[1])
    for layer in a[2]:                                    # end a itself, whatever stands around it
        if layer in index and 0 <= si < nx and 0 <= sj < ny:
            starts[(index[layer], si, sj)] = ((a[0], a[1]), 0.0)
    mine, others, on_plane = _pieces(board, net, a)
    # A plane of the net is the rest of the net wherever its copper is: a path may end on any cell of
    # the plane's layer that the fill covers, which is what a stitching via does, at the end of a
    # track where no via fits beside the pad itself.
    fills = {}
    for zone in board.Zones():
        if not zone.GetIsRuleArea() and zone.GetNetname() == net and zone.m_Uuid.AsString() not in on_plane:
            fills.update({index[layer]: zone for layer in zone.GetLayerSet().CuStack() if layer in index})
    for group, into in ((mine or [], starts), (others, goals)):
        for item in group:
            pts, on = _points(item)
            for layer in on:
                if layer in index:
                    for p in pts:
                        if inside(p):
                            attach(p, layer, into)
    # End b is not on the grid, and between two pins of a 0.5 mm package a track 0.02 mm off the
    # centre line is already too close. So b is left by an exact straight exit, tested as a real
    # track, and the search may end on any cell such an exit reaches.
    for layer in b[2]:
        if layer not in index:
            continue
        for k in range(16):
            ux, uy = math.cos(k * math.pi / 8), math.sin(k * math.pi / 8)
            d = 0.0
            while d <= ESCAPE:
                p = (b[0] + ux * d, b[1] + uy * d)
                i, j = cell(*p)
                if not (0 <= i < nx and 0 <= j < ny):
                    break
                if d and not fits((b[0], b[1]), p, layer):
                    break
                key = (index[layer], i, j)
                if not hard[index[layer]][i * ny + j] and key not in goals and fits(p, at(i, j), layer):
                    goals[key] = (p, d)
                    if d:
                        goals[key] = (p, d, (b[0], b[1]))
                d += GRID
    if not goals and not fills:
        if stats is not None:
            stats.update(goals=0)
        return None
    if fills:                                             # a plane can be met anywhere
        gi0, gi1, gj0, gj1 = 0, nx, 0, ny
    else:
        gi0, gi1 = min(k[1] for k in goals), max(k[1] for k in goals)
        gj0, gj1 = min(k[2] for k in goals), max(k[2] for k in goals)

    def ahead(i, j):                                      # never more than the way to the nearest goal
        di, dj = max(gi0 - i, i - gi1, 0), max(gj0 - j, j - gj1, 0)
        return max(di, dj) + 0.4142 * min(di, dj)

    # A node is one integer, (layer * nx + i) * ny + j, and the best cost so far a flat list: the
    # search looks at every cell of the board before it says there is no path.
    size, count = nx * ny, len(layers)
    first = {(li * nx + i) * ny + j: v for (li, i, j), v in starts.items()}
    last = {(li * nx + i) * ny + j: v for (li, i, j), v in goals.items()}
    best, came, heap, seen = [1e18] * (count * size), {}, [], 0
    for node in first:
        best[node] = 0.0
        heapq.heappush(heap, (ahead(node % size // ny, node % ny), 0.0, node))
    steps = [(di, dj, c, di * ny + dj) for di, dj, c in
             ((1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0),
              (1, 1, 1.4142), (1, -1, 1.4142), (-1, 1, 1.4142), (-1, -1, 1.4142))]
    price = [PLANE_COST if layer in plane_layers else 1 for layer in layers]
    no_track = [layer in plane_layers for layer in layers]
    stub = None
    if plane_stub > 0:
        grid = new()
        for end in (a, b):
            _mark(grid, x0, y0, ("c", end[0], end[1], 0.0), plane_stub)
        stub = grid.tobytes()
    in_span = [layer in span for layer in layers]
    push, pop = heapq.heappush, heapq.heappop
    end = None
    while heap:
        _, cost, node = pop(heap)
        if cost > best[node]:
            continue
        if node in last:
            end = node
            break
        seen += 1
        if seen > nodes:
            break
        li, k = divmod(node, size)
        i, j = divmod(k, ny)
        if li in fills and node not in first and fills[li].HitTestFilledArea(
                layers[li], pcbnew.VECTOR2I(pcbnew.FromMM(x0 + i * GRID), pcbnew.FromMM(y0 + j * GRID))):
            end = node
            break
        wall, toll, unit, base = hard[li], dear[li], price[li], li * size
        near_end = stub if no_track[li] else None
        for di, dj, c, dk in (() if no_track[li] and stub is None else steps):
            p, q = i + di, j + dj
            if 0 <= p < nx and 0 <= q < ny and not wall[k + dk] and (near_end is None or near_end[k + dk]):
                total = cost + c * unit + (RIP_COST if toll and toll[k + dk] else 0)
                nxt = base + k + dk
                if total < best[nxt]:
                    best[nxt] = total
                    came[nxt] = node
                    push(heap, (total + ahead(p, q), total, nxt))
        if no_blind[k]:                                   # where no blind via fits, no through via does
            continue
        here = ahead(i, j)
        for lo in range(count):
            if lo == li or hard[lo][k]:
                continue
            short = in_span[li] and in_span[lo]
            if not short and no_via[k]:
                continue
            total = cost + VIA_COST
            if rip:
                total += (RIP_COST if dear[lo][k] else 0) + (RIP_VIA if (dear_blind if short else dear_via)[k] else 0)
            nxt = lo * size + k
            if total < best[nxt]:
                best[nxt] = total
                came[nxt] = node
                push(heap, (total + here, total, nxt))
    if stats is not None:
        stats.update(expanded=seen, goals=len(goals), reached=len(came) + len(first))
    if end is None:
        return None

    def point(node):
        return at(node % size // ny, node % ny) + (layers[node // size],)

    layer = layers[end // size]
    path = []
    if end in last:
        path = [last[end][2] + (layer,)] if len(last[end]) > 2 else []
        path.append(last[end][0] + (layer,))
    node = end
    while node is not None:
        path.append(point(node))
        origin, node = node, came.get(node)
    path.append(first[origin][0] + (layers[origin // size],))
    path.reverse()
    path = [p for n, p in enumerate(path) if n == 0 or p != path[n - 1]]
    if rip and ripped is not None:
        ripped += _through(path, soft, soft_item, soft_vias, span, layers, exact, keep, rules, helpers)
    return path


def _through(path, soft, soft_item, soft_vias, span, layers, exact, keep, rules, helpers):
    """The movable tracks and vias a path runs through or too close to."""
    near, hit = _Near(soft), {}
    for p, q in zip(path, path[1:]):
        if p[2] == q[2]:
            for shape in near.around(p[2], p, q):
                if id(shape) not in hit and not helpers.track_fits(p[:2], q[:2], p[2], ({p[2]: [shape]},), exact[p[2]]):
                    hit[id(shape)] = soft_item[id(shape)]
            continue
        for layer in (span if p[2] in span and q[2] in span else layers):
            for shape in near.around(layer, p, p):
                if helpers._dist(shape, p[:2]) < keep:
                    hit[id(shape)] = soft_item[id(shape)]
        for vx, vy, item in soft_vias:
            if math.hypot(vx - p[0], vy - p[1]) < rules.hole_to_hole + MARGIN:
                hit[id(item)] = item
    return list({item.m_Uuid.AsString(): item for item in hit.values()}.values())


def draw(board, net, path, width, rules, helpers, blind=()):
    """Add the path's tracks and vias to the board, merging straight runs into one segment. A layer
    change inside the span `blind` becomes a blind via over that whole span, as find() assumed.
    `width` is find()'s: one number, or a width per layer."""
    info = board.FindNet(net)
    span = [layer for layer in board.GetEnabledLayers().CuStack() if layer in blind]
    have = [(t.GetPosition().x / 1e6, t.GetPosition().y / 1e6) for t in board.GetTracks()
            if t.Type() == pcbnew.PCB_VIA_T and t.GetNetname() == net]
    run = path[0]
    for prev, here, nxt in zip(path, path[1:], path[2:] + [None]):
        if here[2] != prev[2]:                       # a layer change at one point: a via, no copper to draw
            if not any(math.hypot(here[0] - x, here[1] - y) < 1e-3 for x, y in have):   # not on one it has
                via = helpers._add_via(board, info, here[0], here[1], rules)
                if here[2] in span and prev[2] in span:
                    via.SetViaType(pcbnew.VIATYPE_BLIND)
                    via.SetLayerPair(span[0], span[-1])
            run = here
            continue
        straight = nxt is not None and nxt[2] == here[2] and abs(
            (here[0] - run[0]) * (nxt[1] - run[1]) - (here[1] - run[1]) * (nxt[0] - run[0])) < 1e-7
        if not straight:
            if math.hypot(here[0] - run[0], here[1] - run[1]) > 1e-6:
                helpers._add_track(board, info, here[2], run[:2], here[:2], rules._replace(track_w=_width(width, here[2])))
            run = here


PAIR_OUT = (0.5, 1.6)       # mm from the middle of a pair's two pads to where its coupled run may begin: the breakout
PAIR_VIA = 60               # a pair's layer change costs this many grid steps: two vias, and a break in the coupling
PAIR_ASIDE = 0.15           # mm to either side of straight out that a breakout between fine-pitch pins may end


def find_pair(board, nets, a, b, width, gap, rules, plane_layers, helpers, reach=4.0, margin=MARGIN, nodes=NODES, stats=None,
              layer_cost=None, blind=(), straight=(None, None)):
    """The centre line of a differential pair routed as one: a path for a single track as wide as the
    two sides and the gap between them, from the breakout of one end to the breakout of the other.
    `nets` are the two sides, a and b the middle of their two pads at each end as (x, y, layer id),
    `width` a side's width (one number or {layer: mm}) and `gap` the copper between the sides. The
    path starts and ends PAIR_OUT from a and b on their layers, runs on signal layers only, and
    changes layer only where two vias fit side by side. [(x, y, layer)] or None. split_pair() makes
    the two tracks of it; the pads are joined to their ends by the ordinary search.
    `layer_cost` ({layer id: factor of 1 or more}) makes a step on a layer cost that many: a layer
    with no ground plane beside it is then left as soon as two vias fit. `blind` is the span of the
    board's blind vias, as layer ids: a change between two layers of the span needs room on those
    layers only (pair_changes() gives the layers of each change, for the caller to draw it so).
    `straight` gives, for end a and end b, the unit vector from one of its two pads to the other, or
    None: the coupled run then begins straight out from between the two pads, within PAIR_ASIDE, and
    not under the neighbouring pins of the same row, whose own breakouts need that room."""
    edges = helpers.board_edges(board)
    every = list(board.GetEnabledLayers().CuStack())
    layers = [layer for layer in every if layer not in plane_layers]
    if a[2] not in layers or b[2] not in layers:
        return None
    # At a 45 degree corner of the centre line the outer side stands 1 / cos(22.5 deg) of its offset away
    # (split_pair mitres it): 0.011 mm more on the 4-layer card, which was the whole of MARGIN (25 Nov).
    wide = {layer: 2 * _width(width, layer) + gap + 0.0824 * (_width(width, layer) + gap) for layer in layers}
    rim = helpers.EDGE_TRACK + max(wide.values()) / 2
    x0, y0 = max(edges[0] + rim, min(a[0], b[0]) - reach), max(edges[1] + rim, min(a[1], b[1]) - reach)
    x1, y1 = min(edges[2] - rim, max(a[0], b[0]) + reach), min(edges[3] - rim, max(a[1], b[1]) + reach)
    nx, ny = int((x1 - x0) / GRID) + 1, int((y1 - y0) / GRID) + 1
    if nx < 2 or ny < 2:
        return None
    box = (x0 - 1, y0 - 1, x1 + 1, y1 + 1)
    one, two = helpers._copper(board, nets[0], box, rules), helpers._copper(board, nets[1], box, rules)
    foreign = {layer: list(set(one[0].get(layer, [])) & set(two[0].get(layer, []))) for layer in every}   # neither side's
    areas = _rule_areas(board)
    pitch = pair_pitch(rules)
    hard = []
    for layer in layers:
        grid = np.zeros((nx, ny), dtype=bool)
        for shape in foreign[layer]:
            _mark(grid, x0, y0, shape, wide[layer] / 2 + rules.clear + margin)
        _keepouts(grid, x0, y0, _on(areas, layer), "track", math.hypot(wide[layer] / 2, GRID * 0.7072) + margin)
        hard.append(grid)
    # For the pair of vias, either way round its middle: what a blind pair meets (the layers of the
    # span, and every other drill) and what only a through pair meets as well.
    span = {layer for layer in every if layer in blind}
    no_blind, rest = np.zeros((nx, ny), dtype=bool), np.zeros((nx, ny), dtype=bool)
    keep = pitch / 2 + max(rules.via_d / 2 + rules.clear, rules.via_drill / 2 + rules.hole_clear) + margin
    for layer in every:
        for shape in foreign[layer]:
            _mark(no_blind if layer in span else rest, x0, y0, shape, keep)
    for vx, vy in one[2]:
        _mark(no_blind, x0, y0, ("c", vx, vy, 0.0), pitch / 2 + rules.hole_to_hole + margin)
    for f in board.GetFootprints():                        # no via in a pad, whatever its net
        for p in f.Pads():
            c, big = p.GetPosition(), max(p.GetSizeX(), p.GetSizeY()) / 1e6
            if p.GetNumber() and box[0] - big <= c.x / 1e6 <= box[2] + big and box[1] - big <= c.y / 1e6 <= box[3] + big:
                _mark(no_blind if span & set(p.GetLayerSet().CuStack()) else rest, x0, y0, helpers._pad_shape(p),
                      pitch / 2 + rules.via_d / 2 + helpers.PAD_KEEP)
    _keepouts(no_blind, x0, y0, [ar[:3] for ar in areas if ar[3] & span], "via", pitch / 2 + rules.via_d / 2)
    _keepouts(rest, x0, y0, [ar[:3] for ar in areas if not ar[3] & span], "via", pitch / 2 + rules.via_d / 2)
    xs, ys = x0 + GRID * np.arange(nx), y0 + GRID * np.arange(ny)
    away = helpers.EDGE_KEEP + pitch / 2
    no_blind[(xs < edges[0] + away) | (xs > edges[2] - away), :] = True
    no_blind[:, (ys < edges[1] + away) | (ys > edges[3] - away)] = True
    no_via = no_blind | rest

    def ring(end, along):
        d = np.hypot(xs[:, None] - end[0], ys[None, :] - end[1])
        li = layers.index(end[2])
        ok = (d >= PAIR_OUT[0]) & (d <= PAIR_OUT[1]) & ~hard[li]
        if along is not None:
            ok &= np.abs((xs[:, None] - end[0]) * along[0] + (ys[None, :] - end[1]) * along[1]) <= PAIR_ASIDE
        return li, np.argwhere(ok)

    size = nx * ny
    la, cells = ring(a, straight[0])
    lb, goal = ring(b, straight[1])
    last = {(lb * nx + int(i)) * ny + int(j) for i, j in goal}
    if stats is not None:
        stats.update(starts=len(cells), goals=len(last), vias=int((~no_via).sum()))
    if not len(cells) or not last:
        return None
    bi, bj, slack = (b[0] - x0) / GRID, (b[1] - y0) / GRID, PAIR_OUT[1] / GRID

    def ahead(i, j):
        di, dj = abs(i - bi), abs(j - bj)
        return max(0.0, max(di, dj) + 0.4142 * min(di, dj) - slack)

    walls, vias, blinds = [g.tobytes() for g in hard], no_via.tobytes(), no_blind.tobytes()
    inner = [layer in span for layer in layers]
    dear = [max(1.0, (layer_cost or {}).get(layer, 1.0)) for layer in layers]
    best, came, heap, seen, end = {}, {}, [], 0, None
    for i, j in cells:
        node = (la * nx + int(i)) * ny + int(j)
        best[node] = 0.0
        heapq.heappush(heap, (ahead(i, j), 0.0, node))
    steps = [(di, dj, c, di * ny + dj) for di, dj, c in
             ((1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0),
              (1, 1, 1.4142), (1, -1, 1.4142), (-1, 1, 1.4142), (-1, -1, 1.4142))]
    while heap:
        _, cost, node = heapq.heappop(heap)
        if cost > best.get(node, 1e18):
            continue
        if node in last:
            end = node
            break
        seen += 1
        if seen > nodes:
            break
        li, k = divmod(node, size)
        i, j = divmod(k, ny)
        wall = walls[li]
        hops = [(i + di, j + dj, cost + c * dear[li], li * size + k + dk) for di, dj, c, dk in steps
                if 0 <= i + di < nx and 0 <= j + dj < ny and not wall[k + dk]]
        if not vias[k]:
            hops += [(i, j, cost + PAIR_VIA, lo * size + k) for lo in range(len(layers)) if lo != li and not walls[lo][k]]
        elif inner[li] and not blinds[k]:
            hops += [(i, j, cost + PAIR_VIA, lo * size + k) for lo in range(len(layers))
                     if lo != li and inner[lo] and not walls[lo][k]]
        for p, q, total, nxt in hops:
            if total < best.get(nxt, 1e18):
                best[nxt] = total
                came[nxt] = node
                heapq.heappush(heap, (total + ahead(p, q), total, nxt))
    if stats is not None:
        stats.update(expanded=seen)
    if end is None:
        return None
    path, node = [], end
    while node is not None:
        li, k = divmod(node, size)
        path.append((round(x0 + (k // ny) * GRID, 4), round(y0 + (k % ny) * GRID, 4), layers[li]))
        node = came.get(node)
    return path[::-1]


def pair_pitch(rules):
    """Centre to centre of the two vias of a pair's layer change: their lands a clearance apart, and
    their drills at least 0.21 mm apart edge to edge (嘉立创's hole spacing is 0.20 mm; at 0.345 mm
    with 0.15 mm drills it was 0.195 mm, and every coupled camera pair of the capture board broke it)."""
    return max(rules.via_d + rules.clear + 2 * MARGIN, rules.via_drill + 0.21)


def _offset(pts, d):
    """The polyline pts moved d to the left of its direction of travel, its corners mitred."""
    dirs = []
    for p, q in zip(pts, pts[1:]):
        n = math.hypot(q[0] - p[0], q[1] - p[1])
        dirs.append(((q[0] - p[0]) / n, (q[1] - p[1]) / n))
    out = []
    for i, p in enumerate(pts):
        before, after = dirs[max(i - 1, 0)], dirs[min(i, len(dirs) - 1)]
        mx, my = -(before[1] + after[1]), before[0] + after[0]
        n = math.hypot(mx, my)
        mx, my = (mx / n, my / n) if n > 1e-9 else (-before[1], before[0])
        k = 1 / max(mx * -before[1] + my * before[0], 0.5)
        out.append((p[0] + mx * d * k, p[1] + my * d * k))
    return out, dirs


def _pair_lines(path):
    """A centre line as [(layer, [points])], one entry per layer it runs on, straight runs as one
    segment each, and the layers it starts and ends on. A layer it only touches in one point has no
    run: between two runs it is left out, and at either end it is a layer change right where the
    centre line begins or stops (its breakout ring reached on another layer than the pads')."""
    runs = []
    for x, y, layer in path:
        if runs and runs[-1][0] == layer:
            if (x, y) != runs[-1][1][-1]:
                runs[-1][1].append((x, y))
        else:
            runs.append((layer, [(x, y)]))
    lines = []
    for layer, pts in runs:
        keep = [pts[0]]
        for p, q in zip(pts[1:], pts[2:] + [None]):
            o = keep[-1]
            if q is None or abs((p[0] - o[0]) * (q[1] - o[1]) - (p[1] - o[1]) * (q[0] - o[0])) > 1e-7:
                keep.append(p)
        lines.append((layer, keep))
    return [(layer, pts) for layer, pts in lines if len(pts) > 1], runs[0][0], runs[-1][0]


def pair_changes(path):
    """The layers each via of split_pair() joins, in the order of its vias: [(from layer, to layer)]."""
    lines, head, tail = _pair_lines(path)
    on = [layer for layer, _ in lines]
    on = ([head] if on and head != on[0] else []) + on + ([tail] if on and tail != on[-1] else [])
    return list(zip(on, on[1:]))


def split_pair(path, width, gap, pitch):
    """The two sides of a pair from its centre line (find_pair): for the side to the left of the
    direction of travel and then the one to the right, the tracks as (layer, p, q, width), the vias
    as (x, y) and the two ends as (x, y, layer). Where the centre line changes layer each side gets
    its own via, `pitch` apart across the line, and a short piece out to it on both layers; where it
    changes layer at its very first or last point, the vias are that end of the two sides. None for a
    centre line with no run in it."""
    lines, head, tail = _pair_lines(path)
    if not lines:
        return None                                      # the two breakouts meet: nothing to run side by side
    sides = []
    for sign in (1, -1):
        tracks, vias, at = [], [], None

        def beside(c, d):                                # this side's via where the centre line changes layer at c, heading d
            return (c[0] - d[1] * sign * pitch / 2, c[1] + d[0] * sign * pitch / 2)

        for n, (layer, pts) in enumerate(lines):
            w = _width(width, layer)
            off, dirs = _offset(pts, sign * (w + gap) / 2)
            if n == 0:
                first = off[0] + (layer,)
                if head != layer:                        # the line begins with a layer change
                    at = beside(pts[0], dirs[0])
                    vias.append(at)
                    first = at + (head,)
            if at is not None:                           # from this side's via onto the new layer
                tracks.append((layer, at, off[0], w))
            tracks += [(layer, p, q, w) for p, q in zip(off, off[1:])]
            last = off[-1] + (layer,)
            if n < len(lines) - 1 or tail != layer:
                at = beside(pts[-1], dirs[-1])
                tracks.append((layer, off[-1], at, w))
                vias.append(at)
                if n == len(lines) - 1:                  # the line stops with a layer change
                    last = at + (tail,)
        sides.append((tracks, vias, (first, last)))
    return sides


def ends(board, item_uuids):
    """The two ends of an open connection as (x, y, [layers]), from the rule check's item ids."""
    by_id = {}
    for t in board.GetTracks():
        by_id[t.m_Uuid.AsString()] = t
    for f in board.GetFootprints():
        for p in f.Pads():
            by_id[p.m_Uuid.AsString()] = p
    out = []
    for uuid in item_uuids:
        item = by_id.get(uuid)
        if item is None:
            return None
        if isinstance(item, pcbnew.PAD) or item.Type() == pcbnew.PCB_VIA_T:
            c = item.GetPosition()
            layers = list(item.GetLayerSet().CuStack())      # a pad's layers, or a via's span
        else:
            c, layers = item.GetStart(), [item.GetLayer()]
        out.append((c.x / 1e6, c.y / 1e6, layers))
    return out
