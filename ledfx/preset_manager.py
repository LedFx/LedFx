"""The user's effect presets, and the one place that changes them."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, NamedTuple
from weakref import ref

from pydantic import BaseModel

from ledfx.configuration.fields import VirtualIdStr
from ledfx.configuration.models import Preset
from ledfx.configuration.plugin import PluginConfig
from ledfx.configuration.presets import (
    RESET_PRESET_ID,
    PresetCategory,
    configs_match,
    filter_config_for_comparison,
    resolve_preset,
)
from ledfx.errors import Conflict, NotFound, ensure_writable
from ledfx.events import Resource, ResourceChangedEvent
from ledfx.ids import IdKind, new_id
from ledfx.loop_thread import assert_loop_thread
from ledfx.messages import Message
from ledfx.names import NAME_IN_BODY, ensure_unique_name, keeps_its_name
from ledfx.now_playing_references import forget_preset
from ledfx.presets import ledfx_presets
from ledfx.utils import generate_default_config

if TYPE_CHECKING:
    from ledfx.core import LedFxCore
    from ledfx.effect_builder.saved_type import EffectChange
    from ledfx.usage import UsesIt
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


class _MadeOf(NamedTuple):
    """All that the presets of an effect type, as they are drawn, follow from,
    besides the built-in ones: equal to an earlier one while none of it changed.
    A setting's value is replaced and never changed in place, so a copy of the
    settings will do."""

    # A saved effect gets a new one with each change, and the old one is to go.
    model: ref[type[BaseModel]]
    users: dict[str, tuple[str, dict[str, object]]]  # name and settings, by id
    palette: dict[str, str]


@dataclass(frozen=True, eq=False)
class DrawnPresets:
    """The presets of an effect type as they are drawn. PresetManager.drawn
    answers the same object until a preset, the type or a saved colour or
    gradient changes: what somebody works out with it holds that long."""

    effect_type: str
    made_of: _MadeOf
    # Each with its settings, for a comparison.
    presets: Sequence[tuple[ListedPreset, dict[str, object]]]

    def shown_by(self, drawn: Mapping[str, object]) -> list[ListedPreset]:
        """Those that look as an effect with these settings, as drawn. drawn has
        every setting that counts (filter_config_for_comparison)."""
        return [preset for preset, settings in self.presets if settings == drawn]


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
        self._drawn: dict[str, DrawnPresets] = {}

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

    def using(self, uses_it: "UsesIt") -> dict[PresetKey, str]:
        """The names of the user's presets that use something, such as a colour."""
        return {
            PresetKey(effect_type, preset_id): preset.name
            for effect_type, presets in self._user_presets.items()
            for preset_id, preset in presets.items()
            if uses_it(effect_type, preset.config)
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
                _with_defaults(
                    self._ledfx.effects.fitting(effect_type, preset.config), defaults
                ),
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

    def drawn(self, effect_type: str) -> DrawnPresets:
        """presets_of(effect_type), as they are drawn. Raises as that does."""
        self.ensure_effect_type(effect_type)
        config = self._ledfx.config
        made_of = _MadeOf(
            ref(self._ledfx.effects.get_class(effect_type).config_model()),
            {
                preset_id: (preset.name, dict(preset.config))
                for preset_id, preset in self._user_presets.get(effect_type, {}).items()
            },
            {
                entry_id: entry.value
                for entries in (config.user_colors, config.user_gradients)
                for entry_id, entry in entries.items()
            },
        )
        known = self._drawn.get(effect_type)
        if known is not None and known.made_of == made_of:
            return known
        plain_settings = self._ledfx.palette.plain_settings
        now = self._drawn[effect_type] = DrawnPresets(
            effect_type,
            made_of,
            [
                (
                    preset,
                    filter_config_for_comparison(
                        plain_settings(effect_type, preset.config)
                    ),
                )
                for preset in self.presets_of(effect_type)
            ],
        )
        return now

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
        if not self._ledfx.effects.knows(effect_type):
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
        if not self._ledfx.effects.knows(effect_type):
            return None
        shown = self.drawn(effect_type).shown_by(
            filter_config_for_comparison(self.every_setting(effect_type, settings))
        )
        return shown[0] if shown else None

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

        Raises NotFound for an effect type that isn't registered, Invalid when
        the name is blank, Conflict when a user preset of effect_type has it,
        and ValidationError for a name the Preset model refuses. Nothing is
        stored then."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        self.ensure_effect_type(effect_type)
        return self._store_new(effect_type, Preset(name=name, config=dict(settings)))

    def create_or_replace(
        self, effect_type: str, name: str, settings: Mapping[str, object]
    ) -> str:
        """Store settings as the user preset called name for effect_type, and
        save. It replaces the one that is called name already, ignoring case
        and surrounding spaces, or gets a new id. Returns the id.

        Raises Invalid when the name is blank, and ValidationError for a
        name the Preset model refuses. Nothing is stored then."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        preset = Preset(name=name, config=dict(settings))
        preset_id = self.id_of_name(effect_type, name)
        if preset_id is None:
            return self._store_new(effect_type, preset)
        self._user_presets[effect_type][preset_id] = preset
        self._save()
        self._tell_presets_changed(effect_type)
        return preset_id

    def _store_new(self, effect_type: str, preset: Preset) -> str:
        names = self._names(effect_type)
        ensure_unique_name("preset", preset.name, names, loc=NAME_IN_BODY)
        preset_id = new_id(IdKind.USER_PRESET, names)
        self._user_presets.setdefault(effect_type, {})[preset_id] = preset
        self._save()
        self._tell_presets_changed(effect_type)
        return preset_id

    def ensure_not_builtin(self, effect_type: str, preset_id: str) -> None:
        """Raise Conflict when preset_id names a built-in preset."""
        if self.resolve(effect_type, preset_id, "ledfx_presets") is not None:
            raise Conflict(
                Message(
                    "builtin_preset_not_changeable",
                    "The preset is built-in and can't be changed",
                )
            )

    def update(
        self,
        effect_type: str,
        preset_id: str,
        *,
        name: str | None = None,
        changes: Mapping[str, object] | None = None,
    ) -> None:
        """Give a user preset a new name, new values for some settings, or
        both, and save. Its id stays the same. changes holds only the settings
        to change, already checked.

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

    def id_of_name(self, effect_type: str, name: str) -> str | None:
        """The id of the user preset that is called name, if there is one:
        compared as a rename compares (keeps_its_name)."""
        for preset_id, stored_name in self._names(effect_type).items():
            if keeps_its_name(stored_name, name):
                return preset_id
        return None

    def follow_change(self, effect_type: str, change: "EffectChange") -> list[str]:
        """A saved effect changed: take what no longer fits out of its presets.
        Their other values stay, since a preset is there to keep them. The caller
        saves. Returns the ids of the presets that changed."""
        assert_loop_thread(self._ledfx.loop)
        losing: list[str] = []
        for preset_id, preset in self._user_presets.get(effect_type, {}).items():
            fitting = change.fitting(preset.config)
            if fitting != preset.config:
                preset.config = fitting
                losing.append(preset_id)
        if losing:
            self._tell_presets_changed(effect_type)
        return losing

    def forget_type(self, effect_type: str) -> None:
        """A saved effect is about to be deleted: its presets go with it. The
        caller saves."""
        assert_loop_thread(self._ledfx.loop)
        if self._user_presets.pop(effect_type, None):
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
