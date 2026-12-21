"""Repair reaches inside disc images and finds whole disc images online:
- a burned CD holding GAME.ISO: the damaged file inside the image (OBJECTS.DSR) is what gets searched for and
  replaced, at the sectors it occupies on the outer disc;
- archive.org items that hold the game's disc image inside a ZIP (redump-style "Game (USA).zip" with a .bin/.cue)
  are opened: the image member is fetched and the damaged file is taken out of it, still byte-proven;
- a disc image inside a downloaded archive (.7z) is opened the same way."""
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import repair  # noqa: E402
from fakedisc import build_iso  # noqa: E402

INNER_N, OUTER_N, AT = 300, 400, 40
OBJ = bytes((i * 7) % 251 for i in range(150 * 2048))     # OBJECTS.DSR, 150 sectors at inner LBA 100
OK = lambda p, label: {"ok": True, "verdict": "clean"}     # noqa: E731


def blob(sectors, n):
    return b"".join(sectors.get(i, bytes(2048)) for i in range(n))


def inner_image():
    return blob(build_iso(INNER_N, [("SETUP.EXE", 30, 20), ("OBJECTS.DSR", 100, 150)], {"OBJECTS.DSR": OBJ}), INNER_N)


class NestedRepairTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.inner = inner_image()
        outer = blob(build_iso(OUTER_N, [("GAME.ISO", AT, INNER_N)], content={"GAME.ISO": self.inner}), OUTER_N)
        self.bad = [AT + 120, AT + 121]                     # inside OBJECTS.DSR (inner 120, 121)
        self.odir = os.path.join(self.tmp.name, "original")
        os.makedirs(self.odir)
        damaged = bytearray(outer)
        for lba in self.bad:
            damaged[lba * 2048:(lba + 1) * 2048] = bytes(2048)
        open(os.path.join(self.odir, "N_Disc_01.iso"), "wb").write(damaged)
        self.outer = outer

    def tearDown(self):
        self.tmp.cleanup()

    def test_damage_is_listed_as_the_file_inside_the_image(self):
        dmg = repair.damaged_files(os.path.join(self.odir, "N_Disc_01.iso"), self.bad)
        self.assertEqual([d["path"] for d in dmg], ["\\GAME.ISO>\\OBJECTS.DSR"])
        self.assertEqual(dmg[0]["lba"], AT + 100)
        self.assertEqual(dmg[0]["size"], len(OBJ))
        self.assertEqual(dmg[0]["bad"], self.bad)

    def test_file_inside_the_image_is_repaired_from_a_proven_copy(self):
        src = os.path.join(self.tmp.name, "dl")
        os.makedirs(src)
        open(os.path.join(src, "OBJECTS.DSR"), "wb").write(OBJ)
        fdir = os.path.join(self.tmp.name, "fixed")
        rep = repair.make_fixed(self.odir, fdir, "N_Disc_01", self.bad, [src], check=OK)
        self.assertEqual([r["path"] for r in rep["repaired"]], ["\\GAME.ISO>\\OBJECTS.DSR"])
        self.assertEqual(rep["still_damaged"], [])
        self.assertEqual(open(os.path.join(fdir, "N_Disc_01.iso"), "rb").read(), self.outer)

    def test_a_different_version_is_not_used(self):
        src = os.path.join(self.tmp.name, "dl")
        os.makedirs(src)
        other = bytearray(OBJ)
        other[5] ^= 1
        open(os.path.join(src, "OBJECTS.DSR"), "wb").write(bytes(other))
        rep = repair.make_fixed(self.odir, os.path.join(self.tmp.name, "fixed"), "N_Disc_01", self.bad, [src], check=OK)
        self.assertEqual(rep["repaired"], [])


