"""A KiCad schematic per board, drawn from the Board (tools/model.py) itself.

The boards were generated from the Python in tools/ and never had a schematic; a reviewer
who asked for one got a Specctra .dsn.  This writes one KiCad 10 schematic per board: a root
sheet of sheet symbols and one sheet per functional block (Power, Connectors, CAN, Cameras,
...).  Every part is drawn as a box with its pin numbers, and each pin ends in a global label
naming its net, so connectivity is read by label name exactly as the generator defines it.

It is a review drawing of the nets, not a circuit captured in symbols: there are no op-amp
triangles or resistor zig-zags, and it is derived from the same Board as the PCB, so it can
confirm the layout matches the intent but cannot catch a mistake in the intent itself.

`write` also runs kicad-cli on the result: the netlist exported from the schematic is
compared net for net with the board's nets (a board whose schematic does not round-trip stops
the build), and a PDF is written for readers without KiCad.
"""
import math
import os
import re
import shutil
import subprocess
import tempfile
import uuid

import kicad
from model import REVISION, ROOT, atomic_write, err

GRID = 1.27
PIN_LEN = 2.54            # symbol pin length
STUB = 2.54               # wire from the pin end to the net label
PITCH = 2.54              # pin spacing down a side
BODY_W = 12.7             # symbol body width, small parts
BODY_W_BIG = 17.78        # symbol body width, 9 pins and more
PAGE_W = 594.0            # drawing sheet: A2 landscape, taller if the block needs it
PAGE_H = 420.0
MARGIN = 15.24
GAP_X = 10.16
GAP_Y = 7.62
TEXT_H = 5.08             # room above the body for the reference text
TEXT_B = 5.08             # and below it for the value
NS = uuid.UUID("6f5b0e54-3a7c-5bd2-9c5e-2f7f3b0a92d1")

# ---------------------------------------------------------------- pages

FAMILIES = [
    ("Cameras", r"^(CSI|CAM|GMSL|DES|SIO\d|POC\d|U\d+_(RSTN|VREG))"),
    ("CAN", r"^CAN"),
    ("Ultrasonic", r"^US\d"),
    ("Serial", r"^(RS232|RS485|UART)"),
    ("Sensors", r"^(IMU|MAG|BARO|SENS)"),
    ("USB", r"^(USB|USBC)"),
    ("PCIe", r"^PCIE"),
    ("Wireless", r"^(WL_|BT_|RF_)"),
    ("Control", r"^(GPIO|LED|PPS|JTAG|CFG|HOST|CAPT|ADP|EE_|CLK|SPI|I2C|REV_|FAN|DBG|AUTO|FORCE|KPD|PM_|SD\d)"),
]
PAGE_ORDER = ["Power", "Decoupling", "Connectors", "FPGA", "Module", "Cameras", "CAN", "Ultrasonic",
              "Serial", "Sensors", "USB", "PCIe", "Wireless", "Control", "Misc"]
KEY_PAGE = {"FPGA": "FPGA", "SOM": "Module", "CAN": "CAN", "CAN_ESD": "CAN", "RS232": "Serial",
            "RS485": "Serial", "DESER": "Cameras", "RETIMER": "Cameras", "HDMI_D": "Cameras",
            "I2CMUX": "Cameras", "UFL": "Cameras", "IMU": "Sensors", "MAG": "Sensors", "BARO": "Sensors",
            "EEPROM": "Control", "PDCTL": "USB", "MAYA": "Wireless", "USBC": "USB", "XTAL25": "Cameras"}
POWER_NETS = {"GND", "VCAM", "VBAT", "VBAT_P", "VBAT_F", "VBUS", "VPH_PWR"}
PASSIVE = {"C", "R", "FB"}


def is_power(net):
    return net in POWER_NETS or net.startswith("+") or re.match(r"^(VCAM|VBAT|VBUS|VPH)_", net) is not None


def family(net):
    for name, rx in FAMILIES:
        if re.match(rx, net):
            return name
    return None


