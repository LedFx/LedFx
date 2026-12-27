"""Runtime silence-scene handling and crash-safe operational recovery."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import Awaitable, Callable
from concurrent.futures import Future, ThreadPoolExecutor
from enum import Enum
from functools import partial
from typing import TYPE_CHECKING, Annotated, Literal, NamedTuple, NotRequired, TypeGuard

from pydantic import SkipValidation, TypeAdapter, ValidationError
from typing_extensions import TypedDict

from ledfx.configuration.fields import SceneId, VirtualId
from ledfx.configuration.models import EffectPart
from ledfx.consts import SILENCE_RECOVERY_FILE_NAME
from ledfx.effects import without_missing_virtuals
from ledfx.events import (
    AudioSourceErrorEvent,
    BaseConfigUpdateEvent,
    EffectClearedEvent,
    EffectSetEvent,
    EffectUpdatedEvent,
    Event,
    PlaylistAdvancedEvent,
    Resource,
    ResourceChangedEvent,
    SilenceSceneEnteredEvent,
    SilenceSceneExitedEvent,
    VirtualPauseEvent,
)
from ledfx.fsutil import fsync_directory, write_atomically
from ledfx.loop_thread import assert_loop_thread, call_on_loop
from ledfx.playlists import CheckpointRefused, PlaylistRecoveryCheckpoint
from ledfx.scenes import sets_its_virtual
from ledfx.temporary_effects import PreviousEffect
from ledfx.virtuals import EffectRejected, OffBecause

if TYPE_CHECKING:
    from ledfx.configuration.models import SilenceSceneConfig
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

# Between two beats of a drum it is silent too: the pages see sound at once, but
# silence only once it holds.
HOLDS_AFTER_SECONDS = 1.0

# A busy disk can take seconds to write the journal, and the loop must not wait for
# it. One thread for the whole process, so that nothing overtakes a write that was
# given up: not its delete, and not the read of a LedFx that restarted in place.
_JOURNAL_THREAD = ThreadPoolExecutor(
    max_workers=1, thread_name_prefix="silence-journal"
)
# How long a start waits for the disk before it goes on without the journal.
READ_WITHIN_SECONDS = 10.0

SilenceSceneState = Literal[
    "normal",
    "silence_pending",
    "activating",
    "silence_active",
    "restoring",
    "startup_recovery",
    "recovery_failed",
]


class ShownSilence(NamedTuple):
    """What the pages see of it."""

    state: SilenceSceneState
    audio_silent: bool | None  # None until the audio was heard
    reason: str | None  # what last changed audio_silent
    recovery_pending: bool
    # Whether LedFx sends to no light until the sound is back (let_go).
    lights_let_go: bool


class StartupRecoveryOutcome(Enum):
    NO_RECOVERY = "no_recovery"
    RECOVERED = "recovered"
    RECOVERY_PENDING = "recovery_pending"
    RECOVERY_FAILED = "recovery_failed"


class SavedOffBecause(TypedDict):
    by_virtual_id: str
    reason: Literal["same_leds", "same_device"]


class SavedPart(TypedDict):
    type: str
    config: dict[str, object]


class VirtualRecoverySnapshot(TypedDict):
    active: bool
    # Read with get: a journal may leave them out.
    effect_type: NotRequired[str | None]
    effect_config: NotRequired[dict[str, object] | None]
    # Left out when the effect has none.
    effect_parts: NotRequired[dict[str, SavedPart]]
    # Whether the effect ran without being stored. Older journals lack it.
    runs_unstored: NotRequired[bool]
    # For which other virtual it was off. Older journals lack it, and one that
    # this version can't read still counts (_read_off_because).
    off_because: NotRequired[Annotated[SavedOffBecause | None, SkipValidation]]


class SilenceRecoverySnapshot(TypedDict, total=False):
    version: int
    phase: str
    silence_scene_id: str | None
    virtuals: dict[str, VirtualRecoverySnapshot]
    playlist: PlaylistRecoveryCheckpoint


# What _valid_snapshot checks a journal against, strictly: 1 is no bool, and "5"
# no int.
_SAVED_VIRTUALS = TypeAdapter(dict[str, VirtualRecoverySnapshot])
_PLAYING = TypeAdapter(PlaylistRecoveryCheckpoint)


def _read_off_because(virtual_id: str, saved: object) -> OffBecause | None:
    """None also for one that this version can't read: it is only shown, and the
    light comes back without it."""
    if not isinstance(saved, dict):
        return None
    by_virtual_id, reason = saved.get("by_virtual_id"), saved.get("reason")
    if not isinstance(by_virtual_id, str) or reason not in ("same_leds", "same_device"):
        return None
    return OffBecause(virtual_id, by_virtual_id, reason)


def _invalidate(path: str) -> None:
    """Delete the journal at path, if there is one. One that can't be deleted says
    that it doesn't count any more. Raises OSError when neither works."""
    try:
        os.unlink(path)
    except FileNotFoundError:
        return
    except OSError:
        cancelled: SilenceRecoverySnapshot = {
            "version": SilenceSceneController.JOURNAL_VERSION,
            "phase": "cancelled",
        }
        write_atomically(path, json.dumps(cancelled))
        return
    fsync_directory(os.path.dirname(path))


