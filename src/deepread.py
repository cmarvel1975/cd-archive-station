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
import datetime
import hashlib
import json
import os
import time
import zlib

import cdsector
import rawgen
from scsi import Drive, DriveHung, ScsiError, c2_count

RAW = 2352
CHUNK = 24
MARGIN = 12          # audio sectors read before/after the audio area, for offset correction

GOOD, RECOVERED, BAD, TODO = 1, 2, 3, 0
PROTECTED, SKIPPED = 4, 5
# PROTECTED, SKIPPED: copy-protection area: read and unreadable / predicted unreadable, not read
RUNOUT = 6
# RUNOUT: one of the last two sectors of the data track, unreadable and after the end of the file system. A disc
# written track-at-once (most home-burned CD-Rs) ends each track with two run-out blocks that hold no data and
# that no drive reads, yet the TOC counts them; on a pressed single-track disc a drive may also fail the last
# sectors before the lead-out. They hold no file, so they are not damage and are never retried. (Seen Dec 20 on
# 5 of the 9 discs that ended "with errors": Linux Tools, Vampire disc 2, Icewind Dale 1 and 2, Dungeon Siege.)
END_SECTORS = 2
PROTECTION_RETRIES = 1        # read retry count asked of the drive inside copy-protection areas
# Measured Dec 21 on the GT50N with Mafia CD 1: retries 1 or 30, a SafeDisc sector still fails in ~11 s, so this
# drive ignores the count for these sectors. Kept for drives that honour it; it is always put back.

# Drive time allowed for copy-protection areas, per plan. Their unreadable sectors are made that way on
# purpose; every failed read costs the drive ~10 s of internal retries, so they are never re-read in rounds.
# Measured on a GT50N with Mafia CD 1 (SafeDisc 2.70): an unreadable sector read on its own fails in ~9 s,
# readable ones take ~5 ms each even one at a time, but a 4-sector read holding ONE unreadable sector ran into
# the 60 s command timeout and left the drive busy for another ~25 s. So protection areas are read one sector
# at a time.
# A full SafeDisc area (~600 unreadable sectors) takes ~1.5-2 h on such a drive. Owner, 12-25: protected discs
# must be archived "near exact", so the deep read waits for that too (5 minutes had left 9,410 of Mafia CD 1's
# 10,000 area sectors unread); only "quick" keeps what it could read in a minute. finish_area() completes an
# area that an older read left unfinished.
AREA_BUDGET = {"quick": 60, "deep": 7200, "max": 7200}
# Damage outside protection areas (scratches): the first pass jumps past a failed chunk, doubling the jump while
# reads keep failing (like ddrescue), and comes back afterwards to trim each skipped stretch from both ends.
# Sector by sector through a scratched band costs ~10 s per sector on a slim drive: hours for one scratch.
MAX_JUMP = 4096
TRIM_SHARE = 3          # trimming may use a third of the repair time limit (at least TRIM_MIN s); the rest is for rounds
TRIM_MIN = 600
SCRAPE_FAILS = 3        # consecutive unreadable sectors that end the scrape of a stretch
SCRAPE_WINDOW = 16      # ...or half of the last 16 (at least 8 tried): a weak band of mixed sectors
FINISH_FILE = None      # set by the caller: when this file exists, the retries end early ("Finish now")
# A chip or radial scratch damages the same spot on every turn of the disc: one or two unreadable sectors every
# 9 (inner edge) to 22 (outer edge) sectors. Once the turn length is known from a few damaged spots, the readable
# sectors between two spots are read in one go and only the predicted spot is left for the repair rounds,
# instead of paying ~10 s of drive retries for every spot along a band of tens of thousands of sectors.
TURN_MIN, TURN_MAX = 6, 60     # sectors per turn a chip can show (CD: ~9 at the hub, ~22 at the rim)
TURN_SPOTS = 5                 # damaged spots needed before trusting a turn length


def finish_requested():
    return bool(FINISH_FILE) and os.path.exists(FINISH_FILE)


def _past(deadline):
    """True once the deadline has passed or the owner asked to finish now."""
    return time.time() > deadline or finish_requested()


def damaged_spots(lbas):
    """Sorted unreadable sectors -> the first sector of each spot (a spot of 2-3 neighbours counts once)."""
    out = []
    for l in sorted(set(lbas)):
        if out and l - last <= 2:
            last = l
            continue
        out.append(l)
        last = l
    return out


def turn_period(lbas):
    """Sectors per disc turn when the damage repeats once per turn (a chip, a scratch from the hub outward),
    else None. Gaps of two or three turns (a spot that happened to read) are allowed."""
    spots = damaged_spots(lbas)
    if len(spots) < TURN_SPOTS:
        return None
    gaps = sorted(b - a for a, b in zip(spots, spots[1:]))
    m = gaps[len(gaps) // 2]
    if not TURN_MIN <= m <= TURN_MAX:
        return None
    turns = 0
    for a, b in zip(spots, spots[1:]):
        k = round((b - a) / m)
        if k < 1 or k > 3 or abs((b - a) - k * m) > 2 + k:
            return None
        turns += k
    return (spots[-1] - spots[0]) / turns


def lba_runs(lbas):
    """Sorted sector numbers -> [[first, count], ...]: a whole scratched band fits in a few entries."""
    out = []
    for l in sorted(set(lbas)):
        if out and l == out[-1][0] + out[-1][1]:
            out[-1][1] += 1
        else:
            out.append([l, 1])
    return out


ZONE_GIVEUP = 12        # sectors in a row in one damaged zone that fail every try (about 50 reads), with nothing
                        # recovered there this round, before the zone is given up (libfreemkv stops after 50 reads)
DEAD_SAMPLE = 64        # a given-up zone is only sampled once per this many sectors in later rounds
DEAD_SAMPLES_TRIED = 4  # ... and the sampling of it ends for the round after this many fail


def bad_zones(status, start):
    """[(first, end)] of contiguous BAD sectors (absolute LBAs, end exclusive)."""
    out, i = [], 0
    while i < len(status):
        if status[i] == BAD:
            j = i
            while j < len(status) and status[j] == BAD:
                j += 1
            out.append((start + i, start + j))
            i = j
        else:
            i += 1
    return out


def retry_order(status, start, has_data=()):
    """BAD sectors in the order the repair rounds try them: sectors that already gave some data first (more
    reads let ECC finish them), then by distance from the edge of their damaged zone (edges come back far
    more often than the middle of a scratch)."""
    order = []
    for a, b in bad_zones(status, start):
        for lba in range(a, b):
            order.append((0 if lba in has_data else 1, min(lba - a, b - 1 - lba), lba))
    return [lba for _, _, lba in sorted(order)]


def mapfile_text(status, start):
    """The read as a GNU ddrescue mapfile in 2048-byte ISO sectors: '+' proven, '-' tried and unreadable,
    '?' never tried. ddrescue (or a second drive) can then finish just the missing sectors."""
    sym = {GOOD: "+", RECOVERED: "+", BAD: "-", PROTECTED: "-", RUNOUT: "-", TODO: "?", SKIPPED: "?"}
    out = ["# Mapfile. Created by CD Archive Station (GNU ddrescue format, 2048-byte sectors)",
           "# current_pos  current_status  current_pass", "0x00000000     +               1",
           "#      pos        size  status"]
    i = 0
    while i < len(status):
        c = sym.get(status[i], "?")
        j = i
        while j < len(status) and sym.get(status[j], "?") == c:
            j += 1
        out.append(f"0x{(start + i) * 2048:08X}  0x{(j - i) * 2048:08X}  {c}")
        i = j
    return "\n".join(out) + "\n"


def unproven_lbas(res, image=None):
    """Every sector a read could not prove. read_result.json keeps the full list as runs; results written
    before 0.7.16 kept only the first 5,000 sectors, so when that list is short and the image is at hand,
    the image itself says which sectors were never proven (EDC fails, or the zero-filled stand-in)."""
    if res.get("unrecovered_runs") is not None:
        return [a + i for a, n in res["unrecovered_runs"] for i in range(n)]
    listed = [x["lba"] for x in res.get("unrecovered", [])]
    if image is None or len(listed) >= res.get("bad_sectors", 0) or not str(image).lower().endswith(".bin"):
        return listed
    # The cut list holds the lowest sectors, so the missing ones all lie past its end. A never-read sector was
    # stored as a zero-filled stand-in, which a real all-zero sector also looks like: take the candidates in
    # order and stop at the count the read reported.
    after = max(listed) if listed else -1
    want = res.get("bad_sectors", 0) - len(listed)
    found = []
    with open(image, "rb") as f:
        f.seek((after + 1) * RAW)
        lba = after + 1
        while len(found) < want:
            s = f.read(RAW)
            if len(s) < RAW:
                break
            ok, _ = cdsector.check(s, lba)
            if not ok or s == _placeholder(lba, s[15] if s[15] in (1, 2) else 1):
                found.append(lba)
            lba += 1
    return sorted(set(listed) | set(found))
AREA_MIN = 64                 # unallocated stretch (sectors) treated as a protection area
AREA_CHUNK = 1                # sectors per read inside a protection area (see above)

PLANS = {
    # (speed x or None = max, tries per sector in this round)
    "quick": [(None, 3)],
    "deep": [(None, 4), (8, 4), (4, 6), (1, 10)],
    "max": [(None, 6), (16, 6), (8, 8), (4, 10), (2, 12), (1, 20)],
}

FEW_LEFT = 64     # this many damaged sectors or fewer: every repair round runs, even after empty ones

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
        self.bad, self.rec, self.prot = set(), set(), set()
        self.t0 = time.time()
        self.last = 0
        self.phase = ""
        self.speed_label = "max"
        self.deadline = None            # epoch time a time limit ends this phase at the latest
        self.hist = [(self.t0, 0)]      # (time, sectors done) of recent writes, for the time-left range
        self.last_good = self.t0        # when the drive last gave new good data
        self._seen = (0, 0, 0)

    def estimate(self, now):
        """(low, high) seconds left for the sector-by-sector pass, from the pace of the last 2 minutes
        (and the last 15 as the slow end), or None while there is no recent pace to go by."""
        left = self.count - self.done
        if left <= 0:
            return None

        def rate(window):
            old = [(t, d) for t, d in self.hist if now - t <= window and now - t >= 5]
            if not old:
                return 0.0
            t, d = old[0]
            return (self.done - d) / (now - t) if now > t else 0.0
        fast, slow = rate(120), rate(900)
        if fast <= 0:
            return None
        slow = min(fast, slow) if slow > 0 else fast
        return [round(left / fast * 0.85), round(left / slow * 1.3)]

    def write(self, force=False):
        if not MAP_FILE:
            return
        now = time.time()
        if not force and now - self.last < 0.7:
            return
        self.last = now
        el = max(now - self.t0, 0.001)
        seen = (self.done, -len(self.bad), len(self.rec))
        if any(a > b for a, b in zip(seen, self._seen)):
            self.last_good = now
        self._seen = seen
        eta = self.estimate(now)
        self.hist = [(t, d) for t, d in self.hist if now - t <= 900] + [(now, self.done)]
        try:
            tmp = MAP_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"label": self.label, "start": self.start, "count": self.count, "done": self.done,
                           "bad": sorted(b - self.start for b in self.bad)[:3000],
                           "rec": sorted(r - self.start for r in self.rec)[:3000],
                           "prot": _ranges(self.prot, self.start),
                           "bad_total": len(self.bad), "rec_total": len(self.rec), "prot_total": len(self.prot),
                           "phase": self.phase,
                           "eta": eta, "deadline": self.deadline, "last_good": self.last_good,
                           "proven_pct": round(max(0, self.done - len(self.bad)) * 100.0 / max(self.count, 1), 1),
                           "speed": self.speed_label,
                           "mbps": round(self.done * self.unit / el / 1048576, 3), "t": now}, f)
            os.replace(tmp, MAP_FILE)
        except OSError:
            pass


