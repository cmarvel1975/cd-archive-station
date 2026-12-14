"""Cover art: stored apart from disc copies, real image types only, Wikipedia picks only from Wikimedia."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import artwork  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 64


class ArtworkTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.lib = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_save_replace_remove(self):
        artwork.save(self.lib, "games", "Alien_Legacy", PNG, {"source": "test"})
        self.assertTrue(artwork.find(self.lib, "games", "Alien_Legacy").endswith(os.path.join("artwork", "games", "Alien_Legacy", "cover.png")))
        artwork.save(self.lib, "games", "Alien_Legacy", JPG, {"source": "test"})
        d = os.path.join(self.lib, "artwork", "games", "Alien_Legacy")
        self.assertEqual(sorted(os.listdir(d)), ["cover.jpg", "cover.json"])
        self.assertEqual(artwork.info(self.lib, "games", "Alien_Legacy")["source"], "test")
        self.assertTrue(artwork.remove(self.lib, "games", "Alien_Legacy"))
        self.assertIsNone(artwork.find(self.lib, "games", "Alien_Legacy"))
        self.assertFalse(os.path.exists(d))

    def test_rejects_non_images_and_bad_names(self):
        with self.assertRaises(RuntimeError):
            artwork.save(self.lib, "games", "X", b"<svg onload=alert(1)>", {})
        with self.assertRaises(ValueError):
            artwork.save(self.lib, "games", "../../evil", PNG, {})
        with self.assertRaises(ValueError):
            artwork.save(self.lib, "secrets", "X", PNG, {})
        self.assertIsNone(artwork.find(self.lib, "games", "..\\x"))

    def test_choose_game_only_from_wikimedia(self):
        with self.assertRaises(RuntimeError):
            artwork.choose_game(self.lib, "X", "https://evil.example/cover.jpg")
        with self.assertRaises(RuntimeError):
            artwork.choose_game(self.lib, "X", "http://upload.wikimedia.org/a.jpg")
        with patch.object(artwork, "_get", return_value=JPG):
            a = artwork.choose_game(self.lib, "X", "https://upload.wikimedia.org/wikipedia/en/a/ab/Cover.jpg", "p")
        self.assertEqual(a["source"], "wikipedia")

    def test_webp_detected(self):
        self.assertEqual(artwork.image_ext(b"RIFF\x00\x00\x00\x00WEBPVP8 "), "webp")


if __name__ == "__main__":
    unittest.main()
