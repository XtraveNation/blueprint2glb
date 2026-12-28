"""No test here calls the real API: every reply is canned."""

import base64
import json
import sys
from types import SimpleNamespace

import pytest

from blueprint2glb.ingest import drawing
from blueprint2glb.spec import SpecError, build_scene

GOOD = {
    "units": "mm",
    "parts": [
        {
            "name": "TK-1",
            "type": "cylinder",
            "center": [0, 0, 1000],
            "radius": 500,
            "height": 2000,
            "axis": "z",
            "color": "#888888",
        }
    ],
    "assumptions": ["TK-1 height 2000: not shown on the plan view"],
}
BAD = {**GOOD, "parts": [{**GOOD["parts"][0], "radius": -5}]}


class FakeClient:
    """Stands in for anthropic.Anthropic(): replays canned replies and records requests."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []
        self.messages = self

    def stream(self, **request):
        self.requests.append({**request, "messages": list(request["messages"])})
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def get_final_message(self):
        return self.replies.pop(0)


def reply(spec, stop_reason="end_turn"):
    blocks = [
        SimpleNamespace(type="thinking", thinking=""),
        SimpleNamespace(type="text", text=json.dumps(spec)),
    ]
    return SimpleNamespace(stop_reason=stop_reason, content=blocks)


@pytest.fixture(autouse=True)
def default_model(monkeypatch):
    monkeypatch.delenv("BLUEPRINT2GLB_MODEL", raising=False)


@pytest.fixture
def png(tmp_path):
    path = tmp_path / "plan.png"
    path.write_bytes(b"pixels")
    return path


def test_returns_a_buildable_spec_with_assumptions(png):
    client = FakeClient(reply(GOOD))
    spec = drawing.read_drawing(png, client)
    assert spec == GOOD
    assert "TK-1" in build_scene(spec).graph.nodes_geometry
    assert len(client.requests) == 1


@pytest.mark.parametrize(
    ("name", "block", "media_type"),
    [
        ("a.png", "image", "image/png"),
        ("a.JPG", "image", "image/jpeg"),
        ("a.jpeg", "image", "image/jpeg"),
        ("a.webp", "image", "image/webp"),
        ("a.pdf", "document", "application/pdf"),
    ],
)
def test_file_is_sent_as_the_right_block(tmp_path, name, block, media_type):
    path = tmp_path / name
    path.write_bytes(b"data")
    client = FakeClient(reply(GOOD))
    drawing.read_drawing(path, client)
    sent = client.requests[0]["messages"][0]["content"][0]
    assert sent["type"] == block
    assert sent["source"]["media_type"] == media_type
    assert base64.b64decode(sent["source"]["data"]) == b"data"


def test_model_can_be_overridden(png, monkeypatch):
    client = FakeClient(reply(GOOD), reply(GOOD))
    drawing.read_drawing(png, client)
    monkeypatch.setenv("BLUEPRINT2GLB_MODEL", "some-model")
    drawing.read_drawing(png, client)
    assert [r["model"] for r in client.requests] == [drawing.DEFAULT_MODEL, "some-model"]


def test_bad_spec_gets_one_correction(png):
    first = reply(BAD)
    client = FakeClient(first, reply(GOOD))
    assert drawing.read_drawing(png, client) == GOOD
    question, answer, correction = client.requests[1]["messages"]
    assert question == client.requests[0]["messages"][0]
    assert answer == {"role": "assistant", "content": first.content}
    assert "radius must be a positive number" in correction["content"]


def test_second_bad_spec_fails(png):
    client = FakeClient(reply(BAD), reply(BAD))
    with pytest.raises(SpecError, match="radius"):
        drawing.read_drawing(png, client)
    assert len(client.requests) == 2


def test_no_parts_fails_with_the_reason_and_no_retry(png):
    empty = {"units": "mm", "parts": [], "assumptions": ["this is a photo of a cat"]}
    client = FakeClient(reply(empty))
    with pytest.raises(RuntimeError, match="photo of a cat"):
        drawing.read_drawing(png, client)
    assert len(client.requests) == 1


@pytest.mark.parametrize(
    ("stop_reason", "message"),
    [
        ("refusal", "declined"),
        ("max_tokens", "too detailed"),
        ("schema_enforcement_failed", "schema_enforcement_failed"),
    ],
)
def test_unusable_stop_reasons_fail(png, stop_reason, message):
    stopped = SimpleNamespace(stop_reason=stop_reason, content=[])
    with pytest.raises(RuntimeError, match=message):
        drawing.read_drawing(png, FakeClient(stopped))


@pytest.mark.parametrize(("name", "limit"), [("a.png", "MAX_IMAGE"), ("a.pdf", "MAX_PDF")])
def test_oversized_file_is_rejected_before_sending(tmp_path, monkeypatch, name, limit):
    monkeypatch.setattr(drawing, limit, 10)
    path = tmp_path / name
    path.write_bytes(b"x" * 9)  # 12 characters once encoded
    client = FakeClient()
    with pytest.raises(ValueError, match="too large"):
        drawing.read_drawing(path, client)
    assert client.requests == []


def test_missing_anthropic_package_is_explained(png, monkeypatch):
    monkeypatch.setitem(sys.modules, "anthropic", None)
    with pytest.raises(RuntimeError, match=r"blueprint2glb\[ai\]"):
        drawing.read_drawing(png)


def test_sdk_errors_are_explained(png, monkeypatch):
    class AnthropicError(Exception):
        pass

    def fail_with(error):
        def client():
            raise error

        fake = SimpleNamespace(Anthropic=client, AnthropicError=AnthropicError)
        monkeypatch.setitem(sys.modules, "anthropic", fake)

    fail_with(AnthropicError("overloaded"))
    with pytest.raises(RuntimeError, match="overloaded"):
        drawing.read_drawing(png)
    fail_with(TypeError("Could not resolve authentication method."))
    with pytest.raises(RuntimeError, match="ANTHROPIC_API_KEY"):
        drawing.read_drawing(png)


def test_schema_closes_every_object():
    """The API rejects objects that allow extra keys."""

    def check(node):
        if isinstance(node, dict):
            if node.get("type") == "object":
                assert node["additionalProperties"] is False
                assert node["required"] == list(node["properties"])
            for value in node.values():
                check(value)
        elif isinstance(node, list):
            for value in node:
                check(value)

    check(drawing.SCHEMA)
