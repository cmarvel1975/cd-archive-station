"""Helper programs the app downloads on first use, each checked before it is used.

* 7-Zip 26.06       opens patch archives: ZIP, CAB, LZH/LHA, ARJ, RAR, 7z, self-extracting EXE, MSI, ISO
* DOSBox Staging    runs DOS games and their installers with the CD image mounted (music tracks included)
* cloudflared       Cloudflare's tunnel program: gives library sharing a private https link without
                    port forwarding (a "quick tunnel": no Cloudflare account, nothing stored on a server)
* ProtectionScan    BinaryObjectScanner's copy-protection scanner (MIT licence): names the protection on a saved
                    disc image after a read (protscan.py)
* par2              par2cmdline-turbo (GPL-2, run as its own program): recovery files that repair a saved image
                    damaged on disk (recovery.py). Linux: the distribution's par2 package
* Game helpers      need admin, so they are installed together behind ONE Windows permission prompt:
  - WinCDEmu        virtual drive for BIN/CUE images with music tracks in Windows itself (signed driver)
  - DirectX 9       Microsoft's June 2010 runtime (d3dx9, xinput, xaudio): many 1998-2010 games need it
  - DirectPlay      Windows' own optional feature for late-90s games (mostly multiplayer)

Every download is compared with a SHA-256: GitHub's published digest where there is one, otherwise the
hash pinned below. A mismatch stops with nothing installed.
"""
import base64
import hashlib
import http.client
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import hostos  # noqa: E402

TOOLS = os.path.join(hostos.STATE, "tools")
UA = {"User-Agent": "CDArchiveStation"}
NO_WINDOW = hostos.NO_WINDOW

# Linux: the distribution's own packages (signed by Ubuntu / Fedora) instead of downloads.
LINUX_PACKAGES = {"7z": ("7zip", "7zip"), "dosbox": ("dosbox", "dosbox-staging"), "ffmpeg": ("ffmpeg", "ffmpeg-free"),
                  "wine": ("wine", "wine"), "clamscan": ("clamav", "clamav clamav-freshclam"),
                  "chdman": ("mame-tools", "mame-tools"), "par2": ("par2", "par2cmdline")}


def system_tool(*names):
    """First of names found on PATH (Linux), or None."""
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None


def install_hint(tool):
    """'sudo apt install 7zip' on Ubuntu, 'sudo dnf install 7zip' on Fedora."""
    deb, rpm = LINUX_PACKAGES.get(tool, (tool, tool))
    if shutil.which("dnf") or shutil.which("dnf5"):
        return f"sudo dnf install {rpm}"
    return f"sudo apt install {deb}"


def _need(tool, *names):
    p = system_tool(*(names or (tool,)))
    if not p:
        raise RuntimeError(f"{tool} is not installed. Install it with: {install_hint(tool)}")
    return p

SEVENZIP = {"tag": "26.06", "repo": "ip7z/7zip",
            "sevenzr": ("7zr.exe", "e80db2dad715a6c5adabe292d31ed54e11f4e9b99ca349827b50573b175891bc"),
            "full": ("7z2606-x64.exe", "9b697f65ecc2d9b0152f5ee96d72dde522a7827690349d9307935dacf40f42ec")}
WINCDEMU = {"url": "https://github.com/sysprogs/WinCDEmu/releases/download/v4.1/WinCDEmu-4.1.exe",
            "sha256": "c47763631d20120057766f2f71f781bf958e22712da4ac933b21db0d615dc93c", "signer": "Sysprogs OU"}
DIRECTX = {"url": "https://download.microsoft.com/download/8/4/A/84A35BF1-DAFE-4AE8-82AF-AD2AE20B6B14/directx_Jun2010_redist.exe",
           "sha256": "053f76dcbb28802e23341b6a787e3b0791c0fa5c8d4d011b1044172dbf89c73b", "signer": "Microsoft Corporation"}
HELPERS = ("wincdemu", "directx", "directplay")
DOSBOX_REPO = "dosbox-staging/dosbox-staging"
# Linux: one pinned build for every distribution (Ubuntu/Debian ship 0.74, Fedora 0.82). Its own libraries are
# inside the tarball. SHA-256 = GitHub's published digest for the asset (checked 2026-12-15).
DOSBOX_LINUX = {"version": "0.83.1",
                "url": "https://github.com/dosbox-staging/dosbox-staging/releases/download/v0.83.1/"
                       "dosbox-staging-linux-x86_64-v0.83.1.tar.xz",
                "sha256": "3c7c925e28a5c88ae9f9f1a315ad07d91176b135fbe5f6f240eeee148ed176b0"}
