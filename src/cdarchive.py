"""CD archival workflow (CD Archive Station).

Subcommands:
  status                      drive/media status
  wait   [--timeout S]        wait until media is present
  inspect                     identify the inserted disc (JSON)
  image  --package P --disc N --title T [--kind K] [--notes ...] [--format auto|iso|bincue|zip] [--deep] [--force]
  salvage --package P --disc N --title T   copy every readable file (also automatic when an image is not clean)
  fill   --package P --disc N --file F --candidate PATH --source URL
  finish --package P [--expected N]
  set    --package P --title T --discs N [--mode standard|deep|raw]
                              guided multi-disc game: asks for each disc, reads and ejects it, closes the game
  report                      regenerate ARCHIVAL_REPORT.md
  eject
"""
import argparse, csv, ctypes, datetime as dt, hashlib, json, os, re, shutil
import subprocess, sys, threading, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hostos
import redump
import iso9660
import salvage
import cooked
import discset

CONFIG = os.path.join(hostos.STATE, "config.json")
_cfg = hostos.read_config(CONFIG)
DRIVE = _cfg.get("drive", hostos.default_drive())
REDUMPER = _cfg.get("redumper", (shutil.which("redumper") or "redumper") if hostos.LINUX else
                    r"C:\Tools\redumper\redumper-b779-windows-x64\bin\redumper.exe")


def ensure_redumper():
    """Linux: find redumper (own install or the app's copy), downloading the pinned release the first time."""
    global REDUMPER
    if hostos.LINUX and not os.path.exists(REDUMPER) and not shutil.which(REDUMPER):
        import tools
        print("Getting redumper (official release, checked against its SHA-256)…", flush=True)
        REDUMPER = tools.redumper()
    return REDUMPER
REDUMPER_VER = "redumper b779"
APP_VERSION = "0.28.0"


def library_root(c):
    """The archive folder that holds original, fixed, patched, files and the reports."""
    if c.get("library_root"):
        return c["library_root"]
    ar = (c.get("archive_root") or "").rstrip("\\/")
    if ar:
        return os.path.dirname(ar) if os.path.basename(ar).lower() in ("iso", "images", "original") else ar
    return hostos.default_library()


LIB = library_root(_cfg)
ROOT = os.path.join(LIB, "original")      # unaltered images, exactly as read from the disc
FIXED_ROOT = os.path.join(LIB, "fixed")   # only when a damaged file was repaired from another copy
PATCHED_ROOT = os.path.join(LIB, "patched")  # only when an official patch was applied
FILES_ROOT = os.path.join(LIB, "files")   # only when no image could be made
MUSIC_ROOT = os.path.join(LIB, "music")   # FLAC copies of a disc's music tracks (the image stays the original)
RETRIES = 20
INV = os.path.join(LIB, "INVENTORY.csv")
SESSION = os.path.join(LIB, "SESSION_LOG.md")
REPORT = os.path.join(LIB, "ARCHIVAL_REPORT.md")
APPLOG_DIR = os.path.join(LIB, "logs")
FIELDS = ["software_package", "title", "disc_number", "disc_kind", "volume_label",
          "volume_serial", "drive_letter", "image_filename", "image_format",
          "image_size_bytes", "sha256", "imaging_date", "verification_status",
          "read_errors", "retry_limit", "redump", "notes", "files_copy",
          "read_engine", "proven_sectors", "repaired_sectors", "impact", "copies"]


def now():
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def applog(msg, level="INFO"):
    """App log, one file per day in <library>/logs: every stage, warning and error, for troubleshooting."""
    try:
        os.makedirs(APPLOG_DIR, exist_ok=True)
        with open(os.path.join(APPLOG_DIR, f"cdas-{dt.date.today():%Y%m%d}.log"), "a", encoding="utf-8") as f:
            f.write(f"{now()} {level:5} {msg}\n")
    except OSError:
        pass


def log_session(msg):
    applog(msg, "EVENT")
    os.makedirs(LIB, exist_ok=True)
    new = not os.path.exists(SESSION)
    with open(SESSION, "a", encoding="utf-8") as f:
        if new:
            f.write("# Session Log\n\n> [!NOTE]\n> Every meaningful archival operation, newest at the bottom.\n\n"
                    "| Time | Event |\n|---|---|\n")
        f.write(f"| {now()} | {msg.replace('|', '/')} |\n")


def ps(cmd, timeout=45):
    """Run PowerShell; a hung CD drive can block WMI forever, so never wait longer than timeout.
    Linux has no PowerShell: every caller treats "" as "unknown" (Linux code paths don't call it)."""
    if not hostos.WINDOWS:
        return ""
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd],
                           capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return ""
    return r.stdout.strip()


def _nt_device(letter):
    """'E:' -> '\\Device\\CdRom1' (Windows object name used in the cdrom event messages)."""
    try:
        buf = ctypes.create_unicode_buffer(512)
        if ctypes.windll.kernel32.QueryDosDeviceW(letter.rstrip("\\"), buf, 512):
            return buf.value
    except Exception:
        pass
    return ""


def drive_errors(minutes=5):
    """Windows 'controller error on CdRom' events (cdrom, ID 11) in the last N minutes.
    A burst of these means the drive is timing out and being reset: overheating, a dirty lens,
    or a disc it cannot read. Imaging through it produces stuck reads and bad sectors."""
    dev = _nt_device(DRIVE)   # only count errors of the drive we image with, e.g. \Device\CdRom1
    flt = f" | ? {{ $_.Message -like '*{dev}.*' }}" if dev else ""
    out = ps("(Get-WinEvent -FilterHashtable @{LogName='System'; ProviderName='cdrom'; Id=11; "
             f"StartTime=(Get-Date).AddMinutes(-{int(minutes)})}} -EA 0{flt} | Measure-Object).Count", timeout=30)
    try:
        return int(out)
    except ValueError:
        return 0


DRIVE_ERR_LIMIT = 3      # controller errors in 5 minutes before imaging is refused



def run_bounded(cmd, timeout):
    """Run a program, giving up after timeout seconds. Returns its exit code, or None when it had to be left
    behind: a program stuck inside a CD drive's driver can't be ended even by a forced kill, and waiting for it
    (as subprocess.run does after its own timeout) would hang this command too."""
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError:
        return 1
    try:
        return p.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            p.kill()
        except OSError:
            pass
        try:
            return p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            return None


def call_bounded(fn, timeout):
    """fn() in a helper thread; None if it hasn't returned after timeout seconds (a driver call on a drive that
    stopped answering never returns: the thread is left behind, the app carries on)."""
    box = []
    t = threading.Thread(target=lambda: box.append(fn()), daemon=True)
    t.start()
    t.join(timeout)
    return box[0] if box else None


def media_present():
    if not hostos.WINDOWS:
        return tray_state() == "ready" or volume_info() is not None
    out = ps(f"(Get-CimInstance Win32_CDROMDrive | ? Drive -eq '{DRIVE}').MediaLoaded")
    return out.lower() == "true"


def volume_info():
    if not hostos.WINDOWS:
        return hostos.linux_volume_info(DRIVE)
    name = ctypes.create_unicode_buffer(261)
    fs = ctypes.create_unicode_buffer(261)
    serial = ctypes.c_ulong()
    ok = ctypes.windll.kernel32.GetVolumeInformationW(
        DRIVE + "\\", name, 261, ctypes.byref(serial), None, None, fs, 261)
    if not ok:
        return None
    return {"label": name.value, "filesystem": fs.value,
            "serial": f"{serial.value >> 16:04X}-{serial.value & 0xFFFF:04X}"}


AWAKE_COMMANDS = {"image", "standard", "deep", "refine", "salvage", "fill", "repair", "patch", "extract"}


def _kernel32():
    return getattr(getattr(ctypes, "windll", None), "kernel32", None)


def keep_awake():
    """Ask Windows not to sleep while this process runs a disc job (it cannot stop a closed lid or a
    sleep the owner chooses). Windows drops the request by itself when the process ends. Linux: a systemd
    inhibitor lock that ends with this process."""
    k = _kernel32()
    if not k:
        return hostos.inhibit_sleep() if hostos.LINUX else False
    try:
        return bool(k.SetThreadExecutionState(0x80000000 | 0x00000001))   # ES_CONTINUOUS | ES_SYSTEM_REQUIRED
    except Exception:
        return False


def cmd_status(a):
    if not hostos.WINDOWS:
        print(json.dumps({"Drive": DRIVE, "Name": hostos.linux_drive_name(DRIVE), "MediaLoaded": media_present()}))
        print(json.dumps(volume_info()))
        return
    info = ps(f"Get-CimInstance Win32_CDROMDrive | ? Drive -eq '{DRIVE}' | "
              "select Drive,Name,MfrAssignedRevisionLevel,MediaLoaded,MediaType | ConvertTo-Json")
    print(info)
    print(json.dumps(volume_info()))


def cmd_wait(a):
    end = time.time() + a.timeout
    while time.time() < end:
        if media_present() and volume_info():
            print("MEDIA_READY", json.dumps(volume_info()))
            return
        time.sleep(3)
    print("NO_MEDIA")


def read_text(p, n=4000):
    try:
        with open(p, "rb") as f:
            return f.read(n).decode("latin-1", "replace")
    except Exception as e:
        return f"<unreadable: {e}>"


def tray_state():
    try:
        import scsi
        return scsi.tray_state(DRIVE)
    except Exception:
        return None


NO_MEDIA_TEXT = {
    "open": "the drive's tray is open: push it in until it clicks, then try again",
    "empty": "no disc in the drive",
    "starting": "the disc is still starting up: wait a few seconds and try again",
}


def saved_status(ddir, pkg, disc):
    try:
        return json.load(open(os.path.join(ddir, "read_result.json"), encoding="utf-8")).get("status", "")
    except (OSError, ValueError):
        r = next((r for r in rows() if r["software_package"] == pkg and str(r["disc_number"]) == str(disc)), None)
        return (r or {}).get("verification_status", "")


def already_saved_text(pkg, disc, status):
    st = f" ({status})" if status else ""
    return (f"Disc {int(disc)} of {pkg} is already saved{st}. Nothing was overwritten. To read it again, "
            f"delete that disc in the Library first; to save this disc as another number, change Disc #.")


KNOWN_FILE = (os.path.join(hostos.STATE, "known_discs.json") if hostos.LINUX else
              os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "CDArchiveStation", "known_discs.json"))


def _known():
    try:
        return json.load(open(KNOWN_FILE, encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def remember_disc(label, serial, title, pkg):
    """Discs read before keep their title, even after the library is emptied or moved (kept outside it)."""
    if not label or not title:
        return
    k = _known()
    k[f"{label}|{serial}"] = {"title": title, "package": pkg, "label": label, "serial": serial, "when": now()}
    try:
        os.makedirs(os.path.dirname(KNOWN_FILE), exist_ok=True)
        json.dump(k, open(KNOWN_FILE, "w", encoding="utf-8"), indent=1)
    except OSError:
        pass


def _distinctive(label):
    return len(label or "") >= 6 and not re.fullmatch(r"(?:CD|DIS[CK]|VOL|GAME|INSTALL|SETUP)?[ _-]*\d*", label, re.I)


def known_disc(label, serial):
    """(title, folder) of a disc read before: same label and serial, or a distinctive label alone."""
    k = _known()
    hit = k.get(f"{label}|{serial}")
    if not hit and _distinctive(label):
        same = [v for v in k.values() if (v.get("label") or "").lower() == label.lower()]
        hit = max(same, key=lambda v: v.get("when", "")) if same else None
    return (hit["title"], hit.get("package") or norm(hit["title"])) if hit else None


_TITLE_FILLER = {"the", "and", "for", "disc", "disk", "edition", "version", "game", "games", "collection", "of"}


def plausible_by_size(names, tracks, evidence):
    """Size twins: a one-track data disc matched only by its length can be a home-made CD-R of the same size
    (Games Disc 1 came up as a Russian farm game). Keep such a match only when the disc itself (label, folder and
    file names, program names) contains a word of the game's title. Several tracks make the layout specific enough."""
    if tracks != 1:
        return list(names)
    hay = " ".join(re.sub(r"[^a-z0-9]", "", e.lower()) for e in evidence if e)
    keep = []
    for n in names:
        words = [w for w in re.findall(r"[a-z0-9]+", redump.clean_title(n).lower()) if w not in _TITLE_FILLER]
        words = [w for w in words if len(w) >= 4] or [w for w in words if len(w) >= 3]
        if any(w in hay for w in words):
            keep.append(n)
    return keep


def choose_title(known, redump_names, program, label):
    """Real title, best source first; the CD label only when nothing else knows the game."""
    if known:
        return known[0], "earlier read"
    names = {redump.clean_title(n) for n in (redump_names or [])}
    if len(names) == 1:
        return names.pop(), "redump.org"
    if program:
        return tidy_title(program), "game program"
    return strip_disc_suffix((label or "").replace("_", " ")).title(), "CD label"


_DISC_SUFFIX = re.compile(r"[ _-]*\(?(?:(?<![A-Za-z])(?:dis[ck]|cd)[ _-]?|(?<=[A-Za-z]{3})d)\d+\)?$", re.I)


def strip_disc_suffix(text):
    """'Games Disk 3' -> 'Games', 'dungeon seiged2' -> 'dungeon seige' (a burner's "d2"): a CD label that only says which disc it is must not name its own game, or every
    disc of a set lands in a game of its own (Games Disk 1, 2 and 3 came up as three games)."""
    t = (text or "").strip()
    return _DISC_SUFFIX.sub("", t).strip(" _-") or t


def disc_layout():
    """(first track size in bytes, number of tracks) from the drive's table of contents, or None."""
    try:
        import scsi
        with scsi.Drive(DRIVE) as d:
            toc = d.toc()
        tr = [t for t in toc if t["n"] != 0xAA]
        lead = next(t["lba"] for t in toc if t["n"] == 0xAA)
        end = tr[1]["lba"] if len(tr) > 1 else lead
        return (end - tr[0]["lba"]) * 2352, len(tr)
    except Exception:
        return None


def tidy_title(t):
    """GAME.EXE often says MAFIA or HALF-LIFE: make all-capital names readable, keep short acronyms (GTA, III)."""
    t = t.strip()
    if t and t.upper() == t and re.search(r"[A-Z]", t):
        t = re.sub(r"[A-Z0-9]+", lambda m: m.group(0).capitalize() if len(m.group(0)) > 3 else m.group(0), t)
    return t


def _label_stem(label):
    return strip_disc_suffix(label or "").strip(" _-").lower()


def label_disc_number(label):
    """Disc number a CD label gives: 'GAME_CD2', 'Disc 3', 'dungeon seiged2' (a burner's d2)."""
    m = (re.search(r"(?:DIS[CK]|CD)[ _-]?(\d{1,2})\b", label or "", re.I)
         or re.search(r"(?<=[A-Za-z]{3})d(\d{1,2})$", (label or "").strip(), re.I))
    return int(m.group(1)) if m else None


def images_on_disc(top):
    """Disc images stored as files on the disc ('FLT-DS2.iso (646692864)' in the top-level listing): their
    redump.org twins by size (one data track of the same length). Returns [(file, sectors, [names])]."""
    out = []
    for e in top:
        m = re.fullmatch(r"(.+\.iso) \((\d+)\)", e, re.I)
        if m and int(m.group(2)) % 2048 == 0:
            n = int(m.group(2)) // 2048
            try:
                names = redump.candidates([n * 2352])
            except Exception:
                names = []
            out.append((m.group(1), n, names))
    return out


def pick_package(sug, label, rs):
    """(title, folder name) for the disc in the drive. Disc 2 of a game goes where disc 1 went: same label apart
    from the CD number, or the same name in other letter case."""
    good = [r for r in rs if r.get("verification_status") != "FAILED"]
    stem = _label_stem(label)
    if stem:
        for r in good:
            if (r.get("volume_label") or "").lower() != (label or "").lower() and _label_stem(r.get("volume_label")) == stem:
                return r["title"] or r["software_package"], r["software_package"]
    title = tidy_title(strip_disc_suffix(sug))
    pkg = norm(title)
    for r in good:
        if r["software_package"].lower() == pkg.lower() or norm(strip_disc_suffix(r["software_package"])).lower() == pkg.lower():
            return r["title"] or r["software_package"], r["software_package"]
    return title, pkg


INSPECT_SECONDS = 8      # a scratched folder makes the drive retry ~10 s per read: answer with what was found by then


def drive_root():
    """Folder that shows the disc's files: E:\\ on Windows; on Linux where the desktop mounted it (mounted
    now through udisks when it isn't yet)."""
    if not hostos.WINDOWS:
        mp = hostos.disc_root(DRIVE)
        if not mp:
            raise RuntimeError(f"the disc in {DRIVE} is not mounted and udisks could not mount it")
        return mp
    return DRIVE + "\\"


def _scan_disc(root, out):
    """Fill out with the disc's top level, docs, file count/size and programs. Runs in a worker thread, because
    one read of a scratched folder can block for a long time and Identify must still answer."""
    for e in sorted(os.listdir(root)):
        p = os.path.join(root, e)
        out["top"].append(e + ("/" if os.path.isdir(p) else f" ({os.path.getsize(p)})"))
        if re.search(r"(autorun\.inf|readme|read\.me|\.nfo|setup\.ini|install.*\.txt|\.diz)$", e, re.I) and os.path.isfile(p):
            out["docs"][e] = read_text(p, 3000)
    base = root.rstrip("\\/").count(os.sep)
    for d, _, files in os.walk(root):
        for fn in files:
            out["files"] += 1
            try:
                out["bytes"] += os.path.getsize(os.path.join(d, fn))
            except OSError:
                pass
            if fn.lower().endswith(".exe") and d.rstrip("\\/").count(os.sep) - base <= 1:
                out["exes"].append(os.path.join(d, fn))
    out["done"] = True


def cmd_inspect(a):
    vi = volume_info()
    if not vi:
        print(json.dumps({"error": NO_MEDIA_TEXT.get(tray_state(), "no readable media")}))
        return
    import threading
    scan = {"top": [], "docs": {}, "files": 0, "bytes": 0, "exes": [], "done": False}
    t0 = time.time()
    th = threading.Thread(target=lambda: _scan_disc(drive_root(), scan), daemon=True)
    th.start()
    th.join(INSPECT_SECONDS)
    partial = not scan["done"]
    if partial:
        applog(f"identify: the disc {vi['label']} is slow to read (scratches?); answered after {INSPECT_SECONDS:.0f} s "
               f"with {scan['files']} files listed", "WARN")
    top, docs, exes = list(scan["top"]), dict(scan["docs"]), list(scan["exes"])
    total_files, total_bytes = scan["files"], scan["bytes"]
    ver = ""
    if exes and not hostos.WINDOWS:
        ver = "\n".join(" | ".join([x] + [hostos.pe_version_info(x).get(k, "") for k in
                                           ("ProductName", "CompanyName", "FileDescription", "ProductVersion")])
                        for x in exes[:25])
    elif exes:
        lst = ",".join("'" + x.replace("'", "''") + "'" for x in exes[:25])
        ver = ps(f"@({lst}) | % {{ $v=(Get-Item -LiteralPath $_).VersionInfo; "
                 "'{0} | {1} | {2} | {3} | {4}' -f $_,$v.ProductName,$v.CompanyName,$v.FileDescription,$v.ProductVersion }",
                 timeout=max(5, INSPECT_SECONDS * 2 - (time.time() - t0)))
    sug = ""                                         # from the game's own setup files or program
    for name, txt in docs.items():
        m = re.search(r"AppName\s*=\s*(.+)", txt) or re.search(r"header\s*=\s*(.+?)(?: Installation| Setup)?\s*$", txt, re.M | re.I)
        if m:
            sug = m.group(1).strip()
            break
    if not sug:
        for line in ver.splitlines():
            parts = [p.strip() for p in line.split("|")]
            if len(parts) > 1 and parts[1] and not re.search(r"InstallShield|Macromedia|Setup|Application|Microsoft", parts[1], re.I):
                sug = parts[1]
                break
    lay = disc_layout()
    try:
        by_size = redump.by_layout(*lay) if lay else []
    except Exception:
        by_size = []
    nested_imgs = images_on_disc(top) if len(top) <= 4 else []
    if nested_imgs and not by_size:
        # a burned CD holding GAME.ISO: the image is the disc that counts; look it up by its own size
        by_size = sorted({g for _, _, names in nested_imgs for g in names})
        lay = (1, 1)
    if by_size and lay:
        evidence = [vi["label"]] + top + list(docs) + list(docs.values()) + ver.splitlines() + [os.path.basename(x) for x in exes]
        kept = plausible_by_size(by_size, lay[1], evidence)
        if len(kept) < len(by_size):
            applog("identify: same size as " + ", ".join(g for g in by_size if g not in kept)
                   + " on redump, but nothing on the disc names that game: not used as the title")
        by_size = kept
    sug, source = choose_title(known_disc(vi["label"], vi["serial"]), by_size, sug, vi["label"])
    title0 = sug
    sug, pkg = pick_package(sug, vi["label"], rows())
    if sug != title0:
        source = "game already in the library"
    existing = [int(r["disc_number"]) for r in rows() if r["software_package"] == pkg and r["verification_status"] != "FAILED"]
    hint = label_disc_number(vi["label"])
    if hint is None and by_size:
        nums = {int(x) for g in by_size for x in re.findall(r"\(Dis[ck]o? (\d+)\)", g)}
        hint = nums.pop() if len(nums) == 1 else None
    try:
        words = [w for w in re.findall(r"[a-z0-9]+", sug.lower()) if len(w) > 2] or [sug.lower()]
        red = [g for g in redump.load()[0] if all(w in g.lower() for w in words)][:8]
    except Exception:
        red = []
    red = by_size[:4] + [g for g in red if g not in by_size]
    print(json.dumps({"suggested_title": sug, "suggested_package": pkg, "title_source": source, "partial": partial,
                      "redump_candidates": red[:8],
                      "label_disc_hint": hint,
                      "disc_images": [{"file": f, "sectors": n, "redump": names[:6]} for f, n, names in nested_imgs],
                      "next_disc": (max(existing) + 1) if existing else 1,
                      "volume": vi, "top_level": top, "file_count": total_files,
                      "content_bytes": total_bytes, "exe_versioninfo": ver.splitlines(),
                      "docs": docs}, indent=1))


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(8 << 20), b""):
            h.update(b)
    return h.hexdigest().upper()


def parse_cue(cue):
    tracks = []
    for line in open(cue, encoding="utf-8", errors="replace"):
        m = re.match(r"\s*TRACK\s+(\d+)\s+(\S+)", line)
        if m:
            tracks.append(m.group(2))
    return tracks


def bin_to_iso(bin_path, iso_path, mode):
    off = 16 if mode == "MODE1/2352" else 24
    with open(bin_path, "rb") as fi, open(iso_path, "xb") as fo:
        while True:
            s = fi.read(2352)
            if len(s) < 2352:
                break
            fo.write(s[off:off + 2048])


def device_hash(length):
    """Independent second read of the data track through Windows (cooked 2048-byte sectors)."""
    h = hashlib.sha256()
    got = 0
    with open(hostos.raw_path(DRIVE), "rb", buffering=0) as f:
        while got < length:
            n = min(64 * 2048, length - got)
            try:
                b = f.read(n)
            except OSError:
                if n > 2048:  # retry the tail sector by sector to find the readable end
                    b = b""
                    for _ in range(n // 2048):
                        try:
                            c = f.read(2048)
                        except OSError:
                            c = b""
                        if not c:
                            break
                        b += c
                else:
                    b = b""
            if not b:
                break
            h.update(b)
            got += len(b)
    return h.hexdigest().upper(), got


def prefix_hash(path, length):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        left = length
        while left:
            b = f.read(min(8 << 20, left))
            if not b:
                break
            h.update(b)
            left -= len(b)
    return h.hexdigest().upper()


def preflight(seconds=12, mb=24):
    """Drive health check before imaging: controller-error history plus a timed read.
    Catches a stuck, slow or overheating drive before a 12-minute dump turns into 12 hours."""
    import threading
    errs = drive_errors(5)
    box = {}
    t = threading.Thread(target=lambda: box.update(_preflight_read(seconds, mb)), daemon=True)
    t.start()
    t.join(seconds + 45)
    if t.is_alive():   # the read itself never returned: the drive is hung
        return {"ok": False, "mbps": 0.0, "hung": True, "ctrl_errors_5min": errs,
                "error": "drive did not answer a read for over a minute"}
    r = box
    r["ctrl_errors_5min"] = errs
    if errs >= DRIVE_ERR_LIMIT:
        r["ok"] = False
        r["hot"] = True
    return r


def _preflight_read(seconds, mb):
    got = 0
    try:
        with open(hostos.raw_path(DRIVE), "rb", buffering=0) as f:
            f.read(64 * 2048)  # spin-up, not timed
            t0 = time.time()
            while got < mb * 1048576 and time.time() - t0 < seconds:
                b = f.read(32 * 2048)
                if not b:
                    break
                got += len(b)
    except OSError as e:
        if got == 0:  # no readable data track (e.g. pure audio CD): cannot test this way, do not block
            return {"ok": True, "mbps": None, "note": f"cooked read not possible ({e}); health check skipped"}
        return {"ok": False, "mbps": 0.0, "error": str(e)}
    dt_ = max(time.time() - t0, 0.001)
    mbps = got / 1048576 / dt_
    hogs = ps("Get-Counter '\\Process(*)\\% Processor Time' -EA 0 | % CounterSamples | "
              "? { $_.InstanceName -notmatch '^(_total|idle|system)$' -and $_.CookedValue -gt 50 } | "
              "% { $_.InstanceName + '=' + [int]$_.CookedValue }")
    return {"ok": mbps >= 0.5, "mbps": round(mbps, 2), "read_mb": round(got / 1048576, 1),
            "cpu_hogs": [h for h in hogs.splitlines() if h.strip()]}


def write_wav(bin_path, wav_path):
    """Raw CD audio (44.1 kHz, 16-bit, stereo, little endian) with a WAV header. Samples are untouched."""
    import struct
    n = os.path.getsize(bin_path)
    with open(bin_path, "rb") as fi, open(wav_path, "xb") as fo:
        fo.write(b"RIFF" + struct.pack("<I", 36 + n) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 2, 44100, 176400, 4, 16)
                 + b"data" + struct.pack("<I", n))
        for b in iter(lambda: fi.read(8 << 20), b""):
            fo.write(b)


def multi_hash(path):
    import zlib
    c, m5, s1, s2 = 0, hashlib.md5(), hashlib.sha1(), hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(8 << 20), b""):
            c = zlib.crc32(b, c); m5.update(b); s1.update(b); s2.update(b)
    return {"size": os.path.getsize(path), "crc32": f"{c & 0xffffffff:08x}", "md5": m5.hexdigest(),
            "sha1": s1.hexdigest(), "sha256": s2.hexdigest()}


