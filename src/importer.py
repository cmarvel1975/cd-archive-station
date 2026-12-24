"""Add a downloaded game: turn a disc image someone shared into the library's own image in original\\,
so Library, Mount & Play and Sharing see it like a disc read here.

Takes CUE/BIN, ISO, CloneCD (CCD/IMG), Alcohol (MDS/MDF), Nero (NRG), ECM, CHD, a BIN with no CUE, or a
ZIP/7z/RAR holding one of them (imageconv.py does the formats). The library gets redump-style BIN/CUE
(ISO for a one-track data disc, like a disc read here), its own .hashes.txt, and a status:
VERIFIED when the tracks are bit-identical to a redump.org entry, ERRORS when data sectors fail their
error check or the download's own hash list doesn't match, IMPORTED otherwise.

Nothing is changed in the source folder.
"""
import csv
import hashlib
import json
import os
import re
import hostos
import shutil
import sys
import time
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import imageconv  # noqa: E402

IMAGE_EXT = imageconv.PICK_EXT
SIDE_EXT = (".hashes.txt", ".dat", ".md5", ".sha1", ".sfv")
_ALL_EXT = (".hashes.txt", ".bin.ecm") + SIDE_EXT + imageconv.IMAGE_EXT + imageconv.ARCHIVE_EXT + (".sub",)


def _stem(name):
    n = os.path.basename(name)
    for ext in _ALL_EXT:
        if n.lower().endswith(ext):
            n = n[: -len(ext)]
            break
    return re.sub(r" \(Track \d+\)$", "", n)


def safe_package(text):
    s = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_")
    return s[:60] or "Imported_Game"


def cue_files(cue):
    """Files a CUE sheet points at (same folder only)."""
    try:
        return imageconv._cue_files(cue)
    except OSError:
        return []


def _guess(stem):
    """Package, title and disc number from a file name: 'Game_Disc_02', 'Game (USA) (Disc 2)', 'Game CD2'."""
    m = re.match(r"(.+?)_Disc_(\d+)$", stem)
    if m:
        return m.group(1), m.group(1).replace("_", " "), int(m.group(2))
    disc = 1
    m = re.search(r"\((?:Disc|CD)\s*(\d+)[^)]*\)", stem, re.I) or re.search(r"[ _-](?:Disc|CD)[ _-]?(\d+)$", stem, re.I)
    if m:
        disc = int(m.group(1))
        stem = (stem[:m.start()] + stem[m.end():]).strip()
    title = re.sub(r"\s*\([^)]*\)", "", stem).replace("_", " ").strip() or stem
    return safe_package(title), title, disc


def _side_files(folder, stem):
    return [os.path.join(folder, n) for n in os.listdir(folder)
            if _stem(n) == stem and n.lower().endswith(SIDE_EXT)]


def scan(path):
    """What would be imported for the picked file: package, title, disc number, format and the files."""
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        raise ValueError("That file doesn't exist.")
    folder, stem = os.path.dirname(path), _stem(path)
    archive = path.lower().endswith(imageconv.ARCHIVE_EXT)
    if archive:
        files, fmt = [path], f"{os.path.splitext(path)[1][1:].upper()} archive (unpacked when you add it)"
    elif imageconv.is_dvd_iso(path):
        files = list(dict.fromkeys([path] + _side_files(folder, stem)))
        fmt = f"DVD-ROM ISO, {os.path.getsize(path) / 1e9:.1f} GB (kept as it is)"
    else:
        lay = imageconv.open_image(path)
        files, fmt = list(dict.fromkeys(lay.files + _side_files(folder, stem))), lay.describe()
        if lay.notes:
            fmt += "; " + "; ".join(lay.notes)
    pkg, title, disc = _guess(stem)
    return {"source": folder, "stem": stem, "package": pkg, "title": title, "disc": disc, "format": fmt,
            "archive": archive, "path": path,
            "files": [{"name": os.path.basename(n), "size": os.path.getsize(n)} for n in sorted(files)]}


