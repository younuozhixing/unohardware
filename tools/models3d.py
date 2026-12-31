#!/usr/bin/env python3
"""3D models for the viewer: every board from KiCad, every case part from OpenSCAD's STL files.

  make models               (after make boards; the case parts need make case to have run)

KiCad exports each board as binary glTF with the 3D model of every part, each under a node named by
its reference designator. This tool flattens that into one welded triangle mesh per board, with the
triangles of each part kept together so the viewer can pick and highlight a connector, and writes it
as viewer/3d/<name>.js. Where a routed copy of the board exists its tracks are included. The case
parts come from case/*.stl, which OpenSCAD writes in their assembled positions.

A model is a script, not a binary file, so the viewer can load it with a script tag: that works from
a file:// page as well as from a web server. Positions are 16-bit, scaled to the model's bounding box
(better than a micron on these boards); each vertex carries an index into a short colour table; the
viewer derives the normals. Copper is included only while a board stays under BUDGET triangles: tracks
and pads if they fit, else pads, else just the board, its print and its parts. The files in viewer/3d/
are build products and are not kept in git.
"""
import base64
import json
import os
import re
import struct
import subprocess
import sys
import tempfile

import numpy as np

import kicad
from model import ROOT, atomic_write

OUT = os.path.join(ROOT, "viewer", "3d")
BOARDS = {"uno_capture": "capture-board", "uno_adp_hdmi": "camera-adapters", "uno_adp_gmsl": "camera-adapters",
          "uno_adp_gmsl12": "camera-adapters", "uno_compute": "compute-board", "uno_som": "compute-board"}
# case parts: file suffix -> (name in the viewer, colour)
SHELL, METAL, FAN, PLASTIC = (0.137, 0.149, 0.169), (0.827, 0.855, 0.886), (0.09, 0.10, 0.11), (0.090, 0.098, 0.114)
CASE_PARTS = [("half_a", "Shell A", SHELL), ("half_b", "Shell B", SHELL), ("lid", "Heat-sink lid", METAL),
              ("fan_guard", "Fan guard", PLASTIC), ("fan", "Fan", FAN), ("door", "Door", SHELL)]
