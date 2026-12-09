# Cross-check in 嘉立创EDA 专业版 (LCEDA Pro)

Written by `make lceda` (`tools/lceda_check.py`). Each routed board is imported into a local project, compared with what pcbnew reads from the original, and put through the editor's own rule check twice: with our limits, and with the JLCPCB capability set the editor ships. See the README for what this does and does not prove.

Tool: JLCEDA Pro 4.1.105.0339a6cd, half-offline mode. Details and coordinates: `lceda_report/<board>.json`.

The editor's shipped "JLCPCB Capability (Multiple Layers Board)" set is its imperial default (0.102/0.152/0.254 mm), much stricter than 嘉立创's published capability for multilayer FR4 (0.09 mm track and space, 0.15 mm drill in a 0.25 mm land, 0.2 mm between hole edges; `jlc.com/portal/vtechnology.html`, 29 Nov 2026). The boards are generated to the published numbers, so the "our limits" column is the one to read against the order; the JLCPCB column shows what the editor would flag on its own preset.

| Board | Layers | Parts | Pads | Nets | Tracks | Vias | Blind vias | Zone fill mm2 | Open: ours / theirs | Pads on another net: netlist / IPC-D-356A | Violations, our limits | Violations, JLCPCB set | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| uno_adp_gmsl | 4 | 83 | 333 | 80 | 990 + 7 stubs under 2.6 um left out | 189 | 0 | 2751.19 | 0 / 0 | 0 / 0 | 0 | 1453 | AGREES |
| uno_adp_gmsl12 | 8 | 203 | 741 | 145 | 2968 + 20 stubs under 2.6 um left out | 498 | 0 | **4024.14** (ours 4026.72) | 2 / 2 | 0 / 0 | 4 | 7699 | IMPORT DIFFERS |
| uno_adp_hdmi | 8 | 82 | 537 | 94 | 1852 + 39 stubs under 2.6 um left out | 325 | 0 | 2782.0 | 0 / 0 | 0 / 0 | 0 | 4039 | AGREES |
| uno_compute | 8 | 115 | 733 | 114 | 2398 + 17 stubs under 2.6 um left out | 551 | 0 | 7754.1 | 0 / 0 | 0 / 0 | 0 | 6629 | AGREES |
| uno_som | 8 | 25 | 703 | 81 | 1462 + 5 stubs under 2.6 um left out | 382 | 88 | 5971.38 | 0 / 0 | 0 / 0 | 4 | 5663 | AGREES |
| uno_capture | 12 | 290 | 1395 | 277 | 8448 + 54 stubs under 2.6 um left out | 1139 | 111 | 8715.72 | 2 / 2 | 0 / 0 | 4 | 28226 | AGREES |

## uno_adp_gmsl: AGREES

- same copper, same netlist, same open connections, nothing unexplained under our limits

What the import lost or changed:

- 4 pads have a custom outline whose shape this tool does not compare
- 7 track segments shorter than 2.6 um were not imported. No copper is lost: both ends of each lie on the end of a same-net track, or the centre of a pad or via, at least as wide. Longest: 1.1 um, [CAM_I2C0_SCL] at (138.6230, 122.2500) on B.Cu
- 7 vias are marked filled and capped (via in pad); the editor has no such attribute and imports them as plain vias
- 16 keep-out regions arrived prohibiting nothing: ours forbid vias only, and the importer keeps only 'no tracks' (5) and 'no pours' (7). By layer and prohibit set: {'1:[5]': 12, '2:[5]': 17, '15:[5]': 8, '16:[5]': 8, '1:[]': 4, '2:[]': 4, '15:[]': 4, '16:[]': 4, '1:[5,7]': 4}
- net classes: none arrive (ours: GMSL_50R, MIPI_100R, POWER, set by pattern in .kicad_pro)
- differential pairs: none arrive (ours: 3 in routed/pairs.csv)
- design rules: none arrive; the imported board carries the editor's defaults (0.1016 mm track to track, 0.1524 mm to pads and vias, 0.127 mm minimum track)

Our limits (mm: clearance 0.09, zone to copper 0.1, copper to edge 0.25, hole to copper 0.2, hole to hole 0.2, min track 0.09, min via land 0.3, min drill 0.2): passed, 0 violations.


JLCPCB capability set (mm: track to track 0.102, pad to track 0.152, via to track 0.152, zone to copper 0.254, copper to edge 0.3, hole to copper 0.176, hole to hole 0.3, min track 0.102, min via land 0.3, min drill 0.2): failed, 1453 violations.

