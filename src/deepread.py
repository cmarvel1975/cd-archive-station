"""Deep read: CD imaging straight from the drive, with per-sector proof and repair.

How a disc is read (every step is written to read_log.jsonl and summarised in READ_REPORT.md):

1. Probe       drive model, C2 support, speeds, TOC, sessions, capacity.
2. Read pass   every sector of the data track as a raw 2352-byte sector with the drive's C2 error
               flags (READ CD). Each sector proves itself: sync pattern, its own address in the header,
               and the EDC (a CRC-32 the disc carries for every sector). No second pass is needed for
               a sector that proves itself, and there is no "end of the file system" limit.
3. Repair      a sector that fails is repaired from what was read: known bytes (sync/header), byte
               voting across reads, the sector's own Reed-Solomon P/Q parity with C2 flags as erasures
               (cdsector.py). Only an EDC-proven result is accepted.
4. Re-read     sectors still bad are read again in rounds: the drive cache is defeated before each try,
               the sector is approached from different directions, and the speed steps down
               (max -> 8x -> 4x -> 1x): a scratch that fails at one speed often reads at another. Every
               read adds evidence to the repair (votes and erasures), so reads that are each wrong
               can still add up to a proven sector. READ(10) is also tried: some drives retry harder
               internally for it.
5. Audio       music tracks are read as one stream with C2 flags; flagged sectors are re-read until a
               clean or majority copy exists; a second pass checks the rest unless redump.org already
               proves the tracks.
6. Output      true raw BIN/CUE (the bytes on the disc, not rebuilt), ISO of the file system, a sector
               map, and the list of files touched by any sector that could not be proven.
"""
import hashlib
import json
import os
import time
import zlib

import cdsector
import rawgen
from scsi import Drive, ScsiError, c2_count

RAW = 2352
CHUNK = 24
MARGIN = 12          # audio sectors read before/after the audio area, for offset correction

GOOD, RECOVERED, BAD, TODO = 1, 2, 3, 0

PLANS = {
    # (speed x or None = max, tries per sector in this round)
    "quick": [(None, 3)],
    "deep": [(None, 4), (8, 4), (4, 6), (1, 10)],
    "max": [(None, 6), (16, 6), (8, 8), (4, 10), (2, 12), (1, 20)],
}

MAP_FILE = None
LOG = None


def log(event, **kw):
    if LOG:
        try:
            with open(LOG, "a", encoding="utf-8") as f:
                f.write(json.dumps({"t": round(time.time(), 2), "event": event, **kw}, default=str) + "\n")
        except OSError:
            pass


class Map:
    """Live picture of the read for the interface (.readmap.json)."""

    def __init__(self, label, start, count, unit):
        self.label, self.start, self.count, self.unit = label, start, count, unit
        self.done = 0
        self.bad, self.rec = set(), set()
        self.t0 = time.time()
        self.last = 0
        self.phase = ""
        self.speed_label = "max"

    def write(self, force=False):
        if not MAP_FILE:
            return
        now = time.time()
        if not force and now - self.last < 0.7:
            return
        self.last = now
        el = max(now - self.t0, 0.001)
        try:
            tmp = MAP_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"label": self.label, "start": self.start, "count": self.count, "done": self.done,
                           "bad": sorted(b - self.start for b in self.bad)[:3000],
                           "rec": sorted(r - self.start for r in self.rec)[:3000],
                           "bad_total": len(self.bad), "rec_total": len(self.rec), "phase": self.phase,
                           "speed": self.speed_label,
                           "mbps": round(self.done * self.unit / el / 1048576, 3), "t": now}, f)
            os.replace(tmp, MAP_FILE)
        except OSError:
            pass


def _placeholder(lba, mode):
    return rawgen.sector_ref(lba, bytes(2048)) if mode != 2 else (cdsector.SYNC + cdsector.msf_header(lba) + b"\x02" + bytes(RAW - 16))


