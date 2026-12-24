"""Cover / box art for games and movies.

Kept apart from the preservation copies, so no disc folder ever changes:
    <library>\\artwork\\games\\<Package>\\cover.<jpg|png|webp>     + cover.json (where it came from)
    <library>\\artwork\\movies\\<Package>\\cover.<jpg|png|webp>    + cover.json

The picture is stored exactly as chosen (no re-encoding). Suggestions are only suggestions: nothing is
saved until the owner picks one.
  music   the Cover Art Archive's front cover for the disc's MusicBrainz release (musicbrainz.json), first
  games   Wikipedia's lead image for the best matching articles (usually the box art), via the public API, and the
          box art of the Steam and GOG store pages (their public search, no account or key)
  any     a picture link the owner pastes, a picture pasted from the clipboard, or Search the web (opens the browser)
  movies  still frames from the movie's own MP4 (home videos have no box art online)
"""
import base64
import datetime
import ipaddress
import json
import os
import re
import socket
import subprocess
import urllib.parse
import urllib.request

KINDS = ("games", "movies")
EXT = {b"\xff\xd8\xff": "jpg", b"\x89PNG\r\n\x1a\n": "png"}
MAX_BYTES = 25 * 1024 * 1024
UA = {"User-Agent": "CDArchiveStation (https://github.com/cmarvel1975/cd-archive-station)"}
WIKI_API = "https://en.wikipedia.org/w/api.php"
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def image_ext(data):
    """jpg / png / webp from the file's first bytes, or None (never trust a file name)."""
    for magic, ext in EXT.items():
        if data.startswith(magic):
            return ext
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def _dir(library, kind, pkg):
    if kind not in KINDS or not re.fullmatch(r"[\w.\-() ]{1,120}", pkg or "") or pkg.startswith("."):
        raise ValueError("bad package name")
    return os.path.join(library, "artwork", kind, pkg)


def find(library, kind, pkg):
    """Path of the current cover, or None."""
    try:
        d = _dir(library, kind, pkg)
    except ValueError:
        return None
    for ext in ("jpg", "png", "webp"):
        p = os.path.join(d, "cover." + ext)
        if os.path.isfile(p):
            return p
    return None


def info(library, kind, pkg):
    p = find(library, kind, pkg)
    if not p:
        return None
    meta = {}
    try:
        meta = json.load(open(os.path.join(os.path.dirname(p), "cover.json"), encoding="utf-8"))
    except (OSError, ValueError):
        pass
    return {"file": os.path.basename(p), "bytes": os.path.getsize(p), "mtime": int(os.path.getmtime(p)), **meta}


def save(library, kind, pkg, data, source):
    """Store the picture as cover.<ext> (replacing an older cover) and note where it came from."""
    ext = image_ext(data)
    if not ext:
        raise RuntimeError("That isn't a JPG, PNG or WebP picture.")
    if len(data) > MAX_BYTES:
        raise RuntimeError("That picture is over 25 MB.")
    d = _dir(library, kind, pkg)
    os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, "cover.tmp")
    with open(tmp, "wb") as f:
        f.write(data)
    for old in ("jpg", "png", "webp"):
        if old != ext:
            try:
                os.remove(os.path.join(d, "cover." + old))
            except OSError:
                pass
    os.replace(tmp, os.path.join(d, "cover." + ext))
    with open(os.path.join(d, "cover.json"), "w", encoding="utf-8") as f:
        json.dump({**source, "added": datetime.datetime.now().isoformat(timespec="seconds")}, f, indent=1)
    return info(library, kind, pkg)


def save_file(library, kind, pkg, path):
    if not os.path.isfile(path):
        raise RuntimeError("Can't open that file.")
    if os.path.getsize(path) > MAX_BYTES:
        raise RuntimeError("That picture is over 25 MB.")
    with open(path, "rb") as f:
        data = f.read()
    return save(library, kind, pkg, data, {"source": "file", "from": os.path.basename(path)})


def remove(library, kind, pkg):
    d = _dir(library, kind, pkg)
    gone = False
    for n in ("cover.jpg", "cover.png", "cover.webp", "cover.json"):
        try:
            os.remove(os.path.join(d, n))
            gone = True
        except OSError:
            pass
    try:
        os.rmdir(d)
    except OSError:
        pass
    return gone


