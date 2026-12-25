"""Optional, user-supplied libdvdcss runtime binding.

No libdvdcss binary is shipped or downloaded by CD Archive Station.  The caller
must supply a DVD device and absolute logical sector offsets for the requested
file extents; this module deliberately never guesses offsets from file byte
positions (those are not DVD LBAs).
"""
from __future__ import annotations

import ctypes
import ctypes.util
import os
import plistlib
import subprocess
import sys

SECTOR_SIZE = 2048
DVDCSS_SEEK_MPEG = 1 << 0
DVDCSS_SEEK_KEY = 1 << 1
DVDCSS_READ_DECRYPT = 1 << 0


class LibraryNotFound(RuntimeError):
    pass


class DvdCssError(RuntimeError):
    pass


def library_names(platform=None):
    platform = platform or sys.platform
    if platform == "win32" or platform.startswith("win"):
        return ("libdvdcss-2.dll",)
    if platform == "darwin":
        return ("libdvdcss.2.dylib",)
    return ("libdvdcss.so.2",)


def search_candidates(explicit_path=None, app_dir=None, helper_dir=None, platform=None, path=None):
    """Return candidates in the documented priority order, without duplicates."""
    platform = platform or sys.platform
    names = library_names(platform)
    candidates = []
    explicit_path = explicit_path or os.environ.get("CDAS_LIBDVDCSS") or os.environ.get("LIBDVDCSS_PATH")
    if explicit_path:
        candidates.append(os.path.abspath(os.path.expanduser(explicit_path)))
    app_dir = app_dir or os.path.dirname(os.path.abspath(sys.argv[0]))
    helper_dir = helper_dir or os.path.join(app_dir, "tools")
    for directory in (app_dir, helper_dir):
        candidates.extend(os.path.join(directory, name) for name in names)
    if platform == "darwin":
        candidates.extend(os.path.join(d, names[0]) for d in ("/opt/homebrew/lib", "/usr/local/lib"))
    search_path = os.environ.get("PATH", "") if path is None else path
    for directory in search_path.split(os.pathsep):
        if directory:
            candidates.extend(os.path.join(directory, name) for name in names)
    if not platform.startswith("win"):
        # Also consult the platform dynamic-loader cache (ldconfig / dyld), not just PATH.
        candidates.append(ctypes.util.find_library("dvdcss") or names[0])
    out, seen = [], set()
    for candidate in candidates:
        key = os.path.normcase(os.path.abspath(candidate))
        if key not in seen:
            seen.add(key)
            out.append(candidate)
    return out


def _load_library(path, loader=None):
    loader = loader or ctypes.CDLL
    lib = loader(path)
    required = ("dvdcss_open", "dvdcss_seek", "dvdcss_read", "dvdcss_close")
    missing = [name for name in required if not hasattr(lib, name)]
    if missing:
        raise DvdCssError("libdvdcss is missing required exports: " + ", ".join(missing))
    lib.dvdcss_open.argtypes = [ctypes.c_char_p]
    lib.dvdcss_open.restype = ctypes.c_void_p
    lib.dvdcss_seek.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
    lib.dvdcss_seek.restype = ctypes.c_int
    lib.dvdcss_read.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
    lib.dvdcss_read.restype = ctypes.c_int
    lib.dvdcss_close.argtypes = [ctypes.c_void_p]
    lib.dvdcss_close.restype = None
    if hasattr(lib, "dvdcss_error"):
        lib.dvdcss_error.argtypes = [ctypes.c_void_p]
        lib.dvdcss_error.restype = ctypes.c_char_p
    return lib


def load_library(explicit_path=None, app_dir=None, helper_dir=None, platform=None,
                 path=None, loader=None, exists=os.path.isfile):
    """Load the first available candidate. An explicit path is tried before all defaults."""
    candidates = search_candidates(explicit_path, app_dir, helper_dir, platform, path)
    errors = []
    for candidate in candidates:
        # A bare soname is resolved by the operating system loader and need not be a filesystem path.
        bare_soname = not os.path.isabs(candidate) and os.path.dirname(candidate) == ""
        if not bare_soname and not exists(candidate):
            continue
        try:
            return _load_library(candidate, loader), candidate
        except (OSError, AttributeError, DvdCssError) as exc:
            errors.append(f"{candidate}: {exc}")
    name = library_names(platform)[0]
    if (platform or sys.platform).startswith("win"):
        hint = "Place libdvdcss-2.dll beside CD Archive Station (or the executable), in its tools folder, or on PATH."
    elif (platform or sys.platform) == "darwin":
        hint = "Install libdvdcss with 'brew install libdvdcss' or set CDAS_LIBDVDCSS to its full path."
    else:
        hint = "Install libdvdcss (Debian/Ubuntu: libdvd-pkg) or set CDAS_LIBDVDCSS to its full path."
    detail = (" Load errors: " + "; ".join(errors)) if errors else ""
    raise LibraryNotFound(f"Optional libdvdcss library {name} was not found. {hint}{detail}")