BUDGET = 200_000                    # triangles per board: about 4 MB of script, and smooth on a laptop GPU
REF = re.compile(r"^[A-Z]+[0-9]+$")
COMPONENT = {5120: "i1", 5121: "u1", 5122: "<i2", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def read_glb(path):
    """A binary glTF file as (json, binary chunk). A file that is truncated, not glTF 2, or whose
    JSON does not parse stops with a sentence naming the file."""
    with open(path, "rb") as f:
        data = f.read()
    if len(data) < 20:
        raise SystemExit(f"{path}: too short for a glTF 2 binary file")
    magic, version, _ = struct.unpack("<4sII", data[:12])
    if magic != b"glTF" or version != 2:
        raise SystemExit(f"{path}: not a glTF 2 binary file")
    n, kind = struct.unpack("<I4s", data[12:20])
    if kind != b"JSON" or 20 + n + 8 > len(data):
        raise SystemExit(f"{path}: the first chunk is not JSON, or the file is truncated")
    try:
        doc = json.loads(data[20:20 + n])
    except ValueError as e:
        raise SystemExit(f"{path}: the glTF JSON does not parse: {e}") from None
    at = 20 + n
    m, kind = struct.unpack("<I4s", data[at:at + 8])
    if kind != b"BIN\0" or at + 8 + m > len(data):
        raise SystemExit(f"{path}: no binary chunk, or the file is truncated")
    return doc, data[at + 8:at + 8 + m]


def accessor(doc, blob, i):
    a = doc["accessors"][i]
    view = doc["bufferViews"][a["bufferView"]]
    dtype, width = np.dtype(COMPONENT[a["componentType"]]), WIDTH[a["type"]]
    start = view.get("byteOffset", 0) + a.get("byteOffset", 0)
    stride = view.get("byteStride", 0) or dtype.itemsize * width
    if stride == dtype.itemsize * width:
        out = np.frombuffer(blob, dtype, a["count"] * width, start)
    else:
        raw = np.frombuffer(blob, np.uint8, a["count"] * stride, start).reshape(a["count"], stride)
        out = raw[:, :dtype.itemsize * width].copy().view(dtype)
    return out.reshape(a["count"], width) if width > 1 else out


def node_matrix(node):
    if "matrix" in node:
        return np.array(node["matrix"], float).reshape(4, 4).T          # glTF stores columns
    m = np.eye(4)
    if "scale" in node:
        m = np.diag(list(node["scale"]) + [1.0]) @ m
    if "rotation" in node:
        x, y, z, w = node["rotation"]
        r = np.eye(4)
        r[:3, :3] = [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]
        m = r @ m
    if "translation" in node:
        t = np.eye(4)
        t[:3, 3] = node["translation"]
        m = t @ m
    return m


def srgb(c):
    """Linear colour factor to 8-bit sRGB."""
    c = np.clip(np.array(c[:3], float), 0, 1)
    return np.round(255 * np.where(c <= 0.0031308, 12.92 * c, 1.055 * c ** (1 / 2.4) - 0.055)).astype(np.uint8)


def board_triangles(path):
    """{part name: [(points (n, 3) in mm, triangles (m, 3), colour)]} of a KiCad glTF export.
    Axes: x to the right and y to the top of the board as KiCad draws it, z up from the board."""
    doc, blob = read_glb(path)
    parts = {}

    def walk(i, parent, name):
        node = doc["nodes"][i]
        world = parent @ node_matrix(node)
        if REF.match(node.get("name") or ""):
            name = node["name"]
        if "mesh" in node:
            for prim in doc["meshes"][node["mesh"]]["primitives"]:
                if prim.get("mode", 4) != 4 or "POSITION" not in prim["attributes"]:
                    continue
                pos = accessor(doc, blob, prim["attributes"]["POSITION"]).astype(float)
                tri = (accessor(doc, blob, prim["indices"]).astype(np.int64) if "indices" in prim
                       else np.arange(len(pos))).reshape(-1, 3)
                p = (np.c_[pos, np.ones(len(pos))] @ world.T)[:, :3] * 1000.0          # metres to mm
                p = np.c_[p[:, 0], -p[:, 2], p[:, 1]]                                 # glTF is y-up
                if np.linalg.det(world[:3, :3]) < 0:
                    tri = tri[:, ::-1]                                               # a mirrored part
                mat = doc["materials"][prim["material"]] if "material" in prim else {}
                colour = srgb(mat.get("pbrMetallicRoughness", {}).get("baseColorFactor", [0.6, 0.6, 0.6, 1]))
                parts.setdefault(name, []).append((p, tri, colour))
        for c in node.get("children", []):
            walk(c, world, name)

    for root in doc["scenes"][doc.get("scene", 0)]["nodes"]:
        walk(root, np.eye(4), "board")
    return parts


def stl_triangles(path):
    """Points and triangles of an ASCII STL file. A vertex that is not three numbers is not an
    ASCII STL file either."""
    with open(path, errors="replace") as f:
        text = f.read()
    nums = re.findall(r"vertex\s+(\S+)\s+(\S+)\s+(\S+)", text)
    if not nums or len(nums) % 3:
        raise SystemExit(f"{path}: not an ASCII STL file")
    try:
        pts = np.array(nums, float)
    except ValueError:
        raise SystemExit(f"{path}: not an ASCII STL file (a vertex is not a number)") from None
    return pts, np.arange(len(pts)).reshape(-1, 3)


def pack(name, parts, meta=None):
    """Write viewer/3d/<name>.js from {part: [(points, triangles, colour)]}. Returns (vertices, triangles)."""
    palette = []
    lo = np.min([p.min(axis=0) for chunks in parts.values() for p, _, _ in chunks], axis=0)
    hi = np.max([p.max(axis=0) for chunks in parts.values() for p, _, _ in chunks], axis=0)
    size = np.maximum(hi - lo, 1e-6)
    verts, index, table, base = [], [], [], 0
    for part in sorted(parts, key=lambda n: (n != "board", [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", n)])):
        rows, tris = [], []
        for p, tri, colour in parts[part]:
            q = np.round((p - lo) / size * 65535).astype(np.uint16)
            rgb = [int(c) for c in colour]
            if rgb not in palette:
                palette.append(rgb)
            row = np.zeros((len(q), 4), dtype="<u2")                # x, y, z, colour number
            row[:, :3] = q
            row[:, 3] = palette.index(rgb)
            tris.append(tri + sum(len(r) for r in rows))
            rows.append(row)
        rows, tris = np.concatenate(rows), np.concatenate(tris)
        uniq, inverse = np.unique(rows.view("V8"), return_inverse=True)         # weld identical corners
        tris = inverse.reshape(-1)[tris]
        tris = tris[(tris[:, 0] != tris[:, 1]) & (tris[:, 1] != tris[:, 2]) & (tris[:, 0] != tris[:, 2])]
        if not len(tris):
            continue
        pts = np.concatenate([p for p, _, _ in parts[part]])
        table.append([part, len(index) and sum(len(t) for t in index) * 3, len(tris) * 3,
                      [round(float(v), 3) for v in np.r_[pts.min(axis=0), pts.max(axis=0)]]])
        verts.append(uniq)
        index.append((tris + base).astype("<u4"))
        base += len(uniq)
    v, i = np.concatenate(verts).tobytes(), np.concatenate(index).tobytes()
    doc = dict(name=name, min=[round(float(x), 4) for x in lo], size=[round(float(x), 4) for x in size],
               vertices=base, triangles=len(i) // 12, palette=palette, parts=table, **(meta or {}),
               v=base64.b64encode(v).decode(), i=base64.b64encode(i).decode())
    os.makedirs(OUT, exist_ok=True)
    atomic_write(os.path.join(OUT, name + ".js"), f"UNO3D({json.dumps(doc, separators=(',', ':'))});\n")
    return base, len(i) // 12


def board(slug):
    """One board: the routed copy with its tracks if there is one, else the placed board."""
    routed = os.path.join(ROOT, "routed", slug + ".kicad_pcb")
    placed = os.path.join(ROOT, BOARDS[slug], "kicad", slug + ".kicad_pcb")
    src = routed if os.path.exists(routed) else placed
    if not os.path.exists(src):
        return None
    tiers = [("tracks and pads", ["--include-tracks", "--include-pads"]), ("pads", ["--include-pads"]), ("no copper", [])]
    if src == placed:
        tiers = tiers[1:]
    with tempfile.TemporaryDirectory() as tmp:
        for copper, flags in tiers:
            glb = os.path.join(tmp, slug + ".glb")
            if os.path.exists(glb):
                os.remove(glb)
            run = subprocess.run([kicad.CLI, "pcb", "export", "glb", "--force", "--subst-models", "--include-silkscreen",
                                  "--include-soldermask", *flags, "-o", glb, src], capture_output=True, text=True,
                                 timeout=1800)
            if not os.path.exists(glb):
                raise SystemExit(f"{slug}: KiCad wrote no 3D model\n{run.stdout[-2000:]}{run.stderr[-2000:]}")
            parts = board_triangles(glb)
            if sum(len(t) for chunks in parts.values() for _, t, _ in chunks) <= BUDGET or not flags:
                break
    body = np.concatenate([p for p, _, _ in parts["board"]])
    origin = np.r_[body[:, :2].min(axis=0), 0.0]            # board corner to (0, 0); z stays as KiCad has it
    parts = {k: [(p - origin, t, c) for p, t, c in chunks] for k, chunks in parts.items()}
    return pack(slug, parts, dict(kind="board", routed=src == routed, copper=copper))


def case(name):
    parts = {}
    for suffix, label, colour in CASE_PARTS:
        path = os.path.join(ROOT, "case", f"{name}_{suffix}.stl")
        if os.path.exists(path):
            pts, tri = stl_triangles(path)
            parts[label] = [(pts, tri, (np.array(colour) * 255).astype(np.uint8))]
    if not parts:
        return None
    return pack(name, parts, dict(kind="case"))


def main():
    names = sys.argv[1:] or list(BOARDS) + ["uno_case", "uno_case_ai"]
    unknown = [n for n in names if n not in BOARDS and n not in ("uno_case", "uno_case_ai")]
    if unknown:
        raise SystemExit(f"unknown model {', '.join(unknown)}; choose from {', '.join(BOARDS)}, uno_case, uno_case_ai")
    for n in names:
        got = board(n) if n in BOARDS else case(n)
        if got is None:
            print(f"{n}: nothing to convert yet (run make boards, make case)")
            continue
        size = os.path.getsize(os.path.join(OUT, n + ".js"))
        print(f"{n}: {got[0]:,} vertices, {got[1]:,} triangles, {size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
