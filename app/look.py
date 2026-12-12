# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Stephen Paul
"""Orbiter's look: a retro-futurist VFD receiver panel. Everything is drawn in code."""

import math
import os
import random

import pygame

W, H = 1280, 720

C = {
    "bg0": (2, 4, 10), "bg1": (9, 14, 28), "glass": (6, 13, 22), "glass2": (9, 20, 30),
    "edge": (26, 58, 70), "vfd": (104, 255, 224), "vfd2": (52, 176, 158), "ghost": (13, 40, 42),
    "amber": (255, 182, 66), "amber2": (150, 98, 32), "magenta": (255, 74, 176),
    "red": (255, 92, 92), "muted": (104, 140, 154), "text": (218, 238, 240),
    "grid": (84, 36, 128), "star": (176, 186, 220), "black": (0, 0, 0),
}

_FONT_DIRS = ["/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/TTF", "/usr/share/fonts/dejavu"]
_fonts = {}


def font(size, bold=True):
    key = (size, bold)
    f = _fonts.get(key)
    if f is None:
        name = "DejaVuSansMono-Bold.ttf" if bold else "DejaVuSansMono.ttf"
        path = next((os.path.join(d, name) for d in _FONT_DIRS if os.path.exists(os.path.join(d, name))), None)
        f = pygame.font.Font(path, size)
        _fonts[key] = f
    return f


def text(s, size, color, bold=True, spacing=0):
    f = font(size, bold)
    if not spacing:
        return f.render(s, True, color)
    glyphs = [f.render(ch, True, color) for ch in s]
    w = sum(g.get_width() for g in glyphs) + spacing * max(0, len(glyphs) - 1)
    out = pygame.Surface((max(1, w), f.get_height()), pygame.SRCALPHA, 32)
    x = 0
    for g in glyphs:
        out.blit(g, (x, 0))
        x += g.get_width() + spacing
    return out


def fit(s, size, color, maxw, bold=True, minsize=None, spacing=0):
    """Render s in at most maxw pixels: shrink to minsize, then cut with an ellipsis."""
    minsize = minsize or max(10, int(size * 0.72))
    for sz in range(size, minsize - 1, -1):
        surf = text(s, sz, color, bold, spacing)
        if surf.get_width() <= maxw:
            return surf
    while len(s) > 1:
        s = s[:-1]
        surf = text(s.rstrip() + "…", minsize, color, bold, spacing)
        if surf.get_width() <= maxw:
            return surf
    return text(s, minsize, color, bold, spacing)


def wrap(s, size, color, maxw, lines=2, bold=False):
    words, out, cur = s.split(), [], ""
    for w in words:
        trial = (cur + " " + w).strip()
        if font(size, bold).size(trial)[0] <= maxw:
            cur = trial
        else:
            out.append(cur)
            cur = w
            if len(out) == lines:
                break
    if len(out) < lines and cur:
        out.append(cur)
    elif len(out) == lines and cur and words:
        out[-1] = out[-1].rstrip(".,") + "…"
    return [fit(t, size, color, maxw, bold) for t in out[:lines] if t]


