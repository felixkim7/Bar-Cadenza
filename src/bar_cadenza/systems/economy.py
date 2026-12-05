"""The bar's money and stock (T031, D047): menu prices, what stock is worth, sales and tips,
in whole cents. No pygame.

Stock is kept per item of the inventory (D048, `Catalogue.items`): each bottle of a liquid on
its own (Bombay Sapphire and Tanqueray No. Ten apart, though both pour gin), else the
ingredient (a garnish, or a liquid no bottle pours); in µl for a liquid and in pieces for a
garnish. Each is bought by its category's pack (`Balance.packs`), at the bottle's own price if
it has one, which also sets what a µl or a piece of it is worth. A drink's menu price is what
its recipe's ingredients as written cost (its muddled pieces too, not its garnish), each at
the price of the bottles it was poured from (else its house pour's, or the bottle its line
names), times `markup`, rounded up to `price_step` and
at least `min_price`: a Blue Label drink costs far more than a Black Label one (D048). A served drink is paid for unless it was unfinished;
the tip is a share of the price set by the conversation's band (D044), cut to
`tip_poor_drink`% when the drink did not please. Ice and glasses are free.
"""

import math
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from fractions import Fraction

from bar_cadenza.domain.catalogue import Balance, Catalogue, Localized, Pack, RecipeDefinition
from bar_cadenza.domain.encounter import Outcome, VisitRecord

UNPAID = (Outcome.UNFINISHED, Outcome.NOT_SERVED)


def ingredient(catalogue: Catalogue, item: str) -> str:
    """The ingredient an inventory item holds."""
    return catalogue.items.get(item, item)


def name(catalogue: Catalogue, item: str) -> Localized:
    """What an item, or any bottle, is called: its product's name, else its ingredient's."""
    if (bottle := catalogue.bottles.get(item)) is not None:
        return bottle.name or catalogue.ingredients[bottle.ingredient_id].name
    return catalogue.ingredients[item].name


def pack(catalogue: Catalogue, item: str) -> Pack:
    """How an item is bought: its category's pack, at the bottle's own price if it has one."""
    category = catalogue.balance.packs[catalogue.ingredients[ingredient(catalogue, item)].category]
    bottle = catalogue.bottles.get(item)
    if bottle is None or bottle.cents is None:
        return category
    return Pack(units=category.units, cents=bottle.cents)


def house(catalogue: Catalogue, ingredient_id: str) -> str:
    """The ingredient's house pour: its cheapest item (the first of equals)."""
    return min(catalogue.items_of[ingredient_id], key=lambda item: pack(catalogue, item).cents)


def pour_from(
    catalogue: Catalogue,
    ingredient_id: str,
    left: Callable[[str], int | None] | None = None,
    prefer: Iterable[str] = (),
) -> str:
    """The item a pour of the ingredient takes when no bottle is named: one of `prefer`
    with some left, else the cheapest with some left (the house pour), else the cheapest.
    `left`: what is left of an item (None: no limit)."""
    items = catalogue.items_of[ingredient_id]
    cheapest = sorted(items, key=lambda item: pack(catalogue, item).cents)
    for item in [*prefer, *cheapest]:
        if item in items and (left is None or (n := left(item)) is None or n > 0):
            return item
    return cheapest[0]


def _worth(catalogue: Catalogue, used: Mapping[str, int]) -> Fraction:
    total = Fraction(0)
    for item, units in used.items():
        p = pack(catalogue, item)
        total += Fraction(units * p.cents, p.units)
    return total


def worth(catalogue: Catalogue, used: Mapping[str, int]) -> int:
    """What `used` (units per item) is worth, in cents, to the nearest."""
    return math.floor(_worth(catalogue, used) + Fraction(1, 2))


