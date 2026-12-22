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


class ShareBase(unittest.TestCase):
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

    def approve(self, rid):
        """Approve and wait for the ZIP layout (CRCs are worked out in the background after approval)."""
        import time
        self.S.decide(rid, True)
        for _ in range(500):
            if rid in self.S.layouts and rid not in self.S.preparing:
                return
            time.sleep(0.01)
        self.fail("the download was never prepared")

    def ask_and_approve(self):
        st, _, b = self.req("POST", "/api/request", {"package": "Game", "disc": "1", "copy": "original"})
        self.assertEqual(st, 200, b)
        rid = self.S.state["requests"][-1]["id"]
        return rid


class ShareDownloadTests(ShareBase):
    def test_pending_or_denied_cannot_download(self):
        rid = self.ask_and_approve()
        self.assertEqual(self.req("GET", f"/dl/{rid}")[0], 403)
        self.S.decide(rid, False)
        self.assertEqual(self.req("GET", f"/dl/{rid}")[0], 403)

    def test_zip_keeps_paths_and_hides_diagnostics(self):
        rid = self.ask_and_approve()
        self.approve(rid)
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
        self.approve(rid)
        self.status = "COMPLETED_WITH_ERRORS"
        self.assertEqual(json.loads(self.req("GET", "/api/library")[2]), [])
        self.assertEqual(self.req("GET", f"/dl/{rid}")[0], 200)  # approved copy still exists in catalogue()…
        self.S.catalogue = lambda: []                              # …until it is gone from the owner's library
        self.assertEqual(self.req("GET", f"/dl/{rid}")[0], 404)

    def test_cancel_mid_stream_is_logged(self):
        (self.disc / "big.bin").write_bytes(os.urandom(20_000_000))
        rid = self.ask_and_approve()
        self.approve(rid)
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


class SegmentedBase(ShareBase):
    """Segmented downloads (owner request: start, pause, stop, restart): the ZIP has fixed bytes, so any part
    of it can be fetched again and the parts join into the same file."""

    def approved(self):
        rid = self.ask_and_approve()
        self.approve(rid)
        return rid

    def get_range(self, rid, rng):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("GET", f"/dl/{rid}", headers={"Host": "127.0.0.1", "Cookie": self.cookie, "Range": rng})
        r = c.getresponse()
        return r.status, dict(r.getheaders()), r.read()


class SegmentedDownloadTests(SegmentedBase):
    def test_segments_join_into_the_whole_zip(self):
        rid = self.approved()
        st, hdr, whole = self.req("GET", f"/dl/{rid}")
        self.assertEqual(st, 200)
        self.assertEqual(int(hdr["Content-Length"]), len(whole))
        self.assertEqual(hdr["Accept-Ranges"], "bytes")
        joined, seg = b"", 70_000
        for a in range(0, len(whole), seg):
            st, hdr, part = self.get_range(rid, f"bytes={a}-{min(a + seg, len(whole)) - 1}")
            self.assertEqual(st, 206)
            self.assertEqual(hdr["Content-Range"], f"bytes {a}-{min(a + seg, len(whole)) - 1}/{len(whole)}")
            joined += part
        self.assertEqual(joined, whole)
        z = zipfile.ZipFile(io.BytesIO(joined))
        self.assertIsNone(z.testzip())
        self.assertEqual(z.read("Game_Disc_01.iso"), (self.disc / "Game_Disc_01.iso").read_bytes())

    def test_same_files_give_the_same_bytes(self):
        rid = self.approved()
        one = self.req("GET", f"/dl/{rid}")[2]
        self.S.layouts.clear()                                  # e.g. the app was restarted
        self.assertEqual(self.req("GET", f"/dl/{rid}")[2], one)

    def test_bad_range_and_open_end(self):
        rid = self.approved()
        whole = self.req("GET", f"/dl/{rid}")[2]
        self.assertEqual(self.get_range(rid, "bytes=99999999-")[0], 416)
        st, _, tail = self.get_range(rid, f"bytes={len(whole) - 10}-")
        self.assertEqual((st, tail), (206, whole[-10:]))

    def test_paused_segments_are_not_logged_as_failures(self):
        rid = self.approved()
        self.get_range(rid, "bytes=100-199")
        self.assertFalse(any("stopped" in a.get("what", "") for a in self.S.state["activity"]))