CLOUDFLARED_REPO = "cloudflare/cloudflared"
FFMPEG_REPO = "FFmpeg-Builds/FFmpeg-Builds"   # official FFmpeg Windows builds linked from ffmpeg.org (was BtbN/FFmpeg-Builds)
REDUMPER = {"tag": "b779", "repo": "superg/redumper",          # same build the Windows installer pins
            "linux-x64": "eea43366b83a46c9e7f0734daceaced29446950a96c33f510f4303803dbd2e70",
            "linux-arm64": "c37cd41d68fd354a4c920ccf0c20961401ea0def71a7d434a816e8008dc0fdb9"}


MAME = {"tag": "mame0289", "repo": "mamedev/mame",                  # chdman.exe comes out of MAME's own release
        "x64": ("mame0289b_x64.exe", "a1aa7912168c9d1b05e611906bc21b8b9be3935822aead36d12a1da363150b7d"),
        "arm64": ("mame0289b_arm64.exe", "f4cb463256c34b6772aee5bc553e770aca8204c31f1f947e849d8f8495bc6346")}


PROTECTIONSCAN_REPO = "SabreTools/BinaryObjectScanner"
PAR2_REPO = "animetosho/par2cmdline-turbo"


PROGRESS = None          # optional hook (bytes_so_far, total_or_0): the app shows a progress bar with it


# (portal address, function giving this PC's activation token or None). Set by the app at start: every helper
# download then comes from the staff portal's pinned copy first (portal/mirror.json); the outside site is the
# fallback when the portal has no copy or can't be reached. Each file is still checked as before.
MIRROR = None

RETRY_WAIT_S = 5         # pause before trying a download again (grows: 5 s, then 10 s)
TRIES = 3


def _from_portal(url, timeout):
    """Our staff portal's pinned copy of url, or None (no portal set, no copy, not allowed, or unreachable)."""
    if not MIRROR or not str(url).startswith("https://"):
        return None
    base, token = MIRROR
    h = dict(UA)
    try:
        t = token() if callable(token) else token
    except Exception:                                   # no keyring etc.: public copies still work
        t = None
    if t:
        h["Authorization"] = "Bearer " + t
    try:
        return _get_once(base.rstrip("/") + "/api/v1/mirror?url=" + urllib.parse.quote(url, safe=""), timeout, h)
    except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError):
        return None


def _get(url, timeout=120):
    """Download into memory, reporting progress through PROGRESS for anything bigger than a page.
    The staff portal's pinned copy is asked first (MIRROR). A dropped or stalled connection (or a 5xx from the
    server) is tried again, up to TRIES times in all; a missing file (404 etc.) is not."""
    data = _from_portal(url, timeout)
    if data is not None:
        return data
    for attempt in range(1, TRIES + 1):
        try:
            return _get_once(url, timeout)
        except urllib.error.HTTPError as e:
            if e.code < 500 or attempt == TRIES:
                raise
        except (urllib.error.URLError, OSError, http.client.HTTPException):
            if attempt == TRIES:
                raise
        time.sleep(RETRY_WAIT_S * attempt)


def _get_once(url, timeout, headers=None):
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers or UA), timeout=timeout) as r:
        total = int(r.headers.get("Content-Length") or 0)
        out, got, last = bytearray(), 0, 0.0
        while True:
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            out += chunk
            got += len(chunk)
            if PROGRESS and total > 1048576 and (time.time() - last > 0.25 or got == total):
                last = time.time()
                try:
                    PROGRESS(got, total)
                except Exception:                        # noqa: BLE001  a progress display must never break a download
                    pass
        return bytes(out)


def _check(data, want, what):
    got = hashlib.sha256(data).hexdigest()
    if want and got != want.lower():
        raise RuntimeError(f"{what}: download does not match its SHA-256 ({got[:16]}... vs {want[:16]}...). Nothing installed.")
    return got


