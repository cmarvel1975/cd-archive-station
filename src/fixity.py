"""Library health check (fixity): find saved disc images that changed on disk since they were read.

Hard drives, USB sticks, SSDs left unpowered and cloud-sync tools can all damage a file silently ("bit rot"), and a
damaged master is only noticed years later when it is needed. Archives guard against it by re-checking every file
against the checksums written when it was made (the "fixity check" of the Library of Congress, NDSA and OAIS
practice). Every read here already writes <disc>.hashes.txt with each file's size and SHA-256; this module checks
the files against those lists, says which discs are damaged, and keeps a record of each check.

A matching checksum proves one thing only: the file has not changed since it was saved. Whether the disc gave every
byte back then is a different question; its answer was written down during the read (readrecord.py) and is reported
apart, so a copy with unreadable parts never passes for a complete one because its checksum is fine.
"""
import datetime
import hashlib
import json
import os
import re

import readrecord

STATE_FILE = "library_health.json"
REPORT_FILE = "LIBRARY_HEALTH.md"
DUE_DAYS = 180                    # suggest a new check twice a year


_SHA = re.compile(r"[0-9a-fA-F]{64}")
_SUM_LINE = re.compile(r"([0-9a-fA-F]{64}) [ *](.+)")


def read_manifest(path):
    """{file name: (size, sha256)} from a .hashes.txt: a disc's 'name | size | crc32 | md5 | sha1 | sha256', or a
    movie's sha256sum lines ('<sha256>  original/VIDEO_TS/VTS_01_1.VOB'), which carry no size (None).
    A name that points outside the folder is not used."""
    out = {}
    with open(path, encoding="utf-8", errors="surrogateescape") as f:
        for line in f:
            line = line.rstrip("\r\n")
            m = _SUM_LINE.fullmatch(line)
            if m:
                name, value = m.group(2), (None, m.group(1).lower())
            else:
                parts = [p.strip() for p in line.split("|")]
                if line.startswith("#") or len(parts) < 6 or not parts[1].isdigit() or not _SHA.fullmatch(parts[5]):
                    continue
                name, value = parts[0], (int(parts[1]), parts[5].lower())
            if readrecord.safe_name(name):
                out[name] = value
    return out


def sha256(path, progress=None):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(8 << 20), b""):
            h.update(b)
            if progress:
                progress(len(b))
    return h.hexdigest()


def manifests(root):
    """Every .hashes.txt under root (one per saved disc and copy)."""
    for d, dirs, files in os.walk(root):
        dirs[:] = sorted(x for x in dirs if not x.startswith("."))
        for f in sorted(files):
            if f.endswith(".hashes.txt"):
                yield os.path.join(d, f)


def check(roots, progress=None, quick=False):
    """Check every listed file under the library's copy folders. quick=True compares sizes only.
    Returns {"discs": [{dir, manifest, ok, files: [{name, state}], read}], "counts": {...}, "reads": {...}}.
    ok and counts are about the saved files (unchanged or not); read and reads are about how completely the disc was
    read when it was saved (readrecord.describe)."""
    say = progress or (lambda m: None)
    found = [(r, m) for r in roots if os.path.isdir(r) for m in manifests(r)]
    total = 0
    for _, m in found:
        try:
            total += sum(_expected(os.path.join(os.path.dirname(m), n), s) for n, (s, _) in read_manifest(m).items())
        except OSError:
            pass
    done = [0, -1]

    def tick(n):
        done[0] += n
        pct = 100 * done[0] // total if total else 0
        if pct != done[1]:
            done[1] = pct
            say(f"Checking the library: {pct}% ({done[0] >> 20:,} of {total >> 20:,} MB)")

    discs, counts = [], {"ok": 0, "changed": 0, "missing": 0, "size": 0, "unlisted": 0, "unreadable": 0}
    reads = {}
    for root, m in found:
        d = os.path.dirname(m)
        try:
            listed = read_manifest(m)
        except OSError:
            listed = {}
        rows = []
        if not listed:                       # nothing to check against must never look like "all fine"
            counts["unreadable"] += 1
            rows.append({"name": os.path.basename(m), "state": "unreadable"})
        for name, (size, want) in sorted(listed.items()):
            p = os.path.join(d, name)
            if not os.path.isfile(p):
                state = "missing"
            else:
                try:
                    if size is not None and os.path.getsize(p) != size:
                        state = "size"
                    else:
                        state = "ok" if quick or sha256(p, tick) == want else "changed"
                except OSError:              # the disk can't give the file back: the check goes on with the next one
                    state = "unreadable"
            counts[state] += 1
            rows.append({"name": name, "state": state})
        # an archive (.zip) whose members are listed counts as present when the zip is there
        rows = [r for r in rows if not (r["state"] == "missing" and _in_zip(d))]
        read = readrecord.describe(d)
        reads[read["state"]] = reads.get(read["state"], 0) + 1
        discs.append({"dir": os.path.relpath(d, os.path.dirname(root)), "manifest": os.path.basename(m),
                      "ok": all(r["state"] == "ok" for r in rows), "files": rows, "recovery": _has_par2(d), "read": read})
    counts["missing"] = sum(1 for x in discs for r in x["files"] if r["state"] == "missing")
    return {"discs": discs, "counts": counts, "reads": reads, "bytes": total, "quick": bool(quick)}