| Class | Count | Smallest found, mm | Example (KiCad mm) |
|---|---|---|---|
| Track Error | 399 |  | (119.75, 116.2708) F.Cu: track [DES_XRES] on F.Cu /  |
| Safe Spacing: Track to Via | 308 | 0.0966 | (118.2593, 118.3011) F.Cu: track [SIO1_P] on F.Cu / via [DES_XRES], needs 0.152 |
| Safe Spacing: Copper Region(Filled) to Via | 215 | 0.1005 | (130.6, 105.905) B.Cu: Copper Region(Filled) / via [GND], needs 0.254 |
| Safe Spacing: Copper Region(Filled) to Hole | 211 | 0.2005 | (113.9531, 106.5993) B.Cu 12: Copper Region(Filled) / via [SIO2_P], needs 0.254 |
| Safe Spacing: SMD Pad to Track | 175 | 0.0928 | (115.7625, 112.7875) F.Cu: track [GND] on F.Cu / U2.11 [+3V3], needs 0.152 |
| Safe Spacing: Track to Track | 78 | 0.0967 | (112.8882, 102.6513) F.Cu: track [CAM3_POC] on F.Cu / track [DES_CAP_B] on F.Cu, needs 0.102 |
| Safe Spacing: SMD Pad to Via | 31 | 0.0971 | (112.42, 109.7) F.Cu: U2.20 [CAM1_PWR] / via [GND], needs 0.152 |
| Safe Spacing: Copper Region(Filled) to Track | 13 | 0.1213 | (134.664, 104.7425) B.Cu: Copper Region(Filled) / track [GND] on B.Cu, needs 0.254 |
| Safe Spacing: Via to Via | 11 | 0.1047 | (111.5294, 109.4265) F.Cu: via [GND] / via [POC_ISET], needs 0.152 |
| Safe Spacing: Copper Region(Filled) to SMD Pad | 7 | 0.17 | (111.275, 111.25) F.Cu: Copper Region(Filled) / U2.1 [GND], needs 0.254 |
| Safe Spacing: SMD Pad to SMD Pad | 3 | 0.1196 | (130.2501, 106.2552) F.Cu: U4.5 [GND] / U4.1 [+1V2], needs 0.152 |
| Safe Spacing: Board Outline to Copper Region(Filled) | 2 | 0.2505 | (100.8028, 123.8748) In1.Cu: Copper Region(Filled) / Board Outline, needs 0.254 |

KiCad's own rule check at every severity (the release gate counts errors only): 1 via_dangling (warning).

## uno_adp_gmsl12: IMPORT DIFFERS

- copper did not arrive unchanged: zone fill area, mm2
- the known open connections: 4 No Connection

What the import lost or changed:

- 4 pads have a custom outline whose shape this tool does not compare
- 20 track segments shorter than 2.6 um were not imported. No copper is lost: both ends of each lie on the end of a same-net track, or the centre of a pad or via, at least as wide. Longest: 2.5 um, [+1V8] at (108.9300, 112.4000) on B.Cu
- 8 vias are marked filled and capped (via in pad); the editor has no such attribute and imports them as plain vias
- 1 zone arrived as two: our zone outline has a cut-out (0 such on the board), the importer makes the cut-out a second zone of the same net and gives both the whole fill. The fill itself is ours, piece for piece, so the copper is unchanged and is counted once here; re-pouring in the editor would fill the cut-out
- 1 zone fills differ in area by more than 2 % (layer, net, ours, theirs mm2): [(('B.Cu', '+5V'), 7.734, 5.154)]
- 32 keep-out regions arrived prohibiting nothing: ours forbid vias only, and the importer keeps only 'no tracks' (5) and 'no pours' (7). By layer and prohibit set: {'1:[5]': 11, '1:[]': 4, '2:[]': 4, '15:[]': 4, '16:[]': 4, '17:[]': 4, '18:[]': 4, '19:[]': 4, '20:[]': 4, '2:[5]': 30, '15:[5]': 8, '16:[5]': 8, '17:[5]': 8, '18:[5]': 8, '19:[5]': 9, '20:[5]': 8, '1:[5,7]': 12}
- net classes: none arrive (ours: GMSL_50R, MIPI_100R, POWER, set by pattern in .kicad_pro)
- differential pairs: none arrive (ours: 9 in routed/pairs.csv)
- design rules: none arrive; the imported board carries the editor's defaults (0.1016 mm track to track, 0.1524 mm to pads and vias, 0.127 mm minimum track)

Our limits (mm: clearance 0.09, zone to copper 0.1, copper to edge 0.25, hole to copper 0.14, hole to hole 0.2, min track 0.09, min via land 0.25, min drill 0.15): failed, 4 violations.

| Class | Count | Smallest found, mm | Example (KiCad mm) | Judgement |
|---|---|---|---|---|
| No Connection | 4 |  | (119.43, 111.5) B.Cu: C22.1 [+1V0] /  | **known open**: 4 are the two ends of the 2 open connections (see connectivity).  |

