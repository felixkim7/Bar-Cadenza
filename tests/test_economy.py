"""T031: the bar's money and stock. Prices, costs and tips in whole cents; what a visit used
and wasted is what its drinks consumed; a bottle runs dry and an empty one can't be picked;
only what can be made is offered; each visit's sale and tip are paid once across a repeat, a
retry and a reload; stock is bought with the cash, never into debt; a save from before gets
a new game's books; the Inventory tab, the bill and the bar's notices in both languages.
Since D048 each bottle is an item of its own, counted and priced apart."""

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
    name,
    pack,
    packs_of,
    price,
    sale,
    short,
    tip,
    worth,
)
from bar_cadenza.systems.visit import OutOfStock, Visit, script_for_shift
from bar_cadenza.ui.recipe_book import BOOK, CONTROLS
from bar_cadenza.ui.stock import PACK_W, VIEW


@pytest.fixture(scope="module")
def catalogue():
    return load_catalogue(resource_root())


def stocked(catalogue, shift=1, seat=0, **changes) -> Visit:
    """A visit of the night's guest in `seat` (0 Margot, 1 Theo; T033) with a new game's
    stock, `changes` (item=units) made to it."""
    stock = packs_of(catalogue, catalogue.items) | changes
    script = script_for_shift(catalogue, shift, seat=seat)
    return Visit(catalogue, script, shift, "en", stock=stock)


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
    assert price(catalogue, "bees_knees") == 800  # the house gin, Gordon's: $1.58 × 4, at least $8
    hendricks = {"hendricks_gin": 60_000}
    assert price(catalogue, "bees_knees", hendricks) == 1450  # $3.55 × 4, up to the next $0.50
    prices = [price(catalogue, r) for r in catalogue.recipes]
    assert all(p >= 800 and p % 50 == 0 for p in prices)
    bottles = {"bombay_sapphire": 700_000, "gordons": 700_000, "lemon_twist": 3}
    assert worth(catalogue, bottles) == 2600 + 1500 + 60  # each bottle at its price, pieces
    assert worth(catalogue, {"bombay_sapphire": 135}) == 1  # half a cent rounds up
    assert worth(catalogue, {}) == 0
    b = catalogue.balance
    assert [tip(b, 1100, band, True) for band in ("low", "neutral", "high")] == [55, 165, 275]
    assert tip(b, 1100, "high", False) == 137  # halved, rounded down
    assert tip(b, 0, "high", True) == 0  # no sale, no tip
    paid = {
        o: sale(catalogue, VisitRecord("x", 1, "margot_hale", "bees_knees", o), hendricks)
        for o in Outcome
    }
    assert paid == {
        Outcome.PLEASED: 1450,
        Outcome.POOR_FIT: 1450,
        Outcome.POORLY_MADE: 1450,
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
    assert v.used == v.wasted == {"gordons": 30_000, "lemon_twist": 1}  # the house gin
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
            "gordons": 30_000 + 80_000 + 60_000,
            "house_lemon_juice": 22_500,
            "house_honey_syrup": 22_500,
            "lemon_twist": 1,
        }
    )
    assert v.wasted == {"gordons": 30_000 + 80_000, "lemon_twist": 1}  # the glass got the rest
    assert v.left("gordons") == 700_000 - 170_000


def test_a_bottle_runs_dry_and_an_empty_one_or_garnish_cannot_be_picked(catalogue):
    v = glass_on(stocked(catalogue, gordons=10_000, lemon_twist=1))
    v.pick_bottle("gin")
    v.aim("jigger", 0)
    assert v.start_pour(0)
    v.update(2 * S)  # two seconds would pour 40 ml
    assert v.pour.dry and v.pour.poured_ul == 10_000 and v.left("gordons") == 0
    v.end_pour(2 * S)
    with pytest.raises(OutOfStock):  # the bottle still over the jigger
        v.start_pour(3 * S)
    v.finish_pour(3 * S)
    with pytest.raises(OutOfStock) as out:
        v.pick_bottle("gin", "gordons")
    assert out.value.item == "gordons" and v.bottle is None
    v.pick_bottle("gin")  # the house pour: the cheapest gin with some left
    assert v.item == "bombay_sapphire"
    v.put_down()
    v.pick_garnish("lemon_twist")
    assert v.add_garnish("glass", 3 * S) and v.left("lemon_twist") == 0
    with pytest.raises(OutOfStock):
        v.pick_garnish("lemon_twist")
    v.pick_pick("ball")
    with pytest.raises(OutOfStock):
        v.skewer("lemon_twist")
    assert v.used == {"gordons": 10_000, "lemon_twist": 1}
    unlimited = Visit(catalogue, script_for_shift(catalogue, 1), 1, "en")  # no stock: no limits
    assert unlimited.left("gordons") is None and unlimited.makeable == unlimited.available


