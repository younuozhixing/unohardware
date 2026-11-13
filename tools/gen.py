#!/usr/bin/env python3
"""Regenerate every design output from the board descriptions in this folder.

Run with KiCad's Python (it provides pcbnew):

  /Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3 tools/gen.py

Outputs, per board: kicad/<name>.kicad_pcb and .kicad_pro, two renders, <name>_bom.csv,
<name>_nets.csv and <name>_pos.csv (pick and place).
Outputs, for the whole design: capture-board/fpga_pins.csv, connectors.csv and uno_capture.pdc, status.csv, sim/ and sim_report.md,
open_pins.csv, bom_analysis.md, vendors.csv, case/uno_case.scad and viewer/index.html.

It exits non-zero if any design check or KiCad's own rule check fails.
"""
import csv
import json
import math
import os
import re
import sim
import sys

import adapters
import bom
import capture
import case
import compute
import kicad
from model import BW, CATALOG, EDGE_KEEP, PCB, ROOT, SUPPLY, err, errors, height, rail_volts

KIND = {"C": "passive", "R": "passive", "FB": "passive", "LED": "passive",
        "BUCK": "pwr", "L470n": "pwr", "LDO12": "pwr", "SW5V": "pwr", "POC_SW": "pwr", "POC_SWB": "pwr", "L_POC": "pwr", "L_POC1": "pwr",
        "DF40_J4": "conn", "DF40_J3": "conn", "DF40_P": "conn", "FFC60": "conn", "HDMI_D": "conn",
        "TP": "conn", "PAD2": "conn", "UFL": "conn"}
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


def check_adapter(b):
    """An adapter card may not draw more from J2 than its pins carry (0.3 A each, 25% margin, as on J1),
    and the I2C devices it puts on camera bus 0 need distinct addresses that match the Linux driver."""
    j2 = capture.CONNECTORS["J2"][1]
    own = [p for p in b.parts if not getattr(p, "mate", None)]
    for rail in sorted({n for p in own for n in p.pins.values() if n in ("+5V", "+3V3", "+1V8")}):
        if rail not in b.j2_load:
            err(f"{b.slug}: no current budget for {rail}, which it takes from J2")
        elif j2.count(rail) * 0.3 < b.j2_load[rail] * 1.25:
            err(f"{b.slug}: {b.j2_load[rail]} A on {rail} is too much for {j2.count(rail)} pins of J2")
    source = open(os.path.join(ROOT, "src", "kernel", "uno_capture.c")).read()
    driver = {k: int(v, 16) for k, v in re.findall(r"#define\s+(UNO_ADDR_\w+)\s+(0x[0-9a-fA-F]+)", source)}
    on_bus = {ref for ref, _ in b.nets().get("CAM_I2C0_SDA", [])} - {p.ref for p in b.parts if getattr(p, "mate", None)}
    for ref in sorted(on_bus ^ set(b.i2c)):
        err(f"{b.slug}: {ref} is on camera I2C bus 0 or in the address table, but not both")
    seen = {}
    for ref, (addr, define) in b.i2c.items():
        if addr in seen:
            err(f"{b.slug}: {ref} and {seen[addr]} share I2C address 0x{addr:02x}")
        seen[addr] = ref
        if define and driver.get(define) != addr:
            err(f"{b.slug}: {ref} is at 0x{addr:02x} but the driver's {define} says otherwise")


def check_driver(b):
    """The counts in the driver's register header must match the capture board's nets."""
    text = open(os.path.join(ROOT, "src", "include", "uno_capture.h")).read()
    num = {k: int(v) for k, v in re.findall(r"#define\s+(UNO_NUM_\w+)\s+(\d+)", text)}
    most = max(c.cameras for c in (adapters.hdmi(), adapters.gmsl(), adapters.gmsl12()))
    if num.get("UNO_NUM_CAMERAS") != most:
        err(f"driver: UNO_NUM_CAMERAS is {num.get('UNO_NUM_CAMERAS')} but the largest adapter card has {most} cameras")
    for define, pattern in (("UNO_NUM_GPIO", r"GPIO\d+$"), ("UNO_NUM_I2C", r"CAM_I2C\d+_SCL$")):
        have = sum(1 for n in b.nets() if re.match(pattern, n))
        if num.get(define) != have:
            err(f"driver: {define} is {num.get(define)} but the capture board has {have}")


