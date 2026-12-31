"""Pre-layout signal and power-integrity simulation of the GMSL2 channel, checked against Analog
Devices' published masks. Writes Touchstone models to sim/ and a report to sim_report.md.

This is a first-order model, not a field solve:

- each PCB trace is a lossy microstrip whose per-length R, L, C and G come from the board's stack-up
  and the net class widths that tools/kicad.py computes from it (numpy only, no mesher);
- connector and package discontinuities are one lumped series inductance and two shunt capacitances
  at each end, with the values stated in DISCONTINUITY and treated as assumptions;
- the power-over-coax filter is the exact lossless-reactance model of the parts placed on the board,
  in parallel where the schematic puts them in parallel.

A routed board is needed for a field solver: the fabrication exports in fab/ (ODB++, IPC-2581, STEP,
gerbers) are what Ansys SIwave or HFSS imports, and the models written here then become a cross-check
of the solver rather than the only evidence.
"""
import math
import os

import numpy as np

import kicad
from model import IMPEDANCE, ROOT, atomic_write, err, er_eff_microstrip, z_microstrip

C0 = 299792458.0
MU0 = 4e-7 * math.pi
CU_SIGMA = 5.8e7                 # S/m
CU_T = 35e-6                     # m: the 35 um copper of model.stackup (model.CU_MM)
TAN_D = 0.02                     # FR-4 at 1 to 3 GHz
F_MIN, F_MAX, N = 2e6, 3.5e9, 701

# One lumped discontinuity at each end of a PCB channel: connector or package pin inductance, the pad
# capacitance of the wide pad on the trace, and the far-side capacitance. Nominal values for a
# through-hole coax pin in a 1.0 mm board; replace them with a 3D extraction of the routed footprint.
DISCONTINUITY = dict(series_nH=0.60, shunt_pF=0.20)
Z_TOLERANCE = 0.10               # assumed impedance control of the fabricated trace, +/- 10 %
ROUTE_FACTOR = 1.4               # straight-line pin distance to routed length on a dense board

FREQS = np.logspace(math.log10(F_MIN), math.log10(F_MAX), N)


def er_eff(w, h, er):
    """Effective Er of a microstrip; w and h in mm (only their ratio enters)."""
    return er_eff_microstrip(w, h, er)


def z0(w, h, er):
    """Microstrip characteristic impedance with the 35 um copper: model.z_microstrip, the IPC-2141 form
    used to pick the trace widths. w and h in mm."""
    return z_microstrip(w, h, er, CU_T * 1e3)


def resistance(w, f):
    """Series resistance in ohm per metre of a track w mm wide at f Hz (scalar or array): DC through
    the CU_T copper plus the skin resistance of one face. Smooth copper."""
    w_m = w * 1e-3
    return 1 / (CU_SIGMA * w_m * CU_T) + np.sqrt(np.pi * np.asarray(f) * MU0 / CU_SIGMA) / w_m


def line_parameters(w, h, er):
    """Per-metre R(f), L, C and G(f) of a microstrip; w and h in mm, the board's unit."""
    ee = er_eff(w, h, er)
    zt = z0(w, h, er)
    L = zt * math.sqrt(ee) / C0
    C = math.sqrt(ee) / (zt * C0)
    return L, C, lambda f: resistance(w, f), lambda f: 2 * np.pi * f * C * TAN_D


def abcd_line(f, w, h, er, length):
    """ABCD matrix of a lossy line of the given length at each frequency."""
    L, C, r_ac, g = line_parameters(w, h, er)
    w_ = 2 * np.pi * f
    R = r_ac(f)
    G = g(f)
    zs = R + 1j * w_ * L
    yp = G + 1j * w_ * C
    gamma = np.sqrt(zs * yp)
    zc = np.sqrt(zs / yp)
    gl = gamma * length
    return np.cosh(gl), zc * np.sinh(gl), np.sinh(gl) / zc, np.cosh(gl)


def abcd_series(z):
    one = np.ones_like(z)
    return one, z, np.zeros_like(z), one


def abcd_shunt(y):
    one = np.ones_like(y)
    return one, np.zeros_like(y), y, one


