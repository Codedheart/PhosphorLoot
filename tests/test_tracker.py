"""Frame-to-frame tracking: every message counted exactly once.

Lines are built with real ink pictures (rendered from the game font), because
the tracker follows lines by their pictures, not by what the reader made of them.
"""
import random
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phosphor import glyphs as G  # noqa: E402
from phosphor.messages import Exp, PartyBonus, Pickup, parse  # noqa: E402
from phosphor.ocr import LINE_H, Line  # noqa: E402
from phosphor.tracker import Tracker  # noqa: E402

KILL = ("You received EXP (+84)", "white")
KILL2 = ("You received EXP (+183)", "white")
SHARE = ("You received EXP (+34)", "yellow")
BONUS17 = ("Bonus EXP for PARTY (+17)", "yellow")
BONUS10 = ("Bonus EXP for PARTY (+10)", "yellow")
ROOT = ("Giant Tree's Ro... x104 earned. (Etc)", "grey")
MESO = ("You have gained mesos (+118)", "white")
CHARM = ("Decayed Charm x1 earned. (Etc)", "grey")
SLOTS = 9
WIDTH = 320


def render(text: str) -> np.ndarray:
    """The ink picture of a message, right-aligned like in game."""
    cols = []
    for i, ch in enumerate(text):
        if ch == " ":
            cols.append(np.zeros((LINE_H, 4), bool))
            continue
        spec = G.BUILTIN.get(ch)
        if spec is None:
            continue
        if cols:
            cols.append(np.zeros((LINE_H, 1), bool))
        cols.append(G.bitmap(spec))
    pic = np.concatenate(cols, axis=1)
    out = np.zeros((LINE_H, WIDTH), bool)
    out[:, WIDTH - pic.shape[1]:] = pic
    return out


_PICS: dict[str, np.ndarray] = {}


def line(slot, msg, strength=250.0, shown=None, noise=None):
    """A line showing message ``msg``; ``shown`` = what the reader made of it."""
    if msg is None:
        return Line(slot, "", "", 0.0)
    text, colour = msg
    pic = _PICS.setdefault(text, render(text)).copy()
    if noise is not None:
        pic ^= noise
    return Line(slot, shown if shown is not None else text, colour, strength, [], pic)


def frame(*newest_first, strengths=None):
    lines = []
    for i in range(SLOTS):
        msg = newest_first[i] if i < len(newest_first) else None
        s = strengths[i] if strengths and i < len(strengths) else 250.0
        lines.append(line(i, msg, s))
    return lines


def run(frames, dt=0.05):
    tr = Tracker()
    events, t = [], 0.0
    for f in frames:
        events += [e.event for e in tr.update(f, t)]
        t += dt
    for _ in range(10):                       # let the last messages settle
        events += [e.event for e in tr.update(frames[-1], t)]
        t += dt
    return tr, events


def test_lines_already_on_screen_at_start_are_not_counted():
    _tr, ev = run([frame(BONUS17, KILL), frame(BONUS17, KILL)])
    assert ev == []


def test_kill_counts_once_even_when_read_many_times():
    _tr, ev = run([frame()] + [frame(BONUS17, KILL)] * 30)
    assert ev == [Exp(84, own=True), PartyBonus(17)]


def test_identical_kills_in_a_row_are_separate():
    frames = [frame(), frame(BONUS17, KILL), frame(BONUS17, KILL),
              frame(BONUS17, KILL, BONUS17, KILL), frame(BONUS17, KILL, BONUS17, KILL),
              frame(BONUS17, KILL, BONUS17, KILL, BONUS17, KILL)]
    _tr, ev = run(frames)
    assert ev.count(Exp(84, own=True)) == 3
    assert ev.count(PartyBonus(17)) == 3


def test_party_share_is_yellow_and_not_own():
    _tr, ev = run([frame(), frame(BONUS10, SHARE)])
    assert ev == [Exp(34, own=False), PartyBonus(10)]


def test_old_lines_fading_out_are_not_new_messages():
    frames = [frame(), frame(BONUS17, KILL, ROOT)] * 1 + [frame(BONUS17, KILL, ROOT)] * 8 + \
             [frame(BONUS17, KILL)] * 15 + [frame(BONUS17)] * 15 + [frame()] * 15
    _tr, ev = run(frames)
    assert sorted(map(repr, ev)) == sorted(map(repr, [Pickup("Giant Tree's Ro...", 104, "Etc"),
                                                      Exp(84, True), PartyBonus(17)]))


def test_misreads_on_a_busy_background_do_not_create_messages():
    def busy(shown):
        f = frame(BONUS17, CHARM)
        f[1] = line(1, CHARM, shown=shown)
        return f
    frames = [frame(), frame(BONUS17, CHARM)] + [busy("Decayeu Clmarm x1 earned. (Etc)"),
                                                 busy("Decayed Charm x1 earned. (Etc)"),
                                                 busy("..u received EXP (+183)"),
                                                 busy("Decaye+.. Charm x1 earned. (Etc)")] * 5
    _tr, ev = run(frames)
    assert ev == [Pickup("Decayed Charm", 1, "Etc"), PartyBonus(17)] or \
        ev == [PartyBonus(17), Pickup("Decayed Charm", 1, "Etc")]


