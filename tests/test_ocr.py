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


def _draw(text, bg, alpha, colour=(255, 255, 255)):
    """Draw a message the way the game does: each letter pixel plus a black
    shadow pixel one step down-right, both at the line's opacity."""
    pic = np.zeros((ocr.LINE_H, 0), bool)
    for ch in text:
        if ch == " ":
            pic = np.hstack([pic, np.zeros((ocr.LINE_H, 4), bool)])
            continue
        if pic.shape[1]:
            pic = np.hstack([pic, np.zeros((ocr.LINE_H, 1), bool)])
        pic = np.hstack([pic, G.bitmap(G.BUILTIN[ch])])
    h, w = bg.shape[:2]
    ink = np.zeros((h, w), bool)
    y0 = BOTTOM - ocr.BOX_TOP
    ink[y0:y0 + ocr.LINE_H, w - 4 - pic.shape[1]:w - 4] = pic
    shadow = np.zeros_like(ink)
    shadow[1:, 1:] = ink[:-1, :-1]
    shadow &= ~ink
    img = bg.astype(np.float32)
    img[shadow] *= 1 - alpha
    img[ink] = img[ink] * (1 - alpha) + np.array(colour, np.float32) * alpha
    return img.clip(0, 255).astype(np.uint8)


def test_text_reads_the_same_over_dark_and_bright_backgrounds():
    """Letter minus shadow is the line's opacity x ink colour whatever is
    behind it, so a faded line over a bright, busy sprite reads as well as
    over a dark cave, with the same strength."""
    dark = np.full((160, 320, 3), 25, np.uint8)
    # a bright, shaded sprite behind the whole line
    yy, xx = np.mgrid[:160, :320]
    shade = 150 + 35 * np.sin(xx / 9.0) * np.cos(yy / 7.0)
    bright = np.stack([shade, shade - 10, shade - 30], -1)
    msg = "You received EXP (+84)"
    for alpha in (0.76, 0.5, 0.35):
        reads = [ocr.read_column(_draw(msg, bg, alpha), BOTTOM, max_lines=1)[0] for bg in (dark, bright)]
        assert [r.text for r in reads] == [msg, msg]
        assert abs(reads[0].strength - reads[1].strength) < 0.15 * reads[0].strength


def test_yellow_ink_stays_yellow_over_a_bright_background():
    bright = np.full((160, 320, 3), 170, np.uint8)
    ln = ocr.read_column(_draw("Bonus EXP for PARTY (+17)", bright, 0.5, (255, 255, 0)), BOTTOM, max_lines=1)[0]
    assert ln.text == "Bonus EXP for PARTY (+17)" and ln.colour == "yellow"
    ln = ocr.read_column(_draw("You received EXP (+84)", bright, 0.5), BOTTOM, max_lines=1)[0]
    assert ln.colour != "yellow"
