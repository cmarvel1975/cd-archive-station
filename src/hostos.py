"""The few things that differ between Windows and Linux (Ubuntu, Fedora).

Windows keeps working exactly as before; on Linux the same app reads discs through /dev/srN (SG_IO, see
scsi.py), shows its page in a Chromium-family browser in app mode (or Firefox), mounts images with udisks,
and keeps its settings in ~/.config/cd-archive-station because the installed program folder is read-only.

Only the Python standard library is used, so the Linux packages need nothing but python3.
"""
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
from contextlib import contextmanager

WINDOWS = os.name == "nt"
LINUX = sys.platform.startswith("linux")
APP = os.path.dirname(os.path.abspath(__file__))
NO_WINDOW = 0x08000000 if WINDOWS else 0        # subprocess creationflags; Linux refuses any non-zero value
APP_ID = "cd-archive-station"


# ---------------------------------------------------------------- where settings and downloads live
def state_dir(app=APP, env=None, writable=None):
    """Folder for config.json, ui.port, the redump list and downloaded tools.

    Windows: the program folder (as always). Linux: the program folder only when it is writable (a source
    checkout); an installed copy (/opt/cd-archive-station, root-owned) uses $XDG_CONFIG_HOME/cd-archive-station.
    CDAS_HOME overrides both (tests, portable use)."""
    env = os.environ if env is None else env
    if env.get("CDAS_HOME"):
        return env["CDAS_HOME"]
    if not LINUX:
        return app
    if writable is None:
        writable = os.access(app, os.W_OK)
    if writable:
        return app
    base = env.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, APP_ID)



def cache_dir():
    """Big throw-away files (unpacked downloads, data tracks for mounting). Linux: $XDG_CACHE_HOME (~/.cache),
    which is on disk; /tmp is RAM on Debian 13 and Fedora. Windows: the user's temp folder."""
    if LINUX:
        base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
        return os.path.join(base, APP_ID)
    import tempfile
    return os.path.join(tempfile.gettempdir(), "CDArchiveStation")


def read_config(path):
    """A settings file read safely while another process may be saving it: a share violation or a missing file
    while its .tmp is being swapped in is waited out, a half-written file is tried again once, and after that
    the last saved copy (.bak, written on every save) is used. Returning {} here used to make the next save
    write nearly empty settings over the real ones."""
    import json
    import time
    bad = 0
    for i in range(5):
        try:
            with open(path, encoding="utf-8-sig") as f:
                return json.load(f)
        except FileNotFoundError:
            if not (os.path.exists(path + ".tmp") or os.path.exists(path + ".bak")):
                return {}
        except ValueError:
            bad += 1
            if bad > 1:
                break
        except OSError:
            pass
        time.sleep(0.05 * (i + 1))
    try:
        with open(path + ".bak", encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def work_dir():
    """Parent folder for temporary work folders (created on first use)."""
    d = os.path.join(cache_dir(), "work")
    os.makedirs(d, exist_ok=True)
    return d


STATE = state_dir()
if STATE != APP:
    try:
        os.makedirs(STATE, exist_ok=True)
    except OSError:
        pass


def default_library():
    """Where a new install keeps its library: the Desktop on Windows (as before), the home folder on Linux
    (desktops there name the Desktop folder in the user's language, and some have none)."""
    home = os.path.expanduser("~")
    return os.path.join(home, "iso_and_files") if LINUX else os.path.join(home, "Desktop", "iso_and_files")


def default_drive():
    return "/dev/sr0" if LINUX else "D:"


def raw_path(drive):
    """Path that opens the whole disc for reading: \\\\.\\E: on Windows, /dev/sr0 on Linux."""
    return drive if not WINDOWS else "\\\\.\\" + drive.rstrip("\\")


# ---------------------------------------------------------------- Linux CD drives (sysfs, /proc/mounts)
SYS_BLOCK = "/sys/class/block"
MOUNTS = "/proc/self/mounts"


def linux_cd_drives(sys_block=SYS_BLOCK):
    """['/dev/sr0', '/dev/sr1', ...]: every optical drive the kernel knows (USB ones included)."""
    try:
        names = os.listdir(sys_block)
    except OSError:
        return []
    out = [n for n in names if re.fullmatch(r"sr\d+", n)]
    return ["/dev/" + n for n in sorted(out, key=lambda n: int(n[2:]))]


def linux_drive_name(dev, sys_block=SYS_BLOCK):
    """'HL-DT-ST DVD+-RW GT50N (firmware A101)' from sysfs, or ''."""
    base = os.path.join(sys_block, os.path.basename(os.path.realpath(dev)), "device")

    def rd(n):
        try:
            return open(os.path.join(base, n), encoding="ascii", errors="replace").read().strip()
        except OSError:
            return ""
    name = " ".join(x for x in (rd("vendor"), rd("model")) if x)
    rev = rd("rev")
    return name + (f" (firmware {rev})" if name and rev else "")


def _unescape_mount(s):
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), s)


