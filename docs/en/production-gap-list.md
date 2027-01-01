# Production gap list and reply to the fabricator's review

This note answers the fabricator's / reviewer's comments on the UNO hardware (six boards and the
enclosure): first each comment is checked against the repository, then the gaps between a
"prototype that can be built" and "a production-standard design" are listed by category, and
finally what this repository offers as input when the design is re-opened. Every figure comes from
generated files in the repository (`si_report.md`, `routed/`, `fab/release/`, `jialichuang/`); none
is an outside inference.

## 1. The comments, checked one by one

| Comment | Verdict | Evidence |
|---|---|---|
| Track width and spacing are non-standard | **Mostly true.** The design sits at the edge of JLCPCB's published capability: 0.09 mm track and space on the multilayer boards; `uno_capture` and `uno_som` use 0.075 mm tracks with 0.100 / 0.125 mm blind vias, which is third-order HDI. The rules are explicit and KiCad reports 0 violations; the EasyEDA report predates this revision, but it is a **zero-margin design**, not a production practice | `tools/kicad.py` `rules()`; the README section "Fabrication is aimed at JLCPCB" |
| Layer stack | **True.** `uno_capture` has 12 layers and `uno_som` 8 layers with blind vias (F.Cu–In3.Cu); the stack-up is an **assumed value** in `tools/model.py`, not confirmed by JLCPCB's engineers. The 12 layers are the capture board (FPGA); the compute board `uno_compute` has 8 | `jialichuang/uno_capture/uno_capture_工艺说明.md`, stack-up and blind-via note |
| Differential pairs | **Partly true.** The pairs are defined and length-matched (capture board 14/14 pairs, HDMI 24/24, compute 22/22, skew ≤0.15 mm), but none of the 75 pairs on the 8-layer boards is coupled side by side for 80% of its length (0–75%); the impedance is met by running half-width single-ended lines on either side, so common-mode rejection is weaker than a true differential pair | `si_report.md` "The pairs of the 8-layer boards are not coupled" |
| EMC protection | **True.** Component-level protection exists (battery-input TVS, ESD on USB/CAN/ultrasonic/IMU/cameras, camera 5 V current-limit switches); system-level protection does not: no input EMI filter, no shield or chassis-ground strategy, no EMC pre-test plan | Section 3.4 |
| Power design | **Partly true.** The architecture is complete (24 V input → fuse → ideal diode → TVS → three 65 V bucks and so on), but the audit raises 12 RAIL + 2 RAIL_BRANCH warnings (some rails neck down at 9–26 K rise), and there is no loop-stability or load-transient simulation and no measured temperature rise | Section 3.5 |
| The schematics could never be opened | **True before**: the repository had **no schematics** (the old `原理图/` directory held the Specctra `.dsn` files for Freerouting, not schematics; that directory is now `router/`). **This revision adds** generated schematics that can be reviewed, see section 2 | Section 2 |
| The 3D appearance / ID is fine | Agreed. The enclosure STL/STEP files are generated and can be 3D-printed to check the fit | `case/` |
| The boards and the mechanical parts have no .dwg and .step | **Added**: STEP files for the six boards and the enclosure, board-outline DXF/DWG and enclosure-part DXF/DWG are in `mechanical/` (written by `make mech`). The DWG is a real binary DWG R2000 (AutoCAD 2000 and later open it directly), converted from the DXF with GNU LibreDWG `dxf2dwg` and round-trip checked; see `mechanical/README.md` | `mechanical/` |
| Build a prototype first; re-open the design for production | Agreed; see section 4 and the first-article plan (`docs/en/first-article-plan.md`) | — |

One correction: the comment speaks of "the 12-layer core board"; precisely it is **the capture board `uno_capture` that has 12 layers**. The compute board `uno_compute` and the module frame `uno_som` both have 8 layers (the module frame with blind vias).

## 2. Added in this revision: reviewable schematics

`make boards` now generates a set of KiCad 10 schematics for every board (`tools/schematic.py`):

- `<board>/kicad/<slug>.kicad_sch`: the root sheet, one sheet symbol per functional page;
- `<board>/kicad/<slug>_NN_<page>.kicad_sch`: one page per function on each board (Power, Decoupling, Connectors,
  FPGA/Module, Cameras, CAN, Ultrasonic, Serial, Sensors, USB, PCIe, Wireless, Control, and so on);
- `<board>/kicad/<slug>_schematic.pdf`: the combined PDF, readable without KiCad.