def page_of(p):
    """The sheet a part is drawn on: connectors by reference, the FPGA and the module by key,
    passives and small parts by the net they serve, parts that only sit on supply nets on Power
    (or Decoupling, for the two-pin passives)."""
    if p.key in ("FPGA", "SOM"):
        return KEY_PAGE[p.key]
    if p.ref.startswith("J"):
        return "Connectors"
    nets = [n for n in p.pins.values() if n]
    votes = {}
    for n in nets:
        f = family(n)
        if f:
            votes[f] = votes.get(f, 0) + 1
    if votes:
        best = max(votes.values())
        return next(f for f, _ in FAMILIES if votes.get(f) == best)
    if p.key in KEY_PAGE:
        return KEY_PAGE[p.key]
    if nets and all(is_power(n) for n in nets):
        return "Decoupling" if p.key in PASSIVE else "Power"
    return "Misc" if not nets else "Control"


# ---------------------------------------------------------------- s-expressions

def q(s):
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


def uid(slug, *key):
    return str(uuid.uuid5(NS, "/".join((slug,) + tuple(str(k) for k in key))))


def natural(s):
    return tuple(int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s))


def snap(v):
    return math.ceil(round(v / GRID, 6) - 1e-9) * GRID


def num(v):
    v = round(v, 4)
    return str(int(v)) if v == int(v) else f"{v:.4f}".rstrip("0").rstrip(".")


def sexpr(text):
    """Parse one s-expression (kicad-cli's netlist) into nested lists of strings."""
    tokens = re.findall(r'\(|\)|"(?:\\.|[^"\\])*"|[^\s()]+', text)
    stack = [[]]
    for t in tokens:
        if t == "(":
            stack.append([])
        elif t == ")":
            done = stack.pop()
            stack[-1].append(done)
        elif t.startswith('"'):
            stack[-1].append(t[1:-1].replace('\\"', '"').replace("\\\\", "\\"))
        else:
            stack[-1].append(t)
    return stack[0][0]


def find(node, key):
    return [c for c in node if isinstance(c, list) and c and c[0] == key]


def child(node, key):
    found = find(node, key)
    return found[0] if found else None


# ---------------------------------------------------------------- symbols

class Shape:
    """The box symbol for one set of pin numbers: pins down the left and right side."""

    def __init__(self, lib_id, pins):
        self.lib_id, self.pins = lib_id, list(pins)
        n = len(self.pins)
        half = (n + 1) // 2
        self.left, self.right = self.pins[:half], self.pins[half:]
        self.rows = max(len(self.left), len(self.right), 1)
        self.body_w = BODY_W if n <= 8 else BODY_W_BIG
        self.h = (self.rows - 1) * PITCH + 2 * 2.54

    def pin_xy(self, pin, ox, oy):
        """Schematic position of a pin's connection point (y grows down on the sheet) and the
        side it is on: -1 left, +1 right, 0 not on the symbol."""
        for side, col in ((-1, self.left), (1, self.right)):
            if pin in col:
                i = col.index(pin)
                py = (len(col) - 1) * PITCH / 2 - i * PITCH
                px = side * (self.body_w / 2 + PIN_LEN)
                return ox + px, oy - py, side
        return None

    def lib(self):
        x, y = self.body_w / 2, self.h / 2
        lines = [f'  (symbol {q(self.lib_id)}',
                 '    (pin_names (offset 0.508) (hide yes))',
                 '    (exclude_from_sim no) (in_bom yes) (on_board yes)',
                 '    (property "Reference" "U" (at 0 0 0) (effects (font (size 1.27 1.27))))',
                 '    (property "Value" "part" (at 0 0 0) (effects (font (size 1.27 1.27))))',
                 '    (property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
                 '    (property "Datasheet" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
                 f'    (symbol {q(self.lib_id.split(":")[1] + "_0_1")}',
                 f'      (rectangle (start {num(-x)} {num(y)}) (end {num(x)} {num(-y)})',
                 '        (stroke (width 0.254) (type default)) (fill (type background)))',
                 '    )',
                 f'    (symbol {q(self.lib_id.split(":")[1] + "_1_1")}']
        for side, col in ((-1, self.left), (1, self.right)):
            for i, pin in enumerate(col):
                py = (len(col) - 1) * PITCH / 2 - i * PITCH
                px = side * (self.body_w / 2 + PIN_LEN)
                rot = 0 if side < 0 else 180
                lines += [f'      (pin passive line (at {num(px)} {num(py)} {rot}) (length {num(PIN_LEN)})',
                          '        (name "~" (effects (font (size 1.0 1.0))))',
                          f'        (number {q(pin)} (effects (font (size 1.0 1.0)))))']
        lines += ['    )', '  )']
        return "\n".join(lines)


