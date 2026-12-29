"""Draw the animations and the test pattern that come with LedFx.

Usage:
    uv run python tools/draw_pictures.py

They are LedFx's own work: every shape comes from the formulas below, and every random
number from a fixed seed, so each run gives the same pictures. An animation is a loop of
32 frames, with a beat at each eighth one, on black; the heart is see-through around. What is in it is large enough for
a matrix of 16x16, and nothing in it flashes. tests/test_own_pictures.py checks that.
"""

import math
import random
from collections.abc import Callable
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from PIL import Image

FOLDER = Path(__file__).resolve().parents[1] / "ledfx_assets" / "gifs"
SIZE = 64  # in the units of the shapes
PIXELS = 2 * SIZE  # the Image effect doesn't enlarge a picture for a larger matrix
FRAMES = 32
BEATS = 4
FRAME_MS = 80

Plane = NDArray[np.float64]  # a number for each pixel
Canvas = NDArray[np.float64]  # red, green, blue (and how solid) of a pixel, 0 to 1
Color = tuple[float, float, float]
Point = tuple[float, float]

Y, X = (np.mgrid[0:PIXELS, 0:PIXELS] + 0.5) * SIZE / PIXELS  # each pixel's middle


# ---- Shapes: how much of each pixel they cover, 0 to 1


def disc(center: Point, radius: float) -> Plane:
    return np.clip(radius - np.hypot(X - center[0], Y - center[1]) + 0.5, 0, 1)


def ring(center: Point, across: float, down: float, width: float) -> Plane:
    """The edge of an ellipse."""
    far = np.hypot((X - center[0]) / across, (Y - center[1]) / down)
    return np.clip(width / 2 + 0.5 - np.abs(far - 1) * min(across, down), 0, 1)


def line(start: Point, end: Point, width: float) -> Plane:
    """With round ends."""
    along = (end[0] - start[0], end[1] - start[1])
    length = along[0] ** 2 + along[1] ** 2
    place = ((X - start[0]) * along[0] + (Y - start[1]) * along[1]) / max(length, 1e-9)
    place = np.clip(place, 0, 1)
    far = np.hypot(X - start[0] - place * along[0], Y - start[1] - place * along[1])
    return np.clip(width / 2 - far + 0.5, 0, 1)


def box(left: float, top: float, right: float, bottom: float) -> Plane:
    across = np.clip(np.minimum(X - left, right - X) + 0.5, 0, 1)
    down = np.clip(np.minimum(Y - top, bottom - Y) + 0.5, 0, 1)
    return across * down


def below(edge: Plane) -> Plane:
    return np.clip(Y - edge + 0.5, 0, 1)


# ---- Colors


def hue(turn: float | Plane, brightness: float | Plane = 1.0) -> Canvas:
    """A strong color of the rainbow: 0 is red, 1/3 green, 2/3 blue."""
    parts = [
        np.clip(np.abs((np.asarray(turn) + shift) % 1 * 6 - 3) - 1, 0, 1)
        for shift in (0, 2 / 3, 1 / 3)
    ]
    return np.stack([part * brightness for part in parts], axis=-1)


def black() -> Canvas:
    return np.zeros((PIXELS, PIXELS, 3))


def paint(canvas: Canvas, cover: Plane, color: Color | Canvas) -> None:
    """Lay a shape over what is there."""
    canvas += cover[..., None] * (np.asarray(color) - canvas)


def glow(canvas: Canvas, light: Plane, color: Color | Canvas) -> None:
    """Add a shape as light: what is brighter stays."""
    np.maximum(canvas, light[..., None] * np.asarray(color), out=canvas)


def see_through(canvas: Canvas, cover: Plane) -> Canvas:
    """What was painted on black, with the black taken out: it looks the same on LEDs,
    and lets what is behind it show in an effect of one's own."""
    share = np.maximum(cover, 1e-6)[..., None]
    return np.concatenate([canvas / share, cover[..., None]], axis=-1)


# ---- The animations. Each gets the time in the loop, 0 to 1.


def wave(turns: float) -> float:
    return math.sin(2 * math.pi * turns)


def beat_of(time: float) -> float:
    """1 on a beat, and then softly down to 0."""
    since = time * BEATS % 1
    if since > 0.8:  # up again before the next one, not at once
        return 0.5 - 0.5 * math.cos((since - 0.8) / 0.2 * math.pi)
    return (1 - since / 0.8) ** 2


_chance = random.Random(7)
_HILLS = np.array(
    [[[_chance.random() for _ in range(16)] for _ in range(16)] for _ in range(2)]
)