# --------------------------------------------------------------------------- glow
def bloom(src, scale=5):
    """Light-bleed of src: premultiply on black, blur by down/up scaling."""
    w, h = src.get_size()
    base = pygame.Surface((w, h), 0, 32)  # 32-bit whatever the screen is: smoothscale needs it
    base.fill((0, 0, 0))
    base.blit(src, (0, 0))
    sw, sh = max(1, w // scale), max(1, h // scale)
    small = pygame.transform.smoothscale(base, (sw, sh))
    small = pygame.transform.smoothscale(pygame.transform.smoothscale(small, (max(1, sw // 2), max(1, sh // 2))), (sw, sh))
    return pygame.transform.smoothscale(small, (w, h))


def glowing(src, pad=14, scale=6, amount=0.7):
    """A new surface: src with a soft glow around it (opaque black background, for additive blits)."""
    w, h = src.get_size()
    out = pygame.Surface((w + 2 * pad, h + 2 * pad), pygame.SRCALPHA, 32)
    out.blit(src, (pad, pad))
    g = bloom(out, scale)
    k = int(255 * max(0.0, min(1.0, amount)))
    g.fill((k, k, k), special_flags=pygame.BLEND_RGB_MULT)
    res = pygame.Surface(out.get_size(), 0, 32)
    res.fill((0, 0, 0))
    res.blit(g, (0, 0), special_flags=pygame.BLEND_RGB_ADD)
    res.blit(out, (0, 0))
    return res, pad


def blit_glow(dst, src, pos, pad=14, scale=6, amount=0.7):
    g, p = glowing(src, pad, scale, amount)
    dst.blit(g, (pos[0] - p, pos[1] - p), special_flags=pygame.BLEND_RGB_ADD)


# --------------------------------------------------------------------------- seven segments
SEGS = {"0": "abcdef", "1": "bc", "2": "abged", "3": "abgcd", "4": "fgbc", "5": "afgcd", "6": "afgedc",
        "7": "abc", "8": "abcdefg", "9": "abcdfg", "-": "g", " ": ""}


def _seg_polys(x, y, w, h, t, slant):
    g = max(1.0, t * 0.16)
    ht = t / 2.0
    xl, xr = x + ht, x + w - ht
    yt, ym, yb = y + ht, y + h / 2.0, y + h - ht

    def hseg(x0, x1, yy):
        return [(x0 + g, yy), (x0 + g + ht, yy - ht), (x1 - g - ht, yy - ht), (x1 - g, yy),
                (x1 - g - ht, yy + ht), (x0 + g + ht, yy + ht)]

    def vseg(xx, y0, y1):
        return [(xx, y0 + g), (xx + ht, y0 + g + ht), (xx + ht, y1 - g - ht), (xx, y1 - g),
                (xx - ht, y1 - g - ht), (xx - ht, y0 + g + ht)]

    P = {"a": hseg(xl, xr, yt), "g": hseg(xl, xr, ym), "d": hseg(xl, xr, yb), "f": vseg(xl, yt, ym),
         "b": vseg(xr, yt, ym), "e": vseg(xl, ym, yb), "c": vseg(xr, ym, yb)}
    k = math.tan(math.radians(slant))
    base = y + h
    return {s: [(px + (base - py) * k, py) for (px, py) in pts] for s, pts in P.items()}


def seg_number(digits, cw, ch, gap, color, ghost, thick=None, slant=7, glow=True):
    """Surface with a row of seven-segment digits; unlit segments faintly visible, like a VFD."""
    thick = thick or max(3, int(cw * 0.17))
    extra = int(ch * math.tan(math.radians(slant))) + 2
    w = len(digits) * cw + (len(digits) - 1) * gap + extra
    lit = pygame.Surface((w, ch + 2), pygame.SRCALPHA, 32)
    dim = pygame.Surface((w, ch + 2), pygame.SRCALPHA, 32)
    for i, d in enumerate(digits):
        polys = _seg_polys(i * (cw + gap), 1, cw, ch, thick, slant)
        on = SEGS.get(d, "")
        for s, pts in polys.items():
            pygame.draw.polygon(lit if s in on else dim, color if s in on else ghost, pts)
    out = pygame.Surface((w, ch + 2), pygame.SRCALPHA, 32)
    out.blit(dim, (0, 0))
    out.blit(lit, (0, 0))
    if not glow:
        return out, None
    return out, lit


# --------------------------------------------------------------------------- 5 x 7 dot matrix
_F57 = {
    "A": "01110 10001 10001 10001 11111 10001 10001", "B": "11110 10001 10001 11110 10001 10001 11110",
    "C": "01110 10001 10000 10000 10000 10001 01110", "D": "11100 10010 10001 10001 10001 10010 11100",
    "E": "11111 10000 10000 11110 10000 10000 11111", "F": "11111 10000 10000 11110 10000 10000 10000",
    "G": "01110 10001 10000 10111 10001 10001 01111", "H": "10001 10001 10001 11111 10001 10001 10001",
    "I": "01110 00100 00100 00100 00100 00100 01110", "J": "00111 00010 00010 00010 00010 10010 01100",
    "K": "10001 10010 10100 11000 10100 10010 10001", "L": "10000 10000 10000 10000 10000 10000 11111",
    "M": "10001 11011 10101 10101 10001 10001 10001", "N": "10001 10001 11001 10101 10011 10001 10001",
    "O": "01110 10001 10001 10001 10001 10001 01110", "P": "11110 10001 10001 11110 10000 10000 10000",
    "Q": "01110 10001 10001 10001 10101 10010 01101", "R": "11110 10001 10001 11110 10100 10010 10001",
    "S": "01111 10000 10000 01110 00001 00001 11110", "T": "11111 00100 00100 00100 00100 00100 00100",
    "U": "10001 10001 10001 10001 10001 10001 01110", "V": "10001 10001 10001 10001 10001 01010 00100",
    "W": "10001 10001 10001 10101 10101 10101 01010", "X": "10001 10001 01010 00100 01010 10001 10001",
    "Y": "10001 10001 10001 01010 00100 00100 00100", "Z": "11111 00001 00010 00100 01000 10000 11111",
    "0": "01110 10001 10011 10101 11001 10001 01110", "1": "00100 01100 00100 00100 00100 00100 01110",
    "2": "01110 10001 00001 00010 00100 01000 11111", "3": "11111 00010 00100 00010 00001 10001 01110",
    "4": "00010 00110 01010 10010 11111 00010 00010", "5": "11111 10000 11110 00001 00001 10001 01110",
    "6": "00110 01000 10000 11110 10001 10001 01110", "7": "11111 00001 00010 00100 01000 01000 01000",
    "8": "01110 10001 10001 01110 10001 10001 01110", "9": "01110 10001 10001 01111 00001 00010 01100",
    " ": "00000 00000 00000 00000 00000 00000 00000", "-": "00000 00000 00000 11111 00000 00000 00000",
    ".": "00000 00000 00000 00000 00000 01100 01100", ",": "00000 00000 00000 00000 01100 00100 01000",
    "'": "01100 00100 01000 00000 00000 00000 00000", "&": "01100 10010 10100 01000 10101 10010 01101",
    "!": "00100 00100 00100 00100 00100 00000 00100", "?": "01110 10001 00001 00010 00100 00000 00100",
    "/": "00000 00001 00010 00100 01000 10000 00000", ":": "00000 01100 01100 00000 01100 01100 00000",
    "+": "00000 00100 00100 11111 00100 00100 00000", "(": "00010 00100 01000 01000 01000 00100 00010",
    ")": "01000 00100 00010 00010 00010 00100 01000", "#": "01010 01010 11111 01010 11111 01010 01010",
    "*": "00000 00100 10101 01110 10101 00100 00000", '"': "01010 01010 01010 00000 00000 00000 00000",
    "@": "01110 10001 00001 01101 10101 10101 01110", "$": "00100 01111 10100 01110 00101 11110 00100",
    "%": "11000 11001 00010 00100 01000 10011 00011", "=": "00000 00000 11111 00000 11111 00000 00000",
    "_": "00000 00000 00000 00000 00000 00000 11111",
}
_GLYPHS = {k: [[c == "1" for c in row] for row in v.split()] for k, v in _F57.items()}


def _clean57(s):
    from backend import ascii_upper
    return "".join(ch if ch in _GLYPHS else " " for ch in ascii_upper(s))


def dot_text(s, pitch, color, ghost=None, maxw=None, minpitch=3):
    """A VFD dot-matrix line: 5x7 glyphs, lit dots in color, unlit dots faint."""
    s = _clean57(s)
    if maxw:
        while pitch > minpitch and len(s) * 6 * pitch > maxw:
            pitch -= 1
        while len(s) > 1 and len(s) * 6 * pitch > maxw:
            s = s[:-2] + "."
    r = max(1, int(pitch * 0.42))
    w, h = max(1, len(s) * 6 * pitch - pitch), 7 * pitch
    lit = pygame.Surface((w, h), pygame.SRCALPHA, 32)
    out = pygame.Surface((w, h), pygame.SRCALPHA, 32)
    for i, ch in enumerate(s):
        g = _GLYPHS[ch]
        ox = i * 6 * pitch
        for ry in range(7):
            for rx in range(5):
                c = (ox + rx * pitch + pitch // 2, ry * pitch + pitch // 2)
                if g[ry][rx]:
                    pygame.draw.circle(lit, color, c, r)
                elif ghost:
                    pygame.draw.circle(out, ghost, c, r)
    out.blit(lit, (0, 0))
    return out, lit


# --------------------------------------------------------------------------- frames and icons
def panel(dst, rect, title=None, accent=None):
    r = pygame.Rect(rect)
    pygame.draw.rect(dst, C["glass"], r, border_radius=6)
    pygame.draw.rect(dst, C["edge"], r, 1, border_radius=6)
    a = accent or C["amber"]
    L = 16
    for (x, y, dx, dy) in ((r.left, r.top, 1, 1), (r.right - 1, r.top, -1, 1), (r.left, r.bottom - 1, 1, -1), (r.right - 1, r.bottom - 1, -1, -1)):
        pygame.draw.line(dst, a, (x, y), (x + dx * L, y), 2)
        pygame.draw.line(dst, a, (x, y), (x, y + dy * L), 2)
    if title:
        t = text(title, 15, C["amber"], spacing=3)
        dst.blit(t, (r.left + 16, r.top + 10))


def button_glyph(dst, center, letter, r=13, color=None):
    color = color or C["amber"]
    pygame.draw.circle(dst, (20, 16, 10), center, r)
    pygame.draw.circle(dst, color, center, r, 2)
    t = text(letter, int(r * 1.15), color)
    dst.blit(t, t.get_rect(center=(center[0], center[1] + 1)))


def dpad_glyph(dst, center, r=12, color=None, axis="v"):
    color = color or C["amber"]
    cx, cy = center
    s = int(r * 0.42)
    pygame.draw.rect(dst, (20, 16, 10), (cx - r, cy - s, 2 * r, 2 * s), border_radius=3)
    pygame.draw.rect(dst, (20, 16, 10), (cx - s, cy - r, 2 * s, 2 * r), border_radius=3)
    pygame.draw.rect(dst, color, (cx - r, cy - s, 2 * r, 2 * s), 1, border_radius=3)
    pygame.draw.rect(dst, color, (cx - s, cy - r, 2 * s, 2 * r), 1, border_radius=3)
    if axis == "v":
        pygame.draw.polygon(dst, color, [(cx, cy - r + 2), (cx - 4, cy - r + 7), (cx + 4, cy - r + 7)])
        pygame.draw.polygon(dst, color, [(cx, cy + r - 2), (cx - 4, cy + r - 7), (cx + 4, cy + r - 7)])
    else:
        pygame.draw.polygon(dst, color, [(cx - r + 2, cy), (cx - r + 7, cy - 4), (cx - r + 7, cy + 4)])
        pygame.draw.polygon(dst, color, [(cx + r - 2, cy), (cx + r - 7, cy - 4), (cx + r - 7, cy + 4)])


def star_points(cx, cy, r, inner=0.45):
    pts = []
    for i in range(10):
        a = -math.pi / 2 + i * math.pi / 5
        rr = r if i % 2 == 0 else r * inner
        pts.append((cx + rr * math.cos(a), cy + rr * math.sin(a)))
    return pts


def ellipse_points(cx, cy, rx, ry, tilt, n=72, start=0.0, end=2 * math.pi):
    ct, st = math.cos(tilt), math.sin(tilt)
    pts = []
    for i in range(n + 1):
        a = start + (end - start) * i / n
        x, y = rx * math.cos(a), ry * math.sin(a)
        pts.append((cx + x * ct - y * st, cy + x * st + y * ct))
    return pts


def orbit_icon(dst, center, r, t=0.0, color=None, ring=None):
    """A planet, a tilted ring and a satellite on it."""
    color = color or C["amber"]
    ring = ring or C["vfd"]
    cx, cy = center
    tilt = -0.38
    back = ellipse_points(cx, cy, r * 1.75, r * 0.55, tilt, 40, math.pi, 2 * math.pi)
    front = ellipse_points(cx, cy, r * 1.75, r * 0.55, tilt, 40, 0, math.pi)
    pygame.draw.lines(dst, ring, False, back, 2)
    pygame.draw.circle(dst, (14, 10, 6), center, r)
    pygame.draw.circle(dst, color, center, r, 2)
    pygame.draw.arc(dst, color, (cx - r * 0.6, cy - r * 0.6, r * 1.2, r * 1.2), 0.3, 1.4, 1)
    pygame.draw.lines(dst, ring, False, front, 2)
    a = t * 1.3
    ct, st = math.cos(tilt), math.sin(tilt)
    x, y = r * 1.75 * math.cos(a), r * 0.55 * math.sin(a)
    sx, sy = cx + x * ct - y * st, cy + x * st + y * ct
    pygame.draw.circle(dst, C["magenta"], (int(sx), int(sy)), max(2, r // 5))


def starfield(dst, rect, n, seed=7):
    rnd = random.Random(seed)
    r = pygame.Rect(rect)
    for _ in range(n):
        x, y = rnd.randrange(r.left, r.right), rnd.randrange(r.top, r.bottom)
        b = rnd.choice((40, 60, 90, 130, 170))
        c = tuple(min(255, int(v * b / 200)) for v in C["star"])
        if b > 150:
            pygame.draw.circle(dst, c, (x, y), 1)
        else:
            dst.set_at((x, y), c)


def grid_floor(dst, rect, phase=0.0, color=None):
    """Synthwave floor: lines converging on a vanishing point, rows that rush toward the viewer."""
    color = color or C["grid"]
    r = pygame.Rect(rect)
    old_clip = dst.get_clip()
    dst.set_clip(r.clip(old_clip) if old_clip else r)
    vx, vy = r.centerx, r.top - r.height * 0.9
    for i in range(-14, 15):
        x0 = r.centerx + i * r.width / 18.0
        # clip the ray from (vx,vy) through (x0, bottom) to the rect
        t_top = (r.top - vy) / (r.bottom - vy)
        xt = vx + (x0 - vx) * t_top
        pygame.draw.line(dst, color, (xt, r.top), (x0, r.bottom), 1)
    for k in range(9):
        f = ((k + phase) % 9) / 9.0
        y = r.top + (r.height) * (f ** 2.2)
        c = tuple(int(v * (0.35 + 0.65 * f)) for v in color)
        pygame.draw.line(dst, c, (r.left, y), (r.right, y), 1)
    dst.set_clip(old_clip)


def scanline_mask(w, h, gap=3, depth=38):
    m = pygame.Surface((w, h), 0, 32)
    m.fill((255, 255, 255))
    d = 255 - depth
    for y in range(0, h, gap):
        pygame.draw.line(m, (d, d, d), (0, y), (w, y))
    return m


def bake_rows(surf, screen_y, gap=3, depth=38):
    """Darken the rows of surf that fall on the screen's scanlines when it is drawn at screen_y."""
    k = 255 - depth
    for r in range((-screen_y) % gap, surf.get_height(), gap):
        surf.fill((k, k, k), (0, r, surf.get_width(), 1), special_flags=pygame.BLEND_RGB_MULT)


def vignette(w, h):
    v = pygame.Surface((w, h), 0, 32)
    v.fill((255, 255, 255))
    steps = 26
    for i in range(steps):
        k = 255 - int(70 * (1 - i / steps) ** 2)
        pygame.draw.rect(v, (k, k, k), (i * 3, i * 2, w - 6 * i, h - 4 * i), 3)
    return v


def signal_bars(dst, pos, lit, n=4, color=None):
    color = color or C["vfd"]
    x, y = pos
    for i in range(n):
        h = 6 + i * 5
        rr = (x + i * 8, y + 22 - h, 6, h)
        pygame.draw.rect(dst, color if i < lit else C["ghost"], rr)


def gauge(dst, pos, frac, segs=20, sw=9, sh=18, gap=3, color=None):
    color = color or C["vfd"]
    x, y = pos
    on = int(round(frac * segs))
    for i in range(segs):
        c = color if i < on else C["ghost"]
        if i < on and i >= segs * 0.85:
            c = C["magenta"]
        elif i < on and i >= segs * 0.7:
            c = C["amber"]
        pygame.draw.rect(dst, c, (x + i * (sw + gap), y, sw, sh))
    return segs * (sw + gap)