def pins_of(p):
    return sorted(set(p.pins) | set(p.nc), key=natural)


def label_width(net):
    return snap(len(net) * 0.95 + 3.0) if net else 0.0


# ---------------------------------------------------------------- placement

def layout(parts, shapes):
    """Shelf-pack the parts of one page. Returns [(part, ox, oy, shape)] and the sheet height."""
    items = []
    for p in parts:
        s = shapes[pins_of_tuple(p)]
        lw = max((label_width(p.pins.get(pin)) for pin in s.left if p.pins.get(pin)), default=0.0)
        rw = max((label_width(p.pins.get(pin)) for pin in s.right if p.pins.get(pin)), default=0.0)
        w = s.body_w + 2 * (PIN_LEN + STUB) + lw + rw
        h = TEXT_H + s.h + TEXT_B
        items.append((p, s, w, h, lw))
    items.sort(key=lambda it: (-it[3], natural(it[0].ref)))
    x0, y = MARGIN, MARGIN
    x, shelf = x0, 0.0
    placed, bottom = [], MARGIN
    for p, s, w, h, lw in items:
        if x + w > PAGE_W - MARGIN and x > x0:
            x, y, shelf = x0, y + shelf + GAP_Y, 0.0
        ox = x + s.body_w / 2 + PIN_LEN + STUB + lw
        oy = y + TEXT_H + s.h / 2
        placed.append((p, ox, oy, s))
        x += w + GAP_X
        shelf = max(shelf, h)
        bottom = max(bottom, y + h)
    return placed, max(PAGE_H, bottom + MARGIN)


def pins_of_tuple(p):
    return tuple(pins_of(p))


def sheet_text(slug, b, name, placed, height, shapes, project):
    lines = ["(kicad_sch", "  (version 20250114)", '  (generator "unoshardware")', '  (generator_version "10.0")',
             f'  (uuid {q(uid(slug, "file", name))})', f'  (paper "User" {num(PAGE_W)} {num(height)})',
             f'  (title_block (title {q(slug + " - " + name + " (generated from tools/)")}) (rev {q(REVISION)})',
             '    (comment 1 "Review drawing: parts are boxes, connectivity is by global net label. Not a captured schematic."))',
             "  (lib_symbols"]
    used = []
    for p, ox, oy, s in placed:
        if s.lib_id not in used:
            used.append(s.lib_id)
    for sid in sorted(used):
        shape = next(s for s in shapes.values() if s.lib_id == sid)
        lines.append(shape.lib())
    lines.append("  )")
    for p, ox, oy, s in placed:
        puid = uid(slug, "part", p.ref)
        lines += ["  (symbol", f"    (lib_id {q(s.lib_id)})", f"    (at {num(ox)} {num(oy)} 0)", "    (unit 1)",
                  "    (exclude_from_sim no) (in_bom yes) (on_board yes)",
                  f"    (dnp {'yes' if p.dnp else 'no'})", f"    (uuid {q(puid)})",
                  f"    (property \"Reference\" {q(p.ref)} (at {num(ox)} {num(oy - s.h / 2 - 1.27)} 0)",
                  "      (effects (font (size 1.27 1.27)) (justify left)))",
                  f"    (property \"Value\" {q(p.value)} (at {num(ox)} {num(oy + s.h / 2 + 2.54)} 0)",
                  "      (effects (font (size 1.27 1.27)) (justify left)))",
                  f"    (property \"Footprint\" {q(p.fp)} (at {num(ox)} {num(oy)} 0)",
                  "      (effects (font (size 1.27 1.27)) (hide yes)))",
                  f"    (property \"Datasheet\" \"\" (at {num(ox)} {num(oy)} 0)",
                  "      (effects (font (size 1.27 1.27)) (hide yes)))"]
        for pin in pins_of(p):
            lines.append(f"    (pin {q(pin)} (uuid {q(uid(slug, 'pin', p.ref, pin))}))")
        lines += ["    (instances", f"      (project {q(project)}",
                  f"        (path {q('/' + uid(slug, 'root') + '/' + uid(slug, 'sheet', name))}",
                  f"          (reference {q(p.ref)}) (unit 1)))", "    )", "  )"]
        for pin in pins_of(p):
            x, y, side = s.pin_xy(pin, ox, oy)
            net = p.pins.get(pin)
            if net:
                ex = x + side * STUB
                lines += [f"  (wire (pts (xy {num(x)} {num(y)}) (xy {num(ex)} {num(y)}))",
                          f"    (stroke (width 0) (type default)) (uuid {q(uid(slug, 'wire', p.ref, pin))}))",
                          f"  (global_label {q(net)} (shape passive) (at {num(ex)} {num(y)} {180 if side < 0 else 0})",
                          f"    (fields_autoplaced yes) (effects (font (size 1.27 1.27)) (justify {'right' if side < 0 else 'left'}))",
                          f"    (uuid {q(uid(slug, 'label', p.ref, pin))})",
                          f"    (property \"Intersheetrefs\" \"${{INTERSHEET_REFS}}\" (at {num(ex)} {num(y)} 0)",
                          "      (effects (font (size 1.27 1.27)) (hide yes))))"]
            else:
                lines.append(f"  (no_connect (at {num(x)} {num(y)}) (uuid {q(uid(slug, 'nc', p.ref, pin))}))")
    lines += ["  (sheet_instances (path \"/\" (page \"1\")))", ")", ""]
    return "\n".join(lines)


