#!/usr/bin/env python3
"""Regenerate every design output from the board descriptions in this folder.

Run with KiCad's Python (it provides pcbnew):

  /Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3 tools/gen.py

Outputs, per board: kicad/<name>.kicad_pcb and .kicad_pro, two renders, <name>_bom.csv,
<name>_nets.csv and <name>_pos.csv (pick and place).
Outputs, for the whole design: capture-board/fpga_pins.csv, connectors.csv and uno_capture.xdc, status.csv, sim/ and sim_report.md,
open_pins.csv, open_pin_policy.csv, bom_analysis.md, vendors.csv, case/uno_case.scad and viewer/index.html.

It exits non-zero if any design check or KiCad's own rule check fails.
"""
import base64
import csv
import datetime
import hashlib
import io
import json
import math
import os
import re
import sim
import subprocess
import sys

import adapters
import bom as bommod
import cost
import capture
import case
import compute
import som
import kicad
import lcsc as lcscmod
import route
import schematic
import viewer_zh
from model import (BW, CATALOG, EDGE_KEEP, PCB, REVISION, ROOT, SUPPLY, err, errors, height,
                   part_class, rail_volts, stackup)

# Viewer colouring: the power parts are called out, everything else follows its class (model.part_class).
POWER_KEYS = ("BUCK", "BUCK12", "LDO12", "SW5V", "POC_SW", "POC_SWB", "L470n", "L3u3", "L_POC", "L_POC1",
              "BUCK60", "L6u8", "SCH60", "FUSE7", "TVS36", "QREV", "IDEAL", "QFAN", "QLVL")
COLOR_KIND = {"capacitor": "passive", "resistor": "passive", "ferrite": "passive", "led": "passive",
              "connector": "conn", "copper": "conn"}


def kind(part):
    return "pwr" if part.key in POWER_KEYS else COLOR_KIND.get(part_class(part.key, part.fp), "ic")


OVERHANG = ("HDMI_D",)                  # connectors that reach past the board edge


