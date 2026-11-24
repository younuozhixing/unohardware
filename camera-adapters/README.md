# Camera adapter cards (URS F-06)

Three interchangeable cards plug into J2 on the capture board (Hirose DF40 80-pin, 3.0 mm stack). Both present four 2-lane CSI-2 ports, so the FPGA design does not change between them. Source: `tools/adapters.py`.

Common to both:

- An I2C EEPROM (ST M24C02) on camera I2C bus 0 identifies the card; a link to ground tells the FPGA a card is present. Its address is 0x57 so it cannot clash with a camera EEPROM at 0x50, and it is write-protected unless the `EE_WC` pad is grounded.
- **Camera power (VCAM) arrives on J2's own pins**: 16 contacts at 12 V and four returns, from the compute board by way of the capture board. No supply lead is soldered to the card and the case has no opening for one. Twelve cameras at 272 mA (294 mA at the protector's current limit) is 3.53 A, and a DF40 contact carries 0.3 A, so 16 contacts leave 36% margin.
- No mounting holes: the case grips a tab in the middle of each short edge. The generated boards here are placement and nets; the routed copies are in `routed/`. As routed on 25 Nov, with the ground planes closed to signal tracks, none of the three cards routes completely (5, 5 and 6 connections open) and none is released; the sections below say what each took to route completely on 22 and 23 Nov, when tracks were still allowed in the planes.


## ADP-H: HDMI cable, up to 1 m (40 x 24 mm)

`kicad/uno_adp_hdmi.kicad_pcb`, 76 parts, **eight layers** on the capture board's build since 23 Nov.

**Held since 25 Nov: 6 connections open, 15 audit FAILs.** Routed again with its two ground planes closed to tracks, each class at its width per layer and the +5V_CAM rail poured, the card has no void or split under a pair any more (15 FAILs of that kind before), but four ground pads, CAM3_SCL and one more net are open, 14 pairs read 21 to 29 % above 100 ohm because their sides are routed apart, and VCAM runs 42 K warm at a 0.3 mm neck on In3. All 24 pairs are matched to 0.15 mm; the rule check is clean. **It was routed completely and released on 23 Nov**, before the audit existed: `routed/uno_adp_hdmi.kicad_pcb` then had no open connection, and it passed `make release` as that gate was. On four layers it stayed 9 or 10 connections short, every one at an even pin of a micro-HDMI socket. Those pins are a second row behind the first, with 0.17 mm between pads, so each can leave only through a via in the 0.59 mm strip between its pad and the socket body. What it took:

- **Eight layers.** Two of the 4-layer build's vias do not fit on neighbouring pins 0.4 mm apart in that strip, at 0.45 mm or at the 0.30 mm minimum (the drills come 0.243 mm apart, under the 0.25 mm rule). The 8-layer build's 0.25 mm via on a 0.10 mm drill fits on every pin.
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

## ADP-G: GMSL2, over 1 m (40 x 24 mm)

`kicad/uno_adp_gmsl.kicad_pcb`, 77 parts. VCAM is 12 V from the compute board, through J2 (1.18 A for four cameras at the 45.3 k current limit). The deserializer is strapped to I2C address 0x27, coax, GMSL2 at 6 Gbps. It has the same outline as the HDMI card and fits the same case.

**Held since 25 Nov: 5 connections open, 1 audit FAIL.** This is the one board whose differential pairs are routed as pairs: `tools/route.py` lays its three CSI-2 pairs side by side at 0.117 mm with a 0.15 mm gap before the autorouter runs, and locks them. By the audit they read 100 to 102 ohm (118 to 134 before) and run coupled over 91, 75 and 73 % of their length (8, 58 and 60 % before); two are still under the 80 % the audit asks for, which is the breakout at their ends. With both inner layers kept as whole ground planes the card has two routing layers, and four ground pads and CAM_I2C0_SDA are left open; three runs left 4, 2 and 6 open, so this is the router's luck and not one stubborn net. The VCAM rail (1.18 A) passes one via and runs 52 K warm; no second via fits beside it. The 13 audit FAILs of 24 Nov are down to that one. It routed completely before the planes were closed to tracks.