class SilenceSceneController:
    JOURNAL_VERSION = 1

    def __init__(self, ledfx: LedFxCore) -> None:
        self._ledfx = ledfx
        self._journal_path = os.path.join(ledfx.config_dir, SILENCE_RECOVERY_FILE_NAME)
        self._state: SilenceSceneState = "normal"
        self._silent: bool | None = None
        self._timer: asyncio.TimerHandle | None = None
        self._operation: asyncio.Task[None] | None = None
        self._operation_lock = asyncio.Lock()
        self._monitoring = False
        # Whether the controller listens to the audio, which keeps the
        # stream open while the silence scene is enabled.
        self._audio_subscribed = False
        self._override_active = False
        self._resume_after_activation = False
        self._journal: SilenceRecoverySnapshot | None = None
        self._recovery_failed = False
        # Whether the silence let go of the lights, and holds the playlist too.
        self._lights_let_go = False
        self._playlist_waits = False
        self._last_reason: str | None = None
        self._last_reported_active: bool | None = None
        self._source_forced_silence = False
        self._shown = self._now()
        self._show_timer: asyncio.TimerHandle | None = None

        for event_type in (
            Event.EFFECT_SET,
            Event.EFFECT_UPDATED,
            Event.EFFECT_CLEARED,
            Event.SCENE_ACTIVATED,
            Event.PLAYLIST_STARTED,
            Event.PLAYLIST_STOPPED,
            Event.PLAYLIST_PAUSED,
            Event.PLAYLIST_RESUMED,
            Event.PLAYLIST_ADVANCED,
        ):
            ledfx.events.add_listener(self._on_user_operation, event_type)
        ledfx.events.add_listener(self._on_virtual_switched, Event.VIRTUAL_PAUSE)
        ledfx.events.add_listener(self._on_config_update, Event.BASE_CONFIG_UPDATE)
        ledfx.events.add_listener(
            self._on_audio_device_change, Event.AUDIO_INPUT_DEVICE_CHANGED
        )
        ledfx.events.add_listener(self._on_audio_source_error, Event.AUDIO_SOURCE_ERROR)
        ledfx.events.add_listener(self._on_shutdown, Event.LEDFX_SHUTDOWN)

    @property
    def state(self) -> SilenceSceneState:
        return self._state

    @property
    def shown(self) -> ShownSilence:
        """What the pages were last told of, and see when they read it."""
        return self._shown

    @property
    def recovery_pending(self) -> bool:
        """Whether what played before the silence scene is still to come back."""
        return self._journal is not None or self._recovery_failed

    def status(self) -> dict[str, object]:
        settings = self._ledfx.config.silence_scene
        return {
            "enabled": settings.enabled,
            "scene_id": settings.scene_id,
            "timeout_seconds": settings.timeout_seconds,
            "audio_silent": self._silent,
            "timeout_pending": self._state == "silence_pending",
            "silence_scene_active": self._state == "silence_active",
            "restoring": self._state in ("restoring", "startup_recovery"),
            "state": self._state,
            "reason": self._last_reason,
            "recovery_pending": self.recovery_pending,
        }

    def start_monitoring(self) -> None:
        self._monitoring = True
        if self._ledfx.config.silence_scene.enabled:
            self._ensure_audio_monitor()
        if self._source_forced_silence:
            self._handle_activity(
                False, self._last_reason or "audio_source_unavailable"
            )
            return
        volume = self._ledfx.audio_service.measured_volume()
        if volume is not None:
            self._handle_activity(volume > self._ledfx.config.audio.min_volume, "audio")

    def stop_monitoring(self) -> None:
        self._monitoring = False
        self._cancel_timer()
        self._cancel_showing()
        self._release_audio_monitor()

    def _ensure_audio_monitor(self) -> None:
        if self._audio_subscribed:
            return
        try:
            self._ledfx.audio_service.subscribe(self._keep_audio_source_active)
        except Exception:
            _LOGGER.exception("Could not start audio monitoring for silence scene")
            return
        self._audio_subscribed = True

    def _release_audio_monitor(self) -> None:
        if not self._audio_subscribed:
            return
        self._ledfx.audio_service.unsubscribe(self._keep_audio_source_active)
        self._audio_subscribed = False

    def _keep_audio_source_active(self) -> None:
        pass

    def report_volume(self, volume: float | None) -> None:
        """Called by the audio callback; dispatch only classification changes."""
        if volume is None or self._source_forced_silence:
            return
        min_volume = self._ledfx.config.audio.min_volume
        active = volume > min_volume
        if active == self._last_reported_active:
            return
        self._last_reported_active = active
        self._tell_loop(active, "audio")

    def report_source_silence(self, reason: str) -> None:
        self._source_forced_silence = True
        self._last_reported_active = False
        self._last_reason = reason
        self._tell_loop(False, reason)

    def report_source_unknown(self, reason: str) -> None:
        self._source_forced_silence = False
        self._last_reported_active = None
        self._last_reason = reason
        self._tell_loop(None, reason)

    def _tell_loop(self, active: bool | None, reason: str) -> None:
        """Safe from any thread."""
        loop = self._ledfx.loop
        if loop.is_running():
            call_on_loop(loop, self._handle_activity, active, reason)

    def _handle_activity(self, active: bool | None, reason: str) -> None:
        if not self._monitoring:
            return
        self._last_reason = reason
        self._silent = None if active is None else not active
        self._follow_activity(active)
        if active:
            self._show()
        else:
            self._show_once_it_holds()

    def _follow_activity(self, active: bool | None) -> None:
        """Start or end the silence scene, or its wait."""
        if self._recovery_failed:
            return
        if active is None:
            self._cancel_timer()
            if self._state == "silence_pending":
                self._set_state("normal")
            return

        if self._journal is not None:
            self._cancel_timer()
            if self._state == "activating":
                if active is True:
                    self._resume_after_activation = True
            elif self._state == "silence_active":
                if active is True:
                    self._begin_restore()
            elif self._state != "restoring":
                self._begin_restore()
            return

        if active:
            self._cancel_timer()
            if self._state == "silence_pending":
                self._set_state("normal")
            elif self._state == "activating":
                self._resume_after_activation = True
            elif self._state == "silence_active":
                self._begin_restore()
            return

        if self._state in ("activating", "silence_active", "restoring"):
            return

        if not self._ledfx.config.silence_scene.enabled:
            return
        if self._state == "normal":
            self._set_state("silence_pending")
            delay = self._ledfx.config.silence_scene.timeout_seconds
            self._timer = self._ledfx.loop.call_later(delay, self._timeout_elapsed)

    def _timeout_elapsed(self) -> None:
        self._timer = None
        if (
            not self._monitoring
            or self._state != "silence_pending"
            or not self._ledfx.config.silence_scene.enabled
            or self._silent is not True
        ):
            if self._state == "silence_pending":
                self._set_state("normal")
            return
        self._start_operation(self._activate)

    def _start_operation(self, work: Callable[[], Awaitable[None]]) -> None:
        """Run work once the operation before it has ended."""
        self._operation = asyncio.create_task(self._run_operation(work))

    def _start_operation_at_once(self, work: Callable[[], Awaitable[None]]) -> None:
        """Run work in the place of the operation that runs."""
        if self._operation is not None:
            self._operation.cancel()
        self._start_operation(work)

    async def _run_operation(self, work: Callable[[], Awaitable[None]]) -> None:
        operation = asyncio.current_task()
        try:
            async with self._operation_lock:
                await work()
        finally:
            if self._operation is operation:
                self._operation = None

    def _begin_restore(self) -> None:
        if self._state == "activating":
            self._resume_after_activation = True
            return
        if self._operation is not None and not self._operation.done():
            return
        self._set_state("restoring")
        self._start_operation(self._restore)

    async def _restore(self) -> None:
        await self._bring_back(then_wait_for=self._last_reason or "audio")

    async def _bring_back(self, *, then_wait_for: str) -> None:
        """Undo what the silence did to the lights, if it did anything."""
        if self._lights_let_go:
            await self._take_lights_back(then_wait_for=then_wait_for)
        elif self._journal is not None:
            await self._restore_snapshot(self._journal, then_wait_for=then_wait_for)

    async def _activate(self) -> None:
        if not self._silence_scene_is_due():
            return
        settings = self._ledfx.config.silence_scene
        scene_id = settings.scene_id
        if not settings.enabled:
            self._set_state("normal")
            return
        if settings.action == "let_go":
            await self._let_go_of_lights()
            return
        if scene_id and self._ledfx.scenes.get(scene_id) is None:
            _LOGGER.warning(
                "Silence scene is enabled but its selected scene is unavailable"
            )
            self._set_state("normal")
            return

        # Nothing changes before the journal is on the disk. The sound, the user or
        # a new setting can still call the silence scene off, as during its timeout.
        try:
            snapshot = self._capture(scene_id)
            written = await self._write_journal(snapshot)
        except asyncio.CancelledError:
            # LedFx stops. The thread still does this, after the write.
            _JOURNAL_THREAD.submit(_invalidate, self._journal_path)
            raise
        except Exception:
            _LOGGER.exception("Could not capture the pre-silence operational state")
            self._set_state("normal")
            return
        if not self._silence_scene_is_due():
            await self._drop_journal()
            return
        if not written:
            _LOGGER.error(
                "Silence scene not activated: recovery snapshot could not be persisted"
            )
            self._set_state("normal")
            return

        self._set_state("activating")
        try:
            # Again, as a playlist can have gone on during the write. This and the
            # pause begin in one event-loop turn; the pause sets the runner's paused
            # flag before yielding to its cancellation.
            snapshot = self._capture(scene_id)
            self._journal = snapshot
            # The next start needs this one too. Nothing waits for it: until it is on
            # the disk, the first one is.
            self._start_writing(snapshot)
            if snapshot["playlist"].get("active"):
                with self._ledfx.events.automated():
                    await self._ledfx.playlists.pause()
            if scene_id:
                with self._ledfx.events.automated():
                    activated = self._ledfx.scenes.activate(
                        scene_id, save_config_after=False, persist=False, strict=True
                    )
                if not activated:
                    await self._restore_snapshot(snapshot)
                    return
            else:
                with self._ledfx.events.automated():
                    for virtual in self._ledfx.virtuals.values():
                        virtual_id = virtual.id
                        self._ledfx.virtuals.clear_effect(virtual_id, store=False)
                        # Flush the final zero frame while the virtual is still
                        # active; deactivation first would suppress its update.
                        virtual.clear_frame()
                    self._ledfx.devices.keep_dark()
                    # Then turn off the other devices that nothing uses now.
                    self._ledfx.virtuals.check_and_deactivate_devices()
            await asyncio.sleep(0)
            self._set_state("silence_active")
            if self._resume_after_activation or self._silent is False:
                self._resume_after_activation = False
                await self._restore_snapshot(
                    snapshot, then_wait_for=self._last_reason or "audio"
                )
        except Exception:
            _LOGGER.exception(
                "Silence scene activation failed; restoring previous state"
            )
            await self._restore_snapshot(snapshot)

    async def _let_go_of_lights(self) -> None:
        """Stop sending, for something else to light the lights. What runs on
        them goes on, so nothing has to come back but the playlist, and a
        restart needs no journal."""
        self._set_state("activating")
        self._lights_let_go = True
        try:
            self._ledfx.devices.let_go()
            playlist = self._ledfx.playlists.recovery_checkpoint()
            if playlist["active"] and not playlist["paused"]:
                self._playlist_waits = True
                with self._ledfx.events.automated():
                    await self._ledfx.playlists.pause()
        except Exception:
            _LOGGER.exception("Could not let go of the lights; taking them back")
            await self._take_lights_back()
            return
        self._set_state("silence_active")
        if self._resume_after_activation or self._silent is False:
            self._resume_after_activation = False
            await self._take_lights_back(then_wait_for=self._last_reason or "audio")

    async def _take_lights_back(self, *, then_wait_for: str | None = None) -> None:
        """Send again to the lights that were let go, and let the playlist go
        on."""
        self._ledfx.devices.take_back()
        self._lights_let_go = False
        self._set_state("restoring")
        if self._playlist_waits:
            with self._ledfx.events.automated():
                await self._ledfx.playlists.resume()
            self._playlist_waits = False
        self._set_state("normal")
        if then_wait_for and self._silent is True:
            self._handle_activity(False, then_wait_for)

    def _silence_scene_is_due(self) -> bool:
        """Whether the timeout has passed, and nothing has called it off or begun it
        again since."""
        return (
            self._monitoring
            and self._state == "silence_pending"
            and self._timer is None
            # A newer timeout has an operation of its own, with the settings of then.
            and self._operation is asyncio.current_task()
        )

    def _capture(self, scene_id: SceneId | None) -> SilenceRecoverySnapshot:
        return {
            "version": self.JOURNAL_VERSION,
            "phase": "active",
            "silence_scene_id": scene_id,
            "virtuals": self._capture_virtuals(),
            "playlist": self._ledfx.playlists.recovery_checkpoint(),
        }

    def _capture_virtuals(self) -> dict[str, VirtualRecoverySnapshot]:
        """What each virtual shows, or what comes after a temporary effect:
        that one is over when the sound is back."""
        captured: dict[str, VirtualRecoverySnapshot] = {}
        for virtual_id in self._ledfx.virtuals.ids():
            effect = self._ledfx.virtuals.lasting_effect(virtual_id)
            off_because = self._ledfx.virtuals.lasting_off_because(virtual_id)
            captured[virtual_id] = {
                "active": self._ledfx.virtuals.will_run(virtual_id),
                "effect_type": effect.type if effect is not None else None,
                "effect_config": effect.config.as_dict()
                if effect is not None
                else None,
                "runs_unstored": effect is not None and effect.runs_unstored,
                "off_because": {
                    "by_virtual_id": off_because.by_virtual_id,
                    "reason": off_because.reason,
                }
                if off_because is not None
                else None,
            }
            if effect is not None and effect.parts:
                captured[virtual_id]["effect_parts"] = {
                    name: {"type": part.type, "config": part.config}
                    for name, part in effect.parts.items()
                }
        return captured

    async def _restore_snapshot(
        self, snapshot: SilenceRecoverySnapshot, *, then_wait_for: str | None = None
    ) -> bool:
        self._set_state("restoring")
        complete = self._restore_virtuals(snapshot.get("virtuals", {}))
        self._ledfx.devices.end_dark()

        playlist = snapshot.get("playlist", {"active": False})
        playlist_id = playlist.get("playlist_id")
        if playlist.get("active") and playlist_id not in self._ledfx.playlists.ids():
            _LOGGER.warning(
                "Recovery snapshot references missing playlist %s", playlist_id
            )
        elif playlist.get("active"):
            try:
                with self._ledfx.events.automated():
                    if not await self._ledfx.playlists.restore_checkpoint(playlist):
                        _LOGGER.warning(
                            "Could not fully restore the pre-silence playlist state"
                        )
                        complete = False
            except CheckpointRefused as err:
                # Refused again at every retry, so the snapshot counts as
                # restored. Kept, it would block the silence scene for good.
                _LOGGER.warning("The pre-silence playlist stays off: %s", err)
            except Exception:
                _LOGGER.exception("Could not restore the pre-silence playlist")
                complete = False
        await asyncio.sleep(0)

        # All that changed for the silence is back, so what the user does from here on
        # has nothing to do with it, also while the disk still deletes the journal.
        self._journal = None if complete else snapshot
        self._set_state("normal")
        if complete and then_wait_for and self._silent is True:
            # Silent again already. This comes before the delete, as the user can call
            # that silence off while the disk works.
            self._handle_activity(False, then_wait_for)
        if complete and await self._drop_journal():
            return True
        self._journal = snapshot
        _LOGGER.error(
            "Silence recovery is incomplete; durable snapshot retained for retry"
        )
        return False

    def _restore_virtuals(self, virtuals: dict[str, VirtualRecoverySnapshot]) -> bool:
        """Put these back as they were before the silence. The others, which
        somebody or a scene changed since, keep their pixels. False when one could
        not be put back, and another try may help."""
        complete = True
        changed_since = [
            virtual
            for virtual in self._ledfx.virtuals.values()
            if virtual.id not in virtuals
            and virtual.active
            # One that was just cleared still fades out, and wants no pixels.
            and virtual.running_effect is not None
        ]
        with self._ledfx.events.automated():
            for stored_id, saved in virtuals.items():
                virtual_id = VirtualId(stored_id)
                virtual = self._ledfx.virtuals.get(virtual_id)
                if virtual is None:
                    _LOGGER.warning(
                        "Recovery snapshot references missing virtual %s", virtual_id
                    )
                    continue
                try:
                    self._restore_effect(virtual_id, saved)
                    self._ledfx.virtuals.set_runtime_active(
                        virtual_id,
                        saved.get("active", True),
                        off_because=_read_off_because(
                            virtual_id, saved.get("off_because")
                        ),
                    )
                except EffectRejected as err:
                    _LOGGER.warning(
                        "Could not bring back the effect of virtual %s: %s",
                        self._ledfx.virtuals.log_name(virtual_id),
                        err,
                    )
                    # Without a segment it can run nothing, however often tried.
                    if virtual._devices:
                        complete = False
                except Exception:
                    _LOGGER.exception(
                        "Could not restore virtual %s from silence snapshot",
                        virtual.log_name,
                    )
                    complete = False
            for virtual in changed_since:
                if not virtual.active:  # one that came back took its pixels
                    self._ledfx.virtuals.set_runtime_active(virtual.id, True)
        self._ledfx.virtuals.store_which_run()
        return complete

    def _restore_effect(
        self, virtual_id: VirtualId, saved: VirtualRecoverySnapshot
    ) -> None:
        """Put back the effect from before the silence. One this version refuses
        stays off, and the virtual keeps the effect it has."""
        effect_type = saved.get("effect_type")
        if not effect_type:
            self._ledfx.virtuals.clear_effect(virtual_id, store=False)
            return
        effect_config = saved.get("effect_config") or {}
        try:
            config = self._ledfx.effects.validate_config(effect_type, effect_config)
        except (KeyError, ValidationError) as err:
            # Refused again at every retry, so the virtual counts as restored.
            # A snapshot kept for it would block the silence scene for good.
            _LOGGER.warning(
                "The pre-silence effect %s of virtual %s stays off: %r",
                effect_type,
                self._ledfx.virtuals.log_name(virtual_id),
                err,
            )
            return
        # A virtual it names may have been deleted meanwhile.
        config = without_missing_virtuals(config, self._ledfx.virtuals.ids())
        parts = self._saved_parts(effect_type, saved)
        self._ledfx.virtuals.bring_back_effect(
            virtual_id,
            PreviousEffect(
                type=effect_type,
                config=config,
                runs_unstored=saved.get("runs_unstored", False),
                parts=parts,
            ),
            run=saved.get("active", True),
        )

    def _saved_parts(
        self, effect_type: str, saved: VirtualRecoverySnapshot
    ) -> dict[str, EffectPart]:
        """The parts of the effect from before the silence, without those that this
        version refuses."""
        stored = {
            name: EffectPart(type=part["type"], config=part["config"])
            for name, part in saved.get("effect_parts", {}).items()
        }
        if not stored:
            return stored
        effects, virtual_ids = self._ledfx.effects, self._ledfx.virtuals.ids()
        parts = effects.usable_parts(effect_type, stored)
        for part in parts.values():
            config = effects.validate_config(part.type, part.config)
            part.config = without_missing_virtuals(config, virtual_ids).as_dict()
        return parts

    async def recover_startup(self) -> StartupRecoveryOutcome:
        """Restore any durable snapshot before configured startup scene/playlist."""
        try:
            snapshot = await asyncio.wait_for(
                asyncio.get_running_loop().run_in_executor(
                    _JOURNAL_THREAD, self._read_journal
                ),
                READ_WITHIN_SECONDS,
            )
        except FileNotFoundError:
            return StartupRecoveryOutcome.NO_RECOVERY
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as err:
            self._recovery_failed = True
            self._set_state("recovery_failed")
            _LOGGER.error(
                "Could not read silence recovery journal at %s; preserving it and "
                "skipping configured startup scene/playlist: %r",
                self._journal_path,
                err,
            )
            return StartupRecoveryOutcome.RECOVERY_FAILED

        if getattr(self._ledfx, "stopping", False):
            # A stop began during the read, and its shutdown has blanked the
            # LEDs. Keep the journal: the next start recovers from it.
            _LOGGER.info("LedFx is stopping: leaving silence recovery for next start")
            return StartupRecoveryOutcome.RECOVERY_PENDING

        if not self._valid_snapshot(snapshot):
            self._recovery_failed = True
            self._set_state("recovery_failed")
            _LOGGER.error(
                "Invalid or unsupported silence recovery journal at %s; preserving "
                "it and skipping configured startup scene/playlist",
                self._journal_path,
            )
            return StartupRecoveryOutcome.RECOVERY_FAILED
        if snapshot.get("phase") == "cancelled":
            await self._drop_journal()
            return StartupRecoveryOutcome.NO_RECOVERY

        self._journal = snapshot
        self._set_state("startup_recovery")
        if await self._restore_snapshot(snapshot):
            return StartupRecoveryOutcome.RECOVERED
        return StartupRecoveryOutcome.RECOVERY_PENDING

    def _read_journal(self) -> object:
        with open(self._journal_path, encoding="utf-8") as file:
            return json.load(file)

    def _valid_snapshot(self, snapshot: object) -> TypeGuard[SilenceRecoverySnapshot]:
        if not isinstance(snapshot, dict):
            return False
        if snapshot.get("version") != self.JOURNAL_VERSION:
            return False
        if snapshot.get("phase") == "cancelled":
            return True
        # Otherwise virtuals and playlist have to be there, though the type lets
        # them be left out. A playlist that doesn't play is only checked for that.
        playlist = snapshot.get("playlist")
        if not isinstance(playlist, dict) or not isinstance(
            playlist.get("active"), bool
        ):
            return False
        try:
            _SAVED_VIRTUALS.validate_python(snapshot.get("virtuals"), strict=True)
            if not playlist["active"]:
                return True
            _PLAYING.validate_python(playlist, strict=True)
        except ValidationError:
            return False
        if not {"playlist_id", "runtime_items", "index", "order"} <= playlist.keys():
            return False
        order = playlist["order"]
        if any(position >= len(playlist["runtime_items"]) for position in order):
            return False
        return not order or playlist["index"] < len(order)

    async def _write_journal(self, snapshot: SilenceRecoverySnapshot) -> bool:
        return await asyncio.wrap_future(self._start_writing(snapshot))

    def _start_writing(self, snapshot: SilenceRecoverySnapshot) -> Future[bool]:
        """Hand the journal over to its thread. The result is whether it got onto the
        disk."""
        text = json.dumps(snapshot, separators=(",", ":"), allow_nan=False)
        return _JOURNAL_THREAD.submit(self._write, text)

    def _write(self, text: str) -> bool:
        try:
            write_atomically(self._journal_path, text)
        except OSError as err:
            _LOGGER.error("Failed to persist silence recovery snapshot: %s", err)
            return False
        return True

    async def _drop_journal(self) -> bool:
        """Make sure that no later start restores the journal."""
        try:
            # Shielded, as a stop cancels what waits for the disk, not the delete.
            await asyncio.shield(
                asyncio.get_running_loop().run_in_executor(
                    _JOURNAL_THREAD, _invalidate, self._journal_path
                )
            )
            return True
        except OSError as err:
            _LOGGER.error("Failed to clear silence recovery journal: %s", err)
            return False

    def _on_virtual_switched(self, event: VirtualPauseEvent) -> None:
        """Who switches a virtual on wants to see it, also in the silence."""
        if self._lights_let_go and not event.paused:
            self._on_user_operation(event)

    def _on_user_operation(self, event: Event) -> None:
        if getattr(event, "_automated", False):
            return
        skip = event if isinstance(event, PlaylistAdvancedEvent) else None
        if self._state == "silence_pending":
            if skip is None:  # after a skip, the silence goes on
                self._cancel_timer()
                self._set_state("normal")
            return
        if self._state not in ("activating", "silence_active", "restoring"):
            return
        if self._lights_let_go and event.event_type == Event.EFFECT_CLEARED:
            return  # it asks for no light, as when a device or virtual is deleted
        # Playlist-driven scene changes are automatic; an explicit playlist
        # start/stop/skip or direct scene/effect operation is a deliberate override.
        if (
            event.event_type == Event.SCENE_ACTIVATED
            and getattr(event, "scene_id", None)
            == self._ledfx.config.silence_scene.scene_id
        ):
            return
        if self._is_dark() and isinstance(
            event, EffectSetEvent | EffectUpdatedEvent | EffectClearedEvent
        ):
            self._leave_to_the_user(VirtualId(event.virtual_id))
            return
        _LOGGER.info(
            "Silence override superseded by user operation (event=%s)",
            event.event_type,
        )
        self._start_cancelling_override(skip)

    def _is_dark(self) -> bool:
        """Whether the silence keeps the lights dark now."""
        return (
            self._state == "silence_active"
            and self._journal is not None
            and self._journal.get("silence_scene_id") is None
        )

    def _leave_to_the_user(self, virtual_id: VirtualId) -> None:
        """Somebody changed the effect on this virtual in the dark. It stays as it
        is now when the sound is back; the others stay dark until then."""
        # So that its devices go dark again if it is cleared, also those that were
        # off before.
        self._ledfx.devices.keep_dark()
        if self._journal is None or virtual_id not in self._journal["virtuals"]:
            return
        if self._runs_a_temporary_effect(virtual_id):
            return  # what ran before the silence still comes back
        _LOGGER.info(
            "Virtual %s was changed in the silence: only the others stay dark",
            self._ledfx.virtuals.log_name(virtual_id),
        )
        others = {
            other: saved
            for other, saved in self._journal["virtuals"].items()
            if other != virtual_id
        }
        self._journal = {**self._journal, "virtuals": others}
        self._start_writing(self._journal)

    def _runs_a_temporary_effect(self, virtual_id: VirtualId) -> bool:
        """Whether one runs that replaced nothing, as nothing runs in the dark."""
        virtual = self._ledfx.virtuals.get(virtual_id)
        return (
            virtual is not None
            and virtual.running_effect is not None
            and self._ledfx.virtuals.lasting_effect(virtual_id) is None
        )

    def someone_asks_for_light(self) -> None:
        """Take the lights back for something a person asks to see that is no
        effect, scene or playlist: a flash, a forced color, a DMX wash. A
        silence scene stays on, as LedFx sends then and it shows. Loop only."""
        assert_loop_thread(self._ledfx.loop)
        if self._lights_let_go:
            _LOGGER.info("Taking the lights back: somebody asks to see something")
            self._start_cancelling_override(None)

    def _start_cancelling_override(self, skip: PlaylistAdvancedEvent | None) -> None:
        self._start_operation_at_once(partial(self._cancel_override, skip))

    async def _cancel_override(self, skip: PlaylistAdvancedEvent | None) -> None:
        """Leave the lights as the user has them now, and give up what was to come
        back. After a skip, the rest of what the silence changed does come back."""
        # Before the disk's work, so that nothing brings it back meanwhile.
        given_up, self._journal = self._journal, None
        self._cancel_timer()
        if self._lights_let_go:
            self._ledfx.devices.take_back()
            self._lights_let_go = False
        self._set_state("normal")
        playlist_waited, self._playlist_waits = self._playlist_waits, False
        if playlist_waited and skip is not None:
            with self._ledfx.events.automated():
                await self._ledfx.playlists.resume()
        if given_up is not None:
            try:
                if skip is not None:
                    await self._go_on_from(skip.scene_id, given_up)
            finally:
                # Not before: what came back lights its devices already.
                self._ledfx.devices.end_dark()
            if not await self._drop_journal():
                self._journal = given_up
                _LOGGER.critical(
                    "Manual override could not invalidate silence recovery journal"
                )

    async def _go_on_from(
        self, scene_id: str | None, snapshot: SilenceRecoverySnapshot
    ) -> None:
        """Bring back the virtuals that the scene skipped to leaves alone, and let
        the playlist go on, unless it was paused before the silence."""
        scene = self._ledfx.config.scenes.get(scene_id or "")
        left_alone = dict(snapshot.get("virtuals", {}))
        if scene is not None:
            for virtual_id, entry in scene.virtuals.items():
                if sets_its_virtual(entry):
                    left_alone.pop(virtual_id, None)
        self._restore_virtuals(left_alone)
        if not snapshot.get("playlist", {}).get("paused"):
            with self._ledfx.events.automated():
                await self._ledfx.playlists.resume()

    def _on_config_update(self, event: BaseConfigUpdateEvent) -> None:
        if "audio" in event.config:
            self._last_reported_active = None
            volume = self._ledfx.audio_service.measured_volume()
            if volume is not None:
                self.report_volume(volume)
        if "silence_scene" not in event.config:
            return
        self._cancel_timer()
        settings = self._ledfx.config.silence_scene
        if self._monitoring:
            if settings.enabled:
                self._ensure_audio_monitor()
            else:
                self._release_audio_monitor()
        if self._state in ("silence_active", "activating") and not self._still_shows(
            settings
        ):
            self._start_operation_at_once(self._restore_for_config_change)
        elif self._state == "silence_pending":
            self._set_state("normal")
            if settings.enabled and self._silent is True:
                self._handle_activity(False, "configuration")
        elif self._state == "normal" and settings.enabled and self._silent is True:
            self._handle_activity(False, "configuration")

    def _still_shows(self, settings: SilenceSceneConfig) -> bool:
        """Whether what the silence did to the lights is what settings ask for."""
        lets_go = settings.action == "let_go"
        if not settings.enabled or lets_go != self._lights_let_go:
            return False
        return (
            self._journal is None
            or self._journal.get("silence_scene_id") == settings.scene_id
        )

    async def _restore_for_config_change(self) -> None:
        if self._lights_let_go or self._journal is not None:
            await self._bring_back(then_wait_for="configuration")
            return
        self._set_state("normal")
        if self._silent is True:
            self._handle_activity(False, "configuration")

    def _on_audio_device_change(self, _event) -> None:
        self.report_source_unknown("audio_source_changed")

    def _on_audio_source_error(self, event: AudioSourceErrorEvent) -> None:
        if event.error_type in (
            "sendspin_device_not_found",
            "sendspin_device_unavailable",
            "sendspin_server_too_old",
        ):
            self.report_source_silence("sendspin_source_unavailable")
        elif event.error_type in (
            "snapcast_device_not_found",
            "snapcast_device_unavailable",
        ):
            self.report_source_silence("snapcast_source_unavailable")

    def _on_shutdown(self, _event) -> None:
        self.stop_monitoring()

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _now(self) -> ShownSilence:
        return ShownSilence(
            state=self._state,
            audio_silent=self._silent,
            reason=self._last_reason,
            recovery_pending=self.recovery_pending,
            lights_let_go=self._lights_let_go,
        )

    def _show(self) -> None:
        """Show the pages how it is now, and tell them if that is new."""
        self._cancel_showing()
        now = self._now()
        if now == self._shown:
            return
        self._shown = now
        self._ledfx.events.fire_event(ResourceChangedEvent(Resource.SYSTEM, None))

    def _show_once_it_holds(self) -> None:
        self._cancel_showing()
        self._show_timer = self._ledfx.loop.call_later(HOLDS_AFTER_SECONDS, self._show)

    def _cancel_showing(self) -> None:
        if self._show_timer is not None:
            self._show_timer.cancel()
            self._show_timer = None

    def _set_state(self, state: SilenceSceneState) -> None:
        if self._state == state:
            return
        old_state = self._state
        self._state = state
        _LOGGER.info("Silence scene state: %s -> %s", old_state, state)
        if state != "silence_pending":  # that shows once the silence holds
            self._show()
        if state == "silence_active":
            self._override_active = True
            self._ledfx.events.fire_event(SilenceSceneEnteredEvent())
        elif state == "normal" and self._override_active:
            self._override_active = False
            self._ledfx.events.fire_event(SilenceSceneExitedEvent())
