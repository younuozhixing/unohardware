"""A KiCad schematic per board, drawn from the Board (tools/model.py) itself.

The boards were generated from the Python in tools/ and never had a schematic; a reviewer
who asked for one got a Specctra .dsn.  This writes one KiCad 10 schematic per board: a root
sheet of sheet symbols and one sheet per functional block (Power, Connectors, CAN, Cameras,
...), drawn in the usual KiCad style:

  * every part is a box with the pin names inside (the net the pin joins, or NC) and the pin
    numbers outside on the pin line;
  * two-pin passives get their own glyph: a rectangle for a resistor, two plates for a
    capacitor, a crossed rectangle for a ferrite or inductor, a diode triangle for an LED;
  * a pin on a supply net ends in a KiCad power symbol (the GND ground, an arrow for every
    other rail) instead of a text label, and each supply net carries one PWR_FLAG so KiCad's
    electrical rule check sees the net driven;
  * every other pin ends in a global label naming its net, and an open pin in a no-connect
    cross.  Connectivity is read by name exactly as the generator defines it.

It is a review drawing derived from the same Board as the PCB, so it can confirm the layout
matches the intent but cannot catch a mistake in the intent itself.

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
STUB = 2.54               # wire from the pin end to the net label or power symbol
PITCH = 2.54              # pin spacing down a side
BODY_MIN = 10.16          # narrowest box symbol (half the longest pin names fit at this width)
CHAR_W = 1.15             # width of one character of a 1.27 mm pin name
BODY_H = 5.08             # box height beyond the pin rows, and the glyph body height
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
GLYPH_OF_KEY = {"R": "resistor", "C": "capacitor", "FB": "ferrite", "LED": "diode"}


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


def snap2(v):
    """Up to a multiple of 2.54: a box centred on the grid has its pin ends on the grid too."""
    return math.ceil(round(v / (2 * GRID), 6) - 1e-9) * 2 * GRID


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

def pins_of(p):
    return sorted(set(p.pins) | set(p.nc), key=natural)


def pin_names(p):
    """What each pin is called inside the symbol: its net's name, or NC for an open pin."""
    return tuple((p.pins.get(pin) or "NC") for pin in pins_of(p))


def glyph_kind(p):
    """The glyph for a two-pin passive, or box for everything else."""
    if len(pins_of(p)) != 2:
        return "box"
    if p.key in GLYPH_OF_KEY:
        return GLYPH_OF_KEY[p.key]
    if p.key.startswith("L"):
        return "ferrite"                     # every L* part is an inductor or ferrite bead
    return "box"


def pwr_id(net):
    """The library id of the power symbol for one supply net; the pin name is the net."""
    safe = re.sub(r"[^A-Za-z0-9_]", "_", net)
    if not safe[:1].isalpha():
        safe = "N" + safe
    return "uno:PWR_" + safe


def pwr_gnd(net):
    return net == "GND"


def power_rot(net, side):
    """How a power symbol is turned to point away from a pin on the given side (-1 left, +1
    right).  At rotation 0 the GND glyph points down and a rail arrow points up; the glyph is
    rotated so it points outward along the wire."""
    if pwr_gnd(net):
        return 270 if side < 0 else 90
    return 90 if side < 0 else 270


def power_len(net):
    """Room the power symbol needs outward from the pin end: its glyph, a gap and its name."""
    return snap(2.54 + 1.0 + len(net) * CHAR_W + 1.0)


def label_width(net):
    return snap(len(net) * 0.95 + 3.0) if net else 0.0


def out_width(net):
    """Room a pin needs outside the body: a power symbol for a supply net, else its label."""
    if not net:
        return 0.0
    return power_len(net) if is_power(net) else label_width(net)


