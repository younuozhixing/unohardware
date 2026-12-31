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
import datetime
import hashlib
import json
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
# 嘉立创's small-via rule (feedback on the first order, 28 Dec 2026): a via whose hole is under 0.3 mm
# and whose land is 0.4 mm or less is hard to drill. The order must take the 0.15/(0.25/0.3) mm via
# option, a TG155 laminate and the four-wire low-resistance via test (surcharged); the alternative
# they offer is a via hole of at least 0.3 mm in a land of 0.4 mm. The DF40 links (0.4 mm pitch,
# in-pad vias of 0.25-0.28 mm land) cannot take the larger via, so the option is the one to order.
SMALL_VIA_DRILL = 0.300   # mm: through-hole drill under this ...
SMALL_VIA_LAND = 0.400    # ... with a land at or below this is 嘉立创's small-via class
MIN_BLIND = 0.075         # mm: 嘉立创 HDI laser drill floor; board-specific sizes are checked below
MAX_MICROVIA_ASPECT = 0.8  # design target, subject to CAM confirmation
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
        kinds = kicad.drc_report(path, release=True)
    except SystemExit as exc:                  # the checker itself failed: no report, no release
        reasons.append(f"rule check did not run: {exc}")
        kinds = {}
    if kinds:
        reasons.append("rule check: " + ", ".join(f"{k} {n}" for k, n in sorted(kinds.items())))

    import tune_pairs
    slug = os.path.basename(path)[:-10]
    if slug in kicad.BOARD_RULES:
        dru = path[:-10] + ".kicad_dru"
        try:
            with open(dru, encoding="utf-8", errors="replace") as f:
                dru_text = f.read()
        except OSError:
            dru_text = ""
        if kicad.PAD_TRACK not in dru_text:
            reasons.append("missing HDI pad-to-track rule")
    for name, skew in tune_pairs.skews(board).items():
        if skew > SKEW_MAX and not PAIR_WAIVERS.get(name):
            reasons.append(f"pair {name}: measured {skew / 1e6:.6f} mm")
    reasons += pair_reasons(path)
    return not reasons, reasons


def pair_reasons(path):
    """Reasons from routed/pairs.csv for this board: a pair that is neither tuned nor matched as
    routed without a waiver. A row with no state or no pair name is reported, not accepted."""
    pairs = os.path.join(ROOT, "routed", "pairs.csv")
    ok_states = ("tuned", "matched as routed")
    reasons = []
    if os.path.exists(pairs):
        with open(pairs, newline="", encoding="utf-8") as f:
            pair_rows = list(csv.DictReader(f))
        for row in pair_rows:
            if (row.get("board") or "") != os.path.basename(path)[:-10]:
                continue
            state, pair = row.get("state") or "", row.get("pair") or ""
            if not pair:
                reasons.append(f"pair (no name): {state or 'no state'}")
            elif state not in ok_states and not PAIR_WAIVERS.get(pair):
                reasons.append(f"pair {pair}: {state or 'no state'}")
    return reasons


def mask_webs(board):
    """Mask dams between distinct openings. Some pins use multiple overlapping pads."""
    for layer in (pcbnew.F_Mask, pcbnew.B_Mask):
        pads = []
        for fp in board.GetFootprints():
            for pad in fp.Pads():
                if pad.IsOnLayer(layer):
                    shape = pad.GetEffectiveShape(layer)
                    box = shape.BBox()
                    expansion = pad.GetSolderMaskExpansion(layer)
                    name = f"{fp.GetReference()}.{pad.GetNumber()}"
                    pads.append((box.GetLeft() - expansion, box.GetRight() + expansion, shape, expansion, name))
        pads.sort(key=lambda t: t[0])
        for i, (_, right, shape, margin, name) in enumerate(pads):
            for left, _, other, extra, ref in pads[i + 1:]:
                if left - right >= pcbnew.FromMM(MIN_MASK_SLIVER):
                    break
                gap = mm(shape.GetClearance(other) - margin - extra)
                if gap < MIN_MASK_SLIVER - EPSILON and not (gap <= 0 and name == ref and not name.endswith(".")):
                    yield ("mask", f"{name} to {ref}: {gap:.4f} mm")


