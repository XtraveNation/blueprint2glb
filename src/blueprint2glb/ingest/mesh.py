"""Load STEP, STL, OBJ, PLY and glTF files as a scene in metres, Y-up.

Units and up axis, by format:
- STEP states its own units. It is Z-up.
- STL, OBJ and PLY state neither. They are read as Z-up millimetres unless units is given.
- GLB and glTF are Y-up metres by definition; units only corrects a file that breaks that rule.
"""

import io
import re
from pathlib import Path

import cascadio
import numpy as np
import trimesh

from ..spec import UNITS, Z_UP_TO_Y_UP

# Tessellation of curved STEP faces: 0.5 mm deviation, 0.25 rad per facet.
STEP_TOLERANCE = {"tol_linear": 0.5, "tol_angular": 0.25}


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
    else:
        loaded = _load(path, **(_obj_options(path) if suffix == ".obj" else {}))
        if suffix in {".glb", ".gltf"}:
            transform = _scale(units or "m")
        else:
            transform = Z_UP_TO_Y_UP @ _scale(units or "mm")
    return _named_scene(loaded, transform, path)


def _scale(units):
    return np.diag([UNITS[units]] * 3 + [1.0])


def _load(source, **options):
    try:
        return trimesh.load_scene(source, **options)
    except Exception as error:  # trimesh raises whatever its parsers hit on a damaged file
        raise ValueError(f"could not read {source}: {error}") from error


def _load_step(path):
    # Passed as bytes because cascadio cannot open non-ASCII paths on Windows.
    glb = cascadio.to_glb_bytes(path.read_bytes(), cascadio.FileType.STEP, **STEP_TOLERANCE)
    if not glb:
        raise ValueError(f"could not read {path}: not a valid STEP file")
    return _load(io.BytesIO(glb), file_type="glb")


def _obj_options(path):
    """One part per object, else per group, else per material (trimesh's default)."""
    text = path.read_text(encoding="utf-8", errors="replace")
    for keyword, option in (("o", "split_objects"), ("g", "split_groups")):
        if re.search(rf"^{keyword} ", text, re.MULTILINE):
            return {option: True, "group_material": False}
    return {}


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
    # trimesh uses the file name or "geometry_N", and STEP readers "=>[0:1:1:2]", for unnamed parts.
    unnamed = {
        n for n in nodes if n == path.name or re.fullmatch(r"(geometry_\d+|=>\[[\d:]+\])(_\d+)?", n)
    }
    taken = set(nodes) - unnamed
    count = 0
    for node in nodes:
        matrix, geometry = loaded.graph[node]
        mesh = loaded.geometry[geometry]
        if not mesh.visual.defined:
            # Without a material, glTF viewers fall back to bare metal, which renders almost black.
            mesh.visual = trimesh.visual.TextureVisuals(
                material=trimesh.visual.material.PBRMaterial(
                    baseColorFactor=[82, 95, 108, 255], metallicFactor=0.2, roughnessFactor=0.7
                )
            )
        name = node
        if node in unnamed:
            name = path.stem
            while len(nodes) > 1 and (name == path.stem or name in taken):
                count += 1
                name = f"{path.stem}_{count}"
            taken.add(name)
        scene.geometry[geometry] = mesh
        scene.graph.update(frame_to=name, matrix=transform @ matrix, geometry=geometry)
    return scene
