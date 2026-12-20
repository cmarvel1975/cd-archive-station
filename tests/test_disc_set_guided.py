"""Guided disc sets: say up front how many discs a game has; the station asks for each disc, reads it into the
same game as it goes in, ejects it, refuses a disc of the set it already read, and closes the game after the
last disc (or after the ones left are skipped). Nothing to join or close by hand afterwards."""
import argparse
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cdarchive  # noqa: E402
import discset  # noqa: E402
import station_ui  # noqa: E402


def row(n, st="VERIFIED", label="", serial="", pkg="Mafia"):
    return {"software_package": pkg, "title": "Mafia", "disc_number": str(n), "verification_status": st,
            "volume_label": label, "volume_serial": serial}


SET = {"package": "Mafia", "title": "Mafia", "expected": 3, "guided": True, "kind": "install disc", "notes": "",
       "used_insert": 4, "skipped": []}


class DiscSetRules(unittest.TestCase):
    def test_label_numbers(self):
        self.assertEqual(discset.label_disc("MAFIA_CD2"), 2)
        self.assertEqual(discset.label_disc("GAMES DISK 3"), 3)
        self.assertIsNone(discset.label_disc("MALKARI"))
        self.assertIsNone(discset.label_disc("CDROM"))

    def test_skipped_discs_end_the_set_but_do_not_complete_it(self):
        st = discset.status(dict(SET, skipped=[3]), [row(1), row(2)])
        self.assertTrue(st["over"])
        self.assertFalse(st["complete"])
        self.assertEqual(st["missing"], [3])

    def test_same_disc_again_is_refused(self):
        st = discset.status(SET, [row(1, label="MAFIA", serial="1234-5678")])
        kind, msg = discset.check_disc(st, "MAFIA", "1234-5678", [row(1, label="MAFIA", serial="1234-5678")])
        self.assertEqual(kind, "again")
        self.assertIn("disc 2", msg)
        self.assertIn("by hand", msg)

    def test_label_naming_another_disc(self):
        st = discset.status(SET, [row(1)])
        self.assertEqual(discset.check_disc(st, "MAFIA_CD3", "", [row(1)])[0], "other")
        self.assertEqual(discset.check_disc(st, "MAFIA_CD1", "", [row(1)])[0], "again")
        self.assertIsNone(discset.check_disc(st, "MAFIA_CD2", "", [row(1)]))
        self.assertIsNone(discset.check_disc(st, "MAFIA", "9999-0000", [row(1)]))

    def test_prompt_says_close_the_tray_by_hand(self):
        p = discset.prompt(discset.status(SET, [row(1)]))
        self.assertIn("disc 2 of 3", p)
        self.assertIn("push the tray shut by hand", p)


