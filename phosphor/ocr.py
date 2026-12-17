"""Reads the game's pickup / EXP message column from a screenshot.

How the text looks (MapleStory Classic, measured from 4K screenshots):
  * The game draws its UI at 1920x1080 and scales it up, so at 4K every
    pixel is a 2x2 block. We always work at that "native" 1080p scale.
  * Messages use a crisp 1-pixel bitmap font (no anti-aliasing), drawn at
    about 76% opacity over the game world. Old lines fade out further.
  * White ink = your own kill, yellow ink = party share / party bonus,
    greyish ink = item pickups.

Finding the ink: every letter pixel has a dark shadow pixel one step
down-right of it. Letter minus shadow is the line's opacity times the ink
colour, whatever is behind the text, so that difference is the ink strength
(see ink_gain). A pixel must also be brighter than the median of its 5x5
neighbourhood (a "top-hat": strokes are 1 px thin), and its letter-minus-
shadow must be white or yellow. Monsters, players and skill effects behind
the column mostly fail one of those tests.

Reading the ink: every glyph has an exact bitmap, so we match them against
known templates (phosphor/glyphs.py plus any the user taught the app).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from . import glyphs as G

LINE_H = 14            # native pixels between message lines
BOX_TOP = 1            # rows of the 14-row line box above the capital letters
INK_GAIN = 30          # how much brighter than the surroundings ink must be (0-255)
REL_INK = 0.6          # a line's ink is all one strength: keep pixels within
REL_MAX = 1.5          #   REL_INK..REL_MAX of the line's typical strength
SHADOW_CAND = 25       # top-hat lift that counts as "maybe ink" when walking to a shadow
MIN_LIFT = 6           # ink must be at least this much brighter than its surroundings
LIFT_FRAC = 0.2        #   ...and at least this share of its strength
COLOUR_TOL = 0.15      # how far letter-minus-shadow may stray from white or yellow
COLOUR_ABS = 20.0
YELLOW_BLUE = 0.3      # yellow ink: blue at most this share of red/green (measured 0.12)
SHADOW_K = 0.85        # scales letter-minus-shadow onto the old 0-255 strength range
SPACE_GAP = 4          # see _is_space


# ---------------------------------------------------------------- pixels
def to_native(rgb: np.ndarray, scale: int) -> np.ndarray:
    """Down-sample a capture taken at ``scale`` x 1080p (2 at 4K)."""
    if scale <= 1:
        return rgb
    return rgb[::scale, ::scale]


def _median5(a: np.ndarray) -> np.ndarray:
    """5x5 median of a 2-D array (edges padded)."""
    h, w = a.shape
    p = np.pad(a, 2, mode="edge")
    st = np.stack([p[dy:dy + h, dx:dx + w] for dy in range(5) for dx in range(5)])
    return np.partition(st, 12, axis=0)[12]


def _shadow_steps(cand: np.ndarray, limit: int = 8) -> np.ndarray:
    """How many steps down-right each pixel's shadow is. The font's shadow sits
    one pixel down-right of every letter pixel, so for most pixels that's 1;
    along a diagonal stroke (the back-slash of an X) we walk to the stroke's end."""
    h, w = cand.shape
    k = np.ones((h, w), np.int16)
    for y in range(h - 2, -1, -1):
        nxt = cand[y + 1, 1:]
        k[y, :w - 1] = np.where(nxt, np.minimum(k[y + 1, 1:] + 1, limit), 1)
    return k


def _at_shadow(a: np.ndarray, k: np.ndarray) -> np.ndarray:
    h, w = a.shape
    ys = np.minimum(np.arange(h)[:, None] + k, h - 1)
    xs = np.minimum(np.arange(w)[None, :] + k, w - 1)
    return a[ys, xs]


