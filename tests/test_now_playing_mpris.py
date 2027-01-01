"""Unit tests for the Linux MPRIS Now Playing provider."""

import asyncio
import logging
import sys
from unittest.mock import AsyncMock, patch

import pytest

from ledfx.nowplaying.providers.mpris import (
    SOURCE_ID,
    MPRISNowPlayingProvider,
)

dbus_fast = pytest.importorskip("dbus_fast")
MessageType = dbus_fast.MessageType


class _Variant:
    def __init__(self, value):
        self.value = value


class _Reply:
    def __init__(self, body=None, message_type=MessageType.METHOD_RETURN):
        self.body = body if body is not None else []
        self.message_type = message_type


class _DummyNowPlaying:
    def __init__(self):
        self.last_metadata = None
        self.cleared_sources = []
        self.covers_prepared = []
        self.clear_artwork_calls = []

    def set_metadata(self, source_id, metadata):
        self.last_metadata = (source_id, metadata)
        return True

    def clear(self, source_id):
        self.cleared_sources.append(source_id)

    def prepare_artwork(self, source_id: str, data: bytes, content_type: str) -> None:
        self.covers_prepared.append((source_id, data, content_type))

    def clear_artwork(self, source_id):
        self.clear_artwork_calls.append(source_id)


class _DummyLedFx:
    def __init__(self):
        self.now_playing = _DummyNowPlaying()


def _provider():
    return MPRISNowPlayingProvider(_DummyLedFx())


async def _push(p: MPRISNowPlayingProvider) -> None:
    """Has one player change, and waits until LedFx knows."""
    p._players[":1.5"] = {"org.mpris.MediaPlayer2.spotify"}
    p._changed.add(":1.5")
    await p._push_until_current()


class TestMPRISLifecycle:
    def test_start_non_linux_noop(self):
        p = _provider()
        with patch.object(sys, "platform", "darwin"):
            p.start()
        assert p._init_task is None


