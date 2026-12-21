"""Windows games on Linux, with Wine (the free re-implementation of Windows that CodeWeavers' CrossOver,
TransGaming's Cedega/WineX and Valve's Proton are all built on).

Each game gets its own Wine folder (a "prefix") at play/<game>/wine in the library, so one game's settings,
DLLs or broken installer never touch another, and deleting the folder removes the game completely.

* The archived disc becomes drive D: inside that prefix, of type CD-ROM, with the disc's own label and
  volume serial (copy checks and "insert disc 1" prompts look at both). D: points at play/<game>/cd, a folder
  of links into the mounted image plus .windows-label/.windows-serial, which Wine reads for a drive that has
  no real device behind it. The image itself is never written to.
* The prefix is closed off from the user's files: no Z: drive (the whole Linux disk), and Documents/Desktop/
  Music are ordinary folders inside the prefix instead of links to the real ones.
* Installs are waited for until every Wine program has ended (setup programs often start a second one and
  exit), then the game's program is found from the shortcuts the installer made and from new .exe files.
* Play can also be started from the desktop's app menu: the launcher asks this app to mount the disc first.
"""
import glob
import os
import re
import shutil
import struct
import subprocess
import threading
import time

import wineextras

VERSIONS = ("win95", "win98", "winxp", "win7", "win10")
DEFAULT_VERSION = "winxp"
OVERRIDES = "mscoree,mshtml=;winemenubuilder.exe=d"       # no Mono/Gecko download prompts, no menu clutter
SKIP_EXE = re.compile(r"^(unins|uninst|setup|install|dxsetup|dxwebsetup|directx|vcredist|vc_redist|dotnetfx|"
                      r"readme|register|regtool|autorun|instmsi)", re.I)
SKIP_LINK = re.compile(r"uninstall|remove|readme|read me|help|manual|website|register|web site|\.url$", re.I)
LIB_ROOTS = ("/usr/lib", "/usr/lib64", "/usr/lib32", "/usr/local/lib", "/opt/wine-stable/lib", "/opt/wine-stable/lib64")


# ---------------------------------------------------------------- what is installed
def find_wine():
    return shutil.which("wine")


def wineserver_for(wine, roots=LIB_ROOTS):
    """wineserver that belongs to wine, or None. Debian and Ubuntu keep it off PATH, in a folder that
    changes between releases, so look for it."""
    cands = [shutil.which("wineserver"), os.path.join(os.path.dirname(wine or "/usr/bin/wine"), "wineserver")]
    for r in roots:
        for pat in ("wine/wineserver*", "*/wine/wineserver*", "wine/*/wineserver*", "*/wine/*/wineserver*"):
            cands += sorted(glob.glob(os.path.join(r, pat)))
    for c in cands:
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return None


def prefix_pids(pfx):
    """Our own processes running in this prefix (wine programs and their wineserver)."""
    want = b"WINEPREFIX=" + os.fsencode(pfx) + b"\0"
    out = []
    for d in os.listdir("/proc") if os.path.isdir("/proc") else []:
        if d.isdigit() and int(d) != os.getpid():
            try:
                with open(f"/proc/{d}/environ", "rb") as f:
                    if want in f.read() + b"\0":
                        out.append(int(d))
            except OSError:
                pass
    return out


def wait_prefix(pfx, wine, timeout=6 * 3600):
    """Wait until every Wine program of the prefix has ended (wineserver -w, or watching the processes)."""
    ws = wineserver_for(wine)
    if ws:
        subprocess.run([ws, "-w"], env=wine_env(pfx), timeout=timeout)
        return
    end = time.time() + timeout
    while prefix_pids(pfx) and time.time() < end:
        time.sleep(0.5)


def kill_prefix(pfx, wine):
    ws = wineserver_for(wine)
    if ws:
        subprocess.run([ws, "-k"], env=wine_env(pfx), timeout=60)
        return
    import signal
    for pid in prefix_pids(pfx):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


