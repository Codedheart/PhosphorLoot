"""Reads the map name off the minimap window (which the player can move).

The minimap is a game UI window: a white title bar ("MINI MAP" + an orange
WORLD button), then the street and map name in a bold white font on a flat
light-blue panel:

    MINI MAP                [-][+][WORLD]
    [icon]  Deep Passage
            Another Sanctuary

We find the window by its WORLD button (a block of one exact orange), then
read the two lines next to the icon. Because the panel behind the text is
always the same colour, the text reads cleanly. The font is anti-aliased and
some letters have a gap inside them (the stem and bowl of "p", "n", "h"), so
instead of cutting at blank columns we fit whole letter pictures along the
line, the same way a word search works.

Only letters from maps already seen are built in; new ones are taught the
same way as message letters (the app asks you to type the map name once).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import glyphs as G

ORANGE = np.array([221, 153, 17])
PANEL = np.array([153, 187, 204])
BTN_H, BTN_W = 9, 34          # the solid part of the WORLD button
BTN_SCORE = 200               # orange pixels needed in that block (a real one has 242)
LINE_TOPS = (21, 35)          # rows of the two name lines' boxes, below the button's top
LINE_H = 14
TEXT_THRESHOLD = 640          # R+G+B: white text over the panel (panel is 544, text 765)
SPACE_GAP = 3                 # blank columns between words (letters are 1 apart)

BUILTIN: dict[str, str] = {
    'A': '......./..###../..###../..#.#../.##.#../.##.##./.#...#./.#####./##...#./##...##/......./......./......./.......',
    'D': '......./#####../##...#./##...#./##...##/##...##/##...##/##...#./##...#./#####../......./......./......./.......',
    'P': '......./#####../##...#./##...##/##...##/##...#./#####../##...../##...../##...../......./......./......./.......',
    'S': '......./..###../##...##/##...../###..../..###../....##./.....##/##...#./..###../......./......./......./.......',
    'a': '....../....../....../.####./#...##/...###/.#..##/##..##/##..##/.##.##/....../....../....../......',
    'c': '....../....../....../..###./.#..#./##..../##..../##..../.#..##/..##../....../....../....../......',
    'e': '....../....../....../..##../.#..#./##..#./######/##..../.#..##/..##../....../....../....../......',
    'g': '....../....../....../.##.##/.#..##/##..##/##..##/##..##/.#..##/....##/#...#./..##../....../......',
    'h': '....../##..../##..../##.##./##..#./##..##/##..##/##..##/##..##/##..##/....../....../....../......',
    'n': '....../....../....../##.##./##..##/##..##/##..##/##..##/##..##/##..##/....../....../....../......',
    'o': '....../....../....../..##../.#..#./##..#./##..##/##..#./.#..#./..##../....../....../....../......',
    'p': '....../....../....../##.##./##..#./##..##/##..##/##..##/##..#./##.#../##..../##..../....../......',
    'r': '..../..../..../####/##../##../##../##../##../##../..../..../..../....',
    's': '....../....../....../.####./##..#./##..../.####./....##/##..#./..###./....../....../....../......',
    't': '..../..#./.##./####/.##./.##./.##./.##./.##./..#./..../..../..../....',
    'u': '....../....../....../##..##/##..##/##..##/##..##/##..##/##..##/.#..##/....../....../....../......',
    'y': '......./......./......./##...##/.#...#./.#..##./.##.#../..#.#../..###../..##.../..##.../###..../......./.......',

}


class MapFont:
    def __init__(self, learned: dict[str, list[str]] | None = None) -> None:
        self.learned = learned or {}
        self.rebuild()

    def rebuild(self) -> None:
        self.templates: list[tuple[str, np.ndarray]] = [(c, G.bitmap(s)) for c, s in BUILTIN.items()]
        for c, specs in G.merged(DEFAULT_LEARNED, self.learned).items():
            self.templates += [(c, G.bitmap(s)) for s in specs]
        # wider letters first: on a tie the fuller explanation wins
        self.templates.sort(key=lambda t: -t[1].shape[1])

    def add(self, learned: dict[str, list[str]]) -> None:
        for c, specs in learned.items():
            have = self.learned.setdefault(c, [])
            have += [s for s in specs if s not in have]
        self.rebuild()


# ---------------------------------------------------------------- finding it
def find(native: np.ndarray) -> tuple[int, int] | None:
    """Top-left of the WORLD button's solid block, in native pixels."""
    o = (np.abs(native.astype(np.int16) - ORANGE).max(-1) <= 8).astype(np.int32)
    h, w = o.shape
    if h < BTN_H or w < BTN_W:
        return None
    ii = np.zeros((h + 1, w + 1), np.int32)
    ii[1:, 1:] = o.cumsum(0).cumsum(1)
    s = ii[BTN_H:, BTN_W:] - ii[:-BTN_H, BTN_W:] - ii[BTN_H:, :-BTN_W] + ii[:-BTN_H, :-BTN_W]
    y, x = np.unravel_index(int(s.argmax()), s.shape)
    if s[y, x] < BTN_SCORE:
        return None
    # the name panel sits right under it
    py = y + LINE_TOPS[0] - 1
    if py >= h or x < 12 or not _is_panel(native[py, x - 10]):
        return None
    return int(x), int(y)


def _is_panel(px) -> bool:
    return bool(np.abs(np.asarray(px, dtype=np.int16) - PANEL).max() <= 6)


