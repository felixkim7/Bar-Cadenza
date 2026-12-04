"""T031: the bar's money and stock. Prices, costs and tips in whole cents; what a visit used
and wasted is what its drinks consumed; a bottle runs dry and an empty one can't be picked;
only what can be made is offered; each visit's sale and tip are paid once across a repeat, a
retry and a reload; stock is bought with the cash, never into debt; a save from before gets
a new game's books; the Stock tab, the bill and the bar's notices in both languages."""

import itertools
import sqlite3
from collections import Counter

import pygame
import pytest
from conftest import glass_on, strain
from test_discard import measure
from test_results import DRINK, EID, blocked, click, frames_until, judge_with, visit
from test_visit import E, S, pour, press, shake

from bar_cadenza.ai.client import build_request
from bar_cadenza.ai.rapport import mock_rapports
from bar_cadenza.app.main import load_catalogue
from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.encounter import Outcome, VisitRecord
from bar_cadenza.domain.session import Session
from bar_cadenza.persistence import saves
from bar_cadenza.persistence.saves import SCHEMA_VERSION, create_save, load_results, record_visit
from bar_cadenza.scenes.shell import BILL, Bar, PreShift, Results
from bar_cadenza.systems.economy import (
    dollars,
    price,
    sale,
    starting_stock,
    tip,
    worth,
)
from bar_cadenza.systems.visit import OutOfStock, Visit, script_for_shift
from bar_cadenza.ui.recipe_book import BOOK, CONTROLS
from bar_cadenza.ui.stock import PACK_W, VIEW


@pytest.fixture(scope="module")
def catalogue():
    return load_catalogue(resource_root())


def stocked(catalogue, shift=1, **changes) -> Visit:
    """A visit with a new game's stock, `changes` (ingredient=units) made to it."""
    stock = starting_stock(catalogue) | changes
    return Visit(catalogue, script_for_shift(catalogue, shift), shift, "en", stock=stock)


def tap(app, at) -> None:
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=at, button=1)], 0)
    app.frame([E(pygame.MOUSEBUTTONUP, pos=at, button=1)], 0)


def ledger(path) -> list[tuple]:
    db = sqlite3.connect(path)
    try:
        return db.execute(
            "SELECT kind, encounter_id, cents FROM ledger ORDER BY entry_id"
        ).fetchall()
    finally:
        db.close()


def test_prices_costs_and_tips_are_whole_cents(catalogue):
    assert price(catalogue, "bees_knees") == 1100  # $2.69 of it × 4, up to the next $0.50
    prices = [price(catalogue, r) for r in catalogue.recipes]
    assert all(p >= 800 and p % 50 == 0 for p in prices)
    assert worth(catalogue, {"gin": 700_000, "lemon_twist": 3}) == 2800 + 60  # a bottle, pieces
    assert worth(catalogue, {"gin": 125}) == 1  # half a cent rounds up
    assert worth(catalogue, {}) == 0
    b = catalogue.balance
    assert [tip(b, 1100, band, True) for band in ("low", "neutral", "high")] == [55, 165, 275]
    assert tip(b, 1100, "high", False) == 137  # halved, rounded down
    assert tip(b, 0, "high", True) == 0  # no sale, no tip
    paid = {
        o: sale(catalogue, VisitRecord("x", 1, "margot_hale", "bees_knees", o)) for o in Outcome
    }
    assert paid == {
        Outcome.PLEASED: 1100,
        Outcome.POOR_FIT: 1100,
        Outcome.POORLY_MADE: 1100,
        Outcome.UNFINISHED: 0,
        Outcome.NOT_SERVED: 0,
    }
    assert [dollars(c) for c in (1100, -310, 123_450, 5)] == [
        "$11.00",
        "−$3.10",
        "$1,234.50",
        "$0.05",
    ]


