"""Off-site vault (owner, 12-25: "valid off-site backup ... near exact", on a disk taken off-site): the library
is copied to another drive with every file's SHA-256 checked after writing, kept in a checksum list the vault
carries itself (SHA256SUMS.txt, readable without the app), re-checked later, restore-tested, and never made
worse by a damaged library copy."""
import hashlib
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import vault  # noqa: E402


def sha(b):
    return hashlib.sha256(b).hexdigest()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.lib = Path(self.tmp.name) / "lib"
        self.drive = Path(self.tmp.name) / "usbdisk"
        self.drive.mkdir()
        self.put("original/Mafia/Disc_01/Mafia.bin", b"B" * 5000)
        self.put("original/Mafia/Disc_01/Mafia.cue", b"FILE Mafia.bin BINARY")
        img = self.lib / "original/Mafia/Disc_01"
        (img / "Mafia_Disc_01.hashes.txt").write_text(
            "# name | size | crc32 | md5 | sha1 | sha256\n"
            f"Mafia.bin | 5000 | 0 | 0 | 0 | {sha(b'B' * 5000)}\n"
            f"Mafia.cue | 21 | 0 | 0 | 0 | {sha(b'FILE Mafia.bin BINARY')}\n")
        self.put("books/BattleTech/TRO 3025/book.pdf", b"%PDF-1.4 x")
        self.put("audio/2Pac/All Eyez on Me/01 - Ambitionz.mp3", b"ID3" + b"m" * 300)
        self.put("downloads/half.iso.part", b"partial")            # in-progress downloads are not archived
        self.put(".progress", b"{}")
        self.put("INVENTORY.csv", b"title,disc\n")

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, rel, data):
        p = self.lib / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def root(self):
        return self.drive / vault.VAULT_DIR


class CopyTests(Base):
    def test_copies_the_library_and_proves_every_file(self):
        r = vault.copy(str(self.lib), str(self.drive), same_ok=True)
        self.assertEqual(r["errors"], [])
        self.assertEqual(r["copied"], 6)
        v = self.root()
        self.assertEqual((v / "original/Mafia/Disc_01/Mafia.bin").read_bytes(), b"B" * 5000)
        self.assertTrue((v / "audio/2Pac/All Eyez on Me/01 - Ambitionz.mp3").is_file())
        self.assertFalse((v / "downloads").exists())
        self.assertFalse((v / ".progress").exists())
        sums = (v / "SHA256SUMS.txt").read_text()
        self.assertIn(f"{sha(b'B' * 5000)}  original/Mafia/Disc_01/Mafia.bin", sums)
        self.assertTrue((v / "README.txt").is_file())
        idx = json.loads((v / vault.INDEX).read_text())
        self.assertEqual(idx["files"]["books/BattleTech/TRO 3025/book.pdf"]["sha256"], sha(b"%PDF-1.4 x"))

    def test_second_copy_only_copies_what_changed(self):
        vault.copy(str(self.lib), str(self.drive), same_ok=True)
        self.put("books/New/b.pdf", b"new book")
        r = vault.copy(str(self.lib), str(self.drive), same_ok=True)
        self.assertEqual((r["copied"], r["unchanged"]), (1, 6))

    def test_a_damaged_library_image_never_replaces_the_good_vault_copy(self):
        vault.copy(str(self.lib), str(self.drive), same_ok=True)
        p = self.lib / "original/Mafia/Disc_01/Mafia.bin"
        p.write_bytes(b"X" + b"B" * 4999)                     # bit rot in the library, same size
        os.utime(p, (time.time() + 5, time.time() + 5))
        r = vault.copy(str(self.lib), str(self.drive), same_ok=True)
        self.assertEqual((self.root() / "original/Mafia/Disc_01/Mafia.bin").read_bytes(), b"B" * 5000)
        self.assertTrue(any("Mafia.bin" in e and "damaged" in e for e in r["errors"]))

    def test_an_edited_file_keeps_its_older_version(self):
        vault.copy(str(self.lib), str(self.drive), same_ok=True)
        p = self.lib / "INVENTORY.csv"
        p.write_bytes(b"title,disc\nMafia,1\n")
        os.utime(p, (time.time() + 5, time.time() + 5))
        vault.copy(str(self.lib), str(self.drive), same_ok=True)
        self.assertEqual((self.root() / "INVENTORY.csv").read_bytes(), b"title,disc\nMafia,1\n")
        old = list((self.root() / vault.OLDER).rglob("INVENTORY.csv"))
        self.assertEqual([o.read_bytes() for o in old], [b"title,disc\n"])

    def test_files_gone_from_the_library_stay_in_the_vault(self):
        vault.copy(str(self.lib), str(self.drive), same_ok=True)
        (self.lib / "books/BattleTech/TRO 3025/book.pdf").unlink()
        r = vault.copy(str(self.lib), str(self.drive), same_ok=True)
        self.assertTrue((self.root() / "books/BattleTech/TRO 3025/book.pdf").is_file())
        self.assertEqual(r["only_in_vault"], ["books/BattleTech/TRO 3025/book.pdf"])

    def test_not_enough_space_is_said_before_copying(self):
        with self.assertRaises(vault.VaultError) as e:
            vault.copy(str(self.lib), str(self.drive), same_ok=True, free=lambda p: 1000)
        self.assertIn("more space", str(e.exception))
        self.assertFalse(self.root().exists() and any(self.root().rglob("*.bin")))

    def test_refuses_the_library_disk_itself_because_that_is_not_off_site(self):
        with self.assertRaises(vault.VaultError) as e:
            vault.copy(str(self.lib), str(self.drive))          # the temp folders share one disk
        self.assertIn("same disk", str(e.exception))
        self.assertFalse(self.root().exists())

    def test_refuses_a_vault_inside_the_library(self):
        with self.assertRaises(vault.VaultError):
            vault.copy(str(self.lib), str(self.lib / "books"))

    def test_stopping_keeps_what_was_copied_and_resumes(self):
        n = []
        r = vault.copy(str(self.lib), str(self.drive), same_ok=True, stop=lambda: len(n) >= 2,
                       progress=lambda d: n.append(d) if d.get("file") else None)
        self.assertTrue(r["stopped"])
        r2 = vault.copy(str(self.lib), str(self.drive), same_ok=True)
        self.assertEqual(r2["copied"] + r2["unchanged"], 6)
        self.assertFalse(list(self.root().rglob("*.vaultpart")))


