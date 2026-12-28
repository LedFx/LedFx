"""Effect.finished_frame: what get_pixels gives, ready for the LEDs in one go."""

import numpy as np
import pytest
from numpy.typing import NDArray
from typing_extensions import override

from ledfx.effects import Effect, OutputFilters
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.energy import EnergyAudioEffect
from ledfx.utils import BaseRegistry
from tests.test_utilities.drawn_room import STRIP, DrawnRoom, drawn_room
from tests.test_utilities.virtuals_core import cfg

PIXELS = 4096


@pytest.mark.parametrize("seed", range(40))
def test_it_is_at_most_1_from_the_long_way(seed: int) -> None:
    """In all that the filters can be set to, and for pictures that are too bright."""
    chance = np.random.default_rng(seed)
    background = chance.uniform(0, 255, 3) if chance.random() < 0.5 else None
    filters = OutputFilters(
        flip=chance.random() < 0.5,
        mirror=chance.random() < 0.5,
        background=background,
        brightness=float(chance.choice([1.0, chance.random()])),
        blur=float(chance.choice([0.0, chance.uniform(0, 10)])),
    )
    dimmed = float(chance.choice([1.0, chance.random()]))
    picture = chance.uniform(-20, 300, (PIXELS, 3))

    long = np.clip(filters.apply(picture.copy()), 0, 255) * dimmed
    short = filters.finish(picture.astype(np.float32), dimmed)

    assert short.dtype == np.uint8
    assert np.abs(np.floor(long) - short).max() <= 1


@pytest.mark.parametrize("dimmed", [1.0, 0.5, 0.2])
def test_a_whole_number_stays_one(dimmed: float) -> None:
    """255 * 0.2 is 51, and not a little less."""
    levels = np.arange(0, 256, 5, dtype=np.float32)
    picture = np.stack([levels] * 3, axis=1)
    filters = OutputFilters(
        flip=False, mirror=False, background=None, brightness=1.0, blur=0.0
    )

    frame = filters.finish(picture, dimmed)

    np.testing.assert_array_equal(
        frame[:, 0], np.floor(np.round(np.arange(0, 256, 5) * dimmed, 6))
    )


@BaseRegistry.no_registration
class OwnPixels(EnergyAudioEffect):
    """As an extension may have it."""

    @override
    def get_pixels(self) -> NDArray[np.floating] | None:
        return None


@pytest.fixture
def effect(monkeypatch: pytest.MonkeyPatch) -> Effect:
    room: DrawnRoom = next(drawn_room(monkeypatch, pixels=64))
    room.core.virtuals.set_effect(STRIP, "energy", cfg({}))
    effect = room.core.virtuals.get_or_raise(STRIP).active_effect
    assert isinstance(effect, EnergyAudioEffect)
    return effect


def test_nobody_can_change_it(effect: Effect) -> None:
    frame = effect.finished_frame(1.0)

    assert frame is not None and not frame.flags.writeable


def test_the_picture_stays_as_it_is(effect: Effect) -> None:
    """Some effects draw on from their last picture."""
    effect.pixels = picture = np.full((64, 3), 100.5)

    effect.finished_frame(0.5)

    assert effect.pixels is picture and (picture == 100.5).all()


def test_an_effect_with_its_own_get_pixels_has_none(
    effect: Effect, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(effect, "__class__", OwnPixels)

    assert effect.finished_frame(1.0) is None


def test_an_effect_hears_what_came_meanwhile_once_a_frame(
    effect: Effect, monkeypatch: pytest.MonkeyPatch
) -> None:
    heard: list[Effect] = []

    def hear(effect: Effect) -> None:
        heard.append(effect)

    monkeypatch.setattr(AudioReactiveEffect, "_hear_what_came", hear)

    effect.finished_frame(1.0)
    assert heard == [effect]
    effect.get_pixels()
    assert heard == [effect, effect]