def ink_gain(rgb: np.ndarray) -> np.ndarray:
    """Per-pixel ink strength, HxWx3 (float32), as (rg, rg, blue).

    The game draws every letter pixel with a dark shadow pixel one step
    down-right, both at the line's opacity. Over any background the letter
    lifts the scene by opacity x (255 - background) and the shadow darkens it
    by opacity x background, so letter minus shadow is opacity x ink colour:
    the same for the whole line whether it sits over a dark cave, a bright
    sky or a monster. That difference is the strength we use. A pixel also
    has to be brighter than its neighbourhood (the top-hat), which rules out
    the background pixel just up-left of a shadow.

    Channels: red/green rise together for white, grey and yellow ink alike;
    yellow ink leaves blue unchanged, so its blue strength is near zero.
    Pixels whose letter-minus-shadow isn't white or yellow aren't ink."""
    a = rgb.astype(np.float32)
    rg = np.minimum(a[..., 0], a[..., 1])
    b = a[..., 2]
    lift = rg - _median5(rg)
    k = _shadow_steps(lift >= SHADOW_CAND)
    d_r = a[..., 0] - _at_shadow(a[..., 0], k)
    d_g = a[..., 1] - _at_shadow(a[..., 1], k)
    d_b = b - _at_shadow(b, k)
    d_rg = np.minimum(d_r, d_g)
    ok = lift >= np.maximum(MIN_LIFT, LIFT_FRAC * d_rg)
    # Letter minus shadow is opacity x ink colour, and the ink is only ever
    # white/grey (equal R, G, B) or yellow (equal R and G, almost no blue).
    # Sprite edges give all sorts of colours, so they drop out here.
    top = np.maximum(np.maximum(d_r, d_g), 1.0)
    slack = COLOUR_TOL * top + COLOUR_ABS      # the scene behind shifts it a little
    ok &= np.abs(d_r - d_g) <= slack
    ok &= (np.abs(d_b - top) <= slack) | (d_b <= YELLOW_BLUE * top + COLOUR_ABS)
    g = np.where(ok, d_rg * SHADOW_K, np.minimum(lift, 0))
    gb = np.where(ok, d_b * SHADOW_K, 0)
    return np.stack([g, g, gb], axis=-1)


def ink_mask(gain: np.ndarray, threshold: float = INK_GAIN) -> np.ndarray:
    # red and green both rise for white, grey and yellow ink alike
    return np.minimum(gain[..., 0], gain[..., 1]) >= threshold


_CACHE: dict[bytes, tuple[str, list]] = {}     # line mask -> decode (masks repeat as lines sit still)


def clear_cache() -> None:
    _CACHE.clear()


# ---------------------------------------------------------------- lines
@dataclass
class Line:
    slot: int                 # 0 = bottom (newest) line
    text: str                 # decoded text, '?' for glyphs we don't know
    colour: str               # 'white' | 'yellow' | 'grey' | ''
    strength: float           # average ink gain: drops as the line fades
    unknown: list = field(default_factory=list)   # bitmaps we couldn't read
    bitmap: np.ndarray | None = None              # the line's ink mask (for teaching)
    quality: float = 1.0                          # share of letters read exactly (not guessed)

    @property
    def readable(self) -> bool:
        return bool(self.text) and "?" not in self.text


def _segments(mask: np.ndarray) -> list[tuple[int, int]]:
    cols = mask.any(axis=0)
    out, start = [], None
    for x, on in enumerate(cols):
        if on and start is None:
            start = x
        elif not on and start is not None:
            out.append((start, x))
            start = None
    if start is not None:
        out.append((start, len(cols)))
    return out


def _main_run(segs: list[tuple[int, int]], gap: int = 8) -> list[tuple[int, int]]:
    """Messages are right-aligned: keep the run of segments that reaches the
    right edge and drop stray ink further left (sprites, ropes, sparkles).
    No real gap inside a message is wider than a space (5 px)."""
    if not segs:
        return segs
    keep = [segs[-1]]
    for s in reversed(segs[:-1]):
        if keep[-1][0] - s[1] > gap:
            break
        keep.append(s)
    return keep[::-1]


def classify_colour(gain_px: np.ndarray) -> str:
    """gain_px: Nx3 ink-pixel gains. Yellow ink barely lifts the blue channel."""
    if len(gain_px) == 0:
        return ""
    r, g, b = np.median(gain_px, axis=0)
    rg = (r + g) / 2
    if rg <= 0:
        return ""
    if b < rg * 0.45:
        return "yellow"
    # the white kill line sits at full ink; pickups use a dimmer grey ink
    return "white" if rg >= 120 else "grey"


