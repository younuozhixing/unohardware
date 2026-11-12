"""Camera adapter cards. Both plug into capture-board J2 and present four 2-lane CSI-2 ports."""
from model import BH, BW, Board, err

import capture

# MAX20087 current limit is 6 mA per kilohm on ISET, +/-8% (data sheet: 50 k gives 300 mA). It must stay
# inside the rating of the PoC filter (ADI circuit M-2L-300-01, 300 mA): 45.3 k gives 272 mA, 294 mA at most.
POC_ISET_K, POC_FILTER_MA = 45.3, 300


def _card(slug, name, height, eeprom, write_pad, vcam):
    y0 = (BH - height) / 2                          # strip centred on the capture board
    b = Board(slug, "camera-adapters", name, BW, height, layers=4, thickness=1.0, y0=y0)
    b.vcam = vcam
    p1 = b.add("P1", "DF40_P", capture.J2_XY[0], capture.J2_XY[1] - y0, {"MP": "GND"}, rot=90, side="bottom")
    p1.mate = ("uno_capture", "J2")
    # Identity EEPROM at 0x57 (address pins high) so it cannot clash with a camera EEPROM at 0x50.
    # Write-protected unless the EE_WC pad is pulled to ground.
    ex, ey = eeprom
    b.add("U7", "EEPROM", ex, ey, {1: "+3V3", 2: "+3V3", 3: "+3V3", 4: "GND", 5: "CAM_I2C0_SDA",
                                   6: "CAM_I2C0_SCL", 7: "EE_WC", 8: "+3V3", 9: "GND"})
    b.row(ex - 0.8, ey + 2.4, [("C", "100n", "+3V3", "GND"), ("R", "0R", "ADP_PRSNT_N", "GND"),
                               ("R", "10k", "EE_WC", "+3V3")], side="top", per_row=2)
    b.add("TP9", "TP", *write_pad, {1: "EE_WC"})
    return b


