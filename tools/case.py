"""Enclosure for the stack with the HDMI adapter card, written as OpenSCAD (case/uno_case.scad).

The boards have no mounting holes. Two shells slide onto the mated stack from the short ends;
lips on their end walls grip each board's short edges. The lid is a finned aluminium heat sink
that screws into both shells, ties them together and presses on the compute module through a
thermal pad. A 30 mm fan sits flush in a pocket in the fins and blows down onto them.

Coordinates in the model: X along the boards (0..BW), Z up from the outside of the floor,
Y = BH - y of the stack frame, so the capture board's part side faces down.
"""
import json
import math
import os

import cooling
import kicad
from model import BH, BW, GAP_ADAPTER, GAP_COMPUTE, GAP_FRAME, PCB, ROOT, err, height, part_class

C = 0.25            # clearance between board edge and wall
WALL_END, WALL_SIDE, FLOOR, LID = 3.4, 1.6, 1.6, 2.0      # end walls carry the lid screws
SCREW_PILOT, SCREW_HEAD = 1.3, 3.0          # M1.6 thread-forming screw: pilot hole and pan head
LIP, LIP_T, LIP_GAP = 1.2, 1.0, 0.15        # lip reach from the wall, thickness, play to the board
# The module's top above its frame, and the gap the thermal pad fills. IMDT's 3D model of the module has
# a 0.7 mm board with parts up to 1.21 mm on it; 0.2 mm is allowed for the solder joint. Their data
# sheet gives 4 mm overall and their product page 2.9 mm, both with the parts on the underside, which
# hang in the frame's opening. Not measured: MODULE_TOL is what the pad is sized to take up.
MODULE_H, MODULE_TOL, PAD = 2.1, 0.15, 1.0
PAD_FREE = 1.5                              # uncompressed pad: it must be squeezed to conduct and to clamp
PLUG_W, PLUG_H = 11.5, 8.0                  # opening for a Micro-HDMI plug with its boot (assumed size)
USBC_W, USBC_H = 9.4, 3.4                   # the receptacle's shell: 8.94 x 3.26 mm, with tolerance
BATT_W, BATT_H = 8.6, 3.2                   # the battery lead's plug housing, where it passes the wall
USBC_BOOT_W, USBC_BOOT_H = 12.5, 7.0        # room for the plug's overmould
WALL_EDGE = 2.6                             # clear of the corner radius at the foot; the walls are chamfered
PIGTAIL_R = 2.0                             # U.FL pigtail: 1.13 mm coax with its bend radius, plus room
ANT_D, ANT_H = 3.2, 4.0                     # u.FL antenna plug, 3.2 mm across by 4 mm long
POWER_D, POWER_H = 4.6, 6.0                 # 24 V connector: 4.6 mm circle for the 3 A/5 A plug
RADIUS = 3.0                                # outside corner radius: as soft as the lid screws allow
VENT_W, VENT_H, VENT_PITCH, VENT_SLANT = 1.4, 3.4, 3.6, 25     # slanted vent slots in the long walls
FIN_TAPER = 3.0                             # the fins' top corners are cut back at both ends
FOOT_D, FOOT_DEPTH = 6.2, 0.5               # recesses for four 6 mm stick-on feet
WAIST_Z, WAIST_H, WAIST_D = 2.4, 0.9, 0.35  # a shadow band cut round the shells above the foot chamfer
BEAD_W, BEAD_H = 1.1, 0.45                  # raised rim framing the lid's fin field
GUARD_GROOVE_R, GUARD_GROOVE_W, GUARD_GROOVE_D = 16.0, 0.8, 0.25   # machined ring on the guard's face
LOGO = "UNO"                                # engraved 0.15 mm deep in the face of the outer fin
# Heat-sink fins on the lid: skived, many and thin. tools/cooling.py picked this as the best at 12 mm height
# with gaps no narrower than 1 mm (dust): the fan pushes about as much air and the fins have twice the area.
FIN, FIN_T, FIN_PITCH, FIN_N = 12.0, 0.6, 1.6, 22
R_SINK_MAX = 2.6                            # K/W, heat-sink base to air: 12 W peak then rises about 30 K
FAN, FAN_T, FAN_HOLES = 30.0, 6.5, 24.0     # Sunon MF30060V1, 30 x 30 x 6.5 mm, recessed flush into the fins
FAN_PART = "MF30060V1-1000U-A99"
# Fan guard: a 1.6 mm plate flush in a stepped recess in the fin tops, with concentric rings, four
# spokes and a hub, held by the fan's four M3 screws. The fan sits 1.6 mm deeper so nothing stands
# proud of the lid. GUARD_OPEN is what the guard leaves for the air, and the cooling model pays for it.
GUARD, GUARD_SQ = 1.6, 34.0
GUARD_RINGS, GUARD_RING_W = (26.0, 18.0, 10.0), 1.0
GUARD_SPOKES, GUARD_SPOKE_W, GUARD_HUB = 4, 1.2, 8.0
VENTS = 10                                  # vent slots per long wall, less any near a port opening
BEZEL_W, BEZEL_H, BEZEL_D = 1.2, 0.8, 0.30  # shallow machined port surround; does not change the envelope
BADGE_W, BADGE_H, BADGE_D = 18.0, 4.2, 0.25  # recessed identity badge on each long wall
# AI variant: Axelera's fan-cooled M.2 card (AXE-BME20M1AM01A02) hangs from a carrier board in a plinth
# under the stack. From the data sheet AX-000542-DS-10: card 80 x 22 mm, 1.9 mm of parts under the board,
# cooler 69 x 25 mm, 25.8 mm high over its screws; 10 W design power, removed by the cooler's own fan,
# which draws air in at its face and blows it out to both sides.
ACCEL_CARD, ACCEL_COOLER, PLINTH_ROOF, PLINTH_WALL = (80.0, 22.0), (69.0, 25.0, 25.8), 1.2, 2.0
ACCEL_SOCKET = 3.0                          # carrier to the card's board: socket height less the board
# bay: carrier 1.0, socket gap, card with cooler, 1.2 mm of air between the fan face and the door
ACCEL_CLEAR = 1.0 + ACCEL_SOCKET + ACCEL_COOLER[2] + 1.2
# The card is fitted from below, like a laptop's drive: a door in the plinth floor comes off with four
# screws, the card goes into its socket at an angle and is pressed down, the door goes back. The carrier
# board with the socket rides in a groove in each long wall of the bay, so the shells capture it as they
# slide on, the way they grip the other boards. Four short posts take the door screws.
DOOR, DOOR_T, DOOR_SCREW_X, DOOR_SCREW_Y, POST_D = (86.0, 32.4), 1.0, 30.0, 14.4, 3.2
PLINTH_R = 5.0                              # corner radius of the plinth
VIEW = (58, 0, 34)                          # camera angles of the renders
FACE_DOWN = {"uno_capture", "uno_adp_hdmi", "uno_adp_gmsl", "uno_adp_gmsl12"}
COLOR = {"pcb": "#2f7d3b", "ic": "#3a3a3a", "conn": "#c9c2ae", "passive": "#b08d57", "module": "#8fa3b8"}


