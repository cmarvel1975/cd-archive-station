"""Add a downloaded game: copy a disc image someone shared (BIN/CUE or ISO plus its .hashes.txt/.dat)
into the library's original\\ folder, so Library, Mount & Play and Sharing see it like a disc read here.

Nothing is changed in the source folder. If the image came with a .hashes.txt, every file is checked
against it after the copy, so a damaged or incomplete download is reported instead of filed as good.
"""
import csv
import json
import os
import re
import shutil
import time

IMAGE_EXT = (".cue", ".iso")
SIDE_EXT = (".cue", ".iso", ".dat", ".hashes.txt", ".md5", ".sha1", ".sfv")


def _stem(name):
    n = os.path.basename(name)
    for ext in (".hashes.txt",) + SIDE_EXT + (".bin",):
        if n.lower().endswith(ext):
            n = n[: -len(ext)]
            break
    return re.sub(r" \(Track \d+\)$", "", n)


def safe_package(text):
    s = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_")
    return s[:60] or "Imported_Game"


def cue_files(cue):
    """Files a CUE sheet points at (same folder only)."""
    out = []
    try:
        for line in open(cue, encoding="utf-8", errors="replace"):
            m = re.match(r'\s*FILE\s+"([^"]+)"', line, re.I) or re.match(r"\s*FILE\s+(\S+)", line, re.I)
            if m:
                out.append(os.path.basename(m.group(1)))
    except OSError:
        pass
    return out


def scan(path):
    """What would be imported for the picked file: package, title, disc number and the files."""
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        raise ValueError("That file doesn't exist.")
    folder, stem = os.path.dirname(path), _stem(path)
    names = os.listdir(folder)
    files = {n for n in names if _stem(n) == stem and (n.lower().endswith(SIDE_EXT) or n.lower().endswith(".bin"))}
    for n in list(files):
        if n.lower().endswith(".cue"):
            files |= {f for f in cue_files(os.path.join(folder, n)) if f in names}
    if not any(n.lower().endswith(IMAGE_EXT) for n in files):
        raise ValueError("No .cue or .iso image found next to that file.")
    for n in [n for n in files if n.lower().endswith(".cue")]:
        missing = [f for f in cue_files(os.path.join(folder, n)) if f not in names]
        if missing:
            raise ValueError(f"The CUE sheet needs {', '.join(missing)}, which isn't in that folder (still downloading?).")
    m = re.match(r"(.+?)_Disc_(\d+)$", stem)
    pkg, disc = (m.group(1), int(m.group(2))) if m else (safe_package(stem), 1)
    return {"source": folder, "stem": stem, "package": pkg, "title": pkg.replace("_", " "), "disc": disc,
            "files": [{"name": n, "size": os.path.getsize(os.path.join(folder, n))} for n in sorted(files)]}


def do_import(path, original_root, title=None, package=None, disc=None, log=print):
    """Copy into original\\<package>\\Disc_NN. Returns {package, disc, dest, files}."""
    s = scan(path)
    pkg = safe_package(package or s["package"])
    disc = int(disc or s["disc"])
    base = f"{pkg}_Disc_{disc:02d}"
    dest = os.path.join(original_root, pkg, f"Disc_{disc:02d}")
    if os.path.isdir(dest) and os.listdir(dest):
        raise ValueError(f"{pkg} disc {disc} is already in the library.")
    part = dest + ".importing"
    shutil.rmtree(part, ignore_errors=True)
    os.makedirs(part)
    renamed = {}
    for f in s["files"]:
        n = f["name"]
        new = n
        if s["stem"] != base and _stem(n) == s["stem"] and not n.lower().endswith(".bin"):
            new = base + n[len(s["stem"]):]          # name the image like the library does; BINs keep
        renamed[n] = new                             # their names because the CUE refers to them
        log(f"Copying {n}")
        shutil.copy2(os.path.join(s["source"], n), os.path.join(part, new))
    for n, new in renamed.items():                   # keep the hash list in step with renamed files
        if new.endswith((".hashes.txt", ".dat")):
            p = os.path.join(part, new)
            txt = open(p, encoding="utf-8", errors="replace").read()
            for a, b in renamed.items():
                if a != b:
                    txt = txt.replace(a, b)
            open(p, "w", encoding="utf-8").write(txt)
    if os.path.isdir(dest):
        os.rmdir(dest)
    os.replace(part, dest)
    st = os.path.join(original_root, pkg, ".package_state.json")
    if not os.path.exists(st):
        json.dump({"status": "COMPLETE", "imported": time.strftime("%Y-%m-%d %H:%M:%S")}, open(st, "w"))
    return {"package": pkg, "title": title or s["title"], "disc": disc, "dest": dest, "base": base,
            "files": list(renamed.values()), "source": s["source"]}


def add_inventory_row(inv_path, fields, r, check):
    """One INVENTORY.csv row for an imported disc (replaces an earlier row for the same disc)."""
    rows = []
    if os.path.exists(inv_path):
        with open(inv_path, encoding="utf-8-sig", newline="") as f:
            rows = [x for x in csv.DictReader(f)
                    if not (x["software_package"] == r["package"] and str(x["disc_number"]) == str(r["disc"]))]
    img = next((f for f in r["files"] if f.endswith(".cue")), None) or next((f for f in r["files"] if f.endswith(".iso")), "")
    has_hashes = any(f.endswith(".hashes.txt") for f in r["files"])
    row = {k: "" for k in fields}
    row.update(software_package=r["package"], title=r["title"], disc_number=r["disc"], disc_kind="CD",
               image_filename=img, image_format="BIN/CUE" if img.endswith(".cue") else "ISO",
               image_size_bytes=sum(os.path.getsize(os.path.join(r["dest"], f)) for f in r["files"]),
               imaging_date=time.strftime("%Y-%m-%d %H:%M:%S"),
               verification_status=("VERIFIED" if check.get("ok") else "ERRORS") if has_hashes else "IMPORTED",
               notes=f"imported from {r['source']}" + ("" if has_hashes else " (no hash list came with it, so not checked)"),
               copies="original")
    rows.append(row)
    with open(inv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    return row
