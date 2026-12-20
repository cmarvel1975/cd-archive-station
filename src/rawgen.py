"""Rebuild raw 2352-byte Mode 1 CD sectors from their 2048 bytes of user data.

A Mode 1 sector is fully determined by its address and its 2048 data bytes: 12 sync bytes, a
4-byte header (BCD minutes/seconds/frames + mode), the data, a 32-bit EDC, 8 zero bytes and 276
bytes of Reed-Solomon ECC (P and Q parity), all defined by ECMA-130. So a drive that can only do
normal "cooked" reads still gives enough to recreate the exact raw track a redump.org dump holds,
and the redump.org hash then proves the copy is bit-for-bit right.

Pure Python, no extra packages: work is done on a batch of sectors at once, one byte position at a
time (bytes.translate does the table lookups, big-integer XOR does the additions), which makes it
fast enough for a full CD (a few minutes).
"""
SYNC = b"\x00" + b"\xff" * 10 + b"\x00"


def _tables():
    edc = []
    for i in range(256):
        e = i
        for _ in range(8):
            e = (e >> 1) ^ (0xD8018001 if e & 1 else 0)
        edc.append(e)
    f, b = [0] * 256, [0] * 256
    for i in range(256):
        j = ((i << 1) ^ (0x11D if i & 0x80 else 0)) & 0xFF
        f[i] = j
        b[i ^ j] = i
    return edc, f, b


EDC_LUT, ECC_F, ECC_B = _tables()
_EDC_T = [bytes((EDC_LUT[i] >> (8 * k)) & 0xFF for i in range(256)) for k in range(4)]
_F_T = bytes(ECC_F)
_B_T = bytes(ECC_B)


