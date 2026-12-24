"""Security review of the app's own web server (2026-12-24). The page and every /api call already need the
loopback Host and the per-run token; these tests keep the smaller gaps that review found closed."""
import http.client
import http.server
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import station_ui  # noqa: E402


class LocalServerHardeningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        lib = self.tmp.name
        os.makedirs(os.path.join(lib, "secret", "Disc_01"))
        with open(os.path.join(lib, "secret", "Disc_01", "READ_REPORT.md"), "w") as f:
            f.write("SHOULD NOT BE READ")
        os.makedirs(os.path.join(lib, "original"))
        self.p = [mock.patch.object(station_ui, "library_root", return_value=lib),
                  mock.patch.object(station_ui, "copy_root", lambda c: os.path.join(lib, c)),
                  mock.patch.object(station_ui, "cfg", lambda: {})]
        for p in self.p:
            p.start()
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), station_ui.H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.port = self.srv.server_address[1]

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        for p in self.p:
            p.stop()
        self.tmp.cleanup()

    def req(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"X-Token": station_ui.TOKEN, "Origin": f"http://127.0.0.1:{self.port}"}
        h.update(headers or {})
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r, data

    def test_page_sends_frame_and_referrer_protection(self):
        r, _ = self.req("GET", "/?t=" + station_ui.TOKEN)
        self.assertEqual(r.status, 200)
        self.assertEqual(r.getheader("X-Frame-Options"), "DENY")
        self.assertEqual(r.getheader("X-Content-Type-Options"), "nosniff")
        self.assertEqual(r.getheader("Referrer-Policy"), "same-origin")   # the page address holds the token
        self.assertIn("frame-ancestors 'none'", r.getheader("Content-Security-Policy") or "")

    def test_api_answers_carry_nosniff(self):
        r, _ = self.req("GET", "/api/window")
        self.assertEqual(r.getheader("X-Content-Type-Options"), "nosniff")

    def test_page_refuses_a_wrong_token(self):
        r, _ = self.req("GET", "/?t=wrong")
        self.assertEqual(r.status, 403)

    def test_logs_refuse_a_package_outside_the_library(self):
        r, data = self.req("GET", "/api/logs?package=../secret&disc=1")
        self.assertEqual(r.status, 400)
        self.assertNotIn(b"SHOULD NOT BE READ", data)

    def test_bad_content_length_is_a_clean_400(self):
        for bad in ("-5", "abc"):
            r, _ = self.req("POST", "/api/window", body=b"{}", headers={"Content-Length": bad})
            self.assertEqual(r.status, 400, bad)


if __name__ == "__main__":
    unittest.main()
