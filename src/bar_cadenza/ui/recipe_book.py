"""The recipe book's page (T018, D032), code-drawn in the user's walnut-and-cognac palette over
the stage, under the status plates' first two rows: a walnut frame with a brass-ornamented
title band; three tabs, the recipes, the guest journal (T023, ui/journal.py) and the stock
(T031, ui/stock.py, sharing the search box); a search box, Makeable now, Clear and close; five
filter dropdowns (method, base
spirit, other ingredients, flavor, strength), each a menu of checkboxes drawn over whatever
is under it; the recipes found on a walnut list; the chosen one's details on a parchment card
(names in both languages, method, glass, ice, flavors, ingredients and numbered steps;
scrolled with the wheel or Page Up/Down) over its Pin to card button, or why it can't be
pinned. The bar and the pre-shift screen (scenes/shell.py) route the input; nothing here
pauses."""

import math
from collections.abc import Callable
from typing import get_args

import pygame

from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.catalogue import Strength
from bar_cadenza.systems.economy import name as item_name
from bar_cadenza.systems.progression import shake_style
from bar_cadenza.systems.recipe_book import GROUPS, RecipeBook
from bar_cadenza.ui.fonts import load_font
from bar_cadenza.ui.text_input import TextField, draw_field, wrap_spans

C = pygame.Color
# The recipe book's palette (the user's, 2026-12-02, D032).
WALNUT = C("#39251F")  # the frame, the recipe list
PARCHMENT = C("#E9D7B9")  # the page; menus' section headers
COGNAC = C("#A86635")  # the chosen recipe, an open dropdown, a checked box, Pin to card
LIGHT_WALNUT = C("#604334")  # a recipe under the pointer; Clear
BRASS = C("#BD9556")  # borders and ornaments
INK = C("#30231C")  # text
MUTED = C("#816D59")  # secondary text
IVORY = C("#F5E8D1")  # text on dark; dropdowns, their menus, the search box
DARK_PARCHMENT = C("#DBC3A0")  # ingredient rows' shading, an option under the pointer
OLIVE = C("#62694C")  # makeable
WARM_GREY = C("#A99B8A")  # locked recipes
GOLD = C("#D8B477")  # the pinned recipe
DARK_BRASS = C("#967047")  # checkbox borders
WHITE = C("#FFFFFF")  # checkmarks
TAGS = {  # flavor: (background, text); others in dark parchment and ink
    "sweet": (C("#E4C38C"), C("#79501F")),
    "sour": (C("#DDD9A2"), C("#5C5B27")),
    "bitter": (C("#C9AD8D"), C("#65432C")),
    "dry": (C("#CBD1D2"), C("#3F5059")),
    "citrus": (C("#E9D39A"), C("#76581D")),
    "fruity": (C("#DBB3A0"), C("#803E30")),
    "herbal": (C("#C5CDAA"), C("#465536")),
    "floral": (C("#D8C1CC"), C("#704C60")),
    "spicy": (C("#D5AA8C"), C("#823F28")),
    "strong": (C("#CDA5A0"), C("#74372F")),
    "light": (C("#D9D2C4"), C("#625C50")),
    "refreshing": (C("#C0D0C5"), C("#395D50")),
}

BOOK = pygame.Rect(364, 86, 688, 510)  # the stage's (x 356..1060), clear of the typing field
FRAME, BAND = 8, 44  # the walnut frame, and its title band at the top
PAGE = pygame.Rect(BOOK.x + FRAME, BOOK.y + BAND, BOOK.w - 2 * FRAME, BOOK.h - BAND - FRAME)
INSET, GAP = 12, 8
LEFT, RIGHT = PAGE.x + INSET, PAGE.right - INSET
CONTROLS = pygame.Rect(LEFT, PAGE.y + 26, RIGHT - LEFT, 34)  # under the subtitle
DROPS = pygame.Rect(LEFT, CONTROLS.bottom + GAP, RIGHT - LEFT, 42)
RULE_Y = DROPS.bottom + GAP
LIST_W = 254
LISTS = pygame.Rect(LEFT, RULE_Y + GAP, LIST_W, PAGE.bottom - 10 - RULE_Y - GAP)
ROWS = pygame.Rect(LISTS.x + 6, LISTS.y + 40, LISTS.w - 12, LISTS.h - 46)  # under its head
DETAILS = pygame.Rect(LISTS.right + 12, LISTS.y, RIGHT - LISTS.right - 12, LISTS.h)
CARD = DETAILS.inflate(-24, -20)  # the details' text
PIN = pygame.Rect(CARD.x, CARD.bottom - 34, CARD.w, 34)
ROW_H, MENU_ROW = 32, 30
TAG_W = 46  # a list row's tag from its right: a padlock and "Lv N" (19 px and the text)
NAME_W = ROWS.w - 6 - 8 - TAG_W - 4  # a recipe's name in the list, beside its tag
SCROLL = 40  # px per wheel notch
TITLES = {
    "method": "book.method",
    "base": "book.base",
    "ingredient": "book.ingredients",
    "flavor": "book.flavor",
    "strength": "book.strength",
}
SECTIONS = ("alcohol", "other", "garnish")  # the Ingredients menu's
TABS = ("recipes", "guests", "stock")