def test_only_what_can_be_made_is_offered(catalogue):
    first = Visit(catalogue, script_for_shift(catalogue, 1), 1, "en").makeable[0]
    needs = catalogue.recipes[first].ingredients[0].ingredient_id
    margot = stocked(catalogue, **dict.fromkeys(catalogue.items_of[needs], 0))  # on one there is
    assert margot.order.kind == "recommendation"
    assert margot.recipe_id is None  # the card waits for the player's pin (D057)
    assert first not in margot.makeable
    theo = stocked(catalogue, seat=1, bacardi_carta_blanca=0)  # his Daiquiri listed all the same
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
    app.finish_visit(visit(), DRINK, (), {"gordons": 60_000}, {"gordons": 5_000})
    app.finish_visit(visit(), DRINK, (), {"gordons": 60_000}, {"gordons": 5_000})  # a repeat
    assert app.cash == 20_000 + 800  # paid; the tip waits for the judgement
    result = app.results[EID]
    assert (result.sale, result.used, result.wasted) == (800, 129, 11)  # at $15 a bottle
    frames_until(app, lambda: app.results[EID].rapport.why == "network")
    app.judge_again(EID)  # Retry
    frames_until(app, lambda: not app.results[EID].pending)
    assert app.results[EID].rapport.band == "neutral" and app.cash == 20_000 + 800 + 120
    app.settle()  # leaving the results screen
    assert app.continue_game() is None and app.cash == 20_000 + 800 + 120  # a reload
    assert ledger(app.save_path) == [
        ("start", None, 20_000),
        ("sale", EID, 800),
        ("tip", EID, 120),
    ]
    assert app.stock["gordons"] == 700_000 - 60_000
    (row,) = load_results(app.save_path)
    assert (row.sale, row.used, row.wasted) == (800, 129, 11)


def test_a_visit_not_judged_pays_its_tip_with_its_sale_and_an_unserved_one_nothing(new_app):
    app = new_app
    app.new_game("ko")  # no AI service: not judged, the neutral tip
    app.finish_visit(visit(mode="offline"), DRINK)
    assert app.cash == 20_000 + 800 + 120
    gone = VisitRecord("shift2-theo_park", 2, "theo_park", None, Outcome.NOT_SERVED)
    rum = {"bacardi_carta_blanca": 20_000}
    app.finish_visit(gone, None, (), rum, rum)
    assert app.cash == 20_000 + 800 + 120 and app.stock["bacardi_carta_blanca"] == 680_000
    assert [k for k, _, _ in ledger(app.save_path)] == ["start", "sale", "tip"]
    assert app.continue_game() is None and app.cash == 20_000 + 800 + 120


