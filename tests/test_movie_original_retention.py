"""Regression tests for movie archive source retention."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import movies


class MovieOriginalRetentionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / "family-video.mpg"
        self.source.write_bytes(b"original video bytes" * 256)
        self.scan = {
            "source": str(self.source),
            "kind": "files",
            "label": "family-video",
            "whole_disc": False,
            "items": [{
                "id": "1",
                "name": self.source.name,
                "files": [str(self.source)],
                "size": self.source.stat().st_size,
            }],
        }
        self.library = self.root / "movies"

    def tearDown(self):
        self.temp.cleanup()

    def test_original_is_kept_even_when_legacy_flag_is_false(self):
        def fake_encode(ff, inputs, out, *args, **kwargs):
            Path(out).write_bytes(b"encoded mp4" * 256)

        with patch.object(movies.tools, "ffmpeg", return_value="ffmpeg"), \
             patch.object(movies, "probe", return_value=60), \
             patch.object(movies, "encode", side_effect=fake_encode):
            meta = movies.backup(
                self.scan, ["1"], str(self.library), "Family Video",
                keep_original=False, quality="best", log=lambda _: None,
                status=lambda *_: None,
            )

        original = self.library / "Family_Video" / "Disc_01" / "original" / self.source.name
        self.assertTrue(original.is_file())
        self.assertEqual(original.read_bytes(), self.source.read_bytes())
        self.assertTrue(meta["original_kept"])
        self.assertTrue((original.parents[1] / "movie.json").is_file())

    def test_completed_original_survives_encode_failure_for_recovery(self):
        with patch.object(movies.tools, "ffmpeg", return_value="ffmpeg"), \
             patch.object(movies, "probe", return_value=60), \
             patch.object(movies, "encode", side_effect=RuntimeError("simulated encoder failure")):
            with self.assertRaisesRegex(RuntimeError, "simulated encoder failure"):
                movies.backup(
                    self.scan, ["1"], str(self.library), "Family Video",
                    quality="best", log=lambda _: None, status=lambda *_: None,
                )

        disc = self.library / "Family_Video" / "Disc_01"
        original = disc / "original" / self.source.name
        self.assertTrue(original.is_file())
        self.assertEqual(original.read_bytes(), self.source.read_bytes())
        self.assertFalse((disc / "movie").exists())
        self.assertFalse((disc / "movie.json").exists())
        self.assertTrue((disc / "Family_Video_Disc_01.log").is_file())


if __name__ == "__main__":
    unittest.main()
