"""Enclosure for the stack with the HDMI adapter card, written as OpenSCAD (case/uno_case.scad).

The boards have no mounting holes. Two shells slide onto the mated stack from the short ends;
lips on their end walls grip each board's short edges. The lid is a finned aluminium heat sink
that screws into both shells, ties them together and presses on the compute module through a
thermal pad. A 30 mm fan sits flush in a pocket in the fins and blows down onto them.

Coordinates in the model: X along the boards (0..BW), Z up from the outside of the floor,
Y = BH - y of the stack frame, so the capture board's part side faces down.
"""
import json
import os

import cooling
from model import BH, BW, GAP_ADAPTER, GAP_COMPUTE, PCB, ROOT, err, height

C = 0.25            # clearance between board edge and wall
WALL_END, WALL_SIDE, FLOOR, LID = 3.4, 1.6, 1.6, 2.0      # end walls carry the lid screws
SCREW_PILOT, SCREW_HEAD = 1.3, 3.0          # M1.6 thread-forming screw: pilot hole and pan head
LIP, LIP_T, LIP_GAP = 1.2, 1.0, 0.15        # lip reach from the wall, thickness, play to the board
MODULE_H, PAD = 2.8, 0.5                    # compute module (2.75 to 2.8 mm) and the gap the pad fills
PAD_FREE = 0.75                             # uncompressed pad: it must be squeezed to conduct and to clamp
PLUG_W, PLUG_H = 11.5, 8.0                  # opening for a Micro-HDMI plug with its boot (assumed size)
USBC_W, USBC_H = 9.4, 3.4                   # the receptacle's shell: 8.94 x 3.26 mm, with tolerance
USBC_BOOT_W, USBC_BOOT_H = 12.5, 7.0        # room for the plug's overmould
WALL_EDGE = 2.6                             # clear of the corner radius at the foot; the walls are chamfered
PIGTAIL_R = 2.0                             # U.FL pigtail: 1.13 mm coax with its bend radius, plus room
ANT_D, ANT_H = 3.2, 4.0                     # u.FL antenna plug, 3.2 mm across by 4 mm long
POWER_D, POWER_H = 4.6, 6.0                 # 24 V connector: 4.6 mm circle for the 3 A/5 A plug
RADIUS = 3.0                                # outside corner radius: as soft as the lid screws allow
VENT_W, VENT_H, VENT_PITCH, VENT_SLANT = 1.4, 3.4, 3.6, 25     # slanted vent slots in the long walls
FIN_TAPER = 3.0                             # the fins' top corners are cut back at both ends
FOOT_D, FOOT_DEPTH = 6.2, 0.5               # recesses for four 6 mm stick-on feet
LOGO = "UNO"                                # engraved 0.15 mm deep in the face of the outer fin
# Heat-sink fins on the lid: skived, many and thin. tools/cooling.py picked this as the best at 10 mm height
# with gaps no narrower than 1 mm (dust): the fan pushes about as much air and the fins have twice the area.
FIN, FIN_T, FIN_PITCH, FIN_N = 10.0, 0.6, 1.6, 22
R_SINK_MAX = 2.6                            # K/W, heat-sink base to air: 12 W peak then rises about 30 K
FAN, FAN_T, FAN_HOLES = 30.0, 6.5, 24.0     # Sunon MF30060V1, 30 x 30 x 6.5 mm, recessed flush into the fins
FAN_PART = "MF30060V1-1000U-A99"
VENTS = 10                                  # vent slots per long wall, less any near a port opening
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


