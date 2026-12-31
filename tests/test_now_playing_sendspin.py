"""Unit tests for the Sendspin Now Playing provider."""

import asyncio
import io
import ipaddress
import logging
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import cast
from unittest.mock import patch

import pytest
from PIL import Image

from ledfx.assets import Assets
from ledfx.core import LedFxCore
from ledfx.errors import NotReady
from ledfx.events import Event
from ledfx.messages import Message
from ledfx.nowplaying.models import TrackMetadata
from ledfx.nowplaying.providers import sendspin
from ledfx.nowplaying.providers.sendspin import (
    SOURCE_ID,
    SendspinNowPlayingProvider,
)
from ledfx.nowplaying.service import NowPlayingService, PreparedArtwork
from ledfx.utilities import security_utils
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_music_assistant import FakeMusicAssistant
from tests.test_utilities.jpegs import jpeg_with_scans

# ------------------------------------------------------------------
# Stubs mimicking aiosendspin models
# ------------------------------------------------------------------


@dataclass
class _MetadataStatePayload:
    timestamp: int = 0
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    artwork_url: str | None = None
    progress: None = None


@dataclass
class _ServerStatePayload:
    metadata: object = None
    controller: object = None


# ------------------------------------------------------------------
# Fixtures
# ------------------------------------------------------------------


_NOT_THERE = NotReady(Message("gone", "Gone"))


def _gives(answer: tuple[bytes, str] | NotReady) -> Callable[[str], tuple[bytes, str]]:
    """A download with this outcome."""

    def download(_url: str) -> tuple[bytes, str]:
        if isinstance(answer, NotReady):
            raise answer
        return answer

    return download


class _DummyEvents:
    def __init__(self) -> None:
        self.fired: list[Event] = []

    def fire_event(self, event: Event) -> None:
        self.fired.append(event)


def _at_once(callback: Callable[..., object], *args: object) -> None:
    callback(*args)


class _DummyLedFx:
    def __init__(self) -> None:
        fake = fake_ledfx()
        self.loop = fake.loop
        self.loop.call_soon_threadsafe.side_effect = _at_once
        self.config = fake.config
        self.config_store = fake.config_store
        self.audio_service = fake.audio_service
        self.asset_work = fake.asset_work
        self.config_dir: str | None = None
        self.events = _DummyEvents()
        self.assets = Assets(cast(LedFxCore, self))
        self.now_playing = NowPlayingService(self)


@pytest.fixture
def ledfx(tmp_path: Path) -> _DummyLedFx:
    ledfx = _DummyLedFx()
    ledfx.config_dir = str(tmp_path)
    return ledfx


@pytest.fixture
def provider(ledfx: _DummyLedFx) -> SendspinNowPlayingProvider:
    return SendspinNowPlayingProvider(ledfx)