def hdmi():
    """ADP-H: four Micro-HDMI sockets carrying CSI-2 over HDMI cables, one retimer per port.
    Every cable line has ESD protection and every camera its own current-limited 5 V switch."""
    h = 24.0        # four sockets do not fit in 18 mm
    b = _card("uno_adp_hdmi", "HDMI-cable adapter (ADP-H)", h, (20.0, 19.0), (4.0, h / 2), vcam=5.0)
    b.keep = [(None, 9.2, 14.8)]         # the tab between the two sockets at each end
    places = [(2.94, h / 2 - 7.5, 270, 14.5, 10.3), (2.94, h / 2 + 7.5, 270, 14.5, 10.3),
              (BW - 2.94, h / 2 - 7.5, 90, BW - 14.5, BW - 10.3), (BW - 2.94, h / 2 + 7.5, 90, BW - 14.5, BW - 10.3)]
    pulls = []
    for n, (x, y, rot, xr, xe) in enumerate(places):
        cam = f"CAM{n}"
        b.add(f"J{10 + n}", "HDMI_D", x, y,
              {4: "GND", 7: "GND", 10: "GND", 13: "GND", 16: "GND", "SH": "GND", 19: cam + "_5V",
               6: cam + "_D1_P", 8: cam + "_D1_N", 9: cam + "_D0_P", 11: cam + "_D0_N",
               12: cam + "_CLK_P", 14: cam + "_CLK_N", 17: cam + "_SCL", 18: cam + "_SDA"}, rot=rot,
              nc={"1 2 3 5 15": "HDMI contact not used by this link (hot plug, utility, third pair, CEC)"})
        for k, lines in enumerate(((cam + "_D0_P", cam + "_D0_N", cam + "_D1_P", cam + "_D1_N"),
                                   (cam + "_CLK_P", cam + "_CLK_N", cam + "_SCL", cam + "_SDA"))):
            b.add(f"D{1 + 2 * n + k}", "ESD4", xe, y - 1.6 + 3.2 * k,
                  {1: lines[0], 2: lines[1], 4: lines[2], 5: lines[3], 3: "GND", 8: "GND"}, rot=90,
                  nc={"6 7 9 10": "no internal connection; pads only for straight-through routing"})
        u = f"U{1 + n}"
        b.add(u, "RETIMER", xr, y,
              {1: cam + "_D0_P", 2: cam + "_D0_N", 3: cam + "_D1_P", 4: cam + "_D1_N", 5: cam + "_CLK_P",
               6: cam + "_CLK_N", 7: "GND", 8: "GND", 9: "GND", 10: "GND", 11: "+1V8", 12: u + "_VREG",
               25: u + "_VREG", 28: u + "_RSTN", 29: "GND",
               24: f"CSI{n}_D0_P", 23: f"CSI{n}_D0_N", 22: f"CSI{n}_D1_P", 21: f"CSI{n}_D1_N",
               20: f"CSI{n}_CLK_P", 19: f"CSI{n}_CLK_N"},
              nc={"13 14 26 27": "3-level strap left open: middle setting through the internal 100k dividers",
                  "15 16 17 18": "outputs of the two unused lanes; leave open (data sheet)"})
        # one 100 nF each at the regulator output (pin 12) and its VDD input (pin 25); 220 nF on reset
        b.row(xr - 1.55, y + (4.0 if y < h / 2 else -4.0),
              [("C", "100n", "+1V8", "GND"), ("C", "100n", u + "_VREG", "GND"), ("C", "220n", u + "_RSTN", "GND")],
              side="top")
        b.two("C", "100n", u + "_VREG", "GND", xr, y)
        pulls += [("R", "2.2k", cam + "_SCL", "+3V3"), ("R", "2.2k", cam + "_SDA", "+3V3")]
        # camera power: 0.52 A limit per port (49.9k), on when the capture board's 3.3 V is up
        xs = 10.0 + 6.0 * n
        b.add(f"U{10 + n}", "SW5V", xs, h / 2, {1: cam + "_5V", 2: cam + "_ILIM", 3: "CAM_PWR_FAULT_N",
                                                4: "+3V3", 5: "GND", 6: "VCAM", 7: "GND"}, side="bottom")
        b.row(xs - 0.8, h / 2 + 2.1, [("R", "49.9k", cam + "_ILIM", "GND"), ("C", "1u", cam + "_5V", "GND"),
                                      ("C", "100n", "VCAM", "GND")])
    # TCA9546A: channel n is on pins (SDn, SCn) = (4, 5), (6, 7), (9, 10), (11, 12); pin 8 is ground
    mux = {1: "GND", 2: "GND", 13: "GND", 3: "+3V3", 8: "GND", 14: "CAM_I2C0_SCL", 15: "CAM_I2C0_SDA", 16: "+3V3"}
    for n, (sd, sc) in enumerate(((4, 5), (6, 7), (9, 10), (11, 12))):
        mux[sd], mux[sc] = f"CAM{n}_SDA", f"CAM{n}_SCL"
    b.add("U5", "I2CMUX", 20.0, h / 2, mux, rot=90)
    b.row(32.6, 10.6, pulls + [("C", "100n", "+3V3", "GND")], side="top", per_row=4)
    b.row(32.0, h / 2, [("R", "10k", "CAM_PWR_FAULT_N", "+3V3")])
    b.add("TP3", "TP", 32.0, 9.0, {1: "CAM_PWR_FAULT_N"}, side="bottom")
    b.add("TP1", "PAD2", 20.0, 2.0, {1: "VCAM"})
    b.add("TP2", "PAD2", 20.0, 5.3, {1: "GND"})
    b.two("C", "10u", "VCAM", "GND", 20.0, 3.0, size="0603")
    b.fiducials("top", [(9.0, 12.0), (30.3, 12.0), (21.7, 22.9)])
    b.fiducials("bottom", [(5.0, 4.0), (5.0, 20.0), (31.0, 21.0)])
    b.label = ("UNO-ADP-H", 5.6, 10.7, "top")
    # four retimers at 150 mW each (TI maximum-configuration figure); the 3.3 V parts are pull-ups and logic
    b.j2_load = {"+1V8": 0.34, "+3V3": 0.05}
    b.i2c = {"U7": (0x57, "UNO_ADDR_EEPROM"), "U5": (0x70, "UNO_ADDR_MUX")}
    b.notes = ["Placement and nets only. Not routed. Sockets carry CSI-2, not HDMI: label them.",
               "VCAM must be 5 V (6.5 V absolute limit of the port switches)."]
    return b


