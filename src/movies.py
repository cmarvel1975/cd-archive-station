"""Movies: back up home-video discs (and video files) into the library's movies folder.

What it reads
* DVD-Video   VIDEO_TS\\VTS_nn_k.VOB: one item per title set (the menus, VTS_nn_0 and VIDEO_TS.VOB, are kept
              in the original copy but not encoded).
* DVD-VR      DVD_RTAV\\VR_MOVIE.VRO: a DVD recorder or camcorder disc that was never finalized (MPEG-2 like a
              VOB; all recordings back to back).
* VCD / SVCD  MPEGAV\\AVSEQnn.DAT, MPEG2\\AVSEQnn.MPG|DAT. Windows hands these Mode 2 Form 2 files over as
              RIFF/CDXA with raw 2352-byte sectors; the MPEG data is cut out of each sector before encoding.
* Video files anything FFmpeg plays (MPG, VOB, AVI, MP4, MOV, MKV, WMV, ...) on a disc, in a folder, or a
              single file picked on the PC ("Add a movie file").

What it writes, following the same rules as games (one original per disc, real titles, Disc_NN folders):
    movies\\<Package>\\Disc_NN\\original\\               the disc's files exactly as read
    movies\\<Package>\\Disc_NN\\movie\\<Package>_Disc_NN.mp4    (or numbered parts when splitting is enabled)
    movies\\<Package>\\Disc_NN\\<Package>_Disc_NN.hashes.txt   SHA-256 of every file above
    movies\\<Package>\\Disc_NN\\recovery-manifest.json   what the disc gave: per file, every range that could not be read
    movies\\<Package>\\Disc_NN\\recovery.jsonl           the same, step by step while the disc was read
    movies\\<Package>\\Disc_NN\\movie.json, <Package>_Disc_NN.log

Unreadable sectors are stored as zeros and always counted as lost, never as saved. The checksums prove that the saved
files did not change later; nothing here claims that they equal the disc.

When a compatible libdvdcss runtime is explicitly supplied, physical DVD VOB files can be read from validated
UDF extents as decrypted access copies. Those files are labelled in the recovery manifest and are not described as
byte-identical raw disc data. Without the optional runtime, normal filesystem reads and recovery reporting apply.
"""
import datetime
import hashlib
import json
import os
import re
import hostos
import shutil
import stat
import subprocess
import time

import dvdifo
import readrecord
import tools
from dvdudf import DvdUdfSource, DvdUdfError

NO_WINDOW = 0x08000000 if os.name == "nt" else 0
SECTOR = 2048
VIDEO_EXT = (".mpg", ".mpeg", ".m1v", ".m2v", ".vob", ".dat", ".avi", ".mp4", ".m4v", ".mov", ".mkv", ".wmv",
             ".asf", ".flv", ".3gp", ".ts", ".m2ts", ".mts", ".dv", ".webm", ".ogv", ".divx", ".rm", ".rmvb", ".mod", ".tod",
             ".vro")


class Stopped(RuntimeError):
    """The person pressed Stop while the disc was being copied."""


class Encrypted(RuntimeError):
    pass


def safe_package(title):
    s = re.sub(r"[^A-Za-z0-9]+", "_", title).strip("_")
    return s[:60] or "Movie"


def _find(root, name):
    """Case-insensitive child of root, or None."""
    try:
        for n in os.listdir(root):
            if n.lower() == name.lower():
                return os.path.join(root, n)
    except OSError:
        pass
    return None


def _size(p):
    try:
        return os.path.getsize(p)
    except OSError:
        return 0

def _volume_label(source):
    """Read a Windows drive's volume label without changing the disc. Linux: desktops mount a disc under
    a folder named after its label (/media/<user>/<LABEL>)."""
    if os.name != "nt":
        mp = os.path.abspath(source)
        return os.path.basename(mp.rstrip("/")) if mp.startswith(("/media/", "/run/media/")) else ""
    root = os.path.splitdrive(os.path.abspath(source))[0] + os.sep
    if not re.fullmatch(r"[A-Za-z]:[\\\\/]", root):
        return ""
    try:
        import ctypes
        label = ctypes.create_unicode_buffer(261)
        ok = ctypes.windll.kernel32.GetVolumeInformationW(
            root, label, len(label), None, None, None, None, 0
        )
        return label.value.strip() if ok else ""
    except (AttributeError, OSError):
        return ""


