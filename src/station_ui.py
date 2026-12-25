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
sys.path.insert(0, HERE)
import hostos  # noqa: E402
import discset  # noqa: E402
import dlconns  # noqa: E402
import activation  # noqa: E402

STATE = hostos.STATE                                        # = HERE on Windows; ~/.config/... for a Linux install
CONFIG = os.path.join(STATE, "config.json")
UI = os.path.join(HERE, "ui", "index.html")
PORT_FILE = os.path.join(STATE, "ui.port")
COMMAND_FILE = os.path.join(STATE, "gui_command.json")      # remote control, same as the old window
APP_VERSION = "0.27.1"
UPDATE_REPO = "cmarvel1975/cd-archive-station"          # public repo; its releases carry the MSI installer
UPDATES_DIR = os.path.join(STATE, "updates")
NO_WINDOW = hostos.NO_WINDOW
TOKEN = secrets.token_urlsafe(18)
SHUTDOWN = threading.Event()
SERVER = None


def cfg():
    """The settings (hostos.read_config: waits out a save in progress, then falls back to the last saved copy)."""
    return hostos.read_config(CONFIG)


def _write_private(path, c):
    if hostos.LINUX:                              # may hold a key when there is no keyring: owner-only
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(c, f, indent=2)
    else:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(c, f, indent=2)


def save_cfg(c):
    tmp = CONFIG + ".tmp"
    _write_private(tmp, c)
    for i in range(10):                           # Windows refuses the swap while a reader has the file open
        try:
            os.replace(tmp, CONFIG)
            break
        except PermissionError:
            if i == 9:
                raise
            time.sleep(0.05 * (i + 1))
    try:                                          # the fallback mirrors this save: a removed key stays removed
        _write_private(CONFIG + ".bak", c)
    except OSError:
        pass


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


VT_KEY_RE = re.compile(r"[0-9a-fA-F]{64}")


def set_secret(c, name, value):
    """Keep a secret in config on this PC only: DPAPI-encrypted when possible. Empty string removes it.
    Linux: the desktop keyring (libsecret) when there is one, else config.json, which only its owner may read."""
    c.pop(name, None)
    c.pop(name + "_dpapi", None)
    c.pop(name + "_keyring", None)
    if not value:
        if hostos.LINUX:
            hostos.keyring_clear(name)
        return
    enc = _dpapi(value.encode(), True)
    if enc:
        c[name + "_dpapi"] = base64.b64encode(enc).decode()
    elif hostos.LINUX and hostos.keyring_set(name, value):
        c[name + "_keyring"] = True
    else:
        c[name] = value


def get_secret(name):
    c = cfg()
    if c.get(name + "_keyring"):
        return hostos.keyring_get(name) or ""
    if c.get(name + "_dpapi"):
        try:
            raw = _dpapi(base64.b64decode(c[name + "_dpapi"]), False)
            return raw.decode() if raw else ""
        except (ValueError, UnicodeDecodeError):
            return ""
    return c.get(name, "")


def has_secret(c, name):
    return bool(c.get(name + "_dpapi") or c.get(name + "_keyring") or c.get(name))


def set_github_token(c, tok):
    set_secret(c, "github_token", tok)


def github_token():
    return get_secret("github_token")


# Activation (src/activation.py): main() turns REQUIRE_ACTIVATION on, so an installed copy opens on the Activate
# screen until a staff key works. Tests and helper launches that never call main() run unlocked.
REQUIRE_ACTIVATION = False
ACTIVATE_UI = os.path.join(HERE, "ui", "activate.html")
GATE = activation.Gate(load=lambda: cfg(), save=lambda c: save_cfg(c), get_secret=lambda n: get_secret(n),
                       set_secret=lambda c, n, v: set_secret(c, n, v))
_ACT = {"t": 0.0, "status": None}               # status cached for 30 s: the window asks many times a second


def activation_status(fresh=False):
    if fresh or _ACT["status"] is None or time.time() - _ACT["t"] > 30:
        try:
            _ACT["status"] = GATE.status()
        except Exception as e:                   # noqa: BLE001  a broken secret store must not open the app
            _ACT["status"] = {"active": False, "message": f"Activation could not be read ({e}).", "name": "", "key": ""}
        _ACT["t"] = time.time()
    return _ACT["status"]


def _act_set(st):
    _ACT.update(status=st, t=time.time())
    return st


def locked():
    return REQUIRE_ACTIVATION and not activation_status().get("active")


def activation_watch(sleep=time.sleep, forever=True):
    """Background thread: ask the staff portal once a day whether this PC's activation still counts."""
    sleep(30)
    while True:
        try:
            if GATE.token() and GATE.due():
                _act_set(GATE.check(APP_VERSION))
        except Exception:                        # noqa: BLE001  offline handling lives in the gate
            pass
        if not forever:
            return
        sleep(3600)


def library_root():
    c = cfg()
    if c.get("library_root"):
        return c["library_root"]
    ar = (c.get("archive_root") or "").rstrip("\\/")
    if ar:
        return os.path.dirname(ar) if os.path.basename(ar).lower() in ("iso", "images", "original") else ar
    return hostos.default_library()


COPIES = ("original", "fixed", "patched", "files")


def roots():
    """(original, files) folders, plus the library itself via library_root()."""
    lib = library_root()
    return os.path.join(lib, "original"), os.path.join(lib, "files")


def read_result(ddir):
    """A saved disc's read result: read_result.json (deep read) or standard_read.json (standard reads), or {}."""
    for name in ("read_result.json", "standard_read.json"):
        try:
            with open(os.path.join(ddir, name), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            continue
    return {}


def copy_root(copy):
    if copy not in COPIES:
        raise ValueError("bad copy")
    return os.path.join(library_root(), copy)


def python_exe():
    if hostos.LINUX:
        return cfg().get("python") or sys.executable
    p = cfg().get("python") or sys.executable
    if p.lower().endswith("pythonw.exe"):
        p = p[:-5] + ".exe"
    return p


# ---------------------------------------------------------------- drive polling (never blocks a request)
class InsertTracker:
    """Counts disc inserts. A scratched disc that drops out while the drive retries and then comes back is the
    same insert; only an open/empty tray in between, or a different disc, makes a new one."""

    def __init__(self):
        self.seq, self.key, self.gone = 0, None, False

    def update(self, st):
        if st.get("ready"):
            key = (st.get("label", ""), st.get("size", 0), st.get("serial", ""))
            if key != self.key or self.gone:
                self.seq += 1
                self.key, self.gone = key, False
        elif st.get("tray") in ("open", "empty"):
            self.gone = True
        return self.seq


VIRTUAL_NAMES = ("VIRTUAL", "WINCDEMU", "BAZIS", "DAEMON", "DTSOFT", "ALCOHOL", "MAGICISO", "POWERISO", "CDEMU")


def is_virtual_name(text):
    """True for a drive name that belongs to an image mounter (Windows or Linux CDEmu)."""
    return any(n in str(text).upper() for n in VIRTUAL_NAMES)


def is_virtual_inquiry(inq):
    """Windows' own image mounter answers "Msft Virtual DVD-ROM"; WinCDEmu, DAEMON Tools and friends name
    themselves too. A drive like that has no tray and no disc of its own."""
    return is_virtual_name(f"{inq.get('vendor', '')} {inq.get('product', '')}")


def clean_drive(v, linux=None):
    """A drive name from the Settings page, or None: 'E:' on Windows, '/dev/sr0' on Linux."""
    v, linux = str(v or ""), hostos.LINUX if linux is None else linux
    if linux:
        return v if re.fullmatch(r"/dev/sr\d{1,2}", v) else None
    return v.upper() if re.fullmatch(r"[A-Za-z]:", v) else None


def choose_drive(saved, cds, kind_of, ready_of):
    """Which drive to watch, and whether to save it as the owner's drive. kind_of(letter) -> "real",
    "virtual" or None (unknown counts as real); ready_of(letter) -> a disc or image is in it.
    - the saved drive is there: keep it, unless it is an empty virtual drive and a real drive exists;
    - the saved drive is gone (USB drive unplugged): watch another for now but keep the saved letter,
      so the drive is picked up again when it comes back; a real drive found instead is saved."""
    saved = (saved or "").upper() if hostos.WINDOWS else (saved or "")     # /dev/sr0 is case-sensitive
    real = [d for d in cds if kind_of(d) != "virtual"]
    if saved in cds:
        if kind_of(saved) == "virtual" and real and not ready_of(saved):
            return real[0], True
        return saved, False
    if not cds:
        return saved, False
    if real:
        return real[0], True
    return cds[0], False


class Bounded:
    """Asks a drive something in a helper thread and waits at most `seconds`. A question the drive never
    answers (a wedged USB drive holds the call inside Windows for hours) keeps that drive busy: later
    questions for it return None at once instead of piling up one more stuck thread every poll."""

    def __init__(self):
        self.lock = threading.Lock()
        self.busy = {}     # key -> (thread, started)

    def call(self, key, fn, seconds):
        with self.lock:
            old = self.busy.get(key)
            if old and old[0].is_alive():
                return None
            box = {}

            def run():
                try:
                    box["v"] = fn()
                except Exception:
                    pass
            t = threading.Thread(target=run, daemon=True)
            self.busy[key] = (t, time.time())
            t.start()
        t.join(seconds)
        return box.get("v")

    def stuck_for(self, key):
        """Seconds the drive has been sitting on an unanswered question (0 when it is not)."""
        with self.lock:
            old = self.busy.get(key)
        return time.time() - old[1] if old and old[0].is_alive() else 0


STUCK_AFTER_S = 30     # a question unanswered this long: tell the owner to replug the drive


class DriveWatch(threading.Thread):
    daemon = True

    def __init__(self):
        super().__init__()
        self.state = {"letter": "", "ready": False, "label": "", "fs": "", "serial": "", "size": 0, "drives": [],
                      "insert": 0}
        self.inserts = InsertTracker()
        self.kinds = {}
        self.ask = Bounded()

    def kind_of(self, letter):
        """ "real" or "virtual" from the drive's own name (SCSI INQUIRY), asked once per letter; None while
        unknown (a job holds the drive, or it did not answer within 5 s)."""
        if letter in self.kinds:
            return self.kinds[letter]
        if JOB.running() or movie_on_drive():
            return None

        def ask():
            import scsi
            with scsi.Drive(letter) as d:
                return "virtual" if is_virtual_inquiry(d.inquiry()) else "real"
        v = self.ask.call(letter, ask, 5)
        if v:
            self.kinds[letter] = v
        return v

    def quick_ready(self, letter):
        res = self.ask.call(letter, lambda: self.probe(letter), 3) or {}
        return bool(res.get("ready"))

    @staticmethod
    def cd_drives():
        if hostos.LINUX:
            return hostos.linux_cd_drives()
        out = []
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        for i in range(26):
            if mask & (1 << i):
                d = f"{chr(65 + i)}:"
                if ctypes.windll.kernel32.GetDriveTypeW(d + "\\") == 5:
                    out.append(d)
        return out

    def probe(self, letter):
        if hostos.LINUX:
            v = hostos.linux_volume_info(letter)
            if not v:
                return {"ready": False, "label": "", "fs": "", "serial": "", "size": 0}
            size = 0
            try:
                with open(letter, "rb") as f:
                    size = f.seek(0, 2)
            except OSError:
                pass
            return {"ready": True, "label": v["label"], "fs": v["filesystem"], "size": size, "serial": v["serial"]}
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
        if hostos.WINDOWS:
            ctypes.windll.kernel32.SetErrorMode(1)   # no "insert a disk" pop-ups
        while True:
            c = cfg()
            letter = c.get("drive", hostos.default_drive())
            cds = self.cd_drives()
            if set(self.kinds) - set(cds):
                self.kinds = {k: v for k, v in self.kinds.items() if k in cds}
            letter, keep = choose_drive(letter, cds, self.kind_of, self.quick_ready)
            if keep and c.get("drive", "") != letter:
                c["drive"] = letter
                save_cfg(c)
            res = self.ask.call(letter, lambda: self.probe(letter), 8)   # a struggling drive can hang this call
            st = res or {"ready": False, "label": "", "fs": "", "serial": "", "size": 0, "busy": True}
            if not res and self.ask.stuck_for(letter) >= STUCK_AFTER_S and not JOB.running() and not movie_on_drive():
                st["stuck"] = True
            if not st.get("ready") and not st.get("busy") and not JOB.running() and not movie_on_drive():
                try:   # ask the drive why: an open tray looks the same as an empty one to Windows
                    import scsi
                    st["tray"] = scsi.tray_state(letter)
                except Exception:
                    pass
            st.update(letter=letter, drives=cds, scanned=True, virtual=[d for d in cds if self.kinds.get(d) == "virtual"])
            st["insert"] = self.inserts.update(st)
            self.state = st
            try:
                set_tick()
            except Exception as e:                      # the set's autopilot never stops the drive watcher
                if repr(e) != getattr(self, "set_err", None):
                    self.set_err = repr(e)
                    JOB.log.append(f"disc set: {e!r}")
            time.sleep(2)


DONE_TITLES = {"image": "Disc read", "mountcheck": "Check against the disc", "refine": "Second try at damaged sectors", "repair": "Repair", "salvage": "File copy", "patch": "Patched copy",
               "extract": "File copy", "musiccheck": "Music track check", "music": "Music saved as FLAC", "health": "Library health check",
               "vault": "Vault", "recovery": "Recovery files", "chd": "Compact copies", "prove": "Re-check of saved discs"}


def done_message(action, code, stopped, meta):
    """(title, text) for the notice when a job ends, or None (Stop pressed, or a quick job)."""
    if stopped or action not in DONE_TITLES:
        return None
    what = DONE_TITLES[action]
    game = (meta or {}).get("title") or ""
    of, disc = (meta or {}).get("set_of"), str((meta or {}).get("disc", ""))
    if of and disc.isdigit() and action == "image":
        if code != 0:
            return f"Disc {disc} of {of} did not save", f"{game}: open CD Archive Station to see what happened."
        if int(disc) >= int(of):
            return f"Disc {disc} of {of} saved", f"{game}: that was the last disc, the game is closed."
        return f"Disc {disc} of {of} saved", f"{game}: put in the next disc and {discset.CLOSE_BY_HAND}."
    if code == 0:
        return f"{what} finished", (f"{game}: " if game else "") + "open CD Archive Station to see the result."
    return f"{what} stopped with an error", (f"{game}: " if game else "") + "open CD Archive Station to see what happened."


def auto_repair_plan(action, code, stopped, meta, r, c):
    """The repair command to start on its own after a read (image or "Read damaged parts again") that left real
    files damaged, or None. Not mid-set (the next disc goes in first), not after Stop or an error, and not
    when only run-out or non-file sectors are unproven. cfg auto_repair False switches it off."""
    meta = meta or {}
    if action not in ("image", "refine") or code != 0 or stopped or not c.get("auto_repair", True):
        return None
    disc, of = str(meta.get("disc", "")), meta.get("set_of")
    if not disc.isdigit() or (of and int(disc) < int(of)):
        return None
    if not r or r.get("status") != "COMPLETED_WITH_ERRORS":
        return None
    files = list((r.get("impact") or {}).get("files") or [])
    files += [f for it in r.get("nested") or [] for f in it.get("damaged_files") or []]
    if not files:
        return None
    return ["repair", "--package", norm_name(meta.get("package", "")), "--disc", disc, "--auto"]


def balloon_script(title, text):
    q = lambda x: "'" + str(x).replace("'", "''") + "'"
    return ("Add-Type -AssemblyName System.Windows.Forms; Add-Type -AssemblyName System.Drawing; "
            "$n = New-Object System.Windows.Forms.NotifyIcon; $n.Icon = [System.Drawing.SystemIcons]::Information; "
            f"$n.Visible = $true; $n.ShowBalloonTip(15000, {q(title[:48])}, {q(text[:200])}, 'Info'); "
            "Start-Sleep -Seconds 16; $n.Dispose()")


def notify_done(title, text):
    if hostos.LINUX:
        hostos.notify(title, text)
        return
    if os.name != "nt":
        return
    try:
        subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", balloon_script(title, text)],
                         creationflags=NO_WINDOW, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    except OSError:
        pass


# ---------------------------------------------------------------- one background job at a time
# A saved read whose program is stuck in the tray-open call (the drive stopped answering) may never end: Windows
# keeps a program alive while a driver call of it hangs. After it says so, the window waits this long, then lets go.
STUCK_EXIT_WAIT = 30


class Job:
    def __init__(self):
        self.lock = threading.Lock()
        self.proc = None
        self.info = {"action": None, "running": False, "started": None, "ended": None, "exit": None,
                     "result": None, "identify": None}
        self.log = collections.deque(maxlen=400)

    def running(self):
        return self.proc is not None and self.proc.poll() is None and not self.info.get("detached")

    def start(self, action, args, meta=None, env=None):
        with self.lock:
            if self.running():
                return False, "Another task is still running."
            if movie_on_drive():
                return False, "A movie is being made from the disc drive (Movie Library page). Start this when it has finished."
            cmd = [python_exe(), "-u", os.path.join(HERE, "cdarchive.py")] + args
            self.log.clear()
            self.log.append(f"> {action}: {' '.join(args)}")
            penv = None
            if env:
                penv = dict(os.environ)
                penv.update({k: v for k, v in env.items() if v})
            self.proc = subprocess.Popen(cmd, cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         stdin=subprocess.DEVNULL, creationflags=NO_WINDOW, env=penv,
                                         encoding="utf-8", errors="replace", bufsize=1,
                                         start_new_session=not hostos.WINDOWS)
            keep_ident = self.info.get("identify") if action != "identify" else None
            self.info = {"action": action, "running": True, "started": time.time(), "ended": None,
                         "exit": None, "result": None, "identify": keep_ident, "meta": meta or {},
                         "engine": args[0] if args else ""}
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
            if line.startswith("EJECT FAILED stuck") and self.info.get("result") is not None:
                break                            # the disc is saved; the program may hang in the driver for good
        try:
            rc = p.wait(timeout=STUCK_EXIT_WAIT if self.info.get("result") is not None else None)
        except subprocess.TimeoutExpired:
            rc = 0                               # the read finished and printed its result before the tray hung
            self.info["detached"] = True
            self.log.append("< the disc is saved, but the drive stopped answering when asked to open the tray: "
                            "unplug the drive for a few seconds and plug it back in before the next disc")
        if action == "identify":
            try:
                self.info["identify"] = json.loads("\n".join(buf))
            except ValueError:
                self.info["identify"] = {"error": "Identify was stopped: type the title yourself, then press Read."
                                         if self.info.get("stopping") else "could not read the disc"}
        stopped = bool(self.info.get("stopping"))
        self.info.update(running=False, ended=time.time(), exit=rc, stopping=False, cancelled=stopped)
        self.log.append("< stopped by the user" if stopped else f"< finished with exit code {rc}")
        msg = done_message(action, rc, stopped, self.info.get("meta"))
        if msg:
            notify_done(*msg)
        self._auto_patches(action, rc, stopped)
        self._auto_repair(action, rc, stopped)
        self._problem_report(action, rc, stopped)

    def job_lines(self):
        """The last task's own output (from its "> action" line on)."""
        lines = list(self.log)
        start = max((i for i, l in enumerate(lines) if l.startswith("> ")), default=0)
        return lines[start:][-300:]

    def _problem_report(self, action, code, stopped):
        """A failed task worth a look (and any app crash) is sent to the staff portal on its own, with the end of
        the app log, when this PC is activated and Settings' "Send problem reports" is on (the default)."""
        import bugreport
        self.info.pop("report", None)
        if stopped or code == 0:
            return
        lines = self.job_lines()
        crash = bugreport.has_crash(lines)
        found = job_diagnosis(self.info.get("meta"), lines)
        r = bugreport.build(action, APP_VERSION, lines, note=diagnosis_note(found), meta=self.info.get("meta"),
                            app_log=app_log_tail())
        disc_task = action in ("image", "refine", "repair")       # the disc's diagnosis speaks for these only
        worth = crash or (any(f["report"] for f in found) or not found if disc_task
                          else action not in ("identify", "eject", "finish"))
        self.info["report"] = {"crash": crash, "fingerprint": r["fingerprint"], "title": r["title"],
                               "kinds": sorted({f["kind"] for f in found}), "worth": worth}
        tok = get_secret(activation.TOKEN_NAME)
        if not (worth and tok and cfg().get("portal_reports", True)):
            return
        info = self.info
        info["report"]["sending"] = True

        def go():
            try:
                out = bugreport.send(activation.portal(cfg()), r, tok, STATE)
                info.setdefault("report", {})["sent"] = True
                self.log.append("< problem report sent to the staff portal" + (" (already sent today)" if out.get("skipped") else ""))
            except Exception as e:                   # noqa: BLE001 (no network, activation turned off)
                info.setdefault("report", {})["error"] = str(e)[:200]
                applog_ui(f"problem report not sent: {e}")
            finally:
                info.setdefault("report", {})["sending"] = False
        threading.Thread(target=go, daemon=True, name="problem-report").start()

    def _auto_patches(self, action, code, stopped):
        """A game added (or read again): look its patches up when that hasn't been done this month."""
        meta = self.info.get("meta") or {}
        if action != "image" or code != 0 or stopped or not cfg().get("patch_lookup", True):
            return
        pkg = norm_name(meta.get("package", ""))
        try:
            import patches
            if pkg and patches.due(library_root(), pkg):
                start_patch_lookup(pkg, meta.get("title") or None)
        except Exception as e:                       # noqa: BLE001
            applog_ui(f"patch lookup {pkg}: {e}")

    def _auto_repair(self, action, code, stopped):
        """After a read with damaged files, look for proven copies of them online and build the fixed copy."""
        meta = dict(self.info.get("meta") or {})
        try:
            nn = f"{int(meta.get('disc') or 0):02d}"
            r = json.load(open(os.path.join(copy_root("original"), norm_name(meta.get("package", "")), f"Disc_{nn}",
                                            "read_result.json"), encoding="utf-8"))
        except (OSError, ValueError):
            r = None
        args = auto_repair_plan(action, code, stopped, meta, r, cfg())
        if not args:
            return
        self.log.append("< files are damaged: looking for proven copies online to build the fixed copy")
        ok, why = self.start("repair", args, dict(meta, auto=True), env={"CDAS_VT_KEY": get_secret("virustotal_key")})
        if not ok:
            self.log.append("< automatic repair not started: " + why)

    def finish_now(self):
        """Ask a running disc read to stop retrying and save what is proven (it checks for this file)."""
        if not self.running() or self.info.get("action") != "image" or self.info.get("engine", "deep") != "deep":
            return False
        try:
            open(os.path.join(library_root(), ".finish_now"), "w").close()
        except OSError:
            return False
        self.info["finishing"] = True
        self.log.append("< finish now: the retries end early, then the image is saved")
        return True

    def cancel(self):
        """Stop the running task. Windows ends the program only once the drive answers its last command
        (up to a minute on a scratched disc), so the job says "stopping" until then."""
        if not self.running():
            return False
        if not self.info.get("stopping"):
            self.info["stopping"] = True
            self.log.append("< cancelled by user: stopping when the drive finishes its last read")
        try:
            if hostos.WINDOWS:
                subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T", "/F"],
                               capture_output=True, creationflags=NO_WINDOW, timeout=10)
            else:                                    # the job runs in its own session: end its whole group
                os.killpg(self.proc.pid, 15)
        except (OSError, subprocess.SubprocessError):
            pass
        return True


JOB = Job()
DRIVE = DriveWatch()
LAST_PING = [time.time()]


def norm_name(s):
    """Same folder name rule as cdarchive.norm."""
    return re.sub(r"_+", "_", re.sub(r"[^A-Za-z0-9]+", "_", s or "")).strip("_")


def game_set_status(gs, rs):
    """Where a multi-disc game stands: which discs are read, which one comes next, whether it's complete."""
    return discset.status(gs, rs)


def _set_for(c, pkg):
    """The open set of this game, or None."""
    gs = c.get("game_set")
    return gs if gs and gs.get("package", "").lower() == norm_name(pkg).lower() else None


def start_set(c, pkg, title, count, kind="install disc", notes="", insert=None):
    """Open a guided set (or keep the open one of the same game: its skipped discs stay skipped)."""
    old = _set_for(c, pkg) or {}
    c["game_set"] = {"skipped": old.get("skipped") or [], "package": norm_name(pkg), "title": title, "expected": min(count, 99), "guided": True,
                     "kind": kind, "notes": notes, "notice": None,
                     "used_insert": DRIVE.state.get("insert", 0) if insert is None else insert}
    save_cfg(c)
    return c["game_set"]


def set_read(c, gs, st, why="auto"):
    """Read the disc in the drive as the set's next disc; it is ejected when it's saved."""
    gs["used_insert"], gs["notice"] = DRIVE.state.get("insert", 0), None
    save_cfg(c)
    return run_action({"action": "image", "package": gs["package"], "title": gs.get("title") or gs["package"],
                       "disc": str(st["next"]), "discs": str(st["expected"]), "kind": gs.get("kind") or "install disc",
                       "notes": gs.get("notes") or "", "set_read": why})


def set_tick():
    """The set's autopilot, run every couple of seconds by the drive watcher: a newly inserted disc is read as
    the next disc of the open set, a disc of the set that is already read (or whose label names another disc)
    is refused and ejected, and when no disc is left the game is closed."""
    c = cfg()
    gs = c.get("game_set")
    if not gs or not gs.get("guided") or JOB.running() or movie_on_drive():
        return None
    st = game_set_status(gs, inventory())
    if not st:
        return None
    if st["over"]:
        if not st["complete"] and not gs.get("closing"):      # skipped discs: close the game with them missing
            gs["closing"] = True
            save_cfg(c)
            return run_action({"action": "finish", "package": gs["package"], "expected": str(st["expected"])})
        return None
    d = DRIVE.state
    ins = d.get("insert", 0)
    if not d.get("ready") or ins <= int(gs.get("used_insert", -1)):
        return None
    bad = discset.check_disc(st, d.get("label", ""), d.get("serial", ""), inventory())
    if bad:
        gs["used_insert"], gs["notice"] = ins, bad[1]
        gs["wrong"] = bad[0]
        save_cfg(c)
        if bad[0] == "again":
            JOB.start("eject", ["eject"])
        return None
    gs.pop("wrong", None)
    return set_read(c, gs, st)


