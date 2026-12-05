"""Import recipes from a CSV into the game's catalogue (T039).

    uv run python tools/import_catalogue.py            checks the rows, writes only report.md
    uv run python tools/import_catalogue.py --write    also writes the reviewed, accepted rows

Reads tools/import/recipes.csv (one recipe a row; UTF-8, or Excel's Korean encoding), which is
outside the game's content, and writes tools/import/report.md beside it. --write replaces
content/catalog/recipes_imported.json, which the game loads like any other content file; the
CSV stays the source of it. Changing the catalogue makes the AI index stale: rebuild it
(docs/RENDER_SETUP.md section 2) and redeploy the backend.

Columns (* required). Lists are separated by semicolons; names may be IDs, English or Korean.
  recipe_id      blank: made from the English name
  name_en*       name_ko*
  ingredients*   "gin 60 ml; lemon juice 22.5 ml". Units: ml, cl, oz (30 ml), dash (1 ml),
                 barspoon or tsp (5 ml); fractions as 1/2 or ½. A bottle's ID (bottles.json)
                 stands for what it pours
  top            written the same: poured last, into the glass
  brands         "Hendrick's; Campari": each a bottle (ID or product name) that alone makes
                 the line pouring its ingredient (D052); another bottle of it costs points
  method*        shake, stir, build, build + stir, blend
  glass_id*
  ice*           none, mixing_only, cubes, crushed, blended
  garnish_id     one
  muddled        "mint_sprig 1; lime_wedge 4"
  flavor_tags    sweet; citrus; ...
  unlock_level   blank: 1
  variant_of     the house recipe this varies
  source*        where the spec comes from, as it is to be recorded
  reviewed       yes: --write may take it

Each row is accepted, or turned down as a duplicate, unavailable (a technique the game does
not have: never converted to another), or rejected (anything else wrong). The game's own
rules are checked by domain.catalogue.build_catalogue."""

import argparse
import csv
import io
import json
import re
import sys
import unicodedata
from collections import Counter
from fractions import Fraction
from pathlib import Path

from bar_cadenza.app.paths import content_files
from bar_cadenza.domain.catalogue import ContentError, build_catalogue
from bar_cadenza.systems.recipe_book import fold

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "tools/import/recipes.csv"
TARGET = "content/catalog/recipes_imported.json"
REQUIRED = ("name_en", "name_ko", "ingredients", "method", "glass_id", "ice", "source")
COLUMNS = ("recipe_id", *REQUIRED, "top", "brands", "garnish_id", "muddled", "flavor_tags")
COLUMNS += ("unlock_level", "variant_of", "reviewed")
UNITS = {"ml": 1, "cl": 10, "oz": 30, "dash": 1, "dashes": 1}  # ml each, as in the house specs
UNITS |= dict.fromkeys(("barspoon", "barspoons", "tsp"), 5)
METHODS = {("shake",), ("stir",), ("build",), ("build", "stir"), ("blend",)}
NUMBER = r"\d+(?:\.\d+)?(?:\s+\d+/\d+)?|\d+/\d+"
AMOUNT = re.compile(
    rf"(?:(?P<before>.+?)\s+)?(?P<n>{NUMBER})\s*(?P<unit>{'|'.join(UNITS)})\b\.?"
    r"(?:\s+(?P<after>.+))?",
    re.IGNORECASE,
)


class Unavailable(ValueError):
    """The game has no such technique."""


class Duplicate(ValueError):
    """The catalogue, or an earlier row, has it already."""


def plain(text: str) -> str:
    """Fractions like 1½ as 1 1/2, full-width letters and digits as the usual ones."""
    text = re.sub(r"(\d)([¼-¾⅐-⅞])", r"\1 \2", text)
    return unicodedata.normalize("NFKC", text).replace("⁄", "/").strip()


def items(cell: str) -> list[str]:
    return [part.strip() for part in plain(cell).split(";") if part.strip()]


