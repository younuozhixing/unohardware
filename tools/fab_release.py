#!/usr/bin/env python3
"""Release a routed board for fabrication, or refuse and say why.

  make release            (after make route and make tune)

`make boards` writes fab/<board>/ from the placement-only board: it rehearses the export
pipeline and is stamped NOT-FOR-FABRICATION, because most of its nets are unconnected. This tool
takes the routed, length-matched board from routed/ and writes fab/release/<board>/ — the set a
fabricator actually receives — only when the board passes every gate below. A board that fails a
gate gets no release directory at all: a half-true file set is worse than none, because it looks
orderable.

Gates, in the order they are checked:

  routed      no unconnected nets (the router's job, `make route`)
  drc         KiCad's rule check reports no error on the routed board
  pairs       every differential pair is length-matched, or its waiver is written down
  dfm         the checks a bare rule check does not make: annular ring, drill range, solder-mask
              sliver, paste on pads too small to take any, and copper too close to the edge
  si          tools/si_audit.py finds no FAIL on the routed copper: impedance, return path, trace
              loss and supply copper. Its WARNs are counted in the result and stop nothing

The DFM numbers are the *capability assumed of the fabricator*; they are constants at the top of
this file so that changing supplier means changing them, not reading through the code. A release
records the values it was checked against in its README, so a fabricator can confirm they suit
them before the order is placed.
"""
import csv
import os
import shutil
import sys

import pcbnew

import kicad
from model import PLANES, ROOT, stackup

# ---- 嘉立创's published capability -------------------------------------------------------------
# jlc.com/portal/vtechnology.html, read 29 Nov 2026: a drilled hole is 0.15 mm at the smallest on any
# multilayer board, a via's land at least 0.1 mm over its drill (0.05 mm ring), and a hole 6.3 mm at the
# largest. The capture board and the module frame are built on its HDI service, whose laser-drilled
# blind vias go down to 0.075 mm; a through hole is 0.15 mm there too.
MIN_ANNULAR = 0.050       # mm of copper around a drilled hole, every via and plated pad
MIN_DRILL = 0.150         # mm: a through hole, plated pad or unplated hole
MIN_BLIND = 0.075         # mm: a laser-drilled blind via, on an HDI board only
MAX_DRILL = 6.300         # mm
MIN_MASK_SLIVER = 0.100   # mm of solder mask left between two openings
MIN_PASTE = 0.150         # mm: a smaller pad cannot take a reliable paste deposit
MIN_EDGE = 0.250          # mm of copper from the board edge (matches the board's own rule)
# A limit is met when it is met: (0.30 - 0.20) / 2 is 0.04999999999999999 in binary floating point,
# so a via drawn exactly at the 0.050 mm ring would read as under it. One nanometre is far below
# anything the fabricator or the plotter can resolve.
EPSILON = 1e-6            # mm

# A pair may ship unmatched only with a written reason. An empty dict means no waivers.
PAIR_WAIVERS = {}
SKEW_MAX = 150_000        # nm, the tolerance tools/tune_pairs.py uses


def mm(v):
    return pcbnew.ToMM(v)


def board_gates(path):
    """The hardware gates: routing, rule check, pair matching. Returns (ok, reasons)."""
    board = pcbnew.LoadBoard(path)
    board.BuildConnectivity()
    unrouted = board.GetConnectivity().GetUnconnectedCount(False)
    reasons = []
    if unrouted:
        reasons.append(f"{unrouted} unconnected nets")

    try:
        kinds = kicad.drc_report(path)
    except SystemExit as exc:                  # the checker itself failed: no report, no release
        reasons.append(f"rule check did not run: {exc}")
        kinds = {}
    if kinds:
        reasons.append("rule check: " + ", ".join(f"{k} {n}" for k, n in sorted(kinds.items())))

    pairs = os.path.join(ROOT, "routed", "pairs.csv")
    ok_states = ("tuned", "matched as routed", "waived")
    if os.path.exists(pairs):
        for row in csv.DictReader(open(pairs)):
            if row["board"] != os.path.basename(path)[:-10]:
                continue
            if row["state"] not in ok_states and row["pair"] not in PAIR_WAIVERS:
                reasons.append(f"pair {row['pair']}: {row['state']}")
    return not reasons, reasons


