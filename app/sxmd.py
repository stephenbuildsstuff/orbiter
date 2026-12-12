#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Stephen Paul
"""Orbiter's private SiriusXM link.

Runs the open-source sxm-client proxy (MIT, by vandrare; install.sh fetches it into ../vendor/sxm
at commit 42abefd) for Orbiter only:

* the login arrives on standard input (two lines: username, password) and nowhere else,
  so it never shows in the command line (ps) or the process environment;
* the proxy listens on 127.0.0.1 only, never on the network;
* the library's own log is held at ERROR, so no request or response bodies are written.

Talks to Orbiter on standard output, one line at a time:
    STAGE reach | STAGE login | STAGE config      progress while connecting
    FAIL login | FAIL nonet | FAIL config         then it exits
Exit codes: 0 stopped, 2 usage, 3 login rejected, 4 SiriusXM unreachable, 5 SiriusXM setup failed.
"""

import argparse
import asyncio
import logging
import os
import socket
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
VENDOR = os.path.normpath(os.path.join(HERE, "..", "vendor"))
if os.path.isdir(VENDOR):
    sys.path.insert(0, VENDOR)


def say(line):
    print(line, flush=True)


def main():
    ap = argparse.ArgumentParser(description="Orbiter's private SiriusXM link (login on stdin)")
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--region", default="US", choices=["US", "CA"])
    ap.add_argument("--quality", default="256", choices=["64", "128", "256"])
    a = ap.parse_args()

    user = sys.stdin.readline().rstrip("\r\n")
    password = sys.stdin.readline().rstrip("\r\n")
    try:
        sys.stdin.close()
    except OSError:
        pass
    if not user or not password:
        say("FAIL login")
        return 3

    # The library logs the account name at DEBUG and response bodies at WARNING: keep both out.
    logging.basicConfig(level=logging.ERROR, format="%(asctime)s sxmd %(levelname)s %(message)s")

    say("STAGE reach")
    try:
        socket.create_connection(("player.siriusxm.com", 443), timeout=12).close()
    except OSError:
        say("FAIL nonet")
        return 4

    try:
        from sxm import SXMClient, run_http_server
        from sxm.models import QualitySize, RegionChoice
    except Exception as exc:  # a missing dependency: say so plainly
        print("sxmd: cannot load the SiriusXM client: %s" % exc, file=sys.stderr, flush=True)
        say("FAIL config")
        return 5

    region = RegionChoice.CA if a.region == "CA" else RegionChoice.US
    quality = {"64": QualitySize.SMALL_64k, "128": QualitySize.MEDIUM_128k}.get(a.quality, QualitySize.LARGE_256k)
    client = SXMClient(user, password, region=region, quality=quality)
    password = None  # the client keeps the copy it needs

    say("STAGE login")
    loop = asyncio.get_event_loop()
    try:
        ok = loop.run_until_complete(client.async_client.login())
    except Exception:
        say("FAIL nonet")
        return 4
    if not ok:
        say("FAIL login")
        return 3

    say("STAGE config")
    log = logging.getLogger("orbiter.sxmd")
    try:
        run_http_server(client, a.port, ip="127.0.0.1", logger=log, precache=True)
    except SystemExit as exc:  # run_http_server exits 1 when SiriusXM's setup fails
        if exc.code not in (0, None):
            say("FAIL config")
            return 5
    except Exception:
        say("FAIL config")
        return 5
    return 0


if __name__ == "__main__":
    sys.exit(main())