def has_32bit(roots=LIB_ROOTS):
    """True when Wine can run 32-bit Windows programs (nearly every game before 2010 is 32-bit).
    Debian/Ubuntu need the wine32:i386 package for that; Fedora's wine has it built in."""
    for r in roots:
        for pat in ("wine/i386-windows/kernel32.dll", "*/wine/i386-windows/kernel32.dll"):
            if glob.glob(os.path.join(r, pat)):
                return True
    return False


def package_kind():
    if shutil.which("dpkg") and shutil.which("apt-get"):
        return "deb"
    if shutil.which("dnf") or shutil.which("dnf5"):
        return "rpm"
    return None


def support_script(kind):
    """What 'Add Windows game support' runs as root (through pkexec: the system asks for the password).
    Only the distribution's own signed packages."""
    if kind == "deb":
        return ("set -e\n"
                "dpkg --add-architecture i386\n"
                "apt-get update\n"
                "DEBIAN_FRONTEND=noninteractive apt-get install -y wine wine32:i386 fluidsynth fluid-soundfont-gm\n")
    if kind == "rpm":
        return "set -e\ndnf install -y wine fluidsynth fluid-soundfont-gm\n"
    raise RuntimeError("Unknown Linux family: install Wine with your software centre.")


def status():
    wine = find_wine()
    st = {"wine": bool(wine), "version": "", "win32": has_32bit() if wine else False, "kind": package_kind(),
          "pkexec": bool(shutil.which("pkexec"))}
    if wine:
        try:
            st["version"] = subprocess.run([wine, "--version"], capture_output=True, text=True,
                                           timeout=20).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    st["ready"] = st["wine"] and st["win32"]
    st["vulkan"] = wineextras.vulkan_ready()            # DXVK needs it
    return st


def run_root(script, log, what, hint=""):
    """Run a shell script as root through pkexec (the system asks for the password). Blocks; raises on failure."""
    if not shutil.which("pkexec"):
        raise RuntimeError(f"pkexec is missing: install {what} with your software centre instead.")
    r = subprocess.run(["pkexec", "/bin/sh", "-c", script], capture_output=True, text=True, timeout=3600)
    if log:
        try:
            os.makedirs(os.path.dirname(log), exist_ok=True)
            with open(log, "a", encoding="utf-8") as f:
                f.write(f"--- {what} {time.ctime()}\n{script}\n{r.stdout}{r.stderr}\n")
        except OSError:
            pass
    if r.returncode in (126, 127):
        raise RuntimeError("Cancelled: the password window was closed.")
    if r.returncode:
        raise RuntimeError(f"Installing {what} failed: " + (r.stderr or r.stdout).strip()[-300:] + hint)
    return f"{what} is installed." + hint


def add_support(log=None):
    """Install Wine with 32-bit support (distribution packages only)."""
    return run_root(support_script(package_kind()), log, "Windows game support")


# ---------------------------------------------------------------- the per-game prefix
def wine_env(pfx, base=None):
    env = dict(os.environ if base is None else base)
    extra = wineextras.overrides(pfx)            # cnc-ddraw / DXVK switched on for this game
    env.update(WINEPREFIX=pfx, WINEDEBUG="-all", WINEDLLOVERRIDES=OVERRIDES + (";" + extra if extra else ""))
    return env


def _reg(wine, env, run, *args):
    return run([wine, "reg", "add", *args, "/f"], env=env, capture_output=True, text=True, timeout=120)


def init_prefix(pfx, version=DEFAULT_VERSION, wine=None, run=subprocess.run):
    """Create the game's Wine folder once (wineboot), close it off from the user's files, set the Windows
    version Wine pretends to be."""
    wine = wine or find_wine()
    if not wine:
        raise RuntimeError("Wine is not installed: press 'Add Windows game support' first.")
    env = wine_env(pfx)
    if not os.path.exists(os.path.join(pfx, "system.reg")):
        os.makedirs(pfx, exist_ok=True)
        run([wine, "wineboot", "-i"], env=env, capture_output=True, text=True, timeout=600)
        if run is subprocess.run:
            wait_prefix(pfx, wine, 600)
        if not os.path.exists(os.path.join(pfx, "system.reg")):
            raise RuntimeError("Wine could not set up its folder for this game (wineboot failed).")
    _close_off(pfx)
    version = version if version in VERSIONS else DEFAULT_VERSION
    mark = os.path.join(pfx, ".cdas-version")
    if _read(mark) != version:
        _reg(wine, env, run, "HKCU\\Software\\Wine", "/v", "Version", "/t", "REG_SZ", "/d", version)
        _write(mark, version)
    return pfx


