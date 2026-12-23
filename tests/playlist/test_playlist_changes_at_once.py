"""A change to a playlist that is playing counts at once. test_playlist_order.py
has the rules for the order."""

import asyncio
from collections.abc import AsyncIterator
from types import SimpleNamespace

import pytest

from ledfx.configuration.models import PlaylistMode
from ledfx.events import PlaylistStoppedEvent, ResourceChangedEvent
from ledfx.playlists import (
    CheckpointRefused,
    PlaylistManager,
    PlaylistRecoveryCheckpoint,
)
from tests.test_utilities.fake_ledfx import fake_ledfx

pytestmark = pytest.mark.asyncio

MINUTE = 60_000
JITTER: dict[str, object] = {
    "jitter": {"enabled": True, "factor_min": 2, "factor_max": 2}
}


class Player:
    """The playlist "a" (scenes s1, s2 and s3, a minute each), on a clock that
    only moves when told."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now = 1000.0
        monkeypatch.setattr(
            "ledfx.playlists.time", SimpleNamespace(monotonic=lambda: self.now)
        )
        scenes = {scene_id: {"name": scene_id} for scene_id in ("s1", "s2", "s3", "s4")}
        self.settings: dict[str, object] = {"id": "a", "name": "a"}
        stored: dict[str, dict[str, object]] = {"a": {**self.settings, "items": []}}
        self.core = fake_ledfx({"playlists": stored, "scenes": scenes})
        self.manager = PlaylistManager(self.core)

    async def change(self, *scene_ids: str, **settings: object) -> None:
        """Store the playlist with these scenes, if any, and these settings."""
        if scene_ids:
            items = [{"scene_id": s, "duration_ms": MINUTE} for s in scene_ids]
            settings = {"items": items, **settings}
        self.settings = {**self.settings, **settings}
        await self.manager.create_or_replace(self.settings)
        await asyncio.sleep(0)

    async def play(
        self,
        scene_id: str,
        *,
        mode: PlaylistMode | None = None,
        timing: dict[str, object] | None = None,
    ) -> None:
        """Start, skip to scene_id, and let it play for 20 seconds."""
        await self.manager.start("a", mode=mode, timing=timing)
        await asyncio.sleep(0)
        while await self.playing() != scene_id:
            await self.manager.next()
            await asyncio.sleep(0)
        self.now += 20
        self.core.scenes.activate.reset_mock()
        self.core.events.fire_event.reset_mock()

    async def state(self) -> dict[str, object]:
        return await self.manager.get_state()

    async def playing(self) -> object:
        return (await self.state()).get("scene_id")

    async def seconds_left(self) -> object:
        left = (await self.state()).get("remaining_ms")
        return left / 1000 if isinstance(left, int) else left

    def activated(self) -> list[str]:
        """The scenes activated since play()."""
        return [call.args[0] for call in self.core.scenes.activate.call_args_list]

    def events(self) -> list[object]:
        """The playlist events fired since play(), without the notices that
        something changed (test_manager_resource_changes.py)."""
        fired = [call.args[0] for call in self.core.events.fire_event.call_args_list]
        return [e for e in fired if not isinstance(e, ResourceChangedEvent)]


@pytest.fixture
async def player(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Player]:
    player = Player(monkeypatch)
    await player.change("s1", "s2", "s3")
    yield player
    await player.manager.stop()


async def test_a_moved_scene_plays_on(player: Player) -> None:
    await player.play("s2")
    await player.change("s4", "s3", "s2", "s1")
    assert (player.activated(), player.events()) == ([], [])
    assert (await player.playing(), await player.seconds_left()) == ("s2", 40)
    assert (await player.state())["index"] == 2
    await player.manager.next()
    assert await player.playing() == "s1"


@pytest.mark.parametrize(("duration", "left"), [(3 * MINUTE, 160), (30_000, 10)])
async def test_a_new_duration_counts_from_the_scenes_start(
    player: Player, duration: int, left: int
) -> None:
    await player.play("s1")
    items = [{"scene_id": "s1", "duration_ms": duration}, {"scene_id": "s2"}]
    await player.change(items=items)
    assert (await player.playing(), await player.seconds_left()) == ("s1", left)
    assert player.activated() == []


async def test_the_next_scene_starts_when_the_new_duration_is_over(
    player: Player,
) -> None:
    await player.play("s3")
    items = [{"scene_id": "s1"}, {"scene_id": "s3", "duration_ms": 10_000}]
    await player.change(items=items, default_duration_ms=5000)
    assert (await player.playing(), await player.seconds_left()) == ("s1", 5)
    assert player.activated() == ["s1"]


async def test_a_new_default_duration_counts_for_a_scene_without_its_own(
    player: Player,
) -> None:
    await player.change(items=[{"scene_id": "s1"}], default_duration_ms=MINUTE)
    await player.play("s1")
    await player.change(default_duration_ms=2 * MINUTE)
    assert await player.seconds_left() == 100


async def test_new_jitter_counts_from_the_next_scene(player: Player) -> None:
    await player.play("s1")
    await player.change(timing=JITTER)
    assert await player.seconds_left() == 40
    await player.manager.next()
    await asyncio.sleep(0)
    assert await player.seconds_left() == 120


async def test_the_next_scene_starts_when_the_playing_one_is_removed(
    player: Player,
) -> None:
    await player.play("s2")
    await player.change("s1", "s3")
    assert player.activated() == ["s3"]
    assert (await player.playing(), await player.seconds_left()) == ("s3", 60)


async def test_an_emptied_playlist_plays_every_scene(player: Player) -> None:
    await player.play("s2")
    await player.change(items=[], default_duration_ms=2 * MINUTE)
    state = await player.state()
    assert (state["scene_id"], state["scenes"]) == ("s2", ["s1", "s2", "s3", "s4"])
    # Its duration is the playlist's default now.
    assert (player.activated(), await player.seconds_left()) == ([], 100)


async def test_an_emptied_playlist_stops_when_there_are_no_scenes(
    player: Player,
) -> None:
    await player.play("s2")
    player.core.config.scenes.clear()
    await player.change(items=[])
    assert (await player.state())["active_playlist"] is None
    assert [type(event) for event in player.events()] == [PlaylistStoppedEvent]


async def test_switching_shuffle_on_and_off_keeps_the_scene(player: Player) -> None:
    await player.play("s2")
    await player.change(mode="shuffle")
    state = await player.state()
    assert (state["mode"], state["index"], state["scene_id"]) == ("shuffle", 0, "s2")
    await player.change(mode="sequence")
    state = await player.state()
    assert (state["mode"], state["index"], state["scene_id"]) == ("sequence", 1, "s2")
    assert (player.activated(), await player.seconds_left()) == ([], 40)


# Paused


async def test_a_change_while_paused_leaves_it_paused(player: Player) -> None:
    await player.play("s2")
    await player.manager.pause()
    player.now += 100
    await player.change("s3", "s2")
    assert (await player.state())["paused"]
    assert (await player.playing(), await player.seconds_left()) == ("s2", 40)
    assert player.activated() == []


@pytest.mark.parametrize("skipped_while_paused", [False, True])
async def test_removed_while_paused_the_next_scene_waits_for_the_resume(
    player: Player, skipped_while_paused: bool
) -> None:
    await player.play("s1" if skipped_while_paused else "s2")
    await player.manager.pause()
    if skipped_while_paused:
        await player.manager.next()
        await asyncio.sleep(0)
        player.core.scenes.activate.reset_mock()
    await player.change("s1", "s3")
    assert await player.playing() == "s3"
    assert player.activated() == []  # the lights stay as they are
    await player.manager.resume()
    await asyncio.sleep(0)
    assert player.activated() == ["s3"]
    assert await player.seconds_left() == 60


async def test_a_duration_that_is_over_while_paused_puts_the_next_scene_up(
    player: Player,
) -> None:
    await player.play("s1")
    await player.manager.pause()
    items = [{"scene_id": "s1", "duration_ms": 10_000}, {"scene_id": "s2"}]
    await player.change(items=items)
    assert (await player.playing(), player.activated()) == ("s2", [])


# Started with options


async def test_what_it_was_started_with_holds_until_that_setting_changes(
    player: Player,
) -> None:
    await player.play("s2", mode="shuffle", timing=JITTER)
    await player.change("s1", "s2", "s3", "s4")
    state = await player.state()
    assert (state["mode"], state["timing"]) == ("shuffle", JITTER)

    timing = {"jitter": {"enabled": True, "factor_min": 3, "factor_max": 3}}
    await player.change(timing=timing)
    state = await player.state()
    assert (state["mode"], state["timing"]) == ("shuffle", timing)


async def test_a_new_mode_ends_the_one_it_was_started_with(player: Player) -> None:
    await player.play("s2", mode="sequence")
    await player.change(mode="shuffle")
    assert (await player.state())["mode"] == "shuffle"


# Deleted scenes


async def delete(player: Player, scene_id: str) -> None:
    """What SceneManager.destroy does for the playlists."""
    player.manager.forget_scene(scene_id)
    del player.core.config.scenes[scene_id]
    await player.manager.follow_deletion()
    await asyncio.sleep(0)


@pytest.mark.parametrize("every_scene", [False, True])
async def test_a_deleted_scene_leaves_the_playing_playlist(
    player: Player, every_scene: bool
) -> None:
    if every_scene:
        await player.change(items=[])
    await player.play("s2")
    await delete(player, "s3")
    assert (await player.playing(), player.activated()) == ("s2", [])
    await delete(player, "s2")
    left = ["s1", "s4"] if every_scene else ["s1"]
    assert (await player.state())["scenes"] == left
    assert player.activated() == [left[-1]]


async def test_a_new_scene_joins_every_scene_at_the_next_start(player: Player) -> None:
    await player.change(items=[])
    await player.play("s2")
    player.core.config.scenes["s5"] = player.core.config.scenes["s1"]
    await player.change(tags=["x"], default_duration_ms=5000)
    assert (await player.state())["scenes"] == ["s1", "s2", "s3", "s4"]
    await player.play("s1")
    assert (await player.state())["scenes"] == ["s1", "s2", "s3", "s4", "s5"]


# The silence scene


@pytest.mark.parametrize("older_version", [False, True])
async def test_a_restore_follows_what_changed_meanwhile(
    player: Player, older_version: bool
) -> None:
    await player.play("s2")
    checkpoint = player.manager.recovery_checkpoint()
    if older_version:
        del checkpoint["playlist"]
    await player.manager.pause()
    await player.change("s4", "s2", "s1")
    assert await player.manager.restore_checkpoint(checkpoint)
    await asyncio.sleep(0)
    state = await player.state()
    assert (state["scenes"], state["scene_id"]) == (["s4", "s2", "s1"], "s2")
    assert (player.activated(), await player.seconds_left()) == ([], 40)


async def test_a_restore_follows_settings_that_changed_meanwhile(
    player: Player,
) -> None:
    await player.change(items=[{"scene_id": "s1"}, {"scene_id": "s2"}])
    await player.change(default_duration_ms=MINUTE)
    await player.play("s2", mode="sequence", timing=JITTER)
    assert await player.seconds_left() == 100
    checkpoint = player.manager.recovery_checkpoint()
    await player.manager.pause()
    timing = {"jitter": {"enabled": True, "factor_min": 1, "factor_max": 1}}
    await player.change(mode="shuffle", timing=timing, default_duration_ms=3 * MINUTE)
    assert await player.manager.restore_checkpoint(checkpoint)
    await asyncio.sleep(0)
    state = await player.state()
    assert (state["mode"], state["index"], state["scene_id"]) == ("shuffle", 0, "s2")
    assert await player.seconds_left() == 160


@pytest.mark.parametrize("effective_ms", [60_000.0, "60000", None])
async def test_a_restore_plays_on_from_a_damaged_duration(
    player: Player, effective_ms: float | str | None
) -> None:
    """The journal is JSON, and nothing checks this value when it is read."""
    await player.play("s2")
    checkpoint = player.manager.recovery_checkpoint()
    checkpoint["effective_duration_ms"] = effective_ms
    await player.manager.pause()
    assert await player.manager.restore_checkpoint(checkpoint)
    state = await player.state()
    assert state["scene_id"] == "s2"
    assert isinstance(state.get("effective_duration_ms", 0), int)
    await asyncio.sleep(0)
    assert await player.seconds_left() == 40


@pytest.mark.parametrize(
    "refused",
    [
        {"playlist": {"id": "a"}},
        {"runtime_items": [{"scene_id": "s1", "duration_ms": 1}]},
    ],
)
async def test_a_checkpoint_that_is_refused_disturbs_nothing(
    player: Player, refused: PlaylistRecoveryCheckpoint
) -> None:
    """One of a version with other rules, say."""
    await player.play("s2")
    checkpoint = player.manager.recovery_checkpoint()
    with pytest.raises(CheckpointRefused):
        await player.manager.restore_checkpoint({**checkpoint, **refused})
    assert (await player.playing(), player.events()) == ("s2", [])
    assert len(asyncio.all_tasks()) == 2  # this test and the runner


async def test_a_playlist_deleted_during_its_restore_stays_off(player: Player) -> None:
    await player.change("s1")
    await player.play("s1")
    checkpoint = player.manager.recovery_checkpoint()

    async def delete_its_only_scene() -> None:
        player.manager.forget_scene("s1")

    # The restore first stops what plays; the deletion comes in between.
    restored, _ = await asyncio.gather(
        player.manager.restore_checkpoint(checkpoint), delete_its_only_scene()
    )
    assert not restored
    assert await player.playing() is None
    assert len(asyncio.all_tasks()) == 1  # this test


@pytest.mark.parametrize("paused", [False, True])
async def test_a_restore_without_its_scene_puts_the_next_one_up(
    player: Player, paused: bool
) -> None:
    await player.play("s2")
    if paused:
        await player.manager.pause()
    checkpoint = player.manager.recovery_checkpoint()
    await player.manager.pause()
    await player.change("s1", "s3")
    assert await player.manager.restore_checkpoint(checkpoint)
    await asyncio.sleep(0)
    assert await player.playing() == "s3"
    assert player.activated() == ([] if paused else ["s3"])


# What disturbs nothing


@pytest.mark.parametrize("settings", [{}, {"name": "b", "image": "x.png"}])
async def test_a_change_of_what_is_not_played_disturbs_nothing(
    player: Player, settings: dict[str, object]
) -> None:
    await player.play("s2")
    runner = asyncio.all_tasks() - {asyncio.current_task()}
    await player.change(**settings)
    assert asyncio.all_tasks() - {asyncio.current_task()} == runner
    assert (player.activated(), await player.seconds_left()) == ([], 40)


async def test_a_change_right_after_the_start_loses_no_scene(player: Player) -> None:
    """The runner has not begun its first scene yet."""
    await player.manager.start("a")
    await player.change("s1", "s2")
    assert player.activated() == ["s1"]


async def test_another_playlist_plays_on(player: Player) -> None:
    await player.play("s2")
    items = [{"scene_id": "s4"}]
    other = await player.manager.create_or_replace({"name": "b", "items": items})
    await player.manager.create_or_replace({**other, "items": []})
    assert (await player.playing(), player.activated()) == ("s2", [])
