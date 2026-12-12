#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Stephen Paul
"""Orbiter: a retro-futurist SiriusXM receiver for the ClockworkPi uConsole.

Plays the owner's own SiriusXM subscription, live only: nothing is recorded or saved.
Keypad: up/down browse, A tune, B stop, left/right volume, Y band menu.
Keyboard: Enter/Esc/Tab do A/B/Y, digits tune a channel number, S stars, Q quits.
"""

import argparse
import json
import math
import os
import queue
import random
import signal
import sys
import threading
import time

os.environ.setdefault("SDL_VIDEO_X11_WMCLASS", "Orbiter")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
# Hand frames to X directly instead of through an OpenGL texture: measured 1.2 ms against 5.6 ms a frame,
# and it lets a frame send only the parts that moved. ORBITER_PERF=1 shows the cost; set this to 1 to compare.
os.environ.setdefault("SDL_FRAMEBUFFER_ACCELERATION", "0")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import pygame  # noqa: E402

import backend as B  # noqa: E402
import look as L  # noqa: E402
from look import C  # noqa: E402

VERSION = "1.0.2"
HEAD_H = 58
LIST = pygame.Rect(18, 70, 432, 586)
RIGHT = pygame.Rect(462, 70, 800, 586)
FOOT_Y = 664
ROW_H = 48
ROWS_Y0 = LIST.top + 48
ROWS = (LIST.bottom - 8 - ROWS_Y0) // ROW_H
VIS = pygame.Rect(484, 470, 756, 124)
NBARS = 30
SEGS = 13


BAND_ORDER = ["Pop", "Rock", "Hip-Hop/R&B", "Dance/Electronic", "Country", "Christian", "Jazz/Standards/Classical",
              "Latino", "Canada & More", "Family", "Howard Stern", "Entertainment", "Comedy", "News/Public Radio",
              "Politics/Issues", "More Talk", "Religion", "Latino Talk", "Canadian Talk", "Sports Talk",
              "NFL Play-by-Play", "NBA Play-by-Play", "MLB Play-by-Play", "NHL Play-by-Play", "Other Play-by-Play"]


def clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


def fmt_elapsed(sec):
    sec = int(sec)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return "%d:%02d:%02d" % (h, m, s) if h else "%d:%02d" % (m, s)


