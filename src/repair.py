"""Repair and patch: the "fixed" and "patched" copies of a game.

fixed    A disc image whose unreadable sectors are filled from another copy of the same file: an
         official patch that ships the file unchanged, another dump of the same disc, a backup, a
         copy installed on a hard disk years ago... A candidate is accepted only when it matches
         EVERY byte that was read from the disc (thousands to millions of bytes), so it is provably
         the same file; the missing bytes are then copied in and the raw sectors rebuilt with their
         own EDC/ECC. The original image is never touched: the fixed copy is a new image.

patched  The game brought to a newer version with an official patch: the patch's files replace the
         disc's files and a new ISO is built (isowrite.py). Patches that are programs (they change an
         installed game) are run in DOSBox on the installed copy instead (mountplay.py).

Candidate sources: a file, a folder (searched recursively), an archive of any format 7-Zip opens
(patches are usually ZIP, LZH, ARJ or self-extracting EXE), a disc image (ISO, BIN/CUE), or an
Internet Archive item (archive.org; files inside ZIPs are fetched one by one, not the whole ZIP).
"""
import hashlib
import json
import os
import time
import re
import shutil
import tempfile
import urllib.parse
import urllib.request

import hostos
import iso9660
import isowrite
import multiget
import rawgen
import safety
import tools

UA = {"User-Agent": "CDArchiveStation/0.6 (disc repair)"}
IMAGE_EXT = (".iso", ".bin", ".img")
MAX_IMAGES = 3            # disc images or archives fetched whole from one archive.org item


def _work(prefix):
    """A new work folder on disk (Linux: ~/.cache, not RAM-backed /tmp; downloads can be hundreds of MB)."""
    try:
        return tempfile.mkdtemp(prefix=prefix, dir=hostos.work_dir())
    except OSError:
        return tempfile.mkdtemp(prefix=prefix)


# ---------------------------------------------------------------- what is damaged
def damaged_files(bin_or_iso, bad_lbas):
    """[{'path','lba','size','sectors','bad': [lba...]}] for files that hold unproven sectors.
    A damaged disc image stored on the disc (a burned CD holding GAME.ISO) is opened: the files inside it
    that hold the bad sectors are listed as "\\GAME.ISO>\\OBJECTS.DSR", with their sectors mapped onto the
    outer disc, so the game file is what gets searched for and filled in. Bad sectors of the image that no
    inner file owns (its own folders) stay on the image entry."""
    bad = set(bad_lbas)
    out = []
    with iso9660.Image(bin_or_iso) as img:
        for e in iso9660.walk(img):
            if e["dir"]:
                continue
            hit = [l for l in range(e["lba"], e["lba"] + e["sectors"]) if l in bad]
            if not hit:
                continue
            inner = _inside_image(img, e, hit)
            covered = {l for d in inner for l in d["bad"]}
            out += inner
            rest = [l for l in hit if l not in covered]
            if rest:
                out.append({**e, "bad": rest})
    return out