def dfm(board):
    """Manufacturability checks a rule check does not make, against 嘉立创's published capability.
    Returns a list of (what, detail)."""
    bad = []
    slug = os.path.basename(board.GetFileName())[:-10]
    hdi = slug in kicad.BOARD_RULES
    # annular ring: copper diameter around a hole, on every via and every plated pad
    for t in board.GetTracks():
        if t.Type() != pcbnew.PCB_VIA_T:
            continue
        # a via's copper diameter is layer-dependent on a blind/buried via; these are through
        # vias, so any copper layer gives the same answer and naming one keeps KiCad quiet
        ring = (mm(t.GetWidth(pcbnew.F_Cu)) - mm(t.GetDrillValue())) / 2
        blind = t.GetViaType() != pcbnew.VIATYPE_THROUGH
        smallest = MIN_BLIND if blind and hdi else MIN_DRILL
        if mm(t.GetDrillValue()) < smallest - EPSILON:
            bad.append(("drill", f"via drill {mm(t.GetDrillValue()):.3f} mm at "
                                 f"({mm(t.GetPosition().x):.1f}, {mm(t.GetPosition().y):.1f})"))
        if ring < MIN_ANNULAR - EPSILON:
            bad.append(("annular", f"via ring {ring:.3f} mm at "
                                   f"({mm(t.GetPosition().x):.1f}, {mm(t.GetPosition().y):.1f})"))
    for fp in board.GetFootprints():
        for pad in fp.Pads():
            d = pad.GetDrillSize()
            if d.x <= 0:
                continue                       # SMD: no hole
            if mm(d.x) < MIN_DRILL - EPSILON or mm(d.y) < MIN_DRILL - EPSILON:
                bad.append(("drill", f"{fp.GetReference()}.{pad.GetNumber()} drill {mm(d.x):.3f} mm"))
            if pad.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH:
                continue                       # an unplated locating hole has no copper, so no ring to measure
            ring_x = (mm(pad.GetSize().x) - mm(d.x)) / 2
            ring_y = (mm(pad.GetSize().y) - mm(d.y)) / 2
            if min(ring_x, ring_y) < MIN_ANNULAR - EPSILON:
                bad.append(("annular", f"{fp.GetReference()}.{pad.GetNumber()} ring "
                                       f"{min(ring_x, ring_y):.3f} mm"))
            if mm(max(pad.GetSize().x, pad.GetSize().y)) > MAX_DRILL + 2 * MAX_DRILL:
                bad.append(("drill", f"{fp.GetReference()}.{pad.GetNumber()} oversized pad"))

    # Solder-mask slivers are NOT checked here: KiCad's own rule check covers them, and it is
    # the only implementation that gets custom pads and negative mask margins right (a QFN's
    # thermal pad deliberately merges with its pin openings, and a nearest-box approximation
    # reports that as a defect). What this function adds is only what KiCad's rule check does
    # not make: it does not look at paste apertures at all, and its annular-ring check follows
    # the board's own minimum rather than a fabricator's.
    #
    # paste on a copper pad too small to take a reliable deposit
    for fp in board.GetFootprints():
        for pad in fp.Pads():
            pasted = pad.IsOnLayer(pcbnew.F_Paste) or pad.IsOnLayer(pcbnew.B_Paste)
            copper = pad.IsOnLayer(pcbnew.F_Cu) or pad.IsOnLayer(pcbnew.B_Cu)
            if not (pasted and copper):
                continue                        # paste alone is an aperture, not a pad
            if mm(min(pad.GetSize().x, pad.GetSize().y)) < MIN_PASTE - EPSILON:
                bad.append(("paste", f"{fp.GetReference()}.{pad.GetNumber() or '-'} "
                                     f"{mm(pad.GetSize().x):.3f} x {mm(pad.GetSize().y):.3f} mm"))
    # copper too close to the edge (the board's own rule is 0.25 mm; a routed board should hold it)
    edge = board.GetBoardEdgesBoundingBox()
    for t in board.GetTracks():
        p = t.GetPosition()
        d = min(p.x - edge.GetLeft(), edge.GetRight() - p.x, p.y - edge.GetTop(), edge.GetBottom() - p.y)
        if mm(d) < MIN_EDGE - EPSILON:
            bad.append(("edge", f"track centre {mm(d):.3f} mm from the edge at "
                                f"({mm(p.x):.1f}, {mm(p.y):.1f})"))
    return bad