def _ranges(lbas, start):
    """[[first, last], ...] offsets from start: a protection area has thousands of sectors, ranges stay small."""
    out = []
    for x in sorted(lbas):
        x -= start
        if out and out[-1][1] == x - 1:
            out[-1][1] = x
        else:
            out.append([x, x])
    return out[:3000]


# ---------------------------------------------------------------- copy protection
# File names that only these protection systems put on a disc. Only the name is reported; nothing on the
# disc is changed or worked around: the reader just stops spending hours on sectors made unreadable on purpose.
MARKERS = [
    ("SafeDisc", {"00000001.TMP", "00000002.TMP", "SECDRV.SYS", "DRVMGT.DLL", "CLCD16.DLL", "CLCD32.DLL",
                  "CLOKSPL.EXE", "DPLAYERX.DLL"}, (".ICD",), True),
    ("LaserLock", set(), ("LASERLOK",), True),
    ("SecuROM", {"CMS16.DLL", "CMS_95.DLL", "CMS32_95.DLL", "CMS_NT.DLL", "CMS32_NT.DLL"}, (), False),
    # StarForce ships a set of PROTECT.* files (BinaryObjectScanner): one generic name alone proves nothing.
    ("StarForce", {"PROTECT.DLL", "PROTECT.EXE", "PROTECT.X86", "PROTECT.X64", "PROTECT.MSG"}, (), False),
]
# Fewest marker files that must be present before a protection is named.
MIN_HITS = {"StarForce": 2}
# Protections that check where sectors physically sit on the disc (Data Position Measurement / twin sectors).
# A BIN/CUE keeps every byte but not that layout, so the copy will not pass the game's own disc check.
DPM = {"SecuROM", "StarForce"}


# "Looking for copy protection" only reads the file list. On a scratched disc each of those reads can take
# the drive's full retry time, so the check gets a short budget and short commands, then the read goes on.
PROTECTION_SECONDS = 20
PROTECTION_CMD_TIMEOUT = 20


class ProtectionCheckSkipped(Exception):
    """The file list was too slow (or impossible) to read for the copy-protection check."""


class _DriveImage:
    """iso9660-style sector reader straight from the drive (READ(10)), with a small cache.
    With a deadline, every read first checks the time and gives up once it has passed."""

    def __init__(self, d, count, deadline=None, cmd_timeout=60):
        self.d, self.count, self.cache = d, count, {}
        self.deadline, self.cmd_timeout = deadline, cmd_timeout

    def _read(self, lba, n):
        if self.deadline is not None and time.time() > self.deadline:
            raise ProtectionCheckSkipped("the file list is slow to read (scratches?)")
        if self.cmd_timeout >= 60:
            return self.d.read_user(lba, n)
        return self.d.read_user(lba, n, timeout=self.cmd_timeout)

    def sector(self, lba):
        if lba not in self.cache:
            self.cache[lba] = self._read(lba, 1)
        return self.cache[lba]

    def read(self, lba, size):
        n = (size + 2047) // 2048
        if n > 1 and any(lba + i not in self.cache for i in range(n)):
            for i0 in range(0, n, 32):
                k = min(32, n - i0)
                blob = self._read(lba + i0, k)
                for j in range(k):
                    self.cache[lba + i0 + j] = blob[j * 2048:(j + 1) * 2048]
        return b"".join(self.sector(lba + i) for i in range(n))[:size]


def detect_protection(d, count):
    """Look at the disc's file names for copy-protection markers. For SafeDisc and LaserLock, every
    unallocated stretch of AREA_MIN+ sectors (outside every file, folder and file-system table) is returned
    as a protection area: that is where those systems put their unreadable sectors.
    Returns None for an unprotected disc, else {"name", "markers", "areas": [[first, end), ...]}."""
    import iso9660
    img = _DriveImage(d, count, deadline=time.time() + PROTECTION_SECONDS, cmd_timeout=PROTECTION_CMD_TIMEOUT)
    try:
        entries = iso9660.walk(img)
    except ProtectionCheckSkipped:
        raise
    except Exception as e:
        raise ProtectionCheckSkipped(f"the file list could not be read ({e})")
    if not entries:
        return None
    names = {e["path"].rsplit("\\", 1)[-1].upper(): e for e in entries if not e["dir"]}
    dirs = {e["path"].rsplit("\\", 1)[-1].upper() for e in entries if e["dir"]}
    found, gaps = [], False
    for name, exact, parts, has_areas in MARKERS:
        hits = sorted(n for n in names if n in exact or any(p in n for p in parts))
        hits += sorted(n + "\\" for n in dirs if any(p in n for p in parts))
        if len(hits) >= MIN_HITS.get(name, 1):
            found.append((name, hits))
            gaps = gaps or has_areas
    if not found:
        return None
    areas = []
    if gaps:
        used = [(0, 18)]
        pv = img.sector(16)
        tsize = (int.from_bytes(pv[132:136], "little") + 2047) // 2048
        for off, order in ((140, "little"), (144, "little"), (148, "big"), (152, "big")):
            t = int.from_bytes(pv[off:off + 4], order)
            if t:
                used.append((t, t + max(tsize, 1)))
        for lba in range(17, 32):          # further volume descriptors (Joliet etc.) up to the terminator
            v = img.sector(lba)
            if v[1:6] != b"CD001":
                break
            used.append((lba, lba + 1))
            if v[0] == 255:
                break
        used += [(e["lba"], e["lba"] + max(e["sectors"], 1)) for e in entries]
        used.sort()
        pos = 0
        for a, b in used:
            if a - pos >= AREA_MIN:
                areas.append([pos, min(a, count)])
            pos = max(pos, b)
        if count - pos >= AREA_MIN:
            areas.append([pos, count])
        areas = [x for x in areas if x[0] < count and x[1] > x[0]]
    name = " + ".join(n for n, _ in found)
    if any(n == "SafeDisc" for n, _ in found):
        ver = _safedisc_version(img, entries) or _secdrv_version(entries)
        if ver:
            name = name.replace("SafeDisc", ver, 1)
    return {"name": name, "markers": [h for _, hs in found for h in hs][:20], "areas": areas,
            "dpm": any(n in DPM for n, _ in found)}


# SafeDisc version by the size of its secdrv.sys driver (BinaryObjectScanner's table, from redump entries):
# used when no program on the disc carries the version block (e.g. the game's program is inside an installer).
SECDRV_SIZES = {14304: "1.06.000-1.20.001", 14368: "1.30.010-1.35.000", 10848: "1.40.004-1.41.001",
                11968: "1.45.011", 11616: "1.50.020", 18768: "2.05.030", 20128: "2.10.030",
                27440: "2.30.030-2.30.033", 28624: "2.40.010-2.40.011", 28400: "2.51.020-2.51.021",
                29392: "2.60.052", 11376: "2.70.030-2.72.000", 12464: "2.80.010-2.80.011", 12400: "2.90.040",
                12528: "3.10.020-3.15.011", 11973: "3.20.020-3.20.022", 163644: "4.00.000-4.70.000"}


