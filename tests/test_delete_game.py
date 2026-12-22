"""The Library can delete a whole game, with or without discs. Before 0.16.10 only a disc could be deleted
(from its disc box), so a game with no disc left (for example a disc set that was started and never read)
stayed in the Library for good. Deleting a game removes every copy of its discs, its installed copy, patches,
music, cover and inventory rows, and ends a disc set that was waiting for it."""
import csv
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import station_ui  # noqa: E402

FIELDS = ["software_package", "title", "disc_number", "verification_status"]


class DeleteGameTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.lib = self.tmp.name
        with open(os.path.join(self.lib, "INVENTORY.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, FIELDS)
            w.writeheader()
            for pkg, n in (("Mafia", 1), ("Mafia", 2), ("Malkari", 1)):
                w.writerow({"software_package": pkg, "title": pkg, "disc_number": n, "verification_status": "VERIFIED"})
        for rel in ("original/Mafia/Disc_01", "fixed/Mafia/Disc_01", "files/Mafia/Disc_02", "play/Mafia/wine",
                    "patches/Mafia", "music/Mafia/Disc_01", "artwork/games/Mafia", "original/Malkari/Disc_01",
                    "artwork/games/Malkari"):
            os.makedirs(os.path.join(self.lib, *rel.split("/")))
        # a game with no disc: only its summary file is left
        os.makedirs(os.path.join(self.lib, "original", "Games_Disk_v1"))
        open(os.path.join(self.lib, "original", "Games_Disk_v1", ".package_state.json"), "w").write('{"status": "IN_PROGRESS"}')
        self.cfg = {"game_set": {"package": "Games_Disk_v1", "expected": 3}}
        self.saved = []
        self.p = [mock.patch.object(station_ui, "library_root", return_value=self.lib),
                  mock.patch.object(station_ui, "cfg", lambda: self.cfg),
                  mock.patch.object(station_ui, "save_cfg", lambda c: self.saved.append(json.loads(json.dumps(c))))]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in self.p:
            p.stop()
        self.tmp.cleanup()

    def rows(self):
        with open(os.path.join(self.lib, "INVENTORY.csv"), encoding="utf-8-sig", newline="") as f:
            return [(r["software_package"], r["disc_number"]) for r in csv.DictReader(f)]

    def test_game_with_discs_is_removed_everywhere(self):
        gone = station_ui.delete_game("Mafia")
        for rel in ("original", "fixed", "files", "play", "patches", "music", "artwork/games"):
            self.assertFalse(os.path.exists(os.path.join(self.lib, *rel.split("/"), "Mafia")), rel)
        self.assertEqual(self.rows(), [("Malkari", "1")])
        self.assertTrue(os.path.isdir(os.path.join(self.lib, "original", "Malkari", "Disc_01")))
        self.assertTrue(os.path.isdir(os.path.join(self.lib, "artwork", "games", "Malkari")))
        self.assertIn("original", gone)

    def test_game_with_no_disc_is_removed_and_its_disc_set_ends(self):
        station_ui.delete_game("Games_Disk_v1")
        self.assertFalse(os.path.exists(os.path.join(self.lib, "original", "Games_Disk_v1")))
        self.assertIsNone(self.saved[-1]["game_set"])
        self.assertNotIn("Games_Disk_v1", [g["package"] for g in station_ui.library()])

    def test_other_games_disc_set_is_kept(self):
        station_ui.delete_game("Mafia")
        self.assertEqual(self.saved, [])

    def test_names_that_leave_the_library_are_refused(self):
        for bad in ("", "..", ".x", "a/b", "a\\b", "C:x"):
            with self.assertRaises(ValueError):
                station_ui.delete_game(bad)


class DeleteGameWhileBusyTests(unittest.TestCase):
    def test_busy_only_for_this_game_or_a_whole_library_task(self):
        job = mock.Mock()
        job.running.return_value = True
        job.info = {"meta": {"package": "Linux_Civctp_1_0"}}
        with mock.patch.object(station_ui, "JOB", job):
            self.assertTrue(station_ui.game_busy("Linux_Civctp_1_0"))
            self.assertFalse(station_ui.game_busy("Games_Disk_v1"))
            job.info = {"meta": {}}                   # a health check or "prove all" touches every game
            self.assertTrue(station_ui.game_busy("Games_Disk_v1"))
            job.running.return_value = False
            self.assertFalse(station_ui.game_busy("Linux_Civctp_1_0"))


if __name__ == "__main__":
    unittest.main()


class DeleteGameEndpointTests(unittest.TestCase):
    """POST /api/delete_game through the real request handler."""

    def setUp(self):
        import http.server
        import threading
        self.tmp = tempfile.TemporaryDirectory()
        os.makedirs(os.path.join(self.tmp.name, "original", "Empty_Game"))
        self.p = [mock.patch.object(station_ui, "library_root", return_value=self.tmp.name),
                  mock.patch.object(station_ui, "cfg", lambda: {}),
                  mock.patch.object(station_ui, "movie_busy", lambda: False)]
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

    def post(self, body):
        import urllib.error
        import urllib.request
        rq = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/delete_game", data=json.dumps(body).encode(),
                                    headers={"X-Token": station_ui.TOKEN, "Origin": f"http://127.0.0.1:{self.port}",
                                             "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(rq, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_deletes_an_empty_game(self):
        code, body = self.post({"package": "Empty_Game"})
        self.assertEqual((code, body["ok"]), (200, True))
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "original", "Empty_Game")))

    def test_refuses_while_a_task_works_on_it(self):
        with mock.patch.object(station_ui, "game_busy", lambda p: True):
            code, body = self.post({"package": "Empty_Game"})
        self.assertEqual(code, 409)
        self.assertTrue(os.path.isdir(os.path.join(self.tmp.name, "original", "Empty_Game")))

    def test_refuses_a_path(self):
        code, _ = self.post({"package": "..\\x"})
        self.assertEqual(code, 400)
