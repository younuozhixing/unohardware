# Capture board (采集板)

60 x 40 mm, double-sided, 12 layers, 1.2 mm, no mounting holes. One FPGA collects 8 UART, 10 CAN, 12 ultrasonic and 2 IMU inputs, timestamps them from one counter and hands them to the compute board over SPI. The four camera ports pass through the board untouched.

The CAN transceivers are CAN-FD parts (TCAN1046AV); the FPGA logic receives classic CAN 2.0A/2.0B only, because an FD controller needs a Bosch licence. The transceivers are wired for FD, so adding the controller later is a logic change, not a board change.

All 270 parts are placed with their nets in `kicad/uno_capture.kicad_pcb`. It is not routed. Source: `tools/capture.py`. Audit results: `../audit.md`.

```
 10 x CAN-FD (J3) -> 5 x dual transceiver ---------------+
 8 x UART    (J3) -> RS-232 x4, RS-485 x4 ---------------+--> FPGA --> SPI (J1) --> compute board
 12 x ultrasonic (J4) -> 5 V buffers --------------------+     |
 IMU0 on board, IMU1 external (J3) ----------------------+     +--> PPS, interrupt (J1)
```

## Parts

| Ref | Part | Role |
|---|---|---|
| U1 | AMD XC7A100T-2CSG324I | Artix-7 FPGA, 324-ball CSG324, 15 x 15 mm, 0.8 mm pitch; 3.3 V and 1.8 V banks, configured from the SPI flash |
| U2 | Winbond W25Q128JVPIQ | Configuration flash (golden + primary image) |
| Y1 | 25 MHz TCXO, 2.0 x 1.6 mm | Timestamp clock; free-runs, PPS is detected but not yet used to discipline it |
| U3-U7, D1-D10 | TI TCAN1046AVDYY, ESD2CAN24DCK | CAN-FD transceivers and bus protection |
| U8-U9 | TI TRSF3232EIRGT | RS-232, UART 0-3 |
| U14-U17 | TI THVD1420DRL | RS-485 half duplex, UART 4-7 |
| U10-U13 | TI SN74LV8T245RKS | Ultrasonic trigger (to 5 V) and echo (from 5 V) buffers |
| D11-D15 | TI TPD8E003DQD | ESD on ultrasonic, GPIO and external IMU lines |
| U20, U21, U22 | TDK ICM-45686, Bosch BMM350, BMP581 | On-board IMU, magnetometer, barometer |
| U30-U32 | TI TPS62823DLC + 470 nH | 1.0 V, 1.8 V, 3.3 V bucks |
| U34 | TI TPS2553 | 1 A switch for sensor power |
| J1, J2 | Hirose DF40HC 80-pin, 4.0 and 3.0 mm | Compute-board link (bottom), camera adapter (top) |
| J3, J4 | Amphenol F32Q 60-pin flat cable | Field I/O to a breakout board |

Full list with footprints: `uno_capture_bom.csv`. Pinouts: `connectors.csv`. FPGA balls: `fpga_pins.csv`; AMD Vivado pin constraints: `uno_capture.xdc` (generated, not yet run through Vivado).

Changed from the earlier parts list, each for a reason:

