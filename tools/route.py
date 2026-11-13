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
import json
import os
import subprocess
import sys

import pcbnew

import kicad
from model import ROOT

JAR = os.environ.get("FREEROUTING_JAR", os.path.expanduser("~/.cache/uno/freerouting-1.9.0.jar"))
IMAGE = "uno-route"
# board -> (folder, planes as {inner layer: net}, autorouter passes)
BOARDS = {
    # two ground planes on the 4-layer cards: where a track cuts one, the other still joins the islands
    "uno_adp_gmsl": ("camera-adapters", {"In1.Cu": "GND", "In2.Cu": "GND"}, 40),
    "uno_adp_hdmi": ("camera-adapters", {"In1.Cu": "GND", "In2.Cu": "GND"}, 30),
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
    e = pcbnew.FromMM(0.35)                          # the router does not keep vias off the board edge
    for x0, y0, x1, y1 in ((box.GetLeft(), box.GetTop(), box.GetRight(), box.GetTop() + e),
                           (box.GetLeft(), box.GetBottom() - e, box.GetRight(), box.GetBottom()),
                           (box.GetLeft(), box.GetTop(), box.GetLeft() + e, box.GetBottom()),
                           (box.GetRight() - e, box.GetTop(), box.GetRight(), box.GetBottom())):
        strip = pcbnew.ZONE(board)
        strip.SetIsRuleArea(True)
        strip.SetDoNotAllowVias(True)
        strip.SetDoNotAllowTracks(False)
        strip.SetDoNotAllowZoneFills(False)
        strip.SetDoNotAllowPads(False)
        strip.SetDoNotAllowFootprints(False)
        strip.SetLayerSet(pcbnew.LSET.AllCuMask())
        o = strip.Outline()
        o.NewOutline()
        for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
            o.Append(x, y)
        board.Add(strip)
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


def route(slug, minutes):
    folder, planes, passes = BOARDS[slug]
    src = os.path.join(ROOT, folder, "kicad", slug + ".kicad_pcb")
    out_dir = os.path.join(ROOT, "routed")
    os.makedirs(out_dir, exist_ok=True)
    dst = os.path.join(out_dir, slug + ".kicad_pcb")
    dsn, ses = dst[:-10] + ".dsn", dst[:-10] + ".ses"
    board = pcbnew.LoadBoard(src)
    add_planes(board, planes)
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    pcbnew.SaveBoard(dst, board)
    for ext in (".kicad_pro",):                      # design rules and net classes travel with the project
        with open(src[:-10] + ext) as f, open(dst[:-10] + ext, "w") as g:
            g.write(f.read())
    with open(os.path.join(out_dir, "fp-lib-table"), "w") as f:
        f.write(kicad.LIB_TABLE.replace("${KIPRJMOD}/../../lib", "${KIPRJMOD}/../lib"))
    board = pcbnew.LoadBoard(dst)
    if not pcbnew.ExportSpecctraDSN(board, dsn):
        raise SystemExit(f"{slug}: Specctra export failed")
    if os.path.exists(ses):
        os.remove(ses)
    cmd = ["docker", "run", "--rm", "-v", f"{out_dir}:/work", "-v", f"{os.path.dirname(JAR)}:/jar:ro", IMAGE,
           "timeout", str(minutes * 60), "xvfb-run", "-a", "java", "-jar", "/jar/" + os.path.basename(JAR),
           "-de", f"/work/{slug}.dsn", "-do", f"/work/{slug}.ses", "-mp", os.environ.get("ROUTE_PASSES", str(passes)),
           "-mt", "0"]          # no optimisation pass: it gained 0.1% and sometimes never finished
    log = subprocess.run(cmd, capture_output=True, text=True)
    with open(dst[:-10] + ".route.log", "w") as f:
        f.write(log.stdout[-20000:] + log.stderr[-20000:])
    if not os.path.exists(ses):
        return dict(board=slug, routed="no session written", unrouted="", tracks=0, vias=0, violations="")
    if not pcbnew.ImportSpecctraSES(board, ses):
        return dict(board=slug, routed="session import failed", unrouted="", tracks=0, vias=0, violations="")
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    board.BuildConnectivity()
    pcbnew.SaveBoard(dst, board)
    kicad.render(dst)                               # routed/<board>_top.png and _bottom.png for the viewer
    left = board.GetConnectivity().GetUnconnectedCount(False)
    tracks = [t for t in board.GetTracks()]
    vias = sum(1 for t in tracks if t.Type() == pcbnew.PCB_VIA_T)
    report = dst[:-10] + ".drc.json"
    subprocess.run([kicad.CLI, "pcb", "drc", "--format", "json", "--severity-error", "-o", report, dst],
                   capture_output=True)
    kinds = {}
    for v in json.load(open(report)).get("violations", []):
        kinds[v["type"]] = kinds.get(v["type"], 0) + 1
    return dict(board=slug, routed="yes" if left == 0 else "partly", unrouted=left, tracks=len(tracks) - vias, vias=vias,
                violations="; ".join(f"{k} {n}" for k, n in sorted(kinds.items())) or "none")


def save(rows):
    """Merge rows into routed/status.csv, which the viewer reads live."""
    path = os.path.join(ROOT, "routed", "status.csv")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    old = {r["board"]: r for r in csv.DictReader(open(path))} if os.path.exists(path) else {}
    old.update({r["board"]: r for r in rows})
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["board", "routed", "unrouted", "tracks", "vias", "violations"])
        w.writeheader()
        w.writerows(old[k] for k in BOARDS if k in old)


def main():
    names = sys.argv[1:] or list(BOARDS)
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
