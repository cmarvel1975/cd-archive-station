"""Direct SCSI/MMC commands to a CD drive: Windows (IOCTL_SCSI_PASS_THROUGH_DIRECT on E:) and Linux
(SG_IO on /dev/sr0; the desktop user may use the drive through the cdrom group or the seat's device access).

Windows' normal read path only hands out the 2048 data bytes of a sector and stops at the end of the
file system. Talking to the drive directly gives the whole raw 2352-byte sector, the drive's per-byte
C2 error flags, every sector of the track (also past the file system), the read speed, and exact
SCSI error codes. No administrator rights are needed for a CD drive on Windows 10/11.
"""
import ctypes
import threading
import ctypes.wintypes as wt
import os
import re
import struct
import time

RAW = 2352
C2_LEN = 294
IOCTL_SCSI_PASS_THROUGH_DIRECT = 0x4D014
IOCTL_DISK_GET_LENGTH_INFO = 0x7405C
IOCTL_STORAGE_QUERY_PROPERTY = 0x2D1400
BUS_TYPES = {1: "scsi", 2: "atapi", 3: "ata", 7: "usb", 10: "sas", 11: "sata", 17: "nvme"}


def bus_from_descriptor(b):
    """STORAGE_DEVICE_DESCRIPTOR (IOCTL_STORAGE_QUERY_PROPERTY, StorageDeviceProperty) -> 'usb', 'sata', ... or None.
    BusType is the DWORD at byte 28."""
    if len(b) < 32:
        return None
    return BUS_TYPES.get(struct.unpack_from("<I", b, 28)[0])


def bus_from_sysfs(path):
    """The resolved /sys/block/srN/device path -> 'usb', 'sata' (libata) or None."""
    parts = path.split("/")
    if any(p.startswith("usb") for p in parts):
        return "usb"
    if any(re.fullmatch(r"ata\d+", p) for p in parts):
        return "sata"
    return None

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
    _k32.OpenThread.restype = wt.HANDLE
    _k32.OpenThread.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    _k32.CancelSynchronousIo.argtypes = [wt.HANDLE]
else:
    _k32 = None

SG_IO = 0x2285
SG_DXFER_NONE, SG_DXFER_TO_DEV, SG_DXFER_FROM_DEV = -1, -2, -3


class _SgIoHdr(ctypes.Structure):
    """struct sg_io_hdr (linux/include/scsi/sg.h); natural alignment matches the kernel's on 64-bit and 32-bit."""
    _fields_ = [("interface_id", ctypes.c_int), ("dxfer_direction", ctypes.c_int), ("cmd_len", ctypes.c_ubyte),
                ("mx_sb_len", ctypes.c_ubyte), ("iovec_count", ctypes.c_ushort), ("dxfer_len", ctypes.c_uint),
                ("dxferp", ctypes.c_void_p), ("cmdp", ctypes.c_void_p), ("sbp", ctypes.c_void_p),
                ("timeout", ctypes.c_uint), ("flags", ctypes.c_uint), ("pack_id", ctypes.c_int),
                ("usr_ptr", ctypes.c_void_p), ("status", ctypes.c_ubyte), ("masked_status", ctypes.c_ubyte),
                ("msg_status", ctypes.c_ubyte), ("sb_len_wr", ctypes.c_ubyte), ("host_status", ctypes.c_ushort),
                ("driver_status", ctypes.c_ushort), ("resid", ctypes.c_int), ("duration", ctypes.c_uint),
                ("info", ctypes.c_uint)]


def parse_sense(sb):
    """(key, asc, ascq) from fixed-format (70h/71h) or descriptor-format (72h/73h) sense data."""
    if len(sb) < 4:
        return None, None, None
    code = sb[0] & 0x7F
    if code in (0x72, 0x73):
        return sb[1] & 0x0F, sb[2], sb[3]
    if len(sb) >= 14:
        return sb[2] & 0x0F, sb[12], sb[13]
    return sb[2] & 0x0F, None, None


HOST_TEXT = {1: "no connection to the drive", 3: "the drive did not answer in time", 5: "the command was aborted",
             7: "the drive's connection failed", 8: "the drive was reset"}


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
    def hung(self):
        return False

    @property
    def medium(self):
        return self.key == 0x03

    @property
    def out_of_range(self):
        return self.key == 0x05 and self.asc == 0x21