class _UrlDownloads:
    """Decides when a cover's URL may be fetched. A busy machine can take
    longer to handle a streamed cover than its real head start."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._monkeypatch = monkeypatch

    def hold(self) -> None:
        """The streamed covers come first, however long they take."""
        self._set_head_start(3600)

    def allow(self) -> None:
        """What asks for a URL from now on fetches it at once."""
        self._set_head_start(0)

    def _set_head_start(self, seconds: float) -> None:
        self._monkeypatch.setattr(
            sendspin, "STREAMED_COVER_HEAD_START_SECONDS", seconds
        )


async def covers_are_done(provider: SendspinNowPlayingProvider) -> None:
    """A streamed cover cancels the download."""
    for task in (provider._fallback, provider._worker):
        if task is not None:
            await asyncio.wait([task])
            if not task.cancelled():
                task.result()


@pytest.fixture
def url_downloads(monkeypatch: pytest.MonkeyPatch) -> _UrlDownloads:
    return _UrlDownloads(monkeypatch)


# ------------------------------------------------------------------
# Monkey-patch aiosendspin types for isinstance checks
# ------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _patch_aiosendspin_types(monkeypatch: pytest.MonkeyPatch) -> None:
    """Patch the aiosendspin imports used inside the provider."""
    # The provider does lazy imports inside on_metadata; patch them
    # at the module level via monkeypatch on the import mechanism
    import sys
    from types import ModuleType

    # Create fake modules
    metadata_mod = ModuleType("aiosendspin.models.metadata")
    metadata_mod.__dict__["MetadataStatePayload"] = _MetadataStatePayload

    monkeypatch.setitem(sys.modules, "aiosendspin.models.metadata", metadata_mod)


# ------------------------------------------------------------------
# Tests
# ------------------------------------------------------------------


class TestSendspinProviderMetadata:
    def test_basic_metadata_forwarded(
        self, provider: SendspinNowPlayingProvider, ledfx: _DummyLedFx
    ):
        payload = _ServerStatePayload(
            metadata=_MetadataStatePayload(
                timestamp=1000,
                title="Song Title",
                artist="Artist Name",
                album="Album Name",
            )
        )
        provider.on_metadata(payload)

        state = ledfx.now_playing.get_current()
        assert state.active_source_id == SOURCE_ID
        assert state.metadata is not None
        assert state.metadata.title == "Song Title"
        assert state.metadata.artist == "Artist Name"
        assert state.metadata.album == "Album Name"

    def test_a_field_the_server_leaves_out_is_cleared(
        self, provider: SendspinNowPlayingProvider, ledfx: _DummyLedFx
    ) -> None:
        """Each message tells the whole track."""
        provider.on_metadata(
            _ServerStatePayload(
                _MetadataStatePayload(title="Song", artist="Artist", album="Album")
            )
        )
        provider.on_metadata(_ServerStatePayload(_MetadataStatePayload(title="Next")))

        metadata = ledfx.now_playing.get_current().metadata
        assert metadata is not None
        assert (metadata.title, metadata.artist, metadata.album) == ("Next", None, None)

    def test_a_server_that_stops_telling_the_track_clears_it(
        self, provider: SendspinNowPlayingProvider, ledfx: _DummyLedFx
    ) -> None:
        provider.on_metadata(_ServerStatePayload(_MetadataStatePayload(title="Song")))

        provider.on_metadata(None)

        assert ledfx.now_playing.get_current().metadata is None

    def test_none_metadata_ignored(
        self, provider: SendspinNowPlayingProvider, ledfx: _DummyLedFx
    ):
        payload = _ServerStatePayload(metadata=None)
        provider.on_metadata(payload)

        state = ledfx.now_playing.get_current()
        assert state.metadata is None

    async def test_artwork_url_forwarded(
        self,
        provider: SendspinNowPlayingProvider,
        ledfx: _DummyLedFx,
        url_downloads: _UrlDownloads,
    ) -> None:
        url_downloads.allow()
        # Create a valid test PNG for download mock
        buf = io.BytesIO()
        Image.new("RGB", (4, 4), color="red").save(buf, format="PNG")
        test_png = buf.getvalue()

        with patch.object(
            ledfx.now_playing,
            "_download_image",
            return_value=(test_png, "image/png"),
        ):
            payload = _ServerStatePayload(
                metadata=_MetadataStatePayload(
                    timestamp=1000,
                    title="Song",
                    artwork_url="https://example.com/art.jpg",
                )
            )
            provider.on_metadata(payload)
            await covers_are_done(provider)

        state = ledfx.now_playing.get_current()
        assert state.artwork is not None
        assert state.artwork.url == "https://example.com/art.jpg"

    async def test_same_artwork_url_not_re_sent(
        self,
        provider: SendspinNowPlayingProvider,
        ledfx: _DummyLedFx,
        url_downloads: _UrlDownloads,
    ) -> None:
        url_downloads.allow()
        buf = io.BytesIO()
        Image.new("RGB", (4, 4), color="red").save(buf, format="PNG")
        test_png = buf.getvalue()

        with patch.object(
            ledfx.now_playing,
            "_download_image",
            return_value=(test_png, "image/png"),
        ):
            payload = _ServerStatePayload(
                metadata=_MetadataStatePayload(
                    timestamp=1000,
                    title="Song",
                    artwork_url="https://example.com/art.jpg",
                )
            )
            provider.on_metadata(payload)
            await covers_are_done(provider)
            assert ledfx.now_playing.get_current().artwork is not None
            ledfx.events.fired.clear()

            # Same metadata again
            provider.on_metadata(payload)
            await covers_are_done(provider)

        from ledfx.events import Event

        artwork_events = [
            e
            for e in ledfx.events.fired
            if e.event_type == Event.NOW_PLAYING_ARTWORK_CHANGED
        ]
        assert len(artwork_events) == 0

    async def test_different_artwork_url_sent(
        self,
        provider: SendspinNowPlayingProvider,
        ledfx: _DummyLedFx,
        url_downloads: _UrlDownloads,
    ) -> None:
        url_downloads.allow()
        buf = io.BytesIO()
        Image.new("RGB", (4, 4), color="red").save(buf, format="PNG")
        test_png = buf.getvalue()

        with patch.object(
            ledfx.now_playing,
            "_download_image",
            return_value=(test_png, "image/png"),
        ):
            payload1 = _ServerStatePayload(
                metadata=_MetadataStatePayload(
                    timestamp=1000,
                    title="Song",
                    artwork_url="https://example.com/art1.jpg",
                )
            )
            provider.on_metadata(payload1)
            await covers_are_done(provider)
            ledfx.events.fired.clear()

            payload2 = _ServerStatePayload(
                metadata=_MetadataStatePayload(
                    timestamp=2000,
                    title="Song",
                    artwork_url="https://example.com/art2.jpg",
                )
            )
            provider.on_metadata(payload2)
            await covers_are_done(provider)

        state = ledfx.now_playing.get_current()
        assert state.artwork is not None
        assert state.artwork.url == "https://example.com/art2.jpg"


async def test_streamed_album_gradient(
    provider: SendspinNowPlayingProvider, ledfx: _DummyLedFx, tmp_path: Path
) -> None:
    ledfx.config_dir = str(tmp_path)
    service = ledfx.now_playing
    service.gradient_enabled = True
    image = Image.new("RGB", (64, 64), "red")
    image.paste("blue", (0, 0, 32, 64))
    buf = io.BytesIO()
    image.save(buf, format="JPEG")
    frame = buf.getvalue()
    with patch.object(service, "apply_gradient_to_virtuals") as apply:
        provider.on_artwork(1, frame)
        await covers_are_done(provider)
        assert service.get_current().artwork is None
        provider.on_artwork(0, frame)
        await covers_are_done(provider)
        provider.on_metadata(_ServerStatePayload(_MetadataStatePayload(title="A")))
        provider.on_artwork(0, frame)
        await covers_are_done(provider)
        state = service.get_current()
        assert state.artwork is not None
        assert state.artwork.width == 64
        assert state.current_gradient
        apply.assert_called_once()
        provider.on_metadata(_ServerStatePayload(_MetadataStatePayload(title="B")))
        assert state.artwork.width == 64
        assert state.current_gradient
        provider.on_artwork(0, b"")
        await covers_are_done(provider)
        assert state.artwork is None
        assert state.current_gradient is None
        assert state.metadata is not None
        assert state.metadata.title == "B"
        provider.on_artwork(0, frame)
        await covers_are_done(provider)
        assert apply.call_count == 2


@pytest.mark.parametrize("first_url", [None, "https://example.com/a.jpg"])
@pytest.mark.parametrize("sends_empty_url", [False, True])
async def test_streamed_cover_stays_until_the_channel_replaces_it(
    provider: SendspinNowPlayingProvider,
    ledfx: _DummyLedFx,
    tmp_path: Path,
    first_url: str | None,
    sends_empty_url: bool,
    url_downloads: _UrlDownloads,
) -> None:
    """Tracks of one album share one frame: the server does not send it again."""
    ledfx.config_dir = str(tmp_path)
    url_downloads.hold()
    service = ledfx.now_playing

    async def stream_cover(color: str) -> bytes:
        image = Image.new("RGB", (64, 64), color)
        image.paste("white", (0, 0, 32, 64))
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        provider.on_artwork(0, buf.getvalue())
        assert provider._worker
        await provider._worker
        return buf.getvalue()

    def next_track(title: str) -> None:
        metadata = _MetadataStatePayload(title=title)
        if sends_empty_url:
            metadata.artwork_url = None
        provider.on_metadata(_ServerStatePayload(metadata))

    with patch.object(service, "_download_image") as download:
        provider.on_metadata(
            _ServerStatePayload(
                _MetadataStatePayload(title="A", album="X", artwork_url=first_url)
            )
        )
        shared = await stream_cover("red")
        state = service.get_current()
        cover, gradient = state.artwork, state.current_gradient
        assert cover and cover.cache_key and gradient
        ledfx.events.fired.clear()

        for title in ("B", "C", "D"):
            next_track(title)
            assert state.metadata and state.metadata.title == title
            assert state.artwork is cover
            assert state.current_gradient == gradient
            assert provider._fallback is None
        assert Path(cover.cache_key).read_bytes() == shared
        assert not any(
            e.event_type
            in (Event.NOW_PLAYING_ARTWORK_CHANGED, Event.NOW_PLAYING_GRADIENT_CHANGED)
            for e in ledfx.events.fired
        )

        replacement = await stream_cover("blue")
        assert state.artwork is not cover
        assert Path(cover.cache_key).read_bytes() == replacement
        assert state.current_gradient != gradient
        download.assert_not_called()


def encoded(image_format: str, width: int = 8, height: int = 8) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), "teal").save(buf, format=image_format)
    return buf.getvalue()


@pytest.mark.parametrize(
    ("frame", "shown"),
    [
        pytest.param(encoded("JPEG"), True, id="jpeg"),
        pytest.param(encoded("PNG", 512, 512), True, id="largest"),
        pytest.param(encoded("PNG", 513, 8), False, id="too wide"),
        pytest.param(encoded("PNG", 8, 513), False, id="too high"),
        pytest.param(encoded("GIF"), False, id="gif"),
        pytest.param(encoded("WEBP"), False, id="webp"),
        pytest.param(encoded("BMP"), False, id="bmp"),
    ],
)
async def test_only_the_covers_ledfx_asked_for_are_shown(
    provider: SendspinNowPlayingProvider,
    ledfx: _DummyLedFx,
    tmp_path: Path,
    frame: bytes,
    shown: bool,
) -> None:
    """The client asks for a JPEG of 512 x 512 at most."""
    ledfx.config_dir = str(tmp_path)

    provider.on_artwork(0, frame)
    await covers_are_done(provider)

    assert (ledfx.now_playing.get_current().artwork is not None) == shown


@pytest.mark.parametrize("too_long", [False, True])
async def test_a_frame_over_the_size_limit_is_dropped(
    provider: SendspinNowPlayingProvider,
    ledfx: _DummyLedFx,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    too_long: bool,
) -> None:
    ledfx.config_dir = str(tmp_path)
    frame = encoded("PNG")
    monkeypatch.setattr(
        "ledfx.nowplaying.providers.sendspin.MAX_IMAGE_SIZE_BYTES",
        len(frame) - too_long,
    )

    provider.on_artwork(0, frame)
    await covers_are_done(provider)

    assert (ledfx.now_playing.get_current().artwork is None) == too_long


async def test_a_cover_is_read_on_one_of_the_two_picture_threads(
    provider: SendspinNowPlayingProvider,
    ledfx: _DummyLedFx,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each thread that reads covers keeps the memory of its largest one."""
    read_on: list[str] = []

    def prepare(source_id: str, data: bytes, content_type: str) -> None:
        read_on.append(threading.current_thread().name)

    monkeypatch.setattr(ledfx.now_playing, "prepare_artwork", prepare)
    provider.on_artwork(0, encoded("JPEG"))
    await covers_are_done(provider)

    assert [name.partition("_")[0] for name in read_on] == ["Pictures"]


