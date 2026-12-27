"""Capture board: FPGA pin plan, connector pinouts and every part with its nets."""
import csv
import math
import os
import re

from model import ADP_H, ADP_Y0, BH, BW, PCB, ROOT, Board, err, pairs, pinmap, rows

PINOUT = os.path.join(ROOT, "vendor", "amd_xc7a100t_csg324_pinout.csv")


# ---- FPGA pin plan (AMD XC7A100T-2CSG324I) --------------------------------
# Replaces the Lattice LFCPNX-100-9CBG256I of 2-4 Dec, which 嘉立创 does not stock: no part of the
# 256-ball family is listed, DigiKey has none (next date 2027-06-29) and the module's own order was
# 25 pieces at 800 CNY each. The Artix-7 CSG324 has the same 0.8 mm pitch (15 x 15 mm body, 18 x 18
# balls, 210 HR user I/O). XC7A100T-2CSG324I (C1521791) was in stock on 27 Dec (170, $153.62); the
# XC7A50T-2CSG324I (C3277434, 131) has the same 324 balls and the same pinout and can be fitted in its
# place if the 100T runs out. The RTL was sized for both with the open flow (yosys synth_xilinx; nextpnr
# does not cover 7 series): 27,383 LUT, 22,672 flip-flops, 9 RAMB36, 11 DSP48E1, 1,211 CARRY4 - 43 % of
# the 100T's 63,400 LUT, 97 % of the 50T's 28,150, which is why the 100T is the design part.
# Pinout: AMD package file xc7a100tcsg324pkg.txt (UG475), copied to vendor/amd_xc7a100t_csg324_pinout.csv.
PACKAGE = "CSG324"
BALL_ROWS = "ABCDEFGHJKLMNPRTUV"        # 18 rows: no I, O, Q, S
BALL_PITCH = 0.8                         # the CSG324's 0.8 mm grid


def load_pinout():
    """Vendor file -> ([(function, ball)] for all 324 balls, {ball: details} for every ball)."""
    with open(PINOUT, encoding="utf-8") as f:
        text = [line for line in f if line.strip() and not line.startswith("#")]
    out = list(csv.DictReader(text))
    balls = [(r["function"].strip(), r["ball"].strip()) for r in out]
    pads = {r["ball"].strip(): dict(ball=r["ball"].strip(), function=r["function"].strip(),
                                    bank=r["bank"].strip(), io_type=r["io_type"].strip()) for r in out}
    return balls, pads


BALLS, PADS = load_pinout()
if len(BALLS) != 324 or len(PADS) != 324:
    err(f"FPGA: {len(BALLS)} balls in the vendor file, expected 324")
FN = {}                                  # user I/O function name -> ball (the supply names repeat)
for _ball, _d in PADS.items():
    if _d["io_type"] == "HR":
        if _d["function"] in FN:
            err(f"FPGA: function name {_d['function']} is on two balls")
        FN[_d["function"]] = _ball

# Bank voltages. The 1.8 V nets (CAN, the on-board IMU, ultrasonic echo, the compute-board link) leave
# to the left of the board and the 3.3 V ones (UART, RS-485, triggers, GPIO, camera I2C) to the right
# and top, so with the part turned 90 degrees (row A at the left edge, column 1 at the bottom) the two
# left banks (35 below, 15 above) are 1.8 V and the two right banks (34 below, 14 above) 3.3 V. Bank 14
# is the configuration bank and is 3.3 V anyway: the flash's VCC, VCCO_0 and CFGBVS (high) are 3.3 V.
# Bank 16, ten I/O on the left edge, is 3.3 V too.
BANK_V = {"0": 3.3, "14": 3.3, "15": 1.8, "16": 3.3, "34": 3.3, "35": 1.8}
RAIL_OF_V = {3.3: "+3V3", 1.8: "+1V8"}

# Power and ground balls, by function name. VCCINT and VCCBRAM share +1V0; VCCAUX and VCCADC +1V8
# (DS181: VCCADC tied to VCCAUX even when the XADC is not used; VCCBATT to GND without encryption).
RAIL = {"VCCINT": "+1V0", "VCCBRAM": "+1V0", "VCCAUX": "+1V8", "VCCADC_0": "+1V8", "GNDADC_0": "GND",
        "VCCBATT_0": "GND", "GND": "GND",
        "VCCO_0": "+3V3", "VCCO_14": "+3V3", "VCCO_15": "+1V8", "VCCO_16": "+3V3", "VCCO_34": "+3V3",
        "VCCO_35": "+1V8"}
ALLFN = {}                               # every non-supply function name -> ball (configuration names are unique)
for _ball, _d in PADS.items():
    if _d["function"] not in RAIL:
        if _d["function"] in ALLFN:
            err(f"FPGA: function name {_d['function']} is on two balls")
        ALLFN[_d["function"]] = _ball
# Configuration, JTAG and the unused analog pins of bank 0 (UG470, UG475, UG480, DS181).
RESERVED = {
    "P10": "CFG_DONE_F",      # DONE_0, open-drain, 4.7 k pull-up
    "E9": "CFG_MCLK",         # CCLK_0, to the flash clock
    "P7": "CFG_INITN",        # INIT_B_0, 4.7 k pull-up to VCCO_0
    "P9": "CFG_PROGRAMN_F",   # PROGRAM_B_0, 4.7 k pull-up; the module pulls it low through Q1
    "P8": "+3V3",             # CFGBVS_0 high: bank 0 at 3.3 V
    "P12": "CFG_M0",          # M[2:0] = 001: Master SPI x1 (1 k each: M0 up, M1 and M2 down)
    "P13": "CFG_M1",
    "P11": "CFG_M2",
    "K10": "GND",             # VREFP_0 to GNDADC: on-chip reference (UG480)
    "J9": "GND",              # VREFN_0
    "J10": "GND",             # VP_0 and VN_0: unused analog input to ground (UG480)
    "K9": "GND",
    "L10": "GND",             # DXP_0 and DXN_0: thermal diode not used, tie to GND (UG475)
    "L9": "GND",
    "E10": "JTAG_TCK", "E11": "JTAG_TDI", "E12": "JTAG_TMS", "E13": "JTAG_TDO",
    "K17": "CFG_MOSI_D0",     # D00_MOSI -> flash DI
    "K18": "CFG_MISO_D1",     # D01_DIN  <- flash DO
    "L13": "CFG_MCSN",        # FCS_B -> flash CS#
    "L15": "CFG_PUDC_B",      # PUDC_B high (1 k to VCCO_14): user I/O 3-stated during configuration
}
# Dual-purpose configuration pins that Master SPI x1 does not use: left open (the flash's WP# and
# HOLD# are pulled up to +3V3 on their own, UG470 Figure 2-10).
SPI_UNUSED = {"L14": "D02", "M14": "D03", "L16": "EMCCLK", "L18": "D04", "M18": "D05", "R12": "D06",
              "R13": "D07", "M13": "D08", "R18": "D09", "T18": "D10", "N14": "D11", "P14": "D12",
              "P18": "D13", "M16": "D14", "M17": "D15", "R16": "RDWR_B", "T16": "DOUT_CSO_B", "V15": "CSI_B",
              "V16": "A15_D31", "U17": "A14_D30", "U18": "A13_D29", "U16": "A12_D28", "V17": "A11_D27",
              "T11": "A10_D26", "U11": "A09_D25", "U12": "A08_D24", "V12": "A07_D23", "V11": "A06_D22",
              "U14": "A05_D21", "V14": "A04_D20", "T13": "A03_D19", "U13": "A02_D18", "T9": "A01_D17",
              "T10": "A00_D16"}
