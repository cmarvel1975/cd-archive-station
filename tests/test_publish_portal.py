"""tools/publish_portal.py puts a built release on the staff portal, where activated PCs then see it."""
import hashlib
import os
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "portal"))
import publish_portal  # noqa: E402
import server as portal  # noqa: E402


class PublishTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.S = portal.Store(os.path.join(self.tmp.name, "data"))
        portal.Portal.S, portal.Portal.upload_token = self.S, "t" * 40
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), portal.Portal)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        self.files = []
        for name, data in (("CDArchiveStation-1.2.3.msi", b"M" * 300000), ("cd-archive-station-1.2.3-1.noarch.rpm", b"R" * 1234)):
            p = os.path.join(self.tmp.name, name)
            with open(p, "wb") as f:
                f.write(data)
            self.files.append(p)

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.S.db.close()
        self.tmp.cleanup()

    def test_publish_makes_the_version_live_with_checked_files(self):
        publish_portal.publish(self.url, "t" * 40, "1.2.3", self.files, "notes", log=lambda *_: None)
        feed = self.S.feed()
        self.assertEqual(feed["tag_name"], "v1.2.3")
        want = {os.path.basename(p): "sha256:" + hashlib.sha256(open(p, "rb").read()).hexdigest() for p in self.files}
        self.assertEqual({a["name"]: a["digest"] for a in feed["assets"]}, want)

    def test_a_wrong_token_fails_loudly(self):
        with self.assertRaises(RuntimeError) as e:
            publish_portal.publish(self.url, "wrong", "1.2.3", self.files, log=lambda *_: None)
        self.assertIn("401", str(e.exception))
        self.assertIsNone(self.S.feed())


if __name__ == "__main__":
    unittest.main()
