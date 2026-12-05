"""T020: discard, remake and drink-state recovery. Throwing a drink out clears the counter
and the remake is judged on its own; served or discarded drinks are never served again; a
picked-up jigger can be dumped alone; what each drink used is kept for the economy; a drink
left unfinished when the guest leaves is thrown out. The order stays one order."""

import pygame
import pytest
from conftest import click_away, glass_on, strain
from test_visit import new_visit, pour, shake

from bar_cadenza.app.main import load_catalogue
from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.encounter import DrinkState, InvalidTransition, Outcome, VisitRecord
from bar_cadenza.domain.session import Session
from bar_cadenza.scenes.shell import FIELD_RECT, Bar
from bar_cadenza.systems.pouring import POUR_RATE_UL_PER_S

MS, S = 1_000_000, 1_000_000_000
E = pygame.event.Event


@pytest.fixture(scope="module")
def catalogue():
    return load_catalogue(resource_root())


def measure(visit, ingredient_id, seconds, now) -> int:
    """Pour from the bottle into the jigger for `seconds`; returns the time after."""
    visit.pick_bottle(ingredient_id)
    visit.aim("jigger", now)
    visit.start_pour(now)
    now += round(seconds * S)
    visit.end_pour(now)
    visit.finish_pour(now)
    return now


def test_discard_clears_the_counter_and_the_remake_is_judged_on_its_own(catalogue):
    v = new_visit(catalogue)
    order = v.order
    now = pour(v, "gin", 60_000)
    v.pick_ice("small")
    assert v.add_ice("shaker", now)
    now = shake(v, now, 6)  # well shaken, with ice
    v.pick_garnish("lemon_twist")
    assert v.add_garnish("glass", now)
    first, said = v.drink, len(v.lines)

    assert v.discard(now)
    assert first.state is DrinkState.DISCARDED and v.drink is None
    assert v.lines[-1].text == v.script.discarded.en and len(v.lines) == said + 1
    assert all(not vessel.total_ul and not vessel.ice for vessel in v.vessels.values())
    assert v.glass_id is None and v.shaker_top.is_open(now) and not v.shaker_top.moving(now)
    assert v.mixed_ms(now) == 0 and v.spills("shaker") == {}
    v.choose_recipe("gin_rickey")  # a recipe can be pinned again
    v.choose_recipe("bees_knees")

    glass_on(v)  # the remake: everything poured, strained, but never shaken
    for item in v.recipe.ingredients:
        now = pour(v, item.ingredient_id, item.volume_ul, now)
    outcome = v.serve(strain(v, now))
    assert outcome is Outcome.UNFINISHED  # the first drink's shake does not count
    assert "not_mixed" in [f.kind for f in v.evaluation.findings]
    second = v.drink
    assert second.drink_id.endswith("-d2") and second.state is DrinkState.SERVED
    assert second.additions == {i.ingredient_id: i.volume_ul for i in v.recipe.ingredients}
    assert second.garnishes == [] and not second.dilution_ul  # nothing carried over
    assert [d.state for d in v.encounter.drinks] == [DrinkState.DISCARDED, DrinkState.SERVED]
    assert v.order is order  # still the one order
    assert v.record == VisitRecord(
        "shift1-margot_hale",
        1,
        "margot_hale",
        "bees_knees",
        Outcome.UNFINISHED,
        tuple(v.lines),
        tuple(v.facts),
        v.order.revealed,
    )


def test_a_served_or_discarded_drink_is_never_served_again(catalogue):
    v = new_visit(catalogue)
    assert not v.discard(0)  # nothing to throw out yet
    now = pour(v, "gin", 30_000)
    v.serve(strain(v, now))
    with pytest.raises(InvalidTransition):
        v.serve(now)
    with pytest.raises(InvalidTransition):
        v.discard(now)  # served is final

    v = new_visit(catalogue)
    now = pour(v, "gin", 30_000)
    now = strain(v, now)
    assert v.vessels["glass"].total_ul and v.discard(now)
    with pytest.raises(InvalidTransition):
        v.serve(now)  # the glass went with it


