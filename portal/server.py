"""GeneticRX Software: the staff site for our own software (software.geneticrx.online).

Not a shop. It explains what our software does, lets signed-in staff download it, gives each person an
activation key, and is the only place an activated CD Archive Station gets its updates from:

    /                         about our software (CD Archive Station, Dead Zombie Mining Co, LGO)
    /login /logout /invite/…  staff sign in; accounts only by an admin's invite (no open sign-up)
    /portal                   downloads + my activation keys + my activated PCs
    /admin                    staff, invites, keys, activations, releases
    /api/v1/activate          the app trades a key for an activation token (one per PC)
    /api/v1/check             the app's daily "is this PC still allowed?" check
    /api/v1/updates/repos/<owner>/<repo>/releases/latest|assets/<id>
                              the GitHub-shaped update feed, only for activated PCs (Bearer token)
    /api/v1/publish           the release runner uploads a new version (Bearer upload token)
    /downloads                every kept version of our software + the helper programs, for signed-in staff
    /api/v1/mirror?url=…      our pinned copy of a helper program the app downloads (Python, redumper, 7-Zip, …)

Python standard library only. Keys, tokens, sessions and invite codes are stored as SHA-256 hashes; passwords
as scrypt. Run: python3 portal/server.py serve --data /var/lib/software-portal --port 8813 --listen 10.36.12.2
"""
import argparse
import base64
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import sqlite3
import struct
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import program_releases

HERE = os.path.dirname(os.path.abspath(__file__))
SITE_NAME = "GeneticRX Software"
PRODUCT = "cd-archive-station"
REPO = "cmarvel1975/cd-archive-station"
SESSION_DAYS = 7
INVITE_HOURS = 72
MAX_MACHINES = 3
CHECK_HOURS = 24
GRACE_DAYS = 7
KEEP_RELEASES = 3
MAX_UPLOAD = 512 << 20

SCHEMA = """
create table if not exists users(id integer primary key, email text unique not null, name text not null,
  pw text not null, admin integer not null default 0, disabled integer not null default 0, created integer not null);
create table if not exists invites(code text primary key, email text not null, admin integer not null default 0,
  created integer not null, expires integer not null, used integer, by_user integer);
create table if not exists sessions(id text primary key, user_id integer not null, csrf text not null,
  expires integer not null);
create table if not exists keys(id integer primary key, user_id integer not null, product text not null,
  hash text unique not null, last4 text not null, created integer not null, revoked integer,
  max_machines integer not null default 3);
create table if not exists activations(id integer primary key, key_id integer not null, machine text not null,
  machine_name text not null, token text unique not null, created integer not null, last_check integer not null,
  app_version text not null default '', revoked integer);
create table if not exists releases(product text not null, version text not null, published integer not null,
  notes text not null default '', files text not null default '[]', live integer not null default 0,
  primary key(product, version));
create table if not exists mirror(url text primary key, sha256 text not null, size integer not null,
  kind text not null, item text not null, version text not null, license text not null,
  source text not null default '', public integer not null default 0, added integer not null);
create table if not exists ip_signups(id integer primary key, ip text not null, created integer not null,
  expires integer not null, used integer, by_user integer);
create table if not exists reports(id integer primary key, at integer not null, last_at integer not null,
  count integer not null default 1, activation_id integer not null, user_id integer not null, machine_name text not null,
  version text not null, action text not null, kind text not null, fingerprint text not null, title text not null,
  body text not null, resolved integer, resolved_by integer);
create index if not exists reports_open on reports(activation_id, fingerprint, resolved);
create table if not exists audit(id integer primary key, at integer not null, user_id integer, what text not null);
"""


def h(s):
    return hashlib.sha256(s.encode()).hexdigest()


def b32(raw):
    return base64.b32encode(raw).decode().rstrip("=")


def new_totp_secret():
    return b32(secrets.token_bytes(20))