- **FPGA (27 Dec):** the AMD XC7A100T-2CSG324I (324-ball CSG324, 15 x 15 mm, 0.8 mm pitch, 210 HR I/O) replaces the Lattice LFCPNX-100-9CBG256I, which 嘉立创 does not stock (the whole 256-ball CertusPro-NX family is at zero; Digi-Key's next date is 2027-06-29 and the order was 25 pieces at 800 CNY). The XC7A50T-2CSG324I (C3277434, 131 in stock on 27 Dec) has the same 324 balls and pinout and can be fitted in its place; the RTL uses 27,383 LUT, 22,672 flip-flops, 9 RAMB36 and 11 DSP48E1, 43 % of the 100T and 97 % of the 50T. The pin plan was reassigned to the Artix-7 banks (14, 15, 16, 34, 35 and the configuration bank 0): the 1.8 V link nets sit in banks 15 and 35, the 3.3 V field lines in 14, 16 and 34, Master SPI x1 is on bank 14's configuration balls (D00, D01, FCS_B, CCLK), and the banks are powered from +3V3 and +1V8. The board moved from the 9 x 9 mm 0.5 mm ASG256 to the 14 x 14 mm 0.8 mm CBG256 on 2 Dec because at 0.5 mm the channel between two 0.30 mm lands is 0.20 mm and takes no track; the CSG324 keeps that 0.8 mm grid.
- **Flash:** 6 x 5 mm package. The W25Q128JV is not made in 4 x 4 mm.
- **Bucks:** TPS62823 (2 x 1.5 mm) instead of "TPS62826 class", because its pinout and footprint could be checked.
- **CAN protection:** TI ESD2CAN24 instead of the Nexperia part, whose data sheet could not be downloaded. It is 3 pF typical; confirm it suits your CAN-FD bit rate.
- **CAN split termination** (2 x 60.4 ohm + 4.7 nF per bus) is on the board but not fitted by default.

Protection and start-up behaviour:

- **Mezzanine pinouts:** on J1 and J2 every differential pair uses two neighbouring pins of one connector row, with a ground pin on each side. PCIe receive pairs and the reference clock are in one row of J1, transmit pairs in the other.
- **Field lines:** GPIO0-7 and the external IMU lines pass a 33 ohm series resistor and an ESD array. Ultrasonic lines pass the level buffers and an ESD array. RS-232, RS-485 and CAN rely on the transceivers' own bus protection plus the CAN diodes.
- **Ultrasonic triggers** have 100 k pull-downs so the sensors stay quiet while the FPGA is unconfigured.
- **JTAG** is the FPGA's dedicated TCK/TDI/TMS/TDO balls on test pads; the internal pull-ups on TMS and TDI hold them when unconnected.
- **Configuration:** Master SPI x1 from the flash (M[2:0] = 001, 1 k straps; CFGBVS_0 and PUDC_B to +3V3; PROGRAM_B, INIT_B and DONE 4.7 k to +3V3; flash WP# and HOLD# 2.2 k to +3V3). The XADC is unused: VREFP/VREFN/VP/VN and DXP/DXN to GND, VCCADC to VCCAUX, VCCBATT to GND.
- **Bucks** have the 120 pF feed-forward capacitor TI recommends.

## FPGA banks

| Bank | Voltage | Use |
|---|---|---|
| 35 | 1.8 V | SPI, PPS, host interrupt (matches the compute module), CAN, on-board IMU, sensor power enable and fault, adapter-present, 1 spare pair |
| 15 | 1.8 V | Ultrasonic echo (12), on-board IMU clock in, magnetometer interrupt |
| 34 | 3.3 V | UART (8), RS-485 enables (4), ultrasonic triggers 0-3, camera I2C/reset/frame sync, external IMU, status LED |
| 14 | 3.3 V | 25 MHz clock (MRCC), GPIO0-3, ultrasonic triggers 4-5, external IMU data, 2 spare pairs to J2, configuration and JTAG balls |
| 16 | 3.3 V | GPIO4-7, ultrasonic triggers 6-11 |
| 0 | 3.3 V | Configuration bank: Master SPI x1, straps, PROGRAM_B/INIT_B/DONE, JTAG |

## Link to the compute board (changed 13 Nov)

- **Cameras:** all four camera ports run from J2 straight to J1 and on to the processor's own camera inputs. Nothing on this board touches the video. The processor's hardware image pipeline handles it, frames arrive in DMA buffers that the GPU and NPU import without a copy, and its inputs run to 2.5 Gbps per lane.
- **Sensors:** SPI (mode 0, up to 20 MHz) plus `HOST_IRQ_N`, all at 1.8 V. The FPGA queues timestamped records and the processor reads them in bursts; the protocol is in `src/include/uno_capture.h`. A few Mbit/s of sensor data do not need PCIe.
- **Timing:** the FPGA generates the cameras' frame-sync pulse and records its exact time, so frames and sensor data share one clock.
- **J1:** camera ports 0 and 3 in one row, 1 and 2 in the other, then SPI, interrupt, PPS and 5 V. JTAG is on the board's test pads; `SPI_MISO` uses the one spare 1.8 V pad. Sixteen VCAM pins and four returns run the length of both rows: camera power comes in from the compute board and goes straight out to the adapter card, so every camera takes its power from the same connector it plugs into.
- **FPGA size:** the Artix-7 XC7A100T is the design part; the RTL uses 27,383 LUT (43 %), 22,672 flip-flops, 9 RAMB36 and 11 DSP48E1. The pin-compatible XC7A50T-2CSG324I is 97 % full and is the fallback.
- **This departs from URS F-07** (PCIe Endpoint). See the traceability table in the top-level README.
- **To confirm:** how many cameras the module's image pipeline runs at once; twelve are required, and `compute-board/README.md` (open item 7) has what is known and the PCIe fallback. Its camera-input pads are taken from IMDT's pin map (`tools/som.py`).

## Power

5 V arrives on J1 (8 pins, 2.4 A capacity; estimated load 1.45 A, not measured). The compute board's `CAPT_PWR_EN` enables the three bucks and their shared power-good returns as `CAPT_PGOOD`.

Camera power (VCAM) passes through this board without being used: it arrives on 16 J1 pins (12 V, 4.8 A capacity for 3.53 A of cameras) and leaves on 16 J2 pins. It is not switched or fused here; the compute board protects it and each card protects its own cameras. Four VCAM returns on each connector carry the current back.

| Rail | Source | Loads |
|---|---|---|
| 1.0 V | buck | FPGA core (VCCINT and VCCBRAM) |
| 1.8 V | buck | FPGA auxiliary (VCCAUX, VCCADC), banks 15 and 35, sensors |
| 3.3 V | buck | banks 14, 16, 34 and 0, UART transceivers, flash, TCXO |
| +5V_SENS | switch, about 1.0 A limit (24.9 k) | Ultrasonic sensors, external IMU |

## PCB

- 12 layers, 1.2 mm. Three are ground planes (In1, In4, In7); In8 carries the supply areas and the +1V8 flood, and the other layers route, with B.Cu next to In8 (the unused inner signal layers are spare channel). The camera pairs run on F, In5, In6 and In8 (4 Dec: `route.PAIR_LAYERS_FOR` keeps them off In2 and In3, the two Vcc layers whose lack of channel for the slow lines' escapes is the documented cause of the open links), each beside a ground plane; the stack has them at a 0.15 mm gap, where the 8-layer build's dielectrics gave 96 ohm at 0.10 mm and the gap was under the minimum track. On 8 layers with two planes and six routing layers four complete routes ended 34 to 46 connections short; ten layers with three planes was the first stack on which the board routes at all, and the twelve-layer stack took the open links from 21 to 9. The FPGA is a CBG256, 14 x 14 mm at 0.8 mm pitch (2 Dec, see the parts list): the channel between two 0.40 mm lands is 0.40 mm, wide enough for a 0.075 mm track and its clearance, which the 0.5 mm ASG256's 0.20 mm channel was not. `tools/route.py` gives the netted interior balls a dogbone through the board — a via in the centre of a four-ball square, 0.28 mm from the nearest pad corner — wherever a square is free, and a via in the ball's own land, blind from F.Cu to In3.Cu, where J1's pads or the bottom-side decoupling box every square in (127 and 30 in the current build). The outer ring escapes outward. A via in every land instead (`VIA_IN_PAD_THROUGH`) is kept as a tested path but no board uses it. The escape list for the slow lines' ring balls, J1's slow pins, the transceiver logic pins and the converters' feedback pins is placed before the router runs (`route.ESCAPES`). `make boards` fails if any netted interior ball is left without a via, on every board.
- **Fabrication requirements (嘉立创, 2 Dec):** the board is an HDI order. Its through vias are 0.15 mm drill in a 0.25 mm land, 嘉立创's smallest through hole; the dogbones are the same through via, placed in the four-ball squares. The 30 balls boxed in by J1's pads and the bottom-side decoupling take a via in their own land, blind from F.Cu to In3.Cu at 0.15 mm drill in a 0.25 mm land, which needs one sequential-lamination cycle (the module frame's F.Cu–In3 blind vias are the same order). Vias in pads are filled and capped (IPC-4761 type VII); on six or more layers 嘉立创 plugs and caps vias by default. Nothing here fits the standard multilayer service: 0.075 mm track and space is 3/3 mil, which is 嘉立创's HDI minimum (2.7/2.7 at the extreme). `cost.csv` does not include the HDI and lamination premium; ask for a quote before ordering. On 嘉立创's order form the board must be placed as **HDI blind/buried (HDI 盲埋孔板), third-order**, not FR-4 standard: an order placed as FR-4 standard is returned because of the blind vias. The through vias are also under 0.3 mm drill in a land of 0.4 mm or less (feedback of 28 Dec); the HDI service makes them, and the laser blind vias are outside the small-via count.
- The FPGA decoupling sits in the rows round the array. No capacitor stands under it: the CSG324's diagonal ball pair is 1.13 mm apart, too far for an 0201 to span, and the dogbone vias fill the squares. The three 100n the old scheme put on the diagonals stand on the top side east of the array now — C90 (+1V0), C91 (+1V8) and C92 (+3V3) — with a via to the supply layer within 0.4 mm of each. Near the array +1V0 has 13 capacitors of 100 nF and two of 4.7 uF, +1V8 ten and one. A test holds the three on their rails and outside the ball field.
- 100 ohm differential for the camera lanes. The net classes carry starting widths computed per layer from the board's stack-up and its planes (`kicad/uno_capture.kicad_dru`): a 100 ohm pair wants 0.069 mm between the ground planes, under the 0.075 mm minimum track, so on In2, In3, In5, In6 and In8 it is drawn at the minimum and reads 97 ohm, and on F.Cu 0.079 mm gives 100 ohm. No width is given for B.Cu, whose only plane is behind a signal layer. The twelve camera pairs are routed as coupled pairs before the autorouter, on F, In5, In6 and In8 (In2 and In3 are left to the slow signals, 4 Dec), and within 0.15 mm of each other after `make tune` (14 of 14 pairs). The stack-up: 12 layers, 0.07 mm outer prepreg at Er 4.2, 0.101 mm FR-4 cores, 1 oz copper, 1.2 mm overall. That stack is written into the board file (`setup` block); a fabricator's own stack-up replaces it and the widths are recomputed by `tools/gen.py`. PCIe transmit coupling capacitors sit next to J1.
- **Power copper is drawn, not routed.** VCAM (3.53 A, J1 to J2), +5V (1.45 A), +5V_SENS (1 A) and +1V8 to the camera card (0.4 A) are areas on their connectors' pins and bands of measured width on In8 and the outer layers, joined by via groups sized for the current (`tools/capture.py`, `supply_copper()`, `tools/route.py`). VCAM takes a 6.4 mm band on In8 east under the FPGA and north beside J2, +5V a 2.6 mm band south of it, +5V_SENS the bottom side and a bar under J4, and +1V8 a strip on In8 under J2's east pad row, from a filled via in the converter's inductor pad to a top-side strip across both +1V8 pins. The areas' narrowest parts are listed in `no_vias`: no via of another net may stand there, because a zone gives way to a via and the audit then finds the neck (the VCAM edge beside J2 was 2.02 mm for one via, 37 K; on 28 Dec the router put seven vias in the 1.8 mm +5V strip (0.30 mm left, 112 K) and one in the 0.5 mm +5V_SENS strip on B.Cu (0.14 mm left, 37 K), and both strips are now `no_vias` boxes too). The +1V8 flood on In8 gives way to tracks; a track that cuts it has the pieces joined up again, unless that leaves the rail under its current. The audit reads every rail at its budget: +5V 11 K, +5V_SENS within budget, VCAM 27 K (WARN, was 16 K on the Lattice route), 0 FAIL, 112 WARN (28 Dec).
- **Released.** The twelve-layer route is closed: 0 of 1045 connections open, rule check clean, 14 of 14 pairs tuned inside 0.15 mm (worst 0.01 mm), 0 hole-to-hole, no audit FAIL (112 WARN), and `make release` wrote `fab/release/uno_capture/` with its order files. The route is the 28 Dec Freerouting 2.6.0 run on the Artix-7 board, with the router copy at 0.09 mm clearance (BOARD_MARGIN 0.015, so its tracks keep the 0.09 mm pad-to-track rule): 6398 track segments, 1286 vias (858 through at 0.25/0.15, 34 at 0.45/0.2, 198 through filled and capped, and 195 stacks of three 0.1 mm laser shots F.Cu–In3.Cu, filled and capped). Before the router runs, every netted interior ball has its way out (33 in-pad vias in ball lands, 151 dogbones), 94 escape vias are in, 314 plane-net pads have their via and the supply copper is laid. The close stage took it from 34 open to 0 and the final rip closes closed the rest. The history is in `../audit.md`.
- Bottom-side parts must stay under 1.2 mm to clear the compute board.
- Rounded corners (0.8 mm), three fiducials on each side, and the board name and revision on the silkscreen. `uno_capture_pos.csv` is the pick-and-place file, measured from the lower-left corner.
- No mounting holes. The case grips both short edges between the two flat-cable connectors, so a 1.2 mm strip there is kept free of parts on both sides (checked by the generator).

## Open items

1. **Routing.** Closed on 28 Dec: 0 of 1045 connections open, rule check clean (the route of 27–28 Dec with Freerouting 2.6.0; 6398 track segments, 1286 vias). The route before it, on the Lattice package, ended with 9 of 1038 open; the Artix-7 board routes to completion in one router session plus the close stage. What the gate does not say: the router's result differs from run to run, so a fresh `make route` is not certain to pass again, and the 112 SI/PI warnings of this board are a margin loss nobody has judged.
1a. **CFG_PROGRAMN and CFG_DONE at the module (found 3 Dec, shifted 3 Dec).** Both are pulled up to +3V3 through 4.7 k here, as the FPGA's configuration bank needs, while the module's GPIO_62 and GPIO_63 are 1.8 V pins. The FPGA-side nets are now `CFG_PROGRAMN_F` and `CFG_DONE_F` and the lines reach J1 through a shifter: a single N-FET (Q1, Si2342DS) with its gate on +1V8 passes PROGRAMN as an open drain in both directions when the board is live and blocks 3.3 V into the module when it is not, and DONE goes through a 100 k / 100 k divider, 1.6 V at the module pin. The parts sit on the bottom side east of J1 and above the decoupling rows. Remaining for the module side: confirm GPIO_62/63 really are 1.8 V-only, and that the divider's 1.6 V is above their input-high threshold with margin.
2. **Power-on sequence.** DS181 asks for VCCINT, then VCCBRAM, then VCCAUX, then VCCO; the three bucks start together from `CAPT_PWR_EN` and share one power-good, so the rails rise in whatever order their soft-start gives. Check the sequence on the first article.
3. **Footprints to confirm against the manufacturer drawing:** the FPGA land (0.40 mm as in KiCad's BGA-324_15.0x15.0mm_Layout18x18_P0.8mm_Ball0.5mm_Pad0.4mm_NSMD), barometer land sizes, TCXO pad order, ESD array.
4. **CAN-FD core size.** Ten soft controllers plus PCIe and four CSI-2 receivers must fit; synthesize one first. A Bosch CAN-FD licence is needed for a product.
5. **Pin plan has not been run through AMD Vivado** (place and route); the RTL was synthesised with yosys synth_xilinx and the timing closed in the open flow only.
6. **UART levels.** The URS does not say RS-232, RS-485 or TTL; 4 + 4 is an assumption.
7. **Breakout board** for the two flat cables is not designed. RS-485 termination and biasing belong there.
8. **Vibration.** The case's lips and the mezzanine connectors hold each board; this needs a mechanical check.
9. **Part heights.** Bottom-side parts must stay under 1.2 mm; the generator checks this against nominal package heights, which are not yet confirmed.

## Sources

- AMD Artix-7 data sheets DS181 (v1.22) and DS189 (v1.9), configuration UG470 (v1.4), packaging and pinout UG475 (v1.17), XADC UG480 (v1.9)
- TI data sheets: TCAN1046AV-Q1, ESD2CAN24-Q1, TRSF3232E, THVD1420, SN74LV8T245, TPD8E003, TPS62823, TLV755P, TPS2553
- TDK ICM-45686 (DS-000577), Bosch BMM350 and BMP581, Winbond W25Q128JV data sheets
- Hirose DF40 and Amphenol F32Q drawings (through the KiCad libraries)
