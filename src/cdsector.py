"""Raw CD sector checking and repair (ECMA-130).

A raw CD-ROM sector is 2352 bytes. Mode 1 (almost every PC game disc):

    0     12  sync pattern 00 FF x10 00
    12     4  header: minutes, seconds, frames (BCD) + mode
    16  2048  user data
    2064   4  EDC: CRC-32 over bytes 0..2063
    2068   8  zero
    2076 172  P parity: 86 Reed-Solomon RS(26,24) code words
    2248 104  Q parity: 52 Reed-Solomon RS(45,43) code words

The drive's own error correction (CIRC, C1/C2) runs first; what it could not fix it reports per byte
through "C2 error pointers". This module then gives a sector a second chance with the sector's own
"layered" error correction (L-EC: the P and Q parity) and proves the result with the EDC:

* known bytes are restored for free: the sync pattern, and the header, which follows from the address
* bytes are voted across every read of the sector, ignoring bytes the drive flagged in that read
* bytes still in doubt become erasures; P and Q code words are decoded again and again (each fixes
  one unknown error or two known erasures), alternating so each pass unlocks more of the other
* a few remaining doubtful bytes with two or three candidate values are tried in every combination
* nothing is accepted unless the EDC (CRC-32) of the result is correct, so a wrong guess can't slip in

Mode 2 Form 1 (CD-ROM XA) is handled the same way (ECC computed with a zeroed header, EDC at 2072);
Form 2 sectors have no ECC, only an optional EDC.
"""
import itertools
import rawgen

SYNC = rawgen.SYNC
RAW = 2352
_EDC = rawgen.EDC_LUT

# GF(2^8), polynomial x^8+x^4+x^3+x^2+1 (0x11D), the field of the CD L-EC
_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _mul(a, b):
    return 0 if a == 0 or b == 0 else _EXP[_LOG[a] + _LOG[b]]


def _div(a, b):
    return 0 if a == 0 else _EXP[(_LOG[a] - _LOG[b]) % 255]


# code word layout, as offsets into the sector: data symbols in order, then the two parity symbols
def _vectors():
    p, q = [], []
    for m, seq in enumerate(rawgen._P_PLAN):
        p.append([12 + i for i in seq] + [0x81C + m, 0x81C + m + 86])
    for m, seq in enumerate(rawgen._Q_PLAN):
        q.append([12 + i for i in seq] + [0x8C8 + m, 0x8C8 + m + 52])
    return p, q


P_VEC, Q_VEC = _vectors()


def edc(buf, start, end):
    e = 0
    for x in buf[start:end]:
        e = (e >> 8) ^ _EDC[(e ^ x) & 0xFF]
    return e