class TestMPRISMetadata:
    async def test_push_metadata_forwards_track(self, monkeypatch: pytest.MonkeyPatch):
        p = _provider()
        props = {
            "PlaybackStatus": _Variant("Playing"),
            "Metadata": _Variant(
                {
                    "xesam:title": _Variant("Song"),
                    "xesam:artist": _Variant(["Artist"]),
                    "xesam:album": _Variant("Album"),
                    "mpris:trackid": _Variant("/org/mpris/track/1"),
                    "mpris:artUrl": _Variant("https://example.com/art.jpg"),
                }
            ),
        }
        monkeypatch.setattr(
            p, "_call_method", AsyncMock(return_value=_Reply(body=[props]))
        )

        await _push(p)

        player_id, metadata = p._ledfx.now_playing.last_metadata
        assert player_id == "mpris:1.5"
        assert metadata.source_id == SOURCE_ID
        assert metadata.title == "Song"
        assert metadata.artist == "Artist"
        assert metadata.album == "Album"
        assert metadata.track_id == "/org/mpris/track/1"
        assert metadata.artwork_url is None
        assert p._ledfx.now_playing.covers_prepared == []

    @pytest.mark.parametrize(
        ("track_id", "is_song"),
        [
            ("/com/spotify/track/2JRo0gjbX4GrCqBYdRohoo", True),
            ("/com/spotify/local/abc", True),
            ("/com/spotify/ad/2JRo0gjbX4GrCqBYdRohoo", False),
            ("spotify:ad:2JRo0gjbX4GrCqBYdRohoo", False),
            ("/com/spotify/episode/2JRo0gjbX4GrCqBYdRohoo", False),
            ("/org/videolan/vlc/playlist/4", True),
            (None, True),
        ],
    )
    async def test_spotify_tells_an_advert_and_a_podcast_from_a_song(
        self, track_id: str | None, is_song: bool, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        p = _provider()
        track = {"xesam:title": _Variant("Title"), "mpris:trackid": _Variant(track_id)}
        props = {"PlaybackStatus": _Variant("Playing"), "Metadata": _Variant(track)}
        monkeypatch.setattr(
            p, "_call_method", AsyncMock(return_value=_Reply(body=[props]))
        )

        await _push(p)

        assert p._ledfx.now_playing.last_metadata is not None
        _, metadata = p._ledfx.now_playing.last_metadata
        assert metadata.is_song is is_song

    @pytest.mark.parametrize(
        ("status", "playing"), [("Playing", True), ("Paused", False)]
    )
    async def test_the_length_is_in_seconds_and_a_pause_is_told(
        self, status: str, playing: bool, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        p = _provider()
        track = {
            "xesam:title": _Variant("Song"),
            "mpris:length": _Variant(120_500_000),
        }
        props = {"PlaybackStatus": _Variant(status), "Metadata": _Variant(track)}
        monkeypatch.setattr(
            p, "_call_method", AsyncMock(return_value=_Reply(body=[props]))
        )

        await _push(p)

        assert p._ledfx.now_playing.last_metadata is not None
        _, metadata = p._ledfx.now_playing.last_metadata
        assert (metadata.duration, metadata.playing) == (120.5, playing)

    async def test_a_stopped_player_clears_its_track(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        p = _provider()
        track = {"xesam:title": _Variant("The last one")}
        props = {"PlaybackStatus": _Variant("Stopped"), "Metadata": _Variant(track)}
        monkeypatch.setattr(
            p, "_call_method", AsyncMock(return_value=_Reply(body=[props]))
        )

        await _push(p)

        assert p._ledfx.now_playing.cleared_sources == ["mpris:1.5"]

    async def test_a_player_that_does_not_answer_keeps_its_track(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        p = _provider()
        monkeypatch.setattr(p, "_call_method", AsyncMock(return_value=None))

        await _push(p)

        assert p._ledfx.now_playing.last_metadata is None
        assert p._ledfx.now_playing.cleared_sources == []


class TestMPRISArtworkRouting:
    async def test_provider_does_not_set_artwork_directly(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        p = _provider()
        props = {
            "PlaybackStatus": _Variant("Playing"),
            "Metadata": _Variant(
                {
                    "xesam:title": _Variant("Song"),
                    "xesam:artist": _Variant(["Artist"]),
                    "xesam:album": _Variant("Album"),
                    "mpris:artUrl": _Variant("file:///tmp/cover.png"),
                }
            ),
        }
        monkeypatch.setattr(
            p, "_call_method", AsyncMock(return_value=_Reply(body=[props]))
        )

        await _push(p)

        np = p._ledfx.now_playing
        assert np.covers_prepared == []
        assert np.clear_artwork_calls == []


async def _ended(task: asyncio.Task[None] | None) -> None:
    """Waits until the task has ended, and the provider has logged its failure: a
    task's done callbacks run in the order they were added, and this wait's is last."""
    assert task is not None
    await asyncio.wait({task})


class TestMPRISFailures:
    """Nothing awaits the provider's tasks, so each must log its own failure."""

    async def test_a_start_that_fails_is_logged(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        provider = _provider()
        broken = AsyncMock(side_effect=RuntimeError("start broke"))
        monkeypatch.setattr(provider, "_initialize", broken)
        monkeypatch.setattr(sys, "platform", "linux")

        with caplog.at_level(logging.ERROR):
            provider.start()
            await _ended(provider._init_task)

        assert "start broke" in caplog.text

    async def test_failed_metadata_is_logged(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        provider = _provider()
        provider._loop = asyncio.get_running_loop()
        broken = AsyncMock(side_effect=RuntimeError("metadata broke"))
        monkeypatch.setattr(provider, "_call_method", broken)

        with caplog.at_level(logging.ERROR):
            provider._schedule_push_metadata(":1.5")
            await _ended(provider._push_task)

        assert "metadata broke" in caplog.text

    async def test_a_pause_during_a_push_is_pushed_too(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The player may have answered the first push before it paused."""
        provider = _provider()
        provider._loop = asyncio.get_running_loop()
        asked, may_answer = asyncio.Event(), asyncio.Event()
        read = AsyncMock()

        async def slow_read(_owner: str) -> None:
            asked.set()
            await may_answer.wait()

        read.side_effect = slow_read
        monkeypatch.setattr(provider, "_read_properties", read)

        provider._schedule_push_metadata(":1.5")
        await asked.wait()
        provider._schedule_push_metadata(":1.5")
        may_answer.set()
        assert provider._push_task is not None
        await provider._push_task

        assert read.await_count == 2