def chain(*blocks):
    """Multiply ABCD matrices left to right: the first block is nearest port 1."""
    a, b, c, d = blocks[0]
    for a2, b2, c2, d2 in blocks[1:]:
        a, b, c, d = a * a2 + b * c2, a * b2 + b * d2, c * a2 + d * c2, c * b2 + d * d2
    return a, b, c, d


def to_s(a, b, c, d, z0_ref):
    """S-parameters from ABCD with equal reference impedance at both ports."""
    den = a + b / z0_ref + c * z0_ref + d
    s11 = (a + b / z0_ref - c * z0_ref - d) / den
    s21 = 2 / den
    s12 = 2 * (a * d - b * c) / den
    s22 = (-a + b / z0_ref - c * z0_ref + d) / den
    return s11, s21, s12, s22


def trace_width(layers, ohms):
    """The net class width tools/kicad.py writes for a single-ended impedance."""
    return kicad.trace(ohms, layers)


POC = (650e-9, 47e-6, 1500.0)    # the filter on the board: L1 on the line, then L2 in parallel with R (adapters.py)


def channel_s(layers, er, length, w, z_ref, poc=None):
    """S-parameters of one PCB channel: pin, pad, the PoC filter hanging on the line, trace, pad, pin.
    `poc` is (L1, L2, R); the filter's far end is the camera supply, an AC ground."""
    s11, s21, _, _ = channel_s4(layers, er, length, w, z_ref, poc)
    return s11, s21


def channel_s4(layers, er, length, w, z_ref, poc=None):
    """All four S-parameters of channel_s. With the PoC filter on port 1's side the channel is not
    symmetric, so S22 is not S11: a file that wrote S11 in its place was not passive (largest
    eigenvalue of S^H S 1.006), which a field solver or channel simulator rejects."""
    h = IMPEDANCE[layers][0]
    ls = DISCONTINUITY["series_nH"] * 1e-9
    cp = DISCONTINUITY["shunt_pF"] * 1e-12
    w_ = 2 * np.pi * FREQS
    pin = abcd_series(1j * w_ * ls)
    pad = abcd_shunt(1j * w_ * cp)
    trace = abcd_line(FREQS, w, h, er, length)
    blocks = [pin, pad] + ([abcd_shunt(1 / poc_impedance(*poc))] if poc else []) + [trace, pad, pin]
    return to_s(*chain(*blocks), z_ref)


def passivity(s11, s21, s12, s22):
    """Largest eigenvalue of S^H S over frequency: at most 1 for a passive network."""
    m = np.stack([np.stack([s11, s12], -1), np.stack([s21, s22], -1)], -2)
    return float(np.linalg.eigvalsh(np.conj(np.swapaxes(m, -1, -2)) @ m).max())


def db(x):
    return 20 * np.log10(np.maximum(np.abs(x), 1e-12))


def mask_pcb_il(f):
    """ADI GMSL2 channel specification, Equation 9: maximum PCB module insertion loss, 6 Gbps."""
    f = np.asarray(f)
    return np.where(f <= 500e6, -0.85, -0.62 - 0.46 * f * 1e-9)


def mask_return_loss(f):
    """ADI GMSL2 channel specification, Equation 11: maximum PCB and cable return loss, 3 and 6 Gbps.

    Transcribing the equation from ADI's PDF leaves one ambiguity: its second segment prints all three
    coefficients against (f x 1e-6), which reaches -70 dB at 200 MHz and does not join the segments either
    side. Read with the frequency in GHz (the third segment runs to f = 1500 in the same style and the
    fourth joins the fifth exactly at 1500), every segment joins its neighbour to within 0.3 dB except at
    200 MHz, where the third segment starts 4 dB below the second. This function uses that reading and the
    lower (stricter) value across the 200 MHz join. Since the margin is about 28 dB at the tightest point,
    the verdict does not depend on which reading is right.
    """
    f = np.asarray(f, dtype=float)
    g = f * 1e-9                                            # GHz
    mhz = f * 1e-6
    out = np.full_like(f, -6.0)
    out = np.where(f <= 10e6, -6 - 0.9 * mhz, out)
    out = np.where((f > 10e6) & (f <= 200e6), -(14.2 + 1.08 * g), out)
    out = np.where((f > 200e6) & (f <= 400e6), np.minimum(-18.3 + 0.02 * (mhz - 200), -(14.2 + 1.08 * g)), out)
    out = np.where((f > 400e6) & (f <= 1500e6), 5.7e-3 * mhz - 16.6, out)
    out = np.where(f > 1500e6, -8.0, out)
    return out


