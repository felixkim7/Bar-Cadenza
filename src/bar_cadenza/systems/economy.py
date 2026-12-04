"""The bar's money and stock (T031, D047): menu prices, what stock is worth, sales and tips,
in whole cents. No pygame.

Stock is kept per ingredient, in µl for a liquid and in pieces for a garnish; every bottle of
an ingredient pours from it. Each ingredient category is bought by the pack (`Balance.packs`),
which also sets what a µl or a piece is worth. A recipe's menu price is what its ingredients
as written cost (its muddled pieces too, not its garnish) times `markup`, rounded up to
`price_step` and at least `min_price`. A served drink is paid for unless it was unfinished;
the tip is a share of the price set by the conversation's band (D044), cut to
`tip_poor_drink`% when the drink did not please. Ice and glasses are free.
"""

import math
from collections import Counter
from collections.abc import Callable, Mapping
from fractions import Fraction

from bar_cadenza.domain.catalogue import Balance, Catalogue, Pack, RecipeDefinition
from bar_cadenza.domain.encounter import Outcome, VisitRecord

UNPAID = (Outcome.UNFINISHED, Outcome.NOT_SERVED)


def pack(catalogue: Catalogue, ingredient_id: str) -> Pack:
    return catalogue.balance.packs[catalogue.ingredients[ingredient_id].category]


def _worth(catalogue: Catalogue, used: Mapping[str, int]) -> Fraction:
    total = Fraction(0)
    for iid, units in used.items():
        p = pack(catalogue, iid)
        total += Fraction(units * p.cents, p.units)
    return total


def worth(catalogue: Catalogue, used: Mapping[str, int]) -> int:
    """What `used` (units per ingredient) is worth, in cents, to the nearest."""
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


def price(catalogue: Catalogue, recipe_id: str) -> int:
    """The recipe's menu price, in cents."""
    b = catalogue.balance
    cost = _worth(catalogue, needs(catalogue.recipes[recipe_id], garnish=False)) * b.markup
    return max(b.min_price, math.ceil(cost / b.price_step) * b.price_step)


def sale(catalogue: Catalogue, visit: VisitRecord) -> int:
    """What the guest pays: the price of the recipe served, unless it was unfinished."""
    if visit.recipe_id is None or visit.outcome in UNPAID:
        return 0
    return price(catalogue, visit.recipe_id)


def tip(balance: Balance, sale_cents: int, band: str, pleased: bool) -> int:
    """The tip on a sale, in whole cents (rounded down): the band's share, cut when the drink
    did not please; nothing without a sale."""
    share = {"low": balance.tip_low, "neutral": balance.tip_neutral, "high": balance.tip_high}
    kept = 100 if pleased else balance.tip_poor_drink
    return sale_cents * share[band] * kept // 10_000


def short(recipe: RecipeDefinition, left: Callable[[str], int]) -> list[str]:
    """What there is too little of to make the recipe as written."""
    return [iid for iid, units in needs(recipe).items() if left(iid) < units]


def starting_stock(catalogue: Catalogue) -> dict[str, int]:
    """A new game's stock: one pack of every ingredient."""
    return {iid: pack(catalogue, iid).units for iid in catalogue.ingredients}


def low(catalogue: Catalogue, stock: Mapping[str, int]) -> dict[str, int]:
    """Restock: one pack of each ingredient under `restock_below`% of one."""
    below = catalogue.balance.restock_below
    return {
        iid: 1
        for iid in catalogue.ingredients
        if stock.get(iid, 0) * 100 < pack(catalogue, iid).units * below
    }


def bill(catalogue: Catalogue, packs: Mapping[str, int]) -> tuple[int, dict[str, int]]:
    """What buying `packs` (packs per ingredient) costs, in cents, and the units it adds."""
    found = {iid: (pack(catalogue, iid), n) for iid, n in packs.items() if n > 0}
    return (
        sum(p.cents * n for p, n in found.values()),
        {iid: p.units * n for iid, (p, n) in found.items()},
    )


def dollars(cents: int) -> str:
    """$11.00, −$3.10, $1,234.50: the same in both languages (D047)."""
    sign = "−" if cents < 0 else ""
    whole, part = divmod(abs(cents), 100)
    return f"{sign}${whole:,}.{part:02d}"
