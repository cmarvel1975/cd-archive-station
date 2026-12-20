"""Tell the app on disc 1 how many discs the game has: the next discs go into the same game by themselves,
and the game closes when the last one is read (Mafia's three discs ended up in two games before)."""
import argparse
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cdarchive  # noqa: E402
import station_ui  # noqa: E402


def row(pkg, n, st="VERIFIED", title="Mafia"):
    return {"software_package": pkg, "title": title, "disc_number": str(n), "verification_status": st}


GS = {"package": "Mafia", "title": "Mafia", "expected": 3}


class SetStatusTests(unittest.TestCase):
    def test_no_set(self):
        self.assertIsNone(station_ui.game_set_status(None, []))

    def test_single_disc_game_is_not_a_set(self):
        self.assertIsNone(station_ui.game_set_status(dict(GS, expected=1), []))

    def test_next_disc_after_disc_1(self):
        st = station_ui.game_set_status(GS, [row("Mafia", 1)])
        self.assertEqual((st["next"], st["done"], st["complete"]), (2, [1], False))

    def test_failed_read_does_not_count(self):
        st = station_ui.game_set_status(GS, [row("Mafia", 1), row("Mafia", 2, "FAILED")])
        self.assertEqual(st["next"], 2)

    def test_other_games_do_not_count(self):
        st = station_ui.game_set_status(GS, [row("Mafia", 1), row("Malkari", 2)])
        self.assertEqual(st["next"], 2)

    def test_complete(self):
        st = station_ui.game_set_status(GS, [row("Mafia", n, "PROTECTED" if n == 1 else "VERIFIED") for n in (1, 2, 3)])
        self.assertTrue(st["complete"])
        self.assertIsNone(st["next"])


class StartReadTests(unittest.TestCase):
    def _run(self, d, c=None):
        c = {} if c is None else c
        started = {}
        with patch.object(station_ui, "cfg", lambda: c), patch.object(station_ui, "save_cfg", lambda x: c.update(x)), \
                patch.object(station_ui.JOB, "start", lambda a, args, meta=None: (started.update(args=args), (True, "ok"))[1]):
            station_ui.run_action(d)
        return c, started.get("args", [])

    def test_disc_1_of_3_starts_a_set(self):
        c, args = self._run({"action": "image", "package": "Mafia", "title": "Mafia", "disc": "1", "discs": "3"})
        gs = c["game_set"]
        self.assertEqual((gs["package"], gs["title"], gs["expected"], gs["guided"]), ("Mafia", "Mafia", 3, True))
        self.assertIn("--eject", args)          # the disc comes out so the next one can go in
        self.assertEqual(args[args.index("--discs") + 1], "3")

    def test_one_disc_game_leaves_no_set(self):
        c, args = self._run({"action": "image", "package": "Alien_Legacy", "title": "Alien Legacy", "disc": "1", "discs": "1"})
        self.assertNotIn("game_set", c)
        self.assertNotIn("--discs", args)

    def test_a_different_one_disc_game_ends_the_old_set(self):
        c = {"game_set": dict(GS)}
        c, _ = self._run({"action": "image", "package": "Malkari", "title": "Malkari", "disc": "1", "discs": "1"}, c)
        self.assertIsNone(c.get("game_set"))

    def test_clear_the_set(self):
        c = {"game_set": dict(GS)}
        with patch.object(station_ui, "cfg", lambda: c), patch.object(station_ui, "save_cfg", lambda x: c.update(x)):
            ok, _ = station_ui.run_action({"action": "set_clear"})
        self.assertTrue(ok)
        self.assertIsNone(c.get("game_set"))


class CloseWhenCompleteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        lib = self.tmp.name
        os.makedirs(os.path.join(lib, "original", "Mafia"))
        self.p = patch.multiple(cdarchive, LIB=lib, ROOT=os.path.join(lib, "original"), INV=os.path.join(lib, "INVENTORY.csv"),
                                SESSION=os.path.join(lib, "SESSION_LOG.md"), REPORT=os.path.join(lib, "ARCHIVAL_REPORT.md"),
                                APPLOG_DIR=os.path.join(lib, "logs"), cmd_report=lambda a: None)
        self.p.start()
        self.state = os.path.join(lib, "original", "Mafia", ".package_state.json")

    def tearDown(self):
        self.p.stop()
        self.tmp.cleanup()

    def _rows(self, nums):
        full = [dict({k: "" for k in cdarchive.FIELDS}, **row("Mafia", n), image_size_bytes="1") for n in nums]
        return lambda: full

    def test_last_disc_closes_the_game(self):
        with patch.object(cdarchive, "rows", self._rows([1, 2, 3])):
            self.assertTrue(cdarchive.close_if_complete("Mafia", 3))
        st = json.load(open(self.state))
        self.assertEqual((st["status"], st["expected"]), ("COMPLETE", 3))

    def test_game_stays_open_until_the_last_disc(self):
        with patch.object(cdarchive, "rows", self._rows([1, 2])):
            self.assertFalse(cdarchive.close_if_complete("Mafia", 3))
        st = json.load(open(self.state))
        self.assertEqual((st["status"], st["expected"]), ("IN_PROGRESS", 3))


if __name__ == "__main__":
    unittest.main()
