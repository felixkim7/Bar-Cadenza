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

import pytest
from pydantic import ValidationError
from test_results import DRINK, EID, visit

from bar_cadenza.app.main import StartupError, load_catalogue
from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.catalogue import Progression
from bar_cadenza.domain.encounter import Line, Outcome, VisitRecord
from bar_cadenza.domain.session import Session
from bar_cadenza.persistence import saves
from bar_cadenza.persistence.saves import create_save, load_results, open_books, record_visit
from bar_cadenza.systems import economy
from bar_cadenza.systems.progression import (
    Progress,
    Unlocks,
    band,
    bond,
    level_for,
    problems,
    stage,
    visit_xp,
)
from bar_cadenza.systems.recipe_book import RecipeBook
from bar_cadenza.systems.visit import Locked, Visit, script_for_shift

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
        *("daiquiri", "gimlet", "gin_fizz", "gin_rickey", "screwdriver", "vodka_soda")
    }
    assert set(first.items) == {
        *("gordons", "bacardi_carta_blanca", "smirnoff", "simply_orange", "singha_soda"),
        *("house_lime_juice", "house_lemon_juice", "house_simple_syrup", "lime_wedge"),
    }
    assert first.tools == ("shaker",)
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
    theo = script_for_shift(catalogue, 2).model_copy(update={"recipe_id": "negroni"})
    early = Visit(catalogue, theo, 2, "en", progress=Progress(u, 1))
    assert early.order.kind == "recommendation" and early.order.recipe_id is None
    assert early.recipe_id in early.available
    later = Visit(catalogue, theo, 2, "en", progress=Progress(u, u.recipes["negroni"]))
    assert later.order.kind == "named" and later.order.recipe_id == "negroni"


def test_xp_is_earned_once_and_saved_and_a_new_level_brings_its_packs(new_app):
    app = new_app
    app.min_level = 1
    app.new_game("en")
    first = economy.packs_of(app.catalogue, Progress(app.unlocks, 1).items_open())
    assert app.level == 1 and app.stock == first and len(first) == 9
    app.finish_visit(visit(1, "offline"), DRINK)  # pleased, not judged: 40 + 10
    app.finish_visit(visit(1, "offline"), DRINK)  # the same visit again: nothing
    assert (app.xp, app.level) == (50, 1)
    app.finish_visit(visit(2, "offline"), DRINK)
    assert (app.xp, app.level) == (100, 2)
    second = economy.packs_of(app.catalogue, Progress(app.unlocks, 2).items_open())
    assert app.stock == second  # a pack of each item level 2 opens, the rest untouched
    assert [r.xp for r in load_results(app.save_path)] == [50, 50]
    app.xp, app.stock = 0, {}
    assert app.continue_game() is None
    assert (app.xp, app.level) == (100, 2) and app.stock == second  # no pack twice
    app.min_level = 5  # BAR_CADENZA_LEVEL, the developer's checks
    assert app.level == 5 and app.progress.recipe("mojito") == (app.unlocks.recipes["mojito"] <= 5)


def test_a_save_from_before_t032_starts_at_level_1(new_app, monkeypatch):
    """D043: like a new game, keeping its guests, memories and stock rows."""
    app = new_app
    app.min_level = 1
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
