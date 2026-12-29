"""Turn a DXF or DWG plan into a scene spec.

Closed outlines (polylines, circles, ellipses, splines) are extruded upwards from their elevation.
A lone circle becomes a cylinder. An outline inside another on the same layer, at the same
elevation and height, is a hole in it. Parts are named <layer>_<n>.

With walls=True, pairs of parallel lines are extruded as walls instead, and nothing else is.

Extrusion height: the entity's thickness, else the height argument, else 1 metre (walls 2.4 metres).
"""

import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from fnmatch import fnmatchcase
from pathlib import Path

import numpy as np
import shapely
from ezdxf import recover
from ezdxf.addons import odafc
from ezdxf.lldxf.const import DXFError
from ezdxf.path import make_path
from shapely.geometry import Point, Polygon

from ..spec import UNITS
from .walls import find_walls

INSUNITS = {1: "in", 2: "ft", 4: "mm", 5: "cm", 6: "m"}
OUTLINES = {"LWPOLYLINE", "POLYLINE", "CIRCLE", "ELLIPSE", "SPLINE"}
DWG_HELP = (
    "reading DWG needs a converter. Install ODA File Converter "
    "(https://www.opendesign.com/guestfiles/oda_file_converter) or LibreDWG's dwg2dxf and put it "
    "on PATH, or save the drawing as DXF from your CAD program"
)


def load_dxf(
    path: Path,
    units: str | None = None,
    height: float | None = None,
    walls: bool = False,
    layers: list[str] | None = None,
    skip_layers: list[str] | None = None,
) -> dict:
    """Read the model space of a drawing. units overrides the file's; height is in those units.

    layers and skip_layers are case-insensitive glob patterns.
    """
    if height is not None and not height > 0:
        raise ValueError(f"height must be positive, got {height}")
    doc = _read(path)

    if units is None:
        code = doc.header.get("$INSUNITS", 0)
        units = INSUNITS.get(code)
        if units is None:
            reason = f"uses unsupported units ($INSUNITS={code})" if code else "states no units"
            raise ValueError(f"{path.name} {reason}; pass --units with one of {', '.join(UNITS)}")
    elif units not in UNITS:
        raise ValueError(f"units must be one of {', '.join(UNITS)}, got {units!r}")
    default_height = height or round((2.4 if walls else 1) / UNITS[units], 6)

    groups = {}  # (layer, base, height) -> [(polygon, circle or None)], or segments for walls
    skipped = Counter()
    selected = False
    add = _add_segments if walls else _add_outline
    for entity, layer in _entities(doc, doc.modelspace(), None, skipped):
        if (layers and not _matches(layer, layers)) or _matches(layer, skip_layers or []):
            continue
        selected = True
        reason = add(entity, layer, default_height, groups)
        if reason:
            skipped[reason] += 1
    if not selected and (layers or skip_layers):
        raise ValueError(
            f"the layer selection leaves nothing visible in {path.name}; "
            "run 'blueprint2glb layers' on it to see its layers"
        )

    parts = []
    count = Counter()
    for (layer, base, tall), members in groups.items():
        if walls:
            shapes, unpaired = find_walls(members, UNITS[units])
            if unpaired:
                skipped["lines without a parallel partner"] += unpaired
        else:
            shapes = _nest(members)
        for shape in shapes:
            count[layer] += 1
            parts.append({"name": f"{layer}_{count[layer]}", **_part(shape, base, tall)})

    found = ", ".join(f"{n} {what}" for what, n in sorted(skipped.items())) or "nothing"
    if not parts and walls:
        raise ValueError(
            f"{path.name} has no parallel lines 50 to 400 mm apart to build walls from "
            f"(found {found}). Check --units and the layer selection"
        )
    if not parts:
        raise ValueError(
            f"{path.name} has no closed polylines or circles to extrude (found {found}). Join loose "
            "lines into closed polylines; export 3D solids and meshes as STEP or STL instead"
        )
    if skipped:
        print(f"note: {path.name}: not converted: {found}", file=sys.stderr)
    spec = {"units": units, "parts": parts}
    _recentre(spec, path.name)
    return spec


def list_layers(path: Path) -> dict[str, Counter]:
    """Count the visible entities of each type by layer, with block inserts expanded."""
    doc = _read(path)
    layers = {}
    for entity, layer in _entities(doc, doc.modelspace(), None, Counter()):
        layers.setdefault(layer, Counter())[entity.dxftype()] += 1
    return layers


def _matches(layer, patterns):
    return any(fnmatchcase(layer.lower(), pattern.lower()) for pattern in patterns)


def _recentre(spec, filename):
    """Move a drawing far from 0,0 (survey coordinates) next to it, and record the shift."""
    parts = spec["parts"]
    first = [(p.get("center") or p["profile"][0])[:2] for p in parts]
    origin = np.round(np.min(first, axis=0))
    if np.abs(origin).max() * UNITS[spec["units"]] < 10_000:
        return
    for part in parts:
        if "center" in part:
            part["center"][:2] = np.round(part["center"][:2] - origin, 6).tolist()
        for ring in [part.get("profile", []), *part.get("holes", [])]:
            ring[:] = np.round(np.asarray(ring) - origin, 6).tolist() if ring else []
    spec["origin"] = origin.tolist()
    print(f"note: {filename}: moved by {(-origin).tolist()} {spec['units']}", file=sys.stderr)


def _read(path):
    return _read_dwg(path) if path.suffix.lower() == ".dwg" else _read_dxf(path)


def _read_dxf(path):
    try:
        return recover.readfile(path)[0]
    except DXFError as error:
        raise ValueError(f"could not read {path.name}: {error}") from error


