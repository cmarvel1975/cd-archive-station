"""Library health check: saved files are compared with the checksums written when the disc was read."""
import datetime
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import fixity  # noqa: E402


def saved_disc(root, pkg, files):
    d = os.path.join(root, pkg, "Disc_01")
    os.makedirs(d)
    with open(os.path.join(d, f"{pkg}_Disc_01.hashes.txt"), "w") as m:
        m.write(f"# {pkg}\n# file | size | crc32 | md5 | sha1 | sha256\n")
        for name, data in files.items():
            open(os.path.join(d, name), "wb").write(data)
            m.write(f"{name} | {len(data)} | 0 | x | x | {hashlib.sha256(data).hexdigest()}\n")
    return d


class FixityTests(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.lib = self.t.name
        self.orig = os.path.join(self.lib, "original")

    def tearDown(self):
        self.t.cleanup()

    def test_clean_library(self):
        saved_disc(self.orig, "Malkari", {"a.bin": b"x" * 5000, "a.cue": b"cue"})
        res = fixity.save(self.lib, fixity.check([self.orig]))
        self.assertEqual(res["damaged"], 0)
        self.assertEqual(res["counts"]["ok"], 2)
        self.assertIn("[!TIP]", open(os.path.join(self.lib, "LIBRARY_HEALTH.md")).read())

    def test_flipped_bit_missing_and_truncated(self):
        d = saved_disc(self.orig, "Mafia", {"t1.bin": b"\0" * 4096, "t2.bin": b"\1" * 100, "x.iso": b"iso" * 10})
        with open(os.path.join(d, "t1.bin"), "r+b") as f:
            f.seek(1000)
            f.write(b"\x01")                         # one flipped bit, same size
        os.remove(os.path.join(d, "t2.bin"))
        open(os.path.join(d, "x.iso"), "wb").write(b"iso")
        saved_disc(self.orig, "Good", {"g.bin": b"ok"})
        res = fixity.save(self.lib, fixity.check([self.orig]))
        states = {r["name"]: r["state"] for x in res["discs"] for r in x["files"]}
        self.assertEqual(states, {"t1.bin": "changed", "t2.bin": "missing", "x.iso": "size", "g.bin": "ok"})
        self.assertEqual(res["damaged"], 1)
        rep = open(os.path.join(self.lib, "LIBRARY_HEALTH.md")).read()
        self.assertIn("Mafia", rep)
        self.assertIn("[!WARNING]", rep)
        last = fixity.last(self.lib)
        self.assertEqual(last["damaged"], 1)
        self.assertFalse(last["due"])

    def test_quick_mode_checks_sizes_only(self):
        d = saved_disc(self.orig, "Q", {"a.bin": b"abcd"})
        open(os.path.join(d, "a.bin"), "wb").write(b"abcX")
        self.assertEqual(fixity.check([self.orig], quick=True)["counts"]["changed"], 0)
        self.assertEqual(fixity.check([self.orig])["counts"]["changed"], 1)

    def test_due_and_history(self):
        self.assertTrue(fixity.last(self.lib)["never"])
        saved_disc(self.orig, "H", {"a.bin": b"1"})
        old = datetime.datetime.now() - datetime.timedelta(days=200)
        fixity.save(self.lib, fixity.check([self.orig]), now=old)
        self.assertTrue(fixity.last(self.lib)["due"])
        fixity.save(self.lib, fixity.check([self.orig]))
        js = json.load(open(os.path.join(self.lib, fixity.STATE_FILE)))
        self.assertEqual(len(js["history"]), 2)


if __name__ == "__main__":
    unittest.main()
