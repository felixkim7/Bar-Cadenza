"""T033C round 6 (D057): more scripts per guest and more ways to say the lines a visit repeats.
Each guest has a second casual return and two everyday returns after Confidant, which tell
nothing new; a story return already told is not played again: the everyday returns for the
highest stage reached take turns instead. The waiting, lingering, nudge, discard and reaction
lines come in turn from the script's and the guest's other ways to say them, never the same
twice in a row. Margot's returns name drinks and ask for changes; her first visit still asks
for a recommendation."""

import re

import pytest
from test_visit import S, make, pour, talk

from bar_cadenza.app.main import load_catalogue
from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.catalogue import VARIANTS
from bar_cadenza.domain.encounter import Outcome, VisitRecord
from bar_cadenza.systems.progression import Unlocks
from bar_cadenza.systems.visit import Visit, script_for

GUESTS = ("margot_hale", "theo_park", "finn_dune")
HANGUL = re.compile(r"[가-힣]")


@pytest.fixture(scope="module")
def catalogue():
    return load_catalogue(resource_root())


def tells(script) -> tuple[str, ...]:
    return tuple(
        f for line in (*script.before_serving, *script.after_serving) for f in line.reveals
    )


def played(catalogue, guest, nights, outcome, band, heard=lambda shift: True) -> list[str]:
    """The scripts the guest plays on nights 1 to `nights`, each visit going `outcome` and
    its talk `band`; its story told if `heard(shift)`."""
    visits, bands, said = [], {}, []
    for shift in range(1, nights + 1):
        script = script_for(catalogue, guest, shift, visits, bands)
        said.append(script.visit_id.removeprefix(f"{guest}_"))
        eid = f"shift{shift}-{guest}"
        facts = tells(script) if heard(shift) else ()
        visits.append(VisitRecord(eid, shift, guest, script.recipe_id, outcome, (), facts))
        bands[eid] = band
    return said


@pytest.mark.parametrize("guest", GUESTS)
def test_the_stories_then_the_everyday_returns_take_turns(catalogue, guest):
    closest = played(catalogue, guest, 9, Outcome.PLEASED, "high")  # 3 bond points a visit
    assert closest == [
        "first_visit", "return", "regular", "confidant",
        "everyday", "everyday_2", "everyday", "everyday_2", "everyday",
    ]  # fmt: skip
    strangers = played(catalogue, guest, 5, Outcome.POOR_FIT, "low")  # no bond at all
    assert strangers == ["first_visit", "casual", "casual_2", "casual", "casual_2"]
    # the Confidant story left untold (the bar closed early): it comes again before the rest
    late = played(catalogue, guest, 6, Outcome.PLEASED, "high", heard=lambda shift: shift != 4)
    assert late == ["first_visit", "return", "regular", "confidant", "confidant", "everyday_2"]


def test_the_lines_a_visit_repeats_come_in_turn(catalogue):
    script = catalogue.visits["margot_hale_first_visit"]
    margot = catalogue.characters["margot_hale"]
    v = Visit(catalogue, script, 1, "en")
    said = [talk(v, i * 10 * S) for i in range(len(script.before_serving) + 5)]
    waiting = said[len(script.before_serving) :]
    ways = [script.waiting.en, *(x.en for x in margot.variants["waiting"])]
    assert waiting == [*ways, ways[0]]  # the script's first, then hers, then round again
    assert all(a != b for a, b in zip(waiting, waiting[1:]))

    back = Visit(catalogue, script, 1, "en", earlier=[VisitRecord("e", 1, "margot_hale", None,
                                                                  Outcome.PLEASED)])  # fmt: skip
    now = pour(back, "gin", 15_000)
    back.discard(now)  # her second visit starts further on
    assert back.lines[-1].text == margot.variants["discarded"][0].en
    outcome = make(back, "gimlet", now + S)
    assert back.lines[-1].text == margot.variants[outcome][0].en


def test_each_guest_has_the_new_returns_and_their_other_ways_to_say_things(catalogue):
    kinds = VARIANTS.__args__
    for guest in GUESTS:
        own = {v.visit_id: v for v in catalogue.visits.values() if v.character_id == guest}
        for name, visit, stage in (("casual_2", 3, None), ("everyday", 5, "confidant"),
                                   ("everyday_2", 6, "confidant")):  # fmt: skip
            script = own[f"{guest}_{name}"]
            assert (script.visit, script.stage, tells(script)) == (visit, stage, ())  # no facts
            assert script.recipe_id is not None and script.greeting is not None
        variants = catalogue.characters[guest].variants
        assert set(variants) == set(kinds) and all(len(ways) >= 2 for ways in variants.values())
        for line in (x for ways in variants.values() for x in ways):
            assert HANGUL.search(line.ko) and not HANGUL.search(line.en)
    margot = [v for v in catalogue.visits.values() if v.character_id == "margot_hale"]
    level_1 = {r for r, lv in Unlocks(catalogue).recipes.items() if lv == 1}
    assert all(v.recipe_id in level_1 for v in margot if v.visit > 1)  # named, open at once
    assert catalogue.visits["margot_hale_first_visit"].recipe_id is None  # a recommendation
    assert sum(bool(v.asked()) for v in margot) >= 5  # most of her returns ask for a change
