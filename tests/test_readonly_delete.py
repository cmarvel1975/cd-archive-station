"""0.22.1: files copied off a DVD keep the disc's read-only mark, and Windows refuses to delete a read-only file
([WinError 5] Access is denied on VIDEO_TS.BUP when the owner deleted an unfinished movie). hostos.rmtree clears the
mark and deletes; a movie copy no longer passes the read-only mark on."""
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import hostos
import movies


def _readonly(p):
    os.chmod(p, stat.S_IREAD)


class ReadOnlyDeleteTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(lambda: hostos.rmtree(self.temp.name, ignore_errors=True))

    def test_a_folder_with_read_only_files_is_deleted(self):
        d = Path(self.temp.name, "PEE_WEES", "Disc_01", "original", "VIDEO_TS")
        d.mkdir(parents=True)
        for n in ("VIDEO_TS.BUP", "VIDEO_TS.IFO"):
            (d / n).write_bytes(b"x")
            _readonly(d / n)
        hostos.rmtree(str(Path(self.temp.name, "PEE_WEES")))
        self.assertFalse(Path(self.temp.name, "PEE_WEES").exists())

    def test_missing_folder_with_ignore_errors(self):
        hostos.rmtree(os.path.join(self.temp.name, "nope"), ignore_errors=True)
        with self.assertRaises(OSError):
            hostos.rmtree(os.path.join(self.temp.name, "nope"))

    def test_a_movie_copy_is_not_read_only(self):
        src = Path(self.temp.name, "VIDEO_TS.IFO")
        src.write_bytes(b"\0" * 4096)
        _readonly(src)
        dst = Path(self.temp.name, "out.IFO")
        movies.copy_file(str(src), str(dst), log=lambda *a: None)
        self.assertTrue(os.stat(dst).st_mode & stat.S_IWRITE)
        os.remove(dst)                      # works without clearing anything first


if __name__ == "__main__":
    unittest.main()
