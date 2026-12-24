"""Optional Wine add-ons for old games, switched on per game on Mount & Play (Linux):

* cnc-ddraw (MIT, FunkyFr3sh/cnc-ddraw): a DirectDraw replacement for 2D games from about 1995-2005 that show
  a black, flickering or tiny screen; it draws through OpenGL with proper scaling. It sits beside the game's
  program (the game loads ddraw.dll from its own folder first).
* DXVK (zlib, doitsujin/dxvk): Direct3D 8, 9, 10 and 11 on Vulkan, usually much faster than Wine's own
  OpenGL route for 3D games from about 2000 on. It goes into the game's Wine folder (system32, and syswow64
  for a 64-bit one) and needs a Vulkan driver.

Both are pinned releases, checked by SHA-256 before use and unpacked without leaving their folder. Switching
one on keeps the files it replaces (the game's own ddraw.dll, Wine's own Direct3D DLLs) and switching it off
puts them back, so the game's Wine folder ends up exactly as before. The DLL overrides that make Wine load
them are stored in the prefix (.cdas-extras.json) and added by winerun.wine_env to every install, Play and
app-menu start. (CD music for games is handled by CDEmu, a real virtual drive Wine plays from, so no winmm
replacement is used: the known ones are unmaintained and have no licence.)
"""
import glob
import hashlib
import io
import json
import os
import hostos
import shutil
import tarfile
import zipfile

EXTRAS = {
    "cncddraw": {"name": "cnc-ddraw", "version": "7.1.0.0", "license": "MIT", "kind": "zip",
                 "url": "https://github.com/FunkyFr3sh/cnc-ddraw/releases/download/v7.1.0.0/cnc-ddraw.zip",
                 "sha256": "0b13ab89a64c9918189b1dadd449ef6ed3cb3b7b19cabd96d8adbd95505bb908"},
    "dxvk": {"name": "DXVK", "version": "3.2.1", "license": "zlib", "kind": "tar.gz",
             "url": "https://github.com/doitsujin/dxvk/releases/download/v3.2.1/dxvk-3.2.1.tar.gz",
             "sha256": "18798917339c189a6b310f7f72a52fb85bbffc3b2c947b7934b5d271e522405c"},
}
DXVK_DLLS = ("d3d8", "d3d9", "d3d10core", "d3d11", "dxgi")
CNC_FILES = ("ddraw.dll", "ddraw.ini")
STATE = ".cdas-extras.json"
BACKUP = ".cdas-extras-backup"
VULKAN_ROOTS = ("/usr/lib", "/usr/lib64", "/usr/lib32", "/usr/local/lib", "/lib", "/lib64")


# ---------------------------------------------------------------- download once, check, unpack safely
def _safe(root, name):
    p = os.path.normpath(os.path.join(root, name))
    return p if p.startswith(os.path.normpath(root) + os.sep) else None


def _unpack(data, kind, dest):
    if kind == "zip":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for i in z.infolist():
                p = _safe(dest, i.filename)
                if not p or i.is_dir():
                    continue
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with z.open(i) as s, open(p, "wb") as o:
                    shutil.copyfileobj(s, o)
        return
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as t:
        for m in t.getmembers():
            p = _safe(dest, m.name)
            if not p or not m.isfile():
                continue                                  # no links, devices or paths outside the folder
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with t.extractfile(m) as s, open(p, "wb") as o:
                shutil.copyfileobj(s, o)


def fetch(key, cache_dir, get, spec=None):
    """Folder with the unpacked release, downloading and checking it the first time."""
    spec = spec or EXTRAS[key]
    out = os.path.join(cache_dir, f"{key}-{spec['version']}")
    if os.path.exists(os.path.join(out, ".ok")):
        return out
    data = get(spec["url"], 600)
    got = hashlib.sha256(data).hexdigest()
    if got != spec["sha256"]:
        raise RuntimeError(f"the {spec['name']} download does not match its known checksum (got {got[:12]}…); "
                           "nothing was installed")
    tmp = out + ".part"
    hostos.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    _unpack(data, spec["kind"], tmp)
    with open(os.path.join(tmp, ".ok"), "w") as f:
        f.write(spec["sha256"])
    hostos.rmtree(out, ignore_errors=True)
    os.replace(tmp, out)
    return out


