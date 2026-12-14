"""File-level salvage for discs that cannot be imaged cleanly.

When a scratched disc will not give a complete image, this copies every file the
drive can still read, sector by sector, so that at least the content survives:

- files that read completely are copied byte-exact, with their original dates
- files with unreadable sectors are kept as <name>.INCOMPLETE with the bad sectors
  zero-filled, and the exact bad byte ranges are recorded
- running salvage again (after cleaning the disc, or on another drive) re-reads only
  the missing ranges and merges them in; a file becomes complete once every range is read
- fill_from_candidate() accepts a replacement file (for example one found online)
  only if it has the same size and is identical in every byte that was read from the
  disc, so a newer or patched version can never slip in

State lives in <dest>_salvage.json; the human-readable outputs are <dest>_MANIFEST.csv
and <dest>_SALVAGE_REPORT.md beside the copied tree.
"""
import csv, datetime as dt, hashlib, json, os, shutil, time, zlib

SECTOR = 2048
CHUNK = 64 * 1024
SECTOR_TRIES = 4
FILE_BUDGET_S = 15 * 60      # stop retrying a single badly damaged file after this long
INCOMPLETE = ".INCOMPLETE"


def _now():
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _merge(ranges):
    out = []
    for a, b in sorted(ranges):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def _read_at(path, off, n):
    """One read attempt on a fresh handle (a handle that hit a media error can stay unusable)."""
    with open(path, "rb", buffering=0) as f:
        f.seek(off)
        return f.read(n)


def _read_range(src, off, n, deadline, tries=SECTOR_TRIES):
    """Read [off, off+n). Returns (data, bad_ranges); unreadable sectors are zero-filled."""
    try:
        d = _read_at(src, off, n)
        if len(d) == n:
            return d, []
    except OSError:
        pass
    buf = bytearray(n)
    bad = []
    pos = 0
    while pos < n:
        ln = min(SECTOR, n - pos)
        ok = False
        if time.time() < deadline:
            for _ in range(tries):
                try:
                    d = _read_at(src, off + pos, ln)
                    if len(d) == ln:
                        buf[pos:pos + ln] = d
                        ok = True
                        break
                except OSError:
                    time.sleep(0.2)
        if not ok:
            bad.append([off + pos, off + pos + ln])
        pos += ln
    return bytes(buf), _merge(bad)


def _hashes(path):
    h1, h5, h2, crc = hashlib.sha1(), hashlib.md5(), hashlib.sha256(), 0
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h1.update(b); h5.update(b); h2.update(b); crc = zlib.crc32(b, crc)
    return {"crc32": f"{crc & 0xffffffff:08x}", "md5": h5.hexdigest(), "sha1": h1.hexdigest(), "sha256": h2.hexdigest()}


def _walk(root, errors):
    """Yield (relpath, size, mtime) for every file; unreadable folders are recorded, not fatal."""
    stack = [""]
    while stack:
        rel = stack.pop()
        full = os.path.join(root, rel)
        try:
            entries = sorted(os.scandir(full), key=lambda e: e.name.lower())
        except OSError as e:
            errors.append({"path": rel or "\\", "error": f"folder unreadable: {e}"})
            continue
        for e in entries:
            r = os.path.join(rel, e.name)
            try:
                if e.is_dir(follow_symlinks=False):
                    stack.append(r)
                else:
                    st = e.stat()
                    yield r, st.st_size, st.st_mtime
            except OSError as ex:
                errors.append({"path": r, "error": f"entry unreadable: {ex}"})


