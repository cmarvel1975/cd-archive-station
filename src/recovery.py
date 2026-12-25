"""Recovery files (PAR2) for saved disc images: repair bit rot without a second copy.

The library health check (fixity.py) finds a saved file whose SHA-256 no longer matches the one written when
the disc was read. On its own it can only say so. With PAR2 recovery files next to the image, the damaged file
can be rebuilt: PAR2 (Reed-Solomon recovery blocks, the format Usenet and archivists have used for 20 years)
repairs any damage smaller than the recovery data, wherever it is in the file.

* create  after a read, par2 makes <base>.par2 + one <base>.volNN+MM.par2 holding PERCENT % of the image's size
          as recovery data (5 % of a 700 MB CD = about 35 MB), covering every file in the disc's .hashes.txt
* verify  par2 says whether the files are intact, damaged but repairable, or beyond repair
* repair  par2 rebuilds the damaged files; the damaged copies it keeps aside (name.1) are removed only after
          the repaired file matches the SHA-256 in .hashes.txt again, so a repair can never make things worse

The recovery files are derived data, not part of the preservation master: they are not in .hashes.txt.
par2 is par2cmdline-turbo (GPL-2) on Windows, the distribution's par2 on Linux, run as a separate program.
"""
import glob
import os
import subprocess

import fixity

DEFAULT_PERCENT = 5
TIMEOUT_S = 3 * 3600
# par2cmdline exit codes
OK, REPAIRABLE, NOT_REPAIRABLE = 0, 1, 2


def _kw():
    return {"creationflags": 0x08000000} if os.name == "nt" else {}


def master_files(ddir):
    """{name: (size, sha256)} of every file the disc folder's .hashes.txt lists and that is there."""
    out = {}
    for m in glob.glob(os.path.join(glob.escape(ddir), "*.hashes.txt")):
        for name, v in fixity.read_manifest(m).items():
            if os.path.isfile(os.path.join(ddir, name)):
                out[name] = v
    return out


def index_file(ddir):
    """The main .par2 file of a disc folder (not a .volNN+MM.par2), or None."""
    c = sorted(p for p in glob.glob(os.path.join(glob.escape(ddir), "*.par2")) if ".vol" not in os.path.basename(p))
    return c[0] if c else None


def has(ddir):
    return index_file(ddir) is not None


def create(ddir, base, exe, percent=DEFAULT_PERCENT, run=subprocess.run):
    """Make recovery files for a disc folder. Returns {"made": bool, "files": [...], "bytes": n, "note": str}."""
    names = sorted(master_files(ddir))
    if not names:
        return {"made": False, "note": "no recovery files: the folder has no checksum list"}
    if percent <= 0:
        return {"made": False, "note": "recovery files are turned off in Settings"}
    for old in glob.glob(os.path.join(glob.escape(ddir), "*.par2")):
        os.remove(old)
    idx = base + ".par2"
    try:
        r = run([exe, "create", "-q", f"-r{int(percent)}", "-n1", "--", idx] + names, cwd=ddir,
                capture_output=True, text=True, errors="replace", timeout=TIMEOUT_S, **_kw())
    except (OSError, subprocess.SubprocessError) as e:
        return {"made": False, "note": f"recovery files not made: {e}"}
    made = sorted(os.path.basename(p) for p in glob.glob(os.path.join(glob.escape(ddir), "*.par2")))
    if r.returncode != 0 or idx not in made:
        return {"made": False, "files": made,
                "note": f"recovery files not made (par2 exit {r.returncode}): {(r.stderr or r.stdout)[-200:].strip()}"}
    size = sum(os.path.getsize(os.path.join(ddir, f)) for f in made)
    return {"made": True, "files": made, "bytes": size, "percent": int(percent),
            "note": f"recovery files made: {size / 1e6:.0f} MB ({int(percent)} %), they can repair damage to the "
                    "saved image on disk"}


def verify(ddir, exe, run=subprocess.run):
    """"ok", "repairable", "not_repairable" or "none" (no recovery files), with par2's last words."""
    idx = index_file(ddir)
    if not idx:
        return "none", ""
    r = run([exe, "verify", "-q", "--", os.path.basename(idx)], cwd=ddir, capture_output=True, text=True,
            errors="replace", timeout=TIMEOUT_S, **_kw())
    state = {OK: "ok", REPAIRABLE: "repairable", NOT_REPAIRABLE: "not_repairable"}.get(r.returncode, "error")
    return state, (r.stdout or r.stderr or "")[-300:].strip()


def repair(ddir, exe, run=subprocess.run):
    """Repair the disc folder's files from its recovery files. Returns {"repaired": [...], "still_bad": [...],
    "state": ..., "note": str}. Only files that match their SHA-256 afterwards count as repaired."""
    idx = index_file(ddir)
    want = master_files(ddir)
    if not idx:
        return {"repaired": [], "still_bad": sorted(want), "state": "none", "note": "no recovery files for this disc"}
    bad_before = [n for n, (size, h) in want.items() if not _matches(ddir, n, size, h)]
    missing = [n for n in fixity_listed(ddir) if n not in want]
    if not bad_before and not missing:
        return {"repaired": [], "still_bad": [], "state": "ok", "note": "every file already matches its checksum"}
    r = run([exe, "repair", "-q", "--", os.path.basename(idx)], cwd=ddir, capture_output=True, text=True,
            errors="replace", timeout=TIMEOUT_S, **_kw())
    listed = fixity_listed(ddir)
    still = [n for n, (size, h) in listed.items() if not _matches(ddir, n, size, h)]
    fixed = [n for n in bad_before + missing if n not in still]
    if not still:                                # every file proven again: drop the damaged copies par2 kept
        for n in fixed:
            for p in glob.glob(os.path.join(glob.escape(ddir), glob.escape(n) + ".[0-9]*")):
                os.remove(p)
    state = "repaired" if fixed and not still else ("not_repairable" if r.returncode == NOT_REPAIRABLE else "partial")
    note = (f"repaired from recovery files: {', '.join(fixed)}" if fixed and not still else
            f"recovery files could not repair: {', '.join(still)}" + (f" ({len(fixed)} other file(s) repaired)" if fixed else ""))
    return {"repaired": fixed, "still_bad": still, "state": state, "note": note}


def fixity_listed(ddir):
    """{name: (size, sha256)} of every file the .hashes.txt lists, present or not."""
    out = {}
    for m in glob.glob(os.path.join(glob.escape(ddir), "*.hashes.txt")):
        out.update(fixity.read_manifest(m))
    return out


def _matches(ddir, name, size, sha):
    p = os.path.join(ddir, name)
    return os.path.isfile(p) and size in (None, os.path.getsize(p)) and fixity.sha256(p) == sha
