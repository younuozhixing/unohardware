# UNO hardware

Hardware for the intelligent wheelchair acquisition system, derived from `采集板URS需求清单.pdf` (接口设计版). Three boards of 60 x 40 mm and the module frame under the compute module stack inside one case of 67.3 x 43.7 x 36.6 mm (108 cm³), for either camera adapter card, with a finned heat-sink lid, a 30 mm fan and a flush fan guard.

```
heat-sink lid with a 30 mm fan
module frame    60 x 40 mm     IMDT IM-SOM-8553 module (Qualcomm QCS8550, 8 Kryo cores, 8 GB + 128 GB)
   |  module signals, 3.8 V                    2 x 80-pin mezzanine, 1.5 mm
compute board   60 x 40 mm     24 V power stage, 12 V camera buck, Wi-Fi 6 / Bluetooth, 1 x USB-C, PCIe flex to the AI accelerator
   |  4 camera ports, SPI, 5 V, 12 V cameras   80-pin mezzanine, 4.0 mm
capture board   60 x 40 mm     FPGA: 8 UART, 10 CAN-FD, 12 ultrasonic, 2 IMU, 4 CSI-2
   |  4 x CSI-2, 12 V cameras                  80-pin mezzanine, 3.0 mm
camera adapter  60 x 24 mm           GMSL2 (over 1 m) or HDMI cable (up to 1 m)
```

## Status

Every board has a KiCad 10 project with real footprints and nets. **All six are released at 嘉立创's rules: the capture board, the 4-camera GMSL2 card, the HDMI card, the 12-camera GMSL2 card, the compute board and the module frame.** Each is fully routed, rule-check clean, every pair matched, no audit FAIL, and `fab/release/<board>/` holds its order files. 嘉立创EDA 专业版 was run on every board's route (`make lceda`), including the capture board's and the 12-camera card's new copper: the capture board agrees piece for piece, the 12-camera card differs only in the known re-pour of its thin B.Cu +5V zone (7.73 mm² ours, 5.15 mm² in the editor), and both pass at our limits with 0 violations.

**The last four opens were closed after the router alone could not reach them.** The capture board carries the CBG256 FPGA (14 x 14 mm, 0.8 mm pitch) after the 0.5 mm array could not be escaped; at 60 x 40 mm and 12 layers the autorouter plus repeated `close_links` rounds took its route from 40+ opens to 2, and its 11 hole-to-hole errors were fixed by sliding vias along their own tracks. The last two, CAN8_T and CAN9_H at the CAN termination row, were boxed in by a +1V8 vertical across the only crossing and by the CSI bundles on every inner layer; `tools/route.py`'s close searched for a path through the copper, re-routed the nets in the way (+1V8, the CSI clock and data sides, CAN and CFG lines) and kept each step only where the rule check stayed clean and the open count fell. On the 12-camera card, +1V0 at C22.1/C23.1 was closed by hand: the direct lane south of the caps is a fence of through-vias that has nowhere to move to, so the track runs north of the pad row under the F.Cu resistor gap, down the 0.45 mm slot between C22.2 and C23.1 and into C23.1's pad, with C22.2's plane tie re-tied to the adjacent GND via. Its +3V3 open at U3.24/C37.1, walled by the +1V0 track, the camera I2C run and a GND stitch, was closed by the same rip search, which re-routed twelve nets round it. The 12-camera card's earlier route ended with the middle deserializer's 3.3 V pin closed by moving a capacitor and taking a via in the pad; that pack has been withdrawn and only the current release is kept. Whether twelve cameras stream at once on one module is still IMDT's to answer; three stacks on the 4-camera cards carry twelve without that answer (`compute-board/README.md`, open item 7). What closed the compute board and the frame, after whole-board re-routes kept trading one handful of open pads for another: (1) the no-track areas the generator reserves under pads meant for an in-pad via lay on the wrong layer for parts on the underside, over the pad itself, and were left in place after the via was drawn, where they sealed the pins behind them; both are fixed in `tools/kicad.py` and `tools/route.py`; (2) `tools/close_links.py` closes the last pads one at a time, lifting the copper round a pad, giving it its via and laying everything again, a step kept only if the rule check is clean and fewer connections are open; (3) on the compute board the pull-ups and a capacitor that stood over the USB-C receptacle's contacts moved clear of them; (4) on the frame the module's PCIe wake pad is left open, by decision: the accelerator cannot wake the module over PCIe. 嘉立创EDA found one defect KiCad's check had passed, two vias stacked in one ball of the frame, now removed. **Parts:** see "Parts at 立创商城" below: three consigned, one short for five boards. The gate refuses an open connection, a rule-check error, an unmatched pair, a DFM limit missed, and any FAIL of the signal- and power-integrity audit (`make si`, `si_report.md`). The boards were routed with their plane layers closed to signal tracks, every supply path of an amp or more drawn as copper in the board's description, every ground pad's via placed before the autorouter, and each pair side at the width its distance to its partner asks for. The capture board moved to ten layers, then to twelve at 1.2 mm and 60 x 40 mm, so that it could route at all: on 8 layers four complete routes ended 34 to 46 connections short, and at 52 x 36 mm on 12 layers two full routes both stopped at 9 open. At 60 x 40 mm a 2-pass autorouter session followed by repeated `close_links` rounds and the final rip closes reach **0 open**, rule-check clean, 14 of 14 pairs matched, 0 hole-to-hole, and the SI audit has no FAIL. What the gate does not say: the pairs on the four 8-layer boards are on their impedance target but **not coupled** (none runs side by side over 80 % of its length); the six boards carry 811 audit WARNs, each a loss of margin nobody has judged; they now need filled and capped vias in pads, which each release README counts; and the autorouter's result differs from run to run, so a new `make route` is not certain to pass again. The generated boards are placed but not routed, and the autorouted copies in `routed/` are an autorouter's work followed by a path search, not a layout engineer's. `status.csv` holds the placement numbers; `routed/status.csv` the routed ones:

| Board | KiCad project | Parts | Nets | Connections to route | Routed: open |
|---|---|---|---|---|---|
| Capture | `capture-board/kicad/uno_capture` | 280 | 275 | 1031 | **0 open — released, with its 嘉立创 order files** (12 layers, 1.2 mm, 60 x 40 mm): rule check clean, 14 of 14 pairs matched (worst 0.08 mm), 0 hole-to-hole, no audit FAIL, 132 WARN; the last two, CAN9_H and CAN8_T, were closed by re-routing the nets round them; 嘉立创EDA agrees piece for piece; no older pack is kept |
| HDMI adapter | `camera-adapters/kicad/uno_adp_hdmi` | 76 | 94 | 353 | **0 open — released, with its 嘉立创 order files** (8 layers): rule check clean, 24 of 24 pairs matched, no audit FAIL, 150 WARN; 6 of its 12 CSI pairs laid coupled before the autorouter, 4 of 24 pairs coupled over 80 %; the rest each side at a single line's width |
| GMSL2 adapter | `camera-adapters/kicad/uno_adp_gmsl` | 77 | 80 | 222 | **0 open — released, with its 嘉立创 order files (30 Nov)** (25 Nov): rule check clean, 3 of 3 pairs matched, no audit FAIL, 32 WARN; 2 of its 3 pairs routed coupled |
| 12-camera GMSL2 adapter | `camera-adapters/kicad/uno_adp_gmsl12` | 197 | 145 | 511 | **0 open — released, with its 嘉立创 order files** (8 layers, 60 x 24 mm): rule check clean, 9 of 9 pairs matched (worst 0.09 mm), no audit FAIL, 109 WARN; +1V0 (C22.1/C23.1) was closed by hand round the pad-row via fence, +3V3 (U3.24/C37.1) by re-routing the nets round it; 嘉立创EDA agrees at our limits (its re-pour of a thin +5V zone differs, see the order note) |
| Compute | `compute-board/kicad/uno_compute` | 109 | 114 | 514 | **0 open — released** (8 layers, 60 x 40 mm): rule check clean, 22 of 22 pairs matched (worst 0.01 mm), no audit FAIL, 202 WARN; 嘉立创EDA agrees; the radio module is consigned |
| Module frame | `compute-board/kicad/uno_som` | 19 | 81 | 285 | **0 open — released** (8 layers, 60 x 40 mm): rule check clean, 20 of 20 pairs matched (worst 0.00 mm), no audit FAIL, 186 WARN; 嘉立创EDA agrees (a duplicate via the KiCad gate had passed as a warning was found and removed); PCIE1_WAKE_N left open by decision; the compute module is consigned |

