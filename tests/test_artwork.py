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


class CoverSearchTitleTests(unittest.TestCase):
    """0.22.1: Find image found nothing for "Dungeon Keeper (ISO)": the "(ISO)" from the downloaded file's name went
    into the Wikipedia search. Tags like (ISO), (USA), [!], Disc 1 are taken off before searching."""

    def test_tags_are_taken_off(self):
        self.assertEqual(artwork.search_title("Dungeon Keeper (ISO)"), "Dungeon Keeper")
        self.assertEqual(artwork.search_title("Half-Life (USA) [!] Disc 1"), "Half-Life")
        self.assertEqual(artwork.search_title("Mafia_Disc_02"), "Mafia")
        self.assertEqual(artwork.search_title("Quake II (BIN/CUE)"), "Quake II")
        self.assertEqual(artwork.search_title("Civilization: Call to Power"), "Civilization: Call to Power")

    def test_a_title_that_is_only_tags_is_kept(self):
        self.assertEqual(artwork.search_title("(ISO)"), "(ISO)")

    def test_the_search_uses_the_clean_title(self):
        asked = []

        def fake_get(url, limit=0, timeout=30):
            asked.append(url)
            return b'{"query": {"pages": {}}}'
        with patch.object(artwork, "_get", side_effect=fake_get):
            artwork.suggest_online("Dungeon Keeper (ISO)")
        self.assertTrue(asked)
        self.assertTrue(all("ISO" not in u for u in asked), asked)
        self.assertIn("Dungeon+Keeper", asked[0])
