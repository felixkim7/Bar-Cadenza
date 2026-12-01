"""The recipe book (T018): the catalogue's recipes found by name or ingredient, in English and
Korean at once, filtered by method, base spirit, flavor and what can be made now; and why a
recipe can't be pinned to the card yet. No pygame.

Search ignores case, accents, spaces and punctuation. Hangul is matched letter by letter, so
a syllable still being typed matches (네그 while 넥 is on screen), and a query of initial
consonants alone matches names by their syllables' initials (ㄴㄱㄹㄴ: 네그로니)."""

import unicodedata

from bar_cadenza.domain.catalogue import Catalogue
from bar_cadenza.systems.visit import LEVEL

CHO = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"  # each syllable's initial consonant, in order
JONG = "ㄱㄲㄳㄴㄵㄶㄷㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅄㅅㅆㅇㅈㅊㅋㅌㅍㅎ"  # its final, from 1
FIRST, LAST = 0xAC00, 0xD7A3  # 가, 힣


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


class RecipeBook:
    def __init__(self, catalogue: Catalogue, language: str, level: int = LEVEL) -> None:
        self.catalogue, self.language, self.level = catalogue, language, level
        self.recipes = catalogue.recipes
        stocked = {b.ingredient_id for b in catalogue.bottles.values()}
        stocked |= {i for i, d in catalogue.ingredients.items() if d.category == "garnish"}
        self.stocked = stocked  # the tray holds the garnishes no jar does
        self._texts: dict[str, list[tuple[str, str]]] = {}
        for rid, recipe in self.recipes.items():  # its names, its ingredients' and garnish's
            ids = [i.ingredient_id for i in recipe.ingredients] + [recipe.garnish_id]
            names = [recipe.name] + [catalogue.ingredients[i].name for i in ids if i]
            texts = [text for name in names for text in (name.en, name.ko)]
            self._texts[rid] = [(fold(text), initials(text)) for text in texts]

    def name(self, rid: str) -> str:
        return getattr(self.recipes[rid].name, self.language)

    def spirits(self, rid: str | None = None) -> list[str]:
        """The base spirits (spirit ingredients) of a recipe, or of all of them in order."""
        rids = [rid] if rid else list(self.recipes)
        found = [i.ingredient_id for r in rids for i in self.recipes[r].ingredients]
        return list(dict.fromkeys(i for i in found if self._category(i) == "spirit"))

    def _category(self, iid: str) -> str:
        return self.catalogue.ingredients[iid].category

    def locked(self, rid: str) -> int | None:
        """The level that unlocks it, if not reached yet."""
        level = self.recipes[rid].unlock_level
        return level if level > self.level else None

    def missing(self, rid: str) -> list[str]:
        """Its ingredients no bottle at the bar pours (and no garnish tray holds)."""
        recipe = self.recipes[rid]
        ids = [i.ingredient_id for i in recipe.ingredients] + [recipe.garnish_id]
        return [i for i in ids if i and i not in self.stocked]

    def makeable(self, rid: str) -> bool:
        """Unlocked, with everything it needs at the bar (each glass is in the fridge)."""
        return self.locked(rid) is None and not self.missing(rid)

    def search(
        self,
        query: str = "",
        methods=frozenset(),
        spirits=frozenset(),
        flavors=frozenset(),
        makeable: bool = False,
    ) -> list[str]:
        """Recipe IDs: each word of `query` found in one of its names; any of each filter
        group's choices, every group chosen from. Unlocked first, then by name."""
        terms = query.split()
        found = [
            rid
            for rid, recipe in self.recipes.items()
            if all(any(matches(t, *text) for text in self._texts[rid]) for t in terms)
            and (not methods or recipe.method in methods)
            and (not spirits or set(self.spirits(rid)) & set(spirits))
            and (not flavors or set(recipe.flavor_tags) & set(flavors))
            and (not makeable or self.makeable(rid))
        ]
        return sorted(found, key=lambda rid: (self.locked(rid) is not None, self.name(rid)))