def make_icon(size=64):
    s = pygame.Surface((size, size), pygame.SRCALPHA, 32)
    pygame.draw.rect(s, (8, 12, 24), (0, 0, size, size), border_radius=size // 5)
    pygame.draw.rect(s, C["amber2"], (0, 0, size, size), 2, border_radius=size // 5)
    L.orbit_icon(s, (size // 2, size // 2), size // 5, t=0.9)
    return s


class App:
    def __init__(self, args):
        self.args = args
        self.paths = B.Paths()
        self.log = B.Log(self.paths.log)
        self.store = B.Store(self.paths)
        self.creds = B.Creds(self.paths)
        self.q = queue.Queue()
        self.post = self.q.put
        st = self.store.settings
        self.link = B.SxmLink(self.paths, self.post, self.log, str(st.get("region", "US")), str(st.get("quality", "256")))
        self.player = B.Player(self.paths, self.post, self.log, int(self.store.state.get("volume", 60)))

        pygame.display.init()  # graphics and fonts only: mpv owns the audio, so never open the sound card here
        pygame.font.init()
        pygame.display.set_caption("Orbiter")
        desk = (pygame.display.get_desktop_sizes() or [(0, 0)])[0]
        native = tuple(desk) == (L.W, L.H)
        if args.windowed:
            flags = 0 if desk[0] >= L.W and desk[1] >= L.H else pygame.SCALED
        else:
            flags = pygame.FULLSCREEN if native else pygame.FULLSCREEN | pygame.SCALED
        disp = pygame.display.set_mode((L.W, L.H), flags)
        # The kit's screen is 16-bit. Drawing straight onto a 16-bit screen is slow (text and glow blits ran 14
        # and 75 times slower in tests) and changes the look, so on such a screen Orbiter draws on a 32-bit
        # canvas and converts only what changed when a frame goes up.
        self.canvas = disp.get_bitsize() < 24
        self.screen = pygame.Surface((L.W, L.H), 0, 32) if self.canvas else disp
        if self.canvas:
            self.log("screen: %d-bit, drawing on a 32-bit canvas" % disp.get_bitsize())
        pygame.display.set_icon(make_icon(64))
        pygame.mouse.set_visible(bool(args.windowed))
        pygame.key.set_repeat(330, 55)
        self.clock = pygame.time.Clock()
        self.xkeys = None
        try:
            wid = pygame.display.get_wm_info().get("window")
            if wid:
                self.xkeys = B.XKeys(wid, self.post)
        except Exception as exc:  # no python-xlib, or not on X: A and Y then work from the keyboard only
            self.log("keypad: X listener unavailable (%s)" % exc.__class__.__name__)

        self.mask = None
        if st.get("scanlines", True):
            self.mask = L.scanline_mask(L.W, L.H)
            self.mask.blit(L.vignette(L.W, L.H), (0, 0), special_flags=pygame.BLEND_RGB_MULT)
        self.cache = {}
        self.static = {}
        self.running = True
        self.mode = "boot"
        self.overlay = None
        self.ov_items, self.ov_sel = [], 0
        self.lg_user = self.store.state.get("last_user", "")
        self.lg_pw = ""
        self.lg_field = 1 if self.lg_user else 0
        self.lg_err = None
        self.pending = None
        self.from_saved = False
        self.link_state = "off"
        self.link_stage = None
        self.link_fail = None
        self.retry_at = None
        self.backoff = 0
        self.chans, self.by_id, self.view, self.bands = [], {}, [], []
        self.band = self.store.state.get("band", "ALL")
        self.sel = 0
        self.top = 0
        self.tuned = None
        self.play_state = "stopped"
        self.retune_at = None
        self.retries = 0
        self.flicker_until = 0.0
        self.np = {}
        self.np_q = queue.Queue()
        self.np_want = set()
        self.dwell_at = time.time()
        self.toast = None
        self.entry = ""
        self.entry_at = 0.0
        self.vb = [0.0] * NBARS
        self.vp = [0.0] * NBARS
        self.vhold = [0.0] * NBARS
        self.vph = [random.uniform(0, 6.28) for _ in range(NBARS)]
        self.grid_phase = 0.0
        self.shot_req = False
        self.shot_n = 0
        self.full = True  # the whole frame must reach the screen (something changed), not just the moving parts
        threading.Thread(target=self._np_worker, daemon=True).start()
        if os.environ.get("ORBITER_SHOT_DIR"):
            signal.signal(signal.SIGUSR1, lambda *_: setattr(self, "shot_req", True))

    # ------------------------------------------------------------------ helpers
    def say(self, msg, secs=1.8):
        self.toast = (msg, time.time() + secs)
        self.full = True

    def c(self, key, fn):
        v = self.cache.get(key)
        if v is None:
            if len(self.cache) > 600:
                self.cache.clear()
            v = self.cache[key] = fn()
        return v

    def stars(self):
        st = self.store.state
        return set(st.get("star_add", [])), set(st.get("star_del", []))

    def is_fav(self, ch):
        add, dele = self.stars()
        return (ch.fav or ch.id in add) and ch.id not in dele

    # ------------------------------------------------------------------ start
    def start(self):
        raw = self.store.cached_channels()
        if raw:
            self.set_channels(raw)
        saved = self.creds.load()
        if saved:
            self.from_saved = True
            self.connect(*saved)
        else:
            self.to_login()

    def to_login(self, err=None):
        self.mode = "login"
        self.overlay = None
        self.lg_err = err
        self.lg_field = 1 if self.lg_user else 0
        pygame.key.start_text_input()

    def connect(self, user, password):
        self.link_state = "connecting"
        self.link_stage = "reach"
        self.link_fail = None
        self.retry_at = None
        if not self.chans:
            self.mode = "connecting"
        elif self.mode in ("boot", "login", "connecting"):
            self.mode = "main"
        pygame.key.stop_text_input()
        self._conn = (user, password)
        self.link.start(user, password)

    def set_channels(self, raw):
        prev = self.view[self.sel].id if self.view and self.sel < len(self.view) else self.store.state.get("last")
        self.chans = B.parse_channels(raw)
        self.by_id = {c.id: c for c in self.chans}
        cats = {}
        for ch in self.chans:
            o = cats.get(ch.cat)
            cats[ch.cat] = (min(o[0], ch.cat_order) if o else ch.cat_order, (o[1] if o else 0) + 1)
        nfav = sum(1 for ch in self.chans if self.is_fav(ch))
        self.bands = [("ALL", "ALL CHANNELS", len(self.chans)), ("FAV", "FAVORITES", nfav)]
        rank = {k.lower(): i for i, k in enumerate(BAND_ORDER)}
        self.bands += [("CAT:" + k, k.upper(), n) for k, (o, n) in sorted(cats.items(), key=lambda kv: (rank.get(kv[0].lower(), 500), kv[0]))]
        if self.band != "ALL" and not any(b[0] == self.band for b in self.bands):
            self.band = "ALL"
        self.set_band(self.band, prev)

    def set_band(self, key, focus_id=None):
        self.band = key
        if key == "FAV":
            v = [c for c in self.chans if self.is_fav(c)]
        elif key.startswith("CAT:"):
            v = [c for c in self.chans if c.cat == key[4:]]
        else:
            v = list(self.chans)
        self.view = v
        idx = next((i for i, c in enumerate(v) if c.id == focus_id), 0) if focus_id else 0
        self.select(idx, center=True)
        self.store.state["band"] = key
        self.store.save()

    def band_label(self):
        return next((b[1] for b in self.bands if b[0] == self.band), "ALL CHANNELS")

    def select(self, idx, center=False):
        if not self.view:
            self.sel = self.top = 0
            return
        self.sel = clamp(idx, 0, len(self.view) - 1)
        if center:
            self.top = self.sel - ROWS // 2
        elif self.sel < self.top:
            self.top = self.sel
        elif self.sel >= self.top + ROWS:
            self.top = self.sel - ROWS + 1
        self.top = clamp(self.top, 0, max(0, len(self.view) - ROWS))
        self.dwell_at = time.time()

    def cur(self):
        return self.view[self.sel] if self.view and self.sel < len(self.view) else None

    # ------------------------------------------------------------------ playback
    def tune(self, ch):
        if not ch:
            return
        if self.link_state != "up":
            self.say("NO SIGNAL YET")
            return
        if not self.player.available():
            self.say("MPV IS NOT INSTALLED", 3)
            return
        self.tuned = ch
        self.play_state = "tuning"
        self.flicker_until = time.time() + 0.5
        self.retries = 0
        self.retune_at = None
        self.store.state["last"] = ch.id
        self.store.state["resume"] = True
        self.store.save()
        if not self.player.tune(self.link.url(ch.id), ch.id):
            self.play_state = "stopped"
            self.say("AUDIO ENGINE FAILED TO START", 3)
            return
        self.want_np(ch.id, force=True)
        self.log("tune %s" % ch.num)

    def stop(self):
        self.player.stop()
        self.play_state = "stopped"
        self.tuned = None
        self.retune_at = None
        self.store.state["resume"] = False
        self.store.save()

    # ------------------------------------------------------------------ now playing
    def want_np(self, chan_id, force=False):
        e = self.np.get(chan_id)
        if not force and e and time.time() - e["t"] < 25:
            return
        if chan_id in self.np_want:
            return
        self.np_want.add(chan_id)
        self.np_q.put(chan_id)

    def _np_worker(self):
        while True:
            cid = self.np_q.get()
            data = self.link.now_playing(cid) if self.link.ready else None
            self.post(("np", cid, data))

    # ------------------------------------------------------------------ events
    def handle_queue(self):
        while True:
            try:
                ev = self.q.get_nowait()
            except queue.Empty:
                return
            kind = ev[0]
            self.full = True
            if kind == "key":
                self.action(ev[1])
            elif kind == "link_stage":
                if ev[1] == self.link.gen:
                    self.link_stage = ev[2]
            elif kind == "link_ready":
                if ev[1] == self.link.gen:
                    self.on_ready(ev[2])
            elif kind == "link_down":
                if ev[1] == self.link.gen:
                    self.on_down(ev[2], ev[3])
            elif kind == "player_started":
                if self.tuned and ev[1] == self.tuned.id:
                    self.play_state = "playing"
                    self.retries = 0
            elif kind == "player_buffering":
                if self.play_state in ("playing", "buffering"):
                    self.play_state = "buffering" if ev[1] else "playing"
            elif kind in ("player_end", "player_down"):
                if self.tuned and self.play_state != "stopped" and (kind == "player_down" or ev[1] == self.tuned.id):
                    self.play_state = "lost"
                    self.retune_at = time.time() + min(20, 3 * (self.retries + 1))
            elif kind == "np":
                self.np_want.discard(ev[1])
                self.np[ev[1]] = {"t": time.time(), "d": ev[2]}

    def on_ready(self, raw):
        self.link_state = "up"
        self.link_stage = None
        self.link_fail = None
        self.backoff = 0
        self.store.cache_channels(raw)
        self.set_channels(raw)
        if self.pending:
            self.creds.save(*self.pending)
            self.store.state["last_user"] = self.pending[0]
            self.store.save()
            self.pending = None
            self.log("login: accepted and saved")
        self.from_saved = False
        self.mode = "main"
        if self.tuned and self.play_state in ("lost", "tuning", "buffering"):
            self.tune(self.tuned)
        elif self.play_state == "stopped" and self.store.settings.get("autoplay", True) and self.store.state.get("resume"):
            last = self.by_id.get(self.store.state.get("last"))
            if last:
                self.tune(last)

    def on_down(self, rc, fail):
        if fail == "login":
            self.link_state = "off"
            if self.from_saved:
                self.creds.erase()
                self.log("login: saved login rejected, erased")
            self.pending = None
            self.from_saved = False
            self.lg_pw = ""
            self.stop()
            self.to_login("LOGIN REJECTED  -  CHECK USERNAME AND PASSWORD")
            return
        self.link_state = "down"
        self.link_fail = fail or "lost"
        delay = (15, 15, 30, 60)[min(self.backoff, 3)] if fail == "nonet" else (3, 6, 12, 30)[min(self.backoff, 3)]
        self.backoff += 1
        self.retry_at = time.time() + delay
        if self.pending and fail == "nonet":
            self.retry_at = None
            self.to_login("CAN'T REACH SIRIUSXM  -  CHECK THE NETWORK, THEN (A) TO RETRY")

    def action(self, act):
        self.full = True
        if act == "fs":
            pygame.display.toggle_fullscreen()
            return
        if self.mode == "login":
            return self.login_action(act)
        if self.overlay == "band":
            return self.band_action(act)
        if self.overlay == "signout":
            if act == "a":
                self.overlay = None
                self.sign_out()
            elif act in ("b", "y"):
                self.overlay = None
            return
        if self.mode == "connecting":
            if act == "a" and self.link_state == "down":
                self.retry_now()
            elif act == "y":
                self.open_band()
            return
        # main
        if act == "up":
            self.select(self.sel - 1)
        elif act == "down":
            self.select(self.sel + 1)
        elif act == "pgup":
            self.select(self.sel - ROWS)
        elif act == "pgdn":
            self.select(self.sel + ROWS)
        elif act == "home":
            self.select(0)
        elif act == "end":
            self.select(len(self.view) - 1)
        elif act in ("left", "right"):
            v = self.player.volume + (5 if act == "right" else -5)
            self.player.set_volume(v)
            self.store.state["volume"] = self.player.volume
            self.store.save()
            self.say("VOLUME  %d" % self.player.volume, 1.2)
        elif act == "a":
            if self.entry:
                self.commit_entry()
            elif self.link_state == "down":
                self.retry_now()
            else:
                self.tune(self.cur())
        elif act == "b":
            if self.entry:
                self.entry = ""
            elif self.play_state != "stopped":
                self.stop()
        elif act == "y":
            self.open_band()
        elif act == "star":
            ch = self.cur()
            if ch:
                add, dele = self.stars()
                if self.is_fav(ch):
                    add.discard(ch.id)
                    if ch.fav:
                        dele.add(ch.id)
                    self.say("REMOVED FROM FAVORITES")
                else:
                    dele.discard(ch.id)
                    add.add(ch.id)
                    self.say("ADDED TO FAVORITES")
                self.store.state["star_add"], self.store.state["star_del"] = sorted(add), sorted(dele)
                self.store.save()
                self.bands[1] = ("FAV", "FAVORITES", sum(1 for c in self.chans if self.is_fav(c)))
                if self.band == "FAV":
                    self.set_band("FAV", ch.id)
        elif act.startswith("digit:"):
            if len(self.entry) < 3:
                self.entry += act[6:]
                self.entry_at = time.time()
        elif act == "quit":
            self.running = False

    def commit_entry(self):
        num = int(self.entry or "0")
        self.entry = ""
        ch = next((c for c in self.chans if c.num == num), None)
        if not ch:
            self.say("NO CHANNEL %d" % num)
            return
        if ch not in self.view:
            self.set_band("ALL", ch.id)
        else:
            self.select(self.view.index(ch), center=True)
        self.tune(ch)

    def retry_now(self):
        saved = self.creds.load() or getattr(self, "_conn", None)
        if saved:
            self.connect(*saved)

    def login_action(self, act):
        if act in ("up", "down"):
            self.lg_field = 1 - self.lg_field
        elif act == "backspace":
            if self.lg_field == 0:
                self.lg_user = self.lg_user[:-1]
            else:
                self.lg_pw = self.lg_pw[:-1]
        elif act.startswith("text:"):
            t = "".join(ch for ch in act[5:] if ch.isprintable())
            if self.lg_field == 0:
                self.lg_user = (self.lg_user + t)[:128]
            else:
                self.lg_pw = (self.lg_pw + t)[:128]
        elif act == "a":
            if self.lg_field == 0 and not self.lg_pw:
                self.lg_field = 1
            elif self.lg_user.strip() and self.lg_pw:
                self.lg_err = None
                self.pending = (self.lg_user.strip(), self.lg_pw)
                self.from_saved = False
                self.log("login: connecting")
                self.connect(*self.pending)
        elif act == "y":
            self.lg_field = 1 - self.lg_field
        elif act == "b":
            self.running = False

    def sign_out(self):
        self.stop()
        self.link.stop()
        self.creds.erase()
        self.link_state = "off"
        self.lg_pw = ""
        self.log("signed out")
        self.to_login()

    def open_band(self):
        items = [("band", k, lab, n) for (k, lab, n) in self.bands]
        items += [("sep",), ("act", "signout", "SIGN OUT", None), ("act", "quit", "QUIT ORBITER", None)]
        self.ov_items = items
        self.ov_sel = next((i for i, it in enumerate(items) if it[0] == "band" and it[1] == self.band), 0)
        self.overlay = "band"

    def band_action(self, act):
        n = len(self.ov_items)
        if act in ("up", "down"):
            step = -1 if act == "up" else 1
            i = self.ov_sel
            for _ in range(n):
                i = (i + step) % n
                if self.ov_items[i][0] != "sep":
                    break
            self.ov_sel = i
        elif act == "a":
            it = self.ov_items[self.ov_sel]
            self.overlay = None
            if it[0] == "band":
                cur = self.tuned.id if self.tuned else (self.cur().id if self.cur() else None)
                self.set_band(it[1], cur)
            elif it[1] == "signout":
                self.overlay = "signout"
            elif it[1] == "quit":
                self.running = False
        elif act in ("b", "y"):
            self.overlay = None

    def pygame_event(self, e):
        self.full = True  # a key, a focus change or the window being uncovered: send the whole frame
        if e.type == pygame.QUIT:
            self.running = False
        elif e.type == pygame.TEXTINPUT:
            if self.mode == "login":
                self.action("text:" + e.text)
        elif e.type == pygame.KEYDOWN:
            k = e.key
            act = {pygame.K_UP: "up", pygame.K_DOWN: "down", pygame.K_LEFT: "left", pygame.K_RIGHT: "right",
                   pygame.K_RETURN: "a", pygame.K_KP_ENTER: "a", pygame.K_ESCAPE: "b", pygame.K_TAB: "y",
                   pygame.K_PAGEUP: "pgup", pygame.K_PAGEDOWN: "pgdn", pygame.K_HOME: "home", pygame.K_END: "end",
                   pygame.K_F11: "fs", pygame.K_BACKSPACE: "backspace"}.get(k)
            if act is None and e.scancode == 155 and not self.xkeys:
                act = "b"  # the keypad's B (Cancel) when the X listener is not running
            if act is None and self.mode != "login" and self.overlay is None:
                if pygame.K_0 <= k <= pygame.K_9:
                    act = "digit:" + chr(k)
                elif k == pygame.K_s:
                    act = "star"
                elif k == pygame.K_q:
                    act = "quit"
            if act:
                self.action(act)

    # ------------------------------------------------------------------ tick
    def publish_now(self, final=False):
        """What is playing, for the user's other apps (Deckhand shows it): ~/.local/state/orbiter/now.json, 0600.
        The channel and the track only; nothing about the login."""
        if final:
            d = {"v": 1, "running": False}
        else:
            d = {"v": 1, "running": True, "state": self.play_state, "link": self.link_state}
            ch = self.tuned
            if ch:
                e = self.np.get(ch.id)
                info = e["d"] if e and isinstance(e.get("d"), dict) else {}
                d.update({"num": ch.num, "name": ch.name, "artist": (info.get("artist") or "").strip(),
                          "title": (info.get("title") or "").strip()})
        key = json.dumps(d, sort_keys=True)
        if key == getattr(self, "_now_last", None):
            return
        self._now_last = key
        d["t"] = int(time.time())
        try:
            B.write_private(os.path.join(self.paths.state, "now.json"), json.dumps(d))
        except OSError:
            pass

    def update(self, dt):
        now = time.time()
        if now - getattr(self, "_now_t", 0.0) >= 1.0:
            self._now_t = now
            self.publish_now()
        if self.toast and now > self.toast[1]:
            self.toast = None
            self.full = True
        if self.entry and now - self.entry_at > 1.6:
            self.commit_entry()
        if self.link_state == "down" and self.retry_at and now >= self.retry_at:
            self.retry_at = None
            self.full = True
            self.retry_now()
        if self.retune_at and now >= self.retune_at and self.tuned and self.link_state == "up":
            self.retune_at = None
            self.full = True
            self.retries += 1
            if self.retries > 6:
                self.say("NO AUDIO FROM CH %d" % self.tuned.num, 3)
                self.stop()
            else:
                self.player.tune(self.link.url(self.tuned.id), self.tuned.id)
                self.play_state = "tuning"
        if self.mode == "main" and self.link_state == "up":
            ch = self.cur()
            if ch and now - self.dwell_at > 0.6:
                self.want_np(ch.id)
            if self.tuned:
                e = self.np.get(self.tuned.id)
                if not e or now - e["t"] > 15:
                    self.want_np(self.tuned.id, force=True)
        playing = self.play_state == "playing"
        db = self.player.level if playing else -90.0
        pk = self.player.peak if playing else -90.0
        lv = clamp((db + 46) / 40.0, 0.0, 1.0)
        pkv = clamp((pk + 36) / 34.0, 0.0, 1.0)
        for i in range(NBARS):
            tilt = 1.0 - 0.42 * (i / (NBARS - 1))
            wob = math.sin(now * (1.9 + i * 0.27) + self.vph[i]) * math.sin(now * (0.7 + i * 0.13) + self.vph[i] * 0.6)
            target = lv * tilt * (0.42 + 0.58 * abs(wob)) * (0.82 + 0.36 * pkv)
            target = clamp(target + random.uniform(-0.05, 0.05) * lv, 0.0, 1.0)
            cur = self.vb[i]
            cur += (target - cur) * (0.6 if target > cur else 0.16)
            self.vb[i] = cur
            if cur >= self.vp[i]:
                self.vp[i] = cur
                self.vhold[i] = 0.55
            else:
                self.vhold[i] -= dt
                if self.vhold[i] <= 0:
                    self.vp[i] = max(0.0, self.vp[i] - dt * 0.7)
        if playing:
            self.grid_phase = (self.grid_phase + dt * 0.9) % 9

    # ------------------------------------------------------------------ drawing: shared
    def backdrop(self, deep=False):
        """The night-sky background. deep=True gives the 32-bit original to draw on; the default is a copy in
        the screen's own pixel format (the kit's screen is 16-bit), which is much cheaper to put up each frame."""
        b = self.static.get("backdrop32")
        if b is None:
            b = pygame.Surface((L.W, L.H), 0, 32)
            for y in range(L.H):
                f = y / L.H
                b.fill(tuple(int(C["bg0"][i] + (C["bg1"][i] - C["bg0"][i]) * f) for i in range(3)), (0, y, L.W, 1))
            L.starfield(b, (0, 0, L.W, L.H), 260)
            if self.mask is not None:
                b.blit(self.mask, (0, 0), special_flags=pygame.BLEND_RGB_MULT)
            self.static["backdrop32"] = b
            self.static["backdrop"] = b.convert(self.screen)
        return b if deep else self.static["backdrop"]

    def chrome(self):
        """The main screen's unchanging parts, drawn once: frames, labels, footer, scanlines."""
        ch = self.static.get("chrome")
        if ch is not None:
            return ch
        ch = self.backdrop(deep=True).copy()
        pygame.draw.line(ch, C["edge"], (0, HEAD_H - 1), (L.W, HEAD_H - 1))
        word = L.glowing(L.text("ORBITER", 30, C["amber"], spacing=6), pad=8, scale=3, amount=0.32)
        ch.blit(word[0], (64 - word[1], 10 - word[1]), special_flags=pygame.BLEND_RGB_ADD)
        ch.blit(L.text("SATELLITE RADIO  ·  SIRIUSXM", 13, C["muted"], spacing=3), (64 + 230, 22))
        L.panel(ch, LIST)
        L.panel(ch, RIGHT)
        head = L.text("CHANNELS", 15, C["amber"], spacing=3)
        ch.blit(head, (LIST.left + 16, LIST.top + 14))
        self.static["band_x"] = LIST.left + 16 + head.get_width() + 12
        L.button_glyph(ch, (LIST.right - 70, LIST.top + 24), "Y", r=11)
        ch.blit(L.text("BAND", 13, C["amber"], spacing=2), (LIST.right - 54, LIST.top + 17))
        ch.blit(self.footer(), (0, FOOT_Y))
        if self.mask is not None:
            ch.blit(self.mask, (0, 0), special_flags=pygame.BLEND_RGB_MULT)
        ch = self.static["chrome"] = ch.convert(self.screen)
        return ch

    def draw_header(self, now):
        s = self.screen
        L.orbit_icon(s, (36, HEAD_H // 2), 11, t=now)
        # clock: HH:MM in small seven segments, the colon blinking
        hh, mm = time.strftime("%H"), time.strftime("%M")
        sh_ = self.c(("clk", hh), lambda: L.seg_number(hh, 15, 28, 5, C["vfd"], C["ghost"], thick=4, glow=False)[0])
        sm_ = self.c(("clk", mm), lambda: L.seg_number(mm, 15, 28, 5, C["vfd"], C["ghost"], thick=4, glow=False)[0])
        cx = L.W - 18 - sm_.get_width() - 12 - sh_.get_width()
        s.blit(sh_, (cx, 14))
        s.blit(sm_, (cx + sh_.get_width() + 12, 14))
        colon = C["vfd"] if int(now * 2) % 2 == 0 else C["ghost"]
        ccx = cx + sh_.get_width() + 4
        pygame.draw.rect(s, colon, (ccx, 21, 4, 4))
        pygame.draw.rect(s, colon, (ccx - 2, 33, 4, 4))
        # live pill
        st = self.link_state
        if st != "up":
            label, col = ("ACQ" if st == "connecting" else "NO SIG"), (C["amber"] if st == "connecting" else C["red"])
        elif self.play_state == "playing":
            label, col = "LIVE", C["magenta"]
        elif self.play_state in ("tuning", "buffering", "lost"):
            label, col = "TUNE", C["amber"]
        else:
            label, col = "STBY", C["muted"]
        t = self.c(("pill", label), lambda: L.text(label, 15, col, spacing=2))
        pw = t.get_width() + 46
        px = cx - 22 - pw
        pygame.draw.rect(s, col, (px, 15, pw, 28), 2, border_radius=14)
        pulse = 0.5 + 0.5 * math.sin(now * 5) if label in ("LIVE", "ACQ", "TUNE") else 1.0
        dot = tuple(int(v * (0.35 + 0.65 * pulse)) for v in col)
        pygame.draw.circle(s, dot, (px + 18, 29), 6)
        s.blit(t, (px + 32, 29 - t.get_height() // 2))
        # signal bars and link text
        lit = {"up": 4, "connecting": 1 + int(now * 3) % 3}.get(st, 0)
        L.signal_bars(s, (px - 44, 15), lit)
        if st == "up":
            q = {"64": "64K", "128": "128K"}.get(self.link.quality, "256K")
            msg, mc = "LINK UP  ·  " + q, C["muted"]
        elif st == "connecting":
            msg, mc = "ACQUIRING SIGNAL", C["amber"]
        elif st == "down":
            left = max(0, int((self.retry_at or now) - now))
            msg, mc = ("NO SIGNAL  ·  RETRY %ds" % left) if self.retry_at else "NO SIGNAL", C["red"]
        else:
            msg, mc = "OFFLINE", C["muted"]
        t = self.c(("linkmsg", msg), lambda: L.text(msg, 13, mc, spacing=2))
        s.blit(t, (px - 56 - t.get_width(), 23))

    # ------------------------------------------------------------------ drawing: main
    def draw_list(self, now):
        s = self.screen
        n = len(self.view)
        short = "ALL" if self.band == "ALL" else self.band_label()
        bl = self.c(("lband", self.band, n), lambda: L.fit("%s  ·  %d" % (short, n), 13, C["muted"], 200, bold=False))
        s.blit(bl, (self.static["band_x"], LIST.top + 16))
        if not self.view:
            t = self.c(("empty", self.band), lambda: L.text("NO CHANNELS IN THIS BAND", 16, C["muted"], spacing=2))
            s.blit(t, (LIST.left + 24, ROWS_Y0 + 20))
            return
        tuned_id = self.tuned.id if self.tuned else None
        add, dele = self.stars()
        for r in range(ROWS):
            i = self.top + r
            if i >= n:
                break
            ch = self.view[i]
            y = ROWS_Y0 + r * ROW_H
            selected = i == self.sel
            if selected:
                rr = pygame.Rect(LIST.left + 8, y, LIST.width - 30, ROW_H - 6)
                pygame.draw.rect(s, C["glass2"], rr, border_radius=4)
                pygame.draw.rect(s, C["vfd2"], rr, 1, border_radius=4)
                pygame.draw.rect(s, C["amber"], (rr.left, rr.top + 6, 4, rr.height - 12))
            numc = C["vfd"] if (selected or ch.id == tuned_id) else C["vfd2"]
            num = self.c(("num", ch.num, numc), lambda: L.text(str(ch.num).rjust(3), 24, numc))
            s.blit(num, (LIST.left + 20, y + 8))
            namec = C["text"] if selected else (C["vfd"] if ch.id == tuned_id else (170, 192, 196))
            name = self.c(("nm", ch.id, namec), lambda: L.fit(ch.name, 22, namec, 268, bold=selected or ch.id == tuned_id))
            s.blit(name, (LIST.left + 84, y + 10))
            ix = LIST.right - 40
            if ch.id == tuned_id and self.play_state in ("playing", "buffering", "tuning"):
                for k in range(3):
                    h = 6 + int(12 * abs(math.sin(now * (4 + k * 1.7) + k))) if self.play_state == "playing" else 6
                    pygame.draw.rect(s, C["magenta"], (ix - 6 + k * 6, y + 30 - h, 4, h))
            elif (ch.fav or ch.id in add) and ch.id not in dele:
                pygame.draw.polygon(s, C["amber"], L.star_points(ix, y + 21, 8))
        # scrollbar
        if n > ROWS:
            tx = LIST.right - 12
            ty0, ty1 = ROWS_Y0, ROWS_Y0 + ROWS * ROW_H - 6
            pygame.draw.line(s, C["ghost"], (tx, ty0), (tx, ty1), 3)
            th = max(24, int((ty1 - ty0) * ROWS / n))
            ty = ty0 + int((ty1 - ty0 - th) * (self.top / max(1, n - ROWS)))
            pygame.draw.line(s, C["vfd2"], (tx, ty), (tx, ty + th), 3)

    def draw_tuner(self, now):
        s = self.screen
        ch = self.cur()
        x0 = RIGHT.left + 22
        same = bool(ch and self.tuned and ch.id == self.tuned.id)
        label = "TUNED" if same else "SELECTED"
        if self.entry:
            label = "DIRECT ENTRY"
        lab = self.c(("tlab", label), lambda: L.text(label, 15, C["amber"], spacing=3))
        s.blit(lab, (x0, RIGHT.top + 14))
        if not ch and not self.entry:
            return
        # digits
        if self.entry:
            digits = self.entry.rjust(3, "-") if int(now * 4) % 2 else self.entry.rjust(3, " ")
        elif same and now < self.flicker_until and int(now * 24) % 2 == 0:
            digits = "888"
        else:
            digits = str(ch.num).rjust(3)
        dg = self.c(("digits", digits), lambda: self._digits(digits))
        s.blit(dg[0], (x0 - dg[1], RIGHT.top + 40 - dg[1]), special_flags=pygame.BLEND_RGB_ADD)
        if not ch:
            return
        # category, tags, description
        rx = RIGHT.left + 340
        cat = self.c(("cat", ch.cat), lambda: L.fit(ch.cat.upper(), 21, C["amber"], RIGHT.right - rx - 20, spacing=2))
        s.blit(cat, (rx, RIGHT.top + 44))
        tags = ["MUSIC" if ch.music else "TALK"]
        if ch.mature:
            tags.append("EXPLICIT")
        if self.is_fav(ch):
            tags.append("FAVORITE")
        tx = rx
        for tg in tags:
            col = C["red"] if tg == "EXPLICIT" else (C["amber"] if tg == "FAVORITE" else C["vfd2"])
            t = self.c(("tag", tg), lambda: L.text(tg, 12, col, spacing=2))
            pygame.draw.rect(s, col, (tx, RIGHT.top + 78, t.get_width() + 14, 22), 1, border_radius=3)
            s.blit(t, (tx + 7, RIGHT.top + 81))
            tx += t.get_width() + 22
        desc = self.c(("desc", ch.id), lambda: L.wrap(ch.desc, 17, C["muted"], RIGHT.right - rx - 20, lines=3))
        for k, t in enumerate(desc):
            s.blit(t, (rx, RIGHT.top + 112 + k * 23))
        # name, dot matrix
        nm = self.c(("dot", ch.id), lambda: self._dotname(ch.name))
        s.blit(nm[0], (x0 - nm[1], RIGHT.top + 192 - nm[1]), special_flags=pygame.BLEND_RGB_ADD)
        y = RIGHT.top + 246
        for xx in range(x0, RIGHT.right - 20, 12):
            pygame.draw.line(s, C["ghost"], (xx, y), (xx + 6, y), 2)
        self.draw_onair(ch, same, now, RIGHT.top + 258)

    def _digits(self, digits):
        surf, lit = L.seg_number(digits, 84, 136, 16, C["vfd"], C["ghost"], thick=14, slant=7)
        pad = 14
        out = pygame.Surface((surf.get_width() + 2 * pad, surf.get_height() + 2 * pad), 0, 32)
        out.fill((0, 0, 0))
        g = L.bloom(_padded(lit, pad), 5)
        out.blit(g, (0, 0), special_flags=pygame.BLEND_RGB_ADD)
        out.blit(surf, (pad, pad))
        L.bake_rows(out, RIGHT.top + 40 - pad)
        return out, pad

    def _dotname(self, name):
        surf, lit = L.dot_text(name, 6, C["vfd"], (8, 26, 28), maxw=RIGHT.width - 44)
        pad = 10
        out = pygame.Surface((surf.get_width() + 2 * pad, surf.get_height() + 2 * pad), 0, 32)
        out.fill((0, 0, 0))
        g = L.bloom(_padded(lit, pad), 4)
        out.blit(g, (0, 0), special_flags=pygame.BLEND_RGB_ADD)
        out.blit(surf, (pad, pad))
        L.bake_rows(out, RIGHT.top + 192 - pad)
        return out, pad

    def draw_onair(self, ch, same, now, y):
        s = self.screen
        x0 = RIGHT.left + 22
        maxw = RIGHT.width - 44
        lab = "ON AIR" if same else "ON AIR  ·  CH %d" % ch.num
        t = self.c(("oalab", lab), lambda: L.text(lab, 15, C["amber"], spacing=3))
        s.blit(t, (x0, y))
        e = self.np.get(ch.id)
        d = e["d"] if e else None
        if d and isinstance(d, dict):
            at = d.get("played_at_ms")
            if isinstance(at, (int, float)):
                el = now - at / 1000.0
                if 0 <= el < 6 * 3600:
                    et = L.text(fmt_elapsed(el), 18, C["vfd2"])
                    s.blit(et, (RIGHT.right - 22 - et.get_width(), y - 2))
                    pygame.draw.polygon(s, C["vfd2"], [(RIGHT.right - 34 - et.get_width(), y + 1), (RIGHT.right - 34 - et.get_width(), y + 15), (RIGHT.right - 24 - et.get_width(), y + 8)])
            artist = (d.get("artist") or "").strip()
            title = (d.get("title") or "").strip()
            album = (d.get("album") or "").strip()
            a = self.c(("art", ch.id, artist), lambda: L.fit(artist or "-", 32, C["text"], maxw))
            s.blit(a, (x0, y + 24))
            b = self.c(("ttl", ch.id, title), lambda: L.fit(title or "-", 26, C["vfd"], maxw))
            s.blit(b, (x0, y + 64))
            if album:
                c = self.c(("alb", ch.id, album), lambda: L.fit(album, 18, C["muted"], maxw, bold=False))
                s.blit(c, (x0, y + 100))
        else:
            if self.link_state != "up":
                msg = "WAITING FOR SIGNAL"
            elif e is None or ch.id in self.np_want:
                msg = "RECEIVING DATA" + "." * (1 + int(now * 3) % 3)
            else:
                msg = "NO TRACK DATA ON THIS CHANNEL"
            t = self.c(("oamsg", msg), lambda: L.text(msg, 18, C["muted"], spacing=2))
            s.blit(t, (x0, y + 40))

    def vis_parts(self):
        """The meter's segments, drawn once: every bar unlit, and one bar fully lit to cut from."""
        v = self.static.get("vis")
        if v is None:
            pitch = VIS.width / NBARS
            bw = int(pitch * 0.68)
            sh = (VIS.height - 4) / SEGS
            segh = max(3, int(sh) - 2)
            ys = [int(VIS.bottom - (j + 1) * sh) - VIS.top for j in range(SEGS)]
            xs = [int(i * pitch + (pitch - bw) / 2) for i in range(NBARS)]
            ghost = pygame.Surface(VIS.size, 0, 32)
            lit = pygame.Surface((bw, VIS.height), 0, 32)
            for j, y in enumerate(ys):
                for x in xs:
                    pygame.draw.rect(ghost, C["ghost"], (x, y, bw, segh))
                col = C["vfd"] if j < 7 else (C["amber"] if j < 10 else C["magenta"])
                pygame.draw.rect(lit, col, (0, y, bw, segh))
            ghost.set_colorkey((0, 0, 0))
            lit.set_colorkey((0, 0, 0))
            v = self.static["vis"] = (ghost.convert(self.screen), lit.convert(self.screen), xs, ys, bw, segh, sh)
            v[0].set_colorkey((0, 0, 0))
            v[1].set_colorkey((0, 0, 0))
        return v

    def draw_vis(self, now):
        s = self.screen
        L.grid_floor(s, VIS, self.grid_phase)
        ghost, lit, xs, ys, bw, segh, sh = self.vis_parts()
        s.blit(ghost, VIS.topleft)
        standby = self.play_state != "playing"
        sweep = int((now * 9) % (NBARS + 8)) - 4
        for i in range(NBARS):
            x = VIS.left + xs[i]
            on = int(round(self.vb[i] * SEGS))
            if on > 0:
                top = ys[on - 1]
                s.blit(lit, (x, VIS.top + top), (0, top, bw, VIS.height - top))
            elif standby and abs(i - sweep) <= 1:
                pygame.draw.rect(s, C["amber2"], (x, VIS.top + ys[0], bw, segh))
            pk = int(round(self.vp[i] * SEGS))
            if pk > on and pk > 0:
                pygame.draw.rect(s, C["magenta"], (x, int(VIS.bottom - pk * sh), bw, 3))

    def draw_status(self, now):
        s = self.screen
        y = RIGHT.bottom - 50
        x0 = RIGHT.left + 22
        ps = self.play_state
        if self.tuned:
            who = "CH %d  ·  %s" % (self.tuned.num, B.ascii_upper(self.tuned.name))
        else:
            who = ""
        if self.link_state == "down" and ps != "playing":
            msg, col = "SIGNAL LOST  ·  RECONNECTING", C["red"]
        elif ps == "playing":
            msg, col = "RECEIVING  " + who, C["vfd"]
        elif ps == "buffering":
            msg, col = "BUFFERING  " + who, C["amber"]
        elif ps == "tuning":
            msg, col = "TUNING  " + who, C["amber"]
        elif ps == "lost":
            msg, col = "AUDIO DROPPED  ·  RETUNING  " + who, C["red"]
        else:
            msg, col = "STANDBY  ·  PRESS A TO TUNE IN", C["muted"]
        if ps == "playing":
            pygame.draw.polygon(s, col, [(x0, y + 6), (x0, y + 24), (x0 + 14, y + 15)])
        elif ps in ("tuning", "buffering"):
            a = now * 6
            for k in range(8):
                c = tuple(int(v * (0.25 + 0.75 * (((k - a) % 8) / 8))) for v in col)
                pygame.draw.circle(s, c, (int(x0 + 7 + 7 * math.cos(k * math.pi / 4)), int(y + 15 + 7 * math.sin(k * math.pi / 4))), 2)
        else:
            pygame.draw.rect(s, col, (x0 + 1, y + 8, 13, 13))
        t = self.c(("stat", msg), lambda: L.fit(msg, 16, col, 430, spacing=1))
        s.blit(t, (x0 + 24, y + 7))
        vx = RIGHT.right - 22 - 20 * 12 - 50
        vt = self.c(("vol",), lambda: L.text("VOL", 14, C["amber"], spacing=2))
        s.blit(vt, (vx, y + 9))
        L.gauge(s, (vx + 44, y + 6), self.player.volume / 100.0, segs=20, sw=9, sh=18, gap=3)
        nv = self.c(("voln", self.player.volume), lambda: L.text(str(self.player.volume).rjust(3), 16, C["vfd"]))
        s.blit(nv, (RIGHT.right - 22 - nv.get_width(), y + 7))

    def footer(self):
        def make():
            f = pygame.Surface((L.W, L.H - FOOT_Y), pygame.SRCALPHA, 32)
            cy = (L.H - FOOT_Y) // 2
            x = 22
            items = [("dv", "BROWSE"), ("A", "TUNE"), ("B", "STOP"), ("dh", "VOLUME"), ("Y", "BAND"), ("k", "0-9  CHANNEL"), ("k", "S  STAR"), ("k", "Q  QUIT")]
            for kind, lab in items:
                if kind in ("dv", "dh"):
                    L.dpad_glyph(f, (x + 12, cy), 12, axis="v" if kind == "dv" else "h")
                    x += 30
                elif kind == "k":
                    pass
                else:
                    L.button_glyph(f, (x + 12, cy), kind, r=12)
                    x += 30
                t = L.text(lab, 14, C["amber"] if kind != "k" else C["muted"], spacing=2)
                f.blit(t, (x, cy - t.get_height() // 2))
                x += t.get_width() + 26
            return f
        return make()

    def draw_toast(self):
        if self.toast:
            msg = self.toast[0]
            t = self.c(("toast", msg), lambda: L.text(msg, 18, C["text"], spacing=2))
            r = t.get_rect(center=(L.W // 2, FOOT_Y - 30))
            box = r.inflate(36, 18)
            pygame.draw.rect(self.screen, (10, 18, 28), box, border_radius=8)
            pygame.draw.rect(self.screen, C["vfd2"], box, 1, border_radius=8)
            self.screen.blit(t, r)

    def draw_main(self, now):
        self.screen.blit(self.chrome(), (0, 0))
        self.draw_header(now)
        self.draw_list(now)
        self.draw_tuner(now)
        self.draw_vis(now)
        self.draw_status(now)

    # ------------------------------------------------------------------ drawing: other screens
    def draw_floor_scene(self, now):
        s = self.screen
        s.blit(self.backdrop(), (0, 0))
        L.grid_floor(s, (0, 470, L.W, 250), (now * 0.6) % 9)
        pygame.draw.line(s, C["magenta"], (0, 470), (L.W, 470), 1)

    def draw_login(self, now):
        s = self.screen
        self.draw_floor_scene(now)
        box = pygame.Rect(260, 70, 760, 470)
        pygame.draw.rect(s, C["glass"], box, border_radius=10)
        L.panel(s, box)
        L.orbit_icon(s, (box.left + 70, box.top + 66), 18, t=now)
        word = self.c(("bigword",), lambda: L.glowing(L.text("ORBITER", 46, C["amber"], spacing=10), pad=10, scale=3, amount=0.38))
        s.blit(word[0], (box.left + 118 - word[1], box.top + 38 - word[1]), special_flags=pygame.BLEND_RGB_ADD)
        sub = self.c(("lsub",), lambda: L.text("SATELLITE RADIO RECEIVER", 15, C["muted"], spacing=4))
        s.blit(sub, (box.left + 122, box.top + 100))
        info = self.c(("linfo",), lambda: L.text("Sign in with your SiriusXM account", 19, C["text"], bold=False))
        s.blit(info, (box.left + 48, box.top + 146))
        for k, (lab, val) in enumerate((("USERNAME / EMAIL", self.lg_user), ("PASSWORD", self.lg_pw))):
            fy = box.top + 190 + k * 92
            focus = self.lg_field == k
            t = self.c(("flab", lab, focus), lambda: L.text(lab, 14, C["amber"] if focus else C["amber2"], spacing=3))
            s.blit(t, (box.left + 48, fy))
            fr = pygame.Rect(box.left + 48, fy + 22, box.width - 96, 48)
            pygame.draw.rect(s, (4, 10, 16), fr, border_radius=6)
            pygame.draw.rect(s, C["vfd"] if focus else C["edge"], fr, 2 if focus else 1, border_radius=6)
            tx = fr.left + 14
            if k == 0:
                shown = L.fit(val, 22, C["text"], fr.width - 40, bold=False) if val else None
                if shown:
                    s.blit(shown, (tx, fr.top + 11))
                    tx += shown.get_width()
            else:
                n = min(len(val), 34)
                for j in range(n):
                    pygame.draw.circle(s, C["vfd"], (tx + 8 + j * 17, fr.centery), 5)
                tx += n * 17 + 4
            if focus and int(now * 2) % 2 == 0:
                pygame.draw.rect(s, C["vfd"], (tx + 3, fr.top + 11, 3, 26))
        if self.lg_err:
            e = self.c(("lerr", self.lg_err), lambda: L.fit(self.lg_err, 16, C["red"], box.width - 96, spacing=1))
            s.blit(e, (box.left + 48, box.top + 378))
        hx = box.left + 48
        hy = box.top + 418
        L.dpad_glyph(s, (hx + 12, hy + 10), 11)
        t = self.c(("lh1",), lambda: L.text("FIELD", 13, C["amber"], spacing=2))
        s.blit(t, (hx + 30, hy + 3))
        L.button_glyph(s, (hx + 132, hy + 10), "A", r=11)
        t = self.c(("lh2",), lambda: L.text("CONNECT", 13, C["amber"], spacing=2))
        s.blit(t, (hx + 150, hy + 3))
        L.button_glyph(s, (hx + 276, hy + 10), "B", r=11)
        t = self.c(("lh3",), lambda: L.text("QUIT", 13, C["amber"], spacing=2))
        s.blit(t, (hx + 294, hy + 3))
        t = self.c(("lh4",), lambda: L.text("TYPE ON THE KEYBOARD", 13, C["muted"], spacing=2))
        s.blit(t, (box.right - 48 - t.get_width(), hy + 3))
        note = self.c(("lnote",), lambda: L.text("Your login is saved on this kit only, readable only by you. Orbiter plays live; it never records.", 14, C["muted"], bold=False))
        s.blit(note, note.get_rect(center=(L.W // 2, box.bottom + 26)))

    def draw_connecting(self, now):
        s = self.screen
        self.draw_floor_scene(now)
        L.orbit_icon(s, (360, 300), 70, t=now)
        for k in range(4):
            rad = 24 + ((now * 46 + k * 36) % 144)
            a = clamp(1 - rad / 170, 0, 1)
            if a < 0.12:
                continue
            col = tuple(int(v * a) for v in C["vfd2"])
            pygame.draw.arc(s, col, (440 - rad, 250 - rad, 2 * rad, 2 * rad), 0.25, 1.15, 2)
        x = 620
        title = "ACQUIRING SIGNAL" if self.link_state != "down" else "NO SIGNAL"
        t = self.c(("ctitle", title), lambda: L.glowing(L.text(title, 34, C["amber"] if self.link_state != "down" else C["red"], spacing=5), pad=10, scale=3, amount=0.35))
        s.blit(t[0], (x - t[1], 150 - t[1]), special_flags=pygame.BLEND_RGB_ADD)
        order = ["reach", "login", "config", "channels"]
        names = {"reach": "REACHING SIRIUSXM", "login": "SIGNING IN", "config": "OPENING THE SATELLITE LINK", "channels": "LOADING CHANNELS"}
        cur = self.link_stage or "reach"
        stage_i = order.index(cur) if cur in order else 0
        if self.link_state == "connecting" and cur == "config" and self.link.ready is False:
            stage_i = 2
        for k, key in enumerate(order):
            y = 226 + k * 48
            if self.link_state == "down" and k == stage_i:
                mark, col = "x", C["red"]
            elif k < stage_i:
                mark, col = "ok", C["vfd"]
            elif k == stage_i:
                mark, col = "go", C["amber"]
            else:
                mark, col = "", C["ghost"]
            if mark == "ok":
                pygame.draw.lines(s, col, False, [(x + 2, y + 12), (x + 9, y + 19), (x + 22, y + 4)], 3)
            elif mark == "go":
                a = now * 6
                for j in range(8):
                    cc = tuple(int(v * (0.25 + 0.75 * (((j - a) % 8) / 8))) for v in col)
                    pygame.draw.circle(s, cc, (int(x + 12 + 8 * math.cos(j * math.pi / 4)), int(y + 12 + 8 * math.sin(j * math.pi / 4))), 2)
            elif mark == "x":
                pygame.draw.line(s, col, (x + 4, y + 4), (x + 20, y + 20), 3)
                pygame.draw.line(s, col, (x + 20, y + 4), (x + 4, y + 20), 3)
            else:
                pygame.draw.circle(s, col, (x + 12, y + 12), 4)
            lab = self.c(("cst", key, mark), lambda: L.text(names[key], 19, col if mark else C["muted"], spacing=2))
            s.blit(lab, (x + 40, y + 2))
        if self.link_state == "down":
            left = max(0, int((self.retry_at or now) - now))
            msg = "CAN'T REACH SIRIUSXM  ·  RETRYING IN %ds" % left if self.retry_at else "CAN'T REACH SIRIUSXM"
            t = self.c(("cerr", msg), lambda: L.text(msg, 16, C["red"], spacing=2))
            s.blit(t, (x, 430))
            L.button_glyph(s, (x + 12, 480), "A", r=12)
            t = self.c(("cretry",), lambda: L.text("RETRY NOW", 14, C["amber"], spacing=2))
            s.blit(t, (x + 32, 473))
        L.button_glyph(s, (x + 190 if self.link_state == "down" else x + 12, 480), "Y", r=12)
        t = self.c(("cmenu",), lambda: L.text("MENU", 14, C["amber"], spacing=2))
        s.blit(t, ((x + 210 if self.link_state == "down" else x + 32), 473))

    def draw_overlay(self, now):
        s = self.screen
        shade = self.c(("shade",), lambda: _shade())
        s.blit(shade, (0, 0))
        if self.overlay == "band":
            items = self.ov_items
            vis = 12
            box = pygame.Rect(L.W // 2 - 300, 74, 600, 74 + vis * 40)
            pygame.draw.rect(s, C["glass"], box, border_radius=8)
            L.panel(s, box)
            t = self.c(("ovt",), lambda: L.text("SELECT BAND", 18, C["amber"], spacing=4))
            s.blit(t, (box.left + 24, box.top + 18))
            top = clamp(self.ov_sel - vis // 2, 0, max(0, len(items) - vis))
            for r in range(vis):
                i = top + r
                if i >= len(items):
                    break
                it = items[i]
                y = box.top + 60 + r * 40
                if it[0] == "sep":
                    pygame.draw.line(s, C["edge"], (box.left + 24, y + 19), (box.right - 24, y + 19))
                    continue
                sel = i == self.ov_sel
                if sel:
                    rr = pygame.Rect(box.left + 14, y + 2, box.width - 28, 36)
                    pygame.draw.rect(s, C["glass2"], rr, border_radius=4)
                    pygame.draw.rect(s, C["vfd2"], rr, 1, border_radius=4)
                    pygame.draw.rect(s, C["amber"], (rr.left, rr.top + 6, 4, rr.height - 12))
                lx = box.left + 32
                if it[0] == "band" and it[1] == "FAV":
                    pygame.draw.polygon(s, C["amber"], L.star_points(lx + 8, y + 20, 8))
                    lx += 24
                col = C["red"] if it[0] == "act" else (C["text"] if sel else (176, 196, 200))
                lab = self.c(("ovi", it[2], sel), lambda: L.fit(it[2], 19, col, 400, bold=sel))
                s.blit(lab, (lx, y + 9))
                if it[0] == "band":
                    cnt = self.c(("ovc", it[3]), lambda: L.text(str(it[3]), 17, C["vfd2"]))
                    s.blit(cnt, (box.right - 32 - cnt.get_width(), y + 10))
                    if it[1] == self.band:
                        pygame.draw.circle(s, C["vfd"], (box.right - 50 - cnt.get_width(), y + 20), 4)
        elif self.overlay == "signout":
            box = pygame.Rect(L.W // 2 - 280, 230, 560, 220)
            pygame.draw.rect(s, C["glass"], box, border_radius=8)
            L.panel(s, box, accent=C["red"])
            t = self.c(("sot",), lambda: L.text("SIGN OUT?", 24, C["red"], spacing=4))
            s.blit(t, (box.left + 32, box.top + 28))
            for k, line in enumerate(("Your saved SiriusXM login will be erased", "from this kit. Playback stops.")):
                t = self.c(("sol", k), lambda: L.text(line, 18, C["text"], bold=False))
                s.blit(t, (box.left + 32, box.top + 82 + k * 28))
            L.button_glyph(s, (box.left + 44, box.bottom - 40), "A", r=13)
            t = self.c(("soy",), lambda: L.text("YES, SIGN OUT", 15, C["amber"], spacing=2))
            s.blit(t, (box.left + 64, box.bottom - 49))
            L.button_glyph(s, (box.left + 290, box.bottom - 40), "B", r=13)
            t = self.c(("son",), lambda: L.text("CANCEL", 15, C["amber"], spacing=2))
            s.blit(t, (box.left + 310, box.bottom - 49))

    def draw(self, now):
        if self.mode == "login":
            self.draw_login(now)
        elif self.mode == "connecting" or (self.mode == "boot"):
            self.draw_connecting(now)
        else:
            self.draw_main(now)
            self.draw_toast()
        if self.overlay:
            self.draw_overlay(now)
        if self.full or self.mode != "main" or self.overlay or self.entry or now < self.flicker_until + 0.1:
            if self.canvas:
                pygame.display.get_surface().blit(self.screen, (0, 0))
            pygame.display.flip()
            self.full = False
        else:
            rects = self.moving_rects()
            if self.canvas:
                d = pygame.display.get_surface()
                for r in rects:
                    d.blit(self.screen, r, r)
            pygame.display.update(rects)
        if self.shot_req:
            self.shot_req = False
            self.shot_n += 1
            d = os.environ.get("ORBITER_SHOT_DIR")
            pygame.image.save(self.screen, os.path.join(d, "shot-%02d.png" % self.shot_n))

    def moving_rects(self):
        """What changes on the main screen between events: about a fifth of it."""
        rects = [VIS.inflate(6, 6), pygame.Rect(560, 0, L.W - 560, HEAD_H), pygame.Rect(10, 4, 54, 50),
                 pygame.Rect(RIGHT.right - 220, RIGHT.top + 250, 210, 32), pygame.Rect(RIGHT.left + 20, RIGHT.top + 294, 440, 30),
                 pygame.Rect(RIGHT.left + 10, RIGHT.bottom - 56, RIGHT.width - 20, 42)]
        if self.tuned and self.tuned in self.view:
            r = self.view.index(self.tuned) - self.top
            if 0 <= r < ROWS:
                rects.append(pygame.Rect(LIST.right - 56, ROWS_Y0 + r * ROW_H, 44, ROW_H))
        return rects

    # ------------------------------------------------------------------ loop
    def run(self):
        self.start()
        last = time.time()
        perf = os.environ.get("ORBITER_PERF")
        acc, frames, mark = 0.0, 0, time.time()
        try:
            while self.running:
                for e in pygame.event.get():
                    self.pygame_event(e)
                self.handle_queue()
                now = time.time()
                dt = min(0.1, now - last)
                last = now
                self.update(dt)
                self.draw(now)
                if perf:
                    acc += time.time() - now
                    frames += 1
                    if now - mark > 5:
                        self.log("perf: %.1f ms per frame (%s, %s)" % (1000 * acc / max(1, frames), self.mode, self.play_state))
                        acc, frames, mark = 0.0, 0, now
                busy = self.play_state == "playing" or self.mode in ("connecting", "login") or self.link_state == "connecting"
                if not pygame.key.get_focused():
                    self.clock.tick(6)  # another window is in front: keep current, spend little
                else:
                    self.clock.tick(24 if busy else 12)
        finally:
            self.shutdown()

    def shutdown(self):
        self.log("quit")
        self.store.save()
        self.publish_now(final=True)
        try:
            self.player.quit()
        finally:
            self.link.stop()
            pygame.quit()


def _padded(src, pad):
    out = pygame.Surface((src.get_width() + 2 * pad, src.get_height() + 2 * pad), pygame.SRCALPHA, 32)
    out.blit(src, (pad, pad))
    return out


def _shade():
    s = pygame.Surface((L.W, L.H), pygame.SRCALPHA, 32)
    s.fill((0, 0, 0, 165))
    return s


def main():
    ap = argparse.ArgumentParser(description="Orbiter - a retro-futurist SiriusXM receiver (live listening only)")
    ap.add_argument("--windowed", action="store_true", help="run in a window instead of full screen")
    ap.add_argument("--write-icon", metavar="PNG", help="write the app icon and exit")
    ap.add_argument("--version", action="version", version="Orbiter " + VERSION)
    args = ap.parse_args()
    if args.write_icon:
        pygame.image.save(make_icon(128), args.write_icon)  # no display or sound needed for this
        return 0
    paths = B.Paths()
    lock = B.single_instance(paths)
    if lock is None:
        os.system("xdotool search --class Orbiter windowactivate >/dev/null 2>&1")
        print("Orbiter is already running.", file=sys.stderr)
        return 0
    App(args).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