def _secdrv_version(entries):
    for e in entries:
        if not e["dir"] and e["path"].upper().endswith("\\SECDRV.SYS") and e["size"] in SECDRV_SIZES:
            return "SafeDisc " + SECDRV_SIZES[e["size"]]
    return None


BOG = b"BoG_ *90.0&!!  Yy>"
SAFECAST = {"2.11.010", "2.11.020", "2.11.060", "2.16.050", "2.20.030", "2.41.000", "2.60.030", "2.66.000", "2.67.010"}


def _safedisc_version(img, entries, budget=20000):
    """Exact SafeDisc version from the version block in the protected program (the way BinaryObjectScanner,
    used by redump's MPF, names it, e.g. "SafeDisc 2.70.030"). Reads only .EXE/.ICD files, at most `budget`
    sectors in all, largest program first."""
    progs = sorted((e for e in entries if not e["dir"] and e["path"].upper().endswith((".EXE", ".ICD"))
                    and 0 < e["sectors"] <= 10000 and e["path"].count("\\") <= 2), key=lambda e: -e["sectors"])
    for e in progs:
        if e["sectors"] > budget:
            continue
        budget -= e["sectors"]
        try:
            data = img.read(e["lba"], e["size"])
        except Exception:       # noqa: BLE001  unreadable program: try the next one
            continue
        i = data.find(BOG)
        if i < 0:
            continue
        for off in (20, 32):
            v = [int.from_bytes(data[i + off + 4 * k:i + off + 4 * k + 4], "little") for k in range(3)]
            if v[0] and len(data) >= i + off + 12 and v[0] < 10 and v[1] < 100 and v[2] < 1000:
                ver = f"{v[0]}.{v[1]:02d}.{v[2]:03d}"
                return ("SafeCast " if ver in SAFECAST else "CDS-300 " if ver == "2.90.044" else "SafeDisc ") + ver
    return None


def _protection_fill(lba, mode):
    """How redump stores a sector of a protection area that cannot be read (redumper/DiscImageCreator):
    sync, the sector's own address and mode, then 0x55 bytes. Its EDC does not check out, so nobody can
    mistake it for data that was read."""
    return cdsector.SYNC + cdsector.msf_header(lba) + bytes([mode or 1]) + b"\x55" * (RAW - 16)


def _fs_sectors(f, mode, limit):
    """Size of the ISO 9660 file system in sectors, from the volume descriptor already written to the raw
    track file f (limit when there is none: then nothing counts as after the file system)."""
    try:
        f.flush()
        f.seek(16 * RAW)
        s = f.read(RAW)
        off = 24 if mode == 2 else 16
        pv = s[off:off + 2048]
        if pv[1:6] == b"CD001":
            n = int.from_bytes(pv[80:84], "little")
            if 0 < n <= limit:
                return n
    except (OSError, ValueError):
        pass
    finally:
        try:
            f.seek(0, 2)
        except (OSError, ValueError):
            pass
    return limit


def _placeholder(lba, mode):
    return rawgen.sector_ref(lba, bytes(2048)) if mode != 2 else (cdsector.SYNC + cdsector.msf_header(lba) + b"\x02" + bytes(RAW - 16))