class Shape:
    """One library symbol.  A box has pins down the left and right, with the pin names shown
    inside, and is shared by every part with the same pins under the same names; a two-pin
    passive is drawn as its own glyph with the pin names and numbers hidden."""

    def __init__(self, lib_id, pins, names, kind="box"):
        self.lib_id, self.pins, self.kind = lib_id, list(pins), kind
        self.names = dict(zip(self.pins, names))
        n = len(self.pins)
        if kind == "box":
            half = (n + 1) // 2
            self.left, self.right = self.pins[:half], self.pins[half:]
            self.rows = max(len(self.left), len(self.right), 1)
            lw = max((len(self.names[p]) for p in self.left), default=0)
            rw = max((len(self.names[p]) for p in self.right), default=0)
            self.body_w = snap2(max(BODY_MIN, (lw + rw) * CHAR_W + 3.81))
            self.h = (self.rows - 1) * PITCH + BODY_H
        else:
            self.left, self.right = [self.pins[0]], [self.pins[1]]
            self.rows = 1
            self.body_w = 2.54                # pin reach = body_w/2 + PIN_LEN = 3.81
            self.h = BODY_H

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
        stem = self.lib_id.split(":")[1]
        head = [f'  (symbol {q(self.lib_id)}']
        if self.kind == "box":
            head.append('    (pin_names (offset 0.508))')
        else:
            head += ['    (pin_numbers (hide yes))', '    (pin_names (offset 0.508) (hide yes))']
        head += ['    (exclude_from_sim no) (in_bom yes) (on_board yes)',
                 '    (property "Reference" "U" (at 0 0 0) (effects (font (size 1.27 1.27))))',
                 '    (property "Value" "part" (at 0 0 0) (effects (font (size 1.27 1.27))))',
                 '    (property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
                 '    (property "Datasheet" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
                 f'    (symbol {q(stem + "_0_1")}']
        if self.kind == "box":
            head += [f'      (rectangle (start {num(-x)} {num(y)}) (end {num(x)} {num(-y)})',
                     '        (stroke (width 0.254) (type default)) (fill (type background)))']
        else:
            head += self.glyph()
        head += ['    )', f'    (symbol {q(stem + "_1_1")}']
        if self.kind == "box":
            for side, col in ((-1, self.left), (1, self.right)):
                for i, pin in enumerate(col):
                    py = (len(col) - 1) * PITCH / 2 - i * PITCH
                    px = side * (self.body_w / 2 + PIN_LEN)
                    rot = 0 if side < 0 else 180
                    head += [f'      (pin passive line (at {num(px)} {num(py)} {rot}) (length {num(PIN_LEN)})',
                             f'        (name {q(self.names[pin])} (effects (font (size 1.27 1.27))))',
                             f'        (number {q(pin)} (effects (font (size 1.0 1.0)))))']
        else:
            length = {"resistor": 1.27, "ferrite": 1.27, "capacitor": 3.175, "diode": 2.54}[self.kind]
            for side, pin in ((-1, self.left[0]), (1, self.right[0])):
                px = side * 3.81
                rot = 0 if side < 0 else 180
                head += [f'      (pin passive line (at {num(px)} 0 {rot}) (length {num(length)})',
                         '        (name "~" (effects (font (size 1.27 1.27))))',
                         f'        (number {q(pin)} (effects (font (size 1.0 1.0)))))']
        head += ['    )', '  )']
        return "\n".join(head)

    def glyph(self):
        """The drawing of a two-pin passive, in symbol coordinates (y up)."""
        stroke = '        (stroke (width 0.254) (type default)) (fill (type none)))'
        if self.kind == "resistor":
            return ['      (rectangle (start -2.54 1.016) (end 2.54 -1.016)', stroke]
        if self.kind == "ferrite":
            return ['      (rectangle (start -2.54 1.27) (end 2.54 -1.27)', stroke,
                    '      (polyline (pts (xy -2.54 -1.27) (xy 2.54 1.27))',
                    '        (stroke (width 0.254) (type default)) (fill (type none)))']
        if self.kind == "capacitor":
            return ['      (polyline (pts (xy -0.635 -1.905) (xy -0.635 1.905))',
                    '        (stroke (width 0.4) (type default)) (fill (type none)))',
                    '      (polyline (pts (xy 0.635 -1.905) (xy 0.635 1.905))',
                    '        (stroke (width 0.4) (type default)) (fill (type none)))']
        # diode: a triangle pointing at a bar
        return ['      (polyline (pts (xy -1.27 -1.27) (xy -1.27 1.27) (xy 1.27 0) (xy -1.27 -1.27))',
                stroke,
                '      (polyline (pts (xy 1.27 -1.27) (xy 1.27 1.27))',
                '        (stroke (width 0.254) (type default)) (fill (type none)))']