def dfm(board):
    """Manufacturability checks a rule check does not make, against 嘉立创's published capability.
    Returns a list of (what, detail)."""
    from jlc_finish import exposed_drills
    bad = list(mask_webs(board))
    for via in exposed_drills(board):
        bad.append(("via_in_pad", f"uncapped or unfilled drill at {mm(via.GetPosition())} mm"))
    slug = os.path.basename(board.GetFileName())[:-10]
    hdi = slug in kicad.BOARD_RULES
    # annular ring: copper diameter around a hole, on every via and every plated pad
    for t in board.GetTracks():
        if t.Type() != pcbnew.PCB_VIA_T:
            continue
        land = min(mm(t.GetWidth(layer)) for layer in t.GetLayerSet().CuStack())
        ring = (land - mm(t.GetDrillValue())) / 2
        blind = t.GetViaType() != pcbnew.VIATYPE_THROUGH
        if blind and not hdi:
            bad.append(("microvia", "laser or buried drill on a standard multilayer order"))
        smallest = MIN_BLIND if blind and hdi else MIN_DRILL
        if blind and hdi:
            if t.GetViaType() != pcbnew.VIATYPE_MICROVIA:
                bad.append(("microvia", f"blind span is not split into one laser microvia per dielectric at "
                                        f"({mm(t.GetPosition().x):.1f}, {mm(t.GetPosition().y):.1f})"))
            if abs(mm(t.GetDrillValue()) - kicad.LASER_DRILL[slug]) > EPSILON:
                bad.append(("microvia", f"laser drill {mm(t.GetDrillValue()):.3f} mm does not match order"))
            if land < 0.250 - EPSILON:
                bad.append(("microvia", f"laser land {land:.3f} mm below 0.250 mm"))
            if t.GetFillingMode() != pcbnew.FILLING_MODE_FILLED or t.GetCappingMode() != pcbnew.CAPPING_MODE_CAPPED:
                bad.append(("microvia", "laser via must be filled and capped"))
            span = list(t.GetLayerSet().CuStack())
            if len(span) != 2:
                bad.append(("microvia", "laser shot spans more than one dielectric"))
        if mm(t.GetDrillValue()) < smallest - EPSILON or mm(t.GetDrillValue()) > MAX_DRILL + EPSILON:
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
            if mm(min(d.x, d.y)) < MIN_DRILL - EPSILON or mm(max(d.x, d.y)) > MAX_DRILL + EPSILON:
                bad.append(("drill", f"{fp.GetReference()}.{pad.GetNumber()} drill {mm(d.x):.3f} mm"))
            if pad.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH:
                continue                       # an unplated locating hole has no copper, so no ring to measure
            ring_x = (mm(pad.GetSize().x) - mm(d.x)) / 2
            ring_y = (mm(pad.GetSize().y) - mm(d.y)) / 2
            if min(ring_x, ring_y) < MIN_ANNULAR - EPSILON:
                bad.append(("annular", f"{fp.GetReference()}.{pad.GetNumber()} ring "
                                       f"{min(ring_x, ring_y):.3f} mm"))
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


def excellon_hits(path, slug, span):
    """The (x, y, drill) hits of one Excellon drill file. A line that is not a tool or a hit, or a
    hit before any tool diameter, is a sentence naming the file and the line, not a traceback."""
    drills, actual, tool = {}, [], None
    with open(path) as stream:
        for line in stream:
            try:
                if line.startswith("T"):
                    tool, _, diameter = line.strip().partition("C")
                    if diameter:
                        drills[tool] = float(diameter)
                elif line.startswith("X"):
                    x, y = line[1:].split("Y")
                    actual.append((float(x), float(y), drills[tool]))
            except (ValueError, KeyError):
                raise ValueError(f"{slug}: unreadable drill line on {span}: {line.strip()[:60]!r}") from None
    return actual


