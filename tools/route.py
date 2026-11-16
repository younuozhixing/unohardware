#!/usr/bin/env python3
"""Autoroute the generated boards with Freerouting and report what is left.

  make route            (needs the local uno-route container image and the Freerouting jar)

For each board in BOARDS: load the generated placement, add ground and power planes on inner
layers, export Specctra DSN, run Freerouting headless in the container, import the session, refill
the planes, save routed/<board>.kicad_pcb and run KiCad's rule check on it. The generated boards in
<board>/kicad/ are never modified. Results go to routed/status.csv.

This is a first pass by an autorouter: it proves the placement can be connected within the design
rules. It does not length-match the differential pairs (tools/tune_pairs.py does that afterwards,
make tune) and nothing controls their impedance or coupling; those nets need a layout engineer's
pass before fabrication.
"""
import csv
import fcntl
import json
import math
import os
import shutil
import tempfile
import re
import subprocess
import sys
from typing import NamedTuple

import pcbnew

import kicad
import tune_pairs
from model import ROOT

JAR = os.environ.get("FREEROUTING_JAR", os.path.expanduser("~/.cache/uno/freerouting-1.9.0.jar"))
IMAGE = "uno-route"
EDGE_TRACK = 0.30         # mm: tracks stay this far from the board edge (the rule is 0.25 mm)
# Extra clearance the router can be asked for, by layer count (or ROUTE_MARGIN in mm). It is off:
# 0.015 mm on the 4-layer cards left more connections open (GMSL2 9 instead of 4, HDMI 38 instead of
# 25) and the clearance errors it was meant to prevent did not come back without it.
ROUTER_MARGIN = {4: 0.0, 8: 0.0}
# One board routes to completion only with a hair more clearance in the router's copy: without it
# the GMSL1 coax track is laid tight around R13's ground pad and nothing can reach that pad. The
# margin is the router's alone; the result is still checked against the board's real rules.
BOARD_MARGIN = {"uno_adp_gmsl": 0.005}

# board -> (folder, planes as {inner layer: net}, autorouter passes)
BOARDS = {
    # two ground planes on the 4-layer cards: where a track cuts one, the other still joins the islands
    "uno_adp_gmsl": ("camera-adapters", {"In1.Cu": "GND", "In2.Cu": "GND"}, 40),
    "uno_adp_hdmi": ("camera-adapters", {"In1.Cu": "GND", "In2.Cu": "GND"}, 30),
    "uno_adp_gmsl12": ("camera-adapters", {"In1.Cu": "GND", "In2.Cu": "GND"}, 40),
    "uno_compute": ("compute-board", {"In1.Cu": "GND", "In6.Cu": "GND"}, 10),
    # few passes: the router only saves at the end, and each pass on this board takes many minutes
    "uno_capture": ("capture-board", {"In1.Cu": "GND", "In4.Cu": "GND", "In6.Cu": "+3V3"}, 2),
}


def add_planes(board, planes):
    box = board.GetBoardEdgesBoundingBox()
    for layer, net in planes.items():
        info = board.FindNet(net)
        if info is None:
            continue
        zone = pcbnew.ZONE(board)
        zone.SetLayer(board.GetLayerID(layer))
        zone.SetNet(info)
        outline = zone.Outline()
        outline.NewOutline()
        for x, y in ((box.GetLeft(), box.GetTop()), (box.GetRight(), box.GetTop()),
                     (box.GetRight(), box.GetBottom()), (box.GetLeft(), box.GetBottom())):
            outline.Append(x, y)
        zone.SetPadConnection(pcbnew.ZONE_CONNECTION_FULL)
        zone.SetLocalClearance(pcbnew.FromMM(0.1))
        zone.SetMinThickness(pcbnew.FromMM(0.1))
        board.Add(zone)
    # The router knows nothing of the board's copper-to-edge rule (0.25 mm): it ran tracks 0.18 mm
    # from the edge of the capture board. Vias stay 0.35 mm in and tracks EDGE_TRACK in, and each
    # rounded corner gets a square that covers the strip its arc cuts off.
    for e, tracks in ((pcbnew.FromMM(0.35), False), (pcbnew.FromMM(EDGE_TRACK), True)):
        c = pcbnew.FromMM(0.6)
        areas = [(box.GetLeft(), box.GetTop(), box.GetRight(), box.GetTop() + e),
                 (box.GetLeft(), box.GetBottom() - e, box.GetRight(), box.GetBottom()),
                 (box.GetLeft(), box.GetTop(), box.GetLeft() + e, box.GetBottom()),
                 (box.GetRight() - e, box.GetTop(), box.GetRight(), box.GetBottom())]
        if tracks:
            areas += [(x, y, x + c, y + c) for x in (box.GetLeft(), box.GetRight() - c)
                      for y in (box.GetTop(), box.GetBottom() - c)]
        for x0, y0, x1, y1 in areas:
            _edge_strip(board, x0, y0, x1, y1, tracks)
    _fiducial_keepouts(board)