def _close_off(pfx):
    z = os.path.join(pfx, "dosdevices", "z:")
    if os.path.lexists(z):
        os.remove(z)
    for user in glob.glob(os.path.join(pfx, "drive_c", "users", "*")):
        for n in os.listdir(user):
            p = os.path.join(user, n)
            if os.path.islink(p):
                os.remove(p)
                os.makedirs(p, exist_ok=True)


def _read(p):
    try:
        return open(p, encoding="utf-8").read().strip()
    except OSError:
        return None


def _write(p, text):
    with open(p, "w", encoding="utf-8") as f:
        f.write(text + "\n")


def attach_cd(pfx, mount_folder, label, serial, wine=None, run=subprocess.run, device=None):
    """Make drive D: of the prefix the mounted disc, as a CD-ROM with the disc's label and serial.
    device: the CDEmu drive (/dev/srN) holding the disc; Wine then reads it like a real drive, CD music too."""
    wine = wine or find_wine()
    cd = os.path.join(os.path.dirname(pfx), "cd")
    os.makedirs(cd, exist_ok=True)
    for n in os.listdir(cd):                          # links from an earlier mount (the folder may have moved)
        p = os.path.join(cd, n)
        if os.path.islink(p) or n in (".windows-label", ".windows-serial"):
            os.remove(p)
    for n in os.listdir(mount_folder):
        os.symlink(os.path.join(mount_folder, n), os.path.join(cd, n))
    _write(os.path.join(cd, ".windows-label"), re.sub(r"[\x00-\x1f]", "", label or "")[:32])
    if serial and re.fullmatch(r"[0-9A-Fa-f]{4}-?[0-9A-Fa-f]{4}", serial):
        _write(os.path.join(cd, ".windows-serial"), serial.replace("-", "").lower())
    dd = os.path.join(pfx, "dosdevices")
    os.makedirs(dd, exist_ok=True)
    d = os.path.join(dd, "d:")
    if os.path.lexists(d):
        os.remove(d)
    os.symlink(cd, d)
    if os.path.lexists(d + ":"):                      # no raw device: Wine then uses the files above
        os.remove(d + ":")
    if device:
        os.symlink(device, d + ":")
    mark = os.path.join(pfx, ".cdas-cdrom")
    if not os.path.exists(mark):
        _reg(wine, wine_env(pfx), run, "HKLM\\Software\\Wine\\Drives", "/v", "d:", "/t", "REG_SZ", "/d", "cdrom",
             "/reg:64")
        _write(mark, "d: cdrom")
    return cd


# ---------------------------------------------------------------- finding the installed game
def snapshot(pfx):
    """Every .exe under C: (outside Windows itself): what was there before an install."""
    root = os.path.join(pfx, "drive_c")
    out = set()
    for dp, dns, fs in os.walk(root):
        if dp == root:
            dns[:] = [d for d in dns if d.lower() != "windows"]
        for f in fs:
            if f.lower().endswith(".exe"):
                out.add(os.path.relpath(os.path.join(dp, f), root).lower())
    return out


