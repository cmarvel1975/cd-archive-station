"""Find disc images on the Internet Archive (archive.org) and download one into the library.

Search: archive.org's own search (advancedsearch.php) for items that hold a disc image (format "ISO Image" or a
"Cue Sheet" with its BIN files), by content type (games, applications, operating systems, movies, music) and
operating system. Items that can only be borrowed while logged in ("access-restricted") are left out: they can't
be downloaded. Titles that offer cracks, key generators or warez are left out too (the app never handles them).

Download: one disc of an item (an ISO, or a CUE with its BINs) over plain HTTPS from archive.org/download/, into
a folder of its own. A file of 64 MB or more comes in parallel pieces from every archive.org server that holds the
item (multiget.py: usually two in the US and one in Canada). A download that is cut off carries on from where it
stopped (HTTP Range). Every file must
match the SHA-1 that archive.org lists for it; a file that doesn't is deleted. The caller then runs the virus
check (safety.check) and files the image like "Add a downloaded game" (importer.do_import).

Only archive.org is contacted. Torrents are never used.
"""
import hashlib
import json
import os
import re
import shutil
import threading
import http.client
import time
import urllib.error
import urllib.parse
import urllib.request

import dlconns
import multiget

UA = {"User-Agent": "CDArchiveStation (disc search; +https://github.com/cmarvel1975/cd-archive-station)"}
SEARCH_URL = "https://archive.org/advancedsearch.php"
ROWS = 50
PER_PAGE = (25, 50, 100)
SORTS = {"downloads": "downloads desc", "title": "titleSorter asc", "newest": "year desc", "oldest": "year asc",
         "biggest": "item_size desc", "smallest": "item_size asc"}
BLOCK = 1 << 20
RETRY_WAITS = (5, 15, 30, 60, 120, 300)   # seconds between tries when archive.org doesn't answer (WinError 10060...)


def _sleep(seconds, cancelled=None):
    for _ in range(int(seconds)):
        if cancelled and cancelled():
            return
        time.sleep(1)


def _passing(e):
    """True for a network hiccup worth another try; False for an answer that won't change (404, 403...)."""
    if isinstance(e, urllib.error.HTTPError):
        return e.code in (408, 425, 429, 500, 502, 503, 504)
    return isinstance(e, (urllib.error.URLError, ConnectionError, TimeoutError, http.client.HTTPException))
IMAGE_FORMATS = '("ISO Image" OR "Cue Sheet")'
MAX_DISC = 10 << 30               # a dual-layer DVD is 8.5 GB: anything bigger is not one disc

