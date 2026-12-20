"""PAR2 recovery files: made after a read, repair a damaged saved file, never accept a wrong repair."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import fixity  # noqa: E402
import recovery  # noqa: E402


def saved_disc(root, pkg, files):
    d = os.path.join(root, pkg, "Disc_01")
    os.makedirs(d)
    with open(os.path.join(d, f"{pkg}_Disc_01.hashes.txt"), "w") as m:
        m.write(f"# {pkg}\n")
        for name, data in files.items():
            open(os.path.join(d, name), "wb").write(data)
            m.write(f"{name} | {len(data)} | 0 | x | x | {hashlib.sha256(data).hexdigest()}\n")
    return d


class FakePar2:
    """Stands in for par2: 'create' keeps a pristine copy of every file inside the .vol file (as JSON),
    'verify'/'repair' compare with it. broken=True makes repair write wrong bytes."""

    def __init__(self, broken=False):
        self.broken = broken
        self.calls = []

    def __call__(self, cmd, cwd, **kw):
        self.calls.append(cmd)
        op = cmd[1]
        if op == "create":
            idx = cmd[cmd.index("--") + 1]
            names = cmd[cmd.index("--") + 2:]
            store = {n: open(os.path.join(cwd, n), "rb").read().hex() for n in names}
            open(os.path.join(cwd, idx), "w").write(json.dumps(names))
            open(os.path.join(cwd, idx[:-5] + ".vol00+10.par2"), "w").write(json.dumps(store))
            return subprocess.CompletedProcess(cmd, 0, "Done", "")
        idx = cmd[-1]
        store = json.load(open(os.path.join(cwd, idx[:-5] + ".vol00+10.par2")))
        bad = [n for n, h in store.items() if not os.path.exists(os.path.join(cwd, n))
               or open(os.path.join(cwd, n), "rb").read().hex() != h]
        if op == "verify":
            return subprocess.CompletedProcess(cmd, 1 if bad else 0, "", "")
        for n in bad:
            p = os.path.join(cwd, n)
            if os.path.exists(p):
                os.replace(p, p + ".1")
            open(p, "wb").write(b"wrong" if self.broken else bytes.fromhex(store[n]))
        return subprocess.CompletedProcess(cmd, 0, "Repair complete", "")


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.lib = self.t.name
        self.orig = os.path.join(self.lib, "original")
        self.d = saved_disc(self.orig, "Malkari", {"Malkari_Disc_01 (Track 01).bin": b"x" * 9000,
                                                   "Malkari_Disc_01.cue": b"FILE ...", "Malkari_Disc_01.iso": b"i" * 4096})

    def tearDown(self):
        self.t.cleanup()

    def test_create_covers_the_listed_files_only(self):
        open(os.path.join(self.d, "READ_REPORT.md"), "w").write("not a master file")
        par = FakePar2()
        res = recovery.create(self.d, "Malkari_Disc_01", "par2", 5, run=par)
        self.assertTrue(res["made"])
        cmd = par.calls[0]
        self.assertIn("-r5", cmd)
        self.assertEqual(sorted(cmd[cmd.index("--") + 2:]), sorted(recovery.master_files(self.d)))
        self.assertNotIn("READ_REPORT.md", cmd)
        self.assertTrue(recovery.has(self.d))
        self.assertIn("recovery files made", res["note"])

    def test_off_and_no_manifest(self):
        self.assertFalse(recovery.create(self.d, "Malkari_Disc_01", "par2", 0, run=FakePar2())["made"])
        empty = os.path.join(self.lib, "empty")
        os.makedirs(empty)
        self.assertFalse(recovery.create(empty, "x", "par2", 5, run=FakePar2())["made"])

    def test_failed_create_is_reported(self):
        def fail(cmd, cwd, **kw):
            return subprocess.CompletedProcess(cmd, 3, "", "not enough space")
        res = recovery.create(self.d, "Malkari_Disc_01", "par2", 5, run=fail)
        self.assertFalse(res["made"])
        self.assertIn("not enough space", res["note"])

    def test_bit_rot_repaired_and_damaged_copy_removed(self):
        par = FakePar2()
        recovery.create(self.d, "Malkari_Disc_01", "par2", 5, run=par)
        bin_ = os.path.join(self.d, "Malkari_Disc_01 (Track 01).bin")
        data = bytearray(open(bin_, "rb").read())
        data[100] ^= 0xFF
        open(bin_, "wb").write(data)
        res = fixity.check([self.orig])
        disc = res["discs"][0]
        self.assertFalse(disc["ok"])
        self.assertTrue(disc["recovery"])
        self.assertEqual(recovery.verify(self.d, "par2", run=par)[0], "repairable")
        rr = recovery.repair(self.d, "par2", run=par)
        self.assertEqual(rr["state"], "repaired")
        self.assertEqual(rr["repaired"], ["Malkari_Disc_01 (Track 01).bin"])
        self.assertFalse(os.path.exists(bin_ + ".1"))
        self.assertTrue(fixity.check([self.orig])["discs"][0]["ok"])

    def test_missing_file_rebuilt(self):
        par = FakePar2()
        recovery.create(self.d, "Malkari_Disc_01", "par2", 5, run=par)
        os.remove(os.path.join(self.d, "Malkari_Disc_01.iso"))
        rr = recovery.repair(self.d, "par2", run=par)
        self.assertEqual(rr["repaired"], ["Malkari_Disc_01.iso"])

    def test_wrong_repair_is_not_accepted(self):
        par = FakePar2()
        recovery.create(self.d, "Malkari_Disc_01", "par2", 5, run=par)
        iso = os.path.join(self.d, "Malkari_Disc_01.iso")
        open(iso, "wb").write(b"j" * 4096)
        rr = recovery.repair(self.d, "par2", run=FakePar2(broken=True))
        self.assertEqual(rr["still_bad"], ["Malkari_Disc_01.iso"])
        self.assertNotEqual(rr["state"], "repaired")
        self.assertTrue(os.path.exists(iso + ".1"))          # the damaged copy is kept when the repair is wrong

    def test_nothing_to_repair(self):
        recovery.create(self.d, "Malkari_Disc_01", "par2", 5, run=FakePar2())
        self.assertEqual(recovery.repair(self.d, "par2", run=FakePar2())["state"], "ok")

    def test_health_report_mentions_recovery(self):
        recovery.create(self.d, "Malkari_Disc_01", "par2", 5, run=FakePar2())
        open(os.path.join(self.d, "Malkari_Disc_01.cue"), "wb").write(b"changed")
        fixity.save(self.lib, fixity.check([self.orig]))
        md = open(os.path.join(self.lib, "LIBRARY_HEALTH.md")).read()
        self.assertIn("recovery files: can be repaired", md)
        self.assertEqual(fixity.last(self.lib)["repairable"], 1)


@unittest.skipUnless(shutil.which("par2"), "par2 not installed")
class RealPar2Tests(unittest.TestCase):
    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as t:
            d = saved_disc(t, "G", {"g.bin": os.urandom(200000)})
            self.assertTrue(recovery.create(d, "G_Disc_01", shutil.which("par2"), 10)["made"])
            p = os.path.join(d, "g.bin")
            b = bytearray(open(p, "rb").read())
            b[5000:5100] = b"\0" * 100
            open(p, "wb").write(b)
            self.assertEqual(recovery.repair(d, shutil.which("par2"))["state"], "repaired")


if __name__ == "__main__":
    unittest.main()