- ADI MAX96724 quad deserializer with its crystal, 1.0 V buck and 1.2 V LDO. Its four cameras leave merged on two lanes of port A (DA0, DA1, CKA), one virtual channel each, to camera port 0.
- ADI MAX20087 camera power protector at I2C address 0x28: per-camera current limit and readback (also serves URS F-09). The limit is 272 mA (45.3 k), at most 294 mA with tolerance, to stay inside the 300 mA filter; the generator checks this.
- Power over coax per port, circuit M-2L-300-01 from ADI's GMSL2 hardware design guide (Table 5): Murata LQW18CNR65J00D (650 nH) on the line, then LQW32FT470M0HL (47 µH) in parallel with 1.5 k to the protected supply. ADI evaluated it against the channel specification but says each design must verify it.
- Coax connectors J20 to J23: four Hirose U.FL-R-SMT-1 receptacles, 2.5 mm high when mated. Each takes a micro-coax pigtail that leaves through a plug opening of the case and ends in the panel connector the camera cable needs (FAKRA or mini-FAKRA pigtails are stock items). This replaces a 12 mm tall quad header that needed its own, taller case.

## ADP-G12: twelve GMSL2 cameras (40 x 24 mm)

`kicad/uno_adp_gmsl12.kicad_pcb`, 197 parts, same outline and case as the other cards, but **eight layers** on the capture board's build (0.25 mm vias on 0.10 mm drills, 0.075 mm track and gap), not four. Three MAX96724 each merge their four cameras onto one 2-lane CSI-2 port using virtual channels, so three of the four camera ports carry twelve cameras; the fourth stays free. All four ports go straight to the processor.

- **Top (faces the case floor):** twelve U.FL receptacles J20 to J31, each with the same PoC filter as the 4-camera card.
- **Bottom (faces the capture board):** the three deserializers at I2C 0x27, 0x2E and 0x4E, three MAX20087 protectors at 0x28, 0x29 and 0x2A, and two bucks (1.0 V core, 1.8 V analogue) fed from J2's 5 V. The first chip takes its 1.8 V from J2 so the 5 V pins stay inside their rating: 0.86 A on four pins.
- **Camera power:** all three protectors take VCAM (12 V) directly from J2, 3.53 A at the current-limit worst case, inside the 16 VCAM contacts J2 now carries.
- **Data rate:** four 1080p30 RAW10 cameras are about 2.5 Gbps plus overhead on two lanes, so each lane runs near 1.35 Gbps. The three ports go straight to the processor's camera inputs (up to 2.5 Gbps per lane), not through the FPGA.

**Held since 25 Nov: 5 connections open, 6 audit FAILs.** Routed again with its ground planes closed to tracks: no void under a pair any more, 28 FAILs down to 6, but five connections are open, four pairs read 23 to 25 % high (their sides are apart), and two rails are too thin for their current: VCAM (3.53 A) and +5V (0.86 A) each pass a 0.25 mm inner track, with no room beside it for the copper they need. Its nine pairs are matched to 0.15 mm; the rule check is clean. **It was routed completely and released on 22 Nov**, before the audit existed: `routed/uno_adp_gmsl12.kicad_pcb` then had no open connection, and it passed `make release` as that gate was. What it took:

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
9. **ADP-H 5 V buck headroom:** the TPS563200 delivers 3 A, but the 3.3 µH Cenker inductor is rated 2.8 A saturation. Four ports at their 0.52 A limit is 2.1 A out, so it works, but a camera that draws its full limit with the others idle leaves little margin on the inductor. Either drop the per-port limit to 0.45 A (43 k on ISET) or move to a 3 A inductor if the parts stay the same size. Check this against the real camera current before ordering.

## Sources

- TI SN65DPHY440SS, TCA9546A data sheets
- ADI MAX96724 and MAX20086-MAX20089 data sheets; GMSL2 hardware design guide
