"""Which monster was that? Learned from the EXP your own kills give.

The kill message doesn't name the monster, only the EXP. Each monster
gives a fixed amount solo, and in a party everyone's share is scaled the
same way, so every monster's number moves by the same factor when the
party changes. We use that:

  * The user names a value once ("84 = Dark Stirge").
  * We keep a per-map scale factor (1.0 = when the names were given).
  * When kills start giving values nobody named, we look for one factor that
    turns several of them into known monsters at once. If one does, the
    party changed: we switch factor and those kills get their names.
"""
from __future__ import annotations

import json
from pathlib import Path

RECENT = 12          # unknown kills kept for working out a new party factor


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= max(1.0, 0.012 * max(a, b))


class MonsterBook:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self.labels: dict[str, dict[int, str]] = {}      # map -> base value -> name
        self.factor: dict[str, float] = {}               # map -> current scale (session only)
        self.recent_unknown: dict[str, list[int]] = {}
        if path:
            self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for m, labels in data.get("maps", {}).items():
            self.labels[m] = {int(v): str(n) for v, n in labels.items()}

    def save(self) -> None:
        if not self.path:
            return
        data = {"maps": {m: {str(v): n for v, n in sorted(lab.items())} for m, lab in self.labels.items()}}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    # ---------------------------------------------------------------- lookup
    def name(self, value: int, map_name: str, factor: float | None = None) -> str | None:
        f = self.factor.get(map_name, 1.0) if factor is None else factor
        for base, n in self.labels.get(map_name, {}).items():
            if _close(base * f, value):
                return n
        return None

    def label(self, value: int, name: str, map_name: str) -> None:
        """The user says a kill worth ``value`` EXP (right now) is ``name``."""
        f = self.factor.get(map_name, 1.0)
        base = round(value / f)
        lab = self.labels.setdefault(map_name, {})
        for b in [b for b, n in lab.items() if _close(b, base) or n == name]:
            del lab[b]
        lab[base] = name.strip()
        self.recent_unknown.get(map_name, []).clear()

    def forget(self, name: str, map_name: str) -> None:
        lab = self.labels.get(map_name, {})
        for b in [b for b, n in lab.items() if n == name]:
            del lab[b]

    # ---------------------------------------------------------------- kills
    def see_kill(self, value: int, map_name: str) -> tuple[str | None, float | None]:
        """Record an own kill. Returns (monster name or None, new factor if the
        party changed and we worked out the new factor, else None)."""
        n = self.name(value, map_name)
        if n is not None:
            self.recent_unknown.get(map_name, []).clear()
            return n, None
        recent = self.recent_unknown.setdefault(map_name, [])
        recent.append(value)
        del recent[:-RECENT]
        f = self._find_factor(recent, map_name)
        if f is not None:
            self.factor[map_name] = f
            recent.clear()
            return self.name(value, map_name), f
        return None, None

    def _find_factor(self, values: list[int], map_name: str) -> float | None:
        lab = self.labels.get(map_name)
        if not lab or len(values) < 3:
            return None
        cands = {v / base for v in set(values) for base in lab}
        best, best_hits = None, 0
        for f in cands:
            hits = [v for v in values if self.name(v, map_name, f)]
            distinct = len(set(hits))
            # two different monsters must both fit: with one, a new monster
            # would look exactly like a party change
            if distinct >= 2 and len(hits) >= 3 and len(hits) >= 0.7 * len(values) and len(hits) > best_hits:
                best, best_hits = f, len(hits)
        return best

    def known(self, map_name: str) -> list[tuple[int, str]]:
        f = self.factor.get(map_name, 1.0)
        return sorted(((round(b * f), n) for b, n in self.labels.get(map_name, {}).items()),
                      key=lambda t: t[0])