def _noise(layer: int, across: Plane, down: Plane) -> Plane:
    """Soft random hills, the same again after 16 steps in each direction."""
    left, top = np.floor(across).astype(int), np.floor(down).astype(int)
    x, y = across - left, down - top
    x, y = x * x * (3 - 2 * x), y * y * (3 - 2 * y)
    hills = _HILLS[layer]

    def at(row: NDArray[np.int64], column: NDArray[np.int64]) -> Plane:
        return hills[row % 16, column % 16]

    upper = at(top, left) * (1 - x) + at(top, left + 1) * x
    lower = at(top + 1, left) * (1 - x) + at(top + 1, left + 1) * x
    return upper * (1 - y) + lower * y


def flame(time: float) -> Canvas:
    up = 1 - Y / SIZE
    sway = 5 * up * np.sin(2 * np.pi * (time * 2 - up * 0.9))
    aside = np.abs(X - SIZE / 2 - sway) / (SIZE / 2)
    rough = 0.65 * _noise(0, X / 9, Y / 11 + time * 16) + 0.35 * _noise(
        1, X / 5, Y / 7 + time * 16
    )
    heat = 1.42 - 1.3 * up - 1.9 * aside * (0.62 + up) + 1.05 * (rough - 0.5)
    heat = np.clip(heat, 0, 1)
    canvas = black()
    canvas[..., 0] = np.clip(heat * 2.6, 0, 1)
    canvas[..., 1] = np.clip(heat * 1.7 - 0.62, 0, 0.88)
    canvas[..., 2] = np.clip(heat * 2.2 - 1.75, 0, 0.45)
    return canvas


def waves(time: float) -> Canvas:
    canvas = black()
    rows = [
        (0.80, 20, 1, 5.0),
        (0.62, 30, -1, 4.5),
        (0.5, 40, 1, 4.0),
        (0.36, 51, -1, 3.5),
    ]
    for number, (color, height, direction, swing) in enumerate(rows):
        swing *= 1 + 0.35 * math.cos(2 * math.pi * (time * BEATS / 2 + number / 4))
        turns = X / SIZE * (1 + number % 2) - direction * time * (1 + number % 2)
        edge = height + swing * np.sin(2 * np.pi * (turns + number * 0.23))
        depth = np.clip((Y - edge) / 14, 0, 1)
        paint(canvas, below(edge), hue(color, 0.62 - 0.5 * depth))
        paint(canvas, below(edge) * (1 - below(edge + 3)), hue(color))
    return canvas


def disc_turning(time: float) -> Canvas:
    canvas = black()
    middle = (SIZE / 2, SIZE / 2)
    far = np.hypot(X - middle[0], Y - middle[1])
    turn = np.arctan2(Y - middle[1], X - middle[0]) / (2 * np.pi) - time
    spokes = 0.5 + 0.5 * np.cos(2 * np.pi * (turn * 2 - far / 50))
    paint(canvas, disc(middle, 30), hue(turn + far / 90, 0.45 + 0.55 * spokes))
    paint(canvas, disc(middle, 11), (0, 0, 0))
    grown = 5.5 + 2 * beat_of(time)
    paint(canvas, disc(middle, grown), (1, 1, 1))
    return canvas


def rain(time: float) -> Canvas:
    canvas = black()
    surface = 34
    chance = random.Random(11)
    paint(canvas, box(-1, surface, SIZE + 1, SIZE + 1), (0.0, 0.05, 0.22))
    drops = 10
    for number in range(drops):
        x = 7 + (number * 27 + chance.random() * 8) % 51
        y = surface + 5 + chance.random() * 20
        color = hue(0.47 + 0.18 * chance.random())
        age = (time - number / drops) % 1
        if age < 0.3:  # it falls
            tip = -8 + (y + 8) * (age / 0.3)
            paint(canvas, line((x, tip - 7), (x, tip), 3), color)
        else:
            grown = (age - 0.3) / 0.7
            for late in (0, 0.22):
                size = grown - late
                if size > 0:
                    light = ring((x, y), 2 + 19 * size, 1.4 + 7.5 * size, 2.2)
                    light *= below(np.full_like(Y, surface))
                    glow(canvas, light * (1 - grown) ** 1.2, color)
    return canvas


def _heart(size: float) -> Plane:
    """How far inside a heart each pixel is, in pixels: below 0 it is outside."""
    x = np.abs(X - SIZE / 2) / size
    y = (SIZE / 2 + 0.06 * size - Y) / size
    # Two half circles over a corner that points down
    top = 0.5 - np.hypot(x - 0.46, y - 0.28)
    side = (y + 0.92 - x * 1.06) / math.hypot(1, 1.06)
    lower = np.minimum(side, 0.36 - y)
    return np.maximum(top, np.where(x < 0.94, lower, -1)) * size


