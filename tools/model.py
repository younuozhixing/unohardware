"""Shared model: a Board is a list of Parts, each with a footprint, a position
and a pin-to-net map. Everything else (KiCad files, BOM, netlist, viewer) is
generated from this.

Coordinates are millimetres, origin at the board's lower-left corner, y up,
always seen from the top side (bottom-side parts are seen through the board).
"""
import math
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
errors = []


def err(msg):
    errors.append(msg)


def atomic_write(path, text, encoding="utf-8"):
    """Write a file so an interrupted run cannot leave half of one: write beside it, then replace.
    Every generated file the tools read back (status, pairs, the viewer page) goes through this, so
    a crash leaves the previous copy, not a truncated one. It lives here, not in kicad.py, so the
    tools that run without KiCad's Python (tools/lcsc.py) can use it too."""
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding=encoding, newline="") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


# One outline for every board in the stack. It was set by the first compute module (39 x 33 mm plus
# 0.5 mm all round); the module now fitted is 37 x 30 mm and the outline has stayed.
# There are no mounting holes: the case holds each board by its two short edges, so nothing may
# sit within EDGE_KEEP of a short edge where the case grips (Board.keep).
BW, BH = 60.0, 40.0
EDGE_KEEP = 1.2
CORNER = 0.8                      # board corner radius
REVISION = "A"
ADP_Y0, ADP_H = 5.0, 24.0         # widest adapter card (HDMI), centred on the capture board
PCB = {"uno_capture": 1.2, "uno_adp_hdmi": 1.0, "uno_adp_gmsl": 1.0, "uno_adp_gmsl12": 1.0, "uno_compute": 1.2,
       "uno_som": 1.2}
GAP_ADAPTER, GAP_COMPUTE = 3.0, 4.0     # board-to-board distance set by the two mezzanine connectors
GAP_FRAME = 1.5                         # compute board to the module frame: DF40C plug in a DF40C receptacle

# Nominal body heights in mm, used for the clearance check and the 3D model. Sensor heights are
# from their data sheets; the rest are typical values for the package and must be confirmed.
HEIGHT = {"FPGA": 1.1, "FLASH": 0.8, "TCXO": 0.8, "CAN": 1.1, "CAN_ESD": 1.1, "RS232": 1.0, "RS485": 0.6,
          "BUF": 1.0, "ESD8": 0.8, "IMU": 0.81, "MAG": 0.5, "BARO": 0.8, "BUCK": 1.0, "L470n": 1.0,
          "LDO12": 0.4, "SW5V": 0.8, "FFC60": 2.0, "LED": 0.5, "HDMI_D": 3.2, "RETIMER": 0.8,
          "I2CMUX": 1.2, "EEPROM": 0.6, "ESD4": 0.6, "DESER": 0.8, "POC_SW": 0.8, "POC_SWB": 0.8, "XTAL25": 0.6,
          "L_POC": 2.5, "L_POC1": 1.0, "UFL": 2.5, "0201": 0.33, "0402": 0.55, "0603": 0.9,
          "BUCK12": 1.2, "L3u3": 1.2, "DF40_S15": 1.5,
          # compute board. Data-sheet maxima: TPS54560DDA 1.7, XGL6030 3.1, PDS560 PowerDI5 1.15, 2410 fuse
          # 2.16 + 0.20, SMBJ 2.44, PowerPAK 1212-8 1.12, FUSB302B 0.8, MAYA-W2 2.02 + 0.1, USB4080 3.16
          # (GCT drawing), Pico-Lock 2 + 0.15 (Molex 5040500000-SD), F32Q 2.00 + 0.20 general tolerance
          # (Amphenol A-S0200). Not from a manufacturer drawing: SOT-23-6 and SOT-23 (JEDEC outlines) and
          # the large capacitors (typical maxima).
          "BUCK60": 1.7, "L6u8": 3.1, "SCH60": 1.15, "FUSE7": 2.36, "TVS36": 2.44, "QREV": 1.12, "IDEAL": 1.45,
          "PDCTL": 0.8, "MAYA": 2.12, "USBC": 3.16, "BATT": 2.15, "FAN_HDR": 2.15, "FFC18": 2.2, "QFAN": 1.12, "QLVL": 1.12,
          "0805": 1.45, "1206": 1.8}


def height(part):
    return HEIGHT.get(part.key, HEIGHT.get(part.value.split()[-1], 0.0))