DISC = "Disc library"
MOVIE = "Movie library"
BOOK = "Book library"
AUDIO = "Audio library"
# (id, label, query, formats searched, the OS list applies, where a download goes)
CONTENT = [
    ("games", "Games", 'mediatype:software AND (subject:(game OR games OR gaming) OR collection:(classicpcgames OR '
                       'softwarelibrary_win3_games OR softwarelibrary_msdos_games OR softwarelibrary_win95_games))',
     IMAGE_FORMATS, True, DISC),
    ("applications", "Applications", "mediatype:software AND -subject:(game OR games) AND -collection:(classicpcgames)",
     IMAGE_FORMATS, True, DISC),
    ("os", "Operating systems", 'mediatype:software AND (collection:(operatingsystemcds OR operatingsystemsoftware) OR '
                                'subject:("operating system" OR "operating systems"))', IMAGE_FORMATS, True, DISC),
    ("books", "Books, documents and PDFs", "mediatype:texts",
     '(PDF OR "Text PDF" OR "Image Container PDF" OR "Additional Text PDF" OR EPUB)', False, BOOK),
    ("movies", "Movies and video", "mediatype:movies", '("ISO Image" OR "Cue Sheet" OR "MPEG4" OR "h.264")', False, MOVIE),
    ("music", "Music and audio", "mediatype:audio",
     '("VBR MP3" OR Flac OR "Ogg Vorbis" OR "128Kbps MP3" OR "64Kbps MP3" OR "ISO Image" OR "Cue Sheet")', False, AUDIO),
]
OS = [
    ("any", "Any", ""),
    ("windows", "Windows", 'windows OR win95 OR win98 OR "windows 95" OR "windows 98" OR "windows xp" OR win32'),
    ("dos", "MS-DOS", 'dos OR "ms-dos" OR msdos'),
    ("linux", "Linux", "linux OR ubuntu OR debian OR fedora OR redhat"),
    ("mac", "Mac", 'mac OR macintosh OR "mac os" OR macos OR "os x"'),
    ("other", "Other (OS/2, BeOS, Amiga...)", '"os/2" OR os2 OR beos OR amiga OR solaris OR unix'),
]
NOT_ALLOWED = re.compile(r"\b(crack(ed|s)?|keygen|key ?gen(erator)?|warez|serials?\s*(gen|generator)|no-?cd\s*crack)\b", re.I)
ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
LICENSES = {"publicdomain/zero": "Public domain (CC0)", "publicdomain/mark": "Public domain",
            "licenses/by-nc-nd": "CC BY-NC-ND", "licenses/by-nc-sa": "CC BY-NC-SA", "licenses/by-nc": "CC BY-NC",
            "licenses/by-nd": "CC BY-ND", "licenses/by-sa": "CC BY-SA", "licenses/by/": "CC BY",
            "gnu.org/licenses/gpl": "GNU GPL"}


def choices():
    """The lists for the page's two drop-downs."""
    return {"content": [{"id": i, "label": label, "os": uses_os, "library": lib} for i, label, _, _, uses_os, lib in CONTENT],
            "os": [{"id": i, "label": label} for i, label, _ in OS]}


def _words(text):
    """Plain search words: letters, digits and a few joiners. Field names, brackets and operators can't get in."""
    ws = re.findall(r"[A-Za-z0-9][A-Za-z0-9'.-]*", text or "")
    return [w for w in ws if w.upper() not in ("AND", "OR", "NOT", "TO")][:12]


def build_query(content, os_id, words=""):
    c = next((x for x in CONTENT if x[0] == content), None)
    o = dict((i, q) for i, _, q in OS).get(os_id)
    if c is None or o is None:
        raise ValueError("Pick a content type and an operating system from the lists.")
    _, _, query, formats, uses_os, _ = c
    q = f"({query}) AND format:{formats} AND -access-restricted-item:true"
    if o and uses_os:
        q += f" AND (subject:({o}) OR title:({o}))"
    ws = _words(words)
    if ws:
        t = " AND ".join(ws)
        q += (f" AND (title:({t}) OR subject:({t}) OR description:({t}))" if content == "books" else
              f" AND (title:({t}) OR creator:({t}) OR subject:({t}))" if content == "music" else f" AND title:({t})")
    return q


def _open(req, timeout=60):
    return urllib.request.urlopen(req, timeout=timeout)


def _get_json(url, waits=(3, 10)):
    """archive.org's answer as JSON; a connection that drops or times out is tried again (twice) first."""
    for attempt in range(len(waits) + 1):
        try:
            with _open(urllib.request.Request(url, headers=UA), timeout=30) as r:
                return json.loads(r.read())
        except Exception as e:                           # noqa: BLE001  sorted by _passing
            if not _passing(e) or attempt == len(waits):
                raise
            _sleep(waits[attempt])


def license_name(url):
    u = (url or "").lower()
    return next((v for k, v in LICENSES.items() if k in u), "See the item page" if u else "")


