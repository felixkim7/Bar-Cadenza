"""Levels, unlocks and relationships (T032), from content/catalog/progression.json. No pygame.

The bartender's level comes from XP, earned once for each finished visit when its result is
final (persistence/saves.py): `visit_xp` for how the drink went and `talk_xp` for the
conversation's band (not judged is neutral), never for how much was said. Each level needs
the total XP the file gives it. Levels fall in three bands: beginner, intermediate from
`intermediate_from` and advanced from `advanced_from`.

A level opens inventory items (each bottle by its product, D048), tools and recipes. What no
level lists opens by rule:
- an item: one level after the latest listed item of its ingredient (at most the last
  level); if none of them is listed, at the start of the band of the lowest recipe tier
  (`unlock_level`: 1 beginner, 2 intermediate, 3 on advanced) using the ingredient, else 1;
- a tool: at level 1;
- a recipe: at the first level of its tier's band where each ingredient it takes (its
  muddled pieces and garnish too) has an item open (a line that names a bottle, that
  bottle), and each tool it needs is open.
An ingredient is open once any of its items is. A recipe can be made once its level is
reached and there is enough of it among the open items (systems/visit.py).

From a level on, shaken recipes are asked to be shaken a certain way (`shake_style`, from
the file's `shake_styles`; judged in systems/evaluation.py).

A relationship is each guest's own (`bond`): points for every finished visit with them, for
the drink and the conversation alike, never below 0; the level never changes it. Its stage
is the last one whose points are reached. A return visit's script may need a stage
(systems/visit.py, `script_for_shift`); one that needs none plays until then.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import cached_property
from typing import Literal, get_args

from bar_cadenza.domain.catalogue import (
    Catalogue,
    Method,
    Preferences,
    Progression,
    RecipeDefinition,
    ShakePattern,
    Stage,
    Technique,
    Tool,
)
from bar_cadenza.domain.encounter import Outcome, VisitRecord
from bar_cadenza.systems import economy

Band = Literal["beginner", "intermediate", "advanced"]


def tools_needed(recipe: RecipeDefinition) -> set[str]:
    """The tools a recipe is made with."""
    need = set()
    if recipe.method is Method.SHAKE:
        need.add("shaker")
    if recipe.method is Method.STIR:
        need.add("mixing_glass")
    if Technique.STIR in recipe.steps:
        need.add("bar_spoon")
    if recipe.method is Method.BLEND:
        need.add("blender")
    if recipe.muddled:
        need.add("muddler")
    if recipe.ice == "crushed":
        need.add("crushed_ice")
    return need


def band(p: Progression, level: int) -> Band:
    if level >= p.advanced_from:
        return "advanced"
    return "intermediate" if level >= p.intermediate_from else "beginner"


def shake_style(p: Progression, recipe: RecipeDefinition, level: int) -> dict[str, object]:
    """What a shaken recipe is asked at `level`: 'strength' (the least), 'pattern' (those
    allowed) and 'levels' (the least), each only if asked; nothing for one not shaken."""
    if recipe.method is not Method.SHAKE:
        return {}
    takes, asked = {i.ingredient_id for i in recipe.ingredients}, {}
    for rule in sorted(p.shake_styles, key=lambda r: r.from_level):
        if (
            rule.from_level <= level
            and (rule.takes is None or bool(takes & set(rule.takes)))
            and rule.tier in (None, recipe.unlock_level)
            and (rule.recipes is None or recipe.recipe_id in rule.recipes)
        ):
            parts = {"strength": rule.strength, "pattern": rule.pattern, "levels": rule.levels}
            asked |= {k: v for k, v in parts.items() if v is not None}
    every = set(get_args(ShakePattern))
    return {
        k: v
        for k, v in asked.items()
        if not (v == "gentle" or (k == "levels" and v < 2) or (k == "pattern" and set(v) >= every))
    }


def tier_start(p: Progression, tier: int) -> int:
    """The first level of a recipe tier's band."""
    return 1 if tier <= 1 else p.intermediate_from if tier == 2 else p.advanced_from


def level_for(p: Progression, xp: int) -> int:
    return max(lv.level for lv in p.levels if lv.xp <= xp)


