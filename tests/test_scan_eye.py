"""The eye of Scan, Scan and Flare and Scan Multi: one movement for all three."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest

from ledfx.effects.scan import ScanAudioEffect
from ledfx.effects.scan_and_flare import ScanAndFlareAudioEffect
from ledfx.effects.scan_multi import ScanMultiAudioEffect
from tests.test_effects_at_any_frame_rate import PIXELS, pixels_of
from tests.test_utilities.fake_ledfx import fake_ledfx

ScanEffect = ScanAudioEffect | ScanAndFlareAudioEffect | ScanMultiAudioEffect

EYE = 30  # pixels
STEP = 8  # pixels in a frame: the ends are never hit exactly
SPEED = 100  # percent of the strip in a second
FRAME_SECONDS = STEP / SPEED

# Steady, and too quiet for a flare.
MUSIC = SimpleNamespace(
    lows_power=lambda: 0.5, mids_power=lambda: 0.5, high_power=lambda: 0.5
)

every_scan = pytest.mark.parametrize(
    "effect_type", [ScanAudioEffect, ScanAndFlareAudioEffect, ScanMultiAudioEffect]
)


def start(effect_type: type[ScanEffect], *, bounce: bool) -> ScanEffect:
    settings: dict[str, object] = {
        "scan_width": EYE,
        "speed": SPEED,
        "multiplier": 1.0,
        "bounce": bounce,
    }
    if effect_type is ScanAndFlareAudioEffect:
        settings["sparkles_threshold"] = 0.9
    core = fake_ledfx()
    core.audio_service = MagicMock()
    effect = effect_type(core, effect_type.config_model().model_validate(settings))
    effect.activate(MagicMock(effective_pixel_count=PIXELS, frame_at=None))
    return effect


def next_picture(effect: ScanEffect) -> list[int]:
    """The pixels that are lit in the next frame."""
    effect.audio_data_updated(MUSIC)
    effect.passed = FRAME_SECONDS
    effect.now += FRAME_SECONDS
    effect.render()
    return np.flatnonzero(pixels_of(effect).any(axis=1)).tolist()


def eye_at(place: int) -> list[int]:
    return sorted(pixel % PIXELS for pixel in range(place, place + EYE))


@every_scan
@pytest.mark.parametrize("bounce", [True, False])
def test_the_eye_moves_evenly_until_it_reaches_the_end(
    effect_type: type[ScanEffect], bounce: bool
) -> None:
    effect = start(effect_type, bounce=bounce)
    for place in range(STEP, PIXELS - EYE, STEP):
        assert next_picture(effect) == eye_at(place)


@every_scan
def test_the_eye_turns_at_each_end_and_stays_whole(
    effect_type: type[ScanEffect],
) -> None:
    effect = start(effect_type, bounce=True)
    there = [*range(STEP, PIXELS - EYE + 1, STEP), PIXELS - EYE]
    back = [*range(PIXELS - EYE - STEP, -1, -STEP), 0]
    for place in (there + back) * 2:
        assert next_picture(effect) == eye_at(place)


@every_scan
def test_the_eye_goes_round_without_a_jump(effect_type: type[ScanEffect]) -> None:
    effect = start(effect_type, bounce=False)
    for frame in range(1, 4 * PIXELS // STEP):
        assert next_picture(effect) == eye_at(frame * STEP)


@every_scan
def test_the_eye_stays_whole_when_bounce_is_turned_off_on_its_way_back(
    effect_type: type[ScanEffect],
) -> None:
    effect = start(effect_type, bounce=True)
    for _ in range(PIXELS // STEP):
        next_picture(effect)

    effect.update_config({"bounce": False})

    for _ in range(2 * PIXELS // STEP):
        assert len(next_picture(effect)) == EYE
