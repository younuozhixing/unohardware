"""Compute board. Only the outline and the capture-board link can be drawn: the module's
pad map is released by Thundercomm under NDA, so everything else is a planning rectangle."""
from model import BH, BW, Board
import capture

# Parts this board needs but that cannot be placed yet: (function, requirement, vendor)
PLANNED = [
    ("Compute module", "TurboX C8750 (Qualcomm Dragonwing Q-8750, 8 Oryon cores up to 4.32 GHz), 16 GB + 128 GB, "
     "39 x 33 mm LGA", "Thundercomm"),
    ("Input protection", "TVS + ideal-diode controller + eFuse for the 24 V battery", "not selected"),
    ("Main buck", "18-36 V to 3.8 V at 6 A, under 2.5 mm tall; feeds the module and Wi-Fi only (about 14 W peak)", "not selected"),
    ("5 V rail", "buck from the battery, 18-36 V to 5 V at 4 A, under 2.5 mm tall: capture board 1.45 A, "
     "the USB-C ports and the 12 V camera buck", "not selected"),
    ("Camera supply", "12 V at up to 4 A for the camera cards, quiet enough for the images: one buck from the "
     "battery, protected, on J1's VCAM pins. It crosses J1, runs through the capture board and leaves on J2, so "
     "each camera card takes its power from the same connector it plugs into: no supply lead, no case opening", "not selected"),
    ("AI accelerator", "Axelera Metis M.2 2280 (AXE-BME20M1AM01A02), 214 TOPS INT8, 3.5 to 9 W, on the module's "
     "one PCIe port (Gen3, 2 lanes); 22 x 80 mm, so it goes in the uno_case_ai case", "Axelera"),
    ("M.2 socket", "M-key, 5.6 mm high, on the carrier board in the plinth of the AI case", "not selected"),
    ("PCIe flex", "from this board to the carrier: one lane, in two 3.2 mm tails that run down the corners of one "
     "long wall, the only path the connectors on all four sides leave free", "custom"),
    ("3.3 V rail", "buck from the battery, 18-36 V to 3.3 V at 4 A, for the accelerator card", "not selected"),
    ("Wi-Fi / Bluetooth", "Wi-Fi 6 module on USB: the accelerator has the only PCIe port", "not selected"),
    ("Level shifter", "none needed for the capture link: SPI, interrupt and PPS are 1.8 V at both ends", "not needed"),
    ("USB-C receptacles", "three, like a laptop: two full-function (USB 3.1 + DisplayPort + 5 V in or out), one "
     "data-only; each with ESD and CC parts. Mid-mount (sunk) type, at most 3.1 mm below the board, because the "
     "capture board hangs 4.0 mm underneath and parts reach 1.1 mm up into that gap; a standard 3.2 mm top-mount "
     "receptacle does not fit", "not selected"),
    ("Battery input", "2-pin locking power connector rated 5 A (the accelerators alone take 3.4 A at 3.3 V), or "
     "24 V in and out through two of the USB-C ports at 100 W each, as a laptop does", "not selected"),
    ("Antenna connectors", "2 x u.FL", "not selected"),
    ("Supervisor and watchdog", "voltage supervisor with a window watchdog on the module's reset line: "
     "restarts the processor if it hangs or its supply sags", "not selected"),
    ("Fan header", "2-pin side-entry at the board edge, 5 V switched by the module (PWM)", "not selected"),
    ("Fan", "Sunon MF30060V1-1000U-A99, 30 x 30 x 6.5 mm axial, 5 V, 0.56 W, in the heat-sink lid", "Sunon"),
]

