"""The app with activation required (as main() starts it): until this PC is activated the window shows only the
Activate screen and every other /api call is refused; updates come from the staff portal with this PC's token."""
import hashlib
import http.client
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "portal"))
import activation  # noqa: E402
import server as portal  # noqa: E402
import station_ui  # noqa: E402


class FakeGate:
    def __init__(self, active):
        self.active, self.keys = active, []

    def status(self):
        return {"active": self.active, "name": "Ada" if self.active else "", "key": "", "message": "" if self.active else "Paste your activation key",
                "portal": activation.PORTAL, "offline": False, "days_left": 7, "last_ok": None}

    def activate(self, key, version):
        self.keys.append(key)
        if key != "CDAS-GOOD0-GOOD0-GOOD0-GOOD0-GOOD0":
            raise ValueError("This key isn't valid.")
        self.active = True
        return self.status()

    def check(self, version):
        return self.status()

    def deactivate(self):
        self.active = False
        return self.status()


class LockedAppTests(unittest.TestCase):
    def start(self, active):
        self.gate = FakeGate(active)
        self.p = [mock.patch.object(station_ui, "REQUIRE_ACTIVATION", True),
                  mock.patch.object(station_ui, "GATE", self.gate),
                  mock.patch.dict(station_ui._ACT, {"t": 0.0, "status": None}),
                  mock.patch.object(station_ui, "cfg", lambda: {})]
        for p in self.p:
            p.start()
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), station_ui.H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.port = self.srv.server_address[1]

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        for p in self.p:
            p.stop()

    def req(self, method, path, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request(method, path, body=json.dumps(body) if body is not None else None,
                  headers={"X-Token": station_ui.TOKEN, "Origin": f"http://127.0.0.1:{self.port}"})
        r = c.getresponse()
        d = r.read()
        c.close()
        return r, d

    def test_locked_page_is_the_activate_screen(self):
        self.start(False)
        r, d = self.req("GET", "/?t=" + station_ui.TOKEN)
        self.assertEqual(r.status, 200)
        self.assertIn(b'id="act-key"', d)
        self.assertNotIn(b"Disc Library", d)
        self.assertIn("script-src 'nonce-", r.getheader("Content-Security-Policy"))

    def test_locked_api_refuses_everything_but_activation(self):
        self.start(False)
        for m, p in (("GET", "/api/state"), ("GET", "/api/library"), ("POST", "/api/run"), ("POST", "/api/archive")):
            r, d = self.req(m, p, {} if m == "POST" else None)
            self.assertEqual(r.status, 403, p)
            self.assertTrue(json.loads(d).get("locked"), p)
        r, d = self.req("GET", "/api/activation")
        self.assertEqual((r.status, json.loads(d)["active"]), (200, False))
        self.assertEqual(self.req("GET", "/api/window")[0].status, 200)       # a second launch can still find this one

    def test_activate_from_the_screen(self):
        self.start(False)
        r, d = self.req("POST", "/api/activation", {"op": "activate", "key": "CDAS-BAD00-BAD00-BAD00-BAD00-BAD00"})
        self.assertEqual(r.status, 400)
        self.assertIn("isn't valid", json.loads(d)["message"])
        r, d = self.req("POST", "/api/activation", {"op": "activate", "key": "CDAS-GOOD0-GOOD0-GOOD0-GOOD0-GOOD0"})
        self.assertEqual((r.status, json.loads(d)["active"]), (200, True))
        self.assertEqual(self.req("GET", "/api/state")[0].status, 200)
        r, d = self.req("GET", "/?t=" + station_ui.TOKEN)
        self.assertNotIn(b'id="act-key"', d)

    def test_an_activated_pc_shows_its_activation_in_state(self):
        self.start(True)
        r, d = self.req("GET", "/api/state")
        self.assertEqual(r.status, 200)
        self.assertEqual(json.loads(d)["activation"]["name"], "Ada")

    def test_sign_out_locks_again(self):
        self.start(True)
        r, d = self.req("POST", "/api/activation", {"op": "deactivate"})
        self.assertEqual((r.status, json.loads(d)["active"]), (200, False))
        self.assertEqual(self.req("GET", "/api/state")[0].status, 403)


class UpdatesFromThePortal(unittest.TestCase):
    """check_update()/install_update() read the portal's feed with this PC's activation token."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.S = portal.Store(self.tmp.name)
        portal.Portal.S, portal.Portal.upload_token = self.S, "u" * 40
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), portal.Portal)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        uid = self.S.run("insert into users(email, name, pw, admin, created) values('a@b.co','Ada','x',1,0)")
        self.key = self.S.make_key(uid)
        d = os.path.join(self.tmp.name, "releases", "cd-archive-station", "99.0.0")
        os.makedirs(d)
        self.msi = b"MSI" * 5000
        with open(os.path.join(d, "CDArchiveStation-99.0.0.msi"), "wb") as f:
            f.write(self.msi)
        self.S.publish("cd-archive-station", "99.0.0", "notes", ["CDArchiveStation-99.0.0.msi"])
        self.secrets = {}
        self.p = [mock.patch.dict(os.environ, {"CDAS_PORTAL": base}),
                  mock.patch.object(station_ui, "get_secret", lambda n: self.secrets.get(n, "")),
                  mock.patch.object(station_ui, "hostos", mock.Mock(wraps=station_ui.hostos, LINUX=False))]
        os.environ.pop("CDAS_UPDATE_API", None)
        for p in self.p:
            p.start()
        a = activation.call(base, "/api/v1/activate", {"key": self.key, "machine": "m", "machine_name": "PC"})
        self.token = a[1]["token"]

    def tearDown(self):
        for p in self.p:
            p.stop()
        self.srv.shutdown()
        self.srv.server_close()
        self.S.db.close()
        self.tmp.cleanup()

    def test_not_activated_gets_no_updates(self):
        with self.assertRaises(RuntimeError) as e:
            station_ui.check_update()
        self.assertIn("activat", str(e.exception))

    def test_activated_pc_sees_and_downloads_the_portal_release(self):
        self.secrets["activation_token"] = self.token
        r = station_ui.check_update()
        self.assertEqual((r["latest"], r["newer"]), ("99.0.0", True))
        self.assertEqual(r["asset"]["name"], "CDArchiveStation-99.0.0.msi")
        rel = station_ui.gh("/releases/latest")
        a = station_ui.installer_asset(rel, linux=False)
        data = station_ui.gh(f"/releases/assets/{a['id']}", accept="application/octet-stream", raw=True)
        self.assertEqual(hashlib.sha256(data).hexdigest(), a["digest"].split(":")[1])

    def test_a_turned_off_key_says_so(self):
        self.secrets["activation_token"] = self.token
        self.S.revoke_key(self.S.one("select id from keys")["id"], None)
        with self.assertRaises(RuntimeError) as e:
            station_ui.check_update()
        self.assertIn("turned off", str(e.exception))


if __name__ == "__main__":
    unittest.main()