def root_text(slug, b, pages, project):
    per_row, cw, ch = 4, 101.6, 38.1
    lines = ["(kicad_sch", "  (version 20250114)", '  (generator "unoschardware")', '  (generator_version "10.0")',
             f'  (uuid {q(uid(slug, "root"))})', '  (paper "A3")',
             f"  (title_block (title {q(slug + ' - schematic (generated from tools/)')}) (rev {q(REVISION)})",
             '    (comment 1 "Blocks on this sheet are pages of the same netlist; every pin ends in a global net label."))',
             "  (lib_symbols)"]
    for i, (name, fname) in enumerate(pages):
        x = 25.4 + (i % per_row) * cw
        y = 25.4 + (i // per_row) * ch
        suid = uid(slug, "sheet", name)
        lines += ["  (sheet", f"    (at {num(x)} {num(y)}) (size {num(cw - 12.7)} {num(ch - 12.7)})",
                  "    (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no)", "    (fields_autoplaced yes)",
                  "    (stroke (width 0.1524) (type solid)) (fill (color 0 0 0 0.0000))",
                  f"    (uuid {q(suid)})",
                  f"    (property \"Sheetname\" {q(name)} (at {num(x)} {num(y - 0.7)} 0)",
                  "      (effects (font (size 1.27 1.27)) (justify left bottom)))",
                  f"    (property \"Sheetfile\" {q(fname)} (at {num(x)} {num(y + ch - 12.7 + 0.7)} 0)",
                  "      (effects (font (size 1.27 1.27)) (justify left top)))",
                  "    (instances", f"      (project {q(project)}",
                  f"        (path {q('/' + uid(slug, 'root'))} (page {q(str(i + 2))}))))", "  )"]
    lines += ["  (sheet_instances (path \"/\" (page \"1\")))", ")", ""]
    return "\n".join(lines)


def blocks(b):
    """page name -> parts, in PAGE_ORDER, skipping empty pages."""
    by = {}
    for p in b.parts:
        if p.key == "FID" or not pins_of(p):
            continue
        by.setdefault(page_of(p), []).append(p)
    return [(name, by[name]) for name in PAGE_ORDER if name in by]


# ---------------------------------------------------------------- verify

def exported_nets(path):
    """The netlist kicad-cli exports from a schematic: ({(ref, pin)} per net, ref set)."""
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "out.net")
        done = subprocess.run([kicad.CLI, "sch", "export", "netlist", "--format", "kicadsexpr", "-o", out, path],
                              capture_output=True, text=True, timeout=600)
        if done.returncode or not os.path.exists(out):
            raise SystemExit(f"kicad-cli sch export netlist failed for {path}: {(done.stderr or done.stdout)[-400:]}")
        tree = sexpr(open(out, encoding="utf-8").read())
    nets, comps = {}, set()
    for net in find(child(tree, "nets"), "net"):
        name = child(net, "name")[1]
        nodes = frozenset((child(n, "ref")[1], child(n, "pin")[1]) for n in find(net, "node"))
        if len(nodes) < 2 and name.startswith("unconnected-"):
            continue          # a pad left open with a no-connect flag; not a net of the board
        nets[name] = nodes
    for comp in find(child(tree, "components"), "comp"):
        comps.add(child(comp, "ref")[1])
    return nets, comps