def _inside_image(img, e, hit):
    """The files of a disc image stored as file e that hold the bad sectors hit (outer LBAs)."""
    if not e["path"].lower().endswith(".iso") or not e["size"] or e["size"] % 2048:
        return []
    try:
        sub = iso9660.SubImage(img, e["lba"], e["size"] // 2048)
        if not iso9660.pvd(sub):
            return []
        out = []
        for f in iso9660.walk(sub):
            if f["dir"]:
                continue
            first = e["lba"] + f["lba"]
            fhit = [l for l in hit if first <= l < first + f["sectors"]]
            if fhit and first + f["sectors"] <= e["lba"] + e["sectors"]:
                out.append({**f, "path": e["path"] + ">" + f["path"], "lba": first, "bad": fhit})
        return out
    except Exception:                                    # a broken inner image: repair the image file as a whole
        return []


def known_bytes(img, entry, bad):
    """(data, known_mask_ranges): the file's bytes as read, and which byte ranges are proven."""
    data = bytearray(img.read(entry["lba"], entry["size"]))
    known = []
    for i in range(entry["sectors"]):
        lba = entry["lba"] + i
        a, b = i * 2048, min((i + 1) * 2048, entry["size"])
        if lba not in bad:
            known.append((a, b))
    return data, known


def proves(candidate, data, known):
    """True when the candidate has the same size and equals every proven byte."""
    if len(candidate) != len(data):
        return False, 0
    n = 0
    for a, b in known:
        if candidate[a:b] != data[a:b]:
            return False, n
        n += b - a
    return True, n


# ---------------------------------------------------------------- candidate sources
def _walk_files(folder):
    for dp, _, fs in os.walk(folder):
        for f in fs:
            yield os.path.join(dp, f)


def _inner_label(path, root):
    """A file's name inside an unpacked image or archive, without the temp folder it was unpacked to."""
    rel = path[len(root):] if path.lower().startswith(root.lower()) else os.path.basename(path)
    return "\\" + rel.replace("/", "\\").lstrip("\\")


def local_candidates(source, want_names, want_sizes, work):
    """Yield (label, path) of files in source that could be one of the wanted files."""
    names = {n.lower() for n in want_names}
    src = source.strip().strip('"')
    unpacked = None           # the temp folder an image or archive was unpacked to (labels drop it)
    if os.path.isdir(src):
        pool = list(_walk_files(src))
    elif src.lower().endswith(IMAGE_EXT) or src.lower().endswith(".cue"):
        img_path = src
        if src.lower().endswith(".cue"):
            m = re.search(r'FILE\s+"([^"]+)"', open(src, encoding="utf-8", errors="replace").read())
            img_path = os.path.join(os.path.dirname(src), m.group(1)) if m else src
        out = os.path.join(work, "img_" + hashlib.md5(img_path.encode()).hexdigest()[:8])
        with iso9660.Image(img_path) as img:
            ents = [e for e in iso9660.walk(img) if not e["dir"] and
                    (os.path.basename(e["path"]).lower() in names or e["size"] in want_sizes)]
        iso9660.extract(img_path, out, only={e["path"] for e in ents})
        pool = list(_walk_files(out))
        unpacked = out
    elif os.path.isfile(src):
        pool = [src]
        low = src.lower()
        if low.endswith((".zip", ".7z", ".rar", ".lzh", ".lha", ".arj", ".cab", ".exe", ".msi", ".gz", ".tar")):
            try:
                out = tools.extract_archive(src, os.path.join(work, "arc_" + hashlib.md5(src.encode()).hexdigest()[:8]))
                pool += list(_walk_files(out))
                unpacked = out
            except Exception:
                pass
    else:
        return
    for p in pool:
        try:
            sz = os.path.getsize(p)
        except OSError:
            continue
        if os.path.basename(p).lower() in names or sz in want_sizes:
            yield (os.path.relpath(p, src) if os.path.isdir(src) else p if p == src
                   else _inner_label(p, unpacked) if unpacked else p), p
        # a disc image in a folder or archive (a redump-style "Game (USA).bin"): the damaged files may be inside
        if p != src and p.lower().endswith(IMAGE_EXT) and sz >= 18 * 2048 and sz not in want_sizes:
            try:
                for lbl, q in local_candidates(p, want_names, want_sizes, work):
                    yield f"{os.path.basename(p)}:{lbl}", q
            except Exception:
                pass
        # nested archives inside a patch folder
        if p.lower().endswith((".zip", ".lzh", ".arj", ".exe", ".cab")) and p != src and sz < 300 << 20:
            try:
                sub = tools.extract_archive(p, p + "_x")
                for q in _walk_files(sub):
                    if os.path.basename(q).lower() in names or os.path.getsize(q) in want_sizes:
                        yield os.path.relpath(q, os.path.dirname(p)), q
            except Exception:
                pass


def ia_search(query, rows=40):
    """Internet Archive items for a game: [{'id','title','year','downloads'}].

    A plain title is searched in item titles among software items (a bare full-text query returns
    web crawls first); a query with a field (``title:``, ``mediatype:``) is passed as it is."""
    if ":" not in query:
        words = re.sub(r"[^\w\s.'-]", " ", query).strip()
        query = f"title:({words}) AND mediatype:software" if words else "mediatype:software"
    q = urllib.parse.urlencode({"q": query, "fl[]": ["identifier", "title", "year", "downloads", "mediatype"],
                                "rows": rows, "output": "json", "sort[]": "downloads desc"}, doseq=True)
    d = json.loads(urllib.request.urlopen(urllib.request.Request(
        "https://archive.org/advancedsearch.php?" + q, headers=UA), timeout=30).read())
    return [{"id": x.get("identifier"), "title": x.get("title"), "year": x.get("year"),
             "downloads": x.get("downloads"), "type": x.get("mediatype")} for x in d.get("response", {}).get("docs", [])]


def ia_files(identifier):
    """Files of an Internet Archive item: [{'name','size','md5','sha1','crc32'}]."""
    d = json.loads(urllib.request.urlopen(urllib.request.Request(
        f"https://archive.org/metadata/{urllib.parse.quote(identifier)}", headers=UA), timeout=30).read())
    return [{"name": f.get("name"), "size": int(f.get("size") or 0), "md5": f.get("md5"), "sha1": f.get("sha1"),
             "crc32": f.get("crc32"), "format": f.get("format")} for f in d.get("files", [])]


def ia_zip_listing(identifier, zip_name):
    """Members of a ZIP inside an Internet Archive item, without downloading it: [(member, size)]."""
    url = f"https://archive.org/download/{urllib.parse.quote(identifier)}/{urllib.parse.quote(zip_name)}/"
    html = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60).read().decode("utf-8", "replace")
    out = []
    for m in re.finditer(r'<a href="[^"]*?/([^"/]+(?:/[^"/]+)*)">([^<]+)</a>.*?<td[^>]*>[^<]*</td>\s*<td[^>]*>(\d+)</td>', html, re.S):
        out.append((urllib.parse.unquote(m.group(2)), int(m.group(3))))
    if not out:   # simpler layout
        for m in re.finditer(r'href="//archive\.org/download/[^"]+?\.zip/([^"]+)"', html, re.I):
            out.append((urllib.parse.unquote(m.group(1)), -1))
    return out


