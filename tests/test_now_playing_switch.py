"""now_playing_enabled: which sources it switches, and when it takes effect."""

import asyncio
from collections.abc import Callable
from functools import partial
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from ledfx.assets import Assets
from ledfx.core import LedFxCore
from ledfx.events import (
    Event,
    Events,
    NowPlayingClearedEvent,
    Resource,
    ResourceChange,
    ResourceChangedEvent,
)
from ledfx.log_queue import LogQueue
from ledfx.nowplaying.models import TrackMetadata
from ledfx.nowplaying.service import NowPlayingService
from ledfx.settings import Settings
from tests.test_utilities.covers import show_cover
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_web import png_bytes


def run_now(call: Callable[..., object], *args: object) -> None:
    call(*args)


def queue_work(
    queue: list[Callable[[], object]],
    _executor: None,
    call: Callable[..., object],
    *args: object,
) -> None:
    queue.append(partial(call, *args))


def run_executor(core: MagicMock) -> None:
    """Do the work handed to the executor so far, which can be late."""
    while core.executor_work:
        core.executor_work.pop(0)()


@pytest.fixture
def core(tmp_path: Path, finds_no_album_art: None) -> MagicMock:
    """A fake core with real settings, events and Now Playing."""
    core = fake_ledfx()
    core.config_dir = str(tmp_path)
    core.loop.call_soon_threadsafe.side_effect = run_now
    queue: list[Callable[[], object]] = []
    core.executor_work = queue
    core.loop.run_in_executor.side_effect = partial(queue_work, queue)
    core.events = Events(core)
    core.settings = Settings(core)
    core.assets = Assets(core)
    core.now_playing = NowPlayingService(core)
    core.reconcile_now_playing_runtime = partial(
        LedFxCore.reconcile_now_playing_runtime, core
    )
    core.events.add_listener(
        partial(LedFxCore.handle_base_configuration_update, core),
        Event.BASE_CONFIG_UPDATE,
    )
    return core


def play(core: MagicMock, source: str) -> None:
    core.now_playing.set_metadata(source, TrackMetadata(source_id=source, title="T"))
    assert show_cover(core.now_playing, source, png_bytes(4, 4), "image/png")


def covers(core: MagicMock) -> list[str]:
    folder = Path(core.config_dir, "assets", "now_playing")
    return [cover.name for cover in folder.iterdir()] if folder.exists() else []


class NowPlayingIsUp(Exception):
    """Ends a core's start at what comes after Now Playing."""


@pytest.mark.parametrize("enabled", [False, True])
def test_a_started_core_reads_the_players_only_with_the_switch_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, enabled: bool
) -> None:
    monkeypatch.setattr(LogQueue, "install", MagicMock())
    for name in ("HttpServer", "init_image_cache", "register_enum_source"):
        monkeypatch.setattr(f"ledfx.core.{name}", MagicMock())
    players = [MagicMock(), MagicMock()]
    for name, player in zip(
        ("SMTCNowPlayingProvider", "MPRISNowPlayingProvider"), players, strict=True
    ):
        monkeypatch.setattr(f"ledfx.core.{name}", MagicMock(return_value=player))
    monkeypatch.setattr(
        "ledfx.core.SendspinServers.load",
        MagicMock(side_effect=NowPlayingIsUp),
    )
    left_by_a_crash = tmp_path / "assets" / "now_playing" / "now_playing.png"
    left_by_a_crash.parent.mkdir(parents=True)
    left_by_a_crash.write_bytes(png_bytes(4, 4))
    core = LedFxCore(str(tmp_path), offline_mode=True)
    core.config.now_playing_enabled = enabled
    try:
        with pytest.raises(NowPlayingIsUp):
            core.loop.run_until_complete(core.async_start())
        assert [player.start.called for player in players] == [enabled, enabled]
        if not enabled:
            assert not left_by_a_crash.exists()
    finally:
        core.thread_executor.shutdown()
        core.loop.close()
        asyncio.set_event_loop(None)


def test_a_player_that_fails_does_not_hold_up_the_other(core: MagicMock) -> None:
    core._smtc_now_playing.start.side_effect = OSError
    core._smtc_now_playing.stop.side_effect = OSError
    core.settings.update({"now_playing_enabled": True})
    core._mpris_now_playing.start.assert_called_once_with()

    core.settings.update({"now_playing_enabled": False})
    core._mpris_now_playing.stop.assert_called_once_with()


def test_the_switch_starts_and_stops_the_players_at_once(core: MagicMock) -> None:
    core.settings.update({"now_playing_enabled": True})
    core._smtc_now_playing.start.assert_called_once_with()
    core._mpris_now_playing.start.assert_called_once_with()

    core.settings.update({"now_playing_enabled": False})
    core._smtc_now_playing.stop.assert_called_once_with()
    core._mpris_now_playing.stop.assert_called_once_with()


