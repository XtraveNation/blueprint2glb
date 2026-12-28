import shutil
import subprocess
from pathlib import Path

import ezdxf
import numpy as np
import pytest
from ezdxf.addons import odafc

from blueprint2glb.ingest.dxf import load_dxf
from blueprint2glb.spec import build_scene

EXAMPLE = Path(__file__).parent.parent / "examples" / "tank_skid.dxf"


def rect(x, y, w, h):
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]


@pytest.fixture
def drawing(tmp_path):
    """A blank drawing in mm, with load(...) to save it and read it back."""
    doc = ezdxf.new(units=ezdxf.units.MM)
    path = tmp_path / "plan.dxf"

    def load(**options):
        doc.saveas(path)
        return load_dxf(path, **options)

    doc.load = load
    return doc


def solids(spec):
    scene = build_scene(spec)
    return {name: scene.geometry[name] for name in scene.graph.nodes_geometry}


def test_example_skid(capsys):
    spec = load_dxf(EXAMPLE)
    parts = solids(spec)
    assert set(parts) == {"SKID_1", "TANK_1", "PUMP_1", "PUMP_2", "PUMP_3", "PUMP_4"}
    np.testing.assert_allclose(parts["SKID_1"].bounds, [[0, 0, -2], [4, 0.15, 0]], atol=1e-6)
    np.testing.assert_allclose(
        parts["TANK_1"].bounds, [[0.35, 0.15, -1.75], [1.85, 2.35, -0.25]], atol=1e-6
    )
    assert len(spec["parts"][0]["holes"]) == 4
    assert "not converted: 1 LINE" in capsys.readouterr().err


def test_height_is_thickness_then_argument_then_one_metre(drawing):
    space = drawing.modelspace()
    space.add_circle((0, 0), 5, dxfattribs={"layer": "A", "thickness": 7})
    space.add_circle((50, 0), 5, dxfattribs={"layer": "B"})
    assert [p["height"] for p in drawing.load()["parts"]] == [7, 1000]
    assert [p["height"] for p in drawing.load(height=20)["parts"]] == [7, 20]
    with pytest.raises(ValueError, match="height must be positive"):
        drawing.load(height=-1)


def test_negative_thickness_extrudes_down(drawing):
    drawing.modelspace().add_circle((0, 0, 100), 5, dxfattribs={"thickness": -40})
    assert drawing.load()["parts"][0]["center"] == [0, 0, 80]


def test_nesting_alternates_solid_and_hole_within_a_layer(drawing):
    space = drawing.modelspace()
    for inset in (0, 10, 20):
        size = 100 - 2 * inset
        space.add_lwpolyline(rect(inset, inset, size, size), close=True, dxfattribs={"layer": "A"})
    space.add_circle((50, 50), 5, dxfattribs={"layer": "B"})
    spec = drawing.load(height=1)
    parts = solids(spec)
    assert set(parts) == {"A_1", "A_2", "B_1"}
    volumes = sorted(parts[n].volume * 1e9 for n in ("A_1", "A_2"))
    assert volumes == pytest.approx([60**2, 100**2 - 80**2])


def test_concentric_circles_make_a_ring(drawing):
    for radius in (10, 8):
        drawing.modelspace().add_circle((0, 0), radius)
    (part,) = drawing.load()["parts"]
    assert part["type"] == "extrude"
    assert len(part["holes"]) == 1


def test_duplicate_outlines_make_one_part(drawing):
    for _ in range(2):
        drawing.modelspace().add_lwpolyline(rect(0, 0, 10, 10), close=True)
    assert len(drawing.load()["parts"]) == 1


def test_outline_closed_by_repeating_the_first_point(drawing):
    points = rect(0, 0, 10, 10)
    drawing.modelspace().add_lwpolyline([*points, points[0]])
    assert len(drawing.load()["parts"]) == 1


def test_block_inserts_are_scaled_rotated_mirrored_and_nested(drawing):
    inner = drawing.blocks.new("INNER")
    inner.add_lwpolyline(rect(10, 0, 20, 10), close=True, dxfattribs={"thickness": 5})
    outer = drawing.blocks.new("OUTER")
    outer.add_blockref("INNER", (0, 0))
    space = drawing.modelspace()
    scale = {"xscale": 2, "yscale": 2, "zscale": 2, "rotation": 90}
    space.add_blockref("OUTER", (100, 0, 50), dxfattribs={"layer": "PUMP", **scale})
    space.add_blockref("OUTER", (0, 0), dxfattribs={"layer": "FLIP", "xscale": -1})
    parts = solids(drawing.load())
    # x 10..30, y 0..10 doubled, turned 90 degrees and moved to (100, 0, 50); height 5 doubled.
    np.testing.assert_allclose(
        parts["PUMP_1"].bounds * 1000, [[80, 50, -60], [100, 60, -20]], atol=1e-6
    )
    np.testing.assert_allclose(
        parts["FLIP_1"].bounds * 1000, [[-30, 0, -10], [-10, 5, 0]], atol=1e-6
    )


