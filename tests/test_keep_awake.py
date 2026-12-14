"""A damaged read runs for hours; if Windows goes to sleep halfway, the read dies. Disc jobs ask Windows to
stay awake while they run (ES_CONTINUOUS | ES_SYSTEM_REQUIRED; Windows drops it when the process ends)."""
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cdarchive  # noqa: E402


class KeepAwakeTests(unittest.TestCase):
    def test_sets_continuous_system_required(self):
        calls = []
        k32 = types.SimpleNamespace(SetThreadExecutionState=lambda f: calls.append(f) or 1)
        with patch.object(cdarchive, "_kernel32", lambda: k32):
            self.assertTrue(cdarchive.keep_awake())
        self.assertEqual(calls, [0x80000000 | 0x00000001])

    def test_harmless_off_windows(self):
        with patch.object(cdarchive, "_kernel32", lambda: None):
            self.assertFalse(cdarchive.keep_awake())

    def test_disc_commands_keep_awake(self):
        for c in ("image", "standard", "deep", "salvage", "fill", "repair"):
            self.assertIn(c, cdarchive.AWAKE_COMMANDS)
        self.assertNotIn("inspect", cdarchive.AWAKE_COMMANDS)


if __name__ == "__main__":
    unittest.main()