def sevenzip():
    """Path to 7z.exe (full 7-Zip with all formats), downloading it on first use. Linux: the system's 7z."""
    if hostos.LINUX:
        return _need("7z", "7z", "7zz", "7za")
    exe = os.path.join(TOOLS, "7zip", "7z.exe")
    if os.path.exists(exe):
        return exe
    os.makedirs(os.path.join(TOOLS, "7zip"), exist_ok=True)
    base = f"https://github.com/{SEVENZIP['repo']}/releases/download/{SEVENZIP['tag']}/"
    name, sha = SEVENZIP["sevenzr"]
    zr = os.path.join(TOOLS, "7zip", name)
    data = _get(base + name)
    _check(data, sha, "7-Zip (7zr)")
    open(zr, "wb").write(data)
    name, sha = SEVENZIP["full"]
    inst = os.path.join(TOOLS, "7zip", name)
    data = _get(base + name)
    _check(data, sha, "7-Zip")
    open(inst, "wb").write(data)
    out = os.path.join(TOOLS, "7zip", "x")
    subprocess.run([zr, "x", inst, f"-o{out}", "-y"], capture_output=True, creationflags=NO_WINDOW, timeout=120)
    for f in ("7z.exe", "7z.dll", "License.txt"):
        if os.path.exists(os.path.join(out, f)):
            shutil.copy2(os.path.join(out, f), os.path.join(TOOLS, "7zip", f))
    hostos.rmtree(out, ignore_errors=True)
    os.remove(inst)
    if not os.path.exists(exe):
        raise RuntimeError("7-Zip could not be unpacked")
    return exe


def extract_archive(path, dest):
    """Unpack any archive 7-Zip understands (falls back to Python's zip support). Returns dest."""
    os.makedirs(dest, exist_ok=True)
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            for m in z.infolist():
                target = os.path.realpath(os.path.join(dest, m.filename))
                if not target.startswith(os.path.realpath(dest)):
                    continue       # never write outside dest
                z.extract(m, dest)
        return dest
    exe = sevenzip()
    r = subprocess.run([exe, "x", path, f"-o{dest}", "-y", "-snl-"], capture_output=True, text=True,
                       errors="replace", creationflags=NO_WINDOW, timeout=600)
    if r.returncode not in (0, 1):
        raise RuntimeError(f"could not open {os.path.basename(path)} as an archive: {r.stdout[-300:]}")
    return dest


def chdman():
    """Path to chdman (MAME's CHD tool) for importing .chd images. Linux: the mame-tools package. Windows: taken
    out of MAME's official release (pinned SHA-256) on first use; only chdman.exe is kept."""
    if hostos.LINUX:
        return _need("chdman")
    exe = os.path.join(TOOLS, "chdman", "chdman.exe")
    if os.path.exists(exe):
        return exe
    arch = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x64"
    name, sha = MAME[arch]
    data = _get(f"https://github.com/{MAME['repo']}/releases/download/{MAME['tag']}/{name}", timeout=600)
    _check(data, sha, "MAME (for chdman)")
    os.makedirs(os.path.dirname(exe), exist_ok=True)
    pkg = os.path.join(os.path.dirname(exe), name)
    open(pkg, "wb").write(data)
    try:
        r = subprocess.run([sevenzip(), "e", pkg, f"-o{os.path.dirname(exe)}", "chdman.exe", "-y"], capture_output=True,
                           text=True, errors="replace", creationflags=NO_WINDOW, timeout=600)
    finally:
        os.remove(pkg)
    if not os.path.exists(exe):
        raise RuntimeError("chdman could not be unpacked from MAME's release: " + (r.stdout or "")[-200:])
    return exe


def parse_dosbox_version(text):
    """(major, minor) from 'dosbox --version' output, or None."""
    m = re.search(r"version\s+(\d+)\.(\d+)", text or "", re.I)
    return (int(m.group(1)), int(m.group(2))) if m else None


_VERSIONS = {}


def tool_version(exe):
    """(major, minor) of a DOSBox program, asked once per path."""
    if exe not in _VERSIONS:
        try:
            r = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=20)
            _VERSIONS[exe] = parse_dosbox_version(r.stdout + r.stderr)
        except (OSError, subprocess.SubprocessError):
            _VERSIONS[exe] = None
    return _VERSIONS[exe]


def dosbox_bundled():
    """Linux: the pinned DOSBox Staging build this app downloaded, or None."""
    root = os.path.join(TOOLS, "dosbox")
    for dp, _, fs in os.walk(root):
        if "dosbox" in fs and os.access(os.path.join(dp, "dosbox"), os.X_OK):
            return os.path.join(dp, "dosbox")
    return None


