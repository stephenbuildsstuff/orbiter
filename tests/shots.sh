#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Drive Orbiter on a virtual 1280x720 screen with the uConsole keypad's real key codes
# (A = XF86Open, B = Cancel, Y = SunProps), using the stand-in daemon. Screenshots go to shots/.
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd)
PY=${PYTHON:-$ROOT/venv/bin/python}
OUT=$ROOT/shots
rm -rf "$OUT"; mkdir -p "$OUT"
export HOME; HOME=$(mktemp -d)
export DISPLAY=:96
Xvfb :96 -screen 0 1280x720x${DEPTH:-24} -nolisten tcp >/dev/null 2>&1 & XV=$!
sleep 1.5
export ORBITER_SHOT_DIR=$OUT ORBITER_SXMD=$ROOT/tests/mock_sxmd.py ORBITER_SXMD_PY=$PY
export ORBITER_MPV_AO=null ORBITER_MOCK_USER=listener@example.com ORBITER_MOCK_PASS=correct-horse-battery
export ORBITER_TEST_RECORD=$OUT/record.json ORBITER_PERF=1
"$PY" "$ROOT/app/orbiter.py" --windowed > "$OUT/app.out" 2>&1 & APP=$!
sleep 3
xdotool mousemove 640 360
shot() { kill -USR1 $APP; sleep 0.7; echo "shot: $1"; }
k() { xdotool key "$@"; sleep 0.35; }
typ() { xdotool type --delay 35 "$1"; sleep 0.3; }

shot "01 sign-in, empty"
typ "listener@example.com"; k Down; typ "wrong-password"
shot "02 sign-in, filled"
k XF86Open; sleep 1.0
shot "03 connecting"
sleep 2.5
shot "04 rejected"
typ "correct-horse-battery"; k XF86Open; sleep 1.6
shot "05 connecting, signing in"
sleep 3.5
shot "06 main, first channel"
typ "45"; sleep 2.4; sleep 4
shot "07 tuned 45, playing"
echo "now.json while playing: $(cat "$HOME/.local/state/orbiter/now.json")"
k Down; k Down; sleep 1.6
shot "08 browsing while 45 plays"
k Right; k Right; k Right
shot "09 volume up"
k SunProps; sleep 0.4
shot "10 band menu"
k Down; k Down; k Down; k Down; k XF86Open; sleep 1.2
shot "11 a category"
k s; sleep 0.3
shot "12 starred"
k Cancel; sleep 0.8
shot "13 stopped"
k SunProps; k Up; k Up; sleep 0.3
shot "14 menu at sign out"
k Cancel
pkill -f "mock_sxmd.py --port" ; sleep 1.2
shot "15 signal lost"
sleep 6
shot "16 reconnected"
k q; sleep 2
echo "app exit: $(wait $APP; echo $?)"
echo "== processes left (want none) =="; pgrep -af "mock_sxmd.py --port|--title=orbiter-audio" || echo none
echo "== files =="; stat -c '%a %n' "$HOME/.config/orbiter" "$HOME/.config/orbiter/login" "$HOME/.local/state/orbiter" "$HOME/.local/state/orbiter/"*.log 2>&1
echo "== the password anywhere in logs/state? (want nothing) =="; grep -rl "correct-horse-battery\|wrong-password" "$HOME/.local/state/orbiter" "$OUT/app.out" 2>/dev/null || echo "not found"
echo "== now.json for other apps (want 600, running false after quit, no password) =="
stat -c '%a' "$HOME/.local/state/orbiter/now.json"; cat "$HOME/.local/state/orbiter/now.json"; echo
echo "== daemon saw the login only on stdin? =="; cat "$OUT/record.json"; echo
echo "== app output =="; tail -5 "$OUT/app.out"
echo "== orbiter.log =="; cat "$HOME/.local/state/orbiter/orbiter.log"
kill $XV 2>/dev/null
