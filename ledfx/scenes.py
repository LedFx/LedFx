import asyncio
import logging
import unicodedata
from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import nullcontext
from dataclasses import dataclass
from functools import cache, cached_property
from typing import TYPE_CHECKING

from pydantic import ValidationError

from ledfx.configuration.fields import EnumSource, LiveIds, SceneId, VirtualId
from ledfx.configuration.models import (
    EffectPart,
    Scene,
    SceneVirtual,
    copied_parts,
    effects_in,
    replace_model,
)
from ledfx.configuration.presets import (
    Look,
    PresetSettings,
    find_preset,
    look_of_running,
    looks_as,
)
from ledfx.errors import (
    Conflict,
    Invalid,
    NotFound,
    SafeMode,
    ensure_writable,
    unknown_type,
)
from ledfx.events import (
    BaseConfigUpdateEvent,
    Resource,
    ResourceChangedEvent,
    SceneActivatedEvent,
    SceneDeletedEvent,
    SceneNamesChangedEvent,
)
from ledfx.ids import IdKind, new_id
from ledfx.loop_thread import assert_loop_thread
from ledfx.messages import Message, Told
from ledfx.names import (
    NAME_IN_BODY,
    ensure_unique_name,
    is_blank,
    is_same_name,
    name_and_id,
)
from ledfx.utils import generate_default_config

if TYPE_CHECKING:
    from ledfx.core import LedFxCore
    from ledfx.effect_builder.saved_type import EffectChange
    from ledfx.preset_manager import DrawnPresets, PartsMadeOf
    from ledfx.usage import UsesIt
    from ledfx.virtuals import Virtual

_LOGGER = logging.getLogger(__name__)


def _is_other_letter(char: str) -> bool:
    """Whether char is a letter, a digit or an accent beyond ASCII."""
    return not char.isascii() and unicodedata.category(char)[0] in "LMN"


def _spelling(text: str, *, other_letters: bool) -> str:
    """The words of text, of the letters a to z and digits and maybe the other
    letters: "movie-night" for "Movie Night!"."""
    counted = [
        char
        if (char.isascii() and char.isalnum())
        or (other_letters and _is_other_letter(char))
        else " "
        for char in text
    ]
    return "-".join("".join(counted).lower().split())


def _refused_settings(err: ValidationError) -> str:
    """Which settings an effect refuses and why, for people to read."""
    return "; ".join(
        f"Setting '{'.'.join(map(str, problem['loc']))}' is invalid: "
        + problem["msg"].removeprefix("Value error, ")
        for problem in err.errors()
    )


def scene_action(virtual_config: SceneVirtual) -> str:
    """The scene action, inferring legacy entries (no action field)."""
    if virtual_config.action is not None:
        return virtual_config.action
    # Empty entry, or neither type nor config: ignore (legacy behaviour).
    if virtual_config.type is None and virtual_config.config is None:
        return "ignore"
    return "activate"


def sets_its_virtual(virtual_config: SceneVirtual) -> bool:
    """False for an entry whose virtual the scene leaves as it is: "ignore", an
    empty entry, and an action that LedFx doesn't know."""
    return scene_action(virtual_config) in ("activate", "stop", "forceblack")


def starts_an_effect(virtual_config: SceneVirtual) -> bool:
    """Whether activating the scene runs an effect on the entry's virtual."""
    return scene_action(virtual_config) in ("activate", "forceblack")


def _on_as_started(
    virtuals: Sequence["Virtual"], paused_by: Mapping[str, Collection[str]]
) -> bool:
    """Whether each of virtuals is on or off as starting them in this order
    leaves it: off when one that starts after it pauses it."""
    started_later: set[str] = set()
    for virtual in reversed(virtuals):
        left_on = started_later.isdisjoint(paused_by[virtual.id])
        if virtual.active != left_on:
            return False
        started_later.add(virtual.id)
    return True


def shows_an_effect(virtual: "Virtual") -> bool:
    """False when virtual has no effect, when it is switched off (it keeps its
    effect then), and while its last effect fades out. A global pause freezes
    virtuals but switches none off."""
    return virtual.running_effect is not None and virtual.active