def visit_xp(p: Progression, outcome: Outcome, talk: str) -> int:
    """XP for a finished visit: its drink's outcome and its conversation's band."""
    return max(0, getattr(p.visit_xp, outcome.value) + getattr(p.talk_xp, talk))


def bond(
    p: Progression, visits: Iterable[VisitRecord], bands: Mapping[str, str], character_id: str
) -> int:
    """A guest's relationship points: each of their finished visits in order, its band from
    `bands` (encounter ID -> band; neutral if not there), never below 0."""
    points = 0
    for v in visits:
        if v.character_id == character_id:
            talk = bands.get(v.encounter_id, "neutral")
            points = max(
                0, points + getattr(p.visit_bond, v.outcome.value) + getattr(p.talk_bond, talk)
            )
    return points


def stage(p: Progression, points: int) -> Stage:
    return [s for s in p.stages if s.bond <= points][-1]


def needs(p: Progression | None, stage_id: str | None) -> int:
    """The bond a visit script's stage needs; 0 for none (or no progression)."""
    return next((s.bond for s in p.stages if s.stage_id == stage_id), 0) if p else 0


@dataclass(frozen=True)
class Unlocks:
    """The level that opens each item, tool and recipe (listed, else by rule)."""

    catalogue: Catalogue

    @cached_property
    def items(self) -> dict[str, int]:
        c = self.catalogue
        p, listed = c.progression, {i: lv.level for lv in c.progression.levels for i in lv.items}
        tiers: dict[str, int] = {}  # each ingredient's lowest recipe tier
        for recipe in c.recipes.values():
            for iid in economy.needs(recipe):
                tiers[iid] = min(tiers.get(iid, recipe.unlock_level), recipe.unlock_level)
        out = {}
        for item, iid in c.items.items():
            if item in listed:
                out[item] = listed[item]
            elif siblings := [listed[k] for k in c.items_of[iid] if k in listed]:
                out[item] = min(max(siblings) + 1, len(p.levels))
            else:
                out[item] = tier_start(p, tiers[iid]) if iid in tiers else 1
        return out

    @cached_property
    def ingredients(self) -> dict[str, int]:
        """The level an ingredient opens at: its first item's."""
        c = self.catalogue
        return {iid: min(self.items[k] for k in items) for iid, items in c.items_of.items()}

    @cached_property
    def tools(self) -> dict[str, int]:
        listed = {t: lv.level for lv in self.catalogue.progression.levels for t in lv.tools}
        return {t: listed.get(t, 1) for t in get_args(Tool)}

    def _takes(self, recipe: RecipeDefinition) -> list[tuple[str, str, int]]:
        """What the recipe takes, each with the level it opens: ('ingredient', ID, level),
        or ('item', bottle ID, level) for a line that names its bottle."""
        named = recipe.brands()
        return [
            ("item", named[i], self.items[named[i]])
            if i in named
            else ("ingredient", i, self.ingredients[i])
            for i in economy.needs(recipe)
        ]

    def ready(self, recipe: RecipeDefinition) -> int:
        """The first level with everything the recipe takes open."""
        found = [lv for *_, lv in self._takes(recipe)]
        return max([1, *found, *(self.tools[t] for t in tools_needed(recipe))])

    @cached_property
    def recipes(self) -> dict[str, int]:
        c = self.catalogue
        listed = {r: lv.level for lv in c.progression.levels for r in lv.recipes}
        return {
            rid: listed.get(rid) or max(tier_start(c.progression, r.unlock_level), self.ready(r))
            for rid, r in c.recipes.items()
        }

    def waiting(self, rid: str, level: int) -> list[tuple[str, str, int]]:
        """What the recipe still waits for at `level`: (kind, ID, the level it opens), kind
        'ingredient', 'item' (a bottle a line names) or 'tool', soonest first; empty when
        only its own level holds it back."""
        recipe = self.catalogue.recipes[rid]
        found = self._takes(recipe)
        found += [("tool", t, self.tools[t]) for t in sorted(tools_needed(recipe))]
        return sorted((w for w in found if w[2] > level), key=lambda w: w[2])

    def opened(self, after: int, upto: int) -> dict[str, list[str]]:
        """What the levels after `after` up to `upto` open: 'items', 'tools' and 'recipes',
        each in catalogue order."""
        kinds = {"items": self.items, "tools": self.tools, "recipes": self.recipes}
        return {k: [i for i, lv in d.items() if after < lv <= upto] for k, d in kinds.items()}


