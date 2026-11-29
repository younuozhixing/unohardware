# UNO hardware

Hardware for the intelligent wheelchair acquisition system, derived from `采集板URS需求清单.pdf` (接口设计版). Three boards of 40 x 34 mm and the module frame under the compute module stack inside one case of 47.3 x 37.7 x 34.6 mm (62 cm³), for either camera adapter card, with a finned heat-sink lid and a 30 mm fan.

```
heat-sink lid with a 30 mm fan
module frame    40 x 34 mm     IMDT IM-SOM-8553 module (Qualcomm QCS8550, 8 Kryo cores, 8 GB + 128 GB)
   |  module signals, 3.8 V                    2 x 80-pin mezzanine, 1.5 mm
compute board   40 x 34 mm     24 V power stage, 12 V camera buck, Wi-Fi 6 / Bluetooth, 1 x USB-C, PCIe flex to the AI accelerator
   |  4 camera ports, SPI, 5 V, 12 V cameras   80-pin mezzanine, 4.0 mm
capture board   40 x 34 mm     FPGA: 8 UART, 10 CAN-FD, 12 ultrasonic, 2 IMU, 4 CSI-2
   |  4 x CSI-2, 12 V cameras                  80-pin mezzanine, 3.0 mm
camera adapter  40 x 24 mm           GMSL2 (over 1 m) or HDMI cable (up to 1 m)
```

## Status

Every board has a KiCad 10 project with real footprints and nets. **Five boards pass the release gate at present (28 Nov): the three camera cards, the compute board and the module frame. The capture board is not released: 10 of its 1031 connections are open.** The gate refuses an open connection, a rule-check error, an unmatched pair, a DFM limit missed, and any FAIL of the signal- and power-integrity audit (`make si`, `si_report.md`). The five were routed with their plane layers closed to signal tracks, every supply path of an amp or more drawn as copper in the board's description, every ground pad's via placed before the autorouter, and each pair side at the width its distance to its partner asks for. The capture board moved to ten layers, 1.2 mm, so that it could route at all: on 8 layers four complete routes ended 34 to 46 connections short. Three complete routes on the new stack (26 to 28 Nov) end 23, 14 and **10 open**, every one rule-check clean with 14 of 14 pairs matched; the last has no audit FAIL, after 50 on the routing of 24 Nov and 2 on the route before it. A fourth, later the same day, ended 13 open and is not kept. What the gate does not say: the pairs on the four 8-layer boards are on their impedance target but **not coupled** (none runs side by side over 80 % of its length); the six boards carry 841 audit WARNs, each a loss of margin nobody has judged; they now need filled and capped vias in pads, which each release README counts; and the autorouter's result differs from run to run, so a new `make route` is not certain to pass again. The generated boards are placed but not routed, and the autorouted copies in `routed/` are an autorouter's work followed by a path search, not a layout engineer's. `status.csv` holds the placement numbers; `routed/status.csv` the routed ones:

