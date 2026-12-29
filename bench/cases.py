"""The benchmark cases: what a user would plausibly convert, and what should come out.

Every expectation is worked out from how the input is built, never copied from what the converter
prints. "supported" cases must pass. "backlog" cases are known gaps and may fail.

Not covered: PNG, JPG, WEBP and PDF, because every run would cost money, and DWG, because it needs a
converter that is not installed here.
"""

import json
import math
import re
import sys
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

import ezdxf
import numpy as np
import trimesh
from ezdxf.acis import api as acis
from ezdxf.render import forms
from PIL import Image

sys.path.append(str(Path(__file__).parent.parent / "tests"))
from step_fixture import FACES, UNIT_LINES, refer_to, write_step

CASES = []


@dataclass
class Case:
    name: str
    status: str
    make: Callable[[Path], Path]
    args: tuple
    expect: dict  # see score.judge


def case(name, status, *args, **expect):
    """Register a function that writes the input into a folder and returns its path."""

    def register(make):
        CASES.append(Case(name, status, make, args, expect))
        return make

    return register


# A box of 100 x 200 mm in plan and 300 mm high, in most cases below.
SIZE = (0.1, 0.2, 0.3)
VOLUME = 0.1 * 0.2 * 0.3
BOX = {"size": SIZE, "volume": VOLUME, "parts": 1}
BOUNDS = [[0, 0, 0], [100, 200, 300]]


def box(origin=(0, 0, 0), scale=1):
    return trimesh.creation.box(bounds=(np.array(BOUNDS) * scale + origin))


def corners(x, y, z):
    flat = [(0, 0, 0), (x, 0, 0), (x, y, 0), (0, y, 0)]
    return flat + [(a, b, z) for a, b, _ in flat]


# --- STEP

ASSEMBLY = [
    ("tank", (100, 200, 300), [(0, 0, 0), (1000, 0, 0)]),
    ("skid", (2000, 500, 50), [(0, 0, -50)]),
]
ASSEMBLY_EXPECT = {
    "size": (2, 0.5, 0.35),
    "names": {"tank", "tank_1", "skid"},
    "volume": 2 * VOLUME + 2 * 0.5 * 0.05,
}


@case("step-assembly", "supported", **ASSEMBLY_EXPECT)
def _(folder):
    return write_step(folder / "a.step", ASSEMBLY)


@case("step-uppercase-extension", "supported", **ASSEMBLY_EXPECT)
def _(folder):
    return write_step(folder / "A.STP", ASSEMBLY)


@case("step-metres", "supported", size=(1, 2, 3), names={"tank"}, volume=6)
def _(folder):
    return write_step(folder / "a.step", [("tank", (1, 2, 3), [(0, 0, 0)])], "m")


@case("step-inches", "supported", size=(0.254, 0.508, 0.762), names={"tank"})
def _(folder):
    path = write_step(folder / "a.step", [("tank", (10, 20, 30), [(0, 0, 0)])])
    inch = (
        "(CONVERSION_BASED_UNIT('INCH',#9001)LENGTH_UNIT()NAMED_UNIT(#9002));\n"
        f"#9000={UNIT_LINES['mm']};\n"
        "#9001=LENGTH_MEASURE_WITH_UNIT(LENGTH_MEASURE(25.4),#9000);\n"
        "#9002=DIMENSIONAL_EXPONENTS(1.,0.,0.,0.,0.,0.,0.)"
    )
    path.write_text(path.read_text().replace(UNIT_LINES["mm"], inch))
    return path


@case("step-encoded-name", "supported", names={"Behälter"}, size=SIZE)
def _(folder):
    r"""STEP files are ASCII: other letters are written as \X2\<UTF-16 in hex>\X0\."""
    return write_step(folder / "a.step", [(r"Beh\X2\00E4\X0\lter", BOUNDS[1], [(0, 0, 0)])])


@case("step-survey-placement", "supported", **BOX)
def _(folder):
    """A box near its own origin, placed 6000 km away by the assembly."""
    return write_step(folder / "a.step", [("tank", BOUNDS[1], [(5e8, 6e9, 0)])])


@case("step-survey-coordinates", "supported", **BOX)
def _(folder):
    """The corners themselves are that far away."""
    path = write_step(folder / "a.step", [("tank", BOUNDS[1], [(0, 0, 0)])])

    def move(match):
        x, y, z = map(float, match[1].split(","))
        return f"CARTESIAN_POINT('',({x + 5e8},{y + 6e9},{z}))"

    path.write_text(re.sub(r"CARTESIAN_POINT\('',\((.*?)\)\)", move, path.read_text()))
    return path


MIXED = {"size": (1.1, 0.2, 0.3), "names": {"near", "far"}, "volume": 2 * VOLUME}