def _edge_strip(board, x0, y0, x1, y1, tracks):
    strip = pcbnew.ZONE(board)
    strip.SetIsRuleArea(True)
    strip.SetDoNotAllowVias(not tracks)
    strip.SetDoNotAllowTracks(tracks)
    strip.SetDoNotAllowZoneFills(False)
    strip.SetDoNotAllowPads(False)
    strip.SetDoNotAllowFootprints(False)
    strip.SetLayerSet(pcbnew.LSET.AllCuMask())
    o = strip.Outline()
    o.NewOutline()
    for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
        o.Append(x, y)
    board.Add(strip)


def _fiducial_keepouts(board):
    for fp in board.GetFootprints():                # the router does not see a fiducial's clear area
        if not fp.GetReference().startswith("FID"):
            continue
        pad = list(fp.Pads())[0]
        c, r = pad.GetPosition(), pcbnew.FromMM(1.0)
        keep = pcbnew.ZONE(board)
        keep.SetIsRuleArea(True)
        keep.SetDoNotAllowTracks(True)
        keep.SetDoNotAllowVias(True)
        keep.SetDoNotAllowZoneFills(False)
        keep.SetDoNotAllowPads(False)
        keep.SetDoNotAllowFootprints(False)
        keep.SetLayer(pcbnew.B_Cu if fp.IsFlipped() else pcbnew.F_Cu)
        o = keep.Outline()
        o.NewOutline()
        for dx, dy in ((-r, -r), (r, -r), (r, r), (-r, r)):
            o.Append(c.x + dx, c.y + dy)
        board.Add(keep)


# Nets the router boxes in and cannot close: one pad is left isolated because the same net's
# neighbours wrap it. Each entry names the isolated pad and a pad of the same net that is connected.
# Nothing here is a coordinate: find_jumper() searches the routed board for a two-via jumper on
# B.Cu that clears every other net, so a moved footprint or a different router result cannot turn a
# stored path into a short. A net with no clear jumper is reported and left open.
JUMPERS = {
    "uno_adp_gmsl": {"CAM0_POC": (("L21", "1"), ("L11", "2")), "CAM1_POC": (("L22", "1"), ("L12", "2")),
                     "CAM2_POC": (("L23", "1"), ("L13", "2")), "CAM3_POC": (("L24", "1"), ("L14", "2"))},
}
# The geometry the jumper and stitch searches use. It is the board's own default netclass, not a fixed
# set: the 4-layer cards route 0.45 mm vias at 0.09 mm clearance, the 8-layer boards 0.25 mm vias at
# 0.075 mm, and a 0.45 mm via searched beside an FPGA ball on the capture board finds no room at all.


class Rules(NamedTuple):
    clear: float
    track_w: float
    via_d: float
    via_drill: float
    hole_to_hole: float       # via centres, any net: two drills 0.25 mm apart, with margin
    hole_clear: float = 0.0   # drill edge to another net's copper: its own design rule


FOUR_LAYER = Rules(0.09, 0.09, 0.45, 0.2, 0.5, 0.2)
PAD_KEEP = 0.1                # a jumper via stays this far outside every pad: no via-in-pad
EDGE_KEEP = 0.6               # via centre to the board edge
REACH, STEP, TRIES = 1.6, 0.1, 6000


def rules_for(board, smallest=False):
    """The board's default netclass as the search's geometry. `smallest` takes the rules' minimum via
    instead of the class default, which is what a fine-pitch fanout has to use."""
    ds = board.GetDesignSettings()
    nc = ds.m_NetSettings.GetDefaultNetclass()
    drill = ds.m_MinThroughDrill / 1e6 if smallest else nc.GetViaDrill() / 1e6
    via = ds.m_ViasMinSize / 1e6 if smallest else nc.GetViaDiameter() / 1e6
    return Rules(nc.GetClearance() / 1e6, nc.GetTrackWidth() / 1e6, via, drill, drill + 0.3,
                 max(ds.m_HoleClearance / 1e6, 0.0))


def _seg_pt(a, b, p):
    dx, dy = b[0] - a[0], b[1] - a[1]
    l2 = dx * dx + dy * dy
    t = 0.0 if l2 == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / l2))
    return math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy))


def _rect_dist(rect, p):
    cx, cy, w, h, cos, sin = rect
    dx, dy = p[0] - cx, p[1] - cy
    qx, qy = abs(dx * cos + dy * sin) - w / 2, abs(dy * cos - dx * sin) - h / 2
    return 0.0 if (qx <= 0 and qy <= 0) else math.hypot(max(qx, 0), max(qy, 0))


