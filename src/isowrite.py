"""Write a plain ISO 9660 image from a folder (used for the patched copy of a game).

Names are kept as they are on the original disc (DOS-era discs use 8.3 names already); longer or
odd names are shortened to ISO level 2 rules (up to 31 characters, A-Z 0-9 _ .). The result mounts
in Windows, DOSBox and every emulator.
"""
import datetime as dt
import os
import re
import struct

S = 2048


def _both16(n):
    return struct.pack("<H", n) + struct.pack(">H", n)


def _both32(n):
    return struct.pack("<I", n) + struct.pack(">I", n)


def _date7(t):
    return bytes((t.year - 1900, t.month, t.day, t.hour, t.minute, t.second, 0))


def _date17(t):
    return t.strftime("%Y%m%d%H%M%S00").encode() + b"\0"


def iso_name(name, is_dir, used):
    n = name.upper()
    n = re.sub(r"[^A-Z0-9_.]", "_", n)
    if is_dir:
        n = n.replace(".", "_")[:31]
    else:
        base, _, ext = n.rpartition(".") if "." in n else (n, "", "")
        base = base.replace(".", "_") or "_"
        n = (base[:30 - min(len(ext), 3)] + ("." + ext[:3] if ext else ""))
    k, cand = 1, n
    while cand in used:
        k += 1
        cand = (n[:28] + f"~{k}") if is_dir or "." not in n else (n.rsplit(".", 1)[0][:26] + f"~{k}." + n.rsplit(".", 1)[1])
    used.add(cand)
    return cand


class _Dir:
    def __init__(self, name, path, parent):
        self.name, self.path, self.parent = name, path, parent
        self.dirs, self.files = [], []
        self.lba = self.size = 0
        self.number = 0


def _record(name_b, lba, size, is_dir, t):
    nl = len(name_b)
    ln = 33 + nl + (1 - nl % 2)
    r = bytes((ln, 0)) + _both32(lba) + _both32(size) + _date7(t) + bytes((2 if is_dir else 0, 0, 0)) + _both16(1) + bytes((nl,)) + name_b
    return r + b"\0" * (ln - len(r))


def build(src, out, volume_id="CDROM", progress=None):
    """Write src (a folder) as an ISO 9660 image to out."""
    t = dt.datetime.now()
    root = _Dir(b"\0", src, None)
    order = [root]
    i = 0
    while i < len(order):
        d = order[i]
        i += 1
        used = set()
        for e in sorted(os.scandir(d.path), key=lambda e: e.name.upper()):
            if e.is_dir():
                c = _Dir(iso_name(e.name, True, used).encode(), e.path, d)
                d.dirs.append(c)
                order.append(c)
            elif e.is_file():
                d.files.append((iso_name(e.name, False, used).encode() + b";1", e.path, e.stat().st_size))
    for n, d in enumerate(order, 1):
        d.number = n

    def dir_size(d):
        ents = [(_record(b"\0", 0, 0, True, t)), _record(b"\1", 0, 0, True, t)]
        ents += [_record(c.name, 0, 0, True, t) for c in d.dirs] + [_record(f[0], 0, 0, False, t) for f in d.files]
        used, pos = 0, 0
        for r in ents:
            if pos + len(r) > S:
                used += 1
                pos = 0
            pos += len(r)
        return (used + 1) * S

    def path_table(big):
        out = b""
        for d in order:
            ident = b"\0" if d is root else d.name
            parent = d.parent.number if d.parent else 1
            e = bytes((len(ident), 0)) + (struct.pack(">I", d.lba) if big else struct.pack("<I", d.lba)) + \
                (struct.pack(">H", parent) if big else struct.pack("<H", parent)) + ident
            out += e + (b"\0" if len(ident) % 2 else b"")
        return out

    pt_len = len(path_table(False))
    pt_secs = (pt_len + S - 1) // S
    lba = 18 + 2 * pt_secs
    for d in order:
        d.size = dir_size(d)
        d.lba = lba
        lba += d.size // S
    files = []
    for d in order:
        nf = []
        for name, path, size in d.files:
            nf.append((name, path, size, lba))
            lba += max(1, (size + S - 1) // S) if size else 0
        d.files = nf
        files += nf
    total = lba

    def dir_bytes(d):
        ents = [_record(b"\0", d.lba, d.size, True, t), _record(b"\1", (d.parent or d).lba, (d.parent or d).size, True, t)]
        ents += [_record(c.name, c.lba, c.size, True, t) for c in d.dirs]
        ents += [_record(f[0], f[3] if f[2] else 0, f[2], False, t) for f in d.files]
        buf, cur = b"", b""
        for r in ents:
            if len(cur) + len(r) > S:
                buf += cur.ljust(S, b"\0")
                cur = b""
            cur += r
        buf += cur.ljust(S, b"\0")
        return buf.ljust(d.size, b"\0")

    vid = re.sub(r"[^A-Z0-9_]", "_", volume_id.upper())[:32].ljust(32).encode()
    pvd = bytearray(S)
    pvd[0:8] = b"\x01CD001\x01\x00"
    pvd[8:40] = b" " * 32
    pvd[40:72] = vid
    pvd[80:88] = _both32(total)
    pvd[120:124] = _both16(1)
    pvd[124:128] = _both16(1)
    pvd[128:132] = _both16(S)
    pvd[132:140] = _both32(pt_len)
    pvd[140:144] = struct.pack("<I", 18)
    pvd[148:152] = struct.pack(">I", 18 + pt_secs)
    pvd[156:190] = _record(b"\0", root.lba, root.size, True, t)
    pvd[190:813] = b" " * 623
    pvd[574:606] = b"CD ARCHIVE STATION".ljust(32)
    pvd[813:830] = _date17(t)
    pvd[830:847] = _date17(t)
    pvd[847:864] = b"0" * 16 + b"\0"
    pvd[864:881] = b"0" * 16 + b"\0"
    pvd[881] = 1
    term = b"\xffCD001\x01" + bytes(S - 7)
    with open(out, "xb") as fo:
        fo.write(bytes(16 * S))
        fo.write(bytes(pvd))
        fo.write(term)
        fo.write(path_table(False).ljust(pt_secs * S, b"\0"))
        fo.write(path_table(True).ljust(pt_secs * S, b"\0"))
        for d in order:
            fo.write(dir_bytes(d))
        done = 0
        for name, path, size, flba in files:
            if not size:
                continue
            assert fo.tell() == flba * S, (name, fo.tell(), flba)
            with open(path, "rb") as fi:
                left = size
                while left:
                    b = fi.read(min(left, 1 << 20))
                    fo.write(b)
                    left -= len(b)
            pad = (-size) % S
            if pad:
                fo.write(bytes(pad))
            done += 1
            if progress:
                progress(done, len(files))
    return total
