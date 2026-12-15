"""Where is my friend's station now? A sealed notice on a public board.

A friend's share link is a Cloudflare quick tunnel, so it changes every time they start sharing. Each
station keeps one random key and hands it, after sign-in, only to friends holding a valid invite. While
sharing, the station posts its current link to a topic on an ntfy server (https://ntfy.sh by default, free,
or the owner's own): the topic name comes from the key, the notice is encrypted and signed with it. A friend
whose old link stops answering reads the topic, checks the seal, and moves to the new link by itself.

Board operators and passers-by see only random-looking text on a random-looking topic. A forged or replayed
notice fails the seal or is older than the link already known. Python's standard library has no AES, so the
seal is SHA-256 in counter mode for the keystream plus HMAC-SHA-256 over nonce and ciphertext
(encrypt-then-MAC, separate keys derived from the station key).
"""
import base64
import hashlib
import hmac
import json
import os
import re
import urllib.parse
import urllib.request

DEFAULT_SERVER = "https://ntfy.sh"
REPOST_SECONDS = 6 * 3600          # ntfy.sh keeps a message for 12 hours: post again well before that
LOOK_BACK = "12h"
MAX_NOTICE = 4000                  # ntfy.sh's message limit is 4 KB
TOPIC_RE = re.compile(r"^cdas-[0-9a-f]{32}$")


def new_key():
    return base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("=")


def _raw(key):
    k = base64.urlsafe_b64decode(key + "=" * (-len(key) % 4))
    if len(k) != 32:
        raise ValueError("a beacon key is 32 bytes")
    return k


def valid_key(key):
    try:
        _raw(str(key))
        return True
    except (ValueError, TypeError):
        return False


def topic(key):
    return "cdas-" + hmac.new(_raw(key), b"topic", hashlib.sha256).hexdigest()[:32]


def _keys(key):
    k = _raw(key)
    return hmac.new(k, b"enc", hashlib.sha256).digest(), hmac.new(k, b"mac", hashlib.sha256).digest()


def _stream(ek, nonce, n):
    out = bytearray()
    i = 0
    while len(out) < n:
        out += hashlib.sha256(ek + nonce + i.to_bytes(8, "big")).digest()
        i += 1
    return bytes(out[:n])


def seal(key, obj):
    ek, mk = _keys(key)
    data = json.dumps(obj, separators=(",", ":")).encode()
    nonce = os.urandom(16)
    ct = bytes(a ^ b for a, b in zip(data, _stream(ek, nonce, len(data))))
    tag = hmac.new(mk, nonce + ct, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(nonce + ct + tag).decode().rstrip("=")


def unseal(key, text):
    """The notice's content, or None if it isn't a notice sealed with this key."""
    try:
        ek, mk = _keys(key)
        b = base64.urlsafe_b64decode(str(text) + "=" * (-len(str(text)) % 4))
    except (ValueError, TypeError):
        return None
    if len(b) < 16 + 32 + 2:
        return None
    nonce, ct, tag = b[:16], b[16:-32], b[-32:]
    if not hmac.compare_digest(tag, hmac.new(mk, nonce + ct, hashlib.sha256).digest()):
        return None
    try:
        obj = json.loads(bytes(a ^ b for a, b in zip(ct, _stream(ek, nonce, len(ct)))))
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def clean_server(u):
    """https://host[:port] (or http on this PC, for tests), no path; None if it isn't one."""
    p = urllib.parse.urlsplit(str(u or "").strip())
    local = p.hostname in ("127.0.0.1", "localhost")
    if not p.hostname or (p.scheme != "https" and not (p.scheme == "http" and local)) or p.username or p.password:
        return None
    if p.path not in ("", "/") or p.query or p.fragment:
        return None
    return f"{p.scheme}://{p.netloc}"


def post(server, key, obj, timeout=15):
    server = clean_server(server)
    body = seal(key, obj).encode()
    if not server or len(body) > MAX_NOTICE:
        return False
    r = urllib.request.Request(f"{server}/{topic(key)}", data=body, method="POST",
                               headers={"User-Agent": "CDArchiveStation", "Content-Type": "text/plain"})
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        return 200 <= resp.status < 300


def latest(server, key, timeout=15):
    """The newest notice on the board that opens with this key (by its own 't'), or None."""
    server = clean_server(server)
    if not server:
        return None
    r = urllib.request.Request(f"{server}/{topic(key)}/json?poll=1&since={LOOK_BACK}",
                               headers={"User-Agent": "CDArchiveStation"})
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        raw = resp.read(512 * 1024)
    best = None
    for line in raw.decode("utf-8", "replace").splitlines():
        try:
            m = json.loads(line)
        except ValueError:
            continue
        if not isinstance(m, dict) or m.get("event") != "message":
            continue
        obj = unseal(key, m.get("message", ""))
        if obj and isinstance(obj.get("t"), (int, float)) and (best is None or obj["t"] > best["t"]):
            best = obj
    return best