class DriveHung(ScsiError):
    """The drive (or its USB bridge) gave no answer at all within the time limit and the command was
    cancelled. Further commands usually hang too until the drive is unplugged and plugged back in."""

    @property
    def hung(self):
        return True


HANG_GRACE_S = 20          # on top of the command's own time limit, which a wedged USB bridge ignores


def with_watchdog(fn, seconds, cancel):
    """fn(), but call cancel() if it has not returned after seconds, and then raise DriveHung."""
    fired = threading.Event()

    def fire():
        fired.set()
        try:
            cancel()
        except Exception:                       # noqa: BLE001  best effort
            pass
    t = threading.Timer(seconds, fire)
    t.daemon = True
    t.start()
    try:
        r = fn()
    except OSError:
        if fired.is_set():
            raise DriveHung(f"The drive stopped answering: no reply in {int(seconds)} s") from None
        raise
    finally:
        t.cancel()
    if fired.is_set():
        raise DriveHung(f"The drive stopped answering: no reply in {int(seconds)} s")
    return r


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
        self.fd = None
        self.h = None
        if _k32 is None:
            self._open_linux(letter)
            return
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

    def _open_linux(self, dev):
        self.letter = dev
        last = None
        for flags in (os.O_RDWR | os.O_NONBLOCK, os.O_RDONLY | os.O_NONBLOCK):   # write access lets SET CD SPEED
            try:                                                                 # and eject through
                self.fd = os.open(dev, flags)
                break
            except OSError as e:
                last = e
        if self.fd is None:
            if last is not None and last.errno == 13:
                raise OSError(13, f"no permission to use {dev}: add yourself to the 'cdrom' group "
                                  f"(sudo usermod -aG cdrom $USER, then sign out and in)")
            raise OSError(getattr(last, "errno", 0), f"cannot open drive {dev}: {last}")
        self.lbuf = ctypes.create_string_buffer(self.BUF)
        self.max_sectors = 24
        self.commands = 0
        self.errors = 0
        self.use_c2 = True
        self.c2_checked = False

    def _cmd_linux(self, cdb, n, timeout, out=None):
        import fcntl
        cb = (ctypes.c_ubyte * 16)(*cdb)
        sense = (ctypes.c_ubyte * 64)()
        h = _SgIoHdr()
        h.interface_id = ord("S")
        if out:
            ctypes.memmove(self.lbuf, out, len(out))
            n = len(out)
        h.dxfer_direction = SG_DXFER_TO_DEV if out else SG_DXFER_FROM_DEV if n else SG_DXFER_NONE
        h.cmd_len = len(cdb)
        h.mx_sb_len = 64
        h.dxfer_len = n
        h.dxferp = ctypes.addressof(self.lbuf) if n else None
        h.cmdp = ctypes.addressof(cb)
        h.sbp = ctypes.addressof(sense)
        h.timeout = int(timeout * 1000)
        self.commands += 1
        try:
            fcntl.ioctl(self.fd, SG_IO, h)
        except OSError as e:
            self.errors += 1
            raise ScsiError(f"Linux refused the drive command ({e.strerror or e})")
        sb = bytes(sense)[:h.sb_len_wr]
        if h.status or (h.driver_status & 0x08 and sb):         # CHECK CONDITION, or the driver has sense data
            self.errors += 1
            key, asc, ascq = parse_sense(sb)
            if key is None:
                raise ScsiError(f"drive status {h.status:02X}")
            raise ScsiError(sense_text(key, asc, ascq or 0), key, asc, ascq)
        if h.host_status:
            self.errors += 1
            raise ScsiError(HOST_TEXT.get(h.host_status, f"host status {h.host_status}"))
        got = max(0, n - h.resid) if n else 0
        return ctypes.string_at(self.lbuf, got) if n and not out else b""

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
            return
        if self.h:
            h, buf, self.h = self.h, self.buf, None
            if getattr(self, "hangs", 0):
                # a command the driver never finished keeps the handle busy: closing it waits until the drive is
                # unplugged (seen live, Blue Shift 21 Dec 2026: the read sat frozen after saving everything).
                # Close it in the background so the read can finish and save its result.
                def release():
                    _k32.CloseHandle(h)
                    _k32.VirtualFree(buf, 0, 0x8000)
                threading.Thread(target=release, name="close-hung-drive", daemon=True).start()
                return
            _k32.CloseHandle(h)
            _k32.VirtualFree(buf, 0, 0x8000)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    # ------------------------------------------------------------------ raw command
    def cmd(self, cdb, n=0, timeout=30, out=None):
        """Send one CDB; returns the data bytes. out: bytes sent to the drive instead (MODE SELECT).
        Raises ScsiError with the drive's sense code."""
        if n > self.BUF or (out and len(out) > self.BUF):
            raise ValueError("transfer too large")
        if self.fd is not None:
            return self._cmd_linux(cdb, n, timeout, out)
        if out:
            ctypes.memmove(self.buf, out, len(out))
            n = len(out)
        s = _SPTDS()
        s.s.Length = ctypes.sizeof(_SPTD)
        s.s.CdbLength = len(cdb)
        s.s.SenseInfoLength = 32
        s.s.DataIn = 0 if out else 1                    # SCSI_IOCTL_DATA_OUT / SCSI_IOCTL_DATA_IN
        s.s.DataTransferLength = n
        s.s.TimeOutValue = timeout
        s.s.DataBuffer = self.buf
        s.s.SenseInfoOffset = _SPTDS.sense.offset
        for i, b in enumerate(cdb):
            s.s.Cdb[i] = b
        got = wt.DWORD()
        self.commands += 1
        if getattr(self, "hangs", 0) >= 2:
            raise DriveHung("The drive is not answering any more: unplug it and plug it back in")
        th = _k32.OpenThread(0x0001, False, _k32.GetCurrentThreadId())     # THREAD_TERMINATE: needed to cancel
        try:
            ok = with_watchdog(lambda: _k32.DeviceIoControl(self.h, IOCTL_SCSI_PASS_THROUGH_DIRECT, ctypes.byref(s),
                                                            ctypes.sizeof(s), ctypes.byref(s), ctypes.sizeof(s),
                                                            ctypes.byref(got), None),
                               timeout + HANG_GRACE_S, cancel=lambda: _k32.CancelSynchronousIo(th))
        except DriveHung:
            self.errors += 1
            self.hangs = getattr(self, "hangs", 0) + 1
            raise
        finally:
            if th:
                _k32.CloseHandle(th)
        if not ok:
            self.errors += 1
            err = ctypes.get_last_error()
            raise ScsiError(f"Windows refused the drive command (error {err})")
        if s.s.ScsiStatus:
            self.errors += 1
            sn = bytes(s.sense)
            key, asc, ascq = sn[2] & 0x0F, sn[12], sn[13]
            raise ScsiError(sense_text(key, asc, ascq), key, asc, ascq)
        return ctypes.string_at(self.buf, s.s.DataTransferLength) if n and not out else b""

    # ------------------------------------------------------------------ read retries (error recovery page)
    def _page01(self, pc):
        """Mode page 01h (Read/Write Error Recovery) as (header8, page bytes); pc 0 current, 1 changeable, 2 default."""
        b = self.cmd([0x5A, 0, (pc << 6) | 0x01, 0, 0, 0, 0, 0, 64, 0], 64)
        bd = (b[6] << 8) | b[7]
        p = b[8 + bd:]
        if len(p) < 4 or p[0] & 0x3F != 0x01:
            raise ScsiError("no error recovery page")
        return b[:8], bytes(p[:p[1] + 2])

    def read_retries(self):
        """(current, default, can_change) read retry count of the drive's error recovery page, or None."""
        try:
            _, cur = self._page01(0)
            _, chg = self._page01(1)
            _, dft = self._page01(2)
        except (ScsiError, ValueError):
            return None
        return cur[3], dft[3], bool(chg[3])

    def set_read_retries(self, count):
        """Set the read retry count (byte 3 of page 01h) for this power cycle only (PF=1, SP=0: never saved).
        Returns the previous count, or None when the drive has no such page or will not change it."""
        try:
            hdr, cur = self._page01(0)
            _, chg = self._page01(1)
        except (ScsiError, ValueError):
            return None
        if not chg[3] or cur[3] == count:
            return cur[3] if chg[3] else None
        page = bytearray(cur)
        page[0] &= 0x3F                                  # PS bit is reserved in MODE SELECT
        page[3] = count & chg[3] | cur[3] & ~chg[3] & 0xFF
        data = bytes(8) + bytes(page)                    # header: mode data length and block descriptor length 0
        try:
            self.cmd([0x55, 0x10, 0, 0, 0, 0, 0, (len(data) >> 8) & 255, len(data) & 255, 0], out=data)
        except ScsiError:
            return None
        return cur[3]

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
            out.append({"n": e[2], "data": bool(e[1] & 0x04), "lba": struct.unpack(">i", e[4:8])[0], "ctrl": e[1] & 0x0F})
        return out

    def sessions(self):
        try:
            d = self.cmd([0x43, 0, 1, 0, 0, 0, 0, 0, 12, 0], 12)
            return d[3]
        except ScsiError:
            return 1

    def last_session(self):
        """(number of sessions, first track number of the last session); (1, 1) when the drive will not say."""
        try:
            d = self.cmd([0x43, 0, 1, 0, 0, 0, 0, 0, 12, 0], 12)
            return max(1, d[3]), d[6] or 1
        except ScsiError:
            return 1, 1
    def mcn(self):
        """The disc's Media Catalog Number (the UPC/EAN barcode printed on the box) from the Q sub-channel, or ''."""
        try:
            d = self.cmd([0x42, 0, 0x40, 0x02, 0, 0, 0, 0, 24, 0], 24, timeout=15)
        except ScsiError:
            return ""
        if len(d) < 22 or not d[8] & 0x80:
            return ""
        v = d[9:22].decode("ascii", "replace").strip("\0 ")
        return v if v.isdigit() and v.strip("0") else ""

    def isrc(self, track):
        """A music track's ISRC (International Standard Recording Code), or ''. The drive has to look at the track."""
        try:
            d = self.cmd([0x42, 0, 0x40, 0x03, 0, 0, track & 255, 0, 24, 0], 24, timeout=15)
        except ScsiError:
            return ""
        if len(d) < 21 or not d[8] & 0x80:
            return ""
        v = d[9:21].decode("ascii", "replace").strip("\0 ")
        return v if len(v) == 12 and v.isalnum() else ""

    def cd_text(self):
        """CD-Text (album/track titles and performers written by the disc's maker), raw 18-byte packs, or b''."""
        try:
            d = self.cmd([0x43, 0, 0x05, 0, 0, 0, 0, 0xFF, 0xFC, 0], 0xFFFC, timeout=15)
        except ScsiError:
            return b""
        n = struct.unpack(">H", d[:2])[0] + 2 if len(d) >= 4 else 0
        return d[4:min(n, len(d))]

    def caps(self):
        """Capabilities page (MODE SENSE 2A): C2 pointers, accurate audio, max/current read speed."""
        try:
            d = self.cmd([0x5A, 0, 0x2A, 0, 0, 0, 0, 0, 255, 0], 255)
        except ScsiError:
            return {}
        p = d[8:]
        return {"c2_pointers": bool(p[5] & 0x10), "cdda_accurate": bool(p[5] & 0x02), "cdda": bool(p[5] & 0x01),
                "max_kbs": struct.unpack(">H", p[8:10])[0], "cur_kbs": struct.unpack(">H", p[14:16])[0],
                "buffer_kb": struct.unpack(">H", p[12:14])[0] if len(p) >= 14 else 0}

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

    def read_q(self, lba, count):
        """READ CD with the formatted Q sub-channel (selection 010b): 16 bytes of Q for each of count sectors
        (track, index, times, flags; see subq.py). Any sector type; raises ScsiError if the drive refuses."""
        per = RAW + 16
        cdb = [0xBE, 0, (lba >> 24) & 255, (lba >> 16) & 255, (lba >> 8) & 255, lba & 255,
               (count >> 16) & 255, (count >> 8) & 255, count & 255, 0xF8, 0x02, 0]
        d = self.cmd(cdb, count * per, timeout=30)
        if len(d) < count * per:
            raise ScsiError("short read")
        return [d[i * per + RAW:(i + 1) * per] for i in range(count)]

    def read_user(self, lba, count, timeout=60):
        """READ(10): 2048-byte user data sectors (any data sector, also past the file system)."""
        return self.cmd([0x28, 0, (lba >> 24) & 255, (lba >> 16) & 255, (lba >> 8) & 255, lba & 255, 0,
                         (count >> 8) & 255, count & 255, 0], count * 2048, timeout=timeout)

    def flush_cache(self, lba):
        """READ(12) with Force Unit Access and length 0: tells the drive to drop what it cached around lba, so
        the next read really comes from the disc (what redumper and DiscImageCreator do before every retry)."""
        if getattr(self, "fua_off", False):
            return False
        t0 = time.time()
        try:
            self.cmd([0xA8, 0x08, (lba >> 24) & 255, (lba >> 16) & 255, (lba >> 8) & 255, lba & 255, 0, 0, 0, 0, 0, 0], 0,
                     timeout=10)
            ok = True
        except ScsiError as e:
            ok = False
            if e.key == 0x05:                       # the drive doesn't know the command: don't ask again
                self.fua_off = True
        if time.time() - t0 > 2:                    # slow on this drive: the far read alone will have to do
            self.fua_off = True
        return ok

    def bust_cache(self, lba, total):
        """Make the next read of lba come from the disc, not the drive's memory: drop the cache (FUA), and for
        drives that ignore that, read one sector far away too. Re-reads are only worth comparing when fresh."""
        self.flush_cache(lba)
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

    def bus(self):
        """How the drive is connected: 'usb', 'sata', 'atapi', ... or None when the system won't say."""
        if self.fd is not None:
            try:
                return bus_from_sysfs(os.path.realpath(f"/sys/block/{os.path.basename(self.letter)}/device"))
            except OSError:
                return None
        q = ctypes.create_string_buffer(struct.pack("<II", 0, 0) + bytes(4))   # StorageDeviceProperty, standard query
        out = ctypes.create_string_buffer(1024)
        got = wt.DWORD()
        if _k32.DeviceIoControl(self.h, IOCTL_STORAGE_QUERY_PROPERTY, q, 12, out, 1024, ctypes.byref(got), None):
            return bus_from_descriptor(out.raw[:got.value])
        return None

    def length_windows(self):
        if self.fd is not None:
            return None
        lb = ctypes.create_string_buffer(8)
        got = wt.DWORD()
        if _k32.DeviceIoControl(self.h, IOCTL_DISK_GET_LENGTH_INFO, None, 0, lb, 8, ctypes.byref(got), None):
            return struct.unpack("<q", lb.raw)[0] // 2048
        return None


