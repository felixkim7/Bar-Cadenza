"""The recipe book (T018): the catalogue's recipes found by name or ingredient, in English and
Korean at once, filtered by method, base spirit, other ingredients, flavor, strength and what
can be made now; and why a recipe can't be pinned to the card yet. No pygame.

Search ignores case, accents, spaces and punctuation. Hangul is matched letter by letter, so
a syllable still being typed matches (네그 while 넥 is on screen), and a query of initial
consonants alone matches names by their syllables' initials (ㄴㄱㄹㄴ: 네그로니).

Given what is left in stock (T031), a recipe there is too little of to make as written is not
makeable now (`short`); given the player's progress (T032), one the level has not opened is
locked, and the stock of items it has not opened does not count."""

import unicodedata
from collections.abc import Callable, Collection, Mapping
from typing import get_args

from bar_cadenza.domain.catalogue import Catalogue, Flavor, Method, RecipeDefinition
from bar_cadenza.systems import economy
from bar_cadenza.systems.ice import FULL
from bar_cadenza.systems.progression import Progress

CHO = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"  # each syllable's initial consonant, in order
JONG = "ㄱㄲㄳㄴㄵㄶㄷㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅄㅅㅆㅇㅈㅊㅋㅌㅍㅎ"  # its final, from 1
FIRST, LAST = 0xAC00, 0xD7A3  # 가, 힣
GROUPS = ("method", "base", "ingredient", "flavor", "strength")  # the filters, in order
# Strength from the drink's alcohol by volume as served (D032): light below LIGHT_BELOW,
# strong from STRONG_FROM, medium between. ponytail: provisional, like the dilution it uses.
STRENGTHS = ("strong", "medium", "light")
LIGHT_BELOW, STRONG_FROM = 0.15, 0.22


def fold(text: str) -> str:
    """`text` as searched: no case, accents, spaces or punctuation; Hangul in letters."""
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if c.isalnum())


