"""Playlist manager for LedFx

This file provides a small PlaylistManager that stores playlist definitions
in the main config under the `playlists` key. It does not persist any runtime
state (active index, remaining_ms, etc.).
"""

from __future__ import annotations

import asyncio
import copy
import logging
import random
import time
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass
from typing import TypedDict

from pydantic import ValidationError

from ledfx.configuration.fields import EnumSource, LiveIds, PlaylistIdStr, SceneIdStr
from ledfx.configuration.models import (
    Playlist,
    PlaylistItem,
    PlaylistTiming,
    replace_model,
)
from ledfx.errors import Conflict, NotFound, SafeMode, ensure_writable
from ledfx.events import (
    PlaylistAdvancedEvent,
    PlaylistPausedEvent,
    PlaylistResumedEvent,
    PlaylistStartedEvent,
    PlaylistStoppedEvent,
    Resource,
    ResourceChange,
    ResourceChangedEvent,
)
from ledfx.loop_thread import assert_loop_thread
from ledfx.names import NAME_IN_BODY, ensure_unique_name, name_and_id
from ledfx.playlist_order import order_after_change
from ledfx.utils import generate_id

_LOGGER = logging.getLogger(__name__)


class PlaylistRecoveryCheckpoint(TypedDict, total=False):
    active: bool
    paused: bool
    playlist_id: str
    index: int
    order: list[int]
    runtime_items: list[dict[str, object]]
    mode_override: str | None
    timing_override: dict[str, object] | None
    effective_duration_ms: int | None
    remaining_ms: int | None
    remaining_for_order_pos: int
    playlist: dict[str, object]


@dataclass(frozen=True)
class PlayerState:
    """The playlist that plays, and where it is. mode and timing are those it
    plays with: what it was started with goes before what is stored."""

    playlist_id: str
    paused: bool
    mode: str
    timing: PlaylistTiming
    order: list[int]  # the index in the list of each item, as this round plays them
    scene_ids: list[str]  # in that order
    position: int  # in that order, of the item that is up
    # Of the item that is up; None until its scene begins.
    duration_ms: int | None
    remaining_ms: int | None

    @property
    def scene_id(self) -> str:
        return self.scene_ids[self.position]


class CheckpointRefused(Exception):
    """A checkpoint this version can't play, now or later."""


def _base_duration_ms(item: PlaylistItem, playlist: Playlist) -> int:
    """How long item plays in playlist, before jitter."""
    if item.duration_ms is None:
        return playlist.default_duration_ms
    return item.duration_ms


