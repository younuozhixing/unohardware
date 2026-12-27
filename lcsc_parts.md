# LCSC / JLCPCB SMT availability for the UNO hardware BOM

> **Superseded 30 Nov 2026.** This is the first lookup, keyed on the part strings the BOM had before the
> swaps it proposed. The table the build reads is `tools/lcsc.csv` (`make lcsc` re-reads its stock), and
> `bom_analysis.md` has the current state under "Supply at 嘉立创". `lcsc_parts.csv` is kept as the record
> of what was searched, not as current data.

Looked up the 113 unique `part` strings from the six BOMs against the JLCPCB SMT
parts catalogue (the same library 嘉立创 / JLCPCB assembly and LCSC draw from).
One row per part, with C-number, stock and JLC library type, is in `lcsc_parts.csv`.

## How it was looked up

Only one endpoint returned usable, structured data:

`POST https://jlcpcb.com/api/overseas-pcb-order/v1/shoppingCart/smtGood/selectSmtComponentList`
with `{"keyword": "...", "currentPage": 1, "pageSize": 25}`.

It returns per part: `componentCode` (C-number), `stockCount`,
`componentLibraryType` (`base` = JLC Basic, `expand` = Extended), brand, MPN,
package and a spec summary. Raw responses were kept in a scratch directory under
`/tmp`, not in the repo. Requests were paced at ~1 per second.

The other candidates did not work: `wmsc.lcsc.com/ftps/wm/search/global` returns
403 from CloudFront, `so.szlcsc.com` returns an anti-bot JS challenge (HTTP 203),
and `www.lcsc.com/search` is JS-rendered. Product detail pages
(`https://www.lcsc.com/product-detail/<C-number>.html`) do load and were used only
to cross-check a few stock counts; molex.com is unreachable from this network.

Passives written generically in the BOM ("100n 0201", "10u 0402") were mapped to a
real MPN of the same value, package and a sensible voltage/tolerance for the
function column (e.g. 100 nF 0201 → 10 V X5R, 100 V rails → 100 V parts). Any
substitution at that level is a value/package match, not a manufacturer match, so
the MPN is a suggestion, not a requirement.

## Counts

| | |
|---|---|
| unique part strings | 113 |
| copper only (test pads, "no part") | 2 |
| real components | 111 |
| found with a C-number | 108 |
| in stock now | 99 |
| exact part listed but 0 stock | 9 |
| not in the catalogue at all | 3 |

Library type: only 12 of the 111 are **JLC Basic** (essentially the common 0402 /
0603 / 0805 capacitors). Everything else, including every 0201 passive and every
0201 resistor, is **Extended** — expect extended-part setup fees and per-unique-part
loading charges for the fine-pitch half of the design.

## No stocked exact match — hardest to replace first

**Status 30 Nov:** items 5 and 10–13 are applied in `tools/model.py` (drop-in: same
footprint, same value). Items 1–3 cannot be solved by a swap; 4 and 6–9 are the
footprint-level swaps being checked against the land patterns.

1. **IMDT IM-SOM-8553** (compute module, 1 pc). Not in the catalogue under any
   spelling: `IM-SOM-8553`, `SOM-8553`, `IMDT`, `QCS8550 module` all return
   nothing. No alternative on LCSC — this has to be a consigned / direct purchase
   from IMDT. A replacement SOM would sit on a different 504-pad BGA land pattern,
   i.e. a full board respin.

2. **Lattice LFCPNX-100-9CBG256I** (capture FPGA, 1 pc) — **replaced 27 Dec.**
   The whole 256-ball CertusPro-NX family is at zero on 立创商城: the CBG256
   (C19979134), the 9 x 9 mm 0.5 mm ASG256 (9ASG256I C19979105, 7ASG256I
   C19979105/…); only a JLCPCB-created placeholder exists (C9900279441, 0 stock,
   package mislabelled "256-WLCSP"). Digi-Key's next date is 2027-06-29 and its
   order was 25 pieces at 800 CNY each. The board now uses the **AMD Artix-7
   XC7A100T-2CSG324I, C1521791, 170 in stock on 27 Dec, $153.62** (324-ball
   CSG324, 15 x 15 mm, 0.8 mm pitch; Extended library). The pin-compatible
   **XC7A50T-2CSG324I, C3277434, 131 in stock** fits the same 324 balls and pinout
   if the 100T runs out; the RTL uses 27,383 LUT (43 % of the 100T, 97 % of the
   50T), so the 100T is the design part. `tools/capture.py` was rewritten for the
   Artix-7 banks, supplies and Master SPI x1 configuration (see `audit.md`,
   Fourteenth pass).

