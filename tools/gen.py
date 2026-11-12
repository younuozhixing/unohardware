#!/usr/bin/env python3
"""Regenerate every design output from the board descriptions in this folder.

Run with KiCad's Python (it provides pcbnew):

  /Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3 tools/gen.py

Outputs, per board: kicad/<name>.kicad_pcb and .kicad_pro, two renders, <name>_bom.csv,
<name>_nets.csv and <name>_pos.csv (pick and place).
Outputs, for the whole design: capture-board/fpga_pins.csv and connectors.csv, status.csv,
open_pins.csv, bom_analysis.md, vendors.csv, case/uno_case.scad and viewer/index.html.

It exits non-zero if any design check or KiCad's own rule check fails.
"""
import csv
import json
import os
import sys

import adapters
import bom
import capture
import case
import compute
import kicad
from model import BW, CATALOG, EDGE_KEEP, PCB, ROOT, SUPPLY, err, errors, rail_volts

KIND = {"C": "passive", "R": "passive", "FB": "passive", "LED": "passive",
        "BUCK": "pwr", "L470n": "pwr", "LDO12": "pwr", "SW5V": "pwr", "POC_SW": "pwr", "L_POC": "pwr",
        "DF40_J4": "conn", "DF40_J3": "conn", "DF40_P": "conn", "FFC60": "conn", "HDMI_D": "conn",
        "TP": "conn", "PAD2": "conn"}
OVERHANG = ("HDMI_D",)                  # connectors that reach past the board edge


def table(path, header, rows):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def check_placement(b):
    boxes = [p for p in b.parts if p.box]
    for p in boxes:
        x, y, w, h = p.box
        if p.key not in OVERHANG and (x < -0.01 or y < -0.01 or x + w > b.w + 0.01 or y + h > b.h + 0.01):
            err(f"{b.slug}: {p.ref} reaches outside the board outline")
        for side, y0, y1 in b.keep:          # strips of the short edges that the case grips
            if side in (None, p.side) and y < y1 and y + h > y0 and \
                    (x < EDGE_KEEP - 0.01 or x + w > b.w - EDGE_KEEP + 0.01):
                err(f"{b.slug}: {p.ref} is inside the {EDGE_KEEP} mm strip the case grips")
    for i, a in enumerate(boxes):
        for c in boxes[i + 1:]:
            if a.side != c.side:
                continue
            (ax, ay, aw, ah), (cx, cy, cw, ch) = a.box, c.box
            if ax < cx + cw - 0.01 and cx < ax + aw - 0.01 and ay < cy + ch - 0.01 and cy < ay + ah - 0.01:
                err(f"{b.slug}: {a.ref} overlaps {c.ref}")


def check_nets(b):
    """Every net needs at least two pins. Nets that only reach a mating connector are the
    other board's signals that this board does not use."""
    mates = {p.ref for p in b.parts if getattr(p, "mate", None)}
    for net, pins in b.nets().items():
        if len(pins) < 2 and pins[0][0] not in mates:
            err(f"{b.slug}: net {net} has only one pin ({pins[0][0]}.{pins[0][1]})")


def check_supplies(b):
    """Every IC supply pin must sit on a rail inside the range its data sheet allows."""
    for p in b.parts:
        for pin, (low, high) in SUPPLY.get(p.key, {}).items():
            net = p.pins.get(str(pin), "")
            volts = rail_volts(net, b.vcam)
            if volts is None:
                err(f"{b.slug} {p.ref}: supply pin {pin} is on '{net}', which is not a supply rail")
            elif not low <= volts <= high:
                err(f"{b.slug} {p.ref}: supply pin {pin} is on {net} ({volts} V), allowed {low} to {high} V")


def check_pairs(b, pads):
    """On the mezzanine connectors both halves of a differential pair must be neighbours in one row."""
    for p in b.parts:
        if not p.key.startswith("DF40"):
            continue
        at = {pad.GetNetname(): (x, y) for _, pad, x, y in pads[p.ref]}
        for net, (x, y) in at.items():
            if net.endswith("_P") and net[:-2] + "_N" in at:
                nx, ny = at[net[:-2] + "_N"]
                if abs(x - nx) + abs(y - ny) > 0.45:
                    err(f"{b.slug} {p.ref}: {net[:-2]} is not on neighbouring pins of one row")