def stack_box(b, p):
    """Courtyard of a part in the frame of the stack: (x0, y0, x1, y1)."""
    x, y, w, h = p.box
    (xa, ya), (xb, yb) = b.stack_xy(x, y), b.stack_xy(x + w, y + h)
    return min(xa, xb), min(ya, yb), max(xa, xb), max(ya, yb)


def check_heights(capture, adapters, compute, som=None):
    """Parts that face each other across a board-to-board gap must not touch."""
    for lower, side_l, upper, side_u, gap in (
            [(capture, "top", a, "bottom", GAP_ADAPTER) for a in adapters]
            + [(capture, "bottom", compute, "bottom", GAP_COMPUTE)]
            + ([(compute, "top", som, "bottom", GAP_FRAME)] if som else [])):
        for p in lower.parts:
            for q in upper.parts:
                if p.side != side_l or q.side != side_u or not (height(p) and height(q)):
                    continue
                a, c = stack_box(lower, p), stack_box(upper, q)
                if a[0] < c[2] and c[0] < a[2] and a[1] < c[3] and c[1] < a[3] and \
                        height(p) + height(q) > gap - 0.3:
                    err(f"{lower.slug} {p.ref} ({height(p)} mm) and {upper.slug} {q.ref} "
                        f"({height(q)} mm) do not fit in the {gap} mm gap")
    for squeeze in (1 - (PAD - MODULE_TOL) / PAD_FREE, 1 - (PAD + MODULE_TOL) / PAD_FREE):
        if not 0.2 <= squeeze <= 0.45:               # at both ends of the module height range
            err(f"thermal pad: {PAD_FREE} mm pad would be compressed {squeeze:.0%}, outside 20 to 45%")
    for p in capture.parts:           # the compute board's own parts need the rest of that gap
        if p.side == "bottom" and height(p) > 1.2:
            err(f"uno_capture {p.ref}: {height(p)} mm tall, limit on the bottom side is 1.2 mm")
    for p in compute.parts:           # nothing on the compute board may reach the board it faces
        limit = GAP_FRAME - 0.3 if p.side == "top" else GAP_COMPUTE - 0.3
        if height(p) > limit and not p.key.startswith("DF40"):
            err(f"uno_compute {p.ref}: {height(p)} mm tall, the gap on its {p.side} side leaves {limit:g} mm")
    if som:                           # the module's underside parts hang in the frame's opening: keep it clear below
        (cx, cy, cw, ch), = som.cutouts
        for p in compute.parts:
            x, y, w, h = p.box or (0, 0, 0, 0)
            # J5 and J6 mate with the frame's own plugs on its ring; only their courtyards reach the opening
            if p.side == "top" and x < cx + cw and cx < x + w and y < cy + ch and cy < y + h and height(p) > 0.6 \
                    and not p.key.startswith("DF40"):
                err(f"uno_compute {p.ref}: {height(p)} mm tall under the module's opening, limit 0.6 mm")


WALLS = ("x0", "x1", "y0", "y1")      # the two end walls, then the two long walls


def wall_ports(adapter, compute, z):
    """Every opening the ports need, each on the wall nearest its part: [(wall, a, z, w, h, depth, full, label)].
    a is measured along that wall (y for the end walls, x for the long walls); z from the outer floor.
    Micro-HDMI sockets sit at the end of the card, so they open at the end wall behind them. Coax
    pigtails leave the floor side of the adapter card and go out under it through a long wall, which
    keeps the lips that grip the card's ends whole. The compute board's ports are on its underside: the
    USB-C shell, the battery plug and the antenna pigtails open between it and the capture board."""
    rows = []

    def nearest(x0, x1, y0, y1, walls=("x0", "x1", "y0", "y1")):
        d = {"x0": x0, "x1": BW - x1, "y0": y0, "y1": BH - y1}
        return min((w for w in walls), key=lambda w: d[w])

    def put(wall, a, zz, w, h, d, full, label):
        # the shell's floor stands 1.6 mm above the outside, on an 0.8 mm chamfer: an opening that would
        # reach below the floor starts at it instead, so the wall keeps its foot
        zz = max(zz, FLOOR + h / 2) if full else zz
        a = BH - a if wall in ("x0", "x1") else a          # the SCAD measures Y from BH down, as the stack does
        rows.append((wall, round(a, 2), round(zz, 2), round(w, 2), round(h, 2), round(d, 2), bool(full), label))

    def box(b, p):
        x, y, w, h = p.box
        (xa, ya), (xb, yb) = b.stack_xy(x, y), b.stack_xy(x + w, y + h)
        return min(xa, xb), min(ya, yb), max(xa, xb), max(ya, yb)

    for p in adapter.parts:
        if not p.box:
            continue
        x0, y0, x1, y1 = box(adapter, p)
        if p.key == "HDMI_D":                       # plug enters along x, so the end wall it points at
            wall = "x0" if (x0 + x1) / 2 < BW / 2 else "x1"
            put(wall, (y0 + y1) / 2, z["sock"], PLUG_W, PLUG_H, WALL_END + 2.1, True,
                f"Micro-HDMI {p.ref} with its plug boot")
        elif p.key == "UFL":                        # pigtail dives under the card and out sideways
            wall = "y0" if (y0 + y1) / 2 < BH / 2 else "y1"
            put(wall, (x0 + x1) / 2, z["adp"] - 1.25, 2 * PIGTAIL_R, 2.5, WALL_SIDE + 2.1, True,
                f"coax pigtail of {p.ref}")
    for p in compute.parts:
        if not p.box or p.key not in ("USBC", "UFL", "BATT"):
            continue
        x0, y0, x1, y1 = box(compute, p)
        wall = nearest(x0, x1, y0, y1)
        a = (y0 + y1) / 2 if wall in ("x0", "x1") else (x0 + x1) / 2
        deep = WALL_END + 2.1 if wall in ("x0", "x1") else WALL_SIDE + 2.1
        zz = z["cmp"] - height(p) / 2 if p.side == "bottom" else z["cmp"] + PCB["uno_compute"] + height(p) / 2
        if p.key == "USBC":
            put(wall, a, zz, USBC_W, USBC_H, deep, True, f"USB-C {p.ref}")
            put(wall, a, zz, USBC_BOOT_W, USBC_BOOT_H, 2.6, False, f"USB-C {p.ref}, plug boot")
        elif p.key == "UFL":                        # its plug is below the board, so only a coax leaves
            put(wall, a, z["cmp"] - 1.25, 2 * PIGTAIL_R, 2.5, deep, True, f"antenna pigtail of {p.ref}")
        else:
            put(wall, a, zz, BATT_W, BATT_H, deep, True, f"24 V input {p.ref}")
    return rows


