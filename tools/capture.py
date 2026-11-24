"""Capture board: FPGA pin plan, connector pinouts and every part with its nets."""
import csv
import os

from model import ADP_H, ADP_Y0, BH, BW, ROOT, Board, err, pairs, pinmap, rows

PINOUT = os.path.join(ROOT, "vendor", "lattice_FPGA-SC-02022_certuspro-nx-100k_pinout.csv")


# ---- FPGA pin plan (LFCPNX-100, ASG256) -----------------------------------
def load_pinout(package="ASG256"):
    """Vendor file -> ([(function, ball)] for all 256 balls, {pad: details} for user I/O)."""
    rows = [r for r in csv.reader(open(PINOUT, encoding="utf-8"))
            if r and not r[0].startswith("#") and any(x.strip() for x in r)]
    col = [h.strip() for h in rows[0]].index(package)
    balls, pads = [], {}
    for r in rows[1:]:
        if len(r) > col and r[col].strip() not in ("-", ""):
            balls.append((r[1].strip(), r[col].strip()))
            pads[r[1].strip()] = dict(ball=r[col].strip(), bank=r[3].strip(), dual=r[4].strip())
    return balls, pads


BALLS, PADS = load_pinout()
if len(BALLS) != 256:
    err(f"FPGA: {len(BALLS)} balls in the vendor file, expected 256")

# Bank 5 must be 1.2 V: MIPI D-PHY with low-power mode needs it (data sheet 3.12.6).
BANK_V = {"0": 3.3, "1": 3.3, "2": 1.8, "6": 3.3, "7": 3.3, "3": 1.8, "4": 1.8, "5": 1.2}
RESERVED = {  # configuration and JTAG pads
    "PT136A": "CFG_MCLK", "PT138A": "CFG_MCSN", "PT138B": "CFG_MOSI_D0", "PT140A": "CFG_MISO_D1",
    "PT140B": "CFG_D2", "PT142A": "CFG_D3", "PT136B": "CFG_DONE", "PT134B": "CFG_PROGRAMN",
    "PT134A": "CFG_INITN", "PR13A": "JTAG_TCK", "PR10B": "JTAG_TDO", "PR8B": "JTAG_TDI",
    "PR6B": "JTAG_TMS",
}
ALLOC = {}  # pad -> (net, io_standard, note)


def put(pad, net, std, note=""):
    if pad not in PADS:
        err(f"FPGA: pad {pad} not in the ASG256 package")
    elif pad in ALLOC or pad in RESERVED:
        err(f"FPGA: pad {pad} allocated twice ({net})")
    else:
        ALLOC[pad] = (net, std, note)


def pair(base, net, std, note=""):
    put(base + "A", net + "_P", std, note)
    put(base + "B", net + "_N", std, note)


def bank_pads(banks, prefix):
    pads = [p for p in PADS if PADS[p]["bank"] in banks and p.startswith(prefix) and p not in RESERVED]
    return sorted(pads, key=lambda p: (PADS[p]["bank"], int(p[2:-1]), p[-1]))


def fill(pads, nets, std, what):
    if len(nets) > len(pads):
        err(f"FPGA: {what} needs {len(nets)} pads, has {len(pads)}")
    for pad, net in zip(pads, nets):
        put(pad, net, std)
    return pads[len(nets):]


# No camera port touches the FPGA: all four run from J2 straight to J1 and into the processor's own camera
# inputs (hardware image pipeline, frames in DMA buffers). Bank 5 keeps only the two spare pairs.
CSI = {}
for n, (clk, d0, d1) in CSI.items():
    if "PCLK" not in PADS[clk + "A"]["dual"]:
        err(f"FPGA: CSI{n} clock pair {clk} is not clock capable")
    pair(clk, f"CSI{n}_CLK", "MIPI_DPHY")
    pair(d0, f"CSI{n}_D0", "MIPI_DPHY")
    pair(d1, f"CSI{n}_D1", "MIPI_DPHY")
pair("PB26", "ADP_SPARE0", "SLVS/LVCMOS12H", "spare to J2")
pair("PB28", "ADP_SPARE1", "SLVS/LVCMOS12H", "spare to J2")

# Banks 3 and 4 (1.8 V): CAN, on-board IMU, ultrasonic echo, board management.
nets18 = [f"CAN{i}_{s}" for i in range(10) for s in ("TXD", "RXD")] + ["CAN_STB_A", "CAN_STB_B"]
nets18 += ["IMU0_SCLK", "IMU0_MOSI", "IMU0_MISO", "IMU0_CS_N", "IMU0_INT1", "IMU0_CLKIN",
           "IMU0_AUX_SCL", "IMU0_AUX_SDA", "MAG_INT", "BARO_INT"]
nets18 += [f"US{i}_ECHO" for i in range(12)]
nets18 += ["ADP_PRSNT_N", "SENS_EN", "SENS_FAULT_N"]
for i, pad in enumerate(fill(bank_pads(("3", "4"), "PB"), nets18, "LVCMOS18H", "banks 3/4")):
    put(pad, "SPI_MISO", "LVCMOS18H", "to compute board; also on a test pad")       # the one spare 1.8 V pad