def _expected(path, size):
    if size is not None:
        return size
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def _has_par2(d):
    """True when the folder has PAR2 recovery files (recovery.py) that can repair it."""
    try:
        return any(f.lower().endswith(".par2") for f in os.listdir(d))
    except OSError:
        return False


def _in_zip(d):
    try:
        return any(f.lower().endswith(".zip") for f in os.listdir(d))
    except OSError:
        return False


def save(lib, res, now=None):
    """Write library_health.json (the last result) and LIBRARY_HEALTH.md, keep a history line per check."""
    now = now or datetime.datetime.now()
    bad = [x for x in res["discs"] if not x["ok"]]
    partial = [x for x in res["discs"] if (x.get("read") or {}).get("state") == "incomplete"]
    unclear = [x for x in res["discs"] if (x.get("read") or {}).get("state") == "invalid"]
    res = {**res, "date": now.strftime("%Y-%m-%d %H:%M"), "damaged": len(bad), "checked": len(res["discs"]),
           "incomplete": len(partial), "record_damaged": len(unclear)}
    p = os.path.join(lib, STATE_FILE)
    hist = []
    try:
        hist = json.load(open(p, encoding="utf-8")).get("history", [])
    except (OSError, ValueError):
        pass
    hist = (hist + [{"date": res["date"], "checked": res["checked"], "damaged": res["damaged"]}])[-50:]
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump({**res, "history": hist}, f, indent=1)
    os.replace(p + ".tmp", p)
    c = res["counts"]
    same = ("Every saved file still has the size it was saved with (a quick check: contents were not read)."
            if res.get("quick") else "Every saved file still matches the checksum written when it was read.")
    L = ["# Library health check", "", f"_{res['date']}_", "",
         ("> [!TIP]\n> " + same if not bad else
          f"> [!WARNING]\n> **{len(bad)} disc folder(s) have files that changed or went missing since they were saved.**"),
         "", "| Result | Files |", "|---|---|", f"| Unchanged | {c['ok']:,} |", f"| Changed (different contents) | {c['changed']:,} |",
         f"| Different size | {c['size']:,} |", f"| Missing | {c['missing']:,} |",
         f"| Could not be checked | {c.get('unreadable', 0):,} |", "",
         f"{res['checked']} disc folder(s) checked, {res['bytes'] / 1e9:.1f} GB {'on record' if res.get('quick') else 'read'}."]
    L += _read_section(res, partial, unclear)
    if bad:
        L += ["", "## Damaged discs", ""]
        for x in bad:
            L.append(f"### `{x['dir']}`" + (" (recovery files: can be repaired)" if x.get("recovery") else ""))
            L += [f"- `{r['name']}`: {'could not be checked' if r['state'] == 'unreadable' else r['state']}" for r in x["files"] if r["state"] != "ok"]
            L.append("")
        L += ["## What to do", ""]
        if any(x.get("recovery") for x in bad):
            L += ["**First:** discs marked *recovery files* can be repaired right here: **Library > Repair from recovery "
                  "files** (or `cdarchive.py health --repair`). Each repaired file must match its SHA-256 again.", ""]
        L += ["1. **Restore the folder from your backup** (a second drive or cloud copy), then run the check again.",
              "2. No backup? **Read the disc again** into a new copy (Library: delete the damaged copy first), or use "
              "**Repair** for a disc redump.org knows.",
              "3. Keep two copies on two different drives from now on (the 3-2-1 rule: 3 copies, 2 kinds of storage, "
              "1 somewhere else)."]
    L += ["", "## History", "", "| Date | Discs checked | Damaged |", "|---|---|---|"]
    L += [f"| {h['date']} | {h['checked']} | {h['damaged']} |" for h in reversed(hist)]
    # UTF-8 with a byte order mark: Notepad and Windows PowerShell then show a title like "Astérix" correctly instead of
    # guessing the old Windows code page. The report's own words stay plain ASCII.
    tmp = os.path.join(lib, REPORT_FILE + ".tmp")
    with open(tmp, "w", encoding="utf-8-sig", errors="replace") as f:
        f.write("\n".join(L) + "\n")
    os.replace(tmp, os.path.join(lib, REPORT_FILE))
    return res


