#!/usr/bin/env python3
"""Autoroute the generated boards with Freerouting and report what is left.

  make route            (needs the local uno-route container image and the Freerouting jar)

For each board in BOARDS: load the generated placement, add ground and power planes on inner
layers, export Specctra DSN, run Freerouting headless in the container, import the session, refill
the planes, save routed/<board>.kicad_pcb and run KiCad's rule check on it. The generated boards in
<board>/kicad/ are never modified. Results go to routed/status.csv.

After the router, three searches close what it left, each kept only if KiCad's rule check is no
worse for it: jumpers and plane vias (below), then a path search per open connection (tools/maze.py)
that can move one neighbouring net out of a boxed-in pad's way. finish() also gives each pair
stretch the width its distance to the partner asks for (size_pairs), sizes the supply copper for
its current (reinforce_rails), and adds a GND return via beside every via that changes between two
GND planes (return_vias; `route.py --returns <board>` runs that pass on a board already routed).

This is a first pass by an autorouter: it proves the placement can be connected within the design
rules. It does not length-match the differential pairs (tools/tune_pairs.py does that afterwards,
make tune) and nothing controls their impedance or coupling; those nets need a layout engineer's
pass before fabrication.
"""
import atexit
import csv
import fcntl
import io
import json
import math
import os
import shutil
import signal
import tempfile
import time
import re
import subprocess
import sys
from typing import NamedTuple

import pcbnew

import kicad
import maze
import tune_pairs
from model import PLANES, ROOT

_SNAPSHOT = {}            # board file -> the copy an interrupted run puts back, taken before its first save


def _write(dst, board):
    """Save a routed board, taking the copy an interrupted run puts back first. A run that is
    stopped after an hour of routing must not leave the half-routed board in routed/: the copy is
    taken before the first write and the exit hook below restores it unless the board's run
    reaches _keep()."""
    key = os.path.abspath(dst)
    if key not in _SNAPSHOT:
        bak = key + ".pre-run"
        if os.path.exists(key):
            shutil.copyfile(key, bak)
            _SNAPSHOT[key] = bak
        else:
            _SNAPSHOT[key] = None
    kicad.save_board(board, dst)


def _keep(dst):
    """A board's run finished: the copy taken before it is no longer needed."""
    bak = _SNAPSHOT.pop(os.path.abspath(dst), None)
    if bak and os.path.exists(bak):
        os.remove(bak)


def _put_back():
    """A run that failed or was stopped leaves every board it was writing as it found it."""
    for key, bak in list(_SNAPSHOT.items()):
        if bak and os.path.exists(bak):
            os.replace(bak, key)
    _SNAPSHOT.clear()


def _stop(signum, frame):
    raise SystemExit(f"stopped by signal {signum}; the boards being written are put back")


def _env_num(name, default, cast, low=None, high=None):
    """A number from the environment, or a sentence saying what is wrong with it: a bad setting is
    a typo in a shell, not a traceback from the middle of a route."""
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        value = cast(raw)
    except ValueError:
        raise SystemExit(f"{name} must be {'a whole number' if cast is int else 'a number'}, not {raw!r}")
    if (low is not None and value < low) or (high is not None and value > high):
        raise SystemExit(f"{name} must be between {low} and {high}, not {raw}")
    return value


def _flag(name, default="0"):
    """A 0/1 setting from the environment. A typo is a sentence, not a silently off switch: every
    use of these switches changes what a run may move, and 'ture' must not mean 'no'."""
    raw = os.environ.get(name, default)
    if raw not in ("0", "1"):
        raise SystemExit(f"{name} must be 0 or 1, not {raw!r}")
    return raw == "1"


atexit.register(_put_back)

JAR = os.environ.get("FREEROUTING_JAR", os.path.expanduser("~/.cache/uno/freerouting-1.9.0.jar"))
IMAGE = "uno-route"
# Two autorouters. Freerouting 1.9.0 is a jar run in the uno-route container; it routed all six released
# boards and reproduces them. Freerouting 2.6.0 (25 Nov 2026) runs natively, with no container: its
# command-line build for this machine, fetched as tools/images.sh says. A board named in ROUTER uses that
# version; ROUTE_ROUTER=1.9.0 or 2.6.0 picks one for a run.
CLI = os.environ.get("FREEROUTING_CLI", os.path.expanduser("~/.cache/uno-fr2/cli/freerouting-cli"))
# Empty: every released board, the capture board included, was routed with 1.9.0 and is reproduced with
# it. 2.6.0 is chosen for a board with ROUTE_ROUTER=2.6.0, or by naming it here for a trial.
ROUTER = {}
ROUTER_DEFAULT = "1.9.0"
# What 2.6.0 is told besides the two files and the passes (measured on the capture board, 29 Nov; see
# audit.md): no optimisation stage, one thread, no window, and nothing sent or written outside routed/.
CLI_FLAGS = ["--gui.enabled=false", "--router.optimizer.enabled=false", "--router.max_threads=1",
             "--usage_and_diagnostic_data.disable_analytics=true", "--logging.file.enabled=false"]
# 2.6.0 goes on line twice at its start: its usage analytics, which the flag above turns off, and a
# look at api.github.com for a newer release, which has no switch. Its HTTP is therefore pointed at a
# closed port of this machine (the discard port), and it opens no connection at all (watched with
# lsof on 29 Nov: two hosts without either, one with the flag alone, none with both).
CLI_OFFLINE = ["-Dhttps.proxyHost=127.0.0.1", "-Dhttps.proxyPort=9", "-Dhttp.proxyHost=127.0.0.1", "-Dhttp.proxyPort=9"]
CLI_PASSES = {}             # board -> passes for 2.6.0, where they differ from BOARDS' (which are 1.9.0's)


def router_for(slug):
    """The autorouter version a board is routed with: "1.9.0" or "2.6.0"."""
    version = os.environ.get("ROUTE_ROUTER") or ROUTER.get(slug, ROUTER_DEFAULT)
    if version not in ("1.9.0", "2.6.0"):
        raise SystemExit(f"unknown autorouter version {version}; 1.9.0 and 2.6.0 are known")
    return version


def router_missing(version):
    """Why the autorouter of this version cannot be started, or None if it can."""
    if version == "2.6.0":
        return None if os.path.isfile(CLI) and os.access(CLI, os.X_OK) else \
            f"Freerouting 2.6.0 not found at {CLI}; set FREEROUTING_CLI (tools/images.sh says where it comes from)"
    if not os.path.exists(JAR):
        return f"Freerouting jar not found at {JAR}; set FREEROUTING_JAR"
    if subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True).returncode:
        return f"container image {IMAGE} not found, or Docker is not running"
    return None


EDGE_TRACK = 0.30         # mm: tracks stay this far from the board edge (the rule is 0.25 mm)
# Extra clearance the router can be asked for, by layer count (or ROUTE_MARGIN in mm). It is off:
# 0.015 mm on the 4-layer cards left more connections open (GMSL2 9 instead of 4, HDMI 38 instead of
# 25) and the clearance errors it was meant to prevent did not come back without it.
ROUTER_MARGIN = {4: 0.0, 6: 0.0, 8: 0.0, 10: 0.0}
# One board routes to completion only with a hair more clearance in the router's copy: without it
# the GMSL1 coax track is laid tight around R13's ground pad and nothing can reach that pad. The
# margin is the router's alone; the result is still checked against the board's real rules.
# The capture board's router (2.6.0) reads one clearance per class from the Specctra file and knows
# nothing of the 0.09 mm pad-to-track rule the board adds in its .kicad_dru: at the netclass 0.075
# it laid 111 tracks 0.077 to 0.089 mm from pads, many between 0.5 mm-pitch lands where no 0.09 mm
# track fits (28 Dec). Given 0.015 mm more, its copy asks 0.09 mm of every pair and the tracks keep
# the rule; the board's own track-to-track minimum stays 0.075.
BOARD_MARGIN = {"uno_adp_gmsl": 0.005, "uno_capture": 0.015}
# The pad-to-track rule kicad.write_rules() adds to the BOARD_RULES boards (0.09 mm, above the 0.075 mm
# netclass). The router's copy gets it through BOARD_MARGIN; the stubs and fanout vias route.py places
# itself get it from track_fits(): at 0.075 mm it set six locked stubs 0.080 to 0.085 mm from a pad
# on the capture board (28 Dec), which the rule check then flagged.
PAD_TRACK_CLEAR = 0.09

# board -> (folder, planes as {inner layer: net} from model.PLANES, autorouter passes)
BOARDS = {
    "uno_adp_gmsl": ("camera-adapters", PLANES["uno_adp_gmsl"], 40),
    "uno_adp_hdmi": ("camera-adapters", PLANES["uno_adp_hdmi"], 30),
    # 20 passes: with 8, 10 or 14 one connection stays boxed in, a different one each time
    "uno_adp_gmsl12": ("camera-adapters", PLANES["uno_adp_gmsl12"], 20),
    "uno_compute": ("compute-board", PLANES["uno_compute"], 20),
    # few passes: the router only saves at the end, and each pass on this board takes many minutes
    "uno_capture": ("capture-board", PLANES["uno_capture"], 2),
    "uno_som": ("compute-board", PLANES["uno_som"], 20),
}

# Nets laid and locked before the autorouter, on boards where the crossing has no room left once
# everything else is routed: the 4-camera adapter's camera I2C bus runs from the power protector (U2)
# to the deserializer (U1), and four complete routes, the deep close and every via treatment left
# U2.14 stranded west of a wall of supply and SIO verticals on F.Cu and the DES picket on B.Cu. On
# the empty board the path is clear, so it is laid first and the router works around it.
PRE_ROUTE = {
    "uno_adp_gmsl": [("CAM_I2C0_SCL", ("U2", "14"), ("U1", "29"))],
    # The compute board's USB3 receive lanes were tried here: pre-laying one side pushed the open
    # onto its partner, and pre-laying both left four open against two from a plain route. They are
    # left to the autorouter and the close.
    "uno_compute": [],
    # The 12-camera card was tried with pre-routes too: five left 11 open and two shorts, two short
    # local links left 6 open and three shorts against 5 open for a plain route. All locked paths cut
    # the deserializer areas apart, so this card is left entirely to the router and the close.
    "uno_adp_gmsl12": [],
}


def pre_route(board, slug, rules, plane_layers):
    """Lay and lock the nets PRE_ROUTE names, before the autorouter runs."""
    todo = PRE_ROUTE.get(slug)
    if not todo:
        return
    blind = _blind_span(board)
    enabled = set(board.GetEnabledLayers().CuStack())
    for net, (ref_a, pin_a), (ref_b, pin_b), *rest in todo:
        pads = []
        for ref, pin in ((ref_a, pin_a), (ref_b, pin_b)):
            fp = board.FindFootprintByReference(ref)
            pads.append(next((p for p in fp.Pads() if p.GetNumber() == pin), None) if fp else None)
        if any(p is None for p in pads):
            print(f"{slug}: pre-route {net}: a pad is missing; left to the router")
            continue
        a = (pads[0].GetPosition().x / 1e6, pads[0].GetPosition().y / 1e6,
             [l for l in pads[0].GetLayerSet().CuStack() if l in enabled][:1])
        b = (pads[1].GetPosition().x / 1e6, pads[1].GetPosition().y / 1e6,
             [l for l in pads[1].GetLayerSet().CuStack() if l in enabled][:1])
        info = board.FindNet(net)
        cls = info.GetNetClassName() if info else ""
        width = class_widths(board, slug).get(cls)          # {layer id: mm}, its impedance
        if not width:
            classes = board.GetDesignSettings().m_NetSettings.GetNetclasses()
            nc = next((v for k, v in classes.items() if str(k) == cls), None)
            width = nc.GetTrackWidth() / 1e6 if nc else rules.track_w
        if rest:                                             # a branch that only needs a thinner line
            width = rest[0]
        path = maze.find(board, net, a, b, width, rules, plane_layers, sys.modules[__name__], blind=blind)
        if not path:
            print(f"{slug}: pre-route {net}: no path on the empty board; left to the router")
            continue
        maze.draw(board, net, path, width, rules, sys.modules[__name__], blind)
        for t in board.GetTracks():
            if t.GetNetname() == net:
                t.SetLocked(True)
        print(f"{slug}: pre-routed {net} from {ref_a}.{pin_a} to {ref_b}.{pin_b}: "
              f"{len(path)} points, locked; the router works around it")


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
    _hole_keepouts(board)


SUPPLY_VIA = (0.45, 0.2)          # mm: land and drill of the supply vias a board lists


POUR_CLEAR = 0.5                  # mm: the ground pour's clearance to other nets on the outer layers
POUR_EDGE = 0.35                  # mm the pour's outline stays inside the board edge


def pour_gnd(board):
    """A ground pour on both outer layers, added after routing. The inner planes carry the returns and
    the heat; the outer copper gives them surface to spread into and shields the tracks. KiCad fills it
    round every other net's copper at POUR_CLEAR. Returns the zones it added, for a caller that may
    have to take them out again."""
    box = board.GetBoardEdgesBoundingBox()
    info = board.FindNet("GND")
    if info is None:
        return []
    e = pcbnew.FromMM(POUR_EDGE)
    zones = []
    for layer in ("F.Cu", "B.Cu"):
        zone = pcbnew.ZONE(board)
        zone.SetLayer(board.GetLayerID(layer))
        zone.SetNet(info)
        outline = zone.Outline()
        outline.NewOutline()
        for x, y in ((box.GetLeft() + e, box.GetTop() + e), (box.GetRight() - e, box.GetTop() + e),
                     (box.GetRight() - e, box.GetBottom() - e), (box.GetLeft() + e, box.GetBottom() - e)):
            outline.Append(x, y)
        zone.SetPadConnection(pcbnew.ZONE_CONNECTION_FULL)
        zone.SetLocalClearance(pcbnew.FromMM(POUR_CLEAR))
        zone.SetMinThickness(pcbnew.FromMM(0.1))
        board.Add(zone)
        zones.append(zone)
    return zones


_MODELS = {}


def _supply(slug):
    """The board description, for the boards that list supply copper (Board.pours, Board.vias)."""
    if slug not in _MODELS:
        import adapters
        import capture
        import compute
        import som
        build = {"uno_capture": capture.build, "uno_compute": compute.build, "uno_som": som.build, "uno_adp_gmsl": adapters.gmsl,
                 "uno_adp_gmsl12": adapters.gmsl12, "uno_adp_hdmi": adapters.hdmi}.get(slug)
        _MODELS[slug] = build() if build else None
    return _MODELS[slug]


def _pad_box(pad):
    b = pad.GetBoundingBox()
    return b.GetLeft(), b.GetTop(), b.GetRight(), b.GetBottom()


def supply_copper(board, slug):
    """Lay the supply copper a board lists, before the router runs: one zone per area, a rule area
    over it that keeps the router's tracks out (so no signal can cut a path that carries amps),
    and the vias, locked. A via inside a pad is filled and capped. Returns the pads the areas
    connect, as (reference, pad object): the router is not asked to reach those.

    Nothing here is trusted: an area that covers another net's pad, or a via that comes out in
    one, stops the run with the list."""
    model = _supply(slug)
    if model is None or not (model.pours or model.vias or getattr(model, "floods", [])):
        return []
    X = lambda x: pcbnew.FromMM(kicad.OX + x)
    Y = lambda y: pcbnew.FromMM(kicad.OY + model.h - y)
    pads = [(fp.GetReference(), pad) for fp in board.GetFootprints() for pad in fp.Pads()
            if pad.GetNumber() or pad.GetDrillSize().x]
    wrong, joined = [], []
    groups = {}                                   # areas of one net on one layer that touch become one zone
    for layer, net, x0, y0, x1, y1 in model.pours:
        info, lid = board.FindNet(net), board.GetLayerID(layer)
        if info is None:
            raise SystemExit(f"{slug}: supply area on {layer} names {net}, which is not a net of the board")
        box = (X(x0), Y(y1), X(x1), Y(y0))
        for ref, pad in pads:
            l, t, r, btm = _pad_box(pad)
            if not pad.IsOnLayer(lid) or l >= box[2] or r <= box[0] or t >= box[3] or btm <= box[1]:
                continue
            if pad.GetNetname() != net:
                wrong.append(f"area {net} on {layer} ({x0}, {y0})-({x1}, {y1}) covers {ref}.{pad.GetNumber() or 'hole'} "
                             f"({pad.GetNetname() or 'no net'})")
            else:
                joined.append((ref, pad))
        mine = groups.setdefault((lid, net), [])
        touching = [g for g in mine if any(b[0] <= box[2] and box[0] <= b[2] and b[1] <= box[3] and box[1] <= b[3] for b in g)]
        for g in touching:
            mine.remove(g)
        mine.append([box] + [b for g in touching for b in g])
        keep = pcbnew.ZONE(board)
        keep.SetIsRuleArea(True)
        keep.SetDoNotAllowTracks(True)
        keep.SetDoNotAllowVias(False)
        keep.SetDoNotAllowZoneFills(False)
        keep.SetDoNotAllowPads(False)
        keep.SetDoNotAllowFootprints(False)
        keep.SetLayer(lid)
        o = keep.Outline()
        o.NewOutline()
        for x, y in ((box[0], box[1]), (box[2], box[1]), (box[2], box[3]), (box[0], box[3])):
            o.Append(x, y)
        board.Add(keep)
    # Where an area is no wider than its current needs, no via may stand in it at all: a zone gives
    # way to a via of another net, and the audit then finds the neck (the capture board's VCAM area
    # beside J2, 3.3 mm cut to 2.02 by one via, 27 Nov). The box is a rule area on the area's own
    # layer, so a blind via that ends above it is not kept out. Tracks it leaves to the area's own rule area.
    for layer, x0, y0, x1, y1 in getattr(model, "no_vias", []):
        keep = pcbnew.ZONE(board)
        keep.SetIsRuleArea(True)
        keep.SetDoNotAllowTracks(False)
        keep.SetDoNotAllowVias(True)
        keep.SetDoNotAllowZoneFills(False)
        keep.SetDoNotAllowPads(False)
        keep.SetDoNotAllowFootprints(False)
        keep.SetLayer(board.GetLayerID(layer))
        o = keep.Outline()
        o.NewOutline()
        for x, y in ((X(x0), Y(y1)), (X(x1), Y(y1)), (X(x1), Y(y0)), (X(x0), Y(y0))):
            o.Append(x, y)
        board.Add(keep)
    for (lid, net), mine in groups.items():
        for boxes in mine:
            zone = pcbnew.ZONE(board)
            zone.SetLayer(lid)
            zone.SetNet(board.FindNet(net))
            zone.SetAssignedPriority(1)
            o = zone.Outline()
            for box in boxes:
                o.NewOutline()
                for x, y in ((box[0], box[1]), (box[2], box[1]), (box[2], box[3]), (box[0], box[3])):
                    o.Append(x, y)
            o.Simplify()
            if o.OutlineCount() != 1:
                raise SystemExit(f"{slug}: the {net} areas on {board.GetLayerName(lid)} do not merge into one outline")
            zone.SetPadConnection(pcbnew.ZONE_CONNECTION_FULL)
            zone.SetLocalClearance(pcbnew.FromMM(0.1))
            zone.SetMinThickness(pcbnew.FromMM(0.1))
            zone.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_NEVER)
            board.Add(zone)
    # A flood is a supply spread over an inner layer that stays a routing layer: no keep-out, and the
    # drawn areas (priority 1) are cut out of it. A via into its copper connects a pad of its net.
    floods = {}
    for layer, net, x0, y0, x1, y1 in getattr(model, "floods", []):
        if board.FindNet(net) is None or not layer.startswith("In"):
            raise SystemExit(f"{slug}: a flood names {net} on {layer}: it must be a net of the board, on an inner layer")
        floods.setdefault((board.GetLayerID(layer), net), []).append((X(x0), Y(y1), X(x1), Y(y0)))
    for (lid, net), boxes in floods.items():
        zone = pcbnew.ZONE(board)
        zone.SetLayer(lid)
        zone.SetNet(board.FindNet(net))
        o = zone.Outline()
        for box in boxes:
            o.NewOutline()
            for x, y in ((box[0], box[1]), (box[2], box[1]), (box[2], box[3]), (box[0], box[3])):
                o.Append(x, y)
        o.Simplify()
        if o.OutlineCount() != 1:
            raise SystemExit(f"{slug}: the {net} flood on {board.GetLayerName(lid)} does not merge into one outline")
        zone.SetPadConnection(pcbnew.ZONE_CONNECTION_FULL)
        zone.SetLocalClearance(pcbnew.FromMM(0.1))
        zone.SetMinThickness(pcbnew.FromMM(0.1))
        board.Add(zone)
    for net, x, y, *size in model.vias:               # a via may name its own land and drill after its place
        land, drill = size or SUPPLY_VIA
        reach = pcbnew.FromMM(land / 2 + 0.1)
        rules = rules_for(board)._replace(via_d=land, via_drill=drill)
        info = board.FindNet(net)
        if info is None:
            raise SystemExit(f"{slug}: a supply via names {net}, which is not a net of the board")
        cx, cy, in_pad = X(x), Y(y), False
        for ref, pad in pads:
            l, t, r, btm = _pad_box(pad)
            if cx < l - reach or cx > r + reach or cy < t - reach or cy > btm + reach:
                continue
            if pad.GetNetname() != net:
                # the box is a first look; a round land a rule's clearance away is not in the via's way
                # (a via in the gap between four balls of a fine-pitch array, 0.08 mm from each land)
                if pad.GetNumber() and _dist(_pad_shape(pad), (pcbnew.ToMM(cx), pcbnew.ToMM(cy))) >= land / 2 + rules.clear:
                    continue
                wrong.append(f"via {net} at ({x}, {y}) comes out {ref}.{pad.GetNumber() or 'hole'} ({pad.GetNetname() or 'no net'})")
            elif l <= cx <= r and t <= cy <= btm:
                in_pad = True
        via = _add_via(board, info, pcbnew.ToMM(cx), pcbnew.ToMM(cy), rules)
        if in_pad:
            via.SetFillingMode(pcbnew.FILLING_MODE_FILLED)
            via.SetCappingMode(pcbnew.CAPPING_MODE_CAPPED)
        via.SetLocked(True)
    if wrong:
        raise SystemExit(f"{slug}: the supply copper runs into other nets:\n  " + "\n  ".join(sorted(set(wrong))))
    return joined


def supply_nets(slug):
    """Nets that have a supply area or a flood on an inner layer: a via into it connects a pad of one."""
    model = _supply(slug)
    return {net for layer, net, *_ in model.pours + getattr(model, "floods", []) if layer.startswith("In")} if model else set()


def flood_nets(slug):
    """Nets spread over an inner layer as a flood (Board.floods)."""
    model = _supply(slug)
    return {net for _, net, *_ in getattr(model, "floods", [])} if model else set()


def reaches_plane(board, net, x, y, own=None):
    """True if a through via of `net` at (x, y) mm lands in copper of its net on a layer other than
    `own`: inside a zone of the net there, and not inside another net's zone that is filled first
    (a drawn supply area lies on top of a flood)."""
    at = pcbnew.VECTOR2I(pcbnew.FromMM(x), pcbnew.FromMM(y))
    zones = [z for z in board.Zones() if not z.GetIsRuleArea() and z.GetLayer() != own]
    for z in zones:
        if z.GetNetname() == net and z.Outline().Contains(at) and not any(
                o.GetNetname() != net and o.GetLayer() == z.GetLayer() and o.GetAssignedPriority() > z.GetAssignedPriority()
                and o.Outline().Contains(at) for o in zones):
            return True
    return False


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


def _hole_keepouts(board, margin=0.25, own_margin=0.15):
    """The router does not keep clear of an unplated hole: on the compute board it ran a track 0.1 mm
    from the USB-C receptacle's peg hole on In6, and on another run GND tracks on the receptacle's own
    side (B.Cu) inside the 0.125 mm hole clearance. A rule area over each unplated hole keeps tracks and
    vias out: its drill radius plus `margin` on every other copper layer, plus `own_margin` on the part's
    own side, where its pads lie closer than `margin` (pads stay allowed, so they still connect)."""
    for fp in board.GetFootprints():
        own = pcbnew.B_Cu if fp.IsFlipped() else pcbnew.F_Cu
        for pad in fp.Pads():
            if pad.GetAttribute() != pcbnew.PAD_ATTRIB_NPTH or not pad.GetDrillSize().x:
                continue
            c = pad.GetPosition()
            drill = max(pad.GetDrillSize().x, pad.GetDrillSize().y) // 2
            # The sets are built layer by layer: LSET.AllCuMask() hands out a shared object, and taking
            # a layer out of that one takes it out of KiCad's own copper mask, after which bottom-layer
            # zones save without a net.
            others = pcbnew.LSET()
            for layer in board.GetEnabledLayers().CuStack():
                if layer != own:
                    others.AddLayer(layer)
            mine = pcbnew.LSET()
            mine.AddLayer(own)
            for layers, extra in ((others, margin), (mine, own_margin)):
                r = drill + pcbnew.FromMM(extra)
                keep = pcbnew.ZONE(board)
                keep.SetIsRuleArea(True)
                keep.SetDoNotAllowTracks(True)
                keep.SetDoNotAllowVias(True)
                keep.SetDoNotAllowZoneFills(False)
                keep.SetDoNotAllowPads(False)
                keep.SetDoNotAllowFootprints(False)
                keep.SetLayerSet(layers)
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


