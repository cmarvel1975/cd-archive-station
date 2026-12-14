"""Movies: back up home-video discs (and video files) into the library's movies folder.

What it reads
* DVD-Video   VIDEO_TS\\VTS_nn_k.VOB: one item per title set (the menus, VTS_nn_0 and VIDEO_TS.VOB, are kept
              in the original copy but not encoded).
* VCD / SVCD  MPEGAV\\AVSEQnn.DAT, MPEG2\\AVSEQnn.MPG|DAT. Windows hands these Mode 2 Form 2 files over as
              RIFF/CDXA with raw 2352-byte sectors; the MPEG data is cut out of each sector before encoding.
* Video files anything FFmpeg plays (MPG, VOB, AVI, MP4, MOV, MKV, WMV, ...) on a disc, in a folder, or a
              single file picked on the PC ("Add a movie file").

What it writes, following the same rules as games (one original per disc, real titles, Disc_NN folders):
    movies\\<Package>\\Disc_NN\\original\\               the disc's files exactly as read
    movies\\<Package>\\Disc_NN\\movie\\<Package>_Disc_NN.mp4    (…_Part_02.mp4 for more items)
    movies\\<Package>\\Disc_NN\\<Package>_Disc_NN.hashes.txt   SHA-256 of every file above
    movies\\<Package>\\Disc_NN\\movie.json, <Package>_Disc_NN.log

Encrypted commercial DVDs (CSS) are not copied: the check looks at the MPEG scrambling flags and stops with a
plain message. Nothing here decrypts or works around copy protection.
"""
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import time

import tools

NO_WINDOW = 0x08000000 if os.name == "nt" else 0
SECTOR = 2048
VIDEO_EXT = (".mpg", ".mpeg", ".m1v", ".m2v", ".vob", ".dat", ".avi", ".mp4", ".m4v", ".mov", ".mkv", ".wmv",
             ".asf", ".flv", ".3gp", ".ts", ".m2ts", ".mts", ".dv", ".webm", ".ogv", ".divx", ".rm", ".rmvb", ".mod", ".tod")


class Encrypted(RuntimeError):
    pass


def safe_package(title):
    s = re.sub(r"[^A-Za-z0-9]+", "_", title).strip("_")
    return s[:60] or "Movie"


def _find(root, name):
    """Case-insensitive child of root, or None."""
    try:
        for n in os.listdir(root):
            if n.lower() == name.lower():
                return os.path.join(root, n)
    except OSError:
        pass
    return None


def _size(p):
    try:
        return os.path.getsize(p)
    except OSError:
        return 0

def _volume_label(source):
    """Read a Windows drive's volume label without changing the disc."""
    if os.name != "nt":
        return ""
    root = os.path.splitdrive(os.path.abspath(source))[0] + os.sep
    if not re.fullmatch(r"[A-Za-z]:[\\\\/]", root):
        return ""
    try:
        import ctypes
        label = ctypes.create_unicode_buffer(261)
        ok = ctypes.windll.kernel32.GetVolumeInformationW(
            root, label, len(label), None, None, None, None, 0
        )
        return label.value.strip() if ok else ""
    except (AttributeError, OSError):
        return ""


