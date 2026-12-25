"""Linux support (Ubuntu, Fedora): settings folder, drive discovery, disc label/serial, program version info,
SG_IO plumbing, window command, virus scan, package updates. Runs anywhere: the system is faked."""
import ctypes
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import hostos  # noqa: E402
import scsi  # noqa: E402


class StateDirTests(unittest.TestCase):
    def test_installed_copy_uses_xdg_config(self):
        with patch.object(hostos, "LINUX", True):
            d = hostos.state_dir("/opt/cd-archive-station", env={"XDG_CONFIG_HOME": "/home/u/.config"}, writable=False)
        self.assertEqual(d, os.path.join("/home/u/.config", "cd-archive-station"))

    def test_source_checkout_keeps_its_folder(self):
        with patch.object(hostos, "LINUX", True):
            self.assertEqual(hostos.state_dir("/src/app", env={}, writable=True), "/src/app")

    def test_override(self):
        self.assertEqual(hostos.state_dir("/x", env={"CDAS_HOME": "/tmp/h"}, writable=False), "/tmp/h")

    def test_windows_unchanged(self):
        with patch.object(hostos, "LINUX", False):
            self.assertEqual(hostos.state_dir("C:/cdarchive", env={"XDG_CONFIG_HOME": "/x"}, writable=False), "C:/cdarchive")


class DriveDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        b = self.tmp.name
        for n in ("sda", "sr1", "sr0", "loop3", "sr10"):
            os.makedirs(os.path.join(b, n, "device"))
        for k, v in (("vendor", "HL-DT-ST"), ("model", "DVD+-RW GT50N   "), ("rev", "A101")):
            open(os.path.join(b, "sr0", "device", k), "w").write(v + "\n")
        os.makedirs(os.path.join(b, "loop3", "loop"))
        open(os.path.join(b, "loop3", "loop", "backing_file"), "w").write("/home/u/lib/Game.iso\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_optical_drives_in_number_order(self):
        self.assertEqual(hostos.linux_cd_drives(self.tmp.name), ["/dev/sr0", "/dev/sr1", "/dev/sr10"])

    def test_drive_name_from_sysfs(self):
        self.assertEqual(hostos.linux_drive_name("/dev/sr0", self.tmp.name), "HL-DT-ST DVD+-RW GT50N (firmware A101)")

    def test_mounted_images(self):
        with patch.object(hostos, "mount_point", lambda d: "/media/u/GAME"):
            self.assertEqual(hostos.loop_images(self.tmp.name),
                             [{"device": "/dev/loop3", "image": "/home/u/lib/Game.iso", "mount": "/media/u/GAME"}])


class MountPointTests(unittest.TestCase):
    def test_label_with_spaces(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as f:
            f.write("/dev/sda1 / ext4 rw 0 0\n/dev/sr0 /media/chris/games\\040disk\\0401 iso9660 ro,nosuid 0 0\n")
        try:
            self.assertEqual(hostos.mount_point("/dev/sr0", f.name), "/media/chris/games disk 1")
            self.assertIsNone(hostos.mount_point("/dev/sr1", f.name))
        finally:
            os.remove(f.name)


def descriptor(kind, label, joliet=False):
    d = bytearray(2048)
    d[0] = kind
    d[1:6] = b"CD001"
    d[6] = 1
    if joliet:
        d[40:72] = label.encode("utf-16-be").ljust(32, b"\0")
        d[88:91] = b"%/E"
    else:
        d[40:72] = label.encode("ascii").ljust(32, b" ")
    return bytes(d)


class VolumeTests(unittest.TestCase):
    def test_primary_label(self):
        v = hostos.volume_from_descriptors([(1, descriptor(1, "GAMES_DISK_1"))])
        self.assertEqual((v["label"], v["filesystem"]), ("GAMES_DISK_1", "CDFS"))
        self.assertRegex(v["serial"], r"^[0-9A-F]{4}-[0-9A-F]{4}$")

    def test_joliet_label_wins_like_windows(self):
        v = hostos.volume_from_descriptors([(1, descriptor(1, "GAMES_DISK_1")), (2, descriptor(2, "games disk 1", True))])
        self.assertEqual(v["label"], "games disk 1")

    def test_serial_is_four_byte_wise_sums(self):
        d = bytearray(2048)
        d[0], d[1], d[2], d[3] = 1, 2, 3, 4
        d[4], d[5], d[6], d[7] = 255, 255, 255, 255
        # per lane: 1+255=0 (mod 256), 2+255=1, 3+255=2, 4+255=3 -> lane 0 is the high byte (as Windows
        # shows it: Games Disc 1's Joliet descriptor sums to 44 80 7D 09 and Windows says 4480-7D09)
        self.assertEqual(hostos.windows_cdfs_serial(bytes(d)), "0001-0203")

    def test_no_disc(self):
        self.assertIsNone(hostos.volume_from_descriptors([]))


def tiny_pe(strings):
    """Smallest PE32 with one .rsrc section holding a VS_VERSIONINFO string table."""
    def u16z(s):
        return s.encode("utf-16-le") + b"\0\0"

    def pad4(b):
        return b + b"\0" * ((-len(b)) % 4)
    body = b""
    for k, v in strings.items():
        head = struct.pack("<HHH", 0, len(v) + 1, 1) + u16z(k)
        body += pad4(pad4(head) + u16z(v))
    blob = b"\0" * 6 + u16z("VS_VERSION_INFO") + b"\0\0" + body
    rsrc_rva, rsrc_raw = 0x1000, 0x200
    # resource tree: root(type 16) -> name dir(id 1) -> lang dir(0x409) -> data entry -> blob
    root = struct.pack("<IIHHHH", 0, 0, 0, 0, 0, 1) + struct.pack("<II", 16, 0x80000000 | 0x18)
    name = struct.pack("<IIHHHH", 0, 0, 0, 0, 0, 1) + struct.pack("<II", 1, 0x80000000 | 0x30)
    lang = struct.pack("<IIHHHH", 0, 0, 0, 0, 0, 1) + struct.pack("<II", 0x409, 0x48)
    entry = struct.pack("<IIII", rsrc_rva + 0x58, len(blob), 0, 0)
    tree = root + name + lang + entry
    tree = tree.ljust(0x58, b"\0") + blob
    pe = 0x40
    opt = bytearray(224)
    struct.pack_into("<H", opt, 0, 0x10B)
    struct.pack_into("<II", opt, 96 + 16, rsrc_rva, len(tree))
    sec = b".rsrc\0\0\0" + struct.pack("<IIII", len(tree), rsrc_rva, len(tree), rsrc_raw) + b"\0" * 16
    head = bytearray(b"MZ".ljust(0x3C, b"\0") + struct.pack("<I", pe))
    head += b"PE\0\0" + struct.pack("<HHIIIHH", 0x14C, 1, 0, 0, 0, 224, 0x102) + bytes(opt) + sec
    return bytes(head.ljust(rsrc_raw, b"\0")) + tree


class PeVersionTests(unittest.TestCase):
    def test_reads_product_and_company(self):
        with tempfile.NamedTemporaryFile(suffix=".exe", delete=False) as f:
            f.write(tiny_pe({"CompanyName": "Illusion Softworks", "ProductName": "Mafia", "ProductVersion": "1.0"}))
        try:
            v = hostos.pe_version_info(f.name)
        finally:
            os.remove(f.name)
        self.assertEqual(v, {"ProductName": "Mafia", "CompanyName": "Illusion Softworks", "ProductVersion": "1.0"})

    def test_not_a_program(self):
        with tempfile.NamedTemporaryFile(delete=False) as f:
            f.write(b"hello")
        try:
            self.assertEqual(hostos.pe_version_info(f.name), {})
        finally:
            os.remove(f.name)


class SgIoTests(unittest.TestCase):
    def test_header_matches_the_kernel_layout(self):
        size = 88 if ctypes.sizeof(ctypes.c_void_p) == 8 else 64
        self.assertEqual(ctypes.sizeof(scsi._SgIoHdr), size)
        self.assertEqual(scsi._SgIoHdr.dxferp.offset, 16 if size == 88 else 12)

    def test_fixed_and_descriptor_sense(self):
        fixed = bytes([0x70, 0, 0x03, 0, 0, 0, 0, 10, 0, 0, 0, 0, 0x11, 0x05])
        self.assertEqual(scsi.parse_sense(fixed), (3, 0x11, 5))
        self.assertEqual(scsi.parse_sense(bytes([0x72, 0x02, 0x3A, 0x02])), (2, 0x3A, 2))

    def test_permission_message_names_the_cdrom_group(self):
        def deny(*a):
            raise PermissionError(13, "Permission denied")
        # O_NONBLOCK does not exist on Windows; faking it lets this Linux path be checked there too.
        with patch.object(scsi, "_k32", None), patch.object(scsi.os, "open", deny), \
                patch.object(scsi.os, "O_NONBLOCK", 0x800, create=True):
            with self.assertRaises(OSError) as e:
                scsi.Drive("/dev/sr0")
        self.assertIn("cdrom", str(e.exception))


class WindowTests(unittest.TestCase):
    def test_chromium_family_opens_as_an_app_window(self):
        found = {"chromium": "/usr/bin/chromium"}
        cmd = hostos.linux_window_command("http://127.0.0.1:5/?t=x", which=found.get)
        self.assertEqual(cmd[0], "/usr/bin/chromium")
        self.assertIn("--app=http://127.0.0.1:5/?t=x", cmd)

    def test_app_window_draws_without_the_gpu(self):
        # Owner's Fedora PC (RTX 3060) 12-24: while GPU mining, the window went black or half-drawn, worst when
        # maximized or resized. The page is light; drawing it in software keeps it stable under any GPU load.
        cmd = hostos.linux_window_command("u", which={"google-chrome": "/usr/bin/google-chrome"}.get)
        self.assertIn("--disable-gpu", cmd)
        self.assertIn("--disable-gpu-compositing", cmd)

    def test_snap_browser_profile_stays_in_its_folder(self):
        self.assertIn(os.path.join("snap", "chromium", "common"), hostos.window_profile_dir("/snap/bin/chromium"))

    def test_firefox_then_default_browser(self):
        self.assertEqual(hostos.linux_window_command("u", which={"firefox": "/usr/bin/firefox"}.get),
                         ["/usr/bin/firefox", "--new-window", "u"])
        self.assertEqual(hostos.linux_window_command("u", which={"xdg-open": "/usr/bin/xdg-open"}.get),
                         ["/usr/bin/xdg-open", "u"])

    @unittest.skipIf(os.name == "nt", "fcntl locks exist on Linux only; Windows never calls this")
    def test_one_copy_lock(self):
        with tempfile.TemporaryDirectory() as d:
            lock = os.path.join(d, "app.lock")
            self.assertTrue(hostos.take_single_instance_lock(lock))
            r = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); import hostos; "
                                "print(hostos.take_single_instance_lock(sys.argv[2]))",
                                str(Path(hostos.__file__).parent), lock], capture_output=True, text=True)
            self.assertEqual(r.stdout.strip(), "False")