def _read_dwg(path):
    with tempfile.TemporaryDirectory() as folder:
        # A fixed name: ODA File Converter treats the file name as a wildcard pattern.
        source = Path(folder, "drawing.dwg")
        shutil.copyfile(path, source)
        try:
            return odafc.readfile(source)
        except odafc.ODAFCNotInstalledError:
            pass
        except (odafc.ODAFCError, DXFError) as error:
            raise RuntimeError(f"could not convert {path.name}: {error}") from error
        tool = shutil.which("dwg2dxf")
        if tool is None:
            raise RuntimeError(DWG_HELP)
        target = Path(folder, "drawing.dxf")
        result = subprocess.run(
            [tool, "-o", str(target), str(source)],
            capture_output=True,
            text=True,
            errors="replace",
            check=False,  # it can report errors and still write a usable file
        )
        if not target.is_file():
            raise RuntimeError(f"dwg2dxf could not convert {path.name}: {result.stderr.strip()}")
        return _read_dxf(target)


def _entities(doc, container, parent_layer, skipped):
    """Yield (entity, layer) for everything visible, with block inserts expanded in place."""
    for entity in container:
        layer = entity.dxf.layer
        if layer == "0" and parent_layer:  # layer 0 in a block means the layer of its insert
            layer = parent_layer
        style = doc.layers.get(layer) if layer in doc.layers else None
        if style and (style.is_off() or style.is_frozen()):
            skipped["on hidden layers"] += 1
        elif entity.dxftype() == "INSERT":
            for insert in entity.multi_insert() if entity.mcount > 1 else [entity]:
                yield from _entities(doc, insert.virtual_entities(), layer, skipped)
        else:
            yield entity, layer


def _add_outline(entity, layer, default_height, groups):
    """Add a closed flat outline to its group, or return why it cannot be extruded."""
    kind = entity.dxftype()
    if kind not in OUTLINES:
        return kind
    if kind == "POLYLINE" and not (entity.is_2d_polyline or entity.is_3d_polyline):
        return "polyline mesh"
    path = make_path(entity)
    if len(path) == 0:
        return f"empty {kind}"
    size = _path_size(path)
    points = np.array([tuple(p) for p in path.flattening(max(size / 1000, 1e-9))])
    if len(points) < 3 or np.linalg.norm(points[0] - points[-1]) > size * 1e-6:
        return f"open {kind}"
    if np.ptp(points[:, 2]) > size * 1e-6:
        return f"tilted {kind}"

    circle = None
    if kind == "CIRCLE":
        center = entity.ocs().to_wcs(entity.dxf.center)
        circle = (center.x, center.y, entity.dxf.radius)
        polygon = Point(center.x, center.y).buffer(entity.dxf.radius, quad_segs=12)
    else:
        polygon = Polygon(points[:, :2])
    if not polygon.is_valid or polygon.area <= 0:
        return f"self-intersecting {kind}"
    key = (layer, *_base_and_height(entity, points[0, 2], default_height))
    groups.setdefault(key, []).append((polygon, circle))
    return None


def _add_segments(entity, layer, default_height, groups):
    """Add the straight edges of a line or polyline to its group, or return why there are none."""
    kind = entity.dxftype()
    if kind == "LINE":
        lines = [entity]
    elif kind == "LWPOLYLINE" or (
        kind == "POLYLINE" and (entity.is_2d_polyline or entity.is_3d_polyline)
    ):
        lines = [e for e in entity.virtual_entities() if e.dxftype() == "LINE"]
    else:
        return kind
    # A plan is flat: a line that climbs is not a wall face.
    flat = [e for e in lines if abs(e.dxf.start.z - e.dxf.end.z) < 1e-6]
    for line in flat:
        start, end = line.dxf.start, line.dxf.end
        key = (layer, *_base_and_height(entity, start.z, default_height))
        groups.setdefault(key, []).append([(start.x, start.y), (end.x, end.y)])
    return None if flat else f"curved or tilted {kind}"


def _base_and_height(entity, z, default_height):
    thickness = entity.dxf.thickness if entity.dxf.is_supported("thickness") else 0
    if thickness and entity.dxf.extrusion.z < 0:  # a mirrored entity's thickness points down
        thickness = -thickness
    return round(float(z + min(thickness, 0)), 6), round(abs(thickness) or default_height, 6)


def _path_size(path):
    points = np.array([tuple(p) for p in path.control_vertices()])
    return float(np.linalg.norm(np.ptp(points, axis=0)))


def _nest(outlines):
    """Yield solids: a (x, y, radius) circle or a polygon with its holes cut out."""
    unique = {polygon.normalize().wkb: (polygon, circle) for polygon, circle in outlines}
    polygons, circles = zip(*unique.values(), strict=True)
    pairs = shapely.STRtree(polygons).query(polygons, predicate="contains_properly")
    depth = Counter(pairs[1].tolist())
    holes = {}
    for outer, inner in pairs.T.tolist():
        if depth[inner] == depth[outer] + 1:
            holes.setdefault(outer, []).append(polygons[inner])
    for index, polygon in enumerate(polygons):
        if depth[index] % 2:
            continue  # a hole
        if index not in holes and circles[index]:
            yield circles[index]
            continue
        solid = polygon.difference(shapely.union_all(holes.get(index, [])))
        yield from getattr(solid, "geoms", [solid])


def _part(shape, base, height):
    if isinstance(shape, tuple):
        x, y, radius = (round(v, 6) for v in shape)
        center = [x, y, round(base + height / 2, 6)]
        return {"type": "cylinder", "center": center, "radius": radius, "height": height}
    part = {"type": "extrude", "profile": _ring(shape.exterior), "base": base, "height": height}
    if shape.interiors:
        part["holes"] = [_ring(hole) for hole in shape.interiors]
    return part


def _ring(ring):
    return np.round(np.array(ring.coords)[:-1, :2], 6).tolist()
