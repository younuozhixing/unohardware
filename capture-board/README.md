# Capture board (采集板)

40 x 34 mm, double-sided, 10 layers, 1.2 mm, no mounting holes. One FPGA collects 8 UART, 10 CAN, 12 ultrasonic and 2 IMU inputs, timestamps them from one counter and hands them to the compute board over SPI. The four camera ports pass through the board untouched.

The CAN transceivers are CAN-FD parts (TCAN1046AV); the FPGA logic receives classic CAN 2.0A/2.0B only, because an FD controller needs a Bosch licence. The transceivers are wired for FD, so adding the controller later is a logic change, not a board change.

All 277 parts are placed with their nets in `kicad/uno_capture.kicad_pcb`. It is not routed. Source: `tools/capture.py`. Audit results: `../audit.md`.

```
 10 x CAN-FD (J3) -> 5 x dual transceiver ---------------+
 8 x UART    (J3) -> RS-232 x4, RS-485 x4 ---------------+--> FPGA --> SPI (J1) --> compute board
 12 x ultrasonic (J4) -> 5 V buffers --------------------+     |
 IMU0 on board, IMU1 external (J3) ----------------------+     +--> PPS, interrupt (J1)
```

## Parts

| Ref | Part | Role |
|---|---|---|
| U1 | Lattice LFCPNX-100-9ASG256I | FPGA, 9 x 9 mm, 0.5 mm pitch; hard PCIe, soft MIPI D-PHY |
| U2 | Winbond W25Q128JVPIQ | Configuration flash (golden + primary image) |
| Y1 | 25 MHz TCXO, 2.0 x 1.6 mm | Timestamp clock; free-runs, PPS is detected but not yet used to discipline it |
| U3-U7, D1-D10 | TI TCAN1046AVDYY, ESD2CAN24DCK | CAN-FD transceivers and bus protection |
| U8-U9 | TI TRSF3232EIRGT | RS-232, UART 0-3 |
| U14-U17 | TI THVD1420DRL | RS-485 half duplex, UART 4-7 |
| U10-U13 | TI SN74LV8T245RKS | Ultrasonic trigger (to 5 V) and echo (from 5 V) buffers |
| D11-D15 | TI TPD8E003DQD | ESD on ultrasonic, GPIO and external IMU lines |
| U20, U21, U22 | TDK ICM-45686, Bosch BMM350, BMP581 | On-board IMU, magnetometer, barometer |
| U30-U32 | TI TPS62823DLC + 470 nH | 1.0 V, 1.8 V, 3.3 V bucks |
| U33, U34 | TI TLV75512, TPS2553 | 1.2 V LDO; 1 A switch for sensor power |
| J1, J2 | Hirose DF40HC 80-pin, 4.0 and 3.0 mm | Compute-board link (bottom), camera adapter (top) |
| J3, J4 | Amphenol F32Q 60-pin flat cable | Field I/O to a breakout board |

Full list with footprints: `uno_capture_bom.csv`. Pinouts: `connectors.csv`. FPGA balls: `fpga_pins.csv`; Radiant pin constraints: `uno_capture.pdc` (generated, not yet run through Radiant).

Changed from the earlier parts list, each for a reason:

- **Flash:** 6 x 5 mm package. The W25Q128JV is not made in 4 x 4 mm.
- **Bucks:** TPS62823 (2 x 1.5 mm) instead of "TPS62826 class", because its pinout and footprint could be checked.
- **CAN protection:** TI ESD2CAN24 instead of the Nexperia part, whose data sheet could not be downloaded. It is 3 pF typical; confirm it suits your CAN-FD bit rate.
- **CAN split termination** (2 x 60.4 ohm + 4.7 nF per bus) is on the board but not fitted by default.

Protection and start-up behaviour:

- **Mezzanine pinouts:** on J1 and J2 every differential pair uses two neighbouring pins of one connector row, with a ground pin on each side. PCIe receive pairs and the reference clock are in one row of J1, transmit pairs in the other.
- **Field lines:** GPIO0-7 and the external IMU lines pass a 33 ohm series resistor and an ESD array. Ultrasonic lines pass the level buffers and an ESD array. RS-232, RS-485 and CAN rely on the transceivers' own bus protection plus the CAN diodes.
- **Ultrasonic triggers** have 100 k pull-downs so the sensors stay quiet while the FPGA is unconfigured.
- **JTAG_EN** is pulled high, so the JTAG pins are always a JTAG port.
- **SerDes:** each channel has a 976 ohm reference resistor (85 ohm termination for PCIe) to its return pin, which is AC coupled to the PLL supply. Unused ADC pins are grounded.
- **Bucks** have the 120 pF feed-forward capacitor TI recommends.

