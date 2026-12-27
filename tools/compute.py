"""Compute board: the power stage, the ports and the radio, under the module frame.

The compute module (IMDT IM-SOM-8553) is soldered to its own frame board (tools/som.py), which plugs
into J5 and J6 on the top side of this board, 1.5 mm above it. Everything else is here:

  battery in (18 to 36 V) -> fuse -> ideal diode -> TVS -> three 60 V bucks (TI TPS54560, 5 A, with a
  6.8 uH Coilcraft XGL6030 inductor and a PDS560 Schottky diode): 12 V for the cameras,
  5 V for the capture board, the USB port and the fan, 3.8 V for the module;
  one USB Type-C port, a Wi-Fi 6 / Bluetooth module, the flat cable to the AI accelerator's carrier,
  the fan header, and the plug P1 to the capture board 4.0 mm below.

The top side faces the frame across 1.5 mm, so it carries J5, J6 and parts of 0.55 mm; the taller
parts are on the underside, which shares a 4.0 mm gap with the capture board's parts
(tools/case.py checks both). Supply paths of several amps are copper areas and via groups, listed
here beside the parts they join (Board.pours, Board.vias) and laid by tools/route.py before the
router runs; the router only makes the signal connections and the 0.3 A branches.
"""
from model import BH, BW, Board, err, pinmap
import capture
import som

# Outside the boards of this repository: (function, requirement, vendor)
EXTERNAL = [
    ("AI accelerator", "Axelera Metis M.2 2280 (AXE-BME20M1AM01A02), 214 TOPS INT8, 3.5 to 9 W, 10 W design power; "
     "22 x 80 mm, so it goes in the uno_case_ai case", "Axelera"),
    ("Accelerator carrier", "board in the plinth of the AI case: M.2 M-key socket 5.6 mm high, 18-way 0.5 mm flat-cable "
     "connector, 12 V to 3.3 V converter for the card (3 A). Not designed", "not selected"),
    ("PCIe flex", "18-way, 0.5 mm pitch, from J12 to the carrier: one PCIe lane as three 85 ohm pairs with a ground "
     "either side, reset, clock request, wake and 12 V at 1 A over three contacts; two layers with a ground plane, "
     "not a plain flat cable. It leaves J12 at the long edge, turns down in a relief in that wall and splits into two "
     "3.2 mm tails that run down its corners. Not designed", "custom"),
    ("Fan", "Sunon MF30060V1-1000U-A99, 30 x 30 x 6.5 mm axial, 5 V, 0.56 W, in the heat-sink lid; its lead needs a "
     "Molex Pico-Lock 504051-0201 housing", "Sunon"),
    ("Antennas", "2 x 2.4 / 5 GHz with U.FL pigtails, one for Wi-Fi (J10) and one for Bluetooth (J11)", "not selected"),
    ("Battery lead", "Molex Pico-Lock 504051-0401 housing, two contacts per pole, 24 AWG", "Molex"),
]
# Parts this board needs but that are not placed. Empty: the release gate refuses a board with any.
PLANNED = []

# What the system is, for the viewer. Module figures are IMDT's (data sheet rev 1.6, brochure, pin
# map), the accelerator's are Axelera's, the FPGA's AMD's; none is measured on this design.
SYSTEM = dict(
    arch="Arm 64-bit", not_arch="not x86",
    soc="Qualcomm QCS8550", module="IMDT IM-SOM-8553, 37 x 30 mm solder-down module on its own frame board",
    cpu="8 Qualcomm Kryo cores: 1 prime, 4 gold and 3 silver (the 'AC' variant IMDT fits to the IM-SOM-8553); "
        "IMDT's documents give no clock speed",
    cores=8, cpu_layout="1 + 4 + 3",
    npu_tops=None, npu="the processor's own NPU; neither IMDT nor Qualcomm documents read here give a TOPS figure",
    accel_tops=214, total_tops=214,
    accel="Axelera Metis M.2 card with its own fan cooler, INT8, 10 W design power, about $300",
    gpu="Qualcomm Adreno (IMDT names no model)", ram="8 GB LPDDR5X", storage="128 GB UFS 3.1",
    os="Linux; the release is IMDT's board support package, not read here",
    links="cameras straight into four of the module's eight CSI-2 inputs (2 lanes each); SPI and one interrupt to the "
          "FPGA for the sensors; one lane of the module's PCIe Gen 4 port to the AI accelerator, over a flex; SDIO and "
          "a UART to the Wi-Fi 6 / Bluetooth module; one USB 3.2 Gen 2 Type-C port (no DisplayPort in this revision)",
    camera_path="Deserializer to processor with no FPGA in between: hardware image pipeline, frames in DMA buffers "
                "the GPU and NPU import without a copy. The FPGA sets the frame-sync pulse and records its time.",
    fpga="AMD Artix-7 XC7A100T-2CSG324I, about 101k logic cells, 15 x 15 mm, 0.8 mm pitch; the design uses about 43% of its LUTs",
    io=[("Cameras", "up to 12 over GMSL2 coax (3 deserializers, 4 cameras per CSI-2 port), "
         "or 4 over HDMI cable; 1080p30 RAW10"),
        ("CAN-FD", "10 channels"), ("UART", "8: 4 x RS-232, 4 x RS-485"),
        ("Ultrasonic", "12 trigger and echo pairs"), ("IMU", "2: one on board with magnetometer and barometer"),
        ("GPIO", "8, with PPS in and out"), ("USB", "1 x Type-C, USB 3.2 Gen 2, 5 V at 1.5 A out"),
        ("Radio", "Wi-Fi 6 and Bluetooth, two U.FL antenna connectors")],
    power="module about 14 W peak (3.7 A at 3.8 V, the budget its supply is sized for); the whole box is not measured",
    supply="24 V battery, 18 to 36 V",
    temperature="module -25 to +85 C (IMDT)",
    price="IMDT publishes no price for the module",
    note="Vendor figures, none measured here. IMDT's 3D model, not a measurement, gives the module's height above "
         "its frame.",
)

