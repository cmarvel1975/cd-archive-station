"""Copy-protection scan with BinaryObjectScanner's ProtectionScan: staging, output parsing, download choice."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import isowrite  # noqa: E402
import protscan  # noqa: E402
import tools  # noqa: E402


def make_iso(tmp, files):
    src = os.path.join(tmp, "src")
    for rel, data in files.items():
        p = os.path.join(src, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "wb").write(data)
    out = os.path.join(tmp, "disc.iso")
    isowrite.build(src, out, volume_id="TEST")
    return out


class ParseTests(unittest.TestCase):
    def test_lines_progress_and_none(self):
        root = os.path.join(tempfile.gettempdir(), "cdas-x", "disc")
        out = "\n".join([
            "0.00%: " + root + " - ",
            "--> 50.00%: " + os.path.join(root, "GAME.EXE") + " - SafeDisc 2.70.030",
            os.path.join(root, "GAME.EXE") + ": SafeDisc 2.70.030",
            os.path.join(root, "SETUP", "SETUP.EXE") + ": InstallShield, SafeDisc",
            os.path.join(root, "DATA") + ": ",
            "No protections found for " + root,
        ])
        files = protscan.parse(out, root)
        self.assertEqual(files, {"GAME.EXE": ["SafeDisc 2.70.030"],
                                 os.path.join("SETUP", "SETUP.EXE").replace("/", "\\"): ["InstallShield", "SafeDisc"]})
        prot, other = protscan.summarize(files)
        self.assertEqual(prot, ["SafeDisc", "SafeDisc 2.70.030"])
        self.assertEqual(other, ["InstallShield"])

    def test_nothing_found(self):
        self.assertEqual(protscan.parse("No protections found for C:\\x\n", "C:\\x"), {})
        self.assertEqual(protscan.summarize({}), ([], []))


class ScanTests(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.t.cleanup()

    def test_stages_tree_and_runs_in_own_folder(self):
        big = b"\0" * (protscan.STAGE_MAX + 4096)
        iso = make_iso(self.t.name, {"GAME.EXE": b"MZ" + b"\0" * 100, "MOVIES/INTRO.AVI": big,
                                     "00000001.TMP": b"x" * 10})
        seen = {}

        def run(cmd, cwd, **kw):
            tree = cmd[1]
            seen["cwd"] = cwd
            seen["files"] = sorted(os.path.relpath(os.path.join(d, f), tree).replace(os.sep, "/")
                                   for d, _, fs in os.walk(tree) for f in fs)
            seen["avi"] = os.path.getsize(os.path.join(tree, "MOVIES", "INTRO.AVI"))
            seen["exe"] = open(os.path.join(tree, "GAME.EXE"), "rb").read(2)
            return subprocess.CompletedProcess(cmd, 0, os.path.join(tree, "GAME.EXE") + ": SafeDisc 2.70.030\n", "")

        res = protscan.scan(iso, "ProtectionScan.exe", run=run)
        self.assertTrue(res["scanned"])
        self.assertEqual(res["protections"], ["SafeDisc 2.70.030"])
        self.assertIn("SafeDisc 2.70.030", res["note"])
        self.assertEqual(seen["files"], ["00000001.TMP", "GAME.EXE", "MOVIES/INTRO.AVI"])
        self.assertEqual(seen["avi"], 0)                      # big data file: name only
        self.assertEqual(seen["exe"], b"MZ")                  # programs in full
        self.assertNotEqual(os.path.normpath(seen["cwd"]), os.path.normpath(os.getcwd()))
        self.assertFalse(os.path.exists(seen["cwd"]))         # temporary folder removed

    def test_no_iso_and_failures_never_raise(self):
        self.assertFalse(protscan.scan(None, "x")["scanned"])
        iso = make_iso(self.t.name, {"A.TXT": b"a"})

        def boom(cmd, **kw):
            raise OSError("cannot start")
        r = protscan.scan(iso, "x", run=boom)
        self.assertFalse(r["scanned"])
        self.assertIn("cannot start", r["note"])

        def slow(cmd, **kw):
            raise subprocess.TimeoutExpired(cmd, 1)
        self.assertIn("stopped", protscan.scan(iso, "x", run=slow)["note"])


class DownloadChoiceTests(unittest.TestCase):
    def test_newest_framework_release_for_this_runtime(self):
        assets = [{"name": "ProtectionScan_3.4.0_net9.0_win-x64_release.zip"},
                  {"name": "ProtectionScan_3.4.0_net11.0_win-x64_debug.zip"},
                  {"name": "ProtectionScan_3.4.0_net11.0_win-x64_release.zip"},
                  {"name": "ProtectionScan_3.4.0_net11.0_linux-x64_release.zip"},
                  {"name": "BinaryObjectScanner.3.4.0.nupkg"}]
        self.assertEqual(tools.pick_protectionscan_asset(assets, "win-x64")["name"],
                         "ProtectionScan_3.4.0_net11.0_win-x64_release.zip")
        self.assertEqual(tools.pick_protectionscan_asset(assets, "linux-x64")["name"],
                         "ProtectionScan_3.4.0_net11.0_linux-x64_release.zip")
        self.assertIsNone(tools.pick_protectionscan_asset(assets, "win-arm64"))

    def test_par2_windows_zip(self):
        assets = [{"name": "par2cmdline-turbo-1.3.0-linux-amd64.xz"},
                  {"name": "par2cmdline-turbo-1.3.0-win-arm64.zip"},
                  {"name": "par2cmdline-turbo-1.3.0-win-x64.zip"}]
        self.assertEqual(tools.pick_par2_asset(assets, "AMD64")["name"], "par2cmdline-turbo-1.3.0-win-x64.zip")
        self.assertEqual(tools.pick_par2_asset(assets, "ARM64")["name"], "par2cmdline-turbo-1.3.0-win-arm64.zip")


if __name__ == "__main__":
    unittest.main()
