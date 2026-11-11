"""Camera adapter cards. Both plug into capture-board J2 and present four 2-lane CSI-2 ports."""
from model import BH, BW, Board, pinmap
import capture


def _card(slug, name, height, eeprom):
    y0 = (BH - height) / 2                          # strip centred on the capture board
    b = Board(slug, "camera-adapters", name, BW, height, layers=4, thickness=1.0, y0=y0)
    p1 = b.add("P1", "DF40_P", capture.J2_XY[0], capture.J2_XY[1] - y0, {"MP": "GND"}, rot=90, side="bottom")
    p1.mate = ("uno_capture", "J2")
    ex, ey = eeprom
    b.add("U7", "EEPROM", ex, ey, {1: "GND", 2: "GND", 3: "GND", 4: "GND", 5: "CAM_I2C0_SDA",
                                   6: "CAM_I2C0_SCL", 7: "GND", 8: "+3V3", 9: "GND"})
    b.row(ex - 0.8, ey + 2.4, [("C", "100n", "+3V3", "GND"), ("R", "0R", "ADP_PRSNT_N", "GND")], side="top")
    return b


def hdmi():
    """ADP-H: four Micro-HDMI sockets carrying CSI-2 over HDMI cables, one retimer per port."""
    h = 24.0        # four sockets plus the two screw holes do not fit in 18 mm
    b = _card("uno_adp_hdmi", "HDMI-cable adapter (ADP-H)", h, (29.0, h / 2))
    places = [(2.94, h / 2 - 6.95, 270, 12.0), (2.94, h / 2 + 6.95, 270, 12.0),
              (BW - 2.94, h / 2 - 6.95, 90, 35.5), (BW - 2.94, h / 2 + 6.95, 90, 35.5)]
    pulls = []
    for n, (x, y, rot, xr) in enumerate(places):
        cam = f"CAM{n}"
        b.add(f"J{10 + n}", "HDMI_D", x, y,
              {4: "GND", 7: "GND", 10: "GND", 13: "GND", 16: "GND", "SH": "GND", 19: "VCAM",
               6: cam + "_D1_P", 8: cam + "_D1_N", 9: cam + "_D0_P", 11: cam + "_D0_N",
               12: cam + "_CLK_P", 14: cam + "_CLK_N", 17: cam + "_SCL", 18: cam + "_SDA"}, rot=rot)
        u = f"U{1 + n}"
        b.add(u, "RETIMER", xr, y,
              {1: cam + "_D0_P", 2: cam + "_D0_N", 3: cam + "_D1_P", 4: cam + "_D1_N", 5: cam + "_CLK_P",
               6: cam + "_CLK_N", 7: "GND", 8: "GND", 9: "GND", 10: "GND", 11: "+1V8", 12: u + "_VREG",
               25: u + "_VREG", 28: u + "_RSTN", 29: "GND",
               24: f"CSI{n}_D0_P", 23: f"CSI{n}_D0_N", 22: f"CSI{n}_D1_P", 21: f"CSI{n}_D1_N",
               20: f"CSI{n}_CLK_P", 19: f"CSI{n}_CLK_N"})
        b.row(xr + (3.4 if xr < BW / 2 else -3.4), y - 0.9,
              [("C", "100n", "+1V8", "GND"), ("C", "100n", u + "_VREG", "GND"), ("C", "100n", u + "_RSTN", "GND")],
              side="top", per_row=1)
        pulls += [("R", "2.2k", cam + "_SCL", "+3V3"), ("R", "2.2k", cam + "_SDA", "+3V3")]
    mux = {1: "GND", 2: "GND", 13: "GND", 3: "+3V3", 8: "GND", 14: "CAM_I2C0_SCL", 15: "CAM_I2C0_SDA", 16: "+3V3"}
    for n in range(4):
        mux[4 + 2 * n], mux[5 + 2 * n] = f"CAM{n}_SDA", f"CAM{n}_SCL"
    b.add("U5", "I2CMUX", 21.5, h / 2, mux)
    b.row(18.4, h / 2 + 3.7, pulls + [("C", "100n", "+3V3", "GND")], side="top", per_row=5)
    b.add("TP1", "PAD2", 20.0, 2.0, {1: "VCAM"})
    b.add("TP2", "PAD2", 23.5, 2.0, {1: "GND"})
    b.two("C", "10u", "VCAM", "GND", 27.0, 2.0, size="0603", side="top")
    b.notes = ["Placement and nets only. Not routed. Sockets carry CSI-2, not HDMI: label them."]
    return b