class Names:
    """Records found by ID, English or Korean name, ignoring case, accents and spaces."""

    def __init__(self, what: str, records: dict, suffixes: tuple[str, ...] = ()) -> None:
        self.what, self.suffixes = what, suffixes
        self.ids: dict[str, str] = {}
        for rid, record in records.items():
            self.add(rid, rid, record.name.en, record.name.ko)

    def key(self, name: str) -> str:
        key = fold(name)
        for suffix in self.suffixes:
            key = key.removesuffix(fold(suffix)) or key
        return key

    def add(self, rid: str, *names: str) -> None:
        for name in names:
            self.ids.setdefault(self.key(name), rid)

    def get(self, name: str) -> str | None:
        return self.ids.get(self.key(name))

    def find(self, name: str) -> str:
        if (rid := self.get(name)) is None:
            raise ValueError(f"unknown {self.what} '{name}'")
        return rid


class Importer:
    def __init__(self, files: dict[str, bytes]) -> None:
        """`files`: the authored catalogue, without what was imported before."""
        self.files = files
        self.base = base = build_catalogue(files)
        self.recipes: dict[str, dict] = {}  # accepted
        self.reviewed: set[str] = set()  # of those, what --write takes
        self.ingredients = Names("ingredient", base.ingredients)
        self.bottles = Names("bottle", {})
        for bid, bottle in base.bottles.items():
            self.ingredients.add(bottle.ingredient_id, bid)
            self.bottles.add(bid, bid, *((bottle.name.en, bottle.name.ko) if bottle.name else ()))
        self.glasses = Names("glass", base.glasses, ("glass", "잔"))
        self.known = Names("recipe", base.recipes)
        self.made = {makeup(r.model_dump()): rid for rid, r in base.recipes.items()}

    def ingredient(self, text: str) -> dict:
        """'gin 60 ml' or '60 ml gin' as a recipe's ingredient."""
        if (match := AMOUNT.fullmatch(text)) is None:
            raise ValueError(f"no amount with a known unit in '{text}'")
        if bool(match["before"]) == bool(match["after"]):
            raise ValueError(f"cannot read '{text}'")
        ml = sum(Fraction(part) for part in match["n"].split()) * UNITS[match["unit"].lower()]
        iid = self.ingredients.find(match["before"] or match["after"])
        return {"ingredient_id": iid, "volume_ul": round(ml * 1000)}

    def recipe(self, row: dict[str, str]) -> dict:
        """The row as a recipe record; ValueError if it can't be one. The game's own rules
        are checked afterwards, by build_catalogue."""
        if empty := [c for c in REQUIRED if not row[c]]:
            raise ValueError(f"empty: {', '.join(empty)}")
        how = tuple(t.strip().lower() for t in plain(row["method"]).split("+"))
        if {"muddle", "top"} & set(how):
            raise ValueError("muddling and tops have their own columns")
        if unknown := [t for t in how if (t,) not in METHODS]:
            raise Unavailable(f"the game has no '{', '.join(unknown)}'")
        if how not in METHODS:
            raise ValueError(f"method '{row['method']}' is not one the game combines")
        method, stirred = how[0], how == ("build", "stir")
        ice = row["ice"].lower()
        if ice == "none" and (stirred or method in ("shake", "stir")):
            raise ValueError("a shaken or stirred drink is made with ice")
        if ice == "mixing_only" and method == "build":
            raise ValueError("a built drink has no ice only to mix with")
        pours = [self.ingredient(text) for text in items(row["ingredients"])]
        pours += [self.ingredient(text) | {"top": True} for text in items(row["top"])]
        for text in items(row["brands"]):
            bid = self.bottles.find(text)
            iid = self.base.bottles[bid].ingredient_id
            line = next((p for p in pours if p["ingredient_id"] == iid), None)
            if line is None:
                raise ValueError(f"brand '{text}' pours {iid}, which the recipe does not take")
            line["bottle_id"] = bid
        garnishes = [self.ingredients.find(text) for text in items(row["garnish_id"])]
        if len(garnishes) > 1:
            raise ValueError("the game judges one garnish: choose one")
        muddled = {}
        for text in items(row["muddled"]):
            if (match := re.fullmatch(r"(.+?)\s+[x×]?\s*(\d+)", text)) is None:
                raise ValueError(f"muddled '{text}' is not a name and a number of pieces")
            muddled[self.ingredients.find(match[1])] = int(match[2])
        level = row["unlock_level"] or "1"
        if not level.isdecimal():
            raise ValueError(f"unlock_level '{level}' is not a whole number")
        out = {
            "recipe_id": row["recipe_id"] or slug(row["name_en"]),
            "name": {"en": row["name_en"], "ko": row["name_ko"]},
            "ingredients": pours,
            "method": method,
            "steps": steps(method, stirred, ice, pours, garnishes, muddled),
            "glass_id": self.glasses.find(row["glass_id"]),
            "ice": ice,
            "flavor_tags": [text.lower() for text in items(row["flavor_tags"])],
            "unlock_level": int(level),
            "provenance": row["source"],
        }
        if garnishes:
            out["garnish_id"] = garnishes[0]
        if muddled:
            out["muddled"] = muddled
        if row["variant_of"]:
            out["variant_of"] = self.known.find(row["variant_of"])
        return out

    def add(self, row: dict[str, str]) -> tuple[str, list[str]]:
        """Take the row or not: accepted, duplicate, unavailable or rejected, and why."""
        try:
            recipe = self.recipe(row)
            rid, names = recipe["recipe_id"], recipe["name"].values()
            if rid in self.base.recipes or rid in self.recipes:
                raise Duplicate(f"recipe_id '{rid}' is taken")
            for name in () if "variant_of" in recipe else names:
                if same := self.known.get(name):
                    raise Duplicate(f"'{name}' is already '{same}'")
            build_catalogue({**self.files, TARGET: content([*self.recipes.values(), recipe])})
        except Duplicate as exc:
            return "duplicate", [str(exc)]
        except Unavailable as exc:
            return "unavailable", [str(exc)]
        except ContentError as exc:
            return "rejected", [p.removeprefix(f"{TARGET}: ") for p in exc.problems]
        except ValueError as exc:
            return "rejected", [str(exc)]
        notes = []
        if same := self.made.get(makeup(recipe)):
            notes.append(f"same ingredients and method as '{same}'")
        if not recipe["flavor_tags"]:
            notes.append("no flavor_tags, so it never matches a guest's tastes")
        house = recipe.get("variant_of")
        if row["reviewed"].lower() not in ("yes", "y", "예"):
            notes.append("not reviewed: not written")
        elif house in self.recipes and house not in self.reviewed:
            notes.append(f"its house recipe '{house}' is not reviewed: not written")
        else:
            self.reviewed.add(rid)
        self.recipes[rid] = recipe
        self.made.setdefault(makeup(recipe), rid)
        self.known.add(rid, rid, *names)
        return "accepted", notes


