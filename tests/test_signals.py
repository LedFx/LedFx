"""SignalWatchers: who hears what the sound does, and how often."""

import asyncio
from collections.abc import Callable, Collection
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock

import pytest

from ledfx import signals as signals_module
from ledfx.effect_builder.follow import Signals
from ledfx.effect_builder.sources import SourceName
from ledfx.effects.audio import AudioAnalysisSource
from ledfx.signals import SignalWatchers

KICK_AND_BASS: Collection[SourceName] = {"kick", "bass"}


class _Sound:
    """Sixty blocks of sound a second, with a kick in the blocks that are named."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *kicks: int) -> None:
        self.watchers = SignalWatchers(SimpleNamespace(loop=asyncio.get_running_loop()))
        self._now = 100.0
        self._block = 0
        monkeypatch.setattr(signals_module, "clock", lambda: self._now)
        self._audio = MagicMock(spec=AudioAnalysisSource)
        self._audio.beat_power.return_value = 0.5
        self._audio.bass_power.return_value = 0.25
        self._audio.kick_now.side_effect = lambda: self._block in kicks

    async def play(self, blocks: int) -> None:
        for _ in range(blocks):
            self.watchers.hear(cast(AudioAnalysisSource, self._audio))
            self._block += 1
            self._now += 1 / 60
        await asyncio.sleep(0)


Start = Callable[..., _Sound]


@pytest.fixture
def sound(monkeypatch: pytest.MonkeyPatch) -> Start:
    def start(*kicks: int) -> _Sound:
        return _Sound(monkeypatch, *kicks)

    return start


async def test_a_watcher_hears_its_sources_at_its_rate(sound: Start) -> None:
    song = sound()
    heard: list[Signals] = []
    song.watchers.watch(KICK_AND_BASS, 30, heard.append)
    await song.play(60)
    assert 29 <= len(heard) <= 31
    assert heard[-1].levels == {"bass": 0.5}


async def test_a_hit_between_two_messages_is_counted(sound: Start) -> None:
    song = sound(3, 5, 6)
    heard: list[Signals] = []
    song.watchers.watch(KICK_AND_BASS, 1, heard.append)
    await song.play(62)
    assert [signals.hits["kick"] for signals in heard] == [0, 3]


async def test_nobody_hears_more_after_the_end(sound: Start) -> None:
    song = sound()
    heard: list[Signals] = []
    stop = song.watchers.watch(KICK_AND_BASS, 60, heard.append)
    song.watchers.hear(song._audio)  # on its way to the loop
    stop()
    await song.play(5)
    assert heard == []
    song._audio.reset_mock()
    await song.play(1)
    song._audio.beat_power.assert_not_called()  # it works out nothing