PLAIN = re.compile(r"^IO_(L\d+[PN]_T\d+(?:_DQS)?(?:_(SRCC|MRCC))?|\d+)_\d+$")
PAIR = {}                                # ball -> its P/N partner, where the function names give one
for _fn, _ball in FN.items():
    _m = re.match(r"^(IO_L\d+)P_", _fn)
    if _m and _fn.replace(_m.group(1) + "P_", _m.group(1) + "N_", 1) in FN:
        _other = FN[_fn.replace(_m.group(1) + "P_", _m.group(1) + "N_", 1)]
        PAIR[_ball] = _other
        PAIR[_other] = _ball
ALLOC = {}  # ball -> (net, io_standard, note)


def put(ball, net, std, note=""):
    if ball not in PADS:
        err(f"FPGA: ball {ball} not in the {PACKAGE} package")
    elif ball in ALLOC or ball in RESERVED:
        err(f"FPGA: ball {ball} allocated twice ({net})")
    elif PADS[ball]["io_type"] != "HR":
        err(f"FPGA: ball {ball} is {PADS[ball]['function']}, not a user I/O")
    else:
        ALLOC[ball] = (net, std, note)


def pair(ball, net, std, note=""):
    if ball not in PAIR:
        err(f"FPGA: ball {ball} has no P/N partner")
        return
    put(ball, net + "_P", std, note)
    put(PAIR[ball], net + "_N", std, note)


def bank_pads(banks, plain_only=False):
    out = [b for b, d in PADS.items() if d["bank"] in banks and d["io_type"] == "HR" and b not in RESERVED
           and b not in ALLOC and (not plain_only or PLAIN.match(d["function"]))]
    return sorted(out, key=lambda b: (PADS[b]["bank"], BALL_ROWS.index(b[0]), int(b[1:])))


# No camera port touches the FPGA: all four run from J2 straight to J1 and into the processor's own camera
# inputs (hardware image pipeline, frames in DMA buffers). Two spare pairs to J2 on the 3.3 V bank beside
# it (the adapter cards do not use them). HR banks at 1.8 or 3.3 V have no MIPI D-PHY, so these are
# plain LVCMOS33 pairs where the Lattice part had 1.2 V SLVS.
CSI = {}
pair("P15", "ADP_SPARE0", "LVCMOS33", "spare to J2")
pair("T14", "ADP_SPARE1", "LVCMOS33", "spare to J2")

# ---- Slow lines: each on the ball nearest to where it goes ------------------
# Each pool of pads at one voltage is matched to its nets so that the total distance from ball to
# destination is the least (assign): two lines so matched do not cross. The clock, the configuration
# and JTAG balls and the spare pairs are not in any pool.
U1_XY = (21.5, 17.0)                     # top side, rotated 90 degrees: ball rows along x, columns along y
CAN_XY = (2.65, 4.65, 2.75)              # the five CAN transceivers: first x, pitch, y (bottom side)
BUF_Y = BH - 2.4                         # the four ultrasonic buffers (bottom side), and their centres:
BUF_X = {"trig_left": 8.7, "echo_left": 14.5, "echo_right": 20.3, "trig_right": 28.8}
# The two flat-cable connectors keep the x they had on the 40 mm board: the ultrasonic strip, the
# supply riser and every other tuned placement is anchored to them, so only the right edge grows.
FFC_X = 20.0
RS232_X, RS485_X = (27.6, 32.2), (27.0, 2.7)


def ball_xy(ball):
    """Centre of an FPGA ball on the board."""
    r, c = BALL_ROWS.index(ball[0]), int(ball[1:])
    return U1_XY[0] + (r - 8.5) * BALL_PITCH, U1_XY[1] + (c - 9.5) * BALL_PITCH


