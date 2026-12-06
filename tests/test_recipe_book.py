"""T018: the recipe book. Found by English or Korean name or ingredient, as typed (a Korean
syllable mid-composition, initial consonants alone); filtered by method, base spirit, other
ingredients, flavor, strength (dropdowns of checkboxes, D032) and what can be made now;
locked recipes shown with why. In the bar it opens over the stage without pausing, keeps the
chat draft, scrolls, and pins a recipe to the card."""

import itertools

import pygame
import pytest
from conftest import house, pin

from bar_cadenza.domain.session import Session
from bar_cadenza.scenes.shell import Bar
from bar_cadenza.systems.progression import Progress
from bar_cadenza.systems.recipe_book import GROUPS, RecipeBook, fold, initials
from bar_cadenza.ui.recipe_book import BOOK, NAME_W, TAG_W, TITLES, fitting

S = 1_000_000_000
E = pygame.event.Event
UNLOCKED = {  # at level 7 (T032): the house recipes of the beginner levels
    *("bees_knees", "daiquiri", "gin_rickey", "old_fashioned"),
    *("mojito", "pina_colada", "margarita", "gin_and_tonic"),  # T017C
}


@pytest.fixture
def house_app(new_app):
    """The game at level 7 with the house recipes only, so what a search finds can be listed
    here."""
    new_app.catalogue, new_app.cheat_level = house(new_app.catalogue), 7
    return new_app


@pytest.fixture
def book(house_app):
    return RecipeBook(house_app.catalogue, "en", house_app.progress)


def test_found_by_either_language_or_an_ingredient_as_typed(book):
    assert fold("Crème  de-Cassis") == "cremedecassis" and initials("네그로니") == "ㄴㄱㄹㄴ"
    for query in ("negroni", "NEG roni", "네그로니", "네그", "campari", "캄파리"):
        assert book.search(query) == ["negroni"], query
    assert book.search("넥") == ["negroni"]  # 네그 being typed: ㄱ still on 네
    assert book.search("ㄴㄱㄹㄴ") == ["negroni"]  # initial consonants
    assert book.search("dry mar") == ["dry_martini"]  # every word, anywhere in a name
    assert set(book.search("lemon")) == {
        "bees_knees",
        "dry_martini",
        "sidecar",
        "perfect_manhattan",
        "lemon_drop",
        "bloody_mary",
    }
    assert book.search("gin xyz") == []
    found = book.search()
    assert set(found) == set(book.recipes)
    assert set(found[: len(UNLOCKED)]) == UNLOCKED  # unlocked first


def test_filters_any_within_a_group_all_across_groups(book):
    def found(**filters):
        return set(book.search(filters=filters))

    built = {"old_fashioned", "gin_rickey", "negroni", "gin_and_tonic", "bloody_mary"}
    assert found(method={"build"}) == built | {"mojito", "caipirinha"}  # muddled too (T017C)
    assert found(method={"blend"}) == {"pina_colada", "frozen_daiquiri"}
    assert found(method={"build", "stir"}) >= {"manhattan", "negroni"}
    assert found(flavor={"bitter", "floral"}) == {"negroni", "bees_knees", "gin_and_tonic"}
    assert found(method={"stir"}, base={"gin"}) == {"dry_martini"}
    assert book.search("gin", {"flavor": {"sour"}}, makeable=True) == ["gin_rickey"]
    assert set(book.search(makeable=True)) == UNLOCKED
    # Strength from the alcohol by volume as served, after its ice melts in by its method.
    assert book.abv("gin_rickey") == pytest.approx(60 * 0.43 / 195)  # built, not stirred
    negroni = (30 * 0.43 + 30 * 0.25 + 30 * 0.16) / (90 * 1.2)  # built, stirred on ice
    assert book.abv("negroni") == pytest.approx(negroni)
    assert book.abv("daiquiri") == pytest.approx(60 * 0.4 / (100 * 1.25))  # shaken
    light = {"gin_rickey", "gin_and_tonic", "mojito", "bloody_mary"}
    assert found(strength={"light"}) == light | {"pina_colada", "frozen_daiquiri"}  # under 15%
    assert found(strength={"medium"}) == {"bees_knees", "daiquiri", "lemon_drop"}  # 15% to 22%
    assert len(found(strength={"strong"})) == 8  # the spirit-forward rest
    # Blended: its slush as much as the liquid (systems/ice.py).
    assert book.abv("pina_colada") == pytest.approx(60 * 0.4 / (195 * 2))
    assert "strong" not in book.options("flavor") and book.options("strength")[1] == "medium"
    # Ingredients: anything but the base spirit, the garnish too, in sections.
    assert found(ingredient={"campari", "soda_water"}) == {"negroni", "gin_rickey", "mojito"}
    assert found(ingredient={"cocktail_cherry"}) == {"manhattan"}
    assert found(ingredient={"lime_wedge"}) == {"gin_rickey", "caipirinha", "frozen_daiquiri"}
    base = ["gin", "white_rum", "cognac", "rye_whisky", "vodka", "tequila", "cachaca"]
    assert book.options("base") == base
    assert not set(book.options("ingredient")) & set(book.options("base"))
    kinds = {i: book.kind(i) for i in ("campari", "lemon_juice", "lime_wedge")}
    assert kinds == {"campari": "alcohol", "lemon_juice": "other", "lime_wedge": "garnish"}