**Fabrication is aimed at 嘉立创 (JLCPCB).** The boards are generated to its published capability (`jlc.com/portal/vtechnology.html`, read 29 Nov and again 30 Nov 2026): 0.09 mm track and 0.09 mm space on multilayer FR4, a via 0.25 mm across at the smallest on a 0.15 mm drill, 0.20 mm between two drilled holes, 0.20 mm from copper to a routed edge, and no through hole under 0.15 mm. The capture board and the module frame keep 0.075 mm track and carry blind F.Cu-to-In3.Cu vias, 0.15 mm in a 0.25 mm land, which the 0.5 mm and 0.4 mm pitch arrays need; those two go on 嘉立创's HDI service. It drills blind vias by laser, 0.075 to 0.15 mm, one dielectric at a time, on boards of one to three build-up steps, so a via three dielectrics deep makes each of them a **third-order (三阶) HDI board with three stacked laser vias**: the most expensive class it lists, and one whose stack-up its engineers have to confirm, because the stack-up in `tools/model.py` is an assumed one and not 嘉立创's. Every board is ENIG: 嘉立创 does not tin six layers or more, and asks for ENIG at BGA lands of 0.25 mm and under. `tools/kicad.py` holds the numbers per board (`rules()`), `tools/fab_release.py` gates the drills and rings, and `make lceda` imports every routed board into 嘉立创EDA 专业版 and runs its rule check twice, once at the board's own limits and once at the JLCPCB capability set the editor ships. Hole-to-hole spacing and copper fill connected to nothing are errors now, as KiCad's defaults had them as warnings the gate never counted.

**Ordering files.** Beside every board's BOM, `make boards` writes `<board>_JLC_BOM.csv` (Comment, Designator, Footprint, LCSC Part #) and `<board>_JLC_CPL.csv` (Designator, Mid X, Mid Y, Layer, Rotation): the pair 嘉立创's SMT order takes, fitted parts only, no fiducials or bare test pads. `make release` writes the same pair from the routed board into `fab/release/<board>/`, with the gerbers and drill files zipped. The six released boards' order sets are collected in `jialichuang/`, one folder per board, with `jialichuang/用户手册.md`, the Chinese guide to submitting them at 嘉立创. `jialichuang/MANIFEST.csv` and `SHA256SUMS` list every file with its size and SHA-256; `make packs` rewrites them. Every folder holds only the current release: the earlier packs and the hand-finish list have been withdrawn. Rotations in the placement file are KiCad's: 嘉立创's library holds some packages a quarter or half turn from KiCad's drawing, no order has been previewed yet, and its placement preview has to be checked before an order is paid (`ROTATION` in `tools/kicad.py` is where a correction goes).

**Parts at 立创商城 (LCSC):** `tools/lcsc.csv` names what every BOM line is ordered as: manufacturer part, 立创 part number, Basic or Extended library, and the stock `make lcsc` last read from 嘉立创's parts search. The build fails on a line with no row there. `bom_analysis.md` ("Supply at 嘉立创") and the viewer's 嘉立创 order tab show the state against one order of five boards. Three parts are consigned, bought elsewhere and sent in, because 嘉立创 does not stock them: the compute module (IMDT IM-SOM-8553, not in its library), the FPGA (Lattice LFCPNX-100-9CBG256I, the whole 256-ball CertusPro-NX family at zero on 立创商城) and the radio module (u-blox MAYA-W261-00B, one piece). One is short for five boards: the capture board's 60-pin flat-cable connector (Amphenol F32Q-1A7H1-11060, 9 in stock, 10 needed). The parts 嘉立创 had at zero were replaced with stocked ones on 30 Nov: the fuse (Littelfuse 0451007.MRL), the USB-C receptacle (XKB U262-241N-4BV64, rated 20 V where the GCT part was 48 V), the micro-HDMI (Molex 46765-0301, height still to confirm), the 18-pin connector (TE 1-1734839-8), the HDMI card's inductor (TDK SPM3012T) and the three buck inductors (Coilcraft XGL4020-222MEC). The first swap of those inductors, to the 3.1 mm XAL5030, did not fit the 4.0 mm gap to the capture board and failed the build; the XGL4020 is 2.1 mm, saturates earlier than the XGL5020 the board was drawn with, and puts the 12 V rail at 2.1 MHz to keep TI's minimum inductance. All but a handful of 0402 to 0805 capacitors are Extended parts.

