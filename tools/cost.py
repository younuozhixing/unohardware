"""BOM cost per board, from a hand-kept price list.

Prices live in `tools/prices.csv`, one row per part as the BOM names it, with the date they were
looked up and where. They are distributor prices at a small quantity break, not a quote: a real
order depends on the volume, the CM and what is in stock on the day. Nothing here is a forecast.

A part with no row is reported as unpriced rather than assumed to be free, so the coverage
percentage in the viewer is the honest measure of how much of the board the total covers.
"""
import csv
import os
import re
from decimal import Decimal, InvalidOperation

from bom import NO_PART, PASSIVE
from model import CATALOG, ROOT, part_class

PRICES = os.path.join(ROOT, "tools", "prices.csv")
COLUMNS = ("part", "usd", "cny", "break", "source", "date", "note")
ZERO = Decimal("0")
# The price list is in USD, from the distributors that stock these parts. A CNY view is that list
# converted at this rate: a planning figure for a 人民币 budget, not 立创's quote. A line that has
# its own CNY price in prices.csv uses that instead.
RATE = Decimal("7.2")


def load(path=PRICES):
    """{part: row} from prices.csv; a missing file is an empty price list, not an error."""
    if not os.path.exists(path):
        return {}
    out = {}
    with open(path, newline="") as f:
        for row in csv.DictReader(f):
            part = (row.get("part") or "").strip()
            if not part:
                continue
            if part in out:
                raise ValueError(f"prices.csv: {part} appears twice")
            try:
                usd = Decimal((row.get("usd") or "").strip())
            except InvalidOperation:
                raise ValueError(f"prices.csv: {part} has no usable price: {row.get('usd')!r}") from None
            cny = (row.get("cny") or "").strip()
            try:
                cny_value = Decimal(cny) if cny else None
            except InvalidOperation:
                raise ValueError(f"prices.csv: {part} has no usable CNY price: {row.get('cny')!r}") from None
            out[part] = dict(usd=usd, cny=cny_value, qty=(row.get("break") or "").strip(),
                             source=(row.get("source") or "").strip(),
                             date=(row.get("date") or "").strip(), note=(row.get("note") or "").strip())
    return out


SIZE = re.compile(r"\b(0201|0402|0603|0805|1206)\b")
GENERIC = {"capacitor": "capacitor", "resistor": "resistor", "ferrite": "ferrite"}
GENERIC_HOW = {"capacitor": "typical price for a {size} capacitor",
               "resistor": "typical price for a {size} resistor",
               "ferrite": "typical price for a {size} ferrite"}


def price(part, cls, prices):
    """The row for this BOM line: its own price, else the typical price for its class and size.

    Passives are bought by value and size, not by a maker's part number, so a 10k 0201 resistor is
    priced at a representative 0201 resistor. Every other line needs its own row: a distinct IC
    shares nothing with another IC, and an assumed price there would be a made-up one."""
    if part in prices:
        return prices[part], ""
    m = SIZE.search(part)
    key = f"{GENERIC[cls]} {m.group(1)}" if cls in GENERIC and m else None
    if key and key in prices:
        return prices[key], GENERIC_HOW[cls].format(size=m.group(1))
    return None, ""


def board_lines(boards):
    """One row per distinct part per board, grouped by value, footprint and fit — the same grouping
    the board's own _bom.csv uses, because a 0201 and a 0402 of the same value cost differently."""
    out = {}
    for b in boards:
        for p in b.parts:
            if p.key in NO_PART:
                continue
            k = (b.slug, p.value, p.fp, p.dnp)
            _, function, _, _ = CATALOG.get(p.key, ("", PASSIVE.get(p.key), "", ""))
            row = out.setdefault(k, dict(board=b.slug, part=p.value, function=function, qty=0,
                                         dnp=p.dnp, cls=part_class(p.key, p.fp)))
            row["qty"] += 1
    return list(out.values())


def cny_of(p):
    """CNY per unit: a price kept in CNY for the line, else the USD price at RATE."""
    if not p:
        return None
    if p.get("cny") is not None:
        return p["cny"]
    return p["usd"] * RATE


def lines(bom_rows, prices):
    """Costed BOM rows, one per board line: fitted quantity times unit price, or unpriced.
    USD is the distributor price list; CNY is 立创商城's price for the part 嘉立创 places."""
    out = []
    for r in bom_rows:
        if r["dnp"]:
            continue                                  # not fitted: nothing to buy
        if r["cls"] == "copper":
            continue                                  # a test pad is copper, not a part
        p, typical = price(r["part"], r["cls"], prices)
        cny = cny_of(p)
        qty = r["qty"]
        note = ""
        if p:
            note = typical or p["note"]
        out.append(dict(board=r["board"], part=r["part"], qty=qty, cls=r["cls"], function=r["function"],
                        usd=p["usd"] if p else None, ext=p["usd"] * qty if p else None,
                        cny=cny, ext_cny=cny * qty if cny is not None else None,
                        source=p["source"] if p else "", date=p["date"] if p else "",
                        note=note or ("no price" if not p else "")))
    return out