# Bank 7 (3.3 V): UART, RS-485 driver enables, GPIO0-5.
nets7 = [f"UART{i}_{s}" for i in range(8) for s in ("TXD", "RXD")]
nets7 += [f"RS485_DE{i}" for i in range(4, 8)] + [f"GPIO{i}" for i in range(6)]
if fill(bank_pads(("7",), "PL"), nets7, "LVCMOS33", "bank 7"):
    err("FPGA: bank 7 has unallocated pads")

# Bank 1 (3.3 V): clock, ultrasonic triggers, external IMU, GPIO6-7.
put("PR31A", "CLK25_TCXO", "LVCMOS33", "PCLKT1_0, 25 MHz TCXO")
nets1 = [f"US{i}_TRIG" for i in range(12)]
nets1 += ["IMU1_SCLK_SCL", "IMU1_MOSI_SDA", "IMU1_MISO_RXD", "IMU1_CS_TXD", "IMU1_INT", "IMU1_SYNC",
          "GPIO6", "GPIO7"]
if fill([p for p in bank_pads(("1",), "PR") if p != "PR31A"], nets1, "LVCMOS33", "bank 1"):
    err("FPGA: bank 1 has unallocated pads")

for pad, net, std, note in (
        ("PR42A", "PPS_IN", "LVCMOS18", "PCLKT2_0, from compute board"),
        ("PR42B", "PPS_OUT", "LVCMOS18", "to compute board"),
        ("PR44A", "SPI_SCLK", "LVCMOS18", "from compute board, up to 20 MHz"),
        ("PR44B", "SPI_MOSI", "LVCMOS18", "from compute board"),
        ("PR46A", "SPI_CS_N", "LVCMOS18", "from compute board"),
        ("PR46B", "HOST_IRQ_N", "LVCMOS18", "alert to compute board"),
        ("PL42A", "CAM_I2C0_SCL", "LVCMOS33", "open drain"), ("PL42B", "CAM_I2C0_SDA", "LVCMOS33", "open drain"),
        ("PL44A", "CAM_I2C1_SCL", "LVCMOS33", "open drain"), ("PL44B", "CAM_I2C1_SDA", "LVCMOS33", "open drain"),
        ("PL46A", "CAM_RST_N", "LVCMOS33", ""), ("PL46B", "CAM_FSYNC_INT", "LVCMOS33", "frame sync / interrupt"),
        ("PT142B", "LED_STATUS", "LVCMOS33", "")):
    put(pad, net, std, note)

# The SerDes is not used: with the video gone the sensors need a few Mbit/s, which SPI carries. That
# leaves the processor's PCIe port to the AI accelerator.
SERDES = {}
RAIL = {"VCC": "+1V0", "VCCECLK": "+1V0", "VCCAUX": "+1V8", "VCCAUXA": "+1V8", "VCCAUXH3": "+1V8",
        "VCCAUXH4": "+1V8", "VCCAUXH5": "+1V8", "VCCADC18": "+1V8", "VCCAUXSDQ0": "+1V8_SD",
        "VCCSDCK": "+1V0_SD", "VCCIO0": "+3V3", "VCCIO1": "+3V3", "VCCIO2": "+1V8", "VCCIO3": "+1V8",
        "VCCIO4": "+1V8", "VCCIO5": "+1V2", "VCCIO6": "+3V3", "VCCIO7": "+3V3",
        "VSS": "GND", "VSSSDQ": "GND", "VSSADC": "GND"}
UNUSED = [p for p in PADS if PADS[p]["bank"] in BANK_V and p[:2] in ("PT", "PR", "PL", "PB")
          and p not in ALLOC and p not in RESERVED]


def ball_net(function):
    """Net on an FPGA ball, by its vendor function name ('' = not connected)."""
    if function in ALLOC:
        return ALLOC[function][0]
    for table in (RESERVED, SERDES, RAIL):
        if function in table:
            return table[function]
    if function.startswith("VCCPLLSD"):
        return "+1V8_SD"
    if function.startswith("VCCSD"):
        return "+1V0_SD"
    if function.startswith("ADC_"):
        return "GND"                       # unused ADC inputs and references: tie to ground (data sheet)
    if function == "JTAG_EN" or function.endswith(("_REXT", "_REFRET")):
        return function                    # strap and SerDes reference pins, wired in build()
    return ""


def ball_open(function):
    """Why an FPGA ball without a net may stay open."""
    if function in UNUSED:
        return "unused user I/O"
    if function.startswith("SD_EXT"):
        return "unused shared SerDes reference clock input"
    if function[:2] == "SD" and function[4:7] in ("TXD", "RXD") or function.startswith("SDQ0_REFCLK"):
        return "SerDes not used: the link to the compute board is SPI"
    return ""


used = [v[0] for v in ALLOC.values()]
for name, n, sigs in (("UART", 8, ("TXD", "RXD")), ("CAN", 10, ("TXD", "RXD")), ("US", 12, ("TRIG", "ECHO"))):
    for i in range(n):
        for s in sigs:
            if f"{name}{i}_{s}" not in used:
                err(f"FPGA: missing {name}{i}_{s}")
