#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Stephen Paul
#
# Fetch the SiriusXM client that Orbiter talks through: sxm-client by vandrare (MIT licence),
# https://github.com/vandrare/sxm-client. This repository does not include it. The script takes the exact
# commit Orbiter was built and tested with, checks every file it uses against the hashes below, and puts
# the runtime modules in DEST/sxm. With --tests it also keeps the whole upstream tree in DEST/sxm-client,
# because Orbiter's tests use its sample channel list.
#
# usage: tools/fetch-sxm.sh [--tests] DEST
set -eu

COMMIT=42abefd5d78c08f7db37d93a819b6ba18e2df423
URL="https://codeload.github.com/vandrare/sxm-client/tar.gz/$COMMIT"

TESTS=0
if [ "${1:-}" = "--tests" ]; then TESTS=1; shift; fi
DEST=${1:?usage: tools/fetch-sxm.sh [--tests] DEST}

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

echo "Fetching sxm-client at ${COMMIT%"${COMMIT#???????}"} from GitHub..."
if command -v git >/dev/null 2>&1; then
    SRC="$TMP/src"
    git init -q "$SRC"
    git -C "$SRC" fetch -q --depth 1 https://github.com/vandrare/sxm-client.git "$COMMIT"
    git -C "$SRC" -c advice.detachedHead=false checkout -q FETCH_HEAD
    rm -rf "$SRC/.git"
else
    if command -v curl >/dev/null 2>&1; then
        curl -fsSL --retry 2 -o "$TMP/sxm.tar.gz" "$URL"
    else
        python3 -c 'import sys, urllib.request; urllib.request.urlretrieve(sys.argv[1], sys.argv[2])' "$URL" "$TMP/sxm.tar.gz"
    fi
    tar -xzf "$TMP/sxm.tar.gz" -C "$TMP"
    SRC="$TMP/sxm-client-$COMMIT"
fi
[ -f "$SRC/src/sxm/client.py" ] || { echo "the download does not look like sxm-client" >&2; exit 1; }

# The files Orbiter uses, exactly as reviewed. If GitHub ever serves anything else, stop.
(cd "$SRC" && sha256sum -c --quiet) <<'EOF'
c0fd2962ddeed1afdb50276c80aff074d4f42fe9bd811263d65e985f38e5ebc6  src/sxm/__init__.py
97b5ca75b3ca904c57290779d7ea1b48cd1bfce4c90729773b487cc1ebabe7b5  src/sxm/client.py
77fe74c968e574c1d46fca042300a7757b7dc1d6015d9c6c393ee365a0eb5233  src/sxm/http.py
7938d33899717090352c1f1e1faeb5ff3dcc08e7bf89d8f3034a1c1169d0d682  src/sxm/models.py
2a8409f509a7370693786cdaa2147f079f4aa58a7f1e981e8fd310b5a93143f6  LICENSE
a7d623959b1ee84a5a4fe0458bcdf672a5af11be4d2c7ccb975866e7a6a75759  tests/sample_data/xm_channels.json
EOF

mkdir -p "$DEST"
rm -rf "$DEST/sxm.new"
mkdir "$DEST/sxm.new"
for f in __init__.py client.py http.py models.py; do
    cp "$SRC/src/sxm/$f" "$DEST/sxm.new/$f"
done
cp "$SRC/LICENSE" "$DEST/sxm.new/LICENSE"
: > "$DEST/sxm.new/py.typed"
cat > "$DEST/sxm.new/VENDORED.txt" <<EOF
sxm package from https://github.com/vandrare/sxm-client (MIT, see LICENSE), commit $COMMIT,
fetched and hash-checked by Orbiter's tools/fetch-sxm.sh. Only the runtime modules are kept
(client, http, models); the command-line part is left out.
EOF
rm -rf "$DEST/sxm"
mv "$DEST/sxm.new" "$DEST/sxm"

if [ "$TESTS" = 1 ]; then
    rm -rf "$DEST/sxm-client"
    cp -a "$SRC" "$DEST/sxm-client"
fi
echo "sxm-client is in $DEST/sxm (files checked)."
