"""The guest journal's page (T023): the recipe book's Guests tab, code-drawn in its palette.
The guests met are on a walnut list, each with the head of their neutral portrait, their name
and how often they came, the one at the bar first. The chosen one's page is on parchment: the
relationship's stage (T032), the facts their lines revealed, the tastes they told and their
visits; a visit opens its conversation, both sides as they were said. The wheel and Page
Up/Down scroll it; time goes on (systems/journal.py decides what is known)."""

from collections.abc import Callable

import pygame

from bar_cadenza.domain.encounter import VisitRecord
from bar_cadenza.systems.journal import Guest, journal
from bar_cadenza.ui.recipe_book import (
    BRASS,
    COGNAC,
    CONTROLS,
    DARK_PARCHMENT,
    GAP,
    GOLD,
    INK,
    IVORY,
    LEFT,
    LIGHT_WALNUT,
    LIST_W,
    MUTED,
    PAGE,
    RIGHT,
    SCROLL,
    WALNUT,
    WARM_GREY,
    _fit,
    _rows,
    _rule,
    _thumb,
    fitting,
)

TOP = CONTROLS.bottom + GAP  # under the hint and the close button
GUESTS = pygame.Rect(LEFT, TOP, LIST_W, PAGE.bottom - 10 - TOP)
ROWS = pygame.Rect(GUESTS.x + 6, GUESTS.y + 40, GUESTS.w - 12, GUESTS.h - 46)  # under its head
DETAILS = pygame.Rect(GUESTS.right + 12, TOP, RIGHT - GUESTS.right - 12, GUESTS.h)
VIEW = DETAILS.inflate(-24, -20)  # the page's text
ROW_H, HEAD, LINK_H, VISIT_H = 56, 44, 30, 50
FACE = pygame.Rect(100, 0, 200, 200)  # the head in a 400×500 portrait (ASSET_SPEC)
# A block of the page: its height, how to draw it at (screen, x, y, lit) and what a press on
# it opens ("visit:<encounter_id>", "back"), if anything.
Block = tuple[int, Callable, str | None]


