"""Finishing a game that is no longer in the library (renamed or moved a moment ago) stops with a plain message."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cdarchive  # noqa: E402


class FinishMissingGameTests(unittest.TestCase):
    def test_missing_game_exits_cleanly(self):
        with tempfile.TemporaryDirectory() as d, patch.object(cdarchive, "ROOT", d), \
                patch.object(cdarchive, "rows", lambda: []), patch.object(cdarchive, "applog", lambda *a, **k: None), \
                patch("builtins.print") as pr:
            with self.assertRaises(SystemExit) as cm:
                cdarchive.cmd_finish(SimpleNamespace(package="Gone_Game", expected=1))
            self.assertEqual(cm.exception.code, 6)
            self.assertIn("no game named Gone_Game", pr.call_args[0][0])
            self.assertFalse(os.listdir(d))


if __name__ == "__main__":
    unittest.main()
