"""CD Archive Station: modern interface.

A small local web app: this file is the back end (Python standard library only) and ui/index.html is the
front end. The window is Microsoft Edge in app mode (no tabs or address bar), which ships with Windows 10/11.
Only 127.0.0.1 is served, and every request must carry the per-launch token.

Run:  pythonw station_ui.py            (opens the window)
      python  station_ui.py --no-window (server only, prints the URL)
"""
import base64, collections, csv, ctypes, hashlib, json, os, re, secrets, shutil, subprocess, sys, threading, time
import urllib.error, urllib.parse, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "config.json")
UI = os.path.join(HERE, "ui", "index.html")
PORT_FILE = os.path.join(HERE, "ui.port")
COMMAND_FILE = os.path.join(HERE, "gui_command.json")      # remote control, same as the old window
APP_VERSION = "0.5.3"
UPDATE_REPO = "cmarvel1975/cd-archive-station"          # public repo; its releases carry the MSI installer
UPDATES_DIR = os.path.join(HERE, "updates")
NO_WINDOW = 0x08000000
TOKEN = secrets.token_urlsafe(18)


def cfg():
    try:
        return json.load(open(CONFIG, encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}


def save_cfg(c):
    tmp = CONFIG + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(c, f, indent=2)
    os.replace(tmp, CONFIG)


# ---------------------------------------------------------------- GitHub token (stored with Windows DPAPI)
class _Blob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data, protect):
    """Encrypt/decrypt bytes for the current Windows user (CryptProtectData). None if unavailable."""
    try:
        crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    except AttributeError:
        return None
    buf = ctypes.create_string_buffer(data, len(data))
    src, out = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), _Blob()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    if not fn(ctypes.byref(src), None, None, None, None, 0x1, ctypes.byref(out)):   # 0x1 = no UI
        return None
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


TOKEN_RE = re.compile(r"(github_pat_|ghp_)[A-Za-z0-9_]{20,250}")


def set_github_token(c, tok):
    """Store the token in config: DPAPI-encrypted when possible. Empty string removes it."""
    c.pop("github_token", None)
    c.pop("github_token_dpapi", None)
    if tok:
        enc = _dpapi(tok.encode(), True)
        if enc:
            c["github_token_dpapi"] = base64.b64encode(enc).decode()
        else:
            c["github_token"] = tok


def github_token():
    c = cfg()
    if c.get("github_token_dpapi"):
        try:
            raw = _dpapi(base64.b64decode(c["github_token_dpapi"]), False)
            return raw.decode() if raw else ""
        except (ValueError, UnicodeDecodeError):
            return ""
    return c.get("github_token", "")


def roots():
    c = cfg()
    a = c.get("archive_root", os.path.join(os.path.expanduser("~"), "Desktop", "game_iso_old"))
    fr = c.get("files_root") or os.path.join(os.path.dirname(a.rstrip("\\/")), "files")
    return a, fr


def python_exe():
    p = cfg().get("python") or sys.executable
    if p.lower().endswith("pythonw.exe"):
        p = p[:-5] + ".exe"
    return p


# ---------------------------------------------------------------- drive polling (never blocks a request)
class DriveWatch(threading.Thread):
    daemon = True

    def __init__(self):
        super().__init__()
        self.state = {"letter": "", "ready": False, "label": "", "fs": "", "serial": "", "size": 0, "drives": []}

    @staticmethod
    def cd_drives():
        out = []
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        for i in range(26):
            if mask & (1 << i):
                d = f"{chr(65 + i)}:"
                if ctypes.windll.kernel32.GetDriveTypeW(d + "\\") == 5:
                    out.append(d)
        return out

    def probe(self, letter):
        name, fs = ctypes.create_unicode_buffer(261), ctypes.create_unicode_buffer(261)
        serial = ctypes.c_ulong()
        ok = ctypes.windll.kernel32.GetVolumeInformationW(letter + "\\", name, 261, ctypes.byref(serial),
                                                          None, None, fs, 261)
        if not ok:
            return {"ready": False, "label": "", "fs": "", "serial": "", "size": 0}
        total = ctypes.c_ulonglong()
        ctypes.windll.kernel32.GetDiskFreeSpaceExW(letter + "\\", None, ctypes.byref(total), None)
        return {"ready": True, "label": name.value, "fs": fs.value, "size": total.value,
                "serial": f"{serial.value >> 16:04X}-{serial.value & 0xFFFF:04X}"}

    def run(self):
        old = ctypes.windll.kernel32.SetErrorMode(1)   # no "insert a disk" pop-ups
        while True:
            letter = cfg().get("drive", "D:")
            res = {}
            t = threading.Thread(target=lambda: res.update(self.probe(letter)), daemon=True)
            t.start()
            t.join(8)                                   # a struggling drive can hang this call
            st = res or {"ready": False, "label": "", "fs": "", "serial": "", "size": 0, "busy": True}
            st.update(letter=letter, drives=self.cd_drives())
            self.state = st
            time.sleep(2)


