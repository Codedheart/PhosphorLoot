"""Follows message lines from frame to frame so each message counts once.

How the game shows messages (measured from a recording at 20 reads/s):
  * The column is a stack of fixed slots, 14 px apart. A new message always
    appears in the bottom slot and pushes every older line up one slot.
    Lines never slide part-way.
  * A line starts at full brightness and fades steadily (about 40 levels a
    second on a dark map) until it's gone after about 5 seconds.
  * Over a busy background a line can read differently from frame to frame
    ("Decayed Charm" / "Decayeu Clmarm"), so text alone can't tell us whether
    a line is the same one as last frame.

So each frame we work out how many slots the stack moved ("shift") by
comparing the *ink pictures* of the slots with last frame's, not the text:

    last frame (bottom-up)   A  B  C
    this frame               N  A  B  C      -> shift 1: N is new

The picture of a line stays the same when it moves up a slot, even when our
read of it doesn't. Two more rules settle repeats of identical messages:
  * nothing appears above the old lines (ink at the top has to come from
    somewhere), and
  * ink only fades: a line much brighter than the one it would be is new.

Each slot then carries one tracked message. A message is counted once,
after a few frames, using the read we saw most often.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from difflib import SequenceMatcher

import numpy as np

from . import messages
from .ocr import Line

MAX_WAIT_SEC = 1.2         # ...and at most this long hoping for a clean (exactly matched) read
SETTLE_SEC = 0.3           # collect a few reads before deciding what a message says
MAX_SHIFT = 4              # more new messages than this in 1/20 s doesn't happen
GLITCH_FRAMES = 3          # frames of nonsense before we accept a completely new column
FADED = 70                 # ink this weak is a line about to disappear
EMPTY_GRACE = 0.6          # a slot must be empty this long before its message is over


def present(line: Line) -> bool:
    """Is there a readable message in this slot (not empty, not background junk)?"""
    t = line.text
    known = sum(1 for c in t if c not in "? ")
    return known >= 4 and t.count("?") <= known


def similarity(a: str, b: str) -> float:
    if a == b:
        return 1.0
    if len(a) == len(b) and all(x == y or "?" in (x, y) for x, y in zip(a, b)):
        return 0.97
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def picture_distance(a: np.ndarray | None, b: np.ndarray | None) -> float:
    """0 = same ink picture, 1 = nothing in common. Lines are right-aligned,
    so pictures of the same message line up column for column."""
    ea = a is None or not a.any()
    eb = b is None or not b.any()
    if ea and eb:
        return 0.0
    if ea or eb:
        return 1.0
    inter = np.logical_and(a, b).sum()
    union = np.logical_or(a, b).sum()
    return 1.0 - inter / union


@dataclass
class Entry:
    id: int
    first_seen: float
    last_seen: float
    reads: Counter = field(default_factory=Counter)
    colours: Counter = field(default_factory=Counter)
    strength: float = 0.0
    emitted: bool = False
    counted: bool = True        # False for lines that were already there when we started
    bitmap: object = None       # ink mask of the cleanest read (for teaching the reader)
    best_unknown: int = 1 << 30

    weights: Counter = field(default_factory=Counter)   # read -> summed confidence

    @property
    def text(self) -> str:
        if not self.reads:
            return ""
        # the read that makes sense and was seen most *confidently*: a clean
        # read on a dark patch beats three smudged ones over a busy background
        def score(t):
            ok = messages.parse(t, "white") is not None
            return (ok, self.weights[t] - 2 * t.count("?"), self.reads[t])
        return max(self.reads, key=score)

    @property
    def confidence(self) -> float:
        """Average read quality of the current best read (1.0 = all exact)."""
        t = self.text
        return self.weights[t] / self.reads[t] if t and self.reads[t] else 0.0

    @property
    def colour(self) -> str:
        if not self.colours:
            return ""
        # yellow vs not-yellow is what matters
        return self.colours.most_common(1)[0][0]

    def add(self, line: Line, now: float) -> None:
        self.reads[line.text] += 1
        self.weights[line.text] += max(0.05, getattr(line, "quality", 1.0))
        q = line.text.count("?")
        if line.bitmap is not None and q <= self.best_unknown:
            self.bitmap, self.best_unknown = line.bitmap, q
        if line.colour:
            self.colours[line.colour] += 1
        self.strength = line.strength
        self.last_seen = now


@dataclass
class Emitted:
    time: float
    event: messages.Event
    text: str
    entry_id: int
    confidence: float = 1.0     # how cleanly the text was read (1.0 = every letter exact)


class Tracker:
    def __init__(self) -> None:
        self.slots: list[Entry | None] = []      # slot index -> message there
        self.prev: list[Line] | None = None      # last frame's lines (by slot)
        self.next_id = 1
        self.glitches = 0
        self.unreadable: list[Entry] = []        # lines we couldn't fully read (for Teach)
        self.last_shift = 0

    # ---------------------------------------------------------------- public
    def update(self, lines: list[Line], now: float) -> list[Emitted]:
        n = len(lines)
        out: list[Emitted] = []
        if self.prev is None or len(self.prev) != n:
            # first frame: whatever is on screen already happened, don't count it
            self.slots = [self._new(ln, now, counted=False) if present(ln) else None for ln in lines]
            self.prev = lines
            return out

        shift, cost, clash = self._best_shift(self.prev, lines)
        if clash:
            # the column looks nothing like last frame (a window dragged over
            # it, a loading screen...). Wait a few frames, then start over
            # without counting what's there.
            self.glitches += 1
            if self.glitches < GLITCH_FRAMES:
                return out
            out += self._finish([e for e in self.slots if e], now)
            self.slots = [self._new(ln, now, counted=False) if present(ln) else None for ln in lines]
            self.prev = lines
            self.glitches = 0
            return out
        self.glitches = 0
        self.last_shift = shift

        # move everything up by `shift`; messages pushed past the top are over
        if shift:
            pushed_out = self.slots[n - shift:]
            self.slots = [None] * shift + self.slots[:n - shift]
            out += self._finish([e for e in pushed_out if e], now)
        # new messages, oldest first (the higher of the new slots arrived first)
        for k in range(shift - 1, -1, -1):
            self.slots[k] = self._new(lines[k] if present(lines[k]) else None, now)

        for k, ln in enumerate(lines):
            e = self.slots[k]
            if present(ln):
                if e is None:
                    # ink where we had nothing: a faint old line becoming readable
                    e = self.slots[k] = self._new(ln, now, counted=False)
                else:
                    e.add(ln, now)
            elif e is not None and not self._ink(ln) and e.reads and now - e.last_seen > EMPTY_GRACE:
                out += self._finish([e], now)            # faded out
                self.slots[k] = None

        for e in sorted((e for e in self.slots if e), key=lambda e: e.id):
            ev = self._maybe_emit(e, now, final=False)
            if ev:
                out.append(ev)
        # What we compare the next frame with: this frame's pictures, except
        # where a slot was covered just now - keep its last good picture.
        held = [Line(k, "", "", 0.0) for k in range(n)]
        if shift:
            held[shift:] = self.prev[:n - shift]
        else:
            held = list(self.prev)
        self.prev = [ln if self._ink(ln) or not (self.slots[k] and self._ink(held[k])
                                                and now - self.slots[k].last_seen <= EMPTY_GRACE)
                     else held[k] for k, ln in enumerate(lines)]
        return out

    def flush(self, now: float) -> list[Emitted]:
        """Count whatever is still waiting (end of a replay)."""
        return self._finish([e for e in self.slots if e], now)

    # ---------------------------------------------------------------- shift
    @staticmethod
    def _ink(ln: Line) -> bool:
        return ln.bitmap is not None and bool(ln.bitmap.any())

    def _inked(self, lines: list[Line]) -> int:
        return sum(1 for ln in lines if self._ink(ln))

    def _best_shift(self, prev: list[Line], cur: list[Line]) -> tuple[int, float, bool]:
        n = len(cur)
        best = (0, float("inf"), False)
        for s in range(0, min(MAX_SHIFT, n) + 1):
            cost = 0.0
            both, dsum = 0, 0.0
            for i in range(n - s):
                a, b = prev[i], cur[i + s]
                if not self._ink(a) and i < len(self.slots) and self.slots[i] is not None:
                    # a message we know is there but couldn't see last frame
                    cost += 0.3
                    continue
                d = picture_distance(a.bitmap, b.bitmap)
                if present(a) and present(b):
                    both += 1
                    dsum += d
                # background junk and nearly-faded lines don't move with the stack: ignore them
                w = 1.0 if (present(a) or present(b)) else 0.0
                if self._ink(a) and not self._ink(b) and a.strength < FADED:
                    w = 0.3                             # an almost-faded line going out
                cost += w * d
                # ink only fades: much brighter than before means a different
                # line. (Not for junk: a sprite walking behind an empty slot
                # makes "brighter" nonsense that says nothing about the stack.)
                if self._ink(a) and present(b):
                    if b.strength > a.strength * 2 + 15:
                        cost += 2.0
                    elif b.strength > a.strength * 1.3 + 15:
                        cost += 1.0
            for j in range(s):                          # the new bottom lines
                ln = cur[j]
                if not self._ink(ln):
                    cost += 1.0                         # a new message with no ink? unlikely
                elif not present(ln):
                    cost += 0.9                         # background junk, not a message
                elif j + 1 < n and s < n and self._ink(cur[s]) and ln.strength + 15 < cur[s].strength:
                    cost += 0.7                         # new should be the freshest, not dimmer
                cost += 0.15                            # prefer fewer new lines when unsure
            if cost < best[1] - 1e-9:
                # "nothing lines up": several readable lines, all different pictures
                best = (s, cost, both >= 2 and dsum / both > 0.6)
        return best

    # ---------------------------------------------------------------- entries
    def _new(self, line: Line | None, now: float, counted: bool = True) -> Entry:
        e = Entry(self.next_id, now, now, counted=counted, emitted=not counted)
        self.next_id += 1
        if line is not None and present(line):
            e.add(line, now)
        return e

    def _finish(self, entries: list[Entry], now: float) -> list[Emitted]:
        out = []
        for e in sorted(entries, key=lambda e: e.id):
            ev = self._maybe_emit(e, now, final=True)
            if ev:
                out.append(ev)
        return out

    def _maybe_emit(self, e: Entry, now: float, final: bool) -> Emitted | None:
        if e.emitted:
            return None
        settled = final or now - e.first_seen >= SETTLE_SEC
        if not settled:
            return None
        text = e.text
        ev = messages.parse(text, e.colour)
        sure = e.confidence >= 0.9 and not messages.needs_better_read(ev, text)
        if ev is not None and (final or sure or now - e.first_seen >= MAX_WAIT_SEC):
            e.emitted = True
            if "?" in text:
                self._remember_unreadable(e)
            return Emitted(e.first_seen, ev, text, e.id, e.confidence)
        if final or (ev is None and now - e.first_seen >= 2.0):
            e.emitted = True
            self._remember_unreadable(e)
        return None

    def _remember_unreadable(self, e: Entry) -> None:
        if e.bitmap is None or not e.reads:
            return
        if any(u.text == e.text for u in self.unreadable):
            return
        self.unreadable.append(e)
        del self.unreadable[:-30]
