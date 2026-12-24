"""Patches for the games in the library.

Each game has a Patches section. When a game is added its official patches are looked up:
* PCGamingWiki: the game page's "Patches" section (version, which release, links). Many of its links are
  download pages that need a click on their own terms (Patches-Scrolls, the PCGamingWiki file store): those are
  shown as links to open, and the owner adds the file they download with "Add a patch file".
* soggi.org's game patch archive: direct downloads of official patches (English or international builds).
* the Internet Archive: items named as patches or updates of the game (shown as links).
The newest direct download is fetched, virus-checked (VirusTotal by fingerprint, CIRCL, Defender/ClamAV) and kept
in <library>/patches/<game>/files with patches.json; a refused file is deleted. A patch is installed by running it:
on Windows directly, on Linux in the game's own Wine prefix (play/<game>/wine). The disc images are never changed
("Make a patched copy" builds a separate patched image). Torrents and magnet links are never used.
"""
import datetime
import hashlib
import json
import os
import re
import hostos
import shutil
import subprocess
import urllib.parse
import urllib.request

import repair
import safety
import tools
import winerun

UA = {"User-Agent": "CDArchiveStation/0.15 (patch lookup)"}
PCGW_API = "https://www.pcgamingwiki.com/w/api.php"
SOGGI = "https://www.soggi.org/misc/game-patches.htm"
ARCHIVES = (".exe", ".zip", ".7z", ".rar", ".msi", ".lzh", ".cab")
MAX_PATCH = 400 << 20          # biggest patch fetched on its own
AUTO_FETCH = 2                 # newest direct downloads fetched per lookup
LOOKUP_DAYS = 30               # look again after this long (new patches, fixed links)
GATED = ("patches-scrolls.de", "community.pcgamingwiki.com")     # download pages with their own terms/confirm step
LANGS = {"DE", "ES", "FR", "IT", "PL", "RU", "CZ", "HU", "JP", "NL", "SE", "PT", "BR", "KO", "CN", "TW"}
VERSION = re.compile(r"(?<![\w.])v?(\d+(?:\.\d+)+[a-z]?)(?![\w.])", re.I)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _get(url, limit=4 << 20, timeout=30):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read(limit).decode("utf-8", "replace")


def _version(*texts):
    for t in texts:
        m = VERSION.search(t or "")
        if m:
            return m.group(1)
    return ""


def _vkey(v):
    return [int(x) if x.isdigit() else x for x in re.findall(r"\d+|[a-z]+", (v or "").lower())]


# ---------------------------------------------------------------- PCGamingWiki
def _plain(line):
    """Wikitext line -> plain sentence: templates dropped, [url text] -> text, [[a|b]] -> b."""
    t = re.sub(r"\{\{[^{}]*\}\}", "", line)
    t = re.sub(r"\[https?://\S+\s+([^\]]+)\]", r"\1", t)
    t = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]+)\]\]", r"\1", t)
    t = re.sub(r"'{2,}", "", t)
    return re.sub(r"\s+", " ", t).strip(" *:")


def parse_pcgw(wikitext, title):
    """The links in the page's ===Patches=== section: [{name, version, url, kind, source, system, note}]."""
    m = re.search(r"===\s*Patches\s*===(.*?)(?=\n==|\Z)", wikitext or "", re.S)
    if not m:
        return []
    out = []
    for line in m.group(1).splitlines():
        note = _plain(line)
        links = re.findall(r"\[(https?://[^\s\]]+)\s+([^\]]+)\]", line)
        for url, text in links:
            host = urllib.parse.urlparse(url).netloc.lower()
            if "soggi.org" in host:                  # soggi's archive is read directly (its files, not its page)
                continue
            if not safety.allowed_url(url)[0]:
                continue
            if not re.search(r"patch|update|fix|hotfix|\d+\.\d+", text + " " + url, re.I) and \
                    not re.search(r"patch|update|hotfix", line, re.I):
                continue                             # a link about something else (a remaster, a forum post)
            # a version in the link's own words; else the sentence's, unless another link names its own
            version = _version(text) or ("" if any(_version(t) for _, t in links) else _version(line))
            name = _plain(text)
            if len(_norm(name)) < 5 or re.fullmatch(r"(here|link|download|this|website|www\.\S+|patches-scrolls(\.de)?|\S+\.(com|de|org|net))",
                                                    name, re.I):
                name = f"{title} patch {version}".strip() if version else f"{title} patch ({host})"
            path = urllib.parse.urlparse(url).path.lower()
            direct = path.endswith(ARCHIVES) and not any(g in host for g in GATED)
            system = "linux" if re.search(r"\blinux\b", line, re.I) else "mac" if re.search(r"\bmac", line, re.I) else "windows"
            out.append({"name": name, "version": version, "url": url,
                        "kind": "direct" if direct else "page", "source": "PCGamingWiki", "system": system,
                        "note": note[:300]})
    return out


