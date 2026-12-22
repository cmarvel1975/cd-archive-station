"""Proof for music tracks that redump.org doesn't know: AccurateRip and the CUETools database (CTDB).

redump.org only lists discs someone has already dumped with a raw-reading drive. For every other disc with
music tracks (most mixed-mode game CDs, every audio CD) the app used to fall back to "read twice, the two
reads agree", and the music was saved without correcting the drive's read offset. Both are fixed here, with
the same two databases EAC, dBpoweramp, CUERipper and whipper use:

* AccurateRip (www.accuraterip.com): per track, a checksum of the offset-corrected audio from many people's
  rips (v1 and v2), with how many people got it, plus an "offset finding" checksum of frame 450 of the track.
* CTDB (db.cuetools.net): per track, a CRC32 of the audio, again with how many submissions agree.

Matching either one proves the music was read bit-exactly, without a raw-reading drive: a plain DVD writer
like the LG GT50N is enough. The frame-450 checksum also finds the read offset of this drive and pressing
when the drive isn't in AccurateRip's offset list (or redump.org doesn't know the disc).

Sample = one stereo 16-bit sample pair = 4 bytes, read as a little-endian 32-bit word. 588 samples = 1 sector.
Algorithms follow CUETools (CUETools.AccurateRip/AccurateRip.cs, CDRepair.cs) and leo-bogert/accuraterip-checksum.
"""
import array
import itertools
import operator
import os
import re
import struct
import sys
import zlib

FRAME = 588                      # samples per sector
RAW = 2352
SKIP = 5 * FRAME                 # AccurateRip leaves out the first 5 sectors of the first track and the last 5 of the last
SEARCH = 5 * FRAME - 1           # read offsets tried when looking for the offset (+-2939 samples, CUETools' range)
M32 = 0xFFFFFFFF
AR_URL = "https://www.accuraterip.com/accuraterip/{a:x}/{b:x}/{c:x}/dBAR-{n:03d}-{id1:08x}-{id2:08x}-{cddb:08x}.bin"
CTDB_URLS = ("https://db.cuetools.net/lookup2.php", "http://db.cuetools.net/lookup2.php")
CTDB_STRIDE = 10 * FRAME         # CTDB's default stride, in samples (its answers say stride="5880")


# ---------------------------------------------------------------------------------------------- disc identity
def audio_tracks(toc):
    """[(number, start_lba, end_lba)] of the music tracks: each runs from its INDEX 01 to the next track's INDEX 01
    (the gap before a track counts with the track before it, as in AccurateRip/CTDB). The last music track ends at
    the lead-out, or, on a CD-Extra/Enhanced CD (data track after the music, in a second session), 11,400 sectors
    before the data track starts (the session gap)."""
    tr = sorted((t for t in toc if t["n"] != 0xAA), key=lambda t: t["n"])
    lead = next(t["lba"] for t in toc if t["n"] == 0xAA)
    out = []
    for i, t in enumerate(tr):
        if t["data"]:
            continue
        if i + 1 < len(tr):
            nxt = tr[i + 1]
            end = nxt["lba"] - 11400 if nxt["data"] and nxt["lba"] - 11400 > t["lba"] else nxt["lba"]
        else:
            end = lead
        out.append((t["n"], t["lba"], end))
    return out


