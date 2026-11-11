"""Compute board. Only the outline, holes and the capture-board link can be drawn: the module's
pad map is released by Thundercomm under NDA, so everything else is a planning rectangle."""
from model import BH, BW, Board
import capture


def build():
    b = Board("uno_compute", "compute-board", "Compute board", BW, BH, layers=8, thickness=1.2, flipped=True)
    # the capture board hangs face-down below this board, so its J1 appears mirrored in y
    p1 = b.add("P1", "DF40_P", capture.J1_XY[0], BH - capture.J1_XY[1], {"MP": "GND"}, side="bottom")
    p1.mate = ("uno_capture", "J1")
    b.drawings = [
        (4.25, 0.5, 39.0, 33.0, "top: Thundercomm C8550 module, 39 x 33 mm LGA (pad map under NDA)"),
        (2.5, 1.0, 12.0, 9.0, "bottom: TVS, ideal diode, eFuse"),
        (16.0, 1.0, 22.0, 12.0, "bottom: 24 V to 3.8 V / 6 A buck"),
        (39.0, 1.5, 7.0, 9.0, "bottom: USB-C"),
        (21.0, 23.0, 12.0, 10.0, "bottom: Wi-Fi 6 / BT module"),
        (34.0, 13.8, 6.0, 5.0, "bottom: 5 V boost"),
        (34.5, 23.5, 3.0, 6.5, "bottom: 2 x u.FL"),
        (40.0, 23.0, 5.5, 8.0, "bottom: 24 V in"),
        (4.5, 24.0, 15.0, 6.0, "bottom: level shifter, debug pads"),
    ]
    b.notes = ["Outline, holes and capture-board link only. Layout waits for the module pad map."]
    return b
