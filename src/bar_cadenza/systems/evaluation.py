"""Deterministic drink evaluation (T019, SCORING): craft and preference fit. No pygame.

Craft compares what was actually done (the drink's recorded events) with the house recipe,
changed by what the guest asked for in a named order (T019; since T033B the kinds of request,
judged once each by systems/requests.py, D054): a less sweet Bee's Knees is judged against
the syrup the guest asked for, not the house amount, and a request made the house way is a
fit finding of its own instead. Fit compares the drink
with what the guest revealed in the order, never with the character's private preferences,
so nothing the player had no chance to learn costs points. A named order must be the drink
named (and avoid what the guest said to avoid); a recommendation is any recipe that suits
what the guest said, so several answers pass.

Each score starts at 100; every point lost is a Finding that names why and which events
show it. Tolerances and costs are balance data (content/catalog/balance.json, provisional
until calibrated, O009). Everything comes from recorded amounts and game time, so the same
drink scores the same at any frame rate.

Muddled drinks (T017C) are judged on the pieces dropped in (each of the recipe's, as many
as it says) and the presses on them; blended drinks on their method and slush (melted ice,
like a shake's dilution). Pieces dropped into a drink that does not call for them cost a
little and add their flavours.

From the levels that ask for it (T032, D052), a shaken drink is judged on how it was
shaken: each part of the style asked (strength, pattern, levels; progression.shake_style)
that the shake missed costs the band's points, all of them at most the band's most. A
recipe line that names a bottle is to be poured from it: another bottle of the ingredient
is a wrong brand.

Not judged yet: stirring speed and reversals, which pick a garnish is on, and the order of
the steps.
"""

from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import get_args

from bar_cadenza.domain.catalogue import Balance, Catalogue, RecipeDefinition, Strength, Technique
from bar_cadenza.domain.encounter import Drink, Order, Outcome, PreparationEvent
from bar_cadenza.systems import progression
from bar_cadenza.systems.requests import Scoring, judge
from bar_cadenza.systems.shaking import drink_style

MIXING = (Technique.SHAKE, Technique.STIR, Technique.BLEND)
POURED = (Technique.MEASURE, Technique.TRANSFER)
MIXED_IN = ("shaker", "mixing_glass", "blender")  # what stays in these never reaches the guest
UNFINISHED = ("missing", "not_mixed", "missing_piece", "not_muddled")
SERVED_UP = ("none", "mixing_only", "blended")  # no ice put in the glass


@dataclass(frozen=True)
class Finding:
    """A reason points were lost, or the drink is unfinished. `kind` names its message
    (locale key eval.<kind>); `values` fill it: IDs (ingredient, garnish, glass, want,
    recipe, ordered, vessel, flavor; spirits and flavors are tuples) and numbers (ml,
    target, seconds, need, share). `events` are the evidence."""

    part: str  # "craft" or "fit"
    kind: str
    points: int
    values: dict = field(default_factory=dict)
    events: tuple[str, ...] = ()


@dataclass(frozen=True)
class Evaluation:
    craft: int  # 0-100
    fit: int  # 0-100
    outcome: Outcome
    findings: tuple[Finding, ...]


def mixed_ms(drink: Drink | None, technique: Technique | None = None) -> int:
    """How long the drink was shaken, stirred and blended (actually shaking or going round,
    or the switch held), or only `technique`."""
    events = drink.events if drink else ()
    return sum(
        e.shake.active_ms if e.shake else e.stir.active_ms if e.stir else e.end_ms - e.start_ms
        for e in events
        if e.action in MIXING and technique in (None, e.action)
    )


def targets(recipe: RecipeDefinition) -> dict[str, int]:
    """µl per ingredient the house recipe takes (what the recipe card shows: never what the
    guest asked, D054)."""
    return {i.ingredient_id: i.volume_ul for i in recipe.ingredients}


