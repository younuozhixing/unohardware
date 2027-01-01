"""Write a Board (tools/model.py) as a KiCad project, then check and render it with kicad-cli."""
import csv
import io
import json
import os
import shutil
import subprocess
import tempfile

import pcbnew

from model import (CORNER, IMPEDANCE, PLANES, REVISION, ROOT, Stack, atomic_write, coupling_microstrip,
                   coupling_stripline, err, som_pads, stackup)


def _kicad():
    """Find kicad-cli and the footprint libraries: KICAD_CLI / KICAD_FOOTPRINTS, then PATH, then the macOS app."""
    app = os.environ.get("KICAD_APP", "/Applications/KiCad/KiCad.app/Contents")
    cli = os.environ.get("KICAD_CLI") or shutil.which("kicad-cli") or os.path.join(app, "MacOS", "kicad-cli")
    libs = os.environ.get("KICAD_FOOTPRINTS") or os.path.join(app, "SharedSupport", "footprints")
    if not os.path.exists(cli):
        raise SystemExit(f"kicad-cli not found ({cli}); set KICAD_CLI or install KiCad")
    if not os.path.isdir(libs):
        raise SystemExit(f"KiCad footprint libraries not found ({libs}); set KICAD_FOOTPRINTS")
    return cli, libs


CLI, LIBS = _kicad()


def _cli(args, timeout=1800):
    """kicad-cli with its own words when it fails: a broken board or an export with nothing to
    write is a sentence, not a traceback through subprocess. A hung call is stopped at `timeout`
    seconds, so a stuck export cannot wedge the pipeline."""
    try:
        done = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise SystemExit(f"kicad-cli {' '.join(args[1:3])} did not finish within {timeout} s")
    if done.returncode:
        lines = [line for line in ((done.stderr or "") + "\n" + (done.stdout or "")).splitlines() if line.strip()]
        raise SystemExit(f"kicad-cli {' '.join(args[1:3])} failed ({done.returncode}): "
                         + (" | ".join(lines[-3:]) if lines else "no message"))
    return done


def drc_report(path, release=False):
    """{violation type: count} from KiCad's rule check of a board; the report replaces the old one
    beside the board in a single rename. A checker that writes nothing stops the caller with a
    sentence: an old report must not stand in for a check that never ran, and a run stopped while
    it checks must not leave a truncated one."""
    report = path[:-10] + ".drc.json"
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "drc.json")
        flags = ["--severity-all", "--refill-zones"] if release else ["--severity-error"]
        _cli([CLI, "pcb", "drc", "--format", "json", *flags, "-o", out, path])
        if not os.path.exists(out):
            raise SystemExit(f"kicad-cli pcb drc wrote no report for {path}")
        with open(out, encoding="utf-8") as f:
            text = f.read()
    atomic_write(report, text)
    kinds = {}
    result = json.loads(text)
    for v in result["violations"] + (result["unconnected_items"] if release else []):
        kinds[v["type"]] = kinds.get(v["type"], 0) + 1
    return kinds


MM = pcbnew.FromMM
OX, OY = 100.0, 100.0                       # sheet position of the board's top-left corner
# minimum track / clearance / via / drill / hole-to-copper (mm), from 嘉立创's published capability
# (jlc.com/portal/vtechnology.html, read 29 Nov 2026): multilayer track and space 0.09 mm, smallest via
# 0.15 mm drill in a 0.25 mm land (the land at least 0.1 mm over the drill), plugged and capped vias
# 0.15 to 0.55 mm. The 0.10 mm drill the boards had is offered only to 1.0 mm thickness and cannot be
# plugged, so no board uses it. Hole-to-copper is the via's 0.05 mm ring plus the clearance.
# The default via is 0.28 mm, not the 0.25 mm minimum: the autorouter knows copper clearance and no
# hole spacing, and two 0.25 mm vias at 0.09 mm leave 0.19 mm between their drills, under 嘉立创's 0.2 mm.
RULES = {12: (0.09, 0.09, 0.28, 0.15, 0.14), 10: (0.09, 0.09, 0.28, 0.15, 0.14),
         8: (0.09, 0.09, 0.28, 0.15, 0.14), 6: (0.09, 0.09, 0.45, 0.2, 0.2),
         4: (0.09, 0.09, 0.45, 0.2, 0.2)}
THROUGH_DRILL = 0.15      # mm: the smallest hole 嘉立创 drills through, on any multilayer board
# The smallest via the rules allow. On the 8- and 10-layer boards it is the default via: 嘉立创 makes
# nothing smaller than 0.25 mm on a 0.15 mm drill. The 6-layer card keeps the 4-layer card's 0.45 mm
# via on a 0.20 mm drill (handoff, 31 Dec 2026: do not copy the 8-layer 0.15 mm drill before a quote).
VIA_MIN = {12: 0.25, 10: 0.25, 8: 0.25, 6: 0.30, 4: 0.30}
# The boards that keep the fine geometry, on 嘉立创's HDI service (read again 30 Nov 2026): 3/3 mil track
# and space as standard and 2.7/2.7 mil at the extreme, so the 0.075 mm here is 1.2 um under its standard
# 0.0762 mm and inside the extreme. The 0.15 drill here is mechanical only; third-order HDI
# laser operations are separate, filled, adjacent layer pairs (0.075 to 0.125 mm capability).
LASER_DRILL = {"uno_capture": 0.100, "uno_som": 0.125}
PAD_TRACK = """(rule "JLC pad to track"
  (condition "A.Type == 'Pad' && B.Type == 'Track'")
  (constraint clearance (min 0.09mm)))"""
HDI = (0.075, 0.075, 0.25, 0.15, 0.125)
# The module frame has no 0.5 mm array: its 0.6 mm BGA and 0.4 mm plugs take a 0.28 mm via on a 0.15 mm drill, so
# its through vias are ones 嘉立创 drills and the autorouter's drills keep 0.2 mm apart (0.28 + 0.075 - 0.15).
SOM = (0.075, 0.075, 0.28, 0.15, 0.125)
BOARD_RULES = {"uno_capture": HDI, "uno_som": SOM}
BOARD_VIA_MIN = {"uno_capture": 0.25, "uno_som": 0.25}


def rules(name, layers):
    """(track, clearance, via, drill, hole-to-copper) of one board: its own profile, else the layer count's."""
    return BOARD_RULES.get(name, RULES[layers])


def via_min(name, layers):
    return BOARD_VIA_MIN.get(name, VIA_MIN[layers])


# Drilled hole edge to drilled hole edge, mm: 嘉立创's minimum between two vias. It is an error, as is
# copper fill connected to nothing: KiCad's own default for both is a warning, and the release gate
# counts errors, so 80 pairs of holes under the old 0.25 mm went out unseen.
HOLE_TO_HOLE = 0.2
ERRORS = ("hole_to_hole", "isolated_copper")

CUTOUT_KEEP = 0.35                          # mm of board round an opening that carries no track and no via


def _pad(fp, name, x, y, w, h, shape, exposed=False):
    """A footprint pad. `exposed` leaves the paste layer off: an exposed thermal pad gets a stencil
    cut-out, not a full paste deposit, and KiCad's own QFN footprints do the same."""
    pad = pcbnew.PAD(fp)
    pad.SetNumber(name)
    pad.SetShape(shape)
    pad.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
    pad.SetSize(pcbnew.VECTOR2I(MM(w), MM(h)))
    layers = pcbnew.LSET()
    for layer in ((pcbnew.F_Cu, pcbnew.F_Mask) if exposed else (pcbnew.F_Cu, pcbnew.F_Mask, pcbnew.F_Paste)):
        layers.AddLayer(layer)
    pad.SetLayerSet(layers)
    pad.SetFPRelativePosition(pcbnew.VECTOR2I(MM(x), MM(y)))
    fp.Add(pad)


def _outline(fp, w, h):
    for layer in (pcbnew.F_CrtYd, pcbnew.F_Fab):
        s = pcbnew.PCB_SHAPE(fp)
        s.SetShape(pcbnew.SHAPE_T_RECT)
        s.SetStart(pcbnew.VECTOR2I(MM(-w / 2), MM(-h / 2)))
        s.SetEnd(pcbnew.VECTOR2I(MM(w / 2), MM(h / 2)))
        s.SetLayer(layer)
        s.SetWidth(MM(0.05))
        fp.Add(s)


