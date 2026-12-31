"""Camera adapter cards. Both plug into capture-board J2 and present four 2-lane CSI-2 ports."""
from model import BH, BW, Board, err

import capture

# MAX20087 current limit is 6 mA per kilohm on ISET, +/-8% (data sheet: 50 k gives 300 mA). It must stay
# inside the rating of the PoC filter (ADI circuit M-2L-300-01, 300 mA): 45.3 k gives 272 mA, 294 mA at most.
POC_ISET_K, POC_FILTER_MA = 45.3, 300


def _card(slug, name, height, eeprom, write_pad, vcam, side="top", passives=None, layers=4):
    y0 = (BH - height) / 2                          # strip centred on the capture board
    b = Board(slug, "camera-adapters", name, BW, height, layers=layers, thickness=1.0, y0=y0)
    b.vcam = vcam
    p1 = b.add("P1", "DF40_P", capture.J2_XY[0], capture.J2_XY[1] - y0, {"MP": "GND"}, rot=90, side="bottom")
    p1.mate = ("uno_capture", "J2")
    # Identity EEPROM at 0x57 (address pins high) so it cannot clash with a camera EEPROM at 0x50.
    # Write-protected unless the EE_WC pad is pulled to ground.
    ex, ey = eeprom
    b.add("U7", "EEPROM", ex, ey, {1: "+3V3", 2: "+3V3", 3: "+3V3", 4: "GND", 5: "CAM_I2C0_SDA",
                                   6: "CAM_I2C0_SCL", 7: "EE_WC", 8: "+3V3", 9: "GND"}, side=side)
    px, py, per_row = passives or (ex - 0.8, ey + 2.4, 2)
    b.row(px, py, [("C", "100n", "+3V3", "GND"), ("R", "0R", "ADP_PRSNT_N", "GND"),
                   ("R", "10k", "EE_WC", "+3V3")], side=side, per_row=per_row)
    b.add("TP9", "TP", *write_pad, {1: "EE_WC"}, side=side)
    return b


PLUG_ROW, PLUG_PITCH, PLUG_PAD = 1.355, 0.4, (0.66, 0.23)     # DF40C-80DP land pattern, as P1 lies: turned 90 degrees