def dosbox_download_linux():
    """Download the pinned DOSBox Staging tarball, check its SHA-256, unpack it under tools/dosbox."""
    import io
    import tarfile
    spec = DOSBOX_LINUX
    data = _get(spec["url"], 600)
    _check(data, spec["sha256"], "DOSBox Staging")
    root = os.path.join(TOOLS, "dosbox")
    tmp = root + ".part"
    hostos.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:xz") as t:
        for m in t.getmembers():
            name = os.path.normpath(m.name)
            if name.startswith(("..", "/")) or not (m.isfile() or m.isdir()):
                continue                                 # nothing outside the folder, no links or devices
            dest = os.path.join(tmp, name)
            if m.isdir():
                os.makedirs(dest, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with t.extractfile(m) as src, open(dest, "wb") as out:
                shutil.copyfileobj(src, out)
            os.chmod(dest, 0o755 if m.mode & 0o111 else 0o644)
    hostos.rmtree(root, ignore_errors=True)
    os.replace(tmp, root)
    with open(os.path.join(root, "VERSION.txt"), "w") as f:
        f.write(spec["version"])
    exe = dosbox_bundled()
    if not exe:
        raise RuntimeError("the DOSBox Staging download has no dosbox program in it")
    return exe


def dosbox():
    """Path to dosbox.exe (DOSBox Staging, portable), downloading the newest release on first use.
    Linux: the pinned DOSBox Staging build when downloaded, else the system's DOSBox, else download it."""
    if hostos.LINUX:
        return dosbox_bundled() or system_tool("dosbox-staging", "dosbox") or dosbox_download_linux()
    root = os.path.join(TOOLS, "dosbox")
    for dp, _, fs in os.walk(root):
        for f in fs:
            if f.lower() == "dosbox.exe":
                return os.path.join(dp, f)
    rel = json.loads(_get(f"https://api.github.com/repos/{DOSBOX_REPO}/releases/latest", 30))
    asset = next((a for a in rel.get("assets", []) if a["name"].startswith("dosbox-staging-windows-x64")
                  and a["name"].endswith(".zip")), None)
    if not asset:
        raise RuntimeError("no Windows download in the newest DOSBox Staging release")
    data = _get(asset["browser_download_url"], 300)
    want = str(asset.get("digest") or "").replace("sha256:", "")
    if not want:
        raise RuntimeError("GitHub published no checksum for DOSBox Staging; not installing an unchecked download")
    _check(data, want, "DOSBox Staging")
    os.makedirs(root, exist_ok=True)
    zp = os.path.join(root, asset["name"])
    open(zp, "wb").write(data)
    with zipfile.ZipFile(zp) as z:
        z.extractall(root)
    os.remove(zp)
    with open(os.path.join(root, "VERSION.txt"), "w") as f:
        f.write(rel.get("tag_name", ""))
    return dosbox()


def _authenticode_ok(path, subject):
    """True if Windows says the file carries a valid signature from `subject`."""
    ps = (f"$s = Get-AuthenticodeSignature -LiteralPath '{path}'; "
          "if ($s.Status -eq 'Valid') { $s.SignerCertificate.Subject }")
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True,
                       timeout=60, creationflags=NO_WINDOW)
    return subject.lower() in (r.stdout or "").lower()


def cloudflared():
    """Path to cloudflared.exe, downloading the newest official release on first use.

    Checked twice: GitHub's published SHA-256 for the file, and Cloudflare's code signature. Linux: an installed
    cloudflared, else Cloudflare's Linux build from the same release, checked against GitHub's SHA-256."""
    if hostos.LINUX and system_tool("cloudflared"):
        return system_tool("cloudflared")
    root = os.path.join(TOOLS, "cloudflared")
    exe = os.path.join(root, "cloudflared" if hostos.LINUX else "cloudflared.exe")
    if os.path.exists(exe):
        return exe
    rel = json.loads(_get(f"https://api.github.com/repos/{CLOUDFLARED_REPO}/releases/latest", 30))
    want_name = cloudflared_asset_name()
    asset = next((a for a in rel.get("assets", []) if a["name"] == want_name), None)
    if not asset:
        raise RuntimeError(f"no {want_name} download in the newest cloudflared release")
    want = str(asset.get("digest") or "").replace("sha256:", "")
    if not want:
        raise RuntimeError("GitHub published no checksum for cloudflared; not installing an unchecked download")
    data = _get(asset["browser_download_url"], 600)
    _check(data, want, "cloudflared")
    os.makedirs(root, exist_ok=True)
    tmp = exe + ".download"
    with open(tmp, "wb") as f:
        f.write(data)
    if hostos.LINUX:
        os.chmod(tmp, 0o755)
    elif not _authenticode_ok(tmp, "Cloudflare"):
        os.remove(tmp)
        raise RuntimeError("cloudflared is not signed by Cloudflare; not installing it")
    os.replace(tmp, exe)
    with open(os.path.join(root, "VERSION.txt"), "w") as f:
        f.write(rel.get("tag_name", ""))
    return exe


