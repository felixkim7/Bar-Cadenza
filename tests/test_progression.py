"""T032: levels and relationships. XP for each finished visit, once, and saved; the level from
it, in bands; what each level opens (listed, else by rule) and the checks at startup; a level
opening an item opens the recipes waiting on it, an item not open cannot be picked and its
stock does not count, a named order not open is asked as a recommendation; a new game stocks
only what level 1 opens and a level's new items come with a free pack, once; an older save
starts at level 1; a guest's bond is their own, from the drink and the talk, never words."""

import dataclasses
import json
import shutil
import sqlite3
import uuid
from types import SimpleNamespace

import pygame
import pytest
from conftest import E, glass_on
from pydantic import ValidationError
from test_back_bar import ctrl
from test_bar_views import key
from test_evaluation import made, named
from test_results import DRINK, EID, visit
from test_visit import make, talk

from bar_cadenza.ai.client import accept, build_request
from bar_cadenza.ai.dialogue import AIError
from bar_cadenza.ai.mock import mock_backend
from bar_cadenza.ai.server import assemble, eligible_facts, handle, render
from bar_cadenza.app.main import StartupError, load_catalogue
from bar_cadenza.app.paths import content_files, resource_root
from bar_cadenza.domain.catalogue import (
    ContentError,
    Progression,
    ShakeStyle,
    Technique,
    build_catalogue,
)
from bar_cadenza.domain.encounter import Line, Outcome, ShakeMetrics, VisitRecord
from bar_cadenza.domain.session import Session
from bar_cadenza.persistence import saves
from bar_cadenza.persistence.saves import (
    CONTENT_VERSION,
    create_save,
    load_results,
    open_books,
    record_visit,
)
from bar_cadenza.scenes.shell import (
    TURN_NS,
    VIEW_NS,
    Bar,
    PreShift,
    Results,
    finding_text,
    recipe_lines,
)
from bar_cadenza.systems import economy
from bar_cadenza.systems.evaluation import Finding, evaluate
from bar_cadenza.systems.progression import (
    Progress,
    Unlocks,
    band,
    bond,
    level_for,
    problems,
    shake_style,
    stage,
    visit_xp,
)
from bar_cadenza.systems.recipe_book import RecipeBook
from bar_cadenza.systems.visit import Locked, Visit, script_for, script_for_shift

ROOT = resource_root()


@pytest.fixture(scope="module")
def catalogue():
    return load_catalogue(ROOT)


def moved(catalogue, kind: str, rid: str, to: int | None):
    """The catalogue with one ID of a kind ('items', 'tools', 'recipes') listed at level `to`
    instead (None: at no level)."""
    levels = []
    for lv in catalogue.progression.levels:
        ids = tuple(i for i in getattr(lv, kind) if i != rid)
        levels.append(lv.model_copy(update={kind: (*ids, rid) if lv.level == to else ids}))
    update = {"levels": tuple(levels)}
    return dataclasses.replace(
        catalogue, progression=catalogue.progression.model_copy(update=update)
    )


def test_twenty_levels_in_three_bands_each_dearer_than_the_last(catalogue):
    """The agreed shape (2026-12-06, provisional values, O009)."""
    p = catalogue.progression
    assert len(p.levels) == 20 and problems(catalogue) == []
    bands = [band(p, n) for n in (1, 7, 8, 14, 15, 20)]
    assert bands == ["beginner"] * 2 + ["intermediate"] * 2 + ["advanced"] * 2
    xp = [lv.xp for lv in p.levels]
    steps = [b - a for a, b in zip(xp, xp[1:])]
    assert (xp[1], xp[-1]) == (60, 5280) and all(a < b for a, b in zip(steps, steps[1:]))
    assert [level_for(p, x) for x in (0, 59, 60, 5279, 5280, 10**6)] == [1, 1, 2, 19, 20, 20]
    first = p.levels[0]
    assert set(first.recipes) == {
        *("daiquiri", "gimlet", "gin_fizz", "gin_rickey", "screwdriver", "vodka_soda"),
        "moscow_mule",  # Finn's first order (D052, D053)
    }
    assert set(first.items) == {
        *("gordons", "bacardi_carta_blanca", "smirnoff", "simply_orange", "singha_soda"),
        *("house_lime_juice", "house_lemon_juice", "house_simple_syrup", "lime_wedge"),
        "bundaberg_ginger_beer",  # for Finn's Moscow Mule (D052, D053)
    }
    assert first.tools == ("shaker", "crushed_ice")  # crushed ice from 1 (the user's request)
    unlocks = Unlocks(catalogue)  # everything has its level
    assert unlocks.items.keys() == catalogue.items.keys()
    assert unlocks.recipes.keys() == catalogue.recipes.keys()


def test_what_no_level_lists_opens_by_rule(catalogue):
    listed = Unlocks(catalogue)
    c = moved(moved(moved(catalogue, "items", "tanqueray_no_ten", None), "tools", "muddler", None),
              "recipes", "negroni", None)  # fmt: skip
    u = Unlocks(c)
    gins = [listed.items[k] for k in catalogue.items_of["gin"] if k != "tanqueray_no_ten"]
    assert u.items["tanqueray_no_ten"] == max(gins) + 1  # after the last listed gin
    assert u.tools["muddler"] == 1
    negroni = catalogue.recipes["negroni"]  # a tier-3 recipe: the advanced band's start
    assert negroni.unlock_level == 3 and u.ready(negroni) < c.progression.advanced_from
    assert u.recipes["negroni"] == c.progression.advanced_from
    c = moved(moved(catalogue, "items", "smirnoff", None), "items", "absolut_vodka", None)
    assert Unlocks(c).items["smirnoff"] == 1  # no vodka listed: its lowest tier's band