@dataclass(frozen=True)
class SceneRemoval:
    """What deleting a scene deletes and changes beside it, worked out before
    anything changes (see SceneManager.destroy)."""

    playlist_ids: list[str]  # those deleted: it is their only scene
    shortened_playlist_ids: list[str]
    song_moment_ids: list[str]
    # The ids of what each integration drops, by the integration's id.
    integration_entries: dict[str, list[str]]
    # Of the buttons that start it. They stay, and do nothing.
    control_mapping_ids: list[str]
    is_startup_scene: bool
    is_silence_scene: bool
    # Whether one of the deleted playlists is the startup playlist.
    takes_startup_playlist: bool


@dataclass(frozen=True, eq=False)
class StartedEffect:
    """The effect that an entry of a scene starts. SceneManager.started_effect
    answers the same object until something it follows from changes: what
    somebody works out with it holds that long."""

    # What it follows from: the entry's own, and its effect type's presets.
    stored: tuple[str | None, dict[str, object] | None, "PartsMadeOf"]
    presets: "DrawnPresets"

    settings: Mapping[str, object]
    # None: those that the light has. See PresetSettings.
    parts: Mapping[str, EffectPart] | None
    look: Look

    @cached_property
    def matching_preset_id(self) -> str | None:
        """The first preset with these settings."""
        shown = self.presets.shown_by(self.look)
        return shown[0].id if shown else None


class _Now:
    """What scenes are compared with, each worked out once and only when it is
    needed. For one moment: the loop must not run on meanwhile."""

    def __init__(self, ledfx: "LedFxCore") -> None:
        self.presets_of = cache(ledfx.presets.drawn)
        # It looks at the pixels of every virtual.
        self.paused_by = cache(ledfx.virtuals.paused_by)
        self._look_of: dict[str, Look] = {}

    def look_of(self, virtual: "Virtual") -> Look:
        """What its effect looks like, for a comparison."""
        look = self._look_of.get(virtual.id)
        if look is None:
            look = self._look_of[virtual.id] = look_of_running(virtual.active_effect)
        return look


