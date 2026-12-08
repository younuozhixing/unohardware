"""Module frame: the board the compute module is soldered to.

The IMDT IM-SOM-855x is a 37 x 30 mm module with three rows of pads round its edge and parts on its
underside, so the board under it is a frame: a 31.7 x 24.5 mm opening (IMDT's carrier footprint) with
4 mm of board round it. Nothing else fits on that ring, so the frame only brings the module's pads
down to two 80-pin plugs on its underside; the power stage and the ports are on the compute board,
1.5 mm below.

Every pad the design uses is listed here with the signal IMDT's pin map gives it, and the build
fails if the two disagree. Every other pad is left open with its reason.
"""
from model import BH, BW, Board, SOM_CUTOUT, err, pairs, rows, som_pads

# Module pad -> (net on this board, the signal IMDT's pin map IM-DOC-0242-08 names on that pad).
# Camera ports: the four the capture board feeds are the module's CSI7, CSI4, CSI6 and CSI2, which
# have their clock and lanes 0 and 1 in the outer row along the edge the camera plug is under.
USED = {
    "160": ("CSI0_CLK_P", "CSI7_NC_CLK_P"), "161": ("CSI0_CLK_N", "CSI7_A0_CLK_M"),
    "164": ("CSI0_D0_P", "CSI7_B0_LN0_P"), "165": ("CSI0_D0_N", "CSI7_C0_LN0_M"),
    "166": ("CSI0_D1_P", "CSI7_A1_LN1_P"), "167": ("CSI0_D1_N", "CSI7_B1_LN1_M"),
    "171": ("CSI1_CLK_P", "CSI4_NC_CLK_P"), "170": ("CSI1_CLK_N", "CSI4_A0_CLK_M"),
    "173": ("CSI1_D0_P", "CSI4_B0_LN0_P"), "172": ("CSI1_D0_N", "CSI4_C0_LN0_M"),
    "175": ("CSI1_D1_P", "CSI4_A1_LN1_P"), "174": ("CSI1_D1_N", "CSI4_B1_LN1_M"),
    "180": ("CSI2_CLK_P", "CSI6_NC_CLK_P"), "181": ("CSI2_CLK_N", "CSI6_A0_CLK_M"),
    "182": ("CSI2_D0_P", "CSI6_B0_LN0_P"), "183": ("CSI2_D0_N", "CSI6_C0_LN0_M"),
    "184": ("CSI2_D1_P", "CSI6_A1_LN1_P"), "185": ("CSI2_D1_N", "CSI6_B1_LN1_M"),
    "153": ("CSI3_CLK_P", "CSI2_NC_CLK_P"), "152": ("CSI3_CLK_N", "CSI2_A0_CLK_M"),
    "A152": ("CSI3_D0_P", "CSI2_B0_LN0_P"), "A153": ("CSI3_D0_N", "CSI2_C0_LN0_M"),
    "155": ("CSI3_D1_P", "CSI2_A1_LN1_P"), "156": ("CSI3_D1_N", "CSI2_B1_LN1_M"),
    # PCIe 1, lane 0, for the AI accelerator: the module is the root and drives the 100 MHz clock;
    # the transmit pair is AC-coupled on the module (IMDT's "_C" names)
    "190": ("PCIE_TX_P", "PCIE1_TX0_P_C"), "191": ("PCIE_TX_N", "PCIE1_TX0_M_C"),
    "194": ("PCIE_REFCLK_P", "PCIE1_REFCLK_P"), "195": ("PCIE_REFCLK_N", "PCIE1_REFCLK_M"),
    "197": ("PCIE_RX_P", "PCIE1_RX0_P"), "196": ("PCIE_RX_N", "PCIE1_RX0_M"),
    "A9": ("PCIE_RST_N", "PCIE1_RESET_N"), "A10": ("PCIE_CLKREQ_N", "PCIE1_CLK_REQ_N"),
    # PCIE1_WAKE_N (pad A192) is left open (2 Dec, a decision): it was the frame's one connection no
    # route closed, in the strip between the module's ball rows and plug P2, and every way found for it
    # opened two to four others. The accelerator cannot wake the module over PCIe; reset, clock request,
    # clock and both lanes are connected, and the compute board keeps the line's pull-up to plug pin 26.
    # the module's one USB port: both SuperSpeed lanes (it swaps them for the plug's orientation)
    "77": ("USB0_SS_RX0_P", "USB0_SS_RX0_P"), "76": ("USB0_SS_RX0_N", "USB0_SS_RX0_M"),
    "75": ("USB0_SS_RX1_P", "USB0_SS_RX1_P"), "74": ("USB0_SS_RX1_N", "USB0_SS_RX1_M"),
    "79": ("USB0_SS_TX0_P", "USB0_SS_TX0_P"), "80": ("USB0_SS_TX0_N", "USB0_SS_TX0_M"),
    "81": ("USB0_SS_TX1_P", "USB0_SS_TX1_P"), "82": ("USB0_SS_TX1_N", "USB0_SS_TX1_M"),
    "89": ("USB0_HS_P", "USB0_HS_DP"), "88": ("USB0_HS_N", "USB0_HS_DM"),
    # Wi-Fi on SDIO and Bluetooth on a UART, the pads IMDT's own carrier uses for them
    "31": ("WL_SDIO_CLK", "SDC4_CLK"), "30": ("WL_SDIO_CMD", "SDC4_CMD"),
    "35": ("WL_SDIO_D0", "SDC4_DATA_0"), "34": ("WL_SDIO_D1", "SDC4_DATA_1"),
    "33": ("WL_SDIO_D2", "SDC4_DATA_2"), "32": ("WL_SDIO_D3", "SDC4_DATA_3"),
    "B137": ("BT_UART_TXD", "HMT_BT_UART_TX"), "7": ("BT_UART_RXD", "HMT_BT_UART_RX"),
    "14": ("BT_UART_CTS", "HMT_BT_UART_CTS"), "11": ("BT_UART_RTS", "HMT_BT_UART_RFR"),
    # no 32 kHz clock: the radio module on the compute board (u-blox MAYA-W2) has its own
    "A7": ("WL_EN", "HMT_WLAN_EN"), "10": ("BT_EN", "HMT_BT_EN"),
    "A122": ("WL_WAKE", "GPIO_18_INT"),
    # Capture board: SPI on GPIO 36 to 39, not the sensor-core pins (GPIO 188 and up), which IMDT's
    # integration guide says a Linux driver cannot use freely
    "A28": ("SPI_SCLK", "GPIO_38_SPI_CLK"), "27": ("SPI_MOSI", "GPIO_37_SPI_MOSI"),
    "28": ("SPI_MISO", "GPIO_36_SPI_MISO"), "26": ("SPI_CS_N", "GPIO_39_SPI_CS_N"),
    "B24": ("HOST_IRQ_N", "GPIO_41"), "A23": ("PPS_OUT", "GPIO_40"), "23": ("PPS_IN", "GPIO_42"),
    "207": ("CFG_PROGRAMN", "GPIO_62_UART3_TX"), "A2": ("CFG_DONE", "GPIO_63_UART3_RX"),
    "208": ("CAPT_PWR_EN", "GPIO_10"), "2": ("CAPT_PGOOD", "GPIO_13"),
    # USB-C port controller, fan
    "119": ("I2C_SCL", "APPS_I2C_SCL"), "B127": ("I2C_SDA", "APPS_I2C_SDA"),
    "120": ("USBC_INT_N", "GPIO_05"), "B132": ("VBUS_EN", "GPIO_04"),
    "63": ("FAN_PWM", "PM8550_GPIO11_PWM3"),
    # 1.8 V from the module, for pull-ups only
    "A71": ("+1V8_SOM", "VREG_L15B_1P8"), "B70": ("+1V8_SOM", "VREG_L15B_1P8"), "B87": ("+1V8_SOM", "VREG_L15B_1P8"),
    # bring-up: console, recovery, power key and reset, on test pads beside the module
    "25": ("DBG_UART_TXD", "DEBUG_UART_TX"), "B25": ("DBG_UART_RXD", "DEBUG_UART_RX"),
    "B23": ("FORCE_USB_BOOT", "FORCE_USB_BOOT"), "B22": ("KPD_PWR_N", "KPD_PWR_N"), "22": ("PM_RESIN_N", "PM_RESIN_N"),
    # 10 k to ground here starts the module when power is applied (integration guide 2.3)
    "B68": ("AUTO_PON", "PM8550_GPIO05_PWM1/USB0_VBUS_DETECT"),
    # Supply sense: tied to the supply at the module, as there is no shunt. To be confirmed with IMDT.
    "A195": ("VPH_PWR", "VPHR_SENSE"),
}

