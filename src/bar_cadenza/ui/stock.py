"""The inventory page (T031, D047): the recipe book's Inventory tab, code-drawn in its palette.
Every item of the inventory the level has opened (T032; D048: each bottle by its product's
name, Bombay Sapphire and Tanqueray No. Ten apart; else the ingredient), found by the book's search by its product's or
its ingredient's name, with what is left of it (a bar against one pack, in ml or pieces, low
ones in oxblood) and what a pack holds and costs. Before a shift Buy adds a pack and Refill a
pack of each low one, paid from the cash and never into debt; at the bar the page is only
shown. The wheel and Page Up/Down scroll it; time goes on."""

from collections.abc import Callable

import pygame

from bar_cadenza.systems import economy
from bar_cadenza.systems.recipe_book import fold, initials, matches
from bar_cadenza.ui.recipe_book import (
    BRASS,
    COGNAC,
    DARK_PARCHMENT,
    DROPS,
    GAP,
    INK,
    IVORY,
    LEFT,
    MUTED,
    OLIVE,
    PAGE,
    RIGHT,
    RULE_Y,
    SCROLL,
    _fit,
    _plate,
    _rule,
    _thumb,
)

LOW = pygame.Color("#8E3B2F")  # oxblood: under the restock mark
TABLE = pygame.Rect(LEFT, RULE_Y + GAP, RIGHT - LEFT, PAGE.bottom - 10 - RULE_Y - GAP)
HEAD_H, ROW_H = 26, 34
VIEW = pygame.Rect(TABLE.x, TABLE.y + HEAD_H, TABLE.w - 10, TABLE.h - HEAD_H)  # the rows
NAME_W, BAR_W, LEFT_W, PACK_W, BUY_W = 236, 64, 86, 150, 60  # columns, left to right