def test_what_a_visit_used_and_wasted_is_what_its_drinks_consumed(catalogue):
    v = glass_on(stocked(catalogue))
    v.choose_recipe("bees_knees")
    now = pour(v, "gin", 30_000)  # a first try, thrown out with its garnish
    v.pick_garnish("lemon_twist")
    assert v.add_garnish("glass", now)
    assert v.discard(now)
    assert v.used == v.wasted == {"gin": 30_000, "lemon_twist": 1}
    glass_on(v)
    now = measure(v, "gin", 4, now)  # 80 ml at a 60 ml jigger: 20 ml spilled...
    assert v.pick_jigger() and v.dump_jigger() == 60_000  # ...the rest poured away
    for item in v.recipe.ingredients:
        now = pour(v, item.ingredient_id, item.volume_ul, now)
    v.serve(strain(v, shake(v, now, 3.5)))
    consumed = Counter()
    for drink in v.encounter.drinks:
        consumed.update(drink.consumed.ingredients)
        consumed.update(drink.consumed.garnishes)
    assert (
        v.used
        == dict(consumed)
        == {
            "gin": 30_000 + 80_000 + 60_000,
            "lemon_juice": 22_500,
            "honey_syrup": 22_500,
            "lemon_twist": 1,
        }
    )
    assert v.wasted == {"gin": 30_000 + 80_000, "lemon_twist": 1}  # the glass got the rest
    assert v.left("gin") == 700_000 - 170_000


def test_a_bottle_runs_dry_and_an_empty_one_or_garnish_cannot_be_picked(catalogue):
    v = glass_on(stocked(catalogue, gin=10_000, lemon_twist=1))
    v.pick_bottle("gin")
    v.aim("jigger", 0)
    assert v.start_pour(0)
    v.update(2 * S)  # two seconds would pour 40 ml
    assert v.pour.dry and v.pour.poured_ul == 10_000 and v.left("gin") == 0
    v.end_pour(2 * S)
    with pytest.raises(OutOfStock):  # the bottle still over the jigger
        v.start_pour(3 * S)
    v.finish_pour(3 * S)
    with pytest.raises(OutOfStock) as out:
        v.pick_bottle("gin")
    assert out.value.ingredient_id == "gin" and v.bottle is None
    v.pick_garnish("lemon_twist")
    assert v.add_garnish("glass", 3 * S) and v.left("lemon_twist") == 0
    with pytest.raises(OutOfStock):
        v.pick_garnish("lemon_twist")
    v.pick_pick("ball")
    with pytest.raises(OutOfStock):
        v.skewer("lemon_twist")
    assert v.used == {"gin": 10_000, "lemon_twist": 1}
    unlimited = Visit(catalogue, script_for_shift(catalogue, 1), 1, "en")  # no stock: no limits
    assert unlimited.left("gin") is None and unlimited.makeable == unlimited.available


def test_only_what_can_be_made_is_offered(catalogue):
    first = Visit(catalogue, script_for_shift(catalogue, 1), 1, "en").recipe_id
    needs = catalogue.recipes[first].ingredients[0].ingredient_id
    margot = stocked(catalogue, **{needs: 0})  # a recommendation: the card on one there is
    assert margot.order.kind == "recommendation"
    assert margot.recipe_id != first and margot.recipe_id in margot.makeable
    assert first not in margot.makeable
    theo = stocked(catalogue, 2, white_rum=0)  # his named Daiquiri is listed all the same
    offered = build_request(theo, 0, "0" * 32).available_recipe_ids
    assert theo.order.recipe_id == "daiquiri" and "daiquiri" in offered
    rum = {r for r in theo.available if "white_rum" in catalogue.recipes[r].model_dump_json()}
    assert rum - {"daiquiri"} and not (rum - {"daiquiri"}) & set(offered)
    assert set(offered) == set(theo.makeable) | {"daiquiri"}