# The two plugs to the compute board, as pin lists (pin 1 first). Both boards read these.
# J5 is under the camera and PCIe pads, J6 under the USB pads; each pair has a ground on both sides.
# The lanes of each camera port are in the order the module's pads have them along that edge (lane 1,
# lane 0, clock). In the other order every port's three pairs had to cross one another inside the
# 4 mm ring, and on each route one pair of the CSI2 port came out 1.5 to 7 mm longer on one side
# than the other with no room to tune it (25 Nov: CSI2_CLK and CSI2_D1, then CSI2_D0, then CSI2_CLK).
LINK = {
    "J5": rows(
        pairs(["CSI2_D1", "CSI2_D0", "CSI2_CLK", "CSI1_D1", "CSI1_D0", "CSI1_CLK",
               "CSI0_D1", "CSI0_D0", "CSI0_CLK", "CSI3_D1", "CSI3_D0", "CSI3_CLK"]) + ["VPH_PWR"] * 3,
        pairs(["PCIE_TX", "PCIE_REFCLK", "PCIE_RX"])
        + ["PCIE_RST_N", "PCIE_CLKREQ_N", "PCIE_WAKE_N", "GND", "SPI_SCLK", "GND", "SPI_MOSI", "SPI_MISO", "SPI_CS_N",
           "HOST_IRQ_N", "PPS_IN", "PPS_OUT", "CFG_PROGRAMN", "CFG_DONE", "CAPT_PWR_EN", "CAPT_PGOOD"]
        + ["GND"] * 5 + ["VPH_PWR"] * 9),
    "J6": rows(
        pairs(["USB0_SS_RX1", "USB0_SS_RX0", "USB0_SS_TX0", "USB0_SS_TX1", "USB0_HS"])
        + ["WL_SDIO_CLK", "GND", "WL_SDIO_CMD", "WL_SDIO_D0", "WL_SDIO_D1", "WL_SDIO_D2", "WL_SDIO_D3", "GND",
           "BT_UART_TXD", "BT_UART_RXD", "BT_UART_CTS", "BT_UART_RTS", "WL_EN", "BT_EN", "GND", "WL_WAKE",
           "I2C_SCL", "I2C_SDA", "USBC_INT_N", "VBUS_EN", "FAN_PWM", "+1V8_SOM", "GND", "GND"],
        ["GND"] * 14 + ["VPH_PWR"] * 12 + ["GND"] * 14),
}
# Pairs whose module pads sit N-left-of-P as seen from the plug: P and N trade pins, so the frame
# routes them without crossing (crossed, they came out 0.8-2.6 mm skewed in 1 mm of track with no
# room to tune). The compute board takes the 0.8 mm difference instead, on its longer runs.
UNCROSS = ["CSI0_D1", "CSI2_CLK", "CSI2_D0", "CSI2_D1", "CSI3_D1", "PCIE_TX", "USB0_HS", "USB0_SS_RX0", "USB0_SS_RX1",
           "CSI0_CLK", "CSI0_D0", "PCIE_REFCLK"]