def makeup(recipe: dict) -> tuple:
    pours = sorted((i["ingredient_id"], i["volume_ul"]) for i in recipe["ingredients"])
    return (str(recipe["method"]), *pours)


def slug(name: str) -> str:
    """'Bee's Knees' as bees_knees, 'Piña Colada' as pina_colada."""
    ascii_ = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "_", ascii_.replace("'", "")).strip("_")


def steps(method: str, stirred: bool, ice: str, pours, garnishes, muddled) -> list[str]:
    rims = [g for g in garnishes if g.endswith("_rim")]  # before anything is poured
    topped = any(p.get("top") for p in pours)
    out = ["garnish"] if rims else []
    out += ["muddle"] if muddled else []
    if method == "build":
        # measured first when it is stirred, muddled or topped; else over the ice (Gin Rickey)
        iced = ["add_ice"] if ice != "none" else []
        first = stirred or muddled or topped
        out += ["measure", *iced] if first else [*iced, "measure"]
        out += ["stir"] if stirred else []
    else:
        out += ["measure", "add_ice", method]
        out += ["add_ice"] if ice in ("cubes", "crushed") else []  # the glass's own
        out += ["strain"]
    out += ["top"] if topped else []
    out += ["garnish"] if garnishes and not rims else []
    return [*out, "serve"]