def evaluate(
    catalogue: Catalogue,
    recipe: RecipeDefinition,
    drink: Drink,
    order: Order,
    level: int | None = None,
) -> Evaluation:
    """Judge the served `drink`, made as `recipe`, for `order`, at the player's `level`
    (None: no shake style asked)."""
    b = catalogue.balance
    s = judge(catalogue, recipe, drink, order)  # what the guest asked (T033B)
    found = (*_craft(b, s, drink), *_shaken(catalogue, s.recipe, drink, level))
    craft = [f for f in found if f.points or f.kind in UNFINISHED]
    ignored = [Finding("fit", kind, b.ignored_request, v) for kind, v in s.ignored]
    fit = [f for f in (*_fit(catalogue, b, recipe, drink, order), *ignored) if f.points]
    craft_score = max(0, 100 - sum(f.points for f in craft))
    fit_score = max(0, 100 - sum(f.points for f in fit))
    if any(f.kind in UNFINISHED for f in craft):
        outcome = Outcome.UNFINISHED
    elif fit_score < b.pass_mark:
        outcome = Outcome.POOR_FIT
    elif craft_score < b.pass_mark:
        outcome = Outcome.POORLY_MADE
    else:
        outcome = Outcome.PLEASED
    return Evaluation(craft_score, fit_score, outcome, (*craft, *fit))


def _craft(b: Balance, s: Scoring, drink: Drink) -> Iterator[Finding]:
    """Against the scoring recipe: an amount asked for as a range is met anywhere in it,
    and missed from its nearer edge; a miss of what was asked costs at most `asked_max`."""
    recipe, added, want, changed = s.recipe, drink.additions, s.targets, s.asked
    events = _evidence(drink)

    def poured(iid: str) -> tuple[str, ...]:
        return events(lambda e: e.action in POURED and e.ingredient_id == iid)

    for iid, target in want.items():  # each ingredient against its target
        got = added.get(iid, 0)
        least, most = s.ranges.get(iid, (target, target))
        edge = min(max(got, least), most)  # the nearer end of what was asked
        values = {"ingredient": iid, "target": _ml(edge), "ml": _ml(abs(got - edge))}
        if not got:
            yield Finding("craft", "missing", b.missing, values | {"target": _ml(target)})
            continue
        beyond = abs(got - edge) - max(edge * b.volume_tolerance, b.volume_tolerance_ul)
        cap = b.asked_max if iid in changed else b.off_target_max
        cost = _capped(b.off_target_per_percent * 100 * beyond / edge, cap)
        kind = ("over" if got > edge else "under") + ("_asked" if iid in changed else "")
        yield Finding("craft", kind, cost, values, poured(iid))
    named = recipe.brands()  # poured from another bottle than the one its line names (D052)
    for iid, bottle in named.items():
        other = events(
            lambda e, i=iid, k=bottle: (
                e.action is Technique.MEASURE
                and e.ingredient_id == i
                and e.item_id not in (None, k)
            )
        )
        if other:
            yield Finding("craft", "wrong_brand", b.wrong_brand, {"bottle": bottle}, other)
    for iid, got in added.items():  # anything else that went in
        if iid not in want:
            kind = "left_out" if iid in changed else "extra"  # asked to leave it out
            cost = _capped(
                b.extra_per_ml * got / 1000, b.asked_max if iid in changed else b.extra_max
            )
            yield Finding("craft", kind, cost, {"ingredient": iid, "ml": _ml(got)}, poured(iid))

    spilled = sum(drink.spills.values())
    cost = _capped(b.spill_per_ml * (spilled - b.spill_grace_ul) / 1000, b.spill_max)
    yield Finding("craft", "spilled", cost, {"ml": _ml(spilled)}, events(lambda e: e.spilled_ul))
    for vessel in MIXED_IN:
        left = _left_in(drink, vessel)
        cost = _capped(b.left_per_ml * (left - b.left_grace_ul) / 1000, b.left_max)
        yield Finding("craft", "left_behind", cost, {"vessel": vessel, "ml": _ml(left)})

    yield from _pieces(b, recipe, drink, events)

    # how it was mixed
    mixes = events(lambda e: e.action in MIXING)
    shaken = events(lambda e: e.action is Technique.SHAKE)
    blended = events(lambda e: e.action is Technique.BLEND)
    wants = next((t for t in MIXING if t in recipe.steps), None)
    if shaken and wants is not Technique.SHAKE:
        yield Finding("craft", "shaken_instead", b.wrong_method, {}, shaken)
    elif blended and wants is not Technique.BLEND:
        yield Finding("craft", "blended_instead", b.wrong_method, {}, blended)
    elif mixes and not shaken and wants is Technique.SHAKE:
        yield Finding("craft", "stirred_instead", b.wrong_method, {}, mixes)
    elif mixes and not blended and wants is Technique.BLEND:
        yield Finding("craft", "not_blended", b.wrong_method, {}, mixes)
    if wants and (ms := mixed_ms(drink)) < b.min_mix_ms:
        values = {"seconds": round(ms / 1000, 1), "need": round(b.min_mix_ms / 1000, 1)}
        yield Finding("craft", "not_mixed", 0, values, mixes)
    elif wants and not drink.dilution_ul:
        yield Finding("craft", "no_ice", b.no_ice, {}, mixes)
    elif wants:
        tops = {i.ingredient_id for i in recipe.ingredients if i.top}  # never mixed (T039)
        mixed = sum(ul for iid, ul in added.items() if iid not in tops)
        share = drink.dilution_ul / max(mixed, 1)
        least = {
            Technique.SHAKE: b.min_dilution_shaken,
            Technique.STIR: b.min_dilution_stirred,
            Technique.BLEND: b.min_dilution_blended,
        }[wants]
        if share < least:
            yield Finding("craft", "under_diluted", b.under_diluted, {"share": round(share * 100)})

    # the glass: ice, the glass itself, the garnish
    iced = events(lambda e: e.action is Technique.ADD_ICE and e.vessel_id == drink.glass_id)
    if iced and recipe.ice in SERVED_UP:
        yield Finding("craft", "ice_served_up", b.ice_served_up, {}, iced)
    elif not iced and recipe.ice in ("cubes", "crushed"):
        yield Finding("craft", "no_ice_in_glass", b.no_ice_in_glass)
    if drink.glass_id != recipe.glass_id and not s.any_glass:  # asked on the rocks or up
        values = {"glass": drink.glass_id, "want": recipe.glass_id}
        yield Finding("craft", "wrong_glass", b.wrong_glass, values)
    if recipe.garnish_id and recipe.garnish_id not in drink.garnishes:
        yield Finding("craft", "missing_garnish", b.missing_garnish, {"garnish": recipe.garnish_id})
    for garnish in dict.fromkeys(drink.garnishes):  # up to 3 pieces of one (D054)
        if garnish != recipe.garnish_id:
            on = events(lambda e, g=garnish: e.action is Technique.GARNISH and e.ingredient_id == g)
            yield Finding("craft", "wrong_garnish", b.wrong_garnish, {"garnish": garnish}, on)


