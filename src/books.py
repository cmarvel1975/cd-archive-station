"""Book library: books downloaded from archive.org (PDF and EPUB), one folder each in <library>/books.

<library>/books/<Book>/ holds the book's files as archive.org named them and book.json (title, author, year,
subjects, language, where it came from, and each file's format, size and SHA-256). A PDF is read in the app
window; an EPUB opens in the PC's own e-book reader (browsers can't show EPUB).
"""
import datetime
import hashlib
import json
import os
import re
import shutil

RECORD = "book.json"


def safe_package(title):
    s = re.sub(r"[^A-Za-z0-9]+", "_", title or "").strip("_")
    return s[:60] or "Book"


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _record(folder):
    try:
        with open(os.path.join(folder, RECORD), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def _is_pdf(path):
    try:
        with open(path, "rb") as f:
            return f.read(5) == b"%PDF-"
    except OSError:
        return False


def _valid(package):
    return bool(package) and re.fullmatch(r"[A-Za-z0-9_]{1,70}", package) is not None


def library(root):
    """[{package, title, author, year, subjects, language, source, description, files, read, size, added}]."""
    out = []
    try:
        names = sorted(os.listdir(root), key=str.lower)
    except OSError:
        return out
    for pkg in names:
        d = os.path.join(root, pkg)
        rec = _record(d) if _valid(pkg) else None
        if not rec:
            continue
        files = [f for f in rec.get("files", []) if os.path.isfile(os.path.join(d, f.get("file", "")))]
        read = next((f["file"] for f in files if f.get("format") == "PDF" and _is_pdf(os.path.join(d, f["file"]))), None)
        out.append({"package": pkg, "title": rec.get("title") or pkg.replace("_", " "), "author": rec.get("author", ""),
                    "year": rec.get("year", ""), "subjects": rec.get("subjects", []), "language": rec.get("language", ""),
                    "source": rec.get("source", ""), "description": rec.get("description", ""), "license": rec.get("license", ""),
                    "files": [{"file": f["file"], "format": f.get("format", ""), "size": f.get("size", 0),
                               "made": bool(f.get("made_from"))} for f in files],
                    "read": read, "cover": os.path.isfile(os.path.join(d, "cover.jpg")),
                    "size": sum(int(f.get("size") or 0) for f in files), "added": rec.get("added", "")})
    return out


def find(root, item, book):
    """The package that already holds this archive.org book (item id + book path), or None."""
    for d in library(root):
        rec = _record(os.path.join(root, d["package"])) or {}
        if item and rec.get("item") == item and rec.get("book") == book:
            return d
    return None


def add(root, folder, files, meta):
    """Move a downloaded book (files: [{name (inside folder, "/" separated), format}]) into root/<Book>/ and write
    book.json. The same archive.org book twice is refused; another book with the same title gets "_2"."""
    have = find(root, meta.get("item"), meta.get("book"))
    if have:
        raise ValueError(f"{have['title']} is already in your Book Library.")
    base = safe_package(meta.get("title"))
    pkg, n = base, 1
    while os.path.exists(os.path.join(root, pkg)):
        n += 1
        pkg = f"{base}_{n}"
    dest = os.path.join(root, pkg)
    stage = dest + ".adding"
    os.makedirs(stage, exist_ok=True)
    kept = []
    try:
        for f in files:
            src = os.path.join(folder, *f["name"].split("/"))
            name = os.path.basename(f["name"])
            target = os.path.join(stage, name)
            shutil.move(src, target)
            kept.append({"file": name, "format": f.get("format", ""), "size": os.path.getsize(target),
                         "sha256": _sha256(target), "from": f["name"]})
        cover = os.path.join(folder, "__ia_thumb.jpg")
        if os.path.isfile(cover):
            shutil.move(cover, os.path.join(stage, "cover.jpg"))
        rec = {k: meta.get(k, "") for k in ("title", "author", "year", "subjects", "language", "source", "item", "book",
                                            "license", "description")}
        rec.update(files=kept, added=datetime.datetime.now().isoformat(timespec="seconds"))
        with open(os.path.join(stage, RECORD), "w", encoding="utf-8") as fo:
            json.dump(rec, fo, indent=1)
        os.replace(stage, dest)
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    return {"package": pkg, "title": rec["title"], "dest": dest, "files": kept}


def add_made(root, package, path, fmt, made_from):
    """Add a file the app made from one of the book's files (a PDF from its EPUB) to the book and its book.json."""
    if not _valid(package):
        raise ValueError("That book is not in the Book Library.")
    d = os.path.join(root, package)
    rec = _record(d)
    if not rec:
        raise ValueError("That book is not in the Book Library.")
    name = os.path.basename(path)
    if os.path.dirname(os.path.abspath(path)) != os.path.abspath(d):
        raise ValueError("The new file must be inside the book's folder.")
    files = [f for f in rec.get("files", []) if f.get("file") != name]
    files.append({"file": name, "format": fmt, "size": os.path.getsize(path), "sha256": _sha256(path),
                  "made_from": made_from, "made": datetime.datetime.now().isoformat(timespec="seconds")})
    rec["files"] = files
    tmp = os.path.join(d, RECORD + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fo:
        json.dump(rec, fo, indent=1)
    os.replace(tmp, os.path.join(d, RECORD))
    return name


def book_file(root, package, name):
    """Path of one of a book's own files (never book.json, never outside its folder), or None."""
    if not _valid(package) or not name or name != os.path.basename(name) or name in (RECORD, ".", ".."):
        return None
    d = os.path.join(root, package)
    rec = _record(d)
    if not rec or name not in {f.get("file") for f in rec.get("files", [])} | {"cover.jpg"}:
        return None
    p = os.path.join(d, name)
    return p if os.path.isfile(p) else None


def delete(root, package):
    if not _valid(package) or not _record(os.path.join(root, package)):
        raise ValueError("That book is not in the Book Library.")
    shutil.rmtree(os.path.join(root, package))
