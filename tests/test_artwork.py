"""Cover art: stored apart from disc copies, real image types only, Wikipedia picks only from Wikimedia."""
import json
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


JPEG = b"\xff\xd8\xff\xe0" + b"\0" * 64


class MoreSourcesTests(unittest.TestCase):
    """0.22.1 (owner: "search the internet, not just Wikipedia"): Steam and GOG box art too, any picture link, a
    pasted picture, and a Search the web button that opens the browser."""

    def fake(self, url, limit=0, timeout=30):
        if "store.steampowered.com/api/storesearch" in url:
            return json.dumps({"items": [{"type": "app", "name": "Dungeon Keeper™ 2", "id": 2616460},
                                         {"type": "app", "name": "Dungeon Keeper", "id": 3946420}]}).encode()
        if "catalog.gog.com" in url:
            return json.dumps({"products": [{"title": "Dungeon Keeper Gold™", "slug": "dungeon_keeper",
                                             "coverVertical": "https://images.gog-statics.com/abc.jpg"}]}).encode()
        if "wikipedia.org/w/api.php" in url:
            return b'{"query": {"pages": {}}}'
        if "steamstatic.com" in url or "gog-statics.com" in url:
            return JPEG
        raise OSError("offline")

    def test_steam_and_gog_are_searched_and_the_exact_name_comes_first(self):
        with patch.object(artwork, "_get", side_effect=self.fake):
            items = artwork.suggest_online("Dungeon Keeper (ISO)", "games")
        labels = [x["label"] for x in items]
        self.assertEqual(labels[0], "Dungeon Keeper (Steam)")
        self.assertIn("Dungeon Keeper Gold™ (GOG)", labels)
        self.assertTrue(all(x["preview"].startswith("data:image/jpeg") for x in items))
        self.assertIn("library_600x900", items[0]["id"])

    def test_store_pictures_can_be_chosen(self):
        with tempfile.TemporaryDirectory() as lib, patch.object(artwork, "_get", return_value=JPEG):
            a = artwork.choose_online(lib, "games", "Dungeon_Keeper", "https://images.gog-statics.com/abc.jpg", "")
            self.assertEqual(a["source"], "gog")
            a = artwork.choose_online(lib, "games", "Dungeon_Keeper",
                                      "https://shared.steamstatic.com/store_item_assets/steam/apps/1/library_600x900.jpg")
            self.assertEqual(a["source"], "steam")

    PUBLIC = [(2, 1, 6, "", ("93.184.215.14", 443))]

    def test_a_picture_link(self):
        with tempfile.TemporaryDirectory() as lib, patch.object(artwork, "_get_public", return_value=JPEG), \
                patch.object(artwork.socket, "getaddrinfo", return_value=self.PUBLIC):
            a = artwork.choose_link(lib, "games", "Dungeon_Keeper", "https://example.com/dk.jpg")
            self.assertEqual((a["source"], a["file"]), ("link", "cover.jpg"))
            with patch.object(artwork.socket, "getaddrinfo", return_value=[(2, 1, 6, "", ("10.0.0.1", 443))]):
                with self.assertRaises(RuntimeError):                 # a name that points into the home network
                    artwork.choose_link(lib, "games", "Dungeon_Keeper", "https://router.example/x.jpg")
            for bad in ("http://example.com/x.jpg", "https://127.0.0.1/x.jpg", "https://192.168.1.5/x.jpg",
                        "https://localhost/x.jpg", "file:///c:/x.jpg"):
                with self.assertRaises(RuntimeError, msg=bad):
                    artwork.choose_link(lib, "games", "Dungeon_Keeper", bad)

    def test_a_picture_link_cannot_redirect_into_the_home_network(self):
        import urllib.request
        h = artwork._PublicRedirect()
        req = urllib.request.Request("https://example.com/dk.jpg")
        with patch.object(artwork.socket, "getaddrinfo", return_value=self.PUBLIC):
            nxt = h.redirect_request(req, None, 302, "Found", {}, "https://cdn.example.com/dk.jpg")
            self.assertEqual(nxt.full_url, "https://cdn.example.com/dk.jpg")
        for bad in ("http://example.com/x.jpg", "https://192.168.1.1/x.jpg", "https://127.0.0.1:8000/x.jpg"):
            with self.assertRaises(RuntimeError, msg=bad):
                h.redirect_request(req, None, 302, "Found", {}, bad)

    def test_a_link_that_is_not_a_picture_is_refused(self):
        with tempfile.TemporaryDirectory() as lib, patch.object(artwork, "_get_public", return_value=b"<html>"), \
                patch.object(artwork.socket, "getaddrinfo", return_value=self.PUBLIC):
            with self.assertRaisesRegex(RuntimeError, "isn't a JPG"):
                artwork.choose_link(lib, "games", "Dungeon_Keeper", "https://example.com/page")

    def test_a_pasted_picture(self):
        import base64
        with tempfile.TemporaryDirectory() as lib:
            a = artwork.save_pasted(lib, "games", "Dungeon_Keeper", "data:image/jpeg;base64," + base64.b64encode(JPEG).decode())
            self.assertEqual(a["source"], "pasted")
            with self.assertRaises(RuntimeError):
                artwork.save_pasted(lib, "games", "Dungeon_Keeper", "data:text/plain;base64,aGk=")

    def test_web_search_link(self):
        u = artwork.web_search_url("Dungeon Keeper (ISO)", "games")
        self.assertTrue(u.startswith("https://www.bing.com/images/search?q="))
        self.assertIn("Dungeon+Keeper+box+art", u)
        self.assertNotIn("ISO", u)