# ---------------------------------------------------------------- one background job at a time
class Job:
    def __init__(self):
        self.lock = threading.Lock()
        self.proc = None
        self.info = {"action": None, "running": False, "started": None, "ended": None, "exit": None,
                     "result": None, "identify": None}
        self.log = collections.deque(maxlen=400)

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def start(self, action, args, meta=None):
        with self.lock:
            if self.running():
                return False, "Another task is still running."
            cmd = [python_exe(), "-u", os.path.join(HERE, "cdarchive.py")] + args
            self.log.clear()
            self.log.append(f"> {action}: {' '.join(args)}")
            self.proc = subprocess.Popen(cmd, cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         stdin=subprocess.DEVNULL, creationflags=NO_WINDOW,
                                         encoding="utf-8", errors="replace", bufsize=1)
            keep_ident = self.info.get("identify") if action != "identify" else None
            self.info = {"action": action, "running": True, "started": time.time(), "ended": None,
                         "exit": None, "result": None, "identify": keep_ident, "meta": meta or {}}
            threading.Thread(target=self._pump, args=(self.proc, action), daemon=True).start()
            return True, "started"

    def _pump(self, p, action):
        buf = []
        for line in p.stdout:
            line = line.rstrip("\r\n")
            if action == "identify":
                buf.append(line)
            if line.startswith("RESULT "):
                try:
                    self.info["result"] = json.loads(line[7:])
                except ValueError:
                    pass
            if line.strip():
                self.log.append(line[:600])
        p.wait()
        if action == "identify":
            try:
                self.info["identify"] = json.loads("\n".join(buf))
            except ValueError:
                self.info["identify"] = {"error": "could not read the disc"}
        self.info.update(running=False, ended=time.time(), exit=p.returncode)
        self.log.append(f"< finished with exit code {p.returncode}")

    def cancel(self):
        if self.running():
            subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T", "/F"],
                           capture_output=True, creationflags=NO_WINDOW)
            self.log.append("< cancelled by user")
            return True
        return False


JOB = Job()
DRIVE = DriveWatch()
LAST_PING = [time.time()]


def run_action(d):
    """Translate an interface action into a cdarchive.py command line."""
    a = d.get("action")
    pkg, disc, title = str(d.get("package", "")).strip(), str(d.get("disc", "1")).strip(), str(d.get("title", "")).strip()
    kind, notes = str(d.get("kind", "install disc")).strip(), str(d.get("notes", "")).strip()
    need = lambda: (pkg and title and disc.isdigit()) or None
    if a == "identify":
        return JOB.start("identify", ["inspect"])
    if a in ("image", "salvage"):
        if not need():
            return False, "Title, package and disc number are required."
        sub = a
        if a == "image" and cfg().get("read_mode") == "standard":
            sub = "standard"
        args = [sub, "--package", pkg, "--disc", disc, "--title", title, "--kind", kind]
        if notes:
            args += ["--notes", notes]
        if sub == "image":
            args += ["--format", d.get("format", "auto")] + (["--deep"] if d.get("deep") else [])
        return JOB.start(a, args, {"package": pkg, "disc": disc, "title": title})
    if a == "finish":
        if not pkg:
            return False, "Package is required."
        args = ["finish", "--package", pkg] + (["--expected", str(d["expected"])] if str(d.get("expected", "")).isdigit() else [])
        return JOB.start("finish", args, {"package": pkg})
    if a in ("eject", "report"):
        return JOB.start(a, [a])
    return False, f"Unknown action {a!r}"


