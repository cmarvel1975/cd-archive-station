"""The Library as a list, for records away from the app: LIBRARY_REPORT.html (printable, one table per game) and
LIBRARY_LIST.csv (a spreadsheet, one row per disc) in the library folder. Built from the same data the Disc Library page
shows; nothing in the library is changed. Both files are written whole (temporary file, then swapped in)."""
import csv
import html
import io
import os

STATUS = {"VERIFIED": "Verified", "FILES_VERIFIED": "Files verified", "REPAIRED": "Repaired",
          "PROTECTED": "Verified, copy-protected", "COMPLETED_WITH_ERRORS": "Saved with errors",
          "ERRORS": "Has errors", "IMPORTED": "Added, not in redump.org", "PARTIAL": "Partial", "FAILED": "Failed",
          "FILES_ONLY": "Files only"}
COLUMNS = ["Game", "Folder", "Disc", "Status", "Disc label", "Kind", "Saved on", "Size (bytes)",
           "Unreadable sectors", "redump.org name", "Repaired copy", "Copies", "Image format", "SHA-256"]
# What a disc can have in the library besides nothing: library folder -> plain words (order = how they're listed)
COPY_WORDS = (("original", "disc image"), ("fixed", "repaired copy"), ("patched", "patched copy"),
              ("files", "files taken out"), ("music", "music as FLAC"))
HTML_NAME, CSV_NAME = "LIBRARY_REPORT.html", "LIBRARY_LIST.csv"
OK = ("VERIFIED", "FILES_VERIFIED")


def game_status(p):
    """The game's badge, as the Disc Library page works it out (pkgStatus in the page)."""
    st = [d.get("verification_status") or "" for d in p.get("discs") or []]
    if not st:
        return "FILES_ONLY" if p.get("has_files") else ""
    if all(x in OK for x in st) and "fixed" in (p.get("copies") or []):
        return "REPAIRED"
    if all(x in OK or x == "PROTECTED" for x in st) and "PROTECTED" in st:
        return "PROTECTED"
    if all(x == "VERIFIED" for x in st):
        return "VERIFIED"
    if all(x in OK for x in st):
        return "FILES_VERIFIED"
    if all(x in OK or x in ("PROTECTED", "IMPORTED") for x in st):
        return "IMPORTED"
    return "FAILED" if "FAILED" in st else "COMPLETED_WITH_ERRORS"


def words(st):
    return STATUS.get(st, st or "")


def _cell(v):
    """A spreadsheet must not run a formula hidden in a game or disc name (CSV injection)."""
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


def copy_words(have):
    return "; ".join(w for c, w in COPY_WORDS if c in have)


def _num(d):
    try:
        return int(d.get("disc_number") or 0)
    except (TypeError, ValueError):
        return 0


def not_saved(p):
    """Why a disc of the set has no image: the set was closed without it, or it hasn't been read yet."""
    return "Not saved: the set was closed without it" if p.get("state") == "COMPLETE" else "Not saved yet"


def rows(lib, copies_of=None):
    """One row per disc of each game, saved or not. copies_of(package, disc number) lists the library folders that
    hold that disc (see COPY_WORDS); without it the repaired-copy column falls back to the game as a whole."""
    out = []
    for p in lib:
        discs = p.get("discs") or []
        game = {"Game": p.get("title") or p["package"], "Folder": p["package"]}
        exp = int(p.get("expected") or 0)
        if not discs:
            out.append(dict(game, Disc="", Status=f"No disc saved yet (0 of {exp})" if exp else "No disc saved yet"))
            continue
        saved = {_num(d): d for d in discs}
        for n in sorted(set(saved) | set(range(1, exp + 1))):
            d = saved.get(n)
            if d is None:
                out.append(dict(game, Disc=str(n), Status=not_saved(p)))
                continue
            have = copies_of(p["package"], n) if copies_of else None
            fixed = ("fixed" in have) if have is not None else ("fixed" in (p.get("copies") or []))
            out.append(dict(game, **{"Disc": d.get("disc_number", ""), "Status": words(d.get("verification_status")),
                        "Disc label": d.get("volume_label", ""), "Kind": d.get("disc_kind", ""),
                        "Saved on": d.get("imaging_date", ""), "Size (bytes)": d.get("image_size_bytes", ""),
                        "Unreadable sectors": d.get("read_errors", ""), "redump.org name": d.get("redump", ""),
                        "Repaired copy": "yes" if fixed else "", "Copies": copy_words(have or []),
                        "Image format": d.get("image_format", ""), "SHA-256": d.get("sha256", ""), "_saved": True}))
    return out


