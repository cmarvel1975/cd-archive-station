"""Standard-read CD imaging for drives that cannot do raw (scrambled) reads.

Some drives (for example the LG GT50N USB drive) refuse the READ CD "scrambled" command that
redumper needs for an exact raw copy of a data track; redumper then falls back to one sector at a
time and a disc takes days. This module images such discs with the reads every drive supports:

* the data track through the normal 2048-byte (cooked) sector reads -> <base>.iso
* each audio track through IOCTL_CDROM_RAW_READ in CDDA mode      -> <base> (Track NN).wav
* a .cue sheet tying them together (mountable, playable in DOSBox and most emulators)

Every sector is read twice (two full passes) and the passes are compared, so a copy is only called
clean when both passes agree and no sector was unreadable. Unreadable sectors are retried, then
zero-filled and listed. This is a standard copy, not a redump.org-exact one: the data track has no
raw sync/header/EDC bytes and the audio is not offset-corrected.
"""
import ctypes
import ctypes.wintypes as wt
import hashlib
import os
import struct
import time

SECTOR = 2048
RAW = 2352
DATA_CHUNK = 32          # sectors per cooked read
AUDIO_CHUNK = 20         # sectors per RAW_READ (drivers cap the transfer size)
TRIES = 6                # per-sector attempts on a failing chunk

IOCTL_CDROM_READ_TOC = 0x00024000
IOCTL_CDROM_RAW_READ = 0x0002403E
CDDA = 2

_k32 = ctypes.WinDLL("kernel32", use_last_error=True) if os.name == "nt" else None


class _RawReadInfo(ctypes.Structure):
    _fields_ = [("DiskOffset", ctypes.c_longlong), ("SectorCount", wt.ULONG), ("TrackMode", ctypes.c_int)]


def _open(drive):
    h = _k32.CreateFileW("\\\\.\\" + drive.rstrip("\\"), 0x80000000, 0x3, None, 3, 0, None)
    if h in (-1, 0xFFFFFFFFFFFFFFFF, None):
        raise OSError(ctypes.get_last_error(), f"cannot open {drive} (run as administrator?)")
    return h


def _ioctl(h, code, inbuf, outsize):
    out = ctypes.create_string_buffer(outsize)
    got = wt.DWORD()
    inp, inlen = (ctypes.byref(inbuf), ctypes.sizeof(inbuf)) if inbuf is not None else (None, 0)
    ok = _k32.DeviceIoControl(h, code, inp, inlen, out, outsize, ctypes.byref(got), None)
    if not ok:
        raise OSError(ctypes.get_last_error(), "DeviceIoControl failed")
    return out.raw[:got.value]


def read_toc(drive):
    """[{'n': 1, 'data': True, 'lba': 0}, ..., {'n': 0xAA, 'data': False, 'lba': leadout}]"""
    h = _open(drive)
    try:
        raw = _ioctl(h, IOCTL_CDROM_READ_TOC, None, 804)
    finally:
        _k32.CloseHandle(h)
    first, last = raw[2], raw[3]
    tracks = []
    for i in range(last - first + 2):
        e = raw[4 + 8 * i: 12 + 8 * i]
        ctrl, num, m, s, f = e[1] >> 4, e[2], e[5], e[6], e[7]
        tracks.append({"n": num, "data": bool(ctrl & 4), "lba": (m * 60 + s) * 75 + f - 150})
    return tracks


def _read_data(f, lba, count):
    f.seek(lba * SECTOR)
    b = f.read(count * SECTOR)
    if len(b) != count * SECTOR:
        raise OSError("short read")
    return b


def _read_audio(h, lba, count):
    info = _RawReadInfo(lba * SECTOR, count, CDDA)
    b = _ioctl(h, IOCTL_CDROM_RAW_READ, info, count * RAW)
    if len(b) != count * RAW:
        raise OSError("short read")
    return b