# ---------------------------------------------------------------- suggestions
def _get(url, limit=MAX_BYTES, timeout=30):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise RuntimeError("picture too large")
    return data


def _data_uri(data):
    ext = image_ext(data)
    return f"data:image/{'jpeg' if ext == 'jpg' else ext};base64," + base64.b64encode(data).decode() if ext else None


def _wiki_file_ok(url):
    u = urllib.parse.urlparse(url)
    return u.scheme == "https" and u.hostname == "upload.wikimedia.org"


STEAM_HOSTS = ("shared.steamstatic.com", "shared.akamai.steamstatic.com", "cdn.cloudflare.steamstatic.com",
               "cdn.akamai.steamstatic.com")
GOG_HOSTS = ("images.gog-statics.com",)


def _store(url):
    """'steam' or 'gog' when the link is a picture on that store's own image server, else None."""
    u = urllib.parse.urlparse(url)
    if u.scheme != "https":
        return None
    return "steam" if u.hostname in STEAM_HOSTS else "gog" if u.hostname in GOG_HOSTS else None


def _key(s):
    return re.sub(r"[^a-z0-9]+", "", re.sub(r"[\u2122\u00ae]", "", str(s or "").lower()))


def suggest_steam(title, limit=4):
    """Steam store box art (the 600x900 library picture, else the header) for the store's best matches."""
    q = urllib.parse.urlencode({"term": title, "l": "english", "cc": "US"})
    try:
        items = json.loads(_get(f"https://store.steampowered.com/api/storesearch/?{q}", 2_000_000)).get("items", [])
    except Exception:                                   # noqa: BLE001  offline or Steam down: no suggestions
        return []
    want = _key(title)
    apps = [x for x in items if x.get("type") == "app" and str(x.get("id", "")).isdigit() and want in _key(x.get("name"))]
    apps.sort(key=lambda x: _key(x.get("name")) != _key(title))          # the exact name first
    out = []
    for x in apps[:limit]:
        tiny = str(x.get("tiny_image") or "").split("?")[0]
        tries = [f"https://shared.steamstatic.com/store_item_assets/steam/apps/{x['id']}/{f}"
                 for f in ("library_600x900.jpg", "header.jpg")]
        if _store(tiny) == "steam" and tiny.endswith("/capsule_231x87.jpg"):     # newer apps keep their pictures
            tries += [tiny.replace("/capsule_231x87.jpg", "/header.jpg"), tiny]  # in a folder named by a hash
        for url in tries:
            try:
                preview = _data_uri(_get(url, 3_000_000))
            except Exception:                           # noqa: BLE001  no such picture for this app
                continue
            if preview:
                out.append({"id": url, "label": f"{x.get('name', '')} (Steam)", "preview": preview,
                            "page": f"https://store.steampowered.com/app/{x['id']}/", "source": "steam"})
                break
    return out


def suggest_gog(title, limit=4):
    """GOG store box art (its upright cover) for the store's best matches."""
    q = urllib.parse.urlencode({"query": "like:" + title, "limit": 8, "productType": "in:game,pack"})
    try:
        prods = json.loads(_get(f"https://catalog.gog.com/v1/catalog?{q}", 3_000_000)).get("products", [])
    except Exception:                                   # noqa: BLE001
        return []
    want = _key(title)
    prods = [p for p in prods if want in _key(p.get("title"))]           # GOG's search also returns look-alikes
    prods.sort(key=lambda p: not _key(p.get("title")).startswith(want))
    out = []
    for p in prods[:limit]:
        url = str(p.get("coverVertical") or "")
        if _store(url) != "gog":
            continue
        try:
            preview = _data_uri(_get(url, 3_000_000))
        except Exception:                               # noqa: BLE001
            continue
        if preview:
            out.append({"id": url, "label": f"{p.get('title', '')} (GOG)", "preview": preview,
                        "page": f"https://www.gog.com/en/game/{urllib.parse.quote(str(p.get('slug') or ''))}",
                        "source": "gog"})
    return out


def web_search_url(title, kind="games"):
    """A picture search in the browser, for when no suggestion fits: the owner copies a picture there and pastes
    it (or its link) back in the app."""
    words = f"{search_title(title)} {'box art' if kind == 'games' else 'movie poster'}"
    return "https://www.bing.com/images/search?" + urllib.parse.urlencode({"q": words})