for pad, (net, std, _) in ALLOC.items():
    volts = BANK_V[PADS[pad]["bank"]]
    need = {"MIPI_DPHY": 1.2, "LVCMOS33": 3.3, "LVCMOS18": 1.8, "LVCMOS18H": 1.8}.get(std)
    if need and need != volts:
        err(f"FPGA: {net} is {std} on a {volts} V bank")
    if net.endswith("_P") and ALLOC.get(pad[:-1] + "B", ("",))[0] != net[:-2] + "_N":
        err(f"FPGA: {net} has no _N partner on the same pair")


def fpga_rows():
    rows = []
    for function, ball in BALLS:
        if function in PADS and (function in ALLOC or function in RESERVED or function in UNUSED):
            bank = PADS[function]["bank"]
            net, std, note = ALLOC.get(function, (RESERVED.get(function, "NC"), "LVCMOS33", "configuration / JTAG"))
            if function in UNUSED:
                std, note = "", "unused"
            rows.append([ball, function, bank, BANK_V[bank], net, std, note])
        elif function in SERDES:
            rows.append([ball, function, "SERDES", "", SERDES[function], "", "PCIe hard IP, quad 0"])
    return sorted(rows, key=lambda r: (str(r[2]), r[4]))


# ---- Connector pinouts ----------------------------------------------------
# Differential pairs sit on neighbouring pins of one row with ground on both sides. Odd pins are
# one row of a DF40, even pins the other, so a pair on pins n and n+1 would straddle the rows.
# Camera supply (VCAM, 12 V) crosses both mezzanine connectors. Twelve GMSL2 cameras draw up to
# 272 mA each (294 mA at the MAX20087's current-limit worst case), 3.53 A, and a DF40 contact carries
# 0.3 A, so 16 contacts with the project's 25 % margin plus four returns. The 60-pin parts have no
# contact to spare, so J1 and J2 are the 80-pin ones; the board has room for those once J1 moves.
VCAM_PINS = 16