| Board | KiCad project | Parts | Nets | Connections to route | Routed: open |
|---|---|---|---|---|---|
| Capture | `capture-board/kicad/uno_capture` | 280 | 275 | 1031 | **10 open — not released** (10 layers, 1.2 mm; routed 28 Nov): rule check clean, 14 of 14 pairs matched, 12 of 12 camera pairs coupled, 0 audit FAIL, 102 WARN; 130 open after the autorouter's 6 passes, 10 after the path search. Ten slow single lines, nine of them at FPGA balls whose vias reach only In3: JTAG_TCK, CFG_INITN, UART3_RXD, PPS_IN, CAM_FSYNC_INT, CAN0_RXD, CAN2_TXD, CAN3_RXD, CAN7_RXD, +3V3_FB |
| HDMI adapter | `camera-adapters/kicad/uno_adp_hdmi` | 76 | 94 | 353 | **0 open — released** (8 layers; 25 Nov): rule check clean, 24 of 24 pairs matched, no audit FAIL, 168 WARN; 6 of its 12 CSI pairs laid coupled before the autorouter (26 Nov), 4 of 24 pairs coupled over 80 %; the rest each side at a single line's width |
| GMSL2 adapter | `camera-adapters/kicad/uno_adp_gmsl` | 77 | 80 | 222 | **0 open — released** (25 Nov): rule check clean, 3 of 3 pairs matched, no audit FAIL, 36 WARN; 2 of its 3 pairs routed coupled |
| 12-camera GMSL2 adapter | `camera-adapters/kicad/uno_adp_gmsl12` | 197 | 145 | 511 | **0 open — released** (8 layers; 25 Nov): rule check clean, 9 of 9 pairs matched, no audit FAIL, 140 WARN; In4 is now a VCAM plane |
| Compute | `compute-board/kicad/uno_compute` | 109 | 114 | 514 | **0 open — released** (8 layers; routed again 26 Nov with wider supply copper: VBUS 9 K, was 27 K): rule check clean, 22 of 22 pairs matched, no audit FAIL, 255 WARN; BOM complete, battery lead AWG 24 |
| Module frame | `compute-board/kicad/uno_som` | 19 | 81 | 285 | **0 open — released** (8 layers; 25 Nov): rule check clean, 20 of 20 pairs matched, no audit FAIL, 140 WARN |

KiCad's rule check reports no violations on any placed board, and none on any routed copy either. There is no schematic: the nets are defined in `tools/` and listed in each board's `*_nets.csv`.

The capture board is the last board not released, and the only board whose route is not complete. Its move from eight to ten layers, 1.2 mm (26 Nov), gave it three ground planes and six routing layers beside the supply layer, In8; the camera pairs run coupled, 12 of 12, at a 0.15 mm gap between the ground planes. What the 8-layer build could not do at all, the 10-layer build does with 10 connections left (28 Nov): 130 open after the autorouter, then the path search of `tools/maze.py`, which moves other nets out of a stuck connection's way and, as a last step, lifts the copper round its two ends and lays it again. Along the way: the slow lines are now assigned to the FPGA balls nearest to where they go (the pads of a pool at one voltage are matched to its nets by least distance), so echo lines leave towards the top edge and CAN lines towards the bottom; the buffers' pull resistors and capacitors stand clear of the strip under J4's pads, where no through via fits; 75 escape vias are placed before the autorouter (82 in the generator now, adding the converters' feedback pins); a searched track that cuts the +1V8 flood has the pieces joined up again, unless that leaves the rail under its current; and +1V8 to J2 and VCAM's edge beside J2 are drawn copper with the width their currents need. The ten that remain are interior FPGA balls, JTAG_TCK and CFG_INITN among them, boxed in on In2 and In3: their in-pad and dogbone vias reach only In3, and the pockets round them have no exit. A fourth route, later the same day, put the array's capacitors along rows to free the gaps of the two balls they cover and a through via in every land; it ended 13 open, and is not kept: it closed CAN0_RXD but not CAN7_RXD. The steps that closed the 8-layer board's last twenty are in `audit.md`. The HDMI card went to eight layers and is routed and released (see `camera-adapters/README.md`).
The compute module is the IMDT IM-SOM-8553 (Qualcomm QCS8550, 8 GB + 128 GB, 37 x 30 mm), whose pin map and carrier footprint are public. It is soldered to its own frame board, `uno_som`, because it has parts on its underside; the frame plugs into the compute board 1.5 mm below, which carries the power stage (three bucks from the battery behind a fuse, an ideal diode and a TVS), one USB Type-C port, the Wi-Fi 6 / Bluetooth module and the flat-cable connector to the AI accelerator. Both boards are routed with every pair inside 0.15 mm. Open: the three unconfirmed connectors, IMDT's word on one supply-sense pad, a module height taken from a 3D model, and the accelerator's carrier and flex, which are not designed. Details are in `compute-board/README.md`. Module figures are IMDT's; nothing is measured.

The boards have no mounting holes. Removing the two screw strips shortened every board from 47.5 to 40 mm (16% less area); the case holds each board by its short edges instead.

