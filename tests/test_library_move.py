"""Library: rename a game and move a disc into another game.

Mafia CD 1 was saved as game "Mafia_Cd_1" and CD 2 as "MAFIA". Both belong in one "Mafia" game:
original/Mafia/Disc_01 and Disc_02, files renamed, cue/dat/hash/report contents following, inventory rows moved."""
import csv
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import libmove  # noqa: E402
import cdarchive  # noqa: E402

FIELDS = cdarchive.FIELDS


class _Library(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.lib = self.tmp.name
        self._disc("Mafia_Cd_1", 1, "Mafia_Cd_1", "PROTECTED", "MAFIA_CD_1")
        self._disc("MAFIA", 2, "MAFIA", "VERIFIED", "Mafia_cd_2")
        os.makedirs(os.path.join(self.lib, "artwork", "games", "Mafia_Cd_1"))
        open(os.path.join(self.lib, "artwork", "games", "Mafia_Cd_1", "cover.jpg"), "wb").write(b"jpg")

    def tearDown(self):
        self.tmp.cleanup()

    def _disc(self, pkg, n, title, status, label):
        base = f"{pkg}_Disc_{n:02d}"
        d = os.path.join(self.lib, "original", pkg, f"Disc_{n:02d}")
        os.makedirs(d)
        open(os.path.join(d, base + " (Track 01).bin"), "wb").write(b"x" * 2352)
        open(os.path.join(d, base + ".iso"), "wb").write(b"y" * 2048)
        open(os.path.join(d, base + ".cue"), "w").write(f'FILE "{base} (Track 01).bin" BINARY\n  TRACK 01 MODE1/2352\n')
        open(os.path.join(d, base + ".hashes.txt"), "w").write(f"{title}\n{base}.iso  sha256 abc\n")
        json.dump({"status": status, "iso": os.path.join(d, base + ".iso")},
                  open(os.path.join(d, "read_result.json"), "w"))
        open(os.path.join(d, "read_log.jsonl"), "w").write('{"event": "probe"}\n')
        open(os.path.join(d, "READ_REPORT.md"), "w").write(f"# {title} disc {n}\n`{base}.iso`\n")
        json.dump({"title": title, "status": "IN_PROGRESS"}, open(os.path.join(self.lib, "original", pkg, ".package_state.json"), "w"))
        open(os.path.join(self.lib, "original", pkg, "SOFTWARE_METADATA.md"), "w").write(f"# {title}\n")
        inv = os.path.join(self.lib, "INVENTORY.csv")
        rs = self._rows()
        rs.append({"software_package": pkg, "title": title, "disc_number": str(n), "volume_label": label,
                   "image_filename": base + ".cue", "verification_status": status, "files_copy": "", "sha256": "abc", "image_size_bytes": "2352"})
        with open(inv, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, FIELDS, restval="")
            w.writeheader()
            w.writerows(rs)

    def _rows(self):
        inv = os.path.join(self.lib, "INVENTORY.csv")
        if not os.path.exists(inv):
            return []
        with open(inv, newline="", encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))

    def _orig(self, *p):
        return os.path.join(self.lib, "original", *p)



