"""BOM analysis (bom_analysis.md) and vendor list (vendors.csv) for the whole stack.

Prices come from tools/prices.csv through tools/cost.py; the 立创商城 part number, library and stock of
every line come from tools/lcsc.csv through tools/lcsc.py."""
import csv
import os

import kicad
from model import CATALOG, PCB, ROOT, PASSIVE_CLASS, part_class
import case
import compute

VENDORS = {  # prefix used in the part catalogue -> (full name, website)
    "TI": ("Texas Instruments", "https://www.ti.com"),
    "AMD": ("AMD (Xilinx)", "https://www.amd.com"),
    "Lattice": ("Lattice Semiconductor", "https://www.latticesemi.com"),
    "Winbond": ("Winbond", "https://www.winbond.com"),
    "Murata": ("Murata", "https://www.murata.com"),
    "Hirose": ("Hirose Electric", "https://www.hirose.com"),
    "Amphenol": ("Amphenol", "https://www.amphenol-cs.com"),
    "Molex": ("Molex", "https://www.molex.com"),
    "TDK": ("TDK", "https://www.tdk.com"),
    "Bosch": ("Bosch Sensortec", "https://www.bosch-sensortec.com"),
    "ADI": ("Analog Devices", "https://www.analog.com"),
    "ST": ("STMicroelectronics", "https://www.st.com"),
    "IMDT": ("IMDT", "https://www.imd-tec.com"),
    "ECS": ("ECS Inc.", "https://ecsxtal.com"),
    "ams": ("ams OSRAM", "https://ams-osram.com"),
    "Abracon": ("Abracon", "https://abracon.com"),
    "Bourns": ("Bourns", "https://www.bourns.com"),
    "Coilcraft": ("Coilcraft", "https://www.coilcraft.com"),
    "Vishay": ("Vishay", "https://www.vishay.com"),
    "Diodes": ("Diodes Incorporated", "https://www.diodes.com"),
    "onsemi": ("onsemi", "https://www.onsemi.com"),
    "u-blox": ("u-blox", "https://www.u-blox.com"),
    "GCT": ("Global Connector Technology", "https://gct.co"),
    "Littelfuse": ("Littelfuse", "https://www.littelfuse.com"),
    "XKB": ("XKB Connection", ""),
    "TE": ("TE Connectivity", "https://www.te.com"),
}
NONE = "not selected"
PASSIVE = {"C": "Capacitor", "R": "Resistor", "FB": "Ferrite bead"}
NO_PART = ("TP", "TP08", "PAD2", "FID")            # copper only, nothing to buy
# Part classes come from each part's footprint (model.part_class), so a new catalogue entry is
# categorised right without a second list here to keep in step with it.
CATEGORY = {"capacitor": "Capacitors", "resistor": "Resistors", "ferrite": "Ferrite beads",
            "inductor": "Inductors", "led": "Clock and LED", "clock": "Clock and LED",
            "connector": "Connectors", "ic": "ICs"}
CATEGORIES = ["ICs", "Connectors", "Inductors", "Clock and LED", "Capacitors", "Resistors", "Ferrite beads"]


def category(cls):
    return CATEGORY[cls]


def vendor_key(part):
    """The VENDORS key for a BOM line: the first word, or — for an order code with no space in it,
    such as ECS-TXO-2016-33-250-TR — the prefix the code starts with."""
    first = part.split()[0]
    if first in VENDORS:
        return first
    for prefix in VENDORS:
        if part.startswith(prefix + "-"):
            return prefix
    return None


def vendor(part):
    key = vendor_key(part)
    return VENDORS[key][0] if key else NONE


def risk(row):
    """Why a line is not ready to order ('' = part number and footprint both checked)."""
    key, value, source = row["key"], row["part"], row["source"]
    if part_class(key, row["fp"]) in PASSIVE_CLASS:
        return "value is a placeholder" if value.split()[0] in ("strap", "per") else ""
    if vendor(value) == NONE:
        return "generic: manufacturer part not chosen"
    s = source.lower()
    if "placeholder" in s:
        return "placeholder"
    if "not drawn" in s or "needs redrawing" in s:
        # The part number and its electrical ratings are verified, but the footprint on the board is
        # not the manufacturer's land pattern. That blocks placement just as surely as an open one.
        return "land pattern not drawn: " + source.split(";")[-1].strip()
    if "confirm" in s:
        return "to confirm: " + source.split(";")[-1].strip()
    return ""


