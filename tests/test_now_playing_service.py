"""Unit tests for the Now Playing Service (Phase 1 + Phase 3 events + Phase 5 artwork + Phase 6 gradient application + Phase 7 configuration)."""

import asyncio
import errno
import io
import ipaddress
import logging
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import cast
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from PIL import Image
from pydantic import ValidationError

from ledfx.api.v2.resource_notices import notices_of
from ledfx.assets import Assets
from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import GlobalEffectUpdate, Preset
from ledfx.configuration.plugin import PluginConfig
from ledfx.core import LedFxCore
from ledfx.effects import DummyEffect, Effect
from ledfx.effects.audio import AudioInputSource
from ledfx.effects.gradient import GradientEffect
from ledfx.errors import Invalid, LedFxError
from ledfx.events import (
    EffectSetEvent,
    EffectUpdatedEvent,
    Event,
    Events,
    Resource,
    ResourceChangedEvent,
)
from ledfx.nowplaying.models import (
    ArtworkReference,
    NowPlayingState,
    TrackMetadata,
)
from ledfx.nowplaying.models import monotonic as running_clock
from ledfx.nowplaying.service import NowPlayingService
from ledfx.utilities import security_utils
from tests.test_utilities.covers import show_cover
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_web import png_bytes
from tests.test_utilities.logged import logged
from tests.test_utilities.slow_server import HEADERS, slow_server
from tests.test_utilities.virtuals_core import enter_safe_mode, running_core


class _DummyEvents:
    """Minimal events system stub that records fired events."""

    def __init__(self):
        self.fired = []

    def fire_event(self, event):
        self.fired.append(event)


class _DummyLedFx:
    """Minimal LedFx core stub for testing."""

    def __init__(self, config_dir=None):
        fake = fake_ledfx()
        self.loop = fake.loop
        self.config = fake.config
        self.config_store = fake.config_store
        self.audio_service = fake.audio_service
        self.asset_work = fake.asset_work
        self.events = _DummyEvents()
        self.config_dir = config_dir
        self.assets = Assets(cast(LedFxCore, self))


