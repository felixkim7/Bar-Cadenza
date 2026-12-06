"""T033: the multi-shift loop. Round 1 (D053): three guests a night, one after another,
each saved as they leave; Close the bar ends the night, whose screen shows every guest and
the night's bill; a reload mid-night goes back to the bar for the next guest at the level
the night started with."""

import dataclasses

import pytest
from conftest import glass_on
from test_ai_live import send, wait_for
from test_results import DRINK
from test_visit import click, make

from bar_cadenza.app.main import load_catalogue
from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.encounter import Outcome, VisitRecord
from bar_cadenza.domain.session import Session
from bar_cadenza.persistence import saves
from bar_cadenza.persistence.saves import create_save, load_save, record_visit
from bar_cadenza.scenes.shell import Bar, MainMenu, PreShift, Results
from bar_cadenza.systems.economy import dollars
from bar_cadenza.systems.visit import guests_for_shift, next_guest
from bar_cadenza.ui.palette import CHAMPAGNE

S = 1_000_000_000
GUESTS = ["margot_hale", "theo_park", "finn_dune"]  # the balance's guest_order
ORDERS = {"margot_hale": "bees_knees", "theo_park": "daiquiri", "finn_dune": "moscow_mule"}


@pytest.fixture(scope="module")
def catalogue():
    return load_catalogue(resource_root())


def record(shift: int, guest: str) -> VisitRecord:
    """A finished visit: the guest's drink served and pleasing."""
    return VisitRecord(f"shift{shift}-{guest}", shift, guest, ORDERS[guest], Outcome.PLEASED)


def test_three_guests_a_night_and_fewer_seats_take_turns(catalogue):
    assert [guests_for_shift(catalogue, n) for n in (1, 2, 3)] == [GUESTS] * 3

    def seats(n):
        balance = catalogue.balance.model_copy(update={"guests_per_shift": n})
        return dataclasses.replace(catalogue, balance=balance)

    one = [guests_for_shift(seats(1), n) for n in (1, 2, 3, 4)]
    assert one == [[g] for g in (*GUESTS, GUESTS[0])]  # one a night, as before T033
    two = [guests_for_shift(seats(2), n) for n in (1, 2, 3)]
    assert two == [GUESTS[:2], [GUESTS[2], GUESTS[0]], GUESTS[1:]]
    assert guests_for_shift(seats(5), 1) == GUESTS  # never more than there are
    assert next_guest(catalogue, 2, {"shift1-margot_hale"}) == "margot_hale"  # last night's
    assert next_guest(catalogue, 2, {"shift2-margot_hale"}) == "theo_park"
    assert next_guest(catalogue, 2, {f"shift2-{g}" for g in GUESTS}) is None


def test_the_guests_come_one_after_another_and_close_ends_the_night(new_app):
    app = new_app
    app.new_game("en")
    app.go(PreShift(app))
    click(app, "open")
    opened = app.scene.opened_ns
    for guest in GUESTS:
        bar = app.scene
        assert bar.visit.guest.character_id == guest
        assert bar.opened_ns == opened  # the shift's clock goes on
        if guest == GUESTS[0]:
            bar.open_book("guests")  # reading the journal as the next one comes in
        bar.visit.leave()  # goodbye said
        app.frame([], 0)
        assert f"shift1-{guest}" in load_save(app.save_path).visited  # saved as they leave
        last = guest == GUESTS[-1]
        assert bar.notice == ("bar.last_guest" if last else "bar.guest_left")
        for _ in range(5):
            app.frame([], S)
        assert app.scene is bar  # the next comes in 6 s of game time
        app.frame([], S)
        assert (app.scene is bar) == last
        if guest == GUESTS[0]:
            assert app.scene.book_open and app.scene.book.tab == "guests"
            app.scene.close_book()
    assert load_save(app.save_path).shift == 1  # the night is not over until the bar closes
    click(app, "close")
    assert isinstance(app.scene, Results) and load_save(app.save_path).shift == 2


def test_closing_mid_night_ends_it_and_the_next_night_has_them_all(new_app):
    app = new_app
    app.new_game("en")
    app.go(PreShift(app))
    click(app, "open")
    click(app, "close")  # Margot leaves; Theo and Finn do not come tonight
    assert load_save(app.save_path) == Session("en", 2, visited={"shift1-margot_hale"})
    assert app.cash == app.catalogue.balance.starting_cash  # no penalty
    click(app, "next")
    click(app, "open")
    assert app.scene.visit.encounter.encounter_id == "shift2-margot_hale"


