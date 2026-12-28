"""Off-site vault: a proven copy of the whole library on another disk, to take away from the building.

Owner, 12-25: "We need valid off site backup and it has to be near exact", on a disk taken off-site.

- copy(): every library file is copied to <drive>/CDArchiveVault/<same path>, hashed while it is read and hashed
  again from the vault disk after writing; only a file whose two SHA-256 match is kept (written to a .vaultpart
  name first, so a pulled cable never leaves half a file under the real name). Only new or changed files are
  copied the next time.
- A disc image whose library copy no longer matches the checksum list written when it was read (bit rot) is never
  copied over the vault's good copy: the copy says so instead.
- A changed file (an updated record or report) keeps its older version under _older/<date>/.
- Files deleted from the library stay in the vault: an archive does not lose things on its own.
- The vault carries its own SHA256SUMS.txt (checkable with `sha256sum -c` or any checksum tool, no app needed)
  and a README.txt that says how to restore.
- verify() re-reads every vault file against the list; restore_test() copies a few files back and compares them.
"""
import datetime
import hashlib
import json
import os
import random
import shutil
import sys
import tempfile
import time

import fixity

VAULT_DIR = "CDArchiveVault"
INDEX = "vault.json"
SUMS = "SHA256SUMS.txt"
OLDER = "_older"
PART = ".vaultpart"
SKIP_DIRS = {"downloads", "play", "__pycache__"}       # in-progress downloads and mounted play folders
SKIP_SUFFIX = (".part", ".tmpdl", PART)
VERIFY_DAYS = 30
MARGIN = 256 << 20                                     # keep a little free space on the vault disk
CHUNK = 8 << 20

README = """CD Archive Station vault
========================

This folder is a copy of a CD Archive Station library, made by the app's "Copy to vault".

Every file here was checked after it was written: its SHA-256 matched the library file it came from.
SHA256SUMS.txt lists every file with its SHA-256. To check this vault without the app:

  Linux / macOS:  cd CDArchiveVault && sha256sum -c SHA256SUMS.txt
  Windows:        open CD Archive Station, Vault, "Check the vault"
                  (or: Get-FileHash -Algorithm SHA256 <file> for single files)

To restore: copy the folders back into the library folder (original, fixed, books, audio, movies, ...).
_older holds earlier versions of files that changed (records, reports), by date.
"""


class VaultError(Exception):
    pass


def _now():
    return time.time()


def vault_root(drive):
    return os.path.join(drive, VAULT_DIR)


def _load(root):
    try:
        with open(os.path.join(root, INDEX), encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d.get("files"), dict):
            return d
    except (OSError, ValueError):
        pass
    return {"version": 1, "files": {}, "created": _now()}


def _save(root, idx):
    p = os.path.join(root, INDEX)
    tmp = p + PART
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(idx, f, indent=0)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, p)


def _write_sums(root, idx):
    tmp = os.path.join(root, SUMS + PART)
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        for rel in sorted(idx["files"]):
            f.write(f"{idx['files'][rel]['sha256']}  {rel}\n")
    os.replace(tmp, os.path.join(root, SUMS))
    with open(os.path.join(root, "README.txt"), "w", encoding="utf-8") as f:
        f.write(README)


def library_files(lib):
    """(relative path with / separators, full path) for every file worth archiving."""
    lib = os.path.abspath(lib)
    for d, dirs, files in os.walk(lib):
        rel_d = os.path.relpath(d, lib)
        top = rel_d.split(os.sep)[0] if rel_d != "." else ""
        if top in SKIP_DIRS:
            dirs[:] = []
            continue
        dirs[:] = sorted(x for x in dirs if not x.startswith(".") and not (rel_d == "." and x in SKIP_DIRS)
                         and x != VAULT_DIR)
        for f in sorted(files):
            if f.startswith(".") or f.endswith(SKIP_SUFFIX):
                continue
            full = os.path.join(d, f)
            if os.path.islink(full):
                continue
            yield os.path.relpath(full, lib).replace(os.sep, "/"), full


