"""Load STEP, IGES, 3MF, STL, OBJ, PLY and glTF files as a scene in metres, Y-up.

Units and up axis, by format:
- STEP and IGES state their own units. They are Z-up.
- 3MF states its own units, which units overrides. It is Z-up.
- STL, OBJ and PLY state neither. They are read as Z-up millimetres unless units is given.
- GLB and glTF are Y-up metres by definition; units only corrects a file that breaks that rule.

Files come from others, so nothing outside the folder of the input is ever read.
"""

import io
import json
import re
import sys
from pathlib import Path, PureWindowsPath
from urllib.parse import unquote

import cascadio
import mapbox_earcut
import numpy as np
import trimesh
from PIL import Image

from ..export import FAR
from ..spec import UNITS, Z_UP_TO_Y_UP, to_linear

# Tessellation of curved STEP faces: 0.5 mm deviation, 0.25 rad per facet.
STEP_TOLERANCE = {"tol_linear": 0.5, "tol_angular": 0.25}
# 3D points only: 2D ones are positions on a surface.
STEP_POINT = re.compile(
    rb"(CARTESIAN_POINT\s*\(\s*'(?:[^']|'')*'\s*,\s*\()([^(),]+,[^(),]+,[^(),]+)(\)\s*\))"
)
UNITS_3MF = {
    "micron": 1e-6,
    "millimeter": 0.001,
    "centimeter": 0.01,
    "meter": 1.0,
    "inch": 0.0254,
    "foot": 0.3048,
}
# glTF extensions that hold geometry which trimesh leaves out or fills with zeros.
UNREAD_EXTENSIONS = {
    "KHR_draco_mesh_compression",
    "KHR_meshopt_compression",
    "EXT_meshopt_compression",
    "EXT_mesh_gpu_instancing",
}
TEXTURES = (
    "image",
    "baseColorTexture",
    "metallicRoughnessTexture",
    "normalTexture",
    "occlusionTexture",
    "emissiveTexture",
)

# Pillow passes these two on to Ghostscript and Windows: too risky for files from others.
Image.init()
Image.ID[:] = [kind for kind in Image.ID if kind not in {"EPS", "WMF"}]


class _Neighbours(trimesh.resolvers.FilePathResolver):
    """Finds the files that a model refers to, such as textures, but only in its own folder.

    trimesh checks this too, but only after asking the system about the path. On Windows that can
    already contact another computer.
    """

    def __init__(self, source):
        super().__init__(source)
        self.told = set()

    def get(self, name):
        # The path as written, as a glTF address, and the bare name for a path from another computer.
        for text in (name, unquote(name), PureWindowsPath(name).name):
            path = PureWindowsPath(text.strip())  # understands both kinds of slash
            if path.anchor or ".." in path.parts:
                continue
            try:
                found = self.absolute(path.as_posix())  # refuses links that lead out of the folder
            except ValueError:
                continue
            if found.is_file():
                return found.read_bytes()
        if name not in self.told:
            self.told.add(name)
            print(
                f"note: {self.file_name} refers to {name}, not found in its folder", file=sys.stderr
            )
        raise FileNotFoundError(f"{name} was not found in its folder")


