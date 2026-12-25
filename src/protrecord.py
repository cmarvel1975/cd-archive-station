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


def summary(r):
    """{names, markers, dpm, scanned, kept} for one disc's read result (read_result.json)."""
    r = r or {}
    prot = r.get("protection") or {}
    scan = r.get("protection_scan") or {}
    names = [prot["name"]] if prot.get("name") else []
    names += [x for x in scan.get("protections") or [] if x not in names]
    dpm = bool(prot.get("dpm")) or any(n.lower().startswith(DPM_NAMES) for n in names)
    return {"names": names, "markers": list(prot.get("markers") or [])[:12], "dpm": dpm,
            "scanned": bool(prot or scan.get("scanned")),
            "kept": (KEPT_DPM if dpm else KEPT) if names else ""}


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
           "| Game | Disc | Protection | Physical check | Found by |", "|---|---|---|---|---|"]
    for g, n, s in rows:
        how = ("marker files: " + ", ".join(s["markers"][:4])) if s["markers"] else ("ProtectionScan" if s["names"] else
                                                                                       "" if s["scanned"] else "not checked")
        out.append(f"| {g} | {n} | {', '.join(s['names']) or 'none found'} | {'yes' if s['dpm'] else ''} | {how} |")
    return "\n".join(out) + "\n"


def write(lib):
    """Write PROTECTION_REPORT.md into the library folder (the vault copies it with everything else)."""
    p = os.path.join(lib, "PROTECTION_REPORT.md")
    tmp = p + ".part"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(report(lib))
    os.replace(tmp, p)
    return p
