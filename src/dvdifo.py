"""Read a DVD-Video title set's VTS_nn_0.IFO: its program chains (how long each plays, where its chapters
start) and its audio and subtitle streams. Only the unencrypted IFO files are read (they are never scrambled),
so this works on any DVD whose files can be listed, and nothing here touches copy protection.

Layout (DVD-Video specification, as documented by libdvdread's ifo_types.h):
* 0x0CC  sector of VTS_PGCITI, the table of program chains
* 0x202  number of audio streams, then 8 bytes per stream from 0x204 (coding mode, channels, language)
* 0x254  number of subpicture (subtitle) streams, then 6 bytes per stream from 0x256 (language)
* PGCITI: count (2 bytes), 6 reserved, then 8 bytes per chain: category and the chain's offset
* PGC:    programs (0x02), cells (0x03), playback time (0x04, BCD), program map offset (0xE6), cell
          playback table offset (0xE8, 24 bytes per cell, playback time at +4), cell position table offset
          (0xEA, 4 bytes per cell: VOB id, reserved, cell id)
"""
CODECS = {0: "AC-3", 2: "MPEG audio", 3: "MPEG-2 audio", 4: "LPCM", 6: "DTS"}
LANGS = {"en": "English", "fr": "French", "de": "German", "es": "Spanish", "it": "Italian", "nl": "Dutch",
         "pt": "Portuguese", "sv": "Swedish", "da": "Danish", "no": "Norwegian", "fi": "Finnish", "pl": "Polish",
         "cs": "Czech", "hu": "Hungarian", "ru": "Russian", "ja": "Japanese", "zh": "Chinese", "ko": "Korean",
         "el": "Greek", "tr": "Turkish", "he": "Hebrew", "ar": "Arabic"}


def _u16(b, o):
    return int.from_bytes(b[o:o + 2], "big")


def _u32(b, o):
    return int.from_bytes(b[o:o + 4], "big")


def _bcd(x):
    return (x >> 4) * 10 + (x & 0x0F)


def bcd_seconds(t):
    """DVD playback time (4 bytes: hours, minutes, seconds, frames with the frame rate in the top two bits)."""
    if len(t) < 4:
        return 0.0
    rate = {1: 25.0, 3: 29.97}.get(t[3] >> 6, 0)
    frames = _bcd(t[3] & 0x3F)
    return _bcd(t[0]) * 3600 + _bcd(t[1]) * 60 + _bcd(t[2]) + (frames / rate if rate else 0)


def _pgc(b, o):
    programs, cells = b[o + 2], b[o + 3]
    seconds = bcd_seconds(b[o + 4:o + 8])
    pmap, ctab = o + _u16(b, o + 0xE6), o + _u16(b, o + 0xE8)
    cell_t = []
    for i in range(cells):
        c = ctab + 24 * i
        flags = b[c] if c < len(b) else 0
        angle_alt = (flags >> 4) & 3 == 1 and flags >> 6 in (2, 3)     # 2nd..last angle of one scene: plays instead
        cell_t.append(0.0 if angle_alt else bcd_seconds(b[c + 4:c + 8]))
    cpos = _u16(b, o + 0xEA)
    pos = [(_u16(b, o + cpos + 4 * i), b[o + cpos + 4 * i + 3]) if cpos and o + cpos + 4 * i + 4 <= len(b) else None
           for i in range(cells)]
    starts = []
    for k in range(programs):
        entry = b[pmap + k] if pmap + k < len(b) else 0
        if 1 <= entry <= cells:
            starts.append(round(sum(cell_t[:entry - 1])))
    return {"seconds": round(seconds), "programs": programs, "cells": cells, "chapters": starts,
            "cell_list": list(zip(pos, cell_t))}


def title_play(pgcs):
    """{seconds, chapters} of what a whole title set holds. Usually its longest program chain (a movie, or a
    'play all'); on discs with one chain per episode or per chapter, the chains together, each one a chapter,
    in the order their cells sit in the VOB files. Cells used by several chains count once."""
    if not pgcs:
        return {"seconds": 0, "chapters": []}
    longest = max(pgcs, key=lambda p: p["seconds"])
    seen, content = set(), 0.0
    for i, p in enumerate(pgcs):
        for k, (pos, t) in enumerate(p.get("cell_list") or []):
            key = pos if pos else (i, k)
            if key not in seen:
                seen.add(key)
                content += t
    if longest["seconds"] >= 0.9 * content:
        return {"seconds": longest["seconds"], "chapters": longest["chapters"]}
    firsts, seen = [], set()
    for i, p in enumerate(pgcs):                     # chains over cells no other chain plays, in VOB order
        cl = p.get("cell_list") or []
        keys = [pos if pos else (i, k) for k, (pos, _) in enumerate(cl)]
        if cl and not seen.intersection(keys):
            seen.update(keys)
            firsts.append((keys[0], sum(t for _, t in cl)))
    firsts.sort(key=lambda x: x[0])                  # (VOB id, cell id), or chain order without a position table
    starts, at = [], 0.0
    for _, t in firsts:
        starts.append(round(at))
        at += t
    return {"seconds": round(content), "chapters": starts}


def parse_vts(data):
    """{pgcs: [{seconds, chapters, programs, cells}], audio: [{lang, codec, channels}], subs: [lang]} or None."""
    try:
        if data[:12] != b"DVDVIDEO-VTS" or len(data) < 0x400:
            return None
        audio = []
        for i in range(min(_u16(data, 0x202), 8)):
            a = data[0x204 + 8 * i:0x204 + 8 * i + 8]
            lang = a[2:4].decode("ascii", "ignore").lower() if (a[0] >> 2) & 3 == 1 else ""
            audio.append({"lang": lang, "codec": CODECS.get(a[0] >> 5, "audio"), "channels": (a[1] & 7) + 1})
        subs = []
        for i in range(min(_u16(data, 0x254), 32)):
            s = data[0x256 + 6 * i:0x256 + 6 * i + 6]
            subs.append(s[2:4].decode("ascii", "ignore").lower() if s[0] & 3 == 1 else "")
        base = _u32(data, 0xCC) * 2048
        pgcs = []
        if base:
            n = _u16(data, base)
            for i in range(min(n, 99)):
                off = base + _u32(data, base + 8 + 8 * i + 4)
                if off + 0xEC <= len(data):
                    pgcs.append(_pgc(data, off))
        return {"pgcs": pgcs, "title": title_play(pgcs), "audio": audio, "subs": subs}
    except (IndexError, ValueError):
        return None


def read_vts(path):
    try:
        with open(path, "rb") as f:
            return parse_vts(f.read(1 << 20))
    except OSError:
        return None


def clock(seconds):
    s = int(seconds)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def _lang(code):
    return LANGS.get(code, code.upper() if code else "")


def summary(info):
    """'1:25:30 · 3 chapters · English AC-3 5.1 · subtitles: English' for the longest program chain."""
    if not info or not info.get("pgcs"):
        return ""
    main = info.get("title") or title_play(info["pgcs"])
    parts = [clock(main["seconds"])]
    if len(main["chapters"]) > 1:
        parts.append(f"{len(main['chapters'])} chapters")
    for a in info.get("audio", [])[:3]:
        ch = {1: "mono", 2: "stereo", 6: "5.1", 8: "7.1"}.get(a["channels"], f"{a['channels']} ch")
        parts.append(" ".join(x for x in (_lang(a["lang"]), a["codec"], ch) if x))
    subs = [x for x in (_lang(s) for s in info.get("subs", [])) if x]
    if subs:
        parts.append("subtitles: " + ", ".join(dict.fromkeys(subs)))
    return " · ".join(parts)
