"""Unit tests for the Linux MPRIS Now Playing provider."""

import asyncio
import logging
import sys
from unittest.mock import AsyncMock, MagicMock, patch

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


class TestMPRISLifecycle:
    def test_start_non_linux_noop(self):
        p = _provider()
        with patch.object(sys, "platform", "darwin"):
            p.start()
        assert p._init_task is None

    def test_clear_resets_provider_state(self):
        p = _provider()
        p._active_player_name = "org.mpris.MediaPlayer2.spotify"
        p._active_player_owner = ":1.123"

        p.clear()

        assert p._active_player_name is None
        assert p._active_player_owner is None
        assert p._ledfx.now_playing.cleared_sources == [SOURCE_ID]


class TestMPRISSelection:
    async def test_select_best_player_prefers_playing(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        p = _provider()
        monkeypatch.setattr(
            p,
            "_list_mpris_players",
            AsyncMock(
                return_value=[
                    "org.mpris.MediaPlayer2.firefox",
                    "org.mpris.MediaPlayer2.spotify",
                ]
            ),
        )

        async def _status(name):
            return "Playing" if name.endswith("spotify") else "Paused"

        monkeypatch.setattr(p, "_get_playback_status", _status)
        monkeypatch.setattr(p, "_get_name_owner", AsyncMock(return_value=":1.55"))
        push_metadata = MagicMock()
        monkeypatch.setattr(p, "_schedule_push_metadata", push_metadata)

        await p._select_best_player()

        assert p._active_player_name == "org.mpris.MediaPlayer2.spotify"
        assert p._active_player_owner == ":1.55"
        assert push_metadata.called

    async def test_select_best_player_clears_when_none(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        p = _provider()
        p._active_player_name = "org.mpris.MediaPlayer2.spotify"
        monkeypatch.setattr(p, "_list_mpris_players", AsyncMock(return_value=[]))

        await p._select_best_player()

        assert p._active_player_name is None
        assert p._ledfx.now_playing.cleared_sources == [SOURCE_ID]


class TestMPRISMetadata:
    async def test_push_metadata_forwards_track(self, monkeypatch: pytest.MonkeyPatch):
        p = _provider()
        p._active_player_name = "org.mpris.MediaPlayer2.spotify"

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

        await p._push_metadata()

        source_id, metadata = p._ledfx.now_playing.last_metadata
        assert source_id == SOURCE_ID
        assert metadata.title == "Song"
        assert metadata.artist == "Artist"
        assert metadata.album == "Album"
        assert metadata.track_id == "/org/mpris/track/1"
        assert metadata.artwork_url is None
        assert p._ledfx.now_playing.covers_prepared == []

    @pytest.mark.parametrize(
        ("status", "playing"), [("Playing", True), ("Paused", False)]
    )
    async def test_the_length_is_in_seconds_and_a_pause_is_told(
        self, status: str, playing: bool, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        p = _provider()
        p._active_player_name = "org.mpris.MediaPlayer2.mpv"
        track = {
            "xesam:title": _Variant("Song"),
            "mpris:length": _Variant(120_500_000),
        }
        props = {"PlaybackStatus": _Variant(status), "Metadata": _Variant(track)}
        monkeypatch.setattr(
            p, "_call_method", AsyncMock(return_value=_Reply(body=[props]))
        )

        await p._push_metadata()

        assert p._ledfx.now_playing.last_metadata is not None
        _, metadata = p._ledfx.now_playing.last_metadata
        assert (metadata.duration, metadata.playing) == (120.5, playing)

    async def test_push_metadata_stopped_with_no_content_clears(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        p = _provider()
        p._active_player_name = "org.mpris.MediaPlayer2.spotify"

        props = {
            "PlaybackStatus": _Variant("Stopped"),
            "Metadata": _Variant({}),
        }
        monkeypatch.setattr(
            p, "_call_method", AsyncMock(return_value=_Reply(body=[props]))
        )

        await p._push_metadata()

        assert p._ledfx.now_playing.cleared_sources == [SOURCE_ID]


class TestMPRISArtworkRouting:
    async def test_provider_does_not_set_artwork_directly(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        p = _provider()
        p._active_player_name = "org.mpris.MediaPlayer2.spotify"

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

        await p._push_metadata()

        np = p._ledfx.now_playing
        assert np.covers_prepared == []
        assert np.clear_artwork_calls == []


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
            await asyncio.sleep(0.01)

        assert "start broke" in caplog.text

    async def test_a_failed_choice_of_player_is_logged(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        provider = _provider()
        provider._loop = asyncio.get_running_loop()
        broken = AsyncMock(side_effect=RuntimeError("choice broke"))
        monkeypatch.setattr(provider, "_list_mpris_players", broken)

        with caplog.at_level(logging.ERROR):
            provider._schedule_select_best_player()
            await asyncio.sleep(0.01)

        assert "choice broke" in caplog.text

    async def test_failed_metadata_is_logged(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        provider = _provider()
        provider._loop = asyncio.get_running_loop()
        provider._active_player_name = "org.mpris.MediaPlayer2.spotify"
        broken = AsyncMock(side_effect=RuntimeError("metadata broke"))
        monkeypatch.setattr(provider, "_call_method", broken)

        with caplog.at_level(logging.ERROR):
            provider._schedule_push_metadata()
            await asyncio.sleep(0.01)

        assert "metadata broke" in caplog.text

    async def test_a_pause_during_a_push_is_pushed_too(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The player may have answered the first push before it paused."""
        provider = _provider()
        provider._loop = asyncio.get_running_loop()
        asked, may_answer = asyncio.Event(), asyncio.Event()
        push = AsyncMock()

        async def slow_push() -> None:
            asked.set()
            await may_answer.wait()

        push.side_effect = slow_push
        monkeypatch.setattr(provider, "_push_metadata", push)

        provider._schedule_push_metadata()
        await asked.wait()
        provider._schedule_push_metadata()
        may_answer.set()
        assert provider._push_task is not None
        await provider._push_task

        assert push.await_count == 2