class DriveTests(Base):
    def test_drives_lists_size_free_space_the_library_disk_and_a_vault_found_there(self):
        vault.copy(str(self.lib), str(self.drive), same_ok=True)
        d = vault.drives(str(self.lib), listing=[{"path": str(self.drive), "label": "OFFSITE", "kind": "removable"}])
        self.assertEqual(len(d), 1)
        self.assertTrue(d[0]["library_disk"])
        self.assertTrue(d[0]["vault"]["exists"])
        self.assertGreater(d[0]["total"], 0)

    def test_linux_lists_mounted_external_disks_but_not_cds(self):
        m = Path(self.tmp.name) / "mounts"
        m.write_text("/dev/sda2 / ext4 rw 0 0\n/dev/sdb1 /run/media/shawn/My\\040Passport exfat rw 0 0\n"
                     "/dev/sr0 /run/media/shawn/MAFIA iso9660 ro 0 0\n")
        self.assertEqual([x["path"] for x in vault._linux_drives(str(m))], ["/run/media/shawn/My Passport"])

    def test_library_size_skips_downloads(self):
        self.assertEqual(vault.library_size(str(self.lib))["files"], 6)


class CheckTests(Base):
    def test_verify_finds_a_changed_or_missing_vault_file(self):
        vault.copy(str(self.lib), str(self.drive), same_ok=True)
        self.assertEqual(vault.verify(str(self.drive))["bad"], [])
        (self.root() / "original/Mafia/Disc_01/Mafia.cue").write_bytes(b"FILE Mafia.bin BINARX")
        (self.root() / "INVENTORY.csv").unlink()
        r = vault.verify(str(self.drive))
        self.assertEqual(r["bad"], ["original/Mafia/Disc_01/Mafia.cue"])
        self.assertEqual(r["missing"], ["INVENTORY.csv"])
        self.assertIsNotNone(vault.status(str(self.drive))["last_verify"])

    def test_copy_detects_same_size_vault_corruption_without_a_separate_verify(self):
        vault.copy(str(self.lib), str(self.drive), same_ok=True)
        dest = self.root() / "original/Mafia/Disc_01/Mafia.cue"
        original = dest.read_bytes()
        dest.write_bytes(b"X" + original[1:])  # preserve size and do not mark the index bad first

        result = vault.copy(str(self.lib), str(self.drive), same_ok=True)

        self.assertEqual(dest.read_bytes(), original)
        self.assertEqual(result["copied"], 1)
        self.assertEqual(vault.verify(str(self.drive))["bad"], [])

    def test_next_copy_mends_a_bad_vault_file_from_a_good_library_copy(self):
        vault.copy(str(self.lib), str(self.drive), same_ok=True)
        (self.root() / "original/Mafia/Disc_01/Mafia.cue").write_bytes(b"FILE Mafia.bin BINARX")
        vault.verify(str(self.drive))
        vault.copy(str(self.lib), str(self.drive), same_ok=True)
        self.assertEqual(vault.verify(str(self.drive))["bad"], [])

    def test_restore_test_never_overwrites_or_deletes_preexisting_work_files(self):
        vault.copy(str(self.lib), str(self.drive), same_ok=True)
        work = Path(self.tmp.name) / ".vault-restore-test"
        work.mkdir()
        rel = "INVENTORY.csv"
        collision = work / ("restore_" + hashlib.sha1(rel.encode()).hexdigest()[:10])
        collision.write_bytes(b"owner's unrelated file")

        result = vault.restore_test(str(self.drive), str(work), count=1, pick=lambda _rels, _count: [rel])

        self.assertEqual((result["tested"], result["failed"]), (1, []))
        self.assertEqual(collision.read_bytes(), b"owner's unrelated file")
        self.assertTrue(work.is_dir())

    def test_restore_test_reads_files_back_and_cleans_up(self):
        vault.copy(str(self.lib), str(self.drive), same_ok=True)
        work = Path(self.tmp.name) / "restore"
        r = vault.restore_test(str(self.drive), str(work), count=3)
        self.assertEqual((r["tested"], r["failed"]), (3, []))
        self.assertFalse(work.exists() and any(work.iterdir()))
        self.assertIsNotNone(vault.status(str(self.drive))["last_restore"])

    def test_status_of_an_empty_drive_and_a_due_check(self):
        self.assertFalse(vault.status(str(self.drive))["exists"])
        vault.copy(str(self.lib), str(self.drive), same_ok=True)
        s = vault.status(str(self.drive))
        self.assertTrue(s["exists"])
        self.assertEqual(s["files"], 6)
        self.assertTrue(s["verify_due"])                       # never verified apart from the copy itself
        vault.verify(str(self.drive))
        self.assertFalse(vault.status(str(self.drive))["verify_due"])
        self.assertTrue(vault.status(str(self.drive), now=time.time() + 31 * 86400)["verify_due"])


if __name__ == "__main__":
    unittest.main()
