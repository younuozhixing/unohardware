# Design audit

What was checked, what was found and fixed, and what is still unverified. Generated numbers are in `status.csv`; every pad left open is in `open_pins.csv` with its reason.

## How it was checked

1. **Data sheet extraction.** The pin tables of every IC were pulled from the manufacturer data sheets (TI, ADI, TDK, Bosch, Winbond, Lattice) and the pin maps were written from those tables, not from memory. Parts whose data sheet could not be downloaded are flagged below.
2. **Automated checks in `tools/gen.py`**, run on every generation:
   - every pin named in the design exists as a pad of its footprint;
   - every pad carries a net or a written reason to be open;
   - every net has at least two pins;
   - every IC supply pin sits on a rail inside its data sheet range;
   - FPGA: each ball used once, I/O standard matches bank voltage, MIPI only in the 1.2 V bank, differential pairs on true pairs, CSI clocks on clock-capable pairs, ADC inputs grounded when unused;
   - differential pairs on both mezzanine connectors on neighbouring pins of one row;
   - no footprint overlap, nothing outside the outline except the HDMI sockets;
   - nothing inside the 1.2 mm strips of the short edges that the case grips;
   - parts that face each other across a board-to-board gap fit, using nominal package heights, and capture-board bottom parts stay under 1.2 mm;
   - each adapter and the compute board take their connector nets from the board they mate with, pad for pad by geometry.
3. **KiCad 10 rule check** on all four boards with all severities reported: no violations.
4. **Independent review** by a separate pass that re-read every pin assignment against the data sheets and reported findings with evidence. Its confirmed findings are in the "fixed" list below.

## Boards as they stand

| Board | Size | Layers | Parts | Pads with a net | Nets | Connections to route |
|---|---|---|---|---|---|---|
| Capture | 40 x 34 mm | 8 | 285 | 1318 | 302 | 1018 |
| HDMI adapter | 40 x 24 mm | 4 | 69 | 394 | 90 | 319 |
| GMSL2 adapter | 40 x 18 mm | 4 | 65 | 269 | 76 | 196 |
| Compute | 40 x 34 mm | 8 | 1 | 61 | 36 | 28 |

None is routed. There is no schematic; the nets are the source of truth and are listed per board in `*_nets.csv`.

## Fixed in this audit

