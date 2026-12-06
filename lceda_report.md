# Cross-check in 嘉立创EDA 专业版 (LCEDA Pro)

Written by `make lceda` (`tools/lceda_check.py`). Each routed board is imported into a local project, compared with what pcbnew reads from the original, and put through the editor's own rule check twice: with our limits, and with the JLCPCB capability set the editor ships. See the README for what this does and does not prove.

Tool: JLCEDA Pro 4.1.105.0339a6cd, half-offline mode. Details and coordinates: `lceda_report/<board>.json`.

The editor's shipped "JLCPCB Capability (Multiple Layers Board)" set is its imperial default (0.102/0.152/0.254 mm), much stricter than 嘉立创's published capability for multilayer FR4 (0.09 mm track and space, 0.15 mm drill in a 0.25 mm land, 0.2 mm between hole edges; `jlc.com/portal/vtechnology.html`, 29 Nov 2026). The boards are generated to the published numbers, so the "our limits" column is the one to read against the order; the JLCPCB column shows what the editor would flag on its own preset.

| Board | Layers | Parts | Pads | Nets | Tracks | Vias | Blind vias | Zone fill mm2 | Open: ours / theirs | Pads on another net: netlist / IPC-D-356A | Violations, our limits | Violations, JLCPCB set | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| uno_adp_gmsl | 4 | 83 | 333 | 80 | 961 + 7 stubs under 2.6 um left out | 179 | 0 | 2381.99 | 0 / 0 | 0 / 0 | 0 | 1382 | AGREES |
| uno_adp_gmsl12 | 8 | 203 | 741 | 145 | 3177 + 27 stubs under 2.6 um left out | 500 | 0 | 2615.43 | 0 / 0 | 0 / 0 | 0 | 8320 | AGREES |
| uno_adp_hdmi | 8 | 82 | 537 | 94 | 1810 + 37 stubs under 2.6 um left out | 312 | 0 | 1841.65 | 0 / 0 | 0 / 0 | 0 | 3782 | AGREES |
| uno_compute | 8 | 115 | 733 | 114 | 2613 + 22 stubs under 2.6 um left out | 534 | 0 | 4594.9 | 0 / 0 | 0 / 0 | 0 | 7265 | AGREES |
| uno_som | 8 | 25 | 703 | 81 | 1635 + 13 stubs under 2.6 um left out | 374 | 94 | 1865.5 | 0 / 0 | 0 / 0 | 4 | 5842 | AGREES |
| uno_capture | 12 | 290 | 1395 | 277 | 6152 + 46 stubs under 2.6 um left out | 1052 | 101 | 6720.16 | 42 / 42 | 0 / 0 | 95 | 22581 | DEFECTS FOUND |

## uno_adp_gmsl: AGREES

- same copper, same netlist, same open connections, nothing unexplained under our limits

What the import lost or changed:

- 4 pads have a custom outline whose shape this tool does not compare
- 7 track segments shorter than 2.6 um were not imported. No copper is lost: both ends of each lie on the end of a same-net track, or the centre of a pad or via, at least as wide. Longest: 1.3 um, [CAM2_POC] at (105.0100, 101.9525) on F.Cu
- 7 vias are marked filled and capped (via in pad); the editor has no such attribute and imports them as plain vias
- 16 keep-out regions arrived prohibiting nothing: ours forbid vias only, and the importer keeps only 'no tracks' (5) and 'no pours' (7). By layer and prohibit set: {'1:[5]': 12, '2:[5]': 17, '15:[5]': 8, '16:[5]': 8, '1:[]': 4, '2:[]': 4, '15:[]': 4, '16:[]': 4, '1:[5,7]': 4}
- net classes: none arrive (ours: GMSL_50R, MIPI_100R, POWER, set by pattern in .kicad_pro)
- differential pairs: none arrive (ours: 3 in routed/pairs.csv)
- design rules: none arrive; the imported board carries the editor's defaults (0.1016 mm track to track, 0.1524 mm to pads and vias, 0.127 mm minimum track)

Our limits (mm: clearance 0.095, zone to copper 0.1, copper to edge 0.25, hole to copper 0.2, hole to hole 0.2, min track 0.09, min via land 0.3, min drill 0.2): passed, 0 violations.


JLCPCB capability set (mm: track to track 0.102, pad to track 0.152, via to track 0.152, zone to copper 0.254, copper to edge 0.3, hole to copper 0.176, hole to hole 0.3, min track 0.102, min via land 0.3, min drill 0.2): failed, 1382 violations.