JLCPCB capability set (mm: track to track 0.102, pad to track 0.152, via to track 0.152, zone to copper 0.254, copper to edge 0.3, hole to copper 0.176, hole to hole 0.3, min track 0.102, min via land 0.3, min drill 0.2): failed, 7699 violations.

| Class | Count | Smallest found, mm | Example (KiCad mm) |
|---|---|---|---|
| Track Error | 1808 |  | (118.76, 107.8321) F.Cu: track [CAM8_POC] on F.Cu /  |
| Safe Spacing: Track to Via | 1408 | 0.0916 | (135.545, 112.2903) F.Cu: track [SIO5_N] on F.Cu / via [GND], needs 0.152 |
| Safe Spacing: Copper Region(Filled) to Via | 1163 | 0.1005 | (136.1272, 105.2508) B.Cu: Copper Region(Filled) / via [GND], needs 0.254 |
| Safe Spacing: Copper Region(Filled) to Hole | 1158 | 0.1505 | (136.1396, 105.2207) B.Cu 12: Copper Region(Filled) / via [GND], needs 0.254 |
| Safe Spacing: Hole to Track | 668 | 0.1481 | (135.545, 112.3228) F.Cu 12: track [SIO5_N] on F.Cu / via [GND], needs 0.176 |
| Via Size | 481 |  | (117.7356, 107.6721) 12: via [CAM8_POC] /  |
| Safe Spacing: SMD Pad to Track | 312 | 0.0917 | (115.0981, 108.275) F.Cu: track [GMSL8_COAX] on F.Cu / L38.1 [CAM8_PWR], needs 0.152 |
| Safe Spacing: Track to Track | 234 | 0.0917 | (128.0561, 112.5625) F.Cu: track [SIO4_P] on F.Cu / track [SIO10_N] on F.Cu, needs 0.102 |
| Safe Spacing: SMD Pad to Via | 190 | 0.0918 | (113.08, 107.2) F.Cu: L37.2 [CAM7_POC] / via [GND], needs 0.152 |
| Other Spacing: Hole to Hole | 57 | 0.2245 | (115.9386, 110.4224) 12: via [GND] / via [CAM8_POC], needs 0.3 |
| Safe Spacing: Hole to SMD Pad | 55 | 0.15 | (105.49, 108.25) F.Cu 12: L36.2 [CAM6_POC] / via [GND], needs 0.176 |
| Safe Spacing: Copper Region(Filled) to Track | 47 | 0.1005 | (125.9527, 109.3333) In5.Cu: Copper Region(Filled) / track [CAM4_PWR] on In5.Cu, needs 0.254 |
| Safe Spacing: Via to Via | 44 | 0.0945 | (115.9386, 110.4224) F.Cu: via [GND] / via [CAM8_POC], needs 0.152 |
| Safe Spacing: Copper Region(Filled) to SMD Pad | 34 | 0.1005 | (112.175, 105.35) B.Cu: Copper Region(Filled) / U5.1 [GND], needs 0.254 |
| Safe Spacing: Hole to Via | 30 | 0.1595 | (115.9064, 110.4177) F.Cu 12: via [GND] / via [CAM8_POC], needs 0.176 |
| No Connection | 4 |  | (119.43, 111.5) B.Cu: C22.1 [+1V0] /  |
| Safe Spacing: SMD Pad to SMD Pad | 3 | 0.1196 | (123.4501, 111.6448) B.Cu: U10.5 [GND] / U10.1 [+1V2], needs 0.152 |
| Safe Spacing: Board Outline to Copper Region(Filled) | 3 | 0.2505 | (100.8028, 123.8748) In1.Cu: Copper Region(Filled) / Board Outline, needs 0.254 |

KiCad's own rule check at every severity (the release gate counts errors only): 17 track_dangling (warning), 2 via_dangling (warning).

## uno_adp_hdmi: AGREES

- same copper, same netlist, same open connections, nothing unexplained under our limits

What the import lost or changed:

- 39 track segments shorter than 2.6 um were not imported. No copper is lost: both ends of each lie on the end of a same-net track, or the centre of a pad or via, at least as wide. Longest: 2.3 um, [CAM0_SCL] at (110.8000, 118.8035) on F.Cu
- 9 vias are marked filled and capped (via in pad); the editor has no such attribute and imports them as plain vias
- 32 keep-out regions arrived prohibiting nothing: ours forbid vias only, and the importer keeps only 'no tracks' (5) and 'no pours' (7). By layer and prohibit set: {'1:[5]': 15, '1:[]': 4, '2:[]': 4, '15:[]': 4, '16:[]': 4, '17:[]': 4, '18:[]': 4, '19:[]': 4, '20:[]': 4, '2:[5]': 46, '15:[5]': 8, '16:[5]': 8, '17:[5]': 8, '18:[5]': 8, '19:[5]': 8, '20:[5]': 8}
- net classes: none arrive (ours: MIPI_100R, POWER, set by pattern in .kicad_pro)
- differential pairs: none arrive (ours: 24 in routed/pairs.csv)
- design rules: none arrive; the imported board carries the editor's defaults (0.1016 mm track to track, 0.1524 mm to pads and vias, 0.127 mm minimum track)