# Part catalogue: key -> manufacturer part, function, KiCad footprint, source.
# Footprints are "Library:Name" from the stock KiCad libraries, or "uno:Name"
# for the two land patterns built in tools/kicad.py.
CATALOG = {
    "FPGA": ("AMD XC7A100T-2CSG324I", "FPGA, 324-ball 15x15 mm, 0.8 mm pitch",
             "uno:AMD_CSG324_15x15mm_P0.8mm",
             "AMD package pinout file xc7a100tcsg324pkg.txt (UG475; vendor/amd_xc7a100t_csg324_pinout.csv): "
             "18 x 18 balls, rows A-V without I/O/Q/S, columns 1-18, 0.8 mm pitch, 210 HR user I/O. "
             "UG475 v1.17 Table 1-4: CSG324 body 15 x 15 mm, ball 0.5 mm, pitch 0.8 mm; land 0.40 mm as in "
             "KiCad's BGA-324_15.0x15.0mm_Layout18x18_P0.8mm_Ball0.5mm_Pad0.4mm_NSMD, whose 17 mm courtyard "
             "the uno: footprint replaces with 15.5 mm. In stock at JLCPCB (C1521791) when chosen on 27 Dec "
             "to replace the Lattice LFCPNX-100-9CBG256I, which was not; the XC7A50T-2CSG324I has the same "
             "324 balls and fits the same land pattern. DS181 v1.22, UG470 v1.4, UG480 v1.9, UG475 v1.17"),
    "FLASH": ("Winbond W25Q128JVPIQ", "QSPI flash 128 Mbit, 3.3 V",
              "Package_SON:WSON-8-1EP_6x5mm_P1.27mm_EP3.4x4.3mm", "Winbond data sheet rev I"),
    "TCXO": ("ECS-TXO-2016-33-250-TR", "25 MHz TCXO, 3.3 V CMOS, +/-2.5 ppm",
             "Oscillator:Oscillator_SMD_SiT_PQFN-4Pin_2.0x1.6mm",
             "ECS ECS-TXO-2016 data sheet Rev.2019: pads 1 tri-state (high or open = active), 2 GND, "
             "3 out, 4 Vdd; pin 1 is left open, which the sheet defines as active"),
    "CAN": ("TI TCAN1046AVDYYRQ1", "Dual CAN-FD transceiver, 8 Mbps",
            "uno:Texas_DYY0014A_SOT-23-THIN-14", "TI data sheet SLLSFL8A (pins and land pattern)"),
    "CAN_ESD": ("TI ESD2CAN24DCKRQ1", "CAN bus ESD diode pair, 24 V, 3 pF",
                "Package_TO_SOT_SMD:SOT-323_SC-70", "TI data sheet (ESD2CAN24-Q1)"),
    "RS232": ("TI TRSF3232EIRGTR", "RS-232 2T/2R, 1 Mbps",
              "Package_DFN_QFN:VQFN-16-1EP_3x3mm_P0.5mm_EP1.68x1.68mm", "TI data sheet SLLS825C"),
    "RS485": ("TI THVD1420DRLR", "RS-485 half duplex, 12 Mbps, 3.3 V",
              "Package_TO_SOT_SMD:SOT-583-8", "TI data sheet SLLSF78B"),
    "BUF": ("TI SN74LV8T245RKSR", "8-bit level-shifting buffer",
            "Package_DFN_QFN:DHVQFN-20-1EP_2.5x4.5mm_P0.5mm_EP1x3mm", "TI data sheet SCLS907A"),
    "ESD8": ("TI TPD8E003DQDR", "8-channel ESD array",
             "Package_SON:Nexperia_HUSON-8_USON-8-1EP_1.35x1.7mm_P0.4mm_EP0.4x1.2mm",
             "TI data sheet SLLSE38B; stock footprint of the same 1.35x1.7 mm, 0.4 mm outline"),
    "IMU": ("TDK ICM-45686", "6-axis IMU",
            "Package_LGA:LGA-14_3x2.5mm_P0.5mm_LayoutBorder3x4y", "TDK data sheet DS-000577 (pins, package drawing)"),
    "MAG": ("Bosch BMM350", "3-axis magnetometer",
            "Package_CSP:WLCSP-9_1.21x1.22mm_Layout3x3_P0.4mm", "Bosch data sheet BST-BMM350-DS001"),
    "BARO": ("Bosch BMP581", "Barometer",
             "uno:Bosch_BMP581_LGA-10",
             "Bosch BST-BMP581-DS004 Figure 32: 0.325 x 0.30 lands on a 1.525 mm frame, 0.20 mm apart; "
             "no vias or tracks under the part (section 8.2)"),
    "BUCK": ("TI TPS62823DLCR", "Buck converter 3 A, adjustable",
             "Package_SON:Texas_VSON-HR-8_1.5x2mm_P0.5mm", "TI data sheet SLVSDV6C"),
    "L470n": ("Murata DFE201610P-R47M", "Inductor 470 nH, 2.0x1.6 mm",
              "Inductor_SMD:L_Murata_DFE201610P",
              "Murata DFE201610P data sheet: Isat 4.0 A max at a 30 % inductance drop, Itemp 3.1 A "
              "max, so 3.1 A is the allowable DC current; the buck's 1.5 A is 48 % of it"),
    "LDO12": ("TI TLV75512PDQNR", "LDO 1.2 V, 500 mA",
              "Package_SON:Texas_X2SON-4_1x1mm_P0.65mm", "TI data sheet (TLV755P)"),
    "SW5V": ("TI TPS2553DRVR", "Current-limited 5 V switch",
             "Package_SON:WSON-6-1EP_2x2mm_P0.65mm_EP1x1.6mm", "TI data sheet (TPS2553)"),
    "DF40_J4": ("Hirose DF40HC(4.0)-80DS-0.4V(51)", "80-pin mezzanine receptacle, 4.0 mm stack",
                "Connector_Hirose_DF40:Hirose_DF40HC(4.0)-80DS-0.4V_2x40_P0.4mm", "KiCad library (Hirose drawing)"),
    "DF40_J3": ("Hirose DF40HC(3.0)-80DS-0.4V(51)", "80-pin mezzanine receptacle, 3.0 mm stack",
                "Connector_Hirose_DF40:Hirose_DF40HC(3.0)-80DS-0.4V_2x40_P0.4mm", "KiCad library (Hirose drawing)"),
    "DF40_S15": ("Hirose DF40C-80DS-0.4V(51)", "80-pin mezzanine receptacle, 1.5 mm stack",
                 "uno:Hirose_DF40C-80DS-0.4V_NoSilk", "KiCad library (Hirose drawing), silkscreen left off"),
    "DF40_P15": ("Hirose DF40C-80DP-0.4V(51)", "80-pin mezzanine plug, on the module frame",
                 "uno:Hirose_DF40C-80DP-0.4V_NoSilk", "KiCad library (Hirose drawing), silkscreen left off"),
    "SOM": ("IMDT IM-SOM-8553", "Compute module: Qualcomm QCS8550, 8 cores, 8 GB LPDDR5X, 128 GB UFS 3.1; "
            "37 x 30 mm, 504-pad BGA at 0.6 mm pitch", "uno:IMDT_SOM_BGA504",
            "IMDT carrier footprint imdt_cb_504bga-V3 (pad positions, cut-out), layout guide IM-DOC-0281-01 "
            "(16 mil land, 20 mil mask, 16 mil square paste) and pin map IM-DOC-0242-08, from wiki.imd-tec.com"),
    "DF40_P": ("Hirose DF40C-80DP-0.4V(51)", "80-pin mezzanine plug",
               "Connector_Hirose_DF40:Hirose_DF40C-80DP-0.4V_2x40-1MP_P0.4mm", "KiCad library (Hirose drawing)"),
    "BUCK12": ("TI TPS563200DDCR", "Buck converter, 17 V in, 3 A, fixed 650 kHz",
               "Package_TO_SOT_SMD:SOT-23-6", "TI data sheet SLVSDB4C"),
    "L3u3": ("TDK SPM3012T-3R3M-LR", "Inductor 3.3 uH, 3.2x3.0x1.2 mm, 2.7 A saturation",
             "uno:TDK_SPM3012T",
             "LCSC C307802 (3757 in stock); the Bourns SRP3012TA it replaces is at zero, and no stocked "
             "3012 part shares its land (1.10 x 1.45 pads at 3.00 mm), so this one is drawn to TDK's: "
             "1.10 x 1.80 pads at 2.60 mm. TDK SPM3012-LR data sheet: 3.3 uH +/-20 %, Isat 2.7 A (30 % "
             "drop), Irms 1.8 A, DCR 177 mOhm max, 1.2 mm high; it gives up 0.4 A of saturation and "
             "210 mOhm max, AEC-Q200; land from its Recommended Layout figure"),
    "FFC60": ("Amphenol F32Q-1A7H1-11060", "60-pin 0.5 mm flat-cable connector",
              "Connector_FFC-FPC:Amphenol_F32Q-1A7x1-11060_1x60-1MP_P0.5mm_Horizontal",
              "KiCad library (Amphenol drawing)"),
    # ---- compute board: power stage, ports, radio ----
    "BUCK60": ("TI TPS54560DDAR", "Buck converter, 4.5 to 60 V in (65 V abs), 5 A, 100 kHz to 2.5 MHz, external compensation",
               "Package_SO:HSOP-8-1EP_3.9x4.9mm_P1.27mm_EP2.41x3.1mm",
               "TI data sheet SLVSBN0C (TPS54560, rev March 2017): 8-terminal HSOP PowerPAD DDA, 1.7 mm max high "
               "(drawing DDA0008B); pins 1 BOOT, 2 VIN, 3 EN, 4 RT/CLK, 5 FB, 6 COMP, 7 GND, 8 SW, 9 PowerPAD. "
               "VIN 4.5 to 60 V (65 V abs), 5 A output, high-side RDS(on) 92 mOhm typ, current limit 6.3 / 7.5 / "
               "8.3 A min/typ/max, 0.8 V reference, fSW 100 kHz to 2.5 MHz by RT = 101756 / fSW^1.008 (Eq 7). "
               "In stock at JLCPCB (C31966, 22821) when chosen on 27 Dec to replace the LM65645SRZTRQ1, of which "
               "one piece was left. Its catch diode is SCH60 and its inductor L6u8; the stock HSOP-8 land is "
               "TI's DDA footprint (KiCad cites ST L5973D, same 3.9 x 4.9 mm body, 2.41 x 3.1 mm exposed pad)"),
    "L6u8": ("Coilcraft XGL6030-682MEC", "Inductor 6.8 uH, 6.5 x 6.7 x 3.1 mm, 29.5 mOhm max, shielded",
             "uno:Coilcraft_XGL6030",
             "LCSC C3911557 (445 in stock on 27 Dec); chosen with the TPS54560's 600 kHz (RT 162k): the 6.8 uH of "
             "Table 8-1 for 12 V at 400 kHz, carried to 600 kHz to hold the VCAM peak under the converter's 6.3 A "
             "minimum current limit. Coilcraft Doc 1635-1 (XGL6030, rev 02/19/26): Isat 5.2 A at a 20 % drop and "
             "7.3 A at 30 %, Irms 6.0 A at 20 C and 8.2 A at 40 C, DCR 29.5 mOhm max, 3.1 mm high max; its "
             "recommended land (two 4.04 x 5.50 mm pads 1.43 mm apart) is drawn as uno:Coilcraft_XGL6030, no "
             "stock footprint being that size. Peak at full budget with the inductance 20 % low (5.44 uH): VCAM "
             "5.69 A at 36 V, +5V 4.47 A, VPH_PWR 4.22 A; the 3.1 mm height is the tallest part under the 4.0 mm "
             "gap to the capture board, where it must sit over 0.55 mm parts or nothing (tools/case.py)"),
    "SCH60": ("Diodes Incorporated PDS560-13", "Schottky rectifier 60 V, 5 A, 0.54 V at 5 A 125 C, PowerDI5",
              "Diode_SMD:D_PowerDI-5",
              "Diodes data sheet DS30480 Rev. 17-2 (PDS560, Sept 2018): VRRM 60 V, IO 5 A, IFSM 120 A, VF 0.54 V "
              "typ / 0.60 V max at 5 A 125 C (0.61 / 0.67 V at 25 C), IR 150 uA at 60 V 25 C, RthJS 2.0 C/W, "
              "1.05 to 1.15 mm high; suggested land X1 4.86 x Y1 3.36 cathode, X2 1.40 x Y 1.39 anode at "
              "C 1.84, G 0.852, which the stock D_PowerDI-5 footprint draws (pad 1 cathode, pads 2 anode). "
              "LCSC C96109 (4433 in stock). The TPS54560's catch diode: 60 V for the TVS clamp, 3.64 A rms at "
              "VCAM's budget and 36 V, 1.8 W conduction and switching at 36 V"),
    "FUSE7": ("Littelfuse 0451007.MRL", "Fuse 7 A fast, 125 V AC/DC, 2410",
              "uno:Bourns_SF-2410FP",
              "LCSC C99548 (6269 in stock); the Bourns it replaces is at zero. Littelfuse 0451 data sheet: "
              "7 A, 125 V AC/DC, interrupts 50 A at 125 V, 8.7 mOhm; its recommended land (1.96 x 3.15 pads "
              "at 4.90 mm) is smaller than the Bourns land this footprint draws (3.00 x 3.15 at 5.60), so "
              "the terminals cap fully on copper and no board change is needed"),
    "TVS36": ("Vishay SMBJ36A-E3/52", "TVS 36 V stand-off, clamps 58.1 V at 10.3 A, 600 W, unidirectional",
              "Diode_SMD:D_SMB",
              "Vishay data sheet 88392 (SMBJ): 36 V stand-off, breakdown 40.0 to 44.2 V, 58.1 V at 10.3 A, body "
              "2.13 to 2.44 mm high; pad 1 of the stock footprint is the cathode"),
    "QREV": ("Vishay SiS862ADN-T1-GE3", "N-MOSFET 60 V, 7.2 mOhm at 10 V, for the ideal diode",
             "Package_SO:Vishay_PowerPAK_1212-8_Single",
             "Vishay data sheet 76785: 60 V, 7.2 mOhm max at 10 V, gate +/-20 V, 1.12 mm high; source pads 1 to 3, "
             "gate 4, drain is the one pad the stock footprint calls 5 (land per Vishay AN826)"),
    "IDEAL": ("TI LM74700QDBVRQ1", "Ideal-diode controller, 3.2 to 65 V, reverse-battery protection",
              "Package_TO_SOT_SMD:SOT-23-6",
              "TI data sheet LM74700-Q1: 1 VCAP, 2 GND, 3 EN, 4 CATHODE, 5 GATE, 6 ANODE; ANODE +/-65 V; EN needs "
              "2.6 V at most to read high, so it is tied to ANODE"),
    "PDCTL": ("onsemi FUSB302BMPX", "USB Type-C port controller with PD, I2C",
              "Package_DFN_QFN:WQFN-14-1EP_2.5x2.5mm_P0.5mm_EP1.45x1.45mm",
              "onsemi data sheet FUSB302B/D: pins page 5, VDD 2.7 to 5.5 V, I2C pull-up 1.71 V to VDD (Table 43), "
              "0.8 mm high; stock footprint, same numbering, exposed pad 15"),
    "MAYA": ("u-blox MAYA-W261-00B", "Wi-Fi 6 and Bluetooth 5.x module (NXP IW611), SDIO and UART, two antenna pins",
             "uno:ublox_MAYA-W2",
             "u-blox data sheet UBX-22009721 R07: pins Table 20 and Figure 15, land Figure 16 drawn as "
             "uno:ublox_MAYA-W2, 3V3 3.14 to 3.46 V at 400 mA peak and 1V8 1.71 to 1.89 V at 1 A peak; the land "
             "is mirror-symmetric, so column 1 on the right rests on both figures being top views, as they are labelled"),
    "USBC": ("XKB U262-241N-4BV64", "USB Type-C receptacle, 24 contacts, USB 3.2 Gen 2, top mount, 3.16 mm high",
             "uno:GCT_USB4080",
             "LCSC C388660 (847 in stock); the GCT USB4080-03-A it replaces is at zero. XKB drawing "
             "U262-24XN-4BV64: the land repeats the GCT one (0.50 pitch, 5.50 mm A1-A12, 0.95/0.85 rows "
             "spanning 2.25, shell slots 8.64 mm apart at 4.55, L-slots 0.60 x 1.60 with a 1.20 foot), "
             "3.16 mm high and 8.94 mm wide as the GCT; its pegs are 0.50 mm in the footprint's 0.55 mm "
             "holes. Rated 20 V DC, 5 A over the VBUS contacts, against the GCT's 48 V; the drawing states "
             "no data rate, so a Gen 2 claim is not in hand. GCT drawing USB4080 rev A4 (14/10/24): pin "
             "table, 8.94 mm shell width and 3.16 mm height on sheet 1, "
             "land on sheet 2 drawn as uno:GCT_USB4080; 5 A over the four VBUS contacts, 20 000 cycles, shell is "
             "ground (current ratings, sheet 1); the shell's 1.05 mm overhang past the board edge is 7.25 (sheet 1 "
             "side view, shell front to the rear stake centres) less 6.20 (sheet 2, rear stake centres to the "
             "board edge)"),
    "BATT": ("Molex 504050-0491", "Battery input, Pico-Lock 1.5 mm, 4 contacts, right angle, positive lock",
             "Connector_Molex:Molex_Pico-Lock_504050-0491_1x04-1MP_P1.50mm_Horizontal",
             "Molex sales drawing 5040500000-SD part 000 rev B (2020-07-07, hosted by Molex): order code on "
             "sheet 3, 2 +/-0.15 mm high on sheet 1 and (2) mated on sheet 2, recommended layout on sheet 2 "
             "(0.6 x 1.0 pads at 1.5 pitch, 1.25 x 1.8 nails 3.79 behind the pads, circuit 1 where the KiCad "
             "footprint has pad 1, within 0.01 mm); Molex product specification PS-504051-001 rev K sheet 2: "
             "3.0 A per contact for 3 to 4 circuits on AWG 24 with all circuits powered, 30 C rise (2.5 A on "
             "AWG 26), so two contacts per pole carry 6.0 A only with AWG 24 leads; mates with housing "
             "504051-0401 (5040510000-SD rev B) and crimp 504052-0098 for AWG 24 to 28 (5040520000-SD rev A)"),
    "FAN_HDR": ("Molex 504050-0291", "Fan header, Pico-Lock 1.5 mm, 2 contacts, right angle",
                "Connector_Molex:Molex_Pico-Lock_504050-0291_1x02-1MP_P1.50mm_Horizontal",
                "Molex sales drawing 5040500000-SD part 001 rev B (2020-07-07, hosted by Molex): order code on "
                "sheet 3 of that part, 2 +/-0.15 mm high on its sheet 1, recommended layout on its sheet 2 "
                "(circuit 1 where the KiCad footprint has pad 1, nails within 0.01 mm); Molex PS-504051-001 "
                "rev K sheet 2: 3.5 A per contact for 2 circuits on AWG 24; mates with housing 504051-0201 "
                "(order chart of 5040510000-SD rev B) and crimp 504052-0098"),
    "FFC18": ("TE 1-1734839-8", "18-pin 0.5 mm flat-cable connector, to the AI accelerator carrier",
              "Connector_FFC-FPC:TE_1-1734839-8_1x18-1MP_P0.5mm_Horizontal",
              "LCSC C5272853 (1487 in stock); the Amphenol 18-pin it replaces is at zero. The stock KiCad "
              "TE footprint's 18 signal pads are the Amphenol's (0.30 x 1.10 at 0.5 pitch), so J12's signal "
              "copper is unchanged; the two shell pads move with TE's land. "
              "Amphenol Aorora drawing A-S0200 rev D (2020-08-12; F32Q/F32T, upper contact; copy hosted by "
              "LCSC), sheet 1: the order code from its part-number legend (2Q with logo, 7H gold, 110 + "
              "positions) and the 18-way row of its dimension list, 2.00 mm high (+/-0.20 general tolerance), "
              "P.C.B layout as the KiCad footprint within 0.01 mm (0.30 x 1.10 pads at 0.5 pitch, 2.10 x 1.95 "
              "notched anchors 3.30 outside the end pads); Amphenol data sheet AORORAF32R32Q0719EA4 (copy hosted "
              "by Mouser): 0.5 A per contact, 50 V, 2Q is top contact. The 18 contacts are alike and the drawing "
              "does not number them: the numbering is the footprint's, and the flex is to follow it. Neither "
              "document gives high-speed data; the PCIe pairs' loss through it is an open item of the flex"),
    "QLVL": ("Vishay Si2342DS-T1-GE3", "N-MOSFET 8 V, level shifter between a 1.8 V and a 3.3 V open-drain line",
             "Package_TO_SOT_SMD:SOT-23",
             "Vishay data sheet 63302: threshold 0.35 to 0.8 V, so it is fully on with its gate at 1.8 V and its "
             "source pulled low; gate to the low rail, source to the low side, drain to the high side"),
    "QFAN": ("Vishay Si2342DS-T1-GE3", "N-MOSFET 8 V, 22 mOhm at 1.8 V gate drive, switches the fan",
             "Package_TO_SOT_SMD:SOT-23",
             "Vishay data sheet 63302: 8 V, 0.022 Ohm max at 1.8 V gate drive, threshold 0.35 to 0.8 V; SOT-23 "
             "with gate 1, source 2, drain 3"),
    "TP": ("test pad 1.0 mm", "Test / solder pad", "TestPoint:TestPoint_Pad_D1.0mm", "no part"),
    "PAD2": ("solder pad 2.0 mm", "Wire solder pad", "TestPoint:TestPoint_Pad_D2.0mm", "no part"),
    "TP08": ("test pad 0.8 mm", "Test pad", "uno:TestPad_D0.8mm", "no part"),
    "LED": ("ams OSRAM LT QH9G-Q2OO-25-2Z4Y", "Status LED, green, 0402",
            "LED_SMD:LED_0402_1005Metric",
            "LCSC C7498943 (stocked); the -5-R18 is the same bin on a 1.8k reel. ams OSRAM data sheet: 530 nm "
            "green, Vf 2.85 V typ at the 5 mA test current, 115 degrees"),
    "HDMI_D": ("Molex 46765-0301", "Micro-HDMI (type D) receptacle, SMT",
               "Connector_Video:HDMI_Micro-D_Molex_46765-0xxx",
               "LCSC C563877 (stocked; the 46765-0001 is out of stock, and the -0301 is the same "
               "series). Molex SD-46765-001 rev D, sheet 4: the board's front edge is the connector's "
               "front interface, and the first contact row's edge sits 6.05 +/-0.05 mm behind it; the "
               "placed footprint measures 6.04 mm. Height 3.20 REF (sheet 2), the 3.2 mm the case "
               "opening is cut for"),
    "RETIMER": ("TI SN65DPHY440SSRHRR", "MIPI D-PHY retimer, 1.5 Gbps per lane",
                "Package_DFN_QFN:WQFN-28-1EP_3.5x5.5mm_P0.5mm_EP2.05x4.05mm", "TI data sheet SLLSEO9D"),
    "I2CMUX": ("TI TCA9546APWR", "4-channel I2C multiplexer",
               "Package_SO:TSSOP-16_4.4x5mm_P0.65mm", "TI data sheet SCPS205B"),
    "EEPROM": ("ST M24C02-RMC6TG", "I2C EEPROM 2 kbit with address pins (card identity, 0x57)",
               "uno:ST_UFDFPN8_2x3mm",
               "ST DS9398 Rev 8: pinout Figure 2, land from Figure 20 (0.30 x 0.60 pads, 0.50 pitch, "
               "rows 1.40 from centre, 1.60 centre pad on VSS)"),
    "ESD4": ("TI TPD4E05U06DQAR", "4-channel ESD array, 0.5 pF, for high-speed pairs",
             "Package_SON:USON-10_2.5x1.0mm_P0.5mm", "KiCad symbol and footprint; TI data sheet not read"),
    "DESER": ("ADI MAX96724GTN/VY+", "Quad GMSL2 deserializer, four cameras merged on one 2-lane CSI-2 port",
              "uno:ADI_MAX96724_TQFN-56",
              "ADI 90-100048 Rev C and 21-100046 Rev H: land is 0.80 x 0.30 pads at 0.50 pitch with "
              "pad centres 8.00 apart and a 4.80 mm exposed pad, drawn as uno:ADI_MAX96724_TQFN-56; "
              "/V is automotive, Y is wettable flank"),
    "POC_SW": ("ADI MAX20087ATPA/VY+", "Quad camera power protector",
               "uno:ADI_MAX20087_TQFN-20",
               "ADI 90-0409 Rev E: 0.60 x 0.30 pads at 0.50 pitch, rows 3.85 apart, 2.85 mm exposed "
               "pad, drawn as uno:ADI_MAX20087_TQFN-20; I2C 0x28 with ADDR low (19-100154 Table 1)"),
    "UFL": ("Hirose U.FL-R-SMT-1(10)", "Coax receptacle, 50 ohm, DC to 6 GHz, 2.5 mm mated",
            "Connector_Coaxial:U.FL_Hirose_U.FL-R-SMT-1_Vertical",
            "Hirose spec sheet D31209: 60 V AC rated, 25 mOhm centre / 15 mOhm outer contact, 30 cycles, "
            "and no contact current rating is published: 0.3 A over the contact dissipates 2.3 mW, but "
            "that is a design decision to record, not a rating to check"),
    "POC_SWB": ("ADI MAX20087ATPB/VY+", "Quad camera power protector, I2C address 0x2A",
                "uno:ADI_MAX20087_TQFN-20",
                "ADI 90-0409 Rev E land, drawn as uno:ADI_MAX20087_TQFN-20; I2C 0x2A with ADDR low, "
                "0x2B with it high (data sheet 19-100154 Table 1)"),
    "XTAL25": ("Abracon ABM11-25.000MHZ-D2X-T", "Deserializer reference, 25 MHz, CL 10 pF",
               "Crystal:Crystal_SMD_2016-4Pin_2.0x1.6mm",
               "LCSC C6455117 (stocked); the -T3 of the data sheet is the same crystal on a 3k reel. "
               "Abracon data sheet: CL 10 pF, +/-20 ppm, ESR 100 ohm; the board's 12 pF load caps give "
               "CL about 9 pF with 3 pF stray, 1 pF low: inside the deserializer's reference tolerance"),
    # ADI GMSL2 hardware design guide, Table 5, circuit M-2L-300-01 (300 mA): L1 on the coax line, then L2 || 1.5 k
    "L_POC1": ("Murata LQW18CNR65J0ZD", "PoC filter L1, 650 nH, 430 mA, 0603",
               "Inductor_SMD:L_0603_1608Metric", "LCSC C1857960 (stocked); the -J00D of the series is not listed, "
               "the -J0ZD is the same 650 nH 0603. ADI guide Table 5 circuit M-2L-300-01; rating per Murata LQW18C series"),
    "L_POC": ("Murata LQW32FT470M0HL", "PoC filter L2, 47 uH, 300 mA (L change), 1210",
              "Inductor_SMD:L_1210_3225Metric",
              "Murata JELF243A-9147G: 300 mA is the inductance-change limit (+/-30 %) and coincides "
              "with the 105 C temperature-rise rating; 100 mA is the 125 C rating distributors quote. "
              "The PoC line carries far less than either"),
}
PASSIVE_FP = {
    ("C", "0201"): "Capacitor_SMD:C_0201_0603Metric", ("C", "0402"): "Capacitor_SMD:C_0402_1005Metric",
    ("C", "0603"): "Capacitor_SMD:C_0603_1608Metric", ("R", "0201"): "Resistor_SMD:R_0201_0603Metric",
    ("C", "0805"): "Capacitor_SMD:C_0805_2012Metric", ("C", "1206"): "Capacitor_SMD:C_1206_3216Metric",
    ("FB", "0402"): "Inductor_SMD:L_0402_1005Metric",
}
PITCH = {"0201": 1.55, "0402": 2.0}     # centre spacing that keeps courtyards apart