def _size(n):
    n = float(n or 0)
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024


def report_html(lib, now, copies_of=None):
    e = html.escape
    discs = sum(len(p.get("discs") or []) for p in lib)
    size = sum(int(p.get("size") or 0) for p in lib)
    attention = [p for p in lib if game_status(p) in ("FAILED", "COMPLETED_WITH_ERRORS")]
    missing = [p for p in lib if int(p.get("expected") or 0) > len(p.get("discs") or [])]
    head = ("Disc", "Status", "Disc label", "Kind", "Saved on", "Size", "Unreadable sectors", "redump.org name", "Copies")
    by_game = {}
    for r in rows(lib, copies_of):
        by_game.setdefault(r["Folder"], []).append(r)
    parts = [f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>CD Archive Station library</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{font:14px/1.45 system-ui,Segoe UI,sans-serif;margin:24px;color:#111}}h1{{font-size:22px;margin:0 0 4px}}
h2{{font-size:16px;margin:22px 0 6px}}table{{border-collapse:collapse;width:100%}}th,td{{border:1px solid #ccc;padding:4px 8px;
text-align:left;vertical-align:top}}th{{background:#f2f2f2}}.sum{{color:#444}}.warn{{color:#8a5300}}.mono{{font-family:Consolas,monospace;font-size:12px;word-break:break-all}}
section{{break-inside:avoid}}@media print{{body{{margin:0}}}}</style></head><body>
<h1>CD Archive Station library</h1>
<p class="sum">Made {e(now)}. {len(lib)} games, {discs} discs, {e(_size(size))}.
Needs attention: {len(attention)}. Sets missing discs: {len(missing)}.</p>"""]
    for p in lib:
        st = game_status(p)
        exp, have = int(p.get("expected") or 0), len(p.get("discs") or [])
        extra = f" · {have} of {exp} discs saved" if exp > have else ""
        parts.append(f"<section><h2>{e(p.get('title') or p['package'])}</h2><p class=\"sum\">Folder {e(p['package'])}"
                     f" · {e(words(st) or 'no disc yet')}{e(extra)}"
                     + (" · repaired copy kept next to the original" if "fixed" in (p.get("copies") or []) else "")
                     + "</p>")
        if p.get("discs"):
            parts.append("<table><tr>" + "".join(f"<th>{h}</th>" for h in head) + "</tr>")
            for r in by_game.get(p["package"], []):
                bad = not r.get("_saved") or r["Status"] in (words("FAILED"), words("COMPLETED_WITH_ERRORS"))
                size = r.get("Size (bytes)")
                parts.append("<tr>" + "".join(f"<td{c}>{e(str(v))}</td>" for c, v in (
                    ("", r["Disc"]), (' class="warn"' if bad else "", r["Status"]), ("", r.get("Disc label", "")),
                    ("", r.get("Kind", "")), ("", r.get("Saved on", "")), ("", _size(size) if size else ""),
                    ("", r.get("Unreadable sectors", "")), ("", r.get("redump.org name", "")),
                    ("", r.get("Copies", "")))) + "</tr>")
                if r.get("SHA-256"):
                    parts.append(f"<tr><td></td><td colspan=\"{len(head) - 1}\" class=\"mono\">SHA-256 {e(r['SHA-256'])}</td></tr>")
            parts.append("</table>")
        parts.append("</section>")
    parts.append("</body></html>\n")
    return "".join(parts)


def _write(path, text, encoding):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding=encoding, newline="") as f:
        f.write(text)
    os.replace(tmp, path)


def export(lib, folder, now, copies_of=None):
    """Write LIBRARY_REPORT.html and LIBRARY_LIST.csv into `folder`. Returns their names and the counts."""
    buf = io.StringIO()
    w = csv.DictWriter(buf, COLUMNS, extrasaction="ignore")
    w.writeheader()
    for r in rows(lib, copies_of):
        w.writerow({k: _cell(r.get(k, "")) for k in COLUMNS})
    _write(os.path.join(folder, CSV_NAME), buf.getvalue(), "utf-8-sig")       # BOM: Excel opens it as UTF-8
    _write(os.path.join(folder, HTML_NAME), report_html(lib, now, copies_of), "utf-8")
    return {"html": HTML_NAME, "csv": CSV_NAME, "games": len(lib), "discs": sum(len(p.get("discs") or []) for p in lib)}