async def test_a_stop_does_not_wait_for_a_cover_server(
    provider: SendspinNowPlayingProvider, ledfx: _DummyLedFx
) -> None:
    """LedFx's stop cancels every task, then waits for its executor's work."""
    loop = asyncio.get_running_loop()
    executor = ThreadPoolExecutor()
    loop.set_default_executor(executor)
    downloading = asyncio.Event()
    server_answers = threading.Event()

    def download(url: str) -> tuple[bytes, str]:
        loop.call_soon_threadsafe(downloading.set)
        server_answers.wait(10)
        raise _NOT_THERE

    with patch.object(ledfx.now_playing, "_download_image", download):
        provider.on_metadata(
            _ServerStatePayload(
                _MetadataStatePayload(title="A", artwork_url="https://example.com/a")
            )
        )
        try:
            await asyncio.wait_for(downloading.wait(), 5)
            tasks = asyncio.all_tasks() - {asyncio.current_task()}
            for task in tasks:
                task.cancel()
            await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), 2)
            with ThreadPoolExecutor(1) as another_thread:
                stopped = loop.run_in_executor(another_thread, executor.shutdown)
                done, _ = await asyncio.wait([stopped], timeout=2)
                server_answers.set()
            assert done
        finally:
            server_answers.set()


@pytest.mark.parametrize("reset", ["empty", "track"])
async def test_streamed_art_supersedes_pending_url(
    provider: SendspinNowPlayingProvider,
    ledfx: _DummyLedFx,
    tmp_path: Path,
    reset: str,
    url_downloads: _UrlDownloads,
) -> None:
    ledfx.config_dir = str(tmp_path)
    url_downloads.hold()
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "green").save(buf, format="JPEG")
    with patch.object(ledfx.now_playing, "_download_image") as download:
        provider.on_metadata(
            _ServerStatePayload(
                _MetadataStatePayload(
                    title="A", artwork_url="https://example.com/a.jpg"
                )
            )
        )
        provider.on_artwork(0, buf.getvalue())
        assert provider._worker is not None
        await provider._worker
        fallback_after_frame = provider._fallback
        assert fallback_after_frame is None
        artwork = ledfx.now_playing.get_current().artwork
        assert artwork is not None
        assert artwork.url is None
        download.assert_not_called()
        url_downloads.allow()
        if reset == "empty":
            provider.on_artwork(0, b"")
        else:
            provider.on_metadata(
                _ServerStatePayload(
                    _MetadataStatePayload(
                        title="B", artwork_url="https://example.com/b.jpg"
                    )
                )
            )
        assert (ledfx.now_playing.get_current().artwork is None) == (reset == "empty")
        download.return_value = (buf.getvalue(), "image/jpeg")
        fallback = provider._fallback
        assert fallback is not None
        await fallback
        artwork = ledfx.now_playing.get_current().artwork
        assert artwork is not None
        assert (
            artwork.url == f"https://example.com/{'a' if reset == 'empty' else 'b'}.jpg"
        )


@pytest.mark.parametrize("early_cover", ["shared", "combined"])
async def test_retained_stream_beats_metadata_url(
    provider: SendspinNowPlayingProvider,
    ledfx: _DummyLedFx,
    tmp_path: Path,
    early_cover: str,
    url_downloads: _UrlDownloads,
) -> None:
    ledfx.config_dir = str(tmp_path)
    url_downloads.hold()
    service = ledfx.now_playing

    def jpeg(color: str) -> bytes:
        buf = io.BytesIO()
        Image.new("RGB", (64, 64), color).save(buf, format="JPEG")
        return buf.getvalue()

    def metadata(title: str, album: str) -> None:
        provider.on_metadata(
            _ServerStatePayload(
                _MetadataStatePayload(
                    title=title, artwork_url=f"https://example.com/{album}.jpg"
                )
            )
        )

    with patch.object(
        service, "_download_image", return_value=(jpeg("green"), "image/jpeg")
    ) as download:
        metadata("First", "a")
        provider.on_artwork(0, jpeg("red"))
        assert provider._worker
        await provider._worker
        if early_cover != "shared":
            provider.on_artwork(0, jpeg("blue"))
            await provider._worker
            metadata("First", "a")  # as each progress update repeats
        current = service.get_current().artwork
        assert current and current.url is None
        url_downloads.allow()
        ledfx.events.fired.clear()
        metadata("Second", "a" if early_cover == "shared" else "b")
        if provider._fallback:
            await provider._fallback
        download.assert_not_called()
        assert service.get_current().artwork is current
        assert not any(
            e.event_type == Event.NOW_PLAYING_ARTWORK_CHANGED
            for e in ledfx.events.fired
        )
        metadata("Third", "c")
        assert provider._fallback
        await provider._fallback
        download.assert_called_once_with("https://example.com/c.jpg")


@pytest.mark.parametrize("early", [False, True])
@pytest.mark.parametrize("wait_for_cover", [False, True])
async def test_first_cover_without_url_belongs_to_first_track(
    provider: SendspinNowPlayingProvider,
    ledfx: _DummyLedFx,
    tmp_path: Path,
    early: bool,
    wait_for_cover: bool,
) -> None:
    ledfx.config_dir = str(tmp_path)
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(buf, format="PNG")
    first = _ServerStatePayload(_MetadataStatePayload(title="A"))
    if not early:
        provider.on_metadata(first)
    provider.on_artwork(0, buf.getvalue())
    assert provider._worker
    if wait_for_cover:
        await provider._worker
    if early:
        provider.on_metadata(first)
    url = "https://example.com/b.png"
    with patch.object(
        ledfx.now_playing, "_download_image", return_value=(buf.getvalue(), "image/png")
    ) as fetch:
        provider.on_metadata(
            _ServerStatePayload(_MetadataStatePayload(title="B", artwork_url=url))
        )
        await provider._worker
        assert provider._fallback
        await provider._fallback
        fetch.assert_called_once_with(url)
        art = ledfx.now_playing.get_current().artwork
        assert art and art.url == url


@pytest.mark.parametrize("order", ["early", "late", "after_clear", "clear_then_url"])
async def test_queued_frames_keep_metadata_order(
    provider: SendspinNowPlayingProvider,
    ledfx: _DummyLedFx,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    order: str,
    url_downloads: _UrlDownloads,
) -> None:
    ledfx.config_dir = str(tmp_path)
    url_downloads.hold()
    monkeypatch.setattr(ledfx, "loop", asyncio.get_running_loop(), raising=False)

    def frame(color: str) -> bytes:
        buf = io.BytesIO()
        Image.new("RGB", (8, 8), color).save(buf, format="PNG")
        return buf.getvalue()

    def metadata(title: str, url: str | None) -> None:
        provider.on_metadata(
            _ServerStatePayload(_MetadataStatePayload(title=title, artwork_url=url))
        )

    # Queue the entire burst before allowing the core loop to run.
    blue = frame("blue")
    with patch.object(
        ledfx.now_playing, "_download_image", return_value=(frame("green"), "image/png")
    ) as fetch:
        if order == "after_clear":
            provider.on_artwork(0, b"")
            metadata("A", None)
        elif order == "early":
            provider.on_artwork(0, frame("red"))
            metadata("A", "https://example.com/a")
        else:
            metadata("A", "https://example.com/a")
            provider.on_artwork(0, frame("red"))
        if order == "clear_then_url":
            await asyncio.sleep(0)
            assert provider._worker
            await provider._worker
            provider.on_artwork(0, b"")
        if order in ("late", "clear_then_url"):
            metadata("B", "https://example.com/b")
        provider.on_artwork(0, blue)
        if order in ("early", "after_clear"):
            metadata("B", "https://example.com/b")
        await asyncio.sleep(0)
        assert provider._worker
        await provider._worker
        assert provider._fallback is None
        fetch.assert_not_called()
        art = ledfx.now_playing.get_current().artwork
        assert art and art.cache_key
        assert Path(art.cache_key).read_bytes() == blue
        url_downloads.allow()
        metadata("C", "https://example.com/c")
        await asyncio.sleep(0)
        fallback = provider._fallback
        assert fallback
        await fallback
        fetch.assert_called_once_with("https://example.com/c")