def _slug(board):
    """The board's name from its file: routed/uno_x.kicad_pcb -> uno_x."""
    return os.path.basename(board.GetFileName())[:-10]


class Rules(NamedTuple):
    clear: float
    track_w: float
    via_d: float
    via_drill: float
    hole_to_hole: float       # via centres, any net: two drills 0.25 mm apart, with margin
    hole_clear: float = 0.0   # drill edge to another net's copper: its own design rule
    pad_clear: float = 0.0    # track edge to another net's pad: the board's own rule when it has one (kicad.PAD_TRACK)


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
    pad_clear = PAD_TRACK_CLEAR if _slug(board) in kicad.BOARD_RULES else 0.0
    return Rules(nc.GetClearance() / 1e6, nc.GetTrackWidth() / 1e6, via, drill, drill + 0.3,
                 max(ds.m_HoleClearance / 1e6, 0.0), pad_clear)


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


def _pad_shape(p):
    """A pad as the search's copper shape. A round land is a circle, not the square around it: at a
    0.5 mm pitch the difference is 0.06 mm at the diagonal gap, which is the whole room a fanout via
    has. A custom pad is the box round its outline."""
    c, w, h = p.GetPosition(), p.GetSizeX() / 1e6, p.GetSizeY() / 1e6
    if p.GetShape() == pcbnew.PAD_SHAPE_CIRCLE and abs(w - h) < 1e-9:
        return ("c", c.x / 1e6, c.y / 1e6, w / 2)
    if p.GetShape() == pcbnew.PAD_SHAPE_CUSTOM:
        # The size of a custom pad is its anchor's, not its copper's: J3's mounting pads are 2.1 x
        # 1.95 mm round a 1 mm anchor, and every path searched for CAN1_RXD ran across one (24 Nov).
        box = p.GetBoundingBox()
        return ("r", ((box.GetX() + box.GetRight()) / 2e6, (box.GetY() + box.GetBottom()) / 2e6,
                      box.GetWidth() / 1e6, box.GetHeight() / 1e6, 1.0, 0.0))
    a = math.radians(p.GetOrientationDegrees())
    return ("r", (c.x / 1e6, c.y / 1e6, w, h, math.cos(a), -math.sin(a)))


def _copper(board, net, box, rules=FOUR_LAYER, skip=None, own_from=0.0):
    """Copper inside box, sorted for the search: other nets' shapes per copper layer, every pad
    whatever its net, and every via centre. A track or via for which skip(item) is true is left out:
    the path search prices that copper instead of forbidding it (maze.find, rip). With `own_from`,
    a pad of `net` itself whose smaller side is at least that many mm is not in the list of pads: a
    via may stand in it (the exposed pad of a package, for its thermal vias)."""
    x0, y0, x1, y1 = box
    inside = lambda x, y, r: x0 - r <= x <= x1 + r and y0 - r <= y <= y1 + r
    foreign, pads, vias = {}, [], []
    for f in board.GetFootprints():
        for p in f.Pads():
            c, w, h = p.GetPosition(), p.GetSizeX() / 1e6, p.GetSizeY() / 1e6
            if not p.GetNumber() or not inside(c.x / 1e6, c.y / 1e6, max(w, h)):
                continue                         # an un-numbered aperture is paste, not copper
            rect = _pad_shape(p)
            if not (own_from and p.GetNetname() == net and min(w, h) >= own_from):
                pads.append(rect)
            # Only other nets' pads are added as foreign copper: a pad that is both would be
            # tested twice, and the tighter pad keep-out would win.
            if p.GetNetname() != net:
                for layer in p.GetLayerSet().CuStack():
                    foreign.setdefault(layer, []).append(rect)
    for layer, zone_net, rect in supply_strips(board):
        if zone_net != net and inside(rect[0], rect[1], max(rect[2], rect[3])):
            foreign.setdefault(layer, []).append(("r", rect))
    for t in board.GetTracks():
        if skip is not None and skip(t):
            continue
        if t.Type() == pcbnew.PCB_VIA_T:
            c = t.GetPosition()
            if inside(c.x / 1e6, c.y / 1e6, rules.via_d):
                vias.append((c.x / 1e6, c.y / 1e6))
                if t.GetNetname() != net:
                    width = t.GetFrontWidth() / 2e6     # a via's width is per layer; every via starts on F.Cu
                    for layer in t.GetLayerSet().CuStack():      # a blind via is only on its span
                        foreign.setdefault(layer, []).append(("c", c.x / 1e6, c.y / 1e6, width))
        elif t.Type() == pcbnew.PCB_TRACE_T and t.GetNetname() != net:
            s, e = t.GetStart(), t.GetEnd()
            a, b = (s.x / 1e6, s.y / 1e6), (e.x / 1e6, e.y / 1e6)
            if _crosses(a, b, (x0 - 0.5, y0 - 0.5, x1 + 0.5, y1 + 0.5)):
                foreign.setdefault(t.GetLayer(), []).append(("s", a, b, t.GetWidth() / 2e6))
    return foreign, pads, vias


def _crosses(a, b, box):
    """True if the segment from a to b has a point inside box (x0, y0, x1, y1). Its two ends and its
    middle are not enough to ask: a coupled pair's straight run of 20 mm passed through a 5 mm box
    with all three outside, and four ground vias were placed on it (capture board, 25 Nov)."""
    t0, t1 = 0.0, 1.0
    for d, lo, hi, p in ((b[0] - a[0], box[0], box[2], a[0]), (b[1] - a[1], box[1], box[3], a[1])):
        if abs(d) < 1e-12:
            if p < lo or p > hi:
                return False
            continue
        u, v = (lo - p) / d, (hi - p) / d
        t0, t1 = max(t0, min(u, v)), min(t1, max(u, v))
        if t0 > t1:
            return False
    return True


SUPPLY_NARROW = 1.5           # mm: a supply area narrower than this is copper no other net's via may stand in


def supply_strips(board):
    """[(layer, net, rect)] for the narrow boxes of the supply copper supply_copper() laid: the
    searches treat them as that net's copper. A zone gives way to a via of another net, and a via
    in a strip a few tenths wide cuts it through or leaves a neck the audit does not measure (it
    takes a zone's fill as able to carry anything): on the compute board a +5V plane via stood in
    the 0.3 mm VBUS strip to two pins of the USB receptacle and left them unconnected (25 Nov). A
    wide area is left out: a via through it costs it nothing. The boxes are read from the rule areas
    supply_copper() puts over each (one layer, no tracks, vias allowed) and the zone under them."""
    zones = [z for z in board.Zones() if not z.GetIsRuleArea() and z.GetAssignedPriority() == 1]
    out = []
    for keep in board.Zones():
        if not keep.GetIsRuleArea() or not keep.GetDoNotAllowTracks() or keep.GetDoNotAllowVias() \
                or len(keep.GetLayerSet().CuStack()) != 1:
            continue
        b, layer = keep.GetBoundingBox(), keep.GetLayerSet().CuStack()[0]
        w, h = b.GetWidth() / 1e6, b.GetHeight() / 1e6
        if min(w, h) >= SUPPLY_NARROW:
            continue
        c = b.GetCenter()
        owner = next((z for z in zones if z.GetLayer() == layer and z.GetBoundingBox().Contains(c)
                      and z.Outline().Contains(c)), None)
        if owner is not None:
            out.append((layer, owner.GetNetname(), (c.x / 1e6, c.y / 1e6, w, h, 1.0, 0.0)))
    return out


def keepouts(board):
    """((x0, y0, x1, y1), no_via, no_track, copper layers) for every rule area on the board, including
    the ones a footprint carries. A track is kept out of an area only on the area's own layers: the
    rule area over a supply area on In3 says nothing about a stub on the top side above it.
    The search has to respect them: the fiducial clear areas forbid vias and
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
                    z.GetDoNotAllowVias(), z.GetDoNotAllowTracks(), set(z.GetLayerSet().CuStack())))
    return out


def _in_keepout(areas, p, mine, rules, layer=None):
    """True if point p, standing for a via or track of half-width `rules`, falls inside a rule area of
    kind `mine` ('via' or 'track'); a track on `layer` only inside an area that is on that layer.
    The keepout is honoured at the copper's edge, not its centre."""
    half = rules.via_d / 2 if mine == "via" else rules.track_w / 2
    for (x0, y0, x1, y1), no_via, no_track, *on in areas:
        if not (no_via if mine == "via" else no_track):
            continue
        if mine == "track" and layer is not None and on and layer not in on[0]:
            continue
        if x0 - half <= p[0] <= x1 + half and y0 - half <= p[1] <= y1 + half:
            return True
    return False


def via_fits(p, copper, edges, rules=FOUR_LAYER, areas=None, keep=PAD_KEEP):
    """A through via at p: clear of every other net on every layer, `keep` mm outside every pad, a
    drill's width from every other via, inside the board, outside every keepout, and its hole a rule's
    width from other copper."""
    foreign, pads, vias = copper
    x0, y0, x1, y1 = edges
    if not (x0 + EDGE_KEEP <= p[0] <= x1 - EDGE_KEEP and y0 + EDGE_KEEP <= p[1] <= y1 - EDGE_KEEP):
        return False
    if areas and _in_keepout(areas, p, "via", rules):
        return False
    if any(math.hypot(p[0] - vx, p[1] - vy) < rules.hole_to_hole for vx, vy in vias):
        return False
    if any(_dist(shape, p) < rules.via_d / 2 + keep for shape in pads):
        return False
    return all(_dist(shape, p) >= max(rules.via_d / 2 + rules.clear, rules.via_drill / 2 + rules.hole_clear)
               for shapes in foreign.values() for shape in shapes)


def track_fits(a, b, layer, copper, rules=FOUR_LAYER, areas=None):
    """A track of the board's width from a to b on layer, clear of every other net there and of
    every keepout that forbids tracks."""
    shapes = copper[0].get(layer, [])
    n = max(2, int(math.hypot(b[0] - a[0], b[1] - a[1]) / 0.03))
    points = [(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(n + 1)]
    if areas and any(_in_keepout(areas, p, "track", rules, layer) for p in points):
        return False
    for shape in shapes:
        # a foreign pad carries the board's pad-to-track rule when it is wider than the netclass clearance
        gap = rules.track_w / 2 + (max(rules.clear, rules.pad_clear) if shape[0] == "r" else rules.clear)
        if any(_dist(shape, p) < gap for p in points):
            return False
    return True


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
    return via


def _add_track(board, info, layer, a, b, rules=FOUR_LAYER):
    track = pcbnew.PCB_TRACK(board)
    track.SetStart(pcbnew.VECTOR2I(pcbnew.FromMM(a[0]), pcbnew.FromMM(a[1])))
    track.SetEnd(pcbnew.VECTOR2I(pcbnew.FromMM(b[0]), pcbnew.FromMM(b[1])))
    track.SetWidth(pcbnew.FromMM(rules.track_w))
    track.SetLayer(layer)
    track.SetNet(info)
    board.Add(track)
    return track


def _unconnected(path):
    try:
        with open(path, encoding="utf-8") as f:
            report = json.load(f)
    except (OSError, ValueError) as e:
        raise SystemExit(f"rule-check report {path} cannot be read: {e}") from None
    return report.get("unconnected_items", []), report


def _status_rows(path):
    """routed/status.csv as rows; a missing file is no rows."""
    if not os.path.exists(path):
        return []
    try:
        with open(path, newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))
    except (OSError, UnicodeDecodeError, csv.Error) as e:
        raise SystemExit(f"routed/status.csv cannot be read: {e}") from None


