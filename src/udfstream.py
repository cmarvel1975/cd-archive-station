"""Bounded-memory streaming reads of mapped UDF files through libdvdcss.

The adapter serializes access to libdvdcss's seek/read handle and never materializes a
whole VOB in memory. A failed read raises; callers must record the incomplete file
rather than treating missing encrypted sectors as a successful original.
"""
from __future__ import annotations

import os
import threading

from dvdcss import BLOCK_SIZE, LibDvdCss, SEEK_KEY
from udf import UDFFile, UDFError


class UDFStreamError(RuntimeError):
    """A mapped UDF file could not be read completely."""


class UDFFileStream:
    def __init__(self, drive: LibDvdCss, entry: UDFFile, decrypt=True, chunk_blocks=128):
        if not isinstance(entry, UDFFile):
            raise TypeError("entry must be a UDFFile")
        if not isinstance(chunk_blocks, int) or not 1 <= chunk_blocks <= 2048:
            raise ValueError("chunk_blocks must be between 1 and 2048")
        if sum(extent.length for extent in entry.extents) < entry.size:
            raise UDFError("UDF extents do not cover the file size")
        self.drive = drive
        self.entry = entry
        self.decrypt = bool(decrypt)
        self.chunk_blocks = chunk_blocks
        self._lock = threading.RLock()

    def read_at(self, offset, length):
        if not isinstance(offset, int) or not isinstance(length, int) or offset < 0 or length < 0:
            raise ValueError("offset and length must be non-negative integers")
        if offset >= self.entry.size or length == 0:
            return b""
        remaining = min(length, self.entry.size - offset)
        cursor = 0
        out = bytearray()
        for extent in self.entry.extents:
            extent_end = cursor + extent.length
            if offset >= extent_end:
                cursor = extent_end
                continue
            if offset + remaining <= cursor:
                break
            local = max(0, offset - cursor)
            available = min(extent.length - local, remaining)
            while available:
                block_index, in_block = divmod(local, BLOCK_SIZE)
                take = min(available, self.chunk_blocks * BLOCK_SIZE - in_block)
                blocks = (in_block + take + BLOCK_SIZE - 1) // BLOCK_SIZE
                lba = extent.lba + block_index
                with self._lock:
                    raw = self.drive.read_blocks(
                        lba, blocks, decrypt=self.decrypt,
                        seek_flags=SEEK_KEY if self.decrypt else 0,
                    )
                start = in_block
                piece = raw[start:start + take]
                if len(piece) != take:
                    raise UDFStreamError("libdvdcss returned insufficient bytes for mapped extent")
                out.extend(piece)
                local += take
                offset += take
                remaining -= take
                available -= take
            cursor = extent_end
            if remaining == 0:
                break
        if remaining:
            raise UDFStreamError(f"UDF extents ended with {remaining} byte(s) unread")
        return bytes(out)

    def iter_chunks(self, chunk_bytes=1024 * 1024):
        if not isinstance(chunk_bytes, int) or chunk_bytes < BLOCK_SIZE:
            raise ValueError("chunk_bytes must be at least one logical block")
        chunk_bytes = max(BLOCK_SIZE, (chunk_bytes // BLOCK_SIZE) * BLOCK_SIZE)
        offset = 0
        while offset < self.entry.size:
            count = min(chunk_bytes, self.entry.size - offset)
            data = self.read_at(offset, count)
            if len(data) != count:
                raise UDFStreamError(f"short UDF stream read at byte {offset}")
            yield data
            offset += count

    def write_to(self, destination, progress=None):
        """Write an exact-length decrypted access copy atomically; never zero-fill failed reads."""
        os.makedirs(os.path.dirname(os.path.abspath(destination)), exist_ok=True)
        partial = destination + ".part"
        written = 0
        try:
            with open(partial, "wb") as output:
                for chunk in self.iter_chunks():
                    output.write(chunk)
                    written += len(chunk)
                    if progress:
                        progress(len(chunk))
                output.flush()
                os.fsync(output.fileno())
            if written != self.entry.size or os.path.getsize(partial) != self.entry.size:
                raise UDFStreamError(
                    f"incomplete UDF file: wrote {written} of {self.entry.size} bytes"
                )
            os.replace(partial, destination)
            return written
        except Exception:
            try:
                os.remove(partial)
            except OSError:
                pass
            raise