def probe(path):
    """Duration in seconds (or None) through ffprobe, when FFmpeg is already downloaded."""
    exe = tools.ffprobe()
    if not exe:
        return None
    try:
        r = subprocess.run([exe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                           capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW)
        return round(float(r.stdout.strip().splitlines()[0]))
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def scan(source):
    """What can be backed up from a drive, folder or file:
    {source, kind: dvd|vcd|svcd|files, label, whole_disc, items: [{id, name, files, size}]}."""
    source = os.path.abspath(source)
    if os.path.isfile(source):
        if not source.lower().endswith(VIDEO_EXT):
            raise RuntimeError("That isn't a video file this app knows (MPG, VOB, AVI, MP4, MKV, ...).")
        n = os.path.basename(source)
        return {"source": source, "kind": "files", "label": os.path.splitext(n)[0], "whole_disc": False,
                "items": [{"id": "1", "name": n, "files": [source], "size": _size(source)}]}
    if not os.path.isdir(source):
        raise RuntimeError(f"Can't open {source}. Is the disc in the drive?")
    is_drive = len(source.rstrip("\\/")) <= 2
    label = (_volume_label(source) if is_drive else "") or os.path.basename(source.rstrip("\\/")) or source
    vts = _find(source, "VIDEO_TS")
    if vts:
        sets = {}
        for n in sorted(os.listdir(vts)):
            m = re.fullmatch(r"VTS_(\d\d)_([1-9])\.VOB", n, re.I)
            if m:
                sets.setdefault(m.group(1), []).append(os.path.join(vts, n))
        items = [{"id": k, "name": f"Title set {int(k)} ({len(v)} file{'s' if len(v) > 1 else ''})", "files": v,
                  "size": sum(_size(f) for f in v)} for k, v in sorted(sets.items())]
        if not items:
            raise RuntimeError("This DVD has a VIDEO_TS folder but no video in it (not finalized?).")
        _describe_titles(vts, items)
        return {"source": source, "kind": "dvd", "label": label, "whole_disc": is_drive, "items": items}
    rtav = _find(source, "DVD_RTAV")              # DVD recorder / camcorder disc never finalized (DVD-VR)
    if rtav:
        fs = [os.path.join(rtav, n) for n in sorted(os.listdir(rtav)) if n.lower().endswith(".vro")]
        fs = [f for f in fs if _size(f)]
        if fs:
            return {"source": source, "kind": "dvdvr", "label": label, "whole_disc": is_drive,
                    "items": [{"id": str(i + 1), "name": "All recordings (" + os.path.basename(f) + ")", "files": [f],
                               "size": _size(f)} for i, f in enumerate(fs)]}
    for folder, kind in (("MPEGAV", "vcd"), ("MPEG2", "svcd")):
        d = _find(source, folder)
        if d:
            fs = [os.path.join(d, n) for n in sorted(os.listdir(d)) if n.lower().endswith((".dat", ".mpg", ".mpeg"))]
            if fs:
                return {"source": source, "kind": kind, "label": label, "whole_disc": is_drive,
                        "items": [{"id": str(i + 1), "name": os.path.basename(f), "files": [f], "size": _size(f)}
                                  for i, f in enumerate(fs)]}
    items = []
    for dp, dns, fs in os.walk(source):
        dns.sort()
        for n in sorted(fs):
            if n.lower().endswith(VIDEO_EXT):
                p = os.path.join(dp, n)
                items.append({"id": str(len(items) + 1), "name": os.path.relpath(p, source), "files": [p], "size": _size(p)})
        if len(items) >= 200:
            break
    if not items:
        raise RuntimeError("No video found there (no VIDEO_TS, MPEGAV or MPEG2 folder and no video files).")
    return {"source": source, "kind": "files", "label": label, "whole_disc": is_drive, "items": items}


def _describe_titles(vts, items):
    """Length, chapters and languages of each title set from its IFO, and which one is the main feature: the
    longest (the biggest VOB is often a looping menu or the extras on a home-made DVD). A title set that plays
    one chain per episode counts all its episodes together (dvdifo.title_play)."""
    for it in items:
        ifo = _find(vts, f"VTS_{it['id']}_0.IFO")
        info = dvdifo.read_vts(ifo) if ifo else None
        if not info or not info["pgcs"]:
            continue
        main = info["title"]
        it.update(seconds=main["seconds"], chapters=main["chapters"], audio=info["audio"], subs=info["subs"],
                  name=f"Title set {int(it['id'])} · {dvdifo.summary(info)}")
    timed = [it for it in items if it.get("seconds")]
    if timed:
        max(timed, key=lambda it: it["seconds"])["main"] = True


def chapter_metadata(starts, duration):
    """FFmpeg metadata file text with one chapter per start time (seconds), the last ending at duration."""
    starts = sorted({int(x) for x in starts if 0 <= x < duration})
    out = [";FFMETADATA1"]
    for i, a in enumerate(starts):
        b = starts[i + 1] if i + 1 < len(starts) else int(duration)
        out += ["[CHAPTER]", "TIMEBASE=1/1000", f"START={a * 1000}", f"END={b * 1000}", f"title=Chapter {i + 1}"]
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- copy protection check (detect only)
def _scrambled(buf):
    """True if an MPEG-2 program-stream pack in buf has its PES scrambling bits set (CSS)."""
    i = buf.find(b"\x00\x00\x01\xba")
    while i != -1 and i + 20 < len(buf):
        if buf[i + 4] & 0xC0 == 0x40:                         # MPEG-2 pack header
            j = i + 14 + (buf[i + 13] & 7)
            if j + 7 <= len(buf) and buf[j:j + 3] == b"\x00\x00\x01" and (0xC0 <= buf[j + 3] <= 0xEF or buf[j + 3] == 0xBD):
                if buf[j + 6] & 0x30:
                    return True
        i = buf.find(b"\x00\x00\x01\xba", i + 4)
    return False


SPOTS = 16                                     # sectors sampled per title-set file
CSS_REFUSED = "This DVD is copy-protected (CSS), so the drive won't hand over its video. CD Archive Station " \
              "doesn't remove copy protection, so it can't make an MP4 from this disc. Home-made DVDs and " \
              "video files work."


def _is_css_code(code):
    """True for Windows' DVD copy-protection answers: STG_E_STATUS_COPY_PROTECTION_FAILURE (0x80030305)
    to STG_E_CSS_REGION_MISMATCH / RESETS_EXHAUSTED (0x8003030A-B), e.g. "the sector is encrypted"."""
    return 0x80030305 <= (code or 0) & 0xFFFFFFFF <= 0x8003030B


def _read_sector(path, offset):
    with open(path, "rb", buffering=0) as fh:
        fh.seek(offset)
        return fh.read(SECTOR)


def _copy_protection_error(path, offset):
    """Read one sector the Windows way to learn why it failed (Python only reports EINVAL)."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes as w
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateFileW.restype = w.HANDLE
        k.VirtualAlloc.restype = ctypes.c_void_p
        h = k.CreateFileW(str(path), 0x80000000, 1, None, 3, 0x20000000, None)      # unbuffered read
        if not h or h == ctypes.c_void_p(-1).value:
            return False
        buf = k.VirtualAlloc(None, SECTOR, 0x3000, 4)
        try:
            hi = w.LONG(offset >> 32)
            k.SetFilePointer(w.HANDLE(h), w.LONG(offset & 0xFFFFFFFF), ctypes.byref(hi), 0)
            n = w.DWORD()
            if k.ReadFile(w.HANDLE(h), ctypes.c_void_p(buf), SECTOR, ctypes.byref(n), None):
                return False
            return _is_css_code(ctypes.get_last_error())
        finally:
            k.VirtualFree(ctypes.c_void_p(buf), 0, 0x8000)
            k.CloseHandle(w.HANDLE(h))
    except (OSError, AttributeError, ValueError):
        return False


def check_not_encrypted(vobs):
    """Raise Encrypted for a CSS-protected DVD, in seconds. Samples SPOTS sectors spread over each title-set file.
    A protected disc shows as scrambled data, as Windows' copy-protection answer, or as most spots refused (the few
    plain sectors of a protected movie are its navigation packs, so a 3-spot check could miss it)."""
    tried = refused = 0
    for f in vobs:
        n = _size(f) // SECTOR
        if not n:
            continue
        for k in sorted({n * j // SPOTS for j in range(SPOTS)}):
            tried += 1
            try:
                buf = _read_sector(f, k * SECTOR)
            except OSError:
                refused += 1
                if _copy_protection_error(f, k * SECTOR):
                    raise Encrypted(CSS_REFUSED)
                continue
            if _scrambled(buf):
                raise Encrypted(CSS_REFUSED)
    if tried and refused * 2 > tried:
        raise Encrypted("The drive refuses to read most of this DVD's video, which is what a copy-protected (CSS) "
                        "commercial DVD does. CD Archive Station doesn't remove copy protection, so it can't make an "
                        "MP4 from this disc. If it is a home-made DVD, clean it and try again.")


# ---------------------------------------------------------------- copying with bad-sector tolerance
def _recovery_event(path, event, **fields):
    """Append one durable JSONL event without allowing logging failure to abort preservation."""
    if not path:
        return
    record = {"timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
              "event": event, **fields}
    try:
        with open(path, "a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, sort_keys=True, default=str) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
    except OSError:
        pass


BAD_RUN = 32       # sectors that fail in a row (about 20 s on a real drive) before the copy skips ahead
SKIP_MAX = 4096    # the longest jump over a bad area, in sectors (8 MB)


def _read_at(fi, off, n, attempts):
    """Read n bytes at off, up to attempts times. Returns (bytes or None, attempts used, last error)."""
    last = ""
    for attempt in range(1, attempts + 1):
        try:
            fi.seek(off)
            data = fi.read(n)
            if len(data) == n:
                return data, attempt, ""
            last = f"short read: {len(data)} of {n} bytes"
        except OSError as exc:
            last = str(exc)
        time.sleep(0.2)
    return None, attempts, last


def _open_src(path):
    return open(path, "rb", buffering=0)


def copy_file(src, dst, progress=None, log=print, recovery_log=None, open_src=_open_src, record=None):
    """Copy src to dst, recording failed ranges, retries and zero substitutions in JSONL.

    A short bad patch is read sector by sector, 3 tries each. After BAD_RUN failed sectors in a row the copy
    jumps ahead in growing steps (writing zeros) until a sector reads again, like ddrescue, so a long scratch
    costs seconds instead of hours. At the end every skipped area is read again from both of its edges, one
    try a sector, until BAD_RUN fail in a row; the middle of a long bad area stays zeros.

    Returns the number of unreadable sectors (zeros in dst). The destination is always the expected source size.
    record (a dict) gets what recovery-manifest.json keeps: bytes, unreadable_sectors, unreadable_ranges
    ([{offset, length}]) and recovered_sectors (read after a failed try).
    """
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    size, bad = os.path.getsize(src), 0            # an unknown size is an error, not an empty file
    lost, recovered = [], 0                        # [start, end) ranges that stay zeros; sectors saved by a retry
    chunk = 1024 * 1024
    name = os.path.basename(src)
    _recovery_event(recovery_log, "file_started", source=name, expected_bytes=size)
    zero = b"\x00" * SECTOR
    skipped = []                                   # [start, end) byte ranges written as zeros untried
    with open_src(src) as fi, open(dst + ".part", "wb") as fo:
        pos, run = 0, 0

        def put(data):
            nonlocal pos
            fo.write(data)
            pos += len(data)
            if progress:
                progress(len(data))
        while pos < size:
            if run >= BAD_RUN:                     # skip ahead over a bad area
                start, jump = pos, BAD_RUN
                while pos < size:
                    probe = min(pos + jump * SECTOR, (size - 1) // SECTOR * SECTOR)
                    while pos < probe:
                        put(b"\x00" * min(chunk, probe - pos))
                    n = min(SECTOR, size - pos)
                    data, _, _ = _read_at(fi, pos, n, 1)
                    if data is not None:
                        break
                    put(zero[:n])
                    jump = min(jump * 2, SKIP_MAX)
                bad += (pos - start + SECTOR - 1) // SECTOR
                skipped.append([start, pos])
                _recovery_event(recovery_log, "range_skipped", source=name, offset=start, length=pos - start,
                                replacement="zero_bytes", reason=f"{BAD_RUN} sectors in a row could not be read")
                run = 0
                continue
            want = min(chunk, size - pos)
            data, _, err = _read_at(fi, pos, want, 1)
            if data is not None:
                put(data)
                continue
            _recovery_event(recovery_log, "range_read_failed", source=name, offset=pos, length=want,
                            error=err, fallback="sector_retries")
            end = pos + want
            while pos < end and run < BAD_RUN:
                n = min(SECTOR, end - pos)
                data, attempts, err = _read_at(fi, pos, n, 3)
                if data is None:
                    bad += 1
                    run += 1
                    lost.append((pos, pos + n))
                    _recovery_event(recovery_log, "sector_substituted", source=name, offset=pos, length=n,
                                    attempts=3, replacement="zero_bytes", error=err)
                    put(zero[:n])
                else:
                    run = 0
                    recovered += 1
                    _recovery_event(recovery_log, "sector_recovered", source=name, offset=pos, length=n,
                                    attempts=attempts)
                    put(data)
        for start, end in skipped:                 # come back: read each skipped area in from both edges
            got = set()
            for offs in (range(start, end, SECTOR), range((end - 1) // SECTOR * SECTOR, start - 1, -SECTOR)):
                fails = 0
                for off in offs:
                    if off in got:
                        break
                    n = min(SECTOR, size - off)
                    fo.seek(off)
                    data, _, _ = _read_at(fi, off, n, 1)
                    if data is None:
                        fails += 1
                        if fails >= BAD_RUN:
                            break
                        continue
                    fails = 0
                    fo.write(data)
                    got.add(off)
                    _recovery_event(recovery_log, "sector_recovered", source=name, offset=off, length=n,
                                    attempts=1, retry="edges of a skipped area")
            bad -= len(got)
            recovered += len(got)
            lost += [(off, min(off + SECTOR, size)) for off in range(start, end, SECTOR) if off not in got]
        fo.seek(0, os.SEEK_END)
        fo.flush()
        os.fsync(fo.fileno())                      # on the disk before it gets its real name
    os.replace(dst + ".part", dst)
    try:
        shutil.copystat(src, dst)
        os.chmod(dst, stat.S_IREAD | stat.S_IWRITE)       # not the disc's read-only mark: it would block deleting it
    except OSError:
        pass
    actual = _size(dst)
    if record is not None:
        ranges = []
        for start, end in sorted(lost):
            if ranges and ranges[-1]["offset"] + ranges[-1]["length"] == start:
                ranges[-1]["length"] += end - start
            else:
                ranges.append({"offset": start, "length": end - start})
        record.update(bytes=size, unreadable_sectors=bad, unreadable_ranges=ranges, recovered_sectors=recovered)
    _recovery_event(recovery_log, "file_completed", source=name, expected_bytes=size,
                    actual_bytes=actual, unreadable_sectors=bad, size_matches=(actual == size))
    if actual != size:
        raise RuntimeError(f"{name} was not written completely ({actual:,} of {size:,} bytes). Check the library's disk.")
    if bad:
        log(f"  {name}: {bad} unreadable sector(s) written as zeros")
    return bad


_MENU = re.compile(r"(?i)^(VIDEO_TS|VTS_\d\d_0)\.VOB$")


def copy_order(files):
    """The order to copy a disc's files in: a DVD's menus (VIDEO_TS.VOB, VTS_nn_0.VOB) last, so the movie itself
    is safe first when the menus sit on a damaged part of the disc. Everything else keeps its order."""
    return sorted(files, key=lambda f: bool(_MENU.match(os.path.basename(f))))


# ---------------------------------------------------------------- VCD/SVCD: MPEG out of CDXA
def cdxa_to_mpeg(src, dst):
    """Write the MPEG program stream carried in a RIFF/CDXA .DAT (raw 2352-byte Mode 2 sectors).
    Returns False if src isn't CDXA (then it is plain MPEG already)."""
    with open(src, "rb") as f:
        head = f.read(44)
        if len(head) < 44 or head[:4] != b"RIFF" or head[8:12] != b"CDXA":
            return False
        f.seek(12)
        while True:                                   # find the data chunk
            h = f.read(8)
            if len(h) < 8:
                return False
            cid, ln = h[:4], int.from_bytes(h[4:], "little")
            if cid == b"data":
                break
            f.seek(ln + (ln & 1), 1)
        with open(dst, "wb") as o:
            left = ln
            while left >= 2352:
                s = f.read(2352)
                if len(s) < 2352:
                    break
                left -= 2352
                sub = s[18]                           # submode byte of the XA subheader
                if sub & 0x20:                        # Form 2: 2324 bytes of payload
                    pay = s[24:24 + 2324]
                else:                                 # Form 1: 2048
                    pay = s[24:24 + 2048]
                if sub & 0x0E or pay[:4] == b"\x00\x00\x01\xba":   # video/audio/data sectors; skip empty ones
                    o.write(pay)
    return True


