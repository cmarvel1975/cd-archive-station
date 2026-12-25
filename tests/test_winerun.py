"""Windows games on Linux with Wine: one Wine folder (prefix) per game, the archived disc as a real CD
drive D: with the disc's own label and serial, installs that are waited for, the game's program found
afterwards, a Play launcher in the app menu. Wine itself is faked: these tests check what we ask of it."""
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import winerun  # noqa: E402

# Wine names its drives with folders called "c:" and "d:". Windows reads such a name as a drive, so these run on Linux.
WINE_DRIVES = "Wine's d: folder cannot be made on Windows"


class FakeRun:
    """Records Wine commands; 'wineboot' lays out a prefix like Wine does."""
    def __init__(self, user="shawn", home="/home/shawn"):
        self.calls, self.user, self.home = [], user, home

    def __call__(self, cmd, env=None, **kw):
        self.calls.append((list(cmd), dict(env or {})))
        pfx = (env or {}).get("WINEPREFIX")
        if pfx and "wineboot" in cmd:
            os.makedirs(os.path.join(pfx, "dosdevices"), exist_ok=True)
            os.makedirs(os.path.join(pfx, "drive_c", "windows", "system32"), exist_ok=True)
            open(os.path.join(pfx, "system.reg"), "w").write("WINE REGISTRY Version 2\n")
            for link, to in (("c:", "../drive_c"), ("z:", "/")):
                if not os.path.lexists(os.path.join(pfx, "dosdevices", link)):
                    os.symlink(to, os.path.join(pfx, "dosdevices", link))
            u = os.path.join(pfx, "drive_c", "users", self.user)
            os.makedirs(u, exist_ok=True)
            for n in ("Desktop", "Documents", "Music"):
                if not os.path.lexists(os.path.join(u, n)):
                    os.symlink(os.path.join(self.home, n), os.path.join(u, n))
        class R:
            returncode, stdout, stderr = 0, "", ""
        return R()


def lnk(target):
    """A minimal Windows shortcut (.lnk) with a LinkInfo LocalBasePath, like installers write."""
    flags = 0x2                                     # HasLinkInfo
    header = struct.pack("<I16sI", 0x4C, bytes.fromhex("0114020000000000c000000000000046"), flags) + b"\0" * (0x4C - 24)
    path = target.encode("latin-1") + b"\0"
    info_hdr = 0x1C
    body = struct.pack("<IIIIIII", info_hdr + len(path), info_hdr, 1, 0, info_hdr, 0, 0) + path
    return header + body


class PrefixTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.pfx = os.path.join(self.tmp.name, "play", "Game", "wine")
        self.run = FakeRun()

    def tearDown(self):
        self.tmp.cleanup()

    @unittest.skipIf(os.name == "nt", WINE_DRIVES)
    def test_new_prefix_is_made_once_and_closed_off_from_home(self):
        winerun.init_prefix(self.pfx, "winxp", wine="/usr/bin/wine", run=self.run)
        boots = [c for c, _ in self.run.calls if "wineboot" in c]
        self.assertEqual(len(boots), 1)
        self.assertFalse(os.path.lexists(os.path.join(self.pfx, "dosdevices", "z:")))     # no whole-disk drive
        docs = os.path.join(self.pfx, "drive_c", "users", "shawn", "Documents")
        self.assertTrue(os.path.isdir(docs) and not os.path.islink(docs))
        env = self.run.calls[0][1]
        self.assertEqual(env["WINEPREFIX"], self.pfx)
        self.assertIn("winemenubuilder.exe=d", env["WINEDLLOVERRIDES"])
        self.assertIn("mscoree,mshtml=", env["WINEDLLOVERRIDES"])
        winerun.init_prefix(self.pfx, "winxp", wine="/usr/bin/wine", run=self.run)
        self.assertEqual(len([c for c, _ in self.run.calls if "wineboot" in c]), 1)

    @unittest.skipIf(os.name == "nt", WINE_DRIVES)
    def test_windows_version_is_set(self):
        winerun.init_prefix(self.pfx, "win98", wine="/usr/bin/wine", run=self.run)
        reg = [c for c, _ in self.run.calls if "reg" in c and "Version" in c]
        self.assertTrue(reg)
        self.assertIn("win98", reg[-1])

    @unittest.skipIf(os.name == "nt", WINE_DRIVES)
    def test_cd_drive_has_the_discs_label_and_serial(self):
        os.makedirs(self.pfx)
        winerun.init_prefix(self.pfx, "winxp", wine="/usr/bin/wine", run=self.run)
        disc = os.path.join(self.tmp.name, "media", "GAME")
        os.makedirs(os.path.join(disc, "data"))
        open(os.path.join(disc, "setup.exe"), "w").close()
        cd = winerun.attach_cd(self.pfx, disc, "ALIEN_LEGACY", "1A2B-3C4D", wine="/usr/bin/wine", run=self.run)
        self.assertEqual(os.path.realpath(os.path.join(self.pfx, "dosdevices", "d:")), os.path.realpath(cd))
        self.assertEqual(open(os.path.join(cd, ".windows-label")).read().strip(), "ALIEN_LEGACY")
        self.assertEqual(open(os.path.join(cd, ".windows-serial")).read().strip(), "1a2b3c4d")
        self.assertEqual(os.path.realpath(os.path.join(cd, "setup.exe")), os.path.join(disc, "setup.exe"))
        drv = [c for c, _ in self.run.calls if "HKLM\\Software\\Wine\\Drives" in c]
        self.assertTrue(drv)
        self.assertIn("/reg:64", drv[-1])                   # without it the setting lands in Wow6432Node
        self.assertIn("cdrom", drv[-1])

    @unittest.skipIf(os.name == "nt", WINE_DRIVES)
    def test_cd_drive_follows_a_new_mount_folder(self):
        winerun.init_prefix(self.pfx, "winxp", wine="/usr/bin/wine", run=self.run)
        a = os.path.join(self.tmp.name, "a")
        b = os.path.join(self.tmp.name, "b")
        os.makedirs(a)
        os.makedirs(b)
        open(os.path.join(a, "old.exe"), "w").close()
        open(os.path.join(b, "new.exe"), "w").close()
        winerun.attach_cd(self.pfx, a, "X", "0000-0001", wine="/usr/bin/wine", run=self.run)
        cd = winerun.attach_cd(self.pfx, b, "X", "0000-0001", wine="/usr/bin/wine", run=self.run)
        self.assertEqual(sorted(f for f in os.listdir(cd) if not f.startswith(".")), ["new.exe"])


