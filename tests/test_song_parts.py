"""SongParts: who hears which part of a song plays, and when."""

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from ledfx.effects.audio import (
    SECTION_BREAKDOWN,
    SECTION_BUILDUP,
    SECTION_DROP,
    SECTION_OTHER,
    AudioAnalysisSource,
    SongSection,
)
from ledfx.song_parts import SongPart, SongParts


class _Song:
    """Blocks of sound, each in a section of the tracker."""

    def __init__(self) -> None:
        self.sound = SimpleNamespace(hears_sound=True)
        self.parts = SongParts(
            SimpleNamespace(loop=asyncio.get_running_loop(), audio_service=self.sound)
        )
        self.audio = MagicMock(spec=AudioAnalysisSource)

    async def play(self, *sections: int) -> None:
        for section in sections:
            self.audio.sections.return_value = SongSection(section, 0.5, 0.0, False)
            self.parts.hear(self.audio)
            await asyncio.sleep(0)


@pytest.fixture
async def song() -> _Song:
    return _Song()


async def test_a_watcher_is_told_each_change_once(song: _Song) -> None:
    told: list[SongPart | None] = []
    song.parts.watch(told.append)
    await song.play(SECTION_OTHER, SECTION_OTHER, SECTION_BUILDUP, SECTION_BUILDUP)
    await song.play(SECTION_DROP, SECTION_BREAKDOWN, SECTION_OTHER)
    assert told == [None, "normal", "build", "drop", "breakdown", "normal"]


async def test_nothing_is_worked_out_while_nobody_watches(song: _Song) -> None:
    await song.play(SECTION_DROP)
    stop = song.parts.watch(MagicMock())
    song.audio.sections.assert_not_called()
    await song.play(SECTION_DROP)
    song.audio.sections.assert_called_once()
    stop()
    await song.play(SECTION_BUILDUP)
    song.audio.sections.assert_called_once()


async def test_a_watcher_that_stopped_is_told_nothing_more(song: _Song) -> None:
    gone, still_there = MagicMock(), MagicMock()
    stop = song.parts.watch(gone)
    song.parts.watch(still_there)
    song.audio.sections.return_value = SongSection(SECTION_DROP, 0.5, 0.0, False)
    song.parts.hear(song.audio)  # on its way to the loop
    stop()
    await asyncio.sleep(0)
    gone.assert_called_once_with(None)
    still_there.assert_called_with("drop")


async def test_in_silence_it_hears_no_part(song: _Song) -> None:
    """The tracker goes on with the last one."""
    told: list[SongPart | None] = []
    song.parts.watch(told.append)
    await song.play(SECTION_DROP)
    song.sound.hears_sound = False
    song.parts.tell()
    await song.play(SECTION_DROP)
    song.sound.hears_sound = True
    song.parts.tell()
    assert told == [None, "drop", None, "drop"]
