"""What a guest asks of their named drink (T033B, D046, D054). No pygame.

A request (domain `Adjustment`) changes the recipe a drink is judged against: an amount of one
of its ingredients (more, less, without, or a script's exact ml), the method, the ice, the
garnish, or a small addition. `problems` says why requests do not fit a recipe (refused: at
startup for a script's, on both sides for the AI's). `judge` builds the recipe a served
drink is scored against, judging each request once:

- made as asked: it is applied, and the drink meets it;
- made the house way (ignored): it is not applied, so craft finds nothing, and it is a fit
  finding of its own (`Balance.ignored_request`);
- made some third way: it is applied, and craft's usual finding says how the drink missed it
  (an amount's from the edge of what was asked, at most `Balance.asked_max`).

A vague more or less is a range of the recipe's amount (`Balance.asked_more`, `asked_less`),
a splash or a dash one of µl (`splash_ul`, `dash_ul`); an exact amount keeps the usual
tolerance. What the guest asked is never shown before the drink is judged (D054).
"""

from collections import Counter
from collections.abc import Collection, Sequence
from dataclasses import dataclass

from bar_cadenza.domain.catalogue import (
    MAX_ASKED,
    Adjustment,
    Balance,
    Catalogue,
    Method,
    RecipeDefinition,
    Technique,
)
from bar_cadenza.domain.encounter import Drink, Order

MIXING = (Technique.SHAKE, Technique.STIR, Technique.BLEND)
ADDED = {"mixer": "splash", "juice": "splash", "syrup": "splash", "bitters": "dash"}  # D054
ON_ICE = ("cubes", "crushed")


@dataclass(frozen=True)
class Scoring:
    """The recipe a served drink is judged against, and how its amounts are judged."""

    recipe: RecipeDefinition  # the house recipe, with each request the drink did not ignore
    targets: dict[str, int]  # µl per ingredient (an asked range's middle)
    ranges: dict[str, tuple[int, int]]  # an asked range (µl), by ingredient
    asked: frozenset[str]  # the ingredients whose amount was asked (not ignored)
    any_glass: bool  # the ice was asked for: the glass is the bartender's call
    ignored: tuple[tuple[str, dict], ...]  # each request made the house way: (kind, values)


def method(recipe: RecipeDefinition) -> str:
    """How a recipe is mixed: its mixing step (a built Old Fashioned is stirred), else
    built."""
    return next((str(t) for t in MIXING if t in recipe.steps), "build")


def problems(
    catalogue: Catalogue, recipe: RecipeDefinition, asks: Sequence[Adjustment]
) -> list[str]:
    """Why `asks` cannot all be asked of `recipe`; none if they can."""
    found = []
    if len(asks) > MAX_ASKED:
        found.append(f"more than {MAX_ASKED} requests")
    keys = [a.key for a in asks]
    if len(set(keys)) != len(keys):
        found.append("asks for the same change twice")
    lines = {i.ingredient_id for i in recipe.ingredients}
    for a in asks:
        iid, what = a.ingredient_id, f"{a.kind} {a.way or a.volume_ul}"
        if iid is not None and iid not in catalogue.ingredients:
            found.append(f"{what}: unknown ingredient {iid!r}")
            continue
        category = catalogue.ingredients[iid].category if iid else None
        if a.kind == "amount" and iid not in lines:
            found.append(f"{what}: {iid!r} is not in {recipe.recipe_id!r}")
        elif a.kind == "addition" and iid in lines:
            found.append(f"{what}: {iid!r} is in {recipe.recipe_id!r} already")
        elif a.kind == "addition" and ADDED.get(category) != a.way:
            found.append(f"{what}: {iid!r} ({category}) does not come as a {a.way}")
        elif a.kind == "method" and a.way == method(recipe):
            found.append(f"{what}: {recipe.recipe_id!r} is made so already")
        elif a.kind == "ice" and (
            recipe.ice == "blended" or (a.way == "rocks") == (recipe.ice in ON_ICE)
        ):
            found.append(f"{what}: {recipe.recipe_id!r} is served so already, or blended")
        elif a.kind == "garnish" and a.way != "another" and recipe.garnish_id is None:
            found.append(f"{what}: {recipe.recipe_id!r} has no garnish")
        elif a.kind == "garnish" and a.way == "another" and category != "garnish":
            found.append(f"{what}: {iid!r} is not a garnish")
        elif a.kind == "garnish" and a.way == "another" and iid == recipe.garnish_id:
            found.append(f"{what}: {iid!r} is its garnish already")
    return found