def known_hashes(lib):
    """{relative path: sha256} from the checksum lists written when each disc was read (fixity)."""
    out = {}
    lib = os.path.abspath(lib)
    for m in fixity.manifests(lib):
        d = os.path.dirname(m)
        try:
            for name, (_, h) in fixity.read_manifest(m).items():
                out[os.path.relpath(os.path.join(d, name), lib).replace(os.sep, "/")] = h
        except OSError:
            pass
    return out


def _hash_file(path, tick=None, stop=None):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(CHUNK), b""):
            h.update(b)
            if tick:
                tick(len(b))
            if stop and stop():
                return None
    return h.hexdigest()


def _free(path):
    return shutil.disk_usage(path).free


def _matches_hash(path, expected):
    """A stat match is not enough: prove the existing vault bytes before skipping a copy."""
    if not expected:
        return False
    try:
        return _hash_file(path) == expected
    except OSError:
        return False


def _inside(child, parent):
    child, parent = os.path.realpath(child), os.path.realpath(parent)
    return child == parent or child.startswith(parent.rstrip(os.sep) + os.sep)


def copy(lib, drive, progress=None, stop=None, free=_free, same_ok=False):
    """Copy the library into the vault on `drive`. Returns {copied, unchanged, bytes, errors, only_in_vault,
    stopped}. progress(dict) gets {stage, done, total, file}."""
    say = progress or (lambda d: None)
    stop = stop or (lambda: False)
    if not os.path.isdir(drive):
        raise VaultError("That drive or folder isn't there. Plug the vault disk in and pick it again.")
    if _inside(drive, lib):
        raise VaultError("The vault can't be inside the library folder: pick another disk.")
    if not same_ok and same_disk(drive, lib):
        raise VaultError("That is the same disk as the library, so it isn't an off-site copy: losing that disk would "
                         "lose both. Plug in a separate external hard drive and pick it.")
    root = vault_root(drive)
    idx = _load(root) if os.path.isdir(root) else {"version": 1, "files": {}, "created": _now()}
    known = known_hashes(lib)
    todo, unchanged, seen = [], 0, set()
    for rel, full in library_files(lib):
        seen.add(rel)
        try:
            st = os.stat(full)
        except OSError:
            continue
        e = idx["files"].get(rel)
        dest = os.path.join(root, *rel.split("/"))
        if (e and e["size"] == st.st_size and abs(e.get("mtime", 0) - st.st_mtime) < 2 and not e.get("bad")
                and os.path.isfile(dest) and os.path.getsize(dest) == st.st_size
                and _matches_hash(dest, e.get("sha256"))):
            unchanged += 1
            continue
        todo.append((rel, full, st.st_size, st.st_mtime))
    need = sum(t[2] for t in todo)
    have = free(drive)
    if need + MARGIN > have:
        raise VaultError(f"The vault disk needs {(need + MARGIN - have) / 1024 ** 3:,.1f} GB more space "
                         f"({need / 1024 ** 3:,.1f} GB to copy, {have / 1024 ** 3:,.1f} GB free).")
    os.makedirs(root, exist_ok=True)
    total, done = need, [0]
    errors, copied, nbytes = [], 0, 0
    stamp = datetime.date.today().isoformat()
    last_save = [time.monotonic()]

    def tick(n):
        done[0] += n

    stopped = False
    for i, (rel, full, size, mtime) in enumerate(todo):
        if stop():
            stopped = True
            break
        say({"stage": "copy", "done": done[0], "total": total, "file": rel, "n": i + 1, "of": len(todo)})
        dest = os.path.join(root, *rel.split("/"))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        part = dest + PART
        try:
            h = hashlib.sha256()
            with open(full, "rb") as src, open(part, "wb") as out:
                for b in iter(lambda: src.read(CHUNK), b""):
                    h.update(b)
                    out.write(b)
                    tick(len(b))
                    if stop():
                        break
                out.flush()
                os.fsync(out.fileno())
            if stop():
                os.remove(part)
                stopped = True
                break
            got = h.hexdigest()
            if rel in known and known[rel] != got:
                os.remove(part)
                errors.append(f"{rel}: the library copy is damaged (it no longer matches the checksum taken when "
                              "the disc was read). The vault keeps its good copy; run Library health to repair it.")
                continue
            back = _hash_file(part)
            if back != got:
                os.remove(part)
                errors.append(f"{rel}: the vault disk gave back different bytes than were written. "
                              "Check the disk (cable, bad sectors) and copy again.")
                continue
            old = idx["files"].get(rel)
            if os.path.isfile(dest) and old and old.get("sha256") != got and not old.get("bad"):
                keep = os.path.join(root, OLDER, stamp, *rel.split("/"))
                os.makedirs(os.path.dirname(keep), exist_ok=True)
                os.replace(dest, keep)
            os.replace(part, dest)
            idx["files"][rel] = {"size": size, "mtime": mtime, "sha256": got, "copied": _now()}
            copied += 1
            nbytes += size
        except OSError as e:
            try:
                os.remove(part)
            except OSError:
                pass
            errors.append(f"{rel}: {e.strerror or e}")
            if getattr(e, "errno", None) in (28,):          # disk full
                break
        if time.monotonic() - last_save[0] > 20:
            _save(root, idx)
            last_save[0] = time.monotonic()
    only = sorted(r for r in idx["files"] if r not in seen)
    idx["last_copy"] = {"at": _now(), "copied": copied, "bytes": nbytes, "errors": len(errors), "stopped": stopped}
    _save(root, idx)
    _write_sums(root, idx)
    say({"stage": "done", "done": done[0], "total": total})
    return {"copied": copied, "unchanged": unchanged, "bytes": nbytes, "errors": errors, "only_in_vault": only,
            "stopped": stopped}