def toward(net):
    """Where a slow line goes from the FPGA: the pin of the part it ends on, near enough (x, y)."""
    kind, _, rest = net.partition("_")
    n = int("".join(ch for ch in kind if ch.isdigit()) or 0)
    if kind.startswith("CAN") and rest in ("TXD", "RXD"):
        return CAN_XY[0] + CAN_XY[1] * (n // 2) - 1.45, {(0, "TXD"): 1.2, (0, "RXD"): 2.8, (1, "TXD"): 3.8, (1, "RXD"): 4.2}[n % 2, rest]
    if net in ("CAN_STB_A", "CAN_STB_B"):
        return CAN_XY[0] + CAN_XY[1] * (1 if net.endswith("A") else 3.5), CAN_XY[2]
    if kind.startswith("US"):            # the buffer's pins are 0.5 mm apart and fall with the channel number
        side = "left" if n >= 6 else "right"
        return BUF_X[("echo_" if rest == "ECHO" else "trig_") + side] + 1.25 - 0.5 * (n % 6), BUF_Y - 1.2
    if kind.startswith("UART") or net.startswith("RS485_DE"):
        n = int(net[-1]) if net.startswith("RS485_DE") else n
        return (RS232_X[n // 2], 2.75) if n < 4 else (RS485_X[0] + RS485_X[1] * (n - 4), 6.45)
    if net.startswith("GPIO"):           # the series resistors under the ESD arrays
        n = int(net[4:])
        return (24.6, 27.0) if n < 4 else (1.75, 28.5)
    if net.startswith("IMU1"):
        return 35.75, 28.0
    return {"IMU0_AUX_SCL": (5.1, 15.0), "IMU0_AUX_SDA": (5.1, 15.0), "MAG_INT": (5.1, 21.7), "BARO_INT": (5.2, 9.2),
            "ADP_PRSNT_N": (36.3, 19.2), "SENS_EN": (34.8, 18.0), "SENS_FAULT_N": (34.8, 18.0),
            "SPI_MISO": (11.1, 14.0), "PPS_IN": (11.1, 14.0), "PPS_OUT": (11.1, 14.0), "SPI_SCLK": (11.1, 14.0),
            "SPI_MOSI": (11.1, 14.0), "SPI_CS_N": (11.1, 14.0), "HOST_IRQ_N": (11.1, 14.0),
            "CAM_I2C0_SCL": (29.0, 25.0), "CAM_I2C0_SDA": (29.0, 25.0), "CAM_I2C1_SCL": (29.0, 25.5),
            "CAM_I2C1_SDA": (29.0, 25.5), "CAM_RST_N": (36.3, 22.0), "CAM_FSYNC_INT": (36.3, 22.0),
            "LED_STATUS": (32.5, 25.0)}.get(net, (5.0, 18.3))          # the rest: the IMU


def assign(pads, nets):
    """{net: pad}: the nets on as many of the pads, with the least total distance from each net's
    ball to where the net goes (the Hungarian method; the same input gives the same answer)."""
    cost = [[((ball_xy(PADS[p]["ball"])[0] - toward(n)[0]) ** 2 + (ball_xy(PADS[p]["ball"])[1] - toward(n)[1]) ** 2) ** 0.5
             for p in pads] for n in nets]
    rows, cols = len(nets), len(pads)
    u, v, match, way = [0.0] * (rows + 1), [0.0] * (cols + 1), [0] * (cols + 1), [0] * (cols + 1)
    for i in range(1, rows + 1):
        match[0], j0 = i, 0
        least, used = [float("inf")] * (cols + 1), [False] * (cols + 1)
        while True:
            used[j0] = True
            i0, delta, j1 = match[j0], float("inf"), 0
            for j in range(1, cols + 1):
                if not used[j]:
                    cur = cost[i0 - 1][j - 1] - u[i0] - v[j]
                    if cur < least[j]:
                        least[j], way[j] = cur, j0
                    if least[j] < delta:
                        delta, j1 = least[j], j
            for j in range(cols + 1):
                if used[j]:
                    u[match[j]] += delta
                    v[j] -= delta
                else:
                    least[j] -= delta
            j0 = j1
            if match[j0] == 0:
                break
        while j0:
            match[j0] = match[way[j0]]
            j0 = way[j0]
    return {nets[match[j] - 1]: pads[j - 1] for j in range(1, cols + 1) if match[j]}


def fill_pool(pads, nets, std, what, spare=None):
    if len(nets) > len(pads):
        err(f"FPGA: {what} needs {len(nets)} pads, has {len(pads)}")
        return []
    nets = nets + [spare] * (len(pads) - len(nets) if spare else 0)
    placed = assign(pads, list(dict.fromkeys(nets)))
    for net in dict.fromkeys(nets):
        put(placed[net], net, std, "to compute board; also on a test pad" if net == spare else "")
    return [p for p in pads if p not in placed.values()]


# Banks 15 and 35 (1.8 V): CAN, on-board IMU, ultrasonic echo, board management, the link to the
# compute board and SPI_MISO. Bank 15 is used for its plain I/O only (its address pins stay open).
nets18 = [f"CAN{i}_{s}" for i in range(10) for s in ("TXD", "RXD")] + ["CAN_STB_A", "CAN_STB_B"]
nets18 += ["IMU0_SCLK", "IMU0_MOSI", "IMU0_MISO", "IMU0_CS_N", "IMU0_INT1", "IMU0_CLKIN",
           "IMU0_AUX_SCL", "IMU0_AUX_SDA", "MAG_INT", "BARO_INT"]
nets18 += [f"US{i}_ECHO" for i in range(12)]
nets18 += ["ADP_PRSNT_N", "SENS_EN", "SENS_FAULT_N"]
rest18 = fill_pool(bank_pads(("35",)) + bank_pads(("15",), plain_only=True), nets18, "LVCMOS18", "banks 15 and 35",
                   spare="SPI_MISO")
LINK18 = {"PPS_IN": "from compute board", "PPS_OUT": "to compute board",
          "SPI_SCLK": "from compute board, up to 20 MHz", "SPI_MOSI": "from compute board",
          "SPI_CS_N": "from compute board", "HOST_IRQ_N": "alert to compute board"}
for net, pad in assign(rest18, list(LINK18)).items():
    put(pad, net, "LVCMOS18", LINK18[net])

# Banks 14, 16 and 34 (3.3 V): UART, RS-485 driver enables, GPIO, ultrasonic triggers, external IMU,
# the clock, the camera I2C and control lines and the LED.
put("P17", "CLK25_TCXO", "LVCMOS33", "MRCC clock input, 25 MHz TCXO")
nets33 = [f"UART{i}_{s}" for i in range(8) for s in ("TXD", "RXD")]
nets33 += [f"RS485_DE{i}" for i in range(4, 8)] + [f"GPIO{i}" for i in range(8)]
nets33 += [f"US{i}_TRIG" for i in range(12)]
nets33 += ["IMU1_SCLK_SCL", "IMU1_MOSI_SDA", "IMU1_MISO_RXD", "IMU1_CS_TXD", "IMU1_INT", "IMU1_SYNC"]
rest33 = fill_pool(bank_pads(("34", "16")) + bank_pads(("14",), plain_only=True), nets33, "LVCMOS33", "banks 14, 16 and 34")
FIXED33 = {"CAM_I2C0_SCL": "open drain", "CAM_I2C0_SDA": "open drain", "CAM_I2C1_SCL": "open drain",
           "CAM_I2C1_SDA": "open drain", "CAM_RST_N": "", "CAM_FSYNC_INT": "frame sync / interrupt", "LED_STATUS": ""}
for net, pad in assign(rest33, list(FIXED33)).items():
    put(pad, net, "LVCMOS33", FIXED33[net])

# The SerDes of the Lattice part is gone with it: with the video gone the sensors need a few Mbit/s,
# which SPI carries. The processor's PCIe port stays with the AI accelerator.
SERDES = {}
UNUSED = [b for b, d in PADS.items() if d["io_type"] == "HR" and b not in ALLOC and b not in RESERVED]


def ball_net(function):
    """Net on an FPGA ball, by its vendor function name ('' = not connected)."""
    ball = ALLFN.get(function)
    if ball is not None:
        if ball in ALLOC:
            return ALLOC[ball][0]
        if ball in RESERVED:
            return RESERVED[ball]
    return RAIL.get(function, "")


def ball_open(function):
    """Why an FPGA ball without a net may stay open."""
    ball = FN.get(function)
    if ball is None:
        return ""
    if ball in SPI_UNUSED:
        return "unused dual-purpose configuration pin: Master SPI x1 uses D00, D01, FCS_B and CCLK only"
    if ball not in ALLOC and ball not in RESERVED:
        if not PLAIN.match(function):
            return "unused dual-purpose configuration pin: Master SPI x1 does not use it"
        return "unused user I/O"
    return ""


used = [v[0] for v in ALLOC.values()]
for name, n, sigs in (("UART", 8, ("TXD", "RXD")), ("CAN", 10, ("TXD", "RXD")), ("US", 12, ("TRIG", "ECHO"))):
    for i in range(n):
        for s in sigs:
            if f"{name}{i}_{s}" not in used:
                err(f"FPGA: missing {name}{i}_{s}")
for ball, (net, std, _) in ALLOC.items():
    volts = BANK_V[PADS[ball]["bank"]]
    need = {"LVCMOS33": 3.3, "LVCMOS18": 1.8}.get(std)
    if need and need != volts:
        err(f"FPGA: {net} is {std} on a {volts} V bank (ball {ball})")
    if net.endswith("_P") and ALLOC.get(PAIR.get(ball, ""), ("",))[0] != net[:-2] + "_N":
        err(f"FPGA: {net} has no _N partner on the same pair")
for ball, d in PADS.items():
    fn = d["function"]
    if d["io_type"] == "NA" and fn not in RAIL:
        err(f"FPGA: supply ball {ball} ({fn}) has no rail")
    if d["io_type"] == "CONFIG" and ball not in RESERVED and fn not in RAIL:
        err(f"FPGA: bank 0 ball {ball} ({fn}) has no net")
    if fn.startswith("VCCO_") and fn[5:] in BANK_V and RAIL[fn] != RAIL_OF_V[BANK_V[fn[5:]]]:
        err(f"FPGA: {fn} ({ball}) is on {RAIL[fn]}, bank {fn[5:]} is {BANK_V[fn[5:]]} V")


def fpga_rows():
    out = []
    for function, ball in BALLS:
        d = PADS[ball]
        if d["io_type"] != "HR":
            continue
        bank = d["bank"]
        if ball in ALLOC:
            net, std, note = ALLOC[ball]
        elif ball in RESERVED:
            net, std, note = RESERVED[ball], "LVCMOS33", "configuration / JTAG"
        else:
            net, std, note = "NC", "", "unused"
        out.append([ball, function, bank, BANK_V[bank], net, std, note])
    return sorted(out, key=lambda r: (str(r[2]), r[4], r[0]))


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
# Round J1's camera pins both sides of the board stay free of other parts' pads, so each pair can
# change layer right beside its two pins: (x0, y0, x1, y1), from 1.4 mm below the lower row to 1.4 mm
# above the upper one.
CSI_KEEP = (3.0, J1_XY[1] - 2.95, 10.9, J1_XY[1] + 2.95)

# ---- Supply copper ----------------------------------------------------------
# The three rails with a current budget are drawn, not left to the autorouter (tools/route.py lays
# the areas and vias before it runs and keeps its tracks out of them): routed as 0.25 mm tracks on
# 24 Nov, VCAM went through one via, +5V through one 0.25 mm neck and +5V_SENS through one via.
# Every contact of a rail on J1 and J2 lies in one area on its own side of the board, so the
# contacts share the current, and a group of 0.45 / 0.2 mm vias takes it to the rail's area on
# In8, the routing layer under the third ground plane (POWER_LAYER). By IPC-2221 (tools/si_audit.py,
# ampacity) an inner layer needs 3.0 mm for VCAM's 3.53 A and 1.0 mm for +5V's 1.45 A at a 20 K
# rise; a 0.2 mm via carries 0.57 A at 10 K. The areas are drawn wider than that, 6.4 and 2.6 mm,
# because other nets' vias pass through them and each takes 0.45 mm of the width with its clearance
# hole. The audit measures the narrowest cross-section the routed board leaves: at 5.2 and 1.8 mm two
# autorouter passes left VCAM 18 K and +5V 17 K at their budgets (26 Nov).
# On the 8-layer build these bands lay on In6 and then on the top side (25 Nov); either way they took
# one of six routing layers' room beside the FPGA. With ten layers they have a layer whose other
# use is the +1V8 flood, the 12 V camera supply runs under a ground plane, and the top side is the parts'.
#   VCAM      J1 pins (bottom) - 10 vias - In8: east under the FPGA's lower edge, north beside J2 -
#             12 vias - J2 pins (top).
#   +5V       J1 pins - 4 vias - In8: south of the VCAM band to the converters and under J2 to the
#             sensor switch (2 vias) and J2's own +5V pins (2 vias). Every other load is a branch
#             the autorouter draws to it.
#   +5V_SENS  outer layers only: from the switch along the bottom side to three vias, and a bar
#             under J4's body on the top side that joins J4's twelve supply pins from behind.
#             J3's four pins feed the external IMU alone and are left to the autorouter.
#   +1V8      has no budget to speak of (0.4 A to the camera card) and 76 pads all over the board.
#             It takes what is left of In8 as a flood (supply_floods): every pad is one via from it,
#             and the layer stays a routing layer, the flood giving way to the tracks.
DF40_PITCH, DF40_ROW, DF40_PAD = 0.4, 1.54, (0.2, 0.7)   # Hirose DF40 80-pin: pin pitch, row offset, pad
FFC_PAD = (0.3, 1.1)                                     # F32Q: pad; J4's pads are at BH - 5.69
J4_PAD_Y = BH - 5.69
J4_X = (FFC_X - 14.75, FFC_X + 14.75)                    # its first and last pad
PULL_Y = J4_PAD_Y - FFC_PAD[1] / 2 - 0.76                # bottom-side 0201s in front of J4: clear of the strip under its pads
SUPPLY_VIA_PITCH = 0.7                   # mm: 0.45 mm lands 0.25 mm apart, room for one track between two


def df40_pads(ref, net):
    """The pads of `net` on J1 or J2 as boxes (x0, y0, x1, y1) in board coordinates."""
    out = []
    for n, name in enumerate(CONNECTORS[ref][1], 1):
        if name != net:
            continue
        along, across = -7.8 + DF40_PITCH * ((n - 1) // 2), DF40_ROW if n % 2 else -DF40_ROW
        if ref == "J1":
            x, y, (w, h) = J1_XY[0] + along, J1_XY[1] + across, DF40_PAD
        else:
            x, y, (h, w) = J2_XY[0] + across, J2_XY[1] + along, DF40_PAD
        out.append((round(x - w / 2, 3), round(y - h / 2, 3), round(x + w / 2, 3), round(y + h / 2, 3)))
    return out


def _span(boxes):
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def _grid(x0, x1, y0, y1, pitch=SUPPLY_VIA_PITCH):
    """Via centres on a grid of `pitch` centred in the box."""
    nx, ny = int((x1 - x0) / pitch) + 1, int((y1 - y0) / pitch) + 1
    ox, oy = (x0 + x1 - (nx - 1) * pitch) / 2, (y0 + y1 - (ny - 1) * pitch) / 2
    return [(round(ox + i * pitch, 3), round(oy + k * pitch, 3)) for i in range(nx) for k in range(ny)]


U34_XY = (34.8, 18.0)                    # sensor supply switch, bottom side
SENS_BAR = (J4_PAD_Y + 0.75, J4_PAD_Y + 1.69)      # the bar under J4's body: clear of the pad ends by 0.2 mm
SENS_RISER = (32.6, 33.1)                # x of the bottom-side strip from the switch up to J4
POWER_LAYER = "In8.Cu"                   # the inner layer the supply areas and the +1V8 flood lie on
VCAM_BAND = (6.8, 13.2)                  # y of the VCAM area on that layer from J1 eastward (6.4 mm)
VCAM_RISER = (27.8, 33.9)                # x of its run north to J2 (6.1 mm)
P5V_BAND = (4.0, 6.6)                    # y of the +5V area there, south of the VCAM band (2.6 mm)
VCAM_PAST = 1.3                          # mm past J2's last VCAM pin that the VCAM areas on that layer reach
U31_XY = (33.0, 8.3)                     # the 1.8 V converter's cell, bottom side
P1V8_STRIP = (37.65, 38.2)               # x of the +1V8 strip on that layer from the converter to J2, under J2's east pad row


def supply_floods():
    """[(layer, net, x0, y0, x1, y1)]: +1V8 over the supply layer, round the strip at J1's camera pins. There the
    pairs leave their pads on the bottom side, the layer next to it: copper under them that vias cut
    into pieces would be a split reference plane to the audit, and no copper is only a stub off its plane."""
    x0, y0, x1, y1 = CSI_KEEP
    e = 0.3
    return [(POWER_LAYER, "+1V8") + box for box in ((e, e, x0, BH - e), (x1, e, BW - e, BH - e), (x0, e, x1, y0), (x0, y1, x1, BH - e))]


def supply_copper():
    """(areas, vias, no_vias) of the drawn supply copper: [(layer, net, x0, y0, x1, y1)], [(net, x, y)] and
    [(layer, x0, y0, x1, y1)], the boxes of an area's narrowest part where no via may stand."""
    pours, vias = [], []
    # VCAM at J1: its sixteen pins, the gap between the two rows and a strip below the lower row
    j1 = _span(df40_pads("J1", "VCAM"))
    patch = (j1[0], j1[1] - 0.9, j1[2], j1[3])
    pours += [("B.Cu", "VCAM") + patch]
    # The pins lie under the CSG324's first five ball columns (the 15 mm body reaches x = 14.0 on
    # F.Cu), so each via stands in the centre of a four-ball square, 0.4 mm from every ball, where a
    # 0.25 mm land keeps 0.24 mm to the nearest 0.40 mm round land. The centres are on a 1.6 mm
    # lattice, so each ball inside the patch keeps two of its four squares for its own dogbone.
    left = (U1_XY[0] - 8.5 * BALL_PITCH, U1_XY[1] - 8.5 * BALL_PITCH)     # the array's first ball centre (ball A1)
    # The lattice starts at the first square centre inside the patch, so the spots keep to the part
    # of the In8 band and strip the pour reaches: the band covers y up to 13.2 and the strip x up to
    # 16.85, and the vias have to land in those (with the lattice 0.8 mm lower only 5 of 9 did, 2.85 A).
    first = lambda p0, lo: math.ceil(round((lo - p0 - 0.4) / 0.8, 6))     # ball index of the first centre inside
    x0 = left[0] + 0.4 + 0.8 * first(left[0], patch[0])
    y0 = left[1] + 0.4 + 0.8 * first(left[1], patch[1])
    spots = [(round(x0 + 0.8 * i, 3), round(y0 + 1.6 * j, 3))
             for j in range(4) for i in range(4)]
    spots = [(x, y) for x, y in spots if patch[0] < x < patch[2] and patch[1] < y < patch[3]]
    vias += [("VCAM", x, y) for x, y in spots]
    pours += [(POWER_LAYER, "VCAM", patch[0], VCAM_BAND[0], 16.85, j1[3] - DF40_PAD[1]),
              (POWER_LAYER, "VCAM", patch[0], VCAM_BAND[0], VCAM_RISER[1], VCAM_BAND[1])]
    # VCAM at J2: the pins, twelve vias between the two rows, and the area under them on the supply layer
    j2 = _span(df40_pads("J2", "VCAM"))
    # The run north and the area under J2's pins end 1.3 mm past the last VCAM pin: the edge they share was
    # 3.3 mm long for the 3.0 mm the current needs, and one via of another net in it left 2.02 mm (37 K,
    # long route of 27 Nov). It is 4.4 mm now, and no via of another net may stand in any of it (no_vias):
    # a ground pin's escape via in the 1.3 mm north of the pins cut the edge to 3.66 mm and the audit
    # failed VCAM's 3.53 A. The box reaches the same north end as the area, so an escape via takes a
    # spot east of the edge instead.
    top = j2[3] + VCAM_PAST
    pours += [("F.Cu", "VCAM") + j2,
              (POWER_LAYER, "VCAM", VCAM_RISER[0], VCAM_BAND[1], VCAM_RISER[1], top),
              (POWER_LAYER, "VCAM", VCAM_RISER[1], j2[1] - 0.1, j2[2] - DF40_PAD[1], top)]
    no_vias = [(POWER_LAYER, VCAM_RISER[1] - 0.5, j2[1] - 0.1, j2[0] + DF40_PAD[1] + 0.19, top)]
    vias += [("VCAM", x, y) for x, y in _grid(j2[0] + DF40_PAD[1] + 0.45, j2[2] - DF40_PAD[1] - 0.45, j2[1] + 0.3, j2[3] - 0.5)]
    # +5V at J1: the two rows' pins are offset, so three boxes; four vias in the gap between the rows
    low = _span([b for b in df40_pads("J1", "+5V") if b[1] < J1_XY[1]])
    high = _span([b for b in df40_pads("J1", "+5V") if b[1] > J1_XY[1]])
    gap = (low[0], low[3] + 0.19, high[2], high[1] - 0.19)
    pours += [("B.Cu", "+5V", low[0], low[1], low[2], gap[1]), ("B.Cu", "+5V") + gap,
              ("B.Cu", "+5V", high[0], gap[3], high[2], high[3])]
    v5 = _grid(gap[0] + 0.45, gap[2] - 0.85, gap[1] + 0.4, gap[3] - 0.4, pitch=0.8)[:4]
    vias += [("+5V", x, y) for x, y in v5]
    e5 = (34.3, P1V8_STRIP[0] - 0.2)                                   # under J2, as far as the +1V8 strip under its east row
    pours += [(POWER_LAYER, "+5V", gap[0], P5V_BAND[0], gap[2] - 0.4, gap[3]),
              (POWER_LAYER, "+5V", gap[0], P5V_BAND[0], e5[1], P5V_BAND[1])]
    # No via of another net may stand in the strip between the four vias and the band: 1.8 mm wide
    # there, where the band is 2.6. The router put seven in it and the audit cut the strip to 0.30 mm
    # (+5V 112 K at 1.45 A, 28 Dec); the band keeps its vias, which its width can afford.
    no_vias += [(POWER_LAYER, gap[0], P5V_BAND[1], gap[2] - 0.4, min(y for _, y in v5) - 0.4)]
    # +5V at the sensor switch (pin 6 and its capacitor) and at J2's four pins
    p6 = (U34_XY[0] + 0.7, U34_XY[1] - 0.85, U34_XY[0] + 2.1, U34_XY[1] - 0.39)
    pours += [("B.Cu", "+5V", p6[0], p6[1] - 0.85, p6[2], p6[3])]
    vias += [("+5V", p6[0] + 0.35, p6[1] - 0.5), ("+5V", p6[0] + 1.05, p6[1] - 0.5)]
    j2v = _span(df40_pads("J2", "+5V"))
    pours += [("F.Cu", "+5V") + j2v, (POWER_LAYER, "+5V", e5[0], P5V_BAND[1], e5[1], j2v[3] + 0.2)]
    mid = (j2v[1] + j2v[3]) / 2
    vias += [("+5V", J2_XY[0] - 0.4, mid), ("+5V", J2_XY[0] + 0.4, mid)]
    # +5V_SENS: switch pin 1 and its capacitor, the strip north on the bottom side, three vias, the bar under J4
    pours += [("B.Cu", "+5V_SENS", SENS_RISER[0], U34_XY[1] - 0.85, U34_XY[0] - 0.7, U34_XY[1] - 0.45),
              ("B.Cu", "+5V_SENS", SENS_RISER[0], U34_XY[1] - 0.85, SENS_RISER[1], SENS_BAR[1] - 0.2),
              ("B.Cu", "+5V_SENS", SENS_RISER[0] - 0.4, SENS_BAR[0] + 0.2, SENS_RISER[1] + 1.1, SENS_BAR[1] - 0.2)]
    centre = (SENS_BAR[0] + SENS_BAR[1]) / 2
    vias += [("+5V_SENS", SENS_RISER[0] - 0.1 + SUPPLY_VIA_PITCH * i, round(centre, 3)) for i in range(3)]
    # The 0.5 mm strip north on the bottom side takes no via of another net: one at (32.985, 25.0) cut
    # it to 0.14 mm (+5V_SENS 37 K at 1 A, 28 Dec). The three vias at its north end stay outside the box.
    no_vias += [("B.Cu", SENS_RISER[0], U34_XY[1] - 0.85, SENS_RISER[1], centre - 0.5)]
    xs = [J4_X[1] - 0.5 * i for i, name in enumerate(j4_pins()) if name == "+5V_SENS"]
    pours += [("F.Cu", "+5V_SENS", min(xs) - FFC_PAD[0] / 2, SENS_BAR[0], max(xs) + FFC_PAD[0] / 2, SENS_BAR[1])]
    pours += [("F.Cu", "+5V_SENS", x - FFC_PAD[0] / 2, J4_PAD_Y, x + FFC_PAD[0] / 2, SENS_BAR[0]) for x in xs]
    # +1V8 to J2 (0.4 A): from the converter's inductor one filled via in its pad down to a strip on the supply
    # layer that runs north under J2's east pad row, where no via of another net can stand anyway (a pad
    # row 0.4 mm apart lies over it), then east past the row's end to two vias and a strip on the top side
    # across both +1V8 pins. Left to the flood and the router, that current went through a 0.09 mm track
    # on In5 (44 K, 27 Nov). Not along the board's edge: the camera pairs of the east row change layer
    # there, and with a strip in that margin two of them no longer routed coupled (28 Nov).
    l31 = (U31_XY[0] + 4.9, U31_XY[1] + 0.4, U31_XY[0] + 5.45, U31_XY[1] + 2.0)       # the inductor's +1V8 pad
    pins = _span(df40_pads("J2", "+1V8"))
    xe = 39.35                                                                         # the two vias east of the row
    pours += [(POWER_LAYER, "+1V8", P1V8_STRIP[0], l31[1] - 0.25, P1V8_STRIP[1], pins[3] - 0.02),
              (POWER_LAYER, "+1V8", P1V8_STRIP[1], pins[1] - 1.1, xe + 0.35, pins[3] - 0.02),
              ("F.Cu", "+1V8") + pins,
              ("F.Cu", "+1V8", pins[2], pins[1] - 0.05, xe + 0.25, pins[3] + 0.05),
              ("F.Cu", "+1V8", xe - 0.35, pins[1] - 0.7, xe + 0.25, pins[3] + 0.05)]
    vias += [("+1V8", P1V8_STRIP[0] + 0.35, l31[1] + 0.02), ("+1V8", xe, pins[1] - 0.45), ("+1V8", xe, pins[3] - 0.1)]
    no_vias += [(POWER_LAYER, P1V8_STRIP[0] - 0.05, l31[1] + 0.5, P1V8_STRIP[1] + 0.05, pins[1] - 1.2)]
    rnd = lambda rows: [row[:-4] + tuple(round(v, 3) for v in row[-4:]) for row in rows]
    return rnd(pours), vias, rnd(no_vias)


# ---- FPGA decoupling under the array ----------------------------------------
# The FPGA's interior balls each take a via in the ball's own land (tools/route.py, VIA_IN_PAD), so
# nothing of another net may sit under the array on the bottom side: a 0201 pad does not fit between
# two of those vias at 0.5 mm. The one place a capacitor fits is straight across a diagonal pair of
# a supply ball and a ground ball, 0.71 mm apart: a 0201 turned 45 degrees lands a pad on each via,
# the shortest loop the board can give. The rest of the decoupling sits round the array.
DIAGONAL_RAILS = ["+1V0", "+1V8", "+3V3"]   # in order of priority
CAP_0201_HALF = 0.765                    # half the courtyard box of a 0201 turned 45 degrees


def diagonal_caps():
    """[]: nothing sits under the array in this package.

    In the 0.5 mm ASG256 the Lattice board first used, a 0201 turned 45 degrees could span a diagonal
    pair of a supply ball and a ground ball, 0.71 mm apart. On the 0.8 mm grids (CBG256, CSG324) the
    same diagonal is 1.13 mm, too far for an 0201; the three capacitors that scheme gave stand in the
    ring beside the array instead (build())."""
    return []


def diagonal_rot(supply, gnd):
    """Rotation of a bottom-side 0201 that puts pad 1 on the supply ball and pad 2 on the ground ball.
    The bottom side is mirrored, so these differ from the top side's (checked in tools/kicad.py)."""
    (x0, y0), (x1, y1) = ball_xy(supply), ball_xy(gnd)
    return {(-1, -1): 45, (-1, 1): -45, (1, -1): 135, (1, 1): -135}[(1 if x0 > x1 else -1, 1 if y0 > y1 else -1)]


# ---- The board ------------------------------------------------------------
def build():
    b = Board("uno_capture", "capture-board", "Capture board", BW, BH, layers=12, thickness=PCB["uno_capture"])
    b.keep = [(None, 7.5, 26.5)]         # between the two flat-cable connectors, both sides

    # ---- top side: connectors, FPGA, flash, clock, sensors ----
    b.add("U1", "FPGA", *U1_XY, {ball: ball_net(fn) for fn, ball in BALLS}, rot=90,
          nc={ball: ball_open(fn) for fn, ball in BALLS if not ball_net(fn) and ball_open(fn)})
    b.add("J2", "DF40_J3", *J2_XY, pinmap(j2_pins()), rot=90)
    b.add("J3", "FFC60", FFC_X, 2.79, pinmap(j3_pins(), MP="GND"))
    b.add("J4", "FFC60", FFC_X, BH - 2.79, pinmap(j4_pins(), MP="GND"), rot=180)
    # Master SPI x1: the flash's WP# and HOLD# are pulled up to +3V3 (UG470 Figure 2-10); the FPGA's
    # D02 and D03 are not used in x1 mode and stay open.
    b.add("U2", "FLASH", 10.2, 21.0, {1: "CFG_MCSN", 2: "CFG_MISO_D1", 3: "CFG_WP", 4: "GND",
                                      5: "CFG_MOSI_D0", 6: "CFG_MCLK", 7: "CFG_HOLD", 8: "+3V3", 9: "GND"})
    # The oscillator stands above the array beside the clock ball P17 (MRCC, bank 14): the CSG324 body
    # reaches y = 9.5 and leaves no room between the array and J3.
    b.add("Y1", "TCXO", 25.1, 28.8, {2: "GND", 3: "CLK25_TCXO", 4: "+3V3"},
          nc={1: "enable / no-connect pad of the oscillator; confirm when the part is chosen"})
    # The three sensors stood on the top side right over J1's camera pins (the IMU at y = 15.6, the
    # barometer at 11.2), so the twelve pairs had nowhere beside their pins to change layer and ran
    # round the end of the connector. They now leave a strip clear of top-side parts on both sides of
    # J1's two rows from x = 3 to 11 (CSI_KEEP; tests/test_design.py holds it).
    b.add("U20", "IMU", 5.0, 18.3, {1: "IMU0_MISO", 4: "IMU0_INT1", 5: "+1V8", 6: "GND", 7: "GND",
                                    8: "+1V8", 9: "IMU0_CLKIN", 12: "IMU0_CS_N", 13: "IMU0_SCLK",
                                    14: "IMU0_MOSI"},
          nc={"2 3 10 11": "reserved; may be left open (TDK signal table)"})
    b.add("U21", "MAG", 5.1, 21.7, {"A1": "MAG_INT", "A2": "IMU0_AUX_SDA", "A3": "IMU0_AUX_SCL",
                                    "B1": "GND", "B2": "GND", "B3": "+1V8", "C1": "+1V8",
                                    "C2": "MAG_CRST", "C3": "GND"})
    b.add("U22", "BARO", 5.2, 9.2, {1: "+1V8", 2: "IMU0_AUX_SCL", 3: "GND", 4: "IMU0_AUX_SDA", 5: "GND",
                                    6: "+1V8", 7: "BARO_INT", 8: "GND", 9: "GND", 10: "+1V8"})
    b.row(2.4, 17.2, [("C", "100n", "+1V8", "GND"), ("C", "100n", "+1V8", "GND"),
                      ("R", "2.2k", "IMU0_AUX_SCL", "+1V8"), ("R", "2.2k", "IMU0_AUX_SDA", "+1V8")],
          side="top", per_row=1, dy=0.9)
    b.two("C", "2.2u", "MAG_CRST", "GND", 2.2, 22.3, size="0603", rot=90, side="top")   # low-ESR X7R: 400 mA pulses
    # Configuration straps (UG470): M[2:0] = 001 sets Master SPI x1 (M0 up, M1 and M2 down, 1 k each);
    # PUDC_B high keeps the user I/O 3-stated while the FPGA configures; FCS_B, INIT_B, PROGRAM_B and
    # DONE pull up to VCCO_0 (4.7 k or 10 k); the flash's WP# and HOLD# pull up to +3V3 (2.4 k in
    # Figure 2-10). One row from x = 9.2 to 27.8 along the bottom edge, below the 15 mm body.
    b.row(9.2, 8.3, [("C", "100n", "+1V8", "GND"), ("C", "100n", "+3V3", "GND"), ("C", "100n", "+3V3", "GND"),
                     ("R", "10k", "CFG_MCSN", "+3V3"), ("R", "4.7k", "CFG_PROGRAMN_F", "+3V3"),
                     ("R", "4.7k", "CFG_INITN", "+3V3"), ("R", "4.7k", "CFG_DONE_F", "+3V3"),
                     ("R", "1k", "CFG_M0", "+3V3"), ("R", "1k", "CFG_M1", "GND"), ("R", "1k", "CFG_M2", "GND"),
                     ("R", "1k", "CFG_PUDC_B", "+3V3"), ("R", "2.2k", "CFG_WP", "+3V3"),
                     ("R", "2.2k", "CFG_HOLD", "+3V3")], side="top")
    # PROGRAMN and DONE are 3.3 V lines of the FPGA's configuration bank; the module's GPIO 62 and 63
    # at the other end of J1 are 1.8 V pins (found 3 Dec: they were wired straight through).
    #   PROGRAMN  one N-FET, gate on +1V8: the module pulls its side low and the FET pulls the FPGA's
    #             side low; released, each side goes to its own rail. With this board off (+1V8 at
    #             0 V) the FET is off and the module's pin sees 10 k to a dead rail, not 3.3 V.
    #   DONE      only ever read by the module: two 100 k halve it to 1.6 V, above the 1.17 V a 1.8 V
    #             input needs, and load the FPGA's 4.7 k pull-up by 2 %.
    # They sit on the bottom side: the gap in the decoupling field east of J1 for the FET, and the
    # clear band above the decoupling rows, north of the camera keep-out strip, for the resistors.
    b.add("Q1", "QLVL", 23.1, 16.0, {1: "+1V8", 2: "CFG_PROGRAMN", 3: "CFG_PROGRAMN_F"}, rot=90,
          side="bottom")
    b.row(18.0, 10.85, [("R", "10k", "CFG_PROGRAMN", "+1V8"), ("R", "100k", "CFG_DONE_F", "CFG_DONE"),
                        ("R", "100k", "CFG_DONE", "GND")], side="bottom", per_row=3)
    for i, net in enumerate(("JTAG_TCK", "JTAG_TMS", "JTAG_TDI", "JTAG_TDO", "+3V3", "GND", "SPI_MISO")):
        # one column between the FPGA and the VCAM band's run north, and the last above the FPGA
        # (they stood where that band now lies)
        # the CSG324's 15 mm body leaves a 4.6 mm channel between the array and J2, where the column
        # stands (tracks may still cross it on the inner layers); the seventh pad is on the bottom side
        # where the SerDes reference resistors stood, beside J1's SPI_MISO pin
        b.add(f"TP{i + 1}", "TP", *((32.35, 10.8 + i * 2.3) if i < 6 else (2.5, 18.3)), {1: net},
              side="bottom" if i == 6 else "top")
    b.add("D20", "LED", 32.5, 25.0, {1: "GND", 2: "LED_A"})      # right of its resistor row, clear of the VCAM band
    b.row(27.5, 25.15, [("R", "1k", "LED_STATUS", "LED_A"), ("R", "2.2k", "CAM_I2C0_SCL", "+3V3"),
                        ("R", "2.2k", "CAM_I2C0_SDA", "+3V3")], side="top")      # clear of the 15 mm body above y = 24.75
    b.row(27.5, 25.95, [("R", "2.2k", "CAM_I2C1_SCL", "+3V3"), ("R", "2.2k", "CAM_I2C1_SDA", "+3V3"),
                        ("R", "10k", "ADP_PRSNT_N", "+1V8")], side="top")
    # idle levels while the FPGA is unconfigured: RS-232 inputs at mark; RS-485 receive lines
    # defined while the receiver is disabled during transmit. Clear of J2's longer body.
    b.row(14.0, 26.8, [("R", "10k", f"UART{i}_TXD", "+3V3") for i in range(4)]
          + [("R", "10k", f"UART{i}_RXD", "+3V3") for i in range(4, 8)], side="top", per_row=8)

    # ---- bottom side, lower strip (next to J3): CAN, RS-232, RS-485 ----
    for i in range(5):
        a, c = 2 * i, 2 * i + 1
        stb = "CAN_STB_A" if i < 3 else "CAN_STB_B"
        b.add(f"U{3 + i}", "CAN", CAN_XY[0] + CAN_XY[1] * i, CAN_XY[2],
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
    # The other four +5V capacitors of that row follow it (28 Nov): in the row they stand under the camera
    # pairs' way east from J1, and C19 and C21 were left open at the end of both long routes of 26 and
    # 27 Nov, their pads with no place for a via. On the top side between J3 and the row at y = 8.3,
    # each above the transceiver it serves (U3, U5, U6, U7; C23 is beside U4), nothing lies over them.
    for ref, unit in (("C17", 0), ("C19", 2), ("C21", 3), ("C25", 4)):
        cap = next(p for p in b.parts if p.ref == ref)
        assert cap.pins == {"1": "+5V", "2": "GND"}, (ref, cap.pins)
        cap.x, cap.y, cap.rot, cap.side = CAN_XY[0] + CAN_XY[1] * unit, 7.3, 0, "top"
    # The RS-232 chips' +3V3 pin (14) is in the pad row nearest the edge. At y = 2.6 its plane via had
    # no spot: 0.6 mm from the edge and 0.225 mm from the pad cannot both hold on the 0.1 mm via
    # grid, so U8.14 and U9.14 were left open on every route. 0.15 mm higher (and the RS-485 row
    # above with them, whose courtyards they touch) gives the via its spot.
    rs232_caps = []
    for i, x in enumerate(RS232_X):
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
        b.add(f"U{14 + i}", "RS485", RS485_X[0] + RS485_X[1] * i, 6.45,
              {1: f"UART{n}_RXD", 2: f"RS485_DE{n}", 3: f"RS485_DE{n}", 4: f"UART{n}_TXD", 5: "GND",
               6: f"RS485_{n}_A", 7: f"RS485_{n}_B", 8: "+3V3"}, side="bottom")
    b.caps(37.3, 5.85, ["+3V3"] * 4, per_row=2)

    # ---- bottom side, middle: compute-board link and FPGA decoupling ----
    b.add("J1", "DF40_J4", *J1_XY, pinmap(j1_pins()), side="bottom")
    # The 80-pin J1 occupies the middle of the bottom side, and the FPGA's balls carry vias in their
    # pads (see diagonal_caps), so the FPGA decoupling sits round the array: below and left of it
    # beside J1, a row above it, a column on its right, a strip on the top side beside its edge, and a
    # 0201 straight across each diagonal supply-ground pair of balls that has room.
    b.caps(22.5, 11.92, ["+1V0"] * 4, per_row=2)
    b.caps(14.4, 16.9, ["+1V0", "+1V0", "+1V8", "+1V8"], per_row=2)
    b.caps(14.6, 21.8, ["+1V0"] * 4 + ["+1V8"] * 3)
    b.caps(26.0, 13.6, ["+1V0"] * 2 + ["+1V8"] * 3 + ["+3V3"] * 2, per_row=1)
    # The CSG324's 15 mm body takes the top-side strip from x = 13.75 to 29.25: the top row stops at
    # six and the rest of the 1.8 V and 1.0 V decoupling, whose banks gained balls, stands in the
    # second row above it (y = 25.75, below the UART pull-ups).
    b.caps(4.6, 24.85, ["+3V3"] * 6, per_row=6, side="top")
    b.caps(4.6, 25.75, ["+1V8"] * 5 + ["+1V0"] * 4, per_row=9, side="top")
    b.caps(11.5, 23.0, ["+1V0", "+1V0", "+1V8", "+3V3"], value="4.7u", size="0402", per_row=4)
    # No capacitor stands under the array in this package: a diagonal pair of balls is 1.13 mm apart,
    # too far for an 0201 to span, and the grid's vias leave no other room. The three 0201s the
    # diagonal scheme gave the ASG256's array sit in the ring east of it instead.
    for i, rail in enumerate(("+1V0", "+1V8", "+3V3")):
        b.two("C", "100n", rail, "GND", 30.3, 13.0 + i * 1.0, side="top")
    # CAN: keep TXD recessive and the transceivers in standby while the FPGA is unconfigured
    can_tx = [f"CAN{i}_TXD" for i in range(10)]
    b.row(2.0, 20.4, [("R", "2.2k", n, "+1V8") for n in can_tx[:8]], per_row=8)
    b.row(2.0, 21.3, [("R", "2.2k", n, "+1V8") for n in can_tx[8:]]
          + [("R", "2.2k", "CAN_STB_A", "+1V8"), ("R", "2.2k", "CAN_STB_B", "+1V8")], per_row=4)

    # ---- bottom side, right: power ----
    b.buck("U30", 27.0, 8.3, "+1V0", "66.5k", "CAPT_PWR_EN", "CAPT_PGOOD")
    b.buck("U31", *U31_XY, "+1V8", "200k", "CAPT_PWR_EN", "CAPT_PGOOD")
    b.buck("U32", 27.0, 13.8, "+3V3", "453k", "CAPT_PWR_EN", "CAPT_PGOOD")
    # The feedback triples of U30 and U31 stood at x 27.8..30.9, on the FPGA's east edge where its
    # escape vias crowd the strip, and at 33.8..36.9, under J2. They now stand at their converters'
    # output capacitors, and U31's east of J2 in the free margin, so the FB node and its tracks get
    # room (4 Dec: six of the twenty-three links left open were these).
    for ref, value, pins, x in (("R61", "66.5k", {"1": "+1V0", "2": "+1V0_FB"}, 30.8), ("R62", "100k", {"1": "+1V0_FB", "2": "GND"}, 32.35),
                                ("C96", "120p", {"1": "+1V0", "2": "+1V0_FB"}, 33.9), ("R63", "200k", {"1": "+1V8", "2": "+1V8_FB"}, 40.0),
                                ("R64", "100k", {"1": "+1V8_FB", "2": "GND"}, 41.55),
                                ("C100", "120p", {"1": "+1V8", "2": "+1V8_FB"}, 43.1)):
        found = [q for q in b.parts if q.side == "bottom" and q.pins == pins and q.value.split()[0] == value]
        assert len(found) == 1, (ref, pins, [q.ref for q in found])          # found by value and nets: numbering moves
        found[0].x, found[0].y = x, 13.2
    b.add("U34", "SW5V", *U34_XY, {1: "+5V_SENS", 2: "SENS_ILIM", 3: "SENS_FAULT_N", 4: "SENS_EN",
                                   5: "GND", 6: "+5V", 7: "GND"}, side="bottom")
    # Each capacitor beside the pin it serves, inside that pin's supply area (supply_copper): the output
    # capacitor left of pin 1, upright, its supply pad next to the pin; the input capacitor right of pin 6.
    b.two("C", "10u", "+5V_SENS", "GND", SENS_RISER[0] + 0.2, U34_XY[1] - 0.95, size="0402", rot=270)
    b.two("C", "1u", "+5V", "GND", U34_XY[0] + 2.3, U34_XY[1] - 0.7, size="0402")
    # These two rows start 1.9 and 2 mm further left than they did: the +5V_SENS strip runs north at
    # x = 32.6 to 33.1 on this side, where the last part of each row stood.
    b.row(25.6, 19.9, [("R", "24.9k", "SENS_ILIM", "GND"), ("R", "10k", "SENS_FAULT_N", "+1V8"),
                       ("R", "100k", "SENS_EN", "GND"), ("R", "100k", "CAPT_PWR_EN", "GND"),
                       ("R", "10k", "CAPT_PGOOD", "+1V8")])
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
        b.add(ref, "BUF", x, BUF_Y, pins, rot=rot, side="bottom",
              nc={18 - i: "output of an unused channel" for i in range(len(b_side), 8)})
        # J4's sixty pads lie on the top side over y = 27.76 to 28.86, and no through via stands in a
        # pad: every pin of the four buffers leaves towards the FPGA on the bottom side alone until it is
        # past that strip. The buffers' capacitors and pull resistors stood in it in two rows (116 pads,
        # ten of them plane pads with no place for their via, and the 5 V echo nets crossed the buffers'
        # FPGA side to reach theirs); seven of the 23 connections left open on 26 Nov were buffer pins
        # closed in there. They now stand clear of it, on the FPGA's side.
        # the capacitor: in the row below the echo pull-downs, beside the trigger pull-downs or under the echo buffer
        echo = pulls[0][2].endswith("_5V")
        b.two("C", "100n", vcc, "GND", x + (-1.55 if echo else -3.1 if x < FFC_X else 3.1), PULL_Y - 0.9)
        for i, (kind, value, net, gnd) in enumerate(pulls):
            if net.endswith("_5V"):     # an echo input's pull-down: under its own J4 pin, one via from it
                px = J4_X[1] - 0.5 * j4_pins().index(net)
                b.two(kind, value, net, gnd, px, PULL_Y - (0.9 if px > J4_X[1] - 1.75 else 0))    # the last: a row lower, clear of R105
            else:
                b.two(kind, value, net, gnd, x - 1.55 + (i % 3) * 1.55, PULL_Y - 0.9 * (1 + i // 3))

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
        if kind in ("trig", "echo"):
            assert abs(c - BUF_X[kind + ("_left" if arg is left else "_right")]) < 1e-6, (kind, c)     # toward() counts on it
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
            b.add(f"D{next(esd_ref)}", "ESD8", c, BH - 2.2, dict(pinmap(arg), **{"9": "GND"}), side="bottom",
                  nc={i: "spare protection channel" for i in range(len(arg) + 1, 9)})
            series = [f"GPIO{g}" for g in range(8) if f"GPIO{g}_F" in arg] + [n for n in IMU1 if n + "_F" in arg]
            if series:              # 33 ohm series resistors of the direct lines, under their ESD array;
                # the array between the buffers is over J4's pad row and has its two rows below the strip too
                over_j4 = J4_X[0] < c < J4_X[1]
                b.row(c - 0.775, PULL_Y - 0.9 if over_j4 else PULL_Y + 1.9, [("R", "33R", n, n + "_F") for n in series], per_row=2, dy=-0.9)

    b.fiducials("top", [(2.5, 8.6), (32.5, 8.9), (2.5, 25.5)])
    b.fiducials("bottom", [(3.0, 24.0), (FFC_X + 2.0, 25.4), (BW - 2.5, 25.0)])     # the middle one clear of the array
    b.pours, b.vias, b.no_vias = supply_copper()
    b.floods = supply_floods()
    b.label = ("UNO-CAP", 31.6, BH / 2 + 9.9, "top")
    b.drawings.append((0, ADP_Y0, BW, ADP_H, "camera adapter outline (above, 3.0 mm)"))
    b.notes = ["Placement and nets only. Not routed, so not ready to fabricate.",
               "No mounting holes: the case grips both short edges between the flat-cable connectors."]
    return b