# ---------------------------------------------------------------- encoding
QUALITY = {"best": ("16", "slow"), "high": ("18", "slow"), "good": ("21", "medium"), "small": ("24", "medium")}
NVENC_CQ = {"best": "19", "high": "21", "good": "23", "small": "25"}
# SVT-AV1 CRF (0-63) and preset (lower = slower, better): CRF 24 keeps DVD grain and edges; preset 6 is the
# usual quality/speed balance and runs faster than real time on a 4-core PC at DVD size.
AV1_QUALITY = {"best": ("24", "6"), "high": ("27", "6"), "good": ("30", "7"), "small": ("35", "8")}
X265_QUALITY = {"best": ("18", "slow"), "high": ("20", "slow"), "good": ("23", "medium"), "small": ("26", "medium")}
NVENC_AV1_CQ = {"best": "26", "high": "29", "good": "32", "small": "36"}
# Video codecs, best first: AV1 is about half the size of H.264 (DivX-era MPEG-4 is bigger still) at the same
# picture, and royalty-free; HEVC is close to AV1 and plays on older TVs; H.264 plays everywhere.
CODECS = {
    "av1": {"cpu": "libsvtav1", "gpu": "av1_nvenc", "name": "SVT-AV1", "label": "AV1"},
    "hevc": {"cpu": "libx265", "gpu": "hevc_nvenc", "name": "x265", "label": "HEVC (H.265)"},
    "h264": {"cpu": "libx264", "gpu": "h264_nvenc", "name": "x264", "label": "H.264"},
}
CODEC_ORDER = ("av1", "hevc", "h264")
PIX_FMT = {"av1": "yuv420p10le", "hevc": "yuv420p", "h264": "yuv420p"}   # 10-bit AV1 avoids banding, costs nothing