| Board | Problem | Why it mattered | Fix |
|---|---|---|---|
| Capture | CAN transceivers could drive the bus dominant while the FPGA was unconfigured | FPGA pins are pulled down weakly during configuration; TXD was then a break on every CAN bus at power-up and reconfiguration | 2.2 k pull-ups on all ten TXD nets and both standby nets |
| Capture | Ultrasonic trigger buffers could fire all sensors during configuration | floating inputs of the 5 V buffers | 100 k pull-downs on all twelve trigger outputs |
| Capture | Ultrasonic echo inputs float when no sensor is connected | unused inputs of a CMOS buffer must not float | 100 k pull-downs on all twelve echo inputs |
| Capture | RS-232 DIN could sit in the space state before configuration | RS-232 line held in break | 10 k pull-ups on UART0-3 TXD |
| Capture | RS-485 receive lines float while the receiver is disabled during transmit | undefined input to the FPGA | 10 k pull-ups on UART4-7 RXD |
| Capture | RS-232 VCC capacitor too small for the stated IEC ESD rating | data sheet asks for 1 µF on the RGT package | 1 µF at each transceiver |
| Capture | Magnetometer reset capacitor in 0201 | Bosch asks for a low-ESR 0603 part because of 400 mA pulses | 0603 |
| Capture | JTAG_EN, SerDes reference and ADC pins unconnected | JTAG port selection undefined, SerDes termination undefined | JTAG_EN pulled high; a 976 Ω resistor per SerDes channel to its return pin, AC coupled to the PLL supply; unused ADC pins grounded |
| Capture | Differential pairs straddled the two rows of J1 and J2 | a pair split across rows is not controlled impedance and routes badly | both connectors re-pinned: pairs on neighbouring pins of one row, ground on each side |
| Capture | GPIO and external-IMU field lines had only an ESD diode | ESD clamping depends on the current-limiting element | 33 Ω series resistors, ESD kept |
| HDMI card | I2C multiplexer ground pin wired to camera 2's bus; camera 3 clock unconnected | bus would be shorted to ground; one port dead | corrected pin map |
| HDMI card | No protection on cable lines, no camera power switching | a shorted cable took down all four cameras | ESD array on every cable line; one 0.5 A switch per camera |
| HDMI card | Card-identity EEPROM could answer at 0x50 like a camera | driver would read the wrong device | ST M24C02 at 0x57, write-protected by default |
| GMSL2 card | Deserializer CAP_VDD under-decoupled | data sheet asks 2 x 100 nF + 10 µF per pin | added |
| GMSL2 card | No input capacitor on the camera supply | 1 µF at IN is required | 1 µF 25 V under the power protector |
| GMSL2 card | LOCK/ERRB wired to the wrong multifunction pin | wrong status signal named | LOCK on pin 13, ERRB on pin 14, a test pad each |
| GMSL2 card | Strap and current-set resistors were placeholders | address, link type and camera current undefined | 402 Ω on XRES; 10 k on CFG0 (address 0x27) and CFG1 (coax, GMSL2, 6 Gbps); 49.9 k current set (0.3 A per camera) |
| HDMI card | Retimer regulator pins shared one capacitor; reset capacitor small | data sheet asks 100 nF at each of pins 12 and 25 and about 200 nF on reset | second 100 nF under each retimer; 220 nF on reset |
| GMSL2 card | Wrong order code (`GTN/V+` does not exist for the 6 Gbps non-F part) | cannot be bought | `GTN/VY+` |
| All regulators | No feed-forward capacitor | TI recommends it for transient response | 120 pF per buck |
| All | Unused pins could silently drift | no record of what is open and why | `open_pins.csv`, enforced by the generator |
| All | No net classes | router could not group PCIe, MIPI, GMSL and power nets | classes written into each project (impedance widths still to be set from a stack-up) |

## Confirmed correct

- **Pin maps**, checked against the data sheets for the exact package used: TCAN1046AV DYY (active-high standby), ESD2CAN24 SC-70, TRSF3232E RGT (not the SOIC numbering), THVD1420 DRL, SN74LV8T245 RKS (direction high, output enable low), TPD8E003 WSON, TPS62823 DLC, TLV755 DQN, TPS2553 WSON, ICM-45686 LGA-14, BMM350 WLCSP-9, BMP581 LGA-10, W25Q128JV WSON 6x5, SN65DPHY440SS RHR (cable side and FPGA side, unused lanes terminated or open as the data sheet asks), TCA9546A TSSOP-16, MAX96724 4 x 2-lane ports and lane order, MAX20087 outputs.
- **Lattice side:** configuration and JTAG pads, every supply ball on the right rail, bank 5 at 1.2 V for MIPI, CSI clocks on clock-capable pairs, no power sequencing required.
- **Analogue values:** feedback dividers give 0.999 V, 1.80 V and 3.32 V; current limits set to about 1.0 A and 0.52 A; RS-232 charge-pump capacitors; 220 nF PCIe transmit coupling; 100 nF plus 49.9 Ω for the GMSL coax link.
- **Logic levels:** 1.8 V FPGA to CAN I/O supply; 3.3 V into the 5 V buffers (threshold 2 V); 5 V echo into the 1.8 V buffers (explicitly supported); every open-drain line has a pull-up.
- **I2C addresses:** 0x57 card, 0x70 multiplexer, 0x50-0x53 cameras, 0x27 deserializer (CFG0 10 k to ground, ADI Table 7), 0x28 power protector (ADDR low, ADI Table 1), 0x14/0x46 sensors. No clashes.
- **Footprints** against the package drawings where available: Texas DYY0014A land pattern, RGT/RKS/RHR/DQD, ICM-45686 and BMM350 land geometry, BMP581 pattern, WSON 6x5, the BGA grid with A1 top left and rows A-T without I, O, Q, S.

