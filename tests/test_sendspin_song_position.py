"""Where in the song a Sendspin server is: from its metadata to LedFx's now playing."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest

pytest.importorskip("aiosendspin", exc_type=ImportError)

from aiosendspin.models.metadata import MetadataStatePayload, Progress

from ledfx.nowplaying.service import NowPlayingService
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_sendspin import FakeServer, open_stream, wait_until

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from ledfx.nowplaying.models import TrackMetadata

SECOND_US = 1_000_000


@pytest.fixture
def ledfx(tmp_path: Path) -> MagicMock:
    def at_once(callback: Callable[..., object], *args: object) -> None:
        callback(*args)

    ledfx = fake_ledfx()
    ledfx.config_dir = str(tmp_path)
    ledfx.loop.call_soon_threadsafe.side_effect = at_once
    ledfx.now_playing = NowPlayingService(ledfx)
    return ledfx


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> FakeServer:
    return FakeServer(monkeypatch)


@pytest.fixture
def connected(server: FakeServer, ledfx: MagicMock) -> Iterator[None]:
    with open_stream(server, ledfx=ledfx):
        yield


def song(
    server: FakeServer, progress: Progress | None, *, seconds_old: int = 0
) -> MetadataStatePayload:
    return MetadataStatePayload(
        timestamp=server.clock_us - seconds_old * SECOND_US,
        title="Song",
        progress=progress,
    )


def shown(ledfx: MagicMock) -> TrackMetadata:
    track = ledfx.now_playing.get_current().metadata
    assert track is not None
    return track


@pytest.mark.usefixtures("connected")
@pytest.mark.parametrize(
    ("progress", "seconds_old", "position", "duration", "playing"),
    [
        (Progress(45000, 210000, 1000), 0, 45.0, 210.0, True),
        (Progress(45000, 210000, 0), 2, 45.0, 210.0, False),
        # A server tells a client that comes later what it told the others.
        (Progress(45000, 210000, 1000), 2, 47.0, 210.0, True),
        # 0 is a length that the server doesn't know, as of a radio station.
        (Progress(45000, 0, 1000), 0, 45.0, None, True),
        (None, 0, None, None, None),
    ],
)
def test_the_progress_is_kept(
    server: FakeServer,
    ledfx: MagicMock,
    progress: Progress | None,
    seconds_old: int,
    position: float | None,
    duration: float | None,
    playing: bool | None,
) -> None:
    server.tell_track(song(server, progress, seconds_old=seconds_old))

    track = shown(ledfx)
    assert (track.position, track.duration, track.playing) == (
        position,
        duration,
        playing,
    )


def test_the_position_comes_once_the_clocks_agree(
    server: FakeServer, ledfx: MagicMock
) -> None:
    """The first metadata after a connect can come before."""
    server.is_synchronized = False
    with open_stream(server, ledfx=ledfx):
        for position_ms in (45000, 90000):  # the newest one counts
            server.tell_track(song(server, Progress(position_ms, 210000, 1000)))
        track = shown(ledfx)
        assert (track.position, track.duration, track.playing) == (None, 210.0, True)

        server.is_synchronized = True
        wait_until(lambda: shown(ledfx).position is not None)

        track = shown(ledfx)
        assert (track.title, track.position) == ("Song", 90.0)
        assert (track.duration, track.playing) == (210.0, True)
        assert server.attempts == 1  # it is still the same connection


def test_nothing_plays_once_the_clocks_agree(
    server: FakeServer, ledfx: MagicMock
) -> None:
    server.is_synchronized = False
    with open_stream(server, ledfx=ledfx):
        tasks = server.running_tasks()
        server.is_synchronized = True
        wait_until(lambda: server.running_tasks() < tasks)

        assert ledfx.now_playing.get_current().metadata is None
        assert server.attempts == 1