| Class | Count | Smallest found, mm | Example (KiCad mm) |
|---|---|---|---|
| Track Error | 408 |  | (122.4472, 105.3328) F.Cu: track [DES_XRES] on F.Cu /  |
| Safe Spacing: Track to Via | 282 | 0.0966 | (111.4026, 115.7029) F.Cu: track [CAM0_PWR] on F.Cu / via [DES_XRES], needs 0.152 |
| Safe Spacing: Copper Region(Filled) to Via | 195 | 0.1005 | (120.7677, 105.8878) B.Cu: Copper Region(Filled) / via [DES_XRES], needs 0.254 |
| Safe Spacing: Copper Region(Filled) to Hole | 192 | 0.2005 | (116.45, 106.605) B.Cu 12: Copper Region(Filled) / via [CAM1_PWR], needs 0.254 |
| Safe Spacing: SMD Pad to Track | 152 | 0.0967 | (114.61, 117.1252) F.Cu: track [DES_XRES] on F.Cu / C29.1 [SIO1_N], needs 0.152 |
| Safe Spacing: Track to Track | 82 | 0.0967 | (114.866, 118.5196) F.Cu: track [SIO1_P] on F.Cu / track [SIO0_P] on F.Cu, needs 0.102 |
| Safe Spacing: SMD Pad to Via | 26 | 0.0976 | (120.9174, 105.33) F.Cu: C3.1 [DES_X2] / via [DES_XRES], needs 0.152 |
| Safe Spacing: Copper Region(Filled) to Track | 24 | 0.1005 | (137.374, 104.7425) B.Cu: Copper Region(Filled) / track [GND] on B.Cu, needs 0.254 |
| Safe Spacing: Via to Via | 9 | 0.0999 | (116.125, 112.3) F.Cu: via [GND] / via [CAM_I2C0_SDA], needs 0.152 |
| Safe Spacing: Copper Region(Filled) to SMD Pad | 7 | 0.17 | (111.275, 111.25) F.Cu: Copper Region(Filled) / U2.1 [GND], needs 0.254 |
| Safe Spacing: SMD Pad to SMD Pad | 3 | 0.1196 | (130.2501, 106.2552) F.Cu: U4.5 [GND] / U4.1 [+1V2], needs 0.152 |
| Safe Spacing: Board Outline to Copper Region(Filled) | 2 | 0.2505 | (100.8028, 123.8748) In1.Cu: Copper Region(Filled) / Board Outline, needs 0.254 |

KiCad's own rule check at every severity (the release gate counts errors only): 1 via_dangling (warning).

## uno_adp_gmsl12: AGREES

- same copper, same netlist, same open connections, nothing unexplained under our limits

What the import lost or changed:

- 4 pads have a custom outline whose shape this tool does not compare
- 27 track segments shorter than 2.6 um were not imported. No copper is lost: both ends of each lie on the end of a same-net track, or the centre of a pad or via, at least as wide. Longest: 2.3 um, [SIO6_P] at (109.8881, 118.0866) on In3.Cu
- 12 vias are marked filled and capped (via in pad); the editor has no such attribute and imports them as plain vias
- 32 keep-out regions arrived prohibiting nothing: ours forbid vias only, and the importer keeps only 'no tracks' (5) and 'no pours' (7). By layer and prohibit set: {'1:[5]': 11, '2:[5]': 30, '15:[5]': 8, '16:[5]': 8, '17:[5]': 8, '18:[5]': 8, '19:[5]': 9, '20:[5]': 8, '1:[]': 4, '2:[]': 4, '15:[]': 4, '16:[]': 4, '17:[]': 4, '18:[]': 4, '19:[]': 4, '20:[]': 4, '1:[5,7]': 12}
- net classes: none arrive (ours: GMSL_50R, MIPI_100R, POWER, set by pattern in .kicad_pro)
- differential pairs: none arrive (ours: 9 in routed/pairs.csv)
- design rules: none arrive; the imported board carries the editor's defaults (0.1016 mm track to track, 0.1524 mm to pads and vias, 0.127 mm minimum track)

Our limits (mm: clearance 0.09, zone to copper 0.1, copper to edge 0.25, hole to copper 0.14, hole to hole 0.2, min track 0.09, min via land 0.25, min drill 0.15): passed, 0 violations.


JLCPCB capability set (mm: track to track 0.102, pad to track 0.152, via to track 0.152, zone to copper 0.254, copper to edge 0.3, hole to copper 0.176, hole to hole 0.3, min track 0.102, min via land 0.3, min drill 0.2): failed, 8320 violations.