def _dist(shape, p):
    """Edge distance from point p to a copper shape: ('c', x, y, r), ('s', a, b, half width) or
    ('r', rect)."""
    if shape[0] == "c":
        return math.hypot(p[0] - shape[1], p[1] - shape[2]) - shape[3]
    if shape[0] == "s":
        return _seg_pt(shape[1], shape[2], p) - shape[3]
    return _rect_dist(shape[1], p)


def _copper(board, net, box, rules=FOUR_LAYER):
    """Copper inside box, sorted for the search: other nets' shapes per copper layer, every pad
    whatever its net, and every via centre."""
    x0, y0, x1, y1 = box
    inside = lambda x, y, r: x0 - r <= x <= x1 + r and y0 - r <= y <= y1 + r
    foreign, pads, vias = {}, [], []
    for f in board.GetFootprints():
        for p in f.Pads():
            c, w, h = p.GetPosition(), p.GetSizeX() / 1e6, p.GetSizeY() / 1e6
            if not p.GetNumber() or not inside(c.x / 1e6, c.y / 1e6, max(w, h)):
                continue                         # an un-numbered aperture is paste, not copper
            a = math.radians(p.GetOrientationDegrees())
            # A round land is a circle, not the square around it: at a 0.5 mm pitch the difference
            # is 0.06 mm at the diagonal gap, which is the whole room a fanout via has.
            if p.GetShape() == pcbnew.PAD_SHAPE_CIRCLE and abs(w - h) < 1e-9:
                rect = ("c", c.x / 1e6, c.y / 1e6, w / 2)
            else:
                rect = ("r", (c.x / 1e6, c.y / 1e6, w, h, math.cos(a), -math.sin(a)))
            pads.append(rect)
            # Only other nets' pads are added as foreign copper: a pad that is both would be
            # tested twice, and the tighter pad keep-out would win.
            if p.GetNetname() != net:
                for layer in p.GetLayerSet().CuStack():
                    foreign.setdefault(layer, []).append(rect)
    for t in board.GetTracks():
        if t.Type() == pcbnew.PCB_VIA_T:
            c = t.GetPosition()
            if inside(c.x / 1e6, c.y / 1e6, rules.via_d):
                vias.append((c.x / 1e6, c.y / 1e6))
                if t.GetNetname() != net:
                    width = t.GetFrontWidth() / 2e6     # a via's width is per layer; these are through vias
                    for layer in board.GetEnabledLayers().CuStack():
                        foreign.setdefault(layer, []).append(("c", c.x / 1e6, c.y / 1e6, width))
        elif t.Type() == pcbnew.PCB_TRACE_T and t.GetNetname() != net:
            s, e = t.GetStart(), t.GetEnd()
            a, b = (s.x / 1e6, s.y / 1e6), (e.x / 1e6, e.y / 1e6)
            if inside(a[0], a[1], 0.5) or inside(b[0], b[1], 0.5) or inside((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, 0.5):
                foreign.setdefault(t.GetLayer(), []).append(("s", a, b, t.GetWidth() / 2e6))
    return foreign, pads, vias


def keepouts(board):
    """((x0, y0, x1, y1), no_via, no_track) for every rule area on the board, including the ones a
    footprint carries. The search has to respect them: the fiducial clear areas forbid vias and
    tracks, the edge strips keep both off the rim, and a connector's own keepout forbids both inside
    its body. Without this a stitch or join lands inside one and the rule check takes the link out."""
    out = []
    zones = list(board.Zones())
    for fp in board.GetFootprints():
        zones += list(fp.Zones())                 # a footprint's keepout is not in board.Zones()
    for z in zones:
        if not z.GetIsRuleArea():
            continue
        b = z.GetBoundingBox()
        out.append(((b.GetLeft() / 1e6, b.GetTop() / 1e6, b.GetRight() / 1e6, b.GetBottom() / 1e6),
                    z.GetDoNotAllowVias(), z.GetDoNotAllowTracks()))
    return out


def _in_keepout(areas, p, mine, rules):
    """True if point p, standing for a via or track of half-width `rules`, falls inside a rule area of
    kind `mine` ('via' or 'track'). The keepout is honoured at the copper's edge, not its centre."""
    half = rules.via_d / 2 if mine == "via" else rules.track_w / 2
    for (x0, y0, x1, y1), no_via, no_track in areas:
        if not (no_via if mine == "via" else no_track):
            continue
        if x0 - half <= p[0] <= x1 + half and y0 - half <= p[1] <= y1 + half:
            return True
    return False


def via_fits(p, copper, edges, rules=FOUR_LAYER, areas=None):
    """A through via at p: clear of every other net on every layer, outside every pad, a drill's
    width from every other via, inside the board, outside every keepout, and its hole a rule's width
    from other copper."""
    foreign, pads, vias = copper
    x0, y0, x1, y1 = edges
    if not (x0 + EDGE_KEEP <= p[0] <= x1 - EDGE_KEEP and y0 + EDGE_KEEP <= p[1] <= y1 - EDGE_KEEP):
        return False
    if areas and _in_keepout(areas, p, "via", rules):
        return False
    if any(math.hypot(p[0] - vx, p[1] - vy) < rules.hole_to_hole for vx, vy in vias):
        return False
    if any(_dist(shape, p) < rules.via_d / 2 + PAD_KEEP for shape in pads):
        return False
    return all(_dist(shape, p) >= max(rules.via_d / 2 + rules.clear, rules.via_drill / 2 + rules.hole_clear)
               for shapes in foreign.values() for shape in shapes)


def track_fits(a, b, layer, copper, rules=FOUR_LAYER, areas=None):
    """A track of the board's width from a to b on layer, clear of every other net there and of
    every keepout that forbids tracks."""
    shapes = copper[0].get(layer, [])
    n = max(2, int(math.hypot(b[0] - a[0], b[1] - a[1]) / 0.03))
    points = [(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(n + 1)]
    if areas and any(_in_keepout(areas, p, "track", rules) for p in points):
        return False
    return all(_dist(shape, p) >= rules.track_w / 2 + rules.clear for shape in shapes for p in points)


def via_spots(cx, cy, reach, layer, copper, edges, rules=FOUR_LAYER, areas=None):
    """[(distance, (x, y))], nearest first: where a via fits within reach of (cx, cy) and a track on
    `layer` from there to it fits too."""
    n = int(reach / STEP)
    out = []
    for i in range(-n, n + 1):
        for k in range(-n, n + 1):
            p = (round(cx + i * STEP, 3), round(cy + k * STEP, 3))
            if via_fits(p, copper, edges, rules, areas) and track_fits((cx, cy), p, layer, copper, rules, areas):
                out.append((math.hypot(i, k) * STEP, p))
    return sorted(out)


def board_edges(board):
    e = board.GetBoardEdgesBoundingBox()
    return e.GetX() / 1e6, e.GetY() / 1e6, e.GetRight() / 1e6, e.GetBottom() / 1e6


def _add_via(board, info, x, y, rules=FOUR_LAYER, tented=False):
    via = pcbnew.PCB_VIA(board)
    via.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(x), pcbnew.FromMM(y)))
    via.SetWidth(pcbnew.FromMM(rules.via_d))
    via.SetDrill(pcbnew.FromMM(rules.via_drill))
    via.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu)
    if tented:
        # In a 0.5 mm array the mask opening around a 0.20 mm via runs into the next ball's land
        # opening; covering the via keeps the two mask windows apart.
        via.SetFrontTentingMode(pcbnew.TENTING_MODE_TENTED)
        via.SetBackTentingMode(pcbnew.TENTING_MODE_TENTED)
        via.SetHasSolderMask(False)
    via.SetNet(info)
    board.Add(via)