def check_plot(out, board, slug):
    """Check the actual CAM layers, not just the pre-export design. KiCad's job size
    includes the outline pen; use the cut centreline for the order dimensions."""
    path = os.path.join(out, slug + "-job.gbrjob")
    with open(path) as stream:
        job = json.load(stream)
    shape = pcbnew.SHAPE_POLY_SET()
    if not board.GetBoardPolygonOutlines(shape, True) or shape.OutlineCount() != 1:
        raise ValueError(f"{slug}: expected one closed outline")
    edge = shape.Outline(0)
    points = [edge.CPoint(i) for i in range(edge.PointCount())]
    spec = job["GeneralSpecs"]
    spec["Size"] = {axis: round(mm(max(values) - min(values)), 4)
                    for axis, values in (("X", [p.x for p in points]), ("Y", [p.y for p in points]))}
    if spec["LayerNumber"] != board.GetCopperLayerCount() or spec["Finish"] != "ENIG":
        raise ValueError(f"{slug}: check layer count and finish")
    if slug in kicad.LASER_DRILL:
        # KiCad's job writer reads netclass clearance, ignoring the pad-specific rule.
        for rule in job["DesignRules"]:
            if rule["Layers"] == "Outer":
                rule["PadToTrack"] = 0.09
    for layer in job["FilesAttributes"]:
        if not os.path.getsize(os.path.join(out, layer["Path"])):
            raise ValueError(f"{slug}: empty plot {layer['Path']}")
    kicad.atomic_write(path, json.dumps(job, indent=2) + "\n")

    spans = ["PTH", "NPTH"]
    if slug in kicad.LASER_DRILL:
        spans += ["front-in1", "in1-in2", "in2-in3"]
    if {name for name in os.listdir(out) if name.endswith(".drl")} != {f"{slug}-{s}.drl" for s in spans}:
        raise ValueError(f"{slug}: missing or unexpected drill span")
    layers = list(board.GetEnabledLayers().CuStack())
    for i, span in enumerate(spans[2:]):
        expected = sorted((mm(v.GetPosition().x), -mm(v.GetPosition().y), mm(v.GetDrillValue()))
                          for v in board.GetTracks() if v.Type() == pcbnew.PCB_VIA_T
                          and (v.TopLayer(), v.BottomLayer()) == tuple(layers[i:i + 2]))
        actual = excellon_hits(os.path.join(out, f"{slug}-{span}.drl"), slug, span)
        # Metric Excellon coordinates are rounded to 1 um. Match both axes and diameter.
        if not expected or len(expected) != len(actual):
            raise ValueError(f"{slug}: wrong number of laser hits on {span}")
        for x, y, drill in expected:
            hit = next((a for a in actual if abs(a[0] - x) <= .000501 and abs(a[1] - y) <= .000501 and a[2] == drill), None)
            if hit is None:
                raise ValueError(f"{slug}: bad laser hit on {span}: {x}, {y}, {drill}")
            actual.remove(hit)


def jlc_order(out, slug):
    """The two files 嘉立创's SMT order takes, in the release directory and from the routed board:
    <slug>_JLC_BOM.csv (Comment, Designator, Footprint, LCSC Part #) and <slug>_JLC_CPL.csv cut down
    to the designators on that BOM; and the gerbers and drill files zipped as its PCB order takes
    them. Returns the BOM lines 嘉立创 does not place from its own stock: [(part, qty, why)]."""
    import zipfile
    import gen
    b = _build(slug)
    check_plot(out, pcbnew.LoadBoard(os.path.join(ROOT, "routed", slug + ".kicad_pcb")), slug)
    rows = gen.jlc_bom_rows(b)
    gen.table(os.path.join(out, slug + "_JLC_BOM.csv"), ["Comment", "Designator", "Footprint", "LCSC Part #"], rows)
    cpl = os.path.join(out, slug + "_JLC_CPL.csv")
    kicad.jlc_cpl(os.path.join(out, slug + "_pos.csv"), cpl, {ref for r in rows for ref in r[1].split(",")})
    with open(cpl, encoding="utf-8-sig") as stream:
        refs = [row["Designator"] for row in csv.DictReader(stream)]
    if len(set(refs)) != len(refs) or sorted(refs) != sorted(ref for r in rows for ref in r[1].split(",")):
        raise ValueError(f"{slug}: duplicate or mismatched SMT designators")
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
    if slug in ("uno_capture", "uno_som"):
        dielectrics = [t for name, _, t in stackup(layers, mm(board.GetDesignSettings().GetBoardThickness()), slug)
                       if not name.endswith(".Cu")]
        hdi = dielectrics[:3] + dielectrics[-3:]
        laser_drill = kicad.LASER_DRILL[slug]
        if any(t / laser_drill > MAX_MICROVIA_ASPECT + EPSILON for t in hdi):
            reasons.append("HDI build-up exceeds the design's laser aspect target")
            return False, f"{slug}: not released\n    " + "\n    ".join(reasons)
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
        _write_release_manifest(out, slug, routed, board, blockers, warns, supply)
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