## Still unverified

| Item | Why |
|---|---|
| **Routing** | none done. HDI fan-out of the 0.5 mm FPGA is the hard part |
| **FPGA pad size** (0.25 mm assumed) | Lattice's board-layout guide not downloaded |
| **SerDes supply filtering** | one ferrite per rail here; Lattice's hardware checklist reportedly asks for one filter per PLL pin with its capacitance returned to the reference-return pin. Checklist not downloaded |
| **MIPI D-PHY receive resistors** | soft D-PHY generally needs external resistors on the clock and data lines; Lattice's requirement not confirmed |
| **Lattice Radiant pin check** | not run; four receivers in one bank and the PCIe lane order are untested |
| **MAX96724 and MAX20087 exposed pads** | package drawings not downloaded |
| **ST M24C02 and TI TPD4E05U06 pinouts** | data sheets not downloaded; taken from KiCad's symbols |
| **TCXO, crystal, HDMI socket, FFC connector** | generic parts; no footprint or data sheet checked |
| **Part heights** | now checked on every run, but against nominal package heights; only the three sensor heights come from data sheets |
| **Adapter FFC clearance** | the 24 mm HDMI card overlaps the capture board's flat-cable connectors by 1.75 mm; about 1.0 mm remains above a 2.0 mm connector. The connector's real height and its locking flap are not confirmed |
| **Case** | modelled only: not printed or test-fitted. The Micro-HDMI plug opening (11.5 x 8 mm) and the USB-C and cable positions are assumptions |
| **Edge grip** | the boards are held by 0.95 mm of each short edge instead of screws; retention under wheelchair vibration is not analysed |
| **Thermal, signal integrity, EMC** | not analysed at all |
| **Compute board** | blocked on the module pad map; only the outline and mezzanine are designed |

## Correction to an earlier version of this report

The first version of this file listed three GMSL2 fixes (CAP_VDD decoupling, the camera-supply input capacitor and the LOCK pin) as done when they had not yet been applied to the design. They are applied now and the table above describes the design as it is.

## Product-level validation, 12 Nov

Independent checks beyond the generator: a separate parser of the saved board files, the OpenSCAD clash check, a driver build, and the ADI data sheets for the MAX96724 and MAX20087.

**Passed**

- All three mezzanine pairs mate pad for pad: 60 of 60 pads, worst offset 0.185 mm, no net mismatch.
- Case clash check is empty; the committed STL files hold the same triangles as a fresh render.
- Both kernel modules build with `W=1` and sparse against 6.8 and 5.15 arm64 headers, with no warnings.
- GMSL2 card against the data sheets: I2C addresses do not clash, CFG0/CFG1 straps, 4 x 2-lane pin map, XRES, PWDNB, MAX20087 pins and 49.9 k current set (0.3 A).
- J2 supply pins carry the GMSL2 card: at most 395 mA on the two 1.8 V pins (0.6 A) and about 170 mA on 5 V.

**Fixed in the generator**

| Finding | Fix |
|---|---|
| Thermal pad had no compression: 0.5 mm pad in a 0.5 mm gap, and an air gap with a 2.75 mm module | 0.75 mm pad pressed to 0.5 to 0.55 mm; compression is now checked (20 to 45%) |
| Planned compute-board parts had no height check; a standard 3.2 mm USB-C receptacle leaves 0.25 mm over the capture board's parts | every planned area has a height limit, checked against the capture board; USB-C must be a mid-mount type of 3.1 mm or less |
| Every run rewrote the board and footprint files with new identifiers | identifier generator is seeded; only four PNG renders still differ between runs |

**Fixed in the second pass**