def pcgw_page(title, get=_get):
    """The PCGamingWiki page name for a title (its search's exact match, else a close first hit), or None."""
    q = urllib.parse.urlencode({"action": "opensearch", "search": title, "limit": 5, "format": "json"})
    try:
        hits = json.loads(get(f"{PCGW_API}?{q}"))[1]
    except Exception:
        return None
    for h in hits:
        if _norm(h) == _norm(title):
            return h
    return hits[0] if hits and _norm(hits[0]).startswith(_norm(title)) and len(_norm(title)) >= 4 else None


def pcgw(title, get=_get):
    page = pcgw_page(title, get)
    if not page:
        return []
    q = urllib.parse.urlencode({"action": "parse", "page": page, "prop": "wikitext", "format": "json", "redirects": 1})
    try:
        text = json.loads(get(f"{PCGW_API}?{q}"))["parse"]["wikitext"]["*"]
    except Exception:
        return []
    found = parse_pcgw(text, title)
    for f in found:
        f["page"] = "https://www.pcgamingwiki.com/wiki/" + urllib.parse.quote(page.replace(" ", "_"))
    return found


# ---------------------------------------------------------------- soggi.org
def parse_soggi(html, title):
    """Direct patch downloads for this game (English or no language), newest first per game."""
    want = _norm(title)
    out = []
    for href in re.findall(r'href="([^"]+\.(?:7z|zip|exe|rar))"', html or "", re.I):
        name = urllib.parse.unquote(os.path.basename(href))
        stem = os.path.splitext(name)[0]
        parts = stem.split("_")
        if _norm(parts[0]) != want:
            continue
        langs = {p.upper() for p in parts[1:]} & (LANGS | {"EN"})
        if langs and "EN" not in langs:
            continue
        url = urllib.parse.urljoin(SOGGI, href)
        out.append({"name": stem.replace("_", " ").replace("-", " "), "version": _version(" ".join(parts[1:])),
                    "url": url, "kind": "direct", "source": "soggi.org", "system": "windows",
                    "note": "Official patch archived by soggi.org"})
    out.sort(key=lambda f: _vkey(f["version"]), reverse=True)
    best = next((f["version"] for f in out if f["version"]), None)
    for f in out:
        f["newest"] = bool(best) and f["version"] == best
    return out


def soggi(title, get=_get):
    try:
        return parse_soggi(get(SOGGI, limit=8 << 20), title)
    except Exception:
        return []


# ---------------------------------------------------------------- Internet Archive
def ia(title):
    words = re.sub(r"[^\w\s.'-]", " ", title or "").strip()
    if not words:
        return []
    try:
        items = repair.ia_search(f"title:({words}) AND (patch OR update) AND mediatype:software", rows=8)
    except Exception:
        return []
    out = []
    for it in items:
        t = str(it.get("title") or "")
        nt, want = _norm(t), _norm(title)
        at = nt.find(want)
        after = nt[at + len(want):at + len(want) + 1] if at >= 0 else ""
        if at >= 0 and not (after.isdigit() and not re.search(re.escape(title) + r"\s*v?\d+\.", t, re.I)) \
                and re.search(r"patch|update", t, re.I):
            out.append({"name": t[:120], "version": _version(t), "url": "https://archive.org/details/" + it["id"],
                        "kind": "page", "source": "Internet Archive", "system": "windows",
                        "note": "An Internet Archive item; check it is the official patch before using it."})
    return out[:4]


def find(title):
    """Every patch found for a game, best sources first."""
    found, seen = [], set()
    for f in soggi(title) + pcgw(title) + ia(title):
        if f["url"] not in seen:
            seen.add(f["url"])
            found.append(f)
    return found


