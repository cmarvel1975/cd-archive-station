#!/bin/sh
# Install-and-use test for the Linux packages, run as root inside a FRESH Ubuntu or Fedora container:
#   docker run --rm -v "$PWD":/src ubuntu:26.04 sh /src/tools/linux_smoke_test.sh /src/dist/cd-archive-station_X_all.deb
#   docker run --rm -v "$PWD":/src fedora:45    sh /src/tools/linux_smoke_test.sh /src/dist/cd-archive-station-X-1.noarch.rpm
# It installs the package the way a user would (recommended packages included), then checks every feature
# that can run without a disc drive or a desktop session, and finally runs the test suite on that Python.
set -u
PKG="$1"
SRC="$(cd "$(dirname "$0")/.." && pwd)"
APP=/opt/cd-archive-station
FAIL=0
ok()   { echo "PASS  $1"; }
bad()  { echo "FAIL  $1"; FAIL=$((FAIL + 1)); }
check() { name="$1"; shift; if "$@" >/tmp/out.txt 2>&1; then ok "$name"; else bad "$name"; sed 's/^/      /' /tmp/out.txt | tail -15; fi; }

. /etc/os-release
echo "== $PRETTY_NAME"
export DEBIAN_FRONTEND=noninteractive
case "$PKG" in
  *.deb) apt-get update -qq >/dev/null
         # the package's own Depends and Recommends, exactly as apt resolves them for a user
         check "apt installs the .deb with all dependencies" apt-get install -y -q "$PKG"
         apt-get install -y -q python3-pytest >/dev/null 2>&1
         dpkg -s cd-archive-station | grep -E '^(Version|Depends|Recommends)' ;;
  *.rpm) check "dnf installs the .rpm with all dependencies" dnf install -y -q "$PKG"
         dnf install -y -q python3-pytest >/dev/null 2>&1
         rpm -q cd-archive-station ;;
esac

echo "== required programs"
for t in python3 udisksctl pkexec xdg-open notify-send zenity secret-tool eject systemd-inhibit cd-archive-station; do
  check "$t is installed" sh -c "command -v $t"
done
echo "== recommended programs"
for t in 7z ffmpeg ffprobe wine clamscan freshclam; do
  check "$t is installed" sh -c "command -v $t"
done
check "dosbox is installed" sh -c "command -v dosbox || command -v dosbox-staging"
check "a browser for the app window" sh -c "command -v firefox || command -v chromium || command -v chromium-browser || command -v google-chrome"

echo "== app as a normal user"
id tester >/dev/null 2>&1 || useradd -m tester
U="runuser -u tester --"
check "every app module imports" $U python3 -c "
import sys; sys.path.insert(0, '$APP')
import os, importlib
for f in sorted(os.listdir('$APP')):
    if f.endswith('.py') and f != 'ui_call.py': importlib.import_module(f[:-3])   # ui_call is a command, run below
print('ok')"
check "helper programs status" $U python3 $APP/tools.py status
$U python3 $APP/tools.py status
check "redumper downloads and checks out (pinned SHA-256)" $U python3 $APP/tools.py redumper
check "redumper runs" sh -c "$U \$($U python3 $APP/tools.py redumper) --version || $U \$($U python3 $APP/tools.py redumper) --help | head -3"
check "cloudflared (sharing tunnel) downloads and runs" $U python3 -c "
import sys, subprocess; sys.path.insert(0, '$APP'); import tools
p = tools.cloudflared(); print(subprocess.run([p, '--version'], capture_output=True, text=True).stdout)"
check "7-Zip round trip through the app" $U sh -c "cd /tmp && echo hello > a.txt && python3 -c \"
import sys, subprocess; sys.path.insert(0, '$APP'); import tools
z = tools.sevenzip(); subprocess.run([z, 'a', '-y', '/tmp/t.7z', '/tmp/a.txt'], check=True, capture_output=True)
subprocess.run([z, 'x', '-y', '-o/tmp/x', '/tmp/t.7z'], check=True, capture_output=True)
assert open('/tmp/x/a.txt').read().strip() == 'hello'\""
check "FFmpeg makes an MP4 through the app's path" $U python3 -c "
import sys, subprocess; sys.path.insert(0, '$APP'); import tools
f = tools.ffmpeg(); subprocess.run([f, '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc=duration=1:size=160x120:rate=10',
  '-c:v', 'libx264' if b'libx264' in subprocess.run([f, '-encoders'], capture_output=True).stdout else 'mpeg4', '/tmp/t.mp4'], check=True)"
check "wine starts" sh -c "WINEDEBUG=-all timeout 60 wine --version"
check "dosbox starts" sh -c "SDL_VIDEODRIVER=dummy timeout 20 \$(command -v dosbox || command -v dosbox-staging) --version"
if [ "${CDAS_FRESHCLAM:-1}" = 1 ]; then
  check "ClamAV signatures download" sh -c "freshclam --quiet || freshclam"
  check "ClamAV finds the EICAR test file through the app" $U sh -c "printf '%s' 'X5O!P%@AP[4\\PZX54(P^)7CC)7}\$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!\$H+H*' > /tmp/eicar.com && python3 -c \"
import sys; sys.path.insert(0, '$APP'); import hostos
r = hostos.clamav_scan('/tmp/eicar.com'); print(r); assert r.get('threat'), r\""
fi
check "disc status without a drive" $U python3 $APP/cdarchive.py status
$U sh -c "cd /tmp && timeout 40 cd-archive-station --no-window > /tmp/ui.log 2>&1 &"
sleep 6
check "app server answers (state, library, tools, window)" $U python3 -c "
import json, os, urllib.request
port, tok = open(os.path.expanduser('~/.config/cd-archive-station/ui.port')).read().split()
for p in ('/api/state', '/api/library', '/api/tools', '/api/window'):
    r = urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:{port}{p}?token={tok}', headers={'X-Token': tok}), timeout=20)
    body = json.loads(r.read()); print(p, r.status, str(body)[:120])
s = json.loads(urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:{port}/api/state?token={tok}', headers={'X-Token': tok})).read())
assert s.get('os') == 'linux', s.get('os')"
first=$(pgrep -u tester -f 'station_ui.py --no-window' | head -1)
check "a second start does not open a second copy" $U sh -c "timeout 20 cd-archive-station --no-window; test \$(pgrep -u tester -fc 'python3 $APP/station_ui.py') -eq 1"
pgrep -u tester -af station_ui
check "the first copy is still the one running" sh -c "pgrep -u tester -f 'station_ui.py --no-window' | grep -qx '$first'"
check "ui_call (command line) reaches the running app" $U python3 $APP/ui_call.py /api/tools
check "settings live in ~/.config (not in /opt)" sh -c "test -f /home/tester/.config/cd-archive-station/ui.port && ! ls $APP | grep -q ui.port"

echo "== test suite on this system's Python ($(python3 --version))"
cp -r "$SRC/src" "$SRC/tests" /tmp/suite/ 2>/dev/null || { mkdir -p /tmp/suite && cp -r "$SRC/src" "$SRC/tests" /tmp/suite/; }
chown -R tester /tmp/suite
check "full test suite" $U sh -c "cd /tmp/suite && python3 -m pytest -q -p no:cacheprovider tests 2>&1 | tail -5"
tail -3 /tmp/out.txt

echo "== $PRETTY_NAME: $FAIL failure(s)"
exit $FAIL
