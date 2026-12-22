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
import json, ctypes
import ctypes.wintypes as wt
import hashlib
import os
import struct
import time

SECTOR = 2048
RAW = 2352
DATA_CHUNK = 64          # sectors per cooked read (128 KB)
AUDIO_CHUNK = 20         # sectors per RAW_READ (drivers cap the transfer size)
TRIES = 6                # per-sector attempts on a failing chunk
PACKET_TRIES = 2         # on a track recorded in packets (CD-R): its link blocks never read, ~11 s per try
                         # (pass 1; later passes try such a track's failing sectors once)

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


class _LinuxAudio:
    """Linux: audio sectors through READ CD (SG_IO) on /dev/srN; the same bytes IOCTL_CDROM_RAW_READ gives."""

    def __init__(self, drive):
        import scsi
        self.d = scsi.Drive(drive)

    def read(self, lba, count):
        return b"".join(raw for raw, _ in self.d.read_cd(lba, count, c2=False, audio=True))

    def close(self):
        self.d.close()


def read_toc(drive):
    """[{'n': 1, 'data': True, 'lba': 0}, ..., {'n': 0xAA, 'data': False, 'lba': leadout}]"""
    if _k32 is None:
        import scsi
        with scsi.Drive(drive) as d:
            return d.toc()
    h = _open(drive)
    try:
        raw = _ioctl(h, IOCTL_CDROM_READ_TOC, None, 804)
    finally:
        _k32.CloseHandle(h)
    first, last = raw[2], raw[3]
    tracks = []
    for i in range(last - first + 2):
        e = raw[4 + 8 * i: 12 + 8 * i]
        ctrl, num, m, s, f = e[1] & 0x0F, e[2], e[5], e[6], e[7]   # CONTROL is the low nibble (ADR high)
        tracks.append({"n": num, "data": bool(ctrl & 4), "lba": (m * 60 + s) * 75 + f - 150, "ctrl": ctrl})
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


MAP_FILE = None   # set by the app: live read map for the interface (.readmap.json)


def _write_map(label, start, count, done, bad, t0, unit):
    """Small JSON the interface polls to draw the sector map: what is read, what failed, how fast."""
    try:
        el = max(time.time() - t0, 0.001)
        tmp = MAP_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"label": label, "start": start, "count": count, "done": done,
                       "bad": [b - start for b in bad[-2000:]], "bad_total": len(bad),
                       "mbps": round(done * unit / el / 1048576, 3), "t": time.time()}, f)
        os.replace(tmp, MAP_FILE)
    except OSError:
        pass


def _pass(reader, start, count, unit, chunk, out_path, progress, label, sink=None, tries=None):
    """Read count sectors from start into out_path (None = hash only). Returns (sha256, bad_lbas).
    sink(first_lba, data, bad_lbas_of_this_chunk) sees every chunk as it is read."""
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
                    for _ in range(tries or TRIES):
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
            if sink:
                sink(start + done, b, [x for x in bad[-n:] if x >= start + done])
            done += n
            if MAP_FILE and (done == count or done % (chunk * 5) == 0):
                _write_map(label, start, count, done, bad, t0, unit)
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


def _again(reader, start, count, unit, chunk, path, bad_before, progress, label, file_start=None, tries=None):
    """Read the range again and compare it with the copy in path, sector by sector.
    * a sector unreadable before that reads now is written into the copy (it was zero-filled)
    * a sector read both times but with different bytes is reported (the drive gave two answers)
    Returns (fixed, still_bad, differ): sorted LBA lists. still_bad = unreadable in every pass so far."""
    base = start if file_start is None else file_start
    before = set(bad_before)
    fixed, now_bad, differ = [], set(), []
    with open(path, "r+b") as f:
        def sink(lba0, data, chunk_bad):
            cb = set(chunk_bad)
            now_bad.update(cb)
            n = len(data) // unit
            f.seek((lba0 - base) * unit)
            old = f.read(n * unit)
            for i in range(n):
                lba = lba0 + i
                if lba in cb:
                    continue
                new = data[i * unit:(i + 1) * unit]
                if lba in before:
                    f.seek((lba - base) * unit)
                    f.write(new)
                    fixed.append(lba)
                elif old[i * unit:(i + 1) * unit] != new:
                    differ.append(lba)
        _pass(reader, start, count, unit, chunk, None, progress, label, sink=sink, tries=tries)
    return fixed, sorted(before & now_bad), differ