The drawing follows KiCad conventions: parts are boxes, **pin names (the net the pin is on, or NC) inside the box, pin numbers outside**;
two-pin passives use the standard glyphs (resistor rectangle, capacitor plates, ferrite/inductor with a slash, LED diode triangle);
GND and the supply rails use **KiCad power symbols** (the GND ground symbol, arrows for the rails) rather than text labels, with one PWR_FLAG per
supply net so ERC sees it driven; other pins sit on global net labels and open pins carry an NC cross. Connections are merged across pages by name.
**The netlist round trip is part of `make boards`**: `kicad-cli sch export netlist` exports the schematic netlist and compares it
with the board's `b.nets()` net by net and pin by pin; any difference fails the build (all six boards agree today).
`kicad-cli sch erc` leaves only configuration notes about the `uno` symbol library not being registered in the project library table; there are no connectivity errors and no undriven-power warnings.

**Be clear about what this is**: a **block-diagram netlist drawing** derived from the same `Board` as the PCB, not a schematic an engineer
"captured" in an EDA tool. It proves the layout connects what the generator intended; it **cannot** catch a mistake in the generator's own intent, nor
replace a human schematic review. A production-standard design still needs a hand-drawn schematic.

## 3. Production gap list

### 3.1 Design source and flow

| Gap | What it means |
|---|---|
| The schematic is not an independent design input | Schematic and PCB share one source (`tools/*.py`); no hand-drawn schematic → the design intent cannot be cross-checked |
| Autorouting plus a path search, not an engineer's layout | The README says it plainly: "an autorouter's work followed by a path search, not a layout engineer's"; routing the same board again can give a different result |
| No layout-engineer review | `si_report.md` says it: "no layout engineer has reviewed these boards"; each of the 679 WARNs is a margin loss nobody has judged |
| Open items | Three connector outlines on the module board are unconfirmed; IMDT's A195 power-detect pin is unanswered; the module height comes from a 3D model; the AI accelerator carrier and flex are not designed (`compute-board/README.md`) |

### 3.2 Fabrication and stack-up

- **Track and space at the edge of JLCPCB's capability**: 0.09/0.09 mm on the multilayer boards; 0.075 mm on the HDI boards.
- **The stack-up is an assumption**: the 0.100 / 0.125 mm blind vias of `uno_capture` (12 layers) and `uno_som` (8 layers) need all three outer
  dielectrics thin enough, which means **third-order HDI, three stacked laser vias**, the most expensive class in JLCPCB's list; JLCPCB's engineers must confirm the stack-up.
- **Stack-up materials**: the defaults in JLCPCB's impedance calculator are Nanya NP-155F for 4–8 layers and Shengyi S1000-2M above 8 layers (the Dk is an equivalent back-calculated from measurements, close to the Er 4.2 assumed here); copper is fixed at 1 oz on the outer layers and 0.5 oz / 1 oz on the inner layers (2 oz on request); this design assumes 1 oz on every layer, so the inner layers must be ordered as 1 oz.
- **Impedance is computed for the assumed stack-up**: the track-width warnings `make boards` prints show that at the minimum track the target impedance is missed, for example
  50 Ω on 12 layers, 1.2 mm needs 0.058 mm and gives 44 Ω, an 85 Ω/90 Ω pair gives 82 Ω; a 100 Ω pair on 8 layers, 1 mm gives 88–90 Ω.
  Before production the widths must be recomputed for the stack-up the factory confirms (or the stack-up changed).
- **Vias in pads / blind vias must be stated on the order**: the drill file does not mark which holes are in pads. Vias "filled and capped, or blind" per board:
  counting each laser shot separately: capture 295, module frame 238, compute 102, 12-camera card 8, HDMI 9, GMSL 7.
- Above six layers JLCPCB does not offer HASL; every board is ENIG. The 0.25 mm BGA pads need ENIG too.
- The previous EasyEDA report predates this route. Ask CAM to review all three laser files and the stacks.

### 3.3 Signal integrity (0 FAIL, 679 WARN)

**Added in this revision, return vias**: `return_vias()` in `tools/route.py` (run automatically by `finish()` at the end of routing, and on its own with
`route.py --returns <board>`) takes every via that changes layer between two GND reference planes and, within 1 mm, finds the nearest spot that is
clear of other nets' copper and drills and inside both GND pours, and adds a GND return via there. 33 were added
(capture 2, compute 10, module frame 4, GMSL card 8, 12-camera card 6, HDMI card 3); KiCad rule check is still 0 violations and 0 unrouted on all six boards;
STITCH 119 → 85 → 69, total WARN 811 → 777 → 735 → 679 (after the capture and compute boards were routed again on 28 Dec). Layer changes between different reference planes (GND to a supply plane) are left to the stitching
capacitance and were not touched; dense fan-out areas where no via fits within 1 mm were not touched either.

