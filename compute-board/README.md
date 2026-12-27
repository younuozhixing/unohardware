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
| Fuse | Littelfuse 0451007.MRL, 7 A fast, 125 V (立创 C99548), on the Bourns SF-2410FP land it replaced | Littelfuse 0451 data sheet; the land is the Bourns one, larger than Littelfuse asks |
| Reverse-battery protection | TI LM74700-Q1 ideal-diode controller with a Vishay SiS862ADN (60 V, 7.2 mOhm) | TI and Vishay data sheets |
| Transient clamp | Vishay SMBJ36A, 36 V stand-off | Vishay data sheet |
| Three bucks from the battery | TI TPS54560DDAR, 60 V in (65 V abs), 5 A, 600 kHz (RT 162 k), one each for VCAM 12 V, +5V and VPH_PWR 3.8 V (立创 C31966, 22821 in stock). Replaces the TI LM65645SRZTRQ1, of which 立创 had one piece left | TI data sheet SLVSBN0C and its DDA land drawing; 6.3 A minimum current limit, 0.8 V reference, external compensation |
| Their inductors | 3 x Coilcraft XGL6030-682MEC, 6.8 uH, 6.5 x 6.7 x 3.1 mm (立创 C3911557, 445 in stock), on the `uno:Coilcraft_XGL6030` land | Coilcraft Doc 1635-1: Isat 5.2 A (20 % drop) / 7.3 A (30 %), Irms 6.0 A, 29.5 mOhm max. Peaks at full budget with 20 % less inductance: VCAM 5.69 A, +5V 4.47 A, VPH_PWR 4.22 A. The 3.1 mm height is the tallest part in the 4.0 mm gap under the capture board |
| Their catch diodes | 3 x Diodes Incorporated PDS560-13, 60 V, 5 A Schottky, PowerDI-5 (立创 C96109, 4433 in stock) | Diodes DS30480 Rev. 17-2; the stock `D_PowerDI-5` land (pad 1 cathode, pads 2 anode). 3.64 A rms at VCAM's budget and 36 V |
| Radio supplies | 2 x TI TPS62823 from +5V: 3.3 V and 1.8 V | TI data sheet |
| Wi-Fi 6 / Bluetooth | u-blox MAYA-W261-00B (NXP IW611), on SDIO and a UART | u-blox data sheet UBX-22009721 R07 |
| Antennas | 2 x Hirose U.FL-R-SMT-1 (J10 Wi-Fi, J11 Bluetooth) | Hirose spec sheet |
| USB Type-C, one port | XKB U262-241N-4BV64 (立创 C388660) on the GCT USB4080 land it repeats, top mount, 3.16 mm high; rated 20 V DC where the GCT is 48 V, and its drawing states no data rate | XKB drawing U262-24XN-4BV64; GCT drawing rev A4. The shell's 1.05 mm overhang past the board edge is 7.25 mm (sheet 1) less 6.20 mm (sheet 2) |
| USB-C port controller | onsemi FUSB302B | onsemi data sheet |
| VBUS out | TI TPS2553, limited to 1.5 A | TI data sheet |
| ESD on the USB pairs | 3 x TI TPD4E05U06 | KiCad symbol and footprint; **the TI data sheet was not read** |
| PCIe to the accelerator | TE 1-1734839-8, 18-way 0.5 mm flat-cable connector (J12), top contact, 2.05 mm (立创 C5272853); replaces the Amphenol F32Q-1A7H1-11018, which 嘉立创 does not stock | KiCad's stock TE footprint: the same 18 contact pads on the same row, larger shell pads. TE's drawing has not been read here: the contact side and height are from 嘉立创's listing |
| Fan header | Molex 504050-0291 (J9), switched by a Vishay Si2342DS | Molex drawing 5040500000-SD rev B, spec PS-504051-001 rev K |
| To the capture board | Hirose DF40C-80DP-0.4V(51) (P1), 4.0 mm | KiCad library (Hirose drawing) |
| To the module frame | 2 x Hirose DF40C-80DS-0.4V(51) (J5, J6), 1.5 mm | KiCad library (Hirose drawing) |

The top side faces the frame across 1.5 mm, so it carries J5, J6 and parts of 0.55 mm; the taller parts are on the underside, in the 4.0 mm gap it shares with the capture board's parts. `tools/case.py` checks both gaps.

The frame board carries the module (U1), the two plugs P2 and P3, six 22 µF and two 100 nF capacitors, one 10 k resistor that starts the module when power is applied, and seven test pads.

## Supply budget

Each rail at its worst, as `tools/compute.py` adds it up. These are budgets from data-sheet figures, not measurements.

| Rail | Budget | Converter rating | Loads |
|---|---|---|---|
| VCAM, 12 V | 4.46 A | 5 A | cameras through the capture board; the accelerator at 0.93 A (10 W design power through a 90 % converter) |
| +5V | 3.80 A | 5 A | capture board, USB VBUS 1.5 A, fan 0.12 A, the two radio bucks |
| VPH_PWR, 3.8 V | 3.70 A | 5 A | the module: about 14 W peak, the figure its supply is sized for |

