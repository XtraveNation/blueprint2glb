import itertools

import ezdxf
import numpy as np
import pytest
from ezdxf.acis import api as acis
from ezdxf.acis.entities import Loop
from ezdxf.render import forms

from blueprint2glb.cli import convert
from blueprint2glb.ingest.dxf import load_dxf
from blueprint2glb.spec import build_scene


def cube(x=0):
    return forms.cube(center=False).scale(1, 2, 3).translate(x, 0, 0)


def convert_doc(doc, folder, **options):
    doc.saveas(folder / "a.dxf")
    scene = build_scene(load_dxf(folder / "a.dxf", **options))
    return {name: scene.geometry[name] for name in scene.graph.nodes_geometry}


@pytest.fixture(params=["R2010", "R2018"])
def doc(request):
    """Solids are stored as text up to R2010 and as binary data after it."""
    return ezdxf.new(request.param, units=6)


def add_solid(space, *bodies):
    solid = space.add_3dsolid(dxfattribs={"layer": "S"})
    acis.export_dxf(solid, bodies)


def test_solid_in_a_mirrored_block(doc, tmp_path):
    add_solid(doc.blocks.new("B"), acis.body_from_mesh(cube()))
    doc.modelspace().add_blockref("B", (10, 0), dxfattribs={"xscale": -2})
    (part,) = convert_doc(doc, tmp_path).values()
    np.testing.assert_allclose(part.bounds, [[8, 0, -2], [10, 3, 0]], atol=1e-6)
    assert part.is_watertight
    assert part.volume == pytest.approx(12)


def curved(body):
    body.lump.shell.face.surface.type = "cone-surface"


def with_hole(body):
    body.lump.shell.face.loop.next_loop = Loop()


def with_curved_lump(body):
    """The rest of the body is a closed box, so only the count of faces shows what is missing."""
    other = acis.body_from_mesh(cube(5))
    for face in other.lump.shell.faces():
        face.surface.type = "cone-surface"
    body.append_lump(other.lump)


@pytest.mark.parametrize("change", [curved, with_hole, with_curved_lump])
def test_solid_beyond_flat_faces_is_refused(monkeypatch, tmp_path, change):
    """ezdxf cannot write such solids, so they are changed as they are read."""
    doc = ezdxf.new(units=6)
    add_solid(doc.modelspace(), acis.body_from_mesh(cube()))
    load = acis.load_dxf

    def changed(entity):
        bodies = load(entity)
        change(bodies[0])
        return bodies

    monkeypatch.setattr(acis, "load_dxf", changed)
    with pytest.raises(ValueError, match="1 3DSOLID with curved faces.*export 3D solids as STEP"):
        convert_doc(doc, tmp_path)


def test_faces_of_a_layer_become_one_part_that_faces_outwards(tmp_path):
    """Two boxes on one layer, every other face drawn the wrong way round."""
    doc = ezdxf.new(units=6)
    faces = itertools.chain(cube().faces_as_vertices(), cube(5).faces_as_vertices())
    for index, face in enumerate(faces):
        points = list(face)[:: -1 if index % 2 else 1]
        doc.modelspace().add_3dface(points, dxfattribs={"layer": "A"})
    doc.modelspace().add_3dface([(0, 0), (1, 0), (0, 1)], dxfattribs={"layer": "B"})
    doc.modelspace().add_circle((20, 0), 1, dxfattribs={"layer": "A"})
    parts = convert_doc(doc, tmp_path)
    assert set(parts) == {"A_1", "A_2", "B_1"}
    assert parts["A_2"].is_watertight
    assert parts["A_2"].volume == pytest.approx(12)
    assert parts["B_1"].area == pytest.approx(0.5)


def test_polygon_mesh_and_smooth_mesh(tmp_path, capsys):
    doc = ezdxf.new(units=6)
    grid = doc.modelspace().add_polymesh((3, 3), dxfattribs={"layer": "GROUND"})
    for m, n in itertools.product(range(3), repeat=2):
        grid.set_mesh_vertex((m, n), (m, n, m))
    smooth = cube().render_mesh(doc.modelspace(), dxfattribs={"layer": "M"})
    smooth.dxf.subdivision_levels = 2
    parts = convert_doc(doc, tmp_path)
    assert parts["GROUND_1"].area == pytest.approx(4 * 2**0.5)
    assert parts["M_1"].volume == pytest.approx(6)
    assert "1 MESH smoothing" in capsys.readouterr().err


def test_concave_face(tmp_path):
    doc = ezdxf.new(units=6)
    mesh = doc.modelspace().add_mesh()
    with mesh.edit_data() as data:
        data.vertices = [(0, 0, 0), (4, 0, 0), (4, 1, 0), (1, 1, 0), (1, 4, 0), (0, 4, 0)]
        data.faces = [range(6)]
    (part,) = convert_doc(doc, tmp_path).values()
    assert part.area == pytest.approx(7)


def test_faces_at_survey_coordinates(tmp_path):
    doc = ezdxf.new(units=6)
    far = cube().translate(500_000, 6_000_000, 0)
    far.render_mesh(doc.modelspace())
    (part,) = convert_doc(doc, tmp_path).values()
    np.testing.assert_allclose(part.bounds, [[0, 0, -2], [1, 3, 0]], atol=1e-5)


def test_no_spec_is_written_for_3d_content(tmp_path, capsys):
    doc = ezdxf.new(units=6)
    cube().render_mesh(doc.modelspace())
    doc.saveas(tmp_path / "a.dxf")
    convert(tmp_path / "a.dxf", tmp_path / "out")
    assert not (tmp_path / "out" / "a.spec.json").exists()
    assert "no a.spec.json" in capsys.readouterr().err