def search(content, os_id, words="", page=1, rows=ROWS, sort="downloads"):
    """{results: [{id, title, year, size, downloads, license, url[, left_out]}], total, hidden, page}.
    An item that is left out (lending only, or offering cracks) carries left_out = the reason, for the page to hide."""
    page = max(1, min(int(page or 1), 400))
    rows = int(rows) if str(rows).isdigit() and int(rows) in PER_PAGE else ROWS
    q = urllib.parse.urlencode({"q": build_query(content, os_id, words),
                                "fl[]": ["identifier", "title", "year", "item_size", "downloads", "licenseurl",
                                         "access-restricted-item", "subject", "creator"],
                                "rows": rows, "page": page, "output": "json",
                                "sort[]": SORTS.get(sort, SORTS["downloads"])}, doseq=True)
    d = _get_json(f"{SEARCH_URL}?{q}").get("response", {})
    out, hidden = [], 0
    for x in d.get("docs", []):
        i, title = str(x.get("identifier") or ""), str(x.get("title") or "")
        restricted = str(x.get("access-restricted-item") or "").lower() == "true"
        if not ID_RE.fullmatch(i):
            hidden += 1                                    # not a real item name: never shown
            continue
        # Left out, but still listed (marked) so the page can show them on request; they can't be opened.
        why = ("offers cracks or key generators" if NOT_ALLOWED.search(title) or NOT_ALLOWED.search(i) else
               "can only be borrowed" if restricted else "")
        hidden += bool(why)
        out.append({"id": i, "title": title or i, "year": str(x.get("year") or ""), "size": int(x.get("item_size") or 0),
                    "downloads": int(x.get("downloads") or 0), "license": license_name(x.get("licenseurl")),
                    "url": f"https://archive.org/details/{i}", "subjects": _list(x.get("subject"))[:12],
                    "creator": ", ".join(_list(x.get("creator"))[:3]), **({"left_out": why} if why else {})})
    return {"results": out, "total": int(d.get("numFound") or 0), "hidden": hidden, "page": page, "rows": rows}


def _list(v):
    return [str(x) for x in v] if isinstance(v, list) else [str(v)] if v else []


def _check_id(identifier):
    if not isinstance(identifier, str) or not ID_RE.fullmatch(identifier):
        raise ValueError("That is not an archive.org item.")
    return identifier


def _disc_no(name):
    m = re.search(r"(?:disc|disk|cd)[\s_-]*0*(\d{1,2})\b", name, re.I)
    return int(m.group(1)) if m else None


def _stem(name):
    return os.path.splitext(name)[0]


def item(identifier):
    """An item's disc images: {id, title, year, license, url, discs: [{name, disc, size, files: [{name, size,
    sha1, md5}]}]}. A CUE sheet comes with the BINs named after it (Game.bin, or Game (Track 01).bin ...)."""
    _check_id(identifier)
    d = _get_json(f"https://archive.org/metadata/{urllib.parse.quote(identifier)}")
    m = d.get("metadata") or {}
    if str(m.get("access-restricted-item") or "").lower() == "true":
        raise RuntimeError("This item can only be borrowed on archive.org while logged in, so it can't be downloaded.")
    if NOT_ALLOWED.search(identifier) or NOT_ALLOWED.search(str(m.get("title") or "")):
        raise RuntimeError("This item offers cracks or key generators, so the app doesn't download it.")
    files = [f for f in d.get("files") or [] if f.get("source", "original") == "original" and f.get("name")
             and not str(f["name"]).lower().endswith(".torrent")]

    def entry(f):
        return {"name": f["name"], "size": int(f.get("size") or 0), "sha1": f.get("sha1") or "", "md5": f.get("md5") or ""}
    discs = []
    for f in files:
        n = f["name"]
        if n.lower().endswith(".iso"):
            discs.append({"name": n, "files": [entry(f)]})
        elif n.lower().endswith(".cue"):
            st = _stem(n)
            bins = sorted((b for b in files if b["name"].lower().endswith(".bin") and
                           (_stem(b["name"]) == st or re.fullmatch(re.escape(st) + r" \(Track \d+\)", _stem(b["name"])))),
                          key=lambda b: b["name"])
            if bins:
                discs.append({"name": n, "files": [entry(f)] + [entry(b) for b in bins]})
    for x in discs:
        x["size"] = sum(f["size"] for f in x["files"])
        x["disc"] = _disc_no(x["name"])
    discs.sort(key=lambda x: (x["disc"] or 0, x["name"].lower()))
    every = [f for f in d.get("files") or [] if f.get("name") and not str(f["name"]).lower().endswith(".torrent")]
    books = _books(every, entry)
    videos = _videos(every, entry)
    collection = _collection(files, entry, m, identifier)
    albums = [] if collection else _albums(every, entry, m)
    collections = [collection] if collection else []
    if collection:                                      # everything is in the one folder: no separate picks
        discs, books, videos = [], [], []
    title = m.get("title")
    title = (title[0] if isinstance(title, list) and title else title) or identifier
    return {"id": identifier, "title": str(title), "year": str(m.get("year") or m.get("date") or "")[:4],
            "license": license_name(m.get("licenseurl")), "url": f"https://archive.org/details/{identifier}",
            "author": _first(m.get("creator")), "subjects": _list(m.get("subject"))[:12],
            "language": _first(m.get("language")), "description": _plain(_first(m.get("description")))[:600],
            "cover": any(f.get("name") == "__ia_thumb.jpg" for f in every),
            "discs": discs, "books": books, "videos": videos, "albums": albums, "collections": collections}