def test_a_sale_and_its_tip_are_paid_once_across_a_repeat_a_retry_and_a_reload(new_app):
    app = new_app
    app.connect({"BAR_CADENZA_AI_MODE": "mock"})
    app.new_game("en")
    assert app.cash == 20_000 and ledger(app.save_path) == [("start", None, 20_000)]
    sent, mock = [], mock_rapports(app.catalogue)

    def flaky(body):
        sent.append(body)
        if len(sent) == 1:
            raise OSError("no route")
        return mock(body)

    judge_with(app, flaky)
    app.finish_visit(visit(), DRINK, (), {"gin": 60_000}, {"gin": 5_000})
    app.finish_visit(visit(), DRINK, (), {"gin": 60_000}, {"gin": 5_000})  # a repeat
    assert app.cash == 20_000 + 1100  # paid; the tip waits for the judgement
    result = app.results[EID]
    assert (result.sale, result.used, result.wasted) == (1100, 240, 20)
    frames_until(app, lambda: app.results[EID].rapport.why == "network")
    app.judge_again(EID)  # Retry
    frames_until(app, lambda: not app.results[EID].pending)
    assert app.results[EID].rapport.band == "neutral" and app.cash == 20_000 + 1100 + 165
    app.settle()  # leaving the results screen
    assert app.continue_game() is None and app.cash == 20_000 + 1100 + 165  # a reload
    assert ledger(app.save_path) == [
        ("start", None, 20_000),
        ("sale", EID, 1100),
        ("tip", EID, 165),
    ]
    assert app.stock["gin"] == 700_000 - 60_000
    (row,) = load_results(app.save_path)
    assert (row.sale, row.used, row.wasted) == (1100, 240, 20)


def test_a_visit_not_judged_pays_its_tip_with_its_sale_and_an_unserved_one_nothing(new_app):
    app = new_app
    app.new_game("ko")  # no AI service: not judged, the neutral tip
    app.finish_visit(visit(mode="offline"), DRINK)
    assert app.cash == 20_000 + 1100 + 165
    gone = VisitRecord("shift2-theo_park", 2, "theo_park", None, Outcome.NOT_SERVED)
    app.finish_visit(gone, None, (), {"white_rum": 20_000}, {"white_rum": 20_000})
    assert app.cash == 20_000 + 1100 + 165 and app.stock["white_rum"] == 700_000 - 20_000
    assert [k for k, _, _ in ledger(app.save_path)] == ["start", "sale", "tip"]
    assert app.continue_game() is None and app.cash == 20_000 + 1100 + 165


def test_stock_is_bought_with_the_cash_and_never_into_debt(new_app):
    app = new_app
    app.new_game("en")
    assert app.buy({"gin": 1}) == "stock.bought"
    assert app.cash == 20_000 - 2800 and app.stock["gin"] == 1_400_000
    assert app.buy({"gin": 7}) == "stock.short"  # $196.00 with $172.00
    assert app.cash == 17_200 and app.stock["gin"] == 1_400_000
    assert app.buy({}) is None
    assert app.continue_game() is None
    assert (app.cash, app.stock["gin"]) == (17_200, 1_400_000)
    assert ledger(app.save_path)[-1] == ("purchase", None, -2800)
    db = sqlite3.connect(app.save_path)
    with pytest.raises(sqlite3.IntegrityError, match="not enough cash"), db:
        db.execute("INSERT INTO ledger (kind, cents, at) VALUES ('purchase', -17201, 'now')")
    db.close()
    assert ledger(app.save_path)[-1] == ("purchase", None, -2800)


