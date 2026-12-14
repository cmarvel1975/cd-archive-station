"""Stand-in for GitHub's release API, used only by tools/linux_smoke_test.sh to test the in-app updater:
serves one release (tag from the package name) whose single asset is the given package file."""
import hashlib, http.server, json, os, re, sys

PKG = sys.argv[1]
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8899
NAME = os.path.basename(PKG)
DATA = open(PKG, "rb").read()
VER = re.search(r"cd-archive-station[_-]([\d.]+)", NAME).group(1)
ASSET = {"id": 1, "name": NAME, "size": len(DATA), "digest": "sha256:" + hashlib.sha256(DATA).hexdigest(),
         "browser_download_url": f"http://127.0.0.1:{PORT}/files/{NAME}"}


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.endswith("/releases/latest"):
            b = json.dumps({"tag_name": "v" + VER, "name": "CD Archive Station " + VER, "body": "test release",
                            "assets": [ASSET]}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json")
        elif self.path.endswith("/releases/assets/1"):
            self.send_response(302); self.send_header("Location", ASSET["browser_download_url"]); self.end_headers(); return
        elif self.path == f"/files/{NAME}":
            b = DATA
            self.send_response(200); self.send_header("Content-Type", "application/octet-stream")
        else:
            b = b"{}"
            self.send_response(404)
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)


http.server.HTTPServer(("127.0.0.1", PORT), H).serve_forever()
