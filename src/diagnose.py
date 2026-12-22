"""What caused a disc's read errors: the disc itself (scratch, missing reflective layer, pinholes, dirt),
copy protection, the way a CD-R was written (packet-writing link blocks), or the app.

The answer decides what to do next: damage to the disc can only be cleaned, read in another drive or filled
from another copy (Repair); copy protection and app problems are things the app can be taught to handle, so
those are the ones worth a report to the developers.

Media patterns, from how CD damage looks in sector numbers (75 sectors a second; one turn of the disc holds
about 9 sectors near the hub and about 22 at the rim):
- a scratch or chip across the tracks hits the same angle once per turn: small spots repeating every turn
  (deepread.turn_period), or many small spots packed into a narrow band;
- a missing or lifted reflective layer (foil peeling, disc rot, a deep scuff along the tracks) leaves a band of
  thousands of sectors in a row that the laser can't see at all, very often at the outer edge where rot starts;
- pinholes and rot spots are tiny holes spread over the whole disc;
- the last one or two sectors (run-out) are often unreadable on any disc and are not damage;
- a CD-R written in packets (packet writing such as DirectCD: a data track recorded incrementally, control
  bits 0101 in the table of contents) has link blocks of up to 7 sectors between packets that no drive can
  read; they hold no data, so when no file lies on them they are not damage either.
"""
import deepread

BAND = 1000          # sectors in a row (about 45 turns at the rim) = the laser sees no reflection there
RIM = 300000         # sector numbers past this lie in the outermost few millimetres of a 74/80-minute disc
LINK = 7             # a packet-writing link block: 1 link + 4 run-in + 2 run-out sectors
LEADOUT = (0xAA, 170)


def _runs(r):
    runs = r.get("unrecovered_runs")
    if runs is None and "unrecovered" in r:
        runs = deepread.lba_runs(x["lba"] for x in r.get("unrecovered", []))
    if runs is None:                              # a standard read (standard_read.json): per-track lists
        runs = deepread.lba_runs(sorted({b for t in r.get("tracks", []) if t.get("kind") == "data"
                                         for b in list(t.get("bad_lbas") or []) + list(t.get("differ_lbas") or [])}))
    return [list(x) for x in runs]


def _capacity(r):
    cap = int(r.get("capacity") or 0)
    if not cap:
        cap = next((int(t.get("lba") or 0) for t in r.get("toc", []) if t.get("n") in LEADOUT), 0)
    return cap


def packet_written(r):
    """True when a data track was recorded incrementally (a CD-R written in packets)."""
    return any(t.get("data") and t.get("n") not in LEADOUT and (int(t.get("ctrl") or 0) & 0b0101) == 0b0101
               for t in r.get("toc", []))


def _split_gaps(r, runs):
    """(link-block gaps, the rest): short runs on a packet-written disc whose files are all untouched."""
    imp = r.get("impact")
    if not packet_written(r) or not isinstance(imp, dict) or imp.get("files") or "error" in imp:
        return [], runs                           # files hit, or nobody checked them: explain nothing away
    return [x for x in runs if x[1] <= LINK], [x for x in runs if x[1] > LINK]


def written_gaps(r):
    """How many unreadable sectors are packet-writing link blocks (not damage)."""
    runs = _runs(r or {})
    return sum(n for _, n in _split_gaps(r or {}, runs)[0])


def _outside(runs, areas):
    """Runs with the protection areas cut out: sectors unreadable on purpose are not damage."""
    out = []
    for a, n in runs:
        pieces = [(a, a + n)]
        for s, e in areas:
            nxt = []
            for x, y in pieces:
                if y <= s or x >= e:
                    nxt.append((x, y))
                else:
                    if x < s:
                        nxt.append((x, s))
                    if y > e:
                        nxt.append((e, y))
            pieces = nxt
        out += [[x, y - x] for x, y in pieces if y > x]
    return out


