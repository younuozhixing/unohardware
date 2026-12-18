#!/usr/bin/env python3
"""Mechanical files for the board shop and the enclosure maker, in mechanical/.

  make mech                 (after make boards and make case)

Writes one file per board and for the enclosure:

  <slug>-outline.dxf        board outline and cut-outs (KiCad's Edge.Cuts layer), millimetres
  <slug>.step               3D board with components, from the fabrication release or kicad-cli
  uno_case.step             enclosure: one named solid per manufactured part (from case/)
  uno_case_ai.step          the AI-card enclosure, same
  <case>-outline.dxf        top-view outline of the assembled case
  uno_case-<part>.dxf       2D top-view outline of each manufactured part (OpenSCAD projection);
                            uno_case_ai-door.dxf is the AI case's door

DXF is AutoCAD's interchange format: every CAD system opens it and saves it as .dwg.  The
enclosure and board outlines are written by KiCad and OpenSCAD; the enclosure outlines need
the uno-scad container image and are skipped (leaving the tracked files) when docker is absent.
Run with KiCad's Python; needs nothing but the standard library and kicad-cli.
"""
import os
import shutil
import subprocess
import sys
import tempfile

import kicad
from model import ROOT, err

BOARDS = ["uno_capture", "uno_compute", "uno_som", "uno_adp_hdmi", "uno_adp_gmsl", "uno_adp_gmsl12"]
CASES = [("uno_case", ["half_a", "half_b", "lid", "fan_guard"]),
         ("uno_case_ai", ["half_a", "half_b", "lid", "fan_guard", "door"])]
OUT = os.path.join(ROOT, "mechanical")


def run(cmd, what, timeout=900):
    done = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if done.returncode:
        err(f"{what}: {(done.stderr or done.stdout).strip()[-400:]}")
        return False
    return True


def put(path, blob):
    """Write bytes whole and in place, so an interrupted run leaves the old file."""
    tmp = path + ".tmp"
    with open(tmp, "wb") as stream:
        stream.write(blob)
    os.replace(tmp, path)


def board_dxf(slug):
    pcb = os.path.join(ROOT, "routed", slug + ".kicad_pcb")
    if not os.path.exists(pcb):
        err(f"{slug}: no routed board at routed/{slug}.kicad_pcb; run make route first")
        return
    out = os.path.join(OUT, slug + "-outline.dxf")
    with tempfile.TemporaryDirectory() as tmp:
        tmp_out = os.path.join(tmp, "out.dxf")
        ok = run([kicad.CLI, "pcb", "export", "dxf", "--layers", "Edge.Cuts", "--output-units", "mm",
                  "--mode-single", "-o", tmp_out, pcb], f"{slug}: kicad-cli pcb export dxf")
        if ok and os.path.exists(tmp_out):
            put(out, open(tmp_out, "rb").read())
            print(f"  {os.path.relpath(out, ROOT)}")
        elif ok:
            err(f"{slug}: kicad-cli wrote no DXF")


def board_step(slug):
    out = os.path.join(OUT, slug + ".step")
    released = os.path.join(ROOT, "fab", "release", slug, slug + ".step")
    if os.path.exists(released):
        put(out, open(released, "rb").read())
        print(f"  {os.path.relpath(out, ROOT)} (from fab/release/{slug}/)")
        return
    pcb = os.path.join(ROOT, "routed", slug + ".kicad_pcb")
    if not os.path.exists(pcb):
        err(f"{slug}: no routed board and no fabrication release; cannot write a STEP")
        return
    ok = run([kicad.CLI, "pcb", "export", "step", "--subst-models", "--force", "-o", out, pcb],
             f"{slug}: kicad-cli pcb export step")
    if ok and os.path.exists(out):
        print(f"  {os.path.relpath(out, ROOT)}")


def case_steps():
    for case, _ in CASES:
        src = os.path.join(ROOT, "case", case + ".step")
        if not os.path.exists(src):
            err(f"{case}: no case/{case}.step; run make case first")
            continue
        out = os.path.join(OUT, case + ".step")
        put(out, open(src, "rb").read())
        print(f"  {os.path.relpath(out, ROOT)} (from case/)")


def case_dxf(case, parts):
    """Top-view DXF of each manufactured part and of the assembled case, through OpenSCAD's
    projection() in the uno-scad container."""
    if shutil.which("docker") is None:
        print(f"  {case}: docker not found, DXF outlines left as they are")
        return
    case_dir = os.path.join(ROOT, "case")
    jobs = [(case + "-outline", "union() { " + " ".join(p + "();" for p in parts) + " }")]
    jobs += [(f"{case}-{p}", f"{p}();") for p in parts]
    with tempfile.TemporaryDirectory() as tmp:
        os.chmod(tmp, 0o777)
        for name, body in jobs:
            scad = os.path.join(tmp, name + ".scad")
            with open(scad, "w", encoding="utf-8") as stream:
                stream.write(f"use </case/{case}.scad>\nprojection(cut = false) {body}\n")
        script = " && ".join(f"xvfb-run -a openscad -q -o /w/{name}.dxf /w/{name}.scad" for name, _ in jobs)
        ok = run(["docker", "run", "--rm", "-v", f"{tmp}:/w", "-v", f"{case_dir}:/case:ro", "uno-scad",
                  "sh", "-c", "cd /w && " + script], f"{case}: openscad DXF export")
        if not ok:
            return
        for name, _ in jobs:
            src = os.path.join(tmp, name + ".dxf")
            if not os.path.exists(src):
                err(f"{case}: openscad wrote no {name}.dxf")
                continue
            out = os.path.join(OUT, name + ".dxf")
            put(out, open(src, "rb").read())
            print(f"  {os.path.relpath(out, ROOT)}")


def main(argv):
    os.makedirs(OUT, exist_ok=True)
    print("board outlines and 3D models:")
    for slug in BOARDS:
        board_dxf(slug)
        board_step(slug)
    print("enclosure:")
    case_steps()
    for case, parts in CASES:
        case_dxf(case, parts)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except SystemExit:
        raise
    except Exception as exc:                              # noqa: BLE001
        err(f"mech: {exc}")
        sys.exit(1)
