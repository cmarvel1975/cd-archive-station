"""While a disc reads, the rest of the app keeps working (0.21.0): a movie from a file or another drive, deleting
another game, and every setting except the library folder and the drive. Only what really shares the disc drive,
or the game being read, waits."""
import http.server
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import station_ui  # noqa: E402


def reading(package="Half_Life"):
    job = mock.Mock()
    job.running.return_value = True
    job.info = {"action": "image", "meta": {"package": package}}
    return job


class DriveTests(unittest.TestCase):
    def test_windows_only_the_disc_drive_counts(self):
        with mock.patch.object(station_ui.hostos, "LINUX", False), mock.patch.object(station_ui, "cfg", lambda: {"drive": "E:"}):
            self.assertTrue(station_ui.on_disc_drive("E:\\"))
            self.assertTrue(station_ui.on_disc_drive("e:\\VIDEO_TS"))
            self.assertFalse(station_ui.on_disc_drive("D:\\Videos\\Christmas 1994.mkv"))
            self.assertFalse(station_ui.on_disc_drive(""))

    def test_linux_the_drive_and_where_it_is_mounted_count(self):
        with mock.patch.object(station_ui.hostos, "LINUX", True), mock.patch.object(station_ui, "cfg", lambda: {"drive": "/dev/sr0"}), \
                mock.patch.object(station_ui.hostos, "disc_root", lambda d: "/run/media/me/DVD"):
            self.assertTrue(station_ui.on_disc_drive("/dev/sr0"))
            self.assertTrue(station_ui.on_disc_drive("/run/media/me/DVD/VIDEO_TS"))
            self.assertFalse(station_ui.on_disc_drive("/home/me/Videos/x.mkv"))


class MovieWhileReadingTests(unittest.TestCase):
    def setUp(self):
        self.p = [mock.patch.object(station_ui, "JOB", reading()), mock.patch.object(station_ui.hostos, "LINUX", False),
                  mock.patch.object(station_ui, "cfg", lambda: {"drive": "E:"}),
                  mock.patch.dict(station_ui.MOVIE_STATE, {"stage": None})]
        for p in self.p:
            p.start()
        station_ui.MOVIE_SCANS.clear()

    def tearDown(self):
        for p in self.p:
            p.stop()
        station_ui.MOVIE_SCANS.clear()

    def test_a_movie_from_a_file_is_not_held_up_by_the_read(self):
        station_ui.MOVIE_SCANS["D:\\Videos\\home.mkv"] = {"source": "D:\\Videos\\home.mkv", "items": []}
        ok, msg = station_ui.movie_op({"op": "start", "source": "D:\\Videos\\home.mkv", "title": ""})
        self.assertFalse(ok)
        self.assertIn("Give the movie a title", msg)          # it got past the busy check

    def test_a_movie_from_the_disc_drive_waits_for_the_read(self):
        station_ui.MOVIE_SCANS["E:\\"] = {"source": "E:\\", "items": []}
        ok, msg = station_ui.movie_op({"op": "start", "source": "E:\\", "title": "Home video"})
        self.assertFalse(ok)
        self.assertIn("disc drive is busy", msg)

    def test_a_read_waits_only_for_a_movie_made_from_the_disc_drive(self):
        with mock.patch.dict(station_ui.MOVIE_STATE, {"stage": "working", "source": "D:\\Videos\\home.mkv"}):
            self.assertFalse(station_ui.movie_on_drive())
        with mock.patch.dict(station_ui.MOVIE_STATE, {"stage": "working", "source": "E:\\"}):
            self.assertTrue(station_ui.movie_on_drive())
            ok, msg = station_ui.Job().start("image", [])
            self.assertFalse(ok)
            self.assertIn("from the disc drive", msg)


class EndpointWhileReadingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.lib = self.tmp.name
        os.makedirs(os.path.join(self.lib, "original", "Mafia", "Disc_01"))
        os.makedirs(os.path.join(self.lib, "original", "Half_Life", "Disc_01"))
        self.c = {"library_root": self.lib, "drive": "E:", "read_plan": "quick"}
        self.saved = []
        self.p = [mock.patch.object(station_ui, "JOB", reading("Half_Life")),
                  mock.patch.object(station_ui.hostos, "LINUX", False),          # drive names like E: and F:
                  mock.patch.object(station_ui, "library_root", return_value=self.lib),
                  mock.patch.object(station_ui, "cfg", lambda: dict(self.c)),
                  mock.patch.object(station_ui, "save_cfg", lambda c: self.saved.append(dict(c)))]
        for p in self.p:
            p.start()
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), station_ui.H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.port = self.srv.server_address[1]

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        for p in self.p:
            p.stop()
        self.tmp.cleanup()

    def post(self, path, body):
        rq = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=json.dumps(body).encode(),
                                    headers={"X-Token": station_ui.TOKEN, "Origin": f"http://127.0.0.1:{self.port}",
                                             "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(rq, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_another_game_can_be_deleted_while_a_disc_reads(self):
        code, body = self.post("/api/delete", {"package": "Mafia", "disc": "1", "copy": "original"})
        self.assertEqual(code, 200, body)
        self.assertFalse(os.path.exists(os.path.join(self.lib, "original", "Mafia", "Disc_01")))

    def test_the_game_being_read_cannot_be_deleted(self):
        code, body = self.post("/api/delete", {"package": "Half_Life", "disc": "1", "copy": "original"})
        self.assertEqual(code, 409)
        self.assertTrue(os.path.isdir(os.path.join(self.lib, "original", "Half_Life", "Disc_01")))

    def test_settings_save_while_a_disc_reads(self):
        code, body = self.post("/api/config", {"read_plan": "deep", "library_root": self.lib, "drive": "E:"})
        self.assertEqual(code, 200, body)
        self.assertEqual(self.saved[-1]["read_plan"], "deep")

    def test_the_library_folder_and_the_drive_wait_for_the_read(self):
        code, body = self.post("/api/config", {"library_root": os.path.join(self.lib, "elsewhere")})
        self.assertEqual(code, 409)
        self.assertIn("library folder or the drive", body["message"])
        code, body = self.post("/api/config", {"drive": "F:"})
        self.assertEqual(code, 409)
        self.assertEqual(self.saved, [])


if __name__ == "__main__":
    unittest.main()


class HomeTests(unittest.TestCase):
    def test_home_counts_every_library_and_lists_the_newest_first(self):
        import books
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        games = [{"package": "Mafia", "size": 700, "discs": [
            {"software_package": "Mafia", "title": "Mafia", "disc_number": "1", "verification_status": "VERIFIED", "imaging_date": "2026-12-20 10:00:00"},
            {"software_package": "Mafia", "title": "Mafia", "disc_number": "2", "verification_status": "COMPLETED_WITH_ERRORS", "imaging_date": "2026-12-22 09:00:00"}]}]
        mv = [{"title": "Christmas 1994", "discs": [{"meta": {"created": "2026-12-21T08:00:00"}}]}]
        bk = [{"title": "Dogs of all nations", "size": 21, "added": "2026-12-23T06:50:51"}]
        with mock.patch.object(station_ui, "library", lambda: games), mock.patch("movies.library", lambda r: mv), \
                mock.patch.object(books, "library", lambda r: bk), mock.patch.object(station_ui, "library_root", return_value=tmp.name):
            h = station_ui.home_summary()
        self.assertEqual((h["games"], h["discs"], h["proven"], h["disc_bytes"]), (1, 2, 1, 700))
        self.assertEqual((h["movies"], h["movie_discs"], h["books"], h["book_bytes"]), (1, 1, 1, 21))
        self.assertEqual([(r["title"], r["what"]) for r in h["recent"]],
                         [("Dogs of all nations", "Book"), ("Mafia", "Disc 2"), ("Christmas 1994", "Movie"), ("Mafia", "Disc 1")])
        self.assertEqual(h["recent"][0]["when"], "2026-12-23 06:50")


class MovieStopTests(unittest.TestCase):
    def setUp(self):
        self.saved = dict(station_ui.MOVIE_STATE)
        self.addCleanup(lambda: (station_ui.MOVIE_STATE.clear(), station_ui.MOVIE_STATE.update(self.saved),
                                 station_ui.MOVIE_STOP.clear()))

    def test_stop_while_copying_sets_the_flag(self):
        station_ui.MOVIE_STATE.update(stage="working", message="Copying the original: 3%")
        ok, msg = station_ui.movie_op({"op": "stop"})
        self.assertTrue(ok)
        self.assertTrue(station_ui.MOVIE_STOP.is_set())

    def test_no_stop_once_the_disc_is_copied(self):
        station_ui.MOVIE_STATE.update(stage="working", message="Encoding the movie: 30%")
        ok, msg = station_ui.movie_op({"op": "stop"})
        self.assertFalse(ok)
        self.assertIn("finishes by itself", msg)
        self.assertFalse(station_ui.MOVIE_STOP.is_set())

    def test_no_stop_when_nothing_runs(self):
        station_ui.MOVIE_STATE.update(stage="done", message="saved")
        self.assertFalse(station_ui.movie_op({"op": "stop"})[0])


class MovieDvdInDiscReaderTests(unittest.TestCase):
    """A movie DVD put into the Disc Reader is sent to the Movie Library, which copies and plays it right."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_a_video_ts_disc_is_a_movie_dvd(self):
        (self.root / "VIDEO_TS").mkdir()
        (self.root / "VIDEO_TS" / "VIDEO_TS.IFO").write_bytes(b"DVDVIDEO-VMG")
        self.assertTrue(station_ui.is_movie_dvd(str(self.root)))

    def test_a_game_disc_is_not(self):
        (self.root / "SETUP.EXE").write_bytes(b"MZ")
        self.assertFalse(station_ui.is_movie_dvd(str(self.root)))

    def test_a_game_with_a_video_ts_folder_and_a_program_is_not(self):
        (self.root / "VIDEO_TS").mkdir()
        (self.root / "VIDEO_TS" / "VIDEO_TS.IFO").write_bytes(b"DVDVIDEO-VMG")
        (self.root / "SETUP.EXE").write_bytes(b"MZ")
        self.assertFalse(station_ui.is_movie_dvd(str(self.root)))

    def test_reading_a_movie_dvd_is_refused_with_where_to_go(self):
        with mock.patch.object(station_ui, "disc_folder", return_value=str(self.root)), \
                mock.patch.object(station_ui, "is_movie_dvd", return_value=True), \
                mock.patch.object(station_ui.JOB, "start") as start:
            ok, msg = station_ui.run_action({"action": "image", "package": "Pee_Wee", "disc": "1", "title": "Pee Wee"})
        self.assertFalse(ok)
        self.assertIn("Movie Library", msg)
        start.assert_not_called()