def _length(r):
    try:
        return int(r.headers.get("Content-Length") or 0) or None
    except (AttributeError, ValueError):
        return None


_DL_SAY = [None]      # make_fixed points this at its progress line while it runs, so downloads count their MB


def _copy_download(r, fo, max_bytes, total, say=None, every=1.0):
    """Copy a download to fo in 1 MB blocks, refusing past max_bytes; tell say "12 of 300 MB" about once a second."""
    got, last = 0, 0.0
    while True:
        b = r.read(1 << 20)
        if not b:
            break
        got += len(b)
        if got > max_bytes:
            raise RuntimeError("download larger than the limit")
        fo.write(b)
        if say and time.monotonic() - last >= every:
            last = time.monotonic()
            say(f"downloaded {got >> 20} of {total >> 20} MB" if total else f"downloaded {got >> 20} MB")
    if say and total:
        say(f"downloaded {got >> 20} of {total >> 20} MB")
    return got


def _ia_meta(identifier):
    return json.loads(urllib.request.urlopen(urllib.request.Request(
        f"https://archive.org/metadata/{urllib.parse.quote(identifier)}", headers=UA), timeout=60).read())


def ia_fetch(identifier, path, dest_dir, max_bytes=800 << 20):
    url = f"https://archive.org/download/{urllib.parse.quote(identifier)}/{urllib.parse.quote(path)}"
    os.makedirs(dest_dir, exist_ok=True)
    out = os.path.join(dest_dir, re.sub(r"[^\w.\-]+", "_", path)[-120:])
    try:                       # a big file of the item itself: parallel pieces from every server, SHA-1 checked
        meta = _ia_meta(identifier)
        f = next((x for x in meta.get("files") or [] if x.get("name") == path), None)
        size = int((f or {}).get("size") or 0)
    except Exception:                                    # noqa: BLE001  one plain stream still works
        meta, f, size = {}, None, 0
    if f and multiget.SPLIT_AT <= size <= max_bytes:
        import iaget
        say, last = _DL_SAY[0], [0.0]

        def prog(a, b):
            if say and (time.monotonic() - last[0] >= 1.0 or a == b):
                last[0] = time.monotonic()
                say(f"downloaded {a >> 20} of {b >> 20} MB (in pieces from several archive.org servers)")
        try:
            multiget.fetch(iaget.mirror_urls(meta, identifier, path), out, size, f.get("sha1") or "", headers=UA,
                           progress=prog)
            return out
        except multiget.NoRanges:
            pass
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=120) as r, open(out, "wb") as fo:
        _copy_download(r, fo, max_bytes, _length(r), say=_DL_SAY[0])
    return out


# words that name no game: an image called "linux_game_disc_1.iso" says nothing about which game it holds
NOT_A_GAME_WORD = {"linux", "windows", "win", "win95", "win98", "dos", "mac", "pc", "cd", "cdrom", "dvd", "disc",
                   "disk", "game", "games", "the", "and", "for", "iso", "img", "bin", "image", "images", "full",
                   "version", "edition", "setup", "install", "data", "loki", "usa", "europe", "english", "rev"}


def _game_words(s):
    return [w for w in re.findall(r"[a-z0-9]+", str(s).lower())
            if len(w) >= 3 and not w.isdigit() and w not in NOT_A_GAME_WORD and not re.fullmatch(r"v?\d+[a-z]?", w)]


def _short_for(token, words):
    """Is token a short name made of the starts of three or more words in a row ("civctp" = CIVilization
    Call To Power)? The first piece must be at least two letters."""
    def fits(t, i, used):
        if not t:
            return used >= 3
        if i >= len(words):
            return False
        w = words[i]
        return any(t.startswith(w[:k]) and fits(t[k:], i + 1, used + 1)
                   for k in range(min(len(w), len(t)), 0 if used else 1, -1))
    return len(token) >= 4 and any(fits(token, i, 0) for i in range(len(words)))


def image_score(name, hints):
    """How well a disc image's name (with the folders it sits in) matches the game: 0 = nothing in common.
    A hint (a title, or a damaged file's name without extension) counts when its words, run together, appear
    in the name ("CIVCTP" in "civctp-1.0.iso"), when one of its words is a short name of the game's words
    ("Linux CivCTP 1.0" and "Civilization Call to Power"), or when they share words."""
    path = os.path.splitext(str(name).replace("\\", "/"))[0]
    words = set(_game_words(path))
    every = re.findall(r"[a-z0-9]+", path.lower())
    compact = "".join(every)
    score = 0
    for h in hints:
        hw = _game_words(h)
        joined = "".join(hw)
        if len(joined) >= 4 and joined in compact:
            score += 10
        score += 5 * sum(1 for w in hw if w not in words and _short_for(w, every))
        score += len(words & set(hw))
    return score


