"""Item names: learns full names from pickups, fixes misreads, fills in cut-off ones.

Two things go wrong with names read off the screen:
  * Over a busy background a letter or two can be misread ("Decayed Charn",
    "Decayed Cr arm"). A name only becomes "known" after it has been read
    the same way twice; a read that's within a couple of letters of a known
    name is that name.
  * The game cuts long names to about 15 characters plus "...", e.g.
    "Giant Tree's Ro...". Whenever such an item is picked up in full we
    remember it; a cut-off name is then matched against what we know,
    preferring items already seen on the current map.

Nothing here comes from outside the user's own game screen.
"""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from pathlib import Path

CLOSE = 0.87          # this similar (0-1) to a known name = a misread of it
CONFIRM = 2           # sightings before a new full name counts as known


def _norm(s: str) -> str:
    return "".join(s.split()).lower()


def matches(stem: str, full: str) -> bool:
    """Does the visible part (maybe with '?' for unreadable letters) start ``full``?"""
    a, b = _norm(stem), _norm(full)
    if len(a) > len(b):
        return False
    return all(x == y or x == "?" for x, y in zip(a, b))


def closeness(a: str, b: str) -> float:
    a, b = _norm(a), _norm(b)
    if not a or not b:
        return 0.0
    if len(a) == len(b):
        same = sum(x == y or "?" in (x, y) for x, y in zip(a, b)) / len(a)
        if same == 1.0:
            return 1.0
    else:
        same = 0.0
    sm = SequenceMatcher(None, a, b, autojunk=False)
    ratio = max(sm.ratio(), same)
    # a smudged first letter often reads as two or three bits ("l .oecayed"):
    # count it as close when nearly all of the shorter name is there in order
    if abs(len(a) - len(b)) <= 4 and ratio >= 0.8:
        blocks = [m for m in sm.get_matching_blocks() if m.size]
        shared = sum(m.size for m in blocks)
        ends_agree = bool(blocks) and blocks[-1].a + blocks[-1].size >= len(a) - 1 \
            and blocks[-1].b + blocks[-1].size >= len(b) - 1
        if ends_agree and shared / min(len(a), len(b)) >= 0.9:
            return max(ratio, CLOSE)
    return ratio


