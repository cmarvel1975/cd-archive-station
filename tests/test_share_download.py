"""Guest sharing: finished-only catalogue, one streamed ZIP per approved disc, owner diagnostics kept private."""
import http.client
import io
import json
import os
import sys
import tempfile
import threading
import unittest
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import share  # noqa: E402


class ShareDownloadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.disc = root / "original" / "Game" / "Disc_01"
        (self.disc / "sub").mkdir(parents=True)
        (self.disc / "Game_Disc_01.iso").write_bytes(os.urandom(300_000))
        (self.disc / "sub" / "readme.txt").write_text("hello")
        for private in ("Game_Disc_01.log", "Game_Disc_01.hashes.txt", "read_report.md", "read_result.json", "read_log.jsonl"):
            (self.disc / private).write_text("owner only")
        self.status = "VERIFIED"
        cat = lambda: [{"package": "Game", "title": "Game", "discs": [
            {"disc": 1, "status": self.status, "copies": {"original": str(self.disc)}, "sizes": {"original": 1}}]}]
        self.S = share.Share(str(root / "state.json"), cat, str(root), "")
        handler = type("H", (share.GuestHandler,), {"S": self.S})
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.port = self.srv.server_address[1]
        code = self.S.create_invite("Tester", 7, "all")["code"]
        st, hdr, _ = self.req("POST", "/api/login", {"code": code})
        self.assertEqual(st, 200)
        self.cookie = hdr["Set-Cookie"].split(";")[0]

    def tearDown(self):
        self.srv.shutdown()
        self.tmp.cleanup()

    def req(self, method, path, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": "127.0.0.1"}
        if getattr(self, "cookie", None):
            h["Cookie"] = self.cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        return r.status, dict(r.getheaders()), r.read()

    def ask_and_approve(self):
        st, _, b = self.req("POST", "/api/request", {"package": "Game", "disc": "1", "copy": "original"})
        self.assertEqual(st, 200, b)
        rid = self.S.state["requests"][-1]["id"]
        return rid

    def test_pending_or_denied_cannot_download(self):
        rid = self.ask_and_approve()
        self.assertEqual(self.req("GET", f"/dl/{rid}")[0], 403)
        self.S.decide(rid, False)
        self.assertEqual(self.req("GET", f"/dl/{rid}")[0], 403)

    def test_zip_keeps_paths_and_hides_diagnostics(self):
        rid = self.ask_and_approve()
        self.S.decide(rid, True)
        reqs = json.loads(self.req("GET", "/api/requests")[2])
        self.assertTrue(reqs[0]["ready"])
        self.assertNotIn("files", reqs[0])                     # no file names reach the guest
        st, hdr, body = self.req("GET", f"/dl/{rid}")
        self.assertEqual(st, 200)
        self.assertIn("Game - Disc 01.zip", hdr["Content-Disposition"])
        z = zipfile.ZipFile(io.BytesIO(body))
        self.assertEqual(sorted(z.namelist()), ["Game_Disc_01.iso", "sub/readme.txt"])
        self.assertEqual(z.read("Game_Disc_01.iso"), (self.disc / "Game_Disc_01.iso").read_bytes())
        self.assertIsNone(z.testzip())

    def test_unfinished_disc_disappears(self):
        rid = self.ask_and_approve()
        self.S.decide(rid, True)
        self.status = "COMPLETED_WITH_ERRORS"
        self.assertEqual(json.loads(self.req("GET", "/api/library")[2]), [])
        self.assertEqual(self.req("GET", f"/dl/{rid}")[0], 200)  # approved copy still exists in catalogue()…
        self.S.catalogue = lambda: []                              # …until it is gone from the owner's library
        self.assertEqual(self.req("GET", f"/dl/{rid}")[0], 404)

    def test_cancel_mid_stream_is_logged(self):
        (self.disc / "big.bin").write_bytes(os.urandom(20_000_000))
        rid = self.ask_and_approve()
        self.S.decide(rid, True)
        import socket
        sk = socket.create_connection(("127.0.0.1", self.port))
        sk.sendall(f"GET /dl/{rid} HTTP/1.1\r\nHost: 127.0.0.1\r\nCookie: {self.cookie}\r\n\r\n".encode())
        sk.recv(65536)
        sk.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, b"\x01\x00\x00\x00\x00\x00\x00\x00")
        sk.close()                                              # like pressing Cancel in the browser
        import time
        for _ in range(50):
            if any("stopped" in a.get("what", "") for a in self.S.state["activity"]):
                break
            time.sleep(0.1)
        self.assertTrue(any("stopped" in a.get("what", "") for a in self.S.state["activity"]))

    def test_clear_keeps_live_entries_and_the_log_file(self):
        rid = self.ask_and_approve()
        self.S.decide(rid, False)
        live = self.S.create_invite("Live", 7, "all")
        dead = self.S.create_invite("Dead", 7, "all")
        self.S.revoke(dead["id"])
        self.assertEqual(self.S.clear("requests"), 1)
        self.assertEqual(self.S.clear("invites"), 1)
        ids = {i["id"] for i in self.S.state["invites"]}
        self.assertIn(live["id"], ids)
        self.assertNotIn(dead["id"], ids)
        self.S.clear("activity")
        self.assertEqual(len(self.S.state["activity"]), 1)        # only the "cleared" line itself
        log = Path(self.S.log_dir, "sharing.log").read_text()
        self.assertIn("revoked the invite for Dead", log)
        self.assertIsNone(self.S.clear("everything"))


if __name__ == "__main__":
    unittest.main()