def ia_candidates(identifier, want_names, want_sizes, work, say=lambda m: None, max_bytes=800 << 20, hints=()):
    """Look inside an archive.org item for the wanted files: loose files of the right name/size, members of
    ZIPs (fetched individually), and disc images (fetched whole only if under max_bytes).

    Disc images come last, best match to the game first (hints: its titles; the damaged files' own names
    count too). An item with more images than MAX_IMAGES is a collection of many games: there only images
    whose names match the game are fetched."""
    names = {n.lower() for n in want_names}
    hints = list(hints) + [os.path.splitext(n)[0] for n in want_names]
    files = ia_files(identifier)
    dl = os.path.join(work, "ia_" + re.sub(r"\W+", "_", identifier)[:40])
    found = []            # disc images and archives worth fetching whole: (path in item, size, zip it sits in)
    for f in files:
        n = f["name"]
        if not safety.allowed_name(n):
            continue
        base = os.path.basename(n).lower()
        # archive.org lists each file's size: a file of another size cannot be the damaged one, so skip it
        if (f["size"] in want_sizes) if f["size"] else (base in names):
            say(f"archive.org: fetching {n}")
            yield f"archive.org/{identifier}/{n}", ia_fetch(identifier, n, dl, max_bytes)
        elif n.lower().endswith(".zip"):
            try:
                members = ia_zip_listing(identifier, n)
            except Exception:
                members = []
            for m, sz in members:
                if (sz in want_sizes) if sz else (os.path.basename(m).lower() in names):
                    say(f"archive.org: fetching {m} from inside {n}")
                    yield f"archive.org/{identifier}/{n}/{m}", ia_fetch(identifier, f"{n}/{m}", dl, max_bytes)
                elif m.lower().endswith(IMAGE_EXT) and sz and sz <= max_bytes:
                    # the game's disc image (redump sets keep "Game (USA).bin" in a ZIP): fetch just that member
                    found.append((m, sz, n))
        elif n.lower().endswith(IMAGE_EXT + (".7z", ".rar")) and f["size"] and f["size"] <= max_bytes:
            found.append((n, f["size"], None))
    ranked = sorted(found, key=lambda x: -image_score(x[0], hints))       # stable: item order among equals
    if len(found) > MAX_IMAGES:
        ranked = [x for x in ranked if image_score(x[0], hints) > 0]
        if not ranked:
            say(f"archive.org: {identifier} holds {len(found)} disc images, none named like this game; skipped them")
    for m, sz, z in ranked[:MAX_IMAGES]:
        if z:
            say(f"archive.org: fetching disc image {m} ({sz >> 20} MB) from inside {z}")
            p = ia_fetch(identifier, f"{z}/{m}", dl, max_bytes)
            lab = f"archive.org/{identifier}/{z}/{m}"
        else:
            kind = "disc image" if m.lower().endswith(IMAGE_EXT) else "archive"
            say(f"archive.org: fetching {kind} {m} ({sz >> 20} MB)")
            p = ia_fetch(identifier, m, dl, max_bytes)
            lab = f"archive.org/{identifier}/{m}"
        for lbl, q in local_candidates(p, want_names, want_sizes, work):
            yield f"{lab}:{lbl}", q


# ---------------------------------------------------------------- build the fixed copy
def url_fetch(url, dest_dir, max_bytes=800 << 20):
    """Download one http/https/ftp link into dest_dir (refuses torrents and magnet links)."""
    ok, why = safety.allowed_url(url)
    if not ok:
        raise RuntimeError(why)
    os.makedirs(dest_dir, exist_ok=True)
    name = os.path.basename(urllib.parse.urlparse(url).path) or "download"
    out = os.path.join(dest_dir, re.sub(r"[^\w.\-]+", "_", urllib.parse.unquote(name))[-120:])
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=120) as r, open(out, "wb") as fo:
        _copy_download(r, fo, max_bytes, _length(r), say=_DL_SAY[0])
    return out


def ftp_listing(url):
    """Names in a public FTP folder (anonymous), from urllib's plain listing."""
    text = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60).read().decode("latin-1", "replace")
    names = []
    for line in text.splitlines():
        parts = line.split()
        if parts and not line.startswith("d"):
            names.append(parts[-1])
    return names


ARCHIVE_EXT = (".zip", ".7z", ".rar", ".lzh", ".lha", ".arj", ".cab", ".exe", ".gz", ".tar")