def offered(
    catalogue: Catalogue,
    recipe: RecipeDefinition,
    available: Collection[str],
    asked: Sequence[Adjustment] = (),
) -> list[Adjustment]:
    """The requests a guest may still make of `recipe` in live dialogue (T033B), offered in
    code to the model and checked on both sides: more, less or none of one of its
    ingredients, another method, the other ice, its garnish left off or doubled, another
    garnish, or a small addition. A method, a garnish or an addition comes only from the
    `available` recipes (open and in stock: their tools and items are there to use); each
    must fit the recipe and what was `asked` already, at most MAX_ASKED in all."""
    makeable = [catalogue.recipes[r] for r in available if r in catalogue.recipes]
    used = {i.ingredient_id for r in makeable for i in r.ingredients}
    used |= {r.garnish_id for r in makeable if r.garnish_id}
    kinds = {iid: catalogue.ingredients[iid].category for iid in sorted(used)}
    options = [
        Adjustment(way=way, ingredient_id=i.ingredient_id)
        for i in recipe.ingredients
        for way in ("more", "less", "without")
    ]
    methods = sorted({method(r) for r in makeable} | {"build"})
    options += [Adjustment(kind="method", way=way) for way in methods]
    options += [Adjustment(kind="ice", way=way) for way in ("rocks", "up")]
    options += [Adjustment(kind="garnish", way=way) for way in ("without", "extra")]
    options += [
        Adjustment(kind="garnish", way="another", ingredient_id=iid)
        for iid, kind in kinds.items()
        if kind == "garnish"
    ]
    options += [
        Adjustment(kind="addition", way=ADDED[kind], ingredient_id=iid)
        for iid, kind in kinds.items()
        if kind in ADDED
    ]
    return [o for o in options if not problems(catalogue, recipe, [*asked, o])]


def asked_range(b: Balance, ask: Adjustment, house_ul: int) -> tuple[int, int]:
    """What an amount or an addition asks for, in µl: (least, most)."""
    if ask.volume_ul is not None:
        return ask.volume_ul, ask.volume_ul
    if ask.way in ("splash", "dash"):
        return b.splash_ul if ask.way == "splash" else b.dash_ul
    least, most = {
        "more": (100 + b.asked_more[0], 100 + b.asked_more[1]),
        "less": (100 - b.asked_less[1], 100 - b.asked_less[0]),
    }.get(ask.way, (0, 0))  # without
    return house_ul * least // 100, house_ul * most // 100


def judge(catalogue: Catalogue, recipe: RecipeDefinition, drink: Drink, order: Order) -> Scoring:
    """The scoring recipe for `drink`, made as `recipe` for `order`: only the recipe the
    guest named takes their requests."""
    b = catalogue.balance
    named = order.kind == "named" and order.recipe_id == recipe.recipe_id
    house = {i.ingredient_id: i.volume_ul for i in recipe.ingredients}
    targets, ranges, asked, ignored = dict(house), {}, set(), []
    update: dict = {}
    any_glass = False
    glass, pieces = drink.glass_id, Counter(drink.garnishes)
    iced = any(e.action is Technique.ADD_ICE and e.vessel_id == glass for e in drink.events)
    mixed = next((str(t) for t in MIXING if any(e.action is t for e in drink.events)), "build")

    def near(got: int, target: int) -> bool:
        return abs(got - target) <= max(target * b.volume_tolerance, b.volume_tolerance_ul)

    for a in order.adjustments if named else ():
        if a.kind in ("amount", "addition"):
            iid, had = a.ingredient_id, house.get(a.ingredient_id, 0)
            got = drink.additions.get(iid, 0)
            least, most = asked_range(b, a, had)
            if least <= got <= most or (least == most and least and near(got, least)):
                way = "asked"
            elif near(got, had) if had else not got:
                way = "house"
            else:
                way = "other"
            if way == "house":
                name = a.way or ("without" if a.volume_ul == 0 else "amount")
                values = {"ingredient": iid}
                if name == "amount":
                    values["target"] = round(a.volume_ul / 1000, 1)
                ignored.append((f"ignored_{name}", values))
                continue
            asked.add(iid)
            if most:
                targets[iid], ranges[iid] = (least + most) // 2, (least, most)
            else:  # left out
                targets.pop(iid, None)
        elif a.kind == "method":
            house_way = method(recipe)
            if mixed == house_way != a.way:
                ignored.append(("ignored_method", {"method": a.way, "made": house_way}))
                continue
            steps = [s for s in update.get("steps", recipe.steps) if s not in MIXING]
            update["steps"] = (*steps, *(() if a.way == "build" else (Technique(a.way),)))
            update["method"] = Method(a.way)
            if a.way == "blend":
                update["ice"] = "blended"
            elif recipe.ice == "blended":
                update["ice"] = "cubes" if a.way == "build" else "mixing_only"
        elif a.kind == "ice":
            if iced != (a.way == "rocks"):  # served as the house serves it
                ignored.append((f"ignored_{a.way}", {}))
                continue
            any_glass = True
            mixing = any(s in MIXING for s in update.get("steps", recipe.steps))
            update["ice"] = "cubes" if a.way == "rocks" else "mixing_only" if mixing else "none"
        else:  # the garnish
            g, x = recipe.garnish_id, a.ingredient_id
            if a.way == "without":
                way = "asked" if not pieces else "house" if pieces[g] else "other"
            elif a.way == "extra":
                way = "asked" if pieces[g] >= 2 else "house" if pieces[g] else "other"
            else:
                way = "asked" if pieces[x] else "house" if g and pieces[g] else "other"
            if way == "house":
                kind = {"without": "no_garnish", "extra": "extra_garnish"}.get(a.way, a.way)
                ignored.append((f"ignored_{kind}", {"garnish": x or g}))
                continue
            steps = [s for s in update.get("steps", recipe.steps) if s is not Technique.GARNISH]
            if a.way == "without":
                update |= {"garnish_id": None, "steps": tuple(steps)}
            elif a.way == "another":
                update |= {"garnish_id": x, "steps": (*steps, Technique.GARNISH)}
    return Scoring(
        recipe.model_copy(update=update),
        targets,
        ranges,
        frozenset(asked),
        any_glass,
        tuple(ignored),
    )