class ClamAvTests(unittest.TestCase):
    def run_scan(self, code, out):
        which = {"clamscan": "/usr/bin/clamscan"}.get
        run = lambda *a, **k: subprocess.CompletedProcess(a, code, stdout=out, stderr="")  # noqa: E731
        return hostos.clamav_scan("/tmp/x.exe", which=which, run=run)

    def test_clean(self):
        self.assertEqual(self.run_scan(0, "/tmp/x.exe: OK\n"), {"ran": True, "threat": False, "scanner": "clamscan"})

    def test_threat(self):
        r = self.run_scan(1, "/tmp/x.exe: Win.Trojan.Agent-123 FOUND\n")
        self.assertEqual((r["threat"], r["name"]), (True, "Win.Trojan.Agent-123"))

    def test_not_installed(self):
        self.assertEqual(hostos.clamav_scan("/x", which=lambda n: None), {"ran": False})


class UpdateTests(unittest.TestCase):
    REL = {"assets": [{"name": "CDArchiveStation-0.8.0.msi"}, {"name": "cd-archive-station_0.8.0_all.deb"},
                      {"name": "cd-archive-station-0.8.0-1.noarch.rpm"}]}

    def test_each_system_gets_its_package(self):
        import station_ui
        self.assertEqual(station_ui.installer_asset(self.REL, linux=True, kind="deb")["name"], "cd-archive-station_0.8.0_all.deb")
        self.assertEqual(station_ui.installer_asset(self.REL, linux=True, kind="rpm")["name"],
                         "cd-archive-station-0.8.0-1.noarch.rpm")
        self.assertEqual(station_ui.installer_asset(self.REL, linux=False)["name"], "CDArchiveStation-0.8.0.msi")

    def test_package_kind(self):
        import station_ui
        self.assertEqual(station_ui.package_kind({"dnf": "/usr/bin/dnf"}.get), "rpm")
        self.assertEqual(station_ui.package_kind({"apt-get": "/usr/bin/apt-get", "dpkg": "/usr/bin/dpkg"}.get), "deb")

    def test_update_script_waits_installs_and_restarts(self):
        import station_ui
        sh = station_ui.linux_update_script("/home/u/.config/cd-archive-station/updates/it's.deb", 4242, "deb")
        self.assertIn("kill -0 4242", sh)
        self.assertIn("pkexec apt-get install -y --reinstall '/home/u/.config/cd-archive-station/updates/it'\\''s.deb'", sh)
        self.assertTrue(sh.rstrip().endswith("exec cd-archive-station"))


