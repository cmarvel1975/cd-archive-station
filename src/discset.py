"""Guided disc sets: tell the station up front how many discs a game has, then it asks for each disc in turn,
reads it into the same game, ejects it, and closes the game after the last one.

Shared by the window (station_ui.py) and the command line (cdarchive.py set). Pure functions: no drive or
file access here, so both sides and the tests agree on what "the next disc" and "the wrong disc" mean.
"""
import re

LABEL_DISC = re.compile(r"(?:DISC|DISK|CD)[ _-]?(\d{1,2})(?!\d)", re.I)

# The prompt for every disc. Many USB drives (the station's LG GT50N too) can open the tray but not close it.
CLOSE_BY_HAND = "push the tray shut by hand (the drive can't close it by itself)"


def label_disc(label):
    """Disc number a CD label names ("MAFIA_CD2", "GAMES DISK 3"), or None."""
    m = LABEL_DISC.search(label or "")
    return int(m.group(1)) if m else None


def done_discs(pkg, rows):
    """Disc numbers of this game that are saved (a FAILED read does not count)."""
    pkg = (pkg or "").lower()
    return sorted({int(r["disc_number"]) for r in rows
                   if (r.get("software_package") or "").lower() == pkg and r.get("verification_status") != "FAILED"
                   and str(r.get("disc_number", "")).isdigit()})


def status(gs, rows):
    """Where a set stands: discs read, skipped, which one comes next, and whether nothing is left to read.
    None when there is no set (or a one-disc game)."""
    try:
        n = int((gs or {}).get("expected") or 0)
    except (TypeError, ValueError):
        return None
    if n < 2 or not gs.get("package"):
        return None
    done = done_discs(gs["package"], rows)
    skipped = sorted({int(x) for x in gs.get("skipped") or [] if str(x).isdigit() and int(x) not in done and 1 <= int(x) <= n})
    missing = [i for i in range(1, n + 1) if i not in done]
    todo = [i for i in missing if i not in skipped]
    return {"package": gs["package"], "title": gs.get("title") or gs["package"], "expected": n, "done": done,
            "skipped": skipped, "missing": missing, "next": todo[0] if todo else None,
            "complete": not missing, "over": not todo, "guided": bool(gs.get("guided")),
            "notice": gs.get("notice") or None}


def check_disc(st, label, serial, rows):
    """Is the disc in the drive the one the set asks for? Returns None when it may be read as disc st["next"],
    else (kind, message): kind "again" (a disc of this set that is already read) or "other" (its label names
    another disc number). A disc whose label names no number is trusted: most labels don't."""
    pkg = st["package"].lower()
    for r in rows:
        if ((r.get("software_package") or "").lower() == pkg and r.get("verification_status") != "FAILED"
                and label and r.get("volume_label") == label and (r.get("volume_serial") or "") == (serial or "")):
            n = r.get("disc_number")
            return "again", (f"That is disc {n} again (already read). Take it out and put in disc {st['next']}, "
                             f"then {CLOSE_BY_HAND}.")
    hint = label_disc(label)
    if hint and hint != st["next"] and hint <= st["expected"]:
        if hint in st["done"]:
            return "again", (f"The label says disc {hint}, which is already read. Put in disc {st['next']}, "
                             f"then {CLOSE_BY_HAND}.")
        return "other", (f"The label says disc {hint}, but disc {st['next']} is next. Swap it for disc {st['next']}, "
                         f"or read this one as disc {st['next']} anyway.")
    return None


def prompt(st):
    """What the station asks for while a set is open."""
    if not st:
        return ""
    if st["over"]:
        return f"All {st['expected']} discs of {st['title']} are done: the game is closing."
    n = st["next"]
    return (f"Put disc {n} of {st['expected']} in the tray and {CLOSE_BY_HAND}. "
            "Reading starts by itself and the disc comes out when it's saved.")
