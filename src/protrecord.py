"""Copy protection on each saved disc, recorded where it can be seen (owner, 12-25: protected discs go into the
vault "near exact").

The app never removes or defeats copy protection. A disc image keeps every byte of the disc, the protection's own
sectors included (unreadable ones are stored the way redump.org stores them). Schemes that also check where
sectors physically sit on the disc (SecuROM and StarForce "data position measurement") can't be kept by any image
file: for those, the record says to keep the original disc too.
"""
import json
import os

DPM_NAMES = ("securom", "starforce")

KEPT = ("Kept as on the disc: the image holds every byte, the protection's own sectors included, with nothing "
        "removed or changed.")
KEPT_DPM = (KEPT[:-1] + ". This protection also checks where sectors physically sit on the disc, which no image "
            "file can hold, so the game's own disc check will not pass from the image: keep the original disc too.")


UNFINISHED = ("The read reached its time limit inside the protection area: {left:,} of its {total:,} sectors were "
              "never read and are only stand-ins. Put this disc in the drive and press Finish the protection area "
              "to read the rest (one to two hours), so the image is as exact as this drive can make it.")


def area_complete(r):
    """True when the read went through the whole protection area (same rule as deepread.area_complete)."""
    prot = r.get("protection") or {}
    if "complete" in prot:
        return bool(prot["complete"])
    return not any("copy protection area" in n and "time limit" in n for n in r.get("notes") or [])


def summary(r):
    """{names, markers, dpm, scanned, kept, area} for one disc's read result (read_result.json). area is None
    for a disc with no protection area, else {sectors, read, unreadable, not_read, complete}."""
    r = r or {}
    prot = r.get("protection") or {}
    scan = r.get("protection_scan") or {}
    names = [prot["name"]] if prot.get("name") else []
    names += [x for x in scan.get("protections") or [] if x not in names]
    dpm = bool(prot.get("dpm")) or any(n.lower().startswith(DPM_NAMES) for n in names)
    area = None
    if prot.get("areas") and prot.get("sectors"):
        area = {k: int(prot.get(k) or 0) for k in ("sectors", "read", "unreadable", "not_read")}
        area["complete"] = area_complete(r)
    kept = (KEPT_DPM if dpm else KEPT) if names else ""
    if area and not area["complete"]:
        kept = UNFINISHED.format(left=area["not_read"], total=area["sectors"])
    return {"names": names, "markers": list(prot.get("markers") or [])[:12], "dpm": dpm,
            "scanned": bool(prot or scan.get("scanned")), "kept": kept, "area": area}


def area_text(area):
    if not area:
        return ""
    if not area["complete"]:
        return f"{area['read'] + area['unreadable']:,} of {area['sectors']:,} read (time limit)"
    return f"all {area['sectors']:,} read ({area['unreadable'] + area['not_read']:,} unreadable on purpose)"


def _read(ddir):
    for name in ("read_result.json", "standard_read.json"):
        try:
            with open(os.path.join(ddir, name), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            continue
    return None


def discs(lib):
    """(game folder, disc number, summary) for every saved disc in the library's original copies."""
    root = os.path.join(lib, "original")
    try:
        games = sorted(os.listdir(root), key=str.lower)
    except OSError:
        return
    for g in games:
        gd = os.path.join(root, g)
        if g.startswith((".", "_")) or not os.path.isdir(gd):
            continue
        for d in sorted(os.listdir(gd)):
            if d.startswith("Disc_") and d[5:].isdigit():
                r = _read(os.path.join(gd, d))
                if r is not None:
                    yield g, int(d[5:]), summary(r)


def report(lib):
    rows = list(discs(lib))
    prot = [x for x in rows if x[2]["names"]]
    out = ["# Copy protection on our discs", "",
           f"{len(prot)} of {len(rows)} discs carry copy protection that CD Archive Station recognised.", "",
           "Every image keeps the disc exactly as it is, protection included: nothing is removed, cracked or decrypted. "
           "Discs marked **physical check** also measure where sectors sit on the disc; no image file can hold "
           "that, so keep those original discs as well.", "",
           "| Game | Disc | Protection | Physical check | Protection area | Found by |", "|---|---|---|---|---|---|"]
    for g, n, s in rows:
        how = ("marker files: " + ", ".join(s["markers"][:4])) if s["markers"] else ("ProtectionScan" if s["names"] else
                                                                                       "" if s["scanned"] else "not checked")
        out.append(f"| {g} | {n} | {', '.join(s['names']) or 'none found'} | {'yes' if s['dpm'] else ''} | "
                   f"{area_text(s.get('area'))} | {how} |")
    left = [f"{g} disc {n}" for g, n, s in rows if s.get("area") and not s["area"]["complete"]]
    if left:
        out += ["", "Not read to the end yet (the read's time limit stopped inside the protection area): "
                + ", ".join(left) + ". Put each disc in and press Finish the protection area on its page."]
    return "\n".join(out) + "\n"


def write(lib):
    """Write PROTECTION_REPORT.md into the library folder (the vault copies it with everything else)."""
    p = os.path.join(lib, "PROTECTION_REPORT.md")
    tmp = p + ".part"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(report(lib))
    os.replace(tmp, p)
    return p
