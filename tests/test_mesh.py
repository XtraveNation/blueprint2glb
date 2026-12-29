import io

import numpy as np
import pytest
import trimesh
from cases import corners, write_iges
from step_fixture import write_step

from blueprint2glb.ingest.mesh import load_mesh

BOX = trimesh.creation.box(bounds=[[0, 0, 0], [100, 200, 300]])
BOX_IN_METRES = [[0, 0, -0.2], [0.1, 0.3, 0]]  # as mm, Z-up


def part_bounds(scene):
    """World bounds of each part, read back from an exported GLB."""
    scene = trimesh.load_scene(io.BytesIO(scene.export(file_type="glb")), file_type="glb")
    result = {}
    for node in scene.graph.nodes_geometry:
        matrix, geometry = scene.graph[node]
        points = trimesh.transform_points(scene.geometry[geometry].vertices, matrix)
        result[node] = [points.min(axis=0), points.max(axis=0)]
    return result


@pytest.mark.parametrize("unit, scale", [("mm", 1), ("m", 0.001)])
def test_step_units_axis_and_names(tmp_path, unit, scale):
    def scaled(*values):
        return tuple(v * scale for v in values)

    boxes = [
        ("tank", scaled(100, 200, 300), [(0, 0, 0), scaled(1000, 0, 0)]),
        ("skid", scaled(2000, 500, 50), [scaled(0, 0, -50)]),
    ]
    # The accent checks a path that cascadio itself cannot open on Windows.
    parts = part_bounds(load_mesh(write_step(tmp_path / "plán.step", boxes, unit)))
    assert set(parts) == {"tank", "tank_1", "skid"}
    np.testing.assert_allclose(parts["tank"], BOX_IN_METRES, atol=1e-6)
    np.testing.assert_allclose(parts["tank_1"], [[1, 0, -0.2], [1.1, 0.3, 0]], atol=1e-6)
    np.testing.assert_allclose(parts["skid"], [[0, -0.05, -0.5], [2, 0, 0]], atol=1e-6)


def test_step_rejects_units_and_garbage(tmp_path):
    path = tmp_path / "bad.stp"
    path.write_text("hello")
    with pytest.raises(ValueError, match="states its own units"):
        load_mesh(path, units="mm")
    with pytest.raises(ValueError, match="not a valid STEP file"):
        load_mesh(path)


@pytest.mark.parametrize("suffix", ["stl", "ply", "obj"])
def test_unitless_formats_are_z_up_millimetres(tmp_path, suffix):
    path = tmp_path / f"tank.{suffix}"
    BOX.export(path)
    parts = part_bounds(load_mesh(path))
    assert set(parts) == {"tank"}
    np.testing.assert_allclose(parts["tank"], BOX_IN_METRES, atol=1e-6)
    inches = part_bounds(load_mesh(path, units="in"))["tank"]
    np.testing.assert_allclose(inches, np.multiply(BOX_IN_METRES, 25.4), atol=1e-5)


def test_glb_is_left_as_it_is(tmp_path):
    scene = trimesh.Scene()
    turn = trimesh.transformations.rotation_matrix(np.pi / 4, [0, 1, 0], [5, 0, 0])
    scene.add_geometry(trimesh.creation.box(), node_name="pump 1", geom_name="g")
    scene.graph.update(frame_to="rotor", frame_from="pump 1", matrix=turn, geometry="g")
    path = tmp_path / "model.glb"
    path.write_bytes(scene.export(file_type="glb"))
    parts, expected = part_bounds(load_mesh(path)), part_bounds(scene)
    assert set(parts) == {"pump 1", "rotor"}
    for name in parts:
        np.testing.assert_allclose(parts[name], expected[name], atol=1e-6)


FACES = "v {0} 0 0\nv {1} 0 0\nv {0} 1 0\nv {0} 0 1\n"


