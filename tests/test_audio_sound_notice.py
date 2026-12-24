"""Clients hear when an open input goes from running to silent, or back."""

import copy
from unittest.mock import MagicMock

import numpy as np
import pytest

from ledfx.effects.audio import STREAM_IDLE_SECONDS, AudioInputSource
from ledfx.effects.melbank import MIC_RATE
from ledfx.events import Event, ResourceChangedEvent
from ledfx.song_parts import SongPart, SongParts
from tests.test_utilities.audio_core import (
    MICROPHONE,
    a_core,
    an_effect_callback,
    wait_out_the_idle_window,
)
from tests.test_utilities.fake_portaudio import FakePortAudio, listen, portaudio

__all__ = ["portaudio"]  # a fixture

BLOCKS_PER_SECOND = 60
MUSIC = 0.5
NOTHING = 0.0


class Page:
    """A page that reads the input's state when it is told to, and not else."""

    def __init__(self, core: MagicMock) -> None:
        self._core = core
        self.reads: list[str] = []
        core.events.add_listener(self._told, Event.RESOURCE_CHANGED)

    def _told(self, event: ResourceChangedEvent) -> None:
        assert (event.resource, event.id) == ("audio_device", None)
        self.reads.append(self._core.audio_service.input_status().state)


@pytest.fixture
def core(portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """A core whose clock is its fake loop's, with a microphone chosen."""
    monkeypatch.setattr(
        AudioInputSource,
        "_volume_filter",
        copy.deepcopy(AudioInputSource._volume_filter),
    )
    core = a_core(always_on=False, audio=MICROPHONE)
    monkeypatch.setattr("time.monotonic", core.loop.time)
    return core


def open_input(core: MagicMock) -> None:
    listen(core)
    core.loop.run_ready()


def hear(core: MagicMock, level: float, seconds: float) -> None:
    """The microphone sends blocks as loud as level for this long."""
    size = MIC_RATE // BLOCKS_PER_SECOND
    for _ in range(round(seconds * BLOCKS_PER_SECOND)):
        block = np.full(size, level, np.float32)
        core.audio_service.source._audio_sample_callback(block, size, None, None)
        core.loop.advance(1 / BLOCKS_PER_SECOND)


def test_a_page_hears_when_sound_begins_and_ends(core: MagicMock) -> None:
    page = Page(core)
    open_input(core)
    assert page.reads == ["silent"]  # it just opened

    hear(core, MUSIC, seconds=5)
    assert page.reads == ["silent", "running"]

    hear(core, NOTHING, seconds=5)
    assert page.reads == ["silent", "running", "silent"]


def test_the_gaps_between_beats_are_not_silence(core: MagicMock) -> None:
    page = Page(core)
    open_input(core)
    for _ in range(5):
        hear(core, MUSIC, seconds=0.1)
        hear(core, NOTHING, seconds=0.5)
        assert core.audio_service.input_status().state == "running"
    assert page.reads == ["silent", "running"]


def test_a_page_hears_of_the_music_after_the_input_closed_and_opened(
    core: MagicMock,
) -> None:
    """Before, it kept "silent", which it read as the input opened again."""
    page = Page(core)
    open_input(core)
    hear(core, MUSIC, seconds=1)
    core.audio_service.unsubscribe(an_effect_callback)
    hear(core, MUSIC, seconds=STREAM_IDLE_SECONDS - 0.5)
    wait_out_the_idle_window(core)
    assert page.reads == ["silent", "running", "idle"]

    open_input(core)
    hear(core, MUSIC, seconds=1)
    assert page.reads == ["silent", "running", "idle", "silent", "running"]


def test_an_input_that_stops_sending_is_silent(core: MagicMock) -> None:
    """A browser can stay connected and send nothing."""
    page = Page(core)
    open_input(core)
    hear(core, MUSIC, seconds=1)
    core.loop.advance(5)
    assert page.reads == ["silent", "running", "silent"]


def test_a_core_that_stops_tells_nothing(core: MagicMock) -> None:
    page = Page(core)
    open_input(core)
    hear(core, MUSIC, seconds=1)
    core.stopping = True
    core.loop.advance(5)
    assert page.reads == ["silent", "running"]


def test_a_new_min_volume_decides_what_is_silent(core: MagicMock) -> None:
    page = Page(core)
    open_input(core)
    hear(core, MUSIC, seconds=1)
    usual = core.config.audio
    core.audio_service.apply_audio_config(usual.model_copy(update={"min_volume": 1.0}))
    hear(core, MUSIC, seconds=3)
    assert page.reads == ["silent", "running", "silent"]

    core.audio_service.apply_audio_config(usual)
    hear(core, MUSIC, seconds=1)
    assert page.reads == ["silent", "running", "silent", "running"]


def test_a_page_hears_the_part_of_the_song_until_the_music_ends(
    core: MagicMock,
) -> None:
    core.song_parts = SongParts(core)
    told: list[SongPart | None] = []
    open_input(core)
    core.song_parts.watch(told.append)
    hear(core, MUSIC, seconds=1)
    assert told == [None, "normal"]
    hear(core, NOTHING, seconds=2)
    assert told == [None, "normal", None]