| Class | Count | Smallest found, mm | Example (KiCad mm) |
|---|---|---|---|
| Track Error | 2044 |  | (115.4436, 109.8) F.Cu: track [CAM8_POC] on F.Cu /  |
| Safe Spacing: Track to Via | 1645 | 0.0895 | (133.7853, 103.9653) F.Cu: track [GMSL11_COAX] on F.Cu / via [GND], needs 0.152 |
| Safe Spacing: Copper Region(Filled) to Via | 1165 | 0.1005 | (111.1405, 104.2125) B.Cu: Copper Region(Filled) / via [GND], needs 0.254 |
| Safe Spacing: Copper Region(Filled) to Hole | 1158 | 0.1505 | (111.1381, 104.1876) B.Cu 12: Copper Region(Filled) / via [GND], needs 0.254 |
| Safe Spacing: Hole to Track | 818 | 0.1395 | (122.12, 111.8806) F.Cu 12: track [SIO9_P] on F.Cu / via [GND], needs 0.176 |
| Via Size | 483 |  | (120.0881, 106.3637) 12: via [CAM8_POC] /  |
| Safe Spacing: SMD Pad to Track | 363 | 0.0917 | (115.1086, 108.4058) F.Cu: track [GMSL8_COAX] on F.Cu / L38.1 [CAM8_PWR], needs 0.152 |
| Safe Spacing: SMD Pad to Via | 200 | 0.0925 | (106.53, 109.655) F.Cu: R34.2 [CAM6_POC] / via [GND], needs 0.152 |
| Safe Spacing: Track to Track | 180 | 0.0897 | (107.1177, 111.6741) F.Cu: track [SIO1_P] on F.Cu / track [SIO7_P] on F.Cu, needs 0.102 |
| Safe Spacing: Hole to SMD Pad | 75 | 0.15 | (105.49, 108.25) F.Cu 12: L36.2 [CAM6_POC] / via [GND], needs 0.176 |
| Other Spacing: Hole to Hole | 48 | 0.2233 | (121.1563, 104.5995) 12: via [GMSL9_COAX] / via [GND], needs 0.3 |
| Safe Spacing: Via to Via | 42 | 0.0933 | (121.1563, 104.5995) F.Cu: via [GMSL9_COAX] / via [GND], needs 0.152 |
| Safe Spacing: Copper Region(Filled) to SMD Pad | 34 | 0.1005 | (112.175, 105.35) B.Cu: Copper Region(Filled) / U5.1 [GND], needs 0.254 |
| Safe Spacing: Hole to Via | 30 | 0.1583 | (121.1841, 104.5826) F.Cu 12: via [GMSL9_COAX] / via [GND], needs 0.176 |
| Safe Spacing: Copper Region(Filled) to Track | 29 | 0.1121 | (123.2729, 108.4826) In5.Cu: Copper Region(Filled) / track [GMSL9_COAX] on In5.Cu, needs 0.254 |
| Safe Spacing: SMD Pad to SMD Pad | 3 | 0.1196 | (123.4501, 111.6448) B.Cu: U10.5 [GND] / U10.1 [+1V2], needs 0.152 |
| Safe Spacing: Board Outline to Copper Region(Filled) | 3 | 0.2505 | (100.8028, 123.8748) In1.Cu: Copper Region(Filled) / Board Outline, needs 0.254 |

KiCad's own rule check at every severity (the release gate counts errors only): 42 track_dangling (warning), 5 via_dangling (warning).

## uno_adp_hdmi: AGREES

- same copper, same netlist, same open connections, nothing unexplained under our limits

What the import lost or changed:

- 37 track segments shorter than 2.6 um were not imported. No copper is lost: both ends of each lie on the end of a same-net track, or the centre of a pad or via, at least as wide. Longest: 2.1 um, [CAM0_D1_N] at (112.8110, 118.7515) on F.Cu
- 8 vias are marked filled and capped (via in pad); the editor has no such attribute and imports them as plain vias
- 32 keep-out regions arrived prohibiting nothing: ours forbid vias only, and the importer keeps only 'no tracks' (5) and 'no pours' (7). By layer and prohibit set: {'1:[5]': 15, '2:[5]': 46, '15:[5]': 8, '16:[5]': 8, '17:[5]': 8, '18:[5]': 8, '19:[5]': 8, '20:[5]': 8, '1:[]': 4, '2:[]': 4, '15:[]': 4, '16:[]': 4, '17:[]': 4, '18:[]': 4, '19:[]': 4, '20:[]': 4}
- net classes: none arrive (ours: MIPI_100R, POWER, set by pattern in .kicad_pro)
- differential pairs: none arrive (ours: 24 in routed/pairs.csv)
- design rules: none arrive; the imported board carries the editor's defaults (0.1016 mm track to track, 0.1524 mm to pads and vias, 0.127 mm minimum track)

Our limits (mm: clearance 0.09, zone to copper 0.1, copper to edge 0.25, hole to copper 0.14, hole to hole 0.2, min track 0.09, min via land 0.25, min drill 0.15): passed, 0 violations.


JLCPCB capability set (mm: track to track 0.102, pad to track 0.152, via to track 0.152, zone to copper 0.254, copper to edge 0.3, hole to copper 0.176, hole to hole 0.3, min track 0.102, min via land 0.3, min drill 0.2): failed, 3782 violations.

