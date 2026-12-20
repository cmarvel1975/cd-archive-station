import os
import shutil
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import chdcopy  # noqa: E402


def _disc(d):
    open(os.path.join(d, "g (Track 1).bin"), "wb").write(os.urandom(2352 * 300))
    open(os.path.join(d, "g (Track 2).bin"), "wb").write(os.urandom(2352 * 400))
    open(os.path.join(d, "g.cue"), "w").write(
        'FILE "g (Track 1).bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n'
        'FILE "g (Track 2).bin" BINARY\n  TRACK 02 AUDIO\n    INDEX 00 00:00:00\n    INDEX 01 00:02:00\n')


class ChdCopy(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        _disc(self.d)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_cue_files_in_order(self):
        self.assertEqual([os.path.basename(p) for p in chdcopy.cue_files(os.path.join(self.d, "g.cue"))],
                         ["g (Track 1).bin", "g (Track 2).bin"])

    def test_no_cue(self):
        os.remove(os.path.join(self.d, "g.cue"))
        self.assertFalse(chdcopy.make(self.d, "g", "chdman", progress=lambda m: None)["made"])

    def _fake(self, body):
        p = os.path.join(self.d, "fakechdman")
        open(p, "w").write("#!/bin/sh\n" + body)
        os.chmod(p, os.stat(p).st_mode | stat.S_IEXEC)
        return p

    @unittest.skipIf(os.name == "nt", "shell script stand-in")
    def test_roundtrip_mismatch_deletes_chd(self):
        # createcd writes something, verify passes, extractcd unpacks different bytes: the CHD must not stay
        fake = self._fake('''
case "$1" in
 createcd) out=$5; echo x > "$out";;
 verify) exit 0;;
 extractcd) cue=$5; bin=$7; head -c 1000 /dev/urandom > "$bin"; printf 'FILE "x.bin" BINARY\\n' > "$cue";;
esac
''')
        r = chdcopy.make(self.d, "g", fake, progress=lambda m: None)
        self.assertFalse(r["made"])
        self.assertIn("differs", r["note"])
        self.assertFalse(os.path.exists(os.path.join(self.d, "g.chd")))
        self.assertFalse(os.path.exists(os.path.join(self.d, "g.chd.part")))
        self.assertEqual([f for f in os.listdir(self.d) if f.startswith("chd-")], [])

    @unittest.skipIf(os.name == "nt", "shell script stand-in")
    def test_verify_failure_deletes_chd(self):
        fake = self._fake('case "$1" in createcd) echo x > "$5";; verify) echo bad >&2; exit 1;; esac\n')
        r = chdcopy.make(self.d, "g", fake, progress=lambda m: None)
        self.assertFalse(r["made"])
        self.assertFalse(os.path.exists(os.path.join(self.d, "g.chd")))

    @unittest.skipUnless(shutil.which("chdman"), "chdman not installed")
    def test_real_chdman_roundtrip(self):
        r = chdcopy.make(self.d, "g", shutil.which("chdman"), progress=lambda m: None)
        self.assertTrue(r["made"], r["note"])
        self.assertEqual(r["master_sha1"], r["roundtrip_sha1"])
        self.assertTrue(chdcopy.has(self.d, "g"))
        self.assertTrue(os.path.exists(os.path.join(self.d, "g.chd.json")))


if __name__ == "__main__":
    unittest.main()
