"""Mount & Play: use an archived disc like the real CD.

* WinCDEmu        ISO or BIN/CUE (music tracks) as a virtual drive on the LAST free letter (Z:, then Y:, ...),
                  so it never lands on, or next to, the PC's own disks. Used whenever it is installed.
* Windows mount   ISO images through Windows itself (Mount-DiskImage) when WinCDEmu is missing. Windows picks
                  the first free letter itself (choosing one needs admin rights); it never takes a used one.
* DOSBox          DOS games: the image (music tracks included) becomes drive D: INSIDE DOSBox only, the game
                  installs to its own C: folder under play\\<game>, and Play starts it again later with one click.
* Linux           ISO images through udisks (read-only loop device, mounted like a USB stick, no password);
                  Windows setup programs run with Wine when it is installed; DOSBox the same as on Windows.
"""
import json
import os
import re
import shutil
import subprocess
import time

import hostos
import iso9660
import tools

NO_WINDOW = hostos.NO_WINDOW
CACHE = os.path.join(hostos.cache_dir(), "mount")     # Linux: data tracks of BIN/CUE discs as plain ISOs


def cue_tracks(cue):
    """[{'number', 'mode', 'file'}] from a .cue sheet; 'file' is the full path of the track's data file."""
    out, cur = [], None
    for line in open(cue, encoding="utf-8", errors="replace"):
        m = re.match(r'\s*FILE\s+"?(.*?)"?\s+\S+\s*$', line, re.I)
        if m:
            cur = os.path.join(os.path.dirname(cue), m.group(1))
            continue
        m = re.match(r"\s*TRACK\s+(\d+)\s+(\S+)", line, re.I)
        if m:
            out.append({"number": int(m.group(1)), "mode": m.group(2).upper(), "file": cur})
    return out


def iso_beside(image):
    """The plain .iso that belongs to an image: Game.iso next to Game.cue, or one folder up for the
    'ISO + WAV' layout (Game.iso + master_bincue/Game.cue). None when there is none."""
    folder, name = os.path.split(image)
    base = os.path.splitext(name)[0]
    cands = [os.path.join(folder, base + ".iso")]
    if os.path.basename(folder).lower() == "master_bincue":
        cands.append(os.path.join(os.path.dirname(folder), base + ".iso"))
    return next((c for c in cands if os.path.isfile(c)), None)


def data_track(image):
    """(file, mode) of the disc's first data track: what iso9660 or a loop device can read."""
    if image.lower().endswith(".iso"):
        return image, "MODE1/2048"
    if not image.lower().endswith(".cue"):
        return image, "MODE1/2048"
    t = next((x for x in cue_tracks(image) if x["mode"] != "AUDIO"), None)
    if t is None or t["number"] != 1 or not t["file"] or not os.path.isfile(t["file"]):
        raise RuntimeError("This disc has no data track to open (music only, or the track file is missing).")
    return t["file"], t["mode"]


