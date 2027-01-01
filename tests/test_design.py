"""Tests of the design generator and its checks. Run with KiCad's Python:  make test

Each check that guards the design is exercised twice: the design as written must pass it, and a
deliberately broken copy must fail it. Boards are built into a temporary folder, never into the repo.
"""
import csv
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))

import adapters  # noqa: E402
import capture  # noqa: E402
import case  # noqa: E402
import compute  # noqa: E402
from decimal import Decimal  # noqa: E402

import cost  # noqa: E402
import cooling  # noqa: E402
import gen  # noqa: E402
import kicad  # noqa: E402
import layout  # noqa: E402
import model  # noqa: E402
import models3d  # noqa: E402
import numpy as np  # noqa: E402
import route  # noqa: E402
import schematic  # noqa: E402
import sim  # noqa: E402
import som  # noqa: E402
import tune_pairs  # noqa: E402
import viewer_zh  # noqa: E402


@pytest.fixture(scope="session")
def design(tmp_path_factory):
    """All six boards, built into a temporary folder."""
    root = kicad.ROOT
    kicad.ROOT = out = str(tmp_path_factory.mktemp("boards"))
    placed = {}
    boards = [capture.build(), adapters.hdmi(), adapters.gmsl(), compute.build(), adapters.gmsl12(), som.build()]
    start = len(model.errors)
    for b in boards:
        kicad.write(b, placed)
    kicad.ROOT = root
    return dict(boards=boards, placed=placed, build_errors=model.errors[start:], root=out)


def new_errors(fn):
    start = len(model.errors)
    fn()
    return model.errors[start:]


# ---- the design as written ----

def test_boards_build_without_errors(design):
    assert design["build_errors"] == []


def test_every_generator_check_passes(design):
    def run():
        for b in design["boards"]:
            gen.check_placement(b)
            gen.check_nets(b)
            gen.check_supplies(b)
            gen.check_pairs(b, design["placed"][b.slug])
            if b.folder == "camera-adapters":
                gen.check_adapter(b)
        gen.check_driver(design["boards"][0])
        case.check_heights(design["boards"][0], [design["boards"][i] for i in (1, 2, 4)], design["boards"][3],
                           design["boards"][5])
    assert new_errors(run) == []


def test_all_boards_share_the_outline(design):
    cap, hdmi, gmsl, cmp_, g12, frame = design["boards"]
    assert (g12.w, g12.h, g12.keep) == (hdmi.w, hdmi.h, hdmi.keep)
    assert (cap.w, cap.h) == (cmp_.w, cmp_.h) == (frame.w, frame.h) == (model.BW, model.BH) == (60.0, 40.0)
    assert (hdmi.w, hdmi.h) == (gmsl.w, gmsl.h) == (60.0, 24.0)
    assert hdmi.keep == gmsl.keep            # one case grips both cards in the same place


@pytest.mark.parametrize("slug,ref,mate", [("uno_compute", "P1", "J1"), ("uno_adp_hdmi", "P1", "J2"), ("uno_adp_gmsl", "P1", "J2"),
                                           ("uno_adp_gmsl12", "P1", "J2")])
def test_mezzanine_plugs_take_the_nets_of_their_sockets(design, slug, ref, mate):
    placed = design["placed"]
    socket = [(x, y, pad.GetNetname()) for num, pad, x, y in placed["uno_capture"][mate] if num.isdigit()]
    plug = [(x, y, pad.GetNetname()) for num, pad, x, y in placed[slug][ref] if num.isdigit()]
    assert len(plug) == len(socket) == 80
    for x, y, net in plug:
        d, want = min((abs(x - sx) + abs(y - sy), snet) for sx, sy, snet in socket)
        assert d < 0.2 and net == want


@pytest.mark.parametrize("socket_ref,plug_ref", [("J5", "P2"), ("J6", "P3")])
def test_frame_plugs_take_the_nets_of_the_compute_sockets(design, socket_ref, plug_ref):
    """The pad that lands on each compute-board receptacle contact carries the same net (som.UNCROSS included)."""
    placed = design["placed"]
    socket = [(x, y, pad.GetNetname()) for num, pad, x, y in placed["uno_compute"][socket_ref] if num.isdigit()]
    plug = [(x, y, pad.GetNetname()) for num, pad, x, y in placed["uno_som"][plug_ref] if num.isdigit()]
    assert len(plug) == len(socket) == 80
    for x, y, net in plug:
        d, want = min((abs(x - sx) + abs(y - sy), snet) for sx, sy, snet in socket)
        assert d < 0.2 and net == want, (plug_ref, x, y, net, want)


def _netted_interior(board, ref="U1"):
    """The netted balls of `ref` off the outer ring, as "ref.pad" — the ones that need a way off the
    top layer."""
    pads = [p for p in board.FindFootprintByReference(ref).Pads() if p.GetNumber()]
    xs = sorted({round(p.GetPosition().x / 1e6, 3) for p in pads})
    ys = sorted({round(p.GetPosition().y / 1e6, 3) for p in pads})
    return [p for p in pads if p.GetNetname() and not route._outer_ring(p, xs, ys)]


def test_every_interior_fpga_ball_gets_a_via(design):
    """The CBG256's 0.8 mm pitch leaves a 0.40 mm channel between two 0.40 mm lands, and the centre of
    a four-ball square stands 0.28 mm from the nearest pad corner: most netted interior balls take a
    dogbone through the board. The rest cannot: J1's pads sit under the array's left columns on B.Cu,
    and the bottom-side decoupling blocks squares round the ring, so those balls take a via in their
    own land, blind to In3 like the frame's. Every netted interior ball gets one or the other; the
    outer ring escapes outward and gets nothing."""
    path = os.path.join(design["root"], "capture-board", "kicad", "uno_capture.kicad_pcb")
    board = route.pcbnew.LoadBoard(path)
    route.add_planes(board, route.BOARDS["uno_capture"][1])
    assert "uno_capture" not in route.VIA_IN_PAD_THROUGH and "uno_capture" in route.VIA_IN_PAD
    in_pad, blocked, dogbones = route._fanout_stage(board, "uno_capture")
    assert blocked == [] and not set(dogbones) & set(in_pad)
    netted = {f"U1.{p.GetNumber()}" for p in _netted_interior(board)}
    assert set(dogbones) | set(in_pad) == netted and len(dogbones) == len(set(dogbones))
    assert in_pad and dogbones
    # the in-pad vias stop at In3; the dogbones go through
    for v in board.GetTracks():
        if v.Type() != route.pcbnew.PCB_VIA_T:
            continue
        if v.GetViaType() == route.pcbnew.VIATYPE_BLIND:
            assert list(v.GetLayerSet().CuStack())[-1] == board.GetLayerID("In3.Cu")
    assert route.fanout_gaps("uno_capture", path) == []


def test_a_board_can_have_a_through_via_in_every_ball_land_instead(design, monkeypatch):
    """route.VIA_IN_PAD_THROUGH, which no board uses now: a via of the board's smallest size in the
    land of every netted interior ball, through where a through via can pass and blind to In3 for the
    ground balls (their plane is on In1) and the balls over J1's pads on B.Cu, and no dogbones. The
    CBG256's 0.40 mm lands take the 0.25 mm via."""
    import pcbnew
    monkeypatch.setattr(route, "VIA_IN_PAD_THROUGH", ("uno_capture",))
    board = route.pcbnew.LoadBoard(os.path.join(design["root"], "capture-board", "kicad", "uno_capture.kicad_pcb"))
    route.add_planes(board, route.BOARDS["uno_capture"][1])
    in_pad, blocked, dogbones = route._fanout_stage(board, "uno_capture")
    assert blocked == [] and dogbones == []
    assert len(in_pad) == len(set(in_pad)) == len(_netted_interior(board))
    vias = [t for t in board.GetTracks() if t.Type() == pcbnew.PCB_VIA_T]
    assert all(v.IsLocked() and v.GetFillingMode() == pcbnew.FILLING_MODE_FILLED for v in vias)
    assert all(v.GetDrillValue() == pcbnew.FromMM(0.15) and v.GetFrontWidth() == pcbnew.FromMM(0.25) for v in vias)
    blind = [v for v in vias if v.GetViaType() == pcbnew.VIATYPE_BLIND]
    assert blind and len(blind) < len(vias)
    assert all(list(v.GetLayerSet().CuStack())[-1] == board.GetLayerID("In3.Cu") for v in blind)
    # nothing over J1's pads is left to B.Cu: those balls and the ground balls are the blind ones
    assert all(v.GetNetname() == "GND" or v.GetViaType() == pcbnew.VIATYPE_BLIND for v in
               (v for v in vias if v.GetViaType() == pcbnew.VIATYPE_BLIND))


def test_the_capture_decoupling_sits_in_the_ring_round_the_array(design):
    """capture.diagonal_caps: []. In the 0.5 mm ASG256 three 0201s stood under the array, each turned
    45 degrees across a diagonal pair of a supply ball and a ground ball 0.71 mm apart. On the 0.8 mm
    grids (CBG256, CSG324) the diagonal is 1.13 mm, too far for an 0201, and the vias fill the squares
    under the array: no capacitor stands there. The three 100n that scheme gave stand on the top side
    east of the array (found by position and nets, since references move with the BOM), on +1V0, +1V8
    and +3V3."""
    import pcbnew
    board = pcbnew.LoadBoard(os.path.join(design["root"], "capture-board", "kicad", "uno_capture.kicad_pcb"))
    assert capture.diagonal_caps() == []
    east = capture.U1_XY[0] + 8.5 * capture.BALL_PITCH + 0.2         # the last ball land's east edge
    far = capture.J2_XY[0] - 2.4                                     # J2's courtyard begins here
    rails = {}
    for fp in board.GetFootprints():
        if fp.GetLayerName() != "F.Cu" or not fp.GetReference().startswith("C"):
            continue
        x = pcbnew.ToMM(fp.GetPosition().x) - kicad.OX
        y = capture.BH - (pcbnew.ToMM(fp.GetPosition().y) - kicad.OY)
        pads = {pad.GetNetname() for pad in fp.Pads() if pad.GetNumber()}
        if east < x < far and 11.0 < y < 23.0 and len(pads) == 2 and "GND" in pads and "100n" in fp.GetValue():
            rails[next(iter(pads - {"GND"}))] = (fp.GetReference(), round(x, 2), round(y, 2))
    assert sorted(rails) == ["+1V0", "+1V8", "+3V3"], rails
    assert [rails[r][2] for r in ("+1V0", "+1V8", "+3V3")] == [13.0, 14.0, 15.0]     # the three in one column


def test_the_frames_plane_balls_get_a_blind_via_in_their_land_first(design):
    """On the module frame every interior pad of the module that is on a plane net gets the blind
    via in its land before the dogbones are placed (route.PLANE_BALLS_IN_PAD), so the gaps between
    the module's pads are left for signals: the plugs' inner-row pins under them have nowhere else
    to change layer. Each such via is blind over the board's span, which reaches the pad's plane,
    and every other netted interior pad still gets a dogbone or an in-pad via."""
    import pcbnew
    slug = "uno_som"
    assert slug in route.PLANE_BALLS_IN_PAD and "uno_capture" not in route.PLANE_BALLS_IN_PAD
    board = pcbnew.LoadBoard(os.path.join(design["root"], "compute-board", "kicad", slug + ".kicad_pcb"))
    planes = route.BOARDS[slug][1]
    route.add_planes(board, planes)
    assert route._deep_nets(board, slug, planes) == set()         # GND on In1 and VPH_PWR on In3 are both inside the span
    # a net whose planes all lie below the span is deep; on the capture board every plane (GND, on
    # In1) lies inside its In3 span, so nothing there is deep and its in-pad vias stay blind
    assert route._deep_nets(board, slug, {"In1.Cu": "GND", "In5.Cu": "+3V3"}) == {"+3V3"}
    assert route._deep_nets(board, "uno_capture", route.BOARDS["uno_capture"][1]) == set()
    first, blocked = route.via_in_pad(board, slug, nets=set(planes.values()))
    assert blocked == [] and len(first) > 40
    u1 = board.FindFootprintByReference("U1")
    nets = {f"U1.{p.GetNumber()}": p.GetNetname() for p in u1.Pads()}
    assert {nets[ref] for ref in first} == {"GND", "VPH_PWR"}
    span = [board.GetLayerID(n) for n in ("F.Cu", "In1.Cu", "In2.Cu", "In3.Cu")]
    vias = [t for t in board.GetTracks() if t.Type() == pcbnew.PCB_VIA_T]
    assert len(vias) == len(first) and all(v.GetViaType() == pcbnew.VIATYPE_BLIND and list(v.GetLayerSet().CuStack()) == span
                                           and v.IsLocked() and v.GetFillingMode() == pcbnew.FILLING_MODE_FILLED for v in vias)
    dogbones = route.fanout(board, route.rules_for(board, smallest=True), skip=set(first))
    rest, blocked = route.via_in_pad(board, slug, skip=set(dogbones) | set(first))
    assert blocked == [] and not set(dogbones) & set(first) and not set(rest) & set(first)
    assert all(nets[ref] not in ("GND", "VPH_PWR") for ref in dogbones + rest)
    assert len(dogbones) < len(first)                              # the gaps are mostly free now


def test_fpga_balls_are_used_once():
    balls = [r[0] for r in capture.fpga_rows()]
    assert len(balls) == len(set(balls))
    for ref, (_, pins) in capture.CONNECTORS.items():
        assert len(pins) == (80 if ref in ("J1", "J2") else 60), ref


def test_every_part_is_classified_from_its_footprint(design):
    """The BOM, the case and the viewer each used to keep their own list of part keys, so a new part
    fell through whichever list was not edited. They now all read model.part_class."""
    import bom
    seen = {}
    for b in design["boards"]:
        for p in b.parts:
            cls = model.part_class(p.key, p.fp)
            assert cls in ("capacitor", "resistor", "ferrite", "inductor", "led", "clock", "connector",
                           "copper", "ic"), (p.key, p.fp, cls)
            assert cls not in ("copper",) or p.key in bom.NO_PART, (p.key, cls)
            seen.setdefault(p.key, cls)
    for key in model.CATALOG:
        assert model.part_class(key, model.CATALOG[key][2]) == seen.get(key, model.part_class(key, model.CATALOG[key][2]))
    for key, cls in seen.items():                      # a part must not be an IC just because nobody looked
        if key not in bom.NO_PART:                     # copper has no BOM line to categorise
            assert bom.category(cls) in bom.CATEGORIES, (key, cls)
    assert seen["L3u3"] == "inductor" and seen["L_POC1"] == "inductor"
    assert model.part_class("FB", model.PASSIVE_FP[("FB", "0402")]) == "ferrite"      # no ferrite on a board now
    assert seen["DF40_P"] == "connector" and seen["UFL"] == "connector" and seen["TP"] == "copper"


def test_stack_view_measures_the_connectors_it_draws(design):
    """The side elevation used to carry the 60-pin mezzanine widths as literals and went stale when
    both parts became 80-pin. It now reads the placed parts, so the drawing cannot disagree with the boards."""
    cap_b, hdmi = design["boards"][:2]

    cmp_z = 10.4 + model.PCB["uno_capture"] + case.GAP_COMPUTE              # the capture board is 1.2 mm since it has ten layers
    z = {"cap": 10.4, "cmp": cmp_z, "adp": 6.4, "som": cmp_z + 2.7, "top": cmp_z + 7.0}
    rows = gen.stack_rows(z, {"length": 47.3}, design["boards"])
    by_name = {r["name"]: r for r in rows}
    for name, board, ref in (("Mezzanine J1", cap_b, "J1"), ("Mezzanine J2", cap_b, "J2"),
                             ("Micro-HDMI sockets (", hdmi, "J10"), ("Micro-HDMI sockets, other end", hdmi, "J12")):
        row = next(r for n, r in by_name.items() if n.startswith(name))
        x0, _, x1, _ = case.stack_box(board, next(p for p in board.parts if p.ref == ref))
        assert abs(row["x"] - x0) < 0.01 and abs(row["w"] - (x1 - x0)) < 0.01, (name, row)
    j1 = next(r for n, r in by_name.items() if n.startswith("Mezzanine J1"))
    j2 = next(r for n, r in by_name.items() if n.startswith("Mezzanine J2"))
    assert j1["w"] > 15.6 and j2["w"] > 4.8            # the 80-pin parts, not the old 60-pin spans
    assert abs(j1["z1"] - j1["z0"] - case.GAP_COMPUTE) < 0.01
    assert abs(j2["z1"] - j2["z0"] - case.GAP_ADAPTER) < 0.01


def test_urs_channel_counts(design):
    nets = design["boards"][0].nets()

    def count(pattern):
        return sum(1 for n in nets if re.fullmatch(pattern, n))
    assert count(r"CAN\d+_H") == 10                 # F-02
    assert count(r"US\d+_TRIG_5V") == 12            # F-03
    assert count(r"CSI\d_CLK_P") == 4               # F-05
    assert count(r"GPIO\d") == 8                    # F-10


# ---- checks must fail on a broken design ----

@pytest.mark.parametrize("key,tall,expect", [
    ("USBC", 3.5, "do not fit in the 4.0 mm gap"),             # the receptacle meets a capture-board part below it
    ("MAYA", 3.8, "the gap on its bottom side leaves 3.7 mm"),  # taller than the whole gap to the capture board
    ("BUCK", 1.3, "the gap on its top side leaves 1.2 mm"),     # a top-side part reaches the module frame
    ("0402", 0.7, "under the module's opening, limit 0.6 mm"),  # the module's underside parts hang in the opening
])
def test_compute_board_part_taller_than_its_gap_is_rejected(design, monkeypatch, key, tall, expect):
    """Every part of the compute board has a height, and each of the three limits it lives under
    refuses a part that breaks it; at the heights in the table the board passes."""
    b = design["boards"]
    assert all(model.height(p) > 0 for p in b[3].parts if p.key != "FID" and not p.key.startswith("DF40")), \
        [p.ref for p in b[3].parts if not model.height(p)]
    assert new_errors(lambda: case.check_heights(b[0], [b[1], b[2], b[4]], b[3], b[5])) == []
    monkeypatch.setitem(model.HEIGHT, key, tall)
    errs = new_errors(lambda: case.check_heights(b[0], [b[1], b[2], b[4]], b[3], b[5]))
    assert any("uno_compute" in e and expect in e for e in errs), errs


def test_uncompressed_thermal_pad_is_rejected(design, monkeypatch):
    monkeypatch.setattr(case, "PAD_FREE", 0.5)
    errs = new_errors(lambda: case.check_heights(design["boards"][0], design["boards"][1:3], design["boards"][3],
                                                 design["boards"][5]))
    assert any("thermal pad" in e for e in errs)


@pytest.mark.parametrize("change,expect", [
    (lambda b: b.i2c.update({"U2": (0x27, None)}), "share I2C address"),
    (lambda b: b.i2c.update({"U1": (0x26, "UNO_ADDR_DESER")}), "driver's UNO_ADDR_DESER"),
    (lambda b: b.i2c.update({"U2": (0x2b, "UNO_ADDR_POC")}), "driver's UNO_ADDR_POC"),
    (lambda b: b.i2c.pop("U2"), "but not both"),
    (lambda b: b.j2_load.update({"+1V8": 0.6}), "too much for 2 pins"),
    (lambda b: b.j2_load.update({"VCAM": 4.1}), "too much for 16 pins"),
    (lambda b: b.j2_load.pop("+5V"), "no current budget"),
    (lambda b: b.j2_load.pop("VCAM"), "no current budget"),
])
def test_adapter_card_checks_reject(change, expect):
    b = adapters.gmsl()
    assert new_errors(lambda: gen.check_adapter(b)) == []
    change(b)
    assert any(expect in e for e in new_errors(lambda: gen.check_adapter(b)))


def test_camera_current_above_the_filter_rating_is_rejected(monkeypatch):
    assert new_errors(adapters.gmsl) == []
    monkeypatch.setattr(adapters, "POC_ISET_K", 49.9)
    assert any("PoC filter is rated" in e for e in new_errors(adapters.gmsl))


def test_driver_header_must_match_the_board():
    b = capture.build()
    assert new_errors(lambda: gen.check_driver(b)) == []
    b.parts[0].pins["9999"] = "GPIO8"
    assert any("UNO_NUM_GPIO" in e for e in new_errors(lambda: gen.check_driver(b)))


def test_wrong_supply_voltage_is_rejected():
    b = adapters.gmsl()
    assert new_errors(lambda: gen.check_supplies(b)) == []
    next(p for p in b.parts if p.ref == "U1").pins["30"] = "+3V3"      # 1.2 V pin on 3.3 V
    assert any("U1" in e and "allowed 1.14 to 1.26" in e for e in new_errors(lambda: gen.check_supplies(b)))


def test_single_pin_net_is_rejected():
    b = adapters.hdmi()
    next(p for p in b.parts if p.ref == "U5").pins["3"] = "ORPHAN"
    assert any("ORPHAN" in e for e in new_errors(lambda: gen.check_nets(b)))


# ---- stack-up and impedance ----

@pytest.mark.parametrize("layers,thickness", [(8, 1.0), (6, 1.0), (4, 1.0), (8, 1.2)])
def test_stackup_adds_up(layers, thickness):
    stack = model.stackup(layers, thickness)
    assert abs(sum(t for _, _, t in stack) - thickness) < 1e-6
    assert sum(1 for name, _, _ in stack if name.endswith(".Cu")) == layers
    assert stack[1][2] == model.IMPEDANCE[layers][0] == stack[-2][2]     # outer dielectric sets the impedance


def test_jlc_hdi_stackups_use_single_dielectric_laser_steps():
    """Third-order JLC microvias cross one dielectric each, with thickness <= drill * 0.8."""
    for slug, layers, thickness, drill in (("uno_capture", 12, 1.2, 0.1), ("uno_som", 8, 1.2, 0.125)):
        stack = model.stackup(layers, thickness, slug)
        dielectric = [t for name, _, t in stack if not name.endswith(".Cu")]
        assert abs(sum(t for _, _, t in stack) - thickness) < 1e-6
        assert max(dielectric[:3] + dielectric[-3:]) <= drill * 0.8


def test_too_thin_a_board_is_rejected():
    assert any("too thin" in e for e in new_errors(lambda: model.stackup(8, 0.5)))


def test_trace_widths_follow_impedance():
    assert kicad.trace(50, 4) > kicad.trace(75, 4)
    assert kicad.trace(85, 8, True) > kicad.trace(100, 8, True)
    assert 49 < sim.z0(kicad.trace(50, 4), *model.IMPEDANCE[4][:2]) < 51      # the width really is 50 ohm
    # a width the fabricator cannot etch is not an error: the class gets the minimum, and it is recorded
    assert new_errors(lambda: kicad.trace(150, 8, True)) == [] and kicad.trace(150, 8, True) == kicad.RULES[8][0]
    assert any("150 ohm pair on F.Cu" in n and f"below the {kicad.rules('uno_compute', 8)[0]:g} mm minimum" in n
               for n in kicad.NARROW)


# ---- signal-integrity model ----

def test_adi_masks():
    assert float(sim.mask_pcb_il(100e6)) == -0.85
    assert abs(float(sim.mask_pcb_il(3e9)) + 2.0) < 1e-9
    assert float(sim.mask_return_loss(3e9)) == -8.0
    assert float(sim.mask_return_loss(2e6)) == pytest.approx(-7.8)


def test_channel_model_is_physical():
    w = kicad.trace(50, 4)
    s11, s21 = sim.channel_s(4, model.IMPEDANCE[4][1], 0.02, w, 50.0)
    assert np.all(np.abs(s21) <= 1.0) and np.all(np.abs(s11) <= 1.0)             # passive
    assert np.all(np.abs(s11) ** 2 + np.abs(s21) ** 2 <= 1.0 + 1e-9)             # no gain
    assert np.min(sim.db(s21) - sim.mask_pcb_il(sim.FREQS)) > 0                  # 20 mm passes the mask
    _, long = sim.channel_s(4, model.IMPEDANCE[4][1], 0.60, w, 50.0)
    assert np.min(sim.db(long) - sim.mask_pcb_il(sim.FREQS)) < 0                 # 600 mm does not
    assert sim.db(long)[-1] < sim.db(s21)[-1]                                    # longer is lossier


def test_channel_with_poc_filter_meets_the_masks():
    w = kicad.trace(50, 4)
    er = model.IMPEDANCE[4][1]

    def margins(poc):
        s11, s21 = sim.channel_s(4, er, 0.02, w, 50.0, poc)
        return (float(np.min(sim.db(s21) - sim.mask_pcb_il(sim.FREQS))),
                float(np.min(sim.mask_return_loss(sim.FREQS) - sim.db(s11))))
    il, rl = margins(sim.POC)
    assert il > 0 and rl > 0                                   # the filter on the board passes
    il, rl = margins((0.0, 1e-6, 1e9))                         # a lone 1 uH inductor shorts the reverse channel
    assert il < 0 and rl < 0
    assert sim.POC == (650e-9, 47e-6, 1500.0)                  # the values placed on the cards


def test_poc_filter_blocks_both_data_bands():
    z = np.abs(sim.poc_impedance(650e-9, 47e-6, 1500.0))
    assert z[sim.FREQS >= 100e6].min() > 1000          # forward channel
    assert z[sim.FREQS >= 5e6].min() > 1000            # reverse channel above 5 MHz
    assert z[0] < 1000                                 # the known shortfall at 2 MHz is still reported


def test_touchstone_files_are_well_formed(tmp_path):
    w = kicad.trace(50, 4)
    s11, s21 = sim.channel_s(4, model.IMPEDANCE[4][1], 0.02, w, 50.0)
    path = tmp_path / "ch.s2p"
    sim.write_s2p(str(path), s11, s21, s21, s11, 50.0)
    lines = path.read_text().splitlines()
    assert lines[1].startswith("# Hz S RI R")
    rows = [line.split() for line in lines[2:]]
    assert len(rows) == len(sim.FREQS) and all(len(r) == 9 for r in rows)


def test_touchstone_files_on_disk_are_passive_and_reciprocal():
    """Read back every generated channel file the way a channel simulator would. With the PoC filter
    on one side the channel is asymmetric; writing S11 for S22 made all 16 files non-passive."""
    files = sorted(os.listdir(os.path.join(model.ROOT, "sim")))
    files = [f for f in files if f.endswith("_pcb.s2p")]
    assert len(files) == 16
    for name in files:
        rows = [line.split() for line in open(os.path.join(model.ROOT, "sim", name)) if line[0] not in "!#"]
        d = np.array(rows, dtype=float)
        assert np.all(np.diff(d[:, 0]) > 0), name
        s11, s21, s12, s22 = (d[:, 1 + 2 * k] + 1j * d[:, 2 + 2 * k] for k in range(4))
        assert np.abs(s21 - s12).max() < 1e-9, name
        assert sim.passivity(s11, s21, s12, s22) <= 1 + 1e-9, name


def test_asymmetric_channel_is_written_with_its_own_s22():
    w = kicad.trace(50, 4)
    s11, s21, s12, s22 = sim.channel_s4(4, model.IMPEDANCE[4][1], 0.02, w, 50.0, sim.POC)
    assert np.abs(s11 - s22).max() > 1e-3                       # the filter is on port 1 only
    assert sim.passivity(s11, s21, s12, s22) <= 1 + 1e-9
    # The symmetric file (S11 written for S22) claims less loss than the network has. Before the conductor
    # loss was in its right unit the line was all but lossless and that pushed the file past 1 (1.006).
    assert sim.passivity(s11, s21, s21, s11) > sim.passivity(s11, s21, s12, s22)


# ---- cooling and case ----

def lid(**kw):
    args = dict(fin=case.FIN, fin_t=case.FIN_T, pitch=case.FIN_PITCH, n=case.FIN_N,
                plenum=case.FIN - case.FAN_T - case.GUARD, pocket=case.FAN + 0.6, run=39.3,
                fan=case.FAN_PART, guard_open=case.guard_open())
    args.update(kw)
    return cooling.evaluate(**args)


def test_heat_sink_meets_its_limit():
    r = lid()
    assert r["r_sink"] <= case.R_SINK_MAX
    assert 0 < r["flow_cfm"] < r["free_cfm"]           # the recessed fan is throttled, never above free air
    assert case.FIN_PITCH - case.FIN_T >= 0.999        # gaps stay 1 mm for dust


def test_cooling_model_trends():
    taller = lid(fin=case.FIN + 2, plenum=case.FIN + 2 - case.FAN_T - case.GUARD)
    assert taller["r_sink"] < lid()["r_sink"]                                            # taller fins cool better
    assert lid(fan="MF30060V2-1000U-A99")["r_sink"] > lid()["r_sink"]                    # the quiet fan cools worse
    assert lid(fin_t=1.2, pitch=3.0, n=12)["r_sink"] > lid()["r_sink"]                   # the old coarse fins were worse
    assert lid(guard_open=1.0)["r_sink"] < lid()["r_sink"]                                # the guard costs airflow
    assert lid(guard_open=1.0)["flow_cfm"] > lid()["flow_cfm"]


def test_case_sizes(design, tmp_path, monkeypatch):
    monkeypatch.setattr(case, "ROOT", str(tmp_path))
    cap, hdmi, gmsl, cmp_, g12, frame = design["boards"]
    errs = []
    small = ai = None

    def run():
        nonlocal small, ai
        small = case.write(cap, hdmi, cmp_, frame, others=[gmsl, g12])
        ai = case.write(cap, hdmi, cmp_, frame, others=[gmsl, g12], accel=True, name="uno_case_ai")
    errs = new_errors(run)
    assert errs == []
    assert small["length"] < 70 and small["width"] < 46 and small["height"] < 38        # the small case stays small
    z = small["board_z"]                                                                  # four levels: card, capture, compute, frame
    assert abs(z["som"] - z["cmp"] - model.PCB["uno_compute"] - model.GAP_FRAME) < 0.011
    assert abs(z["top"] - z["som"] - model.PCB["uno_som"] - case.MODULE_H - case.PAD) < 0.011
    assert ai["length"] >= case.ACCEL_CARD[0] + 6                                          # the card fits lengthways
    assert ai["height"] - small["height"] >= case.ACCEL_CLEAR                              # and has its bay
    scad = (tmp_path / "case" / "uno_case_ai.scad").read_text()
    assert "clash_uno_adp_gmsl12" in scad and f"PT = {case.FLOOR + case.ACCEL_CLEAR + case.PLINTH_ROOF:g};" in scad
    assert "module door() difference()" in scad and "grooves for the carrier" in scad      # card fits from below
    assert case.DOOR[0] - 4 >= case.ACCEL_CARD[0] and case.DOOR[1] - 6.4 >= case.ACCEL_COOLER[1]   # card and cooler pass the opening
    assert case.ACCEL_CLEAR >= 1.0 + 1.9 + 0.8 + case.ACCEL_COOLER[2]            # carrier, underside parts, board, cooler
    assert "tails of the PCIe flex" in scad and "exhaust slots beside the cooler" in scad
    assert "relief where the flex leaves its connector" in scad
    # the ledges under the compute board and the frame are cut where a part reaches the end wall
    j7, j9 = (next(p for p in cmp_.parts if p.ref == r) for r in ("J7", "J9"))
    for line in re.findall(r"lip\(\d, ([\d.]+), ([\d.]+), ZM - LG - LT\);", scad):
        lo, hi = map(float, line)
        for p in (j7, j9):
            assert hi <= p.box[1] or lo >= p.box[1] + p.box[3], (line, p.ref)
    assert "ZF - LG - LT" in scad
    assert "module fan_guard()" in scad and "GUARD_SQ" in scad                          # the flush fan guard
    small_scad = (tmp_path / "case" / "uno_case.scad").read_text()
    assert "module door() {}" in small_scad and "stepped foot recesses" in small_scad
    assert "module fan_guard()" in small_scad
    assert "relief where the flex" not in small_scad
    assert f'text("{case.LOGO}"' in scad and f"rotate({case.VENT_SLANT})" in scad      # name and slanted vents are there
    web = case.VENT_PITCH - (case.VENT_H * 0.4226 + case.VENT_W * 0.9063)               # plastic left between slanted slots
    assert web >= 0.8 and (case.WALL_END - case.SCREW_PILOT) / 2 >= 1.0
    assert 0.55 <= case.guard_open() <= 1.0 and case.GUARD <= case.FIN - case.FAN_T     # the guard leaves air and the fan seat


def test_case_geometry_validation_rejects_bad_fancy_details(monkeypatch):
    """A malformed decorative/thermal constant must stop before OpenSCAD sees it."""
    monkeypatch.setattr(case, "FIN_N", 3)
    assert any("FIN_N" in e for e in case.validate_case_geometry())
    monkeypatch.setattr(case, "FIN_N", 22)
    monkeypatch.setattr(case, "GUARD_RINGS", (10.0, 26.0, 18.0))
    assert any("guard rings" in e for e in case.validate_case_geometry())
    monkeypatch.setattr(case, "GUARD_RINGS", (26.0, 18.0, 10.0))
    monkeypatch.setattr(case, "BADGE_D", case.WALL_SIDE)
    assert any("badge" in e for e in case.validate_case_geometry())


def test_thin_end_wall_is_rejected(design, tmp_path, monkeypatch):
    monkeypatch.setattr(case, "ROOT", str(tmp_path))
    monkeypatch.setattr(case, "WALL_END", 3.0)
    cap, hdmi, gmsl, cmp_, _, frame = design["boards"]
    assert any("beside the lid screws" in e for e in new_errors(lambda: case.write(cap, hdmi, cmp_, frame)))


def test_system_facts_are_consistent():
    s = compute.SYSTEM
    assert s["npu_tops"] is None and s["total_tops"] == s["accel_tops"]      # no invented NPU figure
    assert "Arm" in s["arch"] and s["cores"] == 8 and "QCS8550" in s["soc"] and "IM-SOM-8553" in s["module"]
    assert sum(int(n) for n in s["cpu_layout"].split("+")) == s["cores"]     # 1 prime + 4 gold + 3 silver
    text = " ".join(str(v) for v in s.values())
    for stale in ("Thundercomm", "Oryon", "C8750", "Q-8750", "16 GB", "DisplayPort alt"):
        assert stale not in text, stale
    assert "cpu_ghz" not in s and "GHz" not in s["cpu"].replace("no clock speed", "")   # none is in IMDT's documents
    assert "TOPS" not in s["gpu"] and not re.search(r"Adreno \d", s["gpu"])              # nor a GPU model number
    # the module on the frame's BOM is the one the facts describe, and the catalogue cites IMDT's files
    assert model.CATALOG["SOM"][0] == "IMDT IM-SOM-8553" and "IM-DOC-0242-08" in model.CATALOG["SOM"][3]


# ---- the compute module and its frame ----

def test_every_used_module_pad_carries_the_signal_imdt_names():
    """som.USED names, for every module pad the design connects, the signal IMDT's pin map gives
    that pad; the CSV is their pin map. A pad that moved, or a net put on the wrong pad, fails here
    and in the build."""
    pads = {pad: signal for pad, _, _, signal, _, _ in model.som_pads()}
    assert len(pads) == 504
    for pad, (net, signal) in som.USED.items():
        assert pads.get(pad) == signal, (pad, net, signal, pads.get(pad))
    nets = [net for net, _ in som.USED.values() if net not in ("+1V8_SOM", "VPH_PWR")]
    assert len(nets) == len(set(nets))                                # one pad per signal
    for pad in ("53", "1", "69"):                                     # pads IMDT says must stay open
        assert pad not in som.USED
    wrong = dict(som.USED, **{"160": ("CSI0_CLK_P", "CSI7_A0_CLK_M")})
    start = len(model.errors)
    good = som.USED
    try:
        som.USED = wrong
        som.build()
    finally:
        som.USED = good
    assert any("module pad 160" in e for e in model.errors[start:])
    del model.errors[start:]


def test_frame_link_lists_are_complete_and_keep_pairs_together(design):
    """J5 / P2 and J6 / P3: 80 pins each, every pair on neighbouring pins of one row with a ground
    on both sides, every signal the frame sends down present exactly once, and enough supply contacts."""
    placed = design["placed"]
    cmp_, frame = design["boards"][3], design["boards"][5]
    for ref, plug in (("J5", "P2"), ("J6", "P3")):
        pins = som.LINK[ref]
        assert len(pins) == 80
        for i, net in enumerate(pins):
            if net.endswith("_P"):                 # N on the neighbouring pin of the same row (som.UNCROSS: before P)
                k = min(i, pins.index(net[:-2] + "_N"))
                assert abs(i - pins.index(net[:-2] + "_N")) == 2, (ref, net)
                assert pins[k - 2] == "GND" and pins[k + 4] == "GND", (ref, net)
        a = {num: pad.GetNetname() for num, pad, _, _ in placed["uno_compute"][ref] if num.isdigit()}
        b = {num: pad.GetNetname() for num, pad, _, _ in placed["uno_som"][plug] if num.isdigit()}
        assert a == b == {str(i + 1): n for i, n in enumerate(pins)}
        xy = {pad.GetNetname(): (x, y) for num, pad, x, y in placed["uno_compute"][ref] if num.isdigit()}
        for net, (x, y) in xy.items():
            if net.endswith("_P"):
                nx, ny = xy[net[:-2] + "_N"]
                assert abs(x - nx) + abs(y - ny) < 0.45, (ref, net)
    linked = [n for pins in som.LINK.values() for n in pins if n not in ("GND", "VPH_PWR", "+1V8_SOM")]
    assert len(linked) == len(set(linked))
    used = {net for net, _ in som.USED.values()}
    local = {"DBG_UART_TXD", "DBG_UART_RXD", "FORCE_USB_BOOT", "KPD_PWR_N", "PM_RESIN_N", "AUTO_PON", "VPH_PWR", "+1V8_SOM"}
    # PCIE_WAKE_N still has its pin on the plug, with the compute board's pull-up behind it, but the module's
    # own wake pad is left open on the frame (2 Dec, a decision recorded in tools/som.py and open_pins.csv)
    assert set(linked) == (used - local) | {"PCIE_WAKE_N"}
    assert "PCIE_WAKE_N" not in used and "A192" not in som.USED
    contacts = sum(p.count("VPH_PWR") for p in som.LINK.values())
    assert contacts * 0.3 >= som.VPH_A * 1.25
    assert not new_errors(lambda: [gen.check_nets(b) for b in (cmp_, frame)])
    # every net the compute board takes from the frame goes somewhere on it
    for net in linked:
        assert len(cmp_.nets()[net]) >= 2, net


def test_frame_cutout_keeps_copper_out(design):
    """The opening under the module is a hole in the board: the generated file carries a rule area
    over it on every copper layer, no pad of the frame is inside it, and the routed frame, when
    there is one, has no track or via in it."""
    import pcbnew
    frame = design["boards"][5]
    (cx, cy, cw, ch), = frame.cutouts
    assert (cw, ch) == model.SOM_CUTOUT and abs(cx + cw / 2 - model.BW / 2) < 1e-9
    m = kicad.CUTOUT_KEEP
    board = pcbnew.LoadBoard(os.path.join(design["root"], "compute-board", "kicad", "uno_som.kicad_pcb"))
    X, Y = (lambda x: pcbnew.FromMM(kicad.OX + x)), (lambda y: pcbnew.FromMM(kicad.OY + frame.h - y))
    areas = [z for z in board.Zones() if z.GetIsRuleArea() and z.GetDoNotAllowTracks() and z.GetDoNotAllowVias()]
    box = next(z.GetBoundingBox() for z in areas)
    assert abs(box.GetLeft() - X(cx - m)) < 2000 and abs(box.GetRight() - X(cx + cw + m)) < 2000
    assert abs(box.GetTop() - Y(cy + ch + m)) < 2000 and abs(box.GetBottom() - Y(cy - m)) < 2000
    assert all(areas[0].IsOnLayer(layer) for layer in board.GetEnabledLayers().CuStack())

    def inside(p, grow=0):
        return X(cx - m) - grow < p.x < X(cx + cw + m) + grow and Y(cy + ch + m) - grow < p.y < Y(cy - m) + grow
    pads = [pad for fp in board.GetFootprints() for pad in fp.Pads() if pad.GetNumber()]
    assert len(pads) > 500 and not [p.GetNumber() for p in pads if inside(p.GetPosition())]
    routed = os.path.join(model.ROOT, "routed", "uno_som.kicad_pcb")
    stale = not os.path.exists(routed) or pcbnew.ToMM(pcbnew.LoadBoard(routed).GetBoardEdgesBoundingBox().GetWidth()) < model.BW - 1.0
    if not stale:
        rb = pcbnew.LoadBoard(routed)
        for t in rb.GetTracks():
            half = t.GetWidth(pcbnew.F_Cu) // 2 if t.Type() == pcbnew.PCB_VIA_T else t.GetWidth() // 2
            ends = [t.GetPosition()] if t.Type() == pcbnew.PCB_VIA_T else [t.GetStart(), t.GetEnd()]
            assert not any(inside(e, -half) for e in ends), (t.GetNetname(), pcbnew.ToMM(ends[0].x), pcbnew.ToMM(ends[0].y))


def test_compute_board_supply_budget_and_copper(design):
    """Each rail's worst-case load is inside its converter's rating, the battery contacts and the
    fuse carry the sum at the lowest battery voltage, every supply via and area names a net of
    the board, and no IC supply pin sits on a rail outside its data-sheet range."""
    cmp_ = design["boards"][3]
    assert compute.PLANNED == [] and not cmp_.drawings
    for rail, amps in compute.LOADS.items():
        assert 0 < amps <= compute.BUCK_A, (rail, amps)
    assert compute.INPUT_A <= min(2 * compute.CONTACT_A, compute.FUSE_A)
    assert compute.LOADS["VPH_PWR"] == som.VPH_A and compute.LOADS["VCAM"] >= capture.LOAD_VCAM_A
    nets = cmp_.nets()
    assert cmp_.pours and cmp_.vias
    assert {net for _, net, *_ in cmp_.pours} | {via[0] for via in cmp_.vias} <= set(nets)     # a via may name its size too
    for layer, net, x0, y0, x1, y1 in cmp_.pours:
        assert 0 <= x0 < x1 <= cmp_.w and 0 <= y0 < y1 <= cmp_.h, (layer, net)
    assert new_errors(lambda: gen.check_supplies(cmp_)) == []
    assert model.rail_volts("VBAT_P", None) == model.VBAT and model.rail_volts("VPH_PWR", None) == 3.8
    # a 36 V converter on the 36 V battery rail is refused: its range must cover both ends of the battery's
    good = model.SUPPLY["BUCK60"]
    monkeypatch_supply = {**good, 2: (4.5, 36.0 - 0.1)}
    try:
        model.SUPPLY["BUCK60"] = monkeypatch_supply
        errs = new_errors(lambda: gen.check_supplies(cmp_))
    finally:
        model.SUPPLY["BUCK60"] = good
    assert any("VBAT_P (18 to 36 V)" in e for e in errs), errs
    # the module's pull-up rail feeds nothing but pull-ups and a bypass capacitor
    assert {p.split(".")[0][0] for p in (f"{r}.{n}" for r, n in nets["+1V8_SOM"])} <= {"J", "R", "C"}


def test_new_land_patterns_match_their_drawings():
    """The four land patterns drawn for the compute board, against the numbers on the drawings they cite."""
    import pcbnew
    board = pcbnew.CreateEmptyBoard()

    def pads(make):
        out = {}
        fp = make(board)                 # held, or SWIG frees the footprint while its pads are read
        for p in fp.Pads():
            if p.GetNumber():
                at = p.GetFPRelativePosition()
                out.setdefault(p.GetNumber(), []).append((round(at.x / 1e6, 4), round(at.y / 1e6, 4),
                                                          round(p.GetSizeX() / 1e6, 3), round(p.GetSizeY() / 1e6, 3)))
        return out
    xgl = pads(kicad.coilcraft_xgl6030)             # Coilcraft Doc 1635-1: two 4.04 x 5.50 pads, 1.43 mm apart
    assert xgl == {"1": [(-2.735, 0.0, 4.04, 5.5)], "2": [(2.735, 0.0, 4.04, 5.5)]}
    maya = pads(kicad.ublox_maya_w2)
    assert len(maya) == 86 and maya["A1"][0][:2] == (4.4, 6.6) and maya["M9"][0][:2] == (-4.4, -6.3)
    assert maya["G4"][0][:2] == (0.55, 0.0) and maya["G5"][0][:2] == (-0.55, 0.0) and "C3" not in maya and "L5" not in maya
    usb = pads(kicad.gct_usb4080)
    assert len(usb) == 25 and usb["A1"][0] == (-2.625, -0.623, 0.3, 0.95) and usb["B1"][0] == (2.625, 0.725, 0.3, 0.85)
    assert abs(usb["A12"][0][0] - usb["A1"][0][0] - 5.5) < 1e-9 and len(usb["SH"]) == 6
    fuse = pads(kicad.bourns_sf2410)
    assert fuse == {"1": [(-2.8, 0.0, 3.0, 3.15)], "2": [(2.8, 0.0, 3.0, 3.15)]}
    assert set(kicad.FOOTPRINT_RULES) == {"uno:GCT_USB4080"}            # the one exception, and it names its pads
    assert "Pad_Number == 'SH'" in kicad.FOOTPRINT_RULES["uno:GCT_USB4080"]


# ---- twelve cameras ----

def test_twelve_camera_card(design):
    g12 = design["boards"][4]
    nets = g12.nets()
    assert g12.cameras == 12
    assert sum(1 for n in nets if re.fullmatch(r"GMSL\d+_COAX", n)) == 12            # twelve coax inputs
    assert sum(1 for p in g12.parts if p.key == "UFL") == 12
    assert len({addr for addr, _ in g12.i2c.values()}) == len(g12.i2c) == 7           # seven devices, seven addresses
    for k in range(3):                                                                # one 2-lane port per chip
        assert {f"CSI{k}_CLK_P", f"CSI{k}_D0_P", f"CSI{k}_D1_P"} <= set(nets)
    assert g12.j2_load["+5V"] * 1.25 <= 4 * 0.3                                       # inside J2's four 5 V pins
    # camera power crosses both mezzanines: 12 cameras at the protector's 294 mA worst case is 3.53 A,
    # and a DF40 contact carries 0.3 A, so 16 contacts with the project's 25% margin plus four returns
    assert g12.j2_load["VCAM"] == pytest.approx(3.53)
    assert capture.LOAD_VCAM_A * 1.25 <= capture.CONNECTORS["J1"][1].count("VCAM") * 0.3
    assert capture.CONNECTORS["J1"][1].count("VCAM") == capture.CONNECTORS["J2"][1].count("VCAM") == 16


def test_camera_power_arrives_inside_the_connector(design):
    """VCAM reaches every adapter card on J2's own pins, so no card needs a supply lead or the case an
    opening for one. The HDMI card's switches top out at 6.5 V, so it makes its own 5 V from 12 V."""
    hdmi, gmsl, gmsl12 = design["boards"][1], design["boards"][2], design["boards"][4]
    for card in (hdmi, gmsl, gmsl12):
        assert card.vcam == 12.0                       # one rail for every card: the compute board sets it
        nets = card.nets()
        plug = [net for ref, net in nets.get("VCAM", []) if ref == "P1"]
        assert plug                                   # VCAM on the plug itself
        assert all(p.key != "PAD2" for p in card.parts)   # no solder pad for a supply lead
        assert "VCAM" in card.j2_load
    hdmi_sw = [p for p in hdmi.parts if p.key == "SW5V"]
    assert hdmi_sw and all(p.pins["6"] == "+5V_CAM" for p in hdmi_sw)
    assert any(p.key == "BUCK12" and p.pins["3"] == "VCAM" for p in hdmi.parts)


def test_driver_camera_count_must_match(monkeypatch):
    b = capture.build()
    assert new_errors(lambda: gen.check_driver(b)) == []
    card = adapters.gmsl12

    def sixteen():
        c = card()
        c.cameras = 16
        return c
    monkeypatch.setattr(adapters, "gmsl12", sixteen)
    assert any("UNO_NUM_CAMERAS" in e for e in new_errors(lambda: gen.check_driver(b)))


def test_fpga_constants_come_from_the_driver_header(tmp_path, monkeypatch):
    header = open(os.path.join(model.ROOT, "src", "include", "uno_capture.h")).read()
    vh = open(os.path.join(model.ROOT, "rtl", "uno_regs.vh")).read()
    defines = dict(re.findall(r"#define\s+UNO_(\w+)\s+(0x[0-9a-fA-F]+|\d+)\b", header))
    params = dict(re.findall(r"localparam \[31:0\] (\w+) = 32'h([0-9a-f]+);", vh))
    assert len(defines) > 40
    for name, value in defines.items():
        assert int(params[name], 16) == int(value, 0), name


def test_frame_ring_hands_out_views_not_copies():
    sys.path.insert(0, os.path.join(model.ROOT, "examples"))
    from frame_ring import FrameRing
    ring = FrameRing((2, 4, 4), slots=3)
    try:
        ring.slot()[:] = 7
        first = ring.publish()
        reader = FrameRing((2, 4, 4), slots=3, name=ring.name)          # a second reader, as another process would open it
        view = reader.view(first)
        assert np.shares_memory(view, reader.frames) and float(view.max()) == 7.0
        ring.view(first)[0, 0, 0] = 9                                    # same bytes, not a copy
        assert float(view[0, 0, 0]) == 9.0
        del view
        reader.close()
    finally:
        ring.close(unlink=True)


# ---- cameras go straight to the processor ----

def test_camera_ports_bypass_the_fpga(design):
    cap = design["boards"][0]
    nets = cap.nets()
    for port in range(4):
        for lane in ("CLK", "D0", "D1"):
            for s in "PN":
                assert sorted(ref for ref, _ in nets[f"CSI{port}_{lane}_{s}"]) == ["J1", "J2"]
    j1 = capture.CONNECTORS["J1"][1]
    assert not any(n.startswith("PCIE") for n in j1) and not any(n.startswith("PCIE") for n in nets)   # no PCIe left
    assert j1.count("+5V") == 8
    for net in ("SPI_SCLK", "SPI_MOSI", "SPI_MISO", "SPI_CS_N", "HOST_IRQ_N"):                # the sensor link
        assert {"J1", "U1"} <= {ref for ref, _ in nets[net]}


@pytest.mark.parametrize("card", [adapters.gmsl, adapters.gmsl12])
def test_gmsl_cards_use_only_direct_camera_ports(card):
    nets = card().nets()
    used = {n[:4] for n in nets if n.startswith("CSI") and any(ref != "P1" for ref, _ in nets[n])}
    assert used and used <= {"CSI0", "CSI1", "CSI2", "CSI3"}


def test_driver_and_fpga_agree_on_the_spi_protocol():
    header = open(os.path.join(model.ROOT, "src", "include", "uno_capture.h")).read()
    driver = open(os.path.join(model.ROOT, "src", "kernel", "uno_capture.c")).read()
    spi = open(os.path.join(model.ROOT, "rtl", "uno_spi.v")).read()
    assert "UNO_SPI_WRITE		0x80" in header and "UNO_SPI_EVENTS		0x40" in header
    assert "spi_driver" in driver and "pci" not in driver.lower()
    assert "UNO_SPI_EVENTS" in driver and "UNO_REG_EVT_LEVEL" in driver
    assert "cmd[7]" in spi and "cmd[6]" in spi                     # the two command bits the header defines


# ---- functions refuse bad input ----

def test_cooling_model_rejects_impossible_fins():
    with pytest.raises(ValueError):
        lid(fin_t=1.6, pitch=1.6)                   # no gap between fins
    with pytest.raises(ValueError):
        lid(fan="no-such-fan")
    with pytest.raises(ValueError):
        lid(plenum=0)


def test_frame_ring_guards_its_frames():
    sys.path.insert(0, os.path.join(model.ROOT, "examples"))
    from frame_ring import FrameRing
    with pytest.raises(ValueError):
        FrameRing((0, 4), slots=2)
    with FrameRing((2, 2), slots=2) as ring:
        for value in range(4):
            ring.slot()[:] = value
            ring.publish()
        assert float(ring.view(3).max()) == 3.0
        with pytest.raises(IndexError):
            ring.view(0)                            # overwritten two frames ago
        with pytest.raises(IndexError):
            ring.view(-1)
    ring.close()                                    # closing twice is harmless
    with pytest.raises(ValueError):
        ring.view(3)


def test_driver_checks_what_comes_off_the_wire():
    header = open(os.path.join(model.ROOT, "src", "include", "uno_capture.h")).read()
    driver = open(os.path.join(model.ROOT, "src", "kernel", "uno_capture.c")).read()
    top = open(os.path.join(model.ROOT, "rtl", "uno_top.v")).read()
    # one queue size, and it now comes from the generated register header instead of a second literal
    assert re.search(r"parameter\s+FIFO_DEPTH\s*=\s*EVT_QUEUE", top)
    assert re.search(r"#define\s+UNO_EVT_QUEUE\s+256", header)
    assert "level > UNO_EVT_QUEUE" in driver and "ev->source > UNO_SRC_FRAME" in driver and "bursts--" in driver


def test_driver_lifecycle_and_contracts():
    """Bugs found by review that the compiler cannot catch: a reader left asleep on freed memory,
    a level-low interrupt re-entered for ever, and a write() that claims more than the logic sends."""
    src = os.path.join(model.ROOT, "src")
    driver = open(os.path.join(src, "kernel", "uno_capture.c")).read()
    header = open(os.path.join(src, "include", "uno_capture.h")).read()
    core = open(os.path.join(model.ROOT, "rtl", "uno_core.v")).read()

    # teardown: wake a blocked reader, and let an open file keep the structure and queue alive
    assert "WRITE_ONCE(uno->gone, true)" in driver and "wake_up_interruptible_all(&uno->wq)" in driver
    assert "kref_get(&uno->ref)" in driver and "kref_put(&uno->ref, uno_free)" in driver
    release = driver[driver.index("static int uno_release"):]
    assert "uno_put(uno)" in release[:release.index("\n}\n")]
    free = driver[driver.index("static void uno_free"):driver.index("static void uno_put")]
    assert "kfifo_free(&uno->queue)" in free and "kfree(uno)" in free
    assert "devm_kzalloc(dev, sizeof(*uno)" not in driver      # devres must not free it under a reader
    # devres runs last-in first-out: the device's reference must be added before the interrupt is
    # requested, so the interrupt is freed before the structure can be
    probe = driver[driver.index("static int uno_probe"):driver.index("static void uno_teardown")]
    assert probe.index("devm_add_action_or_reset(dev, uno_put, uno)") < probe.index("devm_request_threaded_irq")
    teardown = driver[driver.index("static void uno_teardown"):driver.index("UNO_SPI_REMOVE(uno_remove)")]
    assert teardown.index("cancel_work_sync(&uno->fault_work)") < teardown.index("i2c_del_adapter")
    assert teardown.index("disable_irq(spi->irq)") < teardown.index("i2c_del_adapter")
    # a level-low IRQ with nothing to clear must not spin: bounded, then masked
    assert "disable_irq_nosync(irq)" in driver and "spurious" in driver
    # write() sends a UART record and nothing else: what the logic cannot send is refused, not
    # dropped, and a record still in the FPGA when the wait ends is an error, not a success
    write = driver[driver.index("static int uno_tx("):driver.index("static __poll_t uno_poll")]
    assert "-EOPNOTSUPP" in write and "-ETIMEDOUT" in write and "tx_lock" in write
    assert "ev.source != UNO_SRC_UART" in write and "uno_uart_tx" in core and "rs485_de" in core
    # a CAN frame nobody acknowledged is an error to the caller, and the logic can send one at all
    assert "-ECOMM" in driver and "UNO_TX_FAILED" in driver and "uno_can_tx" in core
    # a channel that only listens drives nothing: the pin is forced recessive, whatever else wants it
    assert "can_listen[g] ? 1'b1" in core
    assert "EPOLLOUT" in driver
    # a record's channel must be inside its source's documented range
    assert "uno_channel_ok(ev->source, ev->channel)" in driver
    # the frame-sync register is reachable, so the feature the header documents can happen
    assert "fsync_period_ns" in driver and "UNO_REG_FSYNC_PERIOD" in driver
    # regmap results in the deserializer setup are not discarded
    gmsl = open(os.path.join(src, "gmsl", "uno_max96724.c")).read()
    setup = gmsl[gmsl.index("static int max96724_map"):gmsl.index("static int max96724_s_stream")]
    writes = re.findall(r"^\t+regmap_(?:write|update_bits)\(", setup, re.M)
    unguarded = [w for w in writes if "REG_PWR1" not in w]
    assert len(re.findall(r"if \(ret\)\n\t+return ret;", setup)) >= 10, unguarded
    # the time base is the board's 25 MHz crystal, stated in both directions
    assert "25_000_000" in core and "SPI_MAX_HZ = 32'h004c4b40" in open(
        os.path.join(model.ROOT, "rtl", "uno_regs.vh")).read()
    assert "sampled SCLK with its 25 MHz clock" in header or "25 MHz clock" in header


def test_rtl_timing_comes_from_the_board_clock():
    """The capture board's only oscillator is a 25 MHz TCXO: no 100 MHz clock exists anywhere on it, and
    no PLL is instantiated, so the time counter and UART divisor must derive from 25 MHz."""
    core = open(os.path.join(model.ROOT, "rtl", "uno_core.v")).read()
    top = open(os.path.join(model.ROOT, "rtl", "uno_top.v")).read()
    rows = {r[4]: r for r in capture.fpga_rows()}
    assert "25 MHz" in rows["CLK25_TCXO"][6] and rows["CLK25_TCXO"][0] == "P17"     # MRCC input, bank 14
    assert not re.search(r"EHXPLL|CLKDIV|PLL_", core + top, re.IGNORECASE)     # nothing doubles it
    assert re.search(r"parameter\s+CLK_HZ\s*=\s*25_000_000", top)
    assert "25_000_000" in core and "NS_PER_TICK" in core and "CLKS_PER_BIT" in core
    assert "1_000_000_000 / CLK_HZ" in core                  # derived, not a hand-written 10 or 868
    # the driver's ceiling must match what the slave can sample at 25 MHz
    hdr = open(os.path.join(model.ROOT, "src", "include", "uno_capture.h")).read()
    max_hz = int(re.search(r"#define\s+UNO_SPI_MAX_HZ\s+(\d+)", hdr).group(1))
    assert max_hz <= 25_000_000 // 5, max_hz


def test_xdc_binds_only_ports_the_rtl_has():
    """The constraint file used to name board nets (uart0_rxd) that are not ports of uno_top, so no
    location would bind. Every get_ports name must be a port the logic declares, and every pin it
    places must be a user I/O ball of the pin plan."""
    top = open(os.path.join(model.ROOT, "rtl", "uno_top.v")).read()
    ports = set(re.findall(r"\b(?:input|output|inout)\s+wire\s+(?:\[[^\]]+\]\s+)?(\w+)", top))
    xdc = open(os.path.join(model.ROOT, "capture-board", "uno_capture.xdc")).read()
    named = set(re.findall(r"\[get_ports\s+\{(\w+)\}\]", xdc))
    assert named and named <= ports, sorted(named - ports)
    for net in ("uart0_rxd", "us0_echo", "gpio0"):
        assert net not in named
    pins = re.findall(r"set_property PACKAGE_PIN (\w+) \[get_ports", xdc)
    assert pins and set(pins) <= set(capture.ALLOC), sorted(set(pins) - set(capture.ALLOC))
    assert len(pins) == len(set(pins))
    for ball, std in re.findall(r"set_property PACKAGE_PIN (\w+) .*\nset_property IOSTANDARD (\w+)", xdc):
        assert capture.ALLOC[ball][1] == std, (ball, std)


def test_every_record_source_has_a_way_onto_the_wire():
    """An event source the FPGA has no pin for, or no register to start it, is a source that can
    never produce data. Every UNO_SRC_* the header documents must be produced by uno_core, and the
    inputs it needs (CAN, ultrasonic trigger, sensor SPI, the sensor I2C bus) must be ports of the
    top level so the .pdc can place them."""
    header = open(os.path.join(model.ROOT, "src", "include", "uno_capture.h")).read()
    core = open(os.path.join(model.ROOT, "rtl", "uno_core.v")).read()
    top = open(os.path.join(model.ROOT, "rtl", "uno_top.v")).read()
    sources = re.findall(r"#define\s+UNO_SRC_(\w+)\s+\d", header)
    assert sources == ["UART", "CAN", "ULTRASONIC", "IMU", "GPIO", "FRAME"]
    for source in sources:                      # the record builder names every one of them
        assert f"SRC_{source}" in core, source
    ports = set(re.findall(r"\b(?:input|output|inout)\s+wire\s+(?:\[[^\]]+\]\s+)?(\w+)", top))
    # the pins each source needs, and the register block that starts it
    for port in ("can_rxd", "can_txd", "us_trig", "us_echo", "imu0_sclk", "imu0_mosi", "imu0_miso",
                 "imu0_cs_n", "imu1_sclk_scl", "imu1_mosi_sda", "imu1_miso_rxd", "imu1_cs_txd",
                 "i2c2_scl", "i2c2_sda", "uart_rxd"):
        assert port in ports, port
    for reg in ("REG_US_PERIOD", "REG_US_MASK", "REG_US_WIDTH", "REG_CAN_MASK", "REG_CAN_TIMING", "REG_CAN_LISTEN",
                "REG_TX_HDR", "REG_TX_ID", "REG_TX_DATA", "REG_TX_GO", "REG_SENS_INT",
                "REG_IMU_CTRL", "REG_IMU_ADDR", "REG_IMU_RX", "REG_IMU_POLL"):
        assert f"#define UNO_{reg}" in header and reg in core, reg
    # and every one of those registers is reachable from user space, not just latched in the FPGA
    driver = open(os.path.join(model.ROOT, "src", "kernel", "uno_capture.c")).read()
    assert "DEVICE_ATTR_RO(sensor_int)" in driver          # levels of the interrupt lines: read only
    for attr in ("us_period_ns", "us_width_ns", "us_mask", "can_bit_hz", "can_mask", "can_listen", "led", "uart_baud",
                 "sensor_spi", "imu_poll_ns"):
        assert f"DEVICE_ATTR_RW({attr})" in driver, attr


def test_sensor_bus_reaches_the_sensors_it_names(design):
    """The magnetometer and barometer are wired to their own I2C bus, and the driver creates their
    devices there. Their addresses are the board's, so it is the board that has to agree."""
    b = design["boards"][0]
    driver = open(os.path.join(model.ROOT, "src", "kernel", "uno_capture.c")).read()
    header = open(os.path.join(model.ROOT, "src", "include", "uno_capture.h")).read()
    assert re.search(r"#define\s+UNO_NUM_I2C\s+3", header)
    nets = b.nets()
    assert {p for p, _ in nets["IMU0_AUX_SCL"]} >= {"U21", "U22"}    # both sensors on the bus
    mag = int(re.search(r"#define\s+UNO_ADDR_MAG\s+(0x[0-9a-f]+)", driver).group(1), 16)
    baro = int(re.search(r"#define\s+UNO_ADDR_BARO\s+(0x[0-9a-f]+)", driver).group(1), 16)
    assert (mag, baro) == (0x14, 0x47)
    assert 'I2C_BOARD_INFO("bmm350"' in driver and 'I2C_BOARD_INFO("bmp581"' in driver
    assert "uno_sensor_bus(uno, true)" in driver and "uno_sensor_bus(uno, false)" in driver


def _pair_board(tmp_path, blocker=None):
    """A two-layer board with one pair: P is 10 mm, N is 10 mm plus a 2 mm dog-leg."""
    import pcbnew
    board = pcbnew.BOARD()
    nets = {}
    for name in ("D_P", "D_N", "OTHER"):
        nets[name] = pcbnew.NETINFO_ITEM(board, name)
        board.Add(nets[name])

    def track(net, a, b):
        t = pcbnew.PCB_TRACK(board)
        t.SetStart(pcbnew.VECTOR2I(pcbnew.FromMM(a[0]), pcbnew.FromMM(a[1])))
        t.SetEnd(pcbnew.VECTOR2I(pcbnew.FromMM(b[0]), pcbnew.FromMM(b[1])))
        t.SetWidth(pcbnew.FromMM(0.1))
        t.SetLayer(pcbnew.F_Cu)
        t.SetNet(nets[net])
        board.Add(t)

    track("D_P", (10, 10), (20, 10))
    track("D_N", (10, 10.3), (20, 10.3))
    track("D_N", (20, 10.3), (20, 12.3))
    if blocker:
        track("OTHER", *blocker)
    return board


def test_pair_tuner_adds_exactly_the_missing_length(tmp_path):
    board = _pair_board(tmp_path)
    assert tune_pairs.skews(board) == {"D": 2_000_000}
    added = tune_pairs.add_detour(board, "D_P", 2_000_000, 90_000)
    assert abs(added - 2_000_000) < 1000
    assert tune_pairs.skews(board)["D"] < 2000                   # nanometres: rounding to the grid only
    # the teeth go away from the partner, which runs 0.3 mm below
    ys = [p.y for t in tune_pairs.net_tracks(board)["D_P"] for p in (t.GetStart(), t.GetEnd())]
    assert max(ys) == 10_000_000 and min(ys) < 10_000_000


def test_pair_tuner_leaves_a_terminated_coax_input_alone(tmp_path):
    """SIOn_P / SIOn_N on a GMSL2 coax input are not a pair: N is a stub to its 50 ohm termination.
    A board that has the termination net <base>_T must not have that name pair measured or tuned."""
    import pcbnew
    board = _pair_board(tmp_path)
    assert "D" in tune_pairs.skews(board)
    board.Add(pcbnew.NETINFO_ITEM(board, "D_T"))
    assert tune_pairs.single_ended(board, "D") and tune_pairs.skews(board) == {}


def test_jumper_search_refuses_every_way_a_via_or_track_can_be_wrong():
    """The jumper that closes a boxed-in net is searched, not stored, and each candidate must clear
    other nets on every layer, stay out of pads, keep a drill's width from other vias and stay on
    the board. Each rule is shown to refuse."""
    edges = (0.0, 0.0, 20.0, 20.0)
    empty = ({}, [], [])
    assert route.via_fits((10, 10), empty, edges)
    assert not route.via_fits((0.3, 10), empty, edges)                      # off the edge of the board
    pad = ("r", (10.0, 10.0, 1.0, 1.0, 1.0, 0.0))
    assert not route.via_fits((10, 10), ({}, [pad], []), edges)             # via in a pad, even its own net's
    assert not route.via_fits((10.7, 10), ({}, [pad], []), edges)           # and not hard against one
    assert route.via_fits((11.0, 10), ({}, [pad], []), edges)
    assert not route.via_fits((10.3, 10), ({}, [], [(10.0, 10.0)]), edges)  # drills too close
    inner = {2: [("s", (0.0, 10.0), (20.0, 10.0), 0.1)]}                    # another net on an inner layer
    assert not route.via_fits((10, 10.2), (inner, [], []), edges)           # a via is on every layer
    assert route.via_fits((10, 10.5), (inner, [], []), edges)
    assert not route.track_fits((10, 9), (10, 11), 2, (inner, [], []))      # crossing it on its layer
    assert route.track_fits((10, 9), (10, 11), 0, (inner, [], []))          # but not on another
    assert not route.track_fits((0, 10.15), (20, 10.15), 2, (inner, [], []))   # running too close beside it
    assert route.JUMPERS and all(isinstance(v, dict) for v in route.JUMPERS.values())


def test_via_search_models_a_round_land_as_a_circle():
    """The FPGA's lands are 0.30 mm circles on a 0.50 mm pitch, and the only room for a fanout via is
    the diagonal gap between four of them. Modelled as the square around each circle the gap reads
    0.06 mm smaller and no via fits; the model has to keep the circle."""
    import math
    import pcbnew
    board = pcbnew.BOARD()
    fp = pcbnew.FOOTPRINT(board)
    for name, x, y in (("1", 0.0, 0.0), ("2", 0.5, 0.0), ("3", 0.0, 0.5), ("4", 0.5, 0.5)):
        pad = pcbnew.PAD(fp)
        pad.SetNumber(name)
        pad.SetShape(pcbnew.PAD_SHAPE_CIRCLE)
        pad.SetSize(pcbnew.VECTOR2I(pcbnew.FromMM(0.3), pcbnew.FromMM(0.3)))
        pad.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(x), pcbnew.FromMM(y)))
        layers = pcbnew.LSET()
        layers.AddLayer(pcbnew.F_Cu)
        pad.SetLayerSet(layers)
        fp.Add(pad)
    board.Add(fp)
    box = (-0.5, -0.5, 1.0, 1.0)
    _, pads, _ = route._copper(board, "SIG", box)
    assert all(isinstance(s, tuple) and s[0] == "c" for s in pads)           # circles, not rects
    centre = (0.25, 0.25)
    # each land's edge is 0.2036 mm from the four-land centre; as a square it would read 0.1436
    assert min(route._dist(s, centre) for s in pads) == pytest.approx(math.hypot(0.25, 0.25) - 0.15)
    assert min(route._dist(s, centre) for s in pads) > 0.25 - 0.15           # the square would be smaller
    rules = route.Rules(0.075, 0.09, 0.20, 0.10, 0.40)
    assert min(route._dist(s, centre) for s in pads) >= rules.via_d / 2 + rules.clear   # the gap fits


def test_search_models_a_custom_pad_by_its_outline_not_its_anchor():
    """A custom pad's size is the size of its anchor. J3's mounting pads on the capture board are
    2.1 x 1.95 mm of copper round a 1 mm anchor: modelled as the anchor, the path search laid
    CAN1_RXD across the pad and the rule check threw every such path out."""
    import pcbnew
    board = pcbnew.BOARD()
    fp = pcbnew.FOOTPRINT(board)
    pad = pcbnew.PAD(fp)
    pad.SetNumber("MP")
    pad.SetShape(pcbnew.PAD_SHAPE_CUSTOM)
    pad.SetAnchorPadShape(pcbnew.F_Cu, pcbnew.PAD_SHAPE_RECT)
    pad.SetSize(pcbnew.VECTOR2I(pcbnew.FromMM(1.0), pcbnew.FromMM(1.0)))
    outline = [pcbnew.VECTOR2I(pcbnew.FromMM(x), pcbnew.FromMM(y))
               for x, y in ((-1.0, -1.0), (1.1, -1.0), (1.1, 0.9), (-1.0, 0.9))]
    pad.AddPrimitivePoly(pcbnew.F_Cu, outline, 0, True)
    pad.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(5.0), pcbnew.FromMM(5.0)))
    layers = pcbnew.LSET()
    layers.AddLayer(pcbnew.F_Cu)
    pad.SetLayerSet(layers)
    fp.Add(pad)
    board.Add(fp)
    shape = route._pad_shape(pad)
    assert route._dist(shape, (6.0, 5.0)) == 0.0                 # on the copper, 0.5 mm outside the anchor
    assert route._dist(shape, (6.3, 5.0)) == pytest.approx(0.2)  # the outline ends at x = 6.1
    assert route._dist(shape, (5.0, 3.8)) == pytest.approx(0.2)  # and at y = 4.0
    rules = route.Rules(0.075, 0.09, 0.25, 0.10, 0.40, 0.125)
    copper = route._copper(board, "SIG", (3.0, 3.0, 8.0, 8.0), rules)
    assert not route.track_fits((6.0, 3.0), (6.0, 7.0), pcbnew.F_Cu, copper, rules)
    assert route.track_fits((6.3, 3.0), (6.3, 7.0), pcbnew.F_Cu, copper, rules)


def test_a_stub_keeps_the_pad_to_track_rule_on_the_hdi_boards(design):
    """The boards whose .kicad_dru adds a 0.09 mm pad-to-track rule need the search's own stubs and
    fanout vias to keep it too: on the capture board six locked stubs the search had placed lay 0.080
    to 0.085 mm from a pad (28 Dec). Track to track stays at the netclass clearance."""
    import pcbnew
    pad = ("r", (10.0, 5.0, 0.3, 0.3, 1.0, 0.0))          # a foreign pad, y from 4.85 to 5.15
    track = {pcbnew.F_Cu: [pad]}
    hdi = route.Rules(0.075, 0.09, 0.25, 0.15, 0.40, 0.125, route.PAD_TRACK_CLEAR)
    # track centre 0.13 mm below the pad edge, track half-width 0.045: 0.085 mm of copper gap
    assert not route.track_fits((8.0, 4.72), (12.0, 4.72), pcbnew.F_Cu, (track, [], []), hdi)
    assert route.track_fits((8.0, 4.705), (12.0, 4.705), pcbnew.F_Cu, (track, [], []), hdi)     # 0.10 mm
    assert route.track_fits((8.0, 4.72), (12.0, 4.72), pcbnew.F_Cu, (track, [], []), hdi._replace(pad_clear=0.0))
    # a foreign track, half-width 0.045, at y = 5.0: 0.08 mm gap fits, 0.06 mm does not
    near = {pcbnew.F_Cu: [("s", (8.0, 5.0), (12.0, 5.0), 0.045)]}
    assert route.track_fits((8.0, 4.83), (12.0, 4.83), pcbnew.F_Cu, (near, [], []), hdi)
    assert not route.track_fits((8.0, 4.85), (12.0, 4.85), pcbnew.F_Cu, (near, [], []), hdi)
    for name, expected in (("capture-board/kicad/uno_capture.kicad_pcb", 0.09),
                           ("compute-board/kicad/uno_compute.kicad_pcb", 0.0)):
        assert route.rules_for(pcbnew.LoadBoard(os.path.join(design["root"], name))).pad_clear == expected


def test_via_search_keeps_the_drill_from_other_copper():
    """A via whose copper clears a neighbouring track can still put its drill too close to it: the
    board's hole-clearance rule is measured from the drill, not the pad. A stitch that broke it was
    made on the 12-camera card before the search checked it."""
    edges = (0.0, 0.0, 20.0, 20.0)
    via = route.Rules(0.09, 0.09, 0.30, 0.20, 0.50, 0.20)      # 0.30 mm via, 0.20 mm drill
    track = {0: [("s", (0.0, 10.0), (20.0, 10.0), 0.05)]}      # another net's track, edge 0.05 wide
    # copper edge to the track: 0.15 + 0.09 = 0.24 needed; drill edge: 0.10 + 0.20 = 0.30 needed
    assert not route.via_fits((10, 10.30), (track, [], []), edges, via)     # copper clears, the drill does not
    assert route.via_fits((10, 10.30), (track, [], []), edges, via._replace(hole_clear=0.0))
    assert route.via_fits((10, 10.36), (track, [], []), edges, via)


def test_the_rules_are_the_capability_the_boards_are_ordered_at():
    """The 8- and 10-layer boards are drawn to 嘉立创's published capability (jlc.com, 29 Nov 2026):
    0.09 mm track and space, a 0.25 mm land on a 0.15 mm drill as the floor, the default via 0.28 mm
    so the autorouter's own spacing keeps 0.2 mm between drills, and no through drill under 0.15 mm.
    The capture board and the module frame keep 0.075 mm track (HDI); their blind vias and their
    through drills are 0.15 mm."""
    for board in ("uno_adp_gmsl12", "uno_adp_hdmi", "uno_compute"):
        track, clearance, via, drill, hole = kicad.rules(board, 8)
        assert (track, clearance) == (0.09, 0.09) and via >= 0.28 and drill == 0.15
    assert kicad.rules("uno_capture", 10)[0] == 0.075 and kicad.via_min("uno_capture", 10) == 0.25
    assert kicad.rules("uno_som", 8)[0] == 0.075 and kicad.rules("uno_adp_gmsl", 6)[1] == 0.09
    # the 6-layer GMSL card keeps the 4-layer card's 0.45 mm via on a 0.2 mm drill (handoff, 31 Dec 2026)
    assert kicad.rules("uno_adp_gmsl", 6)[2:] == (0.45, 0.2, 0.2) and kicad.via_min("uno_adp_gmsl", 6) == 0.30
    assert kicad.HOLE_TO_HOLE == 0.2 and kicad.ERRORS == ("hole_to_hole", "isolated_copper")
    # every through via the autorouter lays gets a drill 嘉立创 can make, whatever the board's profile
    pro = json.load(open(os.path.join(model.ROOT, "capture-board", "kicad", "uno_capture.kicad_pro")))
    assert pro["net_settings"]["classes"][0]["via_drill"] >= kicad.THROUGH_DRILL >= 0.15


def test_the_release_cpl_has_jlcs_columns(tmp_path):
    """The position file 嘉立创's SMT service takes: Designator, Mid X, Mid Y, Layer, Rotation, from
    the board's own lower-left origin as the gerbers are drawn from it."""
    path = str(tmp_path / "pos.csv")
    with open(path, "w") as f:
        f.write("Ref,Val,Package,PosX,PosY,Rot,Side\nC4,x,C_0201,19.7,10.6,0,bottom\n")
    kicad._jlc_cpl(path)
    rows = list(csv.DictReader(open(path)))
    assert rows == [{"Designator": "C4", "Mid X": "19.7", "Mid Y": "10.6", "Layer": "Bottom", "Rotation": "0"}]


def test_the_jlc_cpl_keeps_only_the_parts_on_the_order(tmp_path):
    """A fiducial or a bare test pad has no BOM line: a placement row for it is a part 嘉立创 cannot
    find. The source position file is left as KiCad wrote it."""
    pos, out = str(tmp_path / "x_pos.csv"), str(tmp_path / "x_JLC_CPL.csv")
    with open(pos, "w") as f:
        f.write("Ref,Val,Package,PosX,PosY,Rot,Side\nC4,x,C_0201,19.7,10.6,90,top\nFID1,f,Fiducial,1,1,0,top\n"
                "TP1,t,TestPoint,2,2,0,bottom\n")
    before = open(pos).read()
    kicad.jlc_cpl(pos, out, {"C4"})
    assert list(csv.DictReader(open(out))) == [
        {"Designator": "C4", "Mid X": "19.7", "Mid Y": "10.6", "Layer": "Top", "Rotation": "90"}]
    assert open(pos).read() == before


def test_every_fitted_line_has_its_jlc_part_and_the_order_files_agree(design):
    """tools/lcsc.csv names what 嘉立创 places for every fitted line: a 立创 part number, or 'consign'
    for the parts it does not stock. The SMT BOM carries each fitted designator once, and never a
    copper-only pad or a line not fitted."""
    import lcsc
    table = lcsc.load()
    for part, r in table.items():
        assert r["supply"] in ("stock", "consign"), part
        assert r["supply"] == "consign" or re.fullmatch(r"C\d+", r["lcsc"]), part
        assert r["supply"] == "consign" or r["library"] in ("Basic", "Extended"), part
        assert r["supply"] != "consign" or r["note"], part           # a consigned line says where it comes from
    assert lcsc.state(dict(supply="stock", stock=9), 2) == "short"            # 9 on the shelf, 10 needed
    assert lcsc.state(dict(supply="stock", stock=20), 4) == "thin" and lcsc.state(dict(supply="stock", stock=4000), 4) == "stock"
    assert lcsc.state(dict(supply="consign", stock=None), 1) == "consign"
    for b in design["boards"]:
        lines = gen.bom_lines(b)
        fitted = {ref for r in lines if not r["dnp"] and r["cls"] != "copper" for ref in r["refs"]}
        rows = gen.jlc_bom_rows(b)
        on_order = [ref for r in rows for ref in r[1].split(",")]
        assert sorted(on_order) == sorted(fitted), b.slug
        for r in lines:
            if r["cls"] != "copper":
                assert r["part"] in table, (b.slug, r["part"])
        for comment, refs, footprint, code in rows:
            assert comment and footprint and (code == "" or re.fullmatch(r"C\d+", code)), (b.slug, refs)


def test_each_board_names_its_autorouter_and_the_launch_guard_checks_for_it(tmp_path, monkeypatch):
    """Freerouting 1.9.0, in its container, routed every released board and is the default for all of
    them; 2.6.0 runs as a program of this machine and is chosen for a board by ROUTE_ROUTER. Before a
    route starts the guard looks for the binary or for the jar and the image, whichever the board needs."""
    monkeypatch.delenv("ROUTE_ROUTER", raising=False)
    assert {route.router_for(slug) for slug in route.BOARDS} == {"1.9.0"}
    monkeypatch.setenv("ROUTE_ROUTER", "2.6.0")
    assert route.router_for("uno_capture") == "2.6.0"
    monkeypatch.setenv("ROUTE_ROUTER", "1.9.0")
    assert route.router_for("uno_capture") == "1.9.0"
    monkeypatch.setenv("ROUTE_ROUTER", "3.0")
    with pytest.raises(SystemExit):
        route.router_for("uno_capture")
    monkeypatch.setattr(route, "CLI", str(tmp_path / "none"))
    assert "FREEROUTING_CLI" in route.router_missing("2.6.0")
    monkeypatch.setattr(route, "CLI", sys.executable)
    assert route.router_missing("2.6.0") is None
    monkeypatch.setattr(route, "JAR", str(tmp_path / "none.jar"))
    assert "FREEROUTING_JAR" in route.router_missing("1.9.0")
    monkeypatch.setattr(route, "JAR", __file__)
    monkeypatch.setattr(route.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1))
    assert "uno-route" in route.router_missing("1.9.0")
    # the settings 2.6.0 runs with: no optimisation stage, no window, nothing sent out
    assert {"--router.optimizer.enabled=false", "--gui.enabled=false",
            "--usage_and_diagnostic_data.disable_analytics=true"} <= set(route.CLI_FLAGS)
    assert "-Dhttps.proxyHost=127.0.0.1" in route.CLI_OFFLINE and "-Dhttps.proxyPort=9" in route.CLI_OFFLINE


def test_tracks_the_router_drew_under_the_minimum_width_are_taken_out(design):
    """Freerouting 2.6.0's neck-down: 0.054 mm stubs where the board's minimum is 0.075. They go, and
    the path search lays the connection again."""
    import pcbnew
    board = pcbnew.LoadBoard(os.path.join(design["root"], "capture-board", "kicad", "uno_capture.kicad_pcb"))
    least = board.GetDesignSettings().m_TrackMinWidth
    assert least == pcbnew.FromMM(0.075)
    for width, net in ((0.054, "US9_TRIG"), (0.075, "US8_TRIG"), (0.09, "US7_TRIG")):
        track = pcbnew.PCB_TRACK(board)
        track.SetStart(pcbnew.VECTOR2I(pcbnew.FromMM(110), pcbnew.FromMM(110)))
        track.SetEnd(pcbnew.VECTOR2I(pcbnew.FromMM(111), pcbnew.FromMM(110)))
        track.SetWidth(pcbnew.FromMM(width))
        track.SetNet(board.FindNet(net))
        board.Add(track)
    assert route.drop_necks(board) == ["US9_TRIG"]
    assert sorted(t.GetWidth() for t in board.GetTracks()) == [least, pcbnew.FromMM(0.09)]


def test_the_native_router_is_stopped_when_idle_or_late(monkeypatch):
    """run_router with no container name watches a process of this machine: one that does nothing for
    STALL_S is killed as stalled, one that works past its time limit is killed with return code 124
    (2.6.0 has no time limit of its own), and one that finishes is left alone."""
    monkeypatch.setattr(route, "STALL_POLL", 0.2)
    monkeypatch.setattr(route, "STALL_S", 0.4)
    log, stalled = route.run_router(["sleep", "30"], None, 60)
    assert stalled and log.returncode != 0
    monkeypatch.setattr(route, "STALL_S", 60)
    busy = [sys.executable, "-c", "while True: pass"]
    log, stalled = route.run_router(busy, None, 0.3)
    assert not stalled and log.returncode == 124
    log, stalled = route.run_router([sys.executable, "-c", "print('done')"], None, 60)
    assert not stalled and log.returncode == 0 and log.stdout == "done\n"


def test_a_finish_run_keeps_the_router_version_in_the_status_row(tmp_path, monkeypatch):
    monkeypatch.setattr(route, "ROOT", str(tmp_path))
    route.save([dict(board="uno_capture", routed="partly", unrouted=3, tracks=1, vias=1, violations="none", router="2.6.0")])
    route.save([dict(board="uno_capture", routed="yes", unrouted=0, tracks=2, vias=1, violations="none")])
    assert (tmp_path / "routed" / "status.csv").read_text().splitlines() == [
        "board,routed,unrouted,tracks,vias,violations,router", "uno_capture,yes,0,2,1,none,2.6.0"]


@pytest.mark.parametrize("outcome", ["no session written", "session import failed", "raise"])
def test_failed_router_run_keeps_the_previous_board(tmp_path, monkeypatch, outcome):
    """Freerouting saves only at the end, so a run that times out leaves nothing. On 22 Nov such a
    run overwrote the capture board's 92-open copy with an unrouted one; the previous files must
    come back, and so must their row in routed/status.csv."""
    monkeypatch.setattr(route, "ROOT", str(tmp_path))
    routed = tmp_path / "routed"
    routed.mkdir()
    for ext in route.KEPT:
        (routed / ("uno_capture" + ext)).write_text("good" + ext)
    old = "uno_capture,partly,92,5152,863,none"
    (routed / "status.csv").write_text("board,routed,unrouted,tracks,vias,violations\n" + old + "\n")

    def fake(slug, minutes):
        (routed / (slug + ".kicad_pcb")).write_text("unrouted")    # what the failed run left
        (routed / (slug + "_top.png")).write_text("unrouted")
        if outcome == "raise":
            raise RuntimeError("router crashed")
        return dict(board=slug, routed=outcome, unrouted="", tracks=0, vias=0, violations="")

    monkeypatch.setattr(route, "_route", fake)
    monkeypatch.setattr(route, "JAR", __file__)
    monkeypatch.setattr(route, "CLI", sys.executable)             # the capture board's router is a binary, not an image
    monkeypatch.setattr(route.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0))
    monkeypatch.setattr(sys, "argv", ["route.py", "uno_capture"])
    with pytest.raises((SystemExit, RuntimeError)):
        route.main()
    for ext in route.KEPT:
        assert (routed / ("uno_capture" + ext)).read_text() == "good" + ext, ext
    assert old in (routed / "status.csv").read_text()


def test_fanout_puts_a_via_in_the_gap_beside_an_interior_ball():
    """The fanout step is what makes a fine-pitch array routable at all: every interior ball of a
    0.5 mm array gets a via in the diagonal gap beside it before the router runs."""
    import math
    import pcbnew
    board = pcbnew.BOARD()
    for a, b in (((0, 0), (20, 0)), ((20, 0), (20, 20)), ((20, 20), (0, 20)), ((0, 20), (0, 0))):
        edge = pcbnew.PCB_SHAPE(board)                    # the search keeps vias off the board's edge
        edge.SetShape(pcbnew.SHAPE_T_SEGMENT)
        edge.SetStart(pcbnew.VECTOR2I(pcbnew.FromMM(a[0]), pcbnew.FromMM(a[1])))
        edge.SetEnd(pcbnew.VECTOR2I(pcbnew.FromMM(b[0]), pcbnew.FromMM(b[1])))
        edge.SetLayer(pcbnew.Edge_Cuts)
        board.Add(edge)
    net = pcbnew.NETINFO_ITEM(board, "SIG")
    board.Add(net)
    fp = pcbnew.FOOTPRINT(board)
    fp.SetReference("U1")
    for r in "ABCD":                                  # 4 x 4: the step only looks at arrays of 16 or more
        for c in "1234":
            pad = pcbnew.PAD(fp)
            pad.SetNumber(r + c)
            pad.SetShape(pcbnew.PAD_SHAPE_CIRCLE)
            pad.SetSize(pcbnew.VECTOR2I(pcbnew.FromMM(0.3), pcbnew.FromMM(0.3)))
            pad.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(10 + int(c) * 0.5), pcbnew.FromMM(10 + "ABCD".index(r) * 0.5)))
            layers = pcbnew.LSET()
            layers.AddLayer(pcbnew.F_Cu)
            pad.SetLayerSet(layers)
            pad.SetNet(net)
            fp.Add(pad)
    board.Add(fp)
    rules = route.Rules(0.075, 0.09, 0.20, 0.10, 0.40)
    added = route.fanout(board, rules)
    assert len(added) == 4                                   # the 2 x 2 interior balls; the ring escapes outward
    vias = [t for t in board.GetTracks() if t.Type() == pcbnew.PCB_VIA_T]
    assert len(vias) == 4 and all(v.GetDrillValue() == pcbnew.FromMM(0.10) for v in vias)
    # every via sits a quarter pitch from its own ball, in a diagonal gap
    pads = {p.GetNumber(): p.GetPosition() for p in fp.Pads() if p.GetNumber()}
    for v in vias:
        d = min(abs(math.hypot((v.GetPosition().x - q.x) / 1e6, (v.GetPosition().y - q.y) / 1e6)
                    - math.hypot(0.25, 0.25)) for q in pads.values())
        assert d <= 0.01
    tracks = [t for t in board.GetTracks() if t.Type() == pcbnew.PCB_TRACE_T]
    assert len(tracks) == 4 and all(t.GetNetname() == "SIG" for t in tracks)


def test_pair_tuner_keeps_clear_of_other_copper(tmp_path):
    # a foreign track 0.25 mm above the short side and the partner 0.3 mm below: at a 0.1 mm clearance
    # no tooth of any height fits on either side
    board = _pair_board(tmp_path, blocker=((10, 9.75), (20, 9.75)))
    assert tune_pairs.add_detour(board, "D_P", 2_000_000, 100_000) == 0
    assert tune_pairs.skews(board) == {"D": 2_000_000}           # nothing was changed
    # at 0.09 mm the lowest tooth (LOWER) fits towards the partner and no higher one does: the length
    # goes in as low teeth, each still a clearance from both neighbours
    board = _pair_board(tmp_path, blocker=((10, 9.75), (20, 9.75)))
    added = tune_pairs.add_detour(board, "D_P", 2_000_000, 90_000)
    assert 0 < added <= 2_000_000
    ys = [y for t in tune_pairs.net_tracks(board)["D_P"] for y in (t.GetStart().y, t.GetEnd().y)]
    assert min(ys) == 10_000_000 and max(ys) == 10_000_000 + tune_pairs.LOWER[-1]
    assert 300_000 - tune_pairs.LOWER[-1] - 100_000 >= 90_000    # tooth to partner, edge to edge


def test_pair_tuner_uses_smaller_teeth_where_the_full_size_ones_do_not_fit(tmp_path):
    """A pair whose short side is 1 mm long: one full-size tooth fits (0.3 mm pitch, 0.15 mm kept at
    each end), which is not the 0.8 mm that is missing. Teeth of half the pitch and height go on
    the same run afterwards (tune_pairs.FINE), and their gain is the same shape's, halved."""
    import pcbnew
    assert tune_pairs.tooth_gain(150_000, 150_000) == pytest.approx(tune_pairs.tooth_gain(300_000) / 2)
    assert tune_pairs.tooth_gain(tune_pairs.tooth_amp(40_000, 150_000), 150_000) == pytest.approx(40_000, abs=1)
    board = pcbnew.BOARD()
    nets = {name: pcbnew.NETINFO_ITEM(board, name) for name in ("D_P", "D_N")}
    for info in nets.values():
        board.Add(info)
    for net, a, b in (("D_P", (10, 10), (11, 10)), ("D_N", (10, 12), (11, 12)), ("D_N", (11, 12), (11, 12.8))):
        t = pcbnew.PCB_TRACK(board)
        t.SetStart(pcbnew.VECTOR2I(pcbnew.FromMM(a[0]), pcbnew.FromMM(a[1])))
        t.SetEnd(pcbnew.VECTOR2I(pcbnew.FromMM(b[0]), pcbnew.FromMM(b[1])))
        t.SetWidth(pcbnew.FromMM(0.1))
        t.SetLayer(pcbnew.F_Cu)
        t.SetNet(nets[net])
        board.Add(t)
    full = tune_pairs.add_detour(board, "D_P", 800_000, 90_000)
    assert full == pytest.approx(2 * tune_pairs.tooth_gain(300_000), abs=2)       # two full teeth on 1 mm, and no more
    assert tune_pairs.add_detour(board, "D_P", 800_000 - full, 90_000) == 0         # the pieces left are too short for another
    fine = tune_pairs.add_detour(board, "D_P", 800_000 - full, 90_000, scale=tune_pairs.FINE)
    assert fine == pytest.approx(800_000 - full, abs=1000) and tune_pairs.skews(board)["D"] < 2000


def test_pair_tuner_keeps_its_teeth_out_of_a_track_keep_out(tmp_path):
    """A rule area that keeps tracks off the layer, 0.2 mm above the short side (the strip round an
    opening in the board): no tooth may reach into it, and the partner is on the other side, so
    nothing is added. With the area on another layer the teeth go in as usual."""
    import pcbnew
    for layer, added in ((pcbnew.F_Cu, False), (pcbnew.B_Cu, True)):
        board = _pair_board(tmp_path)
        keep = pcbnew.ZONE(board)
        keep.SetIsRuleArea(True)
        keep.SetDoNotAllowTracks(True)
        keep.SetDoNotAllowVias(False)
        keep.SetLayer(layer)
        o = keep.Outline()
        o.NewOutline()
        for x, y in ((5.0, 5.0), (25.0, 5.0), (25.0, 9.8), (5.0, 9.8)):
            o.Append(pcbnew.FromMM(x), pcbnew.FromMM(y))
        board.Add(keep)
        assert (tune_pairs.add_detour(board, "D_P", 2_000_000, 100_000) > 0) == added


def test_pair_tuner_sees_copper_just_across_a_cell_of_its_index(tmp_path):
    """The tuner looks obstacles up by 2 mm cell. A short track ending 0.05 mm before x = 12 mm was
    filed under the cell on its side only, so the tooth that starts at x = 12.0 did not see it and was
    drawn 0.03 mm from it: the capture board's CSI0_CLK failed its rule check that way."""
    blocker = ((11.95, 9.80), (11.95, 9.50))
    board = _pair_board(tmp_path, blocker=blocker)
    assert tune_pairs.add_detour(board, "D_P", 2_000_000, 90_000) > 0
    a, b = [(int(x * 1e6), int(y * 1e6)) for x, y in blocker]
    gap = min(tune_pairs.seg_seg(tune_pairs.xy(t.GetStart()), tune_pairs.xy(t.GetEnd()), a, b)
              for t in tune_pairs.net_tracks(board)["D_P"])
    assert gap - 100_000 >= 90_000                               # edge to edge, both tracks 0.1 mm wide


def test_pair_tuner_can_keep_its_teeth_off_a_plane_layer(tmp_path):
    """Teeth on a layer that carries another net's plane cut that plane: the capture board's
    ADP_SPARE1 teeth on In6 split the +3V3 plane and the tuning was undone. Asked to, the tuner
    only puts teeth on segments of layers without a plane, and tries the other side first if told."""
    import pcbnew
    board = _pair_board(tmp_path)
    zone = pcbnew.ZONE(board)
    zone.SetLayer(pcbnew.F_Cu)
    zone.SetNet(board.FindNet("OTHER"))
    outline = zone.Outline()
    outline.NewOutline()
    for x, y in ((0, 0), (30, 0), (30, 30), (0, 30)):
        outline.Append(pcbnew.FromMM(x), pcbnew.FromMM(y))
    board.Add(zone)
    assert tune_pairs.plane_layers(board, "D_P") == {pcbnew.F_Cu}
    assert tune_pairs.add_detour(board, "D_P", 2_000_000, 90_000, off_planes=True) == 0
    assert tune_pairs.add_detour(board, "D_P", 300_000, 90_000, first=-1) > 0
    ys = [p.y for t in tune_pairs.net_tracks(board)["D_P"] for p in (t.GetStart(), t.GetEnd())]
    assert min(ys) < pcbnew.FromMM(10) and max(ys) == pcbnew.FromMM(10)      # the tooth went to -y


def test_pair_tuner_tooth_geometry():
    for gain in (1000, 50_000, tune_pairs.tooth_gain(tune_pairs.AMP_MAX)):
        assert abs(tune_pairs.tooth_gain(tune_pairs.tooth_amp(gain)) - gain) < 1
    assert tune_pairs.seg_seg((0, 0), (10, 0), (5, -5), (5, 5)) == 0          # crossing
    assert tune_pairs.seg_seg((0, 0), (10, 0), (0, 3), (10, 3)) == 3          # parallel


def test_signal_groups_fold_numbered_nets():
    got = dict(gen.signal_groups(["CAN0_H", "CAN1_H", "CAN2_H", "CSI0_D0_P", "CSI0_D0_N", "CSI0_D1_P", "CSI1_D0_P", "CSI1_D1_P",
                                  "RS232_0_RX", "RS232_1_RX", "CAM_I2C0_SCL", "CAM_I2C1_SCL", "US0_ECHO_3V3", "US5_ECHO_3V3",
                                  "SPI_MOSI", "+5V"]))
    assert got == {"CAN0-2_H": 3, "CSI0-1_D0-1": 4, "RS232_0-1_RX": 2, "CAM_I2C0-1_SCL": 2, "US0,5_ECHO_3V3": 2,
                   "SPI_MOSI": 1, "+5V": 1}


def test_every_camera_port_is_listed_for_the_viewer(design):
    cap_b, hdmi, gmsl, cmp_b, gmsl12, frame = design["boards"]
    for card, n in ((gmsl, 4), (gmsl12, 12), (hdmi, 4)):
        # "GMSL2 camera 0", "Camera 0": the number after the word is what identifies a physical port,
        # not the mezzanine plug, whose description mentions the camera supply but carries no port
        ports = [p for p in gen.viewer_ports(card) if re.search(r"camera (\d+)", p["what"], re.IGNORECASE)]
        assert sorted(int(re.search(r"camera (\d+)", p["what"], re.IGNORECASE).group(1)) for p in ports) == list(range(n))
    cap = {p["ref"]: p for p in gen.viewer_ports(cap_b)}
    assert set(cap) == {"J1", "J2", "J3", "J4"} and all(p["pinout"] for p in cap.values())
    assert ["CAN0-9_H", 10] in cap["J3"]["signals"]
    # the compute board's ports are placed parts now: one USB-C, the battery input, the fan header,
    # two antenna connectors, the accelerator's flat cable and the three mezzanine connectors
    ports = {p["ref"]: p for p in gen.viewer_ports(cmp_b)}
    assert not [p for p in ports.values() if p.get("planned")]
    assert set(ports) == {"P1", "J5", "J6", "J7", "J8", "J9", "J10", "J11", "J12"}
    assert [p.key for p in cmp_b.parts if p.key == "USBC"] == ["USBC"] and ports["J7"]["pins"] == 23
    assert ports["J8"]["power"] == ["VBAT"] and ports["J9"]["power"] == ["+5V"] and "VCAM" in ports["J12"]["power"]
    assert ["PCIE_REFCLK", 2] in ports["J12"]["signals"] or ["PCIE_REFCLK", 1] in ports["J12"]["signals"], ports["J12"]["signals"]
    assert set(p["ref"] for p in gen.viewer_ports(frame)) == {"P2", "P3"}
    # each port that leaves the case has its opening on the wall its part stands at
    z = case.levels(hdmi)
    walls = {name.split()[-1]: wall for wall, *_, full, name in case.wall_ports(hdmi, cmp_b, z) if full and "J" in name}
    assert walls["J7"] == "x0" and walls["J8"] == walls["J10"] == walls["J11"] == "y1", walls
    assert new_errors(lambda: case.check_wall_ports(z, case.wall_ports(hdmi, cmp_b, z))) == []
    # nothing in the design is an Ethernet port: the viewer says so, and that must stay true
    for b in design["boards"]:
        assert not [n for n in b.nets() if re.search(r"ETH|RGMII|MDI|ECAT", str(n).upper())]


def test_case_reports_its_blocks_for_the_3d_view(design, tmp_path, monkeypatch):
    monkeypatch.setattr(case, "ROOT", str(tmp_path))
    cap_b, hdmi, gmsl, cmp_b, gmsl12, frame = design["boards"]
    size = case.write(cap_b, hdmi, cmp_b, frame, others=[gmsl, gmsl12], accel=True, name="t")
    assert all(len(b) == 9 for b in size["blocks"]) and set(size["cards"]) == {"uno_adp_gmsl", "uno_adp_gmsl12"}
    assert {b[7] for b in size["blocks"]} == {"uno_adp_hdmi", "uno_capture", "uno_compute", "uno_som", "accel"}
    assert [b[8] for b in size["blocks"] if b[6] == "module"][0] == "module"      # the compute module, on its frame
    assert sum(1 for b in size["cards"]["uno_adp_gmsl12"] if b[8].startswith("J")) == 12
    assert 'if (part == "fan") fan();' in open(tmp_path / "case" / "t.scad").read()


def _cube(lo, hi):
    c = np.array([[x, y, z] for z in (lo, hi) for y in (lo, hi) for x in (lo, hi)], float)
    faces = [0, 1, 3, 0, 3, 2, 4, 6, 7, 4, 7, 5, 0, 4, 5, 0, 5, 1, 2, 3, 7, 2, 7, 6, 0, 2, 6, 0, 6, 4, 1, 5, 7, 1, 7, 3]
    return c[faces], np.arange(36).reshape(-1, 3)              # 36 separate corners, as an STL has them


def test_model_packer_welds_and_round_trips(tmp_path, monkeypatch):
    import base64
    import json
    monkeypatch.setattr(models3d, "OUT", str(tmp_path))
    pts, tri = _cube(0.0, 10.0)
    small = _cube(20.0, 22.0)
    grey, red = np.array([90, 90, 90], np.uint8), np.array([200, 30, 30], np.uint8)
    nv, nt = models3d.pack("t", {"board": [(pts, tri, grey)], "J1": [(small[0], small[1], red)]}, dict(kind="board"))
    assert (nv, nt) == (16, 24)                                  # 8 corners per cube once welded
    text = open(tmp_path / "t.js").read()
    assert text.startswith("UNO3D(") and text.rstrip().endswith(");")
    doc = json.loads(text[6:text.rindex(")")])
    assert doc["palette"] == [[90, 90, 90], [200, 30, 30]] and [p[0] for p in doc["parts"]] == ["board", "J1"]
    assert doc["parts"][1][1:3] == [36, 36] and doc["parts"][1][3] == [20.0, 20.0, 20.0, 22.0, 22.0, 22.0]
    v = np.frombuffer(base64.b64decode(doc["v"]), "<u2").reshape(-1, 4)
    i = np.frombuffer(base64.b64decode(doc["i"]), "<u4")
    assert len(v) == 16 and len(i) == 72 and i.max() == 15
    xyz = np.array(doc["min"]) + v[:, :3] / 65535 * np.array(doc["size"])
    j1 = xyz[i[36:]]                                             # the second part's corners, back in millimetres
    assert abs(j1.min() - 20.0) < 1e-3 and abs(j1.max() - 22.0) < 1e-3 and set(v[i[36:], 3]) == {1}


def test_model_readers_reject_what_they_cannot_read(tmp_path):
    stl = tmp_path / "a.stl"
    stl.write_text("solid x\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 1 0 0\nvertex 0 1 0\nendloop\nendfacet\nendsolid\n")
    pts, tri = models3d.stl_triangles(str(stl))
    assert pts.shape == (3, 3) and tri.tolist() == [[0, 1, 2]]
    (tmp_path / "b.stl").write_bytes(b"\0" * 100)
    (tmp_path / "c.glb").write_bytes(b"glTF" + b"\0" * 40)
    with pytest.raises(SystemExit):
        models3d.stl_triangles(str(tmp_path / "b.stl"))
    with pytest.raises(SystemExit):
        models3d.read_glb(str(tmp_path / "c.glb"))
    assert np.allclose(models3d.node_matrix({"translation": [1, 2, 3], "scale": [2, 2, 2]}) @ [1, 1, 1, 1], [3, 4, 5, 1])
    assert np.allclose(models3d.node_matrix({"rotation": [0, 0, 0.7071068, 0.7071068]}) @ [1, 0, 0, 1], [0, 1, 0, 1], atol=1e-6)


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js to parse the viewer's script")
def test_viewer_script_parses(tmp_path):
    page = open(os.path.join(os.path.dirname(__file__), "..", "tools", "viewer_template.html"), encoding="utf-8").read()
    script = re.search(r"<script>(.*)</script>", page, re.S).group(1).replace("/*DATA*/", "{}")
    path = tmp_path / "viewer.js"
    path.write_text(script, encoding="utf-8")
    run = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr


def test_the_layout_viewer_has_the_real_routed_geometry(tmp_path, monkeypatch):
    """The layout tab is drawn from viewer/layout/<slug>.js, written by tools/layout.py from the routed
    KiCad boards. Each file holds every copper layer of the board's stack with the tracks and vias of
    routed/status.csv, its pads and pours, the silkscreen, the outline and the drill holes."""
    root = os.path.join(os.path.dirname(__file__), "..")
    page = open(os.path.join(root, "tools", "viewer_template.html"), encoding="utf-8").read()
    assert '["layout","Layout"]' in page and '"layout"' in page.split("const GROUPS", 1)[1].split("];", 1)[0]
    assert 'id="lc"' in page and 's.src = "layout/" + encodeURIComponent(slug) + ".js"' in page and "UNOLAYOUT" in page
    # hardening: payload validation, a missing/corrupt file is a message with a retry, input is guarded
    for piece in ("function layNorm(d)", 'd.cu = arr(d.cu)', 'settle("missing")', 'settle("broken")', 'data-preset="retry"',
                  "ResizeObserver", 'e.key === "ArrowLeft"', "layZoomAt(", "pointercancel", "lostpointercapture",
                  "layPts.size >= 2", "if (!d || !LC) return;", "d.eh = arr(d.eh)", "d.ds = rows(d.ds, 5",
                  "q: arr(c.q).map(ring)", "layDraw()", "lc.focus({preventScroll: true})"):
        assert piece in page, piece
    en = open(os.path.join(model.ROOT, "viewer", "index.html"), encoding="utf-8").read()
    data = json.JSONDecoder().raw_decode(en[en.index("const DATA = ") + len("const DATA = "):])[0]
    layers = {b["slug"]: b["layers"] for b in data["boards"].values()}
    status = {r["board"]: r for r in csv.DictReader(open(os.path.join(root, "routed", "status.csv"), encoding="utf-8"))}
    monkeypatch.setattr(layout, "OUT", str(tmp_path))
    for slug in ("uno_capture", "uno_adp_hdmi", "uno_adp_gmsl", "uno_adp_gmsl12", "uno_compute", "uno_som"):
        d = layout.board(slug)
        assert d["routed"] is True
        assert (d["w"], d["h"]) == (60000, 24000 if "adp" in slug else 40000), slug
        assert len(d["e"]) >= 8, slug
        assert max(d["e"][0::2]) - min(d["e"][0::2]) == d["w"] and max(d["e"][1::2]) - min(d["e"][1::2]) == d["h"], slug
        assert [c["n"] for c in d["cu"]][0] == "F.Cu" and d["cu"][-1]["n"] == "B.Cu"
        assert len(d["cu"]) == layers[slug], (slug, len(d["cu"]), layers[slug])
        assert len({c["c"] for c in d["cu"]}) == len(d["cu"])            # one colour per layer
        assert all(c["r"] == model.PLANES.get(slug, {}).get(c["n"], "") for c in d["cu"]), slug
        tracks = sum(len(c["t"]) // 5 for c in d["cu"])
        vias = sum(len(c["v"]) for c in d["cu"])
        assert (tracks, vias) == (int(status[slug]["tracks"]), int(status[slug]["vias"])), slug
        assert all(len(c["t"]) % 5 == 0 and len(c["p"]) % 7 == 0 for c in d["cu"]), slug
        pads = [c["p"][j:j + 7] for c in d["cu"] for j in range(0, len(c["p"]), 7)]
        assert pads, slug
        assert all(p[2] > 0 and p[3] > 0 and 0 <= p[4] < 360 and p[5] in (0, 1, 2, 3) and p[6] <= min(p[2], p[3]) // 2 for p in pads), slug
        # custom pads are drawn from their real outline, one ring each (shape-3 rows only count them)
        rings = [r for c in d["cu"] for r in c["q"]]
        assert len(rings) == sum(p[5] == 3 for p in pads), slug
        assert all(len(r) >= 6 and len(r) % 2 == 0 for r in rings), slug
        assert bool(rings) == (slug in ("uno_capture", "uno_adp_gmsl", "uno_adp_gmsl12", "uno_compute")), slug
        # Edge.Cuts cutouts: the module frame has one slot, the other outlines have none
        assert all(len(r) >= 6 and len(r) % 2 == 0 and 0 <= min(r[0::2]) and max(r[0::2]) <= d["w"]
                   and 0 <= min(r[1::2]) and max(r[1::2]) <= d["h"] for r in d["eh"]), slug
        assert len(d["eh"]) == (1 if slug == "uno_som" else 0), slug
        # oval drills are slots: the compute board's J7 has six; every board's round drills equal its vias plus round holes
        assert len(d["ds"]) % 5 == 0 and all(d["ds"][j + 2] > 0 and d["ds"][j + 3] >= d["ds"][j + 2] and 0 <= d["ds"][j + 4] < 360
                                             for j in range(0, len(d["ds"]), 5)), slug
        assert len(d["ds"]) // 5 == (6 if slug == "uno_compute" else 0), slug
        assert sum(len(c["z"]) for c in d["cu"]) > 0, slug
        assert any(len(c["z"]) for c in d["cu"] if c["r"] == "GND"), slug   # the ground planes are poured
        assert all(len(v) == 5 and v[3] <= v[4] for c in d["cu"] for v in c["v"]), slug
        assert sum(len(d["s"][s]["ln"]) for s in "FB") > 0 and len(d["d"]) >= 3 * vias, slug
        path = layout.write(slug)
        text = open(path, encoding="utf-8").read()
        assert text.startswith("UNOLAYOUT(") and text.endswith(");\n"), slug
        assert json.loads(text[len("UNOLAYOUT("):-3]) == d, slug
        # the copy kept in the repository is this same geometry: a fresh checkout opens the Layout tab without a build
        kept = open(os.path.join(root, "viewer", "layout", slug + ".js"), encoding="utf-8").read()
        assert json.loads(kept[len("UNOLAYOUT("):-3]) == d, slug


def test_the_layout_generator_fails_clearly(tmp_path, monkeypatch):
    """layout.py names the board or file when it cannot build it: a missing board file, a board with no
    closed outline on Edge.Cuts, a slug that would write outside viewer/layout, and non-finite numbers
    (which would corrupt the JavaScript) are errors, not silent bad output."""
    import pcbnew
    monkeypatch.setattr(layout, "OUT", str(tmp_path))
    with pytest.raises(FileNotFoundError, match="uno_capture"):
        layout.board("uno_capture", str(tmp_path / "nope.kicad_pcb"))
    blank = tmp_path / "blank.kicad_pcb"
    pcbnew.BOARD().Save(str(blank))
    with pytest.raises(ValueError, match="blank.kicad_pcb"):
        layout.board("uno_capture", str(blank))
    for bad in ("", ".", "..", "../escape", "a/b"):
        with pytest.raises(ValueError):
            layout.write_data(bad, {"slug": bad})
    assert not list(tmp_path.glob("*.js"))
    with pytest.raises(ValueError):
        layout.write_data("ok", {"x": float("nan")})
    monkeypatch.setattr(sys, "argv", ["layout.py", "uno_capture", "bogus"])
    with pytest.raises(SystemExit, match="bogus"):
        layout.main()


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js to check the layout viewer's data cleaning")
def test_the_layout_viewer_cleans_damaged_geometry(tmp_path):
    """layNorm() in the viewer checks a payload before it is drawn: real files pass through unchanged,
    and a damaged one loses only the bad rows (NaN rows, short rings, reversed vias, empty texts) so the
    Layout tab draws what is sound or shows the broken-data message instead of throwing inside the draw."""
    page = open(os.path.join(model.ROOT, "tools", "viewer_template.html"), encoding="utf-8").read()
    fn = page[page.index("function layNorm(d) {"):page.index("window.UNOLAYOUT")]
    kept = os.path.join(model.ROOT, "viewer", "layout", "uno_adp_gmsl.js")
    js = tmp_path / "laynorm.js"
    js.write_text(fn + r'''
const assert = require("assert"), fs = require("fs");
let real = null;
new Function("UNOLAYOUT", fs.readFileSync(process.argv[2], "utf8"))(d => { real = d; });
const r = layNorm(JSON.parse(JSON.stringify(real)));
for (const k of ["slug", "w", "h", "routed", "e", "eh", "d", "ds"]) assert.deepStrictEqual(r[k], real[k], k);
assert.strictEqual(r.cu.length, real.cu.length);
real.cu.forEach((c, i) => { for (const k of ["n", "c", "r", "t", "p", "v", "z", "q"]) assert.deepStrictEqual(r.cu[i][k], c[k], i + k); });
assert(!("_p" in real));
for (const s of ["F", "B"]) for (const k of ["ln", "ci", "pl", "tx"]) assert.deepStrictEqual(r.s[s][k], real.s[s][k], s + k);
assert(!("_p" in real));
const bad = layNorm({
  cu: [null, 7,
    {n: "F.Cu", c: "#f00", t: [1, 2, 3, 4, 5, 6, NaN, 8, 9, 10, 11], p: [0, 0, -1, 10, 0, 0, 0, 0, 0, 10, 10, 0, 3, 99],
     v: [[0, 0, 100, 0, 1], [0, 0, -5, 0, 1], [0, 0, 100, 2, 1], [0, 0]],
     z: [[[0, 0, 10, 0, 10, 10, 10, 0], [0, 0, 10, 0], [0, 0, 1, 1, 2]], []],
     q: [[0, 0, 10, 0, 10, 10], [0, 0, 10, 0]]},
    {n: "B.Cu", t: "nope"}],
  s: {F: {ln: [1, 2, 3], tx: [[1, 2, 3, 4, ""], [1, 2, 3, 4, "ok"], ["x", 0, 1, 1, "no"]],
          pl: [[5, [0, 0, 10, 0, 10, 10]], [5, [0, 0]]]}, B: null},
  e: [0, 0, 100, 0, 100, 50, 0], eh: [[0, 0, 5, 0, 5, 5], [0, 1]],
  d: [0, 0, 100, 0, 0, 0, 1, 1], ds: [0, 0, 100, 200, 90, 0, 0, 100, 50, 0, 1, 1, NaN, 3, 0], w: -5, h: "x"});
assert.strictEqual(bad.cu.length, 2);
assert.deepStrictEqual(bad.cu[0].t, [1, 2, 3, 4, 5]);
assert.deepStrictEqual(bad.cu[0].p, [0, 0, -1, 10, 0, 0, 0, 0, 0, 10, 10, 0, 3, 99]);
assert.deepStrictEqual(bad.cu[0].v, [[0, 0, 100, 0, 1]]);
assert.deepStrictEqual(bad.cu[0].z, [[[0, 0, 10, 0, 10, 10, 10, 0]]]);
assert.deepStrictEqual(bad.cu[1].t, []);
assert.strictEqual(bad.cu[1].c, "#9aa4b2");
assert.deepStrictEqual(bad.s.F.ln, []);
assert.deepStrictEqual(bad.s.F.tx, [[1, 2, 3, 4, "ok"]]);
assert.deepStrictEqual(bad.s.F.pl, [[5, [0, 0, 10, 0, 10, 10]]]);
assert.deepStrictEqual(bad.s.B, {ln: [], ci: [], pl: [], tx: []});
assert.deepStrictEqual(bad.e, [0, 0, 100, 0, 100, 50]);
assert.deepStrictEqual(bad.eh, [[0, 0, 5, 0, 5, 5]]);
assert.deepStrictEqual(bad.d, [0, 0, 100]);
assert.deepStrictEqual(bad.ds, [0, 0, 100, 200, 90]);
assert.deepStrictEqual(bad.cu[0].q, [[0, 0, 10, 0, 10, 10]]);
assert.deepStrictEqual(bad.cu[1].q, []);
assert.strictEqual(bad.w, 60000); assert.strictEqual(bad.h, 40000);
''', encoding="utf-8")
    run = subprocess.run(["node", str(js), kept], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr


def test_the_other_viewers_are_hardened_against_bad_input():
    """The SVG stage, the schematic viewer, the 3D model and the exploded stack get the same guards as
    the Layout tab: a missing or damaged file shows a message with Try again instead of throwing, the
    pointers are tracked so two fingers pinch and a cancelled pointer cannot leave a drag stuck, the
    canvases take the keyboard, a resize redraws, and a lost WebGL context is rebuilt when it returns."""
    page = open(os.path.join(model.ROOT, "tools", "viewer_template.html"), encoding="utf-8").read()
    for piece in ("function svgZoom(cx, cy, f)", 'svg.addEventListener("wheel"', "svgPts.size >= 2", "function svgRelease(e)",
                  'svg.addEventListener("pointercancel", svgRelease)', 'svg.addEventListener("lostpointercapture", svgRelease)',
                  'e.pointerType === "mouse" && e.button !== 0', "function shotImage(href)",
                  "svgPts.clear(); drag = null; svgPinch = null;",
                  "svg.appendChild(shotImage(`../case/uno_case", "svg.appendChild(shotImage(`${base}_${sideSel}.png`))",
                  # schematic: error overlay with retry, pointer map and pinch, keyboard pan/zoom, resize refit
                  'id="scherr" hidden', "im.onerror = bad", "data-schretry", 'im.src = rel(cur.svg) + "?r=" + Date.now()',
                  "pts.size >= 2", 'vp.addEventListener("lostpointercapture", up)', 'e.key === "ArrowLeft"', "schRo = new ResizeObserver",
                  "moved = false, drag = null;", "vp.focus({preventScroll: true})",
                  # 3D model: payload check, missing/broken with retry, pointer map and pinch, keyboard, resize, context loss
                  "function m3Check(d)", "m3Check(d)", 'settle("missing"); s.onload = settle("broken")', "data-m3retry",
                  's.src = "3d/" + encodeURIComponent(name) + ".js"', "glPts.size >= 2", "function glRelease(e)",
                  'gl3.addEventListener("pointercancel", glRelease)', 'gl3.addEventListener("lostpointercapture", glRelease)',
                  "gl3.tabIndex = 0", 'gl3.addEventListener("keydown"', '"webglcontextlost"', '"webglcontextrestored"',
                  "ResizeObserver(() => { if (view === \"model\" && M3.scene) kick(); }).observe(gl3)",
                  "catch (err) { M3.scene = null; delete M3.raw[name]; M3.state[name] = \"broken\"; return say(broken); }",
                  # exploded stack: primary button only, capture guarded, cancel and lost capture release the drag
                  "scene.onpointerup = scene.onpointercancel = scene.onlostpointercapture = () => { dr = null; }"):
        assert piece in page, piece
    en = open(os.path.join(model.ROOT, "viewer", "index.html"), encoding="utf-8").read()
    zh = open(os.path.join(model.ROOT, "viewer", "index.zh.html"), encoding="utf-8").read()
    for s in ("The schematic picture could not be loaded.", "The render could not be loaded.",
              "The graphics context was lost. Waiting for the browser to restore it…",
              "3D model: drag to rotate, shift-drag to move, scroll to zoom; arrow keys turn, plus and minus zoom, 0 fits"):
        assert s in en, s
    for s in ("无法加载原理图图片。", "无法加载渲染图。", "图形上下文已丢失", "3D 模型：拖动旋转"):
        assert s in zh, s


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js to check the 3D viewer's payload check")
def test_the_3d_viewer_checks_model_payloads(tmp_path):
    """m3Check() accepts a complete board or case payload and rejects a damaged one (missing fields,
    a non-finite bound, a zero vertex count, a bad palette or part row) before it reaches WebGL."""
    page = open(os.path.join(model.ROOT, "tools", "viewer_template.html"), encoding="utf-8").read()
    fn = page[page.index("function m3Check(d) {"):page.index("window.UNO3D")]
    js = tmp_path / "m3check.js"
    js.write_text(fn + r'''
const assert = require("assert");
const bb = [0, 0, 0, 10, 10, 1];
const ok = {name: "m", kind: "board", min: [0, 0, -1], size: [10, 10, 2], vertices: 3, triangles: 1,
  v: "AAAA", i: "AAAA", palette: [[1, 2, 3]], parts: [["board", 0, 1, bb]]};
assert.strictEqual(m3Check(ok), true);
assert.strictEqual(m3Check(Object.assign({}, ok, {kind: "case", palette: [[1, 2, 3, 255]]})), true);
for (const bad of [null, 5, "x", {}, Object.assign({}, ok, {name: ""}), Object.assign({}, ok, {name: 7}),
  Object.assign({}, ok, {kind: "other"}), Object.assign({}, ok, {min: [0, 0]}), Object.assign({}, ok, {min: [0, NaN, 0]}),
  Object.assign({}, ok, {size: [1, 0, 1]}), Object.assign({}, ok, {size: [1, -1, 1]}), Object.assign({}, ok, {vertices: 0}),
  Object.assign({}, ok, {vertices: 1.5}), Object.assign({}, ok, {triangles: 0}), Object.assign({}, ok, {triangles: "1"}),
  Object.assign({}, ok, {v: ""}), Object.assign({}, ok, {i: null}), Object.assign({}, ok, {palette: []}),
  Object.assign({}, ok, {palette: [[1, 2]]}), Object.assign({}, ok, {palette: [null]}), Object.assign({}, ok, {parts: []}),
  Object.assign({}, ok, {parts: "no"}), Object.assign({}, ok, {parts: [["x", 0, 1, [1, 2, 3]]]}),
  Object.assign({}, ok, {parts: [[7, 0, 1, bb]]}), Object.assign({}, ok, {parts: [["x", NaN, 1, bb]]}),
  Object.assign({}, ok, {parts: [["x", 0, 1, "bb"]]}), Object.assign({}, ok, {parts: [["x", 0, 1, [0, 0, 0, 1, "a", 1]]]})])
  assert.strictEqual(m3Check(bad), false, JSON.stringify(bad));
''', encoding="utf-8")
    run = subprocess.run(["node", str(js)], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr


def test_the_viewer_routes_and_escapes_are_guarded():
    """The rest of the viewer's input paths are checked too: a mistyped #view= opens the overview, an
    unknown side or connector falls back instead of drawing nothing or throwing, the cost tab's
    system rows open the right board, esc() escapes quotes in attributes, file paths are encoded
    segment by segment, the SHA-256 copy reports failure instead of doing nothing, and the DATA
    embedded in the page cannot close the script element."""
    page = open(os.path.join(model.ROOT, "tools", "viewer_template.html"), encoding="utf-8").read()
    for piece in ('{"&":"&amp;","<":"&lt;",">":"&gt;","\\"":"&quot;","\'":"&#39;"}',
                  'const encPath = p => String(p).split("/").map(encodeURIComponent).join("/");',
                  'if (!LABEL[view]) view = "home";',
                  'sideSel = H.get("side") === "bottom" ? "bottom" : "top"',
                  'if (!refs.includes(connSel)) connSel = refs[0];',
                  'if (!DATA.boards[pcbSel] && keys.length) pcbSel = keys[0];',
                  'rt = RT(b.slug)',
                  'function copyText(text)',
                  'copyText(full).then(done, () => done(false))',
                  'const slug = e.dataset.sys.split(",")[0], k = Object.keys(DATA.boards || {}).find(x => DATA.boards[x].slug === slug)',
                  'if (!v || !LABEL[v]) { if (view !== "home") { view = "home"; render(); } return; }',
                  'const side = sd === "bottom" ? "bottom" : sd === "top" ? "top" : sideSel;',
                  'href="../${encPath(f.path)}"', 'href="../${encPath(f.path || "")}"',
                  'const rel = f => `../${encPath(b.folder)}/kicad/${encPath(f)}`;'):
        assert piece in page, piece
    assert 'encodeURI(f' not in page and 'encodeURI(b.folder)' not in page
    # the embedded JSON: "<" written as \u003c, valid JSON, same value
    emb = gen.embed_json({"html": "</script><script>alert(1)</script><!-- x -->", "n": [1, "a<b"]})
    assert "<" not in emb and json.loads(emb) == {"html": "</script><script>alert(1)</script><!-- x -->", "n": [1, "a<b"]}
    for name in ("index.html", "index.zh.html"):
        html = open(os.path.join(model.ROOT, "viewer", name), encoding="utf-8").read()
        data = json.JSONDecoder().raw_decode(html[html.index("const DATA = ") + len("const DATA = "):])[0]
        assert isinstance(data, dict) and "boards" in data, name
        assert "\\u003c" in html and html.count("</script>") == 2, name
    zh = open(os.path.join(model.ROOT, "viewer", "index.zh.html"), encoding="utf-8").read()
    for s in ("复制失败", "未生成连接器数据", "未生成板卡数据"):
        assert s in zh, s


def test_the_viewer_driver_table_is_the_builds_own_modules():
    """The System tab's driver table must name exactly the modules src/Kbuild builds."""
    text = open(os.path.join(model.ROOT, "src", "Kbuild"), encoding="utf-8").read()
    line = re.search(r"^obj-m\s*:?=\s*(.+)$", text, re.M).group(1)
    modules = {os.path.basename(tok).removesuffix(".o") for tok in line.split()}
    rows = gen.viewer_drivers()
    assert {r["module"] for r in rows} == modules
    assert all(r["what"] and r["state"] for r in rows)


# ---- the 嘉立创 order sheet ----

def test_the_jlc_sheet_is_all_a_bare_board_order_needs(design):
    """The viewer's 嘉立创 tab is the sheet the order is placed from: for each board the layer stack
    and copper of model.stackup, the finish, the limits the board was drawn to, and the files the
    order takes. Every file it lists must exist and be non-empty, a released board must list its
    gerbers and its SMT pair, and the vias come from the release README that the fabricator reads."""
    import model
    j = gen.viewer_jlc(design["boards"])
    rel = os.path.join(model.ROOT, "fab", "release")
    released = {d for d in os.listdir(rel) if os.path.exists(os.path.join(rel, d, d + "-job.gbrjob"))} if os.path.isdir(rel) else set()
    assert j["build"] >= 1 and j["boards"]
    for b in j["boards"]:
        stack = [(n, r, round(t, 4)) for n, r, t in model.stackup(b["layers"], model.PCB[b["slug"]], b["slug"])]
        assert [tuple(r) for r in b["stack"]] == stack, b["slug"]
        assert b["finish"] == "ENIG" and b["cu_oz"] == 1, b["slug"]
        files = {f["what"]: f for f in b["files"]}
        import hashlib
        for f in b["files"]:
            path = os.path.join(model.ROOT, f["path"])
            assert os.path.exists(path), (b["slug"], f["path"])
            assert f["kb"] > 0, (b["slug"], f["path"])
            assert f["sha"] == hashlib.sha256(open(path, "rb").read()).hexdigest(), f["path"]
        assert {"Gerbers", "SMT BOM", "SMT placement file"} <= set(files), b["slug"]
        if b["slug"] in released:
            assert b["vias"], b["slug"]                      # read out of the release README
            assert all(isinstance(k, str) and n > 0 for k, n in b["vias"]), b["slug"]


def test_the_order_sheet_names_the_board_type_and_small_via_option(design):
    """The 嘉立创 order form takes a board type and, for vias under 0.3 mm drill in a land of 0.4 mm
    or less, the 0.15/(0.25/0.3) mm via option with a TG155 laminate and the four-wire
    low-resistance via test (feedback on the first order, 28 Dec 2026). The two HDI boards carry
    blind/buried vias and must be ordered as HDI blind/buried, not FR-4 standard; the four
    multilayer boards keep 0.15 mm vias at the 0.4 mm-pitch DF40 links and take the small-via
    option. The viewer's count must be the routed boards' own vias."""
    import fab_release
    import pcbnew
    j = {b["slug"]: b for b in gen.viewer_jlc(design["boards"])["boards"]}
    for slug in ("uno_capture", "uno_som"):
        text = open(os.path.join(model.ROOT, "fab", "release", slug, "README.md"), encoding="utf-8").read()
        assert j[slug]["hdi"] and "HDI 盲埋孔板" in text and "不能选 FR-4 普通板" in text, slug
    for slug in ("uno_compute", "uno_adp_hdmi", "uno_adp_gmsl12", "uno_adp_gmsl"):
        text = open(os.path.join(model.ROOT, "fab", "release", slug, "README.md"), encoding="utf-8").read()
        assert not j[slug]["hdi"] and j[slug]["small_vias"] > 0, slug
        assert "TG155" in text and "四线低阻过孔全测" in text and "0.15/(外径 0.25/0.3) mm" in text, slug
    for slug in j:
        board = pcbnew.LoadBoard(os.path.join(model.ROOT, "routed", slug + ".kicad_pcb"))
        assert gen.small_via_count(slug) == sum(n for _, _, n in fab_release.small_vias(board)), slug
    # the Chinese page says the same in Chinese: the new order-sheet rows are in the translation table
    zh = open(os.path.join(model.ROOT, "viewer", "index.zh.html"), encoding="utf-8").read()
    for w in ("板材类型", "四线低阻过孔全测", "HDI 盲埋孔板", "0.15/(0.25/0.3) mm 过孔选项"):
        assert w in zh, w
    assert "Board type:" not in zh and "carry through vias under 0.3 mm drill" not in zh


def test_the_jlc_packs_are_the_release_outputs(design):
    """What is sent to 嘉立创 must be the release's own files. The SMT pair is compared byte for byte;
    the gerber archive by member name and CRC, because KiCad stamps every archive with the time it
    was written. A stale pack in jialichuang/ would otherwise ship the old copper."""
    import zipfile
    rel = os.path.join(model.ROOT, "fab", "release")
    if not os.path.isdir(rel):
        pytest.skip("fab/release is not present")
    checked = 0
    for b in design["boards"]:
        pack, src = os.path.join(model.ROOT, "jialichuang", b.slug), os.path.join(rel, b.slug)
        if not (os.path.isdir(pack) and os.path.isdir(src)):
            continue
        for ext in ("_JLC_BOM.csv", "_JLC_CPL.csv"):
            out = os.path.join(src, b.slug + ext)
            if os.path.exists(out):
                with open(os.path.join(pack, b.slug + ext), "rb") as a, open(out, "rb") as c:
                    assert a.read() == c.read(), (b.slug, ext)
                checked += 1
        out = os.path.join(src, b.slug + "_gerbers.zip")
        if os.path.exists(out):
            with zipfile.ZipFile(os.path.join(pack, b.slug + "_gerbers.zip")) as a, zipfile.ZipFile(out) as c:
                assert {i.filename: i.CRC for i in a.infolist()} == {i.filename: i.CRC for i in c.infolist()}, b.slug
            checked += 1
    assert checked >= len(design["boards"]), "every board's pack must have been compared"


def test_the_buyers_manual_counts_match_the_release(design):
    """The manual's tables are what the buyer types into 嘉立创's order form: layers, thickness, the
    vias to be filled and capped, and the SMT line and placement counts. They are compared with the
    same data the viewer uses and each release README's via table, so a regenerated board cannot
    leave the manual telling the buyer the wrong numbers."""
    rel = os.path.join(model.ROOT, "fab", "release")
    if not os.path.isdir(rel):
        pytest.skip("fab/release is not present")
    text = open(os.path.join(model.ROOT, "jialichuang", "用户手册.md"), encoding="utf-8").read()
    boards = {b["slug"]: b for b in gen.viewer_jlc(design["boards"])["boards"]}
    order = ["uno_capture", "uno_compute", "uno_som", "uno_adp_hdmi", "uno_adp_gmsl12", "uno_adp_gmsl"]
    filled = {s: sum(n for k, n in gen.release_vias(s) if "filled and capped" in k) for s in order}
    rows = {}
    for line in text.splitlines():
        for slug in order:
            if f"| `{slug}/` |" in line:                 # the table cell, not a prose mention
                rows[slug] = [c.strip() for c in line.strip().strip("|").split("|")]
    for slug in order:
        b, cells = boards[slug], rows[slug]
        assert cells[2].startswith(str(b["layers"])), (slug, cells)
        assert cells[3] == f"{b['thickness']:.1f} mm", (slug, cells)
        assert cells[4].startswith(str(filled[slug])), (slug, cells)
        assert f"{b['lines']} 行" in cells[5] and f"{b['placements']} 个位号" in cells[5], (slug, cells)

    def item(label):
        line = next(ln for ln in text.splitlines() if ln.startswith(f"| {label} |"))
        return [c.strip() for c in line.strip().strip("|").split("|")][1:]
    for slug, layers, thickness, via in zip(order, item("层数"), item("板厚"), item("需填孔盖帽的过孔")):
        assert layers.startswith(str(boards[slug]["layers"])), (slug, layers)
        assert thickness == f"{boards[slug]['thickness']:.1f} mm", (slug, thickness)
        assert via.startswith(str(filled[slug])), (slug, via)

    import csv
    for slug in order:                                   # section 7 is the SMT BOM, line for line
        path = os.path.join(model.ROOT, "jialichuang", slug, slug + "_JLC_BOM.csv")
        with open(path, encoding="utf-8") as f:
            lines = list(csv.DictReader(f))
        m = re.search(r"^### .*`" + slug + r"`）— (\d+) 行\s*$(.*?)(?=^### |^## |\Z)", text, re.M | re.S)
        assert m and int(m.group(1)) == len(lines), slug
        listed = []
        for line in m.group(2).splitlines():
            if line.startswith("| ") and not line.startswith("| 型号") and not line.startswith("|---"):
                cells = [c.strip() for c in line.strip().strip("|").split("|")]
                if len(cells) == 5:
                    listed.append((cells[0], cells[1], cells[2], int(cells[3]), cells[4].replace(" ", "")))
        want = [(r["Comment"], r["Footprint"], r["LCSC Part #"] or "**客供**",
                 len([x for x in r["Designator"].split(",") if x]), ",".join(x for x in r["Designator"].split(",") if x))
                for r in lines]
        assert sorted(listed) == sorted(want), slug


def test_the_release_via_table_is_read_out_of_the_readme(tmp_path, monkeypatch):
    rel = tmp_path / "fab" / "release" / "uno_x"
    rel.mkdir(parents=True)
    (rel / "README.md").write_text(
        "# x\n\n## Stack-up\n\n| Layer | Role | Thickness (mm) |\n|---|---|---|\n| F.Cu | signal, 1 oz | 0.035 |\n\n"
        "## Vias\n\n| Kind | Count |\n|---|---|\n"
        "| through, 0.25 mm land, filled and capped | 5 |\n"
        "| blind F.Cu to In3.Cu, 0.15 mm drill | 74 |\n\n## Files\n")
    monkeypatch.setattr(gen, "ROOT", str(tmp_path))
    assert gen.release_vias("uno_x") == [["through, 0.25 mm land, filled and capped", 5],
                                         ["blind F.Cu to In3.Cu, 0.15 mm drill", 74]]
    assert gen.release_vias("uno_missing") == []


def test_each_release_via_table_counts_every_physical_via():
    """The CAM README must not under- or over-count the drills the routed board contains."""
    order = ("uno_capture", "uno_compute", "uno_som", "uno_adp_hdmi", "uno_adp_gmsl12", "uno_adp_gmsl")
    for slug in order:
        rows = gen.release_vias(slug)
        assert rows, slug
        board = route.pcbnew.LoadBoard(os.path.join(model.ROOT, "routed", slug + ".kicad_pcb"))
        physical = sum(1 for item in board.GetTracks() if item.Type() == route.pcbnew.PCB_VIA_T)
        assert sum(count for _, count in rows) == physical, slug


def test_the_stack_up_states_one_ounce_copper():
    """35 um of copper is one ounce. The order sheet and the release README must say so: half an
    ounce would ask 嘉立创 for half the copper the stack-up and the impedance widths assume."""
    import model
    roles = [r for _, r, t in model.stackup(8, 1.6) if abs(t - model.CU_MM) < 1e-9]
    assert roles and all("1 oz" in r and "0.5 oz" not in r for r in roles)
    readme = open(os.path.join(model.ROOT, "fab", "release", "uno_compute", "README.md"), encoding="utf-8").read()
    assert "0.5 oz" not in readme and "1 oz" in readme


def test_the_viewer_has_a_jialichuang_tab_of_its_own():
    page = open(os.path.join(os.path.dirname(__file__), "..", "tools", "viewer_template.html"), encoding="utf-8").read()
    assert '["jlc", "JLCPCB", null]' in page
    assert '["build", "Build", ["bom", "cost"]]' in page


def test_the_viewer_has_a_manufacturing_preflight_dashboard():
    """The handoff viewer keeps a bilingual, persistent first-article checklist beside the JLCPCB
    order sheet, so the buyer can see machine evidence and human sign-offs in one place."""
    root = os.path.join(os.path.dirname(__file__), "..")
    template = open(os.path.join(root, "tools", "viewer_template.html"), encoding="utf-8").read()
    en = open(os.path.join(model.ROOT, "viewer", "index.html"), encoding="utf-8").read()
    zh = open(os.path.join(model.ROOT, "viewer", "index.zh.html"), encoding="utf-8").read()
    assert '["preflight","Manufacturing readiness"]' in template
    assert "function renderPreflight()" in template and "PREFLIGHT_TASKS" in template
    assert 'src="unoai-store.js"' in template and "unoStore.save" in template
    assert 'id="fresh"' in template and 'id="refresh"' in template and "generated_at" in template
    assert "Manufacturing readiness" in en and "制造就绪度" in zh
    assert "renderPreflight" in en and "renderPreflight" in zh


def test_the_site_copy_carries_the_order_files():
    text = open(os.path.join(os.path.dirname(__file__), "..", "Makefile"), encoding="utf-8").read()
    for pattern in ("jialichuang/*/*.zip", "jialichuang/*/*.csv", "jialichuang/*/*.md", "jialichuang/*.pdf",
                    "mechanical/*", "case/*.stl", "*/kicad/*.kicad_pcb", "routed/*.kicad_pcb", "viewer/layout/*.js"):
        assert pattern in text, pattern


def test_the_viewer_has_a_unified_downloads_tab():
    """One tab lists every downloadable file: the template carries the view, and the generated page
    names only files that exist on disk, with the mechanical STEP and DXF files among them."""
    page = open(os.path.join(os.path.dirname(__file__), "..", "tools", "viewer_template.html"), encoding="utf-8").read()
    assert '["files", "Downloads", null]' in page and "function renderFiles()" in page
    html = open(os.path.join(model.ROOT, "viewer", "index.html"), encoding="utf-8").read()
    data = json.JSONDecoder().raw_decode(html[html.index("const DATA = ") + len("const DATA = "):])[0]
    cats = {c["id"]: c for c in data["files"]}
    for c in data["files"]:                             # a file may show in two categories (a README, a report),
        paths = [f["path"] for s in c["sections"] for f in s["files"]]
        assert len(paths) == len(set(paths)), (c["id"], "a file is listed twice in one category")
    for p in [f["path"] for c in data["files"] for s in c["sections"] for f in s["files"]]:
        assert os.path.exists(os.path.join(model.ROOT, p)), p
    mech = [f["path"] for s in cats["mech"]["sections"] for f in s["files"]]
    for slug in SCHEMATIC_BOARDS:
        assert f"mechanical/{slug}.step" in mech, slug
        assert f"mechanical/{slug}-outline.dxf" in mech, slug
        assert f"mechanical/{slug}-outline.dwg" in mech, slug
    assert "mechanical/uno_case.step" in mech and "mechanical/uno_case_ai.step" in mech
    assert "mechanical/uno_case-outline.dwg" in mech and "mechanical/uno_case_ai-door.dwg" in mech
    assert "DWG" in cats["mech"]["note"]
    for group in ("sch", "route", "fab", "design", "case", "docs"):
        assert group in cats and cats[group]["sections"], group
    dsn = [f["path"] for s in cats["route"]["sections"] for f in s["files"]]
    for slug in SCHEMATIC_BOARDS:
        assert f"router/{slug}.dsn" in dsn, slug
        head = open(os.path.join(model.ROOT, "router", slug + ".dsn"), encoding="utf-8").read(200)
        assert head.startswith("(pcb "), slug
    docs = [f["path"] for s in cats["docs"]["sections"] for f in s["files"]]
    assert "EMC预测试计划.md" in docs and "量产差距清单.md" in docs and "首件打样方案.md" in docs
    assert "not a schematic" in cats["route"]["note"].lower()
    assert ".kicad_sch" in cats["sch"]["note"] and "svg" in cats["sch"]["note"].lower()
    # the page shows files as compact chips, with the per-sheet list folded into a details element
    assert "fileChip(" in page and "fdet" in page and "filerow" not in page


def test_markdown_conversion():
    """The viewer's Markdown subset: headings and a table of contents, tables, nested lists with
    check boxes, bold and inline code, with HTML in the text escaped."""
    html, toc = gen.md_html("# T\n\n## A\n\nText **bold** and `c<d`.\n\n| x | y |\n|---|---|\n| 1 | 2 |\n\n"
                            "- [ ] one\n  - two\n")
    assert html.startswith('<h2 class="mdh1">T</h2>')
    assert toc == [{"id": "s0", "t": "A"}]
    assert "<strong>bold</strong>" in html and "<code>c&lt;d</code>" in html
    table = '<div class="mdtable"><table><thead><tr><th>x</th><th>y</th></tr></thead><tbody>'
    assert table + "<tr><td>1</td><td>2</td></tr></tbody></table></div>" in html
    assert '<input type="checkbox" disabled>' in html
    assert "<ul><li><input" in html and "<ul><li>two</li></ul></li></ul>" in html


def test_the_viewer_renders_the_review_documents():
    """The three review documents are rendered into the viewer's Review docs tab: the English page
    carries the English editions under docs/en/, the Chinese page the Chinese originals; both are
    converted to HTML at generation time with a contents list and the Markdown download."""
    page = open(os.path.join(os.path.dirname(__file__), "..", "tools", "viewer_template.html"), encoding="utf-8").read()
    assert '["docs", "Review docs", null]' in page and "function renderDocs()" in page
    html = open(os.path.join(model.ROOT, "viewer", "index.html"), encoding="utf-8").read()
    data = json.JSONDecoder().raw_decode(html[html.index("const DATA = ") + len("const DATA = "):])[0]
    docs = data["docs"]
    assert [d["file"] for d in docs] == ["docs/en/production-gap-list.md", "docs/en/first-article-plan.md",
                                         "docs/en/emc-pretest-plan.md"]
    for d in docs:
        assert os.path.exists(os.path.join(model.ROOT, d["file"])), d["file"]
        assert d["html"].startswith("<h2") and d["toc"], d["id"]
    gap = {d["id"]: d for d in docs}["gap"]["html"]
    assert "<table>" in gap and "<strong>Mostly true.</strong>" in gap and "<code>si_report.md</code>" in gap
    assert "<code>&lt;board&gt;/kicad/</code>" in gap and "<ul><li>" in gap
    assert "JLCPCB" in gap and "嘉立创" not in gap
    first = {d["id"]: d for d in docs}["first"]["html"]
    assert first.count('type="checkbox"') >= 10
    emc = {d["id"]: d for d in docs}["emc"]["html"]
    assert "CISPR 25" in emc and "this is a plan, not a result" in emc and "<strong>" in emc


def test_the_viewer_has_an_open_issues_tab():
    """One tab gathers everything still open: the SI audit's findings by kind and board, read from
    si_report.md and checked against routed/si.csv; the pins left open by decision; the parts JLCPCB
    cannot supply; and the items only a fabricator, a bench or a person can close."""
    page = open(os.path.join(os.path.dirname(__file__), "..", "tools", "viewer_template.html"), encoding="utf-8").read()
    assert '["issues", "Open issues", null]' in page and "function renderIssues()" in page
    assert '["issues","Open issues"]' in page
    html = open(os.path.join(model.ROOT, "viewer", "index.html"), encoding="utf-8").read()
    data = json.JSONDecoder().raw_decode(html[html.index("const DATA = ") + len("const DATA = "):])[0]
    iss = data["issues"]
    # the audit totals are the report's, and the report agrees with the CSV the release gate sums
    report = open(os.path.join(model.ROOT, "si_report.md"), encoding="utf-8").read()
    m = re.search(r"\|\s*\*\*all\*\*\s*\|[^|]*\|[^|]*\|[^|]*\|[^|]*\|[^|]*\|\s*\*\*(\d+)\*\*\s*\|\s*\*\*(\d+)\*\*\s*\|"
                  r"\s*\*\*(\d+)\*\*", report)
    assert iss["si"]["total"] == dict(fail=int(m.group(1)), warn=int(m.group(2)), info=int(m.group(3)))
    rows = list(csv.DictReader(open(os.path.join(model.ROOT, "routed", "si.csv"))))
    assert iss["si"]["total"]["warn"] == sum(int(r["warn"] or 0) for r in rows)
    assert sum(k["warn"] for k in iss["si"]["kinds"]) == iss["si"]["total"]["warn"]
    codes = {k["code"]: k["warn"] for k in iss["si"]["kinds"]}
    # the 6-layer GMSL card (31 Dec 2026) took 1 STITCH and 2 VIA_ALONE warnings out of the totals
    assert codes["STITCH"] == 68 and codes["VIA_ALONE"] == 218 and all(k["what"] for k in iss["si"]["kinds"])
    assert len(iss["si"]["boards"]) == 6
    for b in iss["si"]["boards"]:
        assert sum(b["kinds"].values()) == b["warn"] + b["fail"], b["slug"]
    # the open pins are the CSV's rows, and the supply lines are the JLC data's attention list
    pins = list(csv.DictReader(open(os.path.join(model.ROOT, "open_pins.csv"))))
    assert sum(p["n"] for p in iss["open_pins"]) == len(pins)
    att = [a for b in data["jlc"]["boards"] for a in b["attention"]]
    short = [a["part"] for a in att if a["supply"] == "short"]
    assert len([a for a in att if a["supply"] == "consign"]) == 2 and len(short) == 1
    assert any("F32Q-1A7H1-11060" in x for x in short)
    # the external list names the things no file here can close, with the first-article check count
    ext = {x["what"]: x["detail"] for x in iss["external"]}
    assert len(ext) == len(gen.ISSUES_EXTERNAL) >= 8
    assert "customer-supplied" in ext["Consigned and short parts"] and "short line" in ext["Consigned and short parts"]
    assert "12 unticked items" in ext["First article"]


def test_every_open_pin_has_a_safe_policy_and_action():
    """NC pads are intentional only when the generator can state the production disposition."""
    pins = list(csv.DictReader(open(os.path.join(model.ROOT, "open_pins.csv"))))
    policy = list(csv.DictReader(open(os.path.join(model.ROOT, "open_pin_policy.csv"))))
    assert len(policy) == len(pins) == 694
    assert {r["policy"] for r in policy} <= {"datasheet_nc", "required_float", "unused_function", "optional_link"}
    assert all(r["production_action"].strip() for r in policy)
    assert sum(r["policy"] == "optional_link" for r in policy) == 1


def test_manufacturing_status_is_current_and_conservative():
    """The viewer distinguishes a current bare-board packet from a production-ready SMT build."""
    html = open(os.path.join(model.ROOT, "viewer", "index.html"), encoding="utf-8").read()
    data = json.JSONDecoder().raw_decode(html[html.index("const DATA = ") + len("const DATA = "):])[0]
    m = data["manufacturing"]
    assert m["generated_at"].endswith("+00:00") and m["stock_date"] == data["jlc"]["date"]
    assert m["bare_board_ready"] and m["released"] == m["total"] == 6
    assert m["assembly_blockers"] >= 3 and not m["assembly_ready"] and not m["production_ready"]
    assert {b["code"] for b in m["blockers"]} >= {"stock", "review", "cam", "first_article"}


def test_release_manifest_binds_each_packet_to_its_routed_source():
    """A release made from older copper is never counted as current by the viewer."""
    for slug in ("uno_capture", "uno_adp_hdmi", "uno_adp_gmsl", "uno_compute", "uno_adp_gmsl12", "uno_som"):
        record = gen.release_manifest(slug)
        assert record and record["source"] == f"routed/{slug}.kicad_pcb"
        assert len(record["source_sha256"]) == 64 and record["scope"] == "bare_board_fabrication"


def test_the_viewer_has_a_chinese_edition():
    """The viewer is published in English and Chinese from one template: the header switches between
    index.html and index.zh.html, the Chinese page carries Chinese labels and DATA, the English page
    keeps its English ones, and the values the script compares stay as generated on both."""
    root = os.path.join(os.path.dirname(__file__), "..")
    page = open(os.path.join(root, "tools", "viewer_template.html"), encoding="utf-8").read()
    assert 'id="lang" href="index.zh.html" title="切换到中文">中文</a>' in page
    en = open(os.path.join(model.ROOT, "viewer", "index.html"), encoding="utf-8").read()
    zh = open(os.path.join(model.ROOT, "viewer", "index.zh.html"), encoding="utf-8").read()
    assert '<html lang="en">' in en and '<html lang="zh-CN">' in zh
    assert '<title>UNO hardware viewer</title>' in en and '<title>UNO 硬件查看器</title>' in zh
    assert '<a class="lang" id="lang" href="index.zh.html"' in en
    assert '<a class="lang" id="lang" href="index.html" title="Switch to English">English</a>' in zh
    # tabs and views in both languages
    assert '["home","Overview"]' in en and '["home","总览"]' in zh
    assert '["bom","BOM and vendors"]' in en and '["bom","物料与供应商"]' in zh
    assert '["home", "Overview", null]' in en and '["home", "总览", null]' in zh
    assert '["build", "Build", ["bom", "cost"]]' in en and '["build", "物料与成本", ["bom", "cost"]]' in zh
    assert 'id="lang"' in en and en.count("index.zh.html") == 1
    # the DATA of both pages has the same shape; the Chinese one translates what is shown

    def data_of(html):
        return json.JSONDecoder().raw_decode(html[html.index("const DATA = ") + len("const DATA = "):])[0]
    de, dz = data_of(en), data_of(zh)
    assert de.keys() == dz.keys()
    assert de["boards"]["capture"]["name"] == "Capture board" and dz["boards"]["capture"]["name"] == "采集板"
    assert dz["system"]["arch"] == "Arm 64 位" and dz["issues"]["si"]["kinds"][0]["what"] != de["issues"]["si"]["kinds"][0]["what"]
    assert dz["bom"]["boards"]["uno_capture"][0]["function"] != de["bom"]["boards"]["uno_capture"][0]["function"]
    assert dz["files"][0]["title"] != de["files"][0]["title"]
    # values the script compares or keys on are not translated
    assert dz["pairs"][0]["state"] == de["pairs"][0]["state"] == "tuned"
    assert {p["side"] for b in dz["boards"].values() for p in b["parts"]} <= {"top", "bottom"}
    assert {p["kind"] for b in dz["boards"].values() for p in b["parts"]} <= {"ic", "conn", "pwr", "passive", "mod", "zone", "hole"}
    assert {r["supply"] for b in dz["jlc"]["boards"] for r in b["attention"]} <= {"consign", "short", "thin", "stock"}
    # jlc file names are keys (fileOf looks them up by name), so they are the same on both pages
    assert {f["what"] for b in dz["jlc"]["boards"] for f in b["files"]} == {f["what"] for b in de["jlc"]["boards"] for f in b["files"]}
    assert {b["lceda"] for b in dz["jlc"]["boards"]} == {b["lceda"] for b in de["jlc"]["boards"]}
    # the translation table matches the template: no dead keys, every attribute covered, valid ⟦N⟧
    table = viewer_zh.load_table()
    for s in table["str"]:
        assert s in page or s in en, s[:60]
    for s in table["text"]:
        assert s in page or s in en, s[:60]
    for s in table["data"]:
        assert s in json.dumps(de, ensure_ascii=False), s[:60]
    for kind in ("text", "attr"):
        for en_s, zh_s in table[kind].items():
            for m in re.finditer(r"⟦(\d+)⟧", zh_s):
                n = en_s.count("${")
                assert int(m.group(1)) < n, (kind, en_s[:60])
    assert all(s in zh for s in ("总览", "物料与供应商", "遗留问题", "嘉立创下单", "布线进度"))
    # every expression inside a tag or attribute comes back as code on the Chinese page (no placeholders left)
    assert "" not in zh and "" not in zh and "" not in zh and "" not in zh
    assert "index.zh.html" in open(os.path.join(root, "Makefile"), encoding="utf-8").read()
    # the English page's own text is English: the Chinese terms live in the translation table only
    for w in ("嘉立创", "评审文档", "遗留问题", "原理图", "沉金", "三阶", "客供料", "人民币"):
        assert w not in page, w
    assert "嘉立创" not in en.split("const DATA = ")[0]
    # the review documents: English editions on the English page, the Chinese originals on the Chinese page
    assert [d["file"] for d in dz["docs"]] == ["量产差距清单.md", "首件打样方案.md", "EMC预测试计划.md"]
    assert "属实" in dz["docs"][0]["html"] and "Mostly true" in de["docs"][0]["html"]
    # tuples in DATA (the system's io table) are translated too, and so are the JLC board names and pin reasons
    assert de["system"]["io"][0][0] == "Cameras" and dz["system"]["io"][0][0] == "摄像头"
    assert dz["jlc"]["boards"][0]["name"] == "采集板" and de["jlc"]["boards"][0]["name"] == "Capture board"
    assert dz["issues"]["open_pins"][0]["reasons"][0][0] != de["issues"]["open_pins"][0]["reasons"][0][0]
    # words the script compares stay out of the string table (tr() shows them); a translated "thin"
    # once turned the stock totals into NaN
    assert "thin" not in table["str"] and '"thin"' in table["code"]["const tr = s => s;"]
    assert 'sum("thin")' in zh and 'a.supply === "thin"' in zh and '["consign", "short", "thin"].indexOf' in zh
    assert 'sum("thin")' in en and 'a.supply === "thin"' in en


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js to parse the viewer's script")
def test_the_chinese_viewer_script_parses(tmp_path):
    html = open(os.path.join(model.ROOT, "viewer", "index.zh.html"), encoding="utf-8").read()
    script = re.search(r"<script>(.*)</script>", html, re.S).group(1)
    path = tmp_path / "viewer_zh.js"
    path.write_text(script, encoding="utf-8")
    run = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr


def test_the_mechanical_files_are_real_exports():
    """mechanical/ holds a STEP and an outline DXF and DWG for all six boards and STEP plus DXF and
    DWG outlines for the enclosure: STEP files are ISO-10303-21 with named solids, DXF files are
    AutoCAD text DXFs, DWG files are binary AutoCAD R2000 drawings (header AC1015)."""
    mech = os.path.join(model.ROOT, "mechanical")
    for slug in SCHEMATIC_BOARDS:
        step = open(os.path.join(mech, slug + ".step"), encoding="ascii", errors="replace").read(2000)
        assert "ISO-10303-21;" in step, slug
        dxf = open(os.path.join(mech, slug + "-outline.dxf"), encoding="ascii", errors="replace").read(4000)
        assert "SECTION" in dxf and "ENTITIES" in dxf, slug
        assert open(os.path.join(mech, slug + "-outline.dwg"), "rb").read(6) == b"AC1015", slug
    for case_name in ("uno_case", "uno_case_ai"):
        text = open(os.path.join(mech, case_name + ".step"), encoding="ascii", errors="replace").read()
        assert "ISO-10303-21;" in text and "MANIFOLD_SOLID_BREP" in text, case_name
        assert "SECTION" in open(os.path.join(mech, case_name + "-outline.dxf"), encoding="ascii", errors="replace").read(4000)
        assert open(os.path.join(mech, case_name + "-outline.dwg"), "rb").read(6) == b"AC1015", case_name
    # every DXF has a DWG beside it
    dxfs = sorted(f[:-4] for f in os.listdir(mech) if f.endswith(".dxf"))
    dwgs = sorted(f[:-4] for f in os.listdir(mech) if f.endswith(".dwg"))
    assert dxfs and dxfs == dwgs
    assert "DWG" in open(os.path.join(mech, "README.md"), encoding="utf-8").read()


def test_the_schematic_is_drawn_in_standard_style():
    """The generated sheets show pin names inside the symbols, draw supply nets as KiCad power
    symbols with one PWR_FLAG per net, and keep the no-connect crosses and net labels."""
    kdir = os.path.join(model.ROOT, "capture-board", "kicad")
    root = open(os.path.join(kdir, "uno_capture.kicad_sch"), encoding="utf-8").read()
    text = "".join(open(os.path.join(kdir, f), encoding="utf-8").read()
                   for f in re.findall(r'\(property "Sheetfile" "([^"]+)"', root))
    assert "(power global)" in text and "uno:PWR_FLAG" in text
    assert re.search(r'\(pin_names \(offset 0\.508\)\)', text), "box pin names must be shown"
    assert '(name "GND"' in text or '(name "VCAM"' in text, "pin names inside the box name the net"
    assert "(no_connect " in text and "(global_label " in text
    assert "(rectangle (start -2.54 1.016)" in text, "resistors are drawn as a rectangle"


# ---- BOM cost ----

def test_cost_prices_passives_but_never_guesses_an_ic():
    """A passive is bought by value and size, so a 10k 0201 resistor falls back to the typical 0201
    resistor price. An IC shares nothing with another IC: without its own row it must stay unpriced
    rather than inherit a neighbour's price and quietly move the total."""
    prices = {"resistor 0201": dict(usd=cost.Decimal("0.01"), qty="100", source="x", date="d", note=""),
              "TI TCXO": dict(usd=cost.Decimal("2.00"), qty="100", source="x", date="d", note="")}
    assert cost.price("10k 0201", "resistor", prices)[0]["usd"] == cost.Decimal("0.01")
    assert cost.price("TI TCXO", "ic", prices)[0]["usd"] == cost.Decimal("2.00")
    assert cost.price("TI OTHER", "ic", prices)[0] is None
    assert cost.price("47R 0402", "resistor", prices)[0] is None      # no 0402 row: not a 0201 price


def test_cost_list_is_well_formed():
    prices = cost.load()
    assert prices, "tools/prices.csv is missing or empty"
    for part, p in prices.items():
        assert p["usd"] >= 0, part
        assert p["date"], part                                        # an undated price cannot be trusted later
        assert p["source"] in ("DigiKey", "TI.com", "JLCPCB", "estimate"), part
        if p["source"] == "estimate":
            assert "NOT FOUND" in p["note"].upper() or "PLACEHOLDER" in p["note"].upper(), part


def test_viewer_bom_tracks_the_written_bom_files(design):
    """The viewer's BOM table must be the same lines the fabricator would read: same grouping, same
    quantity, same ordering, same footprint and fit flag, on every board."""
    import csv
    import tempfile
    boards = design["boards"]
    data = gen.viewer_bom(boards)
    root = gen.ROOT                                    # write_bom reads gen.ROOT, not kicad.ROOT
    gen.ROOT = tempfile.mkdtemp()
    try:
        for b in boards:
            os.makedirs(os.path.join(gen.ROOT, b.folder), exist_ok=True)
            gen.write_bom(b)
            written = list(csv.DictReader(open(os.path.join(gen.ROOT, b.folder, b.slug + "_bom.csv"))))
            seen = data["boards"][b.slug]
            by_refs = {" ".join(r["refs"]): r for r in seen}
            for w in written:                            # copper is deliberately not in the viewer's list
                if w["part"].startswith("test pad"):
                    continue
                v = by_refs[w["refs"]]
                assert int(w["qty"]) == v["qty"], (b.slug, w["refs"])
                assert w["part"] == v["part"] and w["footprint"] == v["footprint"]
                assert (w["fit"] != "") == v["dnp"], (b.slug, w["refs"], w["fit"], v["dnp"])
    finally:
        gen.ROOT = root                                # restored on gen, the module the test changed


def test_viewer_bom_flags_exactly_the_lines_the_analysis_calls_unready(design):
    """The orange status in the viewer and the 'Lines not ready to order' count in bom_analysis.md
    are the same number from the same function; a part going generic or a source becoming
    'to confirm' must move both."""
    import bom
    boards = design["boards"]
    data = gen.viewer_bom(boards)
    flagged = {(s, r["part"]) for s, rows in data["boards"].items() for r in rows if r["risk"]}
    expected = {(r["board"], r["part"]) for r in bom.lines(boards) if bom.risk(r)}
    assert flagged == expected
    # and the flag fires: a part with no maker and a part with an undrawn land are both refused,
    # so an empty result above means every line is genuinely orderable, not that the check is asleep
    probe = dict(key="U9", part="ACME X1", function="", source="", fp="Package_DFN_QFN:QFN-56-1EP_8x8mm_P0.5mm_EP5.6x5.6mm")
    assert "generic" in bom.risk(probe)
    probe["part"] = "TI TCAN1046AVDYYRQ1"
    probe["source"] = "land pattern not drawn: the stock land is the wrong variant"
    assert bom.risk(probe).startswith("land pattern not drawn")


def test_viewer_bom_vendor_rollup_matches_the_vendor_file(design):
    """Every chosen maker in vendors.csv appears in the viewer's roll-up with the same placement
    count, so a vendor cannot be dropped from the tab without being dropped from the file."""
    import bom
    import csv
    boards = design["boards"]
    data = gen.viewer_bom(boards)
    root = bom.ROOT                                   # bom.write() reads bom.ROOT, not kicad.ROOT
    bom.ROOT = __import__("tempfile").mkdtemp()
    try:
        bom.write(boards)
        rows = list(csv.DictReader(open(os.path.join(bom.ROOT, "vendors.csv"))))
    finally:
        bom.ROOT = root
    slugs = [b.slug for b in boards]
    per = {}
    for r in rows:
        if r["vendor"] == bom.NONE or r["selection"] != "chosen":
            continue
        per[r["vendor"]] = per.get(r["vendor"], 0) + sum(int(r["qty_" + s]) for s in slugs)
    got = {v["vendor"]: v["total"] for v in data["vendors"] if v["vendor"] != bom.NONE}
    assert got == per


def test_every_fitted_bom_line_has_a_price(design):
    """Unpriced lines are reported honestly, but a new part reaching a board without a price should
    be a test failure, not a quiet drop from the total."""
    boards = design["boards"]
    costed = cost.lines(cost.board_lines(boards), cost.load())
    missing = sorted({c["part"] for c in costed if c["usd"] is None})
    assert not missing, "no price in tools/prices.csv for: " + ", ".join(missing)
    per = cost.by_board(costed, boards)
    for slug, d in per.items():
        assert d["total"] == sum((c["ext"] for c in costed if c["board"] == slug), Decimal(0))
    assert all(d["placements"] > 0 for slug, d in per.items() if slug != "uno_compute")


# ---- fabrication release gate ----

def _routed(slug):
    path = os.path.join(model.ROOT, "routed", slug + ".kicad_pcb")
    if not os.path.exists(path):
        pytest.skip(f"{slug} has not been routed (make route)")
    return path


def test_placement_only_fab_files_cannot_be_mistaken_for_an_order(tmp_path):
    """fab/<board>/ is exported from the unrouted board. Every file a fabricator would read must
    carry the stamp in its name, and the notice must say where the real set is."""
    out = tmp_path / "uno_x"
    out.mkdir()
    for name in ("uno_x-F_Cu.gtl", "uno_x-PTH.drl", "uno_x-job.gbrjob", "uno_x.step", "drc.json"):
        (out / name).write_text("x")
    kicad._stamp_not_for_fabrication(str(out), "uno_x")
    names = sorted(os.listdir(out))
    assert "FAB-NOTICE.txt" in names and "drc.json" in names
    for name in names:
        if name not in ("FAB-NOTICE.txt", "drc.json"):
            assert kicad.STAMP in name, name
    assert "make release" in (out / "FAB-NOTICE.txt").read_text()
    kicad._stamp_not_for_fabrication(str(out), "uno_x")            # stamping twice changes nothing
    assert sorted(os.listdir(out)) == names


def test_release_gate_refuses_a_board_with_parts_still_to_place(monkeypatch, tmp_path):
    """A board whose description still lists a part as planned is not released, however clean its
    routed file: that part is copper that is missing. The compute board lists none now; with one
    put back, the same routed board is refused. Run on a copy, since a refusal removes the release."""
    import fab_release
    assert compute.PLANNED == []
    path = _routed("uno_compute")
    (tmp_path / "routed").mkdir()
    for ext in (".kicad_pcb", ".kicad_pro", ".kicad_dru"):
        if os.path.exists(path[:-10] + ext):
            shutil.copy(path[:-10] + ext, tmp_path / "routed" / ("uno_compute" + ext))
    monkeypatch.setattr(fab_release, "ROOT", str(tmp_path))
    monkeypatch.setattr(compute, "PLANNED", [("Supervisor", "window watchdog on the module's reset line", "not selected")])
    ok, msg = fab_release.release("uno_compute")
    assert not ok and "design incomplete: 1 planned parts" in msg
    assert not os.path.isdir(tmp_path / "fab" / "release" / "uno_compute")


def test_release_gate_dfm_checks_can_fail(monkeypatch):
    """A check that cannot fail proves nothing: tighten each limit past what the board has and the
    matching finding must appear; at the real limits the board is clean."""
    import fab_release
    import pcbnew
    board = pcbnew.LoadBoard(_routed("uno_compute"))
    assert fab_release.dfm(board) == []
    for name, value, kind in (("MIN_ANNULAR", 0.2, "annular"), ("MIN_PASTE", 0.5, "paste"),
                              ("MIN_EDGE", 5.0, "edge"), ("MIN_DRILL", 0.3, "drill"),
                              ("MIN_MASK_SLIVER", 0.5, "mask")):
        monkeypatch.setattr(fab_release, name, value)
        assert kind in {what for what, _ in fab_release.dfm(board)}, kind
        monkeypatch.undo()
    # A drill can wick solder from two adjacent pads even if its centre is between them.
    vc = next(v for v in board.GetTracks() if v.Type() == pcbnew.PCB_VIA_T
              and v.GetNetname() == "VCAM" and v.GetPosition() == pcbnew.VECTOR2I_MM(116.3, 115.5))
    vc.SetCappingMode(pcbnew.CAPPING_MODE_NOT_CAPPED)
    assert "via_in_pad" in {kind for kind, _ in fab_release.dfm(board)}


def test_hdi_release_rejects_wrong_drill_and_uncapped_shots():
    import fab_release
    import pcbnew
    board = pcbnew.LoadBoard(_routed("uno_som"))
    assert fab_release.dfm(board) == []
    shot = next(v for v in board.GetTracks() if v.Type() == pcbnew.PCB_VIA_T
                and v.GetViaType() == pcbnew.VIATYPE_MICROVIA)
    shot.SetDrill(pcbnew.FromMM(0.15))
    shot.SetCappingMode(pcbnew.CAPPING_MODE_NOT_CAPPED)
    issues = [msg for kind, msg in fab_release.dfm(board) if kind == "microvia"]
    assert any("laser drill" in msg for msg in issues)
    assert any("filled and capped" in msg for msg in issues)


def test_hdi_release_requires_each_laser_file(tmp_path):
    import fab_release
    import pcbnew
    import zipfile
    slug = "uno_capture"
    board = pcbnew.LoadBoard(_routed(slug))
    with zipfile.ZipFile(os.path.join(model.ROOT, "jialichuang", slug, slug + "_gerbers.zip")) as pack:
        pack.extractall(tmp_path)
    fab_release.check_plot(tmp_path, board, slug)
    laser = tmp_path / (slug + "-in2-in3.drl")
    laser.write_text(laser.read_text().replace("C0.100", "C0.125"))
    with pytest.raises(ValueError, match="bad laser hit"):
        fab_release.check_plot(tmp_path, board, slug)
    laser.unlink()
    with pytest.raises(ValueError, match="missing or unexpected drill span"):
        fab_release.check_plot(tmp_path, board, slug)


def test_release_gate_names_every_reason(monkeypatch, tmp_path):
    """An unrouted net, a rule violation and an unmatched pair each stop a release on their own."""
    import fab_release
    src = _routed("uno_compute")
    path = tmp_path / "routed" / "uno_compute.kicad_pcb"     # a copy: checking must not write into routed/
    path.parent.mkdir()
    path.write_bytes(open(src, "rb").read())
    for ext in (".kicad_pro", ".kicad_dru"):                 # the board's own rules travel with it
        if os.path.exists(src[:-10] + ext):
            (tmp_path / "routed" / ("uno_compute" + ext)).write_bytes(open(src[:-10] + ext, "rb").read())
    ok, reasons = fab_release.board_gates(str(path))
    still = list(reasons)                                    # what holds the routed board as it stands, if anything
    assert ok == (not reasons) and not any("pair X" in r for r in reasons)
    pairs = tmp_path / "routed" / "pairs.csv"
    pairs.write_text("board,pair,before_mm,after_mm,state\nuno_compute,X,1,1,not fully routed\n")
    monkeypatch.setattr(fab_release, "ROOT", str(tmp_path))
    ok, reasons = fab_release.board_gates(str(path))
    assert not ok and any("pair X" in r for r in reasons)
    monkeypatch.setattr(fab_release, "PAIR_WAIVERS", {"X": "test"})
    # the waiver takes exactly that reason away (the copy has its own pairs.csv, with X alone in it)
    assert fab_release.board_gates(str(path))[1] == [r for r in still if not r.startswith("pair ")]


# ---- the signal-integrity audit (tools/si_audit.py) on boards small enough to know the answer ----

def test_release_gate_refuses_a_board_with_an_audit_fail(monkeypatch, tmp_path):
    """A FAIL of the signal- and power-integrity audit stops a release; WARNs are counted and stop
    nothing. First the gate itself on a board with a known answer, then release() on a copy of a
    routed board with the audit's verdict put in its place."""
    import fab_release
    w = _si_width(50, False)
    board = _si_board(hole=(8.0, 2.0, 11.0, 18.0))
    _si_net(board, "GMSL0_COAX", [(2.0, 10.0), (18.0, 10.0)], w)
    assert fab_release.si_gate(board, "test")[0]["REF_VOID"] == 1              # the opening under the track
    board = _si_board()
    _si_net(board, "GMSL0_COAX", [(2.0, 10.0), (18.0, 10.0)], w * 1.15)        # 15 % wide: a WARN, no FAIL
    fails, warns = fab_release.si_gate(board, "test")
    assert fails == {} and warns >= 1
    path = _routed("uno_compute")
    (tmp_path / "routed").mkdir()
    for ext in (".kicad_pcb", ".kicad_pro", ".kicad_dru"):
        if os.path.exists(path[:-10] + ext):
            shutil.copy(path[:-10] + ext, tmp_path / "routed" / ("uno_compute" + ext))
    monkeypatch.setattr(fab_release, "ROOT", str(tmp_path))
    for name, passes in (("board_gates", lambda path: (True, [])), ("dfm", lambda board: []), ("bom_blockers", lambda slug: [])):
        monkeypatch.setattr(fab_release, name, passes)              # every other gate passes: the audit alone decides
    monkeypatch.setattr(fab_release, "si_gate", lambda board, slug: ({"Z": 2, "RAIL": 1}, 40))
    ok, msg = fab_release.release("uno_compute")
    assert not ok and msg.endswith("signal and power integrity (make si, si_report.md): 3 FAIL: RAIL 1, Z 2")
    assert not os.path.isdir(tmp_path / "fab" / "release" / "uno_compute")
    wrote = []
    monkeypatch.setattr(fab_release, "si_gate", lambda board, slug: ({}, 40))
    monkeypatch.setattr(fab_release.kicad, "fab_release", lambda slug, routed, layers, out=None: wrote.append(slug) or str(tmp_path))
    monkeypatch.setattr(fab_release, "jlc_order", lambda out, slug: [])    # the exporter is stubbed: no position file to cut down
    ok, msg = fab_release.release("uno_compute")
    assert ok and wrote == ["uno_compute"] and "40 audit warnings" in msg       # warnings are counted and stop nothing
    assert "no FAIL in it and 40 WARN" in (tmp_path / "README.md").read_text()


def _si_board(hole=None):
    """A 20 x 20 mm four-layer board of the GMSL card's build (1.0 mm) with a ground plane over the
    whole of In1 and In2, filled. `hole` (x0, y0, x1, y1) cuts an opening out of the In1 plane."""
    import pcbnew
    board = pcbnew.BOARD()
    board.SetCopperLayerCount(4)
    board.GetDesignSettings().SetBoardThickness(pcbnew.FromMM(1.0))
    for a, b in (((0, 0), (20, 0)), ((20, 0), (20, 20)), ((20, 20), (0, 20)), ((0, 20), (0, 0))):
        edge = pcbnew.PCB_SHAPE(board)
        edge.SetShape(pcbnew.SHAPE_T_SEGMENT)
        edge.SetStart(pcbnew.VECTOR2I(pcbnew.FromMM(a[0]), pcbnew.FromMM(a[1])))
        edge.SetEnd(pcbnew.VECTOR2I(pcbnew.FromMM(b[0]), pcbnew.FromMM(b[1])))
        edge.SetLayer(pcbnew.Edge_Cuts)
        board.Add(edge)
    gnd = pcbnew.NETINFO_ITEM(board, "GND")
    board.Add(gnd)
    for layer in (pcbnew.In1_Cu, pcbnew.In2_Cu):
        zone = pcbnew.ZONE(board)
        zone.SetLayer(layer)
        zone.SetNet(gnd)
        o = zone.Outline()
        o.NewOutline()
        for x, y in ((0, 0), (20, 0), (20, 20), (0, 20)):
            o.Append(pcbnew.FromMM(x), pcbnew.FromMM(y))
        if hole and layer == pcbnew.In1_Cu:
            o.NewHole()
            x0, y0, x1, y1 = hole
            for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
                o.Append(pcbnew.FromMM(x), pcbnew.FromMM(y), -1, 0)
        zone.SetMinThickness(pcbnew.FromMM(0.1))
        zone.SetLocalClearance(pcbnew.FromMM(0.1))
        board.Add(zone)
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    return board


def _si_net(board, name, points, width, layers=None, refs=None):
    """A net of SMD pads at its two ends and tracks through `points` (mm), on F.Cu unless `layers`
    names the layer of each piece; a via is placed wherever the layer changes. Each end pad is a
    footprint of its own, named by `refs`."""
    import pcbnew
    info = board.FindNet(name) or pcbnew.NETINFO_ITEM(board, name)
    board.Add(info)
    for n, (x, y) in enumerate((points[0], points[-1])):
        fp = pcbnew.FOOTPRINT(board)
        fp.SetReference(refs[n] if refs else f"J{len(board.GetFootprints()) + 1}")
        pad = pcbnew.PAD(fp)
        pad.SetNumber("1")
        pad.SetShape(pcbnew.PAD_SHAPE_RECT)
        pad.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
        pad.SetSize(pcbnew.VECTOR2I(pcbnew.FromMM(0.3), pcbnew.FromMM(0.3)))
        pad.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(x), pcbnew.FromMM(y)))
        ls = pcbnew.LSET()
        ls.AddLayer(pcbnew.F_Cu)
        pad.SetLayerSet(ls)
        pad.SetNet(info)
        fp.Add(pad)
        board.Add(fp)
    layers = layers or [pcbnew.F_Cu] * (len(points) - 1)
    for i, (a, b) in enumerate(zip(points, points[1:])):
        t = pcbnew.PCB_TRACK(board)
        t.SetStart(pcbnew.VECTOR2I(pcbnew.FromMM(a[0]), pcbnew.FromMM(a[1])))
        t.SetEnd(pcbnew.VECTOR2I(pcbnew.FromMM(b[0]), pcbnew.FromMM(b[1])))
        t.SetWidth(pcbnew.FromMM(width))
        t.SetLayer(layers[i])
        t.SetNet(info)
        board.Add(t)
        if i and layers[i] != layers[i - 1]:
            v = pcbnew.PCB_VIA(board)
            v.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(a[0]), pcbnew.FromMM(a[1])))
            v.SetWidth(pcbnew.FromMM(0.45))
            v.SetDrill(pcbnew.FromMM(0.2))
            v.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu)
            v.SetNet(info)
            board.Add(v)


def _si_width(target, pair):
    """The track width that gives `target` ohms by the audit's own formulas on the 4-layer build."""
    import si_audit
    h, er, gap = model.IMPEDANCE[4]
    lo, hi = 0.03, 1.0
    for _ in range(60):
        w = (lo + hi) / 2
        z = si_audit.z_microstrip(w, h, er) * (2 * si_audit.coupling_microstrip(gap, h) if pair else 1)
        lo, hi = (w, hi) if z > target else (lo, w)
    return lo


def _si_audit(board):
    import si_audit
    rows, findings = si_audit.audit_board(board, "test", (), rail_table={})
    return {r["name"]: r for r in rows}, findings


def _si_pair(board, base, y, gap, width, n_points=None):
    """A straight pair along x from 2 to 18 mm, P at y and N at y + width + gap."""
    _si_net(board, base + "_P", [(2.0, y), (18.0, y)], width)
    _si_net(board, base + "_N", n_points or [(2.0, y + width + gap), (18.0, y + width + gap)], width)


def test_si_microstrip_formula_is_the_one_sim_uses():
    """The audit's microstrip is tools/sim.py's z0 (both are model.z_microstrip with the 35 um copper),
    and its stripline reduces to the symmetric IPC-2141 form when the two planes are equally far."""
    import math
    import si_audit
    for w in (0.09, 0.134, 0.192, 0.3):
        for h, er in ((0.07, 4.2), (0.10, 4.2), (0.2, 3.8)):
            assert si_audit.z_microstrip(w, h, er) == pytest.approx(sim.z0(w, h, er), rel=1e-12)
            assert si_audit.z_microstrip(w, h, er) < si_audit.z_microstrip(w, h, er, 0.0)    # copper adds width
    assert sim.CU_T * 1e3 == pytest.approx(model.CU_MM)
    w, h, er, t = 0.1, 0.12, 4.2, 0.035
    b = 2 * h + t
    assert si_audit.z_stripline(w, h, h, er, t) == pytest.approx(60 / math.sqrt(er) * math.log(1.9 * b / (0.8 * w + t)))
    assert si_audit.z_stripline(w, h, 3 * h, er, t) > si_audit.z_stripline(w, h, h, er, t)    # a farther plane, a higher impedance
    # the two microstrip formulas agree to within 15 % at this board's widths
    assert abs(si_audit.z_hammerstad(0.192, 0.10, 4.2) / si_audit.z_microstrip(0.192, 0.10, 4.2) - 1) < 0.15


def test_sim_conductor_loss_is_in_metres():
    """sim.line_parameters takes millimetre widths: 0.192 mm of 35 um copper is 2.57 ohm/m at DC, and
    the audit's loss per millimetre is the same model."""
    import math
    import si_audit
    L, C, r, g = sim.line_parameters(0.192, 0.10, 4.2)
    assert float(r(0.0)) == pytest.approx(1 / (5.8e7 * 0.192e-3 * 35e-6), rel=1e-9)
    assert float(r(3e9)) > 10 * float(r(0.0))                            # skin effect at 3 GHz
    z = sim.z0(0.192, 0.10, 4.2)
    assert math.sqrt(L / C) == pytest.approx(z, rel=1e-9)
    alpha = si_audit.loss_db_per_mm(3e9, 0.192, z, sim.er_eff(0.192, 0.10, 4.2))
    assert alpha == pytest.approx(8.686 * (float(r(3e9)) / (2 * z) + float(g(3e9)) * z / 2) * 1e-3, rel=1e-6)


def test_si_audit_passes_a_clean_pair_and_flags_a_pair_routed_apart():
    """A pair side by side at the class gap, at the width the audit's formula gives 100 ohm, over
    an unbroken plane: nothing above INFO. The same pair 2 mm apart: uncoupled, two single-ended
    lines, about twice the single-ended impedance."""
    w = _si_width(100, True)
    gap = model.IMPEDANCE[4][2]
    board = _si_board()
    _si_pair(board, "CSI0_D0", 5.0, gap, w)
    rows, findings = _si_audit(board)
    bad = [f for f in findings if f["sev"] != "INFO" and f["code"] != "WIDTH"]
    assert bad == [], bad
    r = rows["CSI0_D0"]
    assert float(r["coupled_pct"]) > 95 and abs(float(r["z_dev_pct"])) < 3
    assert float(r["gap_min_mm"]) == pytest.approx(gap, abs=0.01)

    board = _si_board()
    _si_pair(board, "CSI0_D0", 5.0, 2.0, w)
    rows, findings = _si_audit(board)
    codes = {f["code"] for f in findings if f["sev"] != "INFO"}
    assert {"UNCOUPLED", "UNCOUPLED_RUN", "Z"} <= codes, codes
    r = rows["CSI0_D0"]
    assert float(r["coupled_pct"]) == 0 and float(r["uncoupled_run_mm"]) > 10
    import si_audit
    single = si_audit.z_microstrip(w, model.IMPEDANCE[4][0], model.IMPEDANCE[4][1])
    assert float(r["z_ohm"]) == pytest.approx(2 * single, rel=0.02) and float(r["z_dev_pct"]) > 10


def test_si_audit_reports_a_track_over_a_plane_opening():
    """A 50 ohm track over a 3 mm opening in the plane under it: about 3 mm reported over a void,
    a FAIL, and no split since the copper either side is one piece. Without the opening, nothing."""
    w = _si_width(50, False)
    board = _si_board(hole=(8.0, 2.0, 11.0, 18.0))
    _si_net(board, "GMSL0_COAX", [(2.0, 10.0), (18.0, 10.0)], w)
    rows, findings = _si_audit(board)
    voids = [f for f in findings if f["code"] == "REF_VOID"]
    assert len(voids) == 1 and voids[0]["sev"] == "FAIL", findings
    assert float(rows["GMSL0_COAX"]["void_run_mm"]) == pytest.approx(3.0 + 2 * 0.1, abs=0.4)  # plus the fill's clearance
    assert rows["GMSL0_COAX"]["splits"] == 0
    board = _si_board()
    _si_net(board, "GMSL0_COAX", [(2.0, 10.0), (18.0, 10.0)], w)
    rows, findings = _si_audit(board)
    # nothing: the 50 ohm width by the audit's formulas is the class width kicad.py writes
    assert [f["code"] for f in findings if f["sev"] != "INFO"] == []
    assert kicad.trace(50, 4) == pytest.approx(w, abs=0.001)


@pytest.mark.parametrize("scale, sign", [(1.2, -1), (0.8, 1)])
def test_si_audit_reports_a_wrong_width_with_the_sign_of_its_impedance_error(scale, sign):
    """A track 20 % wider than its 50 ohm width has a lower impedance, 20 % narrower a higher one:
    the width is reported, and the impedance error carries the right sign and size."""
    import si_audit
    w = _si_width(50, False) * scale
    board = _si_board()
    _si_net(board, "GMSL0_COAX", [(2.0, 10.0), (18.0, 10.0)], w)
    rows, findings = _si_audit(board)
    r = rows["GMSL0_COAX"]
    expect = si_audit.z_microstrip(w, model.IMPEDANCE[4][0], model.IMPEDANCE[4][1]) / 50 - 1
    assert sign * float(r["z_dev_pct"]) > 9 and float(r["z_dev_pct"]) == pytest.approx(expect * 100, abs=0.5)
    assert {"WIDTH", "Z"} <= {f["code"] for f in findings if f["sev"] != "INFO"}


def test_si_audit_reports_a_via_without_its_partner():
    """P drops to B.Cu and back for 4 mm while N stays on F.Cu: two vias on one side, none on the
    other, each reported alone, and the counts differ."""
    import pcbnew
    w = _si_width(100, True)
    gap = model.IMPEDANCE[4][2]
    board = _si_board()
    y = 5.0
    _si_net(board, "CSI0_D0_P", [(2.0, y), (8.0, y), (12.0, y), (18.0, y)], w, [pcbnew.F_Cu, pcbnew.B_Cu, pcbnew.F_Cu])
    _si_net(board, "CSI0_D0_N", [(2.0, y + w + gap), (18.0, y + w + gap)], w)
    rows, findings = _si_audit(board)
    r = rows["CSI0_D0"]
    assert (r["vias_p"], r["vias_n"], r["vias_unpaired"]) == (2, 0, 2)
    codes = [f["code"] for f in findings if f["sev"] != "INFO"]
    assert "VIA_COUNT" in codes and codes.count("VIA_ALONE") == 2
    # both through vias leave a stub: the pair uses F and B, so the stub is the copper beyond B: none
    assert float(r["stub_mm"]) == 0


def test_si_audit_rates_supply_copper_by_its_current():
    """A 0.25 mm outer track carries about 0.9 A for a 10 K rise by IPC-2221: 0.5 A on it passes and
    2 A fails with a wider track as the fix."""
    import si_audit
    assert si_audit.ampacity(0.25, True) == pytest.approx(0.875, rel=0.02)
    for amps, sev in ((0.5, "INFO"), (2.0, "FAIL")):
        board = _si_board()
        _si_net(board, "+5V", [(2.0, 10.0), (18.0, 10.0)], 0.25, refs=("J1", "U1"))
        rows, findings = si_audit.audit_board(board, "test", (), rail_table={"+5V": (amps, ["J"], ["U"], "test")})
        rail = [f for f in findings if f["code"] == "RAIL"]
        assert len(rail) == 1 and rail[0]["sev"] == sev, findings
    assert "widen the 0.25 mm neck" in rail[0]["fix"]


def _si_dumbbell(board, net, neck, layer=None):
    """Two 5 x 6 mm areas of `net` on F.Cu joined by a strip `neck` mm wide and 6 mm long, a pad of J1
    in the left one and of U1 in the right one, filled."""
    import pcbnew
    _si_net(board, net, [(4.0, 10.0), (16.0, 10.0)], 0.25, refs=("J1", "U1"))
    for t in list(board.GetTracks()):
        board.Remove(t)
    zone = pcbnew.ZONE(board)
    zone.SetLayer(layer or pcbnew.F_Cu)
    zone.SetNet(board.FindNet(net))
    o = zone.Outline()
    o.NewOutline()
    h = neck / 2
    for x, y in ((2, 7), (7, 7), (7, 10 - h), (13, 10 - h), (13, 7), (18, 7), (18, 13), (13, 13), (13, 10 + h), (7, 10 + h),
                 (7, 13), (2, 13)):
        o.Append(pcbnew.FromMM(x), pcbnew.FromMM(y))
    zone.SetPadConnection(pcbnew.ZONE_CONNECTION_FULL)
    zone.SetMinThickness(pcbnew.FromMM(0.1))
    zone.SetLocalClearance(pcbnew.FromMM(0.1))
    board.Add(zone)
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())


def test_si_audit_rates_the_neck_of_a_supply_area():
    """A drawn area is not wide enough by definition: two areas joined by a 0.3 mm strip carry what a
    0.3 mm track does. The cross-section is measured to within 5 %, 2 A through it fails with the
    strip named as the fix, and 0.5 A passes; the network the router sizes with still reads the area
    as whole copper."""
    import math
    import si_audit
    table = lambda amps: {"+5V": (amps, ["J"], ["U"], "test")}
    for amps, sev in ((0.5, "INFO"), (2.0, "FAIL")):
        board = _si_board()
        _si_dumbbell(board, "+5V", 0.3)
        view = si_audit.View(board, "test")
        flow = si_audit.rail_flow(view, "+5V", ["J"], ["U"], necks=True)
        assert [round(z[0], 2) for z in flow["zones"]] == [pytest.approx(0.3, rel=0.05)]
        assert flow["capacity"] == pytest.approx(si_audit.ampacity(flow["zones"][0][0], True))
        assert 7.0 <= flow["zones"][0][2] <= 13.0 and abs(flow["zones"][0][3] - 10.0) < 0.3      # on the strip
        assert math.isinf(si_audit.rail_flow(view, "+5V", ["J"], ["U"])["capacity"])
        rows, findings = si_audit.audit_board(board, "test", (), rail_table=table(amps))
        rail = [f for f in findings if f["code"] == "RAIL"]
        assert len(rail) == 1 and rail[0]["sev"] == sev, findings
    assert "F area" in rail[0]["fix"] and "cross-section" in rail[0]["text"]
    assert {r["name"]: r["zone_neck_mm"] for r in rows if r["kind"] == "power"}["+5V"] in ("0.29", "0.30", "0.31")


def test_si_audit_rates_each_branch_of_a_rail_for_its_share():
    """U1 feeds two connectors, J5 over a 1.0 mm track and J6 over a 0.15 mm one. Together they carry
    2 A, so the rail passes; but J6 has as many contacts as J5 and takes half, 1 A, which the 0.15 mm
    track does not carry: that branch fails and says it assumed the split by contacts. With the
    board's own budget of 0.2 A for J6 the branch passes and says the budget was used."""
    import si_audit
    board = _si_board()
    _si_net(board, "+5V", [(10.0, 10.0), (18.0, 10.0)], 1.0, refs=("U1", "J5"))
    _si_net(board, "+5V", [(10.0, 10.0), (2.0, 10.0)], 0.15, refs=("U1", "J6"))
    view = si_audit.View(board, "test")
    assert [(s, r, round(a, 2)) for s, r, a, _ in si_audit.rail_branches(view, "+5V", ["U"], ["J"])] == \
        [("load", "J5", 0.5), ("load", "J6", 0.5)]
    rows, findings = si_audit.audit_rail(view, "+5V", 2.0, ["U"], ["J"], "test")
    sev = {f["name"]: (f["code"], f["sev"]) for f in findings}
    assert sev["+5V"] == ("RAIL", "INFO")
    assert sev["+5V via J5"] == ("RAIL_BRANCH", "INFO") and sev["+5V via J6"] == ("RAIL_BRANCH", "FAIL")
    j6 = next(f for f in findings if f["name"] == "+5V via J6")
    assert "by contact conductance" in j6["text"] and "0.15 mm" in j6["fix"]
    assert [r["name"] for r in rows] == ["+5V", "+5V via J5", "+5V via J6"]
    _, findings = si_audit.audit_rail(view, "+5V", 2.0, ["U"], ["J"], "test", split={"J5": 1.8, "J6": 0.2})
    j6 = next(f for f in findings if f["name"] == "+5V via J6")
    assert j6["sev"] == "INFO" and "declared budget" in j6["text"]


def test_supply_copper_is_sized_for_its_current(tmp_path):
    """tools/route.py sizes a rail with the audit's own network and limits: a 0.25 mm track asked for
    2 A is widened until it heats by no more than route.RAIL_DT, and a single via asked for 1 A gets
    a second beside it. The audit then finds no FAIL, and KiCad's rule check nothing."""
    import pcbnew
    import si_audit
    board = _si_board()
    _si_net(board, "+5V", [(2.0, 10.0), (18.0, 10.0)], 0.25, refs=("J1", "U1"))
    _si_net(board, "VCAM", [(2.0, 5.0), (10.0, 5.0), (18.0, 5.0)], 1.0, layers=[pcbnew.F_Cu, pcbnew.B_Cu], refs=("J2", "U2"))
    for fp in board.GetFootprints():                       # the far pad of the two-layer rail is on the bottom
        if fp.GetReference() == "U2":
            ls = pcbnew.LSET()
            ls.AddLayer(pcbnew.B_Cu)
            fp.Pads()[0].SetLayerSet(ls)
    table = {"+5V": (2.0, ["J"], ["U"], "test"), "VCAM": (1.0, ["J"], ["U"], "test")}
    before = {f["name"]: f["sev"] for f in si_audit.audit_board(board, "test", (), rail_table=table)[1] if f["code"] == "RAIL"}
    assert before == {"+5V": "FAIL", "VCAM": "FAIL"}
    dst = str(tmp_path / "rails.kicad_pcb")                # with the 4-layer card's rules: its vias are legal there
    shutil.copy(os.path.join(model.ROOT, "camera-adapters", "kicad", "uno_adp_gmsl.kicad_pro"), dst[:-10] + ".kicad_pro")
    pcbnew.SaveBoard(dst, board)
    before_rules = route.rule_errors(dst)                 # the fixture's own copper: the rails may add nothing
    done = {net: (first, last, need) for net, _, first, last, need in route.reinforce_rails(board, "test", dst, table)}
    assert done["+5V"][0] == pytest.approx(si_audit.ampacity(0.25, True)) and done["+5V"][1] >= done["+5V"][2]
    assert done["VCAM"][0] == pytest.approx(si_audit.via_ampacity(0.2)) and done["VCAM"][1] >= done["VCAM"][2]
    assert done["+5V"][2] == pytest.approx(2.0 / (route.RAIL_DT / si_audit.POWER_DT_WARN) ** 0.44)
    assert sum(t.Type() == pcbnew.PCB_VIA_T for t in board.GetTracks()) == 2
    after = [f for f in si_audit.audit_board(pcbnew.LoadBoard(dst), "test", (), rail_table=table)[1] if f["code"] == "RAIL"]
    assert {f["name"] for f in after} == {"+5V", "VCAM"} and all(f["sev"] != "FAIL" for f in after)
    assert set(route.rule_errors(dst)) <= set(before_rules)      # nothing new; what was there may be cleared


def test_a_rail_is_sized_branch_by_branch(tmp_path):
    """The audit rates each branch of a rail on its own (test_si_audit_rates_each_branch_of_a_rail_for_its_share);
    the sizing does too. U1 feeds J5 over a 1.0 mm track and J6 over a 0.15 mm one: the rail together
    carries its 2 A, so sizing the rail alone changes nothing, but J6's half of 1 A does not fit the
    0.15 mm track and the sizing widens that track until the branch heats by no more than route.RAIL_DT."""
    import pcbnew
    import si_audit
    board = _si_board()
    _si_net(board, "+5V", [(10.0, 10.0), (18.0, 10.0)], 1.0, refs=("U1", "J5"))
    _si_net(board, "+5V", [(10.0, 10.0), (2.0, 10.0)], 0.15, refs=("U1", "J6"))
    table = {"+5V": (2.0, ["U"], ["J"], "test")}
    dst = str(tmp_path / "branches.kicad_pcb")
    shutil.copy(os.path.join(model.ROOT, "camera-adapters", "kicad", "uno_adp_gmsl.kicad_pro"), dst[:-10] + ".kicad_pro")
    pcbnew.SaveBoard(dst, board)
    before_rules = route.rule_errors(dst)
    assert any(f["code"] == "RAIL_BRANCH" and f["sev"] == "FAIL"
               for f in si_audit.audit_board(board, "test", (), rail_table=table)[1])
    done = {name: (first, last, need) for name, _, first, last, need in route.reinforce_rails(board, "test", dst, table)}
    assert "+5V via J6" in done and done["+5V via J6"][1] >= done["+5V via J6"][2]
    after = [f for f in si_audit.audit_board(pcbnew.LoadBoard(dst), "test", (), rail_table=table)[1]
             if f["code"] == "RAIL_BRANCH"]
    assert after and all(f["sev"] != "FAIL" for f in after)
    assert set(route.rule_errors(dst)) <= set(before_rules)


def test_supply_pour_has_no_neck_below_what_the_rail_needs():
    """A rail poured as copper: one area per signal layer it has a track on, never on a plane layer, and
    its minimum width is the track width that carries the rail's whole current there, so the audit's
    reading of pour copper as wide enough holds."""
    import math
    import pcbnew
    import si_audit
    board = _si_board()
    _si_net(board, "+5V", [(2.0, 10.0), (18.0, 10.0)], 0.25, refs=("J1", "U1"))
    need = si_audit.rail_need(2.0, route.RAIL_DT)
    zones = route.flood_rail(board, "+5V", si_audit.View(board, "test"), need, {"In1.Cu": "GND", "In2.Cu": "GND"})
    assert [z.GetLayer() for z in zones] == [pcbnew.F_Cu] and zones[0].GetNetname() == "+5V"
    width = zones[0].GetMinThickness() / 1e6
    assert width == pytest.approx(route._rail_width(need, True)) and si_audit.ampacity(width, True) >= need
    assert route._rail_width(need, False) > 2 * width                           # an inner layer needs far more
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    flow = si_audit.rail_flow(si_audit.View(board, "test"), "+5V", ["J"], ["U"])
    assert math.isinf(flow["capacity"]) or flow["capacity"] > 1e6


def test_class_widths_follow_the_layer_and_its_planes():
    """Each impedance class gets a width per signal layer from the stack-up and the board's planes, by
    the forms the audit measures with; a plane layer gets none; the rules file and the autorouter's
    file carry them."""
    import pcbnew
    planes = model.PLANES["uno_adp_hdmi"]
    widths = kicad.class_widths(8, 1.0, planes)
    stack = model.Stack(8, 1.0)
    idx = {stack.names.index(n) for n in planes}
    for cls, target, pair in (("MIPI_100R", 100, True), ("GMSL_50R", 50, False), ("PCIE_85R", 85, True)):
        assert set(widths[cls]) == set(stack.names) - set(planes)
        for layer, w in widths[cls].items():
            z = kicad.layer_impedance(w, pair, stack, stack.names.index(layer), idx)
            assert z == pytest.approx(target, rel=0.02) or w == kicad.RULES[8][0], (cls, layer, w, z)
        assert widths[cls]["In3.Cu"] > widths[cls]["In2.Cu"]                 # further from its planes, so wider
    assert stack.line(3, 0.2, 1, 6)[2] == "stripline" and stack.line(0, 0.2, None, 1)[2] == "microstrip"
    # a layer whose only plane lies beyond a signal layer gets no width: nothing there sets an impedance
    # (the 8-layer capture build's In6 and B.Cu under In4; the 10-layer one's B.Cu under In7)
    two = {"In1.Cu": "GND", "In4.Cu": "GND"}
    assert set(kicad.class_widths(8, 1.0, two)["GMSL_50R"]) == {"F.Cu", "In2.Cu", "In3.Cu", "In5.Cu"}
    assert kicad.trace(100, 8, True, "B.Cu", two, 1.0) is None
    # the capture board: ten layers, 1.2 mm, three ground planes, every routing layer but B.Cu beside one.
    # Its 100 ohm pairs are inside the audit's 10 % at the minimum track, with the 0.15 mm gap of that build.
    cap_planes, cap = model.PLANES["uno_capture"], model.Stack(10, model.PCB["uno_capture"])
    assert cap_planes == {"In1.Cu": "GND", "In4.Cu": "GND", "In7.Cu": "GND"} and model.PCB["uno_capture"] == 1.2
    assert cap.total == pytest.approx(1.2, abs=0.001) and cap.gap(1, 2) == pytest.approx(0.1014, abs=0.001)
    mipi = kicad.class_widths(10, 1.2, cap_planes, kicad.rules("uno_capture", 10)[0])["MIPI_100R"]
    assert set(mipi) == {"F.Cu", "In2.Cu", "In3.Cu", "In5.Cu", "In6.Cu", "In8.Cu"}
    for layer, w in mipi.items():
        z = kicad.layer_impedance(w, True, cap, cap.names.index(layer), {1, 4, 7})
        assert w >= kicad.rules("uno_capture", 10)[0] and abs(z / 100 - 1) < 0.05, (layer, w, z)
    assert model.IMPEDANCE[10][2] == 0.15 and kicad.rules("uno_capture", 10)[:2] == kicad.rules("uno_som", 8)[:2]
    assert kicad.rules("uno_compute", 8) == kicad.rules("uno_adp_hdmi", 8)
    assert kicad.trace(100, 8, True, "In3.Cu", planes, 1.0)                      # between two planes, though next to neither
    rules = "\n".join(kicad.width_rules(8, 1.0, planes))
    assert "A.NetClass == 'MIPI_100R' && A.Layer == 'In3.Cu'" in rules
    assert (f"(constraint track_width (min {kicad.rules('uno_adp_hdmi', 8)[0]:g}mm) "
            f"(opt {widths['MIPI_100R']['In3.Cu']:g}mm))") in rules
    dsn = ("(layer F.Cu\n      (type signal)\n)(layer In1.Cu\n      (type signal)\n)(layer In3.Cu\n      (type signal)\n)"
           "(class MIPI_100R A_P A_N\n (circuit (use_via v))\n (rule\n (width 75)\n (clearance 75)\n )\n )")
    out = route.dsn_rules(dsn, {"In1.Cu": "GND"}, {"MIPI_100R": {"F.Cu": 0.075, "In3.Cu": 0.142}, "USB_90R": {"F.Cu": 0.086}})
    assert "(layer In1.Cu\n      (type power)" in out and "(layer In3.Cu\n      (type signal)" in out
    assert "(layer_rule In3.Cu\n        (rule (width 142))" in out and "layer_rule F.Cu" not in out
    with pytest.raises(SystemExit):
        route.dsn_rules(dsn, {"In6.Cu": "GND"}, {})
    assert pcbnew.F_Cu not in {route.BOARDS[b][1].get("F.Cu") for b in route.BOARDS}


def test_maze_search_runs_no_track_on_a_plane_layer():
    """A plane layer is not a routing layer: with the only way round on one, the search says there is
    no path. A stub may use it within a stated distance of the two ends, and no further."""
    import pcbnew
    import maze
    ends = ((8.0, 10.0, [pcbnew.F_Cu]), (12.0, 10.0, [pcbnew.F_Cu]))
    board, rules = _maze_board([pcbnew.F_Cu])
    assert maze.find(board, "SIG", ends[0], ends[1], 0.09, rules, set(), route)
    assert maze.find(board, "SIG", ends[0], ends[1], 0.09, rules, {pcbnew.B_Cu}, route) is None
    assert maze.find(board, "SIG", ends[0], ends[1], 0.09, rules, {pcbnew.B_Cu}, route, plane_stub=1.5) is None   # the wall is 2 mm off
    path = maze.find(board, "SIG", ends[0], ends[1], 0.09, rules, {pcbnew.B_Cu}, route, plane_stub=3.0)
    assert path and all(min(abs(p[0] - 8.0), abs(p[0] - 12.0)) <= 3.0 for p in path if p[2] == pcbnew.B_Cu)
    # a width per layer: each piece is drawn at its own layer's
    path = maze.find(board, "SIG", ends[0], ends[1], {pcbnew.F_Cu: 0.09, pcbnew.B_Cu: 0.15}, rules, set(), route)
    maze.draw(board, "SIG", path, {pcbnew.F_Cu: 0.09, pcbnew.B_Cu: 0.15}, rules, route)
    drawn = {(t.GetLayer(), round(t.GetWidth() / 1e6, 3)) for t in board.GetTracks()
             if t.Type() == pcbnew.PCB_TRACE_T and t.GetNetname() == "SIG"}
    assert drawn == {(pcbnew.F_Cu, 0.09), (pcbnew.B_Cu, 0.15)}


def test_pair_is_split_from_its_centre_line():
    """The two sides of a coupled pair from one centre line: parallel at width + gap, the left side
    staying left through a layer change, where each side gets its own via a pitch apart."""
    import math
    import pcbnew
    import maze
    F, B = pcbnew.F_Cu, pcbnew.B_Cu
    path = [(0.0, 0.0, F), (2.0, 0.0, F), (5.0, 0.0, F), (5.0, 0.0, B), (5.0, 5.0, B)]
    (lt, lv, ltips), (rt, rv, rtips) = maze.split_pair(path, {F: 0.1, B: 0.2}, 0.15, 0.56)
    assert lt[0] == (F, (0.0, 0.125), (5.0, 0.125), 0.1) and rt[0] == (F, (0.0, -0.125), (5.0, -0.125), 0.1)
    assert lv == [(5.0, 0.28)] and rv == [(5.0, -0.28)]                       # across the line, a pitch apart
    assert math.dist(lv[0], rv[0]) == pytest.approx(0.56)
    assert lt[-1][0] == B and lt[-1][3] == 0.2 and lt[-1][1][0] == pytest.approx(5.0 - 0.175) and lt[-1][2][1] == 5.0
    assert rt[-1][1][0] == pytest.approx(5.0 + 0.175)                           # the wider layer's own half-pitch
    assert ltips == ((0.0, 0.125, F), (lt[-1][2][0], 5.0, B)) and rtips[0] == (0.0, -0.125, F)
    off, _ = maze._offset([(0.0, 0.0), (5.0, 0.0), (10.0, 5.0)], 0.2)           # a 45 degree corner keeps the distance
    assert route._seg_pt((0.0, 0.0), (5.0, 0.0), off[1]) == pytest.approx(0.2, abs=1e-9)
    assert route._seg_pt((5.0, 0.0), (10.0, 5.0), off[1]) == pytest.approx(0.2, abs=1e-9)
    # a centre line that changes layer at its last point, or its first: the two vias are that end of
    # the two sides, on the layer it changes to (the capture board's pairs reach J2's breakout so)
    path = [(0.0, 0.0, F), (5.0, 0.0, F), (5.0, 0.0, B)]
    (lt, lv, ltips), (rt, rv, rtips) = maze.split_pair(path, 0.1, 0.15, 0.56)
    assert lv == [(5.0, 0.28)] and rv == [(5.0, -0.28)] and ltips[1] == (5.0, 0.28, B) and rtips[1] == (5.0, -0.28, B)
    assert lt[-1] == (F, (5.0, 0.125), (5.0, 0.28), 0.1) and ltips[0] == (0.0, 0.125, F)
    assert maze.pair_changes(path) == [(F, B)] and maze.pair_changes([(0.0, 0.0, B)] + path) == [(B, F), (F, B)]
    (lt, lv, ltips), _ = maze.split_pair([(0.0, 0.0, B)] + path, 0.1, 0.15, 0.56)
    assert lv == [(0.0, 0.28), (5.0, 0.28)] and ltips[0] == (0.0, 0.28, B) and lt[0] == (F, (0.0, 0.28), (0.0, 0.125), 0.1)


def test_pair_is_routed_coupled_between_its_breakouts(tmp_path):
    """route.couple_pairs on a board with one pair and nothing else: both sides at the class width,
    side by side over most of their length, locked for the autorouter, rule check clean; the audit
    reads it as coupled and inside its impedance target."""
    import pcbnew
    import si_audit
    board = _si_board()
    for name, y in (("CSI9_P", 9.8), ("CSI9_N", 10.3)):
        _si_net(board, name, [(3.0, y), (17.0, y)], 0.09)
    for t in list(board.GetTracks()):
        board.Remove(t)
    dst = str(tmp_path / "uno_adp_gmsl.kicad_pcb")
    pcbnew.SaveBoard(dst[:-10] + ".bare.kicad_pcb", board)          # then under its name, so its project is read fresh
    shutil.copy(dst[:-10] + ".bare.kicad_pcb", dst)
    shutil.copy(os.path.join(model.ROOT, "camera-adapters", "kicad", "uno_adp_gmsl.kicad_pro"), dst[:-10] + ".kicad_pro")
    board = pcbnew.LoadBoard(dst)
    before_rules = route.rule_errors(dst)                 # the fixture's own zones: the pair may add nothing
    route._WIDTHS[dst] = route.class_widths(board, "uno_adp_gmsl")
    done, left = route.couple_pairs(board, "uno_adp_gmsl", dst, model.PLANES["uno_adp_gmsl"], lock=True)
    assert (done, left) == (["CSI9"], [])
    tracks = [t for t in board.GetTracks() if t.Type() == pcbnew.PCB_TRACE_T]
    assert tracks and all(t.IsLocked() for t in tracks)
    assert set(route.rule_errors(dst)) <= set(before_rules)      # nothing new; what was there may be cleared
    rows, findings = si_audit.audit_board(pcbnew.LoadBoard(dst), "uno_adp_gmsl", (), rail_table={})
    row = [r for r in rows if r["name"] == "CSI9"][0]
    assert float(row["coupled_pct"]) >= 80 and abs(float(row["z_dev_pct"])) < 10, row
    assert not [f for f in findings if f["sev"] == "FAIL"], findings


def test_a_pair_with_an_esd_tap_couples_and_joins_the_tap(tmp_path):
    """A pair's side may carry a third pad: the USB TX pair's series capacitor pin or an ESD array's
    tap. The two pads farthest apart are the pair's ends, and the tap is joined to the coupled run by
    the maze search, so every pad of both nets ends up on the one piece and the pair still reads as
    coupled. Without the tap of the ESD array the coupler refused every pair whose net was not exactly
    two pads, and the router laid such a pair as two single lines (USBC_TX1, 113 ohm on compute)."""
    import pcbnew
    import si_audit
    board = _si_board()
    for name, y in (("CSI9_P", 9.8), ("CSI9_N", 10.3)):
        _si_net(board, name, [(3.0, y), (17.0, y)], 0.09)
        fp = pcbnew.FOOTPRINT(board)
        fp.SetReference("D9" if name.endswith("_P") else "D10")
        pad = pcbnew.PAD(fp)
        pad.SetNumber("1")
        pad.SetShape(pcbnew.PAD_SHAPE_RECT)
        pad.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
        pad.SetSize(pcbnew.VECTOR2I(pcbnew.FromMM(0.3), pcbnew.FromMM(0.3)))
        pad.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(10.0), pcbnew.FromMM(y + 1.2)))
        ls = pcbnew.LSET()
        ls.AddLayer(pcbnew.F_Cu)
        pad.SetLayerSet(ls)
        pad.SetNet(board.FindNet(name))
        fp.Add(pad)
        board.Add(fp)
    for t in list(board.GetTracks()):
        board.Remove(t)
    dst = str(tmp_path / "uno_adp_gmsl.kicad_pcb")
    pcbnew.SaveBoard(dst[:-10] + ".bare.kicad_pcb", board)          # then under its name, so its project is read fresh
    shutil.copy(dst[:-10] + ".bare.kicad_pcb", dst)
    shutil.copy(os.path.join(model.ROOT, "camera-adapters", "kicad", "uno_adp_gmsl.kicad_pro"), dst[:-10] + ".kicad_pro")
    board = pcbnew.LoadBoard(dst)
    before_rules = route.rule_errors(dst)
    route._WIDTHS[dst] = route.class_widths(board, "uno_adp_gmsl")
    done, left = route.couple_pairs(board, "uno_adp_gmsl", dst, model.PLANES["uno_adp_gmsl"], lock=True)
    assert (done, left) == (["CSI9"], [])
    assert route._gap(board, "CSI9_P") is None and route._gap(board, "CSI9_N") is None
    assert set(route.rule_errors(dst)) <= set(before_rules)
    rows, findings = si_audit.audit_board(pcbnew.LoadBoard(dst), "uno_adp_gmsl", (), rail_table={})
    row = [r for r in rows if r["name"] == "CSI9"][0]
    assert float(row["coupled_pct"]) >= 80 and abs(float(row["z_dev_pct"])) < 10, row
    assert not [f for f in findings if f["sev"] == "FAIL"], findings


def test_pairs_keep_to_the_layers_beside_a_ground_plane():
    """The capture board has six routing layers and two ground planes: a pair runs on the four layers
    next to a plane. The pair search prices the other two, the autorouter is told the list, and a
    board whose signal layers all lie beside ground is told nothing."""
    import pcbnew
    import maze
    eight = pcbnew.BOARD()
    eight.SetCopperLayerCount(8)
    ids = lambda board, *names: {board.GetLayerID(n) for n in names}
    assert route.pair_layers(eight, {"In1.Cu": "GND", "In4.Cu": "GND"}) == ids(eight, "F.Cu", "In2.Cu", "In3.Cu", "In5.Cu")
    assert route.pair_layers(eight, {"In1.Cu": "GND", "In4.Cu": "+5V", "In6.Cu": "GND"}) == ids(eight, "F.Cu", "In2.Cu", "In5.Cu", "B.Cu")
    assert len(route.pair_layers(eight, {})) == 8                       # no plane at all: nothing to prefer
    board = _si_board()
    assert route.pair_layers(board, model.PLANES["uno_adp_gmsl"]) == {pcbnew.F_Cu, pcbnew.B_Cu}
    assert "uno_capture" in route.PAIR_BOARDS and route.PAIR_SPACE["uno_capture"] > model.IMPEDANCE[10][2]
    ten = pcbnew.BOARD()
    ten.SetCopperLayerCount(10)
    assert route.pair_layers(ten, model.PLANES["uno_capture"]) == ids(ten, "F.Cu", "In2.Cu", "In3.Cu", "In5.Cu", "In6.Cu", "In8.Cu")
    # the HDMI card's pairs are laid coupled too, before its plane vias, in name order; the boards that
    # did not release that way are left to the autorouter at a lone line's width
    assert "uno_adp_hdmi" in route.PAIR_BOARDS and "uno_adp_hdmi" in route.PAIRS_BEFORE_PLANE_VIAS
    assert "uno_adp_hdmi" not in route.PAIR_SHORT_FIRST
    assert not {"uno_som", "uno_adp_gmsl12", "uno_compute"} & set(route.PAIR_BOARDS)
    # the search: 14 mm on a layer that costs six times as much is left for the other layer and two via pairs
    rules = route.FOUR_LAYER
    ends = ((3.0, 10.0, pcbnew.F_Cu), (17.0, 10.0, pcbnew.F_Cu))
    plain = maze.find_pair(board, ("A_P", "A_N"), ends[0], ends[1], 0.09, 0.15, rules, {pcbnew.In1_Cu, pcbnew.In2_Cu}, route)
    dear = maze.find_pair(board, ("A_P", "A_N"), ends[0], ends[1], 0.09, 0.15, rules, {pcbnew.In1_Cu, pcbnew.In2_Cu}, route,
                          layer_cost={pcbnew.F_Cu: route.PAIR_OFF_PLANE})
    assert {p[2] for p in plain} == {pcbnew.F_Cu}
    on_b = [p for p in dear if p[2] == pcbnew.B_Cu]
    assert dear[0][2] == dear[-1][2] == pcbnew.F_Cu and max(p[0] for p in on_b) - min(p[0] for p in on_b) > 8.0
    # the autorouter's file
    dsn = ("(layer F.Cu\n      (type signal)\n)(layer In1.Cu\n      (type signal)\n)(layer In3.Cu\n      (type signal)\n)"
           "(class MIPI_100R A_P A_N\n (circuit (use_via v))\n (rule\n (width 75)\n (clearance 75)\n )\n )")
    out = route.dsn_rules(dsn, {"In1.Cu": "GND"}, {}, {"MIPI_100R": ["F.Cu"], "USB_90R": ["F.Cu"]})
    assert "(circuit (use_layer F.Cu)\n        (use_via v))" in out
    assert "use_layer" not in route.dsn_rules(dsn, {"In1.Cu": "GND"}, {}, {"MIPI_100R": ["F.Cu", "In3.Cu"]})
    assert "use_layer" not in route.dsn_rules(dsn, {"In1.Cu": "GND"}, {})


def test_the_specctra_files_sit_in_one_folder():
    """The router's Specctra export of every board goes to router/, one folder apart from the routed
    boards, so all the .dsn files are found together; it is not the schematic folder."""
    assert route.dsn_path("uno_capture") == os.path.join(route.ROOT, "router", "uno_capture.dsn")
    for slug in route.BOARDS:
        assert os.path.dirname(route.dsn_path(slug)) == os.path.join(route.ROOT, "router")
        path = route.dsn_path(slug)
        assert os.path.exists(path), path                    # tracked, so the viewer can offer the download
        assert open(path, encoding="utf-8").read(5) == "(pcb "


def test_the_router_is_not_given_vias_of_a_net_it_is_not_told_of(monkeypatch):
    """A net whose every pad a supply area connects has no pad in the router's copy; KiCad's export then
    writes its vias and not the net, and Freerouting stalls. Such vias become keep-outs in the copy,
    a file that still names an undeclared net is refused, and a router that sits idle is stopped."""
    import time
    import pcbnew
    board = _si_board()
    _si_net(board, "VCAM", [(5.0, 5.0), (15.0, 5.0)], 0.2)
    _si_net(board, "SIG", [(5.0, 15.0), (15.0, 15.0)], 0.2)
    for name, y in (("VCAM", 5.0), ("SIG", 15.0)):
        route._add_via(board, board.FindNet(name), 10.0, y, route.FOUR_LAYER)
    before = len([z for z in board.Zones() if z.GetIsRuleArea()])
    assert route._orphan_vias(board) == []                             # every net still has a pad
    for fp in board.GetFootprints():
        for pad in fp.Pads():
            if pad.GetNetname() == "VCAM":
                pad.SetNetCode(0)
    assert route._orphan_vias(board) == ["VCAM"]
    assert {t.GetNetname() for t in board.GetTracks()} == {"SIG"}
    keep = [z for z in board.Zones() if z.GetIsRuleArea()]
    assert len(keep) - before == 1 and keep[-1].GetDoNotAllowVias() and keep[-1].GetDoNotAllowTracks()
    box = keep[-1].GetBoundingBox()
    assert box.GetWidth() / 1e6 >= route.FOUR_LAYER.via_d and box.Contains(pcbnew.VECTOR2I(pcbnew.FromMM(10.0), pcbnew.FromMM(5.0)))
    assert len(keep[-1].GetLayerSet().CuStack()) == 4
    dsn = ("(structure (plane GND (polygon In1.Cu 0 0 0)))(network (net A\n (pins R1-1))\n (class c A VCAM))"
           "(wiring (via v 1 2 (net %s)(type fix)))")
    assert route.dsn_orphans(dsn % "VCAM") == ["VCAM"] and route.dsn_orphans(dsn % "A") == [] and route.dsn_orphans(dsn % "GND") == []
    # the stall guard: an idle container is killed after STALL_S, a busy one is left to finish
    calls = []

    def run(cmd, **kw):
        calls.append(cmd[:2])
        if cmd[:2] == ["docker", "run"]:
            time.sleep(0.4)
        return route.subprocess.CompletedProcess(cmd, 0, "0.10%\n", "")
    monkeypatch.setattr(route.subprocess, "run", run)
    monkeypatch.setattr(route, "STALL_POLL", 0.05)
    monkeypatch.setattr(route, "STALL_S", 0.1)
    log, stalled = route.run_router(["docker", "run", "x"], "x")
    assert stalled and ["docker", "kill"] in calls and log.returncode == 0
    monkeypatch.setattr(route, "STALL_S", 60)
    assert route.run_router(["docker", "run", "x"], "x")[1] is False


def test_copper_model_sees_a_long_track_that_only_passes_through():
    """A straight track far longer than the box asked about, with both ends and its middle outside it,
    is still copper in the box: a via searched beside a pad must not land on it."""
    import pcbnew
    assert route._crosses((0.0, 5.0), (30.0, 5.0), (20.0, 4.0, 22.0, 6.0))
    assert not route._crosses((0.0, 5.0), (30.0, 5.0), (20.0, 6.0, 22.0, 8.0))
    assert route._crosses((0.0, 0.0), (10.0, 10.0), (4.0, 4.5, 4.6, 5.0))
    assert not route._crosses((0.0, 0.0), (10.0, 10.0), (4.0, 5.0, 4.5, 6.0))
    assert route._crosses((3.0, 0.0), (3.0, 9.0), (2.0, 4.0, 4.0, 5.0)) and not route._crosses((3.0, 0.0), (3.0, 3.0), (2.0, 4.0, 4.0, 5.0))
    board = _si_board()
    _si_net(board, "LONG", [(1.0, 10.0), (19.0, 10.0)], 0.1, layers=[pcbnew.B_Cu])
    _si_net(board, "GND", [(15.5, 10.4), (15.5, 12.0)], 0.2)
    for t in [t for t in board.GetTracks() if t.GetNetname() == "GND"]:
        board.Remove(t)
    foreign = route._copper(board, "GND", (14.0, 9.0, 17.0, 12.0), route.FOUR_LAYER)[0]
    assert [s for s in foreign.get(pcbnew.B_Cu, []) if s[0] == "s"]                 # ends at x = 1 and 19, middle at 10
    route.plane_vias(board, {"In1.Cu": "GND"}, route.FOUR_LAYER)
    for via in [t for t in board.GetTracks() if t.Type() == pcbnew.PCB_VIA_T and t.GetNetname() == "GND"]:
        assert abs(via.GetPosition().y / 1e6 - 10.0) >= route.FOUR_LAYER.via_d / 2 + 0.05 + route.FOUR_LAYER.clear - 1e-6


def test_release_readme_gives_each_layer_the_role_the_board_gives_it(tmp_path):
    """The release's README lists each copper layer with its role on this board (model.PLANES), not a
    generic list: the capture board's In6 and In8 are routing layers and its In4 and In7 ground planes."""
    import pcbnew
    import fab_release
    board = pcbnew.BOARD()
    board.SetCopperLayerCount(10)
    board.GetDesignSettings().SetBoardThickness(pcbnew.FromMM(1.2))
    fab_release._write_readme(str(tmp_path), "uno_capture", 10, board, [])
    text = open(tmp_path / "README.md").read()
    for layer, plane in (("In1.Cu", True), ("In4.Cu", True), ("In7.Cu", True), ("In6.Cu", False), ("In8.Cu", False), ("F.Cu", False)):
        assert f"| {layer} | {'ground plane' if plane else 'signal'}, 1 oz |" in text, layer


def test_capture_supply_copper_carries_its_budget(design):
    """The capture board's three budgeted rails are drawn: every contact of VCAM and +5V on J1 and J2
    and every +5V_SENS contact of J4 lies in an area, each area on the supply layer (In8, under the third
    ground plane) is wide enough for its rail at route.RAIL_DT, each via group carries the budget at the
    audit's 10 K, and laid on the generated board the copper reaches from source to load by the audit's
    own network with nothing else routed."""
    import collections
    import pcbnew
    import si_audit
    cap = design["boards"][0]
    assert {net for _, net, *_ in cap.pours} == {"VCAM", "+5V", "+5V_SENS", "+1V8"}
    # ... and a via group each; the capacitors under the FPGA stand on the balls' own vias, not on any
    assert {net for _, net, *_ in cap.pours} == {net for net, *_ in cap.vias} == {"VCAM", "+5V", "+5V_SENS", "+1V8"}
    assert {layer for layer, *_ in cap.pours} == {"F.Cu", "B.Cu", capture.POWER_LAYER} and capture.POWER_LAYER == "In8.Cu"
    for layer, net, x0, y0, x1, y1 in cap.pours:
        assert 0.3 <= x0 < x1 <= cap.w - 0.3 and 0.3 <= y0 < y1 <= cap.h - 0.3, (layer, net)
    need = lambda amps: si_audit.rail_need(amps, route.RAIL_DT)
    wide = lambda span: span[1] - span[0]
    assert si_audit.ampacity(wide(capture.VCAM_BAND), False) >= need(capture.LOAD_VCAM_A)
    assert si_audit.ampacity(wide(capture.VCAM_RISER), False) >= need(capture.LOAD_VCAM_A)
    assert si_audit.ampacity(wide(capture.P5V_BAND), False) >= need(capture.LOAD_5V_A)
    assert si_audit.ampacity(wide(capture.SENS_RISER), True) >= capture.SENS_RAIL_A           # an outer layer: 10 K
    assert si_audit.ampacity(wide(capture.SENS_BAR), True) >= capture.SENS_RAIL_A
    per_via = si_audit.via_ampacity(route.SUPPLY_VIA[1])
    west = collections.Counter(net for net, x, y, *_ in cap.vias if x < 20)
    east = collections.Counter(net for net, x, y, *_ in cap.vias if x > 30)
    assert min(west["VCAM"], east["VCAM"]) * per_via >= capture.LOAD_VCAM_A
    assert west["+5V"] * per_via >= capture.LOAD_5V_A
    assert sum(net == "+5V_SENS" for net, *_ in cap.vias) * per_via >= capture.SENS_RAIL_A
    # the boxes computed for the DF40 pads are the pads KiCad places
    board = pcbnew.LoadBoard(os.path.join(design["root"], "capture-board", "kicad", "uno_capture.kicad_pcb"))
    for ref in ("J1", "J2"):
        boxes = sorted(capture.df40_pads(ref, "VCAM"))
        pads = sorted((p.GetBoundingBox().GetLeft() / 1e6 - kicad.OX, kicad.OY + cap.h - p.GetBoundingBox().GetBottom() / 1e6,
                       p.GetBoundingBox().GetRight() / 1e6 - kicad.OX, kicad.OY + cap.h - p.GetBoundingBox().GetTop() / 1e6)
                      for p in board.FindFootprintByReference(ref).Pads() if p.GetNetname() == "VCAM")
        assert len(boxes) == len(pads) == capture.VCAM_PINS
        for want, got in zip(boxes, pads):
            assert want == pytest.approx(got, abs=0.01), (ref, want, got)
    route.add_planes(board, route.BOARDS["uno_capture"][1])
    joined = collections.Counter((ref, pad.GetNetname()) for ref, pad in route.supply_copper(board, "uno_capture"))
    assert joined[("J1", "VCAM")] == joined[("J2", "VCAM")] == capture.VCAM_PINS
    assert joined[("J1", "+5V")] == 8 and joined[("J2", "+5V")] == 4 and joined[("U34", "+5V")] == 1
    assert joined[("J4", "+5V_SENS")] == capture.CONNECTORS["J4"][1].count("+5V_SENS") and joined[("U34", "+5V_SENS")] == 1
    assert {net for _, net in joined} == {"VCAM", "+5V", "+5V_SENS", "+1V8"}        # and no pad of another net under an area
    assert joined[("J2", "+1V8")] == 2                           # both of J2's +1V8 pins, on drawn copper from the converter
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    view = si_audit.View(board, "uno_capture")
    for net, (amps, sources, loads, _) in si_audit.rails("uno_capture").items():
        if net in ("VCAM", "+5V", "+5V_SENS", "+1V8"):
            assert si_audit.rail_flow(view, net, sources, loads)["capacity"] >= amps, net


def test_capture_1v8_floods_what_the_supply_layer_has_left(design):
    """+1V8 is spread over In8 as a flood: a zone with no keep-out, under the drawn areas in priority,
    with a hole round J1's camera pins. A via lands in it where the flood is and not inside the VCAM
    area on top of it or in the hole; plane_vias then serves a +1V8 pad like a ground pad."""
    import pcbnew
    cap = design["boards"][0]
    assert {(layer, net) for layer, net, *_ in cap.floods} == {("In8.Cu", "+1V8")}
    board = pcbnew.LoadBoard(os.path.join(design["root"], "capture-board", "kicad", "uno_capture.kicad_pcb"))
    route.add_planes(board, route.BOARDS["uno_capture"][1])
    before = len([z for z in board.Zones() if z.GetIsRuleArea()])
    route.supply_copper(board, "uno_capture")
    flood = [z for z in board.Zones() if not z.GetIsRuleArea() and z.GetNetname() == "+1V8" and z.GetAssignedPriority() == 0]
    assert len(flood) == 1 and board.GetLayerName(flood[0].GetLayer()) == "In8.Cu" and flood[0].GetAssignedPriority() == 0
    assert flood[0].Outline().OutlineCount() == 1 and flood[0].Outline().HoleCount(0) == 1
    areas = [z for z in board.Zones() if z.GetIsRuleArea()]
    assert len(areas) - before == len(cap.pours) + len(cap.no_vias)        # one per drawn area and per no-via box, none for the flood
    at = lambda x, y: (kicad.OX + x, kicad.OY + cap.h - y)
    band_y = sum(capture.VCAM_BAND) / 2
    assert route.reaches_plane(board, "+1V8", *at(5.0, 30.0))
    assert not route.reaches_plane(board, "+1V8", *at(25.0, band_y))            # the VCAM area lies on top
    assert route.reaches_plane(board, "VCAM", *at(25.0, band_y)) and not route.reaches_plane(board, "VCAM", *at(5.0, 30.0))
    assert route.reaches_plane(board, "+5V", *at(25.0, sum(capture.P5V_BAND) / 2)) and "+5V" in route.supply_nets("uno_capture")
    assert not route.reaches_plane(board, "+1V8", *at(7.0, capture.J1_XY[1]))   # the hole at J1's camera pins
    assert route.reaches_plane(board, "GND", *at(7.0, capture.J1_XY[1]))
    assert route.flood_nets("uno_capture") == {"+1V8"} and "+1V8" in route.supply_nets("uno_capture")
    assert route.flood_nets("uno_compute") == set()


def test_capture_slow_lines_sit_on_the_ball_nearest_to_where_they_go():
    """capture.assign: within a pool of pads at one voltage no two nets could swap balls and both be nearer
    to where they go; a line stays on its pool's voltage; and what is in no pool is on its own bank (the
    clock on P17, an MRCC input of bank 14; the link to the compute board on the 1.8 V banks; the camera
    spares on bank 14 beside J2). The XC7A100T's 1.8 V banks are 15 and 35 (left), the 3.3 V ones 14,
    16 and 34."""
    import itertools
    import math
    where = {net: capture.ball_xy(capture.PADS[pad]["ball"]) for pad, (net, _, _) in capture.ALLOC.items()}
    far = lambda net, at: math.hypot(at[0] - capture.toward(net)[0], at[1] - capture.toward(net)[1])
    for pool in (capture.nets18 + ["SPI_MISO"], capture.nets33):
        assert len(set(pool)) == len(pool) and all(n in where for n in pool)
        for a, b in itertools.combinations(pool, 2):
            assert far(a, where[a]) + far(b, where[b]) <= far(a, where[b]) + far(b, where[a]) + 1e-9, (a, b)
    bank = {net: capture.PADS[pad]["bank"] for pad, (net, _, _) in capture.ALLOC.items()}
    assert {bank[n] for n in capture.nets18} <= {"15", "35"} and {bank[n] for n in capture.nets33} <= {"14", "16", "34"}
    assert {capture.BANK_V[b] for b in bank.values()} == {1.8, 3.3}
    ball = {net: capture.PADS[pad]["ball"] for pad, (net, _, _) in capture.ALLOC.items()}
    assert ball["CLK25_TCXO"] == "P17" and bank["CLK25_TCXO"] == "14"
    assert "MRCC" in capture.PADS["P17"]["function"]
    link = ("PPS_IN", "PPS_OUT", "SPI_SCLK", "SPI_MOSI", "SPI_CS_N", "HOST_IRQ_N", "SPI_MISO")
    assert {bank[n] for n in link} <= {"15", "35"} and {capture.BANK_V[bank[n]] for n in link} == {1.8}
    assert {bank[n] for n in ball if n.startswith("ADP_SPARE")} == {"14"}
    # an echo line leaves towards the buffers at the top edge, a CAN line towards the transceivers at the bottom
    assert min(where[f"US{i}_ECHO"][1] for i in range(12)) > max(where[f"CAN{i}_{s}"][1] for i in range(10) for s in ("TXD", "RXD"))


def test_no_via_stands_in_the_narrowest_part_of_a_capture_supply_area(design):
    """capture.supply_copper names the boxes where an area is no wider than its current needs (the edge
    VCAM's two areas share beside J2, the +1V8 strip under J2's east row, and since 28 Dec the +5V strip
    between J1's four vias and its band on In8 and the 0.5 mm +5V_SENS strip north of the sensor switch on
    B.Cu); route.supply_copper makes each a rule area on its own layer that forbids vias and nothing else,
    and the searches' via test refuses a through via there. 27 Nov: one via of another net left VCAM 2.02 mm
    of 3.3; 28 Dec: router vias cut +5V to 0.30 mm (112 K) and +5V_SENS to 0.14 mm (37 K)."""
    import pcbnew
    import si_audit
    cap = next(b for b in design["boards"] if b.slug == "uno_capture")
    assert len(cap.no_vias) == 4
    assert sorted(layer for layer, *_ in cap.no_vias) == sorted(["B.Cu", capture.POWER_LAYER, capture.POWER_LAYER, capture.POWER_LAYER])
    board = pcbnew.LoadBoard(os.path.join(design["root"], "capture-board", "kicad", "uno_capture.kicad_pcb"))
    route.add_planes(board, route.BOARDS["uno_capture"][1])
    route.supply_copper(board, "uno_capture")
    boxes = [z for z in board.Zones() if z.GetIsRuleArea() and z.GetDoNotAllowVias() and not z.GetDoNotAllowTracks()
             and [board.GetLayerName(layer) for layer in z.GetLayerSet().CuStack()] in ([capture.POWER_LAYER], ["B.Cu"])]
    assert len(boxes) == len(cap.no_vias)
    placed = sorted(board.GetLayerName(layer) for z in boxes for layer in z.GetLayerSet().CuStack())
    assert placed == sorted(layer for layer, *_ in cap.no_vias)
    rules, edges, areas = route.rules_for(board), route.board_edges(board), route.keepouts(board)
    _, vias, _ = capture.supply_copper()
    for _, x0, y0, x1, y1 in cap.no_vias:
        assert min(x1 - x0, y1 - y0) >= 0.5 and max(x1 - x0, y1 - y0) >= 3.0
        # a box never cuts its own rail: no supply via of the board stands inside one
        assert not [v for v in vias if x0 < v[1] < x1 and y0 < v[2] < y1]
        mid = (kicad.OX + (x0 + x1) / 2, kicad.OY + cap.h - (y0 + y1) / 2)
        assert route._in_keepout(areas, mid, "via", rules)
        assert not route.via_fits(mid, ({}, [], []), edges, rules, areas)
    # the +5V strip runs from the band's north edge up to just short of the four vias in the J1 gap
    strip5 = next(b for b in cap.no_vias if b[0] == capture.POWER_LAYER and abs(b[2] - capture.P5V_BAND[1]) < 1e-6)
    assert strip5[3] - strip5[2] >= 3.0
    # the +5V_SENS strip covers the whole 0.5 mm riser and stops short of its three vias at the bar
    strip_s = next(b for b in cap.no_vias if b[0] == "B.Cu")
    assert strip_s[1] == capture.SENS_RISER[0] and strip_s[3] == capture.SENS_RISER[1]
    assert strip_s[4] < (capture.SENS_BAR[0] + capture.SENS_BAR[1]) / 2
    # the edge the two VCAM areas share is longer than the current needs by more than one via's width
    j2 = capture._span(capture.df40_pads("J2", "VCAM"))
    assert (j2[3] + capture.VCAM_PAST) - (j2[1] - 0.1) >= si_audit.rail_need(capture.LOAD_VCAM_A, route.RAIL_DT) + 2 * 0.65
    # and the whole of it is kept clear, the 1.3 mm north of the pins too: a ground pin's escape via
    # there once cut the edge to 3.66 mm and failed the audit's 3.53 A on VCAM
    edge = next(b for b in cap.no_vias if abs(b[1] - (capture.VCAM_RISER[1] - 0.5)) < 1e-6)
    assert edge[2] <= j2[1] - 0.1 + 1e-6 and edge[4] >= j2[3] + capture.VCAM_PAST - 1e-6


def test_capture_strip_under_j4_pads_is_clear_of_parts(design):
    """No through via stands in a pad, so under J4's pad row the buffers' pins have the bottom side alone
    to leave on. No part may stand there under J4's signal pads (the pulls and the series
    resistors and the buffers' capacitors did, 116 pads; seven buffer pins were closed in on 26 Nov)."""
    import pcbnew
    board = pcbnew.LoadBoard(os.path.join(design["root"], "capture-board", "kicad", "uno_capture.kicad_pcb"))
    half = capture.FFC_PAD[1] / 2
    y0, y1 = kicad.OY + capture.BH - capture.J4_PAD_Y - half, kicad.OY + capture.BH - capture.J4_PAD_Y + half
    # between the second pad and the last but one: the end pads are a supply pin and a ground pin, which the
    # bar behind the row and the plane connect, and the external IMU's series resistors reach 0.08 mm past the last
    x0, x1 = kicad.OX + capture.J4_X[0] + 0.5, kicad.OX + capture.J4_X[1] - 0.5
    j4 = [p.GetBoundingBox() for p in board.FindFootprintByReference("J4").Pads() if p.GetNumber().isdigit()]
    assert len(j4) == 60 and abs(min(b.GetTop() for b in j4) / 1e6 - y0) < 0.01 and abs(max(b.GetBottom() for b in j4) / 1e6 - y1) < 0.01
    under = set()
    for fp in board.GetFootprints():
        for pad in fp.Pads() if fp.IsFlipped() else []:
            b = pad.GetBoundingBox()
            if x0 < b.GetCenter().x / 1e6 < x1 and b.GetBottom() / 1e6 > y0 and b.GetTop() / 1e6 < y1:
                under.add(fp.GetReference())
    assert sorted(under) == []
    assert capture.PULL_Y + 0.25 < capture.J4_PAD_Y - half - 0.4      # a via's width between the resistors and the strip


def test_capture_camera_pins_keep_room_to_change_layer(design):
    """Round J1's camera pins no other part has a pad on either side of the board (capture.CSI_KEEP):
    a sensor over them (the IMU and the barometer stood there) leaves the pairs no place for their
    vias. The balls over J1 and the ring take in-pad vias blind to In3 (route.VIA_IN_PAD_SPAN), so
    the layers below the array keep the room the pairs need."""
    import pcbnew
    board = pcbnew.LoadBoard(os.path.join(design["root"], "capture-board", "kicad", "uno_capture.kicad_pcb"))
    x0, y0, x1, y1 = capture.CSI_KEEP
    box = (kicad.OX + x0, kicad.OY + capture.BH - y1, kicad.OX + x1, kicad.OY + capture.BH - y0)
    inside = []
    for fp in board.GetFootprints():
        for pad in fp.Pads():
            b = pad.GetBoundingBox()
            if fp.GetReference() != "J1" and b.GetRight() / 1e6 > box[0] and b.GetLeft() / 1e6 < box[2] \
                    and b.GetBottom() / 1e6 > box[1] and b.GetTop() / 1e6 < box[3]:
                inside.append(fp.GetReference())
    assert sorted(set(inside)) == []
    pins = [n for n, name in enumerate(capture.CONNECTORS["J1"][1], 1) if name.startswith("CSI")]
    xs = [capture.J1_XY[0] - 7.8 + capture.DF40_PITCH * ((n - 1) // 2) for n in pins]
    assert len(pins) == 24 and x0 < min(xs) - 0.5 and max(xs) + 0.5 < x1
    assert route.VIA_IN_PAD_SPAN["uno_capture"] == "In3.Cu"


def test_capture_config_lines_are_level_shifted():
    """Found 3 Dec: CFG_PROGRAMN and CFG_DONE sit in a 3.3 V bank here but the module's GPIO_62 and
    GPIO_63 are 1.8 V pins, and they were wired straight through J1. The balls now carry *_F nets:
    PROGRAMN passes one N-FET with its gate on +1V8, DONE a 100 k / 100 k divider, and nothing else
    joins the two voltages."""
    b = capture.build()
    assert capture.RESERVED["P10"] == "CFG_DONE_F"            # DONE_0
    assert capture.RESERVED["P9"] == "CFG_PROGRAMN_F"         # PROGRAM_B_0
    assert capture.RESERVED["P7"] == "CFG_INITN" and capture.RESERVED["E9"] == "CFG_MCLK"
    assert (capture.RESERVED["P12"], capture.RESERVED["P13"], capture.RESERVED["P11"]) == ("CFG_M0", "CFG_M1", "CFG_M2")
    assert capture.RESERVED["P8"] == "+3V3"                   # CFGBVS high: bank 0 at 3.3 V
    assert capture.RESERVED["L15"] == "CFG_PUDC_B" and capture.RESERVED["K17"] == "CFG_MOSI_D0"
    assert capture.RESERVED["K18"] == "CFG_MISO_D1" and capture.RESERVED["L13"] == "CFG_MCSN"
    two = [(p.pins["1"], p.pins["2"]) for p in b.parts if p.key in ("R", "C")]
    for strap in (("CFG_M0", "+3V3"), ("CFG_M1", "GND"), ("CFG_M2", "GND"), ("CFG_PUDC_B", "+3V3"),
                  ("CFG_WP", "+3V3"), ("CFG_HOLD", "+3V3"), ("CFG_MCSN", "+3V3"), ("CFG_INITN", "+3V3")):
        assert strap in two, strap
    assert {"CFG_PROGRAMN", "CFG_DONE"} <= set(capture.j1_pins())      # the module end keeps its names
    q = next(p for p in b.parts if p.ref == "Q1")
    assert q.key == "QLVL" and q.side == "bottom"
    assert (q.pins["1"], q.pins["2"], q.pins["3"]) == ("+1V8", "CFG_PROGRAMN", "CFG_PROGRAMN_F")
    two = [(p.pins["1"], p.pins["2"]) for p in b.parts if p.key in ("R", "C")]
    assert ("CFG_PROGRAMN", "+1V8") in two                 # the module's line rests high when it is not driving
    assert ("CFG_DONE_F", "CFG_DONE") in two and ("CFG_DONE", "GND") in two
    divider = [p for p in b.parts if p.key == "R" and "100k" in p.value
               and set(p.pins.values()) in ({"CFG_DONE_F", "CFG_DONE"}, {"CFG_DONE", "GND"})]
    assert len(divider) == 2
    both = [p.ref for p in b.parts if {"CFG_PROGRAMN", "CFG_PROGRAMN_F"} <= set(p.pins.values())]
    assert both == ["Q1"]                                   # no other part bridges the two rails' nets


def test_every_adapter_card_has_an_identity_type():
    """The identity block (UNO_EEPROM_*) names a card by a number the driver turns back into a name.
    A type with no number, two cards sharing one, or a number the driver cannot name would let a
    card be reported as the wrong thing: each card's type constant has to be distinct, and the
    driver has to name every one of them."""
    hdr = open(os.path.join(model.ROOT, "src", "include", "uno_capture.h")).read()
    types = {k: int(v) for k, v in re.findall(r"#define\s+(UNO_CARD_\w+)\s+(\d+)", hdr)}
    cards = {"HDMI": adapters.hdmi, "GMSL4": adapters.gmsl, "GMSL12": adapters.gmsl12}
    assert set(types) == {"UNO_CARD_" + k for k in cards}
    numbers = list(types.values())
    assert len(set(numbers)) == len(numbers) and 0 not in numbers
    drv = open(os.path.join(model.ROOT, "src", "kernel", "uno_capture.c")).read()
    for name in types:                                     # every number is one the driver names
        assert f"[{name}] = " in drv, name
    assert len(list(cards.values())) == len(types)


def test_a_pair_side_that_runs_alone_gets_the_width_of_a_single_line(tmp_path):
    """route.size_pairs: a pair whose two sides run 2 mm apart at the class width reads about 20 % high;
    each stretch apart is widened to the width at which two lone lines make the pair's impedance, and
    the audit then reads it on target, still uncoupled, with no FAIL. A pair that runs side by side
    is left as it is, and one laid side by side at the lone width (as the autorouter is given it on
    the 8-layer boards) is narrowed to the class width. route.lone_width is the class width at the
    class pitch and wider with the distance; route.router_widths gives the router a pair class at
    the lone width and every other class at its own."""
    import pcbnew
    import si_audit
    w, gap = _si_width(100, True), model.IMPEDANCE[4][2]
    stack = model.Stack(4, 1.0)
    assert route.lone_width(stack, 0, {1, 2}, 100, w + gap, 0.05) == pytest.approx(w, abs=0.002)
    alone = route.lone_width(stack, 0, {1, 2}, 100, float("inf"), 0.05)
    assert alone == pytest.approx(_si_width(50, False), abs=0.002) and alone > 1.2 * w
    assert w < route.lone_width(stack, 0, {1, 2}, 100, w + 2 * gap, 0.05) < alone     # between the two, by the distance
    assert route.lone_width(stack, 0, {1, 2}, 100, w + gap, 0.3) == 0.3              # never under the fabricator's minimum
    assert route.lone_width(stack, 1, set(), 100, w + gap, 0.05) is None             # no plane, no width
    planes = model.PLANES["uno_adp_hdmi"]
    cls, lone = kicad.class_widths(8, 1.0, planes), route.router_widths(8, 1.0, planes)
    assert lone["GMSL_50R"] == cls["GMSL_50R"] and set(lone["MIPI_100R"]) == set(cls["MIPI_100R"])
    # a lone side is never narrower than the class width; on the outer layers both sit at the minimum
    assert all(lone["MIPI_100R"][layer] == lone["GMSL_50R"][layer] >= cls["MIPI_100R"][layer] for layer in cls["MIPI_100R"])
    assert any(lone["MIPI_100R"][layer] > cls["MIPI_100R"][layer] for layer in cls["MIPI_100R"])
    assert set(route.LONE_ROUTED) <= set(route.BOARDS) and "uno_capture" not in route.LONE_ROUTED
    board = _si_board()
    _si_pair(board, "CSI0_D0", 5.0, 2.0, w)                                          # apart
    _si_pair(board, "CSI0_D1", 12.0, gap, w)                                         # together
    _si_pair(board, "CSI1_D0", 15.0, w + gap - alone, alone)                         # together, at the lone width
    rows, findings = _si_audit(board)
    assert float(rows["CSI0_D0"]["z_dev_pct"]) > 10 and abs(float(rows["CSI0_D1"]["z_dev_pct"])) < 3
    dst = str(tmp_path / "uno_adp_gmsl.kicad_pcb")
    shutil.copy(os.path.join(model.ROOT, "camera-adapters", "kicad", "uno_adp_gmsl.kicad_pro"), dst[:-10] + ".kicad_pro")
    pcbnew.SaveBoard(dst, board)
    before = route.rule_errors(dst)                       # the test pair's own end pads overlap; nothing may be added
    done = route.size_pairs(board, "uno_adp_gmsl", dst)
    assert [d[0] for d in done] == ["CSI0_D0", "CSI1_D0"] and all(d[1] == pytest.approx(32.0, abs=0.5) and d[2] == 0 for d in done)
    widths = {net: sorted({round(t.GetWidth() / 1e6, 3) for t in board.GetTracks() if t.GetNetname() == net})
              for net in ("CSI0_D0_P", "CSI0_D1_P", "CSI1_D0_N")}
    assert widths["CSI0_D0_P"] == [pytest.approx(alone, abs=0.002)] and widths["CSI0_D1_P"] == [pytest.approx(w, abs=0.001)]
    assert widths["CSI1_D0_N"] == [pytest.approx(w, abs=0.002)]
    rows, findings = si_audit.audit_board(pcbnew.LoadBoard(dst), "uno_adp_gmsl", (), rail_table={})
    row = [r for r in rows if r["name"] == "CSI0_D0"][0]
    assert abs(float(row["z_dev_pct"])) < 5 and float(row["coupled_pct"]) == 0, row
    assert abs(float([r for r in rows if r["name"] == "CSI1_D0"][0]["z_dev_pct"])) < 5
    assert not [f for f in findings if f["sev"] == "FAIL"], findings
    assert {f["code"] for f in findings if f["name"] == "CSI0_D0" and f["sev"] == "WARN"} >= {"UNCOUPLED"}   # it still says so
    assert route.rule_errors(dst) == before
    assert route.size_pairs(board, "uno_adp_gmsl", dst) == []                         # nothing left to widen


def test_a_via_that_changes_reference_gets_a_return_via(tmp_path):
    """route.return_vias: a track that changes from F.Cu (over In1 GND) to B.Cu (over In2 GND)
    through a via leaves the return current no way between the planes; the pass adds a GND via
    within the audit's 1 mm where one fits and the audit's STITCH warning goes. The hole clearance
    holds the other way round too: a neighbour's drill must stay clear of our land, and a same-net
    drill is not a neighbour."""
    import math
    import pcbnew
    import si_audit
    w = _si_width(50, False)
    board = _si_board()
    _si_net(board, "GMSL0_COAX", [(4.0, 10.0), (10.0, 10.0), (16.0, 10.0)], w, layers=[pcbnew.F_Cu, pcbnew.B_Cu])
    rows, findings = _si_audit(board)
    assert [f["code"] for f in findings if f["sev"] == "WARN"] == ["STITCH"]
    other = pcbnew.NETINFO_ITEM(board, "OTHER")
    board.Add(other)
    v = pcbnew.PCB_VIA(board)
    v.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(10.45), pcbnew.FromMM(12.0)))
    v.SetWidth(pcbnew.FromMM(0.25))
    v.SetDrill(pcbnew.FromMM(0.15))
    v.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu)
    v.SetNet(other)
    board.Add(v)
    rules = route.rules_for(board)
    assert not route._return_holes_clear(board, (10.0, 12.0), rules, "GND")        # 0.15 mm from its drill to our land
    assert route._return_holes_clear(board, (10.0, 12.0), rules, "OTHER")          # the same net is no neighbour
    dst = str(tmp_path / "uno_adp_gmsl.kicad_pcb")
    shutil.copy(os.path.join(model.ROOT, "camera-adapters", "kicad", "uno_adp_gmsl.kicad_pro"), dst[:-10] + ".kicad_pro")
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())           # the foreign via's clearance is in the fill, not a stale one
    pcbnew.SaveBoard(dst, board)
    before = route.rule_errors(dst)
    added = route.return_vias(board, "uno_adp_gmsl", dst)
    assert [a[0] for a in added] == ["GMSL0_COAX"]
    assert math.hypot(added[0][3] - 10.0, added[0][4] - 10.0) <= si_audit.STITCH
    rows, findings = si_audit.audit_board(pcbnew.LoadBoard(dst), "uno_adp_gmsl", (), rail_table={})
    assert not [f for f in findings if f["code"] == "STITCH" and f["sev"] == "WARN"]
    assert not [f for f in findings if f["sev"] == "FAIL"]
    assert route.rule_errors(dst) == before
    assert route.return_vias(board, "uno_adp_gmsl", dst) == []                     # nothing left to stitch


def test_pair_tuner_routes_a_side_again_round_walls(tmp_path):
    """tune_pairs.walls_for and _lay_again: walls across the straight line between a side's two pads,
    from alternate sides, each reaching a set distance past it, make the search weave, and the path
    it finds is longer by about what the walls ask; the walls are gone afterwards. With no wall the
    path is the straight one."""
    import math
    import pcbnew
    walls = tune_pairs.walls_for((8.0, 10.0), (12.0, 10.0), 2, 1.0, 1)
    assert len(walls) == 2 and [round(w[0][0], 3) for w in walls] == [round(8.0 + 4.0 / 3, 3), round(8.0 + 8.0 / 3, 3)]
    (a0, b0), (a1, b1) = walls
    assert a0[1] == pytest.approx(10.0 + tune_pairs.WALL_FAR) and b0[1] == pytest.approx(9.0)      # first from one side
    assert a1[1] == pytest.approx(10.0 - tune_pairs.WALL_FAR) and b1[1] == pytest.approx(11.0)     # the next from the other
    board, rules = _maze_board([])
    path = str(tmp_path / "x.kicad_pcb")
    lengths = {}
    for name, walls_case in (("straight", []), ("one", tune_pairs.walls_for((8.0, 10.0), (12.0, 10.0), 1, 1.0, 1)),
                             ("two", walls)):
        pcbnew.SaveBoard(path, board)
        got, whole = tune_pairs._lay_again(path, "x", ["SIG"], walls_case)
        assert whole
        tracks = [t for t in got.GetTracks() if t.Type() == pcbnew.PCB_TRACE_T]
        assert tracks and all(t.GetNetname() == "SIG" for t in tracks)                  # the walls are gone
        lengths[name] = sum(t.GetLength() for t in tracks) / 1e6
    assert lengths["straight"] == pytest.approx(4.0, abs=0.05)
    assert lengths["one"] >= 2 * math.hypot(2.0, 1.0) - 0.05 and lengths["two"] > lengths["one"] + 0.5


def _maze_board(wall_layers):
    """Two pads of net SIG, 4 mm apart on F.Cu, with another net's track across the way between them
    on each layer in wall_layers, from edge to edge of a 20 x 20 mm two-layer board."""
    import pcbnew
    board = pcbnew.BOARD()
    for a, b in (((0, 0), (20, 0)), ((20, 0), (20, 20)), ((20, 20), (0, 20)), ((0, 20), (0, 0))):
        edge = pcbnew.PCB_SHAPE(board)
        edge.SetShape(pcbnew.SHAPE_T_SEGMENT)
        edge.SetStart(pcbnew.VECTOR2I(pcbnew.FromMM(a[0]), pcbnew.FromMM(a[1])))
        edge.SetEnd(pcbnew.VECTOR2I(pcbnew.FromMM(b[0]), pcbnew.FromMM(b[1])))
        edge.SetLayer(pcbnew.Edge_Cuts)
        board.Add(edge)
    sig, other = pcbnew.NETINFO_ITEM(board, "SIG"), pcbnew.NETINFO_ITEM(board, "OTHER")
    board.Add(sig)
    board.Add(other)
    fp = pcbnew.FOOTPRINT(board)
    fp.SetReference("R1")
    for n, x in (("1", 8.0), ("2", 12.0)):
        pad = pcbnew.PAD(fp)
        pad.SetNumber(n)
        pad.SetShape(pcbnew.PAD_SHAPE_RECT)
        pad.SetSize(pcbnew.VECTOR2I(pcbnew.FromMM(0.4), pcbnew.FromMM(0.4)))
        pad.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(x), pcbnew.FromMM(10.0)))
        layers = pcbnew.LSET()
        layers.AddLayer(pcbnew.F_Cu)
        pad.SetLayerSet(layers)
        pad.SetNet(sig)
        fp.Add(pad)
    board.Add(fp)
    rules = route.Rules(0.075, 0.09, 0.25, 0.10, 0.40, 0.125)
    for layer in wall_layers:
        route._add_track(board, other, layer, (10.0, 0.0), (10.0, 20.0), rules)
    return board, rules


def test_maze_search_goes_under_a_track_and_never_through_it():
    """The search that closes what the autorouter leaves open (tools/maze.py): with another net's
    track between two pads on their own layer it must change layer, cross under it and come back,
    and every piece of the path must pass the same exact test a hand-placed track would. With the
    track on both layers there is no path, and it must say so rather than cut through."""
    import math
    import pcbnew
    import maze
    ends = ((8.0, 10.0, [pcbnew.F_Cu]), (12.0, 10.0, [pcbnew.F_Cu]))
    board, rules = _maze_board([pcbnew.F_Cu])
    path = maze.find(board, "SIG", ends[0], ends[1], 0.09, rules, set(), route)
    assert path and path[0][:2] == (8.0, 10.0) and path[-1][:2] == (12.0, 10.0)
    assert {p[2] for p in path} == {pcbnew.F_Cu, pcbnew.B_Cu}              # it had to go under
    copper = route._copper(board, "SIG", (0, 0, 20, 20), rules)
    changes = 0
    for a, b in zip(path, path[1:]):
        if a[2] != b[2]:
            changes += 1
            assert a[:2] == b[:2]                                           # a via is one point
            # no via in a pad, and its drill a rule's width from the track
            assert all(route._dist(s, a[:2]) >= rules.via_d / 2 for s in copper[1])
            assert all(route._dist(s, a[:2]) >= rules.via_drill / 2 + rules.hole_clear
                       for shapes in copper[0].values() for s in shapes)
        else:
            assert route.track_fits(a[:2], b[:2], a[2], copper, rules)
    assert changes == 2
    maze.draw(board, "SIG", path, 0.09, rules, route)
    vias = [t for t in board.GetTracks() if t.Type() == pcbnew.PCB_VIA_T]
    assert len(vias) == 2 and all(v.GetNetname() == "SIG" for v in vias)
    drawn = sum(t.GetLength() for t in board.GetTracks()
                if t.Type() == pcbnew.PCB_TRACE_T and t.GetNetname() == "SIG") / 1e6
    assert math.isclose(drawn, sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(path, path[1:])), abs_tol=1e-3)

    walled, rules = _maze_board([pcbnew.F_Cu, pcbnew.B_Cu])
    stats = {}
    assert maze.find(walled, "SIG", ends[0], ends[1], 0.09, rules, set(), route, stats=stats) is None
    assert stats["goals"] and stats["expanded"]                              # it searched, and found the wall


def test_maze_search_changes_layer_through_a_via_the_net_already_has():
    """A ball of a fine-pitch array leaves the top layer only through its fanout via, and no second
    via fits within a drill's spacing of that one. The search used to treat the net's own via as an
    obstacle, so every such ball was a dead end: 30 of the capture board's 68 open connections."""
    import pcbnew
    import maze
    board, rules = _maze_board([pcbnew.F_Cu])
    sig = board.FindNet("SIG")
    other = board.FindNet("OTHER")
    route._add_via(board, sig, 8.25, 10.25, rules)                # pad 1's dogbone
    route._add_track(board, sig, pcbnew.F_Cu, (8.0, 10.0), (8.25, 10.25), rules)
    for a, b in (((7.0, 9.0), (9.5, 9.0)), ((9.5, 9.0), (9.5, 11.0)), ((9.5, 11.0), (7.0, 11.0)),
                 ((7.0, 11.0), (7.0, 9.0))):                      # and a closed ring round both on F.Cu
        route._add_track(board, other, pcbnew.F_Cu, a, b, rules)
    ends = ((8.0, 10.0, [pcbnew.F_Cu]), (12.0, 10.0, [pcbnew.F_Cu]))
    for a, b in (ends, ends[::-1]):
        path = maze.find(board, "SIG", a, b, 0.09, rules, set(), route)
        assert path, "the ball's own via is the way out"
        # the via is copper of the net on both layers: the path leaves it, or arrives at it, under
        # the ring and on its centre, and changes layer only once more, beyond the wall
        assert (8.25, 10.25, pcbnew.B_Cu) in (path[0], path[-1])
        assert sum(p[2] != q[2] for p, q in zip(path, path[1:])) == 1
    maze.draw(board, "SIG", path, 0.09, rules, route)
    vias = [t for t in board.GetTracks() if t.Type() == pcbnew.PCB_VIA_T]
    assert len(vias) == 2                                         # the dogbone, and one beyond the wall


def test_maze_search_joins_the_nearest_copper_of_the_net_not_the_point_it_was_given():
    """An open connection is between two pieces of a net. The rule check names one point of each,
    and the search used to run between exactly those two: with the named point walled in, it gave up
    although a track of the same piece passed in the clear 1 mm away."""
    import pcbnew
    import maze
    board, rules = _maze_board([])
    sig, other = board.FindNet("SIG"), board.FindNet("OTHER")
    # pad 2 has a track that leads out to (14, 12); pad 2 itself is ringed on both layers
    route._add_track(board, sig, pcbnew.F_Cu, (12.0, 10.0), (12.0, 10.4), rules)
    route._add_via(board, sig, 12.0, 10.4, rules)
    route._add_track(board, sig, pcbnew.B_Cu, (12.0, 10.4), (12.0, 12.0), rules)
    for layer in (pcbnew.F_Cu, pcbnew.B_Cu):
        for a, b in (((11.2, 9.2), (12.8, 9.2)), ((12.8, 9.2), (12.8, 11.0)), ((11.2, 11.0), (11.2, 9.2))):
            route._add_track(board, other, layer, a, b, rules)
    for a, b in (((11.2, 11.0), (11.7, 11.0)), ((12.3, 11.0), (12.8, 11.0))):     # a gap only its own track fills
        route._add_track(board, other, pcbnew.B_Cu, a, b, rules)
    route._add_track(board, other, pcbnew.F_Cu, (11.2, 11.0), (12.8, 11.0), rules)
    ends = ((8.0, 10.0, [pcbnew.F_Cu]), (12.0, 10.0, [pcbnew.F_Cu]))
    for a, b in (ends, ends[::-1]):
        path = maze.find(board, "SIG", a, b, 0.09, rules, set(), route)
        assert path, "the piece of the net outside the ring can be reached"
        far = path[-1] if a is ends[0] else path[0]
        assert far[2] == pcbnew.B_Cu and abs(far[0] - 12.0) < 1e-6 and 11.1 < far[1] <= 12.0    # on its track
    before = len(list(board.GetTracks()))
    maze.draw(board, "SIG", path, 0.09, rules, route)
    board.BuildConnectivity()
    assert len(list(board.GetTracks())) > before
    assert maze._pieces(board, "SIG", ends[0])[1] == []            # the net is in one piece


def test_maze_search_ends_on_the_plane_of_a_plane_net(tmp_path):
    """A supply pad with no room for a via beside it (a QFN pin 0.8 mm from the board edge, its
    neighbours' tracks on both sides) is not joined by a track to some far pad of the supply: the
    path runs to the nearest spot where a via fits and ends on the plane there."""
    import pcbnew
    import maze
    board, rules = _maze_board([])
    board.SetCopperLayerCount(4)
    sig = board.FindNet("SIG")
    route.add_planes(board, {"In2.Cu": "SIG"})
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    # pad 2 is on the plane through a via; pad 1 is not, and no via fits beside it
    route._add_via(board, sig, 12.0, 10.5, rules)
    route._add_track(board, sig, pcbnew.F_Cu, (12.0, 10.0), (12.0, 10.5), rules)
    other = board.FindNet("OTHER")
    for a, b in (((7.4, 9.4), (9.2, 9.4)), ((7.4, 10.6), (9.2, 10.6)), ((7.4, 9.4), (7.4, 10.6))):
        route._add_track(board, other, pcbnew.F_Cu, a, b, rules)
    for y in (9.7, 10.0, 10.3):                                  # and another net's tracks run beneath it
        route._add_track(board, other, pcbnew.B_Cu, (7.0, y), (9.3, y), rules)
    route._add_track(board, other, pcbnew.F_Cu, (10.5, 5.0), (10.5, 15.0), rules)   # the long way to pad 2
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    path = maze.find(board, "SIG", (8.0, 10.0, [pcbnew.F_Cu]), (12.0, 10.0, [pcbnew.F_Cu]), 0.09, rules,
                     {pcbnew.In2_Cu}, route)
    assert path and path[-1][2] == pcbnew.In2_Cu and path[-2][2] == pcbnew.F_Cu
    assert path[-1][:2] == path[-2][:2] and 9.3 < path[-1][0] < 10.5      # a via just past the fence
    assert all(p[2] == pcbnew.F_Cu for p in path[:-1])
    maze.draw(board, "SIG", path, 0.09, rules, route)
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    assert maze._pieces(board, "SIG", (8.0, 10.0, [pcbnew.F_Cu]))[1] == []


def test_maze_search_uses_a_blind_via_only_on_the_span_the_board_is_built_with():
    """Under a part on the bottom side no through via fits. Where the board's top layers are already
    drilled as a sub-laminate (the capture board's in-pad vias), a blind via on that span does: it
    meets only those layers. Without a span the same search finds nothing."""
    import pcbnew
    import maze
    board, rules = _maze_board([pcbnew.F_Cu, pcbnew.In1_Cu])
    board.SetCopperLayerCount(4)
    other = board.FindNet("OTHER")
    # the wall is on F.Cu and In1.Cu; In2.Cu is free, B.Cu is one solid pad of another net
    fp = pcbnew.FOOTPRINT(board)
    fp.SetReference("U9")
    pad = pcbnew.PAD(fp)
    pad.SetNumber("1")
    pad.SetShape(pcbnew.PAD_SHAPE_RECT)
    pad.SetSize(pcbnew.VECTOR2I(pcbnew.FromMM(19.0), pcbnew.FromMM(19.0)))
    pad.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(10.0), pcbnew.FromMM(10.0)))
    layers = pcbnew.LSET()
    layers.AddLayer(pcbnew.B_Cu)
    pad.SetLayerSet(layers)
    pad.SetNet(other)
    fp.Add(pad)
    board.Add(fp)
    ends = ((8.0, 10.0, [pcbnew.F_Cu]), (12.0, 10.0, [pcbnew.F_Cu]))
    assert maze.find(board, "SIG", ends[0], ends[1], 0.09, rules, set(), route) is None
    span = [pcbnew.F_Cu, pcbnew.In1_Cu, pcbnew.In2_Cu]
    path = maze.find(board, "SIG", ends[0], ends[1], 0.09, rules, set(), route, blind=span)
    assert path and {p[2] for p in path} == {pcbnew.F_Cu, pcbnew.In2_Cu}
    maze.draw(board, "SIG", path, 0.09, rules, route, blind=span)
    vias = [t for t in board.GetTracks() if t.Type() == pcbnew.PCB_VIA_T]
    assert len(vias) == 2 and all(v.GetViaType() == pcbnew.VIATYPE_BLIND for v in vias)
    assert all(list(v.GetLayerSet().CuStack()) == span for v in vias)             # never down to B.Cu


def test_maze_search_names_the_copper_it_has_to_move_and_moves_no_more_than_that():
    """With another net's track across the way on every layer there is no path. Told that the track
    may be moved, the search goes through it where that costs least and names the pieces it crossed:
    one segment on one layer. Copper it was not allowed to move stays a wall."""
    import pcbnew
    import maze
    ends = ((8.0, 10.0, [pcbnew.F_Cu]), (12.0, 10.0, [pcbnew.F_Cu]))
    board, rules = _maze_board([pcbnew.F_Cu, pcbnew.B_Cu])
    assert maze.find(board, "SIG", ends[0], ends[1], 0.09, rules, set(), route) is None
    hit = []
    path = maze.find(board, "SIG", ends[0], ends[1], 0.09, rules, set(), route, rip=lambda t: True, ripped=hit)
    assert path and {p[2] for p in path} == {pcbnew.F_Cu}                 # straight across, no via
    assert len(hit) == 1 and hit[0].GetNetname() == "OTHER" and hit[0].GetLayer() == pcbnew.F_Cu
    hit = []
    assert maze.find(board, "SIG", ends[0], ends[1], 0.09, rules, set(), route, rip=lambda t: False, ripped=hit) is None
    assert hit == []
    # a track that can be walked round is not moved: the detour is cheaper than the crossing
    board, rules = _maze_board([])
    route._add_track(board, board.FindNet("OTHER"), pcbnew.F_Cu, (10.0, 9.5), (10.0, 10.5), rules)
    hit = []
    assert maze.find(board, "SIG", ends[0], ends[1], 0.09, rules, set(), route, rip=lambda t: True, ripped=hit)
    assert hit == []


def test_a_walled_in_pad_is_freed_by_moving_the_net_in_its_way(tmp_path):
    """route._free on a real file, judged by KiCad's rule check: pad 1 of SIG stands inside a ring
    that is closed on the top layer by another net's only track between its two pads. The path goes
    through that track, the track is taken away, and the other net is routed again around the new
    one: both nets end up connected and no rule is broken. With that net declared fixed nothing may
    be moved, and the board is left exactly as it was."""
    import pcbnew
    board, _ = _maze_board([])
    rules = route.rules_for(board)
    other = board.FindNet("OTHER")
    wall = pcbnew.NETINFO_ITEM(board, "WALL")
    board.Add(wall)
    fp = pcbnew.FOOTPRINT(board)
    fp.SetReference("R2")
    for n, y in (("1", 8.0), ("2", 12.0)):
        pad = pcbnew.PAD(fp)
        pad.SetNumber(n)
        pad.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
        pad.SetShape(pcbnew.PAD_SHAPE_RECT)
        pad.SetSize(pcbnew.VECTOR2I(pcbnew.FromMM(0.4), pcbnew.FromMM(0.4)))
        pad.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(9.5), pcbnew.FromMM(y)))
        layers = pcbnew.LSET()
        layers.AddLayer(pcbnew.F_Cu)
        pad.SetLayerSet(layers)
        pad.SetNet(other)
        fp.Add(pad)
    board.Add(fp)
    route._add_track(board, other, pcbnew.F_Cu, (9.5, 8.0), (9.5, 12.0), rules)
    ring = [((9.0, 9.0), (7.0, 9.0)), ((7.0, 9.0), (7.0, 11.0)), ((7.0, 11.0), (9.0, 11.0))]
    for a, b in ring:
        route._add_track(board, wall, pcbnew.F_Cu, a, b, rules)
    for a, b in ring + [((9.0, 9.0), (9.0, 11.0))]:
        route._add_track(board, wall, pcbnew.B_Cu, a, b, rules)
    route._add_via(board, wall, 7.0, 10.0, rules)                # one net, one piece
    dst = str(tmp_path / "ring.kicad_pcb")
    kinds, open_now = route._save_checked(board, dst)
    assert kinds == {} and [route._open_link(u)[0] for u in open_now] == ["SIG"]
    link = route._open_link(open_now[0]) + (None,)
    before = route._tracks(board)

    assert route._free("ring", board, dst, {}, kinds, link, 2, [], fixed={"OTHER", "WALL"}) is None
    assert route._tracks(board) == before

    taken = []
    assert route._free("ring", board, dst, {}, kinds, link, 2, taken, fixed={"WALL"}) == []
    assert [(t.GetNetname(), t.GetLayer()) for t in taken] == [("OTHER", pcbnew.F_Cu)]
    errors, open_now = route._save_checked(board, dst)
    assert open_now == [] and errors == {}
    nets = {t.GetNetname() for t in board.GetTracks() if t.m_Uuid.AsString() not in before}
    assert nets == {"SIG", "OTHER"}                              # the new link, and the neighbour's new way


def test_a_flood_cut_in_two_by_a_searched_track_is_joined_up_again(tmp_path):
    """route._mend_floods on a real file: a strip of FLOOD on the bottom side joins two pads, and a track
    of SIG laid across the whole strip leaves one of them cut off. The connection SIG closed is kept:
    the piece cut off gets a path of its own, and the board ends with nothing open and no rule broken.
    (The closing search used to take such a track away and search again with the layer closed, and on
    the capture board that layer was the only one seven connections had a way on.)"""
    import pcbnew
    board, _ = _maze_board([])
    rules = route.rules_for(board)
    flood = pcbnew.NETINFO_ITEM(board, "FLOOD")
    board.Add(flood)
    fp = pcbnew.FOOTPRINT(board)
    fp.SetReference("C1")
    for n, y in (("1", 5.0), ("2", 15.0)):
        pad = pcbnew.PAD(fp)
        pad.SetNumber(n)
        pad.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
        pad.SetShape(pcbnew.PAD_SHAPE_RECT)
        pad.SetSize(pcbnew.VECTOR2I(pcbnew.FromMM(0.4), pcbnew.FromMM(0.4)))
        pad.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(10.0), pcbnew.FromMM(y)))
        layers = pcbnew.LSET()
        layers.AddLayer(pcbnew.B_Cu)
        pad.SetLayerSet(layers)
        pad.SetNet(flood)
        fp.Add(pad)
    board.Add(fp)
    zone = pcbnew.ZONE(board)
    zone.SetLayer(pcbnew.B_Cu)
    zone.SetNet(flood)
    outline = zone.Outline()
    outline.NewOutline()
    for x, y in ((8.5, 3.0), (11.5, 3.0), (11.5, 17.0), (8.5, 17.0)):
        outline.Append(pcbnew.FromMM(x), pcbnew.FromMM(y))
    zone.SetPadConnection(pcbnew.ZONE_CONNECTION_FULL)
    board.Add(zone)
    for pad in board.FindFootprintByReference("R1").Pads():
        pad.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
    dst = str(tmp_path / "flood.kicad_pcb")
    kinds, before = route._save_checked(board, dst)
    assert kinds == {} and [route._open_link(u)[0] for u in before] == ["SIG"]
    sig = board.FindNet("SIG")
    for x, out in ((8.0, 6.5), (12.0, 13.5)):                    # SIG: down beside each pad and across the strip
        route._add_track(board, sig, pcbnew.F_Cu, (x, 10.0), (out, 10.0), rules)
        route._add_via(board, sig, out, 10.0, rules)
    route._add_track(board, sig, pcbnew.B_Cu, (6.5, 10.0), (13.5, 10.0), rules)
    kinds, cut = route._save_checked(board, dst)
    assert kinds == {} and [route._open_link(u)[0] for u in cut] == ["FLOOD"]
    assert route._mend_floods(board, dst, {"FLOOD"}, before, kinds, rules, set())
    errors, open_now = route._save_checked(board, dst)
    assert open_now == [] and errors == {}
    assert any(t.GetNetname() == "FLOOD" for t in board.GetTracks())            # the piece cut off has its own way back


def test_walled_in_ends_are_freed_by_lifting_everything_round_them(tmp_path):
    """route._clear on a real file: the ring of test_a_walled_in_pad_is_freed..., but nothing is moved
    one net at a time. Every movable track within the radius of the two ends is lifted, the open
    connection is laid first and the lifted nets after it; all end up connected and no rule is
    broken. With no track inside the radius there is nothing to do and the board is left as it was."""
    import pcbnew
    board, _ = _maze_board([])
    rules = route.rules_for(board)
    other = board.FindNet("OTHER")
    for pad in board.FindFootprintByReference("R1").Pads():
        pad.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
    fp = pcbnew.FOOTPRINT(board)
    fp.SetReference("R2")
    for n, y in (("1", 8.0), ("2", 12.0)):
        pad = pcbnew.PAD(fp)
        pad.SetNumber(n)
        pad.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
        pad.SetShape(pcbnew.PAD_SHAPE_RECT)
        pad.SetSize(pcbnew.VECTOR2I(pcbnew.FromMM(0.4), pcbnew.FromMM(0.4)))
        pad.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(10.0), pcbnew.FromMM(y)))
        layers = pcbnew.LSET()
        layers.AddLayer(pcbnew.F_Cu)
        pad.SetLayerSet(layers)
        pad.SetNet(other)
        fp.Add(pad)
    board.Add(fp)
    for layer in (pcbnew.F_Cu, pcbnew.B_Cu):                     # OTHER's way: a wall between SIG's pads on both layers
        route._add_track(board, other, layer, (10.0, 0.7), (10.0, 19.3), rules)
    for y in (0.9, 19.1):
        route._add_via(board, other, 10.0, y, rules)
    dst = str(tmp_path / "wall.kicad_pcb")
    kinds, open_now = route._save_checked(board, dst)
    assert kinds == {} and [route._open_link(u)[0] for u in open_now] == ["SIG"]
    link = route._open_link(open_now[0]) + (None,)
    before = route._tracks(board)
    assert route._free("wall", board, dst, {}, kinds, link, 0, []) is None        # no path without moving a net
    assert route._clear("wall", board, dst, {}, kinds, link, 0.5) is None         # nothing within half a millimetre
    assert route._tracks(board) == before
    link = route._open_link(route._save_checked(board, dst)[1][0]) + (None,)
    assert route._clear("wall", board, dst, {}, kinds, link, 3.0) == []
    errors, open_now = route._save_checked(board, dst)
    assert open_now == [] and errors == {}
    assert {t.GetNetname() for t in board.GetTracks() if t.m_Uuid.AsString() not in before} >= {"SIG"}


def test_join_does_not_lay_a_second_track_on_copper_a_pad_already_has(tmp_path):
    """route.join_pads gives an isolated pad a short track to its net. A pad that already had a stub
    was "joined" to the end of that stub again on every clean-up run, one more identical track each
    time, while the open connection was somewhere else."""
    import pcbnew
    board, rules = _maze_board([])
    for pad in board.FindFootprintByReference("R1").Pads():
        pad.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
    route._add_track(board, board.FindNet("SIG"), pcbnew.F_Cu, (8.0, 10.0), (9.5, 10.0), rules)   # pad 1's stub
    dst = str(tmp_path / "join.kicad_pcb")
    pcbnew.SaveBoard(dst, board)
    done = route.join_pads(board, dst, rules)
    assert done == [("R1.2", (9.5, 10.0))]                       # pad 2 to the stub; nothing from pad 1
    assert len([t for t in board.GetTracks() if t.Type() == pcbnew.PCB_TRACE_T]) == 2


def test_freeing_a_connection_tries_again_without_the_net_that_found_no_way_back(monkeypatch):
    """The cheapest path through other nets' copper pushes the fewest nets, and one of them may have
    nowhere else to go. The attempt is then undone and made again with that net held where it is,
    until a path is found whose pushed nets all re-route."""
    held, undone = [], []

    def push(board, net, pair, depth, done, taken, plane_layers, keep):
        held.append(set(keep))
        return None if {"A", "B"} <= keep else ("A" if "A" not in keep else "B")

    class Board:
        GetLayerID = staticmethod(lambda name: 0)

    link = {"items": [{"uuid": "a", "description": "Pad [N]"}, {"uuid": "b", "description": ""}]}
    monkeypatch.setattr(route, "_push", push)
    monkeypatch.setattr(route, "_save_checked", lambda board, dst: ({}, [link]))
    monkeypatch.setattr(route, "_close_all", lambda *a, **k: ({}, [], []))
    monkeypatch.setattr(route, "_undo", lambda board, dst, had, removed: undone.append(1))
    monkeypatch.setattr(route, "_tracks", lambda board: set())
    monkeypatch.setattr(route, "_pair_nets", lambda board, coax=True: set())
    monkeypatch.setattr(route.maze, "ends", lambda board, ids: ((0, 0, [0]), (1, 1, [0])))
    assert route._free("x", Board(), "x.kicad_pcb", {}, {}, ("N", ("a", "b"), None), 2, []) == []
    assert held == [set(), {"A"}, {"A", "B"}] and len(undone) == 2
    # a net that cannot be freed whatever is held: it gives up after RETRIES, the board put back each time
    held.clear()
    undone.clear()
    monkeypatch.setattr(route, "_push", lambda board, net, pair, depth, done, taken, pl, keep:
                        held.append(1) or "Z%d" % len(held))
    assert route._free("x", Board(), "x.kicad_pcb", {}, {}, ("N", ("a", "b"), None), 2, []) is None
    assert len(held) == route.RETRIES == len(undone)


def test_only_signal_copper_outside_the_fanout_may_be_moved():
    """What a stuck connection may push aside (route._rippable): not a plane net, not a differential
    pair, nothing locked, and not the dogbones inside a fine-pitch array."""
    import pcbnew
    board, rules = _maze_board([])
    other = board.FindNet("OTHER")
    for name in ("GND", "CSI0_D0_P", "CSI0_D0_N", "LONE_P"):
        board.Add(pcbnew.NETINFO_ITEM(board, name))
    assert route._pair_nets(board) == {"CSI0_D0_P", "CSI0_D0_N"}
    for name in ("SIO0_P", "SIO0_N", "SIO0_T"):                  # a coax input and its termination: one line, not a pair
        board.Add(pcbnew.NETINFO_ITEM(board, name))
    assert {"SIO0_P", "SIO0_N"} <= route._pair_nets(board) and not {"SIO0_P", "SIO0_N"} & route._pair_nets(board, coax=False)
    may = route._rippable(board, {"GND"} | route._pair_nets(board))
    track = route._add_track(board, other, pcbnew.F_Cu, (1.0, 1.0), (2.0, 1.0), rules)
    assert may(track) and may(route._add_via(board, other, 3.0, 3.0, rules))
    for name in ("GND", "CSI0_D0_P"):
        assert not may(route._add_track(board, board.FindNet(name), pcbnew.F_Cu, (1.0, 2.0), (2.0, 2.0), rules))
    assert may(route._add_track(board, board.FindNet("LONE_P"), pcbnew.F_Cu, (1.0, 3.0), (2.0, 3.0), rules))
    track.SetLocked(True)
    assert not may(track)
    # a fine-pitch array: a ball's own via beside it and the stub to it stay; another net's via in
    # the same gap, or this net's track on another layer under the array, is routing like any other
    fp = pcbnew.FOOTPRINT(board)
    fp.SetReference("U9")
    for i in range(4):
        for k in range(4):
            pad = pcbnew.PAD(fp)
            pad.SetNumber(f"{'ABCD'[i]}{k + 1}")
            pad.SetShape(pcbnew.PAD_SHAPE_RECT)
            pad.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
            pad.SetSize(pcbnew.VECTOR2I(pcbnew.FromMM(0.25), pcbnew.FromMM(0.25)))
            pad.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(5.0 + 0.6 * i), pcbnew.FromMM(5.0 + 0.6 * k)))
            ls = pcbnew.LSET()
            ls.AddLayer(pcbnew.F_Cu)
            pad.SetLayerSet(ls)
            pad.SetNet(other if (i, k) == (1, 1) else board.FindNet("LONE_P"))
            fp.Add(pad)
    board.Add(fp)
    may = route._rippable(board, {"GND"})
    lone = board.FindNet("LONE_P")
    assert not may(route._add_via(board, other, 5.9, 5.9, rules))                               # B2's dogbone via
    assert not may(route._add_track(board, other, pcbnew.F_Cu, (5.6, 5.6), (5.9, 5.9), rules))   # and its stub
    assert may(route._add_track(board, other, pcbnew.B_Cu, (5.6, 5.6), (5.9, 5.9), rules))       # the same on the other side
    assert may(route._add_via(board, other, 6.5, 6.5, rules))                                    # a gap away from its ball
    assert not may(route._add_via(board, lone, 6.5, 6.5, rules))                                 # which is another ball's fanout
    assert may(route._add_via(board, other, 9.0, 9.0, rules))


def _pad(board, ref, net, x, y, size, layer=None):
    """One SMD pad of `net` (a footprint of its own) on F.Cu or `layer`, `size` (w, h) in mm."""
    import pcbnew
    info = board.FindNet(net) or pcbnew.NETINFO_ITEM(board, net)
    board.Add(info)
    fp = pcbnew.FOOTPRINT(board)
    fp.SetReference(ref)
    pad = pcbnew.PAD(fp)
    pad.SetNumber("1")
    pad.SetShape(pcbnew.PAD_SHAPE_RECT)
    pad.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
    pad.SetSize(pcbnew.VECTOR2I(pcbnew.FromMM(size[0]), pcbnew.FromMM(size[1])))
    pad.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(x), pcbnew.FromMM(y)))
    ls = pcbnew.LSET()
    ls.AddLayer(pcbnew.F_Cu if layer is None else layer)
    pad.SetLayerSet(ls)
    pad.SetNet(info)
    fp.Add(pad)
    board.Add(fp)
    return pad


def test_plane_pads_get_their_via_before_the_router():
    """route.plane_vias: every surface pad of a plane net gets a locked via and a locked stub to it
    before anything else is routed, so no other net's track can box it in. A pad with no spot of
    its own shares a neighbour's via by a straight track. A pad that already has copper is left alone. On a board whose
    build has filled vias, a fine-pitch pad gets the via in its own land, filled and capped, and
    takes no room beside its row; without that build it gets one beside it."""
    import math
    import pcbnew
    board, rules = _maze_board([])
    a = _pad(board, "C1", "GND", 5.0, 5.0, (0.4, 0.4))
    assert route.plane_vias(board, {"In1.Cu": "GND"}, rules) == (["C1.1"], [])
    # C2 has no room of its own: no via may stand anywhere on the board any more
    _pad(board, "C2", "GND", 5.0, 5.7, (0.4, 0.4))
    keep = pcbnew.ZONE(board)
    keep.SetIsRuleArea(True)
    keep.SetDoNotAllowVias(True)
    keep.SetDoNotAllowTracks(False)
    keep.SetLayerSet(pcbnew.LSET.AllCuMask())
    o = keep.Outline()
    o.NewOutline()
    for px, py in ((0.0, 0.0), (20.0, 0.0), (20.0, 20.0), (0.0, 20.0)):
        o.Append(pcbnew.FromMM(px), pcbnew.FromMM(py))
    board.Add(keep)
    assert route.plane_vias(board, {"In1.Cu": "GND"}, rules) == (["C2.1"], [])
    vias = [t for t in board.GetTracks() if t.Type() == pcbnew.PCB_VIA_T]
    stubs = [t for t in board.GetTracks() if t.Type() == pcbnew.PCB_TRACE_T]
    assert len(vias) == 1 and len(stubs) == 2 and all(t.IsLocked() and t.GetNetname() == "GND" for t in vias + stubs)
    c = vias[0].GetPosition()
    assert 0.2 < math.hypot(c.x / 1e6 - 5.0, c.y / 1e6 - 5.0) <= route.PLANE_REACH + 0.2 and not a.HitTest(c)
    assert route.plane_vias(board, {"In1.Cu": "GND"}, rules) == ([], [])           # both have copper now
    assert not [t for t in board.GetTracks() if t.GetNetname() == "SIG"]            # a signal pad gets nothing

    for in_pad in (True, False):
        board, rules = _maze_board([])
        board.GetDesignSettings().m_ViasMinSize = pcbnew.FromMM(0.2)
        board.GetDesignSettings().m_MinThroughDrill = pcbnew.FromMM(0.1)
        pin = _pad(board, "P1", "GND", 5.0, 5.0, (0.23, 0.66))
        assert route.plane_vias(board, {"In1.Cu": "GND"}, rules, in_pad=in_pad) == (["P1.1"], [])
        via = [t for t in board.GetTracks() if t.Type() == pcbnew.PCB_VIA_T][0]
        assert (via.GetPosition() == pin.GetPosition()) == in_pad and via.IsLocked()
        assert (via.GetFillingMode() == pcbnew.FILLING_MODE_FILLED) == in_pad
        assert in_pad == (not [t for t in board.GetTracks() if t.Type() == pcbnew.PCB_TRACE_T])


def test_the_release_readme_names_the_filled_and_the_blind_vias():
    """A drill file does not say which vias are filled or how far a blind one goes; the release
    README lists the vias by kind (fab_release.via_kinds)."""
    import fab_release
    import pcbnew
    board, rules = _maze_board([])
    other = board.FindNet("OTHER")
    route._add_via(board, other, 3.0, 3.0, rules)
    route._add_via(board, other, 4.0, 3.0, rules)
    filled = route._add_via(board, other, 5.0, 3.0, rules._replace(via_d=0.45, via_drill=0.2))
    filled.SetFillingMode(pcbnew.FILLING_MODE_FILLED)
    assert fab_release.via_kinds(board) == [("through, 0.25 mm land, 0.1 mm drill", 2),
                                            ("through, 0.45 mm land, 0.2 mm drill, filled and capped", 1)]


def test_a_plane_via_keeps_out_of_a_fine_pitch_array_when_it_can(monkeypatch):
    """A ground pad on the other side, under a fine-pitch array: the nearest place for its via is a
    gap between the array's pads, which the array's own pads need to change layer. route.plane_vias
    looks PLANE_FAR further and takes a spot outside the array's field; with nothing further to
    look at, it takes the gap."""
    import pcbnew
    for far, outside in ((route.PLANE_FAR, True), (0.0, False)):
        monkeypatch.setattr(route, "PLANE_FAR", far)
        board, rules = _maze_board([])
        fp = pcbnew.FOOTPRINT(board)
        fp.SetReference("U9")
        for i in range(4):
            for k in range(4):
                pad = pcbnew.PAD(fp)
                pad.SetNumber(f"{'ABCD'[i]}{k + 1}")
                pad.SetShape(pcbnew.PAD_SHAPE_RECT)
                pad.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
                pad.SetSize(pcbnew.VECTOR2I(pcbnew.FromMM(0.25), pcbnew.FromMM(0.25)))
                pad.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(5.0 + 0.6 * i), pcbnew.FromMM(5.0 + 0.6 * k)))
                ls = pcbnew.LSET()
                ls.AddLayer(pcbnew.F_Cu)
                pad.SetLayerSet(ls)
                pad.SetNet(board.FindNet("OTHER"))
                fp.Add(pad)
        board.Add(fp)
        assert route._array_grid(fp) is not None
        _pad(board, "C1", "GND", 5.6, 5.6, (0.2, 0.2), layer=pcbnew.B_Cu)
        assert route.plane_vias(board, {"In1.Cu": "GND"}, rules) == (["C1.1"], [])
        via = [t for t in board.GetTracks() if t.Type() == pcbnew.PCB_VIA_T][0]
        x, y = via.GetPosition().x / 1e6, via.GetPosition().y / 1e6
        assert (not (4.7 <= x <= 7.1 and 4.7 <= y <= 7.1)) == outside, (far, x, y)


def test_supply_vias_take_the_size_the_board_gives_them(monkeypatch):
    """route.supply_copper lays the areas and vias a board description lists, for any board that
    lists some: a via may name its own land and drill (the frame's 0.25 mm via in a 0.23 mm plug
    pad), one inside a pad is filled and capped, and the pads under an area are the ones the
    router is not asked to reach. A narrow area is copper to every other net's search (a via of
    another net in it would cut it), a wide one is not. A via that comes out in another net's pad
    stops the run."""
    import pcbnew
    board, rules = _maze_board([])
    pin = _pad(board, "P9", "VCC", 5.0, 5.0, (0.23, 0.66))

    class Model:
        h = 20.0                                             # board coordinates: x - 100, 120 - y on the sheet
        pours = [("F.Cu", "VCC", -95.2, 114.5, -94.8, 115.5), ("F.Cu", "VCC", -90.0, 105.0, -88.0, 107.0)]
        vias = [("VCC", -95.0, 115.0, 0.25, 0.1), ("VCC", -93.0, 115.0)]

    monkeypatch.setitem(route._MODELS, "x", Model)
    joined = route.supply_copper(board, "x")
    assert [(ref, pad.GetNumber()) for ref, pad in joined] == [("P9", "1")]
    vias = sorted((t for t in board.GetTracks() if t.Type() == pcbnew.PCB_VIA_T), key=lambda t: t.GetPosition().x)
    assert [(round(v.GetFrontWidth() / 1e6, 3), round(v.GetDrill() / 1e6, 3)) for v in vias] == [(0.25, 0.1), route.SUPPLY_VIA]
    assert vias[0].GetPosition() == pin.GetPosition() and all(v.IsLocked() and v.GetNetname() == "VCC" for v in vias)
    assert [v.GetFillingMode() == pcbnew.FILLING_MODE_FILLED for v in vias] == [True, False]
    assert sum(1 for z in board.Zones() if not z.GetIsRuleArea() and z.GetNetname() == "VCC") == 2
    strips = route.supply_strips(board)                       # the 0.4 mm one; the 2 mm square is left out
    assert [(layer, net) for layer, net, _ in strips] == [(pcbnew.F_Cu, "VCC")]
    assert strips[0][2][2:4] == (pytest.approx(0.4, abs=1e-4), pytest.approx(1.0, abs=1e-4))
    seen = lambda net: [sh for sh in route._copper(board, net, (0.0, 0.0, 20.0, 20.0), rules)[0].get(pcbnew.F_Cu, [])
                        if sh[0] == "r" and sh[1] == strips[0][2]]
    assert len(seen("SIG")) == 1 and seen("VCC") == []
    Model.vias = [("VCC", -92.0, 110.0)]                     # R1.1, of net SIG, is at (8, 10) on the sheet
    with pytest.raises(SystemExit, match="comes out R1.1"):
        route.supply_copper(board, "x")


def test_a_boxed_in_plane_pad_uses_the_exposed_pad_of_its_net():
    """A decoupling capacitor under a package: the package's exposed pad covers everything within
    reach on the other side, and a via may stand in no pad. That pad is ground, and a via in it is a
    thermal via: the capacitor's ground pad gets one there, filled and capped. Under a pad of
    another net, or one too small to be an exposed pad, it gets none."""
    import pcbnew
    for net, size, served in (("GND", 4.0, True), ("OTHER", 4.0, False), ("GND", route.EXPOSED_PAD - 0.2, False)):
        board, rules = _maze_board([])
        _pad(board, "C1", "GND", 5.0, 5.0, (0.3, 0.3))
        big = _pad(board, "U1", net, 5.0, 5.0, (size, size), layer=pcbnew.B_Cu)
        done, none = route.plane_vias(board, {"In1.Cu": "GND"}, rules, reach=0.4)
        assert ("C1.1" in done) == served and ("C1.1" in none) != served, (net, size, done, none)
        near = [t for t in board.GetTracks() if t.Type() == pcbnew.PCB_VIA_T and big.HitTest(t.GetPosition())]
        assert bool(near) == served
        assert all(v.GetFillingMode() == pcbnew.FILLING_MODE_FILLED and v.IsLocked() and v.GetNetname() == "GND" for v in near)


def test_supply_copper_of_the_cards_and_the_frame_is_drawn_for_its_current(design):
    """The supply paths of an amp or more on the cards and the frame are areas and vias in the board
    descriptions, like the compute board's: every area names a net and a copper layer of its board
    and lies on it, every pin of the plug that carries the rail is under one (so all its 0.3 A
    contacts are in parallel), the widths and via counts come from the audit's own IPC-2221
    functions, and an area narrower than its current needs is refused."""
    import si_audit
    assert adapters.rail_width(0.875, True, rise=10.0) == pytest.approx(0.25, abs=0.051)      # the audit's own example
    for amps, outer in ((3.53, False), (1.18, True), (0.86, False)):
        w = adapters.rail_width(amps, outer)
        assert si_audit.rise_at(amps, si_audit.ampacity(w, outer)) <= 20.0 + 1e-6
        assert si_audit.rise_at(amps, si_audit.ampacity(w - 0.05, outer)) > 20.0
    assert adapters.rail_vias(3.53) * si_audit.via_ampacity(0.2) >= si_audit.rail_need(3.53, 20.0)
    assert (adapters.rail_vias(3.53) - 1) * si_audit.via_ampacity(0.2) < si_audit.rail_need(3.53, 20.0)
    built = {b.slug: b for b in design["boards"]}
    for slug, rails in (("uno_adp_gmsl", {"VCAM"}), ("uno_adp_gmsl12", {"VCAM", "+5V"}), ("uno_adp_hdmi", {"VCAM", "+5V_CAM"}),
                        ("uno_som", {"VPH_PWR"})):
        b = built[slug]
        names = model.Stack(b.layers, b.thickness).names
        assert {net for _, net, *_ in b.pours} == rails, slug
        assert {v[0] for v in b.vias} <= rails
        for layer, net, x0, y0, x1, y1 in b.pours:
            assert layer in names and layer not in model.PLANES[slug], (slug, layer)
            assert 0 < x0 < x1 < b.w and 0 < y0 < y1 < b.h, (slug, net, x0, y0, x1, y1)
        plug = [p for p in b.parts if p.key.startswith("DF40")]
        on = {(p.ref, pin) for p in plug for pin, net in p.pins.items() if net in rails}
        assert len(on) >= (24 if slug == "uno_som" else 16)
    # P1's sixteen VCAM pins on a card, and the frame's 24 VPH_PWR pins: each pad's centre is under an area
    for slug, ref, net in (("uno_adp_gmsl12", "P1", "VCAM"), ("uno_adp_gmsl", "P1", "VCAM"), ("uno_adp_hdmi", "P1", "VCAM")):
        b = built[slug]
        pins = [n for n, name in enumerate(capture.j2_pins(), 1) if name == net]
        for n in pins:
            x, y = adapters._p1_xy(b, n)
            assert any(net == pn and layer == "B.Cu" and x0 <= x <= x1 and y0 <= y <= y1
                       for layer, pn, x0, y0, x1, y1 in b.pours), (slug, n)
    frame = built["uno_som"]
    for ref, pins in som.LINK.items():
        for n, name in enumerate(pins, 1):
            if name == "VPH_PWR":
                x, y = som._pin_xy(ref, n)
                assert any(x0 <= x <= x1 and y0 <= y <= y1 for _, _, x0, y0, x1, y1 in frame.pours), (ref, n)
    assert sum(len(v) == 5 for v in frame.vias) == 9          # a via in each of P2's nine outer-row pins, the frame's own size
    card, start = built["uno_adp_gmsl12"], len(model.errors)
    errs = new_errors(lambda: adapters._strip(card, "In4.Cu", "VCAM", 3.53, 1.0, 1.0, 9.0, 2.0))
    assert len(errs) == 1 and "3.53 A needs" in errs[0], errs
    del card.pours[-1]
    del model.errors[start:]


def test_escape_vias_are_listed_for_pins_that_exist(design):
    """route.ESCAPES names pins by number; a pin renumbered in a board script must not silently lose its
    via. On the cards every listed pin is a CSI-2 output of a deserializer, or a signal pin of a
    micro-HDMI socket's second row; on the compute board it is the ideal diode's gate or a low-speed
    pin of the plug to the capture board (its nets come from the capture board, so the built board is read)."""
    built = {b.slug: b for b in design["boards"]}
    wanted = {"uno_adp_gmsl12": lambda n: n.startswith(("CSI", "CAM_I2C0_")) or n.endswith("_FB"),
              "uno_adp_hdmi": lambda n: n.startswith("CAM"),
              # the three TPS54560s' boot, enable, timing, feedback and compensation pins (28 Dec)
              "uno_compute": lambda n: n in ("REV_GATE", "CSI3_D0_P", "+5V_BST") or (n and not n.startswith(("CSI", "+", "VCAM", "GND")))
              or n.endswith(("_BST", "_EN", "_RT", "_FB", "_COMP")),
              # ... and, since 2 Dec, plug pins 30 and 40: the SPI clock and the interrupt, open on a route
              "uno_som": lambda n: n.startswith(("WL_SDIO_", "CSI")) or n in ("SPI_SCLK", "HOST_IRQ_N"),
              # the power protector's I2C data pin and its fourth camera's supply pin
              "uno_adp_gmsl": lambda n: n == "CAM_I2C0_SDA" or n.endswith("_PWR"),
              # a +3V3 pin of an RS-232 transceiver in the edge row, a GND pin of J3, a CAN RXD pin, an outer-ring
              # ball of the FPGA with a slow line, or one of J1's slow pins: never a camera lane or a supply pin of J1
              "uno_capture": lambda n: n in capture.nets18 + capture.nets33 or n.startswith((
                  "+3V3", "GND", "SPI_", "PPS_", "HOST_IRQ", "CFG_", "CAPT_P", "RS485_", "RS232_", "JTAG_", "CLK25_",
                  "LED_", "CAM_", "SD0_REXT")) or n.endswith("_FB")}
    for slug, parts in route.ESCAPES.items():
        by_ref = {p.ref: p for p in built[slug].parts}
        for ref, pins in parts.items():
            assert ref in by_ref, ref
            nets = {str(k): v for k, v in by_ref[ref].pins.items()}
            for pin in pins.split():
                assert wanted[slug](nets.get(pin, "")), (slug, ref, pin, nets.get(pin))


def test_an_escape_via_stands_further_off_when_a_pad_lies_under_the_pin(monkeypatch):
    """route.escape: with another net's pad on the other side under the pin and everything round it,
    no through via fits within the usual reach; the via then goes to the nearest spot within
    ESCAPE_FAR, at the end of a straight stub, locked like any escape."""
    import math
    import pcbnew
    board, rules = _maze_board([])
    monkeypatch.setitem(route.ESCAPES, "x", {"R1": "1"})
    assert route.escape(board, "x", rules) == 1
    near = [t for t in board.GetTracks() if t.Type() == pcbnew.PCB_VIA_T][0].GetPosition()
    assert math.hypot(near.x / 1e6 - 8.0, near.y / 1e6 - 10.0) <= 1.0
    board, rules = _maze_board([])
    _pad(board, "L1", "OTHER", 8.0, 10.0, (3.0, 3.0), layer=pcbnew.B_Cu)
    assert route.escape(board, "x", rules) == 1
    via = [t for t in board.GetTracks() if t.Type() == pcbnew.PCB_VIA_T][0]
    far = math.hypot(via.GetPosition().x / 1e6 - 8.0, via.GetPosition().y / 1e6 - 10.0)
    assert 1.5 < far <= route.ESCAPE_FAR and via.IsLocked() and via.GetNetname() == "SIG"
    stub = [t for t in board.GetTracks() if t.Type() == pcbnew.PCB_TRACE_T and t.GetNetname() == "SIG"]
    assert len(stub) == 1 and stub[0].GetLength() / 1e6 == pytest.approx(far, abs=1e-3) and stub[0].IsLocked()


def test_a_track_keep_out_holds_on_its_own_layers_only():
    """A rule area that forbids tracks on one layer (the one over a supply area on an inner layer)
    says nothing about a track on another: route.keepouts gives each area's layers, and a track is
    tested against the areas of its own layer. A via goes through every layer and meets them all."""
    import pcbnew
    board, rules = _maze_board([])
    for no_via in (False, True):
        keep = pcbnew.ZONE(board)
        keep.SetIsRuleArea(True)
        keep.SetDoNotAllowTracks(True)
        keep.SetDoNotAllowVias(no_via)
        keep.SetLayer(pcbnew.B_Cu)
        o = keep.Outline()
        o.NewOutline()
        x0 = 14.0 if no_via else 2.0
        for px, py in ((x0, 2.0), (x0 + 4.0, 2.0), (x0 + 4.0, 6.0), (x0, 6.0)):
            o.Append(pcbnew.FromMM(px), pcbnew.FromMM(py))
        board.Add(keep)
    areas = route.keepouts(board)
    assert sorted(a[3] == {pcbnew.B_Cu} for a in areas) == [True, True]
    copper = ({}, [], [])
    assert not route.track_fits((1.0, 4.0), (7.0, 4.0), pcbnew.B_Cu, copper, rules, areas)
    assert route.track_fits((1.0, 4.0), (7.0, 4.0), pcbnew.F_Cu, copper, rules, areas)
    assert route.via_fits((4.0, 4.0), copper, route.board_edges(board), rules, areas)       # vias are allowed in the first
    assert not route.via_fits((16.0, 4.0), copper, route.board_edges(board), rules, areas)  # and in the second on no layer
    assert route._in_keepout([((2.0, 2.0, 6.0, 6.0), False, True)], (4.0, 4.0), "track", rules, pcbnew.F_Cu)   # no layers given: all


def test_a_pair_side_is_not_closed_by_a_path_that_goes_a_long_way_round():
    """route._way_round: the search takes any free path, and for one side of a differential pair a
    path several times the straight way is a connection but no longer a pair. Such a path is
    refused for a pair's side and taken for any other net."""
    import pcbnew
    board, rules = _maze_board([])
    for name in ("CSI0_D0_P", "CSI0_D0_N", "SIO0_P", "SIO0_N", "SIO0_T"):
        board.Add(pcbnew.NETINFO_ITEM(board, name))
    ends = [(8.0, 10.0, [pcbnew.F_Cu]), (12.0, 10.0, [pcbnew.F_Cu])]
    direct = [(8.0, 10.0, pcbnew.F_Cu), (12.0, 10.0, pcbnew.F_Cu)]
    detour = [(8.0, 10.0, pcbnew.F_Cu), (8.0, 2.0, pcbnew.F_Cu), (12.0, 2.0, pcbnew.F_Cu), (12.0, 10.0, pcbnew.F_Cu)]   # 20 mm for 4
    assert route._pair_side(board, "CSI0_D0_P") and not route._pair_side(board, "SIG") and not route._pair_side(board, "SIO0_P")
    assert not route._way_round(board, "CSI0_D0_P", ends, direct) and route._way_round(board, "CSI0_D0_P", ends, detour)
    assert not route._way_round(board, "SIG", ends, detour) and not route._way_round(board, "SIO0_P", ends, detour)
    slack = [(8.0, 10.0, pcbnew.F_Cu), (8.0, 8.0, pcbnew.F_Cu), (12.0, 8.0, pcbnew.F_Cu), (12.0, 10.0, pcbnew.F_Cu)]    # 8 mm for 4
    assert not route._way_round(board, "CSI0_D0_N", ends, slack)


def test_a_late_escape_via_takes_away_only_signal_copper_in_its_way():
    """route.re_escape on a routed board: the via goes beside the pin at the spot that needs the
    fewest other tracks taken away, and only signal copper may go. With a pair's track in the way
    instead, nothing is taken and no via is placed."""
    import pcbnew
    board, rules = _maze_board([])
    other = board.FindNet("OTHER")
    # a ring of another net's track round R1.1 at 0.35 mm on F.Cu, the only layer of the pad
    ring = [(8.0 + 0.35 * dx, 10.0 + 0.35 * dy) for dx, dy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    for a, b in zip(ring, ring[1:] + ring[:1]):
        route._add_track(board, other, pcbnew.F_Cu, a, b, rules)
    for a, b in zip(ring, ring[1:] + ring[:1]):       # and on B.Cu, so a through via has no free spot
        route._add_track(board, other, pcbnew.B_Cu, a, b, rules)
    done = route.re_escape(board, "x", rules, pins={"R1": "1"})
    assert done and done[0][0] == "R1.1" and done[0][1] == ["OTHER"]
    vias = [t for t in board.GetTracks() if t.Type() == pcbnew.PCB_VIA_T and t.GetNetname() == "SIG"]
    assert len(vias) == 1 and vias[0].IsLocked()
    # run again: the pin has its via, so nothing changes
    assert route.re_escape(board, "x", rules, pins={"R1": "1"}) == []

    board, rules = _maze_board([])
    for name in ("CSI0_D0_P", "CSI0_D0_N"):
        board.Add(pcbnew.NETINFO_ITEM(board, name))
    pair = board.FindNet("CSI0_D0_P")
    for layer in (pcbnew.F_Cu, pcbnew.B_Cu):
        for a, b in zip(ring, ring[1:] + ring[:1]):
            route._add_track(board, pair, layer, a, b, rules)
    before = len(board.GetTracks())
    assert route.re_escape(board, "x", rules, pins={"R1": "1"}) == []
    assert len(board.GetTracks()) == before


def test_a_late_escape_of_an_array_ball_can_be_a_via_in_its_pad(monkeypatch):
    """route._late_pad_via: a ball of a via-in-pad array gets the via in its pad when only copper
    that may move is in its way, and that copper goes. With copper that may not move there, or on a
    part that is not such an array, nothing is placed and nothing is taken."""
    import pcbnew
    board, _ = _maze_board([])
    fp = pcbnew.FOOTPRINT(board)
    fp.SetReference("U1")
    for r in range(4):
        for c in range(4):
            pad = pcbnew.PAD(fp)
            pad.SetNumber("ABCD"[r] + str(c + 1))
            pad.SetShape(pcbnew.PAD_SHAPE_CIRCLE)
            pad.SetSize(pcbnew.VECTOR2I(pcbnew.FromMM(0.3), pcbnew.FromMM(0.3)))
            pad.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(14.5 + c * 0.5), pcbnew.FromMM(14.5 + r * 0.5)))
            layers = pcbnew.LSET()
            layers.AddLayer(pcbnew.F_Cu)
            pad.SetLayerSet(layers)
            pad.SetNet(board.FindNet("SIG"))
            fp.Add(pad)
    board.Add(fp)
    ball = next(p for p in fp.Pads() if p.GetNumber() == "A1")
    rules = route.rules_for(board)
    under = route._add_track(board, board.FindNet("OTHER"), pcbnew.B_Cu, (14.5, 13.0), (14.5, 16.5), rules)
    movable = lambda t: t.GetNetname() == "OTHER" and not t.IsLocked()   # noqa: E731
    assert route._late_pad_via(board, "x", "U1", ball, movable, 0.05) is None        # not a via-in-pad array
    monkeypatch.setitem(route.VIA_IN_PAD, "x", ["U1"])
    under.SetLocked(True)
    assert route._late_pad_via(board, "x", "U1", ball, movable, 0.05) is None
    assert len(board.GetTracks()) == 1
    under.SetLocked(False)
    assert route._late_pad_via(board, "x", "U1", ball, movable, 0.05) == ["OTHER"]
    left = list(board.GetTracks())
    assert len(left) == 1 and left[0].Type() == pcbnew.PCB_VIA_T and left[0].IsLocked()
    assert left[0].GetPosition() == ball.GetPosition() and left[0].GetNetname() == "SIG"
    assert left[0].GetWidth(pcbnew.F_Cu) == pcbnew.FromMM(route.VIA_IN_PAD_SIZE[0])


def test_a_part_moved_in_the_generator_is_moved_on_the_routed_board(tmp_path):
    """route.sync_placement: a part whose row in the placement file differs from the routed board is
    put there, on the side and at the rotation the file gives; the unlocked copper that led to its
    old pads goes, locked copper stays, and a part already in place is left alone."""
    import pcbnew
    board, rules = _maze_board([])
    route._add_track(board, board.FindNet("SIG"), pcbnew.F_Cu, (8.0, 10.0), (8.0, 14.0), rules)
    route._add_track(board, board.FindNet("SIG"), pcbnew.F_Cu, (8.0, 14.0), (12.0, 14.0), rules)
    route._add_track(board, board.FindNet("SIG"), pcbnew.F_Cu, (12.0, 10.0), (12.0, 14.0), rules)
    route._add_via(board, board.FindNet("SIG"), 5.0, 5.0, rules).SetLocked(True)
    pos = tmp_path / "x_pos.csv"
    head = "Ref,Val,Package,PosX,PosY,Rot,Side\n"
    pos.write_text(head + '"R1","1k","R",0.000000,0.000000,0.000000,top\n')   # where it is: nothing to do
    assert route.sync_placement(board, str(pos)) == []
    pos.write_text(head + '"R1","1k","R",15.000000,-6.000000,90.000000,bottom\n')
    assert route.sync_placement(board, str(pos)) == ["R1"]
    fp = board.FindFootprintByReference("R1")
    assert (fp.GetPosition().x, fp.GetPosition().y) == (pcbnew.FromMM(15.0), pcbnew.FromMM(6.0))
    assert fp.IsFlipped() and round(fp.GetOrientationDegrees()) == 90
    left = list(board.GetTracks())
    assert len(left) == 1 and left[0].Type() == pcbnew.PCB_VIA_T and left[0].IsLocked()
    assert route.sync_placement(board, str(pos)) == []
    # Moved back onto other nets' copper: the track across pad 1 goes, with the end of it that then
    # leads nowhere; what still reaches that net's pad stays, and so does a locked track too close.
    other = board.FindNet("OTHER")
    r2 = pcbnew.FOOTPRINT(board)
    r2.SetReference("R2")
    pad = pcbnew.PAD(r2)
    pad.SetNumber("1")
    pad.SetShape(pcbnew.PAD_SHAPE_RECT)
    pad.SetSize(pcbnew.VECTOR2I(pcbnew.FromMM(0.4), pcbnew.FromMM(0.4)))
    pad.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(10.0), pcbnew.FromMM(13.0)))
    layers = pcbnew.LSET()
    layers.AddLayer(pcbnew.F_Cu)
    pad.SetLayerSet(layers)
    pad.SetNet(other)
    r2.Add(pad)
    board.Add(r2)
    route._add_track(board, other, pcbnew.F_Cu, (6.0, 9.0), (8.0, 9.0), rules)
    route._add_track(board, other, pcbnew.F_Cu, (8.0, 9.0), (8.0, 11.0), rules)
    kept = route._add_track(board, other, pcbnew.F_Cu, (8.0, 11.0), (10.0, 13.0), rules)
    locked = route._add_track(board, other, pcbnew.F_Cu, (12.3, 9.0), (12.3, 11.0), rules)   # 0.055 mm from pad 2
    locked.SetLocked(True)
    pos.write_text(head + '"R1","1k","R",0.000000,0.000000,0.000000,top\n')
    assert route.sync_placement(board, str(pos), rules) == ["R1"]
    ids = {t.m_Uuid.AsString() for t in board.GetTracks() if t.GetNetname() == "OTHER"}
    assert ids == {kept.m_Uuid.AsString(), locked.m_Uuid.AsString()}


def test_every_driver_the_capture_driver_names_is_built():
    """uno_capture creates I2C and platform devices by name. A name with no module behind it, or a
    module left out of the build, is a device that never binds, and nothing else would notice."""
    src = os.path.join(model.ROOT, "src")
    capture_c = open(os.path.join(src, "kernel", "uno_capture.c")).read()
    built = re.findall(r"(\w+/\w+)\.o", open(os.path.join(src, "Kbuild")).read())
    ours = set(re.findall(r'I2C_BOARD_INFO\("(uno_\w+)"', capture_c))
    assert ours == {"uno_max96724", "uno_max20087"}
    for name in ours:
        path = next((p for p in built if p.endswith("/" + name)), None)
        assert path, f"{name} is not in src/Kbuild"
        assert '{ "%s" }' % name in open(os.path.join(src, path + ".c")).read()
    assert 'platform_device_register_data(dev, "uno-can"' in capture_c and "kernel/uno_can" in built
    can = open(os.path.join(src, "kernel", "uno_can.c")).read()
    assert '.name = "uno-can"' in can and 'MODULE_ALIAS("platform:uno-can")' in can
    # the UARTs' tty driver is the second child device: same contract, same order on the way out
    assert 'platform_device_register_data(dev, "uno-tty"' in capture_c and "kernel/uno_tty" in built
    tty = open(os.path.join(src, "kernel", "uno_tty.c")).read()
    assert '.name = "uno-tty"' in tty and 'MODULE_ALIAS("platform:uno-tty")' in tty
    tty_unbind = tty[tty.index("static void uno_tty_unbind"):tty.index("/* A platform driver's remove")]
    assert tty_unbind.index("uno_capture_tap(u->fpga, UNO_SRC_UART, NULL)") < tty_unbind.index("uno_tty_free(u)")
    # the tap comes off before the interfaces go, and the child before anything it uses
    unbind = can[can.index("static void uno_can_unbind"):can.index("/* A platform driver's remove")]
    assert unbind.index("uno_capture_tap(bus->fpga, UNO_SRC_CAN, NULL)") < unbind.index("uno_can_free(bus)")
    teardown = capture_c[capture_c.index("static void uno_teardown"):]
    assert teardown.index("platform_device_unregister(uno->can)") < teardown.index("disable_irq(spi->irq)")
    assert teardown.index("platform_device_unregister(uno->tty)") < teardown.index("disable_irq(spi->irq)")
    # every rate the CAN driver offers is a whole number of the FPGA's clocks, eight or more
    rates = [int(r) for r in re.search(r"uno_can_rates\[\] = \{([^}]*)\}", can).group(1).replace("\n", " ").split(",") if r.strip()]
    assert rates and all(25_000_000 % r == 0 and 25_000_000 // r >= 8 for r in rates)


def test_a_searched_path_that_breaks_a_rule_is_removed_alone(monkeypatch):
    """The paths the search adds used to be judged as one batch, so two that shorted cost the capture
    board the forty that did not. Each is now checked by itself."""
    links = [{"items": [{"uuid": n + "a", "description": f"Pad [{n}]"}, {"uuid": n + "b", "description": ""}]}
             for n in ("N1", "N2", "N3")]
    drawn = []

    def checked(board, dst):
        errors = {"shorting_items": 1} if "N2" in drawn else {}
        return errors, [u for u in links if route._open_link(u)[0] not in drawn]

    def undo(board, dst, had, removed):
        drawn.pop()
        return checked(board, dst)[1]

    class Board:
        FindNet = staticmethod(lambda net: object())
        GetTracks = staticmethod(lambda: [])

    monkeypatch.setattr(route, "_save_checked", checked)
    monkeypatch.setattr(route, "_undo", undo)
    monkeypatch.setattr(route, "_tracks", lambda board: set())
    monkeypatch.setattr(route, "rules_for", lambda board: None)
    monkeypatch.setattr(route, "_maze_link", lambda board, net, pair, rules, planes: ([net], 0.1, None, rules))
    monkeypatch.setattr(route.maze, "ends", lambda board, ids: ((0, 0, [0]), (1, 1, [0])))
    monkeypatch.setattr(route.maze, "draw", lambda board, net, *rest: drawn.append(net))
    errors, left, boxed = route._close_all("x", Board(), "x.kicad_pcb", set(), quiet=True)
    assert drawn == ["N1", "N3"] and errors == {}
    assert [route._open_link(u)[0] for u in left] == ["N2"] and boxed == []


def test_the_device_tree_overlay_names_the_boards_own_gpios():
    """src/dts/unobox.dtso is generated from the module's pin table: every GPIO number in it is the
    pad tools/som.py gives that signal, the driver asks for exactly the four lines the overlay
    names, and the configuration line is open drain (it is pulled to 3.3 V; the module's pin is 1.8 V)."""
    text = open(os.path.join(model.ROOT, "src", "dts", "unobox.dtso")).read()
    driver = open(os.path.join(model.ROOT, "src", "kernel", "uno_capture.c")).read()
    named = dict(re.findall(r"<&tlmm (\d+) [^>]*>;\s*/\* (\w+) \*/", text))
    named = {signal: int(n) for n, signal in named.items()}
    assert set(named) == {"HOST_IRQ_N", "CAPT_PWR_EN", "CAPT_PGOOD", "CFG_PROGRAMN", "CFG_DONE", "USBC_INT_N", "VBUS_EN"}
    pads = {sig: name for _, (sig, name) in som.USED.items()}
    for signal, n in named.items():
        assert pads[signal].startswith(f"GPIO_{n:02d}"), (signal, n, pads[signal])
    for line in ("power", "pgood", "program", "done"):
        assert f'devm_gpiod_get_optional(dev, "{line}"' in driver and f"{line}-gpios" in text
    assert re.search(r"program-gpios = <&tlmm \d+ \(GPIO_ACTIVE_LOW \| GPIO_OPEN_DRAIN\)>", text)
    assert 'compatible = "uno,capture-fpga"' in text and '.compatible = "uno,capture-fpga"' in driver
    # the board stays off unless the driver raises its enable, and it does so before the first transfer
    probe = driver[driver.index("static int uno_probe"):]
    assert probe.index("uno_power_on(uno)") < probe.index("uno_rd(uno, UNO_REG_ID)")


SCHEMATIC_BOARDS = {"uno_capture": "capture-board", "uno_adp_hdmi": "camera-adapters",
                    "uno_adp_gmsl": "camera-adapters", "uno_adp_gmsl12": "camera-adapters",
                    "uno_compute": "compute-board", "uno_som": "compute-board"}


@pytest.mark.parametrize("slug,folder", sorted(SCHEMATIC_BOARDS.items()))
def test_every_board_has_a_review_schematic(slug, folder):
    """The generated block schematic of every board is on disk: its root sheet names sheet files that
    exist and carry global net labels, and the review PDF is a PDF."""
    kdir = os.path.join(model.ROOT, folder, "kicad")
    root = open(os.path.join(kdir, slug + ".kicad_sch"), encoding="utf-8").read()
    files = re.findall(r'\(property "Sheetfile" "([^"]+)"', root)
    assert files, slug
    for f in files:
        text = open(os.path.join(kdir, f), encoding="utf-8").read()
        assert "(global_label " in text or "(power global)" in text, f
        svg = os.path.join(kdir, "sch", f[:-len(".kicad_sch")] + ".svg")
        assert os.path.exists(svg) and open(svg, encoding="utf-8").read(200).find("<svg") >= 0, svg
    assert os.path.exists(os.path.join(kdir, "sch", slug + "_00_index.svg")), slug
    with open(os.path.join(kdir, slug + "_schematic.pdf"), "rb") as f:
        assert f.read(5) == b"%PDF-", slug


def test_exported_schematics_carry_no_export_time(tmp_path):
    """kicad-cli stamps the export time into each SVG's <title> and the PDF's CreationDate. The
    generator rewrites both to a fixed epoch, so regenerating an unchanged board leaves the files in
    git as they are; the kept copies are checked to carry the epoch and nothing else."""
    svg = tmp_path / "a.svg"
    svg.write_text("<svg><title>SVG Image created as a.svg date 2027-01-01T11:58:33 </title></svg>",
                   encoding="utf-8")
    schematic._plain_svg(str(svg))
    text = svg.read_text(encoding="utf-8")
    assert "date 1970-01-01T00:00:00 " in text and "2027-" not in text
    pdf = tmp_path / "a.pdf"
    blob = b"%PDF-1.4\n/CreationDate (D:2027:01:01:11:58:32)\n/Creator (x)\n"
    pdf.write_bytes(blob)
    schematic._plain_pdf(str(pdf))
    out = pdf.read_bytes()
    assert out == b"%PDF-1.4\n/CreationDate (D:1970:01:01:00:00:00)\n/Creator (x)\n" and len(out) == len(blob)
    for slug, folder in SCHEMATIC_BOARDS.items():
        kdir = os.path.join(model.ROOT, folder, "kicad")
        for name in os.listdir(os.path.join(kdir, "sch")):
            if name.startswith(slug + "_") and name.endswith(".svg"):
                body = open(os.path.join(kdir, "sch", name), encoding="utf-8").read(2000)
                assert "date 1970-01-01T00:00:00 " in body and not re.search(r"date 20\d\d-", body), name
        with open(os.path.join(kdir, slug + "_schematic.pdf"), "rb") as f:
            assert b"/CreationDate (D:1970:01:01:00:00:00)" in f.read(), slug


def test_the_viewer_stamp_comes_from_the_repository_not_the_clock():
    """generated_at is the time of the last commit outside viewer/, so a second run of the generator
    on an unchanged tree writes the same page; a UTC stamp is what the viewer's date parser and the
    manufacturing status test expect."""
    html = open(os.path.join(model.ROOT, "viewer", "index.html"), encoding="utf-8").read()
    data = json.JSONDecoder().raw_decode(html[html.index("const DATA = ") + len("const DATA = "):])[0]
    assert data["generated_at"].endswith("+00:00") and data["manufacturing"]["generated_at"].endswith("+00:00")
    stamp = gen.source_stamp()
    assert stamp.endswith("+00:00") and gen.source_stamp() == stamp
    src = open(os.path.join(model.ROOT, "tools", "gen.py"), encoding="utf-8").read()
    assert src.count("datetime.datetime.now(datetime.timezone.utc).isoformat()") == 1   # the no-git fallback only


def test_the_schematic_check_reports_a_difference(monkeypatch, tmp_path):
    """schematic.verify must fail on a netlist that differs from the board's nets, not only pass on a
    good one: the build gate leans on it."""
    b = model.Board("t", "t", "test", 10, 10, layers=2, thickness=0.8)
    b.two("R", "10k", "A", "B", 1, 1)
    good = {"A": frozenset({("R1", "1")}), "B": frozenset({("R1", "2")})}
    monkeypatch.setattr(schematic, "exported_nets", lambda path: (good, {"R1"}))
    assert schematic.verify(b, str(tmp_path / "x.kicad_sch")) == []
    wrong = {"A": frozenset({("R1", "1")}), "B": frozenset({("R1", "3")})}
    monkeypatch.setattr(schematic, "exported_nets", lambda path: (wrong, {"R1"}))
    assert schematic.verify(b, str(tmp_path / "x.kicad_sch"))