# ---------------------------------------------------------------- the library's patch store
def game_dir(root, pkg):
    return os.path.join(root, "patches", pkg)


def state(root, pkg):
    try:
        return json.load(open(os.path.join(game_dir(root, pkg), "patches.json"), encoding="utf-8"))
    except (OSError, ValueError):
        return {"found": [], "files": [], "looked_up": None}


def _save(root, pkg, st):
    d = game_dir(root, pkg)
    os.makedirs(os.path.join(d, "files"), exist_ok=True)
    base = {"found": [], "files": [], "looked_up": None}
    base.update(st)
    tmp = os.path.join(d, "patches.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(base, f, indent=1)
    os.replace(tmp, os.path.join(d, "patches.json"))
    return base


def due(root, pkg, days=LOOKUP_DAYS):
    t = state(root, pkg).get("looked_up")
    if not t:
        return True
    try:
        return datetime.datetime.now() - datetime.datetime.fromisoformat(t) > datetime.timedelta(days=days)
    except ValueError:
        return True


def _store(root, pkg, st, path, check, **info):
    """Virus-check a file and keep it in the game's patch folder; (entry, refusal)."""
    label = info.get("source") or os.path.basename(path)
    vc = check(path, label) if check else {"ok": False, "verdict": "no virus check possible"}
    if not vc.get("ok"):
        return None, vc.get("verdict", "refused by the virus check")
    sha = vc.get("sha256") or safety.sha256_file(path)
    for f in st["files"]:
        if f.get("sha256") == sha:
            return f, None
    files = os.path.join(game_dir(root, pkg), "files")
    os.makedirs(files, exist_ok=True)
    name = re.sub(r"[^\w.\- ()]+", "_", os.path.basename(path))[-120:]
    dest = os.path.join(files, name)
    if os.path.exists(dest) and os.path.abspath(dest) != os.path.abspath(path):
        dest = os.path.join(files, sha[:8] + "_" + name)
    if os.path.abspath(dest) != os.path.abspath(path):
        shutil.copy2(path, dest)
    entry = {"id": sha[:12], "file": os.path.basename(dest), "size": os.path.getsize(dest), "sha256": sha,
             "virus_check": vc.get("verdict", "clean"), "added": _now(), "installed": [], **info}
    st["files"].append(entry)
    return entry, None


def lookup(root, pkg, title, check=None, say=lambda m: None, fetch_max=AUTO_FETCH):
    """Look the game's patches up, fetch the newest direct downloads and keep the clean ones."""
    st = state(root, pkg)
    say(f"Looking up patches for {title}")
    found = find(title)
    say(f"{len(found)} patch link(s) found")
    work = repair._work("cdas_patch_")
    try:
        picks = [f for f in found if f["kind"] == "direct" and f.get("newest", True) and f.get("system") != "mac"]
        have = {f.get("url") for f in st["files"]}
        for f in picks[:fetch_max]:
            if f["url"] in have:
                continue
            say(f"Downloading {f['name']}")
            try:
                path = repair.url_fetch(f["url"], work, max_bytes=MAX_PATCH)
            except Exception as e:                   # noqa: BLE001  kept as the link's note
                f["refused"] = f"download failed: {e}"
                continue
            say(f"Virus check: {os.path.basename(path)}")
            entry, why = _store(root, pkg, st, path, check, source=f["source"], url=f["url"], name=f["name"],
                                version=f.get("version", ""), system=f.get("system", "windows"))
            if why:
                f["refused"] = why
                say(f"Refused {f['name']}: {why}")
    finally:
        hostos.rmtree(work, ignore_errors=True)
    st.update(found=found, looked_up=_now(), title=title)
    return _save(root, pkg, st)


def fetch(root, pkg, url, check=None):
    """Download one direct link the lookup found (the owner pressed Download), virus-check it and keep it."""
    st = state(root, pkg)
    f = next((x for x in st["found"] if x.get("url") == url), None)
    if not f or f.get("kind") != "direct":
        raise RuntimeError("Only a direct download that the lookup found can be fetched here; open the page instead.")
    work = repair._work("cdas_patch_")
    try:
        try:
            path = repair.url_fetch(url, work, max_bytes=MAX_PATCH)
        except Exception as e:                       # noqa: BLE001  shown on the link
            f["refused"] = f"download failed: {e}"
            _save(root, pkg, st)
            raise RuntimeError(f["refused"])
        entry, why = _store(root, pkg, st, path, check, source=f["source"], url=url, name=f["name"],
                            version=f.get("version", ""), system=f.get("system", "windows"))
    finally:
        hostos.rmtree(work, ignore_errors=True)
    if why:
        f["refused"] = why
        _save(root, pkg, st)
        raise RuntimeError("Refused by the virus check: " + why)
    f.pop("refused", None)
    return _save(root, pkg, st)


def add_file(root, pkg, path, check=None, name=""):
    """A patch file the owner downloaded (from a page that needs its own click): checked and copied in."""
    path = path.strip().strip('"')
    if not os.path.isfile(path):
        raise RuntimeError("That file does not exist.")
    if not safety.allowed_name(path):
        raise RuntimeError("Torrent files are not used.")
    st = state(root, pkg)
    entry, why = _store(root, pkg, st, path, check, source="added by hand", name=name or os.path.basename(path),
                        version=_version(os.path.basename(path)), system="windows")
    if why:
        raise RuntimeError("Refused by the virus check: " + why)
    return _save(root, pkg, st)


def remove_file(root, pkg, fid):
    st = state(root, pkg)
    for f in list(st["files"]):
        if f["id"] == fid:
            try:
                os.remove(os.path.join(game_dir(root, pkg), "files", f["file"]))
            except OSError:
                pass
            hostos.rmtree(os.path.join(game_dir(root, pkg), "files", f["id"] + "_x"), ignore_errors=True)
            st["files"].remove(f)
    return _save(root, pkg, st)


def _program(root, pkg, f):
    """The program to run for a stored patch: the file itself, or the setup program inside its archive."""
    p = os.path.join(game_dir(root, pkg), "files", f["file"])
    if p.lower().endswith((".exe", ".msi")):
        return p, None
    out = os.path.join(game_dir(root, pkg), "files", f["id"] + "_x")
    if not os.path.isdir(out):
        tools.extract_archive(p, out)
    exes = [os.path.join(d, n) for d, _, ns in os.walk(out) for n in ns if n.lower().endswith((".exe", ".msi"))]
    rank = lambda x: (not re.search(r"patch|update|setup|install", os.path.basename(x), re.I), len(x))   # noqa: E731
    exes.sort(key=rank)
    return (exes[0] if exes else None), out


def install(root, pkg, fid, system=None, popen=subprocess.Popen):
    """Start the patch's installer for the owner to click through. Returns what was started."""
    system = system or ("linux" if winerun.os.name != "nt" else "windows")
    st = state(root, pkg)
    f = next((x for x in st["files"] if x["id"] == fid), None)
    if not f:
        raise RuntimeError("That patch is not in the library any more.")
    prog, folder = _program(root, pkg, f)
    if not prog:
        raise RuntimeError("This patch has no setup program: its files are in " + folder +
                           ". Copy them over the installed game, or use Make a patched copy.")
    if system == "linux":
        pfx = os.path.join(root, "play", pkg, "wine")
        wine = winerun.find_wine()
        if not os.path.isdir(pfx):
            raise RuntimeError("Install the game first (Play → Install with Wine), then install the patch.")
        if not wine:
            raise RuntimeError("Wine is not installed: add it on the Play page first.")
        cmd = [wine, "msiexec", "/i", prog] if prog.lower().endswith(".msi") else [wine, prog]
        popen(cmd, env=winerun.wine_env(pfx), cwd=os.path.dirname(prog), stdin=subprocess.DEVNULL,
              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        how = f"started {os.path.basename(prog)} in the game's Wine prefix"
    else:
        cmd = ["msiexec", "/i", prog] if prog.lower().endswith(".msi") else [prog]
        popen(cmd, cwd=os.path.dirname(prog))
        how = f"started {os.path.basename(prog)}: point it at the installed game when it asks"
    f.setdefault("installed", []).append({"when": _now(), "system": system, "program": os.path.basename(prog)})
    _save(root, pkg, st)
    return how