def _add_track(board, info, layer, a, b, rules=FOUR_LAYER):
    track = pcbnew.PCB_TRACK(board)
    track.SetStart(pcbnew.VECTOR2I(pcbnew.FromMM(a[0]), pcbnew.FromMM(a[1])))
    track.SetEnd(pcbnew.VECTOR2I(pcbnew.FromMM(b[0]), pcbnew.FromMM(b[1])))
    track.SetWidth(pcbnew.FromMM(rules.track_w))
    track.SetLayer(layer)
    track.SetNet(info)
    board.Add(track)


def _unconnected(path):
    report = json.load(open(path))
    return report.get("unconnected_items", []), report


def open_pads(path):
    """[(reference, pin, net)] for every pad the rule check reports as unconnected."""
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "drc.json")
        subprocess.run([kicad.CLI, "pcb", "drc", "--format", "json", "--severity-all", "-o", out, path],
                       check=True, capture_output=True)
        report = json.load(open(out))
    pads = []
    for u in report.get("unconnected_items", []):
        for item in u["items"]:
            m = re.match(r"Pad (\S+) \[(.+?)\] of (\S+) on", item["description"])
            if m:
                pads.append((m.group(3), m.group(1), m.group(2)))
    return pads


def join_pads(board, path, rules):
    """A pad the router left isolated gets a short track to the nearest copper of its own net that a
    track clears the way to. That is what the HDMI card's connector needs: the router runs a track
    from the pad outward and stops short, so the pad is left on its own island with clear room all
    around it. Every join is a straight run tested against the copper around it, never a stored
    coordinate, and the rule check runs again after."""
    done = []
    for ref, pin, net in open_pads(path):
        fp = board.FindFootprintByReference(ref)
        pad = next((p for p in fp.Pads() if p.GetNumber() == pin and p.GetNetname() == net), None) if fp else None
        if pad is None or board.FindNet(net) is None:
            continue
        px, py = pad.GetPosition().x / 1e6, pad.GetPosition().y / 1e6
        mine = set(pad.GetLayerSet().CuStack())      # a track only touches the pad on one of its layers
        copper = _copper(board, net, (px - 3, py - 3, px + 3, py + 3), rules)
        others = []
        for t in board.GetTracks():
            if t.GetNetname() != net:
                continue
            layers = (board.GetEnabledLayers().CuStack() if t.Type() == pcbnew.PCB_VIA_T else [t.GetLayer()])
            for layer in layers:
                others += [(t.GetStart().x / 1e6, t.GetStart().y / 1e6, layer),
                           (t.GetEnd().x / 1e6, t.GetEnd().y / 1e6, layer)]
        for f in board.GetFootprints():
            for q in f.Pads():
                if q is not pad and q.GetNetname() == net and q.GetNumber():
                    for layer in q.GetLayerSet().CuStack():
                        others.append((q.GetPosition().x / 1e6, q.GetPosition().y / 1e6, layer))
        near = sorted((math.hypot(x - px, y - py), (x, y), layer) for x, y, layer in others
                      if layer in mine and 1e-6 < math.hypot(x - px, y - py) <= 3.0)
        areas = keepouts(board)
        for _, (x, y), layer in near:
            if track_fits((px, py), (x, y), layer, copper, rules, areas):
                _add_track(board, board.FindNet(net), layer, (px, py), (x, y), rules)
                done.append((ref + "." + pin, (x, y)))
                break
    return done


