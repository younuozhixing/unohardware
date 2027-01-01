# First-article plan (prototype validation, not production)

This answers the fabricator's advice: build the first article with JLCPCB boards and a 3D-printed
enclosure and see whether it does what is expected. The plan splits the six boards into two order
batches, lists the blockers to settle before ordering, and gives the checklist to run once the
first article is in hand.

## 1. Goal and limits

- **What it checks**: the stacked assembly of the three 60 × 40 mm boards (module frame ↔ compute board 1.5 mm, capture board ↔ compute board 4.0 mm,
  adapter card ↔ capture board 3.0 mm), the fit and ID of the 3D-printed enclosure and heat-sink lid, power-up of every rail, FPGA configuration, the camera links,
  the basic CAN / ultrasonic / IMU paths, USB-C and the fan.
- **What it does not check**: EMC (nothing measured), long-term reliability, production yield, exact impedance (the stack-up is not confirmed by the factory), high temperature and humidity.
- This is not a production-ready version; see `docs/en/production-gap-list.md`.

## 2. Order batches

### Batch 1: standard multilayer (order first, low risk)

| Board | Layers / thickness | Size | Special process | Notes |
|---|---|---|---|---|
| `uno_compute` compute board | 8 layers / 1.2 mm | 60 × 40 | ENIG; 103 vias at pads (filled and capped) | main supply + USB-C + radio + flex connector to the accelerator |
| `uno_adp_gmsl` GMSL2 adapter card | 4 layers / 1.0 mm | 60 × 24 | ENIG | 4 × GMSL2 (coax connectors needed) |
| `uno_adp_hdmi` HDMI adapter card | 8 layers / 1.0 mm | 60 × 24 | ENIG; 9 vias in pads | 4 × HDMI |
| `uno_adp_gmsl12` 12-camera GMSL2 card | 8 layers / 1.0 mm | 60 × 24 | ENIG; 8 vias in pads | 12 cameras |

These four have no blind vias: JLCPCB's standard multilayer with resin-plugged and capped vias; set the board type to **FR-4 standard**. **Via option:** these four boards carry through vias under 0.3 mm drill in a land of 0.4 mm or less; JLCPCB requires the **0.15/(0.25/0.3) mm via option, a TG155 laminate and the four-wire low-resistance via test**, surcharged (their CAM repriced the first order on this, 28 Dec 2026; see `用户手册.md` section 3.4). **Confirm the stack-up and impedance first**: the
warnings `make boards` prints show a 100 Ω pair reading 88–90 Ω and a 50 Ω single-ended line 46 Ω at the minimum track, computed for the assumed stack-up; when ordering, send
the stack-up table in the `工艺说明.md` file to JLCPCB, have the factory recompute and confirm the impedance, and if needed recompute the widths for the factory's stack-up before making the Gerbers.

### Batch 2: HDI (JLCPCB's engineers must confirm the stack-up and quote first)

| Board | Layers / thickness | Size | Special process | Notes |
|---|---|---|---|---|
| `uno_som` module frame | 8 layers / 1.2 mm | 60 × 40 | ENIG; 218 × Ø0.125 mm laser + 20 VIPPO | the IMDT module sits on it; mates with the compute board through 2×80-pin |
| `uno_capture` capture board | 12 layers / 1.2 mm | 60 × 40 | ENIG; 284 × Ø0.100 mm laser + 11 VIPPO | FPGA + 10 CAN + 12 ultrasonic + 8 UART + 4 CSI |

These two are third-order HDI (three outer dielectrics, one laser blind via each, stacked); the stack-up is the assumed value in `tools/model.py`,
and the `som` blind vias run from F.Cu to In3.Cu. **Do not pay for them together with batch 1**: have JLCPCB's engineers confirm the stack-up, blind-via process and price first,
then decide whether to order, or order `uno_som` first (it can be inspected for its lands and mating without the module) and leave the 12-layer capture board for last.

### Enclosure (can be made now)

- The STL files `case/uno_case_lid.stl`, `case/uno_case_assembly` and the rest can be sliced and 3D-printed directly (the general adapter-card version; `uno_case_ai*` is the longer version for the AI accelerator card); the manufacturing STEP files are `mechanical/uno_case.step` and `mechanical/uno_case_ai.step`, and the board STEP and DXF/DWG outlines are in `mechanical/` (the enclosure parts have DXF and DWG as well).
- For 3D printing, print the enclosure + heat-sink lid + fan guard (flush finger guard, 1.6 mm) first to check how the boards sit when gripped on the short edges and whether the port openings line up.
- The heat-sink lid and fan are a calculation only (`case/README.md`); measure the temperature rise once the first article is in hand.

## 3. Blockers before ordering