def command_watch():
    """Keep the old remote-control file working: gui_command.json {action: ...}."""
    while True:
        try:
            if os.path.exists(COMMAND_FILE):
                d = json.load(open(COMMAND_FILE, encoding="utf-8-sig"))
                os.remove(COMMAND_FILE)
                if d.get("action") != "message":
                    run_action(d)
        except (OSError, ValueError):
            pass
        time.sleep(2)


# ---------------------------------------------------------------- archive data
def inventory():
    a, _ = roots()
    p = os.path.join(a, "INVENTORY.csv")
    try:
        with open(p, encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))
    except OSError:
        return []


def package_state(a, pkg):
    try:
        return json.load(open(os.path.join(a, pkg, ".package_state.json"), encoding="utf-8")).get("status", "IN_PROGRESS")
    except (OSError, ValueError):
        return "IN_PROGRESS"


def library():
    a, fr = roots()
    pk = collections.OrderedDict()
    for r in inventory():
        pk.setdefault(r["software_package"], []).append(r)
    names = set(pk)
    for base in (a, fr):
        try:
            names |= {n for n in os.listdir(base) if os.path.isdir(os.path.join(base, n)) and not n.startswith((".", "_"))}
        except OSError:
            pass
    out = []
    for n in sorted(names, key=str.lower):
        rs = pk.get(n, [])
        files_dir = os.path.join(fr, n)
        out.append({"package": n, "title": (rs[0]["title"] if rs else n), "discs": rs,
                    "state": package_state(a, n), "has_images": os.path.isdir(os.path.join(a, n)),
                    "has_files": os.path.isdir(files_dir),
                    "size": sum(int(r.get("image_size_bytes") or 0) for r in rs)})
    return out


def tree(path, depth=2, per_dir=300):
    """Folder listing for the library view: nested to depth, capped per folder."""
    def walk(p, d, rel):
        out = []
        try:
            es = sorted(os.scandir(p), key=lambda e: (not e.is_dir(), e.name.lower()))
        except OSError:
            return out
        for e in es[:per_dir]:
            r = os.path.join(rel, e.name)
            if e.is_dir():
                out.append({"name": e.name, "path": r, "dir": True,
                            "children": walk(e.path, d + 1, r) if d + 1 < depth else []})
            else:
                try:
                    size = e.stat().st_size
                except OSError:
                    size = 0
                out.append({"name": e.name, "path": r, "dir": False, "size": size})
        return out
    return walk(path, 0, "")


def inside_roots(p):
    p = os.path.realpath(p)
    return any(os.path.commonpath([p, os.path.realpath(r)]) == os.path.realpath(r) for r in roots() if r)


def read_progress():
    a, _ = roots()
    try:
        s = open(os.path.join(a, ".progress"), encoding="utf-8").read()
    except OSError:
        return None
    base, _, rest = s.partition("|")
    text = rest[6:] if rest.startswith("STAGE ") else rest
    m = re.search(r"(\d+)%", text)
    return {"base": base, "text": text, "pct": int(m.group(1)) if m else None,
            "mtime": os.path.getmtime(os.path.join(a, ".progress"))}


def read_map():
    a, _ = roots()
    try:
        return json.load(open(os.path.join(a, ".readmap.json"), encoding="utf-8"))
    except (OSError, ValueError):
        return None


def state():
    a, fr = roots()
    try:
        du = shutil.disk_usage(a if os.path.exists(a) else os.path.splitdrive(a)[0] + "\\")
        disk = {"free": du.free, "total": du.total}
    except OSError:
        disk = None
    c = cfg()
    return {"version": APP_VERSION, "config": {"archive_root": a, "files_root": fr, "drive": c.get("drive", "D:"),
                                               "read_mode": c.get("read_mode", "raw"),
                                               "github_token_set": bool(c.get("github_token_dpapi") or c.get("github_token")),
                                               "update_repo": c.get("update_repo") or UPDATE_REPO},
            "update": dict(UPDATE),
            "drive": DRIVE.state, "job": {**JOB.info, "running": JOB.running(), "log": list(JOB.log)[-150:]},
            "progress": read_progress(), "map": read_map() if JOB.running() else None, "disk": disk,
            "computer": os.environ.get("COMPUTERNAME", "")}


