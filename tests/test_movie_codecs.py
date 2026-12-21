"""Movie backups default to AV1 (SVT-AV1): about half the size of H.264 at the same picture quality, and
royalty-free. x265 (HEVC) and H.264 stay as choices for players that cannot play AV1. When the FFmpeg build has
no encoder for the chosen codec (Fedora's ffmpeg-free has no x265 or x264), the next codec is used and the log
says so."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import movies  # noqa: E402

ALL = {"libsvtav1", "libx265", "libx264", "av1_nvenc", "hevc_nvenc", "h264_nvenc"}


class CodecArgTests(unittest.TestCase):
    def test_av1_cpu_uses_svt_av1_with_crf_and_ten_bit(self):
        a = movies._encoder_args("cpu", "best", "av1")
        self.assertEqual(a[a.index("-c:v") + 1], "libsvtav1")
        self.assertIn("-crf", a)
        self.assertIn("-preset", a)
        self.assertEqual(movies.PIX_FMT["av1"], "yuv420p10le")

    def test_hevc_cpu_uses_x265_tagged_for_apple_players(self):
        a = movies._encoder_args("cpu", "best", "hevc")
        self.assertEqual(a[a.index("-c:v") + 1], "libx265")
        self.assertEqual(a[a.index("-tag:v") + 1], "hvc1")

    def test_gpu_encoders_per_codec(self):
        self.assertIn("av1_nvenc", movies._encoder_args("gpu", "best", "av1"))
        self.assertIn("hevc_nvenc", movies._encoder_args("gpu", "best", "hevc"))
        self.assertIn("h264_nvenc", movies._encoder_args("gpu", "best", "h264"))

    def test_smaller_quality_means_higher_crf(self):
        crf = lambda q: int((a := movies._encoder_args("cpu", q, "av1"))[a.index("-crf") + 1])   # noqa: E731
        self.assertLess(crf("best"), crf("good"))
        self.assertLess(crf("good"), crf("small"))


class CodecChoiceTests(unittest.TestCase):
    def test_chosen_codec_when_the_encoder_exists(self):
        self.assertEqual(movies.pick_codec("av1", ALL), ("av1", ""))
        self.assertEqual(movies.pick_codec("hevc", ALL), ("hevc", ""))

    def test_falls_back_when_the_build_lacks_the_encoder(self):
        codec, why = movies.pick_codec("hevc", {"libsvtav1"})     # Fedora ffmpeg-free
        self.assertEqual(codec, "av1")
        self.assertIn("x265", why)
        self.assertEqual(movies.pick_codec("av1", {"libx264"})[0], "h264")

    def test_unknown_codec_means_av1(self):
        self.assertEqual(movies.pick_codec("divx", ALL)[0], "av1")


class EncodeCommandTests(unittest.TestCase):
    def test_encode_runs_svt_av1_and_records_it(self):
        seen = {}

        class P:
            def __init__(self, cmd, **kw):
                seen["cmd"] = cmd
                Path(cmd[-1]).write_bytes(b"x" * 4096)
                self.stdout, self.stderr = iter(()), type("E", (), {"read": lambda s: ""})()

            def wait(self):
                return 0
        with tempfile.TemporaryDirectory() as t, patch.object(movies.subprocess, "Popen", P), \
                patch.object(movies, "encoders", return_value=ALL), patch.object(movies, "nvenc_ready", return_value=(False, "no GPU")):
            out = os.path.join(t, "m.mp4")
            logs = []
            parts = movies.encode("ffmpeg", ["in.mpg"], out, "best", log=logs.append, codec="av1")
        self.assertEqual(parts, [out])
        cmd = seen["cmd"]
        self.assertEqual(cmd[cmd.index("-c:v") + 1], "libsvtav1")
        self.assertEqual(cmd[cmd.index("-pix_fmt") + 1], "yuv420p10le")
        self.assertTrue(any("SVT-AV1" in m for m in logs))


class BackupCodecTests(unittest.TestCase):
    def test_backup_passes_the_codec_and_records_the_one_used(self):
        with tempfile.TemporaryDirectory() as t:
            src = Path(t, "v.mpg")
            src.write_bytes(b"v" * 4096)
            scan = {"source": str(src), "kind": "files", "label": "v", "whole_disc": False,
                    "items": [{"id": "1", "name": src.name, "files": [str(src)], "size": 4096}]}
            calls = []

            def fake_encode(ff, inputs, out, *a, **kw):
                calls.append(kw)
                Path(out).write_bytes(b"m" * 2048)
                return [out]
            with patch.object(movies.tools, "ffmpeg", return_value="ffmpeg"), patch.object(movies, "probe", return_value=60), \
                    patch.object(movies, "encode", side_effect=fake_encode), \
                    patch.object(movies, "encoders", return_value={"libsvtav1", "libx264"}):
                meta = movies.backup(scan, ["1"], os.path.join(t, "movies"), "Home Video", log=lambda _: None,
                                     status=lambda *_: None, codec="hevc")
        self.assertEqual(calls[0]["codec"], "hevc")
        self.assertEqual(meta["codec"], "av1")        # this FFmpeg has no x265: AV1 is what was made


if __name__ == "__main__":
    unittest.main()