def check_plan(compute):
    """Planned areas may not sit on each other, on a placed part, or leave the board: the viewer and
    the case read them as if they were footprints, and a port in the wrong place opens the wrong wall."""
    areas = [(x, y, x + w, y + h, text) for x, y, w, h, text in compute.drawings]
    for x0, y0, x1, y1, text in areas:
        if x0 < -0.01 or y0 < -0.01 or x1 > compute.w + 0.01 or y1 > compute.h + 0.01:
            err(f"uno_compute: planned area '{text}' leaves the board")
    if len([a for a in areas if a[4].startswith("top:")]) > 1:
        err("uno_compute: more than one planned area is on the top side")
    areas = [a for a in areas if a[4].startswith("bottom:")]      # the module's area is the whole top side
    for i, (x0, y0, x1, y1, text) in enumerate(areas):
        for x2, y2, x3, y3, other in areas[i + 1:]:
            if x0 < x3 and x2 < x1 and y0 < y3 and y2 < y1:
                err(f"uno_compute: planned areas '{text}' and '{other}' overlap")
        if text.startswith("top:"):                 # the module's own area: only the top side is left
            continue
        for p in compute.parts:
            if not p.box:
                continue
            bx, by, bw, bh = p.box
            if p.side == "bottom" and x0 < bx + bw and bx < x1 and y0 < by + bh and by < y1:
                err(f"uno_compute: planned area '{text}' sits on {p.ref}")


def check_heights(capture, adapters, compute):
    """Parts that face each other across a board-to-board gap must not touch."""
    for lower, side_l, upper, side_u, gap in (
            [(capture, "top", a, "bottom", GAP_ADAPTER) for a in adapters]
            + [(capture, "bottom", compute, "bottom", GAP_COMPUTE)]):
        for p in lower.parts:
            for q in upper.parts:
                if p.side != side_l or q.side != side_u or not (height(p) and height(q)):
                    continue
                a, c = stack_box(lower, p), stack_box(upper, q)
                if a[0] < c[2] and c[0] < a[2] and a[1] < c[3] and c[1] < a[3] and \
                        height(p) + height(q) > gap - 0.3:
                    err(f"{lower.slug} {p.ref} ({height(p)} mm) and {upper.slug} {q.ref} "
                        f"({height(q)} mm) do not fit in the {gap} mm gap")
    planned = getattr(compute, "planned_height", {})
    for x, y, w, h, text in compute.drawings:      # planned parts on the compute board's underside
        limit = next((v for k, v in planned.items() if k in text), None)
        if not text.startswith("bottom"):
            continue
        if limit is None:
            err(f"uno_compute: planned area '{text}' has no height limit")
            continue
        (xa, ya), (xb, yb) = compute.stack_xy(x, y), compute.stack_xy(x + w, y + h)
        c = (min(xa, xb), min(ya, yb), max(xa, xb), max(ya, yb))
        for p in capture.parts:
            a = stack_box(capture, p)
            if p.side == "bottom" and a[0] < c[2] and c[0] < a[2] and a[1] < c[3] and c[1] < a[3] and \
                    height(p) + limit > GAP_COMPUTE - 0.3:
                err(f"uno_compute '{text}' ({limit} mm) and uno_capture {p.ref} ({height(p)} mm) "
                    f"do not fit in the {GAP_COMPUTE} mm gap")
    for squeeze in (1 - PAD / PAD_FREE, 1 - (PAD + MODULE_H - 2.75) / PAD_FREE):
        if not 0.2 <= squeeze <= 0.45:               # at both ends of the module height range
            err(f"thermal pad: {PAD_FREE} mm pad would be compressed {squeeze:.0%}, outside 20 to 45%")
    for p in capture.parts:           # the compute board's own parts need the rest of that gap
        if p.side == "bottom" and height(p) > 1.2:
            err(f"uno_capture {p.ref}: {height(p)} mm tall, limit on the bottom side is 1.2 mm")


WALLS = ("x0", "x1", "y0", "y1")      # the two end walls, then the two long walls


