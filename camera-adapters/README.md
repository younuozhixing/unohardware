# Camera adapter cards (URS F-06)

Two interchangeable cards plug into J2 on the capture board (Hirose DF40 80-pin, 3.0 mm stack). Both present four 2-lane CSI-2 ports, so the FPGA design does not change between them. Source: `tools/adapters.py`.

Common to both:

- An I2C EEPROM (ST M24C02) on camera I2C bus 0 identifies the card; a link to ground tells the FPGA a card is present. Its address is 0x57 so it cannot clash with a camera EEPROM at 0x50, and it is write-protected unless the `EE_WC` pad is grounded.
- **Camera power (VCAM) arrives on J2's own pins**: 16 contacts at 12 V and four returns, from the compute board by way of the capture board. No supply lead is soldered to the card and the case has no opening for one. Twelve cameras at 272 mA (294 mA at the protector's current limit) is 3.53 A, and a DF40 contact carries 0.3 A, so 16 contacts leave 36% margin.
- No mounting holes: the case grips a tab in the middle of each short edge. Neither card is routed.


## ADP-H: HDMI cable, up to 1 m (40 x 24 mm)

`kicad/uno_adp_hdmi.kicad_pcb`, 76 parts.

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

- ADI MAX96724 quad deserializer in 4 x 2-lane mode, with its crystal, 1.0 V buck and 1.2 V LDO.
- ADI MAX20087 camera power protector at I2C address 0x28: per-camera current limit and readback (also serves URS F-09). The limit is 272 mA (45.3 k), at most 294 mA with tolerance, to stay inside the 300 mA filter; the generator checks this.
- Power over coax per port, circuit M-2L-300-01 from ADI's GMSL2 hardware design guide (Table 5): Murata LQW18CNR65J00D (650 nH) on the line, then LQW32FT470M0HL (47 µH) in parallel with 1.5 k to the protected supply. ADI evaluated it against the channel specification but says each design must verify it.
- Coax connectors J20 to J23: four Hirose U.FL-R-SMT-1 receptacles, 2.5 mm high when mated. Each takes a micro-coax pigtail that leaves through a plug opening of the case and ends in the panel connector the camera cable needs (FAKRA or mini-FAKRA pigtails are stock items). This replaces a 12 mm tall quad header that needed its own, taller case.

## ADP-G12: twelve GMSL2 cameras (40 x 24 mm)

`kicad/uno_adp_gmsl12.kicad_pcb`, 197 parts, same outline and case as the other cards. Three MAX96724 each merge their four cameras onto one 2-lane CSI-2 port using virtual channels, so three of the four camera ports carry twelve cameras; the fourth stays free. All four ports go straight to the processor.

- **Top (faces the case floor):** twelve U.FL receptacles J20 to J31, each with the same PoC filter as the 4-camera card.
- **Bottom (faces the capture board):** the three deserializers at I2C 0x27, 0x2E and 0x4E, three MAX20087 protectors at 0x28, 0x29 and 0x2A, and two bucks (1.0 V core, 1.8 V analogue) fed from J2's 5 V. The first chip takes its 1.8 V from J2 so the 5 V pins stay inside their rating: 0.86 A on four pins.
- **Camera power:** all three protectors take VCAM (12 V) directly from J2, 3.53 A at the current-limit worst case, inside the 16 VCAM contacts J2 now carries.
- **Data rate:** four 1080p30 RAW10 cameras are about 2.5 Gbps plus overhead on two lanes, so each lane runs near 1.35 Gbps. The three ports go straight to the processor's camera inputs (up to 2.5 Gbps per lane), not through the FPGA.

Not done for this card: the deserializer driver still programs four separate 2-lane outputs, not the merged mode; which pins carry the merged output (DA0, DA1, CKA) must be confirmed with ADI; the board is very dense (495 connections on 4 layers) and has not been routed; three deserializers add roughly 2.5 W under the capture board.

## Open items

1. U.FL contacts have no published DC current rating and are rated for 30 matings. Confirm 0.3 A power over coax with Hirose or measure the contact's temperature rise; a locking micro-coax type (I-PEX MHF 4L LK is used on other GMSL2 deserializer boards at up to 0.6 A) is the alternative. Choose the pigtail length and panel connector.
2. Verify the filter on the real channel (ADI requires this). LQW32FT470M0HL's rated current is given as 300 mA by Murata and 100 mA by distributors: settle which criterion applies before committing.
3. MAX96724 lane-to-port order in 4 x 2-lane mode and both ADI exposed-pad sizes.
4. Micro-HDMI socket position relative to the board edge.
5. Check the 0.10 mm outer prepreg and solved core thicknesses in the board's stack-up against a fabricator's offer; the impedance widths follow from it.
6. Camera-end board for ADP-H, with the camera supplier.
7. Camera current on ADP-H: the HDMI 5 V contact and cable wire are thin. Check the socket's contact rating and the cable drop against the camera's draw before raising the 0.5 A limit.
8. The ST M24C02 and TI TPD4E05U06 data sheets were not read; their pinouts come from KiCad's symbols.
9. **ADP-H 5 V buck headroom:** the TPS563200 delivers 3 A, but the 3.3 µH Cenker inductor is rated 2.8 A saturation. Four ports at their 0.52 A limit is 2.1 A out, so it works, but a camera that draws its full limit with the others idle leaves little margin on the inductor. Either drop the per-port limit to 0.45 A (43 k on ISET) or move to a 3 A inductor if the parts stay the same size. Check this against the real camera current before ordering.

## Sources

- TI SN65DPHY440SS, TCA9546A data sheets
- ADI MAX96724 and MAX20086-MAX20089 data sheets; GMSL2 hardware design guide