class StockPage:
    def __init__(self, app, fonts: dict, left: Callable[[str], int], shop: bool) -> None:
        """`left`: what is left of an item; `shop`: it can be bought here."""
        self.app, self.f, self.left, self.shop = app, fonts, left, shop
        self.scroll = 0
        self.said: str | None = None  # the last purchase, as said
        catalogue = app.catalogue
        self._texts = {
            item: [
                (fold(text), initials(text))
                for name in (economy.name(catalogue, item), catalogue.ingredients[iid].name)
                for text in (name.en, name.ko)
            ]
            for item, iid in catalogue.items.items()
        }

    def found(self, query: str) -> list[str]:
        """The items the level has opened (T032) with each word of `query` in a name, in
        catalogue order."""
        terms, progress = query.split(), self.app.progress
        return [
            item
            for item, texts in self._texts.items()
            if progress.item(item)
            and all(any(matches(term, *text) for text in texts) for term in terms)
        ]

    def low(self) -> tuple[dict[str, int], int]:
        """Refill: a pack of each low item the level has opened, and what that costs."""
        progress = self.app.progress
        packs = {k: n for k, n in economy.low(self.app.catalogue, self.app.stock).items()
                 if progress.item(k)}  # fmt: skip
        return packs, economy.bill(self.app.catalogue, packs)[0]

    def restock_label(self) -> str:
        packs, cents = self.low()
        t = self.app.t
        return t("stock.restock", price=economy.dollars(cents)) if packs else t("stock.all_set")

    # --- input ---
    def press(self, what: str) -> None:
        """Buy:<item> a pack of it, or Refill; said on the page."""
        app, t = self.app, self.app.t
        kind, _, item = what.partition(":")
        packs = {item: 1} if kind == "buy" else self.low()[0]
        if not packs:
            self.said = t("stock.all_set")
            return
        cents = economy.bill(app.catalogue, packs)[0]
        price = economy.dollars(cents)
        key = app.buy(packs)
        if key == "stock.bought" and kind == "buy":
            self.said = t("stock.bought", item=self._name(item), price=price)
        elif key == "stock.bought":
            self.said = t("stock.restocked", price=price)
        elif key == "stock.short":
            self.said = t("stock.short", price=price)
        else:
            self.said = t(key)

    def scroll_by(self, notches: int) -> None:
        self.scroll = max(0, self.scroll - notches * SCROLL)

    def page(self, way: int) -> None:
        self.scroll = max(0, self.scroll + way * (VIEW.h - ROW_H))

    def holds(self, query: str) -> dict[str, pygame.Rect]:
        """Each row's Buy in view, "book:stock:buy:<item>" (before a shift only)."""
        if not self.shop:
            return {}
        holds = {}
        for i, item in enumerate(self.found(query)):
            row = self._row(i)
            if row.colliderect(VIEW):
                holds[f"book:stock:buy:{item}"] = self._buy(row).clip(VIEW)
        return holds

    # --- layout ---
    def _row(self, i: int) -> pygame.Rect:
        return pygame.Rect(VIEW.x, VIEW.y + i * ROW_H - self.scroll, VIEW.w, ROW_H)

    @staticmethod
    def _buy(row: pygame.Rect) -> pygame.Rect:
        return pygame.Rect(row.right - BUY_W, row.y + 4, BUY_W, row.h - 8)

    def _name(self, item: str) -> str:
        return getattr(economy.name(self.app.catalogue, item), self.app.session.language)

    def amount(self, item: str, units: int) -> str:
        """µl as ml, or garnish pieces."""
        t, catalogue = self.app.t, self.app.catalogue
        if catalogue.ingredients[economy.ingredient(catalogue, item)].category == "garnish":
            return t("stock.pieces", n=f"{units:,}")
        return t("stock.ml", ml=f"{units / 1000:,.0f}")

    # --- drawing ---
    def draw(self, screen, mouse, query: str, restock: pygame.Rect | None) -> None:
        """Under the search: the cash and what was last bought (or that it is bought before a
        shift), the table, and Restock in `restock`."""
        app, t, f = self.app, self.app.t, self.f
        cash = f[19].render(t("stock.cash", cash=economy.dollars(app.cash)), True, INK)
        screen.blit(cash, cash.get_rect(midleft=(LEFT, DROPS.centery)))
        said = self.said if self.shop else t("stock.view_only")
        if said:
            room = RIGHT - LEFT - cash.get_width() - 2 * GAP
            text = f[17].render(_fit(f[17], said, room), True, MUTED)
            screen.blit(text, text.get_rect(midright=(RIGHT, DROPS.centery)))
        if restock is not None:
            packs, cents = self.low()
            lit = restock.collidepoint(mouse) and bool(packs)
            _plate(screen, restock, COGNAC if packs and cents <= app.cash else MUTED, lit)
            label = f[17].render(self.restock_label(), True, IVORY)
            screen.blit(label, label.get_rect(center=restock.center))
        _rule(screen, LEFT, RIGHT, RULE_Y)
        x = TABLE.x + 8
        for key, width in (("ingredient", NAME_W), ("left", BAR_W + LEFT_W), ("pack", PACK_W)):
            head = f[15].render(t(f"stock.{key}"), True, MUTED)
            screen.blit(head, head.get_rect(midleft=(x, TABLE.y + HEAD_H // 2)))
            x += width
        found = self.found(query)
        most = max(0, len(found) * ROW_H - VIEW.h)
        self.scroll = min(self.scroll, most)
        screen.set_clip(VIEW)
        for i, item in enumerate(found):
            row = self._row(i)
            if row.colliderect(VIEW):
                self._draw_row(screen, row, item, i % 2 == 0, mouse)
        screen.set_clip(None)
        if not found:
            screen.blit(f[17].render(t("stock.none"), True, MUTED), (VIEW.x + 8, VIEW.y + 6))
        _thumb(screen, VIEW.move(8, 0), self.scroll, most, BRASS)

    def _draw_row(self, screen, row: pygame.Rect, item: str, shade: bool, mouse) -> None:
        app, t, f = self.app, self.app.t, self.f
        if shade:
            pygame.draw.rect(screen, DARK_PARCHMENT, row, border_radius=3)
        pack = economy.pack(app.catalogue, item)
        left = max(self.left(item), 0)
        low = left * 100 < pack.units * app.catalogue.balance.restock_below
        x, y = row.x + 8, row.centery
        name = f[19].render(_fit(f[19], self._name(item), NAME_W - 12), True, INK)
        screen.blit(name, name.get_rect(midleft=(x, y)))
        x += NAME_W
        bar = pygame.Rect(x, y - 4, BAR_W - 10, 8)
        pygame.draw.rect(screen, IVORY, bar, border_radius=4)
        full = bar.w * min(left, pack.units) // pack.units
        if full:
            pygame.draw.rect(screen, LOW if low else OLIVE, (*bar.topleft, full, bar.h), 0, 4)
        pygame.draw.rect(screen, BRASS, bar, 1, border_radius=4)
        amount = f[17].render(self.amount(item, left), True, LOW if low else INK)
        screen.blit(amount, amount.get_rect(midleft=(x + BAR_W, y)))
        x += BAR_W + LEFT_W
        price = f"{self.amount(item, pack.units)} · {economy.dollars(pack.cents)}"
        text = f[17].render(_fit(f[17], price, PACK_W - 8), True, MUTED)
        screen.blit(text, text.get_rect(midleft=(x, y)))
        if self.shop:
            buy = self._buy(row)
            afford = pack.cents <= app.cash
            _plate(screen, buy, COGNAC if afford else MUTED, afford and buy.collidepoint(mouse))
            label = f[17].render(t("stock.buy"), True, IVORY)
            screen.blit(label, label.get_rect(center=buy.center))
