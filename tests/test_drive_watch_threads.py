"""Seen live on DigiDesktop: the USB drive wedged on a chipped disc and the app's drive watcher started a new
helper thread every 2 seconds to ask the drive for its volume name. Each one hung inside Windows, so after a few
hours the app held 1,299 stuck threads and could not even be closed. The watcher must keep at most one
question per drive in flight, and say plainly that the drive stopped answering."""
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import station_ui  # noqa: E402


class OneQuestionAtATimeTests(unittest.TestCase):
    def setUp(self):
        self.release = threading.Event()
        self.addCleanup(self.release.set)

    def stuck(self):
        self.release.wait(30)
        return {"ready": True}

    def test_a_hung_question_is_not_asked_again(self):
        ask = station_ui.Bounded()
        calls = []

        def probe():
            calls.append(1)
            return self.stuck()
        before = threading.active_count()
        for _ in range(20):
            self.assertIsNone(ask.call("E:", probe, 0.05))
        self.assertEqual(len(calls), 1)
        self.assertLessEqual(threading.active_count() - before, 1)

    def test_answers_come_back_and_the_next_question_runs(self):
        ask = station_ui.Bounded()
        self.assertEqual(ask.call("E:", lambda: {"ready": True}, 2), {"ready": True})
        self.assertEqual(ask.call("E:", lambda: {"ready": False}, 2), {"ready": False})

    def test_other_drives_are_still_asked(self):
        ask = station_ui.Bounded()
        ask.call("E:", self.stuck, 0.05)
        self.assertEqual(ask.call("F:", lambda: 1, 2), 1)

    def test_a_failing_question_does_not_keep_the_drive_busy(self):
        ask = station_ui.Bounded()

        def boom():
            raise OSError("drive gone")
        self.assertIsNone(ask.call("E:", boom, 2))
        self.assertEqual(ask.call("E:", lambda: 2, 2), 2)

    def test_stuck_for_reports_how_long_the_drive_has_not_answered(self):
        ask = station_ui.Bounded()
        self.assertEqual(ask.stuck_for("E:"), 0)
        ask.call("E:", self.stuck, 0.05)
        time.sleep(0.1)
        self.assertGreater(ask.stuck_for("E:"), 0.05)
        self.release.set()
        time.sleep(0.2)
        self.assertEqual(ask.stuck_for("E:"), 0)


class StuckDriveMessageTests(unittest.TestCase):
    def test_page_tells_the_owner_to_replug_a_stuck_drive(self):
        html = (Path(station_ui.__file__).parent / "ui" / "index.html").read_text(encoding="utf-8")
        self.assertIn("d.stuck", html)
        self.assertIn("unplug it and plug it back in", html)


if __name__ == "__main__":
    unittest.main()
