# UNO hardware

Hardware for the intelligent wheelchair acquisition system, derived from `采集板URS需求清单.pdf` (接口设计版). Three boards of 40 x 34 mm stack inside one case of 47.3 x 37.7 x 31.9 mm, for either camera adapter card, with a finned heat-sink lid and a 30 mm fan.

```
heat-sink lid with a 30 mm fan
compute board   40 x 34 mm     Qualcomm Q-8750 module (8 Oryon cores), 24 V power stage, Wi-Fi, 4 x USB-C
   |  4 camera ports, SPI, 5 V, PPS            60-pin mezzanine, 4.0 mm
capture board   40 x 34 mm     FPGA: 8 UART, 10 CAN-FD, 12 ultrasonic, 2 IMU, 4 CSI-2
   |  4 x CSI-2                               60-pin mezzanine, 3.0 mm
camera adapter  40 x 24 mm           GMSL2 (over 1 m) or HDMI cable (up to 1 m)
```

## Status

Every board has a KiCad 10 project with real footprints and nets. **None is ready to fabricate:** the generated boards are placed but not routed, and the autorouted copies in `routed/` are first passes. `status.csv` holds the current numbers:

| Board | KiCad project | Parts | Nets | Connections to route | State |
|---|---|---|---|---|---|
| Capture | `capture-board/kicad/uno_capture` | 285 | 302 | 1018 | All parts placed with nets |
| HDMI adapter | `camera-adapters/kicad/uno_adp_hdmi` | 69 | 90 | 319 | All parts placed with nets |
| GMSL2 adapter | `camera-adapters/kicad/uno_adp_gmsl` | 77 | 80 | 220 | Placed, with four low-profile coax receptacles and PoC filters |
| 12-camera GMSL2 adapter | `camera-adapters/kicad/uno_adp_gmsl12` | 197 | 147 | 495 | Placed: three deserializers, twelve coax inputs |
| Compute | `compute-board/kicad/uno_compute` | 1 | 36 | 28 | Outline and mezzanine only; blocked on the module pad map (NDA) |

KiCad's rule check reports no violations on any board. That check covers placement and pads only, since there is no copper yet. There is no schematic: the nets are defined in `tools/` and listed in each board's `*_nets.csv`.

The boards have no mounting holes. Removing the two screw strips shortened every board from 47.5 to 40 mm (16% less area); the case holds each board by its short edges instead.

A pin-by-pin audit against the manufacturer data sheets, what it fixed and what remains unverified is in `audit.md`. Every pad left open is listed with its reason in `open_pins.csv`.

## Layout of this repository

| Path | Content |
|---|---|
| `tools/` | The design itself, as Python: `capture.py`, `adapters.py`, `compute.py` describe the boards; `gen.py` generates everything else |
| `<board>/kicad/` | Generated KiCad project and top/bottom renders |
| `<board>/*_bom.csv`, `*_nets.csv`, `*_pos.csv` | Generated bill of materials, netlist and pick-and-place file |
| `audit.md`, `status.csv`, `open_pins.csv` | Audit report, per-board counts, pads left open with reasons |
| `bom_analysis.md`, `vendors.csv` | Generated BOM analysis and vendor list for the whole stack (no prices) |
| `capture-board/fpga_pins.csv`, `connectors.csv`, `uno_capture.pdc` | Generated FPGA ball plan, J1-J4 pinouts and Lattice Radiant pin constraints |
| `src/` | Linux drivers: capture-board FPGA (PCIe) and the GMSL2 deserializer. Compile-tested only; see `src/README.md` |
| `case/` | Enclosure and cooling: OpenSCAD source, STL files for two shells and a heat-sink lid, renders. Modelled only; see `case/README.md` |
| `fab/<board>/` | Generated gerbers, drill files, ODB++, STEP, IPC-2581 and the rule-check report. Rehearsal only: not routed |
| `sim/`, `sim_report.md` | Generated pre-layout S-parameters of the GMSL2 channels and the power-over-coax filter, checked against ADI's channel masks |
| `routed/` | Autorouted copies of the boards with their rule-check reports and `status.csv` (`make route`), and their differential pairs length-matched where the router finished them, with `pairs.csv` (`make tune`). First pass only; see below |
| `rtl/` | FPGA logic: SPI slave, record queue, register block, time counter and the event sources, with a self-checking testbench (`make rtl`, 40 checks). Simulated only |
| `examples/` | `dual_infer.py`: one network on the GPU with tinygrad and one on the NPU, running together |
| `tests/` | 56 tests: the design passes every check, each check fails on a deliberately broken copy, and the tools refuse bad input |
| `lib/uno.pretty` | The two land patterns not in KiCad's libraries (FPGA, CAN transceiver) |
| `viewer/index.html` | Interactive viewer; opens straight from the file, or `make serve` for http://127.0.0.1:8137/viewer/. Its **3D model** view turns every board (KiCad's own 3D model) and both cases (the STL parts, with an explode slider and x-ray walls) and lists each board's ports; it needs `make models` to have run, which writes `viewer/3d/` (not kept in git) |
| `vendor/` | Lattice pinout file used for the FPGA |

