"""Mount & Play on Linux: discs with music tracks (BIN/CUE), names on the mounted disc in any case, only our
own loop devices detached, the 'ISO + WAV' layout, work folders kept out of RAM-backed /tmp."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import hostos  # noqa: E402
import mountplay  # noqa: E402

SYNC = b"\x00" + b"\xff" * 10 + b"\x00"


def raw_sector(lba, data, mode=1):
    hdr = bytes([(lba + 150) // 4500, (lba + 150) // 75 % 60, (lba + 150) % 75, mode])
    if mode == 1:
        return SYNC + hdr + data.ljust(2048, b"\0") + b"\0" * 288
    return SYNC + hdr + b"\0" * 8 + data.ljust(2048, b"\0") + b"\0" * 280


def make_disc(d, base="Game", mode="MODE1/2352", sectors=20, audio=True):
    """Redump-style BIN/CUE: data track in its own .bin, optional music track."""
    m = 1 if mode == "MODE1/2352" else 2
    data = b"".join(raw_sector(i, bytes([i]) * 2048, m) for i in range(sectors))
    t1 = f"{base} (Track 01).bin"
    open(os.path.join(d, t1), "wb").write(data)
    cue = f'FILE "{t1}" BINARY\n  TRACK 01 {mode}\n    INDEX 01 00:00:00\n'
    if audio:
        t2 = f"{base} (Track 02).bin"
        open(os.path.join(d, t2), "wb").write(b"\x11" * 2352 * 5)
        cue += f'FILE "{t2}" BINARY\n  TRACK 02 AUDIO\n    INDEX 00 00:00:00\n    INDEX 01 00:02:00\n'
    p = os.path.join(d, base + ".cue")
    open(p, "w").write(cue)
    return p


class DataTrackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        self.cache = os.path.join(self.d, "cache")

    def tearDown(self):
        self.tmp.cleanup()

    def test_cue_tracks_with_files(self):
        cue = make_disc(self.d)
        t = mountplay.cue_tracks(cue)
        self.assertEqual([x["mode"] for x in t], ["MODE1/2352", "AUDIO"])
        self.assertEqual(t[0]["file"], os.path.join(self.d, "Game (Track 01).bin"))

    def test_mode1_raw_track_becomes_cached_iso(self):
        cue = make_disc(self.d)
        iso = mountplay.data_iso(cue, cache=self.cache)
        self.assertTrue(iso.startswith(self.cache))
        b = open(iso, "rb").read()
        self.assertEqual(len(b), 20 * 2048)
        self.assertEqual(b[5 * 2048:6 * 2048], bytes([5]) * 2048)

    def test_mode2_raw_track(self):
        cue = make_disc(self.d, mode="MODE2/2352", audio=False)
        b = open(mountplay.data_iso(cue, cache=self.cache), "rb").read()
        self.assertEqual(b[7 * 2048:8 * 2048], bytes([7]) * 2048)

    def test_cached_iso_reused_until_the_bin_changes(self):
        cue = make_disc(self.d)
        iso = mountplay.data_iso(cue, cache=self.cache)
        t = os.path.getmtime(iso)
        os.utime(iso, (t - 100, t - 100))
        self.assertEqual(mountplay.data_iso(cue, cache=self.cache), iso)
        self.assertEqual(os.path.getmtime(iso), t - 100)                # not written again
        make_disc(self.d, sectors=21)
        iso2 = mountplay.data_iso(cue, cache=self.cache)
        self.assertEqual(os.path.getsize(iso2), 21 * 2048)

    def test_iso_next_to_the_cue_wins(self):
        cue = make_disc(self.d)
        open(os.path.join(self.d, "Game.iso"), "wb").write(b"\0" * 2048)
        self.assertEqual(mountplay.data_iso(cue, cache=self.cache), os.path.join(self.d, "Game.iso"))

    def test_iso_wav_layout_master_cue_uses_the_iso_above(self):
        m = os.path.join(self.d, "master_bincue")
        os.makedirs(m)
        cue = make_disc(m)
        open(os.path.join(self.d, "Game.iso"), "wb").write(b"\0" * 2048)
        self.assertEqual(mountplay.data_iso(cue, cache=self.cache), os.path.join(self.d, "Game.iso"))

    def test_cooked_track_is_used_as_is(self):
        p = os.path.join(self.d, "Old.bin")
        open(p, "wb").write(b"\0" * 2048 * 4)
        cue = os.path.join(self.d, "Old.cue")
        open(cue, "w").write('FILE "Old.bin" BINARY\n  TRACK 01 MODE1/2048\n    INDEX 01 00:00:00\n')
        self.assertEqual(mountplay.data_iso(cue, cache=self.cache), p)

    def test_old_cache_files_are_pruned(self):
        os.makedirs(self.cache)
        for i in range(5):
            p = os.path.join(self.cache, f"old{i}.iso")
            open(p, "wb").write(b"x")
            os.utime(p, (1000 + i, 1000 + i))
        make_disc(self.d)
        mountplay.data_iso(os.path.join(self.d, "Game.cue"), cache=self.cache, keep=2)
        self.assertEqual(len([f for f in os.listdir(self.cache) if f.endswith(".iso")]), 2)

    def test_disc_with_only_music_has_no_data(self):
        cue = os.path.join(self.d, "Music.cue")
        open(os.path.join(self.d, "Music.bin"), "wb").write(b"\0" * 2352)
        open(cue, "w").write('FILE "Music.bin" BINARY\n  TRACK 01 AUDIO\n    INDEX 01 00:00:00\n')
        with self.assertRaises(RuntimeError):
            mountplay.data_iso(cue, cache=self.cache)

    def test_installers_read_from_a_cue(self):
        cue = make_disc(self.d)
        opened = []
        real = mountplay.iso9660.Image
        with patch.object(mountplay.iso9660, "Image", lambda p: opened.append(p) or real(p)), \
                patch.object(mountplay.iso9660, "walk", return_value=[
                    {"path": "\\SETUP.EXE", "dir": False}, {"path": "\\DATA", "dir": True}]):
            self.assertEqual(mountplay.installers(cue), ["SETUP.EXE"])
        self.assertEqual(opened, [os.path.join(self.d, "Game (Track 01).bin")])


class VolumeTests(unittest.TestCase):
    def test_label_and_serial_of_an_image(self):
        with tempfile.TemporaryDirectory() as d:
            pvd = b"\x01CD001\x01" + b"\0" * 33 + b"ALIEN_LEGACY".ljust(32) + b"\0" * (2048 - 72)
            term = b"\xffCD001\x01" + b"\0" * 2041
            iso = os.path.join(d, "G.iso")
            open(iso, "wb").write(b"\0" * 2048 * 16 + pvd + term)
            v = mountplay.volume_of(iso)
        self.assertEqual(v["label"], "ALIEN_LEGACY")
        self.assertEqual(v["serial"], hostos.windows_cdfs_serial(pvd))


class AutorunTests(unittest.TestCase):
    def test_autorun_program_comes_first(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "src")
            os.makedirs(src)
            for n, data in (("INSTALL.EXE", b"MZ"), ("SETUP.EXE", b"MZ"),
                            ("AUTORUN.INF", b"[autorun]\r\nopen=setup.exe /autorun\r\nicon=x.ico\r\n")):
                open(os.path.join(src, n), "wb").write(data)
            iso = os.path.join(d, "a.iso")
            if os.system(f"genisoimage -quiet -o '{iso}' '{src}' 2>/dev/null") != 0:
                self.skipTest("genisoimage is not installed")
            self.assertEqual(mountplay.installers(iso)[0], "SETUP.EXE")

    def test_autorun_parse(self):
        self.assertEqual(mountplay.autorun_program(b"[AutoRun]\nOPEN=Setup\\Start.exe -x\n"), "SETUP\\START.EXE")
        self.assertEqual(mountplay.autorun_program(b"[autorun]\nshellexecute=\"Game Setup.exe\"\n"), "GAME SETUP.EXE")
        self.assertIsNone(mountplay.autorun_program(b"[autorun]\nicon=a.ico\n"))


class LinuxMountTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_mount_cue_on_linux_loop_mounts_the_data_track(self):
        cue = make_disc(self.d)
        seen = []
        with patch.object(hostos, "LINUX", True), \
                patch.object(hostos, "loop_images", return_value=[]), \
                patch.object(hostos, "loop_mount", lambda p: seen.append(p) or ("/dev/loop7", "/media/u/GAME")), \
                patch.object(mountplay, "CACHE", os.path.join(self.d, "cache")):
            self.assertEqual(mountplay.mount(cue, music=True), "/media/u/GAME")
        self.assertTrue(seen[0].endswith(".iso"))

    def test_already_mounted_cache_iso_is_reused(self):
        cue = make_disc(self.d)
        cache = os.path.join(self.d, "cache")
        iso = mountplay.data_iso(cue, cache=cache)
        with patch.object(hostos, "LINUX", True), patch.object(mountplay, "CACHE", cache), \
                patch.object(hostos, "loop_images", return_value=[{"device": "/dev/loop2", "image": iso,
                                                                   "mount": "/media/u/G"}]), \
                patch.object(hostos, "loop_mount", side_effect=AssertionError("mounted twice")):
            self.assertEqual(mountplay.mount(cue), "/media/u/G")

    def test_unmount_all_leaves_other_peoples_loops(self):
        loops = [{"device": "/dev/loop1", "image": "/home/u/lib/original/G/Disc_01/G.iso", "mount": "/m/a"},
                 {"device": "/dev/loop2", "image": "/var/lib/snapd/snaps/core.snap", "mount": "/snap/core"},
                 {"device": "/dev/loop3", "image": "/home/u/Downloads/other.iso", "mount": "/m/b"},
                 {"device": "/dev/loop4", "image": "/home/u/.cache/cd-archive-station/mount/x.iso", "mount": "/m/c"}]
        gone = []
        with patch.object(hostos, "loop_images", return_value=loops), \
                patch.object(hostos, "loop_unmount", gone.append), \
                patch.object(mountplay, "CACHE", "/home/u/.cache/cd-archive-station/mount"):
            mountplay.unmount_all(["/home/u/lib"])
        self.assertEqual(gone, ["/dev/loop1", "/dev/loop4"])


class CaseTests(unittest.TestCase):
    def test_disc_names_found_whatever_their_case(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "install"))
            open(os.path.join(d, "install", "setup.exe"), "w").close()
            self.assertEqual(mountplay.on_disc(d, "INSTALL\\SETUP.EXE"), os.path.join(d, "install", "setup.exe"))
            self.assertIsNone(mountplay.on_disc(d, "NOPE.EXE"))
            self.assertIsNone(mountplay.on_disc(d, "..\\..\\etc\\passwd"))


class ImageForTests(unittest.TestCase):
    def test_iso_wav_layout_offers_the_master_cue(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "G.iso"), "wb").close()
            os.makedirs(os.path.join(d, "master_bincue"))
            open(os.path.join(d, "master_bincue", "G.cue"), "w").close()
            self.assertEqual(mountplay.image_for(d, "G"), os.path.join(d, "master_bincue", "G.cue"))


class WorkDirTests(unittest.TestCase):
    def test_linux_work_folders_live_in_the_cache_not_tmp(self):
        with patch.object(hostos, "LINUX", True), patch.dict(os.environ, {"XDG_CACHE_HOME": "/home/u/.cache"}):
            self.assertEqual(hostos.cache_dir(), os.path.join("/home/u/.cache", "cd-archive-station"))

    def test_repair_uses_the_work_dir(self):
        import repair
        with tempfile.TemporaryDirectory() as d, patch.object(hostos, "work_dir", lambda: d):
            w = repair._work("cdas_repair_")
            self.assertTrue(w.startswith(d))


class VirtualDriveTests(unittest.TestCase):
    def test_cdemu_drive_is_virtual(self):
        import station_ui
        self.assertTrue(station_ui.is_virtual_name("CDEmu Virt. CD/DVD-ROM"))


class PackagingTests(unittest.TestCase):
    def test_fedora_freshclam_package_name(self):
        import tools
        self.assertIn("clamav-freshclam", tools.LINUX_PACKAGES["clamscan"][1])
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
        import build_linux
        self.assertIn("clamav-freshclam", build_linux.RPM_RECOMMENDS)
        self.assertNotIn("clamav-update", build_linux.RPM_RECOMMENDS)

    def test_sg_module_loads_at_boot(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
        import build_linux
        with tempfile.TemporaryDirectory() as d:
            build_linux.stage(d + "/root")
            p = d + "/root/usr/lib/modules-load.d/cd-archive-station.conf"
            self.assertEqual(open(p).read().split(), ["sg"])

if __name__ == "__main__":
    unittest.main()


class CdemuTests(unittest.TestCase):
    STATUS = "Devices' status:\nDEV   LOADED     FILENAME\n0     True       /lib/G.cue\n1     False\n"
    MAP = "Device mapping:\nDEV   SCSI CD-ROM     SCSI generic\n0     /dev/sr1        /dev/sg3\n1     /dev/sr2        /dev/sg4\n"

    def test_parse(self):
        self.assertEqual(mountplay.cdemu_parse_status(self.STATUS),
                         [{"slot": 0, "loaded": True, "file": "/lib/G.cue"}, {"slot": 1, "loaded": False, "file": ""}])
        self.assertEqual(mountplay.cdemu_parse_mapping(self.MAP), {0: "/dev/sr1", 1: "/dev/sr2"})

    def test_music_mount_uses_cdemu_when_ready(self):
        with tempfile.TemporaryDirectory() as d:
            cue = make_disc(d)
            calls = []

            def run(cmd, **kw):
                calls.append(cmd)
                class R:
                    returncode = 0
                    stdout = (self.MAP if cmd[1] == "device-mapping" else
                              "Devices' status:\nDEV LOADED FILENAME\n0 True " + cue + "\n" if cmd[1] == "status" and
                              any(c[1] == "load" for c in calls) else "Devices' status:\n0 False\n")
                    stderr = ""
                return R()
            with patch.object(hostos, "LINUX", True), patch.object(mountplay, "cdemu_ready", lambda: True), \
                    patch.object(mountplay, "_run", run), \
                    patch.object(hostos, "mount_point", lambda dev: "/media/u/GAME" if dev == "/dev/sr1" else None), \
                    patch.object(hostos, "loop_mount", side_effect=AssertionError("no loop device with CDEmu")):
                self.assertEqual(mountplay.mount(cue, music=True), "/media/u/GAME")
                self.assertEqual(mountplay.cdemu_device(cue), "/dev/sr1")
            self.assertIn(["cdemu", "load", "any", cue], calls)

    def test_without_cdemu_music_mount_falls_back_to_the_data_track(self):
        with tempfile.TemporaryDirectory() as d:
            cue = make_disc(d)
            with patch.object(hostos, "LINUX", True), patch.object(mountplay, "cdemu_ready", lambda: False), \
                    patch.object(mountplay, "CACHE", os.path.join(d, "c")), \
                    patch.object(hostos, "loop_images", return_value=[]), \
                    patch.object(hostos, "loop_mount", lambda p: ("/dev/loop1", "/media/u/G")):
                self.assertEqual(mountplay.mount(cue, music=True), "/media/u/G")


class CdemuSupportTests(unittest.TestCase):
    def test_debian_13_and_new_ubuntu_use_their_own_archive(self):
        for osr in ({"ID": "debian", "VERSION_ID": "13"}, {"ID": "ubuntu", "VERSION_ID": "26.04"}):
            s = mountplay.cdemu_support_script(osr)
            self.assertIn("apt-get install -y cdemu-daemon cdemu-client vhba-dkms", s)
            self.assertNotIn("ppa:", s)

    def test_ubuntu_24_04_uses_the_authors_ppa(self):
        s = mountplay.cdemu_support_script({"ID": "ubuntu", "VERSION_ID": "24.04"})
        self.assertIn("add-apt-repository -y ppa:cdemu/ppa", s)

    def test_fedora_uses_the_authors_copr(self):
        s = mountplay.cdemu_support_script({"ID": "fedora", "VERSION_ID": "45"})
        self.assertIn("dnf copr enable -y rok/cdemu", s)
        self.assertIn("akmod-vhba", s)

    def test_everyone_gets_drive_access_without_root(self):
        s = mountplay.cdemu_support_script({"ID": "debian", "VERSION_ID": "13"})
        self.assertIn('KERNEL=="vhba_ctl", SUBSYSTEM=="misc", TAG+="uaccess"', s)
        self.assertIn("modprobe vhba", s)

    def test_unknown_system(self):
        with self.assertRaises(RuntimeError):
            mountplay.cdemu_support_script({"ID": "gentoo"})