def _bcd(n):
    return ((n // 10) << 4) | (n % 10)


def header(lba, mode=1):
    a = lba + 150
    return bytes((_bcd(a // 4500), _bcd(a // 75 % 60), _bcd(a % 75), mode))


# ---------- reference (one sector, plain loops; used by the self-test) ----------
def _edc_ref(buf):
    e = 0
    for x in buf:
        e = (e >> 8) ^ EDC_LUT[(e ^ x) & 0xFF]
    return e


def _ecc_block_ref(src, major_count, minor_count, major_mult, minor_inc):
    size = major_count * minor_count
    out = bytearray(2 * major_count)
    for major in range(major_count):
        index = (major >> 1) * major_mult + (major & 1)
        a = bb = 0
        for _ in range(minor_count):
            t = src[index]
            index += minor_inc
            if index >= size:
                index -= size
            a ^= t
            bb ^= t
            a = ECC_F[a]
        a = ECC_B[ECC_F[a] ^ bb]
        out[major] = a
        out[major + major_count] = a ^ bb
    return bytes(out)


def sector_ref(lba, data):
    s = bytearray(SYNC + header(lba) + data + b"\0" * 288)
    s[0x810:0x814] = _edc_ref(s[:0x810]).to_bytes(4, "little")
    s[0x81C:0x8C8] = _ecc_block_ref(s[0xC:], 86, 24, 2, 86)
    s[0x8C8:0x930] = _ecc_block_ref(s[0xC:], 52, 43, 86, 88)
    return bytes(s)


# ---------- fast batch version ----------
def _x(a, b):
    n = len(a)
    return (int.from_bytes(a, "little") ^ int.from_bytes(b, "little")).to_bytes(n, "little")


def _ecc_plan(major_count, minor_count, major_mult, minor_inc):
    size = major_count * minor_count
    plan = []
    for major in range(major_count):
        index = (major >> 1) * major_mult + (major & 1)
        seq = []
        for _ in range(minor_count):
            seq.append(index)
            index += minor_inc
            if index >= size:
                index -= size
        plan.append(seq)
    return plan


_P_PLAN = _ecc_plan(86, 24, 2, 86)
_Q_PLAN = _ecc_plan(52, 43, 86, 88)


def _edc_cols(col, a, b, at, zero):
    """EDC of bytes a..b-1 of every sector (columns), stored little-endian at byte 'at'."""
    l0 = l1 = l2 = l3 = zero
    for p in range(a, b):
        idx = _x(l0, col[p])
        l0 = _x(l1, idx.translate(_EDC_T[0]))
        l1 = _x(l2, idx.translate(_EDC_T[1]))
        l2 = _x(l3, idx.translate(_EDC_T[2]))
        l3 = idx.translate(_EDC_T[3])
    col[at], col[at + 1], col[at + 2], col[at + 3] = l0, l1, l2, l3


def _ecc_cols(col, zero, zero_header=False):
    """P and Q parity (ECMA-130) for every sector; Mode 2 Form 1 computes it with the address zeroed."""
    src = col[:]
    if zero_header:
        src[0xC:0x10] = [zero] * 4
    for plan, mc, base in ((_P_PLAN, 86, 0x81C), (_Q_PLAN, 52, 0x8C8)):
        for major, seq in enumerate(plan):
            a = b = zero
            for idx in seq:
                t = src[0xC + idx]
                a = _x(a, t).translate(_F_T)
                b = _x(b, t)
            a = _x(a.translate(_F_T), b).translate(_B_T)
            col[base + major] = a
            col[base + major + mc] = _x(a, b)
            src[base + major] = a                  # Q covers the P bytes
            src[base + major + mc] = col[base + major + mc]


def _join(col, n, first=0):
    out = bytearray(n * (2352 - first))
    w = 2352 - first
    for p in range(first, 2352):
        out[p - first::w] = col[p]
    return bytes(out)


def sectors(first_lba, data, mode_byte=1, headers=None):
    """data: n*2048 bytes of user data for consecutive sectors from first_lba. Returns n*2352 raw bytes.
    headers: the 4-byte address of each sector, when they are given (ECM files store them)."""
    n = len(data) // 2048
    if n == 0:
        return b""
    zero = bytes(n)
    col = [None] * 2352                      # col[p] = byte p of every sector in the batch
    for p in range(12):
        col[p] = bytes([SYNC[p]]) * n
    hdr = headers or [header(first_lba + i, mode_byte) for i in range(n)]
    for p in range(4):
        col[12 + p] = bytes(h[p] for h in hdr)
    for p in range(2048):
        col[16 + p] = data[p::2048]
    _edc_cols(col, 0, 0x810, 0x810, zero)    # EDC over bytes 0..0x80F, four byte lanes of the register
    for p in range(0x814, 0x81C):
        col[p] = zero
    _ecc_cols(col, zero)
    return _join(col, n)


def build_track(iso_like, out_path, first_lba, count, batch=1024, progress=None):
    """Write count raw Mode 1 sectors to out_path from a file of 2048-byte sectors (shorter file = zero data)."""
    with open(iso_like, "rb") as fi, open(out_path, "xb") as fo:
        done = 0
        while done < count:
            k = min(batch, count - done)
            d = fi.read(k * 2048)
            d += b"\0" * (k * 2048 - len(d))
            fo.write(sectors(first_lba + done, d))
            done += k
            if progress:
                progress(done, count)


def mode2_sectors(items, form):
    """Mode 2 sectors from 4-byte subheader + user data (2048 bytes for Form 1, 2324 for Form 2).
    Returns n*2336 bytes: each sector from its subheader on (no sync or address), as ECM stores them."""
    n = len(items)
    if n == 0:
        return b""
    zero = bytes(n)
    col = [zero] * 2352
    size = 2048 if form == 1 else 2324
    blob = b"".join(it[:4] * 2 + it[4:4 + size].ljust(size, b"\0") for it in items)
    w = 8 + size
    for p in range(w):
        col[16 + p] = blob[p::w]
    if form == 1:
        _edc_cols(col, 0x10, 0x818, 0x818, zero)
        _ecc_cols(col, zero, zero_header=True)
    else:
        _edc_cols(col, 0x10, 0x92C, 0x92C, zero)
    return _join(col, n, 16)


def _shift_tables(length):
    """Tables that move an EDC register past 'length' zero bytes, so EDCs of blocks can be chained."""
    def run(r):
        for _ in range(length):
            r = (r >> 8) ^ EDC_LUT[r & 0xFF]
        return r
    basis = [run(1 << b) for b in range(32)]
    tabs = []
    for k in range(4):
        t = []
        for v in range(256):
            r = 0
            for b in range(8):
                if v >> b & 1:
                    r ^= basis[8 * k + b]
            t.append(r)
        tabs.append(t)
    return tabs


_SHIFT = {}


def edc_of(data, block=2352 * 64, reg=0):
    """EDC of a whole byte string (ECM files end with the EDC of everything they decode to). Blocks are
    worked out side by side like sectors, then chained, so a CD's worth takes seconds, not minutes."""
    if block not in _SHIFT:
        _SHIFT[block] = _shift_tables(block)
    t0, t1, t2, t3 = _SHIFT[block]
    n = len(data) // block
    if n:
        col_n = n
        zero = bytes(col_n)
        l0 = l1 = l2 = l3 = zero
        mv = memoryview(data)[:n * block]
        for p in range(block):
            idx = _x(l0, bytes(mv[p::block]))
            l0 = _x(l1, idx.translate(_EDC_T[0]))
            l1 = _x(l2, idx.translate(_EDC_T[1]))
            l2 = _x(l3, idx.translate(_EDC_T[2]))
            l3 = idx.translate(_EDC_T[3])
        for i in range(n):
            e = l0[i] | (l1[i] << 8) | (l2[i] << 16) | (l3[i] << 24)
            reg = t0[reg & 0xFF] ^ t1[reg >> 8 & 0xFF] ^ t2[reg >> 16 & 0xFF] ^ t3[reg >> 24] ^ e
    for x in data[n * block:]:
        reg = (reg >> 8) ^ EDC_LUT[(reg ^ x) & 0xFF]
    return reg


class EdcStream:
    """EDC of a long stream fed in pieces (ECM decoding works through the file a batch at a time)."""
    BLOCK = 2352 * 64

    def __init__(self):
        self.reg, self.buf = 0, bytearray()

    def update(self, data):
        self.buf += data
        k = len(self.buf) // self.BLOCK * self.BLOCK
        if k:
            self.reg = edc_of(bytes(self.buf[:k]), self.BLOCK, self.reg)
            del self.buf[:k]

    def value(self):
        return edc_of(bytes(self.buf), self.BLOCK, self.reg)


if __name__ == "__main__":
    import os, time
    rnd = os.urandom(2048 * 5)
    fast = sectors(254900, rnd)
    for i in range(5):
        assert fast[i * 2352:(i + 1) * 2352] == sector_ref(254900 + i, rnd[i * 2048:(i + 1) * 2048]), i
    z = sector_ref(0, bytes(2048))
    assert z[:16] == SYNC + bytes((0x00, 0x02, 0x00, 0x01))
    t = time.time(); sectors(0, os.urandom(2048 * 1024)); dt = time.time() - t
    print(f"self-test ok; {1024 / dt:.0f} sectors/s")
