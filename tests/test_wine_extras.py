"""Wine extras for old games, per game and switchable: cnc-ddraw (MIT) replaces DirectDraw for 1995-2005 2D
games that show black, flickering or tiny screens, and DXVK (zlib) runs Direct3D 8-11 on Vulkan. Both are
pinned releases, checked by SHA-256, unpacked without leaving their folder, and fully undone when switched off
(the game's own files and Wine's own DLLs come back)."""
import hashlib
import io
import json
import os
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import wineextras  # noqa: E402
import winerun  # noqa: E402


def make_zip(files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, data in files.items():
            z.writestr(n, data)
    return b.getvalue()


def make_tgz(files):
    b = io.BytesIO()
    with tarfile.open(fileobj=b, mode="w:gz") as t:
        for n, data in files.items():
            ti = tarfile.TarInfo(n)
            ti.size = len(data)
            t.addfile(ti, io.BytesIO(data))
    return b.getvalue()


CNC = make_zip({"ddraw.dll": b"CNC-DDRAW", "ddraw.ini": b"[ddraw]\n", "cnc-ddraw config.exe": b"cfg",
                "Shaders/readme.txt": b"s"})
DXVK = make_tgz({f"dxvk-3.2.1/{arch}/{d}.dll": f"{arch}-{d}".encode()
                 for arch in ("x32", "x64") for d in wineextras.DXVK_DLLS})


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        self.pfx = os.path.join(self.root, "wine")
        self.cache = os.path.join(self.root, "cache")
        self.sys32 = os.path.join(self.pfx, "drive_c", "windows", "system32")
        os.makedirs(self.sys32)
        for d in wineextras.DXVK_DLLS:
            Path(self.sys32, d + ".dll").write_bytes(b"wine-builtin-" + d.encode())
        self.game = os.path.join(self.pfx, "drive_c", "Games", "Test")
        os.makedirs(self.game)
        self.fetched = []

    def get(self, data):
        def g(url, timeout=0):
            self.fetched.append(url)
            return data
        return g

    def spec(self, key, data):
        s = dict(wineextras.EXTRAS[key])
        s["sha256"] = hashlib.sha256(data).hexdigest()
        return s


class PinnedReleaseTests(unittest.TestCase):
    def test_releases_are_pinned_with_their_checksums(self):
        c, d = wineextras.EXTRAS["cncddraw"], wineextras.EXTRAS["dxvk"]
        self.assertEqual(c["version"], "7.1.0.0")
        self.assertEqual(c["sha256"], "0b13ab89a64c9918189b1dadd449ef6ed3cb3b7b19cabd96d8adbd95505bb908")
        self.assertTrue(c["url"].startswith("https://github.com/FunkyFr3sh/cnc-ddraw/releases/download/v7.1.0.0/"))
        self.assertEqual(d["version"], "3.2.1")
        self.assertEqual(d["sha256"], "18798917339c189a6b310f7f72a52fb85bbffc3b2c947b7934b5d271e522405c")
        self.assertTrue(d["url"].startswith("https://github.com/doitsujin/dxvk/releases/download/v3.2.1/"))


class FetchTests(Fixture):
    def test_a_download_with_the_wrong_checksum_is_refused(self):
        s = dict(wineextras.EXTRAS["cncddraw"], sha256="0" * 64)
        with self.assertRaises(RuntimeError):
            wineextras.fetch("cncddraw", self.cache, self.get(CNC), spec=s)
        self.assertFalse(os.path.exists(os.path.join(self.cache, "cncddraw-7.1.0.0")))

    def test_downloaded_once_then_reused(self):
        s = self.spec("cncddraw", CNC)
        a = wineextras.fetch("cncddraw", self.cache, self.get(CNC), spec=s)
        b = wineextras.fetch("cncddraw", self.cache, self.get(CNC), spec=s)
        self.assertEqual(a, b)
        self.assertEqual(len(self.fetched), 1)
        self.assertEqual(Path(a, "ddraw.dll").read_bytes(), b"CNC-DDRAW")

    def test_nothing_is_unpacked_outside_its_folder(self):
        bad = make_zip({"../evil.dll": b"x", "ddraw.dll": b"ok"})
        s = self.spec("cncddraw", bad)
        out = wineextras.fetch("cncddraw", self.cache, self.get(bad), spec=s)
        self.assertFalse(os.path.exists(os.path.join(self.cache, "evil.dll")))
        self.assertTrue(os.path.exists(os.path.join(out, "ddraw.dll")))


class CncDdrawTests(Fixture):
    def test_switching_on_puts_it_beside_the_game_and_keeps_the_games_own_copy(self):
        Path(self.game, "ddraw.dll").write_bytes(b"GAMES-OWN")
        wineextras.enable("cncddraw", self.pfx, self.game, self.cache, self.get(CNC), spec=self.spec("cncddraw", CNC))
        self.assertEqual(Path(self.game, "ddraw.dll").read_bytes(), b"CNC-DDRAW")
        self.assertTrue(Path(self.game, "ddraw.ini").exists())
        self.assertIn("ddraw=n,b", wineextras.overrides(self.pfx))
        self.assertEqual(wineextras.enabled(self.pfx), {"cncddraw"})
        self.assertIn("ddraw=n,b", winerun.wine_env(self.pfx, base={})["WINEDLLOVERRIDES"])

    def test_switching_off_brings_everything_back(self):
        Path(self.game, "ddraw.dll").write_bytes(b"GAMES-OWN")
        wineextras.enable("cncddraw", self.pfx, self.game, self.cache, self.get(CNC), spec=self.spec("cncddraw", CNC))
        wineextras.disable("cncddraw", self.pfx)
        self.assertEqual(Path(self.game, "ddraw.dll").read_bytes(), b"GAMES-OWN")
        self.assertFalse(Path(self.game, "ddraw.ini").exists())
        self.assertNotIn("ddraw", wineextras.overrides(self.pfx))
        self.assertEqual(wineextras.enabled(self.pfx), set())
        self.assertEqual(winerun.wine_env(self.pfx, base={})["WINEDLLOVERRIDES"], winerun.OVERRIDES)

    def test_needs_the_games_folder(self):
        with self.assertRaises(RuntimeError):
            wineextras.enable("cncddraw", self.pfx, None, self.cache, self.get(CNC), spec=self.spec("cncddraw", CNC))

    def test_switching_on_twice_keeps_the_first_backup(self):
        Path(self.game, "ddraw.dll").write_bytes(b"GAMES-OWN")
        s = self.spec("cncddraw", CNC)
        wineextras.enable("cncddraw", self.pfx, self.game, self.cache, self.get(CNC), spec=s)
        wineextras.enable("cncddraw", self.pfx, self.game, self.cache, self.get(CNC), spec=s)
        wineextras.disable("cncddraw", self.pfx)
        self.assertEqual(Path(self.game, "ddraw.dll").read_bytes(), b"GAMES-OWN")


class DxvkTests(Fixture):
    def test_64_bit_prefix_gets_both_halves(self):
        wow = os.path.join(self.pfx, "drive_c", "windows", "syswow64")
        os.makedirs(wow)
        for d in wineextras.DXVK_DLLS:
            Path(wow, d + ".dll").write_bytes(b"wine32-" + d.encode())
        wineextras.enable("dxvk", self.pfx, None, self.cache, self.get(DXVK), spec=self.spec("dxvk", DXVK))
        self.assertEqual(Path(self.sys32, "d3d9.dll").read_bytes(), b"x64-d3d9")
        self.assertEqual(Path(wow, "d3d9.dll").read_bytes(), b"x32-d3d9")
        ov = wineextras.overrides(self.pfx)
        for d in wineextras.DXVK_DLLS:
            self.assertIn(d, ov)
        wineextras.disable("dxvk", self.pfx)
        self.assertEqual(Path(self.sys32, "d3d11.dll").read_bytes(), b"wine-builtin-d3d11")
        self.assertEqual(Path(wow, "d3d11.dll").read_bytes(), b"wine32-d3d11")

    def test_32_bit_prefix_gets_the_32_bit_half(self):
        wineextras.enable("dxvk", self.pfx, None, self.cache, self.get(DXVK), spec=self.spec("dxvk", DXVK))
        self.assertEqual(Path(self.sys32, "dxgi.dll").read_bytes(), b"x32-dxgi")

    def test_both_extras_together_and_one_switched_off(self):
        wineextras.enable("dxvk", self.pfx, None, self.cache, self.get(DXVK), spec=self.spec("dxvk", DXVK))
        wineextras.enable("cncddraw", self.pfx, self.game, self.cache, self.get(CNC), spec=self.spec("cncddraw", CNC))
        wineextras.disable("dxvk", self.pfx)
        self.assertEqual(wineextras.enabled(self.pfx), {"cncddraw"})
        self.assertEqual(wineextras.overrides(self.pfx), "ddraw=n,b")

    def test_vulkan_is_looked_for(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertFalse(wineextras.vulkan_ready(roots=(d,)))
            Path(d, "libvulkan.so.1").write_bytes(b"")
            self.assertTrue(wineextras.vulkan_ready(roots=(d,)))


class BrokenStateFileTests(Fixture):
    def test_a_damaged_state_file_counts_as_nothing_switched_on(self):
        Path(self.pfx, ".cdas-extras.json").write_text("{not json")
        self.assertEqual(wineextras.enabled(self.pfx), set())
        self.assertEqual(wineextras.overrides(self.pfx), "")

    def test_state_is_json(self):
        wineextras.enable("cncddraw", self.pfx, self.game, self.cache, self.get(CNC), spec=self.spec("cncddraw", CNC))
        self.assertIn("cncddraw", json.loads(Path(self.pfx, ".cdas-extras.json").read_text()))


if __name__ == "__main__":
    unittest.main()
