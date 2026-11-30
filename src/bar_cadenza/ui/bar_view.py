"""Drawing helpers for the bar's pour view (T014): the zoom camera, a bottle tilted about its
mouth, and liquid drawn in code inside a glass (D028: code-drawn until the user supplies art).
"""

import pygame

SCREEN = pygame.Rect(0, 0, 1280, 720)
ZOOM = 2  # the pour view's magnification: 2 draws the 2× art 1:1, so it stays sharp


def ease(t: float) -> float:
    return t * t * (3 - 2 * t)


def view_rect(focus: tuple[float, float], progress: float, anchor: tuple[int, int]):
    """The part of the scene on screen: all of it at progress 0; at 1, ZOOM× with `focus`
    shown at screen point `anchor`, kept inside the scene."""
    e = ease(min(max(progress, 0.0), 1.0))
    z = 1 + (ZOOM - 1) * e
    w, h = SCREEN.w / z, SCREEN.h / z
    sx = focus[0] + (anchor[0] - focus[0]) * e  # where the focus is on screen
    sy = focus[1] + (anchor[1] - focus[1]) * e
    left = min(max(focus[0] - sx / z, 0), SCREEN.w - w)
    top = min(max(focus[1] - sy / z, 0), SCREEN.h - h)
    return pygame.FRect(left, top, w, h)


class Camera:
    """Maps scene points to the screen for one frame's view."""

    def __init__(self, view: pygame.FRect) -> None:
        self.view = view
        self.zoom = SCREEN.w / view.w
        self.scale = 1 if self.zoom == 1 else ZOOM  # art scale to render the view at

    def point(self, p, scale: float | None = None) -> tuple[float, float]:
        s = self.zoom if scale is None else scale
        return ((p[0] - self.view.x) * s, (p[1] - self.view.y) * s)

    def rect(self, r, scale: float | None = None) -> pygame.Rect:
        s = self.zoom if scale is None else scale
        x, y, w, h = r
        sx, sy = self.point((x, y), s)
        return pygame.Rect(round(sx), round(sy), round(w * s), round(h * s))

    def to_scene(self, p) -> tuple[float, float]:
        return (p[0] / self.zoom + self.view.x, p[1] / self.zoom + self.view.y)


def blit_tilted(dst, image, pivot, at, angle: float) -> None:
    """Blit `image` rotated by `angle` degrees (counter-clockwise; negative tips it to the
    right) so that its `pivot` pixel lands on `at`."""
    offset = pygame.Vector2(pivot) - pygame.Vector2(image.get_size()) / 2
    turned = pygame.transform.rotate(image, angle)
    center = pygame.Vector2(at) - offset.rotate(-angle)
    dst.blit(turned, turned.get_rect(center=(round(center.x), round(center.y))))


def liquid_rows(outline) -> list[tuple[int, float, float]]:
    """(y, left, right) for each pixel row inside a glass outline, top to bottom."""
    ys = [y for _, y in outline]
    rows = []
    for y in range(min(ys), max(ys)):
        mid, xs = y + 0.5, []
        for (x0, y0), (x1, y1) in zip(outline, [*outline[1:], outline[0]]):
            if (y0 <= mid) != (y1 <= mid):
                xs.append(x0 + (mid - y0) * (x1 - x0) / (y1 - y0))
        if xs:
            rows.append((y, min(xs), max(xs)))
    return rows


def filled_rows(rows, fraction: float):
    """The bottom rows holding `fraction` of the glass. A glass is round, so a row holds
    volume in proportion to its width squared: a coupe fills fast at the rim."""
    fraction = min(max(fraction, 0.0), 1.0)
    weights = [(right - left) ** 2 for _, left, right in rows]
    goal, total = fraction * sum(weights), 0.0
    kept = []
    for row, weight in zip(reversed(rows), reversed(weights)):
        if total >= goal - 1e-9:
            break
        kept.append(row)
        total += weight
    return kept


def mixed_color(contents: dict[str, int], colors: dict[str, tuple[int, int, int]]):
    total = sum(contents.values())
    return tuple(
        round(sum(colors[i][c] * ul for i, ul in contents.items()) / total) for c in range(3)
    )


def draw_liquid(dst, rows, at, scale: int, color, alpha: int = 200) -> float | None:
    """Draw `rows` (from filled_rows) with the glass's top-left at `at`; returns the liquid
    surface's y on `dst`, or None when empty."""
    if not rows:
        return None
    x0 = min(left for _, left, _ in rows)
    width = max(right for _, _, right in rows) - x0
    top = min(y for y, _, _ in rows)
    layer = pygame.Surface((round(width * scale) + 1, (len(rows) + 1) * scale), pygame.SRCALPHA)
    for y, left, right in rows:
        box = ((left - x0) * scale, (y - top) * scale, (right - left) * scale, scale)
        pygame.draw.rect(layer, (*color, alpha), box)
    dst.blit(layer, (at[0] + x0 * scale, at[1] + top * scale))
    return at[1] + top * scale
