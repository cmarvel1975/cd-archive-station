"""Compact copy of a saved disc as a MAME CHD (chdman createcd): about half the size, one file, and what
emulators such as MAME, DuckStation, PCSX2, Flycast and RetroArch open directly.

The CHD is an extra copy next to the preservation master (CUE/BIN), never a replacement. It is kept only
once it is proven to give back the same bytes:

* chdman verify    checks the CHD's own internal SHA-1
* round trip       chdman extractcd unpacks it again into a scratch folder, and the unpacked data must have
                   the same SHA-1 as the master's track files read one after another

A CHD that fails either check is deleted, so a CHD in the library always means "proven identical".
<base>.chd.json records the result. chdman is MAME's tool (BSD-3-Clause), run as a separate program.
"""
import hashlib
import json
import os
import re
import hostos
import shutil
import subprocess
import tempfile
import time

TIMEOUT_S = 2 * 3600


def _kw():
    return {"creationflags": 0x08000000} if os.name == "nt" else {}


def cue_files(cue):
    """The FILE entries of a cue sheet, as paths next to it, in order."""
    out = []
    with open(cue, encoding="utf-8-sig", errors="replace") as f:
        for line in f:
            m = re.match(r'\s*FILE\s+"([^"]+)"', line, re.I) or re.match(r"\s*FILE\s+(\S+)", line, re.I)
            if m:
                out.append(os.path.join(os.path.dirname(cue), m.group(1)))
    return out


def sha1_of(paths):
    h = hashlib.sha1()
    for p in paths:
        with open(p, "rb") as f:
            for blk in iter(lambda: f.read(1 << 20), b""):
                h.update(blk)
    return h.hexdigest()


def _run(args, timeout=TIMEOUT_S):
    r = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=timeout, **_kw())
    return r.returncode, ((r.stderr or "") + (r.stdout or "")).strip()


def chd_path(ddir, base):
    return os.path.join(ddir, base + ".chd")


def has(ddir, base):
    return os.path.isfile(chd_path(ddir, base))


def make(ddir, base, chdman, progress=print):
    """Make and prove <base>.chd from <base>.cue. Returns {"made": bool, "note": str, ...}; never raises for
    a failed tool run (a missing cue or chdman is a note, too)."""
    cue = os.path.join(ddir, base + ".cue")
    if not os.path.isfile(cue):
        return {"made": False, "note": "compact copy not made: the disc has no cue sheet"}
    files = cue_files(cue)
    if not files or not all(os.path.isfile(p) for p in files):
        return {"made": False, "note": "compact copy not made: a track file named in the cue sheet is missing"}
    out = chd_path(ddir, base)
    tmp = out + ".part"
    t0 = time.time()
    progress("Making the compact copy (CHD)")
    rc, msg = _run([chdman, "createcd", "-i", cue, "-o", tmp, "-f"])
    if rc != 0 or not os.path.isfile(tmp):
        _rm(tmp)
        return {"made": False, "note": f"compact copy not made: chdman createcd failed: {msg[-300:]}"}
    progress("Checking the compact copy (chdman verify)")
    rc, msg = _run([chdman, "verify", "-i", tmp])
    if rc != 0:
        _rm(tmp)
        return {"made": False, "note": f"compact copy deleted: chdman verify failed: {msg[-300:]}"}
    progress("Unpacking the compact copy again to prove it gives back the same bytes")
    want = sha1_of(files)
    work = tempfile.mkdtemp(prefix="chd-", dir=ddir)
    try:
        rc, msg = _run([chdman, "extractcd", "-i", tmp, "-o", os.path.join(work, "x.cue"),
                        "-ob", os.path.join(work, "x.bin"), "-f"])
        got = sha1_of(cue_files(os.path.join(work, "x.cue"))) if rc == 0 and os.path.isfile(
            os.path.join(work, "x.cue")) else None
    finally:
        hostos.rmtree(work, ignore_errors=True)
    if got != want:
        _rm(tmp)
        why = f"chdman extractcd failed: {msg[-300:]}" if got is None else "the unpacked data differs from the master"
        return {"made": False, "note": f"compact copy deleted: {why}", "master_sha1": want, "roundtrip_sha1": got}
    os.replace(tmp, out)
    src = sum(os.path.getsize(p) for p in files)
    size = os.path.getsize(out)
    res = {"made": True, "file": os.path.basename(out), "size": size, "master_size": src,
           "master_sha1": want, "roundtrip_sha1": got, "seconds": round(time.time() - t0, 1),
           "note": f"compact copy {os.path.basename(out)}: {size / max(src, 1):.0%} of the image's size, "
                   "proven to unpack to the same bytes"}
    try:
        with open(out + ".json", "w", encoding="utf-8") as f:
            json.dump(res, f, indent=1)
    except OSError:
        pass
    return res


def _rm(p):
    try:
        os.remove(p)
    except OSError:
        pass
