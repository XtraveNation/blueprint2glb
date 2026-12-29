import io
import json
from pathlib import Path

import numpy as np
import pytest
import trimesh

from blueprint2glb.cli import main

EXAMPLES = Path(__file__).parent.parent / "examples"


def run(capsys, *args):
    code = main(["convert", *map(str, args)])
    return code, capsys.readouterr()


def test_dxf_writes_model_manifest_viewer_and_spec(tmp_path, capsys):
    out = tmp_path / "new" / "out"
    code, printed = run(capsys, EXAMPLES / "tank_skid.dxf", "-o", out)
    assert code == 0
    assert "wrote" in printed.out
    assert {p.name for p in out.iterdir()} >= {
        "tank_skid.glb",
        "manifest.json",
        "index.html",
        "tank_skid.spec.json",
    }
    manifest = json.loads((out / "manifest.json").read_text())
    assert (manifest["model"], manifest["units"], manifest["up"]) == ("tank_skid.glb", "m", "y")
    parts = {p["name"]: p for p in manifest["parts"]}
    assert parts["SKID_1"]["max"] == [4, 0.15, 0]
    scene = trimesh.load_scene(out / "tank_skid.glb")
    assert set(scene.graph.nodes_geometry) == set(parts)

    # The written spec converts back to the same model.
    assert run(capsys, out / "tank_skid.spec.json", "-o", tmp_path / "again")[0] == 0
    again = json.loads((tmp_path / "again" / "manifest.json").read_text())
    assert again["parts"] == manifest["parts"]


def test_units_and_height_options(tmp_path, capsys):
    options = ("--units", "in", "--height", "5")
    assert run(capsys, EXAMPLES / "tank_skid.dxf", "-o", tmp_path, *options)[0] == 0
    parts = json.loads((tmp_path / "manifest.json").read_text())["parts"]
    skid = next(p for p in parts if p["name"] == "SKID_1")
    np.testing.assert_allclose(skid["max"], [4000 * 0.0254, 150 * 0.0254, 0], atol=1e-6)


def test_layer_options(tmp_path, capsys):
    options = ("--layers", "tank", "pump", "--skip-layers", "PUMP")
    assert run(capsys, EXAMPLES / "tank_skid.dxf", "-o", tmp_path, *options)[0] == 0
    parts = json.loads((tmp_path / "manifest.json").read_text())["parts"]
    assert [p["name"] for p in parts] == ["TANK_1"]
    assert main(["layers", str(EXAMPLES / "tank_skid.dxf")]) == 0
    assert "TANK: 1 CIRCLE" in capsys.readouterr().out


@pytest.mark.parametrize(
    "options", [("--height", "5"), ("--walls",), ("--layers", "a"), ("--skip-layers", "a")]
)
def test_dxf_options_are_rejected_for_other_input(tmp_path, capsys, options):
    code, printed = run(capsys, EXAMPLES / "skid.spec.json", "-o", tmp_path, *options)
    assert code == 1
    assert f"{options[0]} only applies to DXF" in printed.err


def test_manifest_bounds_of_a_rotated_part(tmp_path, capsys):
    scene = trimesh.Scene()
    turn = trimesh.transformations.rotation_matrix(np.pi / 4, [0, 1, 0])
    scene.add_geometry(trimesh.creation.box(), node_name="cube", transform=turn)
    (tmp_path / "in.glb").write_bytes(scene.export(file_type="glb"))
    assert run(capsys, tmp_path / "in.glb", "-o", tmp_path / "out")[0] == 0
    (part,) = json.loads((tmp_path / "out" / "manifest.json").read_text())["parts"]
    np.testing.assert_allclose(part["max"], [0.5**0.5, 0.5, 0.5**0.5], atol=1e-5)


@pytest.mark.parametrize(
    "name, content, message",
    [
        ("a.txt", "x", "unsupported file type: .txt"),
        ("missing.dxf", None, "no such file"),
        ("a.json", '{"parts": []}', "non-empty 'parts'"),
        ("a.json", "{", "Expecting property name"),
        ("a.dxf", "hello", "could not read a.dxf"),
        ("a.stl", "hello", "no surfaces"),
    ],
)
def test_errors_are_printed_without_a_traceback(tmp_path, capsys, name, content, message):
    if content is not None:
        (tmp_path / name).write_text(content)
    code, printed = run(capsys, tmp_path / name, "-o", tmp_path / "out")
    assert code == 1
    assert printed.err.startswith("error: ")
    assert message in printed.err


def test_input_is_not_overwritten(tmp_path, capsys):
    """Converting a GLB into its own folder must fail rather than replace the source."""
    source = tmp_path / "skid.glb"
    trimesh.creation.box().export(source)
    before = source.read_bytes()
    code, _ = run(capsys, source, "-o", tmp_path)
    assert code == 1
    assert source.read_bytes() == before


def test_far_away_models_are_moved_and_keep_their_layout(tmp_path, capsys):
    x, y = 500_000, 6_000_000
    parts = [
        {"name": "a", "type": "box", "center": [x + 0.05, y + 0.1, 0.15], "size": [0.1, 0.2, 0.3]},
        {"name": "b", "type": "box", "center": [x + 3.05, y + 0.1, 0.15], "size": [0.1, 0.2, 0.3]},
    ]
    (tmp_path / "far.json").write_text(json.dumps({"units": "m", "parts": parts}))
    code, printed = run(capsys, tmp_path / "far.json", "-o", tmp_path)
    assert code == 0
    assert "note: far: moved by -500000.0, -6000000.0 m in plan and 0.0 m up" in printed.err
    assert json.loads((tmp_path / "manifest.json").read_text())["origin"] == [x, 0, -y]
    scene = trimesh.load_scene(tmp_path / "far.glb")
    np.testing.assert_allclose(scene.bounds, [[0, 0, -0.2], [3.1, 0.3, 0]], atol=1e-5)


def test_names_the_console_cannot_show(tmp_path, monkeypatch):
    trimesh.creation.box().export(tmp_path / "图纸.stl")
    console = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    monkeypatch.setattr("sys.stdout", console)
    assert main(["convert", str(tmp_path / "图纸.stl"), "-o", str(tmp_path / "out")]) == 0