## FPGA banks

| Bank | Voltage | Use |
|---|---|---|
| 5 | 1.2 V | 4 x CSI-2, 2 spare pairs to J2. MIPI needs 1.2 V, so nothing else is here. |
| 3, 4 | 1.8 V | CAN, on-board IMU, ultrasonic echo, adapter-present, sensor power enable and fault, 1 spare |
| 7 | 3.3 V | UART, RS-485 enables, GPIO0-5 |
| 1 | 3.3 V | 25 MHz clock, ultrasonic triggers, external IMU, GPIO6-7, JTAG |
| 2 | 1.8 V | SPI, PPS, host interrupt (matches the compute module) |
| 6, 0 | 3.3 V | Camera I2C, reset, frame sync; configuration, debug UART, LED |

## Link to the compute board (changed 13 Nov)

- **Cameras:** all four camera ports run from J2 straight to J1 and on to the processor's own camera inputs. Nothing on this board touches the video. The processor's hardware image pipeline handles it, frames arrive in DMA buffers that the GPU and NPU import without a copy, and its inputs run to 2.5 Gbps per lane.
- **Sensors:** SPI (mode 0, up to 20 MHz) plus `HOST_IRQ_N`, all at 1.8 V. The FPGA queues timestamped records and the processor reads them in bursts; the protocol is in `src/include/uno_capture.h`. A few Mbit/s of sensor data do not need PCIe.
- **Timing:** the FPGA generates the cameras' frame-sync pulse and records its exact time, so frames and sensor data share one clock.
- **J1:** camera ports 0 and 3 in one row, 1 and 2 in the other, then SPI, interrupt, PPS and 5 V. JTAG is on the board's test pads; `SPI_MISO` uses the one spare 1.8 V pad. Sixteen VCAM pins and four returns run the length of both rows: camera power comes in from the compute board and goes straight out to the adapter card, so every camera takes its power from the same connector it plugs into.
- **Now unused on the FPGA:** the SerDes and the whole 1.2 V camera bank. A much smaller FPGA would do the job; the part was kept to avoid a re-layout.
- **This departs from URS F-07** (PCIe Endpoint). See the traceability table in the top-level README.
- **To confirm:** how many cameras the module's image pipeline runs at once. Its camera-input pads are taken from IMDT's pin map (`tools/som.py`).

## Power

5 V arrives on J1 (8 pins, 2.4 A capacity; estimated load 1.45 A, not measured). The compute board's `CAPT_PWR_EN` enables the three bucks and their shared power-good returns as `CAPT_PGOOD`.

Camera power (VCAM) passes through this board without being used: it arrives on 16 J1 pins (12 V, 4.8 A capacity for 3.53 A of cameras) and leaves on 16 J2 pins. It is not switched or fused here; the compute board protects it and each card protects its own cameras. Four VCAM returns on each connector carry the current back.

| Rail | Source | Loads |
|---|---|---|
| 1.0 V | buck | FPGA core; SerDes through a ferrite |
| 1.8 V | buck | FPGA auxiliary, banks 2/3/4, SerDes PLL through a ferrite, sensors |
| 3.3 V | buck | 3.3 V banks, UART transceivers, flash, TCXO |
| 1.2 V | LDO from 1.8 V | Bank 5 |
| +5V_SENS | switch, about 1.0 A limit (24.9 k) | Ultrasonic sensors, external IMU |

## PCB