def table(path, header, rows):
    """A CSV the build read back later: written whole and put in place, so a failed build leaves
    the previous table, not half of a new one."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    w.writerows(rows)
    kicad.atomic_write(path, buf.getvalue())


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


def open_pin_policy(reason):
    """Classify an intentional NC and state the safe production action.

    A pad without a net is not automatically a defect: several are true NC pads, boot straps that
    must float, unused outputs, or optional interfaces.  This table makes that distinction explicit
    and fails generation if a new open-pin reason is added without an engineering disposition.
    """
    text = reason.lower()
    if "pcie wake not connected" in text:
        return "optional_link", "Leave open in this architecture; only connect after a routed, DRC-clean wake redesign"
    if any(s in text for s in ("must float", "boot strap", "configuration pins", "3-level strap",
                               "enable / no-connect")):
        return "required_float", "Leave open; the documented default/boot mode depends on the pad floating"
    if any(s in text for s in ("no internal connection", "n.c.", "no connection", "reserved", "must stay isolated")):
        return "datasheet_nc", "Do not connect; the data sheet requires NC, isolation, or a reserved pad"
    if any(s in text for s in ("power-good", "fault flag", "unused", "not used", "not brought out", "spare protection",
                               "antenna feed", "module regulator", "module signal", "jtag", "sbu")):
        return "unused_function", "Leave open; the function is unused and has no consumer in this revision"
    raise ValueError(f"unclassified open-pin reason: {reason}")


def check_open_pins(boards):
    """Return policy rows and reject any open pad whose reason is not classified above."""
    rows = []
    for b in boards:
        for p in b.parts:
            for pin, reason in sorted(p.nc.items()):
                try:
                    policy, action = open_pin_policy(reason)
                except ValueError as exc:
                    err(f"{b.slug} {p.ref}.{pin}: {exc}")
                    continue
                rows.append([b.slug, p.ref, p.value, pin, reason, policy, action])
    return rows


def check_supplies(b):
    """Every IC supply pin must sit on a rail inside the range its data sheet allows."""
    for p in b.parts:
        for pin, (low, high) in SUPPLY.get(p.key, {}).items():
            net = p.pins.get(str(pin), "")
            volts = rail_volts(net, b.vcam)
            if volts is None:
                err(f"{b.slug} {p.ref}: supply pin {pin} is on '{net}', which is not a supply rail")
            elif isinstance(volts, tuple) and not low <= volts[0] <= volts[1] <= high:
                err(f"{b.slug} {p.ref}: supply pin {pin} is on {net} ({volts[0]:g} to {volts[1]:g} V), "
                    f"allowed {low} to {high} V")
            elif not isinstance(volts, tuple) and not low <= volts <= high:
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
    for rail in sorted({n for p in own for n in p.pins.values() if n in ("+5V", "+3V3", "+1V8", "VCAM")}):
        if rail not in b.j2_load:
            err(f"{b.slug}: no current budget for {rail}, which it takes from J2")
        elif j2.count(rail) * 0.3 < b.j2_load[rail] * 1.25:
            err(f"{b.slug}: {b.j2_load[rail]} A on {rail} is too much for {j2.count(rail)} pins of J2")
    with open(os.path.join(ROOT, "src", "kernel", "uno_capture.c"), encoding="utf-8") as f:
        source = f.read()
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
    with open(os.path.join(ROOT, "src", "include", "uno_capture.h"), encoding="utf-8") as f:
        text = f.read()
    num = {k: int(v) for k, v in re.findall(r"#define\s+(UNO_NUM_\w+)\s+(\d+)", text)}
    most = max(c.cameras for c in (adapters.hdmi(), adapters.gmsl(), adapters.gmsl12()))
    if num.get("UNO_NUM_CAMERAS") != most:
        err(f"driver: UNO_NUM_CAMERAS is {num.get('UNO_NUM_CAMERAS')} but the largest adapter card has {most} cameras")
    for define, pattern in (("UNO_NUM_GPIO", r"GPIO\d+$"),
                            ("UNO_NUM_I2C", r"(CAM_I2C\d+|IMU0_AUX)_SCL$"),
                            ("UNO_NUM_UART", r"UART\d+_TXD$"),
                            ("UNO_NUM_CAN", r"CAN\d+_TXD$"),
                            ("UNO_NUM_US", r"US\d+_TRIG$")):
        have = sum(1 for n in b.nets() if re.match(pattern, n))
        if num.get(define) != have:
            err(f"driver: {define} is {num.get(define)} but the capture board has {have}")


def check_register_map(b):
    """The register map is a flat 12-bit space and several registers are blocks of 16 words. Two
    blocks that overlap make one of them unreadable and the other silently wrong: the IMU receive
    window at 0x0e0 once ran through 0x11c and swallowed the whole event-queue block. Every range
    the header declares must be disjoint from every other, and inside the address space."""
    with open(os.path.join(ROOT, "src", "include", "uno_capture.h"), encoding="utf-8") as f:
        text = f.read()
    regs = {m.group(1): int(m.group(2), 0) for m in
            re.finditer(r"#define\s+UNO_REG_(\w+)\s+(0x[0-9a-fA-F]+)", text)}
    regs["I2C0"] = int(re.search(r"#define\s+UNO_REG_I2C\(n\)\s+\((0x[0-9a-fA-F]+)", text).group(1), 16)
    # A word block is 16 registers of 4 bytes; an I2C bus is its own register plus the input bits
    # read from the same address; everything else is one register.
    word_blocks = {"TX_DATA", "IMU_TX", "IMU_RX"}
    span = {name: (64 if name in word_blocks else 4) for name in regs}
    taken = {}
    for name in sorted(regs, key=regs.get):
        addr = regs[name]
        if addr + span[name] > 0x1000:
            err(f"{b.slug}: driver UNO_REG_{name} at {addr:#x} runs past the 12-bit register space")
        for other, (start, end) in taken.items():
            if addr < end and start < addr + span[name]:
                err(f"{b.slug}: driver UNO_REG_{name} ({addr:#x}-{addr + span[name] - 1:#x}) "
                    f"overlaps UNO_REG_{other} ({start:#x}-{end - 1:#x})")
        taken[name] = (addr, addr + span[name])


def viewer_bom(boards):
    """Every BOM line of every board, with its price, vendor and ordering risk, plus the vendor
    roll-up. Built from the same bom_lines() the CSVs are written from, and priced by the same
    cost.price() the totals use, so the tab tracks the files rather than restating them."""
    import cost as costmod
    prices = costmod.load()
    out, vend = {}, {}
    for b in boards:
        rows = []
        for r in bom_lines(b):
            if r["cls"] == "copper":
                continue                                   # a test pad is copper, not a part
            p, typical = costmod.price(r["part"], r["cls"], prices)
            unit = p["usd"] if p else None
            rows.append(dict(refs=r["refs"], qty=r["qty"], part=r["part"], function=r["function"],
                             footprint=r["footprint"], dnp=r["dnp"], source=r["source"],
                             cls=r["cls"], vendor=bommod.vendor(r["part"]), risk=bommod.risk(r),
                             usd=None if unit is None else f"{unit:.4f}",
                             ext=None if unit is None or r["dnp"] else f"{unit * r['qty']:.2f}",
                             typical=typical, note=(p["note"] if p else ""),
                             mpn=r["mpn"], lcsc=r["lcsc"], library=r["library"], stock=r["stock"],
                             supply=r["supply"], supply_note=r.get("supply_note", "")))
            if r["dnp"] or r["cls"] in ("capacitor", "resistor", "ferrite"):
                continue
            v = vend.setdefault(bommod.vendor(r["part"]),
                                dict(vendor=bommod.vendor(r["part"]), parts=set(), qty={}))
            v["parts"].add(r["part"])
            v["qty"][b.slug] = v["qty"].get(b.slug, 0) + r["qty"]
        out[b.slug] = rows
    vendors = [dict(vendor=v["vendor"], parts=len(v["parts"]),
                    website=bommod.VENDORS.get(next(iter(v["parts"])).split()[0], ("", ""))[1],
                    qty={s: n for s, n in v["qty"].items()},
                    total=sum(n for n in v["qty"].values()),
                    names=sorted(v["parts"])) for v in vend.values()]
    vendors.sort(key=lambda v: (v["vendor"] == bommod.NONE, -v["total"]))
    jlc = lcscmod.load()
    return dict(boards=out, vendors=vendors, build=lcscmod.BUILD,
                stock_date=max((r["date"] for r in jlc.values() if r["date"]), default=""),
                planned=[dict(function=f, need=n, vendor=bommod.VENDORS.get(w, (w,))[0])
                         for f, n, w in compute.EXTERNAL])


# What stands between a board and an order, where it is a decision or a known cause and not just a count
# of open connections. Shown in the viewer's order tab beside the routing state; a board not named has none.
ORDER_NOTES = {
    "uno_som": "The module's PCIe wake pad (PCIE1_WAKE_N) is left open, by decision: the accelerator cannot wake "
               "the module over PCIe.",
}


def lceda_verdicts():
    """{board: (verdict, current)} from the EasyEDA cross-check reports (make lceda). `current` says the
    report was made from the routed board now on disk. Reports carry the board's sha256; older ones
    without it are judged by file time, with two seconds of slack because the report and the board
    are written within the same second and the order of those two writes is not fixed."""
    import hashlib
    out = {}
    for slug in ("uno_capture", "uno_adp_hdmi", "uno_adp_gmsl", "uno_compute", "uno_adp_gmsl12", "uno_som"):
        report = os.path.join(ROOT, "lceda_report", slug + ".json")
        routed = os.path.join(ROOT, "routed", slug + ".kicad_pcb")
        if not (os.path.exists(report) and os.path.exists(routed)):
            continue
        try:
            with open(report, encoding="utf-8") as f:
                rep = json.load(f)
        except (OSError, ValueError) as e:
            err(f"lceda report {slug}: {e}; the EasyEDA check is not counted")
            continue
        if not isinstance(rep, dict):
            err(f"lceda report {slug}: not a JSON object; the EasyEDA check is not counted")
            continue
        want = rep.get("source_sha256")
        if want:
            with open(routed, "rb") as f:
                current = hashlib.sha256(f.read()).hexdigest() == want
        else:
            current = os.path.getmtime(report) + 2 >= os.path.getmtime(routed)
        reasons = rep.get("reasons", [])
        out[slug] = (rep.get("verdict", ""), current, reasons if isinstance(reasons, list) else [])
    return out


def release_manifest(slug):
    """Return a release provenance record only when it still names the current routed source."""
    route = os.path.join(ROOT, "routed", slug + ".kicad_pcb")
    path = os.path.join(ROOT, "fab", "release", slug, "release_manifest.json")
    if not (os.path.exists(route) and os.path.exists(path)):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            record = json.load(f)
        with open(route, "rb") as f:
            current = hashlib.sha256(f.read()).hexdigest()
        if not isinstance(record, dict) or record.get("source_sha256") != current:
            return None
        return record
    except (OSError, ValueError, TypeError):
        return None


def current_releases(slugs):
    """The released set, excluding a packet made from an older routed board."""
    return {slug for slug in slugs if release_manifest(slug) is not None}


def source_stamp():
    """The page's "Updated" stamp: the time of the last commit that changed a source file, in UTC.
    Read from git rather than the clock, and blind to the generator's own outputs (the viewer, the
    KiCad exports, the case files), so regenerating an unchanged tree writes the same page; with no
    git history to ask (a source tarball), the clock is used."""
    try:
        done = subprocess.run(["git", "-C", ROOT, "log", "-1", "--format=%ct", "--", ".",
                               ":(exclude)viewer/*", ":(exclude)*/kicad/*",
                               ":(exclude)case/*", ":(exclude)mechanical/*"],
                              capture_output=True, text=True, timeout=30)
        if done.returncode == 0 and done.stdout.strip():
            return datetime.datetime.fromtimestamp(int(done.stdout.strip()),
                                                   datetime.timezone.utc).isoformat()
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def viewer_manufacturing(data):
    """Aggregate machine evidence into a conservative manufacturing state for the viewer."""
    jlc = data["jlc"]
    slugs = [b["slug"] for b in jlc["boards"]]
    released = current_releases(slugs)
    routed_open, drc = 0, 0
    for slug, r in (data.get("routed") or {}).items():
        v = r.get("unrouted", "") if isinstance(r, dict) else ""
        if v in ("", None):
            continue
        try:
            routed_open += int(v)
        except (TypeError, ValueError):
            err(f"routed status of {slug}: unrouted '{v}' is not a number")
    for slug, b in (data.get("status") or {}).items():
        try:
            drc += int((b or {}).get("violations") or 0)
        except (TypeError, ValueError):
            err(f"status of {slug}: violations '{(b or {}).get('violations')}' is not a number")
    si = data.get("issues", {}).get("si", {}).get("total", {})
    attention = [a for b in jlc["boards"] for a in b.get("attention", [])]
    hard_supply = [a for a in attention if a.get("supply") in ("short", "consign")]
    bom_risk = sum(1 for b in data.get("bom", {}).get("boards", {}).values()
                   for row in b if row.get("risk") and not row.get("dnp"))
    stock_rows = [r for r in lcscmod.load().values() if r.get("date") and r.get("supply") != "consign"]
    dates = []
    for r in stock_rows:
        try:
            dates.append(datetime.date.fromisoformat(r["date"]))
        except (TypeError, ValueError):
            err(f"lcsc.csv: stock date '{r['date']}' of {r.get('part', '?')} is not YYYY-MM-DD")
    stock_age = (datetime.date.today() - min(dates)).days if dates else None
    source_hashes = {}
    for slug in slugs:
        route = os.path.join(ROOT, "routed", slug + ".kicad_pcb")
        if os.path.exists(route):
            with open(route, "rb") as f:
                source_hashes[slug] = hashlib.sha256(f.read()).hexdigest()
    bare_ready = len(released) == len(slugs) and routed_open == 0 and drc == 0 and not si.get("fail")
    assembly_ready = bare_ready and not hard_supply and not bom_risk
    blockers = []
    if len(released) != len(slugs):
        blockers.append(dict(code="release", detail=f"{len(slugs) - len(released)} board release packet(s) are missing or stale"))
    if routed_open:
        blockers.append(dict(code="routing", detail=f"{routed_open} routed connections remain open"))
    if drc:
        blockers.append(dict(code="drc", detail=f"{drc} KiCad rule violations remain"))
    if si.get("fail"):
        blockers.append(dict(code="si", detail=f"{si['fail']} signal/power-integrity FAIL findings remain"))
    if hard_supply:
        blockers.append(dict(code="stock", detail=f"{len(hard_supply)} fitted BOM line(s) are consigned or short of stock"))
    if bom_risk:
        blockers.append(dict(code="bom", detail=f"{bom_risk} fitted BOM line(s) still carry a part/land-pattern risk"))
    if si.get("warn"):
        blockers.append(dict(code="review", detail=f"{si['warn']} SI/PI WARN findings need engineering disposition"))
    blockers.append(dict(code="cam", detail="JLCPCB CAM must confirm the quoted stack-up, impedance and HDI process"))
    blockers.append(dict(code="first_article", detail="A first article must be built, inspected and measured before mass production"))
    state = "production_review" if assembly_ready else "assembly_blocked" if bare_ready else "design_blocked"
    return dict(
        generated_at=source_stamp(),
        stock_date=jlc.get("date", ""), stock_oldest_date=min((r["date"] for r in stock_rows), default=""),
        stock_age_days=stock_age,
        released=len(released), total=len(slugs), routed_open=routed_open, drc_violations=drc,
        si_fail=si.get("fail", 0), si_warn=si.get("warn", 0),
        supply_attention=len(attention), assembly_blockers=len(hard_supply) + bom_risk,
        bare_board_ready=bare_ready, assembly_ready=assembly_ready, production_ready=False,
        state=state, source_sha256=source_hashes, blockers=blockers)


def release_vias(slug):
    """The via table of a board's release README as [kind, count]: what JLCPCB has to make, and which
    of them the drill file cannot mark as filled and capped. Written by tools/fab_release.py."""
    path = os.path.join(ROOT, "fab", "release", slug, "README.md")
    if not os.path.exists(path):
        return []
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError) as e:
        err(f"{slug}: release README cannot be read ({e}); its via table is not counted")
        return []
    m = re.search(r"^## Vias\s*$(.*?)(?=^## |\Z)", text, re.S | re.M)
    if not m:
        return []
    rows = []
    for line in m.group(1).splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 2 and cells[1].isdigit():
            rows.append([cells[0], int(cells[1])])
    return rows


def small_via_count(slug):
    """Through vias of a board that 嘉立创's CAM flags as hard small holes (drill under 0.3 mm, land
    0.4 mm or less), read out of the release via table and tools/fab_release.py's limits. The order
    for such a board takes the 0.15/(0.25/0.3) mm via option, a TG155 laminate and the four-wire
    low-resistance via test (feedback on the first order, 28 Dec 2026)."""
    import fab_release
    total = 0
    for what, n in release_vias(slug):
        if not what.startswith("through"):
            continue                                  # blind vias belong to the HDI process
        m = re.search(r"([\d.]+) mm land, ([\d.]+) mm drill", what)
        try:
            land, drill = float(m.group(1)), float(m.group(2))
        except (AttributeError, ValueError):
            err(f"{slug}: release via row '{what}' names no land and drill; the small-via count is short")
            continue
        if drill < fab_release.SMALL_VIA_DRILL - fab_release.EPSILON \
                and land <= fab_release.SMALL_VIA_LAND + fab_release.EPSILON:
            total += n
    return total


def viewer_jlc(boards):
    """What JLCPCB is asked to make, board by board: the build and the limits it is drawn to, the
    service that takes it, the layer stack, and how its fitted BOM lines stand in JLCPCB's parts
    library. From the same rules the boards are written with, the same stackup() they are drawn to
    and the same bom_lines() the order files are."""
    out, checked = [], lceda_verdicts()
    for b in boards:
        track, clearance, via, drill, _ = kicad.rules(b.slug, b.layers)
        lines = [r for r in bom_lines(b) if not r["dnp"] and r["cls"] != "copper"]
        count = {s: sum(1 for r in lines if r["supply"] == s) for s in ("stock", "thin", "short", "consign")}
        files = []
        for what, path in (("Gerbers", f"jialichuang/{b.slug}/{b.slug}_gerbers.zip"),
                           ("SMT BOM", f"jialichuang/{b.slug}/{b.slug}_JLC_BOM.csv"),
                           ("SMT placement file", f"jialichuang/{b.slug}/{b.slug}_JLC_CPL.csv"),
                           ("Fabrication notes", f"jialichuang/{b.slug}/{b.slug}_工艺说明.md"),
                           ("Release README", f"fab/release/{b.slug}/README.md"),
                           ("Release provenance", f"fab/release/{b.slug}/release_manifest.json")):
            full = os.path.join(ROOT, path)
            if os.path.exists(full):
                try:
                    with open(full, "rb") as f:
                        blob = f.read()
                except OSError as e:
                    err(f"{b.slug}: {path} cannot be read ({e}); it is not listed for the order")
                    continue
                files.append(dict(what=what, path=path, kb=round(max(len(blob), 1) / 1024, 2),
                                  sha=hashlib.sha256(blob).hexdigest()))
        out.append(dict(
            slug=b.slug, name=b.name, folder=b.folder, layers=b.layers, thickness=PCB[b.slug], size=f"{b.w:g} x {b.h:g}",
            track=track, clearance=clearance, via=kicad.via_min(b.slug, b.layers), drill=drill,
            hdi=b.slug in kicad.BOARD_RULES, small_vias=small_via_count(b.slug),
            lines=len(lines), placements=sum(r["qty"] for r in lines),
            sides=sorted({p.side for p in b.parts if p.key != "FID"}),
            basic=sum(1 for r in lines if r["library"] == "Basic"), count=count,
            stack=[[n, r, round(t, 4)] for n, r, t in stackup(b.layers, PCB[b.slug], b.slug)],
            cu_oz=1, finish="ENIG", vias=release_vias(b.slug), files=files,
            note=ORDER_NOTES.get(b.slug, ""), lceda=checked.get(b.slug, ("", False, []))[0],
            lceda_current=checked.get(b.slug, ("", False, []))[1],
            lceda_reasons=checked.get(b.slug, ("", False, []))[2],
            attention=[dict(part=r["part"], mpn=r["mpn"], lcsc=r["lcsc"], stock=r["stock"], qty=r["qty"],
                            supply=r["supply"], note=r.get("supply_note", "")) for r in lines if r["supply"] != "stock"]))
    # Stacks that can be ordered today: a stack is capture + compute + module frame + one adapter card.
    released = current_releases([b.slug for b in boards])
    core = ("uno_capture", "uno_compute", "uno_som")
    stacks = [dict(name=name, card=card, cameras=cams, boards=list(core) + [card],
                   missing=[s for s in list(core) + [card] if s not in released])
              for name, card, cams in (("4 GMSL2 cameras", "uno_adp_gmsl", 4), ("4 MIPI cameras on micro-HDMI", "uno_adp_hdmi", 4),
                                       ("12 GMSL2 cameras, one box", "uno_adp_gmsl12", 12))]
    return dict(boards=out, build=lcscmod.BUILD, thin=lcscmod.THIN_BUILDS, stacks=stacks,
                date=max((r["date"] for r in lcscmod.load().values() if r["date"]), default=""))


def viewer_files(boards, sch):
    """Every file the viewer offers for download, grouped for its Downloads tab: mechanical files
    (STEP and DXF), schematics (PDF, KiCad sheets, SVG), fabrication order packs, design files,
    the enclosure models and documents.  A file that is not on disk is left out, so the tab never
    offers a dead link; each entry carries its size and, where the bytes are read, a SHA-256."""
    import hashlib

    def row(path, what):
        full = os.path.join(ROOT, path)
        if not os.path.exists(full) or os.path.isdir(full):
            return None
        with open(full, "rb") as f:
            blob = f.read()
        ext = os.path.splitext(path)[1].lstrip(".").lower()
        return dict(path=path, what=what, kind=ext, kb=round(max(len(blob), 1) / 1024, 1),
                    sha=hashlib.sha256(blob).hexdigest() if len(blob) < 8 * 1024 * 1024 else "")

    def section(name, items, slug=""):
        files = [r for r in (row(p, w) for p, w in items) if r]
        return dict(name=name, slug=slug, files=files) if files else None

    def category(cid, title, note, secs):
        return dict(id=cid, title=title, note=note, sections=[s for s in secs if s])

    out = []
    # Mechanical: what the board shop and the enclosure maker were missing.
    secs = []
    for b in boards:
        secs.append(section(b.name, [(f"mechanical/{b.slug}.step", "3D board model, components included (STEP, mm)"),
                                     (f"mechanical/{b.slug}-outline.dxf", "Board outline and cut-outs (DXF, mm)"),
                                     (f"mechanical/{b.slug}-outline.dwg", "Board outline and cut-outs (DWG R2000, mm)")], b.slug))
    case_files = [("mechanical/README.md", "What each mechanical file is and how the DWG is made")]
    for name in sorted(os.listdir(os.path.join(ROOT, "mechanical")), key=lambda s: (s != "README.md", s)):
        if name == "README.md" or name.endswith(".tmp"):
            continue
        if any(name.startswith(b.slug + "-") or name == b.slug + ".step" for b in boards):
            continue
        ext = os.path.splitext(name)[1].upper().lstrip(".")
        what = (f"Assembly top-view outline ({ext})" if name.endswith("-outline.dxf") or name.endswith("-outline.dwg")
                else f"Part top-view outline ({ext})" if ext in ("DXF", "DWG") else "Enclosure, named solids (STEP)")
        case_files.append(("mechanical/" + name, what))
    secs.append(section("Enclosure", case_files))
    out.append(category("mech", "Mechanical files",
                        "STEP, DXF and DWG for all six boards and the enclosure. The DWG is the same outline as "
                        "the DXF, converted with GNU LibreDWG to R2000 so AutoCAD, ZWCAD and GstarCAD open it directly; "
                        "see mechanical/README.md.", secs))

    # Schematics: per board the PDF, the KiCad root and sheet files and the SVG pictures.
    secs = []
    for b in boards:
        s = sch[b.slug]
        k = f"{b.folder}/kicad/"
        items = [(k + s["pdf"], "All sheets, one PDF"), (k + s["root"], "KiCad root sheet (sheet symbols)"),
                 (k + s["index"], "Index sheet, vector SVG")]
        for page in s["pages"]:
            items.append((k + page["src"], f"Sheet: {page['name']} (.kicad_sch)"))
            items.append((k + page["svg"], f"Sheet: {page['name']} (SVG)"))
        secs.append(section(b.name, items, b.slug))
    out.append(category("sch", "Schematics",
                        "KiCad 10 schematics generated from the board description; make boards verifies the "
                        "netlist round trip. .kicad_sch is the KiCad source, PDF the reading copy and SVG a "
                        "picture of the same sheet for the browser; open the Schematics tab to read them online.", secs))

    # Routing input: the Specctra DSN the autorouter runs on.  Not a schematic.
    secs = [section(b.name, [(f"router/{b.slug}.dsn", "Specctra DSN, autorouter input (not a schematic)")], b.slug)
            for b in boards]
    out.append(category("route", "Router input (.dsn)",
                        "Specctra .dsn exported by KiCad Pcbnew for the autorouter (Freerouting): board outline, "
                        "placement, nets and routing rules. It is NOT a schematic — OrCAD Capture also names its "
                        "schematic projects .dsn, but this is a different format. The schematic source is "
                        ".kicad_sch under Schematics.", secs))

    # Fabrication: the JLCPCB order packs and the release notes.
    secs = []
    for b in boards:
        k = f"jialichuang/{b.slug}/{b.slug}"
        secs.append(section(b.name, [(k + "_gerbers.zip", "Gerbers and drill files, zipped"),
                                     (k + "_JLC_BOM.csv", "SMT BOM for JLCPCB"),
                                     (k + "_JLC_CPL.csv", "SMT placement file for JLCPCB"),
                                     (k + "_工艺说明.md", "Fabrication notes (Chinese)"),
                                     (f"fab/release/{b.slug}/README.md", "Release gate result, stack-up and via table")], b.slug))
    order_pack = [("jialichuang/用户手册.pdf", "JLCPCB order manual (PDF)"),
                  ("jialichuang/用户手册.md", "JLCPCB order manual (Markdown)"),
                  ("jialichuang/发布说明.md", "Release notes"),
                  ("jialichuang/MANIFEST.csv", "File manifest"),
                  ("jialichuang/SHA256SUMS", "SHA-256 of every order file")]
    secs.append(section("Order pack", order_pack))
    out.append(category("fab", "Fabrication",
                        "What is uploaded to JLCPCB: gerbers, SMT BOM and placement files, fabrication notes, "
                        "and the release gate's README per board.", secs))

    # Design files: the placed and routed boards, BOMs, netlists and build outputs.
    secs = []
    for b in boards:
        k = f"{b.folder}/kicad/"
        f = f"{b.folder}/"
        secs.append(section(b.name, [(k + b.slug + ".kicad_pcb", "KiCad board, placed (before routing)"),
                                     (k + b.slug + ".kicad_pro", "KiCad project"),
                                     (k + b.slug + ".kicad_dru", "KiCad custom rules"),
                                     (f + b.slug + "_bom.csv", "BOM (all lines)"),
                                     (f + b.slug + "_nets.csv", "Nets and pins"),
                                     (f + b.slug + "_pos.csv", "Pick and place"),
                                     (f"routed/{b.slug}.kicad_pcb", "KiCad board, autorouted"),
                                     (f"routed/{b.slug}.kicad_pro", "KiCad project, autorouted"),
                                     (f"routed/{b.slug}.kicad_dru", "KiCad custom rules, autorouted"),
                                     (f"routed/{b.slug}.drc.json", "KiCad rule-check report")], b.slug))
    secs.append(section("Build outputs", [(p, w) for p, w in (
        ("status.csv", "Board status"), ("open_pins.csv", "Open pins and why"),
        ("open_pin_policy.csv", "Open-pin safety classification and production action"),
        ("routed/status.csv", "Routing status"), ("routed/pairs.csv", "Differential pair length matching"),
        ("routed/si.csv", "Signal-integrity audit"), ("si_report.md", "Signal-integrity report"),
        ("bom_analysis.md", "BOM analysis"), ("audit.md", "Design audit"), ("vendors.csv", "Vendor roll-up"),
        ("cost.csv", "Part prices"), ("lcsc_parts.csv", "JLCPCB part library read"),
        ("lcsc_parts.md", "JLCPCB part library read, readable"), ("sim_report.md", "Simulation report"),
        ("lceda_report.md", "EasyEDA rule-check report"))]))
    out.append(category("design", "Design files",
                        "The KiCad boards before and after routing, BOMs, netlists and build reports. "
                        "Open the KiCad board in KiCad 10.", secs))

    # Enclosure: printable STL, OpenSCAD sources, renders.
    secs = [section("Enclosure", [(p, w) for p, w in (
        ("case/README.md", "Case description and regenerate steps"),
        ("case/uno_case.step", "Case, named solids (STEP)"), ("case/uno_case_ai.step", "AI-card case, named solids (STEP)"),
        ("case/uno_case.scad", "OpenSCAD source"), ("case/uno_case_ai.scad", "OpenSCAD source, AI card"),
        ("case/uno_case_half_a.stl", "Shell A, printable"), ("case/uno_case_half_b.stl", "Shell B, printable"),
        ("case/uno_case_lid.stl", "Heat-sink lid"), ("case/uno_case_fan_guard.stl", "Fan guard"),
        ("case/uno_case_fan.stl", "Fan placeholder"),
        ("case/uno_case_ai_half_a.stl", "Shell A, printable (AI case)"),
        ("case/uno_case_ai_half_b.stl", "Shell B, printable (AI case)"),
        ("case/uno_case_ai_lid.stl", "Heat-sink lid (AI case)"), ("case/uno_case_ai_fan_guard.stl", "Fan guard (AI case)"),
        ("case/uno_case_ai_door.stl", "Door for the accelerator (AI case)"), ("case/uno_case_ai_fan.stl", "Fan placeholder (AI case)"),
        ("case/uno_case_dimensions.png", "Dimensions render"), ("case/uno_case_assembly.png", "Assembly render"),
        ("case/uno_case_open.png", "Open render"), ("case/uno_case_exploded.png", "Exploded render"),
        ("case/uno_case_detail.png", "Fan-guard detail"), ("case/uno_case_ai_dimensions.png", "Dimensions render (AI case)"),
        ("case/uno_case_ai_assembly.png", "Assembly render (AI case)"),
        ("case/uno_case_ai_underside.png", "Door, from below (AI case)"),
        ("case/uno_case_ai_exploded.png", "Exploded render (AI case)"), ("case/uno_case_ai_detail.png", "Fan-guard detail (AI case)"))])]

    out.append(category("case", "Enclosure",
                        "STL parts for printing, OpenSCAD sources and renders; the STEP and DXF files "
                        "are under Mechanical.", secs))

    # Documents: the three review documents in English (docs/en/) and in the Chinese originals.
    secs = [section("Documents", [(p, w) for p, w in (
        ("README.md", "Project README"),
        ("docs/en/production-gap-list.md", "Production gap list, English edition"),
        ("docs/en/first-article-plan.md", "First-article plan, English edition"),
        ("docs/en/emc-pretest-plan.md", "EMC / ESD pre-test plan, English edition"),
        ("量产差距清单.md", "Production gap list, Chinese original"),
        ("首件打样方案.md", "First-article plan, Chinese original"),
        ("EMC预测试计划.md", "EMC / ESD pre-test plan, Chinese original"),
        ("mechanical/README.md", "Mechanical files, and the DWG note"), ("case/README.md", "Case description"),
        ("flyer/unobox_flyer.pdf", "Flyer: the box"), ("flyer/uno_flyer.pdf", "Flyer: the boards"),
        ("si_report.md", "Signal-integrity report"), ("bom_analysis.md", "BOM analysis"), ("audit.md", "Design audit"))])]
    out.append(category("docs", "Documents",
                        "The write-ups: production gaps, first-article plan, EMC pre-test plan, READMEs and flyers.", secs))
    return out


# The review documents: id, the Chinese original, the English edition, the titles and notes in both
# languages.  The English page renders the English edition and the Chinese page the original.
MD_DOCS = [
    ("gap", "量产差距清单.md", "docs/en/production-gap-list.md", "Production gap list", "量产差距清单",
     "Production gap list: the fabricator's review checked point by point, the gaps to a production design "
     "and the hand-off list.",
     "量产差距清单：逐条核对板厂评审意见、距量产设计的差距及交接清单。"),
    ("first", "首件打样方案.md", "docs/en/first-article-plan.md", "First-article plan", "首件打样方案",
     "First-article plan: two order batches, the pre-order blockers, quantities and the bring-up checks.",
     "首件打样方案：两个下单批次、下单前阻塞项、数量与上电检查。"),
    ("emc", "EMC预测试计划.md", "docs/en/emc-pretest-plan.md", "EMC pre-test plan", "EMC 预测试计划",
     "EMC / ESD pre-test plan: protection on the boards, standards, the port list, system-level advice, "
     "the test stages and a remediation log.",
     "EMC / ESD 预测试计划：板级防护、标准、端口清单、系统级建议、测试阶段与整改记录。"),
]


def _cjk(ch):
    o = ord(ch)
    return 0x3000 <= o <= 0x303f or 0x4e00 <= o <= 0x9fff or 0xff00 <= o <= 0xffef or 0x2000 <= o <= 0x206f


def _md_join(parts):
    """Join wrapped lines of one paragraph: no space between CJK text, a space between Latin words."""
    text = parts[0]
    for part in parts[1:]:
        if not text or not part:
            continue
        a, b = text[-1], part[0]
        text += part if (_cjk(a) or _cjk(b) or a in ",.;:!?)" or b in ",.;:!?") else " " + part
    return text


def _md_inline(text):
    import html as _html
    out = []
    for piece in re.split(r"(`[^`]*`)", text):
        if len(piece) >= 2 and piece.startswith("`") and piece.endswith("`"):
            out.append("<code>" + _html.escape(piece[1:-1], quote=False) + "</code>")
        else:
            t = _html.escape(piece, quote=False)
            out.append(re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t))
    return "".join(out)


_MD_LIST = re.compile(r"^(\s*)(?:[-*]|(\d+)\.)\s+(.*)$")
_MD_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _md_cells(row):
    row = row.strip()
    if row.startswith("|"):
        row = row[1:]
    if row.endswith("|"):
        row = row[:-1]
    return [c.strip() for c in row.split("|")]


def md_html(text):
    """Render the Markdown subset the review documents use (headings, tables, nested lists with
    check boxes, paragraphs, bold, inline code) for the viewer's 评审文档 tab.  Returns (html, toc)
    where toc lists the level-2 headings with the ids of their elements."""
    lines = text.splitlines()
    out, toc = [], []
    n, i = len(lines), 0
    ind_of = lambda line: len(line) - len(line.lstrip())

    def list_block(i):
        base = ind_of(lines[i])
        tag = "ol" if _MD_LIST.match(lines[i]).group(2) is not None else "ul"
        parts = []
        while i < n:
            line = lines[i]
            if not line.strip():
                j = i + 1
                while j < n and not lines[j].strip():
                    j += 1
                if j < n and _MD_LIST.match(lines[j]) and ind_of(lines[j]) >= base:
                    i = j
                    continue
                break
            m = _MD_LIST.match(line)
            if not m or ind_of(line) < base:
                break
            if ind_of(line) > base:
                sub, i = list_block(i)
                if parts:
                    parts[-1] += sub
                continue
            body = [m.group(3)]
            i += 1
            while i < n and lines[i].strip() and not _MD_LIST.match(lines[i]) and ind_of(lines[i]) > base:
                body.append(lines[i].strip())
                i += 1
            txt = _md_join(body)
            pre = ""
            cm = re.match(r"^\[( |x|X)\]\s+(.*)$", txt)
            if cm:
                pre = '<input type="checkbox" disabled' + (" checked" if cm.group(1).lower() == "x" else "") + "> "
                txt = cm.group(2)
            parts.append("<li>" + pre + _md_inline(txt))
        return f"<{tag}>" + "".join(p + "</li>" for p in parts) + f"</{tag}>", i

    while i < n:
        line = lines[i]
        s = line.strip()
        if not s:
            i += 1
            continue
        m = re.match(r"^(#{1,4})\s+(.*)$", s)
        if m:
            level, title = len(m.group(1)), m.group(2).strip()
            if level == 1:
                out.append(f'<h2 class="mdh1">{_md_inline(title)}</h2>')
            else:
                hid = f"s{len(toc)}"
                if level == 2:
                    toc.append(dict(id=hid, t=title))
                tag = "h3" if level == 2 else "h4"
                out.append(f'<{tag} id="{hid}">{_md_inline(title)}</{tag}>')
            i += 1
            continue
        if s.startswith("|") and i + 1 < n and _MD_SEP.match(lines[i + 1]):
            head = _md_cells(s)
            i += 2
            rows = []
            while i < n and lines[i].strip().startswith("|"):
                rows.append(_md_cells(lines[i]))
                i += 1
            th = "".join(f"<th>{_md_inline(c)}</th>" for c in head)
            tb = "".join("<tr>" + "".join(f"<td>{_md_inline(c)}</td>" for c in r) + "</tr>" for r in rows)
            out.append(f'<div class="mdtable"><table><thead><tr>{th}</tr></thead><tbody>{tb}</tbody></table></div>')
            continue
        if _MD_LIST.match(line):
            block, i = list_block(i)
            out.append(block)
            continue
        para = [s]
        i += 1
        while i < n and lines[i].strip() and not re.match(r"^#{1,4}\s", lines[i].strip()) and not _MD_LIST.match(lines[i]) \
                and not (lines[i].strip().startswith("|") and i + 1 < n and _MD_SEP.match(lines[i + 1])):
            para.append(lines[i].strip())
            i += 1
        out.append("<p>" + _md_inline(_md_join(para)) + "</p>")
    return "\n".join(out), toc


def viewer_docs(lang="en"):
    """The review documents as HTML, converted at generation time so the viewer needs no Markdown
    library: the English edition under docs/en/ for the English page, the Chinese originals for the
    Chinese page.  A missing file is left out rather than offered as a dead link."""
    out = []
    for did, zh_path, en_path, title_en, title_zh, note_en, note_zh in MD_DOCS:
        path, title, note = (en_path, title_en, note_en) if lang == "en" else (zh_path, title_zh, note_zh)
        full = os.path.join(ROOT, path)
        if not os.path.exists(full):
            continue
        with open(full, encoding="utf-8") as f:
            text = f.read()
        html, toc = md_html(text)
        out.append(dict(id=did, file=path, title=title, note=note, kb=round(len(text.encode("utf-8")) / 1024, 1),
                        html=html, toc=toc))
    return out


# What is still open that no file in this repository can close: a fabricator's answer, a bench
# measurement, a person's review. Shown on the viewer's Open issues tab beside the counts that are read out
# of the generated files. Each entry is (what, detail); an absent file (si_report.md, open_pins.csv)
# leaves its counts at zero rather than failing the build.
ISSUES_EXTERNAL = [
    ("Stack-up, blind vias and quote",
     "JLCPCB's engineers must confirm the third-order HDI stack-up (stacked laser vias (capture 0.100 mm, frame 0.125 mm), "
     "F.Cu to In3.Cu) of the capture board and the module frame, and quote the order. tools/prices.csv is "
     "a hand-kept distributor price list; no quote has been asked for."),
    ("Consigned and short parts",
     "The current JLCPCB supply table lists every customer-supplied and short line; resolve those lines "
     "before the SMT order."),
    ("SMT rotation preview",
     "No JLCPCB order has been previewed yet. JLCPCB's footprint 0° follows the EIA-481 tape orientation, "
     "which can be a quarter or half turn from KiCad's drawing, so every part's rotation has to be checked "
     "in the placement preview before paying; the ROTATION table in tools/kicad.py stays empty until then."),
    ("First article",
     "Nothing has been built, assembled or measured. The bring-up checklist in the first-article plan has "
     "{first_checks} unticked items: inspection, rail resistances, 24 V in, bring-up, cameras, buses, "
     "mechanical fit and the record back to the production design."),
    ("EMC and ESD pre-test",
     "Nothing has been measured; the EMC pre-test plan is a plan (standards, port list, test stages, remediation "
     "log). This revision has no 24 V input EMI filter and no 24 V load-dump protection."),
    ("Thermal measurement",
     "The heat sink and the case are a calculation (R_sink and the rise at the fan's air flow), not a "
     "measurement."),
    ("Schematic and layout review",
     "The schematics are generated from the same board description as the PCB (their netlist round trip "
     "passes against the board's nets) and the layout is an autorouter's work followed by a path search. "
     "No engineer has drawn the schematic or reviewed the layout; the SI WARNs are margins nobody has judged."),
    ("FPGA logic and Linux drivers",
     "The FPGA logic passes its testbenches in simulation and the Linux modules run against it in the "
     "simulator and against chip models; neither has been synthesised for the device or run on a board."),
    ("Module and accelerator card",
     "The module's height above its frame is taken from IMDT's 3D model, not a measurement; the "
     "accelerator's carrier board and flex are not designed; whether twelve cameras stream at once on one "
     "module is still IMDT's to answer."),
    ("Autorouter repeatability",
     "The router's result differs from run to run; a new make route is not certain to pass the release "
     "gate again. The released boards are the ones to order."),
]


def _csv_rows(path):
    """A CSV the router or the audit wrote, as rows; a file that is not there is no rows, and a
    file that cannot be read is a build error rather than a half-drawn page."""
    if not os.path.exists(path):
        return []
    try:
        with open(path, newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))
    except (OSError, UnicodeDecodeError, csv.Error) as e:
        err(f"{os.path.relpath(path, ROOT)} cannot be read: {e}")
        return []


def viewer_issues(boards):
    """The Open issues tab's data: every item still open, gathered from the generated files where one
    carries it, and from ISSUES_EXTERNAL where only a person, a fabricator or a bench can close it.
    The signal-integrity counts are read out of si_report.md (tools/si_audit.py, make si) and checked
    against routed/si.csv; the open pins out of open_pins.csv. Lists are empty if a file is missing."""
    names = {b.slug: b.name for b in boards}
    si = dict(total=dict(fail=0, warn=0, info=0), kinds=[], boards=[])
    report, csvs = os.path.join(ROOT, "si_report.md"), os.path.join(ROOT, "routed", "si.csv")
    if os.path.exists(report) and os.path.exists(csvs):
        with open(report, encoding="utf-8") as f:
            text = f.read()
        per = {}
        for slug, body in re.findall(r"^### (uno_\w+): WARN \(\d+\)\s*$\n(.*?)(?=^### |^## |\Z)", text, re.M | re.S):
            per.setdefault(slug, {}).update({a: int(n) for a, n in re.findall(r"^\*\*([A-Z_]+)\*\* \((\d+)\):", body, re.M)})
        rows = re.findall(r"^\|\s*(uno_\w+)\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*(\d+) of (\d+)"
                          r"\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*$", text, re.M)
        for slug, layers, pairs, single, rails, _failnets, _rows, fail, warn, info in rows:
            si["boards"].append(dict(slug=slug, name=names.get(slug, slug), layers=int(layers), pairs=int(pairs),
                                     single=int(single), rails=int(rails), fail=int(fail), warn=int(warn),
                                     info=int(info), kinds=per.get(slug, {})))
            for k in ("fail", "warn", "info"):
                si["total"][k] += int(dict(fail=fail, warn=warn, info=info)[k])
        m = re.search(r"Findings by kind, all boards:\s*\n\s*\n((?:\|.*\n)+)", text)
        if m:
            for code, fail, warn, what in re.findall(r"^\|\s*([A-Z_]+)\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*(.*?)\s*\|\s*$", m.group(1), re.M):
                si["kinds"].append(dict(code=code, fail=int(fail), warn=int(warn), what=what))
            si["kinds"].sort(key=lambda k: (-k["warn"], -k["fail"], k["code"]))
        # the CSV is what the release gate sums; a report that disagrees with it is stale
        sums = dict((b, dict(fail=0, warn=0, info=0)) for b in names)
        for r in _csv_rows(csvs):
            for k in ("fail", "warn", "info"):
                sums.setdefault(r["board"], dict(fail=0, warn=0, info=0))[k] += int(r[k] or 0)
        for b in si["boards"]:
            if sums.get(b["slug"]) != dict(fail=b["fail"], warn=b["warn"], info=b["info"]):
                err(f"si_report.md and routed/si.csv disagree for {b['slug']}; run make si")
    pins = {}
    path = os.path.join(ROOT, "open_pins.csv")
    if os.path.exists(path):
        for r in _csv_rows(path):
            d = pins.setdefault(r["board"], {})
            d[r["why_it_is_open"]] = d.get(r["why_it_is_open"], 0) + 1
    open_pins = [dict(slug=b.slug, name=b.name, n=sum(pins[b.slug].values()),
                      reasons=sorted(pins[b.slug].items(), key=lambda kv: (-kv[1], kv[0])))
                 for b in boards if b.slug in pins]
    policy = {}
    policy_path = os.path.join(ROOT, "open_pin_policy.csv")
    if os.path.exists(policy_path):
        for row in _csv_rows(policy_path):
            item = policy.setdefault(row["policy"], dict(policy=row["policy"], n=0,
                                                         action=row["production_action"]))
            item["n"] += 1
    open_pin_policy = [policy[k] for k in ("datasheet_nc", "required_float", "unused_function", "optional_link")
                       if k in policy]
    # The English edition and the Chinese original are the same checklist; a translation that loses
    # or gains a tick box is a build error rather than a count the two pages disagree on.
    counts = {}
    for path in (MD_DOCS[1][1], MD_DOCS[1][2]):
        fpath = os.path.join(ROOT, path)
        if os.path.exists(fpath):
            with open(fpath, encoding="utf-8") as f:
                counts[path] = len(re.findall(r"^\s*- \[ \]", f.read(), re.M))
    if len(set(counts.values())) > 1:
        err("the first-article checklists differ: " + ", ".join(f"{p}: {n}" for p, n in counts.items()))
    first_checks = next(iter(counts.values()), 0)
    external = [dict(what=w, detail=d.replace("{first_checks}", str(first_checks))) for w, d in ISSUES_EXTERNAL]
    return dict(si=si, open_pins=open_pins, open_pin_policy=open_pin_policy, external=external)


def viewer_drivers():
    """The out-of-tree modules and what each drives, for the viewer's System tab. A test checks these
    names against src/Kbuild, so the page cannot list a module the build does not make."""
    return [
        dict(module="uno_capture", what="Capture-board FPGA: event records, GPIO, three I2C buses, sensor SPI, supplies and reset",
             state="cosim, logic in simulation"),
        dict(module="uno_can", what="Ten CAN channels as SocketCAN interfaces", state="cosim"),
        dict(module="uno_tty", what="Eight UARTs, RS-232 and RS-485", state="cosim"),
        dict(module="uno_max96724", what="GMSL2 deserializer on the 4- and 12-camera cards", state="gmsl-test, 179 checks"),
        dict(module="uno_max20087", what="Camera power protector, as hwmon", state="gmsl-test, 56 checks"),
    ]


def viewer_sources():
    """The sensor path as the driver, the FPGA logic and the bridge actually implement it.

    Read out of the three source files rather than retyped, so the viewer cannot claim a channel
    the logic has no port for. Fails the build if one of them stops matching the others."""
    with open(os.path.join(ROOT, "src", "include", "uno_capture.h"), encoding="utf-8") as f:
        hdr = f.read()
    with open(os.path.join(ROOT, "rtl", "uno_regs.vh"), encoding="utf-8") as f:
        vh = f.read()
    with open(os.path.join(ROOT, "src", "kernel", "uno_capture.c"), encoding="utf-8") as f:
        drv = f.read()
    with open(os.path.join(ROOT, "daemon", "src", "topics.rs"), encoding="utf-8") as f:
        rs = f.read()
    num = lambda name: int(re.search(rf"#define\s+UNO_{name}\s+(\d+)", hdr).group(1))
    # The driver's uno_channel_ok() is the contract for each source's channel range; read the
    # limits from it so a channel count here cannot drift from the one the driver enforces.
    limits = dict((m.group(1), (m.group(2) == "<=", m.group(3))) for m in
                  re.finditer(r"UNO_SRC_(\w+):\s*return channel\s*(<=?)\s*(\w+)", drv))

    def bound(name):
        """Channel count from the driver's guard: `<= 7` admits eight channels, `< 12` twelve."""
        inclusive, value = limits[name]
        return (num(value) if not value.isdigit() else int(value)) + (1 if inclusive else 0)
    counts = dict(uart=bound("UART"), can=bound("CAN"), us=bound("ULTRASONIC"),
                  imu=bound("IMU"), cam=num("NUM_CAMERAS"), gpio=1)
    regs = sorted({m.group(1) for m in re.finditer(r"localparam \[31:0\] REG_(\w+)", vh)})
    topics = [m.group(1) for m in re.finditer(r'Topic::new\("(uno\.[\w.]+)"', rs)]
    if len(topics) != counts["uart"] + counts["can"] + counts["us"] + counts["imu"] + counts["cam"] + 2:
        err(f"daemon publishes {len(topics)} topics; the FPGA has "
            f"{counts['uart'] + counts['can'] + counts['us'] + counts['imu'] + counts['cam'] + 2} streams")
    return dict(counts=counts, registers=len(regs), topics=topics,
                # 8 timestamp + 3 + 1 pad + 4 id + DATA_MAX; sizeof(struct uno_event) on the wire
                record=16 + num("DATA_MAX"),
                buses=num("NUM_I2C"),
                sensors=[["TDK ICM-45686", "6-axis IMU, SPI, on FPGA port 0"],
                         ["Bosch BMM350", "magnetometer, 0x14 on the sensor I2C bus"],
                         ["Bosch BMP581", "barometer, 0x47 on the same bus"]],
                sysfs=["us_period_ns", "us_width_ns", "us_mask", "can_bit_hz", "can_mask",
                       "sensor_spi", "imu_poll_ns", "fsync_period_ns", "sensor_power", "status", "time_ns"])


