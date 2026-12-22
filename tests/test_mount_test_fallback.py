"""Windows mounts some images but can't read their file system (Forsaken disc 1: a packet-written CD-R whose
ISO 9660 tree spans two data tracks; the mounted drive shows no file system). The mount test then failed with
PowerShell's "A parameter cannot be found that matches parameter name 'File'" and the disc could never be
Files verified. Now the image's own file list (read by the app) is compared with the disc instead."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cdarchive  # noqa: E402

DISC = ["\\DATA\\LEVEL1.DAT|4096", "\\SETUP.EXE|1234"]


class MountTestFallback(unittest.TestCase):
    def run_test(self, disc, image, out="ERROR NOFS"):
        with mock.patch.object(cdarchive.hostos, "WINDOWS", True), \
                mock.patch.object(cdarchive, "ps", return_value=out) as ps, \
                mock.patch.object(cdarchive, "_tree", return_value=disc), \
                mock.patch.object(cdarchive, "_image_tree", return_value=image):
            return cdarchive.mount_test("D:\\lib\\Forsaken_Disc_01.iso"), ps

    def test_windows_cannot_read_the_image_so_the_apps_own_list_is_used(self):
        r, _ = self.run_test(DISC, list(DISC))
        self.assertTrue(r["ok"])
        self.assertTrue(r["summary"].startswith("mount test passed: all 2 files present with identical sizes"))
        self.assertIn("Windows could not read", r["summary"])

    def test_a_missing_file_still_fails(self):
        r, _ = self.run_test(DISC, DISC[:1])
        self.assertFalse(r["ok"])
        self.assertIn("1 differences", r["summary"])

    def test_names_written_differently_fall_back_to_sizes(self):
        r, _ = self.run_test(DISC, ["\\DATA\\LEVEL1~1.DAT|4096", "\\SETUP.EXE|1234"])
        self.assertTrue(r["ok"])
        self.assertIn("sizes only", r["summary"])

    def test_the_script_names_an_unreadable_image(self):
        _, ps = self.run_test(DISC, DISC)
        self.assertIn("NOFS", ps.call_args_list[0][0][0])

    def test_a_normal_windows_result_is_unchanged(self):
        r, _ = self.run_test(DISC, [], out="FILES=2 IMAGE=2 DIFF=0")
        self.assertTrue(r["ok"])
        self.assertNotIn("Windows could not read", r["summary"])

    def test_other_errors_still_say_could_not_run(self):
        r, _ = self.run_test(DISC, DISC, out="ERROR the mounted image got no drive letter")
        self.assertFalse(r["ok"])
        self.assertIn("could not run", r["summary"])


if __name__ == "__main__":
    unittest.main()