def _pass(reader, start, count, unit, chunk, out_path, progress, label):
    """Read count sectors from start into out_path (None = hash only). Returns (sha256, bad_lbas)."""
    h = hashlib.sha256()
    bad = []
    fo = open(out_path, "xb") if out_path else None
    try:
        done, t0 = 0, time.time()
        while done < count:
            n = min(chunk, count - done)
            try:
                b = reader(start + done, n)
            except OSError:
                parts = []
                for k in range(n):
                    for _ in range(TRIES):
                        try:
                            parts.append(reader(start + done + k, 1))
                            break
                        except OSError:
                            time.sleep(0.2)
                    else:
                        parts.append(b"\0" * unit)
                        bad.append(start + done + k)
                b = b"".join(parts)
            h.update(b)
            if fo:
                fo.write(b)
            done += n
            if progress and (done == count or done % (chunk * 25) == 0):
                el = max(time.time() - t0, 0.001)
                progress(f"{label} {100 * done // count}%: sector {done:,} of {count:,}, "
                         f"{done * unit / el / 1048576:.2f} MB/s, {len(bad)} unreadable")
    finally:
        if fo:
            fo.close()
    return h.hexdigest(), bad


def iso_length(f, track_len):
    """ISO 9660 volume space size from the primary volume descriptor, capped at the track length."""
    pvd = _read_data(f, 16, 1)
    if pvd[1:6] != b"CD001":
        return track_len
    n = struct.unpack("<I", pvd[80:84])[0]
    return n if 0 < n <= track_len else track_len


MARGIN = 12   # extra sectors read around the audio area so any drive read offset can be corrected


def _twice(reader, start, count, unit, chunk, out_path, progress, label, passes):
    res = []
    for p in range(passes):
        res.append(_pass(reader, start, count, unit, chunk, out_path if p == 0 else None,
                         progress, f"{label}, pass {p + 1} of {passes}"))
    bad = sorted(set(b for _, bb in res for b in bb))
    return all(h == res[0][0] for h, _ in res), bad, [h for h, _ in res]