for pins in LINK.values():
    for base in UNCROSS:
        if base + "_P" in pins:
            i, j = pins.index(base + "_P"), pins.index(base + "_N")
            pins[i], pins[j] = pins[j], pins[i]
LINK_XY = {"J5": (25.0, BH - 2.45), "J6": (27.0, 2.45)}      # the same place on both boards
VPH_A = 3.7                      # module and its memory at about 14 W peak, on 3.8 V
for ref, pins in LINK.items():
    if len(pins) != 80:
        err(f"uno_som: {ref} lists {len(pins)} pins, the connector has 80")
if sum(p.count("VPH_PWR") for p in LINK.values()) * 0.3 < VPH_A * 1.25:
    err("uno_som: too few VPH_PWR contacts between the compute board and the frame")


def why_open(pad, signal):
    """Reason a module pad is left open, from what IMDT's documents say about it."""
    if pad == "53":
        return "internal supply rail on module revision -03 and later: must stay isolated (IMDT integration guide 1.3)"
    if pad in ("1", "69"):
        return "must float while the module boots, or it enters fastboot (IMDT integration guide 3.1, pin map)"
    if signal == "NC":
        return "no connection on the module (IMDT pin map)"
    if signal == "PCIE1_WAKE_N":
        return "PCIe wake not connected on the frame, by decision (2 Dec): no room for it between the ball rows and plug P2"
    if signal.startswith("SM_JTAG"):
        return "JTAG pads are deprecated: new carriers must not use them (IMDT data sheet 3.2.14.1)"
    if "BOOT" in signal:
        return "boot strap: open for the default boot from the module's own storage"
    if signal.startswith("VREG") or signal.startswith("RMT_") or signal.startswith("V_COIN"):
        return "module regulator output or backup supply, not used"
    return "module signal not used on this carrier"