def write_rtl_header():
    """rtl/uno_regs.vh: the constants of the driver's header as Verilog parameters, so the FPGA logic
    and the Linux driver cannot disagree about the register map."""
    with open(os.path.join(ROOT, "src", "include", "uno_capture.h"), encoding="utf-8") as f:
        text = f.read()
    out = ["// Generated by tools/gen.py from src/include/uno_capture.h. Do not edit."]
    for name, value in re.findall(r"#define\s+UNO_(\w+)\s+(0x[0-9a-fA-F]+|\d+)\b", text):
        out.append(f"localparam [31:0] {name} = 32'h{int(value, 0):08x};")
    base = re.search(r"#define\s+UNO_REG_I2C\(n\)\s+\((0x[0-9a-fA-F]+)", text)
    out.append(f"localparam [31:0] REG_I2C0 = 32'h{int(base.group(1), 16):08x};")
    base = re.search(r"#define\s+UNO_REG_UART_DIV\(n\)\s+\((0x[0-9a-fA-F]+)", text)
    out.append(f"localparam [31:0] REG_UART_DIV0 = 32'h{int(base.group(1), 16):08x};")
    os.makedirs(os.path.join(ROOT, "rtl"), exist_ok=True)
    kicad.atomic_write(os.path.join(ROOT, "rtl", "uno_regs.vh"), "\n".join(out) + "\n")


