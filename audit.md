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
| Capture | 40 x 34 mm | 8 | 277 | 1298 | 275 | 1025 |
| HDMI adapter | 40 x 24 mm | 4 | 76 | 432 | 94 | 353 |
| GMSL2 adapter | 40 x 24 mm | 4 | 77 | 295 | 80 | 222 |
| 12-camera GMSL2 adapter | 40 x 24 mm | 4 | 197 | 647 | 147 | 515 |
| Compute | 40 x 34 mm | 8 | 1 | 81 | 38 | 46 |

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
| **Per-camera frame starts** | the FPGA logic has a 12-bit `frame_start` input, but the board brings out only one shared `CAM_FSYNC_INT` (J2 pin 50). Twelve independent frame-start lines need a pin from each deserializer on the adapter card, and J2 has no pins left for them. Until that is designed, the frame-start event source can only see the shared line |
| **Link training / Radiant timing** | the pin constraints are generated for the ports the logic has; 64 board pins (CAN, RS-485 enables, ultrasonic triggers, the IMU ports, the status LED) still have no RTL port and are written as comments in the `.pdc`. No timing constraints at all |
| **SPI at the top of its range** | the slave samples SCLK with the 25 MHz clock and MISO is now launched on the detected rising edge, so 5 MHz is safe; the ratio has not been measured on silicon |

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

**Eleventh pass: hardening, and the bugs it found**

