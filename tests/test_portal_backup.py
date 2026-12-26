"""The staff portal's database (accounts, activation keys, activated PCs, releases, problem reports, audit) had
no backup (found 12-25). `server.py backup` makes a consistent copy with SQLite's online backup while the portal
keeps running, checks it (integrity_check and the same row counts), keeps the newest N and is readable only by
the portal account. A nightly timer runs it; restoring is copying one file back."""
import os
import sqlite3
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "portal"))
import server as portal  # noqa: E402


class Backup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name) / "data"
        self.out = Path(self.tmp.name) / "backups"
        self.S = portal.Store(str(self.data))
        self.S.invite("owner@example.com", True)

    def tearDown(self):
        self.S.db.close()
        self.tmp.cleanup()

    def test_backup_is_a_checked_private_copy_that_opens_on_its_own(self):
        r = portal.backup(str(self.data), str(self.out), keep=14)
        p = Path(r["path"])
        self.assertTrue(p.is_file())
        if os.name == "posix":                    # the portal runs on Linux; Windows has no owner-only mode bits
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
        db = sqlite3.connect(p)
        self.assertEqual(db.execute("pragma integrity_check").fetchone()[0], "ok")
        self.assertEqual(db.execute("select count(*) from invites").fetchone()[0], 1)
        db.close()
        self.assertEqual(r["rows"]["invites"], 1)
        self.assertTrue(Path(str(p) + ".sha256").read_text().startswith(r["sha256"]))

    def test_rows_written_while_running_are_in_the_copy(self):
        self.S.invite("second@example.com", False)               # still in the WAL, not the main file
        r = portal.backup(str(self.data), str(self.out))
        self.assertEqual(r["rows"]["invites"], 2)

    def test_keeps_only_the_newest(self):
        for i in range(5):
            portal.backup(str(self.data), str(self.out), keep=3, stamp=f"2026122{i}-0400")
        names = sorted(x.name for x in self.out.glob("portal-*.db"))
        self.assertEqual(names, ["portal-20261222-0400.db", "portal-20261223-0400.db", "portal-20261224-0400.db"])
        self.assertEqual(len(list(self.out.glob("*.sha256"))), 3)

    def test_connections_close_and_partial_backup_is_removed_on_validation_error(self):
        real_connect = sqlite3.connect
        opened = []

        class ConnectionProxy:
            def __init__(self, raw, fail_validation=False):
                self.raw = raw
                self.fail_validation = fail_validation
                self.closed = False
                opened.append(self)

            def __getattr__(self, name):
                return getattr(self.raw, name)

            def backup(self, target):
                return self.raw.backup(target.raw)

            def execute(self, sql, *args):
                if self.fail_validation and sql.lower().startswith("pragma integrity_check"):
                    raise sqlite3.DatabaseError("injected validation failure")
                return self.raw.execute(sql, *args)

            def __enter__(self):
                self.raw.__enter__()
                return self

            def __exit__(self, *args):
                return self.raw.__exit__(*args)

            def close(self):
                self.closed = True
                return self.raw.close()

        def connect(path, *args, **kwargs):
            return ConnectionProxy(real_connect(path, *args, **kwargs), fail_validation=len(opened) == 1)

        from unittest.mock import patch
        with patch("portal.sqlite3.connect", side_effect=connect):
            with self.assertRaisesRegex(sqlite3.DatabaseError, "injected validation failure"):
                portal.backup(str(self.data), str(self.out))

        self.assertEqual(len(opened), 2)
        self.assertTrue(all(connection.closed for connection in opened))
        self.assertFalse((self.out / "portal-").exists())
        self.assertEqual(list(self.out.glob("*.part")), [])

    def test_cli(self):
        portal.main(["backup", "--data", str(self.data), "--to", str(self.out)])
        self.assertEqual(len(list(self.out.glob("portal-*.db"))), 1)


if __name__ == "__main__":
    unittest.main()