# ---------------------------------------------------------------- per-prefix state
def _load(pfx):
    try:
        with open(os.path.join(pfx, STATE), encoding="utf-8") as f:
            st = json.load(f)
        return st if isinstance(st, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(pfx, st):
    p = os.path.join(pfx, STATE)
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(st, f, indent=1)
    os.replace(p + ".tmp", p)


def enabled(pfx):
    return set(_load(pfx))


def overrides(pfx):
    """The DLL overrides the switched-on extras need, for WINEDLLOVERRIDES ("" when none)."""
    return ";".join(v.get("overrides", "") for _, v in sorted(_load(pfx).items()) if v.get("overrides"))


def _place(pfx, src, dest, rec):
    """Copy src over dest, keeping whatever was at dest (once) so switching off can put it back."""
    if dest not in rec["files"]:
        if os.path.exists(dest):
            bdir = os.path.join(pfx, BACKUP)
            os.makedirs(bdir, exist_ok=True)
            b = os.path.join(bdir, hashlib.sha1(dest.encode()).hexdigest()[:16] + "_" + os.path.basename(dest))
            shutil.copy2(dest, b)
            rec["backups"][dest] = b
        rec["files"].append(dest)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    shutil.copyfile(src, dest)


def _find(root, *parts):
    hits = glob.glob(os.path.join(root, "*", *parts)) + glob.glob(os.path.join(root, *parts))
    return hits[0] if hits else None


def enable(key, pfx, game_dir, cache_dir, get, spec=None):
    """Switch an extra on for one game's prefix (game_dir: the folder of the game's program, for cnc-ddraw)."""
    if key not in EXTRAS:
        raise RuntimeError("unknown extra")
    st = _load(pfx)
    rec = st.get(key) or {"files": [], "backups": {}}
    if key == "cncddraw":
        if not game_dir or not os.path.isdir(game_dir):
            raise RuntimeError("install the game and pick its program first: cnc-ddraw goes beside it")
        src = fetch(key, cache_dir, get, spec)
        for n in CNC_FILES:
            s = _find(src, n)
            if not s:
                raise RuntimeError(f"the cnc-ddraw download has no {n}")
            _place(pfx, s, os.path.join(game_dir, n), rec)
        rec["overrides"] = "ddraw=n,b"
    else:
        src = fetch(key, cache_dir, get, spec)
        win = os.path.join(pfx, "drive_c", "windows")
        wow = os.path.join(win, "syswow64")
        halves = [("x64", os.path.join(win, "system32")), ("x32", wow)] if os.path.isdir(wow) else \
            [("x32", os.path.join(win, "system32"))]
        for arch, folder in halves:
            for d in DXVK_DLLS:
                s = _find(src, arch, d + ".dll")
                if s:
                    _place(pfx, s, os.path.join(folder, d + ".dll"), rec)
        if not rec["files"]:
            raise RuntimeError("the DXVK download has no DLLs for this Wine folder")
        rec["overrides"] = ",".join(DXVK_DLLS) + "=n,b"
    rec["version"] = (spec or EXTRAS[key])["version"]
    st[key] = rec
    _save(pfx, st)
    return rec


def disable(key, pfx):
    """Switch an extra off: remove its files and put back what they replaced."""
    st = _load(pfx)
    rec = st.pop(key, None)
    if not rec:
        return False
    for dest in rec.get("files", []):
        b = rec.get("backups", {}).get(dest)
        try:
            if b and os.path.exists(b):
                shutil.copyfile(b, dest)
                os.remove(b)
            elif os.path.exists(dest):
                os.remove(dest)
        except OSError:
            pass
    _save(pfx, st)
    return True


def vulkan_ready(roots=VULKAN_ROOTS):
    """A Vulkan loader is installed (DXVK needs it; the graphics driver provides the rest)."""
    return any(glob.glob(os.path.join(r, "libvulkan.so.1")) or glob.glob(os.path.join(r, "*", "libvulkan.so.1"))
               for r in roots)       # /usr/lib64 (Fedora) or /usr/lib/x86_64-linux-gnu (Debian, Ubuntu)
