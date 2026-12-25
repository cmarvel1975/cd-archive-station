"""Activation: this copy of CD Archive Station works only on a PC that traded a staff member's activation key for
a token at the GeneticRX Software staff portal (software.geneticrx.online). The key itself is never stored here;
the token is a secret for this PC only (DPAPI on Windows, the keyring on Linux).

Once a day the app asks the portal whether the token still counts. A key or a person that an admin turned off
stops the PC at that check. A PC that can't reach the portal keeps working for GRACE_DAYS after its last good
check, then locks until it reaches the portal again. Updates come only from the portal, with the same token.
"""
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

PORTAL = "https://software.geneticrx.online"
TOKEN_NAME = "activation_token"
GRACE_DAYS = 7
CHECK_HOURS = 24
KEY_RE = re.compile(r"[A-Za-z0-9\- ]{20,60}")


class Offline(Exception):
    """The portal could not be reached (no network, DNS, timeout, or the portal is down)."""


def portal(c=None):
    """The portal's address: the CDAS_PORTAL test override, or an https address in Settings, or ours."""
    env = os.environ.get("CDAS_PORTAL")
    if env:
        return env.rstrip("/")
    url = str((c or {}).get("portal_url") or "").rstrip("/")
    return url if url.startswith("https://") else PORTAL


def _raw_machine_id():
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                                winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0)) as k:
                return str(winreg.QueryValueEx(k, "MachineGuid")[0])
        except OSError:
            pass
    for p in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        try:
            with open(p, encoding="ascii") as f:
                v = f.read().strip()
                if v:
                    return v
        except OSError:
            pass
    import uuid
    return f"node-{uuid.getnode():012x}"


def machine_id(raw=_raw_machine_id):
    """A stable id for this PC that does not give away the PC's own id."""
    return hashlib.sha256(("cd-archive-station:" + raw()).encode()).hexdigest()


def machine_name():
    return (socket.gethostname() or "PC")[:80]


def call(base, path, body, token=None, timeout=20):
    """POST JSON to the portal. Returns (HTTP status, answer). Raises Offline when the portal can't be reached."""
    headers = {"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "CDArchiveStation"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(base + path, data=json.dumps(body).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        if e.code >= 500 or e.code == 429:
            raise Offline(f"the portal answered HTTP {e.code}") from None
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {}
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise Offline(str(getattr(e, "reason", e))) from None


class Gate:
    """Activation state of this PC. load/save/get_secret/set_secret are station_ui's config and secret calls."""

    def __init__(self, load, save, get_secret, set_secret, now=time.time, call=call, machine=None, machine_name=None):
        self.load, self.save, self.get_secret, self.set_secret = load, save, get_secret, set_secret
        self.now, self.call = now, call
        self._machine, self._name = machine, machine_name

    def machine(self):
        if not self._machine:
            self._machine = machine_id()
        return self._machine

    def token(self):
        return self.get_secret(TOKEN_NAME) or ""

    def _info(self, c=None):
        return dict((c if c is not None else self.load()).get("activation") or {})

    def _put(self, **kv):
        c = self.load()
        info = self._info(c)
        info.update(kv)
        c["activation"] = info
        self.save(c)
        return c

    def status(self):
        c = self.load()
        info = self._info(c)
        tok = self.token()
        last = float(info.get("last_ok") or 0)
        left = last + GRACE_DAYS * 86400 - self.now()
        active = bool(tok) and left > 0
        msg = info.get("message") or ""
        if not tok and not msg:
            msg = "Paste your activation key to start. Get it from the staff portal at " + portal(c) + "."
        elif tok and not active:
            msg = (f"This PC hasn't reached the staff portal for {GRACE_DAYS} days. Connect to the internet and "
                   "press Check again.")
        return {"active": active, "name": info.get("name") or "", "key": info.get("key") or "",
                "last_ok": last or None, "offline": bool(info.get("offline")) and active,
                "days_left": max(0, int(left // 86400)) if tok else 0, "message": "" if active else msg,
                "portal": portal(c)}

    def activate(self, key, version):
        key = (key or "").strip()
        if not KEY_RE.fullmatch(key):
            raise ValueError("Paste the whole activation key (it starts with CDAS-).")
        try:
            code, a = self.call(portal(self.load()), "/api/v1/activate",
                                {"key": key, "machine": self.machine(), "machine_name": self._name or machine_name(),
                                 "version": version})
        except Offline as e:
            raise ValueError(f"Could not reach the staff portal ({e}). Check the internet connection and try again.")
        if code != 200 or not a.get("ok") or not a.get("token"):
            raise ValueError(a.get("message") or f"The staff portal refused the key (HTTP {code}).")
        c = self.load()
        self.set_secret(c, TOKEN_NAME, a["token"])
        info = {"name": a.get("name") or "", "key": a.get("key") or "", "last_ok": self.now(), "last_try": self.now(),
                "offline": False, "message": ""}
        c["activation"] = info
        self.save(c)
        return self.status()

    def check(self, version):
        tok = self.token()
        if not tok:
            return self.status()
        try:
            code, a = self.call(portal(self.load()), "/api/v1/check", {"version": version}, tok)
        except Offline:
            self._put(last_try=self.now(), offline=True)
            return self.status()
        if code == 200 and a.get("ok"):
            self._put(last_ok=self.now(), last_try=self.now(), offline=False, message="",
                      name=a.get("name") or self._info().get("name", ""), key=a.get("key") or self._info().get("key", ""))
        elif code in (401, 403):
            c = self.load()
            self.set_secret(c, TOKEN_NAME, "")
            info = self._info(c)
            info.update(last_try=self.now(), offline=False, last_ok=0,
                        message=a.get("message") or "This PC's activation was turned off. Paste a new key.")
            c["activation"] = info
            self.save(c)
        else:
            self._put(last_try=self.now(), offline=True)
        return self.status()

    def due(self):
        return self.now() - float(self._info().get("last_try") or 0) >= CHECK_HOURS * 3600

    def deactivate(self):
        tok = self.token()
        if tok:
            try:
                self.call(portal(self.load()), "/api/v1/deactivate", {}, tok)
            except Offline:
                pass
        c = self.load()
        self.set_secret(c, TOKEN_NAME, "")
        c["activation"] = {"message": "This PC was signed out of activation. Paste a key to use it again."}
        self.save(c)
        return self.status()
