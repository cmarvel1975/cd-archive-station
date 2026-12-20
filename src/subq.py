"""The Q subchannel: where each music track's pre-gap (INDEX 00) really starts.

Every CD sector carries 96 bytes of subchannel next to its 2352 bytes. The Q channel says, for that sector:
the track number, the index (00 = the pause before a track, its "pre-gap"; 01 = the track itself), the time
within the track and on the disc, and the track's flags (pre-emphasis, digital copy permitted). The table of
contents only says where each track's INDEX 01 begins, so the pause before a song is invisible without Q.

Why it matters: redump.org cuts a track's file at INDEX 00, so a 2-second pause before track 3 belongs to
track 3's .bin. An imager that cuts at INDEX 01 puts that pause at the end of track 2 instead: every byte is
there, but per-track SHA-1s, sizes and the CUE differ from the reference, and the disc looks "not in redump".

How: READ CD (0xBE) with sub-channel selection 010b returns 16 bytes of formatted Q after each sector. Most
drives since the late 1990s answer it, plain DVD writers included. The pre-gap start is found with a binary
search on "which track does this sector belong to", then pinned to the exact sector with the absolute
address each Q carries (so a drive that returns Q a sector or two early or late does not matter).
Nothing here is copied from GPL rippers; it follows the MMC specification (READ CD, Q sub-channel formats).
"""

MAX_GAP = 2250            # 30 s: longer "pauses" are part of the previous track in practice


def bcd(b):
    hi, lo = b >> 4, b & 15
    return None if hi > 9 or lo > 9 else hi * 10 + lo


def crc16(data):
    """CRC-16/CCITT (polynomial 0x1021, init 0), as stored inverted in the Q subchannel."""
    c = 0
    for b in data:
        c ^= b << 8
        for _ in range(8):
            c = ((c << 1) ^ 0x1021) if c & 0x8000 else c << 1
            c &= 0xFFFF
    return c


def parse_q(q):
    """16 bytes of formatted Q -> {"ctrl", "track", "index", "abs_lba"} for a position (ADR 1) Q, else None.
    A Q whose CRC is present and wrong is refused; drives that leave the CRC bytes zero are trusted."""
    if not q or len(q) < 10:
        return None
    if len(q) >= 12 and (q[10] or q[11]):
        if (crc16(q[:10]) ^ 0xFFFF) != (q[10] << 8 | q[11]):
            return None
    adr, ctrl = q[0] & 15, q[0] >> 4
    if adr != 1:
        return None                              # ADR 2 / 3: catalog number or ISRC, not a position
    track, index = bcd(q[1]), bcd(q[2])
    am, asec, af = bcd(q[7]), bcd(q[8]), bcd(q[9])
    if None in (track, index, am, asec, af) or asec > 59 or af > 74:
        return None
    return {"ctrl": ctrl, "track": track, "index": index, "abs_lba": (am * 60 + asec) * 75 + af - 150}


class _Reader:
    """read(lba, count) -> [parsed Q or None]; remembers whether the drive answers at all."""

    def __init__(self, read_q):
        self.read_q = read_q
        self.answered = False

    def __call__(self, lba, count):
        try:
            raw = self.read_q(max(lba, 0), count)
        except Exception:                        # noqa: BLE001  a refused or failed read: no Q for these sectors
            return [None] * count
        out = [parse_q(q) for q in raw]
        if any(out):
            self.answered = True
        return out


def _belongs(reader, x, n):
    """True if the sector at x (by the drive's requested address) belongs to track n, None if Q is unreadable."""
    qs = [q for q in reader(x, 3) if q]
    if not qs:
        return None
    return sum(q["track"] == n for q in qs) * 2 > len(qs)


def find_pregap(read_q, n, index1, earliest, max_gap=MAX_GAP):
    """How many sectors of pause (INDEX 00 of track n) come right before INDEX 01 at sector index1.
    earliest: the first sector that may belong to it (the previous track's INDEX 01 + 1).
    Returns an int, or None when the drive gives no usable Q here."""
    reader = _Reader(read_q)
    before = [q for q in reader(index1 - 4, 4) if q]
    if not before:
        before = [q for q in reader(index1 - 12, 8) if q]
        if not before:
            return None
    if not any(q["track"] == n and q["index"] == 0 for q in before):
        return 0
    lo = max(earliest, index1 - max_gap)          # lo: belongs to the previous track (or the limit)
    hi = index1 - 1                               # hi: belongs to track n
    first = _belongs(reader, lo, n)
    if first:
        hi = lo
    else:
        while hi - lo > 1:
            mid = (lo + hi) // 2
            b = _belongs(reader, mid, n)
            if b is None:                         # unreadable Q in the middle: try the neighbours
                b = _belongs(reader, mid + 2, n)
                if b is None:
                    return None
            if b:
                hi = mid
            else:
                lo = mid
    # pin it with the absolute address the Q itself carries
    around = [q for q in reader(hi - 6, 12) if q]
    starts = [q["abs_lba"] for q in around if q["track"] == n and q["index"] == 0]
    start = min(starts) if starts else hi
    start = max(start, earliest)
    return max(0, min(index1 - start, max_gap))


def measure_gaps(read_q, lay_toc, progress=None):
    """{track number: pre-gap sectors} for every music track that follows another music track in the same
    session. lay_toc: [{n, lba, data, new_session}] in disc order. Returns (gaps, answered) where answered is
    False when the drive gave no usable Q at all (gaps then stay unknown, not 0)."""
    gaps, answered = {}, False
    for i in range(1, len(lay_toc)):
        t, prev = lay_toc[i], lay_toc[i - 1]
        if t["data"] or prev["data"] or t.get("new_session"):
            continue
        if progress:
            progress(f"Finding the pause before music track {t['n']:02d} (subchannel)")
        g = find_pregap(read_q, t["n"], t["lba"], prev["lba"] + 1)
        if g is None:
            continue
        answered = True
        gaps[t["n"]] = g
    return gaps, answered


def cue_flags(ctrl):
    """CUE FLAGS for a music track's control bits: DCP (digital copy permitted), PRE (pre-emphasis), 4CH."""
    f = []
    if ctrl & 0x2:
        f.append("DCP")
    if ctrl & 0x8:
        f.append("4CH")
    if ctrl & 0x1:
        f.append("PRE")
    return f