class CdemuDriveTests(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", WINE_DRIVES)
    def test_real_drive_device_gives_wine_cd_music(self):
        with tempfile.TemporaryDirectory() as d:
            pfx = os.path.join(d, "wine")
            run = FakeRun()
            winerun.init_prefix(pfx, "winxp", wine="/usr/bin/wine", run=run)
            disc = os.path.join(d, "m")
            os.makedirs(disc)
            winerun.attach_cd(pfx, disc, "X", "0000-0001", wine="/usr/bin/wine", run=run, device="/dev/sr1")
            self.assertEqual(os.readlink(os.path.join(pfx, "dosdevices", "d::")), "/dev/sr1")
            winerun.attach_cd(pfx, disc, "X", "0000-0001", wine="/usr/bin/wine", run=run)
            self.assertFalse(os.path.lexists(os.path.join(pfx, "dosdevices", "d::")))


class ProgramTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.pfx = self.tmp.name
        self.c = os.path.join(self.pfx, "drive_c")
        os.makedirs(os.path.join(self.c, "windows", "system32"))
        open(os.path.join(self.c, "windows", "system32", "notepad.exe"), "w").close()

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, rel, data=b"MZ"):
        p = os.path.join(self.c, *rel.split("\\"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "wb").write(data)
        return p

    def test_lnk_target(self):
        self.assertEqual(winerun.lnk_target(lnk("C:\\Games\\Alien\\ALIEN.EXE")), "C:\\Games\\Alien\\ALIEN.EXE")
        self.assertIsNone(winerun.lnk_target(b"not a shortcut"))

    def test_shortcut_targets_come_first_and_uninstallers_are_left_out(self):
        before = winerun.snapshot(self.pfx)
        self.put("Games\\Alien\\ALIEN.EXE", b"MZ" + b"\0" * 5000)
        self.put("Games\\Alien\\SETUPDX.EXE", b"MZ" + b"\0" * 9000)
        self.put("Games\\Alien\\UNINS000.EXE")
        self.put("Games\\Alien\\CONFIG.EXE", b"MZ" + b"\0" * 100)
        sm = "ProgramData\\Microsoft\\Windows\\Start Menu\\Programs\\Alien Legacy"
        self.put(sm + "\\Alien Legacy.lnk", lnk("C:\\Games\\Alien\\ALIEN.EXE"))
        self.put(sm + "\\Uninstall.lnk", lnk("C:\\Games\\Alien\\UNINS000.EXE"))
        progs = winerun.find_programs(self.pfx, before)
        self.assertEqual(progs[0], {"path": "C:\\Games\\Alien\\ALIEN.EXE", "name": "Alien Legacy"})
        paths = [p["path"] for p in progs]
        self.assertNotIn("C:\\Games\\Alien\\UNINS000.EXE", paths)
        self.assertNotIn("C:\\windows\\system32\\notepad.exe", paths)
        self.assertIn("C:\\Games\\Alien\\CONFIG.EXE", paths)

    def test_unix_path_of_a_program(self):
        self.assertEqual(winerun.unix_path(self.pfx, "C:\\Games\\Alien\\ALIEN.EXE"),
                         os.path.join(self.c, "Games", "Alien", "ALIEN.EXE"))
        self.assertIsNone(winerun.unix_path(self.pfx, "C:\\..\\..\\etc\\x"))
        self.assertIsNone(winerun.unix_path(self.pfx, "Z:\\etc\\x"))


class SupportTests(unittest.TestCase):
    def test_debian_ubuntu_get_32_bit_wine(self):
        s = winerun.support_script("deb")
        self.assertIn("dpkg --add-architecture i386", s)
        self.assertIn("wine32:i386", s)
        self.assertIn("apt-get update", s)

    def test_fedora_gets_wine(self):
        s = winerun.support_script("rpm")
        self.assertIn("dnf install -y", s)
        self.assertIn("wine", s)
        self.assertNotIn("i386", s)

    def test_32_bit_support_found_from_wine_files(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertFalse(winerun.has_32bit([d]))
            os.makedirs(os.path.join(d, "i386-linux-gnu", "wine", "i386-windows"))
            open(os.path.join(d, "i386-linux-gnu", "wine", "i386-windows", "kernel32.dll"), "w").close()
            self.assertTrue(winerun.has_32bit([d]))


class LauncherTests(unittest.TestCase):
    def test_menu_entry_mounts_first_through_the_app(self):
        with tempfile.TemporaryDirectory() as d:
            p = winerun.write_launcher("Alien Legacy", "1", "Alien Legacy", apps_dir=d)
            text = open(p).read()
        self.assertIn('Exec=cd-archive-station --play "Alien Legacy" 1', text)
        self.assertIn("Name=Alien Legacy", text)
        self.assertIn("Categories=Game;", text)

    def test_menu_entry_name_is_safe(self):
        with tempfile.TemporaryDirectory() as d:
            p = winerun.write_launcher("Bad\nName=x", "1", "Bad\nExec=rm -rf ~", apps_dir=d)
            text = open(p).read()
        execs = [line for line in text.splitlines() if line.startswith("Exec=")]
        self.assertEqual(len(execs), 1)
        self.assertNotIn("rm -rf", execs[0])
        self.assertFalse(any(line.startswith("Name=x") for line in text.splitlines()))


    def test_renamed_game_keeps_its_menu_entry(self):
        with tempfile.TemporaryDirectory() as d:
            winerun.write_launcher("MAFIA", "2", "Mafia", apps_dir=d)
            p = winerun.rename_launcher("MAFIA", "Mafia_Gold", "Mafia Gold", apps_dir=d)
            text = open(p).read()
            self.assertEqual(os.listdir(d), [os.path.basename(p)])
            self.assertEqual(winerun.rename_launcher("Nothing", "Else", "x", apps_dir=d), None)
        self.assertIn('Exec=cd-archive-station --play Mafia_Gold 2', text)
        self.assertIn("Name=Mafia Gold", text)


class RunTests(unittest.TestCase):
    def test_install_waits_for_every_wine_program(self):
        calls = []

        class P:
            def __init__(self, cmd, **kw):
                calls.append((cmd, kw))

            def wait(self):
                return 0
        with tempfile.TemporaryDirectory() as pfx, \
                patch.object(winerun.subprocess, "run", lambda cmd, **kw: calls.append((cmd, kw))), \
                patch.object(winerun, "wineserver_for", lambda wine: "/usr/lib/wine/wineserver"):
            job = winerun.Job()
            job.run_install(pfx, "D:\\SETUP.EXE", "/media/x", wine="/usr/bin/wine", popen=P, block=True)
        self.assertEqual(calls[0][0], ["/usr/bin/wine", "D:\\SETUP.EXE"])
        self.assertEqual(calls[0][1]["env"]["WINEPREFIX"], pfx)
        self.assertTrue(any(c[0][-1] == "-w" for c in calls[1:]))         # wineserver -w: setup's children too
        self.assertEqual(job.state["stage"], "done")


if __name__ == "__main__":
    unittest.main()


class WineserverTests(unittest.TestCase):
    def test_found_in_a_distro_specific_folder(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "usr", "lib", "x86_64-linux-gnu", "wine", "x86_64-unix", "wineserver")
            os.makedirs(os.path.dirname(p))
            open(p, "w").close()
            os.chmod(p, 0o755)
            with patch.object(winerun.shutil, "which", return_value=None):
                self.assertEqual(winerun.wineserver_for(os.path.join(d, "bin", "wine"), roots=(os.path.join(d, "usr", "lib"),)), p)

    def test_none_when_missing(self):
        with tempfile.TemporaryDirectory() as d, patch.object(winerun.shutil, "which", return_value=None):
            self.assertIsNone(winerun.wineserver_for(os.path.join(d, "wine"), roots=(d,)))

    @unittest.skipUnless(os.path.isdir("/proc/self"), "watches processes through /proc")
    def test_wait_without_wineserver_watches_the_prefix_processes(self):
        import subprocess as sp
        with tempfile.TemporaryDirectory() as pfx:
            env = dict(os.environ, WINEPREFIX=pfx)
            p = sp.Popen([sys.executable, "-c", "import time; time.sleep(1.5)"], env=env)
            t = __import__("time").time()
            with patch.object(winerun, "wineserver_for", return_value=None):
                winerun.wait_prefix(pfx, "/usr/bin/wine")
            self.assertGreaterEqual(__import__("time").time() - t, 1.0)
            p.wait()