def verify(b, path):
    """The schematic must reproduce the board's nets exactly: same names, same pins. Returns a
    sentence per difference; the caller turns them into build errors."""
    want = {net: frozenset(pins) for net, pins in b.nets().items()}
    got, comps = exported_nets(path)
    out = []
    for net, pins in want.items():
        if net not in got:
            out.append(f"{b.slug}: net {net} missing from the schematic netlist")
        elif got[net] != pins:
            out.append(f"{b.slug}: net {net} differs in the schematic netlist")
    for net in got:
        if net not in want:
            out.append(f"{b.slug}: schematic netlist has extra net {net}")
    refs = {p.ref for p in b.parts if p.key != "FID" and pins_of(p)}
    if comps != refs:
        out.append(f"{b.slug}: schematic components differ from the board: "
                   + " ".join(sorted(comps ^ refs)[:8]))
    return out


# ---------------------------------------------------------------- entry point

def write(b):
    """Write <slug>.kicad_sch and its pages into the board's kicad/ folder, verify the netlist
    round trip and export the PDF. Called by tools/gen.py for every board."""
    folder = os.path.join(ROOT, b.folder, "kicad")
    shapes = {}
    for p in b.parts:
        key = pins_of_tuple(p)
        if key and key not in shapes:
            shapes[key] = Shape(f"uno:BX{len(shapes)}", key)
    pages = []
    project = b.slug
    for name, parts in blocks(b):
        fname = f"{b.slug}_{len(pages) + 1:02d}_{re.sub(r'[^a-z0-9]+', '_', name.lower())}.kicad_sch"
        placed, height = layout(parts, shapes)
        atomic_write(os.path.join(folder, fname),
                     sheet_text(b.slug, b, name, placed, height, shapes, project))
        pages.append((name, fname))
    root = os.path.join(folder, b.slug + ".kicad_sch")
    atomic_write(root, root_text(b.slug, b, pages, project))
    for line in verify(b, root):
        err(line)
    pdf = os.path.join(folder, b.slug + "_schematic.pdf")
    done = subprocess.run([kicad.CLI, "sch", "export", "pdf", "-o", pdf, root],
                          capture_output=True, text=True, timeout=600)
    if done.returncode or not os.path.exists(pdf):
        err(f"{b.slug}: kicad-cli sch export pdf failed: {(done.stderr or done.stdout)[-300:]}")
    # One SVG per sheet for the viewer (vector, so an engineer can zoom in without pixelation),
    # renamed to the sheet files' own names so the page table, the .kicad_sch and the SVG match.
    svg_dir = os.path.join(folder, "sch")          # shared with the other boards in this folder:
    os.makedirs(svg_dir, exist_ok=True)           # only this board's own old SVGs are removed
    for old in os.listdir(svg_dir):
        if old.endswith(".svg") and (old.startswith(b.slug + "_") or re.match(r"^\d", old)):
            os.remove(os.path.join(svg_dir, old))     # own pages, and the old un-prefixed index name
    wanted = {b.slug + ".svg": b.slug + "_00_index.svg"}
    for name, fname in pages:
        wanted[f"{b.slug}-{name}.svg"] = fname[:-len(".kicad_sch")] + ".svg"
    with tempfile.TemporaryDirectory() as tmp:
        done = subprocess.run([kicad.CLI, "sch", "export", "svg", "--output", tmp, root],
                              capture_output=True, text=True, timeout=600)
        produced = {f for f in os.listdir(tmp) if f.endswith(".svg")} if not done.returncode else set()
        for src, dst in wanted.items():
            if src in produced:
                shutil.copyfile(os.path.join(tmp, src), os.path.join(svg_dir, dst))
            else:
                err(f"{b.slug}: kicad-cli sch export svg wrote no {src}: {(done.stderr or done.stdout)[-200:]}")
    return dict(pdf=b.slug + "_schematic.pdf", root=b.slug + ".kicad_sch", index="sch/" + b.slug + "_00_index.svg",
                pages=[dict(name=name, src=fname, svg="sch/" + fname[:-len(".kicad_sch")] + ".svg")
                       for name, fname in pages])