class SceneManager:
    """Manages the stored scenes."""

    # Interfaces directly with config - no real need to create Scene objects.

    def __init__(self, ledfx):
        self._ledfx = ledfx
        # Delayed activations from activate_in, by scene id.
        self._pending: dict[str, asyncio.TimerHandle] = {}
        # See last_activated.
        self._last_activated_id: str | None = None
        # What started_effect answered last, by scene and virtual.
        self._started: dict[str, dict[str, StartedEffect]] = {}
        # The virtual in which a scene that isn't active differed the last time.
        self._differs_in: dict[str, VirtualId] = {}

    @property
    def _scenes(self) -> dict[str, Scene]:
        return self._ledfx.config.scenes

    def save_to_config(self):
        self._ledfx.config_store.request_save()

    def create(self, scene: Scene) -> str:
        """Store a new scene under a new id, and save. Returns the id.

        Raises Invalid when the name is blank, and Conflict when another
        scene has it, ignoring case and surrounding spaces; nothing is
        stored then."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        self._check_name(scene.name)
        scene_id = new_id(IdKind.SCENE, self._scenes)
        self._scenes[scene_id] = scene
        self.save_to_config()
        self._ledfx.events.fire_event(SceneNamesChangedEvent())
        self._tell_changed(scene_id)
        return scene_id

    def replace(self, scene_id: str, scene: Scene) -> None:
        """Store scene as the new definition of scene_id, and save.

        Raises NotFound when there is no such scene, Invalid when the new
        definition takes the name away, and Conflict when it takes another
        scene's name."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        replaced_scene = self.get_or_raise(scene_id)
        self._check_name(scene.name, renamed_id=scene_id)
        self._scenes[scene_id] = scene
        self.save_to_config()
        if scene.name != replaced_scene.name:
            self._ledfx.events.fire_event(SceneNamesChangedEvent())
        if scene != replaced_scene:
            self._tell_changed(scene_id)

    def rename(self, scene_id: str, name: str) -> None:
        """Give scene_id a new name, and save. Its id stays the same.

        Raises NotFound when there is no such scene, Invalid when the name
        is blank, Conflict when another scene has it, and ValidationError
        for a name the Scene model refuses (the name is then unchanged)."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        scene = self.get_or_raise(scene_id)
        # The model checks the name on a copy first, so a value it refuses
        # (v1 passes the request's value on) is a ValidationError, not a
        # clash.
        checked = scene.model_copy()
        checked.name = name
        self._check_name(checked.name, renamed_id=scene_id)
        old_name = scene.name
        scene.name = checked.name
        self.save_to_config()
        if scene.name != old_name:
            self._ledfx.events.fire_event(SceneNamesChangedEvent())

    def _tell_changed(self, scene_id: str) -> None:
        self._ledfx.events.fire_event(ResourceChangedEvent(Resource.SCENE, scene_id))

    def _check_name(self, name: str, renamed_id: str | None = None) -> None:
        """Conflict when another scene is called name, ignoring case and
        surrounding spaces. renamed_id is the scene being renamed or
        replaced, which may keep its name or change its case, or None for a
        new one."""
        names = {scene_id: scene.name for scene_id, scene in self._scenes.items()}
        ensure_unique_name(
            "scene", name, names, exclude_id=renamed_id, loc=NAME_IN_BODY
        )

    def snapshot_virtuals(self) -> dict[str, SceneVirtual]:
        """What every virtual runs now, as scene entries by virtual id: the
        effect's type, config and parts, or an empty entry when nothing runs.

        v1-compat: v2 saves current_look."""
        return {
            virtual.id: self._running_effect_entry(virtual)
            for virtual in self._ledfx.virtuals.values()
        }

    def current_look(
        self, virtual_ids: Sequence[VirtualId] | None = None
    ) -> dict[VirtualId, SceneVirtual]:
        """The entries, by virtual id, that give these virtuals (None: all) the
        look they have now: the effect that a virtual runs, also when it is
        paused, or "stop" when it runs none. A temporary effect counts as what
        it replaced.

        Raises NotFound naming every unknown id."""
        self._ledfx.virtuals.ensure_known(virtual_ids)
        return {
            virtual.id: self._look_entry(virtual.id)
            for virtual in self._ledfx.virtuals.values()
            if virtual_ids is None or virtual.id in virtual_ids
        }

    def _look_entry(self, virtual_id: VirtualId) -> SceneVirtual:
        effect = self._ledfx.virtuals.lasting_effect(virtual_id)
        if effect is None:
            return SceneVirtual(action="stop")
        stored = effect.to_store()
        return SceneVirtual(
            action="activate",
            type=stored.type,
            config=stored.config,
            parts=stored.parts,
        )

    def take_snapshot(
        self,
        scene_id: str,
        virtual_ids: Sequence[VirtualId] | None = None,
        *,
        name: str | None = None,
    ) -> None:
        """Give a scene the current look of these virtuals, and save. None: of
        those that it sets. The entries of the others stay as they are: of a
        virtual that is gone, and of one the scene ignores. name renames it.

        Raises NotFound when there is no such scene or virtual, and for the name
        what replace does. Nothing changes then."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        scene = self.get_or_raise(scene_id)
        if virtual_ids is not None:
            virtuals = self.current_look(virtual_ids)
        else:
            set_by_scene = [
                virtual_id
                for virtual_id, entry in scene.virtuals.items()
                if sets_its_virtual(entry)
                and self._ledfx.virtuals.get(virtual_id) is not None
            ]
            virtuals = {**scene.virtuals, **self.current_look(set_by_scene)}
        new_name = scene.name if name is None else name
        self.replace(scene_id, replace_model(scene, name=new_name, virtuals=virtuals))

    def _running_effect_entry(self, virtual: "Virtual") -> SceneVirtual:
        effect = virtual.running_effect
        if effect is None:
            return SceneVirtual()
        stored = effect.to_store()
        return SceneVirtual(type=stored.type, config=stored.config, parts=stored.parts)

    def activate_in(self, scene_id: str, delay: float) -> None:
        """Activate a scene after delay seconds, replacing any pending one."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        self.cancel_pending(scene_id)
        self._pending[scene_id] = self._ledfx.loop.call_later(
            delay, self._activate_pending, scene_id
        )

    def _activate_pending(self, scene_id: str) -> None:
        del self._pending[scene_id]
        try:
            self.activate(scene_id)
        except SafeMode:
            # Safe mode can begin after the activation was scheduled.
            _LOGGER.debug("Scene %s not activated: safe mode", self.log_name(scene_id))

    def cancel_pending(self, scene_id: str) -> None:
        """Cancel a delayed activation of scene_id, if there is one."""
        assert_loop_thread(self._ledfx.loop)
        if handle := self._pending.pop(scene_id, None):
            handle.cancel()

    def activate(
        self,
        scene_id: str,
        save_config_after: bool = True,
        persist: bool = True,
        strict: bool = False,
    ) -> bool:
        """Activate a scene with support for action field

        Args:
            scene_id: The ID of the scene to activate
            save_config_after: If True, the scene also requests a save after the
                              last virtual. Only that final save is optional: the
                              manager saves each effect change it makes either way.
                              Playlists pass False to skip the extra request.
            persist: If False, apply actions at runtime without changing stored
                     virtual effects or requesting configuration saves.
            strict: Return False if any scene entry cannot be applied.
        """
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        if scene_id not in self._scenes:
            _LOGGER.warning("No scene found with id: %.200s", scene_id)
            return False
        not_set = self.start(scene_id, save_config_after, persist)
        return not (strict and not_set)

    def start(
        self, scene_id: str, save_config_after: bool = True, persist: bool = True
    ) -> dict[str, Told]:
        """Activate a scene (see activate). Returns why, by virtual id, for each
        virtual that could not be set; the others are.

        Raises NotFound when there is no such scene."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        scene = self.get_or_raise(scene_id)
        self.cancel_pending(scene_id)

        # Without flush_on_deactivate, a device that nothing uses for a moment has to
        # start anew: LEDs that the scene leaves unlit would keep their picture.
        one_handover = (
            self._ledfx.virtuals.turning_devices_off_afterwards()
            if self._ledfx.config.flush_on_deactivate
            else nullcontext()
        )
        with one_handover:
            not_set = self._apply_all(scene_id, scene, persist=persist)

        self._last_activated_id = scene_id
        self._ledfx.events.fire_event(SceneActivatedEvent(scene_id))

        if save_config_after and persist:
            self.save_to_config()

        return not_set

    def _apply_all(
        self, scene_id: str, scene: Scene, *, persist: bool
    ) -> dict[str, Told]:
        """Apply every entry, and return why for each virtual that refused its."""
        not_set: dict[str, Told] = {}
        for virtual_id, virtual_config in scene.virtuals.items():
            if self._ledfx.virtuals.get(virtual_id) is None:
                # virtual has been deleted since scene was created
                not_set[virtual_id] = Message(
                    "light_gone",
                    "This light no longer exists.",
                )
                continue
            try:
                self._apply(virtual_id, virtual_config, persist=persist)
            except (Invalid, NotFound, Conflict) as exc:
                not_set[virtual_id] = exc.told
                _LOGGER.warning(
                    "Scene %s: virtual %s refused its entry: %s",
                    self.log_name(scene_id),
                    self._ledfx.virtuals.log_name(virtual_id),
                    exc,
                )
            except Exception:
                not_set[virtual_id] = Message(
                    "light_effect_not_started",
                    "LedFx couldn't start this light's effect. See the log for "
                    "details.",
                )
                _LOGGER.exception(
                    "Scene %s: failed to apply virtual %s",
                    self.log_name(scene_id),
                    self._ledfx.virtuals.log_name(virtual_id),
                )
        return not_set

    def _apply(
        self,
        virtual_id: VirtualId,
        virtual_config: SceneVirtual,
        *,
        persist: bool = True,
    ) -> None:
        """Apply one scene entry to a virtual, through the manager.

        Raises Invalid for an entry that starts nothing, and what
        VirtualManager.set_effect raises."""
        virtuals = self._ledfx.virtuals
        action = scene_action(virtual_config)

        if action == "stop":
            virtuals.clear_effect(virtual_id, store=persist)

        elif action == "forceblack":
            black = PresetSettings({"color": "#000000"}, None)
            self._start(virtual_id, "single_color", black, persist=persist)

        elif action == "activate":
            # The type is required for both preset and explicit config
            effect_type = virtual_config.type
            if not effect_type:
                raise Invalid(
                    Message(
                        "scene_entry_without_effect_type",
                        "The scene has no effect type for this light.",
                    )
                )
            if not self._ledfx.effects.knows(effect_type):
                raise Invalid(unknown_type("effect", effect_type))

            settings = self._activate_settings(
                effect_type, virtual_config, warn_if_preset_is_gone=True
            )
            if settings is None:
                raise Invalid(
                    Message(
                        "scene_entry_without_settings",
                        "The scene has neither settings nor a preset for this light.",
                    )
                )
            self._start(virtual_id, effect_type, settings, persist=persist)

        # "ignore" and unknown actions leave the virtual unchanged

    def _start(
        self,
        virtual_id: VirtualId,
        effect_type: str,
        settings: PresetSettings,
        *,
        persist: bool = True,
    ) -> None:
        try:
            config = self._ledfx.effects.validate_config(effect_type, settings.config)
        except ValidationError as err:
            raise Invalid(_refused_settings(err)) from err
        self._ledfx.virtuals.set_effect(
            virtual_id,
            effect_type,
            config,
            parts=settings.parts,
            fallback=None,
            store=persist,
        )

    def settings_started_by(self, entry: SceneVirtual) -> PresetSettings | None:
        """The settings and parts that activating the scene gives entry's effect. None
        when entry starts nothing. An effect type that is gone keeps those
        stored."""
        if entry.type is None or scene_action(entry) != "activate":
            return None
        if not self._ledfx.effects.knows(entry.type):
            return PresetSettings(entry.config or {}, entry.parts)
        settings = self._activate_settings(
            entry.type, entry, warn_if_preset_is_gone=False
        )
        if settings is None:
            return None
        fitting = self._ledfx.effects.fitting(entry.type, settings.config)
        return PresetSettings(dict(fitting), settings.parts)

    def parts_started_by(
        self, virtual_id: VirtualId, entry: SceneVirtual
    ) -> dict[str, EffectPart]:
        """The parts that the effect of entry gets on virtual_id, to store them in
        place of its preset. A built-in preset has none: then the virtual's own."""
        assert_loop_thread(self._ledfx.loop)
        if not entry.preset or entry.type is None:
            return copied_parts(entry.parts)
        started = self.settings_started_by(entry)
        if started is not None and started.parts is not None:
            return copied_parts(started.parts)
        virtual = self._ledfx.virtuals.get(virtual_id)
        if entry.parts or virtual is None:
            return copied_parts(entry.parts)
        virtuals = self._ledfx.virtuals
        return copied_parts(virtuals.parts_as_last(virtual, entry.type))

    def started_effect(
        self,
        scene_id: str,
        virtual_id: VirtualId,
        presets_of: "Callable[[str], DrawnPresets] | None" = None,
    ) -> StartedEffect | None:
        """What activating the scene starts on the virtual, or None when that is
        nothing or an effect whose type is gone. Remembered until it changes.
        presets_of is PresetManager.drawn, for a caller that asks for many
        entries at once and remembers its answers for that long."""
        entry = self._scenes[scene_id].virtuals[virtual_id]
        if entry.type is None or scene_action(entry) != "activate":
            return None
        if not self._ledfx.effects.knows(entry.type):
            return None
        presets = (presets_of or self._ledfx.presets.drawn)(entry.type)
        started = self._started.setdefault(scene_id, {})
        known = started.get(virtual_id)
        parts_made_of = self._ledfx.presets.parts_made_of(entry.parts)
        if (
            known is not None
            and known.presets is presets
            and known.stored == (entry.preset, entry.config, parts_made_of)
        ):
            return known
        settings = self.settings_started_by(entry)
        if settings is None:
            return None
        now = started[virtual_id] = StartedEffect(
            stored=(
                entry.preset,
                None if entry.config is None else dict(entry.config),
                parts_made_of,
            ),
            presets=presets,
            settings=settings.config,
            parts=settings.parts,
            look=self._ledfx.presets.look(entry.type, settings.config, settings.parts),
        )
        return now

    def _activate_settings(
        self,
        effect_type: str,
        virtual_config: SceneVirtual,
        *,
        warn_if_preset_is_gone: bool,
    ) -> PresetSettings | None:
        """What an activate entry gives its effect: what its preset has when
        it names one, else its own config and parts (None when it has no config). A preset
        that is gone gives the effect's defaults, the "reset" preset; the
        warning about it is for applying the entry, not for comparing it."""
        preset_name = virtual_config.preset
        if not preset_name:
            if virtual_config.config is None:
                return None
            return PresetSettings(virtual_config.config, virtual_config.parts)
        settings = find_preset(
            effect_type,
            preset_name,
            user_presets=self._ledfx.config.user_presets,
            effects=self._ledfx.effects,
        )
        if settings is not None:
            return settings
        if warn_if_preset_is_gone:
            _LOGGER.warning(
                "Preset '%s' not found for effect '%s', falling back to reset preset",
                preset_name,
                effect_type,
            )
        defaults = generate_default_config(self._ledfx.effects, effect_type)
        return PresetSettings(defaults, None)

    def deactivate(self, scene_id: str) -> bool:
        """Clear the effect of each virtual that the scene sets."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        self.cancel_pending(scene_id)
        scene = self.get(scene_id)
        if not scene:
            _LOGGER.warning("No scene found with id: %s", scene_id)
            return False

        for virtual_id, virtual_config in scene.virtuals.items():
            if self._ledfx.virtuals.get(virtual_id) is None:
                # virtual has been deleted since scene was created
                continue

            if sets_its_virtual(virtual_config):
                try:
                    self._ledfx.virtuals.clear_effect(virtual_id)
                except (Invalid, NotFound, Conflict) as exc:
                    _LOGGER.warning("Scene %s: %s", self.log_name(scene_id), exc)
                except Exception:
                    _LOGGER.exception(
                        "Scene %s: failed to clear virtual %s",
                        self.log_name(scene_id),
                        self._ledfx.virtuals.log_name(virtual_id),
                    )

        # Persist the change so that clearing effects is saved
        self.save_to_config()

        return True

    def plan_removal(self, scene_id: str) -> SceneRemoval:
        """What goes and changes when a scene is deleted. Changes nothing.
        NotFound when there is no such scene."""
        self.get_or_raise(scene_id)
        config = self._ledfx.config
        items_left = self._ledfx.playlists.items_without_scene(scene_id)
        emptied = [
            playlist_id for playlist_id, items in items_left.items() if not items
        ]
        return SceneRemoval(
            playlist_ids=emptied,
            shortened_playlist_ids=[
                playlist_id for playlist_id, items in items_left.items() if items
            ],
            song_moment_ids=[
                moment.id
                for moment in self._ledfx.song_moments.all()
                if moment.scene_id == scene_id
            ],
            integration_entries=self._ledfx.integrations.entries_for_scene(scene_id),
            control_mapping_ids=self._ledfx.controls.naming_scene(scene_id),
            is_startup_scene=config.startup_scene_id == scene_id,
            is_silence_scene=config.silence_scene.scene_id == scene_id,
            takes_startup_playlist=config.startup_playlist_id in emptied,
        )

    async def destroy(self, scene_id: str) -> None:
        """Delete a scene and every stored reference to it, in one save:
        playlist items (a playlist left with none is deleted, and stopped
        if it is running), the startup and silence scenes, moments of
        songs and QLC+ events."""
        ensure_writable(self._ledfx)
        self.cancel_pending(scene_id)
        if scene_id not in self._scenes:
            _LOGGER.warning("Cannot delete non-existent scene id: %s", scene_id)
            return
        config = self._ledfx.config
        removal = self.plan_removal(scene_id)
        with self._ledfx.config_store.transaction(virtuals=()):
            self._ledfx.integrations.forget_scene(scene_id)
            self._ledfx.song_moments.forget_scene(scene_id)
            self._ledfx.playlists.forget_scene(scene_id)
            if removal.is_startup_scene:
                config.startup_scene_id = SceneId("")
            if removal.is_silence_scene:
                # Enabled with no scene, it would clear every virtual on
                # silence, which the user never chose.
                config.silence_scene = replace_model(
                    config.silence_scene, scene_id=None, enabled=False
                )
            # Last, so that the delete can be tried again if a step before
            # it fails.
            del self._scenes[scene_id]
        if self._last_activated_id == scene_id:
            self._last_activated_id = None
        self._ledfx.events.fire_event(SceneDeletedEvent(scene_id))
        self._ledfx.events.fire_event(SceneNamesChangedEvent())
        if removal.is_startup_scene:
            self._ledfx.events.fire_event(ResourceChangedEvent(Resource.CONFIG, None))
        if removal.is_silence_scene:
            # The silence scene controller hears this, and ends a silence
            # scene that is active or about to be.
            self._ledfx.events.fire_event(
                BaseConfigUpdateEvent(
                    {"silence_scene": {"scene_id": None, "enabled": False}}
                )
            )
        await self._ledfx.playlists.follow_deletion()

    def _to_forget(
        self, entry: SceneVirtual, virtual_id: VirtualId
    ) -> list[tuple[dict[str, object], dict[str, object]]]:
        """The settings in entry that name virtual_id, those of parts too: what holds
        them, and what to change in it."""
        found: list[tuple[dict[str, object], dict[str, object]]] = []
        for effect_type, effect in effects_in(entry.type or "", entry):
            if effect.config is None:
                continue
            changes = self._ledfx.effects.stored_settings_without_virtual(
                effect_type, effect.config, virtual_id
            )
            if changes:
                found.append((effect.config, changes))
        return found

    def naming(self, virtual_ids: Collection[VirtualId]) -> list[str]:
        """The ids of the scenes that forget_virtual changes for one of these
        virtuals: they set it, or an effect setting in them names it."""
        return [
            scene_id
            for scene_id, scene in self._scenes.items()
            if any(
                virtual_id in scene.virtuals
                or any(
                    self._to_forget(entry, virtual_id)
                    for entry in scene.virtuals.values()
                )
                for virtual_id in virtual_ids
            )
        ]

    def forget_virtual(self, virtual_id: VirtualId) -> None:
        """Drop a deleted virtual from every scene: its own entry, and the
        effect settings of other entries that name it, which go back to
        their defaults. Does not save: the VirtualManager, which calls this
        while it deletes the virtual, does."""
        assert_loop_thread(self._ledfx.loop)
        for scene_id, scene in self._scenes.items():
            changed = scene.virtuals.pop(virtual_id, None) is not None
            for scene_virtual in scene.virtuals.values():
                for settings, changes in self._to_forget(scene_virtual, virtual_id):
                    settings.update(changes)
                    changed = True
            if changed:
                self._tell_changed(scene_id)

    def active_ids(self) -> set[str]:
        """The ids of the scenes that are active (is_active)."""
        for remembered in (self._started, self._differs_in):
            for gone in remembered.keys() - self._scenes.keys():
                del remembered[gone]
        now = _Now(self._ledfx)
        return {scene_id for scene_id in self._scenes if self._matches(scene_id, now)}

    def is_active(self, scene_id: str) -> bool:
        """Return True when the current virtual state matches the scene definition.

        Handles all action types: ignore, stop, forceblack, activate.
        Also supports legacy format (no action field).

        A virtual that is switched off keeps its effect, but does not show it.
        One on which the scene starts an effect matches when it is on or off as
        activating the scene leaves it.

        A virtual that no longer exists is not compared. A scene with no
        virtual left has nothing to match, so it is not active.
        """
        return self._matches(scene_id, _Now(self._ledfx))

    def _matches(self, scene_id: str, now: _Now) -> bool:
        """is_active, at the moment now."""
        scene = self.get(scene_id)
        if not scene:
            return False

        # A scene that is not active mostly differs in the same virtual as the
        # last time: with that one first, the others needn't be compared.
        last = self._differs_in.get(scene_id)
        in_turn = [last] if last in scene.virtuals else []
        in_turn += [virtual_id for virtual_id in scene.virtuals if virtual_id != last]
        run: dict[str, Virtual] = {}
        compared = False
        for virtual_id in in_turn:
            virtual = self._ledfx.virtuals.get(virtual_id)
            if virtual is None:
                continue
            compared = True
            if not self._shows_its_entry(scene_id, virtual, now):
                self._differs_in[scene_id] = virtual_id
                return False
            if starts_an_effect(scene.virtuals[virtual_id]):
                run[virtual_id] = virtual
        if not compared:
            return False
        started = [
            run[virtual_id] for virtual_id in scene.virtuals if virtual_id in run
        ]
        return not started or _on_as_started(started, now.paused_by())

    def _shows_its_entry(self, scene_id: str, virtual: "Virtual", now: _Now) -> bool:
        """Whether virtual shows what the scene has for it. An action that LedFx
        doesn't know does nothing, as "ignore"."""
        entry = self._scenes[scene_id].virtuals[virtual.id]
        action = scene_action(entry)
        if action == "stop":
            return not shows_an_effect(virtual)
        if action == "forceblack":
            return (
                getattr(virtual.active_effect, "type", None) == "single_color"
                and now.look_of(virtual).settings.get("color") == "#000000"
            )
        if action != "activate":
            return True
        if not entry.type or getattr(virtual.active_effect, "type", None) != entry.type:
            return False
        # None for an entry that starts nothing. A setting that the entry leaves
        # out counts as its default, and a saved color or gradient is compared
        # by its value.
        started = self.started_effect(scene_id, virtual.id, now.presets_of)
        return started is not None and looks_as(now.look_of(virtual), started.look)

    def using(self, uses_it: "UsesIt") -> dict[str, str]:
        """The names, by id, of the scenes with an effect that uses something,
        such as a color."""
        return {
            scene_id: scene.name
            for scene_id, scene in self._scenes.items()
            if any(
                uses_it(effect_type, effect.config or {})
                for entry in scene.virtuals.values()
                for effect_type, effect in effects_in(entry.type or "", entry)
            )
        }

    def follow_change(self, type_id: str, change: "EffectChange") -> list[str]:
        """A saved effect changed: settle every setting that the scenes have for
        it. The caller saves. Returns the ids of the scenes that had a value that
        no longer fits."""
        assert_loop_thread(self._ledfx.loop)
        losing: list[str] = []
        for scene_id, scene in self._scenes.items():
            entries = [
                (effect, effect.config)
                for entry in scene.virtuals.values()
                for effect_type, effect in effects_in(entry.type or "", entry)
                if effect_type == type_id and effect.config
            ]
            if any(change.loses_something_of(config) for _entry, config in entries):
                losing.append(scene_id)
            settled = [
                (entry, config, change.settled(config)) for entry, config in entries
            ]
            for entry, _config, now in settled:
                entry.config = now
            if any(now != config for _entry, config, now in settled):
                self._tell_changed(scene_id)
        return losing

    def using_type(self, type_id: str) -> dict[str, str]:
        """The names, by id, of the scenes that start an effect of this type."""
        return {
            scene_id: scene.name
            for scene_id, scene in self._scenes.items()
            if any(
                effect_type == type_id and scene_action(entry) == "activate"
                for entry in scene.virtuals.values()
                for effect_type, _ in effects_in(entry.type or "", entry)
            )
        }

    def ids(self) -> list[str]:
        """The id of every scene, in stored order."""
        return list(self._scenes)

    def names(self) -> list[str]:
        """The name of every scene, in stored order."""
        return [scene.name for scene in self._scenes.values()]

    def names_by_id(self) -> dict[str, str]:
        """The name of every scene by the scene's id, in stored order."""
        return {scene_id: scene.name for scene_id, scene in self._scenes.items()}

    def enum_source(self) -> EnumSource:
        """These scenes as the choices of a setting that names a scene (a
        playlist item, the startup and silence scenes). An API write may
        name only one of them, or none (""). The core registers it as the
        "scenes" enum source."""
        return EnumSource(options=self.ids, validate=LiveIds("scene", self.ids))

    def __iter__(self):
        return iter(self._scenes)

    def values(self):
        return self._scenes.values()

    def get(self, scene_id: str) -> Scene | None:
        return self._scenes.get(scene_id)

    def get_or_raise(self, scene_id: str) -> Scene:
        scene = self._scenes.get(scene_id)
        if scene is None:
            raise NotFound("Scene", scene_id)
        return scene

    def log_name(self, scene_id: str) -> str:
        """The scene as the log shows it; only its id when it is gone."""
        scene = self.get(scene_id)
        return name_and_id(scene.name if scene else None, scene_id)

    def last_activated(self) -> Scene | None:
        """The scene activated last since LedFx started; None before the
        first, and once that scene is deleted."""
        if self._last_activated_id is None:
            return None
        return self.get(self._last_activated_id)

    def id_of_name(self, name: str) -> str | None:
        """The id of the scene called name, or None when there is none."""
        for scene_id, scene in self._scenes.items():
            if scene.name == name:
                return scene_id
        return None

    def id_of_typed(self, id_or_name: str) -> str | None:
        """The id of the scene that a person or a script means, or None when
        there is none. An id comes first, then the exact name, then a name in
        another spelling, as LedFx up to 2.2.1 took it. Raises Conflict, which
        names them, when two scenes fit."""
        if id_or_name in self._scenes:
            return id_or_name
        if is_blank(id_or_name):
            return None
        fitting = [
            scene_id
            for scene_id, scene in self._scenes.items()
            if scene.name == id_or_name
        ] or self._ids_spelled_like(id_or_name)
        if len(fitting) > 1:
            shown = ", ".join(map(self.log_name, fitting))
            raise Conflict(
                Message(
                    "scene_name_ambiguous",
                    '"{name}" matches more than one scene: {scenes}',
                    name=id_or_name,
                    scenes=shown,
                )
            )
        return fitting[0] if fitting else None

    def _ids_spelled_like(self, text: str) -> list[str]:
        """The ids of the scenes whose name has the same letters a to z and
        digits as text, in any case and with anything between the words: "Movie
        Night" for "movie-night". LedFx up to 2.2.1 made a scene's id so. Text
        with other letters has to have the name's others too: "朝 1" is not
        "夜 1". A name without any of them fits in another case or with spaces
        around it."""
        other_letters = any(map(_is_other_letter, text))
        spelling = _spelling(text, other_letters=other_letters)
        return [
            scene_id
            for scene_id, scene in self._scenes.items()
            if is_same_name(scene.name, text)
            or (
                spelling != ""
                and _spelling(scene.name, other_letters=other_letters) == spelling
            )
        ]
