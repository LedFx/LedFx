"""Numeric equivalence for the kernels found by the effect catalog profiles."""

from types import SimpleNamespace
from typing import Literal, cast
from unittest.mock import MagicMock

import numpy as np
import pytest
from typing_extensions import override

from ledfx.effects import Effect
from ledfx.effects.blade_power_plus import BladePowerPlus
from ledfx.effects.gradient import GradientEffect
from ledfx.effects.hsv_effect import HSVEffect
from ledfx.effects.math import mod_1, sawtooth, triangle, volume_of_parts
from ledfx.effects.soap2d import Soap2D
from tests.test_utilities.fake_ledfx import fake_ledfx


@pytest.mark.parametrize("dtype", [np.float16, np.float32, np.float64, np.longdouble])
def test_triangle_preserves_waveform_and_dtype(dtype: type[np.floating]):
    rng = np.random.default_rng(42)
    boundaries = np.arange(-4, 5, dtype=dtype) / 4
    values = np.concatenate(
        [
            rng.uniform(-100, 100, 2048).astype(dtype),
            boundaries,
            np.nextafter(boundaries, dtype(np.inf)),
            np.nextafter(boundaries, dtype(-np.inf)),
            np.array([np.nan, np.inf, -np.inf], dtype=dtype),
        ]
    )
    for points in (values, values[::2], values[:0], np.array(0.25, dtype=dtype)):
        with np.errstate(invalid="ignore"):
            try:
                expected = sawtooth(points * np.pi * 2, 0.5)
            except TypeError:
                # Extended precision is unsupported by the original on some OSes.
                with pytest.raises(TypeError):
                    triangle(points)
                continue
            expected *= 0.5
            expected = expected + 0.5
            actual = triangle(points)
        assert actual.dtype == expected.dtype
        np.testing.assert_array_equal(actual, expected)


@pytest.mark.parametrize("dtype", [np.float16, np.float32, np.float64])
def test_mod_1_is_that_of_numpy_to_the_last_bit(dtype: type[np.floating]):
    limits = np.finfo(dtype)
    whole = np.arange(-300, 300, dtype=dtype)
    values = np.concatenate(
        [
            np.random.default_rng(42).uniform(-100, 100, 4096).astype(dtype),
            whole,
            np.nextafter(whole, dtype(np.inf)),
            np.nextafter(whole, dtype(-np.inf)),
            # Those just below 0 are so near to 1 that they become 1.
            np.array([-0.0, -limits.tiny, -limits.eps / 8, limits.tiny], dtype=dtype),
            np.array([limits.max, limits.min, np.inf, -np.inf, np.nan], dtype=dtype),
        ]
    )
    with np.errstate(invalid="ignore"):
        expected = np.mod(values, 1)
        actual = mod_1(values)
        in_place = values.copy()
        mod_1(in_place, out=in_place)
    assert actual.dtype == dtype
    assert 1 in actual
    for result in (actual, in_place):
        np.testing.assert_array_equal(result, expected)
        # assert_array_equal takes -0.0 for 0.0.
        assert not np.signbit(result[np.isfinite(result)]).any()


@pytest.mark.parametrize("loudest", [False, True])
@pytest.mark.parametrize("parts", [1, 2, 16, 24, 63, 64])
@pytest.mark.parametrize("leds", [64, 65, 100, 1024, 4095, 16384, 230400])
def test_the_volume_of_each_part_is_the_same_to_the_last_bit(
    leds: int, parts: int, loudest: bool
):
    heard = np.random.default_rng(leds).random(leds)
    split = np.array_split(heard, parts)
    one_by_one = np.array([part.max() if loudest else part.mean() for part in split])
    volumes = volume_of_parts(heard, parts, loudest=loudest)
    assert volumes.dtype == one_by_one.dtype
    np.testing.assert_array_equal(volumes, one_by_one)


@pytest.mark.parametrize("shape", [(), (19,), (7, 11), (0,), (0, 3)])
@pytest.mark.parametrize("layout", ["C", "F", "strided"])
def test_gradient_lookup_preserves_shape_clamping_and_colors(
    shape: tuple[int, ...], layout: Literal["C", "F", "strided"]
):
    rng = np.random.default_rng(42)
    curve = np.array(rng.random((3, 256)), order=layout if layout != "strided" else "C")
    if layout == "strided":
        curve = curve[:, ::2]
    effect = cast(
        GradientEffect,
        SimpleNamespace(
            _gradient_curve=curve,
            gradient_pixel_count=curve.shape[1],
            _assert_gradient=lambda: None,
        ),
    )
    points = rng.uniform(-0.5, 1.5, shape)
    original = points.copy()
    indices = ((curve.shape[1] - 1) * np.clip(points, 0, 1)).astype(int)
    expected = curve[:, indices]
    actual = GradientEffect._get_gradient_colors(effect, points)
    np.testing.assert_array_equal(actual, expected)
    np.testing.assert_array_equal(points, original)