def test_bad_levels_are_named_at_startup(catalogue, tmp_path):
    late = moved(catalogue, "recipes", "negroni", 2)
    assert any(m.startswith("level 2: recipe 'negroni' needs") for m in problems(late))
    theo = moved(catalogue, "recipes", "daiquiri", 2)
    assert problems(theo) == [
        "visit 'theo_park_first_visit': orders 'daiquiri', not open at level 1"
    ]
    margot = catalogue
    for rid in ("gimlet", "gin_fizz", "gin_rickey"):  # her gin and citrus drinks
        margot = moved(margot, "recipes", rid, 2)
    assert problems(margot) == [
        "visit 'margot_hale_first_visit': no level-1 recipe fits what the guest asks for"
    ]
    twice = moved(catalogue, "recipes", "daiquiri", 1)
    levels = list(twice.progression.levels)
    levels[2] = levels[2].model_copy(update={"recipes": (*levels[2].recipes, "daiquiri")})
    twice = dataclasses.replace(
        twice, progression=twice.progression.model_copy(update={"levels": tuple(levels)})
    )
    assert problems(twice) == ["level 3: recipe 'daiquiri' is listed twice"]
    data = json.loads((ROOT / "content/catalog/progression.json").read_bytes())["progression"]
    data["levels"][1]["xp"] = 0
    with pytest.raises(ValidationError, match="each later level more"):
        Progression.model_validate(data)
    shutil.copytree(ROOT / "content", tmp_path / "content")  # the game refuses to start
    path = tmp_path / "content/catalog/progression.json"
    raw = json.loads(path.read_bytes())
    raw["progression"]["levels"][0]["items"].append("unicorn")
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(StartupError, match="level 1: unknown item 'unicorn'"):
        load_catalogue(tmp_path)


def test_xp_and_bond_count_the_drink_and_the_talk_never_the_words(catalogue):
    p = catalogue.progression
    assert visit_xp(p, Outcome.PLEASED, "high") == 60
    assert visit_xp(p, Outcome.UNFINISHED, "neutral") == 15
    assert visit_xp(p, Outcome.NOT_SERVED, "low") == 0

    def met(n, outcome, guest="margot_hale", words=1):
        lines = (Line("you", " ".join(["word"] * words)),)
        return VisitRecord(f"shift{n}-{guest}", n, guest, "gimlet", outcome, lines)

    visits = [
        met(1, Outcome.UNFINISHED),  # -1 + 0: never below 0
        met(2, Outcome.PLEASED),  # +1 + 2
        met(3, Outcome.POOR_FIT),  # 0 + 1 (not judged: neutral)
        met(4, Outcome.PLEASED, "theo_park"),  # another guest's
        met(5, Outcome.PLEASED, words=300),  # +1 + 1, however long
    ]
    bands = {"shift1-margot_hale": "low", "shift2-margot_hale": "high"}
    points = bond(p, visits, bands, "margot_hale")
    assert points == 6 and stage(p, points).stage_id == "regular"
    short = [*visits[:4], met(5, Outcome.PLEASED, words=1)]
    assert bond(p, short, bands, "margot_hale") == points  # words never count
    assert bond(p, visits, bands, "theo_park") == 2  # his one visit only
    assert [stage(p, n).stage_id for n in (0, 1, 2, 4, 5, 9)] == [
        *("stranger", "stranger", "acquaintance", "acquaintance", "regular", "confidant")
    ]


def test_a_level_opening_an_item_opens_the_recipes_waiting_on_it(catalogue):
    u = Unlocks(catalogue)
    stock = economy.packs_of(catalogue, catalogue.items)
    script = script_for_shift(catalogue, 1)

    def at(level):
        return Visit(catalogue, script, 1, "en", stock=stock, progress=Progress(u, level))

    waiting = [  # level 2's recipes that wait at level 1 for an ingredient it opens
        r
        for r, level in u.recipes.items()
        if level == 2 and any(w[0] == "ingredient" for w in u.waiting(r, 1))
    ]
    one, two = at(1), at(2)
    assert waiting and not set(waiting) & set(one.makeable) and set(waiting) <= set(two.makeable)
    book = RecipeBook(catalogue, "en", Progress(u, 1), lambda item: stock[item])
    assert not any(book.makeable(r) for r in waiting) and book.makeable("daiquiri")
    cola = next(i for i in catalogue.progression.levels[1].items if i in catalogue.bottles)
    with pytest.raises(Locked) as locked:
        one.pick_bottle(catalogue.items[cola], cola)
    assert locked.value.level == 2
    assert one.left(cola) == 0 and two.left(cola) == stock[cola]  # its stock does not count
    two.pick_bottle(catalogue.items[cola], cola)


