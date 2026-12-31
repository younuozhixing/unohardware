# uno_adp_gmsl12: 工艺说明 / prototype CAM review

8 层，1 mm，内外层均 1 oz，沉金、绿油。普通多层通孔板，盘中孔树脂塞孔并电镀盖帽。请先确认叠层与阻抗。下单时板材类型选「FR-4 普通板」。本板有 487 个过孔内径 < 0.3 mm、外径 ≤ 0.4 mm：嘉立创要求下单时选 0.15/(外径 0.25/0.3) mm 过孔选项、板材选 TG155，并勾选「四线低阻过孔全测」（会加收费用）；或把过孔改到 ≥ 0.3/0.4 mm 重新下单，但 0.4 mm 间距 DF40 连接器的盘中孔只能保持现尺寸。
本包供首件工程审核，非量产放行。未获嘉立创工程确认前请勿投产。

Built from `routed/uno_adp_gmsl12.kicad_pcb`, which passes every gate in `tools/fab_release.py`:
no unconnected nets, no rule-check error, every differential pair matched or waived, the
DFM checks below, and no FAIL in the signal- and power-integrity audit (`make si`). The exact
command that wrote this directory is `make release`.

## What the board was checked against

| Check | Limit |
|---|---|
| Copper from board edge | 0.25 mm |
| Track / space design floor | 0.09 mm multilayer |
| Pad to track design floor | 0.09 mm; review gaps below 0.10 mm with CAM |
| Via and pad annular ring | >= 0.05 mm |
| Drill diameter | 0.15 to 6.3 mm through; HDI laser 0.075 to 0.125 mm |
| Solder-mask sliver | >= 0.1 mm |
| Smallest pasted pad | 0.15 mm |
| Differential-pair skew | <= 0.15 mm |

**These are assumed fabricator capabilities, not a quotation.** Send this table to the fabricator
with the archive and have them confirm it before the order is placed; if their minimum annular
ring or drill is larger, change the constants in `tools/fab_release.py` and re-run.

## Stack-up

| Layer | Role | Thickness (mm) |
|---|---|---|
| F.Cu | signal, 1 oz | 0.035 |
| prepreg | Er 4.2 | 0.07 |
| In1.Cu | ground plane, 1 oz | 0.035 |
| core | FR-4 | 0.116 |
| In2.Cu | signal, 1 oz | 0.035 |
| core | FR-4 | 0.116 |
| In3.Cu | signal, 1 oz | 0.035 |
| core | FR-4 | 0.116 |
| In4.Cu | VCAM plane, 1 oz | 0.035 |
| core | FR-4 | 0.116 |
| In5.Cu | signal, 1 oz | 0.035 |
| core | FR-4 | 0.116 |
| In6.Cu | ground plane, 1 oz | 0.035 |
| prepreg | Er 4.2 | 0.07 |
| B.Cu | signal, 1 oz | 0.035 |

## Vias

| Kind | Count |
|---|---|
| through, 0.25 mm land, 0.15 mm drill | 46 |
| through, 0.25 mm land, 0.15 mm drill, filled and capped | 6 |
| through, 0.28 mm land, 0.15 mm drill | 435 |
| through, 0.45 mm land, 0.2 mm drill | 15 |
| through, 0.45 mm land, 0.2 mm drill, filled and capped | 2 |

**8 of these are filled and capped, or blind: say so on the order.** The drill files do not.

## Files

| File | What it is |
|---|---|
| `uno_adp_gmsl12-*.gtl` ... | copper, one file per layer, plus mask, paste, silk and the board edge |
| `uno_adp_gmsl12-*.drl` | Excellon PTH, NPTH |
| `uno_adp_gmsl12-job.gbrjob` | the Gerber job file: layer order and stack reference |
| `uno_adp_gmsl12_gerbers.zip` | Gerbers and all drill files; keep the ZIP intact |
| `uno_adp_gmsl12_JLC_BOM.csv` | 嘉立创's SMT bill of materials: Comment, Designator, Footprint, LCSC Part # |
| `uno_adp_gmsl12_JLC_CPL.csv` | 嘉立创's placement file, the parts of that BOM only |
| `uno_adp_gmsl12_pos.csv` | pick-and-place as KiCad writes it, millimetres, drill-file origin |
| `uno_adp_gmsl12.step`, `uno_adp_gmsl12.xml` | 3D model and IPC-2581 netlist |
| `uno_adp_gmsl12.odb` | ODB++, if the export produced it |
| `drc.json` | the rule-check report the board passed |
| `release_manifest.json` | SHA-256 provenance binding this packet to the routed source |