def _fanout_fits(p, copper, edges, rules):
    """Like via_fits, but the keep-out is the pad edge itself: a fanout via sits deliberately close to
    its own ball (0.10 mm from a 0.30 mm land), and to the three other balls around the gap."""
    foreign, pads, vias = copper
    x0, y0, x1, y1 = edges
    if not (x0 + EDGE_KEEP <= p[0] <= x1 - EDGE_KEEP and y0 + EDGE_KEEP <= p[1] <= y1 - EDGE_KEEP):
        return False
    if any(math.hypot(p[0] - vx, p[1] - vy) < rules.hole_to_hole for vx, vy in vias):
        return False
    if any(_dist(shape, p) < rules.via_d / 2 for shape in pads):
        return False
    return all(_dist(shape, p) >= rules.via_d / 2 + rules.clear for shapes in foreign.values() for shape in shapes)


def fanout(board, rules):
    """Dogbone fanout for a fine-pitch ball array: a via in the diagonal gap beside every interior
    ball, with a short stub to it. Without it those balls are unreachable — the 0.20 mm channel
    between two 0.30 mm lands at 0.5 mm pitch takes no track and no through via — so the autorouter
    leaves them open however long it runs. Lattice breaks out this board's 256-ball FOWLP the same
    way (FPGA-TN-02024-5.3 §4.6.1: 0.10 mm neck, 0.20 mm via land, 0.10 mm drill). Balls on the
    outer ring escape outward and are left to the router. Returns the number of vias added."""
    added, taken = 0, []
    edges = board_edges(board)
    for fp in board.GetFootprints():
        pads = [p for p in fp.Pads() if p.GetNumber()]
        if len(pads) < 16:
            continue
        xs = sorted({round(p.GetPosition().x / 1e6, 3) for p in pads})
        ys = sorted({round(p.GetPosition().y / 1e6, 3) for p in pads})
        if len(xs) < 4 or len(ys) < 4:
            continue
        px = min(b - a for a, b in zip(xs, xs[1:]))
        py = min(b - a for a, b in zip(ys, ys[1:]))
        if not (0 < px <= 0.65 and 0 < py <= 0.65):
            continue                             # not a fine-pitch array: a row of pads, or a connector
        if max(max(p.GetSizeX(), p.GetSizeY()) for p in pads) / 1e6 > min(px, py):
            continue                             # pads wider than the pitch leave no gap to put a via in
        for pad in pads:
            if not pad.GetNetname():
                continue                         # a ball the design leaves open: nothing to fan out
            cx, cy = round(pad.GetPosition().x / 1e6, 3), round(pad.GetPosition().y / 1e6, 3)
            if min(abs(cx - xs[0]), abs(cx - xs[-1]), abs(cy - ys[0]), abs(cy - ys[-1])) < 1e-6:
                continue                         # outer ring: escapes outward, no via needed
            copper = _copper(board, pad.GetNetname(), (cx - 1.5, cy - 1.5, cx + 1.5, cy + 1.5), rules)
            layer = pad.GetLayerSet().CuStack()[0]
            info = board.FindNet(pad.GetNetname())
            for dx, dy in ((px / 2, py / 2), (px / 2, -py / 2), (-px / 2, py / 2), (-px / 2, -py / 2)):
                spot = (round(cx + dx, 3), round(cy + dy, 3))
                # Two neighbouring balls can want the same gap; a via already there is another net's.
                if any(math.hypot(spot[0] - q[0], spot[1] - q[1]) < rules.hole_to_hole for q in taken):
                    continue
                if _fanout_fits(spot, copper, edges, rules) and \
                        track_fits((cx, cy), spot, layer, copper, rules):
                    _add_via(board, info, *spot, rules, tented=True)
                    _add_track(board, info, layer, (cx, cy), spot, rules)
                    taken.append(spot)
                    added += 1
                    break
    return added


