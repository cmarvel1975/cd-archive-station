"""Direct SCSI/MMC commands to a CD drive on Windows (IOCTL_SCSI_PASS_THROUGH_DIRECT).

Windows' normal read path only hands out the 2048 data bytes of a sector and stops at the end of the
file system. Talking to the drive directly gives the whole raw 2352-byte sector, the drive's per-byte
C2 error flags, every sector of the track (also past the file system), the read speed, and exact
SCSI error codes. No administrator rights are needed for a CD drive on Windows 10/11.
"""
import ctypes
import ctypes.wintypes as wt
import os
import struct
import time

RAW = 2352
C2_LEN = 294
IOCTL_SCSI_PASS_THROUGH_DIRECT = 0x4D014
IOCTL_DISK_GET_LENGTH_INFO = 0x7405C

SENSE_TEXT = {
    (0x02, 0x04): "drive not ready (spinning up)",
    (0x02, 0x3A): "no disc in the drive",
    (0x03, 0x02): "no seek complete",
    (0x03, 0x06): "no reference position found",
    (0x03, 0x11): "unrecovered read error",
    (0x03, 0x15): "positioning error",
    (0x03, 0x57): "unable to recover table of contents",
    (0x04, 0x00): "drive hardware error",
    (0x04, 0x08): "drive communication failure",
    (0x05, 0x21): "address out of range",
    (0x05, 0x24): "invalid command field",
    (0x05, 0x64): "illegal mode for this track",
    (0x06, 0x28): "disc changed",
    (0x06, 0x29): "drive was reset",
    (0x0B, 0x00): "command aborted",
}