def totp(secret, t, digits=6, step=30):
    """RFC 6238 time-based one-time code (SHA-1), as every authenticator app makes it."""
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    mac = hmac.new(key, struct.pack(">Q", int(t) // step), hashlib.sha1).digest()
    o = mac[-1] & 15
    return str((struct.unpack(">I", mac[o:o + 4])[0] & 0x7FFFFFFF) % 10 ** digits).zfill(digits)


def totp_ok(secret, code, t=None):
    code = re.sub(r"\s", "", code or "")
    if not re.fullmatch(r"\d{6}", code):
        return False
    t = time.time() if t is None else t
    return any(hmac.compare_digest(totp(secret, t + d * 30), code) for d in (-1, 0, 1))


def now():
    return int(time.time())


def esc(s):
    return html.escape(str(s if s is not None else ""), quote=True)


def hash_pw(pw):
    salt = secrets.token_bytes(16)
    d = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return "scrypt$" + salt.hex() + "$" + d.hex()


def check_pw(pw, stored):
    try:
        _, salt, d = stored.split("$")
        got = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1, dklen=32)
        return hmac.compare_digest(got.hex(), d)
    except (ValueError, TypeError):
        return False


B32 = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"          # no 0/O, 1/I: easy to read out and type


def new_key():
    return "CDAS-" + "-".join("".join(secrets.choice(B32) for _ in range(5)) for _ in range(5))


def norm_key(k):
    k = re.sub(r"[^A-Za-z0-9]", "", str(k or "")).upper()
    if not k.startswith("CDAS") or len(k) != 29:
        return None
    k = k[4:]
    return "CDAS-" + "-".join(k[i:i + 5] for i in range(0, 25, 5))


def asset_id(version, name):
    return zlib.crc32(f"{version}/{name}".encode()) & 0x7FFFFFFF


def fetch_upstream(url, timeout=900):
    req = urllib.request.Request(url, headers={"User-Agent": "GeneticRX-Software-mirror",
                                               "Accept": "application/vnd.github+json" if "api.github.com" in url else "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _mirror_one(S, url, want, meta, fetch, log):
    want = str(want or "").lower()
    if not re.fullmatch(r"[0-9a-f]{64}", want):
        raise ValueError(f"{url}: no SHA-256 to check it against")
    have = S.mirror_get(url)
    if have and have["sha256"] == want:
        # A matching database digest is not proof that the cached bytes are still intact.
        # Verify the on-disk object before treating it as a cache hit; otherwise repair it
        # from the pinned upstream source below.
        cached = hashlib.sha256()
        try:
            with open(S.mirror_path(have), "rb") as f:
                for block in iter(lambda: f.read(1 << 20), b""):
                    cached.update(block)
        except OSError:
            pass
        else:
            if hmac.compare_digest(cached.hexdigest(), want):
                S.run("update mirror set item=?, version=?, license=?, source=?, public=? where url=?", meta["item"],
                      meta["version"], meta["license"], meta["source"], meta["public"], url)
                return
    data = fetch(url)
    got = hashlib.sha256(data).hexdigest()
    if got != want:
        raise ValueError(f"{url}: SHA-256 {got[:16]}… does not match the expected {want[:16]}…; not kept")
    S.mirror_put(url, data, "file", meta)
    log(f"mirrored {url} ({len(data)} bytes)")


def mirror_sync(S, entries, fetch=fetch_upstream, log=print):
    """Copy each listed helper program onto the portal, pinned to the listed version and checked against its
    SHA-256 (the list's own, or GitHub's published digest). A GitHub entry also stores that release's JSON, cut
    down to the listed files, so the app's own "which file?" question is answered by the same pinned copy."""
    for e in entries:
        meta = {"item": e["item"], "version": e["version"], "license": e["license"], "source": e.get("source", ""),
                "public": 1 if e.get("public") else 0}
        if "url" in e:
            _mirror_one(S, e["url"], e["sha256"], meta, fetch, log)
            continue
        repo, tag = e["github"], e["tag"]
        api = f"https://api.github.com/repos/{repo}/releases/tags/{tag}"
        rel = json.loads(fetch(api))
        pats = [re.compile(p) for p in e["assets"]]
        keep = [a for a in rel.get("assets", []) if any(p.search(a.get("name", "")) for p in pats)]
        if not keep:
            raise ValueError(f"{e['item']}: none of the listed files is in {repo} {tag}")
        for a in keep:
            u = str(a.get("browser_download_url") or "")
            if not u.startswith(f"https://github.com/{repo}/releases/download/"):
                raise ValueError(f"{a.get('name')}: unexpected download address {u}")
            d = str(a.get("digest") or "")
            if not d.startswith("sha256:"):
                raise ValueError(f"{a.get('name')}: GitHub published no SHA-256 for it; not mirrored")
            _mirror_one(S, u, d[7:], meta, fetch, log)
        slim = {k: rel.get(k) for k in ("tag_name", "name", "published_at", "body", "html_url")}
        slim["assets"] = [{k: a.get(k) for k in ("id", "name", "size", "digest", "browser_download_url", "content_type")}
                          for a in keep]
        doc = json.dumps(slim).encode()
        for u in [api] + ([f"https://api.github.com/repos/{repo}/releases/latest"] if e.get("latest") else []):
            S.mirror_put(u, doc, "json", meta)


class Store:
    def __init__(self, data):
        self.data = data
        os.makedirs(os.path.join(data, "releases"), exist_ok=True)
        self.lock = threading.Lock()
        self.db = sqlite3.connect(os.path.join(data, "portal.db"), check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("pragma journal_mode=wal")
        self.db.executescript(SCHEMA)
        cols = {r[1] for r in self.db.execute("pragma table_info(users)")}
        for c in ("totp", "totp_new", "recovery"):           # two-step sign-in (added 12-25)
            if c not in cols:
                self.db.execute(f"alter table users add column {c} text")
        try:
            os.chmod(os.path.join(data, "portal.db"), 0o600)
        except OSError:
            pass

    def close(self):
        """Close the SQLite connection owned by this store."""
        with self.lock:
            self.db.close()

    def q(self, sql, *a):
        with self.lock:
            return self.db.execute(sql, a).fetchall()

    def one(self, sql, *a):
        r = self.q(sql, *a)
        return r[0] if r else None

    def run(self, sql, *a):
        with self.lock:
            c = self.db.execute(sql, a)
            return c.lastrowid

    def log(self, user_id, what):
        self.run("insert into audit(at, user_id, what) values(?,?,?)", now(), user_id, what[:500])

    # ---- staff
    def invite(self, email, admin=False, by_user=None):
        email = email.strip().lower()
        if not re.fullmatch(r"[^@\s]{1,64}@[^@\s]{1,190}\.[A-Za-z]{2,24}", email):
            raise ValueError("That isn't an email address.")
        if self.one("select 1 from users where email=?", email):
            raise ValueError("Someone already has an account with that email.")
        code = secrets.token_urlsafe(24)
        self.run("insert into invites(code, email, admin, created, expires, by_user) values(?,?,?,?,?,?)",
                 h(code), email, int(bool(admin)), now(), now() + INVITE_HOURS * 3600, by_user)
        self.log(by_user, f"invited {email}{' as admin' if admin else ''}")
        return code

    # ---- a sign-up form an admin opens for one person's IP address, for one staff account
    def open_signup(self, ip, minutes=30, by_user=None):
        if not re.fullmatch(r"[0-9a-fA-F.:]{3,45}", ip or ""):
            raise ValueError("That isn't an IP address.")
        self.run("insert into ip_signups(ip, created, expires, by_user) values(?,?,?,?)", ip, now(),
                 now() + int(minutes) * 60, by_user)
        self.log(by_user, f"opened the sign-up form for {ip} for {int(minutes)} minutes")

    def signup_for(self, ip):
        return self.one("select * from ip_signups where ip=? and used is null and expires>? order by id desc", ip or "", now())

    def close_signup(self, ip, by_user=None):
        self.run("update ip_signups set used=? where ip=? and used is null", now(), ip)
        self.log(by_user, f"closed the sign-up form for {ip}")

    def signup(self, ip, name, email, pw):
        row = self.signup_for(ip)
        if not row:
            raise LookupError("closed")
        email = str(email or "").strip().lower()
        if not re.fullmatch(r"[^@\s]{1,64}@[^@\s]{1,190}\.[A-Za-z]{2,24}", email):
            raise ValueError("That isn't an email address.")
        if self.one("select 1 from users where email=?", email):
            raise ValueError("Someone already has an account with that email.")
        name = str(name or "").strip()
        if not 1 <= len(name) <= 80:
            raise ValueError("Type your name.")
        if len(pw) < 12:
            raise ValueError("Use a password of at least 12 characters.")
        uid = self.run("insert into users(email, name, pw, admin, created) values(?,?,?,0,?)", email, name, hash_pw(pw), now())
        self.run("update ip_signups set used=? where id=?", now(), row["id"])
        self.log(uid, f"made an account for {email} on the sign-up form opened for {ip}")
        return uid

    def open_invite(self, code):
        return self.one("select * from invites where code=? and used is null and expires>?", h(code or ""), now())

    def accept(self, code, name, pw):
        inv = self.open_invite(code)
        if not inv:
            raise ValueError("This invite link has expired or was already used. Ask an admin for a new one.")
        name = name.strip()
        if not 1 <= len(name) <= 80:
            raise ValueError("Type your name.")
        if len(pw) < 12:
            raise ValueError("Use a password of at least 12 characters.")
        uid = self.run("insert into users(email, name, pw, admin, created) values(?,?,?,?,?)",
                       inv["email"], name, hash_pw(pw), inv["admin"], now())
        self.run("update invites set used=? where code=?", now(), inv["code"])
        self.log(uid, f"accepted invite for {inv['email']}")
        return uid

    def login(self, email, pw):
        u = self.one("select * from users where email=?", (email or "").strip().lower())
        if not u or u["disabled"] or not check_pw(pw or "", u["pw"]):
            return None
        sid, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
        self.run("insert into sessions(id, user_id, csrf, expires) values(?,?,?,?)", h(sid), u["id"], csrf,
                 now() + SESSION_DAYS * 86400)
        self.run("delete from sessions where expires<?", now())
        return sid

    # ---- two-step sign-in
    def check_pw_only(self, email, pw):
        u = self.one("select * from users where email=?", (email or "").strip().lower())
        if not u or u["disabled"] or not check_pw(pw or "", u["pw"]):
            return None
        return u

    def new_session(self, uid):
        sid, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
        self.run("insert into sessions(id, user_id, csrf, expires) values(?,?,?,?)", h(sid), uid, csrf,
                 now() + SESSION_DAYS * 86400)
        self.run("delete from sessions where expires<?", now())
        return sid

    def pending_login(self, uid):
        tok = secrets.token_urlsafe(32)
        with self.lock:
            PENDING[h(tok)] = (uid, time.time() + 300)
            for k in [k for k, v in PENDING.items() if v[1] < time.time()]:
                PENDING.pop(k, None)
        return tok

    def finish_login(self, tok, code):
        """The second step: a code from the authenticator, or one unused recovery code. Returns a session id."""
        with self.lock:
            v = PENDING.get(h(tok or ""))
        if not v or v[1] < time.time():
            return None
        u = self.one("select * from users where id=? and disabled=0", v[0])
        if not u or not u["totp"]:
            return None
        ok = totp_ok(u["totp"], code)
        if not ok:
            rec = json.loads(u["recovery"] or "[]")
            c = h(re.sub(r"[^a-z0-9]", "", (code or "").lower()))
            if c in rec:
                rec.remove(c)
                self.run("update users set recovery=? where id=?", json.dumps(rec), u["id"])
                self.log(u["id"], f"two-step sign-in with a recovery code ({len(rec)} left)")
                ok = True
        if not ok:
            return None
        with self.lock:
            PENDING.pop(h(tok), None)
        return self.new_session(u["id"])

    def start_2fa(self, uid):
        sec = new_totp_secret()
        self.run("update users set totp_new=? where id=?", sec, uid)
        return sec

    def confirm_2fa(self, uid, code):
        u = self.one("select * from users where id=?", uid)
        if not u or not u["totp_new"] or not totp_ok(u["totp_new"], code):
            return None
        codes = [secrets.token_hex(4) for _ in range(10)]
        codes = [c[:4] + "-" + c[4:] for c in codes]
        self.run("update users set totp=totp_new, totp_new=null, recovery=? where id=?",
                 json.dumps([h(c.replace("-", "")) for c in codes]), uid)
        self.log(uid, "turned on two-step sign-in")
        return codes

    def stop_2fa(self, uid, code):
        u = self.one("select * from users where id=?", uid)
        if not u or not u["totp"] or not totp_ok(u["totp"], code):
            return False
        self.run("update users set totp=null, totp_new=null, recovery=null where id=?", uid)
        self.log(uid, "turned off two-step sign-in")
        return True

    def reset_2fa(self, email):
        u = self.one("select * from users where email=?", email.strip().lower())
        if not u:
            raise LookupError(email)
        self.run("update users set totp=null, totp_new=null, recovery=null where id=?", u["id"])
        self.log(u["id"], "two-step sign-in cleared from the server (reset-2fa)")

    def session(self, sid):
        if not sid:
            return None
        return self.one("select s.csrf, s.id sid, u.* from sessions s join users u on u.id=s.user_id "
                        "where s.id=? and s.expires>? and u.disabled=0", h(sid), now())

    def logout(self, sid):
        self.run("delete from sessions where id=?", h(sid or ""))

    # ---- keys and activations
    def make_key(self, user_id, product=PRODUCT, by_user=None):
        k = new_key()
        self.run("insert into keys(user_id, product, hash, last4, created, max_machines) values(?,?,?,?,?,?)",
                 user_id, product, h(k), k[-4:], now(), MAX_MACHINES)
        self.log(by_user or user_id, f"made key …{k[-4:]} for user {user_id}")
        return k

    def revoke_key(self, key_id, by_user):
        self.run("update keys set revoked=? where id=? and revoked is null", now(), key_id)
        self.run("update activations set revoked=? where key_id=? and revoked is null", now(), key_id)
        self.log(by_user, f"turned off key {key_id}")

    def activate(self, key, machine, machine_name, version):
        k = norm_key(key)
        if not k:
            return None, "That isn't an activation key (it looks like CDAS-XXXXX-XXXXX-XXXXX-XXXXX-XXXXX)."
        row = self.one("select k.*, u.disabled from keys k join users u on u.id=k.user_id where k.hash=?", h(k))
        if not row or row["revoked"] or row["disabled"]:
            return None, "This key isn't valid. Get your key from the staff portal."
        machine = h("m:" + str(machine or ""))
        old = self.one("select id from activations where key_id=? and machine=? and revoked is null", row["id"], machine)
        if old:
            self.run("update activations set revoked=? where id=?", now(), old["id"])
        n = self.one("select count(*) c from activations where key_id=? and revoked is null", row["id"])["c"]
        if n >= row["max_machines"]:
            return None, (f"This key is already used on {n} PCs. Remove one in the staff portal "
                          "(My PCs) and try again.")
        tok = secrets.token_urlsafe(32)
        self.run("insert into activations(key_id, machine, machine_name, token, created, last_check, app_version) "
                 "values(?,?,?,?,?,?,?)", row["id"], machine, str(machine_name or "")[:80], h(tok), now(), now(),
                 str(version or "")[:20])
        self.log(row["user_id"], f"activated {str(machine_name or '')[:80]} with key …{row['last4']}")
        return tok, None

    def activation(self, tok, version=None):
        if not tok:
            return None
        a = self.one("select a.*, k.revoked key_revoked, k.last4, u.disabled, u.name, u.id uid from activations a "
                     "join keys k on k.id=a.key_id join users u on u.id=k.user_id where a.token=?", h(tok))
        if not a or a["revoked"] or a["key_revoked"] or a["disabled"]:
            return None
        self.run("update activations set last_check=?, app_version=coalesce(?, app_version) where id=?",
                 now(), (str(version)[:20] if version else None), a["id"])
        return a

    def remove_pc(self, act_id, user):
        a = self.one("select a.id, k.user_id from activations a join keys k on k.id=a.key_id where a.id=?", act_id)
        if not a or (a["user_id"] != user["id"] and not user["admin"]):
            raise ValueError("Not your PC.")
        self.run("update activations set revoked=? where id=? and revoked is null", now(), act_id)
        self.log(user["id"], f"removed PC activation {act_id}")

    # ---- problem reports from activated PCs (the app scrubs names, folders and keys out first)
    def add_report(self, a, d):
        title = re.sub(r"[\x00-\x1f]", " ", str(d.get("title") or "")).strip()[:200]
        body = str(d.get("body") or "")
        if not title or len(body.encode()) > REPORT_MAX:
            raise ValueError("A report needs a title, and at most 512 KB of text.")
        fp = re.sub(r"[^0-9a-f]", "", str(d.get("fingerprint") or "").lower())[:40] or h(title)[:12]
        kind = d.get("kind") if d.get("kind") in ("crash", "task", "manual", "log") else "task"
        action = re.sub(r"[^\w\-]", "", str(d.get("action") or ""))[:40]
        version = re.sub(r"[^\w.\-]", "", str(d.get("version") or a["app_version"] or ""))[:20]
        old = self.one("select id from reports where activation_id=? and fingerprint=? and resolved is null",
                       a["id"], fp)
        if old:
            self.run("update reports set count=count+1, last_at=?, body=?, title=?, version=? where id=?",
                     now(), body, title, version, old["id"])
            return old["id"], False
        rid = self.run("insert into reports(at, last_at, activation_id, user_id, machine_name, version, action, kind, "
                       "fingerprint, title, body) values(?,?,?,?,?,?,?,?,?,?,?)", now(), now(), a["id"], a["uid"],
                       a["machine_name"], version, action, kind, fp, title, body)
        return rid, True

    def reports(self, open_only=False, since=0, limit=200):
        return self.q("select r.*, u.name person from reports r join users u on u.id=r.user_id where r.last_at>=? "
                      + ("and r.resolved is null " if open_only else "") + "order by r.last_at desc limit ?",
                      int(since), int(limit))

    # ---- releases
    def rel_dir(self, product, version):
        if product not in PRODUCT_SLUGS or not re.fullmatch(r"\d+\.\d+\.\d+", version):
            raise ValueError("bad product or version")
        return os.path.join(self.data, "releases", product, version)

    def put_file(self, product, version, name, src, length, sha):
        if not re.fullmatch(r"[\w.\-]{1,120}", name) or name.startswith("."):
            raise ValueError("bad file name")
        d = self.rel_dir(product, version)
        os.makedirs(d, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix="." + name + ".", suffix=".part", dir=d)
        g = hashlib.sha256()
        left = length
        try:
            with os.fdopen(fd, "wb") as f:
                while left > 0:
                    b = src.read(min(1 << 20, left))
                    if not b:
                        break
                    f.write(b)
                    g.update(b)
                    left -= len(b)
            if left or not hmac.compare_digest(g.hexdigest(), (sha or "").lower()):
                raise ValueError("upload incomplete or SHA-256 does not match")
            os.replace(tmp, os.path.join(d, name))
        except BaseException:
            try:
                os.remove(tmp)
            except FileNotFoundError:
                pass
            raise

    def publish(self, product, version, notes, names):
        d = self.rel_dir(product, version)
        files = []
        for n in names:
            p = os.path.join(d, os.path.basename(n))
            if not os.path.isfile(p):
                raise ValueError(f"{n} was not uploaded")
            g = hashlib.sha256()
            with open(p, "rb") as f:
                for b in iter(lambda: f.read(1 << 20), b""):
                    g.update(b)
            files.append({"name": os.path.basename(n), "size": os.path.getsize(p), "sha256": g.hexdigest()})
        self.run("insert or replace into releases(product, version, published, notes, files, live) values(?,?,?,?,?,1)",
                 product, version, now(), str(notes or "")[:20000], json.dumps(files))
        vkey = lambda r: tuple(int(x) for x in r["version"].split("."))
        old = sorted(self.q("select version from releases where product=?", product), key=vkey, reverse=True)[KEEP_RELEASES:]
        for r in old:
            # Remove the catalog entry first. If filesystem cleanup is interrupted, leftover bytes are
            # unreferenced; the live release catalog never points at files already deleted.
            self.run("delete from releases where product=? and version=?", product, r["version"])
            od = self.rel_dir(product, r["version"])
            try:
                for n in os.listdir(od) if os.path.isdir(od) else []:
                    try:
                        os.remove(os.path.join(od, n))
                    except OSError:
                        # Retention is best-effort after publication. An orphaned old file is safer than
                        # reporting a failed publish after the new release is already live.
                        pass
            except OSError:
                # A directory scan failure must not undo or misreport the completed publication.
                pass
        return files

    def releases(self, product):
        rows = self.q("select * from releases where product=? and live=1", product)
        return sorted(rows, key=lambda r: tuple(int(x) for x in r["version"].split(".")), reverse=True)

    # ---- mirror of the helper programs the app downloads
    def mirror_path(self, row):
        return os.path.join(self.data, "mirror", row["sha256"])

    def mirror_get(self, url):
        r = self.one("select * from mirror where url=?", str(url or ""))
        return r if r and os.path.isfile(self.mirror_path(r)) else None

    def mirror_put(self, url, data, kind, meta):
        sha = hashlib.sha256(data).hexdigest()
        d = os.path.join(self.data, "mirror")
        os.makedirs(d, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix="." + sha + ".", suffix=".part", dir=d)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.replace(tmp, os.path.join(d, sha))
        except BaseException:
            try:
                os.remove(tmp)
            except FileNotFoundError:
                pass
            raise
        self.run("insert or replace into mirror(url, sha256, size, kind, item, version, license, source, public, added) "
                 "values(?,?,?,?,?,?,?,?,?,?)", url, sha, len(data), kind, meta["item"], meta["version"],
                 meta["license"], meta["source"], meta["public"], now())
        return sha

    def mirror_files(self):
        return self.q("select * from mirror where kind='file' order by item collate nocase, url")

    def latest(self, product=PRODUCT):
        rows = self.q("select * from releases where product=? and live=1", product)
        if not rows:
            return None
        return max(rows, key=lambda r: tuple(int(x) for x in r["version"].split(".")))

    def feed(self, product=PRODUCT):
        r = self.latest(product)
        if not r:
            return None
        assets = [{"id": asset_id(r["version"], f["name"]), "name": f["name"], "size": f["size"],
                   "digest": "sha256:" + f["sha256"]} for f in json.loads(r["files"])]
        return {"tag_name": "v" + r["version"], "name": f"CD Archive Station {r['version']}", "body": r["notes"],
                "published_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(r["published"])), "html_url": "",
                "assets": assets}

    def asset_path(self, product, aid):
        for r in self.q("select * from releases where product=?", product):
            for f in json.loads(r["files"]):
                if asset_id(r["version"], f["name"]) == aid:
                    return os.path.join(self.rel_dir(product, r["version"]), f["name"]), f
        return None, None


# ---------------------------------------------------------------- pages
PRODUCTS = [
    {"slug": "cd-archive-station", "name": "CD Archive Station", "brand": "cdas", "logo": "/static/cdas-logo.svg",
     "tag": "Preserve every disc we own, exactly as it is.",
     "points": [
         ("Exact disc images", "Reads CDs and DVDs into exact images (BIN/CUE or ISO), with deep reads that check "
                               "every sector and re-read damaged ones."),
         ("Proof, not guesses", "Compares every disc with redump.org, AccurateRip and the CUETools database, so a "
                                "copy can be shown to be bit-identical to a known good one."),
         ("Repair", "Fixes damaged files from proven copies found online or on our own drives. The original is "
                    "always kept."),
         ("Libraries", "Disc, Book, Audio and Movie Libraries with cover art, folders, search and a player."),
         ("Internet Archive", "Searches and downloads from archive.org with a queue, resume and segmented "
                              "multi-server downloads."),
         ("Play and share", "Mounts and plays games (DOSBox and Wine helpers included) and shares a library with "
                            "invited friends, straight from PC to PC."),
         ("Off-site vault", "Copies the whole library to an external disk, a NAS or a synced cloud folder, checks every "
                            "file after writing it, keeps older versions and never deletes anything."),
     ]},
    {"slug": "dead-zombie-mining-co", "name": "Dead Zombie Mining Co.", "brand": "dzmc", "logo": "/static/dzmc-logo.svg",
     "tag": "Our own mining pool, with desktop apps for Windows, Linux and macOS.",
     "link": ("mainingu.geneticrx.online", "https://mainingu.geneticrx.online/"),
     "points": [
         ("Desktop miner", "One app per PC that checks the hardware, picks the best algorithm and mines to the "
                           "member's own MetaMask wallet."),
         ("Pool site", "Members see their rigs, earnings and payouts; admins see the whole pool."),
         ("In-game rewards", "Members who link Steam get in-game cash on the LGO server for what they mine."),
     ]},
    {"slug": "lgo", "name": "LGO", "brand": "lgo", "logo": "/static/lgo-logo.svg",
     "tag": "Our Project Zomboid game world: server, mods, radio and portal.",
     "link": ("lgo.geneticrx.online", "https://lgo.geneticrx.online/"),
     "points": [
         ("Game server and mods", "Our own merged mod pack, released on a timer with tested updates."),
         ("Radio and music", "Stations with original songs, covers and shows, also played by our Discord bot."),
         ("Player portal", "Characters, wallet, shop and the Studio tools that make the game's content."),
     ]},
]


PRODUCT_SLUGS = [p["slug"] for p in PRODUCTS]


def page(title, body, user=None, brand="cdas"):
    # every table scrolls inside its own box on a small screen, reachable by keyboard
    body = body.replace("<table>", '<div class="tw" tabindex="0"><table>').replace("</table>", "</table></div>")
    nav = ('<a href="/portal">My portal</a><a href="/downloads">Downloads</a>' + ('<a href="/admin">Admin</a>' if user and user["admin"] else "") +
           '<form method="post" action="/logout" class="inline"><input type="hidden" name="csrf" value="%s">'
           '<button class="linkbtn">Sign out</button></form>' % esc(user["csrf"])) if user else '<a href="/login">Staff sign in</a>'
    return f"""<!DOCTYPE html><html lang="en" data-brand="{esc(brand)}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex, nofollow">
<title>{esc(title)} · {SITE_NAME}</title><link rel="icon" href="/static/cdas-logo.svg"><link rel="stylesheet" href="/static/site.css">
</head><body><header class="top"><a class="mark" href="/"><img src="/static/cdas-logo.svg" alt="" width="32" height="32">
<span>{SITE_NAME}</span></a><nav>{nav}</nav></header><main>{body}</main>
<footer class="foot">© 2026 GeneticRX. For GeneticRX staff only. Our software is not for sale and must not be shared outside the company.</footer>
</body></html>"""


STEPS = [("Get an invite", "An admin sends you a one-time link. There is no public sign-up."),
         ("Sign in and make your key", "Choose a password, turn on two-step sign-in if you like, and make an activation "
                                       "key. One key works on up to 3 PCs."),
         ("Download and activate", "Install the app, paste the key once, and updates arrive from here by themselves.")]


def steps_html():
    return '<ol class="steps3">' + "".join(
        f'<li class="step"><span class="n" aria-hidden="true">{i}</span><h3>{esc(a)}</h3><p>{esc(b)}</p></li>'
        for i, (a, b) in enumerate(STEPS, 1)) + "</ol>"


TRUST = [("Staff only", "Accounts come from an admin's invite; activation keys are tied to a person and can be turned off."),
         ("Checked downloads", "Every file is listed with its SHA-256, and the apps check each update before installing it."),
         ("Updates to activated PCs only", "The update feed answers only PCs with a working activation."),
         ("Safer sign-in", "Passwords are stored as scrypt hashes, tries are rate limited, and two-step sign-in is one click away.")]


def home_page(user):
    cards = "".join(f"""<a class="pcard" data-brand="{p['brand']}" href="/software/{p['slug']}">
<img src="{p['logo']}" alt="" width="44" height="44"><span class="pname">{esc(p['name'])}</span><span class="ptag">{esc(p['tag'])}</span><span class="go">Read more</span></a>"""
                    for p in PRODUCTS)
    go = ('<a class="btn primary" href="/portal">Open my portal</a>' if user else
          '<a class="btn primary" href="/login">Staff sign in</a>')
    trust = "".join(f'<div class="tr"><h3>{esc(a)}</h3><p>{esc(b)}</p></div>' for a, b in TRUST)
    return page("Our software", f"""<section class="hero home"><p class="kicker">GeneticRX Software</p>
<h1>The software we build and use</h1>
<p class="lead">Everything here is made in-house for our own work: preserving our discs and media, running our mining
pool and our game world. Staff sign in to download it and get an activation key; nothing is sold or sent outside the
company.</p><p class="ctas">{go}<a class="btn" href="/software/{PRODUCT}">About CD Archive Station</a></p></section>
<section aria-labelledby="h-sw"><h2 id="h-sw" class="sec">Our software</h2><div class="grid">{cards}</div></section>
<section aria-labelledby="h-how"><h2 id="h-how" class="sec">How staff get it</h2>{steps_html()}</section>
<section aria-labelledby="h-trust"><h2 id="h-trust" class="sec">Built to be trusted</h2><div class="trust">{trust}</div></section>""", user)


def product_page(p, user):
    pts = "".join(f"<div class='feat'><h2>{esc(a)}</h2><p>{esc(b)}</p></div>" for a, b in p["points"])
    extra = ""
    if p["slug"] == PRODUCT:
        extra = ('<p class="cta"><a class="btn primary" href="/portal">Download and activate</a></p>' if user else
                 '<p class="cta"><a class="btn primary" href="/login">Staff sign in to download</a></p>')
    elif p.get("link"):
        extra = f'<p class="cta"><a class="btn" href="{esc(p["link"][1])}" rel="noopener">Open {esc(p["link"][0])}</a></p>'
    logo = f'<img src="{p["logo"]}" alt="" width="72" height="72">' if p["logo"] else '<span class="mono" aria-hidden="true"></span>'
    how = f'<section aria-labelledby="h-how"><h2 id="h-how" class="sec">How staff get it</h2>{steps_html()}</section>' \
        if p["slug"] == PRODUCT else ""
    return page(p["name"], f"""<section class="hero prod" data-brand="{p['brand']}">{logo}<div><h1>{esc(p['name'])}</h1>
<p class="lead">{esc(p['tag'])}</p></div></section><section class="feats">{pts}</section>{extra}{how}""", user, p["brand"])


def form_page(title, inner, user=None, error=None):
    err = f'<p class="err" role="alert">{esc(error)}</p>' if error else ""
    return page(title, f'<section class="narrow card"><h1>{esc(title)}</h1>{err}{inner}</section>', user)


def fmt_t(t):
    return time.strftime("%Y-%m-%d %H:%M", time.gmtime(t)) + " UTC" if t else "never"


def portal_page(S, user, new_key_text=None, error=None, notice=None):
    rel = S.latest()
    if rel:
        files = json.loads(rel["files"])
        dl = "".join(f'<li><a class="btn" href="/portal/download/{PRODUCT}/{esc(rel["version"])}/{esc(f["name"])}">'
                     f'{esc(f["name"])}</a> <span class="muted">{f["size"] / 1e6:.1f} MB · SHA-256 '
                     f'<code>{esc(f["sha256"][:16])}…</code></span></li>' for f in files)
        dl = f'<p>Version <b>{esc(rel["version"])}</b>, published {fmt_t(rel["published"])}.</p><ul class="files">{dl}</ul>'
    else:
        dl = '<p class="muted">No version has been published here yet.</p>'
    keys = S.q("select * from keys where user_id=? order by created desc", user["id"])
    krows = "".join(f'<tr><td><code>CDAS-…{esc(k["last4"])}</code></td><td>{fmt_t(k["created"])}</td>'
                    f'<td>{"Turned off" if k["revoked"] else "Active"}</td></tr>' for k in keys) or \
        '<tr><td colspan="3" class="muted">You have no key yet.</td></tr>'
    shown = (f'<div class="newkey" role="status"><p>Your new activation key. Copy it now: for safety it is shown only '
             f'once.</p><code class="key">{esc(new_key_text)}</code></div>') if new_key_text else ""
    acts = S.q("select a.* from activations a join keys k on k.id=a.key_id where k.user_id=? and a.revoked is null "
               "order by a.created desc", user["id"])
    arows = "".join(f'<tr><td>{esc(a["machine_name"] or "PC")}</td><td>{esc(a["app_version"])}</td><td>{fmt_t(a["last_check"])}</td>'
                    f'<td><form method="post" action="/portal/remove-pc"><input type="hidden" name="csrf" value="{esc(user["csrf"])}">'
                    f'<input type="hidden" name="id" value="{a["id"]}"><button class="btn danger small">Remove</button></form></td></tr>'
                    for a in acts) or '<tr><td colspan="4" class="muted">No PC is activated with your keys.</td></tr>'
    err = f'<p class="err" role="alert">{esc(error)}</p>' if error else ""
    if notice:
        err += f'<p class="newkey" role="status">{esc(notice)}</p>'
    on = S.one("select totp from users where id=?", user["id"])["totp"]
    tok = f'<input type="hidden" name="csrf" value="{esc(user["csrf"])}">'
    twostep = (f'<p><b>On.</b> Signing in asks for a code from your authenticator after your password.</p>'
               f'<form method="post" action="/portal/2fa/off" class="row">{tok}<label class="f">Code to turn it off'
               f'<input class="in" name="code" required inputmode="numeric" autocomplete="one-time-code" maxlength="8"></label>'
               f'<button class="btn danger">Turn off</button></form>') if on else \
        (f'<p class="muted">Off. With it on, a stolen password is not enough to sign in: you also type a code from an '
         f'authenticator app on your phone or PC.</p><form method="post" action="/portal/2fa/start">{tok}'
         f'<button class="btn primary">Turn on two-step sign-in</button></form>')
    body = f"""<section class="hero"><h1>Hello, {esc(user['name'])}</h1><p class="lead">Download CD Archive Station,
then start it and paste your activation key. Updates come from here by themselves once a PC is activated.</p></section>
{err}{shown}<section class="card"><h2>Download CD Archive Station</h2>{dl}
<p class="muted">Windows: the .msi file. Fedora: the .rpm. Ubuntu or Debian: the .deb.</p>
<p><a href="/downloads">All kept versions, other software and helper programs</a></p></section>
<section class="card"><h2>My activation keys</h2><table><thead><tr><th>Key</th><th>Made</th><th>State</th></tr></thead>
<tbody>{krows}</tbody></table><form method="post" action="/portal/new-key"><input type="hidden" name="csrf" value="{esc(user['csrf'])}">
<button class="btn primary">Make a new key</button></form><p class="muted">One key works on up to {MAX_MACHINES} PCs.</p></section>
<section class="card"><h2>My PCs</h2><table><thead><tr><th>PC</th><th>Version</th><th>Last check</th><th><span class="vh">Remove</span></th></tr></thead>
<tbody>{arows}</tbody></table><p class="muted">Remove a PC you no longer use to free its place. It stops at its next check.</p></section>
<section class="card"><h2>Two-step sign-in</h2>{twostep}</section>"""
    return page("My portal", body, user)


def fmt_size(n):
    return f"{n / 1e6:.1f} MB" if n >= 1e6 else f"{max(1, round(n / 1e3))} KB"


def file_kind(name):
    n = name.lower()
    if n.endswith(".msi"):
        return "Windows installer (.msi)"
    if n.endswith(".ps1") and n.startswith("install-"):
        return "Windows installer without MSI (PowerShell)"
    if n.endswith(".exe") and ("setup" in n or "install" in n):
        return "Windows installer (.exe)"
    if n.endswith(".rpm"):
        return "Fedora / Red Hat package (.rpm)"
    if n.endswith(".deb"):
        return "Ubuntu / Debian package (.deb)"
    if "patch" in n or n.endswith((".msp", ".patch", ".zip")):
        return "Patch or update"
    return "Other file"


def downloads_page(S, user):
    secs = []
    for p in PRODUCTS:
        rels = S.releases(p["slug"])
        if not rels:
            body = '<p class="muted">Nothing has been published here yet.</p>'
        else:
            parts = []
            for i, r in enumerate(rels):
                files = json.loads(r["files"])
                rows = "".join(f'<tr><td><a href="/portal/download/{esc(p["slug"])}/{esc(r["version"])}/{esc(f["name"])}">'
                               f'{esc(f["name"])}</a></td><td>{esc(file_kind(f["name"]))}</td>'
                               f'<td>{fmt_size(f["size"])}</td><td><code>{esc(f["sha256"][:16])}…</code></td></tr>'
                               for f in files)
                notes = (f'<details><summary>What changed</summary><pre class="notes">{esc(r["notes"])}</pre></details>'
                         if r["notes"].strip() else "")
                tag = " (newest)" if i == 0 else ""
                parts.append(f'<details class="rel"{" open" if i == 0 else ""}><summary>Version {esc(r["version"])}{tag}'
                             f' <span class="muted">published {fmt_t(r["published"])}</span></summary>'
                             f'<table><thead><tr><th>File</th><th>Type</th><th>Size</th><th>SHA-256</th></tr></thead>'
                             f'<tbody>{rows}</tbody></table>{notes}</details>')
            body = "".join(parts)
        logo = f'<img src="{p["logo"]}" alt="" width="32" height="32">' if p["logo"] else ""
        secs.append(f'<section class="card" data-brand="{p["brand"]}"><h2 class="dlh">{logo}{esc(p["name"])}</h2>{body}</section>')
    by = {}
    for m in S.mirror_files():
        by.setdefault((m["item"], m["version"], m["license"], m["source"]), []).append(m)
    hrows = "".join(
        f'<tr><td>{esc(k[0])}</td><td>{esc(k[1])}</td><td>{esc(k[2])}</td><td>'
        + "<br>".join(f'<a href="/api/v1/mirror?url={esc(urllib.parse.quote(m["url"], safe=""))}">'
                      f'{esc(m["url"].rsplit("/", 1)[-1])}</a> <span class="muted">{fmt_size(m["size"])}</span>' for m in ms)
        + "</td><td>" + (f'<a href="{esc(k[3])}" rel="noopener">Source</a>' if k[3].startswith("https://") else "") + "</td></tr>"
        for k, ms in by.items()) or '<tr><td colspan="5" class="muted">No helper programs are mirrored yet.</td></tr>'
    helpers = f"""<section class="card"><h2>Helper programs</h2><p class="muted">CD Archive Station downloads these
by itself when it needs them, from this copy first. Each one is pinned to a version we tested and checked by its SHA-256,
so a new outside release can't break an install.</p><table><thead><tr><th>Program</th><th>Version</th><th>Licence</th>
<th>Files</th><th><span class="vh">Source code</span></th></tr></thead><tbody>{hrows}</tbody></table></section>"""
    return page("Downloads", f"""<section class="hero"><h1>Downloads</h1><p class="lead">Installers, Linux packages and
updates for our software, the newest three versions of each, plus the helper programs CD Archive Station uses.</p></section>
{"".join(secs)}{helpers}""", user)


def admin_page(S, user, invite_link=None, error=None):
    users = S.q("select * from users order by created")
    urows = "".join(f"""<tr><td>{esc(u['name'])}</td><td>{esc(u['email'])}</td><td>{'Admin' if u['admin'] else 'Staff'}</td>
<td>{'Turned off' if u['disabled'] else 'Active'}</td><td>{fmt_t(u['created'])}</td><td>{'' if u['id'] == user['id'] else
f'''<form method="post" action="/admin/user"><input type="hidden" name="csrf" value="{esc(user['csrf'])}"><input type="hidden" name="id" value="{u['id']}">
<input type="hidden" name="disabled" value="{0 if u['disabled'] else 1}"><button class="btn small {'' if u['disabled'] else 'danger'}">{'Turn on' if u['disabled'] else 'Turn off'}</button></form>'''}</td></tr>"""
                    for u in users)
    keys = S.q("select k.*, u.name, (select count(*) from activations a where a.key_id=k.id and a.revoked is null) n "
               "from keys k join users u on u.id=k.user_id order by k.created desc")
    krows = "".join(f"""<tr><td><code>CDAS-…{esc(k['last4'])}</code></td><td>{esc(k['name'])}</td><td>{k['n']} of {k['max_machines']}</td>
<td>{'Turned off' if k['revoked'] else 'Active'}</td><td>{'' if k['revoked'] else
f'''<form method="post" action="/admin/revoke-key"><input type="hidden" name="csrf" value="{esc(user['csrf'])}"><input type="hidden" name="id" value="{k['id']}">
<button class="btn small danger">Turn off</button></form>'''}</td></tr>""" for k in keys) or '<tr><td colspan="5" class="muted">No keys yet.</td></tr>'
    acts = S.q("select a.*, u.name, k.last4 from activations a join keys k on k.id=a.key_id join users u on u.id=k.user_id "
               "where a.revoked is null order by a.last_check desc limit 200")
    arows = "".join(f"<tr><td>{esc(a['machine_name'])}</td><td>{esc(a['name'])}</td><td><code>…{esc(a['last4'])}</code></td>"
                    f"<td>{esc(a['app_version'])}</td><td>{fmt_t(a['last_check'])}</td></tr>" for a in acts) or \
        '<tr><td colspan="5" class="muted">No activated PCs.</td></tr>'
    rels = S.q("select * from releases order by published desc")
    rrows = "".join(f"<tr><td>{esc(r['product'])}</td><td>{esc(r['version'])}</td><td>{fmt_t(r['published'])}</td>"
                    f"<td>{len(json.loads(r['files']))}</td></tr>" for r in rels) or '<tr><td colspan="4" class="muted">None yet.</td></tr>'
    log = S.q("select a.*, u.name from audit a left join users u on u.id=a.user_id order by a.id desc limit 50")
    lrows = "".join(f"<tr><td>{fmt_t(x['at'])}</td><td>{esc(x['name'] or 'system')}</td><td>{esc(x['what'])}</td></tr>" for x in log)
    shown = (f'<div class="newkey" role="status"><p>Send this invite link to the person (it works once, for '
             f'{INVITE_HOURS} hours):</p><code class="key">{esc(invite_link)}</code></div>') if invite_link else ""
    err = f'<p class="err" role="alert">{esc(error)}</p>' if error else ""
    nrep = S.one("select count(*) c from reports where resolved is null")["c"]
    body = f"""<section class="hero"><h1>Admin</h1><p><a href="/admin/reports">Problem reports from the PCs</a> ({nrep} open)</p></section>{err}{shown}
<section class="card"><h2>Invite someone</h2><form method="post" action="/admin/invite" class="row">
<input type="hidden" name="csrf" value="{esc(user['csrf'])}"><label class="f">Email<input class="in" type="email" name="email" required autocomplete="off"></label>
<label class="check"><input type="checkbox" name="admin" value="1"> Admin</label><button class="btn primary">Make invite link</button></form></section>
<section class="card"><h2>Staff</h2><table><thead><tr><th>Name</th><th>Email</th><th>Role</th><th>State</th><th>Since</th><th><span class="vh">Action</span></th></tr></thead><tbody>{urows}</tbody></table></section>
<section class="card"><h2>Activation keys</h2><table><thead><tr><th>Key</th><th>Owner</th><th>PCs</th><th>State</th><th><span class="vh">Action</span></th></tr></thead><tbody>{krows}</tbody></table></section>
<section class="card"><h2>Activated PCs</h2><table><thead><tr><th>PC</th><th>Person</th><th>Key</th><th>Version</th><th>Last check</th></tr></thead><tbody>{arows}</tbody></table></section>
<section class="card"><h2>Published versions</h2><table><thead><tr><th>Software</th><th>Version</th><th>Published</th><th>Files</th></tr></thead><tbody>{rrows}</tbody></table></section>
<section class="card"><h2>Recent activity</h2><table><thead><tr><th>When</th><th>Who</th><th>What</th></tr></thead><tbody>{lrows}</tbody></table></section>"""
    return page("Admin", body, user)


def reports_page(S, user):
    rows = S.reports(limit=300)
    tr = "".join(f"""<tr><td>{fmt_t(r['last_at'])}</td><td><a href="/admin/reports/{r['id']}">{esc(r['title'])}</a></td>
<td>{esc(r['kind'])}</td><td>{esc(r['machine_name'])}<div class="muted">{esc(r['person'])}</div></td><td>{esc(r['version'])}</td>
<td>{r['count']}</td><td>{'Fixed' if r['resolved'] else 'Open'}</td></tr>""" for r in rows) or \
        '<tr><td colspan="7" class="muted">No problem reports yet.</td></tr>'
    body = f"""<section class="hero"><h1>Problem reports</h1><p>Sent by activated PCs when a task fails or the app crashes.
User and PC folders, addresses and keys are removed on the PC before sending. On the server, <code>server.py reports</code>
prints them as JSON.</p></section>
<section class="card"><table><thead><tr><th>Last seen</th><th>Problem</th><th>Kind</th><th>PC</th><th>Version</th><th>Times</th><th>State</th></tr></thead>
<tbody>{tr}</tbody></table></section>"""
    return page("Problem reports", body, user)


def report_page(S, user, r):
    fix = "" if r["resolved"] else f"""<form method="post" action="/admin/reports/{r['id']}/fixed"><input type="hidden" name="csrf" value="{esc(user['csrf'])}">
<button class="btn">Mark as fixed</button></form>"""
    body = f"""<section class="hero"><h1>{esc(r['title'])}</h1><p><a href="/admin/reports">All problem reports</a></p></section>
<section class="card"><p>{esc(r['machine_name'])} ({esc(r['person'])}) · version {esc(r['version'])} · {esc(r['kind'])} · task {esc(r['action'])}
· seen {r['count']} time{'s' if r['count'] != 1 else ''} · first {fmt_t(r['at'])} · last {fmt_t(r['last_at'])}
· {'fixed' if r['resolved'] else 'open'} · fingerprint <code>{esc(r['fingerprint'])}</code></p>{fix}
<pre class="notes">{esc(r['body'])}</pre></section>"""
    return page(r["title"][:60], body, user)


# ---------------------------------------------------------------- HTTP
class Limiter:
    def __init__(self, per_min):
        self.per_min, self.hits, self.lock = per_min, {}, threading.Lock()

    def ok(self, k):
        t = time.time()
        with self.lock:
            v = [x for x in self.hits.get(k, []) if t - x < 60]
            v.append(t)
            self.hits[k] = v
            if len(self.hits) > 5000:       # many addresses: forget the quiet ones
                self.hits = {a: h for a, h in self.hits.items() if t - h[-1] < 60}
            return len(v) <= self.per_min


LOGIN_LIMIT = Limiter(10)
CODE_LIMIT = Limiter(6)
PENDING = {}                  # second-step tokens: hash -> (user id, expires), five minutes
REPORT_LIMIT = Limiter(30)
REPORT_MAX = 512 * 1024
ACTIVATE_LIMIT = Limiter(20)
MIRROR_LIMIT = Limiter(120)
PROGRAM_LIMIT = Limiter(1500)   # an update asks for each changed file
CSP = ("default-src 'none'; style-src 'self'; img-src 'self' data:; form-action 'self'; base-uri 'none'; "
       "frame-ancestors 'none'")


class Portal(BaseHTTPRequestHandler):
    S = None
    host = "software.geneticrx.online"
    upload_token = None
    program_token = None        # its own token, so that the one on the CI runner can't touch the other programs
    program_keys = {}
    server_version = "software-portal"
    sys_version = ""

    def log_message(self, fmt, *a):
        pass

    def ip(self):
        return self.headers.get("X-Real-IP") or self.client_address[0]

    def send(self, code, body, ctype="text/html; charset=utf-8", extra=None):
        b = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Content-Security-Policy", CSP)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(b)

    def js(self, code, obj):
        return self.send(code, json.dumps(obj), "application/json")

    def redirect(self, to, extra=None):
        self.send(303, b"", "text/plain", {"Location": to, **(extra or {})})

    def sid(self):
        m = re.search(r"(?:^|;\s*)gs_s=([A-Za-z0-9_\-]{20,80})", self.headers.get("Cookie", ""))
        return m.group(1) if m else None

    def user(self):
        return self.S.session(self.sid())

    def form(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None
        if not 0 <= n <= 16384:
            return None
        return {k: v[0] for k, v in urllib.parse.parse_qs(self.rfile.read(n).decode("utf-8", "replace")).items()}

    def body_json(self, limit=16384):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None
        if not 0 <= n <= limit:
            if limit < n <= 4 * limit:              # a bit too big: read it away first, so the sender gets our
                left = n                            # answer instead of a broken connection mid-upload
                while left > 0:
                    got = self.rfile.read(min(left, 1 << 16))
                    if not got:
                        break
                    left -= len(got)
            else:
                self.close_connection = True
            return None
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return None

    def bearer(self):
        a = self.headers.get("Authorization", "")
        return a[7:].strip() if a.lower().startswith("bearer ") else ""

    def same_origin(self):
        o = self.headers.get("Origin")
        return o is None or o == f"https://{self.host}"

    def static(self, name):
        p = os.path.join(HERE, "static", name)
        if not re.fullmatch(r"[\w.\-]+", name) or not os.path.isfile(p):
            return self.send(404, "Not found", "text/plain")
        ctype = {"css": "text/css", "svg": "image/svg+xml", "png": "image/png"}.get(name.rsplit(".", 1)[-1], "text/plain")
        with open(p, "rb") as f:
            self.send(200, f.read(), ctype + ("; charset=utf-8" if ctype == "text/css" else ""))

    def send_file(self, path, name, ctype="application/octet-stream", extra=None):
        size = os.path.getsize(path)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(size))
        self.send_header("Content-Disposition", f'attachment; filename="{name}"')
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(path, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""):
                self.wfile.write(b)

    def do_HEAD(self):
        return self.do_GET()

    def do_GET(self):
        S, path = self.S, urllib.parse.urlparse(self.path).path
        if path.startswith("/static/"):
            return self.static(path[8:])
        if path.startswith("/releases/"):
            return program_releases.get(self, program_releases.Store(S.data), path, PROGRAM_LIMIT)
        if path == "/health":
            return self.js(200, {"ok": True})
        if path.startswith("/api/v1/updates/"):
            return self.updates(path[len("/api/v1/updates"):])
        if path == "/api/v1/mirror":
            return self.mirror()
        u = self.user()
        if path == "/":
            return self.send(200, home_page(u))
        m = re.fullmatch(r"/software/([a-z0-9\-]+)", path)
        if m:
            p = next((x for x in PRODUCTS if x["slug"] == m.group(1)), None)
            return self.send(200, product_page(p, u)) if p else self.send(404, page("Not found", "<h1>Not found</h1>", u))
        if path == "/login":
            return self.send(200, login_form(signup=bool(S.signup_for(self.ip()))))
        if path == "/signup":
            if not S.signup_for(self.ip()):
                return self.send(404, page("Not found", "<h1>Not found</h1>", u))
            return self.send(200, signup_form())
        m = re.fullmatch(r"/invite/([A-Za-z0-9_\-]{20,60})", path)
        if m:
            inv = S.open_invite(m.group(1))
            if not inv:
                return self.send(410, form_page("Invite", "<p>This invite link has expired or was already used. "
                                                          "Ask an admin for a new one.</p>"))
            return self.send(200, invite_form(m.group(1), inv["email"]))
        if not u:
            return self.redirect("/login")
        if path == "/portal":
            return self.send(200, portal_page(S, u))
        if path == "/downloads":
            return self.send(200, downloads_page(S, u))
        m = re.fullmatch(r"/portal/download/([a-z0-9\-]+)/(\d+\.\d+\.\d+)/([\w.\-]+)", path)
        if m:
            r = S.one("select * from releases where product=? and version=?", m.group(1), m.group(2))
            if not r or m.group(3) not in [f["name"] for f in json.loads(r["files"])]:
                return self.send(404, page("Not found", "<h1>Not found</h1>", u))
            S.log(u["id"], f"downloaded {m.group(3)}")
            return self.send_file(os.path.join(S.rel_dir(m.group(1), m.group(2)), m.group(3)), m.group(3))
        if path == "/admin":
            if not u["admin"]:
                return self.send(403, page("Not allowed", "<h1>Admins only</h1>", u))
            return self.send(200, admin_page(S, u))
        m = re.fullmatch(r"/admin/reports(?:/(\d{1,12}))?", path)
        if m:
            if not u:
                return self.redirect("/login")
            if not u["admin"]:
                return self.send(403, page("Not allowed", "<h1>Admins only</h1>", u))
            if not m.group(1):
                return self.send(200, reports_page(S, u))
            r = S.one("select r.*, u.name person from reports r join users u on u.id=r.user_id where r.id=?", int(m.group(1)))
            return self.send(200, report_page(S, u, r)) if r else self.send(404, page("Not found", "<h1>Not found</h1>", u))
        return self.send(404, page("Not found", "<h1>Not found</h1>", u))

    def mirror(self):
        if not MIRROR_LIMIT.ok(self.ip()):
            return self.js(429, {"message": "Too many downloads at once. Wait a minute."})
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        url = (q.get("url") or [""])[0]
        row = self.S.mirror_get(url)
        if not row:
            return self.js(404, {"message": "Not mirrored"})
        if not row["public"] and not (self.S.activation(self.bearer()) or self.user()):
            return self.js(401, {"message": "Activate this PC or sign in to the staff portal first."})
        name = re.sub(r"[^\w.\-]", "_", url.rstrip("/").rsplit("/", 1)[-1])[:120] or "file"
        if row["kind"] == "json":
            return self.send_file(self.S.mirror_path(row), name + ".json", "application/json", {"X-Sha256": row["sha256"]})
        return self.send_file(self.S.mirror_path(row), name, extra={"X-Sha256": row["sha256"]})

    def updates(self, rest):
        """The GitHub-shaped feed CD Archive Station's updater reads, for activated PCs only."""
        a = self.S.activation(self.bearer(), self.headers.get("X-CDAS-Version"))
        if not a:
            return self.js(401, {"message": "This PC isn't activated (or its key was turned off)."})
        base = f"/repos/{REPO}"
        if rest == base:
            return self.js(200, {"full_name": REPO, "private": True})
        if rest == base + "/releases/latest":
            f = self.S.feed()
            return self.js(200, f) if f else self.js(404, {"message": "Not Found"})
        m = re.fullmatch(re.escape(base) + r"/releases/assets/(\d{1,12})", rest)
        if m:
            p, f = self.S.asset_path(PRODUCT, int(m.group(1)))
            if p and os.path.isfile(p):
                return self.send_file(p, f["name"])
        return self.js(404, {"message": "Not Found"})

    def do_POST(self):
        S, path = self.S, urllib.parse.urlparse(self.path).path
        if path.startswith("/api/v1/"):
            return self.api_post(path)
        if not self.same_origin():
            return self.send(403, "Forbidden", "text/plain")
        d = self.form()
        if d is None:
            return self.send(400, "Bad request", "text/plain")
        if path == "/login":
            if not LOGIN_LIMIT.ok(self.ip()):
                return self.send(429, login_form("Too many tries. Wait a minute and try again."))
            u = S.check_pw_only(d.get("email", ""), d.get("password", ""))
            if not u:
                return self.send(403, login_form("That email and password don't match an active account."))
            if u["totp"]:
                return self.send(200, code_form(S.pending_login(u["id"])))
            sid = S.new_session(u["id"])
            return self.redirect("/portal", {"Set-Cookie": f"gs_s={sid}; Path=/; HttpOnly; Secure; SameSite=Lax; "
                                                           f"Max-Age={SESSION_DAYS * 86400}"})
        if path == "/login/code":
            if not CODE_LIMIT.ok(self.ip()):
                return self.send(429, code_form(d.get("pending", ""), "Too many tries. Wait a minute and try again."))
            sid = S.finish_login(d.get("pending", ""), d.get("code", ""))
            if not sid:
                return self.send(403, code_form(d.get("pending", ""), "That code didn't work. Codes change every 30 "
                                                "seconds: type the one showing now. If this keeps failing, sign in again."))
            return self.redirect("/portal", {"Set-Cookie": f"gs_s={sid}; Path=/; HttpOnly; Secure; SameSite=Lax; "
                                                           f"Max-Age={SESSION_DAYS * 86400}"})
        if path == "/signup":
            if not S.signup_for(self.ip()):
                return self.send(404, page("Not found", "<h1>Not found</h1>"))
            if not LOGIN_LIMIT.ok(self.ip()):
                return self.send(429, "Too many tries", "text/plain")
            try:
                if d.get("password", "") != d.get("password2", ""):
                    raise ValueError("The two passwords are not the same.")
                S.signup(self.ip(), d.get("name", ""), d.get("email", ""), d.get("password", ""))
            except ValueError as e:
                return self.send(400, signup_form(str(e)))
            except LookupError:
                return self.send(404, page("Not found", "<h1>Not found</h1>"))
            return self.redirect("/login?welcome=1")
        m = re.fullmatch(r"/invite/([A-Za-z0-9_\-]{20,60})", path)
        if m:
            if not LOGIN_LIMIT.ok(self.ip()):
                return self.send(429, "Too many tries", "text/plain")
            inv = S.open_invite(m.group(1))
            try:
                if d.get("password", "") != d.get("password2", ""):
                    raise ValueError("The two passwords are not the same.")
                S.accept(m.group(1), d.get("name", ""), d.get("password", ""))
            except ValueError as e:
                return self.send(400, invite_form(m.group(1), inv["email"] if inv else "", str(e)))
            return self.redirect("/login?welcome=1")
        u = self.user()
        if not u or not hmac.compare_digest(d.get("csrf", ""), u["csrf"]):
            return self.redirect("/login")
        if path == "/logout":
            S.logout(self.sid())
            return self.redirect("/", {"Set-Cookie": "gs_s=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Lax"})
        if path == "/portal/2fa/start":
            return self.send(200, twostep_page(u, S.start_2fa(u["id"])))
        if path == "/portal/2fa/confirm":
            codes = S.confirm_2fa(u["id"], d.get("code", ""))
            if not codes:
                fresh = S.one("select totp_new from users where id=?", u["id"])["totp_new"]
                return self.send(400, twostep_page(u, fresh, error="That code didn't match. Check the phone or PC clock "
                                                   "and type the code showing now.") if fresh else
                                 portal_page(S, u, error="Start again: press Turn on two-step sign-in."))
            return self.send(200, recovery_page(u, codes))
        if path == "/portal/2fa/off":
            if not S.stop_2fa(u["id"], d.get("code", "")):
                return self.send(400, portal_page(S, u, error="To turn two-step sign-in off, type a code from your authenticator."))
            return self.send(200, portal_page(S, self.S.session(self.sid()), notice="Two-step sign-in is off."))
        if path == "/portal/new-key":
            return self.send(200, portal_page(S, u, new_key_text=S.make_key(u["id"])))
        if path == "/portal/remove-pc":
            try:
                S.remove_pc(int(d.get("id", "0")), u)
            except ValueError as e:
                return self.send(400, portal_page(S, u, error=str(e)))
            return self.redirect("/portal")
        if not u["admin"]:
            return self.send(403, page("Not allowed", "<h1>Admins only</h1>", u))
        if path == "/admin/invite":
            try:
                code = S.invite(d.get("email", ""), d.get("admin") == "1", u["id"])
            except ValueError as e:
                return self.send(400, admin_page(S, u, error=str(e)))
            return self.send(200, admin_page(S, u, invite_link=f"https://{self.host}/invite/{code}"))
        if path == "/admin/user":
            uid = int(d.get("id", "0"))
            if uid != u["id"]:
                S.run("update users set disabled=? where id=?", 1 if d.get("disabled") == "1" else 0, uid)
                if d.get("disabled") == "1":
                    S.run("delete from sessions where user_id=?", uid)
                S.log(u["id"], f"{'turned off' if d.get('disabled') == '1' else 'turned on'} user {uid}")
            return self.redirect("/admin")
        if path == "/admin/revoke-key":
            S.revoke_key(int(d.get("id", "0")), u["id"])
            return self.redirect("/admin")
        m = re.fullmatch(r"/admin/reports/(\d{1,12})/fixed", path)
        if m:
            S.run("update reports set resolved=?, resolved_by=? where id=? and resolved is null", now(), u["id"], int(m.group(1)))
            S.log(u["id"], f"marked problem report {m.group(1)} fixed")
            return self.redirect("/admin/reports")
        return self.send(404, page("Not found", "<h1>Not found</h1>", u))

    def api_post(self, path):
        S = self.S
        if path == "/api/v1/activate":
            if not ACTIVATE_LIMIT.ok(self.ip()):
                return self.js(429, {"ok": False, "message": "Too many tries. Wait a minute and try again."})
            d = self.body_json()
            if d is None:
                return self.js(400, {"ok": False, "message": "bad request"})
            tok, err = S.activate(d.get("key"), d.get("machine"), d.get("machine_name"), d.get("version"))
            if not tok:
                return self.js(403, {"ok": False, "message": err})
            a = S.activation(tok)
            return self.js(200, {"ok": True, "token": tok, "name": a["name"], "key": "CDAS-…" + a["last4"],
                                 "check_hours": CHECK_HOURS, "grace_days": GRACE_DAYS})
        if path == "/api/v1/check":
            d = self.body_json() or {}
            a = S.activation(self.bearer(), d.get("version"))
            if not a:
                return self.js(403, {"ok": False, "message": "This PC's activation was turned off. Ask an admin, or "
                                                             "get a new key from the staff portal."})
            return self.js(200, {"ok": True, "name": a["name"], "key": "CDAS-…" + a["last4"],
                                 "check_hours": CHECK_HOURS, "grace_days": GRACE_DAYS})
        if path == "/api/v1/report":
            a = S.activation(self.bearer())
            if not a:
                return self.js(401, {"ok": False, "message": "This PC isn't activated."})
            if not REPORT_LIMIT.ok(a["id"]):
                return self.js(429, {"ok": False, "message": "Too many reports from this PC. Wait a minute."})
            d = self.body_json(REPORT_MAX + 65536)
            if not isinstance(d, dict):
                return self.js(400, {"ok": False, "message": "bad request (or over 512 KB)"})
            try:
                rid, new = S.add_report(a, d)
            except ValueError as e:
                return self.js(400, {"ok": False, "message": str(e)})
            return self.js(200, {"ok": True, "id": rid, "new": new})
        if path == "/api/v1/deactivate":
            a = S.activation(self.bearer())
            if a:
                S.run("update activations set revoked=? where id=?", now(), a["id"])
            return self.js(200, {"ok": True})
        if path.startswith("/api/v1/programs/"):
            if not upload_ok(self.program_token, self.bearer()):
                return self.js(401, {"ok": False, "message": "bad upload token"})
            q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).items()}
            return program_releases.post(self, program_releases.Store(S.data, self.program_keys), path[len("/api/v1/programs/"):], q)
        if path in ("/api/v1/publish", "/api/v1/release", "/api/v1/publish-check"):
            if not upload_ok(self.upload_token, self.bearer()):
                return self.js(401, {"ok": False, "message": "bad upload token"})
            q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).items()}
            if path == "/api/v1/publish-check":
                return self.js(200, {"ok": True})
            try:
                if path == "/api/v1/publish":
                    n = int(self.headers.get("Content-Length") or -1)
                    if not 0 < n <= MAX_UPLOAD:
                        raise ValueError("bad length")
                    S.put_file(q.get("product", ""), q.get("version", ""), q.get("name", ""), self.rfile, n,
                               self.headers.get("X-Sha256"))
                    return self.js(200, {"ok": True})
                d = self.body_json(65536) or {}
                files = S.publish(d.get("product", ""), d.get("version", ""), d.get("notes", ""), d.get("files", []))
                S.log(None, f"published {d.get('product')} {d.get('version')}")
                return self.js(200, {"ok": True, "files": files})
            except (ValueError, OSError) as e:
                return self.js(400, {"ok": False, "message": str(e)})
        return self.js(404, {"ok": False, "message": "not found"})


