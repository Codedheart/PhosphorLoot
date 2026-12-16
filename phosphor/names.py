"""Item names: learns full names from pickups and fills in cut-off ones.

The game cuts long names to about 15 characters plus "...", e.g.
"Giant Tree's Ro...". Whenever a short name is picked up in full we
remember it; a cut-off name is then matched against what we know,
preferring items already seen on the current map. Until a match exists,
the cut-off name is shown as-is and merged later when the full name shows up.
Nothing here comes from outside the user's own game screen.
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path


def _norm(s: str) -> str:
    return "".join(s.split()).lower()


def matches(stem: str, full: str) -> bool:
    """Does the visible part (maybe with '?' for unreadable letters) start ``full``?"""
    a, b = _norm(stem), _norm(full)
    if len(a) > len(b):
        return False
    return all(x == y or x == "?" for x, y in zip(a, b))


class ItemBook:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self.names: set[str] = set()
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
        for m, counts in data.get("seen_on", {}).items():
            self.seen_on[m] = Counter({str(k): int(v) for k, v in counts.items()})

    def save(self) -> None:
        if not self.path:
            return
        data = {"names": sorted(self.names),
                "seen_on": {m: dict(c) for m, c in self.seen_on.items()}}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    # ---------------------------------------------------------------- logic
    def resolve(self, shown: str, map_name: str = "") -> str:
        """Best full name for a name as shown. Learns full names as a side effect."""
        truncated = shown.endswith("...")
        stem = shown[:-3].rstrip() if truncated else shown
        if not truncated and "?" not in stem:
            self.names.add(stem)
            self.seen_on[map_name][stem] += 1
            return stem
        cands = [n for n in self.names if matches(stem, n) and (truncated or len(_norm(n)) == len(_norm(stem)))]
        if not cands:
            return shown
        if len(cands) > 1:
            here = self.seen_on.get(map_name, Counter())
            cands.sort(key=lambda n: (here[n], sum(c[n] for c in self.seen_on.values())), reverse=True)
            if here[cands[0]] == here[cands[1]] and here[cands[0]] == 0:
                return shown          # can't tell them apart yet
        self.seen_on[map_name][cands[0]] += 1
        return cands[0]

    def learn(self, full: str, map_name: str = "") -> None:
        """The user typed the full name of a cut-off item."""
        full = full.strip()
        if full:
            self.names.add(full)
            self.seen_on[map_name][full] += 1

    def lookup(self, shown: str, map_name: str = "") -> str | None:
        """Like resolve(), but only answers when sure, and learns nothing."""
        stem = shown[:-3].rstrip() if shown.endswith("...") else shown
        cands = [n for n in self.names if matches(stem, n)]
        if len(cands) == 1:
            return cands[0]
        here = self.seen_on.get(map_name, Counter())
        seen_here = [n for n in cands if here[n]]
        return seen_here[0] if len(seen_here) == 1 else None