@pytest.mark.parametrize(
    "case",
    ["clear_http", "clear_tracks", "late_copy", "progress", "shared", "same_title"],
)
async def test_previous_cover_does_not_claim_next_url(
    provider: SendspinNowPlayingProvider,
    ledfx: _DummyLedFx,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
    url_downloads: _UrlDownloads,
) -> None:
    ledfx.config_dir = str(tmp_path)
    if case in ("progress", "shared"):
        url_downloads.hold()
    monkeypatch.setattr(ledfx, "loop", asyncio.get_running_loop(), raising=False)
    service = ledfx.now_playing
    a, b, c = (f"https://example.com/{key}" for key in "abc")

    def frame(color: str) -> bytes:
        buf = io.BytesIO()
        Image.new("RGB", (8, 8), color).save(buf, format="PNG")
        return buf.getvalue()

    def meta(title: str, url: str | None, artist: str = "One") -> None:
        provider.on_metadata(
            _ServerStatePayload(
                _MetadataStatePayload(title=title, artist=artist, artwork_url=url)
            )
        )

    async def drain() -> None:
        await asyncio.sleep(0)
        if provider._worker:
            await provider._worker
        if provider._fallback:
            await provider._fallback

    red, green = frame("red"), frame("green")
    with patch.object(
        service, "_download_image", return_value=(red, "image/png")
    ) as fetch:
        if case in ("clear_http", "late_copy"):
            meta("A", a)
            if case == "clear_http":
                provider.on_artwork(0, b"")
            await drain()
            fetch.assert_called_once_with(a)
        elif case == "clear_tracks":
            provider.on_artwork(0, b"")
            meta("A", None)
        elif case in ("progress", "shared"):
            meta("A", a)
            provider.on_artwork(0, red)
        if case == "progress":
            meta("A", a)
            provider.on_artwork(0, red)
        elif case == "shared":
            await drain()
            meta("B", b)
            provider.on_artwork(0, frame("purple"))
            meta("B2", b)
            provider.on_artwork(0, frame("blue"))
        elif case == "late_copy":
            provider.on_artwork(0, red)
        else:
            meta("B", None)
            provider.on_artwork(0, frame("blue"))
        await drain()
        current = service.get_current().artwork
        assert current and current.url is None
        fetch.reset_mock()
        url_downloads.allow()
        fetch.return_value = (green, "image/png")
        meta("B" if case == "same_title" else "C", c, "Two")
        await drain()
        fetch.assert_called_once_with(c)
        art = service.get_current().artwork
        assert art and art.url == c and art.cache_key
        assert Path(art.cache_key).read_bytes() == green


async def test_failed_early_cover_leaves_platform_source_active(
    provider: SendspinNowPlayingProvider,
    ledfx: _DummyLedFx,
    tmp_path: Path,
) -> None:
    ledfx.config_dir = str(tmp_path)
    service = ledfx.now_playing
    old = TrackMetadata(source_id="smtc", title="Old")
    with patch.object(service._art_resolver, "on_track_changed"):
        service.set_metadata("smtc", old)
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "blue").save(buf, format="PNG")
    with (
        patch.object(service._art_resolver, "cancel_pending") as cancel,
        patch("os.replace", side_effect=OSError("disk full")),
    ):
        provider.on_artwork(0, buf.getvalue())
        assert provider._worker
        await provider._worker
        cancel.assert_not_called()
        assert service.get_current().metadata is old
        assert service.get_current().active_source_id == "smtc"
    provider.on_artwork(0, buf.getvalue())
    await provider._worker
    assert service.get_current().active_source_id == SOURCE_ID


@pytest.mark.parametrize("valid", [False, True])
async def test_coalesced_clear_retries_only_if_frame_invalid(
    provider: SendspinNowPlayingProvider,
    ledfx: _DummyLedFx,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    valid: bool,
    url_downloads: _UrlDownloads,
) -> None:
    ledfx.config_dir = str(tmp_path)
    if valid:
        url_downloads.hold()
    monkeypatch.setattr(ledfx, "loop", asyncio.get_running_loop(), raising=False)
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "blue").save(buf, format="PNG")
    url = "https://example.com/a"
    with patch.object(
        ledfx.now_playing, "_download_image", return_value=(buf.getvalue(), "image/png")
    ) as fetch:
        provider.on_metadata(
            _ServerStatePayload(_MetadataStatePayload(title="A", artwork_url=url))
        )
        provider.on_artwork(0, b"")
        provider.on_artwork(0, buf.getvalue() if valid else b"bad")
        await asyncio.sleep(0)
        assert provider._worker
        await provider._worker
        if provider._fallback:
            await provider._fallback
        assert fetch.call_count == (0 if valid else 1)
        art = ledfx.now_playing.get_current().artwork
        assert art and art.url == (None if valid else url)


def _tells(provider: SendspinNowPlayingProvider, title: str, url: str | None) -> None:
    provider.on_metadata(
        _ServerStatePayload(_MetadataStatePayload(title=title, artwork_url=url))
    )


def _png_broken_in_the_middle() -> bytes:
    """The part with the pixels says that it is shorter than it is, so that Pillow
    takes pixels for the name of the next part."""
    data = bytearray(encoded("PNG"))
    data[data.index(b"IDAT") - 1] -= 6
    return bytes(data)


_A = "https://example.com/a.png"
_B = "https://example.com/b.png"
_UNUSABLE_FRAMES = [
    pytest.param(b"broken", id="broken"),
    pytest.param(encoded("PNG")[:-30], id="breaks off"),
    pytest.param(_png_broken_in_the_middle(), id="broken in the middle"),
    pytest.param(encoded("PNG", 513, 8), id="too wide"),
    pytest.param(encoded("GIF"), id="gif"),
    pytest.param(jpeg_with_scans(31), id="too many scans"),
    pytest.param(encoded("PNG") + bytes(2000), id="too large"),
]


@pytest.fixture
def _covers_up_to_2000_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sendspin, "MAX_IMAGE_SIZE_BYTES", 2000)


@pytest.mark.usefixtures("_covers_up_to_2000_bytes")
@pytest.mark.parametrize("before_its_track", [False, True])
@pytest.mark.parametrize("frame", _UNUSABLE_FRAMES)
async def test_a_streamed_cover_that_is_no_use_takes_the_old_one_off(
    provider: SendspinNowPlayingProvider,
    ledfx: _DummyLedFx,
    frame: bytes,
    before_its_track: bool,
) -> None:
    service = ledfx.now_playing
    _tells(provider, "A", None)
    provider.on_artwork(0, encoded("PNG"))
    await covers_are_done(provider)
    assert service.get_current().artwork

    if before_its_track:
        provider.on_artwork(0, frame)
        await covers_are_done(provider)
    _tells(provider, "B", None)
    if not before_its_track:
        provider.on_artwork(0, frame)
        await covers_are_done(provider)

    state = service.get_current()
    assert state.artwork is None
    assert state.current_gradient is None
    assert state.metadata and state.metadata.title == "B"
    provider.on_artwork(0, encoded("PNG"))
    await covers_are_done(provider)
    assert state.artwork


