"""Playlist commands that arrive together run one after the other: one runner
plays the running playlist, and none is left after a stop."""

import asyncio
import logging
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.models import Playlist, replace_model
from ledfx.errors import NotFound
from ledfx.playlists import PlaylistManager
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.logged import logged

pytestmark = pytest.mark.asyncio


async def manager_with_playlists(*names: str) -> tuple[PlaylistManager, list[str]]:
    """A manager with a playlist of each name, and their ids."""
    manager = PlaylistManager(fake_ledfx({"playlists": {}, "scenes": {}}))
    playlist_ids = []
    for name in names:
        created = await manager.create_or_replace(
            {
                "name": name,
                "items": [
                    {"scene_id": scene_id, "duration_ms": 60_000}
                    for scene_id in ("s1", "s2", "s3", "s4")
                ],
            }
        )
        playlist_ids.append(created["id"])
    return manager, playlist_ids


def running_tasks() -> set[asyncio.Task[object]]:
    """The tasks that run beside the test: the playlist's runners."""
    return asyncio.all_tasks() - {asyncio.current_task()}


async def test_a_stop_ends_what_two_starts_at_once_began() -> None:
    """A double click on start, while another playlist runs."""
    manager, [first, second] = await manager_with_playlists("first", "second")
    await manager.start(first)
    await asyncio.sleep(0)

    started = await asyncio.gather(manager.start(second), manager.start(second))
    assert started == [True, True]

    assert len(running_tasks()) == 1
    await manager.stop()
    assert running_tasks() == set()


async def test_a_stop_right_after_a_start_leaves_nothing_running() -> None:
    """The stop arrives while the start waits for the playlist before it."""
    manager, [first, second] = await manager_with_playlists("first", "second")
    await manager.start(first)
    await asyncio.sleep(0)

    await asyncio.gather(manager.start(second), manager.stop())

    assert running_tasks() == set()
    assert (await manager.get_state())["active_playlist"] is None


# Two items on or two items back: the same one of four.
@pytest.mark.parametrize("skip", ["next", "prev"])
async def test_two_skips_at_once_move_two_items_on_one_runner(skip: str) -> None:
    manager, [playlist_id] = await manager_with_playlists("a")
    await manager.start(playlist_id)
    await asyncio.sleep(0)

    await asyncio.gather(getattr(manager, skip)(), getattr(manager, skip)())

    assert (await manager.get_state())["scene_id"] == "s3"
    assert len(running_tasks()) == 1
    await manager.stop()
    assert running_tasks() == set()


async def test_a_resume_during_a_pause_keeps_the_playlist_playing() -> None:
    manager, [playlist_id] = await manager_with_playlists("a")
    await manager.start(playlist_id)
    await asyncio.sleep(0)

    await asyncio.gather(manager.pause(), manager.resume())

    assert not (await manager.get_state())["paused"]
    assert len(running_tasks()) == 1
    await manager.stop()


async def test_a_restore_and_a_start_at_once_leave_one_runner() -> None:
    manager, [playlist_id] = await manager_with_playlists("a")
    await manager.start(playlist_id)
    await asyncio.sleep(0)
    checkpoint = manager.recovery_checkpoint()

    await asyncio.gather(
        manager.restore_checkpoint(checkpoint), manager.start(playlist_id)
    )

    assert len(running_tasks()) == 1
    await manager.stop()
    assert running_tasks() == set()


async def test_two_playlists_created_during_a_stop_both_stay() -> None:
    manager, [running] = await manager_with_playlists("running")
    await manager.start(running)
    await asyncio.sleep(0)

    _, first, second = await asyncio.gather(
        manager.stop(),
        manager.create_or_replace({"name": "Set A!", "items": []}),
        manager.create_or_replace({"name": "Set A?", "items": []}),
    )

    stored = {pid: p["name"] for pid, p in manager.list_playlists().items()}
    assert stored == {running: "running", first["id"]: "Set A!", second["id"]: "Set A?"}


async def test_a_runner_that_failed_does_not_block_the_next_command(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    manager, [playlist_id] = await manager_with_playlists("a")
    with monkeypatch.context() as failing:
        failing.setattr(
            manager, "_get_timing_for_playlist", MagicMock(side_effect=ValueError)
        )
        await manager.start(playlist_id)
        await asyncio.sleep(0)

    await manager.stop()

    assert len(logged(caplog, "ledfx.playlists", logging.ERROR)) == 1
    assert await manager.start(playlist_id)
    assert len(running_tasks()) == 1
    await manager.stop()


async def test_an_edit_of_a_playlist_whose_scenes_go_is_refused() -> None:
    """A skip, an edit and the deletion of every scene it has arrive together.
    The playlist goes with its scenes before the edit gets its turn."""
    manager, [playlist_id] = await manager_with_playlists("a")
    await manager.start(playlist_id)
    await asyncio.sleep(0)

    async def edit() -> None:
        edited = manager.get_playlist(playlist_id)
        assert edited is not None
        with pytest.raises(NotFound):
            await manager.create_or_replace(edited)

    async def delete_its_scenes() -> None:
        for scene_id in ("s1", "s2", "s3", "s4"):
            manager.forget_scene(scene_id)
        await manager.follow_deletion()

    await asyncio.gather(manager.next(), edit(), delete_its_scenes())

    assert manager.list_playlists() == {}
    assert (await manager.get_state())["active_playlist"] is None
    assert running_tasks() == set()


async def test_two_updates_at_once_leave_one_runner() -> None:
    manager, [playlist_id] = await manager_with_playlists("a")
    await manager.start(playlist_id)
    await asyncio.sleep(0)

    def shuffled(playlist: Playlist) -> Playlist:
        return replace_model(playlist, mode="shuffle")

    def shorter(playlist: Playlist) -> Playlist:
        return replace_model(playlist, items=playlist.items[:2])

    await asyncio.gather(
        manager.update(playlist_id, shuffled), manager.update(playlist_id, shorter)
    )

    assert len(running_tasks()) == 1
    playlist = manager.get_or_raise(playlist_id)
    assert (playlist.mode, len(playlist.items)) == ("shuffle", 2)
    await manager.stop()
    assert running_tasks() == set()
