"""A slow frame doesn't hold up the analysis of the sound, and its effect still hears
of every block."""

import copy
import threading
from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import pytest

from ledfx.configuration.fields import VirtualId
from ledfx.configuration.plugin import PluginConfig
from ledfx.effects import Effect
from ledfx.effects.audio import (
    MOST_LATE_BLOCKS,
    AudioAnalysisSource,
    AudioInputSource,
    AudioReactiveEffect,
)
from ledfx.effects.parts import EffectWithParts
from ledfx.effects.temporal import TemporalEffect
from tests.test_utilities.audio_core import keep_config, play_a_block, playing_source
from tests.test_utilities.virtuals_core import running_core

BIRD = VirtualId("dj bird")  # seed_standard
WAIT_S = 10


@pytest.fixture
def core(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    monkeypatch.setattr(AudioInputSource, "update_config", keep_config)
    # The stream counts as open, so a source opens no device.
    monkeypatch.setattr(AudioInputSource, "_audio_stream_active", True)
    monkeypatch.setattr(
        AudioInputSource,
        "_volume_filter",
        copy.deepcopy(AudioInputSource._volume_filter),
    )
    yield from running_core(monkeypatch)


@pytest.fixture
def source(core: MagicMock) -> AudioAnalysisSource:
    return playing_source(core)


class Heard:
    """What an effect is told of the sound: for each time the number of the block and
    whether it had an onset."""

    def __init__(
        self,
        effect: AudioReactiveEffect,
        source: AudioAnalysisSource,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        self.effect = effect
        self.blocks: list[tuple[int, bool]] = []
        self.threads: set[threading.Thread] = set()
        monkeypatch.setattr(effect, "audio_data_updated", self._note)
        effect.audio = source
        source.subscribe(effect._audio_data_updated)

    def _note(self, data: AudioAnalysisSource) -> None:
        self.blocks.append((data.block_number, bool(data.onset())))
        self.threads.add(threading.current_thread())


@pytest.fixture
def heard(
    core: MagicMock, source: AudioAnalysisSource, monkeypatch: pytest.MonkeyPatch
) -> Heard:
    core.virtuals.set_effect(BIRD, "energy", PluginConfig.model_validate({}))
    effect = core.virtuals.get_or_raise(BIRD).active_effect
    assert isinstance(effect, AudioReactiveEffect)
    return Heard(effect, source, monkeypatch)


@contextmanager
def drawing_slowly(effect: Effect, meanwhile: Callable[[], None]) -> Generator[None]:
    """Before a frame of the effect ends, meanwhile is run on another thread, as the
    sound card's."""
    render = effect.render

    def slow_render() -> None:
        audio_thread = threading.Thread(target=meanwhile, daemon=True)
        audio_thread.start()
        audio_thread.join(WAIT_S)
        assert not audio_thread.is_alive(), "the analysis waits for the frame"
        render()

    with patch.object(effect, "render", slow_render):
        yield


def draw_while(heard: Heard, meanwhile: Callable[[], None]) -> None:
    """Draw a frame of the effect that hears, slowly."""
    with drawing_slowly(heard.effect, meanwhile):
        heard.effect._render()
        assert heard.effect.get_pixels() is not None


def play_with_onset(source: AudioAnalysisSource, has_onset: bool) -> None:
    source._onset = MagicMock()
    source._onset.is_onset.return_value = has_onset
    play_a_block(source)


def play_all(source: AudioAnalysisSource, onsets: list[bool]) -> None:
    for has_onset in onsets:
        play_with_onset(source, has_onset)


def test_a_block_that_comes_during_a_frame_is_heard_after_it(
    heard: Heard, source: AudioAnalysisSource
) -> None:
    play_with_onset(source, False)

    draw_while(heard, lambda: play_all(source, [True]))
    draw_while(heard, lambda: play_all(source, []))

    assert heard.blocks == [(1, False), (2, True)]


def test_a_draft_hears_it_before_its_next_frame(
    heard: Heard, source: AudioAnalysisSource
) -> None:
    """One that is on no light is only drawn: nobody asks for its pixels."""
    with heard.effect.lock:  # a frame is being drawn
        play_with_onset(source, True)

    heard.effect._render()

    assert heard.blocks == [(1, True)]


def test_each_block_of_a_long_frame_counts_but_a_hit_comes_once(
    heard: Heard, source: AudioAnalysisSource
) -> None:
    """Many effects filter and count from block to block: with fewer they would be
    slower than the music."""
    play_with_onset(source, False)

    draw_while(heard, lambda: play_all(source, [False, True, False]))
    play_with_onset(source, False)

    assert heard.blocks == [(1, False), (4, True), (4, False), (4, False), (5, False)]


def test_each_block_of_the_first_frame_counts(
    heard: Heard, source: AudioAnalysisSource
) -> None:
    """The effect was just switched on, so it has heard none yet. What came before it
    doesn't count."""
    source.unsubscribe(heard.effect._audio_data_updated)
    play_all(source, [True, False])
    source.subscribe(heard.effect._audio_data_updated)

    draw_while(heard, lambda: play_all(source, [False, True, False]))

    assert heard.blocks == [(5, True), (5, False), (5, False)]


def test_a_very_long_frame_brings_no_flood(
    heard: Heard, source: AudioAnalysisSource
) -> None:
    play_with_onset(source, False)

    draw_while(heard, lambda: play_all(source, [False] * (MOST_LATE_BLOCKS + 10)))

    assert len(heard.blocks) == 1 + MOST_LATE_BLOCKS


def test_an_old_hit_does_not_come_again(
    heard: Heard, source: AudioAnalysisSource
) -> None:
    play_with_onset(source, True)

    draw_while(heard, lambda: play_all(source, [False, False]))

    assert heard.blocks == [(1, True), (3, False), (3, False)]


def test_an_effect_that_is_stopped_during_a_frame_hears_nothing_more(
    heard: Heard, source: AudioAnalysisSource
) -> None:
    play_with_onset(source, False)

    def play_and_stop() -> None:
        play_with_onset(source, True)
        heard.effect._active = False

    draw_while(heard, play_and_stop)

    assert heard.blocks == [(1, False)]


def test_the_drawing_does_not_wait_for_a_block_that_is_being_worked_out(
    heard: Heard, source: AudioAnalysisSource
) -> None:
    """The other lights would wait with it. The audio thread tells the effect at the
    end of its round."""
    play_with_onset(source, False)
    at_work, go_on = threading.Event(), threading.Event()

    def slow_subscriber() -> None:
        at_work.set()
        assert go_on.wait(WAIT_S)

    source._callbacks = (*source._callbacks, slow_subscriber)
    audio_thread = threading.Thread(
        target=play_with_onset, args=(source, True), daemon=True
    )
    with heard.effect.lock:  # a frame is being drawn
        audio_thread.start()
        assert at_work.wait(WAIT_S)
    drawing = threading.Thread(target=heard.effect._hear_what_came, daemon=True)
    drawing.start()
    drawing.join(WAIT_S)
    assert not drawing.is_alive()
    # Not a part of this block and a part of the next one.
    assert heard.blocks == [(1, False)]

    go_on.set()
    audio_thread.join(WAIT_S)
    assert heard.blocks == [(1, False), (2, True)]


def test_no_block_is_told_twice(
    heard: Heard, source: AudioAnalysisSource, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The audio thread tells of it just when the drawing thread sees that it came."""
    play_with_onset(source, False)
    with heard.effect.lock:  # a frame is being drawn
        play_with_onset(source, True)
    real = source.block_lock

    class LockThatWasTaken:
        def acquire(self, blocking: bool) -> bool:
            with real:
                source.tell(heard.effect._audio_data_updated)
            return real.acquire(blocking=blocking)

        def release(self) -> None:
            real.release()

    monkeypatch.setattr(source, "block_lock", LockThatWasTaken())

    heard.effect._hear_what_came()

    assert heard.blocks == [(1, False), (2, True)]


def test_one_that_fails_after_a_frame_costs_no_frame(
    heard: Heard,
    source: AudioAnalysisSource,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def fail(data: AudioAnalysisSource) -> None:
        raise ValueError("an effect failed")

    monkeypatch.setattr(heard.effect, "audio_data_updated", fail)

    draw_while(heard, lambda: play_all(source, [False]))
    draw_while(heard, lambda: play_all(source, [False]))

    assert caplog.text.count("ValueError: an effect failed") == 1


class HearingPart:
    """A Blender whose mask hears the sound. Its other parts don't."""

    def __init__(
        self,
        core: MagicMock,
        source: AudioAnalysisSource,
        monkeypatch: pytest.MonkeyPatch,
        effect_type: str,
    ) -> None:
        config = PluginConfig.model_validate({})
        core.virtuals.set_effect(BIRD, "blender", config)
        blender = core.virtuals.get_or_raise(BIRD).active_effect
        assert isinstance(blender, EffectWithParts)
        self.blender = blender
        for name in ("foreground", "background"):
            silent = core.effects.create("gradient", ledfx=core, config=config)
            assert isinstance(silent, TemporalEffect)
            blender.put_part(name, silent)
            silent.step()  # the drawing thread may be late with it
        mask = core.effects.create(effect_type, ledfx=core, config=config)
        assert isinstance(mask, AudioReactiveEffect)
        blender.put_part("mask", mask)
        self.heard = Heard(mask, source, monkeypatch)


# One for strips, whose pixels are read, and one for a matrix, whose picture is.
@pytest.fixture(params=["energy", "equalizer2d"])
def hearing_part(
    core: MagicMock,
    source: AudioAnalysisSource,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
) -> HearingPart:
    return HearingPart(core, source, monkeypatch, request.param)


def test_a_part_hears_what_came_while_it_was_drawn(
    hearing_part: HearingPart, source: AudioAnalysisSource
) -> None:
    """As soon as its own picture is there, not only with the next frame."""
    blender, heard = hearing_part.blender, hearing_part.heard
    play_with_onset(source, False)

    with drawing_slowly(heard.effect, lambda: play_all(source, [True, False])):
        blender._render()

    assert heard.blocks == [(1, False), (3, True), (3, False)]


def test_a_part_hears_at_once_what_comes_while_another_is_drawn(
    hearing_part: HearingPart, source: AudioAnalysisSource
) -> None:
    """The lock of the Blender is held then, which the sound doesn't ask for."""
    blender, heard = hearing_part.blender, hearing_part.heard
    heard_in_time: list[tuple[int, bool]] = []

    def play() -> None:
        play_with_onset(source, True)
        heard_in_time.extend(heard.blocks)

    with drawing_slowly(blender.parts["foreground"], play):
        blender._render()

    assert heard_in_time == heard.blocks == [(1, True)]
