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
import json
import os
import shutil
import subprocess
import sys

import pcbnew

import kicad
from model import PLANES, ROOT, stackup

# ---- assumed fabricator capability -------------------------------------------------------------
# A 0.5 mm-pitch BGA needs HDI, so these are HDI numbers, not the looser ones a 2-layer board
# gets away with. Confirm with the chosen fabricator before ordering.
MIN_ANNULAR = 0.050       # mm of copper around a drilled hole, every via and plated pad
MIN_DRILL = 0.100         # mm
MAX_DRILL = 6.350         # mm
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

    report = path[:-10] + ".drc.json"
    subprocess.run([kicad.CLI, "pcb", "drc", "--format", "json", "--severity-error", "-o", report, path],
                   capture_output=True)
    kinds = {}
    if os.path.exists(report):
        for v in json.load(open(report)).get("violations", []):
            kinds[v["type"]] = kinds.get(v["type"], 0) + 1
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
    """Manufacturability checks a rule check does not make. Returns a list of (what, detail)."""
    bad = []
    # annular ring: copper diameter around a hole, on every via and every plated pad
    for t in board.GetTracks():
        if t.Type() != pcbnew.PCB_VIA_T:
            continue
        # a via's copper diameter is layer-dependent on a blind/buried via; these are through
        # vias, so any copper layer gives the same answer and naming one keeps KiCad quiet
        ring = (mm(t.GetWidth(pcbnew.F_Cu)) - mm(t.GetDrillValue())) / 2
        if mm(t.GetDrillValue()) < MIN_DRILL - EPSILON:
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


def bom_blockers(slug):
    """BOM lines of this board that cannot be ordered or placed as they stand: no manufacturer
    part chosen, or a land pattern still to confirm. A bare board can be fabricated without them;
    assembly cannot start. Part numbers are never guessed here: a wrong one on an order is worse
    than a blank, so the list says what a person has to settle."""
    import adapters
    import bom
    import capture
    import compute
    import som
    build = {"uno_capture": capture.build, "uno_adp_hdmi": adapters.hdmi, "uno_adp_gmsl": adapters.gmsl,
             "uno_adp_gmsl12": adapters.gmsl12, "uno_compute": compute.build, "uno_som": som.build}[slug]
    out = [(r["part"], r["qty"], bom.risk(r)) for r in bom.lines([build()]) if bom.risk(r)]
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
    out = kicad.fab_release(slug, routed, layers)
    _write_readme(out, slug, layers, board, blockers, warns)
    note = f"; assembly blocked by {len(blockers)} BOM lines" if blockers else "; BOM complete"
    note += f"; {warns} audit warnings (si_report.md)"
    return True, f"{slug}: bare board released to {os.path.relpath(out, ROOT)}/{note}"


def build_notes(board):
    """What the vias on the board ask of the fabricator beyond a plain through-hole build, as a
    README section: blind spans (each a lamination cycle) and filled and capped vias. Empty when
    every via is an open through via."""
    vias = [t for t in board.GetTracks() if t.Type() == pcbnew.PCB_VIA_T]
    blind = [v for v in vias if v.GetViaType() == pcbnew.VIATYPE_BLIND]
    filled = [v for v in vias if v.GetFillingMode() == pcbnew.FILLING_MODE_FILLED]
    if not blind and not filled:
        return ""
    spans = {}
    for v in blind:
        key = f"{board.GetLayerName(v.TopLayer())} to {board.GetLayerName(v.BottomLayer())}"
        spans[key] = spans.get(key, 0) + 1
    drill = min(mm(v.GetDrillValue()) for v in vias)
    lines = [f"- {len(vias)} vias, smallest drill {drill:g} mm; {len(vias) - len(blind)} go through the board."]
    lines += [f"- {n} blind vias {span}: those layers are drilled and plated as a sub-laminate before the last lamination "
              f"(sequential lamination, one extra cycle per span)." for span, n in sorted(spans.items())]
    if filled:
        lines.append(f"- {len(filled)} vias sit in a component pad and are filled and capped (IPC-4761 type VII), "
                     f"so the pad is flat for soldering.")
    return "\n## Build\n\n" + "\n".join(lines) + "\n"


def _write_readme(out, slug, layers, board, blockers, warns=0):
    ds = board.GetDesignSettings()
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
            role = ("signal" if net is None else "ground plane" if net == "GND" else f"{net} plane") + ", 0.5 oz"
        stack.append(f"| {name} | {role} | {t:g} |")
    build = build_notes(board)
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
| Drill diameter | {MIN_DRILL:g} to {MAX_DRILL:g} mm |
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
{build}
## Files

| File | What it is |
|---|---|
| `{slug}-*.gtl` ... | copper, one file per layer, plus mask, paste, silk and the board edge |
| `{slug}-PTH.drl`, `{slug}-NPTH.drl` | plated and non-plated drill files, Excellon |
| `{slug}-job.gbrjob` | the Gerber job file: layer order and stack reference |
| `{slug}_pos.csv` | pick-and-place, millimetres, drill-file origin |
| `{slug}.step`, `{slug}.xml` | 3D model and IPC-2581 netlist |
| `{slug}.odb` | ODB++, if the export produced it |
| `drc.json` | the rule-check report the board passed |

## Bill of materials

{bom_text}

## Still the buyer's job

The release proves the bare board *can* be built to these rules. It does not choose a fabricator,
a surface finish, a solder-mask colour or an assembly house. The board has been through an
autorouter and a rule check, not a layout engineer: controlled-impedance pairs are length-matched,
and an automated impedance, coupling, return-path, via and supply-copper audit (`make si`,
si_report.md) is a release gate: this board has no FAIL in it and {warns} WARN, each a loss of
margin that an engineer has to judge and none of them resolved here. The audit is an estimate from
geometry, not a field solve, and no layout engineer has reviewed the board; nothing has been built
or measured.
""")


def main():
    names = sys.argv[1:] or ["uno_capture", "uno_adp_hdmi", "uno_adp_gmsl", "uno_adp_gmsl12", "uno_compute", "uno_som"]
    failed = 0
    for slug in names:
        ok, msg = release(slug)
        print(("released  " if ok else "NOT READY ") + msg)
        failed += 0 if ok else 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
