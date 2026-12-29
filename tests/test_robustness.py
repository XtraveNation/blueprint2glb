import json

import ezdxf
import pytest

from blueprint2glb.cli import convert
from blueprint2glb.ingest.dxf import load_dxf
from blueprint2glb.spec import SpecError, build_scene

BOX = {"name": "a", "type": "box", "center": [0, 0, 0], "size": [1, 1, 1]}
MESH = {"name": "a", "type": "mesh", "vertices": [[0, 0, 0], [1, 0, 0], [0, 1, 0]]}
SQUARE = {"name": "a", "type": "extrude", "profile": [[0, 0], [1, 0], [1, 1]], "height": 1}


@pytest.mark.parametrize(
    "spec",
    [
        {"parts": [{**SQUARE, "holes": None}]},
        {"parts": [{**BOX, "type": ["box"]}]},
        {"units": ["mm"], "parts": [BOX]},
        {"parts": [{**SQUARE, "height": 10**400}]},
        {"parts": [{**BOX, "size": [10**400, 1, 1]}]},
        {"parts": [{**MESH, "faces": [[0, 1, 3]]}]},
        {"parts": [{**MESH, "faces": [[0, 1, 0.5]]}]},
    ],
)
def test_malformed_spec_raises_spec_error(spec):
    with pytest.raises(SpecError):
        build_scene(spec)


def test_part_called_world_does_not_parent_the_others():
    scene = build_scene({"parts": [{**BOX, "name": "world"}, {**BOX, "name": "b"}]})
    assert {scene.graph.transforms.parents[n] for n in ("world", "b")} == {"blueprint2glb_root"}


def test_survey_coordinates_are_recentred(tmp_path):
    doc = ezdxf.new(units=6)
    x, y = 500_000, 6_000_000
    corners = [(x, y), (x + 0.3, y), (x + 0.3, y + 0.3), (x, y + 0.3)]
    doc.modelspace().add_lwpolyline(corners, close=True)
    path = tmp_path / "site.dxf"
    doc.saveas(path)
    spec = load_dxf(path)
    assert spec["origin"] == [x, y]
    assert build_scene(spec).extents == pytest.approx([0.3, 1, 0.3], abs=1e-5)


def test_edited_spec_is_backed_up_and_options_are_not_ignored(tmp_path):
    doc = ezdxf.new(units=6)
    doc.modelspace().add_circle((0, 0), 1)
    source = tmp_path / "t.dxf"
    doc.saveas(source)
    out = tmp_path / "out"
    convert(source, out)
    (out / "t.spec.json").write_text("edited", encoding="utf-8")
    convert(source, out)
    assert (out / "t.spec.json.bak").read_text(encoding="utf-8") == "edited"

    bom = tmp_path / "b.spec.json"
    bom.write_text(json.dumps({"parts": [BOX]}), encoding="utf-8-sig")
    convert(bom, out)
    with pytest.raises(ValueError, match="--units"):
        convert(bom, out, units="ft")