| What | Result |
|---|---|
| Part classes had three owners | the BOM, the case and the viewer each kept their own list of part keys, so every new part needed three edits and the ones that were missed fell through silently. The HDMI card's new 3.3 uH inductor was counted as an IC in `bom_analysis.md`, and the adapter plug `DF40_P` was drawn as an IC in the 3D clash model. `model.part_class()` now derives the class from each part's footprint library, once, and a test asserts every placed part lands in exactly one BOM category |
| Side elevation was stale | the viewer's stack view still carried the 60-pin mezzanine sizes as literals (J1 15.6 mm wide, J2 4.8 mm) after both became 80-pin. It now measures the placed connectors with the same `stack_box` the case uses, so the drawing cannot disagree with the boards; a test compares every row against the board |
| The FPGA clock | `rtl/` was written for 100 MHz — `NS_PER_TICK = 10` and 868 clocks per UART bit — but the capture board's only oscillator is the 25 MHz TCXO on ball G1 and there is no PLL. On real hardware every timestamp would have run 4x fast and every UART byte would have decoded as garbage. `uno_core` now derives the tick and the divisor from `CLK_HZ = 25 MHz`, both overrides used only by the testbench, and `UNO_SPI_MAX_HZ` drops to 5 MHz |
| SPI read-back margin | MISO was updated 2-3 clocks after the detected falling edge, which is *after* the host samples at the next rising edge once SCLK is faster than about clk/8 — the advertised limit was clk/5. MISO is now driven combinationally from a shift register that moves on the rising edge, and the testbench runs at clk/6, faster than the 25 MHz board can ever ask for |
| A lost record on an aborted read | the queue head was popped on the *first* byte of a record, so a transfer that timed out or lost chip select destroyed the record and did not count it as dropped. It now pops on the last byte of the record, and a testbench check aborts mid-record and reads it whole afterwards |
| Status pins were unsynchronised | `sens_fault_n`, `adp_prsnt_n` and both I2C pin reads went straight into the register block. The driver reads the status once at probe to decide whether to enumerate a card, and hot-plug is exactly when that pin moves. All four now cross through two flops. `IRQ_FAULT`, documented and enabled by the driver, was never generated; a change of any status bit now sets it |
| Reset | `rst` was used as a synchronous reset at every flop with no synchroniser. The top level now holds reset through a 256-clock power-on count and releases it through a two-flop synchroniser, and drives the pads: GPIO and both I2C buses are `inout` at the top, with the tristate there rather than assumed elsewhere |
| Pin constraints | the `.pdc` named ports after board nets (`uart0_rxd`), which are not ports of `uno_top` at all, so no location would have bound. It now names the real ports, and writes a comment for each of the 64 pins the logic has no port for yet (CAN, RS-485 enables, ultrasonic triggers, the IMU ports, the status LED). A test asserts every `get_ports` name is a port the top level declares |
| The driver claimed transmit | `write()` returned success and programmed registers the FPGA ignores, so an 80-byte record vanished with no error. It now returns `-EOPNOTSUPP`, `poll()` no longer reports write-ready, and the header says so |
| Teardown order | `disable_irq()` ran after the I2C devices were unregistered and before the record queue was freed, leaving a window for the interrupt thread to run against a device being torn down. It now runs first |
| Unbind left a reader asleep on freed memory | `misc_deregister()` does not wait for open file descriptors and `disable_irq()` stops the only caller of `wake_up_interruptible()`, so a thread blocked in `read()` (an idle `uno_dump`) stayed asleep on a wait queue inside the devm-managed struct and then ran against it after devres released it. Teardown now sets a `gone` flag, wakes every reader, and frees the queue only once the last file is released; `read()` returns `-ENODEV` and `poll()` returns `EPOLLHUP` |
| Interrupt storm on a level-low line | `uno_irq` returned `IRQ_NONE` when the status read was zero — which is also what a failed SPI transfer looks like — so a stuck or not-yet-ready `HOST_IRQ_N` re-entered the threaded handler immediately and pinned a CPU. Reads now report failure separately, and three empty entries in a row mask the line and log it |
| `read()` could return EOF spuriously | two readers on the same file description could both pass the wait; the second then drained an empty queue and returned 0, which `uno_dump` takes as end of file. The wait and the dequeue are now one loop |
| Frame sync was unreachable | `UNO_REG_FSYNC_PERIOD` was implemented in the RTL and tested, but no line of the driver ever wrote it, so `CAM_FSYNC` never pulsed and no frame-sync record could exist — the driver's own stated purpose. A `fsync_period_ns` sysfs attribute now sets it |
| Hot-plug did nothing | the adapter card was scanned once at probe; the FPGA raises `IRQ_FAULT` when it changes, but the driver only logged it. A work item now removes the old card's clients and rescans, cancelled in teardown before the adapters are deleted |
| MAX96724 setup ignored almost every error | only two of nineteen `regmap` writes had their result checked, so a chip that NAKed one register would probe cleanly and then fail at stream time with `-ENOLINK` and no cause. Every write is checked now, and a CSI rate that is not a multiple of 100 Mbps (the register's unit) is rejected instead of truncated |
| Records could carry an out-of-range channel | only `source` and `len` were validated, so a record with channel 200 reached user space where a per-channel array would overrun. Channel bounds are now checked per source |
| Spurious fault interrupt at boot | the RTL's status watch started before its synchronisers had filled, so the first status always looked like a change. It now settles first |
| Documentation contradicted the code | `src/README.md` still described a PCIe driver, a `write()` that sends, one deserializer address, and a 20 MHz device tree; all now match the code |
| `make test` / `make rtl` | 63 tests pass; 49 testbench checks pass at clk/6 |

**Tenth pass: every sensor class takes its power from its own connector**

| What | Result |
|---|---|
| Why the mezzanines changed | camera power used to arrive on a soldered two-wire lead through an opening in the case. Twelve GMSL2 cameras at the protector's 294 mA worst case draw 3.53 A at 12 V; a DF40 contact carries 0.3 A, so a connector-fed rail needs 16 supply contacts plus four returns, and the project's 25% margin only makes it stricter. Both 60-pin mezzanines had no contacts left, so J1 and J2 became 80-pin DF40 of the same family and pin pitch, at the same 4.0 and 3.0 mm stack heights: the case, its gaps and its 47.3 x 37.7 x 31.9 mm envelope are unchanged. J1 moved 2 mm right to clear the strip the case grips, and the FPGA decoupling that sat under it moved to the areas still free |
| VCAM path | one 12 V rail, made on the compute board (a protected 24 V to 12 V 4 A buck, planned area), across 16 pins of J1, through the capture board untouched, out on 16 pins of J2 and into each adapter card's own plug. The capture board neither switches nor fuses it. The generator checks the pin budget on both connectors and refuses a card that draws more than its pins carry (`check_adapter` now budgets VCAM like 5 V, 3.3 V and 1.8 V) |
| HDMI card | its four TI TPS2553 port switches are 6.5 V parts, so they can no longer sit on VCAM. The card makes its own 5 V rail with a TI TPS563200 (17 V in, 3 A, 3.3 uH, 22 uF out, 554k feedback) and feeds the switches from `+5V_CAM`; 2.1 A at 5 V from 0.95 A at 12 V. The generator checks the buck's input range against VCAM |
| Other sensors | ultrasonic triggers and echoes, the external IMU on J3 and the GPIO buffers already take +5V_SENS through J4 and J3 (16 pins, behind one TPS2553 at 24.9 k, about 1.0 A). CAN-FD, RS-232 and RS-485 carry no sensor power by design: the devices on those buses are self-powered, and each transceiver runs from the capture board's own rails (CAN 5 V and 1.8 V I/O, RS-232 and RS-485 3.3 V). A check now fails the build if J3 or J4 ever loses its sensor supply pin or ground return |
| Case | the wall-opening branch that cut a slot for the camera-supply lead is gone, so no case variant depends on which card is fitted. Renders and both STL sets regenerated |
| Solder pads | the 2.0 mm VCAM and ground pads on every card became 1.0 mm probe pads: nothing is soldered to them now |
| `make test` | 57 tests pass, including the 80-pin row length, the VCAM contact budget on both mezzanines, and a test that no card has a supply lead pad and that the HDMI switches run from the local rail |

**Ninth pass: every port to the outside, four USB-C on the compute board**

| What | Result |
|---|---|
| Case openings | generated from the boards (`case.wall_ports`): HDMI plug openings at both ends, coax pigtails on the long walls (so both adapter cards fit), four USB-C shells between the compute and capture boards, the 24 V input and two antenna pigtails. A check stops openings that overlap, cut into the floor rim, cover a flat-cable slot, or clash with the lips; the lips are cut where an opening passes them, and the side vents move into the stretches no opening uses |
| USB-C | four on the compute board, as on a laptop: three full function and one data-only. Where they can sit is set by the 4.0 mm gap: the capture board's parts leave exactly the 2.6 mm a mid-mount receptacle sinks only along the edges, and a depth map of the gap found the positions. The plan is checked against itself and against the mezzanine plug (`case.check_plan`) |
| Still model-level | openings are assumptions of plug size, and the compute board's ports are planned areas, not footprints |

**Twelfth pass: every sensor's data reaches user space**

| What | Result |
|---|---|
| Ultrasonic sensors could never be read | the FPGA captured echo widths, but nothing ever pulsed TRIG, so no echo could arrive and twelve channels never produced a record. `uno_core` now has a trigger generator: a burst every `UNO_REG_US_PERIOD` ns, `UNO_REG_US_WIDTH` wide, on the channels `UNO_REG_US_MASK` enables, all twelve running from one timer. Exposed as `us_period_ns`, `us_width_ns` and `us_mask`; the testbench checks the burst goes to exactly the enabled channels at exactly the programmed width |
| CAN had no receiver | ten transceivers were wired to FPGA pins with no logic behind them, so `UNO_SRC_CAN` never occurred. `rtl/uno_can_rx.v` is a classic CAN 2.0A/2.0B receiver per channel: 11 recessive bits of idle, hard sync on SOF, resync on later edges, sample at 3/4 bit, bit de-stuffing, CRC-15 and ACK in the slot. It rejects FD frames, stuff and CRC errors with one error pulse, and returns to idle on 11 recessive bits. `can_bit_hz` derives the divisor from the board's 25 MHz; `can_mask` enables the channels |
| IMU, magnetometer and barometer were pins only | the on-board ICM-45686 sat on SPI pins and the BMM350/BMP581 on an I2C bus the logic did not have. `rtl/uno_sensor_spi.v` is an SPI master for both IMU ports (on-board and J3): one register-programmed transfer, a repeating read for a sensor stream, received bytes queued as `UNO_SRC_IMU`. The third bit-banged I2C bus (`i2c2`, bus 2) reaches the magnetometer and barometer at their board addresses, and the driver creates both devices there |
| Records could only carry one byte | the pending-event path stored a single byte, so CAN's identifier and payload had nowhere to go. It now carries eight bytes plus a 29-bit id; CAN's extended-id flag is `UNO_FLAG_CAN_EXT` and a frame's payload is its data field |
| An event could be built from another source's bytes | the record payload was a continuous assign on the arbiter's `pick`, which the same `always` block assigned with a blocking assignment: the payload came from whichever source `pick` held *before* the increment, so a UART byte could be emitted with the previous UART channel's data. The payload is now selected procedurally where it is used; the testbench's channel-and-data check caught it |
| One sensor, thread per sample | the daemon (`daemon/`) turns every record into a message on its own unomsg topic, so a consumer subscribes to `uno.imu.0` or `uno.can.9` and never sees the wire format, and can start the trigger and CAN generators itself (`--us-period-ns`, `--can-bit-hz`). The record's event time travels in the payload because the middleware timestamps arrival on the host, and the two clocks have different epochs |
| Pin constraints | the `.pdc` had 64 unbound pins; CAN, the twelve triggers, both IMU ports and the sensor I2C bus are now placed, leaving 22 that the logic genuinely does not use (UART transmit, RS-485 enables, the status LED, interrupt lines). A test fails if any documented record source has no pin or no register to start it |
| `make test` / `make rtl` | 66 tests pass; 63 testbench checks pass; the kernel modules build against 5.15; the daemon's 15 tests pass |

**Thirteenth pass: the driver run against the logic, and a gate before fabrication**

| What | Result |
|---|---|
| The driver had only ever been compiled | `make cosim` compiles `src/kernel/uno_capture.c` unmodified against a user-space stand-in for the kernel interfaces it uses (`cosim/shim`) and runs it against `rtl/uno_top.v` at its real parameters (25 MHz, 115200 baud, 256-record queue) in the simulator. Every SPI transfer goes through the FPGA's pins. Around the FPGA are models of what the board carries: an identity EEPROM on camera bus 0, an SPI sensor on the IMU port, and twelve ultrasonic sensors that answer a trigger with 58 us of echo per centimetre. 53 checks: probe, the I2C scan (bit-banged by the driver through the FPGA, it finds the EEPROM), open and the single-reader rule, blocking and non-blocking reads, the interrupt, GPIO, every sysfs attribute, UART, ultrasonic distances, standard and extended CAN frames, IMU reads and the automatic poll, frame sync, hot-plug, and unbind |
| `sensor_spi` always failed | the wait for the transfer set `-EBUSY` on its first look (a transfer is always busy on the first look) and never cleared it, so every transfer that worked reported an error. Found by the first co-simulation run; compiling, sparse and the RTL testbench could not have shown it. The result is now decided by the last look |
| A record could carry a channel its source does not have | the kernel's range check let UART share CAN's ten channels and let an ultrasonic record carry the frame-sync channel 255. The daemon refused both; the driver now does too |
| The records reach user space intact | the co-simulation writes the records exactly as `read()` returned them; `uno-daemon` then publishes all of them on their topics (31 records, six sources, none rejected) and `uno_dump` prints them: `ultrasonic0 id 0xe290` is 58 000 ns for the sensor at 1 cm, `can9 id 0x1abcdef flags 0x1` with its eight bytes |
| Orderable-looking files from unrouted boards | `fab/<board>/` was exported from the placement-only boards, whose nets are mostly unconnected, under ordinary names. Every file and directory there now carries `NOT-FOR-FABRICATION` in its name, with a notice beside it |
| No gate before fabrication | `make release` (`tools/fab_release.py`) writes `fab/release/<board>/` only for a routed board with no unconnected net, no rule-check error, every pair matched or waived, annular ring, drill, paste and edge limits met, and every planned part on the board. Otherwise it says why and removes any earlier release. Its limits are stated as assumed fabricator capability, to be confirmed. The first run refused the compute board: it routes cleanly, but its module, power stage and USB-C ports are planned, not placed. Each DFM check is tested by tightening its limit until it fires |
| Router defects | the router kept vias off the board edge but not tracks (0.18 mm where the rule is 0.25), and necked one pair 0.012 mm under clearance. It is now given a track keep-out along the edges and corners and, on the 4-layer cards, 0.015 mm more clearance than the rule. The 12-camera card was not in the router's list at all |
| Routing after those fixes | every routed board is free of rule-check errors. Four still have connections open: capture 188 (was 212, with 6 edge errors), 12-camera card 138 (first time routed), HDMI 25 (was 19). Extra router clearance was tried on the 4-layer cards and made them worse (9 and 38 open), so it is off |
| **The GMSL2 card is routed and released** | the autorouter leaves four connections open on this card, all camera-PoC nets where it boxes a pad in with the same net's own copper; its optimisation pass and more passes close none of them. `tools/route.py` now closes them after the router: `find_jumper()` searches the routed board for a two-via jumper on the bottom layer that clears every other net on every layer, stays out of every pad (no via-in-pad), keeps a drill's width from other vias and stays on the board; `stitch_planes()` does the same with a single via for a ground pad. Nothing is a stored coordinate. A first version did store coordinates, and the moment the footprints were corrected (below) the stored paths shorted to tracks that had moved; that is why it is a search, why the links are kept only if the rule check is no worse with them, and why each rule has a test that makes it refuse. The card also needs 0.005 mm of extra clearance in the router's copy (`BOARD_MARGIN`), without which one coax track is laid tight around a ground pad. With that, `make route` gives 0 unconnected nets and 0 rule violations, `make tune` matches its three CSI-2 pairs, and **`make release` writes `fab/release/uno_adp_gmsl/` with the BOM complete** — the first board to pass the gate |
| Kernel builds | both modules compile with `W=1` against 5.15 and 6.8, and sparse with endian checking reports nothing. They have not been loaded: no kernel here matches |
| Whole sweep | `make check` now also runs the unit benches and the co-simulation and exits 0: 81 tests, 63 + 54 + 42 RTL checks, 53 driver checks, 18 channel simulations inside ADI's masks, six empty case intersections. The daemon's 15 tests and the GPU/NPU example pass |
| What the BOM costs | `tools/cost.py` prices every fitted BOM line from `tools/prices.csv`: distributor numbers looked up on 2026-11-15 at the break nearest 100, with the source and date on each row. 127 of 127 fitted lines carry a price, and a test fails if a new part reaches a board without one. One line (the Cenker inductor) has no distributor price and is marked as an estimate. Passives are priced by value and size, not maker; an IC never inherits another IC's price. Result: $224.27 capture, $135.61 twelve-camera card, $361.28 for a twelve-camera system, electronics only |

**Still open**

| Item | Why it cannot be closed here |
|---|---|
| Routing, impedance, gerbers | three boards are still short of fabricable: the capture board leaves 126 connections open (235 before the fanout step, below; a 3-pass route with 102 dogbone vias took 4 hours on a loaded machine); the 12-camera card leaves 98 open (102 this morning) and one pair unmatched; the HDMI card leaves 15 open (39 after its re-route) and nine pairs unmatched. The GMSL2 and compute boards route clean. An automated impedance, coupling, return-path, via and supply-copper audit is in `si_report.md` (`make si`); on 24 Nov it found 186 FAIL / 1218 WARN across the six routed boards and none has been fixed. It is an estimate from geometry, not a field solve, and no layout engineer has reviewed the boards; no board has been built or measured |
| **A dogbone alone cannot escape every ball of a 0.5 mm array** | after the fanout the capture board still leaves 63 FPGA balls open, 41 of them with no fanout via at all. Two neighbouring balls share each diagonal gap, so the greedy assignment serves about half the array (102 vias for 196 interior balls). Lattice's own 256-ball example is a **6-layer** board on 0.10 mm trace/space, where a 0.10 mm track squeezes down the 0.20 mm channel between two balls and needs no via; this board's 0.09 mm track at 0.075 mm clearance needs 0.24 mm and cannot, so the interior balls depend on the half of the gaps the dogbones win. Closing the rest needs one of: via-in-pad with filled and planarised laser vias (a fabricator process, not a board change), or 0.10/0.10 rules with a wider channel budget, or a 6-layer stack-up for the FPGA region. That is a decision about the fabricator, so it is left open rather than assumed |
| **The FPGA's fine-pitch array needed a fanout the generator never drew (16 Nov)** | 163 of the capture board's 235 open connections were balls of the 256-ball FPGA, nearly all of them *interior* balls. The cause is geometry, not the router: at 0.5 mm pitch with 0.30 mm lands the channel between two balls is 0.20 mm, and 0.09 mm track plus 0.075 mm clearance on each side needs 0.24 mm, so no track reaches an interior ball from the surface; the diagonal gap between four balls is the only way out. Lattice's own technical note breaks out this exact part — `LFCPNX-100-ASG256`, 0.50 mm pitch, 256-ball FOWLP — with a dogbone fanout of **0.20 mm vias on a 0.10 mm drill and 0.10 mm traces** (FPGA-TN-02024-5.3 §4.6.1 and Tables 3.1/3.2). `tools/route.py` now has a `fanout()` step that puts a via in the diagonal gap beside every interior ball before the router runs: **102 vias on the capture board, rule check clean, 235 open connections down to 140 in one route and to 126 after the post-router passes**. Two bugs in the search had to go first, and the order matters: it modelled the array's round lands as squares, which under-stated the diagonal gap by 0.06 mm and rejected every ball (that was the real blocker — with circles and a 0.25 mm via the same search places 100 of the 102); and it let two neighbouring balls claim the same gap. The 8-layer minimum via is also now 0.20 mm (annular 0.05 mm, what Lattice uses for this package and what the release gate requires), which adds the last two |
| **The post-router search could not see a keepout, and a rule check that misses the board's rules is worthless (16 Nov)** | three separate reasons the "close what the router left" step did nothing on the cards. (1) It never looked at rule areas at all, so every stitch via it placed on the HDMI card landed inside a connector's keepout (`items_not_allowed`) and the guard then threw away the whole batch. The keepouts are now part of the search — including the ones a footprint carries, which are not in `board.Zones()` and were the last one to bite. (2) Beside a 0201 decoupling cap the cards' 0.45 mm via has no spot within 4 mm; the rules' 0.30 mm minimum (0.2 mm drill, 0.05 mm ring) fits on the first try, and the stitch now tries it second. (3) It tested a via's copper against clearance but never its drill against `m_HoleClearance`, so the one stitch it made broke `hole_clearance`. HDMI: 39 open after the re-route → 17 → **15**, rule check clean. Along the way: a `kicad-cli pcb drc` run on a copy with no `.kicad_pro` beside it silently uses KiCad's default rules and reports hundreds of violations on a clean board (proved: same file, 0 violations with the project file, 499 without), so only in-place checks count |
| **The release gate's limits were compared without a tolerance (16 Nov)** | `(0.30 - 0.20) / 2` is 0.04999999999999999 in floating point, so a via drawn exactly at the 0.050 mm annular minimum read as under it and the gate refused a correctly designed board. Every limit comparison in `tools/fab_release.py` now allows one nanometre, far below anything a fabricator or plotter resolves |
| **Stitch vias had no room for two separate reasons** | beside the cards' 0201 decoupling caps the 0.45 mm class via finds no spot within 4 mm, so GND pads stayed open on the 12-camera card; with the rules' 0.30 mm minimum (0.2 mm drill, 0.05 mm ring, the fabricator's own annular limit) one fits on the first try. The search also tested a via's copper against clearance but never its **drill** against `m_HoleClearance`, so the one stitch it did make on that card broke `hole_clearance`; both are now in `via_fits()`. Separately, the jumper and stitch searches had always used the 4-layer card's geometry (0.45 mm via, 0.09 mm clearance) on every board, including the 8-layer ones |
| **Five land patterns were not the makers', found against their drawings (16 Nov)** | the parts were real order codes, but the footprints were KiCad's generic variants. Each was checked against the primary document; all five are now drawn from it in `lib/uno.pretty` and the boards re-routed. **FPGA ASG256**: lands were 0.25 mm; Lattice TN1074 (FPGA-TN-02024-5.3) gives 0.300 mm NSMD — all 256 balls are now 0.30 mm. **MAX96724**: was an 8x8 QFN with a 5.6 mm exposed pad; ADI 90-100048 gives 0.80 x 0.30 pads at 0.50 pitch with centres 8.00 apart and a 4.80 mm exposed pad. **MAX20087**: was a 4x4 TQFN with 1.025 mm pads and a 2.1 mm exposed pad; ADI 90-0409 gives 0.60 x 0.30 pads, rows 3.85 apart, 2.85 mm exposed pad. **M24C02 EEPROM**: was Microchip's 8MA2 land; ST DS9398 Figure 20 gives 0.30 x 0.60 pads, rows 1.40 from centre, a 1.60 mm centre pad (the figure is not to scale; 1.40 is read as centre line to pad centre, which fits Table 20). **BMP581**: was ST's LPS22HH land, whose 0.15 mm pad gaps are under the 0.20 mm Bosch asks for; DS004 Figure 32 gives 0.325 x 0.30 lands on the same 1.525 mm frame, now drawn. `bom.risk()` now reports a land that is known to be wrong, so a part cannot read as ready on its part number alone |
| Parts chosen and rated, same pass | every BOM line on every board now names an orderable part with a checked land, after 23 lines were blocked this morning. Four named no part at all: the **TCXO** is the ECS-TXO-2016-33-250-TR (data sheet: pad 1 tri-state, high or open = active, so the board's open pin 1 is correct), the **LED** an ams OSRAM 0402 green, the **crystal** an Abracon ABM11 (CL 10 pF, which the board's 12 pF caps meet at about 9 pF), the **HDMI card's buck inductor** a Bourns SRP3012TA-3R3M (3.1 A saturation against 2.1 A of load, AEC-Q200, land from Bourns' own Recommended Layout; the Cenker it replaced had no Western distributor). The Murata LQW32FT470M0HL's 300 mA (not the distributors' 100 mA) is its inductance-change and 105 C rating; the DFE201610P carries 3.1 A allowable against 1.5 A. The Hirose U.FL publishes **no contact current rating at all**, so 0.3 A through it is a design decision to test, not a rating to check. `SIOn_P / SIOn_N` on a coax input are no longer measured as differential pairs: N is a stub to its 50 ohm termination |
| **12-camera card routed and released (22 Nov)** | it supersedes the 98 open connections in the row above. The card moved to the 8-layer HDI build, gets eighteen escape vias for the deserializers' CSI-2 pins before the router runs, and a new path search (`tools/maze.py`) closes what the router leaves: 0 open, rule check clean, 9 of 9 pairs inside 0.15 mm, `make release` passes. The trials that led there are in `camera-adapters/README.md`. Two dead nets (LOCK, ERRB) were removed. The deserializer driver now programs the merged virtual-channel output both GMSL2 cards are wired for, and `make gmsl-test` checks every register it writes (177 checks, and it fails on three seeded faults). Not shown by any of this: the register map on a real chip, pair impedance, or a built board |
| **Audit: supply areas and rail branches rated; coupled pairs tried on the four 8-layer boards (26 Nov)** | (1) `tools/si_audit.py` no longer reads a drawn supply area as wide enough: each zone island on a rail's path is cut between the copper that feeds it and the copper that leads on, and its narrowest cross-section (a minimum cut on the 25 um raster, within 3 % from 0.3 mm up) is rated as a track. (2) A rail that divides between parts in parallel is rated per branch, at the board's declared budget per part or by contact count, and says which. No limit changed. Found on the five released boards: no FAIL; new or raised WARNs: compute VBUS 27 K (0.28 mm of B.Cu area; it read 19 K), VCAM 25 K (3.5 mm of the In5 area; 18 K), VBAT_F 18 K, VBAT and VPH_PWR 11 K (all read as plane before), HDMI +5V_CAM 23 K (0.49 mm strip), 12-camera +5V 12 K (0.56 mm In5 strip), frame VPH_PWR through P3 12 K (three vias for half the current). Compute VBUS is 3 K under the FAIL limit and its neck moves with the routing: one trial route read 0.26 mm and 32 K, a FAIL. (3) The capture board's coupled-pair pre-route applied to the 8-layer boards, two full routes each at most. **HDMI card: kept and released** (6 of 12 CSI pairs laid coupled, 4 of 24 pairs over 80 %, 0 before; 168 WARN, 197 before). **Frame: not kept** after a 2-pass trial: its pairs are 2.5 to 10 mm long with 60 % inside 1.5 mm of a pad, 7 of 20 were laid coupled and none read over 71 %, 3 connections open. **12-camera card: not kept**: 5 of 9 laid coupled (2 at 86 to 90 %, 2 at 79 %), 1 then 4 connections open. **Compute: not kept**: 10 to 11 laid coupled, 9 of 22 over 80 % on the better route, but USBC_TX1 2.4 mm unmatched on the first route and I2C_SDA open on the second. Those three keep their 25 Nov routing; their pairs are still on impedance and not coupled. |
| **Signal-integrity fixes, and the audit as a release gate (25 Nov)** | The audit of 24 Nov (`make si`) found 186 FAIL and 1218 WARN on the six routed boards; now 81 and 902, and 32 FAIL on the five boards routed again. (1) `tools/sim.py` took millimetre widths as metres and a 35 um copper as 35 nm: fixed, the GMSL2 trace loss about doubles and the smallest loss margin to ADI's mask goes from 0.70 to 0.58 dB; all channels pass. (2) Class widths come per layer from the stack-up and the planes, with the copper's thickness, by the audit's own formulas (`tools/model.py`), into `<board>.kicad_dru` and the autorouter's file; a 100 ohm pair on the 8-layer outer layers wants 0.067 mm and gets the 0.075 mm minimum (96 ohm). (3) Plane layers are closed to signal tracks in the autorouter and the search: no void or split FAIL is left on the five boards (59 before). (4) Supply copper is sized after routing from each rail's current (wider track, second via, or a pour of the needed width): one rail FAIL of ten went, nine remain. (5) The 4-layer GMSL2 card's three pairs are routed as coupled pairs before the autorouter: 100 to 102 ohm and 73 to 91 % coupled, against 118 to 134 ohm and 8 to 60 %. Freerouting 1.9.0 has no pair mode. (6) `make release` refuses a board with any audit FAIL. **No board is released now.** The five boards routed again are 1 to 6 connections short each (closing the planes cost that), have 9 supply rails and 23 pair impedances failing, and three pairs no longer match in length. The capture board would not route with its planes closed (433 open after the autorouter, 126 when the search was stopped) and keeps its routing of 24 Nov with 49 FAILs. The same pair search on the HDMI, compute and frame boards coupled 8, 11 and 2 pairs but left 14, 23 and 7 connections open, and was not kept. Not done: pours drawn for the rails that still fail, pairs on the 8-layer boards, a capture board that routes with whole planes |
| **Five boards back through the release gate (25 Nov, later)** | After the row above no board was released. Now `make release` passes the three camera cards, the compute board and the module frame: no open connection, no rule-check error, every pair matched, no audit FAIL. Audit totals 81 FAIL / 902 WARN to 49 / 997; all 49 FAIL are the capture board's, which was not touched. No limit of the audit, no design rule and no gate was changed. What it took: (1) every supply path of an amp or more is drawn copper in the board's description (`Board.pours`, `Board.vias` in `tools/adapters.py`, `tools/som.py`, `tools/compute.py`), over every connector pin of the rail and with the via count the current needs; the 12-camera card's In4 became a VCAM plane. 9 rail FAILs to 0; 8 rails are still 10 to 26 K (WARN). (2) Every pad of a plane net gets its via before the autorouter (`route.plane_vias`), in the pad where it is a fine-pitch connector pin or under an exposed pad. (3) Pair impedance: the autorouter has no pair mode, so on the 8-layer boards each pair side is laid at the width of a line of half the target and narrowed where the sides run together (`route.size_pairs`, `route.router_widths`). 23 impedance FAILs to 0. **The pairs are not coupled**: none of the 75 pairs on the 8-layer boards runs side by side over 80 % of its length, and all carry that WARN. (4) Placement and pin order: the GMSL2 card's CAP_VDD capacitors in one column per pin; each camera port's lanes on the frame link in the order of the module's pads (`som.LINK`, which changes J5 on the compute board too). (5) Search and tuner: escape vias that may stand off their pin; narrow supply strips are copper to other nets' vias; the fanout that may not be moved is a ball's own via and stub, not everything under an array; a pair's side may be moved straight after the autorouter but not a long way round; teeth keep out of rule areas and come in lower and half sizes. **Not done, or to be judged by an engineer:** coupled routing of the pairs on the 8-layer boards (the improved search coupled 6 of 20 on the frame and cost 11 connections); the audit does not measure a zone's necks, and by its own formula the compute board's VBUS has a 0.3 mm strip at 25 K and the HDMI card's +5V_CAM a 0.55 mm one at 20 K; it rates a rail fed through two connectors as one network, which hid that the frame's second plug had two vias for half of 3.7 A (30 K; it has three now, 12 K); the boards now need filled and capped vias in pads (195 on the compute board where there were 71, 7 to 18 on the cards where there were none, 108 on the frame where there were 16), which each release README counts; the autorouter's result differs from run to run, two of the five (the 12-camera card and the compute board) had their last connection closed by `route.py --finish` on a kept route, and a new `make route` is not certain to pass again; the capture board (49 FAILs) |
| **Capture board: six routing layers, drawn supply copper, coupled camera pairs (25 Nov, in progress)** | Not released. `routed/uno_capture.kicad_pcb` is still the 24 Nov routing: 0 open, rule check clean, 14/14 pairs matched, 49 audit FAILs (RAIL 3, REF_VOID 24, SPLIT 14, Z 8). The generator and router were changed so that a new routing can pass: In6 is no longer a +3V3 plane (two ground planes, In1 and In4, six routing layers, no layer-count or thickness change); VCAM, +5V and +5V_SENS are drawn areas with via groups (audit flow: 3 to 4 K at budget, all three); +1V8 is a flood over what In6 leaves; the twelve camera pairs are routed coupled before the autorouter, shortest first, on the layers beside ground, with blind via pairs at J2 (all 12 coupled, 88 to 95 %, 87 to 96 ohm, no void, split or Z FAIL); the three sensors moved off J1's camera pins; every ground and +1V8 pad gets its via before the autorouter; the copper model now sees long tracks that only cross a search box. The first complete re-route with these tools (6 autorouter passes, 110 min; path search and rip-up 5.5 h) ends with **38 connections open**, rule check clean, 14 of 14 pairs matched after `make tune`, and **0 audit FAIL, 87 WARN** (REF_VOID 42, STITCH 22, WIDTH 14, UNCOUPLED 2, Z 2, VIA_ALONE 2, RAIL 1, UNCOUPLED_RUN 1, VIA_COUNT 1): `fab_release` refuses it for the 38 open and nothing else. It is not in `routed/`, which keeps the 0-open board. Two other runs stand at 37 and 34 open and are still moving one connection every few minutes. The open ones are slow single lines spread over the board (CAN, UART, ultrasonic echo and trigger, five at J1, four at the FPGA), not the pairs and not the rails. Tried and dropped: a +3V3 pour on In6 (no better), wider pair spacing alone, searching pairs by name (CSI0..3 blocked each other). |
| **All six boards released (24 Nov)** | Capture: 20 open to 0, rule check clean, 14 of 14 pairs matched, after placement changes along J4, at the RS-232/RS-485 rows and at C23, escape vias placed before routing, and three fixes to the search (retry a rip-up with the blocking net held, full copper of a custom pad, a late blind via in an outer-ring ball). Compute board and the new module frame: fully routed, rule check clean, 22 of 22 and 20 of 20 pairs matched. `make release` exits 0 for all six. Still open: compute assembly waits on three connector BOM lines whose drawings were not fetched; the routing is an autorouter's and a search's; an automated impedance, coupling and return-path audit is in `si_report.md` and found 186 FAIL / 1218 WARN, none fixed; it is an estimate from geometry, not a field solve, and no layout engineer has reviewed the boards; nothing has been built or measured |
| **HDMI card released; capture board at 20 open (23 Nov)** | HDMI: eight layers, escape vias for the sockets' second-row pins and two fiducials moved; 0 open, 24 of 24 pairs matched, `make release` passes. Capture: 118 open to 20, rule check clean, after an 8-pass route and two fixes to the search that follows the router (each path is now checked alone; a net's own via is a way between layers, not an obstacle). Both fixes have tests. Not released: 20 open and one pair unmatched |
| **Compute module changed to one with a public pad map (23 Nov, in progress)** | IMDT IM-SOM-8553 replaces the Thundercomm C8750. In the repository so far: all 504 pads with position and signal (`tools/imdt_som504.csv`, from IMDT's carrier footprint and pin map IM-DOC-0242-08, which agree pad for pad) and the land pattern to IMDT's layout guide. The module has parts on its underside, so its carrier needs a 31.7 x 24.5 mm opening and the power stage and ports need a board of their own. Not done: the boards, the case, cost and system figures. IMDT's documents download without a login but are marked Company Confidential, and the module has no public price |
| **Driver audit (22 Nov)** | `uno_capture`: the device struct was freed on unbind while a file was still open (now reference-counted with `kref`, freed by the last user); the fault interrupt is acknowledged before its status is read, so a hot-plug between the two is no longer lost; the sensor-SPI read length is clamped to the 64-byte buffer and the port number checked; the transfer's control word is written once; the IRQ is requested last in probe and work is cancelled before the I2C adapters go; device numbers come from an `ida`, so `/dev/uno_capture0` survives rebind; six copied sysfs handlers became two macros. `uno_max96724`: `links_locked` cast the subdev pointer to the driver struct and read the wrong memory (now `container_of`). `uno_can` and `uno_max20087` reviewed, no change. `make cosim` 87 checks, `make gmsl-test` 179 + 56, all four modules build with `W=1` on 5.15 and 6.8 without warnings. Never run on hardware |
| **In-pad vias only where a dogbone cannot reach (22 Nov)** | the first blind-via route put a filled via in all 161 interior FPGA balls and left 172 connections open, worse than the 126 with dogbones alone: the vias occupied F.Cu to In3.Cu under the whole array, and the CAN, RS-485 and CSI nets that cross it could not get through. `_route()` now runs the dogbone fanout first (153 balls) and `via_in_pad()` only on the 8 it misses. A 60-minute route then left **118 open, rule check clean**; 13 open pads are FPGA balls, the rest connector and sensor nets. The guard test checks that every netted interior ball gets exactly one of the two. Still not fabricable |
| **Other boards after the same search, and two new drivers (22 Nov)** | `tools/maze.py` on the boards that were already routed: capture 126 open to 92 (its run was stopped after about three hours; 61 of the 92 end at an FPGA ball), HDMI 15 to 9 (all at the micro-HDMI pins); rule check clean on both; pairs matched 7 of 8 and 14 of 24. Neither is fabricable. New drivers: `uno_max20087` (camera power: per-camera switch, current, voltage, faults, as hwmon; checked against a model written from ADI's data sheet, 56 checks) and `uno_can` (the ten CAN channels as receive-only SocketCAN interfaces with the FPGA's timestamps; checked end to end in `make cosim` against the FPGA logic, 79 checks). All four modules build without warnings on 5.15 and 6.8. A 5.15/6.8 difference in `can_set_static_ctrlmode()` was found by building on both |
| Compute board | module pad map is under NDA; power stage, Wi-Fi and USB-C parts are not chosen |
| GMSL2 card | U.FL contact current for power over coax is not rated by Hirose; the PoC filter is ADI's recommended circuit but must be verified on the real channel |
| FPGA logic and driver | pass in simulation, the driver against the logic; not synthesised for the device, not loaded into a kernel, not run on hardware. One thread drives the co-simulation, so it says nothing about races. CAN-FD and UART transmit are still absent |
| Sensor bring-up | the ICM-45686, BMM350 and BMP581 are read through the FPGA, but their power-up sequences and scale factors live in their Linux drivers, and none of it has been run on a board |
| Cost | a distributor price list is not a quote: no volume discount is modelled, lead times are not tracked, and the module, bare boards, assembly, case and cables are in no BOM. The FPGA has no published volume break and is 46% of the twelve-camera total |
| URS P-01 to P-06, thermal, EMC, vibration | need hardware |