def verify(drive, progress=None, stop=None):
    """Re-read every vault file against its SHA-256. Returns {checked, bad, missing, stopped}."""
    say = progress or (lambda d: None)
    stop = stop or (lambda: False)
    root = vault_root(drive)
    idx = _load(root)
    files = idx["files"]
    total, done = sum(e["size"] for e in files.values()), [0]
    bad, missing, checked = [], [], 0

    def tick(n):
        done[0] += n

    stopped = False
    for i, rel in enumerate(sorted(files)):
        if stop():
            stopped = True
            break
        say({"stage": "verify", "done": done[0], "total": total, "file": rel, "n": i + 1, "of": len(files)})
        p = os.path.join(root, *rel.split("/"))
        if not os.path.isfile(p):
            missing.append(rel)
            files[rel]["bad"] = True
            continue
        h = _hash_file(p, tick, stop)
        if h is None:
            stopped = True
            break
        checked += 1
        if h != files[rel]["sha256"]:
            bad.append(rel)
            files[rel]["bad"] = True
        else:
            files[rel].pop("bad", None)
    if not stopped:
        idx["last_verify"] = {"at": _now(), "checked": checked, "bad": len(bad), "missing": len(missing)}
    _save(root, idx)
    return {"checked": checked, "bad": bad, "missing": missing, "stopped": stopped}


def restore_test(drive, work, count=5, pick=None):
    """Copy `count` vault files (biggest disc images first, then a random few) back to `work`, compare each with
    the list, then delete them. Returns {tested, failed}."""
    root = vault_root(drive)
    idx = _load(root)
    rels = sorted(idx["files"])
    if not rels:
        return {"tested": 0, "failed": []}
    imgs = [r for r in rels if r.lower().endswith((".bin", ".iso", ".img", ".chd"))]
    chosen = (pick or random.sample)(rels, min(count, len(rels)))
    if imgs and not any(c in imgs for c in chosen):
        chosen[0] = random.choice(imgs)
    parent = os.path.dirname(os.path.abspath(work))
    os.makedirs(parent, exist_ok=True)
    # Never write into a caller-owned directory: the old deterministic filenames could
    # overwrite and then delete a pre-existing file with the same name.
    scratch = tempfile.mkdtemp(prefix=os.path.basename(os.path.abspath(work)) + "-", dir=parent)
    failed = []
    try:
        for rel in chosen:
            out = os.path.join(scratch, "restore_" + hashlib.sha1(rel.encode()).hexdigest()[:10])
            try:
                shutil.copyfile(os.path.join(root, *rel.split("/")), out)
                if _hash_file(out) != idx["files"][rel]["sha256"]:
                    failed.append(rel)
            except OSError:
                failed.append(rel)
            finally:
                try:
                    os.remove(out)
                except OSError:
                    pass
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    idx["last_restore"] = {"at": _now(), "tested": len(chosen), "failed": len(failed)}
    _save(root, idx)
    return {"tested": len(chosen), "failed": failed}