def lnk_target(data):
    """Target of a Windows shortcut (.lnk): LinkInfo's local base path (+ suffix), else None."""
    try:
        if len(data) < 0x4C or struct.unpack_from("<I", data, 0)[0] != 0x4C:
            return None
        flags = struct.unpack_from("<I", data, 20)[0]
        pos = 0x4C
        if flags & 0x1:                               # HasLinkTargetIDList
            pos += 2 + struct.unpack_from("<H", data, pos)[0]
        if not flags & 0x2:                           # HasLinkInfo
            return None
        size, hsize, iflags, _vol, base_off, _net, suf_off = struct.unpack_from("<7I", data, pos)
        if not iflags & 1:
            return None

        def cstr(off):
            end = data.index(b"\0", pos + off)
            return data[pos + off:end].decode("mbcs" if os.name == "nt" else "latin-1")
        path = cstr(base_off)
        if suf_off:
            path += cstr(suf_off)
        if hsize >= 0x24 and size > hsize:            # Unicode path when present
            ub = struct.unpack_from("<I", data, pos + 28)[0]
            if ub:
                start = pos + ub
                end = start
                while data[end:end + 2] != b"\0\0":
                    end += 2
                path = data[start:end].decode("utf-16-le")
        return path or None
    except (struct.error, ValueError, UnicodeDecodeError):
        return None


def _shortcuts(pfx):
    c = os.path.join(pfx, "drive_c")
    pats = ["ProgramData/Microsoft/Windows/Start Menu/**/*.lnk", "users/*/AppData/Roaming/Microsoft/Windows/Start Menu/**/*.lnk",
            "users/*/Desktop/*.lnk", "users/Public/Desktop/*.lnk"]
    seen = []
    for pat in pats:
        seen += sorted(glob.glob(os.path.join(c, pat), recursive=True))
    return seen


def find_programs(pfx, before=None):
    """The game's programs after an install: shortcut targets first (named like the shortcut), then new
    .exe files, biggest first. Uninstallers, setup and redistributable installers are left out."""
    root = os.path.join(pfx, "drive_c")
    out, have = [], set()

    def add(path, name):
        k = path.lower()
        if k not in have:
            have.add(k)
            out.append({"path": path, "name": name})
    for s in _shortcuts(pfx):
        name = os.path.splitext(os.path.basename(s))[0]
        try:
            t = lnk_target(open(s, "rb").read(65536))
        except OSError:
            continue
        if not t or not t.lower().endswith(".exe") or SKIP_LINK.search(name) or SKIP_EXE.match(t.split("\\")[-1]):
            continue
        if unix_path(pfx, t) and os.path.exists(unix_path(pfx, t)):
            add(t, name)
    after = snapshot(pfx)
    new = after - before if before is not None else after
    files = []
    for rel in new:
        real = _case_path(root, rel)
        if real and not SKIP_EXE.match(os.path.basename(real)):
            files.append((os.path.getsize(real), "C:\\" + os.path.relpath(real, root).replace("/", "\\")))
    for _, p in sorted(files, reverse=True):
        add(p, os.path.splitext(p.split("\\")[-1])[0])
    return out[:40]


def _case_path(root, rel):
    cur = root
    for part in re.split(r"[\\/]+", rel):
        if not part:
            continue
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
    return cur


def unix_path(pfx, win_path):
    """C:\\Games\\X.EXE -> <prefix>/drive_c/Games/X.EXE (real case when it exists); None outside C:."""
    m = re.match(r"^[Cc]:[\\/](.*)$", win_path or "")
    if not m:
        return None
    parts = [p for p in re.split(r"[\\/]+", m.group(1)) if p]
    if any(p in (".", "..") for p in parts):
        return None
    root = os.path.join(pfx, "drive_c")
    return _case_path(root, "/".join(parts)) or os.path.join(root, *parts)


