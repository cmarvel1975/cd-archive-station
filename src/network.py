"""Friends' libraries, station to station: browse and search the libraries your friends share with you, queue
discs, and download them straight from their PC into your own library (like the file-sharing apps of
the Napster / eMule days, but only between people who invited each other).

How it fits together
* A friend shares their library (share.py: a private Cloudflare link and an invite code they made for you).
  You add that link and code here once. The code is kept like other secrets (DPAPI on Windows, the
  desktop keyring on Linux); the friend list in network.json never holds it.
* This station signs in to theirs exactly like the browser guest page does, reads their library, and asks
  for discs. Nothing moves until they approve (or they marked you as a trusted friend, which approves at once).
* A download is one ZIP per disc, fetched in segments with Range requests, three at a time, into
  <library>/incoming/<id>.zip.part. Pause keeps every finished piece (also across a restart of the app),
  Start goes on from there, Stop throws the partial file away, Restart starts over.
* A finished ZIP is CRC-tested, unpacked, and filed: a disc image goes through importer.py (the library's
  own BIN/CUE or ISO, checked against redump.org), other copies go into their copy folder.
* Uploads are limited to a few at once by the sharing side; the others wait in a queue and see their place.
"""
import hashlib
import http.client
import json
import os
import re
import secrets
import hostos
import shutil
import threading
import time
import urllib.parse
import zipfile

SEGMENT = 8 << 20
LANES = 3
REFRESH_S = 120
STATES_RUNNING = ("requesting", "waiting", "connecting", "queued_there", "downloading", "checking", "filing")


COPY_NAMES = ("original", "fixed", "patched", "files", "movie", "music", "book", "audio")
_PKG = re.compile(r"(?:movies/|books/(?:[A-Za-z0-9_]{1,40}/)?)?[A-Za-z0-9][A-Za-z0-9_.-]{0,99}")   # books/<Folder>/<Book> too
MAX_JSON = 4 << 20          # a friend's reply (library list, requests) never needs more than this
ZIP_SLACK = 64 << 20        # ZIP headers and directory on top of the files' own size
MAX_DISC = 10 << 30         # the biggest disc there is (DVD-9, 8.5 GB) with room to spare
MAX_AUDIO = 512 << 30       # a whole music collection (RAP US is about 76 GB)


def max_size(copy):
    """The biggest download a friend's station may announce for this copy."""
    return MAX_AUDIO if copy == "audio" else MAX_DISC


def valid_package(p):
    """A friend's package name is used to make folders here, so only plain names pass (no paths, no dots-only).
    Audio Library items are audio/<Artist>/<Album> or audio/<Collection>, each part a name every PC accepts."""
    if isinstance(p, str) and p.startswith("audio/"):
        import audiolib
        parts = p[6:].split("/")
        return 1 <= len(parts) <= 2 and all(x and audiolib.clean(x) == x and ".." not in x for x in parts)
    return isinstance(p, str) and bool(_PKG.fullmatch(p)) and ".." not in p


def clean_url(u):
    """A friend's share link: an https://<name>.trycloudflare.com link (http just for this PC, for tests).
    Returns scheme://host[:port]. Anything else would send the invite code somewhere it doesn't belong."""
    u = str(u or "").strip()
    m = re.match(r"^(https?)://([A-Za-z0-9.-]+)(?::(\d{1,5}))?/?(?:\?.*)?$", u)
    if not m:
        raise ValueError("That doesn't look like a share link (it starts with https://).")
    scheme, host, port = m.group(1).lower(), m.group(2).lower(), m.group(3)
    local = host in ("127.0.0.1", "localhost")
    if scheme == "http" and not local:
        raise ValueError("Share links start with https://.")
    if scheme == "https" and not local and not re.fullmatch(r"[a-z0-9-]+\.trycloudflare\.com", host):
        raise ValueError("Share links look like https://some-words.trycloudflare.com (copy the whole link your friend sent).")
    return f"{scheme}://{host}" + (f":{port}" if port else "")


def clean_name(s, n=60):
    return re.sub(r"[\x00-\x1f<>\x7f]", "", str(s or "")).strip()[:n]


def check_zip(z, size):
    """A downloaded disc ZIP before it is tested or unpacked: sharing only ever sends stored (uncompressed) files,
    so anything packed, or files adding up to more than the ZIP itself, is not ours (a ZIP bomb)."""
    infos = z.infolist()
    if len(infos) > 20000:
        raise ValueError("the download holds too many files; not unpacked")
    if any(i.compress_type != zipfile.ZIP_STORED for i in infos):
        raise ValueError("the download isn't a CD Archive Station disc ZIP (packed files); not unpacked")
    if sum(i.file_size for i in infos) > size:
        raise ValueError("the download claims more data than it holds; not unpacked")


