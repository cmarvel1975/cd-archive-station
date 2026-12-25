"""Two-step sign-in for the staff portal (12-25 audit: the portal is on the open internet and guards every
activation key). Optional per person, never forced (the owner has no phone; any authenticator works, also on a
PC). Standard TOTP (RFC 6238: SHA-1, 30 s, 6 digits) plus ten one-time recovery codes; an admin can clear it
from the server with `server.py reset-2fa`."""
import re
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_staff_portal as base  # noqa: E402
portal = base.portal


class Totp(unittest.TestCase):
    def test_rfc6238_test_vector(self):
        secret = portal.b32("12345678901234567890".encode())
        self.assertEqual(portal.totp(secret, 59, digits=8), "94287082")
        self.assertEqual(portal.totp(secret, 1111111109, digits=8), "07081804")

    def test_a_code_from_the_step_before_or_after_still_counts(self):
        s = portal.new_totp_secret()
        t = 1_800_000_000
        self.assertTrue(portal.totp_ok(s, portal.totp(s, t - 30), t))
        self.assertFalse(portal.totp_ok(s, portal.totp(s, t - 90), t))
        self.assertFalse(portal.totp_ok(s, "12345", t))


class TwoStep(base.PortalTests):
    def setUp(self):
        super().setUp()
        portal.CODE_LIMIT.hits.clear()

    def req(self, *a, **k):
        r, d = super().req(*a, **k)
        return r, d.decode("utf-8", "replace")

    def turn_on(self, sid, csrf):
        r, d = self.req("POST", "/portal/2fa/start", {"csrf": csrf}, cookie=sid)
        self.assertEqual(r.status, 200)
        secret = re.search(r'<code class="key">([A-Z2-7 ]+)</code>', d).group(1).replace(" ", "")
        self.assertIn("otpauth://totp/", d)
        r, d = self.req("POST", "/portal/2fa/confirm", {"csrf": csrf, "code": portal.totp(secret, time.time())}, cookie=sid)
        self.assertEqual(r.status, 200, d)
        rec = re.findall(r"<li><code>([a-z0-9]{4}-[a-z0-9]{4})</code></li>", d)
        self.assertEqual(len(rec), 10)
        return secret, rec

    def test_turning_it_on_needs_a_working_code(self):
        sid, csrf = self.account()
        self.req("POST", "/portal/2fa/start", {"csrf": csrf}, cookie=sid)
        r, d = self.req("POST", "/portal/2fa/confirm", {"csrf": csrf, "code": "000000"}, cookie=sid)
        self.assertEqual(r.status, 400)
        self.assertIsNone(self.S.one("select totp from users where id=1")["totp"])

    def test_sign_in_asks_for_the_code_then_lets_you_in(self):
        sid, csrf = self.account()
        secret, rec = self.turn_on(sid, csrf)
        r, d = self.req("POST", "/login", {"email": "admin@example.com", "password": "correct horse battery"})
        self.assertEqual(r.status, 200)
        self.assertIsNone(r.getheader("Set-Cookie"))
        tok = re.search(r'name="pending" value="([^"]+)"', d).group(1)
        r, _ = self.req("POST", "/login/code", {"pending": tok, "code": "111111"})
        self.assertEqual(r.status, 403)
        r, _ = self.req("POST", "/login/code", {"pending": tok, "code": portal.totp(secret, time.time())})
        self.assertEqual(r.status, 303)
        self.assertIn("gs_s=", r.getheader("Set-Cookie"))

    def test_a_recovery_code_works_once(self):
        sid, csrf = self.account()
        secret, rec = self.turn_on(sid, csrf)
        for want in (303, 403):
            r, d = self.req("POST", "/login", {"email": "admin@example.com", "password": "correct horse battery"})
            tok = re.search(r'name="pending" value="([^"]+)"', d).group(1)
            r, _ = self.req("POST", "/login/code", {"pending": tok, "code": rec[0].upper()})
            self.assertEqual(r.status, want)

    def test_a_wrong_password_never_reaches_the_code_step(self):
        sid, csrf = self.account()
        self.turn_on(sid, csrf)
        r, d = self.req("POST", "/login", {"email": "admin@example.com", "password": "wrong password here"})
        self.assertEqual(r.status, 403)
        self.assertNotIn("pending", d)

    def test_code_tries_are_limited(self):
        sid, csrf = self.account()
        self.turn_on(sid, csrf)
        r, d = self.req("POST", "/login", {"email": "admin@example.com", "password": "correct horse battery"})
        tok = re.search(r'name="pending" value="([^"]+)"', d).group(1)
        got = [self.req("POST", "/login/code", {"pending": tok, "code": "000000"})[0].status for _ in range(12)]
        self.assertIn(429, got)

    def test_turn_off_needs_a_code_and_the_server_can_reset_it(self):
        sid, csrf = self.account()
        secret, _ = self.turn_on(sid, csrf)
        r, _ = self.req("POST", "/portal/2fa/off", {"csrf": csrf, "code": "000000"}, cookie=sid)
        self.assertEqual(r.status, 400)
        r, _ = self.req("POST", "/portal/2fa/off", {"csrf": csrf, "code": portal.totp(secret, time.time())}, cookie=sid)
        self.assertEqual(r.status, 200)
        self.assertIsNone(self.S.one("select totp from users where id=1")["totp"])
        self.turn_on(sid, csrf)
        self.S.reset_2fa("admin@example.com")
        r, _ = self.req("POST", "/login", {"email": "admin@example.com", "password": "correct horse battery"})
        self.assertEqual(r.status, 303)
        self.assertTrue(self.S.one("select count(*) n from audit where what like '%two-step%'")["n"] >= 3)


for _n in [n for n in dir(base.PortalTests) if n.startswith("test_")]:
    setattr(TwoStep, _n, None)          # the staff portal's own tests run in their own file


if __name__ == "__main__":
    unittest.main()