def wall_ports(adapter, compute, z):
    """Every opening the ports need, each on the wall nearest its part: [(wall, a, z, w, h, depth, full, label)].
    a is measured along that wall (y for the end walls, x for the long walls); z from the outer floor.
    Micro-HDMI sockets sit at the end of the card, so they open at the end wall behind them. Coax
    pigtails leave the floor side of the adapter card and go out under it through a long wall, which
    keeps the lips that grip the card's ends whole. Compute-board ports are planned areas on its
    underside: the USB-C shells open between it and the capture board, the 24 V plug above that."""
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
        elif p.key == "PAD2" and "VCAM" in p.pins.values():
            # camera power comes in over its own two-wire lead (J2's pins are 0.3 A each: too few),
            # soldered to the card and led out through the nearest wall
            wall = nearest(x0, x1, y0, y1)
            put(wall, (y0 + y1) / 2 if wall in ("x0", "x1") else (x0 + x1) / 2, z["adp"] - 1.25, 2.4, 2.4,
                WALL_END + 2.1 if wall in ("x0", "x1") else WALL_SIDE + 2.1, True, "camera supply (VCAM) lead")
    for x, y, w, h, text in getattr(compute, "drawings", ()) or ():
        if not text.startswith("bottom") or not any(k in text for k in ("USB-C", "u.FL", "24 V in")):
            continue
        (xa, ya), (xb, yb) = compute.stack_xy(x, y), compute.stack_xy(x + w, y + h)
        x0, x1, y0, y1 = min(xa, xb), max(xa, xb), min(ya, yb), max(ya, yb)
        if w < 6:                                   # the fan header is the only planned area that narrow
            continue
        wall, name = nearest(x0, x1, y0, y1), text.split(": ")[-1]
        a = (y0 + y1) / 2 if wall in ("x0", "x1") else (x0 + x1) / 2
        if "USB-C" in text:                         # sunk receptacle: shell across the board's lower face
            zz = z["cmp"] - USBC_H / 2               # the whole mouth below the board's face: the module covers the top
            put(wall, a, zz, USBC_W, USBC_H, WALL_END + 2.1 if wall in ("x0", "x1") else WALL_SIDE + 2.1, True, name)
            put(wall, a, zz, USBC_BOOT_W, USBC_BOOT_H, 2.6, False, name + ", plug boot")
        elif "u.FL" in text:                        # its plug is below the board, so only a coax leaves
            put(wall, a, z["cmp"] - 1.25, 2 * PIGTAIL_R, 2.5, WALL_SIDE + 2.1, True, "antenna pigtail")
        else:                                       # 24 V: a plug of its own, just under the board
            put(wall, a, z["cmp"] - 1.0, POWER_D, POWER_H, WALL_SIDE + 2.1, True, "24 V input")
    return rows


def lip_segments(keep, z0, openings):
    """The intervals along a lip ledge left after the openings at that end cut through its level."""
    spans = [keep]
    for wall, a, zz, w, h, d, full, name in openings:
        if wall not in ("x0", "x1") or not (zz - h / 2 < z0 + LIP_T and zz + h / 2 > z0):
            continue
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
    z_top = z_cmp + PCB["uno_compute"] + MODULE_H + PAD
    return dict(adp=z_adp, cap=z_cap, cmp=z_cmp, top=z_top, sock=z_adp - outer / 2)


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
        kind = "conn" if p.key in ("FFC60", "HDMI_D", "UFL", "DF40_J3", "DF40_J4") else \
            "passive" if p.key in ("C", "R", "FB", "L470n", "L_POC", "L_POC1") else "ic"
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