def mount_point(dev, mounts=MOUNTS):
    """Where the disc in dev is mounted (desktops mount it on insert, under /media or /run/media), or None."""
    real = os.path.realpath(dev)
    try:
        lines = open(mounts, encoding="utf-8", errors="replace").read().splitlines()
    except OSError:
        return None
    for line in lines:
        parts = line.split()
        if len(parts) >= 2 and os.path.realpath(_unescape_mount(parts[0])) == real:
            return _unescape_mount(parts[1])
    return None


def udisks_mount(dev, timeout=30):
    """Mount the disc without root (udisks2, as the file manager does). Returns the folder or None."""
    if not shutil.which("udisksctl"):
        return None
    try:
        r = subprocess.run(["udisksctl", "mount", "--no-user-interaction", "-b", dev], capture_output=True,
                           text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r" at (.+?)\.?\s*$", r.stdout.strip())
    return m.group(1) if m and os.path.isdir(m.group(1)) else mount_point(dev)


def disc_root(dev, mount=True):
    """Folder that shows the disc's files: the existing mount, or a new one when mount=True."""
    mp = mount_point(dev)
    if not mp and mount:
        mp = udisks_mount(dev)
    return mp


# ---------------------------------------------------------------- volume label and serial from the disc itself
def _iso_descriptors(read):
    """Volume descriptors from sector 16 on: [(type, 2048 bytes)] up to the terminator (at most 16)."""
    out = []
    for lba in range(16, 32):
        try:
            d = read(lba)
        except OSError:
            break
        if len(d) < 2048 or d[1:6] != b"CD001":
            break
        if d[0] == 255:
            break
        out.append((d[0], d))
    return out


def _joliet(d):
    return d[0] == 2 and d[88:90] == b"%/" and d[90:91] in (b"@", b"C", b"E")


def windows_cdfs_serial(desc):
    """The serial Windows shows for a CD (four byte-wise sums over the volume descriptor), so a disc keeps
    the same 'XXXX-XXXX' on both systems and earlier reads are still recognised."""
    s = [0, 0, 0, 0]
    for i in range(0, 2048, 4):
        for k in range(4):
            s[k] = (s[k] + desc[i + k]) & 0xFF
    v = (s[0] << 24) | (s[1] << 16) | (s[2] << 8) | s[3]      # checked against Windows on five real discs
    return f"{v >> 16:04X}-{v & 0xFFFF:04X}"


def volume_from_descriptors(descs):
    """{'label', 'filesystem', 'serial'} like Windows reports it (Joliet label when the disc has one)."""
    pvd = next((d for t, d in descs if t == 1), None)
    if pvd is None:
        return None
    jol = next((d for t, d in descs if t == 2 and _joliet(d)), None)
    if jol is not None:
        label = jol[40:72].decode("utf-16-be", "replace").rstrip(" \x00")
        src = jol
    else:
        label = pvd[40:72].decode("latin-1").rstrip(" \x00")
        src = pvd
    return {"label": label, "filesystem": "CDFS", "serial": windows_cdfs_serial(src)}


def linux_volume_info(dev):
    """Label/filesystem/serial of the data disc in dev, read straight from the disc; None when no data disc
    can be read (empty tray, audio CD, drive busy)."""
    try:
        with open(dev, "rb", buffering=0) as f:
            def read(lba):
                f.seek(lba * 2048)
                return f.read(2048)
            return volume_from_descriptors(_iso_descriptors(read))
    except OSError:
        return None


