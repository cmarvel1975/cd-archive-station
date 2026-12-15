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
    asked for and present, else the .iso, on the last free letter. Without it: Windows' own mounter."""
    base = image[:-4] if image.lower().endswith((".cue", ".iso")) else image
    target = base + ".cue" if music and os.path.exists(base + ".cue") else base + ".iso"
    if not os.path.exists(target):
        target = image
    if hostos.LINUX:                                 # the .bin with music tracks can't be a loop device
        target = base + ".iso" if os.path.exists(base + ".iso") else image
    for m in mounted():                              # already mounted: reuse that drive
        if os.path.normcase(m["image"]) == os.path.normcase(target):
            return m["letter"]
    if hostos.LINUX:
        if target.lower().endswith(".cue"):
            raise RuntimeError("This disc has no .iso to mount. DOSBox can still play it with its music tracks.")
        return hostos.loop_mount(target)[1]
    exe = tools.wincdemu_batchmnt()
    if not exe:
        if target.lower().endswith(".cue"):
            raise RuntimeError("Mounting with music tracks needs WinCDEmu (Mount & Play -> Install the missing ones).")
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


def unmount_all():
    """Linux: detach every image this app (or anyone) attached as a loop device from an .iso."""
    for m in hostos.loop_images():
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


def installers(image):
    """Likely install programs in the root of the disc."""
    try:
        with iso9660.Image(image) as img:
            ents = iso9660.walk(img, limit=4000)
    except Exception:
        return []
    names = [e["path"].lstrip("\\") for e in ents if not e["dir"] and e["path"].count("\\") == 1]
    pref = ["INSTALL.EXE", "INSTALL.BAT", "SETUP.EXE", "SETUP.BAT", "INSTALL.COM", "GO.BAT", "START.BAT"]
    hits = [n for p in pref for n in names if n.upper() == p]
    hits += [n for n in names if n.upper().endswith((".EXE", ".BAT", ".COM")) and n not in hits]
    return hits[:12]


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
    """Best image of a disc folder for playing: CUE (keeps music) else ISO."""
    for ext in (".cue", ".iso"):
        p = os.path.join(disc_dir, base + ext)
        if os.path.exists(p):
            return p
    for f in sorted(os.listdir(disc_dir)):
        if f.endswith((".cue", ".iso")):
            return os.path.join(disc_dir, f)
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
