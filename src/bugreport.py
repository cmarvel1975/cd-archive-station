"""Problem reports: a crash or a failed task, with the end of its log and of the app log, sent to the
GeneticRX staff portal with this PC's activation token (owner, 12-25: "logs coming to the portal for AI to
pick up and diagnose issues ... so they are not public ... get rid of the GitHub integration").

Only the portal's admins read them, but a report still carries nothing personal: Windows/Linux user names,
home folders, the PC's name, IP and e-mail addresses, and anything that looks like a key or token are
replaced before the text leaves the PC. Each problem gets a fingerprint (what failed and where, without
numbers or names): the same problem again counts up on the portal instead of making a new report.
"""
import getpass
import hashlib
import json
import os
import platform
import re
import socket
import threading
import time
import urllib.parse
import urllib.request

LABEL = "auto-report"
FP_TAG = "cdas-fp:"
BODY_MAX = 200000


def _names():
    out = set()
    for f in (getpass.getuser, socket.gethostname, platform.node):
        try:
            v = f()
            if v and len(v) >= 3:
                out.add(v)
        except Exception:
            pass
    for k in ("USERNAME", "USER", "COMPUTERNAME", "USERDOMAIN", "LOGNAME", "SUDO_USER", "PKEXEC_USER", "HOSTNAME"):
        v = os.environ.get(k)
        if v and len(v) >= 3:
            out.add(v)
    return sorted(out, key=len, reverse=True)


_PATH_END = r"[^\s\"'<>|*?]*"


def _short(m):
    """An absolute path keeps only its last part: the folder names around a file can name a person or their
    library layout; the file name is what a developer needs (repair.py, DATA1.CAB)."""
    p = m.group(0).rstrip(".,;)")
    tail = m.group(0)[len(p):]
    base = re.split(r"[\\/]+", p.rstrip("\\/"))[-1]
    return ("<path>\\" + base if base else "<path>") + tail


