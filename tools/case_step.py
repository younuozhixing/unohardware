#!/usr/bin/env python3
"""STEP files of the enclosure, for the manufacturer.

  make case                 (after tools/render_case.sh has written the STL files)

Each case becomes one AP214 STEP with a named solid for every part a shop makes (shells, lid, fan
guard, and the AI case's door; the fan is a bought part and stays out). OpenSCAD can only write a
mesh, so each part is written as a faceted B-rep: a closed shell of planar triangular faces with
polyline loops, which every CAD and CAM system reads as a solid. Parts that export as several
touching shells (the fan guard's rings are one) become one solid each, named `<part>_2` and so on.

The file is millimetres, deterministic (no timestamp, points and planes written in STL order), and
about 200 bytes per triangle. `case/<case>.step` is the kept copy; `mechanical/<case>.step` is the
copy for the shop, written every run.

Run with KiCad's Python, like the other tools: it needs nothing but the standard library.
"""
import math
import os
import re
import shutil
import struct
import sys

from model import ROOT

PARTS = [("half_a", "Shell A"), ("half_b", "Shell B"), ("lid", "Heat-sink lid"),
         ("fan_guard", "Fan guard")]
AI_PARTS = [("door", "Door")]
SCHEMA = "AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }"
DIGITS = 6                  # mm: the STL's own resolution, and what welds coincident corners


def read_stl(path):
    """The triangles of an ASCII or binary STL as (a, b, c) point triples."""
    with open(path, "rb") as stream:
        data = stream.read()
    if data[:5] != b"solid" or b"facet" not in data[:2048]:
        count = struct.unpack("<I", data[80:84])[0]
        if len(data) != 84 + count * 50:
            raise SystemExit(f"{path}: not an STL file")
        tris = []
        for i in range(count):
            values = struct.unpack("<12fH", data[84 + i * 50:84 + (i + 1) * 50])
            tris.append((values[3:6], values[6:9], values[9:12]))
        return tris
    found = re.findall(r"vertex\s+(\S+)\s+(\S+)\s+(\S+)", data.decode("ascii", "replace"))
    if not found or len(found) % 3:
        raise SystemExit(f"{path}: not an ASCII STL file")
    points = [tuple(float(x) for x in row) for row in found]
    return [tuple(points[i:i + 3]) for i in range(0, len(points), 3)]


def key(point):
    return tuple(round(value, DIGITS) for value in point)


def welded(tris):
    """Triangles with their corners rounded to DIGITS, degenerate ones dropped."""
    out = []
    for tri in tris:
        corners = tuple(key(point) for point in tri)
        if len(set(corners)) == 3:
            out.append(corners)
    if not out:
        raise SystemExit("a part has no triangles left after welding")
    return out


def components(tris):
    """Connected groups of triangles sharing a welded corner, in the order they first appear."""
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b, c in tris:
        ra = find(a)
        for corner in (b, c):
            rb = find(corner)
            if ra != rb:
                parent[rb] = ra
    groups = {}
    for tri in tris:
        groups.setdefault(find(tri[0]), []).append(tri)
    return list(groups.values())


def normal(a, b, c):
    u = tuple(b[i] - a[i] for i in range(3))
    v = tuple(c[i] - a[i] for i in range(3))
    n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
    length = math.sqrt(sum(value * value for value in n))
    if length < 1e-12:
        return None
    return tuple(value / length for value in n)


def volume(tris):
    total = 0.0
    for a, b, c in tris:
        total += (a[0] * (b[1] * c[2] - b[2] * c[1])
                  - a[1] * (b[0] * c[2] - b[2] * c[0])
                  + a[2] * (b[0] * c[1] - b[1] * c[0]))
    return total / 6.0


def boundary_edges(tris):
    """Edges used by one triangle only: a shell that is not closed has them."""
    edges = {}
    for a, b, c in tris:
        for u, v in ((a, b), (b, c), (c, a)):
            edges[(u, v)] = edges.get((u, v), 0) + 1
    return sum(1 for (u, v), n in edges.items() if edges.get((v, u), 0) != n)


def real(value):
    text = f"{value:.9g}"
    if "e" in text or "E" in text:
        mantissa, exponent = re.split("[eE]", text)
        if "." not in mantissa:
            mantissa += ".0"
        return f"{mantissa}E{int(exponent):+03d}"
    return text if "." in text else text + ".0"


class Writer:
    def __init__(self):
        self.rows = []

    def add(self, text):
        self.rows.append(text)
        return len(self.rows)

    def text(self):
        return "\n".join(f"#{i}={row};" for i, row in enumerate(self.rows, 1))


def refs(ids, width=64):
    """A Part 21 aggregate, wrapped so no line grows without bound."""
    ids = ["#%d" % i for i in ids]
    lines = [",".join(ids[i:i + width]) for i in range(0, len(ids), width)]
    return "(" + ",\n".join(lines) + ")"


