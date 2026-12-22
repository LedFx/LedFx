"""A light that isn't drawn still hears the music: while it is paused, say, or
while a draft shows on top of it. When it is drawn again, it goes on with what it
hears then."""

from unittest.mock import MagicMock

import numpy as np
import pytest

from ledfx.effects import USUAL_FRAME_RATE
from ledfx.effects.melt_and_sparkle import MeltSparkle
from ledfx.effects.real_strobe import Strobe
from ledfx.effects.waiting import MOST_BLOCKS_WAITING
from ledfx.effects.water import Water
from tests.test_effects_at_any_frame_rate import PIXELS, draw, running

BLOCK = 1 / USUAL_FRAME_RATE  # seconds
FIVE_SECONDS = 5 * USUAL_FRAME_RATE  # in blocks

StrobingEffect = Strobe | MeltSparkle


def strobing(
    effect_type: type[StrobingEffect], monkeypatch: pytest.MonkeyPatch
) -> StrobingEffect:
    effect = running(effect_type)
    # Every onset is a strobe, however soon it comes after the last one.
    effect.strobe_wait_time = -1
    loud = [np.ones(3)] * 3
    monkeypatch.setattr(effect, "melbank_thirds", lambda: loud)
    if isinstance(effect, MeltSparkle):
        effect.hsv_array = np.zeros((PIXELS, 3))
    return effect


def hear(effect: StrobingEffect | Water, at: float, *, hit: bool = False) -> None:
    """One block of audio."""
    effect.audio_data_updated(
        MagicMock(
            block_time=MagicMock(return_value=at),
            onset=MagicMock(return_value=hit),
            bpm_beat_now=MagicMock(return_value=False),
            lows_power=MagicMock(return_value=0.0),
            mids_power=MagicMock(return_value=0.0),
            slow_lows_clock=MagicMock(return_value=0.0),
        )
    )


def strobes_in(effect: StrobingEffect, frames: int) -> int:
    """In how many of the next frames a strobe starts."""
    strobes = 0
    for _ in range(frames):
        effect.strobe_overlay[:] = 0.0
        effect.passed = BLOCK
        effect.now += BLOCK
        if isinstance(effect, MeltSparkle):
            effect.render_hsv()
        else:
            effect.render()
        strobes += bool(effect.strobe_overlay.any())
    return strobes


both = pytest.mark.parametrize("effect_type", [Strobe, MeltSparkle])


@both
def test_the_hits_of_a_pause_are_not_shown_after_it(
    effect_type: type[StrobingEffect], monkeypatch: pytest.MonkeyPatch
) -> None:
    effect = strobing(effect_type, monkeypatch)
    for block in range(FIVE_SECONDS):
        # Three hits a second, and none in the last half.
        is_hit = block % 20 == 0 and block < FIVE_SECONDS - USUAL_FRAME_RATE / 2
        hear(effect, effect.now + block * BLOCK, hit=is_hit)
    effect.now += FIVE_SECONDS * BLOCK

    assert strobes_in(effect, frames=30) == 0

    hear(effect, effect.now, hit=True)
    assert strobes_in(effect, frames=30) == 1


@both
def test_a_light_slower_than_the_hits_shows_each_in_a_frame_of_its_own(
    effect_type: type[StrobingEffect], monkeypatch: pytest.MonkeyPatch
) -> None:
    effect = strobing(effect_type, monkeypatch)
    for block in range(3):
        hear(effect, effect.now + block * BLOCK, hit=True)
    effect.now += 3 * BLOCK

    assert strobes_in(effect, frames=30) == 3


@both
def test_a_pause_keeps_no_more_hits_than_a_frame_can_use(
    effect_type: type[StrobingEffect], monkeypatch: pytest.MonkeyPatch
) -> None:
    effect = strobing(effect_type, monkeypatch)
    for block in range(FIVE_SECONDS):
        hear(effect, effect.now + block * BLOCK, hit=True)

    assert len(effect.hits) == MOST_BLOCKS_WAITING


def test_water_keeps_no_more_than_a_frame_can_use(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """However long the pause: each block of audio takes more than a kilobyte."""
    effect = running(Water)
    monkeypatch.setattr(effect, "melbank_thirds", lambda: [np.ones(3)] * 3)
    for block in range(FIVE_SECONDS):
        hear(effect, effect.now + block * BLOCK)
    assert len(effect.drops_queue) == MOST_BLOCKS_WAITING

    draw(effect, 1, USUAL_FRAME_RATE)
    assert len(effect.drops_queue) == 0


def test_water_turned_off_during_a_frame_still_draws_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = running(Water)
    effect.drops_queue.append([(20, 1.0)])

    def turn_off(*args: object) -> None:
        effect.drops_queue.clear()

    monkeypatch.setattr(effect, "_do_ripple", turn_off)

    draw(effect, 1, USUAL_FRAME_RATE)

    assert len(effect.drops_queue) == 0