def upload_ok(stored, given):
    """The release runner's upload token. The file may hold the token itself or only its hash ("sha256:<hex>"),
    so the token can be made on the runner and never copied anywhere."""
    if not stored or not given:
        return False
    if stored.startswith("sha256:"):
        return hmac.compare_digest(h(given), stored[7:].strip().lower())
    return hmac.compare_digest(given.encode(), stored.encode())


def login_form(error=None, signup=False):
    extra = ('<p class="newkey"><b>New here?</b> An admin opened the sign-up form for you. '
             '<a class="btn primary" href="/signup">Create your account</a></p>') if signup else ""
    return form_page("Staff sign in", extra + """<form method="post" action="/login" class="stack">
<label class="f">Email<input class="in" type="email" name="email" required autocomplete="username"></label>
<label class="f">Password<input class="in" type="password" name="password" required autocomplete="current-password"></label>
<button class="btn primary">Sign in</button></form><p class="muted">No account? Ask an admin for an invite.</p>""", error=error)


def code_form(pending, error=None):
    return form_page("Two-step sign-in", f"""<form method="post" action="/login/code" class="stack">
<input type="hidden" name="pending" value="{esc(pending)}">
<label class="f">Code from your authenticator app (or a recovery code)<input class="in" name="code" required
autocomplete="one-time-code" inputmode="text" maxlength="12" autofocus></label>
<button class="btn primary">Sign in</button></form>""", error=error)