def by_board(costed, boards):
    """Per board: fitted lines, how many are priced, and the total of the priced ones only."""
    out = {}
    for b in boards:
        slug, name = (b, b) if isinstance(b, str) else (b.slug, b.name)
        mine = [c for c in costed if c["board"] == slug]
        priced = [c for c in mine if c["usd"] is not None]
        priced_cny = [c for c in mine if c["cny"] is not None]
        out[slug] = dict(name=name, lines=len(mine), priced=len(priced), priced_cny=len(priced_cny),
                         placements=sum(c["qty"] for c in mine),
                         placements_priced=sum(c["qty"] for c in priced),
                         placements_priced_cny=sum(c["qty"] for c in priced_cny),
                         total=sum((c["ext"] for c in priced), ZERO),
                         total_cny=sum((c["ext_cny"] for c in priced_cny), ZERO),
                         unpriced=sorted({c["part"] for c in mine if c["usd"] is None}))
    return out


# One system is the capture board, the compute board, the module frame and one adapter card, in the case.
SYSTEMS = (("Camera on HDMI cable", "uno_adp_hdmi"),
           ("Four GMSL2 cameras", "uno_adp_gmsl"),
           ("Twelve GMSL2 cameras", "uno_adp_gmsl12"))


def systems(per_board):
    """[name, board slugs, priced total] for each way the stack can be built."""
    out = []
    for name, card in SYSTEMS:
        slugs = ("uno_capture", "uno_compute", "uno_som", card)
        out.append(dict(name=name, boards=list(slugs),
                        total=sum((per_board[s]["total"] for s in slugs), ZERO),
                        total_cny=sum((per_board[s]["total_cny"] for s in slugs), ZERO)))
    return out


def write(boards, prices=None, planned=()):
    """Write cost.csv and return the viewer's cost block. Prices are read from prices.csv."""
    prices = load() if prices is None else prices
    costed = lines(board_lines(boards), prices)
    per = by_board(costed, boards)
    with open(os.path.join(ROOT, "cost.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["board", "part", "qty", "usd_each", "usd_total", "cny_each", "cny_total", "source", "price_date", "note"])
        for c in sorted(costed, key=lambda c: (c["board"], -(c["ext"] or ZERO), c["part"])):
            w.writerow([c["board"], c["part"], c["qty"], "" if c["usd"] is None else f"{c['usd']:.4f}",
                        "" if c["ext"] is None else f"{c['ext']:.4f}",
                        "" if c["cny"] is None else f"{c['cny']:.4f}",
                        "" if c["ext_cny"] is None else f"{c['ext_cny']:.4f}",
                        c["source"], c["date"], c["note"]])

    def num(d):
        return f"{d:.2f}"

    estimated = sorted({c["part"] for c in costed if c["source"] == "estimate"})
    return dict(
        priced=sum(1 for c in costed if c["usd"] is not None),
        priced_cny=sum(1 for c in costed if c["cny"] is not None),
        lines=len(costed),
        date=sorted({p["date"] for c in costed for p in [prices.get(c["part"])] if p and p["date"]}),
        breaks=sorted({int(p["qty"]) for c in costed for p in [prices.get(c["part"])] if p and p["qty"].isdigit()}),
        estimated=estimated,
        planned=len(planned),
        boards={s: dict(name=d["name"], total=num(d["total"]), total_cny=num(d["total_cny"]), lines=d["lines"],
                        priced=d["priced"], priced_cny=d["priced_cny"],
                        placements=d["placements"], placements_priced=d["placements_priced"],
                        unpriced=d["unpriced"]) for s, d in per.items()},
        systems=[dict(name=s["name"], boards=s["boards"], total=num(s["total"]), total_cny=num(s["total_cny"]))
                 for s in systems(per)],
        items=[dict(board=c["board"], part=c["part"], qty=c["qty"], function=c["function"], cls=c["cls"],
                    usd=None if c["usd"] is None else f"{c['usd']:.4f}",
                    ext=None if c["ext"] is None else f"{c['ext']:.2f}",
                    cny=None if c["cny"] is None else f"{c['cny']:.4f}",
                    ext_cny=None if c["ext_cny"] is None else f"{c['ext_cny']:.2f}",
                    source=c["source"], note=c["note"]) for c in costed])