def content(recipes: list[dict]) -> bytes:
    data = {"schema_version": 1, "recipes": recipes}
    return (json.dumps(data, ensure_ascii=False, indent=1) + "\n").encode()


def read(path: Path) -> list[tuple[int, dict[str, str]]]:
    """Each row that is not blank: its number as Excel shows it, and its cells by column."""
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp949")  # Excel's plain CSV on Korean Windows
    table = list(csv.reader(io.StringIO(text, newline="")))
    header = [h.strip().lower() for h in table[0]] if table else []
    wrong = [f"unknown column '{h}'" for h in header if h not in COLUMNS]
    wrong += [f"no column '{c}'" for c in REQUIRED if c not in header]
    wrong += [f"column '{h}' twice" for h, n in Counter(header).items() if n > 1]
    if wrong:
        raise ValueError(f"{path.name}: {'; '.join(wrong)}")
    rows = []
    for n, cells in enumerate(table[1:], 2):
        cells = [c.strip() for c in cells]
        if any(cells):
            row = dict.fromkeys(COLUMNS, "") | dict(zip(header, cells, strict=False))
            rows.append((n, row | {"extra": "".join(cells[len(header) :])}))
    return rows


def run(path: Path, root: Path, write: bool = False) -> str:
    """Import `path` into the content under `root`, and write the report beside it. With
    `write`, nothing is written if the reviewed rows do not fit the rest of the content."""
    everything = content_files(root)
    everything.pop(TARGET, None)
    importer = Importer({k: v for k, v in everything.items() if k.startswith("content/catalog/")})
    found: dict[int, tuple[str, str, list[str]]] = {}
    for n, row in sorted(read(path), key=lambda r: bool(r[1]["variant_of"])):  # houses first
        if row["extra"]:
            result = "rejected", ["more cells than columns: a comma needs quotes around its cell"]
        else:
            result = importer.add(row)
        found[n] = (row["name_en"] or row["recipe_id"] or "(no name)", *result)
    chosen = [r for rid, r in importer.recipes.items() if rid in importer.reviewed]
    report = describe(importer, found, len(chosen) if write else None)
    if write:
        if not chosen:
            raise ValueError("no row is both accepted and reviewed")
        data = content(chosen)
        build_catalogue({**everything, TARGET: data})  # with the guests, who may name a recipe
        (root / TARGET).write_bytes(data)
    path.with_name("report.md").write_bytes(report.encode())
    return report


def describe(importer: Importer, found: dict, written: int | None) -> str:
    counts = Counter(result for _, result, _ in found.values())
    kinds = ("accepted", "duplicate", "unavailable", "rejected")
    wrote = "Checked only, nothing written" if written is None else f"Wrote {written} recipes"
    lines = ["# Import report", "", "Made by tools/import_catalogue.py; do not edit.", ""]
    lines.append(f"{len(found)} rows: " + ", ".join(f"{counts[k]} {k}" for k in kinds) + ".")
    lines += [f"Accepted and reviewed: {len(importer.reviewed)}. {wrote}.", ""]
    for kind in kinds:
        rows = [(n, name, notes) for n, (name, k, notes) in sorted(found.items()) if k == kind]
        if rows:
            lines += [f"## {kind.capitalize()}", ""]
        for n, name, notes in rows:
            lines.append(f"- Row {n}, {name}" + (f": {'; '.join(notes)}" if notes else ""))
        lines += [""] if rows else []
    if importer.recipes:
        lines += ["## Sources of the accepted", ""]
    for rid, recipe in importer.recipes.items():
        varies = f", a variant of {recipe['variant_of']}" if "variant_of" in recipe else ""
        lines.append(f"- {rid}{varies}: {recipe['provenance']}")
    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Import recipes from tools/import/recipes.csv")
    parser.add_argument("--write", action="store_true", help="write the reviewed, accepted rows")
    args = parser.parse_args()
    sys.stdout.reconfigure(errors="replace")  # a Korean console lacks some accents
    try:
        print(run(SOURCE, ROOT, args.write))
    except (ContentError, OSError, ValueError) as exc:
        print(f"Nothing written: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
