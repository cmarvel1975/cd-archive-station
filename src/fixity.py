"""Library health check (fixity): find saved disc images that changed on disk since they were read.

Hard drives, USB sticks, SSDs left unpowered and cloud-sync tools can all damage a file silently ("bit rot"), and a
damaged master is only noticed years later when it is needed. Archives guard against it by re-checking every file
against the checksums written when it was made (the "fixity check" of the Library of Congress, NDSA and OAIS
practice). Every read here already writes <disc>.hashes.txt with each file's size and SHA-256; this module checks
the files against those lists, says which discs are damaged, and keeps a record of each check.
"""
import datetime
import hashlib
import json
import os

STATE_FILE = "library_health.json"
REPORT_FILE = "LIBRARY_HEALTH.md"
DUE_DAYS = 180                    # suggest a new check twice a year


def read_manifest(path):
    """{file name: (size, sha256)} from a .hashes.txt ('name | size | crc32 | md5 | sha1 | sha256')."""
    out = {}
    for line in open(path, encoding="utf-8", errors="replace"):
        if line.startswith("#") or "|" not in line:
            continue
        parts = [p.strip() for p in line.rstrip("\n").split("|")]
        if len(parts) >= 6 and parts[1].isdigit() and len(parts[5]) == 64:
            out[parts[0]] = (int(parts[1]), parts[5].lower())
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
        dirs[:] = [x for x in dirs if not x.startswith(".")]
        for f in sorted(files):
            if f.endswith(".hashes.txt"):
                yield os.path.join(d, f)


def check(roots, progress=None, quick=False):
    """Check every listed file under the library's copy folders. quick=True compares sizes only.
    Returns {"discs": [{dir, manifest, ok, files: [{name, state}]}], "counts": {...}}."""
    say = progress or (lambda m: None)
    found = [(r, m) for r in roots if os.path.isdir(r) for m in manifests(r)]
    total = 0
    for _, m in found:
        try:
            total += sum(s for s, _ in read_manifest(m).values())
        except OSError:
            pass
    done = [0, -1]

    def tick(n):
        done[0] += n
        pct = 100 * done[0] // total if total else 0
        if pct != done[1]:
            done[1] = pct
            say(f"Checking the library: {pct}% ({done[0] >> 20:,} of {total >> 20:,} MB)")

    discs, counts = [], {"ok": 0, "changed": 0, "missing": 0, "size": 0, "unlisted": 0}
    for root, m in found:
        d = os.path.dirname(m)
        try:
            listed = read_manifest(m)
        except OSError:
            continue
        rows = []
        for name, (size, want) in sorted(listed.items()):
            p = os.path.join(d, name)
            if not os.path.isfile(p):
                state = "missing"
            elif os.path.getsize(p) != size:
                state = "size"
            elif quick:
                state = "ok"
            else:
                state = "ok" if sha256(p, tick) == want else "changed"
            counts[state] += 1
            rows.append({"name": name, "state": state})
        # an archive (.zip) whose members are listed counts as present when the zip is there
        rows = [r for r in rows if not (r["state"] == "missing" and _in_zip(d))]
        discs.append({"dir": os.path.relpath(d, os.path.dirname(root)), "manifest": os.path.basename(m),
                      "ok": all(r["state"] == "ok" for r in rows), "files": rows, "recovery": _has_par2(d)})
    counts["missing"] = sum(1 for x in discs for r in x["files"] if r["state"] == "missing")
    return {"discs": discs, "counts": counts, "bytes": total}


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
    res = {**res, "date": now.strftime("%Y-%m-%d %H:%M"), "damaged": len(bad), "checked": len(res["discs"])}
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
    L = ["# Library health check", "", f"_{res['date']}_", "",
         ("> [!TIP]\n> Every saved file still matches the checksum written when it was read." if not bad else
          f"> [!WARNING]\n> **{len(bad)} disc folder(s) have files that changed or went missing since they were saved.**"),
         "", "| Result | Files |", "|---|---|", f"| Unchanged | {c['ok']:,} |", f"| Changed (different contents) | {c['changed']:,} |",
         f"| Different size | {c['size']:,} |", f"| Missing | {c['missing']:,} |", "",
         f"{res['checked']} disc folder(s) checked, {res['bytes'] / 1e9:.1f} GB read."]
    if bad:
        L += ["", "## Damaged discs", ""]
        for x in bad:
            L.append(f"### `{x['dir']}`" + (" (recovery files: can be repaired)" if x.get("recovery") else ""))
            L += [f"- `{r['name']}`: {r['state']}" for r in x["files"] if r["state"] != "ok"]
            L.append("")
        L += ["## What to do", ""]
        if any(x.get("recovery") for x in bad):
            L += ["**First:** discs marked *recovery files* can be repaired right here: **Library → 🛠️ Repair from recovery "
                  "files** (or `cdarchive.py health --repair`). Each repaired file must match its SHA-256 again.", ""]
        L += ["1. **Restore the folder from your backup** (a second drive or cloud copy), then run the check again.",
              "2. No backup? **Read the disc again** into a new copy (Library: delete the damaged copy first), or use "
              "**Repair** for a disc redump.org knows.",
              "3. Keep two copies on two different drives from now on (the 3-2-1 rule: 3 copies, 2 kinds of storage, "
              "1 somewhere else)."]
    L += ["", "## History", "", "| Date | Discs checked | Damaged |", "|---|---|---|"]
    L += [f"| {h['date']} | {h['checked']} | {h['damaged']} |" for h in reversed(hist)]
    open(os.path.join(lib, REPORT_FILE), "w", encoding="utf-8").write("\n".join(L) + "\n")
    return res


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
            "repairable": sum(1 for x in js.get("discs", []) if not x.get("ok") and x.get("recovery")),
            "bad": [x["dir"] for x in js.get("discs", []) if not x.get("ok")][:50], "age_days": age,
            "due": age >= DUE_DAYS}