def _encoder_args(mode, quality, codec="h264"):
    codec = codec if codec in CODECS else "h264"
    if mode == "gpu":
        cq = (NVENC_AV1_CQ if codec == "av1" else NVENC_CQ).get(quality, NVENC_CQ["best"])
        a = ["-c:v", CODECS[codec]["gpu"], "-preset", "p5", "-rc", "vbr", "-cq:v", cq, "-b:v", "0"]
        return a + (["-tag:v", "hvc1"] if codec == "hevc" else [])
    if codec == "av1":
        crf, preset = AV1_QUALITY.get(quality, AV1_QUALITY["best"])
        return ["-c:v", "libsvtav1", "-crf", crf, "-preset", preset, "-g", "240"]
    if codec == "hevc":
        crf, preset = X265_QUALITY.get(quality, X265_QUALITY["best"])
        return ["-c:v", "libx265", "-crf", crf, "-preset", preset, "-tag:v", "hvc1",
                "-x265-params", "log-level=error"]
    crf, preset = QUALITY.get(quality, QUALITY["best"])
    return ["-c:v", "libx264", "-crf", crf, "-preset", preset]


_ENCODERS = {}


def encoders(ff):
    """The video encoders this FFmpeg build has, from `ffmpeg -encoders` (cached per run; empty when unknown)."""
    if ff in _ENCODERS:
        return _ENCODERS[ff]
    names = set()
    try:
        r = subprocess.run([ff, "-hide_banner", "-encoders"], capture_output=True, text=True, errors="replace",
                           timeout=30, creationflags=NO_WINDOW)
        for line in (r.stdout or "").splitlines():
            m = re.match(r"\s*V\S*\s+(\S+)", line)
            if m:
                names.add(m.group(1))
    except (OSError, subprocess.SubprocessError):
        pass
    _ENCODERS[ff] = names
    return names


def pick_codec(codec, available):
    """(codec, why): the chosen codec when this FFmpeg can encode it, else the best one it can (why says so).
    Unknown names (an old "divx" setting) mean AV1. With an unknown encoder list the choice is kept."""
    codec = codec if codec in CODECS else "av1"
    if not available or CODECS[codec]["cpu"] in available:
        return codec, ""
    for other in CODEC_ORDER:
        if other != codec and CODECS[other]["cpu"] in available:
            return other, (f"This FFmpeg has no {CODECS[codec]['name']} encoder, so the movie is made with "
                           f"{CODECS[other]['name']} ({CODECS[other]['label']}) instead.")
    return codec, ""


def _split_mp4(ff, out, target_mb, log=print):
    """Split a completed MP4 at keyframes into independently playable parts."""
    target = int(target_mb or 0) * 1024 * 1024
    if not target or _size(out) <= target:
        return [out]
    duration = probe(out)
    if not duration:
        raise RuntimeError("Cannot split this movie because its duration could not be read.")
    stem = out[:-4] if out.lower().endswith(".mp4") else out
    prefix = os.path.basename(stem) + "_Part_"
    segment_time = max(10.0, duration * target / _size(out) * 0.82)
    parts = []
    for stale in os.listdir(os.path.dirname(out)):
        if stale.startswith(prefix) and stale.lower().endswith('.mp4'):
            try:
                os.remove(os.path.join(os.path.dirname(out), stale))
            except OSError:
                pass
    for attempt in range(8):
        for part in parts:
            try:
                os.remove(part)
            except OSError:
                pass
        pattern = stem + "_Part_%02d.mp4"
        cmd = [ff, "-hide_banner", "-nostdin", "-y", "-i", out, "-map", "0", "-c", "copy",
               "-f", "segment", "-segment_format", "mp4", "-reset_timestamps", "1",
               "-segment_time", f"{segment_time:.3f}", pattern]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=max(300, duration * 3),
                                creationflags=NO_WINDOW)
        parts = sorted(os.path.join(os.path.dirname(out), n) for n in os.listdir(os.path.dirname(out))
                       if n.startswith(prefix) and n.lower().endswith(".mp4"))
        if result.returncode != 0 or len(parts) < 2:
            for part in parts:
                try:
                    os.remove(part)
                except OSError:
                    pass
            detail = (result.stderr or "").strip().splitlines()
            raise RuntimeError("FFmpeg could not split the movie: " + (detail[-1] if detail else f"exit {result.returncode}"))
        if max(_size(part) for part in parts) <= target:
            break
        segment_time *= 0.72
    if max(_size(part) for part in parts) > target:
        for part in parts:
            try:
                os.remove(part)
            except OSError:
                pass
        raise RuntimeError("Could not split the movie below the requested size. The complete MP4 is retained for retry.")
    os.remove(out)
    return parts


_NVENC = {}


def nvenc_ready(ff, codec="h264"):
    """(True, "") when this PC can really encode with NVIDIA NVENC: a one-second test encode, because
    the encoder is listed in every FFmpeg build even when there is no NVIDIA card or the driver is too
    old for it (a GTX 10-series on its last driver, 58x, can't run FFmpeg 9's NVENC). AV1 needs an RTX 40
    or newer and HEVC a GTX 900 or newer, so each codec is tested on its own. Cached per run."""
    codec = codec if codec in CODECS else "h264"
    key = (ff, codec)
    if key in _NVENC:
        return _NVENC[key]
    try:
        r = subprocess.run([ff, "-hide_banner", "-nostdin", "-f", "lavfi", "-i", "testsrc2=size=320x240:duration=1",
                            "-c:v", CODECS[codec]["gpu"], "-f", "null", "-"], capture_output=True, text=True,
                           errors="replace", timeout=60, creationflags=NO_WINDOW)
        err = r.stderr or ""
        if r.returncode == 0:
            res = (True, "")
        elif "minimum required Nvidia driver" in err:
            m = re.search(r"minimum required Nvidia driver for nvenc is ([\d.]+)", err)
            res = (False, "The NVIDIA driver is too old for GPU encoding" + (f" (needs {m.group(1)} or newer)." if m else "."))
        else:
            res = (False, f"No NVIDIA GPU encoder for {CODECS[codec]['label']} is available on this PC.")
    except (OSError, subprocess.SubprocessError):
        res = (False, "The NVIDIA GPU encoder could not be checked.")
    _NVENC[key] = res
    return res


