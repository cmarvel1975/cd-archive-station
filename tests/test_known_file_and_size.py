"""Two cheap checks from the research: (1) CIRCL hashlookup (free, no key) tells whether a downloaded file is
a known file in NIST's software reference library; (2) archive.org lists every file's size, so a file whose
size differs from the damaged one cannot be the same file and is not downloaded."""
import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import repair  # noqa: E402
import safety  # noqa: E402


class CirclTests(unittest.TestCase):
    def test_known_file(self):
        body = json.dumps({"FileName": "SETUP.EXE", "ProductName": "Some Game", "source": "NSRL"}).encode()
        with patch.object(safety.urllib.request, "urlopen", lambda req, timeout=0: io.BytesIO(body)):
            r = safety.circl_lookup("a" * 64)
        self.assertTrue(r["known"])
        self.assertIn("Some Game", r.get("product", ""))

    def test_unknown_file(self):
        def nf(req, timeout=0):
            raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, None)
        with patch.object(safety.urllib.request, "urlopen", nf):
            self.assertEqual(safety.circl_lookup("a" * 64), {"known": False})

    def test_verdict_mentions_known_file_and_still_obeys_defender(self):
        with patch.object(safety, "sha256_file", lambda p: "a" * 64), \
                patch.object(safety, "circl_lookup", lambda h: {"known": True, "product": "Some Game"}), \
                patch.object(safety, "defender_scan", lambda p: {"ran": True, "threat": False}):
            v = safety.check("x", None)
        self.assertTrue(v["ok"])
        self.assertIn("known file", v["verdict"])
        with patch.object(safety, "sha256_file", lambda p: "a" * 64), \
                patch.object(safety, "circl_lookup", lambda h: {"known": True}), \
                patch.object(safety, "defender_scan", lambda p: {"ran": True, "threat": True}):
            self.assertFalse(safety.check("x", None)["ok"])

    def test_lookup_failure_does_not_block(self):
        def boom(h):
            raise OSError("offline")
        with patch.object(safety, "sha256_file", lambda p: "a" * 64), patch.object(safety, "circl_lookup", boom), \
                patch.object(safety, "defender_scan", lambda p: {"ran": True, "threat": False}):
            self.assertTrue(safety.check("x", None)["ok"])


class SizeFilterTests(unittest.TestCase):
    def test_same_name_wrong_size_is_not_downloaded(self):
        files = [{"name": "game/BLACK.C00", "size": 1000, "format": ""},
                 {"name": "other/black.c00", "size": 2913000, "format": ""}]
        fetched = []
        with patch.object(repair, "ia_files", lambda i: files), \
                patch.object(repair, "ia_fetch", lambda i, n, d, m: fetched.append(n) or "/tmp/x"):
            list(repair.ia_candidates("item", {"BLACK.C00"}, {2913000}, tempfile.gettempdir()))
        self.assertEqual(fetched, ["other/black.c00"])

    def test_unknown_size_still_matches_by_name(self):
        files = [{"name": "BLACK.C00", "size": 0, "format": ""}]
        fetched = []
        with patch.object(repair, "ia_files", lambda i: files), \
                patch.object(repair, "ia_fetch", lambda i, n, d, m: fetched.append(n) or "/tmp/x"):
            list(repair.ia_candidates("item", {"BLACK.C00"}, {2913000}, tempfile.gettempdir()))
        self.assertEqual(fetched, ["BLACK.C00"])


if __name__ == "__main__":
    unittest.main()
