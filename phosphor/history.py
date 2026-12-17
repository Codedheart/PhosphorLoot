"""Training history: one record per stretch of play on a map.

A stretch ends when the map changes, on "New session", and when the app
closes. Each one is appended to loot_sessions.jsonl in the shared Phosphor
folder (phosphor/shared.py), so it outlives the session on screen:

  {"app": "loot", "start": unix, "end": unix, "map": "...", "active_sec": 1234.5,
   "kills": 210, "exp": 18000, "mesos": 52000,
   "monsters": {"Dark Stirge": 180, "? 84 EXP": 30}, "drops": {"Decayed Charm": 41}}

If Phosphor XP is running too, it writes its level and % once a minute
(xp_samples.jsonl); the history window uses those to show % of a level per
hour for the same stretch.
"""
from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass

from . import shared

FILE = "loot_sessions.jsonl"
XP_FILE = "xp_samples.jsonl"
MIN_ACTIVE_SEC = 60            # shorter stretches (walking through a map) aren't worth keeping


@dataclass
class Mark:
    """Where a session's counters stood when a stretch began."""
    wall: float
    active: float
    kills: int
    exp: int
    mesos: int
    monsters: dict
    drops: dict


def _exp(s) -> int:
    return s.own_exp + s.share_exp + s.bonus_exp


def mark(session) -> Mark:
    return Mark(time.time(), session.elapsed(), session.own_kills, _exp(session), session.mesos,
                {label: n for label, n, _v in session.kill_rows()},
                {t.name: t.qty for t in session.item_rows()})


def record(session, since: Mark) -> dict | None:
    """The stretch from ``since`` to now, or None if it's too short to keep."""
    active = session.elapsed() - since.active
    kills = session.own_kills - since.kills
    if active < MIN_ACTIVE_SEC or kills <= 0:
        return None
    monsters = {label: n - since.monsters.get(label, 0) for label, n, _v in session.kill_rows()}
    drops = {t.name: t.qty - since.drops.get(t.name, 0) for t in session.item_rows()}
    return {"app": "loot", "start": round(since.wall, 1), "end": round(time.time(), 1),
            "map": session.map_name, "active_sec": round(active, 1), "kills": kills,
            "exp": _exp(session) - since.exp, "mesos": session.mesos - since.mesos,
            "monsters": {k: v for k, v in monsters.items() if v > 0},
            "drops": {k: v for k, v in drops.items() if v > 0}}


def save(session, since: Mark) -> dict | None:
    rec = record(session, since)
    if rec:
        shared.append(FILE, rec)
    return rec


# ---------------------------------------------------------------- reading
def level_pct(start: float, end: float, samples: list[dict]) -> float | None:
    """% of a level gained between two times, from Phosphor XP's samples."""
    inside = [s for s in samples if start - 90 <= s.get("t", 0) <= end + 90 and s.get("pct") is not None]
    if len(inside) < 2:
        return None
    a, b = inside[0], inside[-1]
    if a.get("lv") is not None and b.get("lv") is not None:
        return (b["lv"] - a["lv"]) * 100 + b["pct"] - a["pct"]
    if b["pct"] >= a["pct"]:
        return b["pct"] - a["pct"]
    return None                                  # levelled up but level unknown


@dataclass
class Run:
    rec: dict
    lv_pct: float | None          # % of a level gained (needs Phosphor XP)

    @property
    def hours(self) -> float:
        return max(self.rec["active_sec"], 1.0) / 3600

    def per_hour(self, key: str) -> float:
        return self.rec.get(key, 0) / self.hours

    @property
    def lv_per_hour(self) -> float | None:
        return None if self.lv_pct is None else self.lv_pct / self.hours


@dataclass
class MapSummary:
    name: str
    runs: list[Run]

    @property
    def hours(self) -> float:
        return sum(r.hours for r in self.runs)

    def per_hour(self, key: str) -> float:
        return sum(r.rec.get(key, 0) for r in self.runs) / max(self.hours, 1e-9)

    @property
    def lv_per_hour(self) -> float | None:
        known = [r for r in self.runs if r.lv_pct is not None]
        if not known:
            return None
        return sum(r.lv_pct for r in known) / sum(r.hours for r in known)

    @property
    def last(self) -> float:
        return max(r.rec["end"] for r in self.runs)

    def drops_per_100(self) -> list[tuple[str, float]]:
        kills = sum(r.rec["kills"] for r in self.runs)
        tot: dict[str, int] = defaultdict(int)
        for r in self.runs:
            for k, v in r.rec.get("drops", {}).items():
                tot[k] += v
        return sorted(((k, 100 * v / kills) for k, v in tot.items()), key=lambda kv: -kv[1])


def load() -> list[MapSummary]:
    """Every map with saved runs, most recently played first."""
    recs = [r for r in shared.read(FILE) if r.get("app") == "loot" and r.get("active_sec")]
    samples = shared.read(XP_FILE)
    by_map: dict[str, list[Run]] = defaultdict(list)
    for r in recs:
        by_map[r.get("map") or "?"].append(Run(r, level_pct(r["start"], r["end"], samples)))
    maps = [MapSummary(name, sorted(runs, key=lambda x: -x.rec["end"])) for name, runs in by_map.items()]
    return sorted(maps, key=lambda m: -m.last)