class DiscImageSourceTests(unittest.TestCase):
    """The game's own disc image from archive.org (or a downloaded archive) repairs a damaged plain disc."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.good = inner_image()
        self.odir = os.path.join(self.tmp.name, "original")
        os.makedirs(self.odir)
        self.bad = [150, 151]
        d = bytearray(self.good)
        for lba in self.bad:
            d[lba * 2048:(lba + 1) * 2048] = bytes(2048)
        open(os.path.join(self.odir, "G_Disc_01.iso"), "wb").write(d)

    def tearDown(self):
        self.tmp.cleanup()

    def test_image_inside_an_archive_org_zip_is_fetched_and_used(self):
        fetched = []
        files = [{"name": "CD/Game (USA).zip", "size": 9_000_000}, {"name": "cover.jpg", "size": 1000}]
        members = [("Game (USA).cue", 80), ("Game (USA).iso", len(self.good))]

        def fetch(identifier, path, dest_dir, max_bytes=0):
            fetched.append(path)
            os.makedirs(dest_dir, exist_ok=True)
            p = os.path.join(dest_dir, os.path.basename(path))
            open(p, "wb").write(self.good)
            return p
        with patch.object(repair, "ia_files", lambda i: files), \
                patch.object(repair, "ia_zip_listing", lambda i, z: members), patch.object(repair, "ia_fetch", fetch):
            rep = repair.make_fixed(self.odir, os.path.join(self.tmp.name, "fixed"), "G_Disc_01", self.bad, [],
                                    ia_items=["some-item"], check=OK)
        self.assertEqual(fetched, ["CD/Game (USA).zip/Game (USA).iso"])
        self.assertEqual([r["path"] for r in rep["repaired"]], ["\\OBJECTS.DSR"])
        self.assertIn("Game (USA).iso", rep["repaired"][0]["source"])

    def test_image_inside_a_downloaded_archive_is_opened(self):
        arc = os.path.join(self.tmp.name, "dl", "game.zip")
        os.makedirs(os.path.dirname(arc))
        with zipfile.ZipFile(arc, "w") as z:
            z.writestr("Game (USA)/Game (USA).iso", self.good)
        rep = repair.make_fixed(self.odir, os.path.join(self.tmp.name, "fixed"), "G_Disc_01", self.bad, [arc], check=OK)
        self.assertEqual([r["path"] for r in rep["repaired"]], ["\\OBJECTS.DSR"])


if __name__ == "__main__":
    unittest.main()


class SearchTermTests(unittest.TestCase):
    def test_file_inside_an_image_names_its_own_game_folder(self):
        self.assertEqual(repair.search_titles("Dungeon Siege", ["\\FLT-DS1.ISO>\\DSIEGE\\RESOUR_1\\OBJECT_1.DSR"]),
                         ["Dungeon Siege", "Dsiege"])
        self.assertEqual(repair.search_titles("Games Disk 1", ["\\GAME.ISO>\\OBJECTS.DSR"]), ["Games Disk 1"])

    def test_redump_names_from_the_read_are_searched_too(self):
        res = {"redump_data": "Half-Life (USA)", "redump_candidates": ["Half-Life (USA)", "Half-Life (Europe)", "A", "B"],
               "nested": [{"redump": {"candidates": ["Dungeon Siege (USA) (Disc 1)"], "exact": None}}]}
        self.assertEqual(repair.redump_names(res),
                         ["Half-Life (USA)", "Dungeon Siege (USA) (Disc 1)", "Half-Life (Europe)"])
        self.assertEqual(repair.redump_names({}), [])


def version_block(product):
    """The StringFileInfo entry a Windows program carries for its product name (UTF-16, 32-bit aligned)."""
    key = "ProductName".encode("utf-16-le") + b"\0\0"
    value = product.encode("utf-16-le") + b"\0\0" if product else b""
    head = (0).to_bytes(2, "little") + (len(value) // 2).to_bytes(2, "little") + (1).to_bytes(2, "little") + key
    pad = b"\0" * (-len(head) % 4)
    return b"MZ" + b"\0" * 300 + head + pad + value


class ProductNameTests(unittest.TestCase):
    def test_product_name_of_a_program(self):
        self.assertEqual(repair.exe_product(version_block("Battle Realms")), "Battle Realms")
        self.assertEqual(repair.exe_product(b"MZ" + b"\0" * 400), "")

    def test_an_empty_product_name_is_not_read_into_the_next_entry(self):
        key = "ProductVersion".encode("utf-16-le") + b"\0\0"          # the next String entry of the table
        nxt = (0).to_bytes(2, "little") + (4).to_bytes(2, "little") + (1).to_bytes(2, "little") + key \
            + "1.0".encode("utf-16-le") + b"\0\0"
        self.assertEqual(repair.exe_product(version_block("") + nxt), "")
        # a name with control characters is junk from somewhere else in the program
        self.assertEqual(repair.exe_product(version_block("Ab\x04cdef")), "")

    def test_installer_and_system_names_are_not_game_titles(self):
        self.assertEqual(repair.exe_product(version_block("InstallShield (R)")), "")
        self.assertEqual(repair.exe_product(version_block("Microsoft(R) Windows(R) Operating System")), "")

    def test_a_folders_program_names_the_game_for_the_search(self):
        t = repair.search_titles("Games Disk v1", ["\\BATTLE\\MODELS\\MODELS.H2O", "\\AOE2AOK\\DATA\\GRAPHICS.DRS"],
                                 products={"BATTLE": "Battle Realms", "AOE2AOK": "Age of Empires II: The Age of Kings"})
        self.assertEqual(t, ["Games Disk v1", "Battle Realms", "Age of Empires II: The Age of Kings"])


class ProgramFileNameTests(unittest.TestCase):
    def test_a_long_program_name_can_name_the_game(self):
        self.assertEqual(repair.title_from_filename("Battle_Realms_F.exe"), "Battle Realms")
        self.assertEqual(repair.title_from_filename("Thief2.exe"), "")           # one word: too vague to search
        self.assertEqual(repair.title_from_filename("RegSetup.exe"), "")
        self.assertEqual(repair.title_from_filename("BATTLE~1.EXE"), "")