def test_stock_is_bought_with_the_cash_and_never_into_debt(new_app):
    app = new_app
    app.new_game("en")
    assert app.buy({"bombay_sapphire": 1}) == "stock.bought"
    assert app.cash == 20_000 - 2600 and app.stock["bombay_sapphire"] == 1_400_000
    assert app.stock["gordons"] == 700_000  # another gin, counted apart
    assert app.buy({"bombay_sapphire": 7}) == "stock.short"  # $182.00 with $174.00
    assert app.cash == 17_400 and app.stock["bombay_sapphire"] == 1_400_000
    assert app.buy({}) is None
    assert app.continue_game() is None
    assert (app.cash, app.stock["bombay_sapphire"]) == (17_400, 1_400_000)
    assert ledger(app.save_path)[-1] == ("purchase", None, -2600)
    db = sqlite3.connect(app.save_path)
    with pytest.raises(sqlite3.IntegrityError, match="not enough cash"), db:
        db.execute("INSERT INTO ledger (kind, cents, at) VALUES ('purchase', -17401, 'now')")
    db.close()
    assert ledger(app.save_path)[-1] == ("purchase", None, -2600)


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
    assert app.cash == 20_000 and app.stock == packs_of(app.catalogue, app.catalogue.items)
    assert app.results[EID].sale == 0 and not app.results[EID].pending
    assert ledger(path) == [("start", None, 20_000)]  # no money before T031
    db = sqlite3.connect(path)
    assert db.execute("PRAGMA user_version").fetchone() == (SCHEMA_VERSION,)
    db.close()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_stock_tab_buys_before_a_shift_and_only_shows_at_the_bar(new_app, lang):
    app = new_app
    app.new_game(lang)
    app.stock["house_lemon_juice"] = 100_000  # under a quarter of a litre: low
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
    for item in app.catalogue.items:  # each pack and its price fits, Johnnie Walker Blue's too
        p = pack(app.catalogue, item)
        assert f[17].size(f"{page.amount(item, p.units)} · {dollars(p.cents)}")[0] <= PACK_W - 8
    app.frame([E(pygame.TEXTINPUT, text="gin")], 0)  # by the ingredient's name: every gin
    gins = ["tanqueray_no_ten", "bombay_sapphire", "hendricks_gin", "gordons"]
    assert [i for i in page.found(book.query()) if i in gins] == gins
    tap(app, book.holds()["book:stock:buy:bombay_sapphire"].center)
    assert app.cash == 20_000 - 2600 and app.stock["bombay_sapphire"] == 1_400_000
    bombay = getattr(name(app.catalogue, "bombay_sapphire"), lang)
    assert page._name("bombay_sapphire") == bombay and bombay != page._name("gordons")
    assert page.said == t("stock.bought", item=bombay, price="$26.00")
    tap(app, book.holds()["book:stock:restock"].center)
    assert app.cash == 20_000 - 2600 - 500 and app.stock["house_lemon_juice"] == 1_100_000
    assert page.restock_label() == t("stock.all_set")
    app.frame([], 0)
    assert all(VIEW.colliderect(r) for k, r in book.holds().items() if ":buy:" in k)

    app.go(Bar(app))  # at the bar: shown, not sold
    app.frame([], 0)
    bar = app.scene
    bar.open_book("stock")
    app.frame([], 0)
    assert not any(":buy:" in k or "restock" in k for k in bar.book.holds())
    assert bar.book.stock.left("bombay_sapphire") == 1_400_000


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_bill_shows_the_money_and_fits(new_app, lang):
    app = new_app
    app.connect({"BAR_CADENZA_AI_MODE": "mock"})
    app.new_game(lang)
    gate = blocked(app)
    app.finish_visit(visit(), DRINK, (), {"gordons": 60_000}, {"gordons": 5_000})
    app.go(Results(app))
    app.frame([], 0)
    cells = app.scene.bill()
    assert [amount for _, amount in cells] == ["$8.00", "…", "−$1.29", "$0.11", "…", "$208.00", "…"]
    room = BILL.w // len(cells) - 8
    for label, amount in cells:
        assert app.scene.label_font.size(label)[0] <= room
        assert app.small_font.size(amount)[0] <= room
    gate.set()
    frames_until(app, lambda: not app.results[EID].pending)
    amounts = [amount for _, amount in app.scene.bill()]
    assert amounts == ["$8.00", "$1.20", "−$1.29", "$0.11", "$7.91", "$209.20", "+50"]  # XP (T032)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_bar_says_when_a_bottle_is_out_or_runs_dry(new_app, lang):
    app = new_app
    app.new_game(lang)
    app.session.visited.add("shift1-margot_hale")  # Theo next: his Daiquiri, white rum
    app.stock["bacardi_carta_blanca"] = 0
    app.go(Bar(app))
    app.frame([], 0)
    bar, t = app.scene, app.t
    press(app, "row:white_rum")
    rum = getattr(name(app.catalogue, "bacardi_carta_blanca"), lang)  # the bottle by its name
    assert bar.notice == "bar.out_of" and bar.visit.bottle is None
    assert t("bar.out_of", item=rum) in bar.status_lines(app.sim.sim_ns)
    app.stock["house_lime_juice"] = 5_000
    bar.visit.stock["house_lime_juice"] = 5_000
    press(app, "row:lime_juice")
    press(app, "vessel:jigger")
    hold_at = bar.router.holds["pour"].center
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=hold_at, button=1)], 0)
    app.frame([], S // 5)  # 4 ml of the 5: tilted and flowing
    assert bar.flowing() and "pour_to_jigger" in bar.sounding
    app.frame([], S)  # a second would pour 20 ml
    lime = getattr(name(app.catalogue, "house_lime_juice"), lang)  # house-made: the juice
    assert bar.visit.pour.dry
    assert t("bar.ran_dry", item=lime) in bar.status_lines(app.sim.sim_ns)
    assert not bar.flowing() and "pour_to_jigger" not in bar.sounding  # no stream, no sound
    app.frame([E(pygame.MOUSEBUTTONUP, pos=hold_at, button=1)], 0)
    assert bar.visit.vessels["jigger"].total_ul == 5_000


def test_each_bottle_is_an_item_counted_and_priced_on_its_own(catalogue):
    """D048: two gins are two items, each with its own name, price and count; a drink's price
    follows the bottles it was poured from; a pour takes the cheapest bottle with some left
    unless one is named; a recipe can be made from all of an ingredient's bottles; waste is
    split by the share each bottle gave."""
    gins = ["tanqueray_no_ten", "bombay_sapphire", "hendricks_gin", "gordons"]
    assert catalogue.items_of["gin"] == gins and "gin" not in catalogue.items
    assert catalogue.items_of["lemon_twist"] == ["lemon_twist"]  # garnishes by the piece
    assert (name(catalogue, "bombay_sapphire").en, name(catalogue, "gordons").en) == (
        "Bombay Sapphire",
        "Gordon's London Dry Gin",
    )
    assert name(catalogue, "house_lime_juice") == catalogue.ingredients["lime_juice"].name
    assert [pack(catalogue, g).cents for g in gins] == [3600, 2600, 3800, 1500]
    assert pack(catalogue, "house_lime_juice") == catalogue.balance.packs["juice"]
    stock = packs_of(catalogue, catalogue.items)
    assert set(stock) == set(catalogue.items) and stock["johnnie_walker_blue"] == 700_000
    blue, black = ({"johnnie_walker_blue": 22_500}, {"johnnie_walker_black": 22_500})
    assert price(catalogue, "blood_and_sand", blue) == 3850  # Blue Label: far dearer
    assert price(catalogue, "blood_and_sand", black) == 1450
    overpoured = {"johnnie_walker_black": 90_000}  # 90 ml for 22.5: the price as written
    assert price(catalogue, "blood_and_sand", overpoured) == 1450

    v = glass_on(stocked(catalogue, gordons=0))
    v.choose_recipe("bees_knees")
    bees = catalogue.recipes["bees_knees"]
    assert not short(catalogue, bees, v.left)  # Gordon's is out, the other gins are not
    out = dict.fromkeys(gins, 0) | {"hendricks_gin": 30_000}
    assert short(catalogue, bees, lambda item: out.get(item, 700_000)) == ["gin"]  # 30 of 60
    now = 0
    for bottle in ("bombay_sapphire", "hendricks_gin"):  # 30 ml from each, into the shaker
        v.pick_bottle("gin", bottle)
        v.aim("shaker", now)
        v.start_pour(now)
        now += S * 3 // 2
        v.end_pour(now)
        v.finish_pour(now)
    with pytest.raises(ValueError):
        v.pick_bottle("gin", "jameson")  # not a gin
    for item in v.recipe.ingredients[1:]:
        now = pour(v, item.ingredient_id, item.volume_ul, now)
    assert v.left("bombay_sapphire") == v.left("hendricks_gin") == 670_000
    assert v.left("tanqueray_no_ten") == 700_000
    v.serve(strain(v, shake(v, now, 3.5)))
    used, wasted = v.used, v.wasted
    assert used["bombay_sapphire"] == used["hendricks_gin"] == 30_000
    assert wasted.get("bombay_sapphire", 0) == wasted.get("hendricks_gin", 0)  # an even split
    assert price(catalogue, "bees_knees", v.served_from) == 1250  # half Bombay, half Hendrick's