READS = (("proven", "Proven: every file matched the disc's own sector checksums"),
         ("unverified", "Read without errors, not compared with the disc"),
         ("incomplete", "**Parts of the disc could not be read or proven**"),
         ("invalid", "**The record of the read is damaged**"),
         ("download", "Downloaded, never read from a disc here"),
         ("not_recorded", "Nothing recorded (an older or added copy)"))


def _read_section(res, partial, unclear):
    """What the discs gave when they were read. Kept apart from the checksum result on purpose."""
    reads = res.get("reads") or {}
    L = ["", "## How completely the discs were read", "",
         "The checksums above only prove that the saved files have not changed since they were saved. They do not prove "
         "that a copy equals its disc. This table is what was written down when each disc was read.", "",
         "| When it was read | Discs |", "|---|---|"]
    L += [f"| {text} | {reads[k]:,} |" for k, text in READS if reads.get(k)]
    if partial:
        L += ["", "> [!WARNING]", f"> **{len(partial)} saved disc(s) are not proven complete**, even where every "
              "checksum matches. Keep the original discs.", ""]
        for x in partial:
            n, lost = x["read"]["unreadable_sectors"], x["read"]["not_copied"]
            what = "; ".join(([f"{n:,} sector(s) could not be read or proven"] if n else [])
                             + ([f"{lost} file(s) or folder(s) could not be copied"] if lost else []))
            L.append(f"- `{x['dir']}`: {what or 'saved with parts that could not be proven'}")
    if unclear:
        L += ["", "> [!WARNING]", f"> **For {len(unclear)} saved disc(s) the record of the read is damaged**, so it is not "
              "known whether the copy is complete. Keep the original discs.", ""]
        L += [f"- `{x['dir']}`: {x['read']['why']}" for x in unclear]
    return L


def last(lib, now=None):
    """{date, checked, damaged, due} of the last check, or {due: True} if there never was one."""
    try:
        js = json.load(open(os.path.join(lib, STATE_FILE), encoding="utf-8"))
    except (OSError, ValueError):
        return {"due": True, "never": True}
    now = now or datetime.datetime.now()
    try:
        age = (now - datetime.datetime.strptime(js["date"], "%Y-%m-%d %H:%M")).days
    except (KeyError, ValueError):
        age = DUE_DAYS
    return {"date": js.get("date"), "checked": js.get("checked", 0), "damaged": js.get("damaged", 0),
            "incomplete": js.get("incomplete", 0), "record_damaged": js.get("record_damaged", 0),
            "repairable": sum(1 for x in js.get("discs", []) if not x.get("ok") and x.get("recovery")),
            "bad": [x["dir"] for x in js.get("discs", []) if not x.get("ok")][:50], "age_days": age,
            "due": age >= DUE_DAYS}