def amd_csg324(board):
    """18 x 18 balls at 0.8 mm pitch, 0.40 mm NSMD lands, 15 x 15 mm body (CSG324).

    Rows A-V without I, O, Q, S; columns 1-18; ball A1 at the top left as seen from the top. The
    0.40 mm land and 0.5 mm ball are those of KiCad's BGA-324_15.0x15.0mm_Layout18x18_P0.8mm_
    Ball0.5mm_Pad0.4mm_NSMD footprint (UG475: CSG324 body 15 x 15 mm, pitch 0.8 mm, 0.5 mm ball); its
    17.05 mm courtyard is replaced by 15.5 mm so parts may stand 0.25 mm from the body."""
    fp = pcbnew.FOOTPRINT(board)
    for r, row in enumerate("ABCDEFGHJKLMNPRTUV"):
        for c in range(1, 19):
            _pad(fp, f"{row}{c}", (c - 9.5) * 0.8, (r - 8.5) * 0.8, 0.40, 0.40, pcbnew.PAD_SHAPE_CIRCLE)
    _outline(fp, 15.5, 15.5)
    return fp


def texas_dyy0014a(board):
    """TI DYY0014A land pattern: 14 x (1.05 x 0.3) pads, 0.5 mm pitch, rows 3 mm apart."""
    fp = pcbnew.FOOTPRINT(board)
    for i in range(7):
        _pad(fp, str(i + 1), -1.5, (i - 3) * 0.5, 1.05, 0.3, pcbnew.PAD_SHAPE_RECT)
        _pad(fp, str(14 - i), 1.5, (i - 3) * 0.5, 1.05, 0.3, pcbnew.PAD_SHAPE_RECT)
    _outline(fp, 4.55, 4.7)
    return fp


def adi_max96724(board):
    """ADI MAX96724 land pattern, drawing 90-100048 Rev C: 56 pads, 14 a side at 0.50 pitch,
    pad centres 8.00 x 8.00 apart (the pads straddle the 8 x 8 mm body edge), 0.80 radial x 0.30
    tangential, and a 4.80 mm exposed pad (package outline 21-100046: EP 4.70 nominal)."""
    fp = pcbnew.FOOTPRINT(board)
    half = 4.00                       # pad centres lie on the body edge
    n = 0
    for i in range(14):               # 1-14 down the left side
        n += 1
        _pad(fp, str(n), -half, -3.25 + i * 0.5, 0.80, 0.30, pcbnew.PAD_SHAPE_RECT)
    for i in range(14):               # 15-28 across the bottom, left to right
        n += 1
        _pad(fp, str(n), -3.25 + i * 0.5, half, 0.30, 0.80, pcbnew.PAD_SHAPE_RECT)
    for i in range(14):               # 29-42 up the right side
        n += 1
        _pad(fp, str(n), half, 3.25 - i * 0.5, 0.80, 0.30, pcbnew.PAD_SHAPE_RECT)
    for i in range(14):               # 43-56 across the top, right to left
        n += 1
        _pad(fp, str(n), 3.25 - i * 0.5, -half, 0.30, 0.80, pcbnew.PAD_SHAPE_RECT)
    _pad(fp, "57", 0, 0, 4.80, 4.80, pcbnew.PAD_SHAPE_RECT, exposed=True)
    # stencil, by ADI's QFN assembly guideline (50 to 80 % coverage, several openings): 3 x 3 windows
    # of 1.20 mm on a 0.30 mm web, 0.30 mm inside the pad edge, 56 % of the pad
    _paste_windows(fp, 4.80, 3, 3, 1.20, 0.30)
    _outline(fp, 8.4, 8.4)
    return fp


def adi_max20087(board):
    """ADI MAX20087 land pattern, drawing 90-0409 Rev E: 20 pads, 5 a side at 0.50 pitch, rows
    3.85 apart, 0.60 radial x 0.30 tangential, and a 2.85 mm exposed pad."""
    fp = pcbnew.FOOTPRINT(board)
    half = 1.925
    n = 0
    for i in range(5):                # 1-5 down the left side
        n += 1
        _pad(fp, str(n), -half, -1.0 + i * 0.5, 0.60, 0.30, pcbnew.PAD_SHAPE_RECT)
    for i in range(5):                # 6-10 across the bottom
        n += 1
        _pad(fp, str(n), -1.0 + i * 0.5, half, 0.30, 0.60, pcbnew.PAD_SHAPE_RECT)
    for i in range(5):                # 11-15 up the right side
        n += 1
        _pad(fp, str(n), half, 1.0 - i * 0.5, 0.60, 0.30, pcbnew.PAD_SHAPE_RECT)
    for i in range(5):                # 16-20 across the top, right to left
        n += 1
        _pad(fp, str(n), 1.0 - i * 0.5, -half, 0.30, 0.60, pcbnew.PAD_SHAPE_RECT)
    _pad(fp, "21", 0, 0, 2.85, 2.85, pcbnew.PAD_SHAPE_RECT, exposed=True)
    # stencil, as U1: 2 x 2 windows of 1.05 mm on a 0.25 mm web, 0.25 mm inside the pad edge, 54 %
    _paste_windows(fp, 2.85, 2, 2, 1.05, 0.25)
    _outline(fp, 4.4, 4.4)
    return fp


def st_ufdfpn8(board):
    """ST UFDFPN8 (2 x 3 mm) land pattern, data sheet DS9398 Rev 8 Figure 20: eight 0.30 x 0.60 pads
    at 0.50 pitch, the two rows centred 1.40 mm either side of the centre line, and a 1.60 mm centre
    pad. The figure is not drawn to scale; 1.40 is read as centre line to pad centre, which puts
    the pad from 1.10 to 1.70 mm around a terminal that ends at 1.50 mm (Table 20: E 3.0, L 0.3-0.5).
    The centre pad carries no paste: ST allows it tied to VSS or left unsoldered."""
    fp = pcbnew.FOOTPRINT(board)
    for i in range(4):
        _pad(fp, str(i + 1), -1.40, -0.75 + i * 0.5, 0.60, 0.30, pcbnew.PAD_SHAPE_RECT)
        _pad(fp, str(8 - i), 1.40, -0.75 + i * 0.5, 0.60, 0.30, pcbnew.PAD_SHAPE_RECT)
    _pad(fp, "9", 0, 0, 1.60, 1.60, pcbnew.PAD_SHAPE_RECT, exposed=True)
    _outline(fp, 3.9, 2.5)
    return fp


def bosch_bmp581(board):
    """Bosch BMP581 land pattern, data sheet BST-BMP581-DS004 Figure 32 and section 8.2: ten lands
    on a 1.525 mm frame at 0.5 mm pitch (three, two, three, two), each the package pad plus 25 um
    a side: 0.325 mm across the frame by 0.30 mm along it, which leaves the 0.20 mm between lands
    that Bosch asks for. Pad numbers and positions are those of the frame the board already used."""
    fp = pcbnew.FOOTPRINT(board)
    f = 0.7625
    for n, (x, y) in enumerate(((-f, -0.25), (-f, 0.25), (-0.5, f), (0, f), (0.5, f),
                                (f, 0.25), (f, -0.25), (0.5, -f), (0, -f), (-0.5, -f)), 1):
        side = abs(x) == f
        _pad(fp, str(n), x, y, 0.325 if side else 0.30, 0.30 if side else 0.325, pcbnew.PAD_SHAPE_RECT)
    _outline(fp, 2.5, 2.5)
    return fp


def bourns_srp3012ta(board):
    """Bourns SRP3012TA land pattern, data sheet "Recommended Layout": two 1.10 x 1.45 mm pads whose
    outer edges span 4.10 mm, so their centres are 3.00 mm apart and 1.90 mm of bare board is
    between them. Body 3.5 x 3.2 x 1.2 mm."""
    fp = pcbnew.FOOTPRINT(board)
    _pad(fp, "1", -1.50, 0, 1.10, 1.45, pcbnew.PAD_SHAPE_RECT)
    _pad(fp, "2", 1.50, 0, 1.10, 1.45, pcbnew.PAD_SHAPE_RECT)
    _outline(fp, 4.1, 3.6)
    return fp


def tdk_spm3012t(board):
    """TDK SPM3012T land pattern, data sheet SPM3012-LR sheet 3 "Recommended Land Pattern": two
    1.10 x 1.80 mm pads at 2.60 mm centres (1.50 mm of bare board between them, 3.70 over both).
    Body 3.2 x 3.0 x 1.2 mm."""
    fp = pcbnew.FOOTPRINT(board)
    _pad(fp, "1", -1.30, 0, 1.10, 1.80, pcbnew.PAD_SHAPE_RECT)
    _pad(fp, "2", 1.30, 0, 1.10, 1.80, pcbnew.PAD_SHAPE_RECT)
    _outline(fp, 4.2, 2.3)
    return fp


def coilcraft_xgl6030(board):
    """Coilcraft XGL6030 land pattern, Doc 1635-1 (XGL6030, rev 02/19/26) recommended land: two
    4.04 x 5.50 mm pads with 1.43 mm between them, centres at +/-2.735 mm. Body 6.5 x 6.7 x 3.1 mm.
    Courtyard: the pads plus 0.25 mm."""
    fp = pcbnew.FOOTPRINT(board)
    _pad(fp, "1", -2.735, 0, 4.04, 5.50, pcbnew.PAD_SHAPE_RECT)
    _pad(fp, "2", 2.735, 0, 4.04, 5.50, pcbnew.PAD_SHAPE_RECT)
    _outline(fp, 10.0, 6.0)
    return fp