A pin-by-pin audit against the manufacturer data sheets, what it fixed and what remains unverified is in `audit.md`. Every pad left open is listed with its reason in `open_pins.csv`.

## Layout of this repository

| Path | Content |
|---|---|
| `tools/` | The design itself, as Python: `capture.py`, `adapters.py`, `compute.py`, `som.py` describe the boards; `gen.py` generates everything else |
| `<board>/kicad/` | Generated KiCad project and top/bottom renders |
| `<board>/*_bom.csv`, `*_nets.csv`, `*_pos.csv` | Generated bill of materials, netlist and pick-and-place file |
| `audit.md`, `status.csv`, `open_pins.csv` | Audit report, per-board counts, pads left open with reasons |
| `bom_analysis.md`, `vendors.csv` | Generated BOM analysis and vendor list for the whole stack |
| `tools/prices.csv`, `cost.csv` | Hand-kept distributor prices, with the date and source of each, and the costed BOM generated from them. A quote was never asked for. The Viewer's **BOM and vendors** and **Cost** tabs are the readable versions: every line of every board with its member part, vendor, ordering status and price, searchable, plus the vendor roll-up |
| `capture-board/fpga_pins.csv`, `connectors.csv`, `uno_capture.pdc` | Generated FPGA ball plan, J1-J4 pinouts and Lattice Radiant pin constraints |
| `src/` | Linux drivers: capture-board FPGA over SPI (character device, GPIO, three I2C buses), the ten CAN channels as SocketCAN interfaces, the GMSL2 deserializer and the camera power protector. Compiled and run against models and the FPGA logic, never on hardware; see `src/README.md` |
| `case/` | Enclosure and cooling: OpenSCAD source, STL files for two shells and a heat-sink lid, renders. Modelled only; see `case/README.md` |
| `fab/<board>/` | Exports from the **placement-only** boards: a rehearsal of the fabrication pipeline, with every file named `NOT-FOR-FABRICATION` and a `FAB-NOTICE.txt`, because most of their nets are unconnected |
| `fab/release/<board>/` | What a fabricator gets, written by `make release` only for a routed board that passes every gate in `tools/fab_release.py`: fully routed, no rule-check error, pairs matched, DFM limits met, every planned part on the board, and no FAIL in the signal- and power-integrity audit. Its README states the limits it was checked against and the BOM lines that still block assembly. A board that fails a gate has no directory here: at present the five released boards have one, the capture board does not |
| `sim/`, `sim_report.md` | Generated pre-layout S-parameters of the GMSL2 channels and the power-over-coax filter, checked against ADI's channel masks |
| `routed/` | Autorouted copies of the boards with their rule-check reports and `status.csv` (`make route`), and their differential pairs length-matched where the router finished them, with `pairs.csv` (`make tune`). First pass only; see below |
| `rtl/` | FPGA logic: SPI slave, record queue, register block, time counter and every event source — UART, classic CAN, ultrasonic trigger and echo, IMU over SPI, GPIO and frame start — with a self-checking testbench (`make rtl`, 63 checks) and unit testbenches for the CAN receiver and the sensor SPI master (`make rtl-units`). Simulated only |
| `daemon/` | `uno-daemon`: reads the event records and publishes each on its own `unomsg` topic, so consumers subscribe to a sensor rather than parse the wire format. Built and tested against a sibling `unomsg-rs` checkout; see `daemon/README.md` |
| `cosim/` | The Linux driver run against the FPGA logic: `uno_capture.c` compiled unmodified against a user-space stand-in for the kernel (`shim/`), talking to `rtl/` through its SPI pins in the simulator, with models of the EEPROM, an SPI sensor and twelve ultrasonic sensors (`make cosim`, 53 checks) |
| `examples/` | `dual_infer.py`: one network on the GPU with tinygrad and one on the NPU, running together |
| `tests/` | 159 tests: the design passes every check, each check fails on a deliberately broken copy, and the tools refuse bad input |
| `lib/uno.pretty` | The 15 land patterns not in KiCad's libraries; `model.py` gives the source of each |
| `viewer/index.html` | Interactive viewer; opens straight from the file, or `make serve` for http://127.0.0.1:8137/viewer/. Its **3D model** view turns every board (KiCad's own 3D model) and both cases (the STL parts, with an explode slider and x-ray walls) and lists each board's ports; it needs `make models` to have run, which writes `viewer/3d/` (not kept in git) |
| `vendor/` | Lattice pinout file used for the FPGA |

