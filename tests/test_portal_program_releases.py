"""Signed releases of our other programs: stored by hash, handed out by secret address, older ones forgotten."""
import hashlib
import http.client
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "portal"))
import program_releases  # noqa: E402
import server as portal  # noqa: E402

CH, TOKEN = "thing-" + "a" * 24, "u" * 40
# A made-up RSA pair for these tests only.
_p, _q = (1 << 1279) - 1, (1 << 2203) - 1
N, D = _p * _q, pow(65537, -1, (_p - 1) * (_q - 1))


def sign(text, size=(N.bit_length() + 7) // 8):
    tail = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(text.encode()).digest()
    return pow(int.from_bytes(b"\0\1" + b"\xff" * (size - 3 - len(tail)) + b"\0" + tail, "big"), D, N).to_bytes(size, "big").hex()


sha = lambda b: hashlib.sha256(b).hexdigest()


class ProgramReleaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.S = portal.Store(self.tmp.name)
        portal.Portal.S, portal.Portal.host, portal.Portal.upload_token = self.S, "software.example.test", "c" * 40
        portal.Portal.program_token, portal.Portal.program_keys = TOKEN, {"thing": N}
        portal.PROGRAM_LIMIT.hits.clear()
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), portal.Portal)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.S.db.close()
        self.tmp.cleanup()

    def ask(self, how, path, body=None, token=TOKEN):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=10)
        c.request(how, path, body, {"Authorization": "Bearer " + token} if token else {})
        r = c.getresponse()
        d = r.read()
        c.close()
        return r.status, d

    def release(self, made, files, channel=CH, upload=True, signature=None):
        for b in files if upload else ():
            self.assertEqual(self.ask("POST", "/api/v1/programs/file?sha=" + sha(b), b)[0], 200)
        text = json.dumps({"channel": channel, "version": "1.0.0", "made": made, "files": {f"f{i}": [len(b), sha(b)] for i, b in enumerate(files)}})
        return self.ask("POST", f"/api/v1/programs/release?channel={channel}", json.dumps({"list": text, "signature": signature or sign(text)})), text

    def test_upload_and_download(self):
        self.assertEqual(json.loads(self.ask("POST", "/api/v1/programs/have", json.dumps([sha(b"one")]))[1])["missing"], [sha(b"one")])
        (code, _), text = self.release(1700000000, [b"one", b""])
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(self.ask("POST", "/api/v1/programs/have", json.dumps([sha(b"one")]))[1])["missing"], [])
        code, d = self.ask("GET", f"/releases/{CH}/latest", token=None)
        self.assertEqual((code, json.loads(d)["list"]), (200, text))
        self.assertEqual(self.ask("GET", "/releases/files/" + sha(b"one"), token=None), (200, b"one"))

    def test_a_stolen_token_is_not_enough(self):
        (code, _), text = self.release(1700000000, [b"good"])
        self.assertEqual(code, 200)
        for bad in ("ab" * (len(sign("x")) // 2), sign("something else"), "00" * 384, "ff" * (len(sign("x")) // 2)):
            self.assertEqual(self.release(1800000000, [b"evil"], signature=bad)[0][0], 400)
        self.assertEqual(self.release(1800000000, [b"evil"], channel="other-" + "a" * 24)[0][0], 400)   # no key for it
        self.assertEqual(json.loads(self.ask("GET", f"/releases/{CH}/latest", token=None)[1])["list"], text)
        self.assertEqual(self.ask("POST", "/api/v1/programs/have", b"[]", token="c" * 40)[0], 401)       # the CI runner's token

    def test_refused(self):
        self.assertEqual(self.ask("POST", "/api/v1/programs/file?sha=" + sha(b"x"), b"x", token=None)[0], 401)
        self.assertEqual(self.ask("POST", "/api/v1/programs/release?channel=" + CH, b"{}", token="wrong")[0], 401)
        self.assertEqual(self.ask("POST", "/api/v1/programs/file?sha=" + sha(b"x"), b"y")[0], 400)
        self.assertEqual(self.ask("POST", "/api/v1/programs/file?sha=../../x", b"y")[0], 400)
        self.assertEqual(self.ask("POST", "/api/v1/programs/have", b"[\"../x\"]")[0], 400)
        self.assertEqual(self.ask("POST", "/api/v1/programs/have", b"{nonsense")[0], 400)
        self.assertEqual(self.release(1700000000, [b"not here"], upload=False)[0][0], 400)
        self.assertEqual(self.release(1700000000, [b"a"], channel="../../etc")[0][0], 400)
        for p in ("/releases/", "/releases/files/", f"/releases/files/..%2f..%2fportal.db", "/releases/files/" + "0" * 64,
                  f"/releases/{CH}/latest", "/releases/other-" + "b" * 24 + "/latest", f"/releases/{CH}"):
            self.assertEqual(self.ask("GET", p, token=None)[0], 404, p)
        root = os.path.join(self.tmp.name, "programs", "files")
        self.assertEqual([n for n in os.listdir(root) if n.endswith(".part")], [])

    def test_old_ones_are_forgotten_and_never_come_back(self):
        for i in range(5):
            self.assertEqual(self.release(1700000000 + i, [b"shared", b"only %d" % i])[0][0], 200)
        store = program_releases.Store(self.tmp.name)
        self.assertEqual(len(store.releases(CH)), program_releases.KEEP)
        self.assertEqual(self.release(1700000001, [b"old"])[0][0], 400)
        with mock.patch.object(program_releases.time, "time", lambda t=time.time(): t + 90000):
            store.clean()
        self.assertEqual([bool(store.file(sha(b"only %d" % i))) for i in range(5)], [False, False, True, True, True])
        self.assertTrue(store.file(sha(b"shared")))
        self.assertIsNone(store.file(sha(b"old")))


if __name__ == "__main__":
    unittest.main()
