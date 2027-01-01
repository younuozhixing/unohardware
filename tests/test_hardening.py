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


# ---- readers of generated files: a damaged report, table or status cell is a sentence, not a traceback --

def test_a_damaged_easyeda_report_is_reported_not_a_traceback(tmp_path, monkeypatch):
    """gen.lceda_verdicts reads reports the editor wrote; a truncated or non-object one is named in
    errors and left out, and a report whose reasons are not a list still counts with no reasons."""
    import gen
    import model
    (tmp_path / "lceda_report").mkdir()
    (tmp_path / "routed").mkdir()
    (tmp_path / "routed" / "uno_capture.kicad_pcb").write_text("(kicad_pcb)")
    report = tmp_path / "lceda_report" / "uno_capture.json"
    monkeypatch.setattr(gen, "ROOT", str(tmp_path))
    keep = list(model.errors)
    model.errors.clear()
    try:
        report.write_text("{not json")
        assert gen.lceda_verdicts() == {}
        assert any("lceda report uno_capture" in e for e in model.errors)
        model.errors.clear()
        report.write_text("[1, 2]")
        assert gen.lceda_verdicts() == {}
        assert any("not a JSON object" in e for e in model.errors)
        model.errors.clear()
        report.write_text('{"verdict": "AGREES", "reasons": "x"}')
        out = gen.lceda_verdicts()
        assert out["uno_capture"][0] == "AGREES" and out["uno_capture"][2] == []
        assert not model.errors
    finally:
        model.errors[:] = keep


def test_a_damaged_release_manifest_is_not_a_release(tmp_path, monkeypatch):
    """A provenance record that is valid JSON but not an object (a list, a number) is not a release."""
    import gen
    rel = tmp_path / "fab" / "release" / "uno_x"
    rel.mkdir(parents=True)
    (tmp_path / "routed").mkdir()
    (tmp_path / "routed" / "uno_x.kicad_pcb").write_text("(kicad_pcb)")
    monkeypatch.setattr(gen, "ROOT", str(tmp_path))
    for bad in ("[1]", "7", '"x"', "null"):
        (rel / "release_manifest.json").write_text(bad)
        assert gen.release_manifest("uno_x") is None, bad
        assert gen.current_releases(["uno_x"]) == set(), bad


def test_the_manufacturing_summary_survives_a_bad_status_cell(tmp_path, monkeypatch):
    """viewer_manufacturing adds up status.csv and the stock dates. A cell that is not a number or a
    date is named in errors and counted as zero rather than stopping the viewer build."""
    import gen
    import model
    monkeypatch.setattr(gen, "ROOT", str(tmp_path))
    monkeypatch.setattr(gen.lcscmod, "load", lambda: {
        "X": {"part": "X", "date": "2026-13-45", "supply": "stock"},
        "Z": {"part": "Z", "date": "2026-12-27", "supply": "stock"}})
    data = {"jlc": {"boards": [{"slug": "uno_x"}], "date": ""},
            "routed": {"uno_x": {"unrouted": "many"}, "uno_y": {"unrouted": ""}},
            "status": {"uno_x": {"violations": "n/a"}},
            "issues": {"si": {"total": {"fail": 0, "warn": 0}}}, "bom": {"boards": {}}}
    keep = list(model.errors)
    model.errors.clear()
    try:
        m = gen.viewer_manufacturing(data)
        assert m["routed_open"] == 0 and m["drc_violations"] == 0
        assert m["stock_age_days"] is not None and m["stock_age_days"] >= 0     # the one good date is used
        assert any("many" in e and "uno_x" in e for e in model.errors)
        assert any("n/a" in e and "uno_x" in e for e in model.errors)
        assert any("2026-13-45" in e for e in model.errors)
    finally:
        model.errors[:] = keep


def test_a_release_via_row_with_no_numbers_is_reported(tmp_path, monkeypatch):
    """A through row whose land or drill reads '1..2' is not a float: the row is named and skipped,
    the sound rows still count."""
    import gen
    import model
    rel = tmp_path / "fab" / "release" / "uno_x"
    rel.mkdir(parents=True)
    (rel / "README.md").write_text(
        "# x\n\n## Vias\n\n| Kind | Count |\n|---|---|\n"
        "| through, 1..2 mm land, 0.15 mm drill | 4 |\n"
        "| through, 0.25 mm land, 0.15 mm drill | 3 |\n")
    monkeypatch.setattr(gen, "ROOT", str(tmp_path))
    keep = list(model.errors)
    model.errors.clear()
    try:
        assert gen.small_via_count("uno_x") == 3
        assert any("1..2" in e and "uno_x" in e for e in model.errors)
    finally:
        model.errors[:] = keep


