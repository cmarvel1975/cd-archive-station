"""Problem reports: turn a crash or a failed task into a GitHub issue.

The issue tracker is public, so a report never carries anything personal: Windows/Linux user names, home
folders, the PC's name, IP and e-mail addresses, and anything that looks like a key or token are replaced
before the text leaves the PC. Each problem gets a fingerprint (what failed and where, without numbers or
names), so the same crash on another day or another PC adds a comment to its issue instead of opening a new one.

Two ways to send:
- automatic, when Settings holds a GitHub token allowed to write issues: the app files it (or comments on
  the open issue with the same fingerprint), at most once a day per problem;
- by hand: a prefilled "new issue" page opens in the browser and you press Submit on GitHub.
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
URL_MAX = 7500               # a prefilled issue link (encoded) must stay under GitHub's URL limit (~8 KB)
BODY_MAX = 60000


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


def build(action, version, log_lines, note="", meta=None):
    """A report dict {title, body, fingerprint, labels}; everything in it is scrubbed."""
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
    body = ("Sent by CD Archive Station. Personal details (user and PC names, home folders, addresses, keys) "
            "were removed before sending.\n\n" + "\n".join(info) + "\n\n"
            + (f"**What happened:** {note}\n\n" if note else "")
            + "<details open><summary>Last lines of the task's log</summary>\n\n```\n" + text[-20000:] + "\n```\n</details>\n\n"
            + f"<!-- {FP_TAG}{fp} -->\n`{FP_TAG}{fp}`")
    return {"title": title, "body": scrub(body), "fingerprint": fp, "labels": [LABEL]}


def issue_url(repo, rep):
    """A prefilled new-issue page (no token needed: the person presses Submit on GitHub). The log is cut from
    the top until the encoded link fits."""
    head, _, tail = rep["body"].partition("```\n")
    log, _, rest = tail.partition("\n```")
    keep = len(log)
    while True:
        body = rep["body"] if keep >= len(log) else head + "```\n…\n" + log[len(log) - keep:] + "\n```" + rest
        q = urllib.parse.urlencode({"title": rep["title"], "body": body, "labels": ",".join(rep["labels"])})
        url = f"https://github.com/{repo}/issues/new?{q}"
        if len(url) <= URL_MAX or keep <= 0:
            return url
        keep = max(0, min(keep - 200, int(keep * 0.8)))


def _api(method, url, token, data=None, timeout=20):
    req = urllib.request.Request(url, method=method, data=json.dumps(data).encode() if data is not None else None,
                                 headers={"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                                          "Authorization": f"Bearer {token}", "User-Agent": "CDArchiveStation",
                                          "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"null")


_SEND = threading.Lock()     # one report at a time: GitHub's search lags, two at once would open two issues


def send(repo, rep, token, state_dir, api="https://api.github.com", now=None, opener=_api):
    """File the report, or comment on the open issue with its fingerprint. At most once a day per fingerprint
    from this PC. Returns {"url", "new": bool} or {"skipped": reason}."""
    with _SEND:
        return _send(repo, rep, token, state_dir, api, now, opener)


def _send(repo, rep, token, state_dir, api, now, opener):
    now = now or time.time()
    seen_path = os.path.join(state_dir, "reports_sent.json")
    try:
        seen = json.load(open(seen_path, encoding="utf-8"))
    except (OSError, ValueError):
        seen = {}
    fp = rep["fingerprint"]
    if fp in seen and now - seen[fp].get("at", 0) < 86400:
        return {"skipped": "already reported today", "url": seen[fp].get("url")}
    q = urllib.parse.quote(f'repo:{repo} is:issue is:open "{FP_TAG}{fp}"')
    found = opener("GET", f"{api}/search/issues?q={q}", token) or {}
    items = found.get("items") or []
    if items:
        num, url = items[0]["number"], items[0]["html_url"]
        tail = rep["body"].split("\n\n", 2)[1] if rep["body"].count("\n\n") >= 2 else ""
        opener("POST", f"{api}/repos/{repo}/issues/{num}/comments", token,
               {"body": "Happened again.\n\n" + tail + "\n\n" + rep["body"][-3000:]})
        out = {"url": url, "new": False}
    else:
        made = opener("POST", f"{api}/repos/{repo}/issues", token,
                      {"title": rep["title"], "body": rep["body"], "labels": rep["labels"]})
        out = {"url": made["html_url"], "new": True}
    seen[fp] = {"at": now, "url": out["url"]}
    try:
        os.makedirs(state_dir, exist_ok=True)
        with open(seen_path, "w", encoding="utf-8") as f:
            json.dump(seen, f, indent=1)
    except OSError:
        pass
    return out
