"""A fresh read of a mixed-mode disc redump.org doesn't know: the music is offset-corrected and proven by
AccurateRip before the hash list is written, and the CUE gets the disc's catalog number and ISRCs."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdarchive  # noqa: E402
import tools  # noqa: E402
from test_audioverify import SavedDiscTests  # noqa: E402


class Flow(SavedDiscTests):
    def test_fresh_read_is_corrected_and_proven(self):
        parts, cue = self.save(+120)
        base = "x"
        r = {"toc": self.toc, "notes": ["music tracks are not offset-corrected (disc not in redump.org); x"]}
        with mock.patch.object(tools, "_get", side_effect=lambda u, t=30: self.databases()(u)), \
                mock.patch.object(cdarchive, "stage", lambda *a: None), \
                mock.patch.object(cdarchive, "drive_read_offset", lambda: None):
            mc = cdarchive.music_check(self.dir, base, r, align=True)
        self.assertTrue(mc["all_matched"])
        self.assertEqual(r["read_offset_samples"], 120)
        self.assertEqual(r["read_offset_source"], "AccurateRip")
        self.assertEqual(r["notes"], [])
        self.assertTrue(os.path.exists(os.path.join(self.dir, "music_check.json")))

    def test_redump_corrected_read_is_not_moved(self):
        parts, cue = self.save(0)
        before = open(parts[0][0], "rb").read()
        r = {"toc": self.toc, "read_offset_samples": 0}
        with mock.patch.object(tools, "_get", side_effect=lambda u, t=30: self.databases()(u)), \
                mock.patch.object(cdarchive, "stage", lambda *a: None):
            mc = cdarchive.music_check(self.dir, "x", r, align=True)
        self.assertTrue(mc["all_matched"])
        self.assertEqual(before, open(parts[0][0], "rb").read())

    def test_offline_never_fails_the_read(self):
        self.save(0)
        r = {"toc": self.toc}

        def down(u, t=30):
            raise OSError("no network")
        with mock.patch.object(tools, "_get", side_effect=down), mock.patch.object(cdarchive, "stage", lambda *a: None), \
                mock.patch.object(cdarchive, "drive_read_offset", lambda: None):
            mc = cdarchive.music_check(self.dir, "x", r, align=True)
        self.assertFalse(mc["all_matched"])
        self.assertIn("not in AccurateRip or CTDB", mc["summary"])

    def test_cue_gets_catalog_and_isrc(self):
        parts, cue = self.save(0)
        cdarchive.write_disc_meta_cue(self.dir, "x", {"mcn": "0724384260729", "isrc": {"3": "USEM39100001"}})
        txt = open(cue, encoding="utf-8").read().splitlines()
        self.assertEqual(txt[0], "CATALOG 0724384260729")
        i = txt.index("  TRACK 03 AUDIO")
        self.assertEqual(txt[i + 1], "    ISRC USEM39100001")
        import audioverify
        self.assertEqual(len(audioverify.parts_from_cue(cue, self.toc)), 3)


del SavedDiscTests

if __name__ == "__main__":
    unittest.main()
