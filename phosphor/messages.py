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
    r"^(?P<name>.+?)\s*(?:x|\?|\.{1,3})\s*(?P<qty>\d[\d.,]*)\s+ea[^()]{0,5}?ed\.?\s*\((?P<cat>[^)]*)\)\s*$")
_ITEM_SINGLE = re.compile(r"^(?P<name>.+?)\s+ea[^()]{0,5}?ed\.?\s*\((?P<cat>[^)]*)\)\s*$")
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
        if qty:
            return Pickup(m.group("name").strip(), qty, _category(m.group("cat")))
    m = _ITEM_SINGLE.match(text)
    if m and "?" not in m.group("cat"):
        return Pickup(m.group("name").strip(), 1, _category(m.group("cat")))

    for rx in _MESO:
        mm = rx.search(text)
        if mm and parse_int(mm.group(1)) is not None:
            return Meso(parse_int(mm.group(1)))
    return None


def _category(raw: str) -> str:
    raw = raw.strip()
    for c in CATEGORIES:
        if raw.lower() == c.lower():
            return c
    # one unreadable letter: "E?c" -> Etc
    for c in CATEGORIES:
        if len(raw) == len(c) and all(a == b or a == "?" for a, b in zip(raw.lower(), c.lower())):
            return c
    return raw if "?" not in raw else ""


def needs_better_read(ev: Event | None, text: str) -> bool:
    """Is it worth waiting a few frames for a cleaner read of this line?"""
    if ev is None:
        return True
    if isinstance(ev, Pickup):
        return "?" in ev.name or not ev.category
    return False