def data_iso(image, cache=None, keep=3):
    """A plain 2048-byte ISO of the disc's data track, for a Linux loop device.

    ISO and CUE use their direct paths. Other supported image formats are first normalized by imageconv
    into a cached redump-style BIN/CUE; the source image and descriptor files are never modified.
    """
    ext = os.path.splitext(image)[1].lower()
    if ext == ".iso":
        return image
    if ext not in (".cue",):
        # Normalize into a scratch folder, keep only the resulting ISO (keyed on the source image) and drop
        # the scratch BIN/CUE: a full-size BIN per mounted image used to pile up in the cache for good.
        import hashlib
        import imageconv
        import tempfile
        cache = cache or CACHE
        os.makedirs(cache, exist_ok=True)
        st = os.stat(image)
        key = hashlib.sha256(f"{os.path.abspath(image)}|{st.st_size}|{st.st_mtime_ns}".encode()).hexdigest()[:16]
        base = re.sub(r"[^A-Za-z0-9 ._()-]", "_", os.path.splitext(os.path.basename(image))[0])[:60]
        out = os.path.join(cache, f"{base} [{key}].iso")
        if not os.path.isfile(out):
            work = tempfile.mkdtemp(prefix="norm-", dir=cache)
            try:
                imageconv.write_bincue(imageconv.open_image(image), work, base)
                cue = os.path.join(work, base + ".cue")
                if not os.path.isfile(cue):
                    raise RuntimeError(f"Could not normalize {os.path.basename(image)} for mounting.")
                os.replace(data_iso(cue, cache=work, keep=1), out)
            finally:
                shutil.rmtree(work, ignore_errors=True)
        _prune_cache(cache, out, keep)
        return out
    near = iso_beside(image)
    if near:
        return near
    src, mode = data_track(image)
    if mode.endswith("/2048"):
        return src
    if mode not in ("MODE1/2352", "MODE2/2352"):
        raise RuntimeError(f"Track 1 is {mode}; only MODE1/MODE2 data tracks can be mounted.")
    cache = cache or CACHE
    os.makedirs(cache, exist_ok=True)
    st = os.stat(src)
    import hashlib
    key = hashlib.sha1(f"{os.path.abspath(src)}|{st.st_size}|{st.st_mtime_ns}".encode()).hexdigest()[:16]
    name = re.sub(r"[^A-Za-z0-9 ._()-]", "_", os.path.splitext(os.path.basename(image))[0])[:60]
    out = os.path.join(cache, f"{name} [{key}].iso")
    if not os.path.isfile(out) or os.path.getsize(out) != st.st_size // 2352 * 2048:
        off = 16 if mode == "MODE1/2352" else 24
        tmp = out + ".part"
        with open(src, "rb") as fi, open(tmp, "wb") as fo:
            while True:
                buf = fi.read(2352 * 512)
                if not buf:
                    break
                fo.write(b"".join(buf[i + off:i + off + 2048] for i in range(0, len(buf) - 2351, 2352)))
        os.replace(tmp, out)
    _prune_cache(cache, out, keep)
    return out


def _prune_cache(cache, out, keep):
    """Keep the newest 'keep' cached ISOs (out included); never one that is mounted right now."""
    old = sorted((os.path.getmtime(os.path.join(cache, f)), os.path.join(cache, f))
                 for f in os.listdir(cache) if f.endswith(".iso") and os.path.join(cache, f) != out)
    mounted_now = {m["image"] for m in _safe_loops()}
    for _, p in old[:max(0, len(old) - (keep - 1))]:
        if p not in mounted_now:
            try:
                os.remove(p)
            except OSError:
                pass


def volume_of(image):
    """{'label', 'serial', ...} of an image's data track, as Windows shows them for the real disc; or None."""
    try:
        with iso9660.Image(data_track(image)[0]) as img:
            return hostos.volume_from_descriptors(hostos._iso_descriptors(img.sector))
    except (OSError, RuntimeError):
        return None


# ---------------------------------------------------------------- CDEmu (Linux virtual CD drive, music tracks)
def _run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=kw.pop("timeout", 30), **kw)


def cdemu_parse_status(text):
    out = []
    for line in (text or "").splitlines():
        m = re.match(r"^\s*(\d+)\s+(True|False)\s*(.*?)\s*$", line)
        if m:
            out.append({"slot": int(m.group(1)), "loaded": m.group(2) == "True", "file": m.group(3)})
    return out


def cdemu_parse_mapping(text):
    return {int(m.group(1)): m.group(2) for m in re.finditer(r"^\s*(\d+)\s+(/dev/sr\d+)", text or "", re.M)}


def cdemu_ready():
    """True when CDEmu can be used now: its client is installed, the kernel part (VHBA) is loaded and the
    daemon answers. Then BIN/CUE discs mount as a real CD drive, music tracks included."""
    if not hostos.LINUX or not shutil.which("cdemu") or not os.path.exists("/dev/vhba_ctl"):
        return False
    try:
        return _run(["cdemu", "status"], timeout=15).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def cdemu_device(image):
    """/dev/srN of the CDEmu drive holding image, or None."""
    try:
        st = cdemu_parse_status(_run(["cdemu", "status"]).stdout)
        slot = next((x["slot"] for x in st if x["loaded"] and os.path.abspath(x["file"]) == os.path.abspath(image)), None)
        if slot is None:
            return None
        return cdemu_parse_mapping(_run(["cdemu", "device-mapping"]).stdout).get(slot)
    except (OSError, subprocess.SubprocessError):
        return None


