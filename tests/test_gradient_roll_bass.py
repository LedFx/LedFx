"""gradient_roll_bass: the gradient rolls faster while the bass is loud."""

from types import FunctionType, SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx.api.v2.models.plugins import variants
from ledfx.effects import USUAL_FRAME_RATE, Effect
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.gradient import GradientEffect
from ledfx.effects.lows_clock import LowsClock
from ledfx.effects.magnitude import MagnitudeAudioEffect
from ledfx.effects.melt import Melt
from tests.test_utilities.fake_ledfx import fake_ledfx

# As many as the gradient has colors: a roll of 1 shifts it by 1 a frame.
PIXELS = 256


def playing(
    effect_type: type[MagnitudeAudioEffect] | type[Melt],
    lows: float,
    **config: object,
) -> tuple[MagnitudeAudioEffect | Melt, MagicMock]:
    """An effect running on a strip, and the audio it hears: its lows, and
    nothing else."""
    audio = MagicMock(
        block_number=0,
        lows_power=MagicMock(return_value=lows),
        slow_lows_clock=MagicMock(return_value=LowsClock()),
    )
    core = fake_ledfx()
    core.audio_service = MagicMock(subscribe=MagicMock(return_value=audio))
    effect = effect_type(core, config)
    effect.activate(MagicMock(pixel_count=PIXELS, effective_pixel_count=PIXELS))
    effect.passed = 1 / USUAL_FRAME_RATE
    return effect, audio


def gradient_of(effect: MagnitudeAudioEffect | Melt) -> NDArray[np.float64]:
    gradient = effect.get_gradient()
    assert gradient is not None
    return gradient.copy()


def rolled_after(
    effect: MagnitudeAudioEffect | Melt, frames: int, audio_stopped: bool = False
) -> int:
    """How many colors the gradient has moved after so many frames, each
    with its block of audio unless the audio has stopped."""
    start = gradient_of(effect)
    for _ in range(frames):
        if not audio_stopped:
            effect._audio_data_updated()
        effect.render()
    moved = gradient_of(effect)
    [shift] = [
        shift
        for shift in range(PIXELS)
        if np.array_equal(np.roll(start, shift, axis=1), moved)
    ]
    return shift


@pytest.mark.parametrize("effect_type", [MagnitudeAudioEffect, Melt])
@pytest.mark.parametrize(
    ("bass", "lows", "moved"),
    [
        (0, 1.0, 10),  # off: the music changes nothing
        (1, 0.0, 10),  # silence: the speed of gradient_roll alone
        (1, 1.0, 20),  # up to twice as fast
        (4, 0.5, 30),
    ],
)
def test_the_gradient_rolls_faster_while_the_bass_is_loud(
    effect_type: type[MagnitudeAudioEffect] | type[Melt],
    bass: float,
    lows: float,
    moved: int,
) -> None:
    effect, _ = playing(effect_type, lows, gradient_roll=1, gradient_roll_bass=bass)
    assert rolled_after(effect, 10) == moved


def test_it_rolls_at_its_own_speed_again_once_the_audio_stops(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 100.0
    monkeypatch.setattr(
        "ledfx.effects.gradient.time", SimpleNamespace(monotonic=lambda: now)
    )
    effect, _ = playing(
        MagnitudeAudioEffect, 1.0, gradient_roll=1, gradient_roll_bass=1
    )
    assert rolled_after(effect, 10) == 20
    now += 0.5
    assert rolled_after(effect, 10, audio_stopped=True) == 20
    now += 0.6
    assert rolled_after(effect, 10, audio_stopped=True) == 10


def test_a_gradient_that_does_not_roll_stays_still() -> None:
    effect, _ = playing(MagnitudeAudioEffect, 1.0, gradient_roll_bass=10)
    assert rolled_after(effect, 10) == 0


@pytest.mark.parametrize(
    ("config", "reads"),
    [
        ({}, 0),
        ({"gradient_roll": 1}, 0),
        ({"gradient_roll_bass": 1}, 0),
        ({"gradient_roll": 1, "gradient_roll_bass": 1}, 1),
    ],
)
def test_the_lows_are_read_only_when_they_are_used(
    config: dict[str, object], reads: int
) -> None:
    """Magnitude itself reads the mids here."""
    effect, audio = playing(MagnitudeAudioEffect, 1.0, frequency_range="Mids", **config)
    effect._audio_data_updated()
    assert audio.lows_power.call_count == reads


def test_it_shows_only_where_the_gradient_rolls_and_the_effect_hears_audio() -> None:
    shown: set[str] = set()
    for type_id in variants("effect"):
        effect_type = Effect.registry()[type_id]
        if not issubclass(effect_type, GradientEffect):
            continue
        hidden = effect_type.HIDDEN_KEYS or ()
        hears = issubclass(effect_type, AudioReactiveEffect)
        rolls = "gradient_roll" not in hidden
        shows = "gradient_roll_bass" not in hidden
        assert shows == (rolls and hears), type_id
        if shows:
            shown.add(type_id)
            assert effect_type.follow_audio is GradientEffect.follow_audio, type_id
    assert {"magnitude", "melt", "bands", "waterfall2d"} <= shown


def moves_its_gradient(effect_type: type[GradientEffect]) -> bool:
    """Whether one of the effect's own methods, or of those it inherits, rolls the
    gradient. An effect that draws with render_hsv has HSVEffect's render."""
    return any(
        not {"roll_gradient", "apply_gradient"}.isdisjoint(method.__code__.co_names)
        for name in dir(effect_type)
        if name not in ("roll_gradient", "apply_gradient")
        and isinstance(method := getattr(effect_type, name), FunctionType)
        and method.__module__.startswith("ledfx.effects")
    )


def test_an_effect_rolls_its_gradient_or_hides_the_setting() -> None:
    """Color speed would do nothing otherwise."""
    rolls: dict[bool, set[str]] = {True: set(), False: set()}
    for type_id in variants("effect"):
        effect_type = Effect.registry()[type_id]
        if not issubclass(effect_type, GradientEffect):
            continue
        shows = "gradient_roll" not in (effect_type.HIDDEN_KEYS or ())
        assert moves_its_gradient(effect_type) == shows, type_id
        rolls[shows].add(type_id)
    assert {"equalizer2d", "blade_power_plus", "melt"} <= rolls[True]
    assert {"plasma2d", "noise2d", "concentric"} <= rolls[False]