@case("step-survey-mixed", "supported", **MIXED)
def _(folder):
    """One part drawn at its survey position, next to one drawn at 0,0 and placed there."""
    boxes = [("far", BOUNDS[1], [(0, 0, 0)]), ("near", BOUNDS[1], [(5e8 + 1000, 6e9, 0)])]
    path = write_step(folder / "a.step", boxes)
    parts = re.split(r"CARTESIAN_POINT\('',\((.*?)\)\)", path.read_text())
    # Points 0 and 1 are the origins of the assembly and of the first box. Then come the 8 corners
    # of that box and a point on each of its 6 faces.
    for index in range(len(parts) // 2):
        x, y, z = map(float, parts[2 * index + 1].split(","))
        if 2 <= index < 16:
            x, y = x + 5e8, y + 6e9
        parts[2 * index + 1] = f"CARTESIAN_POINT('',({x},{y},{z}))"
    path.write_text("".join(parts))
    return path


@case("step-truncated", "supported", error="a.step")
def _(folder):
    path = write_step(folder / "a.step", ASSEMBLY)
    path.write_bytes(path.read_bytes()[: path.stat().st_size // 2])
    return path


@case(
    "step-external-file",
    "supported",
    names={"tank"},
    size=SIZE,
    says=r"warning: a\.step refers to other files, .*secret\.step",
)
def _(folder):
    """The CAD kernel would open the other file, which anyone could name in a STEP file."""
    (folder / "elsewhere").mkdir()
    secret = write_step(folder / "elsewhere" / "secret.step", [("secret", (9, 9, 9), [(0, 0, 0)])])
    return refer_to(write_step(folder / "a.step", [("tank", BOUNDS[1], [(0, 0, 0)])]), secret)


# --- IGES


def write_iges(path, corners, unit_flag, unit_name):
    """A box as six bilinear B-spline surfaces (entity 128)."""
    head = [
        "1H,,1H;,3Hbox,7Hbox.igs,5Hbench,3H1.0,32,38,6,308,15,3Hbox,1.0,",
        f"{unit_flag},{len(unit_name)}H{unit_name},1,0.01,15H20260101.000000,1.0E-6,1000.0,,,",
        "11,0,15H20260101.000000;",
    ]
    entries, params = [], []
    for face in FACES:
        a, b, c, d = (corners[i] for i in face)
        points = ",".join(f"{float(v)}" for p in (a, b, d, c) for v in p)
        text = f"128,1,1,1,1,0,0,1,0,0,0.,0.,1.,1.,0.,0.,1.,1.,1.,1.,1.,1.,{points},0.,1.,0.,1.;"
        chunks, line = [], ""
        for token in text.replace(";", ";\0").replace(",", ",\0").split("\0")[:-1]:
            if len(line + token) > 64:
                chunks.append(line)
                line = ""
            line += token
        chunks.append(line)
        pointer = len(entries) + 1
        fields = [128, len(params) + 1, 0, 0, 0, 0, 0, 0]
        entries.append("".join(f"{v:8}" for v in fields) + "00000000")
        entries.append("".join(f"{v:8}" for v in (128, 0, 0, len(chunks), 0)) + " " * 32)
        params += [f"{chunk:64}{pointer:8}" for chunk in chunks]
    sections = {"S": ["box"], "G": head, "D": entries, "P": params}
    lines = [f"{t:72}{k}{n:7}" for k, rows in sections.items() for n, t in enumerate(rows, 1)]
    ends = "".join(f"{key}{len(rows):7}" for key, rows in sections.items())
    path.write_text("\n".join([*lines, f"{ends:72}T{1:7}"]) + "\n")
    return path


@case("iges-mm", "supported", size=SIZE)
def _(folder):
    return write_iges(folder / "a.igs", corners(100, 200, 300), 2, "MM")


@case("iges-inches", "supported", size=(0.254, 0.508, 0.762))
def _(folder):
    return write_iges(folder / "a.iges", corners(10, 20, 30), 1, "IN")


@case("iges-truncated", "supported", error="a.igs")
def _(folder):
    """Without its last faces and its end record."""
    path = write_iges(folder / "a.igs", corners(100, 200, 300), 2, "MM")
    path.write_bytes(path.read_bytes()[: path.stat().st_size * 4 // 5])
    return path


# --- meshes


@case("stl-binary", "supported", **BOX)
def _(folder):
    box().export(folder / "a.stl")
    return folder / "a.stl"


@case("stl-trailing-bytes", "supported", **BOX)
def _(folder):
    """Some programs pad the file after the last triangle."""
    (folder / "a.stl").write_bytes(box().export(file_type="stl") + bytes(10))
    return folder / "a.stl"


@case("stl-ascii-inches", "supported", "--units", "in", size=np.multiply(SIZE, 25.4), parts=1)
def _(folder):
    box().export(folder / "a.stl", file_type="stl_ascii")
    return folder / "a.stl"


@case("stl-named-solids", "supported", size=(1.1, 0.2, 0.3), names={"pump", "motor"})
def _(folder):
    pump, motor = (
        box(origin).export(file_type="stl_ascii") for origin in ((0, 0, 0), (1000, 0, 0))
    )
    text = "\n".join(
        [
            f"solid {name}\n"
            + solid.split("\n", 1)[1].rsplit("endsolid", 1)[0]
            + f"endsolid {name}"
            for name, solid in (("pump", pump), ("motor", motor))
        ]
    )
    (folder / "a.stl").write_text(text + "\n")
    return folder / "a.stl"


def obj_objects(folder, relative):
    """Two objects of quads, and a material file that was not sent along."""
    text = "mtllib lost.mtl\n"
    for index, name in enumerate(("pump", "Behälter")):
        first = -8 if relative else 8 * index + 1
        text += f"o {name}\n"
        for x, y, z in corners(100, 200, 300):
            text += f"v {x + 1000 * index} {y} {z}\n"
        text += "usemtl steel\n"
        text += "".join(f"f {' '.join(str(first + i) for i in face)}\n" for face in FACES)
    (folder / "a.obj").write_text(text, encoding="utf-8")
    return folder / "a.obj"


OBJECTS = {"size": (1.1, 0.2, 0.3), "names": {"pump", "Behälter"}, "volume": 2 * VOLUME}


@case("obj-objects-quads", "supported", **OBJECTS)
def _(folder):
    return obj_objects(folder, relative=False)


@case("obj-relative-indices", "supported", **OBJECTS)
def _(folder):
    """Negative indices count back from the latest vertex."""
    return obj_objects(folder, relative=True)


@case("obj-texture-coordinates", "supported", "--units", "m", size=(1, 1, 0), parts=1)
def _(folder):
    """A triangle with texture coordinates, but no material."""
    corners = "v 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 0 1\n"
    (folder / "a.obj").write_text(corners + "f 1/1 2/2 3/3\n")
    return folder / "a.obj"


# An L of 4 x 4 m with legs 1 m wide, listed from a corner that does not see all others.
ELL = [(4, 1), (1, 1), (1, 4), (0, 4), (0, 0), (4, 0)]


@case("obj-concave-faces", "supported", "--units", "m", size=(4, 4, 1), volume=7, area=2 * 7 + 16)
def _(folder):
    """The L, 1 m high. Cut as a fan, its top covers ground outside the outline."""
    text = "".join(f"v {x} {y} {z}\n" for z in (0, 1) for x, y in ELL)
    text += "f 1 6 5 4 3 2\nf 7 8 9 10 11 12\n"
    text += "".join(f"f {i + 1} {(i + 1) % 6 + 1} {(i + 1) % 6 + 7} {i + 7}\n" for i in range(6))
    (folder / "a.obj").write_text(text)
    return folder / "a.obj"


@case("ply-concave-face", "supported", "--units", "m", size=(4, 4, 0), area=7)
def _(folder):
    points = "".join(f"{x} {y} 0\n" for x, y in ELL)
    (folder / "a.ply").write_text(
        "ply\nformat ascii 1.0\nelement vertex 6\nproperty float x\nproperty float y\n"
        "property float z\nelement face 1\nproperty list uchar int vertex_indices\nend_header\n"
        f"{points}6 0 1 2 3 4 5\n"
    )
    return folder / "a.ply"


@case("ply-binary-mixed-faces", "backlog", "--units", "m", size=(2, 1, 0), area=1.5)
def _(folder):
    """A square and a triangle, as modelling programs write them."""
    points = np.array([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (2, 0, 0)], "<f4").tobytes()
    faces = [(0, 1, 2, 3), (1, 4, 2)]
    head = (
        "ply\nformat binary_little_endian 1.0\nelement vertex 5\nproperty float x\n"
        "property float y\nproperty float z\nelement face 2\n"
        "property list uchar int vertex_indices\nend_header\n"
    )
    body = b"".join(bytes([len(f)]) + np.array(f, "<i4").tobytes() for f in faces)
    (folder / "a.ply").write_bytes(head.encode() + points + body)
    return folder / "a.ply"


@case(
    "obj-damaged-texture",
    "supported",
    "--units",
    "m",
    size=(1, 1, 0),
    says="note: a.obj: left out a damaged texture",
)
def _(folder):
    noise = np.random.default_rng(0).integers(0, 255, (99, 99, 3), dtype=np.uint8)
    Image.fromarray(noise).save(folder / "a.png")
    (folder / "a.png").write_bytes((folder / "a.png").read_bytes()[:9000])
    (folder / "a.mtl").write_text("newmtl m\nmap_Kd a.png\n")
    corners = "v 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 0 1\n"
    (folder / "a.obj").write_text(f"mtllib a.mtl\n{corners}usemtl m\nf 1/1 2/2 3/3\n")
    return folder / "a.obj"


@case("obj-survey-coordinates", "supported", "--units", "m", **BOX)
def _(folder):
    box((500_000, 6_000_000, 0), 0.001).export(folder / "a.obj", digits=6)
    return folder / "a.obj"


@case("ply-binary", "supported", **BOX)
def _(folder):
    box().export(folder / "a.ply")
    return folder / "a.ply"


@case("ply-survey-coordinates", "supported", "--units", "m", **BOX)
def _(folder):
    """Double precision coordinates, as point cloud and survey software writes them."""
    mesh = box((500_000, 6_000_000, 0), 0.001)
    rows = [" ".join(f"{v:.6f}" for v in p) for p in mesh.vertices]
    rows += [f"3 {a} {b} {c}" for a, b, c in mesh.faces]
    head = (
        f"ply\nformat ascii 1.0\nelement vertex {len(mesh.vertices)}\nproperty double x\n"
        f"property double y\nproperty double z\nelement face {len(mesh.faces)}\n"
        "property list uchar int vertex_indices\nend_header\n"
    )
    (folder / "a.ply").write_text(head + "\n".join(rows) + "\n")
    return folder / "a.ply"


def gltf_scene():
    """Y-up metres: 1.1 wide, 0.3 up, 0.2 deep."""
    scene = trimesh.Scene()
    for name, x in (("pump", 0), ("motor", 1)):
        mesh = trimesh.creation.box(bounds=[[0, 0, 0], [0.1, 0.3, 0.2]])
        move = trimesh.transformations.translation_matrix([x, 0, 0])
        scene.add_geometry(mesh, node_name=name, geom_name=name, transform=move)
    return scene


GLTF_EXPECT = {"size": (1.1, 0.2, 0.3), "names": {"pump", "motor"}, "volume": 2 * VOLUME}


@case("glb-nodes", "supported", **GLTF_EXPECT)
def _(folder):
    (folder / "a.glb").write_bytes(gltf_scene().export(file_type="glb"))
    return folder / "a.glb"


@case("gltf-separate-buffers", "supported", **GLTF_EXPECT)
def _(folder):
    for name, data in gltf_scene().export(file_type="gltf").items():
        (folder / name).write_bytes(data)
    return folder / "model.gltf"


def edit_gltf(folder, change):
    """The usual glTF, after change(its JSON, its other files)."""
    files = gltf_scene().export(file_type="gltf")
    tree = json.loads(files.pop("model.gltf"))
    change(tree, files)
    for name, data in files.items():
        (folder / name).write_bytes(data)
    (folder / "a.gltf").write_text(json.dumps(tree))
    return folder / "a.gltf"


@case("gltf-spaces-in-file-names", "supported", **GLTF_EXPECT)
def _(folder):
    """The names are addresses, so a space is written as %20."""

    def rename(tree, files):
        for index, buffer in enumerate(tree["buffers"]):
            files[f"my model {index}.bin"] = files.pop(buffer["uri"])
            buffer["uri"] = f"my%20model%20{index}.bin"

    return edit_gltf(folder, rename)


@case("gltf-file-outside-folder", "supported", error="a.gltf.*not found in its folder")
def _(folder):
    def move(tree, files):
        (folder / "secret.bin").write_bytes(files.pop(tree["buffers"][0]["uri"]))
        tree["buffers"][0]["uri"] = "../secret.bin"

    (folder / "in").mkdir()
    return edit_gltf(folder / "in", move)


@case("gltf-compressed", "supported", error="a.gltf.*KHR_draco_mesh_compression")
def _(folder):
    """Its corners are in a form that trimesh reads as zeros."""

    def compress(tree, files):
        name = "KHR_draco_mesh_compression"
        tree["extensionsUsed"] = tree["extensionsRequired"] = [name]
        for accessor in tree["accessors"]:
            accessor.pop("bufferView")
        for mesh in tree["meshes"]:
            for piece in mesh["primitives"]:
                piece["extensions"] = {name: {"bufferView": 0, "attributes": {"POSITION": 0}}}

    return edit_gltf(folder, compress)


@case("gltf-normalized-corners", "supported", error="a.gltf.*normalized")
def _(folder):
    """What glTF optimisers write: 16-bit corners, where 32767 stands for 1."""

    def quantize(tree, files):
        points = np.array([[0, 0, 0, 0], [32767, 0, 0, 0], [0, 32767, 0, 0]], "<i2")
        files["points.bin"] = points.tobytes()
        tree["extensionsUsed"] = tree["extensionsRequired"] = ["KHR_mesh_quantization"]
        tree["buffers"] = [{"uri": "points.bin", "byteLength": 24}]
        tree["bufferViews"] = [{"buffer": 0, "byteLength": 24, "byteStride": 8}]
        accessor = {"bufferView": 0, "componentType": 5122, "count": 3, "type": "VEC3"}
        tree["accessors"] = [{**accessor, "normalized": True}]
        for mesh in tree["meshes"]:
            mesh["primitives"] = [{"attributes": {"POSITION": 0}}]

    return edit_gltf(folder, quantize)


def write_3mf(path, unit, scale):
    mesh = box(scale=scale)
    points = "".join('<vertex x="{}" y="{}" z="{}"/>'.format(*p) for p in mesh.vertices)
    faces = "".join('<triangle v1="{}" v2="{}" v3="{}"/>'.format(*f) for f in mesh.faces)
    solid = f"<mesh><vertices>{points}</vertices><triangles>{faces}</triangles></mesh>"
    model = (
        f'<?xml version="1.0" encoding="UTF-8"?><model unit="{unit}" xml:lang="en-US" '
        'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources>'
        f'<object id="1" name="pump" type="model">{solid}</object>'
        f'<object id="2" name="motor" type="model">{solid}</object></resources><build>'
        f'<item objectid="1"/><item objectid="2" transform="1 0 0 0 1 0 0 0 1 {1000 * scale} 0 0"/>'
        "</build></model>"
    )
    types = (
        '<?xml version="1.0" encoding="UTF-8"?><Types '
        'xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="model" '
        'ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>'
    )
    links = (
        '<?xml version="1.0" encoding="UTF-8"?><Relationships '
        'xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship '
        'Target="/3D/3dmodel.model" Id="rel0" '
        'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>'
    )
    with zipfile.ZipFile(path, "w") as package:
        package.writestr("[Content_Types].xml", types)
        package.writestr("_rels/.rels", links)
        package.writestr("3D/3dmodel.model", model)
    return path


@case("3mf-millimetres", "supported", **GLTF_EXPECT)
def _(folder):
    return write_3mf(folder / "a.3mf", "millimeter", 1)


@case("3mf-inches", "supported", **GLTF_EXPECT)
def _(folder):
    return write_3mf(folder / "a.3mf", "inch", 1 / 25.4)


# --- DXF: flat outlines, extruded


def rect(x, y, w, h):
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]


def dxf(name, status, *args, version="R2010", units=4, save=None, **expect):
    """Register a function that draws in a blank drawing (in mm unless units says otherwise)."""

    def register(draw):
        def make(folder):
            doc = ezdxf.new(version, units=units)
            draw(doc, doc.modelspace())
            doc.saveas(folder / "a.dxf", **(save or {}))
            return folder / "a.dxf"

        CASES.append(Case(name, status, make, args, expect))
        return draw

    return register


@dxf(
    "dxf-plate-with-hole",
    "supported",
    size=(0.1, 0.2, 1),
    names={"PLATE_1"},
    volume=0.1 * 0.2 - math.pi * 0.02**2,
)
def _(doc, space):
    space.add_lwpolyline(rect(0, 0, 100, 200), close=True, dxfattribs={"layer": "PLATE"})
    space.add_circle((50, 100), 20, dxfattribs={"layer": "PLATE"})


SLOT = {"size": (0.14, 0.04, 0.01), "volume": (0.1 * 0.04 + math.pi * 0.02**2) * 0.01, "parts": 1}


@dxf("dxf-slot-polyline", "supported", "--height", "10", **SLOT)
def _(doc, space):
    points = [(0, 0, 0), (100, 0, 1), (100, 40, 0), (0, 40, 1)]
    space.add_lwpolyline(points, format="xyb", close=True)


@dxf("dxf-slot-lines-and-arcs", "supported", "--height", "10", **SLOT)
def _(doc, space):
    """The same slot as loose pieces, in no particular order or direction."""
    space.add_line((0, 0), (100, 0))
    space.add_arc((0, 20), 20, 90, 270)
    space.add_line((0, 40), (100, 40))
    space.add_arc((100, 20), 20, 270, 90)


@dxf("dxf-survey-loose-lines", "supported", "--height", "10", **SLOT)
def _(doc, space):
    x, y = 5e8, 6e9
    space.add_line((x, y), (x + 100, y))
    space.add_arc((x, y + 20), 20, 90, 270)
    space.add_line((x, y + 40), (x + 100, y + 40))
    space.add_arc((x + 100, y + 20), 20, 270, 90)


@dxf("dxf-invisible", "supported", "--height", "300", says="1 invisible", **BOX)
def _(doc, space):
    """A dynamic block keeps the variants that are not chosen as invisible entities."""
    block = doc.blocks.new("B")
    block.add_lwpolyline(rect(0, 0, 100, 200), close=True)
    block.add_lwpolyline(rect(0, 0, 900, 200), close=True, dxfattribs={"invisible": 1})
    space.add_blockref("B", (0, 0))


@dxf("dxf-external-reference", "supported", "--height", "300", says="1 INSERT", **BOX)
def _(doc, space):
    """The other drawing is not read, but the user must hear that it is missing."""
    space.add_lwpolyline(rect(0, 0, 100, 200), close=True)
    doc.add_xref_def("other.dxf", "OTHER")
    space.add_blockref("OTHER", (0, 0))


@dxf("dxf-missing-block", "supported", "--height", "300", says="1 INSERT", **BOX)
def _(doc, space):
    space.add_lwpolyline(rect(0, 0, 100, 200), close=True)
    space.add_blockref("LOST", (0, 0))


@dxf("dxf-loose-lines-near-misses", "supported", "--height", "300", **BOX)
def _(doc, space):
    """Ends that miss each other by 0.01 mm, as drawn without snapping."""
    space.add_line((0, 0), (100, 0))
    space.add_line((100, 0.01), (100, 200))
    space.add_line((0, 200), (99.99, 200))
    space.add_line((0, 200), (0, 0.01))


@dxf("dxf-circle", "supported", size=(0.2, 0.2, 1), volume=math.pi * 0.1**2, names={"TANK_1"})
def _(doc, space):
    space.add_circle((500, 500), 100, dxfattribs={"layer": "TANK"})


@dxf(
    "dxf-blocks-mirrored-scaled",
    "supported",
    size=(1.1, 0.4, 0.6),
    names={"PUMP_1", "FLIP_1"},
    volume=8 * VOLUME + VOLUME,
)
def _(doc, space):
    """One insert twice the size at x 900 to 1100, one mirrored at x 0 to 100."""
    block = doc.blocks.new("B")
    block.add_lwpolyline(rect(0, 0, 100, 200), close=True, dxfattribs={"thickness": 300})
    double = {"xscale": 2, "yscale": 2, "zscale": 2, "layer": "PUMP"}
    space.add_blockref("B", (900, 0), dxfattribs=double)
    space.add_blockref("B", (100, 0), dxfattribs={"xscale": -1, "layer": "FLIP"})


@dxf("dxf-survey-coordinates", "supported", "--height", "0.3", units=6, **BOX)
def _(doc, space):
    space.add_lwpolyline(rect(500_000, 6_000_000, 0.1, 0.2), close=True)


@dxf("dxf-binary", "supported", "--height", "300", save={"fmt": "bin"}, **BOX)
def _(doc, space):
    space.add_lwpolyline(rect(0, 0, 100, 200), close=True)


@case("dxf-binary-truncated", "supported", error="could not read broken")
def _(folder):
    doc = ezdxf.new(units=4)
    for x in range(200):
        doc.modelspace().add_circle((x * 10, 0), 4)
    doc.saveas(folder / "broken.dxf", fmt="bin")
    data = (folder / "broken.dxf").read_bytes()
    (folder / "broken.dxf").write_bytes(data[: len(data) * 4 // 5])
    return folder / "broken.dxf"


@dxf("dxf-old-code-page", "supported", version="R2000", names={"BEHÄLTER_1"})
def _(doc, space):
    space.add_circle((0, 0), 100, dxfattribs={"layer": "BEHÄLTER"})


@dxf("dxf-no-units", "supported", units=0, error="--units")
def _(doc, space):
    space.add_circle((0, 0), 100)


@dxf(
    "dxf-wrong-header-units",
    "supported",
    "--units",
    "in",
    "--height",
    "10",
    size=(2.54, 0.254, 0.254),
)
def _(doc, space):
    """The header says mm, but the plan was drawn in inches."""
    space.add_lwpolyline(rect(0, 0, 100, 10), close=True)


@dxf("dxf-decimetres", "supported", "--height", "3", units=14, **BOX)
def _(doc, space):
    space.add_lwpolyline(rect(0, 0, 1, 2), close=True)


@dxf("dxf-us-survey-feet", "supported", "--height", "3937", units=21, size=(1200, 2400, 1200))
def _(doc, space):
    """The US survey foot is 1200/3937 m, 2 mm longer than the usual foot per kilometre."""
    space.add_lwpolyline(rect(0, 0, 3937, 7874), close=True)


def tags(*pairs):
    return "".join(f"{code}\n{value}\n" for code, value in pairs)


@case("dxf-minimal-r12", "supported", "--units", "mm", "--height", "300", **BOX)
def _(folder):
    """What a hand-written exporter produces: entities only, no header, tables or handles."""
    vertices = [
        t for x, y in rect(0, 0, 100, 200) for t in ((0, "VERTEX"), (8, "0"), (10, x), (20, y))
    ]
    text = tags(
        (0, "SECTION"), (2, "ENTITIES"), (0, "POLYLINE"), (8, "0"), (66, 1), (70, 1), *vertices,
        (0, "SEQEND"), (0, "ENDSEC"), (0, "EOF"),
    )  # fmt: skip
    (folder / "a.dxf").write_text(text)
    return folder / "a.dxf"


@case("dxf-minimal-lwpolyline", "supported", "--units", "mm", "--height", "300", **BOX)
def _(folder):
    """The same with LWPOLYLINE, without the subclass markers (group code 100) it should have."""
    points = [t for x, y in rect(0, 0, 100, 200) for t in ((10, x), (20, y))]
    text = tags(
        (0, "SECTION"), (2, "ENTITIES"), (0, "LWPOLYLINE"), (8, "0"), (90, 4), (70, 1), *points,
        (0, "ENDSEC"), (0, "EOF"),
    )  # fmt: skip
    (folder / "a.dxf").write_text(text)
    return folder / "a.dxf"


@case("dxf-lwpolyline-no-version", "supported", "--units", "mm", "--height", "300", **BOX)
def _(folder):
    """With the subclass markers, but without the header that says which version it is."""
    points = [t for x, y in rect(0, 0, 100, 200) for t in ((10, x), (20, y))]
    text = tags(
        (0, "SECTION"), (2, "ENTITIES"), (0, "LWPOLYLINE"), (100, "AcDbEntity"), (8, "0"),
        (100, "AcDbPolyline"), (90, 4), (70, 1), *points, (0, "ENDSEC"), (0, "EOF"),
    )  # fmt: skip
    (folder / "a.dxf").write_text(text)
    return folder / "a.dxf"


# --- DXF: 3D content


def cube():
    """The usual box, as an ezdxf mesh."""
    return forms.cube(center=False).scale(100, 200, 300)


@dxf("dxf-3dface", "supported", **BOX)
def _(doc, space):
    for face in cube().faces_as_vertices():
        space.add_3dface(list(face))


@dxf("dxf-3dface-with-edges", "supported", says="8 LINE", **BOX)
def _(doc, space):
    """The edges are drawn as lines too. The rectangles they form are not outlines to extrude."""
    for face in cube().faces_as_vertices():
        space.add_3dface(list(face))
    points = corners(100, 200, 300)
    for i in range(4):
        for a, b in ((i, (i + 1) % 4), (i + 4, (i + 1) % 4 + 4), (i, i + 4)):
            space.add_line(points[a], points[b])


@dxf("dxf-mesh", "supported", **BOX)
def _(doc, space):
    cube().render_mesh(space)


@dxf("dxf-polyface", "supported", **BOX)
def _(doc, space):
    cube().render_polyface(space)


@dxf("dxf-3dsolid", "supported", **BOX)
def _(doc, space):
    acis.export_dxf(space.add_3dsolid(), [acis.body_from_mesh(cube())])


@dxf("dxf-3dsolid-block-mirrored", "supported", size=(0.2, 0.2, 0.3), volume=2 * VOLUME, parts=1)
def _(doc, space):
    acis.export_dxf(doc.blocks.new("B").add_3dsolid(), [acis.body_from_mesh(cube())])
    space.add_blockref("B", (1000, 0), dxfattribs={"xscale": -2})


@dxf("dxf-mesh-survey-coordinates", "supported", units=6, **BOX)
def _(doc, space):
    cube().scale_uniform(0.001).translate(500_000, 6_000_000, 0).render_mesh(space)


# --- DXF: floor plans


def add_room(space):
    """4 x 3 m with 100 mm walls and a 900 mm opening in the bottom one."""
    pieces = [
        [(1000, 0), (0, 0), (0, 3000), (4000, 3000), (4000, 0), (1900, 0)],
        [(1000, 100), (100, 100), (100, 2900), (3900, 2900), (3900, 100), (1900, 100)],
        [(1000, 0), (1000, 100)],
        [(1900, 0), (1900, 100)],
    ]
    for points in pieces:
        for start, end in pairwise(points):
            space.add_line(start, end, dxfattribs={"layer": "A-WALL"})


RING = 4 * 3 - 3.8 * 2.8  # floor area of the walls in m2, the opening included
OPENING = 0.9 * 0.1


@dxf(
    "walls-room-with-opening",
    "supported",
    "--walls",
    size=(4, 3, 2.4),
    names={"A-WALL_1"},
    sections={1.0: RING - OPENING},
)
def _(doc, space):
    add_room(space)


@dxf(
    "walls-door-with-header",
    "backlog",
    "--walls",
    size=(4, 3, 2.4),
    sections={1.0: RING - OPENING, 2.35: RING},
)
def _(doc, space):
    """A drawn door (leaf and swing) is not open up to the ceiling: there is wall above it."""
    add_room(space)
    space.add_line((1000, 0), (1000, -900), dxfattribs={"layer": "A-DOOR"})
    space.add_arc((1000, 0), 900, 270, 0, dxfattribs={"layer": "A-DOOR"})


@dxf(
    "walls-curved",
    "supported",
    "--walls",
    size=(3.1, 3.1, 2.4),
    volume=math.pi / 4 * (3.1**2 - 3**2) * 2.4,
)
def _(doc, space):
    """A quarter circle between two concentric arcs, closed at its ends."""
    for radius in (3000, 3100):
        space.add_arc((0, 0), radius, 0, 90, dxfattribs={"layer": "A-WALL"})
    space.add_line((3000, 0), (3100, 0), dxfattribs={"layer": "A-WALL"})
    space.add_line((0, 3000), (0, 3100), dxfattribs={"layer": "A-WALL"})


@dxf("walls-curved-survey", "supported", "--walls", size=(3.1, 3.1, 2.4))
def _(doc, space):
    for radius in (3000, 3100):
        space.add_arc((5e8, 6e9), radius, 0, 90)


@dxf("walls-wide-polyline", "supported", "--walls", size=(4, 0.1, 2.4), volume=4 * 0.1 * 2.4)
def _(doc, space):
    """One polyline as wide as the wall."""
    space.add_lwpolyline([(0, 0), (4000, 0)], dxfattribs={"layer": "A-WALL", "const_width": 100})


# --- specs, paths and damaged files


@case("spec", "supported", size=(1.0, 0.1, 0.55), names={"base", "riser"})
def _(folder):
    parts = [
        {"name": "base", "type": "box", "center": [0, 0, 25], "size": [1000, 100, 50]},
        {"name": "riser", "type": "pipe", "points": [[0, 0, 50], [0, 0, 550]], "radius": 40},
    ]
    (folder / "a.spec.json").write_text(json.dumps({"units": "mm", "parts": parts}))
    return folder / "a.spec.json"


def write_box(path):
    if path.suffix == ".step":
        write_step(path, [("tank", BOUNDS[1], [(0, 0, 0)])])
    elif path.suffix == ".dxf":
        doc = ezdxf.new(units=4)
        outline = rect(0, 0, 100, 200)
        doc.modelspace().add_lwpolyline(outline, close=True, dxfattribs={"thickness": 300})
        doc.saveas(path)
    else:
        box().export(path)


def path_case(name, status, filename):
    @case(name, status, **BOX)
    def _(folder):
        (folder / "Entwürfe").mkdir()
        write_box(folder / "Entwürfe" / filename)
        return folder / "Entwürfe" / filename


for suffix in ("stl", "obj", "step", "dxf"):
    path_case(f"path-accented-{suffix}", "supported", f"Anlage #1 plän.{suffix}")

# Windows cannot print these names when output goes to a pipe or file.
path_case("path-chinese-stl", "supported", "图纸.stl")
path_case("path-chinese-step", "supported", "图纸.step")


@case("bad-type", "supported", error="unsupported file type: .sldprt")
def _(folder):
    (folder / "a.sldprt").write_bytes(b"\xd0\xcf\x11\xe0")
    return folder / "a.sldprt"


def bytes_case(name, status, filename, data, error):
    @case(name, status, error=error)
    def _(folder):
        (folder / filename).write_bytes(data)
        return folder / filename


UNREADABLE = "(could not read|empty).*broken|broken.*(empty|no surfaces|found nothing)"
for suffix in ("step", "stl", "obj", "ply", "glb", "dxf"):
    bytes_case(f"bad-empty-{suffix}", "supported", f"broken.{suffix}", b"", UNREADABLE)

# A download that was cut short must not pass as a smaller model.
for suffix in ("stl", "ply", "glb"):
    ball = trimesh.creation.icosphere(subdivisions=3).export(file_type=suffix)
    cut = ball[: len(ball) * 2 // 3]
    bytes_case(f"bad-truncated-{suffix}", "supported", f"broken.{suffix}", cut, UNREADABLE)

ball = trimesh.creation.icosphere(subdivisions=3)
cut = ball.export(file_type="ply", encoding="ascii")
bytes_case(
    "bad-truncated-ascii-ply", "supported", "broken.ply", cut[: len(cut) * 4 // 5], UNREADABLE
)
solid = ball.export(file_type="stl_ascii").encode()  # two of them, the second cut in half
cut = solid + solid[: len(solid) // 2]
bytes_case("bad-truncated-ascii-stl", "supported", "broken.stl", cut, UNREADABLE)


@case("bad-truncated-dxf", "supported", error="broken")
def _(folder):
    doc = ezdxf.new(units=4)
    for x in range(200):
        doc.modelspace().add_circle((x * 10, 0), 4)
    doc.saveas(folder / "broken.dxf")
    data = (folder / "broken.dxf").read_bytes()
    middle = (data.index(b"\nCIRCLE") + data.rindex(b"\nCIRCLE")) // 2
    (folder / "broken.dxf").write_bytes(data[:middle])
    return folder / "broken.dxf"
