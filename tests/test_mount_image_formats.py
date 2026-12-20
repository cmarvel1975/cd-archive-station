"""Mount-image selection must preserve track-aware descriptors and companion files."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import mountplay


class ImageForFormatTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def touch(self, name):
        p = os.path.join(self.root, name)
        Path(p).write_bytes(b"fixture")
        return p

    def test_prefers_cue_over_raw_bin(self):
        self.touch("Game.bin")
        cue = self.touch("Game.cue")
        self.assertEqual(mountplay.image_for(self.root, "Game"), cue)

    def test_uses_clonecd_descriptor_with_img_companion(self):
        self.touch("Game.img")
        ccd = self.touch("Game.ccd")
        self.assertEqual(mountplay.image_for(self.root, "Game"), ccd)

    def test_uses_alcohol_descriptor_with_mdf_companion(self):
        self.touch("Game.mdf")
        mds = self.touch("Game.mds")
        self.assertEqual(mountplay.image_for(self.root, "Game"), mds)

    def test_uses_self_contained_nero_image(self):
        nrg = self.touch("Game.nrg")
        self.assertEqual(mountplay.image_for(self.root, "Game"), nrg)

    def test_uses_iso_when_no_track_descriptor_exists(self):
        iso = self.touch("Game.iso")
        self.assertEqual(mountplay.image_for(self.root, "Game"), iso)

    def test_ignores_orphan_mdf_without_mds(self):
        self.touch("Game.mdf")
        self.assertIsNone(mountplay.image_for(self.root, "Game"))

    def test_uses_standalone_img_when_no_descriptor_exists(self):
        img = self.touch("Game.img")
        self.assertEqual(mountplay.image_for(self.root, "Game"), img)

    def test_prefers_descriptor_order_cue_then_ccd_then_mds_then_nrg(self):
        self.touch("Game.img")
        ccd = self.touch("Game.ccd")
        self.touch("Game.mdf")
        self.touch("Game.mds")
        self.touch("Game.nrg")
        cue = self.touch("Game.cue")
        self.assertEqual(mountplay.image_for(self.root, "Game"), cue)
        os.remove(cue)
        self.assertEqual(mountplay.image_for(self.root, "Game"), ccd)


if __name__ == "__main__":
    unittest.main()