def write_hash_manifest(ddir, base, files, title):
    """redump-style per-file hashes (size/CRC32/MD5/SHA-1/SHA-256) plus a clrmamepro .dat for ROM managers."""
    hs = {os.path.basename(f): multi_hash(f) for f in files}
    with open(os.path.join(ddir, base + ".hashes.txt"), "w", encoding="utf-8") as fo:
        fo.write(f"# {title}  ({now()})\n# file | size | crc32 | md5 | sha1 | sha256\n")
        for n, h in hs.items():
            fo.write(f"{n} | {h['size']} | {h['crc32']} | {h['md5']} | {h['sha1']} | {h['sha256']}\n")
    esc = lambda x: x.replace("&", "&amp;").replace("<", "&lt;").replace('"', "&quot;")
    with open(os.path.join(ddir, base + ".dat"), "w", encoding="utf-8") as fo:
        fo.write('<?xml version="1.0"?>\n<datafile>\n <header><name>CD Archive Station</name></header>\n'
                 f' <game name="{esc(base)}">\n  <description>{esc(title)}</description>\n')
        for n, h in hs.items():
            fo.write(f'  <rom name="{esc(n)}" size="{h["size"]}" crc="{h["crc32"]}" md5="{h["md5"]}" sha1="{h["sha1"]}"/>\n')
        fo.write(" </game>\n</datafile>\n")
    return hs


def write_submission(ddir, base, title, r, hs, status, vi):
    """<base>.submission.json: what a redump.info submission asks for (drive, offset, per-track hashes,
    CUE, PVD block and volume dates, copy protection), so the dump can be added to or checked against
    the database later without the disc."""
    iso = os.path.join(ddir, base + ".iso")
    vol = None
    if os.path.exists(iso):
        try:
            with iso9660.Image(iso) as img:
                vol = iso9660.volume_facts(img)
        except Exception as e:
            applog(f"{base}: volume facts not read ({e})", "WARN")
    dv = r.get("drive", {})
    cue = next((n for n in hs if n.lower().endswith(".cue")), "")
    tracks = [{"name": n, **{k: h[k] for k in ("size", "crc32", "md5", "sha1")}}
              for n, h in hs.items() if n.lower().endswith(".bin")]
    cue_text = ""
    if cue and os.path.exists(os.path.join(ddir, cue)):
        cue_text = open(os.path.join(ddir, cue), encoding="utf-8", errors="replace").read()
    prot = r.get("protection") or {}
    out = {"common": {"title": title, "system": "IBM PC compatible", "media": "CD-ROM",
                      "volume_label": vi.get("label", ""), "volume_serial": vi.get("serial", ""),
                      "redump_match": r.get("redump_game", "")},
           "dumping": {"program": f"CD Archive Station {APP_VERSION}", "date": now(),
                       "drive": f"{dv.get('vendor', '')} {dv.get('product', '')}".strip(),
                       "firmware": dv.get("firmware", ""), "read_offset": r.get("read_offset_samples"),
                       "c2_pointers": bool(dv.get("c2_pointers")), "error_count": r.get("bad_sectors", 0)},
           "tracks": tracks, "cue": {"name": cue, "text": cue_text},
           "volume": vol or {}, "copy_protection": prot.get("name", ""),
           "copy_protection_physical": bool(prot.get("dpm")), "status": status}
    mbz = r.get("musicbrainz") or {}
    if mbz.get("disc_id"):
        out["common"]["musicbrainz_disc_id"] = mbz["disc_id"]
        if mbz.get("found"):
            top = mbz["releases"][0]
            out["common"]["musicbrainz"] = {k: top.get(k) for k in ("mbid", "title", "artist", "date", "country", "barcode", "url")}
    ps = r.get("protection_scan") or {}
    if ps.get("scanned"):
        out["copy_protection_scan"] = {"program": "BinaryObjectScanner", "protections": ps.get("protections", []),
                                       "other": ps.get("other", []), "files": ps.get("files", {})}
        if ps.get("protections") and not out["copy_protection"]:
            out["copy_protection"] = ", ".join(ps["protections"])
    dm = r.get("disc_meta") or {}
    if dm:
        out["common"]["barcode_mcn"] = dm.get("mcn", "")
        out["common"]["isrc"] = dm.get("isrc", {})
        out["common"]["sessions"] = dm.get("sessions", 1)
        if dm.get("cd_text"):
            out["common"]["cd_text"] = dm["cd_text"]
    if r.get("music_check"):
        mc = r["music_check"]
        out["dumping"]["accuraterip"] = {"result": mc.get("summary"), "url": mc.get("accuraterip_url"),
                                         "tracks": [{k: t.get(k) for k in ("n", "ar_v1", "ar_v2", "ctdb")} for t in mc.get("tracks", [])]}
    path = os.path.join(ddir, base + ".submission.json")
    with open(path, "w", encoding="utf-8") as fo:
        json.dump(out, fo, indent=1)
    try:
        write_submission_text(ddir, base, out)
    except Exception as e:                       # noqa: BLE001
        applog(f"{base}: submission text not written ({e})", "WARN")
    return path


def write_submission_text(ddir, base, out):
    """<base>.submissionInfo.txt in the section layout redump.org's submission form and MPF use, so a disc
    redump.org lacks can be submitted (from a drive redump accepts) by copy and paste."""
    c, d, v = out["common"], out["dumping"], out.get("volume") or {}
    tracks = out.get("tracks", [])
    dat = "\n".join(f'<rom name="{t["name"]}" size="{t["size"]}" crc="{t["crc32"]}" md5="{t["md5"]}" sha1="{t["sha1"]}" />'
                    for t in tracks)
    L = ["Common Disc Info:",
         f"\tTitle: {c.get('title', '')}", f"\tSystem: {c.get('system', '')}", f"\tMedia Type: {c.get('media', '')}",
         "\tCategory: Games", "\tRegion: ", "\tLanguages: ",
         "\tDisc Serial: ", f"\tBarcode: {c.get('barcode_mcn', '')}",
         f"\tVolume Label: {c.get('volume_label', '')}",
         "", "Version and Editions:", "\tVersion: ", "\tEdition: ",
         "", "Extras:", "\tPrimary Volume Descriptor (PVD):\n\n" + (v.get("pvd_hex", "") if isinstance(v, dict) else "") + "\n",
         "", "Copy Protection:", f"\tProtection: {out.get('copy_protection', '') or 'None found'}",
         "", "Dumping Info:", f"\tDumping Program: {d.get('program', '')}", f"\tDate: {d.get('date', '')}",
         f"\tDrive: {d.get('drive', '')}", f"\tFirmware: {d.get('firmware', '')}",
         f"\tRead offset (samples): {d.get('read_offset') if d.get('read_offset') is not None else 'unknown'}",
         f"\tErrors: {d.get('error_count', 0)}",
         "", "Tracks and Write Offsets:", f"\tDAT:\n\n{dat}\n", "\tCuesheet:\n", out.get("cue", {}).get("text", "").strip(),
         ""]
    if c.get("musicbrainz_disc_id"):
        L += ["MusicBrainz:", f"\tDisc ID: {c['musicbrainz_disc_id']}"]
        if c.get("musicbrainz"):
            L.append(f"\tRelease: {c['musicbrainz'].get('url', '')}")
        L.append("")
    ar = d.get("accuraterip")
    if ar:
        L += ["AccurateRip / CTDB:", f"\t{ar.get('result', '')}", ""]
    L += [f"Redump match: {c.get('redump_match') or 'none'} · status {out.get('status', '')}",
          "Note: redump.org accepts new dumps only from drives on its list (see the drive report card in Settings)."]
    with open(os.path.join(ddir, base + ".submissionInfo.txt"), "w", encoding="utf-8", newline="\r\n") as fo:
        fo.write("\n".join(L) + "\n")


def protection_scan(ddir, base, iso, r):
    """Copy-protection scan of the saved ISO with BinaryObjectScanner (protscan.py). Never fails a read."""
    if not _cfg.get("protection_scan", True) or not iso or not os.path.exists(iso):
        return None
    import protscan
    import tools
    stage(base, "Looking for copy protection in the saved image (BinaryObjectScanner)")
    try:
        exe = tools.protectionscan()
    except Exception as e:                       # noqa: BLE001  offline, no download for this computer, ...
        res = {"scanned": False, "note": f"copy-protection scan not run: {e}"}
    else:
        res = protscan.scan(iso, exe, progress=lambda m: stage(base, m))
    try:
        with open(os.path.join(ddir, "protection_scan.json"), "w", encoding="utf-8") as fo:
            json.dump({**res, "date": now()}, fo, indent=1)
    except OSError:
        pass
    r["protection_scan"] = res
    applog(f"{base}: {res['note']}")
    return res


def make_recovery(ddir, base, r=None):
    """PAR2 recovery files for the files in the disc's .hashes.txt (recovery.py). Never fails a read."""
    import recovery
    import tools
    pct = int(_cfg.get("recovery_percent", recovery.DEFAULT_PERCENT))
    if pct <= 0:
        return None
    stage(base, f"Making recovery files ({pct} %) so damage on disk can be repaired later")
    try:
        res = recovery.create(ddir, base, tools.par2(), pct)
    except Exception as e:                       # noqa: BLE001
        res = {"made": False, "note": f"recovery files not made: {e}"}
    if r is not None:
        r["recovery"] = res
    applog(f"{base}: {res['note']}", "INFO" if res.get("made") else "WARN")
    return res


def make_chd(ddir, base, r=None, force=False):
    """Compact CHD copy next to the master, kept only once proven identical (chdcopy.py). Off unless the
    'chd_copy' setting is on (or force). Never fails a read."""
    if not (force or _cfg.get("chd_copy", False)):
        return None
    import chdcopy
    import tools
    try:
        res = chdcopy.make(ddir, base, tools.chdman(), progress=lambda m: stage(base, m))
    except Exception as e:                       # noqa: BLE001  no chdman for this computer, offline, ...
        res = {"made": False, "note": f"compact copy not made: {e}"}
    if r is not None:
        r["chd"] = res
    applog(f"{base}: {res['note']}", "INFO" if res.get("made") else "WARN")
    return res


