"""Finding the minimap wherever it's dragged, and reading the map name."""
import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phosphor import minimap as MM  # noqa: E402

FIX = Path(__file__).parent / "fixtures"


def screen_with_minimap(x, y, size=(1080, 1920)):
    """A dark 1080p 'screen' with the minimap pasted at (x, y)."""
    rng = np.random.default_rng(1)
    scr = (rng.random(size + (3,)) * 60).astype(np.uint8)
    mm = np.asarray(Image.open(FIX / "minimap_deep_passage.png").convert("RGB"))
    scr[y:y + mm.shape[0], x:x + mm.shape[1]] = mm
    return scr


def test_finds_the_minimap_wherever_it_is():
    for x, y in ((0, 795), (600, 120), (1660, 990)):
        scr = screen_with_minimap(x, y)
        assert MM.find(scr) == (x + 199, y + 13)


def test_no_minimap_no_anchor():
    scr = (np.random.default_rng(2).random((1080, 1920, 3)) * 255).astype(np.uint8)
    assert MM.find(scr) is None


def test_reads_street_and_map():
    scr = screen_with_minimap(600, 120)
    street, place, _masks = MM.read_name(scr, MM.find(scr), MM.MapFont())
    assert (street.text, place.text) == ("Deep Passage", "Another Sanctuary")
    assert MM.full_name(street.text, place.text) == "Deep Passage: Another Sanctuary"


def test_unknown_letters_are_learned_from_the_typed_name():
    saved = dict(MM.BUILTIN)
    try:
        for ch in "Sy":
            del MM.BUILTIN[ch]                     # pretend we've never seen S or y
        font = MM.MapFont()
        scr = screen_with_minimap(0, 795)
        _street, place, masks = MM.read_name(scr, MM.find(scr), font)
        assert "?" in place.text and not place.readable
        learned = MM.learn(masks[1], "Another Sanctuary", font)
        assert set(learned) == {"S", "y"}
        font.add(learned)
        assert MM.read_name(scr, MM.find(scr), font)[1].text == "Another Sanctuary"
    finally:
        MM.BUILTIN.clear()
        MM.BUILTIN.update(saved)


def test_typing_something_else_is_refused():
    font = MM.MapFont()
    scr = screen_with_minimap(0, 795)
    masks = MM.read_name(scr, MM.find(scr), font)[2]
    import pytest
    with pytest.raises(ValueError):
        MM.learn(masks[1], "Henesys", font)