| Class | Count | Smallest found, mm | Example (KiCad mm) |
|---|---|---|---|
| Track Error | 1232 |  | (115.1887, 101.7513) F.Cu: track [U2_VREG] on F.Cu /  |
| Safe Spacing: Track to Via | 517 | 0.09 | (118.0, 123.3938) F.Cu: track [+1V8] on F.Cu / via [VCAM], needs 0.152 |
| Safe Spacing: Copper Region(Filled) to Via | 415 | 0.1005 | (116.38, 115.0) B.Cu: Copper Region(Filled) / via [GND], needs 0.254 |
| Safe Spacing: Copper Region(Filled) to Hole | 410 | 0.1505 | (116.3475, 115.0) B.Cu 12: Copper Region(Filled) / via [GND], needs 0.254 |
| Via Size | 311 |  | (115.1275, 101.1359) 12: via [U2_VREG] /  |
| Safe Spacing: Hole to Track | 267 | 0.1519 | (110.3, 101.7377) F.Cu 12: track [CAM1_SDA] on F.Cu / via [GND], needs 0.176 |
| Safe Spacing: SMD Pad to Track | 253 | 0.091 | (132.71, 104.1025) F.Cu: track [GND] on F.Cu / J13.9 [CAM3_D0_P], needs 0.152 |
| Safe Spacing: Track to Track | 204 | 0.0915 | (130.9713, 119.605) F.Cu: track [CAM2_D0_N] on F.Cu / track [CAM2_D0_P] on F.Cu, needs 0.102 |
| Other Spacing: Hole to Hole | 35 | 0.2218 | (129.7355, 104.0778) 12: via [GND] / via [CAM3_D0_P], needs 0.3 |
| Safe Spacing: Copper Region(Filled) to SMD Pad | 31 | 0.1005 | (112.3, 110.0) B.Cu: Copper Region(Filled) / C7.2 [GND], needs 0.254 |
| Safe Spacing: Via to Via | 30 | 0.0918 | (129.7355, 104.0778) F.Cu: via [GND] / via [CAM3_D0_P], needs 0.152 |
| Safe Spacing: SMD Pad to Via | 27 | 0.0944 | (114.6161, 122.6509) F.Cu: U1.13 [] / via [U1_VREG], needs 0.152 |
| Safe Spacing: Hole to Via | 24 | 0.1568 | (130.4654, 119.0308) F.Cu 12: via [GND] / via [CAM2_D0_P], needs 0.176 |
| Safe Spacing: Copper Region(Filled) to Track | 15 | 0.1401 | (134.945, 104.7425) B.Cu: Copper Region(Filled) / track [GND] on B.Cu, needs 0.254 |
| Safe Spacing: Hole to SMD Pad | 9 | 0.1594 | (114.5957, 122.6762) F.Cu 12: U1.13 [] / via [U1_VREG], needs 0.176 |
| Safe Spacing: Board Outline to Copper Region(Filled) | 2 | 0.2505 | (100.8028, 123.8748) In1.Cu: Copper Region(Filled) / Board Outline, needs 0.254 |

KiCad's own rule check at every severity (the release gate counts errors only): 3 track_dangling (warning).

## uno_compute: AGREES

- same copper, same netlist, same open connections, nothing unexplained under our limits

What the import lost or changed:

- 1 pads have a custom outline whose shape this tool does not compare
- 22 track segments shorter than 2.6 um were not imported. No copper is lost: both ends of each lie on the end of a same-net track, or the centre of a pad or via, at least as wide. Longest: 2.4 um, [PCIE_RX_P] at (120.0000, 101.4909) on F.Cu
- 109 vias are marked filled and capped (via in pad); the editor has no such attribute and imports them as plain vias
- 32 keep-out regions arrived prohibiting nothing: ours forbid vias only, and the importer keeps only 'no tracks' (5) and 'no pours' (7). By layer and prohibit set: {'1:[5]': 22, '2:[5]': 63, '15:[5]': 10, '16:[5]': 12, '17:[5]': 13, '18:[5]': 10, '19:[5]': 13, '20:[5]': 10, '1:[]': 4, '2:[]': 4, '15:[]': 4, '16:[]': 4, '17:[]': 4, '18:[]': 4, '19:[]': 4, '20:[]': 4, '2:[5,7]': 2}
- net classes: none arrive (ours: GMSL_50R, MIPI_100R, PCIE_85R, POWER, USB_90R, set by pattern in .kicad_pro)
- differential pairs: none arrive (ours: 22 in routed/pairs.csv)
- design rules: none arrive; the imported board carries the editor's defaults (0.1016 mm track to track, 0.1524 mm to pads and vias, 0.127 mm minimum track)

Our limits (mm: clearance 0.09, zone to copper 0.1, copper to edge 0.25, hole to copper 0.14, hole to hole 0.2, min track 0.09, min via land 0.25, min drill 0.15): passed, 0 violations.


