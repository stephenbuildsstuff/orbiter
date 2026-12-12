#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Stephen Paul
#
# Install Orbiter on Kali or Debian. Made for the ClockworkPi uConsole; any Linux desktop on X11 should do.
#   sudo ./install.sh              install, or update after a git pull (into /opt/orbiter)
#   sudo ./install.sh --yes        the same, without apt's question
#   sudo ./install.sh --no-apt     skip apt: you provide mpv and the Python packages yourself
#   sudo ./install.sh --uninstall  remove it (each user's saved login stays until they delete it)
# Your SiriusXM login is never asked for here: you type it into Orbiter's own sign-in screen.
set -euo pipefail
export PYGAME_HIDE_SUPPORT_PROMPT=1

PREFIX=${PREFIX:-/opt/orbiter}
BINDIR=${BINDIR:-/usr/local/bin}
APPDIR=${APPDIR:-/usr/local/share/applications}
HERE=$(cd "$(dirname "$0")" && pwd)
APT=1; YES=""; UNINSTALL=0
for a in "$@"; do
    case "$a" in
        --no-apt) APT=0 ;;
        --yes|-y) YES=-y ;;
        --uninstall) UNINSTALL=1 ;;
        -h|--help) sed -n '5,10p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "unknown option: $a (see --help)" >&2; exit 2 ;;
    esac
done
[ "$(id -u)" = 0 ] || { echo "Run it with sudo." >&2; exit 1; }

if [ "$UNINSTALL" = 1 ]; then
    rm -rf "$PREFIX" "$BINDIR/orbiter" "$APPDIR/orbiter.desktop"
    echo "Orbiter is removed. A user's saved login and settings stay in ~/.config/orbiter and"
    echo "~/.local/state/orbiter until they delete those folders (SIGN OUT in Orbiter erases the login)."
    exit 0
fi

python3 -c 'import sys; sys.exit(sys.version_info < (3, 13))' || { echo "Orbiter needs Python 3.13 or newer." >&2; exit 1; }

if [ "$APT" = 1 ]; then
    echo "== Packages from apt"
    apt-get install --no-install-recommends $YES mpv python3-venv python3-pygame python3-aiohttp \
        python3-httpx python3-pydantic python3-tenacity fonts-dejavu-core
fi
command -v mpv >/dev/null || { echo "mpv is missing: install it first (apt install mpv)." >&2; exit 1; }

echo "== Orbiter into $PREFIX"
install -d -m 755 "$PREFIX" "$PREFIX/app" "$PREFIX/bin" "$PREFIX/vendor"
install -m 644 "$HERE/app/backend.py" "$HERE/app/look.py" "$PREFIX/app/"
install -m 755 "$HERE/app/orbiter.py" "$HERE/app/sxmd.py" "$PREFIX/app/"
install -m 644 "$HERE/requirements.txt" "$PREFIX/requirements.txt"

echo "== The SiriusXM client (sxm-client by vandrare, MIT)"
sh "$HERE/tools/fetch-sxm.sh" "$PREFIX/vendor"
chmod -R u=rwX,go=rX "$PREFIX/vendor"

echo "== Python environment"
[ -x "$PREFIX/venv/bin/python" ] || python3 -m venv --system-site-packages "$PREFIX/venv"
PIP=("$PREFIX/venv/bin/python" -m pip install -q --disable-pip-version-check --no-input --root-user-action=ignore)
"${PIP[@]}" -r "$PREFIX/requirements.txt"
# Anything apt did not provide (--no-apt, or another distribution) goes into the venv from PyPI instead.
MISSING=()
for pair in pygame:pygame aiohttp:aiohttp httpx:httpx pydantic:pydantic tenacity:tenacity; do
    "$PREFIX/venv/bin/python" -c "import ${pair%%:*}" 2>/dev/null || MISSING+=("${pair#*:}")
done
if [ ${#MISSING[@]} -gt 0 ]; then
    echo "not on the system, adding to the venv: ${MISSING[*]}"
    "${PIP[@]}" "${MISSING[@]}"
fi
PYGAME_HIDE_SUPPORT_PROMPT=1 "$PREFIX/venv/bin/python" - "$PREFIX" <<'PY'
import sys
sys.path.insert(0, sys.argv[1] + "/vendor")
import pygame, Xlib, aiohttp, httpx, pydantic, tenacity, fake_useragent, make_it_sync, ua_parser  # noqa: F401
import sxm  # noqa: F401
print("everything Orbiter needs loads (Python %s, pygame %s)" % (sys.version.split()[0], pygame.version.ver))
PY

echo "== Launcher and menu entry"
sed "s|@PREFIX@|$PREFIX|g" "$HERE/packaging/orbiter" > "$PREFIX/bin/orbiter"
chmod 755 "$PREFIX/bin/orbiter"
install -d -m 755 "$BINDIR"
ln -sfn "$PREFIX/bin/orbiter" "$BINDIR/orbiter"
"$PREFIX/venv/bin/python" "$PREFIX/app/orbiter.py" --write-icon "$PREFIX/orbiter.png"
install -d -m 755 "$APPDIR"
sed -e "s|@PREFIX@|$PREFIX|g" -e "s|@BINDIR@|$BINDIR|g" "$HERE/packaging/orbiter.desktop" > "$APPDIR/orbiter.desktop"
chmod 644 "$APPDIR/orbiter.desktop" "$PREFIX/orbiter.png"
if command -v update-desktop-database >/dev/null; then update-desktop-database "$APPDIR" 2>/dev/null || true; fi

echo
echo "$("$BINDIR/orbiter" --version) is installed. Open it from the menu (Audio & Video > Orbiter),"
echo "or run: orbiter        (orbiter --windowed opens it in a window)"
