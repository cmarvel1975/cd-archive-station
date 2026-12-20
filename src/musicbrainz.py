"""Music CD identity: MusicBrainz disc ID, album / artist / track names, and the Cover Art Archive front cover.

MusicBrainz (https://musicbrainz.org, core data CC0) identifies a pressing by its *disc ID*: a SHA-1 of the table
of contents (first and last music track, lead-out, every track's start), written in a URL-safe Base64. The ID is
computed here from the TOC as MusicBrainz documents it (https://musicbrainz.org/doc/Disc_ID_Calculation); no
library is needed. One lookup gives the releases that carry that disc, with track titles; the Cover Art Archive
(https://coverartarchive.org) has the front cover for most of them.

Rules MusicBrainz asks clients to follow: at most one request per second, a User-Agent naming the program (a
generic one here; no personal details are sent), JSON with fmt=json.
"""
import base64
import hashlib
import json
import time
import urllib.parse

API = "https://musicbrainz.org/ws/2"
CAA = "https://coverartarchive.org"
DATA_GAP = 11400          # session gap before a CD-Extra's data track


def mb_toc(toc):
    """(first, last, leadout, [offsets]) of the music session as MusicBrainz counts it, offsets in sectors + 150.
    A data track *after* the music (CD-Extra / Enhanced CD) is left out and the lead-out moved before its session
    gap; a data track *first* (mixed-mode game disc) stays in, as libdiscid reads such discs."""
    tr = sorted((t for t in toc if t["n"] != 0xAA), key=lambda t: t["n"])
    lead = next(t["lba"] for t in toc if t["n"] == 0xAA)
    while len(tr) > 1 and tr[-1]["data"] and not tr[-2]["data"]:
        lead = tr[-1]["lba"] - DATA_GAP
        tr = tr[:-1]
    if not tr:
        return None
    return tr[0]["n"], tr[-1]["n"], lead + 150, [t["lba"] + 150 for t in tr]


def disc_id(toc):
    """MusicBrainz disc ID (28 characters) for a TOC, or None."""
    m = mb_toc(toc)
    if not m:
        return None
    first, last, lead, offs = m
    s = f"{first:02X}{last:02X}{lead:08X}"
    by_n = dict(zip(range(first, last + 1), offs))
    s += "".join(f"{by_n.get(i, 0):08X}" for i in range(1, 100))
    return base64.b64encode(hashlib.sha1(s.encode("ascii")).digest()).decode().translate(str.maketrans("+/=", "._-"))


def toc_string(toc):
    """The 'toc' query value for a fuzzy lookup: first last leadout offset1 offset2 ..."""
    m = mb_toc(toc)
    if not m:
        return ""
    first, last, lead, offs = m
    return " ".join(str(x) for x in [first, last, lead] + offs)


def _artist(credit):
    return "".join((c.get("name") or (c.get("artist") or {}).get("name", "")) + (c.get("joinphrase") or "")
                   for c in credit or [])


def parse(js, did):
    """MusicBrainz discid answer -> [{mbid, title, artist, date, country, barcode, tracks: [...]}]"""
    out = []
    for rel in js.get("releases", []) or []:
        media = rel.get("media") or []
        med = next((m for m in media if any(d.get("id") == did for d in m.get("discs") or [])), media[0] if media else {})
        tracks = [{"n": int(t.get("position") or t.get("number") or k + 1),
                   "title": t.get("title") or (t.get("recording") or {}).get("title", ""),
                   "artist": _artist(t.get("artist-credit") or (t.get("recording") or {}).get("artist-credit"))}
                  for k, t in enumerate(med.get("tracks") or [])]
        out.append({"mbid": rel.get("id"), "title": rel.get("title", ""), "artist": _artist(rel.get("artist-credit")),
                    "date": rel.get("date", ""), "country": rel.get("country", ""), "barcode": rel.get("barcode") or "",
                    "disc": med.get("position"), "discs": len(media), "tracks": tracks,
                    "url": f"https://musicbrainz.org/release/{rel.get('id')}"})
    return out


def lookup(toc, fetch, sleep=time.sleep):
    """Look the disc up. fetch(url) -> bytes (raises on HTTP errors; a 404 means unknown disc).
    Returns {"disc_id", "found", "releases", "url", "note"}; never raises."""
    did = disc_id(toc)
    if not did:
        return {"disc_id": None, "found": False, "releases": [], "note": "no music tracks to look up"}
    url = f"https://musicbrainz.org/cdtoc/{did}"
    q = urllib.parse.urlencode({"inc": "artist-credits recordings", "fmt": "json", "cdstubs": "no"})
    rels, err = [], None
    for path in (f"{API}/discid/{did}?{q}",
                 f"{API}/discid/-?{urllib.parse.urlencode({'toc': toc_string(toc), 'inc': 'artist-credits recordings', 'fmt': 'json', 'cdstubs': 'no'})}"):
        try:
            rels = parse(json.loads(fetch(path)), did)
        except Exception as e:                   # noqa: BLE001  404 = not in MusicBrainz; offline = say so
            err = e
            rels = []
        if rels:
            break
        sleep(1.1)                               # MusicBrainz: one request per second
    if rels:
        top = rels[0]
        note = (f"MusicBrainz: {top['artist']} - {top['title']}" + (f" ({top['date'][:4]})" if top.get("date") else "") +
                (f", {len(rels)} releases with this disc" if len(rels) > 1 else ""))
        return {"disc_id": did, "found": True, "releases": rels[:10], "url": url, "note": note}
    gone = err is not None and "404" not in str(err)
    return {"disc_id": did, "found": False, "releases": [], "url": url,
            "note": f"MusicBrainz lookup failed ({err})" if gone else "MusicBrainz doesn't know this disc yet (disc ID " + did + ")"}


def cover_url(mbid, size=500):
    return f"{CAA}/release/{mbid}/front-{size}"
