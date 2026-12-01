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


def share_below(rows, y: float) -> float:
    """The share of a glass's volume (its rows weighted as in filled_rows) from `y` down."""
    total = sum((right - left) ** 2 for _, left, right in rows)
    below = sum((right - left) ** 2 for row, left, right in rows if row >= y)
    return below / total if total else 0.0


def wet_fraction(liquid_ul: int, ice_ul: int, capacity_ul: int, heap: float) -> float:
    """How full a vessel looks, 0..1: its liquid first fills the gaps in its ice (heaped up
    to `heap` of its volume), then rises over it, reaching the rim just as it overflows
    (liquid + ice = capacity)."""
    heap = max(heap, ice_ul / capacity_ul)
    gaps = heap * capacity_ul - ice_ul
    if liquid_ul <= gaps:
        return heap * liquid_ul / gaps if gaps else 0.0
    return min(heap + (liquid_ul - gaps) / capacity_ul, 1.0)


def mixed_color(contents: dict[str, int], colors: dict[str, tuple[int, int, int]]):
    total = sum(contents.values())
    return tuple(
        round(sum(colors[i][c] * ul for i, ul in contents.items()) / total) for c in range(3)
    )


def draw_liquid(dst, rows, at, scale: int, color, surface=None, alpha: int = 200) -> None:
    """Draw `rows` (from filled_rows) with the glass's top-left at `at`. A full glass also
    fills its `surface` oval (x, y, w, h), edged. One layer, so they blend as one liquid."""
    if not rows:
        return
    shapes = [(left, y, right - left, 1) for y, left, right in rows] + [surface] * bool(surface)
    x0, y0 = min(x for x, _, _, _ in shapes), min(y for _, y, _, _ in shapes)
    x1, y1 = max(x + w for x, _, w, _ in shapes), max(y + h for _, y, _, h in shapes)
    size = (round((x1 - x0) * scale) + 1, round((y1 - y0) * scale) + 1)
    layer = pygame.Surface(size, pygame.SRCALPHA)

    def box(x, y, w, h):
        return ((x - x0) * scale, (y - y0) * scale, w * scale, h * scale)

    for y, left, right in rows:
        pygame.draw.rect(layer, (*color, alpha), box(left, y, right - left, 1))
    if surface:
        oval = pygame.Rect(box(*surface))  # edged as a ring: a thin outline breaks up
        pygame.draw.ellipse(layer, (*shade(color), alpha), oval)
        pygame.draw.ellipse(layer, (*color, alpha), oval.inflate(-2 * scale, -2 * scale))
    dst.blit(layer, (at[0] + x0 * scale, at[1] + y0 * scale))


BRIM_FROM = 0.9  # an opaque vessel this full shows its liquid at the rim
PUDDLE_MIN, PUDDLE_PER_ML, PUDDLE_MAX = 16, 1.5, 110  # display px wider than the vessel


def brim(fraction: float) -> float:
    """How much of an opaque vessel's opening shows liquid, 0..1: none below BRIM_FROM full,
    half the opening at BRIM_FROM, all of it when full."""
    if fraction < BRIM_FROM:
        return 0.0
    return 0.5 + 0.5 * min((fraction - BRIM_FROM) / (1 - BRIM_FROM), 1.0)


def shade(color) -> tuple[int, int, int]:
    """A liquid's edge colour: darker, so a clear spirit still shows (flat cartoon outline)."""
    return tuple(round(c * 0.6) for c in color)


def puddle_width(spilled_ul: int) -> float:
    """How much wider than the vessel's foot a puddle is, in display px: it grows with what
    spilled, up to PUDDLE_MAX."""
    return min(PUDDLE_MIN + spilled_ul / 1000 * PUDDLE_PER_ML, PUDDLE_MAX)


def draw_puddle(dst, center, width: float, color, scale: int = 1, alpha: int = 120) -> None:
    """A flat puddle on the counter, `width` wide on `dst` and a sixth as tall, edged."""
    w, h = max(round(width), 2), max(round(width / 6), 1)
    layer = pygame.Surface((w, h), pygame.SRCALPHA)
    pygame.draw.ellipse(layer, (*color, alpha), layer.get_rect())
    pygame.draw.ellipse(layer, (*shade(color), 230), layer.get_rect(), scale)
    dst.blit(layer, layer.get_rect(center=(round(center[0]), round(center[1]))))