def som_gpio(signal):
    """The number of the module GPIO a board signal lands on (tools/som.py), from IMDT's pad name."""
    names = [name for _, (sig, name) in som.USED.items() if sig == signal]
    m = re.match(r"GPIO_(\d+)", names[0]) if len(names) == 1 else None
    if not m:
        raise SystemExit(f"device tree: {signal} is not on one numbered module GPIO ({names})")
    return int(m.group(1))


def write_dts():
    """src/dts/unobox.dtso: where the board's devices are, for the module's Linux. Every GPIO number
    comes from tools/som.py, so a pad moved there moves here. The controller labels are not known:
    the module's device tree is IMDT's, and this file names them by role for whoever has it."""
    g = som_gpio
    ma = int(compute.USB_A * 1000)
    text = f"""// SPDX-License-Identifier: GPL-2.0
// Generated by tools/gen.py from tools/som.py. Do not edit.
//
// UNO box: the devices on the compute and capture boards, as an overlay for the compute module's
// device tree. NOT TRIED ON A MODULE. It compiles (make dts), and its GPIO numbers are the board's.
// Four labels are the module's own and are named here by role; set them to the BSP's names:
//   &tlmm          the processor's GPIO controller (the usual Qualcomm label)
//   &uno_spi       the SPI controller on GPIO 36 to 39 (MISO, MOSI, CLK, CS)
//   &uno_i2c       APPS_I2C, pads 119 and B127
//   &uno_fan_pwm   the PWM of PM8550 GPIO11 (PWM3)
// Wi-Fi (SDIO), Bluetooth (UART), USB and PCIe use the pads IMDT's own carrier uses, so the BSP's
// tree already describes them; the radio needs NXP's IW611 driver, which is not in these sources.
/dts-v1/;
/plugin/;

#include <dt-bindings/gpio/gpio.h>
#include <dt-bindings/interrupt-controller/irq.h>
#include <dt-bindings/usb/pd.h>

&uno_spi {{
    status = "okay";
    #address-cells = <1>;
    #size-cells = <0>;

    capture-fpga@0 {{
        compatible = "uno,capture-fpga";  /* src/kernel/uno_capture.c */
        reg = <0>;
        spi-max-frequency = <5000000>;
        interrupts-extended = <&tlmm {g("HOST_IRQ_N")} IRQ_TYPE_LEVEL_LOW>;  /* HOST_IRQ_N */
        power-gpios = <&tlmm {g("CAPT_PWR_EN")} GPIO_ACTIVE_HIGH>;  /* CAPT_PWR_EN */
        pgood-gpios = <&tlmm {g("CAPT_PGOOD")} GPIO_ACTIVE_HIGH>;  /* CAPT_PGOOD */
        /* open drain: the line is pulled up to 3.3 V on the capture board and this pin is 1.8 V */
        program-gpios = <&tlmm {g("CFG_PROGRAMN")} (GPIO_ACTIVE_LOW | GPIO_OPEN_DRAIN)>;  /* CFG_PROGRAMN */
        done-gpios = <&tlmm {g("CFG_DONE")} GPIO_ACTIVE_HIGH>;  /* CFG_DONE */
    }};
}};

&uno_i2c {{
    status = "okay";
    #address-cells = <1>;
    #size-cells = <0>;

    typec@22 {{
        compatible = "fcs,fusb302";  /* U20, mainline drivers/usb/typec/tcpm/fusb302.c */
        reg = <0x22>;
        interrupts-extended = <&tlmm {g("USBC_INT_N")} IRQ_TYPE_LEVEL_LOW>;  /* USBC_INT_N */
        vbus-supply = <&uno_vbus>;

        connector {{
            compatible = "usb-c-connector";
            label = "USB-C";
            power-role = "source";  /* the box feeds the port; it is not charged through it */
            data-role = "host";
            source-pdos = <PDO_FIXED(5000, {ma}, PDO_FIXED_USB_COMM)>;  /* U21 limits at {compute.USB_A} A */
        }};
    }};
}};

&{{/}} {{
    uno_vbus: regulator-uno-vbus {{
        compatible = "regulator-fixed";  /* U21, the 5 V switch to the receptacle */
        regulator-name = "uno-vbus";
        regulator-min-microvolt = <5000000>;
        regulator-max-microvolt = <5000000>;
        gpio = <&tlmm {g("VBUS_EN")} GPIO_ACTIVE_HIGH>;  /* VBUS_EN */
        enable-active-high;
    }};

    pps-capture {{
        compatible = "pps-gpio";  /* the capture board's second, PPS_OUT: one pulse per second of its clock */
        gpios = <&tlmm {g("PPS_OUT")} GPIO_ACTIVE_HIGH>;
    }};

    /* PPS_IN (GPIO {g("PPS_IN")}) goes the other way, to the FPGA, which only reports whether pulses arrive.
     * Nothing drives it here: Linux 5.15 has no GPIO pulse-per-second generator. */

    fan {{
        compatible = "pwm-fan";  /* Q2 switches the fan on J9 */
        pwms = <&uno_fan_pwm 0 40000>;  /* 25 kHz */
        cooling-levels = <0 96 160 255>;
        #cooling-cells = <2>;
    }};
}};
"""
    text = re.sub(r"^(?: {4})+", lambda m: "\t" * (len(m.group(0)) // 4), text, flags=re.M)   # the kernel's tabs
    os.makedirs(os.path.join(ROOT, "src", "dts"), exist_ok=True)
    kicad.atomic_write(os.path.join(ROOT, "src", "dts", "unobox.dtso"), text)


def rtl_port(net):
    """The port of rtl/uno_top.v a board net lands on, or None if the logic has no port for it yet.
    The constraint file binds by port name, so this must follow the top level, not the board net."""
    if re.fullmatch(r"UART\d+_(RXD|TXD)", net):
        return f"uart_{net[6:].lower()}[{int(net[4])}]"
    if net in ("IMU0_INT1", "MAG_INT", "BARO_INT", "IMU1_INT"):
        return f"sens_int[{('IMU0_INT1', 'MAG_INT', 'BARO_INT', 'IMU1_INT').index(net)}]"
    if net in ("LED_STATUS", "PPS_OUT", "IMU0_CLKIN", "IMU1_SYNC"):
        return net.lower()
    if re.fullmatch(r"RS485_DE[4-7]", net):
        return f"rs485_de[{int(net[8]) - 4}]"
    if re.fullmatch(r"US\d+_ECHO", net):
        return f"us_echo[{int(net[2:].split('_')[0])}]"
    if re.fullmatch(r"US\d+_TRIG", net):
        return f"us_trig[{int(net[2:].split('_')[0])}]"
    if re.fullmatch(r"GPIO\d", net):
        return f"gpio[{int(net[4])}]"
    if re.fullmatch(r"CAM_I2C[01]_(SCL|SDA)", net):
        return f"i2c{net[7]}_{net[9:].lower()}"
    if net in ("IMU0_AUX_SCL", "IMU0_AUX_SDA"):
        return f"i2c2_{net[9:].lower()}"
    if re.fullmatch(r"IMU0_(SCLK|MOSI|MISO|CS_N)", net):
        return {"SCLK": "imu0_sclk", "MOSI": "imu0_mosi", "MISO": "imu0_miso", "CS_N": "imu0_cs_n"}[net[5:]]
    if re.fullmatch(r"IMU1_(SCLK_SCL|MOSI_SDA|MISO_RXD|CS_TXD)", net):
        return {"SCLK_SCL": "imu1_sclk_scl", "MOSI_SDA": "imu1_mosi_sda",
                "MISO_RXD": "imu1_miso_rxd", "CS_TXD": "imu1_cs_txd"}[net[5:]]
    if re.fullmatch(r"CAN\d+_(RXD|TXD)", net):
        return f"can_{net[5:].lower()}[{int(net[3])}]"
    return {"CLK25_TCXO": "clk", "SPI_SCLK": "spi_sclk", "SPI_MOSI": "spi_mosi", "SPI_MISO": "spi_miso",
            "SPI_CS_N": "spi_cs_n", "HOST_IRQ_N": "host_irq_n", "PPS_IN": "pps_in", "SENS_EN": "sens_en",
            "SENS_FAULT_N": "sens_fault_n", "ADP_PRSNT_N": "adp_prsnt_n", "CAN_STB_A": "can_stb_a",
            "CAN_STB_B": "can_stb_b", "CAM_RST_N": "cam_rst_n", "CAM_FSYNC_INT": "cam_fsync"}.get(net)


def write_xdc():
    """Vivado pin constraints (XDC) from the FPGA pin plan. Configuration, JTAG and supply balls are
    dedicated and need no constraint. Pins the logic has no port for yet are written as comments, so
    the file stays a true picture of what is constrained without a bare-board pin silently going
    unplaced."""
    out = ["# Generated by tools/gen.py from tools/capture.py. Not yet run through Vivado.",
           "# get_ports names are the ports of rtl/uno_top.v; a pin with no port there is commented out."]
    for ball, function, bank, _, net, std, note in capture.fpga_rows():
        if not std or note == "configuration / JTAG":
            continue
        port = rtl_port(net)
        if port is None:
            out.append(f"# {ball} {net}: no port in uno_top.v yet")
            continue
        out.append(f"set_property PACKAGE_PIN {ball} [get_ports {{{port}}}]")
        out.append(f"set_property IOSTANDARD {std} [get_ports {{{port}}}]")
    kicad.atomic_write(os.path.join(ROOT, "capture-board", "uno_capture.xdc"), "\n".join(out) + "\n")


def natural(ref):
    """Sort key that puts C2 before C10."""
    prefix = ref.rstrip("0123456789")
    return prefix, int(ref[len(prefix):] or 0)


def bom_lines(b):
    """The board's BOM as rows, one per distinct value, footprint and fit — the same grouping and
    order as the written _bom.csv, so the viewer's table and the file cannot disagree."""
    groups, jlc = {}, lcscmod.load()
    for p in b.parts:
        if p.key != "FID":
            groups.setdefault((p.value, p.fp, p.dnp), []).append(p)
    rows = []
    for (value, fp, dnp), parts in groups.items():
        _, function, _, source = CATALOG.get(parts[0].key, ("", {"C": "Capacitor", "R": "Resistor",
                                                                 "FB": "Ferrite bead"}.get(parts[0].key), "", ""))
        refs = sorted((p.ref for p in parts), key=natural)
        cls = part_class(parts[0].key, fp)
        row = dict(refs=refs, qty=len(parts), part=value, function=function,
                   footprint=fp.split(":")[1], dnp=dnp, source=source, key=parts[0].key, fp=fp, cls=cls,
                   mpn="", lcsc="", library="", stock=None, supply="")
        if cls != "copper":
            j = jlc.get(value)
            if j is None:
                err(f"{b.slug}: {value} has no row in tools/lcsc.csv, so JLCPCB cannot be told what to place")
            else:
                row.update(mpn=j["mpn"], lcsc=j["lcsc"], library=j["library"], stock=j["stock"],
                           supply=lcscmod.state(j, len(parts)), supply_note=j["note"], stock_date=j["date"])
        rows.append(row)
    rows.sort(key=lambda r: (natural(r["refs"][0])[0], -r["qty"]))
    return rows


def write_bom(b):
    rows = [[" ".join(r["refs"]), r["qty"], r["part"], r["function"], r["footprint"],
             "not fitted by default" if r["dnp"] else "", r["source"], r["mpn"], r["lcsc"], r["library"],
             {"": "", "consign": "consigned"}.get(r["supply"], "JLCPCB stock")] for r in bom_lines(b)]
    table(os.path.join(ROOT, b.folder, b.slug + "_bom.csv"),
          ["refs", "qty", "part", "function", "footprint", "fit", "source", "mpn", "lcsc", "jlc_library",
           "supply"], rows)


def jlc_bom_rows(b):
    """The fitted, bought lines of the board as JLCPCB's SMT order form reads them: one row per part
    number, designators separated by commas. Copper-only pads and lines not fitted are left out, so
    every designator here has a row in the placement file and the reverse. A consigned line keeps
    its row with an empty part number: JLCPCB matches it to the stock sent in."""
    return [[r["mpn"] or r["part"], ",".join(r["refs"]), r["footprint"], r["lcsc"]]
            for r in bom_lines(b) if not r["dnp"] and r["cls"] != "copper"]


def write_jlc(b):
    """<board>_JLC_BOM.csv and <board>_JLC_CPL.csv beside the board's own BOM and position file:
    the two files JLCPCB's SMT order takes. Positions are those of the placed board; `make release`
    writes the same pair from the routed one."""
    rows = jlc_bom_rows(b)
    base = os.path.join(ROOT, b.folder, b.slug)
    table(base + "_JLC_BOM.csv", ["Comment", "Designator", "Footprint", "LCSC Part #"], rows)
    pos = base + "_pos.csv"
    if os.path.exists(pos):
        kicad.jlc_cpl(pos, base + "_JLC_CPL.csv", {ref for r in rows for ref in r[1].split(",")})


def write_nets(b):
    rows = [[net, len(pins), " ".join(f"{r}.{p}" for r, p in pins)] for net, pins in sorted(b.nets().items())]
    table(os.path.join(ROOT, b.folder, b.slug + "_nets.csv"), ["net", "pins", "connections"], rows)


def view_height(p):
    """Height to draw a part at, and a note where it is not a body height from the table.
    The mezzanine connectors have none there: they fill the gap between two boards."""
    if p.key == "SOM":
        return case.MODULE_H, "the module's top above its frame, from IMDT's 3D model; not measured"
    if height(p) or not p.key.startswith("DF40"):
        return height(p), ""
    stack = re.search(r"\((\d\.\d)\)", p.value)
    if stack:
        return float(stack.group(1)), "drawn at its mated stack height"
    return 1.0, "drawn at a nominal 1 mm: it nests inside the receptacle"


def viewer_power(boards):
    """The power tree, for the viewer: who makes each rail, which connector contacts carry it, and
    how much of their 0.3 A per contact it uses. Rail that cross a board are in series, so the weakest
    connector sets the limit; a rail that fans out to two connectors adds them."""
    cards = [b for b in boards if b.j2_load]

    def from_cards(rail):
        return max((b.j2_load.get(rail, 0.0) for b in cards), default=0.0)

    rows = [
        ("VPH_PWR", 3.8, "Compute board: 3.8 V buck from the battery", "J5 and J6 into the module frame",
         [("J5", som.LINK["J5"].count("VPH_PWR")), ("J6", som.LINK["J6"].count("VPH_PWR"))], som.VPH_A, "fan-out"),
        ("+5V", 5.0, "Compute board: 5 V buck from the battery", "J1 into the capture board",
         [("J1", 8)], capture.LOAD_5V_A, "series"),
        ("VCAM", 12.0, "Compute board: protected 24 V to 12 V buck, 4 A", "J1, through the capture "
         "board, out on J2 into the adapter card's own plug", [("J1", 16), ("J2", 16)], capture.LOAD_VCAM_A, "series"),
        ("+3V3", 3.3, "Capture board: TPS62823 buck from +5V", "the FPGA's 3.3 V banks, UART transceivers, "
         "flash, TCXO and J2 to the adapter card",
         [("J2", 2)], from_cards("+3V3"), "series"),
        ("+1V8", 1.8, "Capture board: TPS62823 buck from +5V", "the FPGA's auxiliary supply and 1.8 V banks, "
         "sensors and J2 to the adapter card",
         [("J2", 2)], from_cards("+1V8"), "series"),
        ("+1V0", 1.0, "Capture board: TPS62823 buck from +5V", "the FPGA core (VCCINT, VCCBRAM)", [], 0.0, "series"),
        ("+5V_SENS", 5.0, "Capture board: TPS2553 switch on +5V, about 1.0 A", "J4 to the twelve ultrasonics, "
         "J3 to the external IMU", [("J4", 12), ("J3", 4)], capture.SENS_RAIL_A, "fan-out"),
    ]
    out = []
    for rail, volts, made_by, goes, contacts, load, mode in rows:
        capacity = [n * 0.3 for _, n in contacts]
        amps = None if not capacity else round(min(capacity) if mode == "series" else sum(capacity), 2)
        out.append(dict(rail=rail, volts=volts, made_by=made_by, goes=goes, mode=mode,
                        contacts=[dict(ref=ref, pins=n, amps=round(n * 0.3, 2)) for ref, n in contacts],
                        load_a=load, capacity_a=amps,
                        ok=None if amps is None or not load else amps >= load * 1.25,
                        margin=None if not amps or not load else round(amps / load - 1, 2)))
    return out


def viewer_board(b):
    parts = []
    for p in b.parts:
        x, y, w, h = p.box
        z, note = view_height(p)
        parts.append(dict(ref=p.ref, side=p.side, x=round(x, 2), y=round(y, 2), w=round(w, 2), h=round(h, 2),
                          label=p.ref, what=p.value, kind=kind(p), z=z, zn=note))
    for x, y, w, h, text in b.drawings:
        side = "bottom" if text.startswith("bottom") else "top"
        parts.append(dict(ref=text, side=side, x=x, y=y, w=w, h=h, label=text.split(": ")[-1], what=text, kind="zone",
                          z=case.MODULE_H if " module, " in text and side == "top" else 0))
    return dict(name=b.name, w=b.w, h=b.h, slug=b.slug, folder=b.folder, parts=parts, ports=viewer_ports(b),
                thickness=PCB[b.slug], flipped=b.flipped, layers=b.layers)


PORT_NAMES = {
    "UFL": "GMSL2 camera {n}: one coax carries video, control and camera power",
    "HDMI_D": "Camera {n}: MIPI CSI-2 lanes, I2C and power on a micro-HDMI cable",
    "DF40_P": "Mezzanine plug: the video pairs, I2C and the 12 V camera supply, all from the capture board",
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
        if part_class(p.key, p.fp) != "connector" or p.ref.startswith(("TP", "FID")):
            continue
        nets = [str(n) for n in p.pins.values()]
        # VCAM is a rail on every board that carries it, including the capture board, which only passes
        # it through and so has no voltage of its own to name it by
        supply = lambda n: n == "VCAM" or rail_volts(n, getattr(b, "vcam", None)) is not None
        signals = [n for n in nets if n != "GND" and not supply(n)]
        num = next((re.search(r"\d+", n).group() for n in signals if re.search(r"\d+", n)), "")
        named = capture.CONNECTORS.get(p.ref) if b.slug == "uno_capture" else None
        what = named[0] if named else PORT_NAMES.get(p.key, CATALOG[p.key][1]).format(n=num)
        x, y, w, h = p.box
        ports.append(dict(ref=p.ref, what=what, part=p.value, side=p.side, pins=len(p.pins),
                          box=[round(x, 2), round(y, 2), round(w, 2), round(h, 2)],
                          power=sorted({n for n in nets if supply(n)}),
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
        if capture.PADS[ball]["io_type"] == "HR":
            bank = capture.PADS[ball]["bank"]
            _, std, note = capture.ALLOC.get(ball, ("", "", "configuration / JTAG" if ball in capture.RESERVED else "unused"))
            d.update(bank=bank, volt=capture.BANK_V[bank], std=std, note=note, group=bank)
        elif net == "GND":
            d["group"] = "GND"
        elif net.startswith("+"):
            d["group"] = "PWR"
        balls.append(d)
    return balls


def stack_rows(z, size, boards):
    """Side elevation for the viewer, in mm above the outside of the case floor. The mezzanine and the
    HDMI sockets are measured off the placed parts, so a change of connector cannot leave the drawing
    showing the old one."""
    cap, hdmi, cmp_, frame = boards[0], boards[1], boards[3], boards[5]
    cap_top, cmp_top, som_top = z["cap"] + PCB["uno_capture"], z["cmp"] + PCB["uno_compute"], z["som"] + PCB["uno_som"]
    mx0, _, mx1, _ = case.stack_box(frame, next(p for p in frame.parts if p.key == "SOM"))

    def span(board, ref):
        x0, _, x1, _ = case.stack_box(board, next(p for p in board.parts if p.ref == ref))
        return round(x0, 2), round(x1 - x0, 2)

    sink_top = z["top"] + case.LID + case.FIN
    hdmi_x, hdmi_w = span(hdmi, "J10")
    rows = (
        (f"Fan guard, flush in the fins ({case.guard_open():.0%} of the fan open)", "Guard", 5.0, 30.0,
         sink_top - case.GUARD, sink_top, "#6b7178"),
        (f"Fan 30 x 30 x {case.FAN_T:g} mm, under its guard", "Fan", 5.0, 30.0,
         sink_top - case.GUARD - case.FAN_T, sink_top - case.GUARD, "#8a9099"),
        (f"Heat-sink lid: {case.LID:g} mm base, {case.FIN_N} fins of {case.FIN:g} mm", "Heat sink",
         -case.C - case.WALL_END, size["length"], z["top"],
         sink_top - case.FAN_T - case.GUARD, "#b7bec6"),
        (f"Compute module ({case.MODULE_H:g} mm above its frame) under a {case.PAD_FREE:g} mm thermal pad pressed to "
         f"{case.PAD:g} mm", "QCS8550 module", round(mx0, 2), round(mx1 - mx0, 2), som_top, z["top"] - case.PAD, "#d9ead3"),
        (f"Module frame PCB ({PCB['uno_som']:g} mm), open under the module", "Module frame", 0.0, BW, z["som"], som_top,
         "#6fae63"),
        (f"Mezzanine J5 / P2 and J6 / P3 ({case.GAP_FRAME:g} mm)", "J5", *span(cmp_, "J5"), cmp_top, z["som"], "#f7d9b0"),
        (f"Compute board PCB ({PCB['uno_compute']:g} mm): power stage and ports", "Compute board", 0.0, BW, z["cmp"], cmp_top, "#6fae63"),
        (f"Mezzanine J1 / P1 ({case.GAP_COMPUTE:g} mm)", "J1", *span(cap, "J1"), cap_top, z["cmp"], "#f7d9b0"),
        (f"Capture board PCB ({PCB['uno_capture']:g} mm)", "Capture board", 0.0, BW, z["cap"], cap_top, "#6fae63"),
        (f"Mezzanine J2 / P1 ({case.GAP_ADAPTER:g} mm)", "J2", *span(cap, "J2"), z["adp"] + PCB["uno_adp_hdmi"], z["cap"], "#f7d9b0"),
        (f"Camera adapter PCB ({PCB['uno_adp_hdmi']:g} mm)", "Camera adapter", 0.0, BW, z["adp"],
         z["adp"] + PCB["uno_adp_hdmi"], "#6fae63"),
        ("Micro-HDMI sockets (3.2 mm, estimate)", "HDMI", hdmi_x, hdmi_w, z["adp"] - 3.2, z["adp"], "#f7d9b0"),
        ("Micro-HDMI sockets, other end", "HDMI", BW - hdmi_x - hdmi_w, hdmi_w, z["adp"] - 3.2, z["adp"], "#f7d9b0"),
        ("Case floor (1.6 mm)", "Floor", -case.C - case.WALL_END, size["length"], 0.0, case.FLOOR, "#d9d4c7"))
    return [dict(name=n, short=sh, x=x, w=w, z0=round(z0, 2), z1=round(z1, 2), color=c)
            for n, sh, x, w, z0, z1, c in rows]


def embed_json(obj):
    """JSON for a <script> element: every "<" is written as \\u003c (valid JSON, same value), so a "</script>"
    or "<!--" inside a DATA string cannot end or comment out the viewer's script."""
    return json.dumps(obj).replace("<", "\\u003c")


def main():
    boards = [capture.build(), adapters.hdmi(), adapters.gmsl(), compute.build(), adapters.gmsl12(), som.build()]
    open_policy = check_open_pins(boards)
    kicad.write_library()
    placed, status, open_pins, sch = {}, [], [], {}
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
        sch[b.slug] = schematic.write(b)   # sheets, netlist round trip against b.nets(), PDF, page SVGs
        # Every netted interior ball of a ball array must have a way off its own layer before the
        # router runs (tools/route.py, _fanout_stage); one without has no copper off that layer and no
        # search can close its connection afterwards. Checked on every board: a board that leaves
        # VIA_IN_PAD still has an array, and gating the check on that table once hid 26 such balls.
        gaps = route.fanout_gaps(b.slug, path)
        if gaps:
            err(f"{b.slug}: {len(gaps)} interior FPGA balls with no via and no way out: {' '.join(gaps)}")
        kinds, unrouted = kicad.check(path), b.unrouted
        for kind, n in kinds.items():
            err(f"{b.slug}: KiCad rule check reports {n} x {kind}")
        kicad.render(path)
        kicad.positions(path)
        write_jlc(b)
        fab_out = kicad.fab(path, b.layers)
        print(f"  fabrication files: {os.path.relpath(fab_out, ROOT)}/")
        fitted = [p for p in b.parts if p.key != "FID"]
        status.append([b.slug, f"{b.w:g} x {b.h:g}", b.layers, len(fitted), sum(len(p.pins) for p in fitted),
                       len(b.nets()), unrouted, sum(kinds.values()),
                       "; ".join(f"{k} {n}" for k, n in sorted(kinds.items()))])
        print(f"{b.slug}: {len(fitted)} parts, {len(b.nets())} nets, {unrouted} unrouted connections, "
              f"KiCad rule violations: {kinds or 'none'}")
    bommod.write(boards)
    system_cost = cost.write(boards, planned=compute.EXTERNAL)
    sim_rows = sim.run(placed)
    check_driver(boards[0])
    check_register_map(boards[0])
    write_xdc()
    write_rtl_header()
    write_dts()
    table(os.path.join(ROOT, "open_pins.csv"), ["board", "ref", "part", "pin", "why_it_is_open"], open_pins)
    table(os.path.join(ROOT, "open_pin_policy.csv"),
          ["board", "ref", "part", "pin", "why_it_is_open", "policy", "production_action"], open_policy)
    case.check_heights(boards[0], [boards[1], boards[2], boards[4]], boards[3], boards[5])
    size = case.write(boards[0], boards[1], boards[3], boards[5], others=[boards[2], boards[4]])
    ai = case.write(boards[0], boards[1], boards[3], boards[5], others=[boards[2], boards[4]], accel=True,
                    name="uno_case_ai")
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

    data = dict(boards={k: viewer_board(b) for k, b in zip(("capture", "adp_h", "adp_g", "base", "adp_g12", "som"), boards)},
                sch={b.slug: dict(name=b.name, folder=b.folder, **sch[b.slug]) for b in boards},
                balls=viewer_balls(),
                stack=stack_rows(size["board_z"], size, boards), case=size,
                connectors={k: dict(desc=d, pins=p) for k, (d, p) in capture.CONNECTORS.items()},
                power=viewer_power(boards),
                status={row[0]: dict(parts=row[3], nets=row[5], unrouted=row[6], violations=row[7]) for row in status})
    routed = os.path.join(ROOT, "routed", "status.csv")            # written by tools/route.py, if it has run
    data["routed"] = {r["board"]: r for r in _csv_rows(routed)}
    pairs = os.path.join(ROOT, "routed", "pairs.csv")              # written by tools/tune_pairs.py, if it has run
    data["pairs"] = _csv_rows(pairs)
    # Boards whose gerbers are actually in fab/release/: the viewer must not claim a board is
    # unreleasable when a release is sitting there, nor that one is released when the gate refused it.
    data["released"] = sorted(current_releases([b.slug for b in boards]))
    data["cost"] = system_cost
    data["sim"] = [dict(zip(("check", "geometry", "result", "limit", "margin", "verdict"), r)) for r in sim_rows]
    data["adp_y0"] = boards[1].y0
    data["system"] = compute.SYSTEM
    data["sources"] = viewer_sources()
    data["drivers"] = viewer_drivers()
    data["bom"] = viewer_bom(boards)
    data["case_ai"] = ai
    data["jlc"] = viewer_jlc(boards)
    data["files"] = viewer_files(boards, sch)
    data["docs"] = viewer_docs()
    data["issues"] = viewer_issues(boards)
    data["manufacturing"] = viewer_manufacturing(data)
    data["generated_at"] = source_stamp()
    data["revision"] = REVISION
    with open(os.path.join(ROOT, "tools", "viewer_template.html"), encoding="utf-8") as f:
        template = f.read()
    # The company mark travels inside the page: the viewer is one file, and `make site` copies only
    # the page and the pictures it names, so a sibling file would not reach the host.
    with open(os.path.join(ROOT, "flyer", "assets", "logo_mark.png"), "rb") as f:
        mark = base64.b64encode(f.read()).decode()
    os.makedirs(os.path.join(ROOT, "viewer"), exist_ok=True)
    kicad.atomic_write(os.path.join(ROOT, "viewer", "index.html"),
                       template.replace("/*DATA*/", embed_json(data))      # "<" as <: no </script> in a DATA string can end the script
                               .replace("__LOGO__", "data:image/png;base64," + mark))
    # The same page in Chinese, from the same template and DATA: the header's 中文 / English link
    # switches between them and keeps the view.  The review documents are the Chinese originals
    # there, the English editions on the English page.
    zh_data = dict(data, docs=viewer_docs("zh"))
    kicad.atomic_write(os.path.join(ROOT, "viewer", "index.zh.html"),
                       viewer_zh.build(template, data, mark, zh_data=zh_data))

    for note in sorted(kicad.NARROW):                # not errors: the fabricator's minimum stands, the class gets it
        print("impedance width at the minimum track:", note)
    if errors:
        print("\nFAILED:")
        for e in errors:
            print("  -", e)
        sys.exit(1)
    print("all design checks passed")


if __name__ == "__main__":
    main()