class PlaylistManager:
    def __init__(self, core):
        # core is expected to hold `config` (dict) and `config_dir`
        self._core = core
        # Commands take turns: each public one that changes a playlist or what
        # runs holds this from start to end, as they await the old runner's end
        # halfway. Not reentrant: inside it, call _stop, not stop. The runner
        # must never take it, since a command waits for the runner.
        self._lock = asyncio.Lock()

        # runtime state
        self._active_playlist_id: str | None = None
        # _active_index represents the position within the concrete play order
        # (i.e. the index into self._order). The actual item index in the
        # playlist's items array is self._order[self._active_index].
        self._active_index: int = 0
        # Concrete per-cycle order (permutation of 0..N-1) used when mode == "shuffle"
        self._order: list[int] = []
        self._task: asyncio.Task | None = None
        self._paused: bool = False
        self._pause_event: asyncio.Event = asyncio.Event()
        # timing/runtime fields for current item
        # wall-clock timestamp (monotonic) when current item started
        self._item_start_ts: float | None = None
        # effective duration (ms) after jitter applied for current item
        self._item_effective_duration_ms: int | None = None
        # remaining ms for the current item (set on pause/cancel)
        self._remaining_ms: int | None = None
        # which order-position the remaining_ms corresponds to
        self._remaining_for_order_pos: int | None = None
        # runtime-only mode override applied when starting a playlist (None = use configured)
        self._mode_override: str | None = None
        # runtime-only timing override applied when starting a playlist
        self._timing_override: dict | None = None
        # runtime-resolved items list (for dynamic "all scenes" playlists with empty items)
        self._runtime_items: list | None = None
        self._skip_scene_on_resume = False
        # the running playlist as it was stored when the run last followed it
        self._playing: Playlist | None = None

        # load playlists from config (validate)
        # (already validated: the store quarantines invalid playlists on load)
        self._playlists: dict[str, dict] = {
            pid: p.model_dump() for pid, p in core.config.playlists.items()
        }

    def list_playlists(self) -> dict[str, dict]:
        return copy.deepcopy(self._playlists)

    def ids(self) -> list[str]:
        """The id of every playlist, in stored order."""
        return list(self._playlists)

    def log_name(self, playlist_id: str) -> str:
        """The playlist as the log shows it; only its id when it is gone."""
        playlist = self._core.config.playlists.get(playlist_id)
        return name_and_id(playlist.name if playlist else None, playlist_id)

    def enum_source(self) -> EnumSource:
        """These playlists as the choices of a setting that names one (the
        startup playlist). An API write may name only one of them, or none
        (""). The core registers it as the "playlists" enum source."""
        return EnumSource(options=self.ids, validate=LiveIds("playlist", self.ids))

    def get_or_raise(self, playlist_id: str) -> Playlist:
        """The stored playlist, or NotFound."""
        playlist: Playlist | None = self._core.config.playlists.get(playlist_id)
        if playlist is None:
            raise NotFound("playlist", playlist_id)
        return playlist

    def missing_scene_ids(self, playlist: Playlist) -> list[str]:
        """The scenes in a playlist that don't exist, each once."""
        scenes = self._core.config.scenes
        return list(
            dict.fromkeys(
                item.scene_id for item in playlist.items if item.scene_id not in scenes
            )
        )

    def _effective_mode(self, playlist: dict | None) -> str:
        """Return the effective playback mode for a playlist, honoring
        a runtime override when present.
        """
        if self._mode_override is not None:
            return self._mode_override
        if playlist is None:
            return "sequence"
        return playlist.get("mode", "sequence")

    def _ensure_order(
        self,
        playlist: dict | None,
        items: list,
        desired_mode: str | None = None,
    ) -> None:
        """Ensure self._order is a concrete permutation matching the
        provided items. If the order is missing or its length doesn't
        match, generate a new concrete order using the effective mode.

        If `desired_mode` is provided it will be used instead of asking
        for the effective mode. This lets callers (for example `start()`)
        force-regenerate an order when a runtime-only override is used.
        """
        if not items:
            self._order = []
            return

        # Determine which mode to use: caller-provided desired_mode wins,
        # otherwise fall back to the runtime/configured effective mode.
        effective_mode = (
            desired_mode if desired_mode is not None else self._effective_mode(playlist)
        )

        # Regenerate when we don't have an order, when length changed, or
        # when a caller explicitly requested a specific mode.
        if (
            not self._order
            or len(self._order) != len(items)
            or desired_mode is not None
        ):
            if effective_mode == "shuffle":
                self._order = random.sample(list(range(len(items))), len(items))
            else:
                self._order = list(range(len(items)))

    def _current_item_info(
        self,
    ) -> tuple[dict | None, list, list | None, int | None, str | None, int | None]:
        """Return (playlist, items, order, item_idx, scene_id, base_duration_ms)
        for the current active position. Values may be None when not
        applicable.
        """
        pid = self._active_playlist_id
        if not pid:
            return None, [], None, None, None, None
        playlist = self._playlists.get(pid)
        items = self._runtime_items
        if not items:
            return playlist, [], None, None, None, None
        if self._order and len(self._order) == len(items):
            order = list(self._order)
            item_idx = order[self._active_index % len(order)]
        else:
            order = None
            item_idx = self._active_index % len(items)
        scene_id = None
        base_duration_ms = None
        try:
            scene_id = items[item_idx].get("scene_id")
            base_duration_ms = items[item_idx].get(
                "duration_ms", playlist.get("default_duration_ms", 500)
            )
        except Exception:  # noqa: BLE001
            scene_id = None
            base_duration_ms = None
        return playlist, items, order, item_idx, scene_id, base_duration_ms

    def _get_timing_for_playlist(self, playlist: dict | None) -> dict:
        """Return the effective timing dict for a playlist, honoring runtime override."""
        return (
            self._timing_override
            if self._timing_override is not None
            else (playlist.get("timing", {}) if playlist else {})
        )

    def _sample_effective_duration(
        self, base_duration_ms: int, timing: dict, preserved: int | None = None
    ) -> int:
        """Return the effective duration (ms) for an item given base duration
        and timing. If `preserved` is provided, return that (used on resume).
        """
        if preserved is not None:
            return int(preserved)
        jitter = timing.get("jitter", {}) or {}
        jitter_enabled = bool(jitter.get("enabled", False))
        if jitter_enabled:
            fmin = float(jitter.get("factor_min", 1.0))
            fmax = float(jitter.get("factor_max", 1.0))
            factor = random.uniform(fmin, fmax)
        else:
            factor = 1.0
        return max(500, int(base_duration_ms * factor))

    def get_playlist(self, pid: str) -> dict | None:
        return copy.deepcopy(self._playlists.get(pid))

    async def create_or_replace(self, playlist: dict) -> dict:
        """Store a playlist, and save. One that is playing goes on as it is
        now, at once (_follow_change)."""
        async with self._lock:
            stored = await self._create_or_replace(playlist)
        return stored.model_dump()

    async def create(self, settings: Callable[[], dict[str, object]]) -> str:
        """Store a new playlist, and save. settings is called when no other
        command runs any more, so the scenes it finds are there when they are
        stored; when it raises, nothing is stored. Returns the id."""
        async with self._lock:
            ensure_writable(self._core)
            stored = await self._create_or_replace(settings())
        return stored.id

    async def _create_or_replace(self, playlist: dict[str, object]) -> Playlist:
        """create_or_replace, for a caller that holds the lock."""
        # If caller omitted an id, generate one from the provided name and
        # ensure it's unique within current playlists. A name another
        # playlist has, ignoring case and surrounding spaces, raises
        # Conflict and stores nothing.
        p = dict(playlist)  # work on a shallow copy
        if not p.get("id"):
            if not isinstance(p.get("name"), str):
                raise ValueError("Playlist must include 'id' or 'name' when creating")
            base = generate_id(p["name"])
            new_id = base
            idx = 1
            while new_id in self._playlists:
                new_id = f"{base}-{idx}"
                idx += 1
            p["id"] = new_id

        playlist_model = Playlist.model_validate(p)
        self._check_name(playlist_model.name, playlist_model.id)
        await self._store(playlist_model.id, playlist_model)
        return playlist_model

    async def update(
        self, playlist_id: str, change: Callable[[Playlist], Playlist]
    ) -> Playlist:
        """Store what change makes of a playlist, and save. change gets it as it
        is now, so of two updates at once neither undoes the other. When it or a
        check here raises, nothing changes. A playlist that is playing goes on as
        it is now, at once (_follow_change).

        Raises SafeMode, NotFound, and for a new name Invalid when it is blank
        and Conflict when another playlist has it."""
        async with self._lock:
            ensure_writable(self._core)
            playlist = self.get_or_raise(playlist_id)
            changed = change(playlist)
            if changed != playlist:
                self._check_name(changed.name, playlist_id)
                await self._store(playlist_id, changed)
            return changed

    async def _store(self, playlist_id: str, playlist: Playlist) -> None:
        """Store a playlist that passed the checks, and save. The caller holds
        the lock."""
        self._playlists[playlist_id] = playlist.model_dump()
        self._core.config.playlists[playlist_id] = playlist
        self._core.config_store.request_save()
        self._say_changed(playlist_id)
        if playlist_id == self._active_playlist_id:
            await self._follow_change()

    def _check_name(self, name: str, playlist_id: str) -> None:
        """Conflict when a playlist other than playlist_id is called name,
        ignoring case and surrounding spaces. The playlist stored under
        playlist_id may keep its name or change its case."""
        names = {
            stored_id: playlist["name"]
            for stored_id, playlist in self._playlists.items()
        }
        ensure_unique_name(
            "playlist", name, names, exclude_id=playlist_id, loc=NAME_IN_BODY
        )

    async def delete(self, pid: str) -> bool:
        """Delete a playlist, and save. It stops first if it is running, and
        is no longer the startup playlist. False when there is none."""
        async with self._lock:
            # If the playlist to delete is currently active, stop it first so
            # the runner doesn't keep referencing a playlist that will be
            # removed.
            try:
                if pid and pid == self._active_playlist_id:
                    # _stop will clear runtime state
                    await self._stop()
            except Exception:  # noqa: BLE001, S110
                # ignore stop failures and proceed with deletion attempt
                pass

            if pid in self._playlists:
                self._remove(pid)
                self._core.config_store.request_save()
                return True
            return False

    def items_without_scene(self, scene_id: str) -> dict[str, list[PlaylistItem]]:
        """What is left of each playlist that has the scene, once that is
        deleted, by the playlist's id. With nothing left it is deleted too
        (forget_scene)."""
        return {
            playlist_id: [item for item in playlist.items if item.scene_id != scene_id]
            for playlist_id, playlist in self._core.config.playlists.items()
            if any(item.scene_id == scene_id for item in playlist.items)
        }

    def forget_scene(self, scene_id: str) -> None:
        """Drop a deleted scene's items from every playlist. A playlist this
        leaves with none is deleted too, as no items means every scene. Call
        follow_deletion next, for the running one. Does not save:
        SceneManager.destroy does."""
        assert_loop_thread(self._core.loop)
        for playlist_id, remaining in self.items_without_scene(scene_id).items():
            playlist = self._core.config.playlists[playlist_id]
            if not remaining:
                _LOGGER.info(
                    "Playlist %s deleted: its only scene, %s, was deleted",
                    name_and_id(playlist.name, playlist_id),
                    self._core.scenes.log_name(scene_id),
                )
                self._remove(playlist_id)
                continue
            # A new playlist, not an edited list: a run reads the old list.
            changed = replace_model(playlist, items=remaining)
            self._core.config.playlists[playlist_id] = changed
            self._playlists[playlist_id] = changed.model_dump()
            self._say_changed(playlist_id)

    async def follow_deletion(self) -> None:
        """Play on without a scene that was deleted, or stop if the running
        playlist was deleted with it. That counts as LedFx's own doing, not the
        user's: while the silence scene is active, a user's stop would give up
        what it is to bring back."""
        async with self._lock:
            running_id = self._active_playlist_id
            if running_id is None:
                return
            with self._core.events.automated():
                if running_id in self._playlists:
                    await self._follow_change()
                else:
                    await self._stop()

    def _remove(self, playlist_id: str) -> None:
        """Drop a playlist, and the startup setting if it names it. Does not
        stop the playlist, and does not save."""
        del self._playlists[playlist_id]
        config = self._core.config
        config.playlists.pop(playlist_id, None)
        if config.startup_playlist_id == playlist_id:
            config.startup_playlist_id = PlaylistIdStr("")
            self._core.events.fire_event(ResourceChangedEvent(Resource.CONFIG, None))
        self._say_changed(playlist_id, "removed")

    def _say_changed(
        self, playlist_id: str, change: ResourceChange = "changed"
    ) -> None:
        self._core.events.fire_event(
            ResourceChangedEvent(Resource.PLAYLIST, playlist_id, change)
        )

    def _say_player_changed(self) -> None:
        """What plays, or how, changed without one of the playlist events."""
        self._core.events.fire_event(
            ResourceChangedEvent(Resource.PLAYLIST_PLAYER, None)
        )

    # Following a change of the running playlist
    def _every_scene(self) -> list[PlaylistItem]:
        """The items of a playlist that has none: the scenes there are now, each
        for the playlist's default duration."""
        return [
            PlaylistItem(scene_id=SceneIdStr(scene_id))
            for scene_id in self._core.config.scenes
        ]

    def _items_played(self) -> list[PlaylistItem]:
        return [PlaylistItem.model_validate(item) for item in self._runtime_items or []]

    def _items_to_follow(
        self, playing: Playlist, stored: Playlist
    ) -> list[PlaylistItem]:
        """What the running playlist plays, now that it is stored like this."""
        if stored.items:
            return stored.items
        every_scene = self._every_scene()
        if playing.items:
            return every_scene
        # It played every scene before too. One made since joins at the next start.
        return [item for item in self._items_played() if item in every_scene]

    def _has_changed(
        self, playing: Playlist, stored: Playlist, items: list[PlaylistItem]
    ) -> bool:
        return (
            items != self._items_played()
            or stored.mode != playing.mode
            or stored.default_duration_ms != playing.default_duration_ms
            or stored.timing != playing.timing
        )

    async def _follow_change(self) -> None:
        """Go on with the running playlist as it is stored now, at once. Paused,
        it stays paused and the lights stay as they are. The caller holds the
        lock."""
        pid, playing = self._active_playlist_id, self._playing
        assert pid is not None and playing is not None
        stored = self._core.config.playlists[pid]
        items = self._items_to_follow(playing, stored)
        if not self._has_changed(playing, stored, items):
            return
        if not items:
            await self._stop()
            return
        await self._end_runner()
        goes_on = self._adopt(playing, stored, items)
        self._say_player_changed()
        if not self._paused:
            self._task = asyncio.create_task(self._runner(pid, goes_on=goes_on))

    def _adopt(
        self, playing: Playlist, stored: Playlist, items: list[PlaylistItem]
    ) -> bool:
        """Bring the order, the position and the time left in line with the
        changed playlist. No runner may run. Returns whether the current scene
        goes on; otherwise the one that is up has yet to begin."""
        items_before = self._items_played()
        position = self._active_index % len(self._order)
        item_before = items_before[self._order[position]]
        has_begun = (
            self._remaining_ms is not None and self._remaining_for_order_pos == position
        )
        was_shuffled = (self._mode_override or playing.mode) == "shuffle"
        # What it was started with holds, unless the same setting changes.
        if stored.mode != playing.mode:
            self._mode_override = None
        if stored.timing != playing.timing:
            self._timing_override = None

        change = order_after_change(
            [item.scene_id for item in items_before],
            self._order,
            position,
            [item.scene_id for item in items],
            was_shuffled=was_shuffled,
            shuffled=(self._mode_override or stored.mode) == "shuffle",
        )
        self._playing = stored
        self._runtime_items = [item.model_dump() for item in items]
        self._order, self._active_index = change.order, change.position
        self._skip_scene_on_resume = False
        if not (change.goes_on and has_begun):
            self._forget_time_left()
            return False
        self._remaining_for_order_pos = change.position
        duration_ms = _base_duration_ms(items[change.order[change.position]], stored)
        if duration_ms != _base_duration_ms(item_before, playing):
            self._change_duration(duration_ms)
            if self._remaining_ms == 0:
                self._move_to_next()
                self._forget_time_left()
                return False
        return True

    def _change_duration(self, base_duration_ms: int) -> None:
        """Give the current item another duration, counted from its start."""
        assert self._remaining_ms is not None
        elapsed_ms = (self._item_effective_duration_ms or 0) - self._remaining_ms
        self._item_effective_duration_ms = self._sample_effective_duration(
            base_duration_ms, self._get_timing_for_playlist(self._stored_playlist())
        )
        self._remaining_ms = max(0, self._item_effective_duration_ms - elapsed_ms)

    def _forget_time_left(self) -> None:
        """The item that is up has yet to begin."""
        self._item_effective_duration_ms = None
        self._remaining_ms = None
        self._remaining_for_order_pos = None

    def _stored_playlist(self) -> dict | None:
        """The running playlist as it is stored now."""
        return self._playlists.get(self._active_playlist_id or "")

    def _move_to_next(self) -> None:
        """Put the next item up. After the last one, a new round begins: in
        shuffle mode, in a new order."""
        playlist = self._stored_playlist()
        self._active_index += 1
        if self._active_index >= len(self._order):
            self._ensure_order(
                playlist,
                self._runtime_items or [],
                desired_mode=self._effective_mode(playlist),
            )
            self._active_index = 0

    def _begin_item(
        self, pid: str, order_pos: int, scene_id: str, *, skipped_to: bool
    ) -> None:
        """Activate an item's scene, and tell the clients. Only a step to an item
        that the user skipped to counts as the user's."""
        events = getattr(self._core, "events", None)
        automated = getattr(events, "automated", nullcontext)
        # Skip the scene's own final save during playback (the manager
        # still saves each effect change)
        try:
            if self._skip_scene_on_resume:
                self._skip_scene_on_resume = False
            elif hasattr(self._core, "scenes"):
                with automated():
                    self._core.scenes.activate(scene_id, save_config_after=False)
        except SafeMode:
            _LOGGER.debug(
                "Playlist scene %s skipped: safe mode",
                self._core.scenes.log_name(scene_id),
            )
        except Exception:
            # Log scene activation errors, but keep the playlist running
            _LOGGER.exception(
                "Playlist scene %s failed", self._core.scenes.log_name(scene_id)
            )

        # Emit an event that we activated a scene / advanced
        try:
            with nullcontext() if skipped_to else automated():
                self._core.events.fire_event(
                    PlaylistAdvancedEvent(
                        pid,
                        order_pos,
                        scene_id,
                        effective_duration_ms=self._item_effective_duration_ms,
                    )
                )
        except Exception:  # noqa: BLE001, S110
            # don't let event failures break playlist
            pass

    # Runtime controls
    async def _runner(
        self, pid: str, *, goes_on: bool = False, skipped_to: bool = False
    ):
        """Internal runner that activates scenes in order for the active playlist.

        Uses self._runtime_items which is always set by start() before runner is called.
        With goes_on, the first item is one whose scene plays already. With
        skipped_to, it is the one the user skipped to.
        """
        try:
            while self._active_playlist_id == pid:
                # Missing only for a moment: whatever deletes a playlist stops it
                # next, unless an edit stores it again first.
                playlist = self._playlists.get(pid, {})

                # Ensure we have a concrete order matching the current items
                self._ensure_order(playlist, self._runtime_items)

                # compute order_pos and item_idx
                order_pos = self._active_index % len(self._order)
                item_idx = self._order[order_pos]
                item = self._runtime_items[item_idx]
                scene_id = item.get("scene_id")
                base_duration_ms = item.get(
                    "duration_ms",
                    playlist.get("default_duration_ms", 500),
                )

                # Determine jitter and effective duration, honoring runtime override
                timing = self._get_timing_for_playlist(playlist)
                # preserved effective duration used when resuming a paused item
                preserved = None
                if (
                    self._remaining_ms is not None
                    and self._remaining_for_order_pos == order_pos
                    and self._item_effective_duration_ms is not None
                ):
                    preserved = int(self._item_effective_duration_ms)
                effective_duration_ms = self._sample_effective_duration(
                    base_duration_ms, timing, preserved
                )

                # If we have a stored remaining for this order position (resume), use that
                if (
                    self._remaining_ms is not None
                    and self._remaining_for_order_pos == order_pos
                ):
                    sleep_ms = int(self._remaining_ms)
                    # compute an adjusted start timestamp so elapsed calculation works
                    self._item_start_ts = time.monotonic() - (
                        (effective_duration_ms - sleep_ms) / 1000.0
                    )
                else:
                    sleep_ms = effective_duration_ms
                    self._item_start_ts = time.monotonic()

                # Store the effective duration — preserve it across cancellation so
                # resume can reuse the same sampled duration instead of resampling.
                self._item_effective_duration_ms = effective_duration_ms
                # clear any remaining markers once we've decided to run this item
                self._remaining_ms = None
                self._remaining_for_order_pos = None

                # Wrap activation, event emission, sleeping and advancements in a try/finally
                try:
                    if not goes_on:
                        self._begin_item(
                            pid, order_pos, scene_id, skipped_to=skipped_to
                        )
                    goes_on = skipped_to = False

                    # Wait for the duration unless paused or cancelled
                    try:
                        if self._paused:
                            await self._wait_for_resume(
                                order_pos, sleep_ms, effective_duration_ms
                            )
                        await asyncio.sleep(sleep_ms / 1000.0)
                    except asyncio.CancelledError:
                        # compute remaining time for this item
                        try:
                            if self._item_start_ts and self._item_effective_duration_ms:
                                elapsed_ms = int(
                                    (time.monotonic() - self._item_start_ts) * 1000
                                )
                                remaining = max(
                                    0,
                                    self._item_effective_duration_ms - elapsed_ms,
                                )
                                self._remaining_ms = remaining
                                self._remaining_for_order_pos = order_pos
                        except Exception:  # noqa: BLE001
                            self._remaining_ms = None
                            self._remaining_for_order_pos = None
                        return

                    # advance index if not paused
                    if not self._paused:
                        self._move_to_next()
                finally:
                    # Clear per-item runtime markers after the item finishes.
                    # If we set _remaining_ms because of cancellation (pause), keep
                    # the sampled _item_effective_duration_ms so resume can reuse it.
                    self._item_start_ts = None
                    if self._remaining_ms is None:
                        # item truly finished normally; clear sampled duration
                        self._item_effective_duration_ms = None

        finally:
            # Clear task handle when runner exits
            if self._task and self._task.done():
                self._task = None

    async def _wait_for_resume(
        self, order_pos: int, remaining_ms: int, effective_duration_ms: int
    ) -> None:
        """Hold the item that a skip or a restore put up while paused. Its time
        left stands still until the resume."""
        self._remaining_ms = remaining_ms
        self._remaining_for_order_pos = order_pos
        self._item_start_ts = None
        await self._pause_event.wait()
        elapsed_ms = effective_duration_ms - remaining_ms
        self._item_start_ts = time.monotonic() - elapsed_ms / 1000.0
        self._remaining_ms = None
        self._remaining_for_order_pos = None

    async def _end_runner(self) -> None:
        """Cancel the runner, if there is one, and wait until it has ended. One
        that failed is logged, and does not fail the command that ends it."""
        runner, self._task = self._task, None
        if runner is None:
            return
        runner.cancel()
        try:
            await runner
        except asyncio.CancelledError:
            pass
        except Exception:
            _LOGGER.exception("Playlist runner failed")

    async def start_or_raise(
        self,
        playlist_id: str,
        mode: str | None = None,
        timing: PlaylistTiming | None = None,
    ) -> None:
        """start(), for a caller that is to say why a playlist can't start.
        Raises SafeMode, NotFound, and Conflict when there is no scene to
        play."""
        async with self._lock:
            ensure_writable(self._core)
            playlist = self.get_or_raise(playlist_id)
            scenes = self._core.config.scenes
            if not playlist.items and not scenes:
                raise Conflict("This playlist plays every scene, and there are none")
            if playlist.items and not any(i.scene_id in scenes for i in playlist.items):
                raise Conflict("None of this playlist's scenes exist any more")
            started = await self._start(
                playlist_id, mode, None if timing is None else timing.model_dump()
            )
        if not started:
            raise Conflict("The playlist or its scenes were deleted as it started")

    async def start(
        self, pid: str, mode: str | None = None, timing: dict | None = None
    ) -> bool:
        """Start a playlist by id. Stops any current playlist.

        If `mode` is provided it overrides the playlist's configured mode
        for this runtime session (e.g. force shuffle or sequence).

        If the playlist has an empty items list, it will be dynamically
        resolved to all available scenes at start time.

        Raises SafeMode in read-only mode: every step would be skipped, so the
        playlist would only look like it runs.
        """
        async with self._lock:
            ensure_writable(self._core)
            return await self._start(pid, mode, timing)

    async def _start(
        self, pid: str, mode: str | None, timing: dict[str, object] | None
    ) -> bool:
        """start, for a caller that holds the lock."""
        if pid not in self._playlists:
            return False

        playlist = self._playlists[pid]
        items = playlist.get("items", [])

        if not items:
            items = [item.model_dump() for item in self._every_scene()]
            if not items:
                return False

        # stop existing
        await self._stop()
        if pid not in self._playlists:
            # Deleted while the one before it stopped.
            return False

        # Store runtime items for resume/prev/next operations
        # Must be set after stop() since stop() clears it
        self._runtime_items = items
        self._playing = self._core.config.playlists[pid]

        # apply runtime mode and timing overrides if provided
        self._mode_override = mode
        # set timing override (None means use configured timing)
        self._timing_override = timing

        self._active_playlist_id = pid
        self._active_index = 0

        # initialize concrete order per playlist mode (respect runtime override)
        # Determine the intended mode for this start call. If the caller
        # provided an explicit runtime override, use that. Otherwise use
        # the playlist's configured mode. Passing this as desired_mode
        # guarantees we generate an order matching the intended mode and
        # won't reuse a stale order from a previous session.
        intended_mode = (
            self._mode_override
            if self._mode_override is not None
            else playlist.get("mode", "sequence")
        )
        self._ensure_order(playlist, items, desired_mode=intended_mode)

        self._paused = False
        self._pause_event.set()

        # start runner
        self._task = asyncio.create_task(self._runner(pid))
        try:
            # fire playlist started event (include scene_id if available)
            scene_id = None
            try:
                if self._order:
                    # derive actual item index from concrete order
                    order_pos = self._active_index % len(self._order)
                    item_idx = self._order[order_pos]
                    scene_id = items[item_idx].get("scene_id")
            except Exception:  # noqa: BLE001
                scene_id = None
            try:
                self._core.events.fire_event(
                    PlaylistStartedEvent(
                        pid,
                        self._active_index,
                        scene_id,
                        effective_duration_ms=self._item_effective_duration_ms,
                        remaining_ms=(
                            self._remaining_ms
                            if self._remaining_for_order_pos == self._active_index
                            else None
                        ),
                    )
                )
            except Exception:  # noqa: BLE001, S110
                pass
        except Exception:  # noqa: BLE001, S110
            pass
        return True

    async def stop(self) -> None:
        """Stop any running playlist."""
        async with self._lock:
            await self._stop()

    async def _stop(self) -> None:
        pid = self._active_playlist_id
        # compute scene_id before clearing active playlist
        scene_id = None
        if pid:
            try:
                _, _, _, _, scene_id, _ = self._current_item_info()
            except Exception:  # noqa: BLE001
                scene_id = None

        self._active_playlist_id = None
        self._paused = False
        self._pause_event.set()

        await self._end_runner()

        # Snapshot timing values before clearing them for event emission
        effective_duration_ms = self._item_effective_duration_ms
        remaining_ms = self._remaining_ms

        # clear timing state
        self._item_start_ts = None
        self._item_effective_duration_ms = None
        self._remaining_ms = None
        self._remaining_for_order_pos = None
        # clear any runtime-only overrides and resolved items
        self._mode_override = None
        self._timing_override = None
        self._runtime_items = None
        self._playing = None
        self._skip_scene_on_resume = False

        try:
            if pid:
                self._core.events.fire_event(
                    PlaylistStoppedEvent(
                        pid,
                        scene_id,
                        effective_duration_ms=effective_duration_ms,
                        remaining_ms=remaining_ms,
                    )
                )
        except Exception:  # noqa: BLE001, S110
            pass

    async def set_paused(self, paused: bool) -> bool:
        """Pause the running playlist, or let it go on. False when none is
        running."""
        async with self._lock:
            if paused:
                # Also when it is paused already: that may have been the silence
                # scene, which must hear that the user wants it too.
                return await self._pause()
            if self._paused:
                return self._resume()
            return self._active_playlist_id is not None

    async def pause(self) -> bool:
        """Pause playlist progression (takes effect between items)."""
        async with self._lock:
            return await self._pause()

    async def _pause(self) -> bool:
        if not self._active_playlist_id:
            return False
        self._paused = True
        self._pause_event.clear()
        # End the current runner so it doesn't advance while paused
        await self._end_runner()
        # compute remaining_ms eagerly if we have an active item running
        try:
            if self._item_start_ts and self._item_effective_duration_ms:
                elapsed_ms = int((time.monotonic() - self._item_start_ts) * 1000)
                remaining = max(0, self._item_effective_duration_ms - elapsed_ms)
                self._remaining_ms = remaining
                self._remaining_for_order_pos = (
                    self._active_index % len(self._order)
                    if self._order
                    else self._active_index
                )
        except Exception:  # noqa: BLE001, S110
            # leave remaining as-is
            pass
        try:
            if self._active_playlist_id:
                try:
                    _, _, _, _, scene_id, _ = self._current_item_info()
                except Exception:  # noqa: BLE001
                    scene_id = None
                self._core.events.fire_event(
                    PlaylistPausedEvent(
                        self._active_playlist_id,
                        self._active_index,
                        scene_id,
                        effective_duration_ms=self._item_effective_duration_ms,
                        remaining_ms=self._remaining_ms,
                    )
                )
        except Exception:  # noqa: BLE001, S110
            pass
        return True

    async def resume(self) -> bool:
        """Resume a paused playlist."""
        async with self._lock:
            return self._resume()

    def _resume(self) -> bool:
        if not self._active_playlist_id:
            return False
        self._paused = False
        self._pause_event.set()
        # restart runner if needed; runner will use _remaining_ms if present
        if not self._task:
            self._task = asyncio.create_task(self._runner(self._active_playlist_id))
        try:
            # include scene_id where possible
            scene_id = None
            try:
                _, _, _, _, scene_id, _ = self._current_item_info()
            except Exception:  # noqa: BLE001
                scene_id = None
            self._core.events.fire_event(
                PlaylistResumedEvent(
                    self._active_playlist_id,
                    self._active_index,
                    scene_id,
                    effective_duration_ms=self._item_effective_duration_ms,
                    remaining_ms=self._remaining_ms,
                )
            )
        except Exception:  # noqa: BLE001, S110
            pass
        return True

    def recovery_checkpoint(self) -> PlaylistRecoveryCheckpoint:
        """Return a JSON-safe snapshot of playlist execution, if running."""
        if not self._active_playlist_id:
            return {"active": False}
        remaining_ms = self._remaining_ms
        order_pos = self._active_index % len(self._order) if self._order else 0
        if (
            remaining_ms is None
            and self._item_start_ts is not None
            and self._item_effective_duration_ms is not None
        ):
            elapsed = int((time.monotonic() - self._item_start_ts) * 1000)
            remaining_ms = max(0, self._item_effective_duration_ms - elapsed)
        return {
            "active": True,
            "paused": self._paused,
            "playlist_id": self._active_playlist_id,
            "index": self._active_index,
            "order": list(self._order),
            "runtime_items": copy.deepcopy(self._runtime_items or []),
            "mode_override": self._mode_override,
            "timing_override": copy.deepcopy(self._timing_override),
            "effective_duration_ms": self._item_effective_duration_ms,
            "remaining_ms": remaining_ms,
            "remaining_for_order_pos": order_pos,
            "playlist": self._playing.model_dump() if self._playing else {},
        }

    async def restore_checkpoint(self, checkpoint: PlaylistRecoveryCheckpoint) -> bool:
        """Restore a previously running playlist without reactivating its scene.
        What has changed in the playlist since the checkpoint counts at once
        (_follow_change). Raises CheckpointRefused, and disturbs nothing, when
        the playlist or an item in it is not valid."""
        async with self._lock:
            return await self._restore_checkpoint(checkpoint)

    async def _restore_checkpoint(self, checkpoint: PlaylistRecoveryCheckpoint) -> bool:
        pid = checkpoint.get("playlist_id")
        if not pid or pid not in self._playlists:
            _LOGGER.warning("Cannot restore missing playlist %s", pid)
            return False
        items = checkpoint.get("runtime_items")
        if not isinstance(items, list) or not items:
            _LOGGER.warning(
                "Cannot restore playlist %s without runtime items", self.log_name(pid)
            )
            return False
        stored = self._core.config.playlists[pid]
        # A checkpoint of an older version doesn't have the playlist.
        checkpointed = checkpoint.get("playlist")
        try:
            playing = Playlist.model_validate(checkpointed) if checkpointed else stored
            for item in items:
                PlaylistItem.model_validate(item)
        except ValidationError as err:
            raise CheckpointRefused(f"playlist {pid} as it was: {err}") from err
        await self._stop()
        if pid not in self._playlists:
            # Deleted while the one before it stopped.
            return False
        stored = self._core.config.playlists[pid]
        self._runtime_items = items
        self._mode_override = checkpoint.get("mode_override")
        self._timing_override = checkpoint.get("timing_override")
        self._active_playlist_id = pid
        self._active_index = max(0, int(checkpoint.get("index", 0)))
        order = checkpoint.get("order")
        if (
            isinstance(order, list)
            and len(order) == len(items)
            and all(
                isinstance(index, int) and 0 <= index < len(items) for index in order
            )
        ):
            self._order = order
        else:
            self._order = []
            self._ensure_order(self._playlists[pid], items)
        self._item_effective_duration_ms = checkpoint.get("effective_duration_ms")
        self._remaining_ms = checkpoint.get("remaining_ms")
        self._remaining_for_order_pos = checkpoint.get("remaining_for_order_pos")
        self._paused = bool(checkpoint.get("paused", False))
        if self._paused:
            self._pause_event.clear()
        else:
            self._pause_event.set()
        self._playing = playing
        items_now = self._items_to_follow(playing, stored)
        goes_on = True
        if self._has_changed(playing, stored, items_now):
            if not items_now:
                await self._stop()
                return True
            goes_on = self._adopt(playing, stored, items_now)
        self._skip_scene_on_resume = goes_on
        self._say_player_changed()
        if goes_on or not self._paused:
            self._task = asyncio.create_task(self._runner(pid))
        return True

    async def _advance_index(self, direction: int) -> bool:
        """Common logic for advancing playlist index forward or backward.

        Args:
            direction: +1 for next, -1 for prev

        Returns:
            True if successful, False if no active playlist
        """
        if not self._active_playlist_id:
            return False

        playlist = self._playlists.get(self._active_playlist_id)

        # Check if we're wrapping around
        if direction > 0:
            will_wrap = self._active_index == len(self._order) - 1
        else:
            will_wrap = self._active_index == 0

        # Ensure order exists, regenerating shuffle if wrapping
        if will_wrap:
            self._ensure_order(
                playlist,
                self._runtime_items,
                desired_mode=self._effective_mode(playlist),
            )
        else:
            self._ensure_order(playlist, self._runtime_items)

        self._active_index = (self._active_index + direction) % len(self._order)

        # Restart runner to pick up new index immediately
        await self._end_runner()
        self._task = asyncio.create_task(
            self._runner(self._active_playlist_id, skipped_to=True)
        )
        return True

    async def prev(self) -> bool:
        """Go to previous item immediately."""
        async with self._lock:
            return await self._advance_index(-1)

    async def next(self) -> bool:
        """Skip to the next item immediately."""
        async with self._lock:
            return await self._advance_index(+1)

    def _time_left_ms(self) -> int | None:
        """What is left of the item that is up, also while paused. None until
        its scene begins."""
        position = self._active_index % len(self._order)
        if self._remaining_ms is not None and self._remaining_for_order_pos == position:
            return int(self._remaining_ms)
        if self._item_start_ts and self._item_effective_duration_ms:
            elapsed_ms = int((time.monotonic() - self._item_start_ts) * 1000)
            return max(0, self._item_effective_duration_ms - elapsed_ms)
        return None

    def player(self) -> PlayerState | None:
        """What plays now, or None when nothing does."""
        if self._active_playlist_id is None:
            return None
        playlist = self._stored_playlist()
        items = self._items_played()
        return PlayerState(
            playlist_id=self._active_playlist_id,
            paused=self._paused,
            mode=self._effective_mode(playlist),
            timing=PlaylistTiming.model_validate(
                self._get_timing_for_playlist(playlist)
            ),
            order=list(self._order),
            scene_ids=[items[index].scene_id for index in self._order],
            position=self._active_index % len(self._order),
            duration_ms=self._item_effective_duration_ms,
            remaining_ms=self._time_left_ms(),
        )

    async def get_state(self) -> dict:
        """player(), as v1 answers it: without what is not known."""
        state: dict[str, object] = {
            "active_playlist": self._active_playlist_id,
            "index": self._active_index,
            "paused": self._paused,
        }
        player = self.player()
        if player is None:
            return state
        state["order"] = player.order
        state["scenes"] = player.scene_ids
        state["scene_id"] = player.scene_id
        state["timing"] = self._get_timing_for_playlist(self._stored_playlist())
        state["mode"] = player.mode
        if player.duration_ms is not None:
            state["effective_duration_ms"] = player.duration_ms
        if player.remaining_ms is not None:
            state["remaining_ms"] = player.remaining_ms
        return state
