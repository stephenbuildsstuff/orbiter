#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Stephen Paul
"""Stand-in for app/sxmd.py, for tests: same contract, no SiriusXM.

Reads the login on stdin, answers STAGE/FAIL lines, serves on 127.0.0.1 the same endpoints as the
real proxy (/channels/, /now_playing, /<id>.m3u8, segments, /key/1) with a live, AES-128 encrypted
HLS test tone. Records whether the password appeared in argv or the environment (never the password).
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLE = os.path.join(ROOT, "vendor", "sxm-client", "tests", "sample_data", "xm_channels.json")
CACHE = os.environ.get("ORBITER_MOCK_HLS") or os.path.join(tempfile.gettempdir(), "orbiter-hls-%d" % os.getuid())
SEG = 4
NSEG = 30  # two minutes of test tone, played round and round
KEY = bytes.fromhex("00112233445566778899aabbccddeeff")
IV = "0x0f0e0d0c0b0a09080706050403020100"

ARTISTS = ["The Midnight Signals", "Neon Cartographers", "Velvet Apogee", "Static Bloom", "Orbit Echo",
           "Chrome Lullaby", "Saturn Drive", "The Low Earth", "Glass Comet", "Paper Satellites"]
TITLES = ["Neon Horizon", "Afterglow Protocol", "Longwave Heart", "Satellite Summer", "Quiet Frequency",
          "Gravity Assist", "Night Shift Radio", "Echoes in Orbit", "Daybreak Telemetry", "Signal Fade"]
ALBUMS = ["Transmissions", "Parallax", "Field Recordings Vol. 2", "Apogee", "Ground Control", ""]


def make_hls():
    os.makedirs(CACHE, exist_ok=True)
    if os.path.exists(os.path.join(CACHE, "seg%d.ts" % (NSEG - 1))):
        return
    with open(os.path.join(CACHE, "key.bin"), "wb") as f:
        f.write(KEY)
    with open(os.path.join(CACHE, "keyinfo"), "w") as f:
        f.write("/key/1\n%s\n%s\n" % (os.path.join(CACHE, "key.bin"), IV[2:]))
    expr = ("0.42*sin(2*PI*110*t)*(0.5+0.5*sin(2*PI*0.45*t))"
            "+0.30*sin(2*PI*440*t)*(0.5+0.5*sin(2*PI*1.3*t))"
            "+0.30*lt(mod(t\\,0.5)\\,0.09)*sin(2*PI*58*t)")
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "aevalsrc=%s:s=44100" % expr,
                    "-t", str(SEG * NSEG), "-ac", "2", "-c:a", "aac", "-b:a", "128k", "-f", "hls",
                    "-hls_time", str(SEG), "-hls_list_size", "0", "-hls_key_info_file", os.path.join(CACHE, "keyinfo"),
                    "-hls_segment_filename", os.path.join(CACHE, "seg%d.ts"), os.path.join(CACHE, "all.m3u8")],
                   check=True)


def channels():
    with open(SAMPLE) as f:
        d = json.load(f)
    lst = d["moduleList"]["modules"][0]["moduleResponse"]["contentData"]["channelListing"]["channels"]
    favs = {"45", "26", "34", "37", "2", "100"}
    for c in lst:
        c["isFavorite"] = str(c.get("siriusChannelNumber")) in favs
    for c in lst[:3]:
        c["satOnly"] = True  # must be hidden by Orbiter
    return lst


def now_playing(cid):
    h = int(hashlib.sha1(cid.encode()).hexdigest(), 16)
    if h % 9 == 0:
        return None
    slot = int(time.time() // 200)
    k = h + slot
    return {"channel_id": cid, "title": TITLES[k % len(TITLES)], "artist": ARTISTS[(k // 3) % len(ARTISTS)],
            "album": ALBUMS[(k // 7) % len(ALBUMS)] or None, "played_at_ms": int((slot * 200 + (h % 40)) * 1000)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--region", default="US")
    ap.add_argument("--quality", default="256")
    a = ap.parse_args()
    user = sys.stdin.readline().rstrip("\n")
    pw = sys.stdin.readline().rstrip("\n")
    rec = os.environ.get("ORBITER_TEST_RECORD")
    if rec:
        info = {"argv": sys.argv[1:], "pw_in_argv": bool(pw) and pw in " ".join(sys.argv),
                "pw_in_env": bool(pw) and any(pw in v for k, v in os.environ.items() if k != "ORBITER_MOCK_PASS"), "user_len": len(user),
                "pw_len": len(pw)}
        runs = []
        if os.path.exists(rec):
            runs = json.load(open(rec))
        runs.append(info)
        json.dump(runs, open(rec, "w"))
    print("STAGE reach", flush=True)
    time.sleep(0.6)
    if os.environ.get("ORBITER_MOCK_NONET"):
        print("FAIL nonet", flush=True)
        return 4
    print("STAGE login", flush=True)
    time.sleep(0.7)
    if user != os.environ.get("ORBITER_MOCK_USER", "test") or pw != os.environ.get("ORBITER_MOCK_PASS", "test"):
        print("FAIL login", flush=True)
        return 3
    print("STAGE config", flush=True)
    hls_ready = threading.Event()  # the first run on a machine makes the test tone; serve channels meanwhile
    threading.Thread(target=lambda: (make_hls(), hls_ready.set()), daemon=True).start()
    chans = channels()
    t0 = time.time()
    time.sleep(0.8)

    class H(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, code, body=b"", ctype="application/json"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            u = urlparse(self.path)
            p = u.path
            if p == "/channels/":
                return self.send(200, json.dumps(chans).encode())
            if p == "/now_playing":
                cid = (parse_qs(u.query).get("channel") or [""])[0]
                d = now_playing(cid)
                return self.send(200, json.dumps(d).encode()) if d else self.send(503)
            if p == "/key/1":
                return self.send(200, KEY, "text/plain")
            if p.endswith(".m3u8") or p.startswith("/seg/"):
                hls_ready.wait(120)
            if p.endswith(".m3u8"):
                seq = int((time.time() - t0) // SEG)
                lines = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-TARGETDURATION:%d" % SEG,
                         "#EXT-X-MEDIA-SEQUENCE:%d" % seq,
                         '#EXT-X-KEY:METHOD=AES-128,URI="/key/1",IV=%s' % IV]
                for k in range(3):
                    lines += ["#EXTINF:%d.0," % SEG, "/seg/%d.ts" % ((seq + k) % NSEG)]
                return self.send(200, ("\n".join(lines) + "\n").encode(), "application/x-mpegURL")
            if p.startswith("/seg/"):
                try:
                    with open(os.path.join(CACHE, "seg%d.ts" % int(p[5:-3])), "rb") as f:
                        return self.send(200, f.read(), "video/mp2t")
                except (OSError, ValueError):
                    return self.send(404)
            return self.send(404)

    srv = ThreadingHTTPServer(("127.0.0.1", a.port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    import signal
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    sys.exit(main())
