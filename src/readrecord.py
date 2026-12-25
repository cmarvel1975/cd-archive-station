"""What a movie disc gave when it was copied: recovery-manifest.json, and one plain answer per saved disc.

Two different questions, never mixed up:
* Has the saved file changed since it was saved? A checksum answers that (fixity.py).
* Did the disc give every byte when it was read? Only the read itself knows, so it is written down then.

A matching checksum says nothing about the second question: a file with blanks in place of unreadable sectors has a
perfectly good checksum too. movies.py writes the manifest right after the copy; fixity.py reads it back.
"""
import json
import ntpath
import os
import re

NAME = "recovery-manifest.json"
SCHEMA = 1
SECTOR = 2048
MAX_RANGES = 5000                     # per file, so a ruined disc can't make a manifest of a gigabyte
READ_ERRORS = "COMPLETED_WITH_READ_ERRORS"
UNVERIFIED = "COPIED_UNVERIFIED"
NOTE = ("Unreadable ranges were filled with zeros: they are stand-ins, not data from the disc. The checksums describe "
        "the saved files. They show whether a file changed later, not that it equals the disc.")
PROVEN = ("VERIFIED", "FILES_VERIFIED", "PROTECTED")      # disc images whose sectors' own checksums were proven


class Invalid(ValueError):
    """The manifest is there but can't be trusted (cut off, edited, or its numbers don't add up)."""


def safe_name(name):
    """True for a plain relative path that stays inside the disc's folder."""
    n = str(name).replace("\\", "/")
    drive, rest = ntpath.splitdrive(n)                 # "1: intro.mpg" is a fine name on Linux, "C:/x" nowhere
    return (bool(n) and "\0" not in n and not n.startswith("/") and ".." not in n.split("/")
            and not (drive and (os.name == "nt" or rest.startswith("/"))))


def write_atomic(path, text):
    """Write a small text file so that a crash leaves the old one or the new one, never half of one."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n", errors="surrogateescape") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def build(files, not_copied=(), unlisted=(), **about):
    """The manifest for these file records ({path, bytes, unreadable_sectors, unreadable_ranges, ...})."""
    rows = []
    for f in files:
        r = dict(f)
        ranges = r.get("unreadable_ranges") or []
        r["unreadable_ranges"] = ranges[:MAX_RANGES]
        if len(ranges) > MAX_RANGES:
            r["unreadable_ranges_left_out"] = len(ranges) - MAX_RANGES     # all of them are in recovery.jsonl
        rows.append(r)
    bad = sum(r["unreadable_sectors"] for r in rows)
    return {"schema_version": SCHEMA, "status": READ_ERRORS if bad or not_copied or unlisted else UNVERIFIED,
            "source_equivalence_verified": False, **about, "unreadable_sector_count": bad, "files": rows,
            "not_copied": list(not_copied), "unlisted_folders": list(unlisted), "note": NOTE}


def write(ddir, manifest):
    check(manifest)
    write_atomic(os.path.join(ddir, NAME), json.dumps(manifest, indent=1) + "\n")


def _count(v, what):
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        raise Invalid(f"{what} is not a count")
    return v


def check(m):
    """Raise Invalid unless the manifest is complete and agrees with itself."""
    if not isinstance(m, dict):
        raise Invalid("not a recovery manifest")
    if m.get("schema_version") != SCHEMA or isinstance(m.get("schema_version"), bool):
        raise Invalid("unknown manifest version")
    if m.get("source_equivalence_verified") is not False:
        raise Invalid("claims the copy was proven equal to the disc, which a copy never checks")
    if m.get("status") not in (READ_ERRORS, UNVERIFIED):
        raise Invalid("unknown status")
    lists = [m.get(k) for k in ("files", "not_copied", "unlisted_folders")]
    if not all(isinstance(x, list) for x in lists):
        raise Invalid("a list is missing")
    total = 0
    for f in m["files"]:
        if not isinstance(f, dict) or not isinstance(f.get("path"), str) or not safe_name(f["path"]):
            raise Invalid("a file record has no usable path")
        bad, size = _count(f.get("unreadable_sectors"), "unreadable_sectors"), _count(f.get("bytes"), "bytes")
        if bad > (size + SECTOR - 1) // SECTOR:
            raise Invalid(f"{f['path']}: more unreadable sectors than the file has")
        if "sha256" in f and not (isinstance(f["sha256"], str) and re.fullmatch(r"[0-9a-f]{64}", f["sha256"])):
            raise Invalid(f"{f['path']}: not a SHA-256")
        total += bad
    if total != _count(m.get("unreadable_sector_count"), "unreadable_sector_count"):
        raise Invalid("the files' unreadable sectors don't add up to the total")
    if (m["status"] == READ_ERRORS) != bool(total or m["not_copied"] or m["unlisted_folders"]):
        raise Invalid("the status doesn't match the recorded read errors")
    return m


def _json(path):
    """The JSON object in a file; None when there is no such file. Raises Invalid when it can't be read."""
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError) as e:
        raise Invalid(f"{os.path.basename(path)} can't be read: {e}") from e
    if not isinstance(d, dict):
        raise Invalid(f"{os.path.basename(path)} is not a record")
    return d


def load(ddir):
    """The disc folder's manifest, checked. None when it has none (saved before this record existed)."""
    m = _json(os.path.join(ddir, NAME))
    return None if m is None else check(m)


def describe(ddir):
    """How complete the read behind a saved disc was: {state, recorded, unreadable_sectors, not_copied, why}.

    state is "incomplete" (parts of the disc could not be read), "unverified" (read without an error, not compared with
    the disc), "proven" (a disc image whose sectors carry checksums that matched), "download" (never read from a disc
    here), "not_recorded" (nothing was written down, e.g. an old or added copy) or "invalid" (a damaged record)."""
    out = {"state": "not_recorded", "recorded": "", "unreadable_sectors": 0, "not_copied": 0, "why": ""}
    try:
        m, movie = load(ddir), _json(os.path.join(ddir, "movie.json"))
        if m:
            out.update(recorded=m["status"], unreadable_sectors=m["unreadable_sector_count"],
                       not_copied=len(m["not_copied"]) + len(m["unlisted_folders"]))
        if movie:
            bad = _count(movie.get("unreadable_sectors", 0), "movie.json: unreadable_sectors")
            if movie.get("recovery_manifest") and not m:
                raise Invalid(f"{NAME} is missing")
            if m and bad != out["unreadable_sectors"]:
                raise Invalid(f"movie.json and {NAME} disagree about the unreadable sectors")
            status = str(movie.get("integrity_status") or "")
            out.update(recorded=status or out["recorded"], unreadable_sectors=bad)
            if status == "DOWNLOADED":
                return {**out, "state": "download"}
            if not m and status in ("", "NOT_RECORDED") and not bad:
                return out
        if m or movie:
            errors = out["unreadable_sectors"] or out["not_copied"] or out["recorded"] not in ("", UNVERIFIED)
            return {**out, "state": "incomplete" if errors else "unverified"}
        for name in ("read_result.json", "standard_read.json"):
            r = _json(os.path.join(ddir, name))
            if r is None:
                continue
            status, bad = str(r.get("status") or ""), r.get("bad_sectors")
            bad = bad if isinstance(bad, int) and not isinstance(bad, bool) and bad > 0 else 0
            state = "proven" if status in PROVEN else "incomplete" if status or bad else "not_recorded"
            return {**out, "state": state, "recorded": status, "unreadable_sectors": bad}
        return out
    except Invalid as e:
        return {**out, "state": "invalid", "why": str(e)}
