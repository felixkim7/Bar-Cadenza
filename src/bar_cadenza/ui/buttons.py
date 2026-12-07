"""A list of buttons, down or across, usable with mouse or keyboard."""

from dataclasses import dataclass

import pygame

from bar_cadenza.ui.palette import BRASS, GOLD, IVORY, LIGHT_WALNUT, WALNUT

_NEXT = {pygame.K_DOWN, pygame.K_TAB}
_ACTIVATE = {pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_SPACE}


@dataclass
class ButtonList:
    """items are (action, label). A click activates only if press and release land on the
    same button. Focus is shown by a thick border and a marker, not by color alone."""

    items: list[tuple[str, str]]
    center_x: int
    top: int
    width: int = 520
    height: int = 56
    gap: int = 14
    across: bool = False  # in a row centered on center_x (T030)
    focus: int = 0
    _pressed: int | None = None

    def rects(self) -> list[pygame.Rect]:
        n = len(self.items)
        if self.across:
            left, step = self.center_x - (n * self.width + (n - 1) * self.gap) // 2, self.width
            return [
                pygame.Rect(left + i * (step + self.gap), self.top, self.width, self.height)
                for i in range(n)
            ]
        left, step = self.center_x - self.width // 2, self.height + self.gap
        return [pygame.Rect(left, self.top + i * step, self.width, self.height) for i in range(n)]

    def handle(self, event: pygame.event.Event) -> str | None:
        """Return the action activated by this event, if any."""
        n = len(self.items)
        if event.type == pygame.KEYDOWN:
            if event.key in _NEXT:
                self.focus = (self.focus + 1) % n
            elif event.key == pygame.K_UP:
                self.focus = (self.focus - 1) % n
            elif event.key in _ACTIVATE:
                return self.items[self.focus][0]
        elif event.type == pygame.MOUSEMOTION:
            if (hit := self._hit(event.pos)) is not None:
                self.focus = hit
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            self._pressed = self._hit(event.pos)
        elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
            pressed, self._pressed = self._pressed, None
            if pressed is not None and pressed == self._hit(event.pos):
                return self.items[pressed][0]
        return None

    def _hit(self, pos: tuple[int, int]) -> int | None:
        return next((i for i, r in enumerate(self.rects()) if r.collidepoint(pos)), None)

    def draw(self, screen: pygame.Surface, font: pygame.font.Font, active: bool = True) -> None:
        """`active` False hides the keyboard marker while keyboard focus is elsewhere; the
        button under the pointer still lights up, so it reads as clickable. Drawn as the
        recipe book's buttons (D058): walnut on a brass line; lit, light walnut on gold."""
        mouse = pygame.mouse.get_pos()
        for i, (rect, (_, label)) in enumerate(zip(self.rects(), self.items)):
            focused = active and i == self.focus
            lit = focused or rect.collidepoint(mouse)
            pygame.draw.rect(screen, LIGHT_WALNUT if lit else WALNUT, rect, border_radius=4)
            pygame.draw.rect(screen, GOLD if lit else BRASS, rect, 2 if lit else 1, 4)
            text = font.render(label, True, IVORY)
            screen.blit(text, text.get_rect(center=rect.center))
            if focused:
                x, y = rect.x + 8, rect.centery  # clear of a centered label
                pygame.draw.polygon(screen, GOLD, [(x, y - 9), (x, y + 9), (x + 12, y)])
