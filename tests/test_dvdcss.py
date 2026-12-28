"""Unit tests for the optional libdvdcss ctypes adapter."""
import ctypes
import sys
from pathlib import Path
from unittest import TestCase

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import dvdcss


class Function:
    def __init__(self, callback):
        self.callback = callback
        self.argtypes = None
        self.restype = None

    def __call__(self, *args):
        return self.callback(*args)


class FakeLibrary:
    def __init__(self):
        self.last_flags = None
        self.closed = False
        self.dvdcss_open = Function(lambda path: 1234)
        self.dvdcss_close = Function(self.close)
        self.dvdcss_seek = Function(lambda handle, lba, flags: lba)
        self.dvdcss_read = Function(self.read)
        self.dvdcss_error = Function(lambda handle: b"fake failure")
        self.dvdcss_is_scrambled = Function(lambda handle: 1)

    def close(self, handle):
        self.closed = True
        return 0

    def read(self, handle, buffer, count, flags):
        self.last_flags = flags
        ctypes.memmove(buffer, b"X" * (count * dvdcss.BLOCK_SIZE), count * dvdcss.BLOCK_SIZE)
        return count


class DvdCssTests(TestCase):
    def setUp(self):
        self.library = FakeLibrary()
        self.reader = dvdcss.LibDvdCss("fake-libdvdcss", loader=lambda _: self.library)

    def test_open_read_decrypted_blocks_and_close(self):
        self.reader.open("D:")
        self.assertTrue(self.reader.is_open)
        self.assertTrue(self.reader.is_scrambled())
        data = self.reader.read_blocks(32, 2, decrypt=True)
        self.assertEqual(data, b"X" * 4096)
        self.assertEqual(self.library.last_flags, dvdcss.READ_DECRYPT)
        self.reader.close()
        self.assertTrue(self.library.closed)
        self.assertFalse(self.reader.is_open)

    def test_plain_read_uses_no_decrypt_flag(self):
        self.reader.open("/dev/sr0")
        self.reader.read_blocks(16, 1, decrypt=False, seek_flags=dvdcss.SEEK_NOFLAGS)
        self.assertEqual(self.library.last_flags, dvdcss.READ_NOFLAGS)

    def test_short_read_fails_closed(self):
        self.reader.open("D:")
        self.library.dvdcss_read = Function(lambda handle, buffer, count, flags: count - 1)
        with self.assertRaisesRegex(dvdcss.DvdCssError, "short read"):
            self.reader.read_blocks(0, 2)

    def test_seek_failure_reports_native_error(self):
        self.reader.open("D:")
        self.library.dvdcss_seek = Function(lambda handle, lba, flags: -1)
        with self.assertRaisesRegex(dvdcss.DvdCssError, "fake failure"):
            self.reader.read_blocks(1, 1)

    def test_invalid_ranges_are_rejected(self):
        self.reader.open("D:")
        with self.assertRaises(ValueError):
            self.reader.read_blocks(-1, 1)
        with self.assertRaises(ValueError):
            self.reader.read_blocks(0, 0)

    def test_context_manager_closes_handle(self):
        self.reader.open("D:")
        with self.reader as active:
            self.assertIs(active, self.reader)
        self.assertTrue(self.library.closed)

    def test_native_library_is_loaded_only_when_device_is_opened(self):
        calls = []
        reader = dvdcss.LibDvdCss("fake-libdvdcss", loader=lambda _: calls.append("loaded") or self.library)
        self.assertEqual(calls, [])
        reader.open("D:")
        self.assertEqual(calls, ["loaded"])
        reader.close()

    def test_missing_native_symbols_are_rejected_when_opening(self):
        class Incomplete:
            dvdcss_open = object()
        reader = dvdcss.LibDvdCss("bad", loader=lambda _: Incomplete())
        with self.assertRaisesRegex(dvdcss.DvdCssError, "missing required"):
            reader.open("D:")