async def test_the_url_gets_its_turn_when_the_streamed_cover_is_no_use(
    provider: SendspinNowPlayingProvider,
    ledfx: _DummyLedFx,
    url_downloads: _UrlDownloads,
) -> None:
    url_downloads.hold()
    service = ledfx.now_playing
    _tells(provider, "A", _A)
    provider.on_artwork(0, encoded("PNG"))
    assert provider._worker
    await provider._worker
    url_downloads.allow()

    with patch.object(
        service, "_download_image", return_value=(encoded("JPEG"), "image/jpeg")
    ) as download:
        provider.on_artwork(0, b"broken")
        await covers_are_done(provider)
        await covers_are_done(provider)  # the frame's refusal asked for the URL

        download.assert_called_once_with(_A)
        artwork = service.get_current().artwork
        assert artwork and artwork.url == _A
        # This one is right for the track, whatever the stream sends.
        provider.on_artwork(0, b"broken")
        await covers_are_done(provider)
        assert service.get_current().artwork is artwork


_NO_USE = [
    pytest.param(_NOT_THERE, id="not downloaded"),
    pytest.param((b"broken", "image/png"), id="broken"),
]


@pytest.mark.parametrize("answer", _NO_USE)
async def test_a_url_that_is_no_use_takes_the_last_urls_cover_off(
    provider: SendspinNowPlayingProvider,
    ledfx: _DummyLedFx,
    url_downloads: _UrlDownloads,
    answer: tuple[bytes, str] | NotReady,
) -> None:
    url_downloads.allow()
    service = ledfx.now_playing

    def download(url: str) -> tuple[bytes, str]:
        return _gives((encoded("PNG"), "image/png") if url == _A else answer)(url)

    async def play(title: str, url: str) -> None:
        _tells(provider, title, url)
        await covers_are_done(provider)

    with patch.object(service, "_download_image", download):
        await play("A", _A)
        assert service.get_current().artwork
        await play("B", _B)
        assert service.get_current().artwork is None
        # Now B's URL waits for its next try, which must not keep A's cover on.
        await play("A", _A)
        assert service.get_current().artwork
        await play("B", _B)
        assert service.get_current().artwork is None


async def test_a_second_url_that_is_no_use_leaves_the_tracks_cover_on(
    provider: SendspinNowPlayingProvider,
    ledfx: _DummyLedFx,
    url_downloads: _UrlDownloads,
) -> None:
    url_downloads.allow()
    service = ledfx.now_playing
    with patch.object(
        service, "_download_image", return_value=(encoded("PNG"), "image/png")
    ) as download:
        _tells(provider, "A", _A)
        await covers_are_done(provider)
        cover = service.get_current().artwork
        assert cover
        download.side_effect = _NOT_THERE
        _tells(provider, "A", f"{_A}?again")
        await covers_are_done(provider)
        assert download.call_count == 2
    assert service.get_current().artwork is cover


def _plays_elsewhere(service: NowPlayingService) -> None:
    """Sendspin's song has been paused for long, and Spotify plays, with its cover."""
    service._make_room()
    song = TrackMetadata(source_id="spotify", title="Elsewhere", playing=True)
    service.set_metadata("spotify", song)
    cover = service.prepare_artwork("spotify", encoded("JPEG"), "image/jpeg")
    assert cover is not None
    assert service.publish_artwork(cover)


def _tells_paused(provider: SendspinNowPlayingProvider, title: str, url: str) -> None:
    track = TrackMetadata(SOURCE_ID, title=title, artwork_url=url, playing=False)
    provider._apply_metadata(track, provider._epoch)


def _shows(service: NowPlayingService) -> tuple[str | None, str | None]:
    """The source of the song, and that of the cover."""
    state = service.get_current()
    artwork = state.artwork
    return state.active_source_id, None if artwork is None else artwork.source_id


@pytest.mark.parametrize("server_tells", [True, False])
@pytest.mark.parametrize(
    ("url", "answer", "frame"),
    [
        pytest.param(_A, (encoded("PNG"), "image/png"), None, id="url"),
        pytest.param(_A, _NOT_THERE, encoded("PNG"), id="streamed"),
        pytest.param(None, _NOT_THERE, encoded("PNG"), id="streamed without a url"),
    ],
)
async def test_a_song_that_shows_again_has_its_own_cover(
    provider: SendspinNowPlayingProvider,
    ledfx: _DummyLedFx,
    url_downloads: _UrlDownloads,
    url: str | None,
    answer: tuple[bytes, str] | NotReady,
    frame: bytes | None,
    server_tells: bool,
) -> None:
    """The server streams it only once."""
    service = ledfx.now_playing
    url_downloads.allow()
    with patch.object(service, "_download_image", side_effect=_gives(answer)):
        _tells(provider, "On LedFx", url)
        if frame is not None:
            provider.on_artwork(0, frame)
        await covers_are_done(provider)
        _plays_elsewhere(service)
        assert _shows(service) == ("spotify", "spotify")

        if server_tells:
            _tells(provider, "On LedFx", url)
        else:
            service.clear("spotify")
        await covers_are_done(provider)
    assert _shows(service) == (SOURCE_ID, SOURCE_ID)


@pytest.mark.parametrize("url", [None, _A])
async def test_a_song_without_a_cover_does_not_keep_another_sources(
    provider: SendspinNowPlayingProvider,
    ledfx: _DummyLedFx,
    url_downloads: _UrlDownloads,
    url: str | None,
) -> None:
    service = ledfx.now_playing
    url_downloads.allow()
    with patch.object(service, "_download_image", side_effect=_NOT_THERE):
        _tells(provider, "On LedFx", url)
        await covers_are_done(provider)
        _plays_elsewhere(service)
        _tells(provider, "On LedFx", url)
        await covers_are_done(provider)
    assert _shows(service) == (SOURCE_ID, None)


@pytest.mark.parametrize("streamed", [True, False])
async def test_the_next_song_loads_while_another_source_shows(
    provider: SendspinNowPlayingProvider,
    ledfx: _DummyLedFx,
    url_downloads: _UrlDownloads,
    streamed: bool,
) -> None:
    """Its cover comes before it plays, and shows with it."""
    service = ledfx.now_playing
    url_downloads.allow()
    answer = _NOT_THERE if streamed else (encoded("PNG", 9), "image/png")
    with patch.object(service, "_download_image", side_effect=_gives(answer)):
        _tells(provider, "First", _A)
        if streamed:
            provider.on_artwork(0, encoded("PNG"))
        await covers_are_done(provider)
        _tells_paused(provider, "First", _A)
        _plays_elsewhere(service)

        if streamed:
            provider.on_artwork(0, encoded("PNG", 9))
            await covers_are_done(provider)
        _tells_paused(provider, "Next", _B)
        await covers_are_done(provider)
        assert _shows(service) == ("spotify", "spotify")

        _tells(provider, "Next", _B)
        await covers_are_done(provider)
    assert _shows(service) == (SOURCE_ID, SOURCE_ID)
    artwork = service.get_current().artwork
    assert artwork is not None
    assert artwork.width == 9


@pytest.mark.parametrize("third", [b"", b"broken"])
@pytest.mark.parametrize("cover_first", [False, True])
async def test_covers_stay_right_after_a_track_without_one(
    provider: SendspinNowPlayingProvider,
    ledfx: _DummyLedFx,
    url_downloads: _UrlDownloads,
    cover_first: bool,
    third: bytes,
) -> None:
    """The server streams its covers, before or after each track, and tells URLs that
    only it can reach."""
    url_downloads.allow()
    service = ledfx.now_playing
    frames = [encoded("PNG", width) for width in (10, 20, 30, 40, 50)]
    frames[2] = third
    shown: list[int | None] = []

    async def stream(frame: bytes) -> None:
        provider.on_artwork(0, frame)
        if provider._worker:
            await provider._worker

    with patch.object(service, "_download_image", side_effect=_NOT_THERE):
        for number, frame in enumerate(frames):
            if cover_first:
                await stream(frame)
            _tells(provider, f"Track {number}", f"https://example.com/{number}.png")
            await covers_are_done(provider)
            if not cover_first:
                await stream(frame)
            artwork = service.get_current().artwork
            shown.append(artwork.width if artwork else None)
    assert shown == [10, 20, None, 40, 50]


