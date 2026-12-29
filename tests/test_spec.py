import json
from pathlib import Path

import numpy as np
import pytest

from blueprint2glb.spec import SpecError, build_scene

EXAMPLE = Path(__file__).parent.parent / "examples" / "skid.spec.json"
SQUARE = [[0, 0], [10, 0], [10, 10], [0, 10]]


def bounds(part, units="m"):
    scene = build_scene({"units": units, "parts": [{"name": "p", **part}]})
    return scene.geometry["p"].bounds


def test_box_is_converted_to_y_up_metres():
    box = {"type": "box", "center": [1000, 2000, 3000], "size": [200, 400, 600]}
    # Drawing z becomes y, and drawing y becomes -z.
    np.testing.assert_allclose(bounds(box, "mm"), [[0.9, 2.7, -2.2], [1.1, 3.3, -1.8]], atol=1e-9)


@pytest.mark.parametrize(
    "units, metres", [("mm", 0.001), ("cm", 0.01), ("m", 1), ("in", 0.0254), ("ft", 0.3048)]
)
def test_units(units, metres):
    size = np.ptp(bounds({"type": "box", "center": [0, 0, 0], "size": [1, 1, 1]}, units), axis=0)
    np.testing.assert_allclose(size, [metres] * 3)


@pytest.mark.parametrize("axis, size", [("x", [8, 2, 2]), ("y", [2, 2, 8]), ("z", [2, 8, 2])])
def test_cylinder_axis(axis, size):
    part = {"type": "cylinder", "center": [0, 0, 0], "radius": 1, "height": 8, "axis": axis}
    np.testing.assert_allclose(np.ptp(bounds(part), axis=0), size, atol=1e-6)


def test_extrude_with_hole():
    hole = [[4, 4], [6, 4], [6, 6], [4, 6]]
    part = {"name": "p", "type": "extrude", "profile": SQUARE, "holes": [hole], "height": 2}
    mesh = build_scene({"parts": [{**part, "base": 5}]}).geometry["p"]
    assert mesh.is_watertight
    assert mesh.volume == pytest.approx((100 - 4) * 2)
    np.testing.assert_allclose(mesh.bounds, [[0, 5, -10], [10, 7, 0]], atol=1e-9)


def test_pipe_follows_its_points():
    part = {"type": "pipe", "points": [[0, 0, 0], [5, 0, 0], [5, 0, 3]], "radius": 0.5}
    np.testing.assert_allclose(bounds(part), [[0, -0.5, -0.5], [5.5, 3, 0.5]], atol=0.01)


def test_example_uses_every_part_type():
    spec = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    assert {p["type"] for p in spec["parts"]} == {"box", "cylinder", "extrude", "pipe"}
    scene = build_scene(spec)
    assert set(scene.graph.nodes_geometry) == {p["name"] for p in spec["parts"]}
    np.testing.assert_allclose(scene.bounds, [[0, 0, -2], [4, 2.35, 0]], atol=1e-6)


BOX = {"name": "a", "type": "box", "center": [0, 0, 0], "size": [1, 1, 1]}


@pytest.mark.parametrize(
    "spec, message",
    [
        ({"parts": []}, "non-empty 'parts'"),
        ({"units": "furlong", "parts": [BOX]}, "units must be one of"),
        ({"parts": [BOX, BOX]}, "'a' is used twice"),
        ({"parts": [{"type": "box"}]}, "part 0 needs a name"),
        ({"parts": [{**BOX, "type": "blob"}]}, "part 'a' type must be"),
        ({"parts": [{**BOX, "size": [1, -1, 1]}]}, "part 'a' size must be a positive"),
        ({"parts": [{**BOX, "center": [0, 0]}]}, "part 'a' center"),
        ({"parts": [{**BOX, "color": "red"}]}, "part 'a' color"),
        (
            {
                "parts": [
                    {
                        "name": "bow",
                        "type": "extrude",
                        "profile": [[0, 0], [1, 1], [1, 0], [0, 1]],
                        "height": 1,
                    }
                ]
            },
            "part 'bow' profile is self-intersecting",
        ),
    ],
)
def test_errors_name_the_problem(spec, message):
    with pytest.raises(SpecError, match=message):
        build_scene(spec)


def test_colour_is_stored_linear():
    part = {"name": "a", "type": "box", "center": [0, 0, 0], "size": [1, 1, 1], "color": "#cc3300"}
    material = build_scene({"parts": [part]}).geometry["a"].visual.material
    assert list(material.baseColorFactor) == [154, 8, 0, 255]
