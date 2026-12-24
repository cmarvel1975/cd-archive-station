"""Safety checks for files downloaded to repair a disc.

Sources: only plain web and FTP links (http, https, ftp). Torrents and magnet links are never used: their files
come from strangers and are the usual way malware travels with old games.

Every downloaded file that matches the disc is checked before its bytes are used:
- VirusTotal, by fingerprint only: the file's SHA-256 is looked up (GET /api/v3/files/<sha256>); the file is
  never uploaded. Needs the owner's own free API key (Settings -> Virus check). Free keys allow 4 lookups a
  minute, so lookups are spaced 15 s apart.
- Windows Defender (MpCmdRun.exe -Scan -ScanType 3 -File <path> -DisableRemediation), on this PC.

Verdict: refused when Defender finds a threat or 3+ VirusTotal engines call it malicious; 1-2 engines alone
are a warning (old game programs often trip one heuristic) when Defender finds nothing. A file that could not
be checked at all is refused.
"""
import hashlib
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

VT_URL = "https://www.virustotal.com/api/v3/files/"
VT_GAP = 15.0            # free API: 4 lookups a minute
VT_REFUSE = 3            # engines calling it malicious that refuse the file outright
_last_vt = [0.0]
BLOCKED_EXT = (".torrent",)
ALLOWED_SCHEMES = ("http", "https", "ftp")


def allowed_url(url):
    """(ok, reason) for a download link."""
    u = (url or "").strip()
    low = u.lower()
    if low.startswith("magnet:"):
        return False, "magnet links (torrents) are never used"
    try:
        p = urllib.parse.urlparse(u)
    except ValueError:
        return False, "not a valid link"
    if p.scheme.lower() not in ALLOWED_SCHEMES or not p.netloc:
        return False, "only http, https and ftp links are used"
    if p.path.lower().endswith(BLOCKED_EXT):
        return False, "torrent files are never used"
    return True, ""


def allowed_name(name):
    return not (name or "").lower().endswith(BLOCKED_EXT)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def vt_lookup(sha256, key):
    """VirusTotal's report for a fingerprint: {'malicious','suspicious','total'} or {'unknown': True}.
    Raises on network or key problems."""
    wait = _last_vt[0] + VT_GAP - time.time()
    if wait > 0:
        time.sleep(wait)
    _last_vt[0] = time.time()
    req = urllib.request.Request(VT_URL + sha256, headers={"x-apikey": key, "User-Agent": "CDArchiveStation"})
    try:
        d = json.loads(urllib.request.urlopen(req, timeout=30).read())
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return {"unknown": True}
        raise
    st = d.get("data", {}).get("attributes", {}).get("last_analysis_stats", {})
    return {"malicious": int(st.get("malicious", 0)), "suspicious": int(st.get("suspicious", 0)),
            "total": sum(int(st.get(k, 0)) for k in ("malicious", "suspicious", "undetected", "harmless"))}


CIRCL_URL = "https://hashlookup.circl.lu/lookup/sha256/"


def circl_lookup(sha256):
    """CIRCL hashlookup (free, no key; holds NIST's software reference library): {'known': bool, 'product'?}.
    Only the fingerprint is sent. Raises on network problems."""
    req = urllib.request.Request(CIRCL_URL + sha256, headers={"User-Agent": "CDArchiveStation", "Accept": "application/json"})
    try:
        d = json.loads(urllib.request.urlopen(req, timeout=20).read())
    except urllib.error.HTTPError as e:
        if e.code in (404, 400):
            return {"known": False}
        raise
    pc = d.get("ProductCode")
    prod = d.get("ProductName") or (pc.get("ProductName") if isinstance(pc, dict) else "")
    return {"known": True, "product": str(prod or ""), "name": str(d.get("FileName") or "")}


def _mpcmdrun():
    for base in (os.environ.get("ProgramFiles", r"C:\Program Files"),):
        p = os.path.join(base, "Windows Defender", "MpCmdRun.exe")
        if os.path.exists(p):
            return p
    plat = os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "Microsoft", "Windows Defender", "Platform")
    try:
        for v in sorted(os.listdir(plat), reverse=True):
            p = os.path.join(plat, v, "MpCmdRun.exe")
            if os.path.exists(p):
                return p
    except OSError:
        pass
    return None


