"""Each update or restart opened a new app window and left the old ones open, talking to an app that had
already closed ("Lost contact with the app"). Only one copy of the app runs, so on start every window of the
app's own Edge profile is a leftover and is closed. Other Edge windows are never touched."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import station_ui  # noqa: E402

PROF = r"C:\Users\chris\AppData\Local\CDArchiveStation\window"
EDGE = r'"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"'
PROCS = [
    (100, f"{EDGE} --app=http://127.0.0.1:61399/?t=x --user-data-dir={PROF} --window-size=1280,800"),
    (101, f'{EDGE} --type=renderer --user-data-dir="{PROF}" --lang=en-US'),
    (102, f"{EDGE} --type=gpu-process --user-data-dir={PROF}"),
    (200, f"{EDGE} --profile-directory=Default"),                 # the user's own browsing
    (201, f"{EDGE} --type=renderer --lang=en-US"),
    (300, f"{EDGE} --app=https://example.com --user-data-dir=C:\\Other\\window"),
    (400, None),
]


class LeftoverWindowTests(unittest.TestCase):
    def test_only_the_apps_own_browser_processes(self):
        self.assertEqual(station_ui.stale_window_pids(PROCS, PROF), [100])

    def test_profile_match_ignores_case_and_quotes(self):
        procs = [(7, f'{EDGE} --app=http://127.0.0.1:1/ "--user-data-dir={PROF.lower()}"')]
        self.assertEqual(station_ui.stale_window_pids(procs, PROF), [7])

    def test_start_closes_leftovers_before_opening_its_window(self):
        calls = []
        with patch.object(station_ui, "close_app_windows", lambda: calls.append("close")), \
                patch.object(station_ui, "open_window", lambda url: calls.append("open")):
            station_ui.open_fresh_window("http://127.0.0.1:5/?t=y")
        self.assertEqual(calls, ["close", "open"])


if __name__ == "__main__":
    unittest.main()