def power_lib(net):
    """A KiCad power symbol for one supply net: the GND ground glyph, or an arrow for a rail.
    Its hidden power_in pin is named after the net, which is what names the net."""
    stem = pwr_id(net).split(":")[1]
    gnd = pwr_gnd(net)
    vx = 0
    vy = -3.81 if gnd else 3.81
    if gnd:
        pts = "(pts (xy 0 0) (xy 0 -1.27) (xy 1.27 -1.27) (xy 0 -2.54) (xy -1.27 -1.27) (xy 0 -1.27))"
        prot = 270
    else:
        pts = "(pts (xy 0 0) (xy 0 1.27) (xy -1.27 1.27) (xy 0 2.54) (xy 1.27 1.27) (xy 0 1.27))"
        prot = 90
    return "\n".join([
        f'  (symbol {q("uno:" + stem)}',
        '    (power global)',
        '    (pin_numbers (hide yes))',
        '    (pin_names (offset 0) (hide yes))',
        '    (exclude_from_sim no) (in_bom yes) (on_board yes)',
        '    (property "Reference" "#PWR" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        f'    (property "Value" {q(net)} (at {num(vx)} {num(vy)} 0) (effects (font (size 1.27 1.27))))',
        '    (property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        '    (property "Datasheet" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        f'    (symbol {q(stem + "_0_1")}',
        f'      (polyline {pts}',
        '        (stroke (width 0) (type default)) (fill (type none)))',
        '    )',
        f'    (symbol {q(stem + "_1_1")}',
        f'      (pin power_in line (at 0 0 {prot}) (length 0)',
        f'        (name {q(net)} (effects (font (size 1.27 1.27))))',
        '        (number "1" (effects (font (size 1.27 1.27)))))',
        '    )',
        '  )'])


def flag_lib():
    """KiCad's PWR_FLAG: a hidden power_out pin on a pennant, which tells ERC a supply net has
    a driver.  It is a power symbol itself (reference #FLG) and never reaches the netlist."""
    return "\n".join([
        '  (symbol "uno:PWR_FLAG"',
        '    (power global)',
        '    (pin_numbers (hide yes))',
        '    (pin_names (offset 0) (hide yes))',
        '    (exclude_from_sim no) (in_bom yes) (on_board yes)',
        '    (property "Reference" "#FLG" (at 0 1.905 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        '    (property "Value" "PWR_FLAG" (at 0 3.81 0) (effects (font (size 1.27 1.27))))',
        '    (property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        '    (property "Datasheet" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        '    (symbol "PWR_FLAG_0_1"',
        '      (polyline (pts (xy 0 0) (xy 0 1.27) (xy -1.016 1.905) (xy 0 2.54) (xy 1.016 1.905) (xy 0 1.27))',
        '        (stroke (width 0) (type default)) (fill (type none)))',
        '    )',
        '    (symbol "PWR_FLAG_1_1"',
        '      (pin power_out line (at 0 0 90) (length 0)',
        '        (name "~" (effects (font (size 1.27 1.27))))',
        '        (number "1" (effects (font (size 1.27 1.27)))))',
        '    )',
        '  )'])


def pins_of_tuple(p):
    return tuple(pins_of(p))


# ---------------------------------------------------------------- placement

def layout(parts, shapes):
    """Shelf-pack the parts of one page. Returns ([(part, ox, oy, shape)], bottom)."""
    items = []
    for p in parts:
        s = shapes[(glyph_kind(p), pins_of_tuple(p), pin_names(p))]
        lw = max((out_width(p.pins.get(pin)) for pin in s.left), default=0.0)
        rw = max((out_width(p.pins.get(pin)) for pin in s.right), default=0.0)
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
    return placed, bottom


def place_flags(nets, top):
    """Lay the page's PWR_FLAG groups out in rows below the parts: flag, wire down, wire right
    and a global label naming the net.  Returns ([(net, x, y)], bottom)."""
    placed, x, y, bottom = [], MARGIN, top + 6.35, top
    for net in nets:
        w = 5.08 + max(label_width(net), 2.54) + GAP_X
        if x + w > PAGE_W - MARGIN and x > MARGIN:
            x, y = MARGIN, y + 12.7
        placed.append((net, x, y))
        x += w
        bottom = max(bottom, y + 2.54 + 3.81)
    return placed, bottom


def sheet_text(slug, b, name, placed, flags, height, shapes, project):
    lines = ["(kicad_sch", "  (version 20250114)", '  (generator "unosch")', '  (generator_version "10.0")',
             f'  (uuid {q(uid(slug, "file", name))})', f'  (paper "User" {num(PAGE_W)} {num(height)})',
             f'  (title_block (title {q(slug + " - " + name)}) (rev {q(REVISION)})',
             '    (comment 1 "Review schematic generated from the board description in tools/."))',
             "  (lib_symbols"]
    pwr_set = set()
    for p, _, _, _ in placed:
        for pin in pins_of(p):
            net = p.pins.get(pin)
            if net and is_power(net):
                pwr_set.add(net)
    pwr_nets = sorted(pwr_set, key=natural)
    used = []
    for _, _, _, s in placed:
        if s.lib_id not in used:
            used.append(s.lib_id)
    for sid in sorted(used):
        shape = next(s for s in shapes.values() if s.lib_id == sid)
        lines.append(shape.lib())
    for net in pwr_nets:
        if pwr_id(net) not in used:
            lines.append(power_lib(net))
    if flags:
        lines.append(flag_lib())
    lines.append("  )")
    npwr = 0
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
            if net and is_power(net):
                ex = x + side * STUB
                npwr += 1
                ref = f"#PWR{npwr:03d}"
                rot = power_rot(net, side)
                dist = 2.54 + 0.6 + len(net) * CHAR_W / 2
                tx = ex + side * dist
                lines += [f"  (wire (pts (xy {num(x)} {num(y)}) (xy {num(ex)} {num(y)}))",
                          f"    (stroke (width 0) (type default)) (uuid {q(uid(slug, 'wire', p.ref, pin))}))",
                          "  (symbol", f"    (lib_id {q(pwr_id(net))})", f"    (at {num(ex)} {num(y)} {rot})",
                          "    (unit 1)", "    (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no)",
                          f"    (uuid {q(uid(slug, 'pwr', p.ref, pin))})",
                          f"    (property \"Reference\" {q(ref)} (at {num(ex)} {num(y)} 0)",
                          "      (effects (font (size 1.27 1.27)) (hide yes)))",
                          f"    (property \"Value\" {q(net)} (at {num(tx)} {num(y)} 90)",
                          "      (effects (font (size 1.27 1.27))))",
                          f"    (property \"Footprint\" \"\" (at {num(ex)} {num(y)} 0)",
                          "      (effects (font (size 1.27 1.27)) (hide yes)))",
                          f"    (property \"Datasheet\" \"\" (at {num(ex)} {num(y)} 0)",
                          "      (effects (font (size 1.27 1.27)) (hide yes)))",
                          f"    (pin \"1\" (uuid {q(uid(slug, 'pwrpin', p.ref, pin))}))",
                          "    (instances", f"      (project {q(project)}",
                          f"        (path {q('/' + uid(slug, 'root') + '/' + uid(slug, 'sheet', name))}",
                          f"          (reference {q(ref)}) (unit 1)))", "    )", "  )"]
            elif net:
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
    for i, (net, fx, fy) in enumerate(flags, 1):
        ref = f"#FLG{i:03d}"
        lines += ["  (symbol", "    (lib_id \"uno:PWR_FLAG\")", f"    (at {num(fx)} {num(fy)} 0)", "    (unit 1)",
                  "    (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no)",
                  f"    (uuid {q(uid(slug, 'flag', net))})",
                  f"    (property \"Reference\" {q(ref)} (at {num(fx)} {num(fy)} 0)",
                  "      (effects (font (size 1.27 1.27)) (hide yes)))",
                  f"    (property \"Value\" \"PWR_FLAG\" (at {num(fx)} {num(fy - 3.81)} 0)",
                  "      (effects (font (size 1.27 1.27))))",
                  f"    (property \"Footprint\" \"\" (at {num(fx)} {num(fy)} 0)",
                  "      (effects (font (size 1.27 1.27)) (hide yes)))",
                  f"    (property \"Datasheet\" \"\" (at {num(fx)} {num(fy)} 0)",
                  "      (effects (font (size 1.27 1.27)) (hide yes)))",
                  f"    (pin \"1\" (uuid {q(uid(slug, 'flagpin', net))}))",
                  "    (instances", f"      (project {q(project)}",
                  f"        (path {q('/' + uid(slug, 'root') + '/' + uid(slug, 'sheet', name))}",
                  f"          (reference {q(ref)}) (unit 1)))", "    )", "  )",
                  f"  (wire (pts (xy {num(fx)} {num(fy)}) (xy {num(fx)} {num(fy + 2.54)}))",
                  f"    (stroke (width 0) (type default)) (uuid {q(uid(slug, 'flagwire', net, 1))}))",
                  f"  (wire (pts (xy {num(fx)} {num(fy + 2.54)}) (xy {num(fx + 2.54)} {num(fy + 2.54)}))",
                  f"    (stroke (width 0) (type default)) (uuid {q(uid(slug, 'flagwire', net, 2))}))",
                  f"  (global_label {q(net)} (shape passive) (at {num(fx + 2.54)} {num(fy + 2.54)} 0)",
                  "    (fields_autoplaced yes) (effects (font (size 1.27 1.27)) (justify left))",
                  f"    (uuid {q(uid(slug, 'flaglabel', net))})",
                  f"    (property \"Intersheetrefs\" \"${{INTERSHEET_REFS}}\" (at {num(fx + 2.54)} {num(fy + 2.54)} 0)",
                  "      (effects (font (size 1.27 1.27)) (hide yes))))"]
    lines += ["  (sheet_instances (path \"/\" (page \"1\")))", ")", ""]
    return "\n".join(lines)


def root_text(slug, b, pages, project):
    per_row, cw, ch = 4, 101.6, 38.1
    lines = ["(kicad_sch", "  (version 20250114)", '  (generator "unosch")', '  (generator_version "10.0")',
             f'  (uuid {q(uid(slug, "root"))})', '  (paper "A3")',
             f"  (title_block (title {q(slug + ' - schematic')}) (rev {q(REVISION)})",
             '    (comment 1 "Sheets are pages of one netlist, generated from the board description in tools/."))',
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


def power_flags(pages):
    """net -> the page that carries its PWR_FLAG: the page with the most pins on that net,
    the earlier page on a tie.  Every supply net gets one flag, so ERC sees it driven."""
    counts = []
    for name, parts in pages:
        c = {}
        for p in parts:
            for net in p.pins.values():
                if net and is_power(net):
                    c[net] = c.get(net, 0) + 1
        counts.append((name, c))
    nets = sorted({n for _, c in counts for n in c}, key=natural)
    flags = {}
    for net in nets:
        best = max(counts, key=lambda nc: (nc[1].get(net, 0), -[n for n, _ in counts].index(nc[0])))
        flags.setdefault(best[0], []).append(net)
    return flags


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


# kicad-cli stamps the export time into every SVG's <title> and into the PDF's CreationDate. The
# files are kept in git, so both are rewritten to a fixed epoch (as reproducible builds do) and an
# unchanged board regenerates byte for byte. The PDF date is replaced in place with the same
# number of characters, so every cross-reference offset in the file stays valid.
EPOCH = "1970-01-01T00:00:00"
_SVG_DATE = re.compile(r"(date )\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}( )")
_PDF_DATE = re.compile(rb"\(D:\d{4}:\d{2}:\d{2}:\d{2}:\d{2}:\d{2}\)")
_PDF_EPOCH = b"(D:1970:01:01:00:00:00)"


def _plain_svg(path):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    plain = _SVG_DATE.sub(r"\g<1>" + EPOCH + r"\g<2>", text)
    if plain != text:
        atomic_write(path, plain)


def _plain_pdf(path):
    with open(path, "rb") as f:
        blob = f.read()
    plain = _PDF_DATE.sub(_PDF_EPOCH, blob)
    if plain != blob:
        tmp = path + ".tmp"
        with open(tmp, "wb") as f:
            f.write(plain)
        os.replace(tmp, path)


# ---------------------------------------------------------------- entry point

def write(b):
    """Write <slug>.kicad_sch and its pages into the board's kicad/ folder, verify the netlist
    round trip and export the PDF. Called by tools/gen.py for every board."""
    folder = os.path.join(ROOT, b.folder, "kicad")
    shapes = {}
    for p in b.parts:
        key = (glyph_kind(p), pins_of_tuple(p), pin_names(p))
        if pins_of(p) and key not in shapes:
            shapes[key] = Shape(f"uno:BX{len(shapes)}", key[1], key[2], key[0])
    pages = []
    project = b.slug
    page_blocks = blocks(b)
    flag_map = power_flags(page_blocks)
    for name, parts in page_blocks:
        fname = f"{b.slug}_{len(pages) + 1:02d}_{re.sub(r'[^a-z0-9]+', '_', name.lower())}.kicad_sch"
        placed, bottom = layout(parts, shapes)
        flags, fbottom = place_flags(flag_map.get(name, []), bottom + GAP_Y)
        height = max(PAGE_H, fbottom + MARGIN)
        atomic_write(os.path.join(folder, fname),
                     sheet_text(b.slug, b, name, placed, flags, height, shapes, project))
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
    _plain_pdf(pdf)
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
                out = os.path.join(svg_dir, dst)
                shutil.copyfile(os.path.join(tmp, src), out)
                _plain_svg(out)
            else:
                err(f"{b.slug}: kicad-cli sch export svg wrote no {src}: {(done.stderr or done.stdout)[-200:]}")
    return dict(pdf=b.slug + "_schematic.pdf", root=b.slug + ".kicad_sch", index="sch/" + b.slug + "_00_index.svg",
                pages=[dict(name=name, src=fname, svg="sch/" + fname[:-len(".kicad_sch")] + ".svg")
                       for name, fname in pages])
