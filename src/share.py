"""Library sharing: a private web page for people you invite.

How it works
* You start sharing. The app runs a second small web server on 127.0.0.1 that serves ONLY the guest page,
  and cloudflared opens a Cloudflare "quick tunnel" to it: a random https://<words>.trycloudflare.com link.
  No port forwarding, no account, and nothing is stored on any server: files stream straight from this PC.
* You create an invite for a person: it has a code (XXXX-XXXX-XXXX, about 59 bits of randomness), an expiry
  and the games it may see. Send them the link and the code.
* They open the link and enter the code. They see the games the invite allows (titles, discs, status and
  sizes; never your folder paths) and can ask for a disc.
* Nothing downloads until you approve the request in the app. An approval is valid for a limited time and
  only for that person's session code; you can revoke the invite at any moment, which also ends its downloads.

Security
* Codes are stored only as SHA-256 hashes and compared in constant time. Wrong codes are rate limited per
  address (5 per 10 minutes) and overall (30 per 10 minutes), then logins pause.
* Sessions are random 256-bit cookies (HttpOnly, Secure, SameSite=Strict) kept in memory: restarting the app
  signs everyone out.
* Only files inside the approved disc folder can be served, by index, never by a path from the request.
* Every page sends a strict Content-Security-Policy, no-store caching, no framing and no referrer.
* Every login, request, decision and download is written to logs/sharing.log in the library.
"""
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import struct
import subprocess
import zlib
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"        # no 0/O, 1/I/L
COPIES = ("original", "fixed", "patched", "files", "movie", "music", "book", "audio")   # movie = its MP4s, music = FLAC, book = its files, audio = an Audio Library album or collection
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
SESSION_HOURS = 12
APPROVAL_HOURS = 48
UPLOAD_SLOTS = 3          # downloads served at once; the others wait in a queue and see their place
SLOT_IDLE_S = 20          # a download with no piece asked for in this long gives its slot up
QUEUE_IDLE_S = 90         # a queued download that stops asking leaves the queue


def _kill_with_app(proc):
    """Put a child process in a job object that closes with this app, so the tunnel never outlives it.
    (Linux: the tunnel is started with a parent-death signal instead, see _die_with_parent.)"""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)

        class _Limit(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

        class _Io(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in ("r", "w", "o", "rb", "wb", "ob")]

        class _Ext(ctypes.Structure):
            _fields_ = [("Basic", _Limit), ("Io", _Io), ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        job = k32.CreateJobObjectW(None, None)
        info = _Ext()
        info.Basic.LimitFlags = 0x2000                      # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
        k32.AssignProcessToJobObject(job, wintypes.HANDLE(int(proc._handle)))
        return job                                          # keep the handle alive as long as the app runs
    except Exception:                                       # noqa: BLE001  not on Windows: nothing to do
        return None


def _die_with_parent():
    """Linux: the kernel ends the tunnel when the app ends (PR_SET_PDEATHSIG = SIGTERM)."""
    try:
        import ctypes
        ctypes.CDLL(None).prctl(1, 15)
    except (OSError, AttributeError):
        pass


def new_code():
    c = "".join(secrets.choice(ALPHABET) for _ in range(12))
    return f"{c[:4]}-{c[4:8]}-{c[8:]}"


def norm_code(c):
    return re.sub(r"[^A-Z0-9]", "", str(c).upper())


def code_hash(c):
    return hashlib.sha256(("cdas-share:" + norm_code(c)).encode()).hexdigest()


# The owner's logs, hash lists and read-recovery reports stay on this PC.
PRIVATE_SUFFIXES = (".log", ".hashes.txt", "read_report.md", "read_log.jsonl", "read_result.json", "repair_result.json", ".part.mp4", ".mpg.tmp")


# ---------------------------------------------------------------------- resumable ZIP (segmented downloads)
ZIP64_LIMIT = 0xFFFFFFFF


def _dos_time(ts):
    t = time.localtime(max(ts, 315532800))                # ZIP dates start in 1980
    return ((t.tm_hour << 11) | (t.tm_min << 5) | (t.tm_sec // 2)), (((t.tm_year - 1980) << 9) | (t.tm_mon << 5) | t.tm_mday)


def file_crc(path, cache=None, progress=None):
    """CRC-32 of a file, remembered by (path, size, mtime) so a second download doesn't read it again."""
    st = os.stat(path)
    key = (path, st.st_size, st.st_mtime_ns)
    if cache is not None and key in cache:
        return cache[key]
    c = 0
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(4 << 20), b""):
            c = zlib.crc32(b, c)
            if progress:
                progress(len(b))
    c &= 0xFFFFFFFF
    if cache is not None:
        cache[key] = c
    return c


def zip_layout(entries, limit=ZIP64_LIMIT):
    """A stored (uncompressed) ZIP described as parts, so any byte range of it can be served without building
    it: [('b', bytes) | ('f', path, size)]. entries: [(name in zip, full path, size, crc, mtime)].
    The same files always give the same bytes, which is what lets a paused download continue. Large files
    and archives over 4 GB use ZIP64."""
    parts, central, off = [], [], 0
    for name, full, size, crc, mtime in entries:
        nb = name.encode("utf-8")
        tm, dt = _dos_time(mtime)
        big = size >= limit
        ver = 45 if big else 20
        extra = struct.pack("<HHQQ", 1, 16, size, size) if big else b""
        sz = 0xFFFFFFFF if big else size
        head = struct.pack("<IHHHHHIIIHH", 0x04034B50, ver, 0x0800, 0, tm, dt, crc, sz, sz, len(nb), len(extra)) + nb + extra
        parts.append(("b", head))
        parts.append(("f", full, size))
        far = off >= limit
        cext = b""
        vals = ([size, size] if big else []) + ([off] if far else [])
        if vals:
            cext = struct.pack("<HH", 1, 8 * len(vals)) + b"".join(struct.pack("<Q", v) for v in vals)
        cver = 45 if (big or far) else 20
        central.append(struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, cver | (3 << 8), cver, 0x0800, 0, tm, dt, crc, sz, sz,
                                   len(nb), len(cext), 0, 0, 0, 0o100644 << 16, 0xFFFFFFFF if far else off) + nb + cext)
        off += len(head) + size
    cd = b"".join(central)
    cd_off, n = off, len(entries)
    tail = b""
    if cd_off >= limit or len(cd) >= limit or n >= 0xFFFF or any(e[2] >= limit for e in entries):
        z64 = cd_off + len(cd)
        tail += struct.pack("<IQHHIIQQQQ", 0x06064B50, 44, 45, 45, 0, 0, n, n, len(cd), cd_off)
        tail += struct.pack("<IIQI", 0x07064B50, 0, z64, 1)
        tail += struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, min(n, 0xFFFF), min(n, 0xFFFF), min(len(cd), 0xFFFFFFFF),
                            min(cd_off, 0xFFFFFFFF), 0)
    else:
        tail += struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, n, n, len(cd), cd_off, 0)
    parts.append(("b", cd + tail))
    return parts


def layout_size(parts):
    return sum(len(p[1]) if p[0] == "b" else p[2] for p in parts)


def iter_range(parts, start, end, chunk=1 << 20):
    """Bytes start..end (inclusive) of the ZIP the parts describe."""
    pos = 0
    for p in parts:
        n = len(p[1]) if p[0] == "b" else p[2]
        a, b = max(start, pos), min(end + 1, pos + n)
        if a < b:
            if p[0] == "b":
                yield p[1][a - pos:b - pos]
            else:
                with open(p[1], "rb") as f:
                    f.seek(a - pos)
                    left = b - a
                    while left:
                        d = f.read(min(chunk, left))
                        if not d:
                            raise OSError("file is shorter than when the download started")
                        yield d
                        left -= len(d)
        pos += n
        if pos > end:
            break


HASH_SEG = 8 << 20        # one SHA-256 per 8 MiB piece of a disc ZIP


def segment_hashes(parts, size, seg=HASH_SEG, progress=None):
    """SHA-256 of every seg-byte piece of the ZIP the parts describe: the guest checks each piece as it lands and
    fetches only a damaged piece again (the eMule / BitTorrent idea, simple because the ZIP has one source)."""
    out, h, n = [], hashlib.sha256(), 0
    for chunk in iter_range(parts, 0, size - 1, chunk=1 << 20):
        while chunk:
            take = chunk[:seg - n]
            h.update(take)
            n += len(take)
            chunk = chunk[len(take):]
            if progress:
                progress(len(take))
            if n == seg:
                out.append(h.hexdigest())
                h, n = hashlib.sha256(), 0
    if n:
        out.append(h.hexdigest())
    return out


