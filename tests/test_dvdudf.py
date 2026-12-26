import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from dvdudf import DvdUdfSource, DvdUdfError
from udf import UDFFile, Extent


class FakeDrive:
    def __init__(self, library_path=None):
        self.library_path = library_path
        self.calls = []
        self.opened = False
        self.closed = False

    def open(self, device):
        self.opened = True
        self.device = device

    def read_blocks(self, lba, count, decrypt=True, seek_flags=0):
        self.calls.append((lba, count, decrypt, seek_flags))
        return b"\\0" * (count * 2048)

    def close(self):
        self.closed = True


class FakeVolume:
    def __init__(self, reader):
        self.reader = reader
        self.files = {}
        self.scanned = False

    def scan(self):
        self.scanned = True
        self.reader(256, 1)
        self.files["VIDEO_TS/VTS_01_1.VOB"] = UDFFile(
            "VIDEO_TS/VTS_01_1.VOB", 4096, (Extent(1000, 4096),), 5
        )

    def find_file(self, path):
        wanted = path.replace("\\\\", "/").strip("/").casefold()
        return next((v for k, v in self.files.items() if k.casefold() == wanted), None)


class DvdUdfSourceTests(unittest.TestCase):
    def test_metadata_scan_uses_plain_no_key_reads(self):
        drive = FakeDrive()
        source = DvdUdfSource("F:", drive_factory=lambda path: drive)
        source.open()
        self.assertTrue(drive.opened)
        self.assertTrue(drive.calls)
        self.assertTrue(all(not decrypt and flags == 0 for _, _, decrypt, flags in drive.calls))
        source.close()
        self.assertTrue(drive.closed)

    def test_vob_stream_uses_decryption_key_flags(self):
        drive = FakeDrive()
        source = DvdUdfSource("F:", drive_factory=lambda path: drive)
        source.open()
        # Replace the real scanner with a deterministic mapped volume.
        from dvdudf import UDFVolume
        source.volume = FakeVolume(lambda lba, count: drive.read_blocks(
            lba, count, decrypt=False, seek_flags=0
        ))
        stream = source.open_vob("video_ts\\vts_01_1.vob")
        self.assertIsNotNone(stream)
        stream.read_at(0, 2048)
        self.assertEqual(drive.calls[-1], (1000, 1, True, 2))
        source.close()

    def test_non_vob_is_not_exposed_as_decrypted_stream(self):
        drive = FakeDrive()
        source = DvdUdfSource("F:", drive_factory=lambda path: drive)
        source.open()
        from dvdudf import UDFVolume
        source.volume = FakeVolume(lambda lba, count: drive.read_blocks(lba, count, decrypt=False))
        source.volume.files["VIDEO_TS/VIDEO_TS.IFO"] = UDFFile(
            "VIDEO_TS/VIDEO_TS.IFO", 2048, (Extent(900, 2048),), 5
        )
        with self.assertRaisesRegex(DvdUdfError, "restricted to VOB"):
            source.open_vob("VIDEO_TS/VIDEO_TS.IFO")
        source.close()

    def test_missing_mapping_returns_none(self):
        drive = FakeDrive()
        source = DvdUdfSource("F:", drive_factory=lambda path: drive)
        source.open()
        from dvdudf import UDFVolume
        source.volume = FakeVolume(lambda lba, count: drive.read_blocks(lba, count, decrypt=False))
        self.assertIsNone(source.open_vob("VIDEO_TS/MISSING.VOB"))
        source.close()

    def test_scan_failure_closes_native_handle(self):
        class BrokenVolume:
            def __init__(self, reader):
                pass
            def scan(self):
                raise OSError("bad media")
        import dvdudf
        original = dvdudf.UDFVolume
        try:
            dvdudf.UDFVolume = BrokenVolume
            drive = FakeDrive()
            source = DvdUdfSource("F:", drive_factory=lambda path: drive)
            with self.assertRaisesRegex(DvdUdfError, "bad media"):
                source.open()
            self.assertTrue(drive.closed)
        finally:
            dvdudf.UDFVolume = original


if __name__ == "__main__":
    unittest.main()
