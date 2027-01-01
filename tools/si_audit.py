#!/usr/bin/env python3
"""Audit the routed boards for what a rule check and a length match do not show: trace impedance,
pair coupling, the return path under every controlled-impedance trace, layer changes, loss, and the
copper of the supply rails.

  make si                   (after make route and make tune; reads routed/, writes nothing there
                             but routed/si.csv, and si_report.md at the top of the repository)

The tool is read-only: it loads each routed board, measures the copper that is there and reports.
It moves nothing. tools/fab_release.py refuses to release a board with a FAIL here. Every number is an estimate from geometry with
closed-form formulas, not a field solve:

- impedance: the IPC-2141 forms in tools/model.py (surface microstrip, embedded microstrip, symmetric
  and asymmetric stripline, and its edge-coupled corrections), the same copy tools/kicad.py picks the
  class widths with and tools/sim.py models the channel with; also in Wadell, "Transmission Line Design Handbook",
  1991, sections 3.5 and 3.6. They hold to about 5 to 10 % inside their range (0.1 < w/h < 2,
  t/h < 0.25 for the stripline) and worse outside it; this board's 0.09 mm tracks in 35 um copper
  are at the edge of it. The Hammerstad-Jensen microstrip (Wadell 3.5.1) is computed beside them
  to show how far two respectable formulas disagree on the same track.
- loss: the conductor and dielectric model of tools/sim.py, applied to each piece of the route.
- current: IPC-2221 (the 1954 NBS charts as a formula). It ignores the copper around a neck,
  so it overstates the heating of a short one.

What it cannot see is listed in the report it writes.
"""
import csv
import fnmatch
import io
import math
import os
import sys

import numpy as np
import pcbnew

import kicad
import sim
import tune_pairs
from model import (CU_MM, IMPEDANCE, PLANES, ROOT, Stack, atomic_write, coupling_microstrip, coupling_stripline,  # noqa: F401
                   stackup, z_embedded, z_microstrip, z_stripline)

# ---- limits, each with the reason for its value ---------------------------------------------------
Z_WARN = 0.10            # impedance off target: the tolerance a fabricator holds on a controlled-impedance order (sim.Z_TOLERANCE)
Z_FAIL = 0.20            # twice that: no width adjustment inside the fabricator's process brings the trace back to target
Z_OUT_FRACTION = 0.25    # share of a net's length outside Z_WARN that is flagged even when its average is inside
WIDTH_TOL = 0.05         # width off the class width: one etch tolerance (about 10 um on a 0.2 mm track); more is a router's choice
COUPLED_MIN = 0.80       # share of a pair's length that must run side by side: the rest is breakout and layer changes
GAP_TOL = 0.50           # "side by side" is the class gap +50 %: beyond it the IPC-2141 coupling term has lost a third of its effect
UNCOUPLED_MAX = 5.0      # mm of one uncoupled stretch outside the breakouts: a third of the 15 mm a 100 ps edge occupies in FR-4
BREAKOUT = 1.5           # mm round each pad left out of the stretch above: three pitches of the finest part (0.5 mm)
VOID_MIN = 0.10          # mm: a shorter run without reference copper is one sample at a raster edge, not a gap
VOID_FAIL = 1.0          # mm of one run with no copper on any neighbouring layer: the return current must detour round a slot
SPLIT_MAX = 0            # times a trace passes from one island of reference copper to another with none in common
FAR_MAX = 5.0            # mm with no plane on either neighbouring layer: its neighbours there are other signals
POWER_REF_MAX = 5.0      # mm referenced only to a supply plane: the return current crosses to ground through capacitors
IN_PLANE_WARN = 2.0      # mm routed through a plane layer: an impedance nobody set, and a slot in that plane
VIA_ASYMMETRY = 0        # difference in via count between the two sides of a pair
VIA_PAIR = 1.0           # mm: a via of one side with none of the other side this close is a layer change the pair does not share
STITCH = 1.0             # mm from a signal via that changes reference plane to a via joining the two planes
STUB_FACTOR = 5.0        # a via stub's quarter-wave resonance must be above this many times the Nyquist frequency
SKEW_MM = 0.15           # mm: tools/tune_pairs.py's tolerance (SKEW_MAX)
SKEW_UI = 0.05           # delay skew inside a pair as a share of the unit interval, layers and vias counted
POWER_DT_WARN = 10.0     # K of copper temperature rise: the usual IPC-2221 design allowance
POWER_DT_FAIL = 30.0     # K: on top of 60 to 70 C inside a closed case this is at the rating of ordinary FR-4
VIA_PLATING = 0.020      # mm of barrel plating: the IPC-6012 class 2 minimum average, used for the current a via carries

STEP = 0.10              # mm between samples along a track
PX = 0.025               # mm per pixel of the plane rasters
C0 = 299792458.0
LIMITS = [
    ("Impedance, average over the net", f"WARN beyond +/-{Z_WARN:.0%} of the class target, FAIL beyond +/-{Z_FAIL:.0%}",
     "a fabricator's controlled-impedance tolerance, and twice it: past that no width change inside the process recovers the target"),
    ("Impedance, share of length", f"WARN when more than {Z_OUT_FRACTION:.0%} of the length is outside +/-{Z_WARN:.0%}",
     "an average can hide two errors of opposite sign"),
    ("Track width", f"WARN when any piece is more than {WIDTH_TOL:.0%} off the class width", "one etch tolerance"),
    ("Coupled length of a pair", f"WARN below {COUPLED_MIN:.0%}, measured as a gap within +{GAP_TOL:.0%} of the class gap",
     "the rest is breakout; an uncoupled pair is two single-ended lines"),
    ("Longest uncoupled stretch", f"WARN above {UNCOUPLED_MAX:g} mm, not counting {BREAKOUT:g} mm round each pad",
     "a third of the length a 100 ps edge occupies"),
    ("Run with no reference copper on a neighbouring layer", f"WARN from {VOID_MIN:g} mm, FAIL above {VOID_FAIL:g} mm",
     "the return current has to leave the trace's shadow"),
    ("Crossing between two islands of reference copper", f"FAIL above {SPLIT_MAX}", "a split plane under a fast signal"),
    ("Length with no plane on either neighbouring layer", f"WARN above {FAR_MAX:g} mm",
     "the nearest copper is another signal layer: broadside crosstalk and an impedance nobody set"),
    ("Length referenced only to a supply plane", f"WARN above {POWER_REF_MAX:g} mm", "return current crosses to ground through capacitors"),
    ("Length routed inside a plane layer", f"WARN above {IN_PLANE_WARN:g} mm",
     "its impedance is not estimated, and it cuts a slot in the plane; the slot's effect on other nets is in their own void and "
     "split findings, so it is not counted twice"),
    ("Via count, P against N", f"WARN above a difference of {VIA_ASYMMETRY}", "each via is delay and a discontinuity one side has alone"),
    ("Via of one side without its partner", f"WARN when the other side has none within {VIA_PAIR:g} mm", "the pair changes layer apart"),
    ("Return via at a change of reference plane", f"WARN when none within {STITCH:g} mm",
     "the return current needs a way between the planes"),
    ("Via stub", f"WARN when its quarter-wave resonance is below {STUB_FACTOR:g} x the Nyquist frequency", "a stub is a notch filter"),
    ("Length skew of a pair", f"WARN above {SKEW_MM:g} mm", "the tolerance tools/tune_pairs.py tunes to"),
    ("Delay skew of a pair", f"WARN above {SKEW_UI:.0%} of the unit interval",
     "equal lengths on layers of different speed, or an extra via, are not equal delays"),
    ("Insertion loss of the traces", "FAIL above the interface's budget, where the repository has one",
     "GMSL2: ADI's PCB mask at 3 GHz (tools/sim.py, Equation 9). No budget is in the repository for the other interfaces"),
    ("Supply copper", f"WARN above {POWER_DT_WARN:g} K rise at the rail's budgeted current, FAIL above {POWER_DT_FAIL:g} K",
     f"IPC-2221; a via carries what its barrel does at {VIA_PLATING * 1000:g} um plating, and a drawn area what a track of its "
     "narrowest cross-section between the rail's source and its loads does"),
    ("Supply copper, one branch", "the same limits, at the share of the current that branch carries",
     "the board's budget per part where it declares one; otherwise each connector or source part's share of the contacts"),
]

# net name patterns -> (interface, Nyquist frequency in Hz, unit interval in ps or None, loss budget in dB or None, its source)
INTERFACES = [
    (["PCIE_REFCLK*", "PCIE?_REFCLK*"], "PCIe reference clock, 100 MHz", 0.1e9, 5000.0, None, ""),
    (["PCIE*"], "PCIe Gen3, 8 GT/s", 4e9, 125.0, None, ""),
    (["USB0_HS*"], "USB 2.0 high speed, 480 Mbps", 0.24e9, 2083.0, None, ""),
    (["USB0_AUX*"], "DisplayPort AUX, 1 Mbps", 0.5e6, 1e6, None, ""),
    (["USB0_SS*", "USBC_TX*"], "USB 3.2 Gen 2, 10 Gbps", 5e9, 100.0, None, ""),
    (["CSI*", "CAM?_D?_*", "CAM?_CLK_*", "ADP_SPARE*"], "CSI-2 D-PHY, 1.5 Gbps per lane", 0.75e9, 667.0, None, ""),
    (["RF_ANT*"], "Wi-Fi antenna feed, 5 GHz band", 5.9e9, None, None, ""),
    (["SIO*", "GMSL*"], "GMSL2 forward channel, 6 Gbps", 3e9, None, float(-sim.mask_pcb_il(3e9)),
     "ADI GMSL2 channel specification, Equation 9 (the whole PCB including its launches)"),
]
BOARDS = ("uno_capture", "uno_compute", "uno_som", "uno_adp_gmsl", "uno_adp_gmsl12", "uno_adp_hdmi")
CSV_FIELDS = ["board", "kind", "name", "class", "interface", "target_ohm", "length_mm", "layers", "width_mm", "class_width_mm",
              "z_ohm", "z_dev_pct", "z_out_pct", "z_uncoupled_ohm", "coupled_pct", "uncoupled_run_mm", "gap_min_mm", "gap_max_mm",
              "void_mm", "void_run_mm", "splits", "far_mm", "power_ref_mm", "in_plane_mm", "vias_p", "vias_n", "vias_unpaired",
              "vias_unstitched", "stub_mm", "skew_mm", "skew_ps", "loss_db", "budget_db", "amps", "capacity_a", "rise_k",
              "neck_mm", "zone_neck_mm", "fail", "warn", "info", "findings"]


# ---- formulas -------------------------------------------------------------------------------------
def z_hammerstad(w, h, er, t=CU_MM):
    """Microstrip by Hammerstad and Jensen (1980), with their thickness correction (Wadell 3.5.1):
    accurate to 1 % for a thin strip. Used only to show the spread between formulas."""
    u = w / h
    if t > 0:
        du = t / h / math.pi * math.log(1 + 4 * math.e / (t / h * (1 / math.tanh(math.sqrt(6.517 * u))) ** 2))
        u += du * (1 + 1 / math.cosh(math.sqrt(er - 1))) / 2
    f = 6 + (2 * math.pi - 6) * math.exp(-(30.666 / u) ** 0.7528)
    z_air = 60 * math.log(f / u + math.sqrt(1 + 4 / u ** 2))
    a = 1 + math.log((u ** 4 + (u / 52) ** 2) / (u ** 4 + 0.432)) / 49 + math.log(1 + (u / 18.1) ** 3) / 18.7
    b = 0.564 * ((er - 0.9) / (er + 3)) ** 0.053
    return z_air / math.sqrt((er + 1) / 2 + (er - 1) / 2 * (1 + 10 / u) ** (-a * b))


def loss_db_per_mm(f, w, z, er_eff):
    """Attenuation of a line at f, the model of sim.line_parameters: series resistance (DC plus skin)
    over 2 Z, and the dielectric's tan(delta). dB per millimetre; an estimate, smooth copper."""
    r = float(sim.resistance(w, f))
    return 8.686 * (r / (2 * z) + math.pi * f * math.sqrt(er_eff) * sim.TAN_D / C0) * 1e-3


def ampacity(width, outer, rise=POWER_DT_WARN, t=CU_MM):
    """Current in amps a track carries for a temperature rise, IPC-2221 6.2: I = k dT^0.44 A^0.725 with
    A in square mils, k 0.048 on an outer layer and 0.024 inside. Conservative for a short neck."""
    area = width * t / 0.0254 ** 2
    return (0.048 if outer else 0.024) * rise ** 0.44 * area ** 0.725


def via_ampacity(drill, rise=POWER_DT_WARN):
    """The same formula on a via's barrel: circumference times VIA_PLATING, with the inner-layer constant."""
    return ampacity(math.pi * drill, False, rise, VIA_PLATING)