def small_vias(board):
    """The through vias 嘉立创's CAM flags as hard small holes (feedback, 28 Dec 2026): drill under
    SMALL_VIA_DRILL and land at or below SMALL_VIA_LAND, as [(land, drill, count)]. Laser blind vias
    are not counted here: they belong to the HDI process the order is already on. A via with no
    land or no drill (a malformed item, not a drillable hole) is skipped rather than counted."""
    if board is None:
        return []
    hits = {}
    for t in board.GetTracks():
        if t.Type() != pcbnew.PCB_VIA_T or t.GetViaType() != pcbnew.VIATYPE_THROUGH:
            continue
        land, drill = round(mm(t.GetWidth(t.TopLayer())), 3), round(mm(t.GetDrillValue()), 3)
        if land <= 0 or drill <= 0:
            continue
        if drill < SMALL_VIA_DRILL - EPSILON and land <= SMALL_VIA_LAND + EPSILON:
            hits[(land, drill)] = hits.get((land, drill), 0) + 1
    return [(land, drill, n) for (land, drill), n in sorted(hits.items())]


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
    hdi = slug in kicad.LASER_DRILL
    small = small_vias(board)
    small_n = sum(n for _, _, n in small)
    profile = ("0.075 mm HDI (2.95 mil; confirm extreme process)" if hdi else "0.09 mm multilayer")
    process = ("三阶 HDI。L1–L2、L2–L3、L3–L4 分层激光钻孔，电镀填平，叠孔对位。"
               f"孔径 {kicad.LASER_DRILL[slug]:g} mm。内层文件标记 Buried 仍为激光孔，不可改为机械埋孔。"
               "各层孔数可不同，按各自钻带加工。请先确认叠层、极限线距、盘中孔与阻抗。"
               "**下单时板材类型必须选「HDI 盲埋孔板」（三阶 HDI），不能选 FR-4 普通板**（嘉立创审核反馈）。"
               if hdi else "普通多层通孔板，盘中孔树脂塞孔并电镀盖帽。请先确认叠层与阻抗。"
               "下单时板材类型选「FR-4 普通板」。"
               + (f"本板有 {small_n} 个过孔内径 < 0.3 mm、外径 ≤ 0.4 mm：嘉立创要求下单时选 0.15/(外径 0.25/0.3) mm"
                  " 过孔选项、板材选 TG155，并勾选「四线低阻过孔全测」（会加收费用）；"
                  "或把过孔改到 ≥ 0.3/0.4 mm 重新下单，但 0.4 mm 间距 DF40 连接器的盘中孔只能保持现尺寸。"
                  if small_n else ""))
    board_type = ("select **HDI blind/buried (HDI 盲埋孔板), third-order**. Leaving the order on the\n"
                  "  default FR-4 standard board type makes 嘉立创's CAM return it: the files carry blind/buried vias."
                  if hdi else "select **FR-4 standard multilayer (FR-4 普通板)**.")
    small_via = ("" if not small_n or hdi else
                 f"\n- **Small vias:** {small_n} through vias have a drill under {SMALL_VIA_DRILL:g} mm in a land of "
                 f"{SMALL_VIA_LAND:g} mm or less ({', '.join(f'{n} x {drill:g}/{land:g} mm' for land, drill, n in small)}"
                 " drill/land). 嘉立创's CAM\n"
                 "  requires the **0.15/(0.25/0.3) mm via option, a TG155 laminate and the four-wire low-resistance\n"
                 "  via test** for them, at extra cost (feedback, 28 Dec 2026). Re-ordering with 0.3/0.4 mm vias is\n"
                 "  not possible here: the 0.4 mm-pitch DF40 links take only the 0.25-0.28 mm in-pad via.")
    if blockers:
        bom_text = ("**Assembly is blocked.** The bare board can be ordered; these lines must be settled "
                    "before parts are bought or placed:\n\n| Part | Qty | What is open |\n|---|---|---|\n"
                    + "\n".join(f"| {p} | {q} | {why} |" for p, q, why in blockers))
    else:
        bom_text = "Every line has a manufacturer part number and a checked land pattern."
    stack, planes = [], PLANES.get(slug, {})
    for name, role, t in stackup(layers, mm(ds.GetBoardThickness()), slug):
        if name.endswith(".Cu") and planes:           # the board's own plane assignment, not the generic one
            net = planes.get(name)
            role = ("signal" if net is None else "ground plane" if net == "GND" else f"{net} plane") + ", 1 oz"
        stack.append(f"| {name} | {role} | {t:g} |")
    with open(os.path.join(out, "README.md"), "w") as f:
        f.write(f"""# {slug}: 工艺说明 / prototype CAM review

{layers} 层，{mm(ds.GetBoardThickness()):g} mm，内外层均 1 oz，沉金、绿油。{process}
本包供首件工程审核，非量产放行。未获嘉立创工程确认前请勿投产。

Built from `routed/{slug}.kicad_pcb`, which passes every gate in `tools/fab_release.py`:
no unconnected nets, no rule-check error, every differential pair matched or waived, the
DFM checks below, and no FAIL in the signal- and power-integrity audit (`make si`). The exact
command that wrote this directory is `make release`.

## What the board was checked against

| Check | Limit |
|---|---|
| Copper from board edge | {MIN_EDGE:g} mm |
| Track / space design floor | {profile} |
| Pad to track design floor | 0.09 mm; review gaps below 0.10 mm with CAM |
| Via and pad annular ring | >= {MIN_ANNULAR:g} mm |
| Drill diameter | {MIN_DRILL:g} to {MAX_DRILL:g} mm through; HDI laser {MIN_BLIND:g} to 0.125 mm |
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
| `{slug}-*.drl` | Excellon PTH, NPTH{" and front-in1, in1-in2, in2-in3 laser files" if hdi else ""} |
| `{slug}-job.gbrjob` | the Gerber job file: layer order and stack reference |
| `{slug}_gerbers.zip` | Gerbers and all drill files; keep the ZIP intact |
| `{slug}_JLC_BOM.csv` | 嘉立创's SMT bill of materials: Comment, Designator, Footprint, LCSC Part # |
| `{slug}_JLC_CPL.csv` | 嘉立创's placement file, the parts of that BOM only |
| `{slug}_pos.csv` | pick-and-place as KiCad writes it, millimetres, drill-file origin |
| `{slug}.step`, `{slug}.xml` | 3D model and IPC-2581 netlist |
| `{slug}.odb` | ODB++, if the export produced it |
| `drc.json` | the rule-check report the board passed |
| `release_manifest.json` | SHA-256 provenance binding this packet to the routed source |

## Bill of materials

{bom_text}

### Supply at 嘉立创

{_supply_text(supply)}

## Ordering at 嘉立创 (JLCPCB)

- **PCB:** upload only the board's Gerber ZIP. The table uses design assumptions based on
  [嘉立创's capability page](https://www.jlc.com/portal/vtechnology.html). Request approval for
  fine-pitch pad clearances and for the exact stack before committing to a build.
- **Board type (板材类型):** {board_type}{small_via}
- **Plugging:** on 6 or more layers 嘉立创 plugs vias with resin and caps them by default. The
  filled and capped vias in the table are the ones inside pads; the drill file cannot say so.
- **Finish and mask:** ENIG (沉金). 嘉立创 does not tin boards of six layers or more, and asks for
  ENIG wherever a BGA land is 0.25 mm or smaller. Solder mask green, red, yellow, blue or
  purple: its smallest mask bridge is 0.10 mm in those and 0.13 mm in black or white, and the
  boards are checked at 0.10 mm.
- **Cost drivers:** 嘉立创 lists the 0.15 mm drill as non-standard and expensive; every board uses
  it (the 4-layer card became 6 layers on 31 Dec 2026, with 0.2 mm drills as before).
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

This is a local design check, not factory acceptance or a purchase order:
the finish and mask colour above are chosen on 嘉立创's order form, not written in any file. The board has been through an
autorouter and a rule check, not a layout engineer: controlled-impedance pairs are length-matched,
and an automated impedance, coupling, return-path, via and supply-copper audit (`make si`,
si_report.md) is a release gate: this board has no FAIL in it and {warns} WARN, each a loss of
margin that an engineer has to judge and none of them resolved here. The audit is an estimate from
geometry, not a field solve, and no layout engineer has reviewed the board; nothing has been built
or measured.
""")


def _write_release_manifest(out, slug, routed, board, blockers, warns, supply):
    """Record the exact routed source and gate scope beside the fabrication files.

    The Gerber archive remains the buyer-facing upload. This JSON is provenance for the viewer and
    CI: if the routed board changes after release, the old packet is no longer treated as current.
    """
    with open(routed, "rb") as f:
        blob = f.read()
    manifest = {
        "schema": 1,
        "board": slug,
        "source": os.path.relpath(routed, ROOT),
        "source_sha256": hashlib.sha256(blob).hexdigest(),
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "scope": "bare_board_fabrication",
        "layer_count": board.GetCopperLayerCount(),
        "board_thickness_mm": mm(board.GetDesignSettings().GetBoardThickness()),
        "si_warn": warns,
        "bom_blockers": len(blockers),
        "supply_attention": len(supply),
        "assembly_ready": not blockers and not any(row[2] in ("consign", "short") for row in supply),
    }
    kicad.atomic_write(os.path.join(out, "release_manifest.json"), json.dumps(manifest, indent=2) + "\n")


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