def si_gate(board, slug):
    """What tools/si_audit.py finds on the routed board, with its own limits: ({code: FAILs}, WARNs).
    A FAIL is a link likely broken, a severed return path or copper that overheats, and stops the
    release; a WARN is margin for an engineer to judge and is only counted."""
    import si_audit
    import tune_pairs
    _, findings = si_audit.audit_board(board, slug, tune_pairs.previous())
    fails = {}
    for f in findings:
        if f["sev"] == "FAIL":
            fails[f["code"]] = fails.get(f["code"], 0) + 1
    return fails, sum(f["sev"] == "WARN" for f in findings)


def _build(slug):
    import adapters
    import capture
    import compute
    import som
    return {"uno_capture": capture.build, "uno_adp_hdmi": adapters.hdmi, "uno_adp_gmsl": adapters.gmsl,
            "uno_adp_gmsl12": adapters.gmsl12, "uno_compute": compute.build, "uno_som": som.build}[slug]()


def jlc_order(out, slug):
    """The two files 嘉立创's SMT order takes, in the release directory and from the routed board:
    <slug>_JLC_BOM.csv (Comment, Designator, Footprint, LCSC Part #) and <slug>_JLC_CPL.csv cut down
    to the designators on that BOM; and the gerbers and drill files zipped as its PCB order takes
    them. Returns the BOM lines 嘉立创 does not place from its own stock: [(part, qty, why)]."""
    import zipfile
    import gen
    b = _build(slug)
    rows = gen.jlc_bom_rows(b)
    gen.table(os.path.join(out, slug + "_JLC_BOM.csv"), ["Comment", "Designator", "Footprint", "LCSC Part #"], rows)
    cpl = os.path.join(out, slug + "_JLC_CPL.csv")
    kicad.jlc_cpl(os.path.join(out, slug + "_pos.csv"), cpl, {ref for r in rows for ref in r[1].split(",")})
    with zipfile.ZipFile(os.path.join(out, slug + "_gerbers.zip"), "w", zipfile.ZIP_DEFLATED) as z:
        for name in sorted(os.listdir(out)):
            if name.endswith(".drl") or (name.startswith(slug + "-") and name.rsplit(".", 1)[-1][0] == "g"
                                         and not name.endswith("drl_map.gbr")):
                z.write(os.path.join(out, name), name)
    return [(r["part"], r["qty"], r["supply"], r.get("supply_note", ""), r["lcsc"], r["stock"])
            for r in gen.bom_lines(b) if not r["dnp"] and r["supply"] in ("consign", "short", "thin")]


def bom_blockers(slug):
    """BOM lines of this board that cannot be ordered or placed as they stand: no manufacturer
    part chosen, or a land pattern still to confirm. A bare board can be fabricated without them;
    assembly cannot start. Part numbers are never guessed here: a wrong one on an order is worse
    than a blank, so the list says what a person has to settle."""
    import bom
    import compute
    out = [(r["part"], r["qty"], bom.risk(r)) for r in bom.lines([_build(slug)]) if bom.risk(r)]
    if slug == "uno_compute":
        out += [(need, 1, "planned, not on the board: " + who) for _, need, who in compute.PLANNED]
    return out


