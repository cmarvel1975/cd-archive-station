"""Audio Library: music and other audio downloaded from archive.org, kept apart from the game discs' own music.

<library>/audio/<Artist>/<Album>/ holds the album's songs, named "NN - Title.ext" so any music player lists them in
order, and album.json (artist, album, year, where it came from, and each song's title, track number, size and
SHA-256). All albums of one artist share the artist's folder, so songs of different artists never mix.
An album's package is "<Artist>/<Album>".

A whole collection from one archive.org item (songs in many folders, such as Artist/Album/...) is kept as it is, in
<library>/audio/<Collection>/ with collection.json; its package is "<Collection>".
"""
import datetime
import hashlib
import json
import os
import re
import shutil

import hostos

RECORD = "album.json"
COLLECTION = "collection.json"
UNKNOWN = "Unknown artist"
RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
PLAYABLE = {".mp3": "audio/mpeg", ".flac": "audio/flac", ".ogg": "audio/ogg", ".m4a": "audio/mp4", ".wav": "audio/wav",
            ".aif": "audio/aiff", ".aiff": "audio/aiff"}


def clean(name, limit=80):
    """A folder or file name every PC accepts: no \\ / : * ? " < > | or control characters, no trailing dots or
    spaces, not a reserved Windows name. Letters of every language are kept."""
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", str(name or ""))
    s = re.sub(r"\s+", " ", s).strip().rstrip(". ").strip()[:limit].rstrip(". ").strip()
    if s.strip(".") == "":
        return ""
    return "_" + s if s.split(".")[0].upper() in RESERVED else s


