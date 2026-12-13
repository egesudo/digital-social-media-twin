"""scripts/launch.py (baslat.bat): dependency stamp, port choice, start page, health probe."""

import importlib.util
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "launch", Path(__file__).resolve().parents[2] / "scripts" / "launch.py")
launch = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(launch)


def test_requirements_are_installed_once_and_again_after_a_change(tmp_path):
    req, stamp = tmp_path / "requirements.txt", tmp_path / "stamp"
    req.write_text("fastapi==1\n")
    calls = []
    run = lambda cmd, check: calls.append(cmd)  # noqa: E731
    assert launch.ensure_requirements(req, stamp, run=run) is True
    assert calls[0][-2:] == ["-r", str(req)] and calls[0][1:4] == ["-m", "pip", "install"]
    assert launch.ensure_requirements(req, stamp, run=run) is False and len(calls) == 1
    req.write_text("fastapi==2\n")
    assert launch.ensure_requirements(req, stamp, run=run) is True and len(calls) == 2


def test_failed_install_leaves_no_stamp(tmp_path):
    req, stamp = tmp_path / "requirements.txt", tmp_path / "stamp"
    req.write_text("x\n")

    def run(cmd, check):
        raise launch.subprocess.CalledProcessError(1, cmd)
    with pytest.raises(launch.subprocess.CalledProcessError):
        launch.ensure_requirements(req, stamp, run=run)
    assert not stamp.exists()


def test_pick_port_skips_a_busy_port():
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]
        assert not launch.port_free(port)
        assert launch.pick_port(port) > port


@pytest.mark.parametrize("h,suffix", [
    (None, ""),
    ({"llm_key_configured": True, "youtube_api_key_configured": True}, ""),
    ({"llm_key_configured": True, "youtube_api_key_configured": False}, "#/setup"),
    ({"llm_key_configured": False, "youtube_api_key_configured": True}, ""),  # Claude optional
])
def test_start_url_sends_first_runs_to_setup(h, suffix):
    assert launch.start_url(8000, h) == "http://127.0.0.1:8000/" + suffix


def _serve(body: bytes):
    class H(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_health_recognises_only_our_server():
    ours = _serve(b'{"status": "ok", "version": "0.6.0", "llm_key_configured": false}')
    other = _serve(b"<html>another app</html>")
    try:
        assert launch.health(ours.server_port)["version"] == "0.6.0"
        assert launch.health(other.server_port) is None
    finally:
        ours.shutdown()
        other.shutdown()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        free = s.getsockname()[1]
    assert launch.health(free, timeout=0.5) is None
