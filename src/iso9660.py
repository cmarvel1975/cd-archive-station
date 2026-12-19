"""Read the ISO 9660 file system straight from an image (ISO or raw BIN), without mounting it.

Used to answer "which files does a damaged sector belong to?", to extract files from an image,
and to put a repaired file back into an image.
"""
import os
import struct


class Image:
    """Sector reader over an .iso (2048-byte sectors) or a raw .bin (2352-byte, Mode 1 or Mode 2 Form 1)."""

    def __init__(self, path, writable=False):
        self.path = path
        self.f = open(path, "r+b" if writable else "rb")
        size = os.path.getsize(path)
        self.raw = path.lower().endswith(".bin") or (size % 2048 != 0 and size % 2352 == 0)
        self.unit = 2352 if self.raw else 2048
        self.count = size // self.unit
        self.offset = 16
        if self.raw:
            self.f.seek(15)
            if self.f.read(1) == b"\x02":
                self.offset = 24

    def close(self):
        self.f.close()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def sector(self, lba):
        self.f.seek(lba * self.unit + (self.offset if self.raw else 0))
        return self.f.read(2048)

    def read(self, lba, size):
        out = bytearray()
        n = (size + 2047) // 2048
        for i in range(n):
            out += self.sector(lba + i)
        return bytes(out[:size])


