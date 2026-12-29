"""blueprint2glb convert INPUT -o OUTDIR"""

import argparse
import json
import sys
from pathlib import Path

from . import __version__, export
from .spec import UNITS, build_scene

DXF = {".dxf", ".dwg"}
MESH = {".step", ".stp", ".stl", ".obj", ".ply", ".glb", ".gltf"}
DRAWING = {".png", ".jpg", ".jpeg", ".webp", ".pdf"}


def convert(source: Path, out: Path, units: str | None = None, height: float | None = None) -> Path:
    """Convert one file. Returns the GLB path."""
    suffix = source.suffix.lower()
    if suffix not in DXF | MESH | DRAWING | {".json"}:
        raise ValueError(f"unsupported file type: {suffix or source.name}")
    if not source.is_file():
        raise ValueError(f"no such file: {source}")
    if (out / f"{source.stem.removesuffix('.spec')}.glb").resolve() == source.resolve():
        raise ValueError(f"{source} would be overwritten; choose another output folder with -o")
    if units and suffix in DRAWING | {".json"}:
        raise ValueError(f"--units does not apply to {suffix} input; it states its own units")
    if height is not None and suffix not in DXF:
        raise ValueError("--height only applies to DXF and DWG input")
    out.mkdir(parents=True, exist_ok=True)
    # tank.spec.json builds tank.glb, not tank.spec.glb
    name = source.stem.removesuffix(".spec")

    spec = None
    if suffix in MESH:
        from .ingest.mesh import load_mesh

        scene = load_mesh(source, units=units)
    else:
        if suffix == ".json":
            spec = json.loads(source.read_text(encoding="utf-8-sig"))
        elif suffix in DXF:
            from .ingest.dxf import load_dxf

            spec = load_dxf(source, units=units, height=height)
        else:
            from .ingest.drawing import read_drawing

            spec = read_drawing(source)
            # Saved before building, so a bad reading can be corrected and converted again.
            _write_spec(out / f"{name}.spec.json", spec)
            for assumption in spec.get("assumptions", []):
                print(f"assumed: {assumption}", file=sys.stderr)
        scene = build_scene(spec)

    glb = export.write(scene, out, name)
    # Printed so that wrong units show up at once: a house 0.9 m wide was not drawn in mm.
    x, y, z = scene.extents
    print(f"size: {x:.4g} x {z:.4g} m in plan, {y:.4g} m high")
    if spec is not None and suffix in DXF:
        _write_spec(out / f"{name}.spec.json", spec)
    return glb


def _write_spec(path: Path, spec: dict) -> None:
    text = json.dumps(spec, indent=2)
    if path.is_file() and path.read_text(encoding="utf-8-sig") != text:
        backup = path.with_name(path.name + ".bak")
        path.replace(backup)
        print(f"note: the previous {path.name} was kept as {backup.name}", file=sys.stderr)
    path.write_text(text, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="blueprint2glb", description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    cmd = commands.add_parser("convert", help="convert a CAD file, drawing or spec to GLB")
    cmd.add_argument("input", type=Path)
    cmd.add_argument("-o", "--out", type=Path, default=Path("out"))
    cmd.add_argument("--units", choices=list(UNITS), help="units of the input file")
    cmd.add_argument("--height", type=float, help="extrusion height for flat DXF, in input units")
    args = parser.parse_args(argv)
    try:
        glb = convert(args.input, args.out, args.units, args.height)
    except (ValueError, RuntimeError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(f"wrote {glb}")
    print(
        f"view it: python -m http.server -b 127.0.0.1 -d {args.out}  then open http://localhost:8000"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