Regenerate after any change (needs KiCad 10 installed in `/Applications`):

```
make boards    # KiCad projects, BOMs, netlists, placement files, fabrication files, viewer
make case      # STL files and renders of the case (needs the local uno-scad container image)
make drivers   # Linux modules, against the kernel headers in KDIR
make route     # autoroute the boards into routed/ (needs the uno-route image and the Freerouting jar)
make tune      # length-match the differential pairs of the routed boards; results in routed/pairs.csv
make models    # 3D models of the boards and the case for the viewer, into viewer/3d/
make lint      # Python style check
make rtl       # simulate the FPGA logic against its testbench (needs the uno-rtl container image)
make example   # GPU and NPU networks together (AI_PY=python with examples/requirements.txt)
make test      # unit tests of the generator and its checks (pytest)
make check     # lint, boards, tests and the case clash checks in one go
make serve     # local viewer at http://127.0.0.1:8137/viewer/
```

`make boards` fails if any check fails, including KiCad's own rule check:

- every FPGA pin exists in the package, is used once, and matches its bank voltage; MIPI only in the 1.2 V bank; differential signals on true pairs;
- all URS channels are present (8 UART, 10 CAN, 12 ultrasonic, 4 CSI);
- every pin named in the design exists on its footprint; every pad has a net or a written reason to be open; every net has at least two pins;
- every IC supply pin is on a rail within its data sheet range, and differential pairs on the mezzanine connectors are on neighbouring pins of one row;
- no two footprints overlap, none leaves the outline, and none sits in the edge strips the case grips;
- parts facing each other across a board-to-board gap fit (nominal package heights);
- each mating connector lines up pad for pad with its partner on the other board, and takes its nets from it.

## URS traceability

| URS | Where it is met |
|---|---|
| F-01 8 UART | 4 x RS-232 + 4 x RS-485 on J3 (the level split is an assumption) |
| F-02 10 CAN-FD | 5 dual transceivers on J3; controllers and fault detection in the FPGA |
| F-03 12 ultrasonic | Independent trigger and echo per sensor on J4 |
| F-04 2 IMU | IMU0 on board (6-axis, magnetometer, barometer); IMU1 external on J3 |
| F-05 4 CSI-2 | All four camera ports pass through the capture board to the processor's own camera inputs |
| F-06 swappable adapter | Two cards on the same J2 pinout, identified by EEPROM |
| F-07 PCIe Endpoint | **Not met, by decision (13 Nov):** the capture board talks to the processor over SPI with an interrupt, not PCIe. Video no longer passes through it, and SPI frees the processor's one PCIe port for the AI accelerator |
| F-08 to F-10 | FPGA logic: aggregation, link monitoring, 8 GPIO. Firmware update over the link is not designed; JTAG is on test pads |
| P-01 to P-06 | Architecture claims only. Nothing has been measured. |

Details, open items and sources are in each board's README.
