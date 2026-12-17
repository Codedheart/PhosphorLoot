"""Turns a read message line into an event.

Formats seen so far (MapleStory Classic):
    You received EXP (+84)                      white = your kill, yellow = party share
    Bonus EXP for PARTY (+17)                   always yellow, right after the EXP line
    Giant Tree's Ro... x104 earned. (Etc)       pickup (amount picked up); long names cut + "..."
    You have gained mesos (+569)

The reader can lose a letter to a busy background ('?'), so every pattern
leans on the parts that matter (the number, the "xN earned" tail) and
tolerates noise in the fixed words.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_NUM = r"(\d[\d.,]*)"
_TAIL_NUM = re.compile(r"\(\s*\+\s*" + _NUM + r"\s*\)\s*$")
_ITEM = re.compile(
    r"^(?P<name>.+?)\s*(?:x|\?|\.{1,3})\s*(?P<qty>\d[\d.,]*)\s+ea[^()]{0,5}?ed\.?\s*\((?P<cat>[^)]*)\)?\s*\S{0,3}$")
# "x1" with the 1 smudged ("x'", "xh", "x+h"): the count is almost always 1
_ITEM_SMUDGED_QTY = re.compile(
    r"^(?P<name>.+?)\s+x\s*[^\d\s]{1,3}\s+ea[^()]{0,5}?ed\.?\s*\((?P<cat>[^)]*)\)?\s*\S{0,3}$")
_ITEM_SINGLE = re.compile(r"^(?P<name>.+?)\s+ea[^()]{0,5}?ed\.?\s*\((?P<cat>[^)]*)\)?\s*\S{0,3}$")
# stray bits of a smudged "x1" left on the end of a name ("Decayed Charm c1", "... xh")
_NAME_TAIL_JUNK = re.compile(r"(\s+(?:x\S{0,3}|c1|\?\s*\S?|\S?1))+$")
_MESO = [re.compile(r"mesos?\D{0,12}\(\s*\+\s*" + _NUM + r"\s*\)", re.I),
         re.compile(r"\+?\s*" + _NUM + r"\s*mesos?", re.I)]

CATEGORIES = ("Equip", "Use", "Etc", "Setup", "Cash")


@dataclass(frozen=True)
class Exp:
    amount: int
    own: bool                 # True = white (your kill); False = yellow party share


@dataclass(frozen=True)
class PartyBonus:
    amount: int


@dataclass(frozen=True)
class Pickup:
    name: str                 # as shown, may end in "..." and may contain '?'
    qty: int
    category: str             # Etc / Use / Equip / ... ('' if unreadable)

    @property
    def truncated(self) -> bool:
        return self.name.endswith("...")

    @property
    def stem(self) -> str:
        """The visible part of the name, without the trailing dots."""
        return self.name[:-3].rstrip() if self.truncated else self.name


@dataclass(frozen=True)
class Meso:
    amount: int


Event = Exp | PartyBonus | Pickup | Meso


def parse_int(s: str) -> int | None:
    """'1,234' / '1.234' (the HUD uses dots as thousands separators) -> 1234."""
    digits = re.sub(r"[.,]", "", s or "")
    return int(digits) if digits.isdigit() else None


def _similar_word(text: str, word: str, min_hits: int) -> bool:
    """Does ``text`` contain ``word``, allowing unreadable letters ('?') and
    at most one wrong letter in longer words?"""
    low, w = text.lower(), word.lower()
    if w in low:
        return True
    n = len(w)
    for i in range(0, len(low) - n + 1):
        chunk = low[i:i + n]
        hits = sum(a == b for a, b in zip(chunk, w))
        wrong = sum(a != b and a != "?" for a, b in zip(chunk, w))
        if hits >= min_hits and wrong <= (1 if n >= 5 else 0):
            return True
    return False


def parse(text: str, colour: str) -> Event | None:
    text = " ".join(text.split())
    if not text:
        return None

    m = _TAIL_NUM.search(text)
    if m:
        amount = parse_int(m.group(1))
        head = text[:m.start()]
        if amount is not None:
            if _similar_word(head, "Bonus", 4) or _similar_word(head, "PARTY", 3):
                return PartyBonus(amount)
            if _similar_word(head, "received", 6):
                return Exp(amount, own=(colour != "yellow"))
            for rx in _MESO:
                mm = rx.search(text)
                if mm and parse_int(mm.group(1)) is not None:
                    return Meso(parse_int(mm.group(1)))

    m = _ITEM.match(text)
    if m:
        qty = parse_int(m.group("qty"))
        if qty and _real_name(_clean_name(m.group("name"))):
            return Pickup(_clean_name(m.group("name")), qty, _category(m.group("cat")))
    m = _ITEM_SMUDGED_QTY.match(text)
    if m and _real_name(_clean_name(m.group("name"))):
        return Pickup(_clean_name(m.group("name")), 1, _category(m.group("cat")))
    m = _ITEM_SINGLE.match(text)
    if m and _category(m.group("cat")) and _real_name(_clean_name(m.group("name"))):
        return Pickup(_clean_name(m.group("name")), 1, _category(m.group("cat")))

    for rx in _MESO:
        mm = rx.search(text)
        if mm and parse_int(mm.group(1)) is not None:
            return Meso(parse_int(mm.group(1)))
    return None


def _clean_name(name: str) -> str:
    name = " ".join(name.split())
    if not name.endswith("..."):
        name = _NAME_TAIL_JUNK.sub("", name).strip()
    return name


def _real_name(name: str) -> bool:
    """A scrap like "c1" or "+1" (part of a covered line) isn't an item name."""
    return sum(ch.isalpha() for ch in name) >= 3


def _category(raw: str) -> str:
    """Etc / Use / Equip / Setup / Cash, even when smudged ("Et..", "E l.c",
    "Use(.+"). Empty when it really can't be told."""
    letters = re.sub(r"[^A-Za-z?]", "", raw).lower()
    if not letters:
        return ""
    for c in CATEGORIES:
        if letters == c.lower() or letters.startswith(c.lower()):
            return c
    from difflib import SequenceMatcher
    best, score = "", 0.0
    for c in CATEGORIES:
        r = SequenceMatcher(None, letters.replace("?", ""), c.lower()).ratio()
        if r > score:
            best, score = c, r
    return best if score >= 0.5 else ""


def needs_better_read(ev: Event | None, text: str) -> bool:
    """Is it worth waiting a few frames for a cleaner read of this line?"""
    if ev is None:
        return True
    if isinstance(ev, Pickup):
        return "?" in ev.name or not ev.category
    return False