# ---- supply budget, in amps at each rail --------------------------------------------------------
BUCK_A = 5.0                        # TPS54560 output rating (data sheet 7.5); its switch current limit is 6.3 A minimum
ACCEL_A = 0.93                      # accelerator: 10 W design power through a 90 % converter on its carrier, at 12 V
USB_A = 1.5                         # VBUS, limited by the TPS2553 (15 k: 1.61 A minimum trip)
FAN_A = 0.12                        # 0.56 W at 5 V
WL_3V3_A, WL_1V8_A = 0.4, 1.0       # MAYA-W2 peaks (data sheet 4.2); both rails are bucks from +5V
LOADS = {
    "VCAM": capture.LOAD_VCAM_A + ACCEL_A,
    "+5V": capture.LOAD_5V_A + USB_A + FAN_A + (WL_3V3_A * 3.3 + WL_1V8_A * 1.8) / 0.85 / 5.0,
    "VPH_PWR": som.VPH_A,
}
VOLTS = {"VCAM": 12.0, "+5V": 5.0, "VPH_PWR": 3.8}
# CONTACT_A: Pico-Lock, 4 circuits all powered, AWG 24 leads (Molex PS-504051-001 rev K); 2.5 A on AWG 26
BATTERY_MIN_V, EFFICIENCY, CONTACT_A, FUSE_A = 18.0, 0.90, 3.0, 7.0
INPUT_A = sum(LOADS[r] * VOLTS[r] for r in LOADS) / EFFICIENCY / BATTERY_MIN_V       # every rail at its worst, at 18 V
for _rail, _amps in LOADS.items():
    if _amps > BUCK_A:
        err(f"uno_compute: {_rail} is budgeted {_amps:.2f} A, the TPS54560 is rated {BUCK_A:g} A")
if INPUT_A > 2 * CONTACT_A or INPUT_A > FUSE_A:
    err(f"uno_compute: {INPUT_A:.2f} A from an {BATTERY_MIN_V:g} V battery is more than two contacts or the fuse carry")

VIA = (0.45, 0.2)                   # mm: land and drill of the supply vias; filled and capped where they sit in a pad