def write_rtl_header():
    """rtl/uno_regs.vh: the constants of the driver's header as Verilog parameters, so the FPGA logic
    and the Linux driver cannot disagree about the register map."""
    text = open(os.path.join(ROOT, "src", "include", "uno_capture.h")).read()
    out = ["// Generated by tools/gen.py from src/include/uno_capture.h. Do not edit."]
    for name, value in re.findall(r"#define\s+UNO_(\w+)\s+(0x[0-9a-fA-F]+|\d+)\b", text):
        out.append(f"localparam [31:0] {name} = 32'h{int(value, 0):08x};")
    base = re.search(r"#define\s+UNO_REG_I2C\(n\)\s+\((0x[0-9a-fA-F]+)", text)
    out.append(f"localparam [31:0] REG_I2C0 = 32'h{int(base.group(1), 16):08x};")
    os.makedirs(os.path.join(ROOT, "rtl"), exist_ok=True)
    with open(os.path.join(ROOT, "rtl", "uno_regs.vh"), "w") as f:
        f.write("\n".join(out) + "\n")


def write_pdc():
    """Lattice Radiant pin constraints from the FPGA pin plan. Differential inputs are placed by
    their positive pin; configuration, JTAG and SerDes pins are dedicated and need no constraint."""
    out = ["# Generated by tools/gen.py from tools/capture.py. Not yet run through Lattice Radiant.",
           "# Port names are the board net names in lower case; differential ports drop _p."]
    for ball, _, bank, _, net, std, note in capture.fpga_rows():
        pair = std.startswith(("MIPI", "SLVS"))
        if not std or bank == "SERDES" or note == "configuration / JTAG" or (pair and net.endswith("_N")):
            continue
        port = (net[:-2] if pair else net).lower()
        out.append(f"ldc_set_location -site {{{ball}}} [get_ports {{{port}}}]")
        if "/" in std:
            out.append(f"# {port}: {std}, choose the I/O type when the spare pair is given a use")
        else:
            out.append(f"ldc_set_port -iobuf {{IO_TYPE={std}}} [get_ports {{{port}}}]")
    with open(os.path.join(ROOT, "capture-board", "uno_capture.pdc"), "w") as f:
        f.write("\n".join(out) + "\n")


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


def view_height(p):
    """Height to draw a part at, and a note where it is not a body height from the table.
    The mezzanine connectors have none there: they fill the gap between two boards."""
    if height(p) or not p.key.startswith("DF40"):
        return height(p), ""
    stack = re.search(r"\((\d\.\d)\)", p.value)
    if stack:
        return float(stack.group(1)), "drawn at its mated stack height"
    return 1.0, "drawn at a nominal 1 mm: it nests inside the receptacle"


def viewer_board(b):
    parts = []
    for p in b.parts:
        x, y, w, h = p.box
        z, note = view_height(p)
        parts.append(dict(ref=p.ref, side=p.side, x=round(x, 2), y=round(y, 2), w=round(w, 2), h=round(h, 2),
                          label=p.ref, what=p.value, kind=KIND.get(p.key, "ic"), z=z, zn=note))
    for x, y, w, h, text in b.drawings:
        side = "bottom" if text.startswith("bottom") else "top"
        parts.append(dict(ref=text, side=side, x=x, y=y, w=w, h=h, label=text.split(": ")[-1], what=text, kind="zone",
                          z=case.MODULE_H if " module, " in text and side == "top" else 0))
    return dict(name=b.name, w=b.w, h=b.h, slug=b.slug, folder=b.folder, parts=parts, ports=viewer_ports(b),
                thickness=PCB[b.slug], flipped=b.flipped)


PORT_NAMES = {
    "UFL": "GMSL2 camera {n}: one coax carries video, control and camera power",
    "HDMI_D": "Camera {n}: MIPI CSI-2 lanes, I2C and power on a micro-HDMI cable",
    "DF40_P": "Mezzanine plug: mates with the board above it in the stack",
}