def _box(fp, x0, y0, x1, y1, layers=(pcbnew.F_CrtYd, pcbnew.F_Fab)):
    """A rectangle that need not be centred on the footprint's origin."""
    for layer in layers:
        s = pcbnew.PCB_SHAPE(fp)
        s.SetShape(pcbnew.SHAPE_T_RECT)
        s.SetStart(pcbnew.VECTOR2I(MM(x0), MM(y0)))
        s.SetEnd(pcbnew.VECTOR2I(MM(x1), MM(y1)))
        s.SetLayer(layer)
        s.SetWidth(MM(0.05))
        fp.Add(s)


def _paste(fp, x, y, w, h):
    """A stencil aperture that is not the copper under it (an exposed pad printed in windows)."""
    pad = pcbnew.PAD(fp)
    pad.SetNumber("")
    pad.SetShape(pcbnew.PAD_SHAPE_RECT)
    pad.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
    pad.SetSize(pcbnew.VECTOR2I(MM(w), MM(h)))
    layers = pcbnew.LSET()
    layers.AddLayer(pcbnew.F_Paste)
    pad.SetLayerSet(layers)
    pad.SetFPRelativePosition(pcbnew.VECTOR2I(MM(x), MM(y)))
    fp.Add(pad)


def _paste_windows(fp, pad, cols, rows, win, web):
    """Stencil windows for a square exposed pad of `pad` mm: cols x rows apertures of `win` mm with
    `web` mm of metal between them, centred on the footprint origin. ADI's QFN assembly guideline
    asks for 50 to 80 % paste coverage of the thermal pad in several smaller openings instead of
    one big one, to limit voiding; returns the coverage fraction."""
    span_x, span_y = cols * win + (cols - 1) * web, rows * win + (rows - 1) * web
    if span_x > pad + 1e-9 or span_y > pad + 1e-9:
        err(f"paste windows {span_x:g} x {span_y:g} mm do not fit the {pad:g} mm exposed pad")
    for i in range(cols):
        for j in range(rows):
            _paste(fp, (i - (cols - 1) / 2) * (win + web), (j - (rows - 1) / 2) * (win + web), win, win)
    return cols * rows * win * win / (pad * pad)


def _hole(fp, name, x, y, w, h, dw, dh, plated=True):
    """A through-hole pad with a round or slotted hole; unplated when it only locates the part."""
    pad = pcbnew.PAD(fp)
    pad.SetNumber(name)
    pad.SetShape(pcbnew.PAD_SHAPE_OVAL)
    pad.SetAttribute(pcbnew.PAD_ATTRIB_PTH if plated else pcbnew.PAD_ATTRIB_NPTH)
    pad.SetSize(pcbnew.VECTOR2I(MM(w), MM(h)))
    if abs(dw - dh) > 1e-9:
        pad.SetDrillShape(pcbnew.PAD_DRILL_SHAPE_OBLONG)
    pad.SetDrillSize(pcbnew.VECTOR2I(MM(dw), MM(dh)))
    pad.SetLayerSet(pcbnew.PAD.PTHMask() if plated else pcbnew.PAD.UnplatedHoleMask())
    pad.SetFPRelativePosition(pcbnew.VECTOR2I(MM(x), MM(y)))
    fp.Add(pad)


def bourns_sf2410(board):
    """Bourns SF-2410FP-W fuse land pattern, data sheet "Recommended Pad Layout": two 3.00 x 3.15 mm
    pads, 8.60 mm over both. Body 6.1 x 2.49 mm, 2.16 mm high."""
    fp = pcbnew.FOOTPRINT(board)
    _pad(fp, "1", -2.80, 0, 3.00, 3.15, pcbnew.PAD_SHAPE_RECT)
    _pad(fp, "2", 2.80, 0, 3.00, 3.15, pcbnew.PAD_SHAPE_RECT)
    _outline(fp, 8.9, 3.45)
    return fp


MAYA_ROWS = {"A": 6.6, "B": 5.5, "C": 4.4, "D": 3.3, "E": 2.2, "F": 1.1, "G": 0.0, "H": -1.1, "J": -2.2,
             "K": -3.3, "L": -4.8, "M": -6.3}
MAYA_PADS = {"A": "123456789", "B": "123456789", "C": "1245689", "D": "123789", "E": "12345789", "F": "12345789",
             "G": "12345789", "H": "12345789", "J": "12345789", "K": "123456789", "L": "19", "M": "1289"}


def ublox_maya_w2(board):
    """u-blox MAYA-W2 land pattern, data sheet UBX-22009721 R07 Figure 16 (top view): 86 square
    0.60 mm pads. Rows A to K are 1.10 mm apart with row G on the centre line and row A 6.60 mm
    towards the module's lower edge; rows L and M are 4.80 and 6.30 mm the other way. Columns 1 to
    9 are 1.10 mm apart with column 1 on the right (+4.40); in rows E to J the pads named 4 and 5
    sit at +0.55 and -0.55. Which pads exist is the pin table (Table 20) and Figure 15. The module
    is 10.4 x 14.3 mm, its edge 7.35 mm from the centre line on the row-A side."""
    fp = pcbnew.FOOTPRINT(board)
    for row, cols in MAYA_PADS.items():
        for c in cols:
            x = 4.4 - 1.1 * (int(c) - 1)
            if row in "EFGHJ" and c in "45":
                x = 0.55 if c == "4" else -0.55
            _pad(fp, row + c, x, MAYA_ROWS[row], 0.60, 0.60, pcbnew.PAD_SHAPE_RECT)
    _box(fp, -5.35, -7.10, 5.35, 7.50)
    return fp


def gct_usb4080(board):
    """GCT USB4080 (USB 3.2 Gen 2 Type-C receptacle, 24 contacts in two SMT rows, top mount) land
    pattern, GCT drawing USB4080 rev A4, sheet 2, "Recommended PCB Layout", viewed from the
    component side. The origin is on the centre line of the rear shell stakes; the board edge is
    6.20 mm in front of it (+y) and the shell reaches 1.05 mm past the edge. Row A: twelve
    0.30 x 0.95 pads, A1 at x = -2.625 to A12 at +2.875, ending 0.15 mm behind the origin line;
    row B: twelve 0.30 x 0.85 pads, B12 at -2.875 to B1 at +2.625, starting 0.30 mm in front of it.
    Shell: two front slots 0.60 x 1.90 in 1.00 x 2.30 lands, 4.55 mm in front of the origin line
    and 8.64 mm apart; two rear L-shaped slots (0.60 wide, 1.60 long, with a foot 1.20 wide at the
    front end, in a land 0.20 mm larger all round), each drawn as two plated slots that overlap,
    since a pad has one hole: the leg, 0.60 x 1.60, and the foot, 1.20 x 0.60. Where the two holes
    run into each other there is no ring between them, by design: FOOTPRINT_RULES tells KiCad's
    rule check so, for these pads only, and the fabricator must be told the pair is one L-shaped
    plated slot. Two 0.55 mm unplated holes for the locating pegs, 6.80 mm apart."""
    fp = pcbnew.FOOTPRINT(board)
    for i in range(12):
        _pad(fp, f"A{i + 1}", -2.625 + 0.5 * i, -0.623, 0.30, 0.95, pcbnew.PAD_SHAPE_RECT)
        _pad(fp, f"B{12 - i}", -2.875 + 0.5 * i, 0.725, 0.30, 0.85, pcbnew.PAD_SHAPE_RECT)
    for s in (-1, 1):
        _hole(fp, "SH", s * 4.32, 4.55, 1.00, 2.30, 0.60, 1.90)
        _hole(fp, "SH", s * 4.32, 0.0, 1.00, 2.00, 0.60, 1.60)
        _hole(fp, "SH", s * 4.02, 0.50, 1.60, 1.00, 1.20, 0.60)
        _hole(fp, "", s * 3.40, 1.353, 0.55, 0.55, 0.55, 0.55, plated=False)
    _box(fp, -4.95, -1.25, 4.95, 6.17, layers=(pcbnew.F_CrtYd,))
    _box(fp, -4.47, -0.65, 4.47, 7.25, layers=(pcbnew.F_Fab,))
    return fp


