#!/usr/bin/env python3
"""Regenerate every design output from the board descriptions in this folder.

Run with KiCad's Python (it provides pcbnew):

  /Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3 tools/gen.py

Per board it writes kicad/<name>.kicad_pcb + .kicad_pro, two renders, <name>_bom.csv and
<name>_nets.csv. It also writes capture-board/fpga_pins.csv and connectors.csv, status.csv,
open_pins.csv, bom_analysis.md, vendors.csv and viewer/index.html. It exits non-zero if any design check fails.
"""
import csv
import json
import os
import sys

sys.dont_write_bytecode = True
import adapters
import bom
import capture
import compute
import kicad
from model import CATALOG, ROOT, SUPPLY, err, errors, rail_volts

KIND = {"HOLE": "hole", "C": "passive", "R": "passive", "FB": "passive", "LED": "passive",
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
        if p.key not in OVERHANG + ("HOLE",) and (x < -0.01 or y < -0.01 or x + w > b.w + 0.01 or y + h > b.h + 0.01):
            err(f"{b.slug}: {p.ref} reaches outside the board outline")
    for i, a in enumerate(boxes):
        for c in boxes[i + 1:]:
            if a.side != c.side and "HOLE" not in (a.key, c.key):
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


def write_bom(b):
    groups = {}
    for p in b.parts:
        if p.key != "HOLE":
            groups.setdefault((p.value, p.fp, p.dnp), []).append(p)
    rows = []
    for (value, fp, dnp), parts in groups.items():
        _, function, _, source = CATALOG.get(parts[0].key, ("", {"C": "Capacitor", "R": "Resistor",
                                                                 "FB": "Ferrite bead"}.get(parts[0].key), "", ""))
        refs = sorted((p.ref for p in parts), key=lambda r: (r.rstrip("0123456789"), int("0" + r.lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ"))))
        rows.append([" ".join(refs), len(parts), value, function, fp.split(":")[1],
                     "not fitted by default" if dnp else "", source])
    rows.sort(key=lambda r: (r[0].split()[0].rstrip("0123456789"), -r[1]))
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


STACK = [  # side elevation, mm from the compute board's top surface; part heights are estimates
    ("Heat spreader / enclosure lid (estimate)", "Heat spreader", 3.0, 41.5, 2.8, 6.8, "#d0d5dd"),
    ("Qualcomm module (2.75 mm)", "QCS8550 module", 4.25, 39.0, 0.0, 2.8, "#d9ead3"),
    ("Compute board PCB (1.2 mm)", "Compute board", 0.0, 47.5, -1.2, 0.0, "#6fae63"),
    ("DF40 mezzanine P1/J1 (4.0 mm stack)", "J1", 5.2, 14.6, -5.2, -1.2, "#f7d9b0"),
    ("Power, Wi-Fi, USB-C on the compute board (up to 3 mm)", "power / Wi-Fi", 21.0, 25.0, -4.2, -1.2, "#f4c7c3"),
    ("Capture board PCB (1.0 mm)", "Capture board", 0.0, 47.5, -6.2, -5.2, "#6fae63"),
    ("Flat-cable connectors J3 / J4 (about 2 mm)", "J3 / J4", 4.55, 38.4, -8.2, -6.2, "#f7d9b0"),
    ("Camera adapter PCB (1.0 mm), 3.0 mm above the capture board", "Camera adapter", 0.0, 47.5, -10.2, -9.2, "#6fae63"),
    ("Camera connectors (height estimate)", "cam", 0.0, 7.5, -13.4, -10.2, "#f7d9b0"),
    ("Camera connectors, other end", "cam", 40.0, 7.5, -13.4, -10.2, "#f7d9b0"),
]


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
        kicad.render(path)
        fitted = [p for p in b.parts if p.key != "HOLE"]
        status.append([b.slug, f"{b.w:g} x {b.h:g}", b.layers, len(fitted), sum(len(p.pins) for p in fitted),
                       len(b.nets()), unrouted, sum(kinds.values()),
                       "; ".join(f"{k} {n}" for k, n in sorted(kinds.items()))])
        print(f"{b.slug}: {len(fitted)} parts, {len(b.nets())} nets, {unrouted} unrouted connections, "
              f"KiCad rule violations: {kinds or 'none'}")
    bom.write(boards)
    table(os.path.join(ROOT, "open_pins.csv"), ["board", "ref", "part", "pin", "why_it_is_open"], open_pins)
    table(os.path.join(ROOT, "status.csv"), ["board", "size_mm", "layers", "parts", "pads_with_net", "nets",
                                             "unrouted_connections", "kicad_rule_violations", "violation_types"], status)
    table(os.path.join(ROOT, "capture-board", "fpga_pins.csv"),
          ["ball", "pad", "bank", "bank_voltage", "net", "io_standard", "note"], capture.fpga_rows())
    table(os.path.join(ROOT, "capture-board", "connectors.csv"), ["connector", "pin", "signal"],
          [[ref, i, s] for ref, (_, pins) in capture.CONNECTORS.items() for i, s in enumerate(pins, 1)])

    data = dict(boards={k: viewer_board(b) for k, b in zip(("capture", "adp_h", "adp_g", "base"), boards)},
                balls=viewer_balls(),
                stack=[dict(name=n, short=s, x=x, w=w, z0=z0, z1=z1, color=c) for n, s, x, w, z0, z1, c in STACK],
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