def stitch_planes(board, path, plane_nets, rules):
    """A pad of a plane net that the router left unconnected needs no route: a via beside it reaches
    the plane. Each is searched and checked like a jumper via. Returns the pads stitched."""
    done = []
    for ref, pin, net in open_pads(path):
        fp = board.FindFootprintByReference(ref)
        pad = next((p for p in fp.Pads() if p.GetNumber() == pin and p.GetNetname() == net), None) if fp else None
        if net not in plane_nets or pad is None or (ref, pin) in done:
            continue
        x, y = pad.GetPosition().x / 1e6, pad.GetPosition().y / 1e6
        reach = REACH + max(pad.GetSizeX(), pad.GetSizeY()) / 2e6
        layer = pad.GetLayerSet().CuStack()[0]
        spots, used = [], rules
        # The class default first, then the rules' own minimum: beside a 0201 decoupling cap the
        # 0.45 mm via of the cards has no room, but a 0.30 mm one (0.2 mm drill, 0.05 mm ring, the
        # fabricator minimum the release gate checks) does.
        for trial in (rules, rules_for(board, smallest=True)):
            copper = _copper(board, net, (x - reach - 1, y - reach - 1, x + reach + 1, y + reach + 1), trial)
            spots = via_spots(x, y, reach, layer, copper, board_edges(board), trial, keepouts(board))
            if spots:
                used = trial
                break
        if not spots:
            print(f"{os.path.basename(path)[:-10]}: no room for a {net} via beside {ref}.{pin}; left open")
            continue
        info = board.FindNet(net)
        _add_via(board, info, *spots[0][1], used)
        _add_track(board, info, layer, (x, y), spots[0][1], used)
        done.append((ref, pin))
    return done


def find_jumper(board, net, start, end, rules=FOUR_LAYER):
    """The shortest F.Cu stub, via, B.Cu track, via, F.Cu stub from pad `start` to pad `end` that
    fits, as (via1, via2), or None. Both pads are (reference, pin) and must be on `net`."""
    xy = []
    for ref, pin in (start, end):
        fp = board.FindFootprintByReference(ref)
        pad = next((p for p in fp.Pads() if p.GetNumber() == pin), None) if fp else None
        if pad is None or pad.GetNetname() != net:
            return None
        xy.append((pad.GetPosition().x / 1e6, pad.GetPosition().y / 1e6,
                   max(pad.GetSizeX(), pad.GetSizeY()) / 2e6))
    (ax, ay, ar), (bx, by, br) = xy
    box = (min(ax, bx) - REACH - br - 1, min(ay, by) - REACH - br - 1,
           max(ax, bx) + REACH + br + 1, max(ay, by) + REACH + br + 1)
    copper = _copper(board, net, box, rules)
    edges = board_edges(board)
    f_cu, b_cu = board.GetLayerID("F.Cu"), board.GetLayerID("B.Cu")

    areas = keepouts(board)
    first = via_spots(ax, ay, REACH + ar, f_cu, copper, edges, rules, areas)
    second = via_spots(bx, by, REACH + br, f_cu, copper, edges, rules, areas)
    pairs = sorted((d1 + d2 + math.hypot(p[0] - q[0], p[1] - q[1]), p, q)
                   for d1, p in first[:120] for d2, q in second[:120])
    for _, p, q in pairs[:TRIES]:
        if math.hypot(p[0] - q[0], p[1] - q[1]) >= rules.hole_to_hole and \
                track_fits(p, q, b_cu, copper, rules, areas):
            return p, q
    return None


def apply_jumpers(board, slug, open_nets, rules):
    """Close the listed nets that are still open with a searched jumper. Returns the nets closed."""
    done = []
    for net, (start, end) in JUMPERS.get(slug, {}).items():
        if net not in open_nets or board.FindNet(net) is None:
            continue
        found = find_jumper(board, net, start, end, rules)
        if found is None:
            print(f"{slug}: no clear jumper for {net}; left open")
            continue
        info, ends = board.FindNet(net), []
        for ref, pin in (start, end):
            pad = next(p for p in board.FindFootprintByReference(ref).Pads() if p.GetNumber() == pin)
            ends.append((pad.GetPosition().x / 1e6, pad.GetPosition().y / 1e6))
        for x, y in found:
            _add_via(board, info, x, y, rules)
        for layer, a, b in (("F.Cu", ends[0], found[0]), ("B.Cu", found[0], found[1]), ("F.Cu", found[1], ends[1])):
            _add_track(board, info, board.GetLayerID(layer), a, b, rules)
        done.append(net)
    return done


