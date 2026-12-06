"""T012: the representative catalogue and offline guest load and resolve; new data files need
no code or screen changes. Counts here are fixtures, not final limits (D014, D015)."""

import csv
import json
import re
import shutil

import pygame
import pytest

from bar_cadenza.app import main as app_main
from bar_cadenza.app.assets import Manifest, load_manifest
from bar_cadenza.app.main import MANIFEST, StartupError, check_art, load_catalogue
from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.catalogue import Method
from bar_cadenza.domain.encounter import InvalidOrder, Order
from bar_cadenza.systems.progression import Unlocks
from bar_cadenza.systems.recipe_book import RecipeBook

ROOT = resource_root()
GUEST = "margot_hale"


@pytest.fixture(scope="module")
def catalogue():
    return load_catalogue(ROOT)


def available(catalogue, level: int) -> set[str]:
    """Recipes open at `level` (T032; provisional levels, O009)."""
    return {rid for rid, lv in Unlocks(catalogue).recipes.items() if lv <= level}


def order(**fields) -> Order:
    return Order(order_id="o1", encounter_id=f"shift1-{GUEST}", **fields)


def test_the_fixture_set_covers_every_method_its_glasses_and_a_house_variant(catalogue):
    recipes = catalogue.recipes.values()
    assert {r.method for r in recipes} == set(Method)
    # the fixtures' three (T012); the user's later glasses (T017B round 7) await recipes
    assert {r.glass_id for r in recipes} >= {"coupe", "rocks", "highball"}
    assert {r.ice for r in recipes} >= {"mixing_only", "cubes"}
    variants = [r for r in recipes if r.variant_of]
    assert variants and all(catalogue.recipes[v.variant_of].variant_of is None for v in variants)


def test_every_recipe_can_be_made_at_the_bar(catalogue):
    """T040: the user's whole list is in, and each recipe has its ingredients' bottles (or
    tray), its glass, and steps the game has (build_catalogue turns down any other)."""
    with (ROOT / "tools/import/recipes.csv").open(encoding="utf-8-sig", newline="") as f:
        listed = {row["recipe_id"] for row in csv.DictReader(f)}
    assert listed <= catalogue.recipes.keys()
    book = RecipeBook(catalogue, "en")  # every level open
    assert [r for r in catalogue.recipes if not book.makeable(r)] == []
    assert (
        len(catalogue.recipes) == 255 and len(catalogue.characters) == 3
    )  # agreed (D042, D051, D053)


def test_the_guests_come_in_the_balances_order_and_an_unknown_one_is_refused(tmp_path):
    """T033: guest_order names the written guests' order of arrival; a guest it does not
    know stops startup."""
    shutil.copytree(ROOT / "content", tmp_path / "content")
    path = tmp_path / "content/catalog/balance.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["balance"]["guest_order"] == ["margot_hale", "theo_park", "finn_dune"]
    data["balance"]["guest_order"].append("nobody")
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(StartupError, match=r"guest_order names unknown guests \['nobody'\]"):
        load_catalogue(tmp_path)


def test_the_offline_guest_uses_existing_art_and_states_her_tastes(catalogue):
    guest = catalogue.characters[GUEST]
    check_art(catalogue, load_manifest(ROOT / MANIFEST))  # portraits, glasses, bottles
    assert set(guest.expressions) == {
        "pleased",
        "disappointed",
        "concerned",
        "thoughtful",
        "speaking",
    }
    assert guest.preferences.dislikes and guest.opening.ko and guest.opening.en


def test_content_naming_art_the_manifest_lacks_stops_startup(catalogue):
    data = json.loads((ROOT / MANIFEST).read_bytes())
    data["assets"] = [a for a in data["assets"] if a["asset_id"] != "character_margot_pleased"]
    with pytest.raises(StartupError, match=f"character {GUEST}: character_margot_pleased"):
        check_art(catalogue, Manifest.model_validate(data))


def test_a_named_order_resolves_and_respects_what_is_unlocked(catalogue):
    less_sweet = [{"ingredient_id": "honey_syrup", "volume_ul": 15_000}]
    opens = Unlocks(catalogue).recipes
    order(kind="named", recipe_id="bees_knees", adjustments=less_sweet).check(
        catalogue, available(catalogue, opens["bees_knees"])
    )
    negroni = order(kind="named", recipe_id="negroni")
    with pytest.raises(InvalidOrder, match="'negroni' is not available"):
        negroni.check(catalogue, available(catalogue, opens["negroni"] - 1))
    negroni.check(catalogue, available(catalogue, opens["negroni"]))


