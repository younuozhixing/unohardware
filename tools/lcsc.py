#!/usr/bin/env python3
"""嘉立创 (JLCPCB) parts library: which part number each BOM line is ordered as, and whether it is there.

  make lcsc               (re-reads stock and library type for every line; needs the network)

tools/lcsc.csv is the one table: a BOM part string (the `part` column of every _bom.csv) to the
manufacturer part bought for it, its 立创商城 C-number, the library it is in (Basic or Extended), the
stock on the day it was read, and how it reaches the assembly line:

  stock      嘉立创 places it from its own stock
  consign    嘉立创 does not stock it: it is bought elsewhere and sent in (客供料), or pre-ordered
             through 嘉立创's own parts purchasing, before the SMT order is placed

tools/gen.py reads it for every BOM it writes, so a line with no row here fails the build, and
`make lcsc` rewrites the stock columns from 嘉立创's parts search. A part number is never taken
from a search result: the C-number in the table is looked up, and a row whose C-number the search
does not return is reported, not replaced.
"""
import csv
import datetime
import io
import json
import os
import subprocess
import sys
import time

from model import atomic_write, err

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TABLE = os.path.join(ROOT, "tools", "lcsc.csv")
FIELDS = ["part", "mpn", "lcsc", "library", "stock", "date", "supply", "note"]
SEARCH = "https://jlcpcb.com/api/overseas-pcb-order/v1/shoppingCart/smtGood/selectSmtComponentList"
LIBRARY = {"base": "Basic", "expand": "Extended"}
# Boards in one order: 嘉立创 makes five bare boards at the least, and assembles two or all of them.
BUILD = 5
# Stock under this many builds' worth is called thin: enough for the order, not for the next one.
THIN_BUILDS = 20


def load():
    """{BOM part string: row}. Stock is an int, or None where the part is not in the library."""
    with open(TABLE, newline="") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        try:
            r["stock"] = int(r["stock"]) if r["stock"] else None
        except ValueError:
            err(f"lcsc.csv: stock '{r['stock']}' of {r.get('part', '?')} is not a whole number")
            r["stock"] = None
    return {r["part"]: r for r in rows}


def state(row, qty):
    """How a fitted BOM line of `qty` per board stands for an order of BUILD boards:
    'stock', 'thin' (covers this order, under THIN_BUILDS builds), 'short' (does not cover this
    order) or 'consign' (not placed from 嘉立创's stock at all)."""
    if row["supply"] == "consign":
        return "consign"
    stock = row["stock"] or 0
    if stock < qty * BUILD:
        return "short"
    return "thin" if stock < qty * BUILD * THIN_BUILDS else "stock"


def lookup(code):
    """The library's record for one C-number, or None if the library has none.

    Through curl, with retries: about one connection in three to this host is reset from here, and
    Python's own client is reset far more often than curl is."""
    body = json.dumps({"keyword": code, "currentPage": 1, "pageSize": 10})
    for attempt in range(10):
        run = subprocess.run(["curl", "-s", "-m", "25", "-X", "POST", SEARCH, "-H", "Content-Type: application/json",
                              "-H", "User-Agent: Mozilla/5.0", "-d", body], capture_output=True, text=True)
        try:
            data = json.loads(run.stdout)
            break
        except ValueError:
            time.sleep(1.5 + attempt)
    else:
        raise OSError("no answer from 嘉立创's parts search in 10 tries")
    for c in (data.get("data") or {}).get("componentPageInfo", {}).get("list") or []:
        if c.get("componentCode") == code:
            return c
    return None


def refresh():
    """Re-read stock and library type of every row with a C-number, and rewrite the table."""
    with open(TABLE, newline="") as f:
        rows = list(csv.DictReader(f))
    today = datetime.date.today().isoformat()
    done, problems, failed = {}, [], []
    for r in rows:
        code = r["lcsc"]
        if not code or (r["date"] == today and "--all" not in sys.argv):
            continue                                  # read today already: a re-run takes up where it stopped
        if code not in done:
            try:
                done[code] = lookup(code)
            except Exception as e:                    # the network, not the part: the row keeps its old numbers
                failed.append(f"{code}: {e}")
                continue
            time.sleep(1.2)
        c = done[code]
        if c is None:
            problems.append(f"{r['part']}: {code} is not in the library any more")
            continue
        r["stock"] = str(c.get("stockCount") or 0)
        r["library"] = LIBRARY.get(c.get("componentLibraryType"), c.get("componentLibraryType") or "")
        r["date"] = today
        plain = lambda t: "".join(ch for ch in t.upper() if ch.isalnum())     # Molex is listed without its hyphen
        listed = plain(c.get("componentModelEn") or "")
        want = plain(r["mpn"].split(" ", 1)[-1])
        if listed and want not in listed and listed not in want:
            problems.append(f"{r['part']}: {code} is listed as {c.get('componentModelEn')}, the table says {r['mpn']}")
    buf = io.StringIO()
    w = csv.DictWriter(buf, FIELDS, lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    atomic_write(TABLE, buf.getvalue())
    for p in problems:
        print("CHECK " + p)
    for p in failed:
        print("NOT READ " + p, file=sys.stderr)
    print(f"{len(done)} part numbers read, {len(problems)} to check, {len(failed)} not read (run again)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(refresh())