def open_pads(path):
    """[(reference, pin, net)] for every pad the rule check reports as unconnected."""
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "drc.json")
        subprocess.run([kicad.CLI, "pcb", "drc", "--format", "json", "--severity-all", "-o", out, path],
                       check=True, capture_output=True, timeout=1800)
        if not os.path.exists(out):
            raise SystemExit(f"kicad-cli pcb drc wrote no report for {path}")
        try:
            with open(out, encoding="utf-8") as f:
                report = json.load(f)
        except (OSError, ValueError) as e:
            raise SystemExit(f"kicad-cli pcb drc wrote a report {out} that cannot be read: {e}") from None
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
    coordinate, and the rule check runs again after. Copper the pad is already joined to is no
    target: a second track on top of the first closes nothing."""
    done = []
    board.BuildConnectivity()
    conn = board.GetConnectivity()
    for ref, pin, net in open_pads(path):
        fp = board.FindFootprintByReference(ref)
        pad = next((p for p in fp.Pads() if p.GetNumber() == pin and p.GetNetname() == net), None) if fp else None
        if pad is None or board.FindNet(net) is None:
            continue
        px, py = pad.GetPosition().x / 1e6, pad.GetPosition().y / 1e6
        mine = set(pad.GetLayerSet().CuStack())      # a track only touches the pad on one of its layers
        copper = _copper(board, net, (px - 3, py - 3, px + 3, py + 3), rules)
        others = []
        joined = {c.m_Uuid.AsString() for c in conn.GetConnectedItems(pad)}
        for t in board.GetTracks():
            if t.GetNetname() != net or t.m_Uuid.AsString() in joined:
                continue
            layers = (t.GetLayerSet().CuStack() if t.Type() == pcbnew.PCB_VIA_T else [t.GetLayer()])
            for layer in layers:
                others += [(t.GetStart().x / 1e6, t.GetStart().y / 1e6, layer),
                           (t.GetEnd().x / 1e6, t.GetEnd().y / 1e6, layer)]
        for f in board.GetFootprints():
            for q in f.Pads():
                if q is not pad and q.GetNetname() == net and q.GetNumber() and q.m_Uuid.AsString() not in joined:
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


def _fanout_fits(p, copper, edges, rules, areas=None):
    """Like via_fits, but the keep-out is the pad edge itself: a fanout via sits deliberately close to
    its own ball (0.10 mm from a 0.30 mm land), and to the three other balls around the gap."""
    foreign, pads, vias = copper
    x0, y0, x1, y1 = edges
    if not (x0 + EDGE_KEEP <= p[0] <= x1 - EDGE_KEEP and y0 + EDGE_KEEP <= p[1] <= y1 - EDGE_KEEP):
        return False
    if areas and _in_keepout(areas, p, "via", rules):          # an opening in the board, a fiducial
        return False
    if any(math.hypot(p[0] - vx, p[1] - vy) < rules.hole_to_hole for vx, vy in vias):
        return False
    if any(_dist(shape, p) < rules.via_d / 2 for shape in pads):
        return False
    return all(_dist(shape, p) >= rules.via_d / 2 + rules.clear for shapes in foreign.values() for shape in shapes)


# Ball arrays whose interior balls are served before the router runs: {board: [reference]}. Dogbones
# come first; a ball whose four diagonal squares are all blocked (a part under the array, a pad, the
# supply copper) then takes a via in the centre of its own land. The 0.25 mm land leaves 0.25 mm
# between two of them on the inner layers: room for one 0.09 mm track at 0.075 mm clearance each side.
# The via is filled and capped (IPC-4761 type VII), so the ball is soldered onto a flat plated
# surface; that is a fabrication requirement.
# The module frame needs it for nearly every ball (0.5 mm pitch, gaps shared with the plugs' pins).
# On the capture board the CSG324's 0.8 mm pitch gives most balls a dogbone, but its 15 x 15 mm array
# now covers part of the bottom-side decoupling ring and J1's corner: whichever balls those parts box
# in take the in-pad via instead.
VIA_IN_PAD = {"uno_som": ["U1"], "uno_capture": ["U1"]}
VIA_IN_PAD_SIZE = (0.25, 0.15)      # mm: land, drill. A 0.15 mm mechanical drill in a 1.0 mm board
# A board here has its in-pad vias blind, F.Cu to the layer named, so the layers below the array stay
# open for the tracks that cross under it. F.Cu to In3.Cu reaches the GND plane on In1 and signal
# layers In2 and In3. The board is built 4 + 4 by sequential lamination: the top four layers are
# drilled and plated as one sub-laminate. A ball whose net has planes only below the span (+3V3, on
# In6) keeps a through via, or it would not reach its plane. The module frame has its plugs under the
# module's pads, on the other side: a through via in a pad of the two inner rows would come out in a
# plug's pad. The capture board needs the span for its in-pad vias only: a dogbone square escapes to
# B.Cu, but the balls over J1's pads cannot (the via would come out on the connector), and neither
# can the balls whose squares the bottom-side decoupling blocks. Stopping those at In3 keeps their
# escape off B.Cu, which the CSI-2 lanes and J1's pins need there anyway.
VIA_IN_PAD_SPAN = {"uno_som": "In3.Cu", "uno_capture": "In3.Cu"}
# A board whose interior signal and supply balls get a through via in their own land (the board's
# smallest via, 0.20 mm land and 0.10 mm drill, F.Cu to B.Cu, filled and capped) and no dogbones: every
# ball then has its via at its own centre, on a 0.5 mm grid with one track's room between two of them on
# every layer, and no ball is left to a blind via because its neighbours took the diagonal gaps. Ground
# balls stop at the blind span (_fanout_stage). 0.10 mm through 1.2 mm is 12:1, the aspect the dogbones
# this replaces already had.
# No board uses it now: on the capture board a 2-pass autoroute left 191 open with it against 178 with
# dogbones, and it asks for 134 filled 12:1 vias (28 Nov). The path and its test stay.
VIA_IN_PAD_THROUGH = ()


def _power_like(net):
    """A supply or ground net: its ball keeps a dogbone, not a through via in its land."""
    return net == "GND" or net.startswith(("+", "VCAM", "VBUS", "VBAT")) or net.endswith(("_PWR", "_5V"))


def _array_grid(fp):
    """(pads, xs, ys) of a fine-pitch ball array, or None when the footprint is not one.

    0.8 mm is the loosest grid the dogbone scheme still holds on: the capture board's CSG324 has square
    0.40 mm lands, so the centre of a four-ball square is 0.57 mm from each ball, and a 0.15 mm-drill
    via there clears the lands. Every ball array on the boards is 0.4 to 0.8 mm; a footprint of
    rectangular pads (a QFN or a connector) leaves no gap and is dropped below by the pad-size test."""
    pads = [p for p in fp.Pads() if p.GetNumber()]
    if len(pads) < 16:
        return None
    xs = sorted({round(p.GetPosition().x / 1e6, 3) for p in pads})
    ys = sorted({round(p.GetPosition().y / 1e6, 3) for p in pads})
    if len(xs) < 4 or len(ys) < 4:
        return None
    px = min(b - a for a, b in zip(xs, xs[1:]))
    py = min(b - a for a, b in zip(ys, ys[1:]))
    if not (0 < px <= 0.81 and 0 < py <= 0.81):
        return None                              # not a ball array: a row of pads, or a connector
    return pads, xs, ys


def _outer_ring(pad, xs, ys):
    cx, cy = round(pad.GetPosition().x / 1e6, 3), round(pad.GetPosition().y / 1e6, 3)
    return min(abs(cx - xs[0]), abs(cx - xs[-1]), abs(cy - ys[0]), abs(cy - ys[-1])) < 1e-6


# Boards on which every interior ball of a plane net gets the blind via in its land before the
# dogbones are placed. On the frame the gaps between the module's pads are also the only places the
# plugs' inner-row pins under them can change layer, two pair pins to every 1.2 mm, and a dogbone
# for a ground ball took one of them: one pair pin was left open on three runs in a row (25 Nov). A blind
# via in the ball reaches its plane (GND on In1, VPH_PWR on In3) and leaves the gap free. Not on
# the capture board: under its 0.5 mm array the in-pad vias close the inner layers (see _route).
PLANE_BALLS_IN_PAD = ("uno_som",)


def via_in_pad(board, slug, size=VIA_IN_PAD_SIZE, skip=(), nets=None, through=False):
    """A filled and capped via in the centre of every netted interior ball of the arrays in
    VIA_IN_PAD that is not in `skip` (the balls a dogbone already serves), with no stub: the land is
    inside the ball's own. `nets` limits it to the balls of those nets. Blind to VIA_IN_PAD_SPAN where the
    board has one, through otherwise, or through for every ball when `through` (VIA_IN_PAD_THROUGH).
    Locked, so the router routes from them. The outer ring escapes outward and is left to the router.
    Returns (pads given a via, pads where another net's copper is in the way), each as "ref.pad"."""
    done, blocked = [], []
    own = rules_for(board)
    rules = own._replace(via_d=size[0], via_drill=size[1])
    stack = list(board.GetEnabledLayers().CuStack())
    span = VIA_IN_PAD_SPAN.get(slug)
    bottom = board.GetLayerID(span) if span else pcbnew.B_Cu
    if bottom not in stack:
        raise SystemExit(f"{slug}: VIA_IN_PAD_SPAN names {span}, which the board does not have")
    reach = set(stack[:stack.index(bottom) + 1])
    deep = _deep_nets(board, slug, BOARDS[slug][1] if slug in BOARDS else {})
    for ref in VIA_IN_PAD.get(slug, []):
        fp = board.FindFootprintByReference(ref)
        grid = _array_grid(fp) if fp else None
        if grid is None:
            raise SystemExit(f"{slug}: {ref} is not a fine-pitch array; VIA_IN_PAD is out of date")
        pads, xs, ys = grid
        for pad in pads:
            if not pad.GetNetname() or _outer_ring(pad, xs, ys) or f"{ref}.{pad.GetNumber()}" in skip:
                continue
            if nets is not None and pad.GetNetname() not in nets:
                continue
            if min(pad.GetSizeX(), pad.GetSizeY()) / 1e6 < size[0]:
                raise SystemExit(f"{slug}: {ref}.{pad.GetNumber()} is smaller than a {size[0]} mm via land")
            whole = through or bottom == pcbnew.B_Cu or pad.GetNetname() in deep
            if _pad_via(board, pad, rules, pcbnew.B_Cu if whole else bottom, set(stack) if whole else reach):
                done.append(f"{ref}.{pad.GetNumber()}")
            else:
                blocked.append(f"{ref}.{pad.GetNumber()}")
    return done, blocked


UNDER_PAD_THROUGH = ()     # boards with capacitors under the array whose pads stand on balls of their own net


def in_pad_refs(board, slug):
    """Every pad of the board's VIA_IN_PAD arrays, as "ref.pad"."""
    return [f"{ref}.{pad.GetNumber()}" for ref in VIA_IN_PAD.get(slug, [])
            for fp in [board.FindFootprintByReference(ref)] if fp for pad in fp.Pads()]


def _fanout_stage(board, slug, first=()):
    """The fanout before the autorouter: on a board in VIA_IN_PAD_THROUGH a via in the land of every
    interior signal ball first (through), then dogbones for every other interior ball and for the
    signal balls the in-pad via does not fit; on the others dogbones first, then in-pad vias for what a
    dogbone did not reach. `first` are balls that already have a via (PLANE_BALLS_IN_PAD). Returns
    (in-pad vias, blocked balls, dogbones), each a list of "ref.pad"."""
    rules = rules_for(board, smallest=True)
    # A ball with a pad of its own net over it on the other side (a capacitor under the array) gets a
    # through via in its land whatever the scheme: the pad covers the diagonal gaps a dogbone would use,
    # and a blind via would leave the pad on the far side of the board from its ball.
    under = [(pad.GetPosition(), pad.GetNetname()) for fp in board.GetFootprints() if fp.IsFlipped() for pad in fp.Pads()]
    joined = {f"{fp.GetReference()}.{pad.GetNumber()}" for ref in VIA_IN_PAD.get(slug, [])
              for fp in [board.FindFootprintByReference(ref)] if fp for pad in fp.Pads()
              if slug in UNDER_PAD_THROUGH and pad.GetNetname()
              and any(net == pad.GetNetname() and (at - pad.GetPosition()).EuclideanNorm() < pcbnew.FromMM(0.3) for at, net in under)}
    if slug in VIA_IN_PAD_THROUGH:
        # The balls of a net whose plane lies inside the blind span (ground, on In1) stop there: a through
        # via would reach nothing more and take a place on every layer below.
        planes = BOARDS[slug][1] if slug in BOARDS else {}
        shallow = {net for net in planes.values() if net not in _deep_nets(board, slug, planes)}
        # The via is the board's smallest (0.20 mm land, 0.10 mm drill), not VIA_IN_PAD_SIZE: with a 0.15 mm
        # drill in every land no track passes between two balls on any layer (drill edge to copper is
        # 0.125 mm by the board's rule, so a 0.09 mm track wants 0.245 mm from each via's centre and the
        # balls are 0.5 mm apart); on the board before routing six of ten balls tried had no way out (28 Nov).
        size = (rules.via_d, rules.via_drill)
        short, _ = via_in_pad(board, slug, size=size, skip=set(first) | joined, nets=shallow)
        first = list(first) + short
        in_pad, blocked = via_in_pad(board, slug, size=size, skip=set(first), through=True)
        in_pad = short + in_pad
        # A ball with a part under it on the other side (the capture board's J1 reaches under the array's
        # corner) cannot have a through via: its in-pad via stops at the blind span, as before.
        blind, blocked = via_in_pad(board, slug, size=size, skip=set(in_pad) | set(first))
        in_pad += blind
        pushed = fanout(board, rules, skip=set(in_pad) | set(first))
    else:
        skip = {ref for ref in set(in_pad_refs(board, slug)) - joined} if joined else set()
        own, _ = via_in_pad(board, slug, skip=set(first) | skip, through=True) if joined else ([], [])
        pushed = fanout(board, rules, skip=set(first) | set(own))
        in_pad, blocked = via_in_pad(board, slug, skip=set(pushed) | set(first) | set(own))
        in_pad = own + in_pad
    return in_pad, blocked, pushed


def fanout_gaps(slug, path):
    """The netted interior balls of a board's fine-pitch arrays that neither a via in their land nor a
    dogbone reaches, on the board as the generator wrote it. Such a ball has no copper off its own
    layer, and no search can close its connection later: make boards fails on any (28 Nov)."""
    board = pcbnew.LoadBoard(path)
    in_pad, blocked, pushed = _fanout_stage(board, slug)
    served = set(in_pad) | set(pushed)
    gaps = []
    for fp in board.GetFootprints():
        grid = _array_grid(fp)
        if grid is None:
            continue
        pads, xs, ys = grid
        px, py = min(b - a for a, b in zip(xs, xs[1:])), min(b - a for a, b in zip(ys, ys[1:]))
        if max(max(p.GetSizeX(), p.GetSizeY()) for p in pads) / 1e6 > min(px, py):
            continue                                  # like fanout: pads wider than the pitch leave no gap for a via
        for pad in pads:
            if pad.GetNetname() and not _outer_ring(pad, xs, ys) and f"{fp.GetReference()}.{pad.GetNumber()}" not in served:
                gaps.append(f"{fp.GetReference()}.{pad.GetNumber()}")
    return gaps


# Pads no ball fanout serves, on parts the router leaves open every run. On the 12-layer capture board
# the buck's +5V land (U32.7) has the +3V3 output cap over it on the top side, and R68.1's land has the
# FPGA's ball field over it, so a through via fits at neither centre. On the som the mezzanine's
# 0.4 mm-pitch ground lands (P2.7, P2.49, P3.66, P3.68) have no room for a via beside them: the
# 0.17 mm gap between two lands takes no 0.25 mm land and no track. A via at the edge of the land --
# one clearance from the neighbour, its annulus still over the pad, so no track between pad and via --
# serves each (5 Dec).
LAND_VIAS = {"uno_capture": [("U32", "7"), ("R68", "1")],
             "uno_som": [("P2", "7"), ("P2", "49"), ("P3", "66"), ("P3", "68")]}


def land_vias(board, slug, rules):
    """A through via, filled and capped, at the land of every pad in LAND_VIAS for the board: at the
    pad centre if it fits there, else at the nearest point whose annulus still touches the pad. `keep`
    is the rule's clearance, not PAD_KEEP: the via is meant to stand at the land's edge. Locked, so the
    router routes from it. Returns the pads served, as "ref.pad"."""
    served = []
    edges, areas = board_edges(board), keepouts(board)
    for ref, number in LAND_VIAS.get(slug, ()):
        fp = board.FindFootprintByReference(ref)
        pad = next((p for p in fp.Pads() if p.GetNumber() == number), None) if fp else None
        if pad is None or not pad.GetNetname():
            print(f"{slug}: land_vias names {ref}.{number}, which the board does not have")
            continue
        c = pad.GetPosition()
        cx, cy = c.x / 1e6, c.y / 1e6
        w, h = pad.GetSizeX() / 1e6, pad.GetSizeY() / 1e6
        copper = _copper(board, pad.GetNetname(), (cx - 1.5, cy - 1.5, cx + 1.5, cy + 1.5), rules,
                         own_from=min(w, h))
        n = int(max(w, h) / 0.05) + 2
        spots = []
        for i in range(-n, n + 1):
            for k in range(-n, n + 1):
                q = (round(cx + i * 0.05, 3), round(cy + k * 0.05, 3))
                dx = max(abs(q[0] - cx) - w / 2, 0.0)
                dy = max(abs(q[1] - cy) - h / 2, 0.0)
                if math.hypot(dx, dy) <= rules.via_d / 2:
                    spots.append((round(math.hypot(q[0] - cx, q[1] - cy), 3), q))
        spots.sort()
        spot = next((q for _, q in spots
                     if via_fits(q, copper, edges, rules, areas, keep=rules.clear)), None)
        if spot is None:
            print(f"{slug}: no room for a via at the land of {ref}.{number}; left open")
            continue
        via = _add_via(board, pad.GetNet(), *spot, rules)
        via.SetFillingMode(pcbnew.FILLING_MODE_FILLED)
        via.SetCappingMode(pcbnew.CAPPING_MODE_CAPPED)
        via.SetLocked(True)
        served.append(f"{ref}.{number}")
    return served


def _deep_nets(board, slug, planes):
    """The plane nets whose planes all lie below the board's blind span: a ball of one needs a
    through via to reach its plane."""
    span = VIA_IN_PAD_SPAN.get(slug)
    if not span:
        return set()
    stack = list(board.GetEnabledLayers().CuStack())
    reach = set(stack[:stack.index(board.GetLayerID(span)) + 1])
    return {net for net in planes.values()
            if not any(n == net and board.GetLayerID(layer) in reach for layer, n in planes.items())}


def _pad_via(board, pad, rules, bottom, on):
    """A filled and capped via in the centre of a pad, from the top layer to `bottom`, if no other
    net's copper is in its way on the layers `on` it meets; locked. Returns the via, or None.
    A through via meets the other side too: a part under the array (a decoupling capacitor, a
    connector) can have a pad of another net right where the via comes out."""
    p = (pad.GetPosition().x / 1e6, pad.GetPosition().y / 1e6)
    foreign = _copper(board, pad.GetNetname(), (p[0] - 1, p[1] - 1, p[0] + 1, p[1] + 1), rules)[0]
    if not all(_dist(shape, p) >= max(rules.via_d / 2 + rules.clear, rules.via_drill / 2 + rules.hole_clear)
               for layer, shapes in foreign.items() if layer in on for shape in shapes):
        return None
    via = _add_via(board, pad.GetNet(), *p, rules)
    if bottom != pcbnew.B_Cu:
        via.SetViaType(pcbnew.VIATYPE_BLIND)
        via.SetLayerPair(pcbnew.F_Cu, bottom)
    via.SetFillingMode(pcbnew.FILLING_MODE_FILLED)
    via.SetCappingMode(pcbnew.CAPPING_MODE_CAPPED)
    via.SetLocked(True)
    return via


def fanout(board, rules, skip=()):
    """Dogbone fanout for a fine-pitch ball array: a via in the diagonal gap beside every interior
    ball, with a short stub to it. Without it those balls are unreachable — the 0.20 mm channel
    between two 0.30 mm lands at 0.5 mm pitch takes no track and no through via — so the autorouter
    leaves them open however long it runs. A dogbone is the usual breakout of a 0.8 mm BGA too (Lattice
    gives 0.10 mm neck, 0.20 mm via land, 0.10 mm drill for its 256-ball FOWLP, FPGA-TN-02024-5.3 §4.6.1). Balls on the
    outer ring escape outward and are left to the router. Returns the pads served, as "ref.pad"."""
    added, taken = [], []
    edges, areas = board_edges(board), keepouts(board)
    for fp in board.GetFootprints():
        grid = _array_grid(fp)
        if grid is None:
            continue
        pads, xs, ys = grid
        pads = [p for p in pads if f"{fp.GetReference()}.{p.GetNumber()}" not in skip]   # via already in the pad
        px = min(b - a for a, b in zip(xs, xs[1:]))
        py = min(b - a for a, b in zip(ys, ys[1:]))
        if max(max(p.GetSizeX(), p.GetSizeY()) for p in pads) / 1e6 > min(px, py):
            continue                             # pads wider than the pitch leave no gap to put a via in
        for pad in pads:
            if not pad.GetNetname():
                continue                         # a ball the design leaves open: nothing to fan out
            cx, cy = round(pad.GetPosition().x / 1e6, 3), round(pad.GetPosition().y / 1e6, 3)
            if _outer_ring(pad, xs, ys):
                continue                         # outer ring: escapes outward, no via needed
            copper = _copper(board, pad.GetNetname(), (cx - 1.5, cy - 1.5, cx + 1.5, cy + 1.5), rules)
            layer = pad.GetLayerSet().CuStack()[0]
            info = board.FindNet(pad.GetNetname())
            for dx, dy in ((px / 2, py / 2), (px / 2, -py / 2), (-px / 2, py / 2), (-px / 2, -py / 2)):
                spot = (round(cx + dx, 3), round(cy + dy, 3))
                # Two neighbouring balls can want the same gap; a via already there is another net's.
                if any(math.hypot(spot[0] - q[0], spot[1] - q[1]) < rules.hole_to_hole for q in taken):
                    continue
                if _fanout_fits(spot, copper, edges, rules, areas) and \
                        track_fits((cx, cy), spot, layer, copper, rules, areas):
                    _add_via(board, info, *spot, rules, tented=True)
                    _add_track(board, info, layer, (cx, cy), spot, rules)
                    taken.append(spot)
                    added.append(f"{fp.GetReference()}.{pad.GetNumber()}")
                    break
    return added


# Pins that get an escape via before the router runs: {board: {reference: "pins"}}. The 12-camera
# card's deserializers face each other across 2.4 mm, and their CSI-2 outputs have to cross that
# channel and the next chip to reach P1. Left to the router, one CSI pin is boxed in by its
# neighbours' tracks on every run, whatever the number of passes, and nothing can free it afterwards:
# no via fits beside it any more. With its via placed first, the pin keeps a way to every layer.
# The HDMI card's micro-HDMI sockets have their even pins in a second row behind the first: the pads
# are 0.17 mm apart, so no track passes between them, and the only way out is a via in the strip
# between the pad and the socket body. Placed first, all five signal pins of each socket get one.
# The capture board's RS-232 chips have their +3V3 pin in the pad row 0.78 mm from the board edge,
# between two charge-pump pins whose tracks the router lays along that strip; on 24 Nov they took the
# only room for U9's plane via, and U9.14 was left open. Its via placed first keeps the spot.
# The capture board's J3.52 (GND, its plane via) and the CAN1/CAN9 RXD pins of U3/U7 were left open
# by every route: the router filled the room beside them. A via there gives the path search a start.
# The FPGA ends of those two nets, balls R1 (CAN9_RXD) and T6 (CAN1_RXD), are in the array's outer
# ring, which gets no dogbone and no in-pad via, and the router left them with no copper at all.
# Other nets' inner-layer tracks pass under both, so an in-pad via does not fit either.
def _capture_escapes():
    """The capture board's pins that get a via and a stub before the autorouter: each of them was closed
    in behind its neighbours' tracks at the end of one long route or another (24 to 28 Nov), and of the
    six balls and eleven J1 pins listed for the route of 27 Nov none was open at its end.
      U1   every ball of the outer ring that carries a signal line (the slow lines' balls change with
           the assignment in capture.py, so they are read from it), SPI_CS_N, the clock and JTAG among them;
      J1   its slow pins, between the camera pins and the supply areas, 0.4 mm apart, and its two ground
           pins under the array's corner, where the balls' vias leave a plane via no spot beside the pin;
      U3 to U7, U14 to U17, U8 and U9: the transceivers' logic pins, on the bottom side under J3's
           pad row, and the RS-485 bus pins;
      J3.52 a ground pin; U8.14 and U9.14 the +3V3 pin in the row nearest the edge.
    (The transceivers' capacitors C18 to C26 stand under the camera pairs' way east from J1; with their
    vias placed first CSI1_D1 no longer reached its pins as a coupled pair, so they are not listed.)"""
    import capture
    ring = sorted(ball for function, ball in capture.BALLS
                  if capture.ball_net(function) and not _power_like(capture.ball_net(function))
                  and capture.ball_net(function)[-2:] not in ("_P", "_N")            # a pair's sides stay as they are matched
                  and (ball[0] in (capture.BALL_ROWS[0], capture.BALL_ROWS[-1])
                       or ball[1:] in ("1", str(len(capture.BALL_ROWS)))))
    out = {"U1": " ".join(ring), "J1": "39 43 45 47 49 51 40 42 44 46 48 77 79", "J3": "52",
           "U8": "7 8 9 10 14", "U9": "7 8 9 10 14"}
    out.update({f"U{n}": "1 4 6 7" for n in (3, 4, 5, 6, 7, 14, 15, 16, 17)})
    out.update({f"U{n}": "2" for n in (30, 31, 32)})       # the converters' feedback pins: +3V3_FB stayed open on 28 Nov
    return out


ESCAPES = {"uno_capture": _capture_escapes(),
           # Also on that card: the I2C pins of its power protectors and the feedback pins of its two bucks,
           # one of each closed in by the router or the ground vias round it on a run of 25 Nov.
           "uno_adp_gmsl12": {**{ref: "31 32 35 36 39 40" for ref in ("U1", "U2", "U3")},
                              **{ref: "13 14" for ref in ("U4", "U5", "U6")}, "U8": "2", "U9": "2"},
           # (Its two ground pins in that row, 10 and 16, are not listed: with a via each first, four signal
           # pins of the four sockets found no spot of their own, 25 Nov.)
           "uno_adp_hdmi": {ref: "6 8 12 14 18" for ref in ("J10", "J11", "J12", "J13")},
           # The ideal diode's gate track is cut off by the VBAT_P area on B.Cu, and P1's low-speed
           # pins sit between the camera lanes and the supply pins: a via each lets them leave on an inner layer.
           # (The port controller's VBUS sense pin, U20.2, was listed here; compute.py's VBUS area takes it in now.)
           # J5's pin 63 (a camera lane) lies over the 3.8 V inductor's output pad on the other side, where no
           # through via of another net can stand: its via goes below the pad, 3.5 mm down a stub (ESCAPE_FAR).
           # Left to the router the pin was open on two of the runs of 25 Nov.
           # The receptacle's CC1, TX1- and D+ contacts and the I2C pull-up beside it were the five links left
           # open on the route of 30 Nov (a different handful on each of three runs, always at J7).
           # The three TPS54560s: the VBAT_P strip on B.Cu runs along the converter's left pins 0.1 mm
           # from their pads and the channel between the pins and the exposed pad closes the other side,
           # so pins 1 (BOOT), 3 (EN) and 4 (RT) leave through a via in the gap between pins first; 5
           # (FB) and 6 (COMP) face the switch-node copper the same way.
           "uno_compute": {"Q1": "4", "U1": "5", "P1": "40 42 44 45", "J5": "63", "J7": "A3 A6 B5",
                           **{ref: "1 3 4 5 6" for ref in ("U2", "U3", "U4")}},
           # The protector's I2C data pin faces the deserializer across 1.2 mm; the router closed that channel (25 Nov).
           # So did the track to its fourth camera's supply pin, on the side that faces the coax filters.
           "uno_adp_gmsl": {"U2": "13 19"},
           # The module's outer-ring SDIO data pad between two in-pad-via neighbours was boxed in.
           # The camera pairs' pins of plug P2 are its inner row, under the module's pad rows: each gets its
           # via in a gap between the module's pads first. Left to the router, one of them was open on
           # five of the runs of 25 Nov, a different one each time.
           # 30 and 40 are the SPI clock and the interrupt, open on 2 Dec
           "uno_som": {"U1": "33", "P2": " ".join(str(n) for i in range(12) for n in (6 * i + 3, 6 * i + 5)) + " 30 40"}}


ESCAPE_FAR = 4.0              # mm an escape via may stand from its pin when no spot beside the pin is free


def escape(board, slug, rules):
    """A via beside each pin listed in ESCAPES, with a stub to it, searched like a stitch via: the
    nearest spot where the via and a straight track to it clear everything; with none beside the
    pin (a pad of another net under it on the other side), the nearest within ESCAPE_FAR. Locked,
    so the router routes from them instead of taking them away. Returns the number added."""
    added, edges, areas = 0, board_edges(board), keepouts(board)
    for ref, pins in ESCAPES.get(slug, {}).items():
        fp = board.FindFootprintByReference(ref)
        for pad in fp.Pads() if fp else []:
            net = pad.GetNetname()
            if pad.GetNumber() not in pins.split() or not net:
                continue
            x, y = pad.GetPosition().x / 1e6, pad.GetPosition().y / 1e6
            reach = 0.8 + max(pad.GetSizeX(), pad.GetSizeY()) / 2e6
            layer = pad.GetLayerSet().CuStack()[0]
            copper = _copper(board, net, (x - reach - 1, y - reach - 1, x + reach + 1, y + reach + 1), rules)
            spots, used = via_spots(x, y, reach, layer, copper, edges, rules, areas), rules
            if not spots:
                # under a fine-pitch array on the other side: a gap between the array's pads, with the
                # small via and the keep-out a dogbone has there (fanout)
                small = rules_for(board, smallest=True)
                around = _copper(board, net, (x - reach - 1, y - reach - 1, x + reach + 1, y + reach + 1), small)
                n = int(reach / STEP)
                spots = sorted((math.hypot(i, k) * STEP, p) for i in range(-n, n + 1) for k in range(-n, n + 1)
                               for p in [(round(x + i * STEP, 3), round(y + k * STEP, 3))]
                               if not pad.HitTest(pcbnew.VECTOR2I(pcbnew.FromMM(p[0]), pcbnew.FromMM(p[1])))
                               and _fanout_fits(p, around, edges, small, areas) and track_fits((x, y), p, layer, around, small, areas))
                used = small if spots else rules
            if not spots:
                far = ESCAPE_FAR
                spots = via_spots(x, y, far, layer, _copper(board, net, (x - far - 1, y - far - 1, x + far + 1, y + far + 1), rules),
                                  edges, rules, areas)
            if not spots:
                print(f"{slug}: no room for an escape via beside {ref}.{pad.GetNumber()}")
                continue
            info = board.FindNet(net)
            _add_via(board, info, *spots[0][1], used, tented=used is not rules).SetLocked(True)
            _add_track(board, info, layer, (x, y), spots[0][1], rules).SetLocked(True)
            added += 1
    return added


# Boards on which every surface pad of a plane net gets its way into the plane before the router runs.
# With plane layers closed to tracks the router left one to five such pads open on each of them
# (25 Nov): it had run other nets' tracks round the pad, and afterwards no via fits beside it.
PLANE_FIRST = ("uno_adp_gmsl", "uno_adp_gmsl12", "uno_adp_hdmi", "uno_compute", "uno_som", "uno_capture")
# ... after its pairs, not before, on the board whose pairs are laid first as coupled runs across the
# whole board: its twelve camera pairs take their corridors from J1 to J2 before 280 ground vias stand in them.
# The HDMI card too: its twelve CSI pairs run from the retimers to P1 (25 Nov, 6 laid coupled, card released).
PAIRS_BEFORE_PLANE_VIAS = ("uno_capture", "uno_adp_hdmi")
# Supply nets drawn as a strip on an outer layer whose pads on the other side get a via into the strip
# where one lands in it, like a plane pad. No board has one now: the capture board's 5 V ran along the
# top side over the converters on the bottom side while it had eight layers.
STRIP_VIAS = {}
PLANE_REACH = 0.8             # mm beyond the pad that its plane via may stand
# ... and this much further when the nearest spot lies in the field of a fine-pitch array. The gaps
# between an array's pads are the only places its own pads can change layer: on the frame a plug's
# ground pin under the module's pad rows took the gap a pair pin beside it needed, and that pin was
# left open on three runs in a row (25 Nov). A spot outside the field is taken if there is one this near.
PLANE_FAR = 0.8
# Boards whose build already has filled and capped vias in pads (the frame's module pads, the compute
# board's supply vias): a plane pad with no spot beside it gets its via in the pad, and a pad of a
# fine-pitch row (narrower than PLANE_FINE) gets it there first, because the strip beside such a row
# is the only way out for the row's signal pins. (Left to the router when no via fits in the pad,
# the frame's inner-row ground pins were boxed in: three connections open instead of one or none.)
PLANE_IN_PAD = ("uno_som", "uno_compute")
# Boards on the capture board's build (filled and capped vias are part of it) where a plane pad gets
# a via in its land only when no spot beside it is free: the HDMI card's sockets have ground pins in
# the second row whose only strip the signal pins' escape vias take.
PLANE_IN_PAD_LAST = ("uno_adp_hdmi", "uno_adp_gmsl12")
PLANE_FINE = 0.3
# The exposed pad of a package is ground, and a via in it is a thermal via, which the package's maker
# asks for anyway. A plane pad with no spot of its own (a decoupling capacitor on the other side,
# under the package) may put its via inside such a pad of its net: from this size up.
EXPOSED_PAD = 2.0


def _plane_pad_via(board, pad, rules, copper, edges, areas):
    """A filled and capped through via in the centre of a plane net's pad, if the pad is wide enough
    for its land, it keeps the drills' distance from every other via and the board's edge, no rule
    area forbids it and no other net's copper is in its way on any layer. The via, or None."""
    p = (pad.GetPosition().x / 1e6, pad.GetPosition().y / 1e6)
    if min(pad.GetSizeX(), pad.GetSizeY()) / 1e6 < rules.via_d:
        return None
    if not (edges[0] + EDGE_KEEP <= p[0] <= edges[2] - EDGE_KEEP and edges[1] + EDGE_KEEP <= p[1] <= edges[3] - EDGE_KEEP):
        return None
    if _in_keepout(areas, p, "via", rules) or any(math.hypot(p[0] - vx, p[1] - vy) < rules.hole_to_hole for vx, vy in copper[2]):
        return None
    return _pad_via(board, pad, rules, pcbnew.B_Cu, set(board.GetEnabledLayers().CuStack()))


def plane_vias(board, planes, rules, skip=(), reach=PLANE_REACH, in_pad=False, fine_first=True, lands=None):
    """A via into the plane for every surface pad of a plane net, with a straight stub from the pad,
    before the router runs: the narrowest pads first, since a fine-pitch row has the fewest places.
    A pad with no spot of its own shares the via placed for a neighbour, if a straight track joins
    the two; only then, because the long stub of a shared via is a wall on the pad's layer (on the
    4-layer card three such stubs closed a capacitor of another net in under the deserializer). Searched
    like an escape via (the nearest spot where the via and its stub clear everything; the class's
    via first, then the board's smallest) and locked, so the router routes round them and has none
    of these pads left to reach. With `in_pad` a pad may get a filled and capped via in its own land:
    a fine-pitch pad first of all with `fine_first`, any pad when no spot beside it is free. `skip`
    holds (reference, pad number, x, y) of pads something else connects. `lands(net, (x, y))` says
    whether a via there reaches the net's copper: a net spread over part of a routing layer (a flood)
    is not under every spot, as a plane is.
    Returns (pads given a way, pads with no spot), each as "ref.pad"."""
    nets, done, none = set(planes.values()), [], []
    edges, areas, small = board_edges(board), keepouts(board), rules_for(board, smallest=True)
    todo = []
    board.BuildConnectivity()
    conn = board.GetConnectivity()
    for fp in board.GetFootprints():
        for pad in fp.Pads():
            c = pad.GetPosition()
            if pad.GetNetname() in nets and pad.GetNumber() and not pad.GetDrillSize().x \
                    and (fp.GetReference(), pad.GetNumber(), c.x, c.y) not in skip \
                    and not any(isinstance(i, pcbnew.PCB_TRACK) for i in conn.GetConnectedItems(pad)):
                todo.append((min(pad.GetSizeX(), pad.GetSizeY()), fp.GetReference(), pad.GetNumber(), c.x, c.y, pad))
    fields = []                                   # the pad fields of the fine-pitch arrays
    for fp in board.GetFootprints():
        grid = _array_grid(fp)
        if grid:
            fields.append((grid[1][0] - 0.3, grid[2][0] - 0.3, grid[1][-1] + 0.3, grid[2][-1] + 0.3))
    crowded = lambda p: any(x0 <= p[0] <= x1 and y0 <= p[1] <= y1 for x0, y0, x1, y1 in fields)
    placed = {}                                   # net -> [(x, y)] of the vias this pass and the ones before it placed
    for t in board.GetTracks():
        if t.Type() == pcbnew.PCB_VIA_T and t.GetNetname() in nets and t.GetViaType() == pcbnew.VIATYPE_THROUGH:
            placed.setdefault(t.GetNetname(), []).append((t.GetPosition().x / 1e6, t.GetPosition().y / 1e6))
    for _, ref, number, _, _, pad in sorted(todo, key=lambda row: row[:5]):
        net, info = pad.GetNetname(), pad.GetNet()
        x, y = pad.GetPosition().x / 1e6, pad.GetPosition().y / 1e6
        far = reach + max(pad.GetSizeX(), pad.GetSizeY()) / 2e6
        layer = pad.GetLayerSet().CuStack()[0]
        if any(pad.HitTest(pcbnew.VECTOR2I(pcbnew.FromMM(vx), pcbnew.FromMM(vy))) for vx, vy in placed.get(net, [])):
            continue                              # a via in the pad already: supply copper, an array's fanout
        box = (x - far - 1, y - far - 1, x + far + 1, y + far + 1)
        copper = _copper(board, net, box, rules)
        near = sorted((math.hypot(vx - x, vy - y), (vx, vy)) for vx, vy in placed.get(net, [])
                      if math.hypot(vx - x, vy - y) <= far)
        fine = in_pad and fine_first and min(pad.GetSizeX(), pad.GetSizeY()) / 1e6 < PLANE_FINE
        spot = None
        for inside in (True, False) if fine else (False, True):
            if inside:
                if in_pad and _plane_pad_via(board, pad, small, _copper(board, net, box, small), edges, areas):
                    spot = (x, y)
            else:
                sizes = (rules, small) if small.via_d < rules.via_d else (rules,)
                for trial, own in [(t, 0.0) for t in sizes] + [(t, EXPOSED_PAD) for t in sizes]:
                    around = _copper(board, net, box, trial, own_from=own)
                    spots = [sp for sp in via_spots(x, y, far, layer, around, edges, trial, areas) if not lands or lands(net, sp[1])]
                    if crowded((x, y)) and (not spots or crowded(spots[0][1])):
                        wide = (x - far - PLANE_FAR - 1, y - far - PLANE_FAR - 1, x + far + PLANE_FAR + 1, y + far + PLANE_FAR + 1)
                        clear = [sp for sp in via_spots(x, y, far + PLANE_FAR, layer, _copper(board, net, wide, trial, own_from=own),
                                                        edges, trial, areas) if not crowded(sp[1]) and (not lands or lands(net, sp[1]))]
                        spots = clear or spots
                    if spots:
                        spot = spots[0][1]
                        via = _add_via(board, info, *spot, trial)
                        via.SetLocked(True)
                        if own:                           # in an exposed pad: filled and capped, like every via in a pad
                            via.SetFillingMode(pcbnew.FILLING_MODE_FILLED)
                            via.SetCappingMode(pcbnew.CAPPING_MODE_CAPPED)
                        break
            if spot is not None:
                placed.setdefault(net, []).append(spot)
                break
        if spot is None:
            spot = next((p for _, p in near if track_fits((x, y), p, layer, copper, rules, areas)), None)
        if spot is None:
            none.append(f"{ref}.{number}")
            continue
        if spot != (x, y):
            _add_track(board, info, layer, (x, y), spot, rules).SetLocked(True)
        done.append(f"{ref}.{number}")
    return done, none


RE_ESCAPE_MARGIN = 0.05       # mm beyond the rule's clearance that copper in the way of a late escape is cleared by
# Nets whose track under a fine-pitch array a late escape may take as well. The capture board's
# RS485_DE4 leaves ball R3 on In2 straight under R2 and R1 and ends 6 um inside the array's margin,
# so it counted as fanout; it is a routed track like any other, and the only copper that may not
# move between ball R1 (CAN9_RXD, open on every route) and a via in its pad.
RE_ESCAPE_ALSO = {"uno_capture": {"RS485_DE4"}}


def _in_way(t, p, stub, layer, rules, margin):
    """Whether track or via t stands where a through via at p, or a track on `layer` along `stub`,
    would go: within the clearance the rules ask of the two, plus margin."""
    keep = max(rules.via_d / 2 + rules.clear, rules.via_drill / 2 + rules.hole_clear) + margin
    on_stub = rules.track_w / 2 + rules.clear + margin
    n = max(2, int(math.hypot(stub[1][0] - stub[0][0], stub[1][1] - stub[0][1]) / 0.03))
    points = [(stub[0][0] + (stub[1][0] - stub[0][0]) * i / n, stub[0][1] + (stub[1][1] - stub[0][1]) * i / n)
              for i in range(n + 1)]
    if t.Type() == pcbnew.PCB_VIA_T:
        c = t.GetPosition()
        shape = ("c", c.x / 1e6, c.y / 1e6, t.GetFrontWidth() / 2e6)
        if math.hypot(p[0] - shape[1], p[1] - shape[2]) < rules.hole_to_hole + margin:
            return True
        on = layer in t.GetLayerSet().CuStack()
    else:
        s, e = t.GetStart(), t.GetEnd()
        shape = ("s", (s.x / 1e6, s.y / 1e6), (e.x / 1e6, e.y / 1e6), t.GetWidth() / 2e6)
        on = t.GetLayer() == layer
    return _dist(shape, p) < keep or (on and any(_dist(shape, q) < on_stub for q in points))


def _late_pad_via(board, slug, ref, pad, movable, margin):
    """For a ball of a VIA_IN_PAD array with no room for a via beside it: the via in its pad that
    via_in_pad() gives the interior balls (blind to VIA_IN_PAD_SPAN where the board has one), if
    every piece of other nets' copper in its way is one `movable` allows. Those pieces are taken
    away, with what of their nets then leads nowhere. Returns their nets, or None with the board
    unchanged."""
    if ref not in VIA_IN_PAD.get(slug, []) or min(pad.GetSizeX(), pad.GetSizeY()) / 1e6 < VIA_IN_PAD_SIZE[0]:
        return None
    rules = rules_for(board)._replace(via_d=VIA_IN_PAD_SIZE[0], via_drill=VIA_IN_PAD_SIZE[1])
    stack = list(board.GetEnabledLayers().CuStack())
    span = VIA_IN_PAD_SPAN.get(slug)
    bottom = board.GetLayerID(span) if span else pcbnew.B_Cu
    on = set(stack[:stack.index(bottom) + 1])
    net, p = pad.GetNetname(), (pad.GetPosition().x / 1e6, pad.GetPosition().y / 1e6)
    keep = max(rules.via_d / 2 + rules.clear, rules.via_drill / 2 + rules.hole_clear)
    fixed = _copper(board, net, (p[0] - 1, p[1] - 1, p[0] + 1, p[1] + 1), rules, skip=movable)[0]
    if any(_dist(shape, p) < keep for layer, shapes in fixed.items() if layer in on for shape in shapes):
        return None
    way = []
    for t in board.GetTracks():
        if not movable(t):
            continue
        if t.Type() == pcbnew.PCB_VIA_T:
            c = t.GetPosition()
            shape, layers = ("c", c.x / 1e6, c.y / 1e6, t.GetFrontWidth() / 2e6), set(t.GetLayerSet().CuStack())
        else:
            a, b = t.GetStart(), t.GetEnd()
            shape, layers = ("s", (a.x / 1e6, a.y / 1e6), (b.x / 1e6, b.y / 1e6), t.GetWidth() / 2e6), {t.GetLayer()}
        if layers & on and _dist(shape, p) < keep + margin:
            way.append(t)
    nets = sorted({t.GetNetname() for t in way})
    _drop(board, way)
    _drop(board, _stranded(board, set(nets)))
    return nets if _pad_via(board, pad, rules, bottom, on) else None


def re_escape(board, slug, rules, pins=None, margin=RE_ESCAPE_MARGIN):
    """On a board already routed: the escape via of each ESCAPES pin (or of `pins`, {ref: "pin ..."})
    that has none, at the spot the pre-route board had for it. The router's tracks and vias of other
    nets that stand there are taken away, the fewest a spot needs, with what of their nets then leads
    nowhere; the path search (maze_close) joins those nets again. Copper of the pin's own net and
    anything locked stays. So a pin listed after the board was routed gets its via without a new
    route of the whole board. A ball of a via-in-pad array with no spot beside it gets the via in
    its pad instead (_late_pad_via). Returns [(ref.pin, nets whose copper was taken away)]."""
    done, edges, areas = [], board_edges(board), keepouts(board)
    for ref, numbers in (ESCAPES.get(slug, {}) if pins is None else pins).items():
        fp = board.FindFootprintByReference(ref)
        for pad in fp.Pads() if fp else []:
            net = pad.GetNetname()
            if pad.GetNumber() not in numbers.split() or not net:
                continue
            x, y = pad.GetPosition().x / 1e6, pad.GetPosition().y / 1e6
            reach = 0.8 + max(pad.GetSizeX(), pad.GetSizeY()) / 2e6
            if any(t.Type() == pcbnew.PCB_VIA_T and t.IsLocked() and t.GetNetname() == net
                   and math.hypot(t.GetPosition().x / 1e6 - x, t.GetPosition().y / 1e6 - y) <= reach + 0.01
                   for t in board.GetTracks()):
                continue                              # placed before routing, or by an earlier run
            layer = pad.GetLayerSet().CuStack()[0]
            box = (x - reach - 1, y - reach - 1, x + reach + 1, y + reach + 1)
            # What the push search may move, and nothing else: no plane, pair, wide net, locked
            # copper or array fanout. Taking a pair's track would undo its matching.
            held = set() if _flag("ROUTE_MOVE_PAIRS") else _pair_nets(board)     # see finish()
            may = _rippable(board, set(BOARDS.get(slug, ("", {}))[1].values()) | held | {net})
            also = RE_ESCAPE_ALSO.get(slug, set())
            movable = lambda t: t.GetNetname() != net and (may(t) or (
                t.GetNetname() in also and t.Type() == pcbnew.PCB_TRACE_T and not t.IsLocked()))
            best = None
            for far in (reach, ESCAPE_FAR):               # beside the pin, or as far off as escape() may go
                box = (x - far - 1, y - far - 1, x + far + 1, y + far + 1)
                spots = via_spots(x, y, far, layer, _copper(board, net, box, rules, skip=movable), edges, rules, areas)
                near = [t for t in board.GetTracks() if movable(t) and _in_way(t, (x, y), ((x, y), (x, y)), layer,
                                                                               rules, far + 1)]
                for distance, p in spots:
                    way = [t for t in near if _in_way(t, p, ((x, y), p), layer, rules, margin)]
                    if best is None or len(way) < len(best[1]):
                        best = (p, way)
                    if not way:
                        break
                if best is not None:
                    break
            if best is None:
                nets = _late_pad_via(board, slug, ref, pad, movable, margin)
                if nets is None:
                    print(f"{slug}: no room for an escape via beside {ref}.{pad.GetNumber()}: copper that may not "
                          "move (plane, pair, wide or locked) is in the way of every spot")
                else:
                    done.append((f"{ref}.{pad.GetNumber()}", nets))
                continue
            p, way = best
            nets = sorted({t.GetNetname() for t in way})
            _drop(board, way)
            _drop(board, _stranded(board, set(nets)))
            info = board.FindNet(net)
            _add_via(board, info, *p, rules).SetLocked(True)
            _add_track(board, info, layer, (x, y), p, rules).SetLocked(True)
            done.append((f"{ref}.{pad.GetNumber()}", nets))
    return done


def _on_pad(t, pad, rules, margin):
    """Whether track or via t of another net is on a layer of `pad` and closer to it than the rules
    allow, plus margin."""
    shape, layers = _pad_shape(pad), pad.GetLayerSet().CuStack()
    if t.Type() == pcbnew.PCB_VIA_T:
        c = t.GetPosition()
        keep = max(t.GetFrontWidth() / 2e6 + rules.clear, rules.via_drill / 2 + rules.hole_clear) + margin
        return any(la in layers for la in t.GetLayerSet().CuStack()) and _dist(shape, (c.x / 1e6, c.y / 1e6)) < keep
    if t.GetLayer() not in layers:
        return False
    s, e = t.GetStart(), t.GetEnd()
    n = max(1, int(math.hypot(e.x - s.x, e.y - s.y) / 1e6 / 0.03))
    keep = t.GetWidth() / 2e6 + rules.clear + margin
    return any(_dist(shape, ((s.x + (e.x - s.x) * i / n) / 1e6, (s.y + (e.y - s.y) * i / n) / 1e6)) < keep
               for i in range(n + 1))


def sync_placement(board, path, rules=None, fixed=(), margin=RE_ESCAPE_MARGIN):
    """On a board already routed: move each part whose place, side or rotation in the generated
    placement file `path` (<folder>/<board>_pos.csv) differs to where that file puts it. The copper
    that led to its pads where they were goes too, with what of those nets then leads nowhere, and
    the path search joins the pads again. So a part moved in the generator reaches the routed board
    without a new route. Other nets' copper within the rules' clearance of the pads where they now
    are goes as well, if the push search may move it (_rippable: no net in `fixed`, no pair, wide
    net, locked copper or array fanout); what may not is left for the rule check to report.
    Returns the references moved."""
    origin = board.GetDesignSettings().GetAuxOrigin()
    rules = rules or rules_for(board)
    moved = []
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        fp = board.FindFootprintByReference(row["Ref"])
        if not fp:
            continue
        x, y = origin.x / 1e6 + float(row["PosX"]), origin.y / 1e6 - float(row["PosY"])
        rot, bottom = float(row["Rot"]), row["Side"] == "bottom"
        at = fp.GetPosition()
        if (math.hypot(at.x / 1e6 - x, at.y / 1e6 - y) < 1e-3 and fp.IsFlipped() == bottom
                and abs((fp.GetOrientationDegrees() - rot + 180) % 360 - 180) < 1e-3):
            continue
        pads = [p for p in fp.Pads() if p.GetNetname()]
        nets = {p.GetNetname() for p in pads}
        _drop(board, [t for t in board.GetTracks() if t.GetNetname() in nets and not t.IsLocked() and any(
            p.GetNetname() == t.GetNetname() and (p.HitTest(t.GetStart()) or p.HitTest(t.GetEnd())) for p in pads)])
        if fp.IsFlipped() != bottom:
            fp.Flip(fp.GetPosition(), pcbnew.FLIP_DIRECTION_LEFT_RIGHT)
        fp.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(x), pcbnew.FromMM(y)))
        fp.SetOrientationDegrees(rot)
        may = _rippable(board, set(fixed) | _pair_nets(board) | nets)
        under = [t for t in board.GetTracks() if may(t) and any(_on_pad(t, p, rules, margin) for p in pads)]
        nets |= {t.GetNetname() for t in under}
        _drop(board, under)
        _drop(board, [t for t in _stranded(board, nets) if not t.IsLocked()])
        moved.append(row["Ref"])
    return moved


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
            # a supply area covers part of its layer: a via beside a pad elsewhere reaches nothing
            spots = [spot for spot in spots if reaches_plane(board, net, spot[1][0], spot[1][1], layer)]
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


