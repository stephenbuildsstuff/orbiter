# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Stephen Paul
"""Orbiter's plumbing: private files, the SiriusXM link (sxmd), the player (mpv) and the keypad.

Nothing here prints or logs the SiriusXM password. It lives in one file only this user can read
(~/.config/orbiter/login, 0600), in Orbiter's memory, and in sxmd's memory, which receives it on a
pipe (never the command line or environment). Playback is live only: nothing is recorded or saved.
"""

import json
import os
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import urllib.error
import urllib.request

APP_DIR = os.path.dirname(os.path.abspath(__file__))


# --------------------------------------------------------------------------- private files
class Paths:
    def __init__(self, home=None):
        home = home or os.path.expanduser("~")
        cfg = os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
        st = os.environ.get("XDG_STATE_HOME") or os.path.join(home, ".local", "state")
        self.config = os.path.join(cfg, "orbiter")
        self.state = os.path.join(st, "orbiter")
        for d in (self.config, self.state):
            os.makedirs(d, mode=0o700, exist_ok=True)
            os.chmod(d, 0o700)
        self.login = os.path.join(self.config, "login")
        self.settings = os.path.join(self.config, "settings.json")
        self.statefile = os.path.join(self.state, "state.json")
        self.channels = os.path.join(self.state, "channels.json")
        self.lock = os.path.join(self.state, "lock")
        self.log = os.path.join(self.state, "orbiter.log")
        self.sxmd_log = os.path.join(self.state, "sxmd.log")
        self.mpv_log = os.path.join(self.state, "mpv.log")
        self.sock = os.path.join(self.state, "mpv.sock")


def private_open(path):
    """Append to a log only this user can read; keep it under 1 MB."""
    try:
        if os.path.getsize(path) > 1_000_000:
            os.unlink(path)
    except OSError:
        pass
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    os.fchmod(fd, 0o600)
    return os.fdopen(fd, "a", buffering=1)


def write_private(path, text):
    """Atomic write of a file only this user can read."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")  # mkstemp makes it 0600
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


class Log:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()

    def __call__(self, msg):
        with self.lock:
            try:
                with private_open(self.path) as f:
                    f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
            except OSError:
                pass


class Creds:
    """The SiriusXM login, typed by its owner into Orbiter's sign-in screen."""

    def __init__(self, paths):
        self.p = paths

    def load(self):
        try:
            st = os.lstat(self.p.login)
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
            return None  # never follow a link or read someone else's file
        if st.st_mode & 0o077:
            os.chmod(self.p.login, 0o600)
        d = read_json(self.p.login, None)
        if not isinstance(d, dict):
            return None
        u, pw = d.get("username") or "", d.get("password") or ""
        return (u, pw) if u and pw else None

    def save(self, user, password):
        write_private(self.p.login, json.dumps({"username": user, "password": password}))

    def erase(self):
        try:
            os.unlink(self.p.login)
        except FileNotFoundError:
            pass


class Store:
    """Non-secret state: last channel, volume, band, stars; settings; the channel list cache."""

    DEFAULTS = {"region": "US", "quality": "256", "autoplay": True, "scanlines": True}

    def __init__(self, paths):
        self.p = paths
        s = read_json(paths.statefile, {})
        self.state = s if isinstance(s, dict) else {}
        self.settings = dict(self.DEFAULTS)
        s = read_json(paths.settings, {})
        if isinstance(s, dict):
            self.settings.update({k: v for k, v in s.items() if k in self.DEFAULTS})
        if not os.path.exists(paths.settings):
            write_private(paths.settings, json.dumps(self.settings, indent=1))

    def save(self):
        try:
            write_private(self.p.statefile, json.dumps(self.state))
        except OSError:
            pass

    def cache_channels(self, raw):
        try:
            write_private(self.p.channels, json.dumps(raw))
        except OSError:
            pass

    def cached_channels(self):
        raw = read_json(self.p.channels, None)
        return raw if isinstance(raw, list) else None


