"""Parsing, item names, monster naming with party changes, the session."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phosphor import messages as M  # noqa: E402
from phosphor.monsters import MonsterBook  # noqa: E402
from phosphor.names import ItemBook, matches  # noqa: E402
from phosphor.session import Session  # noqa: E402
from phosphor.tracker import Emitted  # noqa: E402


# ---------------------------------------------------------------- messages
def test_parse_exp_lines_by_colour():
    assert M.parse("You received EXP (+84)", "white") == M.Exp(84, True)
    assert M.parse("You received EXP (+84)", "grey") == M.Exp(84, True)     # faded white
    assert M.parse("You received EXP (+34)", "yellow") == M.Exp(34, False)
    assert M.parse("You received ?P (+34)", "yellow") == M.Exp(34, False)
    assert M.parse("You received EXP (+1,234)", "white") == M.Exp(1234, True)


def test_parse_party_bonus_even_when_smudged():
    assert M.parse("Bonus EXP for PARTY (+17)", "yellow") == M.PartyBonus(17)
    assert M.parse("Bonos EXP for PA? (+10)", "yellow") == M.PartyBonus(10)


def test_parse_pickups():
    p = M.parse("Giant Tree's Ro... x104 earned. (Etc)", "grey")
    assert p == M.Pickup("Giant Tree's Ro...", 104, "Etc")
    assert p.truncated and p.stem == "Giant Tree's Ro"
    assert M.parse("Giant Tree's Bo... x2 ear?ed. (E?c)", "grey") == M.Pickup("Giant Tree's Bo...", 2, "Etc")
    assert M.parse("Red Potion earned. (Use)", "grey") == M.Pickup("Red Potion", 1, "Use")
    # a smudged 'x' must not leak into the name
    assert M.parse("Golden Stirge... ?1 earned. (Etc)", "grey") == M.Pickup("Golden Stirge...", 1, "Etc")
    assert M.parse("Golden Stirge... ...1 earned. (Etc)", "grey") == M.Pickup("Golden Stirge...", 1, "Etc")


def test_parse_rejects_junk():
    for junk in ("", "????", "Hello there", "(+)"):
        assert M.parse(junk, "white") is None


# ---------------------------------------------------------------- item names
def test_cut_names_resolve_once_full_name_seen(tmp_path):
    book = ItemBook(tmp_path / "items.json")
    assert book.resolve("Giant Tree's Ro...", "Deep Passage") == "Giant Tree's Ro..."
    assert book.resolve("Giant Tree's Root", "Deep Passage") == "Giant Tree's Root"
    assert book.resolve("Giant Tree's Ro...", "Deep Passage") == "Giant Tree's Root"
    assert book.resolve("Gia?t Tree's Ro...", "Deep Passage") == "Giant Tree's Root"
    book.save()
    assert ItemBook(tmp_path / "items.json").lookup("Giant Tree's Ro...") == "Giant Tree's Root"


def test_ambiguous_cut_name_prefers_items_from_this_map():
    book = ItemBook()
    book.resolve("Giant Tree's Bough", "Deep Passage")
    book.resolve("Giant Tree's Bounty", "Elsewhere")
    assert book.resolve("Giant Tree's Bo...", "Deep Passage") == "Giant Tree's Bough"
    assert book.resolve("Giant Tree's Bo...", "Nowhere") == "Giant Tree's Bo..."   # won't guess


def test_matches_ignores_spaces_and_unknown_letters():
    assert matches("GiantTree's Ro", "Giant Tree's Root")
    assert matches("Gi?nt", "Giant Tree's Root")
    assert not matches("Giant Tree's Ru", "Giant Tree's Root")


# ---------------------------------------------------------------- monsters
def test_party_change_is_detected_from_exp_ratio(tmp_path):
    mb = MonsterBook(tmp_path / "m.json")
    mb.label(84, "Stirge", "Deep")
    mb.label(120, "Horny Mush", "Deep")
    assert mb.see_kill(84, "Deep") == ("Stirge", None)
    # party grows: everything now gives 50%
    assert mb.see_kill(42, "Deep") == (None, None)
    assert mb.see_kill(60, "Deep") == (None, None)
    name, f = mb.see_kill(42, "Deep")
    assert name == "Stirge" and abs(f - 0.5) < 0.02
    assert mb.see_kill(60, "Deep")[0] == "Horny Mush"
    mb.save()
    assert MonsterBook(tmp_path / "m.json").name(120, "Deep") == "Horny Mush"


def test_naming_while_in_a_party_stores_the_solo_equivalent():
    mb = MonsterBook()
    mb.label(100, "A", "m")
    mb.factor["m"] = 0.5
    mb.label(30, "B", "m")              # named while at half EXP
    assert mb.labels["m"][60] == "B"


def test_one_odd_kill_does_not_flip_the_party_factor():
    mb = MonsterBook()
    mb.label(84, "Stirge", "m")
    mb.label(120, "Horny", "m")
    assert mb.see_kill(500, "m") == (None, None)       # a quest reward, say
    assert mb.see_kill(84, "m") == ("Stirge", None)
    assert mb.factor.get("m", 1.0) == 1.0


# ---------------------------------------------------------------- session
class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def em(ev):
    return Emitted(0.0, ev, "", 0)


def test_session_counts_and_rates(tmp_path):
    clk = Clock()
    s = Session(MonsterBook(), ItemBook(), map_name="Deep", log_path=tmp_path / "log.csv", clock=clk)
    for _ in range(3):
        s.handle(em(M.Exp(84, True)))
        s.handle(em(M.PartyBonus(17)))
    s.handle(em(M.Exp(34, False)))
    s.handle(em(M.Pickup("Giant Tree's Ro...", 2, "Etc")))
    s.handle(em(M.Pickup("Giant Tree's Root", 1, "Etc")))
    clk.t = 1800.0
    assert s.own_kills == 3 and s.own_exp == 252 and s.bonus_exp == 51
    assert s.share_count == 1 and s.share_exp == 34
    assert s.kill_rows() == [("? 84 EXP", 3, 84)]
    s.name_value(84, "Dark Stirge")
    assert s.kill_rows() == [("Dark Stirge", 3, None)]
    rows = s.item_rows()
    assert [(r.name, r.qty, r.pickups) for r in rows] == [("Giant Tree's Root", 3, 2)]
    assert s.per_hour(s.own_kills) == 6.0
    assert (tmp_path / "log.csv").read_text().count("\n") == 1 + 3 + 3 + 1 + 2


def test_paused_session_ignores_events_and_time():
    clk = Clock()
    s = Session(MonsterBook(), ItemBook(), clock=clk)
    clk.t = 100
    s.pause(True)
    s.handle(em(M.Exp(84, True)))
    clk.t = 500
    s.pause(False)
    clk.t = 600
    assert s.own_kills == 0 and s.elapsed() == 200


def test_new_monster_is_not_mistaken_for_a_party_change():
    mb = MonsterBook()
    mb.label(120, "Horny", "m")
    for _ in range(6):
        assert mb.see_kill(84, "m") == (None, None)
    assert mb.factor.get("m", 1.0) == 1.0


# ---------------------------------------------------------------- misreads (2 h session)
def test_smudged_counts_categories_and_scraps():
    assert M.parse("Golden Stirge... x' earned. (Etc)", "grey") == M.Pickup("Golden Stirge...", 1, "Etc")
    assert M.parse("Decayed Charm c1 earned. (Etc)", "grey") == M.Pickup("Decayed Charm", 1, "Etc")
    assert M.parse("Decayed Charm x1 earned. (E l.c", "grey") == M.Pickup("Decayed Charm", 1, "Etc")
    assert M.parse("White Potion x1 earned. (Use(.+", "grey") == M.Pickup("White Potion", 1, "Use")
    assert M.parse("c1 earned. (Etc)", "grey") is None          # a scrap, not an item


def test_misread_names_fold_into_the_real_one():
    book = ItemBook()
    book.resolve("Decayed Charm", "m")
    for bad in ("Decayed Charn", "Decayed Cr arm", "l .oecayed Charm", "EDecayed Charm",
                "????????????ed Charm", "Decayed Charm xh"):
        assert book.resolve(bad, "m", sure=False) == "Decayed Charm", bad
    assert book.names == {"Decayed Charm"}


def test_similar_but_different_items_stay_apart():
    book = ItemBook()
    for n in ("Red Potion", "Red Potion Box", "Blue Snail Shell", "Red Snail Shell",
              "Giant Tree's Bough", "Giant Tree's Bounty"):
        assert book.resolve(n, "m") == n


def test_unsure_new_names_need_two_sightings():
    book = ItemBook()
    assert book.resolve("Jr. Boogie Horn", "m", sure=False) == "Jr. Boogie Horn"
    assert "Jr. Boogie Horn" not in book.names
    book.resolve("Jr. Boogie Horn", "m", sure=False)
    assert "Jr. Boogie Horn" in book.names


def test_cut_names_never_seen_in_full_still_fold_misreads():
    book = ItemBook()
    book.resolve("Golden Stirge...", "m")
    assert book.resolve("Golc.len Stirge...", "m", sure=False) == "Golden Stirge..."
    assert book.resolve("Goiden ?tirge...", "m", sure=False) == "Golden Stirge..."
    book.resolve("Golden Stirge Wing", "m")                    # finally seen in full
    assert book.resolve("Golden Stirge...", "m") == "Golden Stirge Wing"
    assert "Golden Stirge..." not in book.names