def redumper_arch(machine=None):
    import platform
    m = (machine or platform.machine()).lower()
    return "linux-arm64" if m in ("aarch64", "arm64") else "linux-x64"


def redumper_path():
    """Where redumper is on Linux: the user's own install first, else the copy this app downloaded, else None."""
    p = system_tool("redumper")
    if p:
        return p
    root = os.path.join(TOOLS, "redumper", REDUMPER["tag"])
    for dp, _, fs in os.walk(root):
        if "redumper" in fs:
            return os.path.join(dp, "redumper")
    return None


def redumper():
    """Linux: path to redumper, downloading the pinned official release (SHA-256 checked) on first use.
    It is only needed for drives that can read scrambled sectors; the app's own deep read needs nothing."""
    p = redumper_path()
    if p:
        return p
    import io
    import zipfile
    arch = redumper_arch()
    name = f"redumper-{REDUMPER['tag']}-{arch}.zip"
    data = _get(f"https://github.com/{REDUMPER['repo']}/releases/download/{REDUMPER['tag']}/{name}", 600)
    _check(data, REDUMPER[arch], "redumper")
    root = os.path.join(TOOLS, "redumper", REDUMPER["tag"])
    tmp = root + ".download"
    hostos.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for m in z.infolist():                       # refuse paths that would land outside the folder
            dest = os.path.realpath(os.path.join(tmp, m.filename))
            if not dest.startswith(os.path.realpath(tmp) + os.sep):
                raise RuntimeError("redumper download has an unsafe path; not installing it")
        z.extractall(tmp)
    exe = next((os.path.join(dp, "redumper") for dp, _, fs in os.walk(tmp) if "redumper" in fs), None)
    if not exe:
        hostos.rmtree(tmp, ignore_errors=True)
        raise RuntimeError("redumper was not found in the download")
    os.chmod(exe, 0o755)
    hostos.rmtree(root, ignore_errors=True)
    os.replace(tmp, root)
    return redumper_path()


def cloudflared_asset_name(machine=None):
    import platform
    if not hostos.LINUX:
        return "cloudflared-windows-amd64.exe"
    m = (machine or platform.machine()).lower()
    return {"x86_64": "cloudflared-linux-amd64", "amd64": "cloudflared-linux-amd64", "aarch64": "cloudflared-linux-arm64",
            "arm64": "cloudflared-linux-arm64"}.get(m, "cloudflared-linux-amd64")


def ffmpeg(log=print):
    """Path to ffmpeg.exe (ffprobe.exe sits next to it), downloading on first use: the newest release
    branch of the FFmpeg builds ffmpeg.org links for Windows (GPL, shared DLLs: ~90 MB), checked against
    GitHub's published SHA-256. Linux: the system's ffmpeg."""
    if hostos.LINUX:
        return _need("ffmpeg")
    root = os.path.join(TOOLS, "ffmpeg")
    exe = os.path.join(root, "bin", "ffmpeg.exe")
    if os.path.exists(exe) and os.path.exists(os.path.join(root, "bin", "ffprobe.exe")):
        return exe
    rel = json.loads(_get(f"https://api.github.com/repos/{FFMPEG_REPO}/releases/latest", 30))
    best = None
    for a in rel.get("assets", []):
        m = re.fullmatch(r"ffmpeg-n(\d+)\.(\d+)-latest-win64-gpl-shared-[\d.]+\.zip", a["name"])
        if m and (best is None or (int(m.group(1)), int(m.group(2))) > best[0]):
            best = ((int(m.group(1)), int(m.group(2))), a)
    if not best:
        raise RuntimeError("no Windows download in the newest FFmpeg builds")
    asset = best[1]
    want = str(asset.get("digest") or "").replace("sha256:", "")
    if not want:
        raise RuntimeError("GitHub published no checksum for FFmpeg; not installing an unchecked download")
    log(f"Downloading FFmpeg {best[0][0]}.{best[0][1]} (about {asset.get('size', 0) // 1048576} MB)…")
    data = _get(asset["browser_download_url"], 900)
    _check(data, want, "FFmpeg")
    tmp = root + ".download"
    hostos.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    zp = os.path.join(tmp, asset["name"])
    open(zp, "wb").write(data)
    with zipfile.ZipFile(zp) as z:
        for m in z.infolist():               # only bin\ (ffmpeg, ffprobe and their DLLs) and the licence
            parts = m.filename.split("/")
            if len(parts) == 3 and parts[1] == "bin" and parts[2] or len(parts) == 2 and parts[1] == "LICENSE.txt":
                out = os.path.join(tmp, *parts[1:])
                os.makedirs(os.path.dirname(out), exist_ok=True)
                with z.open(m) as src, open(out, "wb") as dst:
                    shutil.copyfileobj(src, dst)
    os.remove(zp)
    if not os.path.exists(os.path.join(tmp, "bin", "ffmpeg.exe")):
        raise RuntimeError("FFmpeg could not be unpacked")
    hostos.rmtree(root, ignore_errors=True)
    os.replace(tmp, root)
    with open(os.path.join(root, "VERSION.txt"), "w") as f:
        f.write(asset["name"])
    return exe