CD_TEXT_KINDS = {0x80: "title", 0x81: "performer", 0x82: "songwriter", 0x83: "composer", 0x84: "arranger",
                 0x85: "message", 0x8E: "upc_isrc"}


def parse_cd_text(packs):
    """{'album': {kind: text}, 'tracks': {n: {kind: text}}} from CD-Text packs (first language block, one-byte
    characters only). Each pack carries 12 characters; texts run on across packs, separated by NUL, the first
    one belonging to the pack's track number (0 = the album)."""
    out = {"album": {}, "tracks": {}}
    buf = {}
    for o in range(0, len(packs) - 17, 18):
        p = packs[o:o + 18]
        kind, trk, block = p[0], p[1] & 0x7F, (p[3] >> 4) & 7
        if kind not in CD_TEXT_KINDS or block or p[3] & 0x80:
            continue
        if kind not in buf:
            buf[kind] = [trk, bytearray()]
        buf[kind][1] += p[4:16]
    for kind, (first, text) in buf.items():
        name = CD_TEXT_KINDS[kind]
        for i, part in enumerate(bytes(text).split(b"\0")):
            t = part.decode("latin-1").strip()
            if not t or t == "\t":
                continue
            n = first + i
            (out["album"] if n == 0 else out["tracks"].setdefault(n, {}))[name] = t
    return out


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