if os.name == "nt":
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.CreateFileW.restype = wt.HANDLE
    _k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
    _k32.VirtualAlloc.restype = ctypes.c_void_p
    _k32.VirtualAlloc.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wt.DWORD, wt.DWORD]
    _k32.VirtualFree.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wt.DWORD]
    _k32.DeviceIoControl.argtypes = [wt.HANDLE, wt.DWORD, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p, wt.DWORD,
                                     ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
    _k32.CloseHandle.argtypes = [wt.HANDLE]
else:
    _k32 = None


class _SPTD(ctypes.Structure):
    _fields_ = [("Length", ctypes.c_ushort), ("ScsiStatus", ctypes.c_ubyte), ("PathId", ctypes.c_ubyte),
                ("TargetId", ctypes.c_ubyte), ("Lun", ctypes.c_ubyte), ("CdbLength", ctypes.c_ubyte),
                ("SenseInfoLength", ctypes.c_ubyte), ("DataIn", ctypes.c_ubyte), ("DataTransferLength", ctypes.c_ulong),
                ("TimeOutValue", ctypes.c_ulong), ("DataBuffer", ctypes.c_void_p), ("SenseInfoOffset", ctypes.c_ulong),
                ("Cdb", ctypes.c_ubyte * 16)]


class _SPTDS(ctypes.Structure):
    _fields_ = [("s", _SPTD), ("pad", ctypes.c_ulong), ("sense", ctypes.c_ubyte * 32)]


class ScsiError(OSError):
    def __init__(self, msg, key=None, asc=None, ascq=None):
        super().__init__(msg)
        self.key, self.asc, self.ascq = key, asc, ascq

    @property
    def medium(self):
        return self.key == 0x03

    @property
    def out_of_range(self):
        return self.key == 0x05 and self.asc == 0x21


SENSE_TEXT_Q = {
    (0x02, 0x3A, 0x01): "no disc in the drive (tray closed)",
    (0x02, 0x3A, 0x02): "no disc: the drive's tray is open",
}


def sense_text(key, asc, ascq=0):
    return (SENSE_TEXT_Q.get((key, asc, ascq)) or SENSE_TEXT.get((key, asc))
            or f"sense {key:02X}/{asc:02X}/{ascq:02X}")


def tray_from_sense(key, asc, ascq=0):
    """'open' (tray out), 'empty' (no disc), 'starting' (disc spinning up) or None (some other problem)."""
    if key == 0x02 and asc == 0x3A:
        return "open" if ascq == 0x02 else "empty"
    if key == 0x02 and asc == 0x04:
        return "starting"
    return None


def tray_state(letter):
    """Ask the drive itself (TEST UNIT READY) why no disc can be read. 'ready', 'open', 'empty',
    'starting' or None when the drive can't be asked. Slim USB drives can't pull their tray in, so
    'open' is common right after the app ejects a disc."""
    try:
        with Drive(letter) as d:
            try:
                d.cmd([0, 0, 0, 0, 0, 0], timeout=5)
                return "ready"
            except ScsiError as e:
                return tray_from_sense(e.key, e.asc, e.ascq)
    except OSError:
        return None


class Drive:
    """One open CD drive. Use as a context manager."""

    BUF = 1 << 20

    def __init__(self, letter):
        if _k32 is None:
            raise OSError("direct drive access needs Windows")
        self.letter = letter.rstrip("\\").upper()
        path = "\\\\.\\" + self.letter
        invalid = ctypes.c_void_p(-1).value
        h = _k32.CreateFileW(path, 0xC0000000, 3, None, 3, 0, None)
        if not h or h == invalid:
            h = _k32.CreateFileW(path, 0x80000000, 3, None, 3, 0, None)
        if not h or h == invalid:
            raise OSError(ctypes.get_last_error(), f"cannot open drive {self.letter}")
        self.h = h
        self.buf = _k32.VirtualAlloc(None, self.BUF, 0x3000, 4)   # page aligned: fine for any adapter
        self.max_sectors = 24        # 24 x (2352+294) = 63.5 KB: below the 64 KB limit of USB bridges
        self.commands = 0
        self.errors = 0
        self.use_c2 = True           # turned off for drives that refuse C2 error pointers
        self.c2_checked = False

    def close(self):
        if self.h:
            _k32.CloseHandle(self.h)
            _k32.VirtualFree(self.buf, 0, 0x8000)
            self.h = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    # ------------------------------------------------------------------ raw command
    def cmd(self, cdb, n=0, timeout=30):
        """Send one CDB; returns the data bytes. Raises ScsiError with the drive's sense code."""
        if n > self.BUF:
            raise ValueError("transfer too large")
        s = _SPTDS()
        s.s.Length = ctypes.sizeof(_SPTD)
        s.s.CdbLength = len(cdb)
        s.s.SenseInfoLength = 32
        s.s.DataIn = 1
        s.s.DataTransferLength = n
        s.s.TimeOutValue = timeout
        s.s.DataBuffer = self.buf
        s.s.SenseInfoOffset = _SPTDS.sense.offset
        for i, b in enumerate(cdb):
            s.s.Cdb[i] = b
        got = wt.DWORD()
        self.commands += 1
        ok = _k32.DeviceIoControl(self.h, IOCTL_SCSI_PASS_THROUGH_DIRECT, ctypes.byref(s), ctypes.sizeof(s),
                                  ctypes.byref(s), ctypes.sizeof(s), ctypes.byref(got), None)
        if not ok:
            self.errors += 1
            err = ctypes.get_last_error()
            raise ScsiError(f"Windows refused the drive command (error {err})")
        if s.s.ScsiStatus:
            self.errors += 1
            sn = bytes(s.sense)
            key, asc, ascq = sn[2] & 0x0F, sn[12], sn[13]
            raise ScsiError(sense_text(key, asc, ascq), key, asc, ascq)
        return ctypes.string_at(self.buf, s.s.DataTransferLength) if n else b""

    # ------------------------------------------------------------------ information
    def inquiry(self):
        d = self.cmd([0x12, 0, 0, 0, 96, 0], 96)
        return {"vendor": d[8:16].decode("ascii", "replace").strip(), "product": d[16:32].decode("ascii", "replace").strip(),
                "firmware": d[32:36].decode("ascii", "replace").strip()}

    def ready(self):
        try:
            self.cmd([0, 0, 0, 0, 0, 0])
            return True
        except ScsiError:
            return False

    def capacity(self):
        d = self.cmd([0x25] + [0] * 9, 8)
        return struct.unpack(">I", d[:4])[0] + 1

    def toc(self):
        """[{'n': track, 'data': bool, 'lba': start}, ..., {'n': 0xAA, ...lead-out}]"""
        d = self.cmd([0x43, 0, 0, 0, 0, 0, 1, 0x03, 0x24, 0], 804)
        ln = struct.unpack(">H", d[:2])[0] + 2
        out = []
        for o in range(4, min(ln, len(d)), 8):
            e = d[o:o + 8]
            out.append({"n": e[2], "data": bool(e[1] & 0x04), "lba": struct.unpack(">i", e[4:8])[0]})
        return out

    def sessions(self):
        try:
            d = self.cmd([0x43, 0, 1, 0, 0, 0, 0, 0, 12, 0], 12)
            return d[3]
        except ScsiError:
            return 1

    def caps(self):
        """Capabilities page (MODE SENSE 2A): C2 pointers, accurate audio, max/current read speed."""
        try:
            d = self.cmd([0x5A, 0, 0x2A, 0, 0, 0, 0, 0, 255, 0], 255)
        except ScsiError:
            return {}
        p = d[8:]
        return {"c2_pointers": bool(p[5] & 0x10), "cdda_accurate": bool(p[5] & 0x02), "cdda": bool(p[5] & 0x01),
                "max_kbs": struct.unpack(">H", p[8:10])[0], "cur_kbs": struct.unpack(">H", p[14:16])[0]}

    def set_speed(self, x=None):
        """x = 1, 4, 8 ... (CD speed) or None for maximum. Drives round to a speed they support."""
        kbs = 0xFFFF if not x else int(176.4 * x)
        try:
            self.cmd([0xBB, 0, (kbs >> 8) & 255, kbs & 255, 0xFF, 0xFF, 0, 0, 0, 0, 0, 0])
            return True
        except ScsiError:
            return False

    # ------------------------------------------------------------------ reading
    def read_cd(self, lba, count, c2=True, audio=False):
        """READ CD: count raw sectors. Returns [(raw2352, c2_294_or_None)]. audio=True reads CD-DA.

        A drive that rejects the C2 field (ILLEGAL REQUEST on the first C2 read) is switched to plain raw
        reads for the rest of the session: every data sector is still proven by its EDC."""
        c2 = c2 and self.use_c2
        if c2 and not self.c2_checked:
            try:
                r = self._read_cd(lba, count, True, audio)
                self.c2_checked = True
                return r
            except ScsiError as e:
                if e.key != 0x05 or e.out_of_range:
                    raise
                self.use_c2, self.c2_checked = False, True
                c2 = False
        return self._read_cd(lba, count, c2, audio)

    def _read_cd(self, lba, count, c2, audio):
        flags = (0x10 if audio else 0xF8) | (0x02 if c2 else 0)
        per = RAW + (C2_LEN if c2 else 0)
        cdb = [0xBE, 0x04 if audio else 0, (lba >> 24) & 255, (lba >> 16) & 255, (lba >> 8) & 255, lba & 255,
               (count >> 16) & 255, (count >> 8) & 255, count & 255, flags, 0, 0]
        d = self.cmd(cdb, count * per, timeout=60)
        if len(d) < count * per:
            raise ScsiError("short read")
        return [(d[i * per:i * per + RAW], d[i * per + RAW:(i + 1) * per] if c2 else None) for i in range(count)]

    def read_user(self, lba, count, timeout=60):
        """READ(10): 2048-byte user data sectors (any data sector, also past the file system)."""
        return self.cmd([0x28, 0, (lba >> 24) & 255, (lba >> 16) & 255, (lba >> 8) & 255, lba & 255, 0,
                         (count >> 8) & 255, count & 255, 0], count * 2048, timeout=timeout)

    def bust_cache(self, lba, total):
        """Read one sector far away so the next read comes from the disc, not the drive's memory."""
        far = (lba + total // 2) % max(total, 1)
        try:
            self.read_cd(far, 1, c2=False)
        except ScsiError:
            pass

    def eject(self):
        try:
            self.cmd([0x1E, 0, 0, 0, 0, 0])          # allow removal
            self.cmd([0x1B, 0, 0, 0, 0x02, 0])       # eject
            return True
        except ScsiError:
            return False

    def length_windows(self):
        lb = ctypes.create_string_buffer(8)
        got = wt.DWORD()
        if _k32.DeviceIoControl(self.h, IOCTL_DISK_GET_LENGTH_INFO, None, 0, lb, 8, ctypes.byref(got), None):
            return struct.unpack("<q", lb.raw)[0] // 2048
        return None


def c2_count(c2):
    """Number of flagged bytes in a 294-byte C2 bitmap."""
    return sum(bin(b).count("1") for b in c2) if c2 else 0


def probe(letter):
    """Everything the app needs to plan a read, in one dict (for logs and the interface)."""
    t0 = time.time()
    with Drive(letter) as d:
        info = d.inquiry()
        info.update(d.caps())
        info["toc"] = d.toc()
        info["capacity"] = d.capacity()
        info["sessions"] = d.sessions()
        info["windows_length"] = d.length_windows()
    info["probe_seconds"] = round(time.time() - t0, 2)
    return info