def scrub(text, names=None):
    """The text with personal details and secrets replaced (the issues are public). names: extra words to hide."""
    t = str(text)
    if "%" in t:
        t = urllib.parse.unquote(t)                    # C%3A%5CUsers%5C... would hide a path from the rules below
    # a task's command line repeats what the person typed (repair sources, notes, patch paths): keep the action
    t = re.sub(r"(?m)^> (\w+):.*$", r"> \1 (options not sent)", t)
    t = re.sub(r"(?i)\b[a-z][a-z0-9+.-]*://([^/\s\"'<>]+)[^\s\"'<>]*", lambda m: f"<link: {m.group(1).split('@')[-1]}>", t)
    t = re.sub(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", "<email>", t)
    t = re.sub(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}", r"\1 <hidden>", t)
    t = re.sub(r"(?i)(\w*(?:token|secret|key|password|passwd|pwd|signature|credential|auth)\w*)(\s*[:=]\s*)[^\s,;&]+",
               r"\1\2<hidden>", t)
    t = re.sub(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{20,}\b", "<token>", t)
    t = re.sub(r"\b[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}\b", "<code>", t)             # friend / invite codes
    # absolute paths: Windows drive and UNC paths (also repr()'s doubled backslashes), Unix home/media/mount paths
    seg = r"(?:[^\\/\n\"'<>|*?:]+(?:\\{1,2}|/))*"        # folders may hold spaces ("Mech Warrior 3\")
    t = re.sub(r"(?i)(?<![\w<])[a-z]:(?:\\{1,2}|/)" + seg + _PATH_END, _short, t)
    t = re.sub(r"(?<![\w:])\\{2,4}[\w$.-]+(?:\\{1,2})" + seg + _PATH_END, _short, t)
    t = re.sub(r"(?<![\w.])(?:~|/home|/root|/media|/run/media|/mnt|/Users|/Volumes|/tmp|/var/tmp)(?:/" + _PATH_END + r")?",
               _short, t)
    for n in list(names or []) + _names():
        t = re.sub(r"(?i)(?<![\w])" + re.escape(n) + r"(?![\w])", "<user>", t)
    t = re.sub(r"\b[A-Za-z0-9+/]{40,}={0,2}", "<blob>", t)                               # DPAPI / base64 data
    t = re.sub(r"(?i)\b[a-f0-9]{32,}\b", "<hash>", t)
    t = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "<ip>", t)
    t = re.sub(r"(?i)(?<![\w:])(?:[0-9a-f]{1,4}:){3,7}[0-9a-f]{1,4}(?![\w:])|(?<![\w:])(?:[0-9a-f]{1,4}:){1,6}:[0-9a-f:]*",
               lambda m: m.group(0) if re.fullmatch(r"[\d:]+", m.group(0)) and m.group(0).count(":") <= 2 else "<ip>", t)
    return t


def fingerprint(action, text):
    """Same problem -> same id: the last exception line (or last error line) and the code places in the
    traceback, with numbers, paths and quoted names removed."""
    lines = [l.strip() for l in str(text).splitlines() if l.strip()]
    where = [re.sub(r'^File ".*?([\w.]+\.py)", line \d+, in (\w+).*', r"\1:\2", l)
             for l in lines if l.startswith('File "')][-4:]
    err = next((l for l in reversed(lines) if re.match(r"^[\w.]+(Error|Exception|Interrupt|Exit)\b", l)), "")
    if not err:
        err = next((l for l in reversed(lines) if re.search(r"(?i)error|failed|could not|refused", l)), lines[-1] if lines else "")
    norm = re.sub(r"'[^']*'|\"[^\"]*\"", "''", err)
    norm = re.sub(r"[A-Za-z]:\\\S+|/\S+", "<path>", norm)
    norm = re.sub(r"\d+", "#", norm)[:200]
    return hashlib.sha1(f"{action}|{'|'.join(where)}|{norm}".encode()).hexdigest()[:12]


def has_crash(log_lines):
    """A Python crash (traceback) in a task's output: a bug in the app, not a scratched disc."""
    return any("Traceback (most recent call last)" in l for l in log_lines)


def build(action, version, log_lines, note="", meta=None, app_log=None):
    """A report dict {title, body, fingerprint, kind, action, version}; everything in it is scrubbed.
    app_log: the last lines of the app's own log, added below the task's log."""
    text = "\n".join(str(l) for l in log_lines)[-BODY_MAX:]
    fp = fingerprint(action, text)
    last = next((l for l in reversed(text.splitlines()) if l.strip()), "")
    crash = next((l for l in reversed(text.splitlines()) if re.match(r"^[\w.]+(Error|Exception)\b", l.strip())), "")
    title = scrub(f"[auto] {action}: {(crash or last).strip()}")[:120]
    meta = meta or {}
    info = [f"- Version: {version}", f"- System: {platform.system()} {platform.release()} ({platform.machine()})",
            f"- Python: {platform.python_version()}", f"- Task: `{action}`"]
    if meta.get("title"):
        info.append(f"- Game: {meta['title']}" + (f", disc {meta['disc']}" if meta.get("disc") else ""))
    body = ("Sent by CD Archive Station to the staff portal. Personal details (user and PC names, home folders, "
            "addresses, keys) were removed before sending.\n\n" + "\n".join(info) + "\n\n"
            + (f"**What happened:** {note}\n\n" if note else "")
            + "Last lines of the task's log:\n\n```\n" + text[-60000:] + "\n```\n\n"
            + ("Last lines of the app log:\n\n```\n" + "\n".join(str(l) for l in app_log)[-60000:] + "\n```\n\n" if app_log else "")
            + f"`{FP_TAG}{fp}`")
    return {"title": scrub(title), "body": scrub(body), "fingerprint": fp, "labels": [LABEL],
            "kind": "crash" if has_crash(log_lines) else "task", "action": action, "version": version}


def _post(url, token, data, timeout=20):
    import json as _json
    req = urllib.request.Request(url, method="POST", data=_json.dumps(data).encode(),
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                                          "User-Agent": "CDArchiveStation"})     # Cloudflare refuses Python-urllib
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return _json.loads(r.read() or b"null") or {}


_SEND = threading.Lock()     # one report at a time


def send(portal, rep, token, state_dir, now=None, opener=_post):
    """Send the report to the staff portal (POST /api/v1/report with this PC's activation token; only the
    portal's admins can read it). At most once a day per fingerprint from this PC; the portal counts repeats.
    Returns {"id", "new": bool} or {"skipped": reason}."""
    with _SEND:
        now = now or time.time()
        seen_path = os.path.join(state_dir, "reports_sent.json")
        try:
            seen = json.load(open(seen_path, encoding="utf-8"))
        except (OSError, ValueError):
            seen = {}
        fp = rep["fingerprint"]
        if fp in seen and now - seen[fp].get("at", 0) < 86400 and seen[fp].get("portal"):
            return {"skipped": "already reported today", "id": seen[fp].get("id")}
        out = opener(portal.rstrip("/") + "/api/v1/report", token,
                     {k: rep.get(k) for k in ("title", "body", "fingerprint", "kind", "action", "version")})
        if not out.get("ok"):
            raise RuntimeError(out.get("message") or "the staff portal refused the report")
        seen[fp] = {"at": now, "id": out.get("id"), "portal": True}
        try:
            os.makedirs(state_dir, exist_ok=True)
            with open(seen_path, "w", encoding="utf-8") as f:
                json.dump(seen, f, indent=1)
        except OSError:
            pass
        return {"id": out.get("id"), "new": bool(out.get("new"))}
