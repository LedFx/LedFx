"""The user's effect presets, and the one place that changes them."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, NamedTuple

from ledfx.configuration.fields import VirtualIdStr
from ledfx.configuration.models import Preset
from ledfx.configuration.plugin import PluginConfig
from ledfx.configuration.presets import (
    RESET_PRESET_ID,
    PresetCategory,
    configs_match,
    resolve_preset,
)
from ledfx.errors import Conflict, NotFound, ensure_writable
from ledfx.events import Resource, ResourceChangedEvent
from ledfx.loop_thread import assert_loop_thread
from ledfx.names import (
    NAME_IN_BODY,
    NameInUse,
    ensure_unique_name,
    keeps_its_name,
)
from ledfx.now_playing_references import forget_preset
from ledfx.presets import ledfx_presets
from ledfx.utils import generate_default_config, generate_id

if TYPE_CHECKING:
    from ledfx.core import LedFxCore
    from ledfx.virtuals import Virtual


class PresetKey(NamedTuple):
    """What finds a preset. An id alone would not do: two effect types can each
    have a preset with it."""

    effect_type: str
    preset_id: str


@dataclass(frozen=True)
class ListedPreset:
    """A preset of an effect type, with every setting of the type: those the
    preset leaves out have their defaults."""

    effect_type: str
    id: str
    name: str
    builtin: bool
    config: dict[str, object]


def _with_defaults(
    settings: Mapping[str, object], defaults: Mapping[str, object]
) -> dict[str, object]:
    """settings, then the defaults of those it leaves out."""
    left_out = {key: value for key, value in defaults.items() if key not in settings}
    return {**settings, **left_out}


class PresetManager:
    """Owns the user presets (config.user_presets): stores, changes and
    deletes them, and lists, compares and applies any preset, built-in or the
    user's. The built-in presets (ledfx.presets) are read-only. Every change
    is refused in safe mode, and saved when made."""

    def __init__(self, ledfx: "LedFxCore") -> None:
        self._ledfx = ledfx

    @property
    def _user_presets(self) -> dict[str, dict[str, Preset]]:
        return self._ledfx.config.user_presets

    def resolve(
        self,
        effect_type: str,
        preset_id: str,
        category: PresetCategory | None = None,
    ) -> dict[str, object] | None:
        """The settings a preset gives an effect of effect_type, or None when
        there is no such preset. See resolve_preset for the order searched."""
        return resolve_preset(
            effect_type,
            preset_id,
            user_presets=self._user_presets,
            effects=self._ledfx.effects,
            category=category,
        )

    def using(self, palette_id: str) -> dict[PresetKey, str]:
        """The names of the user's presets that use a colour or gradient."""
        return {
            PresetKey(effect_type, preset_id): preset.name
            for effect_type, presets in self._user_presets.items()
            for preset_id, preset in presets.items()
            if palette_id in preset.config.values()
        }

    def presets_of(self, effect_type: str) -> list[ListedPreset]:
        """Every preset of a registered effect type: the built-in ones, of which
        "reset" (the type's defaults) is the first, then the user's.

        Raises NotFound for a type that isn't registered."""
        self.ensure_effect_type(effect_type)
        defaults = generate_default_config(self._ledfx.effects, effect_type)
        reset = ListedPreset(
            effect_type, RESET_PRESET_ID, RESET_PRESET_ID, True, defaults
        )
        builtin = [
            ListedPreset(
                effect_type,
                preset_id,
                preset["name"],
                True,
                _with_defaults(preset["config"], defaults),
            )
            for preset_id, preset in ledfx_presets.get(effect_type, {}).items()
        ]
        users = [
            ListedPreset(
                effect_type,
                preset_id,
                preset.name,
                False,
                _with_defaults(preset.config, defaults),
            )
            for preset_id, preset in self._user_presets.get(effect_type, {}).items()
        ]
        return [reset, *builtin, *users]

    def get_or_raise(self, effect_type: str, preset_id: str) -> ListedPreset:
        """One of presets_of(effect_type). Raises NotFound when there is no
        such preset, or no such effect type."""
        for preset in self.presets_of(effect_type):
            if preset.id == preset_id:
                return preset
        raise NotFound("Preset", preset_id)

    def is_shown_by(
        self, preset: ListedPreset, settings: Mapping[str, object] | PluginConfig
    ) -> bool:
        """Whether an effect of the preset's type with these settings, as drawn,
        looks as the preset does. A saved colour or gradient is compared by its
        value, and the settings that only the UI uses don't count."""
        drawn = self._ledfx.palette.plain_settings(preset.effect_type, preset.config)
        return configs_match(drawn, settings)

    def ensure_effect_type(self, effect_type: str) -> None:
        """Raise NotFound for an effect type that isn't registered."""
        if effect_type not in self._ledfx.effects.types():
            raise NotFound("Effect type", effect_type)

    def every_setting(
        self, effect_type: str, settings: Mapping[str, object]
    ) -> dict[str, object]:
        """settings as an effect of a registered type draws them: with the value
        of each saved colour and gradient, and the defaults of the settings they
        leave out."""
        defaults = generate_default_config(self._ledfx.effects, effect_type)
        drawn = self._ledfx.palette.plain_settings(effect_type, settings)
        return _with_defaults(drawn, defaults)

    def matching(
        self, effect_type: str, settings: Mapping[str, object]
    ) -> ListedPreset | None:
        """The first preset of effect_type that has these settings, or None.
        A setting left out counts as its default. No preset matches a type that
        isn't registered: a stored scene can name one that is gone."""
        if effect_type not in self._ledfx.effects.types():
            return None
        every_setting = self.every_setting(effect_type, settings)
        for preset in self.presets_of(effect_type):
            if self.is_shown_by(preset, every_setting):
                return preset
        return None

    def matching_running_effect(self, virtual_id: VirtualIdStr) -> ListedPreset | None:
        """The first preset with the settings of the effect the virtual runs, or
        None: also when it runs none."""
        try:
            effect_type, config = self._ledfx.virtuals.running_effect(virtual_id)
        except Conflict:  # it runs none
            return None
        return self.matching(effect_type, config.as_dict())

    def apply(
        self,
        virtual_id: VirtualIdStr,
        effect_type: str,
        preset_id: str,
        category: PresetCategory | None = None,
    ) -> "Virtual":
        """Start an effect on a virtual with a preset's settings.

        Raises NotFound when there is no such preset (see resolve),
        ValidationError when effect_type refuses its settings, and what
        VirtualManager.set_effect raises. Nothing starts then."""
        assert_loop_thread(self._ledfx.loop)
        settings = self.resolve(effect_type, preset_id, category)
        if settings is None:
            raise NotFound("Preset", preset_id)
        return self._ledfx.virtuals.set_effect(
            virtual_id,
            effect_type,
            self._ledfx.effects.validate_config(effect_type, settings),
        )

    def save_running_effect(self, virtual_id: VirtualIdStr, name: str) -> str:
        """Store the settings of a virtual's running effect as the user preset
        called name, as create_or_replace does. Returns the id.

        Raises Conflict when no effect runs."""
        assert_loop_thread(self._ledfx.loop)
        effect_type, config = self._ledfx.virtuals.running_effect_as_stored(virtual_id)
        return self.create_or_replace(effect_type, name, config.as_dict())

    def create(
        self, effect_type: str, name: str, settings: Mapping[str, object]
    ) -> str:
        """Store settings as a new user preset for effect_type, and save.
        Returns its id.

        Raises Invalid when the name is blank, Conflict when a preset has it or
        the id made from it (see create_or_replace and
        ensure_no_builtin_has_id_of), and ValidationError for a name the Preset
        model refuses. Nothing is stored then."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        self.ensure_no_builtin_has_id_of(effect_type, name)
        return self._store_new(effect_type, Preset(name=name, config=dict(settings)))

    def ensure_no_builtin_has_id_of(self, effect_type: str, name: str) -> None:
        """Raise Conflict when a user preset called name would get the id of a
        built-in preset. By its id alone, only the built-in one is found; v1
        names the category too, and allows it."""
        preset_id = generate_id(name)
        for preset in self.presets_of(effect_type):
            if preset.builtin and preset.id == preset_id:
                raise NameInUse("preset", preset_id, preset.name, loc=NAME_IN_BODY)

    def create_or_replace(
        self, effect_type: str, name: str, settings: Mapping[str, object]
    ) -> str:
        """Store settings as the user preset called name for effect_type, and
        save. Its id is made from the name ("My Preset" is "my-preset"). A
        save updates the preset already at that id when it is called name,
        ignoring case and surrounding spaces. Returns the id.

        Raises Invalid when the name is blank. Raises Conflict when another
        preset of effect_type has the name, or the preset at the id is
        called something else ("Slow!" gives the id of "Slow", and would
        overwrite it). A preset renamed to a name that gives another id is
        refused too: once "my-rainbow" is renamed "Calm", saving "Calm"
        would make a second "Calm" at "calm". Raises ValidationError for a
        name the Preset model refuses. Nothing is stored when it raises."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        preset = Preset(name=name, config=dict(settings))
        preset_id = generate_id(name)
        held = self._user_presets.get(effect_type, {}).get(preset_id)
        if held is None or not keeps_its_name(held.name, name):
            return self._store_new(effect_type, preset)
        self._user_presets[effect_type][preset_id] = preset
        self._save()
        self._tell_presets_changed(effect_type)
        return preset_id

    def _store_new(self, effect_type: str, preset: Preset) -> str:
        names = self._names(effect_type)
        ensure_unique_name("preset", preset.name, names, loc=NAME_IN_BODY)
        preset_id = generate_id(preset.name)
        held = self._user_presets.get(effect_type, {}).get(preset_id)
        if held is not None:
            raise NameInUse("preset", preset_id, held.name, loc=NAME_IN_BODY)
        self._user_presets.setdefault(effect_type, {})[preset_id] = preset
        self._save()
        self._tell_presets_changed(effect_type)
        return preset_id

    def ensure_not_builtin(self, effect_type: str, preset_id: str) -> None:
        """Raise Conflict when preset_id names a built-in preset. By its id
        alone it does so even if a user preset has the same id, which v1 can
        save; v1's own routes name the user presets, and change that one."""
        if self.resolve(effect_type, preset_id, "ledfx_presets") is not None:
            raise Conflict(f"Preset '{preset_id}' is built-in and can't be changed")

    def update(
        self,
        effect_type: str,
        preset_id: str,
        *,
        name: str | None = None,
        changes: Mapping[str, object] | None = None,
    ) -> None:
        """Give a user preset a new name, new values for some settings, or
        both, and save. Its id and its place among the user's presets stay the
        same. changes holds only the settings to change, already checked.

        Raises NotFound when there is no such preset, Invalid when the name
        is blank, Conflict for a built-in preset or when another user preset
        of effect_type has the name (ignoring case and surrounding spaces),
        and ValidationError for a name the Preset model refuses. Nothing
        changes then."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        preset = self._user_preset_or_raise(effect_type, preset_id)
        if name is not None:
            ensure_unique_name(
                "preset",
                name,
                self._names(effect_type),
                exclude_id=preset_id,
                loc=NAME_IN_BODY,
            )
        config = preset.config if changes is None else {**preset.config, **changes}
        changed = Preset(name=preset.name if name is None else name, config=config)
        if changed == preset:
            return
        self._user_presets[effect_type][preset_id] = changed
        self._save()
        self._tell_presets_changed(effect_type)

    def delete(self, effect_type: str, preset_id: str) -> None:
        """Delete a user preset, and save once. The now-playing track text
        stops using it. The effect keeps its entry in config.user_presets
        even when that was its last preset: v1 answers differently for an
        effect that never had presets.

        Raises NotFound when there is no such preset, and Conflict for a
        built-in one."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        self._user_preset_or_raise(effect_type, preset_id)
        with self._ledfx.config_store.transaction(virtuals=()):
            del self._user_presets[effect_type][preset_id]
            forget_preset(self._ledfx, effect_type, preset_id)
        self._tell_presets_changed(effect_type)

    def _names(self, effect_type: str) -> dict[str, str]:
        """The name of each user preset of effect_type, by its id."""
        stored = self._user_presets.get(effect_type, {})
        return {preset_id: preset.name for preset_id, preset in stored.items()}

    def _user_preset_or_raise(self, effect_type: str, preset_id: str) -> Preset:
        preset = self._user_presets.get(effect_type, {}).get(preset_id)
        if preset is not None:
            return preset
        self.ensure_not_builtin(effect_type, preset_id)
        raise NotFound("Preset", preset_id)

    def _save(self) -> None:
        self._ledfx.config_store.request_save()

    def _tell_presets_changed(self, effect_type: str) -> None:
        self._ledfx.events.fire_event(
            ResourceChangedEvent(Resource.PRESET, effect_type)
        )