def heart(time: float) -> Canvas:
    canvas = black()
    since = time * BEATS % 1
    outline = _heart(20 + 15 * since)
    light = np.clip(2.0 - np.abs(outline), 0, 1) * (1 - since) ** 0.8
    light *= min(1, since * 5)
    glow(canvas, light, hue(0.80 + 0.1 * wave(time)))
    size = 19 + 6 * beat_of(time)
    solid = np.clip(_heart(size) + 0.5, 0, 1)
    shade = np.clip(0.72 + 0.28 * (SIZE / 2 - Y) / size + 0.1, 0.35, 1)
    color = np.stack([shade, 0.02 * shade, 0.16 * shade], axis=-1)
    paint(canvas, solid, color)
    shine = disc((SIZE / 2 - 0.5 * size, SIZE / 2 - 0.36 * size), 0.13 * size)
    paint(canvas, shine, (1, 0.75, 0.8))
    return see_through(canvas, solid + (1 - solid) * light)


def moonrise(time: float) -> Canvas:
    canvas = black()
    chance = random.Random(5)
    for number in range(12):
        place = (4 + (number * 23) % 57 + chance.random() * 3, 3 + chance.random() * 36)
        twinkle = 0.7 + 0.3 * wave(time * chance.choice((1, 2)) + chance.random())
        glow(canvas, disc(place, 1.9), hue(0.5 + 0.12 * chance.random(), twinkle))
    way = math.pi * (1.16 * time - 0.08)
    moon = (SIZE / 2 - 27 * math.cos(way), 64 - 46 * math.sin(way))
    far = np.hypot(X - moon[0], Y - moon[1])
    paint(canvas, disc(moon, 14.5), (0, 0, 0))
    glow(canvas, np.clip(1 - (far - 11) / 9, 0, 1) * 0.32, (1.0, 0.55, 0.1))
    paint(canvas, disc(moon, 11), (1.0, 0.86, 0.42))
    for aside, down, size in ((-4, -3, 2.6), (3.5, 2, 3.2), (-2.5, 5, 1.8)):
        paint(canvas, disc((moon[0] + aside, moon[1] + down), size), (0.8, 0.52, 0.16))
    hills = 53 - 5 * np.sin(X / SIZE * 2 * np.pi + 0.6) - 2 * np.sin(X / 7)
    paint(canvas, below(hills), (0, 0, 0))
    paint(canvas, below(hills) * (1 - below(hills + 2.5)), (0.25, 0.1, 0.85))
    paint(canvas, below(hills + 2.5), (0.06, 0.02, 0.24))
    return canvas


def fireworks(time: float) -> Canvas:
    canvas = black()
    chance = random.Random(3)
    rockets = [
        (18, 20, 0.0),
        (46, 17, 0.55),
        (32, 30, 0.14),
        (13, 36, 0.33),
        (50, 38, 0.86),
    ]
    for number, (x, y, color) in enumerate(rockets):
        age = (time - number / len(rockets)) % 1
        rise = 0.22
        start = (32 + (x - 32) * 0.55, SIZE + 4)
        if age < rise:
            gone = 1 - (1 - age / rise) ** 1.6
            tail = max(0, gone - 0.22)
            ends = [
                (start[0] + (x - start[0]) * at, start[1] + (y - start[1]) * at)
                for at in (tail, gone)
            ]
            glow(canvas, line(ends[0], ends[1], 2.4), (1.0, 0.75, 0.3))
            continue
        burst = (age - rise) / (1 - rise)
        reach = 1 - (1 - burst) ** 3
        light = min(1, burst / 0.12) * min(1, (1 - burst) / 0.55)
        for ray in range(12):
            angle = 2 * math.pi * (ray / 12 + chance.random() * 0.02)
            length = 17 if ray % 2 else 11
            fall = 7 * burst**2
            tip = (
                x + math.cos(angle) * length * reach,
                y + math.sin(angle) * length * reach + fall,
            )
            back = max(0, reach - 0.3)
            tail_end = (
                x + math.cos(angle) * length * back,
                y + math.sin(angle) * length * back + fall * 0.7,
            )
            tint = hue(color if ray % 2 else color + 0.1)
            glow(canvas, line(tail_end, tip, 2.4) * light * 0.6, tint)
            glow(canvas, disc(tip, 2.4) * light, tint)
    return canvas


