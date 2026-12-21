"""Music tracks of a saved disc -> FLAC access copies, each proven lossless.

The disc image stays the original. Each music track (AccurateRip's layout: a track runs from its INDEX 01 to the
next track's, so the gap before a track belongs to the track before it, like EAC's default) is streamed out of the
per-track BIN files, shifted by the read offset when the saved files aren't offset-corrected yet, and encoded with
FFmpeg's FLAC encoder. Every file is decoded again and its samples compared with the source by SHA-256; a file that
is not identical is deleted. Names come from MusicBrainz when the disc is known there, else "Track NN".

Output: <out>/NN - Title.flac, <album>.m3u8 and music.json (per track: samples' SHA-256, length, AccurateRip)."""
import errno
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time

from audioverify import FRAME, audio_tracks

CHUNK = FRAME * 75 * 10          # 10 seconds of samples per read
BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def plan(toc):
    """[(track number, first lba, end lba)] of the music tracks."""
    return audio_tracks(toc)


def track_names(numbers, mb, album):
    """{n: {title, artist, album, date}} from the first MusicBrainz release, else 'Track NN' under the disc title."""
    rel = ((mb or {}).get("releases") or [None])[0] if (mb or {}).get("found") else None
    by_n = {t.get("n"): t for t in (rel or {}).get("tracks") or []}
    out = {}
    for n in numbers:
        t = by_n.get(n) or {}
        out[n] = {"title": (t.get("title") or "").strip() or f"Track {n:02d}",
                  "artist": (t.get("artist") or (rel or {}).get("artist") or "").strip(),
                  "album": ((rel or {}).get("title") or "").strip() or album,
                  "date": ((rel or {}).get("date") or "")[:4]}
    return out


def file_name(n, title):
    name = BAD_CHARS.sub("_", title).strip(" .") or f"Track {n:02d}"
    return f"{n:02d} - {name[:100]}.flac"


def pcm_chunks(parts, start, end, shift, chunk=CHUNK):
    """Raw 16-bit stereo samples of sectors start..end, moved by shift samples, read from the per-track files
    [(path, first lba, sectors)]. Samples outside the files (past the lead-out, the data track) are silence."""
    pos, stop = start * FRAME + shift, end * FRAME + shift
    parts = sorted(parts, key=lambda p: p[1])
    while pos < stop:
        n = min(chunk, stop - pos)
        buf = bytearray(n * 4)
        for path, lba, secs in parts:
            p0, p1 = lba * FRAME, (lba + secs) * FRAME
            a, b = max(pos, p0), min(pos + n, p1)
            if a >= b:
                continue
            with open(path, "rb") as f:
                f.seek((a - p0) * 4)
                data = f.read((b - a) * 4)
            buf[(a - pos) * 4:(a - pos) * 4 + len(data)] = data
        yield bytes(buf)
        pos += n


def _decode_sha(ff, path):
    """SHA-256 of the samples FFmpeg decodes from a FLAC file."""
    p = subprocess.Popen([ff, "-v", "error", "-i", path, "-f", "s16le", "-ac", "2", "-ar", "44100", "-"],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    h = hashlib.sha256()
    for block in iter(lambda: p.stdout.read(1 << 20), b""):
        h.update(block)
    p.stdout.close()
    if p.wait() != 0:
        return ""
    return h.hexdigest()


def _encode(ff, chunks, dest, tags):
    """Stream samples into FFmpeg's FLAC encoder (best compression). Returns the samples' SHA-256. FFmpeg is
    always waited for (killed on an error), so the file it writes is closed before anyone deletes it."""
    cmd = [ff, "-v", "error", "-y", "-f", "s16le", "-ar", "44100", "-ac", "2", "-i", "-", "-c:a", "flac",
           "-compression_level", "8"]
    for k, v in tags.items():
        if v:
            cmd += ["-metadata", f"{k}={v}"]
    cmd += ["-f", "flac", dest]
    err = tempfile.TemporaryFile()                   # a file, not a pipe: FFmpeg can never block on it
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=err)
    h = hashlib.sha256()
    ok = False
    try:
        for c in chunks:                             # a read error of the disc files ends here (FFmpeg killed)
            h.update(c)
            try:
                p.stdin.write(c)
            except OSError as e:                     # FFmpeg stopped (Windows says EINVAL, not a broken pipe):
                if not (isinstance(e, BrokenPipeError) or e.errno == errno.EINVAL):
                    raise
                break                                # its exit code and message tell why
        ok = True
    finally:
        try:
            p.stdin.close()
        except OSError:
            pass
        if not ok:
            p.kill()
        code = p.wait()
        err.seek(0)
        msg = err.read().decode("utf-8", "replace").strip()
        err.close()
    if code != 0:
        raise RuntimeError(f"FFmpeg could not make the FLAC file: {msg[:200] or f'exit code {code}'}")
    return h.hexdigest()