# ---------------------------------------------------------------- updates from GitHub Releases
class NotFound(RuntimeError):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def vtuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", str(v))[:3]) or (0,)


def gh(path, accept="application/vnd.github+json", raw=False):
    """GitHub API call. The token from Settings is optional (public repo); it raises the rate limit and
    allows a private repo. Raises RuntimeError with a plain-English reason."""
    tok = github_token()
    repo = cfg().get("update_repo") or UPDATE_REPO
    headers = {"Accept": accept, "X-GitHub-Api-Version": "2022-11-28", "User-Agent": f"CDArchiveStation/{APP_VERSION}"}
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}{path}", headers=headers)
    opener = urllib.request.build_opener(_NoRedirect) if raw else urllib.request.build_opener()
    try:
        r = opener.open(req, timeout=20)
        return r.read() if raw else json.loads(r.read())
    except urllib.error.HTTPError as e:
        if raw and e.code in (301, 302, 303, 307, 308):
            return e.headers.get("Location")          # signed download link; fetched without the token
        if e.code == 401:
            raise RuntimeError("GitHub rejected the token (expired or mistyped). Paste a new one in Settings, or remove it.")
        if e.code == 403 and e.headers.get("X-RateLimit-Remaining") == "0":
            raise RuntimeError("GitHub's hourly limit for update checks was reached. Try again later, or add a token in Settings.")
        if e.code in (403, 404):
            raise NotFound(f"Can't see {repo}." + (" The token needs Contents: Read on it." if tok else
                                                   " If the repository is private, add a token in Settings."))
        raise RuntimeError(f"GitHub answered HTTP {e.code}.")
    except (urllib.error.URLError, OSError) as e:
        raise RuntimeError(f"Could not reach GitHub ({getattr(e, 'reason', e)}).")


def installer_asset(rel):
    """The release's MSI (preferred) or, for older releases, the one-file PowerShell installer."""
    assets = rel.get("assets", [])
    for pat in (r"CDArchiveStation-[\w.]+\.msi", r"Install-CDArchiveStation-[\w.]+\.ps1"):
        for a in assets:
            if re.fullmatch(pat, a.get("name", "")):
                return a
    return None


def check_update():
    try:
        rel = gh("/releases/latest")
    except NotFound:
        gh("")                                          # raises the same error if the repo itself is out of reach
        return {"ok": True, "current": APP_VERSION, "latest": None, "newer": False, "none": True}
    latest = str(rel.get("tag_name", "")).lstrip("v")
    a = installer_asset(rel)
    return {"ok": True, "current": APP_VERSION, "latest": latest, "newer": vtuple(latest) > vtuple(APP_VERSION),
            "name": rel.get("name") or rel.get("tag_name"), "notes": (rel.get("body") or "")[:6000],
            "published": rel.get("published_at"), "url": rel.get("html_url"),
            "asset": a and {"name": a["name"], "size": a.get("size", 0)}}


UPDATE = {"stage": None, "message": ""}


