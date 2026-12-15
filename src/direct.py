"""Direct station-to-station transfers: disc ZIPs go straight from the friend's PC to yours when a direct path
exists, and through the Cloudflare link only when none does.

Two planes (the design classic P2P apps and today's tools such as Syncthing and magic-wormhole share):
* The Cloudflare quick tunnel stays the meeting point: sign-in, browsing, requests, the piece checksums, and the
  list of addresses where the owner's station can be reached directly ("candidates"). All small.
* The disc bytes take the first direct path that works: the same home network, IPv6, a port the router opened
  for us (NAT-PMP or UPnP), or a Tailscale address. The tunnel carries them only if none of those answers.

Safety
* The direct server speaks TLS with a certificate this station made for itself (pure Python, no extra
  packages). Its SHA-256 fingerprint travels over the tunnel, so the guest checks it is talking to the right PC
  (pinning, like Syncthing's device IDs), and nobody on the way can read or change the bytes.
* It serves only approved disc ZIPs and their checksums, and only with the per-request token handed out over the
  tunnel. No sign-in, no library list, no paths. Upload slots and the queue are the same as over the tunnel.
* Every piece is checked against the owner's SHA-256 list anyway (network.py), whatever path it took.
"""
import hashlib
import http.client
import ipaddress
import os
import random
import re
import socket
import ssl
import struct
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

DEFAULT_PORT = 47631
TRY_TIMEOUT = 4
ALLOW_LOOPBACK = False       # tests only: treat 127.0.0.1 as a home-network address