| Finding | Fix |
|---|---|
| Lid screws 0.7 mm from the end face and 0.35 mm from the cavity | M1.6 screws in 3.4 mm end walls: 1.05 mm of plastic each side, head inside the lid edge; checked by the generator. The case is 0.8 mm longer |
| Adapter card held by a 2.4 mm pillar | sockets moved 0.55 mm apart: 3.5 mm pillar, 3.4 mm lips |
| 3.8 V rail over budget at peak (23.7 W of 22.8 W) | 5 V now comes from the battery through its own 3 A buck; the main buck carries about 14 W |
| Fan and fins were sized by area alone | `tools/cooling.py` models the fan's operating point: the recessed fan is throttled to about 1.4 CFM. 22 fins of 0.6 mm give 2.3 K/W instead of 3.3 K/W at the same 10 mm height, with a named fan (Sunon MF30060V1); the generator checks the result |
| No budget for what the adapter cards draw through J2 | each card states its load per rail; checked against the pins at 0.3 A with 25% margin |
| I2C addresses only in prose | each card lists its bus-0 devices and addresses; checked for clashes and against the driver's constants |
| Fan, screws, thermal pad and flat cables on no BOM | mechanical parts list in `bom_analysis.md` |
| Side vents sat 12.2 to 17.4 mm, mostly beside the compute board, not the gap | slots are now 11.6 to 15.2 mm, inside the 11.4 to 15.4 mm gap |
| Impedance classes had default widths | starting widths from an assumed outer-layer build (IPC-2141 estimate); the fabricator's stack-up must replace them |
| No pin constraints for the FPGA | `capture-board/uno_capture.pdc` is generated from the pin plan; not yet run through Radiant |
| Nothing tied the driver's channel counts to the board | GPIO and I2C bus counts in `uno_capture.h` are checked against the nets |
| GMSL2 card had no coax connector | four Hirose U.FL receptacles for pigtails; card is 40 x 24 mm like the HDMI card |
| PoC inductors were placeholders | ADI circuit M-2L-300-01: 650 nH then 47 µH with 1.5 k, per port |
| Camera current limit (300 mA +8%) could exceed the 300 mA filter | 45.3 k sets 272 mA, 294 mA at most; checked by the generator |
| GMSL2 card did not fit the case | four low-profile coax receptacles replace the 12 mm header; one case, 47.3 x 37.7 x 31.9 mm, passes the clash check with either card |
| No signal-integrity evidence | `tools/sim.py` models the GMSL2 channel and the PoC filter and checks them against ADI's masks; results in `sim_report.md` |
| No fabrication output | `make boards` writes gerbers, drill, ODB++, STEP and IPC-2581 to `fab/` |
| Build was tied to one machine's paths | `KICAD_CLI` and `KICAD_FOOTPRINTS` override the macOS defaults |
| Board stack-up was not in the files | solved from the board thickness and written into each board's `setup` block |

**Tests and validation, third pass**

| What | Result |
|---|---|
| `make test` | 34 tests pass. Every generator check is run on the design (must pass) and on a broken copy (must fail): USB-C height, thermal pad, I2C addresses, J2 current, PoC current, supply voltage, single-pin nets, driver counts, stack-up, impedance, ADI masks, cooling, case sizes |
| Case clash checks | both cases, each with both adapter cards: four empty intersections |
| Autorouting (`make route`) | compute 28 of 28, GMSL2 218 of 220, HDMI 301 of 319, all three with a clean rule check; capture 778 of 1018 with 6 edge-clearance errors (two router passes, 31 minutes) |
| A test found a defect | the plinth height was written as 10.799999999999999; fixed in the generator |

**Fourth pass: FPGA logic, twelve cameras, GPU with NPU**