def load_mesh(path: Path, units: str | None = None) -> trimesh.Scene:
    """Read a mesh or STEP file. Part names come from the file where it has them."""
    suffix = path.suffix.lower()
    if units is not None and units not in UNITS:
        raise ValueError(f"units must be one of {', '.join(UNITS)}, got {units!r}")
    if suffix in {".step", ".stp"}:
        if units:
            raise ValueError("a STEP file states its own units; convert it without --units")
        # cascadio scales to metres but leaves the model Z-up.
        loaded, transform = _load_step(path), Z_UP_TO_Y_UP
    elif suffix in {".igs", ".iges"}:
        if units:
            raise ValueError("an IGES file states its own units; convert it without --units")
        # cascadio converts to millimetres and leaves the model Z-up.
        loaded, transform = _load_iges(path), Z_UP_TO_Y_UP @ _scale("mm")
    elif suffix == ".3mf":
        loaded = _load(path)
        transform = Z_UP_TO_Y_UP @ (_scale(units) if units else _scale_3mf(loaded))
    else:
        if suffix == ".obj":
            loaded = _load_obj(path)
        elif suffix == ".stl":
            loaded = _load_stl(path)
        else:
            if suffix in {".glb", ".gltf"}:
                _check_gltf(path)
            loaded = _load_ply(path) if suffix == ".ply" else _load(path)
        if suffix in {".glb", ".gltf"}:
            transform = _scale(units or "m")
        else:
            transform = Z_UP_TO_Y_UP @ _scale(units or "mm")
    return _named_scene(loaded, transform, path)


def _scale(units):
    return np.diag([UNITS[units]] * 3 + [1.0])


def _load(path, data=None, **options):
    """Read a file, or data in its place."""
    source = path if data is None else io.BytesIO(data)
    try:
        return trimesh.load_scene(source, resolver=_Neighbours(path), **options)
    except Exception as error:  # trimesh raises whatever its parsers hit on a damaged file
        raise ValueError(f"could not read {path}: {error}") from error


def _load_step(path):
    data = path.read_bytes()
    others = re.findall(rb"DOCUMENT_FILE\s*\(\s*'([^']*\.ste?p)'", data, re.IGNORECASE)
    if others:
        names = ", ".join(sorted({name.decode("ascii", "replace") for name in others}))
        print(
            f"warning: {path.name} refers to other files, which are not read: {names}. Parts in "
            "them are missing; export the assembly as one file",
            file=sys.stderr,
        )
    # The CAD kernel would open these files, wherever they are.
    data = re.sub(rb"DOCUMENT_FILE", b"IGNORED_FILE", data, flags=re.IGNORECASE)
    loaded = _tessellate(path, data)
    if any(_reach(mesh) > FAR for mesh in loaded.geometry.values()):
        _restore_far_parts(path, data, loaded)
    return loaded


def _tessellate(path, data):
    # Passed as bytes because cascadio cannot open non-ASCII paths on Windows.
    glb = cascadio.to_glb_bytes(data, cascadio.FileType.STEP, **STEP_TOLERANCE)
    if not glb:
        raise ValueError(f"could not read {path}: not a valid STEP file")
    return _load(path, glb, file_type="glb")


def _reach(mesh):
    return np.abs(mesh.bounds).max()


def _restore_far_parts(path, data, loaded):
    """Replace parts that cascadio rounded, because it returns 32-bit corners.

    Moving every 3D point in the file, placements included, moves each part within its own
    coordinates and changes nothing else. So read a moved copy, and move its parts back in 64 bits.
    """
    points = np.array([[float(v) for v in m[2].split(b",")] for m in STEP_POINT.finditer(data)])
    if not len(points):
        return
    reach = np.abs(points).max(axis=1)
    # Only the far points count: a file can also hold many parts drawn near 0,0,0.
    shift = np.round(np.median(points[reach > reach.max() / 2], axis=0))

    def move(match):
        moved = [float(v) - s for v, s in zip(match[2].split(b","), shift, strict=True)]
        return match[1] + ",".join(f"{v:.12f}" for v in moved).encode() + match[3]

    near = _tessellate(path, STEP_POINT.sub(move, data))
    for name, mesh in loaded.geometry.items():
        better = near.geometry.get(name)
        if better is None or _reach(better) >= _reach(mesh):
            continue
        # Metres per file unit. The rounding removes the 32-bit error: 0.3048, not 0.30480002.
        offset = mesh.bounds.mean(axis=0) - better.bounds.mean(axis=0)
        scale = float(f"{np.linalg.norm(offset) / np.linalg.norm(shift):.5g}")
        better.apply_translation(shift * scale)
        loaded.geometry[name] = better