def route(slug, minutes):
    folder, planes, passes = BOARDS[slug]
    src = os.path.join(ROOT, folder, "kicad", slug + ".kicad_pcb")
    out_dir = os.path.join(ROOT, "routed")
    os.makedirs(out_dir, exist_ok=True)
    dst = os.path.join(out_dir, slug + ".kicad_pcb")
    dsn, ses = dst[:-10] + ".dsn", dst[:-10] + ".ses"
    board = pcbnew.LoadBoard(src)
    add_planes(board, planes)
    pushed = fanout(board, rules_for(board, smallest=True))   # fine-pitch arrays: dogbone vias before the router
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    pcbnew.SaveBoard(dst, board)
    if pushed:
        print(f"{slug}: fanned out {pushed} fine-pitch pads")
    for ext in (".kicad_pro",):                      # design rules and net classes travel with the project
        with open(src[:-10] + ext) as f, open(dst[:-10] + ext, "w") as g:
            g.write(f.read())
    with open(os.path.join(out_dir, "fp-lib-table"), "w") as f:
        f.write(kicad.LIB_TABLE.replace("${KIPRJMOD}/../../lib", "${KIPRJMOD}/../lib"))
    wide = pcbnew.LoadBoard(dst)                     # a copy with the margin, for the router only
    margin = pcbnew.FromMM(float(os.environ.get(
        "ROUTE_MARGIN", BOARD_MARGIN.get(slug, ROUTER_MARGIN.get(wide.GetCopperLayerCount(), 0.0)))))
    if margin:
        settings = wide.GetDesignSettings()
        settings.m_MinClearance += margin
        classes = [settings.m_NetSettings.GetDefaultNetclass()]
        classes += [nc for _, nc in settings.m_NetSettings.GetNetclasses().items()]
        for nc in classes:
            nc.SetClearance(nc.GetClearance() + margin)
    if not pcbnew.ExportSpecctraDSN(wide, dsn):
        raise SystemExit(f"{slug}: Specctra export failed")
    board = pcbnew.LoadBoard(dst)                    # the real rules, for the import and the check
    if os.path.exists(ses):
        os.remove(ses)
    cmd = ["docker", "run", "--rm", "-v", f"{out_dir}:/work", "-v", f"{os.path.dirname(JAR)}:/jar:ro", IMAGE,
           "timeout", str(minutes * 60), "xvfb-run", "-a", "java", "-jar", "/jar/" + os.path.basename(JAR),
           "-de", f"/work/{slug}.dsn", "-do", f"/work/{slug}.ses", "-mp", os.environ.get("ROUTE_PASSES", str(passes))]
    # The optimisation pass is off by default: across the whole set it gained 0.1% and sometimes
    # never finished. ROUTE_OPTIMIZE=1 turns it on for one board, where a pocket the first passes
    # closed can only be opened by reworking the existing tracks.
    if os.environ.get("ROUTE_OPTIMIZE") != "1":
        cmd += ["-mt", "0"]
    log = subprocess.run(cmd, capture_output=True, text=True)
    with open(dst[:-10] + ".route.log", "w") as f:
        f.write(log.stdout[-20000:] + log.stderr[-20000:])
    if not os.path.exists(ses):
        return dict(board=slug, routed="no session written", unrouted="", tracks=0, vias=0, violations="")
    if not pcbnew.ImportSpecctraSES(board, ses):
        return dict(board=slug, routed="session import failed", unrouted="", tracks=0, vias=0, violations="")
    return finish(slug, board, dst, planes)


def rule_errors(path):
    """{violation type: count} from KiCad's rule check of the board file; the report is kept beside it."""
    report = path[:-10] + ".drc.json"
    subprocess.run([kicad.CLI, "pcb", "drc", "--format", "json", "--severity-error", "-o", report, path],
                   capture_output=True)
    kinds = {}
    for v in json.load(open(report)).get("violations", []):
        kinds[v["type"]] = kinds.get(v["type"], 0) + 1
    return kinds


def refresh_minimums(board):
    """Lower the board's minimum via to what kicad.py draws the boards with. A minimum only grows
    stricter, so lowering it cannot make copper already on the board illegal; it lets the stitch
    search use the small via a fine-pitched part leaves room for. Kept in step here because a
    routed copy carries its own copy of the rules from the day it was made."""
    track, clearance, via, drill, hole = kicad.RULES[board.GetCopperLayerCount()]
    smallest = kicad.VIA_MIN[board.GetCopperLayerCount()]
    ds = board.GetDesignSettings()
    ds.m_ViasMinSize = pcbnew.FromMM(smallest)
    ds.m_MinThroughDrill = pcbnew.FromMM(drill)
    ds.m_ViasMinAnnularWidth = pcbnew.FromMM((smallest - drill) / 2)