@dataclass(frozen=True)
class Progress:
    """What is open at the player's `level`."""

    unlocks: Unlocks
    level: int

    def item(self, item: str) -> bool:
        return self.unlocks.items[item] <= self.level

    def tool(self, tool: str) -> bool:
        return self.unlocks.tools[tool] <= self.level

    def recipe(self, rid: str) -> bool:
        return self.unlocks.recipes[rid] <= self.level

    def items_open(self) -> list[str]:
        return [i for i, lv in self.unlocks.items.items() if lv <= self.level]


def fits(recipe: RecipeDefinition, said: Preferences) -> bool:
    """Whether a recipe suits what a guest said, as the evaluation's fit would see it: one
    of the spirits asked for, a liked flavour, nothing disliked or avoided."""
    takes = set(economy.needs(recipe))
    flavors = set(recipe.flavor_tags)
    return (
        (not said.favorite_spirits or bool(takes & set(said.favorite_spirits)))
        and (not said.likes or bool(flavors & set(said.likes)))
        and not flavors & set(said.dislikes)
        and not takes & set(said.avoid)
    )


def problems(c: Catalogue) -> list[str]:
    """What is wrong with the progression in a catalogue, each naming its level: an unknown
    or twice-listed ID, a recipe listed before what it takes opens, or a guest's first visit
    whose order cannot be made at level 1; a shake style's unknown ID; a return's unknown
    stage, or one that needs a stage with no return before it that needs none; a guest's
    questions for an unknown stage (T033C)."""
    p = c.progression
    if p is None:
        return ["no progression (T032)"]
    found, seen = [], set()
    for rule in p.shake_styles:
        for kind, ids, known in (
            ("ingredient", rule.takes, c.ingredients),
            ("recipe", rule.recipes, c.recipes),
        ):
            found += [
                f"shake style from level {rule.from_level}: unknown {kind} {i!r}"
                for i in ids or ()
                if i not in known
            ]
    for lv in p.levels:
        for kind, ids, known in (
            ("item", lv.items, c.items),
            ("tool", lv.tools, get_args(Tool)),
            ("recipe", lv.recipes, c.recipes),
        ):
            for i in ids:
                if i not in known:
                    found.append(f"level {lv.level}: unknown {kind} {i!r}")
                elif (kind, i) in seen:
                    found.append(f"level {lv.level}: {kind} {i!r} is listed twice")
                seen.add((kind, i))
    if found:
        return found
    unlocks = Unlocks(c)
    for lv in p.levels:
        for rid in lv.recipes:
            if (ready := unlocks.ready(c.recipes[rid])) > lv.level:
                what = ", ".join(w[1] for w in unlocks.waiting(rid, lv.level))
                found.append(f"level {lv.level}: recipe {rid!r} needs {what} (level {ready})")
    stages = {s.stage_id for s in p.stages}
    for vid, visit in c.visits.items():
        if visit.stage is not None and visit.stage not in stages:
            found.append(f"visit {vid!r}: unknown stage {visit.stage!r}")
        elif visit.stage is not None and not any(
            v.character_id == visit.character_id and 1 < v.visit <= visit.visit and not v.stage
            for v in c.visits.values()
        ):
            found.append(f"visit {vid!r}: needs {visit.stage!r}, but no return needs no stage")
    for cid, guest in c.characters.items():  # their questions by stage (T033C)
        found += [
            f"guest {cid!r}: questions for unknown stage {s!r}"
            for s in guest.questions
            if s not in stages
        ]
    first = [r for r, lv in unlocks.recipes.items() if lv == 1]
    for vid, visit in c.visits.items():
        if visit.visit != 1:
            continue
        if visit.recipe_id is not None:
            if unlocks.recipes.get(visit.recipe_id) != 1:
                found.append(f"visit {vid!r}: orders {visit.recipe_id!r}, not open at level 1")
        elif not any(fits(c.recipes[r], visit.revealed) for r in first):
            found.append(f"visit {vid!r}: no level-1 recipe fits what the guest asks for")
    return found