def url_candidates(url, want_names, want_sizes, work, say=lambda m: None):
    """A link: one file (downloaded, then searched like a file on this PC), or a public FTP folder ending in /
    (only files with a wanted name, or archives under 100 MB, are fetched)."""
    names = {n.lower() for n in want_names}
    dl = os.path.join(work, "url_" + hashlib.md5(url.encode()).hexdigest()[:8])
    if url.lower().startswith("ftp://") and url.endswith("/"):
        for n in ftp_listing(url):
            if not safety.allowed_name(n):
                continue
            if n.lower() in names or n.lower().endswith(ARCHIVE_EXT):
                say(f"FTP: fetching {n}")
                try:
                    p = url_fetch(url + urllib.parse.quote(n), dl, 100 << 20)
                except Exception:
                    continue
                for lbl, q in local_candidates(p, want_names, want_sizes, work):
                    yield url + n + ("" if q == p else ":" + lbl), q
        return
    say(f"Downloading {url}")
    p = url_fetch(url, dl)
    for lbl, q in local_candidates(p, want_names, want_sizes, work):
        yield url + ("" if q == p else ":" + os.path.basename(lbl)), q


GENERIC_DIRS = {"setup", "install", "data", "disk1", "disk2", "disk3", "disc1", "disc2", "cd", "cdrom", "bin", "sys",
                "system", "drivers", "driver", "directx", "dx", "sound", "music", "video", "movies", "extras", "docs",
                "manual", "patch", "patches", "update", "redist", "support", "win", "win95", "dos", "temp", "tmp", "files"}


NOT_TITLES = re.compile(r"install|setup|uninst|directx|windows|operating system|redistributable|runtime|"
                        r"driver|codec|quicktime|acrobat|indeo|\bdemo\b", re.I)


def exe_product(data):
    """The ProductName in a Windows program's version information, or '' (installers and system parts too)."""
    key = "ProductName".encode("utf-16-le") + b"\0\0"
    i = data.rfind(key)
    if i < 0:
        return ""
    vlen = int.from_bytes(data[i - 4:i - 2], "little") if i >= 6 else 0     # the entry's wValueLength
    if not vlen:                                     # no value (or not a version entry at all)
        return ""
    j = i + len(key)
    j += -(j - (i - 6)) % 4                          # the value starts on a 32-bit boundary of its entry
    end, stop = j, min(len(data), j + 2 * vlen)      # some linkers count bytes, not characters: NUL ends it too
    while end + 1 < stop and data[end:end + 2] != b"\0\0":
        end += 2
    name = data[j:end].decode("utf-16-le", "ignore").strip()
    if re.search(r"[\x00-\x1f\x7f]", name):
        return ""
    name = re.sub(r"\s*\((R|TM|C)\)|[®™©]", "", name, flags=re.I).strip()
    if not re.search(r"[A-Za-z]{3}", name) or len(name) > 80 or NOT_TITLES.search(name):
        return ""
    return name


def title_from_filename(name):
    """'Battle_Realms_F.exe' -> 'Battle Realms': a program's long name, when it has at least two real words."""
    stem = os.path.splitext(os.path.basename(name))[0]
    if "~" in stem or NOT_TITLES.search(stem):
        return ""
    words = [w for w in re.split(r"[_\-\s.]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", stem)) if w]
    while words and (len(words[-1]) == 1 or words[-1].isdigit()):
        words.pop()
    words = [w for w in words if re.fullmatch(r"[A-Za-z][A-Za-z']+|\d+", w)]
    return " ".join(words) if sum(1 for w in words if w.isalpha()) >= 2 else ""


def folder_titles(img_path, folders, limit=24 << 20):
    """{FOLDER: product name} from the biggest program with a usable name in each top folder of the disc
    ("\\BATTLE" -> "Battle Realms"), so a disc of many games is searched by each game's real title."""
    want = {f.upper() for f in folders}
    out = {}
    try:
        with iso9660.Image(img_path) as img:
            exes = [e for e in iso9660.walk(img) if not e["dir"] and e["path"].lower().endswith(".exe")
                    and e["size"] <= limit]
            exes.sort(key=lambda e: -e["size"])
            long_names = {e["lba"]: e["path"] for e in iso9660.walk(img, names="best") if not e["dir"]}
            for e in exes:
                parts = [x for x in e["path"].split("\\") if x]
                top = parts[0].upper() if len(parts) > 1 else ""
                if top in want and top not in out:
                    name = exe_product(img.read(e["lba"], e["size"]))
                    if name:
                        out[top] = name
            for e in exes:                               # no version information: the program's long name
                parts = [x for x in e["path"].split("\\") if x]
                top = parts[0].upper() if len(parts) > 1 else ""
                if top in want and top not in out:
                    name = title_from_filename(long_names.get(e["lba"], ""))
                    if name:
                        out[top] = name
    except Exception:                                    # only a better search term: never stops a repair
        pass
    return out


