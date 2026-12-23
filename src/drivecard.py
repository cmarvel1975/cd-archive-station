"""Drive report card: what this CD/DVD drive can prove, in plain words.

Looked up, not guessed: the drive's own name and firmware (SCSI INQUIRY) against redump.info's drive list
(which drives it accepts for new reference dumps and for verifications), and against AccurateRip's table of
drive read offsets (the number of audio samples a drive reads early or late, measured by thousands of people).
Then the drive's own capability page: C2 error pointers and accurate audio streaming.

Tiers
* archive  : redump.info accepts new dumps from this drive (with the firmware it names).
* verify   : redump.info accepts verifications from it.
* exact    : it reads raw sectors, so a disc redump.info lists can be proven bit-identical; it can't make a new
             reference dump (redump.info doesn't list the model).
* limited  : it won't read raw sectors: copies can be made but not proven against redump.info.
The card never suggests changing firmware: it only says what redump.info asks for.
"""
import json
import os
import re
import time

# redump.info "Optical Disc Drive Compatibility: CD" (fetched 2026-12-15): (model names, firmware it asks for)
REDUMP_NEW = [
    (["Premium", "Premium-U", "PX-W5232TA"], "1.07"), (["Premium2", "Premium2U"], "1.03"),
    (["PX-704A"], "1.11"), (["PX-708A", "PX-708UF"], "1.12"), (["PX-708A2", "PX-708UF2"], "1.09"),
    (["PX-712A", "PX-712SA", "PX-712UF"], "1.09"), (["PX-714A"], "1.09"), (["PX-716A", "PX-716SA", "PX-716UF"], "1.11"),
    (["PX-716AL", "PX-716UFL"], "1.02"), (["PX-755A", "PX-755SA", "PX-755UF"], "1.08"),
    (["PX-760A", "PX-760SA", "PX-760AUF"], "1.07"), (["PX-W4012A", "PX-W4012TA", "PX-W4012U", "PX-W4012TU"], "1.07"),
    (["PX-W4012S", "PX-W4012TS"], "1.06"), (["PX-W4824A", "PX-W4824TA", "PX-W4824U", "PX-W4824TU"], "1.07"),
    (["PX-W5224A", "PX-W5224TA", "PX-W5224U", "PX-W5224TU"], "1.04"), (["840G"], "1.12"),
    (["BW-16D1HT", "BW-16D1HT PRO"], "3.02"),
]
REDUMP_VERIFY = [
    (["BW-12B1ST"], "1.03"), (["BRXL-PTV6U3"], "1.00"), (["DH8B2SHB"], "SHDQ"), (["BH40N"], "B7C6"), (["BD335e"], "YH23"),
    (["BD335i"], "QH21"), (["eHBU212"], "ZL06"), (["iHBS112"], "PL06"), (["iHBS212"], "HL05"), (["iHBS312"], "PL17"),
    (["BU40N"], "1.00"), (["BH16NS40"], "1.03"), (["BH16NS55"], "1.02"), (["BP50NB40"], "1.00"), (["BP55EB40"], "1.00"),
    (["WH14NS40"], "1.03"), (["DH-8B2SH"], "SD11"), (["DS-4E1S"], "EA2B"), (["PX-B950SA"], "1.04"), (["PX-B950UE"], "1.05"),
    (["PX-LB950SA"], "1.04"), (["PX-LB950UE"], "1.05"), (["BD-5300S"], "2.03"), (["BWU-500S"], "2.63"),
    (["BD-W512GSA"], "PT11"), (["TS-H353C"], "ZZ00"), (["SH-D163C"], "ZZ00"),
]
ACCURATERIP_URL = "http://www.accuraterip.com/driveoffsets.htm"
OFFSETS_MAX_AGE = 30 * 86400


def _n(s):
    return re.sub(r"[^A-Z0-9]", "", str(s or "").upper())