class Autopilot(unittest.TestCase):
    """set_tick runs every 2 s from the drive watcher."""

    def tick(self, gs, rows, drive, running=False):
        c = {"game_set": dict(gs), "read_mode": "standard"}
        jobs = []
        with patch.object(station_ui, "cfg", lambda: c), patch.object(station_ui, "save_cfg", lambda x: c.update(x)), \
                patch.object(station_ui, "inventory", lambda: rows), patch.object(station_ui, "movie_busy", lambda: False), \
                patch.object(station_ui.JOB, "running", lambda: running), \
                patch.object(station_ui.DRIVE, "state", drive), \
                patch.object(station_ui.JOB, "start", lambda a, args, meta=None, env=None: (jobs.append((a, args, meta)), (True, "ok"))[1]):
            station_ui.set_tick()
        return c, jobs

    def test_new_disc_is_read_as_the_next_disc_and_ejected(self):
        c, jobs = self.tick(SET, [row(1)], {"ready": True, "insert": 5, "label": "MAFIA2", "serial": "AAAA-0002"})
        self.assertEqual(len(jobs), 1)
        a, args, meta = jobs[0]
        self.assertEqual(args[:5], ["standard", "--package", "Mafia", "--disc", "2"])
        self.assertIn("--eject", args)
        self.assertEqual(args[args.index("--discs") + 1], "3")
        self.assertEqual(meta["set_of"], 3)
        self.assertEqual(c["game_set"]["used_insert"], 5)

    def test_same_insert_is_not_read_twice(self):
        _, jobs = self.tick(SET, [row(1)], {"ready": True, "insert": 4, "label": "X", "serial": ""})
        self.assertEqual(jobs, [])

    def test_nothing_while_a_job_runs_or_no_disc(self):
        self.assertEqual(self.tick(SET, [row(1)], {"ready": True, "insert": 5}, running=True)[1], [])
        self.assertEqual(self.tick(SET, [row(1)], {"ready": False, "insert": 5, "tray": "open"})[1], [])

    def test_disc_already_read_is_ejected_not_read(self):
        rows = [row(1, label="MAFIA", serial="1234-5678")]
        c, jobs = self.tick(SET, rows, {"ready": True, "insert": 5, "label": "MAFIA", "serial": "1234-5678"})
        self.assertEqual([j[0] for j in jobs], ["eject"])
        self.assertIn("disc 1 again", c["game_set"]["notice"])

    def test_label_of_another_disc_waits_for_the_user(self):
        c, jobs = self.tick(SET, [row(1)], {"ready": True, "insert": 5, "label": "MAFIA_CD3", "serial": ""})
        self.assertEqual(jobs, [])
        self.assertIn("anyway", c["game_set"]["notice"])

    def test_skipped_last_disc_closes_the_game(self):
        c, jobs = self.tick(dict(SET, skipped=[3]), [row(1), row(2)], {"ready": False, "insert": 5})
        self.assertEqual(jobs[0][1], ["finish", "--package", "Mafia", "--expected", "3"])
        self.assertTrue(c["game_set"]["closing"])
        self.assertEqual(self.tick(c["game_set"], [row(1), row(2)], {"ready": False, "insert": 5})[1], [])

    def test_one_shot_sets_are_left_alone(self):
        self.assertEqual(self.tick(dict(SET, guided=False), [row(1)], {"ready": True, "insert": 9})[1], [])


class Actions(unittest.TestCase):
    def act(self, d, c, drive, rows=()):
        jobs = []
        with patch.object(station_ui, "cfg", lambda: c), patch.object(station_ui, "save_cfg", lambda x: c.update(x)), \
                patch.object(station_ui, "inventory", lambda: list(rows)), patch.object(station_ui.DRIVE, "state", drive), \
                patch.object(station_ui.JOB, "start", lambda a, args, meta=None, env=None: (jobs.append((a, args)), (True, "ok"))[1]):
            res = station_ui.run_action(d)
        return res, jobs

    def test_start_a_set_before_any_disc(self):
        c = {}
        (ok, msg), jobs = self.act({"action": "set_start", "package": "Mafia", "title": "Mafia", "discs": "3"}, c,
                                   {"ready": False, "insert": 7})
        self.assertTrue(ok)
        self.assertEqual(jobs, [])
        self.assertEqual(c["game_set"]["used_insert"], 7)
        self.assertIn("disc 1 of 3", msg)

    def test_start_with_disc_1_already_in_the_drive(self):
        c = {}
        self.act({"action": "set_start", "package": "Mafia", "title": "Mafia", "discs": "3"}, c, {"ready": True, "insert": 7})
        self.assertEqual(c["game_set"]["used_insert"], 6)     # the disc in the drive gets read by the autopilot

    def test_start_needs_two_discs_and_a_title(self):
        (ok, _), _ = self.act({"action": "set_start", "package": "Mafia", "title": "Mafia", "discs": "1"}, {}, {})
        self.assertFalse(ok)

    def test_skip(self):
        c = {"game_set": dict(SET)}
        (ok, _), _ = self.act({"action": "set_skip"}, c, {}, [row(1)])
        self.assertTrue(ok)
        self.assertEqual(c["game_set"]["skipped"], [2])

    def test_read_anyway(self):
        c = {"game_set": dict(SET, notice="The label says disc 3 … anyway."), "read_mode": "deep"}
        (ok, _), jobs = self.act({"action": "set_read_anyway"}, c, {"ready": True, "insert": 5}, [row(1)])
        self.assertTrue(ok)
        self.assertEqual(jobs[0][1][:5], ["deep", "--package", "Mafia", "--disc", "2"])
        self.assertIsNone(c["game_set"]["notice"])


