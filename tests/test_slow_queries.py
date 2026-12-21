"""The app stays quick while a disc is being read. Opening a game in the Library used to wait for PowerShell
(which images are mounted) and the helper check (DirectX, DirectPlay): about 3 s on DigiDesktop when idle and much
longer while the drive was busy reading. Those answers now come from a cache refreshed in the background."""
import os
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import station_ui  # noqa: E402


class SlowTests(unittest.TestCase):
    def test_the_page_never_waits_for_a_slow_answer(self):
        gate = threading.Event()
        calls = []

        def slow():
            calls.append(1)
            gate.wait(30)
            return ["X.iso"]
        q = station_ui.Slow(slow, max_age=60, default=[])
        t0 = time.monotonic()
        self.assertEqual(q.get(wait=0.2), [])             # nothing known yet: the default, after the wait
        self.assertLess(time.monotonic() - t0, 2)
        self.assertEqual(q.get(wait=0.1), [])             # still running: no second query is started
        self.assertEqual(len(calls), 1)
        gate.set()
        time.sleep(0.2)
        self.assertEqual(q.get(), ["X.iso"])

    def test_a_quick_answer_is_waited_for_and_kept(self):
        n = []
        q = station_ui.Slow(lambda: n.append(1) or len(n), max_age=60, default=0)
        self.assertEqual(q.get(wait=2), 1)
        self.assertEqual(q.get(wait=2), 1)                # fresh: not asked again
        q.refresh_now()                                   # after a mount: the new answer before replying
        self.assertEqual(q.get(), 2)

    def test_a_failing_query_keeps_the_last_answer(self):
        state = {"fail": False}

        def fn():
            if state["fail"]:
                raise OSError("WMI is stuck")
            return "ok"
        q = station_ui.Slow(fn, max_age=0, default="?")
        self.assertEqual(q.get(wait=2), "ok")
        state["fail"] = True
        self.assertEqual(q.get(wait=2), "ok")

    def test_play_info_uses_the_cached_answers(self):
        import mountplay
        import tools
        gate = threading.Event()
        real_m, real_t = mountplay.mounted, tools.status
        mountplay.mounted = lambda: gate.wait(30) or []
        tools.status = lambda: gate.wait(30) or {}
        station_ui.MOUNTED.reset()
        station_ui.TOOLS_STATUS.reset()
        try:
            t0 = time.monotonic()
            info = station_ui.play_info("Nothing_Here", "1")      # first open: waits at most 5 s per answer
            self.assertLess(time.monotonic() - t0, 7)
            t0 = time.monotonic()
            station_ui.play_info("Nothing_Here", "1")                # still no answer: no long wait again
            self.assertLess(time.monotonic() - t0, 1)
            self.assertEqual(info["mounted"], [])
        finally:
            gate.set()
            mountplay.mounted, tools.status = real_m, real_t
            station_ui.MOUNTED.reset()
            station_ui.TOOLS_STATUS.reset()


if __name__ == "__main__":
    unittest.main()
