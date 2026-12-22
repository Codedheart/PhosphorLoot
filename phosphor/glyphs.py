"""Glyph bitmaps for the in-game message font, at native 1080p scale.

Each glyph is 14 rows tall (one message line: 1 blank row, 9 cap rows,
descenders, spacing) and as wide as its ink. '#' = ink.

Harvested from the user's 4K screenshots (Deep Passage, Dec 2026): all ten
digits and the letters seen so far. Missing letters are learned in the app.
Glyphs the user teaches in the app are saved to %APPDATA%\\PhosphorLoot\\glyphs.json
and loaded on top of these.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

BUILTIN: dict[str, str] = {
    'C': '......./..###../.#...#./#.....#/#....../#....../#....../#.....#/.#...#./..###../......./......./......./.......',   # taught in-app (Decayed Charm, Golden Stirge, White Potion)
    'D': '......./#####../#....#./#.....#/#.....#/#.....#/#.....#/#.....#/#....#./#####../......./......./......./.......',   # taught in-app (Decayed Charm, Golden Stirge, White Potion)
    'S': '....../.####./#....#/#....#/#...../.####./.....#/#....#/#....#/.####./....../....../....../......',   # taught in-app (Decayed Charm, Golden Stirge, White Potion)
    'U': '......./#.....#/#.....#/#.....#/#.....#/#.....#/#.....#/#.....#/.#...#./..###../......./......./......./.......',   # taught in-app (Decayed Charm, Golden Stirge, White Potion)
    'W': '.........../#....#....#/#...#.#...#/#...#.#..#./.#..#.#..#./.#.#...#.#./.#.#...#.#./.#.#...#.#./..#.....#../..#.....#../.........../.........../.........../...........',   # taught in-app (Decayed Charm, Golden Stirge, White Potion)
    'y': '...../...../...../#...#/#...#/.#.#./.#.#./.#.#./..#../..#../..#../.#.../...../.....',   # taught in-app (Decayed Charm, Golden Stirge, White Potion)
    '5': '...../.####/.#.../#..../####./#...#/....#/....#/#...#/.###./...../...../...../.....',   # You have gained mesos (+569)
    '6': '...../.###./#...#/#..../#.##./##..#/#...#/#...#/#...#/.###./...../...../...../.....',   # You have gained mesos (+569)
    '9': '...../.###./#...#/#...#/#...#/#..##/.##.#/....#/#...#/.###./...../...../...../.....',   # You have gained mesos (+569)
    'g': '...../...../...../.##.#/#..##/#...#/#...#/#...#/#..##/.#..#/....#/####./...../.....',   # You have gained mesos (+569)
    'h': '...../#..../#..../#.##./##..#/#...#/#...#/#...#/#...#/#...#/...../...../...../.....',   # You have gained mesos (+569)
    'm': '........./........./........./#.##..##./##..##..#/#...#...#/#...#...#/#...#...#/#...#...#/#...#...#/........./........./........./.........',   # You have gained mesos (+569)
    '-': '.../.../.../.../.../.../###/.../.../.../.../.../.../...',   # Black Green-Li... (Equip)
    'L': '....../#...../#...../#...../#...../#...../#...../#...../#...../######/....../....../....../......',   # Black Green-Li... (Equip)
    'k': '...../#..../#..../#...#/#..#./#.#../###../#..#./#..#./#...#/...../...../...../.....',   # Black Green-Li... (Equip)
    'l': './#/#/#/#/#/#/#/#/#/./././.',   # Black Green-Li... (Equip)
    'p': '...../...../...../#.##./##..#/#...#/#...#/#...#/##..#/#.##./#..../#..../...../.....',   # Black Green-Li... (Equip)
    'q': '...../...../...../.##.#/#..##/#...#/#...#/#...#/#..##/.##.#/....#/....#/...../.....',   # Black Green-Li... (Equip)
    "'": './#/#/#/./././././././././.',
    '(': '.../..#/.#./.#./#../#../#../#../#../.#./.#./..#/.../...',
    ')': '.../#../.#./.#./..#/..#/..#/..#/..#/.#./.#./#../.../...',
    '+': '...../...../...../..#../..#../#####/..#../..#../...../...../...../...../...../.....',
    '.': './././././././././#/./././.',
    '0': '...../.###./#...#/#...#/#...#/#...#/#...#/#...#/#...#/.###./...../...../...../.....',
    '1': '.../..#/.##/#.#/..#/..#/..#/..#/..#/..#/.../.../.../...',
    '2': '...../.###./#...#/....#/....#/...#./...#./..#../.#.../#####/...../...../...../.....',
    '3': '...../.###./#...#/....#/....#/..##./....#/....#/#...#/.###./...../...../...../.....',
    '4': '...../...#./..##./..##./.#.#./.#.#./#..#./#####/...#./...#./...../...../...../.....',
    '7': '...../#####/...#./...#./..#../..#../..#../.#.../.#.../.#.../...../...../...../.....',
    '8': '...../.###./#...#/#...#/#...#/.###./#...#/#...#/#...#/.###./...../...../...../.....',
    'A': '......./...#.../..#.#../..#.#../..#.#../.#...#./.#####./.#...#./#.....#/#.....#/......./......./......./.......',
    'B': '....../#####./#....#/#....#/#....#/######/#....#/#....#/#....#/#####./....../....../....../......',
    'E': '....../######/#...../#...../#...../######/#...../#...../#...../######/....../....../....../......',
    'G': '......./..###../.#...#./#.....#/#....../#...###/#.....#/#.....#/.#...#./..###../......./......./......./.......',
    'P': '....../#####./#....#/#....#/#....#/#####./#...../#...../#...../#...../....../....../....../......',
    'R': '......./######./#.....#/#.....#/#.....#/######./#...#../#....#./#....#./#.....#/......./......./......./.......',
    'T': '......./#######/...#.../...#.../...#.../...#.../...#.../...#.../...#.../...#.../......./......./......./.......',
    'X': '......./#.....#/.#...#./.#...#./..#.#../...#.../..#.#../.#...#./.#...#./#.....#/......./......./......./.......',
    'Y': '......./#.....#/.#...#./.#...#./..#.#../...#.../...#.../...#.../...#.../...#.../......./......./......./.......',
    'a': '...../...../...../.###./#...#/....#/.####/#...#/#..##/.##.#/...../...../...../.....',
    'c': '..../..../..../.##./#..#/#.../#.../#.../#..#/.##./..../..../..../....',
    'd': '...../....#/....#/.##.#/#..##/#...#/#...#/#...#/#...#/.####/...../...../...../.....',
    'e': '...../...../...../.###./#...#/#...#/#####/#..../#...#/.###./...../...../...../.....',
    'f': '.../..#/.#./###/.#./.#./.#./.#./.#./.#./.../.../.../...',
    'i': './#/./#/#/#/#/#/#/#/./././.',
    'n': '...../...../...../#.##./##..#/#...#/#...#/#...#/#...#/#...#/...../...../...../.....',
    'o': '...../...../...../.###./#...#/#...#/#...#/#...#/#...#/.###./...../...../...../.....',
    'r': '.../.../.../#.#/##./#../#../#../#../#../.../.../.../...',
    's': '...../...../...../.###./#...#/#..../.###./....#/#...#/.###./...../...../...../.....',
    't': '.../.#./.#./###/.#./.#./.#./.#./.#./.##/.../.../.../...',
    'u': '...../...../...../#...#/#...#/#...#/#...#/#...#/#...#/.####/...../...../...../.....',
    'v': '...../...../...../#...#/#...#/.#.#./.#.#./.#.#./..#../..#../...../...../...../.....',
    'x': '...../...../...../#...#/.#.#./.#.#./..#../.#.#./.#.#./#...#/...../...../...../.....',
}
GUESSED: set[str] = set()    # drawn by hand, not seen in game yet (none left)


def bitmap(spec: str) -> np.ndarray:
    return np.array([[ch == "#" for ch in row] for row in spec.split("/")], dtype=bool)


def spec(bmp: np.ndarray) -> str:
    return "/".join("".join("#" if v else "." for v in row) for row in bmp)


def key(bmp: np.ndarray) -> bytes:
    b = np.asarray(bmp, dtype=bool)
    return b.shape[0].to_bytes(2, "little") + b.shape[1].to_bytes(2, "little") + np.packbits(b).tobytes()


TABLE: dict[bytes, str] = {}
FUZZY: list[tuple[str, np.ndarray, bool]] = []    # (char, bitmap, guessed)


def merged(*sources: dict[str, list[str]] | None) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for src in sources:
        for ch, specs in (src or {}).items():
            out.setdefault(ch, [])
            out[ch] += [s for s in specs if s not in out[ch]]
    return out


def rebuild(learned: dict[str, list[str]] | None = None) -> None:
    """(Re)build lookup tables from the built-ins, the variants that ship with
    the app (assets/glyphs_default.json: how letters really look in game, so a
    fresh install reads as well as a taught one) and anything taught on this PC.
    ``learned`` maps a char to one or more glyph specs."""
    TABLE.clear()
    FUZZY.clear()
    learned = merged(DEFAULT_LEARNED, learned)
    for ch, s in BUILTIN.items():
        if ch in GUESSED and learned.get(ch):
            continue                     # the real thing beats our guess
        b = bitmap(s)
        TABLE[key(b)] = ch
        FUZZY.append((ch, b, ch in GUESSED))
    for ch, specs in learned.items():
        for s in specs:
            b = bitmap(s)
            TABLE[key(b)] = ch
            FUZZY.append((ch, b, False))


def fuzzy_match(bmp: np.ndarray, fuzzy=None) -> str | None:
    """Closest glyph of the same size, if it's clearly the closest and only a
    few pixels off (a speck of background, a rope pixel)."""
    fuzzy = FUZZY if fuzzy is None else fuzzy
    best, second, best_ch = 1 << 30, 1 << 30, None
    for ch, b, guessed in fuzzy:
        if b.shape != bmp.shape:
            continue
        d = int((b != bmp).sum())
        if d < best:
            best, second, best_ch = d, best, ch
        elif d < second:
            second = d
    if best_ch is None:
        return None
    ink = max(int(bmp.sum()), 1)
    limit = max(1, ink // 10)
    if any(ch == best_ch and g for ch, _b, g in fuzzy):
        limit = max(limit, 4)            # our drawn digits may be a little off
    if best <= limit and second - best >= 2:
        return best_ch
    return None


def load_learned(path: Path) -> dict[str, list[str]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {str(k): [str(s) for s in v] for k, v in data.items() if isinstance(v, list)}
    except (OSError, ValueError, AttributeError):
        return {}


DEFAULT_LEARNED = load_learned(Path(__file__).parent / "assets" / "glyphs_default.json")


def save_learned(path: Path, learned: dict[str, list[str]]) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(learned, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


rebuild()
