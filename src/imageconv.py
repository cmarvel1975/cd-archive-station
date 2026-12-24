"""Turn disc images made by other programs into the library's own redump-style BIN/CUE.

Supported: CUE/BIN (one BIN or one per track, 2048- or 2352-byte sectors, WAV/MP3/OGG/FLAC audio tracks),
CloneCD (CCD/IMG/SUB), Alcohol 120% (MDS/MDF), Nero (NRG), ECM (.bin.ecm), MAME CHD (with chdman), ISO,
and a BIN or IMG with no sheet.

The result is what redump.org lists for a disc: one BIN per track, 2352-byte sectors, the 150-sector lead-in
before track 1 left out, every later track starting with its INDEX 00 pregap. That makes the redump.org
check possible for every import, whatever program made the image. 2048-byte data sectors are rebuilt as
full Mode 1 sectors (rawgen), which are completely determined by their data and address.

open_image(path) only reads headers and sheets (fast, used to show what will be imported);
write_bincue(layout, out_dir, base) does the copying.
"""
import os
import re
import hostos
import shutil
import struct
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rawgen  # noqa: E402

RAW = 2352
SYNC = rawgen.SYNC
IMAGE_EXT = (".cue", ".iso", ".bin", ".img", ".ccd", ".mds", ".mdf", ".nrg", ".ecm", ".chd")
ARCHIVE_EXT = (".zip", ".7z", ".rar")
PICK_EXT = IMAGE_EXT + ARCHIVE_EXT
# which file stands for the whole image when several sit together (the sheet before its data)
PRIORITY = (".cue", ".ccd", ".mds", ".nrg", ".chd", ".ecm", ".iso", ".img", ".bin", ".mdf")
NOT_YET = {".cdi": "DiscJuggler (.cdi)", ".mdx": "Daemon Tools (.mdx)", ".b5t": "BlindWrite (.b5t)",
           ".b6t": "BlindWrite (.b6t)", ".pdi": "Instant CD/DVD (.pdi)", ".daa": "PowerISO (.daa)",
           ".uif": "MagicISO (.uif)"}


class Piece:
    """count sectors of a track: from a file (stride bytes apart, 'size' useful bytes each) or zeros."""
    def __init__(self, kind, count, path=None, offset=0, stride=RAW, size=RAW, audio=None):
        self.kind, self.count, self.path, self.offset, self.stride, self.size = kind, count, path, offset, stride, size
        self.audio = audio           # compressed audio file to decode first (MP3/OGG/FLAC in a CUE)


class Track:
    def __init__(self, number, mode, lba, pregap=0, pieces=None):
        self.number, self.mode, self.lba, self.pregap = number, mode, lba, pregap
        self.pieces = pieces or []

    @property
    def sectors(self):
        return sum(p.count for p in self.pieces)


class Layout:
    def __init__(self, fmt, tracks, files, notes=None, decode=None):
        self.format, self.tracks, self.files, self.notes = fmt, tracks, files, notes or []
        self.decode = decode         # ("ecm", path, sheet) / ("chd", path): unpacked when written

    def describe(self):
        if not self.tracks:
            return self.format
        kinds = sorted({"music" if t.mode == "AUDIO" else "data" for t in self.tracks})
        return f"{self.format}, {len(self.tracks)} track{'s' if len(self.tracks) != 1 else ''} ({' + '.join(kinds)})"


def _msf(n):
    return f"{n // 4500:02d}:{n // 75 % 60:02d}:{n % 75:02d}"


def _parse_msf(s):
    m, sec, f = (int(x) for x in s.split(":"))
    return (m * 60 + sec) * 75 + f


def _need(path, why=""):
    if not os.path.isfile(path):
        raise ValueError(f"{os.path.basename(path)} is missing{why} (still downloading, or left out of the folder?).")
    return path


def _in_folder(folder, name):
    """A file a sheet or descriptor names: always the plain name in the sheet's own folder (never a path, a drive,
    a network share or a link out of it)."""
    base = os.path.basename(str(name).replace("\\", "/"))
    if base in ("", ".", "..") or ":" in base:
        raise ValueError(f"The image names a file in another folder ({name}); only files next to it are used.")
    p = _find_case(folder, base)
    real, top = os.path.realpath(p), os.path.realpath(folder)
    if os.path.commonpath([real, top]) != top or (os.path.exists(p) and not os.path.isfile(p)):
        raise ValueError(f"The image names a file outside its folder ({name}); not imported.")
    return p


SECTOR_SIZES = (2048, 2324, 2336, 2352, 2448)    # what a stored CD sector can be (2448 = 2352 + subchannel)
MAX_SECTORS = 500_000                            # 111 minutes: more than any CD holds
DVD_MAX_SECTORS = 4_173_824                      # a dual-layer DVD (8.5 GB) in 2048-byte sectors


