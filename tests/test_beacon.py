"""A friend's share link changes every time they start sharing (Cloudflare quick tunnel). Each station posts
its current link, sealed with a key only its invited friends get, to a public notice board (ntfy.sh by
default). A friend's station that can't reach the old link looks there and moves to the new one by itself."""
import json
import os
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import beacon  # noqa: E402
import share  # noqa: E402
from test_network import NetworkBase, wait  # noqa: E402

import unittest  # noqa: E402


class FakeBoard:
    """ntfy-style board: POST /<topic> keeps a message, GET /<topic>/json?poll=1 lists them as NDJSON."""

    def __init__(self):
        self.msgs = {}
        board = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                topic = self.path.strip("/")
                board.msgs.setdefault(topic, []).append({"event": "message", "time": int(time.time()),
                                                         "message": self.rfile.read(n).decode()})
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"{}")

            def do_GET(self):
                p = urllib.parse.urlsplit(self.path)
                topic = p.path.strip("/").split("/")[0]
                body = "".join(json.dumps(m) + "\n" for m in board.msgs.get(topic, [])).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"


class SealTests(unittest.TestCase):
    def test_sealed_notice_opens_only_with_its_key_and_hides_the_link(self):
        key = beacon.new_key()
        s = beacon.seal(key, {"url": "https://abc-def.trycloudflare.com", "t": 5})
        self.assertNotIn("trycloudflare", s)
        self.assertEqual(beacon.unseal(key, s)["url"], "https://abc-def.trycloudflare.com")
        self.assertIsNone(beacon.unseal(beacon.new_key(), s))
        bad = s[:-3] + ("A" if s[-3] != "A" else "B") + s[-2:]
        self.assertIsNone(beacon.unseal(key, bad))
        self.assertIsNone(beacon.unseal(key, "not a notice"))

    def test_topic_is_unguessable_and_stable(self):
        key = beacon.new_key()
        self.assertEqual(beacon.topic(key), beacon.topic(key))
        self.assertRegex(beacon.topic(key), r"^cdas-[0-9a-f]{32}$")
        self.assertNotEqual(beacon.topic(key), beacon.topic(beacon.new_key()))


class LinkMoveTests(NetworkBase):
    def setUp(self):
        super().setUp()
        self.board = FakeBoard()
        self.f.S.beacon_server = self.board.url

    def tearDown(self):
        self.board.srv.shutdown()
        super().tearDown()

    def _move_friend(self):
        """The friend restarts sharing: same station, new link."""
        self.f.srv.shutdown()
        h = type("H", (share.GuestHandler,), {"S": self.f.S})
        self.f.srv = ThreadingHTTPServer(("127.0.0.1", 0), h)
        threading.Thread(target=self.f.srv.serve_forever, daemon=True).start()
        self.f.url = f"http://127.0.0.1:{self.f.srv.server_address[1]}"
        self.assertTrue(self.f.S.publish_link(self.f.url))

    def test_friend_station_follows_the_new_link_by_itself(self):
        fr = self.add()
        old = fr["url"]
        self.assertEqual(self.N.friend(fr["id"])["beacon"]["server"], self.board.url)
        self.assertNotIn("key", self.N.friend(fr["id"])["beacon"])         # the key is kept with the secrets
        self._move_friend()
        self.N.refresh(fr["id"])
        f = self.N.friend(fr["id"])
        self.assertNotEqual(f["url"], old)
        self.assertEqual(f["url"], self.f.url)
        self.assertTrue(self.N.cache[fr["id"]]["online"])

    def test_a_forged_or_old_notice_is_ignored(self):
        fr = self.add()
        old = fr["url"]
        topic = self.N.friend(fr["id"])["beacon"]["topic"]
        forged = beacon.seal(beacon.new_key(), {"url": "http://127.0.0.1:9", "t": time.time() + 99})
        self.board.msgs.setdefault(topic, []).append({"event": "message", "time": 1, "message": forged})
        self.f.srv.shutdown()                                               # friend offline, nothing new posted
        self.N.refresh(fr["id"])
        self.assertEqual(self.N.friend(fr["id"])["url"], old)
        self.assertFalse(self.N.cache[fr["id"]]["online"])

    def test_no_board_when_the_owner_turned_it_off(self):
        self.f.S.beacon_server = None
        fr = self.add()
        self.assertNotIn("beacon", self.N.friend(fr["id"]))
        self.assertFalse(self.f.S.publish_link(self.f.url))


if __name__ == "__main__":
    unittest.main()