Regenerate after any change (needs KiCad 10 installed in `/Applications`):

```
make boards    # KiCad projects, BOMs, netlists, placement files, fabrication files, viewer
make case      # STL files and renders of the case (needs the local uno-scad container image)
make drivers   # Linux modules, against the kernel headers in KDIR
sh tools/images.sh   # once: build the local uno-route, uno-scad, uno-rtl and uno-kbuild22 container images
make route     # autoroute the boards into routed/ (Freerouting 1.9.0 in the uno-route image, and 2.6.0 natively for the capture board)
make tune      # length-match the differential pairs of the routed boards; results in routed/pairs.csv
make si        # audit impedance, coupling, return path, vias and supply copper of the routed boards: si_report.md
make release   # gate each routed board for fabrication: writes fab/release/<board>/ or says why not
make models    # 3D models of the boards and the case for the viewer, into viewer/3d/
make lint      # Python style check
make rtl       # simulate the FPGA logic against its testbench (needs the uno-rtl container image)
make rtl-units # simulate the CAN receiver and the sensor SPI master on their own testbenches
make cosim     # run the unmodified Linux driver against the FPGA logic (uno-kbuild22 and uno-rtl images)
make gmsl-test # run the unmodified camera-card drivers (deserializer, power protector) against models of their chips
make example   # GPU and NPU networks together (AI_PY=python with examples/requirements.txt)
make test      # unit tests of the generator and its checks (pytest)
make check     # lint, boards, tests and the case clash checks in one go
make serve     # local viewer at http://127.0.0.1:8137/viewer/
```

Two versions of the autorouter are in use, and `routed/status.csv` names the one each board was routed with. Freerouting 1.9.0, a jar run in the `uno-route` container, routed the five released boards. Freerouting 2.6.0 (25 Nov 2026) routes the capture board: the project's native command-line build, with no container and no Java, installed by `sh tools/images.sh router <tar.gz>`, which checks its SHA-256 (`tools/images.sh` has the sum and the source); `ROUTE_ROUTER=1.9.0` or `2.6.0` picks a version for one run. 2.6.0 goes on line at its start, to its analytics server and to api.github.com for a newer release. `tools/route.py` always runs it with `--usage_and_diagnostic_data.disable_analytics=true`, the switch its own settings file names, and, since the release check has no switch, with its HTTP pointed at a closed local port: watched with `lsof`, it then opens no connection (two hosts without either, one with the flag alone). It is run without its optimisation stage, which on the capture board ran 37 minutes after two passes without writing a result; a run that writes no session file is a failed run and the previous routed board is kept.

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
| F-02 10 CAN-FD | 5 dual CAN-FD transceivers on J3; the FPGA receives classic CAN 2.0A/2.0B on all ten channels. FD needs a Bosch-licensed controller, and there is none |
| F-03 12 ultrasonic | Independent trigger and echo per sensor on J4 |
| F-04 2 IMU | IMU0 on board (6-axis, magnetometer, barometer); IMU1 external on J3 |
| F-05 4 CSI-2 | All four camera ports pass through the capture board to the processor's own camera inputs |
| F-06 swappable adapter | Two cards on the same J2 pinout, identified by EEPROM |
| F-07 PCIe Endpoint | **Not met, by decision (13 Nov):** the capture board talks to the processor over SPI with an interrupt, not PCIe. Video no longer passes through it, and SPI frees the processor's one PCIe port for the AI accelerator |
| F-08 to F-10 | FPGA logic: aggregation, link monitoring, 8 GPIO. Firmware update over the link is not designed; JTAG is on test pads |
| P-01 to P-06 | Architecture claims only. Nothing has been measured. |

Details, open items and sources are in each board's README.
