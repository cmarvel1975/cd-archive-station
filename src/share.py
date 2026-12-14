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
import subprocess
import zipfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"        # no 0/O, 1/I/L
COPIES = ("original", "fixed", "patched", "files", "movie")   # "movie" = the MP4s of a movie disc
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
SESSION_HOURS = 12
APPROVAL_HOURS = 48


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
PRIVATE_SUFFIXES = (".log", ".hashes.txt", "read_report.md", "read_log.jsonl", "read_result.json", ".part.mp4", ".mpg.tmp")


class _Sink:
    """Write-only wrapper around the socket so zipfile streams (data descriptors, no seeking)."""
    def __init__(self, w):
        self.w, self.n = w, 0

    def write(self, b):
        self.w.write(b)
        self.n += len(b)
        return len(b)

    def flush(self):
        self.w.flush()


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
        return i if i and not i.get("revoked") and i["expires"] > time.time() else None

    # ------------------------------------------------------------------ owner actions
    def create_invite(self, name, days, scope):
        name = re.sub(r"[\x00-\x1f<>]", "", str(name)).strip()[:60] or "Guest"
        days = max(1, min(30, int(days or 7)))
        code = new_code()
        inv = {"id": secrets.token_hex(6), "name": name, "hash": code_hash(code), "created": time.time(),
               "expires": time.time() + days * 86400, "scope": scope if isinstance(scope, list) else "all",
               "revoked": False, "last_seen": None}
        with self.lock:
            self.state["invites"].append(inv)
            self._save()
        self.log("you", f"created an invite for {name} ({days} day{'s' if days != 1 else ''})")
        return {**self.public_invite(inv), "code": code}       # the code is shown once, never stored in clear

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
                dead = {i["id"] for i in self.state["invites"] if i.get("revoked") or i["expires"] < now}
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
        return {k: i.get(k) for k in ("id", "name", "created", "expires", "scope", "revoked", "last_seen")}

    def owner_view(self):
        now = time.time()
        with self.lock:
            invs = [self.public_invite(i) for i in self.state["invites"] if i["expires"] > now - 7 * 86400]
            reqs = [r for r in self.state["requests"] if r["created"] > now - 14 * 86400]
            names = {i["id"]: i["name"] for i in self.state["invites"]}
            return {"status": self.status, "url": self.url, "error": self.error,
                    "invites": sorted(invs, key=lambda i: -i["created"]),
                    "requests": sorted(({**r, "who": names.get(r["invite"], "?")} for r in reqs), key=lambda r: -r["created"]),
                    "activity": self.state["activity"][-80:][::-1],
                    "online": len({v["invite"] for v in self.sessions.values() if v["exp"] > now})}

    # ------------------------------------------------------------------ guest helpers
    def visible(self, inv):
        # Recheck publication eligibility on every request so stale invites cannot expose unfinished work.
        cat = [p for p in self.catalogue() if p.get("discs") and all(
            d.get("status") in ("VERIFIED", "REPAIRED", "PROTECTED", "COMPLETED") and d.get("copies")
            for d in p["discs"])]
        if inv["scope"] != "all":
            allowed = set(inv["scope"])
            cat = [p for p in cat if p["package"] in allowed]
        return cat

    def login(self, code, ip):
        now = time.time()
        with self.lock:
            self.all_fails = [t for t in self.all_fails if t > now - 600]
            mine = self.fails[ip] = [t for t in self.fails.get(ip, []) if t > now - 600]
            if len(mine) >= 5 or len(self.all_fails) >= 30:
                return None, "Too many wrong codes. Wait 10 minutes and try again."
            h = code_hash(code)
            inv = next((i for i in self.state["invites"] if hmac.compare_digest(i["hash"], h)), None)
            if not inv or inv.get("revoked") or inv["expires"] < now:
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
            self.state["requests"].append(r)
            self._save()
        self.log(inv["name"], f"asked for {p['title']} disc {disc} ({copy})")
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

    def guest_requests(self, inv):
        now = time.time()
        out = []
        with self.lock:
            mine = [r for r in self.state["requests"] if r["invite"] == inv["id"]]
        for r in sorted(mine, key=lambda r: -r["created"])[:50]:
            st = r["status"]
            if st == "approved" and (r.get("until") or 0) < now:
                st = "expired"
            e = {k: r[k] for k in ("id", "title", "disc", "copy", "created")}
            e["status"] = st
            if st == "approved":
                e["until"] = r["until"]
                files = self.files_for(r)
                e["download_size"] = sum(s for _, s, _ in files)
                e["ready"] = bool(files)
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
            csp += f"; script-src 'nonce-{nonce}'"
        self.send_header("Content-Security-Policy", csp)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 8192:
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
        inv = S.session(self._cookie_sid())
        if path == "/api/me":
            return self._send(200, {"signed_in": bool(inv), "name": inv["name"] if inv else ""})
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
            return self._send(200 if r else 409, {"ok": bool(r), "error": err})
        return self._send(404, {"error": "not found"})

    def _download(self, inv, rid):
        """One ZIP per approved disc, streamed as it is built: no temporary copy on the owner's disk and
        the first bytes leave at once (Cloudflare gives up on a response that takes 100 s to start).
        Closing the browser's download stops the stream; nothing is left behind."""
        S = self.S
        with S.lock:
            r = next((x for x in S.state["requests"] if x["id"] == rid and x["invite"] == inv["id"]), None)
        if not r or r["status"] != "approved" or (r.get("until") or 0) < time.time():
            return self._send(403, {"error": "this download is not approved (or the approval has expired)"})
        files = [(rel, full) for rel, _, full in S.files_for(r) if os.path.isfile(full)]
        if not files:
            return self._send(404, {"error": "the finished copy is no longer available"})
        safe = re.sub(r"[^A-Za-z0-9._ ()-]", "_", r["title"]).strip(" ._") or "CD-Archive"
        filename = f"{safe} - Disc {int(r['disc']):02d}.zip"
        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Connection", "close")
        self._security_headers()
        self.end_headers()
        self.close_connection = True
        with S.lock:
            r["downloads"] = r.get("downloads", 0) + 1
            S._save()
        S.log(inv["name"], f"started downloading {r['title']} disc {r['disc']} ({len(files)} files)")
        sink = _Sink(self.wfile)
        try:
            with zipfile.ZipFile(sink, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as zf:
                for rel, full in files:
                    zf.write(full, rel.replace("\\", "/"))
            self.wfile.flush()
            S.log(inv["name"], f"finished downloading {r['title']} disc {r['disc']} ({sink.n} bytes)")
        except (ConnectionError, OSError, ValueError):
            S.log(inv["name"], f"download stopped before the end: {r['title']} disc {r['disc']}")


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
const BADGE={MOVIE:['info','Movie'],COMPLETED:['ok','Ready'],VERIFIED:['ok','Verified'],REPAIRED:['warn','Repaired and verified'],PROTECTED:['ok','Verified (copy-protected disc)'],COMPLETED_WITH_ERRORS:['warn','Saved with errors'],FAILED:['bad','Failed'],FILES_ONLY:['info','Files only']};
const COPY_LABEL={original:'Original disc archive',fixed:'Repaired verified archive',patched:'Updated archive',files:'Game files',movie:'Movie MP4'};
let LIB=[];
async function start(){const me=await api('/api/me');if(!me.signed_in){$('#login').style.display='';$('#main').style.display='none';$('#code').focus();return}
 $('#login').style.display='none';$('#main').style.display='';$('#sub').textContent='Signed in as '+me.name+'.';LIB=await api('/api/library');draw();reqs();}
function draw(){const q=$('#q').value.toLowerCase();const items=LIB.filter(p=>!q||p.title.toLowerCase().includes(q));
 $('#lib').innerHTML=items.length?items.map(p=>`<div class="game">${p.art?`<img class="cover" alt="" src="/art?p=${encodeURIComponent(p.package)}">`:'<div class="disc"></div>'}<div style="flex:1;min-width:0"><b style="font-size:16px">${esc(p.title)}</b>${p.discs.map(d=>{const b=BADGE[d.status]||['info',d.status||'In library'];
 return `<div class="row"><span class="muted">Disc ${esc(d.disc)}</span><span class="b ${b[0]}">${esc(b[1])}</span>${d.redump?`<span class="muted" style="font-size:13px">${esc(d.redump)}</span>`:''}</div>
 ${d.verdict?`<div class="muted" style="font-size:13px">${esc(d.verdict)}</div>`:''}
 <div class="row"><select data-p="${esc(p.package)}" data-d="${esc(d.disc)}">${d.copies.map(c=>`<option value="${esc(c)}">${esc(COPY_LABEL[c]||'Completed archive')}${d.sizes&&d.sizes[c]?' · '+fmtB(d.sizes[c]):''}</option>`).join('')}</select><button class="btn" data-req>Request download</button></div>`}).join('')}</div></div>`).join(''):'<p class="muted">Nothing shared yet.</p>';
 document.querySelectorAll('[data-req]').forEach(b=>b.onclick=async()=>{const s=b.previousElementSibling;b.disabled=true;try{await api('/api/request',{package:s.dataset.p,disc:s.dataset.d,copy:s.value});b.textContent='Requested';reqs()}catch(e){b.textContent=e.message}});}
async function reqs(){let r=[];try{r=await api('/api/requests')}catch(e){return}
 $('#reqs').innerHTML=r.length?'<table>'+r.map(x=>`<tr><td><b>${esc(x.title)}</b> disc ${esc(x.disc)}</td><td>${{pending:'<span class="b info">Waiting for approval</span>',approved:'<span class="b ok">Approved</span>',denied:'<span class="b bad">Declined</span>',expired:'<span class="b warn">Expired</span>',revoked:'<span class="b bad">Withdrawn</span>'}[x.status]||esc(x.status)}</td><td>${x.status==='approved'&&x.ready?`<a class="btn" href="/dl/${esc(x.id)}" download>Download · ${fmtB(x.download_size)}</a> <span class="muted" style="font-size:13px">One ZIP file. Your browser shows the progress and can cancel it.</span>`:''}</td></tr>`).join('')+'</table>':'None yet.';
}
$('#go').onclick=async()=>{$('#msg').textContent='Checking…';try{await api('/api/login',{code:$('#code').value});$('#msg').textContent='';start()}catch(e){$('#msg').textContent=e.message}};
$('#code').addEventListener('keydown',e=>{if(e.key==='Enter')$('#go').click()});
$('#out').onclick=async()=>{await api('/api/logout',{});location.reload()};
$('#q').oninput=draw;
setInterval(()=>{if($('#main').style.display==='')reqs()},10000);
start().catch(e=>{$('#sub').textContent=e.message});
</script></body></html>
"""
