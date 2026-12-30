import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from blueprint2glb.ingest.drawing import read_drawing

BOX = {"name": "a", "type": "box", "center": [0, 0, 0], "size": [1, 1, 1]}
GOOD = "Here it is:\n```json\n" + json.dumps({"units": "m", "parts": [BOX]}) + "\n```"


@pytest.fixture
def server(monkeypatch):
    replies, seen = [], []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append((self.path, self.headers.get("Authorization"), body))
            status, text = replies.pop(0)
            self.send_response(status)
            if status == 302:
                self.send_header("Location", text)
            self.end_headers()
            choice = {"finish_reason": "stop", "message": {"content": text}}
            self.wfile.write(json.dumps({"choices": [choice]}).encode())

        def log_message(self, *args):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    monkeypatch.setenv("BLUEPRINT2GLB_BASE_URL", f"http://127.0.0.1:{httpd.server_port}/v1")
    monkeypatch.setenv("BLUEPRINT2GLB_MODEL", "local-vision")
    monkeypatch.setenv("BLUEPRINT2GLB_API_KEY", "test-key")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    yield replies, seen
    httpd.shutdown()


@pytest.fixture
def image(tmp_path):
    path = tmp_path / "plan.png"
    path.write_bytes(b"not really a png")
    return path


def test_reads_through_a_compatible_server_and_retries_once(server, image):
    replies, seen = server
    replies += [(200, "no json here"), (200, GOOD)]
    spec = read_drawing(image)
    assert spec["parts"] == [BOX] and spec["assumptions"] == []
    path, auth, body = seen[0]
    assert (path, auth, body["model"]) == (
        "/v1/chat/completions",
        "Bearer test-key",
        "local-vision",
    )
    assert body["messages"][1]["content"][1]["image_url"]["url"].startswith(
        "data:image/png;base64,"
    )
    assert len(seen) == 2


def test_errors_and_redirects_are_reported_not_followed(server, image):
    replies, seen = server
    replies += [(302, "http://127.0.0.1:1/elsewhere")]
    with pytest.raises(RuntimeError, match="302"):
        read_drawing(image)
    assert len(seen) == 1


def test_pdf_and_missing_model_are_explained(server, image, monkeypatch, tmp_path):
    (tmp_path / "plan.pdf").write_bytes(b"%PDF")
    with pytest.raises(ValueError, match="PNG"):
        read_drawing(tmp_path / "plan.pdf")
    monkeypatch.delenv("BLUEPRINT2GLB_MODEL")
    with pytest.raises(RuntimeError, match="BLUEPRINT2GLB_MODEL"):
        read_drawing(image)