def _check_download(folder, stem, image_files, log):
    """The download's own hash list (our .hashes.txt, .sfv, .md5): None if there is none, else list of bad files."""
    lists = [p for p in _side_files(folder, stem) if p.lower().endswith((".hashes.txt", ".sfv", ".md5"))]
    if not lists:
        return None
    bad, checked = [], 0
    for lp in lists:
        for line in open(lp, encoding="utf-8", errors="replace"):
            line = line.strip()
            if not line or line.startswith((";", "#")):
                continue
            if lp.lower().endswith(".hashes.txt"):
                if "|" not in line:
                    continue
                parts = [x.strip() for x in line.split("|")]
                name, algo, want = parts[0], "sha256", parts[5] if len(parts) > 5 else ""
            elif lp.lower().endswith(".sfv"):
                name, _, want = line.rpartition(" ")
                algo = "crc32"
            else:
                want, _, name = line.partition(" ")
                name, algo = name.lstrip(" *"), "md5"
            try:
                p = imageconv._in_folder(folder, name.strip())       # names in a list never reach outside the download
            except ValueError:
                continue
            if not os.path.isfile(p):
                continue
            log(f"Checking {name} against the download's hash list")
            checked += 1
            if algo == "crc32":
                c = 0
                with open(p, "rb") as f:
                    for b in iter(lambda: f.read(8 << 20), b""):
                        c = zlib.crc32(b, c)
                got = f"{c & 0xffffffff:08x}"
            else:
                h = hashlib.new(algo)
                with open(p, "rb") as f:
                    for b in iter(lambda: f.read(8 << 20), b""):
                        h.update(b)
                got = h.hexdigest()
            if got.lower() != want.strip().lower():
                bad.append(name.strip())
    return bad if checked else None


def _sector_check(dest, tracks, progress=None):
    """Data sectors whose error check (EDC) fails, over every data track."""
    import cdsector
    bad = 0
    for name, mode in tracks:
        if mode == "AUDIO":
            continue
        p = os.path.join(dest, name)
        n = os.path.getsize(p) // imageconv.RAW
        with open(p, "rb") as f:
            i = 0
            while i < n:
                k = min(2048, n - i)
                blob = f.read(k * imageconv.RAW)
                raws = [blob[j * imageconv.RAW:(j + 1) * imageconv.RAW] for j in range(k)]
                bad += sum(1 for ok in cdsector.check_batch(raws, _lba_of(raws[0])) if not ok)
                i += k
    return bad


def _lba_of(raw):
    def unbcd(x):
        return (x >> 4) * 10 + (x & 0xF)
    m, s, f = unbcd(raw[12]), unbcd(raw[13]), unbcd(raw[14])
    return (m * 60 + s) * 75 + f - 150


def _rename(dest, res, old, new):
    """Give the converted files the library's name for the disc (after redump.org named the game)."""
    if old == new:
        return res
    names = []
    for n in res["bins"]:
        nn = new + n[len(old):]
        os.replace(os.path.join(dest, n), os.path.join(dest, nn))
        names.append(nn)
    cue = os.path.join(dest, res["cue"])
    txt = open(cue, encoding="utf-8").read()
    for a, b in zip(res["bins"], names):
        txt = txt.replace(f'"{a}"', f'"{b}"')
    os.remove(cue)
    open(os.path.join(dest, new + ".cue"), "w", encoding="utf-8", newline="\n").write(txt)
    return {"cue": new + ".cue", "bins": names, "tracks": [(b, m) for b, (_, m) in zip(names, res["tracks"])]}