def _cell(b, n, rail, cx, cy, s, fb_bottom, comp_r, comp_c, pole_c, cout, rt="162k", en_top="442k", en_bot="33.2k"):
    """One TPS54560 buck (TI SLVSBN0C, 60 V, 5 A) on the underside, drawn for s = 1 with the inductor
    to the right of the converter and turned half a turn for s = -1. A footprint on the underside at
    0 degrees sits in the model's y-down frame as its own file gives it: pin 1 (BOOT) lower left,
    pin 4 (RT) upper left, pin 5 (FB) upper right, pin 8 (SW) lower right, the exposed pad in the
    middle. From the centre of the converter: its two input capacitors above and below it (VBAT_P on
    the left pad, ground on the right), the 6.8 uH inductor to the right (its far pad under the
    rail's vias), the catch diode above the inductor, two output capacitors beyond it; on the top
    side, the enable divider, timing resistor, compensation and feedback in a row above the
    converter and the boot capacitor and second high-frequency input capacitor below it.
    Vout = 0.8 V x (1 + 100k / fb_bottom). fSW[kHz] = 92417 / rt[k]^0.991 (Eq. 7): 162k gives
    597 kHz on all three rails. Compensation (Eq. 44 to 51): R4 = comp_r, C5 = comp_c, C8 = pole_c.
    The enable divider en_top / en_bot starts the converter at 16.65 V and stops it at 15.14 V
    (Eq. 4 and 5: internal pull-up 1.2 uA, hysteresis 3.4 uA)."""
    sw, bst, fb, rtn, comp, compx, en = (f"{rail}_{k}" for k in ("SW", "BST", "FB", "RT", "COMP", "COMPX", "EN"))
    if rail.startswith("VPH"):
        sw, bst, fb, rtn, comp, compx, en = (f"VPH_{k}" for k in ("SW", "BST", "FB", "RT", "COMP", "COMPX", "EN"))
    P = lambda x, y: (round(cx + s * x, 3), round(cy + s * y, 3))
    R = lambda x0, y0, x1, y1: (min(cx + s * x0, cx + s * x1), min(cy + s * y0, cy + s * y1),
                                max(cx + s * x0, cx + s * x1), max(cy + s * y0, cy + s * y1))
    rot = 0 if s > 0 else 180
    u, ell, d = f"U{n}", f"L{n}", f"D{n + 3}"
    # HSOP-8 PowerPAD: 1 BOOT, 2 VIN, 3 EN, 4 RT/CLK, 5 FB, 6 COMP, 7 GND, 8 SW, 9 exposed pad (GND)
    b.add(u, "BUCK60", *P(0, 0), {1: bst, 2: "VBAT_P", 3: en, 4: rtn, 5: fb, 6: comp, 7: "GND", 8: sw, 9: "GND"},
          rot=rot, side="bottom")
    # XGL6030 land: two 4.04 x 5.50 pads at +/-2.735, 1.43 mm apart; its far pad takes twelve vias
    b.add(ell, "L6u8", *P(8.8, -2.33), {1: sw, 2: rail}, rot=rot, side="bottom")
    # PDS560-13 (PowerDI-5): pad 1 the cathode, two pads 2 the anode
    b.add(d, "SCH60", *P(8.8, 3.05), {1: sw, 2: "GND"}, rot=rot, side="bottom")
    # input capacitors: VBAT_P on the left pad, ground on the right; their vias stand 0.55 mm in from
    # the pad centres, clear of the top-side row at y = +/-4.35
    for sy in (1, -1):
        b.two("C", "4.7u 100V", "VBAT_P", "GND", *P(-0.6, sy * 4.0), size="1206", rot=rot, side="bottom")
        b.vias += [("VBAT_P",) + P(-2.375 + dx, sy * 3.45) for dx in (0.0, 0.6)]
        b.vias += [("GND",) + P(0.575 + dx, sy * 3.45) for dx in (0.0, 0.6)]
    # ground: six vias under the exposed pad, a strip from it to pin 7 (lower right), and the diode's
    # anode area with its nine vias kept below the top-side row
    b.vias += [("GND",) + P(x, y) for x in (-0.5, 0.5) for y in (-1.0, 0.0, 1.0)]
    b.pours += [("B.Cu", "GND") + R(1.0, -0.935, 2.0, -0.335)]
    b.pours += [("B.Cu", "GND") + R(10.96, 1.43, 13.2, 4.67)]
    b.vias += [("GND",) + P(x, y) for x in (11.66, 12.2, 12.74) for y in (2.13, 2.59, 3.05)]
    # switch node: pin 8 (lower right) to the inductor's near pad, and the near pad to the diode's
    # cathode through the gap between them; a via in the near pad for the boot capacitor on the top side
    b.pours += [("B.Cu", sw) + R(1.85, -2.205, 4.3, -1.605), ("B.Cu", sw) + R(4.045, -1.7, 8.085, 1.7)]
    b.vias += [(sw,) + P(4.6, -4.35)]
    # battery input: a bar beside the converter's left pins, the two input capacitors' pads and a strip
    # along pin 2 (VIN, lower left) to the bar; a 0.45 mm channel between the pins and the exposed pad
    # with the link from pin 2. The top and bottom bars cover the VBAT_P pads of the input capacitors
    # (their vias and centres, which the supply audit reads), the strip covers pin 2's pad; the pins
    # beside pin 2 keep their gaps for the escape vias.
    b.pours += [("B.Cu", "VBAT_P") + R(-4.8, -3.2, -3.55, 3.2),
                ("B.Cu", "VBAT_P") + R(-4.8, -0.935, -1.85, -0.335),
                ("B.Cu", "VBAT_P") + R(-4.8, 2.3, -1.5, 4.9), ("B.Cu", "VBAT_P") + R(-4.8, -4.9, -1.5, -2.3),
                ("B.Cu", "VBAT_P") + R(-1.75, -3.4, -1.30, 3.4),
                ("B.Cu", "VBAT_P") + R(-2.0, -0.935, -1.30, -0.335)]
    # output: the inductor's far pad and two capacitors beyond it, a via in each pad of both
    b.pours += [("B.Cu", rail) + R(9.515, -5.08, 13.6, 0.42), ("B.Cu", rail) + R(13.555, -1.575, 15.4, 1.575)]
    b.vias += [(rail,) + P(x, y) for x in (10.3, 11.5, 12.7) for y in (-4.4, -3.0, -1.6, -0.2)]
    for sy in (1, -1):
        nets = (rail, "GND") if (sy > 0) == (s > 0) else ("GND", rail)      # pad 1 is the lower pad when turned 90
        b.two("C", cout, nets[0], nets[1], *P(14.9, sy * 1.8), size="0805", rot=90, side="bottom")
    b.vias += [(rail,) + P(14.9, sy * 0.85) for sy in (1, -1)]
    b.vias += [("GND",) + P(14.9, sy * 2.75) for sy in (1, -1)]
    # top side: the enable divider, a high-frequency input capacitor between the VBAT_P and ground via
    # columns, then timing, compensation and feedback; below, the second high-frequency capacitor and
    # the boot capacitor (its SW pad meets the via in the inductor's near pad)
    b.two("R", en_top, "VBAT_P", en, *P(-2.6, 4.35), side="top")
    b.two("R", en_bot, en, "GND", *P(-0.6, 4.35), side="top")
    b.two("C", "100n 100V", "VBAT_P", "GND", *P(1.4, 4.35), size="0402", side="top")
    b.two("R", rt, rtn, "GND", *P(3.4, 4.35), side="top")
    b.two("R", comp_r, comp, compx, *P(5.4, 4.35), side="top")
    b.two("C", comp_c, compx, "GND", *P(7.4, 4.35), side="top")
    b.two("C", pole_c, comp, "GND", *P(9.4, 4.35), side="top")
    b.two("R", "100k 1%", rail, fb, *P(11.4, 4.35), side="top")
    b.two("R", fb_bottom, fb, "GND", *P(13.4, 4.35), side="top")
    b.two("C", "10p", rail, fb, *P(15.4, 4.35), side="top")
    b.two("C", "100n 100V", "VBAT_P", "GND", *P(-0.6, -4.35), size="0402", side="top")
    b.two("C", "100n", bst, sw, *P(1.4, -4.35), size="0402", side="top")


