"""First-order model of the heat-sink lid: where the fan operates and what the sink's resistance is.

The fan sits in a pocket in the fins and blows down. The air turns under the fan, runs along the
channels between the fins and leaves at both ends. The model finds the flow at which the fan's
pressure equals the loss in those channels, then treats the fins as a heat exchanger:

- fan curve: straight line between the catalog's free-air flow and its shut-off pressure;
- channels: laminar duct friction (f.Re for the duct's aspect ratio) plus 1.5 velocity heads for the
  turn and entry and one for the exit;
- heat transfer: fully developed laminar Nusselt number for the duct, fin efficiency, and only the
  surfaces that carry flow counted;
- result: R = 1 / (m.cp.(1 - exp(-UA / m.cp))) from heat-sink base to inlet air.

It is not a simulation: no spreading resistance in the base, no leakage past the fan, no recirculation
of warm air. Treat the result as a way to compare geometries and as a sanity bound, and measure.
"""
import math

RHO, MU, CP, K_AIR, K_FIN = 1.13, 1.9e-5, 1007.0, 0.027, 200.0     # air at about 45 C; aluminium fins
CFM = 4.719e-4                                                      # m3/s
# Sunon MF30060V1-1000U-A99: 30 x 30 x 6.5 mm, 5 V, 0.56 W, 9100 rpm, 4.9 CFM, 0.17 inch-H2O, 23.6 dB(A).
# Sunon DC fan catalog 255-E (2025), page 21. The V2 version is quieter: 3.7 CFM, 0.11 inch-H2O, 15.7 dB(A).
FANS = {"MF30060V1-1000U-A99": (4.9, 0.17 * 249.1), "MF30060V2-1000U-A99": (3.7, 0.11 * 249.1)}


def _poly(a, c):
    return sum(ci * a ** i for i, ci in enumerate(c))


def _fre(a):
    """f.Re of a rectangular duct of aspect ratio a <= 1 (Shah and London)."""
    return 96 * _poly(a, (1, -1.3553, 1.9467, -1.7012, 0.9564, -0.2537))


def _nu(a):
    """Fully developed laminar Nusselt number of a rectangular duct, constant wall temperature."""
    return 7.541 * _poly(a, (1, -2.610, 4.970, -5.119, 2.702, -0.548))


def evaluate(fin, fin_t, pitch, n, plenum, pocket, run, fan="MF30060V1-1000U-A99",
             guard_open=1.0, fan_mm=30.0):
    """Operating point and resistance. Lengths in mm: fin height, fin thickness, fin pitch, number of
    fins, height of the channel left under the fan, side of the fan pocket, length of the fins.
    `guard_open` is the fraction of the fan's face the guard leaves open (1 = no guard): the pressure
    drop across it is charged to the fan's curve, 1.5 velocity heads through its holes."""
    if fan not in FANS:
        raise ValueError(f"unknown fan {fan!r}; known: {', '.join(FANS)}")
    if not 0.3 <= guard_open <= 1.0:
        raise ValueError("guard_open must be between 0.3 and 1")
    if min(fin, fin_t, n, plenum, pocket) <= 0 or pitch <= fin_t or run <= pocket:
        raise ValueError("fins need a positive size, a gap between them and a run longer than the fan pocket")
    gap = pitch - fin_t
    cut = sum(1 for i in range(n) if abs((i - (n - 1) / 2) * pitch) < pocket / 2)      # fins under the fan
    under, beyond = pocket / 4, (run - pocket) / 2          # mean path under the fan; path past the pocket

    def duct(height):
        dh = 2 * gap * height / (gap + height) / 1e3
        return dh, min(gap, height) / max(gap, height)

    def loss(v):
        dh, a = duct(plenum)
        dp = 0.5 * RHO * v * v * 1.5 + _fre(a) * MU * (under / 1e3) * v / (2 * dh * dh)
        dp += 0.5 * RHO * (area * v / (fan_mm / 1e3) ** 2 / guard_open) ** 2 * 1.5   # the guard's open area
        v2 = v * plenum / fin
        dh, a = duct(fin)
        return dp + _fre(a) * MU * (beyond / 1e3) * v2 / (2 * dh * dh) + 0.5 * RHO * v2 * v2

    area = 2 * (cut + 1) * gap * plenum * 1e-6
    free, shut = FANS[fan][0] * CFM, FANS[fan][1]
    lo, hi = 0.0, 40.0
    for _ in range(80):
        v = (lo + hi) / 2
        lo, hi = (lo, v) if loss(v) > shut * (1 - area * v / free) else (v, hi)
    flow = area * lo
    mcp = RHO * flow * CP
    dh, a = duct(fin)
    h = _nu(a) * K_AIR / dh
    m = math.sqrt(2 * h / (K_FIN * fin_t / 1e3)) * fin / 1e3
    ua = h * math.tanh(m) / m * cut * 2 * fin * (run - pocket) * 1e-6
    dh, a = duct(plenum)
    h = _nu(a) * K_AIR / dh
    ua += h * cut * (2 * plenum + gap) * pocket * 1e-6
    r = 1 / (mcp * (1 - math.exp(-ua / mcp)))
    return dict(fan=fan, flow_cfm=round(flow / CFM, 2), pressure_pa=round(loss(lo), 1), gap=round(gap, 2),
                r_sink=round(r, 2), ua=round(ua, 2), free_cfm=FANS[fan][0])