def j1_pins():
    # camera ports 0 and 3 in one row, 1 and 2 in the other; SPI for the sensors. JTAG is on test pads.
    odd = pairs(["CSI0_CLK", "CSI0_D0", "CSI0_D1", "CSI3_CLK", "CSI3_D0", "CSI3_D1"])
    odd += ["SPI_SCLK", "GND", "SPI_MOSI", "SPI_MISO", "SPI_CS_N", "HOST_IRQ_N", "PPS_IN", "+5V", "+5V", "+5V", "+5V"]
    odd += ["VCAM"] * (VCAM_PINS // 2) + ["GND"] * 2
    even = pairs(["CSI1_CLK", "CSI1_D0", "CSI1_D1", "CSI2_CLK", "CSI2_D0", "CSI2_D1"])
    even += ["PPS_OUT", "CFG_PROGRAMN", "CFG_DONE", "CAPT_PWR_EN", "CAPT_PGOOD", "+5V", "+5V", "+5V", "+5V", "GND", "GND"]
    even += ["VCAM"] * (VCAM_PINS // 2) + ["GND"] * 2
    return rows(odd, even)


def j2_pins():
    lanes = lambda ports: [f"CSI{n}_{lane}" for n in ports for lane in ("CLK", "D0", "D1")]
    # VCAM passes from J1 to this connector untouched: the card's plug takes its camera power from the
    # same pins, so the card needs no supply lead of its own and the case has no opening for one.
    odd = pairs(lanes((0, 1)) + ["ADP_SPARE0"])
    odd += ["CAM_I2C0_SCL", "CAM_I2C0_SDA", "CAM_RST_N", "ADP_PRSNT_N", "+5V", "+5V", "+3V3", "+1V8"]
    odd += ["VCAM"] * (VCAM_PINS // 2) + ["GND"] * 2
    even = pairs(lanes((2, 3)) + ["ADP_SPARE1"])
    even += ["CAM_I2C1_SCL", "CAM_I2C1_SDA", "CAM_FSYNC_INT", "GND", "+5V", "+5V", "+3V3", "+1V8"]
    even += ["VCAM"] * (VCAM_PINS // 2) + ["GND"] * 2
    return rows(odd, even)


IMU1 = ["IMU1_SCLK_SCL", "IMU1_MOSI_SDA", "IMU1_MISO_RXD", "IMU1_CS_TXD", "IMU1_INT", "IMU1_SYNC"]
# Field-side nets carry a suffix: _F after the 33 ohm series resistor, _5V after the level buffers.


def j3_pins():
    pins = []
    for i in range(10):
        pins += [f"CAN{i}_H", f"CAN{i}_L"] + (["GND"] if i % 2 else [])
    pins += ["GND", "GND", "GND", "+5V_SENS", "+5V_SENS"]
    for i in range(4):
        pins += [f"RS232_{i}_TX", f"RS232_{i}_RX"]
    pins += ["GND", "GND"]
    for i in range(4, 8):
        pins += [f"RS485_{i}_A", f"RS485_{i}_B"]
    return pins + ["GND", "GND", "+5V_SENS", "GND"] + [n + "_F" for n in IMU1] + ["+5V_SENS", "GND"]


def j4_pins():
    pins = []
    for first, gpio in ((0, 0), (6, 4)):
        for i in range(first, first + 6):
            pins += ["+5V_SENS", f"US{i}_TRIG_5V", f"US{i}_ECHO_5V", "GND"]
        pins += [f"GPIO{i}_F" for i in range(gpio, gpio + 4)] + ["+3V3", "GND"]
    return pins


CONNECTORS = {
    "J1": ("Compute-board link, Hirose DF40 80-pin, bottom side", j1_pins()),
    "J2": ("Camera adapter, Hirose DF40 80-pin, top side", j2_pins()),
    "J3": ("CAN-FD x10, UART x8, external IMU; Amphenol F32Q 60-pin flat cable", j3_pins()),
    "J4": ("Ultrasonic x12, GPIO x8; Amphenol F32Q 60-pin flat cable", j4_pins()),
}
for ref, (_, pins) in CONNECTORS.items():
    n = 80 if ref in ("J1", "J2") else 60
    if len(pins) != n:
        err(f"capture {ref}: {len(pins)} signals for {n} pins")
LOAD_5V_A = 1.45                         # logic, sensors and the field buffers; camera power is on VCAM
LOAD_VCAM_A = 3.53                       # 12 GMSL2 cameras at the protector's current-limit maximum
if CONNECTORS["J1"][1].count("+5V") * 0.3 < LOAD_5V_A * 1.25:
    err("capture J1: 5 V pins cannot carry the load with 25% margin")
if CONNECTORS["J1"][1].count("VCAM") * 0.3 < LOAD_VCAM_A * 1.25:
    err("capture J1: VCAM pins cannot carry the camera load with 25% margin")
if CONNECTORS["J2"][1].count("VCAM") < CONNECTORS["J1"][1].count("VCAM"):
    err("capture: J2 carries fewer VCAM pins than J1, so the camera cards would starve")
if CONNECTORS["J2"][1].count("+5V") * 0.3 < 0.86 * 1.25:
    err("capture J2: 5 V pins cannot carry the 12-camera card's logic rails with 25% margin")
# Every sensor connector carries its own supply, so no sensor needs a separate lead: J4 for the
# ultrasonics, J3 for the external IMU. One TPS2553 feeds both (+5V_SENS, 24.9 k, about 1.0 A).
SENS_RAIL_A = 1.0
for ref in ("J3", "J4"):
    pins = CONNECTORS[ref][1]
    if not pins.count("+5V_SENS"):
        err(f"capture {ref}: no sensor supply pin, so its sensors would need a power lead of their own")
    if not pins.count("GND"):
        err(f"capture {ref}: no ground return next to its sensor supply")
sens_pins = CONNECTORS["J3"][1].count("+5V_SENS") + CONNECTORS["J4"][1].count("+5V_SENS")
if sens_pins * 0.3 < SENS_RAIL_A * 1.25:
    err("capture J3/J4: the sensor supply pins cannot carry the rail's switch limit with 25% margin")

# Positions shared with the boards that mate with this one. The 80-pin bodies are 19.6 mm long: J1
# starts at the grip strip of the left short edge, J2 runs along the right edge between the two
# flat-cable connectors, so neither enters a strip the case grips.
J1_XY = (11.1, 14.0)                     # bottom side
J2_XY = (36.3, BH / 2)                   # top side, rotated 90 degrees
J1_BOX = (J1_XY[0] - 9.9, J1_XY[1] - 2.4, J1_XY[0] + 9.9, J1_XY[1] + 2.4)   # its courtyard (x0, y0, x1, y1)

# ---- FPGA decoupling under the array ----------------------------------------
# The FPGA's interior balls each take a via in the ball's own land (tools/route.py, VIA_IN_PAD), so
# nothing of another net may sit under the array on the bottom side: a 0201 pad does not fit between
# two of those vias at 0.5 mm. The one place a capacitor fits is straight across a diagonal pair of
# a supply ball and a ground ball, 0.71 mm apart: a 0201 turned 45 degrees lands a pad on each via,
# the shortest loop the board can give. The rest of the decoupling sits round the array.
U1_XY = (21.0, 17.0)                     # top side, rotated 90 degrees: ball rows along x, columns along y
BALL_ROWS = "ABCDEFGHJKLMNPRT"
DIAGONAL_RAILS = ["+1V0", "+1V8", "+3V3", "+1V2", "+1V0_SD", "+1V8_SD"]   # in order of priority
CAP_0201_HALF = 0.765                    # half the courtyard box of a 0201 turned 45 degrees


def ball_xy(ball):
    """Centre of an FPGA ball on the board."""
    r, c = BALL_ROWS.index(ball[0]), int(ball[1:])
    return U1_XY[0] + (r - 7.5) * 0.5, U1_XY[1] + (c - 8.5) * 0.5


def diagonal_caps():
    """[(supply ball, ground ball)] one diagonal step apart, both off the outer ring, each ball used
    once, clear of J1 and of each other."""
    net = {ball: ball_net(fn) for fn, ball in BALLS}
    at = {(BALL_ROWS.index(b[0]), int(b[1:])): b for b in net}
    inner = lambda r, c: 0 < r < 15 and 1 < c < 16
    used, out, centres = set(), [], []
    for rail in DIAGONAL_RAILS:
        for (r, c), ball in sorted(at.items()):
            if net[ball] != rail or ball in used or not inner(r, c):
                continue
            for dr, dc in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
                gnd = at.get((r + dr, c + dc))
                if not gnd or net[gnd] != "GND" or gnd in used or not inner(r + dr, c + dc):
                    continue
                (x0, y0), (x1, y1) = ball_xy(ball), ball_xy(gnd)
                mx, my = (x0 + x1) / 2, (y0 + y1) / 2
                h = CAP_0201_HALF
                if mx - h < J1_BOX[2] and mx + h > J1_BOX[0] and my - h < J1_BOX[3] and my + h > J1_BOX[1]:
                    continue
                if any(abs(mx - x) < 2 * h and abs(my - y) < 2 * h for x, y in centres):
                    continue
                out.append((ball, gnd))
                used |= {ball, gnd}
                centres.append((mx, my))
                break
    return out


def diagonal_rot(supply, gnd):
    """Rotation of a bottom-side 0201 that puts pad 1 on the supply ball and pad 2 on the ground ball.
    The bottom side is mirrored, so these differ from the top side's (checked in tools/kicad.py)."""
    (x0, y0), (x1, y1) = ball_xy(supply), ball_xy(gnd)
    return {(-1, -1): 45, (-1, 1): -45, (1, -1): 135, (1, 1): -135}[(1 if x0 > x1 else -1, 1 if y0 > y1 else -1)]


# ---- The board ------------------------------------------------------------
def build():
    b = Board("uno_capture", "capture-board", "Capture board", BW, BH, layers=8, thickness=1.0)
    b.keep = [(None, 7.5, 26.5)]         # between the two flat-cable connectors, both sides

    # ---- top side: connectors, FPGA, flash, clock, sensors ----
    b.add("U1", "FPGA", *U1_XY, {ball: ball_net(fn) for fn, ball in BALLS}, rot=90,
          nc={ball: ball_open(fn) for fn, ball in BALLS if not ball_net(fn) and ball_open(fn)})
    b.add("J2", "DF40_J3", *J2_XY, pinmap(j2_pins()), rot=90)
    b.add("J3", "FFC60", BW / 2, 2.79, pinmap(j3_pins(), MP="GND"))
    b.add("J4", "FFC60", BW / 2, BH - 2.79, pinmap(j4_pins(), MP="GND"), rot=180)
    b.add("U2", "FLASH", 10.2, 21.0, {1: "CFG_MCSN", 2: "CFG_MISO_D1", 3: "CFG_D2", 4: "GND",
                                      5: "CFG_MOSI_D0", 6: "CFG_MCLK", 7: "CFG_D3", 8: "+3V3", 9: "GND"})
    b.add("Y1", "TCXO", 13.0, 10.9, {2: "GND", 3: "CLK25_TCXO", 4: "+3V3"},
          nc={1: "enable / no-connect pad of the oscillator; confirm when the part is chosen"})
    b.add("U20", "IMU", 5.2, 15.6, {1: "IMU0_MISO", 4: "IMU0_INT1", 5: "+1V8", 6: "GND", 7: "GND",
                                    8: "+1V8", 9: "IMU0_CLKIN", 12: "IMU0_CS_N", 13: "IMU0_SCLK",
                                    14: "IMU0_MOSI"},
          nc={"2 3 10 11": "reserved; may be left open (TDK signal table)"})
    b.add("U21", "MAG", 5.2, 20.6, {"A1": "MAG_INT", "A2": "IMU0_AUX_SDA", "A3": "IMU0_AUX_SCL",
                                    "B1": "GND", "B2": "GND", "B3": "+1V8", "C1": "+1V8",
                                    "C2": "MAG_CRST", "C3": "GND"})
    b.add("U22", "BARO", 5.2, 11.2, {1: "+1V8", 2: "IMU0_AUX_SCL", 3: "GND", 4: "IMU0_AUX_SDA", 5: "GND",
                                     6: "+1V8", 7: "BARO_INT", 8: "GND", 9: "GND", 10: "+1V8"})
    b.row(7.8, 13.4, [("C", "100n", "+1V8", "GND"), ("C", "100n", "+1V8", "GND"),
                      ("R", "2.2k", "IMU0_AUX_SCL", "+1V8"), ("R", "2.2k", "IMU0_AUX_SDA", "+1V8")],
          side="top", per_row=1, dy=0.9)
    b.two("C", "2.2u", "MAG_CRST", "GND", 9.8, 12.15, size="0603", side="top")   # low-ESR X7R: 400 mA pulses
    b.row(9.2, 8.3, [("C", "100n", "+1V8", "GND"), ("C", "100n", "+3V3", "GND"), ("C", "100n", "+3V3", "GND"),
                     ("R", "10k", "CFG_MCSN", "+3V3"), ("R", "4.7k", "CFG_PROGRAMN", "+3V3"),
                     ("R", "4.7k", "CFG_INITN", "+3V3"), ("R", "4.7k", "CFG_DONE", "+3V3"),
                     ("R", "4.7k", "JTAG_EN", "+3V3")], side="top")       # JTAG_EN high: JTAG port enabled
    for i, net in enumerate(("JTAG_TCK", "JTAG_TMS", "JTAG_TDI", "JTAG_TDO", "+3V3", "GND", "SPI_MISO")):
        b.add(f"TP{i + 1}", "TP", 27.6 + (i % 3) * 2.2, 9.0 + (i // 3) * 2.2, {1: net})
    b.add("D20", "LED", 29.2, 23.6, {1: "GND", 2: "LED_A"})
    b.row(27.5, 25.0, [("R", "1k", "LED_STATUS", "LED_A"), ("R", "2.2k", "CAM_I2C0_SCL", "+3V3"),
                       ("R", "2.2k", "CAM_I2C0_SDA", "+3V3")], side="top")
    b.row(27.5, 25.9, [("R", "2.2k", "CAM_I2C1_SCL", "+3V3"), ("R", "2.2k", "CAM_I2C1_SDA", "+3V3"),
                       ("R", "10k", "ADP_PRSNT_N", "+1V8")], side="top")
    # idle levels while the FPGA is unconfigured: RS-232 inputs at mark; RS-485 receive lines
    # defined while the receiver is disabled during transmit. Clear of J2's longer body.
    b.row(14.0, 26.8, [("R", "10k", f"UART{i}_TXD", "+3V3") for i in range(4)]
          + [("R", "10k", f"UART{i}_RXD", "+3V3") for i in range(4, 8)], side="top", per_row=8)

    # ---- bottom side, lower strip (next to J3): CAN, RS-232, RS-485 ----
    for i in range(5):
        a, c = 2 * i, 2 * i + 1
        stb = "CAN_STB_A" if i < 3 else "CAN_STB_B"
        b.add(f"U{3 + i}", "CAN", 2.65 + 4.65 * i, 2.75,
              {1: f"CAN{a}_TXD", 2: "GND", 3: "+5V", 4: f"CAN{a}_RXD", 5: "GND", 6: f"CAN{c}_TXD",
               7: f"CAN{c}_RXD", 8: stb, 9: f"CAN{c}_L", 10: f"CAN{c}_H", 11: "+1V8", 12: f"CAN{a}_L",
               13: f"CAN{a}_H", 14: stb}, side="bottom")
    term = []
    for i in range(10):
        b.add(f"D{i + 1}", "CAN_ESD", 2.4 + 2.4 * i, 6.8, {1: f"CAN{i}_H", 2: f"CAN{i}_L", 3: "GND"},
              rot=90, side="bottom")
        term += [("R", "60.4R", f"CAN{i}_H", f"CAN{i}_T", True), ("R", "60.4R", f"CAN{i}_L", f"CAN{i}_T", True),
                 ("C", "4.7n", f"CAN{i}_T", "GND", True)]
    b.row(2.0, 8.85, term + [("C", "100n", n, "GND") for n in ["+5V", "+1V8"] * 5], per_row=15)
    # U5's +5V cap: in the row its +5V pad sat 8.4 mm from U5.3, boxed in on B.Cu by +1V8 and on
    # every inner layer by CSI pairs and planes, and it stayed unconnected on every route. On the
    # top side above U5 it is 5.6 mm away, with room for a via beside each pad. Moved, not taken out
    # of the row, so no reference after it is renumbered.
    c23 = next(p for p in b.parts if p.ref == "C23")
    assert c23.pins == {"1": "+5V", "2": "GND"}, c23.pins
    c23.x, c23.y, c23.rot, c23.side = 7.95, 7.55, 90, "top"
    # The RS-232 chips' +3V3 pin (14) is in the pad row nearest the edge. At y = 2.6 its plane via had
    # no spot: 0.6 mm from the edge and 0.225 mm from the pad cannot both hold on the 0.1 mm via
    # grid, so U8.14 and U9.14 were left open on every route. 0.15 mm higher (and the RS-485 row
    # above with them, whose courtyards they touch) gives the via its spot.
    rs232_caps = []
    for i, x in enumerate((27.6, 32.2)):
        a, c, r = 2 * i, 2 * i + 1, f"U{8 + i}"
        b.add(r, "RS232", x, 2.75, {1: r + "_C1N", 2: r + "_C2P", 3: r + "_C2N", 4: r + "_VN",
                                    5: f"RS232_{c}_TX", 6: f"RS232_{c}_RX", 7: f"UART{c}_RXD", 8: f"UART{c}_TXD",
                                    9: f"UART{a}_TXD", 10: f"UART{a}_RXD", 11: f"RS232_{a}_RX", 12: f"RS232_{a}_TX",
                                    13: "GND", 14: "+3V3", 15: r + "_VP", 16: r + "_C1P", 17: "GND"}, side="bottom")
        rs232_caps += [("C", "100n", r + "_C1P", r + "_C1N"), ("C", "100n", r + "_C2P", r + "_C2N"),
                       ("C", "100n", r + "_VP", "GND"), ("C", "100n", r + "_VN", "GND"),
                       ("C", "1u", "+3V3", "GND")]                  # 1 uF: needed for the IEC ESD rating
    b.row(35.4, 0.9, rs232_caps, per_row=3)
    for i in range(4):
        n = 4 + i
        b.add(f"U{14 + i}", "RS485", 27.0 + 2.7 * i, 6.45,
              {1: f"UART{n}_RXD", 2: f"RS485_DE{n}", 3: f"RS485_DE{n}", 4: f"UART{n}_TXD", 5: "GND",
               6: f"RS485_{n}_A", 7: f"RS485_{n}_B", 8: "+3V3"}, side="bottom")
    b.caps(37.3, 5.85, ["+3V3"] * 4, per_row=2)

    # ---- bottom side, middle: compute-board link and FPGA decoupling ----
    b.add("J1", "DF40_J4", *J1_XY, pinmap(j1_pins()), side="bottom")
    # SerDes reference: 976 ohm sets 85 ohm termination; the return pin is AC coupled to the PLL supply
    b.row(2.0, 18.3, [it for i in range(4) for it in (("R", "976R 1%", f"SD{i}_REXT", f"SD{i}_REFRET"),
                                                      ("C", "100n", f"SD{i}_REFRET", "+1V8_SD"))])
    # The 80-pin J1 occupies the middle of the bottom side, and the FPGA's balls carry vias in their
    # pads (see diagonal_caps), so the FPGA decoupling sits round the array: below and left of it
    # beside J1, a row above it, a column on its right, a strip on the top side beside its edge, and a
    # 0201 straight across each diagonal supply-ground pair of balls that has room.
    b.caps(22.5, 11.92, ["+1V0"] * 4, per_row=2)
    b.caps(14.4, 16.9, ["+1V0", "+1V0", "+1V8", "+1V8"], per_row=2)
    b.caps(14.6, 21.8, ["+1V0"] * 4 + ["+1V8"] * 3)
    b.caps(26.0, 13.6, ["+1V0"] * 2 + ["+1V8"] * 3 + ["+3V3"] * 2, per_row=1)
    b.caps(4.6, 24.85, ["+3V3"] * 6 + ["+1V2"] * 4 + ["+1V0_SD"] * 4 + ["+1V8_SD"] * 4,
           per_row=9, side="top")
    b.caps(11.5, 23.0, ["+1V0", "+1V0", "+1V8", "+3V3", "+1V2"], value="4.7u", size="0402", per_row=5)
    for supply, gnd in diagonal_caps():
        (x0, y0), (x1, y1) = ball_xy(supply), ball_xy(gnd)
        b.two("C", "100n", ball_net(dict((v, k) for k, v in BALLS)[supply]), "GND",
              (x0 + x1) / 2, (y0 + y1) / 2, rot=diagonal_rot(supply, gnd))
    # CAN: keep TXD recessive and the transceivers in standby while the FPGA is unconfigured
    can_tx = [f"CAN{i}_TXD" for i in range(10)]
    b.row(2.0, 20.4, [("R", "2.2k", n, "+1V8") for n in can_tx[:8]], per_row=8)
    b.row(2.0, 21.3, [("R", "2.2k", n, "+1V8") for n in can_tx[8:]]
          + [("R", "2.2k", "CAN_STB_A", "+1V8"), ("R", "2.2k", "CAN_STB_B", "+1V8")], per_row=4)

    # ---- bottom side, right: power ----
    b.buck("U30", 27.0, 8.3, "+1V0", "66.5k", "CAPT_PWR_EN", "CAPT_PGOOD")
    b.buck("U31", 33.0, 8.3, "+1V8", "200k", "CAPT_PWR_EN", "CAPT_PGOOD")
    b.buck("U32", 27.0, 13.8, "+3V3", "453k", "CAPT_PWR_EN", "CAPT_PGOOD")
    b.add("U33", "LDO12", 34.2, 15.0, {1: "+1V2", 2: "GND", 3: "+1V8", 4: "+1V8", 5: "GND"}, side="bottom")
    b.row(36.2, 14.6, [("C", "1u", "+1V8", "GND"), ("C", "1u", "+1V2", "GND")], size="0402", per_row=1, dy=1.05)
    b.add("U34", "SW5V", 34.6, 18.0, {1: "+5V_SENS", 2: "SENS_ILIM", 3: "SENS_FAULT_N", 4: "SENS_EN",
                                      5: "GND", 6: "+5V", 7: "GND"}, side="bottom")
    b.row(36.9, 17.3, [("C", "10u", "+5V_SENS", "GND"), ("C", "1u", "+5V", "GND")], size="0402", per_row=1, dy=1.05)
    b.row(27.5, 19.9, [("R", "24.9k", "SENS_ILIM", "GND"), ("R", "10k", "SENS_FAULT_N", "+1V8"),
                       ("R", "100k", "SENS_EN", "GND"), ("R", "100k", "CAPT_PWR_EN", "GND"),
                       ("R", "10k", "CAPT_PGOOD", "+1V8")])
    b.row(27.8, 21.0, [("FB", "120R", "+1V0", "+1V0_SD"), ("C", "4.7u", "+1V0_SD", "GND"),
                       ("FB", "120R", "+1V8", "+1V8_SD"), ("C", "4.7u", "+1V8_SD", "GND")], size="0402")
    b.row(27.8, 22.6, [("C", "10u", "+5V", "GND"), ("C", "10u", "+5V", "GND")], size="0402")

    # ---- bottom side, upper strip (next to J4): ultrasonic buffers and field ESD ----
    # J4 carries US6-11 and GPIO4-7 on its left half and US0-5 and GPIO0-3 on its right half, so each
    # half has its own trigger buffer, echo buffer and two ESD arrays right under its pins. Ordering the
    # strip by channel number instead sends every field net across the whole board width.
    def ESD(chans, gpios):
        return [f"US{i}_{t}_5V" for i in chans for t in ("TRIG", "ECHO")] + [f"GPIO{g}_F" for g in gpios]

    def buffer(ref, x, a_side, b_side, vcc, rot, pulls):
        pins = {1: vcc, 10: "GND", 19: "GND", 20: vcc, 21: "GND"}
        pins.update({2 + i: n for i, n in enumerate(a_side + ["GND"] * (8 - len(a_side)))})
        pins.update({18 - i: n for i, n in enumerate(b_side)})
        b.add(ref, "BUF", x, 31.6, pins, rot=rot, side="bottom",
              nc={18 - i: "output of an unused channel" for i in range(len(b_side), 8)})
        b.row(x - 1.55, 28.9, [("C", "100n", vcc, "GND")] + pulls, per_row=3, dy=-0.9)

    left, right = list(range(6, 12)), list(range(6))
    x, esd_ref = 0.4, iter(range(11, 16))
    # Both echo buffers sit next to each other in the middle, nearest the FPGA's echo balls (bank 3/4,
    # columns K-T, right of centre); the left trigger buffer goes outboard of them, on the side of the
    # trigger balls (bank 1, columns E-G). With the left echo buffer at the far end of the strip its six
    # 1.8 V nets crossed the whole board and three of them found no path (24 Nov).
    for kind, arg in (("esd", ESD((10, 11), range(4, 8))), ("esd", ESD(range(6, 10), ())), ("trig", left),
                      ("echo", left), ("echo", right), ("esd", ESD((4, 5), range(4))), ("trig", right),
                      ("esd", ESD(range(4), ())), ("esd", [n + "_F" for n in IMU1])):
        w = 2.7 if kind == "esd" else 5.8
        c = x + w / 2
        x += w
        if kind == "trig":          # FPGA side (pins 2-9) faces the FPGA; channel order falls with x, as on J4
            ch = [f"US{i}_TRIG" for i in arg]
            # triggers stay low while the FPGA is unconfigured and its pins float
            buffer(f"U{10 + (arg is right)}", c, ch, [n + "_5V" for n in ch], "+5V", 90,
                   [("R", "100k", n, "GND") for n in ch])
        elif kind == "echo":        # turned round so its 5 V side faces the board edge and the ESD arrays, as
            # the trigger buffer's does; reversed so the channel order falls with x, as on J4
            ch = [f"US{i}_ECHO" for i in arg][::-1]
            # a disconnected sensor leaves the echo inputs open: unused inputs must not float
            buffer(f"U{12 + (arg is right)}", c, [n + "_5V" for n in ch], ch, "+1V8", 270,
                   [("R", "100k", n + "_5V", "GND") for n in ch])
        else:
            b.add(f"D{next(esd_ref)}", "ESD8", c, 31.8, dict(pinmap(arg), **{"9": "GND"}), side="bottom",
                  nc={i: "spare protection channel" for i in range(len(arg) + 1, 9)})
            series = [f"GPIO{g}" for g in range(8) if f"GPIO{g}_F" in arg] + [n for n in IMU1 if n + "_F" in arg]
            if series:              # 33 ohm series resistors of the direct lines, under their ESD array
                b.row(c - 0.775, 28.9, [("R", "33R", n, n + "_F") for n in series], per_row=2, dy=-0.9)

    b.fiducials("top", [(2.5, 8.6), (32.0, 16.5), (2.5, 25.5)])
    b.fiducials("bottom", [(3.0, 24.0), (22.0, 24.0), (37.5, 25.0)])
    b.label = ("UNO-CAP", 26.6, 20.9, "top")
    b.drawings.append((0, ADP_Y0, BW, ADP_H, "camera adapter outline (above, 3.0 mm)"))
    b.notes = ["Placement and nets only. Not routed, so not ready to fabricate.",
               "No mounting holes: the case grips both short edges between the flat-cable connectors."]
    return b