@pytest.mark.parametrize("early", [False, True])
@pytest.mark.parametrize("answer", _NO_USE)
async def test_a_url_that_is_no_use_leaves_the_tracks_own_cover_on(
    provider: SendspinNowPlayingProvider,
    ledfx: _DummyLedFx,
    url_downloads: _UrlDownloads,
    answer: tuple[bytes, str] | NotReady,
    early: bool,
) -> None:
    """Some servers stream covers, and tell URLs that only they can reach."""
    url_downloads.hold()
    service = ledfx.now_playing
    with patch.object(
        service, "_download_image", side_effect=_gives(answer)
    ) as download:
        _tells(provider, "A", _A)
        provider.on_artwork(0, encoded("PNG"))
        assert provider._worker
        await provider._worker
        if early:
            provider.on_artwork(0, encoded("JPEG"))
            await provider._worker
        _tells(provider, "B", _B)
        if not early:
            provider.on_artwork(0, encoded("JPEG"))
            await provider._worker
        cover = service.get_current().artwork
        assert cover
        url_downloads.allow()
        # The same track, at another address
        _tells(provider, "B", f"{_B}?again")
        await covers_are_done(provider)
        download.assert_called_once_with(f"{_B}?again")
    assert service.get_current().artwork is cover


async def test_audio_thread_coalesces_frames_before_core_dispatch(
    provider: SendspinNowPlayingProvider,
    ledfx: _DummyLedFx,
    tmp_path: Path,
) -> None:
    ledfx.config_dir = str(tmp_path)
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "blue").save(buf, format="PNG")
    with patch.object(provider, "_dispatch") as dispatch:
        provider.on_artwork(1, b"wrong channel")
        dispatch.assert_not_called()
        for _ in range(50):
            provider.on_artwork(0, b"old")
        provider.on_artwork(0, buf.getvalue())
        dispatch.assert_called_once()
        dispatch.call_args.args[0]()
    await covers_are_done(provider)
    art = ledfx.now_playing.get_current().artwork
    assert art and art.cache_key
    assert Path(art.cache_key).read_bytes() == buf.getvalue()
    # A delayed channel clear from before disconnect must not clear new art.
    with patch.object(provider, "_dispatch") as dispatch:
        provider.on_artwork(0, b"")
        delayed = dispatch.call_args.args[0]
    provider.clear()
    provider.on_artwork(0, buf.getvalue())
    delayed()
    await covers_are_done(provider)
    assert ledfx.now_playing.get_current().artwork


async def test_failed_storage_keeps_fallback_and_allows_retry(
    provider: SendspinNowPlayingProvider,
    ledfx: _DummyLedFx,
    tmp_path: Path,
    url_downloads: _UrlDownloads,
) -> None:
    url_downloads.hold()
    ledfx.config_dir = None  # nowhere to store a cover
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "green").save(buf, format="JPEG")
    provider.on_metadata(
        _ServerStatePayload(
            _MetadataStatePayload(title="A", artwork_url="https://example.com/a.jpg")
        )
    )
    provider.on_artwork(0, buf.getvalue())
    assert provider._worker is not None
    await provider._worker
    assert ledfx.now_playing.get_current().artwork is None
    assert provider._fallback is not None
    ledfx.config_dir = str(tmp_path)
    provider.on_artwork(0, buf.getvalue())
    await provider._worker
    artwork = ledfx.now_playing.get_current().artwork
    assert artwork is not None
    assert artwork.cache_key
    assert provider._fallback is None


async def test_core_loop_owns_publication_and_disconnect(
    provider: SendspinNowPlayingProvider,
    ledfx: _DummyLedFx,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(ledfx, "loop", loop, raising=False)
    ledfx.config_dir = str(tmp_path)
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "blue").save(buf, format="PNG")
    threads = []
    published = asyncio.Event()
    publish = ledfx.now_playing.publish_artwork

    def observe(cover: PreparedArtwork, *, activate: bool = False) -> bool:
        threads.append(threading.get_ident())
        result = publish(cover, activate=activate)
        published.set()
        return result

    def send() -> None:
        provider.on_metadata(_ServerStatePayload(_MetadataStatePayload(title="A")))
        provider.on_artwork(0, buf.getvalue())
        provider.on_metadata(_ServerStatePayload(_MetadataStatePayload(title="B")))

    with patch.object(ledfx.now_playing, "publish_artwork", observe):
        await asyncio.to_thread(send)
        # The sender can return before the loop drains its callback queue.
        await asyncio.wait_for(published.wait(), 3)
    state = ledfx.now_playing.get_current()
    assert threads == [threading.get_ident()]
    assert state.metadata and state.metadata.title == "B"
    assert state.artwork
    await asyncio.to_thread(provider.clear)
    drained = asyncio.Event()
    loop.call_soon(drained.set)
    await drained.wait()
    assert ledfx.now_playing.get_current().active_source_id is None


@pytest.mark.parametrize("disconnect", [False, True])
async def test_clear_revokes_prepared_cover(
    provider: SendspinNowPlayingProvider,
    ledfx: _DummyLedFx,
    tmp_path: Path,
    disconnect: bool,
) -> None:
    ledfx.config_dir = str(tmp_path)
    service = ledfx.now_playing
    loop = asyncio.get_running_loop()
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "blue").save(buf, format="PNG")
    prepare = service.prepare_artwork

    def clear_before_publish(
        source: str, data: bytes, mime: str
    ) -> PreparedArtwork | None:
        cover = prepare(source, data, mime)
        cleared = threading.Event()
        if disconnect:
            loop.call_soon_threadsafe(provider.clear)
        else:
            loop.call_soon_threadsafe(provider.on_artwork, 0, b"")
        # From Python 3.14 on, awaiting a thread that has already finished
        # goes on at once, ahead of what the thread queued on the loop.
        loop.call_soon_threadsafe(cleared.set)
        assert cleared.wait(5)
        return cover

    provider.on_metadata(_ServerStatePayload(_MetadataStatePayload(title="A")))
    with patch.object(service, "prepare_artwork", clear_before_publish):
        provider.on_artwork(0, buf.getvalue())
        assert provider._worker
        await provider._worker
    state = service.get_current()
    assert state.artwork is None
    assert (state.metadata is None) == disconnect
    assert not list(tmp_path.rglob("*.png"))


@pytest.mark.parametrize("url", [None, "https://example.com/b.png"])
async def test_latest_channel_frame_survives_track_change(
    provider: SendspinNowPlayingProvider,
    ledfx: _DummyLedFx,
    tmp_path: Path,
    url: str | None,
    url_downloads: _UrlDownloads,
) -> None:
    ledfx.config_dir = str(tmp_path)
    url_downloads.hold()
    service = ledfx.now_playing
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    release = threading.Event()
    prepare = service.prepare_artwork
    processed = []

    def blocked(
        source: str, data: bytes, mime: str, url: str | None = None
    ) -> PreparedArtwork | None:
        processed.append(data)
        loop.call_soon_threadsafe(started.set)
        assert release.wait(3)
        return prepare(source, data, mime, url)

    def frame(color: str) -> bytes:
        buf = io.BytesIO()
        Image.new("RGB", (8, 8), color).save(buf, format="PNG")
        return buf.getvalue()

    first, last = frame("red"), frame("blue")
    with (
        patch.object(service, "prepare_artwork", blocked),
        patch.object(service, "_download_image", return_value=(last, "image/png")),
        patch.object(
            service, "publish_artwork", wraps=service.publish_artwork
        ) as publish,
    ):
        provider.on_metadata(_ServerStatePayload(_MetadataStatePayload(title="A")))
        provider.on_artwork(0, first)
        try:
            await asyncio.wait_for(started.wait(), 2)
            provider.on_artwork(0, frame("purple"))
            provider.on_artwork(0, last)
            provider.on_metadata(
                _ServerStatePayload(_MetadataStatePayload(title="B", artwork_url=url))
            )
        finally:
            release.set()
        assert provider._worker is not None
        await provider._worker
        assert provider._fallback is None
        assert processed == [first, last]
        publish.assert_called_once()
        state = service.get_current()
        assert state.metadata is not None
        assert state.metadata.title == "B"
        assert state.artwork is not None
        assert state.artwork.url is None
        assert state.artwork.cache_key
        assert Path(state.artwork.cache_key).read_bytes() == last


