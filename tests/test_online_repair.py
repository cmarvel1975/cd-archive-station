"""Damaged files can be replaced from the internet, safely:
- sources: Internet Archive (searched automatically by the game's title), http(s) and public FTP links;
  never torrents or magnet links;
- every downloaded file that matches the disc is virus-checked before its bytes are used: VirusTotal by
  fingerprint (SHA-256 only, the file is never uploaded) and Windows Defender; a flagged file is refused.
- the byte-proof rule is unchanged: a file is used only when it equals every byte the disc read."""
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import repair  # noqa: E402
import safety  # noqa: E402
from fakedisc import build_iso  # noqa: E402

COUNT = 200
GAME = bytes(range(256)) * 8 * 40           # 40 sectors
FILES = [("README.TXT", 24, 1), ("GAME.DAT", 100, 40)]
BAD = [110, 111, 112]


def make_disc(d):
    sec = build_iso(COUNT, FILES, {"GAME.DAT": GAME, "README.TXT": b"hello"})
    odir = os.path.join(d, "original")
    os.makedirs(odir)
    with open(os.path.join(odir, "T_Disc_01.iso"), "wb") as f:
        for lba in range(COUNT):
            data = sec.get(lba, bytes(2048))
            f.write(bytes(2048) if lba in BAD else data)
    return odir


class UrlSafetyTests(unittest.TestCase):
    def test_torrents_and_magnets_are_refused(self):
        for u in ["magnet:?xt=urn:btih:abc", "https://archive.org/download/x/x_archive.torrent",
                  "http://example.com/game.TORRENT", "file:///C:/x.zip", "javascript:alert(1)"]:
            self.assertFalse(safety.allowed_url(u)[0], u)

    def test_archive_ftp_and_http_links_are_allowed(self):
        for u in ["https://archive.org/download/alien-legacy/patch.zip", "ftp://ftp.example.org/pub/games/patch.zip",
                  "http://patches.example.com/alien.zip"]:
            self.assertTrue(safety.allowed_url(u)[0], u)

    def test_torrent_files_inside_an_item_are_skipped(self):
        self.assertFalse(safety.allowed_name("alien_archive.torrent"))
        self.assertTrue(safety.allowed_name("GAME.DAT"))


def vt_reply(stats):
    return io.BytesIO(json.dumps({"data": {"attributes": {"last_analysis_stats": stats}}}).encode())


class VirusCheckTests(unittest.TestCase):
    def setUp(self):
        p = patch.object(safety, "circl_lookup", lambda h: {"known": False})   # no network in tests
        p.start(); self.addCleanup(p.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.f = os.path.join(self.tmp.name, "GAME.DAT")
        open(self.f, "wb").write(GAME)

    def tearDown(self):
        self.tmp.cleanup()

    def test_only_the_fingerprint_is_sent(self):
        seen = {}

        def fake(req, timeout=0):
            seen["url"], seen["data"], seen["key"] = req.full_url, req.data, req.get_header("X-apikey")
            return vt_reply({"malicious": 0, "suspicious": 0, "harmless": 60, "undetected": 10})
        with patch.object(safety.urllib.request, "urlopen", fake):
            r = safety.vt_lookup(hashlib.sha256(GAME).hexdigest(), "k" * 64)
        self.assertTrue(seen["url"].endswith("/files/" + hashlib.sha256(GAME).hexdigest()))
        self.assertIsNone(seen["data"])
        self.assertEqual(seen["key"], "k" * 64)
        self.assertEqual(r["malicious"], 0)

    def test_unknown_file_is_reported_unknown(self):
        def fake(req, timeout=0):
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)
        with patch.object(safety.urllib.request, "urlopen", fake):
            self.assertEqual(safety.vt_lookup("0" * 64, "k" * 64), {"unknown": True})

    def test_flagged_by_virustotal_is_refused(self):
        with patch.object(safety, "vt_lookup", lambda h, k: {"malicious": 5, "suspicious": 0, "total": 70}), \
                patch.object(safety, "defender_scan", lambda p: {"ran": True, "threat": False}):
            r = safety.check(self.f, "k" * 64)
        self.assertFalse(r["ok"])
        self.assertIn("VirusTotal", r["verdict"])

    def test_defender_threat_is_refused(self):
        with patch.object(safety, "vt_lookup", lambda h, k: {"unknown": True}), \
                patch.object(safety, "defender_scan", lambda p: {"ran": True, "threat": True}):
            self.assertFalse(safety.check(self.f, "k" * 64)["ok"])

    def test_clean_on_both_is_accepted(self):
        with patch.object(safety, "vt_lookup", lambda h, k: {"malicious": 0, "suspicious": 0, "total": 70}), \
                patch.object(safety, "defender_scan", lambda p: {"ran": True, "threat": False}):
            r = safety.check(self.f, "k" * 64)
        self.assertTrue(r["ok"])
        self.assertEqual(r["sha256"], hashlib.sha256(GAME).hexdigest())

    def test_one_or_two_engines_alone_is_a_warning_not_a_refusal(self):
        # old game programs often trip one or two heuristic engines; Defender has the last word then
        with patch.object(safety, "vt_lookup", lambda h, k: {"malicious": 1, "suspicious": 1, "total": 70}), \
                patch.object(safety, "defender_scan", lambda p: {"ran": True, "threat": False}):
            r = safety.check(self.f, "k" * 64)
        self.assertTrue(r["ok"])
        self.assertIn("1 of 70", r["verdict"])

    def test_no_check_possible_means_refused(self):
        with patch.object(safety, "defender_scan", lambda p: {"ran": False}):
            r = safety.check(self.f, None)
        self.assertFalse(r["ok"])

    def test_no_key_but_defender_clean_is_accepted(self):
        with patch.object(safety, "defender_scan", lambda p: {"ran": True, "threat": False}):
            r = safety.check(self.f, None)
        self.assertTrue(r["ok"])
        self.assertIn("no VirusTotal key", r["verdict"])


class RepairWithChecksTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.odir = make_disc(self.tmp.name)
        self.fdir = os.path.join(self.tmp.name, "fixed")
        self.cand = os.path.join(self.tmp.name, "dl", "GAME.DAT")
        os.makedirs(os.path.dirname(self.cand))
        open(self.cand, "wb").write(GAME)

    def tearDown(self):
        self.tmp.cleanup()

    def test_downloaded_copy_is_checked_then_used(self):
        checked = []
        rep = repair.make_fixed(self.odir, self.fdir, "T_Disc_01", BAD, [os.path.dirname(self.cand)],
                                check=lambda p, label: checked.append(label) or {"ok": True, "verdict": "clean"})
        self.assertEqual([r["path"] for r in rep["repaired"]], ["\\GAME.DAT"])
        self.assertEqual(rep["repaired"][0]["virus_check"], "clean")
        self.assertTrue(checked)

    def test_flagged_copy_is_refused_even_though_it_matches(self):
        rep = repair.make_fixed(self.odir, self.fdir, "T_Disc_01", BAD, [os.path.dirname(self.cand)],
                                check=lambda p, label: {"ok": False, "verdict": "Windows Defender found a threat"})
        self.assertEqual(rep["repaired"], [])
        self.assertTrue(any("Defender" in r["reason"] for r in rep["rejected"]))
        self.assertFalse(os.path.exists(self.fdir))

    def test_links_are_downloaded_and_tried(self):
        def fake_fetch(url, dest_dir, max_bytes=0):
            p = os.path.join(dest_dir, "GAME.DAT")
            os.makedirs(dest_dir, exist_ok=True)
            open(p, "wb").write(GAME)
            return p
        with patch.object(repair, "url_fetch", fake_fetch):
            rep = repair.make_fixed(self.odir, self.fdir, "T_Disc_01", BAD, ["ftp://ftp.example.org/pub/GAME.DAT"],
                                    check=lambda p, label: {"ok": True, "verdict": "clean"})
        self.assertEqual(rep["repaired"][0]["source"], "ftp://ftp.example.org/pub/GAME.DAT")

    def test_torrent_link_is_refused_without_downloading(self):
        with patch.object(repair, "url_fetch", lambda *a, **k: self.fail("downloaded a torrent")):
            rep = repair.make_fixed(self.odir, self.fdir, "T_Disc_01", BAD, ["magnet:?xt=urn:btih:abc"],
                                    check=lambda p, label: {"ok": True, "verdict": "clean"})
        self.assertTrue(any("torrent" in r["reason"].lower() for r in rep["rejected"]))

    def test_automatic_archive_search_by_title(self):
        calls = []
        with patch.object(repair, "ia_search", lambda q, rows=40: calls.append(q) or [{"id": "alien-legacy-cd"}, {"id": "x"}]):
            ids = repair.auto_items("Alien Legacy")
        self.assertIn("alien-legacy-cd", ids)
        self.assertTrue(any("patch" in q.lower() for q in calls))


if __name__ == "__main__":
    unittest.main()


class CompilationSearchTests(unittest.TestCase):
    """A disc of many games keeps each game in its own folder: search for each damaged file's game too."""

    def test_folder_names_of_damaged_files_become_search_titles(self):
        t = repair.search_titles("Games Disc 2", ["\\DOOM\\DOOM.WAD", "\\WING_COM\\WC.EXE", "\\DOOM\\DOOM.EXE",
                                                 "\\README.TXT"])
        self.assertEqual(t, ["Games Disc 2", "Doom", "Wing Com"])

    def test_generic_folders_are_not_titles(self):
        t = repair.search_titles("Alien Legacy", ["\\SETUP\\X.DLL", "\\DATA\\Y.DAT", "\\INSTALL\\Z", "\\DISK1\\A"])
        self.assertEqual(t, ["Alien Legacy"])

    def test_disc_label_titles_are_left_out(self):
        self.assertEqual(repair.search_titles("020526 1619", ["\\QUAKE\\PAK0.PAK"]), ["Quake"])