def test_a_reload_mid_night_goes_back_to_the_bar_at_the_nights_level(new_app):
    app = new_app
    app.cheat_level = None  # the level earned
    app.new_game("en")
    for guest in GUESTS[:2]:
        app.finish_visit(record(1, guest), DRINK)  # pleased, not judged: 50 XP each
    assert (app.xp, app.level) == (100, 1)  # level 2's XP, but the night goes on at 1
    app.session = None  # quit to the menu
    app.go(MainMenu(app))
    click(app, "continue")
    bar = app.scene
    assert isinstance(bar, Bar) and bar.visit.guest.character_id == "finn_dune"
    assert (app.xp, app.level) == (100, 1) and "monkey_shoulder" not in app.stock  # level 2's
    bar.visit.leave()
    app.frame([], 0)
    click(app, "close")
    click(app, "next")
    assert isinstance(app.scene, PreShift) and app.level == 2 and "monkey_shoulder" in app.stock


def test_the_end_of_the_night_shows_every_guest_and_the_nights_bill(new_app):
    app = new_app
    app.new_game("en")
    t = app.t
    assert Results(app).drink_rows(2000) == [(app.small_font, CHAMPAGNE, t("results.no_guests"))]
    for guest in GUESTS:
        app.finish_visit(record(1, guest), DRINK)  # pleased, not judged: final at once
    app.go(Results(app))
    names = [app.catalogue.characters[g].name.en for g in GUESTS]
    for rows in (app.scene.drink_rows(2000), app.scene.talk_rows(2000)):
        assert [row for _, _, row in rows if row in names] == names  # in the order they came
    results = [app.results[f"shift1-{g}"] for g in GUESTS]
    bill = dict(app.scene.bill())
    assert bill[t("results.money.sale")] == dollars(sum(r.sale for r in results))
    assert bill[t("results.money.xp")] == "+150"  # 50 each


def test_the_night_opens_on_its_summary_and_details_shows_each_guest(new_app):
    """Round 2: who came, how each went, the relationships before → after, the XP; the cash
    at opening and now, the level-up waiting for the next shift, and what is running low."""
    app = new_app
    app.cheat_level = None  # the level earned
    app.new_game("en")
    for guest in GUESTS:
        app.finish_visit(record(1, guest), DRINK)  # pleased, not judged: 50 XP, bond 1 + 1
    app.stock["gordons"] = 1  # under a quarter of a pack
    app.go(Results(app))
    scene = app.scene
    assert scene.page == "summary"
    drinks = ("Bee's Knees", "Daiquiri", "Moscow Mule")
    names = [app.catalogue.characters[g].name.en for g in GUESTS]
    assert scene.summary_rows() == [
        (name, f"{drink} · Pleased", "Not judged", "Stranger → Acquaintance", "+50")
        for name, drink in zip(names, drinks)
    ]
    sales = dollars(app.cash)
    assert scene.summary_lines() == [
        f"Cash: $200.00 at opening → {sales} now",
        "Level 3 next shift!",  # 150 XP
        "Running low: Gordon's London Dry Gin. Buy before opening.",
    ]
    click(app, "page")
    assert scene.page == "details" and dict(scene.buttons.items)["page"] == "Summary"
    click(app, "page")
    assert scene.page == "summary" and dict(scene.buttons.items)["page"] == "Details"


def part(app, mode: str = "offline", served: bool = True) -> str:
    """At the bar: a word with the guest (their reply comes), their drink made and served if
    `served` (Margot's recommendation a Gimlet, open at level 1), then goodbye; the next
    guest's 6 s go by. Returns the visit's script."""
    v = app.scene.visit
    send(app, "Long day?")
    if mode == "mock":  # the mock backend answers on the runner's threads
        wait_for(app, lambda: v.lines[-1].speaker == "guest")
    else:
        app.frame([], S)
        app.frame([], S)
    if served:
        glass_on(v)
        assert make(v, v.order.recipe_id or "gimlet", app.sim.sim_ns) is Outcome.PLEASED
    v.leave()
    app.frame([], 0)
    if served:
        click(app, "clear")  # the next guest comes once the bar is clear (2026-12-07)
    for _ in range(6):
        app.frame([], S)
    return v.script.visit_id


def reload(app) -> None:
    """Quit to the menu and Continue, as after a restart: all from the save."""
    app.session = None
    app.go(MainMenu(app))
    click(app, "continue")


def kept(app) -> tuple:
    return (app.cash, dict(app.stock), app.xp, app.level, len(app.visits), app.session.shift)