def test_dumping_the_jigger_leaves_the_drink_alone(catalogue):
    v = new_visit(catalogue)
    now = pour(v, "lemon_juice", 22_500)  # through the jigger into the shaker
    now = measure(v, "gin", 30_000 / POUR_RATE_UL_PER_S, now)  # 30 ml waiting in the jigger
    with pytest.raises(InvalidTransition):
        v.dump_jigger()  # not picked up
    assert v.pick_jigger()
    assert v.dump_jigger() == 30_000
    assert not v.vessels["jigger"].total_ul and not v.tipping
    assert v.drink.state is DrinkState.ASSEMBLING  # the drink goes on
    assert v.drink.additions == {"lemon_juice": 22_500} == v.vessels["shaker"].contents
    assert v.drink.consumed.ingredients == {"house_lemon_juice": 22_500, "gordons": 30_000}


def test_what_a_drink_used_is_kept_even_when_it_is_thrown_out(catalogue):
    v = new_visit(catalogue)
    now = measure(v, "gin", 80_000 / POUR_RATE_UL_PER_S, 0)  # 80 ml into the 60 ml jigger
    assert v.pick_jigger()
    v.tip("shaker", now)
    v.finish_pour(now)
    v.pick_ice("small")
    v.add_ice("shaker", now)
    v.pick_garnish("lemon_twist")
    v.add_garnish("glass", now)
    v.discard(now)
    used = v.encounter.drinks[0].consumed
    assert used.ingredients == {"gordons": 80_000}  # what landed and spilled, by bottle (D048)
    assert (used.ice, used.garnishes, used.glass_id) == (
        {"small": 60_000},
        ("lemon_twist",),
        "coupe",
    )


def test_a_drink_left_unfinished_when_the_guest_leaves_is_thrown_out(catalogue):
    v = new_visit(catalogue)
    pour(v, "gin", 30_000)
    record = v.leave()
    assert v.encounter.drinks[0].state is DrinkState.DISCARDED
    assert v.encounter.drinks[0].consumed.ingredients == {"gordons": 30_000}
    assert record == VisitRecord(
        "shift1-margot_hale",
        1,
        "margot_hale",
        None,
        Outcome.NOT_SERVED,
        tuple(v.lines),
        tuple(v.facts),
        v.order.revealed,
    )
    assert v.lines[-1].text == v.script.farewell.en  # no remark: she is leaving


def actions(bar) -> list[str]:
    return [action for action, _ in bar.buttons.items]


def tap(app, pos) -> None:
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=pos, button=1)], 0)
    app.frame([E(pygame.MOUSEBUTTONUP, pos=pos, button=1)], 0)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_discard_button_dumps_the_jigger_or_throws_the_drink_out(new_app, lang):
    app = new_app
    app.session = Session(language=lang)
    app.go(Bar(app))
    bar = app.scene
    glass_on(bar.visit)
    app.frame([], 0)
    assert "discard" not in actions(bar)  # nothing started

    def into_jigger(seconds):
        for name in ("row:gin", "vessel:jigger"):
            tap(app, bar.router.holds[name].center)
        pour_at = bar.router.holds["pour"].center
        app.frame([E(pygame.MOUSEBUTTONDOWN, pos=pour_at, button=1)], 0)
        for _ in range(seconds * 2):
            app.frame([], S // 2)
        app.frame([E(pygame.MOUSEBUTTONUP, pos=pour_at, button=1)], 0)
        click_away(app)

    into_jigger(1)
    assert bar.buttons.items[-1] == ("discard", app.t("bar.discard"))
    last = bar.buttons.rects()[-1]  # the fifth button: clear of the chat and every tool
    assert last.bottom <= FIELD_RECT.top and last.collidelist([*bar.tool_rects().values()]) == -1
    tap(app, bar.router.holds["vessel:jigger"].center)  # picked up: the button dumps it
    assert bar.visit.tipping and bar.buttons.items[-1] == ("discard", app.t("bar.dump_jigger"))
    tap(app, bar.buttons.rects()[-1].center)
    assert bar.notice == "bar.jigger_dumped" and not bar.visit.vessels["jigger"].total_ul
    assert bar.visit.drink is not None

    into_jigger(4)  # 80 ml into the 60 ml jigger: a puddle on the counter
    now = app.sim.sim_ns
    assert bar.spilled_shown_ul("jigger", now)
    tap(app, bar.buttons.rects()[-1].center)
    assert bar.notice == "bar.discarded" and bar.visit.drink is None
    assert not bar.spilled_shown_ul("jigger", app.sim.sim_ns)  # wiped
    assert "discard" not in actions(bar) and bar.visit.glass_id is None
    assert bar.visit.lines[-1].text == getattr(bar.visit.script.discarded, lang)
    assert bar.why_not("gin_rickey") is None  # another recipe can be pinned