KEPT = (".kicad_pcb", ".kicad_pro", ".kicad_dru", ".drc.json", "_top.png", "_bottom.png")   # a routed board's files


def dsn_path(slug):
    """The board's Specctra design file. All of them sit in router/, one folder apart from the
    routed boards, so the router's exports are found in one place."""
    return os.path.join(ROOT, "router", slug + ".dsn")


def route(slug, minutes):
    """Route one board. If the router writes nothing (it saves only at the end, so a timeout loses
    the whole run) or its session does not import, the board's previous routed files are put back:
    a failed run must not cost the last good result."""
    dst = os.path.join(ROOT, "routed", slug + ".kicad_pcb")
    keep = tempfile.mkdtemp(prefix=slug + "-prev-")
    for ext in KEPT:
        if os.path.exists(dst[:-10] + ext):
            shutil.copy2(dst[:-10] + ext, os.path.join(keep, slug + ext))
    try:
        row = _route(slug, minutes)
    except BaseException:
        _restore(keep, dst)
        raise
    if row["routed"] in ("no session written", "session import failed"):
        _restore(keep, dst)
    shutil.rmtree(keep)
    return row


def _restore(keep, dst):
    for name in os.listdir(keep):
        shutil.copy2(os.path.join(keep, name), os.path.join(os.path.dirname(dst), name))


def _route(slug, minutes):
    folder, planes, passes = BOARDS[slug]
    src = os.path.join(ROOT, folder, "kicad", slug + ".kicad_pcb")
    out_dir = os.path.join(ROOT, "routed")
    os.makedirs(out_dir, exist_ok=True)
    dst = os.path.join(out_dir, slug + ".kicad_pcb")
    dsn, ses = dsn_path(slug), dst[:-10] + ".ses"
    dsn_dir = os.path.dirname(dsn)
    os.makedirs(dsn_dir, exist_ok=True)
    board = pcbnew.LoadBoard(src)
    add_planes(board, planes)
    # Nets that must be laid on the empty board and locked before anything else (PRE_ROUTE): the
    # supply copper, fanout and plane vias placed after this all keep clear of their tracks.
    pre_route(board, slug, rules_for(board), {board.GetLayerID(name) for name in planes})
    # The pads the generator kept clear under (kicad.RESERVED): a through via in each, now that no
    # other net's track passes under it; filled and capped, locked for the autorouter.
    for ref_pad in kicad.RESERVED.get(slug, []):
        ref, number = ref_pad.split(".")
        fp = board.FindFootprintByReference(ref)
        pad = next((p for p in fp.Pads() if p.GetNumber() == number), None) if fp else None
        if pad is None or any(t.Type() == pcbnew.PCB_VIA_T and (t.GetPosition() - pad.GetPosition()).EuclideanNorm() < 1000
                              for t in board.GetTracks()):
            continue
        vr = rules_for(board)._replace(via_d=0.25, via_drill=0.15)
        via = _pad_via(board, pad, vr, pcbnew.B_Cu, set(board.GetEnabledLayers().CuStack()))
        if via:
            # The no-track area that kept the spot free has done its work. Left in, it closes the layers
            # under the pad to every later track: plug pins of the module frame and the receptacle
            # contacts of the compute board stayed open behind such areas until 2 Dec.
            for zone in [z for z in board.Zones() if z.GetIsRuleArea() and z.GetDoNotAllowTracks() and not z.GetDoNotAllowVias()
                         and (z.GetBoundingBox().GetCenter() - pad.GetPosition()).EuclideanNorm() < 50000
                         and z.GetBoundingBox().GetWidth() < 800000]:
                board.Remove(zone)
        print(f"{slug}: {ref}.{number} [{pad.GetNetname()}]: " + ("via in the pad" if via else "NO ROOM for a via in the pad"))
    # Dogbones first, and a via in the pad only for the balls no dogbone reaches: every in-pad via
    # fills F.Cu to In3.Cu under the array, and with one in all 161 interior balls the router left
    # 172 connections open elsewhere on the board (22 Nov), against 126 with dogbones alone.
    first = []
    if slug in PLANE_BALLS_IN_PAD:
        first, _ = via_in_pad(board, slug, nets={net for net in planes.values() if net not in _deep_nets(board, slug, planes)})
        print(f"{slug}: {len(first)} balls of the plane nets given a blind via in their land, before the dogbones")
    # Supply copper before the fanout: on the capture board the VCAM vias stand in the middle of the
    # CSG324's four-ball squares, where a dogbone also wants to go, and supply_copper() only checks
    # pads, not vias, so fanning out first put a 0.25 mm dogbone and a 0.45 mm supply via at the same
    # point (2 Dec). Freerouting skipped the pair and hung; laid first, the fanout sees them.
    joined = {(ref, pad.GetNumber(), pad.GetPosition().x, pad.GetPosition().y) for ref, pad in supply_copper(board, slug)}
    if joined:
        print(f"{slug}: supply copper laid; it connects {len(joined)} pads the router is not asked to reach")
    in_pad, blocked, pushed = _fanout_stage(board, slug, first)
    if in_pad or blocked:
        print(f"{slug}: {len(in_pad)} filled and capped vias in ball lands"
              + (" (signal and supply balls through F.Cu to B.Cu, ground balls blind)" if slug in VIA_IN_PAD_THROUGH else "")
              + f", {len(pushed)} dogbones, {len(blocked)} balls where an in-pad via does not fit")
    landed = land_vias(board, slug, rules_for(board))
    if landed:
        print(f"{slug}: {len(landed)} pads given a via at their land, before routing: {' '.join(landed)}")
    escaped = escape(board, slug, rules_for(board))          # after the supply copper: an escape via keeps out of its strips
    if escaped:
        print(f"{slug}: {escaped} escape vias placed before routing")

    def plane_first():
        # the plane nets, and the nets spread over a routing layer as a flood: a via reaches those where the flood is
        nets = dict(planes, **{"flood " + net: net for net in flood_nets(slug) | set(STRIP_VIAS.get(slug, ()))})
        given, bare = plane_vias(board, nets, rules_for(board), skip=joined,
                                 in_pad=slug in PLANE_IN_PAD + PLANE_IN_PAD_LAST, fine_first=slug in PLANE_IN_PAD,
                                 lands=lambda net, spot: net in planes.values() or reaches_plane(board, net, spot[0], spot[1]))
        print(f"{slug}: {len(given)} pads of the plane nets given their via before routing; "
              f"no spot beside {len(bare)}: {' '.join(bare) or 'none'}", flush=True)

    wanted = _flag("ROUTE_PLANE_VIAS", "1" if slug in PLANE_FIRST else "0")
    if wanted and slug not in PAIRS_BEFORE_PLANE_VIAS:
        plane_first()
    # Design rules and net classes travel with the project, and before the pairs: their search is
    # judged by the rule check of the routed copy, which reads the project beside it.
    for ext in (".kicad_pro", ".kicad_dru"):
        if os.path.exists(src[:-10] + ext):
            with open(src[:-10] + ext) as f:
                kicad.atomic_write(dst[:-10] + ext, f.read())
        elif os.path.exists(dst[:-10] + ext):
            os.remove(dst[:-10] + ext)
    if _flag("ROUTE_PAIRS", "1" if slug in PAIR_BOARDS else "0"):
        for name in (board.GetFileName(), dst):       # saving the board gives it the routed copy's name
            _WIDTHS[name] = class_widths(board, slug)
            _PAIR_LAYERS[name] = pair_layers(board, planes)
        coupled, single = couple_pairs(board, slug, dst, planes, lock=True)
        print(f"{slug}: {len(coupled)} pairs routed coupled and locked before the autorouter; {len(single)} left to it")
    if wanted and slug in PAIRS_BEFORE_PLANE_VIAS:
        plane_first()
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    _write(dst, board)
    if pushed:
        print(f"{slug}: fanned out {len(pushed)} fine-pitch pads")
    with open(os.path.join(out_dir, "fp-lib-table"), "w") as f:
        f.write(kicad.LIB_TABLE.replace("${KIPRJMOD}/../../lib", "${KIPRJMOD}/../lib"))
    wide = pcbnew.LoadBoard(dst)                     # a copy with the margin, for the router only
    margin = pcbnew.FromMM(_env_num(
        "ROUTE_MARGIN", BOARD_MARGIN.get(slug, ROUTER_MARGIN.get(wide.GetCopperLayerCount(), 0.0)), float))
    if margin:
        settings = wide.GetDesignSettings()
        settings.m_MinClearance += margin
        classes = [settings.m_NetSettings.GetDefaultNetclass()]
        classes += [nc for _, nc in settings.m_NetSettings.GetNetclasses().items()]
        for nc in classes:
            nc.SetClearance(nc.GetClearance() + margin)
    # In the router's copy the pads the supply areas connect carry no net, and the outer-layer areas
    # are gone: the router sees copper to keep clear of, not connections to make. The inner areas
    # stay, so a via into one still connects a connector pin to its rail.
    for fp in wide.GetFootprints():
        for pad in fp.Pads():
            if (fp.GetReference(), pad.GetNumber(), pad.GetPosition().x, pad.GetPosition().y) in joined:
                pad.SetNetCode(0)
    if joined:
        outer = (wide.GetLayerID("F.Cu"), wide.GetLayerID("B.Cu"))
        for zone in [z for z in wide.Zones() if not z.GetIsRuleArea() and z.GetAssignedPriority() and z.GetLayer() in outer]:
            wide.Remove(zone)
        if slug in STRIP_VIAS:
            # ... and with the area gone the router would stand its vias in the strip. Its copy keeps
            # them out of the narrow supply boxes on the outer layers; the vias those need are there already.
            for keep in wide.Zones():
                b = keep.GetBoundingBox()
                if keep.GetIsRuleArea() and keep.GetDoNotAllowTracks() and not keep.GetDoNotAllowVias() \
                        and keep.GetLayerSet().CuStack() and set(keep.GetLayerSet().CuStack()) <= set(outer) \
                        and min(b.GetWidth(), b.GetHeight()) / 1e6 < SUPPLY_NARROW:
                    keep.SetDoNotAllowVias(True)
    for net in _orphan_vias(wide):
        print(f"{slug}: {net} has no pad left for the router, so its vias go to it as keep-outs", flush=True)
    if not pcbnew.ExportSpecctraDSN(wide, dsn):
        raise SystemExit(f"{slug}: Specctra export failed")
    thickness = pcbnew.ToMM(wide.GetDesignSettings().GetBoardThickness())
    with open(dsn) as f:
        keep = [wide.GetLayerName(layer) for layer in wide.GetEnabledLayers().CuStack() if layer in pair_layers(wide, planes)]
        widths = (router_widths if slug in LONE_ROUTED else kicad.class_widths)(wide.GetCopperLayerCount(), thickness, planes)
        text = dsn_rules(f.read(), planes, widths,
                         {cls: keep for cls, _, width in kicad.CLASSES if isinstance(width, tuple) and width[0] == "pair"})
    lost = dsn_orphans(text)
    if lost:
        raise SystemExit(f"{slug}: the autorouter's file has wiring of nets it does not declare ({', '.join(lost)}); "
                         "Freerouting stalls on such a file, so it is not started")
    kicad.atomic_write(dsn, text)
    board = pcbnew.LoadBoard(dst)                    # the real rules, for the import and the check
    if os.path.exists(ses):
        os.remove(ses)
    version = router_for(slug)
    name = f"uno-route-{slug}-{os.getpid()}"
    count = _env_num("ROUTE_PASSES", CLI_PASSES.get(slug, passes) if version == "2.6.0" else passes, int, 1, 100)
    if version == "2.6.0":
        cmd = [CLI] + CLI_OFFLINE + ["-de", dsn, "-do", ses, f"--router.autorouter.max_passes={count}",
                                     f"--user_data_path={dsn[:-4]}.router"] + CLI_FLAGS
        if _flag("ROUTE_OPTIMIZE"):
            cmd[cmd.index("--router.optimizer.enabled=false")] = "--router.optimizer.enabled=true"
        cmd += os.environ.get("ROUTE_FLAGS", "").split()
        name = None                                  # a process of this machine, not a container
    else:
        cmd = ["docker", "run", "--rm", "--name", name, "-v", f"{out_dir}:/work", "-v", f"{dsn_dir}:/dsn:ro",
               "-v", f"{os.path.dirname(JAR)}:/jar:ro", IMAGE,
               "timeout", str(minutes * 60), "xvfb-run", "-a", "java", "-jar", "/jar/" + os.path.basename(JAR),
               "-de", f"/dsn/{slug}.dsn", "-do", f"/work/{slug}.ses", "-mp", str(count)]
        # The optimisation pass is off by default: across the whole set it gained 0.1% and sometimes
        # never finished. ROUTE_OPTIMIZE=1 turns it on for one board, where a pocket the first passes
        # closed can only be opened by reworking the existing tracks.
        if not _flag("ROUTE_OPTIMIZE"):
            cmd += ["-mt", "0"]
    print(f"{slug}: autorouter Freerouting {version}", flush=True)
    log, stalled = run_router(cmd, name, minutes * 60)
    if version == "2.6.0":
        shutil.rmtree(dsn[:-4] + ".router", ignore_errors=True)
    with open(dst[:-10] + ".route.log", "w") as f:
        f.write(log.stdout[-20000:] + log.stderr[-20000:])
    if not os.path.exists(ses):
        why = f"timed out after {minutes} min" if log.returncode == 124 else f"exit code {log.returncode}"
        if stalled:
            why = f"stalled: under {STALL_CPU:g} % of a processor for {STALL_S // 60} minutes, stopped"
        print(f"{slug}: the router wrote no session ({why}; log in routed/{slug}.route.log); "
              f"previous routed board kept")
        return dict(board=slug, routed="no session written", unrouted="", tracks=0, vias=0, violations="")
    if not pcbnew.ImportSpecctraSES(board, ses):
        return dict(board=slug, routed="session import failed", unrouted="", tracks=0, vias=0, violations="")
    necks = drop_necks(board)
    if necks:
        print(f"{slug}: the router drew tracks of {', '.join(necks)} under the minimum width; taken out for the path search", flush=True)
    return dict(finish(slug, board, dst, planes, fresh=True), router=version)


