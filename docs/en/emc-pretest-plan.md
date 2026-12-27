# EMC / ESD pre-test plan (first-article stage)

This answers section 3.4 of the production gap list (`docs/en/production-gap-list.md`): the boards
carry component-level protection only (battery-input TVS, ESD on USB / CAN / ultrasonic / IMU /
cameras, camera current-limit switches) and nothing system-level — no input EMI filter, no chassis
ground or shielding strategy, no argument for cable common-mode suppression, nothing measured, no
pre-test plan. This note gives the first-article pre-test path, system-level protection advice and
a rework log template.

**Be clear about the limits**: this is a plan, not a result. No EMC test has been run and there is
no EMC simulation; the standards, levels and margin targets below are proposals and must be
confirmed against the final product's market and certification requirements (automotive,
industrial, consumer). The boards of this revision do not carry the system-level filtering of
section 4, so a first-time pass of the first article is **not expected** — the point of the first
article is to measure a baseline and find the main emitters before deciding what to spend on the
re-opened design.

## 1. Now: the protection already on the boards (component level)

| Where | Part fitted | What it does |
|---|---|---|
| 24 V battery input (compute board J8 `BATT`, 18–36 V) | fuse Littelfuse 0451007.MRL (7 A fast) → ideal diode (Vishay SiS862ADN + controller) → TVS Vishay SMBJ36A (36 V standoff, clamps at 58.1 V at 10.3 A, 600 W unidirectional) | overcurrent, reverse polarity, surge clamping; **then straight into the three 60 V bucks (TI TPS54560, 65 V absolute maximum)**, with no EMI filter at all |
| USB-C (compute board J7) | 3× ESD4 (TI TPD4E05U06DQAR, 0.5 pF 4-channel): USB 2.0 pair, CC, two super-speed pairs | ESD at the connector pins |
| Capture board CAN ×10 | 10× CAN_ESD (TI ESD2CAN24DCKRQ1, 24 V, 3 pF) + CAN termination; transceiver TI TCAN1046AVDYYRQ1 | ESD at the bus pins |
| Capture board ultrasonic / GPIO / IMU | 5× ESD8 (TI TPD8E003DQDR, 8-channel) + a series resistor on every line; +5V_SENS through a TPS2553 current-limit switch (J3 external IMU and J4 twelve-channel ultrasonic share it, about 1.0 A) | pin ESD, overcurrent |
| Capture board RS-232 / RS-485 | TI TRSF3232E (RS-232), TI THVD1420 (RS-485) transceivers, series resistors | no separate TVS or common-mode choke |
| Adapter cards (HDMI card, GMSL cards) | 5 V current limit per camera (TPS2553); HDMI card 8× ESD4; GMSL cards with PoC switch and PoC filter (650 nH + 47 µH, inductors L_POC / L_POC1, ADI circuit M-2L-300-01, ≤300 mA per channel) | camera supply overcurrent, pin ESD, coax feed isolation |
| Fan (compute board J9) | +5 V / FAN_N, 0.12 A (0.56 W), 30 mm fan | no parallel capacitor, no series ferrite |
| Radio (compute board J10 / J11 U.FL) | two antennas, Wi-Fi / Bluetooth (u-blox MAYA-W2, consigned) | the radio needs its own certification; outside this plan |

Enclosure: two 3D-printed plastic shells + an aluminium finned heat-sink lid (a model, not measured); no metal chassis, no shield, no chassis ground.

## 2. Applicable standards (product position to be confirmed first)

| Position | Emission | Immunity | Transient / ESD |
|---|---|---|---|
| Automotive / mobile platform (assuming a 24 V battery, CAN and GMSL2) | CISPR 25 (automotive, RE / CE) | ISO 11452-4 (BCI), ISO 11452-2 (radiated immunity) | ISO 7637-2 (supply-line transients), ISO 16750-2 (including load dump), ISO 10605 (ESD); vehicle approval goes through UNECE R10 |
| Industrial / general | CISPR 32 / EN 55032 (Class B residential, Class A industrial) | IEC 61000-6-2, IEC 61000-4-3 (radiated), -4-6 (conducted) | IEC 61000-4-2 (ESD), -4-4 (EFT/B), -4-5 (surge), -4-8 (power-frequency magnetic field) |