def search_titles(title, damaged_paths, products=None):
    """What to search for: the disc's title (unless it is only a date/number label), then for each damaged
    file the game its top folder holds: the product name of the folder's program when known (products), else
    the folder's name ("\\WING_COM\\WC.EXE" -> "Wing Com")."""
    products = {k.upper(): v for k, v in (products or {}).items()}
    out = []
    t = (title or "").strip()
    if t and re.search(r"[A-Za-z]{3}", t):
        out.append(t)
    for p in damaged_paths:
        p = p.rsplit(">", 1)[-1]                   # a file inside a disc image: its own folders name the game
        parts = [x for x in p.replace("/", "\\").split("\\") if x]
        if len(parts) < 2 or parts[0].lower() in GENERIC_DIRS:
            continue
        name = re.sub(r"[_\-]+", " ", parts[0]).strip()
        name = products.get(parts[0].upper()) or \
            " ".join(w.capitalize() if w.isupper() or w.islower() else w for w in name.split())
        if re.search(r"[A-Za-z]{3}", name) and name.lower() not in (x.lower() for x in out):
            out.append(name)
    return out


def redump_names(res):
    """redump.org names the read matched or found by size (the data track, the closest entry, images stored on
    the disc): archive.org keeps many discs under exactly these names, so they are searched as well."""
    out = []
    names = [res.get("redump_data"), res.get("redump_game")]
    for it in res.get("nested") or []:
        r = it.get("redump") or {}
        names += [r.get("exact")] + list(r.get("candidates") or [])[:2]
    names += list(res.get("redump_candidates") or [])[:2]
    for n in names:
        if n and n not in out:
            out.append(n)
    return out[:4]


def auto_items(title, limit=8):
    """Internet Archive items worth a look for a game: its own items, then its patches/updates."""
    words = re.sub(r"[^\w\s.'-]", " ", title or "").strip()
    if not words:
        return []
    ids = []
    for q in (f"title:({words}) AND mediatype:software", f"title:({words}) AND (patch OR update OR fix)"):
        try:
            for it in ia_search(q, rows=limit):
                if it.get("id") and it["id"] not in ids:
                    ids.append(it["id"])
        except Exception:
            continue
    return ids[:limit]


STRONG_BYTES = 64 << 10      # proven bytes that make a file's match evidence on their own (or a tenth of a small file)


def _leaf(label):
    """The file name at the end of a source label or disc path (archive.org/x/Disc1/GAME.DAT, MW3.BIN:\\DATA1.CAB,
    https://host/a/GAME.DAT?dl=1, \\DIR\\GAME.DAT)."""
    return re.split(r"[\\/>:]", re.split(r"[?#]", str(label))[0].rstrip("\\/"))[-1].lower()


def _container(label):
    """Which image, archive or folder a candidate came from: files backed by "the same source proved another
    file" must come out of the same one (an archive.org item can hold several versions)."""
    label = str(label)
    if ":\\" in label:
        return label.rsplit(":\\", 1)[0]
    return re.split(r"[\\/]", label.rsplit("/", 1)[0] if "/" in label else os.path.dirname(label))[-1] if label else ""


