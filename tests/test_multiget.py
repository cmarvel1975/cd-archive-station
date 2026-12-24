"""Large downloads in parallel pieces from every server that has the file (multiget.py): owner 12-23 "for large
downloads we would like multi-segment download from multiple sources"."""
import hashlib
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import multiget

DATA = bytes(range(256)) * 4096 * 10          # 10 MB
SHA1 = hashlib.sha1(DATA).hexdigest()


class Resp(io.BytesIO):
    def __init__(self, body, status, headers):
        super().__init__(body)
        self.status, self.headers = status, headers

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class SlowResp(Resp):
    def read(self, n=-1):
        import time
        time.sleep(0.2)
        return super().read(min(n if n > 0 else 1 << 16, 1 << 16))


class Servers:
    """Fake mirrors: mode per host = ok | down | norange | short | wrongrange | flaky."""
    def __init__(self, modes, data=DATA):
        self.modes, self.data, self.hits, self.lock = dict(modes), data, {}, threading.Lock()

    def __call__(self, req, timeout=60):
        host = req.full_url.split("/")[2]
        mode = self.modes[host]
        rng = req.get_header("Range")
        with self.lock:
            self.hits[host] = self.hits.get(host, 0) + 1
            n = self.hits[host]
        if mode == "down" or (mode == "flaky" and n % 2):
            raise OSError("connection reset")
        if mode == "norange" or not rng:
            return Resp(self.data, 200, {"Content-Length": str(len(self.data))})
        a, b = (int(x) for x in rng.split("=")[1].split("-"))
        body = self.data[a:b + 1]
        if mode == "short":
            body = body[: len(body) // 2]
        cr = f"bytes {a + (1 if mode == 'wrongrange' else 0)}-{b}/{len(self.data)}"
        return (SlowResp if mode == "slow" else Resp)(body, 206, {"Content-Range": cr, "Content-Length": str(len(body))})


URLS = ["https://ia1.us.archive.org/1/items/x/game.iso", "https://ia2.us.archive.org/1/items/x/game.iso",
        "https://dn3.ca.archive.org/0/items/x/game.iso"]


class MultiGetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.out = os.path.join(self.temp.name, "game.iso")

    def tearDown(self):
        self.temp.cleanup()

    def get(self, servers, urls=URLS, **kw):
        kw.setdefault("chunk", 1 << 20)
        return multiget.fetch(urls, self.out, len(DATA), SHA1, opener=servers, **kw)

    def test_pieces_come_from_every_server_and_join_up(self):
        s = Servers({"ia1.us.archive.org": "ok", "ia2.us.archive.org": "ok", "dn3.ca.archive.org": "ok"})
        r = self.get(s)
        self.assertEqual(Path(self.out).read_bytes(), DATA)
        self.assertEqual(len([u for u, n in r["sources"].items() if n]), 3)
        self.assertEqual(sum(r["sources"].values()), len(DATA))
        self.assertFalse(os.path.exists(self.out + ".part") or os.path.exists(self.out + ".part.json"))

    def test_a_server_that_is_down_or_flaky_is_worked_around(self):
        s = Servers({"ia1.us.archive.org": "down", "ia2.us.archive.org": "flaky", "dn3.ca.archive.org": "ok"})
        r = self.get(s)
        self.assertEqual(Path(self.out).read_bytes(), DATA)
        self.assertEqual(r["sources"][URLS[0]], 0)

    def test_every_piece_and_server_shows_on_the_connections_board(self):
        import dlconns
        board = dlconns.Board()
        s = Servers({"ia1.us.archive.org": "down", "ia2.us.archive.org": "ok", "dn3.ca.archive.org": "ok"})
        self.get(s, board=board, name="game.iso")
        rows = board.snapshot()["conns"]
        done = [r for r in rows if r["state"] == "done"]
        self.assertEqual(len(done), 10)                      # 10 pieces of 1 MB, each done once
        self.assertEqual(len({r["piece"] for r in done}), 10)
        self.assertTrue(all(r["piece"].endswith(" of 10") and r["file"] == "game.iso" for r in rows))
        self.assertEqual({r["server"] for r in done}, {"ia2.us.archive.org", "dn3.ca.archive.org"})
        failed = [r for r in rows if r["state"] == "failed"]
        self.assertTrue(failed and all(r["server"] == "ia1.us.archive.org" and "reset" in r["note"] for r in failed))
        self.assertTrue(any("Lost ia1.us.archive.org" in e["text"] for e in board.snapshot()["log"]))

    def test_short_or_wrong_pieces_are_never_written_as_good(self):
        s = Servers({"ia1.us.archive.org": "short", "ia2.us.archive.org": "wrongrange", "dn3.ca.archive.org": "ok"})
        self.get(s)
        self.assertEqual(Path(self.out).read_bytes(), DATA)

    def test_no_server_works(self):
        s = Servers({"ia1.us.archive.org": "down", "ia2.us.archive.org": "down", "dn3.ca.archive.org": "down"})
        with self.assertRaisesRegex(RuntimeError, "carry on"):
            self.get(s)
        self.assertTrue(os.path.exists(self.out + ".part"))

    def test_servers_without_range_support_mean_one_stream(self):
        s = Servers({"ia1.us.archive.org": "norange"})
        with self.assertRaises(multiget.NoRanges):
            self.get(s, urls=URLS[:1])

    def test_stop_keeps_the_pieces_and_the_next_try_fetches_only_the_rest(self):
        s = Servers({"ia1.us.archive.org": "ok", "ia2.us.archive.org": "ok", "dn3.ca.archive.org": "ok"})
        calls = []

        def stop():
            calls.append(1)
            return len(calls) > 5
        with self.assertRaisesRegex(RuntimeError, "stopped"):
            self.get(s, cancelled=stop, connections=1)
        rec = json.loads(Path(self.out + ".part.json").read_text())
        done = len(rec["done"])
        self.assertGreater(done, 0)
        s2 = Servers(s.modes)
        r = self.get(s2)
        self.assertEqual(Path(self.out).read_bytes(), DATA)
        self.assertLessEqual(sum(r["sources"].values()), len(DATA) - done * (1 << 20))

    def test_an_old_single_stream_part_file_is_kept(self):
        Path(self.out + ".part").write_bytes(DATA[: 3 * (1 << 20) + 5])
        s = Servers({"ia1.us.archive.org": "ok"})
        r = self.get(s, urls=URLS[:1])
        self.assertEqual(Path(self.out).read_bytes(), DATA)
        self.assertEqual(sum(r["sources"].values()), len(DATA) - 3 * (1 << 20))

    def test_a_wrong_sha1_deletes_the_download(self):
        bad = bytearray(DATA); bad[5] ^= 1
        s = Servers({"ia1.us.archive.org": "ok", "ia2.us.archive.org": "ok", "dn3.ca.archive.org": "ok"}, data=bytes(bad))
        with self.assertRaisesRegex(RuntimeError, "SHA-1"):
            self.get(s)
        self.assertFalse(os.path.exists(self.out + ".part") or os.path.exists(self.out))

    def test_progress_only_goes_up_and_ends_at_the_size(self):
        s = Servers({"ia1.us.archive.org": "ok", "ia2.us.archive.org": "ok", "dn3.ca.archive.org": "ok"})
        seen = []
        self.get(s, progress=lambda a, b: seen.append((a, b)))
        self.assertEqual(seen[-1], (len(DATA), len(DATA)))
        self.assertEqual([a for a, _ in seen], sorted(a for a, _ in seen))

    def test_a_very_slow_server_does_not_hold_up_the_download(self):
        import time
        s = Servers({"ia1.us.archive.org": "ok", "ia2.us.archive.org": "ok", "dn3.ca.archive.org": "slow"})
        t = time.monotonic()
        r = self.get(s, connections=3)
        self.assertEqual(Path(self.out).read_bytes(), DATA)
        self.assertLess(time.monotonic() - t, 3.0)          # one slow 1 MB piece alone would take 3.2 s
        self.assertEqual(r["sources"][URLS[2]], 0)           # its piece was fetched again elsewhere and won

    def test_connections_are_capped(self):
        live, peak, lock = [0], [0], threading.Lock()
        base = Servers({"ia1.us.archive.org": "ok", "ia2.us.archive.org": "ok", "dn3.ca.archive.org": "ok"})

        def counting(req, timeout=60):
            with lock:
                live[0] += 1
                peak[0] = max(peak[0], live[0])
            try:
                return Resp(base(req, timeout).read(), 206, base(req, timeout).headers)
            finally:
                with lock:
                    live[0] -= 1
        self.get(counting, connections=2)
        self.assertLessEqual(peak[0], 2)

    def test_one_server_never_gets_more_than_four_connections(self):
        live, peak, lock = [0], [0], threading.Lock()
        base = Servers({"ia1.us.archive.org": "ok"})

        def counting(req, timeout=60):
            with lock:
                live[0] += 1
                peak[0] = max(peak[0], live[0])
            try:
                import time
                time.sleep(0.02)
                r = base(req, timeout)
                return Resp(r.read(), r.status, r.headers)
            finally:
                with lock:
                    live[0] -= 1
        self.get(counting, urls=URLS[:1], connections=8)
        self.assertLessEqual(peak[0], multiget.PER_SERVER)
        self.assertEqual(Path(self.out).read_bytes(), DATA)


class MirrorTests(unittest.TestCase):
    def test_mirror_urls_come_only_from_archive_org_servers(self):
        meta = {"d1": "ia600804.us.archive.org", "d2": "ia800804.us.archive.org", "dir": "/12/items/Quake",
                "workable_servers": ["ia800804.us.archive.org", "ia600804.us.archive.org", "evil.example.com"],
                "alternate_locations": {"workable": [{"server": "dn710703.ca.archive.org", "dir": "/0/items/Quake"},
                                                     {"server": "x.archive.org.evil.net", "dir": "/0/items/Quake"}]}}
        import iaget
        urls = iaget.mirror_urls(meta, "Quake", "CD 1/Quake 2.bin")
        self.assertEqual(urls, ["https://ia800804.us.archive.org/12/items/Quake/CD%201/Quake%202.bin",
                                "https://ia600804.us.archive.org/12/items/Quake/CD%201/Quake%202.bin",
                                "https://dn710703.ca.archive.org/0/items/Quake/CD%201/Quake%202.bin",
                                "https://archive.org/download/Quake/CD%201/Quake%202.bin"])
        self.assertEqual(iaget.mirror_urls({}, "Quake", "a.iso"), ["https://archive.org/download/Quake/a.iso"])
        self.assertEqual(iaget.mirror_urls({"workable_servers": ["ia1.us.archive.org"], "dir": "/../etc"}, "Quake", "a.iso"),
                         ["https://archive.org/download/Quake/a.iso"])


if __name__ == "__main__":
    unittest.main()


class WiredInTests(unittest.TestCase):
    """Internet Archive Search downloads and repair's archive.org downloads both use the pieces for big files."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.meta = {"workable_servers": ["ia1.us.archive.org", "ia2.us.archive.org"], "dir": "/1/items/x",
                     "files": [{"name": "game.iso", "size": str(len(DATA)), "sha1": SHA1}]}

    def tearDown(self):
        self.temp.cleanup()

    def test_search_download_of_a_big_file_comes_in_pieces_from_the_mirrors(self):
        from unittest.mock import patch
        import iaget
        s = Servers({"ia1.us.archive.org": "ok", "ia2.us.archive.org": "ok", "archive.org": "ok"})
        disc = {"name": "game.iso", "files": [{"name": "game.iso", "size": len(DATA), "sha1": SHA1}]}
        seen = []
        with patch.object(multiget, "SPLIT_AT", 1 << 20), patch.object(multiget, "CHUNK", 1 << 20), patch.object(iaget, "_get_json", return_value=self.meta), \
                patch.object(iaget, "_open", side_effect=s):
            p = iaget.download("x", disc, self.temp.name, progress=lambda a, b: seen.append((a, b)))
        self.assertEqual(Path(p).read_bytes(), DATA)
        self.assertGreater(s.hits.get("ia1.us.archive.org", 0) + s.hits.get("ia2.us.archive.org", 0), 1)
        self.assertEqual(seen[-1], (len(DATA), len(DATA)))

    def test_repair_fetch_of_a_big_image_comes_in_pieces_and_is_sha1_checked(self):
        from unittest.mock import patch
        import repair
        s = Servers({"ia1.us.archive.org": "ok", "ia2.us.archive.org": "ok", "archive.org": "ok"})
        with patch.object(multiget, "SPLIT_AT", 1 << 20), patch.object(multiget, "CHUNK", 1 << 20), patch.object(repair, "_ia_meta", return_value=self.meta), \
                patch.object(multiget, "_open", side_effect=s):
            p = repair.ia_fetch("x", "game.iso", self.temp.name)
        self.assertEqual(Path(p).read_bytes(), DATA)
        self.assertGreater(s.hits.get("ia1.us.archive.org", 0), 0)
        self.assertGreater(s.hits.get("ia2.us.archive.org", 0), 0)
        bad = dict(self.meta, files=[{"name": "game.iso", "size": str(len(DATA)), "sha1": "0" * 40}])
        with patch.object(multiget, "SPLIT_AT", 1 << 20), patch.object(repair, "_ia_meta", return_value=bad), \
                patch.object(multiget, "_open", side_effect=Servers(s.modes)):
            with self.assertRaisesRegex(RuntimeError, "SHA-1"):
                repair.ia_fetch("x", "game.iso", os.path.join(self.temp.name, "2"))

    def test_repair_fetch_of_a_file_inside_a_zip_stays_one_stream(self):
        from unittest.mock import patch
        import repair
        with patch.object(repair, "_ia_meta", return_value=self.meta), patch.object(multiget, "fetch") as mf, \
                patch.object(repair.urllib.request, "urlopen", return_value=Resp(b"abc", 200, {"Content-Length": "3"})):
            p = repair.ia_fetch("x", "games.zip/game.iso", self.temp.name)
        mf.assert_not_called()
        self.assertEqual(Path(p).read_bytes(), b"abc")
