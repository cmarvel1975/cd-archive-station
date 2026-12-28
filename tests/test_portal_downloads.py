"""Staff portal: the Downloads page and the helper-program mirror (all updates and the app's helper downloads
come from our own portal, pinned, so an outside release can't break an install)."""
import hashlib
import http.client
import json
import os
import re
import socket
import sys
import tempfile
import threading
import unittest
import urllib.parse
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "portal"))
import server as portal  # noqa: E402

HOST = "software.example.test"
GH = "https://github.com/superg/redumper/releases/download/b779/redumper-b779-windows-x64.zip"
API = "https://api.github.com/repos/superg/redumper/releases/tags/b779"
FFM = "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-n8.0-latest-win64-gpl-shared-8.0.zip"
PY = "https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe"


def sha(b):
    return hashlib.sha256(b).hexdigest()


class FakeNet:
    """Upstream as the sync sees it: GitHub release JSON with digests, plain files."""
    def __init__(self):
        self.files = {GH: b"redumper zip", FFM: b"ffmpeg zip", PY: b"python installer",
                      "https://github.com/superg/redumper/releases/download/b779/redumper-b779-linux-x64.zip": b"rl"}
        self.calls = []

    def rel(self, repo, tag, names):
        base = f"https://github.com/{repo}/releases/download/{tag}/"
        return {"tag_name": tag, "name": tag, "published_at": "2026-01-01T00:00:00Z", "body": "notes",
                "assets": [{"name": n, "size": len(self.files.get(base + n, b"x")),
                            "digest": "sha256:" + sha(self.files.get(base + n, b"x")),
                            "browser_download_url": base + n} for n in names]}

    def __call__(self, url):
        self.calls.append(url)
        if url == API:
            return json.dumps(self.rel("superg/redumper", "b779", ["redumper-b779-windows-x64.zip",
                                                                    "redumper-b779-linux-x64.zip",
                                                                    "redumper-b779-macos-arm64.zip"])).encode()
        if url == "https://api.github.com/repos/BtbN/FFmpeg-Builds/releases/tags/latest":
            return json.dumps(self.rel("BtbN/FFmpeg-Builds", "latest",
                                       ["ffmpeg-n8.0-latest-win64-gpl-shared-8.0.zip", "other.tar.xz"])).encode()
        return self.files[url]


LIST = [
    {"item": "redumper", "version": "b779", "license": "GPL-3.0", "public": True,
     "source": "https://github.com/superg/redumper/tree/b779",
     "github": "superg/redumper", "tag": "b779", "assets": [r"windows-x64\.zip$", r"linux-x64\.zip$"]},
    {"item": "FFmpeg", "version": "n8.0", "license": "GPL-3.0", "source": "https://ffmpeg.org/download.html",
     "github": "BtbN/FFmpeg-Builds", "tag": "latest", "latest": True, "assets": [r"win64-gpl-shared-[\d.]+\.zip$"]},
    {"item": "Python", "version": "3.12.10", "license": "PSF-2.0", "public": True, "url": PY, "sha256": sha(b"python installer")},
]