# ---------------------------------------------------------------- program version (PE VS_VERSIONINFO, pure Python)
def pe_version_info(path, limit=64 << 20):
    """{'ProductName', 'CompanyName', 'FileDescription', 'ProductVersion'} from a Windows program's version
    resource, read without Windows, or {} when it has none. Used to name a game from its setup program."""
    try:
        with open(path, "rb") as f:
            data = f.read(limit)
    except OSError:
        return {}
    try:
        if data[:2] != b"MZ":
            return {}
        pe = int.from_bytes(data[0x3C:0x40], "little")
        if data[pe:pe + 4] != b"PE\0\0":
            return {}
        nsec = int.from_bytes(data[pe + 6:pe + 8], "little")
        opt = pe + 24
        optsize = int.from_bytes(data[pe + 20:pe + 22], "little")
        magic = int.from_bytes(data[opt:opt + 2], "little")
        dd = opt + (96 if magic == 0x10B else 112)
        rva = int.from_bytes(data[dd + 16:dd + 20], "little")             # data directory 2 = resources
        if not rva:
            return {}
        secs = []
        so = opt + optsize
        for i in range(nsec):
            s = so + 40 * i
            vsize, vaddr = int.from_bytes(data[s + 8:s + 12], "little"), int.from_bytes(data[s + 12:s + 16], "little")
            rsize, raw = int.from_bytes(data[s + 16:s + 20], "little"), int.from_bytes(data[s + 20:s + 24], "little")
            secs.append((vaddr, max(vsize, rsize), raw))

        def off(r):
            for vaddr, size, raw in secs:
                if vaddr <= r < vaddr + size:
                    return r - vaddr + raw
            return None
        base = off(rva)
        if base is None:
            return {}

        def entries(o):
            n = int.from_bytes(data[o + 12:o + 14], "little") + int.from_bytes(data[o + 14:o + 16], "little")
            for i in range(n):
                e = o + 16 + 8 * i
                yield int.from_bytes(data[e:e + 4], "little"), int.from_bytes(data[e + 4:e + 8], "little")
        ver = next((v for k, v in entries(base) if k == 16), None)      # RT_VERSION
        if ver is None or not ver & 0x80000000:
            return {}
        lvl = base + (ver & 0x7FFFFFFF)
        for _ in range(2):                                            # name, then language
            first = next(entries(lvl), None)
            if first is None:
                return {}
            if first[1] & 0x80000000:
                lvl = base + (first[1] & 0x7FFFFFFF)
            else:
                leaf = base + first[1]
                break
        else:
            leaf = base + next(entries(lvl))[1]
        drva, dsize = int.from_bytes(data[leaf:leaf + 4], "little"), int.from_bytes(data[leaf + 4:leaf + 8], "little")
        o = off(drva)
        if o is None:
            return {}
        blob = data[o:o + dsize]
    except (IndexError, ValueError, StopIteration):
        return {}
    out = {}
    for key in ("ProductName", "CompanyName", "FileDescription", "ProductVersion"):
        k = key.encode("utf-16-le") + b"\0\0"
        i = blob.find(k)
        if i < 0:
            continue
        j = i + len(k)
        j += (-j) % 4                                                 # values start on a 4-byte boundary
        end = j
        while end + 1 < len(blob) and blob[end:end + 2] != b"\0\0":
            end += 2
        val = blob[j:end].decode("utf-16-le", "replace").strip()
        if val:
            out[key] = val
    return out


# ---------------------------------------------------------------- one copy, window, notices, keep awake
_LOCK = None


_THREAD_LOCKS = {}
_TL_GUARD = threading.Lock()


@contextmanager
def file_lock(path, wait=60, stale=120):
    """Only one writer at a time for a shared file (INVENTORY.csv): threads of this app and other processes
    (the disc job runs as its own program). A lock left by a program that died is taken over after `stale` s."""
    key = os.path.realpath(path)
    with _TL_GUARD:
        tl = _THREAD_LOCKS.setdefault(key, threading.Lock())
    lp = path + ".lock"
    with tl:
        t0, fd = time.time(), None
        while fd is None:
            try:
                fd = os.open(lp, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, f"{os.getpid()} {time.time():.0f}".encode())
            except FileExistsError:
                try:
                    old = time.time() - os.path.getmtime(lp)
                except OSError:
                    continue
                if old > stale or time.time() - t0 > wait:
                    try:
                        os.remove(lp)
                    except OSError:
                        pass
                    continue
                time.sleep(0.05)
        try:
            yield
        finally:
            os.close(fd)
            try:
                os.remove(lp)
            except OSError:
                pass