def test_a_named_order_the_level_has_not_opened_is_asked_as_a_recommendation(catalogue):
    u = Unlocks(catalogue)
    theo = script_for_shift(catalogue, 1, seat=1).model_copy(update={"recipe_id": "negroni"})
    early = Visit(catalogue, theo, 2, "en", progress=Progress(u, 1))
    assert early.order.kind == "recommendation" and early.order.recipe_id is None
    assert early.recipe_id is None  # the card waits for the player's pin (D057)
    later = Visit(catalogue, theo, 2, "en", progress=Progress(u, u.recipes["negroni"]))
    assert later.order.kind == "named" and later.order.recipe_id == "negroni"


def test_xp_is_earned_once_and_saved_and_a_new_level_brings_its_packs(new_app):
    app = new_app
    app.cheat_level = None  # the level earned
    app.new_game("en")
    first = economy.packs_of(app.catalogue, Progress(app.unlocks, 1).items_open())
    assert app.level == 1 and app.stock == first and len(first) == 10
    app.finish_visit(visit(1, "offline"), DRINK)  # pleased, not judged: 40 + 10
    app.finish_visit(visit(1, "offline"), DRINK)  # the same visit again: nothing
    assert (app.xp, app.level) == (50, 1)
    app.finish_visit(visit(2, "offline"), DRINK)
    assert (app.xp, app.level) == (100, 1) and app.stock == first  # the shift goes on at 1
    app.rise()  # between shifts (the user's request)
    assert app.level == 2
    second = economy.packs_of(app.catalogue, Progress(app.unlocks, 2).items_open())
    assert app.stock == second  # a pack of each item level 2 opens, the rest untouched
    assert [r.xp for r in load_results(app.save_path)] == [50, 50]
    app.save_game(Session("en", shift=3))  # those nights are over (T033)
    app.xp, app.stock = 0, {}
    assert app.continue_game() is None
    assert (app.xp, app.level) == (100, 2) and app.stock == second  # no pack twice


def test_a_save_from_before_t032_starts_at_level_1(new_app, monkeypatch):
    """D043: like a new game, keeping its guests, memories and stock rows."""
    app = new_app
    app.cheat_level = None  # the level earned
    monkeypatch.setattr(saves, "MIGRATIONS", saves.MIGRATIONS[:6])
    monkeypatch.setattr(saves, "SCHEMA_VERSION", 6)
    path = create_save(app.saves, Session("en"))  # as T031 wrote it: a pack of everything
    every = economy.packs_of(app.catalogue, app.catalogue.items)
    open_books(path, 20_000, every)
    record_visit(path, visit(mode="offline"))
    db = sqlite3.connect(path)
    with db:
        db.execute(
            "INSERT INTO results (encounter_id, craft, fit, findings, status, band, updated_at)"
            " VALUES (?, 80, 90, '[]', 'final', 'neutral', 'then')",
            (EID,),
        )
    db.close()
    monkeypatch.undo()
    assert app.continue_game() is None
    assert (app.xp, app.level) == (0, 1) and app.stock == every
    assert load_results(path)[0].xp is None and app.visits[0].encounter_id == EID


def test_the_level_cheat_moves_the_level_at_once_and_saves_nothing(new_app):
    """Ctrl+Shift+↑/↓ (T032, for testing): one level up or down, within 1 and the last, the
    guest's visit and the recipe book too, with a level-up's packs; the XP stays as earned."""
    app = new_app
    app.cheat_level = None
    app.new_game("en")
    app.go(PreShift(app))
    app.go(Bar(app))
    app.frame([], 0)
    bar = app.scene
    assert app.level == 1 and "margarita" not in bar.visit.available
    view = bar.view

    def press(key, times=1):
        held = pygame.KMOD_CTRL | pygame.KMOD_SHIFT
        event = E(pygame.KEYDOWN, key=key, mod=held, unicode="", scancode=0)
        app.frame([event] * times, 0)

    press(pygame.K_UP, 6)  # held: the key repeats
    margarita = app.unlocks.recipes["margarita"]
    assert app.level == 7 and margarita <= 7 and "margarita" in bar.visit.available
    assert bar.book.book.locked("margarita") is None and bar.view == view  # no tilt
    assert set(app.stock) == set(Progress(app.unlocks, 7).items_open())  # their packs
    press(pygame.K_DOWN, 30)
    assert app.level == 1 and "margarita" not in bar.visit.available
    assert bar.book.book.locked("margarita") == margarita
    press(pygame.K_UP, 99)
    assert app.level == 20 and app.xp == 0
    assert all(r.xp in (None, 0) for r in load_results(app.save_path))  # nothing saved


# --- round 2: in the game ---
def level_one_bar(app, lang="en") -> Bar:
    """A new game at the level earned (1), at the bar."""
    app.cheat_level = None
    app.new_game(lang)
    app.go(Bar(app))
    app.frame([], 0)
    return app.scene