def _parts(package):
    """(artist, album) of a valid package, else None."""
    if not isinstance(package, str) or package.count("/") != 1:
        return None
    a, b = package.split("/")
    return (a, b) if a and b and clean(a) == a and clean(b) == b else None


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _record(folder, name=RECORD):
    try:
        with open(os.path.join(folder, name), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def _albums(root):
    """(package, folder, record) of every album."""
    try:
        artists = sorted(os.listdir(root), key=str.lower)
    except OSError:
        return
    for a in artists:
        ad = os.path.join(root, a)
        if not os.path.isdir(ad) or os.path.isfile(os.path.join(ad, COLLECTION)):
            continue
        for b in sorted(os.listdir(ad), key=str.lower):
            rec = _record(os.path.join(ad, b))
            if rec and _parts(f"{a}/{b}"):
                yield f"{a}/{b}", os.path.join(ad, b), rec


def find(root, item):
    """The album or collection already downloaded from this archive.org item, or None."""
    for pkg, _, rec in _albums(root):
        if rec.get("item") == item:
            return dict(rec, package=pkg)
    for c in collections(root):
        if c.get("item") == item:
            return dict(c, album=c["title"])
    return None


def collection_dir(root, package):
    if not isinstance(package, str) or "/" in package or not package or clean(package) != package:
        return None
    d = os.path.join(root, package)
    return d if _record(d, COLLECTION) else None


def collections(root):
    """[{package, title, item, source, license, songs, size, added}], A-Z."""
    out = []
    try:
        names = sorted(os.listdir(root), key=str.lower)
    except OSError:
        return out
    for n in names:
        rec = _record(os.path.join(root, n), COLLECTION) if clean(n) == n else None
        if rec:
            out.append({"package": n, "title": rec.get("title") or n, "item": rec.get("item", ""), "source": rec.get("source", ""),
                        "license": rec.get("license", ""), "songs": int(rec.get("songs") or 0), "files": int(rec.get("files") or 0),
                        "size": int(rec.get("size") or 0), "added": rec.get("added", ""), "artist": rec.get("artist", "")})
    return out


def add_collection(root, folder, meta):
    """Move a downloaded collection (folder, in archive.org's own layout) into the Audio Library as one folder named
    after it. meta: title, artist, item, source, license, virus_check, skipped. Returns {package, title, artist}."""
    if meta.get("item") and find(root, meta["item"]):
        raise ValueError(f"{meta.get('title') or 'That collection'} is already in your Audio Library.")
    base = clean(meta.get("title")) or clean(meta.get("item")) or "Collection"
    name, n = base, 2
    while os.path.exists(os.path.join(root, name)):     # never inside an artist's folder of the same name
        name = clean(f"{base[:66]} (collection{'' if n == 2 else ' ' + str(n - 1)})")
        n += 1
    songs = size = files = 0
    for dp, _, fs in os.walk(folder):
        for f in fs:
            files += 1
            size += os.path.getsize(os.path.join(dp, f))
            songs += os.path.splitext(f)[1].lower() in PLAYABLE
    os.makedirs(root, exist_ok=True)
    dest = os.path.join(root, name)
    os.replace(folder, dest)
    rec = {"title": str(meta.get("title") or name)[:120], "artist": str(meta.get("artist") or "")[:120], "item": meta.get("item", ""),
           "source": meta.get("source", ""), "license": meta.get("license", ""), "virus_check": meta.get("virus_check", ""),
           "skipped": list(meta.get("skipped") or [])[:200], "songs": songs, "files": files, "size": size,
           "added": datetime.datetime.now().isoformat(timespec="seconds")}
    with open(os.path.join(dest, COLLECTION), "w", encoding="utf-8") as f:
        json.dump(rec, f, indent=1, ensure_ascii=False)
    return {"package": name, "title": rec["title"], "artist": rec["artist"]}


def _inside(base, rel):
    parts = [p for p in str(rel or "").replace("\\", "/").split("/") if p]
    if any(p in (".", "..") or ":" in p for p in parts):
        return None
    p = os.path.realpath(os.path.join(base, *parts))
    b = os.path.realpath(base)
    return p if p == b or p.startswith(b + os.sep) else None


def browse(root, package, sub=""):
    """One folder of a collection: {path, folders: [{name, songs}], songs: [{file, name, size}], others}."""
    d = collection_dir(root, package)
    here = _inside(d, sub) if d else None
    if not here or not os.path.isdir(here):
        raise ValueError("That folder is not in the Audio Library.")
    rel = os.path.relpath(here, d).replace(os.sep, "/")
    rel = "" if rel == "." else rel
    folders, songs, others = [], [], 0
    for n in sorted(os.listdir(here), key=str.lower):
        p = os.path.join(here, n)
        if os.path.isdir(p):
            cnt = sum(os.path.splitext(f)[1].lower() in PLAYABLE for _, _, fs in os.walk(p) for f in fs)
            folders.append({"name": n, "songs": cnt})
        elif os.path.splitext(n)[1].lower() in PLAYABLE:
            songs.append({"file": f"{rel}/{n}" if rel else n, "name": os.path.splitext(n)[0], "size": os.path.getsize(p)})
        elif n != COLLECTION:
            others += 1
    return {"path": rel, "folders": folders, "songs": songs, "others": others}


def add(root, folder, tracks, meta):
    """File the downloaded songs (tracks: [{name, title, track}] of files in folder) as one album.
    meta: artist, album, year, item, source, license, description, virus_check. Returns {package, title, artist}."""
    if meta.get("item") and find(root, meta["item"]):
        raise ValueError(f"{meta.get('album') or 'That album'} is already in your Audio Library.")
    artist = clean(meta.get("artist")) or UNKNOWN
    album = clean(meta.get("album")) or clean(meta.get("item")) or "Album"
    base, n = album, 2
    while os.path.exists(os.path.join(root, artist, album)):
        album = clean(f"{base[:74]} ({n})")
        n += 1
    dest = os.path.join(root, artist, album)
    stage = dest + ".adding"
    hostos.rmtree(stage, ignore_errors=True)
    os.makedirs(stage)
    out, used = [], set()
    try:
        for i, t in enumerate(tracks, 1):
            src = os.path.join(folder, *str(t["name"]).split("/"))
            ext = os.path.splitext(src)[1].lower()
            no = int(t.get("track") or 0) or i
            name = f"{no:02d} - {clean(t.get('title'), 100) or 'Track'}{ext}"
            while name.lower() in used:
                name = f"{no:02d} - {clean(t.get('title'), 96) or 'Track'} ({i}){ext}"
            used.add(name.lower())
            shutil.move(src, os.path.join(stage, name))
            out.append({"file": name, "title": str(t.get("title") or "")[:120], "track": no,
                        "size": os.path.getsize(os.path.join(stage, name)), "sha256": _sha256(os.path.join(stage, name)),
                        "source": t["name"]})
        cover = os.path.join(folder, "__ia_thumb.jpg")
        if os.path.isfile(cover):
            shutil.move(cover, os.path.join(stage, "cover.jpg"))
        rec = {"artist": artist, "album": album, "year": str(meta.get("year") or "")[:4], "item": meta.get("item", ""),
               "source": meta.get("source", ""), "license": meta.get("license", ""),
               "description": str(meta.get("description") or "")[:600], "virus_check": meta.get("virus_check", ""),
               "added": datetime.datetime.now().isoformat(timespec="seconds"), "tracks": out}
        with open(os.path.join(stage, RECORD), "w", encoding="utf-8") as f:
            json.dump(rec, f, indent=1, ensure_ascii=False)
        os.replace(stage, dest)
    except BaseException:
        hostos.rmtree(stage, ignore_errors=True)
        raise
    return {"package": f"{artist}/{album}", "title": album, "artist": artist}


def library(root):
    """[{artist, albums: [{package, title, year, tracks: [...], size, cover, added, source}]}], A-Z."""
    by = {}
    for pkg, d, rec in _albums(root):
        tracks = [t for t in rec.get("tracks", []) if isinstance(t, dict) and os.path.isfile(os.path.join(d, str(t.get("file"))))]
        by.setdefault(pkg.split("/")[0], []).append(
            {"package": pkg, "title": pkg.split("/")[1], "year": rec.get("year", ""), "tracks": tracks,
             "size": sum(int(t.get("size") or 0) for t in tracks), "cover": os.path.isfile(os.path.join(d, "cover.jpg")),
             "added": rec.get("added", ""), "source": rec.get("source", ""), "license": rec.get("license", "")})
    return [{"artist": a, "albums": al} for a, al in sorted(by.items(), key=lambda kv: kv[0].lower())]


def album_dir(root, package):
    p = _parts(package)
    if not p:
        return None
    d = os.path.join(root, *p)
    return d if _record(d) else None


def track_path(root, package, name):
    """Path of one song (or cover.jpg) of an album, never album.json and never outside the album, or None.
    For a collection, name is the song's path inside it ("2Pac/1998 - Greatest Hits/101 - Keep Ya Head Up.mp3")."""
    cd = collection_dir(root, package)
    if cd:
        p = _inside(cd, name)
        ok = p and os.path.isfile(p) and (os.path.splitext(p)[1].lower() in PLAYABLE or
                                          os.path.splitext(p)[1].lower() in (".jpg", ".jpeg", ".png"))
        return p if ok else None
    d = album_dir(root, package)
    if not d or not name or name != os.path.basename(name) or name in (RECORD, ".", ".."):
        return None
    if name != "cover.jpg" and name not in {t.get("file") for t in _record(d).get("tracks", [])}:
        return None
    p = os.path.join(d, name)
    return p if os.path.isfile(p) else None


def delete(root, package):
    cd = collection_dir(root, package)
    if cd:
        hostos.rmtree(cd)
        return
    d = album_dir(root, package)
    if not d:
        raise ValueError("That album is not in the Audio Library.")
    hostos.rmtree(d)
    try:
        os.rmdir(os.path.dirname(d))                       # the artist's folder, once it holds no album
    except OSError:
        pass