class Notices(unittest.TestCase):
    def test_done_message_asks_for_the_next_disc(self):
        t, x = station_ui.done_message("image", 0, False, {"title": "Mafia", "disc": "1", "set_of": 3})
        self.assertEqual(t, "Disc 1 of 3 saved")
        self.assertIn("next disc", x)
        t, x = station_ui.done_message("image", 0, False, {"title": "Mafia", "disc": "3", "set_of": 3})
        self.assertIn("last disc", x)

    def test_failed_read_tells_what_to_do(self):
        c = {"game_set": dict(SET)}
        job = {"action": "image", "running": False, "exit": 1, "cancelled": False,
               "meta": {"package": "Mafia", "disc": "2", "set_of": 3}}
        with patch.object(station_ui, "inventory", lambda: [row(1)]), patch.object(station_ui, "save_cfg", lambda x: None), \
                patch.object(station_ui.JOB, "running", lambda: False), patch.object(station_ui.JOB, "info", job):
            gs = station_ui.current_set(c)
        self.assertIn("did not save", gs["notice"])
        self.assertIn("by hand", gs["prompt"])

    def test_complete_set_closes_itself(self):
        c = {"game_set": dict(SET)}
        with patch.object(station_ui, "inventory", lambda: [row(1), row(2), row(3)]), patch.object(station_ui, "save_cfg", lambda x: None), \
                patch.object(station_ui.JOB, "running", lambda: False):
            gs = station_ui.current_set(c)
        self.assertTrue(gs["closed"])
        self.assertIsNone(c["game_set"])


class CommandLine(unittest.TestCase):
    """cdarchive.py set --package P --title T --discs N"""

    def run_set(self, answers, discs, saved, read_codes=None):
        reads, inv = [], list(saved)
        codes = list(read_codes or [])

        def read(args):
            reads.append(args)
            code = codes.pop(0) if codes else 0
            if not code:
                inv.append(row(int(args[args.index("--disc") + 1]), label=f"MAFIA{len(reads)}"))
            return code
        it = iter(answers)
        disc_iter = iter(discs)
        finished, closed = [], []
        a = argparse.Namespace(package="Mafia", title="Mafia", discs=3, kind="install", notes="", mode="standard")
        with patch.object(cdarchive, "rows", lambda: inv), patch.object(cdarchive, "media_present", lambda: True), \
                patch.object(cdarchive, "volume_info", lambda: dict(zip(("label", "serial"), next(disc_iter)))), \
                patch.object(cdarchive, "log_session", lambda m: None), patch.object(cdarchive, "cmd_eject", lambda a: None), \
                patch.object(cdarchive, "close_if_complete", lambda p, n: closed.append((p, n))), \
                patch.object(cdarchive, "cmd_finish", lambda ns: finished.append(ns)), \
                patch("builtins.print"):
            cdarchive.cmd_set(a, ask=lambda q: next(it), read=read)
        return reads, closed, finished

    def test_three_discs_then_closed(self):
        reads, closed, finished = self.run_set(["", "", ""], [("M1", "1"), ("M2", "2"), ("M3", "3")], [])
        self.assertEqual([r[r.index("--disc") + 1] for r in reads], ["1", "2", "3"])
        self.assertTrue(all("--eject" in r and r[0] == "standard" for r in reads))
        self.assertEqual(closed, [("Mafia", 3)])
        self.assertEqual(finished, [])

    def test_carries_on_where_it_stopped(self):
        reads, closed, _ = self.run_set(["", ""], [("M2", "2"), ("M3", "3")], [row(1)])
        self.assertEqual([r[r.index("--disc") + 1] for r in reads], ["2", "3"])
        self.assertEqual(closed, [("Mafia", 3)])

    def test_failed_disc_is_asked_again_and_skip_closes_without_it(self):
        reads, closed, finished = self.run_set(["", "", "s", ""], [("M1", "1"), ("M2", "2"), ("M3", "3")], [], read_codes=[0, 5])
        self.assertEqual([r[r.index("--disc") + 1] for r in reads], ["1", "2", "3"])
        self.assertEqual(closed, [])
        self.assertEqual(finished[0].expected, 3)

    def test_quit(self):
        reads, closed, finished = self.run_set(["q"], [], [])
        self.assertEqual((reads, closed, finished), ([], [], []))


if __name__ == "__main__":
    unittest.main()
