"""The node that shows a line of text."""

import re
import time
from collections.abc import Sequence
from itertools import pairwise
from typing import get_args

import numpy as np
import pytest
from pydantic import ValidationError

from ledfx.effect_builder import letters
from ledfx.effect_builder.drawing import TextDrawer
from ledfx.effect_builder.frame import Floats, Grid, Image, Moment
from ledfx.effect_builder.letters import TALLEST, draw_letters, words_from_the_left
from ledfx.effect_builder.node_types import Font, TextParams
from ledfx.effects.utils.words import FONT_MAPPINGS

MATRIX = Grid(16, 64)
STRIP = Grid(1, 128)
RED_TO_BLUE = "linear-gradient(90deg, #ff0000 0%, #0000ff 100%)"
HEBREW = "\u05e9\u05dc\u05d5\u05dd \u05d9\u05d5\u05dd"


def _moment(grid: Grid, passed: float = 0) -> Moment:
    return Moment(grid, passed, frozenset(), np.zeros(24, np.float32), {}, {})


def _draw(
    grid: Grid = MATRIX,
    *,
    drawer: TextDrawer | None = None,
    passed: float = 0,
    **settings: object,
) -> Image:
    params = TextParams.model_validate(settings)
    return (drawer or TextDrawer()).draw(params, _moment(grid, passed), {})


def _lit(image: Image, grid: Grid = MATRIX) -> Floats:
    assert image.covers is not None
    return np.broadcast_to(image.covers, (grid.rows, grid.columns))


def _middle(numbers: Floats) -> float:
    """Where along numbers the light is, on average."""
    return float((numbers * np.arange(len(numbers))).sum() / numbers.sum())


def _across(image: Image) -> float:
    """Where the text is, in columns from the left."""
    return _middle(_lit(image).sum(axis=0))


# ---- the letters


@pytest.mark.parametrize("font", get_args(Font))
def test_every_font_fits_its_line(font: Font) -> None:
    line = draw_letters("Hxg", font, 32)
    assert line.covers.shape[0] == 32
    assert line.covers.max() > 200
    assert line.covers.any(axis=1).sum() >= 16  # they use the height there is


def test_the_fonts_are_those_of_ledfx() -> None:
    assert set(get_args(Font)) == set(FONT_MAPPINGS)


def test_a_line_begins_and_ends_with_its_letters() -> None:
    covers = draw_letters("  Hi  there ", "Roboto Bold", 32).covers
    assert covers[:, 0].any()
    assert covers[:, -1].any()


def test_words_that_are_read_from_the_right_begin_there() -> None:
    first, second = HEBREW.split()
    line = draw_letters(HEBREW, "Roboto Bold", 32)
    assert line.from_the_right
    assert not draw_letters("Hi", "Roboto Bold", 32).from_the_right
    alone = draw_letters(first, "Roboto Bold", 32).covers
    np.testing.assert_array_equal(line.covers[:, -alone.shape[1] :], alone)
    alone = draw_letters(second, "Roboto Bold", 32).covers
    np.testing.assert_array_equal(line.covers[:, : alone.shape[1]], alone)


SHALOM, OLAM = "\u05e9\u05dc\u05d5\u05dd", "\u05e2\u05d5\u05dc\u05dd"  # hello, world
SALAM = "\u0633\u0644\u0627\u0645"


