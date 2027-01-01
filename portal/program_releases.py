"""Signed releases of our other programs, for their own updaters.

A release is a signed list of files and the files themselves, each stored once under its SHA-256. The address of a
program's list is a secret name (a "channel"), and a file's address is its hash, so nobody finds them by guessing.
The program checks the signature and every hash itself. This server checks the signature too before a release goes live,
so a stolen upload token is not enough to put one here, or to stand in the way of the real ones."""
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time

CHANNEL = r"[a-z0-9]{1,20}-[0-9a-f]{24}"
SHA = r"[0-9a-f]{64}"
KEEP = 3                      # releases of each channel
MAX_FILE = 80_000_000
MAX_LIST = 6_000_000
_lock = threading.Lock()


def load_keys(path):
    """The public release keys: {"first part of the channel name": "modulus in hex"}. RSA, 2048 bits or more."""
    with open(path, encoding="utf-8") as f:
        keys = {k: int(v, 16) for k, v in json.load(f).items()}
    if any(k.bit_length() < 2048 for k in keys.values()):
        raise ValueError("a release key is too short")
    return keys


def signed(key, text, signature):
    """RSA with SHA-256 (PKCS #1 v1.5), e = 65537."""
    size = (key.bit_length() + 7) // 8
    number = int.from_bytes(signature, "big")
    if len(signature) != size or number >= key:
        return False
    tail = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(text).digest()
    return hmac.compare_digest(pow(number, 65537, key).to_bytes(size, "big"), b"\0\1" + b"\xff" * (size - 3 - len(tail)) + b"\0" + tail)


class Store:
    def __init__(self, data, keys=None):
        self.keys = keys or {}
        self.root = os.path.join(data, "programs")
        self.files = os.path.join(self.root, "files")
        self.lists = os.path.join(self.root, "channels")

    def file(self, sha):
        p = os.path.join(self.files, sha)
        return p if re.fullmatch(SHA, sha) and os.path.isfile(p) else None

    def releases(self, channel):
        """Newest first."""
        d = os.path.join(self.lists, channel)
        if not re.fullmatch(CHANNEL, channel) or not os.path.isdir(d):
            return []
        names = sorted((n for n in os.listdir(d) if re.fullmatch(r"\d{10,14}\.json", n)), key=lambda n: int(n[:-5]), reverse=True)
        return [os.path.join(d, n) for n in names]

    def missing(self, shas):
        if not isinstance(shas, list) or not all(isinstance(s, str) and re.fullmatch(SHA, s) for s in shas):
            raise ValueError("bad list")
        return [s for s in shas if not self.file(s)]

    def put(self, sha, src, length):
        if not re.fullmatch(SHA, sha or "") or not 0 <= length <= MAX_FILE:
            raise ValueError("bad file")
        os.makedirs(self.files, exist_ok=True)
        tmp = os.path.join(self.files, f".{sha}.{secrets.token_hex(4)}.part")
        try:
            g, left = hashlib.sha256(), length
            with open(tmp, "wb") as f:
                while left > 0:
                    b = src.read(min(1 << 20, left))
                    if not b:
                        break
                    f.write(b)
                    g.update(b)
                    left -= len(b)
            if left or not hmac.compare_digest(g.hexdigest(), sha):
                raise ValueError("upload incomplete or SHA-256 does not match")
            os.replace(tmp, os.path.join(self.files, sha))
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)

    def publish(self, channel, d):
        """Makes a release live, once all its files are here. An older one never takes the place of a newer one."""
        if not re.fullmatch(CHANNEL, channel or "") or not isinstance(d, dict) or not isinstance(d.get("list"), str) \
                or not re.fullmatch(r"[0-9a-f]{512,1024}", str(d.get("signature"))):
            raise ValueError("bad release")
        key = self.keys.get(channel.split("-")[0])
        if not key or not signed(key, d["list"].encode(), bytes.fromhex(d["signature"])):
            raise ValueError("the signature is not right")
        m = json.loads(d["list"])
        if m.get("channel") != channel or not isinstance(m.get("made"), int) or not isinstance(m.get("files"), dict):
            raise ValueError("bad release")
        gone = self.missing([v[1] for v in m["files"].values()])
        if gone:
            raise ValueError(f"{len(gone)} files were not uploaded")
        with _lock:
            have = self.releases(channel)
            if have and int(os.path.basename(have[0])[:-5]) > m["made"]:
                raise ValueError("a newer release is live already")
            where = os.path.join(self.lists, channel)
            os.makedirs(where, exist_ok=True)
            tmp = os.path.join(where, ".new")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"list": d["list"], "signature": d["signature"]}, f)
            os.replace(tmp, os.path.join(where, f"{m['made']}.json"))
            self.clean()
        return m.get("version")

    def clean(self):
        """Forgets old releases, and the files that no release uses. A file that came in the last day may belong to a
        release that is still on its way."""
        used = set()
        for c in os.listdir(self.lists):
            every = self.releases(c)
            for p in every[KEEP:]:
                os.remove(p)
            for p in every[:KEEP]:
                with open(p, encoding="utf-8") as f:
                    used |= {v[1] for v in json.loads(json.load(f)["list"])["files"].values()}
        for n in os.listdir(self.files):
            p = os.path.join(self.files, n)
            if n not in used and time.time() - os.path.getmtime(p) > 86400:
                os.remove(p)


def get(h, store, path, limit):
    """GET /releases/CHANNEL/latest and /releases/files/SHA256"""
    if not limit.ok(h.ip()):
        return h.js(429, {"message": "Too many downloads at once. Wait a minute."})
    m = re.fullmatch(rf"/releases/({CHANNEL})/latest", path)
    have = store.releases(m.group(1)) if m else []
    if have:
        return h.send_file(have[0], "latest.json", "application/json")
    m = re.fullmatch(rf"/releases/files/({SHA})", path)
    p = store.file(m.group(1)) if m else None
    return h.send_file(p, m.group(1)) if p else h.js(404, {"message": "Not Found"})


def post(h, store, what, q):
    """POST /api/v1/programs/have, file and release. The caller has checked the upload token."""
    try:
        if what == "file":
            store.put(q.get("sha"), h.rfile, int(h.headers.get("Content-Length") or -1))
            return h.js(200, {"ok": True})
        n = int(h.headers.get("Content-Length") or -1)
        if not 0 < n <= MAX_LIST:
            raise ValueError("bad length")
        d = json.loads(h.rfile.read(n))
        if what == "have":
            return h.js(200, {"ok": True, "missing": store.missing(d)})
        if what == "release":
            return h.js(200, {"ok": True, "version": store.publish(q.get("channel"), d)})
    except (ValueError, TypeError, KeyError, IndexError, OSError) as e:
        h.close_connection = True
        return h.js(400, {"ok": False, "message": str(e)})
    return h.js(404, {"ok": False, "message": "not found"})