def imdt_som_bga504(board):
    """IMDT 504-pad module land pattern (IM-SOM-855x, -6490, -7790): three perimeter rows at 0.6 mm
    pitch round a 37 x 30 mm module. IMDT's layout guide IM-DOC-0281-01: 16 mil (0.40 mm) round
    copper, 20 mil mask opening, and a 16 mil square paste aperture with a 1 mil corner radius on a
    4 mil stencil. The paste aperture is its own un-numbered pad, as the square is not the land."""
    fp = pcbnew.FOOTPRINT(board)
    for name, x, y, *_ in som_pads():
        _pad(fp, name, x, y, 0.40, 0.40, pcbnew.PAD_SHAPE_CIRCLE, exposed=True)
        land = list(fp.Pads())[-1]
        land.SetLocalSolderMaskMargin(MM(0.05))
        paste = pcbnew.PAD(fp)
        paste.SetNumber("")
        paste.SetShape(pcbnew.PAD_SHAPE_ROUNDRECT)
        paste.SetRoundRectRadiusRatio(1 / 16)
        paste.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
        paste.SetSize(pcbnew.VECTOR2I(MM(0.4064), MM(0.4064)))
        layers = pcbnew.LSET()
        layers.AddLayer(pcbnew.F_Paste)
        paste.SetLayerSet(layers)
        paste.SetFPRelativePosition(pcbnew.VECTOR2I(MM(x), MM(y)))
        fp.Add(paste)
    _outline(fp, 37.5, 30.5)
    return fp


def test_pad_d08(board):
    """A 0.8 mm round test pad with a 1.2 mm courtyard and no silkscreen: KiCad's smallest test pad
    keeps 2 mm to itself, and the strip beside the module on its frame is 1.75 mm wide."""
    fp = pcbnew.FOOTPRINT(board)
    _pad(fp, "1", 0, 0, 0.8, 0.8, pcbnew.PAD_SHAPE_CIRCLE, exposed=True)
    _outline(fp, 1.2, 1.2)
    return fp


def _no_silk(lib, name):
    """KiCad's own footprint without its silkscreen, as a footprint of this project's library: on
    the module frame's 4.75 mm ring the pin-1 mark of a mezzanine connector runs over the board edge."""
    def make(board):
        fp = pcbnew.FootprintLoad(os.path.join(LIBS, lib + ".pretty"), name)
        for g in [g for g in fp.GraphicalItems() if g.GetLayer() in (pcbnew.F_SilkS, pcbnew.B_SilkS)]:
            fp.Remove(g)
        return fp
    return make


CUSTOM = {"Coilcraft_XGL6030": coilcraft_xgl6030, "Bourns_SF-2410FP": bourns_sf2410,
          "ublox_MAYA-W2": ublox_maya_w2, "GCT_USB4080": gct_usb4080,
          "Bourns_SRP3012TA": bourns_srp3012ta, "TDK_SPM3012T": tdk_spm3012t,
          "IMDT_SOM_BGA504": imdt_som_bga504, "TestPad_D0.8mm": test_pad_d08,
          "Hirose_DF40C-80DP-0.4V_NoSilk": _no_silk("Connector_Hirose_DF40", "Hirose_DF40C-80DP-0.4V_2x40-1MP_P0.4mm"),
          "Hirose_DF40C-80DS-0.4V_NoSilk": _no_silk("Connector_Hirose_DF40", "Hirose_DF40C-80DS-0.4V_2x40_P0.4mm"),
          "Bosch_BMP581_LGA-10": bosch_bmp581,
          "AMD_CSG324_15x15mm_P0.8mm": amd_csg324, "Texas_DYY0014A_SOT-23-THIN-14": texas_dyy0014a,
          "ST_UFDFPN8_2x3mm": st_ufdfpn8,
          "ADI_MAX96724_TQFN-56": adi_max96724, "ADI_MAX20087_TQFN-20": adi_max20087}


# Rules a footprint brings with it, written to <board>.kicad_dru beside every board that carries it
# (KiCad reads that file with the project). Each is an exception for named pads of one land pattern,
# with its reason; nothing here changes a rule for the rest of the board.
FOOTPRINT_RULES = {
    "uno:GCT_USB4080": '''(rule "USB-C shell stakes: two plated slots drawn overlapping make one L-shaped slot (GCT drawing USB4080)"
  (condition "A.memberOfFootprint('uno:GCT_USB4080') && A.Pad_Number == 'SH'")
  (constraint annular_width (min 0mm)))
# GCT's own land pattern (drawing USB4080) puts a locating peg hole 0.136 mm from a shell stake's
# land; 嘉立创 asks 0.45 mm between plug-in holes, so this is a question for them on the order.
(rule "USB-C: peg hole 0.136 mm from the shell stake"
  (condition "A.memberOfFootprint('uno:GCT_USB4080') && B.memberOfFootprint('uno:GCT_USB4080')")
  (constraint hole_clearance (min 0.13mm)))''',
}


def write_rules(path, fpids, more=()):
    """<board>.kicad_dru: the rules the footprints on the board bring, then `more` (the impedance
    classes' width on each layer, width_rules); no file when there is none."""
    dru = path[:-10] + ".kicad_dru"
    rules = [FOOTPRINT_RULES[f] for f in sorted(set(fpids)) if f in FOOTPRINT_RULES] + list(more)
    if os.path.basename(path)[:-10] in BOARD_RULES:
        rules.append(PAD_TRACK)
    if rules:
        atomic_write(dru, "(version 1)\n" + "\n".join(rules) + "\n")
    elif os.path.exists(dru):
        os.remove(dru)
    return rules


def write_library():
    """Save the two custom land patterns as lib/uno.pretty so KiCad can find them."""
    lib = os.path.join(ROOT, "lib", "uno.pretty")
    os.makedirs(lib, exist_ok=True)
    io = pcbnew.PCB_IO_MGR.FindPlugin(pcbnew.PCB_IO_MGR.KICAD_SEXP)
    pcbnew.KIID.SeedGenerator(1)                # same identifiers on every run: no spurious diffs
    board = pcbnew.CreateEmptyBoard()
    for name, make in CUSTOM.items():
        fp = make(board)
        fp.SetFPID(pcbnew.LIB_ID("uno", name))
        fp.SetReference("REF**")
        fp.SetValue(name)
        io.FootprintSave(lib, fp)


LIB_TABLE = """(fp_lib_table
  (version 7)
  (lib (name "uno")(type "KiCad")(uri "${KIPRJMOD}/../../lib/uno.pretty")(options "")(descr "UNO land patterns"))
)
"""


def load(board, fpid):
    lib, name = fpid.split(":")
    if lib == "uno":
        fp = CUSTOM[name](board)
        fp.SetFPID(pcbnew.LIB_ID(lib, name))
        return fp
    fp = pcbnew.FootprintLoad(os.path.join(LIBS, lib + ".pretty"), name)
    if fp is None:
        raise SystemExit(f"footprint {fpid} not found in the KiCad libraries")
    fp.SetFPID(pcbnew.LIB_ID(lib, name))
    return fp


def _rect(board, b, x, y, w, h, layer, width=0.1):
    s = pcbnew.PCB_SHAPE(board)
    s.SetShape(pcbnew.SHAPE_T_RECT)
    s.SetStart(pcbnew.VECTOR2I(MM(OX + x), MM(OY + b.h - y - h)))
    s.SetEnd(pcbnew.VECTOR2I(MM(OX + x + w), MM(OY + b.h - y)))
    s.SetLayer(layer)
    s.SetWidth(MM(width))
    board.Add(s)


def _board_edge(board, b, r=CORNER):
    """Board edge with rounded corners."""
    k = r * (1 - 0.5 ** 0.5)                 # arc midpoint, measured from the corner
    P = lambda x, y: pcbnew.VECTOR2I(MM(OX + x), MM(OY + b.h - y))

    def shape(kind):
        s = pcbnew.PCB_SHAPE(board)
        s.SetShape(kind)
        s.SetLayer(pcbnew.Edge_Cuts)
        s.SetWidth(MM(0.1))
        board.Add(s)
        return s

    for (x0, y0), (x1, y1) in (((r, 0), (b.w - r, 0)), ((b.w, r), (b.w, b.h - r)),
                               ((b.w - r, b.h), (r, b.h)), ((0, b.h - r), (0, r))):
        s = shape(pcbnew.SHAPE_T_SEGMENT)
        s.SetStart(P(x0, y0))
        s.SetEnd(P(x1, y1))
    for start, mid, end in (((0, r), (k, k), (r, 0)), ((b.w - r, 0), (b.w - k, k), (b.w, r)),
                            ((b.w, b.h - r), (b.w - k, b.h - k), (b.w - r, b.h)),
                            ((r, b.h), (k, b.h - k), (0, b.h - r))):
        shape(pcbnew.SHAPE_T_ARC).SetArcGeometry(P(*start), P(*mid), P(*end))


