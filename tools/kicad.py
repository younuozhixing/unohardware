"""Write a Board (tools/model.py) as a KiCad project, then check and render it with kicad-cli."""
import json
import os
import subprocess
import tempfile

import pcbnew

from model import CORNER, REVISION, ROOT, err

APP = "/Applications/KiCad/KiCad.app/Contents"
LIBS = os.path.join(APP, "SharedSupport", "footprints")
CLI = os.path.join(APP, "MacOS", "kicad-cli")
MM = pcbnew.FromMM
OX, OY = 100.0, 100.0                       # sheet position of the board's top-left corner
# minimum track / clearance / via / drill (mm): HDI for the 0.5 mm BGA, standard otherwise
RULES = {8: (0.075, 0.075, 0.25, 0.1), 4: (0.09, 0.09, 0.45, 0.2)}


def _pad(fp, name, x, y, w, h, shape):
    pad = pcbnew.PAD(fp)
    pad.SetNumber(name)
    pad.SetShape(shape)
    pad.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
    pad.SetSize(pcbnew.VECTOR2I(MM(w), MM(h)))
    layers = pcbnew.LSET()
    for layer in (pcbnew.F_Cu, pcbnew.F_Mask, pcbnew.F_Paste):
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


def lattice_asg256(board):
    """16 x 16 balls at 0.5 mm pitch, 0.25 mm lands, 9 x 9 mm body."""
    fp = pcbnew.FOOTPRINT(board)
    for r, row in enumerate("ABCDEFGHJKLMNPRT"):
        for c in range(1, 17):
            _pad(fp, f"{row}{c}", (c - 8.5) * 0.5, (r - 7.5) * 0.5, 0.25, 0.25, pcbnew.PAD_SHAPE_CIRCLE)
    _outline(fp, 9.5, 9.5)
    return fp


def texas_dyy0014a(board):
    """TI DYY0014A land pattern: 14 x (1.05 x 0.3) pads, 0.5 mm pitch, rows 3 mm apart."""
    fp = pcbnew.FOOTPRINT(board)
    for i in range(7):
        _pad(fp, str(i + 1), -1.5, (i - 3) * 0.5, 1.05, 0.3, pcbnew.PAD_SHAPE_RECT)
        _pad(fp, str(14 - i), 1.5, (i - 3) * 0.5, 1.05, 0.3, pcbnew.PAD_SHAPE_RECT)
    _outline(fp, 4.55, 4.7)
    return fp


CUSTOM = {"Lattice_ASG256_9x9mm_P0.5mm": lattice_asg256, "Texas_DYY0014A_SOT-23-THIN-14": texas_dyy0014a}


def write_library():
    """Save the two custom land patterns as lib/uno.pretty so KiCad can find them."""
    lib = os.path.join(ROOT, "lib", "uno.pretty")
    os.makedirs(lib, exist_ok=True)
    io = pcbnew.PCB_IO_MGR.FindPlugin(pcbnew.PCB_IO_MGR.KICAD_SEXP)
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
    board = pcbnew.NewBoard(path)
    board.SetCopperLayerCount(b.layers)
    track, clearance, via, drill = RULES[b.layers]
    ds = board.GetDesignSettings()
    ds.SetBoardThickness(MM(b.thickness))
    ds.m_TrackMinWidth, ds.m_MinClearance = MM(track), MM(clearance)
    ds.m_ViasMinSize, ds.m_MinThroughDrill = MM(via), MM(drill)
    ds.m_CopperEdgeClearance = MM(0.25)
    ds.SetAuxOrigin(pcbnew.VECTOR2I(MM(OX), MM(OY + b.h)))      # placement files count from the lower-left corner
    nc = ds.m_NetSettings.GetDefaultNetclass()
    nc.SetClearance(MM(clearance))
    nc.SetTrackWidth(MM(max(track, 0.09)))
    nc.SetViaDiameter(MM(via))
    nc.SetViaDrill(MM(drill))

    title = board.GetTitleBlock()
    title.SetTitle(f"UNO {b.name}")
    title.SetRevision(REVISION)
    title.SetCompany("UNO hardware")
    title.SetComment(0, "Generated by tools/gen.py. Placement and nets only: not routed.")
    _board_edge(board, b)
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
    pcbnew.SaveBoard(path, board)
    _net_classes(path[:-10] + ".kicad_pro")
    with open(os.path.join(out_dir, "fp-lib-table"), "w") as f:
        f.write(LIB_TABLE)
    return path


# Net classes written into each project so the router groups nets correctly. Track widths and
# gaps for the impedance classes must be set from the fabricator's stack-up; they are not known yet.
CLASSES = [("PCIE_85R", ["PCIE_RX*", "PCIE_TX*", "PCIE_REFCLK*"], None),
           ("MIPI_100R", ["CSI*", "CAM?_D?_*", "CAM?_CLK_*", "ADP_SPARE*"], None),
           ("GMSL_50R", ["SIO*", "GMSL*"], None),
           ("POWER", ["+*", "VCAM", "CAM?_PWR", "CAM?_5V"], 0.25)]


def _net_classes(pro):
    project = json.load(open(pro))
    settings = project["net_settings"]
    default = settings["classes"][0]
    settings["classes"] = [default]
    settings["netclass_patterns"] = []
    for i, (name, patterns, width) in enumerate(CLASSES):
        settings["classes"].append(dict(default, name=name, priority=i,
                                        track_width=width or default["track_width"]))
        settings["netclass_patterns"] += [dict(netclass=name, pattern=p) for p in patterns]
    json.dump(project, open(pro, "w"), indent=2)


def check(path):
    """KiCad's own design-rule check: {violation type: count}. (Its list of unrouted connections
    is capped at 499 entries, so that number comes from the board's connectivity instead.)"""
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "drc.json")
        subprocess.run([CLI, "pcb", "drc", "--format", "json", "--severity-all", "-o", out, path],
                       check=True, capture_output=True)
        report = json.load(open(out))
    kinds = {}
    for v in report.get("violations", []):
        kinds[v["type"]] = kinds.get(v["type"], 0) + 1
    return kinds


def positions(path):
    """Pick-and-place file: reference, value, package, position, rotation and side of every part."""
    out = os.path.join(os.path.dirname(os.path.dirname(path)), os.path.basename(path)[:-10] + "_pos.csv")
    subprocess.run([CLI, "pcb", "export", "pos", "--format", "csv", "--units", "mm", "--exclude-dnp", "--use-drill-file-origin",
                    "-o", out, path], check=True, capture_output=True)


def render(path):
    for side in ("top", "bottom"):
        out = path[:-10] + f"_{side}.png"
        subprocess.run([CLI, "pcb", "render", "--side", side, "--width", "1600", "--height", "1200",
                        "--quality", "basic", "-o", out, path], check=True, capture_output=True)