def salvage(src_root, dest, title="", progress=None, log=None):
    """Copy everything readable from src_root (e.g. 'E:\\') into dest. Safe to re-run."""
    os.makedirs(dest, exist_ok=True)
    state_p = dest + "_salvage.json"
    state = json.load(open(state_p, encoding="utf-8")) if os.path.exists(state_p) else {"files": {}, "passes": []}
    if title:
        state["title"] = title
    errors = []
    say = log or (lambda m: None)
    files = list(_walk(src_root, errors))
    total_bytes = sum(s for _, s, _ in files) or 1
    done_bytes = 0
    t0 = time.time()
    for i, (rel, size, mtime) in enumerate(files, 1):
        src = os.path.join(src_root, rel)
        out = os.path.join(dest, rel)
        part = out + INCOMPLETE
        os.makedirs(os.path.dirname(out), exist_ok=True)
        st = state["files"].get(rel)
        if progress:
            progress(i, len(files), rel, int(100 * done_bytes / total_bytes))
        if st and st.get("status") in ("OK", "RECOVERED_ONLINE") and os.path.exists(out) and os.path.getsize(out) == size:
            done_bytes += size
            continue
        deadline = time.time() + FILE_BUDGET_S
        if st and st.get("status") == "INCOMPLETE" and os.path.exists(part) and os.path.getsize(part) == size:
            # earlier pass: re-read only what is still missing
            still = []
            with open(part, "r+b") as f:
                for a, b in st["bad"]:
                    d, bad = _read_range(src, a, b - a, deadline)
                    f.seek(a); f.write(d)
                    still += bad
            bad = _merge(still)
        else:
            bad = []
            with open(part, "wb") as f:
                off = 0
                while off < size:
                    n = min(CHUNK, size - off)
                    d, b = _read_range(src, off, n, deadline)
                    f.write(d)
                    bad += b
                    off += n
            bad = _merge(bad)
        missing = sum(b - a for a, b in bad)
        if not bad:
            os.replace(part, out)
            target = out
            status = "OK"
        else:
            target = part
            status = "INCOMPLETE"
        try:
            os.utime(target, (mtime, mtime))
        except OSError:
            pass
        state["files"][rel] = {"size": size, "mtime": mtime, "status": status, "bad": bad,
                               "missing_bytes": missing, **_hashes(target)}
        if status != "OK":
            say(f"INCOMPLETE {rel}: {missing} of {size} bytes unreadable")
        done_bytes += size
        json.dump(state, open(state_p, "w", encoding="utf-8"), indent=1)
    state["passes"].append({"date": _now(), "seconds": int(time.time() - t0), "source": src_root,
                            "folder_errors": errors})
    json.dump(state, open(state_p, "w", encoding="utf-8"), indent=1)
    _write_outputs(dest, state)
    return summary(state)


def summary(state):
    fs = state["files"].values()
    s = {"files": len(state["files"]),
         "ok": sum(1 for f in fs if f["status"] == "OK"),
         "recovered_online": sum(1 for f in fs if f["status"] == "RECOVERED_ONLINE"),
         "incomplete": sum(1 for f in fs if f["status"] == "INCOMPLETE"),
         "bytes": sum(f["size"] for f in fs),
         "missing_bytes": sum(f["missing_bytes"] for f in fs if f["status"] == "INCOMPLETE"),
         "folder_errors": len(state["passes"][-1]["folder_errors"]) if state["passes"] else 0}
    s["complete"] = s["incomplete"] == 0 and s["folder_errors"] == 0
    return s