def defender_scan(path, timeout=300):
    """{'ran': bool, 'threat': bool, 'name'?, 'error'?}. MpCmdRun exits 0 when clean and 2 both when it found
    a threat and when the scan itself failed ("CmdTool: Failed with hr = 0x..."), so the text decides."""
    exe = _mpcmdrun()
    if not exe:
        if os.name != "nt":                         # Linux: ClamAV answers in the same shape
            import hostos
            return hostos.clamav_scan(path, timeout=timeout)
        return {"ran": False}
    try:
        r = subprocess.run([exe, "-Scan", "-ScanType", "3", "-File", os.path.abspath(path), "-DisableRemediation"],
                           capture_output=True, timeout=timeout, creationflags=0x08000000 if os.name == "nt" else 0)
    except (OSError, subprocess.SubprocessError):
        return {"ran": False}
    text = (r.stdout or b"").decode("utf-8", "replace") + (r.stderr or b"").decode("utf-8", "replace")
    found = re.search(r"found (\d+) threats?", text, re.I)
    if r.returncode == 0 and not (found and int(found.group(1))):
        return {"ran": True, "threat": False}
    if (found and int(found.group(1))) or "Threat information" in text:
        name = re.search(r"^Threat\s*:\s*(.+)$", text, re.M)
        return {"ran": True, "threat": True, "name": name.group(1).strip() if name else ""}
    err = re.search(r"Failed with (hr = 0x[0-9A-Fa-f]+)", text)
    return {"ran": False, "error": err.group(1) if err else f"exit code {r.returncode}"}


def check(path, vt_key):
    """{'ok', 'verdict', 'sha256', 'virustotal', 'defender'} for a downloaded file."""
    sha = sha256_file(path)
    try:
        known = circl_lookup(sha)
    except Exception:                  # noqa: BLE001 - only extra information: never blocks a check
        known = None
    vt, vt_err = None, None
    if vt_key:
        try:
            vt = vt_lookup(sha, vt_key)
        except Exception as e:        # noqa: BLE001 - a lookup failure is reported, Defender still decides
            vt_err = str(e)
    df = defender_scan(path)
    av = "ClamAV" if str(df.get("scanner", "")).startswith("clam") else ("Windows Defender" if os.name == "nt" or "scanner" not in df
                                                                     else "the virus scanner")
    if os.name != "nt" and not df.get("ran") and "scanner" not in df and not df.get("error"):
        av = "ClamAV"
    out = {"sha256": sha, "virustotal": vt or ({"error": vt_err} if vt_err else None), "defender": df, "known": known}
    if df.get("ran") and df.get("threat"):
        return {**out, "ok": False, "verdict": f"{av} found a threat" + (f" ({df['name']})" if df.get("name") else "")}
    if vt and not vt.get("unknown") and vt["malicious"] >= VT_REFUSE:
        return {**out, "ok": False, "verdict": f"VirusTotal: {vt['malicious']} of {vt['total']} scanners call it malicious"}
    parts = []
    if known and known.get("known"):
        parts.append("a known file in NIST's software library" + (f" ({known['product']})" if known.get("product") else ""))
    if vt and vt.get("unknown"):
        parts.append("not known to VirusTotal")
    elif vt:
        if vt["malicious"] or vt["suspicious"]:
            parts.append(f"VirusTotal: {vt['malicious']} of {vt['total']} scanners call it malicious"
                         + (f", {vt['suspicious']} suspicious" if vt["suspicious"] else "") + " (a warning: old programs often trip one)")
        else:
            parts.append(f"VirusTotal: clean ({vt['total']} scanners)")
    elif vt_err:
        parts.append(f"VirusTotal lookup failed ({vt_err})")
    else:
        parts.append("no VirusTotal key")
    parts.append(f"{av}: clean" if df.get("ran") else
                 f"{av} could not scan it ({df['error']})" if df.get("error") else
                 (f"{av} did not run" if os.name == "nt" else "ClamAV is not installed (sudo apt install clamav / sudo dnf install clamav)"))
    checked = df.get("ran") or (vt and not vt.get("unknown"))
    if not checked:
        return {**out, "ok": False, "verdict": "could not be checked for viruses (" + "; ".join(parts) + ")"}
    if not df.get("ran") and vt and (vt["malicious"] + vt["suspicious"]) > 0:
        return {**out, "ok": False, "verdict": "; ".join(parts) + f": refused without a {'Defender' if av == 'Windows Defender' else av} scan"}
    return {**out, "ok": True, "verdict": "; ".join(parts)}
