"""The vault from the app: the cdarchive.py vault command (what Copy to vault / Check the vault / Restore test
run, with progress for the screen and a RESULT line), and the app's checks before it starts one."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
import station_ui  # noqa: E402
import vault  # noqa: E402


def other_disk():
    """A folder on another file system than the temp folder (a real vault must be on another disk)."""
    for p in ("/dev/shm",):
        try:
            if os.path.isdir(p) and os.access(p, os.W_OK) and os.stat(p).st_dev != os.stat(tempfile.gettempdir()).st_dev:
                return p
        except OSError:
            pass
    return None


class Cli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()
        self.lib = Path(self.tmp.name) / "lib"
        (self.lib / "books" / "BattleTech").mkdir(parents=True)
        (self.lib / "books" / "BattleTech" / "tro.pdf").write_bytes(b"%PDF tro")
        (self.home / "config.json").write_text(json.dumps({"library_root": str(self.lib)}))

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        env = dict(os.environ, CDAS_HOME=str(self.home))
        r = subprocess.run([sys.executable, "-u", str(SRC / "cdarchive.py"), "vault", *args], capture_output=True,
                           text=True, env=env, cwd=str(SRC), timeout=120)
        res = [json.loads(l[7:]) for l in r.stdout.splitlines() if l.startswith("RESULT ")]
        return r.returncode, (res[-1] if res else None), r.stdout + r.stderr

    def test_the_library_disk_is_refused_with_a_plain_answer(self):
        drive = Path(self.tmp.name) / "same"
        drive.mkdir()
        code, res, out = self.run_cli("copy", "--to", str(drive))
        self.assertEqual(code, 2, out)
        self.assertIn("same disk", res["summary"])

    @unittest.skipUnless(other_disk(), "needs a second file system")
    def test_copy_check_and_restore_test_from_the_command_line(self):
        drive = tempfile.mkdtemp(dir=other_disk())
        try:
            code, res, out = self.run_cli("copy", "--to", drive)
            self.assertEqual(code, 0, out)
            self.assertTrue(res["ok"])
            self.assertIn("Safe to unplug", res["summary"])
            self.assertTrue(os.path.isfile(os.path.join(drive, "CDArchiveVault", "books", "BattleTech", "tro.pdf")))
            self.assertTrue(os.path.isfile(os.path.join(drive, "CDArchiveVault", "PROTECTION_REPORT.md")))
            self.assertEqual(self.run_cli("verify", "--to", drive)[0], 0)
            code, res, out = self.run_cli("restore", "--to", drive, "--count", "1")
            self.assertEqual(code, 0, out)
            self.assertIn("all identical", res["summary"])
            self.assertFalse((self.lib / ".vault-restore-test").exists())
        finally:
            import shutil
            shutil.rmtree(drive, ignore_errors=True)


class AppChecks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.lib = Path(self.tmp.name) / "lib"
        self.lib.mkdir()
        self.c = {}
        self.p = [mock.patch.object(station_ui, "library_root", lambda: str(self.lib)),
                  mock.patch.object(station_ui, "cfg", lambda: self.c),
                  mock.patch.object(station_ui, "save_cfg", lambda c: self.c.update(c)),
                  mock.patch.object(station_ui.JOB, "start", side_effect=lambda *a: (True, list(a))),
                  mock.patch.object(vault, "_listing", lambda: [])]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()
        self.tmp.cleanup()

    def test_copy_to_the_library_disk_is_refused_before_starting(self):
        d = Path(self.tmp.name) / "d"
        d.mkdir()
        ok, msg = station_ui.run_action({"action": "vault", "op": "copy", "drive": str(d)})
        self.assertFalse(ok)
        self.assertIn("off-site", msg)
        station_ui.JOB.start.assert_not_called()

    def test_a_missing_disk_or_no_vault_yet_says_what_to_do(self):
        ok, msg = station_ui.run_action({"action": "vault", "op": "copy", "drive": "/no/such/disk"})
        self.assertFalse(ok)
        self.assertIn("Pick the vault disk", msg)
        d = Path(self.tmp.name) / "d"
        d.mkdir()
        ok, msg = station_ui.run_action({"action": "vault", "op": "verify", "drive": str(d)})
        self.assertFalse(ok)
        self.assertIn("Copy to vault first", msg)

    def test_copy_starts_the_vault_job_and_remembers_the_folder(self):
        d = Path(self.tmp.name) / "nas"
        d.mkdir()
        with mock.patch.object(vault, "same_disk", lambda a, b: False):
            ok, args = station_ui.run_action({"action": "vault", "op": "copy", "drive": str(d)})
        self.assertTrue(ok)
        self.assertEqual(args, ["vault", ["vault", "copy", "--to", str(d)], {"title": "Vault", "drive": str(d)}])
        self.assertEqual(self.c["vault_drive"], str(d))
        self.assertEqual(self.c["vault_folders"], [str(d)])

    def test_add_a_nas_or_cloud_folder_by_typing_it(self):
        d = Path(self.tmp.name) / "Dropbox"
        d.mkdir()
        code, r = station_ui.vault_folder_op({"op": "add", "path": f'"{d}"'})
        self.assertEqual((code, r["path"]), (200, str(d)))
        code, r = station_ui.vault_folder_op({"op": "add", "path": "/no/such/share"})
        self.assertEqual(code, 409)
        self.assertIn("nas", r["message"])
        v = station_ui.vault_view()
        self.assertEqual([x["path"] for x in v["drives"]], [str(d)])
        self.assertEqual(v["drives"][0]["kind"], "folder")
        station_ui.vault_folder_op({"op": "forget", "path": str(d)})
        self.assertEqual(self.c["vault_folders"], [])


if __name__ == "__main__":
    unittest.main()