def cdemu_mount(image, wait=20):
    """Load image into a free CDEmu drive (once) and return its mounted folder."""
    dev = cdemu_device(image)
    if not dev:
        r = _run(["cdemu", "load", "any", image], timeout=60)
        if r.returncode:
            raise RuntimeError("CDEmu could not load the image: " + (r.stderr or r.stdout).strip()[-300:])
        for _ in range(wait * 2):
            dev = cdemu_device(image)
            if dev:
                break
            time.sleep(0.5)
    if not dev:
        raise RuntimeError("CDEmu loaded the image but no drive appeared.")
    for _ in range(wait * 2):                         # the desktop mounts new discs by itself; else ask udisks
        mp = hostos.mount_point(dev)
        if mp:
            return mp
        time.sleep(0.5)
    mp = hostos.udisks_mount(dev)
    if not mp:
        raise RuntimeError(f"The disc is in the CDEmu drive {dev} but could not be mounted.")
    return mp


def os_release(path="/etc/os-release"):
    out = {}
    try:
        for line in open(path, encoding="utf-8"):
            k, _, v = line.strip().partition("=")
            if k:
                out[k] = v.strip('"')
    except OSError:
        pass
    return out


def cdemu_support_script(osr):
    """Root script for 'Add CD music support': CDEmu from the distribution when it has it (Debian 13,
    Ubuntu 24.10 and later), else from CDEmu's own author (Ubuntu 24.04: ppa:cdemu/ppa; Fedora: COPR
    rok/cdemu). Then the drive-control device is opened to the logged-in user, so no root is needed later."""
    ids = (osr.get("ID", "") + " " + osr.get("ID_LIKE", "")).split()
    try:
        ver = tuple(int(x) for x in osr.get("VERSION_ID", "0").split(".")[:2])
    except ValueError:
        ver = (0,)
    apt = "DEBIAN_FRONTEND=noninteractive apt-get install -y"
    if osr.get("ID") == "ubuntu" and ver < (24, 10):
        body = [f"{apt} software-properties-common", "add-apt-repository -y ppa:cdemu/ppa", "apt-get update",
                f"{apt} cdemu-daemon cdemu-client vhba-dkms"]
    elif "debian" in ids or "ubuntu" in ids:
        body = ["apt-get update", "apt-get install -y cdemu-daemon cdemu-client vhba-dkms"]
    elif "fedora" in ids:
        body = ["dnf install -y dnf-plugins-core", "dnf copr enable -y rok/cdemu",
                "dnf install -y cdemu-daemon cdemu-client akmod-vhba", "akmods --force || true"]
    else:
        raise RuntimeError("CDEmu is not set up automatically on this Linux: install cdemu with your software centre.")
    if body[0] == "apt-get update" and body[1].startswith("apt-get"):
        body[1] = "DEBIAN_FRONTEND=noninteractive " + body[1]
    rule = 'KERNEL=="vhba_ctl", SUBSYSTEM=="misc", TAG+="uaccess"'
    tail = [f"echo '{rule}' > /etc/udev/rules.d/60-cd-archive-station-vhba.rules",
            "echo vhba > /etc/modules-load.d/cd-archive-station-vhba.conf",
            "udevadm control --reload || true", "modprobe vhba", "udevadm trigger --name-match=vhba_ctl || true"]
    return "\n".join(["set -e"] + body + tail) + "\n"


def add_cdemu_support(log=None):
    import winerun
    return winerun.run_root(cdemu_support_script(os_release()), log, "CD music support (CDEmu)",
                            hint=" If Secure Boot is on, the system may ask you to enroll a key at the next restart.")