class LibraryMoveTests(_Library):
    # ------------------------------------------------------------------ moving one disc
    def test_move_disc_into_another_game(self):
        libmove.move_disc(self.lib, "Mafia_Cd_1", 1, "MAFIA", 1)
        d = self._orig("MAFIA", "Disc_01")
        self.assertTrue(os.path.isfile(os.path.join(d, "MAFIA_Disc_01 (Track 01).bin")))
        self.assertTrue(os.path.isfile(os.path.join(d, "MAFIA_Disc_01.iso")))
        self.assertIn('FILE "MAFIA_Disc_01 (Track 01).bin"', open(os.path.join(d, "MAFIA_Disc_01.cue")).read())
        self.assertIn("MAFIA_Disc_01.iso", open(os.path.join(d, "MAFIA_Disc_01.hashes.txt")).read())
        r = json.load(open(os.path.join(d, "read_result.json")))
        self.assertEqual(r["iso"], os.path.join(d, "MAFIA_Disc_01.iso"))
        self.assertFalse(os.path.exists(self._orig("Mafia_Cd_1")), "an emptied game folder is removed")

    def test_move_disc_updates_inventory(self):
        libmove.move_disc(self.lib, "Mafia_Cd_1", 1, "MAFIA", 1)
        rs = {(r["software_package"], r["disc_number"]): r for r in self._rows()}
        self.assertEqual(set(rs), {("MAFIA", "1"), ("MAFIA", "2")})
        self.assertEqual(rs[("MAFIA", "1")]["image_filename"], "MAFIA_Disc_01.cue")
        self.assertEqual(rs[("MAFIA", "1")]["title"], "MAFIA", "the disc takes the title of the game it joins")
        self.assertEqual(rs[("MAFIA", "1")]["verification_status"], "PROTECTED")

    def test_refuses_to_overwrite_a_disc(self):
        with self.assertRaises(libmove.MoveError):
            libmove.move_disc(self.lib, "Mafia_Cd_1", 1, "MAFIA", 2)
        self.assertTrue(os.path.isdir(self._orig("Mafia_Cd_1", "Disc_01")), "nothing moved")
        self.assertTrue(os.path.isdir(self._orig("MAFIA", "Disc_02")))

    def test_refuses_an_unknown_disc(self):
        with self.assertRaises(libmove.MoveError):
            libmove.move_disc(self.lib, "Mafia_Cd_1", 4, "MAFIA", 4)

    def test_refuses_bad_names(self):
        for bad in ("", "..", "a/b", "a\\b", ".hidden", "C:"):
            with self.assertRaises(libmove.MoveError):
                libmove.move_disc(self.lib, "Mafia_Cd_1", 1, bad, 1)

    def test_other_copies_move_too(self):
        f = os.path.join(self.lib, "files", "Mafia_Cd_1", "Disc_01")
        os.makedirs(os.path.join(f, "MafiaGame"))
        open(os.path.join(f, "MafiaGame", "Mafia_Cd_1_Disc_01.txt"), "w").write("a file from the disc")
        libmove.move_disc(self.lib, "Mafia_Cd_1", 1, "MAFIA", 1)
        moved = os.path.join(self.lib, "files", "MAFIA", "Disc_01", "MafiaGame", "Mafia_Cd_1_Disc_01.txt")
        self.assertTrue(os.path.isfile(moved), "files copied off the disc are never renamed or changed")
        self.assertEqual(open(moved).read(), "a file from the disc")

    def test_read_log_is_history_and_unchanged(self):
        libmove.move_disc(self.lib, "Mafia_Cd_1", 1, "MAFIA", 1)
        self.assertEqual(open(self._orig("MAFIA", "Disc_01", "read_log.jsonl")).read(), '{"event": "probe"}\n')

    # ------------------------------------------------------------------ renaming a whole game
    def test_rename_game_changes_case(self):
        """MAFIA -> Mafia: on Windows those are the same folder, so the rename goes through a temporary name."""
        libmove.rename_game(self.lib, "MAFIA", "Mafia", "Mafia")
        self.assertIn("Mafia", os.listdir(os.path.join(self.lib, "original")))
        self.assertNotIn("MAFIA", os.listdir(os.path.join(self.lib, "original")))
        self.assertTrue(os.path.isfile(self._orig("Mafia", "Disc_02", "Mafia_Disc_02.iso")))
        st = json.load(open(self._orig("Mafia", ".package_state.json")))
        self.assertEqual(st["title"], "Mafia")
        rs = [r for r in self._rows() if r["software_package"] == "Mafia"]
        self.assertEqual([(r["disc_number"], r["title"]) for r in rs], [("2", "Mafia")])

    def test_combine_both_mafia_discs(self):
        libmove.rename_game(self.lib, "MAFIA", "Mafia", "Mafia")
        libmove.move_disc(self.lib, "Mafia_Cd_1", 1, "Mafia", 1)
        self.assertEqual(sorted(os.listdir(self._orig("Mafia"))),
                         [".package_state.json", "Disc_01", "Disc_02", "SOFTWARE_METADATA.md"])
        self.assertEqual(sorted((r["software_package"], r["disc_number"], r["title"]) for r in self._rows()),
                         [("Mafia", "1", "Mafia"), ("Mafia", "2", "Mafia")])
        self.assertEqual(sorted(os.listdir(os.path.join(self.lib, "original"))), ["Mafia"])

    def test_cover_follows_the_game(self):
        libmove.rename_game(self.lib, "Mafia_Cd_1", "Mafia_PC", "Mafia")
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "artwork", "games", "Mafia_PC", "cover.jpg")))

    def test_cover_follows_the_last_disc(self):
        libmove.rename_game(self.lib, "MAFIA", "Mafia", "Mafia")
        libmove.move_disc(self.lib, "Mafia_Cd_1", 1, "Mafia", 1)
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "artwork", "games", "Mafia", "cover.jpg")))
        self.assertFalse(os.path.exists(os.path.join(self.lib, "artwork", "games", "Mafia_Cd_1")))

    def test_rename_into_an_existing_game_is_refused(self):
        with self.assertRaises(libmove.MoveError):
            libmove.rename_game(self.lib, "Mafia_Cd_1", "MAFIA", "Mafia")

    def test_rename_works_where_rename_never_overwrites(self):
        """Windows' rename refuses an existing target (Linux overwrites): the game's summary files must still
        end up in the renamed game, its status kept, and no temporary folder left behind."""
        st = json.load(open(self._orig("Mafia_Cd_1", ".package_state.json")))
        st.update(status="COMPLETE", expected=1)
        json.dump(st, open(self._orig("Mafia_Cd_1", ".package_state.json"), "w"))
        real = os.rename

        def windows_rename(a, b):
            if os.path.exists(b):
                raise FileExistsError(183, "Cannot create a file when that file already exists", b)
            real(a, b)
        from unittest.mock import patch
        with patch.object(libmove.os, "rename", windows_rename):
            libmove.rename_game(self.lib, "Mafia_Cd_1", "Alien_Test", "Alien Test")
        self.assertEqual(sorted(os.listdir(os.path.join(self.lib, "original"))), ["Alien_Test", "MAFIA"])
        st = json.load(open(self._orig("Alien_Test", ".package_state.json")))
        self.assertEqual((st["title"], st["status"], st["expected"]), ("Alien Test", "COMPLETE", 1))

    def test_title_only_change(self):
        libmove.rename_game(self.lib, "MAFIA", "MAFIA", "Mafia")
        self.assertEqual([r["title"] for r in self._rows() if r["software_package"] == "MAFIA"], ["Mafia"])
        self.assertEqual(json.load(open(self._orig("MAFIA", ".package_state.json")))["title"], "Mafia")