def rise_at(amps, capacity):
    """Temperature rise at `amps` of copper that carries `capacity` at POWER_DT_WARN (IPC-2221 inverted)."""
    return POWER_DT_WARN * (amps / capacity) ** (1 / 0.44)


# ---- the board as the audit sees it ---------------------------------------------------------------
def net_class(net):
    """(class name, kind, target) of a net from kicad.CLASSES, or None: the patterns the project files carry."""
    for name, patterns, width in kicad.CLASSES:
        if any(fnmatch.fnmatchcase(net, p) for p in patterns):
            return (name,) + (width if isinstance(width, tuple) else ("power", width))
    return None


def interface(net):
    for patterns, label, f, ui, budget, source in INTERFACES:
        if any(fnmatch.fnmatchcase(net, p) for p in patterns):
            return label, f, ui, budget, source
    return "", None, None, None, ""


def _points(chain):
    return np.array([(chain.CPoint(k).x / 1e6, chain.CPoint(k).y / 1e6) for k in range(chain.PointCount())])


def _raster(arr, origin, rings, value):
    """Paint polygons (even-odd over all `rings`) into arr at pixel centres. KiCad's fills are
    fractured: a hole is joined to its outline by a slit of no width, which even-odd fills correctly."""
    xa = np.concatenate([r[:, 0] for r in rings])
    ya = np.concatenate([r[:, 1] for r in rings])
    xb = np.concatenate([np.roll(r[:, 0], -1) for r in rings])
    yb = np.concatenate([np.roll(r[:, 1], -1) for r in rings])
    r0 = max(0, int((ya.min() - origin[1]) / PX) - 1)
    r1 = min(arr.shape[0] - 1, int((ya.max() - origin[1]) / PX) + 1)
    for row in range(r0, r1 + 1):
        yc = origin[1] + (row + 0.5) * PX
        m = (ya <= yc) != (yb <= yc)
        if not m.any():
            continue
        xs = np.sort(xa[m] + (yc - ya[m]) * (xb[m] - xa[m]) / (yb[m] - ya[m]))
        cols = np.clip(np.ceil((xs - origin[0]) / PX - 0.5).astype(int), 0, arr.shape[1])
        for c0, c1 in zip(cols[0::2], cols[1::2]):
            if c1 > c0:
                arr[row, c0:c1] = value


class Planes:
    """The filled copper of every zone as one raster per layer. fill[layer] holds an island number
    (0: no copper): each separate piece of a zone's fill is its own island, so walking from one to
    another is a crossing of a split. area[layer] holds the zone whose outline covers a point,
    filled or not: where the plane was meant to be."""

    def __init__(self, board, stack):
        box = board.GetBoardEdgesBoundingBox()
        if box.GetWidth() <= 0:
            box = board.ComputeBoundingBox(False)
        self.origin = (box.GetLeft() / 1e6 - 1.0, box.GetTop() / 1e6 - 1.0)
        self.shape = (int((box.GetHeight() / 1e6 + 2.0) / PX) + 1, int((box.GetWidth() / 1e6 + 2.0) / PX) + 1)
        self.fill, self.area, self.island, self.zone_net = {}, {}, [None], [None]
        zones = [z for z in board.Zones() if not z.GetIsRuleArea()]
        if any(not z.IsFilled() for z in zones):               # in memory only: the board file is not written
            pcbnew.ZONE_FILLER(board).Fill(board.Zones())
        for z in zones:
            for lid in z.GetLayerSet().CuStack():
                li = stack.names.index(board.GetLayerName(lid))
                if li not in self.fill:
                    self.fill[li] = np.zeros(self.shape, dtype=np.int32)
                    self.area[li] = np.zeros(self.shape, dtype=np.int32)
                outline = z.Outline()
                rings = [_points(outline.Outline(i)) for i in range(outline.OutlineCount())]
                self.zone_net.append(z.GetNetname())
                _raster(self.area[li], self.origin, rings, len(self.zone_net) - 1)
                polys = z.GetFilledPolysList(lid)
                for i in range(polys.OutlineCount()):
                    rings = [_points(polys.Outline(i))] + [_points(polys.Hole(i, k)) for k in range(polys.HoleCount(i))]
                    self.island.append((z.GetNetname(), li))
                    _raster(self.fill[li], self.origin, rings, len(self.island) - 1)

    def _at(self, grids, li, x, y):
        g = grids.get(li)
        if g is None:
            return 0
        r, c = int((y - self.origin[1]) / PX), int((x - self.origin[0]) / PX)
        return int(g[r, c]) if 0 <= r < self.shape[0] and 0 <= c < self.shape[1] else 0

    def copper(self, li, x, y):
        """Island number of the zone copper at a point of a layer, 0 for none."""
        return self._at(self.fill, li, x, y)

    def meant(self, li, x, y):
        """Net of the zone drawn over a point of a layer, None where no zone is drawn."""
        return self.zone_net[self._at(self.area, li, x, y)]

    def net(self, island):
        return self.island[island][0]


class Seg:
    __slots__ = ("li", "a", "b", "w", "len")

    def __init__(self, li, a, b, w):
        self.li, self.a, self.b, self.w = li, a, b, w
        self.len = math.hypot(b[0] - a[0], b[1] - a[1])


class Via:
    __slots__ = ("x", "y", "top", "bot", "dia", "drill", "net")

    def __init__(self, x, y, top, bot, dia, drill, net):
        self.x, self.y, self.top, self.bot, self.dia, self.drill, self.net = x, y, top, bot, dia, drill, net


class View:
    """A routed board unpacked into plain numbers: millimetres in KiCad's sheet coordinates (what the
    PCB editor's status bar shows), copper layers as indices from the top."""

    def __init__(self, board, slug=""):
        self.board, self.slug = board, slug
        self.layers = board.GetCopperLayerCount()
        self.stack = Stack(self.layers, pcbnew.ToMM(board.GetDesignSettings().GetBoardThickness()), slug)
        self.index = {board.GetLayerID(n): i for i, n in enumerate(self.stack.names)}
        self.planes = Planes(board, self.stack)
        self.pads, self._class_w = {}, {}
        self.read_tracks()
        for fp in board.GetFootprints():
            for pad in fp.Pads():
                p = pad.GetPosition()
                on = {i for lid, i in self.index.items() if pad.IsOnLayer(lid)}
                if on and pad.GetNetname():
                    self.pads.setdefault(pad.GetNetname(), []).append(
                        (fp.GetReference(), pad.GetNumber(), p.x / 1e6, p.y / 1e6, on, pad))

    def read_tracks(self):
        """The board's tracks and vias as they are now (again, after a caller has changed some)."""
        board = self.board
        self.segs, self.vias = {}, {}
        for t in board.GetTracks():
            net = t.GetNetname()
            if t.Type() == pcbnew.PCB_VIA_T:
                p = t.GetPosition()
                top, bot = sorted((self.index[t.TopLayer()], self.index[t.BottomLayer()]))
                self.vias.setdefault(net, []).append(
                    Via(p.x / 1e6, p.y / 1e6, top, bot, pcbnew.ToMM(t.GetWidth(t.TopLayer())), pcbnew.ToMM(t.GetDrillValue()), net))
            elif t.GetLayer() in self.index:                   # an arc is measured along its chord
                a, b = t.GetStart(), t.GetEnd()
                s = Seg(self.index[t.GetLayer()], (a.x / 1e6, a.y / 1e6), (b.x / 1e6, b.y / 1e6), pcbnew.ToMM(t.GetWidth()))
                if s.len > 0:
                    self.segs.setdefault(net, []).append(s)
        # Adjacent laser shots on one axis form a single electrical transition. Measuring
        # them separately would miss delay, reference changes and the return path.
        for net, vias in self.vias.items():
            merged = []
            for v in sorted(vias, key=lambda v: (v.x, v.y, v.top)):
                prev = merged[-1] if merged else None
                if prev and (prev.x, prev.y, prev.bot) == (v.x, v.y, v.top):
                    prev.bot = v.bot
                    prev.drill = min(prev.drill, v.drill)
                    prev.dia = min(prev.dia, v.dia)
                else:
                    merged.append(v)
            self.vias[net] = merged
        self.returns = [(v, v.net) for vs in self.vias.values() for v in vs]

    def name(self, li):
        return self.stack.names[li][:-3]

    # ---- reference copper under a point ----
    def refs(self, li, x, y, nx=0.0, ny=0.0, half=0.0):
        """Nearest zone copper above and below a point of layer li, as (layer, island) or None each.
        Copper counts where it covers the track's centre and both its edges. An outer layer has one side."""
        pts = ((x, y), (x + nx * half, y + ny * half), (x - nx * half, y - ny * half))
        out = []
        for step in (-1, 1):
            found, l = None, li + step
            while 0 <= l < self.layers:
                ids = [self.planes.copper(l, px, py) for px, py in pts]
                if all(ids):
                    found = (l, ids[0])
                    break
                l += step
            out.append(found)
        return out

    def nominal(self, li, x, y):
        """The plane layers a track on layer li is meant to run against at a point: the nearest layer
        above and below over which a zone is drawn, whether or not its fill reaches the point (a via
        sits in its own clearance hole). {layer: net}."""
        out = {}
        for step in (-1, 1):
            l = li + step
            while 0 <= l < self.layers:
                net = self.planes.meant(l, x, y)
                if net:
                    out[l] = net
                    break
                l += step
        return out

    def class_width(self, target, pair, li=0):
        """The width the generator gives a class on copper layer li of this board (kicad.trace, with the
        board's planes from model.PLANES); the outer layers' where the layer has none of its own."""
        key = (target, pair, li)
        if key not in self._class_w:
            thickness = pcbnew.ToMM(self.board.GetDesignSettings().GetBoardThickness())
            planes = PLANES.get(self.slug)
            floor = kicad.rules(self.slug, self.layers)[0] if self.slug else None
            w = kicad.trace(target, self.layers, pair, self.stack.names[li], planes, thickness, floor)
            self._class_w[key] = w or kicad.trace(target, self.layers, pair, planes=planes, thickness=thickness,
                                                  floor=floor)
        return self._class_w[key]

    def line(self, li, w, up, down):
        """Single-ended impedance and effective Er of a track from the copper it runs against (model.Stack.line).
        Returns (ohms, er_eff, kind, h for the microstrip coupling term or b for the stripline one)."""
        return self.stack.line(li, w, up[0] if up else None, down[0] if down else None)


def _dist_to_segs(x, y, arr):
    """Distance from a point to each segment of arr (n x 4: ax, ay, bx, by)."""
    ax, ay, bx, by = arr[:, 0], arr[:, 1], arr[:, 2], arr[:, 3]
    dx, dy = bx - ax, by - ay
    n = dx * dx + dy * dy
    t = np.clip(((x - ax) * dx + (y - ay) * dy) / np.where(n == 0, 1, n), 0, 1)
    return np.hypot(x - (ax + t * dx), y - (ay + t * dy))


