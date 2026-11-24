"""Match the differential pairs of an autorouted board by meandering the shorter side.

  make tune                 (after make route; needs kicad-cli)

For every pair of nets ending _P and _N on the same board, the tool measures the copper length of
each side. Where they differ by more than SKEW_MAX, it adds triangular teeth of pitch PITCH to the
straight segments of the shorter side, longest segment first. Every tooth is tested against the other
tracks, vias and pads on its layer and goes on whichever side is clear; the last tooth is cut to the
height that adds exactly the missing length. The planes are refilled around the teeth. A pair is kept
only if its skew is then inside the tolerance, KiCad's rule check reports no violation it did not
report before, and nothing came unconnected; otherwise the board is restored as it was.

This is not a substitute for a layout engineer: it does not control impedance, it keeps pairs side
by side only where the router already did, and a serpentine costs some return loss on a 100 ohm pair.
It brings the skew inside the tolerance, which is what the link budget needs.
"""
import csv
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile

import pcbnew

import kicad
from model import ROOT

SKEW_MAX = 150_000          # nanometres: 0.15 mm, about 1 % of a unit interval at 1.35 Gbps
PITCH = 300_000             # nm: one full zig-zag tooth
AMP_MAX = 300_000           # nm: a serpentine never strays further than this from the original line
AMP_LOW = (200_000, 150_000, 100_000)    # nm: the heights tried where a tooth of the height wanted does not fit
MARGIN = 150_000            # nm: keep teeth this far from the ends of a segment
TEMP = ".pair-test.kicad_pcb"


def xy(v):
    return (v.x, v.y)


def net_tracks(board):
    out = {}
    for t in board.GetTracks():
        if t.Type() == pcbnew.PCB_TRACE_T:
            out.setdefault(t.GetNetname(), []).append(t)
    return out


def length(tracks):
    return sum(t.GetLength() for t in tracks)        # nm


def single_ended(board, base):
    """True for a _P/_N name pair that is not a differential pair: the board has a termination
    net <base>_T, which is how a GMSL2 coax input is wired (SIOn_P carries the signal to the coax,
    SIOn_N goes through a capacitor to SIOn_T and 49.9 ohm to ground). Its two nets end at
    different parts and one carries no signal, so matching their lengths means nothing, and a
    serpentine would only lengthen the coax trace or the termination stub."""
    return board.FindNet(base + "_T") is not None


def skews(board):
    """{base: |P - N|} in nm, for every differential pair with copper on both sides."""
    by = net_tracks(board)
    return {n[:-2]: abs(length(by[n]) - length(by[n[:-2] + "_N"]))
            for n in by if n.endswith("_P") and n[:-2] + "_N" in by and not single_ended(board, n[:-2])}


def seg_dist(p, a, b):
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    n = dx * dx + dy * dy
    t = 0.0 if n == 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / n))
    return math.hypot(p[0] - (ax + t * dx), p[1] - (ay + t * dy))


def seg_seg(p, q, a, b):
    def orient(o, s, r):
        return (s[0] - o[0]) * (r[1] - o[1]) - (s[1] - o[1]) * (r[0] - o[0])
    d1, d2 = orient(a, b, p), orient(a, b, q)
    d3, d4 = orient(p, q, a), orient(p, q, b)
    if ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0)):
        return 0.0
    return min(seg_dist(p, a, b), seg_dist(q, a, b), seg_dist(a, p, q), seg_dist(b, p, q))


