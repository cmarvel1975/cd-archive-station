"""Publish a built release to the GeneticRX Software staff portal, the only place activated copies update from.

    python3 tools/publish_portal.py --url https://software.geneticrx.online --token-file ~/.config/software-portal-upload-token \\
        --version 0.26.0 --notes dist/notes.md dist/CDArchiveStation-0.26.0.msi dist/*.deb dist/*.rpm

Each file is streamed with its SHA-256 (the portal refuses a file that arrives different), then the version is
made live in one call. The upload token is read from a file and never printed.
"""
import argparse
import hashlib
import http.client
import json
import os
import sys
import urllib.parse


def _conn(url):
    u = urllib.parse.urlparse(url)
    cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
    return cls(u.hostname, u.port, timeout=600), u.path.rstrip("/")


def _post(url, path, token, body, headers):
    c, base = _conn(url)
    try:
        c.request("POST", base + path, body=body, headers={"Authorization": "Bearer " + token,
                                                           "User-Agent": "CDArchiveStation-release", **headers})
        r = c.getresponse()
        data = r.read()
    finally:
        c.close()
    try:
        answer = json.loads(data or b"{}")
    except ValueError:
        answer = {"message": data[:200].decode("utf-8", "replace")}
    if r.status != 200:
        raise RuntimeError(f"{path.split('?')[0]}: HTTP {r.status} {answer.get('message', '')}")
    return answer


def publish(url, token, version, files, notes="", product="cd-archive-station", log=print):
    _post(url, "/api/v1/publish-check", token, b"{}", {"Content-Type": "application/json"})   # a wrong token fails here, not mid-upload
    for p in files:
        name = os.path.basename(p)
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""):
                h.update(b)
        size = os.path.getsize(p)
        q = urllib.parse.urlencode({"product": product, "version": version, "name": name})
        with open(p, "rb") as f:
            _post(url, "/api/v1/publish?" + q, token, f, {"X-Sha256": h.hexdigest(), "Content-Length": str(size),
                                                          "Content-Type": "application/octet-stream"})
        log(f"uploaded {name} ({size} bytes, sha256 {h.hexdigest()})")
    a = _post(url, "/api/v1/release", token,
              json.dumps({"product": product, "version": version, "notes": notes,
                          "files": [os.path.basename(p) for p in files]}).encode(),
              {"Content-Type": "application/json"})
    log(f"{product} {version} is live on the portal with {len(a.get('files', []))} files")
    return a


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--url", required=True)
    ap.add_argument("--token-file", required=True)
    ap.add_argument("--version", required=True)
    ap.add_argument("--notes")
    ap.add_argument("--product", default="cd-archive-station",
                    help="cd-archive-station, dead-zombie-mining-co or lgo (setup files for the Downloads page)")
    ap.add_argument("files", nargs="+")
    a = ap.parse_args(argv)
    with open(os.path.expanduser(a.token_file), encoding="utf-8") as f:
        token = f.read().strip()
    notes = open(a.notes, encoding="utf-8").read() if a.notes else ""
    try:
        publish(a.url.rstrip("/"), token, a.version, a.files, notes, product=a.product)
    except (RuntimeError, OSError) as e:
        print(f"publishing to the portal failed: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