class SubImage:
    """A disc image stored as a file inside another image (a burned CD holding GAME.ISO): the same sector
    interface as Image, over the file's extent. Only plain 2048-byte images (.iso) are read this way."""

    def __init__(self, outer, first_lba, count):
        self.outer, self.first, self.count = outer, first_lba, count
        self.raw, self.unit = False, 2048

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def sector(self, lba):
        if not 0 <= lba < self.count:
            return bytes(2048)
        return self.outer.sector(self.first + lba)

    def read(self, lba, size):
        out = bytearray()
        for i in range((size + 2047) // 2048):
            out += self.sector(lba + i)
        return bytes(out[:size])


def _both(b, o, n):
    return int.from_bytes(b[o:o + n], "little")


def pvd(img):
    for lba in range(16, 32):
        d = img.sector(lba)
        if d[1:6] != b"CD001":
            return None
        if d[0] == 1:
            return {"volume_id": d[40:72].decode("ascii", "replace").strip(), "space": _both(d, 80, 4),
                    "block": _both(d, 128, 2), "root": d[156:190],
                    "publisher": d[318:446].decode("ascii", "replace").strip(),
                    "preparer": d[446:574].decode("ascii", "replace").strip(),
                    "application": d[574:702].decode("ascii", "replace").strip(),
                    "created": d[813:830].decode("ascii", "replace").strip()}
        if d[0] == 255:
            return None
    return None


def _date(b):
    """ISO 9660 dec-datetime (17 bytes: YYYYMMDDHHMMSScc + GMT offset) as 'YYYY-MM-DD HH:MM:SS', '' if unset."""
    t = b[:14].decode("ascii", "replace")
    if not t.isdigit() or t.strip("0") == "":
        return ""
    return f"{t[0:4]}-{t[4:6]}-{t[6:8]} {t[8:10]}:{t[10:12]}:{t[12:14]}"


def volume_facts(img):
    """The volume's own dates plus the 0x320-0x37F block of the PVD that redump.info entries show
    (it holds the dates, so two pressings of the same game can be told apart)."""
    for lba in range(16, 32):
        d = img.sector(lba)
        if d[1:6] != b"CD001" or d[0] == 255:
            return None
        if d[0] == 1:
            rows = []
            for off in range(0x320, 0x380, 16):
                row = d[off:off + 16]
                hx = " ".join(f"{c:02X}" for c in row[:8]) + "  " + " ".join(f"{c:02X}" for c in row[8:])
                txt = "".join(chr(c) if 32 <= c < 127 else "." for c in row)
                rows.append(f"{off:04X} : {hx}   {txt}")
            return {"volume_id": d[40:72].decode("ascii", "replace").strip(),
                    "created": _date(d[813:830]), "modified": _date(d[830:847]),
                    "expires": _date(d[847:864]), "effective": _date(d[864:881]),
                    "pvd_hex": "\n".join(rows)}
    return None


def _records(data):
    o = 0
    while o < len(data):
        ln = data[o]
        if ln == 0:
            o = (o // 2048 + 1) * 2048       # records never cross a sector: skip to the next one
            continue
        yield data[o:o + ln]
        o += ln


def _joliet_root(img):
    """Root record of the Joliet tree (supplementary descriptor with a UCS-2 escape), or None."""
    for lba in range(16, 32):
        d = img.sector(lba)
        if d[1:6] != b"CD001" or d[0] == 255:
            return None
        if d[0] == 2 and d[88:91] in (b"%/@", b"%/C", b"%/E"):
            return d[156:190]
    return None


def _rr_name(r, nl):
    """Rock Ridge alternate name (NM entries in the record's system use area), or None."""
    o = 33 + nl + (1 - nl % 2)
    out, found = b"", False
    while o + 4 <= len(r):
        sig, ln = r[o:o + 2], r[o + 2]
        if ln < 4 or o + ln > len(r):
            break
        if sig == b"NM":
            flags = r[o + 4]
            if flags & 0x06:                         # "." or ".." entries
                return None
            out += r[o + 5:o + ln]
            found = True
            if not flags & 1:
                break
        elif sig == b"ST":
            break
        o += ln
    return out.decode("utf-8", "replace") if found and out else None


def walk(img, limit=200000, names="iso"):
    """Every file and folder: [{'path', 'lba', 'size', 'dir', 'sectors'}]. Folders first, depth first.
    names="iso": the plain ISO 9660 names (upper case 8.3, as before). names="best": the long names a
    Windows or Linux mount shows: Joliet when the disc has it, else Rock Ridge, else the plain names."""
    v = pvd(img)
    if not v:
        return []
    out, seen = [], set()
    root = v["root"]
    joliet = False
    if names == "best":
        jr = _joliet_root(img)
        if jr is not None:
            root, joliet = jr, True
    rr = names == "best" and not joliet
    stack = [("", _both(root, 2, 4), _both(root, 10, 4))]
    while stack and len(out) < limit:
        path, lba, size = stack.pop()
        if lba in seen or lba >= img.count:
            continue
        seen.add(lba)
        out.append({"path": path or "\\", "lba": lba, "size": size, "dir": True, "sectors": (size + 2047) // 2048})
        for r in _records(img.read(lba, size)):
            if len(r) < 34:
                continue
            nl = r[32]
            name = r[33:33 + nl]
            if name in (b"\x00", b"\x01"):
                continue
            flags = r[25]
            elba, esize = _both(r, 2, 4), _both(r, 10, 4)
            if joliet:
                n = name.decode("utf-16-be", "replace").split(";")[0]
            else:
                n = (rr and _rr_name(r, nl)) or name.decode("latin-1").split(";")[0].rstrip(".")
            p = path + "\\" + n
            if flags & 0x02:
                stack.append((p, elba, esize))
            else:
                out.append({"path": p, "lba": elba, "size": esize, "dir": False, "sectors": (esize + 2047) // 2048})
    return out


def owners(entries, lbas):
    """{lba: path} for every lba inside a file or folder extent (sectors 0-15 = system area)."""
    import bisect
    ext = sorted((e["lba"], e["lba"] + max(e["sectors"], 1), e["path"] + ("\\" if e["dir"] else "")) for e in entries)
    starts = [x[0] for x in ext]
    res = {}
    for lba in sorted(set(lbas)):
        if lba < 16:
            res[lba] = "(system area)"
            continue
        i = bisect.bisect_right(starts, lba) - 1
        for k in range(i, max(i - 64, -1), -1):
            s0, e0, p = ext[k]
            if s0 <= lba < e0:
                res[lba] = p
                break
    return res


def impact(img_path, bad_lbas):
    """Plain summary of what damaged sectors touch."""
    with Image(img_path) as img:
        v = pvd(img)
        if not v:
            return {"filesystem": False, "files": [], "outside": len(set(bad_lbas))}
        ents = walk(img)
        own = owners(ents, bad_lbas)
    files = {}
    for lba, p in own.items():
        files.setdefault(p, []).append(lba)
    outside = [l for l in set(bad_lbas) if l not in own]
    past_end = [l for l in outside if l >= v["space"]]
    return {"filesystem": True, "volume": v["volume_id"], "volume_sectors": v["space"],
            "files": sorted(({"path": p, "sectors": len(ls), "first": min(ls)} for p, ls in files.items()),
                            key=lambda x: x["first"]),
            "outside": len(outside), "past_end": len(past_end), "file_count": sum(1 for e in ents if not e["dir"])}


def extract(img_path, dest, only=None, progress=None):
    """Copy files out of an image. only: set of paths (as walk() gives them) or None for all."""
    done = 0
    with Image(img_path) as img:
        ents = [e for e in walk(img) if not e["dir"] and (only is None or e["path"] in only)]
        total = sum(e["size"] for e in ents) or 1
        for e in ents:
            p = os.path.join(dest, *e["path"].strip("\\").split("\\"))
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as fo:
                left, lba = e["size"], e["lba"]
                while left > 0:
                    n = min(left, 2048 * 64)
                    fo.write(img.read(lba, n))
                    lba += (n + 2047) // 2048
                    left -= n
            done += e["size"]
            if progress:
                progress(e["path"], 100 * done // total)
    return len(ents)


def find(img_path, name):
    """Entries whose path or file name matches name (case-insensitive)."""
    key = name.lower().lstrip("\\")
    with Image(img_path) as img:
        return [e for e in walk(img) if not e["dir"] and
                (e["path"].lower().lstrip("\\") == key or os.path.basename(e["path"]).lower() == os.path.basename(key))]