Our limits (mm: clearance 0.09, zone to copper 0.1, copper to edge 0.25, hole to copper 0.14, hole to hole 0.2, min track 0.09, min via land 0.25, min drill 0.15): passed, 0 violations.


JLCPCB capability set (mm: track to track 0.102, pad to track 0.152, via to track 0.152, zone to copper 0.254, copper to edge 0.3, hole to copper 0.176, hole to hole 0.3, min track 0.102, min via land 0.3, min drill 0.2): failed, 4039 violations.

| Class | Count | Smallest found, mm | Example (KiCad mm) |
|---|---|---|---|
| Track Error | 1377 |  | (114.215, 108.465) F.Cu: track [U2_VREG] on F.Cu /  |
| Safe Spacing: Track to Via | 513 | 0.0912 | (110.3, 104.1129) F.Cu: track [CAM1_SCL] on F.Cu / via [GND], needs 0.152 |
| Safe Spacing: Copper Region(Filled) to Via | 401 | 0.1005 | (123.2603, 110.4) B.Cu: Copper Region(Filled) / via [GND], needs 0.254 |
| Safe Spacing: Copper Region(Filled) to Hole | 399 | 0.1505 | (123.2278, 110.4) B.Cu 12: Copper Region(Filled) / via [GND], needs 0.254 |
| Safe Spacing: Track to Track | 333 | 0.0917 | (109.9866, 104.2683) F.Cu: track [CAM1_D0_N] on F.Cu / track [CAM1_SCL] on F.Cu, needs 0.102 |
| Via Size | 324 |  | (115.6113, 101.6296) 12: via [U2_VREG] /  |
| Safe Spacing: Hole to Track | 255 | 0.1512 | (132.92, 110.8798) F.Cu 12: track [+3V3] on F.Cu / via [GND], needs 0.176 |
| Safe Spacing: SMD Pad to Track | 246 | 0.0917 | (107.2084, 119.5425) F.Cu: track [GND] on F.Cu / J10.9 [CAM0_D0_P], needs 0.152 |
| Other Spacing: Hole to Hole | 45 | 0.2232 | (110.2331, 119.9095) 12: via [GND] / via [CAM0_D0_P], needs 0.3 |
| Safe Spacing: Via to Via | 40 | 0.0932 | (149.4771, 104.0712) F.Cu: via [GND] / via [CAM3_CLK_N], needs 0.152 |
| Safe Spacing: Copper Region(Filled) to SMD Pad | 31 | 0.1005 | (112.3, 110.0) B.Cu: Copper Region(Filled) / C7.2 [GND], needs 0.254 |
| Safe Spacing: SMD Pad to Via | 31 | 0.0923 | (144.1625, 117.055) F.Cu: U3.1 [CAM2_D0_P] / via [CAM2_D0_N], needs 0.152 |
| Safe Spacing: Hole to Via | 16 | 0.1582 | (149.4732, 104.1035) F.Cu 12: via [GND] / via [CAM3_CLK_N], needs 0.176 |
| Safe Spacing: Copper Region(Filled) to Track | 14 | 0.13 | (123.185, 110.3122) B.Cu: Copper Region(Filled) / track [GND] on B.Cu, needs 0.254 |
| Safe Spacing: Hole to SMD Pad | 12 | 0.1573 | (144.5771, 122.6581) F.Cu 12: U3.11 [+1V8] / via [U3_VREG], needs 0.176 |
| Safe Spacing: Board Outline to Copper Region(Filled) | 2 | 0.2505 | (100.8028, 123.8748) In1.Cu: Copper Region(Filled) / Board Outline, needs 0.254 |

KiCad's own rule check at every severity (the release gate counts errors only): 9 track_dangling (warning).

## uno_compute: AGREES

- same copper, same netlist, same open connections, nothing unexplained under our limits

What the import lost or changed:

- 1 pads have a custom outline whose shape this tool does not compare
- 17 track segments shorter than 2.6 um were not imported. No copper is lost: both ends of each lie on the end of a same-net track, or the centre of a pad or via, at least as wide. Longest: 2.1 um, [VBAT_F] at (120.6634, 121.6486) on B.Cu
- 104 vias are marked filled and capped (via in pad); the editor has no such attribute and imports them as plain vias
- 32 keep-out regions arrived prohibiting nothing: ours forbid vias only, and the importer keeps only 'no tracks' (5) and 'no pours' (7). By layer and prohibit set: {'1:[5]': 24, '2:[5]': 63, '15:[5]': 10, '16:[5]': 12, '17:[5]': 13, '18:[5]': 10, '19:[5]': 13, '20:[5]': 10, '1:[]': 4, '2:[]': 4, '15:[]': 4, '16:[]': 4, '17:[]': 4, '18:[]': 4, '19:[]': 4, '20:[]': 4, '2:[5,7]': 2}
- net classes: none arrive (ours: GMSL_50R, MIPI_100R, PCIE_85R, POWER, USB_90R, set by pattern in .kicad_pro)
- differential pairs: none arrive (ours: 22 in routed/pairs.csv)
- design rules: none arrive; the imported board carries the editor's defaults (0.1016 mm track to track, 0.1524 mm to pads and vias, 0.127 mm minimum track)

Our limits (mm: clearance 0.09, zone to copper 0.1, copper to edge 0.25, hole to copper 0.14, hole to hole 0.2, min track 0.09, min via land 0.25, min drill 0.15): passed, 0 violations.


JLCPCB capability set (mm: track to track 0.102, pad to track 0.152, via to track 0.152, zone to copper 0.254, copper to edge 0.3, hole to copper 0.176, hole to hole 0.3, min track 0.102, min via land 0.3, min drill 0.2): failed, 6629 violations.

| Class | Count | Smallest found, mm | Example (KiCad mm) |
|---|---|---|---|
| Safe Spacing: Copper Region(Filled) to Via | 1415 | 0.1005 | (128.55, 121.0) B.Cu: Copper Region(Filled) / via [VCAM], needs 0.254 |
| Safe Spacing: Copper Region(Filled) to Hole | 1409 | 0.1405 | (104.775, 128.9125) B.Cu 12: Copper Region(Filled) / via [USBC_CC2], needs 0.254 |
| Track Error | 1219 |  | (133.73, 118.46) F.Cu: track [VCAM_FB] on F.Cu /  |
| Safe Spacing: Track to Via | 902 | 0.0916 | (120.5468, 122.9752) F.Cu: track [VBAT_P] on F.Cu / via [VCAM_FB], needs 0.152 |
| Via Size | 441 |  | (128.3, 121.0) 12: via [VCAM] /  |
| Safe Spacing: Hole to Track | 425 | 0.1423 | (120.5468, 122.9427) F.Cu 12: track [VBAT_P] on F.Cu / via [VCAM_FB], needs 0.176 |
| Safe Spacing: Track to Track | 240 | 0.0917 | (133.294, 117.0614) F.Cu: track [VCAM_FB] on F.Cu / track [VCAM_BST] on F.Cu, needs 0.102 |
| Safe Spacing: SMD Pad to Track | 192 | 0.0917 | (133.49, 117.2211) F.Cu: track [VCAM_FB] on F.Cu / C18.2 [VCAM_SW], needs 0.152 |
| Safe Spacing: SMD Pad to Via | 82 | 0.0927 | (104.775, 128.8725) F.Cu: C38.1 [+5V] / via [USBC_CC2], needs 0.152 |
| Other Spacing: Hole to Hole | 74 | 0.2226 | (135.355, 119.53) 12: via [VCAM] / via [VCAM], needs 0.3 |
| Safe Spacing: Copper Region(Filled) to SMD Pad | 57 | 0.1005 | (104.3469, 128.7258) F.Cu: Copper Region(Filled) / C38.1 [+5V], needs 0.254 |
| Safe Spacing: Via to Via | 48 | 0.0926 | (123.7899, 138.4945) F.Cu: via [USB0_SS_TX1_N] / via [GND], needs 0.152 |
| Safe Spacing: Hole to SMD Pad | 32 | 0.1577 | (110.5425, 127.7) F.Cu 12: D3.6 [] / via [GND], needs 0.176 |
| Safe Spacing: Hole to Via | 32 | 0.1576 | (102.1026, 128.7978) F.Cu 12: via [I2C_SCL] / via [USBC_INT_N], needs 0.176 |
| Safe Spacing: Copper Region(Filled) to Track | 30 | 0.1005 | (129.325, 104.589) F.Cu: Copper Region(Filled) / track [GND] on F.Cu, needs 0.254 |
| Safe Spacing: Copper Region(Filled) to TH Pad | 13 | 0.1005 | (102.3, 125.9302) F.Cu: Copper Region(Filled) / J7.SH [GND], needs 0.254 |
| Safe Spacing: Copper Region(Filled) to Copper Region(Filled) | 7 | 0.2 | (135.6344, 113.4045) B.Cu: Copper Region(Filled) / Copper Region(Filled), needs 0.254 |
| Safe Spacing: TH Pad to Track | 6 | 0.0993 | (107.0379, 125.8418) F.Cu: track [I2C_SDA] on F.Cu / J7.SH [GND], needs 0.152 |
| Safe Spacing: Board Outline to Copper Region(Filled) | 3 | 0.2505 | (159.8748, 100.8028) In4.Cu: Copper Region(Filled) / Board Outline, needs 0.254 |
| Safe Spacing: TH Pad to TH Pad | 2 | 0.136 | (105.1682, 133.2205) F.Cu: J7. [] / J7.SH [GND], needs 0.152 |