def _cutout(board, b, x, y, w, h, r=0.4):
    """An opening through the board, lower-left corner (x, y), with the corner radius a router bit
    leaves, and a rule area over it on every copper layer: the searches in tools/route.py and the
    autorouter know keep-outs, not holes in the outline."""
    k = r * (1 - 0.5 ** 0.5)
    P = lambda px, py: pcbnew.VECTOR2I(MM(OX + px), MM(OY + b.h - py))

    def shape(kind):
        s = pcbnew.PCB_SHAPE(board)
        s.SetShape(kind)
        s.SetLayer(pcbnew.Edge_Cuts)
        s.SetWidth(MM(0.1))
        board.Add(s)
        return s

    x1, y1 = x + w, y + h
    for a, c in (((x + r, y), (x1 - r, y)), ((x1, y + r), (x1, y1 - r)), ((x1 - r, y1), (x + r, y1)), ((x, y1 - r), (x, y + r))):
        s = shape(pcbnew.SHAPE_T_SEGMENT)
        s.SetStart(P(*a))
        s.SetEnd(P(*c))
    for start, mid, end in (((x, y + r), (x + k, y + k), (x + r, y)), ((x1 - r, y), (x1 - k, y + k), (x1, y + r)),
                            ((x1, y1 - r), (x1 - k, y1 - k), (x1 - r, y1)), ((x + r, y1), (x + k, y1 - k), (x, y1 - r))):
        shape(pcbnew.SHAPE_T_ARC).SetArcGeometry(P(*start), P(*mid), P(*end))
    keep = pcbnew.ZONE(board)
    keep.SetIsRuleArea(True)
    keep.SetDoNotAllowTracks(True)
    keep.SetDoNotAllowVias(True)
    keep.SetDoNotAllowZoneFills(True)
    keep.SetDoNotAllowPads(False)
    keep.SetDoNotAllowFootprints(False)
    keep.SetLayerSet(pcbnew.LSET.AllCuMask(b.layers))
    o = keep.Outline()
    o.NewOutline()
    m = CUTOUT_KEEP                              # the copper-to-edge rule, with the margin the board's rim gets
    for px, py in ((x - m, y - m), (x1 + m, y - m), (x1 + m, y1 + m), (x - m, y1 + m)):
        o.Append(P(px, py).x, P(px, py).y)
    board.Add(keep)


# Pads whose escape a rerouted board needs kept clear: {board: [ref.pad]}. On the module frame the
# SOM's outer-ring balls have tracks of other nets passing under them on the inner layers, so no via
# fits in the ball; a no-track rule area under each, on the inner layers, keeps the autorouter's copper
# out and lets the route put a via in the ball itself (30 Nov).
# (2 Dec: a via in every camera, PCIe and USB ball of the two rows over the plugs, 38 of them, was tried and
# ended 20 open against 5: the vias close the plugs' own ground pins in. The balls below are the ones that
# were open on a route and had room.)
RESERVED = {"uno_som": ["U1.79", "U1.80", "U1.165", "U1.172", "U1.B24", "U1.82", "U1.88", "U1.164", "U1.185", "U1.196",
                        "U1.77", "U1.181", "U1.182"],
            "uno_compute": ["J7.A5", "J7.B5", "J7.B6"],              # USB-C CC1, CC2 and D+: contacts 0.3 mm wide
            "uno_adp_gmsl12": ["C88.1", "U5.20"]}


def _reserved(board, b):
    """A no-track area on the inner layers under every pad of RESERVED, 0.7 mm square: another net's
    track may not pass under the ball, so a via can stand in it."""
    for ref_pad in RESERVED.get(b.slug, []):
        ref, number = ref_pad.split(".")
        fp = board.FindFootprintByReference(ref)
        pad = next((p for p in fp.Pads() if p.GetNumber() == number), None) if fp else None
        if pad is None:
            raise SystemExit(f"{b.slug}: RESERVED names {ref_pad}, which the board does not have")
        cx, cy = pad.GetPosition().x, pad.GetPosition().y
        r = MM(0.35)
        # every layer but the pad's own: a through via in the pad meets the others, and the pad's
        # own layer must stay free for the track that leaves it
        # (pad.GetLayer() is F.Cu for a pad of a part on the underside too: until 2 Dec the area of such a
        # pad lay on B.Cu, over the pad itself, and no track could leave it. That, not the neighbours'
        # copper, kept the USB-C contacts of the compute board and four pads of the 12-camera card open.)
        ls = pcbnew.LSET.AllCuMask(b.layers)
        ls.RemoveLayer(pad.GetLayerSet().CuStack()[0])
        keep = pcbnew.ZONE(board)
        keep.SetIsRuleArea(True)
        keep.SetDoNotAllowTracks(True)
        keep.SetDoNotAllowVias(False)
        keep.SetDoNotAllowZoneFills(False)
        keep.SetDoNotAllowPads(False)
        keep.SetDoNotAllowFootprints(False)
        keep.SetLayerSet(ls)
        o = keep.Outline()
        o.NewOutline()
        for dx, dy in ((-r, -r), (r, -r), (r, r), (-r, r)):
            o.Append(cx + dx, cy + dy)
        board.Add(keep)


def _text(board, b, x, y, text, size=1.0, layer=pcbnew.Cmts_User):
    t = pcbnew.PCB_TEXT(board)
    t.SetText(text)
    t.SetLayer(layer)
    t.SetMirrored(layer == pcbnew.B_SilkS)
    t.SetTextSize(pcbnew.VECTOR2I(MM(size), MM(size)))
    t.SetTextThickness(MM(size * 0.15))
    t.SetHorizJustify(pcbnew.GR_TEXT_H_ALIGN_LEFT)
    t.SetPosition(pcbnew.VECTOR2I(MM(OX + x), MM(OY + b.h - y)))
    board.Add(t)


def _courtyard(fp):
    """Courtyard box of a placed footprint in board coordinates (KiCad units)."""
    box = None
    for g in fp.GraphicalItems():
        if g.GetLayer() in (pcbnew.F_CrtYd, pcbnew.B_CrtYd):
            r = g.GetBoundingBox()
            if box is None:
                box = pcbnew.BOX2I(r.GetPosition(), r.GetSize())
            else:
                box.Merge(r)
    if box is None:
        for p in fp.Pads():
            r = p.GetBoundingBox()
            if box is None:
                box = pcbnew.BOX2I(r.GetPosition(), r.GetSize())
            else:
                box.Merge(r)
    return box