_PROGRAMS = (".exe", ".com", ".bat", ".msi", ".inf")


def is_movie_dvd(root):
    """A DVD-Video (VIDEO_TS\\VIDEO_TS.IFO) with no program at the top: a movie, not a game. Game DVDs that carry a
    VIDEO_TS folder for their trailers also have a setup program or autorun, so they stay in the Disc Reader."""
    try:
        if not os.path.isfile(os.path.join(root, "VIDEO_TS", "VIDEO_TS.IFO")):
            return False
        return not any(n.lower().endswith(_PROGRAMS) for n in os.listdir(root))
    except OSError:
        return False


def disc_folder():
    """Where the disc in the Disc Reader's drive shows its files ("" when there is no disc or it can't be seen)."""
    letter = str(cfg().get("drive", hostos.default_drive()) or "")
    if not letter:
        return ""
    if hostos.LINUX:
        return hostos.disc_root(letter, mount=False) or ""
    return letter[:2] + "\\"


_VAULT_CACHE = {"t": 0, "lib": None}


def vault_view():
    """Disks the vault can go on (size, free space, the vault found on each) and the library's size."""
    import vault
    lib = library_root()
    if time.time() - _VAULT_CACHE["t"] > 120 or _VAULT_CACHE.get("root") != lib:
        _VAULT_CACHE.update(t=time.time(), root=lib, lib=vault.library_size(lib) if os.path.isdir(lib) else
                            {"files": 0, "bytes": 0})
    try:
        ds = vault.drives(lib, extra=[x for x in (cfg().get("vault_folders") or []) if os.path.isdir(x)])
    except Exception as e:                        # noqa: BLE001  a drive that vanishes mid-listing
        ds, err = [], str(e)
    else:
        err = None
    return {"drives": ds, "library": _VAULT_CACHE["lib"], "library_root": lib, "chosen": cfg().get("vault_drive"),
            "verify_days": vault.VERIFY_DAYS, "error": err}


def vault_folder_op(d):
    """POST /api/vault: add a vault folder by hand (a NAS share like \\\\nas\\backups, a mounted web disk, a
    Dropbox/OneDrive folder) by typing it (op add) or with the folder picker (op pick)."""
    op = d.get("op")
    if op == "pick":
        path = pick_path(folder=True)
        if not path:
            return 200, {"ok": True, "cancelled": True}
    elif op == "add":
        path = str(d.get("path", "")).strip().strip('"')
    elif op == "forget":
        c = cfg()
        c["vault_folders"] = [x for x in (c.get("vault_folders") or []) if x != d.get("path")]
        save_cfg(c)
        return 200, {"ok": True}
    else:
        return 400, {"error": "unknown op"}
    if not path or not os.path.isdir(path):
        return 409, {"ok": False, "message": "That folder can't be opened from this PC. For a NAS, type its share "
                                             "like \\\\nas\\backups and make sure Windows can open it in File Explorer."}
    c = cfg()
    c["vault_folders"] = ([path] + [x for x in (c.get("vault_folders") or []) if x != path])[:8]
    c["vault_drive"] = path
    save_cfg(c)
    _VAULT_CACHE["t"] = 0
    return 200, {"ok": True, "path": path}


def vault_action(d):
    import vault
    op, drive = str(d.get("op", "")), str(d.get("drive", "")).strip()
    if op not in ("copy", "verify", "restore"):
        return False, "Unknown vault step."
    if not drive or not os.path.isdir(drive):
        return False, "Pick the vault disk first (plug it in, then press Refresh)."
    lib = library_root()
    if op == "copy" and vault.same_disk(drive, lib):
        return False, ("That is the library's own disk, so it isn't an off-site copy. Plug in a separate external "
                       "hard drive and pick it.")
    if op != "copy" and not vault.status(drive)["exists"]:
        return False, "There is no vault on that disk yet: press Copy to vault first."
    c = cfg()
    c["vault_drive"] = drive
    if not any(os.path.normcase(drive) == os.path.normcase(x["path"]) for x in vault._listing()):
        c["vault_folders"] = ([drive] + [x for x in (c.get("vault_folders") or []) if x != drive])[:8]
    save_cfg(c)
    return JOB.start("vault", ["vault", op, "--to", drive], {"title": "Vault", "drive": drive})


def run_action(d):
    """Translate an interface action into a cdarchive.py command line."""
    a = d.get("action")
    pkg, disc, title = str(d.get("package", "")).strip(), str(d.get("disc", "1")).strip(), str(d.get("title", "")).strip()
    kind, notes = str(d.get("kind", "install disc")).strip(), str(d.get("notes", "")).strip()
    need = lambda: (pkg and title and disc.isdigit()) or None
    meta = {"package": pkg, "disc": disc, "title": title}
    if a == "identify":
        return JOB.start("identify", ["inspect"])
    if a == "set_clear":
        c = cfg()
        c["game_set"] = None
        save_cfg(c)
        return True, "The next disc is a new game."
    if a == "set_start":
        # tell the station up front: "this game has N discs". The disc in the drive now (if any) is disc 1.
        count = str(d.get("discs", "")).strip()
        if not (pkg and title) or not count.isdigit() or not 2 <= int(count) <= 99:
            return False, "Type the title and how many discs the game has (2 or more)."
        c = cfg()
        ins = DRIVE.state.get("insert", 0)
        start_set(c, pkg, title, int(count), kind, notes, insert=ins - 1 if DRIVE.state.get("ready") else ins)
        st = game_set_status(c["game_set"], inventory())
        return True, discset.prompt(st)
    if a in ("set_skip", "set_read_anyway"):
        c = cfg()
        gs = c.get("game_set")
        st = game_set_status(gs, inventory()) if gs else None
        if not st or st["over"]:
            return False, "No disc set is open."
        if a == "set_skip":
            gs["skipped"] = sorted(set(gs.get("skipped") or []) | {st["next"]})
            gs["notice"] = None
            save_cfg(c)
            return True, f"Disc {st['next']} skipped: the game closes without it."
        if not DRIVE.state.get("ready"):
            return False, "Put the disc in first."
        return set_read(c, gs, st, "anyway")
    if a in ("image", "salvage"):
        if not need():
            return False, "Title, folder name and disc number are required."
        if not d.get("as_data") and is_movie_dvd(disc_folder()):
            return False, ("This is a movie DVD. Make it in the Movie Library: it copies the disc's movie files as "
                           "they are, gets past damaged spots quickly, and makes an MP4 you can play anywhere. The Disc "
                           "Reader reads CDs and game discs sector by sector, which a movie DVD doesn't need.")
        c = cfg()
        mode = c.get("read_mode", "deep")
        sub = a
        if a == "image":
            sub = {"standard": "standard", "raw": "image"}.get(mode, "deep")
        args = [sub, "--package", pkg, "--disc", disc, "--title", title, "--kind", kind]
        if notes:
            args += ["--notes", notes]
        if sub == "image":
            args += ["--format", d.get("format", "auto")] + (["--deep"] if d.get("deep") else [])
        if sub == "deep":
            args += ["--plan", d.get("plan") or c.get("read_plan", "deep"), "--budget", str(int(c.get("reread_minutes", 90)))]
            if d.get("eject", c.get("eject_after", True)):
                args.append("--eject")
        # "Disc 1 of 3": a guided set. Discs 2 and 3 are asked for, read into the same game as they go in,
        # each disc comes out when it's saved, and the game closes after the last one
        count = str(d.get("discs", "")).strip()
        count = int(count) if count.isdigit() else 0
        if count > 1:
            if not d.get("set_read"):
                start_set(c, pkg, title, count, kind, notes)
            args += ["--discs", str(min(count, 99))]
            if "--eject" not in args:
                args.append("--eject")
            meta.update(set_of=min(count, 99))
        elif c.get("game_set") and c["game_set"].get("package", "").lower() != norm_name(pkg).lower():
            c["game_set"] = None                 # a different game: the old set is over
            save_cfg(c)
        return JOB.start(a, args, meta)
    if a == "repair":
        if not (pkg and disc.isdigit()):
            return False, "Choose a disc first."
        args = ["repair", "--package", pkg, "--disc", disc]
        for s in d.get("sources", []):
            if str(s).strip():
                args += ["--source", str(s).strip()]
        for i in d.get("ia", []):
            if re.fullmatch(r"[\w.\-]{1,120}", str(i)):
                args += ["--ia", str(i)]
        if d.get("auto"):
            args.append("--auto")
        if len(args) == 5:
            return False, "Add at least one place to look (a file, folder, archive, disc image, link or archive.org item)."
        return JOB.start("repair", args, meta, env={"CDAS_VT_KEY": get_secret("virustotal_key")})
    if a == "mountcheck":
        if not (pkg and disc.isdigit()):
            return False, "Choose a disc first."
        return JOB.start("mountcheck", ["mountcheck", "--package", pkg, "--disc", disc], meta)
    if a == "refine":
        if not (pkg and disc.isdigit()):
            return False, "Choose a disc first."
        c = cfg()
        args = ["refine", "--package", pkg, "--disc", disc, "--plan", d.get("plan") or c.get("read_plan", "deep"),
                "--budget", str(int(c.get("reread_minutes", 90)))]
        if c.get("eject_after", True):
            args.append("--eject")
        return JOB.start("refine", args, meta)
    if a == "health":
        return JOB.start("health", ["health"] + (["--quick"] if d.get("quick") else []) + (["--repair"] if d.get("repair") else []),
                         {"title": "Library"})
    if a == "vault":
        return vault_action(d)
    if a == "prove":
        if d.get("all") or not (pkg and disc.isdigit()):
            return JOB.start("prove", ["prove", "--all"], {"title": "Library"})
        return JOB.start("prove", ["prove", "--package", pkg, "--disc", disc], meta)
    if a == "recovery":
        if d.get("all"):
            return JOB.start("recovery", ["recovery", "--all"], {"title": "Library"})
        if not (pkg and disc.isdigit()):
            return False, "Choose a disc first."
        return JOB.start("recovery", ["recovery", "--package", pkg, "--disc", disc], meta)
    if a == "chd":
        if d.get("all"):
            return JOB.start("chd", ["chd", "--all"], {"title": "Library"})
        if not (pkg and disc.isdigit()):
            return False, "Choose a disc first."
        return JOB.start("chd", ["chd", "--package", pkg, "--disc", disc], meta)
    if a == "musiccheck":
        if not (pkg and disc.isdigit()):
            return False, "Choose a disc first."
        return JOB.start("musiccheck", ["musiccheck", "--package", pkg, "--disc", disc], meta)
    if a == "music":
        if not (pkg and disc.isdigit()):
            return False, "Choose a disc first."
        return JOB.start("music", ["music", "--package", pkg, "--disc", disc], meta)
    if a == "patch":
        if not (pkg and disc.isdigit() and str(d.get("patch", "")).strip()):
            return False, "Choose the patch file or folder."
        return JOB.start("patch", ["patch", "--package", pkg, "--disc", disc, "--patch", str(d["patch"]).strip()], meta)
    if a == "extract":
        if not (pkg and disc.isdigit()):
            return False, "Choose a disc first."
        return JOB.start("extract", ["extract", "--package", pkg, "--disc", disc, "--copy", d.get("copy", "original")], meta)
    if a == "finish":
        if not pkg:
            return False, "Folder name is required."
        n = str(d.get("expected", ""))
        if not n.isdigit():
            n = str(known_disc_count(copy_root("original"), pkg, cfg().get("game_set"), inventory()))
        args = ["finish", "--package", pkg, "--expected", n]
        return JOB.start("finish", args, {"package": pkg})
    if a == "move":
        to = str(d.get("to", "")).strip()
        if not pkg or not to:
            return False, "Choose the game and its new name."
        args = ["move", "--package", pkg, "--to", to]
        if str(d.get("disc", "")).isdigit():
            args += ["--disc", str(int(d["disc"])), "--to-disc", str(int(d.get("to_disc") or d["disc"]))]
        if title:
            args += ["--title", title]
        return JOB.start("move", args, {"package": to})
    if a in ("eject", "report"):
        return JOB.start(a, [a])
    return False, f"Unknown action {a!r}"


def command_watch():
    """Process tray/legacy commands and coordinate a safe application shutdown."""
    while not SHUTDOWN.is_set():
        try:
            if os.path.exists(COMMAND_FILE):
                d = json.load(open(COMMAND_FILE, encoding="utf-8-sig"))
                os.remove(COMMAND_FILE)
                action = d.get("action")
                if action == "open":
                    url = already_running()
                    if url:
                        open_window(url)
                elif action == "settings":
                    url = already_running()
                    if url:
                        open_window(url + "#settings")
                elif action == "cancel":
                    JOB.cancel()
                elif action == "unmount":
                    try:
                        import mountplay
                        mountplay.unmount_all_wincdemu()
                        for m in mountplay.mounted():
                            try:
                                mountplay.unmount_iso(m["image"])
                            except Exception:
                                pass
                    except Exception as e:
                        notify_done("Unmount failed", str(e))
                elif action == "exit":
                    active = JOB.running() or movie_busy() or network_busy() or bool(SHARE and SHARE.active)
                    if active:
                        notify_done("CD Archive Station is busy",
                                    "Finish or stop the active operation before exiting.")
                    elif SERVER is not None:
                        if NETWORK:                  # paused downloads finish saving where they stopped
                            NETWORK.stop_all(wait=3)
                        SHUTDOWN.set()
                        SERVER.shutdown()
                elif action != "message":
                    run_action(d)
        except (OSError, ValueError):
            pass
        time.sleep(0.5)


# ---------------------------------------------------------------- archive data
def delete_copies(pkg, disc, copy):
    """Delete one disc (disc = "1".."99") or a whole game (disc = "") from one copy folder or all of them,
    and drop the matching INVENTORY.csv rows. Returns the copies that were deleted."""
    gone = []
    for c in (COPIES if copy == "all" else (copy,)):
        target = os.path.join(copy_root(c), pkg) if not disc.isdigit() else os.path.join(copy_root(c), pkg, f"Disc_{int(disc):02d}")
        if os.path.isdir(target) and inside_roots(target):
            hostos.rmtree(target)
            gone.append(c)
            parent = os.path.dirname(target)
            if disc.isdigit() and os.path.isdir(parent) and not [x for x in os.listdir(parent) if not x.startswith(".")]:
                hostos.rmtree(parent)
    if copy == "all" and disc.isdigit():                 # the disc's FLAC music copy goes with it
        md = os.path.join(library_root(), "music", pkg, f"Disc_{int(disc):02d}")
        if os.path.isdir(md) and inside_roots(md):
            hostos.rmtree(md)
            gone.append("music")
            if not [x for x in os.listdir(os.path.dirname(md)) if not x.startswith(".")]:
                hostos.rmtree(os.path.dirname(md))
    if copy in ("all", "original"):
        inv = os.path.join(library_root(), "INVENTORY.csv")
        with hostos.file_lock(inv):
            _drop_rows(inv, pkg, disc)
    return gone


GAME_SIDE = ("play", "patches", "music", os.path.join("artwork", "games"))   # a game's folders outside the copies


def delete_game(pkg):
    """Delete a whole game, whether it has discs or not: every copy of every disc, its installed copy,
    patches, FLAC music, cover and INVENTORY.csv rows. A disc set waiting for this game ends. Returns the
    places that held something."""
    if not pkg or pkg in (".", "..") or pkg.startswith(".") or any(ch in pkg for ch in "\\/:"):
        raise ValueError("bad game name")
    lib = library_root()
    gone = []
    for c in COPIES:
        target = os.path.join(copy_root(c), pkg)
        if os.path.isdir(target) and inside_roots(target):
            hostos.rmtree(target)
            gone.append(c)
    for side in GAME_SIDE:
        target = os.path.join(lib, side, pkg)
        if os.path.isdir(target) and inside_roots(target):
            hostos.rmtree(target)
            gone.append(side.replace(os.sep, "/"))
    inv = os.path.join(lib, "INVENTORY.csv")
    if os.path.exists(inv):
        with hostos.file_lock(inv):
            _drop_rows(inv, pkg, "")
    c = cfg()
    if (c.get("game_set") or {}).get("package", "").lower() == pkg.lower():
        c["game_set"] = None
        save_cfg(c)
    return gone


def game_busy(pkg):
    """Is a running task working on this game, or on the whole library (a task that names no game)?"""
    if not JOB.running():
        return False
    other = str(((JOB.info or {}).get("meta") or {}).get("package") or "")
    return not other or norm_name(other).lower() == pkg.lower()


def _drop_rows(inv, pkg, disc):
    """Drop the INVENTORY.csv rows of a deleted game or disc (caller holds the inventory lock)."""
    try:
        with open(inv, encoding="utf-8-sig", newline="") as f:      # read everything BEFORE rewriting the file
            rd = csv.DictReader(f)
            fields, rows = list(rd.fieldnames or []), list(rd)
    except OSError:
        return
    keep = [r for r in rows if not (r.get("software_package") == pkg and
                                    (not disc.isdigit() or str(r.get("disc_number")) == str(int(disc))))]
    if fields and len(keep) != len(rows):
        tmp = f"{inv}.{os.getpid()}.tmp"
        with open(tmp, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fields, extrasaction="ignore")
            w.writeheader()
            w.writerows(keep)
        os.replace(tmp, inv)


def inventory():
    p = os.path.join(library_root(), "INVENTORY.csv")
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


def disc_info(pkg, disc):
    """Everything known about one disc: copies present, verdict, impact, image paths."""
    nn = f"{int(disc):02d}"
    base = f"{pkg}_Disc_{nn}"
    out = {"base": base, "copies": {}}
    for c in COPIES:
        dd = os.path.join(copy_root(c), pkg, f"Disc_{nn}")
        if os.path.isdir(dd):
            fs = os.listdir(dd)
            out["copies"][c] = {"dir": dd, "iso": base + ".iso" in fs, "cue": base + ".cue" in fs,
                                "files": len(fs), "size": sum(os.path.getsize(os.path.join(dd, f)) for f in fs
                                                              if os.path.isfile(os.path.join(dd, f)))}
    try:
        r = read_result(os.path.join(copy_root("original"), pkg, f"Disc_{nn}"))
        if not r:
            raise ValueError("no read result")
        out["verdict"] = r.get("verdict")
        out["status"] = r.get("status")
        out["impact"] = r.get("impact")
        out["recovered"] = len(r.get("recovered", []))
        out["unrecovered"] = [x["lba"] for x in r.get("unrecovered", [])][:2000]
        out["bad_sectors"] = r.get("bad_sectors", 0)
        out["refinable"] = bool(str(r.get("engine", "")).startswith("deep") and r.get("bad_sectors")
                                and (r.get("tracks") or [{}])[0].get("bad_count"))
        out["redump"] = {"game": r.get("redump_game"), "tracks": r.get("redump_tracks"), "exact": r.get("redump_exact")}
        import protrecord
        out["protection"] = protrecord.summary(r)
        import cdarchive
        out["rescan"] = cdarchive.rescan_reasons(r)
        out["seconds"] = r.get("seconds")
        import diagnose
        out["diagnosis"] = diagnose.disc(r)
    except (OSError, ValueError):
        pass
    od = os.path.join(copy_root("original"), pkg, f"Disc_{nn}")
    import repair
    out["last_repair"] = repair.last_result(od)
    try:
        out["has_music"] = "AUDIO" in open(os.path.join(od, base + ".cue"), encoding="utf-8", errors="replace").read().upper()
    except OSError:
        out["has_music"] = False
    try:
        mc = json.load(open(os.path.join(od, "music_check.json"), encoding="utf-8"))
        out["music"] = {"summary": mc.get("summary"), "all_matched": mc.get("all_matched"), "date": mc.get("date")}
    except (OSError, ValueError):
        pass
    try:
        mf = json.load(open(os.path.join(library_root(), "music", pkg, f"Disc_{nn}", "music.json"), encoding="utf-8"))
        out["flac"] = {"tracks": len(mf.get("tracks") or []), "note": mf.get("note"), "date": mf.get("date")}
    except (OSError, ValueError):
        pass
    return out


def known_disc_count(a, pkg, gs, rs):
    """How many discs a game has, without asking: the count stored when it was set or closed, else the count
    chosen with "Of" on disc 1, else the highest disc read so far, else 1."""
    try:
        n = json.load(open(os.path.join(a, pkg, ".package_state.json"), encoding="utf-8")).get("expected")
        if isinstance(n, int) and n > 0 or str(n or "").isdigit() and int(n) > 0:
            return int(n)
    except (OSError, ValueError, AttributeError):
        pass
    if gs and norm_name(gs.get("package", "")) == norm_name(pkg) and int(gs.get("expected") or 0) > 0:
        return int(gs["expected"])
    nums = [int(r["disc_number"]) for r in rs
            if r.get("software_package") == pkg and str(r.get("disc_number", "")).isdigit()]
    return max(nums) if nums else 1


def disc_copies(pkg, n):
    """The library folders that hold disc n of a game: original, fixed, patched, files, and music (FLAC tracks)."""
    d = f"Disc_{int(n):02d}"
    return [c for c in COPIES + ("music",) if os.path.isdir(os.path.join(library_root(), c, pkg, d))]


