"""Find disc images on the Internet Archive (archive.org) and download one into the library.

Search: archive.org's own search (advancedsearch.php) for items that hold a disc image (format "ISO Image" or a
"Cue Sheet" with its BIN files), by content type (games, applications, operating systems, movies, music) and
operating system. Items that can only be borrowed while logged in ("access-restricted") are left out: they can't
be downloaded. Titles that offer cracks, key generators or warez are left out too (the app never handles them).

Download: one disc of an item (an ISO, or a CUE with its BINs) over plain HTTPS from archive.org/download/, into
a folder of its own. A download that is cut off carries on from where it stopped (HTTP Range). Every file must
match the SHA-1 that archive.org lists for it; a file that doesn't is deleted. The caller then runs the virus
check (safety.check) and files the image like "Add a downloaded game" (importer.do_import).

Only archive.org is contacted. Torrents are never used.
"""
import hashlib
import json
import os
import re
import shutil
import urllib.parse
import urllib.request

UA = {"User-Agent": "CDArchiveStation (disc search; +https://github.com/cmarvel1975/cd-archive-station)"}
SEARCH_URL = "https://archive.org/advancedsearch.php"
ROWS = 50
BLOCK = 1 << 20
IMAGE_FORMATS = '("ISO Image" OR "Cue Sheet")'
MAX_DISC = 10 << 30               # a dual-layer DVD is 8.5 GB: anything bigger is not one disc

