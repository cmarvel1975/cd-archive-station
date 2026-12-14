import json, os, sys, urllib.error, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hostos  # noqa: E402
port, tok = open(os.path.join(hostos.STATE, "ui.port")).read().split()
path = sys.argv[1]
body = sys.argv[2].encode() if len(sys.argv) > 2 else None
req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=body,
                             headers={"X-Token": tok, "Content-Type": "application/json"})
try:
    r = json.loads(urllib.request.urlopen(req, timeout=15).read())
except urllib.error.HTTPError as e:
    r = {"http": e.code, "body": e.read().decode()}
if path == "/api/state":
    j = r["job"]
    print(json.dumps({"job": {k: j.get(k) for k in ("action", "running", "exit")}, "log": j["log"][-6:],
                      "progress": r["progress"], "map": r["map"] and {k: r["map"][k] for k in ("label", "done", "count", "bad_total", "mbps")},
                      "result": j.get("result") and {k: j["result"].get(k) for k in ("verification_status", "redump", "read_errors", "redump_tracks", "notes")}}, indent=1))
else:
    print(r)
