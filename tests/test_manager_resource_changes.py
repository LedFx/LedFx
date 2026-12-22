"""The managers say what changed where no other event does: playlists, now
playing's settings, a migration's report and deleted devices."""

import asyncio
from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from ledfx.configuration.fields import DeviceIdStr
from ledfx.configuration.models import MigrationReportFile
from ledfx.errors import Conflict
from ledfx.nowplaying.service import NowPlayingService
from ledfx.playlists import PlaylistManager
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.resource_changes import resource_changes
from tests.test_utilities.virtuals_core import running_core


def _item(scene_id: str) -> dict[str, object]:
    return {"scene_id": scene_id}


@pytest.fixture
def ledfx() -> MagicMock:
    """Two playlists: one of a party, which starts with LedFx, and one of a
    party and a dinner."""
    return fake_ledfx(
        {
            "scenes": {
                "party": {"name": "Party", "virtuals": {}},
                "dinner": {"name": "Dinner", "virtuals": {}},
            },
            "playlists": {
                "night": {"id": "night", "name": "Night", "items": [_item("party")]},
                "day": {
                    "id": "day",
                    "name": "Day",
                    "items": [_item("party"), _item("dinner")],
                },
            },
            "startup_playlist_id": "night",
        }
    )


@pytest.fixture
def playlists(ledfx: MagicMock) -> PlaylistManager:
    return PlaylistManager(ledfx)


async def test_a_playlist_made_or_replaced_changed(
    ledfx: MagicMock, playlists: PlaylistManager
) -> None:
    new = await playlists.create_or_replace({"name": "New", "items": [_item("party")]})
    await playlists.create_or_replace({"id": "day", "name": "Day", "items": []})
    assert resource_changes(ledfx) == [
        ("playlist", new["id"], "changed"),
        ("playlist", "day", "changed"),
    ]


async def test_a_refused_playlist_says_nothing(
    ledfx: MagicMock, playlists: PlaylistManager
) -> None:
    with pytest.raises(Conflict):
        await playlists.create_or_replace({"name": "night", "items": []})
    assert not await playlists.delete("ghost")
    assert resource_changes(ledfx) == []


async def test_a_deleted_playlist_is_removed(
    ledfx: MagicMock, playlists: PlaylistManager
) -> None:
    await playlists.delete("day")
    assert resource_changes(ledfx) == [("playlist", "day", "removed")]


async def test_deleting_the_startup_playlist_changes_the_settings_too(
    ledfx: MagicMock, playlists: PlaylistManager
) -> None:
    await playlists.delete("night")
    assert ledfx.config.startup_playlist_id == ""
    assert resource_changes(ledfx) == [
        ("config", None, "changed"),
        ("playlist", "night", "removed"),
    ]


def test_a_deleted_scene_changes_the_playlists_that_had_it(
    ledfx: MagicMock, playlists: PlaylistManager
) -> None:
    playlists.forget_scene("party")
    assert resource_changes(ledfx) == [
        ("config", None, "changed"),
        ("playlist", "night", "removed"),  # it had no other scene
        ("playlist", "day", "changed"),
    ]


async def test_a_change_of_the_playing_playlist_changes_the_player(
    ledfx: MagicMock, playlists: PlaylistManager
) -> None:
    day: dict[str, object] = {
        "id": "day",
        "name": "Day",
        "items": [_item("dinner"), _item("party")],
    }
    await playlists.create_or_replace(day)
    await playlists.start("day")
    await asyncio.sleep(0)
    ledfx.events.fire_event.reset_mock()

    # Dinner plays on, now as the second of two.
    await playlists.create_or_replace(
        {**day, "items": [_item("party"), _item("dinner")]}
    )
    assert (await playlists.get_state())["index"] == 1
    assert resource_changes(ledfx) == [
        ("playlist", "day", "changed"),
        ("playlist_player", None, "changed"),
    ]
    ledfx.events.fire_event.reset_mock()
    await playlists.create_or_replace(
        {**day, "name": "Weekday", "items": [_item("party"), _item("dinner")]}
    )
    assert resource_changes(ledfx) == [("playlist", "day", "changed")]
    await playlists.stop()


async def test_a_playlist_that_comes_back_after_silence_changes_the_player(
    ledfx: MagicMock, playlists: PlaylistManager
) -> None:
    await playlists.start("day")
    await asyncio.sleep(0)
    checkpoint = playlists.recovery_checkpoint()
    await playlists.stop()
    ledfx.events.fire_event.reset_mock()

    assert await playlists.restore_checkpoint(checkpoint)
    assert resource_changes(ledfx) == [("playlist_player", None, "changed")]
    await playlists.stop()


def test_new_settings_change_now_playing(ledfx: MagicMock) -> None:
    now_playing = NowPlayingService(ledfx)
    now_playing.update_config({"gradient": {"enabled": True}})
    assert resource_changes(ledfx) == [("now_playing", None, "changed")]


def test_refused_settings_leave_now_playing_as_it_is(ledfx: MagicMock) -> None:
    now_playing = NowPlayingService(ledfx)
    with pytest.raises(ValidationError):
        now_playing.update_config({"gradient": {"enabled": "perhaps"}})
    assert resource_changes(ledfx) == []


def test_a_migration_report_changed_once_its_user_has_seen_it(
    ledfx: MagicMock,
) -> None:
    report_file = MigrationReportFile(
        file="config_migration_5_6_20261221-120000.json",
        from_version=5,
        to_version=6,
        created="2026-12-21T12:00:00+00:00",
    )
    ledfx.migration_reports.acknowledge(report_file)
    ledfx.migration_reports.acknowledge(report_file)
    assert resource_changes(ledfx) == [("migration_report", None, "changed")]


@pytest.fixture
def running_ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    for ledfx in running_core(monkeypatch):
        ledfx.events.fire_event.reset_mock()
        yield ledfx


def test_a_deleted_device_is_removed(running_ledfx: MagicMock) -> None:
    running_ledfx.virtuals.remove_device(DeviceIdStr("matrix"))
    assert ("device", "matrix", "removed") in resource_changes(running_ledfx)
    assert running_ledfx.devices.get("matrix") is None
