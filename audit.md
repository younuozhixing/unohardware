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
- **I2C addresses:** 0x57 card, 0x70 multiplexer, 0x50-0x53 cameras, 0x27/0x28 power protector, 0x14/0x46 sensors. No clashes.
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
| **TCXO, crystal, PoC inductors, HDMI socket, FFC connector, mini-FAKRA** | generic parts; no footprint or data sheet checked |
| **Part heights** | now checked on every run, but against nominal package heights; only the three sensor heights come from data sheets |
| **Adapter FFC clearance** | the 24 mm HDMI card overlaps the capture board's flat-cable connectors by 1.75 mm; about 1.0 mm remains above a 2.0 mm connector. The connector's real height and its locking flap are not confirmed |
| **Case** | modelled only: not printed or test-fitted. The Micro-HDMI plug opening (11.5 x 8 mm) and the USB-C and cable positions are assumptions |
| **Edge grip** | the boards are held by 0.95 mm of each short edge instead of screws; retention under wheelchair vibration is not analysed |
| **Thermal, signal integrity, EMC** | not analysed at all |
| **Compute board** | blocked on the module pad map; only the outline, holes and mezzanine are designed |

## Correction to an earlier version of this report

The first version of this file listed three GMSL2 fixes (CAP_VDD decoupling, the camera-supply input capacitor and the LOCK pin) as done when they had not yet been applied to the design. They are applied now and the table above describes the design as it is.
