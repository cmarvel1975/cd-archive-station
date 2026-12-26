"""Optional ctypes binding for the system-provided VideoLAN libdvdcss library.

This module deliberately does not bundle or download native binaries. It exposes
2048-byte logical-block reads from a DVD device; callers must supply verified
DVD logical block addresses and must record whether blocks were read decrypted.
"""
from __future__ import annotations

import ctypes
import os
import sys
import threading
from pathlib import Path
from typing import Optional


BLOCK_SIZE = 2048
SEEK_NOFLAGS = 0
SEEK_MPEG = 1 << 0
SEEK_KEY = 1 << 1
READ_NOFLAGS = 0
READ_DECRYPT = 1 << 0


class DvdCssError(RuntimeError):
    """A libdvdcss load, open, seek, or read operation failed."""


def _library_candidates(explicit: Optional[str] = None):
    configured = explicit or os.environ.get("CDARCHIVE_LIBDVDCSS")
    if configured:
        yield configured
    if sys.platform == "win32":
        yield "libdvdcss-2.dll"
        yield "dvdcss2.dll"
    elif sys.platform == "darwin":
        yield "libdvdcss.2.dylib"
        yield "libdvdcss.dylib"
    else:
        yield "libdvdcss.so.2"
        yield "libdvdcss.so"


class LibDvdCss:
    """Small, lazy-loaded ctypes wrapper around the stable libdvdcss C API.

    The caller owns the library installation and chooses the optical device.
    No native library is loaded until open() is called.
    """

    def __init__(self, library_path: Optional[str] = None, loader=None):
        self.library_path = library_path
        self._loader = loader or ctypes.CDLL
        self._library = None
        self._handle = ctypes.c_void_p()
        self._device = None
        self._io_lock = threading.RLock()
        self._bind_functions()

    def _bind_functions(self):
        errors = []
        for candidate in _library_candidates(self.library_path):
            try:
                library = self._loader(str(candidate))
                self._library = library
                self.library_path = str(candidate)
                break
            except (OSError, TypeError) as exc:
                errors.append(f"{candidate}: {exc}")
        if self._library is None:
            detail = "; ".join(errors) or "no candidate library names"
            raise DvdCssError("Could not load libdvdcss. Install it separately or set "
                              "CDARCHIVE_LIBDVDCSS to its full path. " + detail)

        required = ("dvdcss_open", "dvdcss_close", "dvdcss_seek", "dvdcss_read", "dvdcss_error")
        missing = [name for name in required if not hasattr(self._library, name)]
        if missing:
            raise DvdCssError("The selected library is missing required libdvdcss symbols: "
                              + ", ".join(missing))

        self._library.dvdcss_open.argtypes = [ctypes.c_char_p]
        self._library.dvdcss_open.restype = ctypes.c_void_p
        self._library.dvdcss_close.argtypes = [ctypes.c_void_p]
        self._library.dvdcss_close.restype = ctypes.c_int
        self._library.dvdcss_seek.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
        self._library.dvdcss_seek.restype = ctypes.c_int
        self._library.dvdcss_read.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                               ctypes.c_int, ctypes.c_int]
        self._library.dvdcss_read.restype = ctypes.c_int
        self._library.dvdcss_error.argtypes = [ctypes.c_void_p]
        self._library.dvdcss_error.restype = ctypes.c_char_p
        if hasattr(self._library, "dvdcss_is_scrambled"):
            self._library.dvdcss_is_scrambled.argtypes = [ctypes.c_void_p]
            self._library.dvdcss_is_scrambled.restype = ctypes.c_int

    @property
    def is_open(self):
        return bool(self._handle.value)

    @property
    def device(self):
        return self._device

    def _error(self, operation):
        try:
            message = self._library.dvdcss_error(self._handle)
            if message:
                message = message.decode("utf-8", "replace")
        except Exception:
            message = ""
        return DvdCssError(f"libdvdcss {operation} failed"
                           + (f": {message}" if message else ""))

    def open(self, device):
        if self.is_open:
            raise DvdCssError("A DVD device is already open")
        target = os.fsencode(os.fspath(device))
        with self._io_lock:
            handle = self._library.dvdcss_open(target)
        if not handle:
            self._handle = ctypes.c_void_p()
            raise DvdCssError(f"libdvdcss could not open DVD device {os.fspath(device)!r}")
        self._handle = ctypes.c_void_p(handle)
        self._device = os.fspath(device)
        return self

    def is_scrambled(self):
        if not self.is_open:
            raise DvdCssError("DVD device is not open")
        if not hasattr(self._library, "dvdcss_is_scrambled"):
            return None
        with self._io_lock:
            return bool(self._library.dvdcss_is_scrambled(self._handle))

    def seek(self, lba, flags=SEEK_NOFLAGS):
        if not self.is_open:
            raise DvdCssError("DVD device is not open")
        if not isinstance(lba, int) or lba < 0:
            raise ValueError("lba must be a non-negative integer")
        if lba > 0x7FFFFFFF:
            raise ValueError("lba exceeds the libdvdcss signed 32-bit block limit")
        with self._io_lock:
            result = self._library.dvdcss_seek(self._handle, lba, flags)
        if result < 0:
            raise self._error("seek")
        return result

    def read_blocks(self, lba, count, decrypt=True, seek_flags=SEEK_KEY):
        if not self.is_open:
            raise DvdCssError("DVD device is not open")
        if not isinstance(count, int) or count < 1:
            raise ValueError("count must be a positive integer")
        if count > 0x7FFFFFFF // BLOCK_SIZE:
            raise ValueError("requested block count is too large")
        with self._io_lock:
            position = self.seek(lba, seek_flags)
            if position != lba:
                raise DvdCssError(f"libdvdcss seek landed at block {position}, expected {lba}")
            buffer = ctypes.create_string_buffer(count * BLOCK_SIZE)
            flags = READ_DECRYPT if decrypt else READ_NOFLAGS
            result = self._library.dvdcss_read(self._handle, buffer, count, flags)
        if result < 0:
            raise self._error("read")
        if result != count:
            raise DvdCssError(f"libdvdcss returned a short read: {result} of {count} blocks")
        return buffer.raw

    def close(self):
        with self._io_lock:
            if self.is_open:
                handle, self._handle = self._handle, ctypes.c_void_p()
                self._device = None
                result = self._library.dvdcss_close(handle)
                if result < 0:
                    raise DvdCssError("libdvdcss close failed")

    def __enter__(self):
        if not self.is_open:
            raise DvdCssError("Call open(device) before entering the context")
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()