class ItemBook:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self.names: set[str] = set()
        self.pending: Counter = Counter()                          # unconfirmed full names
        self.seen_on: dict[str, Counter] = defaultdict(Counter)    # map -> name counts
        if path:
            self._load()

    # ---------------------------------------------------------------- storage
    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self.names = {str(n) for n in data.get("names", [])}
        self.pending = Counter({str(k): int(v) for k, v in data.get("pending", {}).items()})
        for m, counts in data.get("seen_on", {}).items():
            self.seen_on[m] = Counter({str(k): int(v) for k, v in counts.items()})
        self.tidy()

    def save(self) -> None:
        if not self.path:
            return
        data = {"names": sorted(self.names),
                "pending": dict(self.pending.most_common(200)),
                "seen_on": {m: dict(c) for m, c in self.seen_on.items()}}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def _count(self, name: str) -> int:
        return sum(c[name] for c in self.seen_on.values())

    def tidy(self) -> None:
        """Fold misread names (from older versions) into the name they're a
        misread of: the one seen far more often."""
        names = sorted(self.names, key=self._count, reverse=True)
        keep: list[str] = []
        for n in names:
            bad = "?" in n or n.startswith(".") or len(_norm(n)) < 3
            target = next((k for k in keep if closeness(n, k) >= CLOSE), None)
            if target is None and not bad:
                keep.append(n)
                continue
            for c in self.seen_on.values():         # move its sightings over
                if n in c:
                    if target:
                        c[target] += c[n]
                    del c[n]
        self.names = set(keep)

    # ---------------------------------------------------------------- logic
    def _add_full(self, full: str) -> None:
        """A full name is known now: cut-off names of it are no longer needed."""
        self.names.add(full)
        for cut in [n for n in self.names if n.endswith("...") and matches(n[:-3].rstrip(), full)]:
            self.names.discard(cut)
            for c in self.seen_on.values():
                if cut in c:
                    c[full] += c.pop(cut)

    def _closest(self, name: str) -> str | None:
        cut = name.endswith("...")
        best, score = None, 0.0
        for k in self.names:
            if k.endswith("...") != cut:
                continue
            s = closeness(name, k)
            if s > score:
                best, score = k, s
        if score >= CLOSE:
            return best
        # the start of the line was covered or faded ("????ed Charm", ".. +ed Charm"):
        # a clean tail of 6+ letters that ends exactly one known name
        tail = _norm(re.split(r"[?+.()']", name.rstrip("."))[-1])
        if len(tail) >= 6 and not cut:
            hits = [k for k in self.names if not k.endswith("...") and _norm(k).endswith(tail)]
            if len(hits) == 1:
                return hits[0]
        return None

    def _cut_candidates(self, stem: str, map_name: str) -> list[str]:
        cands = [n for n in self.names if not n.endswith("...") and matches(stem, n)]
        if not cands:                              # a misread letter in the visible part
            n = len(_norm(stem))
            cands = [k for k in self.names
                     if not k.endswith("...") and len(_norm(k)) >= n and closeness(stem, _norm(k)[:n]) >= CLOSE]
        here = self.seen_on.get(map_name, Counter())
        cands.sort(key=lambda k: (here[k], self._count(k)), reverse=True)
        return cands

    def resolve(self, shown: str, map_name: str = "", sure: bool = True) -> str:
        """Best name for a name as read. Learns full names as a side effect:
        right away when the read was clean (``sure``), else after it's been
        read the same way twice."""
        truncated = shown.endswith("...")
        stem = shown[:-3].rstrip() if truncated else shown
        if not truncated:
            if stem in self.names:
                self.seen_on[map_name][stem] += 1
                return stem
            close = self._closest(stem)
            if close:
                self.seen_on[map_name][close] += 1
                return close
            if "?" not in stem:
                self.pending[stem] += CONFIRM if sure else 1
                if self.pending[stem] >= CONFIRM:
                    del self.pending[stem]
                    self._add_full(stem)
                    self.seen_on[map_name][stem] += 1
            return stem
        cands = self._cut_candidates(stem, map_name)
        if not cands:
            # never seen in full: remember the cut-off name itself, and fold
            # misreads of it into it ("Golc.len Stirge..." -> "Golden Stirge...")
            if shown in self.names:
                self.seen_on[map_name][shown] += 1
                return shown
            close = self._closest(shown)
            if close:
                self.seen_on[map_name][close] += 1
                return close
            if "?" not in stem:
                self.pending[shown] += CONFIRM if sure else 1
                if self.pending[shown] >= CONFIRM:
                    del self.pending[shown]
                    self.names.add(shown)
                    self.seen_on[map_name][shown] += 1
            return shown
        if len(cands) > 1:
            here = self.seen_on.get(map_name, Counter())
            if here[cands[0]] == here[cands[1]] == 0:
                return shown          # can't tell them apart yet
        self.seen_on[map_name][cands[0]] += 1
        return cands[0]

    def learn(self, full: str, map_name: str = "") -> None:
        """The user typed the full name of an item."""
        full = full.strip()
        if full:
            self._add_full(full)
            self.pending.pop(full, None)
            self.seen_on[map_name][full] += 1

    def lookup(self, shown: str, map_name: str = "") -> str | None:
        """Like resolve(), but only answers when sure, and learns nothing."""
        if shown in self.names and not shown.endswith("..."):
            return shown
        if shown.endswith("...") or "?" in shown:
            stem = shown[:-3].rstrip() if shown.endswith("...") else shown
            cands = self._cut_candidates(stem, map_name) if shown.endswith("...") else \
                [n for n in self.names if matches(stem, n) and len(_norm(n)) == len(_norm(stem))]
            if len(cands) == 1:
                return cands[0]
            if not cands and shown in self.names:
                return shown
            here = self.seen_on.get(map_name, Counter())
            seen_here = [n for n in cands if here[n]]
            if len(seen_here) == 1:
                return seen_here[0]
            return self._closest(shown)
        return self._closest(shown)