3. **u-blox MAYA-W261-00B** (Wi-Fi 6 / BT, 1 pc). Listed with exactly one piece in
   stock (C19942031); MAYA-W260-00B likewise has one. Effectively distributor-only.
   Closest stocked alternative: **u-blox MAYA-W166-00B, C5441012, 24 pcs** — LGA-76,
   NXP IW416, Wi-Fi 5 + BT 5, SDIO/UART. Different pinout, different land pattern,
   one Wi-Fi generation older: **needs a board and BSP change**. Ampak AP6275S
   (C2918717, 367) is the other stocked SDIO Wi-Fi/BT module, also a footprint change.

4. **GCT USB4080-03-A** (USB-C receptacle, 1 pc). Exact part is a new-arrival
   listing at 0 stock (C6907285); no other USB4080 variant exists on the site.
   Alternatives: **GCT USB4056-03-A, C7407280, 659 pcs** (same brand, 24-pin
   right-angle SMD, but a different body height/shell than the 3.16 mm top-mount
   4080), or **XKB U262-241N-4BV60, C388659, 474 pcs** (24-pin). No 24-pin Type-C
   with the USB4080 land pattern is stocked — **assume a board change**.

5. **Molex 46765-0001** (micro-HDMI, 4 pcs). Exact part 0 stock (C585444, and the
   0467650001 spelling C3037614 is also 0). Same-series alternatives are stocked:
   **46765-0301, C563877, 2123 pcs** and **46765-1001, C563878, 6486 pcs**. Both
   are 19-pin right-angle SMD micro-HDMI; the suffix variants differ in shell/peg
   detail. The repo footprint is drawn for the `46765-0xxx` group, so -0301 is the
   likely drop-in — but this is inference: molex.com is blocked here, so the
   drawings could not be compared. **Verify the drawing before swapping.**
   *Applied 30 Nov:* `HDMI_D` now names the **46765-0301** (C563877, 1.4503 USD at
   100). The shell height is unconfirmed, so re-check it before the case is cut.

6. **Amphenol F32Q-1A7H1-11018** (18-pin 0.5 mm FFC, 1 pc). Exact part 0 stock
   (C3167945); the rest of the family (6…60 pin) is stocked, the 18-pin is not.
   Alternatives, all with a different body/pad pattern (**board change**):
   **Hirose FH12-18S-0.5SH(55), C506792, 2534** (bottom contact, hinged lid),
   JUSHUO AFC01-S18FCA-00 C262666 (81 k), XUNPU FPC-05F-18PH20 C2856802 (12 k).

7. **Bourns SRP3012TA-3R3M** (3.3 µH buck inductor, 1 pc). Exact part 0 stock, and
   almost the whole SRP3012TA range is at zero. Alternative:
   **TDK SPM3012T-3R3M-LR, C307802, 3757** — 3.3 µH, 177 mΩ, Isat 2.8 A, Irms
   1.8 A versus 191 mΩ / 3.1 A / 2 A on the Bourns, in a 3.2x3.0 mm body instead of
   3.5x3.2 mm. Electrically close; check the pads before swapping. Sunlord
   WPN3012H3R3MT C98356 (1161) is cheaper but weaker (Isat 2.2 A).

8. **Bourns SF-2410FP700W-2** (2410 7 A fuse, 1 pc). 0 stock. **Littelfuse
   0451007.MRL, C99548, 6274** is a 2410 7 A fast-acting fuse on the same land
   pattern, but it is rated 125 V AC/DC against the Bourns 125 V DC spec — confirm
   the interrupting rating for the battery input before substituting.

9. **Coilcraft XGL5020-332MEC / XGL5020-222MEC** (2.2/3.3 µH power inductors,
   compute bucks). Both 0 stock; XGL5020 is distributor-only here. Alternatives:
   **Sunlord MWSA0518S-3R3MT, C408346, 8422** (3.3 µH, 58 mΩ, 4.5 A vs the Coilcraft
   27 mΩ / 6.5 A — ~30 % less current margin, check the LM65645 peak) and
   **MWSA0503S-2R2MT, C408408, 5196** (2.2 µH, 29 mΩ, 7 A). 5.4x5.2 mm bodies versus
   5.3x5.5 mm: verify the pads. **Superseded 27 Dec:** the compute board's three
   bucks are now TI TPS54560DDAR (C31966, 22821) with Coilcraft XGL6030-682MEC
   6.8 µH (C3911557, 445) and PDS560-13 catch diodes (C96109, 4433); neither
   XGL5020 nor the LM65645-Q1 is used any more (see `compute-board/README.md`).