def needs(recipe: RecipeDefinition, garnish: bool = True) -> dict[str, int]:
    """What a recipe takes as written, in units per ingredient: its ingredients' µl, its
    muddled pieces and, with `garnish`, one of its garnish."""
    total: Counter[str] = Counter()
    for i in recipe.ingredients:
        total[i.ingredient_id] += i.volume_ul
    total.update(recipe.muddled)
    if garnish and recipe.garnish_id:
        total[recipe.garnish_id] += 1
    return dict(total)


def price(catalogue: Catalogue, recipe_id: str, poured: Mapping[str, int] | None = None) -> int:
    """The drink's menu price, in cents: each ingredient as written at the price of the
    bottles it was `poured` from (µl per item, each in the share it gave), else at its house
    pour's, so an overpour or a spill never raises it."""
    b, poured, cost = catalogue.balance, poured or {}, Fraction(0)
    recipe = catalogue.recipes[recipe_id]
    named = recipe.brands()  # else its bottle (D052)
    for iid, units in needs(recipe, garnish=False).items():
        given = {k: poured[k] for k in catalogue.items_of[iid] if poured.get(k, 0) > 0}
        given = given or {named.get(iid) or house(catalogue, iid): 1}
        rate = sum(
            Fraction(n * pack(catalogue, k).cents, pack(catalogue, k).units)
            for k, n in given.items()
        )
        cost += units * rate / sum(given.values())
    return max(b.min_price, math.ceil(cost * b.markup / b.price_step) * b.price_step)


def sale(catalogue: Catalogue, visit: VisitRecord, poured: Mapping[str, int] | None = None) -> int:
    """What the guest pays: the price of the drink served, made from the bottles it was
    `poured` from (µl per item), unless it was unfinished."""
    if visit.recipe_id is None or visit.outcome in UNPAID:
        return 0
    return price(catalogue, visit.recipe_id, poured)


def tip(balance: Balance, sale_cents: int, band: str, pleased: bool) -> int:
    """The tip on a sale, in whole cents (rounded down): the band's share, cut when the drink
    did not please; nothing without a sale."""
    share = {"low": balance.tip_low, "neutral": balance.tip_neutral, "high": balance.tip_high}
    kept = 100 if pleased else balance.tip_poor_drink
    return sale_cents * share[band] * kept // 10_000


def short(catalogue: Catalogue, recipe: RecipeDefinition, left: Callable[[str], int]) -> list[str]:
    """The ingredients there is too little of to make the recipe as written, all of each
    one's bottles counted, or only the bottle a line names (D052) (`left`: what is left of an
    item)."""
    named = recipe.brands()
    return [
        iid
        for iid, units in needs(recipe).items()
        if sum(left(item) for item in ([named[iid]] if iid in named else catalogue.items_of[iid]))
        < units
    ]


def packs_of(catalogue: Catalogue, items: Iterable[str]) -> dict[str, int]:
    """One pack of each of `items`: a new game's stock of what level 1 opens, and each item's
    free pack when a level opens it (T032)."""
    return {item: pack(catalogue, item).units for item in items}


def low(catalogue: Catalogue, stock: Mapping[str, int]) -> dict[str, int]:
    """Refill: one pack of each item under `restock_below`% of one."""
    below = catalogue.balance.restock_below
    return {
        item: 1
        for item in catalogue.items
        if stock.get(item, 0) * 100 < pack(catalogue, item).units * below
    }


def bill(catalogue: Catalogue, packs: Mapping[str, int]) -> tuple[int, dict[str, int]]:
    """What buying `packs` (packs per item) costs, in cents, and the units it adds."""
    found = {item: (pack(catalogue, item), n) for item, n in packs.items() if n > 0}
    return (
        sum(p.cents * n for p, n in found.values()),
        {item: p.units * n for item, (p, n) in found.items()},
    )


def dollars(cents: int) -> str:
    """$11.00, −$3.10, $1,234.50: the same in both languages (D047)."""
    sign = "−" if cents < 0 else ""
    whole, part = divmod(abs(cents), 100)
    return f"{sign}${whole:,}.{part:02d}"
