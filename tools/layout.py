"""Layer geometry of the boards for the online layout viewer.

Reads routed/<slug>.kicad_pcb (the placed board if it has not been routed) with KiCad's Python and
writes viewer/layout/<slug>.js, one UNOLAYOUT({...}) per board: for every copper layer its tracks,
pads, vias and filled pours, then the silkscreen lines, circles, polygons and texts, the board
outline (Edge.Cuts) and the drill holes. Coordinates are integer micrometres from the top-left
corner of the board outline in KiCad's own axes (y down), so the 60 x 40 mm boards are
60000 x 40000 units.

The viewer's Layout tab (tools/viewer_template.html) draws these on a canvas: black background,
one colour per copper layer, a checkbox per layer in the side panel, scroll to zoom, drag to pan.
"""
import json
import os
import sys

import pcbnew

from model import PLANES, ROOT, atomic_write

OUT = os.path.join(ROOT, "viewer", "layout")
BOARDS = {"uno_capture": "capture-board", "uno_adp_hdmi": "camera-adapters", "uno_adp_gmsl": "camera-adapters",
          "uno_adp_gmsl12": "camera-adapters", "uno_compute": "compute-board", "uno_som": "compute-board"}

# Copper colours: top red, bottom blue, the inner layers through a cycle of bright, distinct hues.
COL_TOP, COL_BOTTOM = "#e0433a", "#3f7fe0"
COL_INNER = ["#e0b020", "#39b54a", "#26b6d6", "#d04fd0", "#ef7a2e", "#9bd13b", "#e8548f", "#7d8cff", "#b9a05a", "#59c7a8"]


def _u(v):
    """nm -> micrometre units (integers; 1 unit = 1 um)."""
    return int(round(v / 1000.0))


def _ring(chain, ox, oy):
    """A SHAPE_LINE_CHAIN as a flat [x, y, x, y, ...] list relative to the board corner."""
    out = []
    for i in range(chain.PointCount()):
        p = chain.CPoint(i)
        out += [_u(p.x - ox), _u(p.y - oy)]
    return out