def test_what_the_level_has_not_opened_is_not_at_the_bar(new_app):
    app = new_app
    bar = level_one_bar(app)
    key(app, pygame.K_DOWN, VIEW_NS)  # the work station: the speed rack and the tray
    app.frame([], 0)
    shelves = {k for k in bar.router.holds if k.startswith("shelf:")}
    garnishes = {k for k in bar.router.holds if k.startswith("garnish:")}
    assert shelves == {"shelf:gordons", "shelf:bacardi_carta_blanca", "shelf:smirnoff"}
    assert garnishes == {"garnish:lime_wedge"}
    assert {"ice:big", "ice:small", "ice:crushed"} <= set(bar.router.holds)  # all from 1
    assert not {"pick:ball", "pick:ring"} & set(bar.router.holds)  # tools too
    key(app, pygame.K_UP, VIEW_NS)
    app.frame([], 0)
    tools = {"vessel:mixing_glass", "vessel:blender", "spoon", "muddler"}
    assert {"vessel:shaker", "vessel:jigger", "vessel:glass"} <= set(bar.router.holds)
    assert not tools & set(bar.router.holds)
    assert not {"mixing_glass", "blender", "spoon", "muddler"} & set(bar.tool_rects())
    ctrl(app, pygame.K_RIGHT, TURN_NS)  # the back bar: nothing open there yet
    assert not any(k.startswith("shelf:") for k in bar.router.holds)
    assert not bar.on_shelf("campari") and not bar.on_shelf("tanqueray_no_ten")
    app.cheat_level = app.unlocks.items["campari"]
    app.frame([], 0)
    assert bar.on_shelf("campari") and not bar.on_shelf("tanqueray_no_ten")
    ctrl(app, pygame.K_LEFT, TURN_NS)  # back at the counter, level 5: all but the blender
    assert tools - {"vessel:blender"} <= set(bar.router.holds)
    assert "vessel:blender" not in bar.router.holds


def test_a_locked_bottle_or_tool_pressed_says_when_it_opens(new_app):
    """A bottle from a card row, or a tool pressed anyway (the cheat lowering the level while
    it is in reach): never a crash."""
    app = new_app
    bar = level_one_bar(app)
    t = app.t

    def press(hold):
        bar._apply(("hold", hold))
        return t(bar.notice, what=bar.locked[0], level=bar.locked[1])

    assert press("shelf:campari") == "Opens at level 5: Campari."  # it crashed in round 1
    assert bar.visit.bottle is None
    assert press("spoon") == "Opens at level 2: Bar spoon." and not bar.visit.spoon
    assert press("muddler") == "Opens at level 4: Muddler." and not bar.visit.muddler
    assert press("pick:ball") == "Opens at level 7: Cocktail picks." and bar.visit.pick is None
    bar._apply(("hold", "shelf:gordons"))  # open: in hand
    assert bar.visit.bottle == "gin"
    press_up = E(pygame.KEYDOWN, key=pygame.K_UP, mod=pygame.KMOD_CTRL | pygame.KMOD_SHIFT)
    app.frame([press_up], 0)  # the level cheat: level 2
    bar._apply(("hold", "spoon"))
    assert bar.visit.spoon


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_before_a_shift_the_level_what_opened_and_the_inventory(new_app, lang):
    app = new_app
    app.cheat_level = None
    app.new_game(lang)
    shift = PreShift(app)
    assert shift.level_up is None
    assert (
        shift.level_text()
        == {
            "en": "Level 1 · Beginner · 0 / 60 XP",
            "ko": "레벨 1 · 초급 · 0 / 60 XP",
        }[lang]
    )
    first = set(shift.book.stock.found(""))
    assert first == set(app.catalogue.progression.levels[0].items)
    cash = app.cash
    assert app.buy({"campari": 1}) is None and app.cash == cash  # not open: not sold
    assert shift.why_not("negroni").startswith(
        {"en": "Unlocks at level 17: needs ", "ko": "레벨 17에 열립니다. 필요: "}[lang]
    )
    app.finish_visit(visit(1, "offline"), DRINK)
    assert dict(Results(app).bill())[t_xp(app)] == "+50"
    app.finish_visit(visit(2, "offline"), DRINK)
    shift = PreShift(app)
    opened = app.catalogue.progression.levels[1]
    names = {"en": ", Mixing glass, Bar spoon", "ko": ", 믹싱 글라스, 바 스푼"}[lang]
    assert shift.level_up_text() == app.t(
        "preshift.level_up",
        level=2,
        items=len(opened.items),
        recipes=len(opened.recipes),
        tools=names,
    )
    assert first < set(PreShift(app).book.stock.found(""))
    assert PreShift(app).level_up is None  # said once


def t_xp(app) -> str:
    return app.t("results.money.xp")


def test_the_ai_is_offered_only_what_is_open_and_its_locked_picks_are_refused(catalogue):
    u = Unlocks(catalogue)
    shop = Visit(catalogue, script_for_shift(catalogue, 1), 1, "en", progress=Progress(u, 1))
    request = build_request(shop, 0, uuid.uuid4().hex)
    assert set(request.available_recipe_ids) == set(catalogue.progression.levels[0].recipes)
    raw = json.dumps(
        {"utterance": "A Negroni?", "expression_id": "neutral", "intent": "order",
         "order_proposal": {"recipe_id": "negroni"}}
    )  # fmt: skip
    answer = handle(request.model_dump_json().encode(), catalogue, CONTENT_VERSION,
                    lambda context: raw, "live")  # fmt: skip
    assert answer[0] == 502 and json.loads(answer[1])["error"] == "INVALID_RESPONSE"
    forged = json.loads(mock_backend(catalogue)(request.model_dump_json().encode())[1])
    forged["reply"] |= {"intent": "order", "order_proposal": {"recipe_id": "negroni"}}
    with pytest.raises(AIError):
        accept((200, json.dumps(forged).encode()), request, catalogue)
    empty = economy.packs_of(catalogue, Progress(u, 1).items_open()) | {"bacardi_carta_blanca": 0}
    dry = Visit(catalogue, script_for_shift(catalogue, 1), 1, "en", stock=empty,
                progress=Progress(u, 1))  # fmt: skip
    offered = build_request(dry, 0, uuid.uuid4().hex).available_recipe_ids
    assert "daiquiri" not in offered  # no rum left: not offered either