The numbers below are from "Findings by kind" in `si_report.md` (each finding counts once; several findings on one net count separately,
679 in total). The previous version of this table counted by net (492 in total), which did not match the 811 in the heading; it now uses the report's count.

| Kind | Count | Meaning | Before production |
|---|---|---|---|
| REF_VOID | 84 | a track crosses a void in its reference plane | must change: return-path continuity |
| STITCH | 85 | no return via within 1 mm of a reference-plane change | 33 GND return vias added in this revision (119 → 85); of the 85 left, 26 are between GND and a supply plane (capture board 24, module frame 2) and need stitching capacitors; 59 sit in dense fan-out areas where no via fits within 1 mm and need rerouting |
| VIA_ALONE | 220 | a via on one side of a differential pair with none within 1 mm on the other | must change: vias in pairs (the other side has to be rerouted) |
| VIA_COUNT | 31 | different via counts on the P and N of a pair | must change: symmetry |
| UNCOUPLED | 76 | coupled length of a pair under 80% | must change: reroute as true differential pairs |
| UNCOUPLED_RUN | 53 | a single uncoupled run longer than 5 mm | as above |
| WIDTH | 81 | track width more than 5% off its class width | reroute to the new class widths after the stack-up is recomputed |
| Z / Z_PARTS | 26 / 10 | mean impedance or a partial length more than ±10% off | recheck after the stack-up is confirmed and the impedance recomputed |
| RAIL / RAIL_BRANCH / RAIL_OPEN | 12 / 2 / 1 | supply copper rise above 10 K at the budgeted current / a supply path the audit could not follow | wider / more vias (section 3.5) |
| REF_POWER / IN_PLANE | 6 / 2 | referenced to a supply plane only / track routed inside a plane layer | change after review |
| SKEW_DELAY | 6 | intra-pair delay skew above 5% UI | equal length is not equal delay; retune for the layer's propagation speed |

By board (WARN findings; see `si_report.md` and `routed/si.csv`): `uno_capture` 112,
`uno_compute` 150, `uno_som` 146, `uno_adp_hdmi` 147, `uno_adp_gmsl12` 100,
`uno_adp_gmsl` 24. The audit itself is an estimate from IPC formulas (IPC-2141 / IPC-2221), not a field solve; the GMSL2 channels have their own
S-parameter pre-simulation under `sim/`, which meets ADI's channel template.

### 3.4 EMC / ESD

Present (component level):

- Battery input: fuse (Littelfuse 0451007.MRL) → ideal diode → TVS36;
- USB-C: 3× ESD4 arrays (super-speed pairs, CC); HDMI card: 8× ESD4, every camera line has one;
- Capture board: 10× CAN_ESD + CAN termination, 5× ESD8 (ultrasonic, GPIO, IMU/sensor), series resistors on every line;
- Adapter cards: an independent current-limited 5 V switch per camera (TPS2553); the GMSL cards carry PoC protection.

Missing (system level):

- common-mode / differential-mode EMI filtering at the 24 V input (a TVS only, no π filter or common-mode choke);
- a strategy and attachment points for chassis ground, shielding and heat-sink grounding;
- common-mode suppression and filter placement argued for the external cables (CAN, RS-232/485, ultrasonic, camera coax);
- a **pre-test plan and rework margin** for ESD / EFT / surge / radiated emission / conducted emission (nothing has been measured yet);
- no EMC simulation or design-rule review record.

**Added in this revision**, `docs/en/emc-pretest-plan.md`: the protection already on the boards, the standards that apply by product position (automotive / industrial),
the port and cable list, system-level protection advice (24 V input π filter and common-mode choke, chassis ground / shield / heat-sink-lid grounding, cable
common-mode suppression and filter placement — design advice for the re-opened design; no board was changed in this revision), a staged pre-test plan with pass criteria,
a rework log template and a risk forecast. **Note that it is a plan only**: no EMC test or simulation exists, and this revision has no 24 V
input EMI filter and no 24 V load-dump protection, so the first-article pre-test is expected to exceed several limits.

### 3.5 Power

- Architecture: 24 V (18–36 V) → fuse → ideal diode → TVS → 3× 60 V buck (TI TPS54560DDAR, 65 V absolute maximum; 12 V cameras, 3.8 V module, +5 V and so on)
  → second-stage buck/LDO; VBUS has a current-limit switch; every camera has its own current-limit switch. High-current paths are declared as pours with vias placed before routing.