def write(capture, adapter, compute, others=(), accel=False, name="uno_case"):
    """One case for the stack. `adapter` sets the plug openings; every card in `others` must fit the same
    case and is modelled beside it for its own clash check."""
    if (WALL_END - SCREW_PILOT) / 2 < 1.0:
        err(f"case: {(WALL_END - SCREW_PILOT) / 2:.2f} mm of wall beside the lid screws, need 1.0 mm")
    if SCREW_HEAD > WALL_END:
        err("case: lid screw heads overhang the end of the lid")
    if FIN_PITCH - FIN_T < 0.999:
        err(f"case: {FIN_PITCH - FIN_T:g} mm between fins clogs with dust; keep 1 mm")
    # the plinth roof must stay under the plugs at both ends, so the stack is lifted by the bay plus 0.3 mm
    pt = FLOOR + ACCEL_CLEAR + PLINTH_ROOF if accel else 0.0
    z0 = levels(adapter)
    z = levels(adapter, max(0.0, pt + 0.3 - (z0["sock"] - PLUG_H / 2)) if accel else 0.0)
    half = ACCEL_CARD[0] / 2 + 3 + C + PLINTH_WALL            # card, 3 mm of carrier each end, wall
    px0, px1 = (BW / 2 - half, BW / 2 + half) if accel else (-C - WALL_END, BW + C + WALL_END)
    blocks = _blocks(adapter, z["adp"], {}) + _blocks(capture, z["cap"], {"DF40_J3": GAP_ADAPTER, "DF40_J4": GAP_COMPUTE})
    blocks += _blocks(compute, z["cmp"], {})
    mx, my, mw, mh, _ = compute.drawings[0]                       # the module, on the compute board's top
    blocks.append((mx, my, z["cmp"] + PCB["uno_compute"], mw, mh, MODULE_H, "module", "uno_compute", "module"))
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
            "    for (x = [PX0 + 5, PX1 - 5]) for (y = [Y0 + 5, Y1 - 5])                              // recesses for the feet\n"
            f"        translate([x, y, -0.01]) cylinder(d = {FOOT_D}, h = {FOOT_DEPTH});\n")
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
    cap_lips = "\n".join(
        f"    lip({e}, {a:.2f}, {b:.2f}, ZC - LG - LT);\n    lip({e}, {a:.2f}, {b:.2f}, ZC + TC + LG);"
        for e in (0, 1) for a, b in lip_segments(cap_keep, z["cap"] - LIP_GAP - LIP_T, ports))
    cmp_keep = (2.2, BH - 2.2)                              # the compute board's ledge, as the lips module writes it
    cmp_lips = "\n".join(
        f"    lip({e}, {a:.2f}, {b:.2f}, ZM - LG - LT);"
        for e in (0, 1) for a, b in lip_segments(cmp_keep, z["cmp"] - LIP_GAP - LIP_T, ports))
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
    adp_lips = "\n".join(                       # the adapter card's lips, cut where a plug leaves through them
        f"    lip({e}, {a:.2f}, {b:.2f}, ZA - LG - LT);\n    lip({e}, {a:.2f}, {b:.2f}, ZA + TA + LG);"
        for e in (0, 1) for a, b in lip_segments(adp_keep, z["adp"] - LIP_GAP - LIP_T, ports))
    fan_hdr = next(d for d in compute.drawings if "fan header" in d[4])
    cubes = "\n".join(f'    color("{COLOR[k]}") translate([{x:.2f}, {y:.2f}, {zz:.2f}]) cube([{w:.2f}, {d:.2f}, {h:.2f}]);'
                      for x, y, zz, w, d, h, k, *_ in blocks)
    size = (px1 - px0, BH + 2 * C + 2 * WALL_SIDE, z["top"] + LID + FIN)
    cool = cooling.evaluate(FIN, FIN_T, FIN_PITCH, FIN_N, FIN - FAN_T, FAN + 0.6, size[0] - 8, FAN_PART)
    if cool["r_sink"] > R_SINK_MAX:
        err(f"case: heat sink is {cool['r_sink']} K/W in the airflow model, need {R_SINK_MAX}")
    scad = f"""// Generated by tools/case.py. Do not edit: change the constants there and run tools/gen.py.
// Enclosure for the UNO stack with either camera adapter card. Outside {size[0]:g} x {size[1]:g} x {size[2]:g} mm.
// Render one piece with  openscad -D 'part="half_a"' -o half_a.stl uno_case.scad
part = "assembly";       // half_a | half_b | lid | assembly | dimensions | open | exploded | clash
$fn = 48;
BW = {BW}; BH = {BH}; C = {C}; WE = {WALL_END}; WS = {WALL_SIDE}; FL = {FLOOR}; LID = {LID};
ZA = {z['adp']:.2f}; ZC = {z['cap']:.2f}; ZM = {z['cmp']:.2f}; ZT = {z['top']:.2f}; ZS = {z['sock']:.2f};
TA = {PCB[adapter.slug]}; TC = {PCB['uno_capture']}; TM = {PCB['uno_compute']};
LIP = {LIP}; LT = {LIP_T}; LG = {LIP_GAP};
R = {RADIUS};                                   // outside corner radius
FIN = {FIN}; FIN_T = {FIN_T}; FIN_P = {FIN_PITCH}; FIN_N = {FIN_N};   // heat-sink fins on the lid
FAN = {FAN}; FAN_T = {FAN_T}; FAN_HOLES = {FAN_HOLES}; FAN_SEAT = FIN - FAN_T;   // fan sits flush in the fins
X0 = -C - WE; X1 = BW + C + WE; Y0 = -C - WS; Y1 = BH + C + WS; SPLIT = BW / 2;
CX = BW / 2; CY = BH / 2;
PT = {pt:g}; PX0 = {px0:g}; PX1 = {px1:g};       // plinth top and ends (the case ends when there is no plinth)
SCREWS = [[X0 + WE / 2, 0.9], [X0 + WE / 2, BH - 0.9], [X1 - WE / 2, 0.9], [X1 - WE / 2, BH - 0.9]];
// openings: [wall, a, z, width, height, depth, full]; a is y for the end walls and x for the long walls
// corner radius of each opening: a port, not a porthole
PORTS = {json.dumps([[w, a, zz, ww, hh, d, 1 if full else 0, round(min(1.6, hh / 2 - 0.3), 2)]
                     for w, a, zz, ww, hh, d, full, _ in ports])};
FAN_Y = {fan_hdr[1] + fan_hdr[3] / 2:g};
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
}}
module openings() {{
    for (o = PORTS)                                                // every port: sockets, pigtails, USB-C, 24 V, antennas
        if (o[0] == "x0" || o[0] == "x1")
            hole_x(o[0] == "x0" ? X0 - 1 : BW + C - 0.02, o[1], o[2], o[3], o[4], o[7], o[5]);
        else                                                       // from outside the long wall, through it, into the cavity
            hole_y(o[1], o[0] == "y0" ? Y0 - 1 : Y1 + 1 - (WS + 2.2), o[2], o[3], o[4], o[7], WS + 2.2);
    for (y = [Y0 - 1, BH + C - 0.2])                               // 60-way flat cables, one slot per long wall
        hole_y(CX, y, ZC - 1.25, BW - 8, 2.1, 0.9, WS + 1.2);
    hole_x(X0 - 1, FAN_Y, ZM - 1.7, 6, 3.4, 1, WE + 1.02);                               // fan plug
    translate([X0 - 0.01, FAN_Y - 1.3, ZM - 1.7]) cube([1.3, 2.6, ZT]);                  // fan cable channel
    for (i = VENTS_Y0) translate([i, Y0 - 1 + WS + 1.2, VENT_Z]) rotate([90, 0, 0])   // slanted side vents
        linear_extrude(WS + 1.2) rotate({VENT_SLANT}) rr({VENT_W}, {VENT_H}, {VENT_W / 2 - 0.05});
    for (i = VENTS_Y1) translate([i, BH + C - 0.2 + WS + 1.2, VENT_Z]) rotate([90, 0, 0])
        linear_extrude(WS + 1.2) rotate({VENT_SLANT}) rr({VENT_W}, {VENT_H}, {VENT_W / 2 - 0.05});
{feet}{post_holes}    for (x = [6, 10.5, 15, 25, 29.5, 34])                                                // floor vents
        translate([x, CY, -1]) linear_extrude(FL + 2) rr(1.6, 16, 0.75);
    for (s = SCREWS) translate([s[0], s[1], ZT - 8]) cylinder(d = {SCREW_PILOT}, h = 8.1);         // M1.6 thread-forming
}}
module body() difference() {{
    union() {{
        difference() {{
            union() {{
                hull() {{ plate(0, 0.01, 0.8); plate(0.8, ZT); }}        // chamfered bottom edge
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
        plate(ZT, ZT + 0.4, 0.3);                                   // a 0.3 mm reveal: shadow line above the shells
        hull() {{ plate(ZT + 0.4, ZT + LID - 0.5); plate(ZT + LID - 0.01, ZT + LID, 0.5); }}    // chamfered top edge
        intersection() {{                                           // fins along the board, rounded with the lid
            plate(ZT, ZT + LID + FIN, 0.6);
            hull() {{                                               // top corners of the fins cut back at both ends
                translate([X0, Y0, ZT + LID - 0.1]) cube([X1 - X0, Y1 - Y0, FIN - {FIN_TAPER} + 0.1]);
                translate([X0 + 4 + {FIN_TAPER}, Y0, ZT + LID]) cube([X1 - X0 - 8 - {2 * FIN_TAPER}, Y1 - Y0, FIN + 0.01]);
            }}
            for (i = [0 : FIN_N - 1])
                translate([X0 + 4, CY + (i - (FIN_N - 1) / 2) * FIN_P - FIN_T / 2, ZT + LID - 0.01])
                    cube([X1 - X0 - 8, FIN_T, FIN + 0.01]);
        }}
        for (dx = [-1, 1]) for (dy = [-1, 1])                       // fan screw bosses
            translate([CX + dx * FAN_HOLES / 2, CY + dy * FAN_HOLES / 2, ZT + LID - 0.01]) cylinder(d = 5.2, h = FAN_SEAT + 0.01);
    }}
    translate([CX - FAN / 2 - 0.3, CY - FAN / 2 - 0.3, ZT + LID + FAN_SEAT]) cube([FAN + 0.6, FAN + 0.6, FIN]);   // fan pocket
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

SHELL = "#2a2d33"; METAL = "#c3c9d0";
if (part == "half_a") half_a();
if (part == "half_b") half_b();
if (part == "lid") lid();
if (part == "door") door();
if (part == "fan") fan();
if (part == "assembly") {{ color(SHELL) {{ half_a(); half_b(); door(); }} color(METAL) lid(); fan(); boards(); }}
if (part == "dimensions") {{ color(SHELL) {{ half_a(); half_b(); }} color(METAL) lid(); fan(); dimensions(); references(); }}
if (part == "open") {{ color(SHELL) half_a(); boards(); }}
if (part == "clash") intersection() {{ union() {{ half_a(); half_b(); lid(); door(); }} boards(); }}   // must be empty
{extra}if (part == "exploded") {{
    color(SHELL) translate([-30, 0, 0]) half_a();
    color(SHELL) translate([30, 0, 0]) half_b();
    color(METAL) translate([0, 0, 14]) lid();
    translate([0, 0, 30]) fan();
    color(SHELL) translate([0, 0, -16]) door();
    boards();
}}
"""
    os.makedirs(os.path.join(ROOT, "case"), exist_ok=True)
    with open(os.path.join(ROOT, "case", name + ".scad"), "w") as f:
        f.write(scad)
    return dict(length=size[0], width=size[1], height=round(size[2], 1), fin=FIN, fan=f"{FAN:g} x {FAN:g} x {FAN_T:g}",
                shell=round(z["top"], 1), lid=LID + FIN, fin_area=round(fin_area(size[0], size[1]), 4), cooling=cool,
                fins=f"{FIN_N} x {FIN_T:g} mm at {FIN_PITCH:g} mm",
                volume=round(size[0] * size[1] * size[2] / 1000),
                board_z={k: round(v, 2) for k, v in z.items()},
                # the same boxes the clash check uses, for the 3D view: [x, y, z, w, d, h, kind, board, reference]
                blocks=[[round(v, 2) for v in b[:6]] + list(b[6:]) for b in blocks],
                cards={o.slug: [[round(v, 2) for v in b[:6]] + list(b[6:]) for b in _blocks(o, z["adp"], {})] for o in others},
                card=adapter.slug)
