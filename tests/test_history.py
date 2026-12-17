"""Training history: stretches per map, shared with Phosphor XP."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phosphor import history, messages as M, shared  # noqa: E402
from phosphor.monsters import MonsterBook  # noqa: E402
from phosphor.names import ItemBook  # noqa: E402
from phosphor.session import Session  # noqa: E402
from phosphor.tracker import Emitted  # noqa: E402


class Clock:
    def __init__(self): self.t = 0.0
    def __call__(self): return self.t


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("PHOSPHOR_SHARED", str(tmp_path))
    return tmp_path


def fight(s, clk, seconds, every=5, value=84):
    for _ in range(int(seconds / every)):
        clk.t += every
        s.handle(Emitted(clk.t, M.Exp(value, True), "", 1))


def test_a_stretch_on_a_map_is_saved_with_only_its_own_numbers(folder):
    clk = Clock()
    s = Session(MonsterBook(), ItemBook(), map_name="Ant Tunnel", clock=clk)
    fight(s, clk, 120)                               # 24 kills before the mark
    m = history.mark(s)
    fight(s, clk, 600)                               # 120 kills
    s.handle(Emitted(clk.t, M.Meso(500), "", 2))
    s.handle(Emitted(clk.t, M.Pickup("Decayed Charm", 3, "Etc"), "", 3))
    rec = history.save(s, m)
    assert rec["kills"] == 120 and rec["exp"] == 120 * 84 and rec["mesos"] == 500
    assert rec["drops"] == {"Decayed Charm": 3} and rec["map"] == "Ant Tunnel"
    assert abs(rec["active_sec"] - 600) < 1
    assert shared.read(history.FILE)[0]["kills"] == 120


def test_walking_through_a_map_is_not_saved(folder):
    clk = Clock()
    s = Session(MonsterBook(), ItemBook(), clock=clk)
    m = history.mark(s)
    fight(s, clk, 30)
    assert history.save(s, m) is None
    assert shared.read(history.FILE) == []


def test_level_percent_from_xp_samples_across_a_level_up():
    samples = [{"t": 100, "lv": 30, "pct": 90.0}, {"t": 160, "lv": 30, "pct": 96.0},
               {"t": 220, "lv": 31, "pct": 2.5}]
    assert history.level_pct(100, 220, samples) == pytest.approx(12.5)
    assert history.level_pct(100, 220, samples[:1]) is None            # XP wasn't running
    no_lv = [{"t": 100, "lv": None, "pct": 90.0}, {"t": 220, "lv": None, "pct": 2.5}]
    assert history.level_pct(100, 220, no_lv) is None                  # can't tell how far


def test_maps_summarise_their_runs(folder):
    for start, kills, active in ((1000, 100, 1800), (5000, 300, 3600)):
        shared.append(history.FILE, {"app": "loot", "start": start, "end": start + active, "map": "Ant Tunnel",
                                     "active_sec": active, "kills": kills, "exp": kills * 50, "mesos": kills * 10,
                                     "drops": {"Decayed Charm": kills // 10}})
    shared.append(history.FILE, {"app": "loot", "start": 9000, "end": 9600, "map": "Deep Passage",
                                 "active_sec": 600, "kills": 50, "exp": 0, "mesos": 0})
    for t, pct in ((5000, 10.0), (8600, 16.0)):
        shared.append(history.XP_FILE, {"t": t, "lv": 40, "pct": pct})
    maps = history.load()
    assert [m.name for m in maps] == ["Deep Passage", "Ant Tunnel"]           # last played first
    ant = maps[1]
    assert ant.per_hour("kills") == pytest.approx(400 / 1.5)
    assert ant.lv_per_hour == pytest.approx(6.0)                              # only the run XP saw
    assert ant.drops_per_100() == [("Decayed Charm", 10.0)]