def _first(v):
    return str((v[0] if v else "") if isinstance(v, list) else (v or ""))


def _list(v):
    return [str(x) for x in v] if isinstance(v, list) else [x.strip() for x in str(v or "").split(";") if x.strip()]


def _plain(text):
    """Item descriptions are HTML: keep the words only."""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", text or "")).strip()


BOOK_FORMATS = {"PDF": "PDF", "Text PDF": "PDF", "Image Container PDF": "PDF", "Additional Text PDF": "PDF", "EPUB": "EPUB"}
VIDEO_FORMATS = ("MPEG4", "h.264", "512Kb MPEG4", "h.264 IA", "MPEG4 IA")
MAX_LIST = 300


def _pick(group):
    """The original file first: archive.org's own conversions (derivatives) only when no original exists."""
    return sorted(group, key=lambda f: (f.get("source") != "original", int(f.get("size") or 0)))[0]


def _books(files, entry):
    """[{name, size, files: [PDF, EPUB]}]: one PDF and one EPUB per book (same name without the extension)."""
    by = {}
    for f in files:
        kind = BOOK_FORMATS.get(f.get("format") or "")
        n = str(f["name"])
        if not kind or not n.lower().endswith((".pdf", ".epub")):
            continue
        st = _stem(n)
        if f.get("format") == "Additional Text PDF":           # archive.org's searchable copy: name_text.pdf
            st = re.sub(r"_text$", "", st, flags=re.I)
        by.setdefault(st, {}).setdefault(kind, []).append(f)
    out = []
    for st, kinds in sorted(by.items(), key=lambda kv: kv[0].lower()):
        fs = [dict(entry(_pick(kinds[k])), format=k) for k in ("PDF", "EPUB") if k in kinds]
        out.append({"name": os.path.basename(st), "path": st, "size": sum(f["size"] for f in fs), "files": fs})
    return out[:MAX_LIST]


def _videos(files, entry):
    """[{name, size, files: [MP4]}]: one MP4 per video, the original when it is an MP4."""
    by = {}
    for f in files:
        n = str(f["name"])
        if f.get("format") in VIDEO_FORMATS and n.lower().endswith(".mp4"):
            st = re.sub(r"(_512kb|\.ia)$", "", _stem(n), flags=re.I)
            by.setdefault(st, []).append(f)
    out = []
    for st, group in sorted(by.items(), key=lambda kv: kv[0].lower()):
        f = entry(_pick(group))
        out.append({"name": f["name"], "size": f["size"], "files": [f]})
    return out[:MAX_LIST]


