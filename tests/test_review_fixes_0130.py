"""Regressions for the 0.13.0 review of 0.10.2-0.12.2: tray freeze, stale-copy kill, mount cache growth."""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import mountplay  # noqa: E402


class TrayScript(unittest.TestCase):
    def test_no_bare_get_diskimage(self):
        # Get-DiskImage without -ImagePath/-Volume/-DevicePath prompts for ImagePath and blocks the hidden tray
        text = (ROOT / "src" / "CDArchiveStation.Tray.ps1").read_text(encoding="utf-8")
        for m in re.finditer(r"Get-DiskImage([^\n|}]*)", text):
            self.assertRegex(m.group(1), r"-(ImagePath|Volume|DevicePath)\b", m.group(0))

    def test_timer_does_not_query_disks(self):
        text = (ROOT / "src" / "CDArchiveStation.Tray.ps1").read_text(encoding="utf-8")
        tick = text[text.index("Add_Tick"):]
        self.assertNotIn("Get-MountedImages", tick)
        self.assertNotIn("Get-Volume", tick)


class StaleCopy(unittest.TestCase):
    def test_slow_copy_is_not_force_stopped(self):
        import station_ui
        calls = []

        def slow_then_ok(timeout=2):
            calls.append(timeout)
            return None if timeout <= 2 else "http://127.0.0.1:1/?t=x"
        with mock.patch.object(station_ui, "first_copy", return_value=False), \
                mock.patch.object(station_ui, "already_running", side_effect=slow_then_ok), \
                mock.patch.object(station_ui, "recover_stale_copy") as rec, \
                mock.patch.object(sys, "argv", ["station_ui.py", "--no-window"]):
            station_ui.main()
        rec.assert_not_called()
        self.assertGreater(max(calls), 2)


class MountCache(unittest.TestCase):
    def test_normalized_image_leaves_only_an_iso(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "Game.nrg")
            Path(src).write_bytes(b"x")
            cache = os.path.join(d, "cache")

            def fake_write(layout, folder, base):
                Path(folder, base + ".bin").write_bytes(b"\0" * 2048 * 4)
                Path(folder, base + ".cue").write_text(f'FILE "{base}.bin" BINARY\n  TRACK 01 MODE1/2048\n    INDEX 01 00:00:00\n')
            with mock.patch("imageconv.open_image", return_value=object()), \
                    mock.patch("imageconv.write_bincue", side_effect=fake_write), \
                    mock.patch.object(mountplay, "_safe_loops", return_value=[]):
                iso = mountplay.data_iso(src, cache=cache)
                again = mountplay.data_iso(src, cache=cache)
            self.assertEqual(iso, again)
            self.assertTrue(iso.endswith(".iso") and os.path.isfile(iso))
            self.assertEqual(os.listdir(cache), [os.path.basename(iso)])


if __name__ == "__main__":
    unittest.main()
