"""T039: the recipe importer takes good rows, says why it turns others down, and writes only
reviewed rows that fit the game's content."""

import importlib.util
import json
import shutil

import pytest

from bar_cadenza.app.main import load_catalogue
from bar_cadenza.app.paths import resource_root

ROOT = resource_root()
spec = importlib.util.spec_from_file_location("importer", ROOT / "tools/import_catalogue.py")
importer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(importer)

GOOD = {
    "name_en": "Test Collins",
    "name_ko": "테스트 콜린스",
    "ingredients": "gin 1½ oz; 2 cl lemon juice; 심플 시럽 15ml",
    "top": "탄산수 60 ml",
    "method": "shake",
    "glass_id": "Collins glass",
    "ice": "cubes",
    "garnish_id": "lemon twist",
    "flavor_tags": "sour; citrus",
    "source": "Test fixture.",
    "reviewed": "yes",
}


@pytest.fixture
def load(tmp_path):
    """Run the importer on rows (each GOOD with changes) over a copy of the content."""
    shutil.copytree(ROOT / "content", tmp_path / "content")
    imported = json.loads((tmp_path / importer.TARGET).read_text(encoding="utf-8"))["recipes"]
    (tmp_path / importer.TARGET).unlink(missing_ok=True)  # the fixture's names stay free
    gone = {r["recipe_id"] for r in imported}  # nor do the levels list them (T032)
    levels = tmp_path / "content/catalog/progression.json"
    data = json.loads(levels.read_text(encoding="utf-8"))
    for level in data["progression"]["levels"]:
        level["recipes"] = [r for r in level["recipes"] if r not in gone]
    for rule in data["progression"]["shake_styles"]:  # nor the shake styles name them
        if rule.get("recipes"):
            rule["recipes"] = [r for r in rule["recipes"] if r not in gone]
    levels.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    left = []  # nor a guest who orders one (Finn's Moscow Mule, D053)
    for guest in (tmp_path / "content/characters").glob("*.json"):
        visits = json.loads(guest.read_text(encoding="utf-8")).get("visits", ())
        if any(v.get("recipe_id") in gone for v in visits):
            guest.unlink()
        else:
            left += [v["character_id"] for v in visits]
    balance = tmp_path / "content/catalog/balance.json"
    data = json.loads(balance.read_text(encoding="utf-8"))
    data["balance"]["guest_order"] = [g for g in data["balance"]["guest_order"] if g in left]
    balance.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def load(*changes, write=False, encoding="utf-8-sig"):
        path = tmp_path / "recipes.csv"
        rows = [GOOD | change for change in changes]
        with path.open("w", encoding=encoding, newline="") as f:
            out = importer.csv.DictWriter(f, importer.COLUMNS)
            out.writeheader()
            out.writerows(rows)
        report = importer.run(path, tmp_path, write)
        assert (tmp_path / "report.md").read_text(encoding="utf-8") == report
        return report

    load.root = tmp_path
    return load


def test_a_good_row_is_normalized_and_loads_in_the_game(load):
    assert "Wrote 1 recipes" in load({}, write=True)
    recipe = load_catalogue(load.root).recipes["test_collins"]
    pours = {i.ingredient_id: (i.volume_ul, i.top) for i in recipe.ingredients}
    assert pours == {
        "gin": (45_000, False),
        "lemon_juice": (20_000, False),
        "simple_syrup": (15_000, False),
        "soda_water": (60_000, True),
    }
    assert recipe.glass_id == "collins" and recipe.provenance == "Test fixture."
    assert recipe.steps == (
        *("measure", "add_ice", "shake", "add_ice", "strain", "top", "garnish", "serve"),
    )


def test_a_brand_names_the_bottle_that_alone_makes_its_line(load):
    """D052: the brands column, by product name or ID."""
    load({"brands": "hendrick's gin"}, write=True)
    assert load_catalogue(load.root).recipes["test_collins"].brands() == {"gin": "hendricks_gin"}