def natural(ref):
    """Sort key that puts C2 before C10."""
    prefix = ref.rstrip("0123456789")
    return prefix, int(ref[len(prefix):] or 0)


def write_bom(b):
    groups = {}
    for p in b.parts:
        if p.key != "FID":
            groups.setdefault((p.value, p.fp, p.dnp), []).append(p)
    rows = []
    for (value, fp, dnp), parts in groups.items():
        _, function, _, source = CATALOG.get(parts[0].key, ("", {"C": "Capacitor", "R": "Resistor",
                                                                 "FB": "Ferrite bead"}.get(parts[0].key), "", ""))
        refs = sorted((p.ref for p in parts), key=natural)
        rows.append([" ".join(refs), len(parts), value, function, fp.split(":")[1],
                     "not fitted by default" if dnp else "", source])
    rows.sort(key=lambda r: (natural(r[0].split()[0])[0], -r[1]))
    table(os.path.join(ROOT, b.folder, b.slug + "_bom.csv"),
          ["refs", "qty", "part", "function", "footprint", "fit", "source"], rows)


def write_nets(b):
    rows = [[net, len(pins), " ".join(f"{r}.{p}" for r, p in pins)] for net, pins in sorted(b.nets().items())]
    table(os.path.join(ROOT, b.folder, b.slug + "_nets.csv"), ["net", "pins", "connections"], rows)


def viewer_board(b):
    parts = []
    for p in b.parts:
        x, y, w, h = p.box
        parts.append(dict(ref=p.ref, side=p.side, x=round(x, 2), y=round(y, 2), w=round(w, 2), h=round(h, 2),
                          label=p.ref, what=p.value, kind=KIND.get(p.key, "ic")))
    for x, y, w, h, text in b.drawings:
        side = "bottom" if text.startswith("bottom") else "top"
        parts.append(dict(ref=text, side=side, x=x, y=y, w=w, h=h, label=text.split(": ")[-1], what=text, kind="zone"))
    return dict(name=b.name, w=b.w, h=b.h, slug=b.slug, folder=b.folder, parts=parts)


def viewer_balls():
    balls = []
    for function, ball in capture.BALLS:
        net = capture.ball_net(function)
        d = dict(ball=ball, pad=function, net=net or "NC", bank="", volt="", std="", note="", group="NC")
        if function in capture.PADS and capture.PADS[function]["bank"] in capture.BANK_V and function[:2] in ("PT", "PR", "PL", "PB"):
            bank = capture.PADS[function]["bank"]
            _, std, note = capture.ALLOC.get(function, ("", "", "configuration / JTAG" if function in capture.RESERVED else "unused"))
            d.update(bank=bank, volt=capture.BANK_V[bank], std=std, note=note, group=bank)
        elif net == "GND":
            d["group"] = "GND"
        elif net.startswith("+"):
            d["group"] = "PWR"
        elif function.startswith("SD"):
            d.update(group="SERDES", note="PCIe hard IP, quad 0" if function in capture.SERDES else "SerDes support pin")
        balls.append(d)
    return balls


def stack_rows(z, size):
    """Side elevation for the viewer, in mm above the outside of the case floor."""
    cap_top, cmp_top = z["cap"] + PCB["uno_capture"], z["cmp"] + PCB["uno_compute"]
    sink_top = z["top"] + case.LID + case.FIN
    rows = (
        ("Fan 30 x 30 x 7 mm, flush in the fins", "Fan", 5.0, 30.0, sink_top - case.FAN_T, sink_top, "#8a9099"),
        ("Heat-sink lid: 2.5 mm base, 10 mm fins", "Heat sink", -3.25, size["length"], z["top"],
         sink_top - case.FAN_T, "#b7bec6"),
        ("Qualcomm module (2.8 mm) under a 0.5 mm thermal pad", "QCS8550 module", 0.5, 39.0, cmp_top,
         z["top"] - case.PAD, "#d9ead3"),
        ("Compute board PCB (1.2 mm)", "Compute board", 0.0, BW, z["cmp"], cmp_top, "#6fae63"),
        ("Mezzanine J1 / P1 (4.0 mm)", "J1", 1.3, 15.6, cap_top, z["cmp"], "#f7d9b0"),
        ("Capture board PCB (1.0 mm)", "Capture board", 0.0, BW, z["cap"], cap_top, "#6fae63"),
        ("Mezzanine J2 / P1 (3.0 mm)", "J2", 33.9, 4.8, z["adp"] + 1.0, z["cap"], "#f7d9b0"),
        ("Camera adapter PCB (1.0 mm)", "Camera adapter", 0.0, BW, z["adp"], z["adp"] + 1.0, "#6fae63"),
        ("Micro-HDMI sockets (3.2 mm, estimate)", "HDMI", 0.0, 8.7, z["adp"] - 3.2, z["adp"], "#f7d9b0"),
        ("Micro-HDMI sockets, other end", "HDMI", BW - 8.7, 8.7, z["adp"] - 3.2, z["adp"], "#f7d9b0"),
        ("Case floor (1.6 mm)", "Floor", -3.25, size["length"], 0.0, case.FLOOR, "#d9d4c7"))
    return [dict(name=n, short=sh, x=x, w=w, z0=round(z0, 2), z1=round(z1, 2), color=c)
            for n, sh, x, w, z0, z1, c in rows]