| What | Result |
|---|---|
| FPGA logic (`rtl/`) | register block, time counter, UART, GPIO, frame-start and ultrasonic events; constants generated from the driver header; 31 testbench checks pass in Icarus Verilog. No PCIe endpoint, DMA, CAN-FD, IMU or CSI-2 receivers |
| 12-camera card | `uno_adp_gmsl12` placed and passing every check, in the same case; driver constants extended; not routed, merged-output driver mode not written |
| GPU with NPU | `examples/dual_infer.py` runs a tinygrad network and an ONNX Runtime network together and checks both against numpy; validated on a Mac (Metal and CPU), not on the Adreno GPU or Hexagon NPU |
| Processor | kept; a supervisor with watchdog is added to the planned parts. The faster C8750 module has one PCIe port, which cannot carry twelve cameras and the accelerator |
| Frame sync | the FPGA logic now generates the cameras' frame-sync pulse and records its exact time (register 0x038); the testbench found and fixed a UART receiver that reported one line break as two errors. 34 testbench checks |
| Frame hand-off | `examples/frame_ring.py`: frames written once into shared memory and read as views by both networks |
| `make test` | 39 tests pass |

**Fifth pass: cameras straight to the processor**

| What | Result |
|---|---|
| Camera path | ports 0 to 2 pass J2 to J1 untouched and reach the processor's camera inputs; the FPGA keeps port 3, the sensors and frame sync |
| J1 | re-pinned: one PCIe lane, three camera ports, JTAG on test pads; six fewer parts and 24 fewer connections on the capture board |
| GMSL2 cards | both merge their cameras onto direct ports only |
| Checks | 42 tests, design checks and case clash checks pass; routed copies of the capture, compute and GMSL2 boards redone |

**Sixth pass: SPI link and the faster processor**

| What | Result |
|---|---|
| Capture link | PCIe removed. SPI with an interrupt carries the sensors; all four camera ports pass straight to the processor. URS F-07 (PCIe Endpoint) is no longer met, by decision |
| FPGA logic | SPI slave and a record queue in front of the register block; 36 testbench checks through the SPI pins |
| Driver | `uno_capture` rewritten for SPI; compiles clean on 5.15 and 6.8; never run |
| Processor | Thundercomm C8750 (8 Oryon cores up to 4.32 GHz). Its pad compatibility, camera inputs and NPU figure are unconfirmed, so the design claims 214 TOPS (accelerator only) |
| Capture board | 277 parts and 986 connections (was 285 and 1018); the SerDes and camera bank of the FPGA are unused |
| Checks | 43 tests, design checks, simulation and case clash checks pass |

**Accelerator bay: the 8 mm assumption was wrong**

Axelera's data sheet gives the bare card 7.2 mm and 10 W to remove, and the card with its own fan cooler 25.8 mm. The 8 mm bay fits neither. Options:

| Option | Case with the card | What it needs |
|---|---|---|
| A. Vendor's fan-cooled card in a taller bay | about 90 x 38 x 65 mm | only a taller plinth; the cooling is the vendor's, already rated for the card |
| B. Bare card under a finned, fan-cooled door of our own | about 90 x 38 x 55 mm | a second heat sink and fan designed and proven by us |
| C. Bare card beside the module on a wider compute board, under one larger lid | about 90 x 62 x 32 mm | a wider case and compute board; no plinth, no flex, card fitted before the lid |

Option A was chosen (13 Nov). The AI case is now 90.5 x 37.7 x 65.2 mm with a 31 mm bay for the vendor's fan-cooled card, exhaust slots in the plinth walls, a grille door, and grooves for a two-tail PCIe flex (one lane). It passes the clash check with all three adapter cards. The carrier board and the flex are still to be designed.

**Seventh pass: functions hardened**

| What | Result |
|---|---|
| PoC filter check | now ADI's real requirement: the channel with the filter attached stays inside the loss and return-loss masks (0.70 dB of loss margin). The earlier "note" compared it with a recommendation |
| Driver | rejects impossible queue levels, empty or damaged records and endless fetch loops; counts them in sysfs |
| FPGA logic | aborted writes, read-only and unmapped addresses tested; 40 testbench checks |
| Python tools | cooling model, frame ring, fabrication export and router refuse bad input with a clear error |
| Routing | compute 28 of 28, GMSL2 202 of 202, HDMI 301 of 319, capture 756 of 986 (copper_edge_clearance 6) |
| `make test` | 47 tests pass |