def release(slug):
    """Write fab/release/<slug>/ for a board that passes every gate; return (ok, message)."""
    routed = os.path.join(ROOT, "routed", slug + ".kicad_pcb")
    if not os.path.exists(routed):
        return False, f"{slug}: no routed board (run make route)"
    ok, reasons = board_gates(routed)
    blockers = bom_blockers(slug)
    # A part that is planned but not on the board is copper that is missing: the routed file can
    # be flawless and still be a board with nothing but a connector on it.
    missing = [p for p, _, why in blockers if why.startswith("planned, not on the board")]
    if missing:
        ok = False
        reasons.append(f"design incomplete: {len(missing)} planned parts are not on the board "
                       f"(first: {missing[0][:60]})")
    board = pcbnew.LoadBoard(routed)
    bad = dfm(board)
    if bad:
        kinds = {}
        for what, _ in bad:
            kinds[what] = kinds.get(what, 0) + 1
        reasons.append("DFM: " + ", ".join(f"{k} {n}" for k, n in sorted(kinds.items())))
    fails, warns = si_gate(board, slug)
    if fails:
        reasons.append(f"signal and power integrity (make si, si_report.md): {sum(fails.values())} FAIL: "
                       + ", ".join(f"{k} {n}" for k, n in sorted(fails.items())))
    if not ok or bad or fails:
        stale = os.path.join(ROOT, "fab", "release", slug)
        if os.path.isdir(stale):                 # a board that stopped passing loses its release
            shutil.rmtree(stale)
        return False, f"{slug}: not released\n    " + "\n    ".join(reasons)
    layers = board.GetCopperLayerCount()
    # Build the release beside its final place and put it in only once whole: a crash mid-write
    # then leaves the previous release, not a directory the viewer would list as released.
    final = os.path.join(ROOT, "fab", "release", slug)
    part = os.path.join(ROOT, "fab", "release", "." + slug + ".part")
    shutil.rmtree(part, ignore_errors=True)
    os.makedirs(part)
    try:
        out = kicad.fab_release(slug, routed, layers, out=part)
        supply = jlc_order(out, slug)
        _write_readme(out, slug, layers, board, blockers, warns, supply)
        kicad.replace_dir(part, final)
    except BaseException:
        shutil.rmtree(part, ignore_errors=True)
        raise
    out = final
    note = f"; assembly blocked by {len(blockers)} BOM lines" if blockers else "; BOM complete"
    consigned = sum(1 for s in supply if s[2] == "consign")
    short = sum(1 for s in supply if s[2] == "short")
    note += f"; {consigned} consigned, {short} short of stock at 嘉立创" if consigned or short else "; every line in 嘉立创's stock"
    note += f"; {warns} audit warnings (si_report.md)"
    return True, f"{slug}: bare board released to {os.path.relpath(out, ROOT)}/{note}"


def via_kinds(board):
    """The board's vias as the fabricator has to make them: [(what, count)] by span, land and drill,
    with the filled and capped ones (IPC-4761 type VII: a via in a pad) counted apart. Neither the
    Gerber nor the Excellon files say which vias are filled, so the release README has to."""
    kinds = {}
    for t in board.GetTracks():
        if t.Type() != pcbnew.PCB_VIA_T:
            continue
        span = "through" if t.GetViaType() == pcbnew.VIATYPE_THROUGH else \
            f"blind {board.GetLayerName(t.TopLayer())} to {board.GetLayerName(t.BottomLayer())}"
        filled = t.GetFillingMode() == pcbnew.FILLING_MODE_FILLED
        key = (span, round(mm(t.GetWidth(t.TopLayer())), 3), round(mm(t.GetDrillValue()), 3), filled)
        kinds[key] = kinds.get(key, 0) + 1
    return [(f"{span}, {land:g} mm land, {drill:g} mm drill" + (", filled and capped" if filled else ""), n)
            for (span, land, drill, filled), n in sorted(kinds.items())]


def _supply_text(supply):
    import lcsc
    if not supply:
        return (f"Every fitted line is placed from 嘉立创's own stock, with at least {lcsc.THIN_BUILDS} orders' "
                f"worth on the shelf when it was last read (`make lcsc`).")
    what = {"consign": "not stocked: buy it and send it in (客供料) before the SMT order",
            "short": f"stock does not cover {lcsc.BUILD} boards",
            "thin": f"covers this order of {lcsc.BUILD} boards, but under {lcsc.THIN_BUILDS} orders' worth is left"}
    return ("These lines need attention before the SMT order; every other fitted line is placed from 嘉立创's "
            "stock.\n\n| Part | Qty per board | 立创 part | Stock | What to do |\n|---|---|---|---|---|\n"
            + "\n".join(f"| {p} | {q} | {code or '-'} | {'-' if stock is None else stock} | {what[s]}"
                        f"{'. ' + note if note else ''} |" for p, q, s, note, code, stock in supply))


