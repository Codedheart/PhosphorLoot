"""One play session: kills, party shares, pickups and rates."""
from __future__ import annotations

import csv
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import messages as M
from .monsters import MonsterBook
from .names import ItemBook
from .tracker import Emitted


@dataclass
class Kill:
    t: float
    value: int
    factor: float
    name: str | None
    map: str = ""


@dataclass
class ItemTally:
    name: str
    category: str = ""
    qty: int = 0
    pickups: int = 0


@dataclass
class Session:
    monsters: MonsterBook
    items_book: ItemBook
    map_name: str = "This map"
    log_path: Path | None = None
    clock: callable = time.monotonic
    started: float = 0.0
    paused_at: float | None = None
    paused_total: float = 0.0
    kills: list[Kill] = field(default_factory=list)
    share_count: int = 0
    share_exp: int = 0
    own_exp: int = 0
    bonus_exp: int = 0
    mesos: int = 0
    items: dict[str, ItemTally] = field(default_factory=dict)
    last_kill: Kill | None = None
    # Idle pause: the clock only runs while EXP keeps coming. After
    # ``idle_sec`` without any EXP line (yours or a party share) you're out
    # of combat - AFK, in town, shopping - and the clock stops until the next
    # EXP. 0 = off (the clock always runs, like a stopwatch).
    idle_sec: float = 10.0
    active: float = 0.0
    last_exp_at: float | None = None

    def __post_init__(self) -> None:
        self.started = self.clock()

    # ---------------------------------------------------------------- time
    def elapsed(self) -> float:
        end = self.paused_at if self.paused_at is not None else self.clock()
        if self.idle_sec <= 0:
            return max(0.0, end - self.started - self.paused_total)
        gap = 0.0 if self.last_exp_at is None else min(max(0.0, end - self.last_exp_at), self.idle_sec)
        return self.active + gap

    @property
    def idle(self) -> bool:
        """Out of combat: no EXP for ``idle_sec`` (the clock is stopped)."""
        if self.idle_sec <= 0 or self.paused:
            return False
        return self.last_exp_at is None or self.clock() - self.last_exp_at > self.idle_sec

    def _saw_exp(self) -> None:
        now = self.clock()
        if self.last_exp_at is not None:
            self.active += min(max(0.0, now - self.last_exp_at), self.idle_sec)
        self.last_exp_at = now

    def set_idle(self, seconds: float) -> None:
        """Change the idle timeout without losing the time counted so far."""
        now = self.paused_at if self.paused_at is not None else self.clock()
        self.active = self.elapsed()
        self.started = now - self.active          # so switching it off continues from here
        self.paused_total = 0.0
        self.last_exp_at = None if seconds > 0 else self.last_exp_at
        self.idle_sec = float(seconds)

    def pause(self, on: bool) -> None:
        if on and self.paused_at is None:
            now = self.clock()
            if self.idle_sec > 0:
                self.active = self.elapsed()          # bank the time up to now
                self.last_exp_at = None
            self.paused_at = now
        elif not on and self.paused_at is not None:
            self.paused_total += self.clock() - self.paused_at
            self.paused_at = None

    @property
    def paused(self) -> bool:
        return self.paused_at is not None

    def per_hour(self, n: float) -> float:
        h = self.elapsed() / 3600
        return n / h if h > 1 / 120 else 0.0

    # ---------------------------------------------------------------- events
    def handle(self, em: Emitted) -> None:
        if self.paused:
            return
        ev = em.event
        if isinstance(ev, (M.Exp, M.PartyBonus)):
            self._saw_exp()
        if isinstance(ev, M.Exp):
            if ev.own:
                self._own_kill(ev.amount)
            else:
                self.share_count += 1
                self.share_exp += ev.amount
                self._log("share", "", ev.amount)
        elif isinstance(ev, M.PartyBonus):
            self.bonus_exp += ev.amount
            self._log("party_bonus", "", ev.amount)
        elif isinstance(ev, M.Pickup):
            name = self.items_book.resolve(ev.name, self.map_name, sure=em.confidence >= 0.95)
            tally = self.items.setdefault(name, ItemTally(name, ev.category))
            tally.qty += ev.qty
            tally.pickups += 1
            tally.category = tally.category or ev.category
            self._merge_cut_names()
            self._log("pickup", name, ev.qty, ev.category)
        elif isinstance(ev, M.Meso):
            self.mesos += ev.amount
            self._log("meso", "", ev.amount)

    def _own_kill(self, value: int) -> None:
        name, new_factor = self.monsters.see_kill(value, self.map_name)
        f = self.monsters.factor.get(self.map_name, 1.0)
        k = Kill(self.clock(), value, f, name, self.map_name)
        self.kills.append(k)
        self.own_exp += value
        self.last_kill = k
        if new_factor is not None:
            # the party changed: kills since then can be named with the new factor
            for old in self.kills[-12:]:
                if old.name is None and old.map == self.map_name:
                    n = self.monsters.name(old.value, self.map_name, new_factor)
                    if n:
                        old.name, old.factor = n, new_factor
        self._log("kill", name or "", value)

    # ---------------------------------------------------------------- user input
    def name_value(self, value: int, name: str) -> None:
        """The user names the monster behind an unnamed EXP value."""
        self.monsters.label(value, name, self.map_name)
        self.monsters.save()
        for k in self.kills:
            if k.name is None and k.map == self.map_name:
                k.name = self.monsters.name(k.value, self.map_name, k.factor)

    def name_item(self, shown: str, full: str) -> None:
        self.items_book.learn(full, self.map_name)
        self.items_book.save()
        self._merge_cut_names()

    def rename_item(self, old_shown: str, new_shown: str) -> None:
        """A pickup was misread; the user corrected the line in Teach."""
        old = self.items_book.lookup(old_shown, self.map_name) or old_shown
        if old not in self.items:
            return
        src = self.items.pop(old)
        new = self.items_book.resolve(new_shown, self.map_name)
        dst = self.items.setdefault(new, ItemTally(new, src.category))
        dst.qty += src.qty
        dst.pickups += src.pickups

    def set_map(self, name: str) -> None:
        self.map_name = name.strip() or "This map"

    def _merge_cut_names(self) -> None:
        for key in [k for k in self.items if k not in self.items_book.names or k.endswith("...")]:
            full = self.items_book.lookup(key, self.map_name)
            if full and full != key:
                src = self.items.pop(key)
                dst = self.items.setdefault(full, ItemTally(full, src.category))
                dst.qty += src.qty
                dst.pickups += src.pickups
                dst.category = dst.category or src.category

    # ---------------------------------------------------------------- views
    def kill_rows(self) -> list[tuple[str, int, int | None]]:
        """(label, kills, value-if-unnamed) sorted by kills."""
        named: dict[str, int] = {}
        unnamed: dict[int, int] = {}
        for k in self.kills:
            if k.name:
                named[k.name] = named.get(k.name, 0) + 1
            else:
                unnamed[k.value] = unnamed.get(k.value, 0) + 1
        rows = [(n, c, None) for n, c in named.items()]
        rows += [(f"? {v} EXP", c, v) for v, c in unnamed.items()]
        return sorted(rows, key=lambda r: -r[1])

    def item_rows(self) -> list[ItemTally]:
        return sorted(self.items.values(), key=lambda t: -t.qty)

    @property
    def own_kills(self) -> int:
        return len(self.kills)

    # ---------------------------------------------------------------- log
    def _log(self, kind: str, name: str, amount: int, category: str = "") -> None:
        if not self.log_path:
            return
        new = not self.log_path.exists()
        try:
            with self.log_path.open("a", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                if new:
                    w.writerow(["time", "map", "kind", "name", "amount", "category"])
                w.writerow([time.strftime("%Y-%m-%d %H:%M:%S"), self.map_name, kind, name, amount, category])
        except OSError:
            pass