def _load_iges(path):
    data = path.read_bytes()
    # The last line has a T in column 73. Without it the file was cut short, and faces are missing.
    if data.rstrip().rpartition(b"\n")[2][72:73] != b"T":
        raise ValueError(f"could not read {path}: not a complete IGES file")
    glb = cascadio.to_glb_bytes(data, cascadio.FileType.IGES, **STEP_TOLERANCE)
    if not glb:
        raise ValueError(f"could not read {path}: no surfaces in this IGES file")
    return _load(path, glb, file_type="glb")


def _scale_3mf(loaded):
    stated = {mesh.metadata.get("units") for mesh in loaded.geometry.values()}
    # trimesh says "millimeters" when the file states nothing, which means millimetres in 3MF.
    factor = UNITS_3MF.get(stated.pop() if stated else None, 0.001)
    return np.diag([factor] * 3 + [1.0])


def _load_obj(path):
    """One part per object, else per group, else per material (trimesh's default)."""
    text = path.read_text(encoding="utf-8", errors="surrogateescape")
    options = {}
    for keyword, option in (("o", "split_objects"), ("g", "split_groups")):
        if re.search(rf"^{keyword} ", text, re.MULTILINE):
            options = {option: True, "group_material": False}
            break
    lines = text.replace("\\\n", " ").split("\n")
    if re.search(r"^\s*f\s.*-\d", text, re.MULTILINE):
        _absolute_indices(lines)
    _split_concave_faces(lines)
    data = "\n".join(lines).encode("utf-8", errors="surrogateescape")
    return _load(path, data, file_type="obj", **options)


def _absolute_indices(lines):
    """Replace OBJ indices that count back from the latest vertex, which trimesh misreads."""
    count = {"v": 0, "vt": 0, "vn": 0}
    for number, line in enumerate(lines):
        keyword, *values = line.split() or [""]
        if keyword in count:
            count[keyword] += 1
        elif keyword == "f" and "-" in line:
            corners = [
                "/".join(
                    str(total + 1 + int(index)) if index.startswith("-") else index
                    for index, total in zip(corner.split("/"), count.values(), strict=False)
                )
                for corner in values
            ]
            lines[number] = " ".join(["f", *corners])


def _split_concave_faces(lines):
    """Cut the concave faces of an OBJ into triangles, because trimesh cuts all faces as a fan."""
    faces = {}
    for number, line in enumerate(lines):
        if line.lstrip().startswith("f") and len(corners := line.split()) > 4 and corners[0] == "f":
            faces[number] = corners[1:]
    if not faces:
        return
    try:
        points = np.array([v.split()[1:4] for v in lines if v.split()[:1] == ["v"]], dtype=float)
        polygons = [[int(corner.split("/")[0]) - 1 for corner in face] for face in faces.values()]
        concave = _concave(points, polygons)
    except (ValueError, IndexError):
        return  # damaged: trimesh reports it
    numbers = list(faces)
    for index, triangles in concave.items():
        corners = faces[numbers[index]]
        lines[numbers[index]] = "\n".join(f"f {' '.join(corners[i] for i in t)}" for t in triangles)


def _concave(points, polygons):
    """Return {position in polygons: triangles as positions in that polygon} for concave ones."""
    sizes = np.array([len(polygon) for polygon in polygons])
    result = {}
    for size in np.unique(sizes[sizes > 3]).tolist():
        members = np.flatnonzero(sizes == size)
        corners = points[np.array([polygons[i] for i in members], dtype=int)]
        corners = corners - corners[:, :1]
        edges = np.roll(corners, -1, axis=1) - corners
        turns = np.cross(edges, np.roll(edges, -1, axis=1))
        normals = np.cross(corners, np.roll(corners, -1, axis=1)).sum(axis=1)
        bend = np.einsum("kij,kj->ki", turns, normals).min(axis=1)
        for k in np.flatnonzero(bend < -1e-6 * (normals**2).sum(axis=1)).tolist():
            axis = np.abs(normals[k]).argmax()  # look along it, so that the face is seen flat
            flat = np.delete(corners[k], axis, axis=1)
            ends = np.array([size], dtype=np.uint32)
            triangles = mapbox_earcut.triangulate_float64(flat, ends).reshape(-1, 3).astype(int)
            a, b, c = corners[k][triangles].swapaxes(0, 1)
            if np.cross(b - a, c - a).sum(axis=0) @ normals[k] < 0:
                triangles = triangles[:, ::-1]
            if len(triangles):
                result[int(members[k])] = triangles.tolist()
    return result