STALL_S, STALL_CPU, STALL_POLL = 300, 2.0, 30      # a router this idle for this long is not routing: seconds, % of one processor


def run_router(cmd, name, limit=None):
    """Run the autorouter and watch it: Freerouting that has stopped working sits there until its
    time is up (on 25 Nov two runs sat for 1 h 49 min with 17 s of processor time, on a file with
    vias of a net it was not told of). One under STALL_CPU for STALL_S is stopped. `name` is the
    container's, for 1.9.0; None for 2.6.0, which is a process of this machine and has no time limit
    of its own, so it is stopped after `limit` seconds too (return code 124, as `timeout` gives).
    Returns (the finished process with its output, whether it was stopped as stalled)."""
    import threading
    done, stalled, child = {}, [False], []

    def work():
        if name:
            done["log"] = subprocess.run(cmd, capture_output=True, text=True)
            return
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        child.append(proc)
        out, err = proc.communicate()
        done["log"] = subprocess.CompletedProcess(cmd, 124 if done.get("late") else proc.returncode, out, err)

    def load():
        if name:
            seen = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{.CPUPerc}}", name], capture_output=True, text=True)
            return float(seen.stdout.strip().rstrip("%"))
        seen = subprocess.run(["ps", "-o", "%cpu=", "-p", str(child[0].pid)], capture_output=True, text=True)
        return float(seen.stdout.strip())

    def stop():
        if name:
            subprocess.run(["docker", "kill", name], capture_output=True)
        elif child:
            child[0].kill()

    t = threading.Thread(target=work)
    t.start()
    idle, start = 0, time.time()
    while t.is_alive():
        t.join(STALL_POLL)
        if not t.is_alive():
            break
        if not name and limit and time.time() - start > limit:
            done["late"] = True
            stop()
            continue
        try:
            busy = load()
        except (ValueError, IndexError):
            continue                                  # not started yet, or just gone
        idle = idle + STALL_POLL if busy < STALL_CPU else 0
        if idle >= STALL_S:
            stalled[0] = True
            stop()
    return done["log"], stalled[0]


def _orphan_vias(wide):
    """In the router's copy, a net whose every pad a supply area connects has no pad left with its
    name, and KiCad's export then leaves the net out of the file's network while still writing its
    vias: Freerouting 1.9.0 reads those and stalls. Such vias are taken out of the copy and a rule
    area the size of each, clearance included, on every copper layer stands in for it, so the router
    still keeps off the place. Returns the nets."""
    named = {p.GetNetname() for fp in wide.GetFootprints() for p in fp.Pads() if p.GetNetname()}
    named |= {z.GetNetname() for z in wide.Zones() if not z.GetIsRuleArea()}   # a zone left in the copy is exported as its plane
    clear = wide.GetDesignSettings().m_NetSettings.GetDefaultNetclass().GetClearance()
    nets = set()
    for via in [t for t in wide.GetTracks() if t.GetNetname() and t.GetNetname() not in named]:
        nets.add(via.GetNetname())
        if via.Type() == pcbnew.PCB_VIA_T:
            c, r = via.GetPosition(), via.GetWidth(via.TopLayer()) // 2 + clear
            keep = pcbnew.ZONE(wide)
            keep.SetIsRuleArea(True)
            keep.SetDoNotAllowTracks(True)
            keep.SetDoNotAllowVias(True)
            keep.SetDoNotAllowZoneFills(False)
            keep.SetDoNotAllowPads(False)
            keep.SetDoNotAllowFootprints(False)
            layers = pcbnew.LSET()
            for layer in via.GetLayerSet().CuStack():
                layers.AddLayer(layer)
            keep.SetLayerSet(layers)
            o = keep.Outline()
            o.NewOutline()
            for dx, dy in ((-r, -r), (r, -r), (r, r), (-r, r)):
                o.Append(c.x + dx, c.y + dy)
            wide.Add(keep)
        wide.Remove(via)
    return sorted(nets)


def dsn_orphans(text):
    """Nets that the wiring section of a Specctra file names and neither its network section nor a
    plane of its structure section declares."""
    if "(wiring" not in text or "(network" not in text:
        return []
    network, wiring = text[text.index("(network"):text.index("(wiring")], text[text.index("(wiring"):]
    declared = set(re.findall(r'\(net "?([^\s")]+)"?\s', network)) | set(re.findall(r'\(plane "?([^\s")]+)"?\s', text))
    return sorted(set(re.findall(r'\(net "?([^\s")]+)"?\)', wiring)) - declared)


def class_widths(board, slug):
    """{net class: {layer id: mm}}: the width each impedance class needs on each signal layer of this
    board (kicad.class_widths, from the stack-up and the board's planes)."""
    thickness = pcbnew.ToMM(board.GetDesignSettings().GetBoardThickness())
    by = kicad.class_widths(board.GetCopperLayerCount(), thickness, BOARDS[slug][1],
                            kicad.rules(slug, board.GetCopperLayerCount())[0])
    return {cls: {board.GetLayerID(layer): w for layer, w in widths.items()} for cls, widths in by.items()}


def dsn_rules(text, planes, widths, keep=None):
    """The Specctra file KiCad exported, with what its export leaves out. Each plane layer becomes a
    power layer, which the autorouter runs vias through and no track on: declared a signal layer it
    carried 143 tracks on the capture board's In4 and cut the plane to 44 % under the FPGA. And each
    impedance class gets its width per layer (`widths`: {class: {layer name: mm}}) as layer rules,
    since a KiCad net class exports one width. Lengths are in the file's unit, micrometres.
    `keep` ({class: [layer names]}) confines a class to those layers (use_layer): a pair class to the
    layers beside a ground plane, where the board has signal layers that are not."""
    for layer in planes:
        head = f"(layer {layer}\n      (type signal)"
        if head not in text:
            raise SystemExit(f"Specctra export: no signal layer {layer} to turn into a plane")
        text = text.replace(head, f"(layer {layer}\n      (type power)")
    for cls, by in widths.items():
        found = re.search(r"\(class %s .*?\(rule\s*\(width ([\d.]+)\)\s*\(clearance [\d.]+\)\s*\)" % re.escape(cls), text, re.S)
        if not found:
            continue                                  # the board has no net of this class
        extra = "".join(f"\n      (layer_rule {layer}\n        (rule (width {w * 1000:g}))\n      )"
                        for layer, w in by.items() if abs(w * 1000 - float(found.group(1))) > 0.5)
        text = text[:found.end()] + extra + text[found.end():]
    signal = set(re.findall(r"\(layer (\S+)\s*\(type signal\)", text))
    for cls, layers in (keep or {}).items():
        found = re.search(r"\(class %s\s[^()]*\(circuit\s*" % re.escape(cls), text)
        if found and set(layers) < signal:            # nothing to say when the class may use every signal layer
            text = text[:found.end()] + "(use_layer %s)\n        " % " ".join(layers) + text[found.end():]
    return text


def lay(slug):
    """The board with its planes and supply copper and nothing routed, in routed/<slug>.lay.kicad_pcb:
    what the supply copper connects on its own, before any router is involved."""
    folder, planes, _ = BOARDS[slug]
    board = pcbnew.LoadBoard(os.path.join(ROOT, folder, "kicad", slug + ".kicad_pcb"))
    add_planes(board, planes)
    joined = supply_copper(board, slug)
    dst = os.path.join(ROOT, "routed", slug + ".lay.kicad_pcb")
    for ext in (".kicad_pro", ".kicad_dru"):
        if os.path.exists(os.path.join(ROOT, folder, "kicad", slug + ext)):
            shutil.copyfile(os.path.join(ROOT, folder, "kicad", slug + ext), dst[:-10] + ext)
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    board.BuildConnectivity()
    _write(dst, board)
    # an open link between two pads the copper was meant to join is an area that does not reach
    mine = {f"{ref}.{pad.GetNumber()}" for ref, pad in joined}
    errors = rule_errors(dst)
    stranded = []
    for u in _unconnected(dst[:-10] + ".drc.json")[0]:
        found = [re.match(r"Pad (\S+) \[(.+?)\] of (\S+) on", i["description"]) for i in u["items"]]
        ends = [m.group(3) + "." + m.group(1) for m in found if m]
        if len(ends) == 2 and all(e in mine for e in ends):
            stranded.append(" - ".join(ends))
    return errors, len(joined), sorted(stranded)


def rule_errors(path):
    """{violation type: count} from KiCad's rule check of the board file; the report is kept beside it
    (kicad.drc_report writes it in one rename, and says so if the checker writes nothing)."""
    return kicad.drc_report(path)


def _ends_at(board, net, p):
    """The tracks of `net` with an end on the point p (a VECTOR2I or an (x, y) tuple in nm)."""
    q = p if isinstance(p, tuple) else (p.x, p.y)
    return [t for t in board.GetTracks()
            if t.Type() != pcbnew.PCB_VIA_T and t.GetNetname() == net
            and ((t.GetStart().x, t.GetStart().y) == q or (t.GetEnd().x, t.GetEnd().y) == q)]


def repair_holes(board):
    """Nudge vias whose drills sit closer than 嘉立创's 0.2 mm to their neighbour's. The searches place
    every via against copper clearance and the via rules, but the autorouter places its own against
    copper only, so a stitch via can end up beside one of its: the pairs are mostly under 0.2 mm by
    0.002 to 0.02 mm. The via with fewer tracks on it is moved to the nearest point on a fan of
    angles round the other at which the board's own via search (via_fits) finds it legal, its track
    ends moving with it. Returns how many moved; the caller's rule check decides whether they stand."""
    vias = [t for t in board.GetTracks() if t.Type() == pcbnew.PCB_VIA_T]
    edge = board.GetBoardEdgesBoundingBox()
    x0, y0 = edge.GetLeft() / 1e6 + 0.3, edge.GetTop() / 1e6 + 0.3
    x1, y1 = edge.GetRight() / 1e6 - 0.3, edge.GetBottom() / 1e6 - 0.3
    rules = rules_for(board)
    moved = 0
    for _ in range(400):
        fixed = False
        for i, a in enumerate(vias):
            for b in vias[i + 1:]:
                ra, rb = pcbnew.ToMM(a.GetDrillValue()) / 2, pcbnew.ToMM(b.GetDrillValue()) / 2
                pa = (a.GetPosition().x / 1e6, a.GetPosition().y / 1e6)
                pb = (b.GetPosition().x / 1e6, b.GetPosition().y / 1e6)
                d = math.hypot(pa[0] - pb[0], pa[1] - pb[1])
                need = ra + rb + kicad.HOLE_TO_HOLE + 0.002
                if d >= need - 1e-9 or d < 1e-9:
                    continue
                ux, uy = (pb[0] - pa[0]) / d, (pb[1] - pa[1]) / d
                na = len(_ends_at(board, a.GetNetname(), a.GetPosition()))
                nb = len(_ends_at(board, b.GetNetname(), b.GetPosition()))
                if na > nb or (na == nb and a.GetNetname() != "GND"):
                    ux, uy, mover, other = -ux, -uy, b, pa     # move b away from a
                else:
                    mover, other = a, pb
                old = (mover.GetPosition().x, mover.GetPosition().y)
                land = pcbnew.ToMM(mover.GetWidth(pcbnew.F_Cu))
                mine = rules._replace(via_d=land, via_drill=pcbnew.ToMM(mover.GetDrillValue()), hole_to_hole=0.0)
                ok = None
                for step in (0.0, 0.01, 0.02, 0.03, 0.05, 0.08, 0.12, 0.2, 0.3):
                    for turn in (0, 15, -15, 30, -30, 45, -45, 60, -60, 90, -90, 120, -120, 180):
                        ang = math.radians(turn)
                        cx = ux * math.cos(ang) - uy * math.sin(ang)
                        cy = ux * math.sin(ang) + uy * math.cos(ang)
                        t = (other[0] + cx * (need + step), other[1] + cy * (need + step))
                        if not (x0 < t[0] < x1 and y0 < t[1] < y1):
                            continue
                        close = any(c is not mover and math.hypot(
                            t[0] - c.GetPosition().x / 1e6, t[1] - c.GetPosition().y / 1e6)
                            < pcbnew.ToMM(mover.GetDrillValue()) / 2 + pcbnew.ToMM(c.GetDrillValue()) / 2
                            + kicad.HOLE_TO_HOLE + 0.002 for c in vias)
                        if close:
                            continue
                        box = (t[0] - 0.4, t[1] - 0.4, t[0] + 0.4, t[1] + 0.4)
                        if not via_fits(t, _copper(board, mover.GetNetname(), box, mine), (x0, y0, x1, y1), mine):
                            continue
                        # the tracks that moved with it must still fit: retest each without the old one
                        mine_tracks = _ends_at(board, mover.GetNetname(), old)
                        for tr in mine_tracks:
                            board.Remove(tr)
                        fits = True
                        for tr in mine_tracks:
                            far = (tr.GetEnd().x, tr.GetEnd().y) if (tr.GetStart().x, tr.GetStart().y) == old \
                                else (tr.GetStart().x, tr.GetStart().y)
                            bx0, by0 = min(t[0], far[0] / 1e6) - 0.4, min(t[1], far[1] / 1e6) - 0.4
                            bx1, by1 = max(t[0], far[0] / 1e6) + 0.4, max(t[1], far[1] / 1e6) + 0.4
                            if not track_fits((far[0] / 1e6, far[1] / 1e6), t, tr.GetLayer(),
                                              _copper(board, mover.GetNetname(), (bx0, by0, bx1, by1), mine),
                                              mine):
                                fits = False
                                break
                        for tr in mine_tracks:
                            board.Add(tr)
                        if fits:
                            ok = t
                            break
                    if ok is not None:
                        break
                if ok is None:
                    continue
                pt = pcbnew.VECTOR2I(pcbnew.FromMM(ok[0]), pcbnew.FromMM(ok[1]))
                for t in _ends_at(board, mover.GetNetname(), old):
                    if (t.GetStart().x, t.GetStart().y) == (old[0], old[1]):
                        t.SetStart(pt)
                    else:
                        t.SetEnd(pt)
                mover.SetPosition(pt)
                moved += 1
                fixed = True
                break
            if fixed:
                break
        if not fixed:
            break
    return moved


def drop_free_islands(board):
    """Remove fill that connects to nothing. A pour is filled with its islands kept
    (ISLAND_REMOVAL_MODE_NEVER) while the router may still reach them; by the end, a piece no pad, via
    or track of its net touches is floating copper, and the rule check counts it as an error. Refilling
    with the mode on ALWAYS drops those pieces and leaves every connected area as it was."""
    changed = False
    for z in board.Zones():
        if z.GetIslandRemovalMode() == pcbnew.ISLAND_REMOVAL_MODE_NEVER:
            z.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_ALWAYS)
            changed = True
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())     # refilled under ALWAYS: what connects to nothing goes
    board.BuildConnectivity()
    return changed


def drop_necks(board):
    """Freerouting 2.6.0 narrows a track to get it through a gap its own width does not fit (its
    automatic neck-down, which no command-line setting turns off): down to 0.054 mm on the capture
    board, beside the buffers' centre pads, where the board's minimum is 0.075 mm and KiCad's rule
    check counts each as an error. Drawn at the minimum they come too close to their neighbours
    (8 clearance errors for 10 such tracks, 29 Nov), so they are taken out and the connection is left
    to the path search, which lays it at a legal width or not at all. Returns the nets."""
    least = board.GetDesignSettings().m_TrackMinWidth
    narrow = [t for t in board.GetTracks() if t.Type() in (pcbnew.PCB_TRACE_T, pcbnew.PCB_ARC_T) and t.GetWidth() < least]
    for track in narrow:
        board.Remove(track)
    return sorted({t.GetNetname() for t in narrow})


def refresh_minimums(board):
    """Lower the board's minimum via to what kicad.py draws the boards with. A minimum only grows
    stricter, so lowering it cannot make copper already on the board illegal; it lets the stitch
    search use the small via a fine-pitched part leaves room for. Kept in step here because a
    routed copy carries its own copy of the rules from the day it was made."""
    slug = os.path.basename(board.GetFileName())[:-10]
    track, clearance, via, drill, hole = kicad.rules(slug, board.GetCopperLayerCount())
    smallest = kicad.via_min(slug, board.GetCopperLayerCount())
    ds = board.GetDesignSettings()
    ds.m_ViasMinSize = pcbnew.FromMM(smallest)
    ds.m_MinThroughDrill = pcbnew.FromMM(drill)
    ds.m_ViasMinAnnularWidth = pcbnew.FromMM((smallest - drill) / 2)


PLANE_STUB = 1.5            # mm round a connection's two ends where a last-resort stub may use a plane layer
_WIDTHS = {}                # board file -> class_widths(), set by finish() for the searches after the router
_PAIR_LAYERS = {}           # board file -> pair_layers(), set with it
RIP_DEPTH = 3               # a net moved out of the way may move one more, and that one a third
RETRIES = 6                 # attempts to free one connection, each leaving one more net where it is
ROUNDS = 3                  # passes over what is left: one link closed can open the way for another


def _blind_span(board):
    """The copper layers the board's blind vias span, top first; empty if it has none. A board built
    with blind vias (the capture board's top four layers are drilled and plated as one sub-laminate
    for the FPGA's in-pad vias) can have more of them on that span at no new fabrication step, and a
    blind via fits where a through via does not: above a part on the other side, or a track below."""
    for t in board.GetTracks():
        if t.Type() == pcbnew.PCB_VIA_T and t.GetViaType() == pcbnew.VIATYPE_BLIND:
            return list(t.GetLayerSet().CuStack())
    return []


def _ball_via(board, net, end):
    """A via in the land of the fine-pitch ball at `end`, like the ones via_in_pad() gives the
    interior balls before routing, for a ball the router boxed in on its own layer: on the outer
    ring that is a neighbour's track across its way out. Only on a board that already has blind
    in-pad vias, and only if the ball has no via yet. Returns the via, or None."""
    span = _blind_span(board)
    if not span:
        return None
    for fp in board.GetFootprints():
        if _array_grid(fp) is None:
            continue
        for pad in fp.Pads():
            c = pad.GetPosition()
            if pad.GetNetname() != net or math.hypot(c.x / 1e6 - end[0], c.y / 1e6 - end[1]) > 1e-3 \
                    or span[0] not in pad.GetLayerSet().CuStack() \
                    or min(pad.GetSizeX(), pad.GetSizeY()) / 1e6 < VIA_IN_PAD_SIZE[0]:
                continue
            if any(t.Type() == pcbnew.PCB_VIA_T and t.GetNetname() == net and t.GetPosition() == c
                   for t in board.GetTracks()):
                return None
            rules = rules_for(board)._replace(via_d=VIA_IN_PAD_SIZE[0], via_drill=VIA_IN_PAD_SIZE[1])
            return _pad_via(board, pad, rules, span[-1], set(span))
    return None


PAIR_ROUND = (2.0, 5.0)     # a pair side's searched path may be this many times the straight way, or this many mm longer
PAIR_LONGER = 2.0           # mm a pair's side may grow when the search moves it out of another connection's way


def _pair_side(board, net):
    """Whether `net` is one side of a differential pair (not a coax input and its termination)."""
    return net[-2:] in ("_P", "_N") and board.FindNet(net[:-2] + ("_N" if net.endswith("_P") else "_P")) is not None \
        and not tune_pairs.single_ended(board, net[:-2])


def _net_mm(board, net):
    return sum(t.GetLength() for t in board.GetTracks() if t.Type() == pcbnew.PCB_TRACE_T and t.GetNetname() == net) / 1e6


def _way_round(board, net, pair, path):
    """True for a path of a pair's side that goes a long way round: more than PAIR_ROUND of the
    straight way between its two ends. The search takes whatever path is free, and on the frame it
    closed one side of a pair by a path 124 mm longer than the other (25 Nov): connected, and no
    longer a pair. Such a path is not taken; the connection stays open and says so."""
    if not _pair_side(board, net):
        return False
    straight = math.hypot(pair[1][0] - pair[0][0], pair[1][1] - pair[0][1])
    length = sum(math.hypot(q[0] - p[0], q[1] - p[1]) for p, q in zip(path, path[1:]))
    return length > max(PAIR_ROUND[0] * straight, straight + PAIR_ROUND[1])


def _maze_link(board, net, pair, rules, plane_layers, rip=None, ripped=None, breakout=False):
    """Search a path for one open connection, from either end. Returns (path, width, stuck, rules)
    where stuck is an end of a connection no path was found for, and rules carries the via the path
    was found with: the class default first, then the board's minimum, as the stitch search does.
    Behind the inner pin row of a micro-HDMI socket only the small one fits. If that finds nothing
    and an end is a ball of a fine-pitch array without a via, the ball gets one in its land and the
    search runs again; the via stays only with a path. `rip` and `ripped` are maze.find()'s."""
    # an impedance net: its class width on each layer. Any other: the width the router gave it
    # elsewhere, so a supply track stays what it was
    info = board.FindNet(net)
    width = _WIDTHS.get(board.GetFileName(), {}).get(info.GetNetClassName() if info else "")
    if not width:
        widths = [t.GetWidth() / 1e6 for t in board.GetTracks()
                  if t.Type() == pcbnew.PCB_TRACE_T and t.GetNetname() == net]
        width = min(widths) if widths else rules.track_w
    small = rules_for(board, smallest=True)
    blind = _blind_span(board)
    if not breakout and net in _pair_nets(board, coax=False) and _PAIR_LAYERS.get(board.GetFileName()):
        # A pair's net stays off the signal layers with no ground plane beside them, as if they were
        # planes: only the last-resort stub round an end may use one. Not so the breakout of a coupled
        # pair (`breakout`), which is that stub: a pad on such a layer has no other way to its via.
        plane_layers = set(plane_layers) | (set(board.GetEnabledLayers().CuStack()) - _PAIR_LAYERS[board.GetFileName()])
    # Near the two ends first, then the whole board: four of the capture board's last thirteen had a
    # clear path that left the 3 mm corridor between their ends. A path that moves other nets is
    # searched on the whole board at once, because the cheapest one moves the fewest.
    for in_pad in (False, True):
        added = [v for v in (_ball_via(board, net, end) for end in pair) if v] if in_pad else []
        if in_pad and not added:
            break
        sizes = [rules] + ([small] if small.via_d < rules.via_d else [])
        # Plane layers carry no track. Only when every search without one has failed may a stub of
        # PLANE_STUB round the two ends use a plane layer, and finish() counts what is on the planes at the end.
        for stub in (0.0, PLANE_STUB):
            for reach in ([maze.REACH] if rip is None else []) + [maze.WIDE]:
                # on the whole board only the smaller via: it fits wherever the other does, and a search
                # that finds nothing there has looked at every cell of the board to say so
                for trial in sizes if reach == maze.REACH else sizes[-1:]:
                    for a, b in (pair, pair[::-1]):       # the far end is left by a straight exit; try both
                        hit = []
                        path = maze.find(board, net, a, b, width, trial, plane_layers, sys.modules[__name__],
                                         blind=blind, rip=rip, ripped=hit, reach=reach, plane_stub=stub)
                        if path and not _way_round(board, net, pair, path):
                            if ripped is not None:
                                ripped += hit
                            return path, width, None, trial
        for via in added:
            board.Remove(via)
    return None, width, pair[0], rules