def encode(ff, inputs, out, quality="best", progress=None, log=print, duration=None,
           encoder="auto", split_mb=0, codec="av1", chapters=None):
    """Encode one continuous MP4 (AV1, HEVC or H.264 video + AAC audio). Automatic prefers the NVIDIA encoder
    for the codec and falls back to the CPU encoder; a codec this FFmpeg lacks falls back to the next best."""
    src = inputs[0] if len(inputs) == 1 else "concat:" + "|".join(inputs)
    codec, why = pick_codec(codec, encoders(ff))
    if why:
        log(why)
    cpu_name = CODECS[codec]["name"]
    modes = ["cpu"]
    if encoder in ("auto", "gpu"):
        ok, why = nvenc_ready(ff, codec)
        if ok:
            modes = ["gpu", "cpu"] if encoder == "auto" else ["gpu"]
        elif encoder == "gpu":
            raise RuntimeError(why + " Choose Automatic or CPU.")
        else:
            log(why + f" Using the CPU ({cpu_name}).")
    import threading
    temp = out + ".part.mp4"
    meta = None
    if chapters and len(chapters) > 1 and duration:
        meta = out + ".chapters.txt"
        with open(meta, "w", encoding="utf-8") as f:
            f.write(chapter_metadata(chapters, duration))
    try:
        last_error = "unknown FFmpeg error"
        for mode in modes:
            try:
                os.remove(temp)
            except OSError:
                pass
            cmd = [ff, "-hide_banner", "-nostdin", "-y", "-fflags", "+genpts+discardcorrupt",
                   "-err_detect", "ignore_err", "-i", src] + (["-f", "ffmetadata", "-i", meta] if meta else []) + \
                  ["-map", "0:v:0", "-map", "0:a?"] + (["-map_chapters", "1"] if meta else []) + \
                  ["-sn", "-dn", "-vf", "bwdif=mode=send_frame:deint=interlaced"]
            cmd += _encoder_args(mode, quality, codec)
            cmd += ["-pix_fmt", PIX_FMT[codec] if mode == "cpu" else "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
                    "-progress", "pipe:1", "-nostats", "-loglevel", "error", temp]
            process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                       errors="replace", creationflags=NO_WINDOW,
                                       env=dict(os.environ, SVT_LOG="1"))   # SVT-AV1: errors only in the log
            errors = []
            threading.Thread(target=lambda: errors.extend(process.stderr.read().splitlines()), daemon=True).start()
            for line in process.stdout:
                if line.startswith("out_time_us=") and progress and duration:
                    try:
                        progress(min(1.0, int(line.split("=")[1]) / 1e6 / duration))
                    except ValueError:
                        pass
            code = process.wait()
            for line in errors[-20:]:
                log("ffmpeg: " + line)
            if code == 0 and _size(temp) >= 1024:
                os.replace(temp, out)
                log(f"encoded {CODECS[codec]['label']} with " + ("NVIDIA NVENC" if mode == "gpu" else f"the CPU ({cpu_name})"))
                break
            last_error = errors[-1] if errors else f"exit {code}"
            try:
                os.remove(temp)
            except OSError:
                pass
            if mode == "gpu" and "cpu" in modes:
                log(f"NVIDIA encoding failed; retrying with the CPU ({cpu_name}).")
                continue
            raise RuntimeError("FFmpeg could not encode this video: " + last_error)
        else:
            raise RuntimeError("FFmpeg could not encode this video: " + last_error)
    finally:
        if meta:
            try:
                os.remove(meta)
            except OSError:
                pass
    return _split_mp4(ff, out, split_mb, log)



def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()


def next_disc(movies_root, package):
    d = os.path.join(movies_root, package)
    try:
        nums = [int(n[5:]) for n in os.listdir(d) if re.fullmatch(r"Disc_\d+", n)]
    except OSError:
        nums = []
    return max(nums, default=0) + 1


def _leads_off(path, root):
    """True for a link whose target is not on the disc."""
    if not os.path.islink(path):
        return False
    real, top = os.path.realpath(path), os.path.realpath(root)
    try:
        return os.path.commonpath([real, top]) != top
    except ValueError:                             # another drive (Windows)
        return True


def _source_problem(path, root):
    """"" when the disc lets this file be opened, else why not (3 tries, like a sector). A link that leads off the disc
    is not followed: on Linux a disc can carry one to any file of this computer."""
    if _leads_off(path, root):
        return "a link that points outside the disc"
    why = ""
    for _ in range(3):
        try:
            os.path.getsize(path)
            with _open_src(path):
                return ""
        except OSError as e:
            why = e.strerror or str(e)
        time.sleep(0.2)
    return why


def _copy_folders(folders, src_root, orig):
    """The disc's folders, empty ones too (a DVD's AUDIO_TS), with the disc's dates. Dates are a nicety: a file system
    that refuses them does not fail the copy."""
    for d in folders:
        target = os.path.join(orig, os.path.relpath(d, src_root))
        os.makedirs(target, exist_ok=True)
    for d in sorted(folders, key=len, reverse=True):
        try:
            st = os.stat(d)
            os.utime(os.path.join(orig, os.path.relpath(d, src_root)), ns=(st.st_atime_ns, st.st_mtime_ns))
        except OSError:
            pass


def _modified(path):
    try:
        t = datetime.datetime.fromtimestamp(os.path.getmtime(path), datetime.timezone.utc)
        return t.isoformat(timespec="seconds")
    except (OSError, OverflowError, ValueError):
        return ""


def _discard_copy(dest, base, fresh):
    """Remove a copy that did not finish: an incomplete original is not an archive. A disc folder that was already
    there keeps everything this copy did not write."""
    if fresh:
        hostos.rmtree(dest, ignore_errors=True)
        try:
            os.rmdir(os.path.dirname(dest))
        except OSError:
            pass
        return
    hostos.rmtree(os.path.join(dest, "original"), ignore_errors=True)
    for n in (COPYING, "recovery.jsonl", readrecord.NAME, base + ".hashes.txt"):
        try:
            os.remove(os.path.join(dest, n))
        except OSError:
            pass


