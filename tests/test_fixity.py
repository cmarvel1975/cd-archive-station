"""Library health check: saved files are compared with the checksums written when the disc was read."""
import datetime
import hashlib
import json
import os
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import fixity  # noqa: E402
import readrecord  # noqa: E402


def saved_disc(root, pkg, files):
    d = os.path.join(root, pkg, "Disc_01")
    os.makedirs(d)
    with open(os.path.join(d, f"{pkg}_Disc_01.hashes.txt"), "w") as m:
        m.write(f"# {pkg}\n# file | size | crc32 | md5 | sha1 | sha256\n")
        for name, data in files.items():
            open(os.path.join(d, name), "wb").write(data)
            m.write(f"{name} | {len(data)} | 0 | x | x | {hashlib.sha256(data).hexdigest()}\n")
    return d


class FixityTests(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.lib = self.t.name
        self.orig = os.path.join(self.lib, "original")

    def tearDown(self):
        self.t.cleanup()

    def test_clean_library(self):
        saved_disc(self.orig, "Malkari", {"a.bin": b"x" * 5000, "a.cue": b"cue"})
        res = fixity.save(self.lib, fixity.check([self.orig]))
        self.assertEqual(res["damaged"], 0)
        self.assertEqual(res["counts"]["ok"], 2)
        self.assertIn("[!TIP]", open(os.path.join(self.lib, "LIBRARY_HEALTH.md")).read())

    def test_flipped_bit_missing_and_truncated(self):
        d = saved_disc(self.orig, "Mafia", {"t1.bin": b"\0" * 4096, "t2.bin": b"\1" * 100, "x.iso": b"iso" * 10})
        with open(os.path.join(d, "t1.bin"), "r+b") as f:
            f.seek(1000)
            f.write(b"\x01")                         # one flipped bit, same size
        os.remove(os.path.join(d, "t2.bin"))
        open(os.path.join(d, "x.iso"), "wb").write(b"iso")
        saved_disc(self.orig, "Good", {"g.bin": b"ok"})
        res = fixity.save(self.lib, fixity.check([self.orig]))
        states = {r["name"]: r["state"] for x in res["discs"] for r in x["files"]}
        self.assertEqual(states, {"t1.bin": "changed", "t2.bin": "missing", "x.iso": "size", "g.bin": "ok"})
        self.assertEqual(res["damaged"], 1)
        rep = open(os.path.join(self.lib, "LIBRARY_HEALTH.md")).read()
        self.assertIn("Mafia", rep)
        self.assertIn("[!WARNING]", rep)
        last = fixity.last(self.lib)
        self.assertEqual(last["damaged"], 1)
        self.assertFalse(last["due"])

    def test_quick_mode_checks_sizes_only(self):
        d = saved_disc(self.orig, "Q", {"a.bin": b"abcd"})
        open(os.path.join(d, "a.bin"), "wb").write(b"abcX")
        self.assertEqual(fixity.check([self.orig], quick=True)["counts"]["changed"], 0)
        self.assertEqual(fixity.check([self.orig])["counts"]["changed"], 1)

    def test_due_and_history(self):
        self.assertTrue(fixity.last(self.lib)["never"])
        saved_disc(self.orig, "H", {"a.bin": b"1"})
        old = datetime.datetime.now() - datetime.timedelta(days=200)
        fixity.save(self.lib, fixity.check([self.orig]), now=old)
        self.assertTrue(fixity.last(self.lib)["due"])
        fixity.save(self.lib, fixity.check([self.orig]))
        js = json.load(open(os.path.join(self.lib, fixity.STATE_FILE)))
        self.assertEqual(len(js["history"]), 2)


class MovieHealthTests(unittest.TestCase):
    """Movies carry sha256sum lists; the check reads those too and keeps "unchanged" apart from "complete"."""
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.lib = self.temp.name
        self.movies = os.path.join(self.lib, "movies")

    def movie(self, title="Home", content=b"vob", bad=0, manifest=True):
        d = os.path.join(self.movies, title, "Disc_01")
        os.makedirs(os.path.join(d, "original"))
        with open(os.path.join(d, "original", "a.vob"), "wb") as f:
            f.write(content)
        with open(os.path.join(d, title + "_Disc_01.hashes.txt"), "w", encoding="utf-8") as f:
            f.write(hashlib.sha256(content).hexdigest() + "  original/a.vob\n")
        if manifest:
            readrecord.write(d, readrecord.build([{"path": "a.vob", "bytes": 1 << 20, "unreadable_sectors": bad}]))
        return d

    def report(self, **kw):
        res = fixity.save(self.lib, fixity.check([self.movies], **kw))
        with open(os.path.join(self.lib, fixity.REPORT_FILE), encoding="utf-8-sig") as f:
            return res, f.read()

    def test_a_changed_movie_file_is_found(self):
        d = self.movie()
        self.assertTrue(fixity.check([self.movies])["discs"][0]["ok"])
        with open(os.path.join(d, "original", "a.vob"), "wb") as f:
            f.write(b"vOb")
        self.assertEqual(fixity.check([self.movies])["counts"]["changed"], 1)

    def test_read_errors_are_reported_next_to_a_good_checksum(self):
        self.movie(bad=3)
        res, text = self.report()
        self.assertEqual((res["damaged"], res["incomplete"]), (0, 1))
        self.assertIn("[!TIP]", text)
        self.assertIn("not complete copies", text)
        self.assertIn("3 sector(s) could not be read", text)
        self.assertEqual(fixity.last(self.lib)["incomplete"], 1)

    def test_read_errors_never_hide_damage_on_disk(self):
        self.movie("Scratched", bad=3)
        d = self.movie("Rotten")
        os.remove(os.path.join(d, "original", "a.vob"))
        res, text = self.report()
        self.assertEqual((res["damaged"], res["incomplete"]), (1, 1))
        self.assertIn("changed or went missing", text)
        self.assertIn("not complete copies", text)
        self.assertNotIn("[!TIP]", text)

    def test_a_clean_movie_is_not_called_equal_to_its_disc(self):
        self.movie()
        _, text = self.report()
        self.assertIn("not compared with the disc", text)
        self.assertIn("do not prove", text)

    def test_a_damaged_record_is_reported(self):
        d = self.movie()
        with open(os.path.join(d, readrecord.NAME), "w") as f:
            f.write('{"schema_version": 1, ')
        res, text = self.report()
        self.assertEqual((res["incomplete"], res["record_damaged"]), (0, 1))
        self.assertIn("record of the read is damaged", text)

    def test_an_older_copy_has_nothing_recorded(self):
        self.movie(manifest=False)
        res, text = self.report()
        self.assertEqual(res["reads"], {"not_recorded": 1})
        self.assertIn("Nothing recorded", text)

    def test_an_empty_checksum_list_is_not_all_fine(self):
        d = self.movie()
        open(os.path.join(d, "Home_Disc_01.hashes.txt"), "w").close()
        res, text = self.report()
        self.assertEqual(res["damaged"], 1)
        self.assertIn("could not be checked", text)

    def test_a_file_the_disk_can_not_read_does_not_stop_the_check(self):
        self.movie("A")
        self.movie("B")
        real = fixity.sha256

        def sha(p, *a):
            if os.sep + "A" + os.sep in p:
                raise OSError(5, "Input/output error")
            return real(p, *a)
        with unittest.mock.patch.object(fixity, "sha256", sha):
            res = fixity.check([self.movies])
        self.assertEqual([x["ok"] for x in res["discs"]], [False, True])
        self.assertEqual(res["counts"]["unreadable"], 1)

    def test_a_list_can_not_point_outside_the_folder(self):
        d = self.movie()
        with open(os.path.join(d, "Home_Disc_01.hashes.txt"), "a", encoding="utf-8") as f:
            f.write("a" * 64 + "  ../../../secret.txt\n" + "b" * 64 + "  C:\\secret.txt\n")
        self.assertEqual(list(fixity.read_manifest(os.path.join(d, "Home_Disc_01.hashes.txt"))), ["original/a.vob"])

    def test_the_report_keeps_real_names_and_shows_right_in_old_windows_programs(self):
        self.movie("Ast\u00e9rix_\u65e5\u672c", bad=1)
        _, text = self.report()
        self.assertIn("Ast\u00e9rix_\u65e5\u672c", text)
        with open(os.path.join(self.lib, fixity.REPORT_FILE), "rb") as f:
            raw = f.read()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"), "without the mark Windows guesses its old code page")
        own = text.replace("Ast\u00e9rix_\u65e5\u672c", "")
        self.assertTrue(own.isascii(), "the report's own words must be plain ASCII")

    def test_a_quick_check_does_not_claim_checksums(self):
        self.movie()
        _, text = self.report(quick=True)
        self.assertIn("contents were not read", text)
        self.assertNotIn("still matches the checksum", text)

    def test_the_vault_will_not_replace_a_good_copy_with_a_changed_movie(self):
        import vault
        self.movie()
        self.assertEqual(vault.known_hashes(self.lib)["movies/Home/Disc_01/original/a.vob"], hashlib.sha256(b"vob").hexdigest())

    def test_the_health_command_checks_the_movies_folder(self):
        import argparse
        import io
        from contextlib import redirect_stdout
        import cdarchive
        d = self.movie(bad=2)
        with open(os.path.join(d, "original", "a.vob"), "wb") as f:
            f.write(b"vOb")
        quiet = {n: lambda *a, **k: None for n in ("stage", "log_session", "applog")}
        out = io.StringIO()
        with unittest.mock.patch.multiple(cdarchive, LIB=self.lib, ROOT=os.path.join(self.lib, "original"),
                                          FIXED_ROOT=os.path.join(self.lib, "fixed"), PATCHED_ROOT=os.path.join(self.lib, "patched"),
                                          recheck_standard_reads=lambda: [], **quiet), redirect_stdout(out):
            cdarchive.cmd_health(argparse.Namespace(quick=False, repair=False))
        self.assertIn("1 damaged", out.getvalue())
        self.assertIn("not a complete copy", out.getvalue())


if __name__ == "__main__":
    unittest.main()