# What a part is, decided from its footprint library so that the BOM, the case and the viewer cannot
# disagree, and a new catalogue entry needs no second list kept in step with it.
FP_CLASS = {"Capacitor_SMD": "capacitor", "Resistor_SMD": "resistor", "Inductor_SMD": "inductor",
            "LED_SMD": "led", "Oscillator": "clock", "Crystal": "clock"}
# A part whose class its footprint library does not give: the two custom land patterns are in uno:,
# which says nothing about what sits on them.
KEY_CLASS = {"USBC": "connector",       # connectors on a uno: land pattern
             "TP08": "copper",          # a bare pad on a uno: land pattern
             "FB": "ferrite",           # the same land pattern as an inductor, a different part
             "L3u3": "inductor"}        # the HDMI card's buck inductor, on a uno: land pattern
PASSIVE_CLASS = ("capacitor", "resistor", "ferrite")


def part_class(key, fp):
    """capacitor, resistor, ferrite, inductor, led, clock, connector, copper or ic."""
    if key in KEY_CLASS:
        return KEY_CLASS[key]
    lib = fp.split(":")[0]
    if lib in FP_CLASS:
        return FP_CLASS[lib]
    if lib.startswith("Connector") or key.startswith("DF40"):
        return "connector"
    if lib in ("TestPoint", "Fiducial"):
        return "copper"                 # copper only, nothing to buy
    return "ic"