def twostep_page(user, secret, error=None):
    grouped = " ".join(secret[i:i + 4] for i in range(0, len(secret), 4))
    uri = (f"otpauth://totp/{urllib.parse.quote('CD Archive Station staff:' + user['email'])}?secret={secret}"
           f"&issuer={urllib.parse.quote('CD Archive Station staff')}")
    return form_page("Turn on two-step sign-in", f"""<ol class="steps">
<li>Open an authenticator app. Any one works: on a phone (Google Authenticator, Microsoft Authenticator, 2FAS) or on
a PC (KeePassXC, Bitwarden, 1Password).</li>
<li>Add an account by typing this key (time-based):<br><code class="key">{esc(grouped)}</code><br>
<span class="muted">Or open this link on a device whose authenticator handles it: <a href="{esc(uri)}">add to authenticator</a></span></li>
<li>Type the 6-digit code it shows:</li></ol>
<form method="post" action="/portal/2fa/confirm" class="stack"><input type="hidden" name="csrf" value="{esc(user['csrf'])}">
<label class="f">Code<input class="in" name="code" required inputmode="numeric" autocomplete="one-time-code" maxlength="8"></label>
<button class="btn primary">Turn it on</button></form>""", user, error=error)


def recovery_page(user, codes):
    items = "".join(f"<li><code>{esc(c)}</code></li>" for c in codes)
    return form_page("Two-step sign-in is on", f"""<p>From now on, signing in asks for a code from your authenticator
after your password.</p><div class="newkey" role="status"><p><b>Recovery codes.</b> Write these down or print this
page now: they are shown only once. Each one signs you in once if the authenticator is lost.</p>
<ul class="files">{items}</ul></div><p><a class="btn primary" href="/portal">Back to my portal</a></p>""", user)


