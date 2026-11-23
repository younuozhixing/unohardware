"""Close the last connections an autorouted board is left with, one at a time, by maze search.

Freerouting leaves a dense board a handful of connections short, a different handful on every run,
and more passes do not close them. Each is a pad or a track end with a legal path to the rest of its
net that the router's rip-up order never found. This module finds that path on the finished board:
an A* search over a 0.05 mm grid on every signal layer, with through vias, against the copper that
is really there. A via the net already has is a way between its layers too: a fine-pitch ball's only
way off the top layer is its fanout via, and no second via fits beside that one.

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
REACH = 3.0                 # mm searched around the two ends
VIA_COST = 30               # a via costs as much as this many grid steps of track
OWN_PAD_KEEP = 0.1          # mm between a via and a pad of its own net (other nets' pads: route.PAD_KEEP)
PLANE_COST = 4              # a step on a plane layer costs this many: it cuts the plane, so only where it must
ESCAPE = 2.0                # mm: how far a straight exit from the far pad may run before it joins the grid
NODES = 1_500_000           # give up on a search that has expanded this many cells


def _mark(grid, x0, y0, shape, reach):
    """Set the cells of grid whose centre is nearer than `reach` to the edge of a copper shape
    ('c', x, y, r), ('s', a, b, half width) or ('r', (cx, cy, w, h, cos, sin))."""
    if shape[0] == "c":
        lo, hi = (shape[1] - shape[3], shape[2] - shape[3]), (shape[1] + shape[3], shape[2] + shape[3])
    elif shape[0] == "s":
        (ax, ay), (bx, by), hw = shape[1], shape[2], shape[3]
        lo, hi = (min(ax, bx) - hw, min(ay, by) - hw), (max(ax, bx) + hw, max(ay, by) + hw)
    else:
        cx, cy, w, h = shape[1][:4]
        d = math.hypot(w, h) / 2
        lo, hi = (cx - d, cy - d), (cx + d, cy + d)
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


def find(board, net, a, b, width, rules, plane_layers, helpers, margin=MARGIN, stats=None):
    """A path for `net` from end a to end b, each (x, y, [layer ids]) in mm, as a list of
    (x, y, layer) points with a via wherever the layer changes; None if the search finds none.
    `helpers` is tools/route.py: its copper model and its exact track test are reused."""
    edges = helpers.board_edges(board)
    x0 = max(edges[0] + helpers.EDGE_TRACK + width / 2, min(a[0], b[0]) - REACH)
    y0 = max(edges[1] + helpers.EDGE_TRACK + width / 2, min(a[1], b[1]) - REACH)
    x1 = min(edges[2] - helpers.EDGE_TRACK - width / 2, max(a[0], b[0]) + REACH)
    y1 = min(edges[3] - helpers.EDGE_TRACK - width / 2, max(a[1], b[1]) + REACH)
    # the grid passes exactly through end a, so a track leaves a fine-pitch pad on its centre line
    x0 = a[0] - GRID * math.floor((a[0] - x0) / GRID)
    y0 = a[1] - GRID * math.floor((a[1] - y0) / GRID)
    nx, ny = int((x1 - x0) / GRID) + 1, int((y1 - y0) / GRID) + 1
    if nx < 2 or ny < 2:
        return None
    # Plane layers are searched too, at a price: the autorouter already runs short tracks on them,
    # and a connection it left open can end on one.
    layers = list(board.GetEnabledLayers().CuStack())
    copper = helpers._copper(board, net, (x0 - 1, y0 - 1, x1 + 1, y1 + 1), rules)
    foreign, pads, vias = copper
    areas = _rule_areas(board)

    block = {}
    for layer in layers:
        grid = np.zeros((nx, ny), dtype=bool)
        for shape in foreign.get(layer, []):
            _mark(grid, x0, y0, shape, width / 2 + rules.clear + margin)
        _keepouts(grid, x0, y0, _on(areas, layer), "track", width / 2)
        block[layer] = grid
    no_via = np.zeros((nx, ny), dtype=bool)
    keep = max(rules.via_d / 2 + rules.clear, rules.via_drill / 2 + rules.hole_clear) + margin
    for shapes in foreign.values():                       # a through via meets every layer, planes included
        for shape in shapes:
            _mark(no_via, x0, y0, shape, keep)
    theirs = {id(shape) for shapes in foreign.values() for shape in shapes}
    for shape in pads:                                    # no via in a pad, whatever its net
        _mark(no_via, x0, y0, shape, rules.via_d / 2 + (helpers.PAD_KEEP if id(shape) in theirs else OWN_PAD_KEEP))
    for vx, vy in vias:
        _mark(no_via, x0, y0, ("c", vx, vy, 0.0), rules.hole_to_hole + margin)
    _keepouts(no_via, x0, y0, [area[:3] for area in areas], "via", rules.via_d / 2)   # a through via: any layer's
    xs, ys = x0 + GRID * np.arange(nx), y0 + GRID * np.arange(ny)
    no_via[(xs < edges[0] + helpers.EDGE_KEEP) | (xs > edges[2] - helpers.EDGE_KEEP), :] = True
    no_via[:, (ys < edges[1] + helpers.EDGE_KEEP) | (ys > edges[3] - helpers.EDGE_KEEP)] = True

    def cell(x, y):
        return int(round((x - x0) / GRID)), int(round((y - y0) / GRID))

    def at(i, j):
        return round(x0 + i * GRID, 4), round(y0 + j * GRID, 4)

    # The net's own vias, by cell: the search changes layer through one for the price of a step. Until
    # it could, a ball of the FPGA's array was a dead end: its dogbone via forbids a new via within a
    # drill's spacing, and nothing leaves the ball on the top layer.
    own = {}
    for t in board.GetTracks():
        if t.Type() == pcbnew.PCB_VIA_T and t.GetNetname() == net:
            vx, vy = t.GetPosition().x / 1e6, t.GetPosition().y / 1e6
            i, j = cell(vx, vy)
            if 0 <= i < nx and 0 <= j < ny:
                own[(i, j)] = (round(vx, 4), round(vy, 4), set(t.GetLayerSet().CuStack()))

    # End b is not on the grid, and between two pins of a 0.5 mm package a track 0.02 mm off the
    # centre line is already too close. So b is left by an exact straight exit, tested as a real
    # track, and the search may end on any cell such an exit reaches.
    exact = rules._replace(track_w=width, clear=rules.clear + margin / 2)
    goals = {}
    for layer in b[2]:
        if layer not in block:
            continue
        for k in range(16):
            ux, uy = math.cos(k * math.pi / 8), math.sin(k * math.pi / 8)
            d = 0.0
            while d <= ESCAPE:
                p = (b[0] + ux * d, b[1] + uy * d)
                i, j = cell(*p)
                if not (0 <= i < nx and 0 <= j < ny):
                    break
                if d and not helpers.track_fits((b[0], b[1]), p, layer, copper, exact, _on(areas, layer)):
                    break
                c = at(i, j)
                if not block[layer][i, j] and helpers.track_fits(p, c, layer, copper, exact, _on(areas, layer)):
                    goals.setdefault((layer, i, j), p)
                d += GRID
    if not goals:
        if stats is not None:
            stats.update(goals=0)
        return None
    gi, gj = cell(b[0], b[1])
    si, sj = cell(a[0], a[1])
    index = {layer: n for n, layer in enumerate(layers)}
    best, came, heap, seen = {}, {}, [], 0
    for layer in a[2]:
        if layer in block and 0 <= si < nx and 0 <= sj < ny:
            best[(layer, si, sj)] = 0.0
            heapq.heappush(heap, (0.0, 0.0, index[layer], si, sj))
    steps = [(1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0),
             (1, 1, 1.4142), (1, -1, 1.4142), (-1, 1, 1.4142), (-1, -1, 1.4142)]
    end = None
    while heap:
        _, cost, li, i, j = heapq.heappop(heap)
        layer = layers[li]
        node = (layer, i, j)
        if cost > best.get(node, 1e18):
            continue
        if node in goals:
            end = node
            break
        seen += 1
        if seen > NODES:
            return None
        grid = block[layer]
        moves = []
        price = PLANE_COST if layer in plane_layers else 1
        for di, dj, c in steps:
            p, q = i + di, j + dj
            if 0 <= p < nx and 0 <= q < ny and not grid[p, q]:
                moves.append(((layer, p, q), c * price))
        mine = own.get((i, j))
        if mine and layer in mine[2]:
            for other in layers:
                if other != layer and other in mine[2] and not block[other][i, j]:
                    moves.append(((other, i, j), 1.0))
        elif not no_via[i, j]:
            for other in layers:
                if other != layer and not block[other][i, j]:
                    moves.append(((other, i, j), VIA_COST))
        for nxt, c in moves:
            new = cost + c
            if new < best.get(nxt, 1e18):
                best[nxt] = new
                came[nxt] = node
                di, dj = abs(nxt[1] - gi), abs(nxt[2] - gj)
                heapq.heappush(heap, (new + max(di, dj) + 0.4142 * min(di, dj), new, index[nxt[0]], nxt[1], nxt[2]))
    if stats is not None:
        stats.update(expanded=seen, goals=len(goals), reached=len(best))
    if end is None:
        return None
    path = [(b[0], b[1], end[0]), goals[end] + (end[0],)]
    node = end
    while node is not None:
        # on one of the net's own vias the path stands on the via's centre, not the cell's
        path.append((own[node[1:]][:2] if node[1:] in own else at(node[1], node[2])) + (node[0],))
        node = came.get(node)
    path.reverse()
    path[0] = (a[0], a[1], path[0][2])
    return path


def draw(board, net, path, width, rules, helpers):
    """Add the path's tracks and vias to the board, merging straight runs into one segment."""
    info = board.FindNet(net)
    wide = rules._replace(track_w=width)
    have = [(t.GetPosition().x / 1e6, t.GetPosition().y / 1e6) for t in board.GetTracks()
            if t.Type() == pcbnew.PCB_VIA_T and t.GetNetname() == net]
    run = path[0]
    for prev, here, nxt in zip(path, path[1:], path[2:] + [None]):
        if here[2] != prev[2]:                       # a layer change at one point: a via, no copper to draw
            if not any(math.hypot(here[0] - x, here[1] - y) < 1e-3 for x, y in have):   # not on one it has
                helpers._add_via(board, info, here[0], here[1], rules)
            run = here
            continue
        straight = nxt is not None and nxt[2] == here[2] and abs(
            (here[0] - run[0]) * (nxt[1] - run[1]) - (here[1] - run[1]) * (nxt[0] - run[0])) < 1e-7
        if not straight:
            if math.hypot(here[0] - run[0], here[1] - run[1]) > 1e-6:
                helpers._add_track(board, info, here[2], run[:2], here[:2], wide)
            run = here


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
