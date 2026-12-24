"""The staff portal (portal/server.py): accounts only by invite, one activation key per person (shown once),
at most 3 PCs per key, updates only for activated PCs, and a turned-off key or person stops every PC."""
import hashlib
import http.client
import json
import os
import re
import sys
import tempfile
import threading
import unittest
import urllib.parse
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "portal"))
import server as portal  # noqa: E402

HOST = "software.geneticrx.online"


class PortalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.S = portal.Store(self.tmp.name)
        portal.Portal.S, portal.Portal.host, portal.Portal.upload_token = self.S, HOST, "u" * 40
        portal.LOGIN_LIMIT.hits.clear()
        portal.ACTIVATE_LIMIT.hits.clear()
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
        if isinstance(body, dict) and h.get("Content-Type") != "application/json":
            body = urllib.parse.urlencode(body)
            h["Content-Type"] = "application/x-www-form-urlencoded"
            h.setdefault("Origin", f"https://{HOST}")
        elif isinstance(body, dict):
            body = json.dumps(body)
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r, data

    def api(self, path, obj, token=None):
        h = {"Content-Type": "application/json"}
        if token:
            h["Authorization"] = "Bearer " + token
        r, d = self.req("POST", path, obj, h)
        return r.status, json.loads(d)

    def account(self, email="admin@example.com", admin=True):
        code = self.S.invite(email, admin)
        r, _ = self.req("POST", f"/invite/{code}", {"name": "Ada", "password": "correct horse battery", "password2": "correct horse battery"})
        self.assertEqual(r.status, 303)
        r, _ = self.req("POST", "/login", {"email": email, "password": "correct horse battery"})
        self.assertEqual(r.status, 303)
        sid = re.search(r"gs_s=([^;]+)", r.getheader("Set-Cookie")).group(1)
        csrf = self.S.session(sid)["csrf"]
        return sid, csrf

    def key_for(self, sid, csrf):
        r, d = self.req("POST", "/portal/new-key", {"csrf": csrf}, cookie=sid)
        self.assertEqual(r.status, 200)
        return re.search(r"CDAS(?:-[A-Z2-9]{5}){5}", d.decode()).group(0)

    def test_public_pages_and_no_open_signup(self):
        for p in ("/", "/software/cd-archive-station", "/software/dead-zombie-mining-co", "/software/lgo", "/login"):
            r, d = self.req("GET", p)
            self.assertEqual(r.status, 200, p)
            self.assertIn("default-src 'none'", r.getheader("Content-Security-Policy"))
            self.assertNotIn(b"<script", d)
        r, _ = self.req("GET", "/portal")
        self.assertEqual((r.status, r.getheader("Location")), (303, "/login"))
        r, _ = self.req("GET", "/invite/" + "x" * 32)
        self.assertEqual(r.status, 410)

    def test_browsers_send_their_origin_on_our_forms(self):
        # 12-24 owner got "Forbidden" on the invite form: with Referrer-Policy
        # no-referrer, Chrome sends "Origin: null" on a form POST, which the
        # same-origin check rightly refuses. same-origin keeps the real Origin.
        r, _ = self.req("GET", "/login")
        self.assertEqual(r.getheader("Referrer-Policy"), "same-origin")
        sid, csrf = self.account()
        r, _ = self.req("POST", "/portal/new-key", {"csrf": csrf}, {"Origin": "null"}, cookie=sid)
        self.assertEqual(r.status, 403)

    def test_invite_works_once_and_passwords_are_hashed(self):
        code = self.S.invite("staff@example.com")
        form = {"name": "Bo", "password": "a long enough pass", "password2": "a long enough pass"}
        self.assertEqual(self.req("POST", f"/invite/{code}", form)[0].status, 303)
        self.assertEqual(self.req("POST", f"/invite/{code}", form)[0].status, 400)
        pw = self.S.one("select pw from users where email='staff@example.com'")["pw"]
        self.assertTrue(pw.startswith("scrypt$"))
        self.assertNotIn("a long enough pass", pw)

    def test_forms_need_the_session_csrf_and_same_origin(self):
        sid, csrf = self.account()
        r, _ = self.req("POST", "/portal/new-key", {"csrf": "wrong"}, cookie=sid)
        self.assertEqual(r.status, 303)
        r, _ = self.req("POST", "/portal/new-key", {"csrf": csrf}, {"Origin": "https://evil.example"}, cookie=sid)
        self.assertEqual(r.status, 403)
        self.assertIsNone(self.S.one("select 1 from keys"))

    def test_key_is_shown_once_and_stored_hashed(self):
        sid, csrf = self.account()
        k = self.key_for(sid, csrf)
        row = self.S.one("select * from keys")
        self.assertEqual(row["hash"], hashlib.sha256(k.encode()).hexdigest())
        _, page = self.req("GET", "/portal", cookie=sid)
        self.assertNotIn(k.encode(), page)
        self.assertIn(k[-4:].encode(), page)

    def test_activation_limits_and_turning_a_key_off(self):
        sid, csrf = self.account()
        k = self.key_for(sid, csrf)
        st, bad = self.api("/api/v1/activate", {"key": "CDAS-AAAAA-AAAAA-AAAAA-AAAAA-AAAAA", "machine": "m0"})
        self.assertEqual(st, 403)
        toks = []
        for i in range(3):
            st, a = self.api("/api/v1/activate", {"key": k.lower().replace("-", " "), "machine": f"m{i}", "machine_name": f"PC{i}"})
            self.assertEqual((st, a["ok"]), (200, True))
            toks.append(a["token"])
        st, a = self.api("/api/v1/activate", {"key": k, "machine": "m3"})
        self.assertEqual(st, 403)
        self.assertIn("already used on 3 PCs", a["message"])
        st, again = self.api("/api/v1/activate", {"key": k, "machine": "m0"})   # the same PC again takes its own place
        self.assertEqual(st, 200)
        self.assertEqual(self.api("/api/v1/check", {}, toks[0])[0], 403)       # its old token is gone
        self.assertEqual(self.api("/api/v1/check", {}, toks[1])[0], 200)
        admin = self.S.one("select id from users")["id"]
        self.S.revoke_key(self.S.one("select id from keys")["id"], admin)
        self.assertEqual(self.api("/api/v1/check", {}, toks[1])[0], 403)
        self.assertEqual(self.api("/api/v1/check", {}, again["token"])[0], 403)

    def test_turned_off_person_stops_every_pc(self):
        sid, csrf = self.account()
        k = self.key_for(sid, csrf)
        _, a = self.api("/api/v1/activate", {"key": k, "machine": "m"})
        self.S.run("update users set disabled=1")
        self.assertEqual(self.api("/api/v1/check", {}, a["token"])[0], 403)

    def publish(self, version, payload):
        sha = hashlib.sha256(payload).hexdigest()
        h = {"Authorization": "Bearer " + "u" * 40, "X-Sha256": sha, "Content-Length": str(len(payload))}
        name = f"CDArchiveStation-{version}.msi"
        r, d = self.req("POST", f"/api/v1/publish?product=cd-archive-station&version={version}&name={name}", payload, h)
        self.assertEqual(r.status, 200, d)
        st, d = self.api("/api/v1/release", {"product": "cd-archive-station", "version": version, "notes": "n",
                                             "files": [name]}, "u" * 40)
        self.assertEqual(st, 200, d)
        return sha

    def test_update_feed_only_for_activated_pcs(self):
        sha = self.publish("9.9.9", b"MSI-BYTES" * 1000)
        base = "/api/v1/updates/repos/cmarvel1975/cd-archive-station"
        self.assertEqual(self.req("GET", base + "/releases/latest")[0].status, 401)
        sid, csrf = self.account()
        _, a = self.api("/api/v1/activate", {"key": self.key_for(sid, csrf), "machine": "m"})
        auth = {"Authorization": "Bearer " + a["token"]}
        r, d = self.req("GET", base + "/releases/latest", headers=auth)
        rel = json.loads(d)
        self.assertEqual((r.status, rel["tag_name"]), (200, "v9.9.9"))
        asset = rel["assets"][0]
        self.assertEqual(asset["digest"], "sha256:" + sha)
        r, d = self.req("GET", f"{base}/releases/assets/{asset['id']}", headers=auth)
        self.assertEqual((r.status, hashlib.sha256(d).hexdigest()), (200, sha))
        self.assertEqual(self.req("GET", base, headers=auth)[0].status, 200)
        r, _ = self.req("GET", f"/portal/download/cd-archive-station/9.9.9/{asset['name']}", cookie=sid)
        self.assertEqual(r.status, 200)

    def test_publish_needs_the_upload_token_and_a_matching_checksum(self):
        p = b"x" * 100
        r, _ = self.req("POST", "/api/v1/publish?product=cd-archive-station&version=1.0.0&name=a.msi", p,
                        {"Authorization": "Bearer nope", "X-Sha256": hashlib.sha256(p).hexdigest()})
        self.assertEqual(r.status, 401)
        r, _ = self.req("POST", "/api/v1/publish?product=cd-archive-station&version=1.0.0&name=a.msi", p,
                        {"Authorization": "Bearer " + "u" * 40, "X-Sha256": "0" * 64})
        self.assertEqual(r.status, 400)
        r, _ = self.req("POST", "/api/v1/publish?product=cd-archive-station&version=1.0.0&name=../x", p,
                        {"Authorization": "Bearer " + "u" * 40, "X-Sha256": hashlib.sha256(p).hexdigest()})
        self.assertEqual(r.status, 400)

    def test_upload_token_can_be_stored_as_a_hash(self):
        self.assertTrue(portal.upload_ok("sha256:" + hashlib.sha256(b"secret-token").hexdigest(), "secret-token"))
        self.assertFalse(portal.upload_ok("sha256:" + hashlib.sha256(b"secret-token").hexdigest(), "other"))
        self.assertFalse(portal.upload_ok("sha256:" + hashlib.sha256(b"x").hexdigest(), ""))
        self.assertTrue(portal.upload_ok("plain", "plain"))
        self.assertFalse(portal.upload_ok(None, "plain"))

    def test_only_the_newest_three_versions_are_kept(self):
        for v in ("1.0.0", "1.0.1", "1.0.2", "1.0.3"):
            self.publish(v, v.encode() * 10)
        self.assertEqual(sorted(r["version"] for r in self.S.q("select version from releases")), ["1.0.1", "1.0.2", "1.0.3"])
        self.assertEqual(self.S.feed()["tag_name"], "v1.0.3")

    def test_admin_pages_are_admin_only(self):
        sid, csrf = self.account("boss@example.com", admin=True)
        self.assertEqual(self.req("GET", "/admin", cookie=sid)[0].status, 200)
        r, d = self.req("POST", "/admin/invite", {"csrf": csrf, "email": "new@example.com"}, cookie=sid)
        link = re.search(rb"https://[^<]+/invite/[A-Za-z0-9_\-]+", d).group(0).decode()
        code = link.rsplit("/", 1)[1]
        self.req("POST", f"/invite/{code}", {"name": "Cy", "password": "staff password 1", "password2": "staff password 1"})
        r, _ = self.req("POST", "/login", {"email": "new@example.com", "password": "staff password 1"})
        sid2 = re.search(r"gs_s=([^;]+)", r.getheader("Set-Cookie")).group(1)
        self.assertEqual(self.req("GET", "/admin", cookie=sid2)[0].status, 403)

    def test_login_is_rate_limited(self):
        for _ in range(10):
            self.req("POST", "/login", {"email": "x@example.com", "password": "nope"})
        r, _ = self.req("POST", "/login", {"email": "x@example.com", "password": "nope"})
        self.assertEqual(r.status, 429)


if __name__ == "__main__":
    unittest.main()
