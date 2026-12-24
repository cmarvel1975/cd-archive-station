"""Audio Library: music and other audio downloaded from archive.org, kept apart from the game discs' own music.

<library>/audio/<Artist>/<Album>/ holds the album's songs, named "NN - Title.ext" so any music player lists them in
order, and album.json (artist, album, year, where it came from, and each song's title, track number, size and
SHA-256). All albums of one artist share the artist's folder, so songs of different artists never mix.
An album's package is "<Artist>/<Album>".
"""
import datetime
import hashlib
import json
import os
import re
import shutil

import hostos

RECORD = "album.json"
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


def _record(folder):
    try:
        with open(os.path.join(folder, RECORD), encoding="utf-8") as f:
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
        if not os.path.isdir(ad):
            continue
        for b in sorted(os.listdir(ad), key=str.lower):
            rec = _record(os.path.join(ad, b))
            if rec and _parts(f"{a}/{b}"):
                yield f"{a}/{b}", os.path.join(ad, b), rec


def find(root, item):
    """The album already downloaded from this archive.org item, or None."""
    for pkg, _, rec in _albums(root):
        if rec.get("item") == item:
            return dict(rec, package=pkg)
    return None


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
    """Path of one song (or cover.jpg) of an album, never album.json and never outside the album, or None."""
    d = album_dir(root, package)
    if not d or not name or name != os.path.basename(name) or name in (RECORD, ".", ".."):
        return None
    if name != "cover.jpg" and name not in {t.get("file") for t in _record(d).get("tracks", [])}:
        return None
    p = os.path.join(d, name)
    return p if os.path.isfile(p) else None


def delete(root, package):
    d = album_dir(root, package)
    if not d:
        raise ValueError("That album is not in the Audio Library.")
    hostos.rmtree(d)
    try:
        os.rmdir(os.path.dirname(d))                       # the artist's folder, once it holds no album
    except OSError:
        pass