def take_single_instance_lock(path=None):
    """True for the first copy on this computer (a lock the system frees when the process ends, also after a
    crash); False when another copy holds it."""
    global _LOCK
    import fcntl
    path = path or os.path.join(STATE, "app.lock")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    f = open(path, "a+")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return False
    _LOCK = f
    return True


CHROMIUM_FAMILY = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge",
                   "microsoft-edge-stable", "brave-browser", "vivaldi-stable")


def window_profile_dir(browser):
    """The app window's own browser profile. A snap browser (Ubuntu's chromium) may only write to its own
    folder, so its profile goes there."""
    home = os.path.expanduser("~")
    real = os.path.realpath(browser or "")
    if "/snap/" in real or real.startswith("/snap") or (browser or "").startswith("/snap/"):
        name = os.path.basename(browser)
        return os.path.join(home, "snap", name, "common", "cd-archive-station-window")
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")
    return os.path.join(base, APP_ID, "window")


def linux_window_command(url, which=shutil.which):
    """Command that shows the app: a Chromium-family browser in app mode (a plain window without tabs, like
    Edge on Windows), else Firefox in a new window, else the default browser."""
    for name in CHROMIUM_FAMILY:
        exe = which(name)
        if exe:
            # --disable-gpu: the window draws in software. With the GPU busy (a miner, a game) Chromium's GPU
            # drawing went black or half-drawn on an RTX 3060, worst when maximized or resized (owner 12-24).
            # This only affects this window's own profile, never the person's normal browser.
            return [exe, f"--app={url}", f"--user-data-dir={window_profile_dir(exe)}", "--window-size=1280,800",
                    "--no-first-run", "--no-default-browser-check", "--class=CDArchiveStation",
                    "--disable-gpu", "--disable-gpu-compositing"]
    ff = which("firefox")
    if ff:
        return [ff, "--new-window", url]
    xo = which("xdg-open")
    return [xo, url] if xo else None


def open_path(path):
    """Show a folder or open a file with the desktop's default program."""
    if WINDOWS:
        os.startfile(path)
        return
    exe = shutil.which("xdg-open") or shutil.which("gio")
    if exe:
        cmd = [exe, "open", path] if exe.endswith("gio") else [exe, path]
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)


USB_SUB = "2a737441-1930-4402-8d77-b2bebba308a3"          # power plan subgroup "USB settings"
USB_SUSPEND = "48e6b7a6-50f5-4782-a5d4-53bb8f07e226"      # "USB selective suspend setting" (0 off, 1 on)


def parse_usb_suspend(text):
    """powercfg /q output -> {"ac": on?, "dc": on?}, or None when the setting isn't in it."""
    got = dict(re.findall(r"Current (AC|DC) Power Setting Index:\s*0x([0-9a-fA-F]+)", text or ""))
    if set(got) != {"AC", "DC"}:
        return None
    return {"ac": int(got["AC"], 16) != 0, "dc": int(got["DC"], 16) != 0}


