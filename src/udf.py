"""Read DVD-Video file extents from a UDF 1.02/1.5 volume.

This deliberately small reader supports the Type-1 partition map and recorded short
allocation descriptors used by DVD-Video discs. It validates descriptor tags, CRCs,
partition bounds, directory FIDs and file-entry lengths before exposing physical LBAs.
Unsupported allocation descriptor forms raise UDFError; they are never guessed.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass

BLOCK_SIZE = 2048
MAX_DESCRIPTORS = 4096
MAX_DIRECTORY_BYTES = 64 * 1024 * 1024
MAX_DIRECTORY_ENTRIES = 100000
MAX_DIRECTORY_DEPTH = 64
_DIRECTORY_PARENT_UNSET = object()


class UDFError(RuntimeError):
    """The volume cannot be mapped safely."""


def _u16(b, o):
    return struct.unpack_from("<H", b, o)[0]


def _u32(b, o):
    return struct.unpack_from("<I", b, o)[0]


def _u64(b, o):
    return struct.unpack_from("<Q", b, o)[0]


def _crc16(data):
    crc = 0
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xffff if crc & 0x8000 else (crc << 1) & 0xffff
    return crc


def _tag(block, expected_location=None):
    if len(block) < 16:
        raise UDFError("truncated descriptor tag")
    ident, version, checksum = _u16(block, 0), _u16(block, 2), block[4]
    if version not in (2, 3):
        raise UDFError(f"unsupported descriptor version {version}")
    if sum(block[i] for i in range(16) if i != 4) & 0xff != checksum:
        raise UDFError("descriptor tag checksum mismatch")
    crc_len, crc = _u16(block, 10), _u16(block, 8)
    if crc_len > len(block) - 16:
        raise UDFError("descriptor CRC length exceeds block")
    if _crc16(block[16:16 + crc_len]) != crc:
        raise UDFError("descriptor CRC mismatch")
    location = _u32(block, 12)
    if expected_location is not None and location != expected_location:
        raise UDFError("descriptor tag location mismatch")
    return ident


def _decode_dstring(raw):
    if not raw:
        return ""
    n = raw[-1]
    raw = raw[:-1][:n] if n <= len(raw) - 1 else raw[:-1]
    if not raw:
        return ""
    comp = raw[0]
    try:
        if comp == 8:
            return raw[1:].decode("ascii", "strict").rstrip(" \x00")
        if comp == 16:
            return raw[1:].decode("utf-16-be", "strict").rstrip(" \x00")
    except UnicodeDecodeError:
        pass
    raise UDFError("unsupported or invalid UDF d-string")


@dataclass(frozen=True)
class Extent:
    lba: int
    length: int


@dataclass(frozen=True)
class UDFFile:
    path: str
    size: int
    extents: tuple[Extent, ...]
    file_type: int


class UDFVolume:
    """Map paths in a UDF volume to physical 2048-byte device blocks.

    reader(lba, count) must return exactly count * 2048 bytes. All LBAs returned
    in UDFFile.extents are absolute device LBAs, not partition-relative locations.
    """

    def __init__(self, reader, device_blocks=None):
        self.reader = reader
        self.device_blocks = device_blocks
        self.partition_start = None
        self.partition_length = None
        self.partition_number = None
        self.root_icb = None
        self.files = {}
        self._casefolded_paths = set()
        self._visited_directories = set()

    def find_file(self, path):
        """Find a mapped path case-insensitively; reject ambiguous case-fold collisions."""
        wanted = str(path).replace("\\", "/").strip("/")
        matches = [entry for name, entry in self.files.items() if name.casefold() == wanted.casefold()]
        if len(matches) > 1:
            raise UDFError(f"ambiguous case-insensitive UDF path: {path}")
        return matches[0] if matches else None

    def _blocks(self, lba, count=1):
        if lba < 0 or count < 1 or (self.device_blocks is not None and lba + count > self.device_blocks):
            raise UDFError("block range is outside the device")
        data = self.reader(lba, count)
        if len(data) != count * BLOCK_SIZE:
            raise UDFError("short raw-device read")
        return data

    def _partition_lba(self, relative, count=1):
        if relative < 0 or count < 1 or relative + count > self.partition_length:
            raise UDFError("extent is outside the UDF partition")
        lba = self.partition_start + relative
        if self.device_blocks is not None and lba + count > self.device_blocks:
            raise UDFError("extent is outside the device")
        return lba

    def _extent(self, raw):
        length = _u32(raw, 0) & 0x3fffffff
        etype = _u32(raw, 0) >> 30
        location = _u32(raw, 4)
        if etype != 0:
            raise UDFError(f"unsupported allocation extent type {etype}")
        if length == 0:
            return None
        if length % BLOCK_SIZE:
            # A final extent may end mid-block; round only for bounds checking.
            count = (length + BLOCK_SIZE - 1) // BLOCK_SIZE
        else:
            count = length // BLOCK_SIZE
        return Extent(self._partition_lba(location, count), length)

    def _validate_extended_attributes(self, block, ea_len):
        if not ea_len:
            return
        if ea_len < 24 or ea_len % 4:
            raise UDFError("invalid extended attribute space length")
        ea = block[176:176 + ea_len]
        if len(ea) != ea_len or _tag(ea) != 262:
            raise UDFError("invalid extended attribute header descriptor")
        implementation_location = _u32(ea, 16)
        application_location = _u32(ea, 20)
        starts, pos = set(), 24
        while pos < ea_len:
            if not any(ea[pos:]):
                break
            # Long attributes must begin on a logical-block boundary. Zero
            # bytes before the next boundary are alignment padding.
            if ea[pos] == 0:
                boundary = ((pos // BLOCK_SIZE) + 1) * BLOCK_SIZE
                if boundary <= ea_len and not any(ea[pos:boundary]):
                    pos = boundary
                    continue
            if ea_len - pos < 12:
                raise UDFError("truncated extended attribute header")
            attr_length = _u32(ea, pos + 8)
            if attr_length < 12 or attr_length % 4 or attr_length > ea_len - pos:
                raise UDFError("invalid extended attribute length")
            if any(ea[pos + 5:pos + 8]):
                raise UDFError("extended attribute reserved bytes are non-zero")
            starts.add(pos)
            end = pos + attr_length
            if attr_length >= BLOCK_SIZE:
                if (pos != 24 and pos % BLOCK_SIZE) or end % BLOCK_SIZE:
                    raise UDFError("long extended attribute is not block-aligned")
            pos = end
        if any(ea[pos:]):
            raise UDFError("extended attribute padding is non-zero")
        for location in (implementation_location, application_location):
            # UDF 1.02 media may encode "end of EA space" as the final byte offset.
            # Later revisions commonly use 0xffffffff or an offset >= ea_len.
            if location not in (0xffffffff, ea_len - 1) and location < ea_len and location not in starts:
                raise UDFError("extended attribute location does not identify an attribute")
        if (implementation_location != 0xffffffff and implementation_location < ea_len
                and application_location != 0xffffffff and application_location < ea_len
                and implementation_location > application_location):
            raise UDFError("extended attribute locations are out of order")

    def _file_entry(self, relative):
        lba = self._partition_lba(relative)
        block = self._blocks(lba)
        ident = _tag(block, relative)
        if ident != 261:
            raise UDFError(f"ICB does not point to a File Entry or Extended File Entry ({ident})")
        strategy_type = _u16(block, 20)
        if strategy_type not in (4, 4096):
            raise UDFError(f"unsupported UDF ICB strategy type {strategy_type}")
        file_type = block[27]
        flags = _u16(block, 34) & 7
        info_len = _u64(block, 56)
        ea_len = _u32(block, 168)
        ad_len = _u32(block, 172)
        if flags != 0:
            raise UDFError(f"unsupported allocation descriptor format {flags}")
        if ea_len > BLOCK_SIZE - 176:
            raise UDFError("extended attributes exceed the file-entry block")
        ad_start = 176 + ea_len
        if ad_len > BLOCK_SIZE - ad_start:
            raise UDFError("allocation descriptors exceed the file-entry block")
        self._validate_extended_attributes(block, ea_len)
        if ad_len % 8:
            raise UDFError("short allocation descriptor list has a partial entry")
        descriptor_count = ad_len // 8
        if descriptor_count > (BLOCK_SIZE - ad_start) // 8:
            raise UDFError("allocation descriptor count exceeds the file-entry block")
        ads = []
        for off in range(ad_start, ad_start + ad_len, 8):
            raw_ad = block[off:off + 8]
            if (_u32(raw_ad, 0) & 0x3fffffff) == 0:
                raise UDFError("allocation descriptor has an empty extent")
            ex = self._extent(raw_ad)
            if ex is None:
                raise UDFError("allocation descriptor has an empty extent")
            ads.append(ex)
        allocated = sum(x.length for x in ads)
        if allocated < info_len:
            raise UDFError("allocation descriptors do not cover the information length")
        # Do not expose padding beyond informationLength.
        left, clipped = info_len, []
        for ex in ads:
            if left <= 0:
                break
            n = min(ex.length, left)
            clipped.append(Extent(ex.lba, n))
            left -= n
        return file_type, info_len, tuple(clipped)

    def _read_file(self, entry):
        _, size, extents = entry
        chunks, remaining = [], size
        for ex in extents:
            count = (ex.length + BLOCK_SIZE - 1) // BLOCK_SIZE
            data = self._blocks(ex.lba, count)
            take = min(remaining, ex.length)
            chunks.append(data[:take])
            remaining -= take
        if remaining:
            raise UDFError("file extents ended before information length")
        return b"".join(chunks)

    def _directory(self, relative):
        entry = self._file_entry(relative)
        if entry[0] != 4:
            raise UDFError("directory ICB is not a directory")
        if entry[1] > MAX_DIRECTORY_BYTES:
            raise UDFError("directory exceeds the configured size limit")
        data = self._read_file(entry)
        pos, out = 0, []
        self._directory_parent_icb = None
        while pos < len(data):
            if not any(data[pos:]):
                break
            if len(data) - pos < 38:
                raise UDFError("truncated File Identifier Descriptor header")
            if _u16(data, pos) != 257:
                raise UDFError("invalid File Identifier Descriptor in directory")
            if _u16(data, pos + 16) != 1:
                raise UDFError("unsupported UDF File Identifier Descriptor version")
            chars, name_len = data[pos + 18], data[pos + 19]
            icb_raw_len = _u32(data, pos + 20)
            icb_len = icb_raw_len & 0x3fffffff
            if icb_raw_len >> 30 != 0 or icb_len != BLOCK_SIZE:
                raise UDFError("unsupported or invalid FID ICB extent")
            icb_loc = _u32(data, pos + 24)
            self._partition_lba(icb_loc, (icb_len + BLOCK_SIZE - 1) // BLOCK_SIZE)
            part_ref = _u16(data, pos + 28)
            impl_len = _u16(data, pos + 36)
            end = pos + 38 + impl_len + name_len
            padded_end = (end + 3) & ~3
            if end > len(data) or padded_end > len(data):
                raise UDFError("directory FID exceeds directory data")
            # The FID descriptor includes its 4-byte alignment padding. Accept both
            # padded CRCs (standard) and unpadded CRCs used by some authoring tools,
            # but never let the CRC consume bytes from the next directory record.
            _tag(data[pos:padded_end])
            if any(data[end:padded_end]):
                raise UDFError("directory FID has non-zero alignment padding")
            if part_ref != self.partition_number:
                raise UDFError("FID refers to an unsupported partition")
            is_parent = bool(chars & 0x08)
            is_deleted = bool(chars & 0x04)
            if pos == 0 and not is_parent:
                raise UDFError("directory parent FID must be first")
            if is_parent:
                if is_deleted or name_len != 0 or not (chars & 0x02):
                    raise UDFError("invalid parent directory FID")
                if self._directory_parent_icb is not None:
                    raise UDFError("directory contains multiple parent FIDs")
                self._directory_parent_icb = icb_loc
            elif not is_deleted and name_len:
                raw_name = data[pos + 38 + impl_len:end]
                if not raw_name:
                    raise UDFError("empty FID name")
                try:
                    name = raw_name[1:].decode("ascii", "strict") if raw_name[0] == 8 else \
                        raw_name[1:].decode("utf-16-be", "strict") if raw_name[0] == 16 else ""
                except UnicodeDecodeError as exc:
                    raise UDFError("invalid FID name encoding") from exc
                if not name or "\x00" in name:
                    raise UDFError("unsupported or invalid FID name")
                out.append((name, icb_loc, bool(chars & 0x02)))
            pos = padded_end
        if self._directory_parent_icb is None:
            raise UDFError("directory is missing its required parent FID")
        return out

    def scan(self):
        # Anchor Volume Descriptor Pointer is normally at block 256 for DVD-Video.
        anchor = self._blocks(256)
        if _tag(anchor, 256) != 2:
            raise UDFError("UDF anchor descriptor not found at block 256")
        main_len, main_lba = _u32(anchor, 16), _u32(anchor, 20)
        if main_len < BLOCK_SIZE or main_len % BLOCK_SIZE or main_len // BLOCK_SIZE > MAX_DESCRIPTORS:
            raise UDFError("invalid main volume descriptor sequence length")
        desc_count = main_len // BLOCK_SIZE
        if self.device_blocks is not None and main_lba + desc_count > self.device_blocks:
            raise UDFError("main volume descriptor sequence is outside the device")
        pvd = lvd = None
        parts = {}
        terminated = False
        for i in range(desc_count):
            lba = main_lba + i
            b = self._blocks(lba)
            ident = _tag(b, lba)
            if ident == 8:
                terminated = True
                break
            if ident == 1:
                if pvd is not None:
                    raise UDFError("duplicate primary volume descriptor")
                pvd = b
            elif ident == 5:
                number = _u16(b, 22)
                if number in parts:
                    raise UDFError("duplicate partition descriptor")
                parts[number] = b
            elif ident == 6:
                if lvd is not None:
                    raise UDFError("duplicate logical volume descriptor")
                lvd = b
        if not terminated:
            raise UDFError("volume descriptor sequence has no terminating descriptor")
        if pvd is None or lvd is None:
            raise UDFError("required primary volume or logical volume descriptor is missing")
        self.partition_number = _u16(lvd, 444)
        part = parts.get(self.partition_number)
        if part is None:
            raise UDFError("required partition descriptor is missing")
        self.partition_start, self.partition_length = _u32(part, 188), _u32(part, 192)
        if not self.partition_length:
            raise UDFError("empty UDF partition")
        if self.device_blocks is not None and self.partition_start + self.partition_length > self.device_blocks:
            raise UDFError("UDF partition is outside the device")
        if _u32(lvd, 212) != BLOCK_SIZE:
            raise UDFError("unsupported UDF logical block size")
        map_length, map_count = _u32(lvd, 264), _u32(lvd, 268)
        if map_count != 1 or map_length != 6 or lvd[440:446] != bytes((1, 6, 1, 0, self.partition_number & 0xff, self.partition_number >> 8)):
            raise UDFError("unsupported UDF partition map")
        fsd_len, fsd_rel = _u32(lvd, 248), _u32(lvd, 252)
        if fsd_len < BLOCK_SIZE or fsd_len > 16 * BLOCK_SIZE:
            raise UDFError("invalid File Set Descriptor extent")
        fsd_lba = self._partition_lba(fsd_rel, (fsd_len + BLOCK_SIZE - 1) // BLOCK_SIZE)
        fsd = self._blocks(fsd_lba, (fsd_len + BLOCK_SIZE - 1) // BLOCK_SIZE)
        if _tag(fsd[:BLOCK_SIZE], fsd_rel) != 256:
            raise UDFError("File Set Descriptor is missing or invalid")
        root_extent = _u32(fsd, 400)
        root_len = root_extent & 0x3fffffff
        self.root_icb = _u32(fsd, 404)
        root_part = _u16(fsd, 408)
        if root_extent >> 30 != 0 or root_len < BLOCK_SIZE:
            raise UDFError("root directory ICB extent is unsupported, truncated or empty")
        if root_part != self.partition_number:
            raise UDFError("root directory refers to an unsupported partition")
        self._partition_lba(self.root_icb, (root_len + BLOCK_SIZE - 1) // BLOCK_SIZE)
        if root_len != BLOCK_SIZE:
            raise UDFError("root directory ICB extent is unsupported or invalid for this reader")
        self.files = {}
        self._casefolded_paths = set()
        self._visited_directories = set()
        self._walk(self.root_icb, "", 0)
        return dict(self.files)

    def _walk(self, icb, prefix, depth=0, parent_icb=None):
        if depth > MAX_DIRECTORY_DEPTH:
            raise UDFError("UDF directory nesting limit exceeded")
        if icb in self._visited_directories:
            raise UDFError("cyclic or multiply referenced UDF directory")
        self._visited_directories.add(icb)
        # A parent FID, when present, must identify the actual parent directory.
        # For the root, the expected parent is the root itself.
        self._directory_parent_icb = _DIRECTORY_PARENT_UNSET
        entries = self._directory(icb)
        parent_ref = self._directory_parent_icb
        expected_parent = icb if parent_icb is None else parent_icb
        if parent_ref is not _DIRECTORY_PARENT_UNSET and parent_ref is not None:
            if parent_ref != expected_parent:
                raise UDFError("directory parent FID does not reference its actual parent")
        for name, child_icb, is_dir in entries:
            if len(self.files) >= MAX_DIRECTORY_ENTRIES:
                raise UDFError("UDF directory entry limit exceeded")
            if name in ("", ".", "..") or "/" in name or "\\" in name:
                raise UDFError("unsafe or invalid UDF path component")
            path = f"{prefix}/{name}" if prefix else name
            entry = self._file_entry(child_icb)
            if entry[0] not in (4, 5):
                raise UDFError(f"unsupported UDF file type {entry[0]} for {path}")
            folded_path = path.casefold()
            if folded_path in self._casefolded_paths:
                raise UDFError(f"duplicate or case-colliding UDF path: {path}")
            self._casefolded_paths.add(folded_path)
            if is_dir and entry[0] != 4:
                raise UDFError("directory FID points to a non-directory ICB")
            if not is_dir and entry[0] == 4:
                raise UDFError("non-directory FID points to a directory ICB")
            self.files[path] = UDFFile(path, entry[1], entry[2], entry[0])
            if is_dir:
                self._walk(child_icb, path, depth + 1, icb)