def _load_stl(path):
    data = path.read_bytes()
    text = data.lower()
    last = text.rfind(b"facet normal")
    if last >= 0:
        if b"endsolid" not in text[last:]:
            raise ValueError(f"could not read {path}: it is cut short, with no endsolid at the end")
    elif len(data) >= 84:
        # Binary: an 80 byte header, the number of triangles, then 50 bytes for each.
        count = int.from_bytes(data[80:84], "little")
        if len(data) < 84 + 50 * count:
            raise ValueError(
                f"could not read {path}: it is cut short or not an STL file "
                f"({(len(data) - 84) // 50} of {count} triangles)"
            )
        # trimesh refuses files with something after the last triangle.
        return _load(path, data[: 84 + 50 * count], file_type="stl")
    return _load(path)


def _load_ply(path):
    _check_ply(path)
    loaded = _load(path)
    for mesh in loaded.geometry.values():
        raw = mesh.metadata.pop("_ply_raw", {})
        faces = _columns(raw.get("face", {}).get("data"))
        polygons = next((faces[n] for n in ("vertex_indices", "vertex_index") if n in faces), [])
        if getattr(polygons, "dtype", None) is not None and polygons.dtype.names:
            polygons = polygons["f1"]  # binary: f0 is the number of corners
        if not len(polygons) or max(map(len, polygons)) < 4:
            continue
        columns = _columns(raw["vertex"]["data"])
        points = np.column_stack([columns[axis] for axis in "xyz"]).astype(float)
        concave = _concave(points, polygons)
        if not concave:
            continue
        triangles = []
        for index, polygon in enumerate(polygons):
            fan = [(0, i, i + 1) for i in range(1, len(polygon) - 1)]
            triangles += [[polygon[i] for i in t] for t in concave.get(index, fan)]
        # Only colours on the corners survive this.
        colors = None
        if mesh.visual.kind == "vertex" and "red" in columns:
            colors = np.column_stack([columns[c] for c in ("red", "green", "blue")])
        fixed = trimesh.Trimesh(points, triangles, vertex_colors=colors)
        mesh.vertices, mesh.faces, mesh.visual = fixed.vertices, fixed.faces, fixed.visual
    return loaded


def _columns(data):
    names = data if isinstance(data, dict) else getattr(getattr(data, "dtype", None), "names", None)
    return {name: data[name] for name in names or ()}


def _check_gltf(path):
    """Refuse what trimesh would read as a wrong model without a word."""
    data = path.read_bytes()
    if data[:4] == b"glTF":  # binary: a 12 byte header, then the JSON after its length and type
        data = data[20 : 20 + int.from_bytes(data[12:16], "little")]
    try:
        tree = json.loads(data)
        unread = ", ".join(sorted(UNREAD_EXTENSIONS.intersection(tree.get("extensionsUsed", []))))
        pieces = [piece for mesh in tree.get("meshes", []) for piece in mesh["primitives"]]
        corners = [piece["attributes"]["POSITION"] for piece in pieces]
        if any(tree["accessors"][index].get("normalized") for index in corners):
            unread = "KHR_mesh_quantization with normalized corners"  # read without their scale
    except (ValueError, LookupError, TypeError, AttributeError):
        return  # damaged: trimesh reports it
    if unread:
        raise ValueError(f"could not read {path}: it uses {unread}; export it without that")