def usb_suspend(run=subprocess.run, windows=WINDOWS):
    """Windows' USB selective suspend in the current power plan, {"ac", "dc"}; None elsewhere or when unknown."""
    if not windows:
        return None
    try:
        r = run(["powercfg", "/q", "SCHEME_CURRENT", USB_SUB, USB_SUSPEND], capture_output=True, text=True,
                timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return None
    return parse_usb_suspend(r.stdout) if r.returncode == 0 else None


def set_usb_suspend(on, run=subprocess.run, windows=WINDOWS):
    """Turn USB selective suspend on or off in the current power plan (plugged in and on battery).
    Returns (ok, message). Windows lets the signed-in user change their own power plan."""
    if not windows:
        return False, "USB selective suspend is a Windows setting"
    v = "1" if on else "0"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    for cmd in (["powercfg", "/setacvalueindex", "SCHEME_CURRENT", USB_SUB, USB_SUSPEND, v],
                ["powercfg", "/setdcvalueindex", "SCHEME_CURRENT", USB_SUB, USB_SUSPEND, v],
                ["powercfg", "/setactive", "SCHEME_CURRENT"]):
        try:
            r = run(cmd, capture_output=True, text=True, timeout=15, creationflags=flags)
        except (OSError, subprocess.SubprocessError) as e:
            return False, f"Windows refused the change: {e}"
        if r.returncode != 0:
            return False, "Windows refused the change: " + ((r.stderr or r.stdout or "").strip() or f"exit code {r.returncode}")
    return True, "USB selective suspend is " + ("on" if on else "off") + " in the current power plan"


def notify(title, text):
    """Desktop notice (notify-send, part of every GNOME/KDE desktop)."""
    exe = shutil.which("notify-send")
    if not exe:
        return False
    try:
        subprocess.Popen([exe, "--app-name=CD Archive Station", "--icon=cd-archive-station", title, text],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except OSError:
        return False


def error_box(title, text):
    """A message box for the person at the screen (zenity on GNOME, kdialog on KDE), else a notice."""
    for cmd in (["zenity", "--error", f"--title={title}", f"--text={text}", "--width=420"],
                ["kdialog", "--title", title, "--error", text]):
        if shutil.which(cmd[0]):
            try:
                subprocess.run(cmd, timeout=600)
                return True
            except (OSError, subprocess.SubprocessError):
                pass
    print(f"{title}: {text}", file=sys.stderr)
    return notify(title, text)


def inhibit_sleep(why="Reading a disc"):
    """Linux: hold a systemd sleep/idle lock for as long as this process lives (tail --pid ends with it)."""
    exe = shutil.which("systemd-inhibit")
    if not exe or not shutil.which("tail"):
        return False
    try:
        subprocess.Popen([exe, "--what=sleep:idle", "--who=CD Archive Station", f"--why={why}", "--mode=block",
                          "tail", f"--pid={os.getpid()}", "-f", "/dev/null"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except OSError:
        return False


def pick_file_linux(title, patterns=None, folder=False, start=None):
    """The desktop's own Open dialog (zenity or kdialog). Returns a path or ''."""
    start = start or os.path.expanduser("~")
    if shutil.which("zenity"):
        cmd = ["zenity", "--file-selection", f"--title={title}", f"--filename={start.rstrip('/')}/"]
        if folder:
            cmd.append("--directory")
        elif patterns:
            cmd.append("--file-filter=" + " ".join(patterns))
    elif shutil.which("kdialog"):
        cmd = ["kdialog", "--title", title] + (["--getexistingdirectory", start] if folder else
                                               ["--getopenfilename", start, " ".join(patterns or ["*"])])
    else:
        return ""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


# ---------------------------------------------------------------- secrets (keyring on Linux)
SECRET_TOOL_ATTR = ("application", APP_ID)


def keyring_set(name, value):
    """Store a secret in the desktop keyring (GNOME Keyring / KWallet through libsecret). False if none."""
    exe = shutil.which("secret-tool")
    if not exe:
        return False
    try:
        r = subprocess.run([exe, "store", f"--label=CD Archive Station {name}", *SECRET_TOOL_ATTR, "name", name],
                           input=value, text=True, capture_output=True, timeout=20)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def keyring_get(name):
    exe = shutil.which("secret-tool")
    if not exe:
        return None
    try:
        r = subprocess.run([exe, "lookup", *SECRET_TOOL_ATTR, "name", name], capture_output=True, text=True,
                           timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def keyring_clear(name):
    exe = shutil.which("secret-tool")
    if exe:
        try:
            subprocess.run([exe, "clear", *SECRET_TOOL_ATTR, "name", name], capture_output=True, timeout=20)
        except (OSError, subprocess.SubprocessError):
            pass


# ---------------------------------------------------------------- images: mount without root (udisks loop devices)
def loop_mount(image, timeout=60):
    """Attach an ISO read-only as a loop device and mount it. Returns (loop device, folder)."""
    if not shutil.which("udisksctl"):
        raise RuntimeError("udisksctl is missing: install the udisks2 package")
    r = subprocess.run(["udisksctl", "loop-setup", "-r", "--no-user-interaction", "-f", image],
                       capture_output=True, text=True, timeout=timeout)
    m = re.search(r"as (/dev/loop\d+)", r.stdout)
    if not m:
        raise RuntimeError((r.stderr or r.stdout).strip() or "udisksctl could not attach the image")
    loop = m.group(1)
    mp = mount_point(loop)
    for _ in range(10):                       # desktops auto-mount new loop devices; wait for that first
        if mp:
            break
        time.sleep(0.5)
        mp = mount_point(loop)
    if not mp:
        mp = udisks_mount(loop, timeout)
    if not mp:
        raise RuntimeError(f"{image} is attached as {loop} but could not be mounted")
    return loop, mp


def loop_unmount(loop, timeout=60):
    for cmd in (["udisksctl", "unmount", "--no-user-interaction", "-b", loop],
                ["udisksctl", "loop-delete", "--no-user-interaction", "-b", loop]):
        try:
            subprocess.run(cmd, capture_output=True, timeout=timeout)
        except (OSError, subprocess.SubprocessError):
            pass


def loop_images(sys_block=SYS_BLOCK):
    """[{'device': '/dev/loop3', 'image': '/path/x.iso', 'mount': '/media/...'}] for attached ISO images."""
    out = []
    try:
        names = os.listdir(sys_block)
    except OSError:
        return out
    for n in sorted(names):
        if not re.fullmatch(r"loop\d+", n):
            continue
        try:
            img = open(os.path.join(sys_block, n, "loop", "backing_file"), encoding="utf-8").read().strip()
        except OSError:
            continue
        if img.lower().endswith((".iso", ".bin", ".img")):
            out.append({"device": "/dev/" + n, "image": img, "mount": mount_point("/dev/" + n)})
    return out


# ---------------------------------------------------------------- virus check (ClamAV on Linux)
def clamav_scan(path, which=shutil.which, run=subprocess.run, timeout=600):
    """{'ran', 'threat', 'name'?, 'error'?} from ClamAV (clamdscan when its service runs, else clamscan).
    Exit codes: 0 clean, 1 virus found, 2 error."""
    for exe_name in ("clamdscan", "clamscan"):
        exe = which(exe_name)
        if not exe:
            continue
        cmd = [exe, "--no-summary", os.path.abspath(path)]
        if exe_name == "clamdscan":
            cmd.insert(1, "--fdpass")
        elif os.path.isdir(path):
            cmd.insert(1, "--recursive")
        try:
            r = run(cmd, capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.SubprocessError):
            continue
        if r.returncode == 0:
            return {"ran": True, "threat": False, "scanner": exe_name}
        if r.returncode == 1:
            m = re.search(r":\s*(.+?)\s+FOUND", r.stdout or "")
            return {"ran": True, "threat": True, "name": m.group(1) if m else "", "scanner": exe_name}
        if exe_name == "clamdscan":            # the service may be off: try the stand-alone scanner
            continue
        return {"ran": False, "error": ((r.stderr or r.stdout or "").strip().splitlines() or [f"exit {r.returncode}"])[-1]}
    return {"ran": False}


def os_name():
    """'Ubuntu 26.04 LTS', 'Fedora Linux 45 (Workstation Edition)' or the Windows caption."""
    if LINUX:
        try:
            txt = open("/etc/os-release", encoding="utf-8").read()
            m = re.search(r'^PRETTY_NAME="?(.*?)"?$', txt, re.M)
            if m:
                return m.group(1)
        except OSError:
            pass
        return "Linux"
    return sys.platform


def load_json(path, default=None):
    try:
        return json.load(open(path, encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {} if default is None else default


def rmtree(path, ignore_errors=False):
    """shutil.rmtree that also deletes read-only files and folders. Files copied off a CD or DVD keep the disc's
    read-only mark, and Windows refuses to delete those ([WinError 5] Access is denied): the mark is cleared and
    the delete tried again."""
    def again(func, p, _exc):
        try:
            os.chmod(p, stat.S_IWRITE | stat.S_IREAD | (stat.S_IEXEC if os.path.isdir(p) else 0))
            func(p)
        except OSError:
            if not ignore_errors:
                raise
    if not os.path.lexists(path):
        if ignore_errors:
            return
        raise FileNotFoundError(2, "No such file or directory", path)
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=again)
    else:                                                  # pragma: no cover  (older Pythons)
        shutil.rmtree(path, onerror=lambda f, p, e: again(f, p, e[1]))
