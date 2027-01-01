#!/usr/bin/env python3
"""Cross-check the routed boards in a second EDA tool: 嘉立创EDA 专业版 (LCEDA Pro / EasyEDA Pro).

  make lceda                      every routed board
  make lceda BOARDS=uno_adp_gmsl  one board

KiCad wrote these boards and KiCad's rule check passed them, so a second, unrelated implementation
of import, connectivity and rule checking is asked the same questions. For each board this tool

  1. writes a copy of routed/<board>.kicad_pcb with the nets numbered the way KiCad 9 and older
     wrote them (the editor's KiCad importer drops every net of a KiCad 10 file),
  2. imports that copy into a LOCAL project folder under lceda/proj/ through the editor's
     documented command-line bridge,
  3. compares what arrived (layers, parts, pads, nets, tracks, vias, zone fills, outline) with
     what pcbnew reads from the original: a rule check on a board that imported wrong proves nothing,
  4. writes our own limits into the editor's rule configuration, runs its rule check, then does the
     same with the JLCPCB capability set the editor ships,
  5. compares its open connections and its netlist with ours,
  6. writes lceda_report/<board>.json and the table in lceda_report.md.

Nothing is uploaded: the tool refuses to run when the editor is in online mode, creates projects
only with the "Offline Client Local Path" form of the import call, refuses any target outside
lceda/ in this repository, and never calls an ordering function. routed/ is only read.

The editor has to be running (start the app once; its first start asks the user to register, which
is a GUI step this tool does not automate). Every editor window this tool opens is hidden, and is
closed again when the board is done.
"""
import argparse
import collections
import csv
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

from model import atomic_write

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORK = os.path.join(ROOT, "lceda")                 # gitignored: converted copies, projects, raw exports
REPORT_DIR = os.path.join(ROOT, "lceda_report")
REPORT_MD = os.path.join(ROOT, "lceda_report.md")
BIN = os.environ.get("LCEDA_PRO", "/Applications/嘉立创EDA(专业版).app/Contents/MacOS/LCEDA-Pro")
BOARDS = ["uno_adp_gmsl", "uno_adp_gmsl12", "uno_adp_hdmi", "uno_compute", "uno_som", "uno_capture"]
JLC_SET = "JLCPCB Capability(Multiple Layers Board)"

MIL = 0.0254               # mm; the editor's PCB documents are in mil with y pointing up
DRC_UNIT = 0.254           # mm; its rule check reports distances in 10 mil
UNDER = 2e-5               # mm. The editor stores a limit on a 0.0001 mil grid, so 0.095 mm reads back as
#                            0.09500108: a gap drawn exactly at our limit would then be 1 nm short of it.
#                            Every limit is entered 20 nm under ours, so "equal to the limit" still passes.
TOL = 2000                 # nm: two shapes this close are the same shape
STUB = 2600                # nm: the importer leaves out track segments shorter than about 0.1 mil
EXAMPLES = 8               # violations kept per class in the committed report

# Functions that order or submit. This tool never calls them; the test asserts they stay out of it.
FORBIDDEN = ("placePcbOrder", "placeComponentsOrder", "placeSmtComponentsOrder", "place3DShellOrder")


class LcedaError(RuntimeError):
    pass


# ---- what is safe to hand the editor -------------------------------------------------------------

def local_target(path):
    """The absolute folder a project may be created in, or LcedaError. Only folders under lceda/ in
    this repository qualify: a team or folder UUID, a URL or any path elsewhere is refused, so a typo
    can never turn a local import into a cloud project."""
    if not isinstance(path, str) or not path or "://" in path or not os.path.isabs(path):
        raise LcedaError(f"refusing project target {path!r}: not an absolute local path")
    real = os.path.realpath(path)
    if os.path.commonpath([real, os.path.realpath(WORK)]) != os.path.realpath(WORK):
        raise LcedaError(f"refusing project target {path!r}: outside {WORK}")
    return real


def kicad9_nets(text):
    """A KiCad 10 board file with its nets written the way KiCad 9 and older did.

    KiCad 10 names the net on every item, (net "GND"), and has no net table. Older files number the
    nets in a table, (net 1 "GND"), and items carry the number. The editor's importer (4.1.105) reads
    only the old form: given a KiCad 10 file it imports every pad, track, via and zone without a
    net. Nothing else in the file is touched. Returns (text, number of nets)."""
    name = r'"((?:[^"\\]|\\.)*)"'
    names = sorted(set(re.findall(r"^\t+\(net " + name + r"\)$", text, re.M)))
    code = {n: i + 1 for i, n in enumerate(names)}
    table = ['\t(net 0 "")'] + [f'\t(net {i} "{n}")' for n, i in code.items()]
    out, top, placed = [], None, False
    for line in text.split("\n"):
        m = re.match(r"^\t\((\w+)", line)
        if m:
            top = m.group(1)
            if not placed and top not in ("version", "generator", "generator_version", "general", "paper",
                                          "title_block", "layers", "setup", "property"):
                out += table
                placed = True
        m = re.match(r"^(\t+)\(net " + name + r"\)$", line)
        if m:
            ind, n = m.groups()
            if top == "footprint":
                line = f'{ind}(net {code[n]} "{n}")'
            elif top == "zone":
                line = f'{ind}(net {code[n]})\n{ind}(net_name "{n}")'
            else:
                line = f"{ind}(net {code[n]})"
        out.append(line)
    if names and not placed:
        raise LcedaError("no place found for the net table")
    return "\n".join(out), len(names)


# ---- the command-line bridge -----------------------------------------------------------------------

