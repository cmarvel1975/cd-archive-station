"""A tiny two-track test disc (Mode 1 data + audio with a 2-second pregap) written out in the image formats
other programs make: CUE/BIN, CloneCD (CCD/IMG/SUB), Alcohol 120% (MDS/MDF), Nero (NRG), ECM, ISO and a bare BIN.

The 'redump' attribute holds what redump.org would list for the disc: one BIN per track, the audio track
starting with its pregap (INDEX 00), the data track without the 150-sector lead-in."""
import os
import random
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import rawgen  # noqa: E402

RAW = 2352
DATA_N, GAP_N, AUDIO_N = 300, 150, 200
AUDIO_LBA = DATA_N + GAP_N          # INDEX 01 of track 2


def _msf(n):
    return f"{n // 4500:02d}:{n // 75 % 60:02d}:{n % 75:02d}"


class FakeDisc:
    def __init__(self, seed=7, data_n=DATA_N, with_audio=True):
        rnd = random.Random(seed)
        self.user = bytes(rnd.getrandbits(8) for _ in range(data_n * 2048))
        self.t1 = rawgen.sectors(0, self.user)
        self.with_audio = with_audio
        self.gap = bytes(GAP_N * RAW)
        self.audio = bytes(rnd.getrandbits(8) for _ in range(AUDIO_N * RAW)) if with_audio else b""
        self.t2 = self.gap + self.audio
        self.redump = [self.t1, self.t2] if with_audio else [self.t1]

    # whole disc from LBA 0 (pregap of track 2 included), what a CloneCD .img holds
    def stream(self):
        return self.t1 + self.t2

    def write_cue_single(self, d, name="game"):
        open(os.path.join(d, name + ".bin"), "wb").write(self.stream())
        cue = f'FILE "{name}.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n'
        if self.with_audio:
            cue += f"  TRACK 02 AUDIO\n    INDEX 00 {_msf(len(self.t1) // RAW)}\n    INDEX 01 {_msf(AUDIO_LBA)}\n"
        p = os.path.join(d, name + ".cue")
        open(p, "w").write(cue)
        return p

    def write_cue_split(self, d, name="game"):
        cue = ""
        for i, t in enumerate(self.redump, 1):
            fn = f"{name} (Track {i}).bin"
            open(os.path.join(d, fn), "wb").write(t)
            cue += f'FILE "{fn}" BINARY\n  TRACK {i:02d} {"MODE1/2352" if i == 1 else "AUDIO"}\n'
            cue += "    INDEX 01 00:00:00\n" if i == 1 else "    INDEX 00 00:00:00\n    INDEX 01 00:02:00\n"
        p = os.path.join(d, name + ".cue")
        open(p, "w").write(cue)
        return p

    def write_ccd(self, d, name="game"):
        img = self.stream()
        open(os.path.join(d, name + ".img"), "wb").write(img)
        open(os.path.join(d, name + ".sub"), "wb").write(bytes(len(img) // RAW * 96))
        end = len(img) // RAW
        ents = [(0xA0, 0x04, 4500), (0xA1, 0x00 if self.with_audio else 0x04, 2 * 4500 - 150), (0xA2, 0x00, end), (1, 0x04, 0)]
        if self.with_audio:
            ents.append((2, 0x00, AUDIO_LBA))
        s = f"[CloneCD]\nVersion=3\n[Disc]\nTocEntries={len(ents)}\nSessions=1\nDataTracksScrambled=0\nCDTextLength=0\n"
        s += "[Session 1]\nPreGapMode=1\nPreGapSubC=0\n"
        for i, (pt, ctl, plba) in enumerate(ents):
            s += (f"[Entry {i}]\nSession=1\nPoint=0x{pt:02x}\nADR=0x01\nControl=0x{ctl:02x}\nTrackNo=0\nAMin=0\nASec=0\n"
                  f"AFrame=0\nALBA=-150\nZero=0\nPMin=0\nPSec=0\nPFrame=0\nPLBA={plba}\n")
        s += "[TRACK 1]\nMODE=1\nINDEX 1=0\n"
        if self.with_audio:
            s += f"[TRACK 2]\nMODE=0\nINDEX 0={DATA_N}\nINDEX 1={AUDIO_LBA}\n"
        p = os.path.join(d, name + ".ccd")
        open(p, "w").write(s)
        return p

    def write_mds(self, d, name="game", with_sub=False, mdf_name="*.mdf"):
        """Alcohol 120%: the MDF holds each track from INDEX 01 on; pregaps are not stored."""
        ssize = RAW + (96 if with_sub else 0)

        def body(raw):
            if not with_sub:
                return raw
            return b"".join(raw[i:i + RAW] + bytes(96) for i in range(0, len(raw), RAW))
        parts = [(0xAA, self.t1, 0, 0, 150, DATA_N)]
        if self.with_audio:
            parts.append((0xA9, self.audio, AUDIO_LBA, len(body(self.t1)), GAP_N, AUDIO_N))
        open(os.path.join(d, name + ".mdf"), "wb").write(b"".join(body(p[1]) for p in parts))
        ntr = len(parts)
        hdr_len, sess_off = 88, 88
        tb_off = sess_off + 24
        nblocks = 3 + ntr
        extra_off = tb_off + nblocks * 80
        foot_off = extra_off + ntr * 8
        fname_off = foot_off + 16
        out = bytearray(fname_off + len(mdf_name) + 1)
        out[0:16] = b"MEDIA DESCRIPTOR"
        out[16:18] = b"\x01\x03"
        struct.pack_into("<HH", out, 18, 0, 1)
        struct.pack_into("<I", out, 0x50, sess_off)
        struct.pack_into("<iiHBBHHII", out, sess_off, -150, len(self.stream()) // RAW, 1, nblocks, 3, 1, ntr, 0, tb_off)
        for i, pt in enumerate((0xA0, 0xA1, 0xA2)):
            struct.pack_into("<BBBBB", out, tb_off + i * 80, 0, 0, 0x14, 0, pt)
        for k, (mode, _raw, lba, off, gap, length) in enumerate(parts):
            o = tb_off + (3 + k) * 80
            struct.pack_into("<BBBBB", out, o, mode, 0x08 if with_sub else 0, 0x14 if mode == 0xAA else 0x10, 0, k + 1)
            struct.pack_into("<IH", out, o + 0x0C, extra_off + k * 8, ssize)
            struct.pack_into("<IQII", out, o + 0x24, lba, off, 1, foot_off)
            struct.pack_into("<II", out, extra_off + k * 8, gap, length)
        struct.pack_into("<II", out, foot_off, fname_off, 0)
        out[fname_off:fname_off + len(mdf_name)] = mdf_name.encode()
        p = os.path.join(d, name + ".mds")
        open(p, "wb").write(bytes(out))
        return p

    def write_nrg(self, d, name="game", cooked=False, old=False):
        """Nero DAO image: 150 lead-in pregap sectors stored before track 1, track 2's pregap stored too."""
        data = bytearray()
        blocks = []
        t1 = self.user if cooked else self.t1
        ss1 = 2048 if cooked else RAW
        pre = len(data)
        data += bytes(150 * ss1)
        st = len(data)
        data += t1
        blocks.append((ss1, 0x00 if cooked else 0x05, pre, st, len(data)))
        if self.with_audio:
            pre = len(data)
            data += self.gap
            st = len(data)
            data += self.audio
            blocks.append((RAW, 0x07, pre, st, len(data)))
        q = "I" if old else "Q"
        dao = bytearray(4) + b"0000000000000" + bytes([0, 0, 0, 1, len(blocks)])
        for ss, mode, pre, st, end in blocks:
            dao += bytes(12) + struct.pack(">HBBH", ss, mode, 0, 0) + struct.pack(f">{q}{q}{q}", pre, st, end)
        dao[0:4] = struct.pack(">I", len(dao))
        chunks = b"".join([
            (b"DAOI" if old else b"DAOX") + struct.pack(">I", len(dao)) + bytes(dao),
            b"END!" + struct.pack(">I", 0)])
        off = len(data)
        foot = (b"NERO" + struct.pack(">I", off)) if old else (b"NER5" + struct.pack(">Q", off))
        p = os.path.join(d, name + ".nrg")
        open(p, "wb").write(bytes(data) + chunks + foot)
        return p

    def write_iso(self, d, name="game"):
        p = os.path.join(d, name + ".iso")
        open(p, "wb").write(self.user)
        return p

    def write_bare_bin(self, d, name="game"):
        p = os.path.join(d, name + ".bin")
        open(p, "wb").write(self.t1)
        return p

    def write_ecm(self, d, name="game"):
        """ECM of the single-file BIN: Mode 1 sectors stored as address + user data, audio as raw bytes."""
        raw = self.stream()
        out = bytearray(b"ECM\x00")

        def rec(typ, num, payload):
            n = num - 1
            c = ((n & 0x1F) << 2) | typ
            n >>= 5
            b = bytearray()
            while True:
                b.append(c | (0x80 if n else 0))
                if not n:
                    break
                c = n & 0x7F
                n >>= 7
            out.extend(b)
            out.extend(payload)
        nsec = len(raw) // RAW
        i = 0
        while i < nsec:
            s = raw[i * RAW:(i + 1) * RAW]
            if s[:12] == rawgen.SYNC and s[15] == 1:
                j = i
                pay = bytearray()
                while j < nsec and raw[j * RAW:j * RAW + 12] == rawgen.SYNC and raw[j * RAW + 15] == 1:
                    pay += raw[j * RAW + 12:j * RAW + 15] + raw[j * RAW + 16:j * RAW + 16 + 2048]
                    j += 1
                rec(1, j - i, pay)
                i = j
            else:
                j = i
                while j < nsec and not (raw[j * RAW:j * RAW + 12] == rawgen.SYNC and raw[j * RAW + 15] == 1):
                    j += 1
                rec(0, (j - i) * RAW, raw[i * RAW:j * RAW])
                i = j
        out += bytes([0xFC, 0xFF, 0xFF, 0xFF, 0x3F])          # end marker (count 0xFFFFFFFF)
        out += struct.pack("<I", rawgen.edc_of(raw))
        open(os.path.join(d, name + ".bin.ecm"), "wb").write(bytes(out))
        cue = f'FILE "{name}.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n'
        if self.with_audio:
            cue += f"  TRACK 02 AUDIO\n    INDEX 00 {_msf(len(self.t1) // RAW)}\n    INDEX 01 {_msf(AUDIO_LBA)}\n"
        open(os.path.join(d, name + ".cue"), "w").write(cue)      # ECM'd games come with the CUE of the BIN
        return os.path.join(d, name + ".bin.ecm")