# --- round 3: the shake style, the stirring guides and brands by level (D052) ---
FRONT = ("front_back", "diagonal")


def test_shake_styles_are_asked_from_level_8_as_the_table_says(catalogue):
    p, r = catalogue.progression, catalogue.recipes

    def asked(rid, level, p=p):
        return shake_style(p, r[rid], level)

    assert asked("daiquiri", 7) == {} and asked("negroni", 20) == {}  # beginner; not shaken
    assert asked("daiquiri", 8) == {"strength": "standard"}  # not gentle
    assert asked("daiquiri", 12) == {"strength": "standard", "pattern": FRONT}  # not up-down
    assert asked("daiquiri", 17) == {"strength": "vigorous", "pattern": FRONT}  # a sour
    for not_sour in ("mai_tai", "cosmopolitan", "gin_fizz"):  # lime or lemon, but no sours
        assert asked(not_sour, 17)["strength"] == "standard"  # (the user's request)
    assert asked("brown_derby", 17)["strength"] == "vigorous"  # grapefruit: a sour
    assert asked("mai_tai", 18)["levels"] == 2  # tier 3, not a sour: two levels from 15
    assert asked("pisco_sour", 10) == {"strength": "vigorous"}  # egg white
    assert asked("pisco_sour", 14)["levels"] == 2 and asked("pisco_sour", 18)["levels"] == 3
    assert r["last_word"].unlock_level == 3
    assert asked("last_word", 14).get("levels") is None and asked("last_word", 15)["levels"] == 2
    assert asked("last_word", 18)["levels"] == 3  # a tier-3 sour: the hard shake
    circular = p.shake_styles[-1].model_copy(update={"recipes": ("daiquiri",)})  # named (D052)
    q = p.model_copy(update={"shake_styles": (*p.shake_styles[:-1], circular)})
    assert asked("daiquiri", 20, q) == {"strength": "vigorous", "pattern": ("circular",)}
    assert (
        asked("daiquiri", 19, q)["pattern"] == FRONT and asked("gimlet", 20, q)["pattern"] == FRONT
    )
    unknown = p.model_copy(update={"shake_styles": (ShakeStyle(from_level=9, takes=("yak",)),)})
    found = problems(dataclasses.replace(catalogue, progression=unknown))
    assert found == ["shake style from level 9: unknown ingredient 'yak'"]
    with pytest.raises(ValidationError, match="past the last level"):
        Progression.model_validate(p.model_dump() | {"shake_styles": [{"from_level": 21}]})


def shook(catalogue, rid, pattern, levels=0, intensity=0.5):
    """`rid` made by the book (its 6 s shake has no metrics) and shaken 5 s more, as said."""
    m = ShakeMetrics(
        active_ms=5_000,
        strokes_up_down=20,
        strokes_front_back=20,
        reach_up_down=60.0,
        reach_front_back=60.0,
        circularity=0.0,
        levels=levels,
        pattern=pattern,
    )
    shake = dict(action=Technique.SHAKE, end_ms=5_000, intensity=intensity, shake=m)
    return made(catalogue, rid, extra=[shake])


def test_each_part_of_the_shake_style_missed_costs_the_bands_points(catalogue):
    def lost(drink, level, c=catalogue, rid="daiquiri"):
        found = evaluate(c, c.recipes[rid], drink, named(rid), level).findings
        return [(f.kind, f.points) for f in found if f.kind.startswith("shake_")]

    lazy = shook(catalogue, "daiquiri", "up_down", intensity=0.2)  # gentle, straight up-down
    assert lost(lazy, None) == lost(lazy, 7) == []  # beginner levels ask nothing
    assert lost(lazy, 8) == [("shake_strength", 3)]
    assert lost(lazy, 12) == [("shake_strength", 3), ("shake_pattern", 3)]
    assert lost(lazy, 17) == [("shake_strength", 5), ("shake_pattern", 5)]  # advanced: dearer
    assert lost(shook(catalogue, "daiquiri", "diagonal", intensity=0.8), 17) == []
    two = shook(catalogue, "pisco_sour", "front_back", levels=2, intensity=0.9)
    assert lost(two, 14, rid="pisco_sour") == []
    assert lost(two, 18, rid="pisco_sour") == [("shake_levels", 5)]  # three asked
    p = catalogue.progression
    dear = dataclasses.replace(
        catalogue,
        progression=p.model_copy(
            update={"shake_cost": p.shake_cost.model_copy(update={"advanced": 7})}
        ),
    )
    lazy = shook(dear, "pisco_sour", "up_down", intensity=0.2)
    assert lost(lazy, 18, dear, "pisco_sour") == [  # 15 at most a drink
        ("shake_strength", 7),
        ("shake_pattern", 7),
        ("shake_levels", 1),
    ]