def cli(*args, stdin=None, timeout=900):
    """Run one bridge command; return its value, or raise LcedaError with the editor's own message."""
    if not os.path.exists(BIN):
        raise LcedaError(f"LCEDA Pro not found at {BIN}; install it or set LCEDA_PRO")
    try:
        p = subprocess.run([BIN, *args], input=stdin, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise LcedaError(f"{args[0]}: no answer from the editor in {timeout} s")
    try:
        env = json.loads(p.stdout)
    except ValueError:
        raise LcedaError(f"{' '.join(args[:2])}: no JSON answer ({p.stdout[:200]!r} {p.stderr[-300:]!r})")
    if not env.get("ok"):
        err = env.get("error") or {}
        raise LcedaError(f"{' '.join(args[:2])}: {err.get('code')}: {err.get('message')}")
    return env.get("value")


def version():
    if not os.path.exists(BIN):
        raise LcedaError(f"LCEDA Pro not found at {BIN}; install it or set LCEDA_PRO")
    out = subprocess.run([BIN, "--help"], capture_output=True, text=True, timeout=60).stdout
    return out.split("\n", 1)[0].strip()


def preflight():
    """The bridge answers and matches this client, or LcedaError saying what the user has to do."""
    d = cli("doctor")
    if not d.get("connected"):
        raise LcedaError(
            "the editor is not running, so its bridge is not reachable.\n"
            "  Start it once from the desktop:  open -a '嘉立创EDA(专业版)'\n"
            "  (first start only: finish its registration window by hand), then run this again.\n"
            "  Started from a shell without a desktop session it comes up with no window and no bridge.")
    if d.get("versionMatch") is False:
        raise LcedaError(f"bridge {d.get('bridgeVersion')} does not match this client")
    return d


class Session:
    """One hidden editor window, closed again on exit."""

    def __init__(self):
        self.id = None

    def __enter__(self):
        self.id = cli("open", "--headless", "true")["sessionId"]
        return self

    def __exit__(self, *exc):
        try:
            cli("session", "close", "--session", self.id, "--destroy", "true")
        except LcedaError as e:                      # say so: a leaked window keeps a renderer alive
            print(f"  WARNING: session {self.id} not closed: {e}", file=sys.stderr)
        return False

    def run(self, js, args=None, timeout=600):
        """Run JavaScript in the editor. ok only means the code ran, so the snippets throw on failure."""
        cmd = ["invoke", "--session", self.id, "--ext-uuid", "eda", "--timeout", str(timeout * 1000), "--code-file", "-"]
        if args is not None:
            cmd += ["--args", json.dumps(args)]
        return cli(*cmd, stdin=js, timeout=timeout + 30)


# JavaScript run inside the editor. Every name used here was read from `LCEDA-Pro doc api` of
# 4.1.105; the editor's own guide asks for exactly that, because the API still changes.
JS_ENV = """
const e = eda.sys_Environment;
return { client: await e.isClient(), online: await e.isOnlineMode(), halfOffline: await e.isHalfOfflineMode(),
         offline: await e.isOfflineMode(), version: await e.getEditorCurrentVersion() };
"""

JS_IMPORT = """
const a = __CLI__.args;
if (await eda.sys_Environment.isOnlineMode()) throw new Error('editor is in online mode: refusing to import');
const raw = await eda.sys_FileSystem.readFileFromFileSystem(a.src);
if (!raw) throw new Error('cannot read ' + a.src);
// the importer takes the project name from the file name, and fails silently on a name with a path in it
const file = new File([await raw.arrayBuffer()], a.name);
const r = await eda.sys_FileManager.importProjectByProjectFile(file, 'KiCad', { importOption: 'ImportDocument' },
  { operation: 'Offline Client Local Path', folderPath: a.dst, fileFormat: 'eprj3' });
if (!r || !r.uuid) throw new Error('import returned nothing');
return r;
"""

JS_OPEN = """
const a = __CLI__.args;
if (!await eda.dmt_Project.openProject(a.project)) throw new Error('cannot open project');
await eda.dmt_Project.waitForReady(a.project, 120000);
const info = await eda.dmt_Project.getCurrentProjectInfo();
const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
if (pcbs.length !== 1) throw new Error('expected one PCB, found ' + pcbs.length);
const tab = await eda.dmt_EditorControl.openDocument(pcbs[0].uuid);
if (!tab) throw new Error('cannot open the PCB document');
let state = '';
for (let i = 0; i < 600; i++) {
  state = await eda.dmt_EditorControl.getDocumentReadyState(tab);
  if (state === 'ready') break;
  await new Promise(r => setTimeout(r, 500));
}
if (state !== 'ready') throw new Error('PCB document not ready: ' + state);
return { project: info.friendlyName, pcb: pcbs[0], tab };
"""

JS_INVENTORY = """
const out = {};
const layers = await eda.pcb_Layer.getAllLayers();
out.layers = layers.filter(l => l.layerStatus !== 0).map(l => ({ id: l.id, name: l.name, type: l.type }));
out.stackup = (await eda.pcb_Layer.getStackup()).layers.map(l => ({ id: l.layerId, name: l.layerName, kind: l.kind, t: l.thickness }));
out.nets = await eda.pcb_Net.getAllNetsName();
out.netClasses = await eda.pcb_Drc.getAllNetClasses();
out.diffPairs = await eda.pcb_Drc.getAllDifferentialPairs();
out.components = (await eda.pcb_PrimitiveComponent.getAll()).map(c => ({
  id: c.primitiveId, ref: c.designator, layer: c.layer, x: c.x, y: c.y, rot: c.rotation,
  pads: c.pads.map(p => ({ id: p.primitiveId, num: p.padNumber, net: p.net })) }));
out.pads = (await eda.pcb_PrimitivePad.getAll()).map(p => ({
  id: p.primitiveId, layer: p.layer, num: p.padNumber, x: p.x, y: p.y, rot: p.rotation, shape: p.pad, net: p.net,
  hole: p.hole, plated: p.metallization }));
out.vias = (await eda.pcb_PrimitiveVia.getAll()).map(v => ({ id: v.primitiveId, type: v.viaType, span: v.designRuleBlindViaName }));
// area of a path: straight runs by the shoelace sum, an arc as its chord plus the circular segment
const area = (p) => {
  if (p[0] === 'CIRCLE') return Math.PI * p[3] * p[3];
  if (p[0] === 'R') return p[3] * p[4];
  let s = 0, x = p[0], y = p[1], i = 2, cmd = 'L';
  const x0 = x, y0 = y;
  const edge = (nx, ny) => { s += x * ny - nx * y; x = nx; y = ny; };
  while (i < p.length) {
    if (typeof p[i] === 'string') { cmd = p[i]; i++; continue; }
    if (cmd === 'L') { edge(p[i], p[i + 1]); i += 2; } else if (cmd === 'ARC' || cmd === 'CARC') {
      const ang = p[i] * Math.PI / 180, nx = p[i + 1], ny = p[i + 2], ch = Math.hypot(nx - x, ny - y);
      const r = Math.abs(ang) > 1e-9 ? ch / (2 * Math.sin(Math.abs(ang) / 2)) : 0;
      s += Math.sign(ang) * r * r * (Math.abs(ang) - Math.sin(Math.abs(ang)));
      edge(nx, ny); i += 3;
    } else throw new Error('path command ' + cmd);
  }
  edge(x0, y0);
  return s / 2;
};
out.pours = (await eda.pcb_PrimitivePour.getAll()).map(p => ({ id: p.primitiveId, layer: p.layer, net: p.net, name: p.pourName }));
out.poured = (await eda.pcb_PrimitivePoured.getAll()).map(p => {
  const pieces = [];
  for (const f of p.pourFills) if (f.fill)
    for (const poly of f.path.complexPolygon) pieces.push([Math.round(area(poly) * 1e4) / 1e4, poly[1], poly[2]]);
  return { pour: p.pourPrimitiveId, layer: p.layer, pieces };
});
const reg = {};
for (const r of await eda.pcb_PrimitiveRegion.getAll()) {
  const k = r.layer + ':' + JSON.stringify(r.ruleType);
  reg[k] = (reg[k] || 0) + 1;
}
out.regions = reg;
out.outline = (await eda.pcb_PrimitivePolyline.getAll(undefined, 11)).map(p => p.polygon.polygon);
out.fills = (await eda.pcb_PrimitiveFill.getAll()).length;
const rats = []; let cursor;
for (;;) {
  const page = await eda.pcb_Document.getRatlines(cursor ? { limit: 500, cursor } : { limit: 500 });
  for (const r of page.items) rats.push({ net: r.net, a: [r.start.x, r.start.y], b: [r.end.x, r.end.y], len: r.length });
  if (!page.hasMore) break;
  cursor = page.nextCursor;
}
out.ratlines = rats;
out.ratlineStatus = await eda.pcb_Document.getCalculatingRatlineStatus();
const text = async (f) => f ? await f.text() : null;
out.info = await text(await eda.pcb_ManufactureData.getPcbInfoFile('info'));
out.netlist = await eda.pcb_Net.getNetlist('JLCEDA');
out.ipc356 = await text(await eda.pcb_ManufactureData.getIpcD356AFile('board'));
out.rules = await eda.pcb_Drc.getCurrentRuleConfiguration();
out.jlc = await eda.pcb_Drc.getRuleConfiguration(__CLI__.args.jlc);
out.dfm = await eda.pcb_Dfm.getDfmAvailability();
return out;
"""

JS_SET_RULES = """
// overwriteCurrentRuleConfiguration takes the `config` member of what getCurrentRuleConfiguration returns
if (!await eda.pcb_Drc.overwriteCurrentRuleConfiguration(__CLI__.args.config)) throw new Error('rule configuration rejected');
return (await eda.pcb_Drc.getCurrentRuleConfiguration()).config;
"""

JS_DRC = """
// The answer of a large board is over the bridge's 8 MB limit, so the full result goes to a file.
let r;
try {
  r = await eda.pcb_Drc.checkDetailed({ includeGroups: true });
} catch (e) {
  return { state: 'error', error: String(e && e.message || e), code: e && e.code };
}
const file = new File([JSON.stringify(r)], 'drc.json');
if (!await eda.sys_FileSystem.saveFileToFileSystem(__CLI__.args.out, file)) throw new Error('cannot write ' + __CLI__.args.out);
return { state: r.state, totalCount: r.totalCount, failedItems: r.failedItems, written: r.violations.length };
"""


# ---- our side: what pcbnew reads from the original -------------------------------------------------

def kicad_facts(path):
    """The routed board as pcbnew reads it, in nanometres, KiCad's coordinates."""
    import pcbnew
    b = pcbnew.LoadBoard(path)
    b.BuildConnectivity()
    name = b.GetLayerName
    ds = b.GetDesignSettings()
    copper = [name(x) for x in b.GetEnabledLayers().CuStack()]
    f = dict(layers=copper, comps={}, pads=[], tracks=[], vias=[], zones=[], keepouts=0, graphics_on_copper=0)
    for fp in b.GetFootprints():
        p = fp.GetPosition()
        f["comps"][fp.GetReference()] = (p.x, p.y, "B" if fp.IsFlipped() else "F")
        f["keepouts"] += sum(len(z.GetLayerSet().CuStack()) for z in fp.Zones())
        for pad in fp.Pads():
            cu = [x for x in pad.GetLayerSet().CuStack()]
            if not cu:
                continue                              # a paste or mask aperture, not a pad
            q = pad.GetPosition()
            s = pad.GetSize(cu[0])
            f["pads"].append(dict(ref=fp.GetReference(), num=pad.GetNumber(), net=pad.GetNetname(), x=q.x, y=q.y,
                                  w=s.x, h=s.y, shape=pad.ShowPadShape(cu[0]), drill=pad.GetDrillSize().x,
                                  side="B" if name(cu[0]) == "B.Cu" else "F" if len(cu) == 1 else "*"))
        f["graphics_on_copper"] += sum(1 for g in fp.GraphicalItems() if g.IsOnCopperLayer())
    for t in b.GetTracks():
        if t.Type() == pcbnew.PCB_VIA_T:
            p = t.GetPosition()
            f["vias"].append(dict(x=p.x, y=p.y, net=t.GetNetname(), drill=t.GetDrillValue(), dia=t.GetWidth(t.TopLayer()),
                                  through=t.GetViaType() == pcbnew.VIATYPE_THROUGH, top=name(t.TopLayer()),
                                  bottom=name(t.BottomLayer()), filled=t.GetFillingMode() == pcbnew.FILLING_MODE_FILLED))
        else:
            a, e = t.GetStart(), t.GetEnd()
            f["tracks"].append(dict(layer=name(t.GetLayer()), net=t.GetNetname(), w=t.GetWidth(), a=(a.x, a.y), b=(e.x, e.y),
                                    arc=t.Type() == pcbnew.PCB_ARC_T))
    for z in b.Zones():
        if z.GetIsRuleArea():
            f["keepouts"] += len(z.GetLayerSet().CuStack())      # the editor has one region per layer
            continue
        for layer in z.GetLayerSet().Seq():
            poly = z.GetFilledPolysList(layer)
            f["zones"].append(dict(layer=name(layer), net=z.GetNetname(), area=poly.Area() / 1e12, pieces=poly.OutlineCount(),
                                   clearance=z.GetLocalClearance() or 0,
                                   cutouts=z.Outline().OutlineCount() - 1 + sum(z.Outline().HoleCount(i)
                                                                                for i in range(z.Outline().OutlineCount()))))
    f["graphics_on_copper"] += sum(1 for g in b.GetDrawings() if g.IsOnCopperLayer())
    xs, ys = [], []
    for g in b.GetDrawings():
        if g.GetLayer() == pcbnew.Edge_Cuts:
            for p in (g.GetStart(), g.GetEnd()):
                xs.append(p.x)
                ys.append(p.y)
    f["outline"] = (min(xs), min(ys), max(xs), max(ys)) if xs else None
    holes = [(v["x"], v["y"], v["drill"], f"via [{v['net']}]") for v in f["vias"]]
    holes += [(p["x"], p["y"], p["drill"], f"{p['ref']}.{p['num']}") for p in f["pads"] if p["drill"] > 0]
    limit = ds.m_HoleToHoleMin
    f["hole_pairs"] = sorted(
        (round((d - (a[2] + c[2]) / 2) / 1e6, 4), round((a[0] + c[0]) / 2e6, 4), round((a[1] + c[1]) / 2e6, 4), f"{a[3]} and {c[3]}")
        for i, a in enumerate(holes) for c in holes[i + 1:]
        if abs(a[0] - c[0]) < 2e6 and abs(a[1] - c[1]) < 2e6
        for d in [((a[0] - c[0]) ** 2 + (a[1] - c[1]) ** 2) ** 0.5] if 0 < d - (a[2] + c[2]) / 2 < limit - 1)
    inside = 0.0
    areas = [z for z in b.Zones() if z.GetIsRuleArea()] + [z for fp in b.GetFootprints() for z in fp.Zones()]
    for area in areas:
        if not area.GetDoNotAllowZoneFills():
            continue
        for z in b.Zones():
            for layer in ([] if z.GetIsRuleArea() else z.GetLayerSet().Seq()):
                if area.IsOnLayer(layer):
                    fill = pcbnew.SHAPE_POLY_SET(z.GetFilledPolysList(layer))
                    fill.BooleanIntersection(pcbnew.SHAPE_POLY_SET(area.Outline()))
                    inside += fill.Area() / 1e12
    f["fill_in_keepout"] = inside
    f["nets"] = sorted({n.GetNetname() for n in b.GetNetInfo().NetsByName().values() if n.GetNetname()})
    f["open"] = b.GetConnectivity().GetUnconnectedCount(False)
    return f


def kicad_drc(path, out):
    """KiCad's own rule check at every severity (the release gate looks at errors only).
    Returns (report, {net: open connections})."""
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import kicad
    subprocess.run([kicad.CLI, "pcb", "drc", "--format", "json", "--severity-all", "-o", out, path], capture_output=True,
                   timeout=1800)
    if not os.path.exists(out):
        raise SystemExit(f"kicad-cli pcb drc wrote no report for {path}")
    try:
        with open(out, encoding="utf-8") as f:
            report = json.load(f)
    except (OSError, ValueError) as e:
        raise SystemExit(f"kicad-cli pcb drc wrote a report for {path} that cannot be read: {e}") from None
    nets = collections.Counter()
    for u in report.get("unconnected_items", []):
        m = re.search(r"\[(.*?)\]", u["items"][0]["description"])
        nets[m.group(1) if m else "?"] += 1
    return report, dict(nets)


def our_rules(pro_path, zone_clearance=0.0):
    """Our limits for one board, in mm, from its KiCad project: what KiCad's rule check enforced."""
    try:
        with open(pro_path, encoding="utf-8") as f:
            pro = json.load(f)
    except (OSError, ValueError) as e:
        raise SystemExit(f"KiCad project {pro_path} cannot be read: {e}") from None
    r = pro["board"]["design_settings"]["rules"]
    classes = pro["net_settings"]["classes"]
    clearance = max([r["min_clearance"]] + [c["clearance"] for c in classes])
    return dict(clearance=clearance, zone=max(clearance, zone_clearance), edge=r["min_copper_edge_clearance"],
                hole=r["min_hole_clearance"], hole_to_hole=r["min_hole_to_hole"], track=r["min_track_width"],
                via=r["min_via_diameter"], drill=r["min_through_hole_diameter"], annular=r["min_via_annular_width"],
                classes=sorted(c["name"] for c in classes),
                patterns=[(p["netclass"], p["pattern"]) for p in pro["net_settings"].get("netclass_patterns", [])])


# Rules of ours the editor's rule configuration has no place for, and where they are checked instead.
UNMAPPED = [
    ("annular ring 0.05 mm", "no ring rule that the API can fill in (its 'Pad Hole Ring' analysis list is empty and "
                             "undocumented); only implied by the minimum via diameter and drill. Checked by tools/fab_release.py"),
    ("track width per net class and layer (.kicad_dru)", "one minimum width for the whole board; the impedance widths are "
                                                         "'opt' values KiCad does not enforce either. Checked by tools/si_audit.py"),
    ("net classes and their patterns", "kept in .kicad_pro, which the importer does not read; nothing arrives"),
    ("differential pairs, gap and skew", "no pairs arrive, so its pair rules check nothing. Checked by tools/tune_pairs.py"),
    ("zone clearance, thermal relief, minimum fill width", "fills are imported as drawn, not re-poured: its zone-to-copper "
                                                           "spacing is checked against the larger of zone and net clearance"),
    ("solder-mask sliver, paste on small pads", "no such check (its DFM analysis is only in the private build). "
                                                "KiCad's rule check and tools/fab_release.py"),
    ("filled and capped vias (via in pad)", "the importer drops the attribute; a via in a pad is not flagged"),
    ("keep-out rule areas", "arrive as regions, but with a different prohibit set; see the import notes"),
    ("courtyard overlap, silk, text height", "not mapped; placement is checked by tools/gen.py and KiCad"),
]


def _safe_spacing(cfg):
    sets = cfg["Spacing"]["Safe Spacing"]
    if len(sets) != 1:
        raise LcedaError(f"expected one spacing table, found {sorted(sets)}")
    return next(iter(sets.values()))


def ours_config(cfg, r):
    """The board's rule configuration with our limits written in. Returns (config, {label: mm})."""
    cfg = json.loads(json.dumps(cfg))
    t = _safe_spacing(cfg)
    rows, cols, content = t["row"], t["column"], t["tables"]["1"]["content"]
    for i, row in enumerate(rows):
        for j in range(len(content[i])):
            pair = (row, cols[j])
            if "Board Outline" in pair and row != "Hole":
                v = r["edge"]                       # copper to the board edge
            elif row == "Hole":
                v = 0 if cols[j] == "Board Outline" else r["hole"]     # a hole to copper of another net
            elif "Copper/Plane Zone" in pair:
                v = r["zone"]
            else:
                v = r["clearance"]
            content[i][j] = max(0, v - UNDER)
    cfg["Spacing"]["Other Spacing"]["otherClearance"]["form"].update(
        hole2Hole=r["hole_to_hole"] - UNDER, thru2Smd=0, device2device=0)
    track = next(iter(cfg["Physics"]["Track"].values()))["form"]["data"]["1"]
    track["minValue"] = r["track"] - UNDER
    via = cfg["Physics"]["Via Size"]["viaSize"]["form"]
    via["viaOuterdiameterMin"] = r["via"] - UNDER         # "outer" is the land,
    via["viaInnerdiameterMin"] = r["drill"] - UNDER       # "inner" the drill: proved by tools/lceda_check.py --selftest
    return cfg, dict(clearance=r["clearance"], zone_to_copper=r["zone"], copper_to_edge=r["edge"], hole_to_copper=r["hole"],
                     hole_to_hole=r["hole_to_hole"], min_track=r["track"], min_via_land=r["via"], min_drill=r["drill"])


def jlc_config(cfg, system):
    """The board's rule configuration with the numbers of the editor's own JLCPCB capability set.
    The shipped set is in an older layout than a board's configuration and the API refuses it as it
    is, so its numbers are copied field by field. Returns (config, {label: mm})."""
    cfg = json.loads(json.dumps(cfg))
    s = system["config"]
    src = s["Spacing"]["Safe Spacing"]["copperThickness1oz"]
    t = _safe_spacing(cfg)
    if src["row"] != t["row"] or src["column"] != t["column"]:
        raise LcedaError("the JLCPCB spacing table has other rows than the board's")
    under = lambda v: max(0, v - UNDER)              # as for ours: a 0.2 mm drill must pass a 0.2 mm minimum
    t["tables"]["1"]["content"] = [[under(v) for v in row] for row in src["table"]]
    other = s["Spacing"]["Other Spacing"]["otherClearance"]["form"]
    cfg["Spacing"]["Other Spacing"]["otherClearance"]["form"].update({q: under(v) for q, v in other.items()})
    width = s["Physics"]["Track"]["copperThickness1oz"]["form"]["strokeWidthMin"]
    next(iter(cfg["Physics"]["Track"].values()))["form"]["data"]["1"]["minValue"] = under(width)
    sv, via = s["Physics"]["Via Size"]["viaSize"]["form"], cfg["Physics"]["Via Size"]["viaSize"]["form"]
    for q in ("viaOuterdiameterMin", "viaInnerdiameterMin"):
        via[q] = under(sv[q])
    tb = src["table"]
    return cfg, dict(track_to_track=tb[0][0], pad_to_track=tb[1][0], via_to_track=tb[5][0], zone_to_copper=tb[7][0],
                     copper_to_edge=tb[11][0], hole_to_copper=tb[12][0], hole_to_hole=other["hole2Hole"],
                     min_track=width, min_via_land=sv["viaOuterdiameterMin"], min_drill=sv["viaInnerdiameterMin"])


def _numbers(cfg):
    """Every number of a rule configuration that this tool writes, flat, for the read-back comparison."""
    out = [v for row in _safe_spacing(cfg)["tables"]["1"]["content"] for v in row]
    f = cfg["Spacing"]["Other Spacing"]["otherClearance"]["form"]
    via = cfg["Physics"]["Via Size"]["viaSize"]["form"]
    out += [f["hole2Hole"], f["thru2Smd"], next(iter(cfg["Physics"]["Track"].values()))["form"]["data"]["1"]["minValue"],
            via["viaOuterdiameterMin"], via["viaInnerdiameterMin"]]
    return out


def set_rules(s, cfg):
    """Write a rule configuration and prove it took: the editor is asked for it back and every number
    compared. Its API accepts a wrong shape with `false` and leaves the old rules in force."""
    back = s.run(JS_SET_RULES, dict(config=cfg))
    want, got = _numbers(cfg), _numbers(back)
    worst = max(abs(a - b) for a, b in zip(want, got))
    if len(want) != len(got) or worst > UNDER / 2:
        raise LcedaError(f"rule configuration read back differently (worst {worst * 1e6:.0f} nm)")
    return worst


# ---- what arrived -------------------------------------------------------------------------------------

def read_doc(path):
    """The records of an .epcb2 log document: {type: {id: data}}, the highest ticket of each id."""
    best = {}
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except (OSError, UnicodeDecodeError) as e:
        raise LcedaError(f"{path} cannot be read: {e}") from None
    for line in lines:
        head, sep, body = line.rstrip("\n").partition("||")
        if not sep:
            continue
        try:
            h = json.loads(head)
        except ValueError as e:
            raise LcedaError(f"{os.path.basename(path)}: a record header is not JSON: {e}") from None
        body = body[:-1] if body.endswith("|") else body
        key = (h.get("type"), json.dumps(h.get("id")))
        if key not in best or h.get("ticket", 0) >= best[key][0]:
            best[key] = (h.get("ticket", 0), json.loads(body) if body else "")
    out = collections.defaultdict(dict)
    for (typ, ident), (_, data) in best.items():
        if data != "":
            out[typ][json.loads(ident)] = data
    return out


def nm(mil):
    return round(mil * 25400)


def to_kicad(x_mil, y_mil):
    """Editor coordinates (mil, y up) as KiCad millimetres."""
    return round(x_mil * MIL, 4), round(-y_mil * MIL, 4)


def layer_names(inv):
    """{editor layer id: KiCad layer name} for the copper layers."""
    out = {}
    for l in inv["layers"]:
        if l["type"] == "SIGNAL" or l["type"] == "PLANE":
            out[l["id"]] = {"Top Layer": "F.Cu", "Bottom Layer": "B.Cu"}.get(l["name"], l["name"])
    return out


def _match(ours, theirs, tol=TOL):
    """Pair up two lists of (key, payload). A key is a group (compared exactly) followed by integers in
    nm: exact matches first, then anything within tol. Returns (pairs, only ours, only theirs)."""
    index = collections.defaultdict(list)
    for k, v in theirs:
        index[k].append(v)
    pairs, left = [], []
    for k, v in ours:
        if index.get(k):
            pairs.append((v, index[k].pop()))
        else:
            left.append((k, v))
    rest = [(k, v) for k, vs in index.items() for v in vs]
    only = []
    for k, v in left:
        hit = next((i for i, (k2, _) in enumerate(rest)
                    if k[0] == k2[0] and len(k) == len(k2) and all(abs(a - b) <= tol for a, b in zip(k[1:], k2[1:]))), None)
        if hit is None:
            only.append(v)
        else:
            pairs.append((v, rest.pop(hit)[1]))
    return pairs, only, [v for _, v in rest]


def compare(k, inv, doc):
    """What the import kept and what it lost or changed. Returns (rows, lost, ids) where rows are
    (what, ours, theirs, same?), lost is a list of sentences, ids maps editor ids to a description."""
    rows, lost, ids = [], [], {}
    names = layer_names(inv)
    code = {n: i for i, n in enumerate(sorted(set(names.values()) | set(k["layers"])))}

    stack = [names.get(l["id"]) for l in inv["stackup"] if l["kind"] == "copper"]
    rows.append(("copper layers, top to bottom", " ".join(k["layers"]), " ".join(str(x) for x in stack), stack == k["layers"]))

    theirs = {c["ref"]: c for c in inv["components"]}
    moved = [r for r, (x, y, side) in k["comps"].items() if r in theirs and (
        abs(nm(theirs[r]["x"]) - x) > TOL or abs(nm(-theirs[r]["y"]) - y) > TOL or (theirs[r]["layer"] == 2) != (side == "B"))]
    rows.append(("parts", len(k["comps"]), len(inv["components"]),
                 set(theirs) == set(k["comps"]) and len(inv["components"]) == len(k["comps"]) and not moved))
    if moved:
        lost.append(f"{len(moved)} parts at another position or side, first {moved[:5]}")

    owner = {}
    for c in inv["components"]:
        for p in c["pads"]:
            owner[c["id"] + p["id"]] = c["ref"]
    tp = []
    for p in inv["pads"]:
        ref = owner.get(p["id"], "?")
        ids[p["id"]] = f"{ref}.{p['num']} [{p['net']}]"
        tp.append((((ref, p["num"]), nm(p["x"]), nm(-p["y"])), dict(p, ref=ref)))
    kp = [(((p["ref"], p["num"]), p["x"], p["y"]), p) for p in k["pads"]]
    # the API rounds a pad position to 0.1 mil (2.5 um), so pads are paired within that, not within TOL
    pairs, only_k, only_t = _match(kp, tp, 2600)
    net_diff = [(a["ref"], a["num"], a["net"], b["net"]) for a, b in pairs if a["net"] != b["net"]]
    size_diff, custom = [], 0
    for a, b in pairs:
        sh = b["shape"]
        if a["shape"] == "Custom shape" or not sh or sh[0] not in ("RECT", "ELLIPSE", "OVAL"):
            custom += 1
            continue
        if sorted((nm(sh[1]), nm(sh[2]))) != sorted((a["w"], a["h"])) and \
                max(abs(x - y) for x, y in zip(sorted((nm(sh[1]), nm(sh[2]))), sorted((a["w"], a["h"])))) > 2600:
            size_diff.append((a["ref"], a["num"], a["w"] / 1e6, a["h"] / 1e6, sh))
    rows.append(("copper pads", len(k["pads"]), len(inv["pads"]), not only_k and not only_t))
    rows.append(("pads on another net", 0, len(net_diff), not net_diff))
    rows.append(("pads of another size (plain shapes)", 0, len(size_diff), not size_diff))
    if only_k or only_t:
        lost.append(f"pads: {len(only_k)} of ours did not arrive (first {[(p['ref'], p['num']) for p in only_k[:5]]}), "
                    f"{len(only_t)} arrived that we do not have")
    if net_diff:
        lost.append(f"{len(net_diff)} pads arrived on another net, first {net_diff[:5]}")
    if size_diff:
        lost.append(f"{len(size_diff)} pads arrived with another size, first {size_diff[:3]}")
    if custom:
        lost.append(f"{custom} pads have a custom outline whose shape this tool does not compare")

    rows.append(("nets", len(k["nets"]), len([n for n in inv["nets"] if n]), sorted(n for n in inv["nets"] if n) == k["nets"]))

    kt, tt, loose = [], [], 0
    for t in k["tracks"]:
        a, b = sorted((t["a"], t["b"]))
        kt.append(((code[t["layer"]], *a, *b, t["w"]), t))
    for i, l in doc["LINE"].items():
        if l["layerId"] not in names:
            continue
        net = l.get("netName") or ""
        ids[i] = f"track [{net}] on {names[l['layerId']]}"
        if not net:
            loose += 1
        a, b = sorted(((nm(l["startX"]), nm(-l["startY"])), (nm(l["endX"]), nm(-l["endY"]))))
        tt.append(((code[names[l["layerId"]]], *a, *b, nm(l["width"])), dict(net=net, id=i)))
    pairs, only_k, only_t = _match(kt, tt)
    wrong = [(a["net"], b["net"]) for a, b in pairs if a["net"] != b["net"]]
    # The importer leaves out segments shorter than about 0.1 mil. Such a stub adds no copper when both
    # its ends sit on the end of a same-net track at least as wide that did arrive; anything else is a loss.
    ends = collections.defaultdict(list)
    for a, _ in pairs:
        for q in (a["a"], a["b"]):
            ends[(a["layer"], a["net"])].append((q, a["w"]))

    for p in k["pads"]:                               # a pad or a via covers a stub that ends at its centre
        for layer in (k["layers"] if p["side"] == "*" else ["F.Cu" if p["side"] == "F" else "B.Cu"]):
            ends[(layer, p["net"])].append(((p["x"], p["y"]), min(p["w"], p["h"])))
    for v in k["vias"]:
        for layer in k["layers"]:
            ends[(layer, v["net"])].append(((v["x"], v["y"]), v["dia"]))

    def covered(t):
        return all(any(abs(q[0] - e[0]) <= STUB and abs(q[1] - e[1]) <= STUB and w >= t["w"] for e, w in ends[(t["layer"], t["net"])])
                   for q in (t["a"], t["b"]))
    length = lambda t: ((t["a"][0] - t["b"][0]) ** 2 + (t["a"][1] - t["b"][1]) ** 2) ** 0.5
    stubs = [t for t in only_k if length(t) <= STUB and covered(t)]
    real = [t for t in only_k if not (length(t) <= STUB and covered(t))]
    rows.append(("track segments", len(kt), len(tt) if not stubs else f"{len(tt)} + {len(stubs)} stubs under 2.6 um left out",
                 not real and not only_t and not wrong))
    if stubs:
        t = max(stubs, key=length)
        lost.append(f"{len(stubs)} track segments shorter than {STUB / 1000:g} um were not imported. No copper is lost: both ends of "
                    f"each lie on the end of a same-net track, or the centre of a pad or via, at least as wide. "
                    f"Longest: {length(t) / 1000:.1f} um, [{t['net']}] at "
                    f"({t['a'][0] / 1e6:.4f}, {t['a'][1] / 1e6:.4f}) on {t['layer']}")
    if real:
        lost.append(f"{len(real)} track segments did not arrive, first "
                    + "; ".join(f"[{t['net']}] {t['layer']} ({t['a'][0] / 1e6:.4f}, {t['a'][1] / 1e6:.4f}), "
                                f"{length(t) / 1e6:.4f} mm long" for t in real[:5]))
    if only_t:
        lost.append(f"{len(only_t)} track segments arrived that we do not have")
    if wrong or loose:
        lost.append(f"{len(wrong)} track segments on another net, {loose} with no net")
    if any(t["arc"] for t in k["tracks"]):
        lost.append("the board has arc tracks; they are compared by their end points only")

    kv = [((0, v["x"], v["y"]), v) for v in k["vias"]]
    tv = []
    api = {v["id"]: v for v in inv["vias"]}
    for i, v in doc["VIA"].items():
        ids[i] = f"via [{v.get('netName', '')}]"
        tv.append(((0, nm(v["centerX"]), nm(-v["centerY"])), dict(v, id=i, span=api.get(i, {}).get("span"))))
    pairs, only_k, only_t = _match(kv, tv)
    bad = [(a, b) for a, b in pairs if a["net"] != (b.get("netName") or "") or abs(a["drill"] - nm(b["holeDiameter"])) > 10
           or abs(a["dia"] - nm(b["viaDiameter"])) > 10]
    rows.append(("vias", len(kv), len(tv), not only_k and not only_t and not bad))
    if only_k or only_t or bad:
        lost.append(f"vias: {len(only_k)} missing, {len(only_t)} extra, {len(bad)} with another net, land or drill")
    blind_k = [a for a in k["vias"] if not a["through"]]
    blind_t = [b for _, b in pairs if b["viaType"] != "NORMAL"]
    spans_k = collections.Counter(f"{a['top']}-{a['bottom']}" for a in blind_k)
    spans_t = collections.Counter(str(b.get("span") or b.get("ruleName") or b["viaType"]) for b in blind_t)
    as_through = [a for a, b in pairs if not a["through"] and b["viaType"] == "NORMAL"]
    rows.append(("blind vias", len(blind_k), len(blind_t), len(blind_k) == len(blind_t)))
    if blind_k:
        if as_through:
            lost.append(f"{len(as_through)} blind vias ({dict(spans_k)}) arrived as THROUGH vias: in the editor they have a land "
                        f"and a hole on every layer, e.g. [{as_through[0]['net']}] at "
                        f"({as_through[0]['x'] / 1e6:.3f}, {as_through[0]['y'] / 1e6:.3f}). Its rule check then sees copper and "
                        f"drill hits on the layers below the blind span that do not exist on our board")
        else:
            lost.append(f"blind vias arrived as blind: ours {dict(spans_k)}, theirs {dict(spans_t)}")
    filled = sum(1 for a in k["vias"] if a["filled"])
    rows.append(("filled and capped vias", filled, 0, filled == 0))
    if filled:
        lost.append(f"{filled} vias are marked filled and capped (via in pad); the editor has no such attribute and imports "
                    f"them as plain vias")

    pour_of = {p["id"]: p for p in inv["pours"]}
    for p in inv["pours"]:
        ids[p["id"]] = f"zone [{p['net']}] on {names.get(p['layer'], p['layer'])}"
    kz = collections.Counter()
    tz = collections.Counter()
    for z in k["zones"]:
        kz[(z["layer"], z["net"])] += z["area"]
    seen, twice = set(), 0
    for p in inv["poured"]:
        src = pour_of.get(p["pour"], {})
        key = (names.get(p["layer"], p["layer"]), src.get("net", "?"))
        shape = (key, tuple(sorted(map(tuple, p["pieces"]))))      # each piece: area and where its path starts
        if shape in seen:                             # the same fill, piece for piece, under a second pour
            twice += 1
            continue
        seen.add(shape)
        tz[key] += abs(sum(a for a, _, _ in p["pieces"])) * (10 * MIL) ** 2          # a fill's path is in 10 mil
    cutouts = sum(z["cutouts"] for z in k["zones"])
    off = [(key, round(kz[key], 3), round(tz[key], 3)) for key in sorted(set(kz) | set(tz), key=str)
           if abs(kz[key] - tz[key]) > 0.02 * max(kz[key], tz[key], 0.05)]
    rows.append(("zones (layer, net)", len(k["zones"]),
                 len(inv["pours"]) if not twice else f"{len(inv['pours']) - twice} + {twice} imported twice",
                 len(k["zones"]) == len(inv["pours"]) - twice and twice == cutouts))
    if twice:
        lost.append(f"{twice} zone arrived as two: our zone outline has a cut-out ({cutouts} such on the board), the importer makes "
                    f"the cut-out a second zone of the same net and gives both the whole fill. The fill itself is ours, piece for "
                    f"piece, so the copper is unchanged and is counted once here; re-pouring in the editor would fill the cut-out")
    rows.append(("zone fill area, mm2", round(sum(kz.values()), 2), round(sum(tz.values()), 2), not off))
    if off:
        lost.append(f"{len(off)} zone fills differ in area by more than 2 % (layer, net, ours, theirs mm2): {off[:6]}")

    regions = sum(inv["regions"].values())
    rows.append(("keep-out areas", k["keepouts"], regions, k["keepouts"] == regions))
    if k["keepouts"] != regions:
        lost.append(f"keep-out areas: {k['keepouts']} of ours (counted per copper layer) became {regions} regions")
    empty = sum(n for key, n in inv["regions"].items() if key.endswith(":[]"))
    if empty:
        lost.append(f"{empty} keep-out regions arrived prohibiting nothing: ours forbid vias only, and the importer keeps "
                    f"only 'no tracks' (5) and 'no pours' (7). By layer and prohibit set: {inv['regions']}")

    if k["outline"] and inv["outline"]:
        xs = [v for p in inv["outline"] for i, v in enumerate(_points(p)) if i % 2 == 0]
        ys = [v for p in inv["outline"] for i, v in enumerate(_points(p)) if i % 2 == 1]
        box = (nm(min(xs)), nm(-max(ys)), nm(max(xs)), nm(-min(ys)))
        same = all(abs(a - b) <= TOL for a, b in zip(box, k["outline"]))
        fmt = lambda b: f"{(b[2] - b[0]) / 1e6:.3f} x {(b[3] - b[1]) / 1e6:.3f} at ({b[0] / 1e6:.3f}, {b[1] / 1e6:.3f})"
        rows.append(("board outline, mm", fmt(k["outline"]), fmt(box), same))
    else:
        rows.append(("board outline", "present" if k["outline"] else "none", "present" if inv["outline"] else "none", False))
    return rows, lost, ids


def _points(path):
    """The coordinates of a path, without its command names and arc angles."""
    out, i, cmd = list(path[:2]), 2, "L"
    while i < len(path):
        if isinstance(path[i], str):
            cmd = path[i]
            i += 1
        elif cmd == "L":
            out += path[i:i + 2]
            i += 2
        else:                                  # ARC / CARC: angle, x, y
            out += path[i + 1:i + 3]
            i += 3
    return out


def netlist_diff(k, netlist_text):
    """Net membership, pad by pad: ours against the netlist the editor exports."""
    data = json.loads(netlist_text)
    theirs = set()
    for c in data["components"].values():
        ref = c["props"].get("Designator", "?")
        for num, pin in c["pinInfoMap"].items():
            theirs.add((ref, str(pin.get("number", num)), pin.get("net") or ""))
    ours = {(p["ref"], p["num"], p["net"]) for p in k["pads"]}
    return dict(ours=len(ours), theirs=len(theirs), only_ours=sorted(ours - theirs)[:20], only_theirs=sorted(theirs - ours)[:20],
                differ=len(ours ^ theirs))


def ipc356_diff(k, text, open_nets=()):
    """Net membership again, from the IPC-D-356A file the editor writes: a second export path.
    The format holds 14 characters of a net name, and the editor writes a pad that is alone on its
    net as N/C, so ours are folded the same way before comparing."""
    alone = {n for n, c in collections.Counter(p["net"] for p in k["pads"]).items() if c == 1} | {""}
    ours = collections.Counter((p["ref"], p["num"], "N/C" if p["net"] in alone else p["net"][:14]) for p in k["pads"])
    theirs, vias, alias = collections.Counter(), 0, {}
    for line in text.splitlines():
        m = re.match(r"P  (NNAME\d+)\s+(\S+)", line)
        if m:
            alias[m.group(1)] = m.group(2)[:14]          # a name over 14 characters gets an alias record
        elif re.match(r"3[1-6]7", line):
            net, ref, pin = line[3:17].strip(), line[20:26].strip(), line[27:31].strip()
            if ref == "VIA":
                vias += 1
            else:
                theirs[(ref, pin, alias.get(net, net))] += 1
    # A pad that no copper reaches is written N/C too. On a net we already know is open that is the open
    # connection again, not a second finding; on any other net it stays a difference.
    cut = 0
    for ref, pin, net in list((ours - theirs).elements()):
        full = next((p["net"] for p in k["pads"] if p["ref"] == ref and p["num"] == pin and p["net"][:14] == net), None)
        if full in open_nets and theirs[(ref, pin, "N/C")] > ours[(ref, pin, "N/C")]:
            ours[(ref, pin, net)] -= 1
            ours[(ref, pin, "N/C")] += 1
            cut += 1
    diff = (ours - theirs) + (theirs - ours)
    return dict(pad_records=sum(theirs.values()), via_records=vias, differ=sum(diff.values()), isolated_pads_of_open_nets=cut,
                only_ours=sorted((ours - theirs).elements())[:20], only_theirs=sorted((theirs - ours).elements())[:20])


# ---- the rule check -----------------------------------------------------------------------------------

def drc(s, ids, names, raw):
    """Run the editor's rule check. Returns a dict with state, and the violations by class. A check
    that could not finish is reported as such and is never a pass."""
    local_target(raw)
    if os.path.exists(raw):
        os.remove(raw)
    head = s.run(JS_DRC, dict(out=raw), timeout=1800)
    if head.get("state") not in ("passed", "failed") or head.get("failedItems"):
        return dict(state="incomplete", detail=head.get("error") or f"state {head.get('state')}, {head.get('failedItems')} rules failed",
                    total=None, classes={}, all=[])
    try:
        with open(raw, encoding="utf-8") as f:
            r = json.load(f)
    except (OSError, ValueError) as e:
        return dict(state="incomplete", detail=f"the rule-check report cannot be read: {e}",
                    total=None, classes={}, all=[])
    if len(r["violations"]) != head["written"] or r["totalCount"] != len(r["violations"]):
        return dict(state="incomplete", detail=f"{r['totalCount']} violations counted, {len(r['violations'])} listed",
                    total=None, classes={}, all=[])
    out = []
    for v in r["violations"]:
        x, y = to_kicad(v["position"]["x"], v["position"]["y"])
        kind = v["errorType"]
        if v.get("obj2Type") is not None or v.get("minDistance") is not None:
            kind += ": " + " to ".join(sorted(str(t) for t in (v.get("obj1Type"), v.get("obj2Type"))))
        out.append(dict(kind=kind, x=x, y=y, layers=[names.get(i, i) for i in v.get("layerIds", [])],
                        a=ids.get(v.get("obj1"), v.get("obj1Type") or ""), b=ids.get(v.get("obj2"), v.get("obj2Type") or ""),
                        got=None if v.get("minDistance") is None else round(v["minDistance"] * DRC_UNIT, 4),
                        need=None if v.get("clearance") is None else round(v["clearance"] * DRC_UNIT, 4)))
    classes = {}
    for v in out:
        c = classes.setdefault(v["kind"], dict(count=0, worst=None, examples=[]))
        c["count"] += 1
        if v["got"] is not None and (c["worst"] is None or v["got"] < c["worst"]):
            c["worst"] = v["got"]
        if len(c["examples"]) < EXAMPLES:
            c["examples"].append({q: v[q] for q in ("x", "y", "layers", "a", "b", "got", "need")})
    return dict(state=r["state"], total=r["totalCount"], classes=classes, all=out)


# A violation under OUR limits is judged against a second measurement made here with pcbnew, never
# waved through: 'defect' when our own measurement agrees the board breaks our own rule, 'artefact'
# when it shows the board does not and says why the editor thinks otherwise, 'unexplained' otherwise.
def judge(classes, violations, k, kdrc, rules, ratlines=()):
    """Add a judgement and its evidence to every violation class found under our limits."""
    warn = collections.Counter(v["type"] for v in kdrc.get("violations", []))
    for kind, c in classes.items():
        mine = [v for v in violations if v["kind"] == kind]
        if kind == "Other Spacing: Hole to Hole":
            pairs = k["hole_pairs"]
            hit = sum(1 for v in mine if any(abs(v["got"] - d) <= 0.003 and abs(v["x"] - x) <= 0.3 and abs(v["y"] - y) <= 0.3
                                             for d, x, y, _ in pairs))
            if pairs and hit == len(mine):
                d, x, y, what = min(pairs)
                c["judgement"] = "defect"
                c["evidence"] = (
                    f"pcbnew measures {len(pairs)} pairs of drilled holes closer, edge to edge, than the board's own "
                    f"{rules['hole_to_hole']:g} mm (min_hole_to_hole); the closest is {d:.4f} mm, {what}, at ({x:.3f}, {y:.3f}). "
                    f"KiCad's rule check reports {warn['hole_to_hole']} hole_to_hole, but as warnings, and `make release` runs it "
                    f"with --severity-error, so the gate never saw them. The editor lists {len(mine)} of them")
                continue
        if kind == "No Connection":
            # the two ends of an open connection are each reported; those are the opens counted under connectivity
            ends = {(round(x, 3), round(y, 3)) for r in ratlines for x, y in (r["a"], r["b"])}
            at_open = [v for v in mine if (round(v["x"], 3), round(v["y"], 3)) in ends]
            rest = [v for v in mine if (round(v["x"], 3), round(v["y"], 3)) not in ends]
            iso = [v for v in kdrc.get("violations", []) if v["type"] == "isolated_copper"]
            opens = f"{len(at_open)} are the two ends of the {len(ratlines)} open connections (see connectivity). " if at_open else ""
            if len(rest) <= len(iso):
                c["judgement"] = "defect" if rest else "known open"
                c["evidence"] = opens + (
                    f"{len(rest)} is a piece of zone fill connected to nothing: KiCad reports the same as isolated_copper ("
                    + "; ".join(f"{i['items'][0]['description']} at ({i['items'][0]['pos']['x']}, "
                                f"{i['items'][0]['pos']['y']})" for i in iso)
                    + "), a warning the gate does not count. Floating copper, not an open net" if rest else "")
                continue
        if kind == "Safe Spacing: Copper Region(Filled) to Prohibited Region":
            if all(v["got"] == 0 for v in mine) and k["fill_in_keepout"] < 1e-6:
                c["judgement"] = "artefact"
                c["evidence"] = (f"pcbnew finds {k['fill_in_keepout']:.6f} mm2 of zone fill inside the no-pour keep-outs: the fill "
                                 f"stops exactly on the keep-out's edge, and the editor counts touching (distance 0, required 0) "
                                 f"as a violation")
                continue
        c["judgement"] = "unexplained"
        c["evidence"] = "nothing measured here explains it: look at the coordinates in lceda_report/<board>.json"


# ---- one board ---------------------------------------------------------------------------------------

def check(slug):
    """Import, compare, rule-check and diff one board; returns its report dict."""
    src = os.path.join(ROOT, "routed", slug + ".kicad_pcb")
    if not os.path.exists(src):
        raise LcedaError(f"{slug}: no routed board")
    out_dir = os.path.join(WORK, "out", slug)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.join(WORK, "in"), exist_ok=True)
    copy = os.path.join(WORK, "in", slug + ".kicad_pcb")
    text, nets = kicad9_nets(open(src, encoding="utf-8").read())
    atomic_write(copy, text)

    print(f"{slug}: reading the KiCad board")
    k = kicad_facts(src)
    kdrc, ours_open = kicad_drc(src, os.path.join(out_dir, "kicad_drc_all.json"))
    zone_clr = max([z["clearance"] for z in k["zones"]] + [0]) / 1e6
    rules = our_rules(src[:-10] + ".kicad_pro", zone_clr)

    proj_root = local_target(os.path.join(WORK, "proj"))
    target = local_target(os.path.join(proj_root, slug))
    if os.path.isdir(target):
        shutil.rmtree(target)                         # the import refuses to overwrite a project
    os.makedirs(proj_root, exist_ok=True)

    rep = dict(board=slug, tool=version(), source=os.path.relpath(src, ROOT), nets_renumbered=nets)
    with Session() as s:
        env = s.run(JS_ENV)
        if env.get("online") or not env.get("client"):
            raise LcedaError("the editor is in online mode: this tool only works on local projects")
        rep["mode"] = "offline" if env.get("offline") else "half-offline" if env.get("halfOffline") else "unknown"
        print(f"{slug}: importing into {os.path.relpath(target, ROOT)}")
        proj = s.run(JS_IMPORT, dict(src=copy, name=slug + ".kicad_pcb", dst=proj_root), timeout=900)
        pcb_file = os.path.join(target, "pcb", slug + ".epcb2")
        if not os.path.isfile(pcb_file):
            raise LcedaError(f"import reported success but {pcb_file} is not on disk")
        s.run(JS_OPEN, dict(project=proj["uuid"]), timeout=600)
        inv = s.run(JS_INVENTORY, dict(jlc=JLC_SET), timeout=900)
        doc = read_doc(pcb_file)
        for name, key in (("netlist.enet", "netlist"), ("board.ipc356a", "ipc356"), ("pcbinfo.txt", "info")):
            atomic_write(os.path.join(out_dir, name), inv[key] or "")
        atomic_write(os.path.join(out_dir, "rules_as_imported.json"), json.dumps(inv["rules"], indent=1))

        rows, lost, ids = compare(k, inv, doc)
        names = layer_names(inv)
        if not inv["netClasses"]:
            used = sorted({c for c, pat in rules["patterns"] if any(fnmatch.fnmatch(n, pat) for n in k["nets"])})
            lost.append(f"net classes: none arrive (ours: {', '.join(used) or 'Default only'}, set by pattern in .kicad_pro)")
        pairs = []
        pairs_csv = os.path.join(ROOT, "routed", "pairs.csv")
        if os.path.exists(pairs_csv):
            with open(pairs_csv, newline="", encoding="utf-8") as f:
                pairs = [r["pair"] for r in csv.DictReader(f) if r["board"] == slug]
        n_pairs = len(inv["diffPairs"]) if isinstance(inv["diffPairs"], list) else len(inv["diffPairs"] or {})
        rows.append(("net classes", len(rules["classes"]), len(inv["netClasses"]), len(inv["netClasses"]) == len(rules["classes"])))
        rows.append(("differential pairs", len(pairs), n_pairs, n_pairs == len(pairs)))
        if pairs and not n_pairs:
            lost.append(f"differential pairs: none arrive (ours: {len(pairs)} in routed/pairs.csv)")
        lost.append("design rules: none arrive; the imported board carries the editor's defaults "
                    "(0.1016 mm track to track, 0.1524 mm to pads and vias, 0.127 mm minimum track)")
        rep["import"] = dict(rows=[dict(what=a, kicad=b, lceda=c, same=bool(d)) for a, b, c, d in rows], lost=lost)

        rep["rules"] = {}
        rep["drc"] = {}
        for label, build, arg in (("ours", ours_config, rules), ("jlc", jlc_config, inv["jlc"])):
            if label == "jlc" and not inv["jlc"]:
                rep["drc"][label] = dict(state="unavailable", detail=f"the editor has no rule set named {JLC_SET}")
                continue
            cfg, values = build(inv["rules"]["config"], arg)
            worst = set_rules(s, cfg)
            print(f"{slug}: rule check, {label} limits")
            res = drc(s, ids, names, os.path.join(out_dir, f"drc_{label}_raw.json"))
            everything = res.pop("all")
            atomic_write(os.path.join(out_dir, f"drc_{label}.json"), json.dumps(everything, indent=1))
            if label == "ours":
                judge(res["classes"], everything, k, kdrc, rules,
                      [dict(a=to_kicad(*r["a"]), b=to_kicad(*r["b"])) for r in inv["ratlines"]])
            rep["rules"][label] = dict(values=values, readback_error_nm=round(worst * 1e6, 1),
                                       name=JLC_SET if label == "jlc" else "from routed/%s.kicad_pro" % slug)
            rep["drc"][label] = res

        info = re.search(r"未布线\s*(\d+)|Unrouted\D*(\d+)", inv["info"] or "")
        rat_nets = collections.Counter(r["net"] for r in inv["ratlines"])
        rep["connectivity"] = dict(
            kicad_open=k["open"], kicad_open_nets=ours_open, lceda_ratlines=len(inv["ratlines"]), lceda_open_nets=dict(rat_nets),
            lceda_ratline_engine=inv["ratlineStatus"], lceda_info_unrouted=int(next(g for g in info.groups() if g)) if info else None,
            ratlines=[dict(net=r["net"], a=to_kicad(*r["a"]), b=to_kicad(*r["b"])) for r in inv["ratlines"]][:40],
            netlist=netlist_diff(k, inv["netlist"]),
            ipc356=ipc356_diff(k, inv["ipc356"] or "", set(ours_open)))
        rep["dfm_check"] = inv["dfm"]
        by = collections.Counter((v["type"], v["severity"]) for v in kdrc.get("violations", []))
        rep["kicad_drc_all_severities"] = {f"{t} ({sev})": n for (t, sev), n in sorted(by.items())}
    rep["unmapped_rules"] = [dict(rule=a, why=b) for a, b in UNMAPPED]
    rep["verdict"], rep["reasons"] = verdict(rep)
    # What this report was made from. The viewer compares it with today's routed board: a report
    # whose source has changed says nothing about the copper now on disk, and file times are too
    # coarse to tell (the report and the board are written within the same second).
    src = os.path.join(ROOT, "routed", slug + ".kicad_pcb")
    rep["source_sha256"] = hashlib.sha256(open(src, "rb").read()).hexdigest()
    os.makedirs(REPORT_DIR, exist_ok=True)
    atomic_write(os.path.join(REPORT_DIR, slug + ".json"), json.dumps(rep, indent=1, ensure_ascii=False))
    return rep


