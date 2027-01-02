import itertools
import random
from collections.abc import Set as AbstractSet

import numpy as np
import pytest
from pydantic import BaseModel

from ledfx.effect_builder.drawing import (
    DRAWERS,
    BarsDrawer,
    Drawer,
    GradientDrawer,
    LayerDrawer,
    NoiseDrawer,
    ShapeDrawer,
    SolidDrawer,
    SparksDrawer,
    SpectrumDrawer,
    WavesDrawer,
)
from ledfx.effect_builder.formula import Numbers
from ledfx.effect_builder.frame import (
    Floats,
    Grid,
    Image,
    Moment,
    color_table,
    look_up,
)
from ledfx.effect_builder.node_types import NODE_TYPES, LayerParams, Params, SolidParams
from ledfx.effect_builder.parameters import ByFormula
from ledfx.effect_builder.pictures import Picture, Size
from ledfx.effect_builder.sources import SourceName

STRIP = Grid(1, 100)
MATRIX = Grid(20, 40)
BLACK_TO_WHITE = "linear-gradient(90deg, #000000 0%, #ffffff 100%)"
SILENCE: Floats = np.zeros(24, np.float32)
# The gradients that settings have unless told otherwise are palette ids.
PALETTE = {
    "grd_0000000001": "linear-gradient(90deg, #ff0000 0%, #00ff00 50%, #0000ff 100%)",
    "grd_0000000004": "linear-gradient(90deg, #000040 0%, #00ffff 100%)",
}

_PIXELS = np.random.default_rng(3).integers(0, 256, (2, 33, 21, 4), np.uint8)
_PIXELS[..., :3] = np.minimum(_PIXELS[..., :3], _PIXELS[..., 3:])
PICTURE = Picture(
    33,
    21,
    (Size(_PIXELS, _PIXELS.mean(axis=1, dtype=np.float32) / np.float32(255)),),
    np.array([0.1, 0.2]),
)


def _moment(
    grid: Grid,
    passed: float = 0,
    hits: AbstractSet[SourceName] = frozenset(),
    spectrum: Floats = SILENCE,
    worked_out: dict[int, Numbers] | None = None,
    bar: float | None = None,
) -> Moment:
    return Moment(
        grid,
        passed,
        hits,
        spectrum,
        worked_out or {},
        PALETTE,
        {"a.png": PICTURE},
        bar,
    )


def _params(node_type: str, **settings: object) -> Params:
    return NODE_TYPES[node_type].params.model_validate(settings)


def _draw(drawer: Drawer, node_type: str, moment: Moment, **settings: object) -> Image:
    return drawer.draw(_params(node_type, **settings), moment, {})


def _color(image: Image, grid: Grid) -> Floats:
    return np.broadcast_to(image.color, (grid.rows, grid.columns, 3))


def _covers(image: Image, grid: Grid) -> Floats:
    covers = np.float32(1) if image.covers is None else image.covers
    return np.broadcast_to(covers, (grid.rows, grid.columns))


# ---- the grid --------------------------------------------------------------


def test_places_are_the_middles_of_the_pixels() -> None:
    np.testing.assert_allclose(Grid(1, 4).x, [[0.125, 0.375, 0.625, 0.875]])
    assert Grid(1, 1).x == 0.5
    assert Grid(1, 9).y == 0.5


@pytest.mark.parametrize("angle", [0, 30, 45, 90, 135, 180, 270, 300, 360])
def test_a_line_across_a_matrix_goes_from_0_to_1(angle: float) -> None:
    along = np.broadcast_to(MATRIX.along(angle), (20, 40))
    pixel = 1 / MATRIX.pixels_along(angle)
    assert 0 <= along.min() <= pixel
    assert 1 - pixel <= along.max() <= 1


def test_a_strip_has_one_direction() -> None:
    np.testing.assert_array_equal(STRIP.along(90), STRIP.x)


# ---- generators ------------------------------------------------------------


def test_a_color() -> None:
    image = _draw(SolidDrawer(), "solid", _moment(STRIP), color="#ff8000")
    np.testing.assert_allclose(_color(image, STRIP)[0, 50], [1, 128 / 255, 0])
    assert image.covers is None