# A drive answers a re-read from its cache when the range still fits in it: the second pass then "agrees" with
# the first without touching the disc again (EAC's "caches audio data" drive feature). Before re-reading a run
# of music smaller than CACHE_SPAN, read FLUSH_SECTORS somewhere else so the cache holds other data.
CACHE_SPAN = 8000           # about 18 MB of audio, far above the 0.5 to 8 MB buffers of CD/DVD drives
FLUSH_SECTORS = 3000        # about 7 MB


def _flush_cache(io, a0, a1, lay):
    """Read up to FLUSH_SECTORS inside the disc's tracks but away from [a0, a1), so a following re-read of it
    comes from the disc. Never reads session gaps or past the lead-out. Never raises. Returns sectors read."""
    gap, want, got = 1000, FLUSH_SECTORS, 0
    spans = []
    for t in lay:
        for lo, hi in ((t["start"], min(t["end"], a0 - gap)), (max(t["start"], a1 + gap), t["end"])):
            if hi > lo:
                spans.append((lo, hi, t["data"]))
    for lo, hi, data in spans:
        reader = io.cooked if data else io.audio
        for lba in range(lo, min(hi, lo + want - got), AUDIO_CHUNK):
            n = min(AUDIO_CHUNK, hi - lba, want - got)
            try:
                reader(lba, n)
            except Exception:              # noqa: BLE001  a damaged spot: try the next one
                continue
            got += n
        if got >= want:
            break
    return got


MARGIN = 12   # extra sectors read around each run of audio tracks so any drive read offset can be corrected
SESSION_GAP_FIRST = 11400   # lead-out of session 1 (6,750) + lead-in of session 2 (4,500) + pre-gap (150)
SESSION_GAP_LATER = 6900    # lead-out of a later session (2,250) + lead-in (4,500) + pre-gap (150)


class UnsupportedDisc(RuntimeError):
    """A disc this imager cannot lay out; the message says why in plain words."""


class _Io:
    """The reads the imager needs, on the real drive. Tests hand image() an object with the same methods."""

    def __init__(self, drive):
        self.drive = drive
        self.f = None
        self.audio_h = None
        self.scsi = None
        self.scsi_failed = False

    def toc(self):
        return read_toc(self.drive)

    def _d(self):
        if self.scsi is None and not self.scsi_failed:
            try:
                import scsi
                self.scsi = scsi.Drive(self.drive)
            except Exception:
                self.scsi_failed = True
        return self.scsi

    def sessions(self):
        """(sessions, first track number of the last session)"""
        d = self._d()
        return d.last_session() if d else (1, 1)

    def data_mode(self, lba):
        """1 or 2 from the raw header of one sector, None when the drive will not give a raw sector."""
        d = self._d()
        if not d:
            return None
        try:
            raw = d.read_cd(lba, 1, c2=False)[0][0]
        except Exception:
            return None
        if raw[:12] != b"\x00" + b"\xff" * 10 + b"\x00":
            return None
        return raw[15] & 3 or None

    def read_q(self, lba, n):
        """16 bytes of formatted Q subchannel per sector (subq.py); raises when the drive will not give it."""
        d = self._d()
        if not d:
            raise OSError("subchannel reads not available")
        return d.read_q(lba, n)

    def cooked(self, lba, n):
        if self.f is None:
            self.f = open("\\\\.\\" + self.drive.rstrip("\\") if _k32 is not None else self.drive, "rb", buffering=0)
        return _read_data(self.f, lba, n)

    def raw_data(self, lba, n):
        d = self._d()
        if not d:
            raise OSError("raw reads not available")
        return b"".join(r for r, _ in d.read_cd(lba, n, c2=False))

    def audio(self, lba, n):
        if self.audio_h is None:
            self.audio_h = _open(self.drive) if _k32 is not None else _LinuxAudio(self.drive)
        if _k32 is not None:
            return _read_audio(self.audio_h, lba, n)
        return self.audio_h.read(lba, n)

    def close(self):
        if self.f:
            self.f.close()
        if self.audio_h is not None:
            self.audio_h.close() if _k32 is None else _k32.CloseHandle(self.audio_h)
        if self.scsi:
            self.scsi.close()
        self.f = self.audio_h = self.scsi = None


