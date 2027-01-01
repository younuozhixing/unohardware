#!/usr/bin/env python3
"""Mechanical files for the board shop and the enclosure maker, in mechanical/.

  make mech                 (after make boards and make case)

Writes one file per board and for the enclosure:

  <slug>-outline.dxf        board outline and cut-outs (KiCad's Edge.Cuts layer), millimetres
  <slug>-outline.dwg        the same outline as a real DWG (R2000), written by GNU LibreDWG dxf2dwg
  <slug>.step               3D board with components, from the fabrication release or kicad-cli
  uno_case.step             enclosure: one named solid per manufactured part (from case/)
  uno_case_ai.step          the AI-card enclosure, same
  <case>-outline.dxf        top-view outline of the assembled case
  uno_case-<part>.dxf       2D top-view outline of each manufactured part (OpenSCAD projection);
                            uno_case_ai-door.dxf is the AI case's door
  and a .dwg next to every one of those DXFs

DXF is AutoCAD's interchange format: every CAD system opens it.  The .dwg files are converted
from the DXF with dxf2dwg (GNU LibreDWG, https://www.gnu.org/software/libredwg/), as DWG R2000
so every CAD opens them; when dxf2dwg is not installed the DWG files are left as they are.  The
enclosure and board outlines are written by KiCad and OpenSCAD; the enclosure outlines need
the uno-scad container image and are skipped (leaving the tracked files) when docker is absent.
Run with KiCad's Python; needs nothing but the standard library and kicad-cli (dxf2dwg optional).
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


def read_bytes(path):
    """A file's bytes, closed again; a file that cannot be read is a build error."""
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError as e:
        raise SystemExit(f"{os.path.basename(path)} cannot be read: {e}") from None


def put(path, blob):
    """Write bytes whole and in place, so an interrupted run leaves the old file."""
    tmp = path + ".tmp"
    with open(tmp, "wb") as stream:
        stream.write(blob)
    os.replace(tmp, path)


def dxf2dwg_tool():
    return os.environ.get("DXF2DWG") or shutil.which("dxf2dwg")


def ascii_dxf(dxf_bytes):
    """OpenSCAD's projection() writes a DXF with only BLOCKS and ENTITIES and no HEADER or
    TABLES section; dxf2dwg then drops every entity (layer 0 unknown).  A DXF that has no
    HEADER section is wrapped in a minimal R12 one with a single layer 0."""
    text = dxf_bytes.decode("ascii", errors="replace")
    raw = text.splitlines()
    lines = [line.strip() for line in raw]
    if "HEADER" in lines:
        return text
    try:
        i = lines.index("ENTITIES")
    except ValueError:
        return text
    body, j = [], i + 1
    while j < len(lines) - 1 and not (lines[j] == "0" and lines[j + 1] == "ENDSEC"):
        body.append(raw[j])
        j += 1
    head = ["0", "SECTION", "2", "HEADER", "9", "$ACADVER", "1", "AC1009", "0", "ENDSEC",
            "0", "SECTION", "2", "TABLES", "0", "TABLE", "2", "LAYER", "70", "1",
            "0", "LAYER", "2", "0", "70", "0", "62", "7", "6", "CONTINUOUS", "0", "ENDTAB", "0", "ENDSEC",
            "0", "SECTION", "2", "ENTITIES"]
    return "\n".join(head + body + ["0", "ENDSEC", "0", "EOF"]) + "\n"


def dwg_of(dxf_path):
    """Write the .dwg next to a .dxf with GNU LibreDWG's dxf2dwg as DWG R2000 (AC1015), which
    every CAD since AutoCAD 2000 opens.  Left alone when dxf2dwg is not installed."""
    tool = dxf2dwg_tool()
    if not tool:
        return
    out = os.path.splitext(dxf_path)[0] + ".dwg"
    with open(dxf_path, "rb") as f:
        blob = f.read()
    norm = ascii_dxf(blob)
    with tempfile.TemporaryDirectory() as tmp:
        src = dxf_path
        if norm != blob.decode("ascii", errors="replace"):
            src = os.path.join(tmp, "in.dxf")
            with open(src, "w", encoding="ascii") as stream:
                stream.write(norm)
        tmp_out = os.path.join(tmp, "out.dwg")
        ok = run([tool, "--as", "r2000", "-y", "-o", tmp_out, src], f"{os.path.basename(dxf_path)}: dxf2dwg")
        if ok and os.path.exists(tmp_out) and os.path.getsize(tmp_out) > 0:
            put(out, read_bytes(tmp_out))
            print(f"  {os.path.relpath(out, ROOT)}")
        elif ok:
            err(f"{os.path.basename(dxf_path)}: dxf2dwg wrote no DWG")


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
            put(out, read_bytes(tmp_out))
            print(f"  {os.path.relpath(out, ROOT)}")
            dwg_of(out)
        elif ok:
            err(f"{slug}: kicad-cli wrote no DXF")


def board_step(slug):
    out = os.path.join(OUT, slug + ".step")
    released = os.path.join(ROOT, "fab", "release", slug, slug + ".step")
    if os.path.exists(released):
        put(out, read_bytes(released))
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
        put(out, read_bytes(src))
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
            put(out, read_bytes(src))
            print(f"  {os.path.relpath(out, ROOT)}")
            dwg_of(out)


def main(argv):
    os.makedirs(OUT, exist_ok=True)
    if not dxf2dwg_tool():
        print("dxf2dwg (GNU LibreDWG) not found: .dwg files left as they are")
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
