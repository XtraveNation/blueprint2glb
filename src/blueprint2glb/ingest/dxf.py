"""Turn a DXF or DWG plan into a scene spec.

Closed outlines (polylines, circles, ellipses, splines) are extruded upwards from their elevation.
A lone circle becomes a cylinder. An outline inside another on the same layer, at the same
elevation and height, is a hole in it. Parts are named <layer>_<n>. 3D content is read by dxf3d.py.

Loose lines, arcs and open polylines on one layer count as an outline where they join end to end,
unless the drawing also has 3D content: then they are taken for its edges.

With walls=True, pairs of parallel lines or concentric arcs, and polylines as wide as a wall, are
extruded as walls instead, and nothing else is.

Extrusion height: the entity's thickness, else the height argument, else 1 metre (walls 2.4 metres).
"""

import shutil
import struct
import subprocess
import sys
import tempfile
from collections import Counter
from fnmatch import fnmatchcase
from pathlib import Path

import ezdxf
import numpy as np
import shapely
from ezdxf import recover
from ezdxf.addons import odafc
from ezdxf.audit import AuditError
from ezdxf.entities import LWPolyline, Spline
from ezdxf.lldxf.const import DXFError
from ezdxf.lldxf.tags import Tags
from ezdxf.lldxf.validator import is_binary_dxf_file
from ezdxf.path import make_path
from scipy.sparse import coo_array
from scipy.sparse.csgraph import connected_components
from scipy.spatial import KDTree
from shapely.geometry import LinearRing, LineString, Point, Polygon

from ..spec import UNITS
from .dxf3d import add_surface, is_3d, surface_parts
from .walls import THICKEST, THINNEST, find_walls

INSUNITS = {1: "in", 2: "ft", 4: "mm", 5: "cm", 6: "m", 9: "mil", 10: "yd", 14: "dm", 21: "us-ft"}
OUTLINES = {"LWPOLYLINE", "POLYLINE", "CIRCLE", "ELLIPSE", "SPLINE", "LINE", "ARC"}
JOIN_GAP = 2e-5  # metres between the ends of loose lines that are meant to touch
DWG_HELP = (
    "reading DWG needs a converter. Install ODA File Converter "
    "(https://www.opendesign.com/guestfiles/oda_file_converter) or LibreDWG's dwg2dxf and put it "
    "on PATH, or save the drawing as DXF from your CAD program"
)


def _accept_missing_markers(entity_class):
    """Let ezdxf load entities without subclass markers, as simple exporters write them."""
    load = entity_class.load_dxf_attribs

    def load_dxf_attribs(self, processor=None):
        if processor and len(processor.subclasses) < 3:
            everything = Tags(tag for tags in processor.subclasses for tag in tags)
            processor.subclasses += [everything] * (3 - len(processor.subclasses))
        return load(self, processor)

    entity_class.load_dxf_attribs = load_dxf_attribs