def plan_layout(toc, sessions=1, last_session_track=1, modes=None, gaps=None):
    """Where each track file starts and ends, redump-style. Returns [{n, data, start, end, pregap, session}].

    * a track whose type differs from the one before (data -> audio, audio -> data, Mode 1 -> Mode 2) owns
      its 2-second pre-gap: the file starts 150 sectors before INDEX 01 (CUE: INDEX 00 at 00:00, INDEX 01 at 00:02)
    * a track of the same type as the one before starts at its TOC address
    * the first track of a second session starts at its TOC address; the session gap before it (lead-out,
      lead-in, pre-gap) cannot be read and belongs to no file
    * a music track that follows another music track owns the pause before it (INDEX 00) when its length was
      measured from the Q subchannel (gaps: {track number: sectors}, subq.py); unmeasured, it starts at INDEX 01
    * music track 1 starting after sector 0 owns everything before it (a hidden track or a pause): its file
      starts at sector 0, INDEX 01 inside it, as redump.org stores it
    modes: {track number: 1 or 2} for data tracks (Mode 1 when not given)"""
    gaps = gaps or {}
    modes = modes or {}
    kind = lambda t: modes.get(t["n"], 1) if t["data"] else 0
    tr = [t for t in toc if t["n"] != 0xAA]
    if not tr:
        raise UnsupportedDisc("the disc has no tracks (blank or unreadable table of contents)")
    leadout = next(t for t in toc if t["n"] == 0xAA)["lba"]
    if sessions > 2:
        raise UnsupportedDisc(f"the disc has {sessions} sessions; standard reads handle one or two sessions")
    out = []
    for i, t in enumerate(tr):
        new_session = sessions == 2 and t["n"] == last_session_track and i > 0
        pregap = 150 if (i > 0 and not new_session and kind(t) != kind(tr[i - 1])) else 0
        if i > 0 and not new_session and kind(t) == 0 and kind(tr[i - 1]) == 0 and t["n"] in gaps:
            pregap = max(0, min(int(gaps[t["n"]]), t["lba"] - tr[i - 1]["lba"] - 1))
        if i == 0 and not t["data"] and t["lba"] > 0:
            pregap = t["lba"]                     # hidden track / pause before track 1 (HTOA)
        out.append({"n": t["n"], "data": t["data"], "start": t["lba"] - pregap, "pregap": pregap,
                    "session": 2 if (sessions == 2 and t["n"] >= last_session_track) else 1,
                    "new_session": new_session, "mode": modes.get(t["n"], 1) if t["data"] else None})
    if out[0]["start"] < 0:
        out[0]["start"] = 0
    for i, t in enumerate(out):
        if i + 1 < len(out):
            nxt = out[i + 1]
            t["end"] = nxt["start"] - SESSION_GAP_FIRST if nxt["new_session"] else nxt["start"]
        else:
            t["end"] = leadout
        if t["end"] <= t["start"]:
            raise UnsupportedDisc(f"track {t['n']:02d} has no room on the disc (table of contents does not add up)")
    return out


def _cue_time(sectors):
    return f"{sectors // 4500:02d}:{sectors // 75 % 60:02d}:{sectors % 75:02d}"