def test_the_visit_judges_the_shake_at_the_players_level(catalogue):
    """test_visit's shake: up-down at a standard strength."""
    u = Unlocks(catalogue)

    def made_at(level):
        script = script_for_shift(catalogue, 1)
        v = glass_on(Visit(catalogue, script, 1, "en", progress=Progress(u, level)))
        make(v, "daiquiri")
        return [f.kind for f in v.evaluation.findings if f.kind.startswith("shake_")]

    assert made_at(11) == [] and made_at(12) == ["shake_pattern"]


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_card_shows_the_style_asked_and_the_finding_names_it(new_app, lang):
    app = new_app
    bar = level_one_bar(app, lang)
    bar.visit.choose_recipe("daiquiri")
    app.cheat_level = 12
    asked = {
        "en": "Shake: Standard or harder · Front–back / Diagonal",
        "ko": "셰이크: 보통 이상 · 앞뒤 / 대각선",
    }[lang]
    assert recipe_lines(app, bar.visit)[-1][2] == asked
    app.cheat_level = 7
    assert all(text != asked for *_, text, _ in recipe_lines(app, bar.visit))
    strength = Finding("craft", "shake_strength", 3, {"shaken": "gentle", "style": "standard"})
    pattern = Finding("craft", "shake_pattern", 3, {"shaken": "up_down", "style": FRONT})
    levels = Finding("craft", "shake_levels", 5, {"n": 2, "need": 3})
    assert [finding_text(app, f) for f in (strength, pattern, levels)] == {
        "en": [
            "Shake: Gentle (asked: Standard or harder)",
            "Shake: Up–down (asked: Front–back / Diagonal)",
            "Shake: 2-level (asked: 3-level)",
        ],
        "ko": [
            "셰이크: 약하게 (필요: 보통 이상)",
            "셰이크: 위아래 (필요: 앞뒤 / 대각선)",
            "셰이크: 2단 (필요: 3단)",
        ],
    }[lang]


def test_the_stirring_guides_follow_the_band(new_app):
    """B017, D052: the ring, the dead middle and the turn's arc at beginner levels; the ring
    and the dead middle at intermediate; none at advanced."""
    app = new_app
    bar = level_one_bar(app)
    stir = SimpleNamespace(lap=lambda: (0.5, True), centre=(200, 200), origin_angle=0.0)
    stir.direction = 1

    def drawn(level):
        app.cheat_level = level
        screen = pygame.Surface((400, 400))
        bar._draw_stir_ring(screen, stir)
        return 400 * 400 - pygame.mask.from_threshold(screen, (0, 0, 0), (1, 1, 1, 255)).count()

    beginner, intermediate, advanced = drawn(7), drawn(8), drawn(15)
    assert beginner > intermediate > advanced == 0


def branded(catalogue, rid, iid, bottle):
    """The catalogue with `rid`'s line of `iid` naming `bottle` (D052)."""
    r = catalogue.recipes[rid]
    lines = tuple(
        i.model_copy(update={"bottle_id": bottle}) if i.ingredient_id == iid else i
        for i in r.ingredients
    )
    recipes = catalogue.recipes | {rid: r.model_copy(update={"ingredients": lines})}
    return dataclasses.replace(catalogue, recipes=recipes)


def test_a_line_that_names_a_bottle_is_made_only_from_it(catalogue):
    c = branded(catalogue, "gimlet", "gin", "hendricks_gin")
    u, hendricks = Unlocks(c), Unlocks(c).items["hendricks_gin"]
    assert u.ready(c.recipes["gimlet"]) == hendricks == 16  # opens with that bottle
    assert ("item", "hendricks_gin", 16) in u.waiting("gimlet", 1)
    assert f"level 1: recipe 'gimlet' needs hendricks_gin (level {hendricks})" in problems(c)
    stock = economy.packs_of(c, c.items)
    assert not economy.short(c, c.recipes["gimlet"], stock.get)
    assert economy.short(c, c.recipes["gimlet"], (stock | {"hendricks_gin": 0}).get) == ["gin"]
    assert economy.price(c, "gimlet") > economy.price(catalogue, "gimlet")  # at its price

    def brand(item):  # 1 ml more of gin, poured from `item`
        pour = dict(action=Technique.MEASURE, ingredient_id="gin", amount_ul=1_000)
        drink = made(c, "gimlet", extra=[pour | dict(vessel_id="shaker", item_id=item)])
        found = evaluate(c, c.recipes["gimlet"], drink, named("gimlet")).findings
        return [(f.kind, f.points, f.values) for f in found]

    assert brand("hendricks_gin") == []
    assert brand("gordons") == [("wrong_brand", 5, {"bottle": "hendricks_gin"})]


def test_a_brand_must_be_a_bottle_of_its_line():
    files = {k: v for k, v in content_files(ROOT).items() if k.startswith("content/catalog/")}
    data = json.loads(files["content/catalog/recipes.json"])
    knees = next(r for r in data["recipes"] if r["recipe_id"] == "bees_knees")
    gin = next(i for i in knees["ingredients"] if i["ingredient_id"] == "gin")
    for bottle, why in (
        ("campari", "bottle 'campari' pours 'campari', not 'gin'"),
        ("yak_gin", "unknown bottle 'yak_gin'"),
    ):
        gin["bottle_id"] = bottle
        files["content/catalog/recipes.json"] = json.dumps(data).encode()
        with pytest.raises(ContentError) as error:
            build_catalogue(files)
        assert any(why in problem for problem in error.value.problems)