@pytest.mark.parametrize(
    "change, kind, why",
    [
        ({"method": "layer"}, "Unavailable", "the game has no 'layer'"),
        ({"method": "shake + flame"}, "Unavailable", "the game has no 'flame'"),
        ({"name_ko": "네그 로니"}, "Duplicate", "'네그 로니' is already 'negroni'"),
        ({"recipe_id": "negroni"}, "Duplicate", "recipe_id 'negroni' is taken"),
        ({"ingredients": "unicorn milk 10 ml"}, "Rejected", "unknown ingredient 'unicorn milk'"),
        ({"ingredients": "gin 2 cups"}, "Rejected", "no amount with a known unit"),
        ({"ingredients": "gin; lemon juice 20 ml"}, "Rejected", "no amount with a known unit"),
        ({"ingredients": "gin 60 ml; gin 10 ml"}, "Rejected", "lists an ingredient twice"),
        ({"ingredients": "gin 900 ml"}, "Rejected", "does not fit glass 'collins'"),
        ({"glass_id": "bucket"}, "Rejected", "unknown glass 'bucket'"),
        ({"garnish_id": "lemon twist; olive"}, "Rejected", "one garnish"),
        ({"garnish_id": "gin"}, "Rejected", "'gin' is a spirit, not a garnish"),
        ({"flavor_tags": "yummy"}, "Rejected", "flavor_tags"),
        ({"ice": "none"}, "Rejected", "made with ice"),
        ({"ice": "frozen"}, "Rejected", "ice: Input should be"),
        ({"source": ""}, "Rejected", "empty: source"),
        ({"variant_of": "nothing"}, "Rejected", "unknown recipe 'nothing'"),
        ({"brands": "Campari"}, "Rejected", "pours campari, which the recipe does not take"),
        ({"brands": "Old Tom"}, "Rejected", "unknown bottle 'Old Tom'"),
    ],
)
def test_other_rows_say_why_and_are_not_written(load, change, kind, why):
    report = load({}, {"name_en": "Other", "name_ko": "다른 것"} | change, write=True)
    section = report.split(f"## {kind}\n")[1].split("## ")[0]
    assert "Row 3" in section and why in section
    data = json.loads((load.root / importer.TARGET).read_text(encoding="utf-8"))
    assert [r["recipe_id"] for r in data["recipes"]] == ["test_collins"]


def test_variants_and_lookalikes_are_deliberate(load):
    twin = {"name_en": "Twin", "name_ko": "쌍둥이"}
    variant = {"recipe_id": "dry_collins", "variant_of": "Test Collins", "method": "stir"}
    report = load(variant, {}, twin)  # a variant may come before its house recipe
    assert "3 accepted" in report and "same ingredients and method as 'test_collins'" in report
    assert "- dry_collins, a variant of test_collins: Test fixture." in report
    report = load(variant, {"reviewed": ""}, twin, write=True)
    assert "its house recipe 'test_collins' is not reviewed" in report
    assert set(load_catalogue(load.root).recipes) >= {"twin"}
    assert "1 duplicate" in load({}, {}, write=True)  # what was imported before is not one
    assert "twin" not in load_catalogue(load.root).recipes  # the CSV is the source


def test_nothing_is_written_without_write_or_reviewed_rows(load):
    load({}, encoding="cp949")  # as Excel saves it on Korean Windows
    with pytest.raises(ValueError, match="no row is both"):
        load({"reviewed": "no"}, write=True)
    assert not (load.root / importer.TARGET).exists()


def test_a_csv_with_wrong_columns_is_refused(tmp_path):
    path = tmp_path / "recipes.csv"
    path.write_text("name_en,colour\nX,red\n", encoding="utf-8")
    with pytest.raises(ValueError, match="unknown column 'colour'; no column 'name_ko'"):
        importer.read(path)
