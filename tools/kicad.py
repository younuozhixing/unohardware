"""Write a Board (tools/model.py) as a KiCad project, then check and render it with kicad-cli."""
import json
import math
import os
import shutil
import subprocess
import tempfile

import pcbnew

from model import CORNER, IMPEDANCE, REVISION, ROOT, err, stackup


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
MM = pcbnew.FromMM
OX, OY = 100.0, 100.0                       # sheet position of the board's top-left corner
# minimum track / clearance / via / drill / hole-to-copper (mm): HDI for the 0.5 mm BGA, standard otherwise.
# Hole-to-copper is the via's annular ring plus the clearance, rounded down: assumed fabricator capability.
RULES = {8: (0.075, 0.075, 0.25, 0.1, 0.15), 4: (0.09, 0.09, 0.45, 0.2, 0.2)}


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
    track, clearance, via, drill, hole = RULES[b.layers]
    ds = board.GetDesignSettings()
    ds.SetBoardThickness(MM(b.thickness))
    ds.m_TrackMinWidth, ds.m_MinClearance = MM(track), MM(clearance)
    ds.m_ViasMinSize, ds.m_MinThroughDrill = MM(via), MM(drill)
    ds.m_CopperEdgeClearance = MM(0.25)
    ds.m_HoleClearance = MM(hole)
    ds.m_ViasMinAnnularWidth = MM((via - drill) / 2)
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
    _stackup(path, b.layers, b.thickness)
    _net_classes(path[:-10] + ".kicad_pro", b.layers)
    with open(os.path.join(out_dir, "fp-lib-table"), "w") as f:
        f.write(LIB_TABLE)
    return path


# Net classes written into each project so the router groups nets correctly. The impedance classes
# carry starting widths from the assumed build in model.IMPEDANCE; a fabricator's stack-up replaces them.
CLASSES = [("PCIE_85R", ["PCIE_RX*", "PCIE_TX*", "PCIE_REFCLK*"], ("pair", 85)),
           ("MIPI_100R", ["CSI*", "CAM?_D?_*", "CAM?_CLK_*", "ADP_SPARE*"], ("pair", 100)),
           ("GMSL_50R", ["SIO*", "GMSL*"], ("single", 50)),
           ("POWER", ["+*", "VCAM", "CAM?_PWR", "CAM??_PWR", "CAM?_5V"], 0.25)]


def trace(ohms, layers, pair=False):
    """Outer-layer track width in mm for a single-ended or differential impedance."""
    h, er, gap = IMPEDANCE[layers]
    lo, hi = 0.04, 2.0
    for _ in range(60):
        w = (lo + hi) / 2
        z = 87 / math.sqrt(er + 1.41) * math.log(5.98 * h / (0.8 * w))
        if pair:
            z *= 2 * (1 - 0.48 * math.exp(-0.96 * gap / h))
        lo, hi = (w, hi) if z > ohms else (lo, w)
    if lo < RULES[layers][0]:
        err(f"{ohms} ohm needs a {lo:.3f} mm track, below the {layers}-layer minimum")
    return round(lo, 3)


def _net_classes(pro, layers):
    project = json.load(open(pro))
    settings = project["net_settings"]
    default = settings["classes"][0]
    settings["classes"] = [default]
    settings["netclass_patterns"] = []
    for i, (name, patterns, width) in enumerate(CLASSES):
        cls = dict(default, name=name, priority=i)
        if isinstance(width, float):
            cls["track_width"] = width
        elif width[0] == "pair":
            cls.update(diff_pair_width=trace(width[1], layers, True), diff_pair_gap=IMPEDANCE[layers][2])
        else:
            cls["track_width"] = trace(width[1], layers)
        settings["classes"].append(cls)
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