def library():
    lib = library_root()
    a = copy_root("original")
    pk = collections.OrderedDict()
    for r in inventory():
        pk.setdefault(r["software_package"], []).append(r)
    names = set(pk)
    for c in COPIES:
        try:
            names |= {n for n in os.listdir(copy_root(c)) if os.path.isdir(os.path.join(copy_root(c), n)) and not n.startswith((".", "_"))}
        except OSError:
            pass
    out = []
    gs = cfg().get("game_set")
    for n in sorted(names, key=str.lower):
        rs = pk.get(n, [])
        copies = [c for c in COPIES if os.path.isdir(os.path.join(copy_root(c), n))]
        out.append({"package": n, "title": ((rs[0].get("title") if rs else "") or n), "discs": rs,
                    "state": package_state(a, n), "copies": copies, "expected": known_disc_count(a, n, gs, rs),
                    "has_images": "original" in copies, "has_files": "files" in copies, "art": art_stamp("games", n),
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
    r = os.path.realpath(library_root())
    try:
        return os.path.commonpath([p, r]) == r
    except ValueError:
        return False


def read_progress():
    a = library_root()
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
    a = library_root()
    try:
        return json.load(open(os.path.join(a, ".readmap.json"), encoding="utf-8"))
    except (OSError, ValueError):
        return None


def state():
    lib = library_root()
    try:
        du = shutil.disk_usage(lib if os.path.exists(lib) else os.path.splitdrive(lib)[0] + "\\")
        disk = {"free": du.free, "total": du.total}
    except OSError:
        disk = None
    c = cfg()
    return {"version": APP_VERSION, "os": "linux" if hostos.LINUX else "windows", "config": {"library_root": lib, "drive": c.get("drive", hostos.default_drive()),
                                               "read_mode": c.get("read_mode", "deep"),
                                               "read_plan": c.get("read_plan", "deep"),
                                               "reread_minutes": c.get("reread_minutes", 90),
                                               "eject_after": c.get("eject_after", True),
                                               "protection_scan": c.get("protection_scan", True),
                                               "auto_repair": c.get("auto_repair", True),
                                               "recovery_percent": c.get("recovery_percent", 5),
                                               "chd_copy": bool(c.get("chd_copy", False)),
                                               "update_check_hours": c.get("update_check_hours", UPDATE_EVERY_H),
                                               "github_token_set": bool(c.get("github_token_dpapi") or c.get("github_token")),
                                               "portal_reports": c.get("portal_reports", True),
                                               "virustotal_key_set": has_secret(c, "virustotal_key"),
                                               "update_repo": c.get("update_repo") or UPDATE_REPO},
            "activation": activation_status(), "update": dict(UPDATE), "update_auto": {k: AUTO_UPDATE.get(k) for k in ("checked", "latest", "newer", "name", "url", "notes")},
            "tools": dict(TOOLS_STATE), "wine": dict(WINE.state), "import": dict(IMPORT_STATE), "movie": dict(MOVIE_STATE), "ia": dict(IA_STATE), "dlq": {"jobs": dlq().list(), "counts": dlq().counts()}, "conns": dlconns.BOARD.snapshot(), "book": dict(BOOK_STATE),
            "helpers": helpers_banner(c), "game_set": current_set(c),
            "drive": DRIVE.state, "job": {**JOB.info, "running": JOB.running(), "log": list(JOB.log)[-150:]},
            "progress": read_progress(), "map": read_map() if JOB.running() else None, "disk": disk,
            "computer": os.environ.get("COMPUTERNAME", ""),
            "share": ({"status": SHARE.status, "pending": sum(1 for r in SHARE.state["requests"] if r["status"] == "pending")}
                      if SHARE else {"status": "off", "pending": 0})}


def current_set(c):
    gs = game_set_status(c.get("game_set"), inventory())
    if not gs:
        return None
    if not JOB.running() and (gs["complete"] or (gs["over"] and JOB.info.get("action") == "finish"
                                                 and JOB.info.get("exit") == 0)):
        c["game_set"] = None                     # every disc is read (or skipped): the game closed itself
        save_cfg(c)
        return dict(gs, closed=True)
    j = JOB.info
    if (not gs["notice"] and not JOB.running() and (j.get("meta") or {}).get("set_of") and j.get("exit") not in (0, None)
            and not j.get("cancelled") and str((j.get("meta") or {}).get("disc")) == str(gs["next"])
            and norm_name((j.get("meta") or {}).get("package", "")).lower() == gs["package"].lower()):
        gs["notice"] = (f"Disc {gs['next']} did not save. Clean it, put it back in and {discset.CLOSE_BY_HAND}: "
                        f"it is read again by itself. Or skip it.")
    gs["prompt"] = discset.prompt(gs)
    return gs


# ---------------------------------------------------------------- Mount & Play, helper programs, logs
TOOLS_STATE = {"stage": None, "message": "", "seq": 0}
_HELPERS = {"t": 0, "st": {}}
HELPER_NAMES = {"wincdemu": "WinCDEmu", "directx": "DirectX 9 runtime", "directplay": "DirectPlay"}


def helpers_banner(c):
    """Which game helpers are missing (checked at most every 30 s), and whether the bar was put off
    for this version (it comes back after each update until they are installed)."""
    import tools
    if os.name != "nt":
        return {"missing": [], "dismissed": True}
    if time.time() - _HELPERS["t"] > 30 or TOOLS_STATE.get("stage") == "working":
        try:
            _HELPERS.update(t=time.time(), st=tools.helpers_status())
        except Exception:                              # noqa: BLE001  never block the page on this
            _HELPERS.update(t=time.time(), st={})
    return {"missing": [HELPER_NAMES[k] for k, v in _HELPERS["st"].items() if k in HELPER_NAMES and not v],
            "dismissed": c.get("helpers_dismissed_version") == APP_VERSION}


def _tool_progress(got, total):
    TOOLS_STATE.update(got=got, total=total)


def _bg_tool(name, fn):
    def run():
        import tools
        try:
            TOOLS_STATE.update(stage="working", message=f"Downloading {name}…", got=0, total=0)
            tools.PROGRESS = _tool_progress
            r = fn()
            TOOLS_STATE.update(stage="done", message=r if isinstance(r, str) and r else f"{name} is ready")
        except Exception as e:                       # noqa: BLE001  shown to the user
            TOOLS_STATE.update(stage="error", message=f"{name}: {e}")
        finally:                                     # the page reloads the helper list when seq moves
            tools.PROGRESS = None
            TOOLS_STATE.update(got=0, total=0)
            _HELPERS["t"] = 0
            TOOLS_STATUS.refresh_now(wait=30)            # the helper list shows the new tool when seq moves
            TOOLS_STATE["seq"] = TOOLS_STATE.get("seq", 0) + 1
    if TOOLS_STATE.get("stage") == "working":
        return False
    threading.Thread(target=run, daemon=True).start()
    return True


_PLATFORM = {}


def _platform(img):
    """mountplay.disc_platform(img), remembered per image file."""
    import mountplay
    try:
        key = (img, os.path.getmtime(img))
    except OSError:
        return {}
    if key not in _PLATFORM:
        _PLATFORM[key] = mountplay.disc_platform(img)
    return _PLATFORM[key]


_WINE_ST = {"t": 0, "v": None}


def wine_status():
    """winerun.status(), asked at most every 30 s (it starts 'wine --version')."""
    import winerun
    if time.time() - _WINE_ST["t"] > 30 or _WINE_ST["v"] is None:
        _WINE_ST.update(t=time.time(), v=winerun.status())
    return dict(_WINE_ST["v"])


class _WineJob:
    """Placeholder until winerun is imported (Windows never imports it)."""
    state = {"stage": None, "message": "", "pkg": None}

    def busy(self):
        return False


WINE = _WineJob()


def _wine_job():
    global WINE
    import winerun
    if not isinstance(WINE, winerun.Job):
        WINE = winerun.Job()
    return WINE


def wine_ready_disc(pkg, img, prefix_version=None):
    """Mount the disc, set up the game's Wine folder, make D: the disc. Returns (prefix, mount folder)."""
    import mountplay, winerun
    lib = library_root()
    music = img.lower().endswith(".cue") and mountplay.cdemu_ready()      # CD music needs a real (CDEmu) drive
    folder = mountplay.mount(img, music=music)
    dev = mountplay.cdemu_device(img) if music else None
    vol = mountplay.volume_of(img) or {}
    pfx = os.path.join(lib, "play", pkg, "wine")
    st = mountplay.settings(lib, pkg)
    winerun.init_prefix(pfx, prefix_version or st.get("winver") or winerun.DEFAULT_VERSION)
    winerun.attach_cd(pfx, folder, vol.get("label", ""), vol.get("serial", ""), device=dev)
    return pfx, folder


def wine_op(op, pkg, disc, img, info, d):
    import mountplay, winerun
    lib = library_root()
    st = info["settings"]
    job = _wine_job()
    if op == "wine_stop":
        job.stop()
        return True, "Stopped"
    if op == "wine_version":
        v = str(d.get("version", ""))
        if v not in winerun.VERSIONS:
            return False, "unknown Windows version"
        st["winver"] = v
        mountplay.save_settings(lib, pkg, st)
        pfx = os.path.join(lib, "play", pkg, "wine")
        if os.path.exists(os.path.join(pfx, "system.reg")):
            winerun.init_prefix(pfx, v)
        return True, f"This game now sees Windows {v[3:].upper() if v != 'winxp' else 'XP'}"
    if op == "wine_folder":
        p = os.path.join(lib, "play", pkg, "wine", "drive_c")
        if not os.path.isdir(p):
            return False, "Install the game first."
        hostos.open_path(p)
        return True, "Opened"
    if op == "wine_menu":
        if d.get("on") is False:
            winerun.remove_launcher(pkg)
            return True, "Removed from the app menu"
        if not st.get("wine_play"):
            return False, "Pick the game's program first."
        winerun.write_launcher(pkg, disc, pkg)
        return True, "Added to the app menu"
    if not wine_status().get("wine"):
        return False, "Wine is not installed: press 'Add Windows game support' first."
    if job.busy():
        return False, "A Wine install is running: finish or stop it first."
    if op == "wine_extra":
        return wine_extra(pkg, st, str(d.get("name", "")), bool(d.get("on")), job)
    if op == "windows_setup":
        prog = d.get("program") or (info["installers"] or [""])[0]
        if not prog:
            return False, "This disc has no install program in its main folder."

        def go():
            try:
                job.state = {"stage": "working", "message": "Mounting the disc and setting up Wine for this game "
                             "(the first time takes up to a minute)…", "pkg": pkg, "started": time.time()}
                pfx, folder = wine_ready_disc(pkg, img)
                before = winerun.snapshot(pfx)

                def done():
                    progs = winerun.find_programs(pfx, before)
                    s2 = mountplay.settings(lib, pkg)
                    known = {p["path"].lower() for p in s2.get("wine_programs", [])}
                    s2["wine_programs"] = progs + [p for p in s2.get("wine_programs", []) if p["path"].lower() not in
                                                   {x["path"].lower() for x in progs}]
                    if progs and not s2.get("wine_play"):
                        s2["wine_play"] = progs[0]["path"]
                    mountplay.save_settings(lib, pkg, s2)
                    if s2.get("wine_play"):
                        winerun.write_launcher(pkg, disc, pkg)
                    if not s2.get("wine_play"):
                        return ("Setup has finished, but no game program was found. Use 'Open the game's C: drive' "
                                "to look, or install again.")
                    new = len([p for p in progs if p["path"].lower() not in known])
                    return (f"Installed ({new} new program(s)). Play starts {s2['wine_play'].split(chr(92))[-1]}; "
                            "it is in your app menu too.")
                cd = os.path.join(lib, "play", pkg, "cd")
                job.run_install(pfx, "D:\\" + prog.lstrip("\\"), cd, on_done=done, pkg=pkg,
                                log=os.path.join(lib, "play", pkg, "wine.log"))
            except Exception as e:                    # noqa: BLE001  shown to the user
                job.state = {"stage": "error", "message": f"Wine install: {e}", "pkg": pkg}
        threading.Thread(target=go, daemon=True).start()
        return True, f"Starting {prog} with Wine…"
    if op == "wine_play":
        run = d.get("program") or st.get("wine_play")
        if not run:
            return False, "Install the game first, then pick its program."
        pfx, _ = wine_ready_disc(pkg, img)
        winerun.play(pfx, run, log=os.path.join(lib, "play", pkg, "wine.log"))
        if run != st.get("wine_play"):
            st["wine_play"] = run
            mountplay.save_settings(lib, pkg, st)
        return True, f"Starting {run.split(chr(92))[-1]}"
    return False, "unknown operation"


def wine_extra(pkg, st, key, on, job):
    """Switch cnc-ddraw or DXVK on or off for one game (wineextras); a download runs as the Wine job."""
    import mountplay, tools, wineextras, winerun
    if key not in wineextras.EXTRAS:
        return False, "unknown extra"
    spec = wineextras.EXTRAS[key]
    lib = library_root()
    pfx = os.path.join(lib, "play", pkg, "wine")
    if not os.path.exists(os.path.join(pfx, "system.reg")):
        return False, "Install the game with Wine first."
    if not on:
        wineextras.disable(key, pfx)
        st[f"wine_{key}"] = False
        mountplay.save_settings(lib, pkg, st)
        return True, f"{spec['name']} is off for this game; its own files are back."
    game_dir = None
    if key == "cncddraw":
        exe = winerun.unix_path(pfx, st.get("wine_play") or "") if st.get("wine_play") else None
        if not exe:
            return False, "Install the game and pick its program first: cnc-ddraw goes beside it."
        game_dir = os.path.dirname(exe)
    elif not wineextras.vulkan_ready():
        return False, ("DXVK needs Vulkan, which comes with your graphics driver: install mesa-vulkan-drivers "
                       "(Ubuntu/Debian) or mesa-vulkan-drivers / the NVIDIA driver (Fedora), then try again.")

    def go():
        try:
            job.state = {"stage": "working", "pkg": pkg, "started": time.time(),
                         "message": f"Getting {spec['name']} {spec['version']} ({spec['license']} licence, checked "
                                    "against its known checksum) and adding it to this game…"}
            wineextras.enable(key, pfx, game_dir, os.path.join(tools.TOOLS, "wine-extras"), tools._get)
            s2 = mountplay.settings(lib, pkg)
            s2[f"wine_{key}"] = True
            mountplay.save_settings(lib, pkg, s2)
            job.state = {"stage": "done", "pkg": pkg,
                         "message": f"{spec['name']} is on for this game. Press Play to try it; switch it off if "
                                    "the game looks worse."}
        except Exception as e:                    # noqa: BLE001  shown to the user
            job.state = {"stage": "error", "pkg": pkg, "message": f"{spec['name']}: {e}"}
    threading.Thread(target=go, daemon=True).start()
    return True, f"Adding {spec['name']}…"


def play_from_menu(pkg, disc):
    """'cd-archive-station --play <game> <disc>' from an app-menu entry: mount the disc and start the game."""
    try:
        info = play_info(pkg, str(disc))
        img = info["images"].get("patched") or info["images"].get("fixed") or info["images"].get("original")
        run = info["settings"].get("wine_play")
        if not img or not run:
            raise RuntimeError("This game is not installed yet: open CD Archive Station, Mount & Play.")
        import winerun
        pfx, _ = wine_ready_disc(pkg, img)
        winerun.play(pfx, run, log=os.path.join(library_root(), "play", pkg, "wine.log"))
        return 0
    except Exception as e:                            # noqa: BLE001  shown to the user
        hostos.error_box("CD Archive Station", f"Could not start {pkg}: {e}")
        return 1


class Slow:
    """The answer of a slow system query (PowerShell, WMI, anything that can wait on a busy CD drive), kept and
    refreshed in a background thread, so a page never waits long for it: get() gives the last answer (or the
    default) when a fresh one isn't ready within `wait` seconds. One query runs at a time; a failing one keeps
    the last answer."""

    def __init__(self, fn, max_age, default):
        self.fn, self.max_age, self.default = fn, max_age, default
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        self.value, self.at, self.known, self.worker, self.started = self.default, 0.0, False, None, 0.0

    def _run(self):
        try:
            v = self.fn()
            with self.lock:
                self.value, self.known = v, True
        except Exception:                                # noqa: BLE001  keep the last answer
            pass
        finally:
            with self.lock:
                self.at, self.worker = time.monotonic(), None

    def get(self, wait=None):
        """wait: how long to wait for a fresh answer; default 0.3 s, or 5 s while there is no answer at all yet
        (the first page after start, so it doesn't show a wrong 'not installed')."""
        with self.lock:
            now = time.monotonic()
            fresh = self.known and now - self.at < self.max_age
            if not fresh and self.worker is None:
                self.worker = threading.Thread(target=self._run, daemon=True)
                self.started = now
                self.worker.start()
            w = self.worker
            if wait is None:                             # the first answer: 5 s from when its query started
                wait = 0.3 if self.known else max(0.0, self.started + 5 - now)
        if not fresh and w is not None:
            w.join(wait)
        with self.lock:
            return self.value

    def refresh_now(self, wait=30):
        """After a change (mount, unmount, a tool installed): the new answer, waiting up to `wait` seconds."""
        with self.lock:
            self.at = 0.0
            self.known = False if self.worker is None else self.known
        return self.get(wait)


MOUNTED = Slow(lambda: __import__("mountplay").mounted(), max_age=15, default=[])
TOOLS_STATUS = Slow(lambda: __import__("tools").status(), max_age=60, default={})


def play_info(pkg, disc):
    import mountplay, tools
    MOUNTED.get(wait=0)                                  # both slow answers are asked for at the same time
    TOOLS_STATUS.get(wait=0)
    info = disc_info(pkg, disc)
    lib = library_root()
    imgs = {}
    for c, v in info["copies"].items():
        if c == "files":
            continue
        img = mountplay.image_for(v["dir"], info["base"])
        if img:
            imgs[c] = img
    info["images"] = imgs
    best = imgs.get("patched") or imgs.get("fixed") or imgs.get("original")
    info["installers"] = mountplay.installers(best) if best else []
    info["platform"] = _platform(best) if best else {}
    info["programs"] = mountplay.programs(lib, pkg)
    info["settings"] = mountplay.settings(lib, pkg)
    if hostos.LINUX:
        import winerun
        info["wine"] = wine_status()
        info["wine_job"] = dict(WINE.state) if WINE.state.get("pkg") in (None, pkg) else {}
        info["launcher"] = os.path.exists(winerun.launcher_path(pkg))
        info["wine_versions"] = list(winerun.VERSIONS)
        import wineextras
        info["wine_extras"] = sorted(wineextras.enabled(os.path.join(lib, "play", pkg, "wine")))
    info["tools"] = dict(TOOLS_STATUS.get())
    if hostos.LINUX:
        info["tools"]["cdemu"] = mountplay.cdemu_ready()
        info["tools"]["cdemu_installed"] = bool(shutil.which("cdemu"))
    info["mounted"] = list(MOUNTED.get())
    return info


def play_op(d):
    import mountplay, tools
    op = d.get("op")
    lib = library_root()
    if op == "wine_support" and hostos.LINUX:
        import winerun
        _WINE_ST["t"] = 0
        return (_bg_tool("Windows game support", lambda: winerun.add_support(os.path.join(lib, "logs", "wine-support.log"))),
                "Your system asks for your password, then installs Wine from its own software source.")
    if op == "cdemu_support" and hostos.LINUX:
        return (_bg_tool("CD music support (CDEmu)", lambda: mountplay.add_cdemu_support(os.path.join(lib, "logs", "wine-support.log"))),
                "Your system asks for your password, then installs CDEmu.")
    if op == "install_dosbox" and hostos.LINUX:
        return _bg_tool(f"DOSBox Staging {tools.DOSBOX_LINUX['version']}", tools.dosbox_download_linux), "started"
    if op == "install_redumper" and hostos.LINUX:
        return _bg_tool("redumper", tools.redumper), "started"
    if op == "install_tools":
        return _bg_tool("DOSBox Staging and 7-Zip", lambda: (tools.dosbox(), tools.sevenzip())), "started"
    if op in ("install_helpers", "install_wincdemu"):
        items = ["wincdemu"] if op == "install_wincdemu" else None
        return (_bg_tool("Game helpers", lambda: tools.install_helpers(items)),
                "Downloading, then Windows asks for permission once.")
    pkg, disc = str(d.get("package", "")), str(d.get("disc", "1"))
    if not pkg or any(ch in pkg for ch in "\\/:") or pkg.startswith(".") or not disc.isdigit():
        return False, "bad disc"
    info = play_info(pkg, disc)
    copy = d.get("copy") or ("patched" if "patched" in info["images"] else "fixed" if "fixed" in info["images"] else "original")
    img = info["images"].get(copy)
    if op == "test":
        dd = info["copies"].get(copy, {}).get("dir")
        return (True, mountplay.test_image(dd)) if dd else (False, "no such copy")
    if not img:
        return False, f"No {copy} image for this disc."
    iso = img[:-4] + ".iso" if img.endswith(".cue") else img
    if op == "mount":
        letter = mountplay.mount(img, music=bool(d.get("music")))
        MOUNTED.refresh_now()
        hostos.open_path(letter if hostos.LINUX else letter + "\\")
        return True, (f"Mounted at {letter}" if hostos.LINUX else f"Mounted as {letter}")
    if op == "unmount" and hostos.LINUX:
        mountplay.unmount_all([lib] + [copy_root(c) for c in ("original", "fixed", "patched")])
        MOUNTED.refresh_now()
        return True, "Unmounted"
    if op == "unmount":
        mountplay.unmount_all_wincdemu()
        for m in mountplay.mounted():
            try:
                mountplay.unmount_iso(m["image"])
            except Exception:
                pass
        MOUNTED.refresh_now()
        return True, "Unmounted"
    if op in ("dosbox_shell", "dosbox_install", "dosbox_play"):
        if not tools.status()["dosbox"]:
            return False, "DOSBox is not downloaded yet: press 'Get DOSBox' first."
        run = None
        if op == "dosbox_install":
            run = "D:\\" + (d.get("program") or (info["installers"] or [""])[0])
        elif op == "dosbox_play":
            run = d.get("program") or info["settings"].get("play")
            if not run:
                return False, "Pick the game's program first (after installing)."
            st = info["settings"]
            st["play"] = run
            mountplay.save_settings(lib, pkg, st)
        mountplay.launch_dosbox(lib, pkg, img, run if run and run != "D:\\" else None, title=pkg)
        return True, "DOSBox started"
    if hostos.LINUX and op in ("windows_setup", "wine_play", "wine_stop", "wine_version", "wine_menu", "wine_folder",
                                         "wine_extra"):
        return wine_op(op, pkg, disc, img, info, d)
    if op == "windows_setup":
        letter = mountplay.mount(iso)
        prog = d.get("program") or (info["installers"] or [""])[0]
        if prog:
            os.startfile(os.path.join(letter + "\\", prog))
        return True, f"Mounted as {letter}" + (f", started {prog}" if prog else "")
    return False, "unknown operation"


def logs_view(pkg=None, disc=None):
    lib = library_root()
    out = {}
    ld = os.path.join(lib, "logs")
    try:
        newest = sorted(f for f in os.listdir(ld) if f.startswith("cdas-"))[-1]
        out["app"] = open(os.path.join(ld, newest), encoding="utf-8", errors="replace").read()[-60000:]
        out["app_file"] = os.path.join(ld, newest)
    except (OSError, IndexError):
        out["app"] = ""
    try:
        out["session"] = open(os.path.join(lib, "SESSION_LOG.md"), encoding="utf-8", errors="replace").read()[-30000:]
    except OSError:
        out["session"] = ""
    if pkg and disc and disc.isdigit():
        dd = os.path.join(copy_root("original"), pkg, f"Disc_{int(disc):02d}")
        for name, key in (("READ_REPORT.md", "report"), ("read_log.jsonl", "readlog")):
            try:
                out[key] = open(os.path.join(dd, name), encoding="utf-8", errors="replace").read()[-80000:]
            except OSError:
                out[key] = ""
    return out


# ---------------------------------------------------------------- add a downloaded game (importer.py)
IMPORT_STATE = {"stage": None, "message": ""}


def pick_file():
    """The system's own Open dialog, in front of the app window. Returns a path or ''."""
    import imageconv
    exts = [e.lstrip(".") for e in imageconv.PICK_EXT]
    title = "Pick the downloaded game (disc image or the ZIP/7z/RAR it came in)"
    if hostos.LINUX:
        pats = [f"*.{e}" for e in exts] + [f"*.{e.upper()}" for e in exts]
        return hostos.pick_file_linux(title, pats, start=os.path.join(os.path.expanduser("~"), "Downloads"))
    flt = ";".join(f"*.{e}" for e in exts)
    ps = ("Add-Type -AssemblyName System.Windows.Forms; $f = New-Object System.Windows.Forms.Form -Property @{TopMost=$true}; "
          f"$d = New-Object System.Windows.Forms.OpenFileDialog; $d.Title = '{title}'; "
          f"$d.Filter = 'Disc images and archives|{flt}|All files (*.*)|*.*'; "
          "$d.InitialDirectory = [Environment]::GetFolderPath('UserProfile') + '\\Downloads'; "
          "if ($d.ShowDialog($f) -eq 'OK') { $d.FileName }")
    r = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", ps], capture_output=True, text=True,
                       timeout=900, creationflags=NO_WINDOW)
    return r.stdout.strip()


def import_op(d):
    import importer
    op = d.get("op")
    if op == "pick":
        p = pick_file()
        return (True, {"cancelled": True}) if not p else (True, {"path": p, **importer.scan(p)})
    if op == "scan":
        return True, importer.scan(str(d.get("path", "")))
    if op == "import":
        if IMPORT_STATE.get("stage") == "working":
            return False, "An import is already running."
        path = str(d.get("path", ""))
        title = re.sub(r"[\x00-\x1f]", "", str(d.get("title") or "")).strip()[:80]
        disc = int(d.get("disc") or 0) or None
        importer.scan(path)                                  # fail early, in the dialog
        IMPORT_STATE.update(stage="working", message="Starting…", got=0, total=0)

        def prog(a, b):
            IMPORT_STATE.update(got=a, total=b)

        def run():
            import cdarchive
            try:
                r = importer.do_import(path, copy_root("original"), title=title or None,
                                       package=importer.safe_package(title) if title else None, disc=disc,
                                       log=lambda m: IMPORT_STATE.update(message=m, got=0, total=0), progress=prog)
                row = importer.add_inventory_row(os.path.join(library_root(), "INVENTORY.csv"), cdarchive.FIELDS, r)
                st = row["verification_status"]
                cdarchive.applog(f"import {r['package']} disc {r['disc']}: {st}; {r['notes']}")
                IMPORT_STATE.update(stage="done", package=r["package"], status=st, got=0, total=0,
                                    message=f"{r['title']} disc {r['disc']} added as {r['format']}: " +
                                    {"VERIFIED": "bit-identical to the redump.org copy.",
                                     "ERRORS": "it has problems (see the notes in the Library).",
                                     "IMPORTED": importer.imported_text(r) or "every data sector checks out; redump.org doesn't list it, so it can't be proven."}[st])
            except Exception as e:                           # noqa: BLE001  shown to the user
                IMPORT_STATE.update(stage="error", message=str(e), got=0, total=0)
        threading.Thread(target=run, daemon=True).start()
        return True, "started"
    return False, "unknown"


# ---------------------------------------------------------------- Internet Archive disc search (iaget.py)
IA_STATE = {"stage": None, "message": "", "got": 0, "total": 0}
IA_STOP = threading.Event()
_DLQ = []
IA_GETALL_MAX = 8                                      # more files than this in one item: open it and pick
DL_LOCK = threading.Lock()
DL_WORKER = {"thread": None}


def dlq():
    """The download queue of Internet Archive Search (dlqueue.py), kept in download_queue.json next to the settings."""
    if not _DLQ:
        import dlqueue
        _DLQ.append(dlqueue.Queue(os.path.join(STATE, "download_queue.json")))
    return _DLQ[0]


def dl_busy():
    return DL_WORKER["thread"] is not None


def dl_kick():
    """Start the queue's worker unless it runs already. It takes one download at a time until none waits."""
    with DL_LOCK:
        if DL_WORKER["thread"] is not None:
            return
        t = threading.Thread(target=_dl_worker, daemon=True, name="download-queue")
        DL_WORKER["thread"] = t
        t.start()


def _dl_worker():
    while True:
        with DL_LOCK:                                    # checked under the lock: an add right now is never missed
            j = dlq().next() if not SHUTDOWN.is_set() else None
            if j is None:
                DL_WORKER["thread"] = None
                return
        _dl_run(j)


DL_AUTO_TRIES = 3          # archive.org not answering: the queue tries a download again by itself this many times
DL_AUTO_WAIT = 120         # seconds between those tries


def _dl_later(seconds, fn):
    t = threading.Timer(seconds, fn)
    t.daemon = True
    t.start()


def _dl_auto_retry(qid):
    """Put a download that failed because archive.org stopped answering back in the queue (unless the user removed
    it or started it again meanwhile)."""
    try:
        dlq().retry(qid)
    except (ValueError, KeyError):
        return
    dl_kick()


def _dl_run(j, check=None):
    """Run one queued download: the file list comes fresh from archive.org, then the same steps as before."""
    import iaget
    IA_STOP.clear()
    dlconns.BOARD.clear()
    dlconns.BOARD.note(f"Starting {j['title']}")
    IA_STATE.update(stage="working", message="Asking archive.org for the file list", got=0, total=j.get("size", 0),
                    title=j["title"], id=j["item"], qid=j["qid"], package="", library="", status="", unit="")
    try:
        it = iaget.item(j["item"])
        it.setdefault("albums", [])
        it.setdefault("collections", [])
        kind = j["kind"]
        f = next((x for x in it[kind + "s"] if x["name"] == j["name"]), None)
        if not f:
            raise RuntimeError("That file is not in the item any more.")
        if kind == "book":
            import books
            have = books.find(books_root(), it["id"], f["path"])
            if have:
                raise RuntimeError(f"{have['title']} is already in your Book Library.")
            r = ia_book(it, f, j["title"], check, into=j.get("folder") or "")
            lib, msg = "books", f"{r['title']} is in your Book Library. Open Book Library to read it."
        elif kind == "album":
            import audiolib
            have = audiolib.find(audio_root(), it["id"])
            if have:
                raise RuntimeError(f"{have['album']} is already in your Audio Library.")
            r = ia_album(it, f, j["title"], check)
            lib, msg = "audio", f"{r['title']} by {r['artist']} is in your Audio Library. Open Audio Library to play it."
        elif kind == "collection":
            import audiolib
            have = audiolib.find(audio_root(), it["id"])
            if have:
                raise RuntimeError(f"{have['title']} is already in your Audio Library.")
            r = ia_collection(it, f, j["title"], check)
            lib, msg = "audio", (f"{r['title']} is in your Audio Library as one folder ({r['songs']:,} songs). "
                                 "Open Audio Library to play it.")
        elif kind == "video":
            r = ia_video(it, f, j["title"], j["number"], check)
            lib, msg = "movies", f"{r['title']} disc {r['disc']} is in your Movie Library. Open Movie Library to play it."
        else:
            import importer
            r, st = ia_file(it["id"], f, j["title"], j["number"], check)
            lib = "discs"
            msg = (f"{r['title']} disc {r['disc']} is in your Disc Library as {r['format']}: " +
                   {"VERIFIED": "bit-identical to the redump.org copy.",
                    "ERRORS": "it has problems (see its notes in the Disc Library).",
                    "IMPORTED": importer.imported_text(r) or "every data sector checks out."}.get(st, st) + " Open Mount & Play to mount it and install.")
            IA_STATE["status"] = st
        IA_STATE.update(stage="done", package=r["package"], got=0, total=0, library=lib, message=msg)
        dlq().finish(j["qid"], "done", msg, package=r["package"], library=lib)
    except Exception as e:                               # noqa: BLE001  shown to the user, the queue goes on
        import http.client
        import urllib.error
        stopped = IA_STOP.is_set()
        msg = str(e) or e.__class__.__name__
        network = not stopped and (msg.startswith("archive.org did not answer") or (
            isinstance(e, (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException))
            and not isinstance(e, urllib.error.HTTPError)))
        tries = int(j.get("tries") or 0) + (1 if network else 0)
        if network:
            why = getattr(e, "reason", None) or e
            if tries <= DL_AUTO_TRIES:
                msg = (f"archive.org stopped answering ({why}). Trying again by itself in {DL_AUTO_WAIT // 60} minutes "
                       f"(try {tries} of {DL_AUTO_TRIES}); it carries on where it stopped.")
                _dl_later(DL_AUTO_WAIT, lambda qid=j["qid"]: _dl_auto_retry(qid))
            else:
                msg = (f"archive.org stopped answering ({why}), also after {DL_AUTO_TRIES} more tries. Press Try again "
                       "when it answers again: the download carries on where it stopped.")
        IA_STATE.update(stage="stopped" if stopped else "error", message=msg, got=0, total=0)
        dlq().finish(j["qid"], "stopped" if stopped else "error", msg, tries=tries if network else 0)
        cdarchive_log(f"archive.org download {j['item']}/{j['name']}: {'stopped' if stopped else 'failed'}: {msg}")


def cdarchive_log(m):
    try:
        import cdarchive
        cdarchive.applog(m)
    except Exception:                                    # noqa: BLE001  logging never stops a download
        pass


def ia_have():
    """What the libraries already hold from archive.org: {identifier: {"discs"|"books"|"movies": [file names]}}."""
    out = {}

    def add(i, lib, name):
        out.setdefault(i, {}).setdefault(lib, []).append(name)
    inv = os.path.join(library_root(), "INVENTORY.csv")
    try:
        import csv
        with open(inv, newline="", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                m = re.search(r"downloaded from https://archive\.org/details/([A-Za-z0-9._-]+) \(([^)]*)\)", row.get("notes") or "")
                if m:
                    add(m.group(1), "discs", m.group(2))
    except (OSError, ValueError):
        pass
    try:
        import books
        for b in books.library(books_root()):
            m = re.match(r"https://archive\.org/details/([A-Za-z0-9._-]+)", b.get("source") or "")
            if m:
                add(m.group(1), "books", b.get("package", ""))
    except Exception:                                    # noqa: BLE001  a damaged book folder hides nothing else
        pass
    try:
        import audiolib
        for art in audiolib.library(audio_root()):
            for a in art["albums"]:
                m = re.match(r"https://archive\.org/details/([A-Za-z0-9._-]+)", a.get("source") or "")
                if m:
                    add(m.group(1), "audio", a["package"])
        for c in audiolib.collections(audio_root()):
            m = re.match(r"https://archive\.org/details/([A-Za-z0-9._-]+)", c.get("source") or "")
            if m:
                add(m.group(1), "audio", c["package"])
    except Exception:                                    # noqa: BLE001  a damaged album folder hides nothing else
        pass
    import glob
    root = movies_root()
    try:
        for pkg in os.listdir(root):
            for dd in glob.glob(os.path.join(root, pkg, "Disc_*", "movie.json")):
                try:
                    with open(dd, encoding="utf-8") as f:
                        m = json.load(f)
                except (OSError, ValueError):
                    continue
                g = re.match(r"https://archive\.org/details/([A-Za-z0-9._-]+)", str(m.get("source") or ""))
                if g:
                    add(g.group(1), "movies", str(m.get("label") or ""))
    except OSError:
        pass
    return out


def ia_folder(identifier, disc_name):
    import importer
    return os.path.join(library_root(), "downloads", "archive.org", identifier,
                        importer.safe_package(os.path.splitext(os.path.basename(disc_name))[0]) or "disc")


def ia_file(identifier, disc, title, number, check=None):
    """Download one disc of an archive.org item, check it for viruses, and put it in the library like "Add a
    downloaded game". Returns the message for the page. A file that fails the virus check is deleted; one that
    could not be checked stays in downloads so a later press (after adding a key or a scanner) carries on."""
    import cdarchive
    import iaget
    import importer
    folder = ia_folder(identifier, disc["name"])
    if not inside_roots(folder):
        raise ValueError("that download would land outside your library")
    IA_STATE.update(message=f"Downloading {disc['name']} from archive.org", got=0, total=disc.get("size", 0))
    image = iaget.download(identifier, disc, folder, board=dlconns.BOARD, progress=lambda a, b: IA_STATE.update(got=a, total=b),
                           cancelled=IA_STOP.is_set, on_retry=_ia_retry_note)
    verdicts = _ia_check_all(folder, disc["files"], check)
    IA_STATE.update(message="Adding it to your library", got=0, total=0)
    r = importer.do_import(image, copy_root("original"), title=title, package=importer.safe_package(title), disc=number,
                           log=lambda m: IA_STATE.update(message=m, got=0, total=0),
                           progress=lambda a, b: IA_STATE.update(got=a, total=b))
    r["notes"] = (f"downloaded from https://archive.org/details/{identifier} ({disc['name']}); "
                  f"virus check: {verdicts[0] if verdicts else 'none'}; " + r["notes"])
    row = importer.add_inventory_row(os.path.join(library_root(), "INVENTORY.csv"), cdarchive.FIELDS, r)
    cdarchive.applog(f"archive.org {identifier}/{disc['name']} -> {r['package']} disc {r['disc']}: {row['verification_status']}")
    _ia_cleanup(folder)                             # the library now holds its own copy of the image
    return r, row["verification_status"]


def home_summary():
    """The Home page: how much is in each library and what was added last (newest first)."""
    import books
    import movies
    games = library()
    discs = [r for g in games for r in g["discs"]]
    proven = sum(1 for r in discs if r.get("verification_status") in ("VERIFIED", "FILES_VERIFIED"))
    recent = [{"title": r.get("title") or r.get("software_package"), "what": f"Disc {r.get('disc_number') or 1}",
               "when": str(r.get("imaging_date") or "")[:16], "view": "library"} for r in discs if r.get("imaging_date")]
    try:
        mv = movies.library(movies_root())
    except OSError:
        mv = []
    for m in mv:
        for x in m["discs"]:
            recent.append({"title": m["title"], "what": "Movie", "when": str(x["meta"].get("created") or "").replace("T", " ")[:16],
                           "view": "movies"})
    try:
        bk = books.library(books_root())
    except OSError:
        bk = []
    for b in bk:
        recent.append({"title": b["title"], "what": "Book", "when": str(b.get("added") or "").replace("T", " ")[:16], "view": "books"})
    recent.sort(key=lambda r: r["when"], reverse=True)
    return {"games": len(games), "discs": len(discs), "proven": proven, "disc_bytes": sum(g.get("size", 0) for g in games),
            "movies": len(mv), "movie_discs": sum(len(m["discs"]) for m in mv),
            "books": len(bk), "book_bytes": sum(b.get("size", 0) for b in bk),
            "recent": [r for r in recent if r["when"]][:8]}


def books_root():
    return os.path.join(library_root(), "books")


def audio_root():
    return os.path.join(library_root(), "audio")


def _ia_check_all(folder, files, check):
    """Virus check every file of a download: a threat deletes the download, an unchecked file keeps it."""
    import safety
    check = check or (lambda path: safety.check(path, get_secret("virustotal_key")))
    verdicts = []
    for f in files:
        IA_STATE.update(message=f"Checking {os.path.basename(f['name'])} for viruses", got=0, total=0)
        r = check(os.path.join(folder, *f["name"].split("/")))
        if not r["ok"]:
            if r["verdict"].startswith("could not be checked"):
                raise RuntimeError(f"{os.path.basename(f['name'])} {r['verdict']}. The download is kept in {folder}: add a "
                                   "VirusTotal key in Settings or install a virus scanner, then press Download again "
                                   "(nothing is downloaded twice).")
            hostos.rmtree(folder, ignore_errors=True)
            raise RuntimeError(f"Refused: {os.path.basename(f['name'])}: {r['verdict']}. The download was deleted.")
        verdicts.append(r["verdict"])
    return verdicts


def _ia_retry_note(name, attempt, wait):
    """archive.org didn't answer (WinError 10060 and the like): the page says so while the download waits to retry."""
    import iaget
    IA_STATE.update(message=f"archive.org did not answer for {os.path.basename(name)}. Trying again in {wait} seconds "
                            f"(try {attempt + 1} of {len(iaget.RETRY_WAITS) + 1}); nothing already downloaded is lost.")


def _ia_cleanup(folder):
    hostos.rmtree(folder, ignore_errors=True)
    try:
        os.rmdir(os.path.dirname(folder))
    except OSError:
        pass


def ia_book(it, book, title, check=None, into=""):
    """Download one book of an archive.org item (its PDF and EPUB), virus check it and file it in the Book Library
    (in its folder of books "into", when one was picked)."""
    import books
    import iaget
    folder = ia_folder(it["id"], book["path"])
    if not inside_roots(folder):
        raise ValueError("that download would land outside your library")
    IA_STATE.update(message=f"Downloading {book['name']} from archive.org", got=0, total=book["size"])
    iaget.download(it["id"], book, folder, board=dlconns.BOARD, progress=lambda a, b: IA_STATE.update(got=a, total=b),
                   cancelled=IA_STOP.is_set, on_retry=_ia_retry_note)
    verdicts = _ia_check_all(folder, book["files"], check)
    if it.get("cover"):
        try:
            iaget.download(it["id"], {"name": "__ia_thumb.jpg", "files": [{"name": "__ia_thumb.jpg", "size": 0, "sha1": ""}]},
                           folder)
        except Exception:                                # noqa: BLE001  a book without a cover is still a book
            pass
    r = books.add(books_root(), folder, book["files"],
                  {"title": title, "author": it.get("author", ""), "year": it.get("year", ""),
                   "subjects": it.get("subjects", []), "language": it.get("language", ""),
                   "source": it["url"], "item": it["id"], "book": book["path"], "license": it.get("license", ""),
                   "description": it.get("description", ""), "virus_check": verdicts[0] if verdicts else ""},
                  into=into)
    _ia_cleanup(folder)
    return r


def ia_album(it, album, title, check=None):
    """Download one album of an archive.org audio item (every song, in the best format there), virus check each song
    and file it in the Audio Library as <Artist>/<Album>."""
    import audiolib
    import iaget
    folder = ia_folder(it["id"], "album")
    if not inside_roots(folder):
        raise ValueError("that download would land outside your library")
    n = len(album["files"])
    IA_STATE.update(message=f"Downloading {n} song{'s' if n != 1 else ''} of {title} from archive.org", got=0,
                    total=album["size"])
    iaget.download(it["id"], album, folder, board=dlconns.BOARD, progress=lambda a, b: IA_STATE.update(got=a, total=b),
                   cancelled=IA_STOP.is_set, on_retry=_ia_retry_note)
    verdicts = _ia_check_all(folder, album["files"], check)
    if it.get("cover"):
        try:
            iaget.download(it["id"], {"name": "__ia_thumb.jpg", "files": [{"name": "__ia_thumb.jpg", "size": 0, "sha1": ""}]},
                           folder)
        except Exception:                                # noqa: BLE001  an album without a cover still plays
            pass
    r = audiolib.add(audio_root(), folder, album["files"],
                     {"artist": album.get("artist") or it.get("author", ""), "album": title, "year": album.get("year", ""),
                      "item": it["id"], "source": it["url"], "license": it.get("license", ""),
                      "description": it.get("description", ""),
                      "virus_check": "; ".join(sorted(set(verdicts)))[:300] if verdicts else ""})
    _ia_cleanup(folder)
    return r


RISKY_EXT = (".exe", ".com", ".bat", ".cmd", ".scr", ".pif", ".msi", ".dll", ".js", ".jse", ".vbs", ".vbe", ".wsf",
             ".ps1", ".jar", ".lnk", ".hta", ".zip", ".rar", ".7z", ".cab", ".iso", ".bin", ".img")


def _ia_check_collection(folder, files, check=None, scan=None):
    """Virus check a whole collection: each program or archive in it on its own (VirusTotal and the PC's scanner),
    then the PC's own scanner over every folder of it. A threat deletes the download."""
    import safety
    risky = [f for f in files if f["path"].lower().endswith(RISKY_EXT)]
    verdicts = _ia_check_all(folder, [dict(f, name=f["path"]) for f in risky], check) if risky else []
    av = "Windows Defender" if os.name == "nt" else "ClamAV"
    # The PC's scanner, one top folder at a time (one artist, say), so the page shows how far it is and a long
    # collection never waits on a single scan of many hours. Loose files at the top are scanned one by one.
    parts = sorted({f["path"].split("/")[0] for f in files}, key=str.lower)
    scan = scan or (lambda p: safety.defender_scan(p, timeout=4 * 3600))
    for i, part in enumerate(parts):
        IA_STATE.update(message=f"Checking for viruses: folder {i + 1} of {len(parts):,} ({part})", got=i, total=len(parts),
                        unit="folders")
        p = os.path.join(folder, part)
        if not os.path.exists(p):
            continue
        r = scan(p)
        if r.get("ran") and r.get("threat"):
            hostos.rmtree(folder, ignore_errors=True)
            raise RuntimeError(f"Refused: {av} found a threat" + (f" ({r['name']})" if r.get("name") else "") +
                               f" in {part} of the collection. The download was deleted.")
        if not r.get("ran"):
            why = r.get("error") or ("ClamAV is not installed (sudo dnf install clamav / sudo apt install clamav)"
                                     if os.name != "nt" else "Windows Defender did not run")
            raise RuntimeError(f"The collection could not be checked for viruses: {why}. The download is kept in {folder}: "
                               "fix that, then press Download again (nothing is downloaded twice).")
    IA_STATE.update(got=0, total=0, unit="")
    return sorted(set(verdicts)) + [f"{av}: clean (every folder, {len(files):,} files)"]


IA_PARALLEL = 4            # songs of a collection fetched at once (archive.org serves one file slowly)


def ia_collection(it, col, title, check=None, scan=None):
    """Download every file of an archive.org music collection (such as Artist/Album/... folders), in its own
    folders, virus check it and put it in the Audio Library as one folder named after it."""
    import audiolib
    import iaget
    folder = ia_folder(it["id"], "item")
    if not inside_roots(folder):
        raise ValueError("that download would land outside your library")
    mark = folder + ".verified.txt"                     # files already checked: a resumed download skips them
    try:
        with open(mark, encoding="utf-8") as f:
            verified = {ln.rstrip("\n") for ln in f if ln.strip()}
    except OSError:
        verified = set()
    n, gb = len(col["files"]), col["size"] / 2 ** 30
    done = [len(verified & {f["name"] for f in col["files"]})]

    def said():
        IA_STATE.update(message=f"Downloading {title}: {done[0]:,} of {n:,} files done ({gb:.1f} GB in all, "
                                f"{IA_PARALLEL} at a time)")

    def on_file(name):
        if name not in verified:
            verified.add(name)
            done[0] += 1
            with open(mark, "a", encoding="utf-8") as f:
                f.write(name + "\n")
        said()
    said()
    IA_STATE.update(got=0, total=col["size"])
    os.makedirs(folder, exist_ok=True)
    iaget.download(it["id"], col, folder, board=dlconns.BOARD, progress=lambda a, b: IA_STATE.update(got=a, total=b),
                   cancelled=IA_STOP.is_set, on_retry=_ia_retry_note,
                   limit=0, verified=verified, on_file=on_file, parallel=IA_PARALLEL)
    verdicts = _ia_check_collection(folder, col["files"], check, scan)
    r = audiolib.add_collection(audio_root(), folder, {
        "title": title, "artist": col.get("artist") or it.get("author", ""), "item": it["id"], "source": it["url"],
        "license": it.get("license", ""), "virus_check": "; ".join(verdicts)[:300]})
    try:
        os.remove(mark)
    except OSError:
        pass
    _ia_cleanup(folder)
    return dict(r, songs=col.get("songs", 0))


def ia_video(it, video, title, number, check=None):
    """Download one MP4 of an archive.org item, virus check it and file it in the Movie Library as a disc."""
    import iaget
    import movies
    package = movies.safe_package(title)
    dest = os.path.join(movies_root(), package, f"Disc_{number:02d}")
    if os.path.exists(dest):
        raise ValueError(f"{title} disc {number} is already in your Movie Library. Pick another disc number.")
    folder = ia_folder(it["id"], video["name"])
    if not inside_roots(folder) or not inside_roots(dest):
        raise ValueError("that download would land outside your library")
    IA_STATE.update(message=f"Downloading {video['name']} from archive.org", got=0, total=video["size"])
    path = iaget.download(it["id"], video, folder, board=dlconns.BOARD, progress=lambda a, b: IA_STATE.update(got=a, total=b),
                          cancelled=IA_STOP.is_set, on_retry=_ia_retry_note)
    verdicts = _ia_check_all(folder, video["files"], check)
    base = f"{package}_Disc_{number:02d}"
    name = base + ".mp4"
    os.makedirs(os.path.join(dest, "movie"))
    shutil.move(path, os.path.join(dest, "movie", name))
    size = os.path.getsize(os.path.join(dest, "movie", name))
    sha = hashlib.sha256()
    with open(os.path.join(dest, "movie", name), "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            sha.update(b)
    with open(os.path.join(dest, base + ".hashes.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write(f"{sha.hexdigest()}  movie/{name}\n")
    meta = {"title": title, "package": package, "disc": number, "kind": "download", "source": it["url"],
            "label": video["name"], "movies": [{"file": name, "source": video["name"], "seconds": 0, "bytes": size}],
            "original_kept": False, "unreadable_sectors": 0, "integrity_status": "DOWNLOADED", "codec": "h264",
            "virus_check": verdicts[0] if verdicts else "", "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "app_version": APP_VERSION}
    with open(os.path.join(dest, "movie.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=1)
    _ia_cleanup(folder)
    return meta


def ia_op(d):
    """The Internet Archive page. archive.org not answering comes back in plain words, not "<urlopen error ...>"."""
    import http.client
    import urllib.error
    try:
        return _ia_op(d)
    except urllib.error.HTTPError as e:
        return False, f"archive.org answered with an error ({e.code} {e.reason}). Try again in a minute."
    except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException) as e:
        why = getattr(e, "reason", None) or e
        return False, (f"archive.org did not answer ({why}). It may be busy, or this PC's internet dropped: "
                       "try again in a minute. Nothing already downloaded is lost.")


def _ia_op(d):
    import iaget
    op = d.get("op")
    if op == "choices":
        return True, iaget.choices()
    if op == "search":
        r = iaget.search(str(d.get("content", "")), str(d.get("os", "")), str(d.get("words") or "")[:120],
                         page=d.get("page") or 1, rows=d.get("rows") or iaget.ROWS, sort=str(d.get("sort") or "downloads"))
        have, queued = ia_have(), {k[0] for k in dlq().queued()}
        for x in r["results"]:
            x["have"] = sorted(have.get(x["id"], {}))
            x["queued"] = x["id"] in queued
        return True, r
    if op == "item":
        it = iaget.item(str(d.get("id", "")))
        it.setdefault("albums", [])
        it.setdefault("collections", [])
        import books
        have, queued = ia_have().get(it["id"], {}), dlq().queued()
        for kind, lib in (("disc", "discs"), ("video", "movies")):
            for x in it[kind + "s"]:
                x["waiting"] = os.path.isdir(ia_folder(it["id"], x["name"]))
                x["have"] = lib if x["name"] in have.get(lib, []) else ""
        for kind in ("disc", "book", "video", "album", "collection"):
            for x in it[kind + "s"]:
                x["queued"] = queued.get((it["id"], kind, x["name"]), "")
        import audiolib
        for x in it["collections"]:
            x["waiting"] = os.path.isdir(ia_folder(it["id"], "item"))
            have = audiolib.find(audio_root(), it["id"])
            x["have"] = have["package"] if have else ""
            x.pop("files", None)                         # thousands of names: the page needs only the counts
        for x in it["albums"]:
            x["waiting"] = os.path.isdir(ia_folder(it["id"], "album"))
            have = audiolib.find(audio_root(), it["id"])
            x["have"] = have["package"] if have else ""
        for x in it["books"]:
            x["waiting"] = os.path.isdir(ia_folder(it["id"], x["path"]))
            have = books.find(books_root(), it["id"], x["path"])
            x["have"] = have["package"] if have else ""
        return True, it
    if op == "url":
        u = str(d.get("url") or "")
        if not u.startswith("https://archive.org/details/"):
            return False, "Not an archive.org item link."
        import webbrowser
        webbrowser.open(u)
        return True, "Opened in the browser."
    if op == "cancel":
        if not IA_STATE.get("stage") == "working":
            return False, "No download is running."
        IA_STOP.set()
        return True, "Stopping…"
    if op == "queue":
        return True, {"jobs": dlq().list(), "counts": dlq().counts()}
    if op in ("qremove", "qmove", "qretry", "qclear"):
        q, qid = dlq(), str(d.get("qid") or "")
        try:
            if op == "qremove":
                q.remove(qid)
            elif op == "qmove":
                q.move(qid, -1 if int(d.get("by") or 0) < 0 else 1)
            elif op == "qretry":
                q.retry(qid, by_hand=True)                # the user's own try: three more tries by itself
                dl_kick()
            else:
                q.clear_finished()
        except ValueError as e:
            return False, str(e)
        return True, {"jobs": q.list(), "counts": q.counts()}
    if op == "getall":                                    # the Download button on a search result
        it = iaget.item(str(d.get("id", "")))
        it.setdefault("albums", [])
        it.setdefault("collections", [])
        if it["collections"]:                            # a whole music collection: one job, one folder
            return ia_op({"op": "download", "id": it["id"], "kind": "collection", "disc": it["collections"][0]["name"],
                          "title": it["collections"][0]["title"]})
        have, queued = ia_have().get(it["id"], {}), dlq().queued()
        import books
        picks = []
        import audiolib
        for kind, lib in (("disc", "discs"), ("book", "books"), ("video", "movies"), ("album", "audio")):
            for i, x in enumerate(it[kind + "s"]):
                if (it["id"], kind, x["name"]) in queued:
                    continue
                if kind == "album" and audiolib.find(audio_root(), it["id"]):
                    continue
                if kind == "book" and books.find(books_root(), it["id"], x["path"]):
                    continue
                if kind not in ("book", "album") and x["name"] in have.get(lib, []):
                    continue
                picks.append((kind, i, x))
        if not picks:
            done = it["discs"] or it["books"] or it["videos"] or it["albums"]
            return False, ("Everything in this item is already in your libraries or the download queue." if done else
                           "This item has no disc image, PDF or EPUB book, MP4 video or music to download.")
        if len(picks) > IA_GETALL_MAX:
            return False, f"This item has {len(picks)} files to download. Open it and pick the ones you want."
        many_books = len(it["books"]) > 1
        shelf = books.folder_name(str(d.get("folder") or ""))
        added = 0
        for kind, i, x in picks:
            title = it["title"][:80]
            if kind == "book" and many_books:
                title = x["name"].replace("_", " ")[:80]
            number = x.get("disc") or (i + 1) if kind not in ("book", "album") else 1
            try:
                dlq().add({"item": it["id"], "kind": kind, "name": x["name"], "title": title,
                           "number": max(1, min(99, int(number))), "size": x.get("size", 0),
                           "folder": shelf if kind == "book" else ""})
                added += 1
            except ValueError:
                pass
        dl_kick()
        return True, f"{it['title'][:60]}: {added} file{'s' if added != 1 else ''} added to the download queue."
    if op == "download":
        it = iaget.item(str(d.get("id", "")))               # the file list comes from archive.org, never the page
        it.setdefault("albums", [])
        it.setdefault("collections", [])
        kind = d.get("kind") if d.get("kind") in ("disc", "book", "video", "album", "collection") else "disc"
        disc = next((x for x in it[kind + "s"] if x["name"] == d.get("disc")), None)
        if not disc:
            return False, "That file is not in the item any more."
        title = re.sub(r"[\x00-\x1f]", "", str(d.get("title") or it["title"])).strip()[:80] or it["title"][:80]
        if kind == "book":
            import books
            have = books.find(books_root(), it["id"], disc["path"])
            if have:
                return False, f"{have['title']} is already in your Book Library."
        if kind in ("album", "collection"):
            import audiolib
            have = audiolib.find(audio_root(), it["id"])
            if have:
                return False, f"{have['album']} is already in your Audio Library."
        try:
            number = max(1, min(99, int(d.get("number") or disc.get("disc") or 1)))
        except (TypeError, ValueError):
            number = 1
        try:
            shelf = ""
            if kind == "book":
                import books
                shelf = books.folder_name(str(d.get("folder") or ""))
            dlq().add({"item": it["id"], "kind": kind, "name": disc["name"], "title": title, "number": number,
                       "size": disc.get("size", 0), "folder": shelf})
        except ValueError as e:
            return False, str(e)
        ahead = dlq().counts()
        dl_kick()
        n = ahead["waiting"] + ahead["running"] - 1
        return True, (f"{title} starts downloading now." if n == 0 else
                      f"{title} is in the download queue: {n} download{'s' if n > 1 else ''} ahead of it.")
    return False, "unknown"


BOOK_STATE = {"stage": None, "message": "", "package": "", "title": ""}


def book_pdf(pkg, epub, title):
    """Make a PDF from a book's EPUB with the PC's own browser, and add it to the book (runs in a thread)."""
    import books
    import epubpdf
    import tempfile
    work = tempfile.mkdtemp(prefix="cdas-epub-")
    try:
        browser = epubpdf.find_browser(find_edge() if not hostos.LINUX else None)
        if not browser:
            raise RuntimeError("No browser that can make a PDF was found. On Linux, install Chromium "
                               "(sudo dnf install chromium, or sudo apt install chromium-browser) and try again.")
        stem = os.path.splitext(os.path.basename(epub))[0]
        out = os.path.join(os.path.dirname(epub), stem + ".pdf")
        if os.path.exists(out):
            out = os.path.join(os.path.dirname(epub), stem + "_from_epub.pdf")
        BOOK_STATE["message"] = "Making the PDF (each chapter starts on a new page)…"
        epubpdf.convert(epub, out, browser, work, flags=NO_WINDOW if hostos.WINDOWS else 0)
        books.add_made(books_root(), pkg, out, "PDF", os.path.basename(epub))
        BOOK_STATE.update(stage="done", message=f"{title} now has a PDF ({fmt_mb(os.path.getsize(out))}). Press Read to open it.")
        cdarchive_log(f"book {pkg}: PDF made from {os.path.basename(epub)}")
    except Exception as e:                               # noqa: BLE001  shown to the user
        BOOK_STATE.update(stage="error", message=str(e))
    finally:
        hostos.rmtree(work, ignore_errors=True)


def fmt_mb(n):
    return f"{n / 1e6:.1f} MB" if n >= 1e6 else f"{max(1, n // 1000)} KB"


def audio_op(d):
    """The Audio Library page: list, open a song in the PC's own player, open the album's folder, delete an album."""
    import audiolib
    op, pkg = d.get("op"), str(d.get("package", ""))
    if op == "list":
        lib = audiolib.library(audio_root())
        cols = audiolib.collections(audio_root())
        return True, {"artists": lib, "collections": cols, "root": audio_root(), "albums": sum(len(a["albums"]) for a in lib),
                      "songs": sum(len(x["tracks"]) for a in lib for x in a["albums"]) + sum(c["songs"] for c in cols),
                      "size": sum(x["size"] for a in lib for x in a["albums"]) + sum(c["size"] for c in cols)}
    if op == "browse":                                   # one folder of a collection
        try:
            return True, audiolib.browse(audio_root(), pkg, str(d.get("path", "")))
        except ValueError as e:
            return False, str(e)
    if op == "open":
        p = audiolib.track_path(audio_root(), pkg, str(d.get("file", "")))
        if not p:
            return False, "That song is not in the Audio Library."
        hostos.open_path(p)
        return True, "Opened in your music player."
    if op == "folder":
        dd = audiolib.album_dir(audio_root(), pkg) or audiolib.collection_dir(audio_root(), pkg)
        if not dd:
            return False, "That album is not in the Audio Library."
        hostos.open_path(dd)
        return True, "Opened."
    if op == "delete":
        audiolib.delete(audio_root(), pkg)
        try:
            import artwork
            artwork.remove(library_root(), "audio", pkg)
        except Exception:                                # noqa: BLE001  no cover to remove
            pass
        return True, "Deleted."
    if op == "url":
        u = str(d.get("url") or "")
        if not u.startswith("https://archive.org/details/"):
            return False, "Not an archive.org item link."
        import webbrowser
        webbrowser.open(u)
        return True, "Opened in the browser."
    return False, "unknown"


def book_op(d):
    import books
    op = d.get("op")
    if op == "topdf":
        pkg = str(d.get("package", ""))
        if BOOK_STATE.get("stage") == "working":
            return False, "A PDF is being made already. Wait for it to finish."
        epub = books.book_file(books_root(), pkg, str(d.get("file", "")))
        if not epub or not epub.lower().endswith(".epub"):
            return False, "That EPUB is not in the Book Library."
        title = next((b["title"] for b in books.library(books_root()) if b["package"] == pkg), pkg)
        BOOK_STATE.update(stage="working", message="Starting…", package=pkg, title=title)
        threading.Thread(target=book_pdf, args=(pkg, epub, title), daemon=True).start()
        return True, "started"
    if op == "list":
        fl = books.folders(books_root())
        chosen = cfg().get("book_folder") or ""
        return True, {"books": books.library(books_root()), "root": books_root(), "folders": fl,
                      "folder": chosen if chosen in fl else ""}
    if op in ("newfolder", "setfolder", "rmfolder"):     # the folder drop-down: new downloads go to the chosen folder
        name = str(d.get("name") or "")
        try:
            if op == "newfolder":
                name = books.make_folder(books_root(), name)
            elif op == "rmfolder":
                books.remove_folder(books_root(), name)
            elif name and name not in books.folders(books_root()):
                return False, "That folder is not in the Book Library."
        except ValueError as e:
            return False, str(e)
        c = cfg()
        keep = "" if op == "rmfolder" and c.get("book_folder") == name else (c.get("book_folder") or "")
        c["book_folder"] = name if op != "rmfolder" else keep
        save_cfg(c)
        msg = {"newfolder": f"Folder {name.replace('_', ' ')} made. New books go into it.",
               "rmfolder": f"Folder {name.replace('_', ' ')} removed.",
               "setfolder": f"New books go into {name.replace('_', ' ')}." if name else "New books go into the Book Library itself."}[op]
        return True, {"message": msg, "folder": c["book_folder"], "folders": books.folders(books_root())}
    pkg = str(d.get("package", ""))
    if op == "move":
        try:
            new = books.move(books_root(), pkg, books.folder_name(str(d.get("folder") or "")))
        except (ValueError, OSError) as e:
            return False, str(e) if isinstance(e, ValueError) else f"Could not move the book: {e}"
        return True, {"message": "Moved.", "package": new}
    if op == "open":                                     # the PC's own reader (EPUB, or any of the book's files)
        p = books.book_file(books_root(), pkg, str(d.get("file", "")))
        if not p:
            return False, "not found"
        hostos.open_path(p)
        return True, "Opened."
    if op == "folder":
        dd = os.path.join(books_root(), pkg)
        if not books._valid(pkg) or not os.path.isdir(dd):
            return False, "not found"
        hostos.open_path(dd)
        return True, "Opened."
    if op == "url":
        u = str(d.get("url") or "")
        if not u.startswith("https://archive.org/details/"):
            return False, "Not an archive.org item link."
        import webbrowser
        webbrowser.open(u)
        return True, "Opened in the browser."
    if op == "delete":
        books.delete(books_root(), pkg)
        return True, "Deleted."
    return False, "unknown"


# ---------------------------------------------------------------- movies (movies.py)
MOVIE_STATE = {"stage": None, "message": "", "fraction": 0}
MOVIE_STOP = threading.Event()
MOVIE_SCANS = {}


def movies_root():
    return os.path.join(library_root(), "movies")


def pick_path(folder=False, image=False):
    """Windows' Open dialog for a video file (or a picture), or the folder picker. Returns a path or ''."""
    if hostos.LINUX:
        if image:
            return hostos.pick_file_linux("Pick the cover picture", ["*.jpg", "*.jpeg", "*.png", "*.webp"])
        if folder:
            return hostos.pick_file_linux("Pick the folder with the video", folder=True)
        return hostos.pick_file_linux("Pick the video file", ["*.mpg", "*.mpeg", "*.vob", "*.dat", "*.avi", "*.mp4",
                                                              "*.m4v", "*.mov", "*.mkv", "*.wmv", "*.webm", "*.ts"])
    if image:
        ps = ("Add-Type -AssemblyName System.Windows.Forms; $f = New-Object System.Windows.Forms.Form -Property @{TopMost=$true}; "
              "$d = New-Object System.Windows.Forms.OpenFileDialog; $d.Title = 'Pick the cover picture'; "
              "$d.Filter = 'Pictures|*.jpg;*.jpeg;*.png;*.webp|All files (*.*)|*.*'; "
              "$d.InitialDirectory = [Environment]::GetFolderPath('MyPictures'); "
              "if ($d.ShowDialog($f) -eq 'OK') { $d.FileName }")
    elif folder:
        ps = ("Add-Type -AssemblyName System.Windows.Forms; $f = New-Object System.Windows.Forms.Form -Property @{TopMost=$true}; "
              "$d = New-Object System.Windows.Forms.FolderBrowserDialog; $d.Description = 'Pick the folder with the video'; "
              "if ($d.ShowDialog($f) -eq 'OK') { $d.SelectedPath }")
    else:
        ps = ("Add-Type -AssemblyName System.Windows.Forms; $f = New-Object System.Windows.Forms.Form -Property @{TopMost=$true}; "
              "$d = New-Object System.Windows.Forms.OpenFileDialog; $d.Title = 'Pick the video file'; "
              "$d.Filter = 'Video files|*.mpg;*.mpeg;*.vob;*.dat;*.avi;*.mp4;*.m4v;*.mov;*.mkv;*.wmv;*.asf;*.flv;*.3gp;*.ts;*.m2ts;*.mts;*.dv;*.webm;*.mod;*.tod|All files (*.*)|*.*'; "
              "$d.InitialDirectory = [Environment]::GetFolderPath('MyVideos'); "
              "if ($d.ShowDialog($f) -eq 'OK') { $d.FileName }")
    r = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", ps], capture_output=True, text=True,
                       timeout=900, creationflags=NO_WINDOW)
    return r.stdout.strip()


def art_stamp(kind, pkg):
    """Change time of the cover (for the page to reload it), or None when there is none."""
    import artwork
    p = artwork.find(library_root(), kind, pkg)
    return int(os.path.getmtime(p)) if p else None


def _movie_video(pkg):
    """The first MP4 of a movie package and its length, for frame suggestions."""
    import movies
    for p in movies.library(movies_root()):
        if p["package"] != pkg:
            continue
        for x in p["discs"]:
            for m in x["meta"].get("movies", []):
                f = os.path.join(x["movie_dir"] or "", os.path.basename(str(m.get("file", ""))))
                if x["movie_dir"] and os.path.isfile(f):
                    return f, m.get("seconds") or movies.probe(f)
    raise RuntimeError("This movie has no MP4 yet.")


def _mb_releases(pkg):
    """MusicBrainz releases saved for any disc of a package (musicbrainz.json), best first."""
    if not pkg or any(ch in pkg for ch in "\\/:") or pkg.startswith("."):
        return []
    out = []
    for root in (roots()[0],):
        base = os.path.join(root, pkg)
        try:
            discs = sorted(os.listdir(base))
        except OSError:
            continue
        for dname in discs:
            try:
                js = json.load(open(os.path.join(base, dname, "musicbrainz.json"), encoding="utf-8"))
            except (OSError, ValueError):
                continue
            out += [r for r in js.get("releases", []) if r.get("mbid") not in {x.get("mbid") for x in out}]
    return out


def art_op(d):
    import artwork, tools
    op, kind, pkg = d.get("op"), str(d.get("kind", "")), str(d.get("package", ""))
    if kind not in artwork.KINDS:
        return False, "bad kind"
    lib = library_root()
    if op == "info":
        return True, {"art": artwork.info(lib, kind, pkg)}
    if op == "pick":
        path = pick_path(image=True)
        if not path:
            return True, {"cancelled": True}
        return True, {"art": artwork.save_file(lib, kind, pkg, path)}
    if op == "remove":
        return True, {"removed": artwork.remove(lib, kind, pkg)}
    if op == "link":                                     # a picture link the owner pasted
        return True, {"art": artwork.choose_link(lib, kind, pkg, str(d.get("url", ""))[:2000])}
    if op == "paste":                                    # a picture pasted from the clipboard
        return True, {"art": artwork.save_pasted(lib, kind, pkg, str(d.get("data", "")))}
    if op == "websearch":                                # opens the browser on a picture search
        import webbrowser
        webbrowser.open(artwork.web_search_url(str(d.get("title") or pkg.replace("_", " ")), kind))
        return True, {"opened": True}
    if op == "suggest":
        if kind == "games" or d.get("source") == "online":
            title = str(d.get("title") or pkg.replace("_", " "))
            items = artwork.suggest_caa(_mb_releases(pkg)) if kind == "games" else []
            return True, {"items": items + artwork.suggest_online(title, kind)}
        video, secs = _movie_video(pkg)
        return True, {"items": artwork.suggest_movie(tools.ffmpeg(), video, secs)}
    if op == "choose":
        if kind == "games" or str(d.get("id", "")).startswith("https://"):
            return True, {"art": artwork.choose_online(lib, kind, pkg, str(d.get("id", "")), str(d.get("page", ""))[:300])}
        video, _ = _movie_video(pkg)
        return True, {"art": artwork.choose_movie(lib, pkg, tools.ffmpeg(), video, float(d.get("id") or 0))}
    return False, "unknown operation"


def movie_busy():
    return MOVIE_STATE.get("stage") == "working"


def on_disc_drive(src):
    """Is this movie source on the disc drive the Disc Reader uses? Only then must a movie and a read wait for
    each other; a movie from a file, a folder or another drive runs alongside a read."""
    s = str(src or "")
    if not s:
        return False
    letter = str(cfg().get("drive", hostos.default_drive()) or "")
    if hostos.LINUX:
        root = hostos.disc_root(letter) if letter else ""
        return bool(letter and s.startswith(letter)) or bool(root and s.startswith(root))
    return bool(letter) and s[:2].upper() == letter[:2].upper()


def movie_on_drive():
    return movie_busy() and on_disc_drive(MOVIE_STATE.get("source"))


PATCH_BUSY = {}      # package -> what the patch lookup is doing now


def _patch_check():
    import safety
    key = get_secret("virustotal_key")
    return lambda path, label: safety.check(path, key)


def _game_title(pkg):
    return next((r.get("title") for r in inventory() if r.get("software_package") == pkg and r.get("title")),
                pkg.replace("_", " "))


def start_patch_lookup(pkg, title=None):
    """Look the game's patches up in the background (a network task: it doesn't hold the drive)."""
    import patches
    if pkg in PATCH_BUSY:
        return False
    PATCH_BUSY[pkg] = {"message": "Looking up patches…", "started": time.time()}

    def run():
        try:
            patches.lookup(library_root(), pkg, title or _game_title(pkg), check=_patch_check(),
                           say=lambda m: PATCH_BUSY.get(pkg, {}).update(message=m))
        except Exception as e:                       # noqa: BLE001  logged, the section shows the old list
            applog_ui(f"patch lookup {pkg}: {e}")
        finally:
            PATCH_BUSY.pop(pkg, None)
    threading.Thread(target=run, daemon=True).start()
    return True


def pick_patch_file():
    """The system's Open dialog for a downloaded patch (EXE/MSI or the archive it came in). Returns a path or ''."""
    exts = ["exe", "msi", "zip", "7z", "rar", "lzh", "cab"]
    title = "Pick the patch you downloaded"
    if hostos.LINUX:
        return hostos.pick_file_linux(title, [f"*.{e}" for e in exts] + [f"*.{e.upper()}" for e in exts],
                                      start=os.path.join(os.path.expanduser("~"), "Downloads"))
    ps = ("Add-Type -AssemblyName System.Windows.Forms; $f = New-Object System.Windows.Forms.Form -Property @{TopMost=$true}; "
          f"$d = New-Object System.Windows.Forms.OpenFileDialog; $d.Title = '{title}'; "
          f"$d.Filter = 'Patches|{';'.join('*.' + e for e in exts)}|All files (*.*)|*.*'; "
          "$d.InitialDirectory = [Environment]::GetFolderPath('UserProfile') + '\\Downloads'; "
          "if ($d.ShowDialog($f) -eq 'OK') { $d.FileName }")
    r = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", ps], capture_output=True, text=True,
                       timeout=900, creationflags=NO_WINDOW)
    return r.stdout.strip()


def applog_ui(msg):
    try:
        import cdarchive
        cdarchive.applog(msg, "WARN")
    except Exception:                                # noqa: BLE001
        pass


def patch_op(d):
    import patches
    pkg = str(d.get("package") or "")
    if not pkg or any(ch in pkg for ch in "\\/:") or pkg.startswith("."):
        return False, "Choose a game first."
    op, root = d.get("op"), library_root()
    if op == "list":
        st = patches.state(root, pkg)
        return True, {**st, "busy": PATCH_BUSY.get(pkg), "linux": hostos.LINUX,
                      "dir": os.path.join(patches.game_dir(root, pkg), "files")}
    if op == "lookup":
        return (True, "Looking up patches…") if start_patch_lookup(pkg) else (False, "Already looking.")
    if op == "add":
        path = str(d.get("path") or "") or pick_patch_file()
        if not path:
            return True, {"cancelled": True}
        patches.add_file(root, pkg, path, check=_patch_check())
        return True, "Patch added."
    if op == "fetch":
        if pkg in PATCH_BUSY:
            return False, "Already working on this game's patches."
        url = str(d.get("url") or "")
        PATCH_BUSY[pkg] = {"message": "Downloading and virus-checking the patch…", "started": time.time()}

        def run():
            try:
                patches.fetch(root, pkg, url, check=_patch_check())
            except Exception as e:                   # noqa: BLE001  saved on the link as its reason
                applog_ui(f"patch fetch {pkg}: {e}")
            finally:
                PATCH_BUSY.pop(pkg, None)
        threading.Thread(target=run, daemon=True).start()
        return True, "Downloading…"
    if op == "install":
        return True, patches.install(root, pkg, str(d.get("id") or ""))
    if op == "remove":
        patches.remove_file(root, pkg, str(d.get("id") or ""))
        return True, "Patch removed."
    if op == "open":
        os.makedirs(os.path.join(patches.game_dir(root, pkg), "files"), exist_ok=True)
        hostos.open_path(os.path.join(patches.game_dir(root, pkg), "files"))
        return True, "Opened."
    if op == "url":
        u = str(d.get("url") or "")
        if not u.startswith(("https://", "http://")):
            return False, "Not a web link."
        import webbrowser
        webbrowser.open(u)
        return True, "Opened in the browser."
    return False, "Unknown patch action."


def _next_disc(title):
    import movies
    title = title.strip()
    return movies.next_disc(movies_root(), movies.safe_package(title)) if title else 1


def movie_op(d):
    import movies
    op = d.get("op")
    if op == "css_settings":
        c = cfg()
        return True, {"enabled": bool(c.get("movie_css_enabled", False)),
                      "library_path": c.get("movie_css_library_path", ""),
                      "method": c.get("movie_css_method", os.environ.get("DVDCSS_METHOD", "key")),
                      "cache": c.get("movie_css_cache", os.environ.get("DVDCSS_CACHE", "")),
                      "verbose": int(c.get("movie_css_verbose", os.environ.get("DVDCSS_VERBOSE", 0)) or 0)}
    if op == "save_css_settings":
        enabled = bool(d.get("enabled", False))
        method = str(d.get("method") or "key")
        if method not in ("key", "disc", "title"):
            return False, "Choose the libdvdcss key, disc, or title method."
        c = cfg()
        c.update(movie_css_enabled=enabled,
                 movie_css_library_path=str(d.get("library_path") or "").strip(),
                 movie_css_method=method,
                 movie_css_cache=str(d.get("cache") or "").strip(),
                 movie_css_verbose=1 if d.get("verbose") else 0)
        save_cfg(c)
        return True, {"enabled": enabled, "library_path": c["movie_css_library_path"], "method": method}
    if op == "delete":
        if movie_busy():
            return False, "A movie is being made right now. Delete when it has finished."
        pkg = str(d.get("package", ""))
        try:
            disc = None if d.get("disc") in (None, "") else int(d.get("disc"))
            if not inside_roots(os.path.join(movies_root(), pkg)):
                raise ValueError("That movie is not in the Movie Library.")
            gone = movies.delete(movies_root(), pkg, disc)
        except (TypeError, ValueError) as e:
            return False, str(e) if isinstance(e, ValueError) and "Library" in str(e) else "That movie is not in the Movie Library."
        if gone:
            import artwork
            artwork.remove(library_root(), "movies", pkg)
        applog_ui(f"Movie Library: deleted {pkg}" + (f" disc {disc}" if disc else ""))
        return True, "Deleted."
    if op == "list":
        lib = movies.library(movies_root())
        return True, {"movies": [{"package": p["package"], "title": p["title"], "art": art_stamp("movies", p["package"]),
                                   "discs": [{"disc": x["disc"], "movies": x["meta"].get("movies", []),
                                              "kind": x["meta"].get("kind"), "created": x["meta"].get("created"),
                                              "unreadable": x["meta"].get("unreadable_sectors", 0),
                                              "codec": movies.CODECS.get(x["meta"].get("codec") or "h264", {}).get("label", ""),
                                              "original": bool(x["original_dir"]), "sizes": x["sizes"]}
                                             for x in p["discs"]]} for p in lib],
                      "unfinished": movies.unfinished(movies_root()),
                      "drives": DRIVE.state.get("drives", []), "root": movies_root()}
    if op in ("scan", "pick", "pick_folder"):
        src = str(d.get("source", ""))
        if op != "scan":
            src = pick_path(folder=op == "pick_folder")
            if not src:
                return True, {"cancelled": True}
        elif re.fullmatch(r"[A-Za-z]:", src):
            src += "\\"
        elif hostos.LINUX and src.startswith("/dev/"):        # the DVD drive: scan where it is mounted
            src = hostos.disc_root(src) or src
        r = movies.scan(src)
        MOVIE_SCANS.clear()
        MOVIE_SCANS[r["source"]] = r
        label = "" if re.fullmatch(r"[A-Za-z]:\\?", r.get("label") or "") else (r.get("label") or "").replace("_", " ")
        return True, {k: v for k, v in r.items()} | {"items": [{k: i[k] for k in ("id", "name", "size")} for i in r["items"]],
                                                     "next_disc": _next_disc(label)}
    if op == "next_disc":                      # the Disc box follows the title: 1 for a new movie, else the next free number
        return True, {"disc": _next_disc(str(d.get("title", ""))[:80])}
    if op == "start":
        if movie_busy():
            return False, "A movie backup is already running."
        r = MOVIE_SCANS.get(str(d.get("source", "")))
        if not r:
            return False, "Scan the disc or file again first."
        if JOB.running() and on_disc_drive(r["source"]):
            return False, "The disc drive is busy on the Disc Reader page. Start the movie when it has finished, or make it from a file."
        ids = [str(x) for x in d.get("items") or []]
        title = re.sub(r"[\x00-\x1f]", "", str(d.get("title") or "")).strip()[:80]
        if not title:
            return False, "Give the movie a title, for example \"Christmas 1994\"."
        disc = int(d.get("disc") or 0) or None
        # Original disc files are mandatory archive data; never trust a client toggle to delete them.
        keep = True
        quality = d.get("quality") if d.get("quality") in ("best", "high", "good", "small") else "best"
        encoder = d.get("encoder") if d.get("encoder") in ("auto", "gpu", "cpu") else "auto"
        codec = d.get("codec") if d.get("codec") in movies.CODECS else "av1"
        try:
            split_mb = int(d.get("split_mb") or 0)
        except (TypeError, ValueError):
            split_mb = 0
        if split_mb not in (0, 680, 1024, 2048, 4300):
            return False, "Choose one of the supported split sizes."
        c = cfg()
        css_enabled = bool(d.get("css_enabled", c.get("movie_css_enabled", False)))
        css_library_path = str(d.get("css_library_path", c.get("movie_css_library_path", "")) or "").strip()
        css_method = str(d.get("css_method", c.get("movie_css_method", os.environ.get("DVDCSS_METHOD", "key"))) or "key")
        if css_method not in ("key", "disc", "title"):
            return False, "Choose the libdvdcss key, disc, or title method."
        css_cache = str(d.get("css_cache", c.get("movie_css_cache", "")) or "").strip() or None
        css_verbose = 1 if d.get("css_verbose", c.get("movie_css_verbose", os.environ.get("DVDCSS_VERBOSE", 0))) else 0
        c.update(movie_css_enabled=css_enabled, movie_css_library_path=css_library_path,
                 movie_css_method=css_method, movie_css_cache=css_cache or "",
                 movie_css_verbose=css_verbose)
        save_cfg(c)
        MOVIE_STATE.update(stage="working", message="Starting…", fraction=0, title=title, source=r["source"])
        MOVIE_STOP.clear()

        def run():
            try:
                os.makedirs(movies_root(), exist_ok=True)
                meta = movies.backup(r, ids, movies_root(), title, disc, keep, quality,
                                     log=lambda m: None,
                                     status=lambda m, f: MOVIE_STATE.update(message=m, fraction=f),
                                     app_version=APP_VERSION, encoder=encoder, split_mb=split_mb, codec=codec,
                                     stop=MOVIE_STOP.is_set, css_enabled=css_enabled,
                                     css_library_path=css_library_path or None, css_method=css_method,
                                     css_cache=css_cache, css_verbose=css_verbose)
                n = len(meta["movies"])
                MOVIE_STATE.update(stage="done", fraction=1, package=meta["package"],
                                   message=f"{meta['title']} disc {meta['disc']} saved: {n} movie{'s' if n != 1 else ''}"
                                   + (f". {meta['unreadable_sectors']} unreadable spot(s) on the disc were filled with blanks"
                                      if meta["unreadable_sectors"] else "") + ".")
            except movies.Stopped as e:
                MOVIE_STATE.update(stage="stopped", message=str(e))
            except Exception as e:                       # noqa: BLE001  shown to the user
                MOVIE_STATE.update(stage="error", message=str(e))
        threading.Thread(target=run, daemon=True).start()
        return True, "started"
    if op == "stop":
        if MOVIE_STATE.get("stage") != "working":
            return False, "No movie is being backed up."
        if not str(MOVIE_STATE.get("message", "")).startswith(("Starting", "Checking", "Copying")):
            return False, "The disc is already copied; the movie is being made from the saved copy and finishes by itself."
        MOVIE_STOP.set()
        MOVIE_STATE.update(message="Stopping…")
        return True, "stopping"
    if op == "retry":
        if movie_busy():
            return False, "A movie backup is already running."
        pkg = str(d.get("package", ""))
        try:
            disc = int(d.get("disc") or 0)
        except (TypeError, ValueError):
            disc = 0
        dd = os.path.join(movies_root(), pkg, f"Disc_{disc:02d}")
        if not pkg or not disc or not inside_roots(dd) or not os.path.isdir(dd):
            return False, "not found"
        quality = d.get("quality") if d.get("quality") in ("best", "high", "good", "small") else None
        encoder = d.get("encoder") if d.get("encoder") in ("auto", "gpu", "cpu") else None
        codec = d.get("codec") if d.get("codec") in movies.CODECS else None
        title = next((u["title"] for u in movies.unfinished(movies_root()) if u["package"] == pkg and u["disc"] == disc), pkg)
        c = cfg()
        css_enabled = bool(c.get("movie_css_enabled", False))
        css_library_path = c.get("movie_css_library_path") or None
        css_method = c.get("movie_css_method", os.environ.get("DVDCSS_METHOD", "key"))
        css_cache = c.get("movie_css_cache") or os.environ.get("DVDCSS_CACHE") or None
        css_verbose = c.get("movie_css_verbose", os.environ.get("DVDCSS_VERBOSE", 0))
        MOVIE_STATE.update(stage="working", message="Starting…", fraction=0, title=title, source="")

        def again():
            try:
                meta = movies.retry(movies_root(), pkg, disc, quality=quality, encoder=encoder, codec=codec,
                                    log=lambda m: None, status=lambda m, f: MOVIE_STATE.update(message=m, fraction=f),
                                    app_version=APP_VERSION, css_enabled=css_enabled,
                                    css_library_path=css_library_path, css_method=css_method,
                                    css_cache=css_cache, css_verbose=css_verbose)
                n = len(meta["movies"])
                origin_note = "saved" if meta.get("css_decryption_used") else "saved from its original"
                MOVIE_STATE.update(stage="done", fraction=1, package=meta["package"],
                                   message=f"{meta['title']} disc {meta['disc']} {origin_note}: "
                                           f"{n} movie{'s' if n != 1 else ''}.")
            except Exception as e:                       # noqa: BLE001  shown to the user
                MOVIE_STATE.update(stage="error", message=str(e))
        threading.Thread(target=again, daemon=True).start()
        return True, "started"
    if op in ("open", "play"):
        pkg = str(d.get("package", ""))
        dd = os.path.join(movies_root(), pkg, f"Disc_{int(d.get('disc') or 0):02d}")
        if not pkg or not inside_roots(dd) or not os.path.isdir(dd):
            return False, "not found"
        if op == "play":
            f = os.path.join(dd, "movie", os.path.basename(str(d.get("file", ""))))
            if not os.path.isfile(f):
                return False, "not found"
            hostos.open_path(f)
        else:
            hostos.open_path(dd)
        return True, "ok"
    return False, "unknown"


# ---------------------------------------------------------------- library sharing (share.py)
# Every read disc is offered to an authorized friend (owner, 12-25: "see each other's libraries"); its status goes
# with it, so the friend sees Verified, Added (not in redump.org) or Saved with errors, and can tick Verified only.
SHAREABLE = ("VERIFIED", "REPAIRED", "PROTECTED", "FILES_VERIFIED", "IMPORTED", "COMPLETED_WITH_ERRORS", "ERRORS")


def _files_complete(txt):
    """The files copy counts only when every file came out ("12 of 12 files complete")."""
    m = re.match(r"(\d+) of (\d+) files complete", str(txt or ""))
    return bool(m) and m.group(1) == m.group(2) and int(m.group(2)) > 0


def share_catalogue(hidden=None):
    """Finished work is offered to guests: a game must be closed ("Close game") and each disc shown must be read
    (any status in SHAREABLE, shown to the friend); movies only once every MP4 in movie.json exists.
    A disc whose music was saved as FLAC also offers that ("music"); every book in the Book Library is offered ("book");
    every album and collection in the Audio Library is offered whole ("audio").
    hidden (a list) collects what was left out and why, for the owner's Share My Library page."""
    import artwork
    out = []
    for p in library():
        title = p["title"] if p["title"] and p["title"] != p["package"] else p["package"].replace("_", " ")
        if p.get("state") != "COMPLETE":
            if hidden is not None:
                hidden.append({"title": title, "why": "not closed yet: press Close game when every disc is read"})
            continue
        nums = {int(r["disc_number"]) for r in p["discs"] if str(r.get("disc_number", "")).isdigit()}
        for c in COPIES:
            try:
                nums |= {int(n[5:]) for n in os.listdir(os.path.join(copy_root(c), p["package"]))
                         if re.fullmatch(r"Disc_\d+", n)}
            except OSError:
                pass
        discs, skipped = [], []
        for n in sorted(nums):
            info = disc_info(p["package"], n)
            row = next((r for r in p["discs"] if str(r.get("disc_number")) == str(n)), {})
            status = row.get("verification_status") or info.get("status")
            if status not in SHAREABLE:
                skipped.append(f"disc {n} is {str(status or 'not read').replace('_', ' ').lower()}")
                continue
            copies, sizes = {}, {}
            for c, v in info["copies"].items():
                if c == "files" and not _files_complete(row.get("files_copy")):
                    continue
                if v.get("size", 0) <= 0:
                    continue
                copies[c], sizes[c] = v["dir"], v["size"]
            md = os.path.join(library_root(), "music", p["package"], f"Disc_{n:02d}")
            if copies and os.path.isfile(os.path.join(md, "music.json")):    # the disc's music saved as FLAC
                msize = _folder_size(md)
                if msize > 0:
                    copies["music"], sizes["music"] = md, msize
            if copies:
                discs.append({"disc": n, "status": status, "verdict": info.get("verdict"),
                              "redump": row.get("redump"), "copies": copies, "sizes": sizes})
        if discs and not skipped:
            out.append({"package": p["package"], "title": title, "discs": discs,
                        "art": artwork.find(library_root(), "games", p["package"])})
        elif hidden is not None:
            hidden.append({"title": title, "why": "; ".join(skipped) or "no finished copy"})
    import movies
    for p in movies.library(movies_root()):
        discs = []
        for x in p["discs"]:
            meta = x.get("meta") or {}
            movie_files = meta.get("movies") or []
            if not movie_files or not x.get("movie_dir"):
                continue
            complete = all(
                isinstance(item.get("file"), str)
                and os.path.isfile(os.path.join(x["movie_dir"], os.path.basename(item["file"])))
                and os.path.getsize(os.path.join(x["movie_dir"], os.path.basename(item["file"]))) > 0
                for item in movie_files
            )
            if not complete:
                continue
            movie_size = x["sizes"].get("movie", 0)
            if movie_size <= 0:
                continue
            discs.append({"disc": x["disc"], "status": "COMPLETED", "verdict": "Movie MP4 ready",
                          "redump": None, "copies": {"movie": x["movie_dir"]},
                          "sizes": {"movie": movie_size}})
        if discs:
            out.append({"package": "movies/" + p["package"], "title": p["title"],
                        "kind": "movie", "discs": discs, "art": artwork.find(library_root(), "movies", p["package"])})
    import books
    for b in books.library(books_root()):
        d = os.path.join(books_root(), b["package"])
        if not b["files"] or b["size"] <= 0:
            if hidden is not None:
                hidden.append({"title": b["title"], "why": "the book has no files"})
            continue
        fmts = sorted({f["format"] for f in b["files"] if f.get("format")})
        out.append({"package": "books/" + b["package"], "title": b["title"], "kind": "book",
                    "discs": [{"disc": 1, "status": "COMPLETED", "verdict": " + ".join(fmts) or "Book",
                               "redump": None, "copies": {"book": d}, "sizes": {"book": _folder_size(d)}}],
                    "art": os.path.join(d, "cover.jpg") if b.get("cover") else None})
    import audiolib
    aroot = audio_root()
    for a in audiolib.library(aroot):
        for al in a["albums"]:
            d = audiolib.album_dir(aroot, al["package"])
            if not d or not al["tracks"]:
                continue
            n = len(al["tracks"])
            out.append({"package": "audio/" + al["package"], "title": f"{a['artist']} – {al['title']}", "kind": "album",
                        "discs": [{"disc": 1, "status": "COMPLETED", "verdict": f"{n} song{'s' if n != 1 else ''}",
                                   "redump": None, "copies": {"audio": d}, "sizes": {"audio": al["size"]}}],
                        "art": os.path.join(d, "cover.jpg") if al.get("cover") else None})
    for c in audiolib.collections(aroot):
        d = audiolib.collection_dir(aroot, c["package"])
        if not d or c["size"] <= 0:
            if hidden is not None and d:
                hidden.append({"title": c["title"], "why": "the collection has no songs yet"})
            continue
        n = c["songs"] or c["files"]
        out.append({"package": "audio/" + c["package"], "title": c["title"], "kind": "collection",
                    "discs": [{"disc": 1, "status": "COMPLETED", "verdict": f"{n} song{'s' if n != 1 else ''}",
                               "redump": None, "copies": {"audio": d}, "sizes": {"audio": c["size"]}}],
                    "art": None})
    return out


def _folder_size(d):
    n = 0
    for dp, _, fs in os.walk(d):
        for f in fs:
            try:
                n += os.path.getsize(os.path.join(dp, f))
            except OSError:
                pass
    return n


def _share():
    global SHARE
    if SHARE is None:
        import share
        import tools
        SHARE = share.Share(os.path.join(STATE, "share_state.json"), share_catalogue,
                            os.path.join(library_root(), "logs"), tools.cloudflared)
        c = cfg()
        SHARE.slots = max(1, min(10, int(c.get("upload_slots") or share.UPLOAD_SLOTS)))
        SHARE.station = {"name": station_name(c), "version": APP_VERSION}
        SHARE.beacon_server = board_server(c)
    return SHARE


def resume_sharing():
    """At app start: share again when sharing was on when the app last closed. Its settings (upload slots,
    direct transfers, the link notice board, the station name) and its invites are already kept."""
    if not cfg().get("sharing_on"):
        return False
    S = _share()
    S.start()
    _direct_start(S)
    S.log("you", "sharing was on when the app closed; started it again")
    return True


def board_server(c):
    """The notice board for 'my link is now ...' (beacon.py): ntfy.sh unless the owner set their own or
    turned it off on the Friends' Libraries page."""
    import beacon
    if not c.get("link_board_on", True):
        return None
    return beacon.clean_server(c.get("link_board") or beacon.DEFAULT_SERVER)


def _direct_start(S):
    """Direct transfers (on unless turned off in Settings): friends' downloads come straight from this PC when
    they can reach it (home network, IPv6, a port the router opens), else through the Cloudflare link.
    Runs in the background: the first start makes the station's certificate and asks the router for a port,
    which can take a few seconds, and the Start button must answer at once."""
    c = cfg()
    if S.direct or not c.get("direct_transfers", True) or getattr(S, "direct_starting", False):
        return
    S.direct_starting = True

    def run():
        import direct
        try:
            d = direct.DirectServer(S, STATE, port=int(c.get("direct_port") or direct.DEFAULT_PORT),
                                    port_mapping=c.get("port_mapping", True), log=S.log).start()
            if not S.active or not cfg().get("direct_transfers", True):     # stopped or switched off meanwhile
                d.stop()
                return
            S.direct = d
            S.log("you", f"direct transfers on, port {d.port}")
        except (OSError, ValueError) as e:
            S.direct = None
            S.log("you", f"direct transfers could not start ({e}); friends download through the Cloudflare link")
        finally:
            S.direct_starting = False
    threading.Thread(target=run, daemon=True, name="direct-start").start()


DRIVE_CARDS = {}
OFFSETS = {"table": None, "loading": False}


def _offsets():
    """AccurateRip's offset table (downloaded in the background, kept a month)."""
    if OFFSETS["table"] is None and not OFFSETS["loading"]:
        OFFSETS["loading"] = True

        def load():
            import drivecard
            import tools
            try:
                OFFSETS["table"] = drivecard.load_offsets(STATE, lambda url: tools._get(url, 60))
            finally:
                OFFSETS["loading"] = False
        threading.Thread(target=load, daemon=True).start()
    return OFFSETS["table"] or {}


def _drive_error_text(letter, err):
    """Plain words for why the drive could not be asked, instead of an operating system error code."""
    e = err.lower()
    if "no such file" in e or "cannot find" in e or "errno 2" in e:
        return f"There is no drive at {letter} right now. Plug it in, or pick another drive above."
    if "permission" in e or "access is denied" in e or "errno 13" in e:
        return ("This account may not talk to the drive directly. On Linux, add yourself to the drive's group "
                "(cdrom or optical) and sign in again.")
    return f"The drive didn't answer when asked who it is. Try again with a disc in it. ({err[:120]})"


def drive_card(letter):
    """The drive report card (Settings). The drive is asked only while no disc job holds it; the answer is kept."""
    import drivecard
    info = DRIVE_CARDS.get(letter)
    if not info and not (JOB.running() or movie_busy()):
        res = {}

        def ask():
            try:
                import scsi
                with scsi.Drive(letter) as d:
                    res["inq"] = d.inquiry()
                    res["caps"] = d.caps()
                    try:
                        rr = d.read_retries()
                        if rr:
                            res["caps"]["retries"] = {"current": rr[0], "default": rr[1], "changeable": rr[2]}
                    except Exception:              # noqa: BLE001  optional line on the card
                        pass
                    try:
                        res["bus"] = d.bus()
                    except Exception:              # noqa: BLE001  optional line on the card
                        pass
                    try:
                        import subq
                        res["caps"]["subq"] = subq.parse_q(d.read_q(0, 1)[0]) is not None
                    except Exception:              # noqa: BLE001  no disc, or no subchannel reads
                        pass
            except Exception as e:                 # noqa: BLE001  shown on the card
                res["error"] = str(e)
        t = threading.Thread(target=ask, daemon=True)
        t.start()
        t.join(8)
        if "inq" in res:
            info = DRIVE_CARDS[letter] = res
        elif res.get("error"):
            return {"ok": False, "message": _drive_error_text(letter, res["error"])}
    if not info:
        return {"ok": False, "message": "The drive is busy reading; the report card shows once it is free."}
    if is_virtual_inquiry(info["inq"]):
        return {"ok": False, "message": "This is a virtual drive (Windows' own image mounter), not a disc reader. Pick your real drive above."}
    try:
        import drivehist
        hist = drivehist.card_lines(drivehist.scan(copy_root("original"), info["inq"]))
    except Exception as e:                         # noqa: BLE001  the history is one optional line of the card
        hist = [("info", f"Read speed history could not be read: {e}")]
    c = drivecard.card(info["inq"], info["caps"], _offsets(), bus=info.get("bus"),
                       usb_suspend=hostos.usb_suspend() if info.get("bus") == "usb" else None, history=hist)
    c["ok"], c["loading_offsets"] = True, OFFSETS["loading"]
    return c


def station_name(c=None):
    import socket
    return ((c or cfg()).get("station_name") or "").strip()[:60] or socket.gethostname()


SHARE = None


def _remember_sharing(on):
    """Start and Stop sharing are kept in the settings, so the app comes back sharing (or not) after a restart,
    an in-app update or a sign-out. Only the owner's Start and Stop change it: a tunnel that drops stays wanted."""
    c = cfg()
    if bool(c.get("sharing_on")) != on:
        c["sharing_on"] = on
        save_cfg(c)


def share_op(d):
    S = _share()
    op = d.get("op")
    if op == "start":
        S.start()
        _direct_start(S)
        _remember_sharing(True)
        return True, "starting"
    if op == "stop":
        S.stop()
        if S.direct:
            S.direct.stop()
            S.direct = None
        _remember_sharing(False)
        return True, "stopped"
    if op == "invite":
        scope = d.get("scope")
        if isinstance(scope, list):
            scope = [str(x) for x in scope if isinstance(x, str)][:500]
            if not scope:
                return False, "Pick at least one game, or share the whole library."
        else:
            scope = "all"
        return True, S.create_invite(d.get("name", ""), d.get("days", 7), scope)
    if op == "editinvite":
        return S.edit_invite(str(d.get("id", "")), name=d.get("name"), scope=d.get("scope"),
                             days=d.get("days"), auto=d.get("auto"))
    if op == "newcode":
        r = S.new_code(str(d.get("id", "")))
        return (r is not None), (r or "This invite was revoked or removed.")
    if op == "revoke":
        return S.revoke(str(d.get("id", ""))), "revoked"
    if op == "clear":
        n = S.clear(str(d.get("what", "")))
        return (n is not None), (f"Cleared {n}." if n is not None else "unknown list")
    if op in ("approve", "deny"):
        return S.decide(str(d.get("id", "")), op == "approve"), op
    return False, "unknown operation"


# ---------------------------------------------------------------- friends' libraries (network.py)
NETWORK = None


def _secret_set(name, value):
    c = cfg()
    set_secret(c, name, value)
    save_cfg(c)


def network_file(t, folder):
    """File a finished download: a disc image becomes the library's own image (importer), other copies go
    into their copy folder. Returns {"status", "dest", "message"}."""
    import cdarchive
    import imageconv
    import importer
    import network
    pkg, disc = t["package"], int(t["disc"])
    if not network.valid_package(pkg) or t["copy"] not in network.COPY_NAMES:   # a friend's name never becomes a path
        raise ValueError("that download has a name this library can't use; not filed")
    src = f"{t['friend_name']}'s library"
    if t["copy"] == "book" or pkg.startswith("books/"):
        return _file_book(t, folder, src)
    if t["copy"] == "audio" or pkg.startswith("audio/"):
        return _file_audio(t, folder, src)
    if t.get("kind") == "movie" or pkg.startswith("movies/"):
        dest = os.path.join(library_root(), "downloads", importer.safe_package(t["title"]), f"Disc_{disc:02d}")
    elif t["copy"] == "music":
        dest = os.path.join(library_root(), "music", pkg, f"Disc_{disc:02d}")
    elif t["copy"] == "original":
        image = imageconv.pick_image(folder)
        if not image:
            raise ValueError("the download holds no disc image")
        r = importer.do_import(image, copy_root("original"), title=t["title"], package=pkg, disc=disc,
                               log=lambda m: None)
        r["notes"] = f"downloaded from {src}; " + r["notes"]
        row = importer.add_inventory_row(os.path.join(library_root(), "INVENTORY.csv"), cdarchive.FIELDS, r)
        st = row["verification_status"]
        return {"status": st, "dest": r["dest"], "message": {"VERIFIED": "in your library, bit-identical to redump.org",
                                                             "ERRORS": "in your library, but it has problems (see its notes)",
                                                             "IMPORTED": "in your library; " + (importer.imported_text(r) or "every data sector checks out")}[st]}
    else:
        dest = os.path.join(copy_root(t["copy"]), pkg, f"Disc_{disc:02d}")
    if not inside_roots(dest):
        raise ValueError("that download would land outside your library; not filed")
    if os.path.isdir(dest) and os.listdir(dest):
        raise ValueError(f"{t['title']} disc {disc} ({t['copy']}) is already in your library")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if os.path.isdir(dest):
        os.rmdir(dest)
    shutil.move(folder, dest)
    return {"status": "DONE", "dest": dest, "message": "in your library"}


def _audio_dest(package):
    """Where a friend's Audio Library item goes here: audio/<Artist>/<Album> or audio/<Collection>."""
    return os.path.join(audio_root(), *package[len("audio/"):].split("/"))


def _file_audio(t, folder, src):
    """A friend's album or collection goes into the Audio Library under the same names (its record came with it)."""
    import audiolib
    pkg = t["package"]
    album = pkg.count("/") == 2
    rec = os.path.join(folder, audiolib.RECORD if album else audiolib.COLLECTION)
    if not os.path.isfile(rec):
        raise ValueError(f"the download holds no {'album' if album else 'collection'} "
                         f"({os.path.basename(rec)} is missing)")
    dest = _audio_dest(pkg)
    if not inside_roots(dest):
        raise ValueError("that download would land outside your library; not filed")
    if os.path.isdir(dest) and os.listdir(dest):
        raise ValueError(f"{t['title']} is already in your Audio Library")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if os.path.isdir(dest):
        os.rmdir(dest)
    shutil.move(folder, dest)
    try:                                            # say where it came from, on top of where the friend got it
        with open(os.path.join(dest, os.path.basename(rec)), encoding="utf-8") as f:
            meta = json.load(f)
        meta["source"] = src + (f" ({meta['source']})" if meta.get("source") else "")
        tmp = os.path.join(dest, os.path.basename(rec) + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=1)
        os.replace(tmp, os.path.join(dest, os.path.basename(rec)))
    except (OSError, ValueError, TypeError):
        pass
    return {"status": "DONE", "dest": dest, "message": "in your Audio Library"}


def _file_book(t, folder, src):
    """A friend's book goes into the Book Library as its own folder (book.json came with it)."""
    import books
    rec = os.path.join(folder, books.RECORD)
    if not os.path.isfile(rec):
        raise ValueError("the download holds no book (book.json is missing)")
    root = books_root()
    parts = str(t.get("package") or "").split("/")
    into = books.folder_name(parts[1]) if len(parts) == 3 else ""       # books/<Folder>/<Book>: keep the friend's folder
    base = books.safe_package(t["title"])
    try:
        with open(rec, encoding="utf-8") as f:
            meta = json.load(f)
        have = books.find(root, meta.get("item"), meta.get("book")) if meta.get("item") else None
    except (OSError, ValueError):
        meta, have = {}, None
    if have:
        raise ValueError(f"{have['title']} is already in your Book Library")
    parent, into = books._folder_dir(root, into)
    name = books._free_name(parent, base)
    dest = os.path.join(parent, name)
    if not inside_roots(dest):
        raise ValueError("that download would land outside your library; not filed")
    os.makedirs(parent, exist_ok=True)
    shutil.move(folder, dest)
    try:                                            # say where it came from, on top of where the friend got it
        meta["source"] = f"{src}" + (f" ({meta['source']})" if meta.get("source") else "")
        tmp = os.path.join(dest, books.RECORD + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=1)
        os.replace(tmp, os.path.join(dest, books.RECORD))
    except (OSError, TypeError):
        pass
    return {"status": "DONE", "dest": dest, "message": "in your Book Library"}


def have_local(package, disc, copy):
    """Is this disc copy already in my library (so a download would only end in 'already there')?"""
    if package.startswith("movies/") or copy == "movie" or package.startswith("books/") or copy == "book":
        return False
    if copy == "audio" or package.startswith("audio/"):
        import audiolib
        d = _audio_dest(package)
        return any(os.path.isfile(os.path.join(d, n)) for n in (audiolib.RECORD, audiolib.COLLECTION))
    if copy == "music":
        d = os.path.join(library_root(), "music", package, f"Disc_{int(disc):02d}")
        return os.path.isfile(os.path.join(d, "music.json"))
    d = os.path.join(copy_root(copy if copy in COPIES else "original"), package, f"Disc_{int(disc):02d}")
    return os.path.isdir(d) and bool(os.listdir(d))


def _network():
    global NETWORK
    if NETWORK is None:
        import network
        NETWORK = network.Network(os.path.join(STATE, "network.json"), library_root, network_file, get_secret,
                                  _secret_set, log=lambda m: cdarchive_log(m), have_local=have_local)
        NETWORK.start()
    return NETWORK


def cdarchive_log(msg):
    try:
        import cdarchive
        cdarchive.applog("network: " + msg)
    except Exception:                                # noqa: BLE001  logging never breaks the queue
        pass


def network_busy():
    return bool(NETWORK and any(t["state"] in ("requesting", "waiting", "queued_there", "downloading", "checking", "filing")
                                for t in NETWORK.state["transfers"]))


def network_view():
    N = _network()
    v = N.view()
    ups = []
    if SHARE:
        o = SHARE.owner_view()
        for r in o["requests"]:
            if r["status"] != "approved":
                continue
            total, sent = r.get("total_bytes") or 0, r.get("sent_bytes") or 0
            if not (r.get("uploading") or r.get("queue") or (total and sent < total and sent)):
                continue
            ups.append({"id": r["id"], "who": r["who"], "title": r["title"], "disc": r["disc"], "copy": r["copy"],
                        "total": total, "sent": sent, "speed": r.get("speed", 0), "queue": r.get("queue", 0),
                        "uploading": bool(r.get("uploading"))})
        v["share"] = {"status": o["status"], "slots": SHARE.slots, "invites": [i for i in o["invites"] if not i["revoked"] and not __import__("share").expired(i)]}
    else:
        v["share"] = {"status": "off", "slots": cfg().get("upload_slots", 3), "invites": []}
    v["uploads"] = ups
    v["station_name"] = station_name()
    D = SHARE.direct if SHARE else None
    v["direct"] = {"on": bool(cfg().get("direct_transfers", True)), "running": bool(D and D.srv),
                   "port": D.port if D else None, "mapped": (f"{D.mapped[2]}, {D.mapped[0]}:{D.mapped[1]}" if D and D.mapped else ""),
                   "ipv6": bool(D and D.srv and any(k == "ipv6" for _, k in D.addresses()))}
    bs = board_server(cfg())
    v["board"] = {"on": bool(bs), "server": (bs or "").split("//")[-1],
                  "posted": SHARE.beacon_posted if SHARE and bs else 0}
    return v


def network_op(d):
    N = _network()
    op = d.get("op")
    if op == "add":
        return True, N.add_friend(d.get("url", ""), d.get("code", ""), d.get("name", ""))
    if op == "edit":
        return True, N.update_friend(str(d.get("id", "")), d.get("url") or None, d.get("code") or None, d.get("name") or None)
    if op == "remove":
        return N.remove_friend(str(d.get("id", ""))), "removed"
    if op == "refresh":
        fid = str(d.get("id") or "") or None
        threading.Thread(target=N.refresh, args=(fid,), daemon=True).start()
        return True, "refreshing"
    if op == "search":
        return True, {"results": N.search(str(d.get("q", ""))[:120], str(d.get("friend") or "") or None, bool(d.get("verified")))[:2000]}
    if op == "download":
        t = N.add_download(str(d.get("friend", "")), str(d.get("package", "")), int(d.get("disc") or 0), str(d.get("copy", "")))
        return True, {"id": t["id"]}
    if op == "act":
        return N.action(str(d.get("id", "")), str(d.get("action", ""))), "ok"
    if op == "clear":
        N.clear_finished()
        return True, "cleared"
    if op == "settings":
        c = cfg()
        if "max_active" in d:
            N.state["max_active"] = max(1, min(5, int(d["max_active"])))
            N.save()
        if "slots" in d:
            c["upload_slots"] = max(1, min(10, int(d["slots"])))
            if SHARE:
                SHARE.slots = c["upload_slots"]
        if "direct" in d:
            c["direct_transfers"] = bool(d["direct"])
            if SHARE:
                if c["direct_transfers"] and SHARE.active:
                    save_cfg(c)
                    _direct_start(SHARE)
                elif not c["direct_transfers"] and SHARE.direct:
                    SHARE.direct.stop()
                    SHARE.direct = None
        if "board" in d:
            c["link_board_on"] = bool(d["board"])
            if SHARE:
                SHARE.beacon_server = board_server(c)
                if SHARE.beacon_server and SHARE.url:
                    threading.Thread(target=SHARE.publish_link, daemon=True).start()
        if "station_name" in d:
            c["station_name"] = re.sub(r"[\x00-\x1f<>]", "", str(d["station_name"])).strip()[:60]
            if SHARE:
                SHARE.station["name"] = station_name(c)
        save_cfg(c)
        return True, "saved"
    if op == "trust":
        return _share().set_auto(str(d.get("id", "")), bool(d.get("on"))), "saved"
    return False, "unknown operation"


# ---------------------------------------------------------------- updates from GitHub Releases
class NotFound(RuntimeError):
    pass


def activation_op(d):
    """POST /api/activation: {op: activate, key} | {op: check} | {op: deactivate}."""
    op = d.get("op")
    try:
        if op == "activate":
            st = _act_set(GATE.activate(str(d.get("key") or ""), APP_VERSION))
        elif op == "check":
            st = _act_set(GATE.check(APP_VERSION))
        elif op == "deactivate":
            st = _act_set(GATE.deactivate())
        else:
            return 400, {"ok": False, "message": "unknown op"}
    except ValueError as e:
        return 400, {"ok": False, "message": str(e)}
    return 200, {"ok": True, **st}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def job_diagnosis(meta, lines):
    """What caused the last task's trouble: the app, copy protection or the disc (diagnose.disc)."""
    import diagnose
    meta = meta or {}
    r = {}
    try:
        if meta.get("package") and str(meta.get("disc", "")).isdigit():
            r = read_result(os.path.join(copy_root("original"), norm_name(meta["package"]),
                                         f"Disc_{int(meta['disc']):02d}"))
    except (OSError, ValueError):
        r = {}
    return diagnose.disc(r, lines)


def diagnosis_note(found):
    import diagnose
    return (diagnose.summary(found) + ". " + " ".join(f["cause"] for f in found)) if found else ""


def app_log_tail(n=200):
    """The last lines of today's app log (yesterday's too, just after midnight), for a problem report."""
    try:
        import cdarchive
        d = cdarchive.APPLOG_DIR
        files = sorted(f for f in os.listdir(d) if re.fullmatch(r"cdas-\d{8}\.log", f))[-2:]
        lines = []
        for f in files:
            with open(os.path.join(d, f), encoding="utf-8", errors="replace") as fh:
                lines += fh.read().splitlines()
        return lines[-n:]
    except Exception:                                # noqa: BLE001 no log yet
        return []


def report_problem(d):
    """Report the last failed task to the staff portal. {"preview": true} returns exactly what would be sent
    (scrubbed), so the person sees it first; {"send": true} sends it with this PC's activation token.
    Returns (http status, reply)."""
    import bugreport
    rp = JOB.info.get("report")
    if JOB.running() or not rp:
        return 409, {"ok": False, "message": "There is no failed task to report."}
    if rp.get("sending"):
        return 409, {"ok": False, "message": "This problem is being sent right now."}
    lines = JOB.job_lines()
    note = " ".join(x for x in (str(d.get("note") or "")[:2000], diagnosis_note(job_diagnosis(JOB.info.get("meta"), lines))) if x)
    r = bugreport.build(JOB.info.get("action") or "task", APP_VERSION, lines, note=note, meta=JOB.info.get("meta"),
                        app_log=app_log_tail())
    r["kind"] = "manual" if r["kind"] != "crash" else "crash"
    tok = get_secret(activation.TOKEN_NAME)
    if d.get("preview"):
        return 200, {"ok": True, "title": r["title"], "body": r["body"], "can_send": bool(tok)}
    if not tok:
        return 409, {"ok": False, "message": "Activate this PC first: reports go to the staff portal with its activation."}
    try:
        rp["sending"] = True
        out = bugreport.send(activation.portal(cfg()), r, tok, STATE)
        rp["sent"] = True
        return 200, {"ok": True, "message": "Already sent today." if out.get("skipped") else "Sent to the staff portal. Thank you."}
    except Exception as e:                           # noqa: BLE001 no network, activation turned off
        applog_ui(f"problem report not sent: {e}")
        return 502, {"ok": False, "message": f"Could not send it to the staff portal ({e})."}
    finally:
        rp["sending"] = False


def vtuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", str(v))[:3]) or (0,)


def gh(path, accept="application/vnd.github+json", raw=False):
    """GitHub API call. The token from Settings is optional (public repo); it raises the rate limit and
    allows a private repo. Raises RuntimeError with a plain-English reason."""
    repo = cfg().get("update_repo") or UPDATE_REPO
    headers = {"Accept": accept, "X-GitHub-Api-Version": "2022-11-28", "User-Agent": f"CDArchiveStation/{APP_VERSION}"}
    api = os.environ.get("CDAS_UPDATE_API")                                 # override: only the install test uses it
    if api:
        tok = github_token()
    else:
        # Updates come only from the staff portal, and only to a PC activated with a staff key.
        tok = get_secret(activation.TOKEN_NAME)
        if not tok:
            raise RuntimeError("This PC isn't activated, so it gets no updates. Activate it with your key from the staff portal.")
        api = activation.portal(cfg()) + "/api/v1/updates"
        headers["X-CDAS-Version"] = APP_VERSION
        repo = UPDATE_REPO
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    portal_feed = "/api/v1/updates" in api
    req = urllib.request.Request(f"{api}/repos/{repo}{path}", headers=headers)
    opener = urllib.request.build_opener(_NoRedirect) if raw else urllib.request.build_opener()
    try:
        r = opener.open(req, timeout=20)
        return r.read() if raw else json.loads(r.read())
    except urllib.error.HTTPError as e:
        if raw and e.code in (301, 302, 303, 307, 308):
            return e.headers.get("Location")          # signed download link; fetched without the token
        if portal_feed and e.code in (401, 403):
            _ACT["t"] = 0                               # the next look at activation asks again
            raise RuntimeError("The staff portal turned off this PC's activation (or its key). Paste a new key from the staff portal.")
        if portal_feed and e.code == 404:
            raise NotFound("The staff portal has no version published yet.")
        if e.code == 401:
            raise RuntimeError("GitHub rejected the token (expired or mistyped). Paste a new one in Settings, or remove it.")
        if e.code == 403 and e.headers.get("X-RateLimit-Remaining") == "0":
            raise RuntimeError("GitHub's hourly limit for update checks was reached. Try again later, or add a token in Settings.")
        if e.code in (403, 404):
            raise NotFound(f"Can't see {repo}." + (" The token needs Contents: Read on it." if tok else
                                                   " If the repository is private, add a token in Settings."))
        raise RuntimeError(f"GitHub answered HTTP {e.code}.")
    except (urllib.error.URLError, OSError) as e:
        raise RuntimeError(f"Could not reach {'the staff portal' if portal_feed else 'GitHub'} ({getattr(e, 'reason', e)}).")


def package_kind(which=shutil.which):
    """'deb' (Ubuntu, Debian, Mint), 'rpm' (Fedora, RHEL) or None, from the package tools on this computer."""
    if which("dnf") or which("dnf5"):
        return "rpm"
    if which("apt-get") and which("dpkg"):
        return "deb"
    return None


def installer_asset(rel, linux=None, kind=None):
    """The release's MSI (preferred) or, for older releases, the one-file PowerShell installer. On Linux the
    .deb or .rpm package for this system."""
    assets = rel.get("assets", [])
    linux = hostos.LINUX if linux is None else linux
    if linux:
        kind = kind or package_kind()
        pat = {"deb": r"cd-archive-station_[\w.]+_all\.deb", "rpm": r"cd-archive-station-[\w.]+-\d+\.noarch\.rpm"}.get(kind)
        return next((a for a in assets if pat and re.fullmatch(pat, a.get("name", ""))), None)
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

# Automatic update check: once shortly after the app opens, then every UPDATE_EVERY_H hours while it stays
# open (Settings: update_check_hours, 0 = off). It only looks: installing always waits for the owner's click,
# and never while a read or another task runs. Offline, no token for a private repository, GitHub's rate limit:
# all stay silent (the error is kept for Settings, never shown as a notice).
UPDATE_FIRST_S = 20
UPDATE_EVERY_H = 6
AUTO_UPDATE = {"checked": None, "latest": None, "newer": False, "error": None}


def auto_update_once():
    try:
        r = check_update()
    except Exception as e:                       # noqa: BLE001  quiet: offline, no token, rate limit, ...
        AUTO_UPDATE.update(checked=time.strftime("%Y-%m-%d %H:%M"), error=str(e))
        return AUTO_UPDATE
    AUTO_UPDATE.update(checked=time.strftime("%Y-%m-%d %H:%M"), error=None, latest=r.get("latest"),
                       newer=bool(r.get("newer") and r.get("asset")), name=r.get("name"), url=r.get("url"),
                       notes=(r.get("notes") or "")[:3000])
    return AUTO_UPDATE


def update_watch(sleep=time.sleep, forever=True):
    """Background thread: check at start, then every few hours. Never installs anything."""
    sleep(UPDATE_FIRST_S)
    while True:
        hours = cfg().get("update_check_hours", UPDATE_EVERY_H)
        try:
            hours = float(hours)
        except (TypeError, ValueError):
            hours = UPDATE_EVERY_H
        if hours > 0 and UPDATE.get("stage") not in ("downloading", "installing"):
            auto_update_once()
        if not forever:
            return
        sleep(max(hours, 0.5) * 3600 if hours > 0 else 3600)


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
        if isinstance(loc, str):
            import tools
            tools.PROGRESS = lambda g, t: UPDATE.update(got=g, total=t)
            try:
                data = tools._get(loc, 300)
            finally:
                tools.PROGRESS = None
                UPDATE.update(got=0, total=0)
        else:
            data = loc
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
        if hostos.LINUX:
            return _install_linux_package(inst, latest, got)
        pyw = python_exe()[:-4] + "w.exe"
        if not os.path.exists(pyw):
            pyw = python_exe()
        cmd = os.path.join(UPDATES_DIR, "run_update.cmd")
        script = windows_update_script(inst, os.getpid(), pyw, HERE, latest)
        with open(cmd, "w", encoding="ascii", errors="replace") as f:
            f.write(script)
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
        close_app_windows()                             # the window goes with the app; the new version opens its own
        os._exit(0)
    except Exception as e:                              # noqa: BLE001  shown to the user
        UPDATE.update(stage="error", message=str(e))


UPDATE_RESULT = "update_result.txt"
UPDATE_OK = ("0", "3010")                       # 3010 = installed, Windows wants a restart some time


def windows_update_script(inst, pid, pyw, here, latest):
    """run_update.cmd: wait for this app to close, install, write down how it went (update_result.txt, read by
    update_outcome() when the app reopens), then start the app again.
    An MSI that fails with 1603 is tried once more through Windows' permission prompt (run_update_admin.ps1):
    a file that an elevated install created belongs to Administrators, and an install without elevation cannot
    replace it (DigiDesktop 12-21: error 1310 on bugreport.py, four times, then a silent rollback)."""
    log = os.path.join(UPDATES_DIR, "update.log")
    result = os.path.join(UPDATES_DIR, UPDATE_RESULT)
    msi = inst.lower().endswith(".msi")
    lines = ["@echo off",
             f":wait",
             f"tasklist /FI \"PID eq {pid}\" | find \"{pid}\" >nul && (timeout /t 1 /nobreak >nul & goto wait)"]
    if msi:
        lines.append(f"msiexec /i \"{inst}\" /passive /norestart INSTALLDIR=\"{here}\" /l*v \"{log}\"")
    else:
        lines.append(f"powershell -NoProfile -ExecutionPolicy Bypass -File \"{inst}\" -InstallDir \"{here}\" "
                     f"-NoShortcuts -SkipRedumpDb > \"{log}\" 2>&1")
    lines.append("set RC=%ERRORLEVEL%")
    if msi:
        admin = os.path.join(UPDATES_DIR, "run_update_admin.ps1")
        q = lambda x: str(x).replace("'", "''")
        alog = os.path.join(UPDATES_DIR, "update-admin.log")
        with open(admin, "w", encoding="utf-8") as f:
            f.write(f"$a = '/i \"{q(inst)}\" /passive /norestart INSTALLDIR=\"{q(here)}\" /l*v \"{q(alog)}\"'\r\n"
                    "try { $p = Start-Process msiexec -Verb RunAs -Wait -PassThru -ArgumentList $a; exit $p.ExitCode }\r\n"
                    "catch { exit 1223 }\r\n")
        lines += ['if not "%RC%"=="1603" goto done',
                  f"powershell -NoProfile -ExecutionPolicy Bypass -File \"{admin}\"",
                  "set RC=%ERRORLEVEL%",
                  ":done"]
    lines.append(f">\"{result}\" echo %RC% {latest}")
    lines.append(f"start \"\" \"{pyw}\" \"{os.path.join(here, 'station_ui.py')}\"")
    return "\r\n".join(lines) + "\r\n"


def _installer_error(paths):
    """The last 'Error NNNN. ...' line Windows Installer wrote, from the newest log that has one."""
    for p in paths:
        try:
            with open(p, "rb") as f:
                raw = f.read()
        except OSError:
            continue
        text = raw.decode("utf-16-le", "replace") if raw[:2] == b"\xff\xfe" or raw[1:2] == b"\0" else raw.decode("utf-8", "replace")
        hits = re.findall(r"Error (\d{4})\.\s*([^\r\n]*)", text)
        if hits:
            code, rest = hits[-1]
            return f"Error {code}. " + re.sub(r"\s+", " ", rest).strip()
    return ""


def update_outcome():
    """Read what run_update.cmd wrote down (once) and say it on the update bar: a failed install is not left
    looking like a successful one that changed nothing."""
    path = os.path.join(UPDATES_DIR, UPDATE_RESULT)
    try:
        with open(path, encoding="ascii", errors="replace") as f:
            parts = f.read().split()
    except OSError:
        return None
    try:
        os.remove(path)
    except OSError:
        pass
    if len(parts) < 2 or not parts[0].lstrip("-").isdigit():
        return None
    rc, want = parts[0], parts[1]
    where = os.path.join(UPDATES_DIR, "update.log")
    if rc in UPDATE_OK and vtuple(APP_VERSION) >= vtuple(want):
        UPDATE.update(stage="done", message=f"Updated to {APP_VERSION}.")
        UPDATE.pop("failed", None)
        return UPDATE
    if rc in UPDATE_OK:
        msg = (f"The update to {want} did not install: Windows reported success, but the app is still "
               f"{APP_VERSION}. Details: {where}")
    elif rc in ("1223", "1602"):
        msg = f"The update to {want} was cancelled, so you still have {APP_VERSION}. Nothing was changed."
    else:
        why = _installer_error([os.path.join(UPDATES_DIR, "update-admin.log"), where])
        msg = (f"The update to {want} did not install (Windows Installer code {rc}"
               + (f": {why}" if why else "") + f"). You still have {APP_VERSION}; Windows put everything back, "
               f"and your library was not touched. Details: {where}")
    UPDATE.update(stage="error", message=msg, failed=want)
    return UPDATE


def linux_update_script(pkg, pid, kind):
    """Shell script that waits for this app to close, installs the package (the system asks for the
    password through pkexec), then starts the app again."""
    q = lambda x: "'" + str(x).replace("'", "'\\''") + "'"
    inst = (f"pkexec apt-get install -y --reinstall {q(pkg)}" if kind == "deb" else f"pkexec dnf install -y {q(pkg)}")
    return ("#!/bin/sh\n"
            f"while kill -0 {int(pid)} 2>/dev/null; do sleep 1; done\n"
            f"{inst}\n"
            "exec cd-archive-station\n")


def _install_linux_package(inst, latest, got):
    kind = "deb" if inst.endswith(".deb") else "rpm"
    if not shutil.which("pkexec"):
        hostos.open_path(UPDATES_DIR)
        UPDATE.update(stage="error", message=f"Downloaded {os.path.basename(inst)} to {UPDATES_DIR}: open it with "
                                             "your software installer (pkexec is missing, so the app can't install it).")
        return
    script = os.path.join(UPDATES_DIR, "run_update.sh")
    with open(script, "w", encoding="utf-8") as f:
        f.write(linux_update_script(inst, os.getpid(), kind))
    os.chmod(script, 0o700)
    UPDATE.update(stage="installing", message=f"Installing {latest}: enter your password when the system asks. "
                                              "The window reopens by itself.", version=latest, sha256=got)
    subprocess.Popen(["/bin/sh", script], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    time.sleep(4)
    try:
        os.remove(PORT_FILE)
    except OSError:
        pass
    close_app_windows()                                 # the new version opens its own window
    os._exit(0)


# ---------------------------------------------------------------- HTTP
PAGE_CSP = ("default-src 'self'; script-src 'nonce-{nonce}'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob: https://archive.org https://*.archive.org; media-src 'self' blob:; "
            "connect-src 'self'; frame-src https://archive.org; object-src 'none'; base-uri 'none'; "
            "form-action 'none'; frame-ancestors 'none'")


class H(BaseHTTPRequestHandler):
    server_version = "CDArchiveStation"

    def log_message(self, *a):
        pass

    def _ok_origin(self):
        host = self.headers.get("Host", "")
        return host in (f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}")

    def _send(self, code, body, ctype="application/json; charset=utf-8", page=None):
        b = body if isinstance(body, bytes) else json.dumps(body, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(b)))
        self.send_header("X-Content-Type-Options", "nosniff")
        if page:                                    # the page address holds the token: never let another site frame
            self.send_header("X-Frame-Options", "DENY")          # it or see the address in a Referer header
            self.send_header("Content-Security-Policy", PAGE_CSP.format(nonce=page))
            self.send_header("Referrer-Policy", "same-origin")
        self.end_headers()
        self.wfile.write(b)

    def _send_file(self, path, ctype, ranges=False):
        """Stream a file (a book can be 70 MB) instead of reading it into memory; nosniff so it is only ever shown
        as what it is. ranges: answer "Range: bytes=a-b" with 206, so the page's music player can jump in a song."""
        size = os.path.getsize(path)
        start, end = 0, size - 1
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", "") or "") if ranges else None
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start, end = int(m.group(1)), min(int(m.group(2) or size - 1), size - 1)
            else:
                start = max(0, size - int(m.group(2)))
            if start > end or start >= size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
        self.send_response(206 if m and (m.group(1) or m.group(2)) else 200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(end - start + 1))
        if ranges:
            self.send_header("Accept-Ranges", "bytes")
            if m and (m.group(1) or m.group(2)):
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Disposition", "inline")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        with open(path, "rb") as f:
            f.seek(start)
            left = end - start + 1
            while left > 0:
                b = f.read(min(1 << 20, left))
                if not b:
                    break
                self.wfile.write(b)
                left -= len(b)

    def _auth(self):
        return self._ok_origin() and secrets.compare_digest(self.headers.get("X-Token", ""), TOKEN)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        if not self._ok_origin():
            return self._send(403, {"error": "forbidden"})
        if u.path in ("/", "/index.html"):
            if not secrets.compare_digest(q.get("t", [""])[0], TOKEN):
                return self._send(403, b"Open CD Archive Station from its shortcut.", "text/plain")
            nonce = secrets.token_urlsafe(18)          # only the page's own script runs, never injected code
            with open(ACTIVATE_UI if locked() else UI, "rb") as f:
                html = f.read().replace(b"<script>", b'<script nonce="' + nonce.encode() + b'">')
            return self._send(200, html, "text/html; charset=utf-8", page=nonce)
        if u.path in ("/api/art", "/api/book", "/api/song") and locked():
            return self._send(403, {"error": "locked", "locked": True})
        if u.path == "/api/art" and secrets.compare_digest(q.get("t", [""])[0], TOKEN):
            import artwork
            f = artwork.find(library_root(), q.get("kind", [""])[0], q.get("package", [""])[0])
            if not f:
                return self._send(404, {"error": "no cover"})
            ext = f.rsplit(".", 1)[-1]
            return self._send(200, open(f, "rb").read(), "image/" + ("jpeg" if ext == "jpg" else ext))
        if u.path == "/api/book" and secrets.compare_digest(q.get("t", [""])[0], TOKEN):
            import books
            f = books.book_file(books_root(), q.get("package", [""])[0], q.get("file", [""])[0])
            ext = (f or "").lower().rsplit(".", 1)[-1]
            if not f or ext not in ("pdf", "jpg") or (ext == "pdf" and not books._is_pdf(f)):
                return self._send(404, {"error": "not found"})
            return self._send_file(f, "application/pdf" if ext == "pdf" else "image/jpeg")
        if u.path == "/api/song" and secrets.compare_digest(q.get("t", [""])[0], TOKEN):
            import audiolib
            f = audiolib.track_path(audio_root(), q.get("package", [""])[0], q.get("file", [""])[0])
            ext = os.path.splitext(f or "")[1].lower()
            if not f or (ext not in audiolib.PLAYABLE and not f.endswith("cover.jpg")):
                return self._send(404, {"error": "not found"})
            return self._send_file(f, "image/jpeg" if f.endswith("cover.jpg") else audiolib.PLAYABLE[ext], ranges=True)
        if not self._auth():
            return self._send(403, {"error": "forbidden"})
        if u.path == "/api/window":                     # a second launch asks whether a window is open
            return self._send(200, {"seen": round(time.time() - LAST_PING[0], 1)})
        LAST_PING[0] = time.time()
        if u.path == "/api/activation":
            return self._send(200, activation_status())
        if locked():
            return self._send(403, {"error": "locked", "locked": True, "message": "Activate this PC first."})
        if u.path == "/api/state":
            return self._send(200, state())
        if u.path == "/api/home":
            return self._send(200, home_summary())
        if u.path == "/api/library":
            return self._send(200, library())
        if u.path == "/api/vault":
            return self._send(200, vault_view())
        if u.path == "/api/health":
            import fixity
            return self._send(200, fixity.last(library_root()))
        if u.path == "/api/tree":
            a, fr = roots()
            pkg = q.get("package", [""])[0]
            if not pkg or any(ch in pkg for ch in "\\/:") or pkg.startswith("."):
                return self._send(400, {"error": "bad package"})
            return self._send(200, {c: tree(os.path.join(copy_root(c), pkg), 3) for c in COPIES})
        if u.path == "/api/tools":
            return self._send(200, TOOLS_STATUS.refresh_now(wait=10))
        if u.path == "/api/disc":
            pkg, disc = q.get("package", [""])[0], q.get("disc", ["1"])[0]
            if not pkg or any(ch in pkg for ch in "\\/:") or not disc.isdigit():
                return self._send(400, {"error": "bad disc"})
            return self._send(200, play_info(pkg, disc))
        if u.path == "/api/logs":
            pkg = q.get("package", [""])[0]
            if pkg and (any(ch in pkg for ch in "\\/:") or pkg.startswith(".")):
                return self._send(400, {"error": "bad package"})
            return self._send(200, logs_view(q.get("package", [None])[0], q.get("disc", [None])[0]))
        if u.path == "/api/ia/search":
            import repair
            try:
                return self._send(200, {"ok": True, "items": repair.ia_search(q.get("q", [""])[0][:200])})
            except Exception as e:
                return self._send(200, {"ok": False, "message": f"archive.org search failed: {e}"})
        if u.path == "/api/ia/files":
            import repair
            ident = q.get("id", [""])[0]
            if not re.fullmatch(r"[\w.\-]{1,120}", ident):
                return self._send(400, {"error": "bad id"})
            try:
                return self._send(200, {"ok": True, "files": repair.ia_files(ident)[:2000]})
            except Exception as e:
                return self._send(200, {"ok": False, "message": str(e)})
        if u.path == "/api/network":
            return self._send(200, network_view())
        if u.path == "/api/drivecard":
            letter = clean_drive(urllib.parse.parse_qs(u.query).get("drive", [""])[0]) or cfg().get("drive", hostos.default_drive())
            return self._send(200, drive_card(letter))
        if u.path == "/api/share":
            v = _share().owner_view()
            v["tool_ready"] = TOOLS_STATUS.get().get("cloudflared", False)
            hidden = []
            v["games"] = [{"package": p["package"], "title": ("Movie: " if p.get("kind") == "movie" else "") + p["title"]}
                          for p in share_catalogue(hidden)]
            v["hidden"] = hidden
            return self._send(200, v)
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
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0:
            return self._send(400, {"error": "bad request"})
        try:
            limit = (36 << 20) if self.path == "/api/art" else 65536     # a pasted cover picture (up to 25 MB) as base64
            d = json.loads(self.rfile.read(min(n, limit)) or b"{}")
        except ValueError:
            return self._send(400, {"error": "bad json"})
        p = self.path
        if p == "/api/activation":
            return self._send(*activation_op(d))
        if locked():
            return self._send(403, {"error": "locked", "locked": True, "message": "Activate this PC first."})
        if p == "/api/report":
            return self._send(*report_problem(d))
        if p == "/api/vault":
            return self._send(*vault_folder_op(d))
        if p == "/api/run":
            ok, msg = run_action(d)
            return self._send(200 if ok else 409, {"ok": ok, "message": msg})
        if p == "/api/helpers":
            import tools
            if d.get("op") == "dismiss":
                c = cfg()
                c["helpers_dismissed_version"] = APP_VERSION
                save_cfg(c)
                return self._send(200, {"ok": True})
            _HELPERS["t"] = 0
            ok = _bg_tool("Game helpers", tools.install_helpers)
            return self._send(200 if ok else 409, {"ok": ok, "message": "Downloading, then Windows asks for permission once."
                                                   if ok else "Already working on it."})
        if p == "/api/import":
            try:
                ok, msg = import_op(d)
            except Exception as e:                    # noqa: BLE001  shown to the user
                ok, msg = False, str(e)
            return self._send(200 if ok else 409, {"ok": ok, "result": msg} if isinstance(msg, dict) else {"ok": ok, "message": msg})
        if p == "/api/art":
            try:
                ok, msg = art_op(d)
            except Exception as e:                    # noqa: BLE001  shown to the user
                ok, msg = False, str(e)
            return self._send(200 if ok else 409, {"ok": ok, "result": msg} if isinstance(msg, dict) else {"ok": ok, "message": msg})
        if p == "/api/patches":
            try:
                ok, msg = patch_op(d)
            except Exception as e:                    # noqa: BLE001  shown to the user
                ok, msg = False, str(e)
            return self._send(200 if ok else 409, {"ok": ok, "result": msg} if isinstance(msg, dict) else {"ok": ok, "message": msg})
        if p == "/api/audio":
            try:
                ok, msg = audio_op(d)
            except Exception as e:                    # noqa: BLE001  shown to the user
                ok, msg = False, str(e)
            return self._send(200 if ok else 409, {"ok": ok, "result": msg} if isinstance(msg, dict) else {"ok": ok, "message": msg})
        if p == "/api/books":
            try:
                ok, msg = book_op(d)
            except Exception as e:                    # noqa: BLE001  shown to the user
                ok, msg = False, str(e)
            return self._send(200 if ok else 409, {"ok": ok, "result": msg} if isinstance(msg, dict) else {"ok": ok, "message": msg})
        if p == "/api/archive":
            try:
                ok, msg = ia_op(d)
            except Exception as e:                    # noqa: BLE001  shown to the user
                ok, msg = False, str(e)
            return self._send(200 if ok else 409, {"ok": ok, "result": msg} if isinstance(msg, dict) else {"ok": ok, "message": msg})
        if p == "/api/movies":
            try:
                ok, msg = movie_op(d)
            except Exception as e:                    # noqa: BLE001  shown to the user
                ok, msg = False, str(e)
            return self._send(200 if ok else 409, {"ok": ok, "result": msg} if isinstance(msg, dict) else {"ok": ok, "message": msg})
        if p == "/api/play":
            try:
                ok, msg = play_op(d)
            except Exception as e:                    # noqa: BLE001
                ok, msg = False, str(e)
            return self._send(200 if ok else 409, {"ok": ok, "message": msg} if not isinstance(msg, dict) else {"ok": ok, "result": msg})
        if p == "/api/library_export":
            import libreport
            try:
                res = libreport.export(library(), library_root(), time.strftime("%Y-%m-%d %H:%M"), copies_of=disc_copies)
            except OSError as e:
                return self._send(409, {"ok": False, "message": f"Could not write the list into the library folder: {e}"})
            try:
                hostos.open_path(os.path.join(library_root(), res["html"]))
            except OSError:
                pass                                 # the files are written; opening them is a convenience
            return self._send(200, {"ok": True, **res})
        if p == "/api/drive_fix":
            if d.get("fix") != "usb_suspend":
                return self._send(400, {"ok": False, "message": "unknown fix"})
            ok, msg = hostos.set_usb_suspend(False)
            applog_ui(f"drive fix usb_suspend: {msg}")
            return self._send(200 if ok else 409, {"ok": ok, "message": msg})
        if p == "/api/delete_game":
            pkg = str(d.get("package", ""))
            if game_busy(pkg) or movie_busy():
                return self._send(409, {"ok": False, "message": "A task is working on this game. Delete it when that task has finished."})
            try:
                gone = delete_game(pkg)
            except ValueError:
                return self._send(400, {"ok": False, "message": "bad request"})
            except OSError as e:
                return self._send(409, {"ok": False, "message": f"Could not delete everything: {e}. Close any window or program using the game's files and try again."})
            return self._send(200, {"ok": True, "deleted": gone})
        if p == "/api/delete":
            pkg, disc, copy = str(d.get("package", "")), str(d.get("disc", "")), d.get("copy")
            if game_busy(pkg):
                return self._send(409, {"ok": False, "message": "A task is working on this game right now. Delete it when the task has finished."})
            if not pkg or any(ch in pkg for ch in "\\/:") or pkg.startswith(".") or copy not in COPIES + ("all",):
                return self._send(400, {"ok": False, "message": "bad request"})
            gone = delete_copies(pkg, disc, copy)
            return self._send(200, {"ok": True, "deleted": gone})
        if p == "/api/network":
            try:
                ok, msg = network_op(d)
            except Exception as e:                    # noqa: BLE001  shown to the user
                ok, msg = False, str(e)
            return self._send(200 if ok else 409, {"ok": ok, "result": msg} if isinstance(msg, dict) else {"ok": ok, "message": msg})
        if p == "/api/share":
            try:
                ok, msg = share_op(d)
            except Exception as e:                    # noqa: BLE001
                ok, msg = False, str(e)
            return self._send(200 if ok else 409, {"ok": ok, "result": msg} if isinstance(msg, dict) else {"ok": ok, "message": msg})
        if p == "/api/cancel":
            return self._send(200, {"ok": JOB.cancel()})
        if p == "/api/finish_now":
            return self._send(200, {"ok": JOB.finish_now()})
        if p == "/api/vtkey":
            key = str(d.get("key", "")).strip()
            if key and not VT_KEY_RE.fullmatch(key):
                return self._send(400, {"ok": False, "message": "That doesn't look like a VirusTotal API key (64 letters and digits)."})
            c = cfg()
            set_secret(c, "virustotal_key", key)
            save_cfg(c)
            return self._send(200, {"ok": True, "saved": bool(key)})
        if p == "/api/update/install":
            if JOB.running():
                return self._send(409, {"ok": False, "message": "A read or another task is running: the update waits "
                                                              "until it finishes, then press Install again."})
            if UPDATE.get("stage") in ("downloading", "installing"):
                return self._send(409, {"ok": False, "message": "An update is already running."})
            threading.Thread(target=install_update, daemon=True).start()
            return self._send(200, {"ok": True})
        if p == "/api/config":
            c = cfg()
            if JOB.running():
                new_lib = os.path.normpath(str(d.get("library_root") or "").strip().strip('"')) if d.get("library_root") else ""
                if (new_lib and new_lib != os.path.normpath(library_root())) or \
                        (clean_drive(d.get("drive")) and clean_drive(d.get("drive")) != c.get("drive", hostos.default_drive())):
                    return self._send(409, {"ok": False, "message": "A task is running: change the library folder or the drive "
                                                                  "when it has finished. Nothing was saved."})
            if d.get("library_root"):
                c["library_root"] = os.path.normpath(str(d["library_root"]).strip().strip('"'))
                os.makedirs(c["library_root"], exist_ok=True)
            if d.get("read_plan") in ("quick", "deep", "max"):
                c["read_plan"] = d["read_plan"]
            if str(d.get("reread_minutes", "")).isdigit():
                c["reread_minutes"] = max(5, min(1440, int(d["reread_minutes"])))
            if "eject_after" in d:
                c["eject_after"] = bool(d["eject_after"])
            if "protection_scan" in d:
                c["protection_scan"] = bool(d["protection_scan"])
            if "auto_repair" in d:
                c["auto_repair"] = bool(d["auto_repair"])
            if "portal_reports" in d:
                c["portal_reports"] = bool(d["portal_reports"])
            if "chd_copy" in d:
                c["chd_copy"] = bool(d["chd_copy"])
            if str(d.get("update_check_hours", "")).isdigit():
                c["update_check_hours"] = max(0, min(168, int(d["update_check_hours"])))
            if str(d.get("recovery_percent", "")).isdigit():
                c["recovery_percent"] = max(0, min(30, int(d["recovery_percent"])))
            if clean_drive(d.get("drive")):
                c["drive"] = clean_drive(d.get("drive"))
            if d.get("read_mode") in ("deep", "raw", "standard"):
                c["read_mode"] = d["read_mode"]
            save_cfg(c)
            return self._send(200, {"ok": True})
        if p == "/api/open":
            a, fr = roots()
            pkg = str(d.get("package", ""))
            if any(ch in pkg for ch in "\\/:") or pkg.startswith("."):
                return self._send(400, {"ok": False})
            root = d.get("root") if d.get("root") in COPIES else ("files" if d.get("root") == "files" else "original")
            target = os.path.join(copy_root(root), pkg, str(d.get("rel", "")))
            if d.get("root") == "music":
                target = os.path.join(library_root(), "music", pkg, str(d.get("rel", "")))
            if d.get("root") == "logs":
                target = os.path.join(library_root(), "logs")
            if not inside_roots(target) or not os.path.exists(target):
                return self._send(400, {"ok": False})
            if os.path.isdir(target):
                hostos.open_path(target)
            elif hostos.LINUX:
                hostos.open_path(os.path.dirname(target))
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
    if hostos.LINUX:
        cmd = hostos.linux_window_command(url)
        if cmd:
            os.makedirs(hostos.window_profile_dir(cmd[0]), exist_ok=True) if "--app=" in " ".join(cmd) else None
            subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
        else:
            print(f"Open {url} in a web browser", flush=True)
        return
    edge = find_edge()
    prof = window_profile()
    if edge:
        subprocess.Popen([edge, f"--app={url}", f"--user-data-dir={prof}", "--window-size=1280,800",
                          "--no-first-run", "--no-default-browser-check", "--disable-features=Translate"],
                         creationflags=NO_WINDOW)
    else:
        os.startfile(url)


def window_profile():
    return os.path.join(os.environ.get("LOCALAPPDATA", HERE), "CDArchiveStation", "window")

def _shell_notify():
    """Tell Explorer that file icons changed (SHCNE_ASSOCCHANGED), so shortcuts are drawn again."""
    ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)


def refresh_shell_icons(mark=None):
    """Once per new version on Windows: make the desktop shortcut, Start menu and taskbar show the app's current
    icon. Windows keeps a cache of icons, and an update that brings a new icon would otherwise go on showing the
    old one. Never stops the app from starting."""
    if not hostos.WINDOWS:
        return False
    mark = mark or os.path.join(STATE, "icons_refreshed.txt")
    try:
        with open(mark, encoding="utf-8") as f:
            if f.read().strip() == APP_VERSION:
                return False
    except OSError:
        pass
    for step in (lambda: subprocess.Popen([os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "ie4uinit.exe"), "-show"],
                                          creationflags=NO_WINDOW, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                          stderr=subprocess.DEVNULL, close_fds=True),
                 _shell_notify):
        try:
            step()
        except Exception:                                # noqa: BLE001  an old Windows without ie4uinit still starts
            pass
    try:
        with open(mark, "w", encoding="utf-8") as f:
            f.write(APP_VERSION)
    except OSError:
        pass
    return True


def start_tray():
    """Start the independent Windows tray controller. The tray outlives the Edge app window."""
    if not hostos.WINDOWS:
        return False
    script = os.path.join(HERE, "CDArchiveStation.Tray.ps1")
    if not os.path.isfile(script):
        return False
    try:
        p = subprocess.Popen(["powershell.exe", "-NoProfile", "-STA", "-WindowStyle", "Hidden",
                              "-ExecutionPolicy", "Bypass", "-File", script,
                              "-PortFile", PORT_FILE, "-CommandFile", COMMAND_FILE],
                             creationflags=NO_WINDOW, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             close_fds=True)
        time.sleep(0.4)
        return p.poll() is None
    except OSError:
        return False



def stale_window_pids(procs, prof):
    """Main Edge processes of the app's own window profile (renderers etc. carry --type= and go with them)."""
    want = prof.lower().replace('"', "")
    out = []
    for pid, cl in procs:
        c = (cl or "").lower().replace('"', "")
        if "--type=" not in c and f"--user-data-dir={want}" in c:
            out.append(pid)
    return out


def linux_processes(proc="/proc"):
    """[(pid, command line)] of this user's visible processes."""
    out = []
    for n in os.listdir(proc):
        if n.isdigit():
            try:
                with open(os.path.join(proc, n, "cmdline"), "rb") as f:
                    out.append((int(n), f.read().rstrip(b"\0").replace(b"\0", b" ").decode("utf-8", "replace")))
            except OSError:
                pass
    return out


def close_app_windows():
    """Close every window of the app's own Edge profile. Only one copy of the app runs, so on start (and when
    an update closes the app) such a window can only be a leftover talking to an app that is gone.
    Linux: the same for the app's own Chromium-family profile (a Firefox window is a tab of the user's own
    browser, so it is left alone)."""
    if hostos.LINUX:
        try:
            exe = next((shutil.which(n) for n in hostos.CHROMIUM_FAMILY if shutil.which(n)), None)
            pids = stale_window_pids(linux_processes(), hostos.window_profile_dir(exe)) if exe else []
            for pid in pids:
                os.kill(pid, 15)
            return pids
        except Exception:                                # noqa: BLE001  never stop the app from starting
            return []
    if os.name != "nt":
        return []
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command",
                            "Get-CimInstance Win32_Process | ? Name -eq 'msedge.exe' | "
                            "% { '' + $_.ProcessId + '|' + $_.CommandLine }"],
                           capture_output=True, text=True, timeout=20, creationflags=NO_WINDOW)
        procs = []
        for line in r.stdout.splitlines():
            pid, _, cl = line.partition("|")
            if pid.strip().isdigit():
                procs.append((int(pid), cl))
        pids = stale_window_pids(procs, window_profile())
        for pid in pids:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=10,
                           creationflags=NO_WINDOW)
        return pids
    except Exception:                                    # noqa: BLE001  never stop the app from starting
        return []


