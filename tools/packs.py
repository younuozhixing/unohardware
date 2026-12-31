#!/usr/bin/env python3
"""Write the order pack's manifest, checksums and complete jialichuang.zip handoff.

Every file the buyer sends to 嘉立创 is listed with its size and SHA-256, so an upload can be checked
against what the release wrote. Fails if a board folder lacks one of its four current files, or if the
manual beside them is missing: a line left out of the manifest is a gap the buyer cannot see.
"""
import csv
import datetime
import hashlib
import os
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACK = os.path.join(ROOT, "jialichuang")
BOARDS = ["uno_capture", "uno_compute", "uno_som", "uno_adp_hdmi", "uno_adp_gmsl", "uno_adp_gmsl12"]
FILES = ["_gerbers.zip", "_JLC_BOM.csv", "_JLC_CPL.csv", "_工艺说明.md"]
MAX_STOCK_AGE_DAYS = 14


def check_stock_freshness():
    """Do not sign an SMT handoff with a stale or missing LCSC stock snapshot."""
    table = os.path.join(os.path.dirname(__file__), "lcsc.csv")
    with open(table, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    today = datetime.date.today()
    stale = []
    for row in rows:
        if row["supply"] == "consign":
            continue
        if not row["date"]:
            stale.append(f"{row['part']}: no stock date")
            continue
        try:
            age = (today - datetime.date.fromisoformat(row["date"])).days
        except ValueError:
            stale.append(f"{row['part']}: invalid stock date {row['date']}")
            continue
        if age > MAX_STOCK_AGE_DAYS:
            stale.append(f"{row['part']}: {age} days old")
    if stale and os.environ.get("ALLOW_STALE_STOCK") != "1":
        raise SystemExit("packs: LCSC stock snapshot is stale; run `make lcsc` before making a handoff\n  "
                         + "\n  ".join(stale[:8])
                         + (f"\n  ... {len(stale) - 8} more" if len(stale) > 8 else ""))


def pack_files():
    out = []
    for slug in BOARDS:
        for ext in FILES:
            path = os.path.join(PACK, slug, slug + ext)
            if not os.path.exists(path):
                raise SystemExit(f"packs: {slug} has no {slug + ext}")
            out.append((slug, os.path.relpath(path, PACK)))
    for board, name in (("manual", "用户手册.md"), ("manual", "用户手册.pdf"), ("release", "发布说明.md")):
        if not os.path.exists(os.path.join(PACK, name)):
            raise SystemExit(f"packs: the order pack has no {name}")
        out.append((board, name))
    return out


def main():
    check_stock_freshness()
    rows = []
    for board, rel in pack_files():
        with open(os.path.join(PACK, rel), "rb") as f:
            blob = f.read()
        rows.append(dict(board=board, path=rel, bytes=len(blob), sha256=hashlib.sha256(blob).hexdigest()))
    # Written aside and renamed into place: a full disk or a stopped run must not leave the buyer a
    # half-written manifest that looks complete.
    manifest, sums = os.path.join(PACK, "MANIFEST.csv"), os.path.join(PACK, "SHA256SUMS")
    with open(manifest + ".tmp", "w", newline="", encoding="utf-8") as f:
        # Keep generated handoff metadata LF-only so Git and Unix tooling do not
        # mistake the CSV record terminator for trailing whitespace.
        w = csv.DictWriter(f, fieldnames=["board", "path", "bytes", "sha256"], lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    with open(sums + ".tmp", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(f"{r['sha256']}  {r['path']}\n")
    os.replace(manifest + ".tmp", manifest)
    os.replace(sums + ".tmp", sums)
    # Rebuild from the allowlist: never append to an old archive or include desktop metadata.
    archive = PACK + ".zip"
    with zipfile.ZipFile(archive + ".tmp", "w", compression=zipfile.ZIP_DEFLATED) as z:
        for name in [r["path"] for r in rows] + ["MANIFEST.csv", "SHA256SUMS", "logo.png"]:
            z.write(os.path.join(PACK, name), "jialichuang/" + name)
    os.replace(archive + ".tmp", archive)
    print(f"manifest: {len(rows)} files, {sum(r['bytes'] for r in rows) / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