def name_lines(native: np.ndarray, anchor: tuple[int, int]) -> list[np.ndarray]:
    """Text masks of the street line and the map line (14 rows each)."""
    bx, by = anchor
    row = by + LINE_TOPS[0] - 1                  # a panel row just above the text
    left = bx
    while left > 0 and _is_panel(native[row, left - 1]):
        left -= 1                                # stops at the map icon
    right = min(native.shape[1], bx + BTN_W + 2)
    out = []
    for top in LINE_TOPS:
        y0 = by + top
        rgb = native[y0:y0 + LINE_H, left:right].astype(np.int32)
        if rgb.shape[0] < LINE_H:
            out.append(np.zeros((LINE_H, 1), bool))
            continue
        out.append(rgb.sum(-1) >= TEXT_THRESHOLD)
    return out


# ---------------------------------------------------------------- reading
@dataclass
class Read:
    text: str
    tokens: list = field(default_factory=list)   # ('g', ch, x0, x1) | ('u', x0, x1)

    @property
    def readable(self) -> bool:
        return bool(self.text) and "?" not in self.text


def decode(mask: np.ndarray, font: MapFont) -> Read:
    cols = mask.any(axis=0)
    if not cols.any():
        return Read("")
    w = mask.shape[1]
    ink = mask.sum(axis=0)
    inf = float("inf")
    best = [inf] * (w + 1)
    move: list = [None] * (w + 1)
    best[w] = 0.0
    for x in range(w - 1, -1, -1):
        best[x], move[x] = best[x + 1] + float(ink[x]), ("skip",)
        if not cols[x]:
            continue                                  # letters start on ink
        for ch, t in font.templates:
            tw = t.shape[1]
            if x + tw > w or best[x + tw] == inf:
                continue
            miss = int((mask[:, x:x + tw] != t).sum())
            if miss > max(1, int(t.sum()) // 10):
                continue
            c = best[x + tw] + miss + 0.3
            if c < best[x]:
                best[x], move[x] = c, ("g", ch, tw)
    # walk the best path
    tokens, x = [], 0
    while x < w:
        m = move[x]
        if m[0] == "g":
            tokens.append(("g", m[1], x, x + m[2]))
            x += m[2]
        else:
            if cols[x]:
                if tokens and tokens[-1][0] == "u" and tokens[-1][2] == x:
                    tokens[-1] = ("u", tokens[-1][1], x + 1)
                else:
                    tokens.append(("u", x, x + 1))
            x += 1
    text, prev_end = [], None
    for tok in tokens:
        start = tok[2] if tok[0] == "g" else tok[1]
        end = tok[3] if tok[0] == "g" else tok[2]
        if prev_end is not None and start - prev_end >= SPACE_GAP:
            text.append(" ")
        text.append(tok[1] if tok[0] == "g" else "?")
        prev_end = end
    return Read("".join(text), tokens)


def read_name(native: np.ndarray, anchor: tuple[int, int], font: MapFont) -> tuple[Read, Read, list]:
    masks = name_lines(native, anchor)
    street, place = (decode(m, font) for m in masks)
    return street, place, masks


def full_name(street: str, place: str) -> str:
    if street and place:
        return f"{street}: {place}"
    return street or place


# ---------------------------------------------------------------- teaching
def learn(mask: np.ndarray, typed: str, font: MapFont) -> dict[str, list[str]]:
    """Line the typed name up with the picture; return new letter shapes.
    Raises ValueError when it can't be lined up."""
    tokens = decode(mask, font).tokens
    chars = [c for c in typed if not c.isspace()]
    memo: dict = {}

    def align(ti: int, j: int):
        if ti == len(tokens):
            return [] if j == len(chars) else None
        key = (ti, j)
        if key in memo:
            return memo[key]
        tok = tokens[ti]
        res = None
        if tok[0] == "g":
            if j < len(chars) and chars[j] == tok[1]:
                rest = align(ti + 1, j + 1)
                res = None if rest is None else rest
        else:
            for k in range(1, min(8, len(chars) - j) + 1):
                rest = align(ti + 1, j + k)
                if rest is not None:
                    res = [(tok, chars[j:j + k])] + rest
                    break
        memo[key] = res
        return res

    plan = align(0, 0)
    if plan is None:
        raise ValueError("couldn't line that name up with the minimap")
    learned: dict[str, list[str]] = {}
    for (_u, x0, x1), want in plan:
        region = mask[:, x0:x1]
        segs = _segments(region)
        if len(want) == 1:
            pieces = [(0, region.shape[1])]
        elif len(segs) == len(want):
            pieces = segs
        else:
            continue                                  # can't split it safely yet
        for ch, (a, b) in zip(want, pieces):
            learned.setdefault(ch, []).append(G.spec(_trim(region[:, a:b])))
    return learned


def _segments(m: np.ndarray) -> list[tuple[int, int]]:
    cols = m.any(axis=0)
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


def _trim(m: np.ndarray) -> np.ndarray:
    cols = np.where(m.any(axis=0))[0]
    return m[:, cols[0]:cols[-1] + 1] if len(cols) else m


DEFAULT_LEARNED = G.load_learned(Path(__file__).parent / "assets" / "map_glyphs_default.json")


def load(path: Path) -> MapFont:
    return MapFont(G.load_learned(path))


def save(path: Path, font: MapFont) -> None:
    G.save_learned(path, font.learned)
