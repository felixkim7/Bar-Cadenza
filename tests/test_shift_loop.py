"""T033: the multi-shift loop. Round 1 (D053): three guests a night, one after another,
each saved as they leave; Close the bar ends the night, whose screen shows every guest and
the night's bill; a reload mid-night goes back to the bar for the next guest at the level
the night started with."""

import dataclasses

import pytest
from test_results import DRINK
from test_visit import click

from bar_cadenza.app.main import load_catalogue
from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.encounter import Outcome, VisitRecord
from bar_cadenza.domain.session import Session
from bar_cadenza.persistence.saves import load_save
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