def apply_environment(method=None, cache=None, verbose=None, environ=None):
    """Apply only explicitly supplied DVDCSS controls; leave inherited values intact otherwise."""
    env = os.environ if environ is None else environ
    if method is not None:
        if method not in ("key", "disc", "title"):
            raise ValueError("DVDCSS_METHOD must be key, disc, or title.")
        env["DVDCSS_METHOD"] = method
    if cache is not None:
        env["DVDCSS_CACHE"] = str(cache)
    if verbose is not None:
        env["DVDCSS_VERBOSE"] = str(int(verbose))


class DvdCss:
    def __init__(self, device, library=None, library_path=None, method=None, cache=None, verbose=None):
        self.device = os.fsencode(device)
        self.library = library
        self.library_path = library_path
        self.method, self.cache, self.verbose = method, cache, verbose
        self.handle = None

    def __enter__(self):
        if self.library is None:
            self.library, self.library_path = load_library(self.library_path)
        apply_environment(self.method, self.cache, self.verbose)
        self.handle = self.library.dvdcss_open(self.device)
        if not self.handle:
            raise DvdCssError(self.error("libdvdcss could not open the DVD device."))
        return self

    def error(self, fallback="libdvdcss operation failed"):
        fn = getattr(self.library, "dvdcss_error", None) if self.library else None
        if fn and self.handle:
            try:
                value = fn(self.handle)
                if value:
                    return value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)
            except Exception:
                pass
        return fallback

    def seek(self, sector, key=True, mpeg=False):
        if int(sector) < 0:
            raise ValueError("DVD sector offset cannot be negative.")
        flags = (DVDCSS_SEEK_KEY if key else 0) | (DVDCSS_SEEK_MPEG if mpeg else 0)
        result = self.library.dvdcss_seek(self.handle, int(sector), flags)
        if result < 0:
            raise DvdCssError(self.error(f"Could not seek to DVD sector {sector}."))
        return result

    def read(self, byte_count, decrypt=True):
        if byte_count < 0 or byte_count % SECTOR_SIZE:
            raise ValueError("libdvdcss reads must be a non-negative multiple of 2048 bytes.")
        if not byte_count:
            return b""
        blocks = byte_count // SECTOR_SIZE
        buf = ctypes.create_string_buffer(byte_count)
        flags = DVDCSS_READ_DECRYPT if decrypt else 0
        count = self.library.dvdcss_read(self.handle, buf, blocks, flags)
        if count < 0:
            raise DvdCssError(self.error("Could not read DVD sectors."))
        if count != blocks:
            raise DvdCssError(f"Short libdvdcss read: {count} of {blocks} sectors.")
        return buf.raw[:byte_count]

    def copy_extent(self, start_sector, byte_count, destination, decrypt=True, chunk_sectors=256):
        """Copy one contiguous file extent, with sector-aligned reads and a new destination."""
        if byte_count < 0 or byte_count % SECTOR_SIZE:
            raise ValueError("DVD file extents must be a multiple of 2048 bytes.")
        if os.path.exists(destination):
            raise FileExistsError(destination)
        os.makedirs(os.path.dirname(os.path.abspath(destination)), exist_ok=True)
        self.seek(start_sector, key=True, mpeg=True)
        remaining = byte_count
        with open(destination, "xb") as out:
            while remaining:
                size = min(remaining, chunk_sectors * SECTOR_SIZE)
                out.write(self.read(size, decrypt=decrypt))
                remaining -= size
        return destination

    def __exit__(self, exc_type, exc, tb):
        if self.handle:
            self.library.dvdcss_close(self.handle)
            self.handle = None
        return False


def device_for_source(source):
    """Resolve a mounted DVD path to its block device, or a Windows drive to \\.\\X:."""
    source = os.path.abspath(source)
    if os.name == "nt":
        drive = os.path.splitdrive(source)[0]
        if not drive:
            raise DvdCssError("The DVD source is not on a drive letter.")
        return "\\\\.\\" + drive
    if sys.platform == "darwin":
        try:
            raw = subprocess.check_output(["/usr/sbin/diskutil", "info", "-plist", source],
                                          stderr=subprocess.DEVNULL)
            info = plistlib.loads(raw)
            whole = info.get("ParentWholeDisk")
            if not whole:
                identifier = info.get("DeviceIdentifier", "")
                import re
                whole = re.sub(r"s[0-9]+$", "", identifier)
            if not whole:
                raise ValueError("diskutil did not report a parent disk")
            return "/dev/r" + str(whole)
        except Exception as exc:
            raise DvdCssError(f"Could not resolve the raw DVD device for {source}: {exc}") from exc
    target = os.path.realpath(source)
    best = None
    try:
        with open("/proc/mounts", encoding="utf-8") as mounts:
            for line in mounts:
                fields = line.split()
                if len(fields) < 2:
                    continue
                mount = fields[1].replace("\\040", " ").replace("\\011", "\t")
                if target == mount or target.startswith(mount.rstrip("/") + "/"):
                    if best is None or len(mount) > len(best[0]):
                        best = (mount, fields[0])
    except OSError:
        pass
    if not best or not best[1].startswith("/dev/"):
        raise DvdCssError(f"Could not resolve the mounted DVD device for {source}.")
    return best[1]


