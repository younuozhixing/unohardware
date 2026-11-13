"""Tests of the design generator and its checks. Run with KiCad's Python:  make test

Each check that guards the design is exercised twice: the design as written must pass it, and a
deliberately broken copy must fail it. Boards are built into a temporary folder, never into the repo.
"""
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
import cooling  # noqa: E402
import gen  # noqa: E402
import kicad  # noqa: E402
import model  # noqa: E402
import models3d  # noqa: E402
import numpy as np  # noqa: E402
import sim  # noqa: E402
import tune_pairs  # noqa: E402


@pytest.fixture(scope="session")
def design(tmp_path_factory):
    """All four boards, built into a temporary folder."""
    root = kicad.ROOT
    kicad.ROOT = str(tmp_path_factory.mktemp("boards"))
    placed = {}
    boards = [capture.build(), adapters.hdmi(), adapters.gmsl(), compute.build(), adapters.gmsl12()]
    start = len(model.errors)
    for b in boards:
        kicad.write(b, placed)
    kicad.ROOT = root
    return dict(boards=boards, placed=placed, build_errors=model.errors[start:])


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
        case.check_heights(design["boards"][0], [design["boards"][i] for i in (1, 2, 4)], design["boards"][3])
    assert new_errors(run) == []


def test_all_boards_share_the_outline(design):
    cap, hdmi, gmsl, cmp_, g12 = design["boards"]
    assert (g12.w, g12.h, g12.keep) == (hdmi.w, hdmi.h, hdmi.keep)
    assert (cap.w, cap.h) == (cmp_.w, cmp_.h) == (model.BW, model.BH) == (40.0, 34.0)
    assert (hdmi.w, hdmi.h) == (gmsl.w, gmsl.h) == (40.0, 24.0)
    assert hdmi.keep == gmsl.keep            # one case grips both cards in the same place


@pytest.mark.parametrize("slug,ref,mate", [("uno_compute", "P1", "J1"), ("uno_adp_hdmi", "P1", "J2"), ("uno_adp_gmsl", "P1", "J2"),
                                           ("uno_adp_gmsl12", "P1", "J2")])
def test_mezzanine_plugs_take_the_nets_of_their_sockets(design, slug, ref, mate):
    placed = design["placed"]
    socket = [(x, y, pad.GetNetname()) for num, pad, x, y in placed["uno_capture"][mate] if num.isdigit()]
    plug = [(x, y, pad.GetNetname()) for num, pad, x, y in placed[slug][ref] if num.isdigit()]
    assert len(plug) == len(socket) == 60
    for x, y, net in plug:
        d, want = min((abs(x - sx) + abs(y - sy), snet) for sx, sy, snet in socket)
        assert d < 0.2 and net == want


def test_fpga_balls_are_used_once():
    balls = [r[0] for r in capture.fpga_rows()]
    assert len(balls) == len(set(balls))
    for ref, (_, pins) in capture.CONNECTORS.items():
        assert len(pins) == 60, ref


def test_urs_channel_counts(design):
    nets = design["boards"][0].nets()

    def count(pattern):
        return sum(1 for n in nets if re.fullmatch(pattern, n))
    assert count(r"CAN\d+_H") == 10                 # F-02
    assert count(r"US\d+_TRIG_5V") == 12            # F-03
    assert count(r"CSI\d_CLK_P") == 4               # F-05
    assert count(r"GPIO\d") == 8                    # F-10


# ---- checks must fail on a broken design ----

def test_tall_usb_c_is_rejected(design):
    cmp_ = design["boards"][3]
    good = dict(cmp_.planned_height)
    cmp_.planned_height = dict(good, **{"USB-C": 3.2})
    try:
        errs = new_errors(lambda: case.check_heights(design["boards"][0], design["boards"][1:3], cmp_))
    finally:
        cmp_.planned_height = good
    assert any("USB-C" in e and "do not fit" in e for e in errs)


def test_planned_area_without_height_is_rejected(design):
    cmp_ = design["boards"][3]
    good = dict(cmp_.planned_height)
    cmp_.planned_height = {k: v for k, v in good.items() if k != "Wi-Fi"}
    try:
        errs = new_errors(lambda: case.check_heights(design["boards"][0], design["boards"][1:3], cmp_))
    finally:
        cmp_.planned_height = good
    assert any("no height limit" in e for e in errs)


