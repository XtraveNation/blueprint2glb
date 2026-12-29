import shutil
import subprocess
from pathlib import Path

import ezdxf
import numpy as np
import pytest
from ezdxf.addons import odafc

from blueprint2glb.ingest.dxf import list_layers, load_dxf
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


def test_loose_pieces_join_into_outlines(drawing, capsys):
    space = drawing.modelspace()
    space.add_lwpolyline([(0, 0), (100, 0), (100, 50)])
    space.add_line((0, 0), (0, 50))
    space.add_line((0, 50), (0, 0))  # drawn twice
    space.add_arc((50, 50), 50, 0, 180)
    space.add_lwpolyline([(40, 20), (60, 20), (60, 40), (40, 40), (40, 20.01)])  # a hole
    space.add_line((300, 0), (400, 0))  # leads nowhere
    (part,) = drawing.load(height=1)["parts"]
    (solid,) = solids({"units": "mm", "parts": [part]}).values()
    area = 100 * 50 + np.pi * 50**2 / 2 - 20 * 20
    assert solid.volume * 1e9 == pytest.approx(area, rel=1e-3)
    assert "not converted: 1 LINE\n" in capsys.readouterr().err


def test_loose_pieces_that_do_not_make_an_outline(drawing):
    space = drawing.modelspace()
    corners = rect(0, 0, 100, 100)
    for start, end in zip(corners, corners[1:] + corners[:1], strict=True):
        space.add_line(start, end)
    drawing.load(height=1)
    space.add_line((0, 0), (100, 100))  # now it is unclear which side is the outline
    space.add_line((200, 0), (300, 0))
    space.add_line((300, 0), (200, 0.5))  # a gap of 0.5 mm is not a near miss
    space.add_line((200, 0.7), (200.01, 0.7))
    with pytest.raises(ValueError, match="found 8 LINE"):
        drawing.load(height=1)


def test_loose_pieces_on_different_layers_stay_apart(drawing):
    space = drawing.modelspace()
    space.add_arc((0, 0), 5, 0, 180, dxfattribs={"layer": "A"})
    space.add_line((-5, 0), (5, 0), dxfattribs={"layer": "B"})
    with pytest.raises(ValueError, match="found 1 ARC, 1 LINE"):
        drawing.load()


def add_lines(space, layer, *segments):
    for start, end in segments:
        space.add_line(start, end, dxfattribs={"layer": layer})


def add_room(space, layer="WALL", origin=(0, 0)):
    """A 4 x 3 m room with 100 mm walls and a 900 mm door in the bottom one."""
    x, y = origin
    corners = [
        ((0, 0), (1000, 0)),
        ((1900, 0), (4000, 0)),
        ((4000, 0), (4000, 3000)),
        ((4000, 3000), (0, 3000)),
        ((0, 3000), (0, 0)),
        ((100, 100), (1000, 100)),
        ((1900, 100), (3900, 100)),
        ((3900, 100), (3900, 2900)),
        ((3900, 2900), (100, 2900)),
        ((100, 2900), (100, 100)),
        ((1000, 0), (1000, 100)),
        ((1900, 0), (1900, 100)),
    ]
    add_lines(space, layer, *(((a + x, b + y), (c + x, d + y)) for (a, b), (c, d) in corners))


ROOM_AREA = 4 * 3 - 3.8 * 2.8 - 0.9 * 0.1


def test_walls_of_a_room_with_a_door(drawing):
    space = drawing.modelspace()
    add_room(space)
    space.add_lwpolyline(rect(-500, -500, 5000, 4000), close=True)  # a footprint: not a wall
    (wall,) = solids(drawing.load(walls=True)).values()
    # Every corner is closed, and only the door is open.
    assert wall.volume == pytest.approx(ROOM_AREA * 2.4)
    np.testing.assert_allclose(wall.bounds, [[0, 0, -3], [4, 2.4, 0]], atol=1e-6)
    (wall,) = solids(drawing.load(walls=True, height=3000)).values()
    assert wall.volume == pytest.approx(ROOM_AREA * 3)