def test_a_save_from_before_t031_gets_a_new_games_books(new_app, monkeypatch):
    app = new_app
    monkeypatch.setattr(saves, "MIGRATIONS", saves.MIGRATIONS[:5])
    monkeypatch.setattr(saves, "SCHEMA_VERSION", 5)
    path = create_save(app.saves, Session("en"))  # as T030 wrote it
    record_visit(path, visit(mode="offline"))
    db = sqlite3.connect(path)
    with db:
        db.execute(
            "INSERT INTO results VALUES (?, 80, 90, '[]', 'pending', NULL, 'neutral', NULL,"
            " NULL, NULL, 'then')",
            (EID,),
        )
    db.close()
    monkeypatch.undo()
    assert app.continue_game() is None
    assert app.cash == 20_000 and app.stock == starting_stock(app.catalogue)
    assert app.results[EID].sale == 0 and not app.results[EID].pending
    assert ledger(path) == [("start", None, 20_000)]  # no money before T031
    db = sqlite3.connect(path)
    assert db.execute("PRAGMA user_version").fetchone() == (SCHEMA_VERSION,)
    db.close()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_stock_tab_buys_before_a_shift_and_only_shows_at_the_bar(new_app, lang):
    app = new_app
    app.new_game(lang)
    app.stock["lemon_juice"] = 100_000  # under a quarter of a litre: low
    app.go(PreShift(app))
    app.frame([], 0)
    click(app, "stock")
    scene, t = app.scene, app.t
    book, page = app.scene.book, app.scene.book.stock
    assert scene.book_open and book.tab == "stock" and scene.searching
    holds = book.holds()
    assert all(BOOK.contains(r) for r in holds.values())
    for (a, ra), (b, rb) in itertools.combinations(holds.items(), 2):
        assert not ra.colliderect(rb), (a, b)
    assert page.restock_label() == t("stock.restock", price="$5.00")
    restock = holds["book:stock:restock"]
    assert restock.w <= CONTROLS.w // 2  # beside a search box at least as wide
    f = page.f
    packs = [page.amount(i, 1_000_000) for i in ("lemon_juice", "gin")] + [t("stock.pieces", n=20)]
    assert all(f[17].size(f"{p} · $28.00")[0] <= PACK_W - 8 for p in packs)
    app.frame([E(pygame.TEXTINPUT, text="gin")], 0)  # found in either language
    assert "gin" in page.found(book.query())
    tap(app, book.holds()["book:stock:buy:gin"].center)
    assert app.cash == 20_000 - 2800 and app.stock["gin"] == 1_400_000
    assert page.said == t("stock.bought", item=page._name("gin"), price="$28.00")
    tap(app, book.holds()["book:stock:restock"].center)
    assert app.cash == 20_000 - 2800 - 500 and app.stock["lemon_juice"] == 1_100_000
    assert page.restock_label() == t("stock.all_set")
    app.frame([], 0)
    assert all(VIEW.colliderect(r) for k, r in book.holds().items() if ":buy:" in k)

    app.go(Bar(app))  # at the bar: shown, not sold
    app.frame([], 0)
    bar = app.scene
    bar.open_book("stock")
    app.frame([], 0)
    assert not any(":buy:" in k or "restock" in k for k in bar.book.holds())
    assert bar.book.stock.left("gin") == 1_400_000


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_bill_shows_the_money_and_fits(new_app, lang):
    app = new_app
    app.connect({"BAR_CADENZA_AI_MODE": "mock"})
    app.new_game(lang)
    gate = blocked(app)
    app.finish_visit(visit(), DRINK, (), {"gin": 60_000}, {"gin": 5_000})
    app.go(Results(app))
    app.frame([], 0)
    cells = app.scene.bill()
    assert [amount for _, amount in cells] == ["$11.00", "…", "−$2.40", "$0.20", "…", "$211.00"]
    room = BILL.w // len(cells) - 8
    for label, amount in cells:
        assert app.scene.label_font.size(label)[0] <= room
        assert app.small_font.size(amount)[0] <= room
    gate.set()
    frames_until(app, lambda: not app.results[EID].pending)
    amounts = [amount for _, amount in app.scene.bill()]
    assert amounts == ["$11.00", "$1.65", "−$2.40", "$0.20", "$10.25", "$212.65"]


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_bar_says_when_a_bottle_is_out_or_runs_dry(new_app, lang):
    app = new_app
    app.new_game(lang)
    app.session.shift = 2  # Theo's named Daiquiri: white rum on the card
    app.stock["white_rum"] = 0
    app.go(Bar(app))
    app.frame([], 0)
    bar, t = app.scene, app.t
    press(app, "row:white_rum")
    name = getattr(app.catalogue.ingredients["white_rum"].name, lang)
    assert bar.notice == "bar.out_of" and bar.visit.bottle is None
    assert t("bar.out_of", item=name) in bar.status_lines(app.sim.sim_ns)
    app.stock["lime_juice"] = 5_000
    bar.visit.stock["lime_juice"] = 5_000
    press(app, "row:lime_juice")
    press(app, "vessel:jigger")
    hold_at = bar.router.holds["pour"].center
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=hold_at, button=1)], 0)
    app.frame([], S)  # a second would pour 20 ml
    lime = getattr(app.catalogue.ingredients["lime_juice"].name, lang)
    assert bar.visit.pour.dry
    assert t("bar.ran_dry", item=lime) in bar.status_lines(app.sim.sim_ns)
    app.frame([E(pygame.MOUSEBUTTONUP, pos=hold_at, button=1)], 0)
    assert bar.visit.vessels["jigger"].total_ul == 5_000