def fab(path, layers):
    """Fabrication exports into fab/<board>/: gerbers, drill files, STEP, IPC-2581 and the full rule-check
    report. The boards are not routed yet, so treat these as a rehearsal of the fabrication pipeline."""
    folder = os.path.basename(path)[:-10]
    out = os.path.join(ROOT, "fab", folder)
    os.makedirs(out, exist_ok=True)
    cu = ["F.Cu"] + [f"In{i}.Cu" for i in range(1, layers - 1)] + ["B.Cu"]
    mask = ["F.Paste", "B.Paste", "F.SilkS", "B.SilkS", "F.Mask", "B.Mask", "Edge.Cuts"]
    subprocess.run([CLI, "pcb", "export", "gerbers", "--layers", ",".join(cu + mask), "--precision", "6",
                    "-o", out, path], check=True, capture_output=True)
    subprocess.run([CLI, "pcb", "export", "drill", "--format", "excellon", "--excellon-separate-th",
                    "--generate-map", "--map-format", "gerberx2", "-o", out, path], check=True, capture_output=True)
    subprocess.run([CLI, "pcb", "drc", "--format", "json", "--severity-all", "--schematic-parity",
                    "-o", os.path.join(out, "drc.json"), path], check=True, capture_output=True)
    step = os.path.join(out, folder + ".step")
    optional = [("STEP", step, [CLI, "pcb", "export", "step", "--subst-models", "--force", "-o", step, path]),
                ("IPC-2581", os.path.join(out, folder + ".xml"),
                 [CLI, "pcb", "export", "ipc2581", "-o", os.path.join(out, folder + ".xml"), path])]
    for what, target, cmd in optional:               # report an export that silently produced nothing
        subprocess.run(cmd, check=False, capture_output=True)
        if not os.path.exists(target) or not os.path.getsize(target):
            err(f"{folder}: {what} export produced no file")
    # ODB++ is what Ansys SIwave imports directly; it needs a directory, then one archive for the report
    odb = os.path.join(out, folder + ".odb")
    if os.path.isdir(odb):
        shutil.rmtree(odb)
    subprocess.run([CLI, "pcb", "export", "odb", "-o", odb + os.sep + folder + ".tgz", path],
                   check=False, capture_output=True)
    return out


def _stackup(path, layers, thickness):
    """Write the solved layer stack into the board's setup block, in KiCad's own s-expression form
    (dielectrics are layers named "dielectric n"). KiCad's Python does not expose the stack-up editor,
    so the block is inserted after the board is saved."""
    text = open(path).read()
    if "(stackup" in text:
        return
    out = ["\t\t(stackup",
           '\t\t\t(layer "F.SilkS"\n\t\t\t\t(type "Top Silk Screen")\n\t\t\t)',
           '\t\t\t(layer "F.Paste"\n\t\t\t\t(type "Top Solder Paste")\n\t\t\t)',
           '\t\t\t(layer "F.Mask"\n\t\t\t\t(type "Top Solder Mask")\n\t\t\t\t(thickness 0.01)\n\t\t\t)']
    dielectric = 0
    for name, role, t in stackup(layers, thickness):
        if name.endswith(".Cu"):
            out += [f'\t\t\t(layer "{name}"', '\t\t\t\t(type "copper")', f"\t\t\t\t(thickness {t:g})", "\t\t\t)"]
        else:
            dielectric += 1
            out += [f'\t\t\t(layer "dielectric {dielectric}"', f'\t\t\t\t(type "{name}")',
                    f"\t\t\t\t(thickness {t:g})", '\t\t\t\t(material "FR4")']
            if name == "prepreg":
                out += [f"\t\t\t\t(epsilon_r {IMPEDANCE[layers][1]})", "\t\t\t\t(loss_tangent 0.02)"]
            out += ["\t\t\t)"]
    out += ['\t\t\t(layer "B.Mask"\n\t\t\t\t(type "Bottom Solder Mask")\n\t\t\t\t(thickness 0.01)\n\t\t\t)',
            '\t\t\t(layer "B.Paste"\n\t\t\t\t(type "Bottom Solder Paste")\n\t\t\t)',
            '\t\t\t(layer "B.SilkS"\n\t\t\t\t(type "Bottom Silk Screen")\n\t\t\t)',
            '\t\t\t(copper_finish "None")', "\t\t\t(dielectric_constraints no)", "\t\t)"]
    i = text.index("(setup\n") + len("(setup\n")
    open(path, "w").write(text[:i] + "\n".join(out) + "\n" + text[i:])