def export(ff, toc, parts, out_dir, album="", source="", shift=0, mb=None, accuraterip=None, progress=None):
    """Write the FLAC copies. accuraterip = {track n: text} from the music check, kept in music.json.
    Returns {ok, note, tracks: [...], folder}."""
    say = progress or (lambda m: None)
    tracks = plan(toc)
    if not tracks or not parts:
        return {"ok": False, "note": "this disc has no music tracks", "tracks": [], "folder": out_dir}
    os.makedirs(out_dir, exist_ok=True)
    names = track_names([t[0] for t in tracks], mb, album or source)
    total = len(tracks)
    done, bad = [], []
    for i, (n, start, end) in enumerate(tracks, 1):
        nm = names[n]
        fname = file_name(n, nm["title"])
        dest = os.path.join(out_dir, fname)
        part = dest + ".part"
        say(f"Saving music track {i} of {total} as FLAC ({fname})")
        tags = {"title": nm["title"], "artist": nm["artist"], "album": nm["album"], "date": nm["date"],
                "track": f"{i}/{total}", "comment": f"CD Archive Station, from {source} track {n}"}
        try:
            sha = _encode(ff, pcm_chunks(parts, start, end, shift), part, tags)
            back = _decode_sha(ff, part)
        except (OSError, RuntimeError) as e:
            bad.append(f"track {n}: {e}")
            _rm(part)
            continue
        if back != sha:
            bad.append(f"track {n}: the FLAC file is not identical to the disc's samples")
            _rm(part)
            continue
        try:
            os.replace(part, dest)
            size = os.path.getsize(dest)
        except OSError as e:
            bad.append(f"track {n}: {e}")
            _rm(part)
            continue
        done.append({"n": n, "file": fname, "title": nm["title"], "seconds": round((end - start) / 75, 3),
                     "pcm_sha256": sha, "flac_bytes": size, "proven": True,
                     "accuraterip": (accuraterip or {}).get(n)})
    playlist = (BAD_CHARS.sub("_", album or source or "music").strip(" .") or "music") + ".m3u8"
    note = (f"{len(done)} music track{'s' if len(done) != 1 else ''} saved as FLAC, each proven identical to the disc"
            + (f" (read offset {shift:+d} samples applied)" if shift else ""))
    if not bad:
        try:
            with open(os.path.join(out_dir, playlist), "w", encoding="utf-8") as f:
                f.write("#EXTM3U\n")
                for t in done:
                    who = names[t["n"]]["artist"]
                    f.write(f"#EXTINF:{int(t['seconds'])},{who + ' - ' if who else ''}{t['title']}\n{t['file']}\n")
            man = {"source": source, "album": names[tracks[0][0]]["album"], "shift": shift, "tracks": done,
                   "note": note, "date": time.strftime("%Y-%m-%d %H:%M:%S")}
            with open(os.path.join(out_dir, "music.json"), "w", encoding="utf-8") as f:
                json.dump(man, f, indent=1)
        except OSError as e:
            bad.append(f"the track list could not be saved: {e}")
    if bad:                                             # all or nothing: a half album is not left behind
        for name in [t["file"] for t in done] + [playlist, "music.json"]:
            _rm(os.path.join(out_dir, name))
        return {"ok": False, "note": "; ".join(bad), "tracks": [], "folder": out_dir}
    return {"ok": True, "note": note, "tracks": done, "folder": out_dir}


def _rm(path):
    try:
        os.remove(path)
    except OSError:
        pass
