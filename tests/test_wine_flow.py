"""Mount & Play on Linux, Windows games: 'Mount and run the installer' sets up the game's own Wine folder,
waits for setup, remembers the game's program and adds it to the app menu; Play starts that program."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ.setdefault("CDAS_HOME", tempfile.mkdtemp())
import hostos  # noqa: E402
import mountplay  # noqa: E402
import station_ui  # noqa: E402
import winerun  # noqa: E402

# Wine names its drives with folders called "c:" and "d:". Windows reads such a name as a drive, so these run on Linux.
WINE_DRIVES = "Wine's d: folder cannot be made on Windows"


class WineFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.lib = os.path.join(self.tmp.name, "lib")
        self.disc = os.path.join(self.tmp.name, "media")
        os.makedirs(self.disc)
        open(os.path.join(self.disc, "setup.exe"), "w").close()
        self.played = []
        station_ui.WINE = station_ui._WineJob()

        def init_prefix(pfx, version="winxp", **kw):
            os.makedirs(os.path.join(pfx, "drive_c", "windows"), exist_ok=True)
            open(os.path.join(pfx, "system.reg"), "w").close()
            self.version = version

        def run_install(job, pfx, program, cwd, on_done=None, pkg=None, log=None, **kw):
            self.install = (program, cwd)
            exe = os.path.join(pfx, "drive_c", "Games", "Alien", "ALIEN.EXE")
            os.makedirs(os.path.dirname(exe))
            open(exe, "wb").write(b"MZ" * 100)
            job.state = {"stage": "done", "message": on_done(), "pkg": pkg}

        self.p = [patch.object(hostos, "LINUX", True),
                  patch.object(station_ui, "library_root", lambda: self.lib),
                  patch.object(station_ui, "wine_status", lambda: {"wine": True, "win32": True}),
                  patch.object(mountplay, "mount", lambda img, music=False: self.disc),
                  patch.object(mountplay, "volume_of", lambda img: {"label": "ALIEN", "serial": "1234-ABCD"}),
                  patch.object(winerun, "init_prefix", init_prefix),
                  patch.object(winerun, "find_wine", lambda: "/usr/bin/wine"),
                  patch.object(winerun, "_reg", lambda *a, **k: None),
                  patch.object(winerun.Job, "run_install", run_install),
                  patch.object(winerun, "play", lambda pfx, run, **kw: self.played.append((pfx, run))),
                  patch.dict(os.environ, {"XDG_DATA_HOME": os.path.join(self.tmp.name, "share")})]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()
        self.tmp.cleanup()

    def info(self):
        return {"settings": mountplay.settings(self.lib, "Alien Legacy"), "installers": ["SETUP.EXE"]}

    @unittest.skipIf(os.name == "nt", WINE_DRIVES)
    def test_install_then_play(self):
        ok, msg = station_ui.wine_op("windows_setup", "Alien Legacy", "1", "/lib/G.iso", self.info(), {})
        self.assertTrue(ok, msg)
        for _ in range(100):
            if station_ui.WINE.state.get("stage") in ("done", "error"):
                break
            time.sleep(0.05)
        self.assertEqual(station_ui.WINE.state["stage"], "done", station_ui.WINE.state)
        self.assertEqual(self.install[0], "D:\\SETUP.EXE")
        cd = self.install[1]
        self.assertEqual(open(os.path.join(cd, ".windows-label")).read().strip(), "ALIEN")
        st = mountplay.settings(self.lib, "Alien Legacy")
        self.assertEqual(st["wine_play"], "C:\\Games\\Alien\\ALIEN.EXE")
        self.assertTrue(os.path.exists(winerun.launcher_path("Alien Legacy")))
        ok, msg = station_ui.wine_op("wine_play", "Alien Legacy", "1", "/lib/G.iso", self.info(), {})
        self.assertTrue(ok, msg)
        self.assertEqual(self.played[0][1], "C:\\Games\\Alien\\ALIEN.EXE")

    def test_windows_version_is_remembered(self):
        ok, _ = station_ui.wine_op("wine_version", "Alien Legacy", "1", "/lib/G.iso", self.info(), {"version": "win98"})
        self.assertTrue(ok)
        self.assertEqual(mountplay.settings(self.lib, "Alien Legacy")["winver"], "win98")
        ok, _ = station_ui.wine_op("wine_version", "Alien Legacy", "1", "/lib/G.iso", self.info(), {"version": "dos"})
        self.assertFalse(ok)

    def test_play_before_install_says_so(self):
        ok, msg = station_ui.wine_op("wine_play", "Alien Legacy", "1", "/lib/G.iso", self.info(), {})
        self.assertFalse(ok)
        self.assertIn("Install", msg)


    def wait_job(self):
        for _ in range(100):
            if station_ui.WINE.state.get("stage") in ("done", "error"):
                break
            time.sleep(0.05)
        return station_ui.WINE.state

    def installed(self):
        ok, msg = station_ui.wine_op("windows_setup", "Alien Legacy", "1", "/lib/G.iso", self.info(), {})
        self.assertTrue(ok, msg)
        self.assertEqual(self.wait_job()["stage"], "done")

    @unittest.skipIf(os.name == "nt", WINE_DRIVES)
    def test_cnc_ddraw_switch_goes_beside_the_game_and_comes_off_again(self):
        import wineextras
        self.installed()
        placed = []

        def enable(key, pfx, game_dir, cache_dir, get, spec=None):
            placed.append((key, game_dir))
            return {}
        with patch.object(wineextras, "enable", enable), patch.object(wineextras, "disable",
                                                                       lambda k, p: placed.append(("off", k))):
            ok, msg = station_ui.wine_op("wine_extra", "Alien Legacy", "1", "/lib/G.iso", self.info(),
                                         {"name": "cncddraw", "on": True})
            self.assertTrue(ok, msg)
            self.assertEqual(self.wait_job()["stage"], "done", station_ui.WINE.state)
            self.assertEqual(placed[0][0], "cncddraw")
            self.assertTrue(placed[0][1].endswith(os.path.join("drive_c", "Games", "Alien")))
            self.assertTrue(mountplay.settings(self.lib, "Alien Legacy").get("wine_cncddraw"))
            ok, msg = station_ui.wine_op("wine_extra", "Alien Legacy", "1", "/lib/G.iso", self.info(),
                                         {"name": "cncddraw", "on": False})
            self.assertTrue(ok, msg)
            self.assertEqual(placed[-1], ("off", "cncddraw"))
            self.assertFalse(mountplay.settings(self.lib, "Alien Legacy").get("wine_cncddraw"))

    @unittest.skipIf(os.name == "nt", WINE_DRIVES)
    def test_dxvk_needs_vulkan(self):
        import wineextras
        self.installed()
        with patch.object(wineextras, "vulkan_ready", lambda *a, **k: False):
            ok, msg = station_ui.wine_op("wine_extra", "Alien Legacy", "1", "/lib/G.iso", self.info(),
                                         {"name": "dxvk", "on": True})
        self.assertFalse(ok)
        self.assertIn("Vulkan", msg)

    def test_extras_need_the_game_installed_first(self):
        ok, msg = station_ui.wine_op("wine_extra", "Alien Legacy", "1", "/lib/G.iso", self.info(),
                                     {"name": "cncddraw", "on": True})
        self.assertFalse(ok)
        self.assertIn("Install", msg)


    def test_the_page_routes_the_extra_switches(self):
        seen = []
        with patch.object(station_ui, "wine_op", lambda op, *a: seen.append(op) or (True, "")), \
                patch.object(station_ui, "disc_info", lambda pkg, disc: {"copies": {}}, create=True), \
                patch.object(station_ui, "play_info", lambda pkg, disc: {"images": {"original": "/x.iso"},
                                                                         "settings": {}, "installers": []}):
            try:
                station_ui.play_op({"op": "wine_extra", "package": "Alien Legacy", "disc": "1", "name": "dxvk",
                                    "on": True})
            except Exception:
                pass
        self.assertEqual(seen, ["wine_extra"])


class ExtraSwitchPageTests(unittest.TestCase):
    def test_switches_have_labels_and_tooltips(self):
        html = (Path(station_ui.__file__).parent / "ui" / "index.html").read_text(encoding="utf-8")
        for key in ("cncddraw", "dxvk"):
            self.assertIn(f'id="p-x-{key}"', html)
        self.assertIn("body.name", html)
        import re
        for m in re.finditer(r'<label class="check"[^>]*for="p-x-\w+"[^>]*>', html):
            self.assertIn("title=", m.group(0))


if __name__ == "__main__":
    unittest.main()