def test_brightness_can_differ_from_pixel_to_pixel() -> None:
    params = _params("solid", brightness={"formula": "x"})
    assert isinstance(params, SolidParams)
    brightness = params.brightness
    assert isinstance(brightness, ByFormula)
    moment = _moment(STRIP, worked_out={id(brightness): STRIP.x})
    image = SolidDrawer().draw(params, moment, {})
    np.testing.assert_allclose(_color(image, STRIP)[..., 0], STRIP.x)


def test_a_gradient_is_drawn_as_css_does() -> None:
    image = _draw(GradientDrawer(), "gradient", _moment(STRIP), gradient=BLACK_TO_WHITE)
    np.testing.assert_allclose(_color(image, STRIP)[0, :, 1], STRIP.x[0], atol=1e-3)


def test_a_gradient_that_starts_late_begins_with_its_first_color() -> None:
    table = color_table("linear-gradient(90deg, #ff0000 50%, #0000ff 100%)")
    np.testing.assert_allclose(table[0], [1, 0, 0])
    np.testing.assert_allclose(table[768], [0.5, 0, 0.5], atol=1e-2)


def test_a_table_of_colors_is_shared_so_it_can_not_be_changed() -> None:
    table = color_table(BLACK_TO_WHITE)
    assert color_table(BLACK_TO_WHITE) is table
    with pytest.raises(ValueError, match="read-only"):
        table[0] = 1


def test_a_place_outside_a_table_has_the_nearest_color() -> None:
    colors = look_up(color_table(BLACK_TO_WHITE), np.array([-0.1, 1, 9], np.float32))
    np.testing.assert_array_equal(colors[:, 0], [0, 1, 1])


def test_there_and_back_has_no_edge() -> None:
    for passed in (0, 0.3, 1.1):
        image = _draw(
            GradientDrawer(),
            "gradient",
            _moment(STRIP, passed),
            gradient=BLACK_TO_WHITE,
            repeat=2,
            speed=1,
            mirrored=True,
        )
        steps = np.abs(np.diff(_color(image, STRIP)[0, :, 0]))
        assert steps.max() < 0.03


@pytest.mark.parametrize(
    ("drawer", "node_type"),
    [(GradientDrawer, "gradient"), (WavesDrawer, "waves"), (BarsDrawer, "bars")],
)
def test_the_speed_does_not_depend_on_the_frame_rate(
    drawer: type[Drawer], node_type: str
) -> None:
    ends: list[Floats] = []
    for frames in (30, 120):
        running = drawer()
        image = Image(SILENCE)
        for _ in range(frames):
            moment = _moment(STRIP, 1 / frames)
            image = _draw(running, node_type, moment, speed=0.37)
        ends.append(_color(image, STRIP))
    np.testing.assert_allclose(ends[0], ends[1], atol=2e-2)


@pytest.mark.parametrize(
    ("node_type", "gradient"),
    [("gradient", BLACK_TO_WHITE), ("waves", BLACK_TO_WHITE), ("bars", "#ffffff")],
)
def test_a_speed_above_0_moves_to_the_right(node_type: str, gradient: str) -> None:
    settings: dict[str, object] = {"speed": 1, "gradient": gradient}
    before, after = (
        _color(
            _draw(DRAWERS[node_type](), node_type, _moment(STRIP, passed), **settings),
            STRIP,
        )[0, :, 0]
        for passed in (0, 0.05)
    )
    misses = {
        shift: float(np.abs(np.roll(before, shift) - after)[10:-10].sum())
        for shift in (-2, -1, 0, 1, 2)
    }
    assert min(misses, key=misses.__getitem__) > 0


def test_waves_are_clear_in_between() -> None:
    image = _draw(WavesDrawer(), "waves", _moment(STRIP), width=0.5, depth=0.8)
    covers = _covers(image, STRIP)[0]
    assert covers.max() == pytest.approx(1, abs=0.01)
    assert covers.min() == pytest.approx(0.2, abs=0.01)


@pytest.mark.parametrize("width", [0.3, 0.5, 1.7])
def test_waves_grow_from_the_middle(width: float) -> None:
    covers = _covers(_draw(WavesDrawer(), "waves", _moment(STRIP), width=width), STRIP)
    assert covers[0, 49] == pytest.approx(1, abs=0.02)
    np.testing.assert_allclose(covers, covers[:, ::-1], atol=1e-4)