def _p1_xy(b, n):
    """Board position of pin n of P1: odd pins in the row towards the short edge, pin 1 at the lower end."""
    p1 = next(p for p in b.parts if p.ref == "P1")
    return p1.x + (PLUG_ROW if n % 2 else -PLUG_ROW), p1.y - 7.8 + PLUG_PITCH * ((n - 1) // 2)


def rail_width(amps, outer, rise=20.0):
    """Width in mm of copper that carries `amps` with `rise` K (IPC-2221, tools/si_audit.py's own
    function, which is what the audit and the release gate measure a rail with), up to the next 0.05 mm."""
    import math
    import si_audit
    need = si_audit.rail_need(amps, rise)
    lo, hi = 0.05, 50.0
    for _ in range(50):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if si_audit.ampacity(mid, outer) < need else (lo, mid)
    return math.ceil(hi * 20 - 1e-9) / 20


def rail_vias(amps, drill=0.2, rise=20.0):
    """How many vias of that drill carry `amps` in parallel with `rise` K, by the audit's rating of a barrel."""
    import math
    import si_audit
    return math.ceil(si_audit.rail_need(amps, rise) / si_audit.via_ampacity(drill) - 1e-9)


def _strip(b, layer, net, amps, x0, y0, x1, y1):
    """One area of a supply path (Board.pours), refused if it is narrower than its current needs."""
    need = rail_width(amps, layer in ("F.Cu", "B.Cu"))
    if min(x1 - x0, y1 - y0) < need - 1e-9:
        err(f"{b.slug}: the {net} area on {layer} at ({x0}, {y0}) is {min(x1 - x0, y1 - y0):.2f} mm wide; {amps:g} A needs {need:g} mm")
    b.pours.append((layer, net, x0, y0, x1, y1))


def _plug_rail(b, net, width=0.6, span=None):
    """The pins of P1 that carry `net` as drawn copper on the plug's layer (Board.pours; tools/route.py
    lays it before the router runs): one area over the pads of each row, so every 0.3 A contact is in
    parallel, and a strip of `width` across the plug between the two rows (or from span[0] to span[1]
    in y). Left to the router the pins were a chain of 0.25 mm tracks. Returns (x0, y0, x1, y1) of the
    inner row's area: the rail leaves from it."""
    pins = [n for n, name in enumerate(capture.j2_pins(), 1) if name == net]
    box = {}
    for odd in (0, 1):
        mine = [n for n in pins if n % 2 == odd]
        if not mine or mine != list(range(mine[0], mine[-1] + 1, 2)):
            err(f"{b.slug}: the {net} pins of P1 are not one run in each row; the supply areas are out of date")
        (x, y0), (_, y1) = _p1_xy(b, mine[0]), _p1_xy(b, mine[-1])
        box[odd] = (x - PLUG_PAD[0] / 2, y0 - PLUG_PAD[1] / 2, x + PLUG_PAD[0] / 2, y1 + PLUG_PAD[1] / 2)
        b.pours.append(("B.Cu", net) + box[odd])
    y = (max(box[0][1], box[1][1]) + min(box[0][3], box[1][3])) / 2
    y0, y1 = span or (y - width / 2, y + width / 2)
    b.pours.append(("B.Cu", net, box[0][2], y0, box[1][0], y1))
    return box[0]


def hdmi():
    """ADP-H: four Micro-HDMI sockets carrying CSI-2 over HDMI cables, one retimer per port.
    Every cable line has ESD protection and every camera its own current-limited 5 V switch.

    Eight layers on the capture board's build, like the 12-camera card. A micro-HDMI socket's even
    pins sit in a second row behind the first, with 0.17 mm between pads, so each leaves through a
    via in the 0.59 mm strip between its pad and the socket body. Two of the 4-layer build's 0.45 mm
    vias do not fit side by side there at 0.4 mm pitch; the 0.25 mm via does (tools/route.py,
    ESCAPES), and the card then routes completely."""
    h = 24.0        # four sockets do not fit in 18 mm
    b = _card("uno_adp_hdmi", "HDMI-cable adapter (ADP-H)", h, (20.0, 19.0), (4.0, h / 2), vcam=12.0, layers=8)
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
        b.two("C", "100n", u + "_VREG", "GND",
              xr if abs(xr - capture.J2_XY[0]) > 1.75 else xr + 2.9, y)
        pulls += [("R", "2.2k", cam + "_SCL", "+3V3"), ("R", "2.2k", cam + "_SDA", "+3V3")]
        # camera power: 0.52 A limit per port (49.9k), on when the capture board's 3.3 V is up
        xs = 10.0 + 6.0 * n
        b.add(f"U{10 + n}", "SW5V", xs, h / 2, {1: cam + "_5V", 2: cam + "_ILIM", 3: "CAM_PWR_FAULT_N",
                                                4: "+3V3", 5: "GND", 6: "+5V_CAM", 7: "GND"}, side="bottom")
        b.row(xs - 0.8, h / 2 + 2.1, [("R", "49.9k", cam + "_ILIM", "GND"), ("C", "1u", cam + "_5V", "GND"),
                                      ("C", "100n", "+5V_CAM", "GND")])
    # TCA9546A: channel n is on pins (SDn, SCn) = (4, 5), (6, 7), (9, 10), (11, 12); pin 8 is ground
    mux = {1: "GND", 2: "GND", 13: "GND", 3: "+3V3", 8: "GND", 14: "CAM_I2C0_SCL", 15: "CAM_I2C0_SDA", 16: "+3V3"}
    for n, (sd, sc) in enumerate(((4, 5), (6, 7), (9, 10), (11, 12))):
        mux[sd], mux[sc] = f"CAM{n}_SDA", f"CAM{n}_SCL"
    b.add("U5", "I2CMUX", 20.0, h / 2, mux, rot=90)
    b.row(32.6, 10.6, pulls + [("C", "100n", "+3V3", "GND")], side="top", per_row=4)
    b.row(32.0, h / 2, [("R", "10k", "CAM_PWR_FAULT_N", "+3V3")])
    b.add("TP3", "TP", 32.0, 9.0, {1: "CAM_PWR_FAULT_N"}, side="bottom")
    # VCAM is 12 V, above the port switches' 6.5 V limit, so the card makes its own 5 V: TPS563200
    # (17 V in, 3 A), 3.3 uH, 22 uF out. R_top = 100k x (5 / 0.765 - 1) = 554k. The cell sits in the
    # band clear of the capture board's J3, which faces this card's lower edge across the 3.0 mm gap.
    b.buck12("U20", 16.0, 2.0, "+5V_CAM", "562k", "VCAM")
    b.add("TP1", "TP", 18.0, 1.35, {1: "VCAM"}, side="top")
    b.add("TP2", "TP", 20.1, 1.35, {1: "GND"}, side="top")
    b.fiducials("top", [(9.0, 12.0), (30.3, 12.0), (21.7, 22.9)])
    # the two at x 3.0 lie under the sockets: at x 5.0 their clear area covered the strip behind the
    # sockets' even pins, the only place those pins' escape vias fit
    b.fiducials("bottom", [(3.0, 4.0), (3.0, 20.0), (31.0, 21.0)])
    b.label = ("UNO-ADP-H", 5.6, 10.7, "top")
    # four retimers at 150 mW each (TI maximum-configuration figure); the 3.3 V parts are pull-ups and logic;
    # VCAM (12 V) feeds the local 5 V buck: four ports at their 0.52 A limit is 2.1 A at 5 V, 0.95 A at 12 V
    b.j2_load = {"+1V8": 0.34, "+3V3": 0.05, "VCAM": 0.95}
    # Both supply paths of an amp or more are drawn copper on the underside, with no layer change
    # (Board.pours; tools/route.py lays them before the router runs). Routed, VCAM was a 0.3 mm track
    # on In3 that heated 42 K, and the 5 V a pour the sizing could not always place (25 Nov audit).
    # VCAM, 0.95 A: from P1's sixteen pins across to x = 31, clear of the pins of the two sockets on
    # the top side (their ground pins get vias in their pads), down that strip, along the lower edge
    # and up to the buck's input capacitor and VIN pin from its outer side, so it never crosses the
    # 5 V; a via in the VCAM test pad where the run passes under it; a strip under the converter to
    # its enable pin (no current).
    x0, y0, x1, y1 = _plug_rail(b, "VCAM")
    amps = b.j2_load["VCAM"]
    for box in ((31.0, 16.8, x0, 17.3), (31.0, 0.6, 31.4, 17.3), (15.775, 0.6, 31.4, 1.0), (15.775, 0.6, 16.25, 6.125),
                (15.775, 6.125, 16.675, 7.075), (16.3, 5.0, 16.675, 6.125), (16.3, 4.4, 17.625, 5.0)):
        _strip(b, "B.Cu", "VCAM", amps, *box)
    b.pours += [("B.Cu", "VCAM", 17.625, 4.5, 18.25, 4.9), ("B.Cu", "VCAM", 17.95, 3.6, 18.25, 4.5),
                ("B.Cu", "VCAM", 17.95, 3.6, 19.9, 3.9)]
    b.vias.append(("VCAM", 18.0, 0.95))
    # +5V_CAM, 2.08 A with all four ports at their limit: from the inductor round the output capacitor
    # to a bus under the four port switches, and a tab up to each switch's input pin (0.52 A).
    for box in ((23.55, 3.075, 24.65, 5.75), (21.375, 5.2, 24.65, 5.75), (21.375, 5.2, 22.275, 9.6), (10.7, 9.6, 29.1, 10.4)):
        _strip(b, "B.Cu", "+5V_CAM", 4 * 0.52, *box)
    for n in range(4):
        x = 10.7 + 6.0 * n
        _strip(b, "B.Cu", "+5V_CAM", 0.52, x, 10.4, x + 0.375, 11.55)
        # on past the switch's other pins to its 100 nF capacitor (no current)
        b.pours += [("B.Cu", "+5V_CAM", x + 0.375, 11.15, x + 1.0, 11.55), ("B.Cu", "+5V_CAM", x + 0.6, 11.15, x + 1.0, 14.3),
                    ("B.Cu", "+5V_CAM", x + 1.0, 13.9, x + 1.51, 14.3)]
    # and down from the bus to the feedback divider's two parts on the rail (no current): the router
    # does not see an outer layer's areas, so every pad of a drawn rail has to be under one
    b.pours += [("B.Cu", "+5V_CAM", 19.55, 7.8, 20.01, 9.6), ("B.Cu", "+5V_CAM", 16.45, 7.8, 16.91, 9.6)]
    b.i2c = {"U7": (0x57, "UNO_ADDR_EEPROM"), "U5": (0x70, "UNO_ADDR_MUX")}
    b.notes = ["Placement and nets only. Not routed. Sockets carry CSI-2, not HDMI: label them.",
               "VCAM is 12 V from the compute board; U20 makes the 5 V the port switches need."]
    return b


def gmsl():
    """ADP-G: MAX96724 quad GMSL2 deserializer with power over coax. Four low-profile coax receptacles
    take pigtails that leave through the plug openings of the case, so both cards share one case.

    Six layers, 1.0 mm, built as the old 4-layer card plus two more ground planes: 嘉立创 paused
    orders of 4-layer boards with resin-plugged and capped via-in-pad on 22 Dec 2026, and the
    deserializer's 4.80 mm exposed pad has seven vias in it. F.Cu and B.Cu stay the only signal
    layers over the same 0.10 mm outer dielectric, so the 50 and 100 ohm widths are unchanged; the
    four inner layers are ground (model.PLANES), In1/In2 as before and In3/In4 their mirror, so the
    board is a symmetric build with 0.197 mm cores and no inner routing (handoff, 31 Dec 2026)."""
    h = 24.0        # same outline and edge strips as the HDMI card
    b = _card("uno_adp_gmsl", "GMSL2 adapter (ADP-G)", h, (36.6, 2.0), (32.0, 2.0), vcam=12.0, layers=6)
    b.keep = [(None, 9.2, 14.8)]         # the same tab of each short edge that the case grips on the HDMI card
    for n, (x, y) in enumerate(((4.1, 9.3), (8.6, 9.3), (4.1, 14.7), (8.6, 14.7))):
        b.add(f"J{20 + n}", "UFL", x, y, {1: f"GMSL{n}_COAX", 2: "GND"})
    b.dx, b.dy = -1.4, 3.0               # the deserializer block was laid out on an 18 mm card
    des = {7: "+1V8", 21: "+1V8", 24: "+3V3", 30: "+1V2", 55: "+1V0", 56: "+1V0", 57: "GND",
           8: "DES_CAP_A", 20: "DES_CAP_B", 15: "DES_X1", 16: "DES_X2", 17: "DES_XRES",
           4: "DES_CFG0", 25: "DES_CFG1", 11: "CAM_RST_N", 1: "CAM_FSYNC_INT",
           13: "DES_LOCK", 14: "DES_ERRB",          # default functions of MFP4 and MFP5
           28: "CAM_I2C0_SDA", 29: "CAM_I2C0_SCL", 26: "CAM_I2C1_SDA", 27: "CAM_I2C1_SCL"}
    # port A with two lanes (DA0, DA1, CKA) carries all four cameras on virtual channels, as on the
    # 12-camera card: camera port 0 goes straight to the processor, so every camera gets the direct path
    for lane, pin in (("D0", 31), ("D1", 35), ("CLK", 39)):
        des[pin], des[pin + 1] = f"CSI0_{lane}_P", f"CSI0_{lane}_N"
    for n, (p, m) in enumerate(((23, 22), (18, 19), (10, 9), (5, 6))):
        des[p], des[m] = f"SIO{n}_P", f"SIO{n}_N"
    b.add("U1", "DESER", 23.4, 9.0, des,
          nc={"2 3 12": "unused multifunction pin",
              "33 34 37 38 41 42 43 44 45 46 47 48 49 50 51 52 53 54": "CSI-2 output not used: one 2-lane port"})
    b.add("Y1", "XTAL25", 18.8, 16.2, {1: "DES_X1", 3: "DES_X2", 2: "GND", 4: "GND"})
    b.row(21.3, 15.9, [("C", "12p", "DES_X1", "GND"), ("C", "12p", "DES_X2", "GND"),
                       ("R", "402R 1%", "DES_XRES", "GND"),
                       ("R", "10k 1%", "DES_CFG0", "GND"),       # I2C address 0x27
                       ("R", "10k 1%", "DES_CFG1", "GND")],      # coax, GMSL2, 6 Gbps
          side="top")
    # Decoupling sits on the underside, directly beneath the deserializer: the top side around it is
    # left for the escape of its pins. Each CAP_VDD pin needs 2 x 100 nF + 10 uF (ADI component table).
    # The second row starts with the two CAP_VDD capacitors, so each pin's three stand in one column:
    # under the package the underside is the only layer they can be joined on (the top is its exposed
    # pad), and with the two 1.0 V capacitors between them one CAP_VDD capacitor was closed in on every route.
    b.caps(21.1, 7.6, ["+1V8", "+1V8", "+3V3", "+1V2", "DES_CAP_A", "DES_CAP_B", "+1V0", "+1V0"], per_row=4)
    b.caps(21.1, 10.0, ["DES_CAP_A", "DES_CAP_B"])
    b.caps(21.3, 11.2, ["DES_CAP_A", "DES_CAP_B"], value="10u", size="0402")
    b.add("TP1", "TP", 29.5, 16.0, {1: "DES_LOCK"})
    b.add("TP4", "TP", 29.5, 13.7, {1: "DES_ERRB"})
    b.buck("U3", 30.6, 2.0, "+1V0", "66.5k", "+3V3", "", side="top")
    b.add("U4", "LDO12", 32.0, 14.6, {1: "+1V2", 2: "GND", 3: "+1V8", 4: "+1V8", 5: "GND"})
    b.row(34.0, 14.1, [("C", "1u", "+1V8", "GND"), ("C", "1u", "+1V2", "GND")], side="top", size="0402",
          per_row=1, dy=1.05)
    b.add("TP2", "TP", 32.0, 10.5, {1: "VCAM"})
    b.add("TP3", "TP", 35.4, 10.5, {1: "GND"})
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
    # Camera supply, 1.18 A, as drawn copper on the underside: from P1's sixteen pins along the free
    # band above the deserializer's capacitors to the protector's input capacitor under U2, and three
    # vias up to its VCAM pins. Routed, it was a 0.25 mm track that changed side through one via and
    # heated 52 K in the 25 Nov audit. One more via in the band is where the router picks the rail up for the VCAM test pad.
    x0, y0, x1, y1 = _plug_rail(b, "VCAM")
    b.pours += [("B.Cu", "VCAM", 10.5, y1 - 1.6, x0, y1 - 1.1), ("B.Cu", "VCAM", 10.5, 12.7, 11.0, y1 - 1.6),
                ("B.Cu", "VCAM", 10.5, 11.3, 13.175, 12.7), ("F.Cu", "VCAM", 10.45, 11.35, 11.875, 12.65)]
    b.vias += [("VCAM", 10.75, y) for y in (11.5, 12.0, 12.5)] + [("VCAM", 26.6, round(y1 - 1.35, 3))]
    b.fiducials("top", [(16.0, 22.8), (37.4, 22.6), (30.0, 1.2)])
    b.fiducials("bottom", [(2.0, 2.0), (2.0, 22.0), (30.0, 12.0)])
    b.label = ("UNO-ADP-G", 20.0, 21.6, "top")
    # ADI maxima, four 6 Gbps links: 325 mA on VDD18 plus 70 mA for VTERM through the LDO; 725 mA at 1.0 V
    # through the buck is 0.17 A at 5 V. Four cameras at the 45.3k current limit pull 1.18 A from VCAM.
    b.j2_load = {"+1V8": 0.40, "+5V": 0.17, "+3V3": 0.05, "VCAM": 1.18}
    # deserializer: CFG0 = 10 k to ground (ADI Table 7); power protector: ADDR low, /VY+ "A" option (ADI Table 1)
    b.i2c = {"U7": (0x57, "UNO_ADDR_EEPROM"), "U1": (0x27, "UNO_ADDR_DESER"), "U2": (0x28, "UNO_ADDR_POC")}
    b.notes = ["Placement and nets only. Not routed. J20 to J23 take coax pigtails to panel connectors.",
               "VCAM is 12 V from the compute board, on J2's own pins; no supply lead."]
    return b


def _gmsl12_supply(b):
    """The 12-camera card's two supply paths of an amp or more, as drawn copper (Board.pours,
    Board.vias; tools/route.py lays them before the router runs). Routed, both were 0.25 mm tracks on
    an inner layer: the camera supply would have fused and the 5 V heated 46 K (25 Nov audit).

    VCAM, 3.53 A for twelve cameras, has the In4 plane (model.PLANES): P1's sixteen pins and the
    block between its rows on the underside, five vias in that block into the plane (clear of L41's
    pads on the top side), and two vias up to each power protector's three VCAM pins, beside them
    where neither a top-side coax receptacle nor an inductor is above.
    +5V, 0.86 A for the two bucks: P1's four pins, two vias, a strip on In5 (between the VCAM plane
    and a ground plane, so beside no signal layer) to two vias at each buck's input capacitor, and
    on the underside from the capacitor to the converter's VIN pin."""
    cams, each = b.j2_load["VCAM"], b.j2_load["VCAM"] / 3
    _plug_rail(b, "VCAM", span=(16.2, 19.0))
    ys = [16.6 + 0.5 * i for i in range(rail_vias(cams))]
    if ys[-1] + 0.225 > 19.0:
        err(f"uno_adp_gmsl12: {len(ys)} VCAM vias do not fit between P1's rows")
    b.vias += [("VCAM", 35.8, y) for y in ys]
    for (vx, vys), bars in ((((21.9, (18.9, 19.45))), [(21.6, 18.75, 23.175, 19.7), (22.575, 19.7, 23.175, 20.05)]),
                            ((11.4, (17.95, 18.5)), [(11.1, 17.7, 11.95, 19.7), (11.95, 18.75, 12.775, 20.05)]),
                            ((0.95, (18.9, 19.45)), [(0.6, 18.75, 2.275, 20.05)])):
        if len(vys) < rail_vias(each):
            err(f"uno_adp_gmsl12: {len(vys)} vias at a power protector; {each:.2f} A needs {rail_vias(each)}")
        b.vias += [("VCAM", vx, y) for y in vys]
        b.pours += [("B.Cu", "VCAM") + bar for bar in bars]
    amps = b.j2_load["+5V"]
    _plug_rail(b, "+5V", span=(14.485, 15.35))
    b.vias += [("+5V", x, 15.05) for x in (35.75, 36.3)]
    _strip(b, "In5.Cu", "+5V", amps, 0.9, 14.8, 36.6, 15.4)
    for x, share in ((12.475, 0.34), (1.975, 0.52)):       # C56 and C52, the input capacitors of the 1.8 V and the 1.0 V buck
        # 15.14: the one height between a filter resistor's pad and an inductor's on the top side
        b.vias += [("+5V", x, 15.14), ("+5V", x - 0.725, 15.14)]
        b.pours.append(("B.Cu", "+5V", x - 0.975, 14.425, x + 0.45, 15.375))
        # from the capacitor under the converter, between its two rows of pins, to its VIN pin: the
        # router does not see an outer layer's areas, so the pin has to be under one
        for box in ((x - 0.45, 14.425, x + 0.875, 14.8), (x + 0.475, 12.325, x + 0.875, 14.8), (x + 0.475, 12.325, x + 1.8, 12.575)):
            _strip(b, "B.Cu", "+5V", share, *box)
    if rail_vias(amps) > 2:
        err(f"uno_adp_gmsl12: {amps} A of +5V needs {rail_vias(amps)} vias at each layer change; two are drawn")


def gmsl12():
    """ADP-G12: twelve GMSL2 cameras. Three MAX96724 each aggregate their four cameras onto one 2-lane
    CSI-2 port (virtual channels 0 to 3), so three of the capture board's four ports carry twelve cameras.
    Coax side on top (faces the case floor): twelve receptacles with their PoC filters. Chip side on the
    bottom (faces the capture board): deserializers, power protectors and the card's own regulators.

    Eight layers on the capture board's build (0.25 mm vias on 0.10 mm drills), not the other cards'
    four: 495 connections on two fully populated sides do not route on the 4-layer rules. Routed on
    them it stays about 100 connections short however long the router runs, because a 0.45 mm via
    with its 0.2 mm hole clearance finds no room between the parts; two more layers alone change
    nothing, and a smaller via on the standard build breaks the hole-clearance rule."""
    h = 24.0
    b = _card("uno_adp_gmsl12", "12-camera GMSL2 adapter (ADP-G12)", h, (36.3, 22.65), (33.02, 8.0), vcam=12.0,
              side="bottom", passives=(33.3, 20.7, 1), layers=8)
    b.keep = [(None, 9.2, 14.8)]         # same tab of each short edge as the other cards
    b.cameras = 12
    if POC_ISET_K * 6 * 1.08 > POC_FILTER_MA:
        err(f"uno_adp_gmsl12: camera current limit can reach {POC_ISET_K * 6 * 1.08:.0f} mA, PoC filter is rated {POC_FILTER_MA} mA")
    # CFG0 dividers for three I2C addresses (ADI Table 7): 0x27, 0x2E, 0x4E as 7-bit
    cfg0 = [[("R", "10k 1%", "CFG0", "GND")],
            [("R", "80.6k 1%", "+3V3", "CFG0"), ("R", "20.5k 1%", "CFG0", "GND")],
            [("R", "68.1k 1%", "+3V3", "CFG0"), ("R", "32.4k 1%", "CFG0", "GND")]]
    for k, cx in enumerate((6.4, 16.9, 27.3)):
        d, rail18 = f"DES{k}", "+1V8" if k == 0 else "+1V8_L"       # the first chip uses J2's 1.8 V, the others the buck
        des = {7: rail18, 21: rail18, 24: "+3V3", 30: "+1V2", 55: "+1V0", 56: "+1V0", 57: "GND",
               8: d + "_CAP_A", 20: d + "_CAP_B", 15: d + "_X1", 16: d + "_X2", 17: d + "_XRES",
               4: d + "_CFG0", 25: d + "_CFG1", 11: "CAM_RST_N", 1: "CAM_FSYNC_INT",
               28: "CAM_I2C0_SDA", 29: "CAM_I2C0_SCL", 26: "CAM_I2C1_SDA", 27: "CAM_I2C1_SCL"}
        # port A with two lanes: DA0, DA1 and clock CKA carry all four cameras of this chip
        for lane, pin in (("D0", 31), ("D1", 35), ("CLK", 39)):
            des[pin], des[pin + 1] = f"CSI{k}_{lane}_P", f"CSI{k}_{lane}_N"
        for n, (p, m) in enumerate(((23, 22), (18, 19), (10, 9), (5, 6))):
            des[p], des[m] = f"SIO{4 * k + n}_P", f"SIO{4 * k + n}_N"
        b.add(f"U{1 + k}", "DESER", cx, 6.45, des, side="bottom",
              nc={"2 3 12": "unused multifunction pin",
                  # They used to join the three chips' pins and end nowhere: no pull-up, no test pad, no
                  # connector pin. The driver reads lock from the registers (links_locked).
                  "13 14": "LOCK and ERRB not brought out: nothing on the card reads them; lock and errors are read over I2C",
                  "33 34 37 38 41 42 43 44 45 46 47 48 49 50 51 52 53 54": "CSI-2 output not used: one 2-lane port per chip"})
        # each CAP_VDD pin needs 2 x 100 nF + 10 uF (ADI external component table)
        b.caps(cx + 1.3, 11.6, [rail18, rail18, "+3V3", "+1V2", "+1V0", "+1V0", d + "_CAP_A", d + "_CAP_B",
                                d + "_CAP_A", d + "_CAP_B"], per_row=3)
        b.caps(cx + 1.8, 15.4, [d + "_CAP_A", d + "_CAP_B"], value="10u", size="0402")
        b.add(f"Y{1 + k}", "XTAL25", cx + 3.3, 17.7, {1: d + "_X1", 3: d + "_X2", 2: "GND", 4: "GND"}, side="bottom")
        straps = [(kind, value, a.replace("CFG0", d + "_CFG0"), c.replace("CFG0", d + "_CFG0")) for kind, value, a, c in cfg0[k]]
        b.row(cx + 1.3, 20.0, [("C", "12p", d + "_X1", "GND"), ("C", "12p", d + "_X2", "GND"),
                               ("R", "402R 1%", d + "_XRES", "GND")] + straps
              + [("R", "10k 1%", d + "_CFG1", "GND")], per_row=3)              # CFG1: coax, GMSL2, 6 Gbps
        # power protector: three I2C addresses from the ADDR pin and the order code (ADI Table 1)
        b.add(f"U{4 + k}", "POC_SWB" if k == 2 else "POC_SW", cx - 2.5, 19.4,
              {1: "GND", 5: "GND", 9: "GND", 12: "GND", 21: "GND", 16: "+3V3" if k == 1 else "GND",
               2: "VCAM", 3: "VCAM", 4: "VCAM", 6: f"CAM{4 * k}_PWR", 20: f"CAM{4 * k + 1}_PWR",
               7: f"CAM{4 * k + 2}_PWR", 19: f"CAM{4 * k + 3}_PWR", 10: f"POC{k}_ISET", 11: "+3V3",
               13: "CAM_I2C0_SDA", 14: "CAM_I2C0_SCL", 15: "+3V3", 17: "POC_INT_N"},
              side="bottom", nc={"8 18": "N.C. (data sheet)"})
        b.row(cx + 1.3, 21.8, [("R", f"{POC_ISET_K}k 1%", f"POC{k}_ISET", "GND"),
                               ("R", "10k", "POC_INT_N", "+3V3") if k == 0 else ("C", "100n", "+3V3", "GND"),
                               ("C", "100n", "+3V3", "GND")])
        b.two("C", "1u 25V", "VCAM", "GND", cx - 1.0, 0.9, size="0402")       # 0402: it sits under a flat-cable connector
    b.buck("U8", 1.15, 11.3, "+1V0", "66.5k", "+3V3", "")                       # 2.2 A worst case for three cores
    b.buck("U9", 11.65, 11.3, "+1V8_L", "200k", "+3V3", "")                     # two chips' analogue supply and the LDO
    b.add("U10", "LDO12", 23.8, 12.5, {1: "+1V2", 2: "GND", 3: "+1V8_L", 4: "+1V8_L", 5: "GND"}, side="bottom")
    b.row(25.8, 12.0, [("C", "1u", "+1V8_L", "GND"), ("C", "1u", "+1V2", "GND")], size="0402", per_row=1, dy=1.1)
    # VCAM now arrives on the plug's own pins, so these are probe pads, not solder points
    b.add("TP2", "TP", 33.0, 1.1, {1: "VCAM"}, side="bottom")
    b.add("TP3", "TP", 35.3, 1.1, {1: "GND"}, side="bottom")

    # Top: twelve identical cells in two rows, coax receptacle at the long edge, PoC filter behind it
    # (ADI circuit M-2L-300-01: 650 nH on the line, then 47 uH || 1.5 k to the protected supply).
    for c in range(12):
        x0, upper = 1.7 + 6.2 * (c % 6), c >= 6

        def y(v, upper=upper):
            return h - v if upper else v
        net, mid, pwr = f"GMSL{c}_COAX", f"CAM{c}_POC", f"CAM{c}_PWR"
        b.add(f"J{20 + c}", "UFL", x0 + 3.1, y(2.8), {1: net, 2: "GND"})
        b.add(f"L{30 + c}", "L_POC", x0 + 3.1, y(7.2), {1: pwr, 2: mid})
        b.add(f"L{50 + c}", "L_POC1", x0 + 1.9, y(9.8), {1: mid, 2: net})
        # Camera 2's pair stands 0.6 mm further out than the others': at x0 + 4.5 its capacitor lay over
        # the 3.3 V pin (24) of the middle deserializer on the other side, and over the spot 0.64 mm
        # inside the part where the other two deserializers have that pin's via. With no room for
        # the via, the pin was the card's one open connection on every route to 2 Dec.
        dx = 0.6 if c == 2 else 0.0
        b.two("R", "1.5k", pwr, mid, x0 + 4.5 + dx, y(9.4), side="top")
        b.two("C", "1u", pwr, "GND", x0 + 4.5 + dx, y(10.3), side="top")
        b.two("C", "100n 50V", f"SIO{c}_P", net, x0 + 1.6, y(11.1), size="0402", side="top")
        b.two("C", "100n", f"SIO{c}_N", f"SIO{c}_T", x0 + 3.6, y(11.15), side="top")
        b.two("R", "49.9R", f"SIO{c}_T", "GND", x0 + 5.2, y(11.15), side="top")
    b.fiducials("top", [(0.9, 3.0), (0.9, 21.0), (26.12, 2.8)])
    b.fiducials("bottom", [(2.2, 0.9), (30.5, 0.9), (33.0, 18.5)])
    # ADI maxima for three chips at 6 Gbps: 1.0 V core 2.2 A and the local 1.8 V rail 0.79 A, both through
    # bucks from 5 V (0.52 A + 0.34 A); the first chip's 1.8 V comes from J2 as on the 4-camera card
    b.j2_load = {"+1V8": 0.40, "+5V": 0.86, "+3V3": 0.08, "VCAM": 3.53}
    _gmsl12_supply(b)
    b.i2c = {"U7": (0x57, "UNO_ADDR_EEPROM"), "U1": (0x27, "UNO_ADDR_DESER"), "U2": (0x2E, "UNO_ADDR_DESER_B"),
             "U3": (0x4E, "UNO_ADDR_DESER_C"), "U4": (0x28, "UNO_ADDR_POC"), "U5": (0x29, "UNO_ADDR_POC_B"),
             "U6": (0x2A, "UNO_ADDR_POC_C")}
    b.notes = ["Placement and nets only. Not routed. Twelve coax pigtails on J20 to J31.",
               "Each deserializer sends four cameras down one 2-lane CSI-2 port; needs 1.5 Gbps per lane."]
    return b
