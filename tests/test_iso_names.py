"""Long file names on discs: Joliet (Windows CDs) and Rock Ridge (Linux CDs), so the names the app offers
match what a Linux mount or Wine shows; and Linux game discs (Loki and friends) are recognised."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import iso9660  # noqa: E402
import mountplay  # noqa: E402


def make_iso(d, files, *flags):
    if not shutil.which("genisoimage"):
        raise unittest.SkipTest("genisoimage is not installed")
    src = os.path.join(d, "src")
    for rel, data, mode in files:
        p = os.path.join(src, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "wb").write(data)
        os.chmod(p, mode)
    out = os.path.join(d, "x.iso")
    subprocess.run(["genisoimage", "-quiet", *flags, "-o", out, src], check=True)
    return out


class NameTests(unittest.TestCase):
    FILES = [("Setup Program.exe", b"MZ", 0o644), ("data/Level One.dat", b"x", 0o644)]

    def test_plain_walk_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            iso = make_iso(d, self.FILES, "-J")
            with iso9660.Image(iso) as img:
                names = [e["path"] for e in iso9660.walk(img) if not e["dir"]]
        self.assertTrue(all(n == n.upper() for n in names), names)

    def test_joliet_names(self):
        with tempfile.TemporaryDirectory() as d:
            iso = make_iso(d, self.FILES, "-J")
            with iso9660.Image(iso) as img:
                names = sorted(e["path"] for e in iso9660.walk(img, names="best") if not e["dir"])
        self.assertEqual(names, ["\\Setup Program.exe", "\\data\\Level One.dat"])

    def test_rock_ridge_names(self):
        with tempfile.TemporaryDirectory() as d:
            iso = make_iso(d, self.FILES, "-R")
            with iso9660.Image(iso) as img:
                names = sorted(e["path"] for e in iso9660.walk(img, names="best") if not e["dir"])
        self.assertEqual(names, ["\\Setup Program.exe", "\\data\\Level One.dat"])

    def test_installers_use_the_long_names(self):
        with tempfile.TemporaryDirectory() as d:
            iso = make_iso(d, self.FILES, "-J")
            self.assertEqual(mountplay.installers(iso), ["Setup Program.exe"])


class LinuxDiscTests(unittest.TestCase):
    def test_loki_style_disc_is_linux(self):
        with tempfile.TemporaryDirectory() as d:
            iso = make_iso(d, [("setup.sh", b"#!/bin/sh\n", 0o755), ("setup.data/bin/x86/setup", b"\x7fELF", 0o755),
                               ("data.tar.gz", b"x", 0o644)], "-R")
            self.assertEqual(mountplay.disc_platform(iso)["platform"], "linux")

    def test_windows_disc_is_not(self):
        with tempfile.TemporaryDirectory() as d:
            iso = make_iso(d, [("SETUP.EXE", b"MZ", 0o644), ("AUTORUN.INF", b"[autorun]\nopen=SETUP.EXE\n", 0o644)], "-J")
            self.assertEqual(mountplay.disc_platform(iso)["platform"], "windows")

    def test_hybrid_disc_has_both(self):
        with tempfile.TemporaryDirectory() as d:
            iso = make_iso(d, [("SETUP.EXE", b"MZ", 0o644), ("setup.sh", b"#!/bin/sh\n", 0o755)], "-J", "-R")
            p = mountplay.disc_platform(iso)
            self.assertEqual(p["platform"], "windows")
            self.assertTrue(p["linux"])
            self.assertEqual(p["linux_setup"], "setup.sh")


if __name__ == "__main__":
    unittest.main()