def test_walls_in_a_rotated_block_at_survey_coordinates(drawing):
    add_room(drawing.blocks.new("ROOM"), layer="0")
    place = {"layer": "HOUSE", "rotation": 30}
    drawing.modelspace().add_blockref("ROOM", (5e8, 6e9), dxfattribs=place)
    parts = solids(drawing.load(walls=True))
    assert set(parts) == {"HOUSE_1"}
    assert parts["HOUSE_1"].volume == pytest.approx(ROOM_AREA * 2.4, rel=1e-3)


def test_wall_corner_from_open_polylines(drawing):
    space = drawing.modelspace()
    space.add_lwpolyline([(0, 2000), (0, 0), (2000, 0)])
    space.add_lwpolyline([(200, 2000), (200, 200), (2000, 200)])
    (wall,) = solids(drawing.load(walls=True)).values()
    assert wall.volume == pytest.approx((2 * 0.2 + 1.8 * 0.2) * 2.4)


def test_wall_joining_another_leaves_no_gap(drawing):
    """The upper face of the long wall is broken where the other wall meets it."""
    add_lines(
        drawing.modelspace(),
        "WALL",
        ((0, 0), (4000, 0)),
        ((0, 100), (1000, 100)),
        ((1100, 100), (4000, 100)),
        ((1000, 100), (1000, 2000)),
        ((1100, 100), (1100, 2000)),
    )
    (wall,) = solids(drawing.load(walls=True)).values()
    assert wall.volume == pytest.approx((4 * 0.1 + 1.9 * 0.1) * 2.4)


def test_each_wall_face_is_used_once(drawing, capsys):
    """A third line within reach of an already matched pair adds nothing."""
    lines = [((0, y), (3000, y)) for y in (0, 100, 350)]
    add_lines(drawing.modelspace(), "WALL", *lines)
    (wall,) = solids(drawing.load(walls=True)).values()
    assert wall.volume == pytest.approx(3 * 0.1 * 2.4)
    assert "1 lines without a parallel partner" in capsys.readouterr().err


@pytest.mark.parametrize("mirror", [1, -1])
@pytest.mark.parametrize("start", [0, 200, 300])
def test_curved_wall_meets_straight_walls(drawing, start, mirror):
    """A quarter circle that runs on in a straight wall, anywhere on the circle."""
    block = drawing.blocks.new("B")
    for radius in (1000, 1100):
        block.add_arc((0, 0), radius, 0, 90)
        block.add_line((0, radius), (-2000, radius))
    place = {"rotation": start, "xscale": mirror}
    drawing.modelspace().add_blockref("B", (5e6, 0), dxfattribs=place)
    (wall,) = solids(drawing.load(walls=True)).values()
    area = np.pi / 4 * (1.1**2 - 1**2) + 2 * 0.1
    assert wall.volume == pytest.approx(area * 2.4, rel=0.002)


def test_curved_wall_with_a_door(drawing):
    for radius in (3000, 3100):
        for angles in ((20, 180), (180, 0)):
            drawing.modelspace().add_arc((0, 0), radius, *angles)
    (wall,) = solids(drawing.load(walls=True)).values()
    area = np.pi * (3.1**2 - 3**2) * 340 / 360
    assert wall.volume == pytest.approx(area * 2.4, rel=0.002)