JLCPCB capability set (mm: track to track 0.102, pad to track 0.152, via to track 0.152, zone to copper 0.254, copper to edge 0.3, hole to copper 0.176, hole to hole 0.3, min track 0.102, min via land 0.3, min drill 0.2): failed, 7265 violations.

| Class | Count | Smallest found, mm | Example (KiCad mm) |
|---|---|---|---|
| Track Error | 1572 |  | (134.0948, 111.6234) F.Cu: track [VCAM_FB] on F.Cu /  |
| Safe Spacing: Copper Region(Filled) to Via | 1400 | 0.1005 | (128.55, 115.0) B.Cu: Copper Region(Filled) / via [VCAM], needs 0.254 |
| Safe Spacing: Copper Region(Filled) to Hole | 1397 | 0.1405 | (126.8, 104.8477) B.Cu 12: Copper Region(Filled) / via [GND], needs 0.254 |
| Safe Spacing: Track to Via | 1020 | 0.0905 | (119.7, 105.4971) F.Cu: track [CSI1_D0_N] on F.Cu / via [VCAM], needs 0.152 |
| Safe Spacing: Hole to Track | 448 | 0.1468 | (119.7, 105.5221) F.Cu 12: track [CSI1_D0_N] on F.Cu / via [VCAM], needs 0.176 |
| Via Size | 423 |  | (128.3, 115.0) 12: via [VCAM] /  |
| Safe Spacing: Track to Track | 341 | 0.0916 | (133.294, 111.0614) F.Cu: track [VCAM_FB] on F.Cu / track [VCAM_BST] on F.Cu, needs 0.102 |
| Safe Spacing: SMD Pad to Track | 272 | 0.0917 | (134.0024, 111.43) F.Cu: track [VCAM_FB] on F.Cu / C18.2 [VCAM_SW], needs 0.152 |
| Safe Spacing: SMD Pad to Via | 102 | 0.0929 | (102.7181, 122.4414) F.Cu: U21.4 [VBUS_EN] / via [USBC_TX2_N], needs 0.152 |
| Other Spacing: Hole to Hole | 60 | 0.2218 | (135.355, 112.61) 12: via [VCAM] / via [VCAM], needs 0.3 |
| Safe Spacing: Copper Region(Filled) to SMD Pad | 56 | 0.1005 | (104.3469, 122.7258) F.Cu: Copper Region(Filled) / C38.1 [+5V], needs 0.254 |
| Safe Spacing: Via to Via | 39 | 0.0918 | (108.7421, 119.2074) F.Cu: via [+1V8_SOM] / via [GND], needs 0.152 |
| Safe Spacing: Copper Region(Filled) to Track | 38 | 0.1005 | (129.4196, 101.3613) F.Cu: Copper Region(Filled) / track [GND] on F.Cu, needs 0.254 |
| Safe Spacing: Hole to Via | 29 | 0.1568 | (106.9642, 120.3549) F.Cu 12: via [I2C_SCL] / via [GND], needs 0.176 |
| Safe Spacing: Hole to SMD Pad | 26 | 0.145 | (110.5425, 121.7) F.Cu 12: D3.6 [] / via [GND], needs 0.176 |
| Safe Spacing: TH Pad to Track | 17 | 0.1046 | (106.7, 128.6073) F.Cu: track [USBC_CC2] on F.Cu / J7.SH [GND], needs 0.152 |
| Safe Spacing: Copper Region(Filled) to TH Pad | 13 | 0.1005 | (102.3, 119.9302) F.Cu: Copper Region(Filled) / J7.SH [GND], needs 0.254 |
| Safe Spacing: Copper Region(Filled) to Copper Region(Filled) | 7 | 0.2 | (135.6344, 102.4955) B.Cu: Copper Region(Filled) / Copper Region(Filled), needs 0.254 |
| Safe Spacing: Board Outline to Copper Region(Filled) | 3 | 0.2505 | (139.8747, 100.8028) In4.Cu: Copper Region(Filled) / Board Outline, needs 0.254 |
| Safe Spacing: TH Pad to TH Pad | 2 | 0.136 | (105.1682, 127.2205) F.Cu: J7. [] / J7.SH [GND], needs 0.152 |

KiCad's own rule check at every severity (the release gate counts errors only): 6 track_dangling (warning), 1 via_dangling (warning).

## uno_som: AGREES

- set aside as artefacts: 4 Safe Spacing: Copper Region(Filled) to Prohibited Region
- same copper, same netlist, same open connections, nothing unexplained under our limits

What the import lost or changed:

- 13 track segments shorter than 2.6 um were not imported. No copper is lost: both ends of each lie on the end of a same-net track, or the centre of a pad or via, at least as wide. Longest: 0.1 um, [CAPT_PGOOD] at (101.7698, 103.1890) on In2.Cu
- blind vias arrived as blind: ours {'F.Cu-In3.Cu': 94}, theirs {'F.Cu-In3.Cu': 94}
- 101 vias are marked filled and capped (via in pad); the editor has no such attribute and imports them as plain vias
- 32 keep-out regions arrived prohibiting nothing: ours forbid vias only, and the importer keeps only 'no tracks' (5) and 'no pours' (7). By layer and prohibit set: {'1:[5]': 11, '1:[]': 4, '2:[]': 4, '15:[]': 4, '16:[]': 4, '17:[]': 4, '18:[]': 4, '19:[]': 4, '20:[]': 4, '2:[5]': 18, '15:[5]': 8, '16:[5]': 8, '17:[5]': 8, '18:[5]': 8, '19:[5]': 8, '20:[5]': 8, '1:[5,7]': 1, '2:[5,7]': 1, '15:[5,7]': 1, '16:[5,7]': 1, '17:[5,7]': 1, '18:[5,7]': 1, '19:[5,7]': 1, '20:[5,7]': 1}
- net classes: none arrive (ours: MIPI_100R, PCIE_85R, POWER, USB_90R, set by pattern in .kicad_pro)
- differential pairs: none arrive (ours: 20 in routed/pairs.csv)
- design rules: none arrive; the imported board carries the editor's defaults (0.1016 mm track to track, 0.1524 mm to pads and vias, 0.127 mm minimum track)

Our limits (mm: clearance 0.075, zone to copper 0.1, copper to edge 0.25, hole to copper 0.125, hole to hole 0.2, min track 0.075, min via land 0.25, min drill 0.15): failed, 4 violations.

| Class | Count | Smallest found, mm | Example (KiCad mm) | Judgement |
|---|---|---|---|---|
| Safe Spacing: Copper Region(Filled) to Prohibited Region | 4 | 0.0 | (103.8, 129.6) In1.Cu: Copper Region(Filled) / Prohibited Region, needs 0 | **artefact**: pcbnew finds 0.000000 mm2 of zone fill inside the no-pour keep-outs: the fill stops exactly on the keep-out's edge, and the editor counts touching (distance 0, required 0) as a violation |

JLCPCB capability set (mm: track to track 0.102, pad to track 0.152, via to track 0.152, zone to copper 0.254, copper to edge 0.3, hole to copper 0.176, hole to hole 0.3, min track 0.102, min via land 0.3, min drill 0.2): failed, 5842 violations.

| Class | Count | Smallest found, mm | Example (KiCad mm) |
|---|---|---|---|
| Track Error | 1139 |  | (103.0177, 133.08) F.Cu: track [DBG_UART_TXD] on F.Cu /  |
| Safe Spacing: Track to Via | 979 | 0.0759 | (100.5041, 117.4139) F.Cu: track [SPI_MISO] on F.Cu / via [DBG_UART_TXD], needs 0.152 |
| Safe Spacing: Copper Region(Filled) to Via | 935 | 0.1005 | (125.2, 132.0575) B.Cu: Copper Region(Filled) / via [GND], needs 0.254 |
| Safe Spacing: Copper Region(Filled) to Hole | 931 | 0.1505 | (129.02, 131.7388) B.Cu 12: Copper Region(Filled) / via [BT_UART_RXD], needs 0.254 |
| Safe Spacing: Hole to Track | 606 | 0.1259 | (100.5311, 117.3958) F.Cu 12: track [SPI_MISO] on F.Cu / via [DBG_UART_TXD], needs 0.176 |
| Via Size | 371 |  | (102.9477, 133.01) 12: via [DBG_UART_TXD] /  |
| Safe Spacing: Track to Track | 270 | 0.0767 | (115.6932, 100.8143) F.Cu: track [PPS_IN] on F.Cu / track [CFG_PROGRAMN] on F.Cu, needs 0.102 |
| Safe Spacing: SMD Pad to Via | 162 | 0.0775 | (111.0946, 132.921) F.Cu: TP6.1 [KPD_PWR_N] / via [+1V8_SOM], needs 0.152 |
| Safe Spacing: SMD Pad to Track | 141 | 0.0767 | (111.0337, 132.8866) F.Cu: track [+1V8_SOM] on F.Cu / TP6.1 [KPD_PWR_N], needs 0.152 |
| Safe Spacing: Hole to SMD Pad | 133 | 0.1425 | (119.2282, 131.3533) F.Cu 12: U1.76 [USB0_SS_RX0_N] / via [GND], needs 0.176 |
| Safe Spacing: Copper Region(Filled) to Track | 66 | 0.1005 | (131.8443, 104.1627) B.Cu: Copper Region(Filled) / track [GND] on B.Cu, needs 0.254 |
| Other Spacing: Hole to Hole | 38 | 0.2073 | (110.7663, 132.9587) 12: via [+1V8_SOM] / via [KPD_PWR_N], needs 0.3 |
| Safe Spacing: Hole to Via | 30 | 0.1423 | (101.7688, 119.3334) F.Cu 12: via [GND] / via [SPI_SCLK], needs 0.176 |
| Safe Spacing: Via to Via | 27 | 0.0773 | (110.7663, 132.9587) F.Cu: via [+1V8_SOM] / via [KPD_PWR_N], needs 0.152 |
| Safe Spacing: Copper Region(Filled) to SMD Pad | 6 | 0.17 | (124.6, 129.9225) B.Cu: Copper Region(Filled) / P3.28 [GND], needs 0.254 |
| Safe Spacing: Copper Region(Filled) to Prohibited Region | 4 | 0.0 | (103.8, 129.6) In1.Cu: Copper Region(Filled) / Prohibited Region, needs 0 |
| Safe Spacing: Board Outline to Copper Region(Filled) | 4 | 0.2505 | (139.8747, 133.1972) In1.Cu: Copper Region(Filled) / Board Outline, needs 0.254 |