def install_update():
    """Download the newest installer, check its SHA-256, then hand over to it and restart the app."""
    try:
        UPDATE.update(stage="downloading", message="Asking GitHub for the newest release")
        rel = gh("/releases/latest")
        latest = str(rel.get("tag_name", "")).lstrip("v")
        a = installer_asset(rel)
        if not a:
            raise RuntimeError(f"Release {latest} has no installer file attached.")
        if vtuple(latest) <= vtuple(APP_VERSION):
            raise RuntimeError(f"You already have {APP_VERSION}; the newest release is {latest}.")
        UPDATE["message"] = f"Downloading {a['name']} ({a.get('size', 0) // 1024} KB)"
        loc = gh(f"/releases/assets/{a['id']}", accept="application/octet-stream", raw=True)
        data = urllib.request.urlopen(urllib.request.Request(loc, headers={"User-Agent": "CDArchiveStation"}),
                                      timeout=120).read() if isinstance(loc, str) else loc
        got = hashlib.sha256(data).hexdigest()
        want = re.sub(r"^sha256:", "", str(a.get("digest") or "")).lower()
        if want and got != want:
            raise RuntimeError("Download is damaged (SHA-256 does not match GitHub's). Nothing was changed.")
        if len(data) != a.get("size", len(data)):
            raise RuntimeError("Download is incomplete. Nothing was changed.")
        os.makedirs(UPDATES_DIR, exist_ok=True)
        inst = os.path.join(UPDATES_DIR, a["name"])
        with open(inst, "wb") as f:
            f.write(data)
        pyw = python_exe()[:-4] + "w.exe"
        if not os.path.exists(pyw):
            pyw = python_exe()
        log = os.path.join(UPDATES_DIR, "update.log")
        cmd = os.path.join(UPDATES_DIR, "run_update.cmd")
        if inst.lower().endswith(".msi"):
            run = f"msiexec /i \"{inst}\" /passive /norestart INSTALLDIR=\"{HERE}\" /l*v \"{log}\""
        else:
            run = (f"powershell -NoProfile -ExecutionPolicy Bypass -File \"{inst}\" -InstallDir \"{HERE}\" "
                   f"-NoShortcuts -SkipRedumpDb > \"{log}\" 2>&1")
        pid = os.getpid()
        with open(cmd, "w", encoding="ascii", errors="replace") as f:
            f.write("@echo off\r\n"
                    f":wait\r\ntasklist /FI \"PID eq {pid}\" | find \"{pid}\" >nul && (timeout /t 1 /nobreak >nul & goto wait)\r\n"
                    f"{run}\r\n"
                    f"start \"\" \"{pyw}\" \"{os.path.join(HERE, 'station_ui.py')}\"\r\n")
        UPDATE.update(stage="installing", message=f"Installing {latest}. The window reopens by itself in about a minute.",
                      version=latest, sha256=got)
        flags = NO_WINDOW | 0x00000200                  # + CREATE_NEW_PROCESS_GROUP
        try:
            subprocess.Popen(["cmd", "/c", cmd], creationflags=flags | 0x01000000, close_fds=True)  # breakaway from job
        except OSError:
            subprocess.Popen(["cmd", "/c", cmd], creationflags=flags, close_fds=True)
        time.sleep(4)                                   # let the window read the final message
        try:
            os.remove(PORT_FILE)
        except OSError:
            pass
        os._exit(0)
    except Exception as e:                              # noqa: BLE001  shown to the user
        UPDATE.update(stage="error", message=str(e))