@pytest.mark.parametrize("fill", [0, 0.003, 0.2, 0.505, 0.999, 1])
def test_one_bar_is_a_meter_that_moves_smoothly(fill: float) -> None:
    image = _draw(BarsDrawer(), "bars", _moment(STRIP), count=1, fill=fill)
    covers = _covers(image, STRIP)[0]
    assert covers.sum() == pytest.approx(100 * fill, abs=0.02)
    assert np.all(np.diff(covers) <= 1e-6)


def test_bars_keep_their_width_while_they_move() -> None:
    drawer = BarsDrawer()
    for _ in range(50):
        moment = _moment(STRIP, 0.013)
        image = _draw(drawer, "bars", moment, count=4, fill=0.5, speed=1)
        assert _covers(image, STRIP).sum() == pytest.approx(50, abs=0.1)


@pytest.mark.parametrize("frames", [30, 120])
def test_steady_sparks_come_as_often_as_told(frames: int) -> None:
    drawer = SparksDrawer(np.random.default_rng(1))
    grid = Grid(50, 100)
    new = 0
    for _ in range(4 * frames):
        moment = _moment(grid, 1 / frames)
        _draw(drawer, "sparks", moment, rate=0.1, fade_ms=20)
        new += int((drawer.levels == 1).sum())
    assert new == pytest.approx(0.1 * 4 * 5000, rel=0.1)


def test_a_spark_fades_and_goes_out() -> None:
    drawer = SparksDrawer(np.random.default_rng(1), np.ones((1, 100), np.float32))
    drawer.hues = np.zeros((1, 100), np.float32)
    levels: list[float] = []
    for _ in range(60):
        _draw(drawer, "sparks", _moment(STRIP, 0.05), rate=0, fade_ms=500)
        levels.append(float(drawer.levels.max()))
    assert levels[9] == pytest.approx(0.05, abs=0.001)
    assert levels[-1] == 0


def test_a_hit_sets_off_a_burst() -> None:
    drawer = SparksDrawer(np.random.default_rng(1))
    settings: dict[str, object] = {"rate": 0, "on": "kick", "burst": 0.2}
    _draw(drawer, "sparks", _moment(STRIP, 0.01, {"snare"}), **settings)
    assert not drawer.levels.any()
    _draw(drawer, "sparks", _moment(STRIP, 0.01, {"kick"}), **settings)
    assert 10 < (drawer.levels == 1).sum() <= 20
    bulb = SparksDrawer()
    _draw(bulb, "sparks", _moment(Grid(1, 1), 0.01, {"kick"}), **settings)
    assert bulb.levels.sum() == 1


def test_sparks_fit_a_light_that_is_turned() -> None:
    drawer = SparksDrawer()
    for grid in (Grid(4, 8), Grid(8, 4)):
        _draw(drawer, "sparks", _moment(grid, 0.1), rate=5)
        assert drawer.levels.shape == (grid.rows, grid.columns)


def test_a_large_spark_is_a_square() -> None:
    drawer = SparksDrawer(np.random.default_rng(1))
    grid = Grid(20, 30)
    settings: dict[str, object] = {"rate": 0, "on": "kick", "burst": 0.01, "size": 0.1}
    image = _draw(drawer, "sparks", _moment(grid, 0.01, {"kick"}), **settings)
    covers = _covers(image, grid)
    rows, columns = np.nonzero(covers)
    assert len(rows) <= 9
    assert np.ptp(rows) == np.ptp(columns) == 2 or covers[-1].any()


def test_noise_changes_slowly_from_pixel_to_pixel_and_in_time() -> None:
    drawer = NoiseDrawer(0.3)
    before = None
    for _ in range(20):
        moment = _moment(Grid(100, 200), 0.02)
        image = _draw(
            drawer, "noise", moment, gradient=BLACK_TO_WHITE, speed=1, contrast=0
        )
        now = _color(image, moment.grid)[..., 0]
        assert np.abs(np.diff(now, axis=0)).max() < 0.05
        assert np.abs(np.diff(now, axis=1)).max() < 0.05
        assert np.ptp(now) > 0.2
        if before is not None:
            assert 0 < np.abs(now - before).max() < 0.1
        before = now