@pytest.mark.parametrize("mode", ["offline", "mock"])
def test_m4_nights_earn_unlock_bring_guests_back_and_survive_reloads(new_app, mode):
    """M4: several shifts produce earnings and unlocks and a returning guest; save and reload
    keep everything, never paying twice; offline and with the AI (the mock backend)."""
    app = new_app
    app.cheat_level = None  # the level earned
    if mode == "mock":
        app.connect({"BAR_CADENZA_AI_MODE": "mock"})
    app.new_game("en")
    start = app.cash
    app.go(PreShift(app))
    click(app, "open")
    first = [part(app, mode, served=g != "finn_dune") for g in GUESTS]  # Finn has no drink
    assert first == [f"{g}_first_visit" for g in GUESTS]
    if mode == "mock":  # each conversation judged as each guest left
        wait_for(app, lambda: not any(r.pending for r in app.results.values()))
        assert all(r.rapport.score is not None for r in app.results.values())
    click(app, "close")
    rows = {row[0]: row for row in app.scene.summary_rows()}
    assert rows["Margot Hale"][3] == rows["Theo Park"][3] == "Stranger → Acquaintance"
    assert rows["Finn Dune"][3] == "Stranger (1 / 2)"  # nothing served: bond 1
    night = sum(r.sale + r.tip(app.catalogue.balance) for r in app.results.values())
    assert app.cash == start + night > start  # sales and tips, once
    assert app.xp == 50 + 50 + 10
    click(app, "next")
    assert isinstance(app.scene, PreShift) and app.level == 2  # 110 XP: level 2 opens
    assert app.scene.level_up and "monkey_shoulder" in app.stock  # its packs, once
    assert app.progress.recipe("cape_codder")  # a level-2 recipe

    before = kept(app)
    reload(app)  # between nights
    assert isinstance(app.scene, PreShift) and kept(app) == before
    click(app, "open")
    assert part(app, mode) == "margot_hale_return"  # she comes back, as an Acquaintance
    before = kept(app)
    reload(app)  # mid-night: back at the bar for the next guest, at the night's level
    assert isinstance(app.scene, Bar) and kept(app) == before and app.level == 2
    assert part(app, mode) == "theo_park_return"
    assert part(app, mode, served=False) == "finn_dune_casual"  # a Stranger still
    click(app, "close")
    assert len(app.scene.summary_rows()) == 3  # the reload kept the night's first guest
    click(app, "next")
    before = kept(app)
    reload(app)
    assert kept(app) == before and app.session.shift == 3  # nothing paid twice


def test_a_save_from_the_released_package_plays_on_with_three_guests(new_app, monkeypatch):
    """D043: a save the 2026-12-02 package wrote (schema 4; Margot on shift 1, Theo on 2, the
    next shift stored) opens at level 1 before its next night, which brings all three."""
    app = new_app
    app.cheat_level = None
    monkeypatch.setattr(saves, "MIGRATIONS", saves.MIGRATIONS[:4])
    monkeypatch.setattr(saves, "SCHEMA_VERSION", 4)
    path = create_save(app.saves, Session("en", 3))
    for shift, guest in ((1, "margot_hale"), (2, "theo_park")):
        record_visit(path, dataclasses.replace(record(shift, guest), mode="offline"))
    monkeypatch.undo()
    app.go(MainMenu(app))
    click(app, "continue")
    assert isinstance(app.scene, PreShift) and app.session.shift == 3 and app.level == 1
    click(app, "open")
    night = [part(app, served=False) for _ in GUESTS]
    assert night == ["margot_hale_return", "theo_park_return", "finn_dune_first_visit"]
    click(app, "close")
    assert load_save(path).shift == 4


def actions(bar) -> list[str]:
    return [action for action, _ in bar.buttons.items]


def test_serve_becomes_clear_the_bar_and_the_next_guest_waits_for_it(new_app):
    """The user's request 2026-12-07: the used tools and glass stay until Clear the bar."""
    app = new_app
    app.new_game("en")
    app.go(PreShift(app))
    click(app, "open")
    bar = app.scene
    v = bar.visit
    assert "serve" in actions(bar) and "clear" not in actions(bar)
    glass_on(v)
    assert make(v, "gimlet", app.sim.sim_ns) is Outcome.PLEASED
    bar.spirit = "gordons"  # a bottle fetched to the counter
    app.frame([], 0)
    assert "clear" in actions(bar) and "serve" not in actions(bar) and not bar.bar_tidy()
    click(app, "clear")  # while she drinks: the tools, not her glass
    assert bar.notice == "bar.cleared" and bar.spirit is None and bar.bar_tidy()
    assert v.glass_id and not v.vessels["shaker"].total_ul and not v.shaker_top.strainer.on
    v.leave()
    app.frame([], 0)
    assert v.glass_id and not bar.bar_tidy() and bar.notice == "bar.clear_first"
    for _ in range(10):
        app.frame([], S)
    assert app.scene is bar  # nobody comes in to an uncleared bar
    click(app, "clear")
    assert v.glass_id is None and bar.bar_tidy() and bar.notice == "bar.guest_left"
    for _ in range(6):
        app.frame([], S)
    assert app.scene is not bar and app.scene.visit.guest.character_id == "theo_park"