# ---------------------------------------------------------------- HTTP
class H(BaseHTTPRequestHandler):
    server_version = "CDArchiveStation"

    def log_message(self, *a):
        pass

    def _ok_origin(self):
        host = self.headers.get("Host", "")
        return host in (f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}")

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        b = body if isinstance(body, bytes) else json.dumps(body, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _auth(self):
        return self._ok_origin() and secrets.compare_digest(self.headers.get("X-Token", ""), TOKEN)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        if not self._ok_origin():
            return self._send(403, {"error": "forbidden"})
        if u.path in ("/", "/index.html"):
            if q.get("t", [""])[0] != TOKEN:
                return self._send(403, b"Open CD Archive Station from its shortcut.", "text/plain")
            return self._send(200, open(UI, "rb").read(), "text/html; charset=utf-8")
        if not self._auth():
            return self._send(403, {"error": "forbidden"})
        LAST_PING[0] = time.time()
        if u.path == "/api/state":
            return self._send(200, state())
        if u.path == "/api/library":
            return self._send(200, library())
        if u.path == "/api/tree":
            a, fr = roots()
            pkg = q.get("package", [""])[0]
            if not pkg or any(ch in pkg for ch in "\\/:") or pkg.startswith("."):
                return self._send(400, {"error": "bad package"})
            return self._send(200, {"images": tree(os.path.join(a, pkg), 3), "files": tree(os.path.join(fr, pkg), 3),
                                    "images_dir": os.path.join(a, pkg), "files_dir": os.path.join(fr, pkg)})
        if u.path == "/api/update/check":
            try:
                return self._send(200, check_update())
            except RuntimeError as e:
                return self._send(200, {"ok": False, "message": str(e)})
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._auth():
            return self._send(403, {"error": "forbidden"})
        LAST_PING[0] = time.time()
        n = int(self.headers.get("Content-Length") or 0)
        try:
            d = json.loads(self.rfile.read(min(n, 65536)) or b"{}")
        except ValueError:
            return self._send(400, {"error": "bad json"})
        p = self.path
        if p == "/api/run":
            ok, msg = run_action(d)
            return self._send(200 if ok else 409, {"ok": ok, "message": msg})
        if p == "/api/cancel":
            return self._send(200, {"ok": JOB.cancel()})
        if p == "/api/token":
            tok = str(d.get("github_token", "")).strip()
            if tok and not TOKEN_RE.fullmatch(tok):
                return self._send(400, {"ok": False, "message": "That doesn't look like a GitHub token (github_pat_... or ghp_...)."})
            c = cfg()
            set_github_token(c, tok)
            save_cfg(c)
            return self._send(200, {"ok": True, "saved": bool(tok)})
        if p == "/api/update/install":
            if JOB.running():
                return self._send(409, {"ok": False, "message": "Wait until the current task finishes."})
            if UPDATE.get("stage") in ("downloading", "installing"):
                return self._send(409, {"ok": False, "message": "An update is already running."})
            threading.Thread(target=install_update, daemon=True).start()
            return self._send(200, {"ok": True})
        if p == "/api/config":
            if JOB.running():
                return self._send(409, {"ok": False, "message": "Wait until the current task finishes."})
            c = cfg()
            for k in ("archive_root", "files_root"):
                if d.get(k):
                    c[k] = os.path.normpath(str(d[k]).strip().strip('"'))
                    os.makedirs(c[k], exist_ok=True)
            if re.fullmatch(r"[A-Za-z]:", str(d.get("drive", ""))):
                c["drive"] = d["drive"].upper()
            if d.get("read_mode") in ("raw", "standard"):
                c["read_mode"] = d["read_mode"]
            save_cfg(c)
            return self._send(200, {"ok": True})
        if p == "/api/open":
            a, fr = roots()
            pkg = str(d.get("package", ""))
            if any(ch in pkg for ch in "\\/:") or pkg.startswith("."):
                return self._send(400, {"ok": False})
            target = os.path.join(fr if d.get("root") == "files" else a, pkg, str(d.get("rel", "")))
            if not inside_roots(target) or not os.path.exists(target):
                return self._send(400, {"ok": False})
            if os.path.isdir(target):
                os.startfile(target)
            else:
                subprocess.Popen(["explorer", "/select,", target], creationflags=NO_WINDOW)
            return self._send(200, {"ok": True})
        return self._send(404, {"error": "not found"})


def find_edge():
    for base in (os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", ""),
                 os.environ.get("LOCALAPPDATA", "")):
        p = os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe")
        if base and os.path.exists(p):
            return p
    return None


def open_window(url):
    edge = find_edge()
    prof = os.path.join(os.environ.get("LOCALAPPDATA", HERE), "CDArchiveStation", "window")
    if edge:
        subprocess.Popen([edge, f"--app={url}", f"--user-data-dir={prof}", "--window-size=1280,800",
                          "--no-first-run", "--no-default-browser-check", "--disable-features=Translate"],
                         creationflags=NO_WINDOW)
    else:
        os.startfile(url)


def already_running():
    """Single instance: if a server is up, just open another window on it."""
    try:
        port, token = open(PORT_FILE).read().split()
        import urllib.request
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/state", headers={"X-Token": token})
        urllib.request.urlopen(req, timeout=2).read()
        return f"http://127.0.0.1:{port}/?t={token}"
    except Exception:
        return None


def main():
    no_window = "--no-window" in sys.argv
    url = already_running()
    if url:
        if not no_window:
            open_window(url)
        print(url)
        return
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    port = srv.server_address[1]
    with open(PORT_FILE, "w") as f:
        f.write(f"{port} {TOKEN}")
    url = f"http://127.0.0.1:{port}/?t={TOKEN}"
    DRIVE.start()
    threading.Thread(target=command_watch, daemon=True).start()

    def reaper():   # exit when the window has been closed for a minute and nothing is running
        while True:
            time.sleep(10)
            if time.time() - LAST_PING[0] > 60 and not JOB.running():
                try:
                    os.remove(PORT_FILE)
                except OSError:
                    pass
                os._exit(0)
    if not no_window:
        threading.Thread(target=reaper, daemon=True).start()
        open_window(url)
    print(url, flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