- Supply-copper rise read by the audit (28 Dec routing): compute board VBAT 11 K, VBAT_F 12 K, VBAT_P 14 K, VBUS 9 K, VCAM 9 K, VPH_PWR 20 K (warning);
  capture board VCAM 27 K (warning; the two FAILs, +5V and +5V_SENS, are fixed at 11 K and within budget);
  12-camera card VCAM 16 K, +1V8 14 K; HDMI card 3-camera 5 V branches 15–26 K; module frame P3 branch 12 K;
  several more branch warnings — all within the 30 K limit, but the margin is for an engineer to judge.
- Missing: loop stability (Bode plot), load transients, measured efficiency and temperature rise, the full 18–36 V battery range and fuse selection verified,
  power-up sequencing verified.

### 3.6 Mechanical and ID

- Outline 60 × 40 mm for three boards + 60 × 24 mm adapter cards; enclosure 67.3 × 43.7 × 36.6 mm (108 cm³), with a 30 mm fan,
  a finned heat-sink lid and a flush finger guard; no mounting holes, the boards are gripped by the enclosure on their short edges.
- The enclosure is modelled in parametric OpenSCAD; STL and STEP (`case/*.step`, `mechanical/uno_case*.step`) are generated, so **3D printing can check the assembly and the ID directly**; board STEP and outline DXF are in `mechanical/`.
- Needed for production: injection-moulding / CNC DFM, tolerance chain, measured thermal performance (the thermal figure is a model, not a measurement), enclosure material and flammability rating.

### 3.7 Supply and order blockers

| Item | State |
|---|---|
| 2 consigned parts | IMDT IM-SOM-8553 (compute module, direct from IMDT) and u-blox MAYA-W261-00B (radio) — not stocked by JLCPCB, to be bought and sent in; Digi-Key lists the radio (672-MAYA-W261-00B), stock and lead time by quote. The capture-board FPGA is no longer consigned: the Lattice LFCPNX-100-9CBG256I (the whole 256-ball family is out of stock) was replaced on 27 Dec by the AMD XC7A100T-2CSG324I (C1521791, 170 in stock at JLCPCB) |
| 1 short part | capture board 60-pin FFC (Amphenol F32Q-1A7H1-11060): LCSC stock 9, five boards need 10; Digi-Key lists it too (609-F32Q-1A7H1-11060CT-ND cut tape / TR-ND full reel of 1800), one more is required. The compute-board bucks are now the stocked TI TPS54560DDAR (C31966, stock 22821 on 27 Dec; replaces the LM65645SRZTRQ1, of which one piece was left) and the HDMI retimers (TI SN65DPHY440SSRHRR) are back in stock (C2652790, 3139). The 402 ohm and 45.3 kohm resistor shortages were closed with verified same-value 0201 drop-ins C473664 and C166189. |
| SMT rotation | never checked in JLCPCB's placement preview (`ROTATION` table in `tools/kicad.py`); JLCPCB's footprint 0° follows the EIA-481 tape orientation, which need not match KiCad's drawing; only the order preview can check each part |
| Quote | never asked for; `tools/prices.csv` is a hand-kept distributor price list |
| JLCPCB order pack | `jialichuang/` is split by board (Gerber zip, JLC BOM, JLC CPL, fabrication notes), checked by `MANIFEST.csv` + `SHA256SUMS` |

## 4. The recommended path

1. **Build the first-article prototype first** (see `docs/en/first-article-plan.md`): 3D-printed enclosure + JLCPCB boards, to verify the
   dimensions and fit, power-up and basic function. This step does not aim at production figures.
2. **Re-open the design for production** and follow the standard flow: hand-drawn schematic → review → hand layout and routing → stack-up and impedance recomputed by the factory →
   EMC pre-test → pilot run. This repository is the **input** to that: the verified netlist, FPGA ball/pin plan,
   BOM and LCSC part numbers, stack-up starting point, mechanical STEP/STL, pre-simulation results, drivers and FPGA logic (`src/`, `rtl/`, `daemon/`).
3. Hand-off list:
   - per board: `<board>/kicad/` project and schematic PDF, `<board>_nets.csv`, `<board>_bom.csv`,
     `<board>_JLC_BOM.csv` / `_JLC_CPL.csv`, `fab/release/<board>/` (Gerbers, drill, ODB, STEP, README);
   - reports: `si_report.md`, `audit.md`, `open_pins.csv`, `routed/status.csv`, `routed/pairs.csv`, `bom_analysis.md`;
   - mechanical: `mechanical/` (STEP for the six boards and the enclosure, board outlines and enclosure parts as DXF and DWG; see `mechanical/README.md`); `case/*.stl`, `case/*.step`, `case/README.md`;
   - EMC: `docs/en/emc-pretest-plan.md` (pre-test path, system-level protection advice, rework log template);
   - simulation: `sim/`, `sim_report.md`, and the channel-template results in `sim_report.md`.