# What the system is, for the viewer. Vendor figures (Thundercomm and its distributors for the C8750 module,
# Axelera, Lattice); none measured on this design.
SYSTEM = dict(
    arch="Arm 64-bit (ARMv9)", not_arch="not x86",
    soc="Qualcomm Dragonwing Q-8750", module="Thundercomm TurboX C8750, 39 x 33 mm solder-down module", process="3 nm",
    cpu="8 Qualcomm Oryon cores (custom, not Cortex): prime cores up to 4.32 GHz, performance cores up to 3.53 GHz",
    cores=8, cpu_ghz=4.32,
    npu_tops=None, npu="Hexagon NPU; the vendors publish no TOPS figure for this chip", accel_tops=214, total_tops=214,
    accel="Axelera Metis M.2 card with its own fan cooler, INT8, 10 W design power, about $300",
    gpu="Adreno 830", ram="16 GB LPDDR5X", storage="128 GB UFS 3.1", os="Linux or Android 15",
    links="cameras straight into four CSI-2 inputs (2 lanes each); SPI and one interrupt to the FPGA for the sensors; "
          "one lane of the PCIe Gen3 port to the AI accelerator, over a flex; USB to Wi-Fi; USB 3.1 Type-C with DisplayPort",
    camera_path="Deserializer to processor with no FPGA in between: hardware image pipeline, frames in DMA buffers "
                "the GPU and NPU import without a copy. The FPGA sets the frame-sync pulse and records its time.",
    fpga="Lattice CertusPro-NX LFCPNX-100, about 96k logic cells, 9 x 9 mm; its SerDes and camera receivers are unused",
    io=[("Cameras", "up to 12 over GMSL2 coax (3 deserializers, 4 cameras per CSI-2 port), "
         "or 4 over HDMI cable; 1080p30 RAW10"),
        ("CAN-FD", "10 channels"), ("UART", "8: 4 x RS-232, 4 x RS-485"),
        ("Ultrasonic", "12 trigger and echo pairs"), ("IMU", "2: one on board with magnetometer and barometer"),
        ("GPIO", "8, with PPS in and out")],
    power="whole box about 18 W typical, 33 W peak with the accelerator (estimates carried over from the C8550)",
    supply="24 V battery, 18 to 36 V",
    note="Vendor figures, none measured here. The module's camera inputs, pin compatibility with the C8550 "
         "footprint and power draw are not confirmed.",
)

# Tallest part allowed in each planned area on the bottom side, in mm (matched on the area's text).
# They share the 4.0 mm gap with the capture board's parts; tools/case.py checks the fit.
# A USB-C receptacle sinks 2.6 mm through the board (mid-mount); its shell then stands across the board's
# lower face, so that is what the 4.0 mm gap must take, not the 3.2 mm of a top-mount body.
PLANNED_HEIGHT = {"USB-C": 2.6, "buck": 2.5, "24 V in": 2.5, "fan header": 2.5, "Wi-Fi": 2.0,
                  "eFuse": 1.5, "5 V rail": 2.5, "u.FL": 1.5, "PCIe flex": 1.5, "camera buck": 2.5}


def build():
    b = Board("uno_compute", "compute-board", "Compute board", BW, BH, layers=8, thickness=1.2, flipped=True)
    # rests on a ledge of the case; the lid clamps it from above. The 1.5 mm strip at each short edge is
    # free for the sunk body of the USB-C receptacles, which must reach the wall.
    b.keep = [("bottom", 2.0, 32.0)]
    # the capture board hangs face-down below this board, so its J1 appears mirrored in y
    p1 = b.add("P1", "DF40_P", capture.J1_XY[0], BH - capture.J1_XY[1], {"MP": "GND"}, side="bottom")
    p1.mate = ("uno_capture", "J1")
    b.drawings = [
        (0.5, 0.5, 39.0, 33.0, "top: Thundercomm C8750 module, 39 x 33 mm LGA (pad map under NDA)"),
        # Underside plan, all of it facing the capture board across the 4.0 mm gap. Four USB-C ports, as on
        # a laptop, one or two per wall the case opens. Where a port can sit is set by that gap: a USB-C
        # needs the 2.6 mm its mid-mount body sinks through the board, and the capture board's tallest
        # parts (1.1 mm) leave exactly that much only along the edges. Nothing may sit on the mezzanine
        # plug P1 (x 1.2-20.8, y 17.8-22.2); it meets the capture board's 80-pin J1.
        (0.0, 6.0, 8.0, 8.0, "bottom: USB-C 1, full function"),
        (32.0, 14.0, 8.0, 8.0, "bottom: USB-C 2, full function"),
        (10.0, 0.0, 8.0, 8.0, "bottom: USB-C 3, full function"),
        (22.0, 26.0, 8.0, 8.0, "bottom: USB-C 4, data"),
        (1.0, 27.0, 8.0, 6.5, "bottom: 24 V in"),
        (10.0, 27.0, 7.0, 6.5, "bottom: 2 x u.FL"),
        (19.0, 2.0, 8.0, 7.0, "bottom: TVS, ideal diode, eFuse"),
        (19.2, 9.9, 12.8, 7.4, "bottom: 24 V to 3.8 V / 6 A buck"),
        (31.0, 2.0, 8.0, 7.0, "bottom: 5 V rail from the battery, 4 A"),
        (21.4, 18.4, 10.0, 7.0, "bottom: 24 V to 12 V camera buck, 4 A"),
        (10.0, 9.0, 8.0, 6.0, "bottom: Wi-Fi 6 / BT module"),
        (10.0, 15.5, 3.0, 1.6, "bottom: PCIe flex connector to the AI card"),
        (0.5, 15.9, 3.0, 1.4, "bottom: fan header, side entry"),
    ]
    b.planned_height = PLANNED_HEIGHT
    b.notes = ["Outline and capture-board link only. Layout waits for the module pad map."]
    return b