def _make_test_png(width=4, height=4):
    """Create minimal valid PNG bytes for testing."""
    img = Image.new("RGB", (width, height), color=(255, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_test_jpeg(width=4, height=4):
    """Create minimal valid JPEG bytes for testing."""
    img = Image.new("RGB", (width, height), color=(0, 255, 0))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    return buf.getvalue()


@pytest.fixture
def ledfx(tmp_path):
    return _DummyLedFx(config_dir=str(tmp_path))


@pytest.fixture
def service(ledfx):
    return NowPlayingService(ledfx)


# ------------------------------------------------------------------
# TrackMetadata model tests
# ------------------------------------------------------------------


class TestTrackMetadata:
    def test_track_identity_tuple(self):
        meta = TrackMetadata(
            source_id="test",
            title="Song",
            artist="Artist",
            album="Album",
            track_id="id-1",
        )
        assert meta.track_identity() == ("Song", "Artist", "Album", "id-1")

    def test_track_identity_with_none_fields(self):
        meta = TrackMetadata(source_id="test", title="Song")
        assert meta.track_identity() == ("Song", None, None, None)

    def test_to_dict_roundtrip(self):
        meta = TrackMetadata(
            source_id="sendspin",
            title="Track",
            artist="Artist",
            album="Album",
            track_id="t1",
            artwork_url="https://example.com/art.jpg",
            artwork_hash="abc123",
            updated_at=1000.0,
        )
        d = meta.to_dict()
        assert d["source_id"] == "sendspin"
        assert d["title"] == "Track"
        assert d["artist"] == "Artist"
        assert d["artwork_hash"] == "abc123"


# ------------------------------------------------------------------
# ArtworkReference model tests
# ------------------------------------------------------------------


class TestArtworkReference:
    def test_to_dict(self):
        art = ArtworkReference(
            source_id="sendspin",
            url="https://example.com/art.jpg",
            cache_key="key123",
            content_type="image/jpeg",
            hash="abc",
            width=500,
            height=500,
            gradients={"led_punchy": {"gradient": "linear-gradient(...)"}},
        )
        d = art.to_dict()
        assert d["url"] == "https://example.com/art.jpg"
        assert d["width"] == 500
        assert d["gradients"]["led_punchy"]["gradient"] == "linear-gradient(...)"


# ------------------------------------------------------------------
# NowPlayingState model tests
# ------------------------------------------------------------------


class TestNowPlayingState:
    def test_default_state(self):
        state = NowPlayingState()
        assert state.active_source_id is None
        assert state.metadata is None
        assert state.artwork is None
        assert state.selected_gradient_variant == "led_punchy"
        assert state.current_gradient is None

    def test_to_dict_empty(self):
        state = NowPlayingState()
        d = state.to_dict()
        assert d["active_source_id"] is None
        assert d["metadata"] is None
        assert d["artwork"] is None
        assert d["selected_gradient_variant"] == "led_punchy"

    def test_to_dict_with_data(self):
        state = NowPlayingState(
            active_source_id="sendspin",
            metadata=TrackMetadata(source_id="sendspin", title="Song"),
            selected_gradient_variant="led_max",
        )
        d = state.to_dict()
        assert d["active_source_id"] == "sendspin"
        assert d["metadata"]["title"] == "Song"
        assert d["selected_gradient_variant"] == "led_max"


# ------------------------------------------------------------------
# NowPlayingService tests
# ------------------------------------------------------------------


class TestNowPlayingServiceSetMetadata:
    def test_first_metadata_sets_active_source(self, service):
        meta = TrackMetadata(source_id="sendspin", title="Song 1")
        service.set_metadata("sendspin", meta)

        state = service.get_current()
        assert state.active_source_id == "sendspin"
        assert state.metadata.title == "Song 1"

    def test_first_metadata_returns_track_changed(self, service):
        meta = TrackMetadata(source_id="sendspin", title="Song 1")
        result = service.set_metadata("sendspin", meta)
        assert result is True

    def test_same_metadata_returns_no_change(self, service):
        meta = TrackMetadata(
            source_id="sendspin",
            title="Song",
            artist="Artist",
            album="Album",
            track_id="t1",
        )
        service.set_metadata("sendspin", meta)

        # Same track identity — re-sending same metadata is not a track change
        meta2 = TrackMetadata(
            source_id="sendspin",
            title="Song",
            artist="Artist",
            album="Album",
            track_id="t1",
        )
        result = service.set_metadata("sendspin", meta2)
        assert result is False

    def test_different_track_returns_change(self, service):
        meta1 = TrackMetadata(source_id="sendspin", title="Song 1", artist="A")
        service.set_metadata("sendspin", meta1)

        meta2 = TrackMetadata(source_id="sendspin", title="Song 2", artist="A")
        result = service.set_metadata("sendspin", meta2)
        assert result is True

    def test_inactive_source_ignored(self, service):
        # Set active source to sendspin
        meta1 = TrackMetadata(source_id="sendspin", title="Song 1")
        service.set_metadata("sendspin", meta1)

        # Try to update from a different source
        meta2 = TrackMetadata(source_id="spotify", title="Other Song")
        result = service.set_metadata("spotify", meta2)

        assert result is False
        assert service.get_current().metadata.title == "Song 1"

    def test_metadata_updated_at_is_set(self, service):
        before = time.time()
        meta = TrackMetadata(source_id="sendspin", title="Song")
        service.set_metadata("sendspin", meta)
        after = time.time()

        assert meta.updated_at >= before
        assert meta.updated_at <= after


class _Clock:
    """The clock that positions count on, moved by hand."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    clock = _Clock()
    monkeypatch.setattr("ledfx.nowplaying.models.monotonic", clock)
    return clock


def _song(
    position: float | None = None,
    *,
    title: str | None = "Song",
    duration: float | None = 210.0,
    playing: bool | None = True,
) -> TrackMetadata:
    return TrackMetadata(
        source_id="mpris",
        title=title,
        position=position,
        duration=duration,
        playing=playing,
    )


class TestPositionNow:
    def test_it_goes_on_while_the_track_plays(self, clock: _Clock) -> None:
        song = _song(10.0)
        clock.now += 2
        assert song.position_now() == 12.0

    @pytest.mark.parametrize("playing", [False, None])
    def test_it_stays_while_nobody_says_that_it_plays(
        self, clock: _Clock, playing: bool | None
    ) -> None:
        song = _song(10.0, playing=playing)
        clock.now += 2
        assert song.position_now() == 10.0

    def test_it_ends_with_the_track(self, clock: _Clock) -> None:
        song = _song(209.0)
        clock.now += 5
        assert song.position_now() == 210.0

    def test_a_track_of_unknown_length_goes_on(self, clock: _Clock) -> None:
        song = _song(209.0, duration=None)
        clock.now += 5
        assert song.position_now() == 214.0

    def test_none_stays_none(self, clock: _Clock) -> None:
        song = _song(None)
        clock.now += 2
        assert song.position_now() is None


class TestNoticesOfThePosition:
    """Who shows the position counts on from the last answer. A notice comes when
    that goes wrong, and not before."""

    @pytest.fixture
    def told(
        self, service: NowPlayingService, ledfx: _DummyLedFx
    ) -> Callable[..., int]:
        """Reports a track, and says how many notices that sent."""

        def report(song: TrackMetadata) -> int:
            before = len(ledfx.events.fired)
            service.set_metadata("mpris", song)
            notices = [
                notice
                for event in ledfx.events.fired[before:]
                for notice in notices_of(event)
            ]
            assert all(notice.resource == Resource.NOW_PLAYING for notice in notices)
            return len(notices)

        return report

    # Some players tell no title, as for a stream.
    @pytest.mark.parametrize("title", ["Song", None])
    def test_plain_progress_sends_none(
        self, told: Callable[..., int], clock: _Clock, title: str | None
    ) -> None:
        assert told(_song(10.0, title=title)) > 0
        for second in range(1, 11):
            clock.now += 1
            late = 0.4 * (second % 2)  # players round, and are late at times
            assert told(_song(10.0 + second - late, title=title)) == 0

    def test_each_pause_resume_and_seek_sends_one(
        self, told: Callable[..., int], clock: _Clock
    ) -> None:
        told(_song(10.0))
        clock.now += 1
        assert told(_song(11.0, playing=False)) == 1
        clock.now += 60
        assert told(_song(11.0, playing=False)) == 0
        assert told(_song(11.0)) == 1
        clock.now += 1
        assert told(_song(17.0)) == 1  # five seconds on
        assert told(_song(17.0, playing=False)) == 1
        assert told(_song(12.0, playing=False)) == 1  # back, while it is paused
        assert told(_song(12.0, playing=False)) == 0

    @pytest.mark.parametrize(
        ("playing", "off_by", "notices"),
        [(True, 1.5, 0), (True, 2.5, 1), (False, 0.8, 0), (False, 1.5, 1)],
    )
    def test_a_paused_song_may_be_off_by_less(
        self, told: Callable[..., int], playing: bool, off_by: float, notices: int
    ) -> None:
        told(_song(10.0, playing=playing))
        assert told(_song(10.0 + off_by, playing=playing)) == notices

    def test_a_player_that_is_off_a_little_more_each_time_sends_one(
        self, told: Callable[..., int], clock: _Clock
    ) -> None:
        told(_song(0.0))
        notices = []
        for second in range(1, 7):
            clock.now += 1
            notices.append(told(_song(second * 1.4)))
        assert notices == [0, 0, 0, 0, 0, 1]  # 2.4 seconds off

    def test_the_next_song_counts_from_its_own_start(
        self, told: Callable[..., int], clock: _Clock
    ) -> None:
        told(_song(100.0))
        clock.now += 1
        assert told(_song(0.0, title="Next")) > 0
        clock.now += 1
        assert told(_song(1.0, title="Next")) == 0

    def test_a_length_that_wanders_sends_none(self, told: Callable[..., int]) -> None:
        told(_song(10.0, duration=210.0))
        assert told(_song(10.0, duration=210.4)) == 0
        assert told(_song(10.0, duration=209.6)) == 0
        assert told(_song(10.0, duration=230.0)) == 1

    def test_the_same_song_again_sends_one(
        self, told: Callable[..., int], clock: _Clock
    ) -> None:
        told(_song(209.0))
        clock.now += 1
        assert told(_song(0.0)) == 1

    def test_what_a_source_tells_later_sends_one(
        self, told: Callable[..., int], clock: _Clock
    ) -> None:
        told(_song(duration=None, playing=None))
        assert told(_song(duration=None, playing=False)) == 1
        assert told(_song(duration=210.0, playing=False)) == 1
        assert told(_song(0.0, playing=False)) == 1
        assert told(_song(None, playing=False)) == 1

    def test_the_computers_clock_may_be_set(
        self,
        told: Callable[..., int],
        clock: _Clock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The position is as of each answer, so nobody has to read it again."""
        assert running_clock is time.monotonic
        told(_song(10.0))
        clock.now += 1
        monkeypatch.setattr("ledfx.nowplaying.service.time.time", lambda: 5.0)
        assert told(_song(11.0)) == 0


class TestCoverWithAUrl:
    def test_artwork_url_stored(self, service):
        meta = TrackMetadata(source_id="sendspin", title="Song")
        service.set_metadata("sendspin", meta)

        png_data = _make_test_png()
        result = show_cover(
            service,
            "sendspin",
            png_data,
            "image/png",
            "https://example.com/art.png",
            artwork_hash="hash1",
        )
        assert result is True

        state = service.get_current()
        assert state.artwork.url == "https://example.com/art.png"
        assert state.artwork.hash == "hash1"
        assert state.artwork.content_type == "image/png"
        assert state.artwork.width == 4
        assert state.artwork.height == 4

    def test_same_artwork_url_no_change(self, service):
        meta = TrackMetadata(source_id="sendspin", title="Song")
        service.set_metadata("sendspin", meta)

        png_data = _make_test_png()
        show_cover(
            service,
            "sendspin",
            png_data,
            "image/png",
            "https://example.com/art.png",
            "h1",
        )
        result = show_cover(
            service,
            "sendspin",
            png_data,
            "image/png",
            "https://example.com/art.png",
            "h1",
        )
        assert result is False

    def test_different_artwork_url_is_change(self, service):
        meta = TrackMetadata(source_id="sendspin", title="Song")
        service.set_metadata("sendspin", meta)

        png_data = _make_test_png()
        show_cover(
            service,
            "sendspin",
            png_data,
            "image/png",
            "https://example.com/art1.png",
            "h1",
        )
        result = show_cover(
            service,
            "sendspin",
            png_data,
            "image/png",
            "https://example.com/art2.png",
            "h2",
        )
        assert result is True

    def test_inactive_source_rejected(self, service):
        meta = TrackMetadata(source_id="sendspin", title="Song")
        service.set_metadata("sendspin", meta)

        result = show_cover(service, "spotify", _make_test_png(), "image/png")
        assert result is False
        assert service.get_current().artwork is None


class TestCoverWithoutAUrl:
    @pytest.mark.parametrize("deleted", [True, False])
    @pytest.mark.parametrize("url", ["a", "b"])
    def test_same_bytes_restore_edited_asset(
        self, service, ledfx, deleted: bool, url: str
    ) -> None:
        service.set_metadata("sendspin", TrackMetadata(source_id="sendspin"))
        data = _make_test_png()
        assert show_cover(service, "sendspin", data, "image/png", url="a")
        path = Path(service.get_current().artwork.cache_key)
        if deleted:
            path.unlink()
        else:
            path.write_bytes(b"x" * len(data))
        ledfx.events.fired.clear()
        assert show_cover(service, "sendspin", data, "image/png", url=url) == (
            url != "a"
        )
        assert path.read_bytes() == data
        assert service.get_current().artwork.url == url
        if url == "a":  # the same cover: only its image file changed
            [event] = ledfx.events.fired
            assert (event.resource, event.id) == (
                Resource.ASSET,
                "now_playing/now_playing.png",
            )

    def test_a_cover_server_that_drips_does_not_hold_the_next_cover(
        self,
        service: NowPlayingService,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # 127.0.0.1 stands in for a server on the network.
        blocked = [ipaddress.ip_network("192.0.2.0/24")]
        monkeypatch.setattr(security_utils, "ALWAYS_BLOCKED_IP_NETWORKS", blocked)
        monkeypatch.setattr("ledfx.nowplaying.service.ARTWORK_DOWNLOAD_SECONDS", 0.3)
        started = time.monotonic()

        with (
            slow_server(HEADERS + b"x", drip=b"x") as port,
            pytest.raises(LedFxError),
        ):
            service._download_image(f"http://127.0.0.1:{port}/a.png")

        # Not before its time was up, nor long after.
        assert 0.25 < time.monotonic() - started < 3

    @pytest.mark.parametrize("states_its_length", [True, False])
    def test_a_cover_that_is_cut_short_is_not_taken(
        self,
        service: NowPlayingService,
        monkeypatch: pytest.MonkeyPatch,
        states_its_length: bool,
    ) -> None:
        """Its first half opens as a picture, and would be stored."""
        blocked = [ipaddress.ip_network("192.0.2.0/24")]
        monkeypatch.setattr(security_utils, "ALWAYS_BLOCKED_IP_NETWORKS", blocked)
        cover = png_bytes(200, 200)
        length = f"Content-Length: {len(cover)}\r\n" if states_its_length else ""
        headers = (
            f"HTTP/1.1 200 OK\r\nContent-Type: image/png\r\n{length}\r\n"
        ).encode()
        half = headers + cover[: len(cover) // 2]

        with slow_server(headers + cover, hangs_up=True) as port:
            whole = service._download_image(f"http://127.0.0.1:{port}/a.png")
        assert whole == (cover, "image/png")

        with (
            slow_server(half, hangs_up=True) as port,
            pytest.raises(LedFxError),
        ):
            service._download_image(f"http://127.0.0.1:{port}/a.png")

    @pytest.mark.parametrize(
        ("active", "early", "published"),
        [
            ("sendspin", "mpris", False),
            ("mpris", "smtc", False),
            ("mpris", "sendspin", True),
        ],
    )
    def test_an_early_cover_takes_over_only_from_a_lesser_source(
        self, service: NowPlayingService, active: str, early: str, published: bool
    ) -> None:
        service.set_metadata(active, TrackMetadata(source_id=active, title="A"))
        prepared = service.prepare_artwork(early, _make_test_png(), "image/png")
        assert prepared is not None

        assert service.publish_artwork(prepared, activate=True) is published

        state = service.get_current()
        assert state.active_source_id == (early if published else active)
        assert (state.artwork is not None) == published

    def test_a_start_removes_what_a_killed_ledfx_left(
        self, service: NowPlayingService, ledfx: _DummyLedFx
    ) -> None:
        service.set_metadata("sendspin", TrackMetadata(source_id="sendspin"))
        assert show_cover(service, "sendspin", _make_test_png(), "image/png")
        artwork = service.get_current().artwork
        assert artwork is not None and artwork.cache_key
        cover = Path(artwork.cache_key)
        prepared = service.prepare_artwork("sendspin", _make_test_jpeg(), "image/jpeg")
        assert prepared is not None and prepared.staged  # nothing discards it
        assert Path(prepared.staged.private_path) in cover.parent.iterdir()

        NowPlayingService(ledfx)

        assert list(cover.parent.iterdir()) == [cover]

    @pytest.mark.parametrize("fail_rename", [False, True])
    def test_assets_on_separate_mount(
        self, service: NowPlayingService, fail_rename: bool
    ) -> None:
        """Publishing is a rename within the assets, wherever they are mounted."""
        service.set_metadata("sendspin", TrackMetadata(source_id="sendspin"))
        data = _make_test_png()
        prepared = service.prepare_artwork("sendspin", data, "image/png")
        assert prepared is not None and prepared.reference.cache_key
        destination = Path(prepared.reference.cache_key)
        destination.write_bytes(b"old")
        replace = os.replace

        def cross_mount(source: str, target: str) -> None:
            if Path(source).parent != destination.parent:
                raise OSError(errno.EXDEV, "cross-device link")
            assert destination.read_bytes() == b"old"
            if fail_rename:
                raise OSError(errno.ENOSPC, "disk full")
            replace(source, target)

        with patch("os.replace", cross_mount):
            assert service.publish_artwork(prepared) is not fail_rename
        assert destination.read_bytes() == (b"old" if fail_rename else data)
        assert list(destination.parent.iterdir()) == [destination]
        assert (service.get_current().artwork is None) == fail_rename

    def test_only_published_art_is_visible_and_invalidates_thumbnails(
        self, service, ledfx
    ):
        from ledfx.assets import list_assets

        service.set_metadata("sendspin", TrackMetadata(source_id="sendspin", title="A"))
        data = _make_test_png()
        with patch("ledfx.assets.get_image_cache") as cache:
            prepared = service.prepare_artwork("sendspin", data, "image/png")
            assert list_assets(ledfx.config_dir) == []
            cache.return_value.delete_all_for_url.assert_not_called()
            assert service.publish_artwork(prepared)
            assert Path(prepared.reference.cache_key).read_bytes() == data
            cache.return_value.delete_all_for_url.assert_called_once_with(
                "asset://now_playing/now_playing.png"
            )

    @pytest.mark.parametrize(
        "refusal",
        [Invalid("Not a valid image file"), OSError(errno.ENOSPC, "disk full")],
    )
    def test_a_cover_that_cannot_be_stored_is_no_cover(
        self, service: NowPlayingService, refusal: Exception
    ) -> None:
        service.set_metadata("sendspin", TrackMetadata(source_id="sendspin", title="A"))
        with patch("ledfx.nowplaying.service.stage_asset", side_effect=refusal):
            assert (
                service.prepare_artwork("sendspin", _make_test_png(), "image/png")
                is None
            )

    def test_a_cover_is_a_changed_image_once_it_is_published(
        self, service: NowPlayingService, ledfx: _DummyLedFx
    ) -> None:
        def images_told() -> list[str | None]:
            return [
                event.id
                for event in ledfx.events.fired
                if isinstance(event, ResourceChangedEvent)
                and event.resource is Resource.ASSET
            ]

        service.set_metadata("sendspin", TrackMetadata(source_id="sendspin", title="A"))
        prepared = service.prepare_artwork("sendspin", _make_test_png(), "image/png")
        assert prepared is not None
        assert images_told() == []
        assert service.publish_artwork(prepared)
        assert images_told() == ["now_playing/now_playing.png"]

    def test_same_bytes_changed_url(self, service, ledfx):
        service.set_metadata("sendspin", TrackMetadata(source_id="sendspin", title="A"))
        data = _make_test_png()
        show_cover(
            service, "sendspin", data, "image/png", url="https://example.com/a.png"
        )
        ledfx.events.fired.clear()
        with patch("ledfx.nowplaying.service.stage_asset") as store:
            assert show_cover(
                service, "sendspin", data, "image/png", url="https://example.com/b.png"
            )
            store.assert_not_called()
        assert service.get_current().artwork.url == "https://example.com/b.png"
        assert any(
            e.event_type == Event.NOW_PLAYING_ARTWORK_CHANGED
            for e in ledfx.events.fired
        )

    def test_artwork_bytes_stored(self, service):
        meta = TrackMetadata(source_id="sendspin", title="Song")
        service.set_metadata("sendspin", meta)

        data = _make_test_png()
        result = show_cover(service, "sendspin", data, "image/png")
        assert result is True

        state = service.get_current()
        assert state.artwork.cache_key is not None
        assert "now_playing" in state.artwork.cache_key
        assert state.artwork.content_type == "image/png"
        assert state.artwork.hash is not None
        assert state.artwork.width == 4
        assert state.artwork.height == 4

    def test_same_bytes_no_change(self, service):
        meta = TrackMetadata(source_id="sendspin", title="Song")
        service.set_metadata("sendspin", meta)

        data = _make_test_png()
        show_cover(service, "sendspin", data, "image/png")
        result = show_cover(service, "sendspin", data, "image/png")
        assert result is False

    def test_explicit_hash_used(self, service):
        meta = TrackMetadata(source_id="sendspin", title="Song")
        service.set_metadata("sendspin", meta)

        data = _make_test_png()
        show_cover(service, "sendspin", data, "image/png", artwork_hash="custom_hash")

        state = service.get_current()
        assert state.artwork.hash == "custom_hash"

    def test_artwork_file_written_to_disk(self, service, ledfx):
        meta = TrackMetadata(source_id="sendspin", title="Song")
        service.set_metadata("sendspin", meta)

        data = _make_test_png()
        show_cover(service, "sendspin", data, "image/png")

        artwork_path = os.path.join(
            ledfx.config_dir, "assets", "now_playing", "now_playing.png"
        )
        assert os.path.exists(artwork_path)
        with open(artwork_path, "rb") as f:
            assert f.read() == data

    def test_artwork_file_overwritten_on_change(self, service, ledfx):
        meta = TrackMetadata(source_id="sendspin", title="Song")
        service.set_metadata("sendspin", meta)

        # First: PNG
        png_data = _make_test_png()
        show_cover(service, "sendspin", png_data, "image/png")
        png_path = os.path.join(
            ledfx.config_dir, "assets", "now_playing", "now_playing.png"
        )
        assert os.path.exists(png_path)

        # Second: JPEG (different extension) — service tracks new path
        jpeg_data = _make_test_jpeg()
        show_cover(service, "sendspin", jpeg_data, "image/jpeg")
        jpg_path = os.path.join(
            ledfx.config_dir, "assets", "now_playing", "now_playing.jpg"
        )
        assert os.path.exists(jpg_path)
        # Service state points to the new JPEG
        state = service.get_current()
        assert state.artwork.cache_key == jpg_path


class TestNowPlayingServiceClear:
    def test_clear_active_source_resets_state(self, service):
        meta = TrackMetadata(source_id="sendspin", title="Song")
        service.set_metadata("sendspin", meta)

        service.clear("sendspin")

        state = service.get_current()
        assert state.active_source_id is None
        assert state.metadata is None
        assert state.artwork is None

    def test_clear_inactive_source_no_effect(self, service):
        meta = TrackMetadata(source_id="sendspin", title="Song")
        service.set_metadata("sendspin", meta)

        service.clear("spotify")

        state = service.get_current()
        assert state.metadata.title == "Song"


class TestNowPlayingServiceGetCurrent:
    def test_initial_state_is_empty(self, service):
        state = service.get_current()
        assert state.active_source_id is None
        assert state.metadata is None
        assert state.artwork is None
        assert state.selected_gradient_variant == "led_punchy"

    def test_get_current_returns_live_state(self, service):
        meta = TrackMetadata(source_id="sendspin", title="Live Song")
        service.set_metadata("sendspin", meta)

        state = service.get_current()
        assert state.metadata.title == "Live Song"


# ------------------------------------------------------------------
# Event emission tests (Phase 3)
# ------------------------------------------------------------------


class TestNowPlayingServiceEvents:
    """Verify correct events are fired by the service."""

    def test_metadata_changed_event_fired(self, service, ledfx):
        meta = TrackMetadata(source_id="sendspin", title="Song", artist="Artist")
        service.set_metadata("sendspin", meta)

        events = ledfx.events.fired
        metadata_events = [
            e for e in events if e.event_type == Event.NOW_PLAYING_METADATA_CHANGED
        ]
        assert len(metadata_events) == 1
        assert metadata_events[0].source_id == "sendspin"
        assert metadata_events[0].metadata["title"] == "Song"

    def test_track_changed_event_on_new_track(self, service, ledfx):
        meta = TrackMetadata(source_id="sendspin", title="Song 1", artist="A")
        service.set_metadata("sendspin", meta)

        events = ledfx.events.fired
        track_events = [
            e for e in events if e.event_type == Event.NOW_PLAYING_TRACK_CHANGED
        ]
        assert len(track_events) == 1
        assert track_events[0].title == "Song 1"
        assert track_events[0].artist == "A"

    def test_no_track_changed_event_on_same_track(self, service, ledfx):
        meta = TrackMetadata(
            source_id="sendspin", title="Song", artist="A", track_id="t1"
        )
        service.set_metadata("sendspin", meta)
        ledfx.events.fired.clear()

        # Re-send the same metadata — no track change expected
        service.set_metadata("sendspin", meta)

        track_events = [
            e
            for e in ledfx.events.fired
            if e.event_type == Event.NOW_PLAYING_TRACK_CHANGED
        ]
        assert len(track_events) == 0

    def test_track_changed_event_on_different_track(self, service, ledfx):
        meta1 = TrackMetadata(source_id="sendspin", title="Song 1", artist="A")
        service.set_metadata("sendspin", meta1)
        ledfx.events.fired.clear()

        meta2 = TrackMetadata(source_id="sendspin", title="Song 2", artist="B")
        service.set_metadata("sendspin", meta2)

        track_events = [
            e
            for e in ledfx.events.fired
            if e.event_type == Event.NOW_PLAYING_TRACK_CHANGED
        ]
        assert len(track_events) == 1
        assert track_events[0].title == "Song 2"
        assert track_events[0].artist == "B"

    def test_artwork_changed_event_on_url(self, service, ledfx):
        meta = TrackMetadata(source_id="sendspin", title="Song")
        service.set_metadata("sendspin", meta)
        ledfx.events.fired.clear()

        png_data = _make_test_png()
        show_cover(
            service,
            "sendspin",
            png_data,
            "image/png",
            "https://example.com/art.png",
            "h1",
        )

        artwork_events = [
            e
            for e in ledfx.events.fired
            if e.event_type == Event.NOW_PLAYING_ARTWORK_CHANGED
        ]
        assert len(artwork_events) == 1
        assert artwork_events[0].source_id == "sendspin"
        assert artwork_events[0].artwork["url"] == "https://example.com/art.png"

    def test_artwork_changed_event_on_bytes(self, service, ledfx):
        meta = TrackMetadata(source_id="sendspin", title="Song")
        service.set_metadata("sendspin", meta)
        ledfx.events.fired.clear()

        data = _make_test_png()
        show_cover(service, "sendspin", data, "image/png")

        artwork_events = [
            e
            for e in ledfx.events.fired
            if e.event_type == Event.NOW_PLAYING_ARTWORK_CHANGED
        ]
        assert len(artwork_events) == 1
        assert artwork_events[0].artwork["content_type"] == "image/png"

    def test_no_artwork_event_when_unchanged(self, service, ledfx):
        meta = TrackMetadata(source_id="sendspin", title="Song")
        service.set_metadata("sendspin", meta)

        png_data = _make_test_png()
        show_cover(
            service,
            "sendspin",
            png_data,
            "image/png",
            "https://example.com/art.png",
            "h1",
        )
        ledfx.events.fired.clear()

        # Same artwork again
        show_cover(
            service,
            "sendspin",
            png_data,
            "image/png",
            "https://example.com/art.png",
            "h1",
        )

        artwork_events = [
            e
            for e in ledfx.events.fired
            if e.event_type == Event.NOW_PLAYING_ARTWORK_CHANGED
        ]
        assert len(artwork_events) == 0

    def test_cleared_event_on_active_source(self, service, ledfx):
        meta = TrackMetadata(source_id="sendspin", title="Song")
        service.set_metadata("sendspin", meta)
        ledfx.events.fired.clear()

        service.clear("sendspin")

        cleared_events = [
            e for e in ledfx.events.fired if e.event_type == Event.NOW_PLAYING_CLEARED
        ]
        assert len(cleared_events) == 1
        assert cleared_events[0].source_id == "sendspin"

    def test_no_cleared_event_on_inactive_source(self, service, ledfx):
        meta = TrackMetadata(source_id="sendspin", title="Song")
        service.set_metadata("sendspin", meta)
        ledfx.events.fired.clear()

        service.clear("spotify")

        cleared_events = [
            e for e in ledfx.events.fired if e.event_type == Event.NOW_PLAYING_CLEARED
        ]
        assert len(cleared_events) == 0

    def test_no_events_from_inactive_source(self, service, ledfx):
        meta = TrackMetadata(source_id="sendspin", title="Song")
        service.set_metadata("sendspin", meta)
        ledfx.events.fired.clear()

        # Try from inactive source
        meta2 = TrackMetadata(source_id="spotify", title="Other")
        service.set_metadata("spotify", meta2)

        assert len(ledfx.events.fired) == 0


# ------------------------------------------------------------------
# Gradient application tests (Phase 6)
# ------------------------------------------------------------------


GRADIENT = "linear-gradient(90deg, rgb(255, 0, 0) 0%, rgb(0, 0, 255) 100%)"
OTHER_GRADIENT = "linear-gradient(90deg, rgb(0, 255, 0) 0%, rgb(0, 0, 255) 100%)"
BIRD = VirtualId("dj bird")
MATRIX = VirtualId("matrix")
EMPTY = VirtualId("empty")  # no segments: refuses every effect


@pytest.fixture
def ledfx_with_virtuals(tmp_path, monkeypatch):
    """A core running the real VirtualManager and EffectRegistry."""
    for core in running_core(monkeypatch):
        core.events.fired = list[object]()
        core.events.fire_event.side_effect = core.events.fired.append
        core.config_dir = str(tmp_path)
        core.assets = Assets(core)
        monkeypatch.setattr(AudioInputSource, "_audio_stream_active", True)
        yield core


@pytest.fixture
def service_v(ledfx_with_virtuals):
    svc = NowPlayingService(ledfx_with_virtuals)
    svc.set_metadata("sendspin", TrackMetadata(source_id="sendspin", title="T"))
    return svc


def _start(core: MagicMock, virtual_id: str, type_id: str) -> Effect:
    core.virtuals.set_effect(virtual_id, type_id, PluginConfig.model_validate({}))
    return core.virtuals.get_or_raise(virtual_id).active_effect


def _running(core: MagicMock, virtual_id: str) -> str:
    effect = core.virtuals.get_or_raise(virtual_id).active_effect
    return "" if effect is None or isinstance(effect, DummyEffect) else effect.type


def _png_with_gradient(service: NowPlayingService, data: bytes | None = None) -> None:
    with patch(
        "ledfx.nowplaying.service.extract_gradient_metadata",
        return_value={"led_punchy": {"gradient": GRADIENT}},
    ):
        show_cover(service, "sendspin", data or _make_test_png(), "image/png")


class TestGradientApplicationConfig:
    """Tests for gradient config properties."""

    def test_default_gradient_enabled(self, service):
        assert service.gradient_enabled is False

    def test_set_gradient_enabled(self, service):
        service.gradient_enabled = False
        assert service.gradient_enabled is False

    def test_default_gradient_virtual_ids_empty(self, service):
        assert service.gradient_virtual_ids == []

    def test_set_gradient_virtual_ids(self, service):
        service.gradient_virtual_ids = ["v1", "v2"]
        assert service.gradient_virtual_ids == ["v1", "v2"]

    def test_gradient_virtual_ids_returns_copy(self, service):
        service.gradient_virtual_ids = ["v1"]
        ids = service.gradient_virtual_ids
        ids.append("v2")
        assert service.gradient_virtual_ids == ["v1"]


class TestApplyGradientToVirtuals:
    """Tests for apply_gradient_to_virtuals(), which goes through the manager."""

    def test_effect_updates_are_marked_automated(
        self, service_v, ledfx_with_virtuals, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _start(ledfx_with_virtuals, BIRD, "gradient")
        service_v._state.current_gradient = GRADIENT
        events = Events(ledfx_with_virtuals)
        fired: list[Event] = []
        fire_event = events.fire_event

        def record_event(event: Event) -> None:
            fire_event(event)
            fired.append(event)

        monkeypatch.setattr(events, "fire_event", record_event)
        ledfx_with_virtuals.events = events

        assert service_v.apply_gradient_to_virtuals() == 1

        effect_events = [
            event for event in fired if isinstance(event, EffectUpdatedEvent)
        ]
        assert len(effect_events) == 1
        assert effect_events[0]._automated is True

    def test_no_gradient_returns_zero(self, service_v):
        assert service_v.apply_gradient_to_virtuals() == 0

    def test_applies_gradient_to_single_effect(self, service_v, ledfx_with_virtuals):
        eff = _start(ledfx_with_virtuals, BIRD, "gradient")
        before = eff.config.as_dict()["gradient"]
        service_v._state.current_gradient = GRADIENT

        assert service_v.apply_gradient_to_virtuals() == 1
        assert eff.config.as_dict()["gradient"] != before

    def test_applies_to_multiple_virtuals(self, service_v, ledfx_with_virtuals):
        _start(ledfx_with_virtuals, BIRD, "gradient")
        _start(ledfx_with_virtuals, MATRIX, "gradient")
        service_v._state.current_gradient = GRADIENT

        assert service_v.apply_gradient_to_virtuals() == 2

    def test_skips_virtual_without_effect(self, service_v, ledfx_with_virtuals):
        service_v._state.current_gradient = GRADIENT
        assert service_v.apply_gradient_to_virtuals() == 0

    def test_filters_by_virtual_ids(self, service_v, ledfx_with_virtuals):
        bird = _start(ledfx_with_virtuals, BIRD, "gradient")
        matrix = _start(ledfx_with_virtuals, MATRIX, "gradient")
        before = matrix.config.as_dict()["gradient"]
        service_v.gradient_virtual_ids = [BIRD]
        service_v._state.current_gradient = GRADIENT

        assert service_v.apply_gradient_to_virtuals() == 1
        assert bird.config.as_dict()["gradient"] != before
        assert matrix.config.as_dict()["gradient"] == before

    def test_empty_virtual_ids_means_all(self, service_v, ledfx_with_virtuals):
        _start(ledfx_with_virtuals, BIRD, "gradient")
        _start(ledfx_with_virtuals, MATRIX, "gradient")
        service_v.gradient_virtual_ids = []
        service_v._state.current_gradient = GRADIENT

        assert service_v.apply_gradient_to_virtuals() == 2

    def test_unknown_configured_ids_are_dropped(self, service_v, ledfx_with_virtuals):
        matrix = _start(ledfx_with_virtuals, MATRIX, "gradient")
        before = matrix.config.as_dict()["gradient"]
        service_v.gradient_virtual_ids = ["ghost"]
        service_v._state.current_gradient = GRADIENT

        assert service_v.apply_gradient_to_virtuals() == 0
        assert matrix.config.as_dict()["gradient"] == before

    def test_unknown_ids_do_not_stop_the_known_ones(
        self, service_v, ledfx_with_virtuals
    ):
        _start(ledfx_with_virtuals, BIRD, "gradient")
        service_v.gradient_virtual_ids = ["ghost", BIRD]
        service_v._state.current_gradient = GRADIENT

        assert service_v.apply_gradient_to_virtuals() == 1

    def test_saves_config_after_updates(self, service_v, ledfx_with_virtuals):
        _start(ledfx_with_virtuals, BIRD, "gradient")
        ledfx_with_virtuals.config_store.request_save.reset_mock()
        service_v._state.current_gradient = GRADIENT

        service_v.apply_gradient_to_virtuals()
        ledfx_with_virtuals.config_store.request_save.assert_called()

    def test_no_config_save_when_nothing_updated(self, service_v, ledfx_with_virtuals):
        ledfx_with_virtuals.config_store.request_save.reset_mock()
        service_v._state.current_gradient = GRADIENT

        service_v.apply_gradient_to_virtuals()
        ledfx_with_virtuals.config_store.request_save.assert_not_called()

    @pytest.mark.parametrize("mode", ["auto", "album"])
    def test_safe_mode_changes_and_saves_nothing(
        self, service_v, ledfx_with_virtuals, mode
    ):
        eff = _start(ledfx_with_virtuals, BIRD, "gradient")
        assert isinstance(eff, GradientEffect)
        eff.update_config({"gradient_source": mode})
        ledfx_with_virtuals.now_playing = service_v
        service_v.gradient_enabled = True
        gradient = eff.get_gradient()
        assert gradient is not None
        pixels = gradient.copy()
        before = eff.config.as_dict()["gradient"]
        enter_safe_mode(ledfx_with_virtuals)
        ledfx_with_virtuals.config_store.request_save.reset_mock()
        service_v._state.current_gradient = GRADIENT

        assert service_v.apply_gradient_to_virtuals() == 0
        assert (pixels == eff.get_gradient()).all()
        assert eff.config.as_dict()["gradient"] == before
        ledfx_with_virtuals.config_store.request_save.assert_not_called()

    async def test_settings_are_written_on_the_loop_only(
        self, ledfx_with_virtuals: MagicMock
    ) -> None:
        core = ledfx_with_virtuals
        eff = _start(core, BIRD, "gradient")
        before = eff.config.as_dict()["gradient"]
        core.loop = asyncio.get_running_loop()
        update = GlobalEffectUpdate(gradient=GRADIENT)

        with pytest.raises(RuntimeError):
            await asyncio.to_thread(core.virtuals.apply_global_config, update)

        assert eff.config.as_dict()["gradient"] == before
        assert core.virtuals.apply_global_config(update).updated == 1

    def test_a_bad_gradient_is_logged_not_raised(
        self, service_v, ledfx_with_virtuals, caplog
    ):
        _start(ledfx_with_virtuals, BIRD, "gradient")
        service_v._state.current_gradient = "nope("

        assert service_v.apply_gradient_to_virtuals() == 0
        assert len(logged(caplog, "ledfx.nowplaying.service")) == 1

    def test_a_raising_effect_is_logged_not_raised(
        self, service_v, ledfx_with_virtuals, monkeypatch, caplog
    ):
        eff = _start(ledfx_with_virtuals, BIRD, "gradient")

        def bug(config: object, timeout: float = -1) -> None:
            raise TypeError("bug")

        monkeypatch.setattr(eff, "update_config", bug)
        service_v._state.current_gradient = GRADIENT

        assert service_v.apply_gradient_to_virtuals() == 0
        assert len(logged(caplog, "ledfx.nowplaying.service", logging.ERROR)) == 1


class TestGradientAutoApplication:
    """Tests verifying gradient is auto-applied when artwork changes."""

    def test_legacy_pick_visible_until_next_global_write(
        self, service_v, ledfx_with_virtuals
    ):
        ledfx_with_virtuals.now_playing = service_v
        eff = _start(ledfx_with_virtuals, BIRD, "gradient")
        assert isinstance(eff, GradientEffect)
        service_v.gradient_enabled = True
        _png_with_gradient(service_v)
        assert service_v.get_current().current_gradient
        eff.update_config({"gradient": "#123456"})
        assert eff.config.gradient_source == "auto"
        manual = eff.get_gradient()
        assert manual is not None and np.allclose(manual.T, [18, 52, 86])
        assert service_v.apply_gradient_to_virtuals() == 1
        updated = eff.get_gradient()
        assert updated is not None and not np.allclose(updated, manual)

    @pytest.mark.parametrize("change", ["manual", "album"])
    def test_a_gradient_that_a_person_picked_stays(
        self, service_v, ledfx_with_virtuals, change
    ):
        core = ledfx_with_virtuals
        effect = _start(core, BIRD, "gradient")
        service_v._state.current_gradient = GRADIENT
        effect.update_config({"gradient_source": change})
        before = effect.config.as_dict()["gradient"]

        assert service_v.apply_gradient_to_virtuals() == 0
        assert effect.config.as_dict()["gradient"] == before

    def test_picker_preserves_manual_gradient(self, service_v, ledfx_with_virtuals):
        ledfx_with_virtuals.now_playing = service_v
        eff = _start(ledfx_with_virtuals, BIRD, "gradient")
        assert isinstance(eff, GradientEffect)
        eff.update_config({"gradient_source": "album"})
        gradient = eff.get_gradient()
        assert gradient is not None
        manual = gradient.copy()
        service_v.gradient_enabled = True
        _png_with_gradient(service_v)
        assert not (eff.get_gradient() == manual).all()
        service_v.clear_artwork("sendspin")
        assert (eff.get_gradient() == manual).all()
        service_v.gradient_enabled = False
        _png_with_gradient(service_v)
        assert not (eff.get_gradient() == manual).all()
        eff.update_config({"gradient_source": "manual"})
        assert service_v.apply_gradient_to_virtuals() == 0
        assert (eff.get_gradient() == manual).all()

    def test_gradient_applied_on_artwork_bytes(self, service_v, ledfx_with_virtuals):
        eff = _start(ledfx_with_virtuals, BIRD, "gradient")
        before = eff.config.as_dict()["gradient"]
        service_v.gradient_enabled = True

        _png_with_gradient(service_v)

        assert eff.config.as_dict()["gradient"] != before

    def test_switched_on_it_colors_the_lights_at_once(
        self, service_v: NowPlayingService, ledfx_with_virtuals: MagicMock
    ) -> None:
        bird = _start(ledfx_with_virtuals, BIRD, "gradient")
        matrix = _start(ledfx_with_virtuals, MATRIX, "gradient")
        before = matrix.config.as_dict()["gradient"]
        _png_with_gradient(service_v)

        service_v.update_config({"gradient": {"enabled": True, "virtual_ids": [BIRD]}})
        assert bird.config.as_dict()["gradient"] == GRADIENT
        assert matrix.config.as_dict()["gradient"] == before

        service_v.update_config({"gradient": {"virtual_ids": [BIRD, MATRIX]}})
        assert matrix.config.as_dict()["gradient"] == GRADIENT

    @pytest.mark.parametrize("colors", [GRADIENT, OTHER_GRADIENT])
    def test_switched_on_with_another_variant_it_colors_the_lights_once(
        self,
        service_v: NowPlayingService,
        ledfx_with_virtuals: MagicMock,
        colors: str,
    ) -> None:
        """Two variants of a cover can have the same colors."""
        effect = _start(ledfx_with_virtuals, BIRD, "gradient")
        _png_with_gradient(service_v)
        artwork = service_v.get_current().artwork
        assert artwork is not None and artwork.gradients is not None
        artwork.gradients["led_max"] = {"gradient": colors}
        ledfx_with_virtuals.events.fired.clear()

        service_v.update_config({"gradient": {"enabled": True, "variant": "led_max"}})

        assert effect.config.as_dict()["gradient"] == colors
        updates = [
            event
            for event in ledfx_with_virtuals.events.fired
            if isinstance(event, EffectUpdatedEvent)
        ]
        assert len(updates) == 1

    def test_another_setting_leaves_the_lights_alone(
        self, service_v: NowPlayingService, ledfx_with_virtuals: MagicMock
    ) -> None:
        effect = _start(ledfx_with_virtuals, BIRD, "gradient")
        service_v.update_config({"gradient": {"enabled": True}})
        _png_with_gradient(service_v)
        effect.update_config({"gradient": "#123456"})
        picked = effect.config.as_dict()["gradient"]

        service_v.update_config({"track_text": {"duration": 5}})

        assert effect.config.as_dict()["gradient"] == picked

    def test_gradient_not_applied_when_disabled(self, service_v, ledfx_with_virtuals):
        eff = _start(ledfx_with_virtuals, BIRD, "gradient")
        before = eff.config.as_dict()["gradient"]
        service_v.gradient_enabled = False

        _png_with_gradient(service_v)

        assert eff.config.as_dict()["gradient"] == before

    def test_gradient_event_still_fires_when_disabled(
        self, service_v, ledfx_with_virtuals
    ):
        """Gradient changed event fires even when application is disabled."""
        service_v.gradient_enabled = False
        ledfx_with_virtuals.events.fired.clear()

        _png_with_gradient(service_v)

        gradient_events = [
            e
            for e in ledfx_with_virtuals.events.fired
            if e.event_type == Event.NOW_PLAYING_GRADIENT_CHANGED
        ]
        assert len(gradient_events) == 1


# ------------------------------------------------------------------
# Phase 7: Configuration persistence tests
# ------------------------------------------------------------------


class TestNowPlayingConfigSchema:
    """Tests for NowPlayingConfig validation."""

    def test_default_config_is_valid(self):
        from ledfx.configuration.models import NowPlayingConfig

        result = NowPlayingConfig.model_validate({}).model_dump()
        assert result["gradient"]["enabled"] is False
        assert result["gradient"]["variant"] == "led_punchy"
        assert result["gradient"]["virtual_ids"] == []
        assert result["track_text"]["enabled"] is False
        assert result["track_text"]["duration"] == 60
        assert result["track_text"]["virtual_ids"] == []
        assert result["track_text"]["preset"] == ""
        assert result["album_art"]["enabled"] is False
        assert result["album_art"]["duration"] == 10
        assert result["album_art"]["virtual_ids"] == []

    def test_invalid_variant_rejected(self):
        from ledfx.configuration.models import NowPlayingConfig

        with pytest.raises(ValidationError):
            NowPlayingConfig.model_validate(
                {"gradient": {"variant": "not_a_variant"}}
            ).model_dump()

    def test_invalid_enabled_rejected(self):
        from ledfx.configuration.models import NowPlayingConfig

        with pytest.raises(ValidationError):
            NowPlayingConfig.model_validate(
                {"track_text": {"enabled": "not_a_bool"}}
            ).model_dump()

    def test_duration_out_of_range(self):
        from ledfx.configuration.models import NowPlayingConfig

        with pytest.raises(ValidationError):
            NowPlayingConfig.model_validate(
                {"track_text": {"duration": -1}}
            ).model_dump()

        with pytest.raises(ValidationError):
            NowPlayingConfig.model_validate(
                {"album_art": {"duration": 999}}
            ).model_dump()

    def test_all_variants_accepted(self):
        from ledfx.configuration.models import NowPlayingConfig

        for v in ("led_safe", "led_punchy", "led_max"):
            result = NowPlayingConfig.model_validate(
                {"gradient": {"variant": v}}
            ).model_dump()
            assert result["gradient"]["variant"] == v

    def test_enabled_flag_accepted(self):
        from ledfx.configuration.models import NowPlayingConfig

        for v in (True, False):
            result = NowPlayingConfig.model_validate(
                {"track_text": {"enabled": v}}
            ).model_dump()
            assert result["track_text"]["enabled"] is v


class TestServiceConfigFromInit:
    """Tests that NowPlayingService loads config on init."""

    def test_default_config_loaded(self, service):
        cfg = service.config
        assert cfg["gradient"]["enabled"] is False
        assert cfg["gradient"]["variant"] == "led_punchy"
        assert cfg["gradient"]["virtual_ids"] == []
        assert cfg["track_text"]["enabled"] is False
        assert cfg["album_art"]["enabled"] is False

    def test_persisted_config_loaded(self, tmp_path):
        ldfx = _DummyLedFx(config_dir=str(tmp_path))
        ldfx.config = fake_ledfx(
            {
                "now_playing": {
                    "gradient": {
                        "enabled": False,
                        "variant": "led_max",
                        "virtual_ids": ["v1", "v2"],
                    },
                    "track_text": {
                        "enabled": False,
                        "duration": 5,
                        "virtual_ids": ["matrix1"],
                        "preset": "scroll_text",
                    },
                }
            }
        ).config
        svc = NowPlayingService(ldfx)

        assert svc.gradient_enabled is False
        assert svc.gradient_virtual_ids == ["v1", "v2"]
        assert svc.config["gradient"]["variant"] == "led_max"
        assert svc.config["track_text"]["enabled"] is False
        assert svc.config["track_text"]["duration"] == 5
        assert svc.config["track_text"]["virtual_ids"] == ["matrix1"]
        # album_art should be defaults since not specified
        assert svc.config["album_art"]["enabled"] is False

    def test_variant_applied_to_state(self, tmp_path):
        ldfx = _DummyLedFx(config_dir=str(tmp_path))
        ldfx.config = fake_ledfx(
            {
                "now_playing": {
                    "gradient": {"variant": "led_safe"},
                }
            }
        ).config
        svc = NowPlayingService(ldfx)
        assert svc.get_current().selected_gradient_variant == "led_safe"


class TestUpdateConfig:
    """Tests for update_config() method."""

    def test_partial_update_gradient(self, service, ledfx):
        result = service.update_config({"gradient": {"enabled": False}})
        assert result["gradient"]["enabled"] is False
        # Other gradient fields retain defaults
        assert result["gradient"]["variant"] == "led_punchy"
        assert result["gradient"]["virtual_ids"] == []
        assert service.gradient_enabled is False

    def test_partial_update_track_text(self, service, ledfx):
        result = service.update_config(
            {"track_text": {"enabled": False, "duration": 12}}
        )
        assert result["track_text"]["enabled"] is False
        assert result["track_text"]["duration"] == 12
        assert result["track_text"]["preset"] == ""

    def test_partial_update_album_art(self, service, ledfx):
        result = service.update_config(
            {"album_art": {"enabled": False, "virtual_ids": ["m1"]}}
        )
        assert result["album_art"]["enabled"] is False
        assert result["album_art"]["virtual_ids"] == ["m1"]

    def test_full_update(self, service, ledfx):
        new_cfg = {
            "gradient": {
                "enabled": False,
                "variant": "led_max",
                "virtual_ids": ["v1"],
            },
            "track_text": {
                "enabled": False,
                "duration": 6,
                "virtual_ids": ["m1"],
                "preset": "marquee",
            },
            "album_art": {
                "enabled": True,
                "duration": 15,
                "virtual_ids": ["m2"],
            },
        }
        result = service.update_config(new_cfg)

        assert result == new_cfg
        assert service.gradient_enabled is False
        assert service.gradient_virtual_ids == ["v1"]

    def test_invalid_config_raises(self, service):
        with pytest.raises(ValidationError):
            service.update_config({"gradient": {"variant": "bad"}})

    def test_config_persisted_to_disk(self, service, ledfx):
        service.update_config({"gradient": {"enabled": False}})
        ledfx.config_store.request_save.assert_called()

        assert ledfx.config.now_playing.gradient.enabled is False

    def test_variant_change_re_resolves_gradient(self, service, ledfx):
        """Changing variant re-resolves gradient from cached artwork."""
        from ledfx.nowplaying.models import ArtworkReference

        service._state.active_source_id = "test"
        service._state.artwork = ArtworkReference(
            source_id="test",
            gradients={
                "led_punchy": {
                    "gradient": "linear-gradient(90deg, rgb(255,0,0) 0%, rgb(0,0,255) 100%)"
                },
                "led_max": {
                    "gradient": "linear-gradient(90deg, rgb(0,255,0) 0%, rgb(255,0,255) 100%)"
                },
            },
        )
        # Start with led_punchy (default)
        service._update_current_gradient()
        assert "255,0,0" in service.get_current().current_gradient

        service.update_config({"gradient": {"variant": "led_max"}})

        assert "0,255,0" in service.get_current().current_gradient

    def test_variant_change_no_re_resolve_when_unchanged(self, service, ledfx):
        """No re-resolve when variant doesn't change."""
        with patch.object(service, "_update_current_gradient") as mock_update:
            service.update_config({"gradient": {"variant": "led_punchy"}})
            mock_update.assert_not_called()

    def test_update_preserves_unrelated_sections(self, service, ledfx):
        """Updating gradient section preserves track_text and album_art."""
        service.update_config({"track_text": {"enabled": False, "duration": 5}})
        service.update_config({"gradient": {"enabled": False}})

        cfg = service.config
        assert cfg["gradient"]["enabled"] is False
        assert cfg["track_text"]["enabled"] is False
        assert cfg["track_text"]["duration"] == 5


# ------------------------------------------------------------------
# Phase 9: Album artwork temporary display tests
# ------------------------------------------------------------------


def _enable(
    svc: NowPlayingService, section: str, ids: list[str], duration: float = 0
) -> None:
    svc._config[section]["enabled"] = True
    svc._config[section]["virtual_ids"] = list(ids)
    svc._config[section]["duration"] = duration


def _set_artwork_on_service(svc, cache_key="/tmp/now_playing.jpg"):
    """Directly set an ArtworkReference with a cache_key on the service."""
    svc._state.artwork = ArtworkReference(
        source_id="sendspin",
        cache_key=cache_key,
        content_type="image/jpeg",
    )


@pytest.fixture
def set_effect_spy(ledfx_with_virtuals, monkeypatch):
    """The manager's set_effect, recording its calls."""
    spy = MagicMock(wraps=ledfx_with_virtuals.virtuals.set_effect)
    monkeypatch.setattr(ledfx_with_virtuals.virtuals, "set_effect", spy)
    return spy


class TestApplyAlbumArtToVirtuals:
    """Tests for NowPlayingService._apply_album_art_to_virtuals()."""

    def test_effect_set_is_marked_automated(
        self, service_v, ledfx_with_virtuals, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _enable(service_v, "album_art", [BIRD])
        _set_artwork_on_service(service_v)
        events = Events(ledfx_with_virtuals)
        fired: list[Event] = []
        fire_event = events.fire_event

        def record_event(event: Event) -> None:
            fire_event(event)
            fired.append(event)

        monkeypatch.setattr(events, "fire_event", record_event)
        ledfx_with_virtuals.events = events

        assert service_v._apply_album_art_to_virtuals() == 1

        effect_events = [event for event in fired if isinstance(event, EffectSetEvent)]
        assert len(effect_events) == 1
        assert effect_events[0]._automated is True

    def test_disabled_returns_zero(self, service_v, ledfx_with_virtuals):
        _enable(service_v, "album_art", [BIRD])
        service_v._config["album_art"]["enabled"] = False
        _set_artwork_on_service(service_v)

        assert service_v._apply_album_art_to_virtuals() == 0
        assert _running(ledfx_with_virtuals, BIRD) == ""

    def test_empty_virtual_ids_returns_zero(self, service_v, ledfx_with_virtuals):
        _set_artwork_on_service(service_v)
        service_v._config["album_art"]["enabled"] = True

        assert service_v._apply_album_art_to_virtuals() == 0
        assert _running(ledfx_with_virtuals, BIRD) == ""

    def test_no_artwork_returns_zero(self, service_v):
        _enable(service_v, "album_art", [BIRD])
        service_v._state.artwork = None

        assert service_v._apply_album_art_to_virtuals() == 0

    def test_no_cache_key_returns_zero(self, service_v):
        _enable(service_v, "album_art", [BIRD])
        service_v._state.artwork = ArtworkReference(
            source_id="sendspin", cache_key=None
        )

        assert service_v._apply_album_art_to_virtuals() == 0

    def test_temporary_mode_uses_fallback(self, service_v, set_effect_spy):
        _enable(service_v, "album_art", [BIRD], duration=8)
        _set_artwork_on_service(service_v, "/tmp/art.jpg")

        assert service_v._apply_album_art_to_virtuals() == 1
        set_effect_spy.assert_called_once()
        assert set_effect_spy.call_args.kwargs["fallback"] == 8.0

    def test_permanent_mode_no_fallback(self, service_v, set_effect_spy):
        _enable(service_v, "album_art", [BIRD], duration=0)
        _set_artwork_on_service(service_v, "/tmp/art.jpg")

        assert service_v._apply_album_art_to_virtuals() == 1
        assert set_effect_spy.call_args.kwargs["fallback"] is None

    def test_goes_through_the_manager(self, service_v, set_effect_spy):
        """A service that starts effects on the Virtual directly (skipping the
        manager's checks) never reaches the manager's set_effect."""
        _enable(service_v, "album_art", [BIRD, MATRIX])
        _set_artwork_on_service(service_v)

        service_v._apply_album_art_to_virtuals()

        assert [c.args[0] for c in set_effect_spy.call_args_list] == [BIRD, MATRIX]

    def test_image_source_config_uses_cache_key(self, service_v, ledfx_with_virtuals):
        cache_key = "/config/assets/now_playing/now_playing.jpg"
        _enable(service_v, "album_art", [BIRD])
        _set_artwork_on_service(service_v, cache_key)

        service_v._apply_album_art_to_virtuals()

        effect = ledfx_with_virtuals.virtuals.get_or_raise(BIRD).active_effect
        assert effect.type == "imagespin"
        assert effect.config.as_dict()["image_source"] == cache_key

    def test_starts_from_the_built_in_artwork_preset(
        self, service_v: NowPlayingService, ledfx_with_virtuals: MagicMock
    ) -> None:
        """The built-in imagespin "artwork" preset sets test (no audio), off
        by default; a user preset with that id does not replace it."""
        ledfx_with_virtuals.config.user_presets["imagespin"] = {
            "artwork": Preset(name="artwork", config={"test": False})
        }
        _enable(service_v, "album_art", [BIRD])
        _set_artwork_on_service(service_v)

        service_v._apply_album_art_to_virtuals()

        effect = ledfx_with_virtuals.virtuals.get_or_raise(BIRD).active_effect
        assert effect.config.as_dict()["test"] is True

    def test_multiple_virtuals_updated(self, service_v, ledfx_with_virtuals):
        _enable(service_v, "album_art", [BIRD, MATRIX])
        _set_artwork_on_service(service_v)

        assert service_v._apply_album_art_to_virtuals() == 2
        assert _running(ledfx_with_virtuals, MATRIX) == "imagespin"

    def test_missing_virtual_skipped(self, service_v, ledfx_with_virtuals):
        _enable(service_v, "album_art", [BIRD, "missing"])
        _set_artwork_on_service(service_v)

        assert service_v._apply_album_art_to_virtuals() == 1

    def test_a_refusing_virtual_leaks_no_effect(self, service_v, ledfx_with_virtuals):
        """EMPTY has no segments: the manager refuses before it creates."""
        _enable(service_v, "album_art", [EMPTY, BIRD])
        _set_artwork_on_service(service_v)
        before = len(ledfx_with_virtuals.effects.values())

        assert service_v._apply_album_art_to_virtuals() == 1
        assert len(ledfx_with_virtuals.effects.values()) == before + 1

    def test_safe_mode_changes_and_saves_nothing(self, service_v, ledfx_with_virtuals):
        _enable(service_v, "album_art", [BIRD])
        _set_artwork_on_service(service_v)
        enter_safe_mode(ledfx_with_virtuals)
        ledfx_with_virtuals.config_store.request_save.reset_mock()

        assert service_v._apply_album_art_to_virtuals() == 0
        assert _running(ledfx_with_virtuals, BIRD) == ""
        ledfx_with_virtuals.config_store.request_save.assert_not_called()

    def test_an_unexpected_error_skips_only_that_virtual(
        self, service_v, ledfx_with_virtuals, monkeypatch, caplog
    ):
        _enable(service_v, "album_art", [BIRD, MATRIX])
        _set_artwork_on_service(service_v)
        real = ledfx_with_virtuals.virtuals.set_effect

        def flaky(virtual_id: str, *args: object, **kwargs: object) -> object:
            if virtual_id == BIRD:
                raise KeyError("bug")
            return real(virtual_id, *args, **kwargs)

        monkeypatch.setattr(ledfx_with_virtuals.virtuals, "set_effect", flaky)

        assert service_v._apply_album_art_to_virtuals() == 1
        [error] = logged(caplog, "ledfx.nowplaying.service", logging.ERROR)
        assert BIRD in error.getMessage()


class TestApplyTrackTextToVirtuals:
    """Tests for NowPlayingService._apply_track_text_to_virtuals()."""

    def test_starts_texter_through_the_manager(
        self, service_v, ledfx_with_virtuals, set_effect_spy
    ):
        _enable(service_v, "track_text", [BIRD], duration=5)

        assert service_v._apply_track_text_to_virtuals() == 1
        effect = ledfx_with_virtuals.virtuals.get_or_raise(BIRD).active_effect
        assert effect.type == "texter2d"
        assert "T" in effect.config.as_dict()["text"]
        assert set_effect_spy.call_args.kwargs["fallback"] == 5.0

    def test_a_user_preset_styles_the_text(
        self, service_v: NowPlayingService, ledfx_with_virtuals: MagicMock
    ) -> None:
        ledfx_with_virtuals.config.user_presets["texter2d"] = {
            "tall": Preset(name="tall", config={"height_percent": 90})
        }
        _enable(service_v, "track_text", [BIRD])
        service_v._config["track_text"]["preset"] = "tall"

        assert service_v._apply_track_text_to_virtuals() == 1
        effect = ledfx_with_virtuals.virtuals.get_or_raise(BIRD).active_effect
        assert effect.config.as_dict()["height_percent"] == 90
        assert "T" in effect.config.as_dict()["text"]

    def test_reset_gives_the_texter_defaults(
        self, service_v: NowPlayingService, ledfx_with_virtuals: MagicMock
    ) -> None:
        """The built-in preset reset gives the defaults, as in the v1 API,
        even when the user has a preset with that name."""
        ledfx_with_virtuals.config.user_presets["texter2d"] = {
            "reset": Preset(name="reset", config={"height_percent": 90})
        }
        _enable(service_v, "track_text", [BIRD])
        service_v._config["track_text"]["preset"] = "reset"

        assert service_v._apply_track_text_to_virtuals() == 1
        effect = ledfx_with_virtuals.virtuals.get_or_raise(BIRD).active_effect
        defaults = type(effect).config_model().model_validate({}).as_dict()
        assert effect.config.as_dict()["height_percent"] == defaults["height_percent"]

    def test_permanent_mode_no_fallback(self, service_v, set_effect_spy):
        _enable(service_v, "track_text", [BIRD], duration=0)

        service_v._apply_track_text_to_virtuals()

        assert set_effect_spy.call_args.kwargs["fallback"] is None

    def test_a_refusing_virtual_leaks_no_effect(self, service_v, ledfx_with_virtuals):
        _enable(service_v, "track_text", [EMPTY])
        before = len(ledfx_with_virtuals.effects.values())

        assert service_v._apply_track_text_to_virtuals() == 0
        assert len(ledfx_with_virtuals.effects.values()) == before

    def test_safe_mode_changes_and_saves_nothing(self, service_v, ledfx_with_virtuals):
        _enable(service_v, "track_text", [BIRD])
        enter_safe_mode(ledfx_with_virtuals)
        ledfx_with_virtuals.config_store.request_save.reset_mock()

        assert service_v._apply_track_text_to_virtuals() == 0
        assert _running(ledfx_with_virtuals, BIRD) == ""
        ledfx_with_virtuals.config_store.request_save.assert_not_called()


@pytest.mark.parametrize("duration", [0, 5])
@pytest.mark.parametrize("section", ["track_text", "album_art"])
def test_a_track_effect_is_not_stored(
    service_v: NowPlayingService,
    ledfx_with_virtuals: MagicMock,
    section: str,
    duration: float,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Track effects are temporary: none is stored or saved, so a restart
    brings back the virtual's own effect, not the last song's."""

    # The first audio effect in the process starts the audio input, which
    # saves the device it picked. That save is not the track effect's: without
    # this, the test failed whenever it ran first.
    def no_device_save(_source: AudioInputSource) -> None:
        return None

    monkeypatch.setattr(
        AudioInputSource, "_persist_active_device_config", no_device_save
    )
    _start(ledfx_with_virtuals, BIRD, "rainbow")
    entry = ledfx_with_virtuals.virtuals.get_or_raise(BIRD).entry
    assert entry is not None
    before = entry.model_dump()
    ledfx_with_virtuals.config_store.request_save.reset_mock()
    _enable(service_v, section, [BIRD], duration)
    _set_artwork_on_service(service_v)
    apply = (
        service_v._apply_track_text_to_virtuals
        if section == "track_text"
        else service_v._apply_album_art_to_virtuals
    )

    assert apply() == 1
    assert _running(ledfx_with_virtuals, BIRD) in ("texter2d", "imagespin")
    assert entry.model_dump() == before
    ledfx_with_virtuals.config_store.request_save.assert_not_called()


class TestAlbumArtAutoApplication:
    """Tests that _apply_album_art_to_virtuals is triggered by artwork changes."""

    def _set_bytes(self, svc):
        with patch(
            "ledfx.nowplaying.service.extract_gradient_metadata", return_value={}
        ):
            show_cover(svc, "sendspin", _make_test_png(), "image/png")

    def test_a_new_cover_starts_the_effect(
        self, service_v: NowPlayingService, ledfx_with_virtuals: MagicMock
    ) -> None:
        _enable(service_v, "album_art", [BIRD])

        self._set_bytes(service_v)

        assert _running(ledfx_with_virtuals, BIRD) == "imagespin"

    def test_not_called_when_disabled(self, service_v, ledfx_with_virtuals):
        _enable(service_v, "album_art", [BIRD])
        service_v._config["album_art"]["enabled"] = False

        self._set_bytes(service_v)

        assert _running(ledfx_with_virtuals, BIRD) == ""

    def test_not_called_when_virtual_ids_empty(self, service_v, ledfx_with_virtuals):
        service_v._config["album_art"]["enabled"] = True

        self._set_bytes(service_v)

        assert _running(ledfx_with_virtuals, BIRD) == ""


RED, GREEN, BLUE, WHITE = (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255)


def _solid(color: tuple[int, int, int]) -> str:
    return f"linear-gradient(90deg, rgb{color} 0%, rgb{color} 100%)"


def _shown(effect: Effect) -> tuple[int, ...]:
    """The color the effect draws with now."""
    assert isinstance(effect, GradientEffect)
    return tuple(int(channel) for channel in effect.get_gradient_color(0.5))


class TestVenuePadAndAlbumGradient:
    """A venue's pad, then a manual pick, then the album, then the effect's
    own gradient."""

    @pytest.fixture
    def service(
        self, service_v: NowPlayingService, ledfx_with_virtuals: MagicMock
    ) -> NowPlayingService:
        ledfx_with_virtuals.now_playing = service_v
        service_v.gradient_enabled = True
        return service_v

    @staticmethod
    def _effect(core: MagicMock, source: str) -> Effect:
        effect = _start(core, BIRD, "gradient")
        effect.update_config({"gradient": _solid(WHITE), "gradient_source": source})
        return effect

    @staticmethod
    def _play_album(service: NowPlayingService, color: tuple[int, int, int]) -> None:
        cover = io.BytesIO()
        Image.new("RGB", (8, 8), color).save(cover, format="PNG")
        with patch(
            "ledfx.nowplaying.service.extract_gradient_metadata",
            return_value={"led_punchy": {"gradient": _solid(color)}},
        ):
            show_cover(service, "sendspin", cover.getvalue(), "image/png")

    @pytest.mark.parametrize("source", ["auto", "album"])
    def test_the_album_is_back_after_the_pad(
        self, service: NowPlayingService, ledfx_with_virtuals: MagicMock, source: str
    ) -> None:
        light = ledfx_with_virtuals.virtuals.get_or_raise(BIRD)
        effect = self._effect(ledfx_with_virtuals, source)
        self._play_album(service, GREEN)
        assert _shown(effect) == GREEN

        light.set_color_override(_solid(RED))
        assert _shown(effect) == RED

        light.clear_color_override()
        assert _shown(effect) == GREEN

    @pytest.mark.parametrize("source", ["auto", "album"])
    def test_an_album_that_starts_under_the_pad_shows_after_it(
        self, service: NowPlayingService, ledfx_with_virtuals: MagicMock, source: str
    ) -> None:
        light = ledfx_with_virtuals.virtuals.get_or_raise(BIRD)
        effect = self._effect(ledfx_with_virtuals, source)
        light.set_color_override(_solid(RED))

        for color in (GREEN, BLUE):
            self._play_album(service, color)
            assert _shown(effect) == RED

        light.clear_color_override()
        assert _shown(effect) == BLUE

    def test_a_cover_cleared_under_the_pad_leaves_the_effects_own(
        self, service: NowPlayingService, ledfx_with_virtuals: MagicMock
    ) -> None:
        light = ledfx_with_virtuals.virtuals.get_or_raise(BIRD)
        effect = self._effect(ledfx_with_virtuals, "album")
        self._play_album(service, GREEN)
        light.set_color_override(_solid(RED))

        service.clear_artwork("sendspin")
        assert _shown(effect) == RED

        light.clear_color_override()
        assert _shown(effect) == WHITE

    def test_the_pad_beats_a_manual_pick_which_beats_the_album(
        self, service: NowPlayingService, ledfx_with_virtuals: MagicMock
    ) -> None:
        light = ledfx_with_virtuals.virtuals.get_or_raise(BIRD)
        effect = self._effect(ledfx_with_virtuals, "manual")
        self._play_album(service, GREEN)
        assert _shown(effect) == WHITE

        light.set_color_override(_solid(RED))
        assert _shown(effect) == RED

        light.clear_color_override()
        assert _shown(effect) == WHITE


class TestAlbumArtDurationSchema:
    """Tests that the duration=0 schema change works correctly."""

    def test_duration_zero_accepted_for_album_art(self):
        from ledfx.configuration.models import NowPlayingConfig

        result = NowPlayingConfig.model_validate(
            {"album_art": {"duration": 0}}
        ).model_dump()
        assert result["album_art"]["duration"] == 0

    def test_duration_negative_still_invalid_for_track_text(self):
        from ledfx.configuration.models import NowPlayingConfig

        with pytest.raises(ValidationError):
            NowPlayingConfig.model_validate(
                {"track_text": {"duration": -1}}
            ).model_dump()

    def test_album_art_duration_max_still_enforced(self):
        from ledfx.configuration.models import NowPlayingConfig

        with pytest.raises(ValidationError):
            NowPlayingConfig.model_validate(
                {"album_art": {"duration": 61}}
            ).model_dump()


class TestSongDetectedPlaying:
    def test_play_pause_without_a_position_is_re_sent(
        self, service: NowPlayingService, ledfx: _DummyLedFx
    ) -> None:
        """MPRIS sends no position: a pause still reaches clients."""

        def track(playing: bool) -> TrackMetadata:
            return TrackMetadata(
                source_id="mpris", title="T", track_id="1", playing=playing
            )

        service.set_metadata("mpris", track(playing=True))
        ledfx.events.fired.clear()

        service.set_metadata("mpris", track(playing=True))
        assert ledfx.events.fired == []

        service.set_metadata("mpris", track(playing=False))
        (event,) = [e for e in ledfx.events.fired if e.event_type == "song_detected"]
        assert event.playing is False


class TestSongDetectedTimestamp:
    def test_timestamp_anchored_to_sample(self, service, ledfx):
        """A late re-emit (artwork) keeps the time the position was read."""
        service.set_metadata(
            "smtc", TrackMetadata(source_id="smtc", title="T", position=10.0)
        )
        service._state.metadata.updated_at = 1000.0
        ledfx.events.fired.clear()

        service._emit_song_detected()

        (event,) = ledfx.events.fired
        assert event.position == 10.0
        assert event.timestamp == 1000.0
        assert service._emitted_timestamp == 1000.0

    def test_a_set_clock_sends_a_new_anchor(
        self,
        service: NowPlayingService,
        ledfx: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Clients count on from the timestamp by the clock on the wall, so
        the one they have is an hour off once that is set back."""

        def play_at(position: float, now: float) -> None:
            monkeypatch.setattr("time.time", lambda: now)
            service.set_metadata(
                "smtc",
                TrackMetadata(
                    source_id="smtc", title="T", position=position, playing=True
                ),
            )

        play_at(10.0, now=5000.0)
        ledfx.events.fired.clear()

        play_at(11.0, now=5001.0)
        assert ledfx.events.fired == []

        play_at(12.0, now=5002.0 - 3600)
        (event,) = ledfx.events.fired
        assert (event.position, event.timestamp) == (12.0, 5002.0 - 3600)


class TestSongDetectedThumbnail:
    """The thumbnail is the cover of the track that the event names."""

    def play(self, service: NowPlayingService, source_id: str, title: str) -> None:
        service.set_metadata(source_id, TrackMetadata(source_id=source_id, title=title))

    def thumbnails(self, ledfx: _DummyLedFx) -> list[tuple[str, str | None]]:
        told = [e for e in ledfx.events.fired if e.event_type == "song_detected"]
        ledfx.events.fired.clear()
        return [(event.title, event.thumbnail) for event in told]

    @pytest.mark.parametrize("source_id", ["mpris", "smtc"])
    def test_a_players_next_track_comes_without_the_last_cover(
        self, service: NowPlayingService, ledfx: _DummyLedFx, source_id: str
    ) -> None:
        cover = "now_playing/now_playing.png"
        self.play(service, source_id, "A")
        show_cover(service, source_id, _make_test_png(), "image/png")
        assert self.thumbnails(ledfx) == [("A", None), ("A", cover)]

        self.play(service, source_id, "B")
        assert self.thumbnails(ledfx) == [("B", None)]

        show_cover(service, source_id, _make_test_png(5, 5), "image/png")
        assert self.thumbnails(ledfx) == [("B", cover)]

    def test_the_same_cover_for_the_next_track_is_sent_again(
        self, service: NowPlayingService, ledfx: _DummyLedFx
    ) -> None:
        """Two tracks of one album."""
        self.play(service, "smtc", "A")
        show_cover(service, "smtc", _make_test_png(), "image/png")
        self.play(service, "smtc", "B")
        self.thumbnails(ledfx)

        show_cover(service, "smtc", _make_test_png(), "image/png")
        assert self.thumbnails(ledfx) == [("B", "now_playing/now_playing.png")]

    def test_back_to_the_track_of_the_cover(
        self, service: NowPlayingService, ledfx: _DummyLedFx
    ) -> None:
        self.play(service, "mpris", "A")
        show_cover(service, "mpris", _make_test_png(), "image/png")
        self.play(service, "mpris", "B")
        self.thumbnails(ledfx)

        self.play(service, "mpris", "A")
        assert self.thumbnails(ledfx) == [("A", "now_playing/now_playing.png")]

    def test_a_sendspin_server_keeps_its_cover_until_it_says_otherwise(
        self, service: NowPlayingService, ledfx: _DummyLedFx
    ) -> None:
        self.play(service, "sendspin", "A")
        show_cover(service, "sendspin", _make_test_png(), "image/png")
        self.thumbnails(ledfx)

        self.play(service, "sendspin", "B")
        assert self.thumbnails(ledfx) == [("B", "now_playing/now_playing.png")]

    def test_a_sendspin_track_does_not_take_a_players_cover(
        self, service: NowPlayingService, ledfx: _DummyLedFx
    ) -> None:
        self.play(service, "mpris", "A")
        show_cover(service, "mpris", _make_test_png(), "image/png")
        self.thumbnails(ledfx)

        self.play(service, "sendspin", "B")
        assert self.thumbnails(ledfx) == [("B", None)]