def board(slug, path=None):
    """The geometry of one board as the dict written to viewer/layout/<slug>.js."""
    if path is None:
        routed = os.path.join(ROOT, "routed", slug + ".kicad_pcb")
        placed = os.path.join(ROOT, BOARDS[slug], "kicad", slug + ".kicad_pcb")
        path = routed if os.path.exists(routed) else placed
        if not os.path.exists(path):
            raise FileNotFoundError(f"{slug}: neither {os.path.relpath(routed, ROOT)} nor {os.path.relpath(placed, ROOT)} exists")
    elif not os.path.exists(path):
        raise FileNotFoundError(f"{slug}: {path} does not exist")
    b = pcbnew.LoadBoard(path)
    if b is None:
        raise ValueError(f"{os.path.relpath(path, ROOT)}: KiCad could not load this as a board")

    # Board outline (Edge.Cuts): the corner the coordinates are measured from, and the outline ring.
    ps = pcbnew.SHAPE_POLY_SET()
    if not b.GetBoardPolygonOutlines(ps, True) or ps.OutlineCount() < 1 or ps.Outline(0).PointCount() < 3:
        raise ValueError(f"{os.path.relpath(path, ROOT)}: no closed board outline on Edge.Cuts")
    ring = ps.Outline(0)
    pts = [(ring.CPoint(i).x, ring.CPoint(i).y) for i in range(ring.PointCount())]
    ox, oy = min(p[0] for p in pts), min(p[1] for p in pts)
    w, h = _u(max(p[0] for p in pts) - ox), _u(max(p[1] for p in pts) - oy)
    edge = []
    for x, y in pts:
        edge += [_u(x - ox), _u(y - oy)]
    edge_holes = []                                   # cutouts inside the outline (a slot in the som frame)
    for j in range(ps.HoleCount(0)):
        edge_holes.append(_ring(ps.Hole(0, j), ox, oy))

    # Copper layers in stack order.
    n = b.GetCopperLayerCount()
    names = ["F.Cu"] + [f"In{i}.Cu" for i in range(1, n - 1)] + ["B.Cu"]
    ids = [b.GetLayerID(nm) for nm in names]
    idx = {lid: i for i, lid in enumerate(ids)}
    planes = PLANES.get(slug, {})
    cu = []
    for i, nm in enumerate(names):
        col = COL_TOP if i == 0 else COL_BOTTOM if i == n - 1 else COL_INNER[(i - 1) % len(COL_INNER)]
        cu.append(dict(n=nm, c=col, r=planes.get(nm, ""), t=[], p=[], z=[], v=[], q=[]))

    # Tracks and vias.
    for tr in b.GetTracks():
        cls = tr.GetClass()
        if cls == "PCB_VIA":
            top, bot = idx.get(tr.TopLayer()), idx.get(tr.BottomLayer())
            if top is None or bot is None:
                continue
            p = tr.GetPosition()
            cu[min(top, bot)]["v"].append([_u(p.x - ox), _u(p.y - oy), _u(tr.GetWidth(tr.TopLayer())), min(top, bot), max(top, bot)])
        elif cls in ("PCB_TRACK", "PCB_ARC"):        # arcs are rare here; drawn as their chord
            i = idx.get(tr.GetLayer())
            if i is None:
                continue
            s, e = tr.GetStart(), tr.GetEnd()
            cu[i]["t"] += [_u(s.x - ox), _u(s.y - oy), _u(e.x - ox), _u(e.y - oy), _u(tr.GetWidth())]

    # Pads on each copper layer they sit on: [x, y, w, h, rotDeg, shape, roundRectRadius], shape
    # 0 rect, 1 roundrect, 2 circle, 3 custom.  A custom pad keeps that row for the count but is
    # drawn from its real outline, the polygon rings in cu[i]["q"] (empty for the other shapes).
    for fp in b.GetFootprints():
        for p in fp.Pads():
            sz = p.GetSize()
            pw, ph = _u(sz.x), _u(sz.y)
            rot = round(p.GetOrientationDegrees() % 360.0, 1)
            shape = p.GetShape()
            if shape == pcbnew.PAD_SHAPE_CIRCLE:
                code, rr = 2, 0
            elif shape == pcbnew.PAD_SHAPE_ROUNDRECT:
                code, rr = 1, _u(p.GetRoundRectCornerRadius())
            elif shape == pcbnew.PAD_SHAPE_OVAL:
                code, rr = 1, min(pw, ph) // 2
            elif shape == pcbnew.PAD_SHAPE_CUSTOM:
                code, rr = 3, 0
            else:                                     # rectangle, trapezoid, chamfered: its box
                code, rr = 0, 0
            pos = p.GetPosition()
            row = [_u(pos.x - ox), _u(pos.y - oy), pw, ph, rot, code, rr]
            for i, lid in enumerate(ids):
                if not p.IsOnLayer(lid):
                    continue
                if code == 3:
                    try:
                        poly = p.GetEffectivePolygon(lid)
                        rings = [_ring(poly.Outline(k), ox, oy) for k in range(poly.OutlineCount()) if poly.Outline(k).PointCount() >= 3]
                    except Exception:                 # a shape KiCad cannot flatten: leave it out rather than draw a wrong box
                        rings = []
                    if not rings:
                        continue
                    cu[i]["q"] += rings
                cu[i]["p"] += row

    # Filled pours: one entry per polygon, [outline ring, hole rings...].
    for z in b.Zones():
        for lid in z.GetLayerSet().Seq():
            if lid not in idx:
                continue
            f = z.GetFilledPolysList(lid)
            for k in range(f.OutlineCount()):
                rings = [_ring(f.Outline(k), ox, oy)]
                for j in range(f.HoleCount(k)):
                    rings.append(_ring(f.Hole(k, j), ox, oy))
                cu[idx[lid]]["z"].append(rings)

    # Silkscreen: lines [x1,y1,x2,y2,w], circles [cx,cy,r,w], polygons [w, ring], texts [x,y,h,rot,str].
    silk = {"F": dict(ln=[], ci=[], pl=[], tx=[]), "B": dict(ln=[], ci=[], pl=[], tx=[])}
    side = {b.GetLayerID("F.Silkscreen"): "F", b.GetLayerID("B.Silkscreen"): "B"}

    def add_shape(g, out):
        st, sw = g.GetShapeStr(), max(_u(g.GetWidth()), 30)
        if st == "Line":
            a, e = g.GetStart(), g.GetEnd()
            out["ln"] += [_u(a.x - ox), _u(a.y - oy), _u(e.x - ox), _u(e.y - oy), sw]
        elif st == "Rect":
            r = []
            for p in g.GetRectCorners():
                r += [_u(p.x - ox), _u(p.y - oy)]
            out["pl"].append([sw, r])
        elif st == "Circle":
            c = g.GetCenter()
            out["ci"] += [_u(c.x - ox), _u(c.y - oy), _u(g.GetRadius()), sw]
        elif st == "Polygon":
            r = []
            for p in g.GetPolyPoints():
                r += [_u(p.x - ox), _u(p.y - oy)]
            out["pl"].append([sw, r])
        elif st == "Arc":                             # two chords through the middle point
            a, m, e = g.GetStart(), g.GetArcMid(), g.GetEnd()
            out["ln"] += [_u(a.x - ox), _u(a.y - oy), _u(m.x - ox), _u(m.y - oy), sw,
                          _u(m.x - ox), _u(m.y - oy), _u(e.x - ox), _u(e.y - oy), sw]

    def add_text(t, out):
        if t.GetText():
            p = t.GetPosition()
            out["tx"].append([_u(p.x - ox), _u(p.y - oy), _u(t.GetTextHeight()),
                              round(t.GetTextAngleDegrees(), 1), t.GetText()])

    for fp in b.GetFootprints():
        for g in fp.GraphicalItems():
            l = side.get(g.GetLayer())
            if l is None:
                continue
            if g.GetClass() == "PCB_SHAPE":
                add_shape(g, silk[l])
            elif g.GetClass() == "PCB_TEXT" and g.IsVisible():
                add_text(g, silk[l])
    for d in b.GetDrawings():
        l = side.get(d.GetLayer())
        if l is None:
            continue
        if d.GetClass() == "PCB_SHAPE":
            add_shape(d, silk[l])
        elif d.GetClass() == "PCB_TEXT" and d.IsVisible():
            add_text(d, silk[l])

    # Drill holes: vias and round drills [x, y, dia] in "d"; oval drills (slots) [x, y, dia, length, rotDeg]
    # in "ds", where rotDeg is the slot's long axis in the pads' own convention (the canvas rotates by -rot).
    drill, slot = [], []
    for tr in b.GetTracks():
        if tr.GetClass() == "PCB_VIA":
            p = tr.GetPosition()
            drill += [_u(p.x - ox), _u(p.y - oy), max(_u(tr.GetDrillValue()), 1)]
    for fp in b.GetFootprints():
        for p in fp.Pads():
            dsz = p.GetDrillSize()
            if max(dsz.x, dsz.y) <= 0:
                continue
            pos = p.GetPosition()
            if dsz.x != dsz.y:
                rot = round(p.GetOrientationDegrees() % 360.0, 1)
                if dsz.y > dsz.x:                     # the slot lies along the pad's local Y
                    rot = round((rot + 90.0) % 360.0, 1)
                slot += [_u(pos.x - ox), _u(pos.y - oy), max(_u(min(dsz.x, dsz.y)), 1), max(_u(max(dsz.x, dsz.y)), 1), rot]
            else:
                drill += [_u(pos.x - ox), _u(pos.y - oy), max(_u(dsz.x), 1)]

    return dict(slug=slug, w=w, h=h, cu=cu, s=silk, e=edge, eh=edge_holes, d=drill, ds=slot,
                routed=os.path.basename(os.path.dirname(path)) == "routed")