@pytest.mark.parametrize(
    ("text", "from_the_left"),
    [
        ("Hello New York", ["Hello", "New", "York"]),
        (f"{SHALOM} {OLAM}", [OLAM, SHALOM]),
        (f"{SHALOM} New York", ["New", "York", SHALOM]),
        (f"{SHALOM} New York {OLAM}", [OLAM, "New", "York", SHALOM]),
        # A number after English goes with it, one after Hebrew stands alone.
        (f"{SHALOM} Route 66 {OLAM}", [OLAM, "Route", "66", SHALOM]),
        (f"{SHALOM} 2026 New York", ["New", "York", "2026", SHALOM]),
        (f"{SHALOM} 12 34 {OLAM}", [OLAM, "34", "12", SHALOM]),
        (f"{SALAM} \u0661\u0662 {SALAM}!", [f"{SALAM}!", "\u0661\u0662", SALAM]),
        # Hebrew in an English line.
        (f"Say {SHALOM} {OLAM} now", ["Say", OLAM, SHALOM, "now"]),
        (f"Say {SHALOM} 12 now", ["Say", "12", SHALOM, "now"]),
        ("Say 12 now", ["Say", "12", "now"]),
        # A sign goes with the words around it, or else with the line.
        (f"{SHALOM} rock & roll", ["rock", "&", "roll", SHALOM]),
        (f"{SHALOM} & {OLAM}", [OLAM, "&", SHALOM]),
        (f"{SHALOM} - LedFx", ["LedFx", "-", SHALOM]),
        (f"LedFx - {SHALOM}", ["LedFx", "-", SHALOM]),
        ("12 - 34", ["12", "-", "34"]),
        ("& &", ["&", "&"]),
        ("  ", []),
        # The last letter of a word says what follows it.
        (f"ab{SHALOM} 12 {OLAM}", [f"ab{SHALOM}", OLAM, "12"]),
        # Arabic numbers stand from the right, whatever is around them.
        ("Say \u0661 \u0662 now", ["Say", "\u0662", "\u0661", "now"]),
    ],
)
def test_words_stand_in_the_order_of_their_direction(
    text: str, from_the_left: list[str]
) -> None:
    assert words_from_the_left(text) == from_the_left


# ---- the text that is taken


@pytest.mark.parametrize("text", ["", "a" * 201, "two\nlines", "a\tb", "a\u2028b", 5])
def test_a_text_is_one_line_of_1_to_200_characters(text: object) -> None:
    with pytest.raises(ValidationError):
        TextParams.model_validate({"text": text})


def test_a_client_sees_in_the_schema_what_a_line_is() -> None:
    line = re.compile(TextParams.model_json_schema()["properties"]["text"]["pattern"])
    assert line.search("Hi there")
    assert not line.search("two\nlines")


@pytest.mark.parametrize(
    "text", [" ", "\u200b", "\U0001f600", "\ufffd", "e\u0301\u0301", HEBREW, "W" * 200]
)
@pytest.mark.parametrize("grid", [Grid(1, 1), Grid(5, 1), STRIP, MATRIX])
def test_any_text_can_be_drawn(text: str, grid: Grid) -> None:
    covers = _lit(_draw(grid, text=text), grid)
    assert covers.min() >= 0
    assert covers.max() <= 1


def test_a_text_that_is_no_text_is_refused_and_not_drawn() -> None:
    with pytest.raises(ValidationError):
        TextParams.model_validate({"text": "\ud800"})


# ---- where it is


def test_a_text_that_stands_has_its_middle_where_it_is_put() -> None:
    for x in (0.25, 0.5, 0.75):
        lit = _lit(_draw(text="HOH", font="Roboto Bold", speed=0, size=0.5, x=x))
        assert _middle(lit.sum(axis=0)) == pytest.approx(x * 64 - 0.5, abs=1)
    for y in (0.25, 0.75):
        lit = _lit(_draw(text="HOH", font="Roboto Bold", speed=0, size=0.5, y=y))
        assert _middle(lit.sum(axis=1)) == pytest.approx(y * 16 - 0.5, abs=1)


def test_a_text_that_stands_is_there_once() -> None:
    lit = _lit(_draw(text="I", speed=0, size=0.5, gap=0)).any(axis=0)
    assert np.flatnonzero(lit)[-1] - np.flatnonzero(lit)[0] < 8


@pytest.mark.parametrize("rows", [8, 9])
def test_a_text_that_stands_is_sharp(rows: int) -> None:
    """On whole pixels, as the font has it."""
    grid, font = Grid(rows, 33), "Press Start 2P"
    lit = _lit(_draw(grid, text="LedFx", font=font, speed=0, size=8 / rows), grid)
    assert set(np.unique(lit)) == {0, 1}


