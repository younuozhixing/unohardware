#!/usr/bin/env python3
"""Close the last open connections of a routed board, one pad at a time, without a new route.

  KIPY tools/close_links.py <board> [<board> ...]

The autorouter and the path search (tools/route.py --finish) leave a pad open when its neighbours'
copper stands all round it and no via fits beside it. This takes each such pad in turn: the copper
of other nets that is not locked is lifted within a small radius of the pad, the pad gets a filled
and capped via in its own land where one fits, and the path search lays the open connection and
then everything that was lifted. A step is kept only if KiCad's rule check finds nothing and fewer
connections are open than before; otherwise the board file is put back exactly as it was.
"""
import math
import os
import shutil
import sys

import pcbnew

import route
from model import PLANES, ROOT

RADII = (0.45, 0.8, 1.2)      # mm round the pad's centre in which other nets' copper is lifted
# After those, once more with the locked copper of other nets lifted too (the vias and escape stubs placed
# before the autorouter): on the module frame a plug pin stood between its two neighbours' locked stubs.
LOCKED_RADIUS = 0.8
KEPT = (".kicad_pcb", ".drc.json")


def _near(t, x, y, r):
    if t.Type() == pcbnew.PCB_VIA_T:
        return math.hypot(t.GetPosition().x / 1e6 - x, t.GetPosition().y / 1e6 - y) < r + t.GetWidth(pcbnew.F_Cu) / 2e6
    ax, ay, bx, by = (v / 1e6 for v in (t.GetStart().x, t.GetStart().y, t.GetEnd().x, t.GetEnd().y))
    dx, dy = bx - ax, by - ay
    u = 0 if not dx and not dy else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(ax + u * dx - x, ay + u * dy - y) < r + t.GetWidth() / 2e6


def _load(slug, dst):
    board = pcbnew.LoadBoard(dst)
    route._WIDTHS[dst] = route.class_widths(board, slug)
    route._PAIR_LAYERS[dst] = route.pair_layers(board, PLANES[slug])
    return board, {board.GetLayerID(name) for name in PLANES[slug]}


def _open_ends(opened):
    """[(ref, pad number, net, x, y)] of the ends of the open connections, as the rule check names them;
    ref and number are None for an end that is a track or a via, which is then only cleared round."""
    out = []
    for u in opened:
        for item in u["items"]:
            words = item["description"].split()
            net = item["description"].split("[")[1].split("]")[0]
            pad = words[0] == "Pad"
            out.append((words[4] if pad else None, words[1] if pad else None, net,
                        round(item["pos"]["x"], 3), round(item["pos"]["y"], 3)))
    return out


def _no_worse(after, before):
    """No rule error the board did not have. With CLOSE_WITH_ERRORS=1 a board that still has some (the
    capture board's hole spacing) is worked on, and a step may not add to them."""
    return sum(after.values()) <= sum(before.values())