def image(drive, ddir, base, progress=None, passes=2, find_game=None, io=None):
    """Image the disc with standard reads. Any track layout of one or two sessions: data first or audio
    first, one or several data tracks, music anywhere. Produces, in ddir:
    <base> (Track NN).bin + .cue  a raw 2352-byte BIN/CUE set, redump-style: Mode 1 sectors are rebuilt from
                                  their user data (sync, header, EDC, ECC), Mode 2 data tracks are read raw,
                                  each run of music tracks is read as one stream and offset-corrected against
                                  redump.org when the disc is in its database
    <base>.iso                    the file system as a normal ISO, when the disc starts with a data track
    find_game(sizes) -> (game, [(file, size, crc, sha1)]) or None, to look the disc up in redump.org."""
    import zlib
    import rawgen
    own = io is None
    io = io or _Io(drive)
    try:
        return _image(io, ddir, base, progress, passes, find_game, zlib, rawgen)
    finally:
        if own:
            io.close()


def _image(io, ddir, base, progress, passes, find_game, zlib, rawgen):
    say = progress or (lambda m: None)
    toc = io.toc()
    nses, last_first = (1, 1)
    if sum(1 for t in toc if t["n"] != 0xAA) > 1:
        nses, last_first = io.sessions()
    modes = {t["n"]: io.data_mode(t["lba"]) or 1 for t in toc if t["n"] != 0xAA and t["data"]}
    tr_list = [t for t in toc if t["n"] != 0xAA]
    gaps, q_answered = {}, None
    if sum(1 for t in tr_list if not t["data"]) > 1 and hasattr(io, "read_q"):
        import subq
        ltoc = [{**t, "new_session": nses == 2 and t["n"] == last_first and i > 0} for i, t in enumerate(tr_list)]
        gaps, q_answered = subq.measure_gaps(io.read_q, ltoc, say)
    lay = plan_layout(toc, nses, last_first, modes, gaps)
    res = {"toc": toc, "files": [], "tracks": [], "bad_sectors": 0, "mismatch": [], "notes": [],
           "sessions": nses, "layout": [{k: t[k] for k in ("n", "data", "start", "end", "pregap")} for t in lay]}
    res["gaps"] = {str(k): v for k, v in gaps.items()}
    if gaps and any(gaps.values()):
        res["notes"].append("pauses before music tracks measured from the subchannel (each belongs to its track's file, "
                            "as redump.org stores them): " + ", ".join(f"track {k:02d} {v / 75:.2f} s"
                                                                     for k, v in sorted(gaps.items()) if v))
    elif q_answered is False:
        res["notes"].append("the drive gave no subchannel Q, so pauses between music tracks were not measured: each "
                            "music file starts at its INDEX 01 (all audio is kept; only where files are cut may differ "
                            "from redump.org)")
    if lay[0]["pregap"] and not lay[0]["data"]:
        res["htoa_sectors"] = lay[0]["pregap"]
        res["notes"].append(f"track 1 starts {lay[0]['pregap'] / 75:.2f} s into the disc: the audio before it (a pause "
                            "or a hidden track) is kept at the start of track 1's file (INDEX 00)")
    pre = [t["n"] for t in tr_list if not t["data"] and t.get("ctrl", 0) & 1]
    if pre:
        res["preemphasis_tracks"] = pre
        res["notes"].append("pre-emphasis flag set on music track(s) " + ", ".join(f"{n:02d}" for n in pre) +
                            " (FLAGS PRE in the CUE: players apply the de-emphasis filter; the audio is stored as on the disc)")
    if nses == 2:
        res["notes"].append(f"disc has 2 sessions (the second starts at track {last_first:02d}); "
                            "the gap between them holds no data and is not part of the image")
    names = [f"{base} (Track {t['n']:02d}).bin" for t in lay]
    sizes = [(t["end"] - t["start"]) * RAW for t in lay]
    game = find_game(sizes) if find_game else None
    res["redump_game"] = game[0] if game else None
    roms = game[1] if game else None
    ndata = sum(1 for t in lay if t["data"])
    gap_bad = []

    def sha1_file(p):
        h = hashlib.sha1()
        with open(p, "rb") as fi:
            for b in iter(lambda: fi.read(8 << 20), b""):
                h.update(b)
        return h.hexdigest()

    def split_bad(t, bad):
        """Unreadable sectors in a data track's pre-gap carry no data: listed, not counted as damage."""
        g = [b for b in bad if b < t["start"] + t["pregap"]]
        gap_bad.extend(g)
        return [b for b in bad if b >= t["start"] + t["pregap"]]

    ctrl_by_n = {x["n"]: int(x.get("ctrl") or 0) for x in tr_list}

    def packet(n):
        """Data track recorded incrementally (control 0101): a CD-R written in packets."""
        return (ctrl_by_n.get(n, 0) & 0b0101) == 0b0101

    # 1. data tracks
    user = {}       # track index -> file of 2048-byte user data (for the ISO)
    modes = {}
    di = 0
    for k, t in enumerate(lay):
        if not t["data"]:
            continue
        di += 1
        tag = "Data track" if ndata == 1 else f"Data track {t['n']:02d}"
        count = t["end"] - t["start"]
        mode = t["mode"]
        modes[k] = mode
        out = os.path.join(ddir, names[k])
        tmp = os.path.join(ddir, f"{base}.track{t['n']:02d}.2048")
        user[k] = tmp
        if mode == 2:
            reader, unit, chunk, copy = io.raw_data, RAW, AUDIO_CHUNK, out
            tag += " (Mode 2)"
        else:
            reader, unit, chunk, copy = io.cooked, SECTOR, DATA_CHUNK, tmp
        tries = PACKET_TRIES if packet(t["n"]) else TRIES
        if tries != TRIES:
            say(f"Track {t['n']:02d} was written in packets (a CD-R): the gaps between packets can't be read, so a "
                f"failing sector is tried {tries} times, not {TRIES}")
        _, bad1 = _pass(reader, t["start"], count, unit, chunk, copy, progress, f"{tag}, pass 1 of {passes}",
                        tries=tries)

        def finish_copy():
            if mode == 2:
                if os.path.exists(tmp):
                    os.remove(tmp)
                with open(out, "rb") as fi, open(tmp, "xb") as fo:
                    for blob in iter(lambda: fi.read(RAW * 512), b""):
                        fo.write(b"".join(blob[o + 24:o + 24 + SECTOR] for o in range(0, len(blob), RAW)))
            else:
                if os.path.exists(out):
                    os.remove(out)
                say(f"Rebuilding raw Mode 1 sectors for track {t['n']:02d}")
                rawgen.build_track(tmp, out, t["start"], count,
                                   progress=(lambda d, c, n=t["n"]: say(f"Rebuilding track {n:02d} {100 * d // c}%")) if progress else None)
        finish_copy()
        bad, proven, read, fixed_all, differ_all = sorted(bad1), False, 1, [], []
        if roms and not bad1 and sha1_file(out) == roms[k][3]:
            proven = True
            say(f"Track {t['n']:02d} matches redump.org exactly: second pass not needed")
        if not proven:
            for p in range(1, passes):
                # a link block that failed every try of pass 1 fails again: on a packet track one more try is enough
                fixed, bad, differ = _again(reader, t["start"], count, unit, chunk, copy, bad, progress,
                                            f"{tag}, pass {p + 1} of {passes}", tries=1 if tries != TRIES else tries)
                read += 1
                fixed_all += fixed
                differ_all += differ
            if fixed_all:
                say(f"Track {t['n']:02d}: {len(fixed_all)} sector(s) unreadable in one pass were read in another")
                finish_copy()
        bad = split_bad(t, bad)
        res["tracks"].append({"n": t["n"], "kind": "data", "mode": mode, "sectors": count,
                              "passes_agree": not differ_all, "passes_read": read, "proven_by_redump": proven,
                              "bad_count": len(bad), "bad_lbas": bad[:200],
                              "recovered": len(fixed_all), "recovered_lbas": sorted(fixed_all)[:200],
                              "differ_count": len(differ_all), "differ_lbas": sorted(differ_all)[:200]})
        res["bad_sectors"] += len(bad)
        if differ_all:
            res["mismatch"].append(t["n"])

    # 2. music: each run of neighbouring audio tracks in one session is read as one stream
    runs = []
    for k, t in enumerate(lay):
        if t["data"]:
            continue
        if runs and runs[-1][-1] == k - 1 and not t["new_session"]:
            runs[-1].append(k)
        else:
            runs.append([k])
    streams = {}
    shift, shift_found = 0, False
    audio_proven = {}
    nruns = len(runs)
    for ri, run in enumerate(runs):
        a0 = max(lay[run[0]]["start"] - MARGIN, 0)
        a1 = lay[run[-1]]["end"] + MARGIN
        label = "Audio tracks" if nruns == 1 else f"Audio tracks {lay[run[0]]['n']:02d}-{lay[run[-1]]['n']:02d}"
        raw = os.path.join(ddir, f"{base}.audio{ri}.raw")
        _, bad1 = _pass(io.audio, a0, a1 - a0, RAW, AUDIO_CHUNK, raw, progress, f"{label}, pass 1 of {passes}")
        with open(raw, "rb") as fi:
            streams[ri] = (a0, fi.read())
        bad, read, fixed_all, differ_all = sorted(bad1), 1, [], []
        if roms and not shift_found:
            say("Finding the drive's read offset (redump.org)")
            found = _find_shift(streams[ri], lay, run, roms, zlib)
            if found is not None:
                shift, shift_found = found, True
                res["read_offset_samples"] = shift
        ok = shift_found and all(hashlib.sha1(_track_bytes(streams[ri], lay[k], shift)).hexdigest() == roms[k][3] for k in run)
        if ok:
            say("These music tracks match redump.org exactly: second pass not needed")
        else:
            for p in range(1, passes):
                if a1 - a0 < CACHE_SPAN and _flush_cache(io, a0, a1, lay):
                    res.setdefault("cache_flushed", 0)
                    res["cache_flushed"] += 1
                fixed, bad, differ = _again(io.audio, a0, a1 - a0, RAW, AUDIO_CHUNK, raw, bad, progress,
                                            f"{label}, pass {p + 1} of {passes}")
                read += 1
                fixed_all += fixed
                differ_all += differ
            if fixed_all:
                with open(raw, "rb") as fi:
                    streams[ri] = (a0, fi.read())
        os.remove(raw)
        for k in run:
            audio_proven[k] = ok
        lo, hi = lay[run[0]]["start"], lay[run[-1]]["end"]
        inside = sorted(b for b in bad if lo <= b < hi)
        differ_in = sorted(b for b in differ_all if lo <= b < hi)
        same = not differ_in
        res["tracks"].append({"n": "audio" if nruns == 1 else f"audio {lay[run[0]]['n']:02d}-{lay[run[-1]]['n']:02d}",
                              "kind": "audio", "sectors": hi - lo, "passes_agree": same,
                              "passes_read": read, "proven_by_redump": ok,
                              "bad_count": len(inside), "bad_lbas": inside[:200],
                              "recovered": len([b for b in fixed_all if lo <= b < hi]),
                              "differ_count": len(differ_in), "differ_lbas": differ_in[:200],
                              "note": "unreadable sectors outside the tracks (margins) are expected"})
        res["bad_sectors"] += len(inside)
        if not same:
            res["mismatch"].append("audio")
    if runs and not roms:
        res["notes"].append("music tracks are not offset-corrected (disc not in redump.org)")
    for ri, run in enumerate(runs):
        for k in run:
            with open(os.path.join(ddir, names[k]), "xb") as fo:
                fo.write(_track_bytes(streams[ri], lay[k], shift))
    if gap_bad:
        res["gap_sectors_unreadable"] = len(gap_bad)
        res["notes"].append(f"{len(gap_bad)} sector(s) in the pre-gap before a data track could not be read; "
                            "pre-gaps hold no data, so they are zero-filled and not counted as damage")

    # 3. ISO: the file system of a disc that starts with data (it can span several data tracks)
    iso = None
    if lay[0]["data"]:
        chain = [0]
        while chain[-1] + 1 < len(lay) and lay[chain[-1] + 1]["data"] and not lay[chain[-1] + 1]["new_session"]:
            chain.append(chain[-1] + 1)
        avail = lay[chain[-1]]["end"] - lay[0]["start"]
        isolen = avail
        with open(user[0], "rb") as fi:
            fi.seek(16 * SECTOR)
            pvd = fi.read(SECTOR)
        if pvd[1:6] == b"CD001":
            n = struct.unpack("<I", pvd[80:84])[0]
            if 0 < n <= avail:
                isolen = n
        iso = os.path.join(ddir, base + ".iso")
        left = isolen * SECTOR
        with open(iso, "xb") as fo:
            for k in chain:
                with open(user[k], "rb") as fi:
                    while left:
                        b = fi.read(min(left, 8 << 20))
                        if not b:
                            break
                        fo.write(b)
                        left -= len(b)
        res["iso"] = iso
        res["iso_sectors"] = isolen
        if len(chain) > 1 and isolen > lay[0]["end"] - lay[0]["start"]:
            res["notes"].append(f"the file system spans data tracks {', '.join(str(lay[k]['n']) for k in chain)}; "
                                "the ISO holds all of them")
    elif ndata:
        res["notes"].append("the disc starts with music, so no separate ISO is made: mount the CUE instead")
    for p in user.values():
        os.remove(p)

    # 4. CUE
    import subq
    ctrl_of = {t["n"]: t.get("ctrl", 0) for t in tr_list}
    cue = os.path.join(ddir, base + ".cue")
    with open(cue, "x", encoding="utf-8", newline="\r\n") as fo:
        if nses == 2:
            fo.write("REM SESSION 01\n")
        for k, t in enumerate(lay):
            if t["new_session"]:
                fo.write("REM LEAD-OUT 01:30:00\nREM SESSION 02\nREM LEAD-IN 01:00:00\nREM PREGAP 00:02:00\n")
            kind = "AUDIO" if not t["data"] else f"MODE{modes.get(k, 1)}/2352"
            fo.write(f'FILE "{names[k]}" BINARY\n  TRACK {t["n"]:02d} {kind}\n')
            fl = subq.cue_flags(ctrl_of.get(t["n"], 0)) if not t["data"] else []
            if fl:
                fo.write(f"    FLAGS {' '.join(fl)}\n")
            if t["pregap"]:
                fo.write(f"    INDEX 00 00:00:00\n    INDEX 01 {_cue_time(t['pregap'])}\n")
            else:
                fo.write("    INDEX 01 00:00:00\n")
    res["files"] = [cue] + [os.path.join(ddir, n) for n in names] + ([iso] if iso else [])

    # 5. per-track redump comparison
    if roms:
        res["redump_tracks"] = [sha1_file(os.path.join(ddir, n)) == roms[k][3] for k, n in enumerate(names)]
    proven_all = bool(res.get("redump_tracks")) and all(res["redump_tracks"])
    res["verified"] = res["bad_sectors"] == 0 and not res["mismatch"] and (passes >= 2 or proven_all)
    return res


