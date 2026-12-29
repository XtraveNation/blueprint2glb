"""Write the GLB, its part manifest and the web viewer."""

import json
import shutil
import sys
from pathlib import Path

import numpy as np
import trimesh

VIEWER = Path(__file__).parent / "viewer" / "index.html"
FAR = 10_000  # metres; from about here on, 32-bit coordinates are 1 mm or more apart


def write(scene: trimesh.Scene, out: Path, name: str) -> Path:
    """Write <name>.glb, manifest.json and index.html into out."""
    origin = _recentre(scene)
    if origin.any():
        x, up, y = origin * [-1, -1, 1] + 0.0  # the sum turns -0.0 into 0.0
        print(f"note: {name}: moved by {x}, {y} m in plan and {up} m up", file=sys.stderr)
    glb = out / f"{name}.glb"
    glb.write_bytes(scene.export(file_type="glb"))

    parts = []
    for node in scene.graph.nodes_geometry:
        transform, geometry = scene.graph[node]
        bounds = trimesh.transform_points(scene.geometry[geometry].vertices, transform)
        parts.append(
            {
                "name": node,
                "min": bounds.min(axis=0).round(6).tolist(),
                "max": bounds.max(axis=0).round(6).tolist(),
            }
        )
    manifest = {"model": glb.name, "units": "m", "up": "y", "parts": parts}
    if origin.any():
        manifest["origin"] = origin.tolist()
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    shutil.copyfile(VIEWER, out / "index.html")
    return glb


def _recentre(scene):
    """Move far away models and corners near 0,0, because GLB corners are 32-bit numbers.

    Returns the point, in the scene's coordinates before the move, that is now 0,0,0.
    """
    low = scene.bounds[0]
    origin = np.where(np.abs(low) > FAR, np.round(low), 0.0)
    shifts = {}  # by geometry, which several nodes can share
    # Read every node before changing any: each change makes trimesh rehash all of them on the next
    # read, which takes half a minute for a few thousand parts.
    nodes = [(node, *scene.graph[node]) for node in scene.graph.nodes_geometry]
    for node, matrix, geometry in nodes:
        if geometry not in shifts:
            mesh = scene.geometry[geometry]
            centre = mesh.bounds.mean(axis=0)
            far = np.abs(matrix[:3, :3] @ centre).max() > FAR
            shifts[geometry] = centre if far else np.zeros(3)
            if far:
                mesh.apply_translation(-centre)
        if origin.any() or shifts[geometry].any():
            move = trimesh.transformations.translation_matrix
            matrix = move(-origin) @ matrix @ move(shifts[geometry])
            scene.graph.update(frame_to=node, matrix=matrix, geometry=geometry)
    return origin
