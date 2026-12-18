# uno_capture: order pack (工艺说明)

Built from `routed/uno_capture.kicad_pcb`, which passes every gate in `tools/fab_release.py`:
no unconnected nets, no rule-check error, every differential pair matched or waived, the
DFM checks below, and no FAIL in the signal- and power-integrity audit (`make si`). The exact
command that wrote this directory is `make release`.

The last two connections, CAN9_H and CAN8_T at the CAN termination row, are closed: the close's
rip search re-routed the nets in the way (+1V8, the CSI clock and data sides, CAN and CFG lines)
and kept each step only where the rule check stayed clean and the open count fell. The hand-finish
list and the hand-off notes from when they were open are kept in `hand-finish-record/`, beside the
previous route's history; nothing there is an order.


## What the board was checked against

| Check | Limit |
|---|---|
| Copper from board edge | 0.25 mm |
| Via and pad annular ring | >= 0.05 mm |
| Drill diameter | 0.15 to 6.3 mm (blind vias 0.075 mm on the HDI boards) |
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
| core | FR-4 | 0.0711111 |
| In2.Cu | signal, 1 oz | 0.035 |
| core | FR-4 | 0.0711111 |
| In3.Cu | signal, 1 oz | 0.035 |
| core | FR-4 | 0.0711111 |
| In4.Cu | ground plane, 1 oz | 0.035 |
| core | FR-4 | 0.0711111 |
| In5.Cu | signal, 1 oz | 0.035 |
| core | FR-4 | 0.0711111 |
| In6.Cu | signal, 1 oz | 0.035 |
| core | FR-4 | 0.0711111 |
| In7.Cu | ground plane, 1 oz | 0.035 |
| core | FR-4 | 0.0711111 |
| In8.Cu | signal, 1 oz | 0.035 |
| core | FR-4 | 0.0711111 |
| In9.Cu | signal, 1 oz | 0.035 |
| core | FR-4 | 0.0711111 |
| In10.Cu | signal, 1 oz | 0.035 |
| prepreg | Er 4.2 | 0.07 |
| B.Cu | signal, 1 oz | 0.035 |

## Vias

| Kind | Count |
|---|---|
| blind F.Cu to In3.Cu, 0.25 mm land, 0.15 mm drill | 74 |
| blind F.Cu to In3.Cu, 0.25 mm land, 0.15 mm drill, filled and capped | 40 |
| through, 0.25 mm land, 0.15 mm drill | 990 |
| through, 0.25 mm land, 0.15 mm drill, filled and capped | 5 |
| through, 0.45 mm land, 0.2 mm drill | 37 |
| through, 0.45 mm land, 0.2 mm drill, filled and capped | 1 |

**120 of these are filled and capped, or blind: say so on the order.** The drill files do not.

## Files

| File | What it is |
|---|---|
| `uno_capture-*.gtl` ... | copper, one file per layer, plus mask, paste, silk and the board edge |
| `uno_capture-PTH.drl`, `uno_capture-NPTH.drl` | plated and non-plated drill files, Excellon |
| `uno_capture-job.gbrjob` | the Gerber job file: layer order and stack reference |
| `uno_capture_gerbers.zip` | the gerbers and both drill files, as 嘉立创's PCB order takes them |
| `uno_capture_JLC_BOM.csv` | 嘉立创's SMT bill of materials: Comment, Designator, Footprint, LCSC Part # |
| `uno_capture_JLC_CPL.csv` | 嘉立创's placement file, the parts of that BOM only |
| `uno_capture_pos.csv` | pick-and-place as KiCad writes it, millimetres, drill-file origin |
| `uno_capture.step`, `uno_capture.xml` | 3D model and IPC-2581 netlist |
| `uno_capture.odb` | ODB++, if the export produced it |
| `drc.json` | the rule-check report the board passed |

## Bill of materials

Every line has a manufacturer part number and a checked land pattern.

### Supply at 嘉立创

These lines need attention before the SMT order; every other fitted line is placed from 嘉立创's stock.

| Part | Qty per board | 立创 part | Stock | What to do |
|---|---|---|---|---|
| TI ESD2CAN24DCKRQ1 | 10 | C7469913 | 756 | covers this order of 5 boards, but under 20 orders' worth is left |
| Amphenol F32Q-1A7H1-11060 | 2 | C3169740 | 9 | stock does not cover 5 boards |
| TI TCAN1046AVDYYRQ1 | 5 | C3233845 | 234 | covers this order of 5 boards, but under 20 orders' worth is left |
| TI SN74LV8T245RKSR | 4 | C20345800 | 20 | covers this order of 5 boards, but under 20 orders' worth is left |
| Lattice LFCPNX-100-9CBG256I | 1 | - | 0 | not stocked: buy it and send it in (客供料) before the SMT order. not stocked, as the whole 256-ball family is at 嘉立创: bought from a Lattice distributor and consigned |

