"""Read speed history for the drive report card, from what every deep read already keeps.

Each saved disc has read_result.json (the drive's name, the data track's sector count, how long the whole read took)
and read_log.jsonl, whose "first_pass_done" event says how long the first pass over every sector took and how many
weak (C2) sectors and drive errors it met. The first pass is the drive's real speed: later passes only re-read
damaged spots. So the history covers older reads too, and nothing new has to be stored.

Only clean reads count for the trend (no unreadable or weak sectors to speak of, no drive errors, no hangs): a
scratched disc reads slowly in any drive. A drive whose clean-disc speed falls well below its own earlier speed is
worth a look (a dirty lens, heat, a tired USB cable or power), and so is a drive that stopped answering lately.
"""
import json
import os
import statistics
import time

USER = 2048                  # bytes of data in a CD-ROM sector
ONE_X = 75 * USER            # 1x CD speed: 75 sectors a second
WEAK_LIMIT = 500             # more weak (C2) sectors than this in the first pass: the disc slowed the read
MIN_SECTORS = 100000         # about 200 MB: a short disc only uses the slow inner rings, and spin-up weighs more
SLOW = 0.6                   # recent clean speed below 60% of the drive's earlier speed: warn (discs differ, so not tighter)
HANG_WORDS = ("not answering", "stopped answering")


def _drive_name(d):
    return " ".join(x for x in (str((d or {}).get("vendor") or "").strip(), str((d or {}).get("product") or "").strip()) if x)


def entry(package, disc, result, first_pass):
    """One read: {package, disc, drive, t, seconds, first_pass_s, sectors, mbps, x, weak, errors, hangs, clean}, or None
    when the read left nothing to measure."""
    if not isinstance(result, dict):
        return None
    tracks = [t for t in result.get("tracks") or [] if isinstance(t, dict) and t.get("kind") == "data"]
    sectors = int(tracks[0].get("sectors") or 0) if tracks else 0
    fp = first_pass if isinstance(first_pass, dict) else {}
    secs = float(fp.get("seconds") or result.get("seconds") or 0)
    if sectors <= 0 or secs <= 0:
        return None
    errs = fp.get("scsi_errors") if isinstance(fp.get("scsi_errors"), dict) else {}
    hangs = sum(int(n or 0) for k, n in errs.items() if any(w in str(k).lower() for w in HANG_WORDS))
    hard = sum(int(n or 0) for k, n in errs.items() if "unrecovered" in str(k).lower())
    weak = int(fp.get("c2_sectors") or 0)
    bad = int(result.get("bad_sectors") or 0)
    mbps = sectors * USER / secs / 1048576
    return {"package": package, "disc": int(disc), "drive": _drive_name(result.get("drive")), "t": fp.get("t"),
            "seconds": float(result.get("seconds") or secs), "first_pass_s": secs if fp else None, "sectors": sectors,
            "mbps": mbps, "x": sectors * USER / secs / ONE_X, "weak": weak, "bad": bad, "errors": sum(int(n or 0) for n in errs.values()),
            "hangs": hangs,
            "clean": bool(fp) and hangs == 0 and hard == 0 and bad == 0 and weak <= WEAK_LIMIT and sectors >= MIN_SECTORS}


def _first_pass(path):
    """The last first_pass_done event in a read log (a resumed read writes one per attempt)."""
    last = None
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if "first_pass_done" in line:
                    try:
                        ev = json.loads(line)
                    except ValueError:
                        continue
                    if ev.get("event") == "first_pass_done":
                        last = ev
    except OSError:
        return None
    return last


def scan(root, inquiry):
    """Every saved deep read under root (<root>/<game>/Disc_NN) made by the drive `inquiry` names, oldest first."""
    want = _drive_name(inquiry).lower()
    out = []
    try:
        games = sorted(os.listdir(root))
    except OSError:
        return out
    for g in games:
        gd = os.path.join(root, g)
        if g.startswith((".", "_")) or not os.path.isdir(gd):
            continue
        for dn in sorted(os.listdir(gd)):
            if not dn.startswith("Disc_") or not dn[5:].isdigit():
                continue
            dd = os.path.join(gd, dn)
            try:
                res = json.load(open(os.path.join(dd, "read_result.json"), encoding="utf-8"))
            except (OSError, ValueError):
                continue
            e = entry(g, int(dn[5:]), res, _first_pass(os.path.join(dd, "read_log.jsonl")))
            if not e or (want and e["drive"].lower() != want):
                continue
            if e["t"] is None:
                try:
                    e["t"] = os.path.getmtime(os.path.join(dd, "read_result.json"))
                except OSError:
                    e["t"] = 0
            out.append(e)
    out.sort(key=lambda e: e["t"] or 0)
    return out


def _dur(s):
    s = int(round(s or 0))
    if s < 60:
        return f"{s} s"
    h, m = divmod(s // 60, 60)
    return f"{h} h {m:02d} min" if h else f"{m} min"


def _name(e):
    return f"{e['package'].replace('_', ' ')} disc {e['disc']}"


def card_lines(entries):
    """Lines for the drive card ([(ok|warn|info, text)]): the clean-disc speed and its trend, recent hangs, last read."""
    if not entries:
        return [("info", "Read speed history: no disc read with this drive yet")]
    es = sorted(entries, key=lambda e: e["t"] or 0)
    clean = [e for e in es if e["clean"]]
    lines = []
    if len(clean) >= 4:
        recent = statistics.median(e["mbps"] for e in clean[-2:])
        before = statistics.median(e["mbps"] for e in clean[-8:-2])
        if recent < SLOW * before:
            lines.append(("warn", f"Clean discs now read at {recent:.1f} MB/s in the first pass, down from {before:.1f} MB/s: "
                                  "clean the drive's lens (a lens-cleaning disc) and the discs, give it air to cool, "
                                  "and for a USB drive try another port or cable"))
        else:
            lines.append(("ok", f"Read speed steady: clean discs read at about {statistics.median(e['mbps'] for e in clean[-8:]):.1f} MB/s "
                                f"({statistics.median(e['x'] for e in clean[-8:]):.0f}x) in the first pass, over the last "
                                f"{min(len(clean), 8)} clean discs"))
    elif clean:
        lines.append(("info", f"Read speed: about {statistics.median(e['mbps'] for e in clean):.1f} MB/s in the first pass on "
                              f"{len(clean)} clean disc{'s' if len(clean) != 1 else ''} so far (a trend shows from 4)"))
    else:
        lines.append(("info", "Read speed: no clean disc read yet with this drive (damaged discs read slowly in any drive)"))
    hung = [e for e in es[-5:] if e["hangs"]]
    if hung:
        lines.append(("warn", f"The drive stopped answering during {len(hung)} of the last {min(len(es), 5)} reads ("
                              + ", ".join(_name(e) for e in hung) + "): keep it cool, and plug a USB drive straight into "
                              "the PC (no hub) with USB selective suspend off"))
    last = es[-1]
    when = time.strftime("%Y-%m-%d", time.localtime(last["t"])) if last["t"] else "earlier"
    lines.append(("info", f"Last read: {_name(last)} on {when}, first pass {_dur(last['first_pass_s'] or last['seconds'])} "
                          f"({last['mbps']:.1f} MB/s"
                          + (f", {last['weak']:,} weak sectors" if last["weak"] else "")
                          + f"), whole read {_dur(last['seconds'])}"
                          + (f", {last['bad']:,} sectors still unreadable" if last["bad"] else "")))
    return lines
