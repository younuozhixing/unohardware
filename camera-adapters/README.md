# Camera adapter cards (URS F-06)

Two interchangeable cards plug into J2 on the capture board (Hirose DF40 60-pin, 3.0 mm stack). Both present four 2-lane CSI-2 ports, so the FPGA design does not change between them. Source: `tools/adapters.py`.

Common to both:

- An I2C EEPROM (ST M24C02) on camera I2C bus 0 identifies the card; a link to ground tells the FPGA a card is present. Its address is 0x57 so it cannot clash with a camera EEPROM at 0x50, and it is write-protected unless the `EE_WC` pad is grounded.
- Camera power (VCAM) is soldered to two pads on the card. It does not come through the capture board.
- Same two M2 holes as the rest of the stack. Neither card is routed.

## ADP-H: HDMI cable, up to 1 m (47.5 x 24 mm)

`kicad/uno_adp_hdmi.kicad_pcb`, 65 parts.

- Four Micro-HDMI sockets (Molex 46765), two at each short end.
- One TI SN65DPHY440SS retimer per port. The camera-end board carries the same chip.
- The cable's pairs carry the CSI clock and two data lanes; I2C runs on the DDC wires and camera power on the 5 V pin.
- A TI TCA9546A multiplexer gives each camera its own I2C segment.
- Every cable line (three pairs and I2C per port) has a TI TPD4E05U06 ESD array next to the socket.
- Each camera has its own TI TPS2553 power switch on the bottom side, limited to about 0.5 A. A short in one cable does not take down the others. The switches turn on with the capture board's 3.3 V; their shared fault output is on a test pad. **VCAM must be 5 V** (6.5 V is the switches' limit).

**The card is 24 mm wide, not 18 mm.** Four sockets and the two screw holes do not fit in 18 mm. It stays inside the 47.5 x 34 mm footprint but now overlaps the capture board's flat-cable connectors by 1.75 mm on each side, 3 mm above the board. Check that clearance against the connector height and its locking flap.

Limits:

- Two lanes per camera only (an HDMI cable has four pairs). That is enough for 1080p30 RAW10.
- These sockets are not HDMI. Label them: a display plugged in by mistake could be damaged.
- HDMI bridge chips were rejected because they pass only RGB/YUV, not RAW10.

## ADP-G: GMSL2, over 1 m (47.5 x 18 mm plus connector)

`kicad/uno_adp_gmsl.kicad_pcb`, 59 parts. VCAM is 3 to 15 V here (12 V assumed).

- ADI MAX96724 quad deserializer in 4 x 2-lane mode, with its crystal, 1.0 V buck and 1.2 V LDO.
- ADI MAX20087 camera power protector: per-camera current limit and I2C readback (also serves URS F-09).
- Power-over-coax inductor and coupling network per port.

Not in the board file: the quad mini-FAKRA connector (Amphenol RF FM4-NCRP-PCB-1). No footprint was found; a 14 x 26 mm area that overhangs one short end is reserved. The four coax nets end at the coupling capacitors until it is added.

## Open items

1. Mini-FAKRA footprint.
2. Power-over-coax inductor values and count, the MAX96724 strap resistors and the MAX20087 current-set resistor. They are placeholders; take them from the ADI data sheets and GMSL2 hardware guide.
3. MAX96724 lane-to-port order in 4 x 2-lane mode and both ADI exposed-pad sizes.
4. Micro-HDMI socket position relative to the board edge.
5. Camera-end board for ADP-H, with the camera supplier.
6. Camera current on ADP-H: the HDMI 5 V contact and cable wire are thin. Check the socket's contact rating and the cable drop against the camera's draw before raising the 0.5 A limit.
7. The ST M24C02 and TI TPD4E05U06 data sheets were not read; their pinouts come from KiCad's symbols.

## Sources

- TI SN65DPHY440SS, TCA9546A data sheets
- ADI MAX96724 and MAX20086-MAX20089 data sheets; GMSL2 hardware design guide