def merge_range(ranges, a, b):
    """Add the byte range a..b (inclusive) to a sorted list of disjoint [start, end] ranges, merging neighbours."""
    out = []
    for x, y in sorted(ranges + [[a, b]]):
        if out and x <= out[-1][1] + 1:
            out[-1][1] = max(out[-1][1], y)
        else:
            out.append([x, y])
    return out


def download_name(r):
    """File name the guest's browser saves an approved disc under."""
    safe = re.sub(r"[^A-Za-z0-9._ ()-]", "_", r["title"]).strip(" ._") or "CD-Archive"
    return f"{safe} - Disc {int(r['disc']):02d}.zip"


def layout_etag(lay):
    """Identity of a prepared ZIP: it changes when any file of the copy changes, so a half-finished download
    in a guest's browser knows to start over instead of mixing old and new bytes."""
    return '"' + hashlib.sha256(repr(lay["sig"]).encode()).hexdigest()[:24] + '"'


def parse_range(h, total):
    """(start, end) from a 'bytes=a-b' / 'bytes=a-' / 'bytes=-n' header, None for no header, False if unusable."""
    if not h:
        return None
    m = re.fullmatch(r"\s*bytes=(\d*)-(\d*)\s*", h)
    if not m or (not m.group(1) and not m.group(2)):
        return False
    if m.group(1):
        a = int(m.group(1))
        b = int(m.group(2)) if m.group(2) else total - 1
    else:
        a, b = max(0, total - int(m.group(2))), total - 1
    b = min(b, total - 1)
    return (a, b) if a <= b else False


def expired(inv, now=None):
    """An invite with no end date ("expires": None) never expires."""
    e = inv.get("expires")
    return e is not None and e < (time.time() if now is None else now)


def invite_days(days, default=7):
    """0 or "never" = no end date; otherwise 1 to 365 days."""
    if str(days).strip().lower() == "never":
        return 0
    try:
        d = int(days if days is not None else default)
    except (TypeError, ValueError):
        d = default
    return 0 if d == 0 else max(1, min(365, d))


def until(days):
    return None if days == 0 else time.time() + days * 86400


def days_text(days):
    return "never expires" if days == 0 else f"{days} day{'s' if days != 1 else ''}"


def clean_name(name):
    return re.sub(r"[\x00-\x1f<>]", "", str(name or "")).strip()[:60]