class DataReader:
    def __init__(self, d, start, count, out, say, plan, total_sectors, budget_s=None):
        self.d, self.start, self.count, self.out, self.say = d, start, count, out, say
        self.plan, self.total, self.budget = plan, total_sectors, budget_s
        self.status = bytearray(count)
        self.sec = {}            # lba -> cdsector.Sector for every sector that was ever in doubt
        self.mode = None
        self.map = Map("Data track", start, count, 2048)
        self.notes = []
        self.scsi_errors = {}
        self.c2_sectors = 0
        self.nonstandard = []

    def _err(self, e):
        k = str(e)
        self.scsi_errors[k] = self.scsi_errors.get(k, 0) + 1

    def _write(self, lba, raw):
        self.out.seek((lba - self.start) * RAW)
        self.out.write(raw)

    def _classify(self, lba0, items):
        """items: [(raw, c2) or None] for consecutive sectors starting at lba0."""
        raws = [it[0] if it else None for it in items]
        ok = cdsector.check_batch(raws, lba0)
        for k, it in enumerate(items):
            lba = lba0 + k
            i = lba - self.start
            if it and self.mode is None and ok[k]:
                self.mode = it[0][15]
            flagged = bool(it and it[1] and any(it[1]))
            if flagged:
                self.c2_sectors += 1
            if it and ok[k] and not flagged:
                self.status[i] = GOOD
                self._write(lba, it[0])
                continue
            s = self.sec.setdefault(lba, cdsector.Sector(lba))
            if it:
                s.add(*it)
            if s.reads and s.solve(self.mode or 1):
                self.status[i] = RECOVERED
                self._write(lba, s.best)
                if s.nonstandard:
                    self.nonstandard.append(lba)
                if flagged and ok[k]:
                    pass    # drive flagged bytes it then corrected: still counted as recovered, logged below
                self.map.rec.add(lba)
                log("recovered", lba=lba, how=s.how, reads=len(s.reads), c2=c2_count(it[1]) if it else None)
            else:
                self.status[i] = BAD
                self.map.bad.add(lba)
                self._write(lba, s.best if s.best else _placeholder(lba, self.mode or 1))
                log("bad", lba=lba, reads=len(s.reads), c2=c2_count(it[1]) if it and it[1] else None)

    def first_pass(self):
        d, start, count = self.d, self.start, self.count
        d.set_speed(None)
        self.map.phase = "Reading every sector (raw + C2 error flags)"
        pend, pend_lba = [], start
        lba = start
        t_last = time.time()
        while lba < start + count:
            n = min(CHUNK, start + count - lba)
            try:
                items = d.read_cd(lba, n, c2=True)
            except ScsiError as e:
                self._err(e)
                log("chunk_error", lba=lba, n=n, error=str(e))
                items = []
                for k in range(n):
                    try:
                        items.append(d.read_cd(lba + k, 1, c2=True)[0])
                    except ScsiError as e2:
                        self._err(e2)
                        items.append(None)
            pend += items
            lba += n
            if len(pend) >= 480 or lba >= start + count:
                self._classify(pend_lba, pend)
                pend_lba += len(pend)
                pend = []
            self.map.done = lba - start
            self.map.write()
            if time.time() - t_last > 3 or lba >= start + count:
                t_last = time.time()
                el = max(time.time() - self.map.t0, 0.001)
                self.say(f"Data track, reading {100 * (lba - start) // count}%: sector {lba - start:,} of {count:,}, "
                         f"{(lba - start) * 2048 / el / 1048576:.2f} MB/s, {len(self.map.bad)} not proven yet, "
                         f"{len(self.map.rec)} repaired")
        self.map.write(force=True)
        log("first_pass_done", seconds=round(time.time() - self.map.t0, 1), bad=len(self.map.bad),
            recovered=len(self.map.rec), c2_sectors=self.c2_sectors, scsi_errors=self.scsi_errors)

    def _try(self, lba, attempt, speed_label):
        d = self.d
        s = self.sec.setdefault(lba, cdsector.Sector(lba))
        d.bust_cache(lba, self.total)
        got = None
        try:
            if attempt % 3 == 2 and lba - 2 >= self.start:      # approach from before the sector
                got = d.read_cd(lba - 2, 3, c2=True)[2]
            else:
                got = d.read_cd(lba, 1, c2=True)[0]
        except ScsiError as e:
            self._err(e)
            log("reread_error", lba=lba, attempt=attempt, speed=speed_label, error=str(e))
        if got:
            s.add(*got)
        elif attempt % 2 == 1:
            try:      # READ(10): the drive's own L-EC with its internal retries; success means it checked out
                data = d.read_user(lba, 1)
                if self.mode in (None, 1):
                    s.add(rawgen.sector_ref(lba, data), None)
            except ScsiError as e:
                self._err(e)
        if s.reads and s.solve(self.mode or 1):
            return True
        return False

    def recover(self):
        t0 = time.time()
        for rnd, (speed, tries) in enumerate(self.plan, 1):
            todo = [self.start + i for i, st in enumerate(self.status) if st == BAD]
            if not todo:
                break
            lbl = f"{speed}x" if speed else "max speed"
            self.d.set_speed(speed)
            self.map.speed_label = lbl
            self.map.phase = f"Re-reading {len(todo)} sector(s): round {rnd} of {len(self.plan)} at {lbl}"
            log("round", round=rnd, speed=lbl, tries=tries, sectors=len(todo))
            fixed = 0
            for j, lba in enumerate(todo):
                if self.budget and time.time() - t0 > self.budget:
                    self.notes.append(f"re-read time limit ({self.budget // 60} min) reached")
                    log("budget_reached")
                    self.d.set_speed(None)
                    return
                for a in range(tries):
                    if self._try(lba, a, lbl):
                        s = self.sec[lba]
                        self.status[lba - self.start] = RECOVERED
                        self.map.bad.discard(lba)
                        self.map.rec.add(lba)
                        self._write(lba, s.best)
                        fixed += 1
                        log("recovered", lba=lba, how=s.how, reads=len(s.reads), round=rnd, speed=lbl)
                        break
                else:
                    s = self.sec[lba]
                    if s.best:
                        self._write(lba, s.best)
                self.map.write()
                self.say(f"Re-reading damaged sectors, round {rnd} of {len(self.plan)} at {lbl}: "
                         f"{j + 1} of {len(todo)}, {fixed} repaired this round")
            log("round_done", round=rnd, fixed=fixed, left=len(todo) - fixed)
        self.d.set_speed(None)
        self.map.write(force=True)