def lip_segments(keep, z0, openings):
    """The intervals along a lip ledge left after the openings at that end cut through its level."""
    spans = [keep]
    for wall, a, zz, w, h, d, full, name in openings:
        if wall not in ("x0", "x1") or not (zz - h / 2 < z0 + LIP_T and zz + h / 2 > z0):
            continue
        if not full and wall == "x0" and d - 1 < WALL_END - 0.2:   # an outside recess (hole_x from X0 - 1) that
            continue                                               # ends inside the end wall leaves the lip whole
        cut0, cut1 = a - w / 2 - 0.4, a + w / 2 + 0.4
        spans = [piece for lo, hi in spans
                 for piece in ((lo, min(hi, cut0)), (max(lo, cut1), hi)) if piece[1] - piece[0] > 1.5]
    return [(round(lo, 2), round(hi, 2)) for lo, hi in spans]


def check_wall_ports(z, rows):
    """Two openings may not overlap on one wall, must stay between the floor and the top of the shell,
    and must clear the flat-cable slots in the long walls (they share the adapter level)."""
    for wall in WALLS:
        items = [r for r in rows if r[0] == wall]
        for i, (_, a, zz, w, h, _, full, name) in enumerate(items):
            lo = FLOOR if wall in ("x0", "x1") else FLOOR + 0.2
            edge = max(lo, WALL_EDGE) if wall in ("y0", "y1") else lo
            if full and (zz - h / 2 < edge - 1e-6 or zz + h / 2 > z["top"] - 1.2 + 1e-6):
                err(f"case: the opening for {name} on the {wall} wall leaves the shell "
                    f"({zz - h / 2:.1f} to {zz + h / 2:.1f} mm, shell {lo:.1f} to {z['top'] - 1.2:.1f})")
            for _, a2, z2, w2, h2, _, full2, n2 in items[i + 1:]:
                if full and full2 and abs(a - a2) < (w + w2) / 2 - 1e-6 and abs(zz - z2) < (h + h2) / 2 - 1e-6:
                    err(f"case: the openings for {name} and {n2} overlap on the {wall} wall")
    for _, a, zz, w, h, _, full, name in (r for r in rows if r[0] in ("y0", "y1")):
        if full and abs(a - BW / 2) < (BW - 8) / 2 + w / 2 and abs(zz - (z["cap"] - 1.25)) < h / 2 + 1.05:
            err(f"case: the opening for {name} covers the flat-cable slot on its long wall")


def levels(adapter, lift=0.0):
    """Z of each board's lower face, of the wall top and of the whole case."""
    outer = max(height(p) for p in adapter.parts if p.side == "top")
    z_adp = max(FLOOR + outer + 0.4, 0.8 + PLUG_H / 2 + outer / 2) + lift     # room for the plug boots
    z_cap = z_adp + PCB[adapter.slug] + GAP_ADAPTER
    z_cmp = z_cap + PCB["uno_capture"] + GAP_COMPUTE
    z_som = z_cmp + PCB["uno_compute"] + GAP_FRAME
    z_top = z_som + PCB["uno_som"] + MODULE_H + PAD
    return dict(adp=z_adp, cap=z_cap, cmp=z_cmp, som=z_som, top=z_top, sock=z_adp - outer / 2)


def _lip_lines(end, y_spans, z_level):
    """Generate OpenSCAD lip() calls for one board's ledge at one z level, at both ends."""
    return "\n".join(f"    lip({end}, {a:.2f}, {b:.2f}, {z_level});" for a, b in y_spans)


def _blocks(b, z, parts_height):
    """Boxes for one board, in the frame of the case: the PCB and one per part, each
    (x, y, z, w, d, h, kind, board, reference)."""
    t, down = PCB[b.slug], b.slug in FACE_DOWN
    x0, y0 = b.stack_xy(0, 0)
    x1, y1 = b.stack_xy(b.w, b.h)
    out = [(min(x0, x1), BH - max(y0, y1), z, b.w, b.h, t, "pcb", b.slug, "")]
    for p in b.parts:
        hgt = parts_height.get(p.key, height(p))
        if not hgt:
            continue
        sx0, sy0, sx1, sy1 = stack_box(b, p)
        below = (p.side == "top") == down
        cls = part_class(p.key, p.fp)
        kind = {"connector": "conn", "capacitor": "passive", "resistor": "passive", "ferrite": "passive",
                "copper": "passive"}.get(cls, "ic")
        out.append((sx0, BH - sy1, z - hgt if below else z + t, sx1 - sx0, sy1 - sy0, hgt, kind, b.slug, p.ref))
    return out


def fin_area(length, width):
    """Wetted area of the lid in m2: base plus both faces of every fin, less what the fan pocket removes."""
    run, pocket = length - 8, FAN + 0.6
    area = length * width
    for i in range(FIN_N):
        if abs((i - (FIN_N - 1) / 2) * FIN_PITCH) < pocket / 2:       # cut down to the fan seat
            area += 2 * (FIN - FAN_T) * pocket + 2 * FIN * (run - pocket)
        else:
            area += 2 * FIN * run + FIN_T * run
    return area / 1e6


def guard_open():
    """Fraction of the fan's opening the guard leaves for the air: rings, spokes and hub take the rest."""
    disc = math.pi / 4 * FAN ** 2
    rings = sum(math.pi / 4 * (d * d - (d - 2 * GUARD_RING_W) ** 2) for d in GUARD_RINGS)
    spokes = GUARD_SPOKES * (FAN / 2 - GUARD_HUB / 2 + 1.0) * GUARD_SPOKE_W
    hub = math.pi / 4 * GUARD_HUB ** 2
    return 1 - (rings + spokes + hub) / disc


def validate_case_geometry():
    """Return actionable errors for impossible or unsafe enclosure parameters.

    The SCAD generator is intentionally data-driven. A typo in a constant should stop generation
    before OpenSCAD produces a visually plausible but unmanufacturable shell, so these checks cover
    positivity, wall/fastener margin, fin/guard relationships, and the badge/port relief depths.
    """
    issues = []

    def need(condition, message):
        if not condition:
            issues.append(message)

    need(all(math.isfinite(v) and v > 0 for v in (WALL_END, WALL_SIDE, FLOOR, LID, FIN, FIN_T,
                                                  FIN_PITCH, FAN, FAN_T, GUARD, GUARD_SQ)),
         "case: all wall, lid, fin, fan and guard dimensions must be positive finite numbers")
    need(int(FIN_N) == FIN_N and FIN_N >= 4, "case: FIN_N must be an integer of at least 4")
    need(FIN_PITCH > FIN_T, "case: fin pitch must be larger than fin thickness")
    need(FIN_PITCH - FIN_T >= 0.999,
         f"case: {FIN_PITCH - FIN_T:g} mm between fins clogs with dust; keep 1 mm")
    need((WALL_END - SCREW_PILOT) / 2 >= 1.0,
         f"case: {(WALL_END - SCREW_PILOT) / 2:.2f} mm of wall beside the lid screws, need 1.0 mm")
    need(SCREW_HEAD <= WALL_END, "case: lid screw heads overhang the end of the lid")
    need(GUARD < FIN - FAN_T, f"case: the {GUARD:g} mm fan guard leaves no fan seat under the fins")
    need(GUARD_SQ >= FAN + 2, f"case: fan guard {GUARD_SQ:g} mm square does not cover the {FAN:g} mm fan")
    need(0.55 <= guard_open() <= 1.0, f"case: the fan guard leaves {guard_open():.0%} of the fan open, need 55%")
    need(all(0 < d < FAN for d in GUARD_RINGS) and tuple(sorted(GUARD_RINGS, reverse=True)) == tuple(GUARD_RINGS),
         "case: guard rings must be strictly inside the fan and sorted from outer to inner")
    need(0 < BEZEL_D < min(WALL_END, WALL_SIDE), "case: port bezel depth must fit inside the wall")
    need(0 < BADGE_D < WALL_SIDE and BADGE_W > BADGE_H > 0,
         "case: badge must be a shallow positive wall recess")
    return issues