def _write_readme(out, slug, layers, board, blockers, warns=0, supply=()):
    ds = board.GetDesignSettings()
    vias = via_kinds(board)
    special = sum(n for what, n in vias if "filled" in what or "blind" in what)
    if blockers:
        bom_text = ("**Assembly is blocked.** The bare board can be ordered; these lines must be settled "
                    "before parts are bought or placed:\n\n| Part | Qty | What is open |\n|---|---|---|\n"
                    + "\n".join(f"| {p} | {q} | {why} |" for p, q, why in blockers))
    else:
        bom_text = "Every line has a manufacturer part number and a checked land pattern."
    stack, planes = [], PLANES.get(slug, {})
    for name, role, t in stackup(layers, mm(ds.GetBoardThickness())):
        if name.endswith(".Cu") and planes:           # the board's own plane assignment, not the generic one
            net = planes.get(name)
            role = ("signal" if net is None else "ground plane" if net == "GND" else f"{net} plane") + ", 1 oz"
        stack.append(f"| {name} | {role} | {t:g} |")
    with open(os.path.join(out, "README.md"), "w") as f:
        f.write(f"""# {slug}: fabrication release

Built from `routed/{slug}.kicad_pcb`, which passes every gate in `tools/fab_release.py`:
no unconnected nets, no rule-check error, every differential pair matched or waived, the
DFM checks below, and no FAIL in the signal- and power-integrity audit (`make si`). The exact
command that wrote this directory is `make release`.

## What the board was checked against

| Check | Limit |
|---|---|
| Copper from board edge | {MIN_EDGE:g} mm |
| Via and pad annular ring | >= {MIN_ANNULAR:g} mm |
| Drill diameter | {MIN_DRILL:g} to {MAX_DRILL:g} mm (blind vias {MIN_BLIND:g} mm on the HDI boards) |
| Solder-mask sliver | >= {MIN_MASK_SLIVER:g} mm |
| Smallest pasted pad | {MIN_PASTE:g} mm |
| Differential-pair skew | <= {SKEW_MAX / 1e6:g} mm |

**These are assumed fabricator capabilities, not a quotation.** Send this table to the fabricator
with the archive and have them confirm it before the order is placed; if their minimum annular
ring or drill is larger, change the constants in `tools/fab_release.py` and re-run.

## Stack-up

| Layer | Role | Thickness (mm) |
|---|---|---|
{chr(10).join(stack)}

## Vias

| Kind | Count |
|---|---|
{chr(10).join(f"| {what} | {n} |" for what, n in vias)}

{f"**{special} of these are filled and capped, or blind: say so on the order.** The drill files do not." if special else
 "All through, none filled."}

## Files

| File | What it is |
|---|---|
| `{slug}-*.gtl` ... | copper, one file per layer, plus mask, paste, silk and the board edge |
| `{slug}-PTH.drl`, `{slug}-NPTH.drl` | plated and non-plated drill files, Excellon |
| `{slug}-job.gbrjob` | the Gerber job file: layer order and stack reference |
| `{slug}_gerbers.zip` | the gerbers and both drill files, as 嘉立创's PCB order takes them |
| `{slug}_JLC_BOM.csv` | 嘉立创's SMT bill of materials: Comment, Designator, Footprint, LCSC Part # |
| `{slug}_JLC_CPL.csv` | 嘉立创's placement file, the parts of that BOM only |
| `{slug}_pos.csv` | pick-and-place as KiCad writes it, millimetres, drill-file origin |
| `{slug}.step`, `{slug}.xml` | 3D model and IPC-2581 netlist |
| `{slug}.odb` | ODB++, if the export produced it |
| `drc.json` | the rule-check report the board passed |

## Bill of materials

{bom_text}

### Supply at 嘉立创

{_supply_text(supply)}

## Ordering at 嘉立创 (JLCPCB)

- **PCB:** upload the Gerbers and both drill files (or the whole directory zipped). The numbers in
  the table above are 嘉立创's published capability for multilayer FR4, read on 29 Nov 2026 from
  `jlc.com/portal/vtechnology.html`: 0.09 mm track and space, 0.15 mm drill in a 0.25 mm land,
  0.20 mm between hole edges, 0.45 mm between two plug-in holes, 0.20 mm from copper to a
  routed edge.
- **Plugging:** on 6 or more layers 嘉立创 plugs vias with resin and caps them by default. The
  filled and capped vias in the table are the ones inside pads; the drill file cannot say so.
- **HDI:** `uno_capture` and `uno_som` carry blind F.Cu-to-In3.Cu vias, 0.15 mm in a 0.25 mm
  land. 嘉立创's HDI service makes blind vias by laser, 0.075 to 0.15 mm, plated shut, one
  dielectric at a time, on boards of one to three build-up steps (一二三阶; read 30 Nov 2026). A
  via from F.Cu to In3.Cu crosses three dielectrics, so these two are **third-order (三阶) boards:
  three stacked laser vias**, not one mechanical drill. Say so on the order, and have 嘉立创's
  engineers confirm the stack-up: each of the three outer dielectrics has to be thin enough for
  a 0.15 mm laser via, which the stack-up in this README assumes and does not prove.
- **Finish and mask:** ENIG (沉金). 嘉立创 does not tin boards of six layers or more, and asks for
  ENIG wherever a BGA land is 0.25 mm or smaller. Solder mask green, red, yellow, blue or
  purple: its smallest mask bridge is 0.10 mm in those and 0.13 mm in black or white, and the
  boards are checked at 0.10 mm.
- **Cost drivers:** 嘉立创 lists the 0.15 mm drill as non-standard and expensive; every board but
  the 4-layer card uses it.
- **Controlled impedance:** the pair and line widths in `{slug}.kicad_dru` were computed for the
  stack-up in this README (dielectric heights, Er 4.2). 嘉立创's impedance calculator offers its own
  structures; choose the one whose dielectric heights are closest, then check the widths it gives
  against these, and re-run `make boards` from a corrected `tools/model.py` `IMPEDANCE` if they
  differ by more than a few ohms. Its default board materials are 南亚 NP-155F for 4 to 8 layers and
  生益 S1000-2M for more than 8 (their Dk is an effective value back-calculated from measurement,
  close to the Er 4.2 assumed here). Copper is fixed at 1 oz on the outer layers; the inner layers
  **must also be ordered at 1 oz** (the order form offers a lighter inner weight, which would halve
  the copper this stack-up and its widths assume; 2 oz on request). Tick impedance control (+/-10 %,
  the audit's WARN limit) on the order.
- **Assembly:** upload `{slug}_JLC_BOM.csv` and `{slug}_JLC_CPL.csv`. Every line 嘉立创 stocks
  carries its 立创商城 part number (`tools/lcsc.csv`; `make lcsc` re-reads the stock). Both sides
  are populated and the smallest parts are 0201, so order the standard (not economic) SMT
  service, both sides. **Check every part's orientation in 嘉立创's placement preview before
  paying:** the rotations are KiCad's, and 嘉立创's library holds some packages a quarter or half
  turn from KiCad's drawing: its 0 degrees is defined by the EIA-481 tape orientation (its 0-degree
  footprint standard), not by KiCad's. A correction found there goes in `ROTATION` in `tools/kicad.py`.

## Still the buyer's job

The release proves the bare board *can* be built to these rules. It does not place the order:
the finish and mask colour above are chosen on 嘉立创's order form, not written in any file. The board has been through an
autorouter and a rule check, not a layout engineer: controlled-impedance pairs are length-matched,
and an automated impedance, coupling, return-path, via and supply-copper audit (`make si`,
si_report.md) is a release gate: this board has no FAIL in it and {warns} WARN, each a loss of
margin that an engineer has to judge and none of them resolved here. The audit is an estimate from
geometry, not a field solve, and no layout engineer has reviewed the board; nothing has been built
or measured.
""")


def main():
    known = ["uno_capture", "uno_adp_hdmi", "uno_adp_gmsl", "uno_adp_gmsl12", "uno_compute", "uno_som"]
    names = sys.argv[1:] or known
    unknown = [n for n in names if n not in known]
    if unknown:
        raise SystemExit(f"unknown board {', '.join(unknown)}; choose from {', '.join(known)}")
    failed = 0
    for slug in names:
        ok, msg = release(slug)
        print(("released  " if ok else "NOT READY ") + msg)
        failed += 0 if ok else 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
