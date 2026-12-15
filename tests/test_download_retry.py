"""Helper downloads survive a short network hiccup (Fedora run c: redumper download hit one read timeout)."""
import os
import socket
import sys
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import tools  # noqa: E402


def _server(handler):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_get_retries_after_a_read_timeout(monkeypatch):
    monkeypatch.setattr(tools, "RETRY_WAIT_S", 0)
    calls = {"n": 0}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            calls["n"] += 1
            if calls["n"] == 1:          # first try: headers, then silence until the client gives up
                self.send_response(200)
                self.send_header("Content-Length", "5")
                self.end_headers()
                self.wfile.flush()
                threading.Event().wait(2)
                return
            self.send_response(200)
            self.send_header("Content-Length", "5")
            self.end_headers()
            self.wfile.write(b"hello")

    srv = _server(H)
    try:
        assert tools._get(f"http://127.0.0.1:{srv.server_port}/x", timeout=0.5) == b"hello"
        assert calls["n"] == 2
    finally:
        srv.shutdown()


def test_get_does_not_retry_a_missing_file(monkeypatch):
    monkeypatch.setattr(tools, "RETRY_WAIT_S", 0)
    calls = {"n": 0}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            calls["n"] += 1
            self.send_response(404)
            self.end_headers()

    srv = _server(H)
    try:
        with pytest.raises(urllib.error.HTTPError):
            tools._get(f"http://127.0.0.1:{srv.server_port}/x", timeout=2)
        assert calls["n"] == 1
    finally:
        srv.shutdown()


def test_get_gives_up_after_three_tries(monkeypatch):
    monkeypatch.setattr(tools, "RETRY_WAIT_S", 0)
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()                            # nothing listens: connection refused every time
    tries = []
    real = tools.urllib.request.urlopen
    monkeypatch.setattr(tools.urllib.request, "urlopen", lambda *a, **k: (tries.append(1), real(*a, **k))[1])
    with pytest.raises(OSError):
        tools._get(f"http://127.0.0.1:{port}/x", timeout=1)
    assert len(tries) == 3