def _save_checked(board, dst):
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    board.BuildConnectivity()
    _write(dst, board)
    errors = rule_errors(dst)
    return errors, _unconnected(dst[:-10] + ".drc.json")[0]


def _open_link(item):
    net = re.search(r"\[(.+?)\]", item["items"][0]["description"])
    return (net.group(1) if net else None), tuple(i["uuid"] for i in item["items"])


FLOOD_MEND = 6              # pieces a flood may be left in by one track across it and still be joined up again


def _rails_carry(board, slug, nets):
    """True if every rail among `nets` that has a current budget (si_audit.rails) still carries it at
    RAIL_DT through the copper the board has now."""
    import si_audit
    table = {net: row for net, row in (si_audit.rails(slug) if slug in BOARDS else {}).items() if net in nets}
    if not table:
        return True
    view = si_audit.View(board, slug)
    for net, (amps, sources, loads, _) in table.items():
        carried = si_audit.rail_flow(view, net, sources, loads)["capacity"]
        if carried is not None and carried < si_audit.rail_need(amps, RAIL_DT):
            return False
    return True


def _mend_floods(board, dst, wet, before, errors, rules, plane_layers, slug=None):
    """A track just drawn across a flood left pieces of it, with their pads, cut off (the board is saved
    with it). Give each piece a path of its own back to its net, on another layer or round the
    track; True if the rule check is then no worse than `errors` and fewer connections are open
    than in `before`. On the capture board the supply layer was the one layer seven of the last 23
    connections had a way on, each across the +1V8 flood, and with that layer closed to them they
    had none (27 Nov). Not if the flood's rail then carries less than its budget: joined up by a
    0.09 mm track, the +1V8 flood fed the camera card through that track (44 K, 28 Nov).
    False leaves the board for the caller to put back."""
    known = {_open_link(u)[1] for u in before}
    for _ in range(FLOOD_MEND):
        now = _unconnected(dst[:-10] + ".drc.json")[0]
        # of the floods' nets only: the rule check names an open connection of any other net by two
        # of its items, and not by the same two on every run
        fresh = [link for link in map(_open_link, now) if link[0] in wet and link[1] not in known]
        if not fresh or len(fresh) > FLOOD_MEND:
            break
        other, its = fresh[0]
        # between two pieces of one zone the rule check names the zone twice: then a pad of the smaller piece and the nearest of another
        ends = maze.ends(board, its) or _gap(board, other)
        mend = _maze_link(board, other, ends, rules, plane_layers) if ends else [None]
        if not mend[0]:
            return False
        maze.draw(board, other, mend[0], mend[1], mend[3], sys.modules[__name__], _blind_span(board))
        _save_checked(board, dst)
    after, now = _save_checked(board, dst)
    return sum(after.values()) <= sum(errors.values()) and len(now) < len(before) and (slug is None or _rails_carry(board, slug, wet))


def _close_all(slug, board, dst, plane_layers, only=None, quiet=False, skip=()):
    """Search a path for every open connection (of the nets in `only`, if given). Each path is checked
    on its own and taken out again if KiCad's rule check finds anything new or no connection closed:
    judged as one batch, two bad paths out of forty cost the capture board all forty (22 Nov).
    The connections in `skip` are left alone.
    Returns the rule errors, what is open, and the connections no path was found for."""
    rules, tried, stuck = rules_for(board), set(skip), []
    errors, open_now = _save_checked(board, dst)
    while True:
        todo = [u for u in open_now if _open_link(u)[1] not in tried
                and (only is None or _open_link(u)[0] in only)]
        if not todo:
            return errors, open_now, stuck
        net, ids = _open_link(todo[0])
        tried.add(ids)
        pair = maze.ends(board, ids)
        if net is None or pair is None or board.FindNet(net) is None:
            continue
        had = _tracks(board)
        path, width, end, used = _maze_link(board, net, pair, rules, plane_layers)
        if path:
            maze.draw(board, net, path, width, used, sys.modules[__name__], _blind_span(board))
            after, now = _save_checked(board, dst)
            # A track across a flood (a supply spread over a routing layer) can cut it in two: the link
            # is closed and the flood's net is open instead. The pieces cut off are joined up again
            # (_mend_floods); failing that, the path gets one more search with the flood's layers closed to it.
            wet = flood_nets(slug) - {net} if len(now) >= len(open_now) else set()
            floods = {z.GetLayer() for z in board.Zones() if not z.GetIsRuleArea() and z.GetNetname() in wet} - set(plane_layers) \
                if wet else set()
            if floods and floods & {p[2] for p in path} and not _mend_floods(board, dst, wet, open_now, errors, rules, plane_layers, slug):
                open_now = _undo(board, dst, had, [])
                path, width, end, used = _maze_link(board, net, pair, rules, set(plane_layers) | floods)
                if not path:
                    if end:
                        stuck.append((net, ids, end))
                    continue
                maze.draw(board, net, path, width, used, sys.modules[__name__], _blind_span(board))
            if floods:
                after, now = _save_checked(board, dst)
            # A via through a plane can cut the neck an island of that plane hung by: the link is
            # closed and a pad of the plane's net is open instead. That pad gets a path of its own
            # before the two are judged together.
            known = {_open_link(u)[1] for u in open_now}
            fresh = [_open_link(u) for u in now if _open_link(u)[1] not in known]
            if ids not in {_open_link(u)[1] for u in now} and len(now) >= len(open_now) and len(fresh) <= 2:
                for other, its in fresh:
                    ends = maze.ends(board, its)
                    mend = _maze_link(board, other, ends, rules, plane_layers) if other and ends else [None]
                    if mend[0]:
                        maze.draw(board, other, mend[0], mend[1], mend[3], sys.modules[__name__], _blind_span(board))
                after, now = _save_checked(board, dst)
            if sum(after.values()) > sum(errors.values()) or len(now) >= len(open_now):
                open_now = _undo(board, dst, had, [])
                if not quiet:
                    print(f"{slug}: the path searched for {net} broke a rule or closed nothing ({after}); removed")
                continue
            errors, open_now = after, now
            if not quiet:
                print(f"{slug}: searched a path for {net}; {len(open_now)} connections left")
        elif end:
            stuck.append((net, ids, end))


def _wanted_pairs(board):
    """The pair bases ROUTE_ONLY_PAIR names, checked against the board: a typo there means every pair
    is laid again or none is, so an unknown name is a sentence naming the board's pairs."""
    raw = os.environ.get("ROUTE_ONLY_PAIR", "")
    asked = [v for v in raw.split(",") if v]
    if asked:
        known = {n[:-2] for n in _pair_nets(board)}
        unknown = [v for v in asked if v not in known]
        if unknown:
            raise SystemExit(f"ROUTE_ONLY_PAIR names no pair of this board: {', '.join(unknown)}; "
                             f"choose from {', '.join(sorted(known)) or 'none'}")
    return asked


def _pair_nets(board, coax=True):
    """The nets of the board's differential pairs: a name ending _P or _N whose partner exists.
    Without `coax`, not the _P/_N of a coax input and its termination, which is one 50 ohm line."""
    names = {str(name) for name in board.GetNetsByName().keys()}
    return {n for n in names if n[-2:] in ("_P", "_N") and n[:-2] + ("_N" if n.endswith("_P") else "_P") in names
            and (coax or not tune_pairs.single_ended(board, n[:-2]))}


FANOUT_NEAR = 0.5           # mm from a ball of a fine-pitch array to the via of its own net that is its fanout


def _rippable(board, fixed):
    """Which copper a boxed-in connection may push out of its way: a track or via of another signal
    net. Not the nets in `fixed` (the planes, whose pads reconnect through a via and not a track;
    the differential pairs, whose two sides were matched as they lie; the nets this attempt has
    already routed), not a supply net (a track wider than the default outside the impedance classes:
    its width is its job, and a wide track is the hardest to find a second way for), nothing locked,
    and not the fanout of a fine-pitch array (a ball's own via beside it and the stub to it), which
    has one place it can be. A single-ended
    impedance line may move: the search routes it again at its class width on each layer, and with
    plane layers closed to tracks such a line laid tight round a pad was what boxed the pad in."""
    default = rules_for(board).track_w * 1e6 + 1000
    classed = _WIDTHS.get(board.GetFileName(), {})
    fixed = set(fixed) | {t.GetNetname() for t in board.GetTracks()
                          if t.Type() == pcbnew.PCB_TRACE_T and t.GetWidth() > default and t.GetNetClassName() not in classed}
    # The fanout of a fine-pitch array: a via within FANOUT_NEAR of a ball of its own net, and the stub
    # on the array's side from that ball to it. Not everything under the array's outline: the
    # module on the frame is a ring of three pad rows round the whole board, and with all copper
    # under its outline held nothing on that board could ever be moved (25 Nov).
    balls = {}                                        # (array side layer, net) -> [(x, y)]
    for fp in board.GetFootprints():
        grid = _array_grid(fp)
        for pad in grid[0] if grid else []:
            if pad.GetNetname():
                c = pad.GetPosition()
                balls.setdefault((pad.GetLayerSet().CuStack()[0], pad.GetNetname()), []).append((c.x / 1e6, c.y / 1e6))

    def near(p, pts):
        return any(math.hypot(p.x / 1e6 - x, p.y / 1e6 - y) <= FANOUT_NEAR for x, y in pts)

    def may(t):
        net = t.GetNetname()
        if not net or net in fixed or t.IsLocked():
            return False
        if t.Type() == pcbnew.PCB_VIA_T:
            return not any(near(t.GetPosition(), pts) for (_, n), pts in balls.items() if n == net)
        return t.Type() == pcbnew.PCB_TRACE_T and not any(
            near(t.GetStart(), pts) and near(t.GetEnd(), pts) for (layer, n), pts in balls.items() if n == net and layer == t.GetLayer())
    return may


_GONE = []


def _drop(board, items):
    """Take `items` off the board and hold them for the rest of the run: Python freeing an item the
    board let go of leaves KiCad's Python types broken (the next GetDesignSettings() or
    GetTracks() comes back as a bare SwigPyObject)."""
    for t in items:
        board.Remove(t)
        _GONE.append(t)


def _stranded(board, nets):
    """Tracks and vias of `nets` that no copper joins to any pad. The rule check counts such an
    island as one more open connection, and joining it to its net again would connect nothing."""
    board.BuildConnectivity()
    conn, known, out = board.GetConnectivity(), {}, []
    for t in board.GetTracks():
        if t.GetNetname() not in nets:
            continue
        uuid = t.m_Uuid.AsString()
        if uuid not in known:
            cluster = list(conn.GetConnectedItems(t))
            padded = any(isinstance(c, (pcbnew.PAD, pcbnew.ZONE)) for c in cluster)
            known.update({c.m_Uuid.AsString(): padded for c in cluster})
            known[uuid] = padded
        if not known[uuid]:
            out.append(t)
    return out


def _tracks(board):
    return {t.m_Uuid.AsString() for t in board.GetTracks()}


def _undo(board, dst, had, removed):
    """Back to a marked state in memory, not by loading the saved copy again: KiCad's Python does
    not survive a second board being loaded while items of the first are still referenced."""
    for t in board.GetTracks():
        if t.m_Uuid.AsString() not in had:
            board.Remove(t)
    for t in removed:
        board.Add(t)
    return _save_checked(board, dst)[1]


def _gap(board, net):
    """One missing connection of `net`, as maze.ends() gives the two ends: a pad of the piece with
    the fewest pads and the nearest pad of another piece. None when every pad is joined."""
    board.BuildConnectivity()
    conn = board.GetConnectivity()
    pads = [p for f in board.GetFootprints() for p in f.Pads() if p.GetNetname() == net and p.GetNumber()]
    group = {}
    for pad in pads:
        if pad.m_Uuid.AsString() not in group:
            ids = {c.m_Uuid.AsString() for c in conn.GetConnectedItems(pad)} | {pad.m_Uuid.AsString()}
            group.update({i: len(group) for i in ids if i not in group})
    sets = {}
    for pad in pads:
        sets.setdefault(group[pad.m_Uuid.AsString()], []).append(pad)
    if len(sets) < 2:
        return None
    first = min(sets.values(), key=len)
    a = first[0]
    b = min((p for p in pads if group[p.m_Uuid.AsString()] != group[a.m_Uuid.AsString()]),
            key=lambda p: (p.GetPosition() - a.GetPosition()).EuclideanNorm())
    return [(p.GetPosition().x / 1e6, p.GetPosition().y / 1e6, list(p.GetLayerSet().CuStack())) for p in (a, b)]


def _push(board, net, pair, depth, done, taken, plane_layers, keep):
    """Join `net` across `pair` (without one: until all its pads are joined) by the path that runs
    through the least of other nets' copper, take exactly the pieces it runs through away, and join
    the nets that lost a piece again the same way, `depth` levels deep. A net joined here is added
    to `done` and is not moved again; the copper taken away is appended to `taken`. Returns None
    when everything is joined, or the name of the net that was left with no path: the caller puts
    everything back."""
    done.add(net)
    for _ in range(8):
        ends = pair or _gap(board, net)
        if ends is None:
            return None
        hit = []
        rip = _rippable(board, keep | done) if depth > 0 else (lambda t: False)
        path, width, _, used = _maze_link(board, net, ends, rules_for(board), plane_layers, rip=rip, ripped=hit)
        if not path:
            return net
        moved = sorted({t.GetNetname() for t in hit})
        was = {n: _net_mm(board, n) for n in moved if _pair_side(board, n)}
        for t in hit:
            board.Remove(t)
        taken += hit
        for t in _stranded(board, set(moved)):        # what led to the pieces taken away, and now leads nowhere
            board.Remove(t)
            taken.append(t)
        maze.draw(board, net, path, width, used, sys.modules[__name__], _blind_span(board))
        for other in moved:
            lost = _push(board, other, None, depth - 1, done, taken, plane_layers, keep)
            if lost:
                return lost
            if other in was and _net_mm(board, other) > was[other] + PAIR_LONGER:
                return other                          # a pair's side moved a long way round: as good as lost
        if pair:
            return None
    return None if _gap(board, net) is None else net


def _free(slug, board, dst, planes, kinds, link, depth, taken, fixed=frozenset(), move_pairs=False):
    """Close a connection that has no path by moving other nets out of its way (_push). Kept only if
    KiCad's rule check finds nothing new and fewer connections are open than before; the copper
    taken away is appended to `taken`. Otherwise the board is put back as it was, and the attempt is
    made again with the net that found no way back left where it is, RETRIES times: the cheapest
    path pushes the fewest nets, not the ones that have somewhere else to go, and on the capture
    board every first choice pushed one that had not (24 Nov). Returns the open connections, or None."""
    net, ids, _ = link
    plane_layers = {board.GetLayerID(name) for name in planes}
    _, before = _save_checked(board, dst)
    pair = maze.ends(board, ids)
    if not pair:
        return None
    keep = set(planes.values()) | (set() if move_pairs else _pair_nets(board, coax=False)) | set(fixed)
    for _ in range(RETRIES):
        had, mine, done = _tracks(board), [], set()
        lost = _push(board, net, pair, depth, done, mine, plane_layers, keep)
        if lost is None:
            # a new via can cut the neck an island of a plane hung by: those pads get a path too
            known = {_open_link(u)[1] for u in before}
            # ... and a track across a flood can leave a piece of it cut off: those too
            errors, now, _ = _close_all(slug, board, dst, plane_layers, only=set(planes.values()) | flood_nets(slug),
                                        quiet=True, skip=known)
            if sum(errors.values()) <= sum(kinds.values()) and len(now) < len(before):
                moved = sorted(done - {net})
                print(f"{slug}: freed {net} by re-routing {', '.join(moved) or 'nothing'} around it; "
                      f"{len(now)} connections left", flush=True)
                taken += mine
                return now
        _undo(board, dst, had, mine)
        if lost in (None, net) or lost in keep:
            return None                               # nothing to learn from: the same attempt again
        keep.add(lost)
        pair = maze.ends(board, ids)                  # the items are the same; their wrappers are new
        if not pair:
            return None
    return None


CLEAR_ROUND = (1.0, 2.0, 3.0)    # mm round a boxed-in end that is cleared of other nets' tracks, tried in this order
CLEAR_ORDERS = 5                 # orders the lifted nets are laid again in, each with the net that found no way moved to the front
CLEAR_LINK_S = 300               # seconds one connection may take at one radius, and
CLEAR_ALL_S = 3600               # all of them together: on 27 Nov this stage ran seven hours and closed one connection


def finish_budget():
    """Seconds a board's close may run; 0 means no limit. FINISH_BUDGET_S, read when used so a
    typo stops the run with a sentence rather than a traceback at import."""
    return _env_num("FINISH_BUDGET_S", 0, int, 0)


def _clear(slug, board, dst, planes, kinds, link, radius):
    """Close a connection that _free() could not: take away every movable track and via within
    `radius` of its two ends, on every layer, route the connection first and then each net that lost
    copper again, nearest first. _free() moves the nets on one path's way, one after the other, and
    on a row of pins whose tracks lie side by side the first moved has nowhere to go but onto the
    second (the capture board's trigger buffer: six nets, each lost to the next, 27 Nov); with the
    whole row lifted they are laid again in a new order. Kept only if the rule check is no worse and
    fewer connections are open; otherwise the board is put back. No side of a pair is lifted, whatever
    _free() may move: laid again here it would be two single lines. Returns the open connections, or None."""
    net, ids, _ = link
    plane_layers = {board.GetLayerID(name) for name in planes}
    _, before = _save_checked(board, dst)
    pair = maze.ends(board, ids)
    if not pair:
        return None
    keep = set(planes.values()) | _pair_nets(board, coax=False)
    may = _rippable(board, keep | {net})

    def far(t):
        if t.Type() == pcbnew.PCB_VIA_T:
            c = t.GetPosition()
            return min(math.hypot(c.x / 1e6 - e[0], c.y / 1e6 - e[1]) for e in pair)
        a, b = t.GetStart(), t.GetEnd()
        return min(_seg_pt((a.x / 1e6, a.y / 1e6), (b.x / 1e6, b.y / 1e6), e[:2]) for e in pair)

    lifted = sorted(((d, t) for d, t in ((far(t), t) for t in board.GetTracks() if may(t)) if d <= radius), key=lambda item: item[0])
    if not lifted:
        return None
    order = list(dict.fromkeys(t.GetNetname() for _, t in lifted))
    known = {_open_link(u)[1] for u in before}
    until = time.time() + CLEAR_LINK_S
    for _ in range(CLEAR_ORDERS):
        if time.time() > until:
            return None
        had, mine, done = _tracks(board), [t for _, t in lifted], set()
        for t in mine:
            board.Remove(t)
        for t in _stranded(board, set(order)):
            board.Remove(t)
            mine.append(t)
        lost = None
        for name in [net] + order:
            lost = _push(board, name, None, 1, done, mine, plane_layers, keep) if name not in done else None
            if lost or time.time() > until:
                lost = lost or name               # out of time: as good as lost
                break
        if lost is None:
            errors, now, _ = _close_all(slug, board, dst, plane_layers, only=set(planes.values()) | flood_nets(slug),
                                        quiet=True, skip=known)
            if sum(errors.values()) <= sum(kinds.values()) and len(now) < len(before):
                print(f"{slug}: freed {net} by clearing {radius:g} mm round its ends and routing {len(done) - 1} nets again; "
                      f"{len(now)} connections left", flush=True)
                return now
        _undo(board, dst, had, mine)
        # the net that found no way goes first on the next attempt, and the one that was laid when it lost its way after it
        first = [n for n in (lost, name) if n and n != net and n in order]
        if lost is None or not first or order[:len(first)] == first:
            return None
        order = first + [n for n in order if n not in first]
        pair = maze.ends(board, ids)                  # the items are the same; their wrappers are new
        if not pair:
            return None
        lifted = [(d, t) for d, t in ((far(t), t) for t in board.GetTracks() if may(t)) if d <= radius]
    return None


def maze_close(slug, board, dst, planes, kinds, move_pairs=False):
    """Close the connections that are still open with a searched path each (tools/maze.py). A
    connection with no path — its neighbours' tracks closed around a pad and no via fits inside — is
    freed by moving the nets in its way (_free). Every step is kept only if KiCad's rule check finds
    nothing new and fewer connections are open than before; otherwise the board is put back as it was.
    `move_pairs` lets a side of a differential pair be one of the nets moved: straight after the
    autorouter no pair is matched yet (the tuner runs later), and round the frame's plugs every net
    in a boxed-in pin's way is a pair, so with pairs held one pin stayed open on five runs (25 Nov).
    A pair routed coupled beforehand is locked and stays. What is still open after that gets the
    copper round its two ends lifted and laid again (_clear), in a growing radius. Returns the board,
    what is left open and the rule errors."""
    plane_layers = {board.GetLayerID(name) for name in planes}
    _, before = _save_checked(board, dst)
    had = _tracks(board)
    errors, after, _ = _close_all(slug, board, dst, plane_layers)
    budget = finish_budget()
    deadline = time.time() + budget if budget else None
    if sum(errors.values()) > sum(kinds.values()) or len(after) > len(before):
        print(f"{slug}: searched paths broke a rule ({errors}); removed")
        after = _undo(board, dst, had, [])
    else:
        kinds = errors
    for turn in range(ROUNDS):
        if deadline and time.time() > deadline:
            print(f"{slug}: out of time in the close stage; {len(after)} connections left", flush=True)
            break
        closed = False
        for u in list(after):
            if deadline and time.time() > deadline:
                break
            net, ids = _open_link(u)
            if net is None or ids not in {_open_link(v)[1] for v in after}:
                continue
            now = _free(slug, board, dst, planes, kinds, (net, ids, None), RIP_DEPTH, [], move_pairs=move_pairs)
            if now is not None:
                after, closed = now, True
        if not closed:
            break
    # ... but not a connection that has no path even with every movable track and via priced instead
    # of forbidden: its end is closed in by pads, planes, pairs and supply copper, and lifting the
    # rest opens nothing (three outer balls of the FPGA on 27 Nov). And not for longer than CLEAR_ALL_S.
    hopeless, until = set(), time.time() + CLEAR_ALL_S
    if deadline:
        until = min(until, deadline)
    for radius in CLEAR_ROUND:
        tried = set()                                 # by net: the rule check names a connection's two items anew on every run
        while time.time() < until:
            todo = [link for link in map(_open_link, after) if link[0] and link[0] not in tried | hopeless]
            if not todo:
                break
            net, ids = todo[0]
            tried.add(net)
            if radius == CLEAR_ROUND[0]:
                ends = maze.ends(board, ids)
                keep = set(planes.values()) | _pair_nets(board, coax=False) | {net}
                if not ends or not _maze_link(board, net, ends, rules_for(board), plane_layers, rip=_rippable(board, keep))[0]:
                    hopeless.add(net)
                    continue
            now = _clear(slug, board, dst, planes, kinds, (net, ids, None), radius)
            if now is not None:
                after = now
    for u in after:
        print(f"{slug}: {_open_link(u)[0]} has no path and no net in its way could be moved; left open")
    board.BuildConnectivity()
    return board, len(after), rule_errors(dst)


