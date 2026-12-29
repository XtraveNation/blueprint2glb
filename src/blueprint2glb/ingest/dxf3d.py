"""Read the 3D content of a DXF: faces, meshes and flat-faced solids.

3D faces are single loose polygons, so all those on a layer become one part. Every other entity is a
part of its own.

Solids are stored as ACIS data, which needs a CAD kernel in general. Only those made entirely of flat
faces without holes are read. Anything else is refused, never built with faces missing.
"""

import struct

import numpy as np
import trimesh
from ezdxf.acis import api as acis
from ezdxf.acis.const import AcisException
from ezdxf.acis.mesh import flat_polygon_faces_from_lump
from ezdxf.lldxf.const import DXFError
from ezdxf.render import MeshBuilder

SOLIDS = {"3DSOLID", "BODY"}
# What ezdxf raises on ACIS data that it does not know.
UNREADABLE = (
    DXFError,
    AcisException,
    ValueError,
    LookupError,
    TypeError,
    AttributeError,
    struct.error,
)


def is_3d(entity) -> bool:
    kind = entity.dxftype()
    if kind == "POLYLINE":
        return entity.is_poly_face_mesh or entity.is_polygon_mesh
    return kind in SOLIDS | {"3DFACE", "MESH"}


def add_surface(entity, layer: str, surfaces: list) -> str | None:
    """Add (layer, triangles) to surfaces, or return why the entity cannot be converted."""
    kind = entity.dxftype()
    if kind in SOLIDS:
        faces = _solid_faces(entity)
        if not faces:
            return f"{kind} with curved faces, holes or unreadable data"
    elif kind == "3DFACE":
        faces = [entity.wcs_vertices()]
    elif kind == "MESH":
        faces = list(MeshBuilder.from_mesh(entity).faces_as_vertices())
    else:
        faces = list(MeshBuilder.from_polyface(entity).faces_as_vertices())
    triangles = _triangles(faces)
    if not len(triangles):
        return f"empty {kind}"
    if kind == "3DFACE":
        for other, loose, pieces in surfaces:
            if loose and other == layer:
                pieces.append(triangles)
                return None
    surfaces.append((layer, kind == "3DFACE", [triangles]))
    if kind == "MESH" and entity.dxf.subdivision_levels:
        return "MESH smoothing"  # the part has the flat faces of the control mesh
    return None


def surface_parts(surfaces: list):
    """Yield (layer, spec part without a name)."""
    for layer, _, pieces in surfaces:
        mesh = _weld(np.concatenate(pieces))
        yield layer, {"type": "mesh", "vertices": mesh.vertices, "faces": mesh.faces}


def _triangles(faces):
    builder = MeshBuilder()
    for face in faces:
        if len(face) > 2:
            builder.add_face(face)
    found = [[tuple(p) for p in t] for t in builder.tessellation(max_vertex_count=3)]
    return np.array(found, dtype=float).reshape(-1, 3, 3)


def _weld(triangles):
    """Join corners that agree to 6 decimals, the precision of the rest of the spec."""
    points = np.round(triangles.reshape(-1, 3), 6)
    return trimesh.Trimesh(points, np.arange(len(points)).reshape(-1, 3), process=True)


def _solid_faces(entity):
    """Return the polygons of a solid, or nothing if any part of it is beyond us."""
    faces = []
    try:
        for body in acis.load_dxf(entity):
            matrix = None if body.transform.is_none else body.transform.matrix
            lump = body.lump
            while not lump.is_none:
                polygons = list(flat_polygon_faces_from_lump(lump, matrix))
                if len(polygons) != _count_simple_faces(lump.shell):
                    return []
                faces += polygons
                lump = lump.next_lump
    except UNREADABLE:
        return []
    triangles = _triangles(faces)
    if not len(triangles) or not _weld(triangles).is_watertight:
        return []
    placement = entity.temporary_transformation().get_matrix()  # set in a block insert
    return [list(placement.transform_vertices(f)) for f in faces] if placement else faces


def _count_simple_faces(shell):
    """Count the faces of a lump, or return -1 if it has cavities or faces with holes."""
    if shell.is_none or not shell.next_shell.is_none or not shell.subshell.is_none:
        return -1
    count, face = 0, shell.face
    while not face.is_none:
        if face.loop.is_none or not face.loop.next_loop.is_none:
            return -1
        count += 1
        face = face.next_face
    return count