def test_pickup_name_is_the_read_seen_most():
    blurry = line(0, ROOT, shown="Giai?t Tree's Ro... x104 ear?ed. (Etc)")
    blank = [line(i, None) for i in range(1, SLOTS)]
    frames = [frame(), [blurry] + blank, frame(ROOT), frame(ROOT), frame(ROOT)]
    _tr, ev = run(frames)
    assert ev == [Pickup("Giant Tree's Ro...", 104, "Etc")]


def test_new_lines_while_old_ones_fade_out_in_the_same_frame():
    # kill #1 fades for a few seconds; in the frame its picture vanishes at the
    # top, an identical kill #2 arrives at the bottom: brightness tells them apart
    frames = [frame()]
    for k in range(60):
        frames.append(frame(BONUS17, KILL, strengths=[250 - 3 * k, 250 - 3 * k]))
    frames.append(frame(BONUS17, KILL, BONUS17, KILL, strengths=[250, 250, 70, 70]))
    for k in range(10):
        frames.append(frame(BONUS17, KILL, strengths=[247 - 3 * k, 247 - 3 * k]))
    _tr, ev = run(frames)
    assert ev.count(Exp(84, True)) == 2 and ev.count(PartyBonus(17)) == 2


def test_a_covered_frame_does_not_recount():
    frames = [frame(), frame(BONUS17, KILL), frame(BONUS17, KILL), frame(),
              frame(BONUS17, KILL), frame(BONUS17, KILL)]
    _tr, ev = run(frames)
    assert ev == [Exp(84, True), PartyBonus(17)]


def test_window_over_the_column_does_not_double_count():
    junk = frame(CHARM, MESO, ROOT, KILL2, CHARM)
    frames = [frame(), frame(BONUS17, KILL)] + [frame(BONUS17, KILL)] * 5 + [junk] * 2 + \
             [frame(BONUS17, KILL)] * 5
    _tr, ev = run(frames)
    assert ev == [Exp(84, True), PartyBonus(17)]


def _simulate(seed, cover=0.03, smudge=0.06, seconds=90):
    """Messages pushed in at random, fading over ~5 s; random covered slots,
    misread letters and specks of background in the pictures."""
    rng = random.Random(seed)
    nprng = np.random.default_rng(seed)
    pool = [KILL2, MESO, CHARM, ROOT, BONUS17]
    life, dt, t = 5.0, 0.05, 0.0
    shown_msgs = []                          # (born, msg), newest first
    truth, got = [], []
    tr = Tracker()
    tr.update([line(i, None) for i in range(SLOTS)], t)
    while t < seconds:
        t += dt
        if rng.random() < 0.04:
            batch = [KILL2, BONUS17] if rng.random() < 0.3 else [rng.choice(pool[:4])]
            for msg in batch:
                shown_msgs.insert(0, (t, msg))
                truth.append(msg[0])
        shown_msgs = [m for m in shown_msgs if t - m[0] < life][:SLOTS]
        lines = []
        for i in range(SLOTS):
            if i >= len(shown_msgs):
                lines.append(line(i, None))
                continue
            born, msg = shown_msgs[i]
            if rng.random() < cover:
                lines.append(line(i, None))
                continue
            text = msg[0]
            if rng.random() < smudge:
                k = rng.randrange(len(text))
                text = text[:k] + "?" + text[k + 1:]
            noise = nprng.random((LINE_H, WIDTH)) < 0.004
            lines.append(line(i, msg, 250 - 42 * (t - born), shown=text, noise=noise))
        got += [e.text for e in tr.update(lines, t)]
    got += [e.text for e in tr.flush(t)]
    return truth, got


@pytest.mark.parametrize("seed", range(10))
def test_long_noisy_session_counts_exactly(seed):
    truth, got = _simulate(seed)
    want = Counter(repr(parse(x, "white")) for x in truth)
    have = Counter(repr(parse(x, "white")) for x in got)
    assert have == want


def test_real_recording_busy_background_counts_each_message_once():
    """1.6 s of a real 60 s recording over the busy giant-tree background, where
    reads garble ("Decayeu Clmarm") and two pickups arrive 0.1 s apart.
    The old text-based tracker counted these lines several times."""
    from phosphor import ocr
    data = np.load(Path(__file__).parent / "fixtures" / "busy_fight_recording.npz")
    tr = Tracker()
    got = []
    for nat, t in zip(data["frames"], data["times"]):
        got += [e.event for e in tr.update(ocr.read_column(nat, 116, max_lines=9), float(t))]
    got += [e.event for e in tr.flush(float(data["times"][-1]) + 1)]
    from phosphor.messages import Meso
    assert got == [Meso(118), Pickup("Decayed Charm", 1, "Etc")]


def test_monster_walking_over_the_numbers_does_not_recount():
    """A real 1.6 s stretch: the camera rides a platform and a monster walks
    over the newest numbers, so the old lines above turn to junk. The junk
    looked "brighter" than the empty slots it covered, which used to make the
    tracker think four new messages had pushed the stack up (+20 / +4 counted
    twice)."""
    from phosphor import ocr
    data = np.load(Path(__file__).parent / "fixtures" / "covered_numbers_recording.npz")
    tr = Tracker()
    got = []
    for nat, t in zip(data["frames"], data["times"]):
        got += [e.event for e in tr.update(ocr.read_column(nat, 116, max_lines=9), float(t))]
    got += [e.event for e in tr.flush(float(data["times"][-1]) + 1)]
    assert got == [Exp(20, False), PartyBonus(4), Exp(40, False), PartyBonus(8)]