def ffprobe():
    if hostos.LINUX:
        return system_tool("ffprobe")
    p = os.path.join(TOOLS, "ffmpeg", "bin", "ffprobe.exe")
    return p if os.path.exists(p) else None


def wincdemu_batchmnt():
    if not hostos.WINDOWS:
        return None
    for base in (os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", "")):
        for n in ("batchmnt64.exe", "batchmnt.exe"):
            p = os.path.join(base, "WinCDEmu", n)
            if base and os.path.exists(p):
                return p
    return None


def _sys_x86():
    w = os.environ.get("SystemRoot", r"C:\Windows")
    return os.path.join(w, "SysWOW64") if os.path.isdir(os.path.join(w, "SysWOW64")) else os.path.join(w, "System32")


def directx9_ok():
    """The DirectX 9 extras old games load (Windows itself does not ship them)."""
    return all(os.path.exists(os.path.join(_sys_x86(), d))
               for d in ("d3dx9_24.dll", "d3dx9_43.dll", "xinput1_3.dll", "xaudio2_7.dll", "d3dx9_30.dll"))


_DP = {"t": 0, "ok": False}


def directplay_ok():
    """Windows' DirectPlay feature (read without admin; cached for a minute)."""
    if time.time() - _DP["t"] < 60:
        return _DP["ok"]
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command",
                            "(Get-CimInstance Win32_OptionalFeature -Filter \"Name='DirectPlay'\").InstallState"],
                           capture_output=True, text=True, timeout=30, creationflags=NO_WINDOW)
        _DP.update(t=time.time(), ok=r.stdout.strip() == "1")
    except Exception:                                  # noqa: BLE001  unknown = not installed
        _DP.update(t=time.time(), ok=False)
    return _DP["ok"]


def helpers_status():
    if not hostos.WINDOWS:
        return {}
    return {"wincdemu": bool(wincdemu_batchmnt()), "directx": directx9_ok(), "directplay": directplay_ok()}


def _fetch_signed(spec, name):
    """Download into tools\\helpers, check the pinned SHA-256 and the publisher's signature."""
    d = os.path.join(TOOLS, "helpers")
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, name)
    if not (os.path.exists(p) and _check(open(p, "rb").read(), None, name) == spec["sha256"]):
        data = _get(spec["url"], 900)
        _check(data, spec["sha256"], name)
        with open(p + ".download", "wb") as f:
            f.write(data)
        os.replace(p + ".download", p)
    if not _authenticode_ok(p, spec["signer"]):
        os.remove(p)
        raise RuntimeError(f"{name} is not signed by {spec['signer']}; not installing it")
    return p