def gmsl():
    """ADP-G: MAX96724 quad GMSL2 deserializer with power over coax."""
    h = 18.0
    b = _card("uno_adp_gmsl", "GMSL2 adapter (ADP-G)", h, (39.5, 5.0))
    des = {7: "+1V8", 21: "+1V8", 24: "+3V3", 30: "+1V2", 55: "+1V0", 56: "+1V0", 57: "GND",
           8: "DES_CAP_A", 20: "DES_CAP_B", 15: "DES_X1", 16: "DES_X2", 17: "DES_XRES",
           4: "DES_CFG0", 25: "DES_CFG1", 11: "CAM_RST_N", 1: "CAM_FSYNC_INT", 14: "DES_LOCK",
           28: "CAM_I2C0_SDA", 29: "CAM_I2C0_SCL", 26: "CAM_I2C1_SDA", 27: "CAM_I2C1_SCL"}
    # 4 x 2-lane mode: port n uses two data lanes and its own clock (ADI pin table)
    for n, (d0, d1, ck) in enumerate(((31, 35, 33), (37, 41, 39), (43, 47, 45), (49, 53, 51))):
        for lane, pin in (("D0", d0), ("D1", d1), ("CLK", ck)):
            des[pin], des[pin + 1] = f"CSI{n}_{lane}_P", f"CSI{n}_{lane}_N"
    for n, (p, m) in enumerate(((23, 22), (18, 19), (10, 9), (5, 6))):
        des[p], des[m] = f"SIO{n}_P", f"SIO{n}_N"
    b.add("U1", "DESER", 23.4, 9.0, des)
    b.add("Y1", "XTAL25", 18.8, 16.2, {1: "DES_X1", 3: "DES_X2", 2: "GND", 4: "GND"})
    b.row(21.3, 15.9, [("C", "12p", "DES_X1", "GND"), ("C", "12p", "DES_X2", "GND"),
                       ("R", "per data sheet", "DES_XRES", "GND"), ("R", "strap", "DES_CFG0", "GND"),
                       ("R", "strap", "DES_CFG1", "GND")], side="top")
    b.caps(18.8, 2.7, ["+1V8", "+1V8", "+3V3", "+1V2", "+1V0", "+1V0", "DES_CAP_A", "DES_CAP_B"], side="top")
    b.add("TP1", "TP", 29.5, 16.0, {1: "DES_LOCK"})

    b.add("U2", "POC_SW", 15.4, 9.0, {1: "GND", 5: "GND", 9: "GND", 12: "GND", 16: "GND", 21: "GND",
                                      2: "VCAM", 3: "VCAM", 4: "VCAM", 6: "CAM0_PWR", 20: "CAM1_PWR",
                                      7: "CAM2_PWR", 19: "CAM3_PWR", 10: "POC_ISET", 11: "+3V3",
                                      13: "CAM_I2C0_SDA", 14: "CAM_I2C0_SCL", 15: "+3V3", 17: "POC_INT_N"})
    b.row(14.9, 12.4, [("R", "per data sheet", "POC_ISET", "GND"), ("R", "10k", "POC_INT_N", "+3V3"),
                       ("C", "100n", "+3V3", "GND")], side="top")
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
    b.drawings.append((-14.3, -4.0, 14.0, 26.0, "quad mini-FAKRA (no footprint yet)"))
    b.notes = ["Placement and nets only. Not routed. Coax connector footprint and PoC values are open."]
    return b