def _model_hit(product, names):
    """The longest model name in `names` that the drive's product string contains as a whole word."""
    p = " " + re.sub(r"[^A-Z0-9-]+", " ", str(product or "").upper()) + " "
    best = None
    for name in names:
        key = re.sub(r"[^A-Z0-9-]+", " ", name.upper()).strip()
        if f" {key} " in p and (best is None or len(key) > len(best)):
            best = key
    return best


def redump_status(vendor, product, firmware):
    """("new" | "verify" | None, firmware redump.info asks for, firmware matches)."""
    for tier, table in (("new", REDUMP_NEW), ("verify", REDUMP_VERIFY)):
        hits = [(_model_hit(product, names), fw) for names, fw in table]
        hits = [h for h in hits if h[0]]
        if hits:
            name, fw = max(hits, key=lambda h: len(h[0]))
            if name in ("PREMIUM", "PREMIUM2") and "PLEXTOR" not in _n(vendor) + _n(product):
                continue
            return tier, fw, _n(firmware) == _n(fw)
    return None, None, None


def parse_accuraterip(html):
    """{normalized 'VENDOR PRODUCT': (offset, submissions, agree %)} from AccurateRip's drive offset page."""
    out = {}
    cell = r'<td[^>]*>\s*<font[^>]*>\s*([^<]*?)\s*</font>\s*</td>'
    for m in re.finditer(cell + r"\s*" + cell + r"\s*" + cell + r"\s*" + cell, html, re.I):
        name, off, subs, agree = m.groups()
        if not re.fullmatch(r"[+-]?\d+", off.strip()):
            continue
        vendor, _, product = name.partition(" - ")
        key = _n(vendor) + "|" + _n(product)
        a = re.sub(r"[^\d]", "", agree)
        out[key] = (int(off), int(re.sub(r"[^\d]", "", subs) or 0), int(a) if a else None)
    return out


def lookup_offset(table, vendor, product):
    if not table:
        return None
    hit = table.get(_n(vendor) + "|" + _n(product))
    if hit:
        return hit
    p = _n(product)                                # same model sold under another brand (e.g. 'hp - DVDRAM GT50N')
    same = sorted((v for k, v in table.items() if k.partition("|")[2] == p), key=lambda v: -v[1])
    return same[0] if same else None


def load_offsets(state_dir, fetch=None, now=None):
    """AccurateRip's table, kept for a month in the settings folder. `fetch(url) -> bytes` downloads it."""
    path = os.path.join(state_dir, "accuraterip_offsets.json")
    now = now or time.time()
    try:
        js = json.load(open(path, encoding="utf-8"))
        if now - js.get("fetched", 0) < OFFSETS_MAX_AGE or not fetch:
            return {k: tuple(v) for k, v in js["drives"].items()}
    except (OSError, ValueError, KeyError):
        if not fetch:
            return {}
    try:
        table = parse_accuraterip(fetch(ACCURATERIP_URL).decode("latin-1"))
    except Exception:                               # noqa: BLE001  offline: the card just shows no offset
        return {}
    if len(table) > 100:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"fetched": now, "drives": table}, f)
        os.replace(tmp, path)
    return table