def backup(scan_result, item_ids, movies_root, title, disc=None, keep_original=True, quality="best",
           log=print, status=print, app_version="", encoder="auto", split_mb=0, codec="av1", stop=None):
    """Copy and encode, always retaining originals. keep_original remains for API compatibility only.

    stop() is asked while the disc is copied; True ends the copy (Stopped) and the half copy is removed.

    status(text, fraction 0..1) drives the progress bar. Returns the movie.json dict.
    """
    title = re.sub(r"[\x00-\x1f<>:\"/\\|?*]", "", title).strip()[:80] or scan_result["label"]
    package = safe_package(title)
    disc = int(disc or next_disc(movies_root, package))
    base = f"{package}_Disc_{disc:02d}"
    dest = os.path.join(movies_root, package, f"Disc_{disc:02d}")
    lib = os.path.realpath(movies_root)
    src_real = os.path.realpath(scan_result["source"])
    if src_real == lib or src_real.startswith(lib.rstrip(os.sep) + os.sep):
        raise RuntimeError("That is already in the movie library. To make its movie again, use "
                           "\"Make the movie again\" on that disc in the list.")
    if os.path.exists(os.path.join(dest, "movie.json")):
        raise RuntimeError(f"{title} disc {disc} is already in the library. Pick another disc number.")
    waiting = os.path.join(dest, "original")
    if os.path.isdir(waiting):
        if not _interrupted(dest):
            raise RuntimeError(f"{title} disc {disc} has a saved original from a try that did not finish. Use \"Make the movie "
                               "again\" on it in the list (no disc needed), or pick another disc number.")
    items = [i for i in scan_result["items"] if i["id"] in set(item_ids)] or scan_result["items"]
    fresh = not os.path.exists(dest)
    os.makedirs(dest, exist_ok=True)
    logf = open(os.path.join(dest, base + ".log"), "a", encoding="utf-8")

    def L(m):
        line = time.strftime("%H:%M:%S ") + m
        logf.write(line + "\n")
        logf.flush()
        log(m)
    started = False                              # True from the first change to what the disc folder holds
    L(f"CD Archive Station {app_version}: movie backup of {scan_result['source']} ({scan_result['kind']}) as {title} disc {disc}")
    original_complete = False
    udf_source = None
    try:
        if scan_result["kind"] in ("dvd", "dvdvr"):
            status("Checking the disc…", 0)
        # UDF descriptors are read without decryption; mapped VOB sectors use the
        # optional libdvdcss key/decrypt path. Mounted folders remain filesystem reads.
        if scan_result["kind"] == "dvd" and scan_result["whole_disc"]:
            device = DvdUdfSource.device_from_source(scan_result["source"])
            if device:
                try:
                    udf_source = DvdUdfSource(device).open()
                    L("Optional libdvdcss UDF access enabled for " + device +
                      "; mapped VOBs are decrypted access copies.")
                except DvdUdfError as exc:
                    L("Optional libdvdcss UDF access unavailable; using filesystem reads: " + str(exc))
                    udf_source = None
        ff = tools.ffmpeg(log=lambda m: status(m, 0))
        # 1. the original: the whole disc as it is, or the picked files
        src_root = scan_result["source"] if os.path.isdir(scan_result["source"]) else os.path.dirname(scan_result["source"])
        folders, unlisted, linked = [], [], []
        if scan_result["whole_disc"]:
            files = []
            for dp, dns, fs in os.walk(src_root, onerror=unlisted.append):
                dns.sort()
                for d in [os.path.join(dp, d) for d in dns]:
                    if not os.path.islink(d):
                        folders.append(d)
                    elif _leads_off(d, src_root):
                        linked.append({"path": _rel(d, src_root), "error": "a link that points outside the disc"})
                    else:                            # what it shows is copied under its real name
                        L(f"  {_rel(d, src_root)} is a link to another folder of the disc: not copied twice")
                files += [os.path.join(dp, f) for f in sorted(fs)]
        else:
            files = [f for i in items for f in i["files"]]
            if scan_result["kind"] in ("dvd", "dvdvr"):   # keep the menus and IFO/BUP (VR_MANGR) too
                vts = os.path.dirname(items[0]["files"][0])
                files = sorted({*files, *(os.path.join(vts, n) for n in os.listdir(vts))})
        orig = os.path.join(dest, "original")
        recovery_log = os.path.join(dest, "recovery.jsonl")
        total = sum(_size(f) for f in files) or 1
        done = [0]
        bad = 0
        copied, records, not_copied = {}, [], []
        unlisted = [{"path": _rel(e.filename or src_root, src_root), "error": e.strerror or str(e)} for e in unlisted] + linked
        for u in unlisted:
            L(f"  folder {u['path']} can't be read ({u['error']}): whatever it holds is not in the copy")
        needed = {f for i in items for f in i["files"]}
        files += sorted(needed - set(files))     # in a folder that can't be listed any more: still try them
        started = True
        if os.path.isdir(waiting):
            hostos.rmtree(waiting)               # a copy cut off half way is no archive: the disc is read again
        for n in ("recovery.jsonl", readrecord.NAME, base + ".hashes.txt"):
            if os.path.exists(os.path.join(dest, n)):
                os.remove(os.path.join(dest, n))
        readrecord.write_atomic(os.path.join(dest, COPYING), "The disc is being copied. If this file is still here, "
                                                             "the copy was cut off.\n")

        def prog(n):
            if stop and stop():
                raise Stopped("Stopped. Nothing from this copy was kept: put the disc in and start again.")
            done[0] += n
            status(f"Copying the original: {done[0] * 100 // total}%", 0.45 * done[0] / total)
        for f in copy_order(files):              # the movie first, the DVD menus last
            rel = os.path.relpath(f, src_root)
            target = os.path.join(orig, rel)
            relative_path = _rel(f, src_root)
            mapped_vob = (udf_source.find(relative_path)
                          if udf_source is not None and f.lower().endswith(".vob") else None)
            # A mapped VOB may be unreadable through the mounted filesystem precisely
            # because Windows refuses encrypted sectors; let the UDF reader handle it.
            why = "" if mapped_vob is not None else _source_problem(f, src_root)
            if why:
                _recovery_event(recovery_log, "file_not_copied", source=os.path.basename(f), error=why)
                L(f"  {rel} can't be opened on the disc ({why}): it is not in the copy")
                if f in needed:
                    raise RuntimeError(f"{os.path.basename(f)} can't be opened on the disc ({why}), so the movie can't "
                                       "be made. Clean the disc and try again.")
                not_copied.append({"path": _rel(f, src_root), "error": why})
                continue
            record = {"path": relative_path, "modified": _modified(f)}
            if mapped_vob is not None:
                    mapped = mapped_vob
                    extents = [{"lba": x.lba, "length": x.length} for x in mapped.extents]
                    try:
                        stream = udf_source.open_vob(record["path"])
                        _recovery_event(recovery_log, "file_started", source=record["path"],
                                        expected_bytes=mapped.size, copy_method="libdvdcss_udf",
                                        decrypted=True, device=udf_source.device, lba_extents=extents)
                        written = stream.write_to(target, progress=prog)
                        record.update(bytes=written, unreadable_sectors=0, unreadable_ranges=[],
                                      recovered_sectors=0, copy_method="libdvdcss_udf", decrypted=True,
                                      device=udf_source.device, lba_extents=extents)
                        _recovery_event(recovery_log, "file_completed", source=record["path"], bytes=written,
                                        unreadable_sectors=0, copy_method="libdvdcss_udf", decrypted=True)
                        copied[f] = target
                        records.append(record)
                        L("  " + record["path"] + ": read " + str(written) +
                          " bytes from validated UDF extents (decrypted access copy)")
                        continue
                    except Exception as exc:
                        _recovery_event(recovery_log, "file_not_copied", source=record["path"],
                                        copy_method="libdvdcss_udf", decrypted=True, error=str(exc))
                        L("  " + record["path"] + " could not be read through libdvdcss UDF extents: " + str(exc))
                        if f in needed:
                            raise RuntimeError(os.path.basename(f) +
                                               " could not be read completely through the optional libdvdcss UDF reader. "
                                               "No incomplete VOB was saved.")
                        # An unselected VOB may still be readable through the mounted
                        # filesystem. Try that independent path, but never label it as
                        # decrypted or as a libdvdcss access copy.
                        why = _source_problem(f, src_root)
                        if why:
                            _recovery_event(recovery_log, "file_not_copied", source=record["path"],
                                            copy_method="filesystem", error=why,
                                            libdvdcss_error=str(exc))
                            not_copied.append({"path": record["path"],
                                               "error": "libdvdcss UDF read failed: " + str(exc) +
                                                        "; filesystem fallback unavailable: " + why})
                            continue
                        _recovery_event(recovery_log, "filesystem_fallback", source=record["path"],
                                        after="libdvdcss_udf", decrypted=False)
            bad += copy_file(f, target, prog, L, recovery_log=recovery_log, record=record)
            copied[f] = target
            records.append(record)
        _copy_folders(folders, src_root, orig)
        L(f"original: {len(records)} of {len(files)} file(s), {total} bytes, {bad} unreadable sector(s)")
        original_complete = True
        os.remove(os.path.join(dest, COPYING))
        for n, record in enumerate(records, 1):
            status(f"Writing checksums of the saved copy: file {n} of {len(records)}", 0.45)
            record["sha256"] = sha256(os.path.join(orig, *record["path"].split("/")))
        manifest = readrecord.build(records, not_copied, unlisted, kind=scan_result["kind"], label=scan_result["label"],
                                    source=scan_result["source"], app_version=app_version,
                                    created=datetime.datetime.now().isoformat(timespec="seconds"))
        readrecord.write(dest, manifest)
        _write_hashes(dest, base, {"original/" + x["path"]: x["sha256"] for x in records})
        pending = {"title": title, "package": package, "disc": disc, "kind": scan_result["kind"],
                   "label": scan_result["label"], "source": scan_result["source"],
                   "items": [{"name": it["name"], "files": [_rel(copied[f], orig) for f in it["files"]],
                              **({"chapters": it["chapters"], "seconds": it.get("seconds", 0)} if it.get("chapters") else {})} for it in items],
                   "unreadable_sectors": bad, "not_copied": len(not_copied) + len(unlisted),
                   "quality": quality, "encoder": encoder, "split_mb": int(split_mb or 0),
                   "codec": codec, "app_version": app_version}
        _write_pending(dest, pending)
        meta = _make_movie(ff, dest, pending, L, status, app_version)
        return meta
    except Exception as e:
        L("FAILED: " + str(e))
        if not os.path.exists(os.path.join(dest, "movie.json")):
            if original_complete:
                _keep_original(dest, str(e), L)
            else:
                logf.close()                     # Windows can't delete an open file
                if started or fresh:
                    _discard_copy(dest, base, fresh)
        raise
    finally:
        if udf_source is not None:
            try:
                udf_source.close()
            except Exception as exc:
                L("Optional libdvdcss close warning: " + str(exc))
        logf.close()