def merge(ranges, a, b):
    """Add [a, b] (inclusive) to sorted, merged ranges."""
    out = []
    for x, y in sorted(ranges + [[a, b]]):
        if out and x <= out[-1][1] + 1:
            out[-1][1] = max(out[-1][1], y)
        else:
            out.append([x, y])
    return out


def have(ranges):
    return sum(b - a + 1 for a, b in ranges)


def missing(ranges, total, seg=SEGMENT):
    """Byte ranges still to fetch, cut into segments."""
    out, pos = [], 0
    for a, b in sorted(ranges) + [[total, total]]:
        while pos < a:
            e = min(a, pos + seg) - 1
            out.append((pos, e))
            pos = e + 1
        pos = max(pos, b + 1)
    return out


def cut(ranges, a, b):
    """Take [a, b] (inclusive) out of sorted, merged ranges."""
    out = []
    for x, y in ranges:
        if y < a or x > b:
            out.append([x, y])
            continue
        if x < a:
            out.append([x, a - 1])
        if y > b:
            out.append([b + 1, y])
    return out


class FriendError(Exception):
    pass


class Client:
    """Talks to a friend's sharing page the way the browser guest page does."""

    def __init__(self, url, code, timeout=30):
        self.url, self.code, self.timeout = clean_url(url), code, timeout
        p = urllib.parse.urlsplit(self.url)
        self.https, self.host, self.port = p.scheme == "https", p.hostname, p.port
        self.sid = None
        self.refused = 0

    def _conn(self, timeout=None):
        cls = http.client.HTTPSConnection if self.https else http.client.HTTPConnection
        return cls(self.host, self.port, timeout=timeout or self.timeout)

    def _req(self, method, path, body=None, headers=None, stream=False, retry=True):
        h = {"Host": self.host, "User-Agent": "CDArchiveStation-network"}
        if self.sid:
            h["Cookie"] = f"cdas_s={self.sid}"
        h.update(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        c = self._conn()
        try:
            c.request(method, path, body=data, headers=h)
            r = c.getresponse()
        except (OSError, http.client.HTTPException) as e:
            c.close()
            raise FriendError(f"can't reach their station ({e.__class__.__name__}): is their sharing on?") from e
        if r.status == 401 and retry and path != "/api/login" and self.code:
            r.read()
            c.close()
            self.login()
            return self._req(method, path, body, headers, stream, retry=False)
        if stream:
            return r, c
        try:
            raw = r.read(MAX_JSON + 1)
            if len(raw) > MAX_JSON:
                raise FriendError("their station sent far more than expected")
        finally:
            c.close()
        try:
            js = json.loads(raw or b"null")
        except ValueError:
            js = None
        return r.status, dict(r.getheaders()), js

    def login(self):
        self.sid = None
        if self.refused and time.time() - self.refused < 1800:
            raise FriendError("their station refused the code: ask your friend for a new one (Edit the friend)")
        st, hdr, js = self._req("POST", "/api/login", {"code": self.code})
        if st == 403 and "Too many" not in str((js or {}).get("error")):
            self.refused = time.time()             # a wrong or revoked code: don't keep knocking every refresh
        if st != 200:
            raise FriendError((js or {}).get("error") or f"sign-in refused ({st})")
        m = re.search(r"cdas_s=([A-Za-z0-9_\-]+)", hdr.get("Set-Cookie", ""))
        if not m:
            raise FriendError("their station didn't start a session")
        self.sid = m.group(1)

    def get(self, path):
        st, _, js = self._req("GET", path)
        if st != 200:
            raise FriendError((js or {}).get("error") if isinstance(js, dict) else f"error {st}")
        return js

    def me(self):
        return self.get("/api/me")

    def library(self):
        return self.get("/api/library")

    def requests(self):
        return self.get("/api/requests")

    def ask(self, package, disc, copy, note=""):
        st, _, js = self._req("POST", "/api/request", {"package": package, "disc": str(disc), "copy": copy, "note": note})
        if st != 200 or not (js or {}).get("ok"):
            raise FriendError((js or {}).get("error") or f"request refused ({st})")
        return js

    def open_range(self, rid, a, b, etag=""):
        h = {"Range": f"bytes={a}-{b}"}
        if etag:
            h["If-Range"] = etag                     # their copy changed? then the whole new ZIP comes back (200), not a piece
        r, c = self._req("GET", f"/dl/{rid}", headers=h, stream=True)
        return r, c


class Network:
    """Friend list, library cache, search and the download queue. Persistent state in network.json."""

    def __init__(self, state_path, library_root, file_download, get_secret, set_secret, log=None, segment=SEGMENT,
                 have_local=None):
        self.state_path = state_path
        self.library_root = library_root        # callable -> library folder (incoming/ goes there)
        self.file_download = file_download      # callable(transfer, unpacked_folder) -> {"status", "dest", "notes"}
        self.get_secret, self.set_secret = get_secret, set_secret
        self.log = log or (lambda m: None)
        self.segment = segment
        self.have_local = have_local or (lambda package, disc, copy: False)   # already in my library?
        self.lock = threading.RLock()
        self.state = {"friends": [], "transfers": [], "max_active": 2}
        try:
            with open(state_path, encoding="utf-8") as f:
                self.state.update(json.load(f))
        except (OSError, ValueError):
            pass
        for t in self.state["transfers"]:                   # anything that was running when the app closed
            if t["state"] in STATES_RUNNING:
                t["state"], t["message"] = "queued", "picks up where it stopped"
            t["speed"] = 0
        self.cache = {}                                     # friend id -> {online, ping, library, error, checked}
        self.clients = {}
        self.board_checked = {}                             # friend id -> last look at their link notice
        self.workers = {}                                   # transfer id -> thread
        self.flags = {}                                     # transfer id -> "pause" | "stop" | "restart"
        self._stop = threading.Event()
        self._thread = None

    # ------------------------------------------------------------------ state
    def save(self):
        with self.lock:
            tmp = self.state_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.state, f, indent=1)
            os.replace(tmp, self.state_path)

    def friend(self, fid):
        return next((f for f in self.state["friends"] if f["id"] == fid), None)

    def transfer(self, tid):
        return next((t for t in self.state["transfers"] if t["id"] == tid), None)

    def client(self, fid):
        f = self.friend(fid)
        if not f:
            raise FriendError("that friend was removed")
        c = self.clients.get(fid)
        if not c or c.url != f["url"]:
            c = self.clients[fid] = Client(f["url"], self.get_secret("friend_" + fid))
        return c

    # ------------------------------------------------------------------ friends
    def add_friend(self, url, code, name=""):
        url = clean_url(url)
        code = re.sub(r"[^A-Za-z0-9-]", "", str(code or "")).upper()[:40]
        if len(code.replace("-", "")) < 8:
            raise ValueError("Type the invite code your friend sent with the link.")
        c = Client(url, code)
        c.login()                                          # proves link + code before anything is saved
        me = c.me()
        fid = secrets.token_hex(6)
        f = {"id": fid, "name": clean_name(name) or clean_name(me.get("station")) or url.split("//")[1].split(".")[0],
             "url": url, "added": time.time()}
        self.set_secret("friend_" + fid, code)
        with self.lock:
            same = next((x for x in self.state["friends"] if x["url"] == url), None)
            if same:                                       # a new code for a friend already listed
                self.set_secret("friend_" + same["id"], code)
                self.clients.pop(same["id"], None)
                self.set_secret("friend_" + fid, "")
                f = same
            else:
                self.state["friends"].append(f)
            self.save()
        self.clients[f["id"]] = c
        self.log(f"added friend {f['name']} ({url})")
        self.refresh(f["id"])
        return f

    def update_friend(self, fid, url=None, code=None, name=None):
        f = self.friend(fid)
        if not f:
            raise ValueError("no such friend")
        if url:
            f["url"] = clean_url(url)
        if code:
            self.set_secret("friend_" + fid, re.sub(r"[^A-Za-z0-9-]", "", str(code)).upper()[:40])
        if name:
            f["name"] = clean_name(name) or f["name"]
        self.clients.pop(fid, None)
        self.save()
        self.refresh(fid)
        return f

    def remove_friend(self, fid):
        with self.lock:
            f = self.friend(fid)
            if not f:
                return False
            for t in self.state["transfers"]:
                if t["friend"] == fid and t["state"] not in ("done", "error", "stopped"):
                    self.flags[t["id"]] = "stop"
            self.state["friends"] = [x for x in self.state["friends"] if x["id"] != fid]
            self.save()
        self.set_secret("friend_" + fid, "")
        self.set_secret("beacon_" + fid, "")
        self.cache.pop(fid, None)
        self.clients.pop(fid, None)
        self.log(f"removed friend {f['name']}")
        return True

    def refresh(self, fid=None):
        for f in list(self.state["friends"]):
            if fid and f["id"] != fid:
                continue
            try:
                self._refresh_one(f)
            except FriendError as e:
                try:
                    moved = self._follow_link(f)
                except Exception:                    # noqa: BLE001  the board is a bonus: never break refresh
                    moved = False
                if moved:
                    try:
                        self._refresh_one(f)
                        continue
                    except FriendError as e2:
                        e = e2
                old = self.cache.get(f["id"], {})
                self.cache[f["id"]] = {"online": False, "ping": None, "library": old.get("library", []),
                                       "error": str(e), "checked": time.time()}

    def _refresh_one(self, f):
        t0 = time.time()
        c = self.client(f["id"])
        me = c.me()
        if not me.get("signed_in"):
            c.login()
            me = c.me()
        lib = c.library()
        lib = [p for p in (lib if isinstance(lib, list) else []) if isinstance(p, dict) and valid_package(p.get("package"))]
        self.cache[f["id"]] = {"online": True, "ping": round((time.time() - t0) * 1000 / 3), "library": lib,
                               "station": clean_name(me.get("station")), "version": clean_name(me.get("version"), 20),
                               "slots": me.get("slots"), "error": "", "checked": time.time()}
        f["last_seen"] = time.time()
        self._keep_beacon(f, me.get("beacon"))

    def _keep_beacon(self, f, b):
        """Remember where the friend posts their next link (see beacon.py); the key goes with the secrets."""
        import beacon
        ok = (isinstance(b, dict) and beacon.clean_server(b.get("server")) and beacon.valid_key(b.get("key"))
              and b.get("topic") == beacon.topic(b["key"]))
        with self.lock:
            if ok:
                new = {"server": beacon.clean_server(b["server"]), "topic": b["topic"]}
                if f.get("beacon") != new or self.get_secret("beacon_" + f["id"]) != b["key"]:
                    f["beacon"] = new
                    self.set_secret("beacon_" + f["id"], b["key"])
                    self.save()
            elif "beacon" in f:
                f.pop("beacon")
                self.set_secret("beacon_" + f["id"], "")
                self.save()

    def _follow_link(self, f):
        """Their link stopped answering: read their sealed notice and move to the newer link. True if moved."""
        import beacon
        b, key = f.get("beacon"), self.get_secret("beacon_" + f["id"])
        if not b or not key or time.time() - self.board_checked.get(f["id"], 0) < 60:
            return False
        self.board_checked[f["id"]] = time.time()
        n = beacon.latest(b["server"], key)
        if not n or not isinstance(n.get("url"), str) or n["t"] <= f.get("link_t", 0):
            return False
        try:
            url = clean_url(n["url"])
        except ValueError:
            return False
        if url == f["url"]:
            return False
        with self.lock:
            f["url"], f["link_t"] = url, n["t"]
            self.clients.pop(f["id"], None)
            self.save()
        self.log(f"{f['name']} started sharing again at a new link; following it ({url})")
        return True

    # ------------------------------------------------------------------ search
    def search(self, q="", friend=None, verified_only=False):
        words = [w for w in re.split(r"\s+", str(q or "").lower()) if w]
        out = []
        for f in self.state["friends"]:
            if friend and f["id"] != friend:
                continue
            c = self.cache.get(f["id"], {})
            for p in c.get("library", []):
                if not valid_package(p.get("package")):
                    continue
                hay = (p.get("title", "") + " " + p.get("package", "")).lower()
                if words and not all(w in hay for w in words):
                    continue
                for d in p.get("discs", []):
                    if verified_only and d.get("status") not in ("VERIFIED", "PROTECTED", "REPAIRED", "FILES_VERIFIED"):
                        continue
                    for cp in d.get("copies", []):
                        if cp not in COPY_NAMES:
                            continue
                        out.append({"friend": f["id"], "friend_name": f["name"], "online": c.get("online", False),
                                    "ping": c.get("ping"), "package": p["package"], "title": p.get("title") or p["package"],
                                    "kind": p.get("kind", "game"), "disc": d["disc"], "copy": cp,
                                    "size": (d.get("sizes") or {}).get(cp, 0), "status": d.get("status"),
                                    "redump": d.get("redump") or "", "have": self.in_queue(f["id"], p["package"], d["disc"], cp)})
        out.sort(key=lambda r: (r["title"].lower(), int(r["disc"]), r["copy"], not r["online"]))
        return out

    def in_queue(self, fid, package, disc, copy):
        t = next((t for t in self.state["transfers"] if t["friend"] == fid and t["package"] == package
                  and str(t["disc"]) == str(disc) and t["copy"] == copy and t["state"] not in ("stopped", "error")), None)
        return t["state"] if t else ""

    # ------------------------------------------------------------------ queue
    def add_download(self, fid, package, disc, copy):
        f = self.friend(fid)
        if not f:
            raise ValueError("no such friend")
        if not valid_package(package) or copy not in COPY_NAMES or not str(disc).isdigit():
            raise ValueError("That isn't a disc this station can download.")
        hit = next((r for r in self.search(friend=fid) if r["package"] == package and str(r["disc"]) == str(disc)
                    and r["copy"] == copy), None)
        if not hit:
            raise ValueError("That disc isn't in their shared library (any more).")
        if self.have_local(package, int(disc), copy):
            raise ValueError(f"{hit['title']} disc {disc} is already in your library.")
        with self.lock:
            dup = next((t for t in self.state["transfers"] if t["friend"] == fid and t["package"] == package
                        and str(t["disc"]) == str(disc) and t["copy"] == copy and t["state"] not in ("stopped", "error", "done")), None)
            if dup:
                return dup
            t = {"id": secrets.token_hex(6), "friend": fid, "friend_name": f["name"], "package": package,
                 "title": clean_name(hit["title"], 120), "kind": hit["kind"], "disc": int(disc), "copy": copy, "size": hit["size"],
                 "total": 0, "done": [], "etag": "", "rid": "", "state": "queued", "message": "", "speed": 0,
                 "added": time.time(), "order": max([x.get("order", 0) for x in self.state["transfers"]] + [0]) + 1,
                 "result": None}
            self.state["transfers"].append(t)
            self.save()
        self.log(f"queued {t['title']} disc {disc} ({copy}) from {f['name']}")
        return t

    def action(self, tid, what):
        with self.lock:
            t = self.transfer(tid)
            if not t:
                raise ValueError("no such download")
            running = tid in self.workers and self.workers[tid].is_alive()
            if what == "pause":
                if running:
                    self.flags[tid] = "pause"
                elif t["state"] == "queued":
                    t["state"] = "paused"
            elif what == "start":
                if t["state"] in ("paused", "error", "stopped", "denied", "expired"):
                    if t["state"] in ("stopped",):
                        t["done"] = []
                    t["state"], t["message"], t["retry_at"] = "queued", "", 0
            elif what in ("stop", "restart"):
                if running:
                    self.flags[tid] = what
                else:
                    self._discard(t)
                    t["state"] = "queued" if what == "restart" else "stopped"
                    t["message"] = ""
            elif what == "remove":
                if running:
                    self.flags[tid] = "stop"
                else:
                    self._discard(t)
                self.state["transfers"] = [x for x in self.state["transfers"] if x["id"] != tid]
            elif what in ("up", "down"):
                q = sorted(self.state["transfers"], key=lambda x: x.get("order", 0))
                i = q.index(t)
                j = i - 1 if what == "up" else i + 1
                if 0 <= j < len(q):
                    q[i]["order"], q[j]["order"] = q[j].get("order", 0), q[i].get("order", 0)
            else:
                raise ValueError("unknown action")
            self.save()
        return True

    def clear_finished(self):
        with self.lock:
            self.state["transfers"] = [t for t in self.state["transfers"] if t["state"] not in ("done", "stopped")]
            self.save()

    def part_path(self, t):
        return os.path.join(self.library_root(), "incoming", t["id"] + ".zip.part")

    def _discard(self, t):
        for p in (self.part_path(t), self.part_path(t)[:-9] + ".unpack"):
            if os.path.isdir(p):
                hostos.rmtree(p, ignore_errors=True)
            elif os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
        t.update(done=[], total=0, etag="", speed=0)

    # ------------------------------------------------------------------ engine
    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop_all(self, wait=5.0):
        """Pause every download and wait (up to `wait` s) for each to save where it stopped; without the wait a
        restart right after could read the older saved state and bring a paused download back as queued."""
        self._stop.set()
        for tid in list(self.workers):
            self.flags[tid] = "pause"
        end = time.time() + wait
        for th in list(self.workers.values()):
            if th is not threading.current_thread():
                th.join(max(0, end - time.time()))

    def _loop(self):
        last_refresh = 0
        while not self._stop.is_set():
            try:
                if time.time() - last_refresh > REFRESH_S and self.state["friends"]:
                    last_refresh = time.time()
                    threading.Thread(target=self.refresh, daemon=True).start()
                self.tick()
            except Exception as e:                          # noqa: BLE001  the queue must keep running
                self.log(f"download queue: {e}")
            self._stop.wait(1)

    def tick(self):
        with self.lock:
            for tid in [k for k, w in self.workers.items() if not w.is_alive()]:
                self.workers.pop(tid, None)
            room = int(self.state.get("max_active", 2)) - len(self.workers)
            for t in sorted(self.state["transfers"], key=lambda x: x.get("order", 0)):
                if room <= 0:
                    break
                if t["state"] == "queued" and t["id"] not in self.workers and self.friend(t["friend"]) \
                        and t.get("retry_at", 0) <= time.time():
                    self.flags.pop(t["id"], None)
                    w = threading.Thread(target=self._run, args=(t,), daemon=True)
                    self.workers[t["id"]] = w
                    t["state"] = "requesting"
                    w.start()
                    room -= 1

    def _set(self, t, state, message=""):
        with self.lock:
            t["state"], t["message"] = state, message
            self.save()

    def _flag(self, t):
        return self.flags.get(t["id"])

    def _run(self, t):
        try:
            self._work(t)
        except FriendError as e:
            with self.lock:
                t["retry_at"] = time.time() + 30
            self._set(t, "queued" if not self._flag(t) else "paused", f"{e}; trying again soon")
        except Exception as e:                              # noqa: BLE001  shown on the row
            self._set(t, "error", str(e))
        finally:
            t["speed"] = 0
            fl = self.flags.pop(t["id"], None)
            with self.lock:
                if fl == "stop":
                    self._discard(t)
                    t["state"], t["message"] = "stopped", ""
                elif fl == "restart":
                    self._discard(t)
                    t["state"], t["message"] = "queued", "starting over"
                elif fl == "pause" and t["state"] not in ("done", "error"):
                    t["state"], t["message"] = "paused", ""
                if any(x["id"] == t["id"] for x in self.state["transfers"]):
                    self.save()

    def _work(self, t):
        c = self.client(t["friend"])
        # 1. ask (or find the request we made before)
        if not t["rid"]:
            self._set(t, "requesting", "asking your friend's station")
            js = c.ask(t["package"], t["disc"], t["copy"], note="from CD Archive Station")
            rid = js.get("id") if isinstance(js.get("id"), str) else ""
            if not rid:                              # an older station: find it by package (or title) in its list
                reqs = c.requests()
                mine = next((r for r in reqs if r.get("package", t["package"]) == t["package"] and r["title"] == t["title"]
                             and str(r["disc"]) == str(t["disc"]) and r["copy"] == t["copy"]
                             and r["status"] in ("pending", "approved")), None)
                rid = mine["id"] if mine else ""
            if not re.fullmatch(r"[0-9a-f]{16}", rid or ""):
                raise FriendError("their station didn't take the request")
            t["rid"] = rid
            self.save()
        # 2. wait for approval and the prepared ZIP
        while True:
            if self._flag(t):
                return
            r = next((x for x in c.requests() if x["id"] == t["rid"]), None)
            if not r or r["status"] in ("expired", "revoked"):
                t["rid"] = ""
                raise FriendError("the approval ran out; asking again")
            if r["status"] == "denied":
                self._set(t, "denied", "your friend said no to this one")
                return
            if r["status"] == "pending":
                self._set(t, "waiting", "waiting for your friend to approve it")
            elif not r.get("ready"):
                pct = r.get("preparing")
                self._set(t, "waiting", "your friend's station is getting it ready" + (f" ({pct * 100:.0f}%)" if pct else ""))
            else:
                if t["etag"] and r.get("etag") and r["etag"] != t["etag"]:
                    self._discard(t)                         # their copy changed: the old pieces don't fit
                    t["message"] = "their copy changed, starting over"
                size = r.get("download_size")
                cap = int(t.get("size") or 0) + ZIP_SLACK
                if not isinstance(size, int) or size <= 0 or size > max_size(t.get("copy")) or (t.get("size") and size > cap):
                    self._discard(t)
                    raise ValueError(f"their station gave a download size ({size}) that doesn't fit this disc; not downloaded")
                t["total"], t["etag"] = size, str(r.get("etag", ""))[:80]
                break
            for _ in range(10):
                if self._flag(t):
                    return
                time.sleep(0.5)
        # 3. segments
        part = self.part_path(t)
        os.makedirs(os.path.dirname(part), exist_ok=True)
        if not os.path.exists(part) or os.path.getsize(part) != t["total"]:
            if os.path.exists(part) and t["done"]:
                t["done"] = []
            free = shutil.disk_usage(os.path.dirname(part)).free
            if free < t["total"] * 2 + (256 << 20):      # the ZIP, then its unpacked copy, while it is filed
                raise ValueError(f"not enough free space for it ({t['total'] * 2 / 1e9:.1f} GB needed while it is unpacked)")
            with open(part, "ab") as f:
                f.truncate(t["total"])
        self._fetch_hashes(c, t)
        self._pick_direct(c, t)
        for attempt in range(4):                      # a damaged piece is fetched again, up to three times
            self._set(t, "downloading", "")
            todo = missing(t["done"], t["total"], self.segment)
            lock = threading.Lock()
            errors, rate = [], [time.time(), 0]

            def lane():
                with open(part, "r+b") as fo:
                    while not self._flag(t) and not errors:
                        with lock:
                            if not todo:
                                return
                            a, b = todo.pop(0)
                        try:
                            self._fetch(c, t, fo, a, b, rate)
                        except FriendError as e:
                            with lock:
                                todo.insert(0, (a, b))
                                errors.append(e)
                        except _Busy as e:
                            with lock:
                                todo.insert(0, (a, b))
                            self._set(t, "queued_there", str(e))
                            for _ in range(20):
                                if self._flag(t):
                                    return
                                time.sleep(0.5)
                            self._set(t, "downloading", "")
            lanes = [threading.Thread(target=lane, daemon=True) for _ in range(LANES)]
            for x in lanes:
                x.start()
            while any(x.is_alive() for x in lanes):
                time.sleep(0.5)
                with self.lock:
                    dt = time.time() - rate[0]
                    if dt >= 2:                                 # smoothed, so a slow piece doesn't read as a stall
                        t["speed"] = int(rate[1] / dt) if not t.get("speed") else int(0.6 * t["speed"] + 0.4 * rate[1] / dt)
                        rate[0], rate[1] = time.time(), 0
                        self.save()
            if self._flag(t):
                return
            if errors:
                raise errors[0]
            if have(t["done"]) < t["total"]:
                raise FriendError("some pieces are still missing")
            bad = self._check_pieces(t, part)
            if not bad:
                break
            with self.lock:
                for a, b in bad:
                    t["done"] = cut(t["done"], a, b)
                self.save()
            self.log(f"{len(bad)} piece(s) of {t['title']} disc {t['disc']} arrived damaged; fetching them again")
            if attempt == 3:
                self._discard(t)
                raise ValueError("pieces keep arriving damaged from their station; press Start to try again later")

        # 4. check, unpack, file
        self._set(t, "checking", "testing every file in the download (CRC-32)")
        dest = self._unpack(t, part)
        if self._flag(t):
            hostos.rmtree(dest, ignore_errors=True)
            return
        self._set(t, "filing", "adding it to your library")
        res = self.file_download(t, dest)
        hostos.rmtree(dest, ignore_errors=True)
        os.remove(part)
        with self.lock:
            t["result"] = res
            t["finished"] = time.time()
            t["state"], t["message"] = "done", res.get("message", "")
            self.save()
        self.log(f"downloaded {t['title']} disc {t['disc']} ({t['copy']}) from {t['friend_name']}: {res.get('status', '')}")

    def _fetch_hashes(self, c, t):
        """The owner's SHA-256 for every piece of this ZIP (stations before 0.8.1 have none: then only the
        CRC-32 test at the end protects the download)."""
        if t.get("hashes") and t["hashes"].get("etag") == t["etag"]:
            return
        t.pop("hashes", None)
        try:
            st, _, js = c._req("GET", f"/api/hashes/{t['rid']}")
        except FriendError:
            return
        if st != 200 or not isinstance(js, dict):
            return
        seg, hs = js.get("seg"), js.get("sha256")
        if isinstance(seg, int) and seg >= 4096 and isinstance(hs, list) and js.get("size") == t["total"] \
                and len(hs) == -(-t["total"] // seg) and all(isinstance(h, str) and re.fullmatch(r"[0-9a-f]{64}", h) for h in hs):
            t["hashes"] = {"seg": seg, "sha256": hs, "etag": js.get("etag") or t["etag"]}

    def _pick_direct(self, c, t):
        """Ask the owner's station where it can be reached straight, and use the first path that proves itself.
        The Cloudflare link stays the fallback (and the only path for stations before 0.8.1)."""
        import direct
        t["route"] = None
        try:
            st, _, js = c._req("GET", f"/api/direct/{t['rid']}")
        except FriendError:
            return
        if st != 200 or not isinstance(js, dict):
            return
        self._set(t, "connecting", "looking for a direct path to your friend's PC")
        rt = direct.pick_route(js, t["rid"], t.get("etag", ""))
        with self.lock:
            t["route"] = rt
        self.log(f"{t['title']} disc {t['disc']}: " + (direct.ROUTE_LABEL.get(rt["kind"], "direct") if rt
                                                       else "no direct path, using the Cloudflare link"))

    def _check_pieces(self, t, part):
        """Byte ranges whose SHA-256 doesn't match the owner's list (empty if all match, or there is no list)."""
        hl = t.get("hashes")
        if not hl or have(t["done"]) < t["total"]:
            return []
        self._set(t, "checking", "checking every piece against your friend's checksums")
        seg, bad = hl["seg"], []
        with open(part, "rb") as f:
            for k, want in enumerate(hl["sha256"]):
                if self._flag(t):
                    return []
                a = k * seg
                b = min(a + seg, t["total"]) - 1
                f.seek(a)
                h, left = hashlib.sha256(), b - a + 1
                while left:
                    d = f.read(min(1 << 20, left))
                    if not d:
                        break
                    h.update(d)
                    left -= len(d)
                if h.hexdigest() != want:
                    bad.append((a, b))
        return bad

    def _unpack(self, t, part):
        """Check the finished ZIP and unpack it next to the part file. A ZIP that is damaged in any way is thrown
        away, so Start downloads it again instead of failing the same check forever."""
        dest = part[:-9] + ".unpack"
        hostos.rmtree(dest, ignore_errors=True)
        try:
            with zipfile.ZipFile(part) as z:
                check_zip(z, os.path.getsize(part))
                bad = z.testzip()
                if bad:
                    raise zipfile.BadZipFile(f"{bad} arrived damaged")
                real = os.path.realpath(dest)
                for m in z.infolist():
                    target = os.path.realpath(os.path.join(dest, m.filename))
                    if not target.startswith(real + os.sep) or (m.external_attr >> 16) & 0o170000 == 0o120000:
                        raise ValueError("the download holds a file outside its folder; not unpacked")
                z.extractall(dest)
        except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, OSError) as e:
            hostos.rmtree(dest, ignore_errors=True)
            with self.lock:
                self._discard(t)
            raise ValueError(f"the download arrived damaged ({e}); press Start to download it again") from e
        except ValueError:
            hostos.rmtree(dest, ignore_errors=True)
            with self.lock:
                self._discard(t)
            raise
        return dest

    def _fetch(self, c, t, fo, a, b, rate):
        import direct
        import ssl
        r = conn = None
        rt = t.get("route")
        if rt:
            try:
                r, conn = direct.open_range(rt, t["rid"], a, b, t.get("etag", ""))
            except (OSError, ssl.SSLError, http.client.HTTPException):
                self._drop_route(t)
        if r is None:
            rt = None
            r, conn = c.open_range(t["rid"], a, b, t.get("etag", ""))
        try:
            if r.status == 503:
                body = r.read(2000)
                try:
                    js = json.loads(body)
                except ValueError:
                    js = {}
                pos = js.get("queue")
                raise _Busy(f"waiting for a free upload slot at your friend's (place {pos} in the queue)" if pos
                            else "your friend's station is getting it ready")
            if r.status == 200 and t.get("etag"):
                raise FriendError("their copy changed while downloading; it starts over")
            if r.status != 206:
                raise FriendError(f"their station answered {r.status} for a piece")
            cr = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", r.getheader("Content-Range") or "")
            if not cr or (int(cr.group(1)), int(cr.group(2)), int(cr.group(3))) != (a, b, t["total"]):
                raise FriendError("their station sent a different piece than the one asked for")
            if t["etag"] and r.getheader("ETag") and r.getheader("ETag") != t["etag"]:
                raise FriendError("their copy changed while downloading")
            pos = a
            while pos <= b:
                if self._flag(t):
                    return
                chunk = r.read1(min(256 << 10, b - pos + 1)) if hasattr(r, "read1") else r.read(min(256 << 10, b - pos + 1))
                if not chunk:
                    raise FriendError("the connection dropped")
                fo.seek(pos)
                fo.write(chunk)
                fo.flush()                          # on its way to the disk before it counts as done
                with self.lock:
                    t["done"] = merge(t["done"], pos, pos + len(chunk) - 1)
                    rate[1] += len(chunk)
                pos += len(chunk)
            fo.flush()
        except (OSError, http.client.HTTPException) as e:
            if rt:
                self._drop_route(t)
            raise FriendError(f"the connection dropped ({e.__class__.__name__})") from e
        finally:
            conn.close()

    def _drop_route(self, t):
        with self.lock:
            if t.get("route"):
                t["route"] = None
                self.log(f"{t['title']} disc {t['disc']}: the direct path stopped answering; using the Cloudflare link")

    # ------------------------------------------------------------------ view
    def view(self):
        with self.lock:
            friends = []
            for f in self.state["friends"]:
                c = self.cache.get(f["id"], {})
                lib = c.get("library", [])
                friends.append({"id": f["id"], "name": f["name"], "url": f["url"], "online": c.get("online", False),
                                "ping": c.get("ping"), "error": c.get("error", ""), "games": len(lib),
                                "discs": sum(len(p.get("discs", [])) for p in lib),
                                "size": sum(sum((d.get("sizes") or {}).values()) for p in lib for d in p.get("discs", [])),
                                "last_seen": f.get("last_seen"), "checked": c.get("checked"), "version": c.get("version", "")})
            tr = []
            for t in sorted(self.state["transfers"], key=lambda x: x.get("order", 0)):
                tr.append({k: t.get(k) for k in ("id", "friend", "friend_name", "title", "kind", "disc", "copy", "size",
                                                  "total", "state", "message", "speed", "result", "added", "finished")}
                          | {"got": have(t["done"]), "map": _map(t["done"], t["total"]),
                             "via": (t.get("route") or {}).get("kind") or ("link" if t["state"] in STATES_RUNNING else "")})
            return {"friends": friends, "transfers": tr, "max_active": self.state.get("max_active", 2)}


class _Busy(Exception):
    pass


def _map(ranges, total, cells=60):
    """The segment bar: a string of cells, '#' = have, '+' = part, '.' = missing."""
    if not total:
        return ""
    out = []
    for i in range(cells):
        a, b = total * i // cells, total * (i + 1) // cells - 1
        if b < a:
            out.append(".")
            continue
        got = sum(max(0, min(b, y) - max(a, x) + 1) for x, y in ranges)
        out.append("#" if got >= b - a + 1 else "+" if got else ".")
    return "".join(out)