def write(b, placed):
    """Build and save the board. `placed` collects pad positions in stack coordinates so that
    mating connectors on other boards can take their nets by position."""
    out_dir = os.path.join(ROOT, b.folder, "kicad")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, b.slug + ".kicad_pcb")
    for ext in (".kicad_pcb", ".kicad_pro", ".kicad_prl"):
        if os.path.exists(path[:-10] + ext):
            os.remove(path[:-10] + ext)
    pcbnew.KIID.SeedGenerator(sum(map(ord, b.slug)))    # same identifiers on every run: no spurious diffs
    board = pcbnew.NewBoard(path)
    board.SetCopperLayerCount(b.layers)
    track, clearance, via, drill, hole = rules(b.slug, b.layers)
    smallest = via_min(b.slug, b.layers)
    ds = board.GetDesignSettings()
    ds.SetBoardThickness(MM(b.thickness))
    ds.m_TrackMinWidth, ds.m_MinClearance = MM(track), MM(clearance)
    ds.m_ViasMinSize, ds.m_MinThroughDrill = MM(smallest), MM(drill)
    ds.m_CopperEdgeClearance = MM(0.25)
    ds.m_HoleClearance = MM(hole)
    ds.m_HoleToHoleMin = MM(HOLE_TO_HOLE)
    ds.m_ViasMinAnnularWidth = MM((smallest - drill) / 2)
    ds.SetAuxOrigin(pcbnew.VECTOR2I(MM(OX), MM(OY + b.h)))      # placement files count from the lower-left corner
    nc = ds.m_NetSettings.GetDefaultNetclass()
    nc.SetClearance(MM(clearance))
    nc.SetTrackWidth(MM(max(track, 0.09)))
    nc.SetViaDiameter(MM(via))
    # A through via, every one the autorouter lays: 嘉立创 drills nothing through under 0.15 mm, whatever
    # the board's blind vias are made with.
    nc.SetViaDrill(MM(max(drill, THROUGH_DRILL)))

    title = board.GetTitleBlock()
    title.SetTitle(f"UNO {b.name}")
    title.SetRevision(REVISION)
    title.SetCompany("UNO hardware")
    title.SetComment(0, "Generated by tools/gen.py. Placement and nets only: not routed.")
    _board_edge(board, b)
    for x, y, w, h in b.cutouts:
        _cutout(board, b, x, y, w, h)
    if b.label:
        text, x, y, side = b.label
        _text(board, b, x, y, f"{text} {REVISION}", 0.8, pcbnew.F_SilkS if side == "top" else pcbnew.B_SilkS)
    for x, y, w, h, label in b.drawings:
        _rect(board, b, x, y, w, h, pcbnew.Dwgs_User)
        _text(board, b, x + 0.4, y + h - 0.5, label, 0.8)
    _text(board, b, 0, -2, f"{b.name}  {b.w:g} x {b.h:g} mm  {b.layers} layers", 1.2)
    for i, note in enumerate(b.notes):
        _text(board, b, 0, -4 - 1.6 * i, note, 1.0)

    nets = {}

    def net(name):
        if name not in nets:
            nets[name] = pcbnew.NETINFO_ITEM(board, name)
            board.Add(nets[name])
        return nets[name]

    pads_xy = placed.setdefault(b.slug, {})
    for part in b.parts:
        fp = load(board, part.fp)
        fp.SetReference(part.ref)
        fp.SetValue(part.value)
        fp.Reference().SetVisible(False)
        fp.Value().SetVisible(False)
        if part.dnp:
            fp.SetDNP(True)
        board.Add(fp)
        pos = pcbnew.VECTOR2I(MM(OX + part.x), MM(OY + b.h - part.y))
        fp.SetPosition(pos)
        if part.side == "bottom":
            fp.Flip(pos, pcbnew.FLIP_DIRECTION_TOP_BOTTOM)
        fp.SetOrientationDegrees(part.rot)

        box = _courtyard(fp)
        part.box = (box.GetLeft() / 1e6 - OX, b.h - (box.GetBottom() / 1e6 - OY),
                    box.GetWidth() / 1e6, box.GetHeight() / 1e6)
        here = pads_xy[part.ref] = []
        for pad in fp.Pads():
            p = pad.GetPosition()
            here.append((pad.GetNumber(), pad) + b.stack_xy(p.x / 1e6 - OX, b.h - (p.y / 1e6 - OY)))

        if getattr(part, "mate", None):                    # nets from the connector it plugs into
            other = placed[part.mate[0]][part.mate[1]]
            worst = 0.0
            for num, pad, x, y in here:
                if not num.isdigit():
                    continue
                d, far = min((abs(x - ox) + abs(y - oy), opad) for onum, opad, ox, oy in other if onum.isdigit())
                worst = max(worst, d)
                if far.GetNetname():
                    part.pins[num] = far.GetNetname()
            if worst > 0.35:
                err(f"{b.slug} {part.ref}: does not line up with {part.mate[0]} {part.mate[1]} "
                    f"(worst pad is {worst:.2f} mm off)")
        numbers = {pad.GetNumber() for pad in fp.Pads()}
        for pin in part.pins:
            if pin not in numbers:
                err(f"{b.slug} {part.ref}: pin {pin} is not a pad of {part.fp}")
        for pin in part.nc:
            if pin not in numbers or pin in part.pins:
                err(f"{b.slug} {part.ref}: pin {pin} is marked unconnected but " +
                    ("carries a net" if pin in part.pins else "is not a pad"))
        for pad in fp.Pads():
            if pad.GetNumber() in part.pins:
                pad.SetNet(net(part.pins[pad.GetNumber()]))
        for pin in sorted(numbers - set(part.pins) - set(part.nc) - {""}):
            err(f"{b.slug} {part.ref}: pin {pin} has no net and no stated reason to be open")

    board.BuildConnectivity()
    b.unrouted = board.GetConnectivity().GetUnconnectedCount(False)
    _reserved(board, b)                          # after the parts: it looks them up by reference
    save_board(board, path)
    _stackup(path, b.layers, b.thickness)
    planes = PLANES.get(b.slug)
    write_rules(path, [p.fp for p in b.parts], width_rules(b.layers, b.thickness, planes, rules(b.slug, b.layers)[0]) if planes else ())
    _net_classes(path[:-10] + ".kicad_pro", b.layers, planes, b.thickness,
                 design=(track, clearance, via, drill, hole), smallest=smallest)
    atomic_write(os.path.join(out_dir, "fp-lib-table"), LIB_TABLE)
    return path


# Net classes written into each project so the router groups nets correctly. The impedance classes
# carry starting widths from the assumed build in model.IMPEDANCE; a fabricator's stack-up replaces them.
CLASSES = [("PCIE_85R", ["PCIE_RX*", "PCIE_TX*", "PCIE_REFCLK*", "PCIE?_RX*", "PCIE?_TX*", "PCIE?_REFCLK*"], ("pair", 85)),
           ("USB_90R", ["USB0_SS*", "USB0_HS*", "USB0_AUX*", "USBC_TX*"], ("pair", 90)),
           ("MIPI_100R", ["CSI*", "CAM?_D?_*", "CAM?_CLK_*", "ADP_SPARE*"], ("pair", 100)),
           ("GMSL_50R", ["SIO*", "GMSL*", "RF_ANT*"], ("single", 50)),
           # 0.25 mm is for the branches: a pull-up, a 0.3 A connector contact, a regulator's sense pin.
           # The compute board's supply paths of several amps are copper areas and via groups
           # (compute.py: pour, vias), which tools/route.py lays before the router runs.
           ("POWER", ["+*", "VCAM", "CAM?_PWR", "CAM??_PWR", "CAM?_5V", "VBUS", "VBAT*"], 0.25)]


def _solve(z_of, ohms):
    """The width (mm) at which z_of(width) is `ohms`, by bisection; z falls as the width grows."""
    lo, hi = 0.01, 2.0
    for _ in range(60):
        w = (lo + hi) / 2
        lo, hi = (w, hi) if z_of(w) > ohms else (lo, w)
    return lo


def layer_impedance(w, ohms_pair, stack, li, planes):
    """Impedance of a track w mm wide on copper layer li against the plane layers `planes` (indices),
    with the class gap when `ohms_pair`: single-ended, or the differential 2 Z0 times the coupling
    factor. The forms and stack are model's, the ones tools/si_audit.py measures the copper with."""
    up, down = stack.planes_beside(li, planes)
    z, _, kind, hb = stack.line(li, w, up, down)
    if z is None or not ohms_pair:
        return z
    gap = IMPEDANCE[stack.layers][2]
    return 2 * z * (coupling_stripline(gap, hb) if kind == "stripline" else coupling_microstrip(gap, hb))


def trace(ohms, layers, pair=False, layer="F.Cu", planes=None, thickness=None, floor=None):
    """Track width in mm for a single-ended or differential impedance on one copper layer, with the
    35 um copper of model.stackup: an outer layer is a microstrip over the plane under it, an inner
    layer a stripline (offset where its two planes are not equally far) or, with a plane on one side
    only, an embedded microstrip. `planes` are the board's plane layer names (model.PLANES); without
    them the layer next to each outer layer is taken as the plane. A width under the fabricator's
    minimum is raised to the minimum, the nearest legal width, and reported. None for a layer with no
    plane on either side, or with its one plane beyond a signal layer, where no width sets an impedance."""
    stack = Stack(layers, thickness or {4: 1.0, 6: 1.0, 8: 1.0, 10: 1.2}[layers],
                  "uno_som" if planes == PLANES["uno_som"] else "")
    names = stack.names
    # a plane the stack does not have is not one: a 4-layer board called with a 6-layer card's PLANES
    plane_idx = {names.index(n) for n in planes if n in names} if planes else {1, layers - 2}
    li = names.index(layer)
    if li in plane_idx or layer_impedance(0.1, pair, stack, li, plane_idx) is None:
        return None
    up, down = stack.planes_beside(li, plane_idx)
    if None in (up, down) and abs((down if up is None else up) - li) > 1:
        # Its only plane is on one side and not on the neighbouring layer (the capture board's In6 and
        # B.Cu, below In4): what is routed on the layers between sets the impedance, not a width.
        return None
    need = _solve(lambda w: layer_impedance(w, pair, stack, li, plane_idx), ohms)
    floor = RULES[layers][0] if floor is None else floor
    w = max(need, floor)
    if need < floor:
        z = layer_impedance(w, pair, stack, li, plane_idx)
        NARROW.add(f"{layers}-layer {thickness or 1.0:g} mm, {ohms} ohm {'pair' if pair else 'line'} on {layer}: needs "
                   f"{need:.3f} mm, below the {floor:g} mm minimum; {w:g} mm gives {z:.0f} ohm")
    return round(w, 3)


# Class widths the stack-up wants below the fabricator's minimum track. The minimum is kept (it is the
# fabricator's, not ours) and the class gets the minimum, the nearest legal width; gen.py lists these.
NARROW = set()


def class_widths(layers, thickness, planes, floor=None):
    """{class name: {signal layer: width}} for the impedance classes, from trace(); no entry for a
    layer where the class has no reference plane."""
    names = Stack(layers, thickness).names
    out = {}
    for name, _, width in CLASSES:
        if isinstance(width, tuple):
            ws = {n: trace(width[1], layers, width[0] == "pair", n, planes, thickness, floor)
                  for n in names if n not in planes}
            out[name] = {n: w for n, w in ws.items() if w}
    return out