COPYING = "copying.tmp"       # there only while the disc is copied: still there later = the copy was cut off
PENDING = "pending.json"      # a saved original whose movie is not made yet: what the first try chose, and why it failed


def _rel(path, root):
    return os.path.relpath(path, root).replace(os.sep, "/")


def _write_pending(dest, data):
    readrecord.write_atomic(os.path.join(dest, PENDING), json.dumps(data, indent=1))


def _write_hashes(dest, base, known):
    """<base>.hashes.txt in sha256sum form: {relative path: sha256} (known) plus every other file in the disc folder
    that is not a log or a working record. A file in known keeps the checksum given, so one that was damaged or went
    missing since it was copied shows up in the library health check instead of being signed off again."""
    rows = dict(known)
    for dp, dns, fs in os.walk(dest):
        dns.sort()
        for f in fs:
            rel = _rel(os.path.join(dp, f), dest)
            if rel in rows or rel.endswith((".log", ".hashes.txt")) or \
                    rel in ("movie.json", PENDING, COPYING) or ("/" not in rel and rel.endswith(".tmp")):
                continue
            rows[rel] = sha256(os.path.join(dp, f))
    readrecord.write_atomic(os.path.join(dest, base + ".hashes.txt"), "".join(f"{h}  {n}\n" for n, h in sorted(rows.items())))


def _read_pending(dest):
    try:
        with open(os.path.join(dest, PENDING), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) and d.get("items") else None
    except (OSError, ValueError):
        return None


def _interrupted(dest):
    """True when the copy of the disc was cut off (the PC went off): no record of a finished copy, and the mark of
    a running copy or a half written file (versions before 0.28 left no mark)."""
    if _read_pending(dest):
        return False
    if os.path.exists(os.path.join(dest, COPYING)):
        return True
    return any(n.endswith(".part") for _, _, fs in os.walk(os.path.join(dest, "original")) for n in fs)


def _keep_original(dest, error, L):
    """After a failed movie: the original copy is the archive of record and stays. Only the half made movie and
    temporary files go, and the reason is kept for the next try."""
    hostos.rmtree(os.path.join(dest, "movie"), ignore_errors=True)
    for dp, _, fs in os.walk(os.path.join(dest, "original")):
        for name in fs:
            if name.endswith(".mpg.tmp"):
                try:
                    os.remove(os.path.join(dp, name))
                except OSError:
                    pass
    p = _read_pending(dest)
    if p is not None:
        p["error"] = error
        p["failed"] = datetime.datetime.now().isoformat(timespec="seconds")
        try:
            _write_pending(dest, p)
        except OSError:
            pass
    L("Original disc files retained: use \"Make the movie again\" to make the movie from them without the disc.")