def test_the_card_takes_and_names_the_bottle_a_line_names(new_app):
    app = new_app
    app.catalogue = branded(app.catalogue, "gimlet", "gin", "hendricks_gin")
    app.unlocks = Unlocks(app.catalogue)
    app.new_game("en")
    app.go(Bar(app))
    app.frame([], 0)
    bar = app.scene
    bar.visit.choose_recipe("gimlet")
    assert bar._bottle_for("gin") == "hendricks_gin"
    rows = [text for *_, text, iid in recipe_lines(app, bar.visit) if iid == "gin"]
    assert rows == ["□ 60 ml Hendrick's Gin"]


# --- round 4: return visits by relationship stage (D052) ---
def met(*visits) -> list[VisitRecord]:
    """Visit records: (shift, guest, outcome), each guest's drink as they order it."""
    drinks = {"margot_hale": "bees_knees", "theo_park": "daiquiri"}
    return [VisitRecord(f"shift{n}-{g}", n, g, drinks[g], o) for n, g, o in visits]


def test_a_story_return_needs_acquaintance_and_a_casual_one_plays_until_then(catalogue):
    def script(shift, visits, bands=None):  # the visits' guest's (T033: script_for)
        return script_for(catalogue, visits[0].character_id, shift, visits, bands).visit_id

    let_down = met((1, "margot_hale", Outcome.POOR_FIT))  # 0 + a neutral talk 1: Stranger
    assert script(4, let_down) == "margot_hale_casual"
    assert script(4, let_down, {"shift1-margot_hale": "high"}) == "margot_hale_return"  # 0 + 2
    pleased = met((1, "margot_hale", Outcome.PLEASED))  # 1 + 1: Acquaintance
    assert script(4, pleased) == "margot_hale_return"
    assert script(4, pleased, {"shift1-margot_hale": "low"}) == "margot_hale_casual"  # 1 + 0
    again = met((1, "margot_hale", Outcome.POOR_FIT), (4, "margot_hale", Outcome.PLEASED))
    assert script(4, again) == "margot_hale_casual"  # this shift's own visit does not count
    assert script(7, again) == "margot_hale_return"  # 1 + 2 since
    theo = met((2, "theo_park", Outcome.UNFINISHED))  # -1 + 1
    assert script(5, theo) == "theo_park_casual" and script(2, theo) == "theo_park_first_visit"
    visit = Visit(catalogue, catalogue.visits["theo_park_casual"], 5, "en", earlier=theo)
    assert visit.lines[0].text == catalogue.visits["theo_park_casual"].greeting.otherwise.en
    assert (visit.order.kind, visit.order.recipe_id) == ("named", "daiquiri")
    status, body = mock_backend(catalogue)(
        build_request(visit, 0, "a" * 32).model_dump_json().encode()
    )
    said = json.loads(body)["reply"]["utterance"]
    assert status == 200 and said == catalogue.visits["theo_park_casual"].before_serving[0].en


def test_a_returns_stage_is_checked_at_startup(catalogue):
    story, casual = catalogue.visits["margot_hale_return"], "margot_hale_casual"

    def with_visits(visits):
        return problems(dataclasses.replace(catalogue, visits=visits))

    unknown = {**catalogue.visits, story.visit_id: story.model_copy(update={"stage": "pal"})}
    assert with_visits(unknown) == ["visit 'margot_hale_return': unknown stage 'pal'"]
    alone = {k: v for k, v in catalogue.visits.items() if k not in (casual, f"{casual}_2")}
    assert with_visits(alone) == [
        f"visit 'margot_hale_{v}': needs {s!r}, but no return needs no stage"
        for v, s in (
            ("return", "acquaintance"),
            ("regular", "regular"),
            ("confidant", "confidant"),
            ("everyday", "confidant"),  # (T033C)
            ("everyday_2", "confidant"),
        )
    ]
    first = catalogue.visits["margot_hale_first_visit"].model_dump() | {"stage": "acquaintance"}
    with pytest.raises(ValidationError, match="a first visit needs no stage"):
        type(story).model_validate(first)


def test_the_bond_picks_the_return_after_a_reload_and_the_journal_shows_it(new_app):
    app = new_app
    app.cheat_level = None
    app.new_game("en")
    app.finish_visit(*met((1, "margot_hale", Outcome.POOR_FIT)))  # offline: neutral, final
    stage_, points, then = app.stage("margot_hale")
    assert (stage_.stage_id, points, then) == ("stranger", 1, 2)
    t = app.t
    assert t("journal.stage", stage="Stranger", bond=1, next=2) == "Relationship: Stranger (1 / 2)"
    app.save_game(Session("en", shift=4))
    assert app.continue_game() is None
    app.go(Bar(app))
    assert app.scene.visit.script.visit_id == "margot_hale_casual"
    app.finish_visit(*met((4, "margot_hale", Outcome.PLEASED)))
    assert app.stage("margot_hale")[:2] == (catalogue_stage(app, "acquaintance"), 3)
    app.save_game(Session("en", shift=7))
    assert app.continue_game() is None
    app.go(Bar(app))
    assert app.scene.visit.script.visit_id == "margot_hale_return"