def _audio_pass(d, a0, a1, label, sink, say, rereads=8):
    """Read a0..a1 as CD-DA with C2; returns (sha256, bad_sector_lbas, c2_left_lbas)."""
    h = hashlib.sha256()
    bad, c2_left = [], []
    m = Map(label, a0, a1 - a0, RAW)
    m.phase = label
    lba = a0
    while lba < a1:
        n = min(CHUNK, a1 - lba)
        try:
            items = d.read_cd(lba, n, c2=True, audio=True)
        except ScsiError:
            items = []
            for k in range(n):
                try:
                    items.append(d.read_cd(lba + k, 1, c2=True, audio=True)[0])
                except ScsiError:
                    items.append(None)
        block = []
        for k, it in enumerate(items):
            L = lba + k
            if it and not (it[1] and any(it[1])):
                block.append(it[0])
                continue
            # flagged or unreadable: read again until a clean copy, else the most common copy
            seen = {}
            if it:
                seen[it[0]] = 1
            clean = None
            for r in range(rereads):
                d.bust_cache(L, a1)
                try:
                    raw, c2 = d.read_cd(L, 1, c2=True, audio=True)[0]
                except ScsiError:
                    continue
                if not any(c2):
                    clean = raw
                    break
                seen[raw] = seen.get(raw, 0) + 1
            if clean is not None:
                block.append(clean)
                m.rec.add(L)
                log("audio_recovered", lba=L, tries=r + 1)
            elif seen:
                block.append(max(seen.items(), key=lambda kv: kv[1])[0])
                c2_left.append(L)
                m.bad.add(L)
                log("audio_c2_left", lba=L, copies=len(seen))
            else:
                block.append(bytes(RAW))
                bad.append(L)
                m.bad.add(L)
        b = b"".join(block)
        h.update(b)
        if sink:
            sink.write(b)
        lba += n
        m.done = lba - a0
        m.write()
        if lba % (CHUNK * 50) < CHUNK or lba >= a1:
            say(f"{label} {100 * (lba - a0) // (a1 - a0)}%: sector {lba - a0:,} of {a1 - a0:,}")
    m.write(force=True)
    return h.hexdigest(), bad, c2_left