def open_fresh_window(url):
    close_app_windows()
    open_window(url)


def window_open_elsewhere():
    """Linux: whether the running copy's page asked it anything in the last 10 s (its window is open). There
    is no window handle to look for, as Windows has."""
    try:
        port, token = open(PORT_FILE).read().split()
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/window", headers={"X-Token": token})
        return json.loads(urllib.request.urlopen(req, timeout=2).read()).get("seen", 99) < 10
    except Exception:                                    # noqa: BLE001
        return False


def already_running(timeout=2):
    """The URL of the copy that is already serving, or None."""
    try:
        port, token = open(PORT_FILE).read().split()
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/state", headers={"X-Token": token})
        urllib.request.urlopen(req, timeout=timeout).read()
        return f"http://127.0.0.1:{port}/?t={token}"
    except Exception:
        return None


_MUTEX = None


def first_copy():
    """Only one copy runs per PC. Named mutexes close the gap where two quick double-clicks both find no
    ui.port yet; Windows frees them when the process ends, even after a crash. Global\\ covers every
    Windows session and both the new and the classic window (CDArchiveStation.ps1 takes the same one);
    Local\\CDArchiveStation.UI is what 0.6.8 to 0.7.4 took, so an older copy still counts."""
    global _MUTEX
    if hostos.LINUX:
        return hostos.take_single_instance_lock()
    if os.name != "nt":
        return True
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = ctypes.c_void_p
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    taken = False
    _MUTEX = []
    for name in ("Global\\CDArchiveStation", "Local\\CDArchiveStation.UI"):
        h = k32.CreateMutexW(None, False, name)
        if ctypes.get_last_error() in (183, 5):       # ERROR_ALREADY_EXISTS, or ACCESS_DENIED: an elevated copy owns it
            taken = True
        _MUTEX.append(h)
    return not taken and not other_copy_process()


