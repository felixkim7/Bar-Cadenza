"""Context assembly (T024, AI_DESIGN "Context assembly"): a bounded, immutable snapshot of a
visit for the guest's next reply, with recipe candidates chosen in code from what the
bartender can make now, never the whole catalogue. It reads the visit and changes nothing.
Scores, money and other guests' conversations are never in it. No pygame, no network.
"""

from collections.abc import Collection
from typing import get_args

from bar_cadenza.ai.dialogue import (
    Candidate,
    DialogueContext,
    DrinkSnapshot,
    GuestFact,
    Profile,
    Turn,
)
from bar_cadenza.domain.catalogue import Catalogue, Expression, Fact, Preferences, RecipeDefinition
from bar_cadenza.systems.recipe_book import fold
from bar_cadenza.systems.visit import Visit

RECENT_TURNS = 12  # lines of this visit sent; earlier visits come as memory (T027)
MAX_TURN = 500  # characters kept of one line
MAX_CANDIDATES = 8


def mentions(text: str, name: str) -> bool:
    """Whether `text` names `name`, ignoring case, accents, spaces and punctuation."""
    return fold(name) in fold(text)


def candidate_recipes(
    catalogue: Catalogue,
    available: Collection[str],
    tastes: Preferences,
    said: str = "",
    named: str | None = None,
    k: int = MAX_CANDIDATES,
) -> list[RecipeDefinition]:
    """Up to `k` of the `available` recipes (unlocked: locked ones never leave code), best
    first: the one the guest named, those the bartender's last message names (either
    language), then by the guest's tastes. A recipe with something the guest avoids is left
    out. A plain filter and score; embeddings only if measured quality needs them."""
    avoid = set(tastes.avoid)

    def used(r: RecipeDefinition) -> set[str]:
        return {i.ingredient_id for i in r.ingredients} | set(r.muddled)

    def rank(r: RecipeDefinition) -> tuple:
        flavors = set(r.flavor_tags)
        taste = (
            2 * len(flavors & set(tastes.likes))
            + 3 * len(used(r) & set(tastes.favorite_spirits))
            - 3 * len(flavors & set(tastes.dislikes))
        )
        said_it = any(mentions(said, n) for n in (r.name.en, r.name.ko))
        return (r.recipe_id != named, not said_it, -taste, r.recipe_id)

    pool = [catalogue.recipes[rid] for rid in available]
    return sorted((r for r in pool if not used(r) & avoid), key=rank)[:k]


def build_context(visit: Visit, now_ns: int) -> DialogueContext:
    """The guest's view of the visit at `now_ns`, in the save's language."""
    lang, catalogue, guest = visit.language, visit.catalogue, visit.guest

    def text(localized) -> str:
        return getattr(localized, lang)

    def facts(found: tuple[Fact, ...]) -> tuple[GuestFact, ...]:
        told = set(visit.facts)
        return tuple(
            GuestFact(fact_id=f.fact_id, text=text(f.text), told=f.fact_id in told) for f in found
        )

    said = next((line.text for line in reversed(visit.lines) if line.speaker == "you"), "")
    recipes = candidate_recipes(
        catalogue, visit.available, guest.preferences, said, visit.order.recipe_id
    )
    drink = visit.drink
    if visit.served:
        stage = "served"
    else:
        stage = "in_progress" if drink else "not_started"
    poured = drink.additions if drink else {}
    return DialogueContext(
        language=lang,
        guest=Profile(
            character_id=guest.character_id,
            name=text(guest.name),
            age_years=guest.age_years,
            appearance=guest.appearance,
            personality=guest.personality,
            voice=guest.voice,
            stable_facts=facts(guest.stable_facts),
            tastes=guest.preferences,
        ),
        private_facts=facts(guest.private_facts),
        told_tastes=visit.order.revealed,
        order=text(catalogue.recipes[visit.order.recipe_id].name)
        if visit.order.recipe_id
        else None,
        recent_turns=tuple(
            Turn(
                speaker="bartender" if line.speaker == "you" else "guest", text=line.text[:MAX_TURN]
            )
            for line in visit.lines[-RECENT_TURNS:]
        ),
        candidate_recipes=tuple(
            Candidate(
                recipe_id=r.recipe_id,
                name=text(r.name),
                ingredients=tuple(
                    text(catalogue.ingredients[i.ingredient_id].name) for i in r.ingredients
                ),
                flavors=r.flavor_tags,
            )
            for r in recipes
        ),
        drink=DrinkSnapshot(
            stage=stage,
            poured_ml={
                text(catalogue.ingredients[i].name): round(ul / 1000) for i, ul in poured.items()
            },
            outcome=visit.outcome,
            share_left=visit.drink_left(now_ns),
        ),
        allowed_expression_ids=get_args(Expression),
        phase=visit.encounter.phase,
        bartender_busy=visit.busy,
    )