def test_noise_that_turns_round_does_not_jump() -> None:
    drawer = NoiseDrawer(4095.99)
    frames = [
        _draw(drawer, "noise", _moment(STRIP, 0.02), gradient=BLACK_TO_WHITE).color
        for _ in range(5)
    ]
    for one, next_one in itertools.pairwise(frames):
        assert np.abs(one - next_one).max() < 0.05


def test_noise_goes_back_the_way_it_came() -> None:
    """Further on, float32 would be too coarse for it."""
    before, after = (
        _draw(NoiseDrawer(4096 + step), "noise", _moment(STRIP)).color
        for step in (-0.5, 0.5)
    )
    np.testing.assert_array_equal(before, after)


def test_the_spectrum_on_a_matrix_is_bars_from_the_bottom() -> None:
    spectrum = np.linspace(0, 1, 40, dtype=np.float32)
    image = _draw(SpectrumDrawer(), "spectrum", _moment(MATRIX, spectrum=spectrum))
    covers = _covers(image, MATRIX)
    np.testing.assert_allclose(covers.sum(axis=0), spectrum * 20, atol=1e-3)
    assert np.all(np.diff(covers, axis=0) >= 0)


def test_the_spectrum_on_a_strip_is_brightness() -> None:
    spectrum = np.linspace(0, 1, 100, dtype=np.float32)
    image = _draw(SpectrumDrawer(), "spectrum", _moment(STRIP, spectrum=spectrum))
    np.testing.assert_allclose(_covers(image, STRIP)[0], spectrum, atol=1e-6)


def test_the_spectrum_falls_in_its_time() -> None:
    drawer = SpectrumDrawer()
    loud = np.ones(24, np.float32)
    _draw(drawer, "spectrum", _moment(STRIP, spectrum=loud))
    for _ in range(10):
        _draw(drawer, "spectrum", _moment(STRIP, 0.02), fall_ms=200)
    np.testing.assert_allclose(drawer.levels, 0.05, atol=0.001)


def test_a_mirrored_spectrum_has_low_tones_in_the_middle() -> None:
    spectrum = np.linspace(1, 0, 50, dtype=np.float32)
    moment = _moment(STRIP, spectrum=spectrum)
    covers = _covers(_draw(SpectrumDrawer(), "spectrum", moment, mirrored=True), STRIP)
    np.testing.assert_allclose(covers, covers[:, ::-1])
    assert covers[0, 49] > 0.95
    assert covers[0, 0] < 0.05


def test_no_spectrum_is_dark() -> None:
    moment = _moment(MATRIX, spectrum=np.zeros(0, np.float32))
    assert not _draw(SpectrumDrawer(), "spectrum", moment).color.any()


@pytest.mark.parametrize("grid", [Grid(200, 200), Grid(200, 400), Grid(400, 200)])
@pytest.mark.parametrize(
    ("settings", "area"),
    [
        ({"shape": "circle", "size": 0.5}, np.pi * 0.25**2),
        ({"shape": "square", "size": 0.5}, 0.25),
        ({"shape": "diamond", "size": 0.5}, 0.125),
        (
            {"shape": "ring", "size": 0.5, "thickness": 0.1},
            np.pi * (0.25**2 - 0.15**2),
        ),
        ({"shape": "line", "size": 0.5, "thickness": 0.1, "angle": 30}, 0.05),
    ],
)
def test_a_shape_has_its_size_on_any_matrix(
    grid: Grid, settings: dict[str, object], area: float
) -> None:
    image = _draw(ShapeDrawer(), "shape", _moment(grid), softness=0, **settings)
    assert _covers(image, grid).sum() / 200**2 == pytest.approx(area, rel=0.03)


def test_a_shape_on_a_strip_is_a_piece_of_it() -> None:
    image = _draw(ShapeDrawer(), "shape", _moment(STRIP), x=0.25, size=0.2, softness=0)
    lit = np.nonzero(_covers(image, STRIP)[0] > 0.5)[0]
    assert (lit[0], lit[-1]) == (15, 34)


def test_a_line_stands_or_lies() -> None:
    upright = _draw(ShapeDrawer(), "shape", _moment(MATRIX), shape="line", size=2)
    covers = _covers(upright, MATRIX)
    assert np.all(covers[:, 19] > 0.4)
    assert not covers[:, 0].any()
    lying = _draw(
        ShapeDrawer(), "shape", _moment(MATRIX), shape="line", size=2, angle=90
    )
    assert np.all(_covers(lying, MATRIX)[9, 5:35] > 0.4)