def probe(path):
    """Duration in seconds (or None) through ffprobe, when FFmpeg is already downloaded."""
    exe = tools.ffprobe()
    if not exe:
        return None
    try:
        r = subprocess.run([exe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                           capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW)
        return round(float(r.stdout.strip().splitlines()[0]))
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def scan(source):
    """What can be backed up from a drive, folder or file:
    {source, kind: dvd|vcd|svcd|files, label, whole_disc, items: [{id, name, files, size}]}."""
    source = os.path.abspath(source)
    if os.path.isfile(source):
        if not source.lower().endswith(VIDEO_EXT):
            raise RuntimeError("That isn't a video file this app knows (MPG, VOB, AVI, MP4, MKV, ...).")
        n = os.path.basename(source)
        return {"source": source, "kind": "files", "label": os.path.splitext(n)[0], "whole_disc": False,
                "items": [{"id": "1", "name": n, "files": [source], "size": _size(source)}]}
    if not os.path.isdir(source):
        raise RuntimeError(f"Can't open {source}. Is the disc in the drive?")
    is_drive = len(source.rstrip("\\/")) <= 2
    label = (_volume_label(source) if is_drive else "") or os.path.basename(source.rstrip("\\/")) or source
    vts = _find(source, "VIDEO_TS")
    if vts:
        sets = {}
        for n in sorted(os.listdir(vts)):
            m = re.fullmatch(r"VTS_(\d\d)_([1-9])\.VOB", n, re.I)
            if m:
                sets.setdefault(m.group(1), []).append(os.path.join(vts, n))
        items = [{"id": k, "name": f"Title set {int(k)} ({len(v)} file{'s' if len(v) > 1 else ''})", "files": v,
                  "size": sum(_size(f) for f in v)} for k, v in sorted(sets.items())]
        if not items:
            raise RuntimeError("This DVD has a VIDEO_TS folder but no video in it (not finalized?).")
        return {"source": source, "kind": "dvd", "label": label, "whole_disc": is_drive, "items": items}
    for folder, kind in (("MPEGAV", "vcd"), ("MPEG2", "svcd")):
        d = _find(source, folder)
        if d:
            fs = [os.path.join(d, n) for n in sorted(os.listdir(d)) if n.lower().endswith((".dat", ".mpg", ".mpeg"))]
            if fs:
                return {"source": source, "kind": kind, "label": label, "whole_disc": is_drive,
                        "items": [{"id": str(i + 1), "name": os.path.basename(f), "files": [f], "size": _size(f)}
                                  for i, f in enumerate(fs)]}
    items = []
    for dp, dns, fs in os.walk(source):
        dns.sort()
        for n in sorted(fs):
            if n.lower().endswith(VIDEO_EXT):
                p = os.path.join(dp, n)
                items.append({"id": str(len(items) + 1), "name": os.path.relpath(p, source), "files": [p], "size": _size(p)})
        if len(items) >= 200:
            break
    if not items:
        raise RuntimeError("No video found there (no VIDEO_TS, MPEGAV or MPEG2 folder and no video files).")
    return {"source": source, "kind": "files", "label": label, "whole_disc": is_drive, "items": items}


# ---------------------------------------------------------------- copy protection check (detect only)
def _scrambled(buf):
    """True if an MPEG-2 program-stream pack in buf has its PES scrambling bits set (CSS)."""
    i = buf.find(b"\x00\x00\x01\xba")
    while i != -1 and i + 20 < len(buf):
        if buf[i + 4] & 0xC0 == 0x40:                         # MPEG-2 pack header
            j = i + 14 + (buf[i + 13] & 7)
            if j + 7 <= len(buf) and buf[j:j + 3] == b"\x00\x00\x01" and (0xC0 <= buf[j + 3] <= 0xEF or buf[j + 3] == 0xBD):
                if buf[j + 6] & 0x30:
                    return True
        i = buf.find(b"\x00\x00\x01\xba", i + 4)
    return False


def check_not_encrypted(vobs):
    """Raise Encrypted for a CSS-protected DVD. Reads a few sectors spread over the title set's files."""
    readable = 0
    for f in vobs:
        n = _size(f) // SECTOR
        for k in (n // 4, n // 2, 3 * n // 4):
            try:
                with open(f, "rb") as fh:
                    fh.seek(k * SECTOR)
                    buf = fh.read(SECTOR * 32)
            except OSError:
                continue
            readable += 1
            if _scrambled(buf):
                raise Encrypted("This DVD is encrypted (CSS): it is a commercial disc, not a home recording. "
                                "CD Archive Station doesn't copy encrypted discs.")
    if vobs and not readable:
        raise Encrypted("The drive refuses to read this DVD's video at all, which is what an encrypted (CSS) "
                        "commercial DVD does. CD Archive Station doesn't copy encrypted discs.")


# ---------------------------------------------------------------- copying with bad-sector tolerance
def copy_file(src, dst, progress=None, log=print):
    """Copy src to dst. Chunks that fail are re-read sector by sector (3 tries); sectors that still fail are
    written as zeros and counted. Returns the number of unreadable sectors."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    size, done, bad = _size(src), 0, 0
    chunk = 1024 * 1024
    with open(src, "rb", buffering=0) as fi, open(dst + ".part", "wb") as fo:
        while done < size:
            want = min(chunk, size - done)
            try:
                fi.seek(done)
                data = fi.read(want)
                if len(data) != want:
                    raise OSError("short read")
            except OSError:
                data = bytearray()
                for off in range(done, done + want, SECTOR):
                    n = min(SECTOR, done + want - off)
                    for _ in range(3):
                        try:
                            fi.seek(off)
                            s = fi.read(n)
                            if len(s) == n:
                                break
                        except OSError:
                            time.sleep(0.2)
                    else:
                        s = b"\x00" * n
                        bad += 1
                    data += s
                data = bytes(data)
            fo.write(data)
            done += want
            if progress:
                progress(want)
    os.replace(dst + ".part", dst)
    try:
        shutil.copystat(src, dst)
    except OSError:
        pass
    if bad:
        log(f"  {os.path.basename(src)}: {bad} unreadable sector(s) written as zeros")
    return bad


# ---------------------------------------------------------------- VCD/SVCD: MPEG out of CDXA
def cdxa_to_mpeg(src, dst):
    """Write the MPEG program stream carried in a RIFF/CDXA .DAT (raw 2352-byte Mode 2 sectors).
    Returns False if src isn't CDXA (then it is plain MPEG already)."""
    with open(src, "rb") as f:
        head = f.read(44)
        if len(head) < 44 or head[:4] != b"RIFF" or head[8:12] != b"CDXA":
            return False
        f.seek(12)
        while True:                                   # find the data chunk
            h = f.read(8)
            if len(h) < 8:
                return False
            cid, ln = h[:4], int.from_bytes(h[4:], "little")
            if cid == b"data":
                break
            f.seek(ln + (ln & 1), 1)
        with open(dst, "wb") as o:
            left = ln
            while left >= 2352:
                s = f.read(2352)
                if len(s) < 2352:
                    break
                left -= 2352
                sub = s[18]                           # submode byte of the XA subheader
                if sub & 0x20:                        # Form 2: 2324 bytes of payload
                    pay = s[24:24 + 2324]
                else:                                 # Form 1: 2048
                    pay = s[24:24 + 2048]
                if sub & 0x0E or pay[:4] == b"\x00\x00\x01\xba":   # video/audio/data sectors; skip empty ones
                    o.write(pay)
    return True


# ---------------------------------------------------------------- encoding
QUALITY = {"best": ("16", "slow"), "high": ("18", "slow"), "good": ("21", "medium"), "small": ("24", "medium")}


def encode(ff, inputs, out, quality="best", progress=None, log=print, duration=None):
    """FFmpeg: first video + every audio track, H.264 + AAC in MP4. Interlaced frames (VHS camcorder,
    DVD recorders) are deinterlaced; progressive ones are left alone."""
    crf, preset = QUALITY.get(quality, QUALITY["best"])
    src = inputs[0] if len(inputs) == 1 else "concat:" + "|".join(inputs)
    cmd = [ff, "-hide_banner", "-nostdin", "-y", "-fflags", "+genpts+discardcorrupt", "-err_detect", "ignore_err",
           "-i", src, "-map", "0:v:0", "-map", "0:a?", "-sn", "-dn",
           "-vf", "bwdif=mode=send_frame:deint=interlaced", "-c:v", "libx264", "-crf", crf, "-preset", preset,
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
           "-progress", "pipe:1", "-nostats", "-loglevel", "error", out + ".part.mp4"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace",
                         creationflags=NO_WINDOW)
    import threading
    err = []
    threading.Thread(target=lambda: err.extend(p.stderr.read().splitlines()), daemon=True).start()
    for line in p.stdout:
        if line.startswith("out_time_us=") and progress and duration:
            try:
                progress(min(1.0, int(line.split("=")[1]) / 1e6 / duration))
            except ValueError:
                pass
    rc = p.wait()
    for e in err[-20:]:
        log("  ffmpeg: " + e)
    if rc != 0 or _size(out + ".part.mp4") < 1024:
        try:
            os.remove(out + ".part.mp4")
        except OSError:
            pass
        raise RuntimeError("FFmpeg could not encode this video: " + (err[-1] if err else f"exit {rc}"))
    os.replace(out + ".part.mp4", out)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()


def next_disc(movies_root, package):
    d = os.path.join(movies_root, package)
    try:
        nums = [int(n[5:]) for n in os.listdir(d) if re.fullmatch(r"Disc_\d+", n)]
    except OSError:
        nums = []
    return max(nums, default=0) + 1


def backup(scan_result, item_ids, movies_root, title, disc=None, keep_original=True, quality="best",
           log=print, status=print, app_version=""):
    """Copy and encode, always retaining originals. keep_original remains for API compatibility only.

    status(text, fraction 0..1) drives the progress bar. Returns the movie.json dict.
    """
    title = re.sub(r"[\x00-\x1f<>:\"/\\|?*]", "", title).strip()[:80] or scan_result["label"]
    package = safe_package(title)
    disc = int(disc or next_disc(movies_root, package))
    base = f"{package}_Disc_{disc:02d}"
    dest = os.path.join(movies_root, package, f"Disc_{disc:02d}")
    if os.path.exists(os.path.join(dest, "movie.json")):
        raise RuntimeError(f"{title} disc {disc} is already in the library. Pick another disc number.")
    items = [i for i in scan_result["items"] if i["id"] in set(item_ids)] or scan_result["items"]
    os.makedirs(dest, exist_ok=True)
    logf = open(os.path.join(dest, base + ".log"), "a", encoding="utf-8")

    def L(m):
        line = time.strftime("%H:%M:%S ") + m
        logf.write(line + "\n")
        logf.flush()
        log(m)
    L(f"CD Archive Station {app_version}: movie backup of {scan_result['source']} ({scan_result['kind']}) as {title} disc {disc}")
    original_complete = False
    try:
        if scan_result["kind"] == "dvd":
            status("Checking the disc…", 0)
            check_not_encrypted([f for i in items for f in i["files"]])
        ff = tools.ffmpeg(log=lambda m: status(m, 0))
        # 1. the original: the whole disc as it is, or the picked files
        src_root = scan_result["source"] if os.path.isdir(scan_result["source"]) else os.path.dirname(scan_result["source"])
        if scan_result["whole_disc"]:
            files = []
            for dp, dns, fs in os.walk(src_root):
                dns.sort()
                files += [os.path.join(dp, f) for f in sorted(fs)]
        else:
            files = [f for i in items for f in i["files"]]
            if scan_result["kind"] == "dvd":       # keep the menus and IFO/BUP too, so the copy plays as a DVD
                vts = os.path.dirname(items[0]["files"][0])
                files = sorted({*files, *(os.path.join(vts, n) for n in os.listdir(vts))})
        orig = os.path.join(dest, "original")
        total = sum(_size(f) for f in files) or 1
        done = [0]
        bad = 0
        copied = {}

        def prog(n):
            done[0] += n
            status(f"Copying the original: {done[0] * 100 // total}%", 0.45 * done[0] / total)
        for f in files:
            rel = os.path.relpath(f, src_root)
            target = os.path.join(orig, rel)
            bad += copy_file(f, target, prog, L)
            copied[f] = target
        L(f"original: {len(files)} file(s), {total} bytes, {bad} unreadable sector(s)")
        original_complete = True
        # 2. encode each item from the copy (the disc can come out of the drive now)
        mdir = os.path.join(dest, "movie")
        os.makedirs(mdir, exist_ok=True)
        outs = []
        tmp = []
        for k, it in enumerate(items):
            ins = []
            for f in it["files"]:
                c = copied[f]
                if c.lower().endswith(".dat"):
                    m = c + ".mpg.tmp"
                    if cdxa_to_mpeg(c, m):
                        tmp.append(m)
                        c = m
                ins.append(c)
            name = base + (f"_Part_{k + 1:02d}" if len(items) > 1 else "") + ".mp4"
            out = os.path.join(mdir, name)
            dur = probe(ins[0] if len(ins) == 1 else "concat:" + "|".join(ins))
            L(f"encoding {it['name']} -> movie\\{name}" + (f" ({dur // 60} min)" if dur else ""))
            lo, hi = 0.45 + 0.5 * k / len(items), 0.45 + 0.5 * (k + 1) / len(items)
            encode(ff, ins, out, quality, lambda x: status(
                f"Encoding {k + 1} of {len(items)}: {int(x * 100)}%", lo + (hi - lo) * x), L, dur)
            outs.append({"file": name, "source": it["name"], "seconds": probe(out), "bytes": _size(out)})
        for t in tmp:
            os.remove(t)
        # 3. hash list + movie.json
        status("Writing the hash list…", 0.97)
        hl = []
        for dp, dns, fs in os.walk(dest):
            dns.sort()
            for f in sorted(fs):
                p = os.path.join(dp, f)
                rel = os.path.relpath(p, dest).replace("\\", "/")
                if rel.endswith((".log", ".hashes.txt")) or rel == "movie.json":
                    continue
                hl.append(f"{sha256(p)}  {rel}")
        with open(os.path.join(dest, base + ".hashes.txt"), "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(hl) + "\n")
        meta = {"title": title, "package": package, "disc": disc, "kind": scan_result["kind"],
                "source": scan_result["source"], "label": scan_result["label"], "movies": outs,
                "original_kept": True, "unreadable_sectors": bad, "quality": quality,
                "created": datetime.datetime.now().isoformat(timespec="seconds"), "app_version": app_version}
        with open(os.path.join(dest, "movie.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=1)
        L("done" + (f", {bad} unreadable sector(s) in the original" if bad else ""))
        status("Done", 1)
        return meta
    except Exception as e:
        L("FAILED: " + str(e))
        if not os.path.exists(os.path.join(dest, "movie.json")):
            if original_complete:
                # The exact source copy is the archive of record. Discard only derived/intermediate
                # encodes so a failed conversion can be retried without rereading the physical disc.
                shutil.rmtree(os.path.join(dest, "movie"), ignore_errors=True)
                for dp, _, fs in os.walk(orig):
                    for name in fs:
                        if name.endswith(".mpg.tmp"):
                            try:
                                os.remove(os.path.join(dp, name))
                            except OSError:
                                pass
                L("Original disc files retained; retry encoding from the saved original copy.")
            else:
                shutil.rmtree(dest, ignore_errors=True)  # incomplete original copy is not a valid archive
                try:
                    os.rmdir(os.path.dirname(dest))
                except OSError:
                    pass
        raise
    finally:
        logf.close()


def library(movies_root):
    """[{package, title, discs: [{disc, dir, meta, movie_dir, original_dir, size}]}] from movie.json files."""
    out = []
    try:
        pkgs = sorted(os.listdir(movies_root))
    except OSError:
        return out
    for p in pkgs:
        pd = os.path.join(movies_root, p)
        discs = []
        for n in sorted(os.listdir(pd)) if os.path.isdir(pd) else []:
            dd = os.path.join(pd, n)
            if not re.fullmatch(r"Disc_\d+", n):
                continue
            try:
                meta = json.load(open(os.path.join(dd, "movie.json"), encoding="utf-8"))
            except (OSError, ValueError):
                continue
            sz = lambda d: sum(_size(os.path.join(a, f)) for a, _, fs in os.walk(d) for f in fs)   # noqa: E731
            md, od = os.path.join(dd, "movie"), os.path.join(dd, "original")
            discs.append({"disc": int(n[5:]), "dir": dd, "meta": meta,
                          "movie_dir": md if os.path.isdir(md) else None,
                          "original_dir": od if os.path.isdir(od) else None,
                          "sizes": {"movie": sz(md), "original": sz(od) if os.path.isdir(od) else 0}})
        if discs:
            out.append({"package": p, "title": discs[0]["meta"].get("title") or p.replace("_", " "), "discs": discs})
    return out