def install_helpers(items=None, log=print):
    """Install the missing game helpers behind one Windows permission prompt.

    Downloads and checks happen here, without admin. The elevated part gets the file hashes and
    checks them again right before running anything, so a file swapped in between is refused."""
    st = helpers_status()
    items = [i for i in (items or HELPERS) if i in HELPERS and not st.get(i)]
    if not items:
        return "Everything is already installed."
    files = {}
    if "wincdemu" in items:
        log("Downloading WinCDEmu 4.1 (sysprogs, GitHub)...")
        files["wincdemu"] = _fetch_signed(WINCDEMU, "WinCDEmu-4.1.exe")
    if "directx" in items:
        log("Downloading the DirectX 9 June 2010 runtime from Microsoft (about 96 MB)...")
        files["directx"] = _fetch_signed(DIRECTX, "directx_Jun2010_redist.exe")
    logf = os.path.join(TOOLS, "helpers", "helpers.log")
    q = lambda x: x.replace("'", "''")
    lines = ["$ErrorActionPreference = 'Continue'", f"$log = '{q(logf)}'",
             "function L($m) { \"$(Get-Date -Format s)  $m\" | Out-File $log -Append -Encoding utf8 }",
             "function Same($p, $h) { (Get-FileHash -LiteralPath $p -Algorithm SHA256).Hash -eq $h }"]
    if "wincdemu" in items:
        lines += [f"$f = '{q(files['wincdemu'])}'",
                  f"if (Same $f '{WINCDEMU['sha256'].upper()}') {{ L 'WinCDEmu: installing'; "
                  "$p = Start-Process $f -ArgumentList '/UNATTENDED' -Wait -PassThru; L \"WinCDEmu: exit $($p.ExitCode)\" }"
                  " else { L 'WinCDEmu: file changed after download, refused' }"]
    if "directx" in items:
        lines += [f"$f = '{q(files['directx'])}'", "$t = Join-Path $env:TEMP ('cdas-dx-' + [guid]::NewGuid())",
                  f"if (Same $f '{DIRECTX['sha256'].upper()}') {{ L 'DirectX 9: unpacking'; "
                  "Start-Process $f -ArgumentList \"/Q /T:`\"$t`\"\" -Wait | Out-Null; "
                  "$p = Start-Process (Join-Path $t 'DXSETUP.exe') -ArgumentList '/silent' -Wait -PassThru; "
                  "L \"DirectX 9: exit $($p.ExitCode)\"; Remove-Item $t -Recurse -Force -EA 0 }"
                  " else { L 'DirectX 9: file changed after download, refused' }"]
    if "directplay" in items:
        lines += ["L 'DirectPlay: enabling'", "& dism.exe /online /enable-feature /featurename:DirectPlay /all /norestart /quiet | Out-Null",
                  "L \"DirectPlay: exit $LASTEXITCODE\""]
    enc = base64.b64encode("\n".join(lines).encode("utf-16-le")).decode()
    log("Windows will now ask for permission once, to install: " + ", ".join(items))
    outer = ("try { Start-Process powershell -Verb RunAs -Wait -WindowStyle Hidden "
             f"-ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-EncodedCommand','{enc}' -EA Stop; 'ok' }} "
             "catch { 'declined: ' + $_.Exception.Message }")
    r = subprocess.run(["powershell", "-NoProfile", "-Command", outer], capture_output=True, text=True,
                       timeout=1800, creationflags=NO_WINDOW)
    if "declined" in r.stdout or r.returncode:
        raise RuntimeError("Windows' permission prompt was declined, so nothing was installed.")
    _DP["t"] = 0
    after = helpers_status()
    missing = [i for i in items if not after.get(i)]
    if missing:
        raise RuntimeError("Not installed: " + ", ".join(missing) + f" (details in {logf})")
    return "Installed: " + ", ".join(items)


def install_wincdemu():
    return install_helpers(["wincdemu"])


def _rid(machine=None):
    """.NET-style runtime id of this computer: win-x64, win-arm64, linux-x64, linux-arm64."""
    m = (machine or platform.machine()).lower()
    arm = m in ("aarch64", "arm64")
    return ("linux-" if hostos.LINUX else "win-") + ("arm64" if arm else "x64")


def pick_protectionscan_asset(assets, rid):
    """The newest-.NET Release build of ProtectionScan for this computer from a release's assets
    (named ProtectionScan_<version>_<framework>_<rid>_release.zip), or None."""
    best = None
    for a in assets:
        m = re.match(r"^ProtectionScan.*_net(\d+)\.(\d+)_" + re.escape(rid) + r"_release\.zip$", a.get("name", ""))
        if m:
            key = (int(m.group(1)), int(m.group(2)))
            if not best or key > best[0]:
                best = (key, a)
    return best[1] if best else None


def pick_par2_asset(assets, machine=None):
    """par2cmdline-turbo's Windows zip for this computer from a release's assets, or None."""
    m = (machine or platform.machine()).lower()
    arch = "arm64" if m in ("aarch64", "arm64") else "x64"
    for a in assets:
        n = a.get("name", "").lower()
        if n.endswith(".zip") and "win" in n and arch in n:
            return a
    return None


