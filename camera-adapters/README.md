# Camera adapter cards (URS F-06)

Three interchangeable cards plug into J2 on the capture board (Hirose DF40 80-pin, 3.0 mm stack). Both present four 2-lane CSI-2 ports, so the FPGA design does not change between them. Source: `tools/adapters.py`.

Common to both:

- An I2C EEPROM (ST M24C02) on camera I2C bus 0 identifies the card; a link to ground tells the FPGA a card is present. Its address is 0x57 so it cannot clash with a camera EEPROM at 0x50, and it is write-protected unless the `EE_WC` pad is grounded. The identity is a 14-byte block at offset 0, little-endian: `"UNOB"`, version 1, card type (1 = ADP-H HDMI, 2 = ADP-G four GMSL2, 3 = ADP-G12 twelve GMSL2), revision (16 bits), serial (32 bits), and a CRC-16/CCITT-FALSE (poly 0x1021, init 0xffff) over the twelve bytes before it (`UNO_EEPROM_*` in `src/include/uno_capture.h`; `uno_capture` reads it at probe and shows it as `card`).
- **Camera power (VCAM) arrives on J2's own pins**: 16 contacts at 12 V and four returns, from the compute board by way of the capture board. No supply lead is soldered to the card and the case has no opening for one. Twelve cameras at 272 mA (294 mA at the protector's current limit) is 3.53 A, and a DF40 contact carries 0.3 A, so 16 contacts leave 36% margin.
- No mounting holes: the case grips a tab in the middle of each short edge. The generated boards here are placement and nets; the routed copies are in `routed/`. As routed on 25 Nov, with the plane layers closed to signal tracks, all three cards route completely and pass `make release`: no open connection, no rule-check error, every pair matched, no FAIL in the signal- and power-integrity audit. Each section below says first what that took, then what the card took to route at all on 22 and 23 Nov. Every card now has a few filled and capped vias (in a supply pad, a socket's ground pin or a package's exposed pad); its release README counts them, because the drill files do not say which they are.


## ADP-H: HDMI cable, up to 1 m (60 x 24 mm)

`kicad/uno_adp_hdmi.kicad_pcb`, 76 parts, **eight layers** on the capture board's build since 23 Nov.

**Released on 25 Nov and again on 26 Nov: 0 connections open, no audit FAIL, 168 WARN.** On 26 Nov the twelve CSI pairs from the retimers to P1 were searched as coupled pairs before the autorouter (`route.PAIR_BOARDS`): six found a corridor and are locked, four of them read 84 to 87 % coupled; the other six, and the twelve socket-side pairs (three ends each, not attempted), are still two lines of half the target each. 18 filled and capped vias (7 before). Before, with the planes first closed to tracks, it had 6 open and 15 FAILs. What closed them: (1) both supply paths are drawn copper on the underside with no layer change (`tools/adapters.py`): VCAM (0.95 A) from P1's sixteen pins round the lower edge to the buck's input, and +5V_CAM (2.08 A) from the inductor to a bus under the four port switches; routed, VCAM was a 0.3 mm inner track that ran 42 K warm. Every pad of a drawn rail lies under its area, because the autorouter does not see an outer layer's areas. (2) Every ground pad gets its via before the autorouter runs, and a socket's second-row ground pin with no spot beside it gets a filled via in its own land (18 filled vias on the card). (3) The autorouter has no pair mode, so it is given each pair class at the width of one side on its own (0.09 to 0.25 mm by layer), and the stretches that do run side by side are narrowed afterwards: the 24 pairs read 97 to 109 ohm (14 were 121 to 129). **They are still not coupled**: 0 to 49 % of their length runs side by side, none reaches the 80 % the audit asks for, and all 24 carry that WARN; two lines of 50 ohm make 100 ohm differential, but the pair has lost the rejection of noise common to both sides and takes more room. Three of the camera 5 V branches run 15 to 26 K warm at their 0.52 A limit (WARN, limit 30 K). All 24 pairs are matched to 0.15 mm; the rule check is clean. **It was routed completely and released on 23 Nov**, before the audit existed: `routed/uno_adp_hdmi.kicad_pcb` then had no open connection, and it passed `make release` as that gate was. On four layers it stayed 9 or 10 connections short, every one at an even pin of a micro-HDMI socket. Those pins are a second row behind the first, with 0.17 mm between pads, so each can leave only through a via in the 0.59 mm strip between its pad and the socket body. What it took:

- **Eight layers.** Two of the 4-layer build's vias do not fit on neighbouring pins 0.4 mm apart in that strip, at 0.45 mm or at the 0.30 mm minimum (the drills come 0.243 mm apart, under the 0.25 mm rule). The 8-layer build's via (0.28 mm land on a 0.15 mm drill since 30 Nov, 嘉立创's smallest through hole) is routed by the autorouter and checked against a 0.20 mm hole-to-hole rule.
- **Escape vias before the router** for the five signal pins of each socket's second row (`ESCAPES` in `tools/route.py`), as on the 12-camera card.
- **Two bottom fiducials moved** from x 5.0 to x 3.0, under the sockets. Their 1 mm clear areas covered that strip behind J10 and J11, and six pins had nowhere to put a via.

Not shown by this: pair impedance and coupling, the socket's position against Molex's drawing (item 4 below), or a built board.

- Four Micro-HDMI sockets (Molex 46765), two at each short end.
- One TI SN65DPHY440SS retimer per port. The camera-end board carries the same chip.
- The cable's pairs carry the CSI clock and two data lanes; I2C runs on the DDC wires and camera power on the 5 V pin.
- A TI TCA9546A multiplexer gives each camera its own I2C segment.
- Every cable line (three pairs and I2C per port) has a TI TPD4E05U06 ESD array next to the socket.
- Each camera has its own TI TPS2553 power switch on the bottom side, limited to about 0.5 A. A short in one cable does not take down the others. The switches turn on with the capture board's 3.3 V; their shared fault output is on a test pad. The switches are 6.5 V parts and VCAM is 12 V, so the card makes its own 5 V rail (`+5V_CAM`) with a TI TPS563200 buck (U20): 17 V input, 3 A, 3.3 µH, 22 µF out. Four ports at their 0.52 A limit is 2.1 A at 5 V, 0.95 A at 12 V.

**The card is 24 mm wide, not 18 mm:** four sockets do not fit in 18 mm. It stays inside the 40 x 34 mm outline but overlaps the capture board's flat-cable connectors by 1.75 mm on each side, 3 mm above the board. With a 2.0 mm connector about 1.0 mm remains; the connector's real height and its locking flap are not confirmed.

Limits:

- Two lanes per camera only (an HDMI cable has four pairs). That is enough for 1080p30 RAW10.
- These sockets are not HDMI. Label them: a display plugged in by mistake could be damaged.
- HDMI bridge chips were rejected because they pass only RGB/YUV, not RAW10.

## ADP-G: GMSL2, over 1 m (60 x 24 mm)

`kicad/uno_adp_gmsl.kicad_pcb`, 77 parts. VCAM is 12 V from the compute board, through J2 (1.18 A for four cameras at the 45.3 k current limit). The deserializer is strapped to I2C address 0x27, coax, GMSL2 at 6 Gbps. It has the same outline as the HDMI card and fits the same case.

**Released on 25 Nov: 0 connections open, no audit FAIL, 36 WARN.** This is the one board whose differential pairs are routed as pairs: `tools/route.py` lays its CSI-2 pairs side by side at 0.117 mm with a 0.15 mm gap before the autorouter runs, and locks them. Two of the three found a corridor on this run (CSI0_D0 and CSI0_D1; CSI0_CLK broke a clearance on both tries and was left to the autorouter, then given a single line's width where its sides run apart). They read 100 to 104 ohm; one runs coupled over 90 % of its length, the other two are under the 80 % the audit asks for. What closed the 5 open connections and the VCAM FAIL (52 K through one via): VCAM (1.18 A) is drawn copper on the underside from P1's sixteen pins to the protector's input capacitor, with three vias up to its pins (4 K now); every ground pad gets its via before the autorouter, the capacitors under the deserializer through its exposed pad (7 filled vias, which this card did not have before); the deserializer's two CAP_VDD capacitors of the second row moved under the ones of the third, so each pin's three are one column; and the protector's I2C data pin and fourth supply pin get an escape via first.

- ADI MAX96724 quad deserializer with its crystal, 1.0 V buck and 1.2 V LDO. Its four cameras leave merged on two lanes of port A (DA0, DA1, CKA), one virtual channel each, to camera port 0.
- ADI MAX20087 camera power protector at I2C address 0x28: per-camera current limit and readback (also serves URS F-09). The limit is 272 mA (45.3 k), at most 294 mA with tolerance, to stay inside the 300 mA filter; the generator checks this.
- Power over coax per port, circuit M-2L-300-01 from ADI's GMSL2 hardware design guide (Table 5): Murata LQW18CNR65J00D (650 nH) on the line, then LQW32FT470M0HL (47 µH) in parallel with 1.5 k to the protected supply. ADI evaluated it against the channel specification but says each design must verify it.
- Coax connectors J20 to J23: four Hirose U.FL-R-SMT-1 receptacles, 2.5 mm high when mated. Each takes a micro-coax pigtail that leaves through a plug opening of the case and ends in the panel connector the camera cable needs (FAKRA or mini-FAKRA pigtails are stock items). This replaces a 12 mm tall quad header that needed its own, taller case.

## ADP-G12: twelve GMSL2 cameras (60 x 24 mm)

`kicad/uno_adp_gmsl12.kicad_pcb`, 197 parts, same outline and case as the other cards, but **eight layers** on the capture board's build (0.28 mm vias on 0.15 mm drills, 0.09 mm track and gap, 嘉立创's published capability, 30 Nov), not four. Three MAX96724 each merge their four cameras onto one 2-lane CSI-2 port using virtual channels, so three of the four camera ports carry twelve cameras; the fourth stays free. All four ports go straight to the processor.

- **Top (faces the case floor):** twelve U.FL receptacles J20 to J31, each with the same PoC filter as the 4-camera card.
- **Bottom (faces the capture board):** the three deserializers at I2C 0x27, 0x2E and 0x4E, three MAX20087 protectors at 0x28, 0x29 and 0x2A, and two bucks (1.0 V core, 1.8 V analogue) fed from J2's 5 V. The first chip takes its 1.8 V from J2 so the 5 V pins stay inside their rating: 0.86 A on four pins.
- **Camera power:** all three protectors take VCAM (12 V) directly from J2, 3.53 A at the current-limit worst case, inside the 16 VCAM contacts J2 now carries.
- **Data rate:** four 1080p30 RAW10 cameras are about 2.5 Gbps plus overhead on two lanes, so each lane runs near 1.35 Gbps. The three ports go straight to the processor's camera inputs (up to 2.5 Gbps per lane), not through the FPGA.

**Released on 25 Nov: 0 connections open, no audit FAIL, 140 WARN** (one more since the audit rates supply areas by their narrowest cross-section, 26 Nov)**.** Before, with the planes first closed to tracks, it had 5 open and 6 FAILs: VCAM (3.53 A) and +5V (0.86 A) each on a 0.25 mm inner track, and four pairs 21 to 26 % high. What closed them: (1) **In4 is now a VCAM plane** (`tools/model.py`), reached by five vias from the block between P1's rows and left by two at each power protector: 16 K at the budget (WARN; the five vias are what limits it). In3 and In5 thereby get a reference plane 0.1 mm away. (2) +5V runs on a strip of In5 and is drawn on the underside from each buck's input capacitor to its VIN pin (5 K). (3) Ground pads get their vias first; the protectors' I2C pins and the bucks' feedback pins get escape vias. (4) Pairs are laid at a single line's width and narrowed where they run together, as on the HDMI card: 98 to 100 ohm, coupled over 0 to 75 % of their length, so all nine carry the uncoupled WARN. (5) The last connection, the first deserializer's 3.3 V pin, was closed by the path search once it was allowed to move tracks under a QFN that are not fanout. Its nine pairs are matched to 0.15 mm; the rule check is clean. **It was routed completely and released on 22 Nov**, before the audit existed: `routed/uno_adp_gmsl12.kicad_pcb` then had no open connection, and it passed `make release` as that gate was. What it took:

- **Eight layers, not four.** On the 4-layer rules the card stays about 100 connections short however long the router runs: a 0.45 mm via with 0.2 mm hole clearance finds no room between parts on two fully populated sides. Six layers with the same via change nothing (98 open); a 0.30 mm via on the standard build gets to 15 open but breaks the hole-clearance rule 199 times. The HDI build the other two boards already use is the first that fits, at a higher bare-board price.
- **Escape vias before the router.** The three deserializers' CSI-2 outputs must cross a 2.4 mm channel and the next chip to reach P1; left alone the router boxes one of those pins in on every run. `tools/route.py` now places a locked via beside each of the eighteen pins first (`ESCAPES`).
- **A search for what the router leaves.** `tools/maze.py` closes the last few connections one at a time by path search on the finished board, and frees a boxed-in pad by re-routing one neighbour around it. Each link is kept only if KiCad's rule check is no worse and fewer connections are open.
- **LOCK and ERRB are no longer wired.** They joined the three chips' pins and ended nowhere (no pull-up, test pad or connector pin); the pins are now left open and the driver reads lock over I2C.
- **The driver's merged mode is written** (`src/gmsl/uno_max96724.c`, checked by `make gmsl-test`).

Still open for this card: which pins carry the merged output (DA0, DA1, CKA) must be confirmed with ADI; three deserializers add roughly 2.5 W under the capture board; the routing is an autorouter's, with no impedance or coupling check of the pairs and no return-path review; only In1 and In6 are planes on this card, so the release note's generic 8-layer stack-up table overstates the plane count; nothing has been built.

## Open items

1. U.FL contacts have no published DC current rating and are rated for 30 matings. Confirm 0.3 A power over coax with Hirose or measure the contact's temperature rise; a locking micro-coax type (I-PEX MHF 4L LK is used on other GMSL2 deserializer boards at up to 0.6 A) is the alternative. Choose the pigtail length and panel connector.
2. Verify the filter on the real channel (ADI requires this). LQW32FT470M0HL's rated current is given as 300 mA by Murata and 100 mA by distributors: settle which criterion applies before committing.
3. MAX96724: confirm with ADI that port A's two lanes in 2 x 4 mode are DA0 and DA1 with clock CKA, the pins both GMSL2 cards bring out; and both ADI exposed-pad sizes.
4. Micro-HDMI socket position relative to the board edge.
5. Check the 0.10 mm outer prepreg and solved core thicknesses in the board's stack-up against a fabricator's offer; the impedance widths follow from it.
6. Camera-end board for ADP-H, with the camera supplier.
7. Camera current on ADP-H: the HDMI 5 V contact and cable wire are thin. Check the socket's contact rating and the cable drop against the camera's draw before raising the 0.5 A limit.
8. The ST M24C02 and TI TPD4E05U06 data sheets were not read; their pinouts come from KiCad's symbols.
9. **ADP-H 5 V buck headroom:** the TPS563200 delivers 3 A, but the 3.3 µH inductor (TDK SPM3012T-3R3M-LR, 立创 C307802) is rated 2.7 A saturation. Four ports at their 0.52 A limit is 2.1 A out, so it works, but a camera that draws its full limit with the others idle leaves little margin on the inductor. Either drop the per-port limit to 0.45 A (43 k on ISET) or move to a 3 A inductor if the parts stay the same size. Check this against the real camera current before ordering.

## Sources

- TI SN65DPHY440SS, TCA9546A data sheets
- ADI MAX96724 and MAX20086-MAX20089 data sheets; GMSL2 hardware design guide