def cdemu_unload(roots):
    """Take our images (inside roots) out of the CDEmu drives."""
    if not shutil.which("cdemu"):
        return
    mine = [os.path.join(os.path.abspath(r), "") for r in roots]
    try:
        for x in cdemu_parse_status(_run(["cdemu", "status"]).stdout):
            if x["loaded"] and any(os.path.abspath(x["file"]).startswith(r) for r in mine):
                _run(["cdemu", "unload", str(x["slot"])])
    except (OSError, subprocess.SubprocessError):
        pass


def _safe_loops():
    try:
        return hostos.loop_images() if hostos.LINUX else []
    except Exception:
        return []


def on_disc(folder, win_path):
    """The real path of 'INSTALL\\SETUP.EXE' on a mounted disc, whatever case Linux shows the names in
    (plain ISO9660 discs appear in lower case). None when it is not there or leaves the disc."""
    cur = folder
    for part in [p for p in re.split(r"[\\/]+", win_path) if p]:
        if part in (".", ".."):
            return None
        try:
            names = os.listdir(cur)
        except OSError:
            return None
        hit = part if part in names else next((n for n in names if n.lower() == part.lower()), None)
        if hit is None:
            return None
        cur = os.path.join(cur, hit)
    return cur if cur != folder else None


def _ps(cmd, timeout=60):
    r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True,
                       timeout=timeout, creationflags=NO_WINDOW)
    return r.returncode, (r.stdout + r.stderr).strip()


