# Compute board (主控板) and module frame

Two boards of 40 x 34 mm, both 8 layers and 1.2 mm thick, the same outline as the capture board, which hangs 4.0 mm underneath. No mounting holes: the case holds the boards by their short edges.

- **`uno_compute`** carries the 24 V power stage, the ports and the radio. Source: `tools/compute.py`.
- **`uno_som`**, the module frame, carries the compute module and nothing else of note. It plugs into J5 and J6 on the top of the compute board, 1.5 mm above it. Source: `tools/som.py`.

The module has parts on its underside, so the board under it has to be a frame: a 31.7 x 24.5 mm opening (IMDT's carrier footprint) with 4 mm of board round it. Nothing else fits on that ring, which is why the power stage and the ports are on a board of their own. The frame, its 1.5 mm gap and the module are what took the case from 31.9 to 34.4 mm high; see `case/README.md`.

## Module

**IMDT IM-SOM-8553**: Qualcomm QCS8550, 37 x 30 mm, soldered down on 504 pads at 0.6 mm pitch. The figures below are IMDT's (data sheet rev 1.6, brochure, pin map IM-DOC-0242-08) and none is measured on this design.

| | |
|---|---|
| CPU | 8 Qualcomm Kryo cores: 1 prime, 4 gold and 3 silver. IMDT's documents give no clock speed |
| GPU | Qualcomm Adreno; IMDT names no model |
| NPU | the processor's own. Neither IMDT's nor Qualcomm's documents read here give a TOPS figure, so the design claims only the accelerator's 214 TOPS |
| Memory, storage | 8 GB LPDDR5X, 128 GB UFS 3.1 |
| Temperature | -25 to +85 °C |
| Software | Linux, as IMDT's board support package, which has not been read here |
| Price | IMDT publishes none |

The land pattern (`lib/uno.pretty/IMDT_SOM_BGA504`) is drawn from IMDT's carrier footprint imdt_cb_504bga-V3 and layout guide IM-DOC-0281-01. Every pad the design uses is listed in `tools/som.py` beside the signal IMDT's pin map gives it (`tools/imdt_som504.csv`), and the build fails if the two disagree. Every other pad is open with its reason in `open_pins.csv`.

What the design uses of the module:

- four of its eight CSI-2 inputs, 2 lanes each, fed straight by the deserializers through the capture board;
- SPI, one interrupt and PPS to the FPGA, at 1.8 V;
- one lane of its PCIe Gen 4 port, to the AI accelerator;
- its one USB port, both SuperSpeed lanes, to the Type-C receptacle (USB 3.2 Gen 2; no DisplayPort in this revision);
- SDIO and a UART to the Wi-Fi 6 / Bluetooth module;
- I2C to the USB-C port controller, and the fan switch.

## What is on the compute board

| Function | Part | Source of pins and land |
|---|---|---|
| Battery input, 18 to 36 V | Molex 504050-0491 (J8), two contacts per pole | **to confirm**, see below |
| Fuse | Bourns SF-2410FP700W-2, 7 A fast | Bourns data sheet |
| Reverse-battery protection | TI LM74700-Q1 ideal-diode controller with a Vishay SiS862ADN (60 V, 7.2 mOhm) | TI and Vishay data sheets |
| Transient clamp | Vishay SMBJ36A, 36 V stand-off | Vishay data sheet |
| Three bucks from the battery | TI LM65645-Q1, 65 V in, 4.5 A, one each for VCAM 12 V, +5V and VPH_PWR 3.8 V | TI data sheet SNVSCH2A and its land drawing |
| Radio supplies | 2 x TI TPS62823 from +5V: 3.3 V and 1.8 V | TI data sheet |
| Wi-Fi 6 / Bluetooth | u-blox MAYA-W261-00B (NXP IW611), on SDIO and a UART | u-blox data sheet UBX-22009721 R07 |
| Antennas | 2 x Hirose U.FL-R-SMT-1 (J10 Wi-Fi, J11 Bluetooth) | Hirose spec sheet |
| USB Type-C, one port | GCT USB4080-03-A, top mount, 3.16 mm high | GCT drawing rev A4. The shell's 1.05 mm overhang past the board edge is 7.25 mm (sheet 1) less 6.20 mm (sheet 2) |
| USB-C port controller | onsemi FUSB302B | onsemi data sheet |
| VBUS out | TI TPS2553, limited to 1.5 A | TI data sheet |
| ESD on the USB pairs | 3 x TI TPD4E05U06 | KiCad symbol and footprint; **the TI data sheet was not read** |
| PCIe to the accelerator | Amphenol F32Q-1A7H1-11018, 18-way 0.5 mm flat-cable connector (J12), top contact, 2.0 mm | Amphenol drawing A-S0200 rev D, data sheet AORORAF32R32Q0719EA4 |
| Fan header | Molex 504050-0291 (J9), switched by a Vishay Si2342DS | Molex drawing 5040500000-SD rev B, spec PS-504051-001 rev K |
| To the capture board | Hirose DF40C-80DP-0.4V(51) (P1), 4.0 mm | KiCad library (Hirose drawing) |
| To the module frame | 2 x Hirose DF40C-80DS-0.4V(51) (J5, J6), 1.5 mm | KiCad library (Hirose drawing) |

The top side faces the frame across 1.5 mm, so it carries J5, J6 and parts of 0.55 mm; the taller parts are on the underside, in the 4.0 mm gap it shares with the capture board's parts. `tools/case.py` checks both gaps.

The frame board carries the module (U1), the two plugs P2 and P3, six 22 µF and two 100 nF capacitors, one 10 k resistor that starts the module when power is applied, and seven test pads.

## Supply budget

Each rail at its worst, as `tools/compute.py` adds it up. These are budgets from data-sheet figures, not measurements.

| Rail | Budget | Converter rating | Loads |
|---|---|---|---|
| VCAM, 12 V | 4.46 A | 4.5 A | cameras through the capture board; the accelerator at 0.93 A (10 W design power through a 90 % converter) |
| +5V | 3.80 A | 4.5 A | capture board, USB VBUS 1.5 A, fan 0.12 A, the two radio bucks |
| VPH_PWR, 3.8 V | 3.70 A | 4.5 A | the module: about 14 W peak, the figure its supply is sized for |

From an 18 V battery at an assumed 90 % efficiency that is 5.35 A, under the 7 A fuse and under the 6 A of two 3.0 A contacts per pole. The power of the whole box is not measured and no typical figure is claimed.

## AI accelerator

An **Axelera Metis M.2 2280 card** (214 TOPS INT8, 3.5 to 9 W, 10 W design power, about $300; Axelera's figures) on the module's PCIe port. It is a 4-lane device and runs on one lane here. It goes in the second case, `case/uno_case_ai.scad` (90.5 x 37.7 x 67.7 mm), in its plinth. The link is a flex from J12 with two narrow tails down the corners of one long wall. **The carrier board with the M.2 socket and its 12 V to 3.3 V converter is not designed, and neither is the flex.**

## State

| Board | Parts | Nets | Connections | Routed | Pairs inside 0.15 mm | Release gate |
|---|---|---|---|---|---|---|
| `uno_compute` | 109 | 114 | 514 | 5 open, no rule-check error | 19 of 20 | held (25 Nov): 5 open, USBC_TX2 unmatched, 9 audit FAILs (4 supply rails, 5 pair impedances); BOM complete |
| `uno_som` | 19 | 81 | 285 | 1 open, no rule-check error | 18 of 20 | held (25 Nov): 1 open (three VPH_PWR contacts of P2), CSI2_CLK and CSI2_D1 unmatched, 1 audit FAIL (VPH_PWR, 32 K); BOM complete |

Both are autorouted first passes (`routed/`), with the supply paths laid as copper areas and via groups before the router runs. The gate checks connections, KiCad's rules, pair skew, the DFM limits (assumed fabricator capabilities, not a quotation) and, since 25 Nov, that the signal- and power-integrity audit (`make si`, `../si_report.md`) finds no FAIL. Both boards were routed again on 25 Nov with the plane layers closed to signal tracks and each impedance class at its own width per layer: the audit's FAILs fell from 42 to 9 on the compute board and from 18 to 1 on the frame, and neither routes completely any more (5 and 1 connections open), so neither is released. Still failing on the compute board: VBAT_P, VCAM, VPH_PWR and VBUS are carried by too few vias or too narrow a neck for their current (the via lists in `tools/compute.py` need more, the search that doubles a via found no room), and five pairs read 20 to 25 % high because their two sides are routed apart. On the frame, VPH_PWR runs 32 K warm against a 30 K limit. The pairs are not routed as coupled pairs; they need a layout engineer's pass before fabrication. KiCad's rule check leaves 13 hole-to-hole warnings on the frame board. On the frame board CSI0_D0 passes the skew limit at 0.133 mm, with little margin.

## Connector documents

The three connectors that blocked assembly are now checked against the manufacturers' drawings:

1. **Molex 504050-0491**, battery input (J8): sales drawing 5040500000-SD part 000 rev B and product specification PS-504051-001 rev K. The footprint matches the recommended layout within 0.01 mm, with pad 1 at circuit 1. The part is 2 +/-0.15 mm high. A contact carries 3.0 A with all four circuits powered on AWG 24 leads, so the two contacts of each pole carry 6.0 A against the 5.35 A drawn at 18 V. On AWG 26 a contact carries 2.5 A, which is not enough: **the battery lead must be AWG 24**. It mates with housing 504051-0401 and crimp 504052-0098.
2. **Amphenol F32Q-1A7H1-11018**, flat cable to the accelerator (J12): drawing A-S0200 rev D (a copy hosted by LCSC) and data sheet AORORAF32R32Q0719EA4 (a copy hosted by Mouser). Both the part-number legend and the dimension list cover this order code. The footprint matches within 0.01 mm. The part is 2.00 mm high, is rated 0.5 A per contact, and has top contacts.
3. **Molex 504050-0291**, fan header (J9): sales drawing 5040500000-SD part 001 rev B. The footprint matches, the part is 2 +/-0.15 mm high, and it mates with housing 504051-0201.

## Open items

1. **PCIe through J12.** Amphenol publishes no high-speed data for the F32Q. The loss of the Gen 3 pairs through the connector and flex is unknown until the flex is designed and measured. The flex must number its contacts as J12's footprint does.
2. **VPHR_SENSE.** The module's supply-sense pad is tied to VPH_PWR at the module, as there is no shunt. To be confirmed with IMDT.
3. **Module height.** The 2.1 mm above the frame is taken from IMDT's 3D model, not a measurement. The thermal pad between module and lid is 1.0 mm; a thinner one could give back up to 0.5 mm of case height once a module is measured.
4. **ESD arrays.** The TPD4E05U06 data sheet was not read.
5. **Accelerator carrier and PCIe flex:** not designed. The antennas are not selected.
6. **Software.** IMDT's Linux release has not been read: camera inputs, SPI, the PCIe root port, and how many cameras the image pipeline runs at once are all unconfirmed.
7. **Nothing is built or measured.** Power, temperature and the pairs' signal integrity are estimates or vendor figures.
8. **Price and lead time** of the module: IMDT publishes neither.

## Sources

- IMDT IM-SOM-855x documents, from wiki.imd-tec.com: data sheet rev 1.6, pin map IM-DOC-0242-08, layout guide IM-DOC-0281-01, carrier footprint imdt_cb_504bga-V3, integration guide.
- Part data sheets and drawings as named in the table above; the full text of each source is in the BOM (`uno_compute_bom.csv`, `uno_som_bom.csv`).
