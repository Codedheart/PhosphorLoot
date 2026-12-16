"""Screen geometry and record/replay (no real screen needed)."""
import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phosphor import capture  # noqa: E402
from phosphor.config import DEFAULTS  # noqa: E402
from phosphor.messages import Exp, PartyBonus  # noqa: E402

FIX = Path(__file__).parent / "fixtures"


def test_box_maps_onto_a_4k_game_at_double_scale():
    box = capture.native_box(DEFAULTS)
    x, y, w, h, bottom = box
    assert (x, x + w) == (1600, 1920)
    assert y + bottom == 918                     # newest line's capitals
    assert y + h <= 1080
    rect, scale = capture.screen_rect((0, 0, 3840, 2160), box)
    assert scale == 2 and rect == (3200, 2 * y, 640, 2 * h)
    rect, scale = capture.screen_rect((100, 50, 1920, 1080), box)
    assert scale == 1 and rect[:2] == (100 + 1600, 50 + y)


def test_to_native_handles_integer_and_odd_scales():
    img = np.zeros((264, 640, 3), np.uint8)
    assert capture.to_native(img, 2.0, (320, 132)).shape == (132, 320, 3)
    odd = np.zeros((198, 480, 3), np.uint8)
    assert capture.to_native(odd, 1.5, (320, 132)).shape == (132, 320, 3)


def test_record_and_replay_counts_a_kill_once(tmp_path):
    shot = np.asarray(Image.open(FIX / "own_kill_white.png").convert("RGB"))
    empty = np.zeros_like(shot)
    rec = capture.Recorder(tmp_path / "rec", seconds=60)
    t = rec.t0
    for i, frame in enumerate([empty, empty, shot, shot, shot]):
        rec.add(frame, t + i * 0.05, [])
    rec.done(t + 999)
    events = [ev.event for _t, ev in capture.replay(tmp_path / "rec", bottom_row=128)]
    assert events == [Exp(84, True), PartyBonus(17)]