def image(drive, ddir, base, progress=None, find_games=None, plan="deep", audio_passes=2, budget_min=90):
    """Image the disc in drive into ddir. find_games(sizes) -> [(name, roms)] redump.org candidates.
    Returns a result dict (also saved by the caller)."""
    say = progress or (lambda m: None)
    t_start = time.time()
    res = {"engine": "deep read 1.0", "plan": plan, "files": [], "tracks": [], "bad_sectors": 0, "mismatch": [],
           "recovered": [], "unrecovered": [], "notes": []}
    with Drive(drive) as d:
        info = d.inquiry()
        info.update(d.caps())
        if not info.get("c2_pointers", True):
            d.use_c2, d.c2_checked = False, True
            res["notes"].append("this drive reports no C2 error pointers: sectors are proven by EDC alone")
        toc = d.toc()
        cap = d.capacity()
        sessions = d.sessions()
        res["drive"] = info
        res["toc"] = toc
        res["capacity"] = cap
        res["sessions"] = sessions
        log("probe", drive=info, toc=toc, capacity=cap, sessions=sessions)
        if sessions > 1:
            res["notes"].append(f"disc has {sessions} sessions: only the first session's tracks are imaged")
        tr = [t for t in toc if t["n"] != 0xAA]
        leadout = next(t for t in toc if t["n"] == 0xAA)["lba"]
        if not tr:
            raise RuntimeError("the disc has no tracks")
        if not tr[0]["data"] or any(t["data"] for t in tr[1:]):
            raise RuntimeError("this layout (audio first, or several data tracks) is not supported by deep read yet; "
                               "use raw mode with redumper")
        starts = [0] + [t["lba"] - (150 if i == 1 else 0) for i, t in enumerate(tr) if i > 0] + [leadout]
        sizes = [(starts[i + 1] - starts[i]) * RAW for i in range(len(tr))]
        names = [f"{base} (Track {t['n']:02d}).bin" for t in tr]
        cands = find_games(sizes) if find_games else []
        res["redump_candidates"] = [c[0] for c in cands]
        game = cands[0] if cands else None
        if cands:
            log("redump_candidates", names=[c[0] for c in cands])

        # ---------------------------------------------------------------- data track
        data_count = starts[1] if len(tr) > 1 else leadout
        bin1 = os.path.join(ddir, names[0])
        with open(bin1, "x+b") as out:
            r = DataReader(d, 0, data_count, out, say, PLANS.get(plan, PLANS["deep"]), leadout,
                           budget_s=budget_min * 60 if budget_min else None)
            global MAP
            r.first_pass()
            if r.map.bad:
                say(f"{len(r.map.bad)} sector(s) not proven after the first read; starting repair rounds")
                r.recover()
            out.flush()
        st = r.status
        rec = [r.start + i for i, s in enumerate(st) if s == RECOVERED]
        bad = [r.start + i for i, s in enumerate(st) if s == BAD]
        res["data_mode"] = r.mode
        res["recovered"] = [{"lba": l, "how": r.sec[l].how, "reads": len(r.sec[l].reads)} for l in rec][:5000]
        res["unrecovered"] = [{"lba": l, "reads": len(r.sec[l].reads) if l in r.sec else 0,
                               "doubtful_bytes": r.sec[l].doubtful_bytes() if l in r.sec else 2048} for l in bad][:5000]
        res["nonstandard_ecc"] = r.nonstandard[:200]
        res["scsi_errors"] = r.scsi_errors
        res["c2_sectors_first_pass"] = r.c2_sectors
        res["notes"] += r.notes
        res["tracks"].append({"n": 1, "kind": "data", "sectors": data_count, "proven": data_count - len(bad),
                              "recovered": len(rec), "bad_count": len(bad), "bad_lbas": bad[:500],
                              "passes_agree": True, "passes_read": 1})
        res["bad_sectors"] += len(bad)

        # ISO from the user data of the proven raw track
        iso = os.path.join(ddir, base + ".iso")
        user_off = 24 if r.mode == 2 else 16
        with open(bin1, "rb") as fi:
            fi.seek(16 * RAW)
            pv = fi.read(RAW)[user_off:user_off + 2048]
            isolen = data_count
            if pv[1:6] == b"CD001":
                n = int.from_bytes(pv[80:84], "little")
                if 0 < n <= data_count:
                    isolen = n
            res["iso_sectors"] = isolen
            fi.seek(0)
            with open(iso, "xb") as fo:
                left = isolen
                while left:
                    k = min(left, 2048)
                    blob = fi.read(k * RAW)
                    fo.write(b"".join(blob[i * RAW + user_off:i * RAW + user_off + 2048] for i in range(k)))
                    left -= k
        res["iso"] = iso

        # ---------------------------------------------------------------- audio
        stream, shift, audio_proven = None, 0, False
        if len(tr) > 1:
            a0, a1 = starts[1] - MARGIN, leadout + MARGIN
            import io
            sink = io.BytesIO()
            d.set_speed(None)
            h1, abad, ac2 = _audio_pass(d, a0, a1, "Audio tracks, pass 1", sink, say)
            stream = sink.getvalue()
            hashes = [h1]
            roms = game[1] if game else None

            def track_bytes(k, sh):
                o = MARGIN * RAW + (starts[k] - starts[1]) * RAW + 4 * sh
                seg = stream[max(o, 0):o + sizes[k]]
                if o < 0:
                    seg = bytes(-o) + seg
                return seg.ljust(sizes[k], b"\0")

            if game:
                say("Finding the drive's read offset against redump.org")
                order = sorted(range(1, len(tr)), key=lambda k: roms[k][1])
                probe_k = next((k for k in order if k not in (1, len(tr) - 1)), order[0])
                lim = MARGIN * 588 - 1
                for s_ in sorted(range(-lim, lim + 1), key=abs):
                    if zlib.crc32(track_bytes(probe_k, s_)) == roms[probe_k][2]:
                        shift = s_
                        res["read_offset_samples"] = s_
                        break
                audio_proven = "read_offset_samples" in res and all(
                    hashlib.sha1(track_bytes(k, shift)).hexdigest() == roms[k][3] for k in range(1, len(tr)))
                if audio_proven:
                    say("All music tracks match redump.org exactly: no second audio pass needed")
            if not audio_proven and audio_passes > 1:
                h2, b2, c2b = _audio_pass(d, a0, a1, "Audio tracks, pass 2", None, say)
                hashes.append(h2)
                abad += b2
            inside = sorted({b for b in abad if starts[1] <= b < leadout})
            c2in = sorted({b for b in ac2 if starts[1] <= b < leadout})
            same = all(x == hashes[0] for x in hashes)
            res["tracks"].append({"n": "audio", "kind": "audio", "sectors": leadout - starts[1], "passes_agree": same,
                                  "passes_read": len(hashes), "proven_by_redump": audio_proven,
                                  "bad_count": len(inside), "bad_lbas": inside[:200], "c2_left": len(c2in)})
            res["bad_sectors"] += len(inside)
            if not same:
                res["mismatch"].append("audio")
            for k in range(1, len(tr)):
                with open(os.path.join(ddir, names[k]), "xb") as fo:
                    fo.write(track_bytes(k, shift))
            if not game:
                res["notes"].append("music tracks are not offset-corrected (disc not in redump.org); they play correctly, "
                                    "but may start a few samples early or late compared with other dumps")

        # ---------------------------------------------------------------- cue + verify
        cue = os.path.join(ddir, base + ".cue")
        with open(cue, "x", encoding="utf-8", newline="\r\n") as fo:
            for k, t in enumerate(tr):
                mode = "MODE2/2352" if (k == 0 and r.mode == 2) else ("MODE1/2352" if t["data"] else "AUDIO")
                fo.write(f'FILE "{names[k]}" BINARY\n  TRACK {t["n"]:02d} {mode}\n')
                fo.write("    INDEX 00 00:00:00\n    INDEX 01 00:02:00\n" if k == 1 else "    INDEX 01 00:00:00\n")
        res["files"] = [cue] + [os.path.join(ddir, n) for n in names] + [iso]
        try:
            d.set_speed(None)
        except Exception:
            pass

    # redump: compare every track with every same-layout entry
    shas = []
    for n in names:
        h = hashlib.sha1()
        with open(os.path.join(ddir, n), "rb") as fi:
            for b in iter(lambda: fi.read(8 << 20), b""):
                h.update(b)
        shas.append(h.hexdigest())
    res["track_sha1"] = shas
    best = None
    for name, roms in cands:
        per = [shas[k] == roms[k][3] for k in range(len(shas))]
        if best is None or sum(per) > sum(best[1]):
            best = (name, per)
    if best:
        res["redump_game"] = best[0]
        res["redump_tracks"] = best[1]
        res["redump_exact"] = all(best[1])
    res["seconds"] = round(time.time() - t_start, 1)
    data_ok = not bad
    audio_ok = all(t["passes_agree"] and not t["bad_count"] and not t.get("c2_left") for t in res["tracks"] if t["kind"] == "audio") or audio_proven
    res["verified"] = bool(res.get("redump_exact")) or (data_ok and audio_ok and not res["mismatch"])
    return res