def width_rules(layers, thickness, planes, floor=None):
    """KiCad custom rules (.kicad_dru text) holding the impedance classes' width per layer: a net
    class holds one width (the outer layers'), so every signal layer gets a layer rule. The rule
    sets the width KiCad's own router takes (opt) and keeps the fabricator's minimum as the floor,
    so a neck at a fine-pitch pad stays legal and is reported by tools/si_audit.py rather than by the
    rule check. tools/route.py gives the autorouter the same widths."""
    out = []
    floor = RULES[layers][0] if floor is None else floor
    for cls, by in class_widths(layers, thickness, planes, floor).items():
        for layer, w in by.items():
            out.append(f'(rule "{cls} on {layer}: {w:g} mm for its impedance over this stack-up"\n'
                       f'  (condition "A.NetClass == \'{cls}\' && A.Layer == \'{layer}\'")\n'
                       f'  (constraint track_width (min {floor:g}mm) (opt {w:g}mm)))')
    return out


def _net_classes(pro, layers, planes=None, thickness=None, design=None, smallest=None):
    try:
        with open(pro, encoding="utf-8") as f:
            project = json.load(f)
    except (OSError, ValueError) as e:
        raise SystemExit(f"KiCad project {pro} cannot be read: {e}") from None
    settings = project["net_settings"]
    default = settings["classes"][0]
    if design:
        # A board made in memory saves with KiCad's stock constraints (0.5 mm vias, 0.2 mm tracks):
        # the design settings set on the board object are not what SaveBoard puts in the project.
        # The constraints a board is checked against are written here, so the placed board and every
        # copy routed from it carry the design's own minimums.
        track, clearance, via, drill, hole = design
        smallest = via if smallest is None else smallest
        project["board"]["design_settings"]["rules"].update(
            min_track_width=track, min_clearance=clearance, min_via_diameter=smallest,
            min_through_hole_diameter=drill, min_via_annular_width=round((smallest - drill) / 2, 4),
            min_copper_edge_clearance=0.25, min_hole_clearance=hole, min_hole_to_hole=HOLE_TO_HOLE)
        default.update(clearance=clearance, track_width=max(track, 0.09), via_diameter=via,
                       via_drill=max(drill, THROUGH_DRILL))
        if design in BOARD_RULES.values():
            default.update(microvia_diameter=0.25, microvia_drill=LASER_DRILL["uno_som" if design == SOM else "uno_capture"])
    settings["classes"] = [default]
    settings["netclass_patterns"] = []
    for i, (name, patterns, width) in enumerate(CLASSES):
        cls = dict(default, name=name, priority=i)
        if isinstance(width, float):
            cls["track_width"] = width
        elif width[0] == "pair":
            # track_width too: it is the one the Specctra export hands the autorouter, and with the
            # default there every pair was routed at the rules' minimum
            w = trace(width[1], layers, True, planes=planes, thickness=thickness)
            cls.update(track_width=w, diff_pair_width=w, diff_pair_gap=IMPEDANCE[layers][2])
        else:
            cls["track_width"] = trace(width[1], layers, planes=planes, thickness=thickness)
        settings["classes"].append(cls)
        settings["netclass_patterns"] += [dict(netclass=name, pattern=p) for p in patterns]
    for rule in ERRORS:
        project["board"]["design_settings"]["rule_severities"][rule] = "error"
    atomic_write(pro, json.dumps(project, indent=2))


def check(path):
    """KiCad's own design-rule check: {violation type: count}. (Its list of unrouted connections
    is capped at 499 entries, so that number comes from the board's connectivity instead.)"""
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "drc.json")
        _cli([CLI, "pcb", "drc", "--format", "json", "--severity-all", "-o", out, path])
        if not os.path.exists(out):
            raise SystemExit(f"kicad-cli pcb drc wrote no report for {path}")
        try:
            with open(out, encoding="utf-8") as f:
                report = json.load(f)
        except (OSError, ValueError) as e:
            raise SystemExit(f"kicad-cli pcb drc wrote a report for {path} that cannot be read: {e}") from None
    kinds = {}
    for v in report.get("violations", []):
        kinds[v["type"]] = kinds.get(v["type"], 0) + 1
    return kinds


def positions(path):
    """Pick-and-place file: reference, value, package, position, rotation and side of every part."""
    out = os.path.join(os.path.dirname(os.path.dirname(path)), os.path.basename(path)[:-10] + "_pos.csv")
    _cli([CLI, "pcb", "export", "pos", "--format", "csv", "--units", "mm", "--exclude-dnp",
          "--use-drill-file-origin", "-o", out, path])


def render(path):
    for side in ("top", "bottom"):
        out = path[:-10] + f"_{side}.png"
        _cli([CLI, "pcb", "render", "--side", side, "--width", "1600", "--height", "1200",
              "--quality", "basic", "-o", out, path])


def fab(path, layers):
    """Fabrication exports into fab/<board>/: gerbers, drill files, STEP, IPC-2581 and the full
    rule-check report.

    These are exported from the *unrouted* board the generator places: they exercise the whole
    fabrication pipeline, and they are not an order. A gerber set with 212 unconnected nets is a
    set of files that looks orderable and builds scrap, so every file is stamped `NOT FOR
    FABRICATION` and a FAB-NOTICE.txt says why and what to do instead; the routed, checked board
    in routed/ is what a fabricator gets (tools/fab_release.py)."""
    folder = os.path.basename(path)[:-10]
    out = os.path.join(ROOT, "fab", folder)
    os.makedirs(out, exist_ok=True)
    for f in os.listdir(out):                        # never mix a stale set with a new one
        p = os.path.join(out, f)
        if os.path.isfile(p):
            os.remove(p)
        elif os.path.isdir(p):
            shutil.rmtree(p)
    cu = ["F.Cu"] + [f"In{i}.Cu" for i in range(1, layers - 1)] + ["B.Cu"]
    mask = ["F.Paste", "B.Paste", "F.SilkS", "B.SilkS", "F.Mask", "B.Mask", "Edge.Cuts"]
    _cli([CLI, "pcb", "export", "gerbers", "--layers", ",".join(cu + mask), "--precision", "6",
          "-o", out, path])
    _cli([CLI, "pcb", "export", "drill", "--format", "excellon", "--excellon-separate-th",
          "--generate-map", "--map-format", "gerberx2", "-o", out, path])
    _cli([CLI, "pcb", "drc", "--format", "json", "--severity-all", "--schematic-parity",
          "-o", os.path.join(out, "drc.json"), path])
    step = os.path.join(out, folder + ".step")
    optional = [("STEP", step, [CLI, "pcb", "export", "step", "--subst-models", "--force", "-o", step, path]),
                ("IPC-2581", os.path.join(out, folder + ".xml"),
                 [CLI, "pcb", "export", "ipc2581", "-o", os.path.join(out, folder + ".xml"), path])]
    for what, target, cmd in optional:               # report an export that silently produced nothing
        subprocess.run(cmd, check=False, capture_output=True, timeout=1800)
        if not os.path.exists(target) or not os.path.getsize(target):
            err(f"{folder}: {what} export produced no file")
    # ODB++ is what Ansys SIwave imports directly; it needs a directory, then one archive for the report
    odb = os.path.join(out, folder + ".odb")
    if os.path.isdir(odb):
        shutil.rmtree(odb)
    archive = odb + os.sep + folder + ".tgz"
    subprocess.run([CLI, "pcb", "export", "odb", "-o", archive, path],
                   check=False, capture_output=True, timeout=1800)
    if not os.path.exists(archive) or not os.path.getsize(archive):
        err(f"{folder}: ODB++ export produced no archive")
    _stamp_not_for_fabrication(out, folder)
    return out


STAMP = "NOT-FOR-FABRICATION"
FAB_KEEP = ("drc.json", "FAB-NOTICE.txt")      # the report and the notice keep their names


def _stamp_not_for_fabrication(out, folder):
    """Put the stamp in the name of every file and directory, not just in a note beside them: a
    name is the only thing a fabricator's upload form or a person unzipping an archive reads.
    Everything is stamped except the two files named above, so a new export cannot be missed by
    a list of extensions (the drill maps and the ODB++ directory once were)."""
    for name in sorted(os.listdir(out)):
        if name in FAB_KEEP or STAMP in name:
            continue
        new = f"{folder}-{STAMP}{name[len(folder):]}" if name.startswith(folder) else f"{STAMP}-{name}"
        os.replace(os.path.join(out, name), os.path.join(out, new))
    notice = f"""{folder}: NOT FOR FABRICATION

This directory is generated from the placement-only board in {folder}/kicad/, which is
not routed: most of its nets are unconnected. Nothing here is an order and no fabricator
should build from it.

What it is: a rehearsal of the fabrication pipeline, so the exports are known to work and
their problems show up early.

What to send a fabricator instead: the released set from the routed, rule-checked board,
written to fab/release/{folder}/ by `make release`. That directory carries the routed
gerbers, the drill files, the stack-up, the pick-and-place file, a README with the design
rules the board was checked against, and its rule-check report.
"""
    atomic_write(os.path.join(out, "FAB-NOTICE.txt"), notice)