class BookView:
    def __init__(
        self, app, book: RecipeBook, live: Callable = lambda: None, shop: bool = False
    ) -> None:
        """`live`: the visit under way's record, if any, for the journal (T023); `shop`: stock
        can be bought on the Stock tab (T031), which shows what `book.left` says is left."""
        # (they draw with this module's helpers)
        from bar_cadenza.ui.journal import JournalPage
        from bar_cadenza.ui.stock import StockPage

        self.app, self.book = app, book
        self.f = {size: load_font(resource_root(), size) for size in (15, 17, 19, 26, 30)}
        self.f[22] = app.small_font
        self.tab = "recipes"  # or "guests", "stock"
        self.journal = JournalPage(app, self.f, live)
        left = book.left or (lambda iid: app.stock.get(iid, 0))
        self.stock = StockPage(app, self.f, left, shop)
        self.field = TextField(max_chars=40, send_blocked=True)  # Enter never sends
        self.picked: dict[str, set[str]] = {g: set() for g in GROUPS}
        self.makeable = False
        self.menu: str | None = None  # the dropdown open
        self.selected: str | None = None
        self.list_scroll = self.detail_scroll = 0
        self.menu_scroll = self._menu_most = 0  # the open menu's, when it is too tall (T017C)
        self._detail_h = 0  # the details' height in view, as last drawn
        self._key: tuple | None = None
        self._found: list[str] = []

    # --- what is found ---
    def query(self) -> str:
        """The search as on screen, the syllable being composed included."""
        f = self.field
        return f.text[: f.cursor] + f.composition + f.text[f.cursor :]

    def found(self) -> list[str]:
        """The recipes found; a new search scrolls to the top and keeps the one chosen if
        it is still found, else chooses the first."""
        key = (self.query(), self.makeable, *(frozenset(self.picked[g]) for g in GROUPS))
        if key != self._key:
            self._key, self.list_scroll = key, 0
            self._found = self.book.search(self.query(), self.picked, self.makeable)
            if self.selected not in self._found:
                self.select(self._found[0] if self._found else None)
            self._in_view()
        return self._found

    def refresh(self) -> None:
        """The stock changed: what is makeable is found again (T031)."""
        self._key = None

    def select(self, rid: str | None) -> None:
        if rid != self.selected:
            self.selected, self.detail_scroll = rid, 0

    def show(self, rid: str | None) -> None:
        """Opened: the card's recipe chosen, if nothing is yet and it is found."""
        if self.selected is None and rid in self.found():
            self.select(rid)
            self._in_view()

    # --- input ---
    def press(self, what: str) -> None:
        """A press on a dropdown (opens or closes its menu), a menu's option or Select all
        (the menu stays open), Makeable now, Clear or a recipe in the list. Any other press
        closes the menu open."""
        kind, _, rest = what.partition(":")
        if kind == "tab":
            self.tab, self.menu = rest, None
        elif kind == "journal":
            self.journal.press(rest)
        elif kind == "stock":
            self.stock.press(rest)
            self.refresh()
        elif kind == "drop":
            self.menu = None if self.menu == rest else rest
            self.menu_scroll = 0
        elif kind == "opt":
            group, _, value = rest.partition(":")
            self.picked[group] ^= {value}
        elif kind == "all":
            every = set(self.book.options(rest))
            self.picked[rest] = set() if self.picked[rest] >= every else every
        elif kind != "menu":
            self.menu = None
            if kind == "makeable":
                self.makeable = not self.makeable
            elif kind == "clear":
                self.field.text, self.field.cursor, self.field.composition = "", 0, ""
                self.picked, self.makeable = {g: set() for g in GROUPS}, False
            elif kind == "row":
                self.select(rest)

    def move(self, way: int) -> None:
        """↑ (-1) or ↓ (1): the recipe above or below in the list."""
        if self.tab == "guests":
            return self.journal.move(way)
        if self.tab == "stock":
            return self.stock.scroll_by(-way)
        found = self.found()
        if found:
            i = found.index(self.selected) + way if self.selected in found else 0
            self.select(found[max(0, min(i, len(found) - 1))])
            self._in_view()

    def scroll(self, pos, notches: int) -> None:
        """The wheel over the list scrolls it, over an open menu the menu (clamped as laid
        out), anywhere else in the book the details."""
        if self.tab == "guests":
            return self.journal.scroll(pos, notches)
        if self.tab == "stock":
            return self.stock.scroll_by(notches)
        menu = self._menu()
        if menu and menu[0].collidepoint(pos):
            self.menu_scroll = max(0, self.menu_scroll - notches * SCROLL)
            return
        if LISTS.collidepoint(pos):
            self.list_scroll = max(0, self.list_scroll - notches * SCROLL)
        else:
            self.detail_scroll = max(0, self.detail_scroll - notches * SCROLL)

    def page(self, way: int) -> None:
        """Page Up (-1) or Page Down (1) through the details."""
        if self.tab == "guests":
            return self.journal.page(way)
        if self.tab == "stock":
            return self.stock.page(way)
        step = max(self._detail_h - self.f[19].get_linesize(), SCROLL)
        self.detail_scroll = max(0, self.detail_scroll + way * step)

    def _in_view(self) -> None:
        """Scroll the list so the chosen recipe shows."""
        if self.selected in self._found:
            top = self._found.index(self.selected) * ROW_H
            self.list_scroll = min(max(self.list_scroll, top + ROW_H - ROWS.h), top)

    # --- layout ---
    def _label(self, group: str, value: str) -> str:
        if group in ("base", "ingredient"):
            return getattr(self.app.catalogue.ingredients[value].name, self.app.session.language)
        prefix = {"method": "book.method.", "flavor": "flavor.", "strength": "book.strength."}
        return self.app.t(prefix[group] + value)

    def _value(self, group: str) -> str:
        """A dropdown's choice: All, the one chosen, or how many."""
        chosen = [v for v in self.book.options(group) if v in self.picked[group]]
        if len(chosen) == 1:
            return self._label(group, chosen[0])
        t = self.app.t
        return t("book.selected", count=len(chosen)) if chosen else t("book.all")

    def _layout(self) -> dict[str, pygame.Rect]:
        """What is pressed outside the menus: the tabs, close, the controls, the dropdowns and
        Pin to card; on the Guests tab only the tabs and close."""
        t, h = self.app.t, CONTROLS.h
        spots = {"close": pygame.Rect(RIGHT - h, CONTROLS.y, h, h)}
        for tab, (_, at) in self._tabs().items():
            spots[f"tab:{tab}"] = pygame.Rect(at.x - 8, PAGE.y + 1, at.w + 16, 25)
        if self.tab == "guests":
            return spots
        x = RIGHT - h
        if self.tab == "stock":  # the search, and Restock before a shift (T031)
            if self.stock.shop:
                w = self.f[17].size(self.stock.restock_label())[0] + 28
                x -= GAP + w
                spots["stock:restock"] = pygame.Rect(x, CONTROLS.y, w, h)
            spots["search"] = pygame.Rect(LEFT, CONTROLS.y, x - GAP - LEFT, h)
            return spots
        for name in ("clear", "makeable"):  # each with its icon
            w = self.f[17].size(t(f"book.{name}"))[0] + 48
            x -= GAP + w
            spots[name] = pygame.Rect(x, CONTROLS.y, w, h)
        spots["search"] = pygame.Rect(LEFT, CONTROLS.y, x - GAP - LEFT, h)
        w = (DROPS.w - GAP * (len(GROUPS) - 1)) / len(GROUPS)
        for i, group in enumerate(GROUPS):
            left, right = round(LEFT + i * (w + GAP)), round(LEFT + i * (w + GAP) + w)
            spots[f"drop:{group}"] = pygame.Rect(left, DROPS.y, right - left, DROPS.h)
        spots["pin"] = PIN
        return spots

    def _menu_font(self, group: str):
        """A menu's font: smaller if three columns of its options would not fit in the book."""
        longest = max(
            (self._label(group, v) for v in self.book.options(group)),
            key=lambda label: self.f[17].size(label)[0],
        )
        return fitting(self.f, (17, 15), longest, (RIGHT - LEFT - 8) // 3 - 48)

    def _menu(self) -> tuple[pygame.Rect, list[tuple[str | None, str, pygame.Rect, str]]] | None:
        """The open dropdown's menu under it, in as many columns (up to 3) as it needs to fit
        in the book, scrolled by the wheel if even that is too tall (T017C): its rect and
        (hold name, label, rect, style) for Select all, each section's header (no hold) and
        each option, column by column, as scrolled."""
        group = self.menu
        if group is None:
            return None
        t, font = self.app.t, self._menu_font(group)
        head = self._layout()[f"drop:{group}"]
        options = self.book.options(group)
        sections: list[tuple[str | None, list[str]]] = [(None, options)]
        if group == "ingredient":
            sections = [
                (t(f"book.section.{k}"), [o for o in options if self.book.kind(o) == k])
                for k in SECTIONS
            ]
            sections = [(title, opts) for title, opts in sections if opts]
        col_w = max(font.size(self._label(group, v))[0] for v in options) + 48
        top = head.bottom + 4
        room = BOOK.bottom - FRAME - 4 - top

        def height(cols: int) -> int:
            rows = sum(bool(title) + math.ceil(len(opts) / cols) for title, opts in sections)
            return (1 + rows) * MENU_ROW + 8

        cols = 1 if len(options) <= 6 else 2
        while height(cols) > room and cols < 3:
            cols += 1
        w = max(head.w, cols * col_w + 8, font.size(t("book.select_all"))[0] + 56)
        rect = pygame.Rect(min(head.x, RIGHT - w), top, w, min(height(cols), room))
        self._menu_most = height(cols) - rect.h
        self.menu_scroll = min(self.menu_scroll, self._menu_most)
        x, y = rect.x + 4, rect.y + 4 - self.menu_scroll
        everything = pygame.Rect(x, y, w - 8, MENU_ROW)
        items = [(f"all:{group}", t("book.select_all"), everything, "all")]
        y += MENU_ROW
        for title, opts in sections:
            if title:
                items.append((None, title, pygame.Rect(x, y, w - 8, MENU_ROW), "section"))
                y += MENU_ROW
            rows = math.ceil(len(opts) / cols)
            for i, value in enumerate(opts):
                at = pygame.Rect(x + i // rows * col_w, y + i % rows * MENU_ROW, col_w, MENU_ROW)
                items.append((f"opt:{group}:{value}", self._label(group, value), at, "option"))
            y += rows * MENU_ROW
        return rect, items

    def holds(self) -> dict[str, pygame.Rect]:
        """Press targets, each "book:<name>": the open menu's first (it is over the rest),
        then the controls, the list's rows as far as they are in view, and Pin to card."""
        if self.tab == "guests":
            return {f"book:{k}": r for k, r in self._layout().items()} | self.journal.holds()
        if self.tab == "stock":
            spots = {f"book:{k}": r for k, r in self._layout().items()}
            return spots | self.stock.holds(self.query())
        holds = {}
        if menu := self._menu():
            rect, items = menu
            inside = rect.inflate(-2, -2)  # scrolled: what is in view
            holds |= {
                f"book:{key}": at.clip(inside)
                for key, _, at, _ in items
                if key and at.colliderect(inside)
            }
            holds["book:menu"] = rect  # the rest of it: nothing under it is pressed
        holds |= {f"book:{k}": r for k, r in self._layout().items()}
        for i, rid in enumerate(self.found()):
            row = pygame.Rect(ROWS.x, ROWS.y + i * ROW_H - self.list_scroll, ROWS.w, ROW_H)
            if row.colliderect(ROWS):
                holds[f"book:row:{rid}"] = row.clip(ROWS)
        return holds

    # --- the details ---
    def details(self, rid: str, width: int) -> list[tuple[int, Callable]]:
        """A recipe's details as (height, draw at (screen, x, y)) blocks, `width` wide."""
        app, t, f, catalogue = self.app, self.app.t, self.f, self.app.catalogue
        lang = app.session.language
        recipe = self.book.recipes[rid]

        def called(definition) -> str:
            return getattr(definition.name, lang)

        blocks: list[tuple[int, Callable]] = []

        def text(font, color, line: str, indent: int = 0, number: str = "") -> None:
            for i, row in enumerate(_rows(font, line, width - indent)):
                lead = number if i == 0 else ""

                def draw(screen, x, y, row=row, lead=lead):
                    if lead:
                        screen.blit(font.render(lead, True, COGNAC), (x, y))
                    screen.blit(font.render(row, True, color), (x + indent, y))

                blocks.append((font.get_linesize(), draw))

        def heading(title: str) -> None:
            def draw(screen, x, y):
                label = f[19].render(title, True, INK)
                screen.blit(label, (x, y + 6))
                mid, start = y + 6 + label.get_height() // 2, x + label.get_width() + 10
                pygame.draw.line(screen, BRASS, (start, mid), (x + width, mid))

            blocks.append((f[19].get_linesize() + 10, draw))

        glass = called(catalogue.glasses[recipe.glass_id])
        garnish = called(catalogue.ingredients[recipe.garnish_id]) if recipe.garnish_id else ""
        names = [  # a line that names its bottle: the bottle's (D052)
            getattr(item_name(catalogue, i.bottle_id or i.ingredient_id), lang)
            for i in recipe.ingredients
        ]
        mixed_in = {
            "shake": t("bar.prop_shaker"),
            "stir": t("bar.prop_mixing_glass"),
            "blend": t("bar.prop_blender"),
        }
        muddled = [(called(catalogue.ingredients[g]), n) for g, n in recipe.muddled.items()]
        values = {
            "vessel": mixed_in.get(recipe.method, glass),
            "glass": glass,
            "garnish": garnish,
            "ingredients": ", ".join(n for i, n in zip(recipe.ingredients, names) if not i.top),
            "topped": ", ".join(n for i, n in zip(recipe.ingredients, names) if i.top),
            "muddled": ", ".join(name for name, _ in muddled),
        }
        text(f[30], INK, called(recipe))
        text(f[19], MUTED, getattr(recipe.name, "ko" if lang == "en" else "en"))
        level = self.book.locked(rid)
        if level:
            badge = (DARK_PARCHMENT, MUTED, t("book.level", level=level), "lock")
        elif self.book.missing(rid):
            badge = (DARK_PARCHMENT, MUTED, t("book.badge_missing"), None)
        elif self.book.short(rid):  # T031
            badge = (DARK_PARCHMENT, MUTED, t("book.badge_short"), None)
        else:
            badge = (OLIVE, IVORY, t("book.badge_makeable"), "check")
        blocks.append((34, lambda screen, x, y: _badge(screen, f[15], (x, y + 6), *badge)))
        blocks.append((10, lambda screen, x, y: _rule(screen, x, x + width, y + 4)))
        how = [t(f"bar.method.{recipe.method}"), glass, t(f"book.ice.{recipe.ice}")]
        text(f[19], INK, " · ".join(how))
        progress = self.book.progress  # how the level asks it to be shaken (T032)
        if progress and (asked := shake_style(catalogue.progression, recipe, progress.level)):
            text(f[19], INK, shake_text(t, asked))
        flavors = [tag for tag in recipe.flavor_tags if tag not in ("strong", "light")]
        tags = [(TAGS.get(tag, (DARK_PARCHMENT, INK)), t(f"flavor.{tag}")) for tag in flavors]
        strength = self.book.strength(rid)  # last, with its alcohol by volume as served
        label = f"{t(f'book.strength.{strength}')} · {self.book.abv(rid) * 100:.0f}%"
        tags.append((TAGS.get(strength, (DARK_PARCHMENT, INK)), label))
        for row in _chip_rows(f[15], tags, width):
            blocks.append((30, lambda screen, x, y, row=row: _chips(screen, f[15], x, y + 4, row)))
        heading(t("book.ingredients"))
        rows = [(name, f"{i.volume_ul / 1000:g} ml") for i, name in zip(recipe.ingredients, names)]
        rows += [(name, t("book.muddled_row", n=n)) for name, n in muddled]  # T017C
        if garnish:
            rows.append((garnish, t("book.garnish_row")))
        for i, (name, amount) in enumerate(rows):

            def draw(screen, x, y, name=name, amount=amount, shade=i % 2 == 0):
                if shade:
                    pygame.draw.rect(screen, DARK_PARCHMENT, (x, y, width, 28), border_radius=3)
                right = f[19].render(amount, True, INK)
                screen.blit(right, right.get_rect(midright=(x + width - 8, y + 14)))
                room = width - right.get_width() - 24
                left = f[19].render(_fit(f[19], name, room), True, INK)
                screen.blit(left, left.get_rect(midleft=(x + 8, y + 14)))

            blocks.append((28, draw))
        heading(t("book.steps"))
        indent = f[19].size("9. ")[0]
        for i, step in enumerate(recipe.steps, 1):
            if step == "strain" and recipe.method == "blend":  # poured out, no strainer
                step = "pour_out"
            if step == "add_ice" and "add_ice" in recipe.steps[: i - 1]:  # the glass's own (T039)
                values["vessel"] = glass
            text(f[19], INK, t(f"book.step.{step}", **values), indent, f"{i}.")
        return blocks

    # --- drawing ---
    def draw(
        self,
        screen: pygame.Surface,
        focused: bool,
        why_not: Callable[[str], str | None],
        pinned: str | None,
    ) -> pygame.Rect:
        """The page; `focused` when typing goes to its search, `why_not` a recipe can't be
        pinned (None if it can), `pinned` the card's recipe. Returns the search's caret."""
        t, f, mouse = self.app.t, self.f, pygame.mouse.get_pos()
        spots = self._layout()
        self._draw_frame(screen, mouse)
        close = spots["close"]
        _plate(screen, close, WALNUT, close.collidepoint(mouse))
        _cross(screen, close.inflate(-20, -20), IVORY)
        if self.tab == "guests":
            self.journal.draw(screen, mouse)
            return pygame.Rect(close.topleft, (0, 0))
        if self.tab == "stock":
            caret = self._draw_search(screen, spots["search"], focused, mouse, "stock.search")
            self.stock.draw(screen, mouse, self.query(), spots.get("stock:restock"))
            return caret
        found = self.found()
        caret = self._draw_search(screen, spots["search"], focused, mouse)
        _toggle(screen, f[17], spots["makeable"], t("book.makeable"), self.makeable, mouse)
        clear = spots["clear"]
        _plate(screen, clear, LIGHT_WALNUT, clear.collidepoint(mouse))
        label = f[17].render(t("book.clear"), True, IVORY)
        screen.blit(label, label.get_rect(midleft=(clear.x + 34, clear.centery)))
        _refresh(screen, (clear.x + 19, clear.centery), IVORY)
        for group in GROUPS:
            self._draw_drop(screen, group, spots[f"drop:{group}"], mouse)
        _rule(screen, LEFT, RIGHT, RULE_Y)
        self._draw_list(screen, found, pinned, mouse)
        self._draw_details(screen, why_not, pinned, mouse)
        self._draw_menu(screen, mouse)  # over everything under it
        return caret

    def _tabs(self, mouse=None) -> dict[str, tuple[pygame.Surface, pygame.Rect]]:
        """The page's top row: the tabs centered, a diamond between each two, the open one in
        ink."""
        surfaces = {}
        for tab in TABS:
            label = self.app.t(f"book.tab.{tab}")
            surfaces[tab] = label, _spaced(self.f[15], label, INK if tab == self.tab else MUTED, 3)
        x = (
            PAGE.centerx
            - (sum(s.get_width() for _, s in surfaces.values()) + 36 * (len(TABS) - 1)) // 2
        )
        tabs = {}
        for tab, (label, surface) in surfaces.items():
            at = surface.get_rect(midleft=(x, PAGE.y + 14))
            if tab != self.tab and mouse is not None and at.inflate(16, 6).collidepoint(mouse):
                surface = _spaced(self.f[15], label, LIGHT_WALNUT, 3)
            tabs[tab] = surface, at
            x = at.right + 36
        return tabs

    def _draw_frame(self, screen, mouse=None) -> None:
        """The walnut frame, its band's title between brass ornaments, the parchment page
        and its tabs."""
        pygame.draw.rect(screen, WALNUT, BOOK, border_radius=8)
        pygame.draw.rect(screen, BRASS, BOOK.inflate(-6, -6), 1, border_radius=6)
        title = _spaced(self.f[26], self.app.t("app.title").upper(), IVORY, 5)
        at = title.get_rect(center=(BOOK.centerx, BOOK.y + BAND // 2 + 2))
        screen.blit(title, at)
        y = at.centery
        for side in (-1, 1):  # a line to a diamond each side, and a double corner bracket
            near = at.left - 22 if side < 0 else at.right + 22
            corner = BOOK.x + 16 if side < 0 else BOOK.right - 16
            pygame.draw.line(screen, BRASS, (corner - 10 * side, y), (near + 6 * side, y))
            _diamond(screen, (near, y), 5)
            for k in (0, 5):
                x, top = corner - k * side, BOOK.y + 10 + k
                corner_lines = [(x, top + 22 - k), (x, top), (x - 40 * side, top)]
                pygame.draw.lines(screen, BRASS, False, corner_lines)
        pygame.draw.rect(screen, PARCHMENT, PAGE)
        pygame.draw.rect(screen, BRASS, PAGE, 1)
        for tab, (surface, at) in self._tabs(mouse).items():
            screen.blit(surface, at)
            if tab == self.tab:
                pygame.draw.line(
                    screen, COGNAC, (at.x, at.bottom + 1), (at.right, at.bottom + 1), 2
                )
        ats = [at for _, at in self._tabs().values()]
        for before, after in zip(ats, ats[1:], strict=False):  # between each two
            _diamond(screen, ((before.right + after.left) // 2, PAGE.y + 14), 4)

    def _draw_search(self, screen, rect, focused, mouse, hint="book.search_hint") -> pygame.Rect:
        font = self.f[19]
        pygame.draw.rect(screen, IVORY, rect, border_radius=4)
        lit = focused or rect.collidepoint(mouse)
        pygame.draw.rect(screen, COGNAC if focused else BRASS, rect, 2 if lit else 1, 4)
        _magnifier(screen, (rect.x + 16, rect.centery), MUTED)
        pad = (rect.h - font.get_linesize()) // 2
        typed = pygame.Rect(rect.x + 32 - pad, rect.y, rect.w - 36 + pad, rect.h)
        if not self.query():
            hint = font.render(self.app.t(hint), True, MUTED)
            screen.blit(hint, hint.get_rect(midleft=(rect.x + 32, rect.centery)))
        screen.set_clip(rect.inflate(-4, -4))
        caret = draw_field(screen, font, self.field, typed, INK, pad, focused)
        screen.set_clip(None)
        return caret

    def _draw_drop(self, screen, group, rect, mouse) -> None:
        """A dropdown: its name over its choice, a chevron; cognac while open."""
        f, t = self.f, self.app.t
        open_, chosen = self.menu == group, bool(self.picked[group])
        lit = rect.collidepoint(mouse)
        pygame.draw.rect(screen, COGNAC if open_ else IVORY, rect, border_radius=4)
        border = COGNAC if chosen and not open_ else DARK_BRASS if lit else BRASS
        pygame.draw.rect(screen, border, rect, 2 if chosen or lit else 1, border_radius=4)
        room = rect.w - 10 - 24
        name = f[15].render(_fit(f[15], t(TITLES[group]), room), True, IVORY if open_ else INK)
        screen.blit(name, (rect.x + 10, rect.y + 3))
        color = IVORY if open_ else COGNAC if chosen else MUTED
        value = f[17].render(_fit(f[17], self._value(group), room), True, color)
        screen.blit(value, (rect.x + 10, rect.bottom - 3 - value.get_height()))
        _chevron(screen, (rect.right - 13, rect.centery), open_, IVORY if open_ else INK)

    def _draw_menu(self, screen, mouse) -> None:
        menu = self._menu()
        if menu is None:
            return
        rect, items = menu
        group = self.menu
        font = self._menu_font(group)
        shadow = pygame.Surface(rect.size, pygame.SRCALPHA)
        shadow.fill((*WALNUT[:3], 90))
        screen.blit(shadow, rect.move(3, 4))
        pygame.draw.rect(screen, IVORY, rect, border_radius=4)
        pygame.draw.rect(screen, BRASS, rect, 1, border_radius=4)
        every = set(self.book.options(group))
        screen.set_clip(rect.inflate(-2, -2))
        for key, label, at, style in items:
            if style in ("all", "section"):
                pygame.draw.rect(screen, PARCHMENT, at, border_radius=3)
            elif at.collidepoint(mouse):
                pygame.draw.rect(screen, DARK_PARCHMENT, at, border_radius=3)
            if style == "section":
                text = self.f[15].render(label, True, MUTED)
                screen.blit(text, text.get_rect(midleft=(at.x + 10, at.centery)))
                continue
            value = key.rpartition(":")[2]
            on = every <= self.picked[group] if style == "all" else value in self.picked[group]
            _checkbox(screen, (at.x + 10, at.centery - 8), on)
            text = font.render(label, True, INK)
            screen.blit(text, text.get_rect(midleft=(at.x + 34, at.centery)))
            if style == "all":
                bottom = at.bottom - 1
                pygame.draw.line(screen, BRASS, (at.x, bottom), (at.right - 1, bottom))
        screen.set_clip(None)
        _thumb(screen, rect.inflate(-2, -4), self.menu_scroll, self._menu_most, BRASS)

    def _draw_list(self, screen, found, pinned, mouse) -> None:
        t, f = self.app.t, self.f
        pygame.draw.rect(screen, WALNUT, LISTS, border_radius=4)
        pygame.draw.rect(screen, BRASS, LISTS.inflate(-6, -6), 1, border_radius=3)
        head = pygame.Rect(LISTS.x + 12, LISTS.y + 8, LISTS.w - 24, 24)
        title = f[17].render(t("book.cocktails"), True, BRASS)
        screen.blit(title, title.get_rect(midleft=head.midleft))
        count = t("book.count", shown=len(found), total=len(self.book.recipes))
        count = f[17].render(count, True, GOLD)
        screen.blit(count, count.get_rect(midright=head.midright))
        pygame.draw.line(screen, BRASS, (head.x, head.bottom + 3), (head.right, head.bottom + 3))
        most = max(0, len(found) * ROW_H - ROWS.h)
        self.list_scroll = min(self.list_scroll, most)
        screen.set_clip(ROWS)
        for i, rid in enumerate(found):
            row = pygame.Rect(ROWS.x, ROWS.y + i * ROW_H - self.list_scroll, ROWS.w - 6, ROW_H)
            level = self.book.locked(rid)
            color = WARM_GREY if level else IVORY
            if rid == self.selected:
                pygame.draw.rect(screen, COGNAC, row, border_radius=3)
                pygame.draw.rect(screen, GOLD, (row.x, row.y, 3, row.h))
                color = IVORY
            elif row.collidepoint(mouse):
                pygame.draw.rect(screen, LIGHT_WALNUT, row, border_radius=3)
            if level:
                tag = f[15].render(t("book.level", level=level), True, color)
                at = tag.get_rect(midright=(row.right - 6, row.centery))
                screen.blit(tag, at)
                _padlock(screen, (at.left - 8, row.centery), color)
            elif rid == pinned:
                _bookmark(screen, (row.right - 16, row.centery), GOLD)
            name = self.book.name(rid)
            font = fitting(f, (22, 19, 17, 15), name, NAME_W)
            name = font.render(_fit(font, name, NAME_W), True, color)
            screen.blit(name, name.get_rect(midleft=(row.x + 8, row.centery)))
        screen.set_clip(None)
        if not found:
            screen.blit(f[17].render(t("book.none"), True, IVORY), (ROWS.x + 8, ROWS.y + 4))
        _thumb(screen, ROWS, self.list_scroll, most, BRASS)

    def _draw_details(self, screen, why_not, pinned, mouse) -> None:
        f, rid = self.f, self.selected
        pygame.draw.rect(screen, BRASS, DETAILS, 1, border_radius=4)
        pygame.draw.rect(screen, BRASS, DETAILS.inflate(-6, -6), 1, border_radius=3)
        if rid is None:
            return
        reason = why_not(rid)
        below = [] if reason is None else _rows(f[17], reason, CARD.w)
        line = f[17].get_linesize()
        view = pygame.Rect(CARD.x, CARD.y, CARD.w, PIN.y - 6 - len(below) * line - CARD.y)
        self._detail_h = view.h
        blocks = self.details(rid, view.w - 10)
        most = max(0, sum(h for h, _ in blocks) - view.h)
        self.detail_scroll = min(self.detail_scroll, most)
        screen.set_clip(view)
        y = view.y - self.detail_scroll
        for h, draw in blocks:
            if y + h > view.y and y < view.bottom:
                draw(screen, view.x, y)
            y += h
        screen.set_clip(None)
        _thumb(screen, view.move(6, 0), self.detail_scroll, most, BRASS)
        for i, row in enumerate(below):
            screen.blit(f[17].render(row, True, MUTED), (PIN.x, view.bottom + 2 + i * line))
        label = self.app.t("book.pinned_button" if rid == pinned else "book.pin")
        if reason is None:
            _plate(screen, PIN, COGNAC, PIN.collidepoint(mouse))
            color = IVORY
        else:  # can't: flat and dim
            pygame.draw.rect(screen, DARK_PARCHMENT, PIN, border_radius=4)
            pygame.draw.rect(screen, BRASS, PIN, 1, border_radius=4)
            color = MUTED
        text = f[19].render(label, True, color)
        screen.blit(text, text.get_rect(center=PIN.center))


# --- drawing helpers (code-drawn UI: shapes and text, no art) ---
def shake_part(t, value) -> str:
    """A part of a shake style (T032), named: patterns (several: one of them), or a
    strength (any but the strongest: that or harder)."""
    if isinstance(value, tuple):
        return " / ".join(t(f"bar.shake.{v}") for v in value)
    name = t(f"bar.shake.{value}")
    return name if value == get_args(Strength)[-1] else t("bar.shake.at_least", style=name)


def shake_text(t, asked: dict) -> str:
    """The shake style a recipe asks at the level (progression.shake_style), as the recipe
    card and the book show it; empty if it asks none."""
    parts = [shake_part(t, asked[k]) for k in ("strength", "pattern") if k in asked]
    if "levels" in asked:
        parts.append(t("bar.shake.levels", n=asked["levels"]))
    return t("bar.shake_asked", style=" · ".join(parts)) if parts else ""


def _rows(font, text: str, width: int) -> list[str]:
    return [text[a:b] for a, b in wrap_spans(text, width, lambda s: font.size(s)[0])]


def fitting(fonts, sizes: tuple[int, ...], text: str, width: int):
    """The first of `fonts` at `sizes` that shows `text` whole in `width`, else the last."""
    return next((fonts[s] for s in sizes if fonts[s].size(text)[0] <= width), fonts[sizes[-1]])


def _fit(font, text: str, width: int) -> str:
    """`text`, cut short with … if wider than `width`."""
    if font.size(text)[0] <= width:
        return text
    while text and font.size(text + "…")[0] > width:
        text = text[:-1]
    return text.rstrip() + "…"


def _spaced(font, text: str, color, spacing: int) -> pygame.Surface:
    """`text` with `spacing` px between its letters."""
    letters = [font.render(c, True, color) for c in text]
    w = sum(s.get_width() for s in letters) + spacing * max(len(letters) - 1, 0)
    out = pygame.Surface((max(w, 1), font.get_height()), pygame.SRCALPHA)
    x = 0
    for s in letters:
        out.blit(s, (x, 0))
        x += s.get_width() + spacing
    return out


def _rule(screen, left: int, right: int, y: int) -> None:
    pygame.draw.line(screen, BRASS, (left, y), (right, y))


def _plate(screen, rect, fill, lit: bool) -> None:
    """A dark button; its border brighter under the pointer."""
    pygame.draw.rect(screen, fill, rect, border_radius=4)
    pygame.draw.rect(screen, GOLD if lit else BRASS, rect, 2 if lit else 1, border_radius=4)


def _toggle(screen, font, rect, label: str, on: bool, mouse) -> None:
    """Makeable now: olive with its box checked when on, ivory when off."""
    lit = rect.collidepoint(mouse)
    pygame.draw.rect(screen, OLIVE if on else IVORY, rect, border_radius=4)
    border = GOLD if lit and on else DARK_BRASS if lit else BRASS
    pygame.draw.rect(screen, border, rect, 2 if lit else 1, border_radius=4)
    _checkbox(screen, (rect.x + 12, rect.centery - 8), on, OLIVE, IVORY if on else DARK_BRASS)
    text = font.render(label, True, IVORY if on else INK)
    screen.blit(text, text.get_rect(midleft=(rect.x + 36, rect.centery)))


def _checkbox(screen, at, on: bool, fill=COGNAC, border=DARK_BRASS) -> None:
    box = pygame.Rect(at, (16, 16))
    if on:
        pygame.draw.rect(screen, fill, box, border_radius=3)
        tick = [(box.x + 3, box.y + 8), (box.x + 7, box.y + 12), (box.x + 13, box.y + 4)]
        pygame.draw.lines(screen, WHITE, False, tick, 2)
        if fill != COGNAC:  # on a ground its own color, its border shows it
            pygame.draw.rect(screen, border, box, 2, border_radius=3)
    else:
        pygame.draw.rect(screen, border, box, 2, border_radius=3)


def _badge(screen, font, at, fill, color, label: str, icon: str | None) -> None:
    text = font.render(label, True, color)
    rect = pygame.Rect(at, (text.get_width() + 20 + (16 if icon else 0), 24))
    pygame.draw.rect(screen, fill, rect, border_radius=4)
    x, y = rect.x + 10, rect.centery
    if icon == "check":
        pygame.draw.lines(screen, color, False, [(x, y), (x + 4, y + 4), (x + 10, y - 4)], 2)
    elif icon == "lock":
        _padlock(screen, (x + 5, y), color)
    screen.blit(text, text.get_rect(midleft=(x + (16 if icon else 0), y)))


def _chip_rows(font, chips, width: int) -> list[list]:
    """Flavor chips wrapped into rows `width` wide."""
    rows, row, x = [], [], 0
    for colors, label in chips:
        w = font.size(label)[0] + 20
        if row and x + w > width:
            rows.append(row)
            row, x = [], 0
        row.append((colors, label, w))
        x += w + 6
    return rows + [row] if row else rows


def _chips(screen, font, x: int, y: int, row) -> None:
    for (fill, color), label, w in row:
        rect = pygame.Rect(x, y, w, 24)
        pygame.draw.rect(screen, fill, rect, border_radius=4)
        text = font.render(label, True, color)
        screen.blit(text, text.get_rect(center=rect.center))
        x += w + 6


def _thumb(screen, area: pygame.Rect, scroll: int, most: int, color) -> None:
    """A thin bar at `area`'s right showing where it is scrolled to, if it scrolls."""
    if most:
        thumb = max(16, area.h * area.h // (area.h + most))
        y = area.y + (area.h - thumb) * scroll // most
        pygame.draw.rect(screen, color, (area.right - 4, y, 3, thumb), border_radius=2)


def _chevron(screen, center, up: bool, color) -> None:
    x, y = center
    d = -1 if up else 1
    points = [(x - 6, y - 3 * d), (x, y + 3 * d), (x + 6, y - 3 * d)]
    pygame.draw.lines(screen, color, False, points, 2)


def _cross(screen, rect, color) -> None:
    pygame.draw.line(screen, color, rect.topleft, rect.bottomright, 2)
    pygame.draw.line(screen, color, rect.bottomleft, rect.topright, 2)


def _diamond(screen, center, r: int) -> None:
    x, y = center
    pygame.draw.polygon(screen, BRASS, [(x - r, y), (x, y - r), (x + r, y), (x, y + r)], 1)


def _magnifier(screen, center, color) -> None:
    x, y = center
    pygame.draw.circle(screen, color, (x - 2, y - 2), 6, 2)
    pygame.draw.line(screen, color, (x + 2, y + 2), (x + 7, y + 7), 2)


def _refresh(screen, center, color) -> None:
    """↺: an open circle with its arrowhead."""
    x, y = center
    pygame.draw.arc(screen, color, (x - 7, y - 7, 14, 14), 0.6, 2 * math.pi - 0.2, 2)
    pygame.draw.polygon(screen, color, [(x + 7, y - 8), (x + 8, y - 1), (x + 2, y - 3)])


def _padlock(screen, center, color) -> None:
    x, y = center
    pygame.draw.rect(screen, color, (x - 5, y - 1, 10, 8), border_radius=1)
    pygame.draw.arc(screen, color, (x - 4, y - 8, 8, 10), 0, math.pi, 2)


def _bookmark(screen, center, color) -> None:
    x, y = center
    points = [(x - 6, y - 8), (x + 6, y - 8), (x + 6, y + 8), (x, y + 3), (x - 6, y + 8)]
    pygame.draw.polygon(screen, color, points)