def signal_groups(nets):
    """Net names folded into groups, as [name, count]: CAN0_H ... CAN9_H becomes ['CAN0-9_H', 10], and
    CSI0_D0 ... CSI3_D1 becomes ['CSI0-3_D0-1', 8]. Numbers that are part of a name, as in RS232, stay."""
    groups = {}
    for n in sorted(set(nets)):
        stem = re.sub(r"_[PN]$", "", n)
        if stem.startswith("+"):
            groups.setdefault(stem, set()).add(())
            continue
        stem = re.sub(r"(?<![A-Za-z])(RS|I)(\d+)", lambda m: m.group(1) + "".join(chr(0x2080 + int(c)) for c in m.group(2)), stem)
        groups.setdefault(re.sub(r"\d+", "#", stem), set()).add(tuple(int(v) for v in re.findall(r"\d+", stem)))
    out = []
    for pattern, found in groups.items():
        cols = [sorted({f[i] for f in found}) for i in range(pattern.count("#"))]
        full = len(found) == math.prod(len(c) for c in cols)
        for combo in ([None] if full else sorted(found)):
            text = pattern
            for i, c in enumerate(cols):
                span = str(combo[i]) if combo else str(c[0]) if len(c) == 1 else f"{c[0]}-{c[-1]}" \
                    if c[-1] - c[0] == len(c) - 1 else ",".join(map(str, c))
                text = text.replace("#", span, 1)
            text = "".join(chr(ord(ch) - 0x2080 + 48) if 0x2080 <= ord(ch) <= 0x2089 else ch for ch in text)
            out.append([text, len(found) if full else 1])
    return out


def viewer_ports(b):
    """The connectors of a board, for the 3D view: what each one is and what it carries."""
    ports = []
    for p in b.parts:
        if KIND.get(p.key) != "conn" or p.ref.startswith(("TP", "FID")):
            continue
        nets = [str(n) for n in p.pins.values()]
        signals = [n for n in nets if n != "GND" and not n.startswith("+")]
        num = next((re.search(r"\d+", n).group() for n in signals if re.search(r"\d+", n)), "")
        named = capture.CONNECTORS.get(p.ref) if b.slug == "uno_capture" else None
        what = named[0] if named else PORT_NAMES.get(p.key, CATALOG[p.key][1]).format(n=num)
        x, y, w, h = p.box
        ports.append(dict(ref=p.ref, what=what, part=p.value, side=p.side, pins=len(p.pins),
                          box=[round(x, 2), round(y, 2), round(w, 2), round(h, 2)],
                          power=sorted({n for n in nets if n.startswith("+")}),
                          signals=signal_groups(signals), pinout=bool(named)))
    for x, y, w, h, text in b.drawings:                 # planned, not yet a placed part
        side, _, label = text.partition(": ")
        if side in ("top", "bottom") and any(k in label for k in ("USB", "24 V in", "u.FL", "fan header", "M.2", "flex")):
            ports.append(dict(ref=label, what=label + " (planned: a reserved area, no footprint yet)", part="", side=side,
                              pins=0, box=[x, y, w, h], power=[], signals=[], pinout=False, planned=True))
    return ports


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
        (f"Fan 30 x 30 x {case.FAN_T:g} mm, flush in the fins", "Fan", 5.0, 30.0, sink_top - case.FAN_T, sink_top, "#8a9099"),
        (f"Heat-sink lid: {case.LID:g} mm base, {case.FIN_N} fins of {case.FIN:g} mm", "Heat sink",
         -case.C - case.WALL_END, size["length"], z["top"],
         sink_top - case.FAN_T, "#b7bec6"),
        ("Qualcomm module (2.8 mm) under a 0.75 mm thermal pad pressed to 0.5 mm", "Q-8750 module", 0.5, 39.0, cmp_top,
         z["top"] - case.PAD, "#d9ead3"),
        ("Compute board PCB (1.2 mm)", "Compute board", 0.0, BW, z["cmp"], cmp_top, "#6fae63"),
        ("Mezzanine J1 / P1 (4.0 mm)", "J1", 1.3, 15.6, cap_top, z["cmp"], "#f7d9b0"),
        ("Capture board PCB (1.0 mm)", "Capture board", 0.0, BW, z["cap"], cap_top, "#6fae63"),
        ("Mezzanine J2 / P1 (3.0 mm)", "J2", 33.9, 4.8, z["adp"] + 1.0, z["cap"], "#f7d9b0"),
        ("Camera adapter PCB (1.0 mm)", "Camera adapter", 0.0, BW, z["adp"], z["adp"] + 1.0, "#6fae63"),
        ("Micro-HDMI sockets (3.2 mm, estimate)", "HDMI", 0.0, 8.7, z["adp"] - 3.2, z["adp"], "#f7d9b0"),
        ("Micro-HDMI sockets, other end", "HDMI", BW - 8.7, 8.7, z["adp"] - 3.2, z["adp"], "#f7d9b0"),
        ("Case floor (1.6 mm)", "Floor", -case.C - case.WALL_END, size["length"], 0.0, case.FLOOR, "#d9d4c7"))
    return [dict(name=n, short=sh, x=x, w=w, z0=round(z0, 2), z1=round(z1, 2), color=c)
            for n, sh, x, w, z0, z1, c in rows]