def finish(slug, board, dst, planes, fresh=False):
    """After the router: close what it boxed in (searched jumpers, plane vias), keep those links only
    if the rule check is no worse for them, and return the board's row for routed/status.csv.
    `fresh` says the board comes straight from the autorouter, with no pair tuned yet: the search
    may then move a pair's side out of a boxed-in pin's way (ROUTE_MOVE_PAIRS=1 says so for a board
    finished again, whose pairs then need make tune again)."""
    refresh_minimums(board)
    _WIDTHS[dst] = class_widths(board, slug)
    _PAIR_LAYERS[dst] = pair_layers(board, planes)
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    board.BuildConnectivity()
    _write(dst, board)
    left, kinds = board.GetConnectivity().GetUnconnectedCount(False), rule_errors(dst)
    if left:
        bare = dst + ".bare"
        shutil.copyfile(dst, bare)
        rules = rules_for(board)                    # the board's own netclass, not the 4-layer default
        closed = apply_jumpers(board, slug, tune_pairs.open_nets(dst), rules) if slug in JUMPERS else []
        if closed:
            pcbnew.ZONE_FILLER(board).Fill(board.Zones())
            _write(dst, board)             # open_pads() reads the file
        stitched = stitch_planes(board, dst, set(planes.values()) | supply_nets(slug) | set(STRIP_VIAS.get(slug, ())), rules)
        # Last, the pads that are on no plane net and still isolated: a short track to the nearest
        # copper of the same net that a track clears the way to.
        joined = join_pads(board, dst, rules)
        if closed or stitched or joined:
            pcbnew.ZONE_FILLER(board).Fill(board.Zones())
            board.BuildConnectivity()
            _write(dst, board)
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
    if left:
        board, left, kinds = maze_close(slug, board, dst, planes, kinds,
                                        move_pairs=fresh or _flag("ROUTE_MOVE_PAIRS"))
    reinforce_rails(board, slug, dst)
    sized = size_pairs(board, slug, dst)
    if sized:
        print(f"{slug}: {len(sized)} pairs given the width their sides' distance asks for, stretch by stretch: "
              f"{sum(r[1] for r in sized):.1f} mm changed, {sum(r[2] for r in sized):.1f} mm found no room to widen: "
              + ", ".join(r[0] for r in sized if r[2] >= 1.0), flush=True)
    returned = return_vias(board, slug, dst)
    if returned:
        print(f"{slug}: {len(returned)} return vias beside vias that change reference plane", flush=True)
    if repair_holes(board):
        pcbnew.ZONE_FILLER(board).Fill(board.Zones())
        _write(dst, board)
        print(f"{slug}: vias nudged clear of their neighbours' holes", flush=True)
    if drop_free_islands(board):
        _write(dst, board)
        print(f"{slug}: floating fill islands dropped", flush=True)
    board.BuildConnectivity()
    if not board.GetConnectivity().GetUnconnectedCount(False):
        import jlc_finish
        jlc_finish.finish(board, slug, _GONE)
        _write(dst, board)
    kinds = rule_errors(dst)
    board.BuildConnectivity()
    left = board.GetConnectivity().GetUnconnectedCount(False)
    on_planes = plane_tracks(board, planes)
    print(f"{slug}: {len(on_planes)} track segments on plane layers" + (
        f", {sum(t[2] for t in on_planes):.1f} mm, all last-resort stubs within {PLANE_STUB:g} mm of an end: "
        + ", ".join(sorted({t[0] for t in on_planes})) if on_planes else ""), flush=True)
    kicad.render(dst)                               # routed/<board>_top.png and _bottom.png for the viewer
    tracks = [t for t in board.GetTracks()]
    vias = sum(1 for t in tracks if t.Type() == pcbnew.PCB_VIA_T)
    return dict(board=slug, routed="yes" if left == 0 else "partly", unrouted=left, tracks=len(tracks) - vias, vias=vias,
                violations="; ".join(f"{k} {n}" for k, n in sorted(kinds.items())) or "none")


RAIL_DT = 20.0              # K: the rise the supply copper is sized for, between the audit's WARN (10) and FAIL (30)
RAIL_WIDE = 2.0             # mm: no supply track is made wider than this; past it the rail wants an area
RAIL_REACH = 1.5            # mm from a via that carries too much to the via put beside it
RAIL_LINK = 0.2             # mm: the track from a via to the one beside it; inside, it carries what a 0.2 mm barrel does
RAIL_TURNS = 60             # changes tried per rail
RAIL_FLOOD_MARGIN = 0.5     # mm beyond a rail's own copper on a layer that its pour may spread


def _rail_track(board, net, tag, view):
    """The board's track a cut of si_audit.rail_flow names: on its layer, of its width, through its point."""
    _, w, li, x, y = tag
    layer = board.GetLayerID(view.stack.names[li])
    for t in board.GetTracks():
        if t.Type() != pcbnew.PCB_TRACE_T or t.GetNetname() != net or t.GetLayer() != layer or abs(t.GetWidth() / 1e6 - w) > 1e-4:
            continue
        a, b = (t.GetStart().x / 1e6, t.GetStart().y / 1e6), (t.GetEnd().x / 1e6, t.GetEnd().y / 1e6)
        if _seg_pt(a, b, (x, y)) < 1e-3:
            return t, a, b, layer
    return None


def reinforce_rails(board, slug, dst, table=None):
    """Size the supply copper the router drew for the current each rail is budgeted (si_audit.rails,
    the numbers the audit reads): the audit's own network of the rail (si_audit.rail_flow) names the
    narrowest copper between the rail's source and its loads, and that copper is made to carry more
    until the rail heats by no more than RAIL_DT. A track is widened as far as the copper beside it
    allows; a via gets another beside it, joined on every layer the first one is used on. Nothing
    is trusted: a rail's changes are kept only if KiCad's rule check finds nothing new and no
    connection opens. Returns [(net, amps, carried before, carried after, needed)]."""
    import si_audit
    table = si_audit.rails(slug) if table is None else table
    if not table:
        return []
    rules, edges, areas = rules_for(board), board_edges(board), keepouts(board)
    errors, opened = _save_checked(board, dst)
    view = si_audit.View(board, slug)
    planes = BOARDS[slug][1] if slug in BOARDS else {}
    out, out_first = [], {}
    jobs = [(net, net, row[0], row[1], row[2], (), False)
            for net, row in sorted(table.items(), key=lambda kv: -kv[1][0])]
    splits = si_audit.rail_splits(slug)
    for net, (amps, sources, loads, _) in table.items():   # the branches the audit rates on their own
        for name, share, srcs, dsts, exclude, _, _ in si_audit.rail_branch_flows(
                view, net, amps, sources, loads, splits.get(net)):
            jobs.append((net, name, share, srcs, dsts, tuple(exclude), False))
    while jobs:
        net, name, amps, sources, loads, exclude, poured = jobs.pop(0)
        info = board.FindNet(net)
        if info is None:
            continue
        need = si_audit.rail_need(amps, RAIL_DT)
        first = last = None
        widened, added, stuck = [], [], set()
        if poured:                                    # second try for a rail the tracks and vias alone left short
            zones = flood_rail(board, net, view, need, planes)
            added += zones
            if not zones:
                continue
            _save_checked(board, dst)
            view = si_audit.View(board, slug)
        for _ in range(RAIL_TURNS):
            if name == net:
                flow = si_audit.rail_flow(view, net, sources, loads)
            else:                                     # one branch: only what its own ends can reach
                flow = si_audit.rail_flow(view, net, sources, loads, exact=True, exclude=list(exclude))
            last = flow["capacity"]
            first = last if first is None else first
            if last is None or last >= need or last <= 1e-6:
                break
            changed = False
            for tag in sorted(set(flow["cut"]), key=lambda t: t[1:]):
                if tag in stuck:
                    continue
                if tag[0] == "track":
                    found = _rail_track(board, net, tag, view)
                    if found and _widen(found, tag, need, net, board, view, edges, areas, rules, widened):
                        changed = True
                    else:
                        stuck.add(tag)
                elif _twin_via(board, info, tag, view, edges, areas, rules, added):
                    changed = True
                else:
                    stuck.add(tag)
                if changed:
                    break                             # one change, then ask the network again
            if not changed:
                break
            view.read_tracks()
        if widened or added:
            after, now = _save_checked(board, dst)
            was = next((row[3] for row in out if row[0] == name), None)
            idle = poured and was is not None and last is not None and last <= was + 1e-6     # a pour that carries nothing more
            if sum(after.values()) > sum(errors.values()) or len(now) > len(opened) or idle:
                for t, w in widened:
                    t.SetWidth(w)
                _drop(board, added)
                _save_checked(board, dst)
                view = si_audit.View(board, slug) if poured else view
                view.read_tracks()
                if not idle:
                    print(f"{slug}: sizing {name} for {amps:g} A broke a rule or opened a connection ({after}); put back", flush=True)
                last = was if idle else first
            else:
                errors, opened = after, now
        if first is None:
            continue
        short = last < need and last > 1e-6 and math.isfinite(last)
        if short and not poured and name == net:      # a whole rail still short: pour it (a branch follows its rail)
            jobs.insert(0, (net, net, table[net][0], table[net][1], table[net][2], (), True))
        out = [row for row in out if row[0] != name] + [(name, amps, out_first.setdefault(name, first), last, need)]
        if short and poured:
            print(f"{slug}: {name} carries {last:.2f} A at 10 K where {amps:g} A needs {need:.2f}; no room for more copper", flush=True)
        elif last != first:
            now_a = f"{last:.2f} A at 10 K" if math.isfinite(last) else "a pour all the way"
            print(f"{slug}: {name} sized for {amps:g} A: {first:.2f} A at 10 K to {now_a} ({len(widened)} tracks widened, "
                  f"{sum(isinstance(t, pcbnew.PCB_VIA) for t in added)} vias added, "
                  f"{sum(isinstance(t, pcbnew.ZONE) for t in added)} areas poured)", flush=True)
    return out


def _rail_width(need, outer):
    """The track width that carries `need` amps at 10 K on an outer or an inner layer (IPC-2221, the audit's)."""
    import si_audit
    lo, hi = 0.05, 50.0
    for _ in range(40):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if si_audit.ampacity(mid, outer) < need else (lo, mid)
    return math.ceil(hi * 100) / 100


def flood_rail(board, net, view, need, planes):
    """Pour a rail as copper on every signal layer it has a track on: one area over its tracks, pads
    and vias there, filling whatever the other nets leave free. Its minimum width is the width that
    carries the rail's whole current on that layer, so the pour has no neck below what the rail
    needs; where that width does not fit the pour is simply absent. Returns the zones."""
    info, out = board.FindNet(net), []
    skip = {board.GetLayerID(name) for name in planes}
    for layer in board.GetEnabledLayers().CuStack():
        if layer in skip:
            continue
        li = view.index[layer]
        pts = [p for s in view.segs.get(net, []) if s.li == li for p in (s.a, s.b)]
        if not pts:
            continue
        pts += [(p[2], p[3]) for p in view.pads.get(net, []) if li in p[4]]
        pts += [(v.x, v.y) for v in view.vias.get(net, []) if v.top <= li <= v.bot]
        m = RAIL_FLOOD_MARGIN
        box = (min(p[0] for p in pts) - m, min(p[1] for p in pts) - m, max(p[0] for p in pts) + m, max(p[1] for p in pts) + m)
        zone = pcbnew.ZONE(board)
        zone.SetLayer(layer)
        zone.SetNet(info)
        zone.SetAssignedPriority(2)
        o = zone.Outline()
        o.NewOutline()
        for x, y in ((box[0], box[1]), (box[2], box[1]), (box[2], box[3]), (box[0], box[3])):
            o.Append(pcbnew.FromMM(x), pcbnew.FromMM(y))
        zone.SetPadConnection(pcbnew.ZONE_CONNECTION_FULL)
        zone.SetLocalClearance(pcbnew.FromMM(0.1))
        zone.SetMinThickness(pcbnew.FromMM(min(RAIL_WIDE, _rail_width(need, li in (0, view.layers - 1)))))
        zone.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_ALWAYS)
        board.Add(zone)
        out.append(zone)
    return out


def _widen(found, tag, need, net, board, view, edges, areas, rules, widened):
    """Widen one track towards the width that carries `need` on its layer, as far as other nets'
    copper, the keep-outs and the board edge allow. True if it grew."""
    import si_audit
    t, a, b, layer = found
    outer = tag[2] in (0, view.layers - 1)
    lo, hi = tag[1], RAIL_WIDE
    for _ in range(30):                               # the width that carries `need`, by bisection
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if si_audit.ampacity(mid, outer) < need else (lo, mid)
    want = min(RAIL_WIDE, math.ceil(hi * 100) / 100)
    box = (min(a[0], b[0]) - want - 1, min(a[1], b[1]) - want - 1, max(a[0], b[0]) + want + 1, max(a[1], b[1]) + want + 1)
    copper = _copper(board, net, box, rules)
    w = want
    while w > tag[1] + 0.02:
        inside = all(edges[0] + EDGE_TRACK + w / 2 <= p[0] <= edges[2] - EDGE_TRACK - w / 2
                     and edges[1] + EDGE_TRACK + w / 2 <= p[1] <= edges[3] - EDGE_TRACK - w / 2 for p in (a, b))
        if inside and track_fits(a, b, layer, copper, rules._replace(track_w=w + 0.01), areas):
            widened.append((t, t.GetWidth()))
            t.SetWidth(pcbnew.FromMM(w))
            return True
        w = round(w - 0.05, 3) if w - 0.05 > tag[1] + 0.02 else round((w + tag[1]) / 2, 3)
    return False


def _twin_via(board, info, tag, view, edges, areas, rules, added):
    """A second via beside the one a rail's current squeezes through, of the same size, joined to it
    by a RAIL_LINK track on every layer the first is used on (where the rail's own area covers both,
    the area joins them). True if one was placed."""
    import si_audit
    net = info.GetNetname()
    _, drill, _, x, y = tag
    via = next((v for v in view.vias.get(net, []) if abs(v.x - x) < 1e-4 and abs(v.y - y) < 1e-4), None)
    if via is None:
        return False
    used = si_audit.via_layers(view, net, via)
    for li in range(via.top, via.bot + 1):            # and the layers where the rail's own area takes it
        island = view.planes.copper(li, x, y)
        if island and view.planes.net(island) == net:
            used.add(li)
    if via.top != 0 or via.bot != view.layers - 1 or not used:
        return False                                  # a blind via's twin would be another fabrication step: left alone
    vr = rules._replace(via_d=via.dia, via_drill=via.drill, hole_to_hole=via.drill + 0.3)
    link = rules._replace(track_w=RAIL_LINK + 0.01)
    reach = RAIL_REACH
    copper = _copper(board, net, (x - reach - 1, y - reach - 1, x + reach + 1, y + reach + 1), vr)
    n = int(reach / STEP)
    spots = sorted((math.hypot(i, k), (round(x + i * STEP, 3), round(y + k * STEP, 3)))
                   for i in range(-n, n + 1) for k in range(-n, n + 1) if (i or k) and math.hypot(i, k) * STEP <= reach)
    for _, p in spots:
        if math.hypot(p[0] - x, p[1] - y) < via.dia + 0.05 or not via_fits(p, copper, edges, vr, areas):
            continue
        tracks = []
        for li in sorted(used):
            island = view.planes.copper(li, p[0], p[1])
            if island and view.planes.net(island) == net and island == view.planes.copper(li, x, y):
                continue
            layer = board.GetLayerID(view.stack.names[li])
            if not track_fits((x, y), p, layer, copper, link, areas):
                tracks = None
                break
            tracks.append(layer)
        if tracks is None:
            continue
        twin = _add_via(board, info, p[0], p[1], vr)
        added.append(twin)
        for layer in tracks:
            added.append(_add_track(board, info, layer, (x, y), p, rules._replace(track_w=RAIL_LINK)))
        return True
    return False


# Boards whose differential pairs are routed as coupled pairs before the autorouter runs, and locked:
# Freerouting 1.9.0 has no pair mode and routes the two sides as two nets. Before, because on a
# routed board no corridor is left for two tracks side by side (tried on the 4-layer card on 25 Nov:
# none of its three pairs found one). Tried on all four 8-layer boards on 25 Nov and kept on the HDMI
# card only: on the frame the pairs are 2.5 to 10 mm long, 60 % of it within 1.5 mm of a pad, and no
# pair laid coupled read over 71 %; on the 12-camera card five locked pairs left the autorouter one to
# four connections short on both full routes; on the compute board ten or eleven locked pairs left USBC_TX1
# 2.4 mm unmatched with no room to tune (first route) or I2C_SDA open (second). The HDMI card's are searched by name, not shortest
# first: shortest first, CSI3_CLK fell back and was then closed in by its two locked neighbours.
PAIR_BOARDS = ("uno_adp_gmsl", "uno_capture", "uno_adp_hdmi")
PAIR_OFF_PLANE = 6          # a step of a coupled pair on a layer with no ground plane beside it costs this many
# and on a layer with ground on one side only this many, where the board has a layer between two
# ground planes: that one is a stripline, shielded both ways, and the outer layers are the parts'
PAIR_ONE_SIDE = 3
# Boards whose pairs are searched shortest first, not by name. The capture board's twelve camera
# pairs leave J1 side by side for J2: the one with the furthest to go taken first runs along the pin
# row and over the places where the others would change layer; the shortest first, each next one
# passes outside the vias of the last.
PAIR_SHORT_FIRST = ("uno_capture",)
PAIR_ROW = 0.45             # mm: two pads of a pair closer than this are pins of a fine-pitch row, left straight out (maze.PAIR_ASIDE)
PAIR_NODES = 6_000_000      # cells one pair's search may expand: the capture board is 3.2 million cells over its six layers
# How far from its two ends a pair's search may stray. The capture board's four camera pass-through
# pairs cross the 15 mm FPGA, so a straight run is blocked and the search has to go round it: at the
# default 4 mm it never looks at the way round, and CSI2/CSI3 stayed open on every route.
PAIR_REACH = {"uno_capture": 10.0}
PAIR_NODES_FOR = {"uno_capture": 8_000_000}
# Copper kept clear of a coupled pair along its run, where a board asks for more than the rule's
# clearance: at 0.075 mm the capture board's twelve camera pairs would lie closer to each other than
# the two sides of one pair do (0.1 mm).
PAIR_SPACE = {"uno_capture": 0.2}
PAIR_MARGINS = (maze.MARGIN, 0.03)      # mm kept beyond the clearance by a pair's centre line: first try, second try


# The capture board's camera pairs are kept off In2 and In3: those are the two inner signal layers
# between the ground planes where the slow lines' escapes had no channel (the documented cause of
# its 21 open links), and the pairs fit on the outer-referenced layers. None on any other board.
PAIR_LAYERS_FOR = {"uno_capture": ("F.Cu", "In5.Cu", "In6.Cu", "In8.Cu")}


def pair_layers(board, planes):
    """The copper layers a differential pair should run on: the signal layers with a ground plane on
    a neighbouring layer, as layer ids. Every signal layer when none has one."""
    stack = list(board.GetEnabledLayers().CuStack())
    ground = {board.GetLayerID(name) for name, net in planes.items() if net == "GND"}
    closed = {board.GetLayerID(name) for name in planes}
    signal = [layer for layer in stack if layer not in closed]
    good = {layer for layer in signal
            if any(0 <= i < len(stack) and stack[i] in ground for i in (stack.index(layer) - 1, stack.index(layer) + 1))}
    allow = PAIR_LAYERS_FOR.get(_slug(board))
    if allow:
        good &= {board.GetLayerID(name) for name in allow}
    return good or set(signal)


def couple_pairs(board, slug, dst, planes, lock=False):
    """Route each differential pair of the board as one: take the two sides' tracks away if it has
    any, search a centre line for both at the class width and gap (maze.find_pair), split it into
    the two tracks with a via each where it changes layer, and join the four pads to their ends by
    the ordinary search. A pair is kept only if KiCad's rule check finds nothing new, both nets are
    whole and no other connection opened; otherwise the board is put back. `lock` locks what is
    kept, so the autorouter routes round it. Returns ([pairs coupled], [(pair, why not)])."""
    from model import IMPEDANCE
    widths, rules = class_widths(board, slug), rules_for(board)
    gap = IMPEDANCE[board.GetCopperLayerCount()][2]
    plane_layers = {board.GetLayerID(name) for name in planes}
    good = pair_layers(board, planes)
    stack = list(board.GetEnabledLayers().CuStack())
    ground = {board.GetLayerID(name) for name, net in planes.items() if net == "GND"}
    inside = {layer for layer in good if ground & set(stack[:stack.index(layer)]) and ground & set(stack[stack.index(layer):])}
    dear = {layer: PAIR_OFF_PLANE for layer in stack if layer not in good}
    if inside:
        dear.update({layer: PAIR_ONE_SIDE for layer in good - inside})
    span = _blind_span(board)
    space = max(maze.MARGIN, PAIR_SPACE.get(slug, 0.0) - rules.clear)
    errors, opened = _save_checked(board, dst)
    done, left = [], []

    def far(base):                                    # mm between the two ends of the pair's P side
        at = [p.GetPosition() for f in board.GetFootprints() for p in f.Pads() if p.GetNetname() == base + "_P" and p.GetNumber()]
        return round((at[0] - at[-1]).EuclideanNorm() / 1e6, 1) if at else 0.0

    order = (lambda base: (far(base), base)) if slug in PAIR_SHORT_FIRST else None
    asked = _wanted_pairs(board)
    for base in sorted({n[:-2] for n in _pair_nets(board)}, key=order):
        if tune_pairs.single_ended(board, base):
            continue                                  # a coax input and its termination, not a pair
        if asked and base not in asked:
            continue                                  # one pair of a routed board laid again, the others left alone
        nets = (base + "_P", base + "_N")
        width = widths.get(board.FindNet(nets[0]).GetNetClassName())
        pads = [[p for f in board.GetFootprints() for p in f.Pads() if p.GetNetname() == n and p.GetNumber()] for n in nets]
        if not width or any(len(v) < 2 for v in pads):
            continue                                  # not in a pair class, or a side without two ends
        # A side may carry a third pad: a series capacitor's pin or an ESD array's tap. The two pads
        # farthest apart are the pair's ends; the rest are joined to the coupled run once it is laid.
        at = lambda p: (p.GetPosition().x, p.GetPosition().y)
        taps = [[], []]
        if any(len(v) > 2 for v in pads):
            for i, v in enumerate(pads):
                a, b = max(((a, b) for a in v for b in v if at(a) != at(b)),
                           key=lambda ab: (ab[0].GetPosition() - ab[1].GetPosition()).EuclideanNorm())
                taps[i] = [p for p in v if at(p) not in (at(a), at(b))]
                pads[i] = [a, b]
        mate = [min(pads[1], key=lambda q: (q.GetPosition() - p.GetPosition()).EuclideanNorm()) for p in pads[0]]
        if mate[0] is mate[1]:
            left.append((base, "its two ends are not two pairs of pads"))
            continue
        ends, straight = [], []
        for p, q in zip(pads[0], mate):
            on = [la for la in p.GetLayerSet().CuStack() if la in q.GetLayerSet().CuStack() and la not in plane_layers]
            ends.append(((p.GetPosition().x + q.GetPosition().x) / 2e6, (p.GetPosition().y + q.GetPosition().y) / 2e6,
                         on[0] if on else None))
            dx, dy = (q.GetPosition().x - p.GetPosition().x) / 1e6, (q.GetPosition().y - p.GetPosition().y) / 1e6
            apart = math.hypot(dx, dy)
            straight.append((dx / apart, dy / apart) if 0 < apart < PAIR_ROW else None)
        # Before the autorouter (`lock`) the pair's nets carry only their fanout: a ball's dogbone or
        # in-pad via, an escape. That stays; on a routed board the two sides' tracks are what is replaced.
        mine = [] if lock else [t for t in board.GetTracks() if t.GetNetname() in nets]
        # A second search may use an inner layer with ground on one side at the price of the others,
        # where the first, kept to the layers between two planes, found no way: the last pairs of a row.
        # The outer layers keep their price: at par a pair ran 39 mm across the top side.
        easy = {k: v for k, v in dear.items() if v != PAIR_ONE_SIDE or k in (stack[0], stack[-1])}
        costs = [dear] + ([easy] if easy != dear else [])
        # ... and a second try further from other copper when the first breaks a rule: a sharp corner of
        # the centre line pushes its outer side out by more than the search allows for
        margins = (space, space + PAIR_MARGINS[1]) if slug in PAIR_SPACE else PAIR_MARGINS
        for cost, margin in [(c, m) for c in costs for m in margins]:
            had = _tracks(board)
            removed = list(mine)
            for t in removed:
                board.Remove(t)
            path = maze.find_pair(board, nets, ends[0], ends[1], width, gap, rules, plane_layers, sys.modules[__name__],
                                  margin=margin, layer_cost=cost, blind=span,
                                  nodes=PAIR_NODES_FOR.get(slug, PAIR_NODES),
                                  reach=PAIR_REACH.get(slug, 4.0), straight=straight) \
                if None not in (ends[0][2], ends[1][2]) else None
            why = "no room for the two sides together between its breakouts"
            sides = maze.split_pair(path, width, gap, maze.pair_pitch(rules)) if path else None
            if path and not sides:
                why = "its two ends are too close together for a run side by side"
            if sides:
                # P takes the left tracks or the right ones, whichever leaves the four pads nearer the ends of their sides
                def reach(left):
                    return sum(math.hypot(pad.GetPosition().x / 1e6 - tip[0], pad.GetPosition().y / 1e6 - tip[1])
                               for n in (0, 1) for pad, tip in zip(pads[0] if n == 0 else mate, sides[0 if (n == 0) == left else 1][2]))
                p_left = reach(True) <= reach(False)
                for n, net in enumerate(nets):
                    tracks, vias, _ = sides[0 if (n == 0) == p_left else 1]
                    info = board.FindNet(net)
                    for layer, a, b, w in tracks:
                        if math.hypot(b[0] - a[0], b[1] - a[1]) > 1e-6:
                            _add_track(board, info, layer, a, b, rules._replace(track_w=w))
                    for (x, y), change in zip(vias, maze.pair_changes(path)):
                        via = _add_via(board, info, x, y, rules)
                        if span and set(change) <= set(span):     # inside the sub-laminate: it stops at its last layer
                            via.SetViaType(pcbnew.VIATYPE_BLIND)
                            via.SetLayerPair(span[0], span[-1])
                for n, net in enumerate(nets):
                    tips = sides[0 if (n == 0) == p_left else 1][2]
                    for pad, tip in zip(pads[0] if n == 0 else mate, tips):
                        c = pad.GetPosition()
                        link = _maze_link(board, net, [(c.x / 1e6, c.y / 1e6, list(pad.GetLayerSet().CuStack())),
                                                       (tip[0], tip[1], [tip[2]])], rules, plane_layers, breakout=True)
                        if link[0]:
                            maze.draw(board, net, link[0], link[1], link[3], sys.modules[__name__], _blind_span(board))
                # A side's pad must be joined to the end of the coupled run beside it, on the pad's own
                # layer. A link that needed a via of its own went somewhere else: on the capture board one
                # side reached its far pad on another layer and left its half of the pair a dead stub.
                own = [sum(1 for t in board.GetTracks() if t.Type() == pcbnew.PCB_VIA_T and t.GetNetname() == net
                           and t.m_Uuid.AsString() not in had) for net in nets]
                for i, net in enumerate(nets):        # a series capacitor's pin or an ESD array's tap
                    if not taps[i]:
                        continue
                    runs = sides[0 if (i == 0) == p_left else 1][0]
                    spots = [(x, y, layer) for layer, a, b, _ in runs for x, y in (a, b)]
                    for pad in taps[i]:
                        c = pad.GetPosition()
                        px, py = c.x / 1e6, c.y / 1e6
                        tx, ty, tl = min(spots, key=lambda t: math.hypot(t[0] - px, t[1] - py))
                        link = _maze_link(board, net, [(px, py, list(pad.GetLayerSet().CuStack())), (tx, ty, [tl])],
                                          rules, plane_layers, breakout=True)
                        if link[0]:
                            maze.draw(board, net, link[0], link[1], link[3], sys.modules[__name__], _blind_span(board))
                after, now = _save_checked(board, dst)
                gaps = [net for net in nets if _gap(board, net) is not None]
                if sum(after.values()) <= sum(errors.values()) and len(now) <= len(opened) \
                        and not gaps and own == [len(sides[0][1])] * 2:
                    errors, opened = after, now
                    done.append(base)
                    for t in board.GetTracks():
                        if lock and t.GetNetname() in nets:
                            t.SetLocked(True)
                    _GONE.extend(removed)             # held, not freed: see _drop()
                    print(f"{slug}: {base} routed as a coupled pair", flush=True)
                    break
                why = (f"the coupled route broke a rule or left a connection open ({after or 'no rule'}, "
                       f"{len(now)} open against {len(opened)})")
                if own != [len(sides[0][1])] * 2:
                    why = "a side did not reach its pad from the end of the coupled run"
                elif gaps:
                    why = f"{gaps[0]} still has a gap after the coupled run and the joins of its extra pads"
            _undo(board, dst, had, removed)
        else:
            left.append((base, why))
            print(f"{slug}: {base} stays as the autorouter left it: {why}", flush=True)
    return done, left