class MountTestCompareTests(unittest.TestCase):
    def test_same_tree_passes(self):
        import cdarchive
        r = cdarchive.compare_trees(["\\A.EXE|10", "\\B\\C.DAT|5"], ["\\A.EXE|10", "\\B\\C.DAT|5"])
        self.assertTrue(r["ok"])
        self.assertIn("all 2 files", r["summary"])

    def test_difference_is_counted(self):
        import cdarchive
        r = cdarchive.compare_trees(["\\A.EXE|10", "\\B\\C.DAT|5"], ["\\A.EXE|10", "\\B\\C.DAT|4"])
        self.assertFalse(r["ok"])
        self.assertIn("2 differences", r["summary"])


if __name__ == "__main__":
    unittest.main()


class LinuxLeftoverWindowTests(unittest.TestCase):
    """An update (or a fresh start) closes the app's own browser window from the run before, like on Windows."""

    def test_finds_only_the_main_process_of_the_apps_own_profile(self):
        import station_ui
        prof = "/home/u/.local/share/cd-archive-station/window"
        procs = [(10, f"/usr/lib/chromium/chromium --app=http://127.0.0.1:5/?t=x --user-data-dir={prof} --no-first-run"),
                 (11, f"/usr/lib/chromium/chromium --type=renderer --user-data-dir={prof}"),
                 (12, "/usr/lib/chromium/chromium --user-data-dir=/home/u/.config/chromium"),
                 (13, "/usr/lib/firefox/firefox --new-window http://127.0.0.1:5/")]
        self.assertEqual(station_ui.stale_window_pids(procs, prof), [10])

    def test_linux_process_list_reads_proc(self):
        import station_ui
        with tempfile.TemporaryDirectory() as d:
            for pid, args in ((42, [b"chromium", b"--user-data-dir=/p"]), (43, [b"bash"])):
                os.makedirs(os.path.join(d, str(pid)))
                with open(os.path.join(d, str(pid), "cmdline"), "wb") as f:
                    f.write(b"\0".join(args) + b"\0")
            os.makedirs(os.path.join(d, "self"))
            self.assertEqual(sorted(station_ui.linux_processes(d)), [(42, "chromium --user-data-dir=/p"), (43, "bash")])


class LinuxDriveNameTests(unittest.TestCase):
    """Linux drive names are case-sensitive device paths: /dev/sr0 must never become /DEV/SR0."""

    def test_choose_drive_keeps_linux_paths(self):
        import station_ui
        with patch.object(station_ui.hostos, "WINDOWS", False):
            self.assertEqual(station_ui.choose_drive("/dev/sr1", ["/dev/sr0", "/dev/sr1"], lambda d: "real", lambda d: False),
                             ("/dev/sr1", False))
            self.assertEqual(station_ui.choose_drive("/dev/sr0", [], lambda d: "real", lambda d: False), ("/dev/sr0", False))

    def test_windows_letters_still_upper_case(self):
        import station_ui
        with patch.object(station_ui.hostos, "WINDOWS", True):
            self.assertEqual(station_ui.choose_drive("e:", ["E:"], lambda d: "real", lambda d: False), ("E:", False))

    def test_settings_accept_a_linux_drive(self):
        import station_ui
        self.assertEqual(station_ui.clean_drive("/dev/sr2", linux=True), "/dev/sr2")
        self.assertIsNone(station_ui.clean_drive("/etc/passwd", linux=True))
        self.assertEqual(station_ui.clean_drive("e:", linux=False), "E:")
        self.assertIsNone(station_ui.clean_drive("/dev/sr0", linux=False))
