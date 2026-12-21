"""Every game gets a Patches section: official patches are looked up when the game is added (PCGamingWiki's
Patches section, soggi.org's direct patch archive, the Internet Archive), direct downloads are fetched and
virus-checked into the library, sites that need their own download page are shown as links, the owner can add a
patch file by hand, and a patch is installed by running it (Windows directly, Linux in the game's Wine prefix)."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import patches  # noqa: E402

ICEWIND = """
{{ii}} The latest official patch for the base game is 1.06, available from [https://www.patches-scrolls.de/patch/2148/7/26346 Patches-Scrolls].
{{ii}} The latest official patch for Heart of Winter is 1.41, available from Patches-Scrolls: [https://www.patches-scrolls.de/patch/2150/7/26355 international] | [https://www.patches-scrolls.de/patch/2152/7/26359 German].
"""
SOF = """
{{ii}} For the Windows version, install the [https://community.pcgamingwiki.com/files/file/824-soldier-of-fortune-gold-patch/ Gold Patch] (if using the original retail release) followed by the [https://community.pcgamingwiki.com/files/file/823-soldier-of-fortune-patch/ v1.07f Beta patch].
{{ii}} For the Linux version, install [http://updates.lokigames.com/sof/ Patch 1.06a] to get the Gold content and other updates.
"""
DS = "* The latest official patch v1.11.1462 is available at [https://www.patches-scrolls.de/patch/1368/7/23631 www.patches-scrolls.de] and at [https://soggi.org/misc/game-patches.htm soggi.org].\n"
SOGGI = """<a href="../files/misc/game-patches/Dungeon-Siege_v1.11.1462_DE.7z">x</a>
<a href="../files/misc/game-patches/Dungeon-Siege_v1.11.1462_EN.7z">x</a>
<a href="../files/misc/game-patches/Dungeon-Siege_v1.10_EN.7z">x</a>
<a href="../files/misc/game-patches/Dungeon-Siege_Yesterhaven.7z">x</a>
<a href="../files/misc/game-patches/Dungeon-Siege-2_v2.3_EN.7z">x</a>
<a href="../files/misc/game-patches/Z-Steel-Soldiers_DE_1.41b.7z">x</a>"""


def wiki(text):
    return "== Essential improvements ==\n=== Patches ===" + text + "\n=== Skip intro videos ===\nfoo\n"


class PcgwTests(unittest.TestCase):
    def test_patch_links_with_versions_and_notes(self):
        found = patches.parse_pcgw(wiki(ICEWIND), "Icewind Dale")
        self.assertEqual([f["version"] for f in found], ["1.06", "1.41", "1.41"])
        self.assertEqual(found[0]["kind"], "page")                  # Patches-Scrolls has its own download page
        self.assertIn("base game", found[0]["note"])
        self.assertNotIn("{{", found[0]["note"])
        self.assertEqual(found[0]["source"], "PCGamingWiki")

    def test_linux_and_beta_patches(self):
        found = patches.parse_pcgw(wiki(SOF), "Soldier of Fortune")
        self.assertEqual([f["name"] for f in found], ["Gold Patch", "v1.07f Beta patch", "Patch 1.06a"])
        self.assertEqual(found[1]["version"], "1.07f")
        self.assertEqual(found[2]["system"], "linux")
        self.assertEqual(found[0]["system"], "windows")

    def test_version_comes_from_the_link_not_a_neighbour(self):
        found = patches.parse_pcgw(wiki(SOF), "Soldier of Fortune")
        self.assertEqual(found[0]["version"], "")                   # "Gold Patch": the 1.07f belongs to the next link

    def test_generic_link_text_gets_a_real_name(self):
        found = patches.parse_pcgw(wiki("{{ii}} Patch 1.1 can be found [https://www.patches-scrolls.de/patch/1924/7/ here].\n"), "Gunlok")
        self.assertEqual(found[0]["name"], "Gunlok patch 1.1")

    def test_links_that_are_not_patches_are_skipped(self):
        found = patches.parse_pcgw(wiki("{{ii}} [https://forums.beamdog.com/discussion/1 Icewind Dale 2: Enhanced Edition] is out.\n"), "Icewind Dale II")
        self.assertEqual(found, [])

    def test_soggi_page_link_is_left_to_the_soggi_lookup(self):
        found = patches.parse_pcgw(wiki(DS), "Dungeon Siege")
        self.assertEqual([f["url"] for f in found], ["https://www.patches-scrolls.de/patch/1368/7/23631"])

    def test_no_section(self):
        self.assertEqual(patches.parse_pcgw("== Other ==\nnothing", "X"), [])


class SoggiTests(unittest.TestCase):
    def test_direct_downloads_for_this_game_in_english(self):
        found = patches.parse_soggi(SOGGI, "Dungeon Siege")
        urls = [f["url"] for f in found]
        self.assertEqual(urls[0], "https://www.soggi.org/files/misc/game-patches/Dungeon-Siege_v1.11.1462_EN.7z")
        self.assertNotIn("Dungeon-Siege-2", " ".join(urls))
        self.assertFalse(any("_DE" in u for u in urls))
        self.assertTrue(all(f["kind"] == "direct" for f in found))
        self.assertEqual(found[0]["version"], "1.11.1462")
        self.assertTrue(found[0]["newest"])
        self.assertFalse(next(f for f in found if f["version"] == "1.10")["newest"])


class IaTests(unittest.TestCase):
    def test_sequels_are_not_this_games_patches(self):
        items = [{"id": "a", "title": "Soldier of Fortune 2 (SoF2) 1.3 Gold Patch"},
                 {"id": "b", "title": "Dungeon Siege v1.1.1460 patch"}, {"id": "c", "title": "Soldier Of Fortune v1.06 patch"}]
        with patch.object(patches.repair, "ia_search", lambda q, rows=8: items):
            self.assertEqual([f["url"][-1] for f in patches.ia("Soldier of Fortune")], ["c"])


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_lookup_saves_found_patches_and_fetches_the_newest_direct_one(self):
        found = [{"name": "Dungeon-Siege v1.11.1462 EN", "version": "1.11.1462", "url": "https://www.soggi.org/a.7z",
                  "kind": "direct", "source": "soggi.org", "newest": True, "system": "windows"},
                 {"name": "Old", "version": "1.10", "url": "https://www.soggi.org/b.7z", "kind": "direct",
                  "source": "soggi.org", "newest": False, "system": "windows"},
                 {"name": "Patches-Scrolls", "version": "1.11", "url": "https://www.patches-scrolls.de/p/1",
                  "kind": "page", "source": "PCGamingWiki", "system": "windows"}]

        def fetch(url, dest_dir, max_bytes=0):
            os.makedirs(dest_dir, exist_ok=True)
            p = os.path.join(dest_dir, os.path.basename(url))
            open(p, "wb").write(b"7z patch")
            return p
        with patch.object(patches, "find", return_value=found), patch.object(patches.repair, "url_fetch", fetch):
            st = patches.lookup(self.root, "Dungeon_Siege", "Dungeon Siege",
                                check=lambda p, label: {"ok": True, "verdict": "clean", "sha256": "ab"})
        self.assertEqual(len(st["found"]), 3)
        self.assertEqual([f["file"] for f in st["files"]], ["a.7z"])
        self.assertEqual(st["files"][0]["virus_check"], "clean")
        saved = json.load(open(os.path.join(self.root, "patches", "Dungeon_Siege", "patches.json")))
        self.assertEqual(saved["files"][0]["version"], "1.11.1462")
        self.assertTrue(os.path.isfile(os.path.join(self.root, "patches", "Dungeon_Siege", "files", "a.7z")))

    def test_flagged_download_is_deleted_and_not_listed(self):
        found = [{"name": "P", "version": "1.1", "url": "https://x.org/p.exe", "kind": "direct", "source": "s",
                  "newest": True, "system": "windows"}]

        def fetch(url, dest_dir, max_bytes=0):
            os.makedirs(dest_dir, exist_ok=True)
            p = os.path.join(dest_dir, "p.exe")
            open(p, "wb").write(b"MZ")
            return p
        with patch.object(patches, "find", return_value=found), patch.object(patches.repair, "url_fetch", fetch):
            st = patches.lookup(self.root, "G", "G", check=lambda p, label: {"ok": False, "verdict": "flagged by 12 engines"})
        self.assertEqual(st["files"], [])
        self.assertIn("flagged", st["found"][0]["refused"])
        self.assertFalse(os.listdir(os.path.join(self.root, "patches", "G", "files")))

    def test_owner_adds_a_patch_file(self):
        src = os.path.join(self.root, "sof_107f.exe")
        open(src, "wb").write(b"MZ patch")
        st = patches.add_file(self.root, "Soldier_of_Fortune", src, check=lambda p, label: {"ok": True, "verdict": "clean"})
        self.assertEqual(st["files"][0]["file"], "sof_107f.exe")
        self.assertEqual(st["files"][0]["source"], "added by hand")
        self.assertTrue(os.path.isfile(src))                         # the owner's own file stays where it was

    def test_install_runs_the_patch_on_windows_and_records_it(self):
        src = os.path.join(self.root, "p.exe")
        open(src, "wb").write(b"MZ")
        st = patches.add_file(self.root, "G", src, check=lambda p, label: {"ok": True, "verdict": "clean"})
        ran = []
        how = patches.install(self.root, "G", st["files"][0]["id"], system="windows",
                              popen=lambda cmd, **kw: ran.append(cmd))
        self.assertEqual(ran[0][0], os.path.join(self.root, "patches", "G", "files", "p.exe"))
        self.assertIn("started", how)
        self.assertEqual(len(patches.state(self.root, "G")["files"][0]["installed"]), 1)

    def test_install_on_linux_uses_the_games_wine_prefix(self):
        src = os.path.join(self.root, "p.exe")
        open(src, "wb").write(b"MZ")
        st = patches.add_file(self.root, "G", src, check=lambda p, label: {"ok": True, "verdict": "clean"})
        pfx = os.path.join(self.root, "play", "G", "wine")
        os.makedirs(pfx)
        ran = []
        with patch.object(patches.winerun, "find_wine", return_value="/usr/bin/wine"):
            patches.install(self.root, "G", st["files"][0]["id"], system="linux",
                            popen=lambda cmd, **kw: ran.append((cmd, kw.get("env", {}).get("WINEPREFIX"))))
        self.assertEqual(ran[0][0][0], "/usr/bin/wine")
        self.assertEqual(ran[0][1], pfx)

    def test_linux_without_the_game_installed_says_so(self):
        src = os.path.join(self.root, "p.exe")
        open(src, "wb").write(b"MZ")
        st = patches.add_file(self.root, "G", src, check=lambda p, label: {"ok": True, "verdict": "clean"})
        with self.assertRaises(RuntimeError) as e:
            patches.install(self.root, "G", st["files"][0]["id"], system="linux", popen=lambda *a, **k: None)
        self.assertIn("Install the game", str(e.exception))

    def test_lookup_is_due_once_and_then_monthly(self):
        self.assertTrue(patches.due(self.root, "G"))
        patches._save(self.root, "G", {"looked_up": patches._now()})
        self.assertFalse(patches.due(self.root, "G"))


if __name__ == "__main__":
    unittest.main()


class FetchOneTests(unittest.TestCase):
    def test_owner_fetches_a_listed_direct_download(self):
        with tempfile.TemporaryDirectory() as root:
            patches._save(root, "G", {"found": [{"name": "Extra", "version": "", "url": "https://www.soggi.org/x.7z",
                                                 "kind": "direct", "source": "soggi.org", "system": "windows"},
                                                {"name": "Page", "url": "https://www.patches-scrolls.de/p/1", "kind": "page",
                                                 "source": "PCGamingWiki"}]})

            def fetch(url, dest_dir, max_bytes=0):
                os.makedirs(dest_dir, exist_ok=True)
                p = os.path.join(dest_dir, "x.7z")
                open(p, "wb").write(b"7z")
                return p
            ok = lambda p, label: {"ok": True, "verdict": "clean", "sha256": "cd"}     # noqa: E731
            with patch.object(patches.repair, "url_fetch", fetch):
                st = patches.fetch(root, "G", "https://www.soggi.org/x.7z", check=ok)
                self.assertEqual(st["files"][0]["name"], "Extra")
                with self.assertRaises(RuntimeError):                 # a page link is never fetched by the app
                    patches.fetch(root, "G", "https://www.patches-scrolls.de/p/1", check=ok)
                with self.assertRaises(RuntimeError):                 # nor a link that wasn't found by the lookup
                    patches.fetch(root, "G", "https://evil.example/x.exe", check=ok)
