"""The recipe book's page (T018), code-drawn on Champagne paper over the stage, under the
status plates' first two rows: a search box, the filter chips (method, base spirit, flavor,
makeable now) and Clear across the top; the recipes found on the left; the chosen one's
details on the right (names in both languages, method, glass, ice, flavors, ingredients and
numbered steps; scrolled with the wheel or Page Up/Down) over its Pin to card button, or
why it can't be pinned. The bar (scenes/shell.py) routes the input; nothing here pauses."""

from collections.abc import Callable
from typing import get_args

import pygame

from bar_cadenza.domain.catalogue import Flavor, Method
from bar_cadenza.systems.recipe_book import RecipeBook
from bar_cadenza.ui.palette import BALSAMICO, BURNT_COFFEE, CHAMPAGNE, HONEY_GARLIC, WHISKEY_SOUR
from bar_cadenza.ui.text_input import TextField, draw_field, wrap_spans

BOOK = pygame.Rect(368, 112, 680, 468)  # in the stage (x 356..1060), clear of the arrows
INSET, GAP = 12, 8
BUTTON_H, CHIP_H, CHIP_PAD, ROW_H = 36, 30, 10, 32
LIST_W = 236
SCROLL = 40  # px per wheel notch
GROUPS = ("method", "spirit", "flavor")