def test_mirrored_circle_keeps_its_place(drawing):
    block = drawing.blocks.new("B")
    block.add_circle((10, 5, 3), 2, dxfattribs={"thickness": 4})
    drawing.modelspace().add_blockref("B", (0, 0), dxfattribs={"xscale": -1})
    assert drawing.load()["parts"][0]["center"] == [-10, 5, 5]


def test_insert_array_and_stretched_circle(drawing):
    drawing.blocks.new("B").add_circle((0, 0), 1)
    grid = {"row_count": 2, "column_count": 3, "row_spacing": 10, "column_spacing": 10}
    space = drawing.modelspace()
    space.add_blockref("B", (0, 0), dxfattribs={"layer": "GRID", **grid})
    space.add_blockref("B", (100, 0), dxfattribs={"layer": "OVAL", "xscale": 3})
    parts = solids(drawing.load())
    assert len(parts) == 7
    np.testing.assert_allclose(np.ptp(parts["OVAL_1"].bounds, axis=0), [0.006, 1, 0.002], rtol=0.01)


def test_curved_outlines(drawing):
    space = drawing.modelspace()
    space.add_ellipse((0, 0), (10, 0), 0.5, dxfattribs={"layer": "E"})
    space.add_lwpolyline(
        [(0, 0, 1), (10, 0, 1)], format="xyb", close=True, dxfattribs={"layer": "P"}
    )
    space.add_polyline2d(rect(0, 0, 5, 5), close=True, dxfattribs={"layer": "OLD"})
    space.add_spline([(0, 0), (9, 0), (9, 9), (0, 9), (0, 0)], dxfattribs={"layer": "S"})
    parts = solids(drawing.load(height=1))
    assert parts["E_1"].volume * 1e9 == pytest.approx(np.pi * 50, rel=0.01)
    assert parts["P_1"].volume * 1e9 == pytest.approx(np.pi * 25, rel=0.01)
    assert parts["S_1"].volume * 1e9 > 81  # bulges out past its fit points
    assert parts["OLD_1"].volume * 1e9 == pytest.approx(25)


def test_hidden_layers_and_unusable_entities_are_reported(drawing, capsys):
    drawing.layers.add("OFF").off()
    space = drawing.modelspace()
    space.add_circle((0, 0), 1)
    space.add_circle((0, 0), 5, dxfattribs={"layer": "OFF"})
    space.add_lwpolyline([(0, 0), (1, 1), (1, 0), (0, 1)], close=True)
    space.add_lwpolyline(rect(0, 0, 5, 5))
    space.add_circle((0, 0), 5, dxfattribs={"extrusion": (1, 0, 0)})
    assert len(drawing.load()["parts"]) == 1
    note = capsys.readouterr().err
    for text in (
        "on hidden layers",
        "self-intersecting LWPOLYLINE",
        "open LWPOLYLINE",
        "tilted CIRCLE",
    ):
        assert f"1 {text}" in note


def test_units(drawing):
    drawing.modelspace().add_circle((0, 0), 1)
    assert drawing.load()["units"] == "mm"
    assert drawing.load(units="ft")["units"] == "ft"
    drawing.header["$INSUNITS"] = 0
    with pytest.raises(ValueError, match="states no units; pass --units"):
        drawing.load()
    drawing.header["$INSUNITS"] = 3
    with pytest.raises(ValueError, match=r"unsupported units \(\$INSUNITS=3\)"):
        drawing.load()
    assert drawing.load(units="in")["units"] == "in"


def test_nothing_to_extrude(drawing):
    drawing.modelspace().add_line((0, 0), (1, 1))
    with pytest.raises(ValueError, match=r"no closed polylines or circles.*found 1 LINE"):
        drawing.load()


def test_not_a_dxf(tmp_path):
    path = tmp_path / "bad.dxf"
    path.write_text("hello")
    with pytest.raises(ValueError, match="could not read bad.dxf"):
        load_dxf(path)


def no_oda(path):
    raise odafc.ODAFCNotInstalledError


def test_dwg_without_a_converter(tmp_path, monkeypatch):
    monkeypatch.setattr(odafc, "readfile", no_oda)
    monkeypatch.setattr(shutil, "which", lambda name: None)
    path = tmp_path / "plan.dwg"
    path.write_bytes(b"AC1032")
    with pytest.raises(RuntimeError, match="save the drawing as DXF"):
        load_dxf(path)


def test_dwg_through_dwg2dxf(tmp_path, monkeypatch):
    """The converter is faked: this checks how it is called, not LibreDWG itself."""
    monkeypatch.setattr(odafc, "readfile", no_oda)
    monkeypatch.setattr(shutil, "which", lambda name: f"/bin/{name}")

    def run(command, **options):
        assert command[:2] == ["/bin/dwg2dxf", "-o"]
        assert not options.get("shell")
        assert "$(oops)" not in " ".join(command)
        shutil.copyfile(EXAMPLE, command[2])
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(subprocess, "run", run)
    path = tmp_path / "$(oops).dwg"
    path.write_bytes(b"AC1032")
    assert len(load_dxf(path)["parts"]) == 6
