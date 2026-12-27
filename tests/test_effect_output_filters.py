"""Effect.get_pixels: the output filters run outside the effect's lock."""

import threading
from collections.abc import Mapping

import numpy as np
import pytest
from numpy.typing import NDArray

import ledfx.effects
from ledfx.effects import Effect, OutputFilters
from ledfx.effects.rainbow import RainbowEffect
from tests.test_utilities.fake_ledfx import fake_ledfx

PIXELS = 64

FILTERS_ON = {
    "flip": True,
    "mirror": True,
    "brightness": 0.3,
    "blur": 4.0,
    "background_color": "#ff0000",
}


def effect_with(config: Mapping[str, object]) -> RainbowEffect:
    effect = RainbowEffect(
        fake_ledfx(), RainbowEffect.config_model().model_validate(config)
    )
    ramp = np.linspace(0.0, 255.0, PIXELS * 3).reshape(PIXELS, 3)
    effect.pixels = ramp
    return effect


class ChangesConfigOnRelease:
    """The effect's lock, for one frame: as soon as get_pixels lets go of
    it, another thread changes the effect's config."""

    def __init__(self, effect: Effect, change: Mapping[str, object]) -> None:
        self._lock = threading.Lock()
        self._effect = effect
        self._change: Mapping[str, object] | None = change

    def acquire(self, timeout: float = -1) -> bool:
        return self._lock.acquire(timeout=timeout)

    def __enter__(self) -> None:
        self.acquire()

    def __exit__(self, *_: object) -> None:
        self.release()

    def release(self) -> None:
        self._lock.release()
        change, self._change = self._change, None
        if change is not None:
            self._effect.update_config(change)


def test_a_config_change_after_the_copy_waits_for_the_next_frame(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = effect_with({})
    untouched = effect_with({})
    monkeypatch.setattr(effect, "lock", ChangesConfigOnRelease(effect, FILTERS_ON))

    frame = effect.get_pixels()

    assert effect.config.flip
    np.testing.assert_array_equal(frame, untouched.get_pixels())


class LockWatcher:
    """Stands in for the blur kernel, and notes whether the effect's lock
    was held when it was asked for one."""

    def __init__(self, effect: Effect) -> None:
        self._effect = effect
        self._kernel = ledfx.effects._gaussian_kernel1d
        self.held: list[bool] = []

    def kernel(self, sigma: float, order: int, array_len: int) -> np.ndarray:
        self.held.append(self._effect.lock.locked())
        return self._kernel(sigma, order, array_len)


def test_the_filters_run_without_the_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    effect = effect_with(FILTERS_ON)
    watcher = LockWatcher(effect)
    monkeypatch.setattr(ledfx.effects, "_gaussian_kernel1d", watcher.kernel)

    effect.get_pixels()

    assert watcher.held == [False]


def led_by_led(
    filters: OutputFilters, pixels: NDArray[np.floating]
) -> NDArray[np.floating]:
    """What the filters are to do, but for the blur, in the plainest way."""
    if filters.flip:
        pixels = pixels[::-1]
    if filters.mirror:
        both = np.concatenate((pixels[::-1], pixels))
        pixels = np.maximum(both[::2], both[1::2])
    if filters.background is not None:
        pixels = (pixels + filters.background).astype(pixels.dtype)
    return (pixels * (filters.brightness or 1)).astype(pixels.dtype)


@pytest.mark.parametrize("brightness", [None, 1, 0.3])
@pytest.mark.parametrize("background", [None, (0.1, 20.7, 255.0)])
@pytest.mark.parametrize("mirror", [False, True])
@pytest.mark.parametrize("flip", [False, True])
@pytest.mark.parametrize("dtype", [np.float32, np.float64])
def test_the_filters_are_exact(
    dtype: type[np.floating],
    flip: bool,
    mirror: bool,
    background: tuple[float, ...] | None,
    brightness: float | None,
) -> None:
    filters = OutputFilters(
        flip=flip,
        mirror=mirror,
        background=None if background is None else np.array(background),
        brightness=brightness,
        blur=0.0,
    )
    for leds in (1, 2, 3, 4, 5, 64, 65, 1001):
        pixels = np.random.default_rng(leds).uniform(0, 255, (leds, 3)).astype(dtype)
        shown = filters.apply(pixels.copy())
        assert shown.dtype == dtype
        np.testing.assert_array_equal(shown, led_by_led(filters, pixels))