Advice:
- Confirm first whether the box goes on a vehicle, whether E-mark / R10 is needed, and the target market (residential Class B is about 10 dB stricter than industrial Class A).
- Budget the first article against the stricter **automotive CISPR 25 Class 5**; on an industrial route, take a baseline at level 3 of IEC 61000-6-2/-6-4 first. Update the table in section 5 once the formal limits are confirmed.
- A 24 V load dump (ISO 16750-2: up to about 151 V unsuppressed) is far above the 58.1 V clamp of TVS36;
  a real 24 V vehicle battery needs front-end surge suppression (such as the overvoltage turn-off in an ideal-diode controller, or a dedicated
  load-dump suppressor) — a known gap in this revision of the boards.

## 3. Ports and cables (wire the pre-test as listed)

| Port / connector | Board | Cable (typical length) | Protection fitted | Main risk | Advice (for the re-opened production design) |
|---|---|---|---|---|---|
| Battery 24 V `J8 BATT` (2 supply pins + GND) | compute board | supply lead 0.5–1 m, with a battery or a battery simulator | fuse, ideal diode, TVS36 | conducted emission (the three bucks' input ripple, 150 kHz–30 MHz), 7637 transients, common mode | add a π filter at J8: common-mode choke + X capacitor + input ceramic/electrolytic, TVS close to the connector; a ferrite at the harness entry |
| USB-C `J7` | compute board | USB cable 0.5–1 m | 3× ESD4 | common-mode radiation (super-speed pairs), ESD to the connector shell | a common-mode choke or common-mode capacitors on the super-speed pairs; connector shield 360° to ground; CC already has ESD |
| Camera coax `J20–J23` (4-channel GMSL) / `J20–J31` (12-channel) | GMSL card | coax 1–3 m, PoC over the coax | PoC filter (650 nH + 47 µH), PoC current limit, unshielded U.FL jacks | common-mode current on the coax shield is the main radiation path at 300 MHz–3 GHz; harmonics of the 1.5 Gbps clock | use shielded board-edge connectors earthed 360°; a common-mode choke at the coax entry (after the PoC filter, before the connector); shield to chassis ground |
| HDMI / MIPI cameras `J10–J13` | HDMI card | HDMI cable 0.5–1 m | 8× ESD4, TPS2553 per channel | TMDS common-mode radiation 100 MHz–2 GHz; ESD | common-mode chokes; connector shield grounded; series resistors close to the connector |
| CAN ×10 | capture board | twisted pair 0.5–2 m, bus termination | CAN_ESD ×10, termination | common-mode radiation (the main BCI coupling path), ESD, transients | common-mode choke + split termination (two 60 Ω with a mid-point capacitor to ground), CAN_ESD close to the connector |
| RS-232 / RS-485 | capture board | cable 1–3 m | series resistors, no TVS | ESD, EFT and common mode on long external lines | TVS + common-mode choke + current-limiting resistor (PTC or series) per line |
| Ultrasonic ×12 `J4` (FFC60) | capture board | probe cable 0.5–2 m | ESD8 ×5, TPS2553, series resistors | EFT / ESD and common mode on long probe cables | an RC low-pass with capacitance to ground per line, or a ferrite; probe-side shield grounded |
| External IMU / sensors `J3` (FFC60) | capture board | flat cable 0.1–0.5 m | ESD8, TPS2553 | flat-cable common mode | ground wires beside the signals, as short as possible; a common-mode choke if needed |
| GPIO / other `ESD8` channels | capture board | flat cable / harness | ESD8 + series resistors | ESD, EFT | keep the series resistors close to the connector |
| Fan `J9` (+5 V / FAN_N) | compute board | 30 mm fan, short leads | none | commutation noise of the brushed / brushless motor (conducted + radiated) | 100 nF across the fan + a series ferrite; for PWM speed control add a freewheel diode and choose the PWM frequency |
| Board-to-board `P1/J1`, `J5/J6`, `J2/P1`, `J12` FFC | compute board / capture board / adapter card / module frame | board-to-board, 0.1–0.5 m FFC | — | common mode on internal flat cables | ground wires beside the signals, shortest length; the accelerator flex (not designed) as differential pairs with ground |
| Antennas `J10` / `J11` U.FL | compute board | coax antenna | — | the radio needs its own certification (SRRC / CE-RED / FCC and so on) | outside this note |

## 4. System-level protection advice (to be implemented in the re-opened production design; this revision deliberately does not change the boards)

1. **24 V input EMI filter**. Order: connector → fuse → ideal diode → TVS → **common-mode choke → X capacitor
   → input ceramic/electrolytic → buck**. Pick a common-mode choke whose saturation current covers the input current (budget about 3 A, fuse 7 A, two contacts of 3 A each);
   X capacitor 0.1–0.47 µF / 100 V; Y capacitor 1–4.7 nF from GND to chassis (if there is a chassis ground).
   Start with an insertion-loss estimate (differential + common mode); the target is ≥6 dB margin on conducted emission over 150 kHz–30 MHz.
2. **Chassis ground and shielding**. The enclosure is plastic today and does not shield. For production either (a) keep the plastic shell and put the shielding at board
   and cable level (shielded FFC, shielded coax jacks, common-mode chokes), or (b) a CNC aluminium shell or a conductively coated plastic shell as the shield cavity, with board GND
   bonded to the shell at several points near the connectors through spring fingers or conductive foam, Y capacitors from GND to the shell; state whether the aluminium lid bonds to the shell.
   Either way, write a one-page "grounding strategy" document and draw it on the mechanical drawing when the design is re-opened.
3. **Cable common-mode suppression and filter placement**. Rule: connector → ESD (closest to the pins) → common-mode choke → filter capacitor → IC;
   external cable shields bond to the chassis 360°, never through a long "pigtail". For every external cable the list states its length, whether it is shielded,
   where the filter sits and why.
4. **Board level**. Acknowledge: among the 679 WARNs in `si_report.md`, the return-path findings REF_VOID / STITCH / VIA_ALONE are EMC problems as well —
   fix them as that report says when the production design is re-opened; the stack-up gives every signal layer an adjacent reference plane.
   Keep clocks / crystals and high-speed serial lines away from connectors and board edges; place decoupling capacitors for power integrity.
5. **Certification early**. If the radio needs certification, review its antenna layout and matching separately in the re-opened design.

## 5. Pre-test plan

### Stage 0: preparation (before the lab, about one day)

- First article assembled, software running the full-load case: all 12 cameras streaming, CAN at full load, ultrasonic triggering, fan always on,
  USB-C to a host; record the current in each case.
- Make one harness set to the "typical lengths" of section 3; record each cable's length, whether it is shielded and where it is earthed.
- Prepare a photo and a wiring diagram of the "baseline configuration"; every later re-test uses the same harness and placement.

### Stage 1: near-field quick scan (in-house; a spectrum analyser and a near-field probe are enough)

- Move a near-field probe (H field + E field) close to each board, connector and cable and sweep the spectrum analyser from 150 kHz–3 GHz (or 6 GHz)
  to find the main emitters and frequencies: buck switching frequency and harmonics, the GMSL 1.5 Gbps clock, HDMI TMDS, FPGA clocks,
  fan commutation, 24 V input ripple.
- Clamp a current probe round the cables to see common-mode current (the precursor of radiation).
- Record an "emitter → frequency → coupling path (supply lead / ground / cable / space)" table to guide the wiring of stage 2 and the rework afterwards.

### Stage 2: third-party lab pre-test (pre-compliance, not certification)

Cover at least the items below, each to the standard confirmed in section 2:

| Item | Reference standard | Set-up | Suggested baseline level | Criterion |
|---|---|---|---|---|
| Conducted emission CE | CISPR 25 voltage method (or a LISN pre-scan to CISPR 32) | supply lead, 150 kHz–108 MHz, positive and negative line | CISPR 25 Class 5 (measure Class 3 first for a baseline) | every frequency under the limit, target margin ≥6 dB |
| Radiated emission RE | CISPR 25 ALSE method or 3 m method | 1.5 m harness, horizontal and vertical polarisation, 150 kHz–2.5/6 GHz | Class 5 | as above, ≥6 dB |
| Conducted immunity (BCI / CS) | ISO 11452-4 (or IEC 61000-4-6) | each harness | 60–100 mA (or 3/10 V) | function normal, criterion A |
| Radiated immunity RS | ISO 11452-2 (or IEC 61000-4-3) | box + harness, 80 MHz–2.7/6 GHz | 100–200 V/m (or 10 V/m) | criterion A, no reset, no dropped frames |
| ESD | ISO 10605 / IEC 61000-4-2 | pins and shell of every external connector (contact + air discharge) | ±4/±8 kV contact, ±8/±15 kV air | criterion A/B (as the product defines) |
| EFT / B | IEC 61000-4-4 | injection on supply and signal lines | ±2 kV supply, ±1 kV signal | criterion A/B |
| Surge / supply transient | IEC 61000-4-5 or ISO 7637-2 | 24 V input line | ±1 kV line-line, ±2 kV line-ground (note: the on-board TVS is a 36 V part) | no damage, no lock-up; ISO 7637 by class |
| Load dump (if automotive) | ISO 16750-2 | 24 V input | by unsuppressed / suppressed class | needs front-end overvoltage protection — not expected to pass on this revision |

Note: stage 2 is a pre-test (baseline), not certification; the limits are those of the confirmed product standard. The first article is expected to exceed several limits;
the point is to establish a baseline, so do not make big board revisions for one or two pre-tests.

### Stage 3: rework and re-test

- Rework item by item on the "smallest change that can be measured" rule (first: common-mode paths — coax / FFC / heat-sink lid; then the input filter).
- Record every change in the table of section 6 and re-test the same item afterwards.
- Re-test target: ≥6 dB margin on the emission items (before certification, leave a further 3–6 dB for lab-to-lab spread); criterion A on immunity.

### Stage 4: report and feedback

- Summarise: frequency / level / limit / margin / rework / re-test, with spectrum screenshots; write the conclusions back into section 3.4 of the production gap list and into the re-opened design input.

## 6. Rework log (template)

| Date | Item | Frequency / level | Measured | Limit | Margin | Case / set-up | Symptom | Rework | Re-test result | Owner |
|---|---|---|---|---|---|---|---|---|---|---|
| | | | | | | | | | | |
| | | | | | | | | | | |

## 7. Risk forecast (by experience, not measured; for scheduling)

| Risk | Band / item | Cause | Priority |
|---|---|---|---|
| 24 V input common- and differential-mode emission | CE 150 kHz–30 MHz | three 65 V bucks hang straight on the 24 V line, with no π or common-mode filter | high |
| GMSL2 coax shield common mode | RE 300 MHz–3 GHz | unshielded U.FL jacks, the shield reaches board ground only through the U.FL ground legs; 12 coax lines | high |
| HDMI card TMDS common mode | RE 100 MHz–1 GHz | 4 HDMI cables, no common-mode choke after ESD4 | medium |
| Long ultrasonic probe cables | EFT / ESD / common mode | 12 channels, long cables, only series resistors + TPS2553 | medium |
| CAN bus BCI | conducted / radiated immunity | CAN_ESD only, no common-mode choke | medium |
| Fan commutation noise | CE / RE broadband | two-wire fan, no local capacitor / ferrite | low |
| ESD on the plastic enclosure | ESD | static hits the metal connector shells and goes straight into the board | medium |
| 24 V load dump | ISO 16750-2 | TVS36 clamps at 58.1 V, no overvoltage turn-off | high (if automotive) |

## 8. Outside this plan

- Radio (Wi-Fi / Bluetooth) RF certification and antenna tests.
- Formal certification (E-mark / CE / FCC / SRRC) — to be arranged after the pre-test passes and production is ready.
- Environmental tests (temperature, vibration, salt spray) and long-term reliability.
- System-level board changes for this revision: section 4 is design advice for the re-opened design, not implemented on the first article.
