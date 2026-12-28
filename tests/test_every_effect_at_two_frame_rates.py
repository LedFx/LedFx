"""Every effect looks the same on a light with a low frame rate as on one with a
high one: both hear the same music, and are compared whenever both draw.

An effect that is new here is compared too. One that can't be says why below."""

import random
import time
import timeit
from collections.abc import Iterator, Sequence
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray
from PIL import Image

from ledfx.configuration.fields import VirtualId
from ledfx.effects import USUAL_FRAME_RATE, Effect, EffectRegistry
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.flame2d import GROUP, Flame2d, Y
from ledfx.effects.keybeat2d import Keybeat2d
from ledfx.effects.melbank import MIC_RATE
from ledfx.effects.temporal import TemporalEffect
from ledfx.virtuals import Virtual
from tests.test_on_demand_analysis import HOP, Player
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import cfg, running_core

SLOW, FAST = 31, 124
BLOCKS_A_SECOND = 60
SECONDS = 3


def evenly(frame_rate: int) -> list[float]:
    """When a light draws, in seconds."""
    return [frame / frame_rate for frame in range(1, SECONDS * frame_rate + 1)]


def now_and_then_halfway() -> list[float]:
    """A frame with each block of audio, and between some of them one more."""
    chance = random.Random(0)
    return [
        at
        for number, at in enumerate(evenly(2 * BLOCKS_A_SECOND), start=1)
        if number % 2 == 0 or chance.random() < 0.5
    ]