def test_uncompressed_thermal_pad_is_rejected(design, monkeypatch):
    monkeypatch.setattr(case, "PAD_FREE", 0.5)
    errs = new_errors(lambda: case.check_heights(design["boards"][0], design["boards"][1:3], design["boards"][3]))
    assert any("thermal pad" in e for e in errs)


@pytest.mark.parametrize("change,expect", [
    (lambda b: b.i2c.update({"U2": (0x27, None)}), "share I2C address"),
    (lambda b: b.i2c.update({"U1": (0x26, "UNO_ADDR_DESER")}), "driver's UNO_ADDR_DESER"),
    (lambda b: b.i2c.pop("U2"), "but not both"),
    (lambda b: b.j2_load.update({"+1V8": 0.6}), "too much for 2 pins"),
    (lambda b: b.j2_load.pop("+5V"), "no current budget"),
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

@pytest.mark.parametrize("layers,thickness", [(8, 1.0), (4, 1.0), (8, 1.2)])
def test_stackup_adds_up(layers, thickness):
    stack = model.stackup(layers, thickness)
    assert abs(sum(t for _, _, t in stack) - thickness) < 1e-6
    assert sum(1 for name, _, _ in stack if name.endswith(".Cu")) == layers
    assert stack[1][2] == model.IMPEDANCE[layers][0] == stack[-2][2]     # outer dielectric sets the impedance


def test_too_thin_a_board_is_rejected():
    assert any("too thin" in e for e in new_errors(lambda: model.stackup(8, 0.5)))


def test_trace_widths_follow_impedance():
    assert kicad.trace(50, 4) > kicad.trace(75, 4)
    assert kicad.trace(85, 8, True) > kicad.trace(100, 8, True)
    assert 49 < sim.z0(kicad.trace(50, 4), *model.IMPEDANCE[4][:2]) < 51      # the width really is 50 ohm
    assert any("below the 8-layer minimum" in e for e in new_errors(lambda: kicad.trace(150, 8, True)))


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


# ---- cooling and case ----

def lid(**kw):
    args = dict(fin=case.FIN, fin_t=case.FIN_T, pitch=case.FIN_PITCH, n=case.FIN_N, plenum=case.FIN - case.FAN_T,
                pocket=case.FAN + 0.6, run=39.3, fan=case.FAN_PART)
    args.update(kw)
    return cooling.evaluate(**args)


def test_heat_sink_meets_its_limit():
    r = lid()
    assert r["r_sink"] <= case.R_SINK_MAX
    assert 0 < r["flow_cfm"] < r["free_cfm"]           # the recessed fan is throttled, never above free air
    assert case.FIN_PITCH - case.FIN_T >= 0.999        # gaps stay 1 mm for dust


def test_cooling_model_trends():
    assert lid(fin=12, plenum=12 - case.FAN_T)["r_sink"] < lid()["r_sink"]               # taller fins cool better
    assert lid(fan="MF30060V2-1000U-A99")["r_sink"] > lid()["r_sink"]                    # the quiet fan cools worse
    assert lid(fin_t=1.2, pitch=3.0, n=12)["r_sink"] > lid()["r_sink"]                   # the old coarse fins were worse


def test_case_sizes(design, tmp_path, monkeypatch):
    monkeypatch.setattr(case, "ROOT", str(tmp_path))
    cap, hdmi, gmsl, cmp_, g12 = design["boards"]
    errs = []
    small = ai = None

    def run():
        nonlocal small, ai
        small = case.write(cap, hdmi, cmp_, others=[gmsl, g12])
        ai = case.write(cap, hdmi, cmp_, others=[gmsl, g12], accel=True, name="uno_case_ai")
    errs = new_errors(run)
    assert errs == []
    assert small["length"] < 48 and small["width"] < 38 and small["height"] < 32.5       # the small case stays small
    assert ai["length"] >= case.ACCEL_CARD[0] + 6                                          # the card fits lengthways
    assert ai["height"] - small["height"] >= case.ACCEL_CLEAR                              # and has its bay
    scad = (tmp_path / "case" / "uno_case_ai.scad").read_text()
    assert "clash_uno_adp_gmsl12" in scad and f"PT = {case.FLOOR + case.ACCEL_CLEAR + case.PLINTH_ROOF:g};" in scad
    assert "module door() difference()" in scad and "grooves for the carrier" in scad      # card fits from below
    assert case.DOOR[0] - 4 >= case.ACCEL_CARD[0] and case.DOOR[1] - 6.4 >= case.ACCEL_COOLER[1]   # card and cooler pass the opening
    assert case.ACCEL_CLEAR >= 1.0 + 1.9 + 0.8 + case.ACCEL_COOLER[2]            # carrier, underside parts, board, cooler
    assert "tails of the PCIe flex" in scad and "exhaust slots beside the cooler" in scad
    small_scad = (tmp_path / "case" / "uno_case.scad").read_text()
    assert "module door() {}" in small_scad and "recesses for the feet" in small_scad
    assert f'text("{case.LOGO}"' in scad and f"rotate({case.VENT_SLANT})" in scad      # name and slanted vents are there
    web = case.VENT_PITCH - (case.VENT_H * 0.4226 + case.VENT_W * 0.9063)               # plastic left between slanted slots
    assert web >= 0.8 and (case.WALL_END - case.SCREW_PILOT) / 2 >= 1.0


def test_thin_end_wall_is_rejected(design, tmp_path, monkeypatch):
    monkeypatch.setattr(case, "ROOT", str(tmp_path))
    monkeypatch.setattr(case, "WALL_END", 3.0)
    cap, hdmi, gmsl, cmp_ = design["boards"][:4]
    assert any("beside the lid screws" in e for e in new_errors(lambda: case.write(cap, hdmi, cmp_)))


def test_system_facts_are_consistent():
    s = compute.SYSTEM
    assert s["npu_tops"] is None and s["total_tops"] == s["accel_tops"]      # no invented NPU figure
    assert "Arm" in s["arch"] and s["cores"] == 8 and "Oryon" in s["cpu"]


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
    depth = int(re.search(r"#define\s+UNO_EVT_QUEUE\s+(\d+)", header).group(1))
    assert int(re.search(r"parameter FIFO_DEPTH\s*=\s*(\d+)", top).group(1)) == depth      # one queue size, two places
    assert "level > UNO_EVT_QUEUE" in driver and "ev->source > UNO_SRC_FRAME" in driver and "bursts--" in driver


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


def test_pair_tuner_keeps_clear_of_other_copper(tmp_path):
    # a foreign track 0.25 mm above the short side: no tooth fits above it, and none below (the partner)
    board = _pair_board(tmp_path, blocker=((10, 9.75), (20, 9.75)))
    assert tune_pairs.add_detour(board, "D_P", 2_000_000, 90_000) == 0
    assert tune_pairs.skews(board) == {"D": 2_000_000}           # nothing was changed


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
    cap_b, hdmi, gmsl, cmp_b, gmsl12 = design["boards"]
    for card, n in ((gmsl, 4), (gmsl12, 12), (hdmi, 4)):
        ports = [p for p in gen.viewer_ports(card) if "amera" in p["what"]]
        assert sorted(int(re.search(r"amera (\d+)", p["what"]).group(1)) for p in ports) == list(range(n))
    cap = {p["ref"]: p for p in gen.viewer_ports(cap_b)}
    assert set(cap) == {"J1", "J2", "J3", "J4"} and all(p["pinout"] for p in cap.values())
    assert ["CAN0-9_H", 10] in cap["J3"]["signals"]
    planned = [p for p in gen.viewer_ports(cmp_b) if p.get("planned")]
    refs = {p["ref"] for p in planned}
    assert len([r for r in refs if r.startswith("USB-C")]) == 4 and "24 V in" in refs, refs
    # nothing in the design is an Ethernet port: the viewer says so, and that must stay true
    for b in design["boards"]:
        assert not [n for n in b.nets() if re.search(r"ETH|RGMII|MDI|ECAT", str(n).upper())]


def test_case_reports_its_blocks_for_the_3d_view(design, tmp_path, monkeypatch):
    monkeypatch.setattr(case, "ROOT", str(tmp_path))
    cap_b, hdmi, gmsl, cmp_b, gmsl12 = design["boards"]
    size = case.write(cap_b, hdmi, cmp_b, others=[gmsl, gmsl12], accel=True, name="t")
    assert all(len(b) == 9 for b in size["blocks"]) and set(size["cards"]) == {"uno_adp_gmsl", "uno_adp_gmsl12"}
    assert {b[7] for b in size["blocks"]} == {"uno_adp_hdmi", "uno_capture", "uno_compute", "accel"}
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