def _public_host(host):
    """Only pictures on the internet: never this PC or the home network (a link must not reach the router)."""
    if not host or host.lower() in ("localhost",) or host.lower().endswith((".local", ".lan", ".home", ".internal")):
        return False
    try:
        addrs = {ipaddress.ip_address(host)}
    except ValueError:
        try:
            addrs = {ipaddress.ip_address(a[4][0].split("%")[0]) for a in socket.getaddrinfo(host, 443)}
        except (OSError, ValueError):
            return False
    return all(a.is_global for a in addrs)


class _PublicRedirect(urllib.request.HTTPRedirectHandler):
    """A pasted link may redirect, but only to another https picture on the internet (a site must not be able
    to bounce the request to the router or this PC)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        u = urllib.parse.urlparse(newurl)
        if u.scheme != "https" or not _public_host(u.hostname):
            raise RuntimeError("That link sends the download somewhere that isn't a picture on the internet.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _get_public(url, limit=MAX_BYTES, timeout=30):
    opener = urllib.request.build_opener(_PublicRedirect)
    with opener.open(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise RuntimeError("picture too large")
    return data


def choose_link(library, kind, pkg, url):
    """Save a picture from a link the owner pasted (https, on the internet, a JPG, PNG or WebP picture)."""
    url = str(url or "").strip()
    u = urllib.parse.urlparse(url)
    if u.scheme != "https" or not _public_host(u.hostname):
        raise RuntimeError("Paste an https:// link to a picture on the internet.")
    try:
        data = _get_public(url)
    except RuntimeError:
        raise
    except Exception as e:                              # noqa: BLE001  shown to the owner
        raise RuntimeError(f"Could not download that picture: {e}") from None
    return save(library, kind, pkg, data, {"source": "link", "url": url[:500]})


def save_pasted(library, kind, pkg, data_uri):
    """Save a picture pasted from the clipboard (sent by the page as a data: link)."""
    m = re.fullmatch(r"data:image/(?:jpeg|png|webp);base64,([A-Za-z0-9+/=\s]+)", str(data_uri or ""))
    if not m:
        raise RuntimeError("That isn't a JPG, PNG or WebP picture.")
    try:
        data = base64.b64decode(m.group(1), validate=False)
    except ValueError:
        raise RuntimeError("That isn't a JPG, PNG or WebP picture.") from None
    return save(library, kind, pkg, data, {"source": "pasted"})


_TAGS = re.compile(r"\s*(\([^)]*\)|\[[^\]]*\])")
_DISC = re.compile(r"(?i)\s*\b(disc|disk|cd|dvd)\s*0*\d+\b.*$")


def search_title(title):
    """The title to search for: without the tags a file name or disc label adds, such as (ISO), (USA), [!] or
    Disc 1. ("Dungeon Keeper (ISO)" found no Wikipedia article; "Dungeon Keeper" finds its box art.)"""
    t = re.sub(r"[_\s]+", " ", str(title or "")).strip()
    clean = _DISC.sub("", _TAGS.sub("", t)).strip(" -:")
    return clean or t


def suggest_online(title, kind="games", limit=6):
    """Wikipedia articles matching the title, with their lead image (box art for most games, the
    poster or DVD cover for most films)."""
    title = search_title(title)[:100]
    if not title:
        return []
    out, seen = [], set()
    for query in (f"{title} {'video game' if kind == 'games' else 'film'}", title):
        q = urllib.parse.urlencode({"action": "query", "format": "json", "generator": "search", "gsrsearch": query,
                                    "gsrlimit": limit, "gsrnamespace": 0, "prop": "pageimages",
                                    "piprop": "thumbnail|original|name", "pithumbsize": 320, "pilicense": "any"})
        try:
            pages = json.loads(_get(f"{WIKI_API}?{q}", 2_000_000)).get("query", {}).get("pages", {})
        except Exception:                               # noqa: BLE001  offline or Wikipedia down: no suggestions
            continue
        for pg in sorted(pages.values(), key=lambda p: p.get("index", 99)):
            orig = (pg.get("original") or {}).get("source", "")
            thumb = (pg.get("thumbnail") or {}).get("source", "")
            if not orig or orig in seen or not _wiki_file_ok(orig) or not _wiki_file_ok(thumb):
                continue
            if orig.lower().endswith((".svg", ".gif", ".tif", ".tiff")):
                continue                                  # logos and diagrams, not box art
            try:
                preview = _data_uri(_get(thumb, 2_000_000))
            except Exception:                           # noqa: BLE001
                continue
            if not preview:
                continue
            seen.add(orig)
            out.append({"id": orig, "label": pg.get("title", ""), "preview": preview,
                        "page": "https://en.wikipedia.org/wiki/" + urllib.parse.quote(pg.get("title", "").replace(" ", "_")),
                        "size": [pg["original"].get("width"), pg["original"].get("height")]})
        if len(out) >= 4:
            break
    out = out[:limit]
    if kind == "games":
        out += suggest_steam(title) + suggest_gog(title)
    want = _key(title)
    out.sort(key=lambda x: _key(re.sub(r" \((Steam|GOG)\)$", "", x["label"])) != want)   # exact names first
    return out


def _caa_ok(url):
    u = urllib.parse.urlparse(url)
    return u.scheme == "https" and u.hostname == "coverartarchive.org" and u.path.startswith("/release/")


def suggest_caa(releases, limit=4):
    """Front covers from the Cover Art Archive for MusicBrainz releases [{mbid, title, artist}] (music CDs)."""
    out = []
    for rel in releases[:limit]:
        mbid = str(rel.get("mbid") or "")
        if not re.fullmatch(r"[0-9a-f-]{36}", mbid):
            continue
        try:
            preview = _data_uri(_get(f"https://coverartarchive.org/release/{mbid}/front-250", 2_000_000))
        except Exception:                               # noqa: BLE001  no cover for this release, or offline
            continue
        if preview:
            out.append({"id": f"https://coverartarchive.org/release/{mbid}/front-500",
                        "label": f"{rel.get('artist', '')} - {rel.get('title', '')}".strip(" -"), "preview": preview,
                        "page": f"https://musicbrainz.org/release/{mbid}", "source": "coverartarchive"})
    return out


def suggest_game(title, limit=6):
    return suggest_online(title, "games", limit)


def choose_online(library, kind, pkg, url, page=""):
    """Save the owner's pick. Only Wikimedia's file server and the Cover Art Archive are accepted, whatever the
    page sends."""
    if _caa_ok(url):
        return save(library, kind, pkg, _get(url), {"source": "coverartarchive", "url": url, "page": page})
    store = _store(url)
    if store:
        return save(library, kind, pkg, _get(url), {"source": store, "url": url.split("?")[0], "page": page})
    if not _wiki_file_ok(url):
        raise RuntimeError("Only Wikipedia, Steam, GOG and Cover Art Archive suggestions can be picked here.")
    return save(library, kind, pkg, _get(url), {"source": "wikipedia", "url": url.split("?")[0], "page": page})


def choose_game(library, pkg, url, page=""):
    return choose_online(library, "games", pkg, url, page)


def _frame(ff, video, seconds, width=None):
    cmd = [ff, "-hide_banner", "-nostdin", "-loglevel", "error", "-ss", f"{max(0.0, float(seconds)):.2f}", "-i", video,
           "-frames:v", "1"] + (["-vf", f"scale={width}:-2"] if width else []) + ["-q:v", "2", "-f", "image2pipe", "-c:v", "mjpeg", "-"]
    r = subprocess.run(cmd, capture_output=True, timeout=120, creationflags=NO_WINDOW)
    if r.returncode or not r.stdout.startswith(b"\xff\xd8"):
        raise RuntimeError("FFmpeg could not take a picture from the movie.")
    return r.stdout


def suggest_movie(ff, video, seconds):
    """Five frames spread over the movie (skipping the very start, which is often black)."""
    if not seconds:
        seconds = 60
    out = []
    for f in (0.08, 0.25, 0.42, 0.6, 0.78):
        t = round(seconds * f, 2)
        try:
            out.append({"id": str(t), "label": f"{int(t // 60)}:{int(t % 60):02d}", "preview": _data_uri(_frame(ff, video, t, 320))})
        except Exception:                               # noqa: BLE001
            continue
    return out


def choose_movie(library, pkg, ff, video, t):
    return save(library, "movies", pkg, _frame(ff, video, float(t)),
                {"source": "frame", "from": os.path.basename(video), "seconds": float(t)})