From an 18 V battery at an assumed 90 % efficiency that is 5.35 A, under the 7 A fuse and under the 6 A of two 3.0 A contacts per pole. The power of the whole box is not measured and no typical figure is claimed.

## AI accelerator

An **Axelera Metis M.2 2280 card** (214 TOPS INT8, 3.5 to 9 W, 10 W design power, about $300; Axelera's figures) on the module's PCIe port. It is a 4-lane device and runs on one lane here. It goes in the second case, `case/uno_case_ai.scad` (90.5 x 37.7 x 67.7 mm), in its plinth. The link is a flex from J12 with two narrow tails down the corners of one long wall. **The carrier board with the M.2 socket and its 12 V to 3.3 V converter is not designed, and neither is the flex.**

## State

| Board | Parts | Nets | Connections | Routed | Pairs inside 0.15 mm | Release gate |
|---|---|---|---|---|---|---|
| `uno_compute` | 127 | 121 | 531 | 0 open (28 Dec, Freerouting 2.6.0, 2018 tracks, 630 vias), no rule-check error | 22 of 22 | **released**: no audit FAIL, 150 WARN |
| `uno_som` | 19 | 81 | 284 | 0 open (2 Dec), no rule-check error | 20 of 20 | **released**: no audit FAIL, 191 WARN; 嘉立创EDA agrees; PCIE1_WAKE_N open by decision |

Both are autorouted first passes (`routed/`), with the supply paths laid as copper areas and via groups before the router runs. The gate checks connections, KiCad's rules, pair skew, the DFM limits (assumed fabricator capabilities, not a quotation) and, since 25 Nov, that the signal- and power-integrity audit (`make si`, `../si_report.md`) finds no FAIL. Both boards pass it as routed on 25 Nov with the plane layers closed to signal tracks. What that took after the first attempt of that day (5 and 1 connections open, 9 and 1 audit FAILs):

- **Supply copper.** Compute board: the four paths that failed are completed in `tools/compute.py`. VBAT_P has eight vias in the ideal diode's drain pad (14 K at 5.35 A, was 70 K); VCAM an area under P1's sixteen pins with eight vias into its In5 area and a via in each of J12's three pads (18 K at 4.46 A); VPH_PWR an area under the twelve pins of each of J5 and J6 with a row of vias into its In2 area, and eight vias in the inductor's pad (6 K at 3.7 A); VBUS an area on both sides through two vias (19 K at 1.5 A). The three above 10 K are WARNs. The audit does not measure a drawn area's own necks: VBUS has a 0.3 mm strip 1.5 mm long that is 25 K by the same formula. Frame: VPH_PWR is an area over each run of plug pins, a via in each of P2's nine outer-row pads and three beside P3 (`tools/som.py`); 6 K by the audit, 12 K at P3 if the two plugs share the current equally.
- **Every ground and supply-plane pad gets its via before the autorouter**, in the pad itself for the fine-pitch connector pins: the compute board now has 195 filled and capped vias (71 before, all supply vias), the frame 108 (16 before), 69 of them blind vias in the module's pads. The release READMEs count them by kind; the drill files do not say which are filled.
- **The frame link's pin order changed**: each camera port's three pairs are now in the order of the module's pads (lane 1, lane 0, clock) in `som.LINK`, on J5 here and on P2 of the frame alike. In the old order the pairs of a port crossed inside the frame's 4 mm ring and one came out millimetres longer on one side with no room to tune.
- **The frame's camera-pair pins get an escape via first**, in a gap between the module's pads above them; the module's ground and supply pads use blind vias in their own lands, which leaves those gaps free. On the compute board J5's pin 63 lies over the 3.8 V inductor's pad and gets its via 1.4 mm away at the end of a stub.
- **The last open connection on the compute board was an ESD tap with no way out.** D3.4 (`USB0_SS_RX0_P`) is a 0.5 mm-pitch USON pad in a 0.20/0.22 mm gap: no track can leave it, and no via fit while USB0_SS_RX1_P's In5 track passed 0.07 mm under its centre and I2C_SDA/SCL crossed 0.16 to 0.3 mm away on In3. The three tracks were taken off the pad and laid again round it, and a filled and capped 0.25/0.15 via in the pad — its centre in the 0.04 mm window between U30's B8 and B9 pads that every clearance leaves — carries the net down to the layers the six-millimetre link needs. The board is at 0 open, rule check clean, 22 of 22 pairs tuned, 201 WARN.
- **Pairs**: all 42 are matched to 0.15 mm, the frame's PCIE_TX and CSI3_D1 only with teeth of half the usual size, which the tuner now has. Their impedance reads -2 to +13 % from target (one frame pair past +10 %, a WARN) because each side is laid at the width of a line of half the target. **They are not coupled pairs**: none of the 42 runs side by side over the 80 % the audit asks for (0 to 72 %), every one carries that WARN, and they need a layout engineer's pass before fabrication.

- **Supply necks, 26 Nov.** The audit now rates a drawn area by its narrowest cross-section, and read VBUS at 27 K (0.28 mm of strip ahead of receptacle pin B4, which a track laid beside it could narrow further: a trial route read 0.26 mm and 32 K, a FAIL), VCAM at 25 K and VBAT_F at 18 K. `tools/compute.py` now draws: VBUS to the receptacle twice (pins B4 and B9, each from the left by a strip 0.5 mm wide up to the neighbouring pads, so what limits it is the two 0.3 mm pads themselves), a third via beside the port controller, whose VBUS pin the area takes in (its escape via is gone from `route.ESCAPES`), a 0.7 mm column and a 0.62 mm bar on the top side with copper beside the switch's pin; the switch U21 moved 0.1 mm to make room for the bar. VBAT_F's area is 1.1 mm wider than the diode's source pins; VCAM's In5 area is 8.2 mm tall instead of 5.2 where it passes its converter, and its inductor pad has seven vias instead of four. The board was routed again once (0 open after the search, rule check clean, 22 of 22 pairs tuned, worst 0.06 mm) and reads **VBUS 9 K** (1.59 A at 10 K; 0.57 mm of B.Cu area, the two pads), **VCAM 18 K** (4.33 mm of In5 near P1), **VBAT_F 12 K** (2.70 mm); VBAT 11 K, VBAT_P 14 K and VPH_PWR 10 K are as they were. 255 WARN (271).

The compute board's last connection was closed by `tools/route.py --finish` on a kept route (`ROUTE_MOVE_PAIRS=1`), not by one run of `make route`; the autorouter's result differs from run to run, and of twelve routes of the frame that day four were fully connected, the last two with the escape vias in place. KiCad's rule check leaves 9 hole-to-hole warnings and 2 dangling-via warnings on the frame board. On the frame board the worst pair passes the skew limit at 0.140 mm, with little margin.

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
7. **Twelve cameras at once (checked 1 Dec, not confirmed).** The requirement is up to twelve. Thundercomm and Lantronix list this processor at five concurrent cameras (three image processors and two lite ones); that counts cameras with processed output. The mainline Linux resources for it count 17 raw outputs behind them (3 on each of the three full front ends, 4 on each of the two lite), and Qualcomm's own RB8 and RB4 boards run one MAX96724 per camera port with four cameras on virtual channels, as the 12-camera card does, but on other processors. So twelve raw streams look possible in the hardware, with at most a few of them through the image processor and the rest debayered on the GPU; whether IMDT's release splits four virtual channels per port into separate streams is the question to put to IMDT before the 12-camera card is built. As it would be asked: *on the IM-SOM-8553 with your current Linux release, can three CSI-2 ports each receive four 1080p30 RAW10 streams on virtual channels 0 to 3 (one MAX96724 per port, 2 lanes at 1.35 Gbit/s) and deliver all twelve as separate streams at once; which of them can go through the image processor; and is there a per-port or total limit?* IMDT's own pages say "up to 20 cameras" on eight 4-lane ports and sell the kit with up to five; neither says how many stream at once. **Chosen as the way to twelve that does not wait for IMDT (2 Dec):** more than one box, and the cards may be mixed: three stacks with the 4-camera GMSL2 card, or GMSL2 stacks beside stacks with the 4-camera MIPI (micro-HDMI) card, for example 8 GMSL2 + 4 MIPI. One stack takes one adapter card, so a mix is a mix of stacks, not of inputs on one card. Both cards are released; the 12-camera card is then an option for one box, not a requirement. Twelve cameras may be spread over several capture boards, each in its own stack with its own module, on the released 4-camera cards: three stacks of four cameras stay inside the five the vendors list, and the capture boards' PPS input ties their clocks together. It costs two more modules, FPGAs and cases. Second fallback, a respin: the module's second PCIe port (PCIE0, two lanes, every pad open on this carrier) to the FPGA's hard PCIe block at Gen 3: 15.8 Gbit/s for 7.5 Gbit/s of twelve 1080p30 RAW10 cameras. It needs the FPGA's camera receivers (1.5 Gbit/s per lane at most, 1.35 needed), a PCIe endpoint with DMA, a driver, and five pairs across three boards, none of which exist. Gen 4 is not available on that link: the FPGA's block and SerDes stop at Gen 3.
7. **Nothing is built or measured.** Power, temperature and the pairs' signal integrity are estimates or vendor figures.
8. **Price and lead time** of the module: IMDT publishes neither.

## Sources

- IMDT IM-SOM-855x documents, from wiki.imd-tec.com: data sheet rev 1.6, pin map IM-DOC-0242-08, layout guide IM-DOC-0281-01, carrier footprint imdt_cb_504bga-V3, integration guide.
- Part data sheets and drawings as named in the table above; the full text of each source is in the BOM (`uno_compute_bom.csv`, `uno_som_bom.csv`).