KiCad's own rule check at every severity (the release gate counts errors only): 1 track_dangling (warning), 6 via_dangling (warning).

## uno_som: AGREES

- set aside as artefacts: 4 Safe Spacing: Copper Region(Filled) to Prohibited Region
- same copper, same netlist, same open connections, nothing unexplained under our limits

What the import lost or changed:

- 5 track segments shorter than 2.6 um were not imported. No copper is lost: both ends of each lie on the end of a same-net track, or the centre of a pad or via, at least as wide. Longest: 2.3 um, [CSI0_CLK_P] at (127.6000, 104.4073) on B.Cu
- blind vias arrived as blind: ours {'F.Cu-In3.Cu': 88}, theirs {'F.Cu-In3.Cu': 88}
- 102 vias are marked filled and capped (via in pad); the editor has no such attribute and imports them as plain vias
- 32 keep-out regions arrived prohibiting nothing: ours forbid vias only, and the importer keeps only 'no tracks' (5) and 'no pours' (7). By layer and prohibit set: {'1:[5]': 11, '1:[]': 4, '2:[]': 4, '15:[]': 4, '16:[]': 4, '17:[]': 4, '18:[]': 4, '19:[]': 4, '20:[]': 4, '2:[5]': 18, '15:[5]': 8, '16:[5]': 8, '17:[5]': 8, '18:[5]': 8, '19:[5]': 8, '20:[5]': 8, '1:[5,7]': 1, '2:[5,7]': 1, '15:[5,7]': 1, '16:[5,7]': 1, '17:[5,7]': 1, '18:[5,7]': 1, '19:[5,7]': 1, '20:[5,7]': 1}
- net classes: none arrive (ours: MIPI_100R, PCIE_85R, POWER, USB_90R, set by pattern in .kicad_pro)
- differential pairs: none arrive (ours: 20 in routed/pairs.csv)
- design rules: none arrive; the imported board carries the editor's defaults (0.1016 mm track to track, 0.1524 mm to pads and vias, 0.127 mm minimum track)

Our limits (mm: clearance 0.075, zone to copper 0.1, copper to edge 0.25, hole to copper 0.125, hole to hole 0.2, min track 0.075, min via land 0.25, min drill 0.15): failed, 4 violations.

| Class | Count | Smallest found, mm | Example (KiCad mm) | Judgement |
|---|---|---|---|---|
| Safe Spacing: Copper Region(Filled) to Prohibited Region | 4 | 0.0 | (113.8, 132.6) In1.Cu: Copper Region(Filled) / Prohibited Region, needs 0 | **artefact**: pcbnew finds 0.000000 mm2 of zone fill inside the no-pour keep-outs: the fill stops exactly on the keep-out's edge, and the editor counts touching (distance 0, required 0) as a violation |

JLCPCB capability set (mm: track to track 0.102, pad to track 0.152, via to track 0.152, zone to copper 0.254, copper to edge 0.3, hole to copper 0.176, hole to hole 0.3, min track 0.102, min via land 0.3, min drill 0.2): failed, 5663 violations.

