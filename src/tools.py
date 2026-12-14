"""Helper programs the app downloads on first use, each checked before it is used.

* 7-Zip 26.06       opens patch archives: ZIP, CAB, LZH/LHA, ARJ, RAR, 7z, self-extracting EXE, MSI, ISO
* DOSBox Staging    runs DOS games and their installers with the CD image mounted (music tracks included)
* cloudflared       Cloudflare's tunnel program: gives library sharing a private https link without
                    port forwarding (a "quick tunnel": no Cloudflare account, nothing stored on a server)
* WinCDEmu          optional virtual drive for BIN/CUE images with music tracks in Windows itself
                    (installs a signed driver, so Windows asks for permission once)

Every download is compared with a SHA-256: GitHub's published digest where there is one, otherwise the
hash pinned below. A mismatch stops with nothing installed.
"""
import hashlib
import json
import os
import shutil
import subprocess
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(HERE, "tools")
UA = {"User-Agent": "CDArchiveStation"}
NO_WINDOW = 0x08000000

SEVENZIP = {"tag": "26.06", "repo": "ip7z/7zip",
            "sevenzr": ("7zr.exe", "e80db2dad715a6c5adabe292d31ed54e11f4e9b99ca349827b50573b175891bc"),
            "full": ("7z2606-x64.exe", "9b697f65ecc2d9b0152f5ee96d72dde522a7827690349d9307935dacf40f42ec")}
WINCDEMU = {"url": "https://github.com/sysprogs/WinCDEmu/releases/download/v4.1/WinCDEmu-4.1.exe",
            "sha256": "c47763631d20120057766f2f71f781bf958e22712da4ac933b21db0d615dc93c"}
DOSBOX_REPO = "dosbox-staging/dosbox-staging"
CLOUDFLARED_REPO = "cloudflare/cloudflared"


def _get(url, timeout=120):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout).read()


def _check(data, want, what):
    got = hashlib.sha256(data).hexdigest()
    if want and got != want.lower():
        raise RuntimeError(f"{what}: download does not match its SHA-256 ({got[:16]}... vs {want[:16]}...). Nothing installed.")
    return got


def sevenzip():
    """Path to 7z.exe (full 7-Zip with all formats), downloading it on first use."""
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
    shutil.rmtree(out, ignore_errors=True)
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


def dosbox():
    """Path to dosbox.exe (DOSBox Staging, portable), downloading the newest release on first use."""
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

    Checked twice: GitHub's published SHA-256 for the file, and Cloudflare's code signature."""
    root = os.path.join(TOOLS, "cloudflared")
    exe = os.path.join(root, "cloudflared.exe")
    if os.path.exists(exe):
        return exe
    rel = json.loads(_get(f"https://api.github.com/repos/{CLOUDFLARED_REPO}/releases/latest", 30))
    asset = next((a for a in rel.get("assets", []) if a["name"] == "cloudflared-windows-amd64.exe"), None)
    if not asset:
        raise RuntimeError("no Windows download in the newest cloudflared release")
    want = str(asset.get("digest") or "").replace("sha256:", "")
    if not want:
        raise RuntimeError("GitHub published no checksum for cloudflared; not installing an unchecked download")
    data = _get(asset["browser_download_url"], 600)
    _check(data, want, "cloudflared")
    os.makedirs(root, exist_ok=True)
    tmp = exe + ".download"
    with open(tmp, "wb") as f:
        f.write(data)
    if not _authenticode_ok(tmp, "Cloudflare"):
        os.remove(tmp)
        raise RuntimeError("cloudflared is not signed by Cloudflare; not installing it")
    os.replace(tmp, exe)
    with open(os.path.join(root, "VERSION.txt"), "w") as f:
        f.write(rel.get("tag_name", ""))
    return exe


def wincdemu_batchmnt():
    for base in (os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", "")):
        for n in ("batchmnt64.exe", "batchmnt.exe"):
            p = os.path.join(base, "WinCDEmu", n)
            if base and os.path.exists(p):
                return p
    return None


def install_wincdemu():
    """Download the signed WinCDEmu installer and start it (Windows shows its permission prompt)."""
    data = _get(WINCDEMU["url"], 120)
    _check(data, WINCDEMU["sha256"], "WinCDEmu")
    os.makedirs(TOOLS, exist_ok=True)
    p = os.path.join(TOOLS, "WinCDEmu-4.1.exe")
    open(p, "wb").write(data)
    os.startfile(p)
    return p


def status():
    def has(p):
        return bool(p and os.path.exists(p))
    db = None
    for dp, _, fs in os.walk(os.path.join(TOOLS, "dosbox")):
        if "dosbox.exe" in [f.lower() for f in fs]:
            db = dp
            break
    return {"sevenzip": has(os.path.join(TOOLS, "7zip", "7z.exe")), "dosbox": bool(db),
            "wincdemu": bool(wincdemu_batchmnt()),
            "cloudflared": has(os.path.join(TOOLS, "cloudflared", "cloudflared.exe"))}