def write_step(path, bodies, title):
    """One AP214 STEP of `bodies` = [(name, triangles)] in millimetres."""
    w = Writer()
    app = w.add("APPLICATION_CONTEXT('core data for automotive mechanical design processes')")
    w.add(f"APPLICATION_PROTOCOL_DEFINITION('international standard','automotive_design',2000,#{app})")
    pctx = w.add(f"PRODUCT_CONTEXT('',#{app},'mechanical')")
    dctx = w.add(f"PRODUCT_DEFINITION_CONTEXT('part definition',#{app},'design')")
    unit = w.add("(LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.))")
    tolerance = w.add(f"UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE(1.E-06),#{unit},"
                      "'distance_accuracy_value','confusion accuracy')")
    rctx = w.add("(GEOMETRIC_REPRESENTATION_CONTEXT(3) "
                 f"GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT((#{tolerance})) "
                 f"GLOBAL_UNIT_ASSIGNED_CONTEXT((#{unit})) "
                 "REPRESENTATION_CONTEXT('','3D with units and uncertainty'))")
    items = []
    for name, tris in bodies:
        tris = welded(tris)
        if volume(tris) < 0:                       # STL is outward; keep every solid positive
            tris = [(a, c, b) for a, b, c in tris]
        points, planes, faces = {}, {}, []
        for a, b, c in tris:
            n = normal(a, b, c)
            if n is None:
                continue
            offset = sum(n[i] * a[i] for i in range(3))
            plane_key = tuple(round(value, DIGITS) for value in n) + (round(offset, DIGITS),)
            plane = planes.get(plane_key)
            if plane is None:
                # a canonical point on the plane and two directions: shared by every face on it
                location = tuple(value * offset for value in n)
                loc = w.add("CARTESIAN_POINT('',(%s))" % ",".join(real(v) for v in location))
                axis = w.add("DIRECTION('',(%s))" % ",".join(real(v) for v in n))
                seed = (1.0, 0.0, 0.0) if abs(n[0]) < 0.9 else (0.0, 1.0, 0.0)
                x = normal((0.0, 0.0, 0.0), seed, n)
                direction = w.add("DIRECTION('',(%s))" % ",".join(real(v) for v in x))
                placement = w.add(f"AXIS2_PLACEMENT_3D('',#{loc},#{axis},#{direction})")
                plane = w.add(f"PLANE('',#{placement})")
                planes[plane_key] = plane
            corners = []
            for point in (a, b, c):
                corner = points.get(point)
                if corner is None:
                    corner = w.add("CARTESIAN_POINT('',(%s))" % ",".join(real(v) for v in point))
                    points[point] = corner
                corners.append(corner)
            loop = w.add("POLY_LOOP('',%s)" % refs(corners))
            bound = w.add(f"FACE_OUTER_BOUND('',#{loop},.T.)")
            faces.append(w.add(f"FACE_SURFACE('',(#{bound}),#{plane},.T.)"))
        shell = w.add("CLOSED_SHELL('',%s)" % refs(faces))
        items.append(w.add(f"MANIFOLD_SOLID_BREP('{name}',#{shell})"))
    rep = w.add("SHAPE_REPRESENTATION('',%s,#%d)" % (refs(items), rctx))
    product = w.add(f"PRODUCT('{title}','{title}','',(#{pctx}))")
    formation = w.add(f"PRODUCT_DEFINITION_FORMATION_WITH_SPECIFIED_SOURCE('','',#{product},.NOT_KNOWN.)")
    definition = w.add(f"PRODUCT_DEFINITION('design','',#{formation},#{dctx})")
    shape = w.add(f"PRODUCT_DEFINITION_SHAPE('','',#{definition})")
    w.add(f"SHAPE_DEFINITION_REPRESENTATION(#{shape},#{rep})")
    header = ("ISO-10303-21;\nHEADER;\n"
              f"FILE_DESCRIPTION(('{title}, {len(bodies)} parts, faceted B-rep in mm'),'2;1');\n"
              f"FILE_NAME('{title}.step','',(''),(''),'','','');\n"
              f"FILE_SCHEMA(('{SCHEMA}'));\nENDSEC;\nDATA;\n")
    open(path, "w", encoding="ascii", newline="\n").write(header + w.text() + "\nENDSEC;\nEND-ISO-10303-21;\n")
    return len(w.rows)


def build(case):
    """Bodies of one case: every manufactured part, split where it exports as touching shells."""
    parts = PARTS + (AI_PARTS if case == "uno_case_ai" else [])
    bodies = []
    for suffix, label in parts:
        path = os.path.join(ROOT, "case", f"{case}_{suffix}.stl")
        if not os.path.exists(path):
            raise SystemExit(f"{path}: run make case first")
        shells = components(welded(read_stl(path)))
        if len(shells) > 1:
            print(f"  {label}: {len(shells)} closed shells, written as separate solids")
        for i, shell in enumerate(shells, 1):
            name = f"{case}_{suffix}" + (f"_{i}" if len(shells) > 1 else "")
            open_edges = boundary_edges(shell)
            if open_edges:
                raise SystemExit(f"{path}: {open_edges} edges of one shell are not closed")
            bodies.append((name, shell))
    return bodies


def main(argv):
    cases = argv or ["uno_case", "uno_case_ai"]
    for case in cases:
        bodies = build(case)
        out = os.path.join(ROOT, "case", case + ".step")
        count = write_step(out, bodies, case)
        copy = os.path.join(ROOT, "mechanical", case + ".step")
        os.makedirs(os.path.dirname(copy), exist_ok=True)
        shutil.copyfile(out, copy)
        print(f"{case}: {len(bodies)} solids, {count:,} entities, {os.path.getsize(out) / 1e6:.1f} MB "
              f"-> {os.path.relpath(out, ROOT)}, {os.path.relpath(copy, ROOT)}")


if __name__ == "__main__":
    main(sys.argv[1:])