# Assumed build of the outer layers, used for the controlled-impedance widths: (prepreg mm, Er, pair gap mm).
# A fabricator's stack-up replaces these; the widths are IPC-2141 estimates.
# The 12-layer build (the capture board, 1.2 mm) has inner dielectrics of 0.071 mm, where the 10-layer
# one has 0.101 mm: at the 0.075 mm minimum track a 100 ohm pair between two planes reads 91 ohm with a
# 0.10 mm gap and 96 to 97 ohm with 0.15 mm, so its pairs are drawn 0.15 mm apart.
# The 6-layer card (uno_adp_gmsl, 1.0 mm) keeps the 4-layer card's 0.10 mm outer prepreg, Er 4.2 and
# 0.15 mm pair gap, so its outer-layer widths are the ones the 4-layer build had (handoff, 31 Dec 2026).
IMPEDANCE = {12: (0.07, 4.2, 0.15), 10: (0.07, 4.2, 0.15), 8: (0.07, 4.2, 0.10), 6: (0.10, 4.2, 0.15),
             4: (0.10, 4.2, 0.15)}
CU_MM = 0.035                     # copper of every layer of stackup(), mm


# ---- impedance, IPC-2141 closed forms (also Wadell, "Transmission Line Design Handbook", 1991, 3.5-3.6) ----
# Millimetres in, ohms out. These are the one copy: tools/kicad.py picks the class widths with them,
# tools/sim.py models the channel with them and tools/si_audit.py measures the routed copper with them.
def z_microstrip(w, h, er, t=CU_MM):
    """Surface microstrip: 87 / sqrt(er + 1.41) ln(5.98 h / (0.8 w + t)). About 5 % for 0.1 < w/h < 2."""
    return 87 / math.sqrt(er + 1.41) * math.log(5.98 * h / (0.8 * w + t))