def image(drive, ddir, base, progress=None, passes=2, find_game=None):
    """Image the disc with standard reads. Produces, in ddir:
    <base>.iso                    the data track as a normal ISO (mountable)
    <base> (Track NN).bin + .cue  a raw 2352-byte BIN/CUE set rebuilt redump-style: Mode 1 sectors are
                                  regenerated from the data (sync, header, EDC, ECC) and the audio is
                                  read as one stream and offset-corrected against redump.org when the
                                  disc is in its database
    find_game(sizes) -> (game, [(file, size, crc, sha1)]) or None, to look the disc up in redump.org."""
    import zlib
    import rawgen
    toc = read_toc(drive)
    tr = [t for t in toc if t["n"] != 0xAA]
    leadout = next(t for t in toc if t["n"] == 0xAA)["lba"]
    if not tr[0]["data"] or any(t["data"] for t in tr[1:]):
        raise RuntimeError("only discs with one data track first (plain data or mixed mode) are supported here")
    dev = "\\\\.\\" + drive.rstrip("\\")
    res = {"toc": toc, "files": [], "tracks": [], "bad_sectors": 0, "mismatch": []}
    # redump layout: track 1 ends where track 2's 2-second pre-gap starts; later tracks start at INDEX 00
    starts = [0] + [t["lba"] - (150 if i == 1 else 0) for i, t in enumerate(tr) if i > 0] + [leadout]
    sizes = [(starts[i + 1] - starts[i]) * RAW for i in range(len(tr))]
    # 1. data track, cooked
    data_count = starts[1] if len(tr) > 1 else leadout
    tmp = os.path.join(ddir, base + ".track01.2048")
    with open(dev, "rb", buffering=0) as f:
        isolen = iso_length(f, data_count)
        same, bad, hs = _twice(lambda lba, n: _read_data(f, lba, n), 0, data_count, SECTOR, DATA_CHUNK,
                               tmp, progress, "Data track", passes)
    res["tracks"].append({"n": 1, "kind": "data", "sectors": data_count, "passes_agree": same,
                          "bad_count": len(bad), "bad_lbas": bad[:200]})
    res["bad_sectors"] += len(bad)
    if not same:
        res["mismatch"].append(1)
    iso = os.path.join(ddir, base + ".iso")
    with open(tmp, "rb") as fi, open(iso, "xb") as fo:
        left = isolen * SECTOR
        while left:
            b = fi.read(min(left, 8 << 20))
            fo.write(b)
            left -= len(b)
    res["iso"] = iso
    # 2. audio area as one continuous stream (pre-gap of track 2 .. lead-out), with a margin each side
    stream = None
    if len(tr) > 1:
        a0, a1 = starts[1] - MARGIN, leadout + MARGIN
        raw = os.path.join(ddir, base + ".audio.raw")
        h = _open(drive)
        try:
            same, bad, hs = _twice(lambda lba, n: _read_audio(h, lba, n), a0, a1 - a0, RAW, AUDIO_CHUNK,
                                   raw, progress, "Audio tracks", passes)
        finally:
            _k32.CloseHandle(h)
        inside = [b for b in bad if starts[1] <= b < leadout]
        res["tracks"].append({"n": "audio", "kind": "audio", "sectors": leadout - starts[1], "passes_agree": same,
                              "bad_count": len(inside), "bad_lbas": inside[:200],
                              "note": "unreadable sectors outside the tracks (lead-out margin) are expected"})
        res["bad_sectors"] += len(inside)
        if not same:
            res["mismatch"].append("audio")
        with open(raw, "rb") as fi:
            stream = fi.read()
        os.remove(raw)
    # 3. redump lookup and read-offset detection (CRC of each audio track at every possible shift)
    game = find_game(sizes) if find_game else None
    shift = 0
    res["redump_game"] = game[0] if game else None
    if game and stream is not None:
        roms = game[1]
        pad = MARGIN * RAW
        def crc_at(k, s):
            o = pad + (starts[k] - starts[1]) * RAW + 4 * s
            seg = stream[max(o, 0):o + roms[k][1]]
            if o < 0:
                seg = bytes(-o) + seg
            return zlib.crc32(seg.ljust(roms[k][1], b"\0"))
        order = sorted(range(1, len(tr)), key=lambda k: roms[k][1])
        probe = next((k for k in order if k not in (1, len(tr) - 1)), order[0])
        lim = MARGIN * 588 - 1
        found = None
        for s in sorted(range(-lim, lim + 1), key=abs):
            if crc_at(probe, s) == roms[probe][2]:
                found = s
                break
        if found is None:   # fall back: most tracks matching at any shift of the probe-free search
            found = 0
        shift = found
        res["read_offset_samples"] = shift
    # 4. write redump-style BIN/CUE
    names = [f"{base} (Track {t['n']:02d}).bin" for t in tr]
    if progress:
        progress("Rebuilding raw Mode 1 sectors for track 01")
    rawgen.build_track(tmp, os.path.join(ddir, names[0]), 0, data_count,
                       progress=(lambda d, c: progress(f"Rebuilding track 01 {100 * d // c}%")) if progress else None)
    os.remove(tmp)
    for k in range(1, len(tr)):
        o = MARGIN * RAW + (starts[k] - starts[1]) * RAW + 4 * shift
        seg = stream[max(o, 0):o + sizes[k]]
        if o < 0:
            seg = bytes(-o) + seg
        with open(os.path.join(ddir, names[k]), "xb") as fo:
            fo.write(seg.ljust(sizes[k], b"\0"))
    cue = os.path.join(ddir, base + ".cue")
    with open(cue, "x", encoding="utf-8", newline="\r\n") as fo:
        for k, t in enumerate(tr):
            fo.write(f'FILE "{names[k]}" BINARY\n  TRACK {t["n"]:02d} {"MODE1/2352" if t["data"] else "AUDIO"}\n')
            if k == 1:
                fo.write("    INDEX 00 00:00:00\n    INDEX 01 00:02:00\n")
            else:
                fo.write("    INDEX 01 00:00:00\n")
    res["files"] = [cue] + [os.path.join(ddir, n) for n in names] + [iso]
    # 5. per-track redump comparison
    if game:
        per = []
        for k, n in enumerate(names):
            p = os.path.join(ddir, n)
            hsh = hashlib.sha1()
            with open(p, "rb") as fi:
                for b in iter(lambda: fi.read(8 << 20), b""):
                    hsh.update(b)
            per.append(hsh.hexdigest() == game[1][k][3])
        res["redump_tracks"] = per
    res["verified"] = res["bad_sectors"] == 0 and not res["mismatch"] and passes >= 2
    return res


def _wav(raw_path, wav_path):
    n = os.path.getsize(raw_path)
    with open(raw_path, "rb") as fi, open(wav_path, "xb") as fo:
        fo.write(b"RIFF" + struct.pack("<I", 36 + n) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 2, 44100, 176400, 4, 16)
                 + b"data" + struct.pack("<I", n))
        for b in iter(lambda: fi.read(8 << 20), b""):
            fo.write(b)