class DataReader:
    def __init__(self, d, start, count, out, say, plan, total_sectors, budget_s=None, areas=()):
        self.d, self.start, self.count, self.out, self.say = d, start, count, out, say
        self.plan, self.total, self.budget = plan, total_sectors, budget_s
        self.areas = sorted((max(a, start), min(b, start + count)) for a, b in areas if b > start and a < start + count)
        self.status = bytearray(count)
        self.sec = {}            # lba -> cdsector.Sector for every sector that was ever in doubt
        self.mode = None
        self.map = Map("Data track", start, count, 2048)
        self.notes = []
        self.scsi_errors = {}
        self.c2_sectors = 0
        self.nonstandard = []
        self.damaged = []        # [first, end) stretches skipped by the first pass, trimmed by trim_damage
        self.jump = CHUNK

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

    def _next_area(self, lba):
        for a, b in self.areas:
            if b > lba:
                return a, b
        return None

    def _progress(self, lba, extra=""):
        start, count = self.start, self.count
        el = max(time.time() - self.map.t0, 0.001)
        self.say(f"Data track, reading {100 * (lba - start) // count}%: sector {lba - start:,} of {count:,}, "
                 f"{(lba - start) * 2048 / el / 1048576:.2f} MB/s, {len(self.map.bad)} not proven yet, "
                 f"{len(self.map.rec)} repaired{extra}")

    def first_pass(self):
        """Every sector outside the copy-protection areas (those are read last, by read_areas)."""
        d, start, count = self.d, self.start, self.count
        d.set_speed(None)
        self.map.phase = "Reading every sector (raw + C2 error flags)"
        self.map.deadline = None
        pend, pend_lba = [], start
        lba = start
        t_last = time.time()
        while lba < start + count:
            area = self._next_area(lba)
            if area and area[0] <= lba:
                if pend:
                    self._classify(pend_lba, pend)
                    pend = []
                lba = pend_lba = area[1]
                log("area_deferred", first=area[0], end=area[1])
                continue
            n = min(CHUNK, start + count - lba, (area[0] - lba) if area else CHUNK)
            try:
                items = d.read_cd(lba, n, c2=True)
                self.jump = CHUNK
            except ScsiError as e:
                self._err(e)
                log("chunk_error", lba=lba, n=n, error=str(e))
                self._settle(e)
                limit = area[0] if area else start + count
                end = min(lba + n + self.jump, limit)
                self.jump = min(self.jump * 2, MAX_JUMP)
                if pend:
                    self._classify(pend_lba, pend)
                    pend = []
                if self.damaged and self.damaged[-1][1] == lba:
                    self.damaged[-1] = (self.damaged[-1][0], end)
                else:
                    self.damaged.append((lba, end))
                log("damage_skipped", first=lba, end=end)
                lba = pend_lba = end
                self.map.done = lba - start
                self.map.write()
                t_last = time.time()
                self._progress(lba, ": skipped a damaged spot, coming back to it later")
                continue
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
                self._progress(lba)
        if pend:
            self._classify(pend_lba, pend)
        self.map.write(force=True)
        log("first_pass_done", seconds=round(time.time() - self.map.t0, 1), bad=len(self.map.bad),
            recovered=len(self.map.rec), c2_sectors=self.c2_sectors, scsi_errors=self.scsi_errors)

    def _one(self, lba, n):
        """One plain read for trimming: the items, or None after an error (drive settled)."""
        try:
            return self.d.read_cd(lba, n, c2=True)
        except ScsiError as e:
            self._err(e)
            self._settle(e)
            return None

    def _tick(self, j, lba):
        """Progress while trimming, every few seconds."""
        if time.time() - getattr(self, "_tick_t", 0.0) < 3:
            return
        self._tick_t = time.time()
        self.map.write()
        self.say(f"Damaged spots: {j + 1} of {len(self.damaged)}, at sector {lba:,}, "
                 f"{len(self.map.bad)} not readable so far")

    def trim_damage(self, deadline):
        """Come back to the stretches the first pass skipped: read forward from the start sector by sector up
        to the first failure, then backward from the end sector by sector up to the first failure (single
        sectors: a multi-sector read that meets an unreadable sector can hang for the full 60 s timeout).
        What is left between is marked not proven, for the repair rounds. Past the deadline, the rest of every
        stretch is marked not proven without reading."""
        if not self.damaged:
            return
        self.map.phase = "Damaged spots: reading up to the scratch from both sides"
        self.map.deadline = deadline
        self._tick_t = 0.0
        left = 0
        for j, (a, b) in enumerate(self.damaged):
            pos, end = a, b
            while pos < end and time.time() <= deadline:   # stops at the first failure: cheap, kept on "Finish now"
                self._tick(j, pos)
                it = self._one(pos, 1)
                self._classify(pos, it or [None])
                pos += 1
                if not it or self.status[pos - 1 - self.start] == BAD:
                    break
            while end > pos and time.time() <= deadline:   # same from the end
                self._tick(j, end - 1)
                it = self._one(end - 1, 1)
                self._classify(end - 1, it or [None])
                end -= 1
                if not it or self.status[end - self.start] == BAD:
                    break
            # scrape what is between, sector by sector: two scratches close together leave readable sectors
            # in the middle; several failures in a row mean a real scratched band, left to the repair rounds
            fails, recent = 0, []
            while pos < end and fails < SCRAPE_FAILS and not _past(deadline):
                if len(recent) >= 8 and 2 * sum(recent[-SCRAPE_WINDOW:]) >= len(recent[-SCRAPE_WINDOW:]):
                    break               # a weak band: mostly unreadable, left to the time-limited repair rounds
                self._tick(j, pos)
                it = self._one(pos, 1)
                self._classify(pos, it or [None])
                bad_now = not it or self.status[pos - self.start] == BAD
                fails = fails + 1 if bad_now else 0
                recent.append(1 if bad_now else 0)
                pos += 1
                if bad_now and fails == 1:
                    per = turn_period(self._bad_before(pos, TURN_MAX * 12))
                    if per:
                        pos = self._read_by_turns(j, pos - 1, end, per, deadline)
                        break
            if end > pos:
                self._classify(pos, [None] * (end - pos))
                left += end - pos
            log("damage_trimmed", first=a, end=b, left=[pos, end])
            self.map.write()
            self.say(f"Damaged spots: {j + 1} of {len(self.damaged)} trimmed, {len(self.map.bad)} sector(s) left to repair")
        self.map.write(force=True)
        log("trim_done", stretches=len(self.damaged), left=left)

    def end_sectors(self, fs_end):
        """The unreadable sectors at the very end of the track (at most END_SECTORS) that lie at or after
        fs_end, the first sector after the file system: they hold no file."""
        out = []
        for i in range(self.count - 1, max(self.count - 1 - END_SECTORS, -1), -1):
            if self.status[i] != BAD or self.start + i < fs_end:
                break
            out.append(self.start + i)
        return sorted(out)

    def mark_runout(self, fs_end):
        """Single data track: the end sectors become RUNOUT (not damage, not retried)."""
        lbas = self.end_sectors(fs_end)
        for l in lbas:
            self.status[l - self.start] = RUNOUT
            self.map.bad.discard(l)
        if lbas:
            self.notes.append(f"the last {len(lbas)} sector(s) of the track could not be read; they come after the end "
                              "of the file system and hold no file (the run-out a CD writer leaves after a track, or "
                              "the end of the disc a drive cannot read): not damage")
            log("runout", lbas=lbas)
        return lbas

    def cut_end(self, k):
        """Mixed mode: drop the last k sectors from the data track (they belong to the music's pause)."""
        for l in range(self.start + self.count - k, self.start + self.count):
            self.map.bad.discard(l)
            self.sec.pop(l, None)
        self.count -= k
        del self.status[self.count:]
        self.damaged = [(a, min(b, self.start + self.count)) for a, b in self.damaged if a < self.start + self.count]
        log("data_track_cut", sectors=k, count=self.count)

    def _bad_before(self, pos, span):
        """Unreadable sectors among the `span` sectors before pos."""
        a = max(self.start, pos - span)
        return [a + i for i, st in enumerate(self.status[a - self.start:pos - self.start]) if st == BAD]

    def _read_by_turns(self, j, spot, end, per, deadline):
        """The damage repeats once per turn (`per` sectors): read the sectors between two predicted spots in one
        command and leave each predicted spot (2-3 sectors) for the repair rounds. A read that fails means the
        prediction drifted: the spot is found sector by sector and the turn length corrected from it.
        `spot` is a damaged sector just read. Returns where reading stopped."""
        log("turn_damage", at=spot, sectors_per_turn=round(per, 2))
        self.notes.append(f"damage repeats on every turn of the disc from sector {spot} ({per:.1f} sectors per "
                          "turn, like a chip in the disc's layer): read between the damaged spots")
        pos = spot + 1
        while pos < end and pos - spot <= 2 and self.status[pos - self.start] == BAD:
            pos += 1                                      # its neighbour, part of the same spot
        seen = [spot]                                      # damaged spots actually seen, for the turn length
        anchor = spot + 0.5                                # a spot's true middle lies inside its first sector
        def bad1(x):                                       # one sector on its own: True when unreadable
            one = self._one(x, 1)
            self._classify(x, one or [None])
            return not one or self.status[x - self.start] == BAD

        while pos < end and not _past(deadline):
            self._tick(j, pos)
            pred = anchor + per
            while pred < pos + 1:
                pred += per
            lo = min(end, max(pos, int(pred) - 1))        # the sectors the next spot may cover: [lo, hi)
            hi = min(end, int(pred) + 2)
            a, b, found = pos, lo, None
            if a < b:              # first sector on its own: a damaged one is the last spot running long
                if bad1(a):
                    first = a - 1 if self.status[a - 1 - self.start] == BAD else a
                    per = self._turn_seen(seen, first, per)
                    anchor = first + 0.5                   # the prediction ran early: move it on
                    pos = a + 1
                    continue
                a += 1
            if a < b and bad1(b - 1):   # last sector on its own: a damaged one is the next spot coming early
                found, b = b - 1, b - 1
            while a < b:                                   # the readable sectors between, in one go
                n = min(CHUNK, b - a)
                it = self._one(a, n)
                if it:
                    self._classify(a, it)
                    a += n
                    continue
                for x in range(a, a + n):                  # drifted further: find the spot sector by sector
                    if bad1(x):
                        found = x
                        break
                break
            if found is not None:
                per = self._turn_seen(seen, found, per)
                anchor = found + 0.5
                pos = found + 1
                while pos < end and pos - found <= 2 and self.status[pos - self.start] != GOOD and bad1(pos):
                    pos += 1
                continue
            if hi > lo:
                self._classify(lo, [None] * (hi - lo))     # left for the repair rounds
            anchor = pred
            pos = max(hi, pos)
        return pos

    def sweep_turns(self, todo, deadline):
        """Saved reads from before 0.8.4 wrote off a chipped band as one big block once their time ran out.
        Each long unproven run that follows damage repeating once per turn is read turn by turn first."""
        todo_set = set(todo)
        runs = [(a, a + n) for a, n in lba_runs(todo) if n >= 4 * TURN_MAX]
        self.damaged = runs
        for j, (a, b) in enumerate(runs):
            if _past(deadline):
                break
            before = [x for x in range(max(self.start, a - 12 * TURN_MAX), a) if x in todo_set]
            per = turn_period(before)
            if not per:
                continue
            self._read_by_turns(j, damaged_spots(before)[-1], b, per, deadline)
            self.map.write()

    @staticmethod
    def _turn_seen(seen, spot, per):
        """Note a damaged spot that was actually seen; returns the turn length measured over the last few."""
        if seen and spot <= seen[-1]:
            return per
        seen.append(spot)
        del seen[:-12]
        k = round((spot - seen[0]) / per)
        if k >= 3:                                         # a long baseline: the turn grows slowly outward
            per = min(TURN_MAX, max(TURN_MIN, (spot - seen[0]) / k))
        return per

    def _settle(self, e):
        """After a command timeout (Windows error 121; on Linux the host reports a timeout) the drive keeps
        retrying for a while: wait until it answers again, so the next command is not refused too."""
        if "error 121" not in str(e) and "did not answer in time" not in str(e):
            return
        t0 = time.time()
        while time.time() - t0 < 45:
            if self.d.ready():
                return
            time.sleep(1)

    # ------------------------------------------------------------ copy-protection areas
    def _take(self, lba0, items):
        """Classify sectors read in a protection area: failures are PROTECTED, never BAD (no repair rounds)."""
        self._classify(lba0, items)
        for k in range(len(items)):
            x = lba0 + k
            if self.status[x - self.start] == BAD:
                self.status[x - self.start] = PROTECTED
                self.map.bad.discard(x)
                self.map.prot.add(x)
                self._write(x, _protection_fill(x, self.mode))

    def _read(self, lba, n):
        t0 = time.time()
        try:
            return self.d.read_cd(lba, n, c2=True)
        except ScsiError as e:
            self._err(e)
            log("area_read_error", lba=lba, n=n, seconds=round(time.time() - t0, 1), error=str(e))
            self._settle(e)
            return None

    def _single(self, lba):
        """Read one sector; True if it proved itself. A failure is marked PROTECTED."""
        items = self._read(lba, 1)
        self._take(lba, items or [None])
        return self.status[lba - self.start] in (GOOD, RECOVERED)

    def _skip(self, a, b):
        for x in range(max(a, self.start), min(b, self.start + self.count)):
            if self.status[x - self.start] == TODO:
                self.status[x - self.start] = SKIPPED
                self.map.prot.add(x)
                self._write(x, _protection_fill(x, self.mode))

    def _run_end(self, s, b, hint, deadline):
        """s is unreadable: find the first readable sector after the run that starts at s (or b).
        Probes few sectors (each failure costs ~10 s): the expected run length first, else doubling steps,
        then a binary search. Sectors inside the run that were not probed are SKIPPED."""
        lo, hi = s, None
        steps = ([hint, hint + 1, hint + 2] if hint else []) + [2 ** k for k in range(0, 12)]
        for off in steps:
            x = s + off
            if x <= lo:
                continue
            if x >= b:
                hi = b
                break
            if _past(deadline):
                break
            if self._single(x):
                hi = x
                break
            lo = x
        if hi is None:
            hi = min(lo + 1, b)
        while hi - lo > 1 and not _past(deadline):
            mid = (lo + hi) // 2
            if self._single(mid):
                hi = mid
            else:
                lo = mid
        self._skip(s, hi)
        return hi

    def read_area(self, a, b, deadline):
        """Read a copy-protection area. Its unreadable sectors come in runs that repeat at a fixed distance
        (SafeDisc 2: ~10-15 bad sectors every ~40). The first runs are measured with single reads; after
        that the reader predicts each run (a straight-line fit of every run start it measured), skips it,
        and reads only the readable stretch between runs, in full chunks. Real discs are not exact, so the
        skip covers the longest run seen plus the largest drift seen; a wrong prediction falls back to
        single reads, and that measurement improves the fit."""
        st, S = self.status, self.start
        pts, runs = [], []             # (cycle, measured run start), measured run lengths
        fit = None                     # (first start, period) once two runs a period apart are known
        jit = 0                        # how much earlier than predicted a run has started (at most 3)
        late = 0                       # how much later than predicted a run has ended (at most 3)
        cyc = 0                        # cycle number of the last run (measured or skipped)
        failed_once = False
        lba = a
        t_last = 0

        def refit():
            n = len(pts)
            mm = sum(m for m, _ in pts) / n
            ms = sum(x for _, x in pts) / n
            var = sum((m - mm) ** 2 for m, _ in pts)
            per = sum((m - mm) * (x - ms) for m, x in pts) / var
            return ms - per * mm, per

        def learn(s, e):
            nonlocal fit, cyc, pts
            runs.append(e - s)
            if fit:
                m = round((s - fit[0]) / fit[1])
                if m > cyc - 1 and abs(s - (fit[0] + m * fit[1])) <= 3:
                    pts.append((m, s))
                    fit, cyc = refit(), m
                    return
            elif pts and max(runs) + 1 <= s - pts[-1][1] <= 4 * CHUNK:
                pts.append((pts[-1][0] + 1, s))
                fit, cyc = refit(), pts[-1][0]
                log("area_pattern", at=s, run=e - s, period=round(fit[1], 2))
                return
            pts, fit, cyc = [(0, s)], None, 0      # first run, or the pattern changed: measure again

        while lba < b and not _past(deadline):
            if st[lba - S] != TODO:
                lba += 1
                continue
            if time.time() - t_last > 3:
                t_last = time.time()
                self.map.done = lba - S
                self.map.write()
                self.say(f"Copy protection area: sector {lba - S:,} ({100 * (lba - a) // max(b - a, 1)}% of the area), "
                         f"{len(self.map.prot):,} unreadable on purpose, skipped")
            if fit is None:
                if not failed_once and AREA_CHUNK > 1:
                    n = min(AREA_CHUNK, b - lba)
                    items = self._read(lba, n)
                    if items:
                        self._take(lba, items)
                        lba += n
                        continue
                    failed_once = True
                if self._single(lba):
                    lba += 1
                    continue
                e = self._run_end(lba, b, max(runs[-3:]) if runs else None, deadline)
                learn(lba, e)
                lba = e
                continue
            rmax = max(runs[-8:])
            nxt = round(fit[0] + (cyc + 1) * fit[1])
            if nxt < lba - rmax:                 # already past it (a long run): next cycle
                cyc += 1
                continue
            stop = min(nxt - jit, b)
            fail = None
            while lba < stop and not _past(deadline):
                n = min(AREA_CHUNK, stop - lba)
                items = self._read(lba, n)
                if items:
                    self._take(lba, items)
                    lba += n
                    continue
                for x in range(lba, lba + n):
                    if not self._single(x):
                        fail = x
                        break
                lba = fail if fail is not None else lba + n
                break
            if _past(deadline):
                break
            if fail is not None:                # a run came earlier than predicted
                if nxt - fail <= 3:
                    jit = max(jit, nxt - fail)
                e = self._run_end(fail, b, rmax, deadline)
                learn(fail, e)
                lba = e
                continue
            if lba < stop:
                continue
            if stop >= b:
                break
            # skip the predicted run, then make sure the sector after it reads
            s0, e = stop, min(nxt + rmax + late, b)
            longer = 0
            while e < b and not _past(deadline) and st[e - S] == TODO and not self._single(e):
                e += 1
                longer += 1
            if longer:
                late = min(max(late, longer), 3)
                if longer > 4:                  # far longer than predicted: measure again from here
                    fit, pts = None, []
            self._skip(s0, e)
            cyc += 1
            lba = e
        if lba < b:
            self.notes.append(f"copy protection area {a}-{b - 1}: time limit reached, the rest was not read")
            log("area_budget_reached", lba=lba, end=b)
            self._skip(lba, b)

    def _verify_skipped(self, deadline):
        """With time left, check skipped runs from the end backwards: if the middle sector of one reads,
        the pattern did not hold there and the run is read sector by sector. Stops after 3 runs in a row
        that really are unreadable."""
        S, st = self.start, self.status
        runs, x = [], 0
        while x < len(st):
            if st[x] == SKIPPED:
                y = x
                while y < len(st) and st[y] == SKIPPED:
                    y += 1
                if y - x <= 4 * CHUNK:
                    runs.append((S + x, S + y))
                x = y
            else:
                x += 1
        misses = 0
        for a, b in reversed(runs):
            if misses >= 3 or _past(deadline):
                break
            mid = (a + b) // 2
            st[mid - S] = TODO
            self.map.prot.discard(mid)
            if not self._single(mid):
                misses += 1
                continue
            misses = 0
            for y in range(a, b):
                if _past(deadline):
                    break
                if st[y - S] == SKIPPED:
                    st[y - S] = TODO
                    self.map.prot.discard(y)
                    self._single(y)

    def _trim_skipped(self, deadline):
        """A predicted run is skipped with some slack on both sides (runs vary by a sector or two), so the
        edges of a skipped run can hold readable sectors. Read inward from each end until the drive fails a
        sector: that costs one failed read per side, and every readable sector of the area is then in the
        image as read."""
        S, st = self.start, self.status
        runs, x = [], 0
        while x < len(st):
            if st[x] == SKIPPED:
                y = x
                while y < len(st) and st[y] == SKIPPED:
                    y += 1
                runs.append((S + x, S + y))
                x = y
            else:
                x += 1
        for a, b in runs:
            if _past(deadline):
                break
            lo = a
            while lo < b and st[lo - S] == SKIPPED and not _past(deadline):
                st[lo - S] = TODO
                self.map.prot.discard(lo)
                if not self._single(lo):
                    break
                lo += 1
            hi = b - 1
            while hi > lo and st[hi - S] == SKIPPED and not _past(deadline):
                st[hi - S] = TODO
                self.map.prot.discard(hi)
                if not self._single(hi):
                    break
                hi -= 1

    def read_areas(self, budget_s):
        if not self.areas:
            return
        t0 = time.time()
        deadline = t0 + budget_s
        self.map.phase = "Copy protection area: reading what can be read, skipping what is unreadable on purpose"
        self.map.deadline = deadline
        self.d.set_speed(None)
        # A sector made unreadable on purpose costs the drive its full internal retry loop (~9 s on a GT50N).
        # Asking for few retries inside the protection area only (MODE SELECT, never saved, put back after)
        # lets a drive that honours it fail those sectors in well under a second.
        setter = getattr(self.d, "set_read_retries", None)
        before = setter(PROTECTION_RETRIES) if setter else None
        log("protection_retries", before=before, now=PROTECTION_RETRIES if before is not None else None)
        try:
            for a, b in self.areas:
                self.read_area(a, b, deadline)
            self._verify_skipped(deadline)
            self._trim_skipped(deadline)
        finally:
            if before is not None:
                setter(before)
        self.map.done = self.count
        self.map.write(force=True)
        log("areas_done", seconds=round(time.time() - t0, 1), unreadable=self.status.count(PROTECTED),
            skipped=self.status.count(SKIPPED), retries_lowered=before is not None)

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
        except DriveHung:
            raise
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
            except DriveHung:
                raise
            except ScsiError as e:
                self._err(e)
        if s.reads and s.solve(self.mode or 1):
            return True
        return False

    def recover(self):
        try:
            return self._recover()
        except DriveHung as e:
            self.hung = str(e)
            self.notes.append(f"{e}. Re-reading stopped; everything read so far is saved. Unplug the drive and "
                              "plug it back in before the next disc (use 'Read damaged parts again' later)")
            log("drive_hung", error=str(e))
            return self._end_recover(set(), drive_ok=False)

    def _recover(self):
        t0 = time.time()
        dead = set()          # LBAs of zones given up: only sampled from now on
        idle_rounds = 0
        for rnd, (speed, tries) in enumerate(self.plan, 1):
            has = {l for l, s in self.sec.items() if s.reads}
            zones = bad_zones(self.status, self.start)
            zone_of = {}
            for z, (a, b) in enumerate(zones):
                for l in range(a, b):
                    zone_of[l] = z
            order = retry_order(self.status, self.start, has)
            # a given-up zone gets one sample per DEAD_SAMPLE sectors (does a slower speed bring it back?)
            todo = [l for l in order if l not in dead or (l - zones[zone_of[l]][0]) % DEAD_SAMPLE == DEAD_SAMPLE // 2]
            if not todo:
                break
            lbl = f"{speed}x" if speed else "max speed"
            self.d.set_speed(speed)
            self.map.speed_label = lbl
            self.map.phase = f"Re-reading {len(todo)} sector(s): round {rnd} of {len(self.plan)} at {lbl}"
            self.map.deadline = t0 + self.budget if self.budget else None
            log("round", round=rnd, speed=lbl, tries=tries, sectors=len(todo), sampled_dead=len(dead))
            fixed = 0
            fails = [0] * len(zones)        # failures in a row per zone
            got = [0] * len(zones)          # recovered per zone this round
            gave_up = set()
            for j, lba in enumerate(todo):
                if finish_requested():
                    self.notes.append(f"finished early at your request: {len(todo) - j} sector(s) not retried")
                    log("finish_now", left=len(todo) - j)
                    return self._end_recover(dead)
                if self.budget and time.time() - t0 > self.budget:
                    self.notes.append(f"re-read time limit ({self.budget // 60} min) reached")
                    log("budget_reached")
                    return self._end_recover(dead)
                z = zone_of[lba]
                if z in gave_up:
                    continue
                for a in range(tries):
                    if self._try(lba, a, lbl):
                        s = self.sec[lba]
                        self.status[lba - self.start] = RECOVERED
                        self.map.bad.discard(lba)
                        self.map.rec.add(lba)
                        self._write(lba, s.best)
                        fixed += 1
                        got[z] += 1
                        fails[z] = 0
                        if lba in dead:              # a sample came back: the zone is worth a full try again
                            dead.difference_update(range(*zones[z]))
                        log("recovered", lba=lba, how=s.how, reads=len(s.reads), round=rnd, speed=lbl)
                        break
                else:
                    s = self.sec[lba]
                    if s.best:
                        self._write(lba, s.best)
                    fails[z] += 1
                    if not got[z] and fails[z] >= (DEAD_SAMPLES_TRIED if lba in dead else ZONE_GIVEUP):
                        gave_up.add(z)              # no more of this zone in this round
                        if lba not in dead:
                            a_, b_ = zones[z]
                            dead.update(range(a_, b_))
                            log("zone_given_up", first=a_, end=b_, round=rnd)
                self.map.write()
                self.say(f"Re-reading damaged sectors, round {rnd} of {len(self.plan)} at {lbl}: "
                         f"{j + 1} of {len(todo)}, {fixed} repaired this round")
            log("round_done", round=rnd, fixed=fixed, left=len(todo) - fixed, gave_up=len(gave_up))
            idle_rounds = idle_rounds + 1 if not fixed else 0
            # two empty rounds end the repair only when many sectors are left: a handful costs seconds per round,
            # and the slow speeds still to come are the ones most likely to bring a marginal sector back
            if idle_rounds >= 2 and rnd < len(self.plan) and len(todo) - fixed > FEW_LEFT:
                self.notes.append(f"repair rounds stopped after round {rnd}: the last two rounds brought nothing back")
                log("rounds_stopped_no_yield", round=rnd)
                break
        self._end_recover(dead)

    def _end_recover(self, dead, drive_ok=True):
        left = sum(1 for l in dead if self.status[l - self.start] == BAD)
        if left:
            self.notes.append(f"gave up on {left} sector(s) in damaged zones where nothing came back "
                              f"(tried from both edges, then sampled); another drive may read them")
        if drive_ok:
            try:
                self.d.set_speed(None)
            except DriveHung as e:
                self.notes.append(f"{e}. Unplug the drive and plug it back in before the next disc")
                log("drive_hung", error=str(e))
            except ScsiError:
                pass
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


def _restore_retries(d):
    """A read that was stopped inside a protection area (crash, unplugged power) can leave the drive on few
    retries until it is power-cycled: put the drive's default back before reading anything."""
    try:
        rr = d.read_retries() if hasattr(d, "read_retries") else None
        if rr and rr[2] and rr[0] != rr[1]:
            d.set_read_retries(rr[1])
            log("retries_restored", was=rr[0], default=rr[1])
    except Exception:                    # noqa: BLE001  best effort: never stops a read
        pass


def image(drive, ddir, base, progress=None, find_games=None, plan="deep", audio_passes=2, budget_min=90):
    """Image the disc in drive into ddir. find_games(sizes) -> [(name, roms)] redump.org candidates.
    Returns a result dict (also saved by the caller)."""
    say = progress or (lambda m: None)
    t_start = time.time()
    res = {"engine": "deep read 1.0", "plan": plan, "files": [], "tracks": [], "bad_sectors": 0, "mismatch": [],
           "recovered": [], "unrecovered": [], "notes": []}
    with Drive(drive) as d:
        _restore_retries(d)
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
            raise LayoutNotSupported("deep read handles discs with one data track first (plain data or mixed mode); "
                                     "this disc starts with music or has several data tracks")
        # pauses before music tracks 3, 4, ... (INDEX 00) from the Q subchannel, so files are cut where
        # redump.org cuts them; track 2 (first music after the data track) always owns a 2-second pre-gap
        import subq
        gaps, q_answered = {}, None
        if len(tr) > 2 and getattr(d, "read_q", None):
            gaps, q_answered = subq.measure_gaps(d.read_q, [{**t, "new_session": False} for t in tr], say)
        pg = [0] * len(tr)
        for i in range(1, len(tr)):
            pg[i] = 150 if i == 1 else max(0, min(gaps.get(tr[i]["n"], 0), tr[i]["lba"] - tr[i - 1]["lba"] - 1))
        res["gaps"] = {str(k): v for k, v in gaps.items()}
        if any(pg[2:]):
            res["notes"].append("pauses before music tracks measured from the subchannel (each belongs to its "
                                "track's file, as redump.org stores them): " +
                                ", ".join(f"track {tr[i]['n']:02d} {pg[i] / 75:.2f} s" for i in range(2, len(tr)) if pg[i]))
        elif q_answered is False:
            res["notes"].append("the drive gave no subchannel Q, so pauses between music tracks were not measured")
        pre = [t["n"] for t in tr if not t["data"] and t.get("ctrl", 0) & 1]
        if pre:
            res["preemphasis_tracks"] = pre
            res["notes"].append("pre-emphasis flag set on music track(s) " + ", ".join(f"{n:02d}" for n in pre) +
                                " (FLAGS PRE in the CUE)")
        starts = [0] + [t["lba"] - pg[i] for i, t in enumerate(tr) if i > 0] + [leadout]
        sizes = [(starts[i + 1] - starts[i]) * RAW for i in range(len(tr))]
        names = [f"{base} (Track {t['n']:02d}).bin" for t in tr]
        cands = find_games(sizes) if find_games else []
        res["redump_candidates"] = [c[0] for c in cands]
        game = cands[0] if cands else None
        if cands:
            log("redump_candidates", names=[c[0] for c in cands])

        # ---------------------------------------------------------------- data track
        data_count = starts[1] if len(tr) > 1 else leadout
        prot = None
        try:
            say("Looking for copy protection")
            prot = detect_protection(d, data_count)
        except Exception as e:      # an unreadable file system is not a reason to stop: read everything
            log("protection_check_failed", error=repr(e))
            if isinstance(e, ProtectionCheckSkipped):
                res["notes"].append(f"copy-protection check skipped: {e}")
        if prot:
            log("protection", **prot)
            res["notes"].append(f"copy protection found: {prot['name']} ({', '.join(prot['markers'][:6])})")
        areas = prot["areas"] if prot else []
        bin1 = os.path.join(ddir, names[0])
        with open(bin1, "x+b") as out:
            r = DataReader(d, 0, data_count, out, say, PLANS.get(plan, PLANS["deep"]), leadout,
                           budget_s=budget_min * 60 if budget_min else None, areas=areas)
            r.first_pass()
            if r.damaged:
                if finish_requested():
                    res["notes"].append("finished early at your request: damaged spots only read up to the first failure from each side")
                tt = time.time()
                share = max((r.budget or 90 * 60) / TRIM_SHARE, TRIM_MIN)
                r.trim_damage(tt + share)
                if r.budget:
                    r.budget = max(60, int(r.budget - (time.time() - tt)))
                res["notes"].append(f"{len(r.damaged)} damaged spot(s) skipped in the first pass and read from both sides afterwards")
            fs_end = _fs_sectors(out, r.mode, data_count)
            cut, runout = 0, []
            if len(tr) > 1:
                # mixed mode: unreadable last sectors after the file system are the start of the music's pause
                # (redump.org's Half-Life (USA): data track 134,667 sectors, the TOC-based cut 134,669)
                cut = len(r.end_sectors(fs_end))
                if cut:
                    r.cut_end(cut)
                    data_count -= cut
                    res["notes"].append(f"the last {cut} sector(s) before the music are not data (they do not read as "
                                        f"data and come after the file system): they belong to track 02's pause, "
                                        f"which is {150 + cut} sectors, and are saved as music")
            else:
                runout = r.mark_runout(fs_end)
            res["runout"] = runout
            if areas:
                ta = time.time()
                r.read_areas(AREA_BUDGET.get(plan, AREA_BUDGET["deep"]))
                st_ = r.status
                inside = [x for a_, b_ in r.areas for x in range(a_, b_)]
                prot.update(unreadable=sum(1 for x in inside if st_[x] == PROTECTED),
                            not_read=sum(1 for x in inside if st_[x] == SKIPPED),
                            read=sum(1 for x in inside if st_[x] in (GOOD, RECOVERED)),
                            sectors=len(inside), seconds=round(time.time() - ta, 1),
                            complete=not any("copy protection area" in n and "time limit" in n for n in r.notes))
            if r.map.bad:
                say(f"{len(r.map.bad)} sector(s) not proven after the first read; starting repair rounds")
                r.recover()
                if getattr(r, "hung", None):
                    say("The drive stopped answering: second tries stopped, saving what was read. Unplug the drive "
                        "and plug it back in before the next disc")
            out.flush()
            if cut:
                out.truncate(data_count * RAW)
        if cut:
            starts[1] -= cut
            pg[1] += cut
            sizes = [(starts[i + 1] - starts[i]) * RAW for i in range(len(tr))]
            cands = find_games(sizes) if find_games else []
            res["redump_candidates"] = [c[0] for c in cands]
            game = cands[0] if cands else None
        st = r.status
        rec = [r.start + i for i, s in enumerate(st) if s == RECOVERED]
        bad = [r.start + i for i, s in enumerate(st) if s == BAD]
        res["data_mode"] = r.mode
        res["recovered"] = [{"lba": l, "how": r.sec[l].how, "reads": len(r.sec[l].reads)} for l in rec][:5000]
        res["unrecovered"] = [{"lba": l, "reads": len(r.sec[l].reads) if l in r.sec else 0,
                               "doubtful_bytes": r.sec[l].doubtful_bytes() if l in r.sec else 2048} for l in bad][:5000]
        res["unrecovered_runs"] = lba_runs(bad)   # the full list; "unrecovered" is cut at 5,000 for size
        try:
            mp = os.path.join(ddir, base + ".mapfile")
            with open(mp, "w", encoding="ascii", newline="\n") as fm:
                fm.write(mapfile_text(st, r.start))
            res["mapfile"] = mp
        except OSError:
            pass
        res["nonstandard_ecc"] = r.nonstandard[:200]
        res["scsi_errors"] = r.scsi_errors
        res["c2_sectors_first_pass"] = r.c2_sectors
        res["notes"] += r.notes
        res["tracks"].append({"n": 1, "kind": "data", "sectors": data_count, "proven": data_count - len(bad) - len(runout),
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
                fl = subq.cue_flags(t.get("ctrl", 0)) if not t["data"] else []
                if fl:
                    fo.write(f"    FLAGS {' '.join(fl)}\n")
                if pg[k]:
                    g = pg[k]
                    fo.write(f"    INDEX 00 00:00:00\n    INDEX 01 {g // 4500:02d}:{g // 75 % 60:02d}:{g % 75:02d}\n")
                else:
                    fo.write("    INDEX 01 00:00:00\n")
        res["files"] = [cue] + [os.path.join(ddir, n) for n in names] + [iso]
        try:
            d.set_speed(None)
        except Exception:
            pass

    # redump: compare every track with every same-layout entry
    shas = []
    runout = res.get("runout") or []
    prefixes = {}
    for k, n in enumerate(names):
        marks = [data_count - i for i in range(1, END_SECTORS + 1) if runout and data_count - i <= runout[0]] if k == 0 else []
        h, pre = _sha1_marks(os.path.join(ddir, n), marks)
        shas.append(h)
        prefixes.update(pre if k == 0 else {})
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
    if prefixes and len(names) == 1 and not res.get("redump_exact") and find_games:
        # a dump that leaves the unreadable run-out out: the first L sectors must equal redump.org's track
        for L, hx in sorted(prefixes.items(), reverse=True):
            hit = next((g for g, roms in find_games([L * RAW]) if roms[0][3] == hx), None)
            if hit:
                res.update(redump_game=hit, redump_tracks=[True], redump_exact=True, redump_trim=data_count - L)
                res["notes"].append(f"the first {L:,} sectors are identical to redump.org's dump of {hit}, which leaves "
                                    f"out the last {data_count - L} sector(s) of the track as well")
                break
    res["seconds"] = round(time.time() - t_start, 1)
    data_ok = not bad
    if prot:
        res["protection"] = prot
    prot_left = bool(prot and (prot.get("unreadable") or prot.get("not_read")))
    audio_ok = all(t["passes_agree"] and not t["bad_count"] and not t.get("c2_left") for t in res["tracks"] if t["kind"] == "audio") or audio_proven
    clean = data_ok and audio_ok and not res["mismatch"] and not prot_left
    res["verified"] = bool(res.get("redump_exact")) or (clean and not runout)
    res["files_verified"] = bool(runout) and clean     # every file proven; only the run-out sectors unread
    return res


def _sha1_marks(path, marks):
    """SHA-1 of a file and of its first m sectors for every m in marks: (hex, {m: hex})."""
    h, pre, pos = hashlib.sha1(), {}, 0
    with open(path, "rb") as fi:
        for m in sorted(set(marks)):
            left = (m - pos) * RAW
            while left > 0:
                b = fi.read(min(left, 8 << 20))
                if not b:
                    break
                h.update(b)
                left -= len(b)
            pos = m
            pre[m] = h.hexdigest()
        for b in iter(lambda: fi.read(8 << 20), b""):
            h.update(b)
    return h.hexdigest(), pre


class LayoutNotSupported(RuntimeError):
    """The disc's track layout is one deep read does not handle; standard reads do."""


class NotTheSameDisc(Exception):
    """The disc in the drive is not the one the saved image came from."""


def refine(drive, ddir, base, res, progress=None, find_games=None, plan="deep", budget_min=30):
    """Try the never-proven data sectors of a saved deep read again: after cleaning the disc, or with another
    drive. Only those sectors are read; each one that now proves itself is written into the image and its ISO.
    Returns (updated result, recovered sectors). The disc must have the same table of contents and size."""
    say = progress or (lambda m: None)
    t_start = time.time()
    bin1 = os.path.join(ddir, f"{base} (Track 01).bin")
    iso = os.path.join(ddir, base + ".iso")
    todo = sorted(set(unproven_lbas(res, bin1)))
    if not todo:
        return res, []
    t1 = res["tracks"][0]
    count = t1["sectors"]
    with Drive(drive) as d:
        _restore_retries(d)
        toc, cap = d.toc(), d.capacity()
        same = cap == res.get("capacity") and [(t["n"], t["lba"]) for t in toc] == \
            [(t["n"], t["lba"]) for t in res.get("toc", [])]
        if not same:
            raise NotTheSameDisc("this is not the disc the saved image came from (its size or track list differs)")
        if not d.caps().get("c2_pointers", True):
            d.use_c2, d.c2_checked = False, True
        leadout = next(t for t in toc if t["n"] == 0xAA)["lba"]
        with open(bin1, "r+b") as out:
            r = DataReader(d, 0, count, out, say, PLANS.get(plan, PLANS["deep"]), leadout,
                           budget_s=budget_min * 60 if budget_min else None)
            r.mode = res.get("data_mode") or 1
            for i in range(count):
                r.status[i] = GOOD
            for lba in todo:
                if 0 <= lba < count:
                    r.status[lba] = BAD
                    r.map.bad.add(lba)
            say(f"Trying {len(todo)} damaged sector(s) again")
            log("refine", sectors=len(todo), plan=plan)
            r.sweep_turns(todo, time.time() + (budget_min * 60 if budget_min else 3600) / 2)
            r.recover()
            if getattr(r, "hung", None):
                say("The drive stopped answering: second tries stopped, saving what was read. Unplug the drive "
                    "and plug it back in before the next disc")
            out.flush()
        got = [l for l in todo if 0 <= l < count and r.status[l] in (GOOD, RECOVERED)]
        still = [l for l in todo if l not in set(got)]
        user_off = 24 if r.mode == 2 else 16
        iso_n = res.get("iso_sectors", count)
        if got and os.path.exists(iso):
            with open(bin1, "rb") as fi, open(iso, "r+b") as fo:
                for l in got:
                    if l < iso_n:
                        fi.seek(l * RAW)
                        fo.seek(l * 2048)
                        fo.write(fi.read(RAW)[user_off:user_off + 2048])
    # the result, as a fresh read would have written it
    gs = set(got)
    res = dict(res)
    res["recovered"] = (res.get("recovered", []) + [
        {"lba": l, "how": (r.sec[l].how if l in r.sec else "clean read") + " (tried again later)",
         "reads": len(r.sec[l].reads) if l in r.sec else 1} for l in got])[:5000]
    res["unrecovered"] = [u for u in res.get("unrecovered", []) if u["lba"] not in gs][:5000]
    res["unrecovered_runs"] = lba_runs(still)
    t1 = dict(t1, recovered=t1.get("recovered", 0) + len(got), bad_count=len(still),
              proven=count - len(still) - len(res.get("runout") or []), bad_lbas=still[:500])
    res["tracks"] = [t1] + res["tracks"][1:]
    res["bad_sectors"] = max(0, res.get("bad_sectors", 0) - len(got))
    res["notes"] = res.get("notes", []) + [
        f"damaged sectors tried again on {datetime.datetime.now():%Y-%m-%d %H:%M}: {len(got)} of {len(todo)} came back"]
    res["seconds"] = round(res.get("seconds", 0) + time.time() - t_start, 1)
    res = reassess(ddir, base, res, find_games)      # redump again: the data track changed
    log("refine_done", recovered=len(got), left=len(still))
    return res, got


def area_todo(res, image):
    """Sectors of a saved disc's copy-protection area(s) still to read: the ones stored as the 0x55 stand-in
    (a time limit left them unread, or this drive could not read them), plus area sectors whose parity bytes
    an older version rebuilt instead of keeping them as read."""
    prot = res.get("protection") or {}
    areas = [(int(a), int(b)) for a, b in prot.get("areas") or []]
    if not areas or not os.path.exists(image):
        return []
    mode = res.get("data_mode") or 1
    count = os.path.getsize(image) // RAW
    rebuilt = {x["lba"] for x in res.get("recovered") or [] if "parity bytes rebuilt" in str(x.get("how", ""))}
    done = area_complete(res)          # then every stand-in left is a sector this drive could not read
    out = []
    with open(image, "rb") as f:
        for a, b in areas:
            f.seek(a * RAW)
            for x in range(a, min(b, count)):
                s = f.read(RAW)
                if x in rebuilt or (not done and s == _protection_fill(x, s[15] if s[15] in (1, 2) else mode)):
                    out.append(x)
    return out


def area_complete(res):
    """True when the copy-protection area of a saved read was read to the end (no time limit cut it short).
    Reads saved before 0.27.2 have no 'complete' flag: their notes say when the limit was reached."""
    prot = res.get("protection") or {}
    if "complete" in prot:
        return bool(prot["complete"])
    return not any("copy protection area" in n and "time limit" in n for n in res.get("notes") or [])


def finish_area(drive, ddir, base, res, progress=None, find_games=None, budget_min=180):
    """Read the rest of a saved disc's copy-protection area(s) (area_todo): every sector the drive can read is
    written into the image and its ISO; the ones it can't stay stored the redump way. The disc must be the
    one the image came from. Returns (updated result, sectors now read)."""
    say = progress or (lambda m: None)
    t_start = time.time()
    bin1 = os.path.join(ddir, f"{base} (Track 01).bin")
    iso = os.path.join(ddir, base + ".iso")
    todo = area_todo(res, bin1)
    if not todo:
        return res, []
    prot = dict(res.get("protection") or {})
    areas = [(int(a), int(b)) for a, b in prot.get("areas") or []]
    t1 = res["tracks"][0]
    count = t1["sectors"]
    with Drive(drive) as d:
        _restore_retries(d)
        toc, cap = d.toc(), d.capacity()
        same = cap == res.get("capacity") and [(t["n"], t["lba"]) for t in toc] == \
            [(t["n"], t["lba"]) for t in res.get("toc", [])]
        if not same:
            raise NotTheSameDisc("this is not the disc the saved image came from (its size or track list differs)")
        if not d.caps().get("c2_pointers", True):
            d.use_c2, d.c2_checked = False, True
        leadout = next(t for t in toc if t["n"] == 0xAA)["lba"]
        with open(bin1, "r+b") as out:
            r = DataReader(d, 0, count, out, say, PLANS["deep"], leadout, areas=areas)
            r.mode = res.get("data_mode") or 1
            for i in range(count):
                r.status[i] = GOOD
            for x in todo:
                r.status[x] = TODO
            say(f"Finishing the copy protection area: {len(todo):,} sector(s) to read")
            log("finish_area", sectors=len(todo), budget_min=budget_min)
            r.read_areas(budget_min * 60 if budget_min else 24 * 3600)
            out.flush()
        st = r.status
        got = [x for x in todo if st[x] in (GOOD, RECOVERED)]
        user_off = 24 if r.mode == 2 else 16
        iso_n = res.get("iso_sectors", count)
        if got and os.path.exists(iso):
            with open(bin1, "rb") as fi, open(iso, "r+b") as fo:
                for x in got:
                    if x < iso_n:
                        fi.seek(x * RAW)
                        fo.seek(x * 2048)
                        fo.write(fi.read(RAW)[user_off:user_off + 2048])
    inside = [x for a, b in r.areas for x in range(a, b)]
    complete = not any("copy protection area" in n and "time limit" in n for n in r.notes)
    prot.update(unreadable=sum(1 for x in inside if st[x] == PROTECTED),
                not_read=sum(1 for x in inside if st[x] == SKIPPED),
                read=sum(1 for x in inside if st[x] in (GOOD, RECOVERED)),
                sectors=len(inside), seconds=round(prot.get("seconds", 0) + time.time() - t_start, 1),
                complete=complete)
    res = dict(res, protection=prot)
    gs = set(got)
    res["recovered"] = [x for x in res.get("recovered", []) if not (x["lba"] in gs and "parity bytes rebuilt" in
                                                                   str(x.get("how", "")))]
    res["nonstandard_ecc"] = sorted(set(res.get("nonstandard_ecc") or []) | set(getattr(r, "nonstandard", []) or []))
    when = f"{datetime.datetime.now():%Y-%m-%d %H:%M}"
    res["notes"] = [n for n in res.get("notes", []) if not ("copy protection area" in n and "time limit" in n)] + \
        r.notes + [f"copy protection area finished on {when}: {len(got):,} more sector(s) read, "
                   f"{prot['unreadable'] + prot['not_read']:,} this drive can't read"
                   if complete else f"copy protection area continued on {when}: {len(got):,} more sector(s) read"]
    res["seconds"] = round(res.get("seconds", 0) + time.time() - t_start, 1)
    res = reassess(ddir, base, res, find_games)      # redump again: the data track changed
    log("finish_area_done", read=len(got), complete=complete)
    return res, got


def reassess(ddir, base, res, find_games=None, find_first=None):
    """A saved deep read looked at again with today's rules: unreadable sectors at the very end of the data
    track that come after the file system are not damage (run-out, or the start of the music's pause), and
    redump.org is checked again, also at the size its dump has when it leaves those sectors out.
    find_games(sizes) and find_first(first_track_size, tracks) -> [(name, roms)]. Returns the updated result."""
    res = dict(res)
    tr = [t for t in res.get("toc", []) if t["n"] != 0xAA]
    names = [f"{base} (Track {t['n']:02d}).bin" for t in tr] or [f"{base} (Track 01).bin"]
    paths = [os.path.join(ddir, n) for n in names]
    if not res.get("tracks") or not all(os.path.exists(p) for p in paths):
        return res
    t1 = dict(res["tracks"][0])
    count = t1["sectors"]
    todo = sorted(set(unproven_lbas(res, paths[0])))
    fs_end = res.get("iso_sectors") or count
    have = set(todo)
    end = []
    for l in range(count - 1, count - 1 - END_SECTORS, -1):
        if l not in have or l < fs_end:
            break
        end.append(l)
    end.sort()
    runout = sorted(set(res.get("runout") or []) | set(end))
    if end:
        still = [l for l in todo if l not in set(end)]
        res["unrecovered"] = [u for u in res.get("unrecovered", []) if u["lba"] not in set(end)]
        res["unrecovered_runs"] = lba_runs(still)
        t1.update(bad_count=len(still), proven=count - len(still) - len(runout), bad_lbas=still[:500])
        res["bad_sectors"] = max(0, res.get("bad_sectors", 0) - len(end))
        res["notes"] = res.get("notes", []) + [
            f"the last {len(end)} unreadable sector(s) of the data track come after the end of the file system and hold "
            "no file" + (" (the start of the music's pause)" if len(tr) > 1 else " (the run-out a CD writer leaves, or "
                         "the end of the disc a drive cannot read)") + ": not damage"]
    res["runout"] = runout
    res["tracks"] = [t1] + res["tracks"][1:]
    marks = [count - i for i in range(1, END_SECTORS + 1) if runout and count - i <= runout[0]]
    shas, prefixes = [], {}
    for k, p in enumerate(paths):
        h, pre = _sha1_marks(p, marks if k == 0 else [])
        shas.append(h)
        if k == 0:
            prefixes = pre
    res["track_sha1"] = shas
    best = None
    for name, roms in (find_games([os.path.getsize(p) for p in paths]) if find_games else []):
        per = [shas[k] == roms[k][3] for k in range(len(shas))]
        if best is None or sum(per) > sum(best[1]):
            best = (name, per)
    if best and any(best[1]):            # a same-size entry with no matching track says nothing about this disc
        res["redump_game"], res["redump_tracks"], res["redump_exact"] = best[0], best[1], all(best[1])
    if prefixes and not res.get("redump_exact"):
        for L, hx in sorted(prefixes.items(), reverse=True):
            if len(paths) == 1 and find_games:
                hit = next((g for g, roms in find_games([L * RAW]) if roms[0][3] == hx), None)
                if hit:
                    res.update(redump_game=hit, redump_tracks=[True], redump_exact=True, redump_trim=count - L)
                    res["notes"].append(f"the first {L:,} sectors are identical to redump.org's dump of {hit}, which "
                                        f"leaves out the last {count - L} sector(s) of the track as well")
                    break
            elif len(paths) > 1 and find_first:
                hits = sorted((g for g, roms in find_first(L * RAW, len(paths)) if roms[0][3] == hx),
                              key=lambda g: ("(USA" not in g, g))
                hit = hits[0] if hits else None
                if hit:
                    res["redump_data"] = hit
                    res["notes"].append(f"the data track is identical to track 01 of redump.org's {hit} ({L:,} sectors; "
                                        f"the {count - L} after it belong to the music's pause)")
                    break
    still_bad = t1.get("bad_count", 0)
    prot = res.get("protection") or {}
    prot_left = bool(prot and (prot.get("unreadable") or prot.get("not_read")))
    audio_ok = all(t["passes_agree"] and not t["bad_count"] and not t.get("c2_left")
                   for t in res["tracks"] if t.get("kind") == "audio") or all(
        t.get("proven_by_redump") for t in res["tracks"] if t.get("kind") == "audio")
    clean = not still_bad and audio_ok and not res.get("mismatch") and not prot_left
    res["verified"] = bool(res.get("redump_exact")) or (clean and not runout)
    res["files_verified"] = bool(runout) and clean
    return res