def decode_mask(mask: np.ndarray, table: dict[bytes, str] | None = None,
                fuzzy: list | None = None) -> tuple[str, list[np.ndarray]]:
    """Turn one 14-row line mask into text. Returns (text, unknown bitmaps)."""
    table = G.TABLE if table is None else table
    fuzzy = G.FUZZY if fuzzy is None else fuzzy
    segs = _main_run(_segments(mask))
    if not segs:
        return "", []
    pieces: list[tuple[int, str]] = []      # (gap before, chars)
    unknown: list[np.ndarray] = []
    prev_end = None
    stats: dict = {}
    for x0, x1 in segs:
        gap = 0 if prev_end is None else x0 - prev_end
        bmp = mask[:, x0:x1]
        chars = _read_run(bmp, table, fuzzy, stats)
        if chars is None:
            chars = _fit_run(bmp, fuzzy)
            if chars is not None:
                stats["guessed"] = stats.get("guessed", 0) + len(chars)
        if chars is None:
            if bmp.sum() <= 3:
                continue                     # a speck of background, not a glyph
            unknown.append(bmp.copy())
            chars = "?"
        prev_end = x1
        pieces.append((gap, chars))
    out = []
    for i, (gap, chars) in enumerate(pieces):
        if i and _is_space(gap, pieces[i - 1][1][-1], chars[0]):
            out.append(" ")
        out.append(chars)
    text = "".join(out)
    n = max(1, sum(len(c) for _g, c in pieces))
    LAST_QUALITY[0] = 1.0 - (stats.get("guessed", 0) + 2 * text.count("?")) / n
    return text, unknown


LAST_QUALITY = [1.0]     # how sure the last decode_mask was (1.0 = every letter an exact match)


def _is_space(gap: int, left: str, right: str) -> bool:
    """Word gaps are 5 px. Narrow glyphs ('1', 't') leave 4 px of air on
    their own, so a 4 px gap is a space unless it sits inside a number."""
    if gap >= SPACE_GAP + 1:
        return True
    if gap == SPACE_GAP:
        return not (left.isdigit() and right.isdigit())
    # 't' and 'f' hang their crossbar right, so "Giant Tree" has only 3 px
    return gap == SPACE_GAP - 1 and left in "tf" and right.isupper()


MAX_RUN = 64        # wider ink runs are background, not touching letters: don't search them


def _read_run(bmp: np.ndarray, table, fuzzy, stats: dict | None = None) -> str | None:
    """A run of touching glyphs (usually just one). Exact lookup first, then
    peel known glyphs off the left ("TY" in PARTY touch), then a tolerant match.
    Remembers what each tail reads as, so the search stays quick however the
    letters happen to combine."""
    memo: dict[int, str | None] = {}
    w = bmp.shape[1]

    def tail_from(x: int) -> str | None:
        if x in memo:
            return memo[x]
        part = bmp[:, x:]
        res = table.get(G.key(part))
        if res is None and part.shape[1] <= MAX_RUN:
            for cw in range(min(part.shape[1] - 1, 9), 0, -1):
                left = table.get(G.key(part[:, :cw]))
                if left is None:
                    continue
                nx = x + cw
                while nx < w and not bmp[:, nx].any():
                    nx += 1
                if nx < w:
                    rest = tail_from(nx)
                    if rest is not None:
                        res = left + rest
                        break
            if res is None:
                res = G.fuzzy_match(part, fuzzy)
                if res is not None and stats is not None:
                    stats["guessed"] = stats.get("guessed", 0) + len(res)
        memo[x] = res
        return res

    return tail_from(0)