def _github_zip_tool(name, repo, pick, exe_names):
    """Download the newest release asset chosen by pick(assets) into TOOLS/<name>, checked against GitHub's
    published SHA-256 (no checksum = not installed), and return the path of the first of exe_names in it."""
    import io
    root = os.path.join(TOOLS, name)
    for dp, _, fs in os.walk(root):
        for f in fs:
            if f in exe_names:
                return os.path.join(dp, f)
    rel = json.loads(_get(f"https://api.github.com/repos/{repo}/releases/latest", 30))
    asset = pick(rel.get("assets", []))
    if not asset:
        raise RuntimeError(f"no download for this computer in the newest {name} release")
    want = str(asset.get("digest") or "").replace("sha256:", "")
    if not want:
        raise RuntimeError(f"GitHub published no checksum for {name}; not installing an unchecked download")
    data = _get(asset["browser_download_url"], 600)
    _check(data, want, name)
    tmp = root + ".download"
    hostos.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for m in z.infolist():                       # refuse paths that would land outside the folder
            dest = os.path.realpath(os.path.join(tmp, m.filename))
            if not dest.startswith(os.path.realpath(tmp) + os.sep):
                raise RuntimeError(f"{name} download has an unsafe path; not installing it")
        z.extractall(tmp)
    exe = next((os.path.join(dp, f) for dp, _, fs in os.walk(tmp) for f in fs if f in exe_names), None)
    if not exe:
        hostos.rmtree(tmp, ignore_errors=True)
        raise RuntimeError(f"{name} was not found in the download")
    if hostos.LINUX:
        os.chmod(exe, 0o755)
    with open(os.path.join(tmp, "VERSION.txt"), "w") as f:
        f.write(rel.get("tag_name", ""))
    hostos.rmtree(root, ignore_errors=True)
    os.replace(tmp, root)
    return _github_zip_tool(name, repo, pick, exe_names)


def protectionscan():
    """Path to ProtectionScan (BinaryObjectScanner), downloading the newest official release on first use."""
    rid = _rid()
    return _github_zip_tool("protectionscan", PROTECTIONSCAN_REPO, lambda a: pick_protectionscan_asset(a, rid),
                            ("ProtectionScan.exe", "ProtectionScan"))


def par2():
    """Path to par2 (par2cmdline-turbo on Windows, downloaded on first use; the distribution's par2 on Linux)."""
    if hostos.LINUX:
        return _need("par2")
    return _github_zip_tool("par2", PAR2_REPO, pick_par2_asset, ("par2.exe",))


def status():
    def has(p):
        return bool(p and os.path.exists(p))
    if hostos.LINUX:
        sysdb = system_tool("dosbox-staging", "dosbox")
        old = not dosbox_bundled() and bool(sysdb) and (tool_version(sysdb) or (0, 0)) < (0, 83)
        return {"sevenzip": bool(system_tool("7z", "7zz", "7za")), "dosbox": bool(dosbox_bundled() or sysdb),
                "dosbox_old": old, "dosbox_pinned": DOSBOX_LINUX["version"],
                "cloudflared": bool(system_tool("cloudflared")) or has(os.path.join(TOOLS, "cloudflared", "cloudflared")),
                "ffmpeg": bool(system_tool("ffmpeg")), "wine": bool(system_tool("wine")), "linux": True,
                "redumper": bool(redumper_path()), "clamav": bool(system_tool("clamdscan", "clamscan")),
                "udisks": bool(system_tool("udisksctl")),
                "hints": {k: install_hint(k) for k in ("7z", "dosbox", "ffmpeg", "wine", "clamscan")}}
    db = None
    for dp, _, fs in os.walk(os.path.join(TOOLS, "dosbox")):
        if "dosbox.exe" in [f.lower() for f in fs]:
            db = dp
            break
    return {"sevenzip": has(os.path.join(TOOLS, "7zip", "7z.exe")), "dosbox": bool(db),
            **helpers_status(),
            "cloudflared": has(os.path.join(TOOLS, "cloudflared", "cloudflared.exe")),
            "ffmpeg": has(os.path.join(TOOLS, "ffmpeg", "bin", "ffmpeg.exe"))}


if __name__ == "__main__":
    # Used by setup:  python tools.py status | dosbox | helpers [wincdemu directx directplay]
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    try:
        if cmd == "status":
            print(json.dumps(status()))
        elif cmd == "dosbox":
            print(dosbox())
        elif cmd == "redumper":
            print(redumper())
        elif cmd == "helpers":
            print(install_helpers(sys.argv[2:] or None))
        else:
            sys.exit("usage: tools.py status | dosbox | redumper | helpers [wincdemu directx directplay]")
    except Exception as e:                             # noqa: BLE001  shown in the setup window
        print("ERROR: " + str(e))
        sys.exit(1)