def _check_ply(path):
    """trimesh reads a text PLY that was cut short as a smaller model."""
    head, _, body = path.read_bytes().partition(b"end_header")
    if re.search(rb"^format\s+ascii", head, re.MULTILINE):
        wanted = sum(int(n) for n in re.findall(rb"^element\s+\S+\s+(\d+)", head, re.MULTILINE))
        found = len(body.split(b"\n", 1)[-1].splitlines())
        if found < wanted:
            raise ValueError(f"could not read {path}: it is cut short ({found} of {wanted} rows)")


def _named_scene(loaded, transform, path):
    # The default root name, "world", would clash with a part of that name.
    scene = trimesh.Scene(base_frame="blueprint2glb_root")
    nodes = [
        node
        for node in loaded.graph.nodes_geometry
        if isinstance(loaded.geometry[loaded.graph[node][1]], trimesh.Trimesh)
        and len(loaded.geometry[loaded.graph[node][1]].faces)
    ]
    if not nodes:
        raise ValueError(f"{path} contains no surfaces to convert")
    # trimesh uses the file name or "geometry_N", STEP readers "=>[0:1:1:2]", and the IGES reader the
    # kind of shape, for unnamed parts.
    placeholder = r"geometry_\d+|=>\[[\d:]+\]"
    if path.suffix.lower() in {".igs", ".iges"}:
        placeholder += "|SOLID|SHELL|FACE|COMPOUND"
    unnamed = {n for n in nodes if n == path.name or re.fullmatch(rf"({placeholder})(_\d+)?", n)}
    taken = set(nodes) - unnamed
    count = 0
    coarsest = 0
    for node in nodes:
        matrix, geometry = loaded.graph[node]
        mesh = loaded.geometry[geometry]
        if np.array_equal(mesh.vertices, mesh.vertices.astype(np.float32)):
            step = np.spacing(np.float32(_reach(mesh)))
            coarsest = max(coarsest, step * np.linalg.norm((transform @ matrix)[:3, 0]))
        if not hasattr(mesh.visual, "material"):
            _add_material(mesh, path)
        elif geometry not in scene.geometry:
            _drop_damaged_textures(mesh.visual.material, path)
        name = node
        if node in unnamed:
            name = path.stem
            while len(nodes) > 1 and (name == path.stem or name in taken):
                count += 1
                name = f"{path.stem}_{count}"
            taken.add(name)
        scene.geometry[geometry] = mesh
        scene.graph.update(frame_to=name, matrix=transform @ matrix, geometry=geometry)
    if coarsest > 0.01:
        print(
            f"warning: {path.name}: corners may be rounded to {coarsest:.1g} m, because they are "
            "32-bit numbers far from 0,0. Move the model near 0,0 and export it again",
            file=sys.stderr,
        )
    return scene


def _add_material(mesh, path):
    """Without a material, glTF viewers fall back to bare metal, which renders almost black."""
    colors = mesh.visual.vertex_colors if mesh.visual.defined else None
    base = [82, 95, 108, 255] if colors is None else [255, 255, 255, 255]
    mesh.visual = trimesh.visual.TextureVisuals(
        material=trimesh.visual.material.PBRMaterial(
            baseColorFactor=base, metallicFactor=0.2, roughnessFactor=0.7
        )
    )
    if colors is not None:
        colors = np.array(colors)
        if path.suffix.lower() not in {".glb", ".gltf"}:
            colors[:, :3] = to_linear(colors[:, :3])
        mesh.visual.vertex_attributes["color"] = colors


def _drop_damaged_textures(material, path):
    for name in TEXTURES:
        image = getattr(material, name, None)
        if image is None:
            continue
        try:
            image.load()
        except (OSError, SyntaxError, ValueError) as error:
            setattr(material, name, None)
            print(f"note: {path.name}: left out a damaged texture ({error})", file=sys.stderr)
