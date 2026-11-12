"""Camera adapter cards. Both plug into capture-board J2 and present four 2-lane CSI-2 ports."""
from model import BH, BW, Board
import capture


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
    h = 24.0        # four sockets plus the two screw holes do not fit in 18 mm
    b = _card("uno_adp_hdmi", "HDMI-cable adapter (ADP-H)", h, (20.0, 19.0), (4.0, h / 2), vcam=5.0)
    b.keep = [(None, 9.6, 14.4)]         # the tab between the two sockets at each end
    places = [(2.94, h / 2 - 6.95, 270, 14.5, 10.3), (2.94, h / 2 + 6.95, 270, 14.5, 10.3),
              (BW - 2.94, h / 2 - 6.95, 90, BW - 14.5, BW - 10.3), (BW - 2.94, h / 2 + 6.95, 90, BW - 14.5, BW - 10.3)]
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
    b.fiducials("top", [(9.0, 12.0), (30.3, 12.0), (25.5, 23.2)])
    b.fiducials("bottom", [(5.0, 4.0), (5.0, 20.0), (31.0, 21.0)])
    b.label = ("UNO-ADP-H", 5.6, 10.7, "top")
    b.notes = ["Placement and nets only. Not routed. Sockets carry CSI-2, not HDMI: label them.",
               "VCAM must be 5 V (6.5 V absolute limit of the port switches)."]
    return b


def gmsl():
    """ADP-G: MAX96724 quad GMSL2 deserializer with power over coax."""
    h = 18.0
    b = _card("uno_adp_gmsl", "GMSL2 adapter (ADP-G)", h, (35.8, 5.0), (36.2, 1.6), vcam=12.0)
    b.keep = [(None, 6.6, 11.4)]         # the gap between the two pairs of coax filters
    b.dx = -3.7                          # everything below was laid out before the screw strips went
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
    b.caps(18.8, 2.7, ["+1V8", "+1V8", "+3V3", "+1V2", "+1V0", "+1V0", "DES_CAP_A", "DES_CAP_B"], side="top")
    # each CAP_VDD pin needs 2 x 100 nF + 10 uF (ADI external component table)
    b.caps(18.8, 1.8, ["DES_CAP_A", "DES_CAP_B"], side="top")
    b.caps(22.3, 1.75, ["DES_CAP_A", "DES_CAP_B"], value="10u", size="0402", side="top")
    b.add("TP1", "TP", 29.5, 16.0, {1: "DES_LOCK"})
    b.add("TP4", "TP", 29.5, 13.7, {1: "DES_ERRB"})

    b.add("U2", "POC_SW", 15.4, 9.0, {1: "GND", 5: "GND", 9: "GND", 12: "GND", 16: "GND", 21: "GND",
                                      2: "VCAM", 3: "VCAM", 4: "VCAM", 6: "CAM0_PWR", 20: "CAM1_PWR",
                                      7: "CAM2_PWR", 19: "CAM3_PWR", 10: "POC_ISET", 11: "+3V3",
                                      13: "CAM_I2C0_SDA", 14: "CAM_I2C0_SCL", 15: "+3V3", 17: "POC_INT_N"},
          nc={"8 18": "N.C. (data sheet)"})
    b.row(14.9, 12.4, [("R", "49.9k", "POC_ISET", "GND"),         # 0.3 A per camera
                       ("R", "10k", "POC_INT_N", "+3V3"), ("C", "100n", "+3V3", "GND")], side="top")
    b.two("C", "1u 25V", "VCAM", "GND", 15.4, 9.0, size="0603")   # input capacitor, under U2
    for n, y in enumerate((1.7, 5.0, 13.0, 16.3)):
        coax = f"GMSL{n}_COAX"
        b.add(f"L{11 + n}", "L_POC", 7.2, y, {1: f"CAM{n}_PWR", 2: coax})
        b.row(10.3, y + 0.45, [("C", "100n", f"SIO{n}_P", coax), ("C", "100n", f"SIO{n}_N", f"SIO{n}_T"),
                               ("R", "49.9R", f"SIO{n}_T", "GND")], side="top")
        b.row(10.3, y - 0.45, [("C", "1u", f"CAM{n}_PWR", "GND")], side="top")
    b.buck("U3", 30.6, 2.0, "+1V0", "66.5k", "+3V3", "", side="top")
    b.add("U4", "LDO12", 32.0, 14.6, {1: "+1V2", 2: "GND", 3: "+1V8", 4: "+1V8", 5: "GND"})
    b.row(34.0, 14.1, [("C", "1u", "+1V8", "GND"), ("C", "1u", "+1V2", "GND")], side="top", size="0402",
          per_row=1, dy=1.05)
    b.add("TP2", "PAD2", 32.0, 10.5, {1: "VCAM"})
    b.add("TP3", "PAD2", 35.4, 10.5, {1: "GND"})
    b.dx = 0.0
    b.fiducials("top", [(3.5, 9.0), (36.5, 15.5), (11.9, 14.9)])
    b.fiducials("bottom", [(5.0, 4.0), (5.0, 14.0), (28.0, 9.0)])
    b.label = ("UNO-ADP-G", 30.6, 12.6, "top")
    b.drawings.append((-14.3, -4.0, 14.0, 26.0, "quad mini-FAKRA (no footprint yet)"))
    b.notes = ["Placement and nets only. Not routed. Coax connector footprint and PoC values are open.",
               "VCAM is the camera supply, 3 to 15 V (12 V assumed)."]
    return b