@pytest.mark.parametrize("old", [False, True])
def test_wide_polylines_are_walls(drawing, old):
    """Drawn along the middle of the wall. Corners are square and a closed one is a ring."""
    space = drawing.modelspace()
    ring = rect(0, 0, 4000, 3000)
    corner = [(6000, 1000), (6000, 0), (8000, 0)]
    for layer, points, close in (("RING", ring, True), ("CORNER", corner, False)):
        if old:
            line = space.add_polyline2d(points, close=close, dxfattribs={"layer": layer})
            line.dxf.default_start_width = line.dxf.default_end_width = 100
        else:
            points = [(x, y, 100, 100) for x, y in points]
            space.add_lwpolyline(points, close=close, dxfattribs={"layer": layer})
    space.add_lwpolyline([(0, 9000, 100, 0), (500, 9000)], dxfattribs={"layer": "ARROW"})
    parts = solids(drawing.load(walls=True))
    assert set(parts) == {"RING_1", "CORNER_1"}
    assert parts["RING_1"].volume == pytest.approx((4.1 * 3.1 - 3.9 * 2.9) * 2.4)
    assert parts["CORNER_1"].volume == pytest.approx((2.05 + 0.95) * 0.1 * 2.4)


def test_unrelated_lines_are_not_walls(drawing):
    space = drawing.modelspace()
    add_lines(
        space,
        "WALL",
        ((0, 0), (3000, 0)),
        ((0, 1000), (3000, 1000)),  # too far away
        ((0, 1010), (3000, 1010)),  # too close
        ((3100, 200), (6000, 200)),  # no overlap
        ((0, -200), (3000, -400)),  # not parallel
    )
    add_lines(space, "OTHER", ((0, 100), (3000, 100)))  # another layer
    with pytest.raises(ValueError, match="no parallel lines 50 to 400 mm apart"):
        drawing.load(walls=True)


def test_layer_selection(drawing):
    space = drawing.modelspace()
    for x, layer in enumerate(("Wall", "Wall-Low", "NOTES")):
        space.add_circle((x * 10, 0), 1, dxfattribs={"layer": layer})
    drawing.blocks.new("B").add_circle((0, 0), 1)
    space.add_blockref("B", (90, 0), dxfattribs={"layer": "PUMP"})

    def names(**options):
        return {p["name"] for p in drawing.load(**options)["parts"]}

    assert names(layers=["*wall*", "pump"]) == {"Wall_1", "Wall-Low_1", "PUMP_1"}
    assert names(skip_layers=["notes", "PUMP"]) == {"Wall_1", "Wall-Low_1"}
    assert names(layers=["*wall*"], skip_layers=["*low"]) == {"Wall_1"}
    with pytest.raises(ValueError, match="layer selection leaves nothing"):
        names(layers=["roof"])


def test_list_layers(drawing, tmp_path):
    drawing.blocks.new("B").add_circle((0, 0), 1)
    drawing.modelspace().add_blockref("B", (0, 0), dxfattribs={"layer": "PUMP"})
    add_lines(drawing.modelspace(), "WALL", ((0, 0), (1, 0)), ((0, 1), (1, 1)))
    drawing.saveas(tmp_path / "plan.dxf")
    layers = list_layers(tmp_path / "plan.dxf")
    assert layers == {"PUMP": {"CIRCLE": 1}, "WALL": {"LINE": 2}}


@pytest.mark.parametrize("header", ["", "0 SECTION 2 HEADER 9 $ACADVER 1 AC1015 0 ENDSEC "])
@pytest.mark.parametrize("markers", [("", ""), ("100 AcDbEntity ", "100 AcDbPolyline ")])
def test_polyline_from_a_simple_exporter(tmp_path, header, markers):
    """Without a version, or without the subclass markers that belong to it."""
    text = (
        f"{header}0 SECTION 2 ENTITIES 0 LWPOLYLINE {markers[0]}8 PLATE {markers[1]}90 4 70 1 "
        "39 5 10 0 20 0 10 9 20 0 10 9 20 9 10 0 20 9 0 ENDSEC 0 EOF"
    )
    path = tmp_path / "plan.dxf"
    path.write_text(text.replace(" ", "\n") + "\n")
    (part,) = load_dxf(path, units="mm")["parts"]
    assert part["name"] == "PLATE_1"
    assert part["height"] == 5
    assert sorted(part["profile"]) == [[0, 0], [0, 9], [9, 0], [9, 9]]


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
