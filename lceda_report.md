# Cross-check in 嘉立创EDA 专业版 (LCEDA Pro)

Written by `make lceda` (`tools/lceda_check.py`). Each routed board is imported into a local project, compared with what pcbnew reads from the original, and put through the editor's own rule check twice: with our limits, and with the JLCPCB capability set the editor ships. See the README for what this does and does not prove.

Tool: JLCEDA Pro 4.1.105.0339a6cd, half-offline mode. Details and coordinates: `lceda_report/<board>.json`.

The editor's shipped "JLCPCB Capability (Multiple Layers Board)" set is its imperial default (0.102/0.152/0.254 mm), much stricter than 嘉立创's published capability for multilayer FR4 (0.09 mm track and space, 0.15 mm drill in a 0.25 mm land, 0.2 mm between hole edges; `jlc.com/portal/vtechnology.html`, 29 Nov 2026). The boards are generated to the published numbers, so the "our limits" column is the one to read against the order; the JLCPCB column shows what the editor would flag on its own preset.

| Board | Layers | Parts | Pads | Nets | Tracks | Vias | Blind vias | Zone fill mm2 | Open: ours / theirs | Pads on another net: netlist / IPC-D-356A | Violations, our limits | Violations, JLCPCB set | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| uno_adp_gmsl | 4 | 83 | 333 | 80 | 1003 + 8 stubs under 2.6 um left out | 186 | 0 | 1811.83 | 0 / 0 | 0 / 0 | 0 | 1444 | AGREES |
| uno_adp_gmsl12 | 8 | 203 | 741 | 145 | 3177 + 27 stubs under 2.6 um left out | 500 | 0 | 2615.43 | 0 / 0 | 0 / 0 | 0 | 8320 | AGREES |
| uno_adp_hdmi | 8 | 82 | 537 | 94 | 1810 + 37 stubs under 2.6 um left out | 312 | 0 | 1841.65 | 0 / 0 | 0 / 0 | 0 | 3782 | AGREES |
| uno_compute | 8 | 115 | 733 | 114 | 2613 + 22 stubs under 2.6 um left out | 534 | 0 | 4594.9 | 0 / 0 | 0 / 0 | 0 | 7265 | AGREES |
| uno_som | 8 | 25 | 703 | 81 | 1635 + 13 stubs under 2.6 um left out | 374 | 94 | 1865.5 | 0 / 0 | 0 / 0 | 4 | 5842 | AGREES |

## uno_adp_gmsl: AGREES

- same copper, same netlist, same open connections, nothing unexplained under our limits

What the import lost or changed:

- 4 pads have a custom outline whose shape this tool does not compare
- 8 track segments shorter than 2.6 um were not imported. No copper is lost: both ends of each lie on the end of a same-net track, or the centre of a pad or via, at least as wide. Longest: 2.3 um, [+1V0_FB] at (131.1668, 114.1655) on F.Cu
- 7 vias are marked filled and capped (via in pad); the editor has no such attribute and imports them as plain vias
- 16 keep-out regions arrived prohibiting nothing: ours forbid vias only, and the importer keeps only 'no tracks' (5) and 'no pours' (7). By layer and prohibit set: {'1:[5]': 12, '2:[5]': 17, '15:[5]': 8, '16:[5]': 8, '1:[]': 4, '2:[]': 4, '15:[]': 4, '16:[]': 4, '1:[5,7]': 4}
- net classes: none arrive (ours: GMSL_50R, MIPI_100R, POWER, set by pattern in .kicad_pro)
- differential pairs: none arrive (ours: 3 in routed/pairs.csv)
- design rules: none arrive; the imported board carries the editor's defaults (0.1016 mm track to track, 0.1524 mm to pads and vias, 0.127 mm minimum track)

Our limits (mm: clearance 0.095, zone to copper 0.1, copper to edge 0.25, hole to copper 0.2, hole to hole 0.25, min track 0.09, min via land 0.3, min drill 0.2): passed, 0 violations.


JLCPCB capability set (mm: track to track 0.102, pad to track 0.152, via to track 0.152, zone to copper 0.254, copper to edge 0.3, hole to copper 0.176, hole to hole 0.3, min track 0.102, min via land 0.3, min drill 0.2): failed, 1444 violations.

| Class | Count | Smallest found, mm | Example (KiCad mm) |
|---|---|---|---|
| Track Error | 402 |  | (119.5733, 116.7184) F.Cu: track [DES_XRES] on F.Cu /  |
| Safe Spacing: Track to Via | 281 | 0.0949 | (118.2082, 116.6165) F.Cu: track [DES_X2] on F.Cu / via [DES_XRES], needs 0.152 |
| Safe Spacing: Copper Region(Filled) to Via | 211 | 0.1005 | (118.9565, 106.5316) B.Cu: Copper Region(Filled) / via [DES_XRES], needs 0.254 |
| Safe Spacing: Copper Region(Filled) to Hole | 211 | 0.2255 | (118.9565, 106.5941) B.Cu 12: Copper Region(Filled) / via [DES_XRES], needs 0.254 |
| Safe Spacing: SMD Pad to Track | 169 | 0.0967 | (114.1498, 116.95) F.Cu: track [SIO1_P] on F.Cu / C29.1 [SIO1_N], needs 0.152 |
| Safe Spacing: Track to Track | 108 | 0.0966 | (139.2202, 121.282) F.Cu: track [EE_WC] on F.Cu / track [CAM_I2C0_SDA] on F.Cu, needs 0.102 |
| Safe Spacing: SMD Pad to Via | 28 | 0.0972 | (137.6929, 121.0489) F.Cu: U7.8 [+3V3] / via [GND], needs 0.152 |
| Safe Spacing: Via to Via | 14 | 0.0968 | (114.28, 114.6302) F.Cu: via [GND] / via [POC_ISET], needs 0.152 |
| Safe Spacing: Copper Region(Filled) to Track | 8 | 0.16 | (110.3566, 111.2566) F.Cu: Copper Region(Filled) / track [CAM1_PWR] on F.Cu, needs 0.254 |
| Safe Spacing: Copper Region(Filled) to SMD Pad | 7 | 0.17 | (111.275, 111.25) F.Cu: Copper Region(Filled) / U2.1 [GND], needs 0.254 |
| Safe Spacing: SMD Pad to SMD Pad | 3 | 0.1196 | (130.2501, 106.2552) F.Cu: U4.5 [GND] / U4.1 [+1V2], needs 0.152 |
| Safe Spacing: Board Outline to Copper Region(Filled) | 2 | 0.2505 | (100.8028, 123.8748) In1.Cu: Copper Region(Filled) / Board Outline, needs 0.254 |

KiCad's own rule check at every severity (the release gate counts errors only): 1 track_dangling (warning), 1 via_dangling (warning).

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