# Pairs of lights that both draw whenever the slower one does.
LIGHTS = {
    "beside the blocks": (evenly(SLOW), evenly(FAST)),
    "every other block": (evenly(BLOCKS_A_SECOND // 2), evenly(2 * BLOCKS_A_SECOND)),
    "each block": (evenly(BLOCKS_A_SECOND), evenly(2 * BLOCKS_A_SECOND)),
    "unevenly": (now_and_then_halfway(), evenly(2 * BLOCKS_A_SECOND)),
}

Pixels = NDArray[np.floating]

NOT_COMPARED = {
    # Chance decides what these draw, in each frame anew. Each has a test of its own.
    "flame2d": "test_flame_burns_as_high_and_as_dense",
    "game_of_life": "test_the_game_of_life_lives_as_fast",
    "twinklefox": "test_twinklefox_twinkles_as_fast",
    # Its random picture hides the rest. test_soap_smears_as_often and
    # test_the_noise_of_soap_follows_as_fast
    "soap2d": "has tests of its parts",
    # A flash is at its brightest for one frame, and a longer frame shows it for
    # longer. test_the_flashes_of_strobe_fade_as_fast has the rest.
    "real_strobe": "its flashes start with a full frame",
    # These show a picture from elsewhere, and none is there.
    "blender": "shows other virtuals, and moves nothing itself",
    "clone": "shows the screen, and moves nothing itself",
    "frontend": "shows what the browser sends, and moves nothing itself",
    "gifplayer": "test_a_gif_plays_at_the_pace_set",
    "imagespin": "test_an_image_spins_as_fast",
    "keybeat2d": "test_the_test_beat_of_keybeat_is_as_fast",
    "radial": "shows another virtual, turned by each block of audio",
}

# How far apart two pictures of an effect may be, as a share of how far it moves from
# one to the next. These need more than the others.
MAY_BE_APART = {
    # Each step burns with the bass of the last block that was heard.
    "fire": 0.8,
    # It adds up the bass of the newest block for all the time since the last frame. So
    # a light that skips blocks is a little ahead or behind, but no faster.
    "plasmawled": 1.1,
    # The color of a new LED is that of the block with which it came in.
    "scroll_plus": 0.8,
}


class SameEachTime(np.random.RandomState):
    """For Soap, which starts each run with random numbers of its own."""

    def __init__(self) -> None:
        super().__init__(0)


class Clock:
    """Every clock an effect or the audio reads."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now = 1000.0
        monkeypatch.setattr(timeit, "default_timer", lambda: self.now)
        for name in ("time", "monotonic", "perf_counter"):
            monkeypatch.setattr(time, name, lambda: self.now)


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


def effect_types() -> list[str]:
    """Those that draw a frame when the light asks for one. A TemporalEffect draws
    at its own pace, whatever the light's."""
    registry = EffectRegistry(fake_ledfx())
    return sorted(
        effect_type
        for effect_type, effect_class in registry.classes().items()
        if not issubclass(effect_class, TemporalEffect)
    )


def music() -> list[NDArray[np.float32]]:
    """A drum twice a second over a tone that rises, in blocks."""
    seconds = np.arange(SECONDS * BLOCKS_A_SECOND * HOP) / MIC_RATE
    drum = np.exp(-12 * (seconds % 0.5)) * np.sin(2 * np.pi * 60 * seconds)
    tone = np.sin(2 * np.pi * (300 + 400 * seconds) * seconds)
    hiss = np.random.default_rng(0).standard_normal(seconds.size)
    sound = 0.6 * drum + 0.1 * tone + 0.02 * hiss
    return list(sound.astype(np.float32).reshape(-1, HOP))


def started(ledfx: MagicMock, effect_type: str, **settings: object) -> Effect:
    """The effect on a matrix of 8 by 8."""
    matrix = VirtualId("matrix")
    virtual = ledfx.virtuals.get_or_raise(matrix)
    virtual.replace_config(virtual.config.model_copy(update={"rows": 8}))
    ledfx.virtuals.set_effect(matrix, effect_type, cfg(settings))
    assert virtual.active_effect is not None
    return virtual.active_effect


def pictures(
    ledfx: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    effect_type: str,
    frames: Sequence[float],
    shown_at: Sequence[float],
    **settings: object,
) -> Pixels:
    """What the effect shows at each time in shown_at, on a light that draws at each in
    frames."""
    # The same chance, sound and clock for both.
    np.random.seed(0)
    random.seed(0)
    monkeypatch.setattr(np.random, "RandomState", SameEachTime)
    clock = Clock(monkeypatch)
    start = clock.now
    # Rises by 20 a second, for Number.
    monkeypatch.setattr(
        ledfx.audio_service, "tempo_bpm", lambda: 100 + 20 * (clock.now - start)
    )
    player = Player()
    monkeypatch.setattr(player.source, "volume", player.volume)
    monkeypatch.setattr(player.source, "_audio_stream_active", True, raising=False)
    effect = started(ledfx, effect_type, **settings)
    if isinstance(effect, AudioReactiveEffect):
        effect.audio = player.source
    blocks = iter(music())
    heard = 0
    to_show = set(shown_at)
    shown = []
    for frame in frames:
        while (heard + 1) / BLOCKS_A_SECOND <= frame:
            heard += 1
            clock.now = start + heard / BLOCKS_A_SECOND
            block = next(blocks)
            player.play(block, level=float(np.abs(block).max()))
            if isinstance(effect, AudioReactiveEffect):
                effect._audio_data_updated()
        clock.now = start + frame
        monkeypatch.setattr(Virtual, "frame_at", frame)
        effect.log_sec()
        effect.render()
        if frame in to_show:
            pixels = effect.get_pixels()
            assert pixels is not None
            shown.append(np.clip(pixels, 0, 255))
    player.source._invalidate_caches()
    return np.array(shown)


COMPARED = [name for name in effect_types() if name not in NOT_COMPARED]


def rolls_its_gradient(effect_type: str) -> bool:
    effect_class = EffectRegistry(fake_ledfx()).get_class(effect_type)
    return (
        "gradient_roll" in effect_class.config_model().model_fields
        and "gradient_roll" not in (effect_class.HIDDEN_KEYS or ())
        # Each of its rows keeps the color of the last frame before it moved on, which
        # is an older one on a slow light.
        and effect_type != "waterfall2d"
    )


@pytest.mark.parametrize("lights", LIGHTS)
@pytest.mark.parametrize("effect_type", COMPARED)
def test_an_effect_looks_the_same(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch, effect_type: str, lights: str
) -> None:
    assert_looks_the_same(ledfx, monkeypatch, effect_type, lights)


@pytest.mark.parametrize("effect_type", filter(rolls_its_gradient, COMPARED))
def test_a_gradient_rolls_as_fast(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch, effect_type: str
) -> None:
    assert_looks_the_same(
        ledfx, monkeypatch, effect_type, "each block", gradient_roll=1
    )


def assert_looks_the_same(
    ledfx: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    effect_type: str,
    lights: str,
    **settings: object,
) -> None:
    slow_frames, fast_frames = LIGHTS[lights]
    in_both = sorted(set(slow_frames) & set(fast_frames))
    slow, fast = (
        pictures(ledfx, monkeypatch, effect_type, frames, in_both, **settings)
        for frames in (slow_frames, fast_frames)
    )
    apart = float(np.abs(slow - fast).mean())
    # How far the picture moves on from one of these frames to the next.
    moves = float(np.abs(fast[1:] - fast[:-1]).mean())
    assert moves > 0
    assert apart <= MAY_BE_APART.get(effect_type, 0.7) * moves


def test_each_effect_that_is_not_compared_is_there() -> None:
    assert set(NOT_COMPARED) <= set(effect_types())


@pytest.mark.parametrize("frame_rate", [30, 60, 120])
def test_the_test_beat_of_keybeat_is_as_fast(ledfx: MagicMock, frame_rate: int) -> None:
    effect = started(ledfx, "keybeat2d", fake_beat=True)
    assert isinstance(effect, Keybeat2d)
    effect.matrix = Image.new("RGB", (8, 8))
    effect.frames = [Image.new("RGB", (8, 8))]
    effect.offset_x = effect.offset_y = 0
    effect.passed = 1 / frame_rate
    for _ in range(2 * frame_rate):
        effect.draw()
    # 200 usual frames, a little over three seconds, for a whole beat.
    assert effect.beat == pytest.approx(2 * USUAL_FRAME_RATE / 200)


def test_flame_burns_as_high_and_as_dense(ledfx: MagicMock) -> None:
    def burning(frame_rate: int) -> tuple[float, float]:
        """How many sparks there are, and how far down, over ten seconds."""
        effect = started(ledfx, "flame2d", spawn_rate=1.0)
        assert isinstance(effect, Flame2d)
        effect._rng = np.random.default_rng(0)
        effect.audio_pow = np.full(3, 0.5, dtype=np.float32)
        counts: list[int] = []
        heights: list[float] = []
        for _ in range(10 * frame_rate):
            effect.passed = 1 / frame_rate
            effect.render()
            lows = effect.particles[:, effect.particles[GROUP] == 0]
            counts.append(lows.shape[1])
            heights.extend(lows[Y])
        return float(np.mean(counts)), float(np.mean(heights))

    slow, fast = burning(SLOW), burning(FAST)
    assert slow == pytest.approx(fast, rel=0.05)