class Share:
    """Invites, requests and the guest web server. `catalogue()` returns the library as
    [{package, title, discs: [{disc, status, verdict, redump, copies: {name: dir}}]}]."""

    def __init__(self, state_path, catalogue, log_dir, tool_path):
        self.state_path, self.catalogue, self.log_dir, self.tool_path = state_path, catalogue, log_dir, tool_path
        self.lock = threading.RLock()
        self.state = {"invites": [], "requests": [], "activity": []}
        try:
            with open(state_path, encoding="utf-8") as f:
                self.state.update(json.load(f))
        except (OSError, ValueError):
            pass
        self.sessions = {}                 # sid -> {invite, exp, ip}
        self.fails = {}                    # ip -> [times]
        self.all_fails = []
        self.srv = None
        self.proc = None
        self.url = ""
        self.status = "off"                # off | starting | on | error
        self.error = ""
        self.crcs = {}                     # (path, size, mtime) -> CRC-32, for the resumable ZIPs
        self.layouts = {}                  # request id -> {"sig", "parts", "size", "hashes", "seg"} once prepared
        self.hash_seg = HASH_SEG
        self.direct = None                 # direct.DirectServer while direct transfers are on
        self.seg_cache = {}                # (sig, seg) -> piece hashes, so a second friend doesn't wait for them again
        self.preparing = {}                # request id -> fraction done
        self.slots = UPLOAD_SLOTS
        self.serving = {}                  # request id -> last time a piece was asked for (has an upload slot)
        self.queue = {}                    # request id -> [first asked, last asked] (waiting for a slot)
        self.rates = {}                    # request id -> [(time, bytes)] of the last seconds, for the speed
        self.station = {"name": "", "version": ""}
        self.beacon_server = None          # ntfy server for the sealed "my link is now ..." notice; None = off
        self.beacon_posted = 0

    # ------------------------------------------------------------------ link notice (see beacon.py)
    def beacon_key(self):
        import beacon
        with self.lock:
            if not beacon.valid_key(self.state.get("beacon_key", "")):
                self.state["beacon_key"] = beacon.new_key()
                self._save()
            return self.state["beacon_key"]

    def beacon_info(self):
        """What a signed-in friend needs to find this station's next link, or None when the board is off."""
        import beacon
        server = beacon.clean_server(self.beacon_server) if self.beacon_server else None
        if not server:
            return None
        key = self.beacon_key()
        return {"server": server, "topic": beacon.topic(key), "key": key}

    def publish_link(self, url=None):
        """Post the current link to the board. True when the board took it."""
        import beacon
        info, url = self.beacon_info(), url or self.url
        if not info or not url:
            return False
        try:
            ok = beacon.post(info["server"], info["key"], {"url": url, "t": time.time(),
                                                           "station": self.station.get("name", "")})
        except (OSError, ValueError) as e:
            if time.time() - self.beacon_posted > 3600:
                self.log("you", f"couldn't post the new link for friends ({e.__class__.__name__}); they'll need it by hand")
            return False
        if ok:
            self.beacon_posted = time.time()
        return ok

    def _keep_posting(self, url):
        import beacon
        while self.url == url and self.status == "on":
            self.publish_link(url)
            for _ in range(int(beacon.REPOST_SECONDS // 30)):
                if self.url != url or self.status != "on":
                    return
                time.sleep(30)

    # ------------------------------------------------------------------ state
    def _save(self):
        tmp = self.state_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.state, f, indent=1)
        os.replace(tmp, self.state_path)

    def log(self, who, what):
        e = {"t": time.time(), "who": who, "what": what}
        with self.lock:
            self.state["activity"] = (self.state["activity"] + [e])[-300:]
            self._save()
        try:
            os.makedirs(self.log_dir, exist_ok=True)
            with open(os.path.join(self.log_dir, "sharing.log"), "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S") + f"  {who}: {what}\n")
        except OSError:
            pass

    def invite(self, iid):
        return next((i for i in self.state["invites"] if i["id"] == iid), None)

    def live_invite(self, iid):
        i = self.invite(iid)
        return i if i and not i.get("revoked") and not expired(i) else None

    # ------------------------------------------------------------------ owner actions
    def create_invite(self, name, days, scope, auto=False):
        name = clean_name(name) or "Guest"
        days = invite_days(days, default=7)
        code = new_code()
        inv = {"id": secrets.token_hex(6), "name": name, "hash": code_hash(code), "created": time.time(),
               "expires": until(days), "scope": scope if isinstance(scope, list) else "all",
               "revoked": False, "last_seen": None, "auto": bool(auto)}
        with self.lock:
            self.state["invites"].append(inv)
            self._save()
        self.log("you", f"created an invite for {name} ({days_text(days)})")
        return {**self.public_invite(inv), "code": code}       # the code is shown once, never stored in clear

    def edit_invite(self, iid, name=None, scope=None, days=None, auto=None):
        """Change an invite after it was made: name, what they can see ("all" or a list of packages), how long
        it works from now (0 = never ends; an expired invite comes back this way) and trusted. A revoked
        invite stays revoked: make a new one. Signed-in friends see the change on their next look."""
        if days is not None:
            try:
                if int(days) < 0:
                    return False, "Pick how long the code works."
            except (TypeError, ValueError):
                if str(days).lower() != "never":
                    return False, "Pick how long the code works."
        if isinstance(scope, list):
            scope = [str(x) for x in scope if isinstance(x, str)][:500]
            if not scope:
                return False, "Pick at least one title, or share the whole library."
        elif scope is not None:
            scope = "all"
        changed = []
        with self.lock:
            inv = self.invite(iid)
            if not inv:
                return False, "No such invite."
            if inv.get("revoked"):
                return False, "This invite was revoked. Make a new one."
            if name is not None and clean_name(name) and clean_name(name) != inv["name"]:
                changed.append(f"renamed {inv['name']} to {clean_name(name)}")
                inv["name"] = clean_name(name)
            if scope is not None and scope != inv["scope"]:
                inv["scope"] = scope
                changed.append("whole library" if scope == "all" else f"{len(scope)} title(s)")
            if days is not None:
                d = invite_days(days, default=7)
                inv["expires"] = until(d)
                changed.append(days_text(d))
            if auto is not None and bool(auto) != bool(inv.get("auto")):
                inv["auto"] = bool(auto)
                changed.append("trusted" if auto else "not trusted")
            self._save()
        if changed:
            self.log("you", f"changed the invite for {inv['name']}: {', '.join(changed)}")
        return True, "saved"

    def new_code(self, iid):
        """A fresh code for the same friend (lost or leaked code). The old code stops working and anyone
        signed in with it is signed out; name, access and history stay."""
        code = new_code()
        with self.lock:
            inv = self.invite(iid)
            if not inv or inv.get("revoked"):
                return None
            inv["hash"] = code_hash(code)
            for sid in [s for s, v in self.sessions.items() if v["invite"] == iid]:
                del self.sessions[sid]
            self._save()
        self.log("you", f"made a new code for {inv['name']}; the old one no longer works")
        return {**self.public_invite(inv), "code": code}

    def set_auto(self, iid, on):
        """Trusted friend: their requests are approved at once (still only what the invite lets them see)."""
        with self.lock:
            inv = self.live_invite(iid)
            if not inv:
                return False
            inv["auto"] = bool(on)
            self._save()
        self.log("you", f"{'trusted' if on else 'no longer trusted'} {inv['name']}: downloads {'start without' if on else 'need'} your approval")
        return True

    def revoke(self, iid):
        with self.lock:
            inv = self.invite(iid)
            if not inv:
                return False
            inv["revoked"] = True
            for sid in [s for s, v in self.sessions.items() if v["invite"] == iid]:
                del self.sessions[sid]
            for r in self.state["requests"]:
                if r["invite"] == iid and r["status"] in ("pending", "approved"):
                    r["status"] = "revoked"
            self._save()
        self.log("you", f"revoked the invite for {inv['name']}")
        return True

    def decide(self, rid, approve):
        with self.lock:
            r = next((x for x in self.state["requests"] if x["id"] == rid), None)
            if not r or r["status"] != "pending":
                return False
            r["status"] = "approved" if approve else "denied"
            r["decided"] = time.time()
            r["until"] = time.time() + APPROVAL_HOURS * 3600 if approve else None
            self._save()
        if approve:
            self.prepare(r)                          # CRCs are worked out now, so the download starts at once
        inv = self.invite(r["invite"]) or {"name": "?"}
        self.log("you", f"{'approved' if approve else 'denied'} {inv['name']}'s request for {r['title']} disc {r['disc']} ({r['copy']})")
        return True

    def clear(self, what):
        """Owner tidy-up. "requests": denied, withdrawn and expired requests. "invites": revoked and
        expired invites with their requests. "activity": the on-screen activity list. "old": requests
        + invites. logs\\sharing.log is never touched, so the audit trail stays."""
        now = time.time()
        gone = lambda r: r["status"] in ("denied", "revoked", "expired") or (
            r["status"] == "approved" and (r.get("until") or 0) < now)
        n = 0
        with self.lock:
            if what in ("invites", "old"):
                dead = {i["id"] for i in self.state["invites"] if i.get("revoked") or expired(i, now)}
                n += len(dead)
                self.state["invites"] = [i for i in self.state["invites"] if i["id"] not in dead]
                self.state["requests"] = [r for r in self.state["requests"] if r["invite"] not in dead]
                for sid in [k for k, v in self.sessions.items() if v["invite"] in dead]:
                    del self.sessions[sid]
            if what in ("requests", "old"):
                before = len(self.state["requests"])
                self.state["requests"] = [r for r in self.state["requests"] if not gone(r)]
                n += before - len(self.state["requests"])
            if what == "activity":
                n = len(self.state["activity"])
                self.state["activity"] = []
            if what not in ("invites", "requests", "old", "activity"):
                return None
            self._save()
        self.log("you", f"cleared the {what} list ({n} removed)")
        return n

    def public_invite(self, i):
        return {k: i.get(k) for k in ("id", "name", "created", "expires", "scope", "revoked", "last_seen", "auto")}

    def owner_view(self):
        now = time.time()
        with self.lock:
            invs = [self.public_invite(i) for i in self.state["invites"] if not expired(i, now - 7 * 86400)]
            reqs = [r for r in self.state["requests"] if r["created"] > now - 14 * 86400]
            names = {i["id"]: i["name"] for i in self.state["invites"]}
            return {"status": self.status, "url": self.url, "error": self.error,
                    "invites": sorted(invs, key=lambda i: -i["created"]),
                    "requests": sorted((self._owner_request(r, names) for r in reqs), key=lambda r: -r["created"]),
                    "activity": self.state["activity"][-80:][::-1],
                    "online": len({v["invite"] for v in self.sessions.values() if v["exp"] > now})}

    def _owner_request(self, r, names):
        e = {k: v for k, v in r.items() if k != "sent"}
        e["who"] = names.get(r["invite"], "?")
        lay = self.layouts.get(r["id"])
        if lay:
            e["total_bytes"] = lay["size"]
        if r.get("sent"):
            e["sent_bytes"] = sum(y - x + 1 for x, y in r["sent"])
        if r["id"] in self.preparing:
            e["preparing"] = round(self.preparing[r["id"]], 3)
        if self.serving.get(r["id"], 0) > time.time() - SLOT_IDLE_S:
            e["uploading"], e["speed"] = True, self.speed(r["id"])
        if r["id"] in self.queue:
            e["queue"] = sorted(self.queue, key=lambda k: self.queue[k][0]).index(r["id"]) + 1
        return e

    # ------------------------------------------------------------------ guest helpers
    def visible(self, inv):
        # Recheck publication eligibility on every request so stale invites cannot expose unfinished work.
        cat = [p for p in self.catalogue() if p.get("discs") and all(
            d.get("status") in ("VERIFIED", "REPAIRED", "PROTECTED", "FILES_VERIFIED", "COMPLETED") and d.get("copies")
            for d in p["discs"])]
        if inv["scope"] != "all":
            allowed = set(inv["scope"])
            cat = [p for p in cat if p["package"] in allowed]
        return cat

    def login(self, code, ip):
        now = time.time()
        with self.lock:
            self.all_fails = [t for t in self.all_fails if t > now - 600]
            self.fails = {k: v for k, v in self.fails.items() if v and v[-1] > now - 600}
            mine = self.fails[ip] = [t for t in self.fails.get(ip, []) if t > now - 600]
            if len(mine) >= 5:
                return None, "Too many wrong codes. Wait 10 minutes and try again."
        if len(self.all_fails) >= 30:
            # many wrong codes from many places: slow every try down (guessing a 60-bit code stays hopeless),
            # but never lock real friends out, which anyone with the link could otherwise do on purpose
            time.sleep(min(5.0, 0.1 * (len(self.all_fails) - 29)))
        with self.lock:
            h = code_hash(code)
            inv = next((i for i in self.state["invites"] if hmac.compare_digest(i["hash"], h)), None)
            if not inv or inv.get("revoked") or expired(inv, now):
                mine.append(now)
                self.all_fails.append(now)
                return None, "That code isn't valid (or it has expired)."
            sid = secrets.token_urlsafe(32)
            self.sessions[sid] = {"invite": inv["id"], "exp": now + SESSION_HOURS * 3600, "ip": ip}
            inv["last_seen"] = now
            self._save()
        self.log(inv["name"], "signed in")
        return sid, None

    def session(self, sid):
        with self.lock:
            s = self.sessions.get(sid or "")
            if not s or s["exp"] < time.time():
                return None
            inv = self.live_invite(s["invite"])
            if not inv:
                self.sessions.pop(sid, None)
                return None
            return inv

    def add_request(self, inv, package, disc, copy, note):
        disc = str(disc)
        if copy not in COPIES or not disc.isdigit():
            return None, "bad request"
        p = next((x for x in self.visible(inv) if x["package"] == package), None)
        d = p and next((x for x in p["discs"] if str(x["disc"]) == disc), None)
        if not d or copy not in d["copies"]:
            return None, "That disc isn't shared with you."
        with self.lock:
            mine = [r for r in self.state["requests"] if r["invite"] == inv["id"]]
            if sum(1 for r in mine if r["status"] == "pending") >= 20:
                return None, "You already have 20 requests waiting."
            dup = next((r for r in mine if r["package"] == package and r["disc"] == disc and r["copy"] == copy
                        and r["status"] in ("pending", "approved")), None)
            if dup:
                return dup, None
            r = {"id": secrets.token_hex(8), "invite": inv["id"], "package": package, "title": p["title"],
                 "disc": disc, "copy": copy, "note": re.sub(r"[\x00-\x1f]", " ", str(note or ""))[:300],
                 "status": "pending", "created": time.time(), "downloads": 0}
            if inv.get("auto"):
                r.update(status="approved", decided=time.time(), until=time.time() + APPROVAL_HOURS * 3600, auto=True)
            self.state["requests"].append(r)
            self._save()
        self.log(inv["name"], f"asked for {p['title']} disc {disc} ({copy})" + (" (trusted friend: approved at once)" if inv.get("auto") else ""))
        if inv.get("auto"):
            self.prepare(r)
        return r, None

    def files_for(self, r):
        """Files of an approved disc copy: [(name, size, full path)], found fresh from the folder."""
        p = next((x for x in self.catalogue() if x["package"] == r["package"]), None)
        d = p and next((x for x in p["discs"] if str(x["disc"]) == r["disc"]), None)
        root = d and d["copies"].get(r["copy"])
        if not root or not os.path.isdir(root):
            return []
        out = []
        real_root = os.path.realpath(root)
        for dp, dns, fs in os.walk(root):
            dns.sort()
            for f in sorted(fs):
                full = os.path.join(dp, f)
                if os.path.islink(full) or not os.path.realpath(full).startswith(real_root + os.sep):
                    continue
                if f.lower().endswith(PRIVATE_SUFFIXES):          # owner-only diagnostics never leave the PC
                    continue
                out.append((os.path.relpath(full, root).replace("\\", "/"), os.path.getsize(full), full))
        return out

    # ------------------------------------------------------------------ resumable download layout
    def _signature(self, files):
        out = []
        for rel, size, full in files:
            try:
                st = os.stat(full)
            except OSError:
                return None
            out.append((rel, st.st_size, st.st_mtime_ns))
        return tuple(out)

    def layout_for(self, r):
        """The prepared ZIP layout of an approved request, or None while it is being prepared (CRC-32 of every
        file is needed up front so every byte of the ZIP is known before the first one is sent)."""
        files = self.files_for(r)
        sig = self._signature(files)
        if not files or sig is None:
            return None
        lay = self.layouts.get(r["id"])
        if lay and lay["sig"] == sig:
            return lay
        self.prepare(r)
        return None

    def prepare(self, r):
        rid = r["id"]
        with self.lock:
            if rid in self.preparing:
                return
            self.preparing[rid] = 0.0

        def run():
            try:
                files = self.files_for(r)
                total = (sum(s for _, s, _ in files) or 1) * 2       # two passes: CRC-32s, then the piece checksums
                done = [0]

                def prog(n):
                    done[0] += n
                    self.preparing[rid] = min(0.999, done[0] / total)
                sig = self._signature(files)
                entries = [(rel, full, size, file_crc(full, self.crcs, prog), os.stat(full).st_mtime) for rel, size, full in files]
                parts = zip_layout(entries)
                size, seg = layout_size(parts), self.hash_seg
                key = (sig, seg)
                if key not in self.seg_cache:
                    self.seg_cache = {k: v for k, v in list(self.seg_cache.items())[-50:]}
                    self.seg_cache[key] = segment_hashes(parts, size, seg, prog)
                self.layouts[rid] = {"sig": sig, "parts": parts, "size": size, "hashes": self.seg_cache[key], "seg": seg}
            except OSError as e:
                self.log("you", f"could not prepare {r['title']} disc {r['disc']} for download: {e}")
            finally:
                self.preparing.pop(rid, None)
        threading.Thread(target=run, daemon=True).start()

    # ------------------------------------------------------------------ upload slots
    def take_slot(self, rid):
        """0 = serve this download now; N = it waits, N-th in the queue (first come, first served)."""
        now = time.time()
        with self.lock:
            self.serving = {k: v for k, v in self.serving.items() if v > now - SLOT_IDLE_S}
            self.queue = {k: v for k, v in self.queue.items() if v[1] > now - QUEUE_IDLE_S}
            if rid in self.serving:
                self.serving[rid] = now
                return 0
            self.queue.setdefault(rid, [now, now])[1] = now
            order = sorted(self.queue, key=lambda k: self.queue[k][0])
            if order.index(rid) < self.slots - len(self.serving):      # a slot is free and it's this one's turn
                self.queue.pop(rid)
                self.serving[rid] = now
                return 0
            return order.index(rid) + 1

    def queue_place(self, rid):
        with self.lock:
            if rid not in self.queue:
                return 0
            return sorted(self.queue, key=lambda k: self.queue[k][0]).index(rid) + 1

    def count(self, rid, n):
        now = time.time()
        with self.lock:
            self.serving[rid] = now
            q = self.rates.setdefault(rid, [])
            q.append((now, n))
            while q and q[0][0] < now - 5:
                q.pop(0)

    def speed(self, rid):
        now = time.time()
        q = [x for x in self.rates.get(rid, []) if x[0] >= now - 5]
        return int(sum(n for _, n in q) / 5) if q else 0

    def guest_requests(self, inv):
        now = time.time()
        out = []
        with self.lock:
            mine = [r for r in self.state["requests"] if r["invite"] == inv["id"]]
        for r in sorted(mine, key=lambda r: -r["created"])[:50]:
            st = r["status"]
            if st == "approved" and (r.get("until") or 0) < now:
                st = "expired"
            e = {k: r[k] for k in ("id", "package", "title", "disc", "copy", "created")}
            e["status"] = st
            if st == "approved":
                e["until"] = r["until"]
                e["filename"] = download_name(r)
                lay = self.layout_for(r)
                e["ready"] = bool(lay)
                if lay:
                    e["etag"] = layout_etag(lay)
                e["download_size"] = lay["size"] if lay else sum(s for _, s, _ in self.files_for(r))
                if not lay and r["id"] in self.preparing:
                    e["preparing"] = round(self.preparing[r["id"]], 3)
                if self.queue_place(r["id"]):
                    e["queue"] = self.queue_place(r["id"])
            out.append(e)
        return out

    # ------------------------------------------------------------------ server + tunnel
    def start(self):
        with self.lock:
            if self.status in ("starting", "on"):
                return
            self.status, self.error, self.url = "starting", "", ""
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        try:
            if not self.srv:
                share = self

                class Handler(GuestHandler):
                    S = share
                self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
                threading.Thread(target=self.srv.serve_forever, daemon=True).start()
            port = self.srv.server_address[1]
            exe = self.tool_path()
            self.proc = subprocess.Popen([exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"],
                                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                         creationflags=NO_WINDOW,
                                         preexec_fn=_die_with_parent if os.name != "nt" else None)
            self._job = _kill_with_app(self.proc)
            for line in self.proc.stdout:
                m = URL_RE.search(line)
                if m and not self.url:
                    self.url, self.status = m.group(0), "on"
                    self.log("you", f"started sharing at {self.url}")
                    if self.beacon_server:
                        threading.Thread(target=self._keep_posting, args=(self.url,), daemon=True).start()
            if self.status != "off":
                self.status, self.error = "error", "the tunnel stopped (no internet, or Cloudflare refused it); press Start again"
        except Exception as e:                       # noqa: BLE001  shown in the app
            self.status, self.error = "error", str(e)
        finally:
            self.url = ""

    def stop(self):
        self.status = "off"
        p, self.proc = self.proc, None
        if p:
            try:
                p.terminate()
            except OSError:
                pass
        with self.lock:
            self.sessions.clear()
        self.log("you", "stopped sharing")

    @property
    def active(self):
        return self.status in ("starting", "on")


# ---------------------------------------------------------------------- guest web server
class GuestHandler(BaseHTTPRequestHandler):
    S = None                                   # set to the Share object by Share._run
    server_version = "CDArchiveShare"
    sys_version = ""

    def log_message(self, *a):
        pass

    def _ip(self):
        return self.headers.get("CF-Connecting-IP") or self.client_address[0]

    def _cookie_sid(self):
        m = re.search(r"(?:^|;\s*)cdas_s=([A-Za-z0-9_\-]{20,80})", self.headers.get("Cookie", ""))
        return m.group(1) if m else None

    def _host_ok(self):
        h = (self.headers.get("Host") or "").split(":")[0].lower()
        return h.endswith(".trycloudflare.com") or h in ("127.0.0.1", "localhost")

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if not isinstance(body, (bytes, bytearray)):
            body = json.dumps(body).encode() if not isinstance(body, str) else body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self._security_headers()
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _security_headers(self, nonce=None):
        csp = "default-src 'none'; connect-src 'self'; img-src 'self' data:; style-src 'unsafe-inline'; " \
              "form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
        if nonce:
            csp += f"; script-src 'nonce-{nonce}'; worker-src 'self'"
        self.send_header("Content-Security-Policy", csp)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")

    def _body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None
        if not 0 <= n <= 8192:
            return None
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return None

    def _same_origin(self):
        o = self.headers.get("Origin")
        return o is None or o.split("//")[-1].split(":")[0].lower() == (self.headers.get("Host") or "").split(":")[0].lower()

    def do_GET(self):
        S = self.S
        if not self._host_ok():
            return self._send(421, {"error": "wrong host"})
        path = self.path.split("?")[0]
        if path == "/":
            nonce = secrets.token_urlsafe(16)
            body = GUEST_PAGE.replace("__NONCE__", nonce).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self._security_headers(nonce)
            self.end_headers()
            return self.wfile.write(body)
        if path == "/dl-worker.js":                 # the download manager's worker: static, holds no secrets
            return self._send(200, DOWNLOAD_WORKER, "text/javascript; charset=utf-8")
        inv = S.session(self._cookie_sid())
        if path == "/api/me":
            return self._send(200, {"signed_in": bool(inv), "name": inv["name"] if inv else "",
                                    "station": S.station.get("name", "") if inv else "",
                                    "version": S.station.get("version", "") if inv else "", "slots": S.slots if inv else None,
                                    "beacon": S.beacon_info() if inv else None})
        if not inv:
            return self._send(401, {"error": "sign in first"})
        if path == "/api/library":
            out = []
            for p in S.visible(inv):
                out.append({"package": p["package"], "title": p["title"], "kind": p.get("kind", "game"),
                            "art": bool(p.get("art") and os.path.isfile(p["art"])),
                            "discs": [{"disc": d["disc"], "status": d.get("status"), "verdict": d.get("verdict"),
                                       "redump": d.get("redump"), "copies": sorted(d["copies"]),
                                       "sizes": d.get("sizes", {})} for d in p["discs"]]})
            return self._send(200, out)
        if path == "/api/requests":
            return self._send(200, S.guest_requests(inv))
        if path == "/art":                          # cover picture of a title this guest can see
            want = urllib.parse.parse_qs(self.path.partition("?")[2]).get("p", [""])[0]
            p = next((x for x in S.visible(inv) if x["package"] == want), None)
            f = p and p.get("art")
            if not f or not os.path.isfile(f) or os.path.getsize(f) > 25 * 1024 * 1024:
                return self._send(404, {"error": "no cover"})
            ext = f.rsplit(".", 1)[-1].lower()
            if ext not in ("jpg", "png", "webp"):
                return self._send(404, {"error": "no cover"})
            with open(f, "rb") as fh:
                return self._send(200, fh.read(), "image/" + ("jpeg" if ext == "jpg" else ext))
        m = re.fullmatch(r"/dl/([0-9a-f]{16})", path)
        if m:
            return self._download(inv, m.group(1))
        m = re.fullmatch(r"/api/direct/([0-9a-f]{16})", path)
        if m:                                       # where this PC can be reached straight, for one approved disc
            D = S.direct
            with S.lock:
                r = next((x for x in S.state["requests"] if x["id"] == m.group(1) and x["invite"] == inv["id"]), None)
                if not D or not D.srv or not r or r["status"] != "approved":
                    return self._send(404, {"error": "no direct path"})
                if not r.get("direct"):
                    r["direct"] = secrets.token_urlsafe(24)
                    S._save()
            return self._send(200, {"port": D.port, "fp": D.fp, "token": r["direct"], "candidates": D.candidates()})
        m = re.fullmatch(r"/api/hashes/([0-9a-f]{16})", path)
        if m:                                       # piece checksums of an approved, prepared disc ZIP
            with S.lock:
                r = next((x for x in S.state["requests"] if x["id"] == m.group(1) and x["invite"] == inv["id"]), None)
            lay = r and r["status"] == "approved" and S.layout_for(r)
            if not lay or not lay.get("hashes"):
                return self._send(404, {"error": "not ready"})
            return self._send(200, {"seg": lay["seg"], "size": lay["size"], "etag": layout_etag(lay), "sha256": lay["hashes"]})
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        S = self.S
        if not self._host_ok() or not self._same_origin():
            return self._send(403, {"error": "forbidden"})
        d = self._body()
        if d is None:
            return self._send(400, {"error": "bad request"})
        if self.path == "/api/login":
            sid, err = S.login(str(d.get("code", ""))[:40], self._ip())
            if not sid:
                return self._send(403, {"error": err})
            return self._send(200, {"ok": True}, extra={
                "Set-Cookie": f"cdas_s={sid}; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age={SESSION_HOURS * 3600}"})
        if self.path == "/api/logout":
            with S.lock:
                S.sessions.pop(self._cookie_sid() or "", None)
            return self._send(200, {"ok": True}, extra={"Set-Cookie": "cdas_s=; Path=/; Max-Age=0; Secure; SameSite=Strict"})
        inv = S.session(self._cookie_sid())
        if not inv:
            return self._send(401, {"error": "sign in first"})
        if self.path == "/api/request":
            r, err = S.add_request(inv, str(d.get("package", "")), str(d.get("disc", "")), str(d.get("copy", "")), d.get("note"))
            return self._send(200 if r else 409, {"ok": bool(r), "error": err, "id": r["id"] if r else None})
        return self._send(404, {"error": "not found"})

    def _download(self, inv, rid, how="link"):
        """One ZIP per approved disc. Its bytes are fixed in advance (stored files, CRCs worked out when the
        owner approved), so the guest page can fetch it in segments with Range requests: Pause keeps the
        segments it has, Start goes on from there, also after a dropped connection or a closed browser.
        Nothing is copied on the owner's disk; every segment is read straight from the disc folder."""
        S = self.S
        with S.lock:
            r = next((x for x in S.state["requests"] if x["id"] == rid and x["invite"] == inv["id"]), None)
        if not r or r["status"] != "approved" or (r.get("until") or 0) < time.time():
            return self._send(403, {"error": "this download is not approved (or the approval has expired)"})
        if not S.files_for(r):
            return self._send(404, {"error": "the finished copy is no longer available"})
        lay = S.layout_for(r)
        t0 = time.time()
        while not lay and time.time() - t0 < 60:     # still working out CRCs: a plain link may simply wait
            time.sleep(0.25)
            lay = S.layout_for(r)
        if not lay:
            return self._send(503, {"error": "the download is being prepared; try again in a moment"},
                              extra={"Retry-After": "5"})
        place = S.take_slot(rid)
        if place:
            return self._send(503, {"error": f"waiting for a free upload slot (place {place} in the queue)", "queue": place},
                              extra={"Retry-After": "10"})
        total = lay["size"]
        rng = parse_range(self.headers.get("Range"), total)
        if rng is False:
            return self._send(416, {"error": "bad range"}, extra={"Content-Range": f"bytes */{total}"})
        ir = self.headers.get("If-Range")
        if rng and ir and ir.strip() != layout_etag(lay):     # their part is of an older copy: send the whole new one
            rng = None
        a, b = rng if rng else (0, total - 1)
        filename = download_name(r)
        self.send_response(206 if rng else 200)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(b - a + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("ETag", layout_etag(lay))
        if rng:
            self.send_header("Content-Range", f"bytes {a}-{b}/{total}")
        self._security_headers()
        self.end_headers()
        first, last = a == 0 and b > 0, b == total - 1          # (a one-byte probe of a direct path isn't a start)
        if first:
            with S.lock:
                r["downloads"] = r.get("downloads", 0) + 1
                S._save()
            S.log(inv["name"], f"started downloading {r['title']} disc {r['disc']} ({len(lay['sig'])} files, "
                               f"{total} bytes{', in segments' if rng else ''}{', straight to their PC' if how == 'direct' else ''})")
        sent = 0
        try:
            for chunk in iter_range(lay["parts"], a, b):
                self.wfile.write(chunk)
                sent += len(chunk)
                S.count(rid, len(chunk))
            self.wfile.flush()
            with S.lock:
                r["sent"] = merge_range(r.get("sent") or [], a, b)
            if last:
                S.log(inv["name"], f"finished downloading {r['title']} disc {r['disc']} ({total} bytes)")
        except (ConnectionError, OSError, ValueError):
            if not rng:                              # a paused segment is normal; a dropped whole download is news
                S.log(inv["name"], f"download stopped before the end: {r['title']} disc {r['disc']} ({sent} bytes)")



class DirectHandler(GuestHandler):
    """The direct (TLS, fixed port) server: approved disc ZIPs and their checksums only, for the holder of the
    request's direct token (handed out over the Cloudflare link after sign-in). Nothing else is reachable."""

    def _host_ok(self):
        return True

    def _ip(self):
        return self.client_address[0]

    def _request(self, rid):
        tok = self.headers.get("X-CDAS-Direct") or ""
        S = self.S
        with S.lock:
            r = next((x for x in S.state["requests"] if x["id"] == rid), None)
        if not r or not r.get("direct") or not hmac.compare_digest(r["direct"], tok):
            return None, None
        inv = S.live_invite(r["invite"])
        return (r, inv) if inv else (None, None)

    def do_GET(self):
        m = re.fullmatch(r"/(dl|api/hashes)/([0-9a-f]{16})", self.path.split("?")[0])
        r, inv = self._request(m.group(2)) if m else (None, None)
        if not r:
            return self._send(403, {"error": "forbidden"})
        if m.group(1) == "dl":
            return self._download(inv, r["id"], how="direct")
        lay = r["status"] == "approved" and self.S.layout_for(r)
        if not lay or not lay.get("hashes"):
            return self._send(404, {"error": "not ready"})
        return self._send(200, {"seg": lay["seg"], "size": lay["size"], "etag": layout_etag(lay), "sha256": lay["hashes"]})

    def do_POST(self):
        return self._send(405, {"error": "not here"})

GUEST_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer"><title>Shared CD library</title>
<style>
:root{--bg:#0b0e15;--panel:#151a25;--line:#2a3142;--text:#eef1f7;--muted:#8d97ab;--acc:#4fd1ff;--acc2:#9b7bff;--ok:#34e3a0;--warn:#ffc552;--bad:#ff6478}
*{box-sizing:border-box}body{margin:0;font:15px/1.5 "Segoe UI",system-ui,sans-serif;background:var(--bg);color:var(--text)}
.wrap{max-width:980px;margin:0 auto;padding:28px 20px}
h1{font-size:26px;margin:0 0 4px}.muted{color:var(--muted)}
.card{background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:18px;margin-top:16px}
.in{width:100%;padding:12px 14px;border-radius:12px;border:1px solid var(--line);background:#0f131c;color:var(--text);font-size:18px;letter-spacing:.12em;text-transform:uppercase}
.btn{padding:10px 16px;border-radius:12px;border:1px solid var(--line);background:#1c2232;color:var(--text);cursor:pointer;font-weight:600;font-size:14px}
.btn.p{background:linear-gradient(120deg,var(--acc),var(--acc2));border:0;color:#06101d}
.btn:disabled{opacity:.45;cursor:default}
a.btn{display:inline-block;text-decoration:none}
.game{display:flex;gap:14px;align-items:flex-start;border-top:1px solid var(--line);padding:14px 0}
.game:first-child{border-top:0}
.cover{width:60px;height:80px;object-fit:cover;border-radius:10px;flex:none}
.disc{width:46px;height:46px;border-radius:50%;flex:none;background:conic-gradient(#4fd1ff,#9b7bff,#ff7ad9,#ffc552,#34e3a0,#4fd1ff);position:relative}
.disc::after{content:"";position:absolute;inset:17px;border-radius:50%;background:var(--panel)}
.b{display:inline-block;padding:2px 9px;border-radius:999px;font-size:12px;font-weight:700;margin-right:6px}
.ok{background:rgba(52,227,160,.14);color:var(--ok)}.warn{background:rgba(255,197,82,.15);color:var(--warn)}.bad{background:rgba(255,100,120,.15);color:var(--bad)}.info{background:rgba(79,209,255,.13);color:var(--acc)}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:8px}
select{padding:8px;border-radius:10px;background:#0f131c;color:var(--text);border:1px solid var(--line)}
table{width:100%;border-collapse:collapse;font-size:14px}td{padding:6px 4px;border-top:1px solid var(--line)}
a{color:var(--acc)}#msg{min-height:22px;margin-top:10px}
.rq{border-top:1px solid var(--line);padding:12px 0}.rq:first-child{border-top:0}
.rq-top{display:flex;gap:10px;align-items:center;flex-wrap:wrap;min-height:28px}.rq-top b{color:var(--text)}
.dm{display:flex;gap:12px;align-items:center;margin-top:8px;min-height:40px}
.ib{width:36px;height:36px;flex:none;display:inline-grid;place-items:center;border-radius:10px;border:1px solid var(--line);background:#1c2232;color:var(--text);cursor:pointer;padding:0}
.ib svg{width:16px;height:16px;fill:currentColor}.ib:hover:not(:disabled){border-color:var(--acc)}
.ib:disabled{color:#5d6679;background:#141927;cursor:default}.ib.p:not(:disabled){background:linear-gradient(120deg,var(--acc),var(--acc2));border:0;color:#06101d}
.btns{display:flex;gap:6px;flex:none}
.prog{flex:1;min-width:0}.bar{height:8px;border-radius:99px;background:#0f131c;border:1px solid var(--line);overflow:hidden}
.bar i{display:block;height:100%;width:0;background:linear-gradient(90deg,var(--acc),var(--acc2));transition:width .3s linear}
.dt{font-size:13px;margin-top:4px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-variant-numeric:tabular-nums;height:20px}
.dn{font-size:13px;min-height:20px;margin-top:4px}
@media(max-width:560px){.dm{flex-wrap:wrap}.prog{flex-basis:100%}}
</style></head><body><div class="wrap">
<h1>💿 Shared CD library</h1><div class="muted" id="sub">Private page. You need the code you were given.</div>
<div class="card" id="login" style="display:none">
  <label class="muted" for="code">Your code</label>
  <div class="row"><input class="in" id="code" placeholder="XXXX-XXXX-XXXX" autocomplete="off" spellcheck="false" maxlength="20"><button class="btn p" id="go">Open</button></div>
  <div id="msg" class="muted"></div>
</div>
<div id="main" style="display:none">
  <div class="card"><b>Your requests</b> <span class="muted">· the owner approves each one; approved downloads stay open for 48 hours</span><div id="reqs" class="muted" style="margin-top:8px">None yet.</div></div>
  <div class="card"><div class="row" style="justify-content:space-between;margin:0"><b>Library</b><span><input class="in" id="q" placeholder="Search" style="font-size:14px;letter-spacing:0;text-transform:none;width:220px;padding:8px 10px"> <button class="btn" id="out">Sign out</button></span></div><div id="lib"></div></div>
</div>
</div>
<script nonce="__NONCE__">
const $=s=>document.querySelector(s);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmtB=n=>{n=+n||0;const u=['B','KB','MB','GB'];let i=0;while(n>=1024&&i<3){n/=1024;i++}return(i?n.toFixed(1):n)+' '+u[i]};
async function api(p,b){const r=await fetch(p,b?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b),credentials:'same-origin'}:{credentials:'same-origin'});const j=await r.json().catch(()=>({}));if(!r.ok)throw new Error(j.error||('HTTP '+r.status));return j}
const BADGE={MOVIE:['info','Movie'],COMPLETED:['ok','Ready'],VERIFIED:['ok','Verified'],FILES_VERIFIED:['ok','Files verified'],REPAIRED:['warn','Repaired and verified'],PROTECTED:['ok','Verified (copy-protected disc)'],COMPLETED_WITH_ERRORS:['warn','Saved with errors'],ERRORS:['warn','Has errors'],IMPORTED:['info','Added (not in redump.org)'],FAILED:['bad','Failed'],FILES_ONLY:['info','Files only']};
const COPY_LABEL={original:'Original disc archive',fixed:'Repaired verified archive',patched:'Updated archive',files:'Game files',movie:'Movie MP4',music:'Music (FLAC)',book:'Book files',audio:'Music files'};
let LIB=[];
async function start(){const me=await api('/api/me');if(!me.signed_in){$('#login').style.display='';$('#main').style.display='none';$('#code').focus();return}
 $('#login').style.display='none';$('#main').style.display='';$('#sub').textContent='Signed in as '+me.name+'.';LIB=await api('/api/library');draw();reqs();}
function draw(){const q=$('#q').value.toLowerCase();const items=LIB.filter(p=>!q||p.title.toLowerCase().includes(q));
 $('#lib').innerHTML=items.length?items.map(p=>`<div class="game">${p.art?`<img class="cover" alt="" src="/art?p=${encodeURIComponent(p.package)}">`:'<div class="disc"></div>'}<div style="flex:1;min-width:0"><b style="font-size:16px">${esc(p.title)}</b>${p.discs.map(d=>{const b=BADGE[d.status]||['info',d.status||'In library'];
 return `<div class="row"><span class="muted">${p.kind==='book'?'Book':p.kind==='album'?'Album':p.kind==='collection'?'Collection':'Disc '+esc(d.disc)}</span><span class="b ${b[0]}">${esc(b[1])}</span>${d.redump?`<span class="muted" style="font-size:13px">${esc(d.redump)}</span>`:''}</div>
 ${d.verdict?`<div class="muted" style="font-size:13px">${esc(d.verdict)}</div>`:''}
 <div class="row"><select data-p="${esc(p.package)}" data-d="${esc(d.disc)}">${d.copies.map(c=>`<option value="${esc(c)}">${esc(COPY_LABEL[c]||'Completed archive')}${d.sizes&&d.sizes[c]?' · '+fmtB(d.sizes[c]):''}</option>`).join('')}</select><button class="btn" data-req>Request download</button></div>`}).join('')}</div></div>`).join(''):'<p class="muted">Nothing shared yet.</p>';
 document.querySelectorAll('[data-req]').forEach(b=>b.onclick=async()=>{const s=b.previousElementSibling;b.disabled=true;try{await api('/api/request',{package:s.dataset.p,disc:s.dataset.d,copy:s.value});b.textContent='Requested';reqs()}catch(e){b.textContent=e.message}});}
const ICON={start:'<path d="M5 3l12 7-12 7z"/>',pause:'<path d="M5 3h4v14H5zM11 3h4v14h-4z"/>',stop:'<path d="M4 4h12v12H4z"/>',
 restart:'<path d="M10 3a7 7 0 1 1-6.6 4.7l1.9.6A5 5 0 1 0 10 5v3L6 4l4-4z"/>',save:'<path d="M9 2h2v9l3-3 1.4 1.4L10 14.8 4.6 9.4 6 8l3 3zM3 16h14v2H3z"/>'};
const TIP={start:'Start or continue the download',pause:'Pause (keeps what has arrived)',stop:'Stop and delete what has arrived',
 restart:'Start again from the beginning',save:'Save the ZIP file to your computer'};
const SEG=8*1048576, DL={}, ROWS={};
let CAN=null;
function probe(){return new Promise(res=>{try{const w=new Worker('/dl-worker.js');const t=setTimeout(()=>{w.terminate();res(false)},4000);
 w.onmessage=e=>{clearTimeout(t);w.terminate();res(!!e.data.ok)};w.onerror=()=>{clearTimeout(t);res(false)};w.postMessage({cmd:'probe'})}catch(e){res(false)}})}
const KEY=id=>'cdas-dl-'+id, STORE=id=>'cdas-'+id+'.zip';
function mem(id){try{return JSON.parse(localStorage.getItem(KEY(id)))}catch(e){return null}}
function keep(id,m){if(m)localStorage.setItem(KEY(id),JSON.stringify(m));else localStorage.removeItem(KEY(id))}
const fmtT=s=>!isFinite(s)||s<=0?'':s<90?Math.ceil(s)+' s left':s<5400?Math.ceil(s/60)+' min left':(s/3600).toFixed(1)+' h left';
function dl(x){let d=DL[x.id];if(!d){d=DL[x.id]={id:x.id,st:'idle',got:0,msg:'',note:'',samples:[]};const m=mem(x.id);
  if(m){d.m=m;d.got=gotOf(m);d.st=m.finished?'done':'paused';if(m.running&&!m.finished)d.resume=true}}
 d.x=x;return d}
function gotOf(m){let g=0;const n=Math.ceil(m.size/SEG);for(let i=0;i<n;i++)g+=m.done[i]==='1'?Math.min(SEG,m.size-i*SEG):((m.part||{})[i]||0);return g}
function btn(k,cls){return `<button class="ib${cls||''}" data-k="${k}" title="${TIP[k]}" aria-label="${TIP[k]}"><svg viewBox="0 0 20 20" aria-hidden="true">${ICON[k]}</svg></button>`}
const STATUS={pending:'<span class="b info">Waiting for approval</span>',approved:'<span class="b ok">Approved</span>',denied:'<span class="b bad">Declined</span>',expired:'<span class="b warn">Expired</span>',revoked:'<span class="b bad">Withdrawn</span>'};
async function reqs(){let r=[];try{r=await api('/api/requests')}catch(e){return}
 const box=$('#reqs');if(!r.length){box.textContent='None yet.';return}
 if(!box.querySelector('.rq'))box.innerHTML='';
 if(CAN===null)CAN=await probe();
 r.forEach((x,i)=>{let row=ROWS[x.id];
  if(!row){row=ROWS[x.id]=document.createElement('div');row.className='rq';
   row.innerHTML=`<div class="rq-top"><b>${esc(x.title)}</b><span class="muted">disc ${esc(x.disc)}</span><span data-s></span></div><div data-dm></div>`}
  if(box.children[i]!==row)box.insertBefore(row,box.children[i]||null);
  row.querySelector('[data-s]').innerHTML=STATUS[x.status]||esc(x.status);
  const dmBox=row.querySelector('[data-dm]');
  const local=!!mem(x.id)||(DL[x.id]&&DL[x.id].st!=='idle');
  if(x.status!=='approved'&&!local){dmBox.innerHTML='';return}
  if(!CAN){dmBox.innerHTML=x.status==='approved'&&x.ready?`<div class="dm"><a class="btn" href="/dl/${esc(x.id)}" download>Download · ${fmtB(x.download_size)}</a><span class="muted" style="font-size:13px">One ZIP file. Your browser's download list can pause and resume it.</span></div>`:(x.status==='approved'?'<div class="dn muted">Getting the download ready…</div>':'');return}
  const d=dl(x);
  if(!dmBox.firstChild){dmBox.innerHTML=`<div class="dm"><div class="btns">${btn('start',' p')}${btn('pause')}${btn('stop')}${btn('restart')}${btn('save')}</div><div class="prog"><div class="bar"><i></i></div><div class="dt muted"></div></div></div><div class="dn muted"></div>`;
   dmBox.querySelectorAll('[data-k]').forEach(b=>b.onclick=()=>act(d,b.dataset.k));d.el=dmBox}
  paint(d);
  if(d.resume&&x.status==='approved'&&x.ready){d.resume=false;dlStart(d)}});
 for(const id in ROWS)if(!r.some(x=>x.id===id)){ROWS[id].remove();delete ROWS[id]}}
function paint(d){if(!d.el)return;const x=d.x,size=(d.m&&d.m.size)||x.download_size||0,ok=x.status==='approved';
 const on={start:ok&&x.ready&&(d.st==='idle'||d.st==='paused'||d.st==='error'),pause:d.st==='run',
  stop:d.st!=='idle'&&d.st!=='stopping',restart:ok&&x.ready&&d.st!=='idle'&&d.st!=='stopping',save:d.st==='done'};
 d.el.querySelectorAll('[data-k]').forEach(b=>{b.disabled=!on[b.dataset.k];if(b.dataset.k==='stop'){const t=d.st==='done'?'Remove the downloaded copy from this browser':TIP.stop;b.title=t;b.setAttribute('aria-label',t)}});
 const pct=size?Math.min(100,d.got/size*100):0;d.el.querySelector('.bar i').style.width=pct.toFixed(1)+'%';
 let t;
 if(d.st==='run'){const sp=speed(d);t=`${pct.toFixed(0)}% · ${fmtB(d.got)} of ${fmtB(size)}${sp?' · '+fmtB(sp)+'/s · '+fmtT((size-d.got)/sp):''}`}
 else if(d.st==='paused')t=`Paused at ${pct.toFixed(0)}% · ${fmtB(d.got)} of ${fmtB(size)}`;
 else if(d.st==='done')t=`Downloaded · ${fmtB(size)} · press Save to keep the ZIP`;
 else if(d.st==='stopping')t='Stopping…';
 else if(d.st==='error')t=`Stopped at ${pct.toFixed(0)}% · press Start to try again`;
 else if(!ok)t='';
 else if(!x.ready)t=x.preparing!=null?`Getting the download ready · ${Math.round(x.preparing*100)}%`:'Getting the download ready…';
 else t=`${fmtB(size)} · one ZIP file · press Start`;
 d.el.querySelector('.dt').textContent=t;
 d.el.querySelector('.dn').textContent=d.msg||(d.st==='done'?'The copy stays in this browser until you remove it with the stop button.':ok?'':'This approval has ended; ask again to download the rest.')}
function speed(d){const s=d.samples;if(s.length<2)return 0;const a=s[0],b=s[s.length-1];return b.t>a.t?(b.g-a.g)/((b.t-a.t)/1000):0}
async function act(d,k){
 if(k==='start')return dlStart(d);
 if(k==='pause'){if(d.w){d.w.postMessage({cmd:'pause'})}return}
 if(k==='stop')return dlStop(d);
 if(k==='restart'){await dlStop(d);return dlStart(d)}
 if(k==='save')return dlSave(d)}
async function dlStart(d){if(d.st==='run'||!d.x.ready)return;const x=d.x;
 if(d.m&&(d.m.etag!==x.etag||d.m.size!==x.download_size)){await dlStop(d);d.msg='The shared copy changed, so the download starts over.'}
 if(!d.m){try{const e=await navigator.storage.estimate();const room=(e.quota||0)-(e.usage||0);
   if(room&&room<x.download_size+64*1048576){d.st='error';d.msg=`This browser can store ${fmtB(room)} more, but this disc needs ${fmtB(x.download_size)}. Free some disk space and press Start again.`;return paint(d)}}catch(e){}
  try{await navigator.storage.persist()}catch(e){}
  d.m={size:x.download_size,etag:x.etag,done:'0'.repeat(Math.ceil(x.download_size/SEG)),name:x.filename};d.got=0}
 d.m.running=true;keep(d.id,d.m);d.st='run';d.samples=[{t:Date.now(),g:d.got}];if(!d.msg.startsWith('The shared'))d.msg='';paint(d);
 const w=d.w=new Worker('/dl-worker.js');
 w.onmessage=e=>{const m=e.data;
  if(m.type==='bytes'){if(d.msg.startsWith('Waiting'))d.msg='';d.got+=m.n;const now=Date.now();d.samples.push({t:now,g:d.got});while(d.samples.length>2&&now-d.samples[0].t>6000)d.samples.shift();if(!d.pt||now-d.pt>250){d.pt=now;paint(d)}}
  else if(m.type==='seg'){d.m.done=d.m.done.slice(0,m.i)+'1'+d.m.done.slice(m.i+1);if(d.m.part)delete d.m.part[m.i];keep(d.id,d.m)}
  else if(m.type==='part'){(d.m.part=d.m.part||{})[m.i]=m.got;keep(d.id,d.m)}
  else if(m.type==='retry'){d.msg=`Connection trouble (${m.msg}); trying again in ${m.wait} s.`;paint(d)}
  else if(m.type==='wait'){d.msg=m.msg.charAt(0).toUpperCase()+m.msg.slice(1)+'.';paint(d)}
  else{w.terminate();d.w=null;d.m.running=false;d.got=gotOf(d.m);
   if(m.type==='done'){d.m.finished=true;d.st='done';d.msg='';keep(d.id,d.m);paint(d);dlSave(d)}
   else if(m.type==='paused'){keep(d.id,d.m);d.st=d.stopping?'stopping':'paused';d.msg='';paint(d)}
   else if(m.type==='changed'){keep(d.id,d.m);d.st='paused';dlStop(d).then(()=>{d.msg='The shared copy changed, so the download starts over.';dlStart(d)})}
   else{keep(d.id,d.m);d.st='error';d.msg='Stopped: '+m.msg+'.';paint(d)}
   if(d.onend){const f=d.onend;d.onend=null;f()}}};
 w.onerror=e=>{e.preventDefault&&e.preventDefault();if(d.w===w){w.terminate();d.w=null;d.m.running=false;keep(d.id,d.m);d.st='error';d.msg='The download helper stopped unexpectedly.';paint(d);if(d.onend){const f=d.onend;d.onend=null;f()}}};
 w.postMessage({cmd:'start',url:'/dl/'+d.id,store:STORE(d.id),size:d.m.size,seg:SEG,etag:d.m.etag,done:d.m.done,part:d.m.part||{}})}
async function dlStop(d){if(d.w){d.stopping=true;d.st='stopping';paint(d);await new Promise(r=>{d.onend=r;d.w.postMessage({cmd:'pause'})});d.stopping=false}
 try{const root=await navigator.storage.getDirectory();await root.removeEntry(STORE(d.id))}catch(e){}
 if(d.url){URL.revokeObjectURL(d.url);d.url=null}
 keep(d.id,null);d.m=null;d.got=0;d.st='idle';d.msg='';paint(d)}
async function dlSave(d){try{const root=await navigator.storage.getDirectory();const f=await (await root.getFileHandle(STORE(d.id))).getFile();
  if(d.url)URL.revokeObjectURL(d.url);d.url=URL.createObjectURL(f);const a=document.createElement('a');a.href=d.url;a.download=(d.m&&d.m.name)||'download.zip';document.body.appendChild(a);a.click();a.remove()}
 catch(e){d.msg='Could not save the file: '+e.message;paint(d)}}
$('#go').onclick=async()=>{$('#msg').textContent='Checking…';try{await api('/api/login',{code:$('#code').value});$('#msg').textContent='';start()}catch(e){$('#msg').textContent=e.message}};
$('#code').addEventListener('keydown',e=>{if(e.key==='Enter')$('#go').click()});
$('#out').onclick=async()=>{await api('/api/logout',{});location.reload()};
$('#q').oninput=draw;
setInterval(()=>{if($('#main').style.display==='')reqs()},5000);
start().catch(e=>{$('#sub').textContent=e.message});
</script></body></html>
"""


# The download manager's worker. It owns one download at a time: fetches 8 MiB segments with Range requests,
# three at once, and writes each straight to its place in a file in the browser's private storage (OPFS,
# through a sync access handle, so nothing is copied and nothing is held in memory). A segment counts as done
# only after its bytes are flushed, so a closed tab or a crash costs at most the segments that were in flight.
DOWNLOAD_WORKER = r"""'use strict';
let job = null;
const sleep = ms => new Promise(r => setTimeout(r, ms));
onmessage = e => {
  const m = e.data || {};
  if (m.cmd === 'probe') {
    postMessage({type: 'probe', ok: !!(self.navigator && navigator.storage && navigator.storage.getDirectory &&
      self.FileSystemFileHandle && 'createSyncAccessHandle' in FileSystemFileHandle.prototype)});
  } else if (m.cmd === 'start' && !job) {
    job = {stop: false, ctl: new AbortController()};
    run(m, job).catch(err => postMessage({type: 'error', msg: String(err && err.message || err)}))
               .finally(() => { job = null; });
  } else if (m.cmd === 'pause' && job) {
    job.stop = true; job.ctl.abort();
  }
};
async function run(m, j) {
  const root = await navigator.storage.getDirectory();
  const fh = await root.getFileHandle(m.store, {create: true});
  const h = await fh.createSyncAccessHandle();
  let fatal = null;
  try {
    if (h.getSize() !== m.size) h.truncate(m.size);
    const n = Math.ceil(m.size / m.seg);
    const queue = [];
    for (let i = 0; i < n; i++) if (m.done[i] !== '1') queue.push(i);
    const lane = async () => {
      while (!j.stop && !fatal && queue.length) {
        const i = queue.shift();
        try { await segment(i); } catch (err) {
          if (!j.stop) { fatal = err; j.stop = true; j.ctl.abort(); }   // one hard error stops every lane
        }
      }
    };
    const segment = async i => {
      const a = i * m.seg, b = Math.min(m.size, a + m.seg) - 1;
      let got = Math.min((m.part && m.part[i]) || 0, b - a + 1), saved = got;   // goes on where it stopped
      const mark = () => { h.flush(); saved = got; postMessage({type: 'part', i: i, got: got}); };
      for (let tries = 0; ; tries++) {
        if (j.stop) return;
        try {
          if (got > b - a) { h.flush(); postMessage({type: 'seg', i: i}); return; }
          const from = a + got;
          const r = await fetch(m.url, {headers: {Range: 'bytes=' + from + '-' + b}, credentials: 'same-origin',
                                        cache: 'no-store', signal: j.ctl.signal});
          if (r.status === 403 || r.status === 404) {
            const t = await r.json().catch(() => ({}));
            throw Object.assign(new Error(t.error || ('HTTP ' + r.status)), {final: true});
          }
          if (r.status === 503) {                        // getting ready, or every upload slot is busy: wait our turn
            const t = await r.json().catch(() => ({}));
            postMessage({type: 'wait', msg: t.error || 'waiting'});
            await sleep(t.queue ? 10000 : 5000); tries--; continue;
          }
          if (r.status !== 206) throw new Error('the server answered HTTP ' + r.status);
          const tag = r.headers.get('ETag');
          if (m.etag && tag && tag !== m.etag) throw Object.assign(new Error('changed'), {final: true, changed: true});
          if (r.headers.get('Content-Range') !== 'bytes ' + from + '-' + b + '/' + m.size)
            throw new Error('the server sent the wrong part of the file');
          const rd = r.body.getReader();
          for (;;) {
            const {done, value} = await rd.read();
            if (done) break;
            if (got + value.length > b - a + 1) throw new Error('the server sent too much');
            h.write(value, {at: a + got});
            got += value.length;
            postMessage({type: 'bytes', n: value.length});
            if (got - saved >= 1048576) mark();          // every MiB is kept, even if the tab is closed
          }
          if (got !== b - a + 1) throw new Error('the connection dropped in the middle of a segment');
          h.flush();
          postMessage({type: 'seg', i: i});
          return;
        } catch (err) {
          if (got > saved) mark();                         // what arrived is good: keep it for the next try
          if (j.stop || err.final) throw err;
          if (tries >= 7) throw new Error('the connection keeps dropping (' + (err.message || err) + ')');
          const wait = Math.min(60, 2 ** (tries + 1));
          postMessage({type: 'retry', wait: wait, msg: String(err.message || err)});
          await sleep(wait * 1000);
        }
      }
    };
    await Promise.all([lane(), lane(), lane()]);
    h.flush();
  } finally {
    h.close();
  }
  if (fatal && fatal.changed) postMessage({type: 'changed'});
  else if (fatal) postMessage({type: 'error', msg: String(fatal.message || fatal), final: !!fatal.final});
  else if (j.stop) postMessage({type: 'paused'});
  else postMessage({type: 'done'});
}
"""