# What has to arrive unchanged for the rule check to be about our board at all.
COPPER_ROWS = ("copper layers, top to bottom", "parts", "copper pads", "pads on another net", "nets", "track segments", "vias",
               "zone fill area, mm2", "board outline, mm")


def verdict(rep):
    """One line for the table, and the reasons behind it."""
    reasons = []
    bad_import = [r["what"] for r in rep["import"]["rows"] if r["what"] in COPPER_ROWS and not r["same"]]
    blind = next((r for r in rep["import"]["rows"] if r["what"] == "blind vias"), None)
    if bad_import:
        reasons.append("copper did not arrive unchanged: " + ", ".join(bad_import))
    if blind and not blind["same"]:
        reasons.append(f"{blind['kicad']} blind vias arrived as through vias")
    ours = rep["drc"]["ours"]
    c = rep["connectivity"]
    if ours["state"] == "incomplete":
        return "INCOMPLETE", reasons + ["its rule check did not finish: " + str(ours.get("detail"))]
    if c["lceda_ratlines"] != c["kicad_open"]:
        reasons.append(f"open connections: ours {c['kicad_open']}, theirs {c['lceda_ratlines']}")
    if c["netlist"]["differ"] or c["ipc356"]["differ"]:
        reasons.append(f"netlist differs on {c['netlist']['differ']} pads, IPC-D-356A on {c['ipc356']['differ']}")
    if c["lceda_open_nets"] != c["kicad_open_nets"]:
        reasons.append("the open connections are not on the same nets")
    disagree = bool(reasons)
    by = collections.defaultdict(list)
    for kind, cl in sorted(ours["classes"].items()):
        by[cl["judgement"]].append(f"{cl['count']} {kind}")
    for j, label in (("defect", "defects our gate missed"), ("unexplained", "unexplained under our limits"),
                     ("artefact", "set aside as artefacts"), ("known open", "the known open connections")):
        if by[j]:
            reasons.append(f"{label}: " + ", ".join(by[j]))
    if bad_import:
        return "IMPORT DIFFERS", reasons
    if disagree or by["unexplained"]:
        return "DISAGREES", reasons
    if by["defect"]:
        return "DEFECTS FOUND", reasons
    return "AGREES", reasons + ["same copper, same netlist, same open connections, nothing unexplained under our limits"]


