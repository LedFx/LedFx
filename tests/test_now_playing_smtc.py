"""Unit tests for the SMTC (Windows System Media Transport Controls) Now Playing provider."""

import asyncio
import logging
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from typing_extensions import override

from ledfx.assets import Assets
from ledfx.core import LedFxCore
from ledfx.nowplaying.models import TrackMetadata
from ledfx.nowplaying.providers.smtc import (
    SOURCE_ID,
    SMTCNowPlayingProvider,
)
from ledfx.nowplaying.service import NowPlayingService
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_web import png_bytes

# ------------------------------------------------------------------
# WinRT stub helpers
# ------------------------------------------------------------------


class _FakeToken:
    pass


class _FakeProps:
    def __init__(self, title="", artist="", album=""):
        self.title = title
        self.artist = artist
        self.album_title = album


class _FakeSession:
    def __init__(self, props=None, fail_props=False, app_id: str = "Player.exe"):
        self._props = props
        self._fail_props = fail_props
        self.source_app_user_model_id = app_id

    async def try_get_media_properties_async(self):
        if self._fail_props:
            raise RuntimeError("props failed")
        return self._props

    def add_media_properties_changed(self, cb):
        return _FakeToken()

    def remove_media_properties_changed(self, tok):
        pass


class _FakeManager:
    def __init__(self, session=None):
        self._session = session

    def get_current_session(self):
        return self._session

    def add_current_session_changed(self, cb):
        return _FakeToken()

    def remove_current_session_changed(self, tok):
        pass


def _inject_winrt_modules(monkeypatch, manager=None, fail_request=False):
    """Inject fake winrt.windows.media.control into sys.modules."""
    control_mod = ModuleType("winrt.windows.media.control")

    media_manager_cls = MagicMock()
    if fail_request:
        media_manager_cls.request_async = AsyncMock(
            side_effect=RuntimeError("request failed")
        )
    else:
        media_manager_cls.request_async = AsyncMock(
            return_value=manager or _FakeManager()
        )
    control_mod.GlobalSystemMediaTransportControlsSessionManager = media_manager_cls

    for key in ("winrt", "winrt.windows", "winrt.windows.media"):
        if key not in sys.modules:
            monkeypatch.setitem(sys.modules, key, ModuleType(key))
    monkeypatch.setitem(sys.modules, "winrt.windows.media.control", control_mod)
    return control_mod


# ------------------------------------------------------------------
# Fixtures
# ------------------------------------------------------------------


class _DummyEvents:
    def __init__(self):
        self.fired = []

    def fire_event(self, event):
        self.fired.append(event)


class _DummyLedFx:
    def __init__(self, config_dir: Path) -> None:
        fake = fake_ledfx()
        self.config_dir = str(config_dir)
        self.loop = fake.loop
        self.config = fake.config
        self.config_store = fake.config_store
        self.audio_service = fake.audio_service
        self.asset_work = fake.asset_work
        self.events = _DummyEvents()
        self.assets = Assets(cast(LedFxCore, self))
        self.now_playing = NowPlayingService(self)


@pytest.fixture
def ledfx(finds_no_album_art: None, tmp_path: Path) -> _DummyLedFx:
    return _DummyLedFx(tmp_path)


@pytest.fixture
def provider(ledfx):
    return SMTCNowPlayingProvider(ledfx)


# ------------------------------------------------------------------
# Lifecycle tests
# ------------------------------------------------------------------


class TestSMTCProviderLifecycle:
    def test_init_state(self, ledfx):
        p = SMTCNowPlayingProvider(ledfx)
        assert p._manager is None
        assert p._manager_token is None
        assert p._session is None
        assert p._session_tokens == []
        assert p._init_task is None
        assert p._last_title is None
        assert p._last_artist is None
        assert p._last_album is None

    def test_start_non_windows_noop(self, provider):
        with patch.object(sys, "platform", "linux"):
            provider.start()
        assert provider._init_task is None

    async def test_start_on_windows_creates_task(self, provider, monkeypatch):
        _inject_winrt_modules(monkeypatch)
        with patch.object(sys, "platform", "win32"):
            provider.start()
        assert provider._init_task is not None
        provider._init_task.cancel()

    async def test_start_idempotent_while_running(self, provider, monkeypatch):
        _inject_winrt_modules(monkeypatch)
        with patch.object(sys, "platform", "win32"):
            provider.start()
            first_task = provider._init_task
            provider.start()  # second call should be a no-op
        assert provider._init_task is first_task
        first_task.cancel()

    async def test_stop_cancels_init_task(self, provider, monkeypatch):
        _inject_winrt_modules(monkeypatch)
        with patch.object(sys, "platform", "win32"):
            provider.start()
        assert provider._init_task is not None
        provider.stop()
        assert provider._init_task is None

    def test_stop_clears_state(self, provider):
        provider._last_title = "Song"
        provider._last_artist = "Artist"
        provider.stop()
        assert provider._last_title is None
        assert provider._last_artist is None

    def test_stop_when_never_started(self, provider):
        """stop() should not raise even if start() was never called."""
        provider.stop()  # should not raise