def _shaken(
    catalogue: Catalogue, recipe: RecipeDefinition, drink: Drink, level: int | None
) -> Iterator[Finding]:
    """How it was shaken, once shaken enough (T032): each part of the style the recipe asks
    at `level` that the shake missed, at the band's cost, all at most the band's most."""
    p = catalogue.progression
    asked = progression.shake_style(p, recipe, level) if p and level else {}
    shook = drink_style(drink.events)
    if not asked or shook is None or mixed_ms(drink) < catalogue.balance.min_mix_ms:
        return
    pattern, levels, strength = shook
    band = progression.band(p, level)
    cost, budget = getattr(p.shake_cost, band), getattr(p.shake_cost_max, band)
    order = get_args(Strength)
    missed = []
    if "strength" in asked and order.index(strength) < order.index(asked["strength"]):
        missed.append(("shake_strength", {"shaken": strength, "style": asked["strength"]}))
    if "pattern" in asked and pattern not in asked["pattern"]:
        missed.append(("shake_pattern", {"shaken": pattern, "style": asked["pattern"]}))
    if "levels" in asked and levels < asked["levels"]:
        missed.append(("shake_levels", {"n": max(levels, 1), "need": asked["levels"]}))
    shaken = tuple(e.event_id for e in drink.events if e.shake)
    for kind, values in missed:
        points = min(cost, budget)
        budget -= points
        yield Finding("craft", kind, points, values, shaken)