_accept_missing_markers(LWPolyline)
_accept_missing_markers(Spline)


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

    groups = {}  # (layer, base, height) -> [(polygon, circle or None)], or what find_walls takes
    loose = {}  # (layer, base, height) -> {key: (points, what)} of open outlines
    surfaces = []
    skipped = Counter()
    selected = False
    for entity, layer in _entities(doc, doc.modelspace(), None, skipped):
        if (layers and not _matches(layer, layers)) or _matches(layer, skip_layers or []):
            continue
        selected = True
        if walls:
            reason = _add_wall_lines(entity, layer, default_height, groups, UNITS[units])
        elif is_3d(entity):
            reason = add_surface(entity, layer, surfaces)
        else:
            reason = _add_outline(entity, layer, default_height, groups, loose)
        if reason:
            skipped[reason] += 1
    if not selected and (layers or skip_layers):
        raise ValueError(
            f"the layer selection leaves nothing visible in {path.name}; "
            "run 'blueprint2glb layers' on it to see its layers"
        )

    for key, pieces in loose.items():
        if surfaces:
            skipped.update(what for _, what in pieces.values())
            continue
        polygons, left = _join_loose(list(pieces.values()), JOIN_GAP / UNITS[units])
        if polygons:
            groups.setdefault(key, []).extend((polygon, None) for polygon in polygons)
        skipped.update(left)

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
    for layer, part in surface_parts(surfaces):
        count[layer] += 1
        parts.append({"name": f"{layer}_{count[layer]}", **part})

    found = ", ".join(f"{n} {what}" for what, n in sorted(skipped.items())) or "nothing"
    if not parts and walls:
        raise ValueError(
            f"{path.name} has no parallel lines 50 to 400 mm apart to build walls from "
            f"(found {found}). Check --units and the layer selection"
        )
    if not parts:
        raise ValueError(
            f"{path.name} has no closed polylines or circles to extrude, and no 3D faces or meshes "
            f"(found {found}). Join loose lines into closed polylines; export 3D solids as STEP, or "
            "as STL, from your CAD program instead"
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
    first = [
        p["vertices"][:, :2].min(axis=0)
        if "vertices" in p
        else (p.get("center") or p["profile"][0])[:2]
        for p in parts
    ]
    origin = np.round(np.min(first, axis=0))
    if np.abs(origin).max() * UNITS[spec["units"]] < 10_000:
        return
    for part in parts:
        if "vertices" in part:
            part["vertices"][:, :2] -= origin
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
        if is_binary_dxf_file(path):
            return _read_binary_dxf(path)
        doc, audit = recover.readfile(path)
    except DXFError as error:
        raise ValueError(f"could not read {path.name}: {error}") from error
    lost = sum(fix.code == AuditError.UNDEFINED_BLOCK for fix in audit.fixes)
    if lost:
        print(f"warning: {path.name}: {lost} INSERT of a missing block", file=sys.stderr)
    return doc


def _read_binary_dxf(path):
    """Read what recover cannot. It does no repairs, so a damaged file is refused."""
    try:
        doc = ezdxf.readfile(path)
    except (ValueError, struct.error) as error:
        raise ValueError(f"could not read {path.name}: damaged binary DXF ({error})") from error
    doc.audit()
    return doc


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
        elif entity.dxf.get("invisible"):  # such as the unused variants of a dynamic block
            skipped["invisible"] += 1
        elif entity.dxftype() == "INSERT" and _is_unbound(entity.block()):
            skipped["INSERT of an external reference"] += 1
        elif entity.dxftype() == "INSERT":
            for insert in entity.multi_insert() if entity.mcount > 1 else [entity]:
                yield from _entities(doc, insert.virtual_entities(), layer, skipped)
        else:
            yield entity, layer


def _is_unbound(block):
    """An external reference has content only if it was bound to the drawing."""
    if block is None or len(block):
        return False
    return block.block.is_xref or block.block.is_xref_overlay


def _add_outline(entity, layer, default_height, groups, loose):
    """Add a flat outline to its group, or to loose if open, or say why it cannot be extruded."""
    kind = entity.dxftype()
    if kind not in OUTLINES:
        return kind
    path = make_path(entity)
    if len(path) == 0:
        return f"empty {kind}"
    size = _path_size(path)
    points = np.array([tuple(p) for p in path.flattening(max(size / 1000, 1e-9))])
    is_open = len(points) < 3 or np.linalg.norm(points[0] - points[-1]) > size * 1e-6
    if np.ptp(points[:, 2]) > size * 1e-6:
        return f"{'open' if is_open else 'tilted'} {kind}"
    key = (layer, *_base_and_height(entity, points[0, 2], default_height))
    if is_open:
        what = kind if kind in {"LINE", "ARC"} else f"open {kind}"
        same = min(points.tobytes(), points[::-1].tobytes())  # a line drawn twice counts once
        loose.setdefault(key, {})[same] = (points[:, :2], what)
        return None

    circle = None
    if kind == "CIRCLE":
        center = entity.ocs().to_wcs(entity.dxf.center)
        circle = (center.x, center.y, entity.dxf.radius)
        polygon = Point(center.x, center.y).buffer(entity.dxf.radius, quad_segs=12)
    else:
        polygon = Polygon(points[:, :2])
    if not polygon.is_valid or polygon.area <= 0:
        return f"self-intersecting {kind}"
    groups.setdefault(key, []).append((polygon, circle))
    return None


def _join_loose(pieces, gap):
    """Join (points, what) pieces end to end. Return (polygons, count of what was left over).

    Where three or more ends meet it is unclear which way an outline goes, so it stops there.
    """
    # Ends 2i and 2i + 1 belong to piece i, so end ^ 1 is the other end of the same piece.
    ends = np.array([(points[0], points[-1]) for points, _ in pieces]).reshape(-1, 2)
    near = KDTree(ends).query_pairs(gap, output_type="ndarray")
    links = coo_array((np.ones(len(near)), near.T), shape=(len(ends), len(ends)))
    joint = connected_components(links, directed=False)[1]
    members = {}
    for end, j in enumerate(joint.tolist()):
        members.setdefault(j, []).append(end)

    def partner(end):
        others = [e for e in members[joint[end]] if e != end]
        return others[0] if len(others) == 1 else None

    polygons, left, seen = [], Counter(), set()
    for piece in range(len(pieces)):
        if piece in seen:
            continue
        first = 2 * piece
        while (before := partner(first)) is not None:
            first = before ^ 1
            if first == 2 * piece:
                break  # all the way round
        chain = [first]  # the end where each piece is entered
        while (after := partner(chain[-1] ^ 1)) not in (None, first):
            chain.append(after)
        seen.update(end // 2 for end in chain)

        polygon = Polygon()
        if joint[first] == joint[chain[-1] ^ 1]:
            ring = []
            for end in chain:
                points = pieces[end // 2][0]
                ring.append(ends[members[joint[end]]].mean(axis=0)[None])
                ring.append(points[::-1][1:-1] if end % 2 else points[1:-1])
            ring = np.concatenate(ring)
            if len(ring) > 2:
                polygon = Polygon(ring)
        if polygon.is_valid and polygon.area > gap * polygon.length:
            polygons.append(polygon)
        else:
            left.update(pieces[end // 2][1] for end in chain)
    return polygons, left


def _add_wall_lines(entity, layer, default_height, groups, metres_per_unit):
    """Add what find_walls takes from an entity to its group, or return why there is nothing."""
    kind = entity.dxftype()
    if kind in {"LINE", "ARC"}:
        lines = [entity]
    elif kind == "LWPOLYLINE" or (
        kind == "POLYLINE" and (entity.is_2d_polyline or entity.is_3d_polyline)
    ):
        wall = _wide_polyline(entity, metres_per_unit)
        if wall:
            polygon, z = wall
            key = (layer, *_base_and_height(entity, z, default_height))
            groups.setdefault(key, []).append(polygon)
            return None
        lines = list(entity.virtual_entities())
    else:
        return kind
    found = False
    for line in lines:
        start, end = (
            (line.dxf.start, line.dxf.end)
            if line.dxftype() == "LINE"
            else (line.start_point, line.end_point)
        )
        # A plan is flat: a line that climbs is not a wall face.
        if abs(start.z - end.z) >= 1e-6:
            continue
        item = [(start.x, start.y), (end.x, end.y)]
        if line.dxftype() == "ARC":
            if abs(line.dxf.extrusion.z) < 1 - 1e-6:
                continue
            if line.dxf.extrusion.z < 0:  # mirrored: it runs clockwise
                item.reverse()
            center = line.ocs().to_wcs(line.dxf.center)
            item.append((center.x, center.y))
        key = (layer, *_base_and_height(entity, start.z, default_height))
        groups.setdefault(key, []).append(item)
        found = True
    return None if found else f"empty or tilted {kind}"


def _wide_polyline(entity, metres_per_unit):
    """Return (outline, z) of a flat polyline drawn with a wall's thickness as its width."""
    if entity.dxftype() == "LWPOLYLINE":
        widths = {w for point in entity.get_points("se") for w in point}
        if entity.dxf.const_width:
            widths = {entity.dxf.const_width}
    elif entity.is_2d_polyline:
        default = (entity.dxf.default_start_width, entity.dxf.default_end_width)
        widths = {
            v.dxf.get(name, width)
            for v in entity.vertices
            for name, width in zip(("start_width", "end_width"), default, strict=True)
        }
    else:
        return None
    if not widths or np.ptp(list(widths)) > 1e-6 * max(widths):
        return None  # tapered, such as an arrow
    width = max(widths)
    if not THINNEST - 1e-6 <= width * metres_per_unit <= THICKEST + 1e-6:
        return None
    path = make_path(entity)
    if len(path) == 0:
        return None
    points = np.array([tuple(p) for p in path.flattening(width / 100)])
    if np.ptp(points[:, 2]) > 1e-6:
        return None
    closed = len(points) > 3 and np.allclose(points[0], points[-1], rtol=0, atol=width / 100)
    line = (LinearRing if closed else LineString)(points[:, :2])
    wall = line.buffer(width / 2, cap_style="flat", join_style="mitre")
    return None if wall.is_empty else (wall, points[0, 2])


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