PLUG_ROW, PLUG_PITCH, PLUG_PAD = 1.355, 0.4, (0.23, 0.66)     # DF40C-80DP land pattern: row offset, pitch, pad
FRAME_VIA = (0.25, 0.15)         # the frame's own via: land and drill


def _pin_xy(ref, n):
    """Board position of pin n of a plug: even pins in the row towards larger y, pin 1 and 2 at the left end."""
    cx, cy = LINK_XY[ref]
    return cx - 7.8 + PLUG_PITCH * ((n - 1) // 2), cy + (PLUG_ROW if n % 2 == 0 else -PLUG_ROW)


def _supply(b):
    """The module's supply as drawn copper (Board.pours, Board.vias; tools/route.py lays it before the
    router runs). Left to the router, the 24 VPH_PWR contacts of the two plugs were chained by 0.09 mm
    tracks and reached the plane through three places that carried 2.2 A together (25 Nov audit).
    Each run of VPH_PWR pins is one area over its pads, so every contact is in parallel.
    P2's nine are in the outer row, 1.1 mm from the board edge, with nothing above them on the top
    side: each gets a via in its own pad into the VPH_PWR plane, staggered so the drills keep their
    distance. Its three in the inner row have the module's pads above them, so a strip beside the
    last pin joins them to the outer row. P3's twelve face the opening with the module's pad rows
    above them: three tabs reach into the strip between the plug's rows, where a via clears both."""
    w, h = PLUG_PAD[0] / 2, PLUG_PAD[1] / 2
    runs = {}
    for ref, pins in LINK.items():
        for row in (0, 1):
            mine = [n for n in range(1, 81) if n % 2 == row and pins[n - 1] == "VPH_PWR"]
            if mine and mine != list(range(mine[0], mine[-1] + 1, 2)):
                err(f"uno_som: the VPH_PWR pins of {ref} are not one run in each row; the supply areas are out of date")
            runs[ref, row] = mine
            if mine:
                (x0, y), (x1, _) = _pin_xy(ref, mine[0]), _pin_xy(ref, mine[-1])
                b.pours.append(("B.Cu", "VPH_PWR", x0 - w, y - h, x1 + w, y + h))
    even, odd = runs["J5", 0], runs["J5", 1]              # P2 mates J5
    for i, n in enumerate(even):
        x, y = _pin_xy("J5", n)
        b.vias.append(("VPH_PWR", x, round(y + (0.15 if i % 2 else -0.15), 3)) + FRAME_VIA)
    if odd:
        x, y = _pin_xy("J5", odd[-1])
        if odd[-1] + 1 != even[-1]:
            err("uno_som: P2's last VPH_PWR pins do not face each other; the strip between them is out of date")
        b.pours.append(("B.Cu", "VPH_PWR", x - w, y + h, x + w, y + 2 * PLUG_ROW - h))
    even = runs["J6", 0]                                    # P3 mates J6
    # A tab between two pins at every fourth pin: three vias. Each plug carries about half of the 3.7 A
    # (the contacts' resistance decides the split, not the vias'), and two vias at 1.85 A are 30 K by the
    # audit's rating of a barrel; three are 12 K. The audit lets P2's nine vias take the difference
    # and read 7 K with two.
    for k in range(2, len(even), 4):
        (x0, y), (x1, _) = _pin_xy("J6", even[k - 1]), _pin_xy("J6", even[k])
        b.pours.append(("B.Cu", "VPH_PWR", x0 - w, y - h - 1.425, x1 + w, y - h))
        b.vias.append(("VPH_PWR", round((x0 + x1) / 2, 3), round(y - h - 1.125, 3)))


def build():
    b = Board("uno_som", "compute-board", "Module frame", BW, BH, layers=8, thickness=1.2, flipped=True)
    b.keep = [("bottom", 2.0, BH - 4.0)]              # rests on a ledge of the case, like the compute board
    cw, ch = SOM_CUTOUT
    b.cutouts = [((BW - cw) / 2, (BH - ch) / 2, cw, ch)]
    pins, nc = {}, {}
    for pad, _, _, signal, _, _ in som_pads():
        if pad in USED:
            net, expect = USED[pad]
            if signal != expect:
                err(f"uno_som: module pad {pad} is {signal} in IMDT's pin map, not {expect}")
            pins[pad] = net
        elif signal in ("GND", "VPH_PWR"):
            pins[pad] = signal
        else:
            nc[pad] = why_open(pad, signal)
    for pad in USED:
        if pad not in pins:
            err(f"uno_som: {pad} is not a pad of the module")
    b.add("U1", "SOM", BW / 2, BH / 2, pins, nc=nc)
    for ref, plug in (("J5", "P2"), ("J6", "P3")):
        p = b.add(plug, "DF40_P15", *LINK_XY[ref], {"MP": "GND"}, side="bottom")
        p.mate = ("uno_compute", ref)
    # Supply capacitors in the four corners of the ring, beside the plugs: with the compute board's
    # buck 1.5 mm away IMDT asks for 35 uF of ceramic after derating (integration guide 2.1); the
    # rest of it is at the buck's output.
    # The third and fourth stood at x = 11.6 and 8.2: the third's ground pad lay under the module's
    # PCIE_RX_N ball (pad 196, x = 12.5), which then had no via of its own and was open on 30 Nov.
    edge = BH - 4.4                           # between the module opening and the plug row, beside the plugs
    for x, y in ((3.2, 2.4), (6.6, 2.4), (10.8, edge), (7.6, edge), (36.8, edge), (3.2, edge)):
        b.two("C", "22u", "VPH_PWR", "GND", x, y, size="0603", side="bottom")
    b.row(9.6, 1.3, [("C", "100n", "VPH_PWR", "GND"), ("R", "10k", "AUTO_PON", "GND"),
                     ("C", "100n", "+1V8_SOM", "GND")], side="bottom", per_row=1, dy=1.1)
    # Test pads on the top side, in the strip the module leaves along one long edge
    for i, net in enumerate(("DBG_UART_TXD", "DBG_UART_RXD", "GND", "FORCE_USB_BOOT", "+1V8_SOM", "KPD_PWR_N", "PM_RESIN_N")):
        b.add(f"TP{i + 1}", "TP08", 4.0 + 1.5 * i, 0.85, {1: net})
    _supply(b)
    b.fiducials("top", [(1.0, BH - 0.8), (BW - 1.0, BH - 0.8), (BW - 1.0, 0.8)])
    b.fiducials("bottom", [(2.0, 16.0), (BW - 2.0, 9.0), (BW - 2.0, 25.0)])
    b.label = ("UNO-SOM", 20.0, 1.3, "top")
    b.notes = ["Placement and nets only. Not routed. U1 is soldered down: IMDT layout guide IM-DOC-0281-01.",
               "Short TP4 to TP5 while power is applied for USB recovery (emergency download)."]
    return b