class MirrorSync(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.S = portal.Store(self.tmp.name)

    def tearDown(self):
        self.S.db.close()
        self.tmp.cleanup()

    def test_sync_keeps_only_the_listed_files_checked_against_their_digests(self):
        net = FakeNet()
        portal.mirror_sync(self.S, LIST, net, log=lambda *a: None)
        row = self.S.mirror_get(GH)
        self.assertEqual(row["sha256"], sha(b"redumper zip"))
        with open(self.S.mirror_path(row), "rb") as f:
            self.assertEqual(f.read(), b"redumper zip")
        self.assertIsNone(self.S.mirror_get("https://github.com/superg/redumper/releases/download/b779/redumper-b779-macos-arm64.zip"))
        rel = json.loads(open(self.S.mirror_path(self.S.mirror_get(API)), "rb").read())
        self.assertEqual(sorted(a["name"] for a in rel["assets"]),
                         ["redumper-b779-linux-x64.zip", "redumper-b779-windows-x64.zip"])
        # a "latest" entry answers the app's releases/latest question with the pinned copy
        latest = self.S.mirror_get("https://api.github.com/repos/BtbN/FFmpeg-Builds/releases/latest")
        self.assertEqual(json.loads(open(self.S.mirror_path(latest), "rb").read())["assets"][0]["name"],
                         "ffmpeg-n8.0-latest-win64-gpl-shared-8.0.zip")
        self.assertEqual(self.S.mirror_get(PY)["sha256"], sha(b"python installer"))
        n = len(net.calls)
        portal.mirror_sync(self.S, LIST, net, log=lambda *a: None)       # already there: nothing downloaded again
        self.assertEqual([c for c in net.calls[n:] if "api.github.com" not in c], [])

    def test_a_file_that_does_not_match_is_refused(self):
        net = FakeNet()
        bad = [dict(LIST[2], sha256="0" * 64)]
        with self.assertRaises(ValueError):
            portal.mirror_sync(self.S, bad, net, log=lambda *a: None)
        self.assertIsNone(self.S.mirror_get(PY))
        net.files[GH] = b"tampered"                                        # GitHub digest no longer matches
        with self.assertRaises(ValueError):
            portal.mirror_sync(self.S, [dict(LIST[0], assets=[r"windows-x64\.zip$"])],
                               lambda u: json.dumps(FakeNet().rel("superg/redumper", "b779", ["redumper-b779-windows-x64.zip"])).encode()
                               if u == API else net(u), log=lambda *a: None)
        self.assertIsNone(self.S.mirror_get(GH))


class DownloadsAndMirrorHTTP(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.S = portal.Store(self.tmp.name)
        portal.Portal.S, portal.Portal.host, portal.Portal.upload_token = self.S, HOST, "u" * 40
        for lim in (portal.LOGIN_LIMIT, portal.ACTIVATE_LIMIT, portal.MIRROR_LIMIT):
            lim.hits.clear()
        portal.mirror_sync(self.S, LIST, FakeNet(), log=lambda *a: None)
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), portal.Portal)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.port = self.srv.server_address[1]

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.S.db.close()
        self.tmp.cleanup()

    def req(self, method, path, body=None, headers=None, cookie=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = dict(headers or {})
        if cookie:
            h["Cookie"] = "gs_s=" + cookie
        if isinstance(body, dict):
            body = urllib.parse.urlencode(body)
            h["Content-Type"] = "application/x-www-form-urlencoded"
            h.setdefault("Origin", f"https://{HOST}")
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        d = r.read()
        c.close()
        return r, d

    def account(self):
        code = self.S.invite("staff@example.com")
        self.req("POST", f"/invite/{code}", {"name": "Bo", "password": "a long enough pass", "password2": "a long enough pass"})
        r, _ = self.req("POST", "/login", {"email": "staff@example.com", "password": "a long enough pass"})
        return re.search(r"gs_s=([^;]+)", r.getheader("Set-Cookie")).group(1)

    def token(self, sid):
        csrf = self.S.session(sid)["csrf"]
        _, d = self.req("POST", "/portal/new-key", {"csrf": csrf}, cookie=sid)
        key = re.search(r"CDAS(?:-[A-Z2-9]{5}){5}", d.decode()).group(0)
        tok, _ = self.S.activate(key, "m" * 64, "PC", "0.26.1")
        return tok

    def mirror(self, url, **h):
        return self.req("GET", "/api/v1/mirror?url=" + urllib.parse.quote(url, safe=""), headers=h)

    def test_public_helpers_need_no_sign_in_others_need_an_activated_pc_or_staff(self):
        r, d = self.mirror(GH)
        self.assertEqual((r.status, d), (200, b"redumper zip"))
        self.assertEqual(r.getheader("X-Sha256"), sha(b"redumper zip"))
        r, d = self.mirror(API)
        self.assertEqual(r.status, 200)
        self.assertEqual(r.getheader("Content-Type"), "application/json")
        self.assertEqual(self.mirror(FFM)[0].status, 401)
        sid = self.account()
        self.assertEqual(self.mirror(FFM, Authorization="Bearer " + self.token(sid))[0].status, 200)
        self.assertEqual(self.mirror(FFM, Cookie="gs_s=" + sid)[0].status, 200)
        self.assertEqual(self.mirror("https://evil.example/x.exe")[0].status, 404)

    def test_head_file_responses_include_headers_without_sending_file_bytes(self):
        path = "/api/v1/mirror?url=" + urllib.parse.quote(GH, safe="")
        get_response, get_body = self.req("GET", path)
        self.assertEqual((get_response.status, get_body), (200, b"redumper zip"))

        # http.client intentionally hides a HEAD response body, so inspect the raw wire response.
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as conn:
            conn.sendall(f"HEAD {path} HTTP/1.0\r\nHost: {HOST}\r\n\r\n".encode())
            chunks = []
            while True:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                chunks.append(chunk)
        headers, separator, body = b"".join(chunks).partition(b"\r\n\r\n")
        self.assertTrue(separator, headers)
        self.assertTrue(headers.startswith(b"HTTP/1.0 200") or headers.startswith(b"HTTP/1.1 200"), headers)
        self.assertEqual(body, b"")
        self.assertIn(f"Content-Length: {len(get_body)}".encode(), headers)
        self.assertIn(f"X-Sha256: {sha(get_body)}".encode(), headers)

    def test_downloads_page_lists_versions_installers_and_helpers(self):
        self.assertEqual(self.req("GET", "/downloads")[0].getheader("Location"), "/login")
        d = os.path.join(self.tmp.name, "up")
        os.makedirs(d)
        for ver in ("0.25.3", "0.26.0"):
            names = [f"CDArchiveStation-{ver}.msi", f"cd-archive-station-{ver}-1.noarch.rpm",
                     f"cd-archive-station_{ver}_all.deb", f"Install-CDArchiveStation-{ver}.ps1"]
            for n in names:
                b = (ver + n).encode()
                with open(os.path.join(d, n), "wb") as f:
                    f.write(b)
                with open(os.path.join(d, n), "rb") as f:
                    self.S.put_file(portal.PRODUCT, ver, n, f, len(b), sha(b))
            self.S.publish(portal.PRODUCT, ver, "notes for " + ver, names)
        sid = self.account()
        r, page = self.req("GET", "/downloads", cookie=sid)
        self.assertEqual(r.status, 200)
        t = page.decode()
        self.assertLess(t.index("0.26.0"), t.index("0.25.3"))                 # newest first
        for label in ("Windows installer", "Fedora", "Ubuntu", "Helper programs", "redumper", "Python", "GPL-3.0"):
            self.assertIn(label, t)
        self.assertIn("/portal/download/cd-archive-station/0.25.3/CDArchiveStation-0.25.3.msi", t)
        self.assertIn("/api/v1/mirror?url=" + urllib.parse.quote(PY, safe=""), t)
        self.assertNotIn("<script", t)
        self.assertIn('href="/downloads"', self.req("GET", "/portal", cookie=sid)[1].decode())

    def test_other_products_can_publish_setup_files_too(self):
        b = b"miner setup"
        with tempfile.NamedTemporaryFile(delete=False) as f:
            f.write(b)
        with open(f.name, "rb") as src:
            self.S.put_file("dead-zombie-mining-co", "1.4.20", "DeadZombieMiner-Setup-1.4.20.exe", src, len(b), sha(b))
        os.remove(f.name)
        self.S.publish("dead-zombie-mining-co", "1.4.20", "", ["DeadZombieMiner-Setup-1.4.20.exe"])
        r, page = self.req("GET", "/downloads", cookie=self.account())
        self.assertIn("Dead Zombie Mining Co.", page.decode())
        self.assertIn("/portal/download/dead-zombie-mining-co/1.4.20/DeadZombieMiner-Setup-1.4.20.exe", page.decode())
        with self.assertRaises(ValueError):
            self.S.publish("not-a-product", "1.0.0", "", [])


if __name__ == "__main__":
    unittest.main()