# ---------------------------------------------------------------- running things
class Job:
    """One Wine install (or game) at a time, with its state for the page: stage working/done/error."""
    def __init__(self):
        self.state = {"stage": None, "message": "", "pkg": None}
        self.pfx = None
        self.wine = None

    def busy(self):
        return self.state.get("stage") == "working"

    def run_install(self, pfx, program, cwd, wine=None, popen=subprocess.Popen, block=False, on_done=None,
                    pkg=None, log=None):
        wine = wine or find_wine()
        env = wine_env(pfx)
        self.pfx, self.wine = pfx, wine
        self.state = {"stage": "working", "message": f"Installing with Wine: {program} is open. Follow its steps; "
                      "this page carries on when every setup window has closed.", "pkg": pkg, "started": time.time()}
        out = open(log, "ab") if log else subprocess.DEVNULL
        p = popen([wine, program], cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=out,
                  start_new_session=True)

        def wait():
            try:
                p.wait()
                wait_prefix(pfx, wine)                # its child programs too
                res = on_done() if on_done else None
                self.state.update(stage="done", message=res or "Setup has finished.")
            except Exception as e:                    # noqa: BLE001  shown to the user
                self.state.update(stage="error", message=f"Wine install: {e}")
            finally:
                if log:
                    out.close()
        if block:
            wait()
        else:
            threading.Thread(target=wait, daemon=True).start()
        return True

    def stop(self):
        """End every Wine program of the running install (wineserver -k)."""
        if self.pfx:
            kill_prefix(self.pfx, self.wine)
            self.state.update(stage="error", message="Stopped: every Wine window of this game was closed.")


def play(pfx, win_path, wine=None, popen=subprocess.Popen, log=None):
    """Start the game's program; returns at once."""
    wine = wine or find_wine()
    exe = unix_path(pfx, win_path)
    if not exe or not os.path.isfile(exe):
        raise RuntimeError(f"{win_path} is not installed in this game's Wine folder.")
    out = open(log, "ab") if log else subprocess.DEVNULL
    popen([wine, win_path], cwd=os.path.dirname(exe), env=wine_env(pfx), stdin=subprocess.DEVNULL,
          stdout=out, stderr=out, start_new_session=True)
    return True


# ---------------------------------------------------------------- app menu launcher
def _desktop_quote(arg):
    """One argument for a .desktop Exec line (Desktop Entry spec: double quotes, \\ before \" ` $ \\, %% for %)."""
    a = re.sub(r"[\x00-\x1f\x7f]", " ", str(arg))
    a = a.replace("\\", "\\\\").replace('"', '\\"').replace("`", "\\`").replace("$", "\\$").replace("%", "%%")
    return f'"{a}"' if re.search(r'[\s"\'\\`$<>~|&;*?#()]', a) else a


def launcher_path(pkg, apps_dir=None):
    apps_dir = apps_dir or os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"),
                                        "applications")
    slug = re.sub(r"[^a-z0-9]+", "-", pkg.lower()).strip("-")[:60] or "game"
    return os.path.join(apps_dir, f"cd-archive-station-play-{slug}.desktop")


def write_launcher(pkg, disc, title, apps_dir=None, icon="cd-archive-station"):
    """A Play entry in the desktop's app menu. It runs this app with --play, which mounts the disc first."""
    p = launcher_path(pkg, apps_dir)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    name = re.sub(r"[\x00-\x1f\x7f]+", " ", title or pkg).strip()[:80]
    text = ("[Desktop Entry]\nType=Application\n"
            f"Name={name}\n"
            f"Comment=Play {name} (mounts the archived disc first)\n"
            f"Exec=cd-archive-station --play {_desktop_quote(pkg)} {int(disc)}\n"
            f"Icon={icon}\nTerminal=false\nCategories=Game;\n")
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(p, 0o755)
    return p


def rename_launcher(src, dst, title, apps_dir=None):
    """After a game is renamed in the library: its menu entry (if it has one) plays the new name. Returns the
    new entry's path, or None when the game had no entry."""
    old = launcher_path(src, apps_dir)
    if not os.path.exists(old):
        return None
    m = re.search(r"^Exec=.*\s(\d+)\s*$", open(old, encoding="utf-8", errors="replace").read(), re.M)
    os.remove(old)
    return write_launcher(dst, m.group(1) if m else 1, title, apps_dir)


def remove_launcher(pkg, apps_dir=None):
    p = launcher_path(pkg, apps_dir)
    if os.path.exists(p):
        os.remove(p)
        return True
    return False
