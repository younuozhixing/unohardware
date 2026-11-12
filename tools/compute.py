"""Compute board. Only the outline, holes and the capture-board link can be drawn: the module's
pad map is released by Thundercomm under NDA, so everything else is a planning rectangle."""
from model import BH, BW, Board
import capture

# Parts this board needs but that cannot be placed yet: (function, requirement, vendor)
PLANNED = [
    ("Compute module", "TurboX C8550 (Qualcomm QCS8550), 12 GB + 128 GB, 39 x 33 mm LGA", "Thundercomm"),
    ("Input protection", "TVS + ideal-diode controller + eFuse for the 24 V battery", "not selected"),
    ("Main buck", "18-36 V to 3.8 V at 6 A, under 2.5 mm tall", "not selected"),
    ("5 V rail", "boost from 3.8 V, at least 2.1 A plus USB-C", "not selected"),
    ("Wi-Fi / Bluetooth", "Wi-Fi 6 module on PCIe, as on Thundercomm's reference carrier", "not selected"),
    ("Level shifter", "1.8 V to 3.3 V, 8 lines", "not selected"),
    ("USB-C receptacle", "USB 3.1 + DisplayPort, with ESD and CC parts", "not selected"),
    ("Battery input", "2-pin locking power connector, 3 A", "not selected"),
    ("Antenna connectors", "2 x u.FL", "not selected"),
    ("Fan header", "2-pin side-entry at the board edge, 5 V switched by the module (PWM)", "not selected"),
    ("Fan", "30 x 30 x 7 mm axial, 5 V, in the heat-sink lid", "not selected"),
]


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
        (31.5, 14.5, 6.0, 5.0, "bottom: 5 V boost"),
        (30.0, 23.5, 3.0, 6.5, "bottom: 2 x u.FL"),
        (33.5, 23.0, 5.3, 8.0, "bottom: 24 V in"),
        (1.5, 24.0, 15.0, 6.0, "bottom: level shifter, debug pads"),
        (0.0, 11.0, 5.0, 4.0, "bottom: fan header, side entry"),
    ]
    b.notes = ["Outline and capture-board link only. Layout waits for the module pad map."]
    return b