class MoveCommandTests(_Library):
    """The app's 'move' command: same moves, then the game summaries and the library report are rebuilt."""
    def _run(self, **kw):
        import argparse
        from unittest.mock import patch
        import cdarchive
        a = argparse.Namespace(**{"disc": None, "to_disc": None, "title": "", **kw})
        lib = self.lib
        with patch.multiple(cdarchive, LIB=lib, ROOT=os.path.join(lib, "original"), INV=os.path.join(lib, "INVENTORY.csv"),
                            KNOWN_FILE=os.path.join(lib, "known_discs.json"),
                            SESSION=os.path.join(lib, "SESSION_LOG.md"), REPORT=os.path.join(lib, "ARCHIVAL_REPORT.md"),
                            APPLOG_DIR=os.path.join(lib, "logs"), cmd_report=lambda a: None):   # report needs C:\
            cdarchive.cmd_move(a)

    def test_command_combines_the_discs_and_rebuilds_the_summary(self):
        self._run(package="MAFIA", to="Mafia", title="Mafia")
        self._run(package="Mafia_Cd_1", disc=1, to="Mafia", to_disc=1)
        md = open(self._orig("Mafia", "SOFTWARE_METADATA.md"), encoding="utf-8").read()
        self.assertIn("# Mafia", md)
        self.assertIn("Mafia_Disc_01.cue", md)
        self.assertIn("Mafia_Disc_02.cue", md)
        from unittest.mock import patch
        with patch.object(cdarchive, "KNOWN_FILE", os.path.join(self.lib, "known_discs.json")):
            self.assertEqual(cdarchive.known_disc("MAFIA_CD_1", ""), ("Mafia", "Mafia"))
            self.assertEqual(cdarchive.known_disc("Mafia_cd_2", ""), ("Mafia", "Mafia"))

    def test_command_refusal_exits_with_a_message(self):
        with self.assertRaises(SystemExit) as e:
            self._run(package="Mafia_Cd_1", disc=1, to="MAFIA", to_disc=2)
        self.assertEqual(e.exception.code, 4)