class BookView:
    def __init__(self, app, book: RecipeBook) -> None:
        self.app, self.book = app, book
        self.field = TextField(max_chars=40, send_blocked=True)  # Enter never sends
        used = {f for r in book.recipes.values() for f in r.flavor_tags}
        self.groups = {  # each filter's choices: flavors as many as the recipes use
            "method": [m.value for m in Method],
            "spirit": book.spirits(),
            "flavor": [f for f in get_args(Flavor) if f in used],
        }
        self.picked: dict[str, set[str]] = {g: set() for g in GROUPS}
        self.makeable = False
        self.selected: str | None = None
        self.list_scroll = self.detail_scroll = 0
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
            picked = self.picked
            self._found = self.book.search(
                self.query(), picked["method"], picked["spirit"], picked["flavor"], self.makeable
            )
            if self.selected not in self._found:
                self.select(self._found[0] if self._found else None)
            self._in_view()
        return self._found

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
        """A press on a chip, Makeable now, Clear or a recipe in the list."""
        kind, _, rest = what.partition(":")
        if kind == "chip":
            group, _, value = rest.partition(":")
            self.picked[group] ^= {value}
        elif kind == "makeable":
            self.makeable = not self.makeable
        elif kind == "clear":
            self.field.text, self.field.cursor, self.field.composition = "", 0, ""
            self.picked, self.makeable = {g: set() for g in GROUPS}, False
        elif kind == "row":
            self.select(rest)

    def move(self, way: int) -> None:
        """↑ (-1) or ↓ (1): the recipe above or below in the list."""
        found = self.found()
        if found:
            i = found.index(self.selected) + way if self.selected in found else 0
            self.select(found[max(0, min(i, len(found) - 1))])
            self._in_view()

    def scroll(self, pos, notches: int) -> None:
        """The wheel over the list scrolls it, anywhere else in the book the details."""
        if self._layout()[2].collidepoint(pos):
            self.list_scroll = max(0, self.list_scroll - notches * SCROLL)
        else:
            self.detail_scroll = max(0, self.detail_scroll - notches * SCROLL)

    def page(self, way: int) -> None:
        """Page Up (-1) or Page Down (1) through the details."""
        step = max(self._detail_h - self.app.small_font.get_linesize(), SCROLL)
        self.detail_scroll = max(0, self.detail_scroll + way * step)

    def _in_view(self) -> None:
        """Scroll the list so the chosen recipe shows."""
        if self.selected in self._found:
            rows = self._rows(self._layout()[2])
            top = self._found.index(self.selected) * ROW_H
            self.list_scroll = min(max(self.list_scroll, top + ROW_H - rows.h), top)

    # --- layout ---
    def _label(self, group: str, value: str) -> str:
        if group == "spirit":
            return getattr(self.app.catalogue.ingredients[value].name, self.app.session.language)
        return self.app.t(f"book.{group}.{value}" if group == "method" else f"flavor.{value}")

    def _layout(self):
        """({name: rect} of what is pressed, [(group label, rect)], list area, details)."""
        t, small = self.app.t, self.app.small_font
        left, right, top = BOOK.x + INSET, BOOK.right - INSET, BOOK.y + INSET
        spots = {"close": pygame.Rect(right - BUTTON_H, top, BUTTON_H, BUTTON_H)}
        x = right - BUTTON_H
        for name in ("clear", "makeable"):
            w = small.size(t(f"book.{name}"))[0] + 2 * CHIP_PAD
            x -= GAP + w
            spots[name] = pygame.Rect(x, top, w, BUTTON_H)
        spots["search"] = pygame.Rect(left, top, x - GAP - left, BUTTON_H)
        labels, x, y = [], left, top + BUTTON_H + GAP
        for group in GROUPS:  # one flow of chips, each group after its name
            chips = [(f"chip:{group}:{v}", self._label(group, v)) for v in self.groups[group]]
            widths = [small.size(text)[0] + 2 * CHIP_PAD for _, text in chips]
            name = t(f"book.{group}")
            w = small.size(name)[0]
            if x > left and x + w + GAP + widths[0] > right:  # never a name alone at an end
                x, y = left, y + CHIP_H + GAP // 2
            labels.append((name, pygame.Rect(x, y, w, CHIP_H)))
            x += w + GAP
            for (key, _), w in zip(chips, widths):
                if x + w > right:
                    x, y = left, y + CHIP_H + GAP // 2
                spots[key] = pygame.Rect(x, y, w, CHIP_H)
                x += w + GAP
            x += 2 * GAP  # a wider gap before the next group
        y += CHIP_H + GAP
        lists = pygame.Rect(left, y, LIST_W, BOOK.bottom - INSET - y)
        details = pygame.Rect(lists.right + 2 * GAP, y, right - lists.right - 2 * GAP, lists.h)
        spots["pin"] = pygame.Rect(details.x, details.bottom - BUTTON_H, details.w, BUTTON_H)
        return spots, labels, lists, details

    def _rows(self, lists: pygame.Rect) -> pygame.Rect:
        """The list's rows, under its count."""
        line = self.app.small_font.get_linesize()
        return pygame.Rect(lists.x, lists.y + line + 4, lists.w, lists.h - line - 4)

    def holds(self) -> dict[str, pygame.Rect]:
        """Press targets, each "book:<name>"; the list's rows as far as they are in view."""
        spots, _, lists, _ = self._layout()
        holds = {f"book:{k}": r for k, r in spots.items()}
        rows = self._rows(lists)
        for i, rid in enumerate(self.found()):
            row = pygame.Rect(rows.x, rows.y + i * ROW_H - self.list_scroll, rows.w, ROW_H)
            if row.colliderect(rows):
                holds[f"book:row:{rid}"] = row.clip(rows)
        return holds

    # --- the details ---
    def details(self, rid: str) -> list[tuple[pygame.font.Font, tuple, str]]:
        """(font, color, text) lines for a recipe, unwrapped."""
        app, t, small, catalogue = self.app, self.app.t, self.app.small_font, self.app.catalogue
        lang = app.session.language
        recipe = self.book.recipes[rid]

        def called(definition) -> str:
            return getattr(definition.name, lang)

        glass = called(catalogue.glasses[recipe.glass_id])
        garnish = called(catalogue.ingredients[recipe.garnish_id]) if recipe.garnish_id else ""
        names = [called(catalogue.ingredients[i.ingredient_id]) for i in recipe.ingredients]
        mixed_in = {"shake": t("bar.prop_shaker"), "stir": t("bar.prop_mixing_glass")}
        values = {
            "vessel": mixed_in.get(recipe.method, glass),
            "glass": glass,
            "garnish": garnish,
            "ingredients": ", ".join(names),
        }
        how = [t(f"bar.method.{recipe.method}"), glass, t(f"book.ice.{recipe.ice}")]
        lines = [
            (app.font, BALSAMICO, called(recipe)),
            (small, HONEY_GARLIC, getattr(recipe.name, "ko" if lang == "en" else "en")),
            (small, BALSAMICO, " · ".join(how)),
        ]
        if recipe.flavor_tags:
            flavors = ", ".join(t(f"flavor.{f}") for f in recipe.flavor_tags)
            lines.append((small, BALSAMICO, flavors))
        lines.append((small, HONEY_GARLIC, t("book.ingredients")))
        for item, name in zip(recipe.ingredients, names):
            lines.append((small, BALSAMICO, f"{item.volume_ul / 1000:g} ml  {name}"))
        if garnish:
            lines.append((small, BALSAMICO, t("book.garnish", garnish=garnish)))
        lines.append((small, HONEY_GARLIC, t("book.steps")))
        for i, step in enumerate(recipe.steps, 1):
            lines.append((small, BALSAMICO, f"{i}. {t(f'book.step.{step}', **values)}"))
        return lines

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
        t, small = self.app.t, self.app.small_font
        found, mouse = self.found(), pygame.mouse.get_pos()
        spots, labels, lists, details = self._layout()
        pygame.draw.rect(screen, CHAMPAGNE, BOOK, border_radius=8)
        pygame.draw.rect(screen, HONEY_GARLIC, BOOK, 2, border_radius=8)

        search = spots["search"]  # like the chat field
        pygame.draw.rect(screen, BURNT_COFFEE, search, border_radius=6)
        border = WHISKEY_SOUR if focused else HONEY_GARLIC
        pygame.draw.rect(screen, border, search, 4 if focused else 2, border_radius=6)
        if not self.query():
            hint = small.render(t("book.search_hint"), True, WHISKEY_SOUR)
            screen.blit(hint, hint.get_rect(midleft=(search.x + 12, search.centery)))
        screen.set_clip(search.inflate(-4, -4))
        typed = search.inflate(-16, 0)
        caret = draw_field(screen, small, self.field, typed, CHAMPAGNE, 4, focused)
        screen.set_clip(None)

        for name in ("close", "clear"):
            _button(screen, small, spots[name], "" if name == "close" else t("book.clear"), mouse)
        close = spots["close"].inflate(-22, -22)
        for a, b in ((close.topleft, close.bottomright), (close.bottomleft, close.topright)):
            pygame.draw.line(screen, CHAMPAGNE, a, b, 3)
        _chip(screen, small, spots["makeable"], t("book.makeable"), self.makeable, mouse)
        for name, rect in labels:
            label = small.render(name, True, HONEY_GARLIC)
            screen.blit(label, label.get_rect(midleft=rect.midleft))
        for group in GROUPS:
            for value in self.groups[group]:
                rect = spots[f"chip:{group}:{value}"]
                on = value in self.picked[group]
                _chip(screen, small, rect, self._label(group, value), on, mouse)

        count = t("book.count", shown=len(found), total=len(self.book.recipes))
        screen.blit(small.render(count, True, HONEY_GARLIC), lists.topleft)
        self._draw_list(screen, found, lists, pinned, mouse)
        self._draw_details(screen, details, spots["pin"], why_not, mouse)
        return caret

    def _draw_list(self, screen, found, lists, pinned, mouse) -> None:
        t, small, rows = self.app.t, self.app.small_font, self._rows(lists)
        most = max(0, len(found) * ROW_H - rows.h)
        self.list_scroll = min(self.list_scroll, most)
        screen.set_clip(rows)
        for i, rid in enumerate(found):
            row = pygame.Rect(rows.x, rows.y + i * ROW_H - self.list_scroll, rows.w - 8, ROW_H)
            level = self.book.locked(rid)
            color = HONEY_GARLIC if level else BALSAMICO
            if rid == self.selected:
                pygame.draw.rect(screen, HONEY_GARLIC, row, border_radius=4)
                color = CHAMPAGNE
            elif row.collidepoint(mouse):
                pygame.draw.rect(screen, WHISKEY_SOUR, row, 2, border_radius=4)
            tag = t("book.level", level=level) if level else ""
            tag = tag or (t("book.on_card") if rid == pinned else "")
            tag_w = small.size(tag)[0] + GAP if tag else 0
            if tag:
                label = small.render(tag, True, color)
                screen.blit(label, label.get_rect(midright=(row.right - 6, row.centery)))
            screen.set_clip(pygame.Rect(row.x, row.y, row.w - 6 - tag_w, row.h).clip(rows))
            name = small.render(self.book.name(rid), True, color)
            screen.blit(name, name.get_rect(midleft=(row.x + 6, row.centery)))
            screen.set_clip(rows)
        screen.set_clip(None)
        if not found:
            screen.blit(small.render(t("book.none"), True, BALSAMICO), rows.topleft)
        _thumb(screen, rows, self.list_scroll, most)

    def _draw_details(self, screen, details, pin, why_not, mouse) -> None:
        small, line = self.app.small_font, self.app.small_font.get_linesize()
        rid = self.selected
        if rid is None:
            return
        reason = why_not(rid)
        below = [] if reason is None else _rows(small, reason, details.w)
        view = pygame.Rect(details.topleft, (details.w, pin.y - GAP - len(below) * line))
        view.h -= details.y
        self._detail_h = view.h
        lines = [
            (font, color, row)
            for font, color, text in self.details(rid)
            for row in _rows(font, text, view.w - 10)
        ]
        most = max(0, sum(f.get_linesize() for f, _, _ in lines) - view.h)
        self.detail_scroll = min(self.detail_scroll, most)
        screen.set_clip(view)
        y = view.y - self.detail_scroll
        for font, color, row in lines:
            screen.blit(font.render(row, True, color), (view.x, y))
            y += font.get_linesize()
        screen.set_clip(None)
        _thumb(screen, view, self.detail_scroll, most)
        for i, row in enumerate(below):
            screen.blit(small.render(row, True, HONEY_GARLIC), (pin.x, view.bottom + i * line))
        label = self.app.t("book.pin")
        if reason is None:
            _button(screen, small, pin, label, mouse)
        else:  # can't: shown dim and flat
            pygame.draw.rect(screen, HONEY_GARLIC, pin, 1, border_radius=6)
            text = small.render(label, True, HONEY_GARLIC)
            screen.blit(text, text.get_rect(center=pin.center))


