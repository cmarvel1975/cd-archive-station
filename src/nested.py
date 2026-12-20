"""Disc images stored on a disc: a burned CD that holds one file, GAME.ISO, instead of the game's files.

The outer copy is only half the story there. This looks inside every .iso file on the disc and says
* which of the image's own files a damaged sector belongs to (OBJECT_1.DSR, not just "GAME.ISO")
* whether the image is a known disc: the redump.org entry with a single data track of the same size,
  checked by rebuilding the raw Mode 1 sectors from the image (sync, header, EDC, ECC) and comparing
  the SHA-1 with the entry's, so a burned copy can be proven to be an exact copy of the original disc.
"""
import hashlib

import iso9660

BATCH = 1024   # sectors rebuilt at a time


def _images(entries):
    return [e for e in entries if not e["dir"] and e["path"].lower().endswith(".iso")
            and e["size"] and e["size"] % 2048 == 0]


def raw_sha1(sub, count, progress=None):
    """SHA-1 of the raw 2352-byte Mode 1 track rebuilt from count 2048-byte sectors of sub."""
    import rawgen
    h = hashlib.sha1()
    for first in range(0, count, BATCH):
        n = min(BATCH, count - first)
        h.update(rawgen.sectors(first, sub.read(first, n * 2048)))
        if progress and (first // BATCH) % 25 == 0:
            progress(first, count)
    return h.hexdigest()


def check(img_path, bad_lbas=(), find_games=None, progress=None):
    """[{path, sectors, volume, damaged_files, unreadable, redump}] for every disc image on the disc.
    find_games(sizes) -> [(name, roms)]: redump.org entries with that track layout."""
    out = []
    bad = sorted(set(bad_lbas))
    with iso9660.Image(img_path) as img:
        for e in _images(iso9660.walk(img)):
            count = e["size"] // 2048
            sub = iso9660.SubImage(img, e["lba"], count)
            v = iso9660.pvd(sub)
            if not v:
                continue
            inside = [b - e["lba"] for b in bad if e["lba"] <= b < e["lba"] + count]
            item = {"path": e["path"], "sectors": count, "volume": v["volume_id"], "unreadable": len(inside),
                    "damaged_files": [], "redump": None}
            if inside:
                own = iso9660.owners(iso9660.walk(sub), inside)
                files = {}
                for lba, p in own.items():
                    files.setdefault(p, []).append(lba)
                item["damaged_files"] = sorted(({"path": p, "sectors": len(ls)} for p, ls in files.items()),
                                               key=lambda x: x["path"])
                item["outside_files"] = len([x for x in inside if x not in own])
            cands = [(n, roms) for n, roms in (find_games([count * 2352]) if find_games else []) if len(roms) == 1]
            if cands:
                if inside:
                    item["redump"] = {"candidates": [n for n, _ in cands], "exact": None,
                                      "why": f"{len(inside)} unreadable sector(s) inside the image: no match possible yet"}
                else:
                    sha = raw_sha1(sub, count, (lambda d, c, p=e["path"]: progress(f"Checking {p} against redump.org "
                                                                                    f"{100 * d // c}%")) if progress else None)
                    hit = next((n for n, roms in cands if roms[0][3] == sha), None)
                    item["redump"] = {"candidates": [n for n, _ in cands], "exact": hit, "sha1": sha}
            out.append(item)
    return out


def notes(items):
    """Plain sentences for the read report and the library row."""
    out = []
    for it in items:
        name = it["path"].lstrip("\\")
        r = it.get("redump") or {}
        c = r.get("candidates") or []
        size_of = (f"'{c[0]}'" + (f" and {len(c) - 1} other redump.org entr{'y' if len(c) == 2 else 'ies'}" if len(c) > 1 else " (redump.org)")) if c else ""
        if r.get("exact"):
            out.append(f"{name} on this disc is an exact copy of '{r['exact']}' (redump.org, rebuilt raw track SHA-1)")
        elif r.get("candidates") and r.get("exact") is None and r.get("why"):
            out.append(f"{name} has the size of {size_of}; {r['why']}")
        elif r.get("candidates"):
            out.append(f"{name} has the size of {size_of} but is not an exact copy of " + ("it" if len(c) == 1 else "any of them"))
        else:
            out.append(f"{name} on this disc is a disc image (volume {it['volume'] or 'without a name'}); "
                       "no redump.org entry has its size")
        if it["damaged_files"]:
            fl = ", ".join(f["path"] for f in it["damaged_files"][:6]) + (" ..." if len(it["damaged_files"]) > 6 else "")
            out.append(f"the unreadable sector(s) inside {name} hit: {fl}")
        elif it["unreadable"]:
            out.append(f"the unreadable sector(s) inside {name} belong to none of its files")
    return out