| Class | Count | Smallest found, mm | Example (KiCad mm) |
|---|---|---|---|
| Track Error | 996 |  | (112.1123, 120.1123) F.Cu: track [DBG_UART_TXD] on F.Cu /  |
| Safe Spacing: Copper Region(Filled) to Via | 952 | 0.1005 | (125.2, 138.0575) B.Cu: Copper Region(Filled) / via [GND], needs 0.254 |
| Safe Spacing: Copper Region(Filled) to Hole | 949 | 0.1505 | (124.9713, 137.5326) B.Cu 12: Copper Region(Filled) / via [USB0_HS_P], needs 0.254 |
| Safe Spacing: Track to Via | 808 | 0.0761 | (135.5595, 134.6799) F.Cu: track [USB0_HS_N] on F.Cu / via [+1V8_SOM], needs 0.152 |
| Safe Spacing: Track to Track | 672 | 0.0767 | (128.4333, 134.643) F.Cu: track [USB0_SS_RX0_P] on F.Cu / track [USB0_SS_RX0_N] on F.Cu, needs 0.102 |
| Safe Spacing: Hole to Track | 552 | 0.1267 | (125.5132, 135.1056) F.Cu 12: track [FAN_PWM] on F.Cu / via [+1V8_SOM], needs 0.176 |
| Via Size | 379 |  | (109.3319, 119.9246) 12: via [DBG_UART_TXD] /  |
| Safe Spacing: SMD Pad to Track | 95 | 0.0798 | (128.6197, 134.3394) F.Cu: track [USB0_SS_RX0_N] on F.Cu / U1.75 [USB0_SS_RX1_P], needs 0.152 |
| Safe Spacing: SMD Pad to Via | 64 | 0.0801 | (135.5702, 134.3099) F.Cu: U1.87 [] / via [+1V8_SOM], needs 0.152 |
| Safe Spacing: Hole to SMD Pad | 47 | 0.1451 | (135.5531, 134.3375) F.Cu 12: U1.87 [] / via [+1V8_SOM], needs 0.176 |
| Safe Spacing: Hole to Via | 46 | 0.1545 | (120.5778, 101.6947) F.Cu 12: via [GND] / via [PCIE_RX_N], needs 0.176 |
| Other Spacing: Hole to Hole | 43 | 0.2195 | (109.0965, 138.2738) 12: via [+1V8_SOM] / via [VPH_PWR], needs 0.3 |
| Safe Spacing: Via to Via | 38 | 0.0895 | (109.0965, 138.2738) F.Cu: via [+1V8_SOM] / via [VPH_PWR], needs 0.152 |
| Safe Spacing: Copper Region(Filled) to Track | 8 | 0.1005 | (131.7425, 103.524) B.Cu: Copper Region(Filled) / track [GND] on B.Cu, needs 0.254 |
| Safe Spacing: Copper Region(Filled) to SMD Pad | 6 | 0.17 | (124.6, 135.9225) B.Cu: Copper Region(Filled) / P3.28 [GND], needs 0.254 |
| Safe Spacing: Copper Region(Filled) to Prohibited Region | 4 | 0.0 | (113.8, 132.6) In1.Cu: Copper Region(Filled) / Prohibited Region, needs 0 |
| Safe Spacing: Board Outline to Copper Region(Filled) | 4 | 0.2505 | (159.8748, 139.1972) In1.Cu: Copper Region(Filled) / Board Outline, needs 0.254 |

KiCad's own rule check at every severity (the release gate counts errors only): 2 track_dangling (warning), 15 via_dangling (warning).

## uno_capture: AGREES

- the known open connections: 4 No Connection
- same copper, same netlist, same open connections, nothing unexplained under our limits

What the import lost or changed:

- 8 pads have a custom outline whose shape this tool does not compare
- 54 track segments shorter than 2.6 um were not imported. No copper is lost: both ends of each lie on the end of a same-net track, or the centre of a pad or via, at least as wide. Longest: 2.3 um, [US1_TRIG_5V] at (131.0652, 101.4465) on B.Cu
- blind vias arrived as blind: ours {'F.Cu-In3.Cu': 111}, theirs {'F.Cu-In3.Cu': 111}
- 46 vias are marked filled and capped (via in pad); the editor has no such attribute and imports them as plain vias
- 1 zone arrived as two: our zone outline has a cut-out (1 such on the board), the importer makes the cut-out a second zone of the same net and gives both the whole fill. The fill itself is ours, piece for piece, so the copper is unchanged and is counted once here; re-pouring in the editor would fill the cut-out
- 50 keep-out regions arrived prohibiting nothing: ours forbid vias only, and the importer keeps only 'no tracks' (5) and 'no pours' (7). By layer and prohibit set: {'1:[5]': 29, '2:[5]': 19, '15:[5]': 8, '16:[5]': 8, '17:[5]': 8, '18:[5]': 8, '19:[5]': 8, '20:[5]': 8, '21:[5]': 8, '22:[5]': 17, '23:[5]': 8, '24:[5]': 8, '1:[]': 4, '2:[]': 4, '15:[]': 4, '16:[]': 4, '17:[]': 4, '18:[]': 4, '19:[]': 4, '20:[]': 4, '21:[]': 4, '22:[]': 6, '23:[]': 4, '24:[]': 4}
- net classes: none arrive (ours: MIPI_100R, POWER, set by pattern in .kicad_pro)
- differential pairs: none arrive (ours: 14 in routed/pairs.csv)
- design rules: none arrive; the imported board carries the editor's defaults (0.1016 mm track to track, 0.1524 mm to pads and vias, 0.127 mm minimum track)