def _pieces(b: Balance, recipe: RecipeDefinition, drink: Drink, events) -> Iterator[Finding]:
    """The garnish pieces dropped into the drink (T017C): each the recipe muddles, as many
    as it says, pressed enough and not too much; and any it does not call for."""
    dropped = Counter(drink.dropped)

    def into(g: str) -> tuple[str, ...]:
        return events(lambda e: e.action is Technique.DROP and e.ingredient_id == g)

    for g, want in recipe.muddled.items():
        got = dropped.get(g, 0)
        values = {"garnish": g, "n": got, "need": want}
        if not got:
            yield Finding("craft", "missing_piece", 0, values)
        elif got != want:
            cost = _capped(b.piece_off * abs(got - want), b.extra_max)
            yield Finding("craft", "pieces_off", cost, values, into(g))
    for g, got in dropped.items():
        if g not in recipe.muddled:
            cost = _capped(b.piece_off * got, b.extra_max)
            yield Finding("craft", "extra_piece", cost, {"garnish": g, "n": got}, into(g))
    if not recipe.muddled:
        return
    presses = sum(e.presses or 0 for e in drink.events if e.action is Technique.MUDDLE)
    muddles = events(lambda e: e.action is Technique.MUDDLE)
    if presses < b.min_muddle_presses:
        values = {"n": presses, "need": b.min_muddle_presses}
        yield Finding("craft", "not_muddled", 0, values, muddles)
    elif presses > b.max_muddle_presses:
        yield Finding("craft", "over_muddled", b.over_muddled, {"n": presses}, muddles)


def _fit(
    catalogue: Catalogue, b: Balance, recipe: RecipeDefinition, drink: Drink, order: Order
) -> Iterator[Finding]:
    """Only what the guest revealed (order.revealed) and what they ordered."""
    said, added, events = order.revealed, drink.additions, _evidence(drink)
    if order.kind == "named" and recipe.recipe_id != order.recipe_id:
        values = {"recipe": recipe.recipe_id, "ordered": order.recipe_id}
        yield Finding("fit", "wrong_recipe", b.wrong_recipe, values)
    for iid in said.avoid:
        if iid in added or iid in drink.garnishes or iid in drink.dropped:
            used = events(lambda e, i=iid: e.ingredient_id == i)
            yield Finding("fit", "avoided", b.avoided, {"ingredient": iid}, used)
    if order.kind == "named":
        return  # the guest chose the drink; only what they said to avoid counts
    # The drink's flavours: the recipe's, and those of anything else in it to taste (pieces
    # dropped in that it does not muddle too, T017C).
    noticed = {iid for iid, ul in added.items() if ul >= b.noticeable_ul}
    from_extras: dict[str, list[str]] = {}
    pieces = set(drink.dropped) - recipe.muddled.keys()
    for iid in [*sorted(noticed - targets(recipe).keys()), *sorted(pieces)]:
        for tag in catalogue.ingredients[iid].flavor_tags:
            from_extras.setdefault(tag, []).append(iid)
    flavors = {*recipe.flavor_tags, *from_extras}
    for tag in said.dislikes:
        if tag in flavors:
            extras = from_extras.get(tag, ())
            put = (*POURED, Technique.DROP)
            used = events(lambda e, x=extras: e.action in put and e.ingredient_id in x)
            yield Finding("fit", "disliked", b.disliked, {"flavor": tag}, used)
    if said.favorite_spirits and not noticed & set(said.favorite_spirits):
        values = {"spirits": said.favorite_spirits}
        yield Finding("fit", "missing_spirit", b.missing_spirit, values)
    if said.likes and not flavors & set(said.likes):
        yield Finding("fit", "no_liked_flavor", b.no_liked_flavor, {"flavors": said.likes})


def _evidence(drink: Drink) -> Callable[[Callable[[PreparationEvent], object]], tuple[str, ...]]:
    """The IDs of the drink's events that pass a test."""
    return lambda test: tuple(e.event_id for e in drink.events if test(e))


def _left_in(drink: Drink, vessel: str) -> int:
    """µl of liquid still in `vessel`: what landed in it and melted there, less what was
    strained out of it."""
    left = 0
    for e in drink.events:
        if e.action in POURED and e.vessel_id == vessel:
            left += e.amount_ul
        elif e.action in MIXING and (e.vessel_id or "shaker") == vessel:  # a shake's is the shaker
            left += e.dilution_ul or 0
        elif e.action is Technique.STRAIN and e.source_id == vessel:
            left -= e.amount_ul + (e.spilled_ul or 0)
    return left


def _capped(points: float, most: float) -> int:
    return round(min(max(points, 0), most))


def _ml(ul: int) -> float:
    return round(ul / 1000, 1)
