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
import time
import urllib.parse
import urllib.request

LABEL = "auto-report"
FP_TAG = "cdas-fp:"
URL_BODY_MAX = 5500          # a prefilled issue link must stay under the browser's URL limit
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
    for k in ("USERNAME", "USER", "COMPUTERNAME", "USERDOMAIN", "LOGNAME"):
        v = os.environ.get(k)
        if v and len(v) >= 3:
            out.add(v)
    return sorted(out, key=len, reverse=True)


def scrub(text, names=None):
    """The text with personal details and secrets replaced. names: extra words to hide (tests)."""
    t = str(text)
    home = os.path.expanduser("~")
    for h in {home, home.replace("\\", "/")}:
        if len(h) > 3:
            t = re.sub(re.escape(h), "~", t, flags=re.I)
    t = re.sub(r"(?i)\b([a-z]:\\+users\\+)[^\\/\s\"']+", r"\1<user>", t)    # also repr() paths (C:\\\\Users)
    t = re.sub(r"(?i)(/home/|/Users/)[^/\s\"']+", r"\1<user>", t)
    for n in list(names or []) + _names():
        t = re.sub(r"(?i)(?<![\w])" + re.escape(n) + r"(?![\w])", "<user>", t)
    t = re.sub(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{20,}\b", "<token>", t)
    t = re.sub(r"(?i)\b(bearer|token|key|apikey|api_key|x-apikey|password|passwd)(\s*[:=]\s*)\S+", r"\1\2<hidden>", t)
    t = re.sub(r"\b[a-f0-9]{64}\b(?=[^\n]*(?:key|token))", "<hidden>", t, flags=re.I)
    t = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "<email>", t)
    t = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "<ip>", t)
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
    """A prefilled new-issue page (no token needed: the person presses Submit on GitHub)."""
    body = rep["body"]
    if len(body) > URL_BODY_MAX:
        head, _, tail = body.partition("```\n")
        log, _, rest = tail.partition("\n```")
        keep = max(500, URL_BODY_MAX - len(head) - len(rest) - 40)
        body = head + "```\n…\n" + log[-keep:] + "\n```" + rest
    q = urllib.parse.urlencode({"title": rep["title"], "body": body, "labels": ",".join(rep["labels"])})
    return f"https://github.com/{repo}/issues/new?{q}"


def _api(method, url, token, data=None, timeout=20):
    req = urllib.request.Request(url, method=method, data=json.dumps(data).encode() if data is not None else None,
                                 headers={"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                                          "Authorization": f"Bearer {token}", "User-Agent": "CDArchiveStation",
                                          "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"null")


def send(repo, rep, token, state_dir, api="https://api.github.com", now=None, opener=_api):
    """File the report, or comment on the open issue with its fingerprint. At most once a day per fingerprint
    from this PC. Returns {"url", "new": bool} or {"skipped": reason}."""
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