def make_fixed(orig_dir, fixed_dir, base, bad_lbas, sources, say=lambda m: None, ia_items=(), check=None, hints=()):
    """Try every source for every damaged file; write the fixed image if anything was repaired.
    Returns a report dict (also written to FIXES.json / FIXES.md in fixed_dir). hints: the game's titles, so
    that an archive.org item holding many games' disc images gives up only this game's."""
    bins = sorted(f for f in os.listdir(orig_dir) if f.endswith(".bin"))
    iso = os.path.join(orig_dir, base + ".iso")
    src_img = os.path.join(orig_dir, bins[0]) if bins else iso
    bad = set(bad_lbas)
    dmg = damaged_files(src_img, bad)
    report = {"damaged": [{"path": d["path"], "size": d["size"], "bad_sectors": len(d["bad"])} for d in dmg],
              "repaired": [], "rejected": [], "sources": list(sources) + [f"archive.org/{i}" for i in ia_items]}
    if not dmg:
        report["message"] = "no file holds an unproven sector: nothing to repair"
        return report
    want_names = {os.path.basename(d["path"]) for d in dmg}
    want_sizes = {d["size"] for d in dmg}
    total = len(sources) + len(ia_items)
    at = [0, ""]                   # source number, and the last thing said: "Source 2 of 5 · …" drives the progress bar
    outer = say

    def say(m):                    # noqa: F811 (every message of this repair names its source number)
        at[1] = m
        outer(f"Source {at[0]} of {total} · {m}" if at[0] else m)

    def step(m):
        at[0] += 1
        say(m)

    def dl(m):                     # a download in progress: "Source 2 of 5 · archive.org: fetching X · 12 of 300 MB"
        outer((f"Source {at[0]} of {total} · " if at[0] else "") + f"{at[1]} · {m}")
    work = _work("cdas_repair_")
    fills = {}     # lba -> 2048 bytes
    _DL_SAY[0] = dl
    try:
        with iso9660.Image(src_img) as img:
            known = {d["path"]: known_bytes(img, d, bad) for d in dmg}
        todo = {d["path"]: d for d in dmg}

        def consider(label, path):
            try:
                cand = open(path, "rb").read()
            except OSError:
                return
            for p, d in list(todo.items()):
                data, kn = known[p]
                if len(cand) != d["size"]:
                    continue
                ok, nproven = proves(cand, data, kn)
                strong = nproven >= min(STRONG_BYTES, max(2048, d["size"] // 10))
                if ok and not strong and _leaf(label) != _leaf(p):
                    continue    # the disc gave (almost) none of this file's bytes: a same-size file of another name proves nothing
                vc = None
                if ok and check:
                    say(f"Virus check: {os.path.basename(p)} from {label}")
                    vc = check(path, label)
                    if not vc.get("ok"):
                        report["rejected"].append({"path": p, "source": label, "reason": "virus check: " + vc.get("verdict", "refused")})
                        say(f"Refused {label}: {vc.get('verdict')}")
                        continue
                if ok:
                    for lba in d["bad"]:
                        i = lba - d["lba"]
                        fills[lba] = cand[i * 2048:(i + 1) * 2048].ljust(2048, b"\0")
                    report["repaired"].append({"path": p, "source": label, "sha256": hashlib.sha256(cand).hexdigest(),
                                               "proven_bytes": nproven, "filled_sectors": len(d["bad"]),
                                               "proof": "bytes" if strong else "name and size",
                                               "_src": (at[0], _container(label)),
                                               **({"virus_check": vc.get("verdict")} if vc else {})})
                    say(f"Repaired {p} from {label} ({nproven:,} known bytes all match)")
                    del todo[p]
                else:
                    report["rejected"].append({"path": p, "source": label, "reason":
                                               f"same size but differs from the disc after {nproven:,} matching bytes "
                                               "(a different version: usable for the patched copy, not the fixed one)"})

        for s in sources:
            if not todo:
                break
            step(f"Looking for the damaged files in {s}")
            if "://" in s or s.strip().lower().startswith(("magnet:", "javascript:")):
                ok, why = safety.allowed_url(s)
                if not ok:
                    report["rejected"].append({"path": "*", "source": s, "reason": why})
                    continue
                try:
                    for label, path in url_candidates(s.strip(), want_names, want_sizes, work, say):
                        consider(label, path)
                        if not todo:
                            break
                except Exception as e:
                    report["rejected"].append({"path": "*", "source": s, "reason": f"download failed: {e}"})
                continue
            for label, path in local_candidates(s, want_names, want_sizes, work):
                consider(label, path)
                if not todo:
                    break
        for item in ia_items:
            if not todo:
                break
            step(f"Looking inside archive.org item {item}")
            try:
                for label, path in ia_candidates(item, want_names, want_sizes, work, say, hints=hints):
                    consider(label, path)
                    if not todo:
                        break
            except Exception as e:
                report["rejected"].append({"path": "*", "source": f"archive.org/{item}", "reason": str(e)})
        report["still_damaged"] = sorted(todo)
        # a whole-unreadable file copied by name and size is backed when the same source proved another file byte
        # for byte (the same disc image or item); otherwise it stays "unproven" and the disc is not called Repaired
        proven_src = {r["_src"] for r in report["repaired"] if r["proof"] == "bytes"}
        for r in report["repaired"]:
            if r["proof"] != "bytes" and r["_src"] in proven_src:
                r["proof"] = "name and size, same source proved " + next(
                    x["path"] for x in report["repaired"] if x["proof"] == "bytes" and x["_src"] == r["_src"])
        for r in report["repaired"]:
            r.pop("_src", None)
        report["unproven_fills"] = [r["path"] for r in report["repaired"] if r["proof"] == "name and size"]
        if not fills:
            report["message"] = "no source held a provably identical copy of a damaged file"
            return report
        # write the fixed copy: original files copied, filled sectors replaced, raw sectors rebuilt
        os.makedirs(fixed_dir, exist_ok=True)
        for f in os.listdir(orig_dir):
            if f.endswith((".bin", ".cue", ".iso")):
                shutil.copy2(os.path.join(orig_dir, f), os.path.join(fixed_dir, f))
        if bins:
            with open(os.path.join(fixed_dir, bins[0]), "r+b") as fo:
                for lba, data in fills.items():
                    fo.seek(lba * 2352)
                    fo.write(rawgen.sector_ref(lba, data))
        fiso = os.path.join(fixed_dir, base + ".iso")
        if os.path.exists(fiso):
            with open(fiso, "r+b") as fo:
                size = os.path.getsize(fiso) // 2048
                for lba, data in fills.items():
                    if lba < size:
                        fo.seek(lba * 2048)
                        fo.write(data)
        report["fixed_dir"] = fixed_dir
        report["filled_sectors"] = len(fills)
        with open(os.path.join(fixed_dir, "FIXES.json"), "w", encoding="utf-8") as f:
            json.dump(report, f, indent=1)
        with open(os.path.join(fixed_dir, "FIXES.md"), "w", encoding="utf-8") as f:
            f.write(f"# Fixed copy of {base}\n\nThe original image is in the `original` folder and was not changed.\n\n"
                    "Every repair below copies bytes from a source file that equals the disc's file in **every byte "
                    "that could be read**; only the unreadable sectors were filled in. Every source file was virus-checked first. "
                    "A file the disc gave **none** of the bytes of can't be proven that way: it is only taken from a file of the "
                    "same name and size, and the Proof column says so.\n\n| File | Source | Proof | Proven bytes | Sectors filled | Virus check |\n|---|---|---|---|---|---|\n")
            for r in report["repaired"]:
                f.write(f"| `{r['path']}` | {r['source']} | {r['proof']} | {r['proven_bytes']:,} | {r['filled_sectors']} | {r.get('virus_check', 'not checked')} |\n")
            if report["still_damaged"]:
                f.write("\n## Still damaged\n\n" + "\n".join(f"- `{p}`" for p in report["still_damaged"]) + "\n")
        return report
    finally:
        _DL_SAY[0] = None
        shutil.rmtree(work, ignore_errors=True)


RESULT_FILE = "repair_result.json"     # the last repair of a disc, kept beside its read_result.json


def save_result(orig_dir, rep, auto=False):
    """Keep what the last repair did (also when it repaired nothing) so the Library can show it."""
    rec = {"time": time.strftime("%Y-%m-%d %H:%M"), "auto": bool(auto),
           "repaired": len(rep.get("repaired", [])),
           "files": [{"path": r["path"], "source": r["source"]} for r in rep.get("repaired", [])],
           "still_damaged": list(rep.get("still_damaged", [d["path"] for d in rep.get("damaged", [])]
                                         if not rep.get("repaired") else [])),
           "unproven": len(rep.get("unproven_fills", [])),
           "rejected": len(rep.get("rejected", [])), "sources": len(rep.get("sources", [])),
           "message": rep.get("message", ""), "error": rep.get("error", "")}
    tmp = os.path.join(orig_dir, RESULT_FILE + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rec, f, indent=1)
    for i in range(10):                    # Windows refuses the swap while the Library is reading the file
        try:
            os.replace(tmp, os.path.join(orig_dir, RESULT_FILE))
            break
        except PermissionError:
            if i == 9:
                raise
            time.sleep(0.05 * (i + 1))
    return rec


def last_result(orig_dir):
    try:
        with open(os.path.join(orig_dir, RESULT_FILE), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------- build the patched copy
def make_patched(image_path, patch_source, patched_dir, base, volume_id, say=lambda m: None):
    """New ISO = disc files with the patch's files replacing same-named files (anywhere on the disc),
    new files added under PATCH\\. Returns a report."""
    work = _work("cdas_patch_")
    try:
        tree = os.path.join(work, "disc")
        say("Copying the disc's files out of the image")
        iso9660.extract(image_path, tree)
        src = patch_source.strip().strip('"')
        if os.path.isfile(src) and not src.lower().endswith((".txt", ".doc")):
            say("Unpacking the patch")
            pdir = tools.extract_archive(src, os.path.join(work, "patch"))
        else:
            pdir = src
        index = {}
        for dp, _, fs in os.walk(tree):
            for f in fs:
                index.setdefault(f.lower(), []).append(os.path.join(dp, f))
        replaced, added = [], []
        for dp, _, fs in os.walk(pdir):
            for f in fs:
                p = os.path.join(dp, f)
                hits = index.get(f.lower(), [])
                if hits:
                    for h in hits:
                        shutil.copy2(p, h)
                        replaced.append(os.path.relpath(h, tree))
                else:
                    dst = os.path.join(tree, "PATCH", os.path.relpath(p, pdir))
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    shutil.copy2(p, dst)
                    added.append(os.path.relpath(dst, tree))
        os.makedirs(patched_dir, exist_ok=True)
        out = os.path.join(patched_dir, base + ".iso")
        if os.path.exists(out):
            os.remove(out)
        say("Building the patched ISO")
        isowrite.build(tree, out, volume_id)
        rep = {"iso": out, "replaced": replaced, "added": added, "patch": src}
        with open(os.path.join(patched_dir, "PATCHED.json"), "w", encoding="utf-8") as f:
            json.dump(rep, f, indent=1)
        with open(os.path.join(patched_dir, "PATCHED.md"), "w", encoding="utf-8") as f:
            f.write(f"# Patched copy of {base}\n\nPatch: `{src}`\n\n## Replaced ({len(replaced)})\n\n"
                    + "\n".join(f"- `{x}`" for x in replaced) + f"\n\n## Added under PATCH ({len(added)})\n\n"
                    + "\n".join(f"- `{x}`" for x in added) + "\n\nPatches that are programs (for example an "
                    "UPDATE.EXE that edits an installed game) are not applied here: use Mount & Play -> "
                    "Install in DOSBox, then run the patch there.\n")
        return rep
    finally:
        shutil.rmtree(work, ignore_errors=True)