@pytest.mark.parametrize("clear", [False, True])
async def test_shared_url_keeps_inflight_download(
    provider: SendspinNowPlayingProvider,
    ledfx: _DummyLedFx,
    tmp_path: Path,
    clear: bool,
) -> None:
    ledfx.config_dir = str(tmp_path)
    started = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()
    url = "https://example.com/album.png"

    def download(address: str) -> tuple[bytes, str]:
        assert address == url
        loop.call_soon_threadsafe(started.set)
        assert release.wait(5)
        if clear:
            raise _NOT_THERE
        buf = io.BytesIO()
        Image.new("RGB", (8, 8), "blue").save(buf, format="PNG")
        return buf.getvalue(), "image/png"

    with patch.object(
        ledfx.now_playing, "_download_image", side_effect=download
    ) as fetch:
        provider.on_metadata(
            _ServerStatePayload(_MetadataStatePayload(title="A", artwork_url=url))
        )
        try:
            await asyncio.wait_for(started.wait(), 3)
            if clear:
                provider.on_artwork(0, b"")
                provider.on_artwork(0, b"")
            provider.on_metadata(
                _ServerStatePayload(_MetadataStatePayload(title="B", artwork_url=url))
            )
        finally:
            release.set()
        assert provider._fallback is not None
        await provider._fallback
        fetch.assert_called_once_with(url)
        state = ledfx.now_playing.get_current()
        if clear:
            assert provider._downloads.has_to_wait(url)
            assert state.artwork is None
            return
        assert state.artwork and state.artwork.url == url
        assert state.metadata and state.metadata.title == "B"


async def test_ready_url_gets_a_turn_between_invalid_frames(
    provider: SendspinNowPlayingProvider, ledfx: _DummyLedFx, tmp_path: Path
) -> None:
    ledfx.config_dir = str(tmp_path)
    loop = asyncio.get_running_loop()
    blocked = asyncio.Event()
    release = threading.Event()
    ready = asyncio.Event()
    order = []
    start = provider._start_worker
    prepare = provider._prepare
    url = "https://example.com/art.png"
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "blue").save(buf, format="PNG")

    def observe_start(service: NowPlayingService) -> asyncio.Task[None]:
        if provider._ready:
            ready.set()
        return start(service)

    def observe_prepare(
        service: NowPlayingService,
        payload: bytes,
        mime: str | None,
        source: str | None,
    ) -> PreparedArtwork | None:
        order.append(source or payload)
        if payload == b"first":
            loop.call_soon_threadsafe(blocked.set)
            assert release.wait(5)
        return prepare(service, payload, mime, source)

    with (
        patch.object(provider, "_prepare", observe_prepare),
        patch.object(provider, "_start_worker", observe_start),
        patch.object(
            ledfx.now_playing,
            "_download_image",
            return_value=(buf.getvalue(), "image/png"),
        ),
    ):
        provider.on_metadata(
            _ServerStatePayload(_MetadataStatePayload(artwork_url=url))
        )
        provider.on_artwork(0, b"first")
        try:
            await asyncio.wait_for(blocked.wait(), 2)
            provider.on_artwork(0, b"next")
            await asyncio.wait_for(ready.wait(), 3)
        finally:
            release.set()
        assert provider._fallback is not None
        await provider._fallback
    assert order == [b"first", url, b"next"]
    artwork = ledfx.now_playing.get_current().artwork
    assert artwork is not None
    assert artwork.url == url


async def test_failed_url_backoff_is_independent_of_metadata_rate(
    provider: SendspinNowPlayingProvider,
    ledfx: _DummyLedFx,
    url_downloads: _UrlDownloads,
) -> None:
    url_downloads.allow()

    async def request(name: str) -> None:
        provider.on_metadata(
            _ServerStatePayload(
                _MetadataStatePayload(artwork_url=f"https://example.com/{name}.png")
            )
        )
        await covers_are_done(provider)

    with (
        patch("ledfx.nowplaying.cover_downloads.monotonic", return_value=100) as clock,
        patch.object(
            ledfx.now_playing, "_download_image", side_effect=_NOT_THERE
        ) as download,
    ):
        await request("a")
        await request("b")
        for _ in range(10):
            await request("a")
        assert download.call_count == 2
        clock.return_value = 105
        await request("a")
        assert download.call_count == 3
        clock.return_value = 164
        await request("a")
        assert download.call_count == 3
        clock.return_value = 165
        await request("a")
        assert download.call_count == 4