def card(inq, caps, offsets=None, raw_ok=True, bus=None, usb_suspend=None, history=None):
    """The report card for one drive: {tier, headline, lines: [(ok|warn|info, text)], offset}, plus fix="usb_suspend"
    when Windows may cut a USB drive's power between commands (bus: how the drive is connected; usb_suspend: the
    power plan's {"ac", "dc"} setting; history: the read-speed lines from drivehist.card_lines)."""
    vendor, product, fw = inq.get("vendor", ""), inq.get("product", ""), inq.get("firmware", "")
    tier, want_fw, fw_ok = redump_status(vendor, product, fw)
    lines = []
    if tier == "new":
        head = "Archive-grade: redump.info accepts new reference dumps from this drive"
        lines.append(("ok" if fw_ok else "warn", f"redump.info asks for firmware {want_fw}; this drive has {fw or 'unknown'}"
                      + ("" if fw_ok else " (its dumps are still good copies)")))
    elif tier == "verify":
        head = "Very good: redump.info accepts verifications from this drive"
        lines.append(("ok" if fw_ok else "warn", f"redump.info asks for firmware {want_fw}; this drive has {fw or 'unknown'}"))
    elif raw_ok:
        tier = "exact"
        head = "Good: proves exact copies of discs redump.info already lists"
        lines.append(("info", "redump.info doesn't list this model, so it can't make new reference dumps for them"))
    else:
        tier = "limited"
        head = "Limited: copies can be made, but not proven bit-identical"
        lines.append(("warn", "it doesn't answer raw sector reads (READ CD)"))
    if caps:
        lines.append(("ok" if caps.get("c2_pointers") else "warn",
                      "C2 error pointers: yes (damaged sectors are pointed out by the drive itself)" if caps.get("c2_pointers")
                      else "No C2 error pointers: damage is found by each sector's own checksum instead (slower re-reads)"))
        if caps.get("cdda") or caps.get("cdda_accurate"):
            lines.append(("ok" if caps.get("cdda_accurate") else "info", "Music tracks: accurate stream" if caps.get("cdda_accurate")
                          else "Music tracks: readable, without accurate stream (each track is checked twice)"))
        if caps.get("max_kbs"):
            lines.append(("info", f"Fastest CD reading: about {caps['max_kbs'] / 176.4:.0f}x"))
        if caps.get("buffer_kb"):
            lines.append(("info", f"Read cache: {caps['buffer_kb']:,} KB (music is re-read only after the cache is flushed, "
                          "so the second pass comes from the disc)"))
        rr = caps.get("retries")
        if rr:
            lines.append(("ok" if rr["changeable"] else "info",
                          f"Read retries: {rr['default']} by default; "
                          + ("lowered inside copy-protection areas only (saves time on drives that honour it; "
                              "a GT50N still spends about 11 s on each protected sector)"
                             if rr["changeable"] else "fixed by the drive (copy-protection areas read at its own pace)")))
        if "subq" in caps:
            lines.append(("ok" if caps["subq"] else "warn",
                          "Subchannel Q: readable (song gaps, hidden track before track 1 and pre-emphasis are measured)"
                          if caps["subq"] else "Subchannel Q: not answered with this disc (music is cut at the TOC's track starts)"))
    off = lookup_offset(offsets, vendor, product)
    if off:
        lines.append(("ok", f"Read offset {off[0]:+d} samples (AccurateRip: {off[1]:,} people"
                      + (f", {off[2]}% agree" if off[2] is not None else "") + "); music tracks are corrected by it"))
    elif offsets:
        lines.append(("info", "Not in AccurateRip's offset list: music tracks are matched to redump.info's offset instead"))
    fix = None
    if bus == "usb" and usb_suspend is not None:
        if usb_suspend.get("ac") or usb_suspend.get("dc"):
            fix = "usb_suspend"
            lines.append(("warn", "USB selective suspend is on (Windows power plan): Windows may cut this USB drive's "
                          "power when it looks idle, and the drive then has to spin up again between commands. Long "
                          "reads of damaged discs are where USB drives stop answering, so turning it off is safer"))
        else:
            lines.append(("ok", "USB selective suspend: off (Windows keeps the USB drive powered during long reads)"))
    lines.extend(history or [])
    if tier in ("exact", "limited"):
        lines.append(("info", "Copy-protected discs (SafeDisc) read fine, but proving their protection signature needs a "
                      "drive that reads data as audio (most Plextor drives, the ASUS BW-16D1HT)"))
    out = {"tier": tier, "headline": head, "lines": lines, "offset": off[0] if off else None,
           "drive": f"{vendor} {product}".strip(), "firmware": fw}
    if fix:
        out["fix"] = fix
    return out