**Eighth pass: both GMSL2 cards simulated, pairs length-matched, 3D viewer**

| What | Result |
|---|---|
| GMSL2 simulation | now covers both cards: the 4 channels of ADP-G and the 12 of ADP-G12 (through U1, U2, U3), each from its own receptacle to its deserializer pin. All 16 are inside ADI's loss and return-loss masks, with and without the PoC filter |
| Differential pairs (`make tune`, `tools/tune_pairs.py`) | where the two sides of a pair differ by more than 0.15 mm, triangular teeth are added to the shorter side, each tooth tested against the tracks, vias and pads around it; a pair is kept only if KiCad's rule check reports nothing new and nothing came unconnected. 27 pairs tuned (GMSL2 card 5, HDMI card 14, capture board 8); with the pairs the router had already matched, 30 of 39 routed pairs are inside 0.15 mm |
| Pairs not matched | 9 on the HDMI card: 8 have a side the router did not finish, and `CSI3_D1` was routed on two paths 11.9 mm apart, which needs rerouting, not a meander. `routed/pairs.csv` lists every pair |
| What tuning does not do | it equalises length only. Several tuned pairs were routed far apart (up to 8.8 mm of difference made up with teeth), so they are matched but not coupled; impedance is not controlled. A layout engineer's pass is still needed before fabrication |
| Viewer, 3D | every board as KiCad's own 3D model and both cases from their STL parts, rotated in the browser with no library and no server; ports listed per board with what they carry. Parts without a KiCad 3D model are drawn as boxes of their footprint and height, and say so |
| Ports | the design has no Ethernet or EtherCAT port; a test now asserts that no such net exists, because the viewer states it |
| `make test` | 56 tests pass |

**Ninth pass: every port to the outside, four USB-C on the compute board**

| What | Result |
|---|---|
| Case openings | generated from the boards (`case.wall_ports`): HDMI plug openings at both ends, coax pigtails on the long walls (so both adapter cards fit), the camera-supply lead, four USB-C shells between the compute and capture boards, the 24 V input and two antenna pigtails. A check stops openings that overlap, cut into the floor rim, cover a flat-cable slot, or clash with the lips; the lips are cut where an opening passes them, and the side vents move into the stretches no opening uses |
| USB-C | four on the compute board, as on a laptop: three full function and one data-only. Where they can sit is set by the 4.0 mm gap: the capture board's parts leave exactly the 2.6 mm a mid-mount receptacle sinks only along the edges, and a depth map of the gap found the positions. The plan is checked against itself and against the mezzanine plug (`case.check_plan`) |
| Camera power | does not cross J2: twelve cameras at 0.3 A is 3.6 A, too much for its 0.3 A pins. It comes in on the card's own two-wire lead, and its opening is generated from the card's solder pad |
| Still model-level | openings are assumptions of plug size, and the compute board's ports are planned areas, not footprints |

**Still open**

| Item | Why it cannot be closed here |
|---|---|
| Routing, impedance, gerbers | the boards are autorouted first passes: the capture board has 230 connections and the HDMI card 18 still open, the 12-camera card is not routed, and no pair's impedance or coupling has been checked by a layout engineer |
| Compute board | module pad map is under NDA; power stage, Wi-Fi and USB-C parts are not chosen |
| GMSL2 card | U.FL contact current for power over coax is not rated by Hirose; the PoC filter is ADI's recommended circuit but must be verified on the real channel |
| FPGA logic | passes its testbench in simulation (40 checks); not synthesised for the device, not run on hardware |
| URS P-01 to P-06, thermal, EMC, vibration | need hardware |