def test_a_recommendation_for_the_guest_has_more_than_one_fitting_answer(catalogue):
    """Her opening line reveals her tastes; several unlocked drinks avoid what she dislikes."""
    wish = order(kind="recommendation", revealed=catalogue.characters[GUEST].preferences)
    wish.check(catalogue, available(catalogue, 1))
    dislikes, avoid = set(wish.revealed.dislikes), set(wish.revealed.avoid)
    fitting = {
        rid
        for rid, r in catalogue.recipes.items()
        if not dislikes & set(r.flavor_tags)
        and not avoid & {i.ingredient_id for i in r.ingredients}
    }
    assert len(fitting & available(catalogue, 1)) >= 2
    assert "negroni" not in fitting  # the bitter one


def copy_content(tmp_path):
    shutil.copytree(ROOT / "content", tmp_path / "content")


def test_a_new_content_file_is_picked_up_without_code_changes(tmp_path):
    copy_content(tmp_path)
    gimlet = {
        "recipe_id": "test_gimlet",
        "name": {"en": "Test Gimlet", "ko": "테스트 김렛"},
        "ingredients": [
            {"ingredient_id": "gin", "volume_ul": 60000},
            {"ingredient_id": "lime_juice", "volume_ul": 22500},
            {"ingredient_id": "simple_syrup", "volume_ul": 15000},
        ],
        "method": "shake",
        "steps": ["measure", "add_ice", "shake", "strain", "serve"],
        "glass_id": "coupe",
        "ice": "mixing_only",
        "provenance": "Test fixture.",
    }
    extra = tmp_path / "content/catalog/more_recipes.json"
    extra.write_text(json.dumps({"schema_version": 1, "recipes": [gimlet]}), encoding="utf-8")
    assert "test_gimlet" in load_catalogue(tmp_path).recipes


def test_bad_content_stops_startup_with_a_dialog_naming_the_file(tmp_path, monkeypatch):
    copy_content(tmp_path)  # includes the locales run() needs
    shutil.copytree(ROOT / "assets/fonts", tmp_path / "assets/fonts")
    shutil.copy(ROOT / MANIFEST, tmp_path / MANIFEST)
    broken = tmp_path / "content/catalog/broken.json"
    broken.write_text('{"schema_version": 1, "recipes": [{"recipe_id": "x"}]}', encoding="utf-8")
    with pytest.raises(StartupError, match=r"broken\.json: recipes\[0\] \(x\)\.name: Field"):
        load_catalogue(tmp_path)
    shown = []
    monkeypatch.setattr(app_main, "resource_root", lambda: tmp_path)
    monkeypatch.setattr(pygame.display, "message_box", lambda *a, **k: shown.append(a))
    assert app_main.run(max_seconds=0.1) == 1
    assert "content/catalog/broken.json" in shown[0][1]


def test_missing_content_stops_startup(tmp_path):
    with pytest.raises(StartupError, match="No recipes or guests"):
        load_catalogue(tmp_path)


VISIT_ID = "margot_hale_first_visit"


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (
            lambda v: v.update(character_id="nobody"),
            f"visit '{VISIT_ID}': unknown character 'nobody'",
        ),
        (lambda v: v.update(recipe_id="zombie"), f"visit '{VISIT_ID}': unknown recipe 'zombie'"),
        (
            lambda v: v["revealed"].update(favorite_spirits=["lime_juice"]),
            "revealed.favorite_spirits: 'lime_juice' is a juice, not a spirit",
        ),
        (
            lambda v: v["reactions"].pop("poor_fit"),
            f"visits[0] ({VISIT_ID}).reactions.poor_fit: Field required",
        ),
        (
            lambda v: v["before_serving"][0].pop("ko"),
            f"visits[0] ({VISIT_ID}).before_serving[0].ko: Field required",
        ),
    ],
)
def test_a_bad_visit_script_stops_startup_naming_it(tmp_path, change, expected):
    copy_content(tmp_path)
    path = tmp_path / "content/characters/margot_hale.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    change(data["visits"][0])
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(StartupError, match=re.escape(expected)):
        load_catalogue(tmp_path)