def lines(boards):
    """One row per distinct part per board: dict(board, key, part, function, qty, dnp, source, fp, cls)."""
    out = {}
    for b in boards:
        for p in b.parts:
            if p.key in NO_PART:
                continue
            k = (b.slug, p.key, p.value, p.dnp)
            _, function, _, source = CATALOG.get(p.key, ("", PASSIVE.get(p.key), "", ""))
            row = out.setdefault(k, dict(board=b.slug, key=p.key, part=p.value, function=function,
                                         qty=0, dnp=p.dnp, source=source, fp=p.fp, cls=part_class(p.key, p.fp)))
            row["qty"] += 1
    return list(out.values())


def md_table(header, rows):
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    return out + ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]


def supply_section(rows, names):
    """'Supply at 嘉立创': how many fitted part numbers its SMT line places from its own stock, and
    the ones it does not, or not for long. From tools/lcsc.csv as last read by `make lcsc`."""
    import lcsc
    table = lcsc.load()
    need, where = {}, {}
    for r in rows:
        if r["dnp"] or r["cls"] == "copper" or r["part"] not in table:
            continue
        j = table[r["part"]]
        key = j["lcsc"] or r["part"]                 # two BOM strings bought as one part number count once
        need[key] = max(need.get(key, 0), r["qty"])
        where.setdefault(key, (j, []))[1].append(names[r["board"]])
    states = {k: lcsc.state(where[k][0], q) for k, q in need.items()}
    count = lambda s: sum(1 for v in states.values() if v == s)
    basic = sum(1 for k in need if where[k][0]["library"] == "Basic")
    dates = sorted({where[k][0]["date"] for k in need if where[k][0]["date"]})
    md = ["## Supply at 嘉立创", "",
          f"{len(need)} part numbers are fitted across the boards. Stock read from 嘉立创's parts library on "
          f"{dates[-1] if dates else 'no recorded date'} (`make lcsc`), against one order of {lcsc.BUILD} boards: "
          f"**{count('stock')} in stock, {count('thin')} in stock but thin** (under {lcsc.THIN_BUILDS} orders' worth), "
          f"**{count('short')} short, {count('consign')} consigned** (not stocked: bought elsewhere and sent in). "
          f"{basic} are in the Basic library; the rest are Extended, each with 嘉立创's loading fee.", ""]
    what = {"consign": "consigned", "short": "short", "thin": "thin"}
    md += md_table(["Part", "Ordered as", "立创 part", "Stock", "Most per board", "State", "Boards"],
                   [[k if not j["lcsc"] else next(p for p, r in table.items() if r is j), j["mpn"], j["lcsc"] or "-",
                     "-" if j["stock"] is None else j["stock"], need[k], what[states[k]] + (": " + j["note"] if j["note"] else ""),
                     ", ".join(sorted(set(bs)))]
                    for k, (j, bs) in sorted(where.items(), key=lambda kv: ("consign", "short", "thin", "stock").index(states[kv[0]]))
                    if states[k] != "stock"])
    return md + [""]