PAIR_APART = 0.5            # mm: a shorter stretch of a pair's side keeps the width of the stretch before it
PAIR_STEP = 0.1             # mm between the points of a side at which the distance to its partner is taken
PAIR_BAND = 0.015           # mm: points whose widths differ by no more than this are one stretch
# Boards whose pairs the autorouter lays at the width of a line on its own, layer by layer, and
# size_pairs() then narrows wherever the two sides do run together. The other way round (laid at the
# class width, widened afterwards where the sides are apart) the HDMI card had no room beside 375 mm
# of the 690 mm that wanted widening, and three pairs still read more than 20 % high (25 Nov).
LONE_ROUTED = ("uno_adp_hdmi", "uno_adp_gmsl12", "uno_compute", "uno_som")


def lone_width(stack, li, plane_idx, target, pitch, floor):
    """The width at which one side of a `target` ohm pair is on target on copper layer li with its
    partner's centre line `pitch` mm from its own (math.inf: alone): 2 Z0(w) k(pitch - w) = target, by
    the forms the class widths and the audit use (model.Stack.line, coupling_*). Never under
    `floor`, the fabricator's minimum. None on a layer with no plane beside it."""
    from model import coupling_microstrip, coupling_stripline
    up, down = stack.planes_beside(li, plane_idx)

    def z(w):
        z0, _, kind, hb = stack.line(li, w, up, down)
        if z0 is None:
            return None
        coupling = coupling_stripline if kind == "stripline" else coupling_microstrip
        return 2 * z0 * (coupling(max(pitch - w, 0.0), hb) if math.isfinite(pitch) else 1.0)
    if z(0.1) is None:
        return None
    return max(floor, round(kicad._solve(z, target), 3))


def router_widths(count, thickness, planes):
    """{class: {layer name: mm}} as the autorouter is given them on a LONE_ROUTED board: a pair class
    at the width of one side on its own (half the pair's impedance, single-ended), every other class
    at its own width."""
    out = kicad.class_widths(count, thickness, planes)
    for name, _, width in kicad.CLASSES:
        if isinstance(width, tuple) and width[0] == "pair" and name in out:
            lone = {layer: kicad.trace(width[1] / 2, count, False, layer, planes, thickness) for layer in out[name]}
            out[name] = {layer: w for layer, w in lone.items() if w}
    return out


def size_pairs(board, slug, dst, only=None):
    """Give every stretch of a differential pair the width its distance to the partner asks for. A
    class width is the width of a side with the other side one class gap away; the autorouter has no
    pair mode and runs the two sides apart as often as together, and apart a side of the class width
    reads 20 to 30 % high on an inner layer (25 Nov audit). Two lines of half the target each are
    the same differential impedance, so each side is walked in steps of PAIR_STEP, the width that
    puts the pair on target at that distance from the partner is taken (lone_width), and each
    stretch of like widths is cut out of its track and set to its own: narrower always, wider as far
    as the copper beside it allows. A pair whose sides are apart is then on target but still not
    coupled: it has lost the rejection of noise common to both sides, and the audit goes on saying
    so. A pair's changes are kept only if KiCad's rule check finds nothing new and no connection
    opens. `only` names the pairs to do. Returns [(pair, mm changed, mm that found no room)]."""
    import si_audit
    from model import Stack
    planes = BOARDS[slug][1] if slug in BOARDS else {}
    count = board.GetCopperLayerCount()
    stack = Stack(count, pcbnew.ToMM(board.GetDesignSettings().GetBoardThickness()), slug)
    index = {board.GetLayerID(n): i for i, n in enumerate(stack.names)}
    plane_idx = {stack.names.index(n) for n in planes if n in stack.names}      # only planes this stack has
    floor = kicad.rules(_slug(board), count)[0]
    rules, edges, areas = rules_for(board), board_edges(board), keepouts(board)
    errors, opened = _save_checked(board, dst)
    out = []
    for base in sorted({n[:-2] for n in _pair_nets(board, coax=False)}):
        cls = si_audit.net_class(base + "_P")
        if (only is not None and base not in only) or not cls or cls[1] != "pair":
            continue
        had, removed, done, short = _tracks(board), [], 0.0, 0.0
        plan = []                                            # (track, [(from mm, to mm, width)]) for both sides, from the board as it is
        for net, partner in ((base + "_P", base + "_N"), (base + "_N", base + "_P")):
            for t in [t for t in board.GetTracks() if t.Type() == pcbnew.PCB_TRACE_T and t.GetNetname() == net]:
                li = index.get(t.GetLayer())
                a, b = (t.GetStart().x / 1e6, t.GetStart().y / 1e6), (t.GetEnd().x / 1e6, t.GetEnd().y / 1e6)
                span = math.hypot(b[0] - a[0], b[1] - a[1])
                if li is None or li in plane_idx or span < 1e-6 or lone_width(stack, li, plane_idx, cls[2], math.inf, floor) is None:
                    continue
                other = [((o.GetStart().x / 1e6, o.GetStart().y / 1e6), (o.GetEnd().x / 1e6, o.GetEnd().y / 1e6))
                         for o in board.GetTracks()
                         if o.Type() == pcbnew.PCB_TRACE_T and o.GetNetname() == partner and o.GetLayer() == t.GetLayer()]
                n = max(1, int(math.ceil(span / PAIR_STEP)))
                at = lambda d, a=a, b=b, span=span: (a[0] + (b[0] - a[0]) * d / span, a[1] + (b[1] - a[1]) * d / span)
                want = []
                for k in range(n):
                    pitch = min((_seg_pt(p, q, at((k + 0.5) * span / n)) for p, q in other), default=math.inf)
                    want.append(lone_width(stack, li, plane_idx, cls[2], pitch if pitch < 1.0 else math.inf, floor))
                runs = []                                    # [first sample, one past the last, width]
                for k, w in enumerate(want):
                    if runs and abs(w - runs[-1][2]) <= PAIR_BAND:
                        runs[-1][1] = k + 1
                    else:
                        runs.append([k, k + 1, w])
                merged = []
                for k, j, w in runs:                         # a stretch too short to matter takes its neighbour's width
                    if merged and (j - k) * span / n < PAIR_APART:
                        merged[-1][1] = j
                    else:
                        merged.append([k, j, w])
                plan.append((t, a, b, span, [(k * span / n, j * span / n, w) for k, j, w in merged]))
        for t, a, b, span, runs in plan:
            w0, net, info = t.GetWidth() / 1e6, t.GetNetname(), t.GetNet()
            at = lambda d: (a[0] + (b[0] - a[0]) * d / span, a[1] + (b[1] - a[1]) * d / span)
            pieces = []
            for d0, d1, want in runs:
                got = w0
                if want < w0 - 0.005:
                    got = want
                elif want > w0 + 0.005:
                    p, q = at(d0), at(d1)
                    copper = _copper(board, net, (min(p[0], q[0]) - want - 1, min(p[1], q[1]) - want - 1,
                                                  max(p[0], q[0]) + want + 1, max(p[1], q[1]) + want + 1), rules)
                    for step in range(5):                     # the whole width, or what part of it fits
                        trial = round(want - (want - w0) * step / 5, 3)
                        inside = all(edges[0] + EDGE_TRACK + trial / 2 <= c[0] <= edges[2] - EDGE_TRACK - trial / 2
                                     and edges[1] + EDGE_TRACK + trial / 2 <= c[1] <= edges[3] - EDGE_TRACK - trial / 2 for c in (p, q))
                        if inside and track_fits(p, q, t.GetLayer(), copper, rules._replace(track_w=trial + 0.01), areas):
                            got = trial
                            break
                    if got < want - 0.005:
                        short += d1 - d0
                if abs(got - w0) > 0.0005:
                    done += d1 - d0
                if pieces and abs(pieces[-1][2] - got) < 0.0005:
                    pieces[-1] = (pieces[-1][0], d1, got)
                else:
                    pieces.append((d0, d1, got))
            if len(pieces) == 1 and abs(pieces[0][2] - w0) < 0.0005:
                continue
            locked = t.IsLocked()
            board.Remove(t)
            removed.append(t)
            for d0, d1, width in pieces:
                _add_track(board, info, t.GetLayer(), at(d0), at(d1), rules._replace(track_w=width)).SetLocked(locked)
        if removed:
            after, now = _save_checked(board, dst)
            if sum(after.values()) > sum(errors.values()) or len(now) > len(opened):
                _undo(board, dst, had, removed)
                print(f"{slug}: sizing {base} for the distance between its sides broke a rule or opened a connection ({after}); put back",
                      flush=True)
                continue
            errors, opened = after, now
            _GONE.extend(removed)
        if done or short:
            out.append((base, round(done, 2), round(short, 2)))
    return out


def plane_tracks(board, planes):
    """Tracks on the board's plane layers that are not the plane's own net: [(net, layer, mm)]."""
    ids = {board.GetLayerID(name): (name, net) for name, net in planes.items()}
    return [(t.GetNetname(), ids[t.GetLayer()][0], t.GetLength() / 1e6) for t in board.GetTracks()
            if t.Type() == pcbnew.PCB_TRACE_T and t.GetLayer() in ids and t.GetNetname() != ids[t.GetLayer()][1]]


RETURN_STEP = 0.05          # mm: the grid searched round a via that changes reference plane
RETURN_MARGIN = 0.03        # mm inside si_audit.STITCH (1 mm), so rounding cannot put the via outside it


def _return_lands(board, lid, net, p):
    """True if a through via of `net` at p lands in a zone of the net on copper layer `lid`: the
    outline covers the point and no higher-priority zone of another net lies over it (reaches_plane,
    for one layer)."""
    at = pcbnew.VECTOR2I(pcbnew.FromMM(p[0]), pcbnew.FromMM(p[1]))
    zones = [z for z in board.Zones() if not z.GetIsRuleArea() and z.GetLayer() == lid]
    return any(z.GetNetname() == net and z.Outline().Contains(at) and not any(
        o.GetNetname() != net and o.GetLayer() == z.GetLayer() and o.GetAssignedPriority() > z.GetAssignedPriority()
        and o.Outline().Contains(at) for o in zones) for z in zones)


def _return_holes_clear(board, p, rules, net):
    """A via of `net` at p whose land keeps `rules.hole_clear` from every other net's drill, the
    other way round from via_fits: there our drill is checked against their copper, and KiCad's
    hole clearance also holds a neighbour's drill clear of our land. A 0.45 mm via beside a 0.30 mm
    one left 0.175 mm on the 4-layer card."""
    for t in board.GetTracks():
        if t.Type() != pcbnew.PCB_VIA_T or t.GetNetname() == net:
            continue
        c = t.GetPosition()
        if math.hypot(p[0] - c.x / 1e6, p[1] - c.y / 1e6) - rules.via_d / 2 - t.GetDrillValue() / 2e6 < rules.hole_clear - 1e-9:
            return False
    for fp in board.GetFootprints():
        for pad in fp.Pads():
            ds = pad.GetDrillSize()
            if not ds.x or not ds.y or pad.GetNetname() == net:
                continue
            c = pad.GetPosition()
            if math.hypot(p[0] - c.x / 1e6, p[1] - c.y / 1e6) - rules.via_d / 2 - max(ds.x, ds.y) / 2e6 < rules.hole_clear - 1e-9:
                return False
    return True


def _return_nets(view):
    """The nets whose vias the audit checks for a return via: both sides of each controlled pair and
    each single-ended controlled net that is not a termination stub (si_audit.audit_board)."""
    import si_audit
    bases = sorted(tune_pairs.skews(view.board))
    in_pair, out = set(), []
    for base in bases:
        cls = si_audit.net_class(base + "_P")
        if not cls or cls[1] != "pair":
            continue
        in_pair |= {base + "_P", base + "_N"}
        out += [base + "_P", base + "_N"]
    for net in sorted(view.segs):
        cls = si_audit.net_class(net)
        if net in in_pair or not cls or cls[1] in ("power", "pair"):
            continue
        if net[-2:] in ("_N", "_T") and tune_pairs.single_ended(view.board, net[:-2]):
            continue
        out.append(net)
    return out


def return_vias(board, slug, dst):
    """A via that changes reference plane needs a return via beside it: the audit (si_audit.STITCH)
    warns when none of the two planes' common net is within 1 mm. For each such via of an audited
    net whose planes share GND, add a through GND via on the nearest spot inside the limit where it
    fits: clear of every other net on every layer (via_fits), clear of every drill the other way
    round (_return_holes_clear), outside the keepouts, and inside the GND zone outline on both
    planes it is to join, so the fill connects it to both. Vias that change between GND and a supply
    plane are left: only a capacitor can join those planes. The changes are kept only if KiCad's
    rule check finds nothing new and no connection opens. Returns [(net, x, y, return x, return y)]."""
    import si_audit
    view = si_audit.View(board, slug)
    errors, opened = _save_checked(board, dst)
    lid = {i: board.GetLayerID(view.stack.names[i]) for i in range(view.layers)}
    edges, areas = board_edges(board), keepouts(board)
    trials = (rules_for(board), rules_for(board, smallest=True))
    added, vias_added = [], []
    for net in _return_nets(view):
        vias, _ = si_audit.audit_vias(view, net, None)
        for d in vias:
            if d["stitch"] is not False or "capacitor" in d["why"]:
                continue
            v = d["via"]
            a, b = min(d["used"]), max(d["used"])
            ra, rb = view.nominal(a, v.x, v.y), view.nominal(b, v.x, v.y)
            common = set(ra.values()) & set(rb.values())
            gnd = "GND" if "GND" in common else (sorted(common)[0] if len(common) == 1 else None)
            if gnd is None or board.FindNet(gnd) is None:
                continue
            la = [l for l, n in ra.items() if n == gnd]
            lb = [l for l, n in rb.items() if n == gnd]
            found = None
            for rules in trials:
                reach = si_audit.STITCH - RETURN_MARGIN
                box = (v.x - reach - rules.via_d, v.y - reach - rules.via_d,
                       v.x + reach + rules.via_d, v.y + reach + rules.via_d)
                copper = _copper(board, gnd, box, rules)
                n = int(reach / RETURN_STEP)
                spots = sorted((math.hypot(i, k) * RETURN_STEP, (round(v.x + i * RETURN_STEP, 3), round(v.y + k * RETURN_STEP, 3)))
                               for i in range(-n, n + 1) for k in range(-n, n + 1)
                               if math.hypot(i, k) * RETURN_STEP <= reach)
                for _, p in spots:
                    if not via_fits(p, copper, edges, rules, areas) or not _return_holes_clear(board, p, rules, gnd):
                        continue
                    if any(_return_lands(board, lid[l], gnd, p) for l in la) and \
                            any(_return_lands(board, lid[l], gnd, p) for l in lb):
                        found = (p, rules)
                        break
                if found:
                    break
            if found is None:
                continue
            p, rules = found
            vias_added.append(_add_via(board, board.FindNet(gnd), p[0], p[1], rules))
            added.append((net, v.x, v.y, p[0], p[1]))
    if not added:
        return []
    after, now = _save_checked(board, dst)
    if sum(after.values()) > sum(errors.values()) or len(now) > len(opened):
        _drop(board, vias_added)
        _save_checked(board, dst)
        print(f"{slug}: {len(added)} return vias broke a rule or opened a connection ({after}); put back", flush=True)
        return []
    return added


def save(rows):
    """Merge rows into routed/status.csv, which the viewer reads live."""
    path = os.path.join(ROOT, "routed", "status.csv")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    # Boards are routed in parallel (one process each), and each merges its row into this file:
    # without a lock, two that finish together each write back the other's stale row.
    with open(path + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        old = {r["board"]: r for r in _status_rows(path)}
        # a row written without the router's run (--finish) keeps the version the board was routed with
        old.update({r["board"]: dict(r, router=r.get("router") or old.get(r["board"], {}).get("router", "")) for r in rows})
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=["board", "routed", "unrouted", "tracks", "vias", "violations", "router"],
                           restval="", lineterminator="\n")
        w.writeheader()
        w.writerows(old[k] for k in BOARDS if k in old)
        kicad.atomic_write(path, buf.getvalue())


def _given(args):
    """The board names a mode's arguments give; an unknown one stops the run naming the choices.
    Empty means the mode's own default (the boards already routed)."""
    names = args[1:]
    unknown = [n for n in names if n not in BOARDS]
    if unknown:
        raise SystemExit(f"unknown board {', '.join(unknown)}; choose from {', '.join(BOARDS)}")
    return names


def main():
    for sig in (signal.SIGTERM, signal.SIGHUP):      # stopped from outside: put back, do not half-save
        signal.signal(sig, _stop)
    args = sys.argv[1:]
    if args[:1] == ["--lay"]:                        # supply copper only: what it connects, and the rule check
        for slug in _given(args):
            errors, joined, stranded = lay(slug)
            _keep(os.path.join(ROOT, "routed", slug + ".kicad_pcb"))
            print(f"{slug}: supply copper connects {joined} pads; left out: {stranded or 'none'}; rule check: {errors or 'none'}")
        return
    if args[:1] == ["--pairs"]:                      # route the pairs of boards already routed again, coupled
        for slug in _given(args):
            dst = os.path.join(ROOT, "routed", slug + ".kicad_pcb")
            board = pcbnew.LoadBoard(dst)
            _WIDTHS[dst] = class_widths(board, slug)
            done, left = couple_pairs(board, slug, dst, BOARDS[slug][1])
            _keep(dst)
            print(f"{slug}: {len(done)} pairs coupled ({', '.join(done) or 'none'}); {len(left)} left as they were")
        return
    if args[:1] == ["--pair-widths"]:               # the single line's width where a pair's sides run apart
        for slug in _given(args):
            dst = os.path.join(ROOT, "routed", slug + ".kicad_pcb")
            board = pcbnew.LoadBoard(dst)
            for base, changed, short in size_pairs(board, slug, dst):
                print(f"{slug}: {base}: {changed:g} mm changed, {short:g} mm had no room to widen")
            _keep(dst)
        return
    if args[:1] == ["--returns"]:                    # return vias beside vias that change reference plane
        path = os.path.join(ROOT, "routed", "status.csv")
        old = {r["board"]: r for r in _status_rows(path)}
        for slug in _given(args):
            dst = os.path.join(ROOT, "routed", slug + ".kicad_pcb")
            board = pcbnew.LoadBoard(dst)
            added = return_vias(board, slug, dst)
            _keep(dst)
            tracks = list(board.GetTracks())
            vias = sum(1 for t in tracks if t.Type() == pcbnew.PCB_VIA_T)
            save([dict(old.get(slug, dict(board=slug, routed="yes", unrouted=0, violations="none")),
                       tracks=len(tracks) - vias, vias=vias)])
            print(f"{slug}: {len(added)} return vias added")
        return
    if args[:1] == ["--rails"]:                      # size the supply copper of boards already routed
        for slug in _given(args):
            dst = os.path.join(ROOT, "routed", slug + ".kicad_pcb")
            board = pcbnew.LoadBoard(dst)
            for net, amps, first, last, need in reinforce_rails(board, slug, dst):
                print(f"{slug}: {net} {amps:g} A: carries {first:.2f} A at 10 K before, {last:.2f} after; needs {need:.2f}")
            _keep(dst)
        return
    if args[:1] == ["--finish"]:                     # close links on boards already routed, without the router
        for slug in _given(args) or [n for n in BOARDS if os.path.exists(os.path.join(ROOT, "routed", n + ".kicad_pcb"))]:
            dst = os.path.join(ROOT, "routed", slug + ".kicad_pcb")
            board = pcbnew.LoadBoard(dst)
            for ref in sync_placement(board, os.path.join(ROOT, BOARDS[slug][0], slug + "_pos.csv"),
                                      fixed=set(BOARDS[slug][1].values())):
                print(f"{slug}: moved {ref} to its generated place; took away the copper to its old pads and under its new")
            for pin, nets in re_escape(board, slug, rules_for(board)):
                print(f"{slug}: escape via placed beside {pin}; took away copper of {', '.join(nets) or 'nothing'}")
            row = finish(slug, board, dst, BOARDS[slug][1])
            save([row])
            _keep(dst)
            print(f"{slug}: {row['routed']}, {row['unrouted']} connections left, rule check: {row['violations']}")
        return
    if args[:1] == ["--pour"]:                       # ground pour on both outer layers of boards already routed
        for slug in _given(args) or [n for n in BOARDS if os.path.exists(os.path.join(ROOT, "routed", n + ".kicad_pcb"))]:
            dst = os.path.join(ROOT, "routed", slug + ".kicad_pcb")
            board = pcbnew.LoadBoard(dst)
            before = rule_errors(dst)
            zones = pour_gnd(board)
            pcbnew.ZONE_FILLER(board).Fill(board.Zones())
            drop_free_islands(board)
            board.BuildConnectivity()
            _write(dst, board)
            after = rule_errors(dst)
            if sum(after.values()) > sum(before.values()):
                for z in zones:
                    board.Remove(z)
                pcbnew.ZONE_FILLER(board).Fill(board.Zones())
                board.BuildConnectivity()
                _write(dst, board)
                print(f"{slug}: ground pour dropped; rule check {sum(after.values())} against {sum(before.values())} errors")
            else:
                print(f"{slug}: ground poured on both sides; rule check {sum(after.values())} against {sum(before.values())} errors")
            _keep(dst)
        return
    names = args or list(BOARDS)
    unknown = [n for n in names if n not in BOARDS]
    if unknown:
        raise SystemExit(f"unknown board {', '.join(unknown)}; choose from {', '.join(BOARDS)}")
    for version in sorted({router_for(slug) for slug in names}):
        why = router_missing(version)
        if why:
            raise SystemExit(why)
    minutes = _env_num("ROUTE_MINUTES", 20, int, 1, 720)
    path = os.path.join(ROOT, "routed", "status.csv")
    before = {r["board"]: r for r in _status_rows(path)}
    failed = []
    for slug in names:
        save([dict(board=slug, routed="running", unrouted="", tracks=0, vias=0, violations="",
                   router=router_for(slug))])
        try:
            row = route(slug, minutes)
        except BaseException:
            save([before[slug]] if slug in before else [])
            raise
        if row["routed"] in ("no session written", "session import failed"):
            failed.append(f"{slug} ({row['routed']})")
            if slug in before:                       # the files were put back; so is their row
                row = before[slug]
        save([row])
        _keep(os.path.join(ROOT, "routed", slug + ".kicad_pcb"))
        print(f"{slug}: {row['routed']}, {row['unrouted']} connections left, {row['tracks']} track segments, "
              f"{row['vias']} vias, rule check: {row['violations']}")
    if failed:
        raise SystemExit("router failed on " + ", ".join(failed))


if __name__ == "__main__":
    main()