def z_embedded(w, h, cover, er, t=CU_MM):
    """Embedded microstrip: a track `h` above its plane under `cover` mm of dielectric and no second
    plane. Z = 60 / sqrt(er') ln(5.98 h / (0.8 w + t)), er' = er (1 - exp(-1.55 (h + t + cover) / h)).
    Returns (ohms, er')."""
    er_eff = er * (1 - math.exp(-1.55 * (h + t + cover) / h))
    return 60 / math.sqrt(er_eff) * math.log(5.98 * h / (0.8 * w + t)), er_eff


def z_stripline(w, h1, h2, er, t=CU_MM):
    """Stripline between two planes h1 and h2 away, asymmetric form (Wadell 3.6.3):
    Z = 80 / sqrt(er) ln(1.9 (2 h + t) / (0.8 w + t)) (1 - h / (4 H)), h the nearer plane and H the farther.
    With h1 == h2 it is the symmetric 60 / sqrt(er) ln(1.9 b / (0.8 w + t)). For w/b < 0.35."""
    near, far = min(h1, h2), max(h1, h2)
    return 80 / math.sqrt(er) * math.log(1.9 * (2 * near + t) / (0.8 * w + t)) * (1 - near / (4 * far))


def coupling_microstrip(s, h):
    """Odd-mode factor of an edge-coupled microstrip pair: Zdiff = 2 Z0 (1 - 0.48 exp(-0.96 s / h))."""
    return 1 - 0.48 * math.exp(-0.96 * s / h)