def bcd(n):
    return ((n // 10) << 4) | (n % 10)


def msf_header(lba):
    a = lba + 150
    return bytes((bcd(a // 4500), bcd(a // 75 % 60), bcd(a % 75)))


def mode_of(sec):
    return sec[15] if len(sec) >= 16 else None


def check(sec, lba=None):
    """Classify one raw sector. Returns (ok, kind) where kind is mode1, mode2f1, mode2f2, mode0, audio?"""
    if sec[:12] != SYNC:
        return False, "nosync"
    if lba is not None and bytes(sec[12:15]) != msf_header(lba):
        return False, "header"
    m = sec[15]
    if m == 1:
        return edc(sec, 0, 2064) == int.from_bytes(sec[2064:2068], "little"), "mode1"
    if m == 2:
        sub = sec[16:24]
        form2 = bool(sub[2] & 0x20)
        if form2:
            want = int.from_bytes(sec[2348:2352], "little")
            return (want == 0 or edc(sec, 16, 2348) == want), "mode2f2"
        return edc(sec, 16, 2072) == int.from_bytes(sec[2072:2076], "little"), "mode2f1"
    if m == 0:
        return not any(sec[16:2352]), "mode0"
    return False, "mode?"


def user_data(sec):
    m = sec[15]
    if m == 2:
        return bytes(sec[24:24 + (2324 if sec[18] & 0x20 else 2048)])
    return bytes(sec[16:2064])


def _decode_vector(buf, idx, erased):
    """One RS code word (distance 3) in place. erased: positions (index into idx) known to be doubtful.
    Returns 'ok', 'fixed' or 'fail'."""
    n = len(idx)
    s0 = s1 = 0
    for i, o in enumerate(idx):
        c = buf[o]
        if c:
            s0 ^= c
            s1 ^= _EXP[_LOG[c] + n - 1 - i]
    if s0 == 0 and s1 == 0:
        return "ok"
    if len(erased) == 2:
        i, j = erased
        xi, xj = _EXP[n - 1 - i], _EXP[n - 1 - j]
        ei = _div(s1 ^ _mul(s0, xj), xi ^ xj)
        ej = s0 ^ ei
        buf[idx[i]] ^= ei
        buf[idx[j]] ^= ej
        return "fixed"
    if len(erased) == 1:
        i = erased[0]
        if s0 and s1 == _mul(s0, _EXP[n - 1 - i]):
            buf[idx[i]] ^= s0
            return "fixed"
        # the error is somewhere else: fall through to a single unknown error
    if len(erased) <= 1 and s0 and s1:
        k = (_LOG[s1] - _LOG[s0]) % 255     # alpha^(n-1-i) = s1/s0
        i = n - 1 - k
        if 0 <= i < n:
            buf[idx[i]] ^= s0
            return "fixed"
    return "fail"


def _zero_header(buf, mode2):
    if mode2:
        saved = bytes(buf[12:16])
        buf[12:16] = b"\0\0\0\0"
        return saved
    return None


def lec(buf, doubt=None, rounds=6):
    """Iterative P/Q decoding in place. doubt: set of byte offsets in the sector that are uncertain
    (used as erasures where a code word has at most two). Returns number of corrected symbols."""
    doubt = set(doubt or ())
    mode2 = buf[15] == 2
    saved = _zero_header(buf, mode2)
    fixed = 0
    try:
        for _ in range(rounds):
            changed = False
            for vecs in (Q_VEC, P_VEC, Q_VEC):
                for idx in vecs:
                    er = [i for i, o in enumerate(idx) if o in doubt]
                    if len(er) > 2:
                        continue
                    before = [buf[idx[i]] for i in er] if er else None
                    r = _decode_vector(buf, idx, er)
                    if r == "fixed":
                        fixed += 1
                        changed = True
                        for o in idx:
                            doubt.discard(o)    # the code word is consistent now
                    elif r == "ok" and er:
                        for i in er:
                            doubt.discard(idx[i])
            if not changed:
                break
    finally:
        if saved is not None:
            buf[12:16] = saved
    return fixed


class Sector:
    """Every read of one sector, combined into the best possible copy."""

    def __init__(self, lba):
        self.lba = lba
        self.reads = []            # (bytes 2352, c2 bitmap bytes 294 or None)
        self.best = None
        self.how = None
        self.nonstandard = False

    def add(self, raw, c2=None):
        self.reads.append((bytes(raw), bytes(c2) if c2 else None))

    @staticmethod
    def _flags(c2):
        """294 bytes of C2 bits -> set of flagged byte offsets (bit 7 of byte 0 = sector byte 0)."""
        out = set()
        if not c2:
            return out
        for i, b in enumerate(c2):
            if b:
                for k in range(8):
                    if b & (0x80 >> k):
                        out.add(i * 8 + k)
        return out

    def _known(self, buf, mode_hint):
        buf[0:12] = SYNC
        buf[12:15] = msf_header(self.lba)
        if mode_hint in (1, 2):
            buf[15] = mode_hint
        if buf[15] == 1:
            buf[2068:2076] = bytes(8)

    def solve(self, mode_hint=1, brute_limit=4096):
        """Try every method in order of cost. Sets self.best/self.how. Returns True when EDC-proven."""
        ok = self._solve(mode_hint, brute_limit)
        if ok:
            self._finalize()
        return ok

    def _finalize(self):
        """The EDC does not cover the P/Q parity bytes, so a Mode 1 sector that passed is rebuilt from its
        address and data (ECMA-130 makes it fully determined by them) and compared with what was read.
        A clean, repeatable difference is kept as read and noted: some copy protections write bad ECC on
        purpose, and an archive must keep that."""
        b = self.best
        if b[15] != 1:
            return
        regen = rawgen.sector_ref(self.lba, bytes(b[16:2064]))
        if regen == b:
            return
        tail = set(range(2064, RAW))
        tail_reads = {raw[2064:] for raw, c2 in self.reads if not (self._flags(c2) & tail)}
        # The drive's C2 report covers the parity bytes too: when it says they came off the disc cleanly, they
        # are the disc's own bytes (copy protections write odd ECC on purpose) and one read is enough to keep
        # them. Without a C2 report, two reads have to agree.
        told_clean = any(c2 is not None and not (self._flags(c2) & tail) for _, c2 in self.reads)
        if len(tail_reads) == 1 and (len(self.reads) >= 2 or told_clean) and next(iter(tail_reads)) == bytes(b[2064:]):
            self.how += "; ECC differs from standard on every clean read (kept as read: possible copy protection)"
            self.nonstandard = True
            return
        self.best = regen
        self.how += "; parity bytes rebuilt from the proven data"

    def _solve(self, mode_hint, brute_limit):
        lba = self.lba
        # 1. any single read that is already right
        for raw, c2 in self.reads:
            ok, _ = check(raw, lba)
            if ok:
                self.best, self.how = raw, "clean read"
                return True
        flags = [self._flags(c2) for _, c2 in self.reads]
        # 2. each read with the known bytes restored and L-EC with its own C2 flags as erasures
        for (raw, c2), fl in zip(self.reads, flags):
            b = bytearray(raw)
            self._known(b, mode_hint)
            if check(b, lba)[0]:
                self.best, self.how = bytes(b), "sync/header restored"
                return True
            lec(b, {o for o in fl if o >= 16})
            if check(b, lba)[0]:
                self.best, self.how = bytes(b), "repaired with the sector's ECC (P/Q)"
                return True
        # 3. vote every byte across reads, ignoring flagged bytes of each read
        n = len(self.reads)
        b = bytearray(RAW)
        doubt, cands = set(), {}
        for o in range(RAW):
            votes = {}
            for (raw, _), fl in zip(self.reads, flags):
                if o not in fl:
                    votes[raw[o]] = votes.get(raw[o], 0) + 2
                else:
                    votes[raw[o]] = votes.get(raw[o], 0) + (1 if n > 1 else 0)
            if not votes:
                votes = {self.reads[0][0][o]: 1}
            ranked = sorted(votes.items(), key=lambda kv: -kv[1])
            b[o] = ranked[0][0]
            clean_vals = {raw[o] for (raw, _), fl in zip(self.reads, flags) if o not in fl}
            if len(clean_vals) != 1:
                doubt.add(o)
                cands[o] = [v for v, _ in ranked[:3]]
        self._known(b, mode_hint)
        doubt = {o for o in doubt if o >= 16}
        voted = bytes(b)
        if check(b, lba)[0]:
            self.best, self.how = bytes(b), f"voted across {n} reads"
            return True
        lec(b, doubt)
        if check(b, lba)[0]:
            self.best, self.how = bytes(b), f"voted across {n} reads + ECC repair"
            return True
        # 4. small brute force over doubtful bytes that have more than one candidate, then L-EC again
        multi = [o for o in sorted(doubt) if len(cands.get(o, [])) > 1]
        combos = 1
        for o in multi:
            combos *= len(cands[o])
        if multi and combos <= brute_limit:
            for pick in itertools.product(*[cands[o] for o in multi]):
                t = bytearray(voted)
                for o, v in zip(multi, pick):
                    t[o] = v
                if check(t, lba)[0]:
                    self.best, self.how = bytes(t), f"best of {combos} byte combinations"
                    return True
                if combos > 256:
                    continue            # too many to run the full ECC on each; plain EDC check only
                lec(t, set(doubt) - set(multi))
                if check(t, lba)[0]:
                    self.best, self.how = bytes(t), f"byte combinations + ECC repair"
                    return True
        self.best, self.how = voted, "not recoverable yet (best guess kept)"
        return False

    def doubtful_bytes(self):
        """How many user-data bytes are still uncertain in the best guess (for the report)."""
        if not self.reads:
            return 2048
        flags = [self._flags(c2) for _, c2 in self.reads]
        return sum(1 for o in range(16, 2064)
                   if len({raw[o] for (raw, _), fl in zip(self.reads, flags) if o not in fl}) != 1)


# ---------------------------------------------------------------- fast checks for whole batches
def _x(a, b):
    n = len(a)
    return (int.from_bytes(a, "little") ^ int.from_bytes(b, "little")).to_bytes(n, "little")


_EDC_T = rawgen._EDC_T


def edc_batch(blob, start, end, stride=RAW):
    """EDC of bytes start..end of every sector in blob (n sectors of stride bytes), all at once:
    one pass per byte position over a column of n bytes, so Python does ~2000 steps per batch, not per sector."""
    n = len(blob) // stride
    zero = bytes(n)
    l0 = l1 = l2 = l3 = zero
    for p in range(start, end):
        idx = _x(l0, blob[p::stride][:n])
        l0 = _x(l1, idx.translate(_EDC_T[0]))
        l1 = _x(l2, idx.translate(_EDC_T[1]))
        l2 = _x(l3, idx.translate(_EDC_T[2]))
        l3 = idx.translate(_EDC_T[3])
    return [l0[i] | (l1[i] << 8) | (l2[i] << 16) | (l3[i] << 24) for i in range(n)]


def check_batch(raws, first_lba):
    """[True/False] for consecutive raw sectors (sync, address, EDC). Mode 1 and Mode 2 Form 1/2."""
    n = len(raws)
    res = [False] * n
    groups = {}
    for i, r in enumerate(raws):
        if r is None or r[:12] != SYNC or bytes(r[12:15]) != msf_header(first_lba + i):
            continue
        m = r[15]
        if m == 1:
            groups.setdefault((0, 2064, 2064), []).append(i)
        elif m == 2:
            if r[18] & 0x20:
                want = int.from_bytes(r[2348:2352], "little")
                if want == 0:
                    res[i] = True
                else:
                    groups.setdefault((16, 2348, 2348), []).append(i)
            else:
                groups.setdefault((16, 2072, 2072), []).append(i)
        elif m == 0:
            res[i] = not any(r[16:])
    for (a, b, at), idx in groups.items():
        blob = b"".join(raws[i] for i in idx)
        got = edc_batch(blob, a, b)
        for k, i in enumerate(idx):
            res[i] = got[k] == int.from_bytes(raws[i][at:at + 4], "little")
    return res


if __name__ == "__main__":
    import os, random
    random.seed(7)
    fails = 0
    for trial in range(300):
        lba = random.randrange(0, 330000)
        good = rawgen.sector_ref(lba, os.urandom(2048))
        assert check(good, lba) == (True, "mode1")
        s = Sector(lba)
        k = random.choice([1, 2, 5, 20, 60])
        for r in range(3):
            b = bytearray(good)
            c2 = bytearray(294)
            for o in random.sample(range(16, 2352), k):
                b[o] ^= random.randrange(1, 256)
                if random.random() < .9:
                    c2[o // 8] |= 0x80 >> (o % 8)
            s.add(b, c2)
        ok = s.solve()
        if not ok or s.best != good:
            fails += 1
    print("random damage, 3 reads each:", 300 - fails, "of 300 recovered exactly")
    # one read, a burst flagged by C2 inside the data: ECC alone has to rebuild it
    lba = 1000
    good = rawgen.sector_ref(lba, os.urandom(2048))
    b, c2 = bytearray(good), bytearray(294)
    for o in range(500, 540):
        b[o] = 0
        c2[o // 8] |= 0x80 >> (o % 8)
    s = Sector(lba); s.add(b, c2)
    print("40-byte burst, one read:", s.solve() and s.best == good, s.how)
    z = bytearray(good); z[0:16] = bytes(16)
    s = Sector(lba); s.add(z)
    print("sync+header wiped:", s.solve() and s.best == good, s.how)