def finish(slug, board, dst, planes):
    """After the router: close what it boxed in (searched jumpers, plane vias), keep those links only
    if the rule check is no worse for them, and return the board's row for routed/status.csv."""
    refresh_minimums(board)
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    board.BuildConnectivity()
    pcbnew.SaveBoard(dst, board)
    left, kinds = board.GetConnectivity().GetUnconnectedCount(False), rule_errors(dst)
    if left:
        bare = dst + ".bare"
        shutil.copyfile(dst, bare)
        rules = rules_for(board)                    # the board's own netclass, not the 4-layer default
        closed = apply_jumpers(board, slug, tune_pairs.open_nets(dst), rules) if slug in JUMPERS else []
        if closed:
            pcbnew.ZONE_FILLER(board).Fill(board.Zones())
            pcbnew.SaveBoard(dst, board)             # open_pads() reads the file
        stitched = stitch_planes(board, dst, set(planes.values()), rules)
        # Last, the pads that are on no plane net and still isolated: a short track to the nearest
        # copper of the same net that a track clears the way to.
        joined = join_pads(board, dst, rules)
        if closed or stitched or joined:
            pcbnew.ZONE_FILLER(board).Fill(board.Zones())
            board.BuildConnectivity()
            pcbnew.SaveBoard(dst, board)
            after = rule_errors(dst)
            what = ", ".join(closed + [r + "." + n for r, n in stitched] + [r for r, _ in joined])
            if sum(after.values()) > sum(kinds.values()):
                print(f"{slug}: links on {what} broke a rule ({after}); removed")
                shutil.copyfile(bare, dst)
                board = pcbnew.LoadBoard(dst)
                board.BuildConnectivity()
                rule_errors(dst)
            else:
                kinds = after
                left = board.GetConnectivity().GetUnconnectedCount(False)
                print(f"{slug}: closed {what}; {left} connections left")
        os.remove(bare)
    kicad.render(dst)                               # routed/<board>_top.png and _bottom.png for the viewer
    tracks = [t for t in board.GetTracks()]
    vias = sum(1 for t in tracks if t.Type() == pcbnew.PCB_VIA_T)
    return dict(board=slug, routed="yes" if left == 0 else "partly", unrouted=left, tracks=len(tracks) - vias, vias=vias,
                violations="; ".join(f"{k} {n}" for k, n in sorted(kinds.items())) or "none")


def save(rows):
    """Merge rows into routed/status.csv, which the viewer reads live."""
    path = os.path.join(ROOT, "routed", "status.csv")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    # Boards are routed in parallel (one process each), and each merges its row into this file:
    # without a lock, two that finish together each write back the other's stale row.
    with open(path + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        old = {r["board"]: r for r in csv.DictReader(open(path))} if os.path.exists(path) else {}
        old.update({r["board"]: r for r in rows})
        with open(path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["board", "routed", "unrouted", "tracks", "vias", "violations"])
            w.writeheader()
            w.writerows(old[k] for k in BOARDS if k in old)


def main():
    args = sys.argv[1:]
    if args[:1] == ["--finish"]:                     # close links on boards already routed, without the router
        for slug in args[1:] or [n for n in BOARDS if os.path.exists(os.path.join(ROOT, "routed", n + ".kicad_pcb"))]:
            dst = os.path.join(ROOT, "routed", slug + ".kicad_pcb")
            row = finish(slug, pcbnew.LoadBoard(dst), dst, BOARDS[slug][1])
            save([row])
            print(f"{slug}: {row['routed']}, {row['unrouted']} connections left, rule check: {row['violations']}")
        return
    names = args or list(BOARDS)
    unknown = [n for n in names if n not in BOARDS]
    if unknown:
        raise SystemExit(f"unknown board {', '.join(unknown)}; choose from {', '.join(BOARDS)}")
    if not os.path.exists(JAR):
        raise SystemExit(f"Freerouting jar not found at {JAR}; set FREEROUTING_JAR")
    if subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True).returncode:
        raise SystemExit(f"container image {IMAGE} not found, or Docker is not running")
    minutes = int(os.environ.get("ROUTE_MINUTES", "20"))
    rows = []
    for slug in names:
        save([dict(board=slug, routed="running", unrouted="", tracks=0, vias=0, violations="")])
        row = route(slug, minutes)
        save([row])
        rows.append(row)
        print(f"{slug}: {row['routed']}, {row['unrouted']} connections left, {row['tracks']} track segments, "
              f"{row['vias']} vias, rule check: {row['violations']}")


if __name__ == "__main__":
    main()