# ---------------------------------------------------------------- a TLS certificate without extra packages
def _is_probable_prime(n, rounds=40):
    if n < 2:
        return False
    for p in (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37):
        if n % p == 0:
            return n == p
    d, r = n - 1, 0
    while d % 2 == 0:
        d //= 2
        r += 1
    rnd = random.SystemRandom()
    for _ in range(rounds):
        a = rnd.randrange(2, n - 2)
        x = pow(a, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(r - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


_SMALL = [p for p in range(3, 2000, 2) if all(p % q for q in range(3, int(p ** 0.5) + 1, 2))]


def _prime(bits):
    rnd = random.SystemRandom()
    while True:
        n = rnd.getrandbits(bits) | (3 << (bits - 2)) | 1      # top two bits set: p*q has the full length
        if any(n % p == 0 for p in _SMALL):
            continue
        if _is_probable_prime(n):
            return n


def _der_len(n):
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def _tlv(tag, body):
    return bytes([tag]) + _der_len(len(body)) + body


def _int(n):
    b = n.to_bytes(max(1, (n.bit_length() + 8) // 8), "big")       # a leading 0 keeps it positive
    return _tlv(0x02, b)


def _seq(*parts):
    return _tlv(0x30, b"".join(parts))


def _oid(dotted):
    nums = [int(x) for x in dotted.split(".")]
    out = bytes([40 * nums[0] + nums[1]])
    for n in nums[2:]:
        enc = [n & 0x7F]
        n >>= 7
        while n:
            enc.append(0x80 | (n & 0x7F))
            n >>= 7
        out += bytes(reversed(enc))
    return _tlv(0x06, out)


def _pem(kind, der):
    import base64
    b = base64.b64encode(der).decode()
    return f"-----BEGIN {kind}-----\n" + "\n".join(b[i:i + 64] for i in range(0, len(b), 64)) + f"\n-----END {kind}-----\n"


def make_certificate(name="CD Archive Station", years=20, bits=2048):
    """(cert_pem, key_pem): a self-signed RSA certificate. Only its fingerprint matters (it is pinned), so the
    name and dates are plain. Takes a second or two, once per station."""
    e = 65537
    while True:
        p, q = _prime(bits // 2), _prime(bits // 2)
        if p == q:
            continue
        lam = (p - 1) * (q - 1) // _gcd(p - 1, q - 1)
        if _gcd(e, lam) == 1 and (p * q).bit_length() == bits:
            break
    n, d = p * q, pow(e, -1, lam)
    key = _seq(_int(0), _int(n), _int(e), _int(d), _int(p), _int(q), _int(d % (p - 1)), _int(d % (q - 1)), _int(pow(q, -1, p)))
    sha256_rsa = _seq(_oid("1.2.840.113549.1.1.11"), b"\x05\x00")
    who = _seq(_tlv(0x31, _seq(_oid("2.5.4.3"), _tlv(0x0C, name.encode()))))
    now = time.gmtime(time.time() - 86400)
    t0 = time.strftime("%y%m%d%H%M%SZ", now).encode()
    t1 = time.strftime("%Y%m%d%H%M%SZ", time.gmtime(time.time() + years * 365 * 86400)).encode()
    spki = _seq(_seq(_oid("1.2.840.113549.1.1.1"), b"\x05\x00"), _tlv(0x03, b"\x00" + _seq(_int(n), _int(e))))
    tbs = _seq(_tlv(0xA0, _int(2)), _int(random.SystemRandom().getrandbits(63) | 1), sha256_rsa, who,
               _seq(_tlv(0x17, t0), _tlv(0x18, t1)), who, spki)
    k = (n.bit_length() + 7) // 8
    t = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(tbs).digest()
    em = b"\x00\x01" + b"\xff" * (k - len(t) - 3) + b"\x00" + t
    sig = pow(int.from_bytes(em, "big"), d, n).to_bytes(k, "big")
    cert = _seq(tbs, sha256_rsa, _tlv(0x03, b"\x00" + sig))
    return _pem("CERTIFICATE", cert), _pem("RSA PRIVATE KEY", key)


def _gcd(a, b):
    while b:
        a, b = b, a % b
    return a


def fingerprint(cert_pem):
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert_pem)).hexdigest()


def load_or_make_certificate(folder):
    """The station's own certificate, made on first use and kept (private key readable by this user only)."""
    cp, kp = os.path.join(folder, "direct_cert.pem"), os.path.join(folder, "direct_key.pem")
    if not (os.path.isfile(cp) and os.path.isfile(kp)):
        cert, key = make_certificate()
        fd = os.open(kp + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(key)
        with open(cp + ".tmp", "w") as f:
            f.write(cert)
        os.replace(kp + ".tmp", kp)
        os.replace(cp + ".tmp", cp)
    return cp, kp, fingerprint(open(cp).read())


# ---------------------------------------------------------------- where this PC can be reached
def kind_of(addr):
    ip = ipaddress.ip_address(addr.split("%")[0])
    if ALLOW_LOOPBACK and ip.is_loopback:
        return "lan"
    if ip.version == 4 and ip in ipaddress.ip_network("100.64.0.0/10"):
        return "tailscale"
    if ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast:
        return ""
    if ip.is_private:
        return "lan"
    return "ipv6" if ip.version == 6 else "internet"


def _route_addr(family, probe):
    try:
        s = socket.socket(family, socket.SOCK_DGRAM)
        try:
            s.connect((probe, 53))                 # no packet is sent: this only asks which address would be used
            return s.getsockname()[0]
        finally:
            s.close()
    except OSError:
        return None


def local_addresses():
    """[(address, kind)] of this PC, best first: home network, IPv6, Tailscale."""
    found = []
    for fam, probe in ((socket.AF_INET, "192.0.2.1"), (socket.AF_INET6, "2001:db8::1")):
        a = _route_addr(fam, probe)
        if a:
            found.append(a)
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None):
            found.append(info[4][0])
    except OSError:
        pass
    out, seen = [], set()
    for a in found:
        a = a.split("%")[0]
        try:
            k = kind_of(a)
        except ValueError:
            continue
        if k and a not in seen:
            seen.add(a)
            out.append((a, k))
    order = {"lan": 0, "ipv6": 1, "internet": 2, "tailscale": 3}
    return sorted(out, key=lambda x: order[x[1]])


def default_gateway():
    """The router's IPv4 address (Linux: the routing table; elsewhere: best guess from this PC's address)."""
    try:
        for line in open("/proc/net/route"):
            f = line.split()
            if len(f) > 2 and f[1] == "00000000" and f[2] != "00000000":
                return socket.inet_ntoa(struct.pack("<I", int(f[2], 16)))
    except OSError:
        pass
    if os.name == "nt":
        try:
            import subprocess
            out = subprocess.run(["route", "print", "-4", "0.0.0.0"], capture_output=True, text=True, timeout=10,
                                 creationflags=0x08000000).stdout
            m = re.search(r"^\s*0\.0\.0\.0\s+0\.0\.0\.0\s+(\d+\.\d+\.\d+\.\d+)", out, re.M)
            if m:
                return m.group(1)
        except (OSError, ValueError):
            pass
    a = _route_addr(socket.AF_INET, "192.0.2.1")
    return a.rsplit(".", 1)[0] + ".1" if a else None


# ---------------------------------------------------------------- asking the router to open a port
def natpmp_map(port, gateway, lifetime=7200, timeout=1.5):
    """NAT-PMP (RFC 6886; PCP routers answer it too): (external IP, external port) or None."""
    if not gateway:
        return None
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    try:
        s.sendto(b"\x00\x00", (gateway, 5351))
        d, _ = s.recvfrom(64)
        if len(d) < 12 or d[1] != 128 or struct.unpack(">H", d[2:4])[0] != 0:
            return None
        ext = socket.inet_ntoa(d[8:12])
        s.sendto(struct.pack(">BBHHHI", 0, 2, 0, port, port, lifetime), (gateway, 5351))
        d, _ = s.recvfrom(64)
        if len(d) < 16 or d[1] != 130 or struct.unpack(">H", d[2:4])[0] != 0:
            return None
        return ext, struct.unpack(">H", d[10:12])[0]
    except OSError:
        return None
    finally:
        s.close()


def _soap(url, service, action, args, timeout=4):
    body = "".join(f"<{k}>{v}</{k}>" for k, v in args)
    env = ('<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
           's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
           f'<u:{action} xmlns:u="{service}">{body}</u:{action}></s:Body></s:Envelope>')
    req = urllib.request.Request(url, env.encode(), {"Content-Type": 'text/xml; charset="utf-8"',
                                                     "SOAPAction": f'"{service}#{action}"'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(65536).decode("utf-8", "replace")


def upnp_map(port, local_ip, lifetime=7200, timeout=2.0):
    """UPnP IGD: find the router on the home network and ask it to forward TCP `port` here.
    (external IP, external port, delete-callable) or None."""
    msg = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\nMX: 2\r\n"
           "ST: urn:schemas-upnp-org:device:InternetGatewayDevice:1\r\n\r\n").encode()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    locs = []
    try:
        s.sendto(msg, ("239.255.255.250", 1900))
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                d, (src, _) = s.recvfrom(2048)
            except socket.timeout:
                break
            m = re.search(rb"(?im)^location:\s*(http://[^\s]+)", d)
            if m:
                loc = m.group(1).decode("ascii", "replace")
                if re.match(rf"http://{re.escape(src)}[:/]", loc) and loc not in locs:   # only the device that answered
                    locs.append(loc)
    except OSError:
        return None
    finally:
        s.close()
    for loc in locs:
        try:
            with urllib.request.urlopen(loc, timeout=4) as r:
                xml = r.read(256 << 10)
            root = ET.fromstring(xml)
            ns = {"d": "urn:schemas-upnp-org:device-1-0"}
            for svc in root.iter("{urn:schemas-upnp-org:device-1-0}service"):
                st = svc.findtext("d:serviceType", "", ns)
                if not re.search(r":WAN(IP|PPP)Connection:\d", st):
                    continue
                ctrl = svc.findtext("d:controlURL", "", ns)
                url = urllib.parse.urljoin(loc, ctrl)
                if urllib.parse.urlsplit(url).hostname != urllib.parse.urlsplit(loc).hostname:
                    continue
                ext = re.search(r"<NewExternalIPAddress>([^<]+)<", _soap(url, st, "GetExternalIPAddress", []))
                _soap(url, st, "AddPortMapping", [("NewRemoteHost", ""), ("NewExternalPort", port), ("NewProtocol", "TCP"),
                                                   ("NewInternalPort", port), ("NewInternalClient", local_ip),
                                                   ("NewEnabled", 1), ("NewPortMappingDescription", "CD Archive Station"),
                                                   ("NewLeaseDuration", lifetime)])

                def delete(url=url, st=st):
                    try:
                        _soap(url, st, "DeletePortMapping", [("NewRemoteHost", ""), ("NewExternalPort", port),
                                                             ("NewProtocol", "TCP")])
                    except OSError:
                        pass
                return (ext.group(1) if ext else None), port, delete
        except (OSError, ET.ParseError, ValueError):
            continue
    return None


# ---------------------------------------------------------------- the owner's direct server
class DirectServer:
    """Serves approved disc ZIPs over TLS on a fixed port, on every address of this PC (IPv4 and IPv6)."""

    def __init__(self, share, state_dir, port=DEFAULT_PORT, port_mapping=True, log=None):
        self.S, self.state_dir, self.port, self.port_mapping = share, state_dir, int(port), port_mapping
        self.log = log or (lambda m: None)
        self.srv = None
        self.fp = ""
        self.mapped = None           # (external ip, port, how)
        self._unmap = None
        self._stop = threading.Event()
        self.error = ""
        self._addrs, self._addr_t = [], 0.0

    def start(self):
        from http.server import ThreadingHTTPServer
        import share as share_mod
        cp, kp, self.fp = load_or_make_certificate(self.state_dir)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(cp, kp)
        S = self.S

        class Handler(share_mod.DirectHandler):
            pass
        Handler.S = S

        class Dual(ThreadingHTTPServer):
            address_family = socket.AF_INET6
            daemon_threads = True

            def server_bind(self):
                try:
                    self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
                except (OSError, AttributeError):
                    pass
                super().server_bind()

            def get_request(self):
                sock, addr = self.socket.accept()
                sock.settimeout(30)
                return ctx.wrap_socket(sock, server_side=True, do_handshake_on_connect=False), addr
        try:
            self.srv = Dual(("::", self.port), Handler)
        except OSError:
            Plain = type("Plain", (ThreadingHTTPServer,), {"daemon_threads": True,
                                                         "get_request": Dual.get_request})
            self.srv = Plain(("0.0.0.0", self.port), Handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        if self.port_mapping:
            threading.Thread(target=self._keep_mapped, daemon=True).start()
        return self

    def _keep_mapped(self):
        while not self._stop.is_set():
            lan = next((a for a, k in local_addresses() if k == "lan" and ":" not in a), None)
            got = None
            if lan:
                m = natpmp_map(self.port, default_gateway())
                if m:
                    got = (m[0], m[1], "NAT-PMP")
                else:
                    u = upnp_map(self.port, lan)
                    if u:
                        got, self._unmap = (u[0], u[1], "UPnP"), u[2]
            if got != self.mapped:
                self.log("you", f"router opened port {got[1]} for direct transfers ({got[2]})" if got
                         else "the router didn't open a port (UPnP / NAT-PMP off?): friends outside your home network "
                              "use IPv6 or the Cloudflare link")
            self.mapped = got
            self._stop.wait(3000)                 # leases last 2 hours: renew well before

    def stop(self):
        self._stop.set()
        if self._unmap:
            self._unmap()
        if self.srv:
            self.srv.shutdown()
            self.srv.server_close()
            self.srv = None

    def addresses(self):
        """This PC's addresses (looked up at most once a minute: the page asks every 2 seconds)."""
        if time.time() - self._addr_t > 60:
            self._addrs, self._addr_t = local_addresses(), time.time()
        return self._addrs

    def candidates(self):
        """Where a friend can try to reach this station, best first."""
        out = [{"addr": a, "kind": k} for a, k in self.addresses()]
        if self.mapped and self.mapped[0] and not any(c["addr"] == self.mapped[0] for c in out):
            out.append({"addr": self.mapped[0], "kind": "internet", "port": self.mapped[1]})
        return out[:12]


# ---------------------------------------------------------------- the guest side
class Pinned(http.client.HTTPSConnection):
    """HTTPS to an address (no name), accepted only if the certificate is exactly the one the owner announced."""

    def __init__(self, host, port, fp, timeout=TRY_TIMEOUT):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE           # checked below by fingerprint, which is stricter than a CA
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        super().__init__(host, port, timeout=timeout, context=ctx)
        self.fp = fp

    def connect(self):
        super().connect()
        der = self.sock.getpeercert(binary_form=True)
        if not der or hashlib.sha256(der).hexdigest() != self.fp:
            self.sock.close()
            raise ssl.SSLError("not the friend's station (certificate fingerprint differs)")


def open_range(route, rid, a, b, etag="", timeout=30):
    """GET a byte range of an approved disc ZIP straight from the owner's PC. Returns (response, connection)."""
    c = Pinned(route["addr"], route["port"], route["fp"], timeout=timeout)
    h = {"Range": f"bytes={a}-{b}", "X-CDAS-Direct": route["token"], "User-Agent": "CDArchiveStation-direct"}
    if etag:
        h["If-Range"] = etag
    try:
        c.request("GET", f"/dl/{rid}", headers=h)
        return c.getresponse(), c
    except Exception:
        c.close()
        raise


def pick_route(info, rid, etag=""):
    """Try every candidate at once; the first that proves it is the owner's station (pinned certificate, a real
    piece of the ZIP back) wins. None if no direct path works."""
    fp, port, token = info.get("fp"), info.get("port"), info.get("token")
    if not (isinstance(fp, str) and re.fullmatch(r"[0-9a-f]{64}", fp) and isinstance(port, int) and isinstance(token, str)):
        return None
    cands = []
    for c in info.get("candidates") or []:
        try:
            k = kind_of(str(c.get("addr", "")))
        except ValueError:
            continue
        p = c.get("port", port)
        if k and isinstance(p, int) and 1024 <= p < 65536:
            cands.append({"addr": str(c["addr"]), "port": p, "kind": k, "fp": fp, "token": token})
    won, lock, done = [], threading.Lock(), threading.Event()

    def attempt(rt):
        try:
            r, c = open_range(rt, rid, 0, 0, etag, timeout=TRY_TIMEOUT)
            try:
                ok = r.status == 206 and len(r.read(2)) == 1
            finally:
                c.close()
            if ok:
                with lock:
                    won.append(rt)
                done.set()
        except (OSError, ssl.SSLError, http.client.HTTPException):
            pass
    ts = [threading.Thread(target=attempt, args=(rt,), daemon=True) for rt in cands[:12]]
    for t in ts:
        t.start()
    t0 = time.time()
    while time.time() - t0 < TRY_TIMEOUT + 1 and any(t.is_alive() for t in ts) and not done.is_set():
        time.sleep(0.05)
    if not won:
        return None
    order = {"lan": 0, "ipv6": 1, "internet": 2, "tailscale": 3}
    return sorted(won, key=lambda r: order.get(r["kind"], 9))[0]


ROUTE_LABEL = {"lan": "direct, home network", "ipv6": "direct, IPv6", "internet": "direct, router port",
               "tailscale": "direct, Tailscale"}