def _track_bytes(stream, t, shift):
    a0, data = stream
    size = (t["end"] - t["start"]) * RAW
    o = (t["start"] - a0) * RAW + 4 * shift
    seg = data[max(o, 0):o + size]
    if o < 0:
        seg = bytes(-o) + seg
    return seg.ljust(size, b"\0")


def _find_shift(stream, lay, run, roms, zlib):
    """Drive read offset: shift the stream until a music track's CRC matches redump.org. A track in the middle
    of the run is tried first (its neighbours give real samples on both sides)."""
    order = sorted(run, key=lambda k: roms[k][1])
    probe = next((k for k in order if k not in (run[0], run[-1])), order[0])
    lim = MARGIN * 588 - 1
    for s in sorted(range(-lim, lim + 1), key=abs):
        if zlib.crc32(_track_bytes(stream, lay[probe], s)) == roms[probe][2]:
            return s
    return None


def _wav(raw_path, wav_path):
    n = os.path.getsize(raw_path)
    with open(raw_path, "rb") as fi, open(wav_path, "xb") as fo:
        fo.write(b"RIFF" + struct.pack("<I", 36 + n) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 2, 44100, 176400, 4, 16)
                 + b"data" + struct.pack("<I", n))
        for b in iter(lambda: fi.read(8 << 20), b""):
            fo.write(b)