KiCad's own rule check at every severity (the release gate counts errors only): 16 track_dangling (warning), 6 via_dangling (warning).

## uno_capture: DEFECTS FOUND

- defects our gate missed: 14 Other Spacing: Hole to Hole
- the known open connections: 81 No Connection

What the import lost or changed:

- 8 pads have a custom outline whose shape this tool does not compare
- 46 track segments shorter than 2.6 um were not imported. No copper is lost: both ends of each lie on the end of a same-net track, or the centre of a pad or via, at least as wide. Longest: 2.3 um, [GPIO2_F] at (124.0950, 109.2190) on B.Cu
- blind vias arrived as blind: ours {'F.Cu-In3.Cu': 101}, theirs {'F.Cu-In3.Cu': 101}
- 45 vias are marked filled and capped (via in pad); the editor has no such attribute and imports them as plain vias
- 1 zone arrived as two: our zone outline has a cut-out (1 such on the board), the importer makes the cut-out a second zone of the same net and gives both the whole fill. The fill itself is ours, piece for piece, so the copper is unchanged and is counted once here; re-pouring in the editor would fill the cut-out
- 50 keep-out regions arrived prohibiting nothing: ours forbid vias only, and the importer keeps only 'no tracks' (5) and 'no pours' (7). By layer and prohibit set: {'1:[5]': 29, '2:[5]': 19, '15:[5]': 8, '16:[5]': 8, '17:[5]': 8, '18:[5]': 8, '19:[5]': 8, '20:[5]': 8, '21:[5]': 8, '22:[5]': 17, '23:[5]': 8, '24:[5]': 8, '1:[]': 4, '2:[]': 4, '15:[]': 4, '16:[]': 4, '17:[]': 4, '18:[]': 4, '19:[]': 4, '20:[]': 4, '21:[]': 4, '22:[]': 6, '23:[]': 4, '24:[]': 4}
- net classes: none arrive (ours: MIPI_100R, POWER, set by pattern in .kicad_pro)
- differential pairs: none arrive (ours: 9 in routed/pairs.csv)
- design rules: none arrive; the imported board carries the editor's defaults (0.1016 mm track to track, 0.1524 mm to pads and vias, 0.127 mm minimum track)

Our limits (mm: clearance 0.075, zone to copper 0.1, copper to edge 0.25, hole to copper 0.125, hole to hole 0.2, min track 0.075, min via land 0.25, min drill 0.15): failed, 95 violations.

| Class | Count | Smallest found, mm | Example (KiCad mm) | Judgement |
|---|---|---|---|---|
| No Connection | 81 |  | (118.32, 125.15) B.Cu: R8.2 [+1V8] /  | **known open**: 81 are the two ends of the 42 open connections (see connectivity).  |
| Other Spacing: Hole to Hole | 14 | 0.1798 | (123.9061, 106.5338) 12: via [US5_ECHO_5V] / via [GND], needs 0.2 | **defect**: pcbnew measures 14 pairs of drilled holes closer, edge to edge, than the board's own 0.2 mm (min_hole_to_hole); the closest is 0.1798 mm, via [U9_C1N] and via [U9_VP], at (130.329, 134.499). KiCad's rule check reports 14 hole_to_hole, but as warnings, and `make release` runs it with --severity-error, so the gate never saw them. The editor lists 14 of them |

JLCPCB capability set (mm: track to track 0.102, pad to track 0.152, via to track 0.152, zone to copper 0.254, copper to edge 0.3, hole to copper 0.176, hole to hole 0.3, min track 0.102, min via land 0.3, min drill 0.2): failed, 22581 violations.