CONTENT = [
    ("games", "Games", 'mediatype:software AND (subject:(game OR games OR gaming) OR collection:(classicpcgames OR '
                       'softwarelibrary_win3_games OR softwarelibrary_msdos_games OR softwarelibrary_win95_games))'),
    ("applications", "Applications", "mediatype:software AND -subject:(game OR games) AND -collection:(classicpcgames)"),
    ("os", "Operating systems", 'mediatype:software AND (collection:(operatingsystemcds OR operatingsystemsoftware) OR '
                                'subject:("operating system" OR "operating systems"))'),
    ("movies", "Movies and video", "mediatype:movies"),
    ("music", "Music and audio", "mediatype:audio"),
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
    return {"content": [{"id": i, "label": label} for i, label, _ in CONTENT],
            "os": [{"id": i, "label": label} for i, label, _ in OS]}


def _words(text):
    """Plain search words: letters, digits and a few joiners. Field names, brackets and operators can't get in."""
    ws = re.findall(r"[A-Za-z0-9][A-Za-z0-9'.-]*", text or "")
    return [w for w in ws if w.upper() not in ("AND", "OR", "NOT", "TO")][:12]


def build_query(content, os_id, words=""):
    c = dict((i, q) for i, _, q in CONTENT).get(content)
    o = dict((i, q) for i, _, q in OS).get(os_id)
    if c is None or o is None:
        raise ValueError("Pick a content type and an operating system from the lists.")
    q = f"({c}) AND format:{IMAGE_FORMATS} AND -access-restricted-item:true"
    if o:
        q += f" AND (subject:({o}) OR title:({o}))"
    ws = _words(words)
    if ws:
        q += " AND title:(" + " AND ".join(ws) + ")"
    return q


def _open(req, timeout=60):
    return urllib.request.urlopen(req, timeout=timeout)


def _get_json(url):
    with _open(urllib.request.Request(url, headers=UA), timeout=30) as r:
        return json.loads(r.read())


def license_name(url):
    u = (url or "").lower()
    return next((v for k, v in LICENSES.items() if k in u), "See the item page" if u else "")


def search(content, os_id, words="", page=1):
    """{results: [{id, title, year, size, downloads, license, url}], total, hidden, page}."""
    page = max(1, min(int(page or 1), 200))
    q = urllib.parse.urlencode({"q": build_query(content, os_id, words),
                                "fl[]": ["identifier", "title", "year", "item_size", "downloads", "licenseurl",
                                         "access-restricted-item"],
                                "rows": ROWS, "page": page, "output": "json", "sort[]": "downloads desc"}, doseq=True)
    d = _get_json(f"{SEARCH_URL}?{q}").get("response", {})
    out, hidden = [], 0
    for x in d.get("docs", []):
        i, title = str(x.get("identifier") or ""), str(x.get("title") or "")
        restricted = str(x.get("access-restricted-item") or "").lower() == "true"
        if not ID_RE.fullmatch(i) or restricted or NOT_ALLOWED.search(title) or NOT_ALLOWED.search(i):
            hidden += 1
            continue
        out.append({"id": i, "title": title or i, "year": str(x.get("year") or ""), "size": int(x.get("item_size") or 0),
                    "downloads": int(x.get("downloads") or 0), "license": license_name(x.get("licenseurl")),
                    "url": f"https://archive.org/details/{i}"})
    return {"results": out, "total": int(d.get("numFound") or 0), "hidden": hidden, "page": page}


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
    title = m.get("title")
    title = (title[0] if isinstance(title, list) and title else title) or identifier
    return {"id": identifier, "title": str(title), "year": str(m.get("year") or m.get("date") or "")[:4],
            "license": license_name(m.get("licenseurl")), "url": f"https://archive.org/details/{identifier}",
            "discs": discs}


def _sha1(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(BLOCK), b""):
            h.update(b)
    return h.hexdigest()


def _safe_name(name):
    """A path inside the item ("Game.iso", "CD2/Game.cue"): no drive letters, backslashes, empty parts or "..",
    and never a torrent. Returns its parts."""
    n = str(name or "")
    parts = n.split("/")
    if not n or "\\" in n or ":" in n or any(p in ("", ".", "..") for p in parts) or len(parts) > 4 or \
            n.lower().endswith(".torrent"):
        raise ValueError(f"archive.org lists a file this app won't download: {n}")
    return parts


def download(identifier, disc, dest_dir, progress=None, cancelled=None):
    """Download one disc (from item()) into dest_dir. Returns the path of its ISO or CUE. Files already there with
    the right SHA-1 are kept; a .part file carries on where it stopped."""
    _check_id(identifier)
    files = [dict(f, parts=_safe_name(f["name"])) for f in disc["files"]]
    total = sum(int(f.get("size") or 0) for f in files)
    if total > MAX_DISC:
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
    done = 0
    for f in files:
        out = f["out"]
        os.makedirs(os.path.dirname(out), exist_ok=True)
        size, want = int(f.get("size") or 0), (f.get("sha1") or "").lower()
        if os.path.isfile(out) and os.path.getsize(out) == size and (not want or _sha1(out) == want):
            done += size
            if progress:
                progress(done, total)
            continue
        part = out + ".part"
        start = os.path.getsize(part) if os.path.isfile(part) else 0
        if size and start > size:
            os.remove(part)
            start = 0
        url = f"https://archive.org/download/{urllib.parse.quote(identifier)}/{urllib.parse.quote(f['name'])}"
        headers = dict(UA, **({"Range": f"bytes={start}-"} if start else {}))
        with _open(urllib.request.Request(url, headers=headers), timeout=120) as r:
            if start and getattr(r, "status", 200) != 206:       # the server sent the whole file: start again
                start = 0
            with open(part, "ab" if start else "wb") as fo:
                got = start
                while True:
                    if cancelled and cancelled():
                        raise RuntimeError("Download stopped. Press Download again to carry on where it stopped.")
                    b = r.read(BLOCK)
                    if not b:
                        break
                    fo.write(b)
                    got += len(b)
                    if size and got > size:
                        raise RuntimeError(f"{f['name']} came in bigger than archive.org says it is.")
                    if progress:
                        progress(done + got, total)
        if size and os.path.getsize(part) != size:
            raise RuntimeError(f"{f['name']} stopped at {os.path.getsize(part) >> 20} of {size >> 20} MB. "
                               "Press Download again to carry on.")
        if want and _sha1(part) != want:
            os.remove(part)
            raise RuntimeError(f"{f['name']} does not match the SHA-1 archive.org lists for it, so it was deleted.")
        os.replace(part, out)
        done += size
        if progress:
            progress(done, total)
    return files[0]["out"]