def single_instance(paths):
    import fcntl

    fd = os.open(paths.lock, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except OSError:
        os.close(fd)
        return None


# --------------------------------------------------------------------------- channels
class Chan:
    __slots__ = ("id", "num", "name", "desc", "cat", "cat_order", "fav", "mature", "music")


def parse_channels(raw):
    """SiriusXM's channel list -> streamable channels, sorted by number."""
    out = []
    for c in raw or []:
        try:
            if c.get("satOnly") or c.get("isAvailable") is False or c.get("subscribed") is False:
                continue
            cats = (c.get("categories") or {}).get("categories") or []
            prim = next((x for x in cats if x.get("isPrimary")), cats[0] if cats else {})
            ch = Chan()
            ch.id = str(c["channelId"])
            ch.num = int(str(c.get("siriusChannelNumber") or c.get("channelNumber") or "0"))
            ch.name = (c.get("name") or ch.id).strip()
            ch.desc = (c.get("mediumDescription") or c.get("shortDescription") or "").strip()
            ch.cat = (prim.get("name") or "Other").strip()
            ch.cat_order = int(prim.get("order") or 999)
            ch.fav = bool(c.get("isFavorite"))
            ch.mature = bool(c.get("isMature"))
            ch.music = (c.get("channelContentType") or "").lower() == "music"
            out.append(ch)
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
    out.sort(key=lambda x: (x.num, x.name))
    return out


def ascii_upper(s):
    s = unicodedata.normalize("NFKD", s)
    return "".join(ch for ch in s if not unicodedata.combining(ch)).upper()


# --------------------------------------------------------------------------- SiriusXM link
def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class SxmLink:
    """Starts and watches sxmd, Orbiter's private SiriusXM proxy on 127.0.0.1, and reads from it."""

    def __init__(self, paths, post, log, region="US", quality="256"):
        self.p, self.post, self.log = paths, post, log
        self.region, self.quality = region, quality
        self.proc = None
        self.port = None
        self.gen = 0
        self.ready = False
        self.lock = threading.Lock()

    def _cmd(self):
        script = os.environ.get("ORBITER_SXMD") or os.path.join(APP_DIR, "sxmd.py")  # tests swap in a stand-in
        py = os.environ.get("ORBITER_SXMD_PY") or sys.executable
        return [py, script, "--port", str(self.port), "--region", self.region, "--quality", self.quality]

    def start(self, user, password):
        self.stop()
        with self.lock:
            self.gen += 1
            gen = self.gen
            self.port = free_port()
            self.ready = False
            errlog = private_open(self.p.sxmd_log)
            proc = subprocess.Popen(
                self._cmd(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errlog,
                text=True, bufsize=1, start_new_session=True, close_fds=True)
            errlog.close()
            self.proc = proc
        try:
            proc.stdin.write(user + "\n" + password + "\n")
            proc.stdin.close()
        except (BrokenPipeError, OSError):
            pass
        self.log("link: starting (generation %d)" % gen)
        threading.Thread(target=self._watch, args=(gen, proc), daemon=True).start()
        return gen

    def _watch(self, gen, proc):
        fail = None
        for line in proc.stdout:
            line = line.strip()
            if gen != self.gen:
                break
            if line.startswith("STAGE "):
                self.post(("link_stage", gen, line[6:]))
                if line == "STAGE config":
                    threading.Thread(target=self._wait_ready, args=(gen, proc), daemon=True).start()
            elif line.startswith("FAIL "):
                fail = line[5:]
        rc = proc.wait()
        if gen == self.gen:
            self.ready = False
            self.log("link: down rc=%s fail=%s" % (rc, fail))
            self.post(("link_down", gen, rc, fail))

    def _wait_ready(self, gen, proc):
        deadline = time.time() + 120
        while time.time() < deadline and gen == self.gen and proc.poll() is None:
            data = self.get_json("/channels/", timeout=25)
            if isinstance(data, list) and data:
                self.ready = True
                self.log("link: ready, %d channels" % len(data))
                self.post(("link_ready", gen, data))
                return
            time.sleep(1.5)

    def get_json(self, path, timeout=8):
        port = self.port
        if not port:
            return None
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d%s" % (port, path), timeout=timeout) as r:
                if r.status != 200:
                    return None
                return json.loads(r.read().decode("utf-8", "replace"))
        except (urllib.error.URLError, OSError, ValueError):
            return None

    def now_playing(self, chan_id, gen_hint=None):
        return self.get_json("/now_playing?channel=" + urllib.request.quote(chan_id), timeout=10)

    def url(self, chan_id):
        return "http://127.0.0.1:%d/%s.m3u8" % (self.port, chan_id)

    def alive(self):
        return bool(self.proc and self.proc.poll() is None)

    def stop(self):
        with self.lock:
            self.gen += 1
            proc, self.proc = self.proc, None
            self.ready = False
        if proc and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass


# --------------------------------------------------------------------------- player
def _db(v):
    try:
        f = float(v)
        return max(-90.0, f) if f == f else -90.0
    except (TypeError, ValueError):
        return -90.0


class Player:
    """mpv, kept idle in the background and driven over its JSON socket. Live audio only."""

    LV = 10 ** 9  # request ids at or above this are level reads

    def __init__(self, paths, post, log, volume=60):
        self.p, self.post, self.log = paths, post, log
        self.mpv = shutil.which("mpv")
        self.proc = None
        self.sock = None
        self.rid = 0
        self.lock = threading.Lock()
        self.volume = volume
        self.chan = None
        self.playing = False
        self.buffering = False
        self.level = -90.0
        self.peak = -90.0
        self.level_t = 0.0

    def available(self):
        return bool(self.mpv)

    def ensure(self):
        if self.proc and self.proc.poll() is None and self.sock:
            return True
        if not self.mpv:
            return False
        try:
            os.unlink(self.p.sock)
        except FileNotFoundError:
            pass
        args = [self.mpv, "--no-config", "--idle=yes", "--no-video", "--no-terminal", "--force-window=no",
                "--input-ipc-server=" + self.p.sock, "--volume=%d" % self.volume, "--volume-max=100",
                "--af=@lv:lavfi=[astats=metadata=1:reset=1]", "--cache=yes", "--cache-secs=30",
                "--demuxer-max-bytes=24MiB", "--network-timeout=25", "--ytdl=no", "--audio-display=no",
                "--msg-level=all=warn", "--title=orbiter-audio"]
        ao = os.environ.get("ORBITER_MPV_AO")
        if ao:
            args.append("--ao=" + ao)
        log = private_open(self.p.mpv_log)
        self.proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                     start_new_session=True, close_fds=True)
        log.close()
        self.sock = None
        for _ in range(120):
            if self.proc.poll() is not None:
                break
            try:
                s = socket.socket(socket.AF_UNIX)
                s.connect(self.p.sock)
                self.sock = s
                break
            except OSError:
                time.sleep(0.05)
        if not self.sock:
            self.log("player: mpv did not open its socket")
            return False
        threading.Thread(target=self._reader, args=(self.sock,), daemon=True).start()
        threading.Thread(target=self._levels, args=(self.proc,), daemon=True).start()
        self._cmd(["observe_property", 1, "paused-for-cache"])
        self._cmd(["observe_property", 2, "idle-active"])
        self.log("player: mpv ready")
        return True

    def _send(self, obj):
        with self.lock:
            if not self.sock:
                return
            try:
                self.sock.sendall((json.dumps(obj) + "\n").encode())
            except OSError:
                self.sock = None

    def _cmd(self, args):
        with self.lock:
            self.rid = (self.rid + 1) % self.LV
            rid = self.rid
        self._send({"command": args, "request_id": rid})
        return rid

    def _reader(self, sock):
        buf = b""
        while True:
            try:
                chunk = sock.recv(65536)
            except OSError:
                break
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                try:
                    m = json.loads(line)
                except ValueError:
                    continue
                self._on(m)
        self.playing = False
        self.post(("player_down",))

    def _on(self, m):
        rid = m.get("request_id")
        if isinstance(rid, int) and rid >= self.LV:
            d = m.get("data") or {}
            if isinstance(d, dict):
                self.level = _db(d.get("lavfi.astats.Overall.RMS_level"))
                self.peak = _db(d.get("lavfi.astats.Overall.Peak_level"))
                self.level_t = time.time()
            return
        ev = m.get("event")
        if ev == "property-change":
            if m.get("name") == "paused-for-cache":
                self.buffering = bool(m.get("data"))
                self.post(("player_buffering", self.buffering))
        elif ev == "playback-restart":
            self.playing = True
            self.buffering = False
            self.post(("player_started", self.chan))
        elif ev == "end-file":
            if m.get("reason") in ("error", "eof"):
                self.playing = False
                self.post(("player_end", self.chan, m.get("reason"), m.get("file_error")))

    def _levels(self, proc):
        n = 0
        while proc.poll() is None:
            if self.playing and not self.buffering:
                n = (n + 1) % 100000
                self._send({"command": ["get_property", "af-metadata/lv"], "request_id": self.LV + n})
                time.sleep(0.05)
            else:
                self.level = self.peak = -90.0
                time.sleep(0.2)

    def tune(self, url, chan_id):
        if not self.ensure():
            return False
        self.chan = chan_id
        self.playing = False
        self.buffering = True
        self._cmd(["loadfile", url, "replace"])
        return True

    def stop(self):
        self.chan = None
        self.playing = False
        self.buffering = False
        if self.sock:
            self._cmd(["stop"])

    def set_volume(self, v):
        self.volume = max(0, min(100, int(v)))
        if self.sock:
            self._cmd(["set_property", "volume", self.volume])

    def quit(self):
        proc = self.proc
        if self.sock:
            self._cmd(["quit"])
        if proc:
            try:
                proc.wait(3)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        try:
            os.unlink(self.p.sock)
        except FileNotFoundError:
            pass


# --------------------------------------------------------------------------- keypad
class XKeys:
    """The uConsole keypad's A, B and Y send XF86Open, Cancel and SunProps. SDL drops the first and
    last, so watch all three on Orbiter's own window through the X server: they only arrive while
    Orbiter is the focused window, and nothing is remapped for other programs."""

    # keysym values (XF86Open and SunProps are outside python-xlib's default tables), with the
    # kit's own key codes as a fallback: A=142, B=136, Y=138 (QMK KC_EXEC, KC_STOP, KC_MENU)
    KEYS = ((0x1008FF6B, 142, "a"), (0xFF69, 136, "b"), (0x1005FF70, 138, "y"))

    def __init__(self, window_id, post):
        from Xlib import X, display

        self.X = X
        self.d = display.Display()
        self.map = {}
        for keysym, fallback, act in self.KEYS:
            kc = self.d.keysym_to_keycode(keysym) or fallback
            self.map[kc] = act
        win = self.d.create_resource_object("window", window_id)
        win.change_attributes(event_mask=X.KeyPressMask | X.KeyReleaseMask)
        self.d.sync()
        self.post = post
        self.down = set()
        self.pending = None  # (keycode, time) of a release that may be half of an auto-repeat pair
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        """One action per press. X auto-repeat, while a key is held, sends release+press pairs with
        the same server time: those presses are dropped. A release of a key that is not held (xdotool
        sends one before each press) is ignored, so it can never hide a real press."""
        X = self.X
        while True:
            try:
                e = self.d.next_event()
            except Exception:
                break
            kc = getattr(e, "detail", None)
            if e.type not in (X.KeyPress, X.KeyRelease) or kc not in self.map:
                continue
            t = getattr(e, "time", None)
            if e.type == X.KeyRelease:
                if self.pending:
                    self.down.discard(self.pending[0])  # a release not followed by its press was a real one
                self.pending = (kc, t) if kc in self.down else None
                continue
            if self.pending == (kc, t):
                self.pending = None  # auto-repeat: the key is still held
                continue
            if self.pending:
                self.down.discard(self.pending[0])  # that earlier release was a real one
                self.pending = None
            if kc in self.down:
                continue
            self.down.add(kc)
            self.post(("key", self.map[kc]))