def initials(text: str) -> str:
    """Each Hangul syllable's initial consonant (네그로니: ㄴㄱㄹㄴ), other letters as they are."""
    return "".join(
        CHO[(ord(c) - FIRST) // 588] if FIRST <= ord(c) <= LAST else c for c in text if c.isalnum()
    )


def _typed(term: str) -> list[str]:
    """`term`, and if its last syllable has a final consonant, that consonant as the next
    syllable's start, which is how the IME shows it until the next vowel (넥: 네ㄱ)."""
    final = (ord(term[-1]) - FIRST) % 28 if FIRST <= ord(term[-1]) <= LAST else 0
    if not final:
        return [term]
    return [term, term[:-1] + chr(ord(term[-1]) - final) + JONG[final - 1]]


def matches(term: str, folded: str, initial: str) -> bool:
    """Whether `term` is found in a text, given that text folded and its initials."""
    if any(fold(t) in folded for t in _typed(term)):
        return True
    return all(c in CHO for c in term) and term in initial


def _used(recipe: RecipeDefinition) -> list[str]:
    """What goes into a recipe: its ingredients, then the pieces it muddles (T017C)."""
    return [i.ingredient_id for i in recipe.ingredients] + list(recipe.muddled)


class RecipeBook:
    def __init__(
        self,
        catalogue: Catalogue,
        language: str,
        progress: Progress | None = None,
        left: Callable[[str], int] | None = None,
    ) -> None:
        """`progress`: what is open at the player's level (T032), None for everything; it may
        change (the level cheat). `left`: what is left in stock of an inventory item (T031,
        D048), None for no limits."""
        self.catalogue, self.language, self.progress = catalogue, language, progress
        self._stock = left
        self.left = None if left is None else self._left
        self.recipes = catalogue.recipes
        stocked = {b.ingredient_id for b in catalogue.bottles.values()}
        stocked |= {i for i, d in catalogue.ingredients.items() if d.category == "garnish"}
        self.stocked = stocked  # the tray holds the garnishes no jar does
        self._texts: dict[str, list[tuple[str, str]]] = {}
        for rid, recipe in self.recipes.items():  # its names, its ingredients' and garnish's
            ids = [*_used(recipe), recipe.garnish_id]
            names = [recipe.name] + [catalogue.ingredients[i].name for i in ids if i]
            texts = [text for name in names for text in (name.en, name.ko)]
            self._texts[rid] = [(fold(text), initials(text)) for text in texts]
        self.facets = {rid: self._facets(recipe) for rid, recipe in self.recipes.items()}

    def _facets(self, recipe: RecipeDefinition) -> dict[str, set[str]]:
        """What each filter finds a recipe by: its base spirits (spirit ingredients), its
        other ingredients and garnish, its flavors (the tags strong and light are its
        strength's), and its strength. Muddled pieces are ingredients (T017C)."""
        ids = {*_used(recipe), recipe.garnish_id} - {None}
        base = {i for i in ids if self.catalogue.ingredients[i].category == "spirit"}
        return {
            "method": {recipe.method.value},
            "base": base,
            "ingredient": ids - base,
            "flavor": set(recipe.flavor_tags) - set(STRENGTHS),
            "strength": {self.strength(recipe.recipe_id)},
        }

    def abv(self, rid: str) -> float:
        """Alcohol by volume as served: what goes in, with the water its ice melts in as it
        is shaken, stirred or blended (systems/ice.py at its full share; built and not
        stirred, or without ice, none)."""
        recipe = self.recipes[rid]
        poured = sum(i.volume_ul for i in recipe.ingredients)
        mixed = sum(i.volume_ul for i in recipe.ingredients if not i.top)  # with the ice (T039)
        alcohol = sum(
            i.volume_ul * self.catalogue.ingredients[i.ingredient_id].abv_fraction
            for i in recipe.ingredients
        )
        water = 0.0
        if recipe.ice != "none":
            water = next((FULL[s][0] for s in recipe.steps if s in FULL), 0.0)
        return alcohol / (poured + mixed * water)

    def strength(self, rid: str) -> str:
        abv = self.abv(rid)
        return "light" if abv < LIGHT_BELOW else "strong" if abv >= STRONG_FROM else "medium"

    def options(self, group: str) -> list[str]:
        """What a filter can be set to: every method and strength; the base spirits,
        ingredients and flavors the recipes have (ingredients in catalogue order)."""
        if group == "method":
            return [m.value for m in Method]
        if group == "strength":
            return list(STRENGTHS)
        found = set().union(*(f[group] for f in self.facets.values()))
        every = get_args(Flavor) if group == "flavor" else self.catalogue.ingredients
        return [v for v in every if v in found]

    def kind(self, iid: str) -> str:
        """An ingredient's section in the Ingredients filter: alcohol, garnish or other."""
        item = self.catalogue.ingredients[iid]
        if item.category == "garnish":
            return "garnish"
        return "alcohol" if item.abv_fraction > 0 else "other"

    def name(self, rid: str) -> str:
        return getattr(self.recipes[rid].name, self.language)

    def _left(self, item: str) -> int:
        """What is left of an item; none of one the level has not opened (T032)."""
        open_ = self.progress is None or self.progress.item(item)
        return self._stock(item) if open_ else 0

    def locked(self, rid: str) -> int | None:
        """The level that opens it, if not reached yet (T032)."""
        if self.progress is None or self.progress.recipe(rid):
            return None
        return self.progress.unlocks.recipes[rid]

    def missing(self, rid: str) -> list[str]:
        """Its ingredients no bottle at the bar pours (and no garnish tray holds)."""
        recipe = self.recipes[rid]
        ids = [*_used(recipe), recipe.garnish_id]
        return [i for i in ids if i and i not in self.stocked]

    def short(self, rid: str) -> list[str]:
        """What there is too little of in stock to make it as written (T031), all of each
        ingredient's bottles counted (D048)."""
        return economy.short(self.catalogue, self.recipes[rid], self.left) if self.left else []

    def makeable(self, rid: str) -> bool:
        """Unlocked, with everything it needs at the bar (each glass is in the fridge) and
        enough of it in stock."""
        return self.locked(rid) is None and not self.missing(rid) and not self.short(rid)

    def search(
        self,
        query: str = "",
        filters: Mapping[str, Collection[str]] | None = None,
        makeable: bool = False,
    ) -> list[str]:
        """Recipe IDs: each word of `query` found in one of its names; any of each filter
        group's choices (filters: group -> values), every group chosen from. Unlocked first,
        then by name."""
        terms = query.split()
        chosen = {g: set(v) for g, v in (filters or {}).items() if v}
        found = [
            rid
            for rid in self.recipes
            if all(any(matches(t, *text) for text in self._texts[rid]) for t in terms)
            and all(self.facets[rid][g] & v for g, v in chosen.items())
            and (not makeable or self.makeable(rid))
        ]
        return sorted(found, key=lambda rid: (self.locked(rid) is not None, self.name(rid)))