| # | Item | Now | Who |
|---|---|---|---|
| 1 | Third-order HDI stack-up confirmation (three outer dielectric thicknesses, 0.100 / 0.125 mm laser blind vias, stacked vias) | the stack-up is an assumed value, not confirmed by JLCPCB | JLCPCB engineering / the re-opened layout |
| 2 | Impedance recomputation | the target impedance is missed at the minimum track (worst on the capture board: 50 Ω needs 0.058 mm and gives 44 Ω) | recompute once the factory confirms the stack-up |
| 3 | Via-in-pad / blind-via note on the order | the drill file does not mark which holes are in pads; each board's fabrication notes give the count | tick resin plugging + capping as the fabrication notes say when ordering |
| 4 | 2 consigned parts | IMDT IM-SOM-8553 and u-blox MAYA-W261-00B: not stocked by JLCPCB; IMDT supplies the module direct and Digi-Key lists the radio (672-MAYA-W261-00B, see the user manual 5.1). The capture FPGA is now the stocked AMD XC7A100T-2CSG324I (C1521791, 170 at JLCPCB) | buy and send in, or order bare boards only first |
| 5 | 1 short part | F32Q-1A7H1-11060 (capture board 60-pin FFC): LCSC stock 9, five boards need 10; Digi-Key has 609-F32Q-1A7H1-11060CT-ND (cut tape) / TR-ND (reel of 1800). The compute bucks are now the stocked TI TPS54560DDAR (C31966) and the HDMI retimers are back in stock, so neither is short. | top up the FFC by one, then send it with the two consigned module/radio lines before the SMT order |
| 6 | SMT rotation | never checked in JLCPCB's order preview (`ROTATION` table in `tools/kicad.py`); JLCPCB's footprint 0° follows the EIA-481 tape orientation, which need not match KiCad's drawing | check the placement preview before ordering, fix `ROTATION`, re-export the CPL |
| 7 | 3 connector outlines unconfirmed | listed in `compute-board/README.md` | check before buying |
| 8 | No quote | never asked JLCPCB for a quote | ask with the files in `jialichuang/` |
| 9 | AI accelerator carrier not designed | outside this prototype | later |

The order files are in `jialichuang/<board>/` (Gerber zip, JLC BOM, JLC CPL, fabrication notes); check them with
`shasum -a 256 -c SHA256SUMS`; the full bare-board + assembly files are in `fab/release/<board>/`.

## 4. Quantities

- Prototype houses usually start at five pieces: five of each batch-1 board, two enclosure sets (3D printing is cheap; print one spare).
- Set the batch-2 quantity once the HDI quote is in; ordering `uno_som` first is fine too, and ask for `uno_capture` separately.

## 5. Checklist once the first article is in hand

**Before power-up**
- [ ] Visual check: BGA / connector soldering (the FPGA and module frame need a pick-and-place machine; hand soldering is not advised), vias in pads not proud.
- [ ] Resistance of every rail to ground (+5V, +3V3, +1V8, +1V0, +1V2, VCAM, VPH_PWR, VBAT).

**Power-up and supply**
- [ ] 24 V (within 18–36 V) to the compute board: fuse, ideal diode and TVS behave, the three bucks output VCAM 12 V / VPH_PWR 3.8 V / +5 V / +3V3 and their ripple (the supply-copper warning points in section 3.5 of the production gap list).
- [ ] VBUS over USB-C; the temperature rise with fan and heat-sink lid fitted (the thermal model in `case/README.md`).

**Digital and links**
- [ ] With the module frame mated to the compute board, does the module boot (the system image is built separately in `src/os/`, outside this prototype).
- [ ] FPGA configuration done (`CFG_DONE`), SPI ID read back (the driver in `src/` can be a reference).
- [ ] Cameras: adapter card ↔ capture board CSI / GMSL path (camera modules needed); 5 V / 12 V power and current limit on every channel.
- [ ] CAN (10 channels) loopback, ultrasonic trigger / echo (12 channels), UART (8 channels), IMU / barometer / magnetometer (I²C / SPI).
- [ ] USB-C data, the radio module (needs the consigned MAYA-W2).

**Mechanical**
- [ ] Three boards + adapter card in the 3D-printed enclosure: grip on the short edges, the 1.5 / 3.0 / 4.0 mm gaps between layers, port openings aligned, heat-sink lid touching the board surface.
- [ ] Compare the appearance and ID with `case/uno_case_dimensions.png`; measure in CAD against `mechanical/*-outline.dxf` / `.dwg` (board outlines) and `mechanical/uno_case*-outline.dxf` / `.dwg` (enclosure top view).

**Record**
- [ ] Write down every result and feed it back into the re-opened production design input (in particular which WARNs show up as problems on the first article).