def signup_form(error=None):
    return form_page("Create your staff account", """<form method="post" action="/signup" class="stack">
<label class="f">Your name<input class="in" name="name" required maxlength="80" autocomplete="name"></label>
<label class="f">Email (you sign in with it)<input class="in" type="email" name="email" required autocomplete="email"></label>
<label class="f">Password (12 characters or more)<input class="in" type="password" name="password" required minlength="12" autocomplete="new-password"></label>
<label class="f">Password again<input class="in" type="password" name="password2" required minlength="12" autocomplete="new-password"></label>
<button class="btn primary">Create my account</button></form>
<p class="muted">This form works once, for you only, and closes when your account is made.</p>""", error=error)


def invite_form(code, email, error=None):
    return form_page("Set up your account", f"""<p>For <b>{esc(email)}</b>.</p><form method="post" action="/invite/{esc(code)}" class="stack">
<label class="f">Your name<input class="in" name="name" required maxlength="80" autocomplete="name"></label>
<label class="f">Password (12 characters or more)<input class="in" type="password" name="password" required minlength="12" autocomplete="new-password"></label>
<label class="f">Password again<input class="in" type="password" name="password2" required minlength="12" autocomplete="new-password"></label>
<button class="btn primary">Create my account</button></form>""", error=error)


def backup(data, to, keep=14, stamp=None):
    """A consistent copy of portal.db made with SQLite's online backup (safe while the portal runs), checked with
    integrity_check and row counts, readable by the portal account only, newest `keep` kept."""
    os.makedirs(to, mode=0o700, exist_ok=True)
    stamp = stamp or time.strftime("%Y%m%d-%H%M")
    dest = os.path.join(to, f"portal-{stamp}.db")
    tmp = dest + ".part"
    src = sqlite3.connect(os.path.join(data, "portal.db"))
    out = None
    failed = False
    try:
        old = os.umask(0o077)
        try:
            out = sqlite3.connect(tmp)
        finally:
            os.umask(old)
        with out:
            src.backup(out)
        tables = [r[0] for r in src.execute("select name from sqlite_master where type='table' and name not like 'sqlite_%'")]
        want = {t: src.execute(f'select count(*) from "{t}"').fetchone()[0] for t in tables}
        ok = out.execute("pragma integrity_check").fetchone()[0]
        got = {t: out.execute(f'select count(*) from "{t}"').fetchone()[0] for t in tables}
    except BaseException:
        failed = True
        raise
    finally:
        if out is not None:
            out.close()
        src.close()
        if failed:
            try:
                os.remove(tmp)
            except FileNotFoundError:
                pass
    if ok != "ok" or got != want:
        os.remove(tmp)
        raise SystemExit(f"backup check failed: integrity {ok}, rows {got} != {want}")
    os.chmod(tmp, 0o600)
    os.replace(tmp, dest)
    h = hashlib.sha256(open(dest, "rb").read()).hexdigest()
    with open(dest + ".sha256", "w", encoding="utf-8") as f:
        f.write(f"{h}  {os.path.basename(dest)}\n")
    os.chmod(dest + ".sha256", 0o600)
    olds = sorted(x for x in os.listdir(to) if x.startswith("portal-") and x.endswith(".db"))
    for x in olds[:-keep] if keep > 0 else []:
        for y in (x, x + ".sha256"):
            try:
                os.remove(os.path.join(to, y))
            except OSError:
                pass
    return {"path": dest, "sha256": h, "rows": got}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--data", required=True)
    s.add_argument("--listen", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8813)
    s.add_argument("--host", default="software.geneticrx.online")
    s.add_argument("--upload-token-file")
    s.add_argument("--program-token-file", help="the upload token for releases of other programs")
    s.add_argument("--program-keys", help="JSON with the public release key of each other program")
    i = sub.add_parser("invite", help="print a one-time invite link (use --admin for the first admin)")
    i.add_argument("--data", required=True)
    i.add_argument("--email", required=True)
    i.add_argument("--admin", action="store_true")
    i.add_argument("--host", default="software.geneticrx.online")
    o = sub.add_parser("open-signup", help="open the sign-up form for one IP address, for one account")
    o.add_argument("--data", required=True)
    o.add_argument("--ip", required=True)
    o.add_argument("--minutes", type=int, default=30)
    c = sub.add_parser("close-signup", help="close the sign-up form for an IP address")
    c.add_argument("--data", required=True)
    c.add_argument("--ip", required=True)
    m = sub.add_parser("mirror", help="copy the helper programs in a list (portal/mirror.json) onto the portal")
    m.add_argument("--data", required=True)
    m.add_argument("--list", required=True)
    r = sub.add_parser("reports", help="print problem reports from the PCs as JSON (for diagnosing)")
    r.add_argument("--data", required=True)
    r.add_argument("--open", action="store_true", help="only reports not marked fixed")
    r.add_argument("--since", type=int, default=0, help="unix time: only reports seen since then")
    r.add_argument("--limit", type=int, default=50)
    z = sub.add_parser("reset-2fa", help="turn off someone's two-step sign-in (lost authenticator and codes)")
    z.add_argument("--data", required=True)
    z.add_argument("--email", required=True)
    b = sub.add_parser("backup", help="checked copy of the portal database (nightly timer); keeps the newest --keep")
    b.add_argument("--data", required=True)
    b.add_argument("--to", required=True)
    b.add_argument("--keep", type=int, default=14)
    a = ap.parse_args(argv)
    if a.cmd == "backup":
        r = backup(a.data, a.to, a.keep)
        print(json.dumps({"path": r["path"], "sha256": r["sha256"], "rows": r["rows"]}))
        return
    S = Store(a.data)
    try:
        if a.cmd == "reports":
            print(json.dumps([{"id": x["id"], "title": x["title"], "kind": x["kind"], "action": x["action"],
                               "pc": x["machine_name"], "person": x["person"], "version": x["version"], "count": x["count"],
                               "first": x["at"], "last": x["last_at"], "fixed": bool(x["resolved"]),
                               "fingerprint": x["fingerprint"], "body": x["body"]}
                              for x in S.reports(a.open, a.since, a.limit)], indent=1))
            return
        if a.cmd == "reset-2fa":
            S.reset_2fa(a.email)
            print(f"two-step sign-in turned off for {a.email}; they sign in with their password and can turn it on again")
            return
        if a.cmd == "open-signup":
            S.open_signup(a.ip, a.minutes)
            print(f"sign-up form open for {a.ip} for {a.minutes} minutes (one account): https://{Portal.host}/login")
            return
        if a.cmd == "close-signup":
            S.close_signup(a.ip)
            print(f"sign-up form closed for {a.ip}")
            return
        if a.cmd == "mirror":
            with open(a.list, encoding="utf-8") as f:
                mirror_sync(S, json.load(f)["helpers"])
            print(f"{len(S.mirror_files())} helper files mirrored")
            return
        if a.cmd == "invite":
            print(f"https://{a.host}/invite/{S.invite(a.email, a.admin)}")
            return
        Portal.S, Portal.host = S, a.host
        if a.upload_token_file:
            with open(a.upload_token_file, encoding="utf-8") as f:
                Portal.upload_token = f.read().strip() or None
        if a.program_token_file:
            with open(a.program_token_file, encoding="utf-8") as f:
                Portal.program_token = f.read().strip() or None
        if a.program_keys:
            Portal.program_keys = program_releases.load_keys(a.program_keys)
        with ThreadingHTTPServer((a.listen, a.port), Portal) as server:
            server.serve_forever()
    finally:
        S.close()


if __name__ == "__main__":
    main(sys.argv[1:])
