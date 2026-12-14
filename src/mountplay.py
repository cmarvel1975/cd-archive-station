"""Mount & Play: use an archived disc like the real CD.

* Windows mount   ISO images through Windows itself (Mount-DiskImage): no extra software, no admin.
* WinCDEmu        BIN/CUE images with music tracks as a real virtual drive in Windows (optional).
* DOSBox          DOS games: the image (music tracks included) becomes drive D:, the game installs to its
                  own C: folder under play\\<game>, and Play starts it again later with one click.
"""
import json
import os
import re
import subprocess

import iso9660
import tools

NO_WINDOW = 0x08000000


def _ps(cmd, timeout=60):
    r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True,
                       timeout=timeout, creationflags=NO_WINDOW)
    return r.returncode, (r.stdout + r.stderr).strip()


def mounted():
    """Images Windows has mounted: [{'image','letter'}]."""
    rc, out = _ps("Get-Volume | ? DriveType -eq 'CD-ROM' | % { $l=$_.DriveLetter; "
                  "$i=(Get-DiskImage -DevicePath ('\\\\.\\' + $l + ':') -EA 0).ImagePath; "
                  "if ($i) { $i + '|' + $l } }", 30)
    res = []
    for line in out.splitlines():
        if "|" in line:
            p, l = line.rsplit("|", 1)
            res.append({"image": p.strip(), "letter": l.strip() + ":"})
    return res


def mount_iso(path):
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


def mount_cue(cue):
    exe = tools.wincdemu_batchmnt()
    if not exe:
        raise RuntimeError("WinCDEmu is not installed (Mount & Play -> Install WinCDEmu)")
    r = subprocess.run([exe, cue], capture_output=True, text=True, creationflags=NO_WINDOW, timeout=60)
    return r.stdout.strip()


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
    subprocess.Popen([exe, "-conf", conf], cwd=d, creationflags=0x00000008)   # DETACHED_PROCESS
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