Our limits (mm: clearance 0.075, zone to copper 0.1, copper to edge 0.25, hole to copper 0.125, hole to hole 0.2, min track 0.075, min via land 0.25, min drill 0.15): failed, 4 violations.

| Class | Count | Smallest found, mm | Example (KiCad mm) | Judgement |
|---|---|---|---|---|
| No Connection | 4 |  | (116.25, 134.31) F.Cu: J3.23 [CAN9_H] /  | **known open**: 4 are the two ends of the 2 open connections (see connectivity).  |

JLCPCB capability set (mm: track to track 0.102, pad to track 0.152, via to track 0.152, zone to copper 0.254, copper to edge 0.3, hole to copper 0.176, hole to hole 0.3, min track 0.102, min via land 0.3, min drill 0.2): failed, 28226 violations.

| Class | Count | Smallest found, mm | Example (KiCad mm) |
|---|---|---|---|
| Track Error | 7821 |  | (105.05, 105.69) F.Cu: track [GND] on F.Cu /  |
| Safe Spacing: Track to Via | 4898 | 0.075 | (125.7428, 116.9286) F.Cu: track [ADP_SPARE0_N] on F.Cu / via [+1V2], needs 0.152 |
| Safe Spacing: Copper Region(Filled) to Via | 3988 | 0.1005 | (135.46, 112.8125) F.Cu: Copper Region(Filled) / via [GND], needs 0.254 |
| Safe Spacing: Copper Region(Filled) to Hole | 3978 | 0.1505 | (135.46, 112.7875) F.Cu 12: Copper Region(Filled) / via [GND], needs 0.254 |
| Safe Spacing: Hole to Track | 3459 | 0.125 | (125.7557, 116.9072) F.Cu 12: track [ADP_SPARE0_N] on F.Cu / via [+1V2], needs 0.176 |
| Via Size | 1101 |  | (118.6206, 117.3994) 12: via [+1V2] /  |
| Safe Spacing: SMD Pad to Track | 954 | 0.075 | (135.1441, 125.6659) F.Cu: track [GND] on F.Cu / J2.12 [CSI2_D0_N], needs 0.152 |
| Safe Spacing: Track to Track | 660 | 0.0757 | (104.3589, 114.7795) F.Cu: track [+3V3] on F.Cu / track [+1V2] on F.Cu, needs 0.102 |
| Safe Spacing: Copper Region(Filled) to Track | 590 | 0.1005 | (134.459, 116.75) F.Cu: Copper Region(Filled) / track [+3V3] on F.Cu, needs 0.254 |
| Safe Spacing: SMD Pad to Via | 316 | 0.075 | (124.13, 106.3086) F.Cu: J4.22 [US5_TRIG_5V] / via [GND], needs 0.152 |
| Safe Spacing: Hole to SMD Pad | 133 | 0.125 | (123.9094, 116.7425) F.Cu 12: U1.M16 [] / via [GND], needs 0.176 |
| Safe Spacing: Hole to Via | 88 | 0.1518 | (137.7089, 138.0057) F.Cu 12: via [GND] / via [U9_C1P], needs 0.176 |
| Other Spacing: Hole to Hole | 75 | 0.2018 | (137.7042, 137.9811) 12: via [GND] / via [U9_C1P], needs 0.3 |
| Safe Spacing: Copper Region(Filled) to SMD Pad | 71 | 0.1005 | (134.175, 105.04) F.Cu: Copper Region(Filled) / J4.2 [US0_TRIG_5V], needs 0.254 |
| Safe Spacing: Via to Via | 60 | 0.1018 | (137.7042, 137.9811) F.Cu: via [GND] / via [U9_C1P], needs 0.152 |
| Safe Spacing: Copper Region(Filled) to Copper Region(Filled) | 15 | 0.1003 | (138.1894, 115.9753) F.Cu: Copper Region(Filled) / Copper Region(Filled), needs 0.254 |
| Safe Spacing: SMD Pad to SMD Pad | 10 | 0.1196 | (103.6125, 121.2) F.Cu: U20.2 [] / U20.1 [IMU0_MISO], needs 0.152 |
| Safe Spacing: Board Outline to Copper Region(Filled) | 5 | 0.2505 | (100.3821, 100.2706) In8.Cu: Copper Region(Filled) / Board Outline, needs 0.254 |
| No Connection | 4 |  | (116.25, 134.31) F.Cu: J3.23 [CAN9_H] /  |

KiCad's own rule check at every severity (the release gate counts errors only): 98 track_dangling (warning), 8 via_dangling (warning).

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
