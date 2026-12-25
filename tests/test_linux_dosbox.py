"""Linux DOSBox: the pinned DOSBox Staging 0.83.1 build (checked against its SHA-256) on every distribution,
since Ubuntu and Debian only offer the old 0.74 and Fedora 0.82 (no MDS images, older CD audio)."""
import hashlib
import io
import os
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import hostos  # noqa: E402
import tools  # noqa: E402


def fake_tarball():
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:xz") as t:
        for name, data, mode in (("dosbox-staging-linux-x86_64-0.83.1-8888e/dosbox", b"#!/bin/sh\necho hi\n", 0o755),
                                 ("dosbox-staging-linux-x86_64-0.83.1-8888e/lib/libx.so.0", b"lib", 0o644),
                                 ("../evil", b"x", 0o644)):
            ti = tarfile.TarInfo(name)
            ti.size, ti.mode = len(data), mode
            t.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


class DosboxLinuxTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = [patch.object(hostos, "LINUX", True), patch.object(tools, "TOOLS", self.tmp.name)]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()
        self.tmp.cleanup()

    def test_download_is_checked_and_unpacked_safely(self):
        data = fake_tarball()
        spec = dict(tools.DOSBOX_LINUX, sha256=hashlib.sha256(data).hexdigest())
        with patch.object(tools, "DOSBOX_LINUX", spec), patch.object(tools, "_get", return_value=data):
            exe = tools.dosbox_download_linux()
        self.assertEqual(os.path.basename(exe), "dosbox")
        self.assertTrue(os.access(exe, os.X_OK))
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "evil")))
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(self.tmp.name), "evil")))
        self.assertEqual(tools.dosbox_bundled(), exe)

    def test_wrong_checksum_installs_nothing(self):
        with patch.object(tools, "_get", return_value=fake_tarball()):
            with self.assertRaises(RuntimeError):
                tools.dosbox_download_linux()
        self.assertIsNone(tools.dosbox_bundled())

    def test_pinned_release(self):
        self.assertEqual(tools.DOSBOX_LINUX["sha256"],
                         "3c7c925e28a5c88ae9f9f1a315ad07d91176b135fbe5f6f240eeee148ed176b0")
        self.assertIn("/v0.83.1/", tools.DOSBOX_LINUX["url"])

    def test_bundled_build_wins_over_the_system_one(self):
        d = os.path.join(self.tmp.name, "dosbox", "dosbox-staging-linux-x86_64-0.83.1-8888e")
        os.makedirs(d)
        open(os.path.join(d, "dosbox"), "w").close()
        os.chmod(os.path.join(d, "dosbox"), 0o755)
        with patch.object(tools, "system_tool", return_value="/usr/bin/dosbox"):
            self.assertEqual(tools.dosbox(), os.path.join(d, "dosbox"))

    def test_old_system_dosbox_is_flagged(self):
        with patch.object(tools, "system_tool", lambda *n: "/usr/bin/dosbox" if "dosbox" in n else None), \
                patch.object(tools, "tool_version", return_value=(0, 74)):
            st = tools.status()
        self.assertTrue(st["dosbox"])
        self.assertTrue(st["dosbox_old"])

    def test_version_parse(self):
        self.assertEqual(tools.parse_dosbox_version("dosbox-staging, version 0.83.1 (8888e)"), (0, 83))
        self.assertEqual(tools.parse_dosbox_version("DOSBox version 0.74-3"), (0, 74))
        self.assertIsNone(tools.parse_dosbox_version("nonsense"))


if __name__ == "__main__":
    unittest.main()