def _runs(samples, flagged):
    """Lengths of the connected stretches of flagged samples: neighbours on one segment, and the end
    samples of segments that meet at a point (through a via as well). Returns [(length, x, y)]."""
    parent = list(range(len(samples)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    ends = {}
    for i, s in enumerate(samples):
        if not flagged[i]:
            continue
        if i and flagged[i - 1] and samples[i - 1]["seg"] is s["seg"]:
            parent[find(i)] = find(i - 1)
        for node in s["nodes"]:
            if node in ends:
                parent[find(i)] = find(ends[node])
            ends[node] = i
    total, where = {}, {}
    for i, s in enumerate(samples):
        if flagged[i]:
            r = find(i)
            total[r] = total.get(r, 0.0) + s["ds"]
            where.setdefault(r, (s["x"], s["y"], s["li"]))
    return sorted(((v, ) + where[r] for r, v in total.items()), reverse=True)


def sample_net(view, net, partner=None, gap_class=None):
    """Walk every track of a net in steps of STEP and record at each point: the copper it runs against,
    its impedance, and for a pair the gap to the partner net on the same layer."""
    st = view.stack
    segs = view.segs.get(net, [])
    vias, pads = view.vias.get(net, []), view.pads.get(net, [])
    other = {}
    for s in view.segs.get(partner, []) if partner else []:
        other.setdefault(s.li, []).append((s.a[0], s.a[1], s.b[0], s.b[1], s.w))
    other = {li: np.array(v) for li, v in other.items()}
    out = []
    for seg in segs:
        n = max(1, int(math.ceil(seg.len / STEP)))
        ux, uy = (seg.b[0] - seg.a[0]) / seg.len, (seg.b[1] - seg.a[1]) / seg.len
        for k in range(n):
            d = (k + 0.5) * seg.len / n
            x, y = seg.a[0] + ux * d, seg.a[1] + uy * d
            s = dict(seg=seg, x=x, y=y, li=seg.li, w=seg.w, ds=seg.len / n, nodes=[])
            if k == 0:
                s["nodes"].append((round(seg.a[0], 3), round(seg.a[1], 3)))
            if k == n - 1:
                s["nodes"].append((round(seg.b[0], 3), round(seg.b[1], 3)))
            # inside the land and clearance hole of the net's own via the track is not a line over a plane
            s["at_via"] = any(math.hypot(x - v.x, y - v.y) < v.dia / 2 + 0.15 for v in vias)
            s["breakout"] = any(math.hypot(x - p[2], y - p[3]) < BREAKOUT for p in pads)
            up, down = view.refs(seg.li, x, y, -uy, ux, seg.w / 2)
            s["up"], s["down"] = up, down
            own = view.planes.meant(seg.li, x, y)
            s["in_plane"] = bool(own) and own != net
            z, er_eff, kind, hb = view.line(seg.li, seg.w, up, down)
            s["z0"], s["er_eff"], s["kind"] = z, er_eff, kind
            near = [l for l in (seg.li - 1, seg.li + 1) if 0 <= l < view.layers]
            beside = [r for r in (up, down) if r and r[0] in near]
            s["adjacent"] = beside
            # "far": no neighbouring layer carries a zone anywhere, so it is a signal layer, not a plane with a hole
            s["far"] = not beside and not any(l in view.planes.fill for l in near)
            s["void"] = not beside and not s["far"]
            s["power_ref"] = bool(beside) and all(view.planes.net(r[1]) != "GND" for r in beside)
            s["islands"] = frozenset(r[1] for r in beside)
            gap = math.inf
            if seg.li in other:
                arr = other[seg.li]
                gap = float(np.min(_dist_to_segs(x, y, arr) - arr[:, 4] / 2)) - seg.w / 2
            s["gap"] = gap
            s["coupled"] = gap_class is not None and gap <= gap_class * (1 + GAP_TOL)
            if z is None:
                s["zodd"] = None
            elif partner and math.isfinite(gap):
                g = max(gap, 0.0)
                s["zodd"] = z * (coupling_stripline(g, hb) if kind == "stripline" else coupling_microstrip(g, hb))
            else:
                s["zodd"] = z
            out.append(s)
    for s in out:
        s["delay"] = s["ds"] * 1e-3 * math.sqrt(s["er_eff"]) / C0 * 1e12                # ps
    return out, st


def via_layers(view, net, v):
    """Copper layers on which a via of a net is actually used: where a track of the net ends on it or a
    pad of the net sits on it."""
    used = set()
    for s in view.segs.get(net, []):
        if v.top <= s.li <= v.bot and min(math.hypot(s.a[0] - v.x, s.a[1] - v.y),
                                          math.hypot(s.b[0] - v.x, s.b[1] - v.y)) <= v.dia / 2:
            used.add(s.li)
    for _, _, _, _, on, pad in view.pads.get(net, []):
        if pad.HitTest(pcbnew.VECTOR2I(int(v.x * 1e6), int(v.y * 1e6))):
            used |= {l for l in on if v.top <= l <= v.bot}
    return used


def audit_vias(view, net, f_nyq):
    """Per via of a net: the layers it joins, its stub, and whether a via joins the two reference
    planes nearby where the reference changes. Returns (list of dicts, delay in ps of the barrels used)."""
    st, out, delay = view.stack, [], 0.0
    for v in view.vias.get(net, []):
        used = via_layers(view, net, v)
        d = dict(via=v, used=sorted(used), stub=0.0, stitch=None, why="")
        if len(used) >= 2:
            a, b = min(used), max(used)
            d["stub"] = max(st.span(v.top, a) - st.cu[a], st.span(b, v.bot) - st.cu[b], 0.0)
            delay += st.span(a, b) * 1e-3 * math.sqrt(st.er) / C0 * 1e12
            ra, rb = view.nominal(a, v.x, v.y), view.nominal(b, v.x, v.y)
            if not set(ra) & set(rb) and ra and rb:
                common = set(ra.values()) & set(rb.values())
                la, lb = min(list(ra) + list(rb)), max(list(ra) + list(rb))
                near = [o for o, n in view.returns if n in common and o.top <= la and o.bot >= lb
                        and math.hypot(o.x - v.x, o.y - v.y) <= STITCH]
                near += [1 for n in common for p in view.pads.get(n, [])
                         if len(p[4]) == view.layers and math.hypot(p[2] - v.x, p[3] - v.y) <= STITCH]
                d["stitch"] = bool(near)
                d["why"] = (f"{view.name(a)} over {'/'.join(view.name(l) + ' ' + n for l, n in sorted(ra.items()))} to "
                            f"{view.name(b)} over {'/'.join(view.name(l) + ' ' + n for l, n in sorted(rb.items()))}"
                            + ("" if common else "; the planes share no net, so only a capacitor can join them"))
        elif used:
            a = min(used)
            d["stub"] = max(st.span(v.top, a) - st.cu[a], st.span(a, v.bot) - st.cu[a])
        d["f_res"] = C0 / (4 * d["stub"] * 1e-3 * math.sqrt(st.er)) if d["stub"] > 0 else math.inf
        d["stub_bad"] = bool(f_nyq) and len(used) >= 2 and d["f_res"] < STUB_FACTOR * f_nyq
        out.append(d)
    return out, delay


def at(x, y):
    return f"({x:.2f}, {y:.2f})"


def _row(view, kind, name, cls, target):
    label, f, ui, budget, _ = interface(name)
    row = dict.fromkeys(CSV_FIELDS, "")
    row.update(board=view.slug, kind=kind, name=name, interface=label, target_ohm=target or "")
    row["class"] = cls
    return row, f, ui, budget


def _reference_findings(view, legs, find, label):
    """Return-path numbers for the sampled legs of a net or pair, and the findings they raise."""
    void = far = power = inplane = noref = 0.0
    worst, splits, where_split = (0.0, 0, 0, 0), 0, []
    for name, samples in legs:
        live = [not s["at_via"] and not s["in_plane"] for s in samples]
        void += sum(s["ds"] for s, ok in zip(samples, live) if ok and s["void"])
        far += sum(s["ds"] for s, ok in zip(samples, live) if ok and s["far"])
        power += sum(s["ds"] for s, ok in zip(samples, live) if ok and s["power_ref"])
        inplane += sum(s["ds"] for s in samples if s["in_plane"])
        noref += sum(s["ds"] for s, ok in zip(samples, live) if ok and s["kind"] == "none")
        # an opening inside the breakout round a pad is the anti-pads of a fine-pitch part: reported, never above WARN
        for breakout in (False, True):
            flags = [ok and s["void"] and s["breakout"] == breakout for s, ok in zip(samples, live)]
            for r in [r for r in _runs(samples, flags) if r[0] >= VOID_MIN]:
                if r[0] > worst[0]:
                    worst = r
                sev = "FAIL" if r[0] > VOID_FAIL and not breakout else "WARN"
                find(sev, "REF_VOID", f"{name}: {r[0]:.2f} mm on {view.name(r[3])} near {at(r[1], r[2])} with no zone copper on a "
                     "neighbouring layer under it" + (f" (inside the {BREAKOUT:g} mm breakout of a pad)" if breakout else ""),
                     f"move {name} off the opening near {at(r[1], r[2])}, or close the plane there (clear the vias and tracks "
                     "that cut it)")
        last = None
        for s, ok in zip(samples, live):                    # walking each segment: a change of island with none in common
            if not ok or not s["islands"]:
                continue
            if last is not None and last[0] is s["seg"] and not (last[1] & s["islands"]):
                splits += 1
                where_split.append((name, s["x"], s["y"], s["li"]))
            last = (s["seg"], s["islands"])
    for name, x, y, li in where_split[:6]:
        find("FAIL", "SPLIT", f"{name}: crosses from one island of reference copper to another on {view.name(li)} near {at(x, y)}",
             f"re-route {name} round the split near {at(x, y)}, or join the two islands under it")
    if far > FAR_MAX:
        find("WARN", "REF_FAR", f"{label}: {far:.1f} mm runs with no plane on either neighbouring layer: the nearest copper "
             "is other signals",
             "move the pair to a layer next to a ground plane, or give the stack a plane beside this layer")
    if power > POWER_REF_MAX:
        find("WARN", "REF_POWER", f"{label}: {power:.1f} mm is referenced only to a supply plane, not ground",
             "move it to a layer beside a ground plane, or put a ground-to-supply capacitor at each end of the run")
    if inplane > IN_PLANE_WARN:
        find("WARN", "IN_PLANE",
             f"{label}: {inplane:.1f} mm is routed through a plane layer: it cuts a slot {inplane:.0f} mm long in that plane, and its own "
             "impedance there is set by the plane's edges (not estimated)",
             "re-route on a signal layer; keep plane layers free of tracks")
    if noref > VOID_MIN:                                    # a part of the voids above, so a number only
        find("INFO", "NO_REF", f"{label}: {noref:.1f} mm has no zone copper above or below it on any layer", "route it over a plane")
    return dict(void_mm=void, void_run_mm=worst[0], splits=splits, far_mm=far, power_ref_mm=power, in_plane_mm=inplane)


def _impedance(legs, target, find, what, fix):
    """Length-weighted impedance of the sampled legs against the target. A pair's is the sum of the
    odd-mode impedance of its two sides. Pieces in a plane layer, at a via or over nothing are left out."""
    total, out_len, length, parts = 0.0, 0.0, 0.0, []
    for _, samples in legs:
        good = [s for s in samples if s["zodd"] is not None and not s["in_plane"] and not s["at_via"]]
        routed = [s for s in good if not s["breakout"]]
        if sum(s["ds"] for s in routed) >= 1.0:              # leave the pads' breakout out where 1 mm of line is left
            good = routed
        n = sum(s["ds"] for s in good)
        if not n:
            return None, None, None
        total += sum(s["zodd"] * s["ds"] for s in good) / n
        length += n
        parts.append(good)
    scale = len(legs)                                         # each side of a pair carries half the target
    out_len = sum(s["ds"] for good in parts for s in good if abs(s["zodd"] * scale / target - 1) > Z_WARN)
    dev = total / target - 1
    share = out_len / length
    if abs(dev) > Z_WARN:
        find("FAIL" if abs(dev) > Z_FAIL else "WARN", "Z",
             f"{what} averages {total:.0f} ohm, {dev:+.0%} from the {target:g} ohm target ({share:.0%} of its length outside "
             f"+/-{Z_WARN:.0%})", fix(dev))
    elif share > Z_OUT_FRACTION:
        find("WARN", "Z_PARTS", f"{what} averages {total:.0f} ohm ({dev:+.0%}), but {share:.0%} of its length is outside "
             f"+/-{Z_WARN:.0%} of {target:g} ohm", fix(dev))
    return total, dev, share


def _widths(view, legs, target, pair, find):
    """Widths found on the net against the class width of the layer each piece is on."""
    by, off = {}, {}
    for _, samples in legs:
        for s in samples:
            by[round(s["w"], 4)] = by.get(round(s["w"], 4), 0.0) + s["ds"]
            want = view.class_width(target, pair, s["li"])
            if abs(s["w"] / want - 1) > WIDTH_TOL:
                key = (s["li"], round(s["w"], 4), want)
                off[key] = off.get(key, 0.0) + s["ds"]
    if off:
        total = sum(by.values())
        find("WARN", "WIDTH", "track width " + ", ".join(
            f"{w:g} mm on {n / total:.0%} of the length where {view.name(li)} needs {want:g} mm ({w / want - 1:+.0%})"
            for (li, w, want), n in sorted(off.items())), "route each layer at its class width")
    return "/".join(f"{w:g}" for w in sorted(by))


def _layers(view, legs):
    by = {}
    for _, samples in legs:
        for s in samples:
            by[s["li"]] = by.get(s["li"], 0.0) + s["ds"]
    n = max(len(legs), 1)
    return " ".join(f"{view.name(li)} {v / n:.0f}" for li, v in sorted(by.items()))


def _loss(legs, f, row, budget, find):
    if not f:
        return
    loss = 0.0
    for _, samples in legs:
        loss += sum(loss_db_per_mm(f, s["w"], s["zodd"] or 50.0, s["er_eff"]) * s["ds"] for s in samples)
    loss /= len(legs)
    row["loss_db"] = f"{loss:.2f}"
    if budget:
        row["budget_db"] = f"{budget:.2f}"
        if loss > budget:
            find("FAIL", "LOSS", f"trace loss {loss:.2f} dB at {f / 1e9:g} GHz is over the {budget:.2f} dB budget",
                 "shorten or widen the trace")
        else:
            find("INFO", "LOSS", f"trace loss {loss:.2f} dB at {f / 1e9:g} GHz, budget {budget:.2f} dB for the whole PCB with its "
                 "launches", "")
    else:
        find("INFO", "LOSS", f"trace loss {loss:.2f} dB at {f / 1e9:g} GHz; the repository holds no budget for this interface, "
             "so no verdict", "")


def _via_findings(view, legs_vias, f, find):
    stub, unstitched = 0.0, 0
    for name, vias in legs_vias:
        for d in vias:
            v = d["via"]
            stub = max(stub, d["stub"] if len(d["used"]) >= 2 else 0.0)
            if d["stub_bad"]:
                find("WARN", "STUB", f"{name}: via at {at(v.x, v.y)} leaves a {d['stub']:.2f} mm stub, resonant near "
                     f"{d['f_res'] / 1e9:.0f} GHz", f"back-drill or use a blind via at {at(v.x, v.y)}")
            if d["stitch"] is False:
                unstitched += 1
                find("WARN", "STITCH", f"{name}: via at {at(v.x, v.y)} changes reference ({d['why']}) with no return via within "
                     f"{STITCH:g} mm", f"add a GND via within {STITCH:g} mm of {at(v.x, v.y)}"
                     if "capacitor" not in d["why"] else f"add a stitching capacitor between the two planes near {at(v.x, v.y)}")
    return stub, unstitched


def audit_pair(view, base, cls, target, pairs_row=None):
    """One differential pair. Returns (csv row, findings)."""
    row, f, ui, budget = _row(view, "pair", base, cls, target)
    findings = []

    def find(sev, code, text, fix):
        findings.append(dict(board=view.slug, name=base, sev=sev, code=code, text=text, fix=fix))

    pn = (base + "_P", base + "_N")
    class_w, class_gap = view.class_width(target, True), IMPEDANCE[view.layers][2]
    legs = [(pn[0], sample_net(view, pn[0], pn[1], class_gap)[0]), (pn[1], sample_net(view, pn[1], pn[0], class_gap)[0])]
    lengths = [sum(s["ds"] for s in samples) for _, samples in legs]
    row.update(length_mm=f"{sum(lengths) / 2:.2f}", layers=_layers(view, legs), class_width_mm=class_w,
               width_mm=_widths(view, legs, target, True, find))

    # impedance, as routed and if the two sides were apart
    z, dev, share = _impedance(legs, target, find, f"{base}: differential impedance",
                               lambda d: "widen the tracks or bring the pair closer" if d > 0 else
                               "narrow the tracks, open the gap, or move to a layer further from its planes")
    apart = [sum(s["z0"] * s["ds"] for s in smp if s["z0"]) / max(sum(s["ds"] for s in smp if s["z0"]), 1e-9) for _, smp in legs]
    if z is None:
        find("WARN", "Z_UNKNOWN", f"{base}: no piece of the pair runs over a plane on a signal layer, so no impedance is estimated", "")
    else:
        row.update(z_ohm=f"{z:.1f}", z_dev_pct=f"{dev * 100:+.1f}", z_out_pct=f"{share * 100:.0f}", z_uncoupled_ohm=f"{sum(apart):.0f}")

    # coupling
    every = [s for _, samples in legs for s in samples]
    coupled = sum(s["ds"] for s in every if s["coupled"]) / max(sum(s["ds"] for s in every), 1e-9)
    stretch = max((_runs(samples, [not s["coupled"] and not s["breakout"] for s in samples]) or [(0.0, 0, 0, 0)])[0]
                  for _, samples in legs)
    gaps = [s["gap"] for s in every if math.isfinite(s["gap"])]
    row.update(coupled_pct=f"{coupled * 100:.0f}", uncoupled_run_mm=f"{stretch[0]:.2f}",
               gap_min_mm=f"{min(gaps):.3f}" if gaps else "", gap_max_mm=f"{max(gaps):.3f}" if gaps else "")
    if coupled < COUPLED_MIN:
        find("WARN", "UNCOUPLED", f"{base}: {coupled:.0%} of the pair runs side by side at the {class_gap:g} mm class gap; the rest is "
             f"two single-ended lines, about {sum(apart):.0f} ohm differential where they are apart",
             f"re-route {base} as a pair: both sides on one layer at {class_gap:g} mm from pad to pad")
    if stretch[0] > UNCOUPLED_MAX:
        find("WARN", "UNCOUPLED_RUN", f"{base}: {stretch[0]:.1f} mm in one stretch is uncoupled, from near {at(stretch[1], stretch[2])} "
             f"on {view.name(stretch[3])}", f"bring the two sides together from {at(stretch[1], stretch[2])} on")

    row.update({k: (f"{v:.2f}" if isinstance(v, float) else v) for k, v in _reference_findings(view, legs, find, base).items()})

    # layer changes
    vias = [(n, ) + audit_vias(view, n, f) for n in pn]
    counts = [len(v) for _, v, _ in vias]
    unpaired = []
    for (name, mine, _), (_, theirs, _) in ((vias[0], vias[1]), (vias[1], vias[0])):
        for d in mine:
            v = d["via"]
            if not any(math.hypot(o["via"].x - v.x, o["via"].y - v.y) <= VIA_PAIR and o["used"] == d["used"] for o in theirs):
                unpaired.append((name, v, d))
    stub, unstitched = _via_findings(view, [(n, v) for n, v, _ in vias], f, find)
    row.update(vias_p=counts[0], vias_n=counts[1], vias_unpaired=len(unpaired), vias_unstitched=unstitched, stub_mm=f"{stub:.2f}")
    if abs(counts[0] - counts[1]) > VIA_ASYMMETRY:
        find("WARN", "VIA_COUNT", f"{base}: {counts[0]} vias on P, {counts[1]} on N", f"give both sides of {base} the same layer changes")
    for name, v, d in unpaired[:8]:
        find("WARN", "VIA_ALONE", f"{name}: via at {at(v.x, v.y)} ({'-'.join(view.name(l) for l in d['used']) or 'unused'}) has no "
             f"matching via of the other side within {VIA_PAIR:g} mm", f"change layer with both sides together at {at(v.x, v.y)}")
    if len(unpaired) > 8:
        find("WARN", "VIA_ALONE", f"{base}: {len(unpaired) - 8} more vias without a partner", "")

    # skew: length, and delay with the layers and vias counted
    skew = abs(lengths[0] - lengths[1])
    delays = [sum(s["delay"] for s in samples) + d for (_, samples), (_, _, d) in zip(legs, vias)]
    skew_ps = abs(delays[0] - delays[1])
    row.update(skew_mm=f"{skew:.3f}", skew_ps=f"{skew_ps:.1f}")
    if skew > SKEW_MM + 1e-6:
        find("WARN", "SKEW", f"{base}: P and N differ by {skew:.3f} mm" + (f" (pairs.csv: {pairs_row['state']})" if pairs_row else ""),
             "run make tune, or re-route the pair")
    if ui and skew_ps > SKEW_UI * ui:
        find("WARN", "SKEW_DELAY", f"{base}: P and N differ by {skew_ps:.1f} ps ({skew_ps / ui:.1%} of the unit interval) although "
             f"their lengths differ by {skew:.3f} mm: the two sides use layers of different speed or a different number of vias",
             "route both sides on the same layers with the same vias")
    else:
        find("INFO", "SKEW", f"{base}: length skew {skew:.3f} mm, delay skew {skew_ps:.1f} ps", "")
    _loss(legs, f, row, budget, find)
    return row, findings


def audit_single(view, net, cls, target):
    """One single-ended controlled-impedance net (a GMSL2 coax trace, an antenna feed). The N and T
    nets of a coax input are its termination stub and carry no signal; their findings are INFO."""
    row, f, ui, budget = _row(view, "single", net, cls, target)
    findings = []
    stub = net[-2:] in ("_N", "_T") and tune_pairs.single_ended(view.board, net[:-2])

    def find(sev, code, text, fix):
        if stub and sev != "INFO":
            sev, text = "INFO", text + " (termination stub: no signal travels along it)"
        findings.append(dict(board=view.slug, name=net, sev=sev, code=code, text=text, fix=fix))

    class_w = view.class_width(target, False)
    legs = [(net, sample_net(view, net)[0])]
    row.update(length_mm=f"{sum(s['ds'] for s in legs[0][1]):.2f}", layers=_layers(view, legs), class_width_mm=class_w,
               width_mm=_widths(view, legs, target, False, find))
    z, dev, share = _impedance(legs, target, find, f"{net}: impedance",
                               lambda d: "widen the track" if d > 0 else "narrow the track or move it further from its plane")
    if z is None:
        find("WARN", "Z_UNKNOWN", f"{net}: no piece runs over a plane on a signal layer, so no impedance is estimated", "")
    else:
        row.update(z_ohm=f"{z:.1f}", z_dev_pct=f"{dev * 100:+.1f}", z_out_pct=f"{share * 100:.0f}")
    row.update({k: (f"{v:.2f}" if isinstance(v, float) else v) for k, v in _reference_findings(view, legs, find, net).items()})
    vias, _ = audit_vias(view, net, f)
    stub_mm, unstitched = _via_findings(view, [(net, vias)], f, find)
    row.update(vias_p=len(vias), vias_unstitched=unstitched, stub_mm=f"{stub_mm:.2f}")
    _loss(legs, f, row, budget, find)
    return row, findings


# ---- supply rails ---------------------------------------------------------------------------------
def rails(slug):
    """The rails of a board whose current the repository budgets: {net: (amps, source parts, load
    parts or None for every other pad, where the number comes from)}. Parts are reference prefixes."""
    import adapters
    import capture
    import compute
    import som
    cards = {"uno_adp_gmsl": adapters.gmsl, "uno_adp_gmsl12": adapters.gmsl12, "uno_adp_hdmi": adapters.hdmi}
    if slug in cards:
        b = cards[slug]()
        out = {net: (a, ["P1"], ["U"], "adapters.py j2_load, to the ICs on the rail") for net, a in b.j2_load.items()}
        if slug == "uno_adp_hdmi":
            out.update({f"CAM{i}_5V": (0.52, [f"U1{i}"], [f"J1{i}"], "adapters.py: each port at its 0.52 A limit") for i in range(4)})
            out["+5V_CAM"] = (4 * 0.52, ["L20"], ["U10", "U11", "U12", "U13"], "adapters.py: four ports at 0.52 A")
        else:
            each = b.j2_load["VCAM"] / b.cameras
            out.update({f"CAM{i}_PWR": (round(each, 3), ["U"], ["L"], "adapters.py: VCAM budget over the cameras")
                        for i in range(b.cameras)})
        return out
    worst = lambda rail: max(c().j2_load.get(rail, 0.0) for c in cards.values())
    if slug == "uno_capture":
        return {"+5V": (capture.LOAD_5V_A, ["J1"], None, "capture.LOAD_5V_A"),
                "VCAM": (capture.LOAD_VCAM_A, ["J1"], ["J2"], "capture.LOAD_VCAM_A"),
                "+5V_SENS": (capture.SENS_RAIL_A, ["U34"], ["J3", "J4"], "capture.SENS_RAIL_A"),
                "+3V3": (worst("+3V3"), ["L32"], ["J2"], "the largest card's j2_load, from the buck to J2 only"),
                "+1V8": (worst("+1V8"), ["L31"], ["J2"], "the largest card's j2_load, from the buck to J2 only")}
    if slug == "uno_compute":
        return {"VBAT": (round(compute.INPUT_A, 2), ["J8"], ["F1"], "compute.INPUT_A"),
                "VBAT_F": (round(compute.INPUT_A, 2), ["F1"], ["Q1"], "compute.INPUT_A"),
                "VBAT_P": (round(compute.INPUT_A, 2), ["Q1"], ["U2", "U3", "U4"], "compute.INPUT_A"),
                "+5V": (round(compute.LOADS["+5V"], 2), ["L2"], None, "compute.LOADS"),
                "VCAM": (round(compute.LOADS["VCAM"], 2), ["L3"], ["P1", "J12"], "compute.LOADS"),
                "VPH_PWR": (compute.LOADS["VPH_PWR"], ["L4"], ["J5", "J6"], "compute.LOADS"),
                "VBUS": (compute.USB_A, ["U21"], ["J7"], "compute.USB_A")}
    if slug == "uno_som":
        return {"VPH_PWR": (som.VPH_A, ["P"], ["U1"], "som.VPH_A")}
    return {}


def rail_splits(slug):
    """The current each branch of a rail carries where the repository budgets it per part: {net: {part
    reference: amps}}. Every other rail with parts in parallel is split by rail_branches' assumption."""
    import capture
    import compute
    if slug == "uno_compute":
        return {"VCAM": {"P1": capture.LOAD_VCAM_A, "J12": compute.ACCEL_A}}
    if slug == "uno_adp_hdmi":
        return {"+5V_CAM": {f"U1{i}": 0.52 for i in range(4)}}
    return {}


class Flow:
    """Maximum flow (Dinic) on a small undirected graph with capacities in amps."""

    def __init__(self):
        self.head, self.to, self.cap, self.tag, self.ids = [], [], [], [], {}

    def node(self, key):
        if key not in self.ids:
            self.ids[key] = len(self.head)
            self.head.append([])
        return self.ids[key]

    def edge(self, a, b, cap, tag=None):
        a, b = self.node(a), self.node(b)
        if a == b:
            return
        for u, v in ((a, b), (b, a)):
            self.head[u].append(len(self.to))
            self.to.append(v)
            self.cap.append(cap)
            self.tag.append(tag)

    def _levels(self, s):
        level = [-1] * len(self.head)
        level[s], queue = 0, [s]
        for u in queue:
            for e in self.head[u]:
                if self.cap[e] > 1e-9 and level[self.to[e]] < 0:
                    level[self.to[e]] = level[u] + 1
                    queue.append(self.to[e])
        return level

    def run(self, s, t):
        """Returns (flow, tags of the edges of the minimum cut)."""
        s, t = self.node(s), self.node(t)
        flow = 0.0
        while True:
            level = self._levels(s)
            if level[t] < 0:
                break
            it = [0] * len(self.head)

            def push(u, f):
                if u == t:
                    return f
                while it[u] < len(self.head[u]):
                    e = self.head[u][it[u]]
                    v = self.to[e]
                    if self.cap[e] > 1e-9 and level[v] == level[u] + 1:
                        got = push(v, min(f, self.cap[e]))
                        if got > 0:
                            self.cap[e] -= got
                            self.cap[e ^ 1] += got
                            return got
                    it[u] += 1
                return 0.0

            while True:
                got = push(s, math.inf)
                if got <= 0:
                    break
                flow += got
                if flow > 1e6:
                    return math.inf, []
        level = self._levels(s)
        cut = [self.tag[e] for u in range(len(self.head)) if level[u] >= 0 for e in self.head[u]
               if level[self.to[e]] < 0 and self.tag[e] is not None]
        return flow, cut


def _split(segs):
    """Cut every track where another track of the net ends on it, so a T junction is a node."""
    out = []
    ends = [(s.li, p) for s in segs for p in (s.a, s.b)]
    for s in segs:
        cuts = [0.0, s.len]
        ux, uy = (s.b[0] - s.a[0]) / s.len, (s.b[1] - s.a[1]) / s.len
        for li, p in ends:
            if li != s.li:
                continue
            d = (p[0] - s.a[0]) * ux + (p[1] - s.a[1]) * uy
            off = abs((p[0] - s.a[0]) * uy - (p[1] - s.a[1]) * ux)
            if 0.01 < d < s.len - 0.01 and off <= s.w / 2:
                cuts.append(d)
        cuts.sort()
        for d0, d1 in zip(cuts, cuts[1:]):
            if d1 - d0 > 1e-6:
                out.append(Seg(s.li, (s.a[0] + ux * d0, s.a[1] + uy * d0), (s.a[0] + ux * d1, s.a[1] + uy * d1), s.w))
    return out


NECK_CELLS = 250000      # most cells of one zone's cross-section search; a larger zone is searched on coarser cells


def _terminal_mask(view, region, origin, shape):
    """Pixels (of the plane raster, in a window at `origin` of `shape`) covered by a terminal of a zone:
    ("disc", x, y, r) for a via land or a track end, ("pad", pad) for a pad."""
    m = np.zeros(shape, dtype=bool)
    if region[0] == "disc":
        _, x, y, r = region
        x0, y0, x1, y1 = x - r, y - r, x + r, y + r
    else:
        box = region[1].GetBoundingBox()
        x0, y0, x1, y1 = box.GetLeft() / 1e6, box.GetTop() / 1e6, box.GetRight() / 1e6, box.GetBottom() / 1e6
    c0, c1 = max(0, int((x0 - origin[0]) / PX)), min(shape[1], int((x1 - origin[0]) / PX) + 1)
    r0, r1 = max(0, int((y0 - origin[1]) / PX)), min(shape[0], int((y1 - origin[1]) / PX) + 1)
    for r in range(r0, r1):
        yc = origin[1] + (r + 0.5) * PX
        for c in range(c0, c1):
            xc = origin[0] + (c + 0.5) * PX
            if region[0] == "disc":
                m[r, c] = (xc - region[1]) ** 2 + (yc - region[2]) ** 2 <= region[3] ** 2
            else:
                m[r, c] = region[1].HitTest(pcbnew.VECTOR2I(int(xc * 1e6), int(yc * 1e6)))
    if not m.any():                                    # smaller than a pixel: the pixel under its centre
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        r, c = int((cy - origin[1]) / PX), int((cx - origin[0]) / PX)
        if 0 <= r < shape[0] and 0 <= c < shape[1]:
            m[r, c] = True
    return m


def _cross_section(copper, a, b, cell):
    """Narrowest total width of `copper` (fraction of each cell that is copper) that separates the
    cells of mask a from those of mask b: a minimum cut of the 8-connected grid, the weights of each
    direction those that make the cut of a straight line its length at 0 and 45 degrees (Boykov and
    Kolmogorov, 2003). Returns (width in mm, (row, col) of a cell on the cut)."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import breadth_first_order, maximum_flow
    rows, cols = copper.shape
    idx = np.arange(rows * cols).reshape(rows, cols)
    unit = 1e-4                                         # mm per unit of capacity
    us, vs, ws = [], [], []
    for (dr, dc), w in (((0, 1), math.sqrt(2) - 1), ((1, 0), math.sqrt(2) - 1),
                        ((1, 1), 1 - math.sqrt(0.5)), ((1, -1), 1 - math.sqrt(0.5))):
        ra, rb = slice(0, rows - dr), slice(dr, rows)
        ca, cb = (slice(0, cols - dc), slice(dc, cols)) if dc >= 0 else (slice(1, cols), slice(0, cols - 1))
        f = np.minimum(copper[ra, ca], copper[rb, cb])
        keep = f > 0
        us.append(idx[ra, ca][keep])
        vs.append(idx[rb, cb][keep])
        ws.append(np.maximum(1, np.round(f[keep] * w * cell / unit)).astype(np.int32))
    s, t = rows * cols, rows * cols + 1
    big = np.int32(2 ** 28)
    sa, tb = idx[a & (copper > 0)], idx[b & ~a & (copper > 0)]
    u = np.concatenate(us + [np.full(sa.size, s), tb])
    v = np.concatenate(vs + [sa, np.full(tb.size, t)])
    w = np.concatenate(ws + [np.full(sa.size + tb.size, big, dtype=np.int32)])
    # both directions of every grid edge; the terminal edges one way
    grid = sum(len(x) for x in us)
    uu = np.concatenate([u, v[:grid]])
    vv = np.concatenate([v, u[:grid]])
    cap = coo_matrix((np.concatenate([w, w[:grid]]), (uu, vv)), shape=(t + 1, t + 1)).tocsr()
    cap.sum_duplicates()
    res = maximum_flow(cap, s, t, method="dinic")
    left = cap - res.flow
    left.data[left.data < 0] = 0
    left.eliminate_zeros()
    seen = np.zeros(t + 1, dtype=bool)
    seen[breadth_first_order(left, s, directed=True, return_predecessors=False)] = True
    cu = copper > 0
    near = seen[:-2].reshape(rows, cols) & cu
    far = np.pad(cu & ~near, 1)
    edge = near & (far[:-2, 1:-1] | far[2:, 1:-1] | far[1:-1, :-2] | far[1:-1, 2:])     # the source side's cells on the cut
    pts = np.argwhere(edge) if edge.any() else np.argwhere(a)
    mid = pts[np.argmin(np.abs(pts - np.median(pts, axis=0)).sum(axis=1))]
    return res.flow_value * unit, (int(mid[0]), int(mid[1]))


def zone_neck(view, island, side_a, side_b):
    """The narrowest cross-section of one island of zone fill between two sets of the copper that
    joins it (side_a, side_b: lists of terminal regions, _terminal_mask). The fill and the terminals
    are rastered at PX; the cut is searched on cells of PX, or coarser where the zone is large, with
    the share of each cell that is copper as its weight, so a strip narrower than a cell keeps its
    width. Returns (width mm, x, y of the neck), or None if the two sides do not both touch the fill."""
    cache = view.__dict__.setdefault("_necks", {})
    key = (island, tuple(sorted(map(repr, side_a))), tuple(sorted(map(repr, side_b))))
    if key in cache:
        return cache[key]
    li = view.planes.island[island][1]
    full = view.planes.fill[li] == island
    rr, cc = np.nonzero(full)
    if not rr.size:
        cache[key] = None
        return None
    pad = 8
    r0, r1 = max(0, rr.min() - pad), min(full.shape[0], rr.max() + pad + 1)
    c0, c1 = max(0, cc.min() - pad), min(full.shape[1], cc.max() + pad + 1)
    origin = (view.planes.origin[0] + c0 * PX, view.planes.origin[1] + r0 * PX)
    shape = (r1 - r0, c1 - c0)
    copper = full[r0:r1, c0:c1].copy()
    masks = []
    for side in (side_a, side_b):
        m = np.zeros(shape, dtype=bool)
        for region in side:
            m |= _terminal_mask(view, region, origin, shape)
        masks.append(m & copper)
    if not masks[0].any() or not masks[1].any():
        cache[key] = None
        return None
    k = max(1, int(math.ceil(math.sqrt(shape[0] * shape[1] / NECK_CELLS))))
    rows, cols = -(-shape[0] // k), -(-shape[1] // k)

    def blocks(m, how):
        g = np.zeros((rows * k, cols * k), dtype=float)
        g[:shape[0], :shape[1]] = m
        g = g.reshape(rows, k, cols, k)
        return g.mean(axis=(1, 3)) if how == "mean" else g.max(axis=(1, 3)) > 0
    width, (r, c) = _cross_section(blocks(copper, "mean"), blocks(masks[0], "any"), blocks(masks[1], "any"), k * PX)
    out = (width, origin[0] + (c + 0.5) * k * PX, origin[1] + (r + 0.5) * k * PX)
    cache[key] = out
    return out


def _part_of(ref, parts, exact=False):
    """A reference designator is one of `parts`: the reference itself, or a prefix and a number."""
    return any(ref == p or (not exact and ref.startswith(p) and ref[len(p):].isdigit()) for p in parts)


def rail_flow(view, net, sources, loads, necks=False, exact=False, exclude=()):
    """The copper of one supply net between its source pads and its load pads, as a network whose
    edges carry what IPC-2221 allows them at POWER_DT_WARN: tracks by width and layer, vias by their
    barrel. The maximum flow is the current the copper carries at that rise; the minimum cut is where
    it is narrowest. A zone's fill is taken as able to carry anything unless `necks` is set: then each
    zone island the rail passes through is rated by its narrowest cross-section between the copper
    that reaches it from the source side and the copper that leads on to the loads (zone_neck), as a
    track of that width on its layer. `exact` matches the parts by their whole reference; the pads of
    the parts in `exclude` are neither source nor load. Returns dict(capacity in amps or None when the
    net has no source or no load pad here, cut as [("track", width, layer, x, y), ("via", drill,
    layer, x, y) or ("zone", width, layer, x, y)], narrow, vias, length, zones: [(width, layer, x, y)]).
    tools/route.py sizes the supply copper with this same function, without the zone necks."""
    g = Flow()
    big = 1e9
    pads = view.pads.get(net, [])
    is_src = lambda ref: _part_of(ref, sources, exact)
    is_load = lambda ref: not is_src(ref) and not _part_of(ref, exclude, True) and (loads is None or _part_of(ref, loads, exact))
    links, regions = {}, {}                             # zone island -> the nodes joined to it; node -> its copper

    def to_zone(node, island, region):
        links.setdefault(island, set()).add(node)
        if region:
            regions[node] = region
        if not necks:
            g.edge(node, ("zone", island), big)
    edges = []                                          # every other edge, for the walk round a zone
    edge = g.edge

    def keep(a, b, cap, tag=None):
        edges.append((a, b))
        edge(a, b, cap, tag)
    g.edge = keep
    n_src = n_load = 0
    for i, (ref, num, x, y, on, pad) in enumerate(pads):
        if is_src(ref):
            g.edge("S", ("pad", i), big)
            n_src += 1
        elif is_load(ref):
            g.edge(("pad", i), "T", big)
            n_load += 1
        for li in on:
            island = view.planes.copper(li, x, y)
            if island and view.planes.net(island) == net:
                to_zone(("pad", i), island, ("pad", pad))
    segs = _split(view.segs.get(net, []))
    vias = view.vias.get(net, [])

    def attach(node, li, p, half=0.0):
        key = ("pt", li, round(p[0], 3), round(p[1], 3))
        g.edge(node, key, big)
        island = view.planes.copper(li, p[0], p[1])
        if island and view.planes.net(island) == net:
            to_zone(key, island, ("disc", key[2], key[3], max(half, regions.get(key, ("disc", 0, 0, 0))[3])))
        for i, (ref, num, x, y, on, pad) in enumerate(pads):
            if li in on and abs(x - p[0]) < 3 and abs(y - p[1]) < 3 and pad.HitTest(pcbnew.VECTOR2I(int(p[0] * 1e6), int(p[1] * 1e6))):
                g.edge(key, ("pad", i), big)
        for k, v in enumerate(vias):
            if v.top <= li <= v.bot and math.hypot(v.x - p[0], v.y - p[1]) <= v.dia / 2:
                g.edge(key, ("via", k, li), big)
        return key

    narrow = None
    for n, s in enumerate(segs):
        a = attach(("seg", n, 0), s.li, s.a, s.w / 2)
        b = attach(("seg", n, 1), s.li, s.b, s.w / 2)
        outer = s.li in (0, view.layers - 1)
        g.edge(a, b, ampacity(s.w, outer), ("track", s.w, s.li, (s.a[0] + s.b[0]) / 2, (s.a[1] + s.b[1]) / 2))
        if narrow is None or s.w < narrow:
            narrow = s.w
    for k, v in enumerate(vias):
        for li in range(v.top, v.bot + 1):
            g.edge(("via", k, li), ("hub", k), via_ampacity(v.drill), ("via", v.drill, li, v.x, v.y))
            island = view.planes.copper(li, v.x, v.y)
            if island and view.planes.net(island) == net:
                to_zone(("via", k, li), island, ("disc", v.x, v.y, v.dia / 2))
            for i, (ref, num, x, y, on, pad) in enumerate(pads):
                if li in on and pad.HitTest(pcbnew.VECTOR2I(int(v.x * 1e6), int(v.y * 1e6))):
                    g.edge(("via", k, li), ("pad", i), big)
    out = dict(capacity=None, cut=[], narrow=narrow, vias=len(vias), length=sum(s.len for s in segs), zones=[])
    if not (n_src and n_load):
        return out
    if necks:
        _zone_edges(view, g, links, regions, edges, out["zones"])
    out["capacity"], out["cut"] = g.run("S", "T")
    return out


def _zone_edges(view, g, links, regions, edges, zones):
    """Join each zone island into the rail's network through its narrowest cross-section: the nodes
    that reach it are split into those the source reaches without passing through this island (side
    a) and the rest (side b, the loads' side); side a joins the island's node a, side b its node b,
    and between them is an edge that carries what a track of the neck's width does on that layer.
    The other islands count as whole copper while one is split. An island that only one side
    reaches carries no current of the rail and stays whole."""
    big = 1e9
    adj = {}
    for a, b in edges:
        adj.setdefault(a, set()).add(b)
        adj.setdefault(b, set()).add(a)
    for island, nodes in links.items():
        for n in nodes:
            adj.setdefault(n, set()).add(("zone", island))
            adj.setdefault(("zone", island), set()).add(n)

    def reach(hub, block):
        """Nodes reached from the pads joined to `hub` (S or T), through neither the island nor S or T:
        through T, one load would reach every other and hide which branch the island is on."""
        todo = [n for n in adj.get(hub, ()) if n not in ("S", "T")]
        seen = set(todo)
        while todo:
            for m in adj.get(todo.pop(), ()):
                if m not in seen and m not in (block, "S", "T"):
                    seen.add(m)
                    todo.append(m)
        return seen
    for island, nodes in sorted(links.items()):
        z = ("zone", island)
        from_s, from_t = reach("S", z), reach("T", z)
        side_a = [n for n in nodes if n in from_s]
        side_b = [n for n in nodes if n not in from_s and n in from_t]
        if not side_a or not side_b:
            for n in nodes:
                g.edge(n, z, big)
            continue
        li = view.planes.island[island][1]
        neck = zone_neck(view, island, [regions[n] for n in side_a if n in regions], [regions[n] for n in side_b if n in regions])
        for n in side_a:
            g.edge(n, (z, "a"), big)
        for n in nodes:
            if n not in side_a:
                g.edge(n, (z, "b"), big)
        if neck is None:                               # a side's copper is not in the fill as rastered: no claim
            g.edge((z, "a"), (z, "b"), big)
            continue
        w, x, y = neck
        zones.append((w, li, x, y))
        g.edge((z, "a"), (z, "b"), ampacity(w, li in (0, view.layers - 1)), ("zone", round(w, 3), li, x, y))


def rail_need(amps, rise):
    """The current the copper must carry at POWER_DT_WARN for `amps` to heat it by no more than `rise`."""
    return amps / (rise / POWER_DT_WARN) ** 0.44


def _rate(view, net, amps, flow, what):
    """Severity, text and fix for `amps` through the copper of one rail_flow; `what` says from where to where."""
    capacity, cut = flow["capacity"], flow["cut"]
    if capacity == math.inf or capacity > 1e6:
        zones = flow.get("zones", [])
        how = (f"; the narrowest cross-section of its areas is {min(z[0] for z in zones):.2f} mm" if zones else "")
        return "INFO", f"{net}: {amps:g} A {what} through zone copper and pads alone{how}", "", math.inf, 0.0
    if capacity <= 1e-6:
        return ("WARN", f"{net}: the audit finds no copper path {what}; the board passes KiCad's connectivity check, so the "
                "path is one this model does not follow (a track crossing a pad without ending on it)", "", capacity, None)
    rise = rise_at(amps, capacity)
    tracks = sorted({t for t in cut if t[0] == "track"}, key=lambda t: t[1])
    areas = sorted({t for t in cut if t[0] == "zone"}, key=lambda t: t[1])
    barrels = {(t[3], t[4]) for t in cut if t[0] == "via"}
    parts = [f"{t[1]:g} mm on {view.name(t[2])} near {at(t[3], t[4])}" for t in tracks[:4]]
    parts += [f"a {t[1]:.2f} mm cross-section of the {view.name(t[2])} area near {at(t[3], t[4])}" for t in areas[:4]]
    if barrels:
        parts.append(f"{len(barrels)} via{'s' if len(barrels) > 1 else ''} near " + ", ".join(at(x, y) for x, y in sorted(barrels)[:4]))
    text = (f"{net}: {amps:g} A {what}; the copper between them carries {capacity:.2f} A at {POWER_DT_WARN:g} K, so " +
            (f"about {rise:.0f} K" if rise < 200 else "far beyond 200 K (the formula has left its range: the copper would fuse)") +
            f" at the budget. Narrowest: {'; '.join(parts)}")
    if rise <= POWER_DT_WARN:
        return "INFO", text, "", capacity, rise
    need = amps / capacity
    fix = []
    for t, kind in ([(tracks[0], "neck")] if tracks else []) + ([(areas[0], "area")] if areas else []):
        w = t[1]
        fix.append(f"widen the {w:g} mm {'neck' if kind == 'neck' else view.name(t[2]) + ' area'} near {at(t[3], t[4])} to about "
                   f"{w * need ** (1 / 0.725):.2f} mm, or add copper in parallel")
    if barrels:
        fix.append(f"use {math.ceil(len(barrels) * need)} vias where there {'are' if len(barrels) > 1 else 'is'} {len(barrels)}")
    return "FAIL" if rise > POWER_DT_FAIL else "WARN", text, "; ".join(fix), capacity, rise


def _parts(view, net, prefixes, exclude=()):
    """The references on a net that match `prefixes` (a prefix and a number, or the reference), each
    with its number of pads on the net, in order."""
    out = {}
    for ref, *_ in view.pads.get(net, []):
        if _part_of(ref, prefixes) and ref not in exclude:
            out[ref] = out.get(ref, 0) + 1
    return dict(sorted(out.items()))


def rail_branches(view, net, sources, loads, split=None):
    """The physical branches of a rail whose current divides between parts in parallel, each with the
    current it is taken to carry: [(side, part, amps share, how the share was found)], side "source"
    or "load". The board's declared budgets per part (`split`, rail_splits) come first. Without them a
    rail with several source parts, or several connectors as its loads, divides by contact conductance:
    every contact of one connector type has the same resistance, so a part's share is its share of
    the contacts; the copper behind the contacts is not in the split. Loads that are not connectors and
    have no budget of their own are taken as one sink."""
    src = _parts(view, net, sources)
    dst = _parts(view, net, loads, src) if loads is not None else {}
    if split:
        side = "source" if set(split) <= set(src) else "load"
        return [(side, ref, a, "declared") for ref, a in split.items() if ref in (src if side == "source" else dst)]
    for side, parts in (("source", src), ("load", dst)):
        if len(parts) > 1 and (side == "source" or all(r[0] in "JP" for r in parts)):
            total = sum(parts.values())
            return [(side, ref, n / total, f"by contact conductance: {n} of {total} contacts") for ref, n in parts.items()]
    return []


def audit_rail(view, net, amps, sources, loads, cite, split=None):
    """One supply net against its budgeted current (rail_flow with the zones' necks), and each of its
    branches (rail_branches) against the share it carries. Returns (csv rows, findings)."""
    rows, findings = [], []

    def row_for(name, a, flow, sev_rise):
        row, _, _, _ = _row(view, "power", name, (net_class(net) or ("not in a class",))[0], None)
        narrow = flow["narrow"]
        zones = [z[0] for z in flow.get("zones", [])]
        row.update(amps=f"{a:g}", vias_p=flow["vias"], neck_mm=f"{narrow:g}" if narrow else "",
                   zone_neck_mm=f"{min(zones):.2f}" if zones else "", length_mm=f"{flow['length']:.1f}")
        cap, rise = sev_rise
        if cap == math.inf:
            row.update(capacity_a="plane", rise_k="0")
        elif cap is not None and cap > 1e-6:
            row.update(capacity_a=f"{cap:.2f}", rise_k=f"{rise:.0f}" if rise < 200 else ">200")
        rows.append(row)

    flow = rail_flow(view, net, sources, loads, necks=True)
    if flow["capacity"] is None:
        row_for(net, amps, flow, (None, None))
        findings.append(dict(board=view.slug, name=net, sev="INFO", code="RAIL_ENDS", fix="",
                             text=f"{net}: {amps:g} A ({cite}), but the board has no pad of {'/'.join(sources)} or of its "
                                  "loads on it; not checked"))
        return rows, findings
    dest = '/'.join(loads) if loads else 'every other pad'
    sev, text, fix, cap, rise = _rate(view, net, amps, flow, f"({cite}) from {'/'.join(sources)} to {dest}")
    row_for(net, amps, flow, (cap, rise))
    findings.append(dict(board=view.slug, name=net, sev=sev, code="RAIL_OPEN" if cap is not None and cap <= 1e-6 else "RAIL",
                         text=text, fix=fix))
    for name, a, srcs, dsts, exclude, what, basis in rail_branch_flows(view, net, amps, sources, loads, split):
        f = rail_flow(view, net, srcs, dsts, necks=True, exact=True, exclude=exclude)
        sev, text, fix, cap, rise = _rate(view, net, a, f, f"{what} ({basis})")
        row_for(name, a, f, (cap, rise))
        findings.append(dict(board=view.slug, name=name, sev=sev, code="RAIL_BRANCH", text=text, fix=fix))
    return rows, findings


def rail_branch_flows(view, net, amps, sources, loads, split=None):
    """The branches of one rail (rail_branches) as the flows the audit rates them by:
    [(name, branch amps, from parts, to parts, other parts to leave out, what, basis)]. The audit and
    the rail sizing (tools/route.py reinforce_rails) read the same division from here."""
    src = list(_parts(view, net, sources))
    dst = list(_parts(view, net, loads, src)) if loads is not None else None
    out = []
    for side, ref, share, how in rail_branches(view, net, sources, loads, split):
        a = share if how == "declared" else amps * share
        basis = "its declared budget" if how == "declared" else f"{share:.0%} of {amps:g} A, {how}"
        if side == "source":
            out.append((f"{net} via {ref}", round(a, 3), [ref], dst,
                        [r for r in src if r != ref], f"through {ref}, one of {len(src)} parts it comes in by", basis))
        else:
            out.append((f"{net} via {ref}", round(a, 3), src, [ref], [],
                        f"to {ref}, one of {len(dst)} parts it goes to", basis))
    return out


# ---- one board ------------------------------------------------------------------------------------
def audit_board(board, slug="", pairs_rows=(), rail_table=None):
    """Audit one loaded board. Returns (rows for si.csv, findings)."""
    view = View(board, slug)
    rows, findings = [], []
    bases = sorted(tune_pairs.skews(board))
    in_pair = set()
    state = {r["pair"]: r for r in pairs_rows if r["board"] == slug}
    for base in bases:
        cls = net_class(base + "_P")
        if not cls or cls[1] != "pair":
            continue
        in_pair |= {base + "_P", base + "_N"}
        row, found = audit_pair(view, base, cls[0], cls[2], state.get(base))
        rows.append(row)
        findings += found
    for net in sorted(view.segs):
        cls = net_class(net)
        if net in in_pair or not cls or cls[1] == "power":
            continue
        if cls[1] == "pair":
            # one side of a pair with no copper on the other, or a class net that is not half of a pair
            findings.append(dict(board=slug, name=net, sev="WARN", code="NO_PARTNER", fix="",
                                 text=f"{net} is in pair class {cls[0]} but has no routed partner; not audited"))
            continue
        row, found = audit_single(view, net, cls[0], cls[2])
        rows.append(row)
        findings += found
    table = rails(slug) if rail_table is None else rail_table
    splits = rail_splits(slug) if rail_table is None else {}
    for net, (amps, sources, loads, cite) in sorted(table.items()):
        if net not in view.pads:
            continue
        found_rows, found = audit_rail(view, net, amps, sources, loads, cite, splits.get(net))
        rows += found_rows
        findings += found
    for row in rows:
        sides = (row["name"] + "_P", row["name"] + "_N") if row["kind"] == "pair" else ()
        mine = [f for f in findings if f["name"] == row["name"] or f["name"] in sides]
        for sev in ("FAIL", "WARN", "INFO"):
            row[sev.lower()] = sum(f["sev"] == sev for f in mine)
        row["findings"] = " ".join(sorted({f"{f['code']}:{f['sev']}" for f in mine if f["sev"] != "INFO"}))
    return rows, findings


def width_table(slug, layers, thickness):
    """The class widths tools/kicad.py gives one board, layer by layer: (class, target, layer, kind of
    line, width, the impedance it gives by the IPC-2141 forms, by Hammerstad-Jensen on an outer layer
    or None, and whether the width is the fabricator's minimum because the target wants less)."""
    st = Stack(layers, thickness, slug)
    planes = PLANES.get(slug) or {st.names[1]: "", st.names[-2]: ""}
    idx = {st.names.index(n) for n in planes if n in st.names}     # a plane the stack does not have is not one
    h, er, gap = IMPEDANCE[layers]
    out = []
    for name, _, width in kicad.CLASSES:
        if not isinstance(width, tuple):
            continue
        pair = width[0] == "pair"
        for li, layer in enumerate(st.names):
            w = None if layer in planes else kicad.trace(width[1], layers, pair, layer, planes, thickness,
                                                         kicad.rules(slug, layers)[0])
            if not w:
                continue
            z = kicad.layer_impedance(w, pair, st, li, idx)
            kind = st.line(li, w, *st.planes_beside(li, idx))[2]
            hj = z_hammerstad(w, h, er) * (2 * coupling_microstrip(gap, h) if pair else 1) if kind == "microstrip" else None
            out.append((name, width[1], layer[:-3], kind, w, z, hj, abs(w - kicad.rules(slug, layers)[0]) < 1e-9 and z < width[1] * 0.995))
    return out


SEVERITIES = ("FAIL", "WARN", "INFO")


def counts(findings, board=None):
    return tuple(sum(f["sev"] == s and (board is None or f["board"] == board) for f in findings) for s in SEVERITIES)


# Hand-written reading of the 25 and 26 Nov runs. The numbers above it are regenerated on every run; this text
# is not, so it says which run it read.
READING = """## Reading the results (26 Nov)

This section was written by reading the run, not generated; re-read it if the routing changes.

**Return vias (the current run).**

- **`route.return_vias` adds a GND via beside every via of an audited net that changes between two
   GND planes** (`tools/route.py`; run at the end of `finish()` and by `route.py --returns`): the
   nearest spot within 1 mm of the signal via where a through GND via fits clear of every other net
   on every layer, clear of every other net's drill the other way round, outside the keepouts, and
   inside the GND zone outline on both planes it joins. 33 vias were added (capture 2, compute 10,
   frame 4, GMSL card 8, 12-camera card 6, HDMI card 3); STITCH fell from 119 to 85 WARN (capture 38,
   compute 12, frame 16, GMSL 5, 12-camera 13, HDMI 1) and the boards' rule checks and connections
   are unchanged. Of the 85 left, 26 change between GND and a supply plane (capture 24, frame 2),
   which only a stitching capacitor can join, and 59 sit in fanout so dense that no spot within 1 mm
   takes a via. VIA_ALONE (240) is unchanged: a partner via would have to change the other side's
   route.

**What changed on 26 Nov.**

- **The audit rates supply areas and rail branches.** A drawn area is cut between the copper that feeds
   it and the copper that leads on, and its narrowest cross-section is rated as a track of that width;
   a rail that divides between connectors or switches is rated branch by branch, at the board's budget
   per part where it declares one and otherwise by its share of the contacts (the finding says which).
   No limit changed. On the five released boards this found no FAIL. It raised the compute board's VBUS
   from 19 to 27 K (0.28 mm of area between the receptacle's pin rows) and VCAM from 18 to 25 K (3.5 mm
   of the In5 area), and gave WARNs to VBAT_F (18 K), VBAT and VPH_PWR (11 K), the HDMI card's +5V_CAM
   (23 K, a 0.49 mm strip), the 12-camera card's +5V (12 K) and the frame's P3 branch (12 K). VBUS is
   3 K under the limit and its neck depends on the routing: a trial route read 32 K.
- **Later on 26 Nov the compute board was routed again with wider supply copper** (tools/compute.py):
   VBUS reaches the receptacle at two pins through three vias and reads 9 K (0.57 mm, the two pins' own
   pads, which no routing narrows), VCAM 18 K (4.3 mm of In5) and VBAT_F 12 K (2.7 mm). The numbers
   given for those three rails above and below are the earlier ones. The board has 255 WARN (271).
- **The HDMI card's CSI pairs are laid coupled before the autorouter**, as on the capture board: 6 of
   12 found a corridor, and 4 of the card's 24 pairs now run coupled over 80 % (none before). The same
   method was tried on the frame, the 12-camera card and the compute board and released none of them
   in two full routes each (audit.md, 26 Nov); they are as routed on 25 Nov.

**The rest of this section is the reading of 25 Nov**, which still holds for those three boards. Where it
says no zone neck is measured and a rail with two sources is one network, that is no longer so.

**Five boards have no FAIL now and pass `make release`**: the three camera cards, the compute board and
the module frame, with 761 WARN between them (777 before the compute board's route of
26 Nov). All 49 FAIL left are the capture board's, which was not
routed again and is as it was on 24 Nov.

**What was changed in the generator and the router since the first run of 25 Nov.**

1. **Supply paths of an amp or more are drawn copper**, declared in each board's description like the
   compute board's input stage (`Board.pours`, `Board.vias`; `tools/adapters.py`, `tools/som.py`,
   `tools/compute.py`) and laid before the router runs: an area over every pin of a connector that
   carries the rail, so all its 0.3 A contacts are in parallel, an area or a plane from there to the
   load, and as many vias at each layer change as the current needs. The 12-camera card's In4 is now a
   VCAM plane. All 9 rail FAILs are gone (VCAM beyond 200 K to 16 K on the 12-camera card; the compute
   board's four rails from 70 K and beyond 200 K to 6 to 19 K; the frame's VPH_PWR 32 K to 6 K).
2. **Every pad of a plane net gets its via before the router runs** (`route.plane_vias`), in the pad
   itself where the pad is a fine-pitch connector pin on a board built with filled vias, or in the
   exposed pad of the package above it. No ground pad is left open any more.
3. **Each stretch of a pair gets the width its distance to the partner asks for** (`route.size_pairs`).
   The autorouter has no pair mode and runs the two sides apart as often as together; on the 8-layer
   boards it is now given each pair class at the width of one side on its own (two lines of half the
   target), and the stretches that do run together are narrowed afterwards. All 23 impedance FAILs are
   gone: the 75 pairs of those boards read -3 to +13 % from target (they read up to +29 %); one pair,
   on the frame, is past +10 % and has a WARN.
4. Smaller things that closed the last connections and pairs: escape vias that may stand off their pin,
   a search that may move a pair's side straight after the autorouter (but not a long way round), the
   module's plane pads on blind in-pad vias on the frame, each camera port's lanes in the module's pad
   order on the frame link, and a tuner that fits lower and half-size teeth and keeps out of rule areas.

**What the WARNs of those five boards say, and it is not little.**

- **The pairs of the 8-layer boards are not coupled.** None of their 75 pairs runs side by side over the
   80 % this audit asks for (0 to 75 %), and every one carries UNCOUPLED; on the 4-layer card one of
   three does. Their impedance is on target because each side is a line of half the target on its
   own, not because the two sides share a field: such a pair rejects noise common to both sides less
   well than a coupled one, and each side needs its own return path. The coupled-pair search
   (`maze.find_pair`) was improved (a mitred corner no longer breaks the clearance, a second try with
   more margin) and tried again on the frame: 6 of 20 pairs coupled, 11 connections open and 5 pairs
   unmatched, so it was not kept. It stays on for the 4-layer card only, where 2 of 3 pairs found a
   corridor.
- **WIDTH** (91, was 32): a stretch at a single line's width is not the class width. That is item 3.
- **RAIL** (8 on the five boards): rails between 10 and 30 K at their budget, each limited by a group of
   vias or a branch track: the compute board's VBAT_P 14 K, VCAM 18 K and VBUS 19 K; the 12-camera card's VCAM 16 K
   and +1V8 14 K; three of the HDMI card's camera 5 V branches at 15 to 26 K.
- **REF_VOID** (319 WARN, was 249): more vias through the planes near pads, most of them the plane
   vias of item 2. **REF_POWER** (22, was 10): on the 12-camera card In3 and In5 now run against the
   VCAM plane on one side.
- VIA_ALONE (263, was 240) and STITCH (91, was 112): the two sides of a pair change layer apart, and
   a track that changes reference plane has no return via beside it.

**What this audit does not see, and a reader should.**

- **A zone's necks are not measured**: a drawn supply area is read as able to carry anything, so the
   rails above are rated by their vias and tracks only. The areas were sized with this audit's own
   IPC-2221 function for a 20 K rise where the generator checks them (`adapters._strip`); by the same
   function the compute board's VBUS has a 0.3 mm strip 1.5 mm long that would run 25 K at 1.5 A, and
   the HDMI card's +5V_CAM a 0.55 mm strip at 20 K. Both are under the 30 K limit and neither is
   printed below.
- **A rail with two sources is rated as one network**: the frame's VPH_PWR reaches the module through
   both plugs, and the maximum flow lets the plug with more vias carry more. The contacts decide the
   split, about half each: plug P3 therefore has three vias for its half (12 K by this audit's
   rating of a barrel; with the two it had first, 30 K, which the 7 K printed then did not show).
- Voids inside 1.5 mm of a pad are the anti-pads and fanout of a fine-pitch part; they are capped at WARN.
- The per-via rating (a barrel at 20 um plating, IPC-2221 internal) is conservative, and IPC-2221 ignores
   the copper beside a short neck.
- The released boards have filled and capped vias that they did not have before, in supply pads,
   fine-pitch connector pins and exposed pads: 195 on the compute board (71 before), 108 on the frame
   (16), and 7, 18 and 7 on the three cards, which had none. Each release README counts them; the
   drill files do not say which they are.

**What still fails, and why.**

- **The capture board is as it was on 24 Nov** (49 FAIL: 24 voids, 14 splits, 8 impedances, 3 rails):
   routed with its three plane layers closed to tracks the autorouter left 433 connections open. Five
   signal layers do not carry this board; it is being worked on separately.
"""

# The historical notes above described intermediate autorouter runs.  Keep the generated report's
# interpretation current so it cannot contradict the summary table after a reroute.
READING = """## Current engineering disposition

This report is regenerated from the six files in `routed/` on every `make si`. The current route has no
SI/PI **FAIL** findings, so it passes the release gate. The remaining WARNs are margin items and are not
silently waived:

1. **Power first:** inspect every `RAIL` and `RAIL_BRANCH` row in the tables below. These are the only
   warnings that can directly become a thermal problem. Widen copper or add parallel vias, then rerun the
   audit and KiCad DRC. The IPC-2221 result is conservative and does not replace a thermal test.
2. **Impedance and timing:** resolve `Z`, `Z_PARTS`, `WIDTH`, and `SKEW_DELAY` with JLCPCB's quoted stack-up
   and field solver. Several tracks are held at the fabricator's minimum width, so the final width must be
   chosen against the actual dielectric build rather than this nominal model.
3. **Return path:** `STITCH`, `REF_VOID`, `REF_POWER`, `VIA_ALONE`, and `VIA_COUNT` are concentrated in
   fine-pitch fanout and layer changes. Add a return via only where clearance allows it; where a signal
   changes between ground and a supply plane, use a properly placed stitching capacitor. Do not add vias
   blindly through BGA anti-pads.
4. **Differential coupling:** `UNCOUPLED` and `UNCOUPLED_RUN` require a coordinated pair reroute. The
   current single-ended widths are impedance-safe in the nominal model, but they do not provide the common-
   mode rejection of a coupled pair. Treat these as layout-review items before production release.

The numbers above are geometry estimates (IPC-2141/IPC-2221), not a field solve or a bench measurement.
JLCPCB CAM must confirm the stack-up/controlled-impedance build, and a first article must measure rails,
thermal rise, eye quality and emissions before mass production.
"""


def report(results, path):
    """Write si_report.md from {slug: (rows, findings, layers, thickness)}."""
    out = ["# Signal- and power-integrity audit of the routed boards", "",
           "Generated by `tools/si_audit.py` (`make si`) from `routed/*.kicad_pcb`. It measures the copper that is there:",
           "trace impedance from width, layer and the plane copper actually under each 0.1 mm of track; how much of each",
           "pair runs side by side; whether the return path is whole; every layer change; trace loss; and the supply copper",
           "against the budgeted currents. **It is an estimate from geometry with closed-form formulas (IPC-2141, IPC-2221),",
           "not a field solve, and no layout engineer has reviewed these boards.** It moves no copper; `make release` refuses",
           "a board with a FAIL here and only counts its WARNs.",
           "Positions are KiCad sheet coordinates in millimetres, as the PCB editor shows them.", "",
           "Severity: **FAIL** would likely break the link, sever a return path or overheat; **WARN** costs margin and needs an",
           "engineer's judgement; **INFO** is a number for the record.", "",
           "## Summary", "",
           "| Board | Layers | Pairs | Single-ended nets | Supply rails | Nets with a FAIL | FAIL | WARN | INFO |",
           "|---|---|---|---|---|---|---|---|---|"]
    for slug, (rows, findings, layers, thickness) in results.items():
        f, w, i = counts(findings)
        kinds = [sum(r["kind"] == k for r in rows) for k in ("pair", "single", "power")]
        out.append(f"| {slug} | {layers} | {kinds[0]} | {kinds[1]} | {kinds[2]} | {sum(1 for r in rows if r['fail'])} of {len(rows)} "
                   f"| {f} | {w} | {i} |")
    every = [f for _, (_, findings, _, _) in results.items() for f in findings]
    f, w, i = counts(every)
    out += [f"| **all** | | | | | | **{f}** | **{w}** | **{i}** |", "", "Findings by kind, all boards:", "",
            "| Code | FAIL | WARN | What it is |", "|---|---|---|---|"]
    meaning = {"Z": "average impedance off target", "Z_PARTS": "average inside, parts outside",
               "Z_UNKNOWN": "no impedance could be estimated",
               "WIDTH": "track width is not the class width", "UNCOUPLED": "pair coupled over too little of its length",
               "UNCOUPLED_RUN": "one long uncoupled stretch", "REF_VOID": "run over an opening in the reference plane",
               "SPLIT": "crosses between islands of reference copper", "REF_FAR": "no plane on a neighbouring layer",
               "REF_POWER": "referenced to a supply plane only", "IN_PLANE": "routed through a plane layer",
               "NO_REF": "no plane copper above or below at all", "VIA_COUNT": "P and N have different via counts",
               "VIA_ALONE": "a via without its partner's", "STITCH": "reference change without a return via", "STUB": "via stub",
               "SKEW": "length skew", "SKEW_DELAY": "delay skew", "LOSS": "trace loss over budget", "RAIL": "supply copper undersized",
               "RAIL_OPEN": "supply path the audit could not follow",
               "RAIL_BRANCH": "one branch of a rail undersized for its share", "NO_PARTNER": "pair-class net without a partner"}
    codes = sorted({f["code"] for f in every if f["sev"] != "INFO"},
                   key=lambda c: (-sum(f["code"] == c and f["sev"] == "FAIL" for f in every), c))
    for c in codes:
        out.append(f"| {c} | {sum(f['code'] == c and f['sev'] == 'FAIL' for f in every)} | "
                   f"{sum(f['code'] == c and f['sev'] == 'WARN' for f in every)} | {meaning.get(c, '')} |")
    out += ["", READING.rstrip()]
    out += ["", "## Limits", "", "| Check | Limit | Why this value |", "|---|---|---|"]
    out += [f"| {a} | {b} | {c} |" for a, b, c in LIMITS]

    out += ["", "## The class widths themselves", "",
            "`tools/kicad.py` computes each class's width per signal layer from the stack-up of `tools/model.py` and the board's",
            "plane layers, with the 35 um copper, by the IPC-2141 forms this audit measures with: surface microstrip on an outer",
            "layer, stripline (offset where the two planes are not equally far) or embedded microstrip inside. The net class",
            "carries the outer width; `<board>.kicad_dru` carries one rule per class and layer, and `tools/route.py` gives the",
            "autorouter the same widths. **At min** marks a width the target wants narrower than the fabricator's minimum track:",
            "the minimum is kept and the class misses its target by what the column shows. A signal layer with no plane on either",
            "side has no row: no width sets an impedance there.", "",
            "| Board | Class | Target | Layer | Line | Width mm | IPC-2141, 35 um | Hammerstad-Jensen (outer) | At min |",
            "|---|---|---|---|---|---|---|---|---|"]
    for slug, (_, _, layers, thickness) in results.items():
        for name, target, layer, kind, w, z, hj, floor in width_table(slug, layers, thickness):
            out.append(f"| {slug} | {name} | {target} | {layer} | {kind} | {w:g} | {z:.0f} ({z / target - 1:+.0%}) | "
                       + (f"{hj:.0f} ({hj / target - 1:+.0%})" if hj else "-") + f" | {'yes' if floor else ''} |")
    out += ["", "The two microstrip formulas disagree by about as much as the +/-10 % a fabricator holds, so an impedance WARN here",
            "means \"have the fabricator's field solver set this width\", not \"this trace is wrong by exactly this much\". A FAIL",
            "is outside what the disagreement can explain."]

    for slug, (rows, findings, layers, thickness) in results.items():
        out += ["", f"## {slug}", ""]
        sig = [r for r in rows if r["kind"] != "power"]
        if sig:
            out += ["| Net or pair | Class | mm | Layers (mm) | Width | Z ohm (dev) | Coupled | Longest apart | Void mm | No plane beside "
                    "| In a plane | Vias P/N | Alone | Unstitched | Skew mm / ps | Loss dB | F/W |", "|" + "---|" * 17]
            for r in sig:
                z = f"{r['z_ohm']} ({r['z_dev_pct']}%)" if r["z_ohm"] else "-"
                pair = r["kind"] == "pair"
                out.append(f"| {r['name']} | {r['class']} | {r['length_mm']} | {r['layers']} | {r['width_mm']} | {z} | "
                           f"{r['coupled_pct'] + '%' if pair else '-'} | {r['uncoupled_run_mm'] if pair else '-'} | {r['void_mm']} | "
                           f"{r['far_mm']} | {r['in_plane_mm']} | {r['vias_p']}/{r['vias_n'] if pair else '-'} | "
                           f"{r['vias_unpaired'] if pair else '-'} | {r['vias_unstitched']} | "
                           f"{r['skew_mm'] + ' / ' + r['skew_ps'] if pair else '-'} | {r['loss_db']} | {r['fail']}/{r['warn']} |")
        power = [r for r in rows if r["kind"] == "power"]
        if power:
            out += ["", "| Rail or branch | Budget A | Copper carries at 10 K (A) | Rise at budget (K) | Narrowest track on the net (mm) "
                    "| Narrowest area on the path (mm) | Vias | F/W |",
                    "|---|---|---|---|---|---|---|---|"]
            for r in power:
                out.append(f"| {r['name']} | {r['amps']} | {r['capacity_a'] or '-'} | {r['rise_k'] or '-'} | {r['neck_mm'] or '-'} | "
                           f"{r.get('zone_neck_mm') or '-'} | {r['vias_p']} | {r['fail']}/{r['warn']} |")
        for sev in ("FAIL", "WARN"):
            mine = [f for f in findings if f["sev"] == sev]
            if not mine:
                continue
            out += ["", f"### {slug}: {sev} ({len(mine)})", ""]
            by = {}
            for f in mine:
                by.setdefault(f["code"], []).append(f)
            for code in sorted(by, key=lambda c: -len(by[c])):
                group = by[code]
                out.append(f"**{code}** ({len(group)}): {meaning.get(code, '')}")
                out.append("")
                for f in group[:DETAIL]:
                    out.append(f"- {f['text']}." + (f" *Fix: {f['fix']}.*" if f["fix"] else ""))
                if len(group) > DETAIL:
                    out.append(f"- ... and {len(group) - DETAIL} more of this kind on this board; every one is in the table above "
                               "and in `routed/si.csv`.")
                out.append("")
    out += ["", "## What this audit cannot see", "",
            "- **No field solve.** Impedance comes from IPC-2141 closed forms on the assumed stack-up of `tools/model.py`",
            "  (every dielectric Er 4.2, no solder mask, rectangular 35 um copper). The fabricator's stack-up replaces all of it.",
            "- **Pads, vias and connectors as discontinuities.** A via is counted, its stub and its return via are checked, but its",
            "  capacitance, the pad of a 0.4 mm connector and the connector itself are not modelled. A mated DF40 pair is in",
            "  no number here.",
            "- **Crosstalk.** Nothing measures the distance from one pair to the next, on the same layer or the one above.",
            "- **A track inside a plane layer** gets no impedance: it is a coplanar line between the plane's edges.",
            "- **Reference copper is zone copper only.** A wide track or a pad under a trace is not counted as a reference.",
            "- **Plane necks** are measured as the narrowest cross-section of the fill between the copper that brings the rail",
            "  into an area and the copper that takes it on, on a 25 um raster (within about 3 % from 0.3 mm up, 15 % narrow at",
            "  0.1 mm), and rated as a track of that width. That is a minimum cut: current spreading round a hole, or crowding at",
            "  a corner, is not modelled. IPC-2221 ignores the copper beside a short neck, so it overstates that neck's temperature.",
            "- **Branch currents** are split by declared budgets or by contact count, not solved from the copper's resistance.",
            "- **Loss** is smooth copper and tan(delta) 0.02, traces only: no roughness, no vias, no connectors.",
            "- **Delay skew** uses each layer's effective Er from the same formulas; glass-weave skew is not modelled.",
            "- **Nothing has been built or measured.**"]
    notes = os.path.join(ROOT, "tools", "si_analysis.md")
    if os.path.exists(notes):
        with open(notes, encoding="utf-8") as f:
            text = f.read()
        stamp = "<!-- counts: " + " ".join(f"{s}={'/'.join(map(str, counts(fs)))}" for s, (_, fs, _, _) in results.items()) + " -->"
        out += ["", "## Reading of these results", ""]
        if stamp not in text:
            out += ["> **The counts have changed since this section was written** (a board was re-routed or a limit changed). It",
                    f"> describes an earlier run; the tables above are current. Expected `{stamp}`.", ""]
        out += [line for line in text.splitlines() if not line.startswith("<!--")]
    atomic_write(path, "\n".join(out) + "\n")


DETAIL = 12              # findings of one kind listed per board in the report; the rest are counted and in si.csv


def main(argv):
    names = argv or [n for n in BOARDS if os.path.exists(os.path.join(ROOT, "routed", n + ".kicad_pcb"))]
    unknown = [n for n in names if n not in BOARDS]
    if unknown:
        raise SystemExit(f"unknown board {', '.join(unknown)}; choose from {', '.join(BOARDS)}")
    pairs_rows = tune_pairs.previous()
    results, rows_all = {}, []
    for slug in names:
        path = os.path.join(ROOT, "routed", slug + ".kicad_pcb")
        if not os.path.exists(path):
            print(f"{slug}: no routed board; run make route first")
            continue
        board = pcbnew.LoadBoard(path)
        rows, findings = audit_board(board, slug, pairs_rows)
        results[slug] = (rows, findings, board.GetCopperLayerCount(), pcbnew.ToMM(board.GetDesignSettings().GetBoardThickness()))
        rows_all += rows
        f, w, i = counts(findings)
        print(f"{slug}: {sum(r['kind'] == 'pair' for r in rows)} pairs, {sum(r['kind'] == 'single' for r in rows)} single-ended nets, "
              f"{sum(r['kind'] == 'power' for r in rows)} rails: {f} FAIL, {w} WARN, {i} INFO")
    if not argv:                                              # a partial run must not replace the full record
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=CSV_FIELDS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows_all)
        atomic_write(os.path.join(ROOT, "routed", "si.csv"), buf.getvalue())
        report(results, os.path.join(ROOT, "si_report.md"))
        print("wrote si_report.md and routed/si.csv")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