def close(slug):
    dst = os.path.join(ROOT, "routed", slug + ".kicad_pcb")
    board, planes = _load(slug, dst)
    errors, opened = route._save_checked(board, dst)
    print(f"{slug}: {len(opened)} open, rule check {errors or 'clean'}", flush=True)
    tried = set()
    while opened and (not errors or route._flag("CLOSE_WITH_ERRORS")):
        todo = [p for p in _open_ends(opened) if p not in tried]
        if not todo:
            break
        ref, number, net, x, y = todo[0]
        tried.add(todo[0])
        for radius, locked in [(r, False) for r in RADII] + [(LOCKED_RADIUS, True)]:
            for ext in KEPT:
                shutil.copyfile(dst[:-10] + ext, dst[:-10] + ext + ".keep")
            fp = board.FindFootprintByReference(ref) if ref else None
            pad = next(p for p in fp.Pads() if p.GetNumber() == number and p.GetNetname() == net) if fp else None
            lifted = [t for t in board.GetTracks() if t.GetNetname() != net and _near(t, x, y, radius)
                      and (not t.IsLocked() or locked)]
            for t in lifted:
                board.Remove(t)
            route._GONE.extend(lifted)                # held, not freed
            rules = route.rules_for(board)._replace(via_d=0.25, via_drill=0.15)
            has = any(t.Type() == pcbnew.PCB_VIA_T and t.GetNetname() == net
                      and math.hypot(t.GetPosition().x / 1e6 - x, t.GetPosition().y / 1e6 - y) < 0.05
                      for t in board.GetTracks())
            via = None if has or pad is None or pad.GetDrillSize().x else \
                route._pad_via(board, pad, rules, pcbnew.B_Cu, set(board.GetEnabledLayers().CuStack()))
            pcbnew.ZONE_FILLER(board).Fill(board.Zones())
            route._save_checked(board, dst)
            after, now, _ = route._close_all(slug, board, dst, planes, only={net}, quiet=True)
            if _no_worse(after, errors) and len(now) < len(opened) + len({t.GetNetname() for t in lifted}) + 1:
                after, now, _ = route._close_all(slug, board, dst, planes, quiet=True)
            if _no_worse(after, errors) and len(now) < len(opened):
                print(f"{slug}: {ref or 'end'}.{number or f'({x:g}, {y:g})'} [{net}] closed: "
                      f"{len(lifted)} pieces of other nets lifted within "
                      f"{radius:g} mm{' (locked copper too)' if locked else ''} and laid again{', a via in its pad' if via else ''}; "
                      f"{len(now)} open", flush=True)
                errors, opened = after, now
                break
            for ext in KEPT:                          # no better: the board as it was
                shutil.copyfile(dst[:-10] + ext + ".keep", dst[:-10] + ext)
            board, planes = _load(slug, dst)
        else:
            print(f"{slug}: {ref or 'end'}.{number or f'({x:g}, {y:g})'} [{net}] stays open", flush=True)
    for ext in KEPT:
        if os.path.exists(dst[:-10] + ext + ".keep"):
            os.remove(dst[:-10] + ext + ".keep")
    route._keep(dst)                 # the run finished: route.py's exit hook must not put the board back
    return len(opened), errors


def tight():
    """The path search keeps maze.MARGIN (0.01 mm) beyond the rule's clearance, for a diagonal step that
    clips a corner. CLOSE_TIGHT=1 drops it: a gap of exactly track plus two clearances is then a way
    through, and KiCad's rule check, which every step here has to pass, is the judge of the result. A
    plug pin of the module frame had 0.26 mm between a via and its neighbour's stub for a 0.24 mm way."""
    import maze
    names = maze.find.__code__.co_varnames[:maze.find.__code__.co_argcount]
    defaults = list(maze.find.__defaults__)
    defaults[names.index("margin") - (len(names) - len(defaults))] = 0.0
    maze.find.__defaults__ = tuple(defaults)


def _radii(default):
    """The lifting radii from CLOSE_RADII ("1.6,2.0"), or a sentence saying what is wrong with it:
    a bad setting is a typo in a shell, not a traceback from the middle of a close."""
    raw = os.environ.get("CLOSE_RADII")
    if not raw:
        return default
    try:
        out = tuple(float(v) for v in raw.split(","))
    except ValueError:
        raise SystemExit(f"CLOSE_RADII must be comma-separated millimetres, as 1.6,2.0, not {raw!r}")
    if any(v <= 0 for v in out):
        raise SystemExit(f"CLOSE_RADII must be positive, not {raw}")
    return out


if __name__ == "__main__":
    if route._flag("CLOSE_TIGHT"):
        tight()
    RADII = _radii(RADII)
    for name in sys.argv[1:]:
        if name not in route.BOARDS:
            raise SystemExit(f"unknown board {name}; choose from {', '.join(route.BOARDS)}")
        if not os.path.exists(os.path.join(ROOT, "routed", name + ".kicad_pcb")):
            print(f"{name}: no routed board; run make route first")
            continue
        left, errors = close(name)
        print(f"{name}: {left} connections left, rule check: {errors or 'none'}")
