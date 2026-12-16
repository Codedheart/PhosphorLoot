"""Reading real message columns (crops of the user's 4K screenshots, at 1080p scale)."""
import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phosphor import glyphs as G, messages as M, ocr  # noqa: E402

FIX = Path(__file__).parent / "fixtures"
BOTTOM = 128          # row of the newest line's capitals in these crops


def read(name):
    a = np.asarray(Image.open(FIX / f"{name}.png").convert("RGB"))
    return ocr.read_column(a, BOTTOM, max_lines=6)


def test_own_kill_is_white_and_bonus_yellow():
    lines = read("own_kill_white")
    assert (lines[1].text, lines[1].colour) == ("You received EXP (+84)", "white")
    assert (lines[0].text, lines[0].colour) == ("Bonus EXP for PARTY (+17)", "yellow")


def test_party_share_lines_are_yellow():
    lines = read("party_share_yellow")
    assert [l.text for l in lines[:4]] == ["Bonus EXP for PARTY (+10)", "You received EXP (+34)"] * 2
    assert all(l.colour == "yellow" for l in lines[:4])
    assert M.parse(lines[1].text, lines[1].colour) == M.Exp(34, own=False)


def test_busy_background_still_parses():
    lines = read("busy_cave_items")
    events = [M.parse(l.text, l.colour) for l in lines[:6]]
    assert events[0] == M.Pickup(events[0].name, 104, "Etc") and events[0].name.endswith("Ro...")
    assert events[1] == M.PartyBonus(10)
    assert events[2] == M.Exp(34, own=False)
    assert events[3] == M.PartyBonus(10)
    assert events[4] == M.Exp(34, own=False)
    assert events[5] == M.Pickup("Giant Tree's Bo...", 2, "Etc")


def test_four_k_capture_downsamples_to_the_same_read():
    a = np.asarray(Image.open(FIX / "own_kill_white.png").convert("RGB"))
    big = a.repeat(2, axis=0).repeat(2, axis=1)
    lines = ocr.read_column(ocr.to_native(big, 2), BOTTOM, max_lines=2)
    assert lines[1].text == "You received EXP (+84)"


def test_every_builtin_glyph_reads_back():
    for ch, spec in G.BUILTIN.items():
        b = G.bitmap(spec)
        assert b.shape[0] == ocr.LINE_H, ch
        assert G.TABLE[G.key(b)] == ch


def test_touching_glyphs_split():
    t, y = G.bitmap(G.BUILTIN["T"]), G.bitmap(G.BUILTIN["Y"])
    run = np.concatenate([t, y], axis=1)
    text, unknown = ocr.decode_mask(run)
    assert text == "TY" and not unknown


def test_numbers_keep_together_but_words_split():
    def line(*parts, gap):
        cols = []
        for i, p in enumerate(parts):
            if i:
                cols.append(np.zeros((ocr.LINE_H, gap), bool))
            cols.append(G.bitmap(G.BUILTIN[p]))
        return np.concatenate(cols, axis=1)
    assert ocr.decode_mask(line("1", "0", gap=4))[0] == "10"
    assert ocr.decode_mask(line("o", "E", gap=5))[0] == "o E"


def test_learned_glyph_variant_is_read(tmp_path):
    five = G.bitmap(G.BUILTIN["5"])
    five[11, 2] = True                   # a variant the app was taught
    try:
        G.rebuild({"5": [G.spec(five)]})
        assert G.TABLE[G.key(five)] == "5"
        assert G.TABLE[G.key(G.bitmap(G.BUILTIN["5"]))] == "5"
    finally:
        G.rebuild()


def test_teaching_learns_unknown_glyphs_from_a_typed_line():
    # "Giant Tree's Ro... x104 earned. (Etc)" from the busy crop has a smudged 'n'
    a = np.asarray(Image.open(FIX / "busy_cave_items.png").convert("RGB"))
    line = ocr.read_column(a, BOTTOM, max_lines=1)[0]
    assert "?" in line.text
    learned = ocr.learn_from_line(line.bitmap, "Giant Tree's Ro... x104 earned. (Etc)")
    assert learned and all(len(k) == 1 for k in learned)
    import pytest
    with pytest.raises(ValueError):
        ocr.learn_from_line(line.bitmap, "Hi")


def test_equip_pickup_with_hyphen_and_new_letters():
    lines = read("equip_pickup_dark")
    assert lines[0].text == "Black Green-Li... x1 earned. (Equip)"
    assert M.parse(lines[0].text, lines[0].colour) == M.Pickup("Black Green-Li...", 1, "Equip")


def test_meso_pickup_reads_and_parses():
    lines = read("meso_pickup")
    assert lines[0].text == "You have gained mesos (+569)"
    assert M.parse(lines[0].text, lines[0].colour) == M.Meso(569)
