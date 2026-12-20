"""Mode page 01h read-retry control: lowered only inside protection areas, sent as a never-saved MODE SELECT,
put back afterwards, and restored at the next read if a run was stopped in the middle."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import deepread  # noqa: E402
import scsi  # noqa: E402


class FakePage01Drive(scsi.Drive):
    def __init__(self, cur=20, dft=20, changeable=0xFF):
        self.fd, self.h = None, None
        self.page = {0: cur, 1: changeable, 2: dft}
        self.selects = []

    def cmd(self, cdb, n=0, timeout=30, out=None):
        if cdb[0] == 0x5A:
            pc = cdb[2] >> 6
            page = bytes([0x81, 0x0A, 0x24, self.page[pc]]) + bytes(8)
            return bytes([0, len(page) + 6, 0, 0, 0, 0, 0, 0]) + page
        if cdb[0] == 0x55:
            assert cdb[1] == 0x10, "PF=1 and SP=0: the page must never be saved"
            assert out[8] == 0x01, "PS bit must be cleared"
            self.selects.append(out[11])
            self.page[0] = out[11]
            return b""
        raise AssertionError(cdb)

    def close(self):
        pass


class ReadRetries(unittest.TestCase):
    def test_set_and_put_back(self):
        d = FakePage01Drive()
        self.assertEqual(d.read_retries(), (20, 20, True))
        self.assertEqual(d.set_read_retries(1), 20)
        self.assertEqual(d.read_retries()[0], 1)
        d.set_read_retries(20)
        self.assertEqual(d.selects, [1, 20])

    def test_unchangeable_page_is_left_alone(self):
        d = FakePage01Drive(changeable=0)
        self.assertIsNone(d.set_read_retries(1))
        self.assertEqual(d.selects, [])

    def test_drive_without_page(self):
        d = FakePage01Drive()
        d.cmd = lambda *a, **k: (_ for _ in ()).throw(scsi.ScsiError("ILLEGAL REQUEST", 5, 0x24, 0))
        self.assertIsNone(d.read_retries())
        self.assertIsNone(d.set_read_retries(1))

    def test_leftover_low_retries_are_restored(self):
        d = FakePage01Drive(cur=1, dft=20)
        deepread._restore_retries(d)
        self.assertEqual(d.page[0], 20)

    def test_read_areas_restores_after_an_error(self):
        d = FakePage01Drive()
        r = deepread.DataReader.__new__(deepread.DataReader)
        if r is None:
            self.skipTest("reader class name changed")
        r.d, r.areas = d, [(10, 20)]

        class Map:
            phase = deadline = None
        r.map = Map()
        d.set_speed = lambda s: None
        r.read_area = lambda a, b, dl: (_ for _ in ()).throw(RuntimeError("drive unplugged"))
        with self.assertRaises(RuntimeError):
            r.read_areas(60)
        self.assertEqual(d.selects, [deepread.PROTECTION_RETRIES, 20])


if __name__ == "__main__":
    unittest.main()