def other_copy_process():
    """A copy from another install folder or from before 0.6.8 (no mutex): look for its process."""
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command",
                            "Get-CimInstance Win32_Process -Filter \"Name LIKE 'python%' OR Name LIKE 'powershell%'\" | "
                            "Where-Object { $_.CommandLine -match 'station_ui\\.py|CDArchiveStation\\.ps1' -and "
                            f"$_.ProcessId -ne {os.getpid()} -and $_.ProcessId -ne {os.getppid()} }} | "
                            "Select-Object -ExpandProperty ProcessId"],
                           capture_output=True, text=True, timeout=20, creationflags=0x08000000)
        return bool(r.stdout.strip())
    except Exception:                                    # noqa: BLE001  unknown = not running
        return False


def recover_stale_copy():
    """Recover an orphaned station process without interrupting active disc/movie workers."""
    if hostos.LINUX or os.name != "nt":
        return False
    global _MUTEX
    for handle in (_MUTEX or []):
        try:
            ctypes.WinDLL("kernel32", use_last_error=True).CloseHandle(ctypes.c_void_p(handle))
        except Exception:
            pass
    _MUTEX = []
    command = ("$all = @(Get-CimInstance Win32_Process); "
        "$workers = @($all | Where-Object { $_.Name -match '^(python|pythonw)\\.exe$' -and $_.CommandLine -match '(?i)(cdarchive|movies)\\.py' }); "
        "if ($workers.Count) { exit 3 }; "
        f"$targets = @($all | Where-Object {{ $_.ProcessId -ne {os.getpid()} -and ("
        "($_.Name -match '^(python|pythonw)\\.exe$' -and $_.CommandLine -match '(?i)station_ui\\.py') -or "
        "($_.Name -match '^powershell(\\.exe)?$' -and $_.CommandLine -match '(?i)CDArchiveStation\\.ps1')) }); "
        "if (-not $targets.Count) { exit 2 }; "
        "foreach ($p in $targets) { Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop }; exit 0")
    try:
        result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
            capture_output=True, text=True, timeout=20, creationflags=NO_WINDOW)
        return result.returncode == 0 and first_copy()
    except Exception:
        return False