def test_locked_and_unstocked_recipes_say_why(new_app):
    unlocks, opens = new_app.unlocks, new_app.unlocks.recipes["negroni"]
    book = RecipeBook(new_app.catalogue, "en", Progress(unlocks, 1))
    assert opens > 1 and book.locked("negroni") == opens and book.locked("daiquiri") is None
    assert not book.makeable("negroni") and book.makeable("daiquiri")
    book = RecipeBook(new_app.catalogue, "en", Progress(unlocks, opens))
    book.stocked.discard("campari")  # no bottle of it at the bar
    assert book.missing("negroni") == ["campari"] and not book.makeable("negroni")


def open_bar(app, lang="en") -> Bar:
    app.session = Session(language=lang)
    app.go(Bar(app))
    app.frame([], 0)
    return app.scene


def key(app, k, mod=0, dt=0):
    app.frame([E(pygame.KEYDOWN, key=k, mod=mod, unicode="", scancode=0)], dt)


def press(app, at):
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=at, button=1)], 0)
    app.frame([E(pygame.MOUSEBUTTONUP, pos=at, button=1)], 0)


def click(app, name):
    press(app, app.scene.router.holds[name].center)


def choose(app, rid):
    """↓ through the list until `rid` is chosen, scrolled into view."""
    for _ in app.scene.book.found():
        if app.scene.book.selected == rid:
            return
        key(app, pygame.K_DOWN)
    assert app.scene.book.selected == rid


def test_typing_in_the_book_keeps_the_chat_draft_and_time_going(house_app):
    app = house_app
    bar = open_bar(app)
    app.frame([E(pygame.TEXTINPUT, text="Hi")], 0)
    key(app, pygame.K_RETURN)  # said: the guest answers after a moment
    heard = len(bar.visit.lines)
    app.frame([E(pygame.TEXTINPUT, text="one more"), E(pygame.TEXTEDITING, text="ㅎ")], 0)
    key(app, pygame.K_f, pygame.KMOD_CTRL)  # the composition is kept in the draft
    assert bar.book_open and bar.router.field is bar.book.field and bar.field.text == "one moreㅎ"
    start = app.sim.sim_ns
    app.frame([E(pygame.TEXTINPUT, text="daiq")], S)
    app.frame([], S)
    assert app.sim.sim_ns - start == 2 * S and not bar.paused  # time goes on
    assert len(bar.visit.lines) > heard  # and the guest talks on
    assert bar.book.found() == ["daiquiri", "frozen_daiquiri"] and bar.field.text == "one moreㅎ"
    click(app, "book:chat")  # typing there again, then back to the search
    app.frame([E(pygame.TEXTINPUT, text="!")], 0)
    click(app, "book:search")
    assert bar.field.text == "one moreㅎ!" and bar.book.field.text == "daiq"
    lines = len(bar.visit.lines)
    key(app, pygame.K_RETURN)  # Enter in the search pins, never sends
    assert bar.visit.recipe_id == "daiquiri" and not bar.book_open
    assert len(bar.visit.lines) == lines and bar.field.text == "one moreㅎ!"
    assert bar.router.field is bar.field and bar.router.text_focus