def file_extents(path):
    """Return [(logical_byte_offset, absolute_disc_sector, byte_length)] for a DVD file.

    FIEMAP provides physical extents on Linux. Windows uses FSCTL_GET_RETRIEVAL_POINTERS
    against the optical volume. The returned offsets are validated for 2048-byte alignment.
    """
    if os.name == "nt":
        return _windows_file_extents(path)
    if sys.platform == "darwin":
        return _macos_file_extents(path)
    import fcntl
    import struct
    # struct fiemap (32 bytes) followed by room for 128 struct fiemap_extent records (56 bytes).
    count = 128
    header = struct.pack("=QQIIII", 0, 0xFFFFFFFFFFFFFFFF, 0, 0, count, 0)
    request = bytearray(header + b"\0" * (count * 56))
    fd = os.open(path, os.O_RDONLY)
    try:
        fcntl.ioctl(fd, 0xC020660B, request, True)  # FS_IOC_FIEMAP
    except OSError as exc:
        raise DvdCssError(f"Could not map DVD file sectors for {path}: {exc}") from exc
    finally:
        os.close(fd)
    _, _, _, mapped, _, _ = struct.unpack_from("=QQIIII", request, 0)
    size = os.path.getsize(path)
    extents = []
    for i in range(mapped):
        offset = 32 + i * 56
        logical, physical, length = struct.unpack_from("=QQQ", request, offset)
        flags = struct.unpack_from("=I", request, offset + 40)[0]
        # Unknown, delayed, encoded, encrypted, inline, tail-packed or unwritten extents
        # cannot safely be treated as physical DVD sectors.
        if flags & (0x0002 | 0x0004 | 0x0008 | 0x0080 | 0x0100 | 0x0200 | 0x0400 | 0x0800):
            raise DvdCssError(f"DVD filesystem did not provide a stable physical sector map: {path}")
        if physical % SECTOR_SIZE or logical % SECTOR_SIZE or length % SECTOR_SIZE:
            raise DvdCssError(f"DVD file extent is not 2048-byte aligned: {path}")
        extents.append((logical, physical // SECTOR_SIZE, length))
    _validate_extents(path, size, extents)
    return extents


def _macos_file_extents(path):
    """Use macOS F_LOG2PHYS_EXT to map file offsets to physical DVD-device offsets."""
    import fcntl
    import struct
    command = 65  # F_LOG2PHYS_EXT
    size = os.path.getsize(path)
    fd = os.open(path, os.O_RDONLY)
    extents, logical = [], 0
    try:
        while logical < size:
            request = struct.pack("=IIqq", 0, 0, 0, logical)
            try:
                result = fcntl.fcntl(fd, command, request)
            except OSError as exc:
                raise DvdCssError(f"Could not map DVD file sectors for {path}: {exc}") from exc
            flags, contiguous, physical, _ = struct.unpack("=IIqq", result[:24])
            if contiguous <= 0 or physical < 0:
                raise DvdCssError(f"macOS did not provide a stable physical sector map for {path}.")
            length = min(contiguous, size - logical)
            if physical % SECTOR_SIZE or logical % SECTOR_SIZE or length % SECTOR_SIZE:
                raise DvdCssError(f"DVD file extent is not 2048-byte aligned: {path}")
            extents.append((logical, physical // SECTOR_SIZE, length))
            logical += length
    finally:
        os.close(fd)
    _validate_extents(path, size, extents)
    return extents


def _validate_extents(path, size, extents):
    if not extents:
        raise DvdCssError(f"No physical DVD sectors were found for {path}.")
    cursor = 0
    for logical, sector, length in sorted(extents):
        if logical != cursor or sector < 0 or length <= 0:
            raise DvdCssError(f"DVD file sectors are fragmented with an unmapped gap: {path}")
        cursor += length
    if cursor != size:
        raise DvdCssError(f"DVD file sector map covers {cursor} of {size} bytes: {path}")


def _windows_file_extents(path):
    """Map a Windows optical-volume file's VCN/LCN runs to 2048-byte DVD sectors."""
    from ctypes import wintypes as w
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p, w.DWORD, w.DWORD, w.HANDLE]
    k.CreateFileW.restype = w.HANDLE
    k.CloseHandle.argtypes = [w.HANDLE]
    k.CloseHandle.restype = w.BOOL
    k.GetDiskFreeSpaceW.argtypes = [w.LPCWSTR, ctypes.POINTER(w.DWORD), ctypes.POINTER(w.DWORD),
                                    ctypes.POINTER(w.DWORD), ctypes.POINTER(w.DWORD)]
    k.GetDiskFreeSpaceW.restype = w.BOOL
    k.DeviceIoControl.argtypes = [w.HANDLE, w.DWORD, ctypes.c_void_p, w.DWORD, ctypes.c_void_p,
                                  w.DWORD, ctypes.POINTER(w.DWORD), ctypes.c_void_p]
    k.DeviceIoControl.restype = w.BOOL
    GENERIC_READ, FILE_SHARE = 0x80000000, 1 | 2 | 4
    OPEN_EXISTING, FSCTL_GET_RETRIEVAL_POINTERS = 3, 0x00090073
    h = k.CreateFileW(path, GENERIC_READ, FILE_SHARE, None, OPEN_EXISTING, 0, None)
    if h in (None, w.HANDLE(-1).value):
        raise DvdCssError(f"Could not map DVD file sectors for {path} (Win32 {ctypes.get_last_error()}).")
    try:
        sectors_per_cluster, bytes_per_sector = w.DWORD(), w.DWORD()
        free_clusters, total_clusters = w.DWORD(), w.DWORD()
        root = os.path.splitdrive(os.path.abspath(path))[0] + "\\"
        if not k.GetDiskFreeSpaceW(root, ctypes.byref(sectors_per_cluster), ctypes.byref(bytes_per_sector),
                                   ctypes.byref(free_clusters), ctypes.byref(total_clusters)):
            raise DvdCssError(f"Could not query DVD sector geometry for {path}.")
        cluster_bytes = sectors_per_cluster.value * bytes_per_sector.value
        extents, start_vcn = [], 0
        while True:
            inp = ctypes.c_longlong(start_vcn)
            out = ctypes.create_string_buffer(65536)
            returned = w.DWORD()
            ok = k.DeviceIoControl(h, FSCTL_GET_RETRIEVAL_POINTERS, ctypes.byref(inp), ctypes.sizeof(inp),
                                   out, len(out), ctypes.byref(returned), None)
            err = ctypes.get_last_error()
            if not ok and err != 234:  # ERROR_MORE_DATA
                raise DvdCssError(f"Could not map DVD file sectors for {path} (Win32 {err}).")
            count = ctypes.c_uint32.from_buffer(out).value
            current_vcn = ctypes.c_longlong.from_buffer(out, 8).value
            offset = 16
            for _ in range(count):
                next_vcn = ctypes.c_longlong.from_buffer(out, offset).value
                lcn = ctypes.c_longlong.from_buffer(out, offset + 8).value
                if lcn < 0:
                    raise DvdCssError(f"DVD file contains an unmapped sparse extent: {path}")
                logical = current_vcn * cluster_bytes
                length = (next_vcn - current_vcn) * cluster_bytes
                physical = lcn * cluster_bytes
                if physical % SECTOR_SIZE or logical % SECTOR_SIZE or length % SECTOR_SIZE:
                    raise DvdCssError(f"DVD file extent is not 2048-byte aligned: {path}")
                extents.append((logical, physical // SECTOR_SIZE, length))
                current_vcn, offset = next_vcn, offset + 16
            if ok:
                break
            start_vcn = current_vcn
        _validate_extents(path, os.path.getsize(path), extents)
        return extents
    finally:
        k.CloseHandle(h)


def decrypt_file(css, source, destination):
    """Decrypt a VOB from its physical DVD extents into a separate access-copy input."""
    extents = file_extents(source)
    if os.path.exists(destination):
        raise FileExistsError(destination)
    os.makedirs(os.path.dirname(os.path.abspath(destination)), exist_ok=True)
    partial = destination + ".part"
    try:
        with open(partial, "xb") as out:
            for logical, sector, length in sorted(extents):
                css.seek(sector, key=True, mpeg=True)
                remaining = length
                while remaining:
                    size = min(remaining, 256 * SECTOR_SIZE)
                    out.seek(logical + length - remaining)
                    out.write(css.read(size, decrypt=True))
                    remaining -= size
        if os.path.getsize(partial) != os.path.getsize(source):
            raise DvdCssError(f"Decrypted VOB size changed unexpectedly: {source}")
        os.replace(partial, destination)
        return destination
    except Exception:
        try:
            os.remove(partial)
        except OSError:
            pass
        raise