# Best first. Lossless FLAC, then MP3s from the best bit rate down, then Ogg; a WAVE original comes as the FLAC
# archive.org made from it (same sound, half the size), else as itself.
AUDIO_RANK = ("Flac", "24bit Flac", "VBR MP3", "320Kbps MP3", "256Kbps MP3", "192Kbps MP3", "160Kbps MP3",
              "128Kbps MP3", "96Kbps MP3", "64Kbps MP3", "Ogg Vorbis", "Apple Lossless Audio", "AIFF", "WAVE")
AUDIO_EXT = (".flac", ".mp3", ".ogg", ".m4a", ".aif", ".aiff", ".wav")
AUDIO_KIND = {".flac": "FLAC", ".mp3": "MP3", ".ogg": "Ogg", ".m4a": "AAC", ".aif": "AIFF", ".aiff": "AIFF", ".wav": "WAVE"}


def _track_no(v):
    m = re.match(r"\s*0*(\d{1,3})", str(v or ""))
    return int(m.group(1)) if m else 0


def _albums(files, entry, meta):
    """[{name, artist, year, format, size, files: [{name, size, sha1, title, track}]}]: an audio item is one album,
    one file per song (the best format archive.org has of it: see AUDIO_RANK)."""
    audio = [f for f in files if f.get("format") in AUDIO_RANK and str(f["name"]).lower().endswith(AUDIO_EXT)]
    songs = {}                                             # the original file each song comes from -> its copies
    for f in audio:
        key = f["name"] if f.get("source", "original") == "original" else (f.get("original") or f["name"])
        songs.setdefault(key, []).append(f)
    picked = []
    for key, group in songs.items():
        best = min(group, key=lambda f: AUDIO_RANK.index(f["format"]))
        orig = next((f for f in group if f["name"] == key), best)
        title = str(orig.get("title") or best.get("title") or "").strip() or _stem(os.path.basename(key)).replace("_", " ")
        picked.append(dict(entry(best), title=title[:120], track=_track_no(orig.get("track") or best.get("track")),
                           artist=str(orig.get("artist") or orig.get("creator") or "").strip()))
    if not picked:
        return []
    picked.sort(key=lambda t: (t["track"] or 999, t["name"].lower()))
    nos = [t["track"] for t in picked]
    if 0 in nos or len(set(nos)) != len(nos):           # a compilation of songs tagged from other albums: 1, 1, 6...
        for i, t in enumerate(picked, 1):
            t["track"] = i
    tags = [t["artist"] for t in picked if t["artist"]]
    artist = _first(meta.get("creator")).strip() or (max(set(tags), key=tags.count) if tags else "")
    title = _first(meta.get("title")).strip() or _first(meta.get("identifier"))
    kinds = sorted({AUDIO_KIND[os.path.splitext(t["name"])[1].lower()] for t in picked})
    for t in picked:
        t.pop("artist")
    return [{"name": title[:120], "artist": artist[:120], "year": str(meta.get("year") or meta.get("date") or "")[:4],
             "format": " + ".join(kinds), "size": sum(t["size"] for t in picked), "files": picked[:MAX_LIST]}]


