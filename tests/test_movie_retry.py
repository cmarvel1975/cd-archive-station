"""Make the movie again from the saved original, without the disc (ROADMAP phase 7: retry from retained archives)."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import movies


def fake_encode(ff, inputs, out, *args, **kwargs):
    Path(out).write_bytes(b"encoded mp4" * 64)
    return [out]


def failing_encode(*args, **kwargs):
    raise RuntimeError("FFmpeg could not encode this video: out of disk")


class MovieRetryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / "disc" / "home-video.mpg"
        self.source.parent.mkdir()
        self.source.write_bytes(b"original video bytes" * 256)
        self.scan = {"source": str(self.source.parent), "kind": "files", "label": "HOMEVIDEO", "whole_disc": False,
                     "items": [{"id": "1", "name": self.source.name, "files": [str(self.source)],
                                "size": self.source.stat().st_size}]}
        self.lib = self.root / "movies"
        self.dest = self.lib / "Christmas_1994" / "Disc_01"
        self.original = self.dest / "original" / self.source.name

    def tearDown(self):
        self.temp.cleanup()

    def tools(self, encode):
        return (patch.object(movies.tools, "ffmpeg", return_value="ffmpeg"), patch.object(movies, "probe", return_value=60),
                patch.object(movies, "encode", side_effect=encode))

    def backup(self, encode, **kw):
        a, b, c = self.tools(encode)
        with a, b, c:
            return movies.backup(self.scan, ["1"], str(self.lib), "Christmas 1994", log=lambda _: None,
                                 status=lambda *_: None, codec="h264", **kw)

    def fail_once(self):
        with self.assertRaises(RuntimeError):
            self.backup(failing_encode, quality="high")

    def retry(self, encode=fake_encode, **kw):
        a, b, c = self.tools(encode)
        with a, b, c:
            return movies.retry(str(self.lib), "Christmas_1994", 1, log=lambda _: None, status=lambda *_: None, **kw)

    def test_a_failed_encode_writes_what_is_needed_to_try_again(self):
        self.fail_once()
        self.assertTrue(self.original.is_file())
        p = json.loads((self.dest / "pending.json").read_text(encoding="utf-8"))
        self.assertEqual(p["title"], "Christmas 1994")
        self.assertEqual(p["kind"], "files")
        self.assertEqual(p["label"], "HOMEVIDEO")
        self.assertEqual(p["items"], [{"name": self.source.name, "files": [self.source.name]}])
        self.assertEqual(p["quality"], "high")
        self.assertIn("out of disk", p["error"])

    def test_the_unfinished_disc_is_listed_but_is_not_in_the_library(self):
        self.fail_once()
        self.assertEqual(movies.library(str(self.lib)), [])
        u = movies.unfinished(str(self.lib))
        self.assertEqual(len(u), 1)
        self.assertEqual((u[0]["package"], u[0]["disc"], u[0]["title"]), ("Christmas_1994", 1, "Christmas 1994"))
        self.assertIn("out of disk", u[0]["error"])
        self.assertGreater(u[0]["size"], 0)

    def test_retry_makes_the_movie_from_the_saved_original_and_keeps_the_original(self):
        self.fail_once()
        before = self.original.read_bytes()
        meta = self.retry()
        self.assertEqual(meta["title"], "Christmas 1994")
        self.assertEqual(meta["quality"], "high")                  # the first try's choices are kept
        self.assertEqual(len(meta["movies"]), 1)
        self.assertEqual(self.original.read_bytes(), before)
        self.assertTrue((self.dest / "movie.json").is_file())
        self.assertFalse((self.dest / "pending.json").exists())
        self.assertEqual(movies.unfinished(str(self.lib)), [])
        self.assertEqual(len(movies.library(str(self.lib))), 1)
        hashes = (self.dest / "Christmas_1994_Disc_01.hashes.txt").read_text(encoding="utf-8")
        self.assertIn("original/" + self.source.name, hashes)
        self.assertIn("movie/Christmas_1994_Disc_01.mp4", hashes)
        self.assertNotIn("pending.json", hashes)

    def test_retry_can_change_quality_and_codec(self):
        self.fail_once()
        meta = self.retry(quality="small", codec="h264")
        self.assertEqual(meta["quality"], "small")

    def test_retry_keeps_the_unreadable_count_of_the_first_copy(self):
        self.fail_once()
        p = self.dest / "pending.json"
        d = json.loads(p.read_text(encoding="utf-8")); d["unreadable_sectors"] = 7
        p.write_text(json.dumps(d), encoding="utf-8")
        meta = self.retry()
        self.assertEqual(meta["unreadable_sectors"], 7)
        self.assertEqual(meta["integrity_status"], "COMPLETED_WITH_READ_ERRORS")

    def test_a_second_failure_keeps_the_original_and_the_retry_record(self):
        self.fail_once()
        with self.assertRaises(RuntimeError):
            self.retry(encode=failing_encode)
        self.assertTrue(self.original.is_file())
        self.assertTrue((self.dest / "pending.json").is_file())
        self.assertFalse((self.dest / "movie").exists())

    def test_no_ffmpeg_on_retry_never_deletes_the_original(self):
        self.fail_once()
        with patch.object(movies.tools, "ffmpeg", side_effect=RuntimeError("no FFmpeg")):
            with self.assertRaises(RuntimeError):
                movies.retry(str(self.lib), "Christmas_1994", 1, log=lambda _: None, status=lambda *_: None)
        self.assertTrue(self.original.is_file())

    def test_a_failed_folder_from_an_older_version_can_be_retried(self):
        self.fail_once()
        (self.dest / "pending.json").unlink()                      # before 0.16.17 nothing was written
        with open(self.dest / "recovery.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"event": "sector_substituted", "offset": 0}) + "\n")
        u = movies.unfinished(str(self.lib))
        self.assertEqual(u[0]["title"], "Christmas 1994")
        meta = self.retry()
        self.assertEqual(meta["title"], "Christmas 1994")
        self.assertEqual(meta["unreadable_sectors"], 1)
        self.assertEqual(len(meta["movies"]), 1)

    def test_retry_refuses_a_disc_that_is_finished(self):
        self.backup(fake_encode)
        with self.assertRaisesRegex(RuntimeError, "already"):
            self.retry()

    def test_retry_refuses_a_disc_with_no_saved_original(self):
        with self.assertRaisesRegex(RuntimeError, "no saved original"):
            self.retry()

    def test_a_new_backup_never_overwrites_a_saved_original_waiting_for_a_retry(self):
        self.fail_once()
        self.source.write_bytes(b"a different disc" * 64)
        with self.assertRaisesRegex(RuntimeError, "Make the movie again"):
            self.backup(fake_encode, disc=1)
        self.assertEqual(self.original.read_bytes(), b"original video bytes" * 256)

    def test_an_interrupted_copy_is_not_made_into_a_movie_and_may_be_read_again(self):
        (self.dest / "original").mkdir(parents=True)                # the PC went off while the disc was copied
        (self.dest / "original" / (self.source.name + ".part")).write_bytes(b"half")
        u = movies.unfinished(str(self.lib))
        self.assertTrue(u[0]["interrupted"])
        with self.assertRaisesRegex(RuntimeError, "did not finish"):
            self.retry()
        meta = self.backup(fake_encode, disc=1)                    # reading the disc again is allowed
        self.assertEqual(self.original.read_bytes(), self.source.read_bytes())
        self.assertFalse((self.dest / "original" / (self.source.name + ".part")).exists())
        self.assertEqual(meta["disc"], 1)

    def test_a_backup_from_inside_the_movie_library_is_refused(self):
        self.fail_once()
        scan = movies.scan(str(self.dest / "original"))
        with patch.object(movies.tools, "ffmpeg", return_value="ffmpeg"):
            with self.assertRaisesRegex(RuntimeError, "already in the movie library"):
                movies.backup(scan, ["1"], str(self.lib), "Copy", disc=2, log=lambda _: None, status=lambda *_: None)
        self.assertFalse((self.lib / "Copy").exists())


class MovieRetryApiTests(unittest.TestCase):
    """The Movies page lists the unfinished disc and its button makes the movie in the background."""

    def setUp(self):
        import station_ui
        self.ui = station_ui
        self.temp = tempfile.TemporaryDirectory()
        self.lib = self.temp.name
        dest = Path(self.lib, "movies", "Christmas_1994", "Disc_01")
        (dest / "original").mkdir(parents=True)
        (dest / "original" / "home-video.mpg").write_bytes(b"x" * 4096)
        movies._write_pending(str(dest), {"title": "Christmas 1994", "package": "Christmas_1994", "disc": 1,
                                          "kind": "files", "label": "HV", "error": "out of disk", "codec": "h264",
                                          "items": [{"name": "home-video.mpg", "files": ["home-video.mpg"]}]})
        self.dest = dest
        self.p = [patch.object(station_ui, "library_root", return_value=self.lib),
                  patch.object(station_ui, "movie_busy", return_value=False),
                  patch.object(station_ui.JOB, "running", return_value=False)]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()
        self.temp.cleanup()

    def test_list_shows_the_unfinished_disc(self):
        ok, r = self.ui.movie_op({"op": "list"})
        self.assertTrue(ok)
        self.assertEqual(r["movies"], [])
        self.assertEqual([(u["title"], u["disc"], u["error"]) for u in r["unfinished"]], [("Christmas 1994", 1, "out of disk")])

    def test_retry_runs_in_the_background_and_finishes(self):
        import time
        with patch.object(movies.tools, "ffmpeg", return_value="ffmpeg"), patch.object(movies, "probe", return_value=60), \
                patch.object(movies, "encode", side_effect=fake_encode):
            ok, r = self.ui.movie_op({"op": "retry", "package": "Christmas_1994", "disc": "1"})
            self.assertTrue(ok, r)
            end = time.time() + 10
            while self.ui.MOVIE_STATE.get("stage") == "working" and time.time() < end:
                time.sleep(0.02)
        self.assertEqual(self.ui.MOVIE_STATE["stage"], "done", self.ui.MOVIE_STATE.get("message"))
        self.assertIn("saved from its original", self.ui.MOVIE_STATE["message"])
        self.assertTrue((self.dest / "movie.json").is_file())

    def test_retry_refuses_a_path_outside_the_library(self):
        ok, r = self.ui.movie_op({"op": "retry", "package": "../..", "disc": "1"})
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()
