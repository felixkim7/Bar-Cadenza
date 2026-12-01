"""The UI's fonts (T017B round 4): Latin text, accents included, in a Latin font, and Korean
in NanumGothic (it has no accented Latin letters: é, è, í and ç draw blank). Each piece of
text is split into runs by which font draws each character and drawn on one baseline."""

import unicodedata
from itertools import groupby
from pathlib import Path

import pygame

KOREAN = "assets/fonts/NanumGothic-Regular.ttf"
LATIN = "assets/fonts/Jost-Regular.ttf"  # optional until the user adds it (D023)


class MixedFont:
    """`latin` for what it draws, `korean` for the rest (Hangul and what `latin` lacks), as
    one font: the parts of pygame.font.Font the UI uses (render, size, get_linesize,
    get_height)."""

    def __init__(self, latin: pygame.font.Font, korean: pygame.font.Font) -> None:
        self.latin, self.korean = latin, korean
        self._ascent = max(latin.get_ascent(), korean.get_ascent())
        self._height = self._ascent + max(-latin.get_descent(), -korean.get_descent())
        self._linesize = max(latin.get_linesize(), korean.get_linesize(), self._height)
        self._which: dict[str, pygame.font.Font] = {}

    def _font(self, char: str) -> pygame.font.Font:
        if char not in self._which:
            hangul = unicodedata.name(char, "").startswith("HANGUL")
            (metrics,) = self.latin.metrics(char)
            drawn = metrics is not None and (char.isspace() or metrics[:4] != (0, 0, 0, 0))
            self._which[char] = self.latin if drawn and not hangul else self.korean
        return self._which[char]

    def _runs(self, text: str) -> list[tuple[pygame.font.Font, str]]:
        return [(font, "".join(chars)) for font, chars in groupby(text, self._font)]

    def size(self, text: str) -> tuple[int, int]:
        return sum(font.size(run)[0] for font, run in self._runs(text)), self._height

    def render(self, text: str, antialias: bool, color, background=None) -> pygame.Surface:
        surface = pygame.Surface(self.size(text), pygame.SRCALPHA)
        if background is not None:
            surface.fill(background)
        x = 0
        for font, run in self._runs(text):
            surface.blit(font.render(run, antialias, color), (x, self._ascent - font.get_ascent()))
            x += font.size(run)[0]
        return surface

    def get_linesize(self) -> int:
        return self._linesize

    def get_height(self) -> int:
        return self._height


def load_font(root: Path, size: int):
    """The UI font at `size`: Korean and Latin mixed once the Latin font is in, else
    NanumGothic alone."""
    korean = pygame.font.Font(root / KOREAN, size)
    if not (root / LATIN).is_file():
        return korean
    return MixedFont(pygame.font.Font(root / LATIN, size), korean)
