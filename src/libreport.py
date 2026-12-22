"""The Library as a list, for records away from the app: LIBRARY_REPORT.html (printable, one table per game) and
LIBRARY_LIST.csv (a spreadsheet, one row per disc) in the library folder. Built from the same data the Library page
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
           "Unreadable sectors", "redump.org name", "Repaired copy", "Image format", "SHA-256"]
HTML_NAME, CSV_NAME = "LIBRARY_REPORT.html", "LIBRARY_LIST.csv"
OK = ("VERIFIED", "FILES_VERIFIED")


def game_status(p):
    """The game's badge, as the Library page works it out (pkgStatus in the page)."""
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


def rows(lib):
    out = []
    for p in lib:
        discs = p.get("discs") or []
        fixed = "yes" if "fixed" in (p.get("copies") or []) else ""
        if not discs:
            exp = int(p.get("expected") or 0)
            out.append({"Game": p.get("title") or p["package"], "Folder": p["package"], "Disc": "",
                        "Status": f"No disc saved yet (0 of {exp})" if exp else "No disc saved yet"})
            continue
        for d in sorted(discs, key=lambda d: int(d.get("disc_number") or 0)):
            out.append({"Game": p.get("title") or p["package"], "Folder": p["package"], "Disc": d.get("disc_number", ""),
                        "Status": words(d.get("verification_status")), "Disc label": d.get("volume_label", ""),
                        "Kind": d.get("disc_kind", ""), "Saved on": d.get("imaging_date", ""),
                        "Size (bytes)": d.get("image_size_bytes", ""), "Unreadable sectors": d.get("read_errors", ""),
                        "redump.org name": d.get("redump", ""), "Repaired copy": fixed,
                        "Image format": d.get("image_format", ""), "SHA-256": d.get("sha256", "")})
    return out


def _size(n):
    n = float(n or 0)
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024


def report_html(lib, now):
    e = html.escape
    discs = sum(len(p.get("discs") or []) for p in lib)
    size = sum(int(p.get("size") or 0) for p in lib)
    attention = [p for p in lib if game_status(p) in ("FAILED", "COMPLETED_WITH_ERRORS")]
    missing = [p for p in lib if int(p.get("expected") or 0) > len(p.get("discs") or [])]
    head = ("Disc", "Status", "Disc label", "Kind", "Saved on", "Size", "Unreadable sectors", "redump.org name")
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
            for d in sorted(p["discs"], key=lambda d: int(d.get("disc_number") or 0)):
                bad = d.get("verification_status") in ("FAILED", "COMPLETED_WITH_ERRORS")
                parts.append("<tr>" + "".join(f"<td{c}>{e(str(v))}</td>" for c, v in (
                    ("", d.get("disc_number", "")), (' class="warn"' if bad else "", words(d.get("verification_status"))),
                    ("", d.get("volume_label", "")), ("", d.get("disc_kind", "")), ("", d.get("imaging_date", "")),
                    ("", _size(d.get("image_size_bytes")) if d.get("image_size_bytes") else ""),
                    ("", d.get("read_errors", "")), ("", d.get("redump", "")))) + "</tr>")
                if d.get("sha256"):
                    parts.append(f"<tr><td></td><td colspan=\"7\" class=\"mono\">SHA-256 {e(d['sha256'])}</td></tr>")
            parts.append("</table>")
        parts.append("</section>")
    parts.append("</body></html>\n")
    return "".join(parts)


def _write(path, text, encoding):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding=encoding, newline="") as f:
        f.write(text)
    os.replace(tmp, path)


def export(lib, folder, now):
    """Write LIBRARY_REPORT.html and LIBRARY_LIST.csv into `folder`. Returns their names and the counts."""
    buf = io.StringIO()
    w = csv.DictWriter(buf, COLUMNS, extrasaction="ignore")
    w.writeheader()
    for r in rows(lib):
        w.writerow({k: _cell(r.get(k, "")) for k in COLUMNS})
    _write(os.path.join(folder, CSV_NAME), buf.getvalue(), "utf-8-sig")       # BOM: Excel opens it as UTF-8
    _write(os.path.join(folder, HTML_NAME), report_html(lib, now), "utf-8")
    return {"html": HTML_NAME, "csv": CSV_NAME, "games": len(lib), "discs": sum(len(p.get("discs") or []) for p in lib)}