KiCad's rule check reports no violations on any placed board, and none on any routed copy either. There is no schematic: the nets are defined in `tools/` and listed in each board's `*_nets.csv`.

The capture board and the 12-camera card were the last two released (the four closes are above). The capture board's move from eight to ten layers, then to twelve at 1.2 mm and 60 x 40 mm, gave it three ground planes and seven routing layers; the camera pairs run coupled, 12 of 12, at a 0.15 mm gap between the ground planes. At 60 x 40 mm a 2-pass autorouter session followed by repeated `close_links` rounds closes the route from 40+ to 2 open, and the last two, CAN9_H and CAN8_T at the CAN termination row (neighbouring pads and a take-every-spot resistor row leave no layer change), were closed by the rip search re-routing the nets in the way: **0 open**. Along the way: the slow lines are assigned to the FPGA balls nearest to where they go, so echo lines leave towards the top edge and CAN lines towards the bottom; the buffers' pull resistors and capacitors stand clear of the strip under J4's pads, where no through via fits; escape vias are placed before the autorouter; a searched track that cuts the +1V8 flood has the pieces joined up again, unless that leaves the rail under its current; and +1V8 to J2 and VCAM's edge beside J2 are drawn copper with the width their currents need. Eleven hole-to-hole errors were fixed by sliding vias along their own tracks. The steps that closed the 8-layer board's last twenty are in `audit.md`. The HDMI card went to eight layers and is routed and released (see `camera-adapters/README.md`).
The compute module is the IMDT IM-SOM-8553 (Qualcomm QCS8550, 8 GB + 128 GB, 37 x 30 mm), whose pin map and carrier footprint are public. It is soldered to its own frame board, `uno_som`, because it has parts on its underside; the frame plugs into the compute board 1.5 mm below, which carries the power stage (three bucks from the battery behind a fuse, an ideal diode and a TVS), one USB Type-C port, the Wi-Fi 6 / Bluetooth module and the flat-cable connector to the AI accelerator. Both boards are routed with every pair inside 0.15 mm. Open: the three unconfirmed connectors, IMDT's word on one supply-sense pad, a module height taken from a 3D model, and the accelerator's carrier and flex, which are not designed. Details are in `compute-board/README.md`. Module figures are IMDT's; nothing is measured.

The boards have no mounting holes. Removing the two screw strips shortened every board from 47.5 to 40 mm (16% less area); the case holds each board by its short edges instead.

A pin-by-pin audit against the manufacturer data sheets, what it fixed and what remains unverified is in `audit.md`. Every pad left open is listed with its reason in `open_pins.csv`.

## Layout of this repository