def main():
    boards = [capture.build(), adapters.hdmi(), adapters.gmsl(), compute.build()]
    kicad.write_library()
    placed, status, open_pins = {}, [], []
    for b in boards:
        path = kicad.write(b, placed)
        check_placement(b)
        check_nets(b)
        check_supplies(b)
        check_pairs(b, placed[b.slug])
        open_pins += [[b.slug, p.ref, p.value, pin, why] for p in b.parts for pin, why in sorted(p.nc.items())]
        write_bom(b)
        write_nets(b)
        kinds, unrouted = kicad.check(path), b.unrouted
        for kind, n in kinds.items():
            err(f"{b.slug}: KiCad rule check reports {n} x {kind}")
        kicad.render(path)
        kicad.positions(path)
        fitted = [p for p in b.parts if p.key != "FID"]
        status.append([b.slug, f"{b.w:g} x {b.h:g}", b.layers, len(fitted), sum(len(p.pins) for p in fitted),
                       len(b.nets()), unrouted, sum(kinds.values()),
                       "; ".join(f"{k} {n}" for k, n in sorted(kinds.items()))])
        print(f"{b.slug}: {len(fitted)} parts, {len(b.nets())} nets, {unrouted} unrouted connections, "
              f"KiCad rule violations: {kinds or 'none'}")
    bom.write(boards)
    table(os.path.join(ROOT, "open_pins.csv"), ["board", "ref", "part", "pin", "why_it_is_open"], open_pins)
    case.check_heights(boards[0], boards[1:3], boards[3])
    size = case.write(boards[0], boards[1], boards[3])
    table(os.path.join(ROOT, "status.csv"), ["board", "size_mm", "layers", "parts", "pads_with_net", "nets",
                                             "unrouted_connections", "kicad_rule_violations", "violation_types"], status)
    table(os.path.join(ROOT, "capture-board", "fpga_pins.csv"),
          ["ball", "pad", "bank", "bank_voltage", "net", "io_standard", "note"], capture.fpga_rows())
    table(os.path.join(ROOT, "capture-board", "connectors.csv"), ["connector", "pin", "signal"],
          [[ref, i, s] for ref, (_, pins) in capture.CONNECTORS.items() for i, s in enumerate(pins, 1)])

    data = dict(boards={k: viewer_board(b) for k, b in zip(("capture", "adp_h", "adp_g", "base"), boards)},
                balls=viewer_balls(),
                stack=stack_rows(size["board_z"], size), case=size,
                connectors={k: dict(desc=d, pins=p) for k, (d, p) in capture.CONNECTORS.items()},
                status={row[0]: dict(parts=row[3], nets=row[5], unrouted=row[6], violations=row[7]) for row in status})
    template = open(os.path.join(ROOT, "tools", "viewer_template.html"), encoding="utf-8").read()
    os.makedirs(os.path.join(ROOT, "viewer"), exist_ok=True)
    with open(os.path.join(ROOT, "viewer", "index.html"), "w", encoding="utf-8") as f:
        f.write(template.replace("/*DATA*/", json.dumps(data)))

    if errors:
        print("\nFAILED:")
        for e in errors:
            print("  -", e)
        sys.exit(1)
    print("all design checks passed")


if __name__ == "__main__":
    main()
