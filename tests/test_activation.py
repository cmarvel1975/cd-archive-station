"""Activation (src/activation.py): a copy of CD Archive Station works only on a PC that traded a staff member's
key for a token at the staff portal; a turned-off key stops it at the next check; offline it keeps working for
7 days after the last good check."""
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "portal"))
import activation  # noqa: E402
import server as portal  # noqa: E402

DAY = 86400


class Box:
    """Config + secret store in memory, the same calls station_ui gives the gate."""
    def __init__(self):
        self.c, self.secrets, self.t = {}, {}, 1_000_000.0

    def gate(self, call):
        def set_secret(c, name, value):
            if value:
                self.secrets[name] = value
            else:
                self.secrets.pop(name, None)
        return activation.Gate(load=lambda: dict(self.c), save=lambda c: (self.c.clear(), self.c.update(c)),
                               get_secret=lambda n: self.secrets.get(n, ""), set_secret=set_secret,
                               now=lambda: self.t, call=call, machine="m-1", machine_name="TEST-PC")


class FakePortal:
    def __init__(self):
        self.answers, self.seen = {}, []

    def __call__(self, base, path, body, token=None, timeout=20):
        self.seen.append((path, body, token))
        a = self.answers.get(path)
        if isinstance(a, Exception):
            raise a
        return a


class GateTests(unittest.TestCase):
    def setUp(self):
        self.box, self.p = Box(), FakePortal()
        self.g = self.box.gate(self.p)

    def test_a_new_copy_is_locked(self):
        s = self.g.status()
        self.assertFalse(s["active"])
        self.assertIn("activation key", s["message"])

    def test_a_good_key_unlocks_and_the_token_is_kept_as_a_secret(self):
        self.p.answers["/api/v1/activate"] = (200, {"ok": True, "token": "tok-1", "name": "Ada", "key": "CDAS-…ABCD"})
        s = self.g.activate("cdas-aaaaa-bbbbb-ccccc-ddddd-eeeee", "0.26.0")
        self.assertTrue(s["active"])
        self.assertEqual((s["name"], s["key"]), ("Ada", "CDAS-…ABCD"))
        self.assertEqual(self.box.secrets["activation_token"], "tok-1")
        self.assertNotIn("tok-1", repr(self.box.c))                 # never in plain config
        path, body, _ = self.p.seen[0]
        self.assertEqual((body["machine"], body["machine_name"], body["version"]), ("m-1", "TEST-PC", "0.26.0"))

    def test_a_refused_key_says_why_and_stays_locked(self):
        self.p.answers["/api/v1/activate"] = (403, {"ok": False, "message": "This key isn't valid."})
        with self.assertRaises(ValueError) as e:
            self.g.activate("CDAS-AAAAA-AAAAA-AAAAA-AAAAA-AAAAA", "0.26.0")
        self.assertIn("isn't valid", str(e.exception))
        self.assertFalse(self.g.status()["active"])

    def test_an_empty_key_is_refused_without_asking_the_portal(self):
        with self.assertRaises(ValueError):
            self.g.activate("  ", "0.26.0")
        self.assertEqual(self.p.seen, [])

    def test_activating_offline_says_so(self):
        self.p.answers["/api/v1/activate"] = activation.Offline("no route")
        with self.assertRaises(ValueError) as e:
            self.g.activate("CDAS-AAAAA-AAAAA-AAAAA-AAAAA-AAAAA", "0.26.0")
        self.assertIn("reach", str(e.exception))

    def unlocked(self):
        self.p.answers["/api/v1/activate"] = (200, {"ok": True, "token": "tok-1", "name": "Ada", "key": "CDAS-…ABCD"})
        self.g.activate("CDAS-AAAAA-AAAAA-AAAAA-AAAAA-AAAAA", "0.26.0")

    def test_a_turned_off_key_locks_at_the_next_check(self):
        self.unlocked()
        self.p.answers["/api/v1/check"] = (403, {"ok": False, "message": "This PC's activation was turned off."})
        s = self.g.check("0.26.0")
        self.assertFalse(s["active"])
        self.assertIn("turned off", s["message"])
        self.assertNotIn("activation_token", self.box.secrets)

    def test_offline_keeps_working_for_seven_days_then_locks(self):
        self.unlocked()
        self.p.answers["/api/v1/check"] = activation.Offline("no route")
        self.box.t += 6 * DAY
        s = self.g.check("0.26.0")
        self.assertTrue(s["active"])
        self.assertTrue(s["offline"])
        self.box.t += 1 * DAY + 60
        s = self.g.check("0.26.0")
        self.assertFalse(s["active"])
        self.assertIn("7 days", s["message"])
        self.p.answers["/api/v1/check"] = (200, {"ok": True, "name": "Ada", "key": "CDAS-…ABCD"})
        self.assertTrue(self.g.check("0.26.0")["active"])           # back online: works again, same token

    def test_a_check_is_due_once_a_day(self):
        self.unlocked()
        self.assertFalse(self.g.due())
        self.box.t += DAY
        self.assertTrue(self.g.due())

    def test_the_portal_is_https_unless_overridden(self):
        self.assertEqual(activation.portal({}), "https://software.geneticrx.online")
        self.assertEqual(activation.portal({"portal_url": "http://evil.example"}), "https://software.geneticrx.online")
        self.assertEqual(activation.portal({"portal_url": "https://other.example/"}), "https://other.example")

    def test_machine_id_is_stable_and_not_the_raw_id(self):
        a = activation.machine_id(raw=lambda: "1234-abcd")
        self.assertEqual(a, activation.machine_id(raw=lambda: "1234-abcd"))
        self.assertNotIn("1234", a)
        self.assertEqual(len(a), 64)


class AgainstThePortal(unittest.TestCase):
    """The real portal server and the real HTTP client, end to end."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.S = portal.Store(self.tmp.name)
        portal.Portal.S, portal.Portal.host = self.S, "software.geneticrx.online"
        portal.ACTIVATE_LIMIT.hits.clear()
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), portal.Portal)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.S.db.close()
        self.tmp.cleanup()

    def test_activate_check_and_turn_off(self):
        uid = self.S.run("insert into users(email, name, pw, admin, created) values('a@b.co','Ada','x',1,0)")
        key = self.S.make_key(uid)
        box = Box()
        call = lambda b, p, body, token=None, timeout=20: activation.call(self.base, p, body, token, timeout)  # noqa: E731
        g = box.gate(call)
        s = g.activate(key, "0.26.0")
        self.assertEqual((s["active"], s["name"]), (True, "Ada"))
        self.assertTrue(g.check("0.26.0")["active"])
        self.S.revoke_key(self.S.one("select id from keys")["id"], uid)
        self.assertFalse(g.check("0.26.0")["active"])
        with self.assertRaises(ValueError):
            g.activate(key, "0.26.0")


if __name__ == "__main__":
    unittest.main()