@pytest.mark.parametrize("keyword", ["o", "g"])
def test_obj_objects_or_groups_become_parts(tmp_path, keyword):
    path = tmp_path / "model.obj"
    path.write_text(
        f"{keyword} pump\n{FACES.format(0, 1)}usemtl a\nf 1 2 3\nusemtl b\nf 1 2 4\n"
        f"{keyword} motor\n{FACES.format(5, 6)}usemtl a\nf 5 6 7\nf 5 6 8\n"
    )
    parts = part_bounds(load_mesh(path, units="m"))
    assert set(parts) == {"pump", "motor"}
    np.testing.assert_allclose(parts["motor"], [[5, 0, -1], [6, 1, 0]], atol=1e-6)


def test_a_file_called_world(tmp_path):
    """trimesh calls its root frame "world", which must not swallow the part."""
    BOX.export(tmp_path / "world.stl")
    parts = part_bounds(load_mesh(tmp_path / "world.stl"))
    np.testing.assert_allclose(next(iter(parts.values())), BOX_IN_METRES, atol=1e-6)


@pytest.mark.parametrize("name", ["bad.stl", "bad.obj", "bad.ply", "bad.glb", "bad.gltf"])
def test_damaged_files(tmp_path, name):
    path = tmp_path / name
    path.write_text("hello")
    with pytest.raises(ValueError, match=name):
        load_mesh(path)


def test_step_reader_placeholder_names_become_file_names(tmp_path):
    scene = trimesh.Scene()
    for name in ("=>[0:1:1:3]", "=>[0:1:1:2]", "bracket_1"):
        scene.add_geometry(trimesh.creation.box(), node_name=name, geom_name=name)
    path = tmp_path / "bracket.glb"
    path.write_bytes(scene.export(file_type="glb"))
    assert sorted(load_mesh(path).graph.nodes_geometry) == ["bracket_1", "bracket_2", "bracket_3"]


def test_obj_relative_indices_count_each_kind_separately(tmp_path):
    corners = "v {0} 0 0\nv {1} 0 0\nv {0} 1 0\nvt 0 0\nvt 1 0\nvn 0 0 1\n"
    face = "f -3/-2/-1 -2/-1/-1 \\\n-1/-2/-1\n"
    path = tmp_path / "model.obj"
    path.write_text(f"o a\n{corners.format(0, 1)}{face}o b\n{corners.format(5, 6)}{face}")
    scene = load_mesh(path, units="m")
    for name, x in (("a", 0), ("b", 5)):
        mesh = scene.geometry[scene.graph[name][1]]
        assert mesh.bounds.tolist() == [[x, 0, 0], [x + 1, 1, 0]]
        assert sorted(mesh.visual.uv.tolist()) == [[0, 0], [0, 0], [1, 0]]


def test_corners_already_rounded_in_the_file_give_a_warning(tmp_path, capsys):
    box = trimesh.creation.box(bounds=[[5e5, 6e6, 0], [5e5 + 0.1, 6e6 + 0.2, 0.3]])
    box.export(tmp_path / "far.stl")  # binary STL is 32-bit
    load_mesh(tmp_path / "far.stl", units="m")
    assert "warning: far.stl: corners may be rounded to 0.5 m" in capsys.readouterr().err
    box.export(tmp_path / "far.obj", digits=6)
    load_mesh(tmp_path / "far.obj", units="m")
    assert capsys.readouterr().err == ""


def test_3mf_unit_can_be_overridden(tmp_path):
    path = tmp_path / "tank.3mf"
    path.write_bytes(trimesh.Scene({"tank": BOX}).export(file_type="3mf"))
    np.testing.assert_allclose(
        part_bounds(load_mesh(path, units="cm"))["tank"],
        np.multiply(BOX_IN_METRES, 10),
        atol=1e-6,
    )


def test_iges_names_and_units(tmp_path):
    path = write_iges(tmp_path / "tank.igs", corners(100, 200, 300), 2, "MM")
    parts = part_bounds(load_mesh(path))
    assert set(parts) == {"tank"}
    np.testing.assert_allclose(parts["tank"], BOX_IN_METRES, atol=1e-6)
    with pytest.raises(ValueError, match="states its own units"):
        load_mesh(path, units="mm")
