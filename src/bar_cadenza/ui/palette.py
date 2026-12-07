"""The five approved palette colors (docs/ART_DIRECTION.md), and the recipe book's palette, the
user's (D032), which since D058 dresses the whole interface: buttons, panels, the typing field,
labels. Add colors only after approval. The flavor tags' colors stay in ui/recipe_book.py."""

from pygame import Color as C

CHAMPAGNE = (234, 206, 170)  # #EACEAA recipe pages, handwritten orders; main UI text
HONEY_GARLIC = (133, 67, 30)  # #85431E walnut counter, shelves; borders
WHISKEY_SOUR = (211, 152, 88)  # #D39858 lamp glow, selected tools; focus/selection
BURNT_COFFEE = (52, 21, 15)  # #34150F booth upholstery, menu panels; panels/buttons
BALSAMICO = (21, 12, 12)  # #150C0C deep shadows, printed lettering; background

# The recipe book's palette (the user's, 2026-12-02, D032; the whole interface's since D058).
WALNUT = C("#39251F")  # the frame, the recipe list; buttons, panels' frames, labels
PARCHMENT = C("#E9D7B9")  # the page; menus' section headers; the conversation and recipe card
COGNAC = C("#A86635")  # the chosen recipe, an open dropdown, a checked box, Pin to card
LIGHT_WALNUT = C("#604334")  # a recipe under the pointer; Clear; a button under the pointer
BRASS = C("#BD9556")  # borders and ornaments
INK = C("#30231C")  # text
MUTED = C("#816D59")  # secondary text
IVORY = C("#F5E8D1")  # text on dark; dropdowns, their menus, the search box, the typing field
DARK_PARCHMENT = C("#DBC3A0")  # ingredient rows' shading, an option under the pointer
OLIVE = C("#62694C")  # makeable
WARM_GREY = C("#A99B8A")  # locked recipes
GOLD = C("#D8B477")  # the pinned recipe; a lit border
DARK_BRASS = C("#967047")  # checkbox borders
WHITE = C("#FFFFFF")  # checkmarks