def do_import(path, original_root, title=None, package=None, disc=None, log=print, progress=None):
    """Convert into original\\<package>\\Disc_NN. Returns {package, title, disc, dest, files, status, notes, ...}."""
    import redump
    s = scan(path)
    disc = int(disc or s["disc"])
    typed = bool(title)
    title = title or s["title"]
    pkg = safe_package(package or s["package"])
    first = os.path.join(original_root, pkg, f"Disc_{disc:02d}")
    if os.path.isdir(first) and os.listdir(first):
        raise ValueError(f"{pkg} disc {disc} is already in the library.")    # before any copying
    stage = os.path.join(original_root, f".import_{os.getpid()}_{int(time.time() * 1000)}")
    unpack = stage + ".unpack"
    try:
        os.makedirs(stage)
        image, notes = path, []
        if s["archive"]:
            import tools
            log(f"Unpacking {os.path.basename(path)}")
            tools.extract_archive(path, unpack)
            image = imageconv.pick_image(unpack)
            if not image:
                raise ValueError(f"There's no disc image inside {os.path.basename(path)}.")
            notes.append(f"unpacked from {os.path.basename(path)}")
        if imageconv.is_dvd_iso(image):
            return _file_dvd(image, stage, original_root, pkg, title, disc, s, notes, log, progress)
        lay = imageconv.open_image(image)
        bad_dl = _check_download(os.path.dirname(image), _stem(image), lay.files, log)
        log(f"Converting {lay.format} to the library's own image")
        tmp_base = "import"
        res = imageconv.write_bincue(lay, stage, tmp_base, progress=progress)
        notes = [f"imported from {lay.format}"] + notes + lay.notes
        log("Comparing with redump.org")
        m = None
        games, _idx, _dat = redump.load()
        if games:
            m = redump.match([os.path.join(stage, b) for b in res["bins"]])
        game = m["redump_game"] if m else None
        if game and not typed:
            title = redump.clean_title(game)
            pkg = safe_package(title)
            g = re.search(r"\(Disc (\d+)\)", game)
            if g:
                disc = int(g.group(1))
        dest = os.path.join(original_root, pkg, f"Disc_{disc:02d}")
        if os.path.isdir(dest) and os.listdir(dest):
            raise ValueError(f"{pkg} disc {disc} is already in the library.")
        base = f"{pkg}_Disc_{disc:02d}"
        res = _rename(stage, res, tmp_base, base)
        bad_sec = 0 if game else _sector_check(stage, res["tracks"])
        if game:
            notes.append(f"bit-identical to redump.org '{game}' ({len(res['bins'])}/{len(res['bins'])} tracks)")
        elif games:
            notes.append("not in redump.org's list" + (f" ({m['matched']}/{m['total']} tracks match an entry)" if m and m["matched"] else ""))
        if not game:
            notes.append(f"{bad_sec} data sector{'s' if bad_sec != 1 else ''} fail their error check" if bad_sec
                         else "all data sectors pass their error check")
        if bad_dl:
            notes.append(f"{', '.join(bad_dl)} doesn't match the hash list that came with the download")
        status = "ERRORS" if (bad_sec or bad_dl) else "VERIFIED" if game else "IMPORTED"
        files = [res["cue"]] + res["bins"]
        image_name = res["cue"]
        if len(res["tracks"]) == 1 and res["tracks"][0][1] == "MODE1/2352":
            log("Writing the ISO")
            iso = base + ".iso"
            with open(os.path.join(stage, res["bins"][0]), "rb") as fi, open(os.path.join(stage, iso), "xb") as fo:
                while True:
                    b = fi.read(imageconv.RAW * 1024)
                    if not b:
                        break
                    fo.write(b"".join(b[i + 16:i + 16 + 2048] for i in range(0, len(b), imageconv.RAW)))
            os.remove(os.path.join(stage, res["bins"][0]))
            os.remove(os.path.join(stage, res["cue"]))
            files, image_name = [iso], iso
            notes.append("one data track, kept as ISO (the exact BIN can be rebuilt from it)")
        import cdarchive
        log("Writing the hash list")
        cdarchive.write_hash_manifest(stage, base, [os.path.join(stage, f) for f in files], title)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        if os.path.isdir(dest):
            os.rmdir(dest)
        os.replace(stage, dest)
        st = os.path.join(original_root, pkg, ".package_state.json")
        if not os.path.exists(st):
            json.dump({"status": "COMPLETE", "imported": time.strftime("%Y-%m-%d %H:%M:%S")}, open(st, "w"))
        all_files = files + [base + ".hashes.txt", base + ".dat"]
        return {"package": pkg, "title": title, "disc": disc, "dest": dest, "base": base, "files": all_files,
                "image": image_name, "source": s["source"], "status": status, "notes": "; ".join(notes),
                "format": "ISO" if image_name.endswith(".iso") else "BIN/CUE",
                "redump": f"{game}: {len(res['bins'])}/{len(res['bins'])} tracks" if game else ("no match" if games else "")}
    finally:
        hostos.rmtree(stage, ignore_errors=True)
        hostos.rmtree(unpack, ignore_errors=True)


def imported_text(r):
    """What to tell the owner about an IMPORTED disc that isn't a CD (None for a CD: its sectors were checked)."""
    if r.get("media") == "dvd":
        return "kept exactly as downloaded. A DVD image has no per-sector check like a CD, so its checksums are saved as its proof."
    return None