def make_zip(zip_path, files):
    import zipfile
    with zipfile.ZipFile(zip_path, "x", zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as z:
        for f in files:
            z.write(f, os.path.basename(f))
    with zipfile.ZipFile(zip_path) as z:
        bad = z.testzip()  # re-reads every member and checks its CRC
    return bad is None


def _tree(root):
    """['\\DIR\\FILE.EXT|size', ...] of every file under root, sorted (names upper-case, Windows style)."""
    out = []
    for d, _, files in os.walk(root):
        for fn in files:
            p = os.path.join(d, fn)
            try:
                size = os.path.getsize(p)
            except OSError:
                continue
            out.append(os.sep + os.path.relpath(p, root).replace(os.sep, "\\").upper() + "|" + str(size))
    return sorted(out)


def compare_trees(disc, image):
    """{'ok', 'summary'} for two sorted file lists (names and sizes), worded like the Windows mount test."""
    a, b = collections_counter(disc), collections_counter(image)
    diff = sum(((a - b) + (b - a)).values())
    files, img = len(disc), len(image)
    ok = diff == 0 and files == img and files > 0
    return {"ok": ok, "summary": (f"mount test passed: all {files} files present with identical sizes" if ok
                                  else f"mount test found {diff} differences ({files} on disc, {img} in image)")}


def collections_counter(items):
    import collections
    return collections.Counter(items)


def mount_test_linux(iso):
    """Linux: mount the ISO read-only through udisks (no root) and compare it with the disc like Windows does.
    Without udisks, compare the file sizes the image's own file system lists with the disc's files."""
    try:
        disc = _tree(drive_root())
    except Exception as e:                       # noqa: BLE001  shown as "could not run"
        return {"ok": False, "summary": f"mount test could not run: {e}"}
    try:
        loop, mp = hostos.loop_mount(iso)
        try:
            return compare_trees(disc, _tree(mp))
        finally:
            hostos.loop_unmount(loop)
    except Exception as e:                       # noqa: BLE001  fall back to the image's own file list
        import iso9660
        with iso9660.Image(iso) as img:
            sizes = sorted(str(f["size"]) for f in iso9660.walk(img) if not f["dir"])
        r = compare_trees(sorted(x.rsplit("|", 1)[1] for x in disc), sizes)
        r["summary"] += f" (sizes only: {e})"
        return r


def _image_tree(iso):
    """The image's own ISO 9660 file list, in _tree's form (long names where the disc has them)."""
    import iso9660
    with iso9660.Image(iso) as img:
        return sorted(f["path"].upper() + "|" + str(f["size"]) for f in iso9660.walk(img, names="best") if not f["dir"])


def mount_test_own_list(iso, why):
    """Compare the disc's files with the file list the app reads from the image itself, for images Windows
    mounts without reading them (Forsaken disc 1: an ISO 9660 tree spread over two data tracks). Names and
    sizes first; if only the way names are written differs, the sizes alone."""
    try:
        disc = _tree(DRIVE + os.sep)
        image = _image_tree(iso)
    except Exception as e:                       # noqa: BLE001  shown as "could not run"
        return {"ok": False, "summary": f"mount test could not run: {why}, and reading it ourselves failed: {e}"}
    r = compare_trees(disc, image)
    if not r["ok"]:
        sizes = compare_trees(sorted(x.rsplit("|", 1)[1] for x in disc), sorted(x.rsplit("|", 1)[1] for x in image))
        if sizes["ok"]:
            r = sizes
            why += "; names written differently, sizes only"
    r["summary"] += f" ({why}; the image's own file list was compared)"
    return r


def mount_test(iso):
    """Mount the ISO in Windows and compare its whole file tree (names and sizes) with the disc in the drive."""
    if not hostos.WINDOWS:
        return mount_test_linux(iso)
    script = (
        f"$i='{iso}'; try {{ $m=Mount-DiskImage -ImagePath $i -PassThru -EA Stop; Start-Sleep 2; "
        "$v=($m | Get-Volume); $l=$v.DriveLetter; if (-not $l) { throw 'the mounted image got no drive letter' }; "
        "if (-not $v.FileSystem) { throw 'NOFS' }; "
        f"function T($r){{ Get-ChildItem \"$r\" -Recurse -Force -File -EA 0 | % {{ $_.FullName.Substring($r.Length).ToUpper() + '|' + $_.Length }} | Sort-Object }}; "
        f"$a=T '{DRIVE}\\'; $b=T ($l + ':\\'); "
        "$d=Compare-Object $a $b; \"FILES=$($a.Count) IMAGE=$($b.Count) DIFF=$(@($d).Count)\"; $d | select -First 5 | % { $_.SideIndicator + $_.InputObject } "
        "} catch { 'ERROR ' + $_.Exception.Message } finally { Dismount-DiskImage -ImagePath $i -EA 0 | Out-Null }")
    # listing every file of a slow or scratched disc can take minutes; a killed PowerShell would leave the
    # image mounted (and its folder locked), so dismount it again here whatever happened
    out = ps(script, timeout=900)
    ps(f"Dismount-DiskImage -ImagePath '{iso}' -EA 0 | Out-Null", timeout=60)
    m = re.search(r"FILES=(\d+) IMAGE=(\d+) DIFF=(\d+)", out)
    if not m and "ERROR NOFS" in out:
        return mount_test_own_list(iso, "Windows could not read the image's file system")
    if not m:
        return {"ok": False, "summary": "mount test could not run: " + (out.strip()[:200] or "no output from PowerShell")}
    files, img, diff = (int(x) for x in m.groups())
    ok = diff == 0 and files == img and files > 0
    return {"ok": ok, "summary": (f"mount test passed: all {files} files present with identical sizes" if ok
                                  else f"mount test found {diff} differences ({files} on disc, {img} in image)")}


def parse_errors(text):
    errs = {}
    for k in ("SCSI", "C2", "Q"):
        vals = [int(x) for x in re.findall(rf"\b{k}s?(?: errors)?:\s*(\d+)", text)]
        errs[k] = max(vals) if vals else None
    return errs


def norm(s):
    return re.sub(r"_+", "_", re.sub(r"[^A-Za-z0-9]+", "_", s)).strip("_")


def cmd_image(a):
    pkg = norm(a.package)
    nn = f"{a.disc:02d}"
    base = f"{pkg}_Disc_{nn}"
    pdir = os.path.join(ROOT, pkg)
    ddir = os.path.join(pdir, f"Disc_{nn}")
    if os.path.isdir(ddir) and any(f.startswith(base + ".") for f in os.listdir(ddir)):
        print("EXISTS: " + already_saved_text(pkg, a.disc, saved_status(ddir, pkg, a.disc)))
        print(read_text(os.path.join(ddir, "metadata.txt")))
        sys.exit(3)
    if not media_present():
        print("NO_MEDIA")
        sys.exit(2)
    vi = volume_info() or {"label": "", "serial": "", "filesystem": ""}
    stage(base, "Drive health check: test read")
    pf = preflight()
    hog = f"; busy processes: {', '.join(pf.get('cpu_hogs', []))}" if pf.get("cpu_hogs") else ""
    print(f"PREFLIGHT {json.dumps(pf)}", flush=True)
    if not pf["ok"] and not getattr(a, "force", False) and (pf.get("hot") or pf.get("hung")):
        why = ("drive is not answering (hung)" if pf.get("hung")
               else f"drive logged {pf['ctrl_errors_5min']} controller errors in 5 minutes")
        stage(base, f"STOPPED: {why}")
        log_session(f"PREFLIGHT FAILED {pkg} disc {nn}: {why}")
        print(f"DRIVE_HOT {why}; likely overheating or a dirty lens. Eject, let it cool 15-20 minutes "
              "(full shut down if it is hung), then retry.")
        sys.exit(5)
    if not pf["ok"] and not getattr(a, "force", False):
        stage(base, f"STOPPED: drive reads only {pf['mbps']} MB/s{hog}")
        log_session(f"PREFLIGHT FAILED {pkg} disc {nn}: {pf['mbps']} MB/s{hog}")
        print(f"DRIVE_SLOW {pf['mbps']} MB/s{hog}. Clean the disc, stop heavy programs or restart, then retry (or use --force).")
        sys.exit(4)
    os.makedirs(ddir, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    work = os.path.join(ddir, f"_work_{stamp}")
    os.makedirs(work)
    log_session(f"START imaging {pkg} disc {nn} (label {vi['label']}, serial {vi['serial']})")
    ensure_redumper()
    cmd = [REDUMPER, "disc", f"--drive={DRIVE}", f"--image-path={work}",
           f"--image-name={base}", f"--retries={RETRIES}", "--overread-leadout"]
    t0 = time.time()
    with open(os.path.join(ddir, "imaging.log"), "a", encoding="utf-8") as lf:
        lf.write(f"=== {now()} {' '.join(cmd)}\n")
        lf.flush()
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, errors="replace")
        wd = _start_drive_watchdog(p)
        out = []
        last_pct = None
        last_prog = ""
        prog = os.path.join(LIB, ".progress")
        for line in p.stdout:
            if "\r" in line:
                line = line.split("\r")[-1]
            m = re.search(r"\[\s*(\d+)%\]", line)
            if m:
                last_prog = line
                try:
                    with open(prog, "w", encoding="utf-8") as pf:
                        pf.write(f"{base}|{line.strip()}")
                except OSError:
                    pass
                if m.group(1) == last_pct:
                    continue
                last_pct = m.group(1)
            lf.write(line)
            lf.flush()
            out.append(line)
        rc = p.wait()
        wd["stop"] = True
        if wd["peak"] >= DRIVE_ERR_LIMIT:
            lf.write(f"=== drive watchdog: up to {wd['peak']} controller errors per 5 min during the read\n")
            a.notes = ((a.notes + "; ") if a.notes else "") + \
                f"drive reported up to {wd['peak']} controller errors / 5 min during the read (possible overheating)"
        if last_prog:
            lf.write(last_prog)
            out.append(last_prog)
        lf.write(f"=== exit code {rc}, {int(time.time() - t0)}s\n")
    text = "".join(out)
    row = finalize(a, pkg, base, ddir, work, stamp, vi, rc, text, t0)
    if row["verification_status"] in ("FAILED", "PARTIAL") and not getattr(a, "no_salvage", False) and media_present():
        # no usable image at all: keep every file the drive can still read, so the content survives
        run_salvage(a, pkg, a.disc, row)


def files_dest(pkg, disc):
    return os.path.join(FILES_ROOT, pkg, f"Disc_{disc:02d}")


def run_salvage(a, pkg, disc, row=None):
    base = f"{pkg}_Disc_{disc:02d}"
    dest = files_dest(pkg, disc)
    log_session(f"START file copy {pkg} disc {disc:02d} -> {dest}")
    def prog(i, n, rel, pct):
        stage(base, f"Copying files {pct}%: file {i} of {n}  {rel}")
    s = salvage.salvage(drive_root(), dest, a.title, progress=prog, log=lambda m: log_session(f"{pkg} disc {disc:02d}: {m}"))
    txt = (f"{s['ok'] + s['recovered_online']} of {s['files']} files complete"
           + (f", {s['incomplete']} incomplete ({s['missing_bytes']:,} bytes unreadable)" if s["incomplete"] else "")
           + (f", {s['folder_errors']} unreadable folder(s)" if s["folder_errors"] else "")
           + f" -> {dest}")
    if row is None:
        row = next((r for r in rows() if r["software_package"] == pkg and str(r["disc_number"]) == str(disc)), None)
    if row is None:
        vi = volume_info() or {"label": "", "serial": "", "filesystem": ""}
        row = {k: "" for k in FIELDS}
        row.update({"software_package": pkg, "title": a.title, "disc_number": disc, "disc_kind": getattr(a, "kind", ""),
                    "volume_label": vi["label"], "volume_serial": vi["serial"], "drive_letter": DRIVE,
                    "imaging_date": now(), "verification_status": "FILES_ONLY", "notes": getattr(a, "notes", "")})
    row["files_copy"] = txt
    append_inventory(row)
    update_pkg_md(pkg, row["title"] or a.title)
    log_session(f"END file copy {pkg} disc {disc:02d}: {txt}")
    cmd_report(None)
    stage(base, "Files copied: " + ("all complete" if s["complete"] else f"{s['incomplete']} incomplete"))
    print("SALVAGE", json.dumps({**s, "dest": dest, "summary": txt}), flush=True)
    return s


def clear_interrupted(ddir, base, pkg, disc):
    """Image files of a read that never finished (no read_result.json, no metadata.txt, no inventory row:
    the app was closed or the read was stopped) are incomplete by definition. Remove them so the disc can be
    read again; the old read log is kept under a new name. Returns the removed file names."""
    try:
        names = os.listdir(ddir)
    except OSError:
        return []
    mine = [f for f in names if f.startswith(base + ".") or f.startswith(base + " (")]
    if not mine or "read_result.json" in names or "metadata.txt" in names:
        return []
    if any(r.get("software_package") == pkg and str(r.get("disc_number")) == str(disc) for r in rows()):
        return []
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for f in mine:
        os.remove(os.path.join(ddir, f))
    if "read_log.jsonl" in names:
        os.replace(os.path.join(ddir, "read_log.jsonl"), os.path.join(ddir, f"read_log.interrupted-{stamp}.jsonl"))
    applog(f"{base}: removed {len(mine)} file(s) left by a read that did not finish: {', '.join(mine)}", "WARN")
    return sorted(mine)


def drive_read_offset():
    """This drive's read offset from AccurateRip's list (cached by the app's drive report card), or None."""
    try:
        import drivecard
        import scsi
        table = drivecard.load_offsets(hostos.STATE)
        with scsi.Drive(DRIVE) as d:
            inq = d.inquiry()
        hit = drivecard.lookup_offset(table, inq.get("vendor", ""), inq.get("product", ""))
        return hit[0] if hit else None
    except Exception as e:                       # noqa: BLE001  no table yet or the drive won't say: no offset
        applog(f"drive read offset not known ({e!r})", "INFO")
        return None


def disc_meta(r):
    """Facts only the drive can tell, kept with the image because a BIN/CUE cannot hold them: the Media Catalog
    Number (barcode), each music track's ISRC, CD-Text titles, and how many sessions the disc has. Plain
    MMC commands, so any drive answers them; a drive that refuses just leaves them out."""
    import scsi
    meta = {}
    try:
        with scsi.Drive(DRIVE) as d:
            meta["sessions"] = d.sessions()
            mcn = d.mcn()
            if mcn:
                meta["mcn"] = mcn
            isrc = {}
            for t in r.get("toc") or []:
                if t["n"] != 0xAA and not t["data"]:
                    v = d.isrc(t["n"])
                    if v:
                        isrc[str(t["n"])] = v
            if isrc:
                meta["isrc"] = isrc
            txt = scsi.parse_cd_text(d.cd_text())
            if txt["album"] or txt["tracks"]:
                meta["cd_text"] = txt
    except Exception as e:                       # noqa: BLE001
        applog(f"disc facts (catalog number, ISRC, CD-Text) not read: {e!r}", "INFO")
    if meta:
        r["disc_meta"] = meta
        if meta.get("sessions", 1) > 1:
            r.setdefault("notes", []).append(
                f"the disc has {meta['sessions']} sessions (multisession / CD-Extra): check the image holds every "
                "session's tracks; a later session's files may be missing from a copy made by a drive that hides them")
    return meta


def write_disc_meta_cue(ddir, base, meta):
    """Put the catalog number and ISRCs into the CUE the way redump.org's CUEs carry them (CATALOG, ISRC lines), so
    burners and players see them. Only adds lines; the tracks and indexes stay exactly as written. CD-Text stays in
    the report and the proof file."""
    cue = os.path.join(ddir, base + ".cue")
    if not meta or not os.path.exists(cue):
        return
    lines = open(cue, encoding="utf-8").read().splitlines()
    out = []
    if meta.get("mcn"):
        out.append(f"CATALOG {meta['mcn']}")
    for ln in lines:
        out.append(ln)
        m = re.match(r"\s*TRACK\s+(\d+)\s+", ln)
        if m:
            n = int(m.group(1))
            if (meta.get("isrc") or {}).get(str(n)):
                out.append(f"    ISRC {meta['isrc'][str(n)]}")
    if out != lines:
        with open(cue, "w", encoding="utf-8", newline="\r\n") as fo:
            fo.write("\n".join(out) + "\n")


def music_check(ddir, base, r, align):
    """AccurateRip + CUETools database proof for the music tracks of a read (audioverify.py). On a fresh read
    (align=True) whose music redump.org didn't offset-correct, the read offset is found from AccurateRip, or the
    drive's known offset is used, and the music files are corrected before they are hashed. Never fails a read."""
    import audioverify
    import tools
    toc = r.get("toc") or []
    if not any(not t["data"] for t in toc if t["n"] != 0xAA):
        return None
    if "read_offset_samples" in r:               # redump.org already found and applied the offset
        align = False
    try:
        parts = audioverify.parts_from_cue(os.path.join(ddir, base + ".cue"), toc)
        off = drive_read_offset() if align else None
        mc = audioverify.check(toc, parts, lambda u: tools._get(u, 30), drive_offset=off, align=align,
                               progress=lambda m: stage(base, m))
    except Exception as e:                       # noqa: BLE001
        applog(f"{base}: music track check failed: {e!r}", "WARN")
        return None
    try:
        with open(os.path.join(ddir, "music_check.json"), "w", encoding="utf-8") as fo:
            json.dump({**mc, "date": now()}, fo, indent=1)
    except OSError:
        pass
    if mc.get("realigned"):
        r["read_offset_samples"] = mc["realigned"]
        r["read_offset_source"] = mc["offset_source"]
        r["notes"] = [n for n in r.get("notes", []) if not n.startswith("music tracks are not offset-corrected")]
        r.pop("track_sha1", None)                # the music files changed; the hash list is written after this
    r["music_check"] = mc
    applog(f"{base}: {mc.get('summary')}")
    return mc


def music_identity(ddir, base, r):
    """MusicBrainz disc ID + album / artist / track names (musicbrainz.py) for a disc with music tracks.
    Writes musicbrainz.json; never fails a read."""
    toc = r.get("toc") or []
    if not any(not t["data"] for t in toc if t["n"] != 0xAA) or not _cfg.get("musicbrainz", True):
        return None
    import musicbrainz
    import tools
    stage(base, "Looking the disc up in MusicBrainz")
    try:
        mb = musicbrainz.lookup(toc, lambda u: tools._get(u, 30))
    except Exception as e:                       # noqa: BLE001
        mb = {"found": False, "releases": [], "note": f"MusicBrainz lookup failed ({e})"}
    try:
        with open(os.path.join(ddir, "musicbrainz.json"), "w", encoding="utf-8") as fo:
            json.dump({**mb, "date": now()}, fo, indent=1)
    except OSError:
        pass
    r["musicbrainz"] = mb
    applog(f"{base}: {mb['note']}")
    return mb


def cmd_health(a):
    """Library health check: every saved file against the checksums written when it was read (fixity.py).
    --repair: damaged discs that have recovery files (recovery.py) are repaired, then the library is checked again."""
    import fixity
    roots = [ROOT, FIXED_ROOT, PATCHED_ROOT, os.path.join(LIB, "movies")]
    res = fixity.check(roots, progress=lambda m: stage("library", m), quick=a.quick)
    repaired, unrepaired = [], []
    if getattr(a, "repair", False) and any(not x["ok"] for x in res["discs"]):
        import recovery
        import tools
        try:
            exe = tools.par2()
        except Exception as e:                   # noqa: BLE001
            exe = None
            applog(f"repair from recovery files not possible: {e}", "WARN")
        for x in [x for x in res["discs"] if not x["ok"]]:
            d = os.path.join(LIB, x["dir"])
            if not exe or not recovery.has(d):
                unrepaired.append(x["dir"])
                continue
            stage("library", f"Repairing {x['dir']} from its recovery files")
            rr = recovery.repair(d, exe)
            log_session(f"RECOVERY REPAIR {x['dir']}: {rr['note']}")
            (repaired if rr["state"] in ("repaired", "ok") else unrepaired).append(x["dir"])
        if repaired:
            res = fixity.check(roots, progress=lambda m: stage("library", m), quick=a.quick)
    res = fixity.save(LIB, res)
    try:
        for x in recheck_standard_reads():
            stage("library", f"Status rechecked: {x}")
    except Exception as e:                       # noqa: BLE001  the health check result still counts
        applog(f"recheck of standard reads failed: {e!r}", "WARN")
    c = res["counts"]
    fine = "every file has its saved size (contents not read)" if a.quick else "every file unchanged"
    txt = (f"{res['checked']} disc folder(s) checked: " + (fine if not res["damaged"] else
           f"{res['damaged']} damaged ({c['changed']} changed, {c['size']} different size, {c['missing']} missing, "
           f"{c['unreadable']} could not be checked): see LIBRARY_HEALTH.md"))
    if res["incomplete"]:
        txt += f"; {res['incomplete']} not proven complete (parts of the disc could not be read or proven)"
    if res["record_damaged"]:
        txt += f"; {res['record_damaged']} with a damaged record of the read"
    if repaired:
        txt += f"; repaired from recovery files: {', '.join(repaired)}"
    log_session("HEALTH " + txt)
    applog(txt, "WARN" if res["damaged"] else "INFO")
    stage("library", txt)
    print("RESULT", json.dumps({"summary": txt, "damaged": res["damaged"], "checked": res["checked"],
                                "repaired": repaired, "not_repaired": unrepaired}), flush=True)


def cmd_vault(a):
    """Off-site vault on another disk (vault.py): copy (new and changed files, each proven after writing),
    verify (re-read every vault file) or restore (copy a few back and compare)."""
    import vault

    def gb(n):
        return f"{n / 1024 ** 3:,.1f} GB"

    def say(d):
        if d.get("stage") in ("copy", "verify") and d.get("total"):
            pct = int(100 * d["done"] / d["total"]) if d["total"] else 100
            word = "Copying to the vault" if d["stage"] == "copy" else "Checking the vault"
            stage("vault", f"{word}: {pct}% ({gb(d['done'])} of {gb(d['total'])}, file {d['n']} of {d['of']}) "
                           f"{d.get('file', '')}"[:300])

    try:
        if a.op == "copy":
            import protrecord
            try:
                protrecord.write(LIB)                # the vault carries which discs are protected, and how
            except OSError as e:
                applog(f"protection report not written: {e}", "WARN")
            stage("vault", "Looking at what is new or changed since the last copy")
            r = vault.copy(LIB, a.to, progress=say)
            bad = r["errors"]
            txt = (f"Vault copy {'stopped' if r['stopped'] else 'finished'}: {r['copied']} file(s) copied and proven "
                   f"({gb(r['bytes'])}), {r['unchanged']} already in the vault")
            if bad:
                txt += f"; {len(bad)} problem(s): " + " | ".join(bad[:5])
            if r["only_in_vault"]:
                txt += f"; {len(r['only_in_vault'])} file(s) no longer in the library are kept in the vault"
            if not bad and not r["stopped"]:
                txt += ". Safe to unplug the vault disk."
        elif a.op == "verify":
            r = vault.verify(a.to, progress=say)
            bad = r["bad"] + r["missing"]
            txt = (f"Vault check: {r['checked']} file(s) read back, " + ("every one matches its SHA-256" if not bad else
                   f"{len(r['bad'])} changed and {len(r['missing'])} missing ({', '.join(bad[:5])}): run Copy to vault "
                   "to replace them from the library"))
        else:
            stage("vault", "Restore test: copying files back from the vault and comparing them")
            r = vault.restore_test(a.to, os.path.join(LIB, ".vault-restore-test"), count=a.count)
            bad = r["failed"]
            txt = (f"Restore test: {r['tested']} file(s) copied back from the vault, " +
                   ("all identical" if not bad else f"{len(bad)} did not match: {', '.join(bad[:5])}"))
    except vault.VaultError as e:
        stage("vault", str(e))
        print("ERROR", e, flush=True)
        print("RESULT", json.dumps({"summary": str(e), "ok": False}), flush=True)
        sys.exit(2)
    log_session("VAULT " + txt)
    applog(txt, "WARN" if bad else "INFO")
    stage("vault", txt)
    print(txt, flush=True)
    print("RESULT", json.dumps({"summary": txt, "ok": not bad}), flush=True)
    if bad:
        sys.exit(1)


def cmd_recovery(a):
    """Make recovery files for discs saved before 0.10 (or again, after a change): one disc, or --all discs that
    have none yet."""
    import recovery
    if a.all:
        dirs = sorted(os.path.dirname(m) for root in (ROOT, FIXED_ROOT, PATCHED_ROOT) if os.path.isdir(root)
                      for m in __import__("fixity").manifests(root))
        dirs = [d for d in dirs if not recovery.has(d)]
    else:
        if not a.package or not a.disc:
            print("ERROR give --package and --disc, or --all")
            sys.exit(2)
        dirs = [os.path.join(ROOT, norm(a.package), f"Disc_{a.disc:02d}")]
    made = 0
    for d in dirs:
        man = sorted(f for f in os.listdir(d) if f.endswith(".hashes.txt")) if os.path.isdir(d) else []
        if not man:
            print(f"skipped {d}: no checksum list")
            continue
        base = man[0][:-len(".hashes.txt")]
        rv = make_recovery(d, base)
        made += bool(rv and rv.get("made"))
        print(f"{os.path.relpath(d, LIB)}: {rv['note'] if rv else 'recovery files are turned off in Settings'}", flush=True)
    txt = f"recovery files made for {made} of {len(dirs)} disc folder(s)"
    stage("library", txt)
    print("RESULT", json.dumps({"summary": txt, "made": made, "folders": len(dirs)}), flush=True)


def cmd_chd(a):
    """Make compact CHD copies: one disc, or --all saved discs that have none yet."""
    import chdcopy
    if a.all:
        dirs = sorted(os.path.dirname(m) for m in __import__("fixity").manifests(ROOT)) if os.path.isdir(ROOT) else []
    else:
        if not a.package or not a.disc:
            print("ERROR give --package and --disc, or --all")
            sys.exit(2)
        dirs = [os.path.join(ROOT, norm(a.package), f"Disc_{a.disc:02d}")]
    made = 0
    for d in dirs:
        cues = sorted(f for f in os.listdir(d) if f.endswith(".cue")) if os.path.isdir(d) else []
        if not cues:
            print(f"skipped {d}: no cue sheet")
            continue
        base = cues[0][:-4]
        if a.all and chdcopy.has(d, base):
            continue
        rv = make_chd(d, base, force=True)
        made += bool(rv.get("made"))
        print(f"{os.path.relpath(d, LIB)}: {rv['note']}", flush=True)
    txt = f"compact copies made for {made} of {len(dirs)} disc folder(s)"
    stage("library", txt)
    print("RESULT", json.dumps({"summary": txt, "made": made, "folders": len(dirs)}), flush=True)


def cmd_music(a):
    """Save the music tracks of a saved disc as FLAC files (musicflac.py), each proven identical to the disc.
    Names come from MusicBrainz when the disc is known there; the read offset AccurateRip found is applied when
    the saved files aren't offset-corrected yet."""
    import musicflac
    import audioverify
    import tools
    pkg = norm(a.package)
    nn = f"{a.disc:02d}"
    base = f"{pkg}_Disc_{nn}"
    ddir = os.path.join(ROOT, pkg, f"Disc_{nn}")
    r = None
    for name in ("read_result.json", "standard_read.json"):
        try:
            r = json.load(open(os.path.join(ddir, name), encoding="utf-8"))
            break
        except (OSError, ValueError):
            continue
    if not r or not r.get("toc"):
        print("ERROR this disc has no saved track list (read it with version 0.6 or later)")
        sys.exit(6)
    toc = r["toc"]
    parts = audioverify.parts_from_cue(os.path.join(ddir, base + ".cue"), toc)
    if not parts:
        print("ERROR this disc has no music tracks saved as their own files")
        sys.exit(6)

    def load(name):
        try:
            return json.load(open(os.path.join(ddir, name), encoding="utf-8"))
        except (OSError, ValueError):
            return None
    mc = load("music_check.json") or {}
    shift = 0 if (mc.get("realigned") or "read_offset_samples" in r) else int(mc.get("shift") or 0)
    ar = {t["n"]: (f"AccurateRip confidence {t['accuraterip']}" if t.get("accuraterip") else
                   f"CTDB confidence {t['ctdb_match']}" if t.get("ctdb_match") else
                   "not in AccurateRip or CTDB" if t.get("accuraterip") is None and t.get("ctdb_match") is None else
                   "does not match AccurateRip/CTDB")
          for t in mc.get("tracks") or [] if isinstance(t, dict) and "n" in t} or None
    mb = load("musicbrainz.json")
    row = next((x for x in rows() if x.get("software_package") == pkg), {})
    title = str(row.get("title") or r.get("title") or pkg.replace("_", " ")).strip()
    out = os.path.join(MUSIC_ROOT, pkg, f"Disc_{nn}")
    ff = tools.ffmpeg(log=lambda m: stage(base, m))
    res = musicflac.export(ff, toc, parts, out, album=title, source=base, shift=shift, mb=mb, accuraterip=ar,
                           progress=lambda m: stage(base, m))
    log_session(f"MUSIC FLAC {pkg} disc {nn}: {res['note']}")
    stage(base, res["note"])
    print("RESULT", json.dumps({"summary": res["note"], "ok": res["ok"], "folder": out,
                                "tracks": len(res["tracks"])}), flush=True)
    if not res["ok"]:
        sys.exit(7)


def cmd_musiccheck(a):
    """Check the music tracks of a saved disc against AccurateRip and the CUETools database. The saved files are
    not changed (they are the original); the result says at which read offset they would match."""
    pkg = norm(a.package)
    nn = f"{a.disc:02d}"
    base = f"{pkg}_Disc_{nn}"
    ddir = os.path.join(ROOT, pkg, f"Disc_{nn}")
    r = None
    for name in ("read_result.json", "standard_read.json"):
        try:
            r = json.load(open(os.path.join(ddir, name), encoding="utf-8"))
            break
        except (OSError, ValueError):
            continue
    if not r or not r.get("toc"):
        print("ERROR this disc has no saved track list (read it with version 0.6 or later)")
        sys.exit(6)
    mc = music_check(ddir, base, r, align=False)
    music_identity(ddir, base, r)
    if not mc:
        print("ERROR this disc has no music tracks to check")
        sys.exit(6)
    log_session(f"MUSIC CHECK {pkg} disc {nn}: {mc['summary']}")
    stage(base, mc["summary"])
    print("RESULT", json.dumps(mc), flush=True)


def cmd_standard(a):
    """Image with standard reads (ISO + WAV tracks + CUE) for drives that cannot do raw reads."""
    pkg = norm(a.package)
    nn = f"{a.disc:02d}"
    base = f"{pkg}_Disc_{nn}"
    ddir = os.path.join(ROOT, pkg, f"Disc_{nn}")
    os.makedirs(ddir, exist_ok=True)
    clear_interrupted(ddir, base, pkg, a.disc)
    if any(f.startswith(base + ".") for f in os.listdir(ddir)):
        print("EXISTS: " + already_saved_text(pkg, a.disc, saved_status(ddir, pkg, a.disc)))
        sys.exit(3)
    if not media_present():
        print("NO_MEDIA")
        sys.exit(2)
    vi = volume_info() or {"label": "", "serial": "", "filesystem": ""}
    log_session(f"START standard-read imaging {pkg} disc {nn} (label {vi['label']}, serial {vi['serial']})")
    t0 = time.time()
    def find_game(sizes):
        c = redump.candidates(sizes)
        if not c:
            return None
        return c[0], redump.load()[0][c[0]]
    cooked.MAP_FILE = os.path.join(LIB, ".readmap.json")
    try:
        r = cooked.image(DRIVE, ddir, base, progress=lambda m: stage(base, m), passes=2, find_game=find_game)
    except Exception as e:
        import traceback
        applog(f"{base}: standard read failed: {e!r}\n{traceback.format_exc()}", "ERROR")
        msg = str(e) if isinstance(e, cooked.UnsupportedDisc) else f"standard read failed: {e}"
        log_session(f"FAILED standard-read imaging {pkg} disc {nn}: {msg}")
        stage(base, f"Stopped: {msg}")
        print(f"ERROR {msg}", flush=True)
        sys.exit(6)
    mc = music_check(ddir, base, r, align=True)
    mb = music_identity(ddir, base, r)
    write_disc_meta_cue(ddir, base, disc_meta(r))
    stage(base, "Hashing and checking the image")
    hs = write_hash_manifest(ddir, base, r["files"], a.title)
    iso = r.get("iso")
    import iso9660
    bad = sorted({b for t in r["tracks"] if t["kind"] == "data" for b in t.get("bad_lbas", [])}
                 | {b for t in r["tracks"] if t["kind"] == "data" for b in t.get("differ_lbas", [])})
    imp = {"files": [], "outside": 0}
    if bad and iso:
        try:
            imp = iso9660.impact(iso, bad)
        except Exception as e:                   # noqa: BLE001  the verdict then says nothing about files
            imp = {"files": [], "outside": len(bad), "error": str(e)}
    r["impact"] = imp
    r["nested"], r["nested_notes"] = nested_check(base, iso, bad)
    stage(base, "Mount test: comparing the ISO's files with the disc")
    mt = mount_test(iso) if iso else {"ok": True, "summary": "no data track"}
    mt_ok = mt["ok"] or "could not run" in mt["summary"]
    per = r.get("redump_tracks") or []
    exact = bool(per) and all(per)
    clean = r["verified"] and mt_ok
    data_ok = all(not t["bad_count"] and t["passes_agree"] for t in r["tracks"] if t["kind"] == "data")
    if not (clean or exact) and mc and mc.get("all_matched") and data_ok and mt_ok:
        clean = True                             # music proven bit-exact by AccurateRip/CTDB, data read twice the same
    status = standard_status(r, imp, mt_ok, clean or exact,
                                                bool(mc and mc.get("all_matched"))) if iso else ("VERIFIED" if (clean or exact)
                                                                         else "COMPLETED_WITH_ERRORS")
    ntr = len([t for t in r["toc"] if t["n"] != 0xAA])
    verdict = ""
    if bad and iso and "error" not in imp:
        verdict = _verdict({"bad_sectors": len(bad), "tracks": r["tracks"]}, imp)
        r["verdict"] = verdict
    rec = sum(t.get("recovered", 0) for t in r["tracks"])
    notes = ([verdict] if verdict else []) + r["nested_notes"] + ([f"{rec} sector(s) unreadable in one pass were read in another and kept"] if rec else []) + ["drive cannot do raw/scrambled reads: imaged with standard reads; raw Mode 1 sectors rebuilt "
             "(sync/header/EDC/ECC) and audio read as one stream",
             "; ".join(f"{t['n'] if isinstance(t['n'], str) else 'data track %02d' % t['n']}: " + ("first read proven exact by redump.org (second pass skipped)" if t.get("proven_by_redump")
                       else f"read {t.get('passes_read', 2)}x, " + ("passes identical" if t["passes_agree"] else f"passes DIFFER in {t.get('differ_count', '?')} sector(s)")) for t in r["tracks"]),
             mt["summary"]]
    if r.get("redump_game"):
        notes.append(f"redump.org '{r['redump_game']}': {sum(per)}/{len(per)} tracks match exactly"
                     + (f" (drive read offset {r.get('read_offset_samples', 0):+d} samples)" if ntr > 1 else ""))
    else:
        notes.append("not in the redump.org database (no exact-copy proof possible; two-pass check only)")
    if mc:
        notes.append(mc["summary"])
    if mb and mb.get("found"):
        notes.append(mb["note"])
    if r["bad_sectors"]:
        notes.append(f"{r['bad_sectors']} unreadable sector(s) zero-filled")
    notes += r.get("notes", [])
    if a.notes:
        notes.append(a.notes)
    ps = protection_scan(ddir, base, iso, r)
    if ps:
        notes.append(ps["note"])
    for extra in (make_recovery(ddir, base, r), make_chd(ddir, base, r)):
        if extra:
            notes.append(extra["note"])
    with open(os.path.join(ddir, "standard_read.json"), "w", encoding="utf-8") as fo:
        json.dump({**{k: v for k, v in r.items() if k != "files"}, "status": status, "mount_test": mt["summary"]},
                  fo, indent=1, default=str)
    try:
        write_submission(ddir, base, a.title, r, hs, status, vi)
    except Exception as e:
        applog(f"{base}: submission file not written ({e})", "WARN")
    row = {k: "" for k in FIELDS}
    row.update({"software_package": pkg, "title": a.title, "disc_number": a.disc, "disc_kind": a.kind,
                "volume_label": vi["label"], "volume_serial": vi["serial"], "drive_letter": DRIVE,
                "image_filename": os.path.basename(r["files"][0]), "image_format": "BIN/CUE (rebuilt)" + (" + ISO" if iso else ""),
                "image_size_bytes": sum(os.path.getsize(f) for f in r["files"]),
                "sha256": hs[os.path.basename(iso)]["sha256"] if iso else "", "imaging_date": now(),
                "verification_status": status, "read_errors": r["bad_sectors"], "retry_limit": cooked.TRIES,
                "redump": (f"{r['redump_game']}: {sum(per)}/{len(per)} tracks" if r.get("redump_game") else "no match"), "notes": "; ".join(notes)})
    old = next((x for x in rows() if x["software_package"] == pkg and str(x["disc_number"]) == str(a.disc)), None)
    if old and old.get("files_copy"):
        row["files_copy"] = old["files_copy"]
    append_inventory(row)
    update_pkg_md(pkg, a.title)
    log_session(f"END standard-read imaging {pkg} disc {nn}: {status}, {r['bad_sectors']} bad sectors, "
                f"{int(time.time() - t0)} s")
    cmd_report(None)
    stage(base, f"Finished: {status}")
    print("RESULT", json.dumps({**row, "dir": ddir, "redump_tracks": per, "mount": mt["summary"]}, default=str), flush=True)

def cmd_refine(a):
    """Read only the damaged sectors of a saved deep read again (cleaned disc, or another drive) and update
    the image, its hashes, report, submission file and library row."""
    import deepread
    pkg = norm(a.package)
    nn = f"{a.disc:02d}"
    base = f"{pkg}_Disc_{nn}"
    ddir = os.path.join(ROOT, pkg, f"Disc_{nn}")
    try:
        res = json.load(open(os.path.join(ddir, "read_result.json"), encoding="utf-8"))
    except (OSError, ValueError):
        print("ERROR this disc has no deep read result to work from")
        sys.exit(6)
    if not str(res.get("engine", "")).startswith("deep") or not os.path.exists(os.path.join(ddir, f"{base} (Track 01).bin")):
        print("ERROR only a disc saved by the deep read can have its damaged sectors tried again")
        sys.exit(6)
    old = next((x for x in rows() if x["software_package"] == pkg and str(x["disc_number"]) == str(a.disc)), None) or {}
    vi = volume_info() or {"label": "", "serial": "", "filesystem": ""}
    if old.get("volume_serial") and vi.get("serial") and old["volume_serial"] != vi["serial"]:
        print(f"ERROR the disc in the drive ({vi.get('label') or 'no label'}) is not {old.get('title') or pkg} disc {a.disc}")
        sys.exit(6)
    area = getattr(a, "area", False)
    if area:
        todo = deepread.area_todo(res, os.path.join(ddir, f"{base} (Track 01).bin"))
        if not todo:
            print("Nothing to do: this disc's copy protection area is already read to the end.")
            return
        log_session(f"START finishing the protection area of {pkg} disc {nn}: {len(todo)} sector(s)")
    else:
        todo = deepread.unproven_lbas(res, os.path.join(ddir, f"{base} (Track 01).bin"))
        if not todo:
            print("Nothing to do: every sector of this disc is already proven.")
            return
        log_session(f"START second try {pkg} disc {nn}: {len(todo)} damaged sector(s), plan {a.plan}")
    t0 = time.time()

    def find_games(sizes):
        g = redump.load()[0]
        return [(c, g[c]) for c in redump.candidates(sizes)]
    deepread.MAP_FILE = os.path.join(LIB, ".readmap.json")
    deepread.FINISH_FILE = os.path.join(LIB, ".finish_now")
    try:
        os.remove(deepread.FINISH_FILE)
    except OSError:
        pass
    deepread.LOG = os.path.join(ddir, "read_log.jsonl")
    old_nn = set(res.get("nested_notes") or [])
    try:
        if area:
            r, got = deepread.finish_area(DRIVE, ddir, base, res, progress=lambda m: stage(base, m),
                                          find_games=find_games, budget_min=a.budget)
        else:
            r, got = deepread.refine(DRIVE, ddir, base, res, progress=lambda m: stage(base, m), find_games=find_games,
                                     plan=a.plan, budget_min=a.budget)
    except deepread.NotTheSameDisc as e:
        print(f"ERROR {e}")
        sys.exit(6)
    stage(base, "Hashing and checking the image")
    files = sorted(os.path.join(ddir, f) for f in os.listdir(ddir) if f.startswith(base) and f.endswith(".bin"))
    iso = os.path.join(ddir, base + ".iso")
    files = [os.path.join(ddir, base + ".cue")] + files + ([iso] if os.path.exists(iso) else [])
    hs = write_hash_manifest(ddir, base, files, old.get("title") or pkg)
    bad = deepread.unproven_lbas(r)
    try:
        imp = iso9660.impact(files[1], bad) if bad else {"files": [], "outside": 0}
    except Exception as e:
        imp = {"files": [], "outside": len(bad), "error": str(e)}
    r["nested"], r["nested_notes"] = nested_check(base, iso, bad)
    mt = mount_test(iso) if os.path.exists(iso) else {"ok": True, "summary": "no data track"}
    r["mount_test"] = mt["summary"]
    mt_ok = mt["ok"] or "could not run" in mt["summary"]
    status = disc_status(r, mt_ok, imp)
    verdict = _verdict(r, imp)
    r.update(impact=imp, status=status, verdict=verdict)
    with open(os.path.join(ddir, "read_result.json"), "w", encoding="utf-8") as fo:
        json.dump(r, fo, indent=1, default=str)
    try:
        write_submission(ddir, base, old.get("title") or pkg, r, hs, status, vi)
    except Exception as e:
        applog(f"{base}: submission file not written ({e})", "WARN")
    make_recovery(ddir, base, r)
    make_chd(ddir, base, r)
    write_read_report(ddir, base, old.get("title") or pkg, r, imp, status, verdict)
    if old:
        per = r.get("redump_tracks") or []
        real = [f for f in imp.get("files", []) if not f["path"].endswith("\\")]
        row = dict(old)
        row.update({"verification_status": status, "read_errors": r["bad_sectors"],
                    "repaired_sectors": sum(t.get("recovered", 0) for t in r["tracks"]),
                    "proven_sectors": r["tracks"][0]["proven"],
                    "sha256": hs[os.path.basename(iso)]["sha256"] if os.path.exists(iso) else old.get("sha256", ""),
                    "redump": (f"{r['redump_game']}: {sum(per)}/{len(per)} tracks" if r.get("redump_game") else old.get("redump", "")),
                    "notes": "; ".join([verdict, (f"protection area finished: {len(got)} more sector(s) read" if area else
                                                  f"second try: {len(got)} of {len(todo)} damaged sector(s) came back")]
                                       + r.get("nested_notes", [])
                                       + [x for x in str(old.get("notes", "")).split("; ")[1:]
                                          if x and not x.startswith(("second try:", "protection area finished:"))
                                          and x not in old_nn
                                          and x not in r.get("nested_notes", [])][:6]),
                    "impact": ("none" if not bad else f"{len(real)} file(s)" if real else "outside files")})
        append_inventory(row)
        update_pkg_md(pkg, old.get("title") or pkg)
    what = "protection area" if area else "second try"
    log_session(f"END {what} {pkg} disc {nn}: {len(got)} of {len(todo)} read, {status}, {int(time.time() - t0)} s")
    cmd_report(None)
    if area:
        p = r.get("protection") or {}
        left = int(p.get("unreadable", 0)) + int(p.get("not_read", 0))
        stage(base, f"Finished: {len(got):,} more sector(s) of the protection area read; {left:,} this drive can't "
                    f"read stay stored the redump way; {status}"
                    + ("; redump.org: exact match" if r.get("redump_exact") else ""))
    else:
        stage(base, f"Finished: {len(got)} of {len(todo)} damaged sector(s) came back; {status}")
    if a.eject:
        cmd_eject(None)


def _redump_finders():
    def find_games(sizes):
        g = redump.load()[0]
        return [(c, g[c]) for c in redump.candidates(sizes)]

    def find_first(first_size, tracks):
        g = redump.load()[0]
        return [(c, g[c]) for c in redump.by_layout(first_size, tracks)]
    return find_games, find_first


def prove_saved(pkg, disc):
    """Look at one saved deep read again with today's rules (run-out sectors after the file system are not
    damage; redump.org at the size its dump has). Updates the result, report and library row when the
    judgement changes. Returns (old status, new status) or None when there is nothing to look at."""
    import deepread
    nn = f"{int(disc):02d}"
    base = f"{pkg}_Disc_{nn}"
    ddir = os.path.join(ROOT, pkg, f"Disc_{nn}")
    try:
        res = json.load(open(os.path.join(ddir, "read_result.json"), encoding="utf-8"))
    except (OSError, ValueError):
        return None
    was = res.get("status", "")
    if not str(res.get("engine", "")).startswith("deep") or was in ("VERIFIED", "PROTECTED"):
        return None
    find_games, find_first = _redump_finders()
    r = deepread.reassess(ddir, base, res, find_games, find_first)
    mt_ok = "passed" in str(r.get("mount_test", "")) or "could not run" in str(r.get("mount_test", "")) \
        or not r.get("mount_test")
    bad = deepread.unproven_lbas(r)
    bins = sorted(f for f in os.listdir(ddir) if f.startswith(base) and f.endswith(".bin"))
    try:
        imp = iso9660.impact(os.path.join(ddir, bins[0]), bad) if bad and bins else {"files": [], "outside": 0}
    except Exception as e:                       # noqa: BLE001
        imp = {"files": [], "outside": len(bad), "error": str(e)}
    status = disc_status(r, mt_ok, imp)
    if status == was and r.get("bad_sectors") == res.get("bad_sectors") and r.get("redump_game") == res.get("redump_game"):
        return was, was
    verdict = _verdict(r, imp)
    r.update(impact=imp, status=status, verdict=verdict)
    with open(os.path.join(ddir, "read_result.json"), "w", encoding="utf-8") as fo:
        json.dump(r, fo, indent=1, default=str)
    old = next((x for x in rows() if x["software_package"] == pkg and str(x["disc_number"]) == str(int(disc))), None) or {}
    try:
        write_read_report(ddir, base, old.get("title") or pkg, r, imp, status, verdict)
    except Exception as e:                       # noqa: BLE001  an old result may miss a field the report wants
        applog(f"{base}: read report not rewritten ({e!r})", "WARN")
    if old:
        per = r.get("redump_tracks") or []
        real = [f for f in imp.get("files", []) if not f["path"].endswith("\\")]
        row = dict(old)
        row.update({"verification_status": status, "read_errors": r["bad_sectors"],
                    "proven_sectors": r["tracks"][0]["proven"],
                    "redump": (f"{r['redump_game']}: {sum(per)}/{len(per)} tracks" if r.get("redump_game") else old.get("redump", "")),
                    "notes": "; ".join([verdict] + [x for x in str(old.get("notes", "")).split("; ")[1:] if x][:8]),
                    "impact": ("none" if not bad else f"{len(real)} file(s)" if real else "outside files")})
        append_inventory(row)
        update_pkg_md(pkg, old.get("title") or pkg)
    log_session(f"re-checked {pkg} disc {nn}: {was} -> {status}")
    return was, status


def cmd_prove(a):
    """Re-check saved discs with today's rules: one disc, or with --all every saved deep read not yet verified."""
    if a.all:
        todo = []
        for pkg in sorted(os.listdir(ROOT)) if os.path.isdir(ROOT) else []:
            pdir = os.path.join(ROOT, pkg)
            for dn in sorted(os.listdir(pdir)) if os.path.isdir(pdir) else []:
                m = re.fullmatch(r"Disc_(\d+)", dn)
                if m and os.path.exists(os.path.join(pdir, dn, "read_result.json")):
                    todo.append((pkg, int(m.group(1))))
    else:
        todo = [(norm(a.package), a.disc)]
    changed = 0
    for i, (pkg, disc) in enumerate(todo, 1):
        stage("Re-check", f"Re-checking {pkg} disc {disc} ({i} of {len(todo)})")
        try:
            got = prove_saved(pkg, disc)
        except Exception as e:                   # noqa: BLE001  one odd disc must not stop the rest
            applog(f"re-check {pkg} disc {disc} failed: {e!r}", "WARN")
            continue
        if got and got[0] != got[1]:
            changed += 1
            print(f"PROVE {pkg} disc {disc}: {got[0]} -> {got[1]}", flush=True)
    if changed:
        cmd_report(None)
    stage("Re-check", f"Finished: {changed} of {len(todo)} disc(s) changed")
    print("PROVED", json.dumps({"checked": len(todo), "changed": changed}), flush=True)


# ---------------------------------------------------------------- deep read (0.6)
def _protected_verdict(p, notes=()):
    import protrecord
    if not protrecord.area_complete({"protection": p, "notes": list(notes)}):
        return (f"Every file on the disc is proven by its own checksum. The disc carries {p['name']} copy protection, "
                f"and the read reached its time limit inside the protection area: {p.get('not_read', 0):,} of its "
                f"{p.get('sectors', 0):,} sectors were never read (only stand-ins). Put the disc in and press Finish "
                "the protection area to read them. Installing from the image works; the game's own disc check may "
                "still ask for the original disc.")
    return (f"Every file on the disc is proven by its own checksum. The disc carries {p['name']} copy protection: "
            f"{p['unreadable'] + p['not_read']:,} sector(s) in its protection area are unreadable on purpose and are "
            "kept as blanks, so this copy will not match redump.org bit for bit. Installing from the image works; "
            "the game's own disc check may still ask for the original disc.")


def nested_check(base, iso, bad):
    """Disc images stored on the disc (a burned CD holding GAME.ISO): which of their files the damage hits, and
    whether they are exact copies of a redump.org disc. Returns (items, sentences)."""
    import nested
    if not iso or not os.path.exists(iso):
        return [], []

    def fg(sizes):
        g = redump.load()[0]
        return [(c, g[c]) for c in redump.candidates(sizes)]
    try:
        items = nested.check(iso, bad, fg, progress=lambda m: stage(base, m))
    except Exception as e:                       # noqa: BLE001  an odd image on the disc must not lose the read
        applog(f"{base}: disc images on the disc not checked ({e!r})", "WARN")
        return [], []
    return items, nested.notes(items)


def standard_status(r, imp, mt_ok, clean, music_ok=False):
    """VERIFIED, FILES_VERIFIED (some sectors unreadable, but none inside a file or folder, the mount test
    matched every file, both passes agree, and any music is proven) or COMPLETED_WITH_ERRORS, for a standard read."""
    if clean:
        return "VERIFIED"
    if any(t.get("kind") != "data" for t in r.get("tracks", [])) and not music_ok:
        return "COMPLETED_WITH_ERRORS"           # music that nothing proved: the files alone aren't the disc
    data = [t for t in r.get("tracks", []) if t.get("kind") == "data"]
    agree = bool(data) and all(t.get("passes_agree") and not t.get("differ_count") for t in data)
    if mt_ok and agree and isinstance(imp, dict) and "error" not in imp and not imp.get("files"):
        return "FILES_VERIFIED"
    return "COMPLETED_WITH_ERRORS"


def disc_status(r, mt_ok, imp=None):
    """VERIFIED, PROTECTED, FILES_VERIFIED (every file proven: only run-out sectors after the file system are
    unread, or, given the impact, no file or folder lies on an unreadable sector) or COMPLETED_WITH_ERRORS,
    from a deep read's result and its mount test."""
    prot = r.get("protection") or {}
    if r.get("verified") and mt_ok:
        return "VERIFIED"
    if mt_ok and not r["bad_sectors"] and (prot.get("unreadable") or prot.get("not_read")):
        return "PROTECTED"      # every file proven; only the protection area's made-unreadable sectors are blank
    if mt_ok and r.get("files_verified"):
        return "FILES_VERIFIED"
    music_ok = all(t.get("passes_agree") and not t.get("bad_count") and not t.get("c2_left")
                   for t in r.get("tracks", []) if t.get("kind") != "data")
    if (mt_ok and isinstance(imp, dict) and "error" not in imp and not imp.get("files") and music_ok
            and not r.get("mismatch") and not (prot.get("unreadable") or prot.get("not_read"))):
        return "FILES_VERIFIED"   # the unreadable sectors hold no file (past the file system's end, or between files)
    return "COMPLETED_WITH_ERRORS"


def _verdict(r, imp):
    bad = r["bad_sectors"]
    if r.get("redump_exact"):
        return "Exact copy: every track matches the redump.org reference dump bit for bit."
    ro = r.get("runout") or []
    if not bad and ro and r.get("files_verified"):
        tail = (f"the {len(ro)} sector(s) after the data track's file system belong to the music's pause"
                if len(r.get("tracks", [])) > 1 else
                f"only the last {len(ro)} sector(s) of the track, after the file system, could not be read: they hold "
                "no file (the run-out a CD writer leaves after a track, or the very end of the disc)")
        return (f"Every file and folder is proven by its own checksum (EDC); {tail}. The game installs and plays "
                "exactly like the disc." + (f" The data track is identical to redump.org's {r['redump_data']}."
                                            if r.get("redump_data") else ""))
    p = r.get("protection") or {}
    if not bad and (p.get("unreadable") or p.get("not_read")):
        return _protected_verdict(p, r.get("notes") or [])
    if not bad:
        rec = sum(t.get("recovered", 0) for t in r["tracks"])
        return ("Every sector is proven by its own checksum (EDC)"
                + (f"; {rec} damaged sector(s) were repaired and proven." if rec else ".")
                + " The game installs and plays exactly like the disc.")
    files = imp.get("files") or []
    real = [f for f in files if not f["path"].endswith("\\") and f["path"] != "(system area)"]
    if not real and not [f for f in files if f["path"] == "(system area)"]:
        return (f"{bad} sector(s) could not be proven, but none of them belong to a file or folder: "
                "installing and playing are not affected.")
    names = ", ".join(f["path"] for f in real[:6]) + (" ..." if len(real) > 6 else "")
    return (f"{bad} sector(s) could not be proven, in {len(real)} file(s): {names}. Clean the disc and read again, "
            "or repair these files from a patch or another copy (Library -> Repair).")


def write_read_report(ddir, base, title, r, imp, status, verdict):
    L = [f"# Read report: {title} ({base})", "", f"_CD Archive Station {APP_VERSION}, {now()}_", "",
         f"> [!{'TIP' if status in ('VERIFIED', 'FILES_VERIFIED') else 'NOTE' if status == 'PROTECTED' else 'WARNING'}]",
         f"> **{status}**: {verdict}", "",
         "## Drive and disc", "", "| Item | Value |", "|---|---|"]
    dv = r.get("drive", {})
    L += [f"| Drive | {dv.get('vendor', '')} {dv.get('product', '')} (firmware {dv.get('firmware', '')}) |",
          f"| C2 error pointers | {'yes' if dv.get('c2_pointers') else 'no'} |",
          f"| Tracks | {len([t for t in r['toc'] if t['n'] != 0xAA])} ({'data + music' if len(r['tracks']) > 1 else 'data only'}) |",
          f"| Sectors | {r.get('capacity', 0):,} |", f"| Read plan | {r.get('plan')} |",
          *([f"| Volume made | {r['volume']['created']} |"] if r.get("volume", {}).get("created") else []), f"| Time | {int(r.get('seconds', 0)) // 60} min {int(r.get('seconds', 0)) % 60} s |"]
    t1 = r["tracks"][0]
    L += ["", "## Data track", "", f"- Sectors proven: **{t1['proven']:,} of {t1['sectors']:,}**",
          f"- Repaired and proven: **{t1['recovered']}**", f"- Not proven: **{t1['bad_count']}**",
          f"- Sectors the drive flagged on the first read (C2): {r.get('c2_sectors_first_pass', 0)}",
          f"- Drive errors: {', '.join(f'{k} x{v}' for k, v in r.get('scsi_errors', {}).items()) or 'none'}"]
    if r.get("nonstandard_ecc"):
        L.append(f"- Sectors with non-standard ECC kept as read (possible copy protection): {len(r['nonstandard_ecc'])}")
    if r["recovered"]:
        L += ["", "### Repaired sectors", "", "| Sector | Reads | How |", "|---|---|---|"]
        L += [f"| {x['lba']} | {x['reads']} | {x['how']} |" for x in r["recovered"][:300]]
    if r["unrecovered"]:
        L += ["", "### Sectors not proven", "", "| Sector | Reads | Doubtful bytes |", "|---|---|---|"]
        L += [f"| {x['lba']} | {x['reads']} | {x['doubtful_bytes']} |" for x in r["unrecovered"][:300]]
        L += ["", "### What they touch", ""]
        if imp.get("files"):
            L += [f"- `{f['path']}`: {f['sectors']} sector(s)" for f in imp["files"]]
        if imp.get("outside"):
            L.append(f"- {imp['outside']} sector(s) outside every file ({imp.get('past_end', 0)} after the end of the file system)")
    import diagnose
    found = diagnose.disc(r)
    if found:                                     # the disc, copy protection or the app: what to do next differs
        L += ["", "## What caused the errors", "", f"- {diagnose.summary(found)}"]
        L += [f"- **{f['cause']}** {f['detail']}" for f in found]
    p = r.get("protection")
    if p:
        L += ["", "## Copy protection", "", f"- Found: **{p['name']}** (files: {', '.join(p.get('markers', [])[:8])})"]
        if p.get("areas"):
            L += [f"- Protection area(s), outside every file: {', '.join(f'{a:,}-{b - 1:,}' for a, b in p['areas'])} "
                  f"({p.get('sectors', 0):,} sectors)",
                  f"- Read and proven there: {p.get('read', 0):,}; unreadable on purpose: {p.get('unreadable', 0):,}; "
                  f"skipped as predicted unreadable: {p.get('not_read', 0):,}; time spent: {int(p.get('seconds', 0))} s",
                  "- Unreadable protection sectors are never re-read in repair rounds: each failed read costs the "
                  "drive about 10 seconds and they are made that way on the pressed disc. They are stored the way "
                  "redump.info stores them (sync, address, then 0x55 bytes).",
                  "- The image matches redump only if every readable sector of the area was read; the \"Max\" read "
                  "plan gives the area up to 2 hours for that."]
        if "SecuROM" in p["name"]:
            L.append("- SecuROM marks discs in ways a BIN/CUE copy cannot hold (subchannel and physical position "
                     "checks): the data is preserved, the physical protection layout is not captured.")
        if "StarForce" in p["name"]:
            L.append("- StarForce measures where sectors physically sit on the pressed disc. The image keeps every "
                     "byte, but that layout cannot be stored in a BIN/CUE: the game's own disc check will not accept "
                     "a burned or mounted copy. The data itself is preserved.")
        if "LaserLock" in p["name"]:
            L.append("- LaserLock: check the disc for a physical ring; that mark cannot be captured in an image.")
    for t in r["tracks"][1:]:
        L += ["", "## Music tracks", "", f"- Passes: {t['passes_read']}, identical: {'yes' if t['passes_agree'] else 'NO'}",
              f"- Proven by redump.org: {'yes' if t.get('proven_by_redump') else 'no'}",
              f"- Unreadable sectors: {t['bad_count']}, still flagged by C2: {t.get('c2_left', 0)}"]
        if "read_offset_samples" in r:
            L.append(f"- Drive read offset corrected: {r['read_offset_samples']:+d} samples"
                     + (f" (from {r['read_offset_source']})" if r.get("read_offset_source") else ""))
    if r.get("music_check"):
        import audioverify
        L += ["", "## AccurateRip and CUETools database", ""] + audioverify.report_lines(r["music_check"])
    dm = r.get("disc_meta") or {}
    if dm.get("mcn") or dm.get("isrc") or dm.get("cd_text") or dm.get("sessions", 1) > 1:
        L += ["", "## Disc facts", "", f"- Sessions: {dm.get('sessions', 1)}"]
        if dm.get("mcn"):
            L.append(f"- Catalog number (barcode): {dm['mcn']}")
        if dm.get("isrc"):
            L.append("- ISRC: " + ", ".join(f"track {k}: {v}" for k, v in dm["isrc"].items()))
        al = (dm.get("cd_text") or {}).get("album") or {}
        if al:
            L.append(f"- CD-Text: {al.get('performer', '')} - {al.get('title', '')}".rstrip(" -"))
    L += ["", "## redump.org", ""]
    if r.get("redump_game"):
        per = r.get("redump_tracks", [])
        L.append(f"- Closest entry with the same layout: **{r['redump_game']}**: {sum(per)}/{len(per)} tracks identical")
        if not r.get("redump_exact") and not r["bad_sectors"]:
            L.append("- Every sector of this copy is proven, so the difference is real: most likely a version or "
                     "pressing redump.org does not have yet.")
    else:
        L.append("- No redump.org entry has this track layout.")
    if r.get("nested_notes"):
        L += ["", "## Disc images on this disc", ""] + [f"- {n}" for n in r["nested_notes"]]
    if r.get("notes"):
        L += ["", "## Notes", ""] + [f"- {n}" for n in r["notes"]]
    L += ["", "Every step is in `read_log.jsonl`."]
    mbz = r.get("musicbrainz")
    if mbz and mbz.get("disc_id"):
        L += ["", "## Music CD identity (MusicBrainz)", "", f"- Disc ID: [`{mbz['disc_id']}`]({mbz.get('url', '')})"]
        if mbz.get("found"):
            top = mbz["releases"][0]
            L.append(f"- **{top['artist']} - {top['title']}**" + (f" ({top['date']}, {top['country']})" if top.get("date") else "") +
                     f": [{top['url']}]({top['url']})")
            if top.get("tracks"):
                L += ["", "| # | Title | Artist |", "|---:|---|---|"] + [f"| {t['n']} | {t['title']} | {t['artist']} |" for t in top["tracks"][:99]]
            if len(mbz["releases"]) > 1:
                L.append(f"- {len(mbz['releases']) - 1} other release(s) carry the same disc")
        else:
            L.append(f"- {mbz.get('note', '')}")
    ps = r.get("protection_scan")
    if ps:
        L += ["", "## Copy-protection scan (BinaryObjectScanner)", ""]
        if not ps.get("scanned"):
            L.append(f"- Not scanned: {ps.get('note', '')}")
        else:
            L.append("- Protection: " + (", ".join(f"**{x}**" for x in ps["protections"]) if ps.get("protections") else "none found"))
            if ps.get("other"):
                L.append("- Installers and packers (not protection): " + ", ".join(ps["other"]))
            hits = [(f, n) for f, n in sorted(ps.get("files", {}).items())][:40]
            if hits:
                L += ["", "| File | Found |", "|---|---|"] + [f"| `{f}` | {', '.join(n)} |" for f, n in hits]
    rv = r.get("recovery")
    if rv:
        L += ["", "## Recovery files", "", f"- {rv.get('note', '')}"]
        if rv.get("made"):
            L.append("- If the library health check ever finds this disc's files damaged on disk, "
                     "**Repair from recovery files** rebuilds them (the files must then match their SHA-256 again).")
    cc = r.get("chd")
    if cc:
        L += ["", "## Compact copy (CHD)", "", f"- {cc.get('note', '')}"]
        if cc.get("made"):
            L.append(f"- SHA-1 of the unpacked data: `{cc['roundtrip_sha1']}` (same as the master's track files). "
                     "Emulators such as MAME, DuckStation and RetroArch open the .chd directly; the CUE/BIN stays the master.")
    open(os.path.join(ddir, "READ_REPORT.md"), "w", encoding="utf-8").write("\n".join(L) + "\n")


def cmd_deep(a):
    """Image with direct drive reads: raw sectors + C2, per-sector EDC proof, ECC repair, re-read rounds."""
    import deepread
    import iso9660
    pkg = norm(a.package)
    nn = f"{a.disc:02d}"
    base = f"{pkg}_Disc_{nn}"
    ddir = os.path.join(ROOT, pkg, f"Disc_{nn}")
    os.makedirs(ddir, exist_ok=True)
    clear_interrupted(ddir, base, pkg, a.disc)
    if any(f.startswith(base + ".") or f.startswith(base + " (") for f in os.listdir(ddir)):
        print("EXISTS: " + already_saved_text(pkg, a.disc, saved_status(ddir, pkg, a.disc)))
        sys.exit(3)
    vi = volume_info() or {"label": "", "serial": "", "filesystem": ""}
    log_session(f"START deep read {pkg} disc {nn} (label {vi['label']}, serial {vi['serial']}, plan {a.plan})")
    t0 = time.time()

    def find_games(sizes):
        g = redump.load()[0]
        return [(c, g[c]) for c in redump.candidates(sizes)]
    deepread.MAP_FILE = os.path.join(LIB, ".readmap.json")
    deepread.FINISH_FILE = os.path.join(LIB, ".finish_now")     # "Finish now" in the app creates it
    try:
        os.remove(deepread.FINISH_FILE)
    except OSError:
        pass
    deepread.LOG = os.path.join(ddir, "read_log.jsonl")
    try:
        r = deepread.image(DRIVE, ddir, base, progress=lambda m: stage(base, m), find_games=find_games,
                           plan=a.plan, budget_min=a.budget)
    except Exception as e:
        applog(f"{base}: deep read failed: {e!r}", "ERROR")
        got = sum(os.path.getsize(os.path.join(ddir, f)) for f in os.listdir(ddir) if f.startswith(base))
        if got < (8 << 20):
            # The drive (or Windows) refused direct reads before any real data came in: use standard reads instead,
            # so a tester's PC with an unusual drive still gets an image.
            layout = isinstance(e, deepread.LayoutNotSupported)
            applog(f"{base}: falling back to standard reads ({got} bytes from the deep read)", "WARN")
            stage(base, "Deep read does not handle this disc's track layout: switching to standard reads" if layout
                  else "This drive refused direct raw reads: switching to standard reads")
            for f in os.listdir(ddir):
                if f.startswith(base):
                    os.remove(os.path.join(ddir, f))
            if os.path.exists(deepread.LOG):
                os.replace(deepread.LOG, os.path.join(ddir, "deep_read_attempt.jsonl"))
            a.format, a.deep, a.force = "auto", False, False
            why = (f"deep read does not handle this track layout ({e})" if layout
                   else f"deep read not possible on this drive ({e})")
            a.notes = ((a.notes + "; ") if a.notes else "") + why + "; standard reads used"
            return cmd_standard(a)
        log_session(f"FAILED deep read {pkg} disc {nn}: {e}")
        stage(base, f"Stopped: {e}")
        print(f"ERROR {e}", flush=True)
        sys.exit(6)
    mc = music_check(ddir, base, r, align=True)
    mb = music_identity(ddir, base, r)
    write_disc_meta_cue(ddir, base, disc_meta(r))
    stage(base, "Hashing and checking the image")
    hs = write_hash_manifest(ddir, base, r["files"], a.title)
    iso = r.get("iso")
    bin1 = r["files"][1]
    bad = deepread.unproven_lbas(r)
    try:
        imp = iso9660.impact(bin1, bad) if bad else {"files": [], "outside": 0}
    except Exception as e:
        imp = {"files": [], "outside": len(bad), "error": str(e)}
    r["nested"], r["nested_notes"] = nested_check(base, iso, bad)
    stage(base, "Mount test: comparing the ISO's files with the disc")
    mt = mount_test(iso) if iso else {"ok": True, "summary": "no data track"}
    r["mount_test"] = mt["summary"]
    mt_ok = mt["ok"] or "could not run" in mt["summary"]
    status = disc_status(r, mt_ok, imp)
    if (status == "COMPLETED_WITH_ERRORS" and mc and mc.get("all_matched") and mt_ok and not r["tracks"][0]["bad_count"]
            and r["tracks"][0]["proven"] == r["tracks"][0]["sectors"]):
        status = "VERIFIED"                      # data proven sector by sector, music proven by AccurateRip/CTDB
    verdict = _verdict(r, imp)
    rec = sum(t.get("recovered", 0) for t in r["tracks"])
    notes = [verdict] + r["nested_notes"] + [mt["summary"]] + r.get("notes", []) + ([mc["summary"]] if mc else []) + ([a.notes] if a.notes else [])
    if mb and mb.get("found"):
        notes.append(mb["note"])
    for extra in (protection_scan(ddir, base, iso, r), make_recovery(ddir, base, r), make_chd(ddir, base, r)):
        if extra:
            notes.append(extra["note"])
    per = r.get("redump_tracks") or []
    with open(os.path.join(ddir, "read_result.json"), "w", encoding="utf-8") as fo:
        json.dump({**{k: v for k, v in r.items() if k != "files"}, "impact": imp, "status": status, "verdict": verdict}, fo, indent=1, default=str)
    try:
        sub = write_submission(ddir, base, a.title, r, hs, status, vi)
        r["volume"] = json.load(open(sub, encoding="utf-8")).get("volume") or {}
    except Exception as e:
        applog(f"{base}: submission file not written ({e})", "WARN")
    write_read_report(ddir, base, a.title, r, imp, status, verdict)
    real = [f for f in imp.get("files", []) if not f["path"].endswith("\\")]
    row = {k: "" for k in FIELDS}
    row.update({"software_package": pkg, "title": a.title, "disc_number": a.disc, "disc_kind": a.kind,
                "volume_label": vi["label"], "volume_serial": vi["serial"], "drive_letter": DRIVE,
                "image_filename": os.path.basename(r["files"][0]), "image_format": "BIN/CUE (raw) + ISO",
                "image_size_bytes": sum(os.path.getsize(f) for f in r["files"]),
                "sha256": hs[os.path.basename(iso)]["sha256"] if iso else "", "imaging_date": now(),
                "verification_status": status, "read_errors": r["bad_sectors"], "retry_limit": a.plan,
                "redump": (f"{r['redump_game']}: {sum(per)}/{len(per)} tracks" if r.get("redump_game") else "no entry with this layout"),
                "notes": "; ".join(notes), "read_engine": "deep read", "repaired_sectors": rec,
                "proven_sectors": r["tracks"][0]["proven"],
                "impact": ("none" if not bad else f"{len(real)} file(s)" if real else "outside files"),
                "copies": "original"})
    append_inventory(row)
    update_pkg_md(pkg, a.title)
    log_session(f"END deep read {pkg} disc {nn}: {status}, {r['bad_sectors']} unproven, {rec} repaired, {int(time.time() - t0)} s")
    cmd_report(None)
    stage(base, f"Finished: {status}")
    print("RESULT", json.dumps({**row, "dir": ddir, "redump_tracks": per, "mount": mt["summary"], "verdict": verdict,
                                "impact": imp, "recovered": rec}, default=str), flush=True)
    if a.eject:
        eject_after_read(base)


def _disc_dirs(pkg, disc):
    nn = f"{disc:02d}"
    return (f"{pkg}_Disc_{nn}", os.path.join(ROOT, pkg, f"Disc_{nn}"), os.path.join(FIXED_ROOT, pkg, f"Disc_{nn}"),
            os.path.join(PATCHED_ROOT, pkg, f"Disc_{nn}"))


def cmd_repair(a):
    """Build the fixed copy: fill unproven sectors from byte-proven copies of the damaged files."""
    import repair
    pkg = norm(a.package)
    base, odir, fdir, _ = _disc_dirs(pkg, a.disc)
    res = json.load(open(os.path.join(odir, "read_result.json"), encoding="utf-8"))
    import deepread
    _bins = sorted(f for f in os.listdir(odir) if f.endswith(".bin"))
    bad = deepread.unproven_lbas(res, os.path.join(odir, _bins[0]) if _bins else None)
    import safety
    items = list(a.ia)
    title = next((r["title"] for r in rows() if r["software_package"] == pkg and r.get("title")), pkg.replace("_", " "))
    hints = [title]               # an archive.org item of many games: fetch only images named like this one
    if a.auto:
        bins = sorted(f for f in os.listdir(odir) if f.endswith(".bin"))
        img = os.path.join(odir, bins[0]) if bins else os.path.join(odir, base + ".iso")
        try:
            paths = [d["path"] for d in repair.damaged_files(img, bad)]
        except Exception:
            paths = []
        tops = {p.rsplit(">", 1)[-1].strip("\\").split("\\")[0] for p in paths if "\\" in p.rsplit(">", 1)[-1].strip("\\")}
        products = repair.folder_titles(img, tops) if tops else {}   # "\\BATTLE" -> "Battle Realms" from its program
        titles = repair.search_titles(title, paths, products)[:6]   # a disc of many games: each damaged file's game too
        titles += [n for n in repair.redump_names(res) if n not in titles]    # redump.org names archive.org uses
        for k, t in enumerate(titles, 1):
            stage(base, f"Searching the Internet Archive for {t} ({k} of {len(titles)})")
            items += [i for i in repair.auto_items(t, limit=4 if len(titles) > 1 else 8) if i not in items]
        hints = titles
    vt_key = os.environ.get("CDAS_VT_KEY") or None      # from Settings; passed in the environment, never on the command line

    def check(path, label):
        r = safety.check(path, vt_key)
        applog(f"virus check {label}: {r['verdict']} (sha256 {r['sha256']})", "INFO" if r["ok"] else "WARN")
        return r
    log_session(f"START repair {pkg} disc {a.disc:02d}: {len(bad)} unproven sectors; sources {a.source + ['archive.org/' + i for i in items]}")
    try:
        rep = repair.make_fixed(odir, fdir, base, bad, a.source, say=lambda m: stage(base, m), ia_items=items, check=check,
                                hints=hints)
    except Exception as e:                        # the Library still shows that this repair ran and why it stopped
        try:
            repair.save_result(odir, {"error": f"{type(e).__name__}: {e}"[:300],
                                      "sources": a.source + ['archive.org/' + i for i in items]}, auto=a.auto)
        except OSError:
            pass                                  # keep the repair's own error, not this one
        raise
    try:
        repair.save_result(odir, rep, auto=a.auto)
    except OSError as e:                          # the fixed copy is written: don't lose its status over this
        applog(f"repair result not saved: {e}", "WARN")
    n = len(rep.get("repaired", []))
    if n:
        row = next((r for r in rows() if r["software_package"] == pkg and str(r["disc_number"]) == str(a.disc)), None)
        if row:
            row["copies"] = ",".join(sorted(set((row.get("copies") or "original").split(",")) | {"fixed"}))
            row["notes"] = (row.get("notes") or "") + f"; fixed copy: {n} file(s) repaired from proven sources"
            if not rep.get("still_damaged") and not rep.get("unproven_fills"):
                row["verification_status"] = "REPAIRED"
            elif row.get("verification_status") == "REPAIRED":      # an earlier repair claimed more than this one proves
                row["verification_status"] = res.get("status") or "COMPLETED_WITH_ERRORS"
            append_inventory(row)
            update_pkg_md(pkg, row["title"])
            cmd_report(None)
    log_session(f"END repair {pkg} disc {a.disc:02d}: {n} repaired, still damaged {rep.get('still_damaged', [])}")
    stage(base, f"Finished: repair, {n} file(s) repaired" + (f", {len(rep.get('still_damaged', []))} still damaged" if rep.get("still_damaged") else "")
          + (f", {len(rep['unproven_fills'])} copied by name and size only" if rep.get("unproven_fills") else ""))
    print("REPAIR", json.dumps(rep, default=str), flush=True)


def cmd_patch(a):
    import repair
    pkg = norm(a.package)
    base, odir, fdir, pdir = _disc_dirs(pkg, a.disc)
    src_dir = fdir if os.path.isdir(fdir) else odir
    iso = os.path.join(src_dir, base + ".iso")
    vi = (next((r for r in rows() if r["software_package"] == pkg and str(r["disc_number"]) == str(a.disc)), {}) or {})
    log_session(f"START patch {pkg} disc {a.disc:02d} with {a.patch}")
    rep = repair.make_patched(iso, a.patch, pdir, base, vi.get("volume_label") or pkg, say=lambda m: stage(base, m))
    write_hash_manifest(pdir, base, [rep["iso"]], (vi.get("title") or pkg) + " (patched)")
    row = next((r for r in rows() if r["software_package"] == pkg and str(r["disc_number"]) == str(a.disc)), None)
    if row:
        row["copies"] = ",".join(sorted(set((row.get("copies") or "original").split(",")) | {"patched"}))
        append_inventory(row)
    log_session(f"END patch {pkg} disc {a.disc:02d}: {len(rep['replaced'])} replaced, {len(rep['added'])} added")
    stage(base, f"Finished: patched copy, {len(rep['replaced'])} file(s) replaced")
    print("PATCH", json.dumps(rep, default=str), flush=True)


def cmd_extract(a):
    """Copy the files out of the disc image (no disc needed) into files\\<game>\\Disc_NN."""
    import iso9660
    pkg = norm(a.package)
    base, odir, fdir, pdir = _disc_dirs(pkg, a.disc)
    src = {"original": odir, "fixed": fdir, "patched": pdir}[a.copy]
    iso = os.path.join(src, base + ".iso")
    dest = files_dest(pkg, a.disc)
    if os.path.exists(dest) and os.listdir(dest):
        print(f"EXISTS: {dest} already has files. Not overwriting.")
        sys.exit(3)
    n = iso9660.extract(iso, dest, progress=lambda p, pct: stage(base, f"Extracting files {pct}%: {p}"))
    log_session(f"EXTRACT {pkg} disc {a.disc:02d} ({a.copy}) -> {dest}: {n} files")
    stage(base, f"Finished: {n} files extracted")
    print("EXTRACT", json.dumps({"files": n, "dest": dest}), flush=True)



def cmd_salvage(a):
    if not media_present():
        print("NO_MEDIA")
        sys.exit(2)
    run_salvage(a, norm(a.package), a.disc)


def cmd_fill(a):
    """Accept a replacement for an incomplete file only if it matches every byte read from the disc."""
    pkg = norm(a.package)
    dest = files_dest(pkg, a.disc)
    ok, why = salvage.fill_from_candidate(dest, a.file, a.candidate, a.source)
    log_session(f"FILL {pkg} disc {a.disc:02d} {a.file} from {a.source}: {'ACCEPTED' if ok else 'REJECTED'} ({why})")
    if ok:
        s = salvage.summary(json.load(open(dest + "_salvage.json", encoding="utf-8")))
        row = next((r for r in rows() if r["software_package"] == pkg and str(r["disc_number"]) == str(a.disc)), None)
        if row:
            row["files_copy"] = (f"{s['ok'] + s['recovered_online']} of {s['files']} files complete"
                                 + (f" ({s['recovered_online']} from exact online matches)" if s["recovered_online"] else "")
                                 + (f", {s['incomplete']} incomplete" if s["incomplete"] else "") + f" -> {dest}")
            append_inventory(row)
            update_pkg_md(pkg, row["title"])
            cmd_report(None)
    print(json.dumps({"accepted": ok, "detail": why}))


def _start_drive_watchdog(proc):
    """Every minute while redumper reads, count controller errors. Above the limit, raise a
    warning file the GUI shows. The read is not killed: redumper retries on its own and
    stopping mid-dump would throw away everything read so far."""
    import threading
    state = {"stop": False, "peak": 0}
    warn = os.path.join(LIB, ".drivewarn")
    def loop():
        while not state["stop"] and proc.poll() is None:
            n = drive_errors(5)
            state["peak"] = max(state["peak"], n)
            try:
                if n >= DRIVE_ERR_LIMIT:
                    with open(warn, "w", encoding="utf-8") as f:
                        f.write(f"Drive reported {n} controller errors in the last 5 minutes. It may be overheating.")
                elif os.path.exists(warn):
                    os.remove(warn)
            except OSError:
                pass
            for _ in range(60):
                if state["stop"] or proc.poll() is not None:
                    break
                time.sleep(1)
        try:
            os.remove(warn)
        except OSError:
            pass
    threading.Thread(target=loop, daemon=True).start()
    return state


def bin_data_hash(bin_path, mode, length):
    off = 16 if mode == "MODE1/2352" else 24
    h = hashlib.sha256()
    got = 0
    with open(bin_path, "rb") as fi:
        while got < length:
            s = fi.read(2352)
            if len(s) < 2352:
                break
            h.update(s[off:off + 2048])
            got += 2048
    return h.hexdigest().upper()


SYNC = b"\x00" + b"\xff" * 10 + b"\x00"


def data_track_ok(bin_path):
    """True when the first raw sector of a data track starts with a CD sync pattern."""
    try:
        with open(bin_path, "rb") as f:
            return f.read(12) == SYNC
    except OSError:
        return False


def _cue_tracks(cue_path):
    """[(file, track_type)] from a cue sheet."""
    out, cur = [], None
    with open(cue_path, encoding="utf-8", errors="replace") as f:
        for line in f:
            t = line.strip()
            if t.upper().startswith("FILE"):
                cur = t.split('"')[1] if '"' in t else t.split()[1]
            elif t.upper().startswith("TRACK") and cur:
                out.append((cur, t.split()[2].upper()))
    return out


def _keep_data_tracks(work, base):
    """Copy the cue and every non-audio track bin aside before a forced-offset re-split."""
    cue = os.path.join(work, base + ".cue")
    if not os.path.exists(cue):
        return None
    keep = os.path.join(work, "_native_split")
    os.makedirs(keep, exist_ok=True)
    shutil.copy2(cue, keep)
    data = [fn for fn, ty in _cue_tracks(cue) if ty != "AUDIO" and data_track_ok(os.path.join(work, fn))]
    for fn in data:
        shutil.copy2(os.path.join(work, fn), keep)
    return {"dir": keep, "cue": base + ".cue", "data": data}


def _restore_data_tracks(work, keep):
    """Put the native data tracks and cue back after the audio was re-aligned."""
    if not keep:
        return []
    for fn in keep["data"] + [keep["cue"]]:
        shutil.copy2(os.path.join(keep["dir"], fn), os.path.join(work, fn))
    hostos.rmtree(keep["dir"], ignore_errors=True)
    return keep["data"]


def redump_verify(work, base, text, run, forced, notes):
    """Compare the dump with redump.org; if only the audio alignment differs, re-split with the corrected offset."""
    try:
        if not redump.load()[0]:
            return {"summary": "redump database missing"}
        bins = sorted(os.path.join(work, f) for f in os.listdir(work) if f.endswith(".bin"))
        m = redump.match(bins)
        if m["redump_game"]:
            notes.append(f"bit-perfect match with redump.org entry '{m['redump_game']}'")
            return {"redump_game": m["redump_game"], "summary": f"MATCH {m['redump_game']} ({m['total']}/{m['total']} tracks)"}
        cands = redump.candidates([os.path.getsize(b) for b in bins])
        for g in cands[:5]:
            shift = redump.probe_shift(bins, g) if len(bins) > 1 else None
            if shift:
                offs = re.findall(r"disc write offset:\s*([+-]?\d+)", text)
                cur = int(offs[-1]) if offs else 0
                new = cur + shift
                # A forced offset only fixes audio; it breaks sector alignment of data tracks.
                # Keep the data tracks + cue from the native split and restore them afterwards.
                keep = _keep_data_tracks(work, base)
                rc, o = run([REDUMPER, "split", "--overwrite", f"--force-offset={new:+d}"]
                            + (["--force-split"] if forced else []) + [f"--image-path={work}", f"--image-name={base}"])
                if rc == 0:
                    kept = _restore_data_tracks(work, keep)
                    bins = sorted(os.path.join(work, f) for f in os.listdir(work) if f.endswith(".bin"))
                    m = redump.match(bins)
                    if kept:
                        notes.append(f"data track(s) kept from native split: {', '.join(kept)}")
                    notes.append(f"audio re-aligned to redump offset {new:+d} samples (drive reported {cur:+d})")
                    if m["redump_game"]:
                        notes.append(f"bit-perfect match with redump.org entry '{m['redump_game']}'")
                        return {"redump_game": m["redump_game"], "offset": new,
                                "summary": f"MATCH {m['redump_game']} ({m['total']}/{m['total']} tracks, offset {new:+d})"}
                    return {"offset": new, "candidate": g,
                            "summary": f"PARTIAL {g}: {m['matched']}/{m['total']} tracks match after offset {new:+d}; "
                                       f"not matching: {', '.join(r['file'] for r in m['files'] if not r['games'])}"}
        if cands:
            return {"summary": f"same layout as {', '.join(cands[:3])} but contents differ ({m['matched']}/{m['total']} tracks match)"}
        return {"summary": f"not in redump.org database ({m['matched']}/{m['total']} tracks known)"}
    except Exception as e:  # never let database problems break imaging
        return {"summary": f"redump check failed: {e}"}



_last_stage = [""]


def stage(base, msg):
    """Tell the GUI which phase is running (shown under the progress bar)."""
    key = re.sub(r"[\d.,]+", "#", msg)[:60]
    if key != _last_stage[0]:          # log each new kind of message, not every percent
        _last_stage[0] = key
        applog(f"{base}: {msg}")
    try:
        with open(os.path.join(LIB, ".progress"), "w", encoding="utf-8") as pf:
            pf.write(f"{base}|STAGE {msg}")
    except OSError:
        pass

def finalize(a, pkg, base, ddir, work, stamp, vi, rc, text, t0):
    lf = open(os.path.join(ddir, "imaging.log"), "a", encoding="utf-8")
    notes = [a.notes] if a.notes else []
    forced = False
    def run(cmd):
        lf.write(f"=== {now()} {' '.join(cmd)}\n")
        lf.flush()
        r = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
        out = "\n".join(l for l in (r.stdout + r.stderr).splitlines() if not re.search(r"LBA:\s+\d+/\d+", l))
        lf.write(out + f"\n=== exit code {r.returncode}\n")
        lf.flush()
        return r.returncode, r.stdout
    scram = os.path.join(work, base + ".scram")
    if rc != 0 and os.path.exists(scram) and "data errors detected" in text and media_present():
        # recovery pass: re-read only the bad sectors slowly (slower spin often reads marginal areas)
        # scratched discs: several speeds (a scratch that fails at one spin speed often reads at another),
        # more retries on the slowest pass, subchannel refined too, and a sector is only replaced
        # when the new read is completely C2-error free (never swap good data for a worse read)
        speeds = [8, 4, 2, 1] if getattr(a, "deep", False) else [4]
        for i, sp in enumerate(speeds, 1):
            stage(base, f"Recovery pass {i}/{len(speeds)}: re-reading damaged sectors at {sp}x")
            tries = RETRIES * 3 if sp == 1 else RETRIES
            run([REDUMPER, "refine", f"--drive={DRIVE}", f"--speed={sp}", f"--retries={tries}",
                 "--refine-subchannel", "--refine-sector-mode", "--overread-leadout",
                 f"--image-path={work}", f"--image-name={base}"])
            rc, o = run([REDUMPER, "split", "--overwrite", f"--image-path={work}", f"--image-name={base}"])
            text += o
            if rc == 0:
                notes.append(f"recovery pass {i} at {sp}x read the remaining bad sectors")
                break
    if rc != 0 and os.path.exists(scram) and "data errors detected" in text:
        # bounded retries already spent; keep every readable sector and mark the image as having errors
        rc, o = run([REDUMPER, "split", "--force-split", "--overwrite", f"--image-path={work}", f"--image-name={base}"])
        text += o
        forced = True
    redump_info = None
    if rc == 0 and os.path.exists(os.path.join(work, base + ".cue")):
        stage(base, "Checking against redump.org database")
        redump_info = redump_verify(work, base, text, run, forced, notes)
    m = re.findall(r"SCSIs?:\s*(\d+),\s*C2s?:\s*(\d+),\s*Q:\s*(\d+)", text)
    scsi, c2, q = (int(x) for x in m[-1]) if m else (0, 0, 0)
    skipped = max([int(x) for x in re.findall(r"sectors: \{SKIP: (\d+)", text)] or [0])
    c2sec = max([int(x) for x in re.findall(r"sectors: \{SKIP: \d+, C2: (\d+)", text)] or [0])
    bad_tracks = sorted(set(re.findall(r"errors detected, track: (\d+)", text)))
    errs_txt = f"unreadable_sectors={skipped} c2_sectors={c2sec} scsi_samples={scsi} c2_samples={c2} subchannel_q={q}"
    if bad_tracks:
        notes.append(f"unreadable sectors in track(s) {', '.join(bad_tracks)} after {RETRIES} retries"
                     + ("; split forced, missing samples filled" if forced else ""))
    cue = os.path.join(work, base + ".cue")
    fmt, img_name, size, digest, verified = "", "", 0, "", False
    if rc == 0 and os.path.exists(cue):
        tracks = parse_cue(cue)
        bins = sorted(f for f in os.listdir(work) if f.endswith(".bin"))
        want = getattr(a, "format", "auto")
        single = len(tracks) == 1 and tracks[0] in ("MODE1/2352", "MODE2/2352") and len(bins) == 1
        if want == "iso" and not single and tracks[0] in ("MODE1/2352", "MODE2/2352"):
            # mixed-mode disc as ISO: data track -> ISO, music tracks -> WAV, exact BIN/CUE master kept alongside
            stage(base, "Writing ISO + WAV audio tracks")
            fmt = "ISO + WAV (BIN/CUE master kept)"
            img_name = base + ".iso"
            iso = os.path.join(ddir, img_name)
            bin_to_iso(os.path.join(work, bins[0]), iso, tracks[0])
            adir = os.path.join(ddir, "audio")
            os.makedirs(adir, exist_ok=True)
            for b_, t_ in zip(bins[1:], tracks[1:]):
                if t_ == "AUDIO":
                    write_wav(os.path.join(work, b_), os.path.join(adir, b_[:-4] + ".wav"))
            mdir = os.path.join(ddir, "master_bincue")
            os.makedirs(mdir, exist_ok=True)
            for f in [base + ".cue"] + bins:
                shutil.move(os.path.join(work, f), os.path.join(mdir, f))
            size = os.path.getsize(iso)
            digest = sha256(iso)
            stage(base, "Verifying: second read of the data track")
            dh, got = device_hash(size)
            verified = got > 0 and dh == prefix_hash(iso, got)
            notes.append(f"{len(tracks)} tracks; data track as ISO, {len(tracks) - 1} music tracks as WAV in audio/, exact BIN/CUE master in master_bincue/")
            notes.append("data verified by second read through Windows" if verified else "second read through Windows did NOT match")
            single = None
        if single and want in ("auto", "iso"):
            fmt = "ISO"
            img_name = base + ".iso"
            iso = os.path.join(ddir, img_name)
            bin_to_iso(os.path.join(work, bins[0]), iso, tracks[0])
            size = os.path.getsize(iso)
            digest = sha256(iso)
            stage(base, "Verifying: second read of the disc")
            dh, got = device_hash(size)
            ph = prefix_hash(iso, got) if got != size else digest
            verified = dh == ph
            notes.append("data verified by second read through Windows" if verified else "second read through Windows did NOT match")
        elif single is not None:
            fmt = "BIN/CUE"
            img_name = base + ".cue"
            for f in [base + ".cue"] + bins:
                shutil.move(os.path.join(work, f), os.path.join(ddir, f))
            size = sum(os.path.getsize(os.path.join(ddir, f)) for f in bins)
            digest = sha256(os.path.join(ddir, bins[0])) if len(bins) == 1 else "; ".join(
                f"{f}={sha256(os.path.join(ddir, f))}" for f in bins)
            notes.append(f"{len(tracks)} tracks: {', '.join(sorted(set(tracks)))}")
            if tracks[0] in ("MODE1/2352", "MODE2/2352"):
                t1 = os.path.join(ddir, bins[0])
                n = os.path.getsize(t1) // 2352 * 2048
                stage(base, "Verifying: second read of the data track")
                dh, got = device_hash(n)
                verified = got > 0 and dh == bin_data_hash(t1, tracks[0], got)
                notes.append((f"data track verified by second read through Windows ({got // 2048} of {n // 2048} sectors)") if verified else "data track second read did NOT match")
            else:
                verified = True
        if redump_info and redump_info.get("redump_game"):
            status = "VERIFIED"  # bit-identical to the redump.org reference dump
        else:
            status = "VERIFIED" if (verified and not forced and skipped == 0 and c2 == 0 and c2sec == 0) else "COMPLETED_WITH_ERRORS"
        # exact-copy evidence: per-file CRC32/MD5/SHA-1/SHA-256 manifest + .dat
        stage(base, "Writing hash manifest (CRC32 / MD5 / SHA-1 / SHA-256)")
        outs = [os.path.join(ddir, f) for f in sorted(os.listdir(ddir)) if f.endswith((".iso", ".bin", ".cue"))]
        outs += [os.path.join(ddir, "audio", f) for f in sorted(os.listdir(os.path.join(ddir, "audio")))] if os.path.isdir(os.path.join(ddir, "audio")) else []
        for sub in ("master_bincue",):
            sd = os.path.join(ddir, sub)
            outs += [os.path.join(sd, f) for f in sorted(os.listdir(sd))] if os.path.isdir(sd) else []
        write_hash_manifest(ddir, base, outs, a.title)
        if fmt == "ISO" or fmt.startswith("ISO +"):
            stage(base, "Mount test: comparing every file in the ISO with the disc")
            mt = mount_test(os.path.join(ddir, base + ".iso"))
            notes.append(mt["summary"])
            if not mt["ok"] and status == "VERIFIED" and "could not run" not in mt["summary"]:
                status = "COMPLETED_WITH_ERRORS"
        if want != "zip":
            isop = os.path.join(ddir, base + ".iso")
            for extra in (protection_scan(ddir, base, isop, {}), make_recovery(ddir, base), make_chd(ddir, base)):
                if extra:
                    notes.append(extra["note"])
        if want == "zip" and fmt == "BIN/CUE":
            stage(base, "Packing ZIP and testing every member CRC")
            members = [os.path.join(ddir, f) for f in [base + ".cue"] + bins]
            zp = os.path.join(ddir, base + ".zip")
            if make_zip(zp, members + [os.path.join(ddir, base + ".hashes.txt")]):
                for f in members:
                    os.remove(f)
                notes.append(f"packed as ZIP ({len(members)} files, CRC-tested); hashes in {base}.hashes.txt are for the files inside")
                fmt, img_name, size, digest = "ZIP (BIN/CUE)", base + ".zip", os.path.getsize(zp), sha256(zp)
            else:
                notes.append("ZIP test failed; loose BIN/CUE kept")
        side = os.path.join(ddir, "redumper")
        os.makedirs(side, exist_ok=True)
        for f in os.listdir(work):
            src = os.path.join(work, f)
            if (status == "VERIFIED" and f.endswith((".scram", ".state", ".scrap"))) or (fmt == "ISO" and f.endswith(".bin")):
                os.remove(src)
            else:
                shutil.move(src, os.path.join(side, f))
        os.rmdir(work)
    else:
        kept = os.listdir(work) if os.path.isdir(work) else []
        if kept:
            status = "PARTIAL"
            fail = os.path.join(ddir, f"_failed_attempt_{stamp}")
            if os.path.abspath(work) != os.path.abspath(fail):
                os.rename(work, fail)
            notes.append(f"redumper exit {rc}; partial files kept in {os.path.basename(fail)}")
        else:
            status = "FAILED"
            if os.path.isdir(work):
                os.rmdir(work)
            notes.append(f"redumper exit {rc}; no output")
    lf.close()
    row = {"software_package": pkg, "title": a.title, "disc_number": a.disc,
           "disc_kind": a.kind, "volume_label": vi["label"], "volume_serial": vi["serial"],
           "drive_letter": DRIVE, "image_filename": img_name, "image_format": fmt,
           "image_size_bytes": size, "sha256": digest, "imaging_date": now(),
           "verification_status": status, "read_errors": errs_txt,
           "retry_limit": RETRIES, "notes": "; ".join(notes),
           "redump": (redump_info or {}).get("summary", "not checked")}
    with open(os.path.join(ddir, "metadata.txt"), "w", encoding="utf-8") as f:
        for k in FIELDS:
            f.write(f"{k}: {row[k]}\n")
        f.write(f"filesystem: {vi['filesystem']}\nimaging_software: {REDUMPER_VER} "
                f"(disc --retries={RETRIES}{', split --force-split' if forced else ''}), verification by cdarchive.py\n"
                f"elapsed_seconds: {int(time.time() - t0)}\n")
    append_inventory(row)
    update_pkg_md(pkg, a.title)
    log_session(f"END {pkg} disc {a.disc:02d}: {status} {fmt} {size} bytes")
    cmd_report(None)
    print("RESULT", json.dumps(row), flush=True)
    return row


def cmd_adopt(a):
    """Finish an earlier attempt whose dump completed but whose split failed."""
    pkg = norm(a.package)
    nn = f"{a.disc:02d}"
    base = f"{pkg}_Disc_{nn}"
    ddir = os.path.join(ROOT, pkg, f"Disc_{nn}")
    work = a.workdir
    text = read_text(os.path.join(ddir, "imaging.log"), 50 << 20)
    vi = volume_info() or {"label": "", "serial": "", "filesystem": ""}
    log_session(f"ADOPT earlier dump for {pkg} disc {nn} from {os.path.basename(work)}")
    finalize(a, pkg, base, ddir, work, os.path.basename(work).replace("_failed_attempt_", ""), vi, 1, text, time.time())


def append_inventory(row):
    """One row per disc: a new attempt replaces the earlier row (attempt history stays in imaging.log / SESSION_LOG.md)."""
    if row.get("verification_status") != "FAILED":
        remember_disc(row.get("volume_label"), row.get("volume_serial"), row.get("title"), row.get("software_package"))
    with hostos.file_lock(INV):                        # the app may be filing a download at the same moment
        rs = [r for r in rows() if not (r["software_package"] == row["software_package"]
                                         and str(r["disc_number"]) == str(row["disc_number"]))]
        rs.append(row)
        tmp = f"{INV}.{os.getpid()}.tmp"
        with open(tmp, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, FIELDS, extrasaction="ignore")
            w.writeheader()
            w.writerows(rs)
        os.replace(tmp, INV)


def recheck_standard_reads():
    """Give discs saved by standard reads before 0.16.5 the status 0.16.5 gives (Files verified when no file
    or folder is hit, the mount test passed and both passes agree), from their saved result and the mount test
    line in their library row: no disc needed. Discs with music are left alone (their proof isn't saved).
    Returns ["<package> disc <n>: <status>", ...] for the discs it changed."""
    changed = []
    with hostos.file_lock(INV):
        rs = rows()
        for r in rs:
            if r.get("verification_status") != "COMPLETED_WITH_ERRORS":
                continue
            try:
                d = os.path.join(ROOT, r["software_package"], f"Disc_{int(r['disc_number']):02d}")
            except (TypeError, ValueError):
                continue
            path = os.path.join(d, "standard_read.json")
            if os.path.exists(os.path.join(d, "read_result.json")) or not os.path.exists(path):
                continue
            try:
                with open(path, encoding="utf-8") as f:
                    sr = json.load(f)
            except (OSError, ValueError):
                continue
            mt_ok = "mount test passed:" in (r.get("notes") or "")
            st = standard_status(sr, sr.get("impact"), mt_ok, False, music_ok=False)
            if st == r["verification_status"]:
                continue
            r["verification_status"] = st
            r["notes"] = "; ".join(x for x in (r.get("notes"), f"status rechecked by {APP_VERSION}: no file or folder "
                                               "is on an unreadable sector") if x)
            sr["status"] = st
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(sr, f, indent=1, default=str)
            os.replace(tmp, path)
            changed.append(f"{r['software_package']} disc {r['disc_number']}: {st}")
        if changed:
            tmp = f"{INV}.{os.getpid()}.tmp"
            with open(tmp, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, FIELDS, extrasaction="ignore")
                w.writeheader()
                w.writerows(rs)
            os.replace(tmp, INV)
    for c in changed:
        log_session(f"RECHECK {c} (saved standard read, no disc needed)")
    return changed


class MountCheckError(ValueError):
    pass


def mount_check_saved(pkg, disc):
    """Compare a disc saved with standard reads with the same disc in the drive (the mount test only, about a
    minute) and give it the status a read would give: a saved image whose mount test failed or could not run
    becomes Files verified without reading the disc again. Returns (old status, new status, mount test line)."""
    nn = f"{int(disc):02d}"
    base = f"{pkg}_Disc_{nn}"
    d = os.path.join(ROOT, pkg, f"Disc_{nn}")
    row = next((r for r in rows() if r["software_package"] == pkg and str(r["disc_number"]) == str(int(disc))), None)
    path, iso = os.path.join(d, "standard_read.json"), os.path.join(d, base + ".iso")
    if not row or not os.path.exists(path) or not os.path.exists(iso):
        raise MountCheckError(f"{pkg} disc {int(disc)} has no saved standard read with an ISO to check")
    if os.path.exists(os.path.join(d, "read_result.json")):
        raise MountCheckError(f"{pkg} disc {int(disc)} was saved by a deep read: use Re-check instead")
    vi = volume_info()
    label, serial = (row.get("volume_label") or "").strip(), (row.get("volume_serial") or "").strip()
    if not vi or (vi.get("label") or "").strip().lower() != label.lower() or \
            (serial and vi.get("serial") and vi["serial"].upper() != serial.upper()):
        raise MountCheckError(f"put {row.get('title') or pkg} disc {int(disc)} in the drive first "
                              f"(the drive holds {(vi or {}).get('label') or 'no disc'})")
    with open(path, encoding="utf-8") as f:
        sr = json.load(f)
    stage(base, "Mount test: comparing every file in the saved ISO with the disc")
    mt = mount_test(iso)
    was = row.get("verification_status", "")
    now = was
    if was == "COMPLETED_WITH_ERRORS":
        now = standard_status(sr, sr.get("impact"), mt["ok"], False, music_ok=False)
    parts = [x for x in str(row.get("notes") or "").split("; ") if x and not x.lstrip().startswith("mount test")]
    row = dict(row, verification_status=now, notes="; ".join(parts[:1] + [mt["summary"]] + parts[1:]))
    append_inventory(row)
    if now != was:
        sr["status"] = now
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(sr, f, indent=1, default=str)
        os.replace(tmp, path)
    update_pkg_md(pkg, row.get("title") or pkg)
    log_session(f"mount check {pkg} disc {nn} against the disc: {mt['summary']}; {was} -> {now}")
    return was, now, mt["summary"]


def cmd_mountcheck(a):
    pkg = norm(a.package)
    try:
        was, now, line = mount_check_saved(pkg, a.disc)
    except MountCheckError as e:
        stage(f"{pkg}_Disc_{a.disc:02d}", f"Not checked: {e}")
        print("MOUNTCHECK", json.dumps({"ok": False, "message": str(e)}), flush=True)
        sys.exit(2)
    if now != was:
        cmd_report(None)
    stage(f"{pkg}_Disc_{a.disc:02d}", f"Finished: {line}" + (f"; now {now.replace('_', ' ').lower()}" if now != was else ""))
    print("MOUNTCHECK", json.dumps({"ok": True, "was": was, "now": now, "line": line}), flush=True)


def rows():
    if not os.path.exists(INV):
        return []
    with open(INV, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


BADGE = {"VERIFIED": "✅ VERIFIED", "REPAIRED": "🛠️ REPAIRED", "PROTECTED": "🔒 PROTECTED",
         "FILES_VERIFIED": "✅ FILES VERIFIED",
         "COMPLETED_WITH_ERRORS": "⚠️ COMPLETED_WITH_ERRORS",
         "PARTIAL": "🟧 PARTIAL", "FAILED": "❌ FAILED", "FILES_ONLY": "🗂️ FILES ONLY"}


def update_pkg_md(pkg, title, complete=None, expected=None):
    path = os.path.join(ROOT, pkg, "SOFTWARE_METADATA.md")
    state_file = os.path.join(ROOT, pkg, ".package_state.json")
    st = json.load(open(state_file)) if os.path.exists(state_file) else {"title": title, "status": "IN_PROGRESS"}
    if complete:
        st["status"], st["closed"], st["expected"] = "COMPLETE", now(), expected
    json.dump(st, open(state_file, "w"))
    rs = [r for r in rows() if r["software_package"] == pkg]
    lines = [f"# {st['title']}", "",
             f"> [!{'TIP' if st['status'] == 'COMPLETE' else 'NOTE'}]",
             f"> Package status: **{st['status']}**" + (f" (closed {st.get('closed')})" if st.get('closed') else ""),
             "", "## Discs", "",
             "| Disc | Kind | Volume label | Serial | Image | Format | Size (MB) | Status | Read errors |",
             "|---|---|---|---|---|---|---|---|---|"]
    for r in rs:
        lines.append(f"| {r['disc_number']} | {r['disc_kind']} | `{r['volume_label']}` | {r['volume_serial']} | "
                     f"`{r['image_filename']}` | {r['image_format']} | "
                     f"{int(r['image_size_bytes'] or 0) / 1048576:.1f} | {BADGE.get(r['verification_status'])} | {r['read_errors']} |")
    lines += ["", "## Hashes (SHA-256)", "", "```text"]
    lines += [f"Disc {r['disc_number']}  {r['sha256']}" for r in rs]
    lines += ["```", "", "## Notes", ""]
    lines += [f"- Disc {r['disc_number']}: {r['notes'] or '(none)'}" for r in rs]
    fc = [r for r in rs if r.get("files_copy")]
    if fc:
        lines += ["", "## 🗂️ File copies", "", "Readable files copied from discs that did not image cleanly "
                  "(details in each `Disc_NN_SALVAGE_REPORT.md`):", ""]
        lines += [f"- Disc {r['disc_number']}: {r['files_copy']}" for r in fc]
    open(path, "w", encoding="utf-8").write("\n".join(lines) + "\n")


def close_if_complete(pkg, expected):
    """After a read of a game told "N discs": close it once discs 1..N are all read, else remember N."""
    rs = [r for r in rows() if r["software_package"].lower() == pkg.lower()]
    pkg = rs[0]["software_package"] if rs else pkg
    title = rs[0]["title"] if rs else pkg
    done = {int(r["disc_number"]) for r in rs if r["verification_status"] != "FAILED" and str(r["disc_number"]).isdigit()}
    if all(i in done for i in range(1, expected + 1)):
        update_pkg_md(pkg, title, complete=True, expected=expected)
        log_session(f"CLOSE package {pkg}: all {expected} discs read")
        try:
            cmd_report(None)
        except Exception as e:
            applog(f"library report not rebuilt: {e!r}", "WARN")
        return True
    sf = os.path.join(ROOT, pkg, ".package_state.json")
    if os.path.isdir(os.path.dirname(sf)):
        try:
            st = json.load(open(sf, encoding="utf-8"))
        except (OSError, ValueError):
            st = {"title": title, "status": "IN_PROGRESS"}
        st["expected"] = expected
        json.dump(st, open(sf, "w", encoding="utf-8"))
    return False


def cmd_finish(a):
    pkg = norm(a.package)
    rs = [r for r in rows() if r["software_package"] == pkg]
    if not rs and not os.path.isdir(os.path.join(ROOT, pkg)):
        applog(f"finish refused: no game {pkg} in the library", "WARN")
        print(f"ERROR there is no game named {pkg} in the library (was it renamed or moved?)", flush=True)
        sys.exit(6)
    nums = sorted({int(r["disc_number"]) for r in rs})
    missing = [n for n in range(1, (a.expected or max(nums or [0])) + 1) if n not in nums]
    title = rs[0]["title"] if rs else a.package
    update_pkg_md(pkg, title, complete=True, expected=a.expected or len(nums))
    log_session(f"CLOSE package {pkg}: discs {nums}, missing {missing}")
    cmd_report(None)
    print(json.dumps({"package": pkg, "discs": nums, "missing": missing,
                      "statuses": [r["verification_status"] for r in rs]}))


def _set_read_args(a, n, mode):
    """Command line that reads disc n of a set with the chosen engine, ejecting it when saved."""
    base = ["--package", a.package, "--disc", str(n), "--title", a.title, "--kind", a.kind,
            "--discs", str(a.discs)] + (["--notes", a.notes] if a.notes else [])
    if mode == "standard":
        return ["standard"] + base + ["--eject"]
    if mode == "raw":
        return ["image"] + base + ["--eject"]
    return ["deep"] + base + ["--plan", _cfg.get("read_plan", "deep"), "--budget", str(int(_cfg.get("reread_minutes", 90))), "--eject"]


def _wait_for_disc(ask=input, timeout=900):
    """Wait for a disc after the user says it's in. Returns (label, serial), or None to skip/stop."""
    while True:
        ans = ask("  Press Enter when the disc is in and the tray is shut (s = skip this disc, q = stop): ").strip().lower()
        if ans in ("q", "s"):
            return ans
        end = time.time() + timeout
        while time.time() < end:
            if media_present():
                vi = volume_info()
                if vi:
                    return vi["label"], vi["serial"]
            st = tray_state()
            if st == "open":
                print("  The tray is still open: " + discset.CLOSE_BY_HAND + ".", flush=True)
                break
            time.sleep(3)
        else:
            print("  No disc found.", flush=True)


def cmd_set(a, ask=input, read=None):
    """Guided multi-disc game on the command line: for each disc still missing, ask for it, read it into the
    same game (with the station's read engine), eject it, and close the game after the last one."""
    if not 2 <= a.discs <= 99:
        sys.exit("A disc set has 2 to 99 discs; for one disc use the normal read.")
    a.package = norm(a.package)
    mode = a.mode or _cfg.get("read_mode", "deep")
    read = read or (lambda args: subprocess.run([sys.executable, "-u", os.path.abspath(__file__)] + args).returncode)
    skipped = []
    log_session(f"SET {a.package}: {a.discs} discs, {mode} reads")
    while True:
        st = discset.status({"package": a.package, "title": a.title, "expected": a.discs, "skipped": skipped}, rows())
        if st["over"]:
            break
        n = st["next"]
        print(f"\nDisc {n} of {a.discs} ({a.title}): put it in the tray and {discset.CLOSE_BY_HAND}.", flush=True)
        got = _wait_for_disc(ask)
        if got == "q":
            print(f"Stopped. Discs read so far: {st['done'] or 'none'}. Run the same command again to carry on.")
            return
        if got == "s":
            skipped.append(n)
            continue
        bad = discset.check_disc(st, got[0], got[1], rows())
        if bad:
            print("  " + bad[1], flush=True)
            if bad[0] == "again":
                cmd_eject(None)
                continue
            if ask(f"  Read it as disc {n} anyway? (y/N): ").strip().lower() != "y":
                continue
        code = read(_set_read_args(a, n, mode))
        if code:
            print(f"  Disc {n} did not save (exit {code}). Clean it and put it back in, or press s to skip it.", flush=True)
    st = discset.status({"package": a.package, "title": a.title, "expected": a.discs, "skipped": skipped}, rows())
    if st["complete"]:
        close_if_complete(a.package, a.discs)
        print(f"\nAll {a.discs} discs of {a.title} are read: the game is closed.")
    else:
        cmd_finish(argparse.Namespace(package=a.package, expected=a.discs))
        print(f"\n{a.title} is closed without disc(s) {st['missing']} (skipped).")


def cmd_move(a):
    """Library: rename a game (no --disc) or move one disc into another game."""
    import libmove
    src, dst = a.package, norm(a.to)
    try:
        if a.disc is None:
            libmove.rename_game(LIB, src, dst, a.title)
            if hostos.LINUX and src != dst:
                try:
                    import winerun
                    winerun.rename_launcher(src, dst, a.title or dst)
                except OSError as e:
                    applog(f"menu entry of {src} not renamed: {e}", "WARN")
            msg = f"Renamed {src} to {dst}" + (f" ({a.title})" if a.title else "")
        else:
            libmove.move_disc(LIB, src, a.disc, dst, a.to_disc or a.disc, a.title or None)
            msg = f"Moved disc {a.disc} of {src} to disc {a.to_disc or a.disc} of {dst}"
    except (libmove.MoveError, OSError) as e:
        applog(f"move refused: {e}", "WARN")
        print(f"MOVE FAILED: {e}")
        sys.exit(4)
    for w in libmove.SIDE_ERRORS:
        applog(f"after the move: {w}", "WARN")
        msg += f"; {w}: close the program using it and move it by hand"
    for r in rows():
        if r["software_package"] == dst and r.get("verification_status") != "FAILED":
            remember_disc(r.get("volume_label"), r.get("volume_serial"), r.get("title"), dst)   # the new name sticks
    for pkg in {dst, src}:
        rs = [r for r in rows() if r["software_package"] == pkg]
        if os.path.isdir(os.path.join(ROOT, pkg)):
            update_pkg_md(pkg, (rs[0]["title"] if rs else a.title) or pkg)
    log_session(msg)
    applog(msg, "EVENT")
    try:
        cmd_report(None)
    except Exception as e:                      # the move is done; a stale summary report must not undo that
        applog(f"library report not rebuilt after the move: {e!r}", "WARN")
    print(json.dumps({"ok": True, "message": msg, "package": dst}))


DPM_NAMES = ("SecuROM", "StarForce")
BETTER_DRIVE = ("a drive that reads data sectors as audio (scrambled reads) with redumper, such as a Plextor "
                "PX-760A/716A or an ASUS BW-16D1HT with redumper-compatible firmware")


def rescan_reasons(res):
    """Why a saved disc should be read again later with a better drive, from its read_result.json; [] when the
    copy is already as good as a disc copy gets (bit-identical to redump.org, or verified with nothing missing)."""
    tracks = res.get("redump_tracks") or []
    if tracks and all(tracks):
        return []
    out = []
    prot = res.get("protection") or {}
    names = " ".join([prot.get("name") or ""] + list((res.get("protection_scan") or {}).get("protections") or []))
    if prot.get("dpm") or any(n.lower() in names.lower() for n in DPM_NAMES):
        out.append("its copy protection (SecuROM / StarForce) is in the disc's physical layout, which a BIN/CUE "
                   "from this drive can't hold: redumper's DPM support and a Plextor drive can record it")
    if prot.get("unreadable") or prot.get("not_read") or res.get("status") == "PROTECTED":
        n = int(prot.get("unreadable") or 0) + int(prot.get("not_read") or 0)
        out.append((f"{n:,} copy-protection sectors" if n else "its copy-protection sectors")
                   + " are blank in this copy (the drive refuses them); " + BETTER_DRIVE + " copies them exactly")
    import diagnose
    bad = int(res.get("bad_sectors") or 0) - diagnose.written_gaps(res)
    if bad > 0:
        out.append(f"{bad:,} damaged sector(s) could not be read; another drive often reads "
                   "different spots, so a second read can fill them in")
    return out


def rescan_list():
    """[(package, disc, reasons)] for every saved original disc that should be read again with a better drive."""
    out = []
    if not os.path.isdir(ROOT):
        return out
    for pkg in sorted(os.listdir(ROOT)):
        pdir = os.path.join(ROOT, pkg)
        if not os.path.isdir(pdir):
            continue
        for dname in sorted(os.listdir(pdir)):
            f = os.path.join(pdir, dname, "read_result.json")
            if not dname.startswith("Disc_") or not os.path.isfile(f):
                continue
            try:
                res = json.load(open(f, encoding="utf-8"))
            except (OSError, ValueError):
                continue
            why = rescan_reasons(res)
            if why:
                out.append((pkg, dname[5:], why))
    return out


def cmd_report(a):
    try:
        recheck_standard_reads()
    except Exception as e:                       # noqa: BLE001  the report must still be written
        applog(f"recheck of standard reads failed: {e!r}", "WARN")
    rs = rows()
    du = shutil.disk_usage("C:\\" if hostos.WINDOWS else (LIB if os.path.isdir(LIB) else os.path.expanduser("~")))
    total = sum(int(r["image_size_bytes"] or 0) for r in rs)
    pk = {}
    for r in rs:
        pk.setdefault(r["software_package"], []).append(r)
    if hostos.WINDOWS:
        drive = ps(f"Get-CimInstance Win32_CDROMDrive | ? Drive -eq '{DRIVE}' | % {{ $_.Name + ' (firmware ' + $_.MfrAssignedRevisionLevel + ')' }}")
        osv = ps("(Get-CimInstance Win32_OperatingSystem) | % { $_.Caption + ' ' + $_.Version }")
    else:
        drive, osv = hostos.linux_drive_name(DRIVE), hostos.os_name()
    cnt = {s: sum(1 for r in rs if r["verification_status"] == s) for s in BADGE}
    L = ["# Archival Report", "", f"_Updated {now()}_", "",
         "> [!IMPORTANT]",
         f"> **{len(pk)}** packages · **{len(rs)}** disc images · **{cnt['VERIFIED'] + cnt['PROTECTED'] + cnt['FILES_VERIFIED']}** verified"
         + (f" ({cnt['PROTECTED']} copy-protected)" if cnt['PROTECTED'] else "") + " · "
         f"**{cnt['COMPLETED_WITH_ERRORS']}** with errors · **{cnt['PARTIAL'] + cnt['FAILED']}** partial/failed",
         "", "## System", "", "| Item | Value |", "|---|---|",
         f"| Computer | {os.environ.get('COMPUTERNAME') or __import__('socket').gethostname()} |",
         f"| {'Windows' if hostos.WINDOWS else 'System'} | {osv} |",
         f"| Optical drive | {DRIVE} {drive} |",
         f"| Imaging software | CD Archive Station {APP_VERSION} deep read (raw sectors + C2 + ECC repair); {REDUMPER_VER} for drives with scrambled reads |",
         f"| Archive location | `{LIB}` (original\\, fixed\\, patched\\, files\\) |",
         f"| Archive size | {total / 1073741824:.2f} GB |",
         f"| {'C:' if hostos.WINDOWS else 'Disk'} free | {du.free / 1073741824:.1f} GB of {du.total / 1073741824:.1f} GB |",
         "", "## Packages", "", "| Package | Discs | Formats | Statuses | Package state |", "|---|---|---|---|---|"]
    for p, prs in pk.items():
        sf = os.path.join(ROOT, p, ".package_state.json")
        state = json.load(open(sf))["status"] if os.path.exists(sf) else "IN_PROGRESS"
        L.append(f"| [{p}](original/{p}/SOFTWARE_METADATA.md) | {len(prs)} | "
                 f"{', '.join(sorted({r['image_format'] for r in prs}))} | "
                 f"{', '.join(BADGE.get(r['verification_status'], '') for r in prs)} | {state} |")
    bad = [r for r in rs if r["verification_status"] not in ("VERIFIED", "PROTECTED", "FILES_VERIFIED", "REPAIRED")]
    L += ["", "## Damaged, failed or partial discs", ""]
    L += [f"- **{r['software_package']}** disc {r['disc_number']}: {r['verification_status']} ({r['read_errors']}) {r['notes']}"
          for r in bad] or ["_None so far._"]
    later = rescan_list()
    L += ["", "## Read again later with a better drive", ""]
    L += [f"- **{p}** disc {int(n)}: " + "; ".join(why) for p, n, why in later] or ["_None: every copy is as good as this drive allows._"]
    try:
        with open(os.path.join(LIB, "RESCAN_LIST.md"), "w", encoding="utf-8") as fo:
            fo.write("# Discs to read again with a better drive\n\n"
                     f"_Updated {now()}. Keep these discs: a better drive can make a more complete copy._\n\n"
                     + ("\n".join(f"- [ ] **{p}** disc {int(n)}\n" + "".join(f"  - {w}\n" for w in why) for p, n, why in later)
                        or "_None._") + "\n")
    except OSError:
        pass
    open_pk = [p for p in pk if not os.path.exists(os.path.join(ROOT, p, ".package_state.json"))
               or json.load(open(os.path.join(ROOT, p, ".package_state.json")))["status"] != "COMPLETE"]
    L += ["", "## Outstanding", ""] + ([f"- {p} (package not closed yet)" for p in open_pk] or ["_Nothing open._"])
    open(REPORT, "w", encoding="utf-8").write("\n".join(L) + "\n")


def ioctl_eject():
    if not hostos.WINDOWS:
        try:
            import scsi
            with scsi.Drive(DRIVE) as d:
                if d.eject():
                    return True
        except OSError:
            pass
        try:
            return subprocess.run(["eject", DRIVE], capture_output=True, timeout=30).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False
    k = ctypes.windll.kernel32
    k.CreateFileW.restype = ctypes.c_void_p
    h = k.CreateFileW(r"\\.\%s" % DRIVE, 0xC0000000, 3, None, 3, 0, None)
    if h in (None, ctypes.c_void_p(-1).value):
        return False
    ret = ctypes.c_ulong()
    pmr = ctypes.c_ubyte(0)
    k.DeviceIoControl(ctypes.c_void_p(h), 0x2D4804, ctypes.byref(pmr), 1, None, 0, ctypes.byref(ret), None)  # allow removal
    ok = k.DeviceIoControl(ctypes.c_void_p(h), 0x2D4808, None, 0, None, 0, ctypes.byref(ret), None)  # eject
    k.CloseHandle(ctypes.c_void_p(h))
    return bool(ok)


EJECT_TIMEOUT = 60


def eject_after_read(base):
    """Open the tray after a saved read, within EJECT_TIMEOUT. A drive that stopped answering (seen after the long
    re-reads of Games Disk v1 disc 2) would otherwise keep the finished read open for good: the disc is saved, so
    the read ends and says how to free the drive. True when the tray opened."""
    def go():
        import scsi
        with scsi.Drive(DRIVE) as d:
            d.eject()
        return True
    try:
        done = call_bounded(go, EJECT_TIMEOUT)
    except Exception as e:                      # noqa: BLE001  the disc is saved: a stuck tray is not an error
        applog(f"eject failed: {e}", "WARN")
        return False
    if done is None:
        msg = (f"the drive {DRIVE} is not answering (it did not open the tray in {EJECT_TIMEOUT} s): the disc is saved; "
               "unplug the drive for a few seconds, plug it back in, then take the disc out")
        applog(msg, "WARN")
        log_session(f"EJECT drive {DRIVE}: FAILED, {msg}")
        stage(base, f"Saved. The drive stopped answering when asked to open the tray: unplug it for a few seconds")
        print("EJECT FAILED stuck", msg, flush=True)
        return False
    log_session(f"EJECT drive {DRIVE} after the read")
    return True


def cmd_eject(a):
    """Open the tray. Never hangs: a drive that stops answering is reported, and the app stays usable
    (unplugging the drive for a few seconds frees it)."""
    code = run_bounded([REDUMPER, "eject", f"--drive={DRIVE}"], EJECT_TIMEOUT) if os.path.exists(REDUMPER) else 1
    if code is None:
        msg = (f"the drive {DRIVE} is not answering (the eject program is stuck in its driver): unplug the drive "
               "for a few seconds, or restart the PC, then try again")
        applog(msg, "WARN")
        log_session(f"EJECT drive {DRIVE}: FAILED, {msg}")
        print("EJECT FAILED stuck", msg)
        return
    time.sleep(3)
    method = "redumper"
    if code != 0 or media_present():
        done = call_bounded(ioctl_eject, EJECT_TIMEOUT)
        if done is None:
            msg = f"the drive {DRIVE} is not answering: unplug it for a few seconds, then try again"
            applog(msg, "WARN")
            log_session(f"EJECT drive {DRIVE}: FAILED, {msg}")
            print("EJECT FAILED stuck", msg)
            return
        method = "ioctl" if done else "failed"
        time.sleep(3)
    ok = not media_present()
    log_session(f"EJECT drive {DRIVE} via {method}: {'ok' if ok else 'FAILED'}")
    print("EJECT", "OK" if ok else "FAILED", method, code)


def main():
    import activation
    import tools
    tools.MIRROR = (activation.portal(_cfg), None)   # helpers from the staff portal's copy first (public ones here)
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="c", required=True)
    sp.add_parser("status")
    w = sp.add_parser("wait"); w.add_argument("--timeout", type=int, default=600)
    sp.add_parser("inspect")
    i = sp.add_parser("image")
    i.add_argument("--package", required=True); i.add_argument("--disc", type=int, required=True)
    i.add_argument("--title", required=True); i.add_argument("--kind", default="install")
    i.add_argument("--notes", default="")
    i.add_argument("--format", choices=["auto", "iso", "bincue", "zip"], default="auto")
    i.add_argument("--deep", action="store_true", help="3 recovery passes at 8x, 4x, 1x")
    i.add_argument("--force", action="store_true", help="image even if the drive health check fails")
    i.add_argument("--no-salvage", action="store_true", help="do not copy files when the image is not clean")
    sv = sp.add_parser("salvage", help="copy every readable file from the disc")
    sv.add_argument("--package", required=True); sv.add_argument("--disc", type=int, required=True)
    sv.add_argument("--title", required=True); sv.add_argument("--kind", default="install"); sv.add_argument("--notes", default="")
    fl = sp.add_parser("fill", help="replace an incomplete file with an exact match found elsewhere")
    fl.add_argument("--package", required=True); fl.add_argument("--disc", type=int, required=True)
    fl.add_argument("--file", required=True, help="path inside the disc, as in the manifest")
    fl.add_argument("--candidate", required=True); fl.add_argument("--source", required=True, help="where the file came from (URL)")
    st = sp.add_parser("standard", help="ISO + WAV + CUE with standard reads (drives without raw read support)")
    st.add_argument("--package", required=True); st.add_argument("--disc", type=int, required=True)
    st.add_argument("--title", required=True); st.add_argument("--kind", default="install"); st.add_argument("--notes", default="")
    st.add_argument("--format", default="auto"); st.add_argument("--deep", action="store_true"); st.add_argument("--force", action="store_true")
    ad = sp.add_parser("adopt")
    ad.add_argument("--package", required=True); ad.add_argument("--disc", type=int, required=True)
    ad.add_argument("--title", required=True); ad.add_argument("--kind", default="install")
    ad.add_argument("--notes", default=""); ad.add_argument("--workdir", required=True)
    ad.add_argument("--format", choices=["auto", "iso", "bincue", "zip"], default="auto"); ad.add_argument("--deep", action="store_true")
    f = sp.add_parser("finish"); f.add_argument("--package", required=True)
    f.add_argument("--expected", type=int)
    dp = sp.add_parser("deep", help="direct drive reads: raw + C2, per-sector proof, ECC repair, re-read rounds")
    dp.add_argument("--package", required=True); dp.add_argument("--disc", type=int, required=True)
    dp.add_argument("--title", required=True); dp.add_argument("--kind", default="install"); dp.add_argument("--notes", default="")
    dp.add_argument("--plan", choices=["quick", "deep", "max"], default="deep")
    dp.add_argument("--budget", type=int, default=90, help="minutes allowed for re-read rounds")
    dp.add_argument("--eject", action="store_true")
    pv = sp.add_parser("prove", help="re-check saved discs with today's rules (run-out sectors, redump.org at its dump size)")
    pv.add_argument("--package"); pv.add_argument("--disc", type=int, default=1); pv.add_argument("--all", action="store_true")
    mc = sp.add_parser("mountcheck", help="compare a saved standard read with the same disc in the drive (mount test only)")
    mc.add_argument("--package", required=True); mc.add_argument("--disc", type=int, required=True)
    rf = sp.add_parser("refine", help="read only the damaged sectors of a saved deep read again")
    rf.add_argument("--package", required=True); rf.add_argument("--disc", type=int, required=True)
    rf.add_argument("--plan", choices=["quick", "deep", "max"], default="deep")
    rf.add_argument("--budget", type=int, default=90, help="minutes allowed")
    rf.add_argument("--area", action="store_true",
                    help="finish reading the copy protection area instead (what a time limit left unread)")
    rf.add_argument("--eject", action="store_true")
    rp = sp.add_parser("repair", help="fixed copy: fill unproven sectors from byte-proven copies of the files")
    rp.add_argument("--package", required=True); rp.add_argument("--disc", type=int, required=True)
    rp.add_argument("--source", action="append", default=[]); rp.add_argument("--ia", action="append", default=[])
    rp.add_argument("--auto", action="store_true", help="also search the Internet Archive by the game's title")
    pt = sp.add_parser("patch", help="patched copy: apply an official patch's files and build a new ISO")
    pt.add_argument("--package", required=True); pt.add_argument("--disc", type=int, required=True); pt.add_argument("--patch", required=True)
    ex = sp.add_parser("extract", help="copy the files out of a disc image into files\\")
    ex.add_argument("--package", required=True); ex.add_argument("--disc", type=int, required=True)
    ex.add_argument("--copy", choices=["original", "fixed", "patched"], default="original")
    mv = sp.add_parser("move", help="rename a game (no --disc) or move a disc into another game")
    mv.add_argument("--package", required=True); mv.add_argument("--to", required=True)
    mv.add_argument("--disc", type=int); mv.add_argument("--to-disc", type=int); mv.add_argument("--title", default="")
    hc = sp.add_parser("health", help="check every saved file against its checksums (bit rot)")
    hc.add_argument("--quick", action="store_true", help="compare file sizes only")
    hc.add_argument("--repair", action="store_true", help="repair damaged discs from their recovery files")
    va_ = sp.add_parser("vault", help="off-site vault on another disk: copy, verify or restore test")
    va_.add_argument("op", choices=["copy", "verify", "restore"]); va_.add_argument("--to", required=True)
    va_.add_argument("--count", type=int, default=5)
    rc_ = sp.add_parser("recovery", help="make PAR2 recovery files for a saved disc (or --all that have none)")
    rc_.add_argument("--package"); rc_.add_argument("--disc", type=int); rc_.add_argument("--all", action="store_true")
    mu_ = sp.add_parser("music", help="save the music tracks of a saved disc as FLAC files, proven lossless")
    mu_.add_argument("--package", required=True); mu_.add_argument("--disc", type=int, required=True)
    ch_ = sp.add_parser("chd", help="make a compact CHD copy of a saved disc (or --all that have none)")
    ch_.add_argument("--package"); ch_.add_argument("--disc", type=int); ch_.add_argument("--all", action="store_true")
    mc_ = sp.add_parser("musiccheck", help="check a saved disc's music tracks against AccurateRip and CTDB")
    mc_.add_argument("--package", required=True); mc_.add_argument("--disc", type=int, required=True)
    for p_ in (i, sv, st, dp):
        p_.add_argument("--discs", type=int, default=0, help="how many discs the game has (closes it after the last)")
    for p_ in (i, sv, st):
        p_.add_argument("--eject", action="store_true", help="eject the disc when it's done")
    gs_ = sp.add_parser("set", help="guided multi-disc game: asks for each disc, reads it, ejects it, closes the game")
    gs_.add_argument("--package", required=True); gs_.add_argument("--title", required=True)
    gs_.add_argument("--discs", type=int, required=True, help="how many discs the game has")
    gs_.add_argument("--kind", default="install"); gs_.add_argument("--notes", default="")
    gs_.add_argument("--mode", choices=["standard", "deep", "raw"], help="read engine (default: the station's setting)")
    sp.add_parser("report"); sp.add_parser("eject"); sp.add_parser("redump-update")
    a = ap.parse_args()
    fn = {"status": cmd_status, "wait": cmd_wait, "inspect": cmd_inspect, "image": cmd_image,
     "finish": cmd_finish, "set": cmd_set, "adopt": cmd_adopt, "salvage": cmd_salvage, "standard": cmd_standard, "fill": cmd_fill,
     "deep": cmd_deep, "refine": cmd_refine, "prove": cmd_prove, "mountcheck": cmd_mountcheck, "repair": cmd_repair, "patch": cmd_patch, "extract": cmd_extract, "report": cmd_report, "eject": cmd_eject, "move": cmd_move,
     "musiccheck": cmd_musiccheck, "music": cmd_music, "health": cmd_health, "vault": cmd_vault, "recovery": cmd_recovery, "chd": cmd_chd, "redump-update": lambda a: print("redump datfile:", redump.update())}[a.c]
    code = 0
    if a.c in AWAKE_COMMANDS:
        keep_awake()
    try:
        fn(a)
    except SystemExit as e:
        code = e.code
        if code not in (0, None):
            raise
    if a.c in ("image", "standard", "salvage") and getattr(a, "eject", False):
        try:
            cmd_eject(None)
        except Exception as e:                  # the disc is saved: a stuck tray is not an error
            applog(f"eject failed: {e!r}", "WARN")
    if a.c != "set" and getattr(a, "discs", 0) and a.discs > 1:
        try:
            close_if_complete(norm(a.package), a.discs)
        except Exception as e:                  # never let the bookkeeping spoil a finished read
            applog(f"could not update the game's disc count: {e!r}", "WARN")
    if code:
        sys.exit(code)


if __name__ == "__main__":
    main()
