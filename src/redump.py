"""redump.org database support for cdarchive.

- match(files): exact size+SHA-1 match of image tracks against the redump.org IBM PC datfile
- candidates(sizes): redump entries whose track layout (sizes) equals ours
- probe_shift(bins, game): find the audio sample shift that makes our audio tracks equal redump's
- update(): download the latest IBM PC datfile (redump.info, where redump moved in June 2026;
  redump.org's copy stopped at 2026-06-15 and is only a fallback)
"""
import glob, hashlib, io, os, re, time, urllib.request, zipfile, zlib

import sys  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hostos  # noqa: E402

DB_DIR = os.path.join(hostos.STATE, "redump")        # the program folder on Windows; per-user on Linux
_DB = None


def _datfile():
    dats = sorted(glob.glob(os.path.join(DB_DIR, "*.dat")))
    return dats[-1] if dats else None


SOURCES = ("https://redump.info/datfile/PC", "http://redump.org/datfile/pc/")
MAX_AGE_DAYS = 7


def age_days():
    """Days since the local datfile was downloaded (None if there is none)."""
    dat = _datfile()
    return (time.time() - os.path.getmtime(dat)) / 86400 if dat else None


def needs_update():
    a = age_days()
    return a is None or a > MAX_AGE_DAYS


def _fetch():
    err = None
    for url in SOURCES:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "CDArchiveStation (disc archiving app)"})
            data = urllib.request.urlopen(req, timeout=90).read()
            if data[:2] == b"PK":
                return data
            err = RuntimeError(f"{url} did not return a zip file")
        except Exception as e:      # noqa: BLE001  try the next source
            err = e
    raise err


def update():
    global _DB
    os.makedirs(DB_DIR, exist_ok=True)
    data = _fetch()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for n in z.namelist():
            if n.endswith(".dat"):
                for old in glob.glob(os.path.join(DB_DIR, "*.dat")):
                    os.remove(old)
                z.extract(n, DB_DIR)
                os.utime(os.path.join(DB_DIR, n))      # age counts from the download, not the zip's date
                _DB = None
                return n


def load():
    """games: name -> list of (file, size, crc, sha1); idx: (size, sha1) -> [(game, file)]"""
    global _DB
    if _DB is not None:
        return _DB
    games, idx = {}, {}
    dat = _datfile()
    if dat:
        game = None
        rx_game = re.compile(r'<game name="([^"]+)"')
        rx_rom = re.compile(r'<rom name="([^"]+)" size="(\d+)" crc="([0-9a-f]*)" md5="[^"]*" sha1="([0-9a-f]+)"')
        with open(dat, encoding="utf-8", errors="replace") as f:
            for line in f:
                m = rx_game.search(line)
                if m:
                    game = m.group(1)
                    games[game] = []
                    continue
                m = rx_rom.search(line)
                if m and game and not m.group(1).lower().endswith(".cue"):
                    rec = (m.group(1), int(m.group(2)), int(m.group(3) or "0", 16), m.group(4))
                    if rec not in games[game]:
                        games[game].append(rec)
                        idx.setdefault((rec[1], rec[3]), []).append((game, rec[0]))
    _DB = (games, idx, os.path.basename(dat) if dat else None)
    return _DB


def sha1(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(8 << 20), b""):
            h.update(b)
    return h.hexdigest()


def match(files):
    games, idx, dat = load()
    res = []
    for p in files:
        key = (os.path.getsize(p), sha1(p))
        hit = idx.get(key, [])
        res.append({"file": os.path.basename(p), "sha1": key[1], "games": sorted({g for g, _ in hit})})
    common = set(res[0]["games"]) if res else set()
    for r in res[1:]:
        common &= set(r["games"])
    full = None
    for g in sorted(common):
        if len(games.get(g, [])) == len(res):
            full = g
            break
    return {"datfile": dat, "files": res, "redump_game": full,
            "matched": sum(1 for r in res if r["games"]), "total": len(res)}


def candidates(sizes):
    games, _, _ = load()
    return [g for g, roms in games.items() if [r[1] for r in roms] == list(sizes)]


def probe_shift(bins, game, max_shift=6000):
    """bins: our track files in order (track 1 first). Returns sample shift or None."""
    games, _, _ = load()
    roms = games[game]
    audio = [i for i, r in enumerate(roms) if i > 0]  # assume track 1 data, rest audio
    if not audio:
        return None
    blobs = [open(bins[i], "rb").read() for i in audio]
    starts, pos = [], 0
    for b in blobs:
        starts.append(pos)
        pos += len(b)
    pad = 4 * max_shift
    stream = memoryview(b"\0" * pad + b"".join(blobs) + b"\0" * pad)
    # probe with the smallest interior audio track (fast), confirm on all
    order = sorted(range(len(audio)), key=lambda k: roms[audio[k]][1])
    k = next((k for k in order if 0 < k < len(audio) - 1), order[0])
    size, crc = roms[audio[k]][1], roms[audio[k]][2]
    for s in sorted(range(-max_shift, max_shift + 1), key=abs):
        o = pad + starts[k] + 4 * s
        if zlib.crc32(stream[o:o + size]) == crc:
            if all(zlib.crc32(stream[pad + starts[j] + 4 * s: pad + starts[j] + 4 * s + roms[audio[j]][1]]) == roms[audio[j]][2]
                   for j in range(len(audio))):
                return s
    return None


if __name__ == "__main__":
    import json, sys
    if sys.argv[1:] == ["update"]:
        print(update())
    else:
        files = sorted(glob.glob(os.path.join(sys.argv[1], "*.bin")))
        print(json.dumps(match(files), indent=1))


def by_layout(first_size, tracks):
    """Games whose first track has exactly this size (bytes, 2352 per sector) and the same number of tracks."""
    games, _, _ = load()
    return sorted(g for g, roms in games.items() if roms and roms[0][1] == first_size and len(roms) == tracks)


def clean_title(name):
    """'Mafia (USA) (Disc 1)' -> 'Mafia': redump's name without region, disc and edition notes."""
    return re.sub(r"\s*\(.*$", "", name).strip() or name