def refuse_second_copy():
    """The owner's rule: a second launch does not load. Say so, then point at the open window."""
    if hostos.LINUX:
        hostos.error_box("CD Archive Station is already running",
                         "CD Archive Station is already running on this computer.\n\nOnly one copy can run at a time, "
                         "so this one will not start. Use the window that is already open.")
        return
    try:
        ctypes.WinDLL("user32").MessageBoxW(
            None, "CD Archive Station is already running on this PC.\n\nOnly one copy can run at a time, "
                  "so this one will not start. Use the window that is already open (it is brought to the front "
                  "when you press OK).", "CD Archive Station is already running", 0x10 | 0x10000)   # MB_ICONERROR | MB_SETFOREGROUND
    except Exception:                                    # noqa: BLE001
        pass


def find_app_window():
    """The open CD Archive Station window (an Edge app window titled like the page), or None."""
    if os.name != "nt":
        return None
    from ctypes import wintypes
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    found = []
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def visit(hwnd, _):
        if u32.IsWindowVisible(hwnd):
            n = u32.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                u32.GetWindowTextW(hwnd, buf, n + 1)
                cls = ctypes.create_unicode_buffer(64)
                u32.GetClassNameW(hwnd, cls, 64)
                if buf.value.startswith("CD Archive Station") and cls.value.startswith("Chrome_WidgetWin"):
                    found.append(hwnd)
                    return False
        return True
    u32.EnumWindows(proto(visit), 0)
    return found[0] if found else None