def _rows(font, text: str, width: int) -> list[str]:
    return [text[a:b] for a, b in wrap_spans(text, width, lambda s: font.size(s)[0])]


def _button(screen, font, rect, label: str, mouse) -> None:
    """Dark, like the bar's buttons; lit under the pointer."""
    lit = rect.collidepoint(mouse)
    pygame.draw.rect(screen, BURNT_COFFEE, rect, border_radius=6)
    pygame.draw.rect(screen, WHISKEY_SOUR if lit else HONEY_GARLIC, rect, 3 if lit else 2, 6)
    text = font.render(label, True, CHAMPAGNE)
    screen.blit(text, text.get_rect(center=rect.center))


def _chip(screen, font, rect, label: str, on: bool, mouse) -> None:
    """A filter: filled when chosen, outlined when not (not by color alone)."""
    if on:
        pygame.draw.rect(screen, HONEY_GARLIC, rect, border_radius=CHIP_H // 2)
    lit = rect.collidepoint(mouse)
    border = WHISKEY_SOUR if lit else HONEY_GARLIC
    pygame.draw.rect(screen, border, rect, 2 if lit else 1, border_radius=CHIP_H // 2)
    text = font.render(label, True, CHAMPAGNE if on else BALSAMICO)
    screen.blit(text, text.get_rect(center=rect.center))


def _thumb(screen, area: pygame.Rect, scroll: int, most: int) -> None:
    """A thin bar at `area`'s right showing where it is scrolled to, if it scrolls."""
    if most:
        thumb = max(16, area.h * area.h // (area.h + most))
        y = area.y + (area.h - thumb) * scroll // most
        pygame.draw.rect(screen, HONEY_GARLIC, (area.right - 4, y, 3, thumb), border_radius=2)