class Zip64LayoutTests(unittest.TestCase):
    def test_zip64_records_read_back(self):
        with tempfile.TemporaryDirectory() as d:
            files = []
            for i, n in enumerate((5000, 70000, 3)):
                p = os.path.join(d, f"f{i}.bin")
                open(p, "wb").write(os.urandom(n))
                files.append((f"dir/f{i}.bin", p, n, share.file_crc(p), os.path.getmtime(p)))
            parts = share.zip_layout(files, limit=4096)            # force ZIP64 for files and offsets
            data = b"".join(share.iter_range(parts, 0, share.layout_size(parts) - 1))
            z = zipfile.ZipFile(io.BytesIO(data))
            self.assertIsNone(z.testzip())
            self.assertEqual(z.read("dir/f1.bin"), open(files[1][1], "rb").read())

    def test_range_parsing(self):
        self.assertEqual(share.parse_range("bytes=0-9", 100), (0, 9))
        self.assertEqual(share.parse_range("bytes=90-", 100), (90, 99))
        self.assertEqual(share.parse_range("bytes=-5", 100), (95, 99))
        self.assertEqual(share.parse_range("bytes=50-500", 100), (50, 99))
        self.assertIs(share.parse_range("bytes=200-", 100), False)
        self.assertIs(share.parse_range("items=1-2", 100), False)
        self.assertIsNone(share.parse_range(None, 100))


if __name__ == "__main__":
    unittest.main()


class DownloadManagerServingTests(ShareDownloadTests):
    """The guest page's Start / Pause / Stop / Restart manager runs in a worker that writes into the browser's
    private storage; the server only has to serve that worker and tell the page the exact size and identity."""

    def test_worker_script_is_served_as_javascript_without_sign_in(self):
        self.cookie = None
        st, hdr, body = self.req("GET", "/dl-worker.js")
        self.assertEqual(st, 200)
        self.assertTrue(hdr["Content-Type"].startswith("text/javascript"))
        self.assertIn("createSyncAccessHandle", body.decode())
        self.assertIn("connect-src 'self'", hdr["Content-Security-Policy"])

    def test_page_allows_only_its_own_worker(self):
        st, hdr, _ = self.req("GET", "/")
        self.assertIn("worker-src 'self'", hdr["Content-Security-Policy"])

    def test_requests_name_the_file_and_its_identity(self):
        rid = self.ask_and_approve()
        self.approve(rid)
        e = json.loads(self.req("GET", "/api/requests")[2])[0]
        self.assertEqual(e["filename"], "Game - Disc 01.zip")
        st, hdr, _ = self.req("GET", f"/dl/{rid}")
        self.assertEqual(hdr["ETag"], e["etag"])
        (self.disc / "sub" / "readme.txt").write_text("changed!")    # the owner's copy changed: new identity
        self.S.prepare(self.S.state["requests"][-1])
        for _ in range(200):
            e2 = json.loads(self.req("GET", "/api/requests")[2])[0]
            if e2.get("ready"):
                break
            import time
            time.sleep(0.02)
        self.assertNotEqual(e2["etag"], e["etag"])


class OwnerProgressTests(ShareDownloadTests):
    """The owner sees how far each guest download has got, and that a download is being prepared."""

    def sent_when(self, rid, want, wait=5.0):
        """The owner's row once it shows `want` bytes sent (or after `wait` s). The server records a range after
        its last byte is written, so the guest can have read everything a moment before the count moves."""
        import time
        end = time.time() + wait
        while True:
            r = next(x for x in self.S.owner_view()["requests"] if x["id"] == rid)
            if r.get("sent_bytes") == want or time.time() > end:
                return r
            time.sleep(0.02)

    def test_owner_sees_the_share_of_the_zip_that_went_out(self):
        rid = self.ask_and_approve()
        self.approve(rid)
        total = json.loads(self.req("GET", "/api/requests")[2])[0]["download_size"]
        half = total // 2
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        for rng in (f"bytes=0-{half - 1}", f"bytes=0-99"):             # the same bytes twice count once
            c.request("GET", f"/dl/{rid}", headers={"Host": "127.0.0.1", "Cookie": self.cookie, "Range": rng})
            c.getresponse().read()
        r = self.sent_when(rid, half)
        self.assertEqual(r["sent_bytes"], half)
        self.assertEqual(r["total_bytes"], total)
        c.request("GET", f"/dl/{rid}", headers={"Host": "127.0.0.1", "Cookie": self.cookie, "Range": f"bytes={half}-"})
        c.getresponse().read()
        r = self.sent_when(rid, total)
        self.assertEqual(r["sent_bytes"], total)
        self.assertNotIn("sent", r)                                     # raw byte ranges stay internal

    def test_merge_ranges(self):
        self.assertEqual(share.merge_range([[0, 9], [20, 29]], 10, 19), [[0, 29]])
        self.assertEqual(share.merge_range([[0, 9]], 30, 39), [[0, 9], [30, 39]])
        self.assertEqual(share.merge_range([[5, 9]], 0, 4), [[0, 9]])