## Bill of materials

Every line has a manufacturer part number and a checked land pattern.

### Supply at 嘉立创

These lines need attention before the SMT order; every other fitted line is placed from 嘉立创's stock.

| Part | Qty per board | 立创 part | Stock | What to do |
|---|---|---|---|---|
| ADI MAX96724GTN/VY+ | 3 | C18198080 | 21 | covers this order of 5 boards, but under 20 orders' worth is left |
| ADI MAX20087ATPB/VY+ | 1 | C3216884 | 10 | covers this order of 5 boards, but under 20 orders' worth is left |

## Ordering at 嘉立创 (JLCPCB)

- **PCB:** upload only the board's Gerber ZIP. The table uses design assumptions based on
  [嘉立创's capability page](https://www.jlc.com/portal/vtechnology.html). Request approval for
  fine-pitch pad clearances and for the exact stack before committing to a build.
- **Board type (板材类型):** select **FR-4 standard multilayer (FR-4 普通板)**.
- **Small vias:** 487 through vias have a drill under 0.3 mm in a land of 0.4 mm or less (52 x 0.15/0.25 mm, 435 x 0.15/0.28 mm drill/land). 嘉立创's CAM
  requires the **0.15/(0.25/0.3) mm via option, a TG155 laminate and the four-wire low-resistance
  via test** for them, at extra cost (feedback, 28 Dec 2026). Re-ordering with 0.3/0.4 mm vias is
  not possible here: the 0.4 mm-pitch DF40 links take only the 0.25-0.28 mm in-pad via.
- **Plugging:** on 6 or more layers 嘉立创 plugs vias with resin and caps them by default. The
  filled and capped vias in the table are the ones inside pads; the drill file cannot say so.
- **Finish and mask:** ENIG (沉金). 嘉立创 does not tin boards of six layers or more, and asks for
  ENIG wherever a BGA land is 0.25 mm or smaller. Solder mask green, red, yellow, blue or
  purple: its smallest mask bridge is 0.10 mm in those and 0.13 mm in black or white, and the
  boards are checked at 0.10 mm.
- **Cost drivers:** 嘉立创 lists the 0.15 mm drill as non-standard and expensive; every board but
  the 4-layer card uses it.
- **Controlled impedance:** the pair and line widths in `uno_adp_gmsl12.kicad_dru` were computed for the
  stack-up in this README (dielectric heights, Er 4.2). 嘉立创's impedance calculator offers its own
  structures; choose the one whose dielectric heights are closest, then check the widths it gives
  against these, and re-run `make boards` from a corrected `tools/model.py` `IMPEDANCE` if they
  differ by more than a few ohms. Its default board materials are 南亚 NP-155F for 4 to 8 layers and
  生益 S1000-2M for more than 8 (their Dk is an effective value back-calculated from measurement,
  close to the Er 4.2 assumed here). Copper is fixed at 1 oz on the outer layers; the inner layers
  **must also be ordered at 1 oz** (the order form offers a lighter inner weight, which would halve
  the copper this stack-up and its widths assume; 2 oz on request). Tick impedance control (+/-10 %,
  the audit's WARN limit) on the order.
- **Assembly:** upload `uno_adp_gmsl12_JLC_BOM.csv` and `uno_adp_gmsl12_JLC_CPL.csv`. Every line 嘉立创 stocks
  carries its 立创商城 part number (`tools/lcsc.csv`; `make lcsc` re-reads the stock). Both sides
  are populated and the smallest parts are 0201, so order the standard (not economic) SMT
  service, both sides. **Check every part's orientation in 嘉立创's placement preview before
  paying:** the rotations are KiCad's, and 嘉立创's library holds some packages a quarter or half
  turn from KiCad's drawing: its 0 degrees is defined by the EIA-481 tape orientation (its 0-degree
  footprint standard), not by KiCad's. A correction found there goes in `ROTATION` in `tools/kicad.py`.

## Still the buyer's job

This is a local design check, not factory acceptance or a purchase order:
the finish and mask colour above are chosen on 嘉立创's order form, not written in any file. The board has been through an
autorouter and a rule check, not a layout engineer: controlled-impedance pairs are length-matched,
and an automated impedance, coupling, return-path, via and supply-copper audit (`make si`,
si_report.md) is a release gate: this board has no FAIL in it and 100 WARN, each a loss of
margin that an engineer has to judge and none of them resolved here. The audit is an estimate from
geometry, not a field solve, and no layout engineer has reviewed the board; nothing has been built
or measured.
