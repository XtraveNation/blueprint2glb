"""The scene spec: the editable JSON that sits between a drawing and the 3D model.

{
  "units": "mm" | "cm" | "dm" | "m" | "mil" | "in" | "ft" | "yd" | "us-ft",
  "parts": [
    {"name": "tank1", "type": "cylinder", "center": [x, y, z], "radius": r, "height": h,
     "axis": "z", "color": "#888888"},
    {"name": "skid", "type": "box", "center": [x, y, z], "size": [dx, dy, dz]},
    {"name": "wall", "type": "extrude", "profile": [[x, y], ...], "holes": [[[x, y], ...]],
     "base": z, "height": h},
    {"name": "roof", "type": "mesh", "vertices": [[x, y, z], ...], "faces": [[0, 1, 2], ...]},
    {"name": "line1", "type": "pipe", "points": [[x, y, z], ...], "radius": r}
  ]
}

Spec coordinates are Z-up, as on a drawing. build_scene() returns a glTF scene: metres, Y-up.
"""

from itertools import pairwise

import numpy as np
import trimesh
from shapely.geometry import Polygon

UNITS = {
    "mm": 0.001,
    "cm": 0.01,
    "dm": 0.1,
    "m": 1.0,
    "mil": 0.0000254,  # a thousandth of an inch
    "in": 0.0254,
    "ft": 0.3048,
    "yd": 0.9144,
    "us-ft": 1200 / 3937,  # the survey foot of US site plans
}
Z_UP_TO_Y_UP = trimesh.transformations.rotation_matrix(-np.pi / 2, [1, 0, 0])


class SpecError(ValueError):
    """The spec is malformed. The message names the part and the problem."""


def _positive(value, what):
    try:
        ok = isinstance(value, (int, float)) and 0 < float(value) < np.inf
    except OverflowError:
        ok = False
    if not ok:
        raise SpecError(f"{what} must be a positive number, got {value!r}")
    return float(value)


def _points(value, width, minimum, what):
    try:
        array = np.asarray(value, dtype=float)
    except (TypeError, ValueError, OverflowError):
        raise SpecError(f"{what} must be a list of {width}-number points") from None
    if array.ndim != 2 or array.shape[1] != width or len(array) < minimum:
        raise SpecError(f"{what} needs at least {minimum} points of {width} numbers")
    if not np.isfinite(array).all():
        raise SpecError(f"{what} has a non-finite number")
    return array


def _vector(value, what):
    return _points([value], 3, 1, what)[0]


def _box(part, label):
    size = [_positive(v, f"{label} size") for v in _vector(part.get("size"), f"{label} size")]
    mesh = trimesh.creation.box(extents=size)
    mesh.apply_translation(_vector(part.get("center"), f"{label} center"))
    return mesh


def _cylinder(part, label):
    mesh = trimesh.creation.cylinder(
        radius=_positive(part.get("radius"), f"{label} radius"),
        height=_positive(part.get("height"), f"{label} height"),
        sections=48,
    )
    axis = part.get("axis", "z")
    if axis not in ("x", "y", "z"):
        raise SpecError(f"{label} axis must be x, y or z, got {axis!r}")
    if axis != "z":
        turn = [0, 1, 0] if axis == "x" else [1, 0, 0]
        mesh.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, turn))
    mesh.apply_translation(_vector(part.get("center"), f"{label} center"))
    return mesh


def _extrude(part, label):
    outline = _points(part.get("profile"), 2, 3, f"{label} profile")
    rings = part.get("holes", [])
    if not isinstance(rings, list):
        raise SpecError(f"{label} holes must be a list of outlines")
    holes = [_points(h, 2, 3, f"{label} hole") for h in rings]
    polygon = Polygon(outline, holes)
    if not polygon.is_valid or polygon.area <= 0:
        raise SpecError(f"{label} profile is self-intersecting or has no area")
    mesh = trimesh.creation.extrude_polygon(
        polygon, _positive(part.get("height"), f"{label} height")
    )
    base = part.get("base", 0.0)
    mesh.apply_translation(_vector([0, 0, base], f"{label} base"))
    return mesh