- 10 layers, 1.2 mm (26 Nov). Three are ground planes (In1, In4, In7) and six route beside one: F, In2, In3, In5, In6 and In8, with In8 also carrying the supply areas and the +1V8 flood, and B.Cu next to In8. The camera pairs run on F, In2, In3, In5, In6 and In8, each beside a ground plane; the 10-layer stack has them at a 0.15 mm gap, where the 8-layer build's dielectrics gave 96 ohm at 0.10 mm and the gap was under the minimum track. On 8 layers with two planes and six routing layers four complete routes ended 34 to 46 connections short; ten layers with three planes is the first stack on which the board routes at all (10 open, 28 Nov). The 0.5 mm BGA is broken out by dogbones: `tools/route.py` gives 144 of its 159 netted interior balls a via in the diagonal gap beside them (0.20 mm land, 0.10 mm drill) with a stub to it, and the other 15 a via in the ball's own land (`VIA_IN_PAD`, 0.25 mm land, filled and capped): six through, nine blind from F.Cu to In3.Cu. In the generator the dogbones go through the board; the route of 28 Nov was made with them blind to In3.Cu and has 173 blind vias for that reason. The blind nine are the two signal balls beside the capacitors under the array (CAN0_RXD at N3 and CAN7_RXD at N6) and seven others (JTAG_EN, SD3_REXT, two grounds, IMU0_CS_N, IMU0_SCLK, one +1V0 ball); both signal balls stayed open on the route of 28 Nov. A via in every land instead was tried and dropped (28 Nov, `VIA_IN_PAD_THROUGH`): with a 0.15 mm drill no track passes between two balls 0.5 mm apart, the board's rule keeping copper 0.125 mm from a drill's edge, and with a 0.10 mm drill two autorouter passes left 191 connections open against 178 with dogbones. `make boards` fails if any netted interior ball is left without a via. Every ball of the array's outer ring that carries a slow line, J1's slow pins and the transceiver logic pins get an escape via and stub before the router runs (75, `route.ESCAPES`; the generator now names 82, adding the converters' feedback pins).
- **Fabrication requirements:** the board's signal vias are 0.10 mm mechanical drill in a 0.20 or 0.25 mm land, and through 1.2 mm that is an aspect of 12:1 (1,114 such vias on the routed board), the same drill the five 8-layer boards need at 10:1 through 1.0 mm. Vias in pads are filled and capped (IPC-4761 type VII), 0.25 mm land, at a 0.15 mm drill (8:1) where the pad allows it: eight on the routed board. Blind vias F.Cu to In3.Cu (173 on the routed board, all at 0.10 mm drill and about 4:1: its fan-out vias, which the generator now makes through, and the camera pairs' layer changes at J2) need one sequential-lamination cycle for that span. 12:1 filled through vias are beyond a standard service: ask the fabricator before ordering, and expect a quote well above a standard 10-layer board. `cost.csv` does not include that premium. No laser microvias are needed.
- The FPGA decoupling sits in the rows round the array, and three 0201 capacitors under it (`tools/capture.py`, `diagonal_caps()`): C90 (+1V0), C91 and C92 (+1V8) are turned 45 degrees across a diagonal supply/ground ball pair 0.71 mm apart, so each pad lands on a ball of its own net and the loop is the shortest the board can give. Their pads cover the diagonal gaps of the signal balls beside them (CAN0_RXD at N3, CAN7_RXD at N6), which take a blind via to In3 instead; both stayed open on the route of 28 Nov. They were moved along rows and columns for the later route of that day to give those two balls their gaps back; that route ended 13 open, so they stand on the diagonals again. Near the array +1V0 has 13 capacitors of 100 nF and two of 4.7 uF, +1V8 ten and one. A test checks each of the three against the ball map.
- 100 ohm differential for the camera lanes. The net classes carry starting widths computed per layer from the board's stack-up and its planes (`kicad/uno_capture.kicad_dru`): a 100 ohm pair wants 0.069 mm between the ground planes, under the 0.075 mm minimum track, so on In2, In3, In5, In6 and In8 it is drawn at the minimum and reads 97 ohm, and on F.Cu 0.079 mm gives 100 ohm. No width is given for B.Cu, whose only plane is behind a signal layer. The twelve camera pairs are routed as coupled pairs before the autorouter, on the layers between the ground planes, and within 0.15 mm of each other after `make tune` (14 of 14 pairs). The stack-up: 10 layers, 0.07 mm outer prepreg at Er 4.2, 0.101 mm FR-4 cores, 0.5 oz copper, 1.2 mm overall. That stack is written into the board file (`setup` block); a fabricator's own stack-up replaces it and the widths are recomputed by `tools/gen.py`. PCIe transmit coupling capacitors sit next to J1.
- **Power copper is drawn, not routed.** VCAM (3.53 A, J1 to J2), +5V (1.45 A), +5V_SENS (1 A) and +1V8 to the camera card (0.4 A) are areas on their connectors' pins and bands of measured width on In8 and the outer layers, joined by via groups sized for the current (`tools/capture.py`, `supply_copper()`, `tools/route.py`). VCAM takes a 6.4 mm band on In8 east under the FPGA and north beside J2, +5V a 2.6 mm band south of it, +5V_SENS the bottom side and a bar under J4, and +1V8 a strip on In8 under J2's east pad row, from a filled via in the converter's inductor pad to a top-side strip across both +1V8 pins. The areas' narrowest parts are listed in `no_vias`: no via of another net may stand there, because a zone gives way to a via and the audit then finds the neck (the VCAM edge beside J2 was 2.02 mm for one via, 37 K). The +1V8 flood on In8 gives way to tracks; a track that cuts it has the pieces joined up again, unless that leaves the rail under its current. The audit reads every rail above its budget at 20 K (`0 FAIL`, 28 Nov).
- **Not released yet: 10 connections open (28 Nov).** The route of 28 Nov leaves 10 of 1031 open, rule check clean, 14 of 14 pairs matched, 12 of 12 camera pairs coupled, no audit FAIL and 102 WARN. All ten are slow single lines and nine are FPGA balls boxed in under the array: their dogbone or in-pad vias reach In3, and the pockets round them on In2 and In3 have no exit at 0.5 mm pitch. The names are in `../README.md`. `../routed/` holds this route; `make release` holds the board for the ten. A fourth route, later the same day, on the fan-out with the capacitors off the gaps and a through via in every land ended 13 open: it closed CAN0_RXD at N6 but not CAN7_RXD at N3, and is not kept. See `../audit.md`, 28 Nov.
- Bottom-side parts must stay under 1.2 mm to clear the compute board.
- Rounded corners (0.8 mm), three fiducials on each side, and the board name and revision on the silkscreen. `uno_capture_pos.csv` is the pick-and-place file, measured from the lower-left corner.
- No mounting holes. The case grips both short edges between the two flat-cable connectors, so a 1.2 mm strip there is kept free of parts on both sides (checked by the generator).