def is_dvd_iso(path):
    """A plain DVD-ROM image: a bare .iso/.img of whole 2048-byte sectors, bigger than any CD but no bigger
    than a dual-layer DVD, with an ISO 9660 or UDF volume descriptor where every data disc has one (sector
    16). DVDs have no per-sector error check like a CD's, so such an image is filed exactly as it is."""
    low = path.lower()
    if not low.endswith((".iso", ".img")) or not os.path.isfile(path):
        return False
    if _sibling(path, ".cue") or _sibling(path, ".ccd"):
        return False
    size = os.path.getsize(path)
    if size % 2048 or not MAX_SECTORS * 2048 < size <= DVD_MAX_SECTORS * 2048:
        return False
    with open(path, "rb") as f:
        f.seek(16 * 2048)
        head = f.read(6)
    return head[1:6] in (b"CD001", b"BEA01")


def _validate(lay):
    """Every number read from a sheet or descriptor, checked before anything is written from it."""
    total = 0
    for t in lay.tracks:
        for p in t.pieces:
            if p.audio:
                continue
            if p.count < 0:
                raise ValueError(f"Track {t.number} ends before it starts (its sheet's numbers go backwards); not imported.")
            total += p.count
            if p.kind == "file":
                if p.stride not in SECTOR_SIZES or not 0 < p.size <= p.stride or p.size not in (2048, 2324, 2336, 2352):
                    raise ValueError(f"Track {t.number} has a sector size ({p.stride}) no CD has; not imported.")
                if p.offset < 0 or p.offset + p.count * p.stride > os.path.getsize(p.path):
                    raise ValueError(f"{os.path.basename(p.path)} is shorter than its sheet says (a download that was cut off?).")
    if total > MAX_SECTORS:
        raise ValueError("The image claims more than a CD can hold; not imported.")
    return lay


def _find_case(folder, name):
    """A file in folder, ignoring letter case (CUE sheets made on Windows often differ)."""
    p = os.path.join(folder, name)
    if os.path.exists(p):
        return p
    low = name.lower()
    for n in os.listdir(folder):
        if n.lower() == low:
            return os.path.join(folder, n)
    return p


def _sibling(path, *exts):
    stem = os.path.splitext(path)[0]
    for e in exts:
        for cand in (stem + e, stem + e.upper()):
            if os.path.exists(cand):
                return cand
    return None


# ---------------------------------------------------------------- entry point
def open_image(path):
    return _validate(_open_image(path))


def _open_image(path):
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        raise ValueError("That file doesn't exist.")
    low = path.lower()
    ext = os.path.splitext(low)[1]
    if ext in NOT_YET:
        raise ValueError(f"{NOT_YET[ext]} images can't be imported yet. Open it in the program that made it and save it as CUE/BIN, then add that.")
    if low.endswith(".ecm"):
        return _ecm(path)
    if ext == ".cue":
        return _cue(path)
    if ext == ".ccd":
        return _ccd(path)
    if ext == ".mds":
        return _mds(path)
    if ext == ".mdf":
        mds = _sibling(path, ".mds")
        if not mds:
            raise ValueError("An .mdf needs the .mds file Alcohol made with it (same name, same folder).")
        return _mds(mds)
    if ext == ".nrg":
        return _nrg(path)
    if ext == ".chd":
        return Layout("MAME CHD", [], [path], decode=("chd", path))
    if ext in (".bin", ".img", ".iso"):
        for sheet, fn in ((".cue", _cue), (".ccd", _ccd)):
            sp = _sibling(path, sheet)
            if sp and (sheet != ".cue" or os.path.basename(path).lower() in [f.lower() for f in _cue_files(sp)]):
                return fn(sp)
        return _bare(path)
    raise ValueError(f"{os.path.basename(path)} isn't a disc image this app knows "
                     "(CUE/BIN, ISO, IMG, CCD, MDS/MDF, NRG, ECM, CHD, or a ZIP/7z/RAR holding one).")


def pick_image(folder):
    """The file that stands for the image in a folder (an unpacked download): the sheet before its data."""
    found = []
    for root, _dirs, names in os.walk(folder):
        for n in names:
            lo = n.lower()
            for rank, e in enumerate(PRIORITY):
                if lo.endswith(e):
                    found.append((rank, -os.path.getsize(os.path.join(root, n)), os.path.join(root, n)))
                    break
    if not found:
        return None
    return sorted(found)[0][2]