def _logged_errors(path):
    """(unreadable sectors, True) from a recovery.jsonl; (0, False) when it says nothing about any file. Each
    file's own total and the single events are both counted and the higher one is used: never fewer than happened."""
    totals = events = 0
    seen = False
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    e = json.loads(line)
                    kind = e.get("event")
                    if kind == "file_completed":
                        totals += int(e.get("unreadable_sectors") or 0)
                    elif kind == "sector_substituted":
                        events += 1
                    elif kind == "range_skipped":
                        events += -(-int(e.get("length") or 0) // SECTOR)
                    elif kind == "sector_recovered" and e.get("retry"):
                        events -= 1                      # inside a skipped range, read on the way back
                    seen = seen or kind in ("file_completed", "sector_substituted", "range_skipped")
                except (ValueError, TypeError, AttributeError):
                    pass
    except OSError:
        pass
    return max(totals, events, 0), seen


def _guess_pending(dest, package, disc):
    """A saved original from before 0.16.17, which wrote down nothing: what a new scan of the copy finds. A DVD
    gets its main feature (what the app ticks first), other discs all their videos."""
    orig = os.path.join(dest, "original")
    r = scan(orig)
    items = r["items"]
    if r["kind"] == "dvd":
        items = [next((i for i in items if i.get("main")), None) or max(items, key=lambda i: i["size"])]
    try:
        m = readrecord.load(dest)
    except readrecord.Invalid:
        m = None
    bad, known = _logged_errors(os.path.join(dest, "recovery.jsonl"))
    lost = 0
    if m:                                            # both kept a count: the higher one, never fewer than happened
        bad, known = max(bad, m["unreadable_sector_count"]), True
        lost = len(m["not_copied"]) + len(m["unlisted_folders"])
    return {"title": package.replace("_", " "), "package": package, "disc": disc, "kind": r["kind"],
            "label": r["label"], "source": orig, "guessed": True,
            "unreadable_sectors": bad, "not_copied": lost, "read_recorded": known,
            "items": [{"name": it["name"], "files": [_rel(f, orig) for f in it["files"]],
                       **({"chapters": it["chapters"], "seconds": it.get("seconds", 0)} if it.get("chapters") else {})} for it in items]}


def _make_movie(ff, dest, p, L, status, app_version):
    """The MP4, the hash list and movie.json from the original copy in dest/original, as p (pending.json) says."""
    orig = os.path.join(dest, "original")
    package, disc, title = p["package"], int(p["disc"]), p["title"]
    base = f"{package}_Disc_{disc:02d}"
    quality, encoder = p.get("quality") or "best", p.get("encoder") or "auto"
    codec, split_mb = p.get("codec") or "av1", int(p.get("split_mb") or 0)
    items, bad = p["items"], int(p.get("unreadable_sectors") or 0)
    # Combine the chosen title-set segments into one continuous viewing copy; optional splitting comes after.
    mdir = os.path.join(dest, "movie")
    os.makedirs(mdir, exist_ok=True)
    outs, tmp, ins = [], [], []
    for it in items:
        for rel in it["files"]:
            f = os.path.join(orig, *rel.split("/"))
            if not os.path.isfile(f):
                raise RuntimeError(f"The saved original is missing {rel}.")
            if f.lower().endswith(".dat"):
                converted = f + ".mpg.tmp"
                if cdxa_to_mpeg(f, converted):
                    tmp.append(converted)
                    f = converted
            ins.append(f)
    out = os.path.join(mdir, base + ".mp4")
    source_duration = probe(ins[0] if len(ins) == 1 else "concat:" + "|".join(ins))
    L(f"encoding {len(items)} selected title set(s) as one continuous MP4" +
      (f" ({source_duration // 60} min)" if source_duration else ""))
    made = pick_codec(codec, encoders(ff))[0]
    chapters = None
    if len(items) == 1 and len(items[0].get("chapters") or []) > 1 and source_duration and \
            abs(source_duration - items[0].get("seconds", 0)) <= max(5, 0.03 * source_duration):
        chapters = items[0]["chapters"]              # the DVD's chapters, when the title plays as one stretch
        L(f"{len(chapters)} chapters from the DVD menu go into the MP4")
    parts = encode(ff, ins, out, quality,
                   lambda x: status(f"Encoding movie: {int(x * 100)}%", 0.45 + 0.5 * x),
                   L, source_duration, encoder=encoder, split_mb=split_mb, codec=codec, chapters=chapters)
    for part in parts:
        outs.append({"file": os.path.basename(part), "source": ", ".join(i["name"] for i in items),
                     "seconds": probe(part), "bytes": _size(part)})
    for temp_file in tmp:
        os.remove(temp_file)
    status("Writing the hash list…", 0.97)
    known, changed = {}, []
    try:
        manifest = readrecord.load(dest)
    except readrecord.Invalid as e:
        manifest = None
        L(f"{readrecord.NAME} can't be used: {e}")
    if manifest:
        known = {"original/" + x["path"]: x["sha256"] for x in manifest["files"] if x.get("sha256")}
        if p.get("retried"):                         # time has passed since the copy: is it still what was saved?
            for rel, want in sorted(known.items()):
                f = os.path.join(dest, *rel.split("/"))
                if not os.path.isfile(f) or sha256(f) != want:
                    changed.append(rel)
                    L(f"  {rel} changed or went missing since it was copied from the disc")
    _write_hashes(dest, base, known)
    lost = int(p.get("not_copied") or 0)
    integrity = readrecord.READ_ERRORS if bad or lost else \
        "NOT_RECORDED" if p.get("read_recorded") is False else readrecord.UNVERIFIED
    meta = {"title": title, "package": package, "disc": disc, "kind": p["kind"],
            "source": p.get("source", ""), "label": p.get("label", ""), "movies": outs,
            "original_kept": True, "unreadable_sectors": bad,
            "not_copied": lost, "integrity_status": integrity, "source_equivalence_verified": False,
            "recovery_log": "recovery.jsonl", "quality": quality,
            "encoder": encoder, "codec": made, "split_mb": split_mb,
            "created": datetime.datetime.now().isoformat(timespec="seconds"), "app_version": app_version}
    if p.get("retried"):
        meta["made_again_from_original"] = True
    if manifest:
        meta["recovery_manifest"] = readrecord.NAME
    if changed:
        meta["original_changed"] = changed
    readrecord.write_atomic(os.path.join(dest, "movie.json"), json.dumps(meta, indent=1))
    try:
        os.remove(os.path.join(dest, PENDING))
    except OSError:
        pass
    L("done" + (f", {bad} unreadable sector(s) in the original" if bad else ""))
    status("Done", 1)
    return meta


def retry(movies_root, package, disc, quality=None, encoder=None, split_mb=None, codec=None,
          log=print, status=print, app_version=""):
    """Make the movie again from a saved original whose first movie failed: no disc needed, the original is only
    read. The first try's choices are kept unless new ones are given. Returns the movie.json dict."""
    disc = int(disc)
    dest = os.path.join(movies_root, package, f"Disc_{disc:02d}")
    if not package or os.path.basename(package) != package or package in (".", ".."):
        raise RuntimeError("Unknown movie.")
    if os.path.exists(os.path.join(dest, "movie.json")):
        raise RuntimeError(f"{package.replace('_', ' ')} disc {disc} is already in the library.")
    if not os.path.isdir(os.path.join(dest, "original")):
        raise RuntimeError(f"{package.replace('_', ' ')} disc {disc} has no saved original to make the movie from.")
    if _interrupted(dest):
        raise RuntimeError("The copy of this disc did not finish (the PC stopped while it was copied). "
                           "Put the disc in and read it again with the same disc number.")
    p = _read_pending(dest) or _guess_pending(dest, package, disc)
    for k, v in (("quality", quality), ("encoder", encoder), ("codec", codec)):
        if v:
            p[k] = v
    if split_mb is not None:
        p["split_mb"] = int(split_mb or 0)
    p["retried"] = True
    p.pop("error", None)
    base = f"{package}_Disc_{disc:02d}"
    logf = open(os.path.join(dest, base + ".log"), "a", encoding="utf-8")

    def L(m):
        line = time.strftime("%H:%M:%S ") + m
        logf.write(line + "\n")
        logf.flush()
        log(m)
    L(f"CD Archive Station {app_version}: making the movie again from the saved original of {p['title']} disc {disc}"
      + (" (the first try's choices were not recorded: the main video was picked again)" if p.get("guessed") else ""))
    try:
        _write_pending(dest, p)
        status("Starting FFmpeg…", 0.45)
        ff = tools.ffmpeg(log=lambda m: status(m, 0.45))
        return _make_movie(ff, dest, p, L, status, app_version)
    except Exception as e:
        L("FAILED: " + str(e))
        _keep_original(dest, str(e), L)
        raise
    finally:
        logf.close()


def unfinished(movies_root):
    """Saved originals whose movie was never made: [{package, disc, title, error, size, interrupted, guessed}]."""
    out = []
    try:
        pkgs = sorted(os.listdir(movies_root))
    except OSError:
        return out
    for pk in pkgs:
        pd = os.path.join(movies_root, pk)
        for n in sorted(os.listdir(pd)) if os.path.isdir(pd) else []:
            dd = os.path.join(pd, n)
            od = os.path.join(dd, "original")
            if not re.fullmatch(r"Disc_\d+", n) or os.path.exists(os.path.join(dd, "movie.json")) or not os.path.isdir(od):
                continue
            p = _read_pending(dd) or {}
            out.append({"package": pk, "disc": int(n[5:]), "title": p.get("title") or pk.replace("_", " "),
                        "error": p.get("error", ""), "failed": p.get("failed", ""), "guessed": not p,
                        "interrupted": _interrupted(dd),
                        "size": sum(_size(os.path.join(a, f)) for a, _, fs in os.walk(od) for f in fs)})
    return out


def library(movies_root):
    """[{package, title, discs: [{disc, dir, meta, movie_dir, original_dir, size}]}] from movie.json files."""
    out = []
    try:
        pkgs = sorted(os.listdir(movies_root))
    except OSError:
        return out
    for p in pkgs:
        pd = os.path.join(movies_root, p)
        discs = []
        for n in sorted(os.listdir(pd)) if os.path.isdir(pd) else []:
            dd = os.path.join(pd, n)
            if not re.fullmatch(r"Disc_\d+", n):
                continue
            try:
                meta = json.load(open(os.path.join(dd, "movie.json"), encoding="utf-8"))
            except (OSError, ValueError):
                continue
            sz = lambda d: sum(_size(os.path.join(a, f)) for a, _, fs in os.walk(d) for f in fs)   # noqa: E731
            md, od = os.path.join(dd, "movie"), os.path.join(dd, "original")
            discs.append({"disc": int(n[5:]), "dir": dd, "meta": meta,
                          "movie_dir": md if os.path.isdir(md) else None,
                          "original_dir": od if os.path.isdir(od) else None,
                          "sizes": {"movie": sz(md), "original": sz(od) if os.path.isdir(od) else 0}})
        if discs:
            out.append({"package": p, "title": discs[0]["meta"].get("title") or p.replace("_", " "), "discs": discs})
    return out


def delete(movies_root, package, disc=None):
    """Delete one disc of a movie (finished or not), or the whole movie when disc is None. Returns True when the
    movie's folder is gone (no disc left)."""
    if not re.fullmatch(r"[A-Za-z0-9_]{1,80}", str(package or "")):
        raise ValueError("That movie is not in the Movie Library.")
    pd = os.path.join(movies_root, package)
    discs = [n for n in (os.listdir(pd) if os.path.isdir(pd) else []) if re.fullmatch(r"Disc_\d+", n)]
    if not discs:
        raise ValueError("That movie is not in the Movie Library.")
    if disc is None:
        hostos.rmtree(pd)
        return True
    name = f"Disc_{int(disc):02d}"
    if name not in discs:
        raise ValueError(f"Disc {int(disc)} is not in the Movie Library.")
    hostos.rmtree(os.path.join(pd, name))
    if not any(re.fullmatch(r"Disc_\d+", n) for n in os.listdir(pd)):
        hostos.rmtree(pd)
        return True
    return False