# Not worth downloading: Windows and archive.org bookkeeping files, web shortcuts.
JUNK_RE = re.compile(r"(^|/)(thumbs\.db|desktop\.ini|\.ds_store|__ia_thumb\.jpg)$|\.(url|torrent|db|ini|lnk)$", re.I)
COLLECTION_KINDS = (("songs", AUDIO_EXT), ("pictures", (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp")),
                    ("documents", (".pdf", ".epub", ".txt", ".nfo", ".log", ".cue", ".m3u", ".m3u8", ".sfv", ".md5")),
                    ("videos", (".mp4", ".mkv", ".avi", ".mov", ".m4v", ".vob", ".mpg", ".mpeg", ".webm")))


def _collection(files, entry, meta, identifier):
    """An audio item that is a whole collection (songs in many folders, such as Artist/Album/..., or more songs than
    one album holds): {name, artist, size, counts, files: every file the uploader put there, in its own folders}.
    None for an item that is one album."""
    if str(meta.get("mediatype") or "") not in ("audio", "etree"):
        return None
    keep = [f for f in files if not JUNK_RE.search(str(f["name"])) and f.get("format") != "Metadata"
            and not str(f["name"]).startswith(identifier + "_")]
    songs = [f for f in keep if str(f["name"]).lower().endswith(AUDIO_EXT)]
    folders = {os.path.dirname(str(f["name"])) for f in songs}
    if not songs or (len(folders) < 2 and len(songs) <= MAX_LIST):
        return None
    counts = {k: 0 for k, _ in COLLECTION_KINDS}
    counts["other"] = 0
    for f in keep:
        k = next((k for k, ext in COLLECTION_KINDS if str(f["name"]).lower().endswith(ext)), "other")
        counts[k] += 1
    title = _first(meta.get("title")).strip() or identifier
    out, taken = [], set()
    for f in keep:
        parts = local_parts(f["name"], taken)
        if parts:
            out.append(dict(entry(f), out_parts=parts, path="/".join(parts)))
    return {"name": identifier, "title": title[:120], "artist": _first(meta.get("creator")).strip()[:120],
            "size": sum(f["size"] for f in out), "counts": counts, "folders": len(folders), "songs": len(songs),
            "files": out}


LOCAL_MAX = 150          # characters of a file's path inside its collection: with the library folder in front it
#                          stays under Windows' 260-character limit, so Explorer and every program can open it


def local_parts(name, taken):
    """The folders and file name a collection's file is saved as: each part cleaned the way every PC accepts (no
    ? : * and no trailing spaces or dots), shortened so the whole path fits, and never the same as one already
    taken (taken: a set of lower-case paths, updated). None for a name that leaves its folder ("..")."""
    import audiolib
    raw = str(name or "").split("/")
    if not raw or any(p in ("", ".", "..") for p in raw) or "\\" in str(name) or len(raw) > 12:
        return None
    stem, ext = os.path.splitext(raw[-1])
    ext = audiolib.clean(ext, 10) if ext and len(ext) <= 10 else ""
    folders = [audiolib.clean(p, 60) or "_" for p in raw[:-1]]
    while folders and sum(len(p) + 1 for p in folders) > LOCAL_MAX - 40:
        longest = max(range(len(folders)), key=lambda i: len(folders[i]))
        folders[longest] = audiolib.clean(folders[longest][:max(8, len(folders[longest]) - 10)], 60) or "_"
    room = LOCAL_MAX - sum(len(p) + 1 for p in folders) - len(ext)
    base = audiolib.clean(stem, max(8, room)) or "_"
    n = 2
    while True:
        file = base + ext if n == 2 else f"{base[:max(8, room - 5)]} ({n - 1}){ext}"
        key = "/".join(folders + [file]).lower()
        if key not in taken:
            taken.add(key)
            return folders + [file]
        n += 1


HOST_RE = re.compile(r"[a-z0-9-]+(\.[a-z0-9-]+)*\.archive\.org")
DIR_RE = re.compile(r"/[0-9]+/items/[A-Za-z0-9._-]+")


def mirror_urls(meta, identifier, name):
    """Every https URL of one file of an item: the servers archive.org lists as working for it (US and Canada),
    then archive.org/download/ (which redirects to one of them). Only *.archive.org hosts are used."""
    path = urllib.parse.quote(name)
    out = []

    def add(server, d):
        server = str(server or "").lower()
        if HOST_RE.fullmatch(server) and DIR_RE.fullmatch(str(d or "")):
            u = f"https://{server}{d}/{path}"
            if u not in out:
                out.append(u)
    for sv in meta.get("workable_servers") or [x for x in (meta.get("d1"), meta.get("d2")) if x]:
        add(sv, meta.get("dir"))
    for alt in ((meta.get("alternate_locations") or {}).get("workable") or []):
        if isinstance(alt, dict):
            add(alt.get("server"), alt.get("dir"))
    out.append(f"https://archive.org/download/{urllib.parse.quote(identifier)}/{path}")
    return out


def _sha1(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(BLOCK), b""):
            h.update(b)
    return h.hexdigest()


def _safe_name(name, depth=4):
    """A path inside the item ("Game.iso", "CD2/Game.cue"): no drive letters, backslashes, empty parts or "..",
    and never a torrent. Returns its parts."""
    n = str(name or "")
    parts = n.split("/")
    if not n or "\\" in n or ":" in n or any(p in ("", ".", "..") for p in parts) or len(parts) > depth or \
            n.lower().endswith(".torrent"):
        raise ValueError(f"archive.org lists a file this app won't download: {n}")
    return parts


def download(identifier, disc, dest_dir, progress=None, cancelled=None, limit=MAX_DISC, verified=None, on_file=None,
             on_retry=None, parallel=1, board=None):
    """Download one disc (from item()) into dest_dir. Returns the path of its ISO or CUE. Files already there with
    the right SHA-1 are kept; a .part file carries on where it stopped. parallel > 1 fetches that many small files
    at once (a collection of thousands of songs), spread over the servers archive.org lists for the item; a file
    that fails is tried again on the next server."""
    _check_id(identifier)
    files = [dict(f, parts=f.get("out_parts") or _safe_name(f["name"])) for f in disc["files"]]
    total = sum(int(f.get("size") or 0) for f in files)
    if limit and total > limit:
        raise RuntimeError(f"That is {total / 2 ** 30:.1f} GB: bigger than any one disc, so it isn't downloaded.")
    os.makedirs(dest_dir, exist_ok=True)
    for f in files:
        f["out"] = os.path.join(dest_dir, *f["parts"])
    have = sum(os.path.getsize(p) for f in files for p in (f["out"], f["out"] + ".part") if os.path.isfile(p))
    free = shutil.disk_usage(dest_dir)[2]
    need = total - have
    if need > free - (256 << 20):
        raise RuntimeError(f"Not enough free space: the download needs {need / 2 ** 30:.1f} GB and the library drive "
                           f"has {free / 2 ** 30:.1f} GB free (the image needs as much again when it goes into the library).")
    board = board or dlconns.NOBOARD
    lock = threading.RLock()
    st = {"done": 0, "meta": None, "flying": {}, "failed": None}

    def meta():
        with lock:
            if st["meta"] is None:
                try:
                    st["meta"] = _get_json(f"https://archive.org/metadata/{urllib.parse.quote(identifier)}")
                except Exception:                        # noqa: BLE001  archive.org/download/ alone still works
                    st["meta"] = {}
            return st["meta"]

    def tell():
        if progress:
            progress(st["done"] + sum(st["flying"].values()), total)

    def finished(f, size, checked=True):
        with lock:
            st["flying"].pop(f["name"], None)
            st["done"] += size
            tell()
            if checked and on_file:
                on_file(f["name"])

    def stop():
        return bool(st["failed"]) or bool(cancelled and cancelled())

    def urls_of(name, attempt, slot):
        first = f"https://archive.org/download/{urllib.parse.quote(identifier)}/{urllib.parse.quote(name)}"
        if attempt == 0 and parallel <= 1:
            return first
        every = [u for u in mirror_urls(meta(), identifier, name) if u != first] + [first]
        return every[(slot + attempt) % len(every)]

    def one(f, slot=0):
        out = f["out"]
        os.makedirs(os.path.dirname(out), exist_ok=True)
        size, want = int(f.get("size") or 0), (f.get("sha1") or "").lower()
        if verified is not None and f["name"] in verified and os.path.isfile(out) and os.path.getsize(out) == size:
            return finished(f, size, checked=False)     # checked on an earlier try: no need to read it again
        if os.path.isfile(out) and os.path.getsize(out) == size and (not want or _sha1(out) == want):
            return finished(f, size)
        if size >= multiget.SPLIT_AT:                   # big: parallel pieces from every server that has it
            base = st["done"]
            try:
                multiget.fetch(mirror_urls(meta(), identifier, f["name"]), out, size, want, headers=UA, opener=_open,
                               progress=(lambda a, b, base=base: progress(base + a, total)) if progress else None,
                               cancelled=cancelled, board=board, name=f["name"])
                return finished(f, size)
            except multiget.NoRanges:
                for p in (out + ".part", out + ".part.json"):          # no server sends pieces: one stream
                    if os.path.isfile(p):
                        os.remove(p)
        part = out + ".part"
        for attempt in range(len(RETRY_WAITS) + 1):     # a dropped or silent connection: wait, then carry on
            cid = None
            try:
                start = os.path.getsize(part) if os.path.isfile(part) else 0
                if size and start > size:
                    os.remove(part)
                    start = 0
                headers = dict(UA, **({"Range": f"bytes={start}-"} if start else {}))
                url = urls_of(f["name"], attempt, slot)
                cid = board.open(url, f["name"], size)
                board.got(cid, start)
                with _open(urllib.request.Request(url, headers=headers), timeout=120) as r:
                    board.connected(cid, getattr(r, "geturl", lambda: None)())
                    if start and getattr(r, "status", 200) != 206:       # the server sent the whole file: start again
                        start = 0
                    with open(part, "ab" if start else "wb") as fo:
                        got = start
                        while True:
                            if stop():
                                raise RuntimeError("Download stopped. Press Download again to carry on where it stopped.")
                            b = r.read(BLOCK)
                            if not b:
                                break
                            fo.write(b)
                            got += len(b)
                            if size and got > size:
                                raise RuntimeError(f"{f['name']} came in bigger than archive.org says it is.")
                            board.got(cid, got)
                            with lock:
                                st["flying"][f["name"]] = got
                                tell()
                if not size or os.path.getsize(part) == size:
                    board.close(cid, "done")
                    break
                raise ConnectionError(f"stopped at {os.path.getsize(part) >> 20} of {size >> 20} MB")
            except Exception as e:                       # noqa: BLE001  sorted by _passing below
                board.close(cid, "dropped" if stop() else "failed", e)
                if stop() or not _passing(e):
                    raise
                if attempt == len(RETRY_WAITS):
                    raise RuntimeError(f"archive.org did not answer for {f['name']} after {attempt + 1} tries ({e}). "
                                       "Press Download again to carry on where it stopped.") from e
                wait = RETRY_WAITS[attempt]
                board.note(f"Trying {f['name']} again in {wait} seconds (try {attempt + 2} of {len(RETRY_WAITS) + 1})")
                if on_retry:
                    on_retry(f["name"], attempt + 1, wait)
                _sleep(wait, stop)
        if size and os.path.getsize(part) != size:
            raise RuntimeError(f"{f['name']} stopped at {os.path.getsize(part) >> 20} of {size >> 20} MB. "
                               "Press Download again to carry on.")
        if want and _sha1(part) != want:
            os.remove(part)
            raise RuntimeError(f"{f['name']} does not match the SHA-1 archive.org lists for it, so it was deleted.")
        os.replace(part, out)
        finished(f, size)

    small = [f for f in files if int(f.get("size") or 0) < multiget.SPLIT_AT]
    if parallel > 1 and len(small) > 1:
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=parallel, thread_name_prefix="ia-get") as pool:
            jobs = [pool.submit(one, f, i) for i, f in enumerate(small)]
            for fut in concurrent.futures.as_completed(jobs):
                e = fut.exception()
                if e is not None and not st["failed"]:
                    st["failed"] = e                     # the other files stop where they are (kept as .part)
        if st["failed"]:
            raise st["failed"]
        for f in files:
            if f not in small:
                one(f)
    else:
        for f in files:
            one(f)
    return files[0]["out"]
