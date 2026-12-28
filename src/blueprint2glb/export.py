"""Write the GLB, its part manifest and the web viewer."""

import json
import shutil
from pathlib import Path

import trimesh

VIEWER = Path(__file__).parent / "viewer" / "index.html"


def write(scene: trimesh.Scene, out: Path, name: str) -> Path:
    """Write <name>.glb, manifest.json and index.html into out."""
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
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    shutil.copyfile(VIEWER, out / "index.html")
    return glb
