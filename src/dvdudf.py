"""Optional UDF-backed DVD file access through a user-supplied libdvdcss runtime.

The mounted filesystem remains the source for ordinary files. This module provides
an explicit, provenance-friendly path for VOB data when Windows refuses encrypted
filesystem reads: metadata is read without decryption, while VOB extents are read
with libdvdcss key/decrypt flags. It never guesses LBAs from file offsets.
"""
from __future__ import annotations

import os

from dvdcss import LibDvdCss, SEEK_NOFLAGS
from udf import UDFVolume, UDFError
from udfstream import UDFFileStream


class DvdUdfError(RuntimeError):
    """The physical DVD could not be mapped to a safe UDF file extent."""


class DvdUdfSource:
    """Own a libdvdcss handle and a validated UDF path-to-extent map."""

    def __init__(self, device, library_path=None, drive_factory=LibDvdCss):
        self.device = os.fspath(device)
        self.library_path = library_path
        self.drive_factory = drive_factory
        self.drive = None
        self.volume = None

    @staticmethod
    def device_from_source(source):
        """Return a physical drive designator; mounted folders are deliberately excluded."""
        value = os.fspath(source)
        drive, tail = os.path.splitdrive(os.path.abspath(value))
        if os.name == "nt":
            if drive and tail in ("\\\\", "/", ""):
                return drive
            if len(value.rstrip("\\\\/")) == 2 and value[1] == ":":
                return value.rstrip("\\\\/")
            return None
        # Linux device paths are explicit (/dev/sr0); mount points are not raw devices.
        return value if value.startswith("/dev/") else None

    def open(self):
        if self.drive is not None or self.volume is not None:
            raise DvdUdfError("DVD UDF source is already open")
        try:
            # Loading is lazy: a missing optional DLL must never prevent ordinary DVD reads.
            self.drive = self.drive_factory(self.library_path)
            self.drive.open(self.device)
            self.volume = UDFVolume(
                lambda lba, count: self.drive.read_blocks(
                    lba, count, decrypt=False, seek_flags=SEEK_NOFLAGS
                )
            )
            self.volume.scan()
            return self
        except Exception as exc:
            drive, self.drive = self.drive, None
            self.volume = None
            try:
                if drive is not None:
                    drive.close()
            except Exception:
                pass
            raise DvdUdfError(f"Could not map DVD UDF extents on {self.device}: {exc}") from exc

    def find(self, relative_path):
        if self.volume is None:
            raise DvdUdfError("DVD UDF source is not open")
        entry = self.volume.find_file(relative_path)
        return entry

    def open_vob(self, relative_path, chunk_blocks=128):
        """Return a bounded-memory decrypted stream for a mapped VOB, or None if not mapped."""
        entry = self.find(relative_path)
        if entry is None:
            return None
        if not entry.path.lower().endswith(".vob"):
            raise DvdUdfError("Decrypted UDF access is restricted to VOB files")
        return UDFFileStream(self.drive, entry, decrypt=True, chunk_blocks=chunk_blocks)

    def close(self):
        drive, self.drive = self.drive, None
        self.volume = None
        if drive is not None:
            drive.close()

    def __enter__(self):
        return self if self.volume is not None else self.open()

    def __exit__(self, exc_type, exc, traceback):
        self.close()
