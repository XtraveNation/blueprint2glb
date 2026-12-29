import io
import json

import numpy as np
import pytest
import trimesh
from cases import corners, write_iges
from PIL import Image
from step_fixture import refer_to, write_step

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


TRIANGLE = "v 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 0 1\nusemtl m\nf 1/1 2/2 3/3\n"


def exported_textures(scene):
    scene = trimesh.load_scene(io.BytesIO(scene.export(file_type="glb")), file_type="glb")
    return [mesh.visual.material.baseColorTexture for mesh in scene.geometry.values()]


@pytest.fixture
def model(tmp_path):
    """A folder with a texture in it, and a private image beside it."""
    (tmp_path / "in" / "tex").mkdir(parents=True)
    Image.new("RGB", (8, 8), (200, 0, 0)).save(tmp_path / "in" / "tex" / "red.png")
    Image.new("RGB", (16, 16)).save(tmp_path / "private.png")
    return tmp_path / "in" / "a.obj"


@pytest.mark.parametrize("name", ["tex/red.png", r"tex\red.png"])
def test_a_texture_in_the_folder_is_kept(model, name):
    model.with_suffix(".mtl").write_text(f"newmtl m\nmap_Kd {name}\n")
    model.write_text("mtllib a.mtl\n" + TRIANGLE)
    (texture,) = exported_textures(load_mesh(model))
    assert texture.size == (8, 8)


def outside(folder):
    private = folder.parent / "private.png"
    return ["../private.png", r"..\private.png", "tex/../../private.png", str(private)]


@pytest.mark.parametrize("index", range(4))
def test_files_outside_the_folder_are_not_read(model, capsys, index):
    name = outside(model.parent)[index]
    model.with_suffix(".mtl").write_text(f"newmtl m\nmap_Kd {name}\n")
    model.write_text("mtllib a.mtl\n" + TRIANGLE)
    assert exported_textures(load_mesh(model)) == [None]
    assert "private.png, not found in its folder" in capsys.readouterr().err

    mesh = trimesh.load_mesh(io.StringIO(TRIANGLE), file_type="obj")
    mesh.visual.material = trimesh.visual.material.PBRMaterial(
        baseColorTexture=Image.new("RGB", (4, 4))
    )
    files = trimesh.Scene(mesh).export(file_type="gltf")
    tree = json.loads(files["model.gltf"])
    tree["images"] = [{"uri": name}]
    files["model.gltf"] = json.dumps(tree).encode()
    for file, data in files.items():
        (model.parent / file).write_bytes(data)
    assert exported_textures(load_mesh(model.parent / "model.gltf")) == [None]


def test_a_network_path_is_not_even_looked_up(model, monkeypatch):
    """Windows would sign in to that computer."""
    asked = []
    absolute = trimesh.resolvers.FilePathResolver.absolute
    monkeypatch.setattr(
        trimesh.resolvers.FilePathResolver,
        "absolute",
        lambda self, name: asked.append(name) or absolute(self, name),
    )
    model.write_text(r"mtllib \\evil.example\share\a.mtl" + "\n" + TRIANGLE)
    load_mesh(model)
    assert set(asked) == {"a.mtl"}


def test_a_link_out_of_the_folder_is_not_followed(model):
    link = model.parent / "link.png"
    try:
        link.symlink_to(model.parent.parent / "private.png")
    except OSError:
        pytest.skip("this account may not create links")
    model.with_suffix(".mtl").write_text("newmtl m\nmap_Kd link.png\n")
    model.write_text("mtllib a.mtl\n" + TRIANGLE)
    assert exported_textures(load_mesh(model)) == [None]


def test_postscript_textures_are_not_run(model):
    (model.parent / "a.eps").write_bytes(b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 9 9\n")
    model.with_suffix(".mtl").write_text("newmtl m\nmap_Kd a.eps\n")
    model.write_text("mtllib a.mtl\n" + TRIANGLE)
    assert exported_textures(load_mesh(model)) == [None]


def test_step_files_do_not_open_others(tmp_path, capfd):
    other = write_step(tmp_path / "other.step", [("secret", (9, 9, 9), [(0, 0, 0)])])
    path = refer_to(write_step(tmp_path / "a.step", [("tank", (1, 2, 3), [(0, 0, 0)])]), other)
    assert set(load_mesh(path).graph.nodes_geometry) == {"tank"}
    said = capfd.readouterr()
    assert "other.step. Parts in them are missing" in said.err
    assert "secret" not in said.out + said.err


def test_vertex_colours_are_linear_and_not_metal(tmp_path):
    box = BOX.copy()
    box.visual.vertex_colors = [255, 128, 0, 255]
    box.export(tmp_path / "a.ply")
    data = load_mesh(tmp_path / "a.ply").export(file_type="glb")
    assert b'"metallicFactor":0.2' in data
    (mesh,) = trimesh.load_scene(io.BytesIO(data), file_type="glb").geometry.values()
    colors = mesh.visual.vertex_attributes["color"]
    assert np.unique(colors, axis=0).tolist() == [[255, 55, 0, 255]]  # 128 is 21.6 % of the light


@pytest.mark.parametrize("encoding", ["ascii", "binary_little_endian"])
def test_concave_ply_faces_with_colours(tmp_path, encoding):
    """Two arrow heads of 1 m2, one starting at its notch. As a fan, the other would cover 3 m2."""
    points = [(0, 2), (1, 1), (0, 0), (2, 1)]
    faces = [(0, 1, 2, 3), (1, 2, 3, 0)]
    head = (
        f"ply\nformat {encoding} 1.0\nelement vertex 4\nproperty float x\nproperty float y\n"
        "property float z\nproperty uchar red\nproperty uchar green\nproperty uchar blue\n"
        "element face 2\nproperty list uchar int vertex_indices\nend_header\n"
    )
    if encoding == "ascii":
        rows = [f"{x} {y} 0 255 0 0" for x, y in points]
        rows += [" ".join(map(str, (len(f), *f))) for f in faces]
        body = ("\n".join(rows) + "\n").encode()
    else:
        body = b"".join(np.array([x, y, 0], "<f4").tobytes() + b"\xff\0\0" for x, y in points)
        body += b"".join(bytes([len(f)]) + np.array(f, "<i4").tobytes() for f in faces)
    (tmp_path / "a.ply").write_bytes(head.encode() + body)
    (mesh,) = load_mesh(tmp_path / "a.ply", units="m").geometry.values()
    assert mesh.area == pytest.approx(2)
    assert mesh.visual.vertex_attributes["color"][0].tolist() == [255, 0, 0, 255]