def _wl_buck(b, ref, y, rail, r_top):
    """TPS62823 for one of the radio module's rails, on the top side in the 4 mm strip beside the
    frame's opening (the converter and its inductor are 1.0 mm tall), its small parts beside it under
    the opening. Vout = 0.6 V x (1 + r_top / 100k)."""
    sw, fb = f"{rail}_SW", f"{rail}_FB"
    b.add(ref, "BUCK", 1.75, y, {1: "+5V", 2: fb, 3: "GND", 5: "GND", 6: sw, 7: "+5V", 8: "WL_PDN"}, rot=180, side="top",
          nc={4: "no internal connection (data sheet)"})
    b.add("L" + ref[1:], "L470n", 2.2, y + 2.4, {1: sw, 2: rail}, side="top")
    b.two("C", "10u", "+5V", "GND", 2.0, y - 2.1, size="0603", side="top")
    b.two("C", "10u", rail, "GND", 5.2, y + 2.9, size="0402", side="top")
    b.two("C", "10u", rail, "GND", 5.2, y + 1.9, size="0402", side="top")
    b.row(4.95, y + 0.9, [("R", r_top, rail, fb), ("R", "100k", fb, "GND"), ("C", "120p", rail, fb)], side="top", per_row=1, dy=-0.9)


def build():
    b = Board("uno_compute", "compute-board", "Compute board", BW, BH, layers=8, thickness=1.2, flipped=True)
    b.vcam = VOLTS["VCAM"]
    b.pours, b.vias = [], []          # (layer, net, x0, y0, x1, y1) and (net, x, y), board coordinates
    # Rests on a ledge of the case; the lid clamps it from above. The ledge is cut where the USB-C
    # receptacle and the fan header reach the end wall. The frame's ledge, in the 1.5 mm above this
    # board, is where the top side keeps its edge free.
    b.keep = [("bottom", 2.0, 5.2), ("bottom", 15.4, 22.4), ("top", 2.0, 7.2), ("top", BH - 6.5, BH - 4.0)]

    # ---- links to the other boards ----
    # the capture board hangs face-down below this board, so its J1 appears mirrored in y
    p1 = b.add("P1", "DF40_P", capture.J1_XY[0], BH - capture.J1_XY[1], {"MP": "GND"}, side="bottom")
    p1.mate = ("uno_capture", "J1")
    for ref in ("J5", "J6"):
        b.add(ref, "DF40_S15", *som.LINK_XY[ref], pinmap(som.LINK[ref]))

    # ---- battery input: connector, fuse, ideal diode, TVS ----
    b.add("J8", "BATT", 31.0, 3.86, {1: "GND", 2: "GND", 3: "VBAT", 4: "VBAT", "MP": "GND"}, rot=180, side="bottom")
    b.add("F1", "FUSE7", 23.05, 9.8, {1: "VBAT", 2: "VBAT_F"}, rot=90, side="bottom")
    b.add("Q1", "QREV", 23.05, 17.0, {1: "VBAT_F", 2: "VBAT_F", 3: "VBAT_F", 4: "REV_GATE", 5: "VBAT_P"}, rot=90, side="bottom")
    b.add("U1", "IDEAL", 23.2, 21.2, {1: "REV_VCAP", 2: "GND", 3: "VBAT_F", 4: "VBAT_P", 5: "REV_GATE", 6: "VBAT_F"}, side="bottom")
    b.add("D1", "TVS36", 13.7, 17.3, {1: "VBAT_P", 2: "GND"}, rot=180, side="bottom")
    b.two("C", "100n 25V", "REV_VCAP", "VBAT_F", 22.3, 24.2, size="0402", side="top")
    b.two("C", "22n 100V", "VBAT_F", "GND", 23.2, 23.75, size="0603", side="bottom")
    # The strip below P1 that takes VBAT_P and GND from the plug to the In3 area sits just outside the
    # connector's lower pin row: it and its six vias follow P1 when the board grows, or the vias land
    # in the plug's pins (at 60 x 40 they did: P1.61 VCAM, P1.59 +5V, P1.MP GND).
    row = BH - capture.J1_XY[1] + 1.355       # board y of P1's lower pin row
    # VBAT_F: 1.1 mm wider than the three source pins of the diode, on the side away from its gate pin, so
    # the current also enters the end pin's flank (2.1 mm across the pins alone was 18 K, 26 Nov audit)
    b.pours += [("B.Cu", "VBAT", 21.475, 5.5, 30.55, 8.4), ("In3.Cu", "VBAT", 21.475, 5.5, 30.55, 8.4),
                ("B.Cu", "VBAT_F", 22.5, 11.1, 25.7, 16.07),
                ("B.Cu", "VBAT_P", 21.94, 16.7, 24.16, 18.42),
                ("In3.Cu", "VBAT_P", 21.3, 8.6, 41.5, 33.7),
                ("In3.Cu", "VBAT_P", 37.5, 2.0, 41.5, 8.8),
                ("In3.Cu", "VBAT_P", 18.3, row + 0.295, 21.4, row + 2.595)]
    b.vias += [("VBAT", x, 7.9) for x in (25.2, 25.9, 26.6, 27.3, 28.0, 28.7)]
    b.vias += [("VBAT_F", 23.6, y) for y in (14.6,)]                     # where the controller's ANODE and EN are reached
    # eight in the diode's drain pad: at 5.35 A the four that were there were the narrowest place of the path (70 K, 25 Nov audit)
    b.vias += [("VBAT_P", x, y) for x in (22.2, 22.77, 23.33, 23.9) for y in (17.2, 18.0)]
    b.vias += [("VBAT_P", 19.55, row + dy) for dy in (0.745, 1.445, 2.145)] \
        + [("GND", 15.25, row + dy) for dy in (0.745, 1.445, 2.145)]

    # ---- the three rails ----
    # One cell shape for all three: 6.8 uH (Coilcraft XGL6030-682MEC, 5.2 A saturation at 20 % drop) at
    # 597 kHz (RT 162k). Peak inductor current at 36 V: VCAM 5.69 A, +5V 4.47 A, VPH_PWR 4.22 A, all under
    # the TPS54560's 6.3 A minimum switch current limit. The cells stand in a column at the right edge,
    # under the module frame's ring: the +5V one on the +5V plane, VCAM and VPH_PWR fed by the In5 and
    # In2 areas below.
    # Compensation from the data sheet's Eq. 44 to 51 with the derated output capacitance (26, 18 and
    # 48 uF, 4 mOhm): R4 9.63k, 14.73k and 9.65k and C5 3.55, 3.29 and 5.11 nF for the crossover the
    # equations give. The values fitted are the stock 0201 parts nearest: C5 3.3n (R4 10.2k), 3.3n
    # (14.7k) and 4.7n (10.5k), which keep R4 x C5 at the zero (fp, the modulator pole) within 2 %;
    # C8 = 1/(R4 fSW pi) is 52, 36 and 51 pF, fitted as 56p, 36p and 56p.
    _cell(b, 2, "+5V", 42.4, 6.53, 1, "19.1k 1%", "10.2k", "3.3n", "56p", "22u 10V")
    _cell(b, 3, "VCAM", 42.4, 17.33, 1, "7.15k 1%", "14.7k", "3.3n", "36p", "22u 25V")
    _cell(b, 4, "VPH_PWR", 42.4, 28.13, 1, "26.7k 1%", "10.5k", "4.7n", "56p", "47u 6.3V")
    # module supply: from the 3.8 V inductor to the VPH_PWR contacts of J5 and J6; camera supply: to P1 and J12.
    # Each area now reaches its converter's vias in the right-hand column: the In2 band along y 23.5 to 29.5
    # from the old vertical band, the In5 band along y 17.5 to 22 and the block over the camera cell's
    # rail vias. The In3 battery area takes in the six input-capacitor via pairs and the new row's block.
    b.pours += [("In2.Cu", "VPH_PWR", 24.0, 3.3, 33.2, 6.0), ("In2.Cu", "VPH_PWR", 29.0, 6.0, 33.2, 33.6),
                ("In2.Cu", "VPH_PWR", 32.0, 23.5, 57.8, 29.5),
                ("In5.Cu", "VCAM", 14.8, 18.0, 38.8, BH - 12.8),
                ("In5.Cu", "VCAM", 18.6, 23.2, 20.8, BH - 7.0),
                ("In5.Cu", "VCAM", 37.5, 14.8, 58.0, 24.3),
                ("In5.Cu", "VCAM", 51.5, 12.2, 58.0, 19.0)]

    # The far ends of those two paths, which the router used to make with a 0.09 mm track or a single via
    # (25 Nov audit: both far beyond 200 K). Camera supply: P1's sixteen pins and the block between its
    # rows on the underside, eight vias in the block into the In5 area above it; the accelerator's
    # three pins of J12 with a via in each pad. Module supply: the twelve VPH_PWR pins of each of J5
    # and J6 under one area on the top side, and a row of vias beside each into the In2 area.
    # Both ends of the camera supply follow their connector: the P1-side pour and its eight vias sit
    # against P1's pin row (P1 is anchored to the top edge), the J12-side pour and its three vias
    # against J12 (anchored to the top edge too), and the In5 band and neck stretch between them.
    b.pours += [("B.Cu", "VCAM", 15.185, BH - 17.4, 18.215, BH - 14.315),
                ("B.Cu", "VCAM", 19.05, BH - 8.25, 20.35, BH - 7.15)]
    b.vias += [("VCAM", x, BH - dy) for x in (15.6, 16.3, 17.0, 17.7) for dy in (16.5, 15.5)]
    b.vias += [("VCAM", x, BH - 7.7, 0.25, 0.15) for x in (19.2, 19.7, 20.2)]
    b.pours += [("F.Cu", "VPH_PWR", 24.7, 3.64, 29.3, 5.2),
                ("F.Cu", "VPH_PWR", 29.45, 34.72, 32.95, 35.46),
                ("F.Cu", "VPH_PWR", 31.85, 31.64, 32.95, 32.38),
                ("F.Cu", "VPH_PWR", 31.85, 32.38, 32.95, 34.72),
                ("F.Cu", "VPH_PWR", 31.9, 29.66, 32.9, 31.7)]
    b.vias += [("VPH_PWR", x, 4.85) for x in (25.0, 25.8, 26.6, 27.4, 28.2, 29.0)]
    b.vias += [("VPH_PWR", x, 33.05) for x in (29.8, 30.5, 31.2, 31.9, 32.6)]
    # D1's exposed pad is 2.5 x 2.3 mm and no via fits beside it; one inside it, offset clear of
    # R21 above, lets VBAT_P cross the B.Cu keepout on the top side (the close stage found no path
    # otherwise). Filled and capped: it is in a solder pad.
    b.vias += [("VBAT_P", 14.95, 18.2, 0.25, 0.15)]

    # ---- USB Type-C: receptacle, port controller, VBUS switch, ESD ----
    usb = {"A1": "GND", "A2": "USBC_TX1_P", "A3": "USBC_TX1_N", "A4": "VBUS", "A5": "USBC_CC1", "A6": "USB0_HS_P",
           "A7": "USB0_HS_N", "A9": "VBUS", "A10": "USB0_SS_RX1_N", "A11": "USB0_SS_RX1_P", "A12": "GND",
           "B1": "GND", "B2": "USBC_TX2_P", "B3": "USBC_TX2_N", "B4": "VBUS", "B5": "USBC_CC2", "B6": "USB0_HS_P",
           "B7": "USB0_HS_N", "B9": "VBUS", "B10": "USB0_SS_RX0_N", "B11": "USB0_SS_RX0_P", "B12": "GND", "SH": "GND"}
    b.add("J7", "USBC", 6.2, 10.3, usb, rot=90, side="bottom",
          nc={"A8 B8": "SBU: no DisplayPort alternate mode in this revision"})
    b.add("U20", "PDCTL", 2.1, 9.2, {1: "USBC_CC2", 2: "VBUS", 3: "+3V3", 4: "+3V3", 5: "USBC_INT_N", 6: "I2C_SCL",
                                     7: "I2C_SDA", 8: "GND", 9: "GND", 10: "USBC_CC1", 11: "USBC_CC1", 12: "+5V",
                                     13: "+5V", 14: "USBC_CC2", 15: "GND"},
          rot=180)   # VBUS sense (pin 2) faces the receptacle; at 0 degrees it faced the board edge, boxed in
    b.add("U21", "SW5V", 2.0, 12.45, {1: "VBUS", 2: "USBC_ILIM", 4: "VBUS_EN", 5: "GND", 6: "+5V", 7: "GND"},
          nc={3: "open-drain fault flag: no module pin is assigned to read it"})
    open_ = {"6 7 9 10": "no internal connection; pads only for straight-through routing"}
    b.add("D2", "ESD4", 9.8, 10.2, {1: "USB0_HS_P", 2: "USB0_HS_N", 4: "USBC_CC1", 5: "USBC_CC2", 3: "GND", 8: "GND"}, nc=open_)
    b.add("D3", "ESD4", 9.8, 13.3, {1: "USBC_TX1_P", 2: "USBC_TX1_N", 4: "USB0_SS_RX0_P", 5: "USB0_SS_RX0_N",
                                    3: "GND", 8: "GND"}, nc=open_)
    b.add("D4", "ESD4", 9.8, 7.1, {1: "USBC_TX2_P", 2: "USBC_TX2_N", 4: "USB0_SS_RX1_P", 5: "USB0_SS_RX1_N",
                                   3: "GND", 8: "GND"}, nc=open_)
    # SuperSpeed transmit pairs are AC-coupled next to the receptacle (IMDT integration guide 4.2)
    b.row(11.9, 13.7, [("C", "100n", "USB0_SS_TX0_P", "USBC_TX1_P"), ("C", "100n", "USB0_SS_TX0_N", "USBC_TX1_N")],
          side="top", per_row=1, dy=-0.8)
    b.row(11.9, 7.5, [("C", "100n", "USB0_SS_TX1_P", "USBC_TX2_P"), ("C", "100n", "USB0_SS_TX1_N", "USBC_TX2_N")],
          side="top", per_row=1, dy=-0.8)
    b.row(11.9, 10.6, [("C", "330p", "USBC_CC1", "GND"), ("C", "330p", "USBC_CC2", "GND")], side="top", per_row=1, dy=-0.8)
    b.two("C", "1u", "+3V3", "GND", 5.2, 8.6, size="0402", side="top")
    b.two("C", "100n", "+3V3", "GND", 5.0, 9.6, side="top")
    # The controller's 5 V 100 nF stood at (5.0, 10.5), its ground pad over the receptacle's B6 contact on
    # the other side: the via that joins the two D+ contacts (B6 to A6, kicad.RESERVED) had no room in
    # the pad, and D+ was open on every route of 30 Nov and 1 Dec. It stands 2.2 mm further in now; the
    # 10 uF beside the controller is unchanged.
    b.two("C", "100n", "+5V", "GND", 7.2, 10.5, side="top")
    b.two("C", "10u", "+5V", "GND", 5.2, 11.5, size="0402", side="top")
    # The three pull-ups stood at x = 7.2, y = 8.9 to 10.5: straight over the receptacle's A-row contacts
    # (x = 6.82 on the other side), in the one millimetre between that row and the radio module where
    # seven signals have to come up through vias. The via reserved in R9's pad came down in contact A5,
    # another net, so I2C_SDA, CC1 and TX1- stayed open. They stand past the end of the contact rows now.
    b.row(7.9, 13.3, [("R", "2.2k", "I2C_SCL", "+1V8_SOM"), ("R", "2.2k", "I2C_SDA", "+1V8_SOM"),
                      ("R", "10k", "USBC_INT_N", "+1V8_SOM")], side="top", per_row=1, dy=0.8)
    # R11 (ILIM) stood beside R12 over the receptacle's escape corridor: the USB3 TX2 pair on
    # the underside and the In3 I2C tracks ran under its pad, and every gap round it is at or
    # under the rule, so no via fits in it and the net stayed open on every route. It stands in
    # the free strip north of the connector now; its pad takes a filled through via and In7
    # carries the link to U21.2. R12 (VBUS_EN) stays where it routed.
    b.two("R", "15k 1%", "USBC_ILIM", "GND", 3.92, 15.0, side="top")
    b.two("R", "100k", "VBUS_EN", "GND", 6.55, 12.4, side="top")
    b.two("C", "1u", "+5V", "GND", 7.2, 11.5, size="0402", side="top")
    b.two("C", "10u 10V", "VBUS", "GND", 2.71, 3.95, size="0603", side="top")
    # VBUS, 1.5 A, from the switch on the top side to the receptacle's four pins on the underside: an
    # area round the switch to two vias in the free strip beside it; on the underside from them to
    # pins B4 and A9, and on between the receptacle's two rows of pads to B9 and A4. Routed, it went
    # through one small via (far beyond 200 K, 25 Nov audit). Not a strip to each pair of pins from
    # the left: the two closed pins B5 to B8 in between them, under capacitors that leave no via a place.
    #
    # Rated by its narrowest cross-section (26 Nov audit) that path was 27 K: 0.3 mm of strip ahead of
    # pin B4, two vias, and 0.375 mm where the area left the switch's pin, each under 1.5 A at 10 K; and
    # a track laid along the strip took its clearance out of the strip (a trial route read 0.26 mm, 32 K).
    # So the path now reaches the receptacle twice, and no width on it is left to the router:
    #  - top side: copper beside the switch's pin as well as beyond its end, and the bar between the
    #    switch and the receptacle's shield tab as tall as those two leave (0.52 mm);
    #  - a third via 2.4 mm up the strip beside the port controller, whose VBUS pin the area now takes
    #    in, and under it a second strip, to pin B9 from the left. Pins B5 to B8 still leave on the
    #    underside between the two strips; the link between the vias is on the top side;
    #  - each strip is 0.5 mm wide up to the pads either side of its pin, so a track along it takes
    #    its clearance from copper that is spare; what is left is the pin's own 0.3 mm pad, twice.
    b.pours += [("F.Cu", "VBUS", 0.925, 12.9, 1.3, 14.02), ("F.Cu", "VBUS", 0.4, 12.75, 0.925, 14.02),
                ("F.Cu", "VBUS", 0.4, 13.4, 4.2, 14.02),
                ("F.Cu", "VBUS", 3.5, 11.3, 4.2, 14.02),
                ("F.Cu", "VBUS", 3.85, 9.075, 4.25, 11.3), ("F.Cu", "VBUS", 3.025, 9.075, 4.275, 9.325),
                ("B.Cu", "VBUS", 3.5, 11.175, 4.0, 12.6), ("B.Cu", "VBUS", 3.5, 11.175, 4.95, 11.675),
                ("B.Cu", "VBUS", 4.95, 11.275, 6.3, 11.575), ("B.Cu", "VBUS", 5.95, 11.525, 7.298, 11.825),
                ("B.Cu", "VBUS", 5.95, 9.075, 6.3, 11.575),
                ("B.Cu", "VBUS", 3.8, 8.675, 4.95, 9.175), ("B.Cu", "VBUS", 3.8, 8.675, 4.3, 9.425),
                ("B.Cu", "VBUS", 4.95, 8.775, 6.3, 9.075), ("B.Cu", "VBUS", 5.95, 9.025, 7.298, 9.325)]
    b.vias += [("VBUS", 3.75, y) for y in (11.6, 12.3)] + [("VBUS", 4.05, 9.2)]

    # ---- Wi-Fi 6 / Bluetooth: module, its two rails, antenna connectors ----
    open_pins = {
        "B1 C2 D2 E2 F2 G2": "host-interface and coexistence GPIO, not used",
        "B6 C6 D7 D8 E7 E8 E9 F8 F9": "coexistence, audio and wake outputs, not used",
        "B9 C1 C4 C5 C9 D1 D9 E1 F1 G1 H1 H2 J1 J2 K5": "reserved: no connection (data sheet Table 20)",
        "C8 H7 J8 J9": "reset indicator, Wi-Fi reset and the two wake inputs, optional: not used",
        "D3 E3": "configuration pins: open selects SDIO and UART (data sheet)",
        "F3 G3 G4 H3": "RF control for an external front end: not used",
        "G5 G7 J4 J5": "JTAG, not used",
        "L9": "antenna feed of the variant with an antenna on the module: no connection on the MAYA-W261",
    }
    wl = {"A2": "+1V8_WL", "A6": "+1V8_WL", "A8": "+1V8_WL", "A7": "+3V3", "B7": "+3V3",
          "A3": "WL_SDIO_D1", "A4": "WL_SDIO_CLK", "A5": "WL_SDIO_D3", "B3": "WL_SDIO_D0", "B4": "WL_SDIO_CMD",
          "B5": "WL_SDIO_D2", "F7": "WL_WAKE", "G8": "BT_UART_TXD", "G9": "BT_UART_RXD", "H8": "BT_UART_RTS",
          "H9": "BT_UART_CTS", "J3": "WL_PDN", "J7": "BT_EN", "K1": "RF_ANT_WL", "K9": "RF_ANT_BT"}
    for pad in "A1 A9 B2 B8 E4 E5 F4 F5 H4 H5 K2 K3 K4 K6 K7 K8 L1 M1 M2 M8 M9".split():
        wl[pad] = "GND"
    b.add("U30", "MAYA", 13.2, 7.4, wl, side="bottom", nc=open_pins)
    b.add("J10", "UFL", 21.3, 2.7, {1: "RF_ANT_WL", 2: "GND"}, side="bottom")
    b.add("J11", "UFL", 5.0, 2.7, {1: "RF_ANT_BT", 2: "GND"}, rot=180, side="bottom")
    _wl_buck(b, "U22", 19.0, "+3V3", "453k")
    _wl_buck(b, "U23", 25.5, "+1V8_WL", "200k")
    # the module stays in power-down until both of its rails are good, and then follows WL_EN
    b.row(9.5, 16.0, [("C", "1u", "+1V8_WL", "GND"), ("C", "1u", "+3V3", "GND"), ("C", "1u", "+1V8_WL", "GND"),
                      ("C", "1u", "+3V3", "GND"), ("C", "1u", "+1V8_WL", "GND")], side="top", size="0402")
    b.row(9.5, 17.2, [("R", "47k", "WL_SDIO_CMD", "+1V8_WL"), ("R", "47k", "WL_SDIO_D0", "+1V8_WL"),
                      ("R", "47k", "WL_SDIO_D1", "+1V8_WL"), ("R", "47k", "WL_SDIO_D2", "+1V8_WL"),
                      ("R", "47k", "WL_SDIO_D3", "+1V8_WL"), ("R", "1k", "WL_EN", "WL_PDN")], side="top")

    # ---- AI accelerator link and fan ----
    ffc = ["GND", "PCIE_TX_P", "PCIE_TX_N", "GND", "PCIE_REFCLK_P", "PCIE_REFCLK_N", "GND", "PCIE_RX_P", "PCIE_RX_N",
           "GND", "PCIE_RST_N", "PCIE_CLKREQ_N", "PCIE_WAKE_N", "GND", "VCAM", "VCAM", "VCAM", "GND"]
    # The TE footprint's origin is 1.55 mm nearer its contact row than the Amphenol one it replaced
    # (row at -1.35 against -2.90), so the part sits 1.55 mm further in: the contacts stay on the
    # row at y = 28.3 the VCAM vias are drilled in, and the body ends 0.10 mm inside the long edge.
    b.add("J12", "FFC18", 16.45, BH - 6.35, pinmap(ffc, MP="GND"), side="bottom")
    b.row(10.0, 28.0, [("R", "10k", "PCIE_CLKREQ_N", "+1V8_SOM"), ("R", "10k", "PCIE_WAKE_N", "+1V8_SOM"),
                       ("C", "100n", "+1V8_SOM", "GND")], side="top")
    b.add("J9", "FAN_HDR", 4.3, BH - 5.5, {1: "+5V", 2: "FAN_N", "MP": "GND"}, rot=90, side="bottom")
    b.add("Q2", "QFAN", 13.5, 2.3, {1: "FAN_PWM", 2: "GND", 3: "FAN_N"})
    b.row(8.6, 4.4, [("R", "100k", "FAN_PWM", "GND")], side="top")

    b.fiducials("top", [(38.9, 1.0), (1.0, BH - 2.8), (38.9, BH - 2.8)])
    b.fiducials("bottom", [(2.2, 16.4), (22.6, 26.3), (10.5, BH - 10.6)])
    b.label = ("UNO-CMP", 6.0, 22.0, "top")
    b.notes = ["Placement, nets and the supply copper (tools/route.py lays it). Routed copy: routed/uno_compute.kicad_pcb.",
               "Supply vias in pads are filled and capped (IPC-4761 type VII), as on the capture board."]
    return b