def dancer(time: float) -> Canvas:
    """A figure of simple shapes between the bars of an equalizer."""
    canvas = black()
    for number in range(8):
        level = (
            0.5
            + 0.3 * wave(time * 2 + number * 0.37)
            + 0.2 * wave(time * 4 + number / 3)
        )
        left = 1 + number * 8
        for step in range(round(1 + level * 5)):
            top = 60 - step * 5
            paint(
                canvas,
                box(left, top, left + 6, top + 3),
                hue(0.62 + number * 0.03, 0.5),
            )
    side = wave(time * BEATS / 2)  # left on one beat, right on the next
    dip = abs(wave(time * BEATS / 2 + 0.25))
    hip = (32 + 4.5 * side, 38 + 3.5 * dip)
    neck = (32 - 2.5 * side, 21 + 3 * dip)
    head = (32 - 4.5 * side, 12.5 + 3 * dip)
    paint(canvas, line(neck, hip, 15), (0, 0, 0))
    for to in (-1, 1):
        foot = (32 + to * 11, 58)
        knee = ((hip[0] + foot[0]) / 2 + to * (2 + 4 * dip), 48 + 1.5 * dip)
        for start, end in ((hip, knee), (knee, foot)):
            paint(canvas, line(start, end, 8), (0, 0, 0))
            paint(canvas, line(start, end, 5), hue(0.52))
        lift = side * to
        shoulder = (neck[0] + to * 5, neck[1] + 2)
        elbow = (neck[0] + to * 14, neck[1] + 4 - 5 * lift)
        hand = (neck[0] + to * (18 - 2 * lift), neck[1] - 1 - 13 * lift)
        for start, end in ((shoulder, elbow), (elbow, hand)):
            paint(canvas, line(start, end, 4.5), hue(0.9))
    for step in range(5):  # the body: levels, one over the other
        at = (step + 0.3) / 4.6
        middle = (neck[0] + (hip[0] - neck[0]) * at, neck[1] + (hip[1] - neck[1]) * at)
        half = 6.5 - 0.9 * step + 1.0 * wave(time * BEATS + step / 5)
        cover = line((middle[0] - half, middle[1]), (middle[0] + half, middle[1]), 3.2)
        paint(canvas, cover, hue(0.02 + 0.07 * step))
    paint(canvas, disc(head, 6.2), (1.0, 0.85, 0.2))
    return canvas


ANIMATIONS: dict[str, Callable[[float], Canvas]] = {
    "dancer.webp": dancer,
    "disc.webp": disc_turning,
    "fireworks.webp": fireworks,
    "flame.webp": flame,
    "heart.webp": heart,
    "moonrise.webp": moonrise,
    "rain.webp": rain,
    "waves.webp": waves,
}

# The test pattern, a letter for each LED of a matrix of 16x16: an edge with a color
# for each side, the corners by number, an arrow that points up, seven colors and four
# steps of gray
TEST_PATTERN = """
rrrrrrrrrrrrrrrr
y......ww......g
y..w..wwww.ww..g
y.ww...ww....w.g
y..w...ww...w..g
y.www..ww..www.g
y..............g
ywwyyccggmmrrbbg
ywwyyccggmmrrbbg
y..............g
y.www.4321.w.w.g
y..ww.4321.www.g
y...w.4321...w.g
y.www.4321...w.g
y..............g
bbbbbbbbbbbbbbbb
"""
TEST_COLORS: dict[str, Color] = {
    ".": (0, 0, 0),
    "w": (1, 1, 1),
    "r": (1, 0, 0),
    "y": (1, 1, 0),
    "g": (0, 1, 0),
    "c": (0, 1, 1),
    "b": (0, 0, 1),
    "m": (1, 0, 1),
    "4": (0.8, 0.8, 0.8),
    "3": (0.5, 0.5, 0.5),
    "2": (0.25, 0.25, 0.25),
    "1": (0.1, 0.1, 0.1),
}


def test_pattern() -> Image.Image:
    """Large, since the Image effect only makes a picture smaller."""
    rows = [[TEST_COLORS[letter] for letter in row] for row in TEST_PATTERN.split()]
    return as_picture(np.array(rows, dtype=np.float64).repeat(32, 0).repeat(32, 1))


def frames_of(draw: Callable[[float], Canvas]) -> list[Image.Image]:
    return [as_picture(draw(number / FRAMES)) for number in range(FRAMES)]


def as_picture(canvas: Canvas) -> Image.Image:
    return Image.fromarray(np.rint(np.clip(canvas, 0, 1) * 255).astype(np.uint8))


def main() -> None:
    for name, draw in ANIMATIONS.items():
        first, *others = frames_of(draw)
        first.save(
            FOLDER / name,
            save_all=True,
            append_images=others,
            duration=FRAME_MS,
            loop=0,
            lossless=True,
            quality=100,
            method=4,
        )
    test_pattern().save(FOLDER / "test-pattern.png", optimize=True)


if __name__ == "__main__":
    main()