def _fit_run(bmp: np.ndarray, fuzzy) -> str | None:
    """Last resort for a run that matched nothing exactly: explain it as a
    sequence of known glyphs, allowing a few wrong pixels (background specks,
    a rope behind the text, two glyphs touching). Every glyph placed must be
    a close fit, otherwise we give up and call it unknown."""
    w = bmp.shape[1]
    if w > MAX_RUN:
        return None
    ink = bmp.sum(axis=0)
    INF = float("inf")
    best: list[tuple[float, str | None]] = [(INF, None)] * (w + 1)
    best[w] = (0.0, "")
    for x in range(w - 1, -1, -1):
        # skip a column: free when blank, otherwise pay for the ink we ignore
        c, t = best[x + 1]
        cand = (c + float(ink[x]) * 1.0, t)
        for ch, tpl, _g in fuzzy:
            tw = tpl.shape[1]
            if x + tw > w or tpl.shape[0] != bmp.shape[0]:
                continue
            rest_c, rest_t = best[x + tw]
            if rest_t is None:
                continue
            miss = int((bmp[:, x:x + tw] != tpl).sum())
            if miss > max(2, int(tpl.sum()) // 6):
                continue
            cost = rest_c + miss + 0.5        # small price per glyph: prefer fewer, wider glyphs
            if cost < cand[0]:
                cand = (cost, ch + rest_t)
        best[x] = cand
    cost, text = best[0]
    if not text or cost > max(3.0, bmp.sum() / 5):
        return None
    return text


def read_column(rgb_native: np.ndarray, bottom_top: int, max_lines: int = 9,
                table=None, fuzzy=None) -> list[Line]:
    """Read the message column. ``bottom_top`` is the native row (within
    ``rgb_native``) of the newest line's capital letters. Returns lines
    bottom-up; slots with no ink are returned as empty lines."""
    gain = ink_gain(rgb_native)
    mask = ink_mask(gain)
    lines: list[Line] = []
    for slot in range(max_lines):
        y0 = bottom_top - BOX_TOP - slot * LINE_H
        if y0 < 0:
            break
        m = mask[y0:y0 + LINE_H]
        if m.shape[0] < LINE_H or m.sum() < 6:
            lines.append(Line(slot, "", "", 0.0))
            continue
        # The ink of one line is all the same strength; background specks that
        # cleared the global threshold are usually much weaker, so re-threshold
        # the line relative to its own ink.
        g = np.minimum(gain[y0:y0 + LINE_H, :, 0], gain[y0:y0 + LINE_H, :, 1])
        level = float(np.median(g[m]))
        m = (g >= max(INK_GAIN, level * REL_INK)) & (g <= level * REL_MAX)
        ck = G.key(m)
        hit = _CACHE.get(ck) if table is None and fuzzy is None else None
        if hit is None:
            hit = decode_mask(m, table, fuzzy)
            hit = (hit[0], hit[1], LAST_QUALITY[0])
            if table is None and fuzzy is None:
                if len(_CACHE) > 2000:
                    _CACHE.clear()
                _CACHE[ck] = hit
        text, unknown, quality = hit
        px = gain[y0:y0 + LINE_H][m]
        strength = float(np.minimum(px[:, 0], px[:, 1]).mean()) if len(px) else 0.0
        lines.append(Line(slot, text.strip(), classify_colour(px), strength, unknown, m.copy(), quality))
    return lines


# ---------------------------------------------------------------- teaching
def learn_from_line(mask: np.ndarray, typed: str) -> dict[str, list[str]]:
    """The user typed what a line really says. Line the typed letters up with
    the glyphs on screen and return the new glyph shapes we learned
    ({char: [spec, ...]}). Glyphs we already read correctly anchor the
    alignment; each unknown one must take exactly one typed letter to be learned.
    Raises ValueError when the typed text can't be lined up with the picture."""
    chars = [c for c in typed if not c.isspace()]
    segs = _main_run(_segments(mask))
    runs = []                                   # (bitmap, best read or None)
    for x0, x1 in segs:
        bmp = mask[:, x0:x1]
        read = _read_run(bmp, G.TABLE, G.FUZZY) or _fit_run(bmp, G.FUZZY)
        runs.append((bmp, read))
    n, m = len(runs), len(chars)
    INF = float("inf")
    cost = [[INF] * (m + 1) for _ in range(n + 1)]
    back: dict = {}
    cost[0][0] = 0.0

    def relax(i, j, k, c):
        if c < cost[i + 1][j + k]:
            cost[i + 1][j + k], back[(i + 1, j + k)] = c, (i, j, k)

    for i in range(n):
        for j in range(m + 1):
            c0 = cost[i][j]
            if c0 == INF:
                continue
            bmp, read = runs[i]
            ink = int(bmp.sum())
            if ink <= 10:                                   # background speck
                relax(i, j, 0, c0 + (0.5 if ink <= 3 else 2.5))
            if read and "".join(chars[j:j + len(read)]) == read:
                relax(i, j, len(read), c0)                  # read it right already
            for k, pen in ((1, 1.0), (2, 3.0), (3, 5.0)):   # one glyph, or a few touching
                if j + k <= m:
                    relax(i, j, k, c0 + pen)
    if cost[n][m] == INF:
        raise ValueError("couldn't line that text up with the picture")
    learned: dict[str, list[str]] = {}
    ij = (n, m)
    while ij != (0, 0):
        i, j, k = back[ij]
        bmp, read = runs[i]
        if k == 1 and G.key(bmp) not in G.TABLE:
            learned.setdefault(chars[j], []).append(G.spec(bmp))
        ij = (i, j)
    return learned