def save_board(board, path):
    """Save a board file the same way: write beside it, then replace. KiCad's own save truncates
    the file first, and a stopped run has left a board no tool could load. KiCad also writes the
    project files (`.kicad_pro`, `.kicad_prl`, `.kicad_dru`) named after whatever it saves: those
    of the temporary are swept up, and the board's own are left exactly as they were."""
    tmp = path[:-10] + ".save.kicad_pcb" if path.endswith(".kicad_pcb") else path + ".save"
    stem = tmp[:-10] if tmp.endswith(".kicad_pcb") else tmp
    try:
        pcbnew.SaveBoard(tmp, board)
        os.replace(tmp, path)
    finally:
        for piece in (tmp, stem + ".kicad_pro", stem + ".kicad_prl", stem + ".kicad_dru"):
            if os.path.exists(piece):
                os.remove(piece)


def replace_dir(part, final):
    """Put a completed directory in place of the old one: the old release goes only once the new
    one is whole, so the viewer never lists a directory that was half written (and a crash during
    the swap leaves the old one, not neither)."""
    old = final + ".old"
    if os.path.isdir(old):
        shutil.rmtree(old)
    if os.path.exists(final):
        os.replace(final, old)
    os.replace(part, final)
    if os.path.isdir(old):
        shutil.rmtree(old)


def fab_release(slug, routed_pcb, layers, out=None):
    """Fabrication files from a routed, rule-checked board into fab/release/<slug>/.

    This is the set a fabricator gets, and it is only written for a board that passes every gate
    in tools/fab_release.py: fully routed, no rule violation, and every differential pair either
    length-matched or explicitly waived. `out` builds it elsewhere (fab_release.py builds in a
    temporary directory and puts it in place once whole)."""
    out = out or os.path.join(ROOT, "fab", "release", slug)
    os.makedirs(out, exist_ok=True)
    cu = ["F.Cu"] + [f"In{i}.Cu" for i in range(1, layers - 1)] + ["B.Cu"]
    mask = ["F.Paste", "B.Paste", "F.SilkS", "B.SilkS", "F.Mask", "B.Mask", "Edge.Cuts"]
    _cli([CLI, "pcb", "export", "gerbers", "--layers", ",".join(cu + mask), "--precision", "6",
          "-o", out, routed_pcb])
    _cli([CLI, "pcb", "export", "drill", "--format", "excellon", "--excellon-separate-th",
          "--generate-map", "--map-format", "gerberx2", "-o", out, routed_pcb])
    subprocess.run([CLI, "pcb", "export", "step", "--subst-models", "--force",
                    "-o", os.path.join(out, slug + ".step"), routed_pcb], check=False, capture_output=True,
                   timeout=1800)
    subprocess.run([CLI, "pcb", "export", "ipc2581", "-o", os.path.join(out, slug + ".xml"), routed_pcb],
                   check=False, capture_output=True, timeout=1800)
    for what, target in (("STEP", os.path.join(out, slug + ".step")),
                         ("IPC-2581", os.path.join(out, slug + ".xml"))):
        if not os.path.exists(target) or not os.path.getsize(target):
            err(f"{slug}: {what} export produced no file")
    _cli([CLI, "pcb", "export", "pos", "--format", "csv", "--units", "mm", "--exclude-dnp",
          "--use-drill-file-origin", "-o", os.path.join(out, slug + "_pos.csv"), routed_pcb])
    # 嘉立创's SMT service takes its own column names, in the board's own frame measured from its
    # lower-left corner (the drill/place origin), where the gerbers are drawn about the page origin.
    _cli([CLI, "pcb", "export", "pos", "--format", "csv", "--units", "mm", "--exclude-dnp",
          "--use-drill-file-origin", "-o", os.path.join(out, slug + "_JLC_CPL.csv"), routed_pcb])
    _jlc_cpl(os.path.join(out, slug + "_JLC_CPL.csv"))
    report = os.path.join(out, "drc.json")
    _cli([CLI, "pcb", "drc", "--format", "json", "--severity-all", "-o", report, routed_pcb])
    odb = os.path.join(out, slug + ".odb")
    if os.path.isdir(odb):
        shutil.rmtree(odb)
    archive = odb + os.sep + slug + ".tgz"
    subprocess.run([CLI, "pcb", "export", "odb", "-o", archive, routed_pcb],
                   check=False, capture_output=True, timeout=1800)
    if not os.path.exists(archive) or not os.path.getsize(archive):
        err(f"{slug}: ODB++ export produced no archive")
    return out


def jlc_cpl(pos, out, keep=None):
    """KiCad's position file `pos` as 嘉立创's placement file `out`: Designator, Mid X, Mid Y, Layer,
    Rotation. `keep` is the set of designators on the order's BOM; a fiducial or a bare test pad is
    copper, has no BOM line, and a row for it would be a part 嘉立创 cannot find. Returns the rows.

    Rotation is KiCad's: the footprint's angle, anticlockwise seen from the top of the board, zero
    being the footprint as its library draws it. 嘉立创 turns a part from the way it lies in its own
    library, which for some packages is a quarter or half turn from KiCad's drawing, so its order
    page shows every part on the board before the order is paid: that preview is the check, and
    ROTATION is where a correction found there is written down so the next order carries it."""
    with open(pos, newline="") as f:
        rows = list(csv.DictReader(f))
    written = []
    for r in rows:
        if keep is not None and r["Ref"] not in keep:
            continue
        turn = ROTATION.get(r["Package"], 0)
        rot = r["Rot"] if not turn else f"{(float(r['Rot']) + (turn if r['Side'] == 'top' else -turn)) % 360:.6f}"
        written.append([r["Ref"], r["PosX"], r["PosY"], r["Side"].capitalize(), rot])
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
    w.writerows(written)
    atomic_write(out, buf.getvalue())
    return written


# Footprint name -> degrees to add on the top side (subtracted on the bottom) so the part lands
# the way 嘉立创's library holds it. Empty: no order has been previewed yet, and a guessed turn is
# no better than none. Fill it from 嘉立创's placement preview: its library defines 0 degrees by the
# EIA-481 tape orientation (嘉立创's 0-degree footprint standard), which is not how KiCad's library
# draws every package, so the preview has to be read part by part.
ROTATION = {}


def _jlc_cpl(path):
    """A position file rewritten in place in 嘉立创's column names."""
    jlc_cpl(path, path)


def _stackup(path, layers, thickness):
    """Write the solved layer stack into the board's setup block, in KiCad's own s-expression form
    (dielectrics are layers named "dielectric n"). KiCad's Python does not expose the stack-up editor,
    so the block is inserted after the board is saved."""
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError) as e:
        raise SystemExit(f"board file {path} cannot be read: {e}") from None
    if "(stackup" in text:
        return
    out = ["\t\t(stackup",
           '\t\t\t(layer "F.SilkS"\n\t\t\t\t(type "Top Silk Screen")\n\t\t\t)',
           '\t\t\t(layer "F.Paste"\n\t\t\t\t(type "Top Solder Paste")\n\t\t\t)',
           '\t\t\t(layer "F.Mask"\n\t\t\t\t(type "Top Solder Mask")\n\t\t\t\t(thickness 0.01)\n\t\t\t)']
    dielectric = 0
    for name, role, t in stackup(layers, thickness, os.path.basename(path)[:-10]):
        if name.endswith(".Cu"):
            out += [f'\t\t\t(layer "{name}"', '\t\t\t\t(type "copper")', f"\t\t\t\t(thickness {t:g})", "\t\t\t)"]
        else:
            dielectric += 1
            out += [f'\t\t\t(layer "dielectric {dielectric}"', f'\t\t\t\t(type "{name}")',
                    f"\t\t\t\t(thickness {t:g})", '\t\t\t\t(material "FR4")']
            out += [f"\t\t\t\t(epsilon_r {IMPEDANCE[layers][1]})", "\t\t\t\t(loss_tangent 0.02)"]
            out += ["\t\t\t)"]
    out += ['\t\t\t(layer "B.Mask"\n\t\t\t\t(type "Bottom Solder Mask")\n\t\t\t\t(thickness 0.01)\n\t\t\t)',
            '\t\t\t(layer "B.Paste"\n\t\t\t\t(type "Bottom Solder Paste")\n\t\t\t)',
            '\t\t\t(layer "B.SilkS"\n\t\t\t\t(type "Bottom Silk Screen")\n\t\t\t)',
            '\t\t\t(copper_finish "ENIG")', "\t\t\t(dielectric_constraints no)", "\t\t)"]
    i = text.index("(setup\n") + len("(setup\n")
    atomic_write(path, text[:i] + "\n".join(out) + "\n" + text[i:])
