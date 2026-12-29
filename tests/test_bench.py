"""The scorecard must notice wrong results, or its score means nothing."""

import zipfile

import pytest
import trimesh
from public import unpack
from score import judge, verdict

BOX = {"size": (1, 3, 2), "parts": 1, "names": {"a"}, "volume": 6, "area": 22, "sections": {1.0: 3}}


def meshes(y=2, z=3, name="a"):
    return {name: trimesh.creation.box(bounds=[[0, 0, 0], [1, y, z]])}


def test_judge_accepts_the_right_result():
    assert judge(BOX, 0, "", meshes()) == []
    assert judge({"error": "no units"}, 1, "error: a.dxf states no units\n", {}) == []


@pytest.mark.parametrize(
    "result, problem",
    [
        (meshes(y=3, z=2), "size 1 x 2 x 3, not 1 x 3 x 2"),
        (meshes(z=2.9), "volume 5.8, not 6"),
        (meshes(z=2.9), "2.9 m2 of wall at 1.0 m up, not 3"),
        (meshes(z=2.9), "surface 21.4 m2, not 22"),
        (meshes(name="b"), "named ['b'], not ['a']"),
        ({**meshes(), **meshes(name="b")}, "2 parts, not 1"),
    ],
)
def test_judge_reports_a_wrong_result(result, problem):
    assert problem in judge(BOX, 0, "", result)


def test_judge_reports_holes_and_reversed_faces():
    result = meshes()
    result["a"].invert()
    assert "volume -6, not 6" in judge(BOX, 0, "", result)
    result["a"].update_faces(range(11))
    assert "not watertight: a" in judge(BOX, 0, "", result)


def test_judge_wants_the_message():
    assert judge({"says": "2 LINE"}, 0, "note: 2 LINE", meshes()) == []
    assert judge({"says": "2 LINE"}, 0, "", meshes()) == ["no message like '2 LINE'"]


@pytest.mark.parametrize(
    "code, stderr, problem",
    [
        (0, "", "converted without an error"),
        (1, "error: something else", "unclear error"),
        (1, "error: a.dxf: No module named 'x'", "unclear error"),
        (1, "Traceback ...\nValueError: a.dxf", "crashed: ValueError"),
    ],
)
def test_judge_wants_a_clear_error(code, stderr, problem):
    (found,) = judge({"error": "a.dxf"}, code, stderr, {})
    assert found.startswith(problem)


def test_verdict():
    assert verdict(supported=5, passed=5, wanted=5) is None
    assert "1 supported cases fail" in verdict(supported=5, passed=4, wanted=5)
    assert "baseline.json has 5" in verdict(supported=4, passed=4, wanted=5)


def test_unpack_ignores_the_path_in_the_zip(tmp_path):
    with zipfile.ZipFile(tmp_path / "a.zip", "w") as package:
        package.writestr("../../evil.stp", "x")
    (tmp_path / "in").mkdir()
    path = unpack(tmp_path / "a.zip", "../../evil.stp", tmp_path / "in")
    assert path == tmp_path / "in" / "member.stp"
    assert path.read_text() == "x"