def coupling_stripline(s, b):
    """Odd-mode factor of an edge-coupled stripline pair: Zdiff = 2 Z0 (1 - 0.347 exp(-2.9 s / b))."""
    return 1 - 0.347 * math.exp(-2.9 * s / b)


def er_eff_microstrip(w, h, er):
    """Effective Er of a microstrip; only w / h enters."""
    return (er + 1) / 2 + (er - 1) / 2 / math.sqrt(1 + 12 * h / w)


class Stack:
    """The assumed layer stack of stackup() as distances: copper layer i from the top, its
    thickness, and the dielectric between any two layers. Every dielectric takes the Er of
    IMPEDANCE; the stack gives the cores none of their own."""

    def __init__(self, layers, thickness, slug=""):
        self.layers, self.er = layers, IMPEDANCE[layers][1]
        self.names, self.top, self.cu = [], [], []
        z = 0.0
        for name, _, t in stackup(layers, thickness, slug):
            if name.endswith(".Cu"):
                self.names.append(name)
                self.top.append(z)
                self.cu.append(t)
            z += t
        self.total = z

    def gap(self, i, j):
        """Dielectric between the facing sides of copper layers i and j (copper between them counted in)."""
        i, j = min(i, j), max(i, j)
        return self.top[j] - self.top[i] - self.cu[i]

    def span(self, i, j):
        """Length of a via barrel from layer i to layer j."""
        i, j = min(i, j), max(i, j)
        return self.top[j] + self.cu[j] - self.top[i]

    def line(self, li, w, up, down):
        """Single-ended impedance of a track w mm wide on copper layer li, with its nearest reference
        copper on layer `up` above and `down` below (either None). Returns (ohms or None, er_eff, kind,
        h for the microstrip coupling term or b for the stripline one)."""
        er, t = self.er, self.cu[li]
        outer = li in (0, self.layers - 1)
        if up is not None and down is not None and not outer:
            h1, h2 = self.gap(up, li), self.gap(li, down)
            return z_stripline(w, h1, h2, er, t), er, "stripline", h1 + h2 + t
        ref = up if up is not None else down
        if ref is None:
            return None, er, "none", None
        h = self.gap(ref, li)
        if outer:
            return z_microstrip(w, h, er, t), er_eff_microstrip(w, h, er), "microstrip", h
        cover = self.top[li] if down is not None else self.total - self.top[li] - t   # dielectric on the side with no plane
        z, ee = z_embedded(w, h, cover, er, t)
        return z, ee, "embedded", h

    def planes_beside(self, li, planes):
        """Nearest plane layer above and below copper layer li, from a set of plane layer indices."""
        up = max((p for p in planes if p < li), default=None)
        down = min((p for p in planes if p > li), default=None)
        return up, down


# Full-board planes of each board, {inner layer: net}. tools/route.py pours them before routing and
# keeps tracks off them; tools/kicad.py sizes each layer's impedance widths against them.
PLANES = {
    # four ground planes on the 6-layer card (31 Dec 2026): the 4-layer card's In1/In2 and their
    # mirror In3/In4, a symmetric build. Where a track cuts one plane the other three still join the
    # islands, and with all four inner layers planes the routing stays on F.Cu and B.Cu.
    "uno_adp_gmsl": {"In1.Cu": "GND", "In2.Cu": "GND", "In3.Cu": "GND", "In4.Cu": "GND"},
    # the HDMI and 12-camera cards are 8-layer boards like the capture board: a ground plane under each outer layer
    "uno_adp_hdmi": {"In1.Cu": "GND", "In6.Cu": "GND"},
    # The 12-camera card gives In4 to the camera supply: 3.53 A to three power protectors 10 mm apart.
    # As an area on a signal layer it was read as a plane with a hole everywhere else by the audit of
    # the layers beside it (12 void FAILs, 25 Nov), and as a plane it gives In3 and In5 a reference
    # 0.1 mm away: their 50 ohm lines are 0.107 and 0.075 mm instead of 0.251 mm.
    "uno_adp_gmsl12": {"In1.Cu": "GND", "In4.Cu": "VCAM", "In6.Cu": "GND"},
    # the 5 V rail on a plane of its own; the other supplies are areas on In2, In3 and In5 (compute.py)
    "uno_compute": {"In1.Cu": "GND", "In4.Cu": "+5V", "In6.Cu": "GND"},
    # Ten layers, 1.2 mm (26 Nov): three ground planes and seven routing layers. On eight layers with
    # three planes the board did not route at all (433 connections open after the autorouter), and with two
    # planes and six routing layers four complete routes ended 34 to 46 connections short. F, In2, In3, In5,
    # In6 and In8 each lie next to a ground plane and take the pairs; In8 also carries the supply areas
    # (capture.py: pours, floods); B.Cu has In8 beside it and takes the parts' own short connections.
    "uno_capture": {"In1.Cu": "GND", "In4.Cu": "GND", "In7.Cu": "GND"},
    # the module frame: its supply on a plane, so every supply pad of the module is one via from it
    "uno_som": {"In1.Cu": "GND", "In3.Cu": "VPH_PWR", "In4.Cu": "GND", "In6.Cu": "GND"},
}