class JournalPage:
    def __init__(self, app, fonts: dict, live: Callable[[], VisitRecord | None]) -> None:
        self.app, self.f, self.live = app, fonts, live  # live: the visit under way, if any
        self.selected: str | None = None  # a guest's character_id
        self.opened: str | None = None  # a visit's encounter_id: its conversation shows
        self.list_scroll = self.detail_scroll = 0
        self._heads: dict[str, pygame.Surface] = {}

    def guests(self) -> list[Guest]:
        """The guests met; the first is chosen if the one chosen is not among them."""
        guests = journal(self.app.catalogue, self.app.visits, self.live())
        if self.selected not in [g.character_id for g in guests]:
            self.select(guests[0].character_id if guests else None)
        return guests

    def select(self, cid: str | None) -> None:
        if cid != self.selected:
            self.selected, self.opened, self.detail_scroll = cid, None, 0

    # --- input ---
    def press(self, what: str) -> None:
        kind, _, rest = what.partition(":")
        if kind == "guest":
            self.select(rest)
        elif kind in ("visit", "back"):
            self.opened, self.detail_scroll = rest or None, 0

    def move(self, way: int) -> None:
        """↑ (-1) or ↓ (1): the guest above or below, scrolled into view."""
        ids = [g.character_id for g in self.guests()]
        if ids:
            self.select(ids[max(0, min(ids.index(self.selected) + way, len(ids) - 1))])
            top = ids.index(self.selected) * ROW_H
            self.list_scroll = min(max(self.list_scroll, top + ROW_H - ROWS.h), top)

    def scroll(self, pos, notches: int) -> None:
        if GUESTS.collidepoint(pos):
            self.list_scroll = max(0, self.list_scroll - notches * SCROLL)
        else:
            self.detail_scroll = max(0, self.detail_scroll - notches * SCROLL)

    def page(self, way: int) -> None:
        step = max(VIEW.h - self.f[19].get_linesize(), SCROLL)
        self.detail_scroll = max(0, self.detail_scroll + way * step)

    def holds(self) -> dict[str, pygame.Rect]:
        """The guests' rows in view and the page's links, each "book:journal:<what>"."""
        holds = {}
        guests = self.guests()
        for i, guest in enumerate(guests):
            if (row := self._row(i)).colliderect(ROWS):
                holds[f"book:journal:guest:{guest.character_id}"] = row.clip(ROWS)
        for key, rect in self._laid_out(guests, links_only=True):
            holds[f"book:journal:{key}"] = rect
        return holds

    # --- the page ---
    def blocks(self, guest: Guest, width: int) -> list[Block]:
        """The chosen guest's page, or the conversation of their visit opened."""
        app, t, f = self.app, self.app.t, self.f
        lang = app.session.language
        profile = app.catalogue.characters[guest.character_id]
        name = getattr(profile.name, lang)
        blocks: list[Block] = []

        def text(font, color, line: str, indent: int = 0, lead: str = "") -> None:
            for i, row in enumerate(_rows(font, line, width - indent)):

                def draw(screen, x, y, lit, row=row, lead=lead if i == 0 else ""):
                    if lead == "•":  # drawn: the font's bullet is a speck
                        mid = (x + 4, y + font.get_linesize() // 2)
                        pygame.draw.circle(screen, COGNAC, mid, 3)
                    elif lead:
                        screen.blit(font.render(lead, True, MUTED), (x, y))
                    screen.blit(font.render(row, True, color), (x + indent, y))

                blocks.append((font.get_linesize(), draw, None))

        def heading(title: str) -> None:
            def draw(screen, x, y, lit):
                label = f[19].render(title, True, INK)
                screen.blit(label, (x, y + 8))
                mid, start = y + 8 + label.get_height() // 2, x + label.get_width() + 10
                pygame.draw.line(screen, BRASS, (start, mid), (x + width, mid))

            blocks.append((f[19].get_linesize() + 12, draw, None))

        def link(key: str, title: str, under: str = "", back=False) -> None:
            """A row that opens something: Back (‹ at its left), or a visit (› at its right)
            with its outcome `under` its title."""
            h = VISIT_H if under else LINK_H

            def draw(screen, x, y, lit):
                if lit:
                    pygame.draw.rect(screen, DARK_PARCHMENT, (x, y + 1, width, h - 2), 0, 3)
                mid = y + h // 2
                end = x + 12 if back else x + width - 12
                d = -1 if back else 1
                pygame.draw.lines(
                    screen,
                    COGNAC,
                    False,
                    [(end - 3 * d, mid - 6), (end + 3 * d, mid), (end - 3 * d, mid + 6)],
                    2,
                )
                at, room = x + (28 if back else 8), width - 8 - 28
                top = y + 4 if under else mid - f[19].get_linesize() // 2
                font = fitting(f, (19, 17, 15), title, room)
                screen.blit(font.render(_fit(font, title, room), True, INK), (at, top))
                if under:
                    below = f[15].render(_fit(f[15], under, room), True, MUTED)
                    screen.blit(below, (at, top + f[19].get_linesize()))

            blocks.append((h, draw, key))

        def drink(visit: VisitRecord) -> str:
            recipe = app.catalogue.recipes.get(visit.recipe_id)
            if recipe is None:
                return t("journal.no_drink") if visit.recipe_id is None else visit.recipe_id
            return getattr(recipe.name, lang)

        def visit_title(visit: VisitRecord) -> str:
            return t("journal.visit_row", n=visit.shift, drink=drink(visit))

        visit = next((v for v in guest.visits if v.encounter_id == self.opened), None)
        if visit is not None:  # its conversation
            link("back", t("journal.back"), back=True)
            text(f[22], INK, visit_title(visit))
            text(f[17], MUTED, t(f"journal.outcome.{visit.outcome}"))
            blocks.append((12, lambda screen, x, y, lit: _rule(screen, x, x + width, y + 5), None))
            if not visit.lines:
                text(f[17], MUTED, t("journal.no_lines"))
            for line in visit.lines:
                you = line.speaker == "you"
                text(f[15], MUTED if you else COGNAC, t("journal.you") if you else name)
                text(f[19], INK, line.text)
                blocks.append((6, lambda *_: None, None))
            return blocks
        text(f[30], INK, name)
        text(f[19], MUTED, getattr(profile.name, "ko" if lang == "en" else "en"))
        if guest.here:
            text(f[17], COGNAC, t("journal.here"))
        stage, points, then = app.stage(guest.character_id)  # the relationship (T032)
        called = getattr(stage.name, lang)
        if then is None:
            text(f[19], INK, t("journal.stage_max", stage=called))
        else:
            text(f[19], INK, t("journal.stage", stage=called, bond=points, next=then))
        heading(t("journal.facts"))
        bullet = 16
        for fact in guest.facts:
            text(f[19], INK, getattr(fact.text, lang), bullet, "•")
        if not guest.facts:
            text(f[17], MUTED, t("journal.nothing"))
        heading(t("journal.tastes"))
        told, ingredients = guest.told, app.catalogue.ingredients
        tastes = [
            ("likes", [t(f"flavor.{v}") for v in told.likes]),
            ("dislikes", [t(f"flavor.{v}") for v in told.dislikes]),
            ("spirits", [getattr(ingredients[i].name, lang) for i in told.favorite_spirits]),
            ("avoid", [getattr(ingredients[i].name, lang) for i in told.avoid]),
        ]
        tastes = [(t(f"journal.{key}"), values) for key, values in tastes if values]
        indent = min(max((f[19].size(k)[0] for k, _ in tastes), default=0) + 12, width // 2)
        for label, values in tastes:
            text(f[19], INK, ", ".join(values), indent, label)
        if not tastes:
            text(f[17], MUTED, t("journal.nothing"))
        heading(t("journal.history"))
        for v in guest.visits:
            link(f"visit:{v.encounter_id}", visit_title(v), t(f"journal.outcome.{v.outcome}"))
        if not guest.visits:
            text(f[17], MUTED, t("journal.first"))
        return blocks

    def _laid_out(self, guests: list[Guest], links_only=False):
        """(block or link key, rect) of the page as scrolled, the scroll clamped."""
        guest = next((g for g in guests if g.character_id == self.selected), None)
        blocks = self.blocks(guest, VIEW.w - 10) if guest else []
        most = max(0, sum(h for h, _, _ in blocks) - VIEW.h)
        self.detail_scroll = min(self.detail_scroll, most)
        y, out = VIEW.y - self.detail_scroll, []
        for block in blocks:
            h, _, key = block
            rect = pygame.Rect(VIEW.x, y, VIEW.w - 10, h)
            if rect.colliderect(VIEW) and (key or not links_only):
                out.append((key, rect.clip(VIEW)) if links_only else (block, rect))
            y += h
        return out if links_only else (out, most)

    def _row(self, i: int) -> pygame.Rect:
        return pygame.Rect(ROWS.x, ROWS.y + i * ROW_H - self.list_scroll, ROWS.w - 6, ROW_H)

    def _head(self, cid: str) -> pygame.Surface:
        """The guest's head, cut from their neutral portrait."""
        if (head := self._heads.get(cid)) is None:
            portrait = self.app.assets.image(self.app.catalogue.characters[cid].portrait_id)
            face = portrait.subsurface(FACE.clip(portrait.get_rect()))
            head = self._heads[cid] = pygame.transform.smoothscale(face, (HEAD, HEAD))
        return head

    # --- drawing ---
    def draw(self, screen, mouse) -> None:
        t, f = self.app.t, self.f
        guests = self.guests()
        room = CONTROLS.w - CONTROLS.h - GAP
        hint = f[17].render(_fit(f[17], t("journal.hint"), room), True, MUTED)
        screen.blit(hint, hint.get_rect(midleft=(LEFT, CONTROLS.centery)))
        self._draw_list(screen, guests, mouse)
        pygame.draw.rect(screen, BRASS, DETAILS, 1, border_radius=4)
        pygame.draw.rect(screen, BRASS, DETAILS.inflate(-6, -6), 1, border_radius=3)
        laid, most = self._laid_out(guests)
        screen.set_clip(VIEW)
        for (_, draw, key), rect in laid:
            draw(screen, rect.x, rect.y, bool(key) and rect.clip(VIEW).collidepoint(mouse))
        screen.set_clip(None)
        _thumb(screen, VIEW.move(6, 0), self.detail_scroll, most, BRASS)

    def _draw_list(self, screen, guests: list[Guest], mouse) -> None:
        t, f = self.app.t, self.f
        pygame.draw.rect(screen, WALNUT, GUESTS, border_radius=4)
        pygame.draw.rect(screen, BRASS, GUESTS.inflate(-6, -6), 1, border_radius=3)
        head = pygame.Rect(GUESTS.x + 12, GUESTS.y + 8, GUESTS.w - 24, 24)
        title = f[17].render(t("journal.guests"), True, BRASS)
        screen.blit(title, title.get_rect(midleft=head.midleft))
        pygame.draw.line(screen, BRASS, (head.x, head.bottom + 3), (head.right, head.bottom + 3))
        most = max(0, len(guests) * ROW_H - ROWS.h)
        self.list_scroll = min(self.list_scroll, most)
        lang = self.app.session.language
        screen.set_clip(ROWS)
        for i, guest in enumerate(guests):
            row = self._row(i)
            chosen = guest.character_id == self.selected
            if chosen:
                pygame.draw.rect(screen, COGNAC, row, border_radius=3)
                pygame.draw.rect(screen, GOLD, (row.x, row.y, 3, row.h))
            elif row.collidepoint(mouse):
                pygame.draw.rect(screen, LIGHT_WALNUT, row, border_radius=3)
            frame = pygame.Rect(row.x + 8, row.centery - HEAD // 2, HEAD, HEAD)
            pygame.draw.rect(screen, DARK_PARCHMENT, frame, border_radius=3)
            screen.blit(self._head(guest.character_id), frame)
            pygame.draw.rect(screen, GOLD if chosen else BRASS, frame, 1, border_radius=3)
            x, room = frame.right + 10, row.right - frame.right - 16
            name = getattr(self.app.catalogue.characters[guest.character_id].name, lang)
            screen.blit(f[22].render(_fit(f[22], name, room), True, IVORY), (x, row.y + 7))
            n = len(guest.visits)
            tag = (
                t("journal.here")
                if guest.here
                else t("journal.visit" if n == 1 else "journal.visits", n=n)
            )
            color = GOLD if guest.here else IVORY if chosen else WARM_GREY
            screen.blit(f[15].render(_fit(f[15], tag, room), True, color), (x, row.y + 32))
        screen.set_clip(None)
        if not guests:
            screen.blit(f[17].render(t("journal.none"), True, IVORY), (ROWS.x + 8, ROWS.y + 4))
        _thumb(screen, ROWS, self.list_scroll, most, BRASS)
