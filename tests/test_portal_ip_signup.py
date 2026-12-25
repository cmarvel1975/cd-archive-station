"""Staff portal: an admin can open the sign-up form for one person's IP address, for one account; it closes
itself when that account is made (owner, 12-24: "open the form up for him to create his account, close it
when he is done")."""
import http.client
import os
import sys
import tempfile
import threading
import unittest
import urllib.parse
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "portal"))
import server as portal  # noqa: E402

HOST = "software.example.test"
HIM, OTHER = "69.72.55.130", "203.0.113.9"
FORM = {"name": "Pac", "email": "pac@example.com", "password": "a long enough pass", "password2": "a long enough pass"}


class IpSignup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.S = portal.Store(self.tmp.name)
        portal.Portal.S, portal.Portal.host = self.S, HOST
        portal.LOGIN_LIMIT.hits.clear()
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), portal.Portal)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.S.db.close()
        self.tmp.cleanup()

    def req(self, method, path, ip, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=10)
        h = {"X-Real-IP": ip}
        if body:
            body = urllib.parse.urlencode(body)
            h.update({"Content-Type": "application/x-www-form-urlencoded", "Origin": f"https://{HOST}"})
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        d = r.read().decode()
        c.close()
        return r, d

    def test_closed_until_an_admin_opens_it(self):
        self.assertEqual(self.req("GET", "/signup", HIM)[0].status, 404)
        self.assertEqual(self.req("POST", "/signup", HIM, FORM)[0].status, 404)
        self.assertNotIn("/signup", self.req("GET", "/login", HIM)[1])
        self.assertIsNone(self.S.one("select 1 from users"))

    def test_only_his_address_sees_it_and_it_closes_after_one_account(self):
        self.S.open_signup(HIM, 30)
        self.assertIn('href="/signup"', self.req("GET", "/login", HIM)[1])
        self.assertNotIn("/signup", self.req("GET", "/login", OTHER)[1])
        self.assertEqual(self.req("GET", "/signup", OTHER)[0].status, 404)
        self.assertEqual(self.req("POST", "/signup", OTHER, FORM)[0].status, 404)
        r, d = self.req("GET", "/signup", HIM)
        self.assertEqual(r.status, 200)
        self.assertIn('name="email"', d)
        bad = dict(FORM, password2="something else entirely")
        self.assertEqual(self.req("POST", "/signup", HIM, bad)[0].status, 400)      # a typo doesn't close it
        r, _ = self.req("POST", "/signup", HIM, FORM)
        self.assertEqual((r.status, r.getheader("Location")), (303, "/login?welcome=1"))
        u = self.S.one("select * from users where email='pac@example.com'")
        self.assertEqual((u["name"], u["admin"]), ("Pac", 0))                         # staff, never admin
        self.assertTrue(u["pw"].startswith("scrypt$"))
        self.assertEqual(self.req("GET", "/signup", HIM)[0].status, 404)              # closed
        self.assertEqual(self.req("POST", "/signup", HIM, dict(FORM, email="two@example.com"))[0].status, 404)

    def test_it_expires(self):
        self.S.open_signup(HIM, 30)
        self.S.run("update ip_signups set expires=?", portal.now() - 1)
        self.assertEqual(self.req("GET", "/signup", HIM)[0].status, 404)


if __name__ == "__main__":
    unittest.main()