def test_the_switch_changes_what_now_playing_says(core: MagicMock) -> None:
    """v2 shows it there, so a client reads now playing again."""
    told: list[Resource] = []

    def on_change(event: ResourceChangedEvent) -> None:
        told.append(event.resource)

    core.events.add_listener(on_change, Event.RESOURCE_CHANGED)
    for on in (True, False):
        told.clear()
        core.settings.update({"now_playing_enabled": on})
        assert told == [Resource.NOW_PLAYING]

    told.clear()
    core.settings.update({"port": 8899})
    assert told == []


@pytest.mark.parametrize("source", ["mpris", "smtc"])
def test_off_forgets_a_players_track_and_deletes_its_cover(
    core: MagicMock, source: str
) -> None:
    cleared: list[NowPlayingClearedEvent] = []
    core.events.add_listener(cleared.append, Event.NOW_PLAYING_CLEARED)
    core.settings.update({"now_playing_enabled": True})
    play(core, source)
    assert covers(core) == ["now_playing.png"]

    core.settings.update({"now_playing_enabled": False})

    state = core.now_playing.get_current()
    assert (state.active_source_id, state.metadata, state.artwork) == (None, None, None)
    assert "now_playing.png" not in covers(core)
    run_executor(core)
    assert covers(core) == []
    assert len(cleared) == 1


def test_a_late_deletion_leaves_the_next_cover(core: MagicMock) -> None:
    """Off and on again, before a slow disk has deleted the old cover."""
    core.settings.update({"now_playing_enabled": True})
    play(core, "mpris")
    core.settings.update({"now_playing_enabled": False})
    core.settings.update({"now_playing_enabled": True})
    play(core, "mpris")

    run_executor(core)

    assert covers(core) == ["now_playing.png"]


def test_off_deletes_the_thumbnails_of_a_cover(core: MagicMock) -> None:
    """They are files of their own, and are served without the cover."""
    core.settings.update({"now_playing_enabled": True})
    play(core, "mpris")
    core.settings.update({"now_playing_enabled": False})
    with patch("ledfx.assets.get_image_cache") as image_cache:
        run_executor(core)
    forgotten = [c.args[0] for c in image_cache().delete_all_for_url.call_args_list]
    assert "asset://now_playing/now_playing.png" in forgotten
    assert "asset://now_playing/now_playing.jpg" in forgotten


def test_off_deletes_a_players_cover_that_a_sendspin_track_shows(
    core: MagicMock,
) -> None:
    core.settings.update({"now_playing_enabled": True})
    play(core, "mpris")
    core.now_playing.set_metadata(
        "sendspin", TrackMetadata(source_id="sendspin", title="No cover")
    )

    core.settings.update({"now_playing_enabled": False})
    run_executor(core)

    state = core.now_playing.get_current()
    assert state.metadata.title == "No cover"
    assert state.artwork is None
    assert covers(core) == []


def test_off_leaves_what_a_sendspin_server_shows(core: MagicMock) -> None:
    core.settings.update({"now_playing_enabled": True})
    play(core, "sendspin")

    core.settings.update({"now_playing_enabled": False})

    run_executor(core)
    state = core.now_playing.get_current()
    assert state.active_source_id == "sendspin"
    assert state.artwork is not None
    assert covers(core) == ["now_playing.png"]


def test_a_sendspin_server_sets_the_track_while_the_switch_is_off(
    core: MagicMock,
) -> None:
    core.reconcile_now_playing_runtime("startup")
    play(core, "sendspin")
    assert core.now_playing.get_current().metadata.title == "T"
    assert covers(core) == ["now_playing.png"]


def test_off_tells_the_pages_once_that_the_cover_is_gone(core: MagicMock) -> None:
    told: list[tuple[str | None, ResourceChange]] = []

    def on_change(event: ResourceChangedEvent) -> None:
        if event.resource is Resource.ASSET:
            told.append((event.id, event.change))

    core.events.add_listener(on_change, Event.RESOURCE_CHANGED)
    core.reconcile_now_playing_runtime("startup")
    assert told == []  # no cover was there

    core.settings.update({"now_playing_enabled": True})
    play(core, "mpris")
    told.clear()
    core.settings.update({"now_playing_enabled": False})
    core.reconcile_now_playing_runtime("again")

    assert told == [("now_playing/now_playing.png", "removed")]


def test_on_again_looks_for_the_cover_of_the_same_track(core: MagicMock) -> None:
    """The last lookup is forgotten with the cover it found."""
    resolver = core.now_playing._art_resolver
    core.settings.update({"now_playing_enabled": True})
    play(core, "mpris")
    assert resolver._last_key is not None

    core.settings.update({"now_playing_enabled": False})

    assert resolver._last_key is None


@pytest.mark.parametrize(
    ("source", "looked_up"), [("spotify", True), ("sendspin", False)]
)
def test_on_looks_for_the_cover_of_the_song_that_plays(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch, source: str, looked_up: bool
) -> None:
    """A Sendspin server brings its own."""
    track = TrackMetadata(source_id=source, title="T")
    core.now_playing.set_metadata(source, track)
    look_up = MagicMock()
    monkeypatch.setattr(core.now_playing._art_resolver, "on_track_changed", look_up)

    core.settings.update({"now_playing_enabled": True})

    assert [call.args for call in look_up.call_args_list] == [(track,)] * looked_up