| Path | Content |
|---|---|
| `tools/` | The design itself, as Python: `capture.py`, `adapters.py`, `compute.py`, `som.py` describe the boards; `gen.py` generates everything else |
| `<board>/kicad/` | Generated KiCad project and top/bottom renders |
| `<board>/*_bom.csv`, `*_nets.csv`, `*_pos.csv` | Generated bill of materials, netlist and pick-and-place file |
| `<board>/*_JLC_BOM.csv`, `*_JLC_CPL.csv` | The same parts as 嘉立创's SMT order takes them; `tools/lcsc.csv` holds the 立创 part numbers and stock |
| `audit.md`, `status.csv`, `open_pins.csv` | Audit report, per-board counts, pads left open with reasons |
| `bom_analysis.md`, `vendors.csv` | Generated BOM analysis and vendor list for the whole stack |
| `tools/prices.csv`, `cost.csv` | Hand-kept distributor prices, with the date and source of each, and the costed BOM generated from them. A quote was never asked for. The Viewer's **BOM and vendors** and **Cost** tabs are the readable versions: every line of every board with its member part, vendor, ordering status and price, searchable, plus the vendor roll-up; the **嘉立创** tab is the order sheet — build, stack-up, vias, order files and the pre-order checklist |
| `capture-board/fpga_pins.csv`, `connectors.csv`, `uno_capture.pdc` | Generated FPGA ball plan, J1-J4 pinouts and Lattice Radiant pin constraints |
| `src/` | Linux drivers: capture-board FPGA over SPI (character device, GPIO, three I2C buses), the ten CAN channels as SocketCAN interfaces, the GMSL2 deserializer and the camera power protector. Compiled and run against models and the FPGA logic, never on hardware; see `src/README.md` |
| `case/` | Enclosure and cooling: OpenSCAD source, STL files for two shells and a heat-sink lid, renders. Modelled only; see `case/README.md` |
| `fab/<board>/` | Exports from the **placement-only** boards: a rehearsal of the fabrication pipeline, with every file named `NOT-FOR-FABRICATION` and a `FAB-NOTICE.txt`, because most of their nets are unconnected |
| `fab/release/<board>/` | What a fabricator gets, written by `make release` only for a routed board that passes every gate in `tools/fab_release.py`: fully routed, no rule-check error, pairs matched, DFM limits met, every planned part on the board, and no FAIL in the signal- and power-integrity audit. Its README states the limits it was checked against and the BOM lines that still block assembly. A board that fails a gate has no directory here: at present all six released boards have one |
| `jialichuang/` | The order sets for 嘉立创, one folder per board: gerbers zip, SMT BOM and placement file, and the 工艺说明, plus `用户手册.md`/`.pdf`; the kept hand-finish and previous-route records sit in marked subfolders |
| `sim/`, `sim_report.md` | Generated pre-layout S-parameters of the GMSL2 channels and the power-over-coax filter, checked against ADI's channel masks |
| `routed/` | Autorouted copies of the boards with their rule-check reports and `status.csv` (`make route`), and their differential pairs length-matched where the router finished them, with `pairs.csv` (`make tune`). `make route` also writes the planes-only `.lay.*` boards and its trial copies beside them; those intermediates are ignored and not tracked. First pass only; see below |
| `rtl/` | FPGA logic: SPI slave, record queue, register block, time counter and every event source — UART, classic CAN, ultrasonic trigger and echo, IMU over SPI, GPIO and frame start — with a self-checking testbench (`make rtl`, 63 checks) and unit testbenches for the CAN receiver and the sensor SPI master (`make rtl-units`). Simulated only |
| `daemon/` | `uno-daemon`: reads the event records and publishes each on its own `unomsg` topic, so consumers subscribe to a sensor rather than parse the wire format. Built and tested against a sibling `unomsg-rs` checkout; see `daemon/README.md` |
| `cosim/` | The Linux driver run against the FPGA logic: `uno_capture.c` compiled unmodified against a user-space stand-in for the kernel (`shim/`), talking to `rtl/` through its SPI pins in the simulator, with models of the EEPROM, an SPI sensor and twelve ultrasonic sensors (`make cosim`, 53 checks) |
| `examples/` | `dual_infer.py`: one network on the GPU with tinygrad and one on the NPU, running together |
| `tests/` | 200 tests: the design passes every check, each check fails on a deliberately broken copy, the tools refuse bad input, no generated or scratch file is tracked, the order packs hold only the current release, and they must be the release's own files |
| `lib/uno.pretty` | The 15 land patterns not in KiCad's libraries; `model.py` gives the source of each |
| `viewer/index.html` | Interactive viewer; opens straight from the file, `make serve` for http://127.0.0.1:8137/viewer/, or the published copy at https://unomove.github.io/unohardware-site/ (a public repo of the built site only, pushed from `make site`). It has a top-level **嘉立创** tab: per board the layer stack, vias, limits and finish to put on the order form, the SMT files, downloads of the order packs and a printable pre-order checklist; its **System** tab carries the kernel-driver table. Its **3D model** view turns every board (KiCad's own 3D model) and both cases (the STL parts, with an explode slider and x-ray walls) and lists each board's ports; it needs `make models` to have run, which writes `viewer/3d/` (not kept in git) |
| `vendor/` | Lattice pinout file used for the FPGA |