class Obstacles:
    """Everything on the run's layer that a meander must not touch, plus an index by 2 mm cell."""
    CELL = pcbnew.FromMM(2.0)
    NEAR = pcbnew.FromMM(0.5)           # more than any clearance plus half a track width asked of clear()

    def __init__(self, board, layer, skip):
        self.layer, self.grid = layer, {}
        self.skip = skip
        for t in board.GetTracks():
            if t.GetNetname() == skip:
                continue
            if t.Type() == pcbnew.PCB_VIA_T:
                if t.IsOnLayer(layer):
                    c = xy(t.GetPosition())
                    self._add(c, c, t.GetWidth(layer) / 2)
            elif t.Type() == pcbnew.PCB_TRACE_T and t.GetLayer() == layer:
                self._add(xy(t.GetStart()), xy(t.GetEnd()), t.GetWidth() / 2)
        for fp in board.GetFootprints():
            for p in fp.Pads():
                if not p.IsOnLayer(layer) or (p.GetNetname() == skip and skip):
                    continue
                # a pad as a fat line along its long axis; the square-corner allowance errs wide
                c, box = xy(p.GetPosition()), p.GetBoundingBox()
                w, h = box.GetWidth(), box.GetHeight()
                short, long = min(w, h), max(w, h)
                half = (long - short) / 2
                d = (half, 0) if w >= h else (0, half)
                self._add((c[0] - d[0], c[1] - d[1]), (c[0] + d[0], c[1] + d[1]), short / 2 * 1.2)

    def _add(self, a, b, grow):
        # Filed under every cell its copper comes within NEAR of, not only the cells its centre line
        # crosses: a via 0.16 mm beyond a cell's edge was invisible to a tooth just inside the next
        # cell, and the capture board's CSI0_CLK was tuned into it (23 Nov).
        item, r = (a, b, grow), grow + self.NEAR
        for cx in range(int((min(a[0], b[0]) - r) // self.CELL), int((max(a[0], b[0]) + r) // self.CELL) + 1):
            for cy in range(int((min(a[1], b[1]) - r) // self.CELL), int((max(a[1], b[1]) + r) // self.CELL) + 1):
                self.grid.setdefault((cx, cy), []).append(item)

    def clear(self, p, q, need):
        # The neighbouring cells too: copper just across a cell boundary is within reach of the
        # tooth (need + grow is far below one cell) and was missed, shorting teeth into it.
        cells = {(int(x // self.CELL) + dx, int(y // self.CELL) + dy)
                 for x, y in (p, q, ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2))
                 for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
        seen = set()
        for c in cells:
            for i, (a, b, grow) in enumerate(self.grid.get(c, ())):
                if (c, i) in seen:
                    continue
                seen.add((c, i))
                if seg_seg(p, q, a, b) < need + grow:
                    return False
        return True


def tooth_gain(amp):
    """Length one triangular tooth of that height adds over the straight it replaces."""
    return 2 * math.hypot(PITCH / 2, amp) - PITCH


def tooth_amp(gain):
    """Height of the tooth that adds exactly `gain`."""
    return math.sqrt(((gain + PITCH) / 2) ** 2 - (PITCH / 2) ** 2)


def plane_layers(board, net):
    """Layers carrying a zone of some other net: a tooth there carves into that net's plane."""
    return {layer for z in board.Zones() if not z.GetIsRuleArea() and z.GetNetname() != net
            for layer in z.GetLayerSet().Seq()}


# Ways to lay out the teeth, tried in turn until one breaks no rule: the first side that is clear
# (left first), the same with right first, and off any plane layer. Teeth on the capture board's
# +3V3 plane layer cut the plane into an island (ADP_SPARE1, 24 Nov), so the pair needed the third.
STYLES = ((1, False), (-1, False), (1, True), (-1, True))


def add_detour(board, net, extra, clearance, first=1, off_planes=False):
    """Add `extra` nm to `net` as triangular teeth on its straight segments, longest first, each
    tooth on whichever side is clear of other copper, side `first` tried first; with `off_planes`,
    never on a layer where another net has a zone. Returns the length added."""
    added = 0
    full = tooth_gain(AMP_MAX)
    skip = plane_layers(board, net) if off_planes else set()
    segs = sorted((t for t in net_tracks(board)[net] if t.GetLayer() not in skip), key=lambda t: -t.GetLength())
    for t in segs:
        if extra - added < 1000:                  # within a micron
            break
        a, b = xy(t.GetStart()), xy(t.GetEnd())
        seg = math.hypot(b[0] - a[0], b[1] - a[1])
        slots = int((seg - 2 * MARGIN) // PITCH)
        if slots < 1:
            continue
        layer, width = t.GetLayer(), t.GetWidth()
        obs = Obstacles(board, layer, net)
        mates = [(xy(m.GetStart()), xy(m.GetEnd())) for m in net_tracks(board).get(net[:-1] + ("N" if net.endswith("P") else "P"), [])
                 if m.GetLayer() == layer]
        need = clearance + width / 2
        ux, uy = (b[0] - a[0]) / seg, (b[1] - a[1]) / seg
        start = (seg - slots * PITCH) / 2
        pts = [a]
        for i in range(slots):
            left = extra - added
            if left < 1000:
                break
            amp = AMP_MAX if left >= full else tooth_amp(left)
            s0 = start + i * PITCH
            p0 = (a[0] + ux * s0, a[1] + uy * s0)
            p1 = (a[0] + ux * (s0 + PITCH), a[1] + uy * (s0 + PITCH))
            # The full tooth first, then lower ones: beside a coupled pair's neighbour only a low tooth
            # fits, and several of those add the same length. A low tooth points away from the partner:
            # towards it, it fits inside the clearance and closes the pair's gap.
            mid = (a[0] + ux * (s0 + PITCH / 2), a[1] + uy * (s0 + PITCH / 2))
            for wanted, (amp, side) in enumerate((h, side) for h in [amp] + [h for h in AMP_LOW if h < amp] for side in (first, -first)):
                apex = (mid[0] - uy * amp * side, mid[1] + ux * amp * side)
                if wanted > 1 and mates and min(seg_dist(apex, p, q) for p, q in mates) < min(seg_dist(mid, p, q) for p, q in mates):
                    continue
                if obs.clear(p0, apex, need) and obs.clear(apex, p1, need):
                    if pts[-1] != p0:
                        pts.append(p0)
                    pts += [apex, p1]
                    added += tooth_gain(amp)
                    break
        if len(pts) == 1:
            continue
        if pts[-1] != b:
            pts.append(b)
        board.Remove(t)
        for p, q in zip(pts, pts[1:]):
            n = pcbnew.PCB_TRACK(board)
            n.SetStart(pcbnew.VECTOR2I(int(round(p[0])), int(round(p[1]))))
            n.SetEnd(pcbnew.VECTOR2I(int(round(q[0])), int(round(q[1]))))
            n.SetWidth(width)
            n.SetLayer(layer)
            n.SetNet(board.FindNet(net))
            board.Add(n)
    return added


def unrouted(path):
    board = pcbnew.LoadBoard(path)
    board.BuildConnectivity()
    return board.GetConnectivity().GetUnconnectedCount(False)


def open_nets(path):
    """Nets the router left with a missing connection: their length says nothing about skew yet."""
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "drc.json")
        subprocess.run([kicad.CLI, "pcb", "drc", "--format", "json", "--severity-all", "-o", out, path],
                       check=True, capture_output=True)
        report = json.load(open(out))
    nets = set()
    for u in report.get("unconnected_items", []):
        for item in u["items"]:
            d = item["description"]
            if "[" in d:
                nets.add(d.split("[")[1].split("]")[0])
    return nets


def tune(slug):
    """Tune one routed board. Returns one row per pair: board, pair, before_mm, after_mm, state."""
    path = os.path.join(ROOT, "routed", slug + ".kicad_pcb")
    if not os.path.exists(path):
        return None
    backup = path[:-10] + TEMP
    board = pcbnew.LoadBoard(path)
    before = skews(board)
    baseline = kicad.check(path)                 # a pair is kept only if it adds no violation
    open_before = unrouted(path)
    incomplete = open_nets(path)
    clear = board.GetDesignSettings().GetSmallestClearanceValue()
    earlier = {r["pair"]: r for r in previous() if r["board"] == slug and r["state"] == "tuned"}
    state = {}
    for base in before:
        if before[base] <= SKEW_MAX:                   # a pair tuned by an earlier run keeps its record
            state[base] = "tuned" if base in earlier else "matched as routed"
            continue
        if base + "_P" in incomplete or base + "_N" in incomplete:
            state[base] = "not fully routed"
            continue
        by = net_tracks(pcbnew.LoadBoard(path))
        short = base + ("_P" if length(by[base + "_P"]) < length(by[base + "_N"]) else "_N")
        shutil.copyfile(path, backup)
        for first, off_planes in STYLES:
            for _ in range(4):                    # teeth that did not fit get another try elsewhere
                board = pcbnew.LoadBoard(path)
                need = skews(board)[base]
                if need <= SKEW_MAX:
                    break
                if add_detour(board, short, need, clear, first, off_planes) <= 0:
                    break
                pcbnew.ZONE_FILLER(board).Fill(board.Zones())      # the planes must give way to the teeth
                pcbnew.SaveBoard(path, board)
            left = skews(pcbnew.LoadBoard(path))[base]
            if left > SKEW_MAX:
                state[base] = "no room for the missing length; reroute the pair"
            elif any(n > baseline.get(k, 0) for k, n in kicad.check(path).items()) or unrouted(path) > open_before:
                state[base] = "tuning broke a design rule; left as routed"
            else:
                state[base] = "tuned"
                break
            shutil.copyfile(backup, path)         # put this pair back before the next layout
    if os.path.exists(backup):
        os.remove(backup)
    after = skews(pcbnew.LoadBoard(path))
    if "tuned" in state.values():
        kicad.render(path)                        # the viewer's pictures of the routed board
    return [dict(board=slug, pair=k, after_mm=f"{after[k] / 1e6:.3f}", state=state[k],
                 before_mm=earlier[k]["before_mm"] if k in earlier and before[k] <= SKEW_MAX else f"{before[k] / 1e6:.3f}")
            for k in before]


def previous():
    """The rows of routed/pairs.csv from earlier runs."""
    path = os.path.join(ROOT, "routed", "pairs.csv")
    return list(csv.DictReader(open(path))) if os.path.exists(path) else []


def save(rows, boards):
    """Merge rows into routed/pairs.csv, replacing the rows of the boards just tuned."""
    path = os.path.join(ROOT, "routed", "pairs.csv")
    fields = ["board", "pair", "before_mm", "after_mm", "state"]
    keep = [r for r in previous() if r["board"] not in boards]
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(sorted(keep + rows, key=lambda r: (r["board"], r["pair"])))


def main():
    known = ("uno_adp_gmsl", "uno_adp_hdmi", "uno_adp_gmsl12", "uno_compute", "uno_som", "uno_capture")
    names = sys.argv[1:] or [n for n in known if os.path.exists(os.path.join(ROOT, "routed", n + ".kicad_pcb"))]
    unknown = [n for n in names if n not in known]
    if unknown:
        raise SystemExit(f"unknown board {', '.join(unknown)}; choose from {', '.join(known)}")
    for slug in names:
        rows = tune(slug)
        if rows is None:
            print(f"{slug}: no routed board; run make route first")
            continue
        save(rows, {slug})
        good = [r for r in rows if r["state"] in ("tuned", "matched as routed")]
        worst = max((float(r["after_mm"]) for r in good), default=0)
        print(f"{slug}: {len(good)} of {len(rows)} pairs inside {SKEW_MAX / 1e6:.2f} mm "
              f"({sum(r['state'] == 'tuned' for r in rows)} by tuning, worst {worst:.2f} mm)")
        for r in rows:
            if r not in good:
                print(f"    {r['pair']}: {r['after_mm']} mm out, {r['state']}")


if __name__ == "__main__":
    main()