def stackup(layers, thickness, slug=""):
    """Assumed layer stack for a board, as (layer, role, thickness mm). Copper is 1 oz (35 um), the
    outer dielectric is IMPEDANCE[layers][0], and the cores make up whatever is left of the board
    thickness. A fabricator's own stack-up replaces this."""
    prepreg = IMPEDANCE[layers][0]
    roles = {12: ["signal", "ground", "signal", "signal", "ground", "signal", "signal", "ground", "signal", "signal", "signal", "signal"],
             10: ["signal", "ground", "signal", "signal", "ground", "signal", "signal", "ground", "signal", "signal"],
             8: ["signal", "ground", "signal", "power", "ground", "signal", "ground", "signal"],
             6: ["signal", "ground", "ground", "ground", "ground", "signal"],
             4: ["signal", "ground", "power", "signal"]}[layers]
    names = ["F.Cu"] + [f"In{i}.Cu" for i in range(1, layers - 1)] + ["B.Cu"]
    pairs = layers - 1                                  # dielectric between each pair of copper layers
    inner = (thickness - 0.035 * layers - 2 * prepreg) / (pairs - 2)
    if inner < 0.05:
        err(f"{layers}-layer stack: {thickness} mm is too thin for 1 oz copper and {prepreg} mm prepreg")
    out = []
    for i, name in enumerate(names):
        out.append((name, roles[i] + ", 1 oz", 0.035))
        if i < len(names) - 1:
            outer = i in (0, pairs - 1)                         # the outer dielectric sets the trace impedance
            # Symmetric build-up; one laser shot per dielectric, depth/drill <= 0.8.
            height = prepreg if outer else inner
            if slug == "uno_som" and layers == 8 and not outer:
                height = (pairs - 2) * inner - 0.4 if i == 3 else 0.1
            buildup = outer or (slug in ("uno_som", "uno_capture") and min(i, pairs - 1 - i) < 3)
            out.append(("prepreg" if buildup else "core", f"Er {IMPEDANCE[layers][1]}" if buildup else "FR-4", height))
    total = sum(t for _, _, t in out)
    if abs(total - thickness) > 0.02:
        err(f"{layers}-layer stack adds up to {total:.3f} mm, not {thickness}")
    return out


# Supply pins and their recommended operating range in volts, from the data sheets.
SUPPLY = {
    "FLASH": {8: (2.7, 3.6)}, "CAN": {3: (4.5, 5.5), 11: (1.7, 5.5)}, "RS232": {14: (3.0, 5.5)},
    "RS485": {8: (3.0, 5.5)}, "BUF": {20: (1.6, 5.5)}, "IMU": {5: (1.08, 3.6), 8: (1.71, 3.6)},
    "MAG": {"B3": (1.72, 3.6), "C1": (1.72, 1.98)}, "BARO": {1: (1.08, 3.6), 10: (1.71, 3.6)},
    "BUCK": {7: (2.4, 5.5)}, "BUCK12": {3: (4.5, 17.0)}, "LDO12": {4: (1.45, 5.5)}, "SW5V": {6: (2.5, 6.5)},
    "RETIMER": {11: (1.62, 1.98)}, "I2CMUX": {16: (1.65, 5.5)}, "EEPROM": {8: (1.8, 5.5)},
    "DESER": {7: (1.7, 1.9), 21: (1.7, 1.9), 24: (1.7, 3.6), 30: (1.14, 1.26), 55: (0.95, 1.05), 56: (0.95, 1.05)},
    "FPGA": {
        "F8": (0.95, 1.05), "G7": (0.95, 1.05), "G9": (0.95, 1.05), "H8": (0.95, 1.05), "J11": (0.95, 1.05), "J7": (0.95, 1.05),
        "K8": (0.95, 1.05), "L11": (0.95, 1.05), "L7": (0.95, 1.05), "M10": (0.95, 1.05), "M8": (0.95, 1.05), "N11": (0.95, 1.05),
        "N7": (0.95, 1.05), "N9": (0.95, 1.05), "F10": (0.95, 1.05), "G11": (0.95, 1.05), "F12": (1.71, 1.89), "H12": (1.71, 1.89),
        "K12": (1.71, 1.89), "M12": (1.71, 1.89), "H10": (1.71, 1.89), "R9": (3.135, 3.465), "L17": (3.135, 3.465),
        "N13": (3.135, 3.465), "P16": (3.135, 3.465), "T12": (3.135, 3.465), "U15": (3.135, 3.465), "V18": (3.135, 3.465),
        "A17": (1.71, 1.89), "C13": (1.71, 1.89), "D16": (1.71, 1.89), "G15": (1.71, 1.89), "H18": (1.71, 1.89), "K14": (1.71, 1.89),
        "B10": (3.135, 3.465), "K4": (3.135, 3.465), "N3": (3.135, 3.465), "P6": (3.135, 3.465), "T2": (3.135, 3.465),
        "U5": (3.135, 3.465), "V8": (3.135, 3.465), "A7": (1.71, 1.89), "C3": (1.71, 1.89), "D6": (1.71, 1.89), "F2": (1.71, 1.89),
        "G5": (1.71, 1.89), "J1": (1.71, 1.89)
    },
    "POC_SW": {11: (3.0, 5.5), 2: (3.0, 15.0), 3: (3.0, 15.0), 4: (3.0, 15.0)},
    "POC_SWB": {11: (3.0, 5.5), 2: (3.0, 15.0), 3: (3.0, 15.0), 4: (3.0, 15.0)},
    # compute board: VIN of the 60 V buck (pin 2, 4.5 to 60 V); ANODE of the ideal-diode controller; VDD and
    # VCONN of the port controller; 1V8, VIO_SD, VIO and 3V3 of the radio module
    "BUCK60": {2: (4.5, 60.0)}, "IDEAL": {6: (3.2, 65.0)},
    "PDCTL": {3: (2.7, 5.5), 4: (2.7, 5.5), 12: (2.7, 5.5), 13: (2.7, 5.5)},
    "MAYA": {"A2": (1.71, 1.89), "A6": (1.71, 1.89), "A8": (1.71, 1.89), "A7": (3.14, 3.46), "B7": (3.14, 3.46)},
}
# Rails whose name does not carry their voltage. The battery rails are a range, and a part on one
# must stand both ends of it: 18 to 36 V in operation, before and after the fuse and the ideal diode.
VBAT = (18.0, 36.0)
RAILS = {"VPH_PWR": 3.8, "VBAT": VBAT, "VBAT_F": VBAT, "VBAT_P": VBAT}


def rail_volts(net, vcam):
    """Voltage of a supply net from its name: +3V3 -> 3.3, +1V8_SD -> 1.8, VCAM -> the board's value;
    the module supply and the battery rails from RAILS, the battery as its (lowest, highest) voltage."""
    if net == "VCAM":
        return vcam
    if net in RAILS:
        return RAILS[net]
    if net.startswith("+") and "V" in net:
        whole, _, frac = net[1:].split("_")[0].partition("V")
        return float(whole + "." + (frac or "0"))
    return None


SOM_CUTOUT = (31.7, 24.5)       # the opening IMDT's footprint draws inside the pad ring, for the module's underside parts


def som_pads():
    """The IMDT 504-pad module's pads from tools/imdt_som504.csv: [(pad, x, y, signal, volts, note)].
    Positions are IMDT's carrier footprint (imdt_cb_504bga-V3), y down as KiCad draws it; signals are
    their pin map IM-DOC-0242-08, the IM-SOM-8550 columns."""
    import csv
    with open(os.path.join(ROOT, "tools", "imdt_som504.csv"), newline="") as f:
        return [(r["pad"], float(r["x"]), float(r["y"]), r["signal"], r["volts"], r["note"]) for r in csv.DictReader(f)]


class Part:
    def __init__(self, ref, key, value, fp, x, y, rot, side, pins, dnp=False, nc=None):
        self.ref, self.key, self.value, self.fp = ref, key, value, fp
        self.x, self.y, self.rot, self.side = x, y, rot, side
        self.pins, self.dnp = {str(k): v for k, v in pins.items() if v}, dnp
        # pads left open on purpose: {"2 3 10": reason}; every other pad must carry a net
        self.nc = {pin: why for group, why in (nc or {}).items() for pin in str(group).split()}
        self.box = None           # courtyard (x, y, w, h), filled in by tools/kicad.py