def cddb_id(toc):
    """freedb/CDDB disc id: digit sum of every track's start second, play time and track count."""
    tr = sorted((t for t in toc if t["n"] != 0xAA), key=lambda t: t["n"])
    lead = next(t["lba"] for t in toc if t["n"] == 0xAA)
    digits = lambda n: sum(int(c) for c in str(n))
    s = sum(digits((t["lba"] + 150) // 75) for t in tr)
    length = (lead + 150) // 75 - (tr[0]["lba"] + 150) // 75
    return ((s % 0xFF) << 24 | length << 8 | len(tr)) & M32


def accuraterip_id(toc):
    """(audio track count, id1, id2, cddb id) as CUETools computes them: only music tracks count, numbered 1.. in
    order; the disc's lead-out ends the sum (also on discs with a data track)."""
    tr = sorted((t for t in toc if t["n"] != 0xAA), key=lambda t: t["n"])
    lead = next(t["lba"] for t in toc if t["n"] == 0xAA)
    id1 = id2 = num = 0
    for t in tr:
        if not t["data"]:
            num += 1
            id1 += t["lba"]
            id2 += max(t["lba"], 1) * num
    id1 += lead
    id2 += max(lead, 1) * (num + 1)
    return num, id1 & M32, id2 & M32, cddb_id(toc)


def accuraterip_url(toc):
    n, id1, id2, cddb = accuraterip_id(toc)
    return AR_URL.format(a=id1 & 0xF, b=id1 >> 4 & 0xF, c=id1 >> 8 & 0xF, n=n, id1=id1, id2=id2, cddb=cddb)


def ctdb_toc(toc):
    """CTDB's TOC string: every track's start (data tracks marked '-'), then the lead-out, colon separated."""
    tr = sorted((t for t in toc if t["n"] != 0xAA), key=lambda t: t["n"])
    lead = next(t["lba"] for t in toc if t["n"] == 0xAA)
    return ":".join(("-" if t["data"] else "") + str(t["lba"]) for t in tr) + f":{lead}"


def ctdb_url(toc, i=0):
    return f"{CTDB_URLS[i]}?version=3&ctdb=1&fuzzy=1&metadata=none&toc={ctdb_toc(toc)}"


# ---------------------------------------------------------------------------------------------- database answers
def parse_accuraterip(blob, ntracks):
    """AccurateRip's dBAR file -> per track [{crc: confidence}, {frame450 crc}] (zero CRCs mean 'no value')."""
    crcs = [dict() for _ in range(ntracks)]
    f450 = [set() for _ in range(ntracks)]
    o = 0
    while o + 13 <= len(blob):
        count = blob[o]
        o += 13
        if count != ntracks or o + 9 * count > len(blob):
            break
        for k in range(count):
            conf, crc, fr = struct.unpack_from("<BII", blob, o + 9 * k)
            if crc:
                crcs[k][crc] = min(crcs[k].get(crc, 0) + conf, 65535)
            if fr:
                f450[k].add(fr)
        o += 9 * count
    return crcs, f450


def parse_ctdb(xml, ntracks):
    """CTDB's lookup answer -> per track {crc32: confidence}, and the stride of each entry seen."""
    crcs = [dict() for _ in range(ntracks)]
    strides = set()
    for m in re.finditer(r"<entry\b([^>]*)>", xml):
        at = dict(re.findall(r'(\w+)="([^"]*)"', m.group(1)))
        parts = at.get("trackcrcs", "").split()
        if len(parts) != ntracks:
            continue
        try:
            conf = int(at.get("confidence", "1"))
            vals = [int(p, 16) for p in parts]
        except ValueError:
            continue
        strides.add(int(at.get("stride") or CTDB_STRIDE))
        for k, v in enumerate(vals):
            if v:
                crcs[k][v] = min(crcs[k].get(v, 0) + conf, 65535)
    return crcs, strides or {CTDB_STRIDE}


def ctdb_other_edition(xml, toc):
    """True when CTDB's (fuzzy) answer lists only other editions of the disc: every entry carries a TOC and none is
    this disc's. Such an entry has the same music track lengths at other positions (often a bigger data track), so
    its CRCs can prove the music when they match, but a mismatch says nothing about this read."""
    ours = ctdb_toc(toc)
    tocs = [dict(re.findall(r'(\w+)="([^"]*)"', m.group(1))).get("toc") for m in re.finditer(r"<entry\b([^>]*)>", xml)]
    return bool(tocs) and all(t and t.strip() != ours for t in tocs)


# ---------------------------------------------------------------------------------------------- checksums
def _samples(b):
    a = array.array("I")
    a.frombytes(b[:len(b) // 4 * 4])
    if sys.byteorder == "big":
        a.byteswap()
    return a


def ar_crcs(samples, first, last):
    """(v1, v2) AccurateRip checksums of one track. The multiplier is the sample's position in the track (from 1);
    the first track skips its first 5 sectors (positions below 2940), the last its last 5."""
    n = len(samples)
    lo = SKIP - 1 if first else 0
    hi = n - SKIP if last else n
    if hi <= lo:
        return 0, 0
    mults = range(lo + 1, hi + 1)
    seg = samples[lo:hi]
    v1 = sum(map(operator.mul, mults, seg)) & M32
    carry = sum(map(operator.rshift, map(operator.mul, mults, seg), itertools.repeat(32))) & M32
    return v1, (v1 + carry) & M32


def frame450(samples):
    """AccurateRip's offset-finding checksum: frame 450 of the track, multipliers 1..588."""
    seg = samples[450 * FRAME:451 * FRAME]
    if len(seg) < FRAME:
        return 0
    return sum(map(operator.mul, range(1, FRAME + 1), seg)) & M32


def ctdb_trim(stride, total):
    """(samples CTDB leaves out at the start of the first music track, samples it leaves out at the end of the last)
    for a disc of `total` music samples: one stride at the start, one stride plus total % stride at the end
    (CUETools: stride/2 and laststride/2 with strides counted in 16-bit words). Measured on Malkari (USA)."""
    return stride, stride + total % stride


def ctdb_crc(data, first, last, prefix, suffix):
    """CTDB's track CRC: a normal CRC32 of the track's bytes, without `prefix` samples at the start of the
    first track and `suffix` samples at the end of the last track."""
    a = prefix * 4 if first else 0
    b = len(data) - suffix * 4 if last else len(data)
    return zlib.crc32(memoryview(data)[a:max(a, b)]) & M32


def rolling_crc32(buf, W):
    """zlib.crc32 of every W-byte window of `buf` that starts on a sample (every 4 bytes), in order. One full CRC,
    then each next window costs 4 one-byte updates: the byte that leaves is taken out with a table of its CRC
    followed by W zero bytes (CRC32 is affine in its input, and leading zeros don't change the raw CRC)."""
    zeros = bytes(W)
    kw = zlib.crc32(zeros)
    kw1 = zlib.crc32(zeros, zlib.crc32(b"\0"))
    bit = [zlib.crc32(zeros, zlib.crc32(bytes([1 << j]))) ^ kw1 for j in range(8)]
    out_tab = []
    for b in range(256):
        v = kw1 ^ kw
        for j in range(8):
            if b >> j & 1:
                v ^= bit[j]
        out_tab.append(v)
    c = zlib.crc32(memoryview(buf)[0:W])
    last = len(buf) - W
    o = 0
    while True:
        if o % 4 == 0:
            yield c
        if o >= last:
            return
        c = zlib.crc32(buf[o + W:o + W + 1], c) ^ out_tab[buf[o]]
        o += 1


# ---------------------------------------------------------------------------------------------- saved tracks
class AudioArea:
    """The music area of a saved disc, read from its per-track BIN files, addressed by absolute sample number
    (LBA * 588). Anything outside the files (the data track, past the lead-out) reads as silence."""

    def __init__(self, parts):
        self.parts = sorted(parts, key=lambda p: p[1])         # [(path, first_lba, sectors)]

    def read(self, start, count):
        out = bytearray(count * 4)
        end = start + count
        for path, lba, secs in self.parts:
            p0, p1 = lba * FRAME, (lba + secs) * FRAME
            a, b = max(start, p0), min(end, p1)
            if a >= b:
                continue
            with open(path, "rb") as f:
                f.seek((a - p0) * 4)
                chunk = f.read((b - a) * 4)
            out[(a - start) * 4:(a - start) * 4 + len(chunk)] = chunk
        return bytes(out)


def _msf(s):
    m, sec, fr = (int(x) for x in s.split(":"))
    return (m * 60 + sec) * 75 + fr


def parts_from_cue(cue_path, toc):
    """[(bin path, first lba, sectors)] for the music files of a one-file-per-track CUE written by this app (or
    redump). A file's first LBA = its track's INDEX 01 minus where INDEX 01 sits inside the file."""
    folder = os.path.dirname(cue_path)
    files, cur = [], None
    for line in open(cue_path, encoding="utf-8", errors="replace"):
        s = line.strip()
        m = re.match(r'FILE\s+"(.*)"\s+\w+$', s) or re.match(r"FILE\s+(\S+)\s+\w+$", s)
        if m:
            cur = {"path": os.path.join(folder, m.group(1)), "tracks": []}
            files.append(cur)
            continue
        m = re.match(r"TRACK\s+(\d+)\s+(\S+)", s)
        if m and cur is not None:
            cur["tracks"].append({"n": int(m.group(1)), "audio": m.group(2).upper() == "AUDIO", "idx": {}})
            continue
        m = re.match(r"INDEX\s+(\d+)\s+(\d+:\d+:\d+)", s)
        if m and cur is not None and cur["tracks"]:
            cur["tracks"][-1]["idx"][int(m.group(1))] = _msf(m.group(2))
    lba = {t["n"]: t["lba"] for t in toc if t["n"] != 0xAA}
    out = []
    for f in files:
        if len(f["tracks"]) != 1 or not f["tracks"][0]["audio"]:
            continue
        t = f["tracks"][0]
        if t["n"] not in lba or 1 not in t["idx"] or not os.path.exists(f["path"]):
            continue
        out.append((f["path"], lba[t["n"]] - t["idx"][1], os.path.getsize(f["path"]) // RAW))
    return out


def track_samples(area, start, end, shift):
    return area.read(start * FRAME + shift, (end - start) * FRAME)


def find_offset(area, tracks, f450, lim=SEARCH):
    """The read offset (samples) at which the most tracks' frame 450 matches AccurateRip, closest to 0 on a tie.
    Slides one 588-sample window across +-lim samples per track: F(s+1) = F(s) - W(s) + 588 * x[s+588]."""
    votes = {}
    for k, (_, start, end) in enumerate(tracks):
        want = f450[k] if k < len(f450) else set()
        if not want or end - start < 452:
            continue
        base = (start + 450) * FRAME - lim
        x = _samples(area.read(base, 2 * lim + FRAME + 1))
        F = sum(i * x[i - 1] for i in range(1, FRAME + 1))
        W = sum(x[0:FRAME])
        for j in range(0, 2 * lim + 1):
            if F & M32 in want:
                votes[j - lim] = votes.get(j - lim, 0) + 1
            if j + FRAME < len(x):
                F = F - W + FRAME * x[j + FRAME]
                W = W - x[j] + x[j + FRAME]
    if not votes:
        return None
    return max(votes, key=lambda s: (votes[s], -abs(s)))


def find_offset_ctdb(area, tracks, ctdb, lim=SEARCH, most=3):
    """The offset (samples) at which the most of up to `most` music tracks match a CTDB track CRC, closest to 0 on
    a tie; None when none does. For discs AccurateRip doesn't know: CTDB keeps its entries at AccurateRip's
    alignment, so this finds the drive's read offset (or how far a redump.org-aligned image sits from it)."""
    ct_crc, strides = ctdb
    total = sum(e - s for _, s, e in tracks) * FRAME
    order = sorted(range(len(tracks)), key=lambda k: (k in (0, len(tracks) - 1), tracks[k][2] - tracks[k][1]))
    votes = {}
    for k in order[:most]:
        want = ct_crc[k] if k < len(ct_crc) else {}
        if not want:
            continue
        _, s, e = tracks[k]
        for st in strides:
            pre, suf = ctdb_trim(st, total)
            a = pre if k == 0 else 0
            b = suf if k == len(tracks) - 1 else 0
            count = (e - s) * FRAME - a - b
            if count <= 0:
                continue
            buf = area.read(s * FRAME + a - lim, count + 2 * lim)
            for j, c in enumerate(rolling_crc32(buf, count * 4)):
                if c in want:
                    votes[j - lim] = votes.get(j - lim, 0) + 1
    if not votes:
        return None
    return max(votes, key=lambda x: (votes[x], -abs(x)))


def verify(toc, area, shift, ar=None, ctdb=None, progress=None):
    """Check every music track at `shift` against the AccurateRip and CTDB answers.
    Returns [{n, ar_v1, ar_v2, ctdb, accuraterip: confidence|0|None, ctdb_match: confidence|0|None}] where None means
    'the database has nothing for this disc' and 0 'listed, but this rip doesn't match'."""
    tracks = audio_tracks(toc)
    ar_crc, _ = ar if ar else (None, None)
    ct_crc, strides = ctdb if ctdb else (None, {CTDB_STRIDE})
    total = sum(e - s for _, s, e in tracks) * FRAME
    out = []
    for k, (n, s, e) in enumerate(tracks):
        if progress:
            progress(f"Checking music track {n:02d} against AccurateRip and CTDB")
        first, last = k == 0, k == len(tracks) - 1
        data = track_samples(area, s, e, shift)
        smp = _samples(data)
        v1, v2 = ar_crcs(smp, first, last)
        row = {"n": n, "ar_v1": f"{v1:08x}", "ar_v2": f"{v2:08x}", "accuraterip": None, "ctdb_match": None}
        if ar_crc is not None:
            row["accuraterip"] = ar_crc[k].get(v2, 0) + ar_crc[k].get(v1, 0) if k < len(ar_crc) else 0
        if ct_crc is not None:
            best = 0
            for st in strides:
                c = ctdb_crc(data, first, last, *ctdb_trim(st, total))
                row["ctdb"] = f"{c:08x}"
                best = max(best, ct_crc[k].get(c, 0) if k < len(ct_crc) else 0)
            row["ctdb_match"] = best
        out.append(row)
    return out


def realign(parts, shift):
    """Rewrite the music BIN files so their audio is moved by `shift` samples (the drive's read offset), as redump
    and AccurateRip expect. Only for a fresh read, before its hashes are written: the new files are made first and
    then swapped in, so a failure leaves the read as it was."""
    if not shift:
        return
    area = AudioArea(parts)
    tmp = []
    try:
        for path, lba, secs in parts:
            t = path + ".aligned"
            with open(t, "wb") as fo:
                done = 0
                while done < secs:
                    n = min(secs - done, 4096)
                    fo.write(area.read((lba + done) * FRAME + shift, n * FRAME))
                    done += n
            tmp.append((t, path))
        for t, path in tmp:
            os.replace(t, path)
    finally:
        for t, _ in tmp:
            if os.path.exists(t):
                os.remove(t)


def check(toc, parts, fetch, drive_offset=None, align=False, progress=None):
    """The whole check for one saved disc. fetch(url) -> bytes (raises on 404/offline).
    align=True (a fresh read whose music isn't offset-corrected yet): find the offset from AccurateRip's frame-450
    checksums, else use the drive's known offset, rewrite the music files by it, then verify.
    align=False (an older saved read): verify the files as they are, and report at which offset they would match.
    Returns a dict for the read report and the library."""
    say = progress or (lambda m: None)
    tracks = audio_tracks(toc)
    res = {"tracks": [], "accuraterip": "not checked", "ctdb": "not checked", "shift": 0, "offset_source": None,
           "accuraterip_url": None, "ctdb_toc": ctdb_toc(toc)}
    if not tracks or not parts:
        res["summary"] = "no music tracks"
        return res
    n = len(tracks)
    ar = ctdb = None
    say("Looking the music tracks up in AccurateRip")
    res["accuraterip_url"] = accuraterip_url(toc)
    try:
        ar = parse_accuraterip(fetch(res["accuraterip_url"]), n)
        res["accuraterip"] = "found" if any(ar[0]) else "not in the database"
        if not any(ar[0]):
            ar = None
    except Exception as e:                                          # noqa: BLE001  404 = disc not in AccurateRip
        res["accuraterip"] = "not in the database" if "404" in str(e) else f"could not ask ({str(e)[:80]})"
    say("Looking the music tracks up in the CUETools database")
    other = False
    for i in range(len(CTDB_URLS)):
        try:
            xml = fetch(ctdb_url(toc, i)).decode("utf-8", "replace")
            got = parse_ctdb(xml, n)
            ctdb = got if any(got[0]) else None
            other = bool(ctdb) and ctdb_other_edition(xml, toc)
            res["ctdb"] = ("only another edition of this disc is listed" if other else
                           "found" if ctdb else "not in the database")
            break
        except Exception as e:                                      # noqa: BLE001  404 = disc not in CTDB
            if "404" in str(e):
                res["ctdb"] = "not in the database"
                break
            res["ctdb"] = f"could not ask ({str(e)[:80]})"
    area = AudioArea(parts)
    shift = 0
    if ar:
        say("Finding the read offset from AccurateRip")
        found = find_offset(area, tracks, ar[1])
        if found is not None:
            shift, res["offset_source"] = found, "AccurateRip"
    if res["offset_source"] is None and ctdb:
        say("Finding the read offset from the CUETools database")
        found = find_offset_ctdb(area, tracks, ctdb)
        if found is not None:
            shift, res["offset_source"] = found, "CTDB"
    if res["offset_source"] is None and align and drive_offset:
        shift, res["offset_source"] = drive_offset, "drive"
    if align and shift:
        say(f"Correcting the music tracks by the read offset ({shift:+d} samples)")
        realign(parts, shift)
        area = AudioArea(parts)
        res["realigned"] = shift
        check_shift = 0
    else:
        check_shift = shift
    res["shift"] = shift
    res["tracks"] = verify(toc, area, check_shift, ar, ctdb, say)
    if other:                                    # another edition's CRCs: a match proves the track, a miss is unknown
        for t in res["tracks"]:
            if not t["ctdb_match"]:
                t["ctdb_match"] = None
    ok = [t for t in res["tracks"] if (t["accuraterip"] or 0) > 0 or (t["ctdb_match"] or 0) > 0]
    res["matched"] = len(ok)
    res["all_matched"] = len(ok) == n
    if ar is None and (ctdb is None or other and not ok):
        res["summary"] = ("music tracks: not in AccurateRip; CTDB lists only another edition of this disc (other track "
                          "positions), so there is nothing to compare with" if other else
                          "music tracks: not in AccurateRip or CTDB (nothing to compare with)")
    else:
        res["summary"] = (f"music tracks: {len(ok)}/{n} match AccurateRip/CTDB"
                          + (f" (read offset {shift:+d} samples from {res['offset_source']})" if shift else ""))
        if not align and shift:
            res["summary"] += f"; the saved files are kept as they are, {shift:+d} samples from that alignment"
    return res


def report_lines(res):
    """Markdown lines for the read report."""
    if not res or not res.get("tracks"):
        return []
    L = [f"- {res.get('summary', '')}", "", "| Track | AccurateRip | CTDB |", "|---|---|---|"]
    word = lambda v: "not listed" if v is None else (f"match (confidence {v})" if v else "no match")
    for t in res["tracks"]:
        L.append(f"| {t['n']:02d} | {word(t['accuraterip'])} | {word(t['ctdb_match'])} |")
    return L