10. **Abracon ABM11-25.000MHZ-D2X-T3** (crystal, 1 pc). 0 stock; the reel-size
    variant **ABM11-25.000MHZ-D2X-T, C6455117, 1590** is the identical crystal
    (25 MHz, CL 10 pF, ±20 ppm, ESR 100 Ω) in a 1 k reel. Drop-in, no board change.
    *Applied 30 Nov:* `XTAL25` is the **-T** (C6455117, 1.3191 USD at 100).

11. **Murata LQW18CNR65J00D** (PoC inductor, 16 pcs). No listing at all for the
    D suffix. **LQW18CNR65J0ZD, C1857960, 1350** is the same 650 nH / 430 mA /
    520 mΩ 0603 part with a different plating/packaging suffix — drop-in. The
    AEC-Q200 version LQW18CNR65J0HD (C6584860, 4978) also works.
    *Applied 30 Nov:* `L_POC1` is the **-J0ZD** (C1857960, 0.1052 USD at 100).

12. **ams OSRAM LT QH9G-Q2OO-25-2Z4Y-5-R18** (status LED, 1 pc). Exactly one piece
    in stock. **LT QH9G-Q2OO-25-2Z4Y, C7498943, 1469** is the same colour bin
    without the -5-R18 sorting suffix: 0402, drop-in.
    *Applied 30 Nov:* `LED` is the **-2Z4Y** (C7498943, 0.2232 USD at 100).

13. **554k 0201** (HDMI adapter, 1 pc). No 554 k 0201 resistor exists in the
    catalogue — the value, the "554k Ω" spelling and the exact E96 MPNs
    (0201WMF5543TEE, RC0201FR-07554KL, RTT015543FTH) all return zero.
    **YAGEO RC0201FR-07562KL (562 k), C432225, 6233** is +1.4 % in value and the
    same footprint (no board change). If the divider ratio is critical, 549 k
    C2766531 has only 19 pcs.
    *Applied 30 Nov:* the HDMI card's `R_top` is **562k** (feedback 0.765 V gives a
    5.067 V rail instead of 5.000 V; the buck's own tolerance is wider).

## In stock, but thin (pre-buy these)

These are the parts where "found" is not the same as "you can build 100 boards":

| part | C-number | stock |
|---|---|---|
| ams OSRAM status LED bin | C2900034 | 1 |
| u-blox MAYA-W261-00B | C19942031 | 1 |
| Amphenol F32Q-1A7H1-11060 | C3169740 | 9 |
| MAX20087ATPB/VY+ | C3216884 | 10 |
| TI SN74LV8T245RKSR | C20345800 | 20 |
| MAX96724GTN/VY+ | C18198080 | 27 |
| ECS-TXO-2016-33-250-TR | C2451474 | 30 |
| SN65DPHY440SSRHRR | C2652790 | 40 |
| LM65645SRZTRQ1 | C49256228 | 49 |
| 402R 1% 0201 | C364157 | 50 (no other 402 Ω 0201 has more than 76) |

The other MAX20087/MAX96724/DPHY440 reel suffixes are also thin, so none of the
video-side line items can be re-ordered cheaply later.

**28 Dec:** this table is the 30 Nov snapshot. On 27 Dec SN65DPHY440SSRHRR was
back at 3139 in stock (C2652790) and the LM65645SRZTRQ1 is no longer on any
board; `tools/lcsc.csv` and `bom_analysis.md` hold the current stock.

## Verified vs inferred

Verified against live responses in this run: every C-number, stock count and
library type in `lcsc_parts.csv`; that IM-SOM-8553 / LQW18CNR65J00D / 554k 0201 are
absent; that the LFCPNX ASG256 family was at zero on 30 Nov (and the whole 256-ball family on 27 Dec); that the USB4080 and
F32Q-1A7H1-11018 are at zero.

Inferred, not verified: the suffix differences inside the Molex 46765 family
(molex.com unreachable) and the exact mechanical compatibility of the USB4056,
MWSA/SPM inductor, SPM3012 and FH12 substitutes — for all of those the electrical
ratings were read from the catalogue but the land patterns were not compared
dimension-by-dimension, since the drawings could not be downloaded.

Not checked at all: price breaks and MOQ, non-stocked distributor stock, and
whether JLC's own assembly quote accepts each Extended part at the required
quantity — that is only decided when the BOM is actually uploaded to JLCPCB.