class SideFolderTests(_Library):
    """A game's installed copy (play), its patches and a disc's FLAC music follow a rename or a disc move."""

    def _side(self, *parts, name="x.txt"):
        d = os.path.join(self.lib, *parts)
        os.makedirs(d, exist_ok=True)
        open(os.path.join(d, name), "w").write("keep")

    def test_rename_moves_play_patches_and_music(self):
        self._side("play", "MAFIA", "wine", "drive_c")
        self._side("patches", "MAFIA", "files", name="mafia_patch.exe")
        self._side("music", "MAFIA", "Disc_02", name="02 - Track 02.flac")
        libmove.rename_game(self.lib, "MAFIA", "Mafia", "Mafia")
        self.assertTrue(os.path.exists(os.path.join(self.lib, "play", "Mafia", "wine", "drive_c", "x.txt")))
        self.assertTrue(os.path.exists(os.path.join(self.lib, "patches", "Mafia", "files", "mafia_patch.exe")))
        self.assertTrue(os.path.exists(os.path.join(self.lib, "music", "Mafia", "Disc_02", "02 - Track 02.flac")))
        self.assertEqual(sorted(os.listdir(os.path.join(self.lib, "play"))), ["Mafia"])

    def test_move_disc_takes_its_music_only(self):
        self._side("music", "MAFIA", "Disc_02", name="02 - Track 02.flac")
        self._side("patches", "MAFIA", "files", name="p.exe")
        libmove.move_disc(self.lib, "MAFIA", 2, "Mafia_Cd_1", 2)
        self.assertTrue(os.path.exists(os.path.join(self.lib, "music", "Mafia_Cd_1", "Disc_02", "02 - Track 02.flac")))
        self.assertFalse(os.path.exists(os.path.join(self.lib, "music", "MAFIA")))
        # patches belong to the game, not to one disc: they stay until the game itself is renamed
        self.assertTrue(os.path.exists(os.path.join(self.lib, "patches", "MAFIA", "files", "p.exe")))

    def test_a_locked_music_folder_never_leaves_a_disc_half_moved(self):
        from unittest import mock
        self._side("music", "MAFIA", "Disc_02", name="02 - Track 02.flac")
        real = libmove._rename

        def locked(a, b):
            if os.sep + "music" + os.sep in a:
                raise PermissionError("a player has the file open")
            return real(a, b)
        with mock.patch.object(libmove, "_rename", locked):
            libmove.move_disc(self.lib, "MAFIA", 2, "Mafia_Cd_1", 2)
        rows = {(r["software_package"], r["disc_number"]) for r in self._rows()}
        self.assertIn(("Mafia_Cd_1", "2"), rows)         # the disc and its inventory row moved together
        self.assertTrue(os.path.isdir(os.path.join(self.lib, "original", "Mafia_Cd_1", "Disc_02")))
        self.assertTrue(os.path.exists(os.path.join(self.lib, "music", "MAFIA", "Disc_02", "02 - Track 02.flac")))

    def test_side_folders_stay_when_the_game_itself_cannot_be_renamed(self):
        self._side("play", "MAFIA", name="play.json")
        real = os.rename

        def locked(a, b):
            if os.sep + "original" + os.sep + "MAFIA" in a:
                raise PermissionError("the image is mounted")
            return real(a, b)
        from unittest import mock
        with mock.patch.object(libmove.os, "rename", locked):
            with self.assertRaises(PermissionError):
                libmove.rename_game(self.lib, "MAFIA", "Mafia_Gold", "Mafia Gold")
        self.assertTrue(os.path.exists(os.path.join(self.lib, "play", "MAFIA", "play.json")))

    def test_existing_side_folder_of_the_target_is_never_overwritten(self):
        self._side("music", "MAFIA", "Disc_02", name="mine.flac")
        self._side("music", "Mafia_Cd_1", "Disc_02", name="theirs.flac")
        libmove.move_disc(self.lib, "MAFIA", 2, "Mafia_Cd_1", 3)
        self.assertTrue(os.path.exists(os.path.join(self.lib, "music", "Mafia_Cd_1", "Disc_03", "mine.flac")))
        self.assertTrue(os.path.exists(os.path.join(self.lib, "music", "Mafia_Cd_1", "Disc_02", "theirs.flac")))


if __name__ == "__main__":
    unittest.main()
