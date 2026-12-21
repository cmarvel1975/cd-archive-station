"""A simulated CD drive for read-engine tests: a tiny ISO 9660 disc, sectors that cost drive time,
and a copy-protection area whose sectors fail the way SafeDisc 2 fails on a drive that cannot skip them
(runs of unreadable sectors that repeat, each failed read costing ~10 s of drive retries)."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import rawgen  # noqa: E402
from scsi import ScsiError  # noqa: E402


def _both(n, size):
    return n.to_bytes(size, "little") + n.to_bytes(size, "big")


def dir_record(name, lba, size, is_dir=False):
    nb = name if isinstance(name, bytes) else name.encode("ascii")
    ln = 33 + len(nb)
    ln += ln % 2
    r = bytearray(ln)
    r[0] = ln
    r[2:10] = _both(lba, 4)
    r[10:18] = _both(size, 4)
    r[25] = 2 if is_dir else 0
    r[28:32] = _both(1, 2)
    r[32] = len(nb)
    r[33:33 + len(nb)] = nb
    return bytes(r)


def build_iso(count, files, content=None, vol=None):
    """files: [(name, lba, sectors)] in the root folder; content: {name: bytes} for chosen files.
    vol: the size the file system says it has (default: the whole track).
    Returns {lba: 2048 bytes} (missing = zeros)."""
    content = content or {}
    sec = {}
    root_lba = 20
    root = dir_record(b"\x00", root_lba, 2048, True) + dir_record(b"\x01", root_lba, 2048, True)
    for name, lba, n in files:
        root += dir_record(name + ";1", lba, n * 2048)
        if name in content:
            blob = content[name].ljust(n * 2048, b"\0")
            for k in range(n):
                sec[lba + k] = blob[k * 2048:(k + 1) * 2048]
            continue
        for k in range(n):
            sec[lba + k] = ((name.encode() + lba.to_bytes(4, "little") + k.to_bytes(4, "little")) * 200)[:2048]
    p = bytearray(2048)
    p[0] = 1
    p[1:6] = b"CD001"
    p[6] = 1
    p[40:72] = b"FAKE_DISC".ljust(32)
    p[80:88] = _both(vol or count, 4)
    p[128:132] = _both(2048, 2)
    p[156:190] = dir_record(b"\x00", root_lba, 2048, True)
    sec[16] = bytes(p)
    t = bytearray(2048)
    t[0] = 255
    t[1:6] = b"CD001"
    sec[17] = bytes(t)
    sec[root_lba] = root.ljust(2048, b"\0")
    return sec


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def time(self):
        return self.now

    def sleep(self, s):
        self.now += s


class FakeDrive:
    """Drive-shaped object (the parts of scsi.Drive the read engine uses)."""
    GOOD_COST = 0.002     # s per readable sector
    BAD_COST = 10.0       # s per unreadable sector (the drive's own retries)
    TIMEOUT = 60.0        # SPTD timeout of a READ CD

    def __init__(self, count, files, bad=(), clock=None, content=None, weak=None, vol=None):
        self.count = count
        self.user = build_iso(count, files, content, vol)
        self.bad = set(bad)
        self.weak = dict(weak or {})   # lba -> how many more reads fail before it reads (a weak, not dead, spot)
        self.clock = clock or Clock()
        self.use_c2, self.c2_checked = True, True
        self.reads = 0
        self.bad_reads = 0
        self.speed = None
        self.slow_only = set()          # lbas that read only at 4x or slower (a marginal burn)

    # context manager like scsi.Drive
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def inquiry(self):
        return {"vendor": "FAKE", "product": "SIM DRIVE", "firmware": "1.0"}

    def caps(self):
        return {"c2_pointers": True}

    def toc(self):
        return [{"n": 1, "data": True, "lba": 0}, {"n": 0xAA, "data": True, "lba": self.count}]

    def capacity(self):
        return self.count

    def sessions(self):
        return 1

    def ready(self):
        return True

    def set_speed(self, x=None):
        self.speed = x
        return True

    def bust_cache(self, lba, total):
        self.clock.now += self.GOOD_COST

    def _raw(self, lba):
        return rawgen.sector_ref(lba, self.user.get(lba, bytes(2048)))

    def _cost(self, lba, count):
        slow = self.speed is not None and self.speed <= 4
        bad = [x for x in range(lba, lba + count)
               if x in self.bad or self.weak.get(x, 0) > 0 or (x in self.slow_only and not slow)]
        for x in bad:
            if x in self.weak:
                self.weak[x] -= 1
        self.reads += 1
        self.bad_reads += len(bad)
        cost = len(bad) * self.BAD_COST + (count - len(bad)) * self.GOOD_COST
        if bad and count > 1:
            cost = self.TIMEOUT     # real drive: a multi-sector read holding an unreadable sector times out
        if cost >= self.TIMEOUT:
            self.clock.now += self.TIMEOUT
            raise ScsiError("Windows refused the drive command (error 121)")
        self.clock.now += cost
        if bad:
            raise ScsiError("unrecovered read error", 0x03, 0x11)

    def read_cd(self, lba, count, c2=True, audio=False):
        if lba < 0 or lba + count > self.count:
            raise ScsiError("logical block address out of range", 0x05, 0x21)
        self._cost(lba, count)
        return [(self._raw(x), bytes(294) if c2 else None) for x in range(lba, lba + count)]

    def read_user(self, lba, count, timeout=60):
        if lba < 0 or lba + count > self.count:
            raise ScsiError("logical block address out of range", 0x05, 0x21)
        self._cost(lba, count)
        return b"".join(self.user.get(x, bytes(2048)) for x in range(lba, lba + count))


def safedisc_like(area_start, area_end, first=57, period=40, run=13, longer_every=7):
    """Unreadable sectors inside [area_start, area_end): runs of `run` every `period` sectors, starting
    `first` sectors in; every `longer_every`-th run is one sector longer (real discs are not exact)."""
    bad = set()
    s, k = area_start + first, 0
    while s < area_end:
        n = run + (1 if longer_every and k % longer_every == longer_every - 1 else 0)
        bad.update(range(s, min(s + n, area_end)))
        s += period
        k += 1
    return bad