def smear_reference(
    pixels: np.ndarray, palette: np.ndarray, amount: np.ndarray, axis: int
):
    """Scalar tap selection with the original float32 smoothstep weights."""
    sign = np.sign(amount).astype(np.int32)
    magnitude = np.abs(amount)
    whole = np.floor(magnitude).astype(np.int32)
    fraction = (magnitude - whole).astype(np.float32)
    weight = fraction * fraction * (3.0 - 2.0 * fraction)
    other = 1.0 - weight
    output = np.empty(pixels.shape, dtype=np.float32)
    for y in range(pixels.shape[0]):
        for x in range(pixels.shape[1]):
            line = y if axis == 1 else x
            position = x if axis == 1 else y
            taps = []
            for offset in (0, 1):
                source = position + int(sign[line]) * (int(whole[line]) + offset)
                source_pixels = pixels if 0 <= source < pixels.shape[axis] else palette
                source = min(max(source, 0), pixels.shape[axis] - 1)
                taps.append(
                    source_pixels[y, source] if axis == 1 else source_pixels[source, x]
                )
            output[y, x] = taps[0] * other[line] + taps[1] * weight[line]
    return output


@pytest.mark.parametrize("shape", [(1, 1), (1, 41), (41, 1), (9, 13), (129, 131)])
@pytest.mark.parametrize("axis", [0, 1])
@pytest.mark.parametrize("dtype", [np.float32, np.float64])
def test_soap_smear_preserves_taps_edges_and_inputs(
    shape: tuple[int, int], axis: int, dtype: type[np.floating]
):
    rng = np.random.default_rng(42)
    # Reversed inputs also exercise non-contiguous rows and columns.
    pixels = rng.uniform(0, 255, (*shape, 3)).astype(dtype)[::-1]
    palette = rng.uniform(0, 255, pixels.shape).astype(dtype)[:, ::-1]
    amounts = np.resize(
        np.array([-200, -2.75, -1, -0.25, 0, 0.25, 1, 2.75, 200], dtype=np.float32),
        shape[1 - axis],
    )
    original = pixels.copy()
    expected = smear_reference(pixels, palette, amounts, axis)
    effect = object.__new__(Soap2D)
    actual = effect._smear_axis_signed_oob(pixels, palette, amounts, axis)
    assert actual.dtype == np.float32
    np.testing.assert_array_equal(actual, expected)
    np.testing.assert_array_equal(pixels, original)


@Effect.no_registration
class BladeThroughHSV(BladePowerPlus):
    """Looks each pixel's hue up in each frame, as any other HSV effect does."""

    @override
    def on_activate(self, pixel_count: int) -> None:
        # Effect.activate calls that of the class right below only.
        HSVEffect.on_activate(self, pixel_count)

    @override
    def render(self) -> None:
        HSVEffect.render(self)

    @override
    def render_hsv(self) -> None:
        assert self.hsv_array is not None
        self.hsv_array[:, 0] = np.linspace(0, 1, self.pixel_count)
        self.hsv_array[:, 1] = 1
        bar_idx = int(self.bar * self.pixel_count)
        self.hsv_array[:, 2] *= self.still_there(self.config.decay / 2 + 0.45)
        self.hsv_array[:bar_idx, 2] = 1
        self._bar_shown = True


@pytest.mark.parametrize("pixels", [1, 2, 100, 256, 5000, 16384])
@pytest.mark.parametrize("fix_hues", [True, False])
@pytest.mark.parametrize("gradient_roll", [0, 3])
def test_blade_power_plus_draws_as_through_hsv(
    pixels: int, fix_hues: bool, gradient_roll: float
) -> None:
    """It keeps the color of each pixel until something changes it."""
    core = fake_ledfx()
    core.audio_service = MagicMock()
    pair = [
        effect_type(core, {"fix_hues": fix_hues, "gradient_roll": gradient_roll})
        for effect_type in (BladePowerPlus, BladeThroughHSV)
    ]
    for effect in pair:
        effect.activate(MagicMock(effective_pixel_count=pixels, pixel_count=pixels))

    def change(effect: BladePowerPlus, frame: int) -> None:
        if frame == 8:
            effect.update_config({"gradient": "#ff8000"})
        elif frame == 12:
            effect.update_config({"fix_hues": not fix_hues})
        elif frame == 16:
            effect.set_gradient_override("linear-gradient(90deg, #0f0 0%, #00f 100%)")
        elif frame == 20:
            effect.clear_gradient_override()

    for frame in range(24):
        for effect in pair:
            change(effect, frame)
            effect.bar = (frame * 7 % 10) / 9
            effect.passed = 1 / 62
            effect.render()
        ours, through_hsv = pair
        assert ours.pixels is not None and through_hsv.pixels is not None
        # HSVEffect.render works in float32, and is off by about 0.00002. With another
        # color of the gradient, an LED would be off by more than this allows.
        np.testing.assert_allclose(ours.pixels, through_hsv.pixels, rtol=0, atol=1e-3)