def _pipe(part, label):
    points = _points(part.get("points"), 3, 2, f"{label} points")
    radius = _positive(part.get("radius"), f"{label} radius")
    pieces = [
        trimesh.creation.cylinder(radius=radius, segment=[a, b], sections=24)
        for a, b in pairwise(points)
        if np.linalg.norm(b - a) > 0
    ]
    if not pieces:
        raise SpecError(f"{label} points are all the same")
    for joint in points[1:-1]:
        ball = trimesh.creation.icosphere(subdivisions=2, radius=radius)
        ball.apply_translation(joint)
        pieces.append(ball)
    return trimesh.util.concatenate(pieces)


def _mesh(part, label):
    vertices = _points(part.get("vertices"), 3, 3, f"{label} vertices")
    faces = _points(part.get("faces"), 3, 1, f"{label} faces")
    if (faces != np.round(faces)).any() or faces.min() < 0 or faces.max() >= len(vertices):
        raise SpecError(f"{label} faces must hold positions in its vertices list, counted from 0")
    mesh = trimesh.Trimesh(vertices, faces.astype(int), process=True)
    trimesh.repair.fix_normals(mesh, multibody=True)
    return mesh


BUILDERS = {"box": _box, "cylinder": _cylinder, "extrude": _extrude, "pipe": _pipe, "mesh": _mesh}


def to_linear(srgb):
    """Convert 0-255 sRGB channels to linear, which is what glTF's colours hold."""
    c = np.asarray(srgb) / 255
    return np.round(255 * np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4))


def _rgba(color, label):
    text = str(color).lstrip("#")
    try:
        if len(text) != 6:
            raise ValueError
        return [int(to_linear(int(text[i : i + 2], 16))) for i in (0, 2, 4)] + [255]
    except ValueError:
        raise SpecError(f"{label} color must look like #rrggbb, got {color!r}") from None


def build_scene(spec: dict) -> trimesh.Scene:
    """Build one named mesh node per part."""
    if not isinstance(spec, dict) or not isinstance(spec.get("parts"), list) or not spec["parts"]:
        raise SpecError("spec needs a non-empty 'parts' list")
    units = spec.get("units", "m")
    if not isinstance(units, str) or units not in UNITS:
        raise SpecError(f"units must be one of {', '.join(UNITS)}, got {units!r}")
    scale = np.diag([UNITS[units]] * 3 + [1.0])

    scene = trimesh.Scene(base_frame="blueprint2glb_root")
    seen = set()
    for index, part in enumerate(spec["parts"]):
        if not isinstance(part, dict):
            raise SpecError(f"part {index} must be an object")
        name = part.get("name")
        if not isinstance(name, str) or not name:
            raise SpecError(f"part {index} needs a name")
        if name in seen:
            raise SpecError(f"part name {name!r} is used twice")
        seen.add(name)
        label = f"part {name!r}"
        kind = part.get("type")
        builder = BUILDERS.get(kind) if isinstance(kind, str) else None
        if builder is None:
            raise SpecError(f"{label} type must be one of {', '.join(BUILDERS)}")
        mesh = builder(part, label)
        mesh.apply_transform(Z_UP_TO_Y_UP @ scale)
        mesh.visual = trimesh.visual.TextureVisuals(
            material=trimesh.visual.material.PBRMaterial(
                name=name,
                baseColorFactor=_rgba(part.get("color", "#9aa4ae"), label),
                metallicFactor=0.2,
                roughnessFactor=0.7,
                doubleSided=kind == "mesh",  # it may be open, and seen from behind
            )
        )
        scene.add_geometry(mesh, node_name=name, geom_name=name)
    return scene