async def test_a_cover_that_keeps_failing_is_one_line_in_the_log(
    provider: SendspinNowPlayingProvider,
    url_downloads: _UrlDownloads,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    url_downloads.allow()
    # 127.0.0.1 stands in for a server on the network.
    blocked = [ipaddress.ip_network("192.0.2.0/24")]
    monkeypatch.setattr(security_utils, "ALWAYS_BLOCKED_IP_NETWORKS", blocked)
    monkeypatch.setattr("ledfx.nowplaying.cover_downloads._WAITS_S", (0.0,))
    async with FakeMusicAssistant() as server:
        url = f"http://127.0.0.1:{server.port}/imageproxy/gone"
        for _ in range(3):
            _tells(provider, "Song", url)
            await covers_are_done(provider)
        assert len(server.picture_requests) == 3
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1


@pytest.mark.parametrize("reuse_url", [False, True])
async def test_shared_url_and_superseded_preparation(
    provider: SendspinNowPlayingProvider,
    ledfx: _DummyLedFx,
    tmp_path: Path,
    reuse_url: bool,
) -> None:
    ledfx.config_dir = str(tmp_path)
    service = ledfx.now_playing
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    release = threading.Event()
    prepare = service.prepare_artwork

    def blocked(
        source: str, data: bytes, mime: str, url: str | None = None
    ) -> PreparedArtwork | None:
        prepared = prepare(source, data, mime, url)
        loop.call_soon_threadsafe(started.set)
        assert release.wait(5)
        return prepared

    def metadata(title: str, url: str | None) -> None:
        provider.on_metadata(
            _ServerStatePayload(_MetadataStatePayload(title=title, artwork_url=url))
        )

    def image(color: str) -> bytes:
        buf = io.BytesIO()
        Image.new("RGB", (8, 8), color).save(buf, format="PNG")
        return buf.getvalue()

    first = image("red")
    with patch.object(
        service, "_download_image", return_value=(first, "image/png")
    ) as download:
        metadata("A", "https://example.com/a.png")
        assert provider._fallback is not None
        await provider._fallback
        current = service.get_current().artwork
        assert current is not None
        assert current.cache_key is not None
        metadata("B", current.url)
        assert service.get_current().artwork is current
        assert download.call_count == 1
        download.return_value = (image("blue"), "image/png")
        with patch.object(service, "prepare_artwork", blocked):
            metadata("B", "https://example.com/b.png")
            try:
                await asyncio.wait_for(started.wait(), 3)
                download.side_effect = _NOT_THERE
                metadata("B", "https://example.com/c.png")
                if reuse_url:
                    metadata("C", "https://example.com/b.png")
            finally:
                release.set()
            assert provider._worker is not None
            await provider._worker
            await provider._fallback
        # It is B's cover too, but not C's, whose URL is no use.
        assert service.get_current().artwork is (None if reuse_url else current)
        assert Path(current.cache_key).read_bytes() == first
        assert list(Path(current.cache_key).parent.iterdir()) == [
            Path(current.cache_key)
        ]


async def test_superseded_download_finishes_before_next_request(
    provider: SendspinNowPlayingProvider, ledfx: _DummyLedFx
) -> None:
    started = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()
    requests = []

    def download(url: str) -> tuple[bytes, str]:
        requests.append(url)
        loop.call_soon_threadsafe(started.set)
        assert release.wait(5)
        raise _NOT_THERE

    def request(url: str) -> None:
        provider.on_metadata(
            _ServerStatePayload(_MetadataStatePayload(artwork_url=url))
        )

    with patch.object(ledfx.now_playing, "_download_image", download):
        request("https://example.com/a.png")
        try:
            await asyncio.wait_for(started.wait(), 3)
            request("https://example.com/b.png")
            await asyncio.sleep(0.6)
            assert requests == ["https://example.com/a.png"]
        finally:
            release.set()
        assert provider._fallback is not None
        await provider._fallback
        assert requests == ["https://example.com/a.png", "https://example.com/b.png"]
        request("https://example.com/a.png")
        assert provider._fallback is None


class TestSendspinProviderClear:
    def test_clear_resets_state(
        self, provider: SendspinNowPlayingProvider, ledfx: _DummyLedFx
    ):
        payload = _ServerStatePayload(
            metadata=_MetadataStatePayload(
                timestamp=1000,
                title="Song",
                artist="Artist",
            )
        )
        provider.on_metadata(payload)
        provider.clear()

        state = ledfx.now_playing.get_current()
        assert state.metadata is None
        assert state.active_source_id is None

    async def test_clear_resets_artwork_tracking(
        self,
        provider: SendspinNowPlayingProvider,
        ledfx: _DummyLedFx,
        url_downloads: _UrlDownloads,
    ) -> None:
        url_downloads.allow()
        payload = _ServerStatePayload(
            metadata=_MetadataStatePayload(
                timestamp=1000,
                title="Song",
                artwork_url="https://example.com/art.jpg",
            )
        )
        with patch.object(ledfx.now_playing, "_download_image", side_effect=_NOT_THERE):
            provider.on_metadata(payload)
            await covers_are_done(provider)
        provider.clear()

        assert provider._last_artwork_url is None


class TestHandOverToTheCoreLoop:
    """The stream's thread reports; everything it changes is the loop's."""

    @staticmethod
    async def _from_the_streams_thread(*reports: Callable[[], None]) -> None:
        def report() -> None:
            for one in reports:
                one()

        await asyncio.to_thread(report)

    async def test_the_message_is_read_where_it_arrives(
        self,
        provider: SendspinNowPlayingProvider,
        ledfx: _DummyLedFx,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(ledfx, "loop", asyncio.get_running_loop(), raising=False)
        read_on: set[int] = set()

        class Message:
            @property
            def metadata(self) -> _MetadataStatePayload:
                read_on.add(threading.get_ident())
                return _MetadataStatePayload(title="A")

        await self._from_the_streams_thread(lambda: provider.on_metadata(Message()))
        await asyncio.sleep(0)

        metadata = ledfx.now_playing.get_current().metadata
        assert metadata is not None and metadata.title == "A"
        assert threading.get_ident() not in read_on

    async def test_a_track_queued_before_a_disconnect_never_shows(
        self,
        provider: SendspinNowPlayingProvider,
        ledfx: _DummyLedFx,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(ledfx, "loop", asyncio.get_running_loop(), raising=False)
        track = _ServerStatePayload(_MetadataStatePayload(title="A"))

        with patch.object(ledfx.now_playing, "set_metadata") as set_metadata:
            # Both are queued before the loop gets to run the first.
            provider.on_metadata(track)
            provider.clear()
            await asyncio.sleep(0)

        set_metadata.assert_not_called()

    async def test_a_track_after_a_reconnect_shows(
        self,
        provider: SendspinNowPlayingProvider,
        ledfx: _DummyLedFx,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(ledfx, "loop", asyncio.get_running_loop(), raising=False)

        await self._from_the_streams_thread(
            provider.clear,
            lambda: provider.on_metadata(
                _ServerStatePayload(_MetadataStatePayload(title="B"))
            ),
        )
        await asyncio.sleep(0)

        metadata = ledfx.now_playing.get_current().metadata
        assert metadata is not None and metadata.title == "B"

    async def test_a_stopped_provider_leaves_the_next_streams_track(
        self,
        provider: SendspinNowPlayingProvider,
        ledfx: _DummyLedFx,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A stream whose thread didn't end in time still reports, and clears,
        after the stream that replaced it has started."""
        monkeypatch.setattr(ledfx, "loop", asyncio.get_running_loop(), raising=False)
        provider.stop()
        next_provider = SendspinNowPlayingProvider(ledfx)
        next_provider.on_metadata(
            _ServerStatePayload(_MetadataStatePayload(title="New"))
        )

        await self._from_the_streams_thread(
            lambda: provider.on_metadata(
                _ServerStatePayload(_MetadataStatePayload(title="Old"))
            ),
            lambda: provider.on_artwork(0, encoded("PNG")),
            provider.clear,
        )
        await asyncio.sleep(0)

        metadata = ledfx.now_playing.get_current().metadata
        assert metadata is not None and metadata.title == "New"
        assert provider._worker is None


class TestSendspinProviderNoLedfx:
    def test_no_now_playing_graceful(
        self, ledfx: _DummyLedFx, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Provider should not crash if ledfx has no now_playing."""
        monkeypatch.setattr(ledfx, "now_playing", None)
        provider = SendspinNowPlayingProvider(ledfx)
        payload = _ServerStatePayload(
            metadata=_MetadataStatePayload(
                timestamp=1000,
                title="Song",
            )
        )
        # Should not raise
        provider.on_metadata(payload)
        provider.clear()

    def test_missing_now_playing_attribute_graceful(self, ledfx: _DummyLedFx) -> None:
        """LedFxCore sets now_playing only in async_start; tolerate its absence."""
        del ledfx.now_playing
        provider = SendspinNowPlayingProvider(ledfx)
        payload = _ServerStatePayload(
            metadata=_MetadataStatePayload(
                timestamp=1000,
                title="Song",
            )
        )
        # Should not raise
        provider.on_metadata(payload)
        provider.clear()


async def test_a_waiting_song_goes_on_and_keeps_its_cover(
    provider: SendspinNowPlayingProvider,
    ledfx: _DummyLedFx,
    url_downloads: _UrlDownloads,
) -> None:
    service = ledfx.now_playing
    url_downloads.allow()
    answer = (encoded("PNG"), "image/png")
    with patch.object(
        service, "_download_image", side_effect=_gives(answer)
    ) as download:
        _tells(provider, "First", _A)
        await covers_are_done(provider)
        _tells_paused(provider, "First", _A)
        _plays_elsewhere(service)

        _tells_paused(provider, "First", _A)
        provider.on_position(7000)
        await covers_are_done(provider)
        download.assert_called_once()  # it has the cover
        waiting = service.state_of(SOURCE_ID)
        assert waiting.metadata is not None and waiting.metadata.position == 7

        provider.on_artwork(0, encoded("PNG", 9))  # comes before its song
        await covers_are_done(provider)
        _tells_paused(provider, "Next", _B)
        await covers_are_done(provider)
        download.assert_called_once()


async def test_a_waiting_song_that_is_told_again_keeps_its_streamed_cover(
    provider: SendspinNowPlayingProvider,
    ledfx: _DummyLedFx,
    url_downloads: _UrlDownloads,
) -> None:
    url_downloads.hold()
    service = ledfx.now_playing
    _tells_paused(provider, "First", _A)
    provider.on_artwork(0, encoded("PNG"))
    await covers_are_done(provider)
    _plays_elsewhere(service)
    _tells_paused(provider, "First", _A)
    assert provider._stream_art is sendspin._StreamArt.CURRENT
    assert service.state_of(SOURCE_ID).artwork is not None
