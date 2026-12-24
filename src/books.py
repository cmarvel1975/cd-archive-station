"""Book library: books downloaded from archive.org (PDF and EPUB), one folder each in <library>/books,
or in a folder of books inside it (<library>/books/<Folder>/<Book>/, such as BattleTech) so books on one topic stay together.
A book's package is "<Book>" or "<Folder>/<Book>".

<library>/books/<Book>/ holds the book's files as archive.org named them and book.json (title, author, year,
subjects, language, where it came from, and each file's format, size and SHA-256). A PDF is read in the app
window; an EPUB opens in the PC's own e-book reader (browsers can't show EPUB).
"""
import datetime
import hashlib
import json
import os
import re
import hostos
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


_NAME = r"[A-Za-z0-9_]{1,70}"
_FOLDER = r"[A-Za-z0-9_]{1,40}"


def _valid(package):
    return isinstance(package, str) and re.fullmatch(rf"(?:{_FOLDER}/)?{_NAME}", package) is not None


def folder_name(text):
    """A folder name from what the owner typed (the search words by default): "battletech" -> "Battletech",
    "game manual" -> "Game_Manual". Nothing usable gives "" (no folder)."""
    words = re.findall(r"[A-Za-z0-9]+", text or "")
    out = ""
    for w in words:
        w = w[0].upper() + w[1:]
        if len(out) + len(w) + (1 if out else 0) > 40:
            break
        out = f"{out}_{w}" if out else w
    return out


def _folder_dir(root, folder):
    """Where a folder's books go. A book already named like the folder (with its own book.json) keeps its name:
    the folder becomes <name>_Books, so a book and a folder never share a directory."""
    if not folder:
        return root, ""
    if not re.fullmatch(_FOLDER, folder):
        raise ValueError("That folder name can't be used.")
    if _record(os.path.join(root, folder)):
        folder = (folder[:34] + "_Books")
    return os.path.join(root, folder), folder


def _book_dirs(root):
    """(package, folder, path) of every book: at the top of root, and one level down in its folders."""
    try:
        names = sorted(os.listdir(root), key=str.lower)
    except OSError:
        return
    for name in names:
        d = os.path.join(root, name)
        if not os.path.isdir(d) or name.endswith(".adding"):
            continue
        if _record(d):
            if re.fullmatch(_NAME, name):
                yield name, "", d
            continue
        if not re.fullmatch(_FOLDER, name):
            continue
        try:
            inner = sorted(os.listdir(d), key=str.lower)
        except OSError:
            continue
        for sub in inner:
            if re.fullmatch(_NAME, sub) and _record(os.path.join(d, sub)):
                yield f"{name}/{sub}", name, os.path.join(d, sub)


def folders(root):
    """Every folder of books, the empty ones the owner made too (a folder is a directory with no book.json)."""
    try:
        names = os.listdir(root)
    except OSError:
        return []
    return sorted((n for n in names if re.fullmatch(_FOLDER, n) and os.path.isdir(os.path.join(root, n))
                   and not os.path.exists(os.path.join(root, n, RECORD))), key=str.lower)


def make_folder(root, text):
    """Make a new, empty folder of books from what the owner typed. Returns its name."""
    name = folder_name(text)
    if not name:
        raise ValueError("Type a folder name with letters or numbers.")
    if _record(os.path.join(root, name)):
        raise ValueError(f"A book is already called {name}. Pick another folder name.")
    os.makedirs(os.path.join(root, name), exist_ok=True)
    return name


def remove_folder(root, name):
    """Remove an empty folder of books (a folder with books in it is never removed)."""
    if name not in folders(root):
        raise ValueError("That folder is not in the Book Library.")
    try:
        os.rmdir(os.path.join(root, name))
    except OSError:
        raise ValueError("Only an empty folder can be removed. Move or delete its books first.") from None


def _free_name(parent, base):
    pkg, n = base, 1
    while os.path.exists(os.path.join(parent, pkg)) or os.path.exists(os.path.join(parent, pkg + ".adding")):
        n += 1
        pkg = f"{base}_{n}"
    return pkg


def library(root):
    """[{package, folder, title, author, year, subjects, language, source, description, files, read, size, added}]."""
    out = []
    for pkg, folder, d in _book_dirs(root):
        rec = _record(d)
        if not rec:
            continue
        files = [f for f in rec.get("files", []) if os.path.isfile(os.path.join(d, f.get("file", "")))]
        read = next((f["file"] for f in files if f.get("format") == "PDF" and _is_pdf(os.path.join(d, f["file"]))), None)
        out.append({"package": pkg, "folder": folder, "title": rec.get("title") or pkg.split("/")[-1].replace("_", " "), "author": rec.get("author", ""),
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


def add(root, folder, files, meta, into=""):
    """Move a downloaded book (files: [{name (inside folder, "/" separated), format}]) into root/<Book>/, or
    root/<Into>/<Book>/ when a folder of books is named, and write book.json.
    The same archive.org book twice is refused, in any folder; another book with the same title gets "_2"."""
    shelf = into or ""
    have = find(root, meta.get("item"), meta.get("book"))
    if have:
        raise ValueError(f"{have['title']} is already in your Book Library.")
    parent, shelf = _folder_dir(root, shelf)
    pkg = _free_name(parent, safe_package(meta.get("title")))
    dest = os.path.join(parent, pkg)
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
        hostos.rmtree(stage, ignore_errors=True)
        raise
    package = f"{shelf}/{pkg}" if shelf else pkg
    return {"package": package, "title": rec["title"], "dest": dest, "files": kept}


def move(root, package, folder):
    """Move a book into another folder of books ("" = no folder). Returns its new package."""
    if not _valid(package) or not _record(os.path.join(root, package)):
        raise ValueError("That book is not in the Book Library.")
    parent, folder = _folder_dir(root, folder)
    name = package.split("/")[-1]
    if (package.split("/")[0] if "/" in package else "") == folder:
        return package
    os.makedirs(parent, exist_ok=True)
    new = _free_name(parent, name)
    os.replace(os.path.join(root, package), os.path.join(parent, new))
    return f"{folder}/{new}" if folder else new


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
    hostos.rmtree(os.path.join(root, package))
