"""blueprint2glb convert INPUT -o OUTDIR"""

import argparse
import json
import sys
from pathlib import Path

from . import __version__, export
from .spec import UNITS, build_scene

DXF = {".dxf", ".dwg"}
MESH = {".step", ".stp", ".igs", ".iges", ".3mf", ".stl", ".obj", ".ply", ".glb", ".gltf"}
DRAWING = {".png", ".jpg", ".jpeg", ".webp", ".pdf"}


def convert(
    source: Path,
    out: Path,
    units: str | None = None,
    height: float | None = None,
    walls: bool = False,
    layers: list[str] | None = None,
    skip_layers: list[str] | None = None,
) -> Path:
    """Convert one file. Returns the GLB path."""
    suffix = source.suffix.lower()
    if suffix not in DXF | MESH | DRAWING | {".json"}:
        raise ValueError(f"unsupported file type: {suffix or source.name}")
    if not source.is_file():
        raise ValueError(f"no such file: {source}")
    if source.stat().st_size == 0:
        raise ValueError(f"{source} is empty")
    if (out / f"{source.stem.removesuffix('.spec')}.glb").resolve() == source.resolve():
        raise ValueError(f"{source} would be overwritten; choose another output folder with -o")
    if units and suffix in DRAWING | {".json"}:
        raise ValueError(f"--units does not apply to {suffix} input; it states its own units")
    dxf_only = {
        "--height": height is not None,
        "--walls": walls,
        "--layers": layers,
        "--skip-layers": skip_layers,
    }
    for option, given in dxf_only.items():
        if given and suffix not in DXF:
            raise ValueError(f"{option} only applies to DXF and DWG input")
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

            spec = load_dxf(source, units, height, walls, layers, skip_layers)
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
        if any(part["type"] == "mesh" for part in spec["parts"]):
            print(f"note: no {name}.spec.json, because {source.name} has 3D parts", file=sys.stderr)
            return glb
        _write_spec(out / f"{name}.spec.json", spec)
    return glb


def _write_spec(path: Path, spec: dict) -> None:
    text = json.dumps(spec, indent=2)
    if path.is_file() and path.read_text(encoding="utf-8-sig") != text:
        backup = path.with_name(path.name + ".bak")
        path.replace(backup)
        print(f"note: the previous {path.name} was kept as {backup.name}", file=sys.stderr)
    path.write_text(text, encoding="utf-8")


def _print_layers(source: Path) -> None:
    from .ingest.dxf import list_layers

    if source.suffix.lower() not in DXF:
        raise ValueError("layers only applies to DXF and DWG input")
    for layer, kinds in sorted(list_layers(source).items()):
        print(f"{layer}: {', '.join(f'{n} {kind}' for kind, n in kinds.most_common())}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="blueprint2glb", description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    cmd = commands.add_parser("convert", help="convert a CAD file, drawing or spec to GLB")
    cmd.add_argument("input", type=Path)
    cmd.add_argument("-o", "--out", type=Path, default=Path("out"))
    cmd.add_argument("--units", choices=list(UNITS), help="units of the input file")
    cmd.add_argument("--height", type=float, help="extrusion height for flat DXF, in input units")
    cmd.add_argument(
        "--walls",
        action="store_true",
        help="floor plans: build walls from pairs of parallel lines, and convert nothing else",
    )
    cmd.add_argument(
        "--layers", nargs="+", metavar="PATTERN", help="use only these DXF layers, e.g. '*wall*'"
    )
    cmd.add_argument("--skip-layers", nargs="+", metavar="PATTERN", help="ignore these DXF layers")
    cmd = commands.add_parser("layers", help="list the layers of a DXF or DWG file")
    cmd.add_argument("input", type=Path)
    args = parser.parse_args(argv)
    # Windows consoles and pipes often cannot show every file or layer name.
    sys.stdout.reconfigure(errors="backslashreplace")
    try:
        if args.command == "layers":
            _print_layers(args.input)
            return 0
        glb = convert(
            args.input,
            args.out,
            args.units,
            args.height,
            args.walls,
            args.layers,
            args.skip_layers,
        )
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