def write(capture, adapter, compute, som, others=(), accel=False, name="uno_case"):
    """One case for the stack. `adapter` sets the plug openings; every card in `others` must fit the same
    case and is modelled beside it for its own clash check."""
    for issue in validate_case_geometry():
        err(issue)
    # the plinth roof must stay under the plugs at both ends, so the stack is lifted by the bay plus 0.3 mm
    pt = FLOOR + ACCEL_CLEAR + PLINTH_ROOF if accel else 0.0
    z0 = levels(adapter)
    z = levels(adapter, max(0.0, pt + 0.3 - (z0["sock"] - PLUG_H / 2)) if accel else 0.0)
    half = ACCEL_CARD[0] / 2 + 3 + C + PLINTH_WALL            # card, 3 mm of carrier each end, wall
    px0, px1 = (BW / 2 - half, BW / 2 + half) if accel else (-C - WALL_END, BW + C + WALL_END)
    blocks = _blocks(adapter, z["adp"], {}) + _blocks(capture, z["cap"], {"DF40_J3": GAP_ADAPTER, "DF40_J4": GAP_COMPUTE})
    blocks += _blocks(compute, z["cmp"], {"DF40_S15": GAP_FRAME}) + _blocks(som, z["som"], {})
    mx0, my0, mx1, my1 = stack_box(som, next(p for p in som.parts if p.key == "SOM"))      # the module, on its frame
    blocks.append((mx0, BH - my1, z["som"] + PCB["uno_som"], mx1 - mx0, my1 - my0, MODULE_H, "module", "uno_som", "module"))
    if accel:                                   # carrier board and the card on it, on the plinth floor
        cx, cl = BW / 2, ACCEL_CARD[0]
        top = FLOOR + ACCEL_CLEAR - 0.2                          # carrier at the top of the bay, card under it
        blocks.append((cx - cl / 2 - 3, 1.5, top - 1.0, cl + 6, BH - 3.0, 1.0, "pcb", "accel", ""))
        deep = ACCEL_SOCKET + ACCEL_COOLER[2]                    # card and cooler, as one envelope 25 mm wide
        blocks.append((cx - cl / 2, BH / 2 - ACCEL_COOLER[1] / 2, top - 1.0 - deep, cl, ACCEL_COOLER[1], deep - 0.2, "module",
                       "accel", "card"))
    plinth_solid = ("            hull() {                                                  // plinth, chamfered top and bottom\n"
                    "                for (z = [0, PT - 0.01]) translate([(PX0 + PX1) / 2, (Y0 + Y1) / 2, z])\n"
                    f"                    linear_extrude(0.01) rr(PX1 - PX0 - 1.6, Y1 - Y0 - 1.6, {PLINTH_R - 0.8});\n"
                    "                translate([(PX0 + PX1) / 2, (Y0 + Y1) / 2, 0.8])\n"
                    f"                    linear_extrude(PT - 1.6) rr(PX1 - PX0, Y1 - Y0, {PLINTH_R});\n"
                    "            }\n" if accel else "")
    plinth_cut = (f"            translate([PX0 + {PLINTH_WALL}, 2, FL])\n"
                  f"                cube([PX1 - PX0 - {2 * PLINTH_WALL}, BH - 4, {ACCEL_CLEAR}]);\n"
                  f"            translate([PX0 + {PLINTH_WALL}, 1.3, FL + {ACCEL_CLEAR - 1.3}])               // grooves for the carrier\n"
                  f"                cube([PX1 - PX0 - {2 * PLINTH_WALL}, BH - 2.6, 1.2]);\n"
                  "            for (i = [0 : 19]) for (y = [Y0 - 0.5, BH - 2.5])            // exhaust slots beside the cooler\n"
                  f"                translate([CX + (i - 9.5) * {VENT_PITCH}, y + 5, FL + {ACCEL_CLEAR / 2 - 1:g}]) rotate([90, 0, 0])\n"
                  f"                    linear_extrude(5) rotate({VENT_SLANT}) rr({VENT_W}, 13, {VENT_W / 2 - 0.05});\n"
                  "            for (x = [-C, BW + C - 3.8])                             // grooves for the two tails of the PCIe flex\n"
                  "                translate([x, BH + C - 0.01, FL]) cube([3.8, 0.6, ZM - FL]);\n"
                  "            translate([-C, BH + C - 0.01, ZM - 2.6])   // relief where the flex leaves its connector and turns down\n"
                  "                cube([BW + 2 * C, 0.6, 2.6]);\n"
                  f"            translate([CX - {DOOR[0] / 2 - 2}, CY - {DOOR[1] / 2 - 3.2}, -1])        // door opening\n"
                  f"                cube([{DOOR[0] - 4}, {DOOR[1] - 6.4}, FL + 2]);\n"
                  f"            translate([CX, CY, -0.01]) linear_extrude({DOOR_T + 0.01})            // rebate: the door sits flush\n"
                  f"                rr({DOOR[0] + 0.4}, {DOOR[1] + 0.4}, 1.7);\n"
                  "            for (e = [0, 1]) for (i = [0 : 4])              // vents over the card's ends\n"
                  "                translate([(e ? X1 + 3 : PX0 + 4) + i * 3, CY - 8, PT - 2]) cube([1.6, 16, 3]);\n"
                  if accel else "")
    posts = ("    for (dx = [-1, 1]) for (dy = [-1, 1])                           // posts for the door screws\n"
             f"        translate([CX + dx * {DOOR_SCREW_X}, CY + dy * {DOOR_SCREW_Y}, {DOOR_T}])\n"
             f"            cylinder(d = {POST_D}, h = 4.2);\n" if accel else "")
    post_holes = ("    for (dx = [-1, 1]) for (dy = [-1, 1])                           // door screws, M1.6 thread-forming\n"
                  f"        translate([CX + dx * {DOOR_SCREW_X}, CY + dy * {DOOR_SCREW_Y}, -0.1]) cylinder(d = {SCREW_PILOT}, h = 5);\n"
                  if accel else "")
    feet = ("" if accel else                       # the AI case carries its feet on the door
            "    for (x = [PX0 + 5, PX1 - 5]) for (y = [Y0 + 5, Y1 - 5]) {                            // stepped foot recesses\n"
            f"        translate([x, y, -0.01]) cylinder(d = {FOOT_D}, h = {FOOT_DEPTH});\n"
            f"        translate([x, y, -0.01]) cylinder(d = {FOOT_D + 0.8}, h = {FOOT_DEPTH - 0.25});\n"
            "    }\n")
    door = ("module door() difference() {\n"
            f"    translate([CX, CY, 0]) linear_extrude({DOOR_T}) rr({DOOR[0]}, {DOOR[1]}, 1.5);\n"
            "    for (i = [0 : 17])                                              // intake grille under the cooler's fan\n"
            "        translate([CX + (i - 8.5) * 3.6, CY, -1]) linear_extrude(3) rotate(25) rr(1.6, 20, 0.75);\n"
            "    for (dx = [-1, 1]) for (dy = [-1, 1])\n"
            f"        translate([CX + dx * {DOOR_SCREW_X}, CY + dy * {DOOR_SCREW_Y}, -1]) cylinder(d = 1.9, h = 3);\n"
            "}\n" if accel else "module door() {}\n")
    ports = wall_ports(adapter, compute, z)
    check_wall_ports(z, ports)
    # side vents: at the height of the board gap, in the stretches of each long wall that no port
    # opening uses (the 24 V plug and the antenna pigtail are on one of them)
    vz = z["cap"] + PCB["uno_capture"] + GAP_COMPUTE / 2
    slots = [round(BW / 2 + (i - (VENTS - 1) / 2) * VENT_PITCH, 2) for i in range(VENTS)]
    vents = {}
    for wall in ("y0", "y1"):
        busy = [(a, ww) for wh, a, zz, ww, h, _, full, _ in ports
                if full and wh == wall and abs(zz - vz) < h / 2 + VENT_H / 2]
        vents[wall] = [x for x in slots if all(abs(x - a) > ww / 2 + VENT_W / 2 + 0.6 for a, ww in busy)]
        if not vents[wall]:
            err(f"case: no room for a side vent on the {wall} wall")
    cap_keep = (BH - capture.keep[0][2] + 0.2, BH - capture.keep[0][1] - 0.2)
    cap_under = lip_segments(cap_keep, z["cap"] - LIP_GAP - LIP_T, ports)
    cap_over = lip_segments(cap_keep, z["cap"] + PCB["uno_capture"] + LIP_GAP, ports)
    cap_lips = "\n".join(_lip_lines(e, seg, level) for e in (0, 1)
                         for seg, level in ((cap_under, "ZC - LG - LT"), (cap_over, "ZC + TC + LG")) if seg)
    # The compute board's ledge and the frame's, in the strips of its short edges the board keeps free
    # underneath and on top (Board.keep). The board is flipped, so its y is the Y of the case.

    def ledges(side, level, name):
        strips = [(y0 + 0.2, y1 - 0.2) for s, y0, y1 in compute.keep if s in (None, side)]
        spans = [seg for strip in strips for seg in lip_segments(strip, level - LIP_GAP - LIP_T, ports)]
        if sum(b - a for a, b in spans) < 6.0:
            err(f"case: {sum(b - a for a, b in spans):.1f} mm of ledge under the {name} at each end, need 6 mm")
        return spans

    cmp_lips = "\n".join(_lip_lines(e, ledges("bottom", z["cmp"], "compute board"), "ZM - LG - LT") for e in (0, 1))
    som_lips = "\n".join(_lip_lines(e, ledges("top", z["som"], "module frame"), "ZF - LG - LT") for e in (0, 1))
    extra = ""                                  # the other cards, each in the same case
    for o in others:
        if o.keep != adapter.keep or o.h != adapter.h:
            err(f"case: {o.slug} does not share the outline and edge strips of {adapter.slug}")
        tall = max(height(p) for p in o.parts if p.side == "top")
        if tall > z["adp"] - FLOOR - 0.4:
            err(f"case: {o.slug} needs {tall} mm under the card, the case has {z['adp'] - FLOOR - 0.4:.1f} mm")
        rows = _blocks(o, z["adp"], {}) + blocks[len(_blocks(adapter, z["adp"], {})):]
        body = "\n".join(f'    color("{COLOR[k]}") translate([{x:.2f}, {y:.2f}, {zz:.2f}]) cube([{w:.2f}, {d:.2f}, {h:.2f}]);'
                         for x, y, zz, w, d, h, k, *_ in rows)
        extra += (f"module boards_{o.slug}() {{\n{body}\n}}\n"
                  f'if (part == "clash_{o.slug}") '
                  f"intersection() {{ union() {{ half_a(); half_b(); lid(); door(); }} boards_{o.slug}(); }}\n")
    adp_keep = [(BH - adapter.y0 - k[2] + 1.1, BH - adapter.y0 - k[1] - 1.1) for k in adapter.keep][0]
    adp_under = lip_segments(adp_keep, z["adp"] - LIP_GAP - LIP_T, ports)
    adp_over = lip_segments(adp_keep, z["adp"] + PCB[adapter.slug] + LIP_GAP, ports)
    adp_lips = "\n".join(_lip_lines(e, seg, level) for e in (0, 1)
                         for seg, level in ((adp_under, "ZA - LG - LT"), (adp_over, "ZA + TA + LG")))
    fan_hdr = next(p for p in compute.parts if p.key == "FAN_HDR")
    cubes = "\n".join(f'    color("{COLOR[k]}") translate([{x:.2f}, {y:.2f}, {zz:.2f}]) cube([{w:.2f}, {d:.2f}, {h:.2f}]);'
                      for x, y, zz, w, d, h, k, *_ in blocks)
    size = (px1 - px0, BH + 2 * C + 2 * WALL_SIDE, z["top"] + LID + FIN)
    cool = cooling.evaluate(FIN, FIN_T, FIN_PITCH, FIN_N, FIN - FAN_T - GUARD, FAN + 0.6, size[0] - 8,
                            FAN_PART, guard_open=guard_open())
    if cool["r_sink"] > R_SINK_MAX:
        err(f"case: heat sink is {cool['r_sink']} K/W in the airflow model, need {R_SINK_MAX}")
    scad = f"""// Generated by tools/case.py. Do not edit: change the constants there and run tools/gen.py.
// Enclosure for the UNO stack with either camera adapter card. Outside {size[0]:g} x {size[1]:g} x {size[2]:g} mm.
// Render one piece with  openscad -D 'part="half_a"' -o half_a.stl uno_case.scad
part = "assembly";       // half_a | half_b | lid | assembly | dimensions | open | exploded | clash
$fn = 48;
BW = {BW}; BH = {BH}; C = {C}; WE = {WALL_END}; WS = {WALL_SIDE}; FL = {FLOOR}; LID = {LID};
ZA = {z['adp']:.2f}; ZC = {z['cap']:.2f}; ZM = {z['cmp']:.2f}; ZF = {z['som']:.2f}; ZT = {z['top']:.2f}; ZS = {z['sock']:.2f};
TA = {PCB[adapter.slug]}; TC = {PCB['uno_capture']}; TM = {PCB['uno_compute']}; TF = {PCB['uno_som']};
LIP = {LIP}; LT = {LIP_T}; LG = {LIP_GAP};
R = {RADIUS};                                   // outside corner radius
FIN = {FIN}; FIN_T = {FIN_T}; FIN_P = {FIN_PITCH}; FIN_N = {FIN_N};   // heat-sink fins on the lid
FAN = {FAN}; FAN_T = {FAN_T}; FAN_HOLES = {FAN_HOLES};
GUARD = {GUARD}; GUARD_SQ = {GUARD_SQ}; GUARD_RINGS = {list(GUARD_RINGS)};
GUARD_RING_W = {GUARD_RING_W}; GUARD_SPOKES = {GUARD_SPOKES}; GUARD_SPOKE_W = {GUARD_SPOKE_W}; GUARD_HUB = {GUARD_HUB};
FAN_SEAT = FIN - FAN_T - GUARD;   // the fan sits GUARD mm deeper, under its guard
X0 = -C - WE; X1 = BW + C + WE; Y0 = -C - WS; Y1 = BH + C + WS; SPLIT = BW / 2;
CX = BW / 2; CY = BH / 2;
PT = {pt:g}; PX0 = {px0:g}; PX1 = {px1:g};       // plinth top and ends (the case ends when there is no plinth)
SCREWS = [[X0 + WE / 2, 0.9], [X0 + WE / 2, BH - 0.9], [X1 - WE / 2, 0.9], [X1 - WE / 2, BH - 0.9]];
// openings: [wall, a, z, width, height, depth, full]; a is y for the end walls and x for the long walls
// corner radius of each opening: a port, not a porthole
PORTS = {json.dumps([[w, a, zz, ww, hh, d, 1 if full else 0, round(min(1.6, hh / 2 - 0.3), 2)]
                     for w, a, zz, ww, hh, d, full, _ in ports])};
FAN_Y = {fan_hdr.y:g};
VENTS_Y0 = {json.dumps(vents["y0"])}; VENTS_Y1 = {json.dumps(vents["y1"])}; VENT_Z = {round(vz, 2)};

// ---- helpers ----
module rr(w, h, r) offset(r = r) square([w - 2 * r, h - 2 * r], center = true);       // rounded rectangle
module plate(z0, z1, inset = 0) translate([(X0 + X1) / 2, (Y0 + Y1) / 2, z0])
    linear_extrude(z1 - z0) rr(X1 - X0 - 2 * inset, Y1 - Y0 - 2 * inset, R - inset);
module hole_x(x, yc, zc, w, h, r, d) translate([x, yc, zc]) rotate([90, 0, 90]) linear_extrude(d) rr(w, h, r);
module hole_y(xc, y, zc, w, h, r, d) translate([xc, y + d, zc]) rotate([90, 0, 0]) linear_extrude(d) rr(w, h, r);

// ---- shells ----
module lip(end, y0, y1, z0) translate([end == 0 ? -C : BW + C - LIP, y0, z0]) cube([LIP, y1 - y0, LT]);
module lips() for (e = [0, 1]) {{
    // adapter card: the strips of its short edges that carry no connector
{adp_lips}
    // capture board: between its two flat-cable connectors, less any opening that passes its level
{cap_lips}
    // compute board: a ledge underneath, less any opening that passes its level; the lid holds it down
{cmp_lips}
    // module frame: a ledge underneath, in the gap its plugs leave above the compute board
{som_lips}
}}
module openings() {{
    for (o = PORTS)                                                // every port: sockets, pigtails, USB-C, 24 V, antennas
        if (o[0] == "x0" || o[0] == "x1")
            hole_x(o[0] == "x0" ? X0 - 1 : BW + C - 0.02, o[1], o[2], o[3], o[4], o[7], o[5]);
        else                                                       // from outside the long wall, through it, into the cavity
            hole_y(o[1], o[0] == "y0" ? Y0 - 1 : Y1 + 1 - (WS + 2.2), o[2], o[3], o[4], o[7], WS + 2.2);
    // shallow, rounded port bezels: a visual alignment cue and a lead-in for the cable boot,
    // but intentionally less than one fifth of the wall thickness so strength is unchanged
    for (o = PORTS)
        if (o[0] == "x0" || o[0] == "x1")
            hole_x(o[0] == "x0" ? X0 - 0.01 : X1 - {BEZEL_D} - 0.01, o[1], o[2],
                   o[3] + {BEZEL_W}, o[4] + {BEZEL_H}, min(1.6, o[4] / 2 - 0.25), {BEZEL_D} + 0.02);
        else
            hole_y(o[1], o[0] == "y0" ? Y0 - 0.01 : Y1 + 0.01, o[2],
                   o[3] + {BEZEL_W}, o[4] + {BEZEL_H}, min(1.6, o[4] / 2 - 0.25), {BEZEL_D} + 0.02);
    // recessed UNO identity badge, mirrored on both long walls; it is cut, not printed-on,
    // so the mark survives a dark shell and remains machinable in the same setup
    for (badge = [[Y0 - 0.01, -90], [Y1 + 0.01, 90]])
        translate([CX, badge[0], {FLOOR + 2.2}]) rotate([badge[1], 0, 0]) linear_extrude({BADGE_D} + 0.02)
            difference() {{
                rr({BADGE_W}, {BADGE_H}, 1.0);
                text("{LOGO}", size = 2.5, font = "DejaVu Sans:style=Bold", spacing = 0.5,
                     halign = "center", valign = "center");
            }}
    for (y = [Y0 - 1, BH + C - 0.2])                               // 60-way flat cables, one slot per long wall
        hole_y(CX, y, ZC - 1.25, BW - 8, 2.1, 0.9, WS + 1.2);
    hole_x(X0 - 1, FAN_Y, ZM - 1.7, 6, 3.4, 1, WE + 1.02);                               // fan plug
    translate([X0 - 0.01, FAN_Y - 1.3, ZM - 1.7]) cube([1.3, 2.6, ZT]);                  // fan cable channel
    for (y = [Y0 - 0.01, Y1 - 0.34])                                                     // shell split: a fine shadow line
        translate([SPLIT - 0.25, y, FL]) cube([0.5, 0.35, ZT - FL]);
    for (i = VENTS_Y0) translate([i, Y0 - 1 + WS + 1.2, VENT_Z]) rotate([90, 0, 0])   // slanted side vents
        linear_extrude(WS + 1.2) rotate({VENT_SLANT}) rr({VENT_W}, {VENT_H}, {VENT_W / 2 - 0.05});
    for (i = VENTS_Y1) translate([i, BH + C - 0.2 + WS + 1.2, VENT_Z]) rotate([90, 0, 0])
        linear_extrude(WS + 1.2) rotate({VENT_SLANT}) rr({VENT_W}, {VENT_H}, {VENT_W / 2 - 0.05});
    translate([CX, CY, {WAIST_Z}]) linear_extrude({WAIST_H})            // waistline: a shadow band round the shells
        difference() {{ rr(X1 - X0 + 2, Y1 - Y0 + 2, R + 1); rr(X1 - X0 - {2 * WAIST_D}, Y1 - Y0 - {2 * WAIST_D}, R - {WAIST_D}); }}
{feet}{post_holes}    for (i = [-3 : 3])                                       // floor vents, centred on the fan
        translate([CX + i * 3.6, CY, -1]) linear_extrude(FL + 2) rr(1.6, 16, 0.75);
    for (s = SCREWS) translate([s[0], s[1], ZT - 8]) cylinder(d = {SCREW_PILOT}, h = 8.1);         // M1.6 thread-forming
}}
module body() difference() {{
    union() {{
        difference() {{
            union() {{
                hull() {{ plate(0, 0.01, 1.2); plate(1.2, ZT); }}        // chamfered bottom edge
{plinth_solid}            }}
            translate([-C, -C, FL]) cube([BW + 2 * C, BH + 2 * C, ZT]);
{plinth_cut}        }}
        lips();
{posts}    }}
    openings();
}}
{door}
module tongue(g) translate([SPLIT - 0.01, 3 - g, FL / 2 - g]) cube([3.01 + g, BH - 6 + 2 * g, FL / 2 + g + 0.01]);
module half_a() union() {{
    intersection() {{ body(); translate([PX0 - 1, Y0 - 1, -1]) cube([SPLIT - PX0 + 1, Y1 - Y0 + 2, ZT + 2]); }}
    intersection() {{ body(); tongue(0); }}
}}
module half_b() difference() {{
    intersection() {{ body(); translate([SPLIT, Y0 - 1, -1]) cube([PX1 - SPLIT + 1, Y1 - Y0 + 2, ZT + 2]); }}
    tongue(0.15);
}}

// ---- lid: heat sink with a recessed fan ----
module lid() difference() {{
    union() {{
        plate(ZT, ZT + 0.5, 0.5);                                   // a 0.5 mm reveal: shadow line above the shells
        hull() {{ plate(ZT + 0.5, ZT + LID - 0.5); plate(ZT + LID - 0.01, ZT + LID, 0.5); }}    // chamfered top edge
        difference() {{                                             // a raised bead frames the fin field
            hull() {{ plate(ZT + LID - 0.01, ZT + LID + 0.01, 0.5); plate(ZT + LID + {BEAD_H} - 0.01, ZT + LID + {BEAD_H}, 0.9); }}
            plate(ZT + LID - 0.5, ZT + LID + {BEAD_H} + 1, {1.0 + BEAD_W});
        }}
        intersection() {{                                           // fins along the board, rounded with the lid
            plate(ZT, ZT + LID + FIN, 0.6);
            hull() {{                                               // top corners of the fins cut back at both ends
                translate([X0, Y0, ZT + LID - 0.1]) cube([X1 - X0, Y1 - Y0, FIN - {FIN_TAPER} + 0.1]);
                translate([X0 + 4 + {FIN_TAPER}, Y0, ZT + LID]) cube([X1 - X0 - 8 - {2 * FIN_TAPER}, Y1 - Y0, FIN + 0.01]);
            }}
            union() for (i = [0 : FIN_N - 1])                       // fins with a half-round top edge
                union() {{
                    translate([X0 + 4, CY + (i - (FIN_N - 1) / 2) * FIN_P - FIN_T / 2, ZT + LID - 0.01])
                        cube([X1 - X0 - 8, FIN_T, FIN - FIN_T / 2 + 0.01]);
                    translate([X0 + 4, CY + (i - (FIN_N - 1) / 2) * FIN_P, ZT + LID + FIN - FIN_T / 2])
                        rotate([0, 90, 0]) cylinder(r = FIN_T / 2, h = X1 - X0 - 8, $fn = 16);
                }}
        }}
        for (dx = [-1, 1]) for (dy = [-1, 1])                       // fan screw bosses
            translate([CX + dx * FAN_HOLES / 2, CY + dy * FAN_HOLES / 2, ZT + LID - 0.01]) cylinder(d = 5.2, h = FAN_SEAT + 0.01);
    }}
    translate([CX - FAN / 2 - 0.3, CY - FAN / 2 - 0.3, ZT + LID + FAN_SEAT]) cube([FAN + 0.6, FAN + 0.6, FIN]);   // fan pocket
    translate([CX, CY, ZT + LID + FIN - GUARD]) linear_extrude(GUARD + 1)   // guard seat, a shadow gap round it
        rr(GUARD_SQ + 0.6, GUARD_SQ + 0.6, 2.3);
    for (dx = [-1, 1]) for (dy = [-1, 1])                           // M3 tapped
        translate([CX + dx * FAN_HOLES / 2, CY + dy * FAN_HOLES / 2, ZT + 1.0]) cylinder(d = 2.5, h = LID + FIN);
    for (s = SCREWS) {{
        translate([s[0], s[1], ZT - 1]) cylinder(d = 1.9, h = LID + 2);              // pan-head M1.6
        translate([s[0], s[1], ZT + LID]) cylinder(d = {SCREW_HEAD + 0.4}, h = FIN + 1);            // room for the head
    }}
    translate([X0 - 0.01, FAN_Y - 1.3, ZT - 1]) cube([1.3, 2.6, LID + 2]);            // fan cable channel
    // name, engraved in the face of the outer fin
    translate([CX, {BH / 2 - (FIN_N - 1) / 2 * FIN_PITCH - FIN_T / 2 + 0.15:.3f}, ZT + LID + {(FIN - 4.2) / 2:g}])
        rotate([90, 0, 0]) linear_extrude(0.3)
            text("{LOGO}", size = 4.2, font = "DejaVu Sans:style=Bold", spacing = 1.2, halign = "center");
}}
module fan() translate([CX, CY, ZT + LID + FAN_SEAT]) {{
    color("#16181b") difference() {{
        translate([0, 0, 0]) linear_extrude(FAN_T) rr(FAN, FAN, 2.5);
        translate([0, 0, -1]) cylinder(d = FAN - 2.4, h = FAN_T + 2);
        for (dx = [-1, 1]) for (dy = [-1, 1]) translate([dx * FAN_HOLES / 2, dy * FAN_HOLES / 2, -1]) cylinder(d = 3.2, h = FAN_T + 2);
    }}
    color("#25282c") translate([0, 0, 0.6]) cylinder(d = 13, h = FAN_T - 1.2);
    color("#2d3136") for (a = [0 : 51.43 : 359]) rotate([0, 0, a]) translate([5.5, -0.6, 1.2]) rotate([24, 0, 0]) cube([8, 1.0, 3.6]);
}}
// ---- fan guard: a plate flush in the fin tops, rings and spokes over the fan, held by its screws ----
module fan_guard() translate([CX, CY, ZT + LID + FIN - GUARD]) {{
    difference() {{
        linear_extrude(GUARD) rr(GUARD_SQ, GUARD_SQ, 2);
        translate([0, 0, -1]) cylinder(d = FAN, h = GUARD + 2, $fn = 64);
        for (dx = [-1, 1]) for (dy = [-1, 1]) {{
            translate([dx * FAN_HOLES / 2, dy * FAN_HOLES / 2, -1]) cylinder(d = 3.4, h = GUARD + 2, $fn = 24);
            translate([dx * FAN_HOLES / 2, dy * FAN_HOLES / 2, GUARD - 1.1]) cylinder(d = 5.6, h = 1.2, $fn = 24);
        }}
        translate([0, 0, GUARD - {GUARD_GROOVE_D}]) linear_extrude({GUARD_GROOVE_D} + 0.2)   // a machined ring on the face
            difference() {{
                circle(d = {2 * GUARD_GROOVE_R + GUARD_GROOVE_W}, $fn = 96);
                circle(d = {2 * GUARD_GROOVE_R - GUARD_GROOVE_W}, $fn = 96);
            }}
    }}
    for (d = GUARD_RINGS)                                       // concentric rings inside the opening
        difference() {{
            translate([0, 0, 0.35]) cylinder(d = d, h = GUARD - 0.7, $fn = 64);
            translate([0, 0, -0.01]) cylinder(d = d - 2 * GUARD_RING_W, h = GUARD + 1, $fn = 64);
        }}
    for (a = [45 : 90 : 359]) rotate([0, 0, a]) translate([0, -GUARD_SPOKE_W / 2, 0.35])
        cube([FAN / 2 - GUARD_HUB / 2 + 1, GUARD_SPOKE_W, GUARD - 0.7]);
    difference() {{                                             // hub, with the name engraved 0.25 mm
        translate([0, 0, 0.35]) cylinder(d = GUARD_HUB, h = GUARD - 0.7, $fn = 48);
        translate([0, 0, GUARD - 0.6]) linear_extrude(0.4)
            text("{LOGO}", size = 2.3, font = "DejaVu Sans:style=Bold", spacing = 0.5, halign = "center", valign = "center");
    }}
}}
module boards() {{
{cubes}
}}

// ---- dimensions and size references, for the "dimensions" picture only ----
VIEW = {list(VIEW)};                              // camera angles used by tools/render_case.sh
ZALL = ZT + LID + FIN;
module seg(a, b) hull() {{ translate(a) sphere(d = 0.4, $fn = 8); translate(b) sphere(d = 0.4, $fn = 8); }}
module label(p, t) translate(p) rotate(VIEW) linear_extrude(0.2)
    text(t, size = 3.6, font = "DejaVu Sans:style=Bold", halign = "center", valign = "center");
module dim(a, b, t, off) {{
    color("#c0392b") {{ seg(a + off, b + off); seg(a, a + off * 1.2); seg(b, b + off * 1.2); }}
    color("#1c1c1c") label((a + b) / 2 + off * 1.9 + [0, 0, 2.4], t);
}}
module dimensions() {{                                // outside size in mm
    dim([PX0, Y0, 0], [PX1, Y0, 0], "{size[0]:g}", [0, -5, 0]);
    dim([X1, Y0, ZALL], [X1, Y1, ZALL], "{size[1]:g}", [5, 0, 0]);       // along the top, clear of the cell
    dim([X0, Y0, 0], [X0, Y0, ZALL], "{size[2]:g}", [-4, -4, 0]);
}}
module references() {{
    // a bank card (85.6 x 54 x 0.8 mm) under the case and an AA cell (14.5 x 50.5 mm) beside it
    color("#dfe6ee") translate([X0 - 9 + 42.8, Y0 - 8 + 27, -0.85]) linear_extrude(0.8) rr(85.6, 54, 3);
    color("#c9a227") translate([X1 + 20, Y0 - 6, 7.25]) rotate([-90, 0, 0]) cylinder(d = 14.5, h = 49);
    color("#8c8c8c") translate([X1 + 20, Y0 + 43, 7.25]) rotate([-90, 0, 0]) cylinder(d = 5.5, h = 1.5);
}}

SHELL = "#23262b"; METAL = "#d3dae2"; PLASTIC = "#17191d";
if (part == "half_a") half_a();
if (part == "half_b") half_b();
if (part == "lid") lid();
if (part == "door") door();
if (part == "fan") fan();
if (part == "fan_guard") fan_guard();
if (part == "detail") {{ color(METAL) lid(); color(PLASTIC) fan_guard(); fan(); }}
if (part == "assembly") {{ color(SHELL) {{ half_a(); half_b(); door(); }} color(METAL) lid();
    color(PLASTIC) fan_guard(); fan(); boards(); }}
if (part == "dimensions") {{ color(SHELL) {{ half_a(); half_b(); }} color(METAL) lid();
    color(PLASTIC) fan_guard(); fan(); dimensions(); references(); }}
if (part == "open") {{ color(SHELL) half_a(); boards(); }}
if (part == "clash") intersection() {{ union() {{ half_a(); half_b(); lid(); door(); }} boards(); }}   // must be empty
{extra}if (part == "exploded") {{
    color(SHELL) translate([-30, 0, 0]) half_a();
    color(SHELL) translate([30, 0, 0]) half_b();
    color(METAL) translate([0, 0, 14]) lid();
    translate([0, 0, 22]) fan();
    color(PLASTIC) translate([0, 0, 30]) fan_guard();
    color(SHELL) translate([0, 0, -16]) door();
    boards();
}}
"""
    os.makedirs(os.path.join(ROOT, "case"), exist_ok=True)
    kicad.atomic_write(os.path.join(ROOT, "case", name + ".scad"), scad)
    return dict(length=size[0], width=size[1], height=round(size[2], 1), fin=FIN, fan=f"{FAN:g} x {FAN:g} x {FAN_T:g}",
                guard=f"{GUARD:g} mm plate, {guard_open():.0%} of the fan open", guard_open=round(guard_open(), 3),
                shell=round(z["top"], 1), lid=LID + FIN, fin_area=round(fin_area(size[0], size[1]), 4), cooling=cool,
                fins=f"{FIN_N} x {FIN_T:g} mm at {FIN_PITCH:g} mm",
                volume=round(size[0] * size[1] * size[2] / 1000),
                board_z={k: round(v, 2) for k, v in z.items()},
                # the same boxes the clash check uses, for the 3D view: [x, y, z, w, d, h, kind, board, reference]
                blocks=[[round(v, 2) for v in b[:6]] + list(b[6:]) for b in blocks],
                cards={o.slug: [[round(v, 2) for v in b[:6]] + list(b[6:]) for b in _blocks(o, z["adp"], {})] for o in others},
                card=adapter.slug)