@pytest.mark.parametrize("shape", ["circle", "square", "diamond"])
def test_a_shape_of_no_size_is_dark(shape: str) -> None:
    image = _draw(ShapeDrawer(), "shape", _moment(Grid(9, 9)), shape=shape, size=0)
    assert not image.color.any()


# ---- the layer -------------------------------------------------------------

_BELOW = Image(np.array([[[0.2, 0.4, 0.8]]], np.float32))
# Half covered, so its color is (1, 0.5, 0) at full strength.
_ABOVE = Image(np.array([[[0.5, 0.25, 0]]], np.float32), np.float32(0.5))


def _layer(images: dict[str, Image], **settings: object) -> Image:
    params = LayerParams.model_validate(settings)
    return LayerDrawer().draw(params, _moment(STRIP), images)


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("normal", [0.6, 0.45, 0.4]),
        ("add", [0.7, 0.65, 0.8]),
        ("screen", [0.6, 0.55, 0.8]),
        ("lighten", [0.5, 0.4, 0.8]),
        ("multiply", [0.2, 0.3, 0.4]),
    ],
)
def test_the_modes(mode: str, expected: list[float]) -> None:
    image = _layer({"below": _BELOW, "image": _ABOVE}, mode=mode)
    np.testing.assert_allclose(image.color[0, 0], expected, rtol=1e-6)
    assert image.covers is None


@pytest.mark.parametrize("mode", ["normal", "add", "screen", "lighten", "multiply"])
def test_a_layer_of_no_strength_changes_nothing(mode: str) -> None:
    images = {"below": _BELOW, "image": _ABOVE}
    np.testing.assert_allclose(_layer(images, mode=mode, opacity=0).color, _BELOW.color)
    np.testing.assert_allclose(
        _layer(
            {**images, "mask": Image(np.zeros((1, 1, 3), np.float32))}, mode=mode
        ).color,
        _BELOW.color,
    )


def test_light_that_is_added_stops_at_the_brightest() -> None:
    image = _layer({"below": _BELOW, "image": _BELOW}, mode="add")
    np.testing.assert_allclose(image.color[0, 0], [0.4, 0.8, 1])


def test_the_lowest_layer_lets_through_by_its_opacity() -> None:
    image = _layer({"image": _BELOW}, opacity=0.25)
    np.testing.assert_allclose(image.color, _BELOW.color / 4)
    assert image.covers == 0.25


def test_a_mask_counts_by_its_brightest_channel() -> None:
    blue = Image(np.array([[[0, 0, 0.25]]], np.float32))
    white = Image(np.ones((1, 1, 3), np.float32))
    images = {"image": white, "mask": blue}
    np.testing.assert_allclose(_layer(images).color, 0.25)
    np.testing.assert_allclose(_layer(images, invert_mask=True).color, 0.75)


@pytest.mark.parametrize(
    ("settings", "shown"),
    [
        ({"mask_cutoff": 1}, [0, 0.2, 0.6, 1]),
        ({"mask_cutoff": 0.99}, [0, 1, 1, 1]),
        ({"mask_cutoff": 0.5}, [0, 0, 1, 1]),
        ({"mask_cutoff": 0.01}, [0, 0, 0, 1]),
        ({"mask_cutoff": 0.5, "invert_mask": True}, [1, 1, 0, 0]),
    ],
)
def test_below_its_cut_off_a_mask_is_dark_and_above_it_bright(
    settings: dict[str, object], shown: list[float]
) -> None:
    white = Image(np.ones((1, 1, 3), np.float32))
    brightness = np.array([[0, 0.2, 0.6, 1]], np.float32)
    mask = Image(np.repeat(brightness[..., None], 3, axis=2))
    image = _layer({"image": white, "mask": mask}, **settings)
    np.testing.assert_allclose(image.color[0, :, 0], shown)


def test_the_lowest_layer_shows_as_it_is_in_every_mode() -> None:
    for mode in ("normal", "add", "screen", "lighten", "multiply"):
        image = _layer({"image": _ABOVE}, mode=mode)
        np.testing.assert_allclose(image.color, _ABOVE.color)
        assert image.covers == 0.5