## Ordering at 嘉立创 (JLCPCB)

- **PCB:** upload the Gerbers and both drill files (or the whole directory zipped). The numbers in
  the table above are 嘉立创's published capability for multilayer FR4, read on 29 Nov 2026 from
  `jlc.com/portal/vtechnology.html`: 0.09 mm track and space, 0.15 mm drill in a 0.25 mm land,
  0.20 mm between hole edges, 0.45 mm between two plug-in holes, 0.20 mm from copper to a
  routed edge.
- **Plugging:** on 6 or more layers 嘉立创 plugs vias with resin and caps them by default. The
  filled and capped vias in the table are the ones inside pads; the drill file cannot say so.
- **HDI:** `uno_capture` and `uno_som` carry blind F.Cu-to-In3.Cu vias, 0.15 mm in a 0.25 mm
  land. 嘉立创's HDI service makes blind vias by laser, 0.075 to 0.15 mm, plated shut, one
  dielectric at a time, on boards of one to three build-up steps (一二三阶; read 30 Nov 2026). A
  via from F.Cu to In3.Cu crosses three dielectrics, so these two are **third-order (三阶) boards:
  three stacked laser vias**, not one mechanical drill. Say so on the order, and have 嘉立创's
  engineers confirm the stack-up: each of the three outer dielectrics has to be thin enough for
  a 0.15 mm laser via, which the stack-up in this README assumes and does not prove.
- **Finish and mask:** ENIG (沉金). 嘉立创 does not tin boards of six layers or more, and asks for
  ENIG wherever a BGA land is 0.25 mm or smaller. Solder mask green, red, yellow, blue or
  purple: its smallest mask bridge is 0.10 mm in those and 0.13 mm in black or white, and the
  boards are checked at 0.10 mm.
- **Cost drivers:** 嘉立创 lists the 0.15 mm drill as non-standard and expensive; every board but
  the 4-layer card uses it.
- **Controlled impedance:** the pair and line widths in `uno_capture.kicad_dru` were computed for the
  stack-up in this README (dielectric heights, Er 4.2). 嘉立创's impedance calculator offers its own
  structures; choose the one whose dielectric heights are closest, then check the widths it gives
  against these, and re-run `make boards` from a corrected `tools/model.py` `IMPEDANCE` if they
  differ by more than a few ohms. Its default board materials are 南亚 NP-155F for 4 to 8 layers and
  生益 S1000-2M for more than 8 (their Dk is an effective value back-calculated from measurement,
  close to the Er 4.2 assumed here). Copper is fixed at 1 oz on the outer layers; the inner layers
  **must also be ordered at 1 oz** (the order form offers a lighter inner weight, which would halve
  the copper this stack-up and its widths assume; 2 oz on request). Tick impedance control (+/-10 %,
  the audit's WARN limit) on the order.
- **Assembly:** upload `uno_capture_JLC_BOM.csv` and `uno_capture_JLC_CPL.csv`. Every line 嘉立创 stocks
  carries its 立创商城 part number (`tools/lcsc.csv`; `make lcsc` re-reads the stock). Both sides
  are populated and the smallest parts are 0201, so order the standard (not economic) SMT
  service, both sides. **Check every part's orientation in 嘉立创's placement preview before
  paying:** the rotations are KiCad's, and 嘉立创's library holds some packages a quarter or half
  turn from KiCad's drawing: its 0 degrees is defined by the EIA-481 tape orientation (its 0-degree
  footprint standard), not by KiCad's. A correction found there goes in `ROTATION` in `tools/kicad.py`.

## Still the buyer's job

The release proves the bare board *can* be built to these rules. It does not place the order:
the finish and mask colour above are chosen on 嘉立创's order form, not written in any file. The board has been through an
autorouter and a rule check, not a layout engineer: controlled-impedance pairs are length-matched,
and an automated impedance, coupling, return-path, via and supply-copper audit (`make si`,
si_report.md) is a release gate: this board has no FAIL in it and 130 WARN, each a loss of
margin that an engineer has to judge and none of them resolved here. The audit is an estimate from
geometry, not a field solve, and no layout engineer has reviewed the board; nothing has been built
or measured.
