"""Compute board. Only the outline and the capture-board link can be drawn: the module's
pad map is released by Thundercomm under NDA, so everything else is a planning rectangle."""
from model import BH, BW, Board
import capture

# Parts this board needs but that cannot be placed yet: (function, requirement, vendor)
PLANNED = [
    ("Compute module", "TurboX C8550 (Qualcomm QCS8550), 12 GB + 128 GB, 39 x 33 mm LGA", "Thundercomm"),
    ("Input protection", "TVS + ideal-diode controller + eFuse for the 24 V battery", "not selected"),
    ("Main buck", "18-36 V to 3.8 V at 6 A, under 2.5 mm tall; feeds the module and Wi-Fi only (about 14 W peak)", "not selected"),
    ("5 V rail", "buck from the battery, 18-36 V to 5 V at 3 A, under 2.5 mm tall: capture board 2.1 A plus USB-C 0.9 A", "not selected"),
    ("AI accelerator", "Axelera Metis M.2 2280 (AXE-BME20M1AM01A02), 214 TOPS INT8, 3.5 to 9 W, on the module's "
     "2-lane PCIe Gen4 port; 22 x 80 mm, so it does not fit the present 47 mm case", "Axelera"),
    ("M.2 socket", "M-key, 5.6 mm high, for the accelerator card", "not selected"),
    ("3.3 V rail", "buck from the battery, 18-36 V to 3.3 V at 4 A, for the accelerator card", "not selected"),
    ("Wi-Fi / Bluetooth", "Wi-Fi 6 module on USB: the accelerator takes the PCIe port Wi-Fi used", "not selected"),
    ("Level shifter", "1.8 V to 3.3 V, 8 lines", "not selected"),
    ("USB-C receptacle", "USB 3.1 + DisplayPort, with ESD and CC parts; mid-mount (sunk) type, at most 3.1 mm "
     "below the board: a standard 3.2 mm top-mount receptacle does not fit the 4.0 mm gap", "not selected"),
    ("Battery input", "2-pin locking power connector, 3 A", "not selected"),
    ("Antenna connectors", "2 x u.FL", "not selected"),
    ("Supervisor and watchdog", "voltage supervisor with a window watchdog on the module's reset line: "
     "restarts the processor if it hangs or its supply sags", "not selected"),
    ("Fan header", "2-pin side-entry at the board edge, 5 V switched by the module (PWM)", "not selected"),
    ("Fan", "Sunon MF30060V1-1000U-A99, 30 x 30 x 6.5 mm axial, 5 V, 0.56 W, in the heat-sink lid", "Sunon"),
]

# What the system is, for the viewer. Vendor figures (Qualcomm QCS8550 product brief, Thundercomm C8550 module
# data via RidgeRun and Macnica, Lattice CertusPro-NX); none measured on this design.
SYSTEM = dict(
    arch="Arm 64-bit (ARMv9)", not_arch="not x86",
    soc="Qualcomm QCS8550", module="Thundercomm TurboX C8550, 39 x 33 mm solder-down module", process="4 nm",
    cpu="8 cores: 1 x Cortex-X3 at 3.2 GHz, 4 x performance at 2.8 GHz, 3 x Cortex-A510 at 2.0 GHz", cores=8,
    npu_tops=48, npu="Hexagon Tensor Processor, INT8", accel_tops=214, total_tops=262,
    accel="Axelera Metis M.2 card, INT8, 3.5 to 9 W, about $290; planned, 22 x 80 mm",
    cpu_option="Thundercomm C8750 (8 Qualcomm Oryon cores, up to 4.32 GHz, 3 nm) drops into the same 39 x 33 mm "
               "footprint, but has one PCIe port, which the FPGA needs: faster CPU or the accelerator, not both, "
               "without adding a PCIe switch", gpu_tops=12, gpu="Adreno 740, FP16; OpenCL 3.0, Vulkan 1.2",
    ram="12 GB LPDDR5X", storage="128 GB UFS 3.1", os="Linux or Android",
    video="decode 8K60 / 4K240, encode 8K30 / 4K120",
    links="cameras straight into three CSI-2 inputs (2 lanes each); PCIe Gen3 x1 to the FPGA for the sensors; "
          "PCIe Gen4 x2 to the AI accelerator; USB to Wi-Fi; USB 3.1 Type-C with DisplayPort",
    camera_path="Deserializer to processor with no FPGA in between: hardware image pipeline, frames in DMA buffers "
                "the GPU and NPU import without a copy. The FPGA sets the frame-sync pulse and records its time.",
    fpga="Lattice CertusPro-NX LFCPNX-100, about 96k logic cells, hard PCIe block, 9 x 9 mm",
    io=[("Cameras", "up to 12 over GMSL2 coax (3 deserializers, 4 cameras per CSI-2 port), "
         "or 4 over HDMI cable; 1080p30 RAW10"), ("CAN-FD", "10 channels"), ("UART", "8: 4 x RS-232, 4 x RS-485"),
        ("Ultrasonic", "12 trigger and echo pairs"), ("IMU", "2: one on board with magnetometer and barometer"),
        ("GPIO", "8, with PPS in and out")],
    power="module 6 W typical, 12 W peak; accelerator 3.5 to 9 W; whole box about 18 W typical, 33 W peak (estimates)",
    supply="24 V battery, 18 to 36 V",
    note="AI figures are the vendors'. 262 TOPS is the sum of two devices, not one pool: a model runs on one or the other.",
)

# Tallest part allowed in each planned area on the bottom side, in mm (matched on the area's text).
# They share the 4.0 mm gap with the capture board's parts; tools/case.py checks the fit.
PLANNED_HEIGHT = {"USB-C": 3.1, "buck": 2.5, "24 V in": 2.5, "fan header": 2.5, "Wi-Fi": 2.0,
                  "eFuse": 1.5, "5 V rail": 2.5, "u.FL": 1.5, "level shifter": 1.5}


def build():
    b = Board("uno_compute", "compute-board", "Compute board", BW, BH, layers=8, thickness=1.2, flipped=True)
    b.keep = [("bottom", 2.0, 32.0)]     # rests on a ledge of the case; the lid clamps it from above
    # the capture board hangs face-down below this board, so its J1 appears mirrored in y
    p1 = b.add("P1", "DF40_P", capture.J1_XY[0], BH - capture.J1_XY[1], {"MP": "GND"}, side="bottom")
    p1.mate = ("uno_capture", "J1")
    b.drawings = [
        (0.5, 0.5, 39.0, 33.0, "top: Thundercomm C8550 module, 39 x 33 mm LGA (pad map under NDA)"),
        (1.5, 1.0, 10.0, 9.0, "bottom: TVS, ideal diode, eFuse"),
        (12.0, 1.0, 19.0, 12.0, "bottom: 24 V to 3.8 V / 6 A buck"),
        (31.5, 4.5, 7.3, 9.0, "bottom: USB-C"),
        (17.5, 23.0, 12.0, 10.0, "bottom: Wi-Fi 6 / BT module"),
        (31.5, 14.5, 7.3, 8.0, "bottom: 5 V rail from the battery, 3 A"),
        (30.0, 23.5, 3.0, 6.5, "bottom: 2 x u.FL"),
        (33.5, 23.0, 5.3, 8.0, "bottom: 24 V in"),
        (1.5, 24.0, 15.0, 6.0, "bottom: level shifter, debug pads"),
        (0.0, 11.0, 5.0, 4.0, "bottom: fan header, side entry"),
    ]
    b.planned_height = PLANNED_HEIGHT
    b.notes = ["Outline and capture-board link only. Layout waits for the module pad map."]
    return b