def test_a_hidden_layer_is_left_out() -> None:
    assert _layer({"below": _BELOW, "image": _ABOVE}, hidden=True) is _BELOW
    assert not _layer({"image": _ABOVE}, hidden=True).color.any()


def test_two_half_covering_layers_cover_three_quarters() -> None:
    assert _layer({"below": _ABOVE, "image": _ABOVE}).covers == 0.75


def test_added_light_can_not_get_too_bright_further_up() -> None:
    """Half white and half white is white, which hides all that is below."""
    white = Image(np.ones((1, 1, 3), np.float32))
    half = _layer({"image": white}, opacity=0.5)
    added = _layer({"image": white, "below": half}, mode="add", opacity=0.5)
    assert added.covers == 1
    top = _layer({"image": added, "below": white})
    np.testing.assert_array_equal(top.color, 1)


@pytest.mark.parametrize("mode", ["normal", "add", "screen", "lighten", "multiply"])
def test_no_mix_is_brighter_than_it_covers(mode: str) -> None:
    random_numbers = np.random.default_rng(1)

    def image() -> Image:
        covers = random_numbers.random((30, 30), np.float32)
        colors = random_numbers.random((30, 30, 3), np.float32)
        return Image(colors * covers[..., np.newaxis], covers)

    mixed = image()
    for _ in range(5):
        mixed = _layer({"below": mixed, "image": image()}, mode=mode, opacity=0.9)
        assert mixed.covers is not None
        assert mixed.covers.max() <= 1 + 1e-6
        assert np.all(mixed.strength <= mixed.covers + 1e-6)


# ---- every type, everywhere ------------------------------------------------


def _any_value(schema: dict[str, object], rng: random.Random) -> object:
    values = schema.get("enum")
    if isinstance(values, list):
        return rng.choice(values)
    lowest, highest = schema.get("minimum"), schema.get("maximum")
    if isinstance(lowest, (int, float)) and isinstance(highest, (int, float)):
        value = rng.choice((lowest, highest, rng.uniform(lowest, highest)))
        return int(value) if schema["type"] == "integer" else float(value)
    if schema.get("type") == "boolean":
        return rng.random() < 0.5
    return schema["default"]


def _any_params(model: type[BaseModel], rng: random.Random) -> dict[str, object]:
    settings = model.model_json_schema()["properties"]
    return {name: _any_value(schema, rng) for name, schema in settings.items()}


@pytest.mark.parametrize("node_type", [name for name in DRAWERS if name != "layer"])
@pytest.mark.parametrize(
    "grid",
    [Grid(1, 1), Grid(1, 2), Grid(1, 300), Grid(5, 1), Grid(16, 16), Grid(130, 70)],
    ids=lambda grid: f"{grid.rows}x{grid.columns}",
)
def test_every_image_is_a_proper_one(node_type: str, grid: Grid) -> None:
    rng = random.Random(node_type)
    drawer = DRAWERS[node_type]()
    for _ in range(40):
        params = _any_params(NODE_TYPES[node_type].params, rng)
        if node_type == "picture":
            params["image"] = "a.png"
        else:
            params["gradient" if node_type != "solid" else "color"] = "#ffffff"
        hits: set[SourceName] = {"kick"} if rng.random() < 0.5 else set()
        spectrum = np.array([rng.uniform(-1, 3) for _ in range(24)], np.float32)
        moment = _moment(
            grid,
            rng.choice((0, 0.016, 0.2)),
            hits,
            spectrum,
            bar=rng.choice((None, 0, rng.random(), 1)),
        )
        with np.errstate(all="raise", under="ignore"):
            image = _draw(drawer, node_type, moment, **params)
        color, covers = _color(image, grid), _covers(image, grid)
        assert color.dtype == covers.dtype == np.float32
        assert color.min() >= 0, params
        assert covers.max() <= 1, params
        # Never brighter than it covers, so that no mode gets too bright.
        assert np.all(color.max(axis=2) <= covers + 1e-6), params


def test_every_type_can_be_drawn() -> None:
    # An effect of LedFx draws itself: see test_whole_effects.py.
    assert set(DRAWERS) == set(NODE_TYPES) - {"effect"}