Regenerate after any change (needs KiCad 10 installed in `/Applications`):

```
make help      # list every target and what it does
make boards    # KiCad projects, BOMs, netlists, placement files, fabrication files, viewer
make case      # STL files and renders of the case (needs the local uno-scad container image)
make drivers   # Linux modules, against the kernel headers in KDIR
make drivers-docker # the same compile in the uno-kbuild22 image, no host headers needed
sh tools/images.sh   # once: build the local uno-route, uno-scad, uno-rtl and uno-kbuild22 container images
make route     # autoroute the boards into routed/ (Freerouting 1.9.0 in the uno-route image; ROUTE_ROUTER=2.6.0 runs the native build)
make tune      # length-match the differential pairs of the routed boards; results in routed/pairs.csv
make si        # audit impedance, coupling, return path, vias and supply copper of the routed boards: si_report.md
make release   # gate each routed board for fabrication: writes fab/release/<board>/ or says why not
make packs     # run that gate and copy each board's gerbers, SMT BOM and placement file into jialichuang/
make models    # 3D models of the boards and the case for the viewer, into viewer/3d/
make site      # static copy of the viewer, pictures and order packs in _site/, for any web host
make lcsc      # re-read 立创商城's stock into tools/lcsc.csv (needs the network)
make lceda     # import the routed boards into 嘉立创EDA 专业版 and run its rule check (editor running, offline)
make lint      # Python style check
make rtl       # simulate the FPGA logic against its testbench (needs the uno-rtl container image)
make rtl-units # simulate the CAN receiver and the sensor SPI master on their own testbenches
make cosim     # run the unmodified Linux driver against the FPGA logic (uno-kbuild22 and uno-rtl images)
make gmsl-test # run the unmodified camera-card drivers (deserializer, power protector) against models of their chips
make example   # GPU and NPU networks together (AI_PY=python with examples/requirements.txt)
make test      # unit tests of the generator and its checks (pytest)
make check     # lint, boards, tests and the case clash checks in one go
make check-native # lint, boards, tests and the camera-driver tests, without any container
make serve     # local viewer at http://127.0.0.1:8137/viewer/
make deploy    # build the site and push it to the public repository GitHub Pages serves
make clean     # drop the site copy, 3D models, caches and compiled modules
make distclean # also drop fab/release; make release writes it again
```

Two versions of the autorouter can run, and `routed/status.csv` names the one each board was routed with. Freerouting 1.9.0, a jar run in the `uno-route` container, routed all six released boards and is the default for every one of them, so a rerun reproduces the boards that were released. Freerouting 2.6.0 is the project's native command-line build, with no container and no Java, installed by `sh tools/images.sh router <tar.gz>`, which checks its SHA-256 (`tools/images.sh` has the sum and the source); `ROUTE_ROUTER=2.6.0` picks it for one board, and `tools/route.py`'s `ROUTER` table can name it for a trial. 2.6.0 goes on line at its start, to its analytics server and to api.github.com for a newer release. `tools/route.py` always runs it with `--usage_and_diagnostic_data.disable_analytics=true`, the switch its own settings file names, and, since the release check has no switch, with its HTTP pointed at a closed local port: watched with `lsof`, it then opens no connection (two hosts without either, one with the flag alone). It is run without its optimisation stage, which on the capture board ran 37 minutes after two passes without writing a result; a run that writes no session file is a failed run and the previous routed board is kept.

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
| F-07 PCIe Endpoint | **Not met, by decision (13 Nov):** the capture board talks to the processor over SPI with an interrupt, not PCIe. Video no longer passes through it, and SPI leaves the PCIe port the accelerator uses alone. The module has a second 2-lane port (PCIE0), unused: see `compute-board/README.md`, open item 7 |
| F-08 to F-10 | FPGA logic: aggregation, link monitoring, 8 GPIO. Firmware update over the link is not designed; JTAG is on test pads |
| P-01 to P-06 | Architecture claims only. Nothing has been measured. |

Details, open items and sources are in each board's README.
