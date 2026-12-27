"""0.28.1: the app could not be closed while it shared its library (sharing counted as a busy operation), and a
tray from an earlier, ended app process stayed in the notification area forever."""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import station_ui as ui  # noqa: E402


class FakeShare:
    def __init__(self):
        self.status = "on"
        self.stopped = 0

    @property
    def active(self):
        return self.status in ("starting", "on")

    def stop(self):
        self.stopped += 1
        self.status = "off"


class ExitTests(unittest.TestCase):
    def setUp(self):
        self.p = [mock.patch.object(ui.JOB, "running", return_value=False),
                  mock.patch.object(ui, "movie_busy", return_value=False),
                  mock.patch.object(ui, "network_busy", return_value=False)]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in self.p:
            p.stop()

    def test_sharing_does_not_block_exit(self):
        with mock.patch.object(ui, "SHARE", FakeShare()):
            self.assertEqual(ui.exit_blockers(), [])

    def test_a_disc_read_still_blocks_exit(self):
        with mock.patch.object(ui.JOB, "running", return_value=True):
            self.assertEqual(ui.exit_blockers(), ["the disc read"])

    def test_movie_copy_and_network_transfer_still_block_exit(self):
        with mock.patch.object(ui, 'movie_busy', return_value=True), mock.patch.object(ui, 'network_busy', return_value=True):
            self.assertEqual(ui.exit_blockers(), ['the movie copy', 'the transfer from another station'])

    def test_exit_stops_the_tunnel_but_keeps_the_setting(self):
        sh, srv = FakeShare(), mock.Mock()
        saved = ui.cfg().get("sharing_on")
        with mock.patch.object(ui, "SHARE", sh), mock.patch.object(ui, "SERVER", srv), \
                mock.patch.object(ui, "NETWORK", None), mock.patch.object(ui, "SHUTDOWN") as ev:
            ui.shutdown_app()
        self.assertEqual(sh.stopped, 1)
        srv.shutdown.assert_called_once()
        ev.set.assert_called_once()
        self.assertEqual(ui.cfg().get("sharing_on"), saved)


class TrayTests(unittest.TestCase):
    def test_tray_leaves_when_its_app_process_ends(self):
        src = (Path(__file__).parent.parent / "src" / "CDArchiveStation.Tray.ps1").read_text(encoding="utf-8")
        self.assertIn("[int]$AppPid", src)
        self.assertIn("Get-Process -Id $AppPid", src)
        ui_src = Path(ui.__file__).read_text(encoding="utf-8")
        self.assertIn('"-AppPid", str(os.getpid())', ui_src)


if __name__ == "__main__":
    unittest.main()
