"""Sharing that was on stays on after the app restarts (or updates itself), until the owner presses Stop.

Before, every restart came back with sharing off: friends' links stopped working until the owner
noticed and pressed Start again. The settings around it (upload slots, direct transfers, the link
board, the station name) and the invites were already kept; only the on/off wasn't."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import station_ui  # noqa: E402


class SharingKeptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [patch.object(station_ui, "CONFIG", os.path.join(self.tmp.name, "config.json")),
                        patch.object(station_ui, "_direct_start", lambda S: None)]
        for p in self.patches:
            p.start()
        station_ui.save_cfg({"upload_slots": 4})
        self.S = MagicMock(direct=None)
        self.p_share = patch.object(station_ui, "_share", lambda: self.S)
        self.p_share.start()

    def tearDown(self):
        self.p_share.stop()
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def test_start_is_remembered_and_comes_back_at_the_next_app_start(self):
        station_ui.share_op({"op": "start"})
        self.assertTrue(station_ui.cfg()["sharing_on"])
        self.assertEqual(station_ui.cfg()["upload_slots"], 4)          # other settings untouched
        self.S.reset_mock()
        self.assertTrue(station_ui.resume_sharing())                  # the app opened again
        self.S.start.assert_called_once()

    def test_stop_is_remembered_and_the_next_app_start_leaves_sharing_off(self):
        station_ui.share_op({"op": "start"})
        station_ui.share_op({"op": "stop"})
        self.assertFalse(station_ui.cfg()["sharing_on"])
        self.S.reset_mock()
        self.assertFalse(station_ui.resume_sharing())
        self.S.start.assert_not_called()

    def test_a_fresh_install_does_not_start_sharing(self):
        self.assertFalse(station_ui.resume_sharing())
        self.S.start.assert_not_called()

    def test_a_dropped_tunnel_does_not_forget_that_sharing_was_wanted(self):
        station_ui.share_op({"op": "start"})
        self.S.status = "error"                                       # no internet for a while
        self.assertTrue(station_ui.cfg()["sharing_on"])

    def test_the_app_start_turns_sharing_back_on(self):
        src = Path(station_ui.__file__).read_text(encoding="utf-8")
        main = src[src.index("def main():"):]
        self.assertIn("resume_sharing()", main)


if __name__ == "__main__":
    unittest.main()
