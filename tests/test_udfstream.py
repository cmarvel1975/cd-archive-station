import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from udf import Extent, UDFFile
from udfstream import UDFFileStream, UDFStreamError


class FakeDrive:
    def __init__(self, blocks):
        self.blocks = blocks
        self.calls = []

    def read_blocks(self, lba, count, decrypt=True, seek_flags=0):
        self.calls.append((lba, count, decrypt, seek_flags))
        return b"".join(self.blocks[lba:lba + count])


class UDFStreamTests(unittest.TestCase):
    def test_reads_across_multiple_extents_and_partial_blocks(self):
        blocks = [bytes([i]) * 2048 for i in range(10)]
        drive = FakeDrive(blocks)
        entry = UDFFile("V/FILE.VOB", 3000, (Extent(2, 1500), Extent(7, 1500)), 5)
        stream = UDFFileStream(drive, entry, decrypt=True, chunk_blocks=2)
        got = stream.read_at(1000, 1900)
        self.assertEqual(got, blocks[2][1000:1500] + blocks[7][:1400])
        self.assertEqual(len(got), 1900)
        self.assertTrue(all(call[2] for call in drive.calls))

    def test_read_at_clamps_to_file_size(self):
        drive = FakeDrive([b"x" * 2048 for _ in range(3)])
        entry = UDFFile("x", 2048, (Extent(1, 2048),), 5)
        self.assertEqual(len(UDFFileStream(drive, entry).read_at(1000, 9000)), 1048)

    def test_extent_shortfall_is_rejected(self):
        entry = UDFFile("x", 2049, (Extent(1, 2048),), 5)
        with self.assertRaisesRegex(Exception, "cover"):
            UDFFileStream(FakeDrive([]), entry)

    def test_iter_chunks_yields_exact_file_length(self):
        drive = FakeDrive([bytes([i]) * 2048 for i in range(4)])
        entry = UDFFile("x", 5000, (Extent(0, 5000),), 5)
        data = b"".join(UDFFileStream(drive, entry).iter_chunks(2048))
        self.assertEqual(len(data), 5000)
        self.assertEqual(data[:2048], bytes([0]) * 2048)
        self.assertEqual(data[-904:], bytes([2]) * 904)

    def test_write_to_is_atomic_and_exact(self):
        drive = FakeDrive([b"a" * 2048, b"b" * 2048])
        entry = UDFFile("x", 3000, (Extent(0, 3000),), 5)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "out.vob")
            self.assertEqual(UDFFileStream(drive, entry).write_to(path), 3000)
            self.assertEqual(os.path.getsize(path), 3000)
            self.assertFalse(os.path.exists(path + ".part"))

    def test_failed_read_does_not_leave_partial_as_completed_file(self):
        class Broken(FakeDrive):
            def read_blocks(self, *args, **kwargs):
                raise OSError("read failed")
        entry = UDFFile("x", 2048, (Extent(0, 2048),), 5)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "out.vob")
            with self.assertRaises(OSError):
                UDFFileStream(Broken([]), entry).write_to(path)
            self.assertFalse(os.path.exists(path))
            self.assertFalse(os.path.exists(path + ".part"))


if __name__ == "__main__":
    unittest.main()