def test_lcsc_load_reports_a_bad_stock_cell(tmp_path, monkeypatch):
    """tools/lcsc.csv is edited by hand as well as by make lcsc; a stock cell that is not a whole
    number is named and read as no stock instead of stopping every BOM that loads the table."""
    import lcsc
    import model
    table = tmp_path / "lcsc.csv"
    table.write_text("part,mpn,lcsc,library,stock,date,supply,note\n"
                     "X,y,C1,Basic,lots,2026-12-27,stock,\n"
                     "Z,w,C2,Basic,120,2026-12-27,stock,\n", encoding="utf-8")
    monkeypatch.setattr(lcsc, "TABLE", str(table))
    keep = list(model.errors)
    model.errors.clear()
    try:
        rows = lcsc.load()
        assert rows["X"]["stock"] is None and rows["Z"]["stock"] == 120
        assert any("lots" in e and "X" in e for e in model.errors)
    finally:
        model.errors[:] = keep


def test_the_viewer_tabs_survive_partial_data(tmp_path):
    """The JLC, Downloads, Open issues and Overview views read DATA that a half-written generation
    could leave without boards, sections or lists; they default the missing parts instead of throwing,
    and the live status.csv reader ignores a row that is not the status table."""
    page = open(os.path.join(os.path.dirname(__file__), "..", "tools", "viewer_template.html"), encoding="utf-8").read()
    for piece in ('if (!J || !Array.isArray(J.boards))',
                  'Array.isArray(J.boards) ? J.boards.filter(b => b && typeof b === "object") : []',
                  'const cnt = b => Object.assign({stock: 0, thin: 0, short: 0, consign: 0}, b && b.count);',
                  'const secsOf = c => (Array.isArray(c.sections) ? c.sections : []).filter(s => s && typeof s === "object");',
                  'const pinList = (Array.isArray(I.open_pins) ? I.open_pins : []).filter(p => p && Array.isArray(p.reasons)'
                  ' && p.reasons.length)',
                  'ext = (Array.isArray(I.external) ? I.external : []).filter(x => x && typeof x === "object")',
                  'if (!head.includes("board") || !head.includes("unrouted")) return;',
                  'if (c.length < head.length) return;'):
        assert piece in page, piece
    fn = page[page.index("const fmtKb = kb =>"):page.index("function fileShort(f)")]
    tot = page[page.index("function jlcTotals() {"):page.index("function renderJlc() {")]
    js = tmp_path / "guards.js"
    js.write_text("const assert = require('assert');\nlet DATA = {};\n" + fn + "\n" + tot + r'''
assert.strictEqual(fmtKb(0), "1.0 KB"); assert.strictEqual(fmtKb(2048), "2.00 MB"); assert.strictEqual(fmtKb(20480), "20.0 MB");
assert.strictEqual(fmtKb("x"), "—"); assert.strictEqual(fmtKb(undefined), "—"); assert.strictEqual(fmtKb(NaN), "—");
assert.deepStrictEqual(jlcTotals(), {lines: 0, ok: 0, thin: 0, short: 0, consign: 0, basic: 0});
DATA = {jlc: {boards: [null, {lines: 3, basic: 1, count: {stock: 2, thin: 1}}, {lines: 2, basic: 2}]}};
assert.deepStrictEqual(jlcTotals(), {lines: 5, ok: 3, thin: 1, short: 0, consign: 0, basic: 3});
''', encoding="utf-8")
    import subprocess
    if shutil.which("node") is None:
        pytest.skip("needs Node.js")
    run = subprocess.run(["node", str(js)], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr


def test_a_damaged_drill_line_is_a_sentence(tmp_path):
    """fab_release.excellon_hits reads KiCad's Excellon drill files. A hit with no tool diameter or
    coordinates that are not numbers names the board, the span and the line instead of raising a
    bare ValueError or KeyError from the parser."""
    import fab_release
    good = tmp_path / "uno_x-front-in1.drl"
    good.write_text("M48\nMETRIC\nT1C0.100\n%\nG90\nT1\nX1.000Y2.000\nX3.500Y-4.000\nM30\n")
    assert fab_release.excellon_hits(str(good), "uno_x", "front-in1") == [(1.0, 2.0, 0.1), (3.5, -4.0, 0.1)]
    for body, bad in (("T1C0.100\nX1.0Ytwo\n", "X1.0Ytwo"), ("X1.0Y2.0\n", "X1.0Y2.0"),
                      ("T1Cwide\nX1.0Y2.0\n", "T1Cwide"), ("T1C0.1\nX1.0Y\n", "X1.0Y")):
        good.write_text(body)
        with pytest.raises(ValueError) as stopped:
            fab_release.excellon_hits(str(good), "uno_x", "front-in1")
        assert "uno_x" in str(stopped.value) and "front-in1" in str(stopped.value) and bad in str(stopped.value)


def test_pair_rows_without_a_state_or_a_name_are_reported(tmp_path, monkeypatch):
    """routed/pairs.csv is a generated table; a row with an empty state or an empty pair name is not
    silently dropped, and a row of another board is left to that board."""
    import fab_release
    (tmp_path / "routed").mkdir()
    monkeypatch.setattr(fab_release, "ROOT", str(tmp_path))
    path = str(tmp_path / "routed" / "uno_x.kicad_pcb")
    assert fab_release.pair_reasons(path) == []
    (tmp_path / "routed" / "pairs.csv").write_text(
        "board,pair,state\nuno_x,CAM0_D0,,\nuno_x,,tuned\nuno_x,CAM1_D0,tuned\nuno_y,CAM0_D0,open\n", encoding="utf-8")
    reasons = fab_release.pair_reasons(path)
    assert reasons == ["pair CAM0_D0: no state", "pair (no name): tuned"]
    assert not any("CAM1_D0" in r or "uno_y" in r for r in reasons)


def test_prices_with_a_bad_cny_cell_stop_with_a_sentence(tmp_path):
    """cost.load names the part whose CNY price is not a number, as it does for the USD price."""
    import cost
    bad = tmp_path / "prices.csv"
    bad.write_text("part,usd,cny,break,source,date,note\n10k 0201,0.001,abc,1,x,2026-12-27,\n", encoding="utf-8")
    with pytest.raises(ValueError, match="10k 0201"):
        cost.load(str(bad))
    ok = tmp_path / "ok.csv"
    ok.write_text("part,usd,cny,break,source,date,note\n10k 0201,0.001,0.007,1,x,2026-12-27,\n", encoding="utf-8")
    assert str(cost.load(str(ok))["10k 0201"]["cny"]) == "0.007"


def test_a_truncated_or_damaged_glb_stops_with_a_sentence(tmp_path):
    """models3d.read_glb names a file that is too short, not glTF 2, truncated in its JSON or binary
    chunk, or whose JSON does not parse, instead of raising struct.error or IndexError."""
    import json as _json
    import struct
    import models3d
    doc = _json.dumps({"asset": {"version": "2.0"}}).encode()
    doc += b" " * ((4 - len(doc) % 4) % 4)
    blob = b"\x01\x02\x03\x04"
    good = (b"glTF" + struct.pack("<II", 2, 0) + struct.pack("<I4s", len(doc), b"JSON") + doc
            + struct.pack("<I4s", len(blob), b"BIN\0") + blob)
    path = tmp_path / "m.glb"
    path.write_bytes(good)
    d, b = models3d.read_glb(str(path))
    assert d["asset"]["version"] == "2.0" and b == blob
    for bad in (good[:10], b"nope" + good[4:], good[:16] + struct.pack("<I4s", 9999, b"JSON") + doc,
                good[:20] + b"{" + doc[1:], good[:20 + len(doc)] + b"xxxx", good[:-2]):
        path.write_bytes(bad)
        with pytest.raises(SystemExit) as stopped:
            models3d.read_glb(str(path))
        assert "m.glb" in str(stopped.value)


def test_an_stl_with_a_non_numeric_vertex_is_not_an_stl(tmp_path):
    import models3d
    stl = tmp_path / "a.stl"
    stl.write_text("solid a\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 1 0 0\nvertex 0 one 0\nendloop\nendfacet\nendsolid\n")
    with pytest.raises(SystemExit) as stopped:
        models3d.stl_triangles(str(stl))
    assert "not an ASCII STL file" in str(stopped.value)


def test_a_missing_or_damaged_translation_table_is_named(tmp_path):
    import viewer_zh
    with pytest.raises(ValueError, match="nope.json"):
        viewer_zh.load_table(str(tmp_path / "nope.json"))
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    with pytest.raises(ValueError, match="bad.json"):
        viewer_zh.load_table(str(bad))
    bad.write_text("[1, 2]")
    with pytest.raises(ValueError, match="not a JSON object"):
        viewer_zh.load_table(str(bad))


def test_csv_readers_report_a_damaged_file_and_accept_a_missing_one(tmp_path, monkeypatch):
    """The generated CSV tables (routed/status.csv, routed/pairs.csv, si.csv, open_pins.csv) are read
    closed and checked: a missing file is no rows, a file that is not UTF-8 text is named."""
    import gen
    import model
    import route
    import tune_pairs
    bad = tmp_path / "status.csv"
    bad.write_bytes(b"board,unrouted\nuno_x,\xff\xfe\n")
    assert gen._csv_rows(str(tmp_path / "nope.csv")) == []
    with pytest.raises(SystemExit, match="status.csv cannot be read"):
        route._status_rows(str(bad))
    keep = list(model.errors)
    model.errors.clear()
    try:
        assert gen._csv_rows(str(bad)) == []
        assert any("status.csv cannot be read" in e for e in model.errors)
    finally:
        model.errors[:] = keep
    good = tmp_path / "pairs.csv"
    good.write_text("board,pair,state\nuno_x,CAM0_D0,tuned\n", encoding="utf-8")
    assert gen._csv_rows(str(good)) == [{"board": "uno_x", "pair": "CAM0_D0", "state": "tuned"}]
    monkeypatch.setattr(tune_pairs, "ROOT", str(tmp_path))
    (tmp_path / "routed").mkdir()
    assert tune_pairs.previous() == []
    (tmp_path / "routed" / "pairs.csv").write_bytes(b"board,pair\nuno_x,\xff\n")
    with pytest.raises(SystemExit, match="pairs.csv cannot be read"):
        tune_pairs.previous()


def test_a_damaged_mech_or_lceda_or_board_file_stops_with_a_sentence(tmp_path):
    """mech.read_bytes, lceda_check.read_doc and kicad._stackup name a file they cannot read
    instead of raising OSError, UnicodeDecodeError or JSONDecodeError."""
    import lceda_check
    import mech
    with pytest.raises(SystemExit, match="nope.dxf cannot be read"):
        mech.read_bytes(str(tmp_path / "nope.dxf"))
    doc = tmp_path / "doc.epcb2"
    doc.write_bytes(b"\xff\xfe not text")
    with pytest.raises(lceda_check.LcedaError, match="doc.epcb2 cannot be read"):
        lceda_check.read_doc(str(doc))
    doc.write_text("not json||{}\n", encoding="utf-8")
    with pytest.raises(lceda_check.LcedaError, match="not JSON"):
        lceda_check.read_doc(str(doc))
    with pytest.raises(SystemExit, match="nope.kicad_pcb cannot be read"):
        kicad._stackup(str(tmp_path / "nope.kicad_pcb"), 4, 1.6)
    has = tmp_path / "has.kicad_pcb"
    has.write_text("(kicad_pcb (stackup (layer \"F.SilkS\")))\n", encoding="utf-8")
    kicad._stackup(str(has), 4, 1.6)          # already has one: left alone
    assert has.read_text(encoding="utf-8") == "(kicad_pcb (stackup (layer \"F.SilkS\")))\n"


def test_the_viewer_defaults_missing_fields_instead_of_throwing(tmp_path):
    """The JLC, cost, BOM, issues, 3D, layout and schematic views read fields a half-written
    generation could leave out (sides, stack, lceda, supply, systems, refs, pages, pins, board_z,
    cards); each defaults them. A layout payload's colour reaches the style attribute only as a
    plain hex value, the drivers panel names the kernel the modules compile for, the skip link
    moves focus instead of changing the hash, and the tab title follows the view."""
    page = open(os.path.join(os.path.dirname(__file__), "..", "tools", "viewer_template.html"), encoding="utf-8").read()
    for piece in ('c: /^#[0-9a-fA-F]{3,8}$/.test(c.c) ? c.c : "#9aa4b2"',
                  'const shortName = s => String(s || "").replace(/ \\(.*/, "");',
                  'const supplyName = a => (SUPPLY[a.supply] || [String(a.supply || "unknown"), "var(--warn)"])[0];',
                  'sides = Array.isArray(b.sides) ? b.sides : [];',
                  'tr(sides.length === 2 ? "both sides" : (sides[0] || "—") + " side")',
                  'esc(String(b.lceda || "").toLowerCase())',
                  '${(Array.isArray(b.stack) ? b.stack : []).map(([n, r, t]) =>',
                  '${tr(supplyName(a))}',
                  '${esc(WHAT[a.supply] || "")}',
                  'C.planned = +C.planned || 0;',
                  '${C.systems[2].total ? Math.round(',
                  'z = c.board_z || {}, BD = DATA.boards || {}',
                  'card: (DATA.case.cards || {})[H.get("card")] ? H.get("card") : DATA.case.card',
                  'title = (MODELS.find(m => m[0] === name) || [name, name])[1];',
                  'if (!Array.isArray(b.pages)) b.pages = [];',
                  'if (!Array.isArray(c.pins)) c.pins = [];',
                  'J.boards = J.boards.filter(b => b && typeof b === "object");',
                  'for (const k of ["fail", "warn", "info"]) S.total[k] = +S.total[k] || 0;',
                  'const policyRows = (Array.isArray(I.open_pin_policy) ? I.open_pin_policy : []).map(',
                  'background:${esc(s.color)}'):
        assert piece in page, piece
    assert "5.15 and 7.0" in page and "5.15 and 6.8" not in page
    assert 'id="skip"' in page and '<main id="main" tabindex="-1">' in page and "skipLink.onclick" in page
    assert 'document.title = view === "home" ? BASE_TITLE : (LABEL[view] || view) + " · " + BASE_TITLE;' in page
    short = page[page.index("const shortName = "):page.index("\n", page.index("const shortName = "))]
    supply = page[page.index("const supplyName = "):page.index("\n", page.index("const supplyName = "))]
    js = tmp_path / "helpers.js"
    sup = page[page.index("const SUPPLY = {"):page.index("\n", page.index("const SUPPLY = {"))]
    js.write_text("const assert = require('assert');\n" + short + "\n" + sup + "\n" + supply + r'''
assert.strictEqual(shortName("Capture board (rev 2)"), "Capture board");
assert.strictEqual(shortName(undefined), ""); assert.strictEqual(shortName(null), "");
assert.strictEqual(supplyName({supply: "short"}), "short");
assert.strictEqual(supplyName({supply: "weird"}), "weird");
assert.strictEqual(supplyName({}), "unknown");
''', encoding="utf-8")
    import subprocess
    if shutil.which("node") is None:
        pytest.skip("needs Node.js")
    run = subprocess.run(["node", str(js)], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr


def test_the_other_views_default_missing_data_instead_of_throwing():
    """The stack, FPGA, board, case, system, power, BOM, schematic and home views read DATA that a
    half-written generation could leave without the list or map they expect; each defaults it."""
    page = open(os.path.join(os.path.dirname(__file__), "..", "tools", "viewer_template.html"), encoding="utf-8").read()
    for piece in ('sel: (DATA.boards || {})[H.get("board")] ? H.get("board") : "capture"',
                  'Object.entries(DATA.boards || {}).map(([k, b]) => [b.slug, k])',
                  'const L = Array.isArray(DATA.stack) ? DATA.stack : [];',
                  'const BALLS = Array.isArray(DATA.balls) ? DATA.balls : [];',
                  'BALLS.filter(b => cls(b) === k)',
                  'rt = RT(b.slug);',
                  'const c = (caseAi ? DATA.case_ai : DATA.case) || {};',
                  'const s = DATA.system || {}, c = DATA.case || {};',
                  'const P = Array.isArray(DATA.power) ? DATA.power : [], c = DATA.case || {};',
                  'B.boards = B.boards || {}; B.vendors = Array.isArray(B.vendors) ? B.vendors : [];'
                  ' B.planned = Array.isArray(B.planned) ? B.planned : [];',
                  'C.systems = Array.isArray(C.systems) ? C.systems : [];',
                  'C.items = Array.isArray(C.items) ? C.items : []; C.estimated = Array.isArray(C.estimated) ? C.estimated : [];',
                  'DATA.system = DATA.system || {}; DATA.case_ai = DATA.case_ai || {}; DATA.boards = DATA.boards || {};',
                  '((DATA.status || {})[b.slug] || {}).parts || "—"'):
        assert piece in page, piece
    fpga = page[page.index("function renderFpga()"):page.index("let connSel")]
    assert fpga.count("DATA.balls") == 2 and "const BALLS = Array.isArray(DATA.balls) ? DATA.balls : [];" in fpga