# ------------------------------------------------------------------
# Initialization tests
# ------------------------------------------------------------------


class TestSMTCInitialize:
    async def test_import_error_silently_returns(self, provider, monkeypatch):
        """If winrt is not available, _initialize() silently returns."""
        # Setting an entry to None in sys.modules forces ImportError
        # even when the real package is installed.
        with patch.dict(
            sys.modules,
            {
                "winrt": None,
                "winrt.windows": None,
                "winrt.windows.media": None,
                "winrt.windows.media.control": None,
            },
        ):
            await provider._initialize()
        assert provider._manager is None

    async def test_request_async_failure(
        self,
        provider: SMTCNowPlayingProvider,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """If request_async raises, manager stays None. Some Windows have no
        media controls, which is no fault of LedFx: an error would send a crash
        report."""
        _inject_winrt_modules(monkeypatch, fail_request=True)
        await provider._initialize()
        assert provider._manager is None
        [record] = caplog.records
        assert record.levelno == logging.WARNING
        assert "request failed" in record.getMessage()

    async def test_subscribes_to_session_changed(self, provider, monkeypatch):
        """After successful init, manager and token are stored."""
        manager = _FakeManager(session=None)
        _inject_winrt_modules(monkeypatch, manager=manager)
        await provider._initialize()
        assert provider._manager is manager
        assert provider._manager_token is not None

    async def test_attaches_to_existing_session(self, provider, monkeypatch, ledfx):
        """If a session is already active, initial metadata is fetched."""
        props = _FakeProps(title="Song", artist="Artist", album="Album")
        session = _FakeSession(props=props)
        manager = _FakeManager(session=session)
        _inject_winrt_modules(monkeypatch, manager=manager)

        await provider._initialize()

        state = ledfx.now_playing.get_current()
        assert state.metadata is not None
        assert state.metadata.title == "Song"
        assert state.metadata.artist == "Artist"

    async def test_no_active_session_at_startup(self, provider, monkeypatch, ledfx):
        """If no session is active at startup, state stays empty."""
        manager = _FakeManager(session=None)
        _inject_winrt_modules(monkeypatch, manager=manager)

        await provider._initialize()

        state = ledfx.now_playing.get_current()
        assert state.metadata is None


# ------------------------------------------------------------------
# Session attachment tests
# ------------------------------------------------------------------


class TestAttachToSession:
    async def test_none_session_no_clear_when_empty(self, provider):
        """Attaching None when no previous content does not clear."""
        cleared = []
        provider._ledfx.now_playing.clear = lambda sid: cleared.append(sid)
        await provider._attach_to_session(None)
        assert cleared == []

    async def test_none_session_clears_when_had_content(self, provider):
        """Attaching None when we had previous content triggers a clear."""
        provider._last_title = "Old Song"
        cleared = []
        provider._ledfx.now_playing.clear = lambda sid: cleared.append(sid)

        await provider._attach_to_session(None)

        assert SOURCE_ID in cleared

    async def test_attach_new_session_subscribes_events(self, provider):
        """Attaching a session subscribes to media_properties_changed."""
        props = _FakeProps(title="T", artist="A", album="B")
        session = _FakeSession(props=props)
        await provider._attach_to_session(session)
        assert len(provider._session_tokens) == 1

    async def test_attach_replaces_previous_session(self, provider):
        """Attaching a new session detaches the previous one first."""
        props1 = _FakeProps(title="Song1")
        session1 = _FakeSession(props=props1)
        await provider._attach_to_session(session1)

        props2 = _FakeProps(title="Song2")
        session2 = _FakeSession(props=props2)
        await provider._attach_to_session(session2)

        assert provider._session is session2
        state = provider._ledfx.now_playing.get_current()
        assert state.metadata.title == "Song2"

    def test_detach_clears_tokens_and_session(self, provider):
        provider._session = MagicMock()
        provider._session_tokens = [(MagicMock(), _FakeToken())]
        provider._detach_session_events()
        assert provider._session_tokens == []
        assert provider._session is None


# ------------------------------------------------------------------
# Metadata fetch tests
# ------------------------------------------------------------------


class TestFetchAndPushMetadata:
    async def test_no_session_returns_early(self, provider):
        """With no session, _fetch_and_push_metadata() is a no-op."""
        provider._session = None
        await provider._fetch_and_push_metadata()
        state = provider._ledfx.now_playing.get_current()
        assert state.metadata is None

    async def test_props_failure_returns_early(self, provider):
        """If try_get_media_properties_async raises, we swallow it."""
        provider._session = _FakeSession(fail_props=True)
        await provider._fetch_and_push_metadata()
        assert provider._ledfx.now_playing.get_current().metadata is None

    async def test_none_props_triggers_maybe_clear(self, provider):
        """If props is None, previously cached content is cleared."""
        provider._session = _FakeSession(props=None)
        provider._last_title = "Old"
        cleared = []
        provider._ledfx.now_playing.clear = lambda sid: cleared.append(sid)

        await provider._fetch_and_push_metadata()

        assert SOURCE_ID in cleared

    async def test_basic_metadata_forwarded(self, provider, ledfx):
        """Full title/artist/album are forwarded to NowPlayingService."""
        props = _FakeProps(title="My Song", artist="My Artist", album="My Album")
        provider._session = _FakeSession(props=props)

        await provider._fetch_and_push_metadata()

        state = ledfx.now_playing.get_current()
        assert state.active_source_id == SOURCE_ID
        assert state.metadata.title == "My Song"
        assert state.metadata.artist == "My Artist"
        assert state.metadata.album == "My Album"

    async def test_empty_string_fields_become_none(self, provider, ledfx):
        """Empty string title/artist/album are coerced to None."""
        props = _FakeProps(title="", artist="", album="")
        provider._session = _FakeSession(props=props)

        await provider._fetch_and_push_metadata()

        state = ledfx.now_playing.get_current()
        assert state.metadata.title is None
        assert state.metadata.artist is None
        assert state.metadata.album is None

    async def test_no_now_playing_attr_returns_early(self, provider):
        """If now_playing is not on ledfx yet, no error is raised."""
        del provider._ledfx.now_playing
        props = _FakeProps(title="Song")
        provider._session = _FakeSession(props=props)
        # Should not raise
        await provider._fetch_and_push_metadata()

    async def test_cache_updated_after_fetch(self, provider):
        """_last_title/artist/album are updated after a successful fetch."""
        props = _FakeProps(title="T", artist="A", album="B")
        provider._session = _FakeSession(props=props)

        await provider._fetch_and_push_metadata()

        assert provider._last_title == "T"
        assert provider._last_artist == "A"
        assert provider._last_album == "B"


APPLE_MUSIC = "AppleInc.AppleMusicWin_nzyj5cx40ttqa!App"


class TestAppleMusic:
    """The app on Windows sends the artist and the album in one field, as
    github.com/steedsha/AMSMTCFix and github.com/dagkan/lastfm-scrobbler found."""

    @staticmethod
    async def _shown(
        provider: SMTCNowPlayingProvider,
        ledfx: _DummyLedFx,
        app_id: str,
        artist: str,
        album: str,
    ) -> tuple[str | None, str | None]:
        provider._session = _FakeSession(
            _FakeProps("Song", artist, album), app_id=app_id
        )
        await provider._fetch_and_push_metadata()
        track = ledfx.now_playing.get_current().metadata
        assert track is not None
        return track.artist, track.album

    @pytest.mark.parametrize("app_id", [APPLE_MUSIC, "AppleMusic.exe"])
    @pytest.mark.parametrize(
        ("sent", "artist", "album"),
        [
            ("Lorde — Melodrama", "Lorde", "Melodrama"),
            # In French, in other languages of Europe, and from right to left.
            (
                "Daft Punk\u00a0— Random Access Memories",
                "Daft Punk",
                "Random Access Memories",
            ),
            ("Rammstein \u2013 Mutter", "Rammstein", "Mutter"),
            ("Fairuz \u2013\u200f Kifak Inta", "Fairuz", "Kifak Inta"),
            # Several artists stay together, and a shorter dash is part of a name.
            ("Queen & David Bowie — Hot Space", "Queen & David Bowie", "Hot Space"),
            ("Lorde — Melodrama \u2013 Live", "Lorde", "Melodrama \u2013 Live"),
        ],
    )
    async def test_the_artist_is_parted_from_the_album(
        self,
        provider: SMTCNowPlayingProvider,
        ledfx: _DummyLedFx,
        app_id: str,
        sent: str,
        artist: str,
        album: str,
    ) -> None:
        assert await self._shown(provider, ledfx, app_id, sent, "") == (artist, album)

    @pytest.mark.parametrize(
        "sent",
        ["Lorde", "Jay-Z - Live", "One — Two — Three", "Lorde — ", " — Melodrama"],
    )
    async def test_a_text_that_leaves_a_doubt_stays(
        self, provider: SMTCNowPlayingProvider, ledfx: _DummyLedFx, sent: str
    ) -> None:
        assert await self._shown(provider, ledfx, APPLE_MUSIC, sent, "") == (sent, None)

    @pytest.mark.parametrize(
        ("sent", "artist"),
        [
            ("A-Ha", "A-Ha"),
            ("One — Two — Hunting High and Low", "One — Two"),
            ("One — Two", "One — Two"),
        ],
    )
    async def test_an_album_of_its_own_says_where_the_artist_ends(
        self,
        provider: SMTCNowPlayingProvider,
        ledfx: _DummyLedFx,
        sent: str,
        artist: str,
    ) -> None:
        album = "Hunting High and Low"
        shown = await self._shown(provider, ledfx, APPLE_MUSIC, sent, album)
        assert shown == (artist, album)

    async def test_another_app_keeps_its_artist(
        self, provider: SMTCNowPlayingProvider, ledfx: _DummyLedFx
    ) -> None:
        shown = await self._shown(provider, ledfx, "Spotify.exe", "One — Two", "")
        assert shown == ("One — Two", None)


# ------------------------------------------------------------------
# State helper tests
# ------------------------------------------------------------------


class TestStateMethods:
    def test_maybe_clear_noop_when_no_content(self, provider):
        """_maybe_clear() does nothing when all cached values are None."""
        cleared = []
        provider._ledfx.now_playing.clear = lambda sid: cleared.append(sid)
        provider._maybe_clear()
        assert cleared == []

    def test_maybe_clear_fires_when_title_set(self, provider):
        provider._last_title = "Song"
        cleared = []
        provider._ledfx.now_playing.clear = lambda sid: cleared.append(sid)
        provider._maybe_clear()
        assert SOURCE_ID in cleared

    def test_maybe_clear_fires_when_artist_set(self, provider):
        provider._last_artist = "Artist"
        cleared = []
        provider._ledfx.now_playing.clear = lambda sid: cleared.append(sid)
        provider._maybe_clear()
        assert SOURCE_ID in cleared

    def test_maybe_clear_fires_when_album_set(self, provider):
        provider._last_album = "Album"
        cleared = []
        provider._ledfx.now_playing.clear = lambda sid: cleared.append(sid)
        provider._maybe_clear()
        assert SOURCE_ID in cleared

    def test_clear_resets_cache(self, provider):
        provider._last_title = "T"
        provider._last_artist = "A"
        provider._last_album = "B"
        provider.clear()
        assert provider._last_title is None
        assert provider._last_artist is None
        assert provider._last_album is None

    def test_clear_calls_now_playing_clear(self, provider):
        cleared = []
        provider._ledfx.now_playing.clear = lambda sid: cleared.append(sid)
        provider.clear()
        assert SOURCE_ID in cleared

    def test_clear_no_now_playing(self, provider):
        """clear() does not raise if now_playing is absent."""
        del provider._ledfx.now_playing
        provider.clear()  # should not raise


# ------------------------------------------------------------------
# Events from WinRT's threads
# ------------------------------------------------------------------


class _EventManager(_FakeManager):
    """A manager whose session change event the test fires."""

    def __init__(self, session: _FakeSession | None = None) -> None:
        super().__init__(session)
        self.session_changed: Callable[[_FakeManager, object], None] | None = None

    @override
    def add_current_session_changed(
        self, cb: Callable[[_FakeManager, object], None]
    ) -> _FakeToken:
        self.session_changed = cb
        return _FakeToken()

    async def change_session(self, session: _FakeSession) -> None:
        """Fire the event on a thread of its own, as WinRT does. What it hands
        to the loop is queued, not run, when this returns."""
        self._session = session
        assert self.session_changed is not None
        await asyncio.to_thread(self.session_changed, self, None)


class _WaitingSession(_FakeSession):
    """A session whose properties arrive when the test lets them."""

    def __init__(self, props: _FakeProps) -> None:
        super().__init__(props)
        self.asked = asyncio.Event()
        self.may_answer = asyncio.Event()

    @override
    async def try_get_media_properties_async(self) -> _FakeProps | None:
        self.asked.set()
        await self.may_answer.wait()
        return self._props


async def _let_tasks_run() -> None:
    for _ in range(20):
        await asyncio.sleep(0)


async def _started(
    provider: SMTCNowPlayingProvider,
    monkeypatch: pytest.MonkeyPatch,
    session: _FakeSession | None = None,
) -> _EventManager:
    manager = _EventManager(session)
    # It reads the timing in a thread, which _let_tasks_run would not wait for.
    timing = AsyncMock(return_value=(None, None, None))
    monkeypatch.setattr(provider, "_read_timing", timing)
    _inject_winrt_modules(monkeypatch, manager)
    monkeypatch.setattr(sys, "platform", "win32")
    provider.start()
    await _let_tasks_run()
    return manager


class TestEventsFromOtherThreads:
    async def test_a_session_change_that_fails_is_logged(
        self,
        provider: SMTCNowPlayingProvider,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        manager = await _started(provider, monkeypatch)
        broken = MagicMock(side_effect=RuntimeError("no such session"))
        session = _FakeSession(_FakeProps("Song", "Artist"))
        monkeypatch.setattr(session, "add_media_properties_changed", broken)

        with caplog.at_level(logging.ERROR):
            await manager.change_session(session)
            await _let_tasks_run()

        assert "no such session" in caplog.text

    async def test_a_start_that_fails_is_logged(
        self,
        provider: SMTCNowPlayingProvider,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        session = _FakeSession(_FakeProps("Song", "Artist"))
        broken = MagicMock(side_effect=RuntimeError("no such session"))
        monkeypatch.setattr(session, "add_media_properties_changed", broken)

        with caplog.at_level(logging.ERROR):
            await _started(provider, monkeypatch, session)

        assert "no such session" in caplog.text

    async def test_a_track_change_that_fails_is_logged(
        self,
        provider: SMTCNowPlayingProvider,
        monkeypatch: pytest.MonkeyPatch,
        ledfx: _DummyLedFx,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        session = _FakeSession(_FakeProps("Song", "Artist"))
        listen = MagicMock(return_value=_FakeToken())
        monkeypatch.setattr(session, "add_media_properties_changed", listen)
        await _started(provider, monkeypatch, session)
        broken = MagicMock(side_effect=RuntimeError("no such light"))
        monkeypatch.setattr(ledfx.now_playing, "set_metadata", broken)
        track_changed = listen.call_args.args[0]

        with caplog.at_level(logging.ERROR):
            await asyncio.to_thread(track_changed, session, None)
            await _let_tasks_run()

        assert "no such light" in caplog.text

    async def test_a_session_change_queued_before_stop_attaches_nothing(
        self,
        provider: SMTCNowPlayingProvider,
        monkeypatch: pytest.MonkeyPatch,
        ledfx: _DummyLedFx,
    ) -> None:
        manager = await _started(provider, monkeypatch)
        session = _FakeSession(_FakeProps("Song", "Artist"))
        subscribe = MagicMock(return_value=_FakeToken())
        monkeypatch.setattr(session, "add_media_properties_changed", subscribe)

        def change_then_stop() -> None:
            assert manager.session_changed is not None
            manager._session = session
            manager.session_changed(manager, None)
            provider.stop()

        change_then_stop()
        await _let_tasks_run()

        subscribe.assert_not_called()
        assert ledfx.now_playing.get_current().metadata is None

    async def test_properties_that_arrive_after_stop_are_dropped(
        self,
        provider: SMTCNowPlayingProvider,
        monkeypatch: pytest.MonkeyPatch,
        ledfx: _DummyLedFx,
    ) -> None:
        manager = await _started(provider, monkeypatch)
        session = _WaitingSession(_FakeProps("Song", "Artist"))
        await manager.change_session(session)
        await asyncio.wait_for(session.asked.wait(), 5)

        provider.stop()
        session.may_answer.set()
        await _let_tasks_run()

        assert ledfx.now_playing.get_current().metadata is None

    async def test_properties_of_an_earlier_session_are_dropped(
        self,
        provider: SMTCNowPlayingProvider,
        monkeypatch: pytest.MonkeyPatch,
        ledfx: _DummyLedFx,
    ) -> None:
        manager = await _started(provider, monkeypatch)
        slow = _WaitingSession(_FakeProps("Old", "Artist"))
        await manager.change_session(slow)
        await asyncio.wait_for(slow.asked.wait(), 5)
        await manager.change_session(_FakeSession(_FakeProps("New", "Artist")))
        await _let_tasks_run()

        slow.may_answer.set()
        await _let_tasks_run()

        metadata = ledfx.now_playing.get_current().metadata
        assert metadata is not None and metadata.title == "New"

    async def test_an_event_after_the_loop_closed_does_not_raise(
        self,
        provider: SMTCNowPlayingProvider,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """WinRT's thread must not get LedFx's shutdown as an error."""
        manager = await _started(provider, monkeypatch)
        closed = asyncio.new_event_loop()
        closed.close()
        provider._loop = closed

        await manager.change_session(_FakeSession(_FakeProps("Song", "Artist")))


# ------------------------------------------------------------------
# Background artwork and timing tasks
# ------------------------------------------------------------------


class TestBackgroundTasks:
    async def test_missing_embedded_art_falls_back_to_lookup(
        self,
        provider: SMTCNowPlayingProvider,
        ledfx: _DummyLedFx,
        monkeypatch: pytest.MonkeyPatch,
    ):
        """A player without a cover must not leave the track without one."""
        provider._session = _FakeSession(props=_FakeProps(title="T", artist="A"))
        monkeypatch.setattr(
            provider, "_read_thumbnail", AsyncMock(return_value=(None, None))
        )
        lookup = MagicMock()
        monkeypatch.setattr(ledfx.now_playing._art_resolver, "on_track_changed", lookup)

        await provider._fetch_and_push_metadata()
        lookup.assert_not_called()  # held back while the embedded read runs
        task = provider._artwork_task
        assert task is not None
        await task

        lookup.assert_called_once()
        assert lookup.call_args.args[0].title == "T"

    async def test_embedded_art_skips_lookup(
        self,
        provider: SMTCNowPlayingProvider,
        ledfx: _DummyLedFx,
        monkeypatch: pytest.MonkeyPatch,
    ):
        provider._session = _FakeSession(props=_FakeProps(title="T", artist="A"))
        cover = png_bytes(100, 90)
        monkeypatch.setattr(
            provider, "_read_thumbnail", AsyncMock(return_value=(cover, "image/png"))
        )
        lookup = MagicMock()
        monkeypatch.setattr(ledfx.now_playing._art_resolver, "on_track_changed", lookup)

        await provider._fetch_and_push_metadata()
        task = provider._artwork_task
        assert task is not None
        await task

        lookup.assert_not_called()
        artwork = ledfx.now_playing.get_current().artwork
        assert artwork is not None and (artwork.width, artwork.height) == (100, 90)

    async def test_a_track_that_shows_after_another_sources_brings_its_cover(
        self,
        provider: SMTCNowPlayingProvider,
        ledfx: _DummyLedFx,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(ledfx, "loop", asyncio.get_running_loop())
        cover = png_bytes(100, 90)
        read = AsyncMock(return_value=(cover, "image/png"))
        monkeypatch.setattr(provider, "_read_thumbnail", read)
        service = ledfx.now_playing
        song = TrackMetadata("spotify", title="Song", playing=True)
        service.set_metadata("spotify", song)

        await _started(provider, monkeypatch, _FakeSession(_FakeProps("T", "A")))
        assert provider._artwork_task is not None
        await provider._artwork_task
        assert service.get_current().artwork is None

        service.clear("spotify")
        await _let_tasks_run()
        artwork = service.get_current().artwork
        assert artwork is not None and artwork.source_id == SOURCE_ID
        assert read.await_count == 1

    async def test_its_cover_does_not_end_the_search_for_another_sources(
        self,
        provider: SMTCNowPlayingProvider,
        ledfx: _DummyLedFx,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Spotify's own app shows its song to Windows too."""
        monkeypatch.setattr(ledfx, "loop", asyncio.get_running_loop())
        read = AsyncMock(return_value=(png_bytes(100, 90), "image/png"))
        monkeypatch.setattr(provider, "_read_thumbnail", read)
        service = ledfx.now_playing
        cancel = MagicMock()
        service.set_metadata("spotify", TrackMetadata("spotify", title="T"))
        monkeypatch.setattr(service._art_resolver, "cancel_pending", cancel)

        await _started(provider, monkeypatch, _FakeSession(_FakeProps("T", "A")))
        assert provider._artwork_task is not None
        await provider._artwork_task
        assert service.state_of(SOURCE_ID).artwork is not None
        cancel.assert_not_called()

    async def test_the_thumbnail_of_a_video_is_no_cover(
        self,
        provider: SMTCNowPlayingProvider,
        ledfx: _DummyLedFx,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        provider._session = _FakeSession(props=_FakeProps(title="T", artist="A"))
        wide = png_bytes(160, 90)
        monkeypatch.setattr(
            provider, "_read_thumbnail", AsyncMock(return_value=(wide, "image/png"))
        )
        lookup = MagicMock()
        monkeypatch.setattr(ledfx.now_playing._art_resolver, "on_track_changed", lookup)

        await provider._fetch_and_push_metadata()
        assert provider._artwork_task is not None
        await provider._artwork_task

        lookup.assert_called_once()
        assert ledfx.now_playing.get_current().artwork is None
        assert [f for f in tmp_path.rglob("*") if f.is_file()] == []

    async def test_a_track_whose_timing_arrives_after_stop_is_dropped(
        self,
        provider: SMTCNowPlayingProvider,
        monkeypatch: pytest.MonkeyPatch,
        ledfx: _DummyLedFx,
    ) -> None:
        provider._session = _FakeSession(props=_FakeProps(title="T", artist="A"))
        asked, may_answer = asyncio.Event(), asyncio.Event()

        async def slow_timing(_session: object) -> tuple[None, None, None]:
            asked.set()
            await may_answer.wait()
            return None, None, None

        monkeypatch.setattr(provider, "_read_timing", slow_timing)
        reading = asyncio.create_task(provider._fetch_and_push_metadata())
        await asked.wait()

        provider.stop()
        may_answer.set()
        await reading

        assert ledfx.now_playing.get_current().metadata is None

    async def test_a_choice_that_ends_after_stop_attaches_nothing(
        self, provider: SMTCNowPlayingProvider, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        manager = await _started(provider, monkeypatch)
        session = _WaitingSession(_FakeProps("Song", "Artist"))
        subscribe = MagicMock(return_value=_FakeToken())
        monkeypatch.setattr(session, "add_media_properties_changed", subscribe)
        await manager.change_session(session)
        await asyncio.wait_for(session.asked.wait(), 5)

        provider.stop()
        session.may_answer.set()
        await _let_tasks_run()

        subscribe.assert_not_called()

    async def test_stop_cancels_artwork_task(
        self, provider: SMTCNowPlayingProvider, monkeypatch: pytest.MonkeyPatch
    ):
        provider._session = _FakeSession(props=_FakeProps(title="T"))
        monkeypatch.setattr(
            provider, "_read_thumbnail", AsyncMock(side_effect=asyncio.Event().wait)
        )

        await provider._fetch_and_push_metadata()
        task = provider._artwork_task
        assert task is not None and not task.done()

        provider.stop()
        await asyncio.sleep(0)
        assert task.cancelled()
        assert provider._artwork_task is None

    async def test_timing_pushes_coalesce(
        self, provider: SMTCNowPlayingProvider, monkeypatch: pytest.MonkeyPatch
    ):
        """A burst of timeline events runs one read plus one trailing read."""
        provider._loop = asyncio.get_running_loop()
        release = asyncio.Event()
        calls = 0

        async def push():
            nonlocal calls
            calls += 1
            await release.wait()

        monkeypatch.setattr(provider, "_push_timing", push)
        provider._schedule_timing_push()
        for _ in range(3):
            await asyncio.sleep(0)
        assert calls == 1  # first read in flight

        for _ in range(5):
            provider._schedule_timing_push()
        for _ in range(3):
            await asyncio.sleep(0)
        assert calls == 1  # the burst queued behind it, no new reads

        release.set()
        task = provider._timing_task
        assert task is not None
        await task
        assert calls == 2


class TestPositionNow:
    """The timeline position is as of LastUpdatedTime, not as of now."""

    def test_playing_position_advances_to_now(self):
        from datetime import UTC, datetime, timedelta

        from ledfx.nowplaying.providers.smtc import _position_now

        sampled_at = datetime.now(UTC) - timedelta(seconds=30)
        assert _position_now(10.0, sampled_at, 200.0) == pytest.approx(40.0, abs=1)

    def test_an_unset_or_future_time_keeps_the_position(self):
        from datetime import UTC, datetime, timedelta

        from ledfx.nowplaying.providers.smtc import _position_now

        now = datetime.now(UTC)
        assert _position_now(10.0, datetime(1601, 1, 1, tzinfo=UTC), None) == 10.0
        assert _position_now(10.0, now + timedelta(seconds=30), 200.0) == 10.0

    def test_it_goes_no_further_than_the_end(self):
        """A player can be a moment late with the next track."""
        from datetime import UTC, datetime, timedelta

        from ledfx.nowplaying.providers.smtc import _position_now

        sampled_at = datetime.now(UTC) - timedelta(seconds=195)
        assert _position_now(10.0, sampled_at, 200.0) == 200.0

    def test_read_timing_advances_only_while_playing(self, provider):
        from datetime import UTC, datetime, timedelta

        def session(status: str) -> MagicMock:
            fake = MagicMock()
            timeline = fake.get_timeline_properties.return_value
            timeline.position = timedelta(seconds=10)
            timeline.end_time = timedelta(seconds=200)
            timeline.last_updated_time = datetime.now(UTC) - timedelta(seconds=30)
            fake.get_playback_info.return_value.playback_status.name = status
            return fake

        position, duration, playing = provider._read_timing_blocking(session("PLAYING"))
        assert playing is True
        assert duration == 200.0
        assert position == pytest.approx(40.0, abs=1)

        position, _, playing = provider._read_timing_blocking(session("PAUSED"))
        assert playing is False
        assert position == 10.0


class TestChoiceOfSession:
    """Windows calls the app current that last touched the media controls."""

    async def test_a_launcher_is_no_player(
        self, provider: SMTCNowPlayingProvider, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        launcher = _FakeSession(_FakeProps("My Games"))
        await _started(provider, monkeypatch, launcher)
        assert provider._session is None
        assert provider._ledfx.now_playing.get_current().metadata is None
        provider.stop()

    async def test_a_launcher_does_not_replace_the_player(
        self, provider: SMTCNowPlayingProvider, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        player = _FakeSession(_FakeProps("Song", "Artist"))
        manager = await _started(provider, monkeypatch, player)

        await manager.change_session(_FakeSession(_FakeProps("My Games")))
        await _let_tasks_run()

        assert provider._session is player
        assert provider._ledfx.now_playing.get_current().metadata.title == "Song"
        provider.stop()

    async def test_a_player_that_registers_late_is_found(
        self, provider: SMTCNowPlayingProvider, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Windows tells nothing when it registers."""
        monkeypatch.setattr("ledfx.nowplaying.providers.smtc._RESELECT_DELAYS", (0, 0))
        manager = _EventManager(None)
        choices = iter((None, None, _FakeSession(_FakeProps("Song", "Artist"))))
        monkeypatch.setattr(manager, "get_current_session", lambda: next(choices))
        timing = AsyncMock(return_value=(None, None, None))
        monkeypatch.setattr(provider, "_read_timing", timing)
        _inject_winrt_modules(monkeypatch, manager)

        await provider._initialize()
        assert provider._session is None
        await _let_tasks_run()

        assert provider._ledfx.now_playing.get_current().metadata.title == "Song"
        provider.stop()

    async def test_a_late_retry_leaves_the_player_that_came_meanwhile(
        self, provider: SMTCNowPlayingProvider, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("ledfx.nowplaying.providers.smtc._RESELECT_DELAYS", (0,))
        player = _FakeSession(_FakeProps("Song", "Artist"))
        other = _FakeSession(_FakeProps("Other", "Artist"))
        monkeypatch.setattr(
            provider, "_select_best_session", AsyncMock(return_value=other)
        )
        provider._session = player

        await provider._reselect_loop()

        assert provider._session is player

    async def test_stop_removes_what_it_listens_to(
        self, provider: SMTCNowPlayingProvider, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        session = _FakeSession(_FakeProps("Song", "Artist"))
        manager = await _started(provider, monkeypatch, session)
        from_session, from_manager = MagicMock(), MagicMock()
        provider._session_tokens = [(from_session, "track")]
        monkeypatch.setattr(manager, "remove_current_session_changed", from_manager)

        provider.stop()

        from_session.assert_called_once_with("track")
        from_manager.assert_called_once()

    async def test_the_cover_of_the_last_track_is_not_waited_for(
        self, provider: SMTCNowPlayingProvider, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def never(props: object) -> tuple[None, None]:
            await asyncio.Event().wait()
            return None, None

        provider._session = _FakeSession(_FakeProps("A"))
        monkeypatch.setattr(provider, "_read_thumbnail", never)
        await provider._fetch_and_push_metadata()
        cover_of_a = provider._artwork_task
        assert cover_of_a is not None
        await _let_tasks_run()
        assert not cover_of_a.done()

        await provider._fetch_and_push_metadata()
        await _let_tasks_run()

        assert cover_of_a.cancelled()
        provider.stop()


class TestReadsThatHang:
    """A WinRT call may never return. LedFx's stop waits for the executor's
    threads, so the reads may not run there."""

    async def test_they_leave_one_daemon_thread_and_no_more(
        self, provider: SMTCNowPlayingProvider, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        hangs, returns = threading.Event(), threading.Event()
        threads: list[threading.Thread] = []

        def hang() -> None:
            threads.append(threading.current_thread())
            hangs.set()
            returns.wait(30)

        session = MagicMock(source_app_user_model_id="player")
        session.get_timeline_properties.side_effect = hang
        try:
            with monkeypatch.context() as patched:  # not for the reads that end
                patched.setattr(
                    "ledfx.nowplaying.providers.smtc._TIMING_READ_TIMEOUT", 0.05
                )
                for _ in range(3):  # events keep coming
                    assert await provider._read_timing(session) == (None, None, None)
            assert await asyncio.to_thread(hangs.wait, 5)
            assert [thread.daemon for thread in threads] == [True]

            other = MagicMock(source_app_user_model_id="other player")
            other.get_timeline_properties.return_value.end_time.total_seconds = lambda: (
                9
            )
            assert (await provider._read_timing(other))[1] == 9
        finally:
            returns.set()
        threads[0].join(5)

        session.get_timeline_properties.side_effect = None
        await provider._read_timing(session)
        assert session.get_timeline_properties.call_count == 2

    async def test_a_cover_that_hangs_is_looked_up(
        self, provider: SMTCNowPlayingProvider, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "ledfx.nowplaying.providers.smtc._ARTWORK_READ_TIMEOUT", 0.05
        )
        hangs, returns = threading.Event(), threading.Event()
        threads: list[threading.Thread] = []

        def hang(props: object) -> None:
            threads.append(threading.current_thread())
            hangs.set()
            returns.wait(30)

        monkeypatch.setattr(provider, "_read_thumbnail_blocking", hang)
        provider._session = MagicMock(source_app_user_model_id="player")
        try:
            assert await provider._read_thumbnail(MagicMock()) == (None, None)
            assert await asyncio.to_thread(hangs.wait, 5)
            assert [thread.daemon for thread in threads] == [True]
        finally:
            returns.set()