def test_letters_as_high_as_the_light() -> None:
    lit = _lit(_draw(text="H", font="Press Start 2P", speed=0))
    assert lit.any(axis=1).sum() >= 14
    half = _lit(_draw(text="H", font="Press Start 2P", speed=0, size=0.5))
    assert half.any(axis=1).sum() == pytest.approx(lit.any(axis=1).sum() / 2, abs=1)


def test_a_text_moves_as_it_is_read() -> None:
    for text, forwards in (("Hi", -1), (HEBREW[:2], 1)):
        for speed in (0.1, -0.1):
            drawer = TextDrawer(moved=-0.3)  # well inside the light
            before, after = (
                _draw(drawer=drawer, passed=passed, text=text, speed=speed, size=0.5)
                for passed in (0, 0.5)
            )
            moved = _across(after) - _across(before)
            assert moved == pytest.approx(3.2 * forwards * np.sign(speed), abs=0.1)


def test_a_text_that_moves_starts_with_its_beginning() -> None:
    lit = _lit(_draw(text="LedFx makes light", speed=0.2)).any(axis=0)
    assert np.flatnonzero(lit)[0] <= 1
    lit = _lit(_draw(text=HEBREW * 3, speed=0.2)).any(axis=0)
    assert np.flatnonzero(lit)[-1] >= 62


def test_how_far_a_text_has_moved_stays_a_small_number() -> None:
    """A large one would make its movement rough after some hours."""
    drawer = TextDrawer()
    for _ in range(50):
        _draw(drawer=drawer, passed=100, text="Hi", speed=5)
    assert abs(drawer.moved) < 3


def test_the_speed_is_in_widths_of_the_light() -> None:
    drawer = TextDrawer()
    before, after = (
        _draw(drawer=drawer, passed=passed, text="I", speed=-0.25, size=0.5)
        for passed in (0, 1)
    )
    assert _across(after) - _across(before) == pytest.approx(16, abs=0.1)


@pytest.mark.parametrize("grid", [MATRIX, Grid(300, 200)], ids=["drawn", "enlarged"])
@pytest.mark.parametrize("gap", [0, 0.2])
def test_a_text_that_moves_moves_smoothly(grid: Grid, gap: float) -> None:
    """By parts of a pixel, and with no jump where it begins again."""
    drawer = TextDrawer()
    frames = [
        _lit(
            _draw(grid, drawer=drawer, passed=0.02, text="Fx", speed=0.1, gap=gap), grid
        ).sum(axis=0)
        for _ in range(800)
    ]
    steps = [float(np.abs(b - a).sum()) for a, b in pairwise(frames)]
    assert min(steps) > 0
    assert max(steps) < 2.5 * float(np.median(steps))


def test_a_speed_that_comes_to_0_stops_the_text_where_it_is() -> None:
    """Also when it only passes through 0 on its way."""
    params = TextParams.model_validate(
        {"text": "I", "size": 0.5, "speed": {"follow": "bass", "from": -1, "to": 1}}
    )
    drawer = TextDrawer(moved=-0.5)
    places: list[float] = []
    for speed in (0.2, 0.1, 0.0, 0.0, -0.1, -0.2):
        worked_out = {id(params.speed): np.float32(speed)}
        moment = Moment(
            MATRIX, 0.1, frozenset(), np.zeros(24, np.float32), worked_out, {}
        )
        places.append(_across(drawer.draw(params, moment, {})))
    steps = np.diff(places)
    np.testing.assert_allclose(steps, [-0.64, 0, 0, 0.64, 1.28], atol=0.05)


def test_the_gap_is_between_the_end_and_the_next_beginning() -> None:
    lit = _lit(_draw(text="II", size=0.5, speed=0.1, gap=0.25)).any(axis=0)
    places = np.flatnonzero(lit)
    dark = np.diff(places) - 1
    assert dark.max() == pytest.approx(16, abs=1)


