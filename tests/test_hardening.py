"""The tools' saves and settings fail safely. Run with KiCad's Python:  make test

An interrupted route must leave routed/ as it found it (a stopped lane once left the capture board
at 605 open in routed/), a half-written CSV must never appear, and a malformed setting must stop
the tool with a sentence rather than a traceback from the middle of a run.
"""
import os
import shutil
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))

import close_links  # noqa: E402
import kicad  # noqa: E402
import pcbnew  # noqa: E402
import route  # noqa: E402


@pytest.fixture
def board(tmp_path):
    """The generated capture board, in a temporary folder."""
    src = os.path.join(kicad.ROOT, "capture-board", "kicad", "uno_capture.kicad_pcb")
    dst = str(tmp_path / "uno_capture.kicad_pcb")
    shutil.copyfile(src, dst)
    return pcbnew.LoadBoard(dst), dst


def test_atomic_write_puts_the_file_in_place(tmp_path):
    path = str(tmp_path / "status.csv")
    kicad.atomic_write(path, "a,b\n1,2\n")
    kicad.atomic_write(path, "a,b\n3,4\n")          # the second replaces the first whole
    assert open(path, encoding="utf-8").read() == "a,b\n3,4\n"
    assert sorted(os.listdir(str(tmp_path))) == ["status.csv"]      # no piece left beside it


def test_save_board_writes_whole_and_leaves_no_piece(board):
    b, path = board
    kicad.save_board(b, path)
    assert pcbnew.LoadBoard(path).GetFileName().endswith("uno_capture.kicad_pcb")
    assert sorted(os.listdir(os.path.dirname(path))) == ["uno_capture.kicad_pcb"]


def test_stopped_route_puts_the_board_back(board):
    b, path = board
    before = open(path, "rb").read()
    route._write(path, b)                           # the run's first save takes the copy
    assert os.path.exists(path + ".pre-run")
    route._put_back()                               # what a stopped run does on the way out
    assert open(path, "rb").read() == before
    assert not os.path.exists(path + ".pre-run")


def test_finished_route_keeps_its_board(board):
    b, path = board
    route._write(path, b)
    route._keep(path)                               # the board's own run finished
    assert not os.path.exists(path + ".pre-run")
    route._put_back()                               # nothing left to put back
    assert os.path.exists(path)


def test_a_finished_close_keeps_its_board(board, tmp_path, monkeypatch):
    b, path = board
    (tmp_path / "routed").mkdir()
    os.replace(path, tmp_path / "routed" / "uno_capture.kicad_pcb")
    path = str(tmp_path / "routed" / "uno_capture.kicad_pcb")
    monkeypatch.setattr(close_links, "ROOT", str(tmp_path))
    monkeypatch.setattr(route, "_save_checked",
                        lambda board_, dst: (route._write(dst, board_), ({}, []))[1])   # first save takes the copy
    left, errors = close_links.close("uno_capture")   # nothing open: the run finishes at once
    assert (left, errors) == (0, {})
    assert not os.path.exists(path + ".pre-run")      # the closer released the copy it took
    saved = open(path, "rb").read()
    route._put_back()                                 # an exit hook with nothing left to undo
    assert open(path, "rb").read() == saved


def test_a_bad_setting_stops_with_a_sentence(monkeypatch):
    monkeypatch.setenv("ROUTE_MINUTES", "ten")
    with pytest.raises(SystemExit) as stopped:
        route._env_num("ROUTE_MINUTES", 20, int, 1, 720)
    assert "ROUTE_MINUTES" in str(stopped.value)


def test_a_setting_outside_its_range_stops_too(monkeypatch):
    monkeypatch.setenv("FINISH_BUDGET_S", "-5")
    with pytest.raises(SystemExit) as stopped:
        route.finish_budget()
    assert "FINISH_BUDGET_S" in str(stopped.value)


def test_a_boolean_setting_takes_only_zero_or_one(monkeypatch):
    monkeypatch.setenv("ROUTE_OPTIMIZE", "yes")
    with pytest.raises(SystemExit) as stopped:
        route._flag("ROUTE_OPTIMIZE")
    assert "ROUTE_OPTIMIZE" in str(stopped.value)
    monkeypatch.setenv("ROUTE_OPTIMIZE", "1")
    assert route._flag("ROUTE_OPTIMIZE") is True
    monkeypatch.delenv("ROUTE_OPTIMIZE")
    assert route._flag("ROUTE_OPTIMIZE", "1") is True


def test_an_unknown_pair_name_stops_the_pair_run(board, monkeypatch):
    b, _ = board
    known = sorted({n[:-2] for n in route._pair_nets(b)})
    assert known                                   # the capture board has camera pairs
    monkeypatch.setenv("ROUTE_ONLY_PAIR", known[0])
    assert route._wanted_pairs(b) == [known[0]]
    monkeypatch.setenv("ROUTE_ONLY_PAIR", "NO_SUCH_PAIR")
    with pytest.raises(SystemExit) as stopped:
        route._wanted_pairs(b)
    assert "NO_SUCH_PAIR" in str(stopped.value)


def test_a_failed_cli_call_is_a_sentence():
    with pytest.raises(SystemExit) as stopped:
        kicad._cli([sys.executable, "-c", "raise SystemExit(3)"])
    assert "failed" in str(stopped.value)


def test_a_rule_check_that_writes_no_report_says_so(tmp_path, monkeypatch):
    """KiCad's checker is an outside program. If it dies before writing, the run must say what
    happened rather than fail later on a missing .drc.json from the middle of a close step."""
    board = tmp_path / "b.kicad_pcb"
    board.write_text("(kicad_pcb)")
    monkeypatch.setattr(
        route.subprocess, "run",
        lambda *a, **k: route.subprocess.CompletedProcess(a, 0, "", ""))
    with pytest.raises(SystemExit, match="wrote no report"):
        route.rule_errors(str(board))


