"""The blur of a light (ledfx/effects/utils/blur.py)."""

import time
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx.effects import _gaussian_kernel1d
from ledfx.effects.utils import blur as module
from ledfx.effects.utils.blur import FEW_LEDS, blur

BLURS = (0.3, 1.0, 1.5, 3.0, 10.0)
MANY_LEDS = (FEW_LEDS, FEW_LEDS + 1, 1008, 4099, 16384)


def convolved(
    pixels: NDArray[np.floating], kernel: NDArray[np.float64]
) -> NDArray[np.floating]:
    colors = [np.convolve(color, kernel, mode="same") for color in pixels.T]
    return np.stack(colors, axis=1).astype(pixels.dtype)


@pytest.mark.parametrize("sigma", BLURS)
@pytest.mark.parametrize("leds", MANY_LEDS)
def test_many_leds_are_blurred_as_by_numpy(leds: int, sigma: float) -> None:
    kernel = _gaussian_kernel1d(sigma, 0, leds)
    before = np.random.default_rng(leds).uniform(0, 255, (leds, 3))
    # As they are, and turned round, as a light that is flipped has them.
    for pixels in (before.copy(), before[::-1].copy()[::-1]):
        blur(pixels, kernel)
        np.testing.assert_allclose(pixels, convolved(before, kernel), atol=0.001)


@pytest.mark.parametrize("dtype", [np.float32, np.float64])
@pytest.mark.parametrize("sigma", [1.5, 2.0, 3.0, 5.0, 10.0])
def test_an_even_area_keeps_its_color(sigma: float, dtype: type[np.floating]) -> None:
    """Devices cut colors to whole numbers: 199.99999999999997 is sent as 199."""
    kernel = _gaussian_kernel1d(sigma, 0, FEW_LEDS)
    side = len(kernel) // 2  # the light is dark beyond its ends
    for red in range(0, 256, 3):
        color = np.arange(red, red + 3) % 256
        pixels = np.tile(color, (FEW_LEDS, 1)).astype(dtype)
        blur(pixels, kernel)
        middle = pixels[side:-side]
        assert (middle.astype(int) == color).all()


@pytest.mark.parametrize("sigma", BLURS)
@pytest.mark.parametrize("leds", [4, 5, 64, 300, FEW_LEDS - 1])
def test_few_leds_are_blurred_by_numpy(leds: int, sigma: float) -> None:
    kernel = _gaussian_kernel1d(sigma, 0, leds)
    pixels = np.random.default_rng(leds).uniform(0, 255, (leds, 3))
    expected = convolved(pixels, kernel)
    blur(pixels, kernel)
    np.testing.assert_array_equal(pixels, expected)


@pytest.mark.parametrize(
    ("leds", "weights", "multiplied"),
    [(1000, 13, True), (999, 13, False), (1000, 11, False), (16384, 11, False)],
)
@pytest.mark.parametrize("dtype", [np.float32, np.float64])
def test_both_ways_agree_where_one_takes_over(
    monkeypatch: pytest.MonkeyPatch,
    leds: int,
    weights: int,
    multiplied: bool,
    dtype: type[np.floating],
) -> None:
    multiply = MagicMock(side_effect=np.matmul)
    monkeypatch.setattr(module.np, "matmul", multiply)
    kernel = np.arange(1.0, weights + 1)  # not the same from both sides
    kernel /= kernel.sum()
    pixels = np.random.default_rng(leds).uniform(0, 255, (leds, 3)).astype(dtype)
    expected = convolved(pixels, kernel)
    blur(pixels, kernel)
    assert multiply.called == multiplied
    np.testing.assert_allclose(pixels, expected, atol=0.001 if multiplied else 0)


@pytest.mark.parametrize("sigma", BLURS)
def test_no_product_is_large_enough_for_threads(
    monkeypatch: pytest.MonkeyPatch, sigma: float
) -> None:
    """OpenBLAS 0.3.34 starts them from 125,000 multiplications on, or for a single
    row from a matrix of 8,100 numbers on (interface/gemm.c and gemv.c)."""
    multiply = MagicMock(side_effect=np.matmul)
    monkeypatch.setattr(module.np, "matmul", multiply)
    for leds in (*MANY_LEDS, 65536):
        blur(np.ones((leds, 3)), _gaussian_kernel1d(sigma, 0, leds))
    for call in multiply.call_args_list:
        rows, matrix = call.args
        assert len(rows) * matrix.size < 125_000
        assert rows.dtype == matrix.dtype == np.float32  # quicker, above all on ARM
        assert matrix.size < 8_100


def test_the_blur_stays_on_its_own_thread() -> None:
    """Whatever numpy multiplies with here: 20 lights once got fewer frames, as each
    blur kept four cores busy."""
    pixels = np.random.default_rng(1).uniform(0, 255, (16384, 3))
    kernel = _gaussian_kernel1d(10.0, 0, len(pixels))

    def work_of_other_threads() -> float:
        """As a part of that of this one."""
        all_before, own_before = time.process_time(), time.thread_time()
        # 0.1 s of work, also on a busy computer, and where the clock has coarse steps.
        while (own := time.thread_time() - own_before) < 0.1:
            blur(pixels, kernel)
        return (time.process_time() - all_before - own) / own

    # The least of some tries: threads of other tests may still be running.
    assert min(work_of_other_threads() for _ in range(5)) < 0.3