def disc(r, log_lines=()):
    """[{kind, cause, detail, report}] for one read result (read_result.json); empty when nothing went wrong.
    kind is "software", "protection" or "media"; report is True when the developers can do something about it."""
    out = []
    if any("Traceback (most recent call last)" in l for l in log_lines):
        out.append({"kind": "software", "cause": "The app itself crashed (a program error, not the disc).",
                    "detail": "Report it: the developers can fix this.", "report": True})
    r = r or {}
    cap = _capacity(r)
    p = r.get("protection") or {}
    runs = _runs(r)
    ro = set(r.get("runout") or [])
    runs = [x for x in runs if not all(a in ro for a in range(x[0], x[0] + x[1]))]
    if cap:                                            # the last two sectors: run-out on many discs, not damage
        runs = [x for x in runs if x[0] < cap - 2]
    if p.get("name"):
        left = p.get("unreadable", 0) + p.get("not_read", 0)
        handled = r.get("verified") or r.get("files_verified")
        out.append({"kind": "protection", "cause": f"Copy protection: {p['name']}.",
                    "detail": (f"{left:,} sector(s) are unreadable on purpose; that is how the protection works and "
                               "the image keeps them as they are." if handled else
                               "Its sectors were read as far as possible; if the game won't run from the image, "
                               "report it so the app can learn this protection."),
                    "report": not handled})
    dmg = _outside(runs, p.get("areas") or [])
    gaps, dmg = _split_gaps(r, dmg)
    if gaps:
        n_gap = sum(n for _, n in gaps)
        out.append({"kind": "writing", "cause": "How the disc was written: it is a CD-R written in packets (packet "
                    "writing, such as DirectCD), and the short link blocks between the packets hold no data. "
                    "This is not damage.",
                    "detail": f"{n_gap:,} sector(s) in {len(gaps)} gap(s) of up to {LINK} sectors, none of them inside a "
                              "file. No drive can read them; the image keeps them blank. Nothing to clean or repair.",
                    "report": False})
    total = sum(n for _, n in dmg)
    if not total:
        return out
    big = [x for x in dmg if x[1] >= BAND]
    small = [x for x in dmg if x[1] < BAND]
    if big:
        b = max(big, key=lambda x: x[1])
        edge = b[0] + b[1] >= RIM                     # by position on the disc, not by how full the disc is
        untried = sum(1 for x in r.get("unrecovered", []) if x.get("reads") == 0 and b[0] <= x["lba"] < b[0] + b[1])
        out.append({"kind": "media", "cause": "A band of the disc the laser can't see at all: the reflective layer "
                    "is missing or damaged there (peeling foil, disc rot, or a deep scuff along the tracks)"
                    + (", at the outer edge, where rot and edge damage start." if edge else "."),
                    "detail": f"{sum(n for _, n in big):,} sector(s) in {len(big)} band(s), the largest {b[1]:,} in a row "
                              f"from sector {b[0]:,}. "
                              + (f"{untried:,} of them were never tried again (the read was finished early): read "
                                 "the damaged parts again before deciding. " if untried else "")
                              + "Hold the disc to a light: if you see light through it there, the layer is gone and "
                              "cleaning won't help; if not, clean it and read again. Another drive or another copy "
                              "(Repair) can fill it.",
                    "report": False})
    if small:
        n_small = sum(n for _, n in small)
        first, last = small[0][0], small[-1][0] + small[-1][1]
        span = (last - first) / cap if cap else 1
        per = deepread.turn_period([a + i for a, n in small for i in range(n)])
        if per:
            cause = ("A scratch or chip across the tracks: the damage repeats once every disc turn "
                     f"(every {per:.1f} sectors).")
        elif len(small) >= 20 and span <= 0.05:
            cause = "A scratch across the tracks: many small spots close together in one ring of the disc."
        elif len(small) >= 20 and span >= 0.3:
            cause = "Pinholes or disc rot: tiny unreadable spots spread over the whole disc."
        elif n_small <= 10:
            cause = "A few tiny spots (dust, a smudge or a pinhole)."
        else:
            cause = "Small damaged spots (scratches or dirt)."
        out.append({"kind": "media", "cause": cause,
                    "detail": f"{n_small:,} sector(s) in {len(small)} spot(s) between sectors {first:,} and {last:,}. "
                              "Clean the disc (straight from the hole outward, never in circles) and use "
                              "\"Read damaged parts again\", or fill the files from another copy (Repair).",
                    "report": False})
    return out


def summary(found):
    """One line: what kind of problem, for lists and notices."""
    kinds = [f["kind"] for f in found]
    if not kinds:
        return ""
    names = {"software": "an app problem", "protection": "copy protection", "media": "damage to the disc",
             "writing": "the way the CD-R was written"}
    return "Cause: " + " and ".join(dict.fromkeys(names[k] for k in kinds))