## Open items

1. **Routing.** 1031 connections, 10 of them still open, including the FPGA's fan-out. This is the hardest part of the design.
2. **SerDes supply filtering.** One ferrite feeds all SerDes 1.0 V pins and one feeds all 1.8 V pins. Lattice's hardware checklist is reported to ask for a filter per PLL supply pin with its capacitors returned to the reference-return pin; I could not download the checklist to confirm.
3. **Footprints to confirm against the manufacturer drawing:** FPGA pad size (0.25 mm assumed), barometer land sizes, TCXO pad order, ESD array.
4. **CAN-FD core size.** Ten soft controllers plus PCIe and four CSI-2 receivers must fit; synthesize one first. A Bosch CAN-FD licence is needed for a product.
5. **Pin plan has not been run through Lattice Radiant**, including four MIPI receivers in one 1.2 V bank.
6. **UART levels.** The URS does not say RS-232, RS-485 or TTL; 4 + 4 is an assumption.
7. **Breakout board** for the two flat cables is not designed. RS-485 termination and biasing belong there.
8. **Vibration.** The case's lips and the mezzanine connectors hold each board; this needs a mechanical check.
9. **Part heights.** Bottom-side parts must stay under 1.2 mm; the generator checks this against nominal package heights, which are not yet confirmed.

## Sources

- Lattice CertusPro-NX data sheet FPGA-DS-02086 and pinout FPGA-SC-02022
- Lattice CSI-2 to PCIe reference design: https://github.com/LatticeSemi/RD02338_mipi_csi_to_pcie
- TI data sheets: TCAN1046AV-Q1, ESD2CAN24-Q1, TRSF3232E, THVD1420, SN74LV8T245, TPD8E003, TPS62823, TLV755P, TPS2553
- TDK ICM-45686 (DS-000577), Bosch BMM350 and BMP581, Winbond W25Q128JV data sheets
- Hirose DF40 and Amphenol F32Q drawings (through the KiCad libraries)