def write(boards):
    rows = lines(boards)
    slugs = [b.slug for b in boards]
    names = {b.slug: b.name for b in boards}

    # ---- vendors.csv ------------------------------------------------------
    parts = {}
    for r in rows:
        if r["key"] in PASSIVE:
            continue
        d = parts.setdefault(r["part"], dict(r, per={}))
        d["per"][r["board"]] = d["per"].get(r["board"], 0) + r["qty"]
    vrows = []
    for part, d in parts.items():
        v = vendor(part)
        key = vendor_key(part)
        name = part if v == NONE else (part.split(" ", 1)[1] if " " in part else part)
        vrows.append([v, VENDORS[key][1] if key else "", name,
                      d["function"]] + [d["per"].get(s, 0) for s in slugs]
                     + ["chosen" if v != NONE else "specification only", risk(d) or "checked"])
    for function, need, who in compute.PLANNED:
        full = VENDORS.get(who, (who, ""))
        vrows.append([full[0], full[1], need, function] + [1 if s == "uno_compute" else 0 for s in slugs]
                     + ["planned, not in the board file", "part not chosen"])
    for function, need, who in compute.EXTERNAL:
        full = VENDORS.get(who, (who, ""))
        vrows.append([full[0], full[1], need, function] + [0 for s in slugs]
                     + ["outside the boards", "not part of any board in this repository"])
    for size in ("0201", "0402", "0603", "0805", "1206"):
        for kind in PASSIVE:
            per = [sum(r["qty"] for r in rows if r["board"] == s and r["key"] == kind and r["part"].endswith(size))
                   for s in slugs]
            if any(per):
                vrows.append([NONE, "", f"{PASSIVE[kind].lower()}s, {size}", "Passives (any qualified maker)"] + per
                             + ["specification only", "values in each board's BOM"])
    vrows.sort(key=lambda r: (r[0] == NONE, r[0], r[2]))
    with open(os.path.join(ROOT, "vendors.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["vendor", "website", "part", "function"] + ["qty_" + s for s in slugs] + ["selection", "status"])
        w.writerows(vrows)

    # ---- bom_analysis.md --------------------------------------------------
    md = ["# BOM analysis", "",
          "Generated by `tools/gen.py` from the same data as the KiCad boards. Counts are placements on the "
          "board files. Prices, where they exist, are in `tools/prices.csv` and `cost.csv` (see below); "
          "the part number each line is ordered as at 嘉立创, with its stock, is in `tools/lcsc.csv`. "
          "The full vendor list is `vendors.csv`.", ""]
    md += supply_section(rows, names) + ["## Cost", ""]
    import cost                                     # cost.py reads NO_PART and PASSIVE from here
    prices = cost.load()
    total, unpriced = {}, set()
    for s in slugs:
        total[s] = cost.ZERO
        for r in rows:
            if r["board"] != s:
                continue
            p, _ = (None, None) if (r["dnp"] or r["cls"] == "copper") else cost.price(r["part"], r["cls"], prices)
            if p:
                total[s] += p["usd"] * r["qty"]
            elif r["cls"] != "copper" and not r["dnp"]:
                unpriced.add(r["part"])
    md += [f"One unit, at distributor prices looked up on {', '.join(sorted({p['date'] for p in prices.values()})) or 'no recorded date'}, "
           "at the quantity break nearest 100 (single-unit price where a distributor publishes no break). "
           "**Not a quote**: volume, stock and the contract manufacturer all move it. Passives are priced by value "
           "and size, not by maker. The module, bare boards, assembly, case and cables are not included.",
           ""]
    md += md_table(["Board"] + [names[s] for s in slugs], [["Cost of the parts on the BOM (USD)"] + [f"{total[s]:.2f}" for s in slugs]])
    systems = [f"{label} ${total['uno_capture'] + total['uno_compute'] + total['uno_som'] + total[card]:.2f}"
               for label, card in cost.SYSTEMS]
    md += ["", "One system is one capture board, one compute board and one adapter card: "
           + ", ".join(systems) + ".",
           "", f"Unpriced fitted lines: {len(unpriced)}" + (" (" + ", ".join(unpriced) + ")" if unpriced else "") + ". "
           "`cost.csv` has every line.", "", "## Size of each BOM", ""]
    summary = []
    for s in slugs:
        mine = [r for r in rows if r["board"] == s]
        fitted = sum(r["qty"] for r in mine if not r["dnp"])
        summary.append([names[s], len(mine), fitted, sum(r["qty"] for r in mine if r["dnp"]),
                        sum(r["qty"] for r in mine if r["cls"] in PASSIVE_CLASS and not r["dnp"]),
                        sum(1 for r in mine if risk(r))])
    md += md_table(["Board", "Line items", "Placements fitted", "Not fitted", "of which passives", "Lines not ready to order"], summary)
    md += ["", "One system is one capture board, one compute board and one adapter card, "
           "plus the module frame. The module itself is bought from IMDT and is on the frame's BOM as one line.", "",
           "## Placements by category", ""]
    md += md_table(["Category"] + [names[s] for s in slugs],
                   [[c] + [sum(r["qty"] for r in rows if r["board"] == s and category(r["cls"]) == c) for s in slugs]
                    for c in CATEGORIES])
    md += ["", "Smallest passive is 0201 on every board; the capture board also carries a 0.5 mm pitch BGA and a "
           "0.4 mm pitch chip-scale part, so assembly needs a fine-pitch line and X-ray inspection.", "",
           "## Placements by vendor (ICs, connectors, inductors)", ""]
    vend = {}
    for r in rows:
        if r["key"] in PASSIVE:
            continue
        d = vend.setdefault(vendor(r["part"]), dict(parts=set(), qty={s: 0 for s in slugs}))
        d["parts"].add(r["part"])
        d["qty"][r["board"]] += r["qty"]
    md += md_table(["Vendor", "Distinct parts"] + [names[s] for s in slugs],
                   [[v, len(d["parts"])] + [d["qty"][s] for s in slugs]
                    for v, d in sorted(vend.items(), key=lambda kv: (kv[0] == NONE, -sum(kv[1]["qty"].values())))])
    ti = vend.get("Texas Instruments", dict(parts=()))
    chosen = sum(len(d["parts"]) for v, d in vend.items() if v != NONE)
    md += ["", f"Texas Instruments supplies {len(ti['parts'])} of the {chosen} chosen part numbers. "
           "Every chosen part has one source; no second sources have been qualified.", "",
           "## Lines not ready to order", ""]
    md += md_table(["Board", "Part", "Qty", "Reason"],
                   [[names[r["board"]], r["part"], r["qty"], risk(r)] for r in rows if risk(r)])
    if compute.PLANNED:
        md += ["", "## Planned, not yet in any board file", ""]
        md += md_table(["Board", "Function", "Requirement", "Vendor"],
                       [["Compute board", f, n, VENDORS.get(w, (w,))[0]] for f, n, w in compute.PLANNED])
    md += ["", "## Outside the boards", ""]
    md += md_table(["Function", "Requirement", "Vendor"],
                   [[f, n, VENDORS.get(w, (w,))[0]] for f, n, w in compute.EXTERNAL])
    md += ["", "## Mechanical and assembly parts, per unit", ""]
    md += md_table(["Qty", "Part", "Note"], [
        [1, "Heat-sink lid, skived aluminium",
         f"`case/uno_case_lid.stl`; {case.FIN_N} fins of {case.FIN_T:g} mm at {case.FIN_PITCH:g} mm; anodise black"],
        [2, "Shell, one per end", "`case/uno_case_half_a.stl`, `_half_b.stl`; printed or moulded"],
        [1, f"Fan Sunon {case.FAN_PART}, {case.FAN:g} x {case.FAN:g} x {case.FAN_T:g} mm, 5 V, 0.56 W",
         "4.9 CFM, 42 Pa, 23.6 dB(A); catalog data"],
        [4, "Screw M1.6 x 8, pan head, thread-forming for plastic", "lid to shells"],
        [4, "Foot, 6 mm, self-adhesive", "in the recesses under the case"],
        [1, "AI case only: door of the accelerator bay", "`case/uno_case_ai_door.stl`, with four M1.6 x 5 screws"],
        [1, "AI case only: carrier board with M.2 M-key socket", "not designed; hangs on the four posts of the bay"],
        [4, f"Screw M3 x {case.FAN_T + 3:g}, pan head", "fan to the tapped bosses in the lid"],
        [1, f"Thermal pad 37 x 30 x {case.PAD_FREE:g} mm, soft", f"pressed to about {case.PAD:g} mm between module and lid"],
        [2, "Flat cable, 60-way, 0.5 mm pitch", "to the breakout board; length and contact side not fixed"]])
    md += ["", "## Not on any BOM", "",
           "- Bare boards: " + "; ".join(f"{b.name} {b.layers}-layer, {PCB[b.slug]:g} mm" for b in boards)
           + ". They are drawn to 嘉立创's published capability (README, Fabrication).",
           "- Breakout board for the two flat cables, camera-end boards, camera cables.",
           "- FPGA IP licences (CAN-FD needs a Bosch licence for a product).", ""]
    kicad.atomic_write(os.path.join(ROOT, "bom_analysis.md"), "\n".join(md))
