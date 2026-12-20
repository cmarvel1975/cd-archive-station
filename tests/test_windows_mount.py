"""Windows Mount & Play should retain the sibling CUE when the selected master is a descriptor."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import hostos
import mountplay
import tools


class WindowsDescriptorMountTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ccd = os.path.join(self.tmp.name, "Game.ccd")
        self.cue = os.path.join(self.tmp.name, "Game.cue")
        Path(self.ccd).write_text("[CloneCD]\n", encoding="utf-8")
        Path(self.cue).write_text('FILE "Game.bin" BINARY\nTRACK 01 MODE1/2352\nINDEX 01 00:00:00\n', encoding="utf-8")
        Path(os.path.join(self.tmp.name, "Game.bin")).write_bytes(b"disc")
        Path(os.path.join(self.tmp.name, "Game.img")).write_bytes(b"disc")

    def test_music_mount_from_ccd_uses_sibling_cue_not_ccd_cue(self):
        run = mock.Mock(return_value=mock.Mock(returncode=0, stdout="", stderr=""))
        with mock.patch.object(hostos, "LINUX", False), \
             mock.patch.object(mountplay, "mounted", return_value=[]), \
             mock.patch.object(tools, "wincdemu_batchmnt", return_value="C:/WinCDEmu/batchmnt.exe"), \
             mock.patch.object(mountplay, "free_letter", return_value="Z:"), \
             mock.patch.object(mountplay.subprocess, "run", run), \
             mock.patch.object(mountplay.os.path, "exists", return_value=True):
            self.assertEqual(mountplay.mount(self.ccd, music=True), "Z:")
        self.assertEqual(run.call_args.args[0][1], self.cue)

    def test_music_mount_from_mds_uses_sibling_cue_not_mds_cue(self):
        mds = os.path.join(self.tmp.name, "Game.mds")
        Path(mds).write_bytes(b"descriptor")
        run = mock.Mock(return_value=mock.Mock(returncode=0, stdout="", stderr=""))
        with mock.patch.object(hostos, "LINUX", False), \
             mock.patch.object(mountplay, "mounted", return_value=[]), \
             mock.patch.object(tools, "wincdemu_batchmnt", return_value="C:/WinCDEmu/batchmnt.exe"), \
             mock.patch.object(mountplay, "free_letter", return_value="Z:"), \
             mock.patch.object(mountplay.subprocess, "run", run), \
             mock.patch.object(mountplay.os.path, "exists", return_value=True):
            self.assertEqual(mountplay.mount(mds, music=True), "Z:")
        self.assertEqual(run.call_args.args[0][1], self.cue)


if __name__ == "__main__":
    unittest.main()