def status(drive, now=None):
    root = vault_root(drive)
    if not os.path.isfile(os.path.join(root, INDEX)):
        return {"exists": False, "files": 0, "bytes": 0, "last_copy": None, "last_verify": None, "last_restore": None,
                "verify_due": False, "bad": 0}
    idx = _load(root)
    now = now or _now()
    lv = idx.get("last_verify")
    return {"exists": True, "files": len(idx["files"]), "bytes": sum(e["size"] for e in idx["files"].values()),
            "last_copy": idx.get("last_copy"), "last_verify": lv, "last_restore": idx.get("last_restore"),
            "verify_due": not lv or now - lv["at"] > VERIFY_DAYS * 86400,
            "bad": sum(1 for e in idx["files"].values() if e.get("bad"))}


def same_disk(a, b):
    """True when two paths are on one disk (a vault there is not off-site: losing that disk loses both)."""
    try:
        if os.name == "nt":
            return os.path.splitdrive(os.path.abspath(a))[0].upper() == os.path.splitdrive(os.path.abspath(b))[0].upper()
        return os.stat(a).st_dev == os.stat(b).st_dev
    except OSError:
        return False


def _windows_drives():
    import ctypes
    out = []
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    for i in range(26):
        if not mask & (1 << i):
            continue
        root = chr(65 + i) + ":\\"
        kind = ctypes.windll.kernel32.GetDriveTypeW(root)
        if kind not in (2, 3, 4):                      # removable, fixed, network (not CD drives or RAM disks)
            continue
        name = ctypes.create_unicode_buffer(261)
        fs = ctypes.create_unicode_buffer(261)
        ok = ctypes.windll.kernel32.GetVolumeInformationW(root, name, 261, None, None, None, fs, 261)
        if not ok:
            continue                                   # empty card reader slot
        out.append({"path": root, "label": name.value or "", "kind": {2: "removable", 3: "disk", 4: "network"}[kind],
                    "fs": fs.value})
    return out


def _linux_drives(mounts="/proc/mounts"):
    out = []
    try:
        lines = open(mounts, encoding="utf-8").read().splitlines()
    except OSError:
        return out
    for ln in lines:
        p = ln.split()
        if len(p) < 3:
            continue
        mp = p[1].replace("\\040", " ")
        if not mp.startswith(("/run/media/", "/media/", "/mnt/")) or p[2] in ("iso9660", "udf", "squashfs"):
            continue
        out.append({"path": mp, "label": os.path.basename(mp), "kind": "disk", "fs": p[2]})
    return out


def _mac_drives(volumes="/Volumes"):
    out = []
    try:
        names = sorted(os.listdir(volumes))
    except OSError:
        return out
    for n in names:
        p = os.path.join(volumes, n)
        if os.path.ismount(p) and os.path.realpath(p) != "/":
            out.append({"path": p, "label": n, "kind": "disk", "fs": ""})
    return out


def _listing():
    if os.name == "nt":
        return _windows_drives()
    if sys.platform == "darwin":
        return _mac_drives()
    return _linux_drives()


def drives(lib, listing=None, free=None, extra=()):
    """Disks a vault can go on, each with size, free space, whether it is the library's own disk and the vault
    status found there."""
    listing = list(listing if listing is not None else _listing())
    for x in extra:                                   # folders picked by hand: a NAS share, a synced cloud folder
        if x and not any(os.path.normcase(x) == os.path.normcase(d["path"]) for d in listing):
            listing.append({"path": x, "label": os.path.basename(x.rstrip("\\/")) or x, "kind": "folder", "fs": ""})
    out = []
    for d in listing:
        try:
            du = shutil.disk_usage(d["path"])
            total, fr = du.total, (free(d["path"]) if free else du.free)
        except OSError:
            continue
        st = status(d["path"])
        out.append(dict(d, total=total, free=fr, library_disk=same_disk(d["path"], lib), vault=st))
    return out


def library_size(lib):
    n = b = 0
    for _, full in library_files(lib):
        try:
            b += os.path.getsize(full)
            n += 1
        except OSError:
            pass
    return {"files": n, "bytes": b}
