"""T017B round 4: the UI font draws Latin text, accents included, in a Latin font and
Korean in NanumGothic, which has no accented Latin letters."""

import pygame

from bar_cadenza.app.paths import resource_root
from bar_cadenza.ui.fonts import KOREAN, MixedFont, load_font

WHITE = (255, 255, 255)


def test_latin_and_korean_each_in_a_font_that_draws_them():
    pygame.font.init()
    korean = pygame.font.Font(resource_root() / KOREAN, 22)
    latin = pygame.font.Font(None, 22)  # pygame's own, standing in for the Latin font
    font = MixedFont(latin, korean)
    assert korean.render("é", True, WHITE).get_bounding_rect().w == 0  # drawn blank
    assert font.render("é", True, WHITE).get_bounding_rect().w > 0
    text = "Peach purée 복숭아 퓌레"  # four runs: spaces are the Latin font's
    runs = [(latin, "Peach purée "), (korean, "복숭아"), (latin, " "), (korean, "퓌레")]
    assert font.size(text)[0] == sum(f.size(run)[0] for f, run in runs)
    assert font.render(text, True, WHITE).get_size() == font.size(text)
    assert font.render("", True, WHITE).get_width() == 0
    game = load_font(resource_root(), 22)  # the game's: the user's Jost with NanumGothic
    assert isinstance(game, MixedFont) and game.render("é", True, WHITE).get_bounding_rect().w
