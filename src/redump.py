"""redump.org database support for cdarchive.

- match(files): exact size+SHA-1 match of image tracks against the redump.org IBM PC datfile
- candidates(sizes): redump entries whose track layout (sizes) equals ours
- probe_shift(bins, game): find the audio sample shift that makes our audio tracks equal redump's
- update(): download the latest IBM PC datfile from redump.org
"""
import glob, hashlib, io, os, re, urllib.request, zipfile, zlib

DB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "redump")
_DB = None


def _datfile():
    dats = sorted(glob.glob(os.path.join(DB_DIR, "*.dat")))
    return dats[-1] if dats else None


def update():
    os.makedirs(DB_DIR, exist_ok=True)
    data = urllib.request.urlopen("http://redump.org/datfile/pc/", timeout=60).read()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for n in z.namelist():
            if n.endswith(".dat"):
                for old in glob.glob(os.path.join(DB_DIR, "*.dat")):
                    os.remove(old)
                z.extract(n, DB_DIR)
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
