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
            return [out]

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

    def test_selected_title_sets_produce_one_continuous_mp4(self):
        second = self.root / "family-video-part-two.mpg"
        second.write_bytes(b"second video segment" * 128)
        scan = dict(self.scan)
        scan["items"] = [
            dict(self.scan["items"][0]),
            {"id": "2", "name": second.name, "files": [str(second)], "size": second.stat().st_size},
        ]
        calls = []

        def fake_encode(ff, inputs, out, *args, **kwargs):
            calls.append((list(inputs), out, kwargs))
            Path(out).write_bytes(b"encoded continuous movie" * 128)
            return [out]

        with patch.object(movies.tools, "ffmpeg", return_value="ffmpeg"), patch.object(movies, "probe", return_value=120), patch.object(movies, "encode", side_effect=fake_encode):
            meta = movies.backup(
                scan, ["1", "2"], str(self.library), "Family Video",
                quality="best", log=lambda _: None, status=lambda *_: None,
                encoder="auto", split_mb=0,
            )

        self.assertEqual(len(calls), 1)
        self.assertEqual(len(calls[0][0]), 2)
        self.assertEqual(calls[0][2]["encoder"], "auto")
        self.assertEqual(calls[0][2]["split_mb"], 0)
        self.assertEqual(len(meta["movies"]), 1)
        self.assertEqual(meta["movies"][0]["file"], "Family_Video_Disc_01.mp4")

    def test_encoder_arguments_cover_gpu_and_cpu(self):
        self.assertIn("h264_nvenc", movies._encoder_args("gpu", "best"))
        cpu = movies._encoder_args("cpu", "best")
        self.assertIn("libx264", cpu)
        self.assertIn("slow", cpu)

    def test_split_disabled_returns_single_continuous_file(self):
        output = self.root / "continuous.mp4"
        output.write_bytes(b"movie" * 512)
        self.assertEqual(movies._split_mp4("ffmpeg", str(output), 0), [str(output)])
        self.assertTrue(output.is_file())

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

    def test_missing_ffmpeg_does_not_prevent_preservation_master(self):
        with patch.object(movies.tools, "ffmpeg", side_effect=RuntimeError("FFmpeg unavailable")):
            with self.assertRaisesRegex(RuntimeError, "FFmpeg unavailable"):
                movies.backup(self.scan, ["1"], str(self.library), "Family Video",
                              quality="best", log=lambda _: None, status=lambda *_: None)
        original = self.library / "Family_Video" / "Disc_01" / "original" / self.source.name
        self.assertTrue(original.is_file())
        self.assertEqual(original.read_bytes(), self.source.read_bytes())
        self.assertTrue((original.parents[1] / "pending.json").is_file())


if __name__ == "__main__":
    unittest.main()
