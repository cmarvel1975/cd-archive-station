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
sha = lambda b: hashlib.sha256(b).hexdigest()


class ProgramReleaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.S = portal.Store(self.tmp.name)
        portal.Portal.S, portal.Portal.host, portal.Portal.upload_token = self.S, "software.example.test", TOKEN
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

    def release(self, made, files, channel=CH, upload=True):
        for b in files if upload else ():
            self.assertEqual(self.ask("POST", "/api/v1/programs/file?sha=" + sha(b), b)[0], 200)
        text = json.dumps({"channel": channel, "version": "1.0.0", "made": made, "files": {f"f{i}": [len(b), sha(b)] for i, b in enumerate(files)}})
        return self.ask("POST", f"/api/v1/programs/release?channel={channel}", json.dumps({"list": text, "signature": "ab" * 384})), text

    def test_upload_and_download(self):
        self.assertEqual(json.loads(self.ask("POST", "/api/v1/programs/have", json.dumps([sha(b"one")]))[1])["missing"], [sha(b"one")])
        (code, _), text = self.release(1700000000, [b"one", b""])
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(self.ask("POST", "/api/v1/programs/have", json.dumps([sha(b"one")]))[1])["missing"], [])
        code, d = self.ask("GET", f"/releases/{CH}/latest", token=None)
        self.assertEqual((code, json.loads(d)["list"]), (200, text))
        self.assertEqual(self.ask("GET", "/releases/files/" + sha(b"one"), token=None), (200, b"one"))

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