def _wincdemu_list():
    """WinCDEmu mounts: [{'image','letter'}] from 'batchmnt /list'."""
    exe = tools.wincdemu_batchmnt()
    if not exe:
        return []
    try:
        out = subprocess.run([exe, "/list"], capture_output=True, text=True, creationflags=NO_WINDOW,
                             timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [{"image": m.group(2).strip(), "letter": m.group(1).upper() + ":"}
            for m in re.finditer(r"^\s*([A-Za-z]):\s+(.+?)\s*$", out, re.M)]


def mounted():
    """Images mounted now, by Windows or by WinCDEmu: [{'image','letter'}]. Linux: 'letter' is the folder."""
    if hostos.LINUX:
        return [{"image": m["image"], "letter": m["mount"] or m["device"], "device": m["device"]}
                for m in hostos.loop_images()]
    rc, out = _ps("Get-Volume | ? DriveType -eq 'CD-ROM' | % { $l=$_.DriveLetter; "
                  "$i=(Get-DiskImage -DevicePath ('\\\\.\\' + $l + ':') -EA 0).ImagePath; "
                  "if ($i) { $i + '|' + $l } }", 30)
    res = []
    for line in out.splitlines():
        if "|" in line:
            p, l = line.rsplit("|", 1)
            res.append({"image": p.strip(), "letter": l.strip() + ":"})
    return res + _wincdemu_list()


def used_letters():
    """Drive letters in use: every drive Windows reports (disks, DVD drives, card readers, network shares,
    virtual drives) plus network shares that are remembered but not connected right now."""
    used = set("AB")                                  # floppy letters: never hand them out
    try:
        import ctypes
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        used |= {chr(65 + i) for i in range(26) if mask >> i & 1}
    except (AttributeError, OSError):
        pass
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Network") as k:
            i = 0
            while True:
                try:
                    used.add(winreg.EnumKey(k, i).upper()[:1])
                except OSError:
                    break
                i += 1
    except (ImportError, OSError):
        pass
    return used


def free_letter():
    """The last free drive letter (Z:, Y:, ...). C: to E: are never used, even when free."""
    used = used_letters()
    for c in "ZYXWVUTSRQPONMLKJIHGF":
        if c not in used:
            return c + ":"
    raise RuntimeError("Every drive letter from F: to Z: is taken. Unmount something and try again.")


def mount(image, music=False):
    """Mount a disc image and return its drive letter ('Z:'). With WinCDEmu: the .cue (music tracks) when
    asked for and present, else the .iso, on the last free letter. Without it: Windows' own mounter.
    Linux: the data track as a read-only loop device (music tracks need CDEmu); returns the folder."""
    if hostos.LINUX:
        if music and image.lower().endswith(".cue") and cdemu_ready():
            return cdemu_mount(image)
        target = data_iso(image)
        for m in _safe_loops():
            if m["image"] == target and m["mount"]:
                return m["mount"]
        return hostos.loop_mount(target)[1]
    base = os.path.splitext(image)[0]
    iso = iso_beside(image) or (image if image.lower().endswith(".iso") else None)
    target = base + ".cue" if music and os.path.exists(base + ".cue") else (iso or image)
    for m in mounted():                              # already mounted: reuse that drive
        if os.path.normcase(m["image"]) == os.path.normcase(target):
            return m["letter"]
    exe = tools.wincdemu_batchmnt()
    if not exe:
        ext = os.path.splitext(target)[1].lower()
        if ext == ".cue":
            raise RuntimeError("Mounting with music tracks needs WinCDEmu (Mount & Play -> Install the missing ones).")
        if ext not in (".iso", ".img"):
            raise RuntimeError(f"Mounting {ext.upper()} images needs WinCDEmu. Install it from Mount & Play -> Install the missing ones.")
        return mount_iso(target)
    letter = free_letter()
    r = subprocess.run([exe, target, letter, "/wait"], capture_output=True, text=True,
                       creationflags=NO_WINDOW, timeout=60)
    for _ in range(20):
        if os.path.exists(letter + "\\"):
            return letter
        time.sleep(0.5)
    raise RuntimeError(f"WinCDEmu could not mount the image on {letter}: " + (r.stdout + r.stderr).strip()[-300:])


def mount_iso(path):
    """Windows' own mounter. It picks the first free letter itself and never a used one."""
    q = path.replace("'", "''")
    rc, out = _ps(f"$m = Mount-DiskImage -ImagePath '{q}' -PassThru -EA Stop; Start-Sleep 1; ($m | Get-Volume).DriveLetter")
    m = re.search(r"^([A-Z])\s*$", out, re.M)
    if rc or not m:
        raise RuntimeError("Windows could not mount the image: " + out[-300:])
    return m.group(1) + ":"


def unmount_iso(path):
    q = path.replace("'", "''")
    rc, out = _ps(f"Dismount-DiskImage -ImagePath '{q}' -EA Stop | Out-Null")
    if rc:
        raise RuntimeError(out[-300:])
    return True


def unmount_all(roots=()):
    """Linux: detach the images this app attached: ones inside the library (roots) or our cache folder.
    Other loop devices (snaps, ISOs the user opened elsewhere) are left alone."""
    mine = [os.path.join(os.path.abspath(r), "") for r in list(roots) + [CACHE]]
    cdemu_unload(roots)
    for m in hostos.loop_images():
        img = os.path.abspath(m["image"].replace(" (deleted)", ""))
        if any(img.startswith(r) for r in mine):
            hostos.loop_unmount(m["device"])


def run_with_wine(program):
    """Start a Windows program from a mounted disc with Wine. False when Wine is not installed."""
    wine = shutil.which("wine")
    if not wine or not os.path.isfile(program):
        return False
    subprocess.Popen([wine, program], cwd=os.path.dirname(program), stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return True


def unmount_all_wincdemu():
    exe = tools.wincdemu_batchmnt()
    if exe:
        subprocess.run([exe, "/unmountall"], capture_output=True, creationflags=NO_WINDOW, timeout=60)


# ---------------------------------------------------------------- DOSBox
def _play_dir(library, pkg):
    d = os.path.join(library, "play", pkg)
    os.makedirs(os.path.join(d, "C"), exist_ok=True)
    return d


def settings(library, pkg):
    p = os.path.join(_play_dir(library, pkg), "play.json")
    try:
        return json.load(open(p, encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_settings(library, pkg, s):
    p = os.path.join(_play_dir(library, pkg), "play.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(s, f, indent=1)


def autorun_program(data):
    """The program AUTORUN.INF starts (open= or shellexecute=), upper case without arguments; or None."""
    text = data.decode("latin-1", "replace")
    for key in ("open", "shellexecute"):
        m = re.search(rf"^\s*{key}\s*=\s*(.+?)\s*$", text, re.I | re.M)
        if m:
            v = m.group(1).strip()
            prog = v[1:].split('"', 1)[0] if v.startswith('"') else v.split()[0]
            prog = prog.lstrip(".\\/").replace("/", "\\")
            if prog.lower().endswith((".exe", ".bat", ".com")):
                return prog.upper()
    return None


def installers(image):
    """Likely install programs in the root of the disc; the one AUTORUN.INF starts comes first."""
    try:
        with iso9660.Image(data_track(image)[0]) as img:
            ents = iso9660.walk(img, limit=4000, names="best")
            auto = next((e for e in ents if not e["dir"] and e["path"].upper() == "\\AUTORUN.INF"), None)
            first = autorun_program(img.read(auto["lba"], min(auto["size"], 8192))) if auto else None
    except Exception:
        return []
    names = [e["path"].lstrip("\\") for e in ents if not e["dir"] and e["path"].count("\\") == 1]
    pref = ["INSTALL.EXE", "INSTALL.BAT", "SETUP.EXE", "SETUP.BAT", "INSTALL.COM", "GO.BAT", "START.BAT"]
    hits = [n for p in pref for n in names if n.upper() == p]
    hits += [n for n in names if n.upper().endswith((".EXE", ".BAT", ".COM")) and n not in hits]
    if first:
        real = next((e["path"].lstrip("\\") for e in ents if not e["dir"] and e["path"].lstrip("\\").upper() == first), None)
        if real:
            hits = [real] + [h for h in hits if h != real]
    return hits[:12]


def disc_platform(image):
    """{'platform': 'windows'|'linux'|'dos'|'unknown', 'linux': bool, 'linux_setup': name or None}.
    Linux game discs (Loki, Linux Game Publishing, Tribsoft...) have Rock Ridge names, a setup.sh or a
    setup.data folder, and Linux programs (ELF) instead of .exe files."""
    try:
        with iso9660.Image(data_track(image)[0]) as img:
            ents = iso9660.walk(img, limit=6000, names="best")
            elf = 0
            for e in ents:
                if not e["dir"] and e["size"] >= 4 and e["path"].count("\\") <= 4 and elf < 1:
                    if img.read(e["lba"], 4) == b"\x7fELF":
                        elf += 1
    except Exception:
        return {"platform": "unknown", "linux": False, "linux_setup": None}
    files = [e["path"].lstrip("\\") for e in ents if not e["dir"]]
    low = [f.lower() for f in files]
    root = [f for f in files if "\\" not in f]
    setup = next((f for f in root if f.lower() in ("setup.sh", "install.sh", "setup", "install")), None)
    linux = bool(setup) or any(f.startswith("setup.data\\") for f in low) or elf > 0
    exe = any(f.endswith((".exe", ".msi")) for f in low)
    dos = any(f.endswith((".bat", ".com")) for f in low) and not exe
    plat = "windows" if exe else "dos" if dos else "linux" if linux else "unknown"
    return {"platform": plat, "linux": linux, "linux_setup": setup}


def programs(library, pkg):
    """EXE/BAT/COM files in the game's C: folder, newest first (what the installer created)."""
    root = os.path.join(_play_dir(library, pkg), "C")
    out = []
    for dp, _, fs in os.walk(root):
        for f in fs:
            if f.upper().endswith((".EXE", ".BAT", ".COM")):
                p = os.path.join(dp, f)
                out.append((os.path.getmtime(p), "C:\\" + os.path.relpath(p, root).upper()))
    return [p for _, p in sorted(out, reverse=True)][:40]


def launch_dosbox(library, pkg, image, run=None, title=""):
    """Start DOSBox Staging with C: = play\\<pkg>\\C and D: = the disc image. run: DOS command line to start
    (for example 'D:\\INSTALL.EXE' or 'C:\\ALIEN\\ALIEN.EXE'), or None for a DOS prompt on D:."""
    exe = tools.dosbox()
    d = _play_dir(library, pkg)
    lines = ["[sdl]", "fullscreen = false", "", "[dosbox]", "memsize = 16", "", "[autoexec]",
             f'mount c "{os.path.join(d, "C")}"',
             f'imgmount d "{image}" -t cdrom', "c:"]
    if run:
        drive, _, rest = run.partition(":")
        folder, _, prog = rest.rpartition("\\")
        lines += [f"{drive}:", f"cd {folder or chr(92)}", prog]
    else:
        lines += ["d:", "echo The game disc is drive D:, its install folder is drive C:."]
    conf = os.path.join(d, "dosbox-cdas.conf")
    with open(conf, "w", encoding="utf-8") as f:
        f.write(f"# CD Archive Station: {title or pkg}\n" + "\n".join(lines) + "\n")
    if hostos.WINDOWS:
        subprocess.Popen([exe, "-conf", conf], cwd=d, creationflags=0x00000008)   # DETACHED_PROCESS
    else:
        subprocess.Popen([exe, "-conf", conf], cwd=d, stdin=subprocess.DEVNULL, start_new_session=True)
    return conf


def image_for(disc_dir, base):
    """Best preserved image for mounting, preferring track-aware descriptors to raw payload files.

    WinCDEmu can mount CUE, CCD, MDS, NRG, IMG and ISO. Descriptor formats are selected only when
    their required companion payload exists. On Linux, data_iso normalizes non-ISO formats safely.
    """
    master = os.path.join(disc_dir, "master_bincue")
    candidates = [
        (os.path.join(disc_dir, base + ".cue"), "cue"),
        (os.path.join(master, base + ".cue"), "cue"),
        (os.path.join(disc_dir, base + ".ccd"), "ccd"),
        (os.path.join(disc_dir, base + ".mds"), "mds"),
        (os.path.join(disc_dir, base + ".nrg"), "nrg"),
        (os.path.join(disc_dir, base + ".iso"), "iso"),
        (os.path.join(disc_dir, base + ".img"), "img"),
    ]
    for path, kind in candidates:
        if not os.path.isfile(path):
            continue
        if kind == "ccd" and not os.path.isfile(os.path.splitext(path)[0] + ".img"):
            continue
        if kind == "mds" and not os.path.isfile(os.path.splitext(path)[0] + ".mdf"):
            continue
        return path
    return None


def test_image(disc_dir):
    """Re-check an archived disc: every file's hashes against its .hashes.txt, and the file system walk."""
    import hashlib
    man = [f for f in os.listdir(disc_dir) if f.endswith(".hashes.txt")]
    res = {"files": [], "ok": True}
    if man:
        for line in open(os.path.join(disc_dir, man[0]), encoding="utf-8"):
            if line.startswith("#") or "|" not in line:
                continue
            parts = [x.strip() for x in line.split("|")]
            p = os.path.join(disc_dir, parts[0])
            if not os.path.exists(p):
                res["files"].append({"file": parts[0], "ok": False, "why": "missing"})
                res["ok"] = False
                continue
            h = hashlib.sha256()
            with open(p, "rb") as f:
                for b in iter(lambda: f.read(8 << 20), b""):
                    h.update(b)
            ok = h.hexdigest() == parts[5]
            res["files"].append({"file": parts[0], "ok": ok})
            res["ok"] &= ok
    iso = next((os.path.join(disc_dir, f) for f in os.listdir(disc_dir) if f.endswith(".iso")), None)
    if iso:
        try:
            with iso9660.Image(iso) as img:
                ents = iso9660.walk(img)
            res["filesystem"] = {"files": sum(1 for e in ents if not e["dir"]), "folders": sum(1 for e in ents if e["dir"])}
        except Exception as e:
            res["filesystem"] = {"error": str(e)}
            res["ok"] = False
    return res