class Board:
    def __init__(self, slug, folder, name, w, h, layers, thickness, y0=0.0, flipped=False):
        self.slug, self.folder, self.name = slug, folder, name
        self.w, self.h, self.layers, self.thickness = w, h, layers, thickness
        self.y0, self.flipped = y0, flipped      # position in the stack (see stack_xy)
        self.parts, self.notes, self.count = [], [], {}
        self.vcam = None          # camera supply voltage, on the boards that have a VCAM net
        self.dx = 0.0             # offset added to x of parts placed from now on
        self.dy = 0.0             # the same for y
        self.label = None         # (text, x, y, side): board name on the silkscreen
        self.keep = []            # (side or None, y0, y1): short-edge strips gripped by the case
        self.drawings = []        # (x, y, w, h, text) on the User.Drawings layer
        self.cutouts = []         # (x, y, w, h): openings through the board
        self.j2_load = {}         # adapter cards: worst-case amps drawn from each supply rail of J2
        self.i2c = {}             # adapter cards: ref -> (address on camera I2C bus 0, driver constant or None)
        self.cameras = 4          # adapter cards: cameras the card connects
        self.pours = []           # supply copper laid before routing: (layer, net, x0, y0, x1, y1)
        self.floods = []          # a supply spread over what an inner layer has left: (layer, net, x0, y0, x1, y1); tracks may cross it
        self.vias = []            # supply vias laid before routing: (net, x, y) or (net, x, y, land, drill)
        self.no_vias = []         # (layer, x0, y0, x1, y1): the narrowest part of a supply area, where no via may stand

    def add(self, ref, key, x, y, pins, rot=0, side="top", nc=None):
        mpn, _, fp, _ = CATALOG[key]
        if any(p.ref == ref for p in self.parts):
            err(f"{self.slug}: reference {ref} used twice")
        self.parts.append(Part(ref, key, mpn, fp, x + self.dx, y + self.dy, rot, side, pins, nc=nc))
        return self.parts[-1]

    def fiducials(self, side, points):
        """Three optical fiducials per assembled side, for the pick-and-place machine."""
        for x, y in points:
            n = self.count["FID"] = self.count.get("FID", 0) + 1
            self.parts.append(Part(f"FID{n}", "FID", "fiducial", "Fiducial:Fiducial_0.5mm_Mask1mm",
                                   x, y, 0, side, {}))

    def two(self, kind, value, a, b, x, y, size="0201", rot=0, side="bottom", dnp=False):
        """Two-pin passive between nets a and b; the reference is numbered automatically."""
        n = self.count[kind] = self.count.get(kind, 0) + 1
        self.parts.append(Part(f"{kind}{n}", kind, f"{value} {size}", PASSIVE_FP[(kind, size)],
                               x + self.dx, y + self.dy, rot, side, {1: a, 2: b}, dnp))

    def row(self, x, y, items, side="bottom", size="0201", per_row=99, dy=0.9):
        """Passives in rows starting at (x, y): items are (kind, value, net_a, net_b[, dnp])."""
        for i, it in enumerate(items):
            self.two(it[0], it[1], it[2], it[3], x + (i % per_row) * PITCH[size],
                     y + (i // per_row) * dy, size=size, side=side, dnp=len(it) > 4 and it[4])

    def caps(self, x, y, nets, value="100n", **kw):
        self.row(x, y, [("C", value, n, "GND") for n in nets], **kw)

    def buck(self, ref, x, y, rail, r_top, enable, pgood, side="bottom", vin="+5V"):
        """TPS62823 cell, 5.8 x 5.3 mm: converter, inductor, capacitors, feedback divider with the
        120 pF feed-forward capacitor TI recommends. Vout = 0.6 V x (1 + r_top / 100k)."""
        sw, fb = f"{rail}_SW", f"{rail}_FB"
        nc = {4: "no internal connection (data sheet)"}
        if not pgood:
            nc[8] = "power-good not used; may float (data sheet)"
        pins = {1: enable, 2: fb, 3: "GND", 5: "GND", 6: sw, 7: vin, 8: pgood}
        self.add(ref, "BUCK", x + 1.5, y + 1.4, pins, side=side, nc=nc)
        self.add("L" + ref[1:], "L470n", x + 4.45, y + 1.2, {1: sw, 2: rail}, side=side)
        self.two("C", "10u", vin, "GND", x + 1.6, y + 3.6, size="0603", side=side)
        self.two("C", "10u", rail, "GND", x + 4.3, y + 2.85, size="0402", side=side)
        self.two("C", "10u", rail, "GND", x + 4.3, y + 3.85, size="0402", side=side)
        self.two("R", r_top, rail, fb, x + 0.8, y + 4.9, side=side)
        self.two("R", "100k", fb, "GND", x + 2.35, y + 4.9, side=side)
        self.two("C", "120p", rail, fb, x + 3.9, y + 4.9, side=side)

    def buck12(self, ref, x, y, rail, r_top, enable, side="bottom", vin="VCAM"):
        """TPS563200 cell, about 9.1 x 6.4 mm: a 17 V-capable buck (SOT-23-6) with its 3.3 uH inductor
        (3 x 3 mm, the largest part), bootstrap capacitor, 25 V input capacitor, output capacitor and
        the feedback divider. Vout = 0.765 V x (1 + r_top / 100k)."""
        sw, fb, bst = f"{rail}_SW", f"{rail}_FB", f"{rail}_BST"
        self.add(ref, "BUCK12", x + 2.1, y + 1.75,
                 {1: "GND", 2: sw, 3: vin, 4: fb, 5: enable, 6: bst}, side=side)
        self.add("L" + ref[1:], "L3u3", x + 6.6, y + 1.8, {1: sw, 2: rail}, side=side)
        self.two("C", "10u 25V", vin, "GND", x + 1.0, y + 4.6, size="0603", side=side)
        self.two("C", "22u", rail, "GND", x + 6.6, y + 4.6, size="0603", side=side)
        self.two("C", "100n", bst, sw, x + 4.0, y + 4.2, size="0402", side=side)
        self.two("R", r_top, rail, fb, x + 1.0, y + 6.0, side=side)
        self.two("R", "100k 1%", fb, "GND", x + 2.55, y + 6.0, side=side)
        self.two("C", "100p", rail, fb, x + 4.1, y + 6.0, side=side)

    def nets(self):
        """net -> [(ref, pin)]"""
        out = {}
        for p in self.parts:
            for pin, net in p.pins.items():
                out.setdefault(net, []).append((p.ref, pin))
        return out

    def stack_xy(self, x, y):
        """Board coordinates to the common frame of the stack (the capture board's top view)."""
        return (x, BH - y) if self.flipped else (x, y + self.y0)


def rows(odd, even):
    """Pin list of a two-row connector from its odd-pin row and its even-pin row."""
    if len(odd) != len(even):
        err(f"connector rows differ in length: {len(odd)} and {len(even)}")
    return [s for pair in zip(odd, even) for s in pair]


def pairs(names):
    """One connector row of differential pairs with a ground pin on both sides of each pair."""
    out = ["GND"]
    for n in names:
        out += [n + "_P", n + "_N", "GND"]
    return out


def pinmap(signals, **extra):
    """Pin n of a connector carries signals[n - 1]."""
    return dict({i + 1: s for i, s in enumerate(signals)}, **extra)