def test_a_change_of_the_text_keeps_the_place() -> None:
    drawer = TextDrawer()
    _draw(drawer=drawer, passed=0.7, text="Left", speed=0.3)
    moved = drawer.moved
    _draw(drawer=drawer, text="Right", speed=0.3)
    assert drawer.moved == pytest.approx(moved)


# ---- its colours


def test_the_colours_go_along_the_text() -> None:
    image = _draw(text="HOH", size=0.5, speed=0, gradient=RED_TO_BLUE)
    lit = np.flatnonzero(_lit(image).max(axis=0))
    color = np.broadcast_to(image.color, (16, 64, 3)).max(axis=0)
    first, last = color[lit[0]], color[lit[-1]]
    assert first[0] > first[2]
    assert last[2] > last[0]


def test_it_is_a_mask_of_its_letters() -> None:
    image = _draw(text="O", font="Roboto Black", speed=0)
    np.testing.assert_allclose(
        np.broadcast_to(image.strength, (16, 64)), _lit(image), atol=1e-6
    )


# ---- on a strip


def test_a_strip_shows_how_much_of_each_column_is_letter() -> None:
    lit = _lit(_draw(STRIP, text="I I", font="Roboto Bold", speed=0), STRIP)[0]
    places = np.flatnonzero(lit)
    assert np.diff(places).max() > 1  # there is a gap between them
    assert 0.3 < lit.max() < 1


def test_the_letters_on_a_long_strip_are_as_wide_as_on_any() -> None:
    grid = Grid(1, 8000)
    lit = _lit(_draw(grid, text="H", speed=0), grid)[0]
    assert np.flatnonzero(lit).size == pytest.approx(1000 * 7 / 8, rel=0.1)


# ---- what it costs


def test_a_large_light_gets_enlarged_letters(monkeypatch: pytest.MonkeyPatch) -> None:
    heights: list[int] = []
    draw = letters.draw_letters

    def noted(text: str, font: Font, height: int) -> letters.Letters:
        heights.append(height)
        return draw(text, font, height)

    monkeypatch.setattr("ledfx.effect_builder.drawing.draw_letters", noted)
    grid = Grid(400, 300)
    lit = _lit(_draw(grid, text="H", font="Press Start 2P", speed=0), grid)
    assert heights == [TALLEST]
    assert lit.any(axis=1).sum() > 330


def test_letters_are_drawn_once(monkeypatch: pytest.MonkeyPatch) -> None:
    drawn: list[Sequence[object]] = []
    draw = letters.draw_letters

    def noted(text: str, font: Font, height: int) -> letters.Letters:
        drawn.append((text, font, height))
        return draw(text, font, height)

    monkeypatch.setattr("ledfx.effect_builder.drawing.draw_letters", noted)
    drawer = TextDrawer()
    for _ in range(5):
        _draw(drawer=drawer, passed=0.02, text="Once")
    _draw(drawer=drawer, passed=0.02, text="Twice")
    assert [text for text, *_ in drawn] == ["Once", "Twice"]


def test_drawn_letters_are_shared_so_they_can_not_be_changed() -> None:
    drawn = draw_letters("Shared", "Roboto Bold", 16)
    assert draw_letters("Shared", "Roboto Bold", 16) is drawn
    for part in (drawn.covers, drawn.on_a_strip):
        with pytest.raises(ValueError, match="read-only"):
            part[0] = 0


def test_a_long_text_costs_no_more_than_a_short_one() -> None:
    def fastest(text: str) -> float:
        drawer = TextDrawer()
        times: list[float] = []
        for _ in range(30):
            began = time.perf_counter()
            _draw(drawer=drawer, passed=0.02, text=text)
            times.append(time.perf_counter() - began)
        return min(times)

    assert fastest("W" * 200) < 3 * fastest("W" * 10)