def show_existing(url):
    """Second launch: bring the open window to the front, or open one if it was closed (the first copy
    keeps serving for a minute after the window closes, and while a job or a share runs)."""
    if hostos.LINUX:
        return
    hwnd = find_app_window()
    if not hwnd:
        if url:
            open_window(url)
        return
    u32 = ctypes.WinDLL("user32")
    if u32.IsIconic(hwnd):
        u32.ShowWindow(hwnd, 9)          # SW_RESTORE
    u32.SetForegroundWindow(hwnd)


def refresh_redump():
    """Keep the redump list current (new discs are added every day): download it again when it is more
    than a week old. Quietly keeps the old list when offline."""
    try:
        import redump
        if not redump.needs_update():
            return
        name = redump.update()
        msg, lvl = f"redump list updated: {name}", "INFO"
    except Exception as e:      # noqa: BLE001  offline or the site is down: the old list still works
        msg, lvl = f"redump list not updated: {e}", "WARN"
    try:
        import cdarchive
        cdarchive.applog(msg, lvl)
    except Exception:           # noqa: BLE001
        pass


def main():
    if "--play" in sys.argv and hostos.LINUX:            # app-menu entry of a Wine game: no window, no server
        i = sys.argv.index("--play")
        args = sys.argv[i + 1:i + 3]
        if len(args) == 2 and args[1].isdigit() and not any(ch in args[0] for ch in "/\\") and not args[0].startswith("."):
            sys.exit(play_from_menu(args[0], args[1]))
        sys.exit(2)
    no_window = "--no-window" in sys.argv
    url = None
    if not first_copy():
        # Reuse a healthy server; recover only an orphaned UI process with no active workers.
        url = already_running()
        if not url:
            # A busy copy (a slow drive probe, a big library scan) can miss a 2-second answer. Give it more
            # time before treating it as orphaned: recover_stale_copy() force-stops the other copy.
            for _ in range(2):
                url = already_running(timeout=10)
                if url:
                    break
        if url:
            if not no_window:
                open_already = window_open_elsewhere() if hostos.LINUX else bool(find_app_window())
                if not open_already:
                    open_window(url)
                else:
                    refuse_second_copy()
                    show_existing("")
            print(url)
            return
        if not recover_stale_copy():
            if not no_window:
                refuse_second_copy()
                show_existing("")
            return
    try:
        os.makedirs(movies_root(), exist_ok=True)      # the library's movies folder (Movie Library page)
    except OSError:
        pass
    global SERVER, REQUIRE_ACTIVATION
    REQUIRE_ACTIVATION = True                            # an installed copy works only once this PC is activated
    import tools as _tools
    _tools.MIRROR = (activation.portal(cfg()), lambda: get_secret(activation.TOKEN_NAME))   # helpers: portal first
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    SERVER = srv
    port = srv.server_address[1]
    with open(PORT_FILE, "w") as f:
        f.write(f"{port} {TOKEN}")
    url = f"http://127.0.0.1:{port}/?t={TOKEN}"
    MOUNTED.get(wait=0)                                  # warm the slow answers while the window opens
    TOOLS_STATUS.get(wait=0)
    DRIVE.start()
    threading.Thread(target=command_watch, daemon=True).start()
    threading.Thread(target=refresh_redump, daemon=True).start()
    try:
        update_outcome()                                 # a failed in-app update says so after the reopen
    except Exception:                                    # noqa: BLE001  never stop the app from starting
        pass
    threading.Thread(target=update_watch, daemon=True, name="update-watch").start()
    threading.Thread(target=activation_watch, daemon=True, name="activation-watch").start()
    try:
        if not locked() and dlq().counts()["waiting"]:
            dl_kick()                                    # downloads queued before a restart carry on by themselves
    except Exception:                                    # noqa: BLE001  never stop the app from starting
        pass
    if os.path.exists(os.path.join(STATE, "network.json")):
        threading.Thread(target=_network, daemon=True).start()
    try:
        if not locked():
            resume_sharing()                             # sharing that was on before a restart comes back on
    except Exception:                                    # noqa: BLE001  never stop the app from starting
        pass
    if not no_window:
        refresh_shell_icons()                            # a new version may bring a new icon
    tray_started = start_tray() if not no_window else False
    if not no_window and not tray_started:
        def reaper():
            while not SHUTDOWN.is_set():
                time.sleep(10)
                if time.time() - LAST_PING[0] > 60 and not JOB.running() and not movie_busy() and not (SHARE and SHARE.active) \
                        and not network_busy() and not dl_busy():
                    SHUTDOWN.set()
                    srv.shutdown()
                    return
        threading.Thread(target=reaper, daemon=True).start()
    if not no_window:
        open_fresh_window(url)
    print(url, flush=True)
    try:
        srv.serve_forever()
    finally:
        SHUTDOWN.set()
        try:
            srv.server_close()
        finally:
            try:
                os.remove(PORT_FILE)
            except OSError:
                pass


if __name__ == "__main__":
    main()