def main():
    boards = [capture.build(), adapters.hdmi(), adapters.gmsl(), compute.build(), adapters.gmsl12()]
    kicad.write_library()
    placed, status, open_pins = {}, [], []
    for b in boards:
        path = kicad.write(b, placed)
        check_placement(b)
        check_nets(b)
        check_supplies(b)
        check_pairs(b, placed[b.slug])
        if b.folder == "camera-adapters":
            check_adapter(b)
        open_pins += [[b.slug, p.ref, p.value, pin, why] for p in b.parts for pin, why in sorted(p.nc.items())]
        write_bom(b)
        write_nets(b)
        kinds, unrouted = kicad.check(path), b.unrouted
        for kind, n in kinds.items():
            err(f"{b.slug}: KiCad rule check reports {n} x {kind}")
        kicad.render(path)
        kicad.positions(path)
        fab_out = kicad.fab(path, b.layers)
        print(f"  fabrication files: {os.path.relpath(fab_out, ROOT)}/")
        fitted = [p for p in b.parts if p.key != "FID"]
        status.append([b.slug, f"{b.w:g} x {b.h:g}", b.layers, len(fitted), sum(len(p.pins) for p in fitted),
                       len(b.nets()), unrouted, sum(kinds.values()),
                       "; ".join(f"{k} {n}" for k, n in sorted(kinds.items()))])
        print(f"{b.slug}: {len(fitted)} parts, {len(b.nets())} nets, {unrouted} unrouted connections, "
              f"KiCad rule violations: {kinds or 'none'}")
    bom.write(boards)
    sim_rows = sim.run(placed)
    check_driver(boards[0])
    write_pdc()
    write_rtl_header()
    table(os.path.join(ROOT, "open_pins.csv"), ["board", "ref", "part", "pin", "why_it_is_open"], open_pins)
    case.check_heights(boards[0], [boards[1], boards[2], boards[4]], boards[3])
    case.check_plan(boards[3])
    size = case.write(boards[0], boards[1], boards[3], others=[boards[2], boards[4]])
    ai = case.write(boards[0], boards[1], boards[3], others=[boards[2], boards[4]], accel=True, name="uno_case_ai")
    print(f"case with the AI accelerator card: {ai['length']:g} x {ai['width']:g} x {ai['height']:g} mm, {ai['volume']} cm3")
    cool = size["cooling"]
    print(f"case: {size['length']:g} x {size['width']:g} x {size['height']:g} mm, {size['volume']} cm3, for either adapter card; "
          f"fan at {cool['flow_cfm']} CFM and {cool['pressure_pa']} Pa, heat sink {cool['r_sink']} K/W")
    table(os.path.join(ROOT, "status.csv"), ["board", "size_mm", "layers", "parts", "pads_with_net", "nets",
                                             "unrouted_connections", "kicad_rule_violations", "violation_types"], status)
    table(os.path.join(ROOT, "capture-board", "fpga_pins.csv"),
          ["ball", "pad", "bank", "bank_voltage", "net", "io_standard", "note"], capture.fpga_rows())
    table(os.path.join(ROOT, "capture-board", "connectors.csv"), ["connector", "pin", "signal"],
          [[ref, i, s] for ref, (_, pins) in capture.CONNECTORS.items() for i, s in enumerate(pins, 1)])

    data = dict(boards={k: viewer_board(b) for k, b in zip(("capture", "adp_h", "adp_g", "base", "adp_g12"), boards)},
                balls=viewer_balls(),
                stack=stack_rows(size["board_z"], size), case=size,
                connectors={k: dict(desc=d, pins=p) for k, (d, p) in capture.CONNECTORS.items()},
                status={row[0]: dict(parts=row[3], nets=row[5], unrouted=row[6], violations=row[7]) for row in status})
    routed = os.path.join(ROOT, "routed", "status.csv")            # written by tools/route.py, if it has run
    data["routed"] = {r["board"]: r for r in csv.DictReader(open(routed))} if os.path.exists(routed) else {}
    pairs = os.path.join(ROOT, "routed", "pairs.csv")              # written by tools/tune_pairs.py, if it has run
    data["pairs"] = list(csv.DictReader(open(pairs))) if os.path.exists(pairs) else []
    data["sim"] = [dict(zip(("check", "geometry", "result", "limit", "margin", "verdict"), r)) for r in sim_rows]
    data["adp_y0"] = boards[1].y0
    data["system"] = compute.SYSTEM
    data["case_ai"] = ai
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