def test_esc_closes_the_book_before_it_pauses(new_app):
    app = new_app
    bar = open_bar(app)
    click(app, "panel:transcript")  # (a panel's arrow still works with it open)
    press(app, bar.buttons.rects()[0].center)  # the Recipe book button
    assert bar.book_open and "book:search" in bar.router.holds and "look" not in bar.router.holds
    key(app, pygame.K_ESCAPE)
    assert not bar.book_open and not bar.paused
    key(app, pygame.K_ESCAPE)
    assert bar.paused
    key(app, pygame.K_ESCAPE)
    key(app, pygame.K_f, pygame.KMOD_CTRL)
    press(app, (BOOK.centerx, BOOK.bottom + 2))  # a click outside it
    assert not bar.book_open


def test_only_an_unlocked_recipe_is_pinned_and_at_any_time_before_serving(new_app):
    app = new_app
    app.cheat_level = 7  # the Negroni opens later (T032)
    bar = open_bar(app)
    assert bar.visit.recipe_id is None  # nothing on the card until pinned (D057)
    pin(bar.visit)
    key(app, pygame.K_f, pygame.KMOD_CTRL)
    first = bar.visit.recipe_id
    assert bar.book.selected == first and bar.why_not(first) == "On the card now."
    choose(app, "negroni")
    click(app, "book:row:negroni")
    click(app, "book:pin")
    assert bar.visit.recipe_id == first and bar.book_open
    assert bar.why_not("negroni") == f"Unlocks at level {app.unlocks.recipes['negroni']}."
    key(app, pygame.K_UP)  # ↑/↓ move through the list
    assert bar.book.selected == bar.book.found()[bar.book.found().index("negroni") - 1]
    now = app.sim.sim_ns
    bar.visit.pick_bottle("gin")  # a drink started, in the open shaker
    bar.visit.aim("shaker", now)
    bar.visit.start_pour(now)
    bar.visit.end_pour(now + S // 10)
    assert bar.why_not("daiquiri") is None  # still pinnable: until served (D057)


def test_dropdowns_filter_as_checked_and_close_when_left(house_app):
    app = house_app
    bar = open_bar(app)
    key(app, pygame.K_f, pygame.KMOD_CTRL)
    book = bar.book
    assert book._value("flavor") == "All"
    click(app, "book:drop:flavor")
    click(app, "book:opt:flavor:citrus")
    assert book.menu == "flavor" and book._value("flavor") == "Citrus"  # still open
    citrus = {"bees_knees", "daiquiri", "gin_rickey", "sidecar"}
    citrus |= {"frozen_daiquiri", "margarita", "lemon_drop"}  # T017C
    assert set(book.found()) == citrus
    click(app, "book:opt:flavor:floral")
    assert book._value("flavor") == "2 selected"  # citrus or floral: Bee's Knees already
    assert set(book.found()) == citrus
    click(app, "book:drop:flavor")  # its header again closes it
    assert book.menu is None
    click(app, "book:drop:strength")
    click(app, "book:all:strength")  # every strength: all the citrus or floral ones
    assert book.picked["strength"] == {"strong", "medium", "light"} and len(book.found()) == 7
    click(app, "book:all:strength")
    assert not book.picked["strength"]
    click(app, "book:opt:strength:strong")  # and across groups
    assert book.found() == ["margarita", "sidecar"] and book._value("strength") == "Strong"
    press(app, (BOOK.x + 20, BOOK.bottom - 12))  # the book's frame: closes the menu only
    assert book.menu is None and bar.book_open
    click(app, "book:drop:method")
    assert "book:menu" in bar.router.holds and "book:row:sidecar" in bar.router.holds
    key(app, pygame.K_ESCAPE)  # the menu first, then the book
    assert book.menu is None and bar.book_open
    click(app, "book:drop:method")
    click(app, "book:search")  # a press elsewhere in the book closes it and does its thing
    assert book.menu is None and bar.router.field is book.field
    click(app, "book:makeable")
    assert book.found() == ["margarita"] and book.selected == "margarita"
    click(app, "book:clear")
    assert len(book.found()) == len(app.catalogue.recipes) and not any(book.picked.values())


def test_long_details_scroll(new_app):
    app = new_app
    bar = open_bar(app)
    key(app, pygame.K_f, pygame.KMOD_CTRL)
    choose(app, "dry_martini")
    click(app, "book:row:dry_martini")
    for _ in range(20):  # Page Down as far as it goes, and no further
        key(app, pygame.K_PAGEDOWN)
    bar.draw(app.screen)
    most = bar.book.detail_scroll
    assert most > 0
    key(app, pygame.K_PAGEDOWN)
    bar.draw(app.screen)
    assert bar.book.detail_scroll == most
    at = bar.router.holds["book:pin"].midtop
    app.frame([E(pygame.MOUSEMOTION, pos=at, rel=(0, 0), buttons=(0, 0, 0))], 0)
    app.frame([E(pygame.MOUSEWHEEL, x=0, y=1, flipped=False, precise_x=0.0, precise_y=1.0)], 0)
    assert bar.book.detail_scroll == most - 40


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_book_fits_in_both_languages(new_app, lang):
    app = new_app
    bar = open_bar(app, lang)
    key(app, pygame.K_f, pygame.KMOD_CTRL)
    holds = {
        k: r for k, r in bar.router.holds.items() if k.startswith("book:") and k != "book:chat"
    }
    assert all(BOOK.contains(r) for r in holds.values())
    for (a, ra), (b, rb) in itertools.combinations(holds.items(), 2):
        assert not ra.colliderect(rb), (a, b)
    view, t = bar.book, app.t
    for rid in app.catalogue.recipes:  # each name whole beside its tag in the list
        name = view.book.name(rid)
        assert fitting(view.f, (22, 19, 17, 15), name, NAME_W).size(name)[0] <= NAME_W, rid
        assert view.f[15].size(t("book.level", level=9))[0] + 19 <= TAG_W
    for group in GROUPS:  # each dropdown's name whole; its menu in the book, options apart
        head = holds[f"book:drop:{group}"]
        assert view.f[15].size(t(TITLES[group]))[0] <= head.w - 34, group
        click(app, f"book:drop:{group}")
        menu = bar.router.holds
        assert BOOK.contains(menu["book:menu"])
        options = [r for k, r in menu.items() if k.startswith(("book:opt:", "book:all:"))]
        assert all(menu["book:menu"].contains(r) for r in options)
        for a, b in itertools.combinations(options, 2):
            assert not a.colliderect(b), group
        bar.draw(app.screen)
        if not view._menu_most:
            assert len(options) == len(view.book.options(group)) + 1
            continue
        # Too tall even in three columns (the ingredients): the wheel scrolls it (T017C).
        last = f"book:opt:{group}:{view.book.options(group)[-1]}"
        full = max(r.h for k, r in menu.items() if k.startswith("book:opt:"))
        assert menu.get(last, pygame.Rect(0, 0, 0, 0)).h < full  # below, cut off
        at = menu["book:menu"].center
        app.frame([E(pygame.MOUSEMOTION, pos=at, rel=(0, 0), buttons=(0, 0, 0))], 0)
        for _ in range(20):
            wheel = E(pygame.MOUSEWHEEL, x=0, y=-1, flipped=False, precise_x=0.0, precise_y=-1.0)
            app.frame([wheel], 0)
        assert view.menu_scroll == view._menu_most and bar.router.holds[last].h == full
        assert BOOK.contains(bar.router.holds["book:menu"])
        bar.draw(app.screen)
    key(app, pygame.K_ESCAPE)