def _file_dvd(image, stage, original_root, pkg, title, disc, s, notes, log, progress):
    """A DVD-ROM image goes into the library as the same ISO, byte for byte, with our hash list."""
    dest = os.path.join(original_root, pkg, f"Disc_{disc:02d}")
    if os.path.isdir(dest) and os.listdir(dest):
        raise ValueError(f"{pkg} disc {disc} is already in the library.")
    bad_dl = _check_download(os.path.dirname(image), _stem(image), [image], log)
    base = f"{pkg}_Disc_{disc:02d}"
    iso = base + ".iso"
    total = os.path.getsize(image)
    log("Copying the DVD image")
    with open(image, "rb") as fi, open(os.path.join(stage, iso), "xb") as fo:
        while True:
            b = fi.read(8 << 20)
            if not b:
                break
            fo.write(b)
            if progress:
                progress(fo.tell(), total)
    import cdarchive
    import redump
    log("Writing the hash list")
    cdarchive.write_hash_manifest(stage, base, [os.path.join(stage, iso)], title)
    notes = ["imported from a DVD-ROM ISO", f"DVD image ({total / 1e9:.1f} GB), kept as ISO byte for byte"] + notes
    game, games = None, redump.load()[0]
    if games:                                      # redump.org's PC list has DVDs too, as one .iso each
        log("Comparing with redump.org")
        game = redump.match([os.path.join(stage, iso)])["redump_game"]
        notes.append(f"bit-identical to redump.org '{game}'" if game else "not in redump.org's list")
    if bad_dl:
        notes.append(f"{', '.join(bad_dl)} doesn't match the hash list that came with the download")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if os.path.isdir(dest):
        os.rmdir(dest)
    os.replace(stage, dest)
    st = os.path.join(original_root, pkg, ".package_state.json")
    if not os.path.exists(st):
        json.dump({"status": "COMPLETE", "imported": time.strftime("%Y-%m-%d %H:%M:%S")}, open(st, "w"))
    return {"package": pkg, "title": title, "disc": disc, "dest": dest, "base": base,
            "files": [iso, base + ".hashes.txt", base + ".dat"], "image": iso, "source": s["source"],
            "status": "ERRORS" if bad_dl else "VERIFIED" if game else "IMPORTED", "notes": "; ".join(notes),
            "format": "ISO", "media": "dvd", "redump": f"{game}: 1/1 tracks" if game else ("no match" if games else "")}


def csv_safe(v):
    """Text that a spreadsheet would run as a formula (=, +, @, -word) is stored with a leading apostrophe."""
    v = "" if v is None else str(v)
    return "'" + v if v[:1] in ("=", "+", "@", "\t", "\r") or re.match(r"-[^\d\s]", v) else v


def add_inventory_row(inv_path, fields, r, check=None):
    """One INVENTORY.csv row for an imported disc (replaces an earlier row for the same disc)."""
    import hostos
    with hostos.file_lock(inv_path):
        return _add_inventory_row(inv_path, fields, r, check)


def _add_inventory_row(inv_path, fields, r, check=None):
    rows = []
    if os.path.exists(inv_path):
        with open(inv_path, encoding="utf-8-sig", newline="") as f:
            rows = [x for x in csv.DictReader(f)
                    if not (x.get("software_package") == r["package"] and str(x.get("disc_number")) == str(r["disc"]))]
    img = r.get("image") or next((f for f in r["files"] if f.endswith((".cue", ".iso"))), "")
    data = [f for f in r["files"] if f.endswith((".cue", ".bin", ".iso"))]
    status = r.get("status")
    if not status:                                   # older callers: decided by the hash list check alone
        has = any(f.endswith(".hashes.txt") for f in r["files"])
        status = ("VERIFIED" if (check or {}).get("ok") else "ERRORS") if has else "IMPORTED"
    sha = ""
    if img.endswith(".iso"):
        h = hashlib.sha256()
        with open(os.path.join(r["dest"], img), "rb") as f:
            for b in iter(lambda: f.read(8 << 20), b""):
                h.update(b)
        sha = h.hexdigest()
    row = {k: "" for k in fields}
    row.update(software_package=r["package"], title=csv_safe(r["title"]), disc_number=r["disc"], disc_kind="CD",
               image_filename=img, image_format="BIN/CUE" if img.endswith(".cue") else "ISO",
               image_size_bytes=sum(os.path.getsize(os.path.join(r["dest"], f)) for f in data),
               sha256=sha, imaging_date=time.strftime("%Y-%m-%d %H:%M:%S"), verification_status=status,
               redump=csv_safe(r.get("redump", "")), read_engine="import",
               notes=csv_safe(r.get("notes") or f"imported from {r['source']}"), copies="original")
    rows.append(row)
    tmp = f"{inv_path}.{os.getpid()}.tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    os.replace(tmp, inv_path)
    return row