def gmsl():
    """ADP-G: MAX96724 quad GMSL2 deserializer with power over coax. Four low-profile coax receptacles
    take pigtails that leave through the plug openings of the case, so both cards share one case."""
    h = 24.0        # same outline and edge strips as the HDMI card
    b = _card("uno_adp_gmsl", "GMSL2 adapter (ADP-G)", h, (36.6, 2.0), (32.0, 2.0), vcam=12.0)
    b.keep = [(None, 9.2, 14.8)]         # the same tab of each short edge that the case grips on the HDMI card
    for n, (x, y) in enumerate(((4.1, 9.3), (8.6, 9.3), (4.1, 14.7), (8.6, 14.7))):
        b.add(f"J{20 + n}", "UFL", x, y, {1: f"GMSL{n}_COAX", 2: "GND"})
    b.dx, b.dy = -1.4, 3.0               # the deserializer block was laid out on an 18 mm card
    des = {7: "+1V8", 21: "+1V8", 24: "+3V3", 30: "+1V2", 55: "+1V0", 56: "+1V0", 57: "GND",
           8: "DES_CAP_A", 20: "DES_CAP_B", 15: "DES_X1", 16: "DES_X2", 17: "DES_XRES",
           4: "DES_CFG0", 25: "DES_CFG1", 11: "CAM_RST_N", 1: "CAM_FSYNC_INT",
           13: "DES_LOCK", 14: "DES_ERRB",          # default functions of MFP4 and MFP5
           28: "CAM_I2C0_SDA", 29: "CAM_I2C0_SCL", 26: "CAM_I2C1_SDA", 27: "CAM_I2C1_SCL"}
    # 4 x 2-lane mode: port n uses two data lanes and its own clock (ADI pin table)
    for n, (d0, d1, ck) in enumerate(((31, 35, 33), (37, 41, 39), (43, 47, 45), (49, 53, 51))):
        for lane, pin in (("D0", d0), ("D1", d1), ("CLK", ck)):
            des[pin], des[pin + 1] = f"CSI{n}_{lane}_P", f"CSI{n}_{lane}_N"
    for n, (p, m) in enumerate(((23, 22), (18, 19), (10, 9), (5, 6))):
        des[p], des[m] = f"SIO{n}_P", f"SIO{n}_N"
    b.add("U1", "DESER", 23.4, 9.0, des, nc={"2 3 12": "unused multifunction pin"})
    b.add("Y1", "XTAL25", 18.8, 16.2, {1: "DES_X1", 3: "DES_X2", 2: "GND", 4: "GND"})
    b.row(21.3, 15.9, [("C", "12p", "DES_X1", "GND"), ("C", "12p", "DES_X2", "GND"),
                       ("R", "402R 1%", "DES_XRES", "GND"),
                       ("R", "10k 1%", "DES_CFG0", "GND"),       # I2C address 0x27
                       ("R", "10k 1%", "DES_CFG1", "GND")],      # coax, GMSL2, 6 Gbps
          side="top")
    # Decoupling sits on the underside, directly beneath the deserializer: the top side around it is
    # left for the escape of its pins. Each CAP_VDD pin needs 2 x 100 nF + 10 uF (ADI component table).
    b.caps(21.1, 7.6, ["+1V8", "+1V8", "+3V3", "+1V2", "+1V0", "+1V0", "DES_CAP_A", "DES_CAP_B"], per_row=4)
    b.caps(21.1, 10.0, ["DES_CAP_A", "DES_CAP_B"])
    b.caps(21.3, 11.2, ["DES_CAP_A", "DES_CAP_B"], value="10u", size="0402")
    b.add("TP1", "TP", 29.5, 16.0, {1: "DES_LOCK"})
    b.add("TP4", "TP", 29.5, 13.7, {1: "DES_ERRB"})
    b.buck("U3", 30.6, 2.0, "+1V0", "66.5k", "+3V3", "", side="top")
    b.add("U4", "LDO12", 32.0, 14.6, {1: "+1V2", 2: "GND", 3: "+1V8", 4: "+1V8", 5: "GND"})
    b.row(34.0, 14.1, [("C", "1u", "+1V8", "GND"), ("C", "1u", "+1V2", "GND")], side="top", size="0402",
          per_row=1, dy=1.05)
    b.add("TP2", "PAD2", 32.0, 10.5, {1: "VCAM"})
    b.add("TP3", "PAD2", 35.4, 10.5, {1: "GND"})
    b.dx, b.dy = 0.0, 0.0

    # U2 sits 1.2 mm from U1 to leave room to escape the deserializer's SIO and supply pins
    b.add("U2", "POC_SW", 13.5, 12.0, {1: "GND", 5: "GND", 9: "GND", 12: "GND", 16: "GND", 21: "GND",
                                       2: "VCAM", 3: "VCAM", 4: "VCAM", 6: "CAM0_PWR", 20: "CAM1_PWR",
                                       7: "CAM2_PWR", 19: "CAM3_PWR", 10: "POC_ISET", 11: "+3V3",
                                       13: "CAM_I2C0_SDA", 14: "CAM_I2C0_SCL", 15: "+3V3", 17: "POC_INT_N"},
          nc={"8 18": "N.C. (data sheet)"})
    if POC_ISET_K * 6 * 1.08 > POC_FILTER_MA:
        err(f"uno_adp_gmsl: camera current limit can reach {POC_ISET_K * 6 * 1.08:.0f} mA, PoC filter is rated {POC_FILTER_MA} mA")
    b.row(12.6, 15.2, [("R", f"{POC_ISET_K}k 1%", "POC_ISET", "GND"),
                       ("R", "10k", "POC_INT_N", "+3V3"), ("C", "100n", "+3V3", "GND")])
    b.two("C", "1u 25V", "VCAM", "GND", 13.5, 12.0, size="0603")  # input capacitor, under U2
    # Power over coax, per ADI's GMSL2 hardware guide: 650 nH on the line, then 47 uH || 1.5 k to the
    # protected supply, all on the connector's layer; coupling capacitors rated well above the 12 V on the coax.
    for n in range(4):
        net, mid = f"GMSL{n}_COAX", f"CAM{n}_POC"
        x, gx = 1.3 + 6.4 * (n % 2), 12.7 + 2.1 * (n % 2)

        def y(v, upper=n > 1):
            return h - v if upper else v
        b.add(f"L{11 + n}", "L_POC", x + 2.31, y(1.95), {1: f"CAM{n}_PWR", 2: mid})
        b.add(f"L{21 + n}", "L_POC1", x + 1.51, y(4.5), {1: mid, 2: net})
        b.two("R", "1.5k", f"CAM{n}_PWR", mid, x + 3.9, y(4.5), side="top")
        b.two("C", "1u", f"CAM{n}_PWR", "GND", x + 5.45, y(4.5), side="top")
        b.two("C", "100n 50V", f"SIO{n}_P", net, gx, y(6.2), size="0402", side="top")
        b.two("C", "100n", f"SIO{n}_N", f"SIO{n}_T", gx, y(7.15), side="top")
        b.two("R", "49.9R", f"SIO{n}_T", "GND", gx, y(8.0), side="top")
    b.fiducials("top", [(16.0, 22.8), (37.4, 22.6), (30.0, 1.2)])
    b.fiducials("bottom", [(2.0, 2.0), (2.0, 22.0), (30.0, 12.0)])
    b.label = ("UNO-ADP-G", 20.0, 21.6, "top")
    # ADI maxima, four 6 Gbps links: 325 mA on VDD18 plus 70 mA for VTERM through the LDO; 725 mA at 1.0 V
    # through the buck is 0.17 A at 5 V
    b.j2_load = {"+1V8": 0.40, "+5V": 0.17, "+3V3": 0.05}
    # deserializer: CFG0 = 10 k to ground (ADI Table 7); power protector: ADDR low, /VY+ "A" option (ADI Table 1)
    b.i2c = {"U7": (0x57, "UNO_ADDR_EEPROM"), "U1": (0x27, "UNO_ADDR_DESER"), "U2": (0x28, None)}
    b.notes = ["Placement and nets only. Not routed. J20 to J23 take coax pigtails to panel connectors.",
               "VCAM is the camera supply, 3 to 15 V (12 V assumed)."]
    return b