def test_a_failed_rule_check_leaves_the_last_report_alone(tmp_path, monkeypatch):
    """The report replaces the old one in a single rename, so a checker that dies half way leaves
    the previous, whole report beside the board instead of a truncated file."""
    board = tmp_path / "b.kicad_pcb"
    board.write_text("(kicad_pcb)")
    report = tmp_path / "b.drc.json"
    report.write_text('{"violations": []}')
    monkeypatch.setattr(
        route.subprocess, "run",
        lambda *a, **k: route.subprocess.CompletedProcess(a, 0, "", ""))
    with pytest.raises(SystemExit, match="wrote no report"):
        route.rule_errors(str(board))
    assert report.read_text() == '{"violations": []}'


def test_replace_dir_swaps_only_whole_directories(tmp_path):
    part, final = tmp_path / "x.part", tmp_path / "x"
    part.mkdir()
    (part / "a.gbr").write_text("new")
    final.mkdir()
    (final / "old.gbr").write_text("old")
    kicad.replace_dir(str(part), str(final))
    assert sorted(os.listdir(str(final))) == ["a.gbr"]
    assert (final / "a.gbr").read_text() == "new"
    assert not part.exists()
    assert not os.path.exists(str(final) + ".old")


def test_an_unknown_board_stops_a_mode():
    with pytest.raises(SystemExit) as stopped:
        route._given(["--finish", "uno_nope"])
    assert "uno_nope" in str(stopped.value)


def test_bad_close_radii_stop_with_a_sentence(monkeypatch):
    monkeypatch.setenv("CLOSE_RADII", "1.6,sideways")
    with pytest.raises(SystemExit) as stopped:
        close_links._radii((0.45, 0.8, 1.2))
    assert "CLOSE_RADII" in str(stopped.value)


# ---- 嘉立创's small-via class and the board type on the order form ---------------------------------

def _via(board, land, drill, blind=None):
    """A via on a bare board: a through via, or a blind one spanning the layers in `blind`."""
    v = pcbnew.PCB_VIA(board)
    v.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(10.0), pcbnew.FromMM(10.0)))
    v.SetWidth(pcbnew.FromMM(land))
    v.SetDrill(pcbnew.FromMM(drill))
    if blind:
        v.SetViaType(pcbnew.VIATYPE_BLIND)
        v.SetLayerPair(blind[0], blind[1])
    else:
        v.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu)
    board.Add(v)
    return v


def test_small_vias_counts_only_through_vias_under_the_limits():
    """嘉立创 flags a through via as a hard small hole when its drill is under 0.3 mm and its land
    0.4 mm or less. The limits themselves are not flagged, blind vias belong to the HDI process,
    and a via with no land or no drill is skipped rather than counted."""
    import fab_release
    assert fab_release.small_vias(None) == []
    assert fab_release.small_vias(pcbnew.BOARD()) == []
    b = pcbnew.BOARD()
    _via(b, 0.25, 0.15)                      # flagged
    _via(b, 0.25, 0.15)                      # flagged, same class
    _via(b, 0.28, 0.15)                      # flagged
    _via(b, 0.40, 0.15)                      # flagged: land at the limit
    _via(b, 0.30, 0.20)                      # flagged: the adapter's 0.3/0.2 via
    _via(b, 0.25, 0.30)                      # not: drill at the limit, not under
    _via(b, 0.45, 0.15)                      # not: land over the limit
    _via(b, 0.45, 0.20)                      # not
    _via(b, 0.25, 0.10, (pcbnew.F_Cu, pcbnew.In3_Cu))   # not: blind
    _via(b, 0.0, 0.15)                       # not: no land
    _via(b, 0.25, 0.0)                       # not: no drill
    assert fab_release.small_vias(b) == [(0.25, 0.15, 2), (0.28, 0.15, 1),
                                         (0.3, 0.2, 1), (0.4, 0.15, 1)]


def test_small_via_count_reads_the_limits_and_says_what_it_cannot_read(tmp_path, monkeypatch):
    """gen.small_via_count is the viewer's copy of the release via table's flagged through vias: it
    uses fab_release's limits, skips blind rows, and names a through row it cannot parse instead of
    quietly counting it as zero."""
    import fab_release
    import gen
    import model
    rel = tmp_path / "fab" / "release" / "uno_x"
    rel.mkdir(parents=True)
    (rel / "README.md").write_text(
        "# x\n\n## Vias\n\n| Kind | Count |\n|---|---|\n"
        "| blind F.Cu to In1.Cu, 0.25 mm land, 0.1 mm drill, filled and capped | 60 |\n"
        "| through, 0.25 mm land, 0.15 mm drill | 5 |\n"
        "| through, 0.4 mm land, 0.15 mm drill, filled and capped | 2 |\n"
        "| through, 0.25 mm land, 0.3 mm drill | 7 |\n"
        "| through, 0.45 mm land, 0.2 mm drill | 9 |\n")
    monkeypatch.setattr(gen, "ROOT", str(tmp_path))
    keep = list(model.errors)
    model.errors.clear()
    try:
        assert gen.small_via_count("uno_x") == 7
        assert gen.small_via_count("uno_missing") == 0
        assert not model.errors
        (rel / "README.md").write_text(
            "# x\n\n## Vias\n\n| Kind | Count |\n|---|---|\n| through, filled and capped | 4 |\n")
        assert gen.small_via_count("uno_x") == 0
        assert any("filled and capped" in e and "uno_x" in e for e in model.errors)
    finally:
        model.errors[:] = keep
    assert fab_release.SMALL_VIA_DRILL == 0.3 and fab_release.SMALL_VIA_LAND == 0.4