def write_data(slug, d):
    """Write the geometry dict as viewer/layout/<slug>.js; returns its path."""
    if not slug or os.path.basename(slug) != slug or slug in (".", ".."):
        raise ValueError(f"bad board slug {slug!r}")
    os.makedirs(OUT, exist_ok=True)
    out = os.path.join(OUT, slug + ".js")
    atomic_write(out, "UNOLAYOUT(" + json.dumps(d, separators=(",", ":"), allow_nan=False) + ");\n")
    return out


def write(slug, path=None):
    """Build and write viewer/layout/<slug>.js; returns its path."""
    return write_data(slug, board(slug, path))


def main():
    names = sys.argv[1:] or list(BOARDS)
    unknown = [s for s in names if s not in BOARDS]
    if unknown:
        raise SystemExit(f"unknown board {', '.join(unknown)}; choose from {', '.join(BOARDS)}")
    for slug in names:
        try:
            d = board(slug)                       # one KiCad load per board
            out = write_data(slug, d)
        except (OSError, ValueError) as e:
            raise SystemExit(f"layout: {e}") from None
        print(f"{os.path.relpath(out, ROOT)}: {os.path.getsize(out) // 1024} kB, {len(d['cu'])} copper layers, "
              f"{sum(len(c['t']) // 5 for c in d['cu'])} tracks, {sum(len(c['v']) for c in d['cu'])} vias, "
              f"{sum(len(c['p']) // 7 for c in d['cu'])} pads, {sum(len(c['z']) for c in d['cu'])} pours")


if __name__ == "__main__":
    main()