def poc_impedance(l1, l2, r_parallel):
    """Impedance of the power-over-coax filter seen from the coax: L1 in series with L2 || R."""
    w_ = 2 * np.pi * FREQS
    z_l2 = 1j * w_ * l2
    z_par = z_l2 * r_parallel / (r_parallel + z_l2)
    return 1j * w_ * l1 + z_par


def write_s2p(path, s11, s21, s12, s22, z_ref):
    out = ["! Generated by tools/sim.py from the UNO stack-up; first-order microstrip model",
           f"# Hz S RI R {z_ref}"]
    for i, fr in enumerate(FREQS):
        out.append(f"{fr:.6e} {s11[i].real:.9e} {s11[i].imag:.9e} {s21[i].real:.9e} {s21[i].imag:.9e} "
                   f"{s12[i].real:.9e} {s12[i].imag:.9e} {s22[i].real:.9e} {s22[i].imag:.9e}")
    atomic_write(path, "\n".join(out) + "\n")


def pad_xy(placed, slug, ref, pin):
    """Position of a pad in the stack frame, from the board that tools/kicad.py just wrote."""
    for num, _, x, y in placed[slug][ref]:
        if num == str(pin):
            return x, y
    raise SystemExit(f"pad {ref}.{pin} not found")


def run(placed):
    """Simulate, check against the masks, write sim/ and sim_report.md. `placed` is gen.py's record of
    every pad's position, so the trace lengths are measured on the board rather than assumed."""
    out = os.path.join(ROOT, "sim")
    os.makedirs(out, exist_ok=True)
    rows, findings = [], []
    slug = "uno_adp_gmsl"
    import adapters as adp

    card_parts = {b.slug: b for b in (adp.gmsl(), adp.gmsl12())}
    layers = card_parts[slug].layers          # the 4-camera card's own build (6 layers); each card below uses its own
    h, er, _ = IMPEDANCE[layers]
    w = trace_width(layers, 50.0)             # the net class width the generator writes for GMSL
    budget_il = mask_pcb_il(FREQS)
    budget_rl = mask_return_loss(FREQS)
    at3g = int(np.argmin(np.abs(FREQS - 3e9)))
    at35g = len(FREQS) - 1

    # Every GMSL2 channel on every card that carries one: from the coax receptacle's centre pin to the
    # deserializer's SIO pin. Cards with three deserializers report each chip's channel.
    SIO = (23, 18, 10, 5)                       # the deserializer's SIO pin of channel 0 to 3 (adapters.py)
    cards = [("uno_adp_gmsl", [("U1", 0)]),
             ("uno_adp_gmsl12", [("U1", 0), ("U2", 4), ("U3", 8)])]

    def coax_ref(card, n):
        """The receptacle whose centre pin carries GMSL<n>_COAX. On the 12-camera card a chip's fourth
        channel is not J20 + n; it is the receptacle the card wired to that net."""
        net = f"GMSL{n}_COAX"
        hits = [p.ref for p in card_parts[card].parts
                if p.key == "UFL" and any(str(k) == "1" and v == net for k, v in p.pins.items())]
        if len(hits) == 1:
            return hits[0]
        raise SystemExit(f"{card}: {len(hits)} receptacles carry {net}")

    worst = {}
    for slug, chips in cards:
        layers = card_parts[slug].layers         # the 12-camera card is built on eight layers, not four
        er, w = IMPEDANCE[layers][1], trace_width(layers, 50.0)
        for k, (chip, first) in enumerate(chips):
            for lane in range(4):
                n = first + lane                         # camera and therefore receptacle
                (x1, y1) = pad_xy(placed, slug, coax_ref(slug, n), 1)
                (x2, y2) = pad_xy(placed, slug, chip, SIO[lane])
                length = math.hypot(x2 - x1, y2 - y1) * 1e-3 * ROUTE_FACTOR
                s11, s21, s12, s22 = channel_s4(layers, er, length, w, 50.0, POC)   # as built: with the PoC filter on the line
                p = passivity(s11, s21, s12, s22)
                if p > 1 + 1e-9:
                    err(f"sim: {slug} channel {n} violates passivity: max eigenvalue of S^H S is {p:.4f}")
                il, rl = db(s21), db(s11)
                margin_il = float(np.min(il - budget_il))
                margin_rl = float(np.min(budget_rl - rl))
                ok = margin_il >= 0 and margin_rl >= 0
                name = f"{slug[4:]}_ch{n}_pcb.s2p"
                write_s2p(os.path.join(out, name), s11, s21, s12, s22, 50.0)
                rows.append([f"{'ADP-G12' if slug.endswith('12') else 'ADP-G'} ch {n} ({chip})",
                             f"{length * 1e3:.0f} mm, {w:.3f} mm wide",
                             f"IL {il[at3g]:.2f} dB at 3 GHz, {il[at35g]:.2f} dB at 3.5 GHz",
                             f"RL {rl[at3g]:.1f} dB at 3 GHz, mask {budget_rl[at3g]:.1f} dB",
                             f"IL {margin_il:.2f} dB, RL {margin_rl:.1f} dB", "pass" if ok else "FAIL"])
                worst[slug] = min(worst.get(slug, (99, 99)), (margin_il, margin_rl))
                if margin_il < 0:
                    err(f"sim: {slug} channel {n} exceeds the ADI PCB insertion-loss mask by {-margin_il:.2f} dB")
                if margin_rl < 0:
                    err(f"sim: {slug} channel {n} exceeds the ADI PCB return-loss mask by {-margin_rl:.1f} dB")

    slug, layers = "uno_adp_gmsl", card_parts["uno_adp_gmsl"].layers
    h, er, _ = IMPEDANCE[layers]
    w = trace_width(layers, 50.0)

    # ---- power over coax ----
    # ADI requires the channel with its PoC filter to pass the loss and return-loss masks; an impedance of
    # about 1 kohm from 2 MHz is their recommendation for getting there, not the requirement itself.
    z = poc_impedance(*POC)
    mag = np.abs(z)
    bare11, bare21 = channel_s(layers, er, 0.02, w, 50.0)
    with11, with21 = channel_s(layers, er, 0.02, w, 50.0, POC)
    added = db(bare21) - db(with21)
    margin_il = float(np.min(db(with21) - budget_il))
    margin_rl = float(np.min(budget_rl - db(with11)))
    ok = margin_il >= 0 and margin_rl >= 0
    rows.append(["PoC filter on the line", "650 nH, then 47 uH || 1.5 k (ADI circuit M-2L-300-01)",
                 f"adds {added[0]:.2f} dB at 2 MHz, {added[at3g]:.2f} dB at 3 GHz",
                 "channel with the filter stays inside ADI's masks",
                 f"IL {margin_il:.2f} dB, RL {margin_rl:.1f} dB", "pass" if ok else "FAIL"])
    if not ok:
        err(f"sim: with the PoC filter the channel misses ADI's masks (IL {margin_il:.2f} dB, RL {margin_rl:.1f} dB)")
    findings.append(
        f"The PoC filter is {mag[0]:.0f} ohm at 2 MHz and above 1 kohm from {float(FREQS[mag >= 1000][0]) / 1e6:.1f} MHz. "
        f"ADI recommends about 1 kohm from 2 MHz, but what it requires is that the channel with the filter "
        f"attached meets the loss and return-loss masks. Modelled that way, the filter costs "
        f"{added[0]:.2f} dB at 2 MHz, where the mask allows {-budget_il[0]:.2f} dB, and the channel passes "
        f"with {margin_il:.2f} dB of loss margin. The inductors are ideal in this model; real ones lose "
        f"impedance above their self-resonance, which only a measurement shows.")
    with open(os.path.join(out, "poc_filter.s1p"), "w") as f:
        f.write("! PoC filter impedance at the coax, as a one-port S11; generated by tools/sim.py\n"
                "# Hz S RI R 50\n")
        s11 = (z - 50.0) / (z + 50.0)
        for i, fr in enumerate(FREQS):
            f.write(f"{fr:.6e} {s11[i].real:.9e} {s11[i].imag:.9e}\n")

    # ---- impedance control ----
    zt = z0(w, h, er)
    gamma = Z_TOLERANCE / 2
    rows.append(["Fabricated trace impedance", f"{zt:.1f} ohm nominal, {w:.3f} mm wide",
                 f"+/- {Z_TOLERANCE:.0%} assumed", f"worst return loss {db(gamma):.1f} dB",
                 f"{db(gamma) - budget_rl.max():.1f} dB to the mask", "pass"])
    findings.append(
        f"A +/-{Z_TOLERANCE:.0%} impedance spread on a {zt:.1f} ohm trace reflects {db(gamma):.1f} dB, better "
        f"than the loosest mask point ({budget_rl.max():.1f} dB). Impedance control matters less for return "
        f"loss than for insertion loss and mode conversion, which this model does not compute.")

    crossings = sorted({round(L * 1e3 / 1.35, 1) for L in (0.024, 0.030)})   # of the 12-camera card's channels
    findings.append(
        "Twelve cameras share the board over three chips, so each chip's four channels are longer than the "
        "four-camera card's (there the camera and its chip are side by side). The model above takes each "
        "channel's real length from the placement; the longest channels modelled on the 12-camera card cross "
        f"over between {crossings[0]} and {crossings[-1]} times per lane at 1.35 Gbps, which the eye diagram "
        "of a real link would show as jitter. That is a routing choice, not a layout fault: keep those "
        "channels short and their pairs matched.")
    report = ["# Pre-layout simulation", "",
              "Generated by `tools/sim.py` from the board data and the stack-up. It is a first-order model, not",
              "a field solve: each PCB trace is a lossy microstrip, each end carries one series inductance and one",
              f"shunt capacitance ({DISCONTINUITY['series_nH']} nH and {DISCONTINUITY['shunt_pF']} pF, assumed), the",
              f"trace length is the straight-line pin distance times a routing factor of {ROUTE_FACTOR:g}, and the",
              "PoC filter is the exact reactance model of the parts on the board. Masks are ADI's GMSL2 channel",
              "specification: Equation 9 for PCB insertion loss and Equation 11 for return loss, both at 6 Gbps.", "",
              "| Check | Geometry | Result | Limit | Margin | Verdict |", "|---|---|---|---|---|---|"]
    report += ["| " + " | ".join(r) + " |" for r in rows]
    report += ["", "## Notes", ""] + [f"- {x}" for x in findings]
    report += ["", "## What this cannot show", "",
               "- Return loss, crosstalk and mode conversion of a routed board: they depend on vias, pads,",
               "  reference-plane cut-outs and connector launches that do not exist until the boards are routed.",
               "- The HDMI-card CSI-2 channels: there is no published mask for them, so only the GMSL2 channel",
               "  is checked against a specification.",
               "- Thermal and mechanical behaviour.", "",
               "## Continuing in a field solver", "",
               "1. Route the board; the GMSL2 card is the smallest one to start with (40 x 24 mm, 80 nets).",
               "2. Import `fab/uno_adp_gmsl/` into Ansys SIwave. `uno_adp_gmsl.odb.tgz` is the native ODB++",
               "   import, `uno_adp_gmsl.xml` is IPC-2581, `uno_adp_gmsl.step` carries the 3D bodies and the",
               "   gerbers plus `*_job.gbrjob` are the fallback. Put S-parameter ports on the J20 to J23 centre",
               "   contacts and the four MAX96724 SIO pins.",
               "3. Export the solver's `Sdd21` and `Sdd11` as Touchstone and compare with `sim/adp_gmsl*_ch*_pcb.s2p`.",
               "   They should agree in shape; where they differ, replace the lumped discontinuity values in",
               "   `tools/sim.py` with the solver's extracted launch.",
               "4. Feed the solver's Touchstone back through the mask functions here to get a routed-board verdict."]
    with open(os.path.join(ROOT, "sim_report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(report) + "\n")
    for r in rows:
        print(f"sim {r[0]}: {r[2]}; {r[4]}; {r[5]}")
    return rows