def markdown(reports):
    """lceda_report.md from the per-board reports."""
    def count(rep, label):
        d = rep["drc"].get(label, {})
        if d.get("state") in ("incomplete", "unavailable"):
            return d["state"]
        return str(d.get("total"))

    def row(rep, what):
        r = next(x for x in rep["import"]["rows"] if x["what"] == what)
        return f"{r['lceda']}" if r["same"] else f"**{r['lceda']}** (ours {r['kicad']})"
    out = ["# Cross-check in 嘉立创EDA 专业版 (LCEDA Pro)", "",
           "Written by `make lceda` (`tools/lceda_check.py`). Each routed board is imported into a local project, "
           "compared with what pcbnew reads from the original, and put through the editor's own rule check twice: "
           "with our limits, and with the JLCPCB capability set the editor ships. See the README for what this does "
           "and does not prove.", "",
           f"Tool: {reports[0]['tool']}, {reports[0]['mode']} mode. Details and coordinates: `lceda_report/<board>.json`.", "",
           "The editor's shipped \"JLCPCB Capability (Multiple Layers Board)\" set is its imperial default "
           "(0.102/0.152/0.254 mm), much stricter than 嘉立创's published capability for multilayer FR4 "
           "(0.09 mm track and space, 0.15 mm drill in a 0.25 mm land, 0.2 mm between hole edges; "
           "`jlc.com/portal/vtechnology.html`, 29 Nov 2026). The boards are generated to the published numbers, "
           "so the \"our limits\" column is the one to read against the order; the JLCPCB column shows what "
           "the editor would flag on its own preset.", "",
           "| Board | Layers | Parts | Pads | Nets | Tracks | Vias | Blind vias | Zone fill mm2 | Open: ours / theirs | "
           "Pads on another net: netlist / IPC-D-356A | Violations, our limits | Violations, JLCPCB set | Verdict |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in reports:
        c = r["connectivity"]
        layers = next(x for x in r["import"]["rows"] if x["what"].startswith("copper layers"))
        out.append(f"| {r['board']} | {len(str(layers['lceda']).split())}{'' if layers['same'] else ' **differs**'} | "
                   f"{row(r, 'parts')} | {row(r, 'copper pads')} | {row(r, 'nets')} | {row(r, 'track segments')} | {row(r, 'vias')} | "
                   f"{row(r, 'blind vias')} | {row(r, 'zone fill area, mm2')} | {c['kicad_open']} / {c['lceda_ratlines']} | "
                   f"{c['netlist']['differ']} / {c['ipc356']['differ']} | {count(r, 'ours')} | {count(r, 'jlc')} | {r['verdict']} |")
    for r in reports:
        out += ["", f"## {r['board']}: {r['verdict']}", ""] + [f"- {x}" for x in r["reasons"]]
        out += ["", "What the import lost or changed:", ""] + [f"- {x}" for x in r["import"]["lost"]]
        for label, title in (("ours", "Our limits"), ("jlc", "JLCPCB capability set")):
            d = r["drc"].get(label, {})
            if label not in r["rules"]:
                continue
            vals = ", ".join(f"{a.replace('_', ' ')} {b:g}" for a, b in r["rules"][label]["values"].items())
            out += ["", f"{title} (mm: {vals}): {d.get('state')}, {d.get('total')} violations.", ""]
            if d.get("classes"):
                judged = label == "ours"
                out += ["| Class | Count | Smallest found, mm | Example (KiCad mm) |" + (" Judgement |" if judged else ""),
                        "|---|---|---|---|" + ("---|" if judged else "")]
                for kind, cl in sorted(d["classes"].items(), key=lambda kv: -kv[1]["count"]):
                    e = cl["examples"][0]
                    need = f", needs {e['need']:g}" if e.get("need") is not None else ""
                    out.append(f"| {kind} | {cl['count']} | {'' if cl['worst'] is None else cl['worst']} | "
                               f"({e['x']}, {e['y']}) {' '.join(str(x) for x in e['layers'])}: {e['a']} / {e['b']}{need} |"
                               + (f" **{cl['judgement']}**: {cl['evidence']} |" if judged else ""))
        if r.get("kicad_drc_all_severities"):
            out += ["", "KiCad's own rule check at every severity (the release gate counts errors only): "
                    + ", ".join(f"{n} {t}" for t, n in r["kicad_drc_all_severities"].items()) + "."]
    out += ["", "## Rules of ours with no place in the editor's rule configuration", "", "| Rule | What happens to it |", "|---|---|"]
    out += [f"| {u['rule']} | {u['why']} |" for u in reports[0]["unmapped_rules"]]
    return "\n".join(out) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("boards", nargs="*", help="board names (default: all six)")
    ap.add_argument("--report-only", action="store_true", help="rebuild lceda_report.md from lceda_report/*.json")
    a = ap.parse_args()
    boards = a.boards or BOARDS
    unknown = [b for b in boards if b not in BOARDS]
    if unknown:
        ap.error(f"unknown board {', '.join(unknown)}; choose from {', '.join(BOARDS)}")
    if not a.report_only:
        try:
            d = preflight()
            print(f"{version()}, bridge {d.get('bridgeVersion')}")
            for slug in boards:
                rep = check(slug)
                print(f"{slug}: {rep['verdict']}: " + "; ".join(rep["reasons"]))
        except LcedaError as e:
            print(f"lceda_check: FAILED: {e}", file=sys.stderr)
            return 2
    reports = []
    for s in BOARDS:
        path = os.path.join(REPORT_DIR, s + ".json")
        if not os.path.exists(path):
            continue
        try:
            with open(path, encoding="utf-8") as f:
                reports.append(json.load(f))
        except (OSError, ValueError) as e:
            print(f"lceda_check: {path} cannot be read: {e}", file=sys.stderr)
            return 2
    if not reports:
        print("lceda_check: no reports", file=sys.stderr)
        return 2
    atomic_write(REPORT_MD, markdown(reports))
    print(f"wrote {os.path.relpath(REPORT_MD, ROOT)}")
    # 0: every board agrees. 1: the cross-check ran and found something. 2: it could not run.
    return 0 if all(r["verdict"] == "AGREES" for r in reports) else 1


if __name__ == "__main__":
    sys.exit(main())