| Class | Count | Smallest found, mm | Example (KiCad mm) |
|---|---|---|---|
| Track Error | 5452 |  | (134.21, 117.15) F.Cu: track [GND] on F.Cu /  |
| Safe Spacing: Copper Region(Filled) to Via | 3735 | 0.1005 | (137.24, 110.8125) F.Cu: Copper Region(Filled) / via [GND], needs 0.254 |
| Safe Spacing: Copper Region(Filled) to Hole | 3726 | 0.1505 | (137.24, 110.7875) F.Cu 12: Copper Region(Filled) / via [GND], needs 0.254 |
| Safe Spacing: Track to Via | 3718 | 0.075 | (133.62, 121.8373) F.Cu: track [CSI3_CLK_P] on F.Cu / via [+1V2], needs 0.152 |
| Safe Spacing: Hole to Track | 2512 | 0.125 | (133.62, 121.8623) F.Cu 12: track [CSI3_CLK_P] on F.Cu / via [+1V2], needs 0.176 |
| Via Size | 1014 |  | (118.4692, 114.1243) 12: via [+1V2] /  |
| Safe Spacing: SMD Pad to Track | 703 | 0.0767 | (126.7267, 113.1978) F.Cu: track [+1V2] on F.Cu / U1.T16 [GND], needs 0.152 |
| Safe Spacing: Copper Region(Filled) to Track | 463 | 0.1005 | (134.459, 114.75) F.Cu: Copper Region(Filled) / track [+3V3] on F.Cu, needs 0.254 |
| Safe Spacing: Track to Track | 361 | 0.0767 | (114.8379, 111.2788) F.Cu: track [+1V8_SD] on F.Cu / track [+1V2] on F.Cu, needs 0.102 |
| Safe Spacing: SMD Pad to Via | 305 | 0.075 | (118.3586, 113.991) F.Cu: U1.E15 [US7_TRIG] / via [+1V2], needs 0.152 |
| Safe Spacing: Hole to SMD Pad | 156 | 0.125 | (118.3745, 114.0102) F.Cu 12: U1.E15 [US7_TRIG] / via [+1V2], needs 0.176 |
| Other Spacing: Hole to Hole | 95 | 0.1798 | (117.3559, 111.828) 12: via [GND] / via [+1V2], needs 0.3 |
| Safe Spacing: Hole to Via | 90 | 0.1298 | (117.3608, 111.8525) F.Cu 12: via [GND] / via [+1V2], needs 0.176 |
| No Connection | 81 |  | (118.32, 125.15) B.Cu: R8.2 [+1V8] /  |
| Safe Spacing: Copper Region(Filled) to SMD Pad | 72 | 0.1005 | (134.175, 105.04) F.Cu: Copper Region(Filled) / J4.2 [US0_TRIG_5V], needs 0.254 |
| Safe Spacing: Via to Via | 64 | 0.0798 | (117.3559, 111.828) F.Cu: via [GND] / via [+1V2], needs 0.152 |
| Safe Spacing: Copper Region(Filled) to Copper Region(Filled) | 19 | 0.1003 | (138.1906, 113.9748) F.Cu: Copper Region(Filled) / Copper Region(Filled), needs 0.254 |
| Safe Spacing: SMD Pad to SMD Pad | 10 | 0.1196 | (103.6125, 117.2) F.Cu: U20.2 [] / U20.1 [IMU0_MISO], needs 0.152 |
| Safe Spacing: Board Outline to Copper Region(Filled) | 5 | 0.2505 | (100.3821, 100.2706) In8.Cu: Copper Region(Filled) / Board Outline, needs 0.254 |

KiCad's own rule check at every severity (the release gate counts errors only): 14 hole_to_hole (error), 18 track_dangling (warning), 12 via_dangling (warning).

## Rules of ours with no place in the editor's rule configuration

| Rule | What happens to it |
|---|---|
| annular ring 0.05 mm | no ring rule that the API can fill in (its 'Pad Hole Ring' analysis list is empty and undocumented); only implied by the minimum via diameter and drill. Checked by tools/fab_release.py |
| track width per net class and layer (.kicad_dru) | one minimum width for the whole board; the impedance widths are 'opt' values KiCad does not enforce either. Checked by tools/si_audit.py |
| net classes and their patterns | kept in .kicad_pro, which the importer does not read; nothing arrives |
| differential pairs, gap and skew | no pairs arrive, so its pair rules check nothing. Checked by tools/tune_pairs.py |
| zone clearance, thermal relief, minimum fill width | fills are imported as drawn, not re-poured: its zone-to-copper spacing is checked against the larger of zone and net clearance |
| solder-mask sliver, paste on small pads | no such check (its DFM analysis is only in the private build). KiCad's rule check and tools/fab_release.py |
| filled and capped vias (via in pad) | the importer drops the attribute; a via in a pad is not flagged |
| keep-out rule areas | arrive as regions, but with a different prohibit set; see the import notes |
| courtyard overlap, silk, text height | not mapped; placement is checked by tools/gen.py and KiCad |