def _write_outputs(dest, state):
    title = state.get("title", "")
    with open(dest + "_MANIFEST.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["path", "size", "date", "status", "missing_bytes", "bad_ranges", "crc32", "md5", "sha1", "sha256", "source"])
        for rel, v in sorted(state["files"].items(), key=lambda kv: kv[0].lower()):
            w.writerow([rel, v["size"], dt.datetime.fromtimestamp(v["mtime"]).strftime("%Y-%m-%d %H:%M:%S"),
                        v["status"], v["missing_bytes"], " ".join(f"{a}-{b}" for a, b in v["bad"]),
                        v["crc32"], v["md5"], v["sha1"], v["sha256"], v.get("source", "disc")])
    s = summary(state)
    inc = [(r, v) for r, v in state["files"].items() if v["status"] == "INCOMPLETE"]
    lines = [f"# 🗂️ File salvage: {title or os.path.basename(os.path.dirname(dest))}", "",
             f"> Generated {_now()} by CD Archive Station. Source passes: {len(state['passes'])}.", ""]
    if s["complete"]:
        lines += ["> [!TIP]", "> Every file on the disc was copied completely.", ""]
    else:
        lines += ["> [!WARNING]", f"> {s['incomplete']} file(s) have unreadable sectors and are saved as `*{INCOMPLETE}` "
                  "(bad sectors zero-filled). Run COPY FILES again after cleaning the disc, or on another drive, "
                  "to re-read only the missing parts.", ""]
    lines += ["| | Count |", "|---|---:|",
              f"| ✅ Complete files | {s['ok']} |", f"| 🌐 Restored from an exact online match | {s['recovered_online']} |",
              f"| ⚠️ Incomplete files | {s['incomplete']} |", f"| 📁 Unreadable folders | {s['folder_errors']} |",
              f"| Total files | {s['files']} |", f"| Total size | {s['bytes']:,} bytes |",
              f"| Unreadable bytes | {s['missing_bytes']:,} |", ""]
    if inc:
        lines += ["## ⚠️ Incomplete files (candidates for an exact online match)", "",
                  "| File | Size | Date | Missing | CRC32 of partial copy |", "|---|---:|---|---:|---|"]
        for r, v in sorted(inc):
            lines.append(f"| `{r}` | {v['size']:,} | {dt.datetime.fromtimestamp(v['mtime']):%Y-%m-%d %H:%M} | "
                         f"{v['missing_bytes']:,} | `{v['crc32']}` |")
        lines += ["", "A replacement is accepted only if it has **exactly the same size** and is "
                  "**identical in every byte that was read from the disc**.", ""]
    if state["passes"] and state["passes"][-1]["folder_errors"]:
        lines += ["## 📁 Unreadable folders", ""] + [f"- `{e['path']}`: {e['error']}" for e in state["passes"][-1]["folder_errors"]] + [""]
    lines += ["<details><summary>Passes</summary>", ""] + \
             [f"- {p['date']} from `{p['source']}`, {p['seconds']} s" for p in state["passes"]] + ["", "</details>", ""]
    open(dest + "_SALVAGE_REPORT.md", "w", encoding="utf-8").write("\n".join(lines))


def fill_from_candidate(dest, rel, candidate, source_note):
    """Accept candidate for an INCOMPLETE file only if it agrees with every byte read from the disc."""
    state_p = dest + "_salvage.json"
    state = json.load(open(state_p, encoding="utf-8"))
    v = state["files"].get(rel)
    if not v or v["status"] != "INCOMPLETE":
        return False, "not an incomplete file"
    part = os.path.join(dest, rel) + INCOMPLETE
    if os.path.getsize(candidate) != v["size"]:
        return False, f"size differs ({os.path.getsize(candidate)} vs {v['size']})"
    bad = v["bad"]
    with open(part, "rb") as p, open(candidate, "rb") as c:
        off = 0
        for a, b in bad + [[v["size"], v["size"]]]:
            while off < a:
                n = min(1 << 20, a - off)
                p.seek(off); c.seek(off)
                if p.read(n) != c.read(n):
                    return False, f"content differs at byte {off} in a region read from the disc"
                off += n
            off = b
    out = os.path.join(dest, rel)
    shutil.copyfile(candidate, out)
    os.utime(out, (v["mtime"], v["mtime"]))
    os.remove(part)
    v.update({"status": "RECOVERED_ONLINE", "source": source_note, **_hashes(out)})
    json.dump(state, open(state_p, "w", encoding="utf-8"), indent=1)
    _write_outputs(dest, state)
    return True, f"{v['size'] - v['missing_bytes']:,} disc bytes confirmed identical; {v['missing_bytes']:,} bytes filled"
