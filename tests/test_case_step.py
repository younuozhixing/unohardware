"""The case STEP files: a closed faceted solid, the lid's fins in the mesh, and the copies for the shop."""
import glob
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))

import case_step  # noqa: E402

CUBE = [
    ((0.0, 0.0, 0.0), (10.0, 10.0, 0.0), (10.0, 0.0, 0.0)),
    ((0.0, 0.0, 0.0), (0.0, 10.0, 0.0), (10.0, 10.0, 0.0)),
    ((0.0, 0.0, 10.0), (10.0, 0.0, 10.0), (10.0, 10.0, 10.0)),
    ((0.0, 0.0, 10.0), (10.0, 10.0, 10.0), (0.0, 10.0, 10.0)),
    ((0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (10.0, 0.0, 10.0)),
    ((0.0, 0.0, 0.0), (10.0, 0.0, 10.0), (0.0, 0.0, 10.0)),
    ((0.0, 10.0, 0.0), (0.0, 10.0, 10.0), (10.0, 10.0, 10.0)),
    ((0.0, 10.0, 0.0), (10.0, 10.0, 10.0), (10.0, 10.0, 0.0)),
    ((0.0, 0.0, 0.0), (0.0, 0.0, 10.0), (0.0, 10.0, 10.0)),
    ((0.0, 0.0, 0.0), (0.0, 10.0, 10.0), (0.0, 10.0, 0.0)),
    ((10.0, 0.0, 0.0), (10.0, 10.0, 0.0), (10.0, 10.0, 10.0)),
    ((10.0, 0.0, 0.0), (10.0, 10.0, 10.0), (10.0, 0.0, 10.0)),
]


def test_a_cube_becomes_one_closed_faceted_solid(tmp_path):
    """A closed shell, the right volume, and only eight points: corners are shared, not repeated."""
    tris = case_step.welded(CUBE)
    assert case_step.boundary_edges(tris) == 0
    assert round(case_step.volume(tris)) == 1000
    out = tmp_path / "cube.step"
    case_step.write_step(str(out), [("cube", tris)], "cube")
    text = out.read_text()
    assert "AUTOMOTIVE_DESIGN" in text and "MANIFOLD_SOLID_BREP('cube'" in text
    assert text.count("FACE_SURFACE(") == 12
    assert text.count("CARTESIAN_POINT(") == 14            # 8 corners + one canonical point per plane
    before = out.read_bytes()
    case_step.write_step(str(out), [("cube", case_step.welded(CUBE))], "cube")
    assert out.read_bytes() == before                     # the same input writes the same file


def test_an_inverted_mesh_is_turned_outwards(tmp_path):
    """STL may arrive wound the other way; the writer flips it so every solid is positive."""
    out = tmp_path / "flipped.step"
    case_step.write_step(str(out), [("cube", [(a, c, b) for a, b, c in CUBE])], "cube")
    assert case_step.volume(case_step.welded([tuple(reversed(t)) for t in CUBE])) < 0
    assert out.read_text().count("FACE_SURFACE(") == 12


def test_the_lid_has_its_fins():
    """The fins are 12 mm plates. An intersection where the box and the round top should be unioned
    left only the 0.6 mm top rods, and the STEP would show a flat lid."""
    path = os.path.join(case_step.ROOT, "case", "uno_case_lid.stl")
    if not os.path.exists(path):
        pytest.skip("no case STL; run make case")
    tris = case_step.read_stl(path)
    span = max(max(p[2] for p in t) - min(p[2] for p in t) for t in tris)
    assert span > 10                                          # the fin wall, not the rounded top alone
    assert case_step.volume(case_step.welded(tris)) > 10000   # the 22 fins are part of the solid


def test_every_case_part_is_a_closed_mesh():
    paths = sorted(glob.glob(os.path.join(case_step.ROOT, "case", "*.stl")))
    if not paths:
        pytest.skip("no case STL; run make case")
    for path in paths:
        tris = case_step.welded(case_step.read_stl(path))
        assert case_step.boundary_edges(tris) == 0, os.path.basename(path)


def test_the_step_files_carry_a_named_solid_for_every_manufactured_part():
    expected = {
        "uno_case": ("half_a", "half_b", "lid", "fan_guard"),
        "uno_case_ai": ("half_a", "half_b", "lid", "fan_guard", "door"),
    }
    for case, parts in expected.items():
        path = os.path.join(case_step.ROOT, "case", case + ".step")
        if not os.path.exists(path):
            pytest.skip("no STEP; run make case")
        text = open(path, encoding="ascii").read()
        for part in parts:
            assert f"MANIFOLD_SOLID_BREP('{case}_{part}" in text, (case, part)
        for part in parts:
            assert os.path.exists(os.path.join(case_step.ROOT, "mechanical", case + ".step")), case