# ---------------------------------------------------------------- formats
def _bare(path):
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        head = f.read(2448 + 16)
        f.seek(16 * 2048 + 1)
        pvd = f.read(5)
    if head[:12] == SYNC:
        stride = 2448 if size % 2448 == 0 and head[2448:2460] == SYNC else RAW
        if size % stride:
            raise ValueError(f"{os.path.basename(path)} is shorter than it should be: it ends in the middle of a sector "
                             "(a download that was cut off?).")
        mode = "MODE2/2352" if head[15] == 2 else "MODE1/2352"
        notes = ["subchannel data in the file was left out (redump.org images don't keep it)"] if stride == 2448 else []
        return Layout("BIN (no CUE)", [Track(1, mode, 0, 0, [Piece("file", size // stride, path, 0, stride, RAW)])], [path], notes)
    if size % 2048 == 0 and (pvd == b"CD001" or size % RAW):
        return Layout("ISO", [Track(1, "MODE1/2352", 0, 0, [Piece("file", size // 2048, path, 0, 2048, 2048)])], [path],
                      ["data sectors rebuilt to full 2352-byte Mode 1 sectors"])
    raise ValueError(f"{os.path.basename(path)} doesn't look like a CD data image and has no CUE sheet with it.")


_CUE_SIZE = {"MODE1/2352": RAW, "MODE2/2352": RAW, "AUDIO": RAW, "MODE1/2048": 2048, "MODE2/2336": 2336, "MODE2/2048": 2048}
_CUE_MODE = {"MODE1/2048": "MODE1/2352", "MODE2/2336": "MODE2/2352", "MODE2/2048": "MODE2/2352"}


def _cue_files(cue):
    out = []
    for line in open(cue, encoding="utf-8", errors="replace"):
        m = re.match(r'\s*FILE\s+"([^"]+)"', line, re.I) or re.match(r"\s*FILE\s+(\S+)", line, re.I)
        if m:
            out.append(os.path.basename(m.group(1).replace("\\", "/")))
    return out


def _wav_data(path):
    """(offset, length) of the PCM data in a 44.1 kHz 16-bit stereo WAV, or None for anything else."""
    with open(path, "rb") as f:
        h = f.read(12)
        if h[:4] != b"RIFF" or h[8:12] != b"WAVE":
            return None
        fmt_ok = False
        while True:
            c = f.read(8)
            if len(c) < 8:
                return None
            cid, n = c[:4], struct.unpack("<I", c[4:])[0]
            if cid == b"fmt ":
                fm = f.read(n)
                tag, ch, rate, _br, _al, bits = struct.unpack("<HHIIHH", fm[:16])
                fmt_ok = tag == 1 and ch == 2 and rate == 44100 and bits == 16
                continue
            if cid == b"data":
                return (f.tell(), n) if fmt_ok else None
            f.seek(n + (n & 1), 1)


def _cue(cue):
    folder = os.path.dirname(cue)
    files, cur, tracks = [], None, []
    for raw_line in open(cue, encoding="utf-8", errors="replace"):
        line = raw_line.strip()
        up = line.upper()
        if up.startswith("FILE"):
            m = re.match(r'FILE\s+"([^"]+)"\s*(\S*)', line, re.I) or re.match(r"FILE\s+(\S+)\s*(\S*)", line, re.I)
            cur = {"path": _in_folder(folder, m.group(1)), "type": (m.group(2) or "BINARY").upper(), "tracks": []}
            files.append(cur)
        elif up.startswith("TRACK"):
            parts = line.split()
            if cur is None:
                raise ValueError("The CUE sheet has a TRACK before any FILE line.")
            t = {"no": int(parts[1]), "type": parts[2].upper(), "idx": {}, "pregap": 0, "file": cur}
            if t["type"] not in _CUE_SIZE:
                raise ValueError(f"Track {t['no']} is {t['type']}, which this app can't import yet.")
            cur["tracks"].append(t)
            tracks.append(t)
        elif up.startswith("INDEX") and tracks:
            parts = line.split()
            tracks[-1]["idx"][int(parts[1])] = _parse_msf(parts[2])
        elif up.startswith("PREGAP") and tracks:
            tracks[-1]["pregap"] = _parse_msf(line.split()[1])
    if not tracks:
        raise ValueError("The CUE sheet lists no tracks.")
    notes, all_files = [], [cue]
    # file lengths in sectors
    for f in files:
        _need(f["path"], ", which the CUE sheet needs")
        all_files.append(f["path"])
        ssize = _CUE_SIZE[f["tracks"][0]["type"]] if f["tracks"] else RAW
        f["offset"], f["bytes"] = 0, os.path.getsize(f["path"])
        f["audio"] = None
        if f["type"] == "WAVE":
            w = _wav_data(f["path"])
            if w:
                f["offset"], f["bytes"] = w
            else:
                f["audio"] = f["path"]          # MP3/OGG/FLAC/odd WAV: decoded with FFmpeg when written
                notes.append(f"{os.path.basename(f['path'])} is compressed audio: it can't be bit-identical to the disc")
        elif f["type"] in ("MP3", "AIFF", "MOTOROLA"):
            raise ValueError(f"{os.path.basename(f['path'])} is {f['type']} audio, which this app can't import yet.")
        if f["audio"]:
            f["sectors"] = None
        else:
            if f["bytes"] % ssize:
                raise ValueError(f"{os.path.basename(f['path'])} is shorter than it should be: it ends in the middle of a sector "
                                 "(a download that was cut off?).")
            f["sectors"] = f["bytes"] // ssize
            last = max(max(t["idx"].values() or [0]) for t in f["tracks"]) if f["tracks"] else 0
            if f["tracks"] and last >= f["sectors"]:
                raise ValueError(f"{os.path.basename(f['path'])} is shorter than the CUE sheet says (a download that was cut off?).")
    if files and files[-1]["audio"] is None:
        pass
    out, lba = [], 0
    first = tracks[0]
    if 1 not in first["idx"]:
        raise ValueError("Track 1 has no INDEX 01 in the CUE sheet.")
    for f in files:
        ft = f["tracks"]
        for k, t in enumerate(ft):
            mode = _CUE_MODE.get(t["type"], t["type"])
            ssize = _CUE_SIZE[t["type"]]
            if t is first:
                start = t["idx"][1]
            else:
                start = t["idx"].get(0, t["idx"].get(1, 0))
            end = ft[k + 1]["idx"].get(0, ft[k + 1]["idx"].get(1)) if k + 1 < len(ft) else f["sectors"]
            pieces = []
            if t["pregap"] and t is not first:
                pieces.append(Piece("zero", t["pregap"]))
            if f["audio"]:
                pieces.append(Piece("file", -1, f["path"], 0, RAW, RAW, audio=f["path"]))
            else:
                pieces.append(Piece("file", end - start, f["path"], f["offset"] + start * ssize, ssize, ssize))
            gap = (t["idx"].get(1, start) - start) + (t["pregap"] if t is not first else 0)
            out.append(Track(t["no"], mode, lba, gap, pieces))
            if not f["audio"]:
                lba += sum(p.count for p in pieces)
    if any(f["type"] == "BINARY" and _CUE_SIZE[t["type"]] == 2048 for f in files for t in f["tracks"]):
        notes.append("2048-byte data sectors rebuilt to full 2352-byte sectors")
    return Layout("CUE/BIN", out, all_files, notes)


def _ini(path):
    secs, cur = {}, None
    for line in open(path, encoding="utf-8", errors="replace"):
        line = line.strip()
        m = re.match(r"\[(.+)\]$", line)
        if m:
            cur = secs.setdefault(m.group(1).strip().upper(), {})
        elif "=" in line and cur is not None:
            k, v = line.split("=", 1)
            cur[k.strip().upper()] = v.strip()
    return secs


def _ccd(ccd):
    secs = _ini(ccd)
    img = _sibling(ccd, ".img")
    if not img:
        raise ValueError(f"{os.path.splitext(os.path.basename(ccd))[0]}.img is missing (CloneCD keeps the disc in an .img next to the .ccd).")
    disc = secs.get("DISC", {})
    if disc.get("DATATRACKSSCRAMBLED", "0") not in ("0", ""):
        raise ValueError("This CloneCD image has scrambled data tracks, which can't be imported yet.")
    if int(disc.get("SESSIONS", "1") or 1) > 1:
        raise ValueError("Multi-session CloneCD images (CD-Extra) can't be imported yet.")
    size = os.path.getsize(img)
    if size % RAW:
        raise ValueError(f"{os.path.basename(img)} is shorter than it should be: it ends in the middle of a sector.")
    total = size // RAW
    tr = []
    for k, v in secs.items():
        m = re.match(r"TRACK\s*(\d+)$", k)
        if m:
            tr.append((int(m.group(1)), v))
    tr.sort()
    if not tr:
        raise ValueError("The .ccd lists no tracks.")
    out = []
    for i, (no, v) in enumerate(tr):
        i1 = int(v.get("INDEX 1", "0"))
        i0 = int(v["INDEX 0"]) if "INDEX 0" in v and i > 0 else i1
        if i + 1 < len(tr):
            nv = tr[i + 1][1]
            end = int(nv.get("INDEX 0", nv.get("INDEX 1", "0")))
        else:
            end = total
        if end > total:
            raise ValueError(f"{os.path.basename(img)} is shorter than the .ccd says (a download that was cut off?).")
        mode = {"0": "AUDIO", "1": "MODE1/2352", "2": "MODE2/2352"}.get(v.get("MODE", "1"), "MODE1/2352")
        out.append(Track(no, mode, i0, i1 - i0, [Piece("file", end - i0, img, i0 * RAW, RAW, RAW)]))
    files = [ccd, img] + [p for p in [_sibling(ccd, ".sub")] if p]
    return Layout("CloneCD (CCD/IMG)", out, files, ["subchannel file (.sub) not kept: redump.org images don't keep it"]
                  if len(files) > 2 else [])


def _mds(mds):
    b = open(mds, "rb").read()
    if b[:16] != b"MEDIA DESCRIPTOR":
        raise ValueError(f"{os.path.basename(mds)} isn't an Alcohol 120% descriptor.")
    if b[16] >= 2:
        raise ValueError("This is an MDS version 2 file (Daemon Tools), which can't be imported yet.")
    medium, nsess = struct.unpack_from("<HH", b, 0x12)
    if medium >= 0x10:
        raise ValueError("This is a DVD image; use its ISO instead.")
    if nsess > 1:
        raise ValueError("Multi-session Alcohol images (CD-Extra) can't be imported yet.")
    sess_off = struct.unpack_from("<I", b, 0x50)[0]
    _s, _e, _n, nblocks, _lead, _ft, _lt, _d, tb_off = struct.unpack_from("<iiHBBHHII", b, sess_off)
    raw_tracks = []
    for i in range(nblocks):
        o = tb_off + i * 80
        mode, sub, _ac, _tno, point = struct.unpack_from("<BBBBB", b, o)
        if not 1 <= point <= 99:
            continue
        extra_off, ssize = struct.unpack_from("<IH", b, o + 0x0C)
        start, off, nfiles, foot = struct.unpack_from("<IQII", b, o + 0x24)
        gap, length = struct.unpack_from("<II", b, extra_off) if extra_off else (0, 0)
        if nfiles != 1:
            raise ValueError("This Alcohol image is split over several .mdf files, which can't be imported yet.")
        fo, wide = struct.unpack_from("<II", b, foot)
        if wide:
            end = b.index(b"\0\0", fo)
            end += (end - fo) % 2
            name = b[fo:end].decode("utf-16-le", "replace")
        else:
            name = b[fo:b.index(b"\0", fo)].decode("latin-1")
        raw_tracks.append((point, mode & 0x0F, sub, ssize, start, off, gap, length, name))
    if not raw_tracks:
        raise ValueError("The .mds lists no tracks.")
    out, files = [], [mds]
    prev_end = None
    for k, (point, mode, sub, ssize, start, off, gap, length, name) in enumerate(sorted(raw_tracks)):
        if name.startswith("*"):                     # "*.mdf" = this descriptor's own name with that extension
            if re.search(r"[\\/:]", name):
                raise ValueError(f"The .mds names a file in another folder ({name}); not imported.")
            name = os.path.basename(os.path.splitext(mds)[0]) + name[1:]
        elif name != os.path.basename(name.replace("\\", "/")):
            raise ValueError(f"The .mds names a file in another folder ({name}); not imported.")
        mdf = _in_folder(os.path.dirname(mds), name)
        _need(mdf, ", which the .mds needs")
        if mdf not in files:
            files.append(mdf)
        main = ssize - (96 if sub == 0x08 else 0)
        if ssize not in SECTOR_SIZES or main <= 0:
            raise ValueError(f"Track {point} of the .mds has a sector size ({ssize}) no CD has; not imported.")
        md = "AUDIO" if mode == 0x09 else "MODE1/2352" if mode == 0x0A else "MODE2/2352"
        if os.path.getsize(mdf) < off + length * ssize:
            raise ValueError(f"{os.path.basename(mdf)} is shorter than the .mds says (a download that was cut off?).")
        pieces = []
        pre = gap if k > 0 else 0
        if pre:
            if prev_end is not None and off - pre * ssize == prev_end:
                pieces.append(Piece("file", pre, mdf, off - pre * ssize, ssize, main))     # pregap kept in the MDF
            else:
                pieces.append(Piece("zero", pre))                                       # usual: not stored
        pieces.append(Piece("file", length, mdf, off, ssize, main))
        out.append(Track(point, md, start - pre, pre, pieces))
        prev_end = off + length * ssize
    notes = ["subchannel data in the .mdf was left out (redump.org images don't keep it)"] if any(t[2] == 0x08 for t in raw_tracks) else []
    if any(p.kind == "zero" for t in out for p in t.pieces):
        notes.append("Alcohol doesn't store track pregaps; they were filled with silence")
    return Layout("Alcohol 120% (MDS/MDF)", out, files, notes)


_NRG_MODE = {0x00: ("MODE1/2352", 2048), 0x02: ("MODE2/2352", 2048), 0x03: ("MODE2/2352", 2336), 0x05: ("MODE1/2352", RAW),
             0x06: ("MODE2/2352", RAW), 0x07: ("AUDIO", RAW), 0x0F: ("MODE1/2352", RAW), 0x10: ("AUDIO", RAW), 0x11: ("MODE2/2352", RAW)}


def _nrg(path):
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        f.seek(size - 12)
        tail = f.read(12)
        if tail[:4] == b"NER5":
            old, start = False, struct.unpack(">Q", tail[4:])[0]
        elif tail[4:8] == b"NERO":
            old, start = True, struct.unpack(">I", tail[8:])[0]
        else:
            raise ValueError(f"{os.path.basename(path)} isn't a Nero image (or the download was cut off).")
        if not 0 < start < size - 12 or size - start > (16 << 20):
            raise ValueError(f"{os.path.basename(path)} has a damaged track list (its trailer points to the wrong place).")
        f.seek(start)
        meta = f.read(size - start)
    pos, daos, etns = 0, [], []
    while pos + 8 <= len(meta):
        cid, n = meta[pos:pos + 4], struct.unpack(">I", meta[pos + 4:pos + 8])[0]
        body = meta[pos + 8:pos + 8 + n]
        if cid in (b"DAOX", b"DAOI"):
            daos.append((cid, body))
        elif cid in (b"ETN2", b"ETNF"):
            etns.append((cid, body))
        elif cid == b"END!":
            break
        pos += 8 + n
    if len(daos) > 1 or len(etns) > 1:
        raise ValueError("Multi-session Nero images (CD-Extra) can't be imported yet.")
    out, notes = [], []
    if daos:
        cid, body = daos[0]
        bl = 42 if cid == b"DAOX" else 30
        lba = 0
        for k in range((len(body) - 22) // bl):
            o = 22 + k * bl
            ss, mode = struct.unpack_from(">HB", body, o + 12)
            if cid == b"DAOX":
                pre, st, end = struct.unpack_from(">QQQ", body, o + 18)
            else:
                pre, st, end = struct.unpack_from(">III", body, o + 18)
            if mode not in _NRG_MODE:
                raise ValueError(f"Track {k + 1} of this Nero image uses a sector type (0x{mode:02x}) this app can't import yet.")
            md, main = _NRG_MODE[mode]
            if ss not in SECTOR_SIZES or not pre <= st <= end:
                raise ValueError(f"Track {k + 1} of this Nero image has numbers no CD has (sector size {ss}); not imported.")
            if end > start:
                raise ValueError(f"{os.path.basename(path)} is shorter than its track list says (a download that was cut off?).")
            first = pre if k > 0 else st                  # the lead-in pregap before track 1 is not part of the image
            n = (end - first) // ss
            out.append(Track(k + 1, md, lba, (st - first) // ss, [Piece("file", n, path, first, ss, main)]))
            lba += n
    elif etns:
        cid, body = etns[0]
        bl = 32 if cid == b"ETN2" else 20
        prev = None
        for k in range(len(body) // bl):
            o = k * bl
            if cid == b"ETN2":
                off, ln = struct.unpack_from(">QQ", body, o)
                mode, sec = body[o + 19], struct.unpack_from(">I", body, o + 20)[0]
            else:
                off, ln = struct.unpack_from(">II", body, o)
                mode, sec = body[o + 11], struct.unpack_from(">I", body, o + 12)[0]
            md, main = _NRG_MODE.get(mode, ("MODE1/2352", 2048))
            ss = main if main != RAW else (ln // max(1, ln // RAW) if ln % RAW == 0 else RAW)
            n = ln // ss
            gap = 0 if prev is None else max(0, sec - prev)
            pieces = ([Piece("zero", gap)] if gap else []) + [Piece("file", n, path, off, ss, main)]
            out.append(Track(k + 1, md, sec - gap, gap, pieces))
            prev = sec + n
        notes.append("track-at-once Nero image: gaps between tracks filled with silence")
    else:
        raise ValueError("This Nero image has no track list.")
    if any(p.size == 2048 for t in out for p in t.pieces):
        notes.append("2048-byte data sectors rebuilt to full 2352-byte sectors")
    return Layout("Nero (NRG)", out, [path], notes)


def _ecm(path):
    with open(path, "rb") as f:
        if f.read(4) != b"ECM\0":
            raise ValueError(f"{os.path.basename(path)} isn't an ECM file.")
    inner = os.path.basename(path)[:-4]                      # game.bin.ecm -> game.bin
    sheet = None
    for ext in (".cue", ".ccd"):
        cand = _sibling(os.path.join(os.path.dirname(path), inner), ext)
        if cand:
            sheet = cand
    files = [path] + ([sheet] if sheet else [])
    return Layout("ECM", [], files, ["unpacked from ECM (every sector's error codes rebuilt)"], decode=("ecm", path, sheet))


# ---------------------------------------------------------------- unpacking (ECM, CHD)
def unecm(src, dst, progress=None):
    """Decode an ECM file (Neill Corlett's format) to the BIN it was made from; checks the EDC at its end."""
    total = os.path.getsize(src)
    edc = rawgen.EdcStream()
    with open(src, "rb") as fi, open(dst, "wb") as fo:
        if fi.read(4) != b"ECM\0":
            raise ValueError("not an ECM file")

        def out(b):
            edc.update(b)
            fo.write(b)
        while True:
            c = fi.read(1)
            if not c:
                raise ValueError(f"{os.path.basename(src)} is damaged: it ends too early.")
            c = c[0]
            typ, num, bits = c & 3, (c >> 2) & 0x1F, 5
            while c & 0x80:
                c = fi.read(1)
                if not c or bits > 31:
                    raise ValueError(f"{os.path.basename(src)} is damaged.")
                c = c[0]
                num |= (c & 0x7F) << bits
                bits += 7
            if num == 0xFFFFFFFF:
                break
            num += 1
            if typ == 0:
                while num:
                    k = min(num, 8 << 20)
                    b = fi.read(k)
                    if len(b) < k:
                        raise ValueError(f"{os.path.basename(src)} is damaged: it ends too early.")
                    out(b)
                    num -= k
            else:
                rec = {1: 2051, 2: 2052, 3: 2328}[typ]
                while num:
                    k = min(num, 1024)
                    b = fi.read(k * rec)
                    if len(b) < k * rec:
                        raise ValueError(f"{os.path.basename(src)} is damaged: it ends too early.")
                    if typ == 1:
                        hdrs = [b[i * rec:i * rec + 3] + b"\x01" for i in range(k)]
                        data = b"".join(b[i * rec + 3:(i + 1) * rec] for i in range(k))
                        out(rawgen.sectors(0, data, headers=hdrs))
                    else:
                        out(rawgen.mode2_sectors([b[i * rec:(i + 1) * rec] for i in range(k)], 1 if typ == 2 else 2))
                    num -= k
            if progress:
                progress(fi.tell(), total)
        want = fi.read(4)
        if len(want) < 4 or struct.unpack("<I", want)[0] != edc.value():
            raise ValueError(f"{os.path.basename(src)} is damaged: what it unpacks to doesn't match its check code.")


def chdman():
    """chdman (MAME's CHD tool): the mame-tools package on Linux, fetched from MAME's release on Windows."""
    import tools
    try:
        return tools.chdman()
    except Exception as e:                          # noqa: BLE001  shown to the user
        raise ValueError(f"CHD images need MAME's chdman: {e}") from e


def _unchd(src, work):
    cue = os.path.join(work, "chd.cue")
    r = subprocess.run([chdman(), "extractcd", "-i", src, "-o", cue, "-ob", os.path.join(work, "chd.bin"), "-f"],
                       capture_output=True, text=True, errors="replace", timeout=3600)
    if r.returncode or not os.path.exists(cue):
        raise ValueError(f"chdman couldn't unpack {os.path.basename(src)}: {(r.stderr or r.stdout)[-300:]}")
    return cue


def _decode_audio(path, work):
    """MP3/OGG/FLAC/other WAV in a CUE: decoded to raw CD audio with FFmpeg."""
    import tools
    dst = os.path.join(work, os.path.basename(path) + ".raw")
    r = subprocess.run([tools.ffmpeg(lambda *_: None), "-v", "error", "-y", "-i", path, "-f", "s16le", "-ar", "44100", "-ac", "2", dst],
                       capture_output=True, text=True, errors="replace", timeout=1800)
    if r.returncode:
        raise ValueError(f"FFmpeg couldn't decode {os.path.basename(path)}: {r.stderr[-300:]}")
    n = os.path.getsize(dst)
    if n % RAW:
        with open(dst, "ab") as f:
            f.write(bytes(RAW - n % RAW))
    return dst


# ---------------------------------------------------------------- writing
def _convert(chunk, size, mode, lba, k):
    if size == RAW:
        return chunk
    if size == 2048 and mode == "MODE1/2352":
        return rawgen.sectors(lba, chunk)
    if size == 2048:                                              # Mode 2 Form 1 user data only
        body = rawgen.mode2_sectors([b"\0\0\x08\0" + chunk[i * 2048:(i + 1) * 2048] for i in range(k)], 1)
    else:                                                         # 2336: Mode 2 without sync and address
        body = chunk
    return b"".join(SYNC + rawgen.header(lba + i, 2) + body[i * 2336:(i + 1) * 2336] for i in range(k))


def _zero(mode, lba, k):
    if mode == "AUDIO":
        return bytes(k * RAW)
    if mode == "MODE1/2352":
        return rawgen.sectors(lba, bytes(k * 2048))
    return b"".join(SYNC + rawgen.header(lba + i, 2) + bytes(2336) for i in range(k))


def track_names(base, n):
    if n == 1:
        return [base + ".bin"]
    w = 2 if n >= 10 else 1
    return [f"{base} (Track {i:0{w}d}).bin" for i in range(1, n + 1)]


def write_bincue(layout, out_dir, base, progress=None, batch=1024):
    """Write the redump-style tracks and CUE into out_dir. Returns {cue, bins, tracks: [(bin, mode)]}."""
    if layout.decode:
        work = tempfile.mkdtemp(prefix="unpack_", dir=out_dir)
        try:
            if layout.decode[0] == "ecm":
                _kind, src, sheet = layout.decode
                inner = os.path.join(work, os.path.basename(src)[:-4])
                unecm(src, inner, (lambda a, b: progress(a, b * 2)) if progress else None)
                if sheet:
                    shutil.copy2(sheet, os.path.join(work, os.path.basename(sheet)))
                    inner_layout = open_image(os.path.join(work, os.path.basename(sheet)))
                else:
                    inner_layout = _bare(inner)
            else:
                inner_layout = open_image(_unchd(layout.decode[1], work))
            inner_layout.notes = layout.notes + inner_layout.notes
            res = write_bincue(inner_layout, out_dir, base, progress, batch)
            layout.tracks, layout.notes = inner_layout.tracks, inner_layout.notes
            return res
        finally:
            hostos.rmtree(work, ignore_errors=True)
    work = None
    try:
        for t in layout.tracks:                                   # compressed audio tracks: decode first
            for p in t.pieces:
                if p.audio:
                    work = work or tempfile.mkdtemp(prefix="audio_", dir=out_dir)
                    p.path, p.audio = _decode_audio(p.audio, work), None
                    p.count = os.path.getsize(p.path) // RAW
        # LBAs after decoding (compressed audio lengths are only known now)
        lba = layout.tracks[0].lba if layout.tracks else 0
        for t in layout.tracks:
            t.lba = lba
            lba += t.sectors
        names = track_names(base, len(layout.tracks))
        total = sum(t.sectors for t in layout.tracks)
        done = 0
        cue = []
        for t, name in zip(layout.tracks, names):
            lba = t.lba
            with open(os.path.join(out_dir, name), "wb") as fo:
                for p in t.pieces:
                    left = p.count
                    if p.kind == "zero":
                        while left:
                            k = min(batch, left)
                            fo.write(_zero(t.mode, lba, k))
                            lba += k
                            left -= k
                            done += k
                            if progress:
                                progress(done, total)
                        continue
                    with open(p.path, "rb") as fi:
                        fi.seek(p.offset)
                        while left:
                            k = min(batch, left)
                            b = fi.read(k * p.stride)
                            if len(b) < k * p.stride:
                                b = b.ljust(k * p.stride, b"\0") if len(b) >= (k - 1) * p.stride + p.size else None
                            if b is None:
                                raise ValueError(f"{os.path.basename(p.path)} ended early (a download that was cut off?).")
                            if p.stride != p.size:
                                b = b"".join(b[i * p.stride:i * p.stride + p.size] for i in range(k))
                            fo.write(_convert(b, p.size, t.mode, lba, k))
                            lba += k
                            left -= k
                            done += k
                            if progress:
                                progress(done, total)
            cue.append(f'FILE "{name}" BINARY\n  TRACK {t.number:02d} {t.mode}\n')
            cue.append(f"    INDEX 00 00:00:00\n    INDEX 01 {_msf(t.pregap)}\n" if t.pregap else "    INDEX 01 00:00:00\n")
        cue_name = base + ".cue"
        with open(os.path.join(out_dir, cue_name), "w", encoding="utf-8", newline="\n") as f:
            f.write("".join(cue))
        return {"cue": cue_name, "bins": names, "tracks": [(n, t.mode) for n, t in zip(names, layout.tracks)]}
    finally:
        if work:
            hostos.rmtree(work, ignore_errors=True)