def catalogue_stage(app, stage_id):
    return next(s for s in app.catalogue.progression.stages if s.stage_id == stage_id)


def test_the_level_rises_only_between_shifts_never_at_the_bar(new_app):
    """The user's request 2026-12-06: a guest leaving with enough XP for a level, or a
    judgement coming back, changes nothing at the bar until the next shift."""
    app = new_app
    bar = level_one_bar(app)
    app.xp = 50  # 10 short of level 2
    app.finish_visit(visit(1, "offline"), DRINK)  # as when the guest leaves: +50
    app.frame([], 0)
    assert app.xp == 100 and app.level == 1 and not bar.has_tool("vessel:mixing_glass")
    assert bar.visit.progress.level == 1 and "spoon" not in bar.tool_rects()
    shift = PreShift(app)  # the shift is over
    assert app.level == 2 and shift.level_up is not None
    assert app.progress.tool("mixing_glass")
    assert set(app.catalogue.progression.levels[1].items) <= set(app.stock)  # its packs


# --- after round 4: the stage in live dialogue, deeper secrets at higher stages ---
def test_the_stage_goes_to_the_model_with_how_to_talk_at_it(catalogue):
    """The user's decision 2026-12-06: the guest's stage, and the manner it gives, are in the
    model's context (prompt v3); an older game sends none; a wrong stage is refused."""
    earlier = met((1, "margot_hale", Outcome.PLEASED), (3, "margot_hale", Outcome.PLEASED))
    script = catalogue.visits["margot_hale_regular"]
    visit = Visit(catalogue, script, 5, "en", earlier=earlier, stage="regular")
    request = build_request(visit, 0, "a" * 32)
    assert (request.stage, request.visit_number) == ("regular", 3)
    context = assemble(request, catalogue)
    regular = next(s for s in catalogue.progression.stages if s.stage_id == "regular")
    assert (context.relationship.stage, context.relationship.manner) == ("regular", regular.manner)
    instructions, data = render(context)
    assert "`relationship`" in instructions and regular.manner in data
    assert "visit_id" not in json.loads(data)  # the script stays the game's
    assert assemble(request.model_copy(update={"stage": None}), catalogue).relationship is None
    with pytest.raises(AIError, match="unknown stage 'pal'"):
        assemble(request.model_copy(update={"stage": "pal"}), catalogue)
    with pytest.raises(AIError, match="needs more than stage 'acquaintance'"):
        assemble(request.model_copy(update={"stage": "acquaintance"}), catalogue)


def test_deeper_secrets_wait_for_regular_and_confidant(catalogue):
    def script(shift, visits, band="high"):
        bands = {v.encounter_id: band for v in visits}
        return script_for(catalogue, "margot_hale", shift, visits, bands).visit_id

    good = [(n, "margot_hale", Outcome.PLEASED) for n in (1, 4, 7)]  # +3 a visit
    assert script(4, met(*good[:1])) == "margot_hale_return"  # 3: Acquaintance
    assert script(7, met(*good[:2])) == "margot_hale_regular"  # 6: Regular
    assert script(10, met(*good)) == "margot_hale_confidant"  # 9: Confidant
    assert script(10, met(*good), "neutral") == "margot_hale_regular"  # 6
    assert script(7, met(*good[:2]), "neutral") == "margot_hale_return"  # 4

    def secrets(vid, served=True):
        cid = catalogue.visits[vid].character_id
        return {f.fact_id for f in eligible_facts(catalogue, cid, served, (), vid)}

    deeper = {"margot_mother", "margot_letter", "theo_grandmother", "theo_invite"}
    for vid in ("casual", "return"):
        assert not deeper & (secrets(f"margot_hale_{vid}") | secrets(f"theo_park_{vid}"))
    assert secrets("margot_hale_regular") & deeper == {"margot_mother"}
    assert secrets("theo_park_regular") & deeper == {"theo_grandmother"}
    assert {"margot_letter", "margot_mother", "margot_deposit"} <= secrets("margot_hale_confidant")
    assert "theo_invite" in secrets("theo_park_confidant", served=False)  # before serving


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_offline_the_regulars_return_tells_its_secret_in_its_turn(catalogue, lang):
    earlier = met((2, "theo_park", Outcome.PLEASED), (5, "theo_park", Outcome.PLEASED))
    script = catalogue.visits["theo_park_regular"]
    visit = Visit(catalogue, script, 8, lang, earlier=earlier, stage="regular")
    assert visit.lines[0].text == getattr(script.greeting.pleased, lang)
    assert talk(visit) == getattr(script.before_serving[0], lang) and visit.facts == []
    assert talk(visit, 10 * 10**9) == getattr(script.before_serving[1], lang)
    assert visit.facts == ["theo_grandmother"]


def test_the_bar_tells_the_visit_its_guests_stage(new_app):
    app = new_app
    app.cheat_level = None
    app.new_game("en")
    app.finish_visit(*met((1, "margot_hale", Outcome.PLEASED)))  # 1 + 1: Acquaintance
    app.save_game(Session("en", shift=4))
    assert app.continue_game() is None
    app.go(Bar(app))
    assert (app.scene.visit.script.visit_id, app.scene.visit.stage) == (
        "margot_hale_return",
        "acquaintance",
    )
