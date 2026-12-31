"""The palette: the built-in colors and gradients and the user's own, and the
one place that changes the user's.

An entry has an id, a name and a value. A setting of an effect may hold the id
in place of a value, so a change of an entry changes every light that uses it.
Effects draw values only: Palette.drawn puts them in place of the ids.

API v1 knows no ids. It finds an entry by its name, exactly as it is, and sees
values in the settings of effects.
"""

import logging
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Generic, TypeVar

from pydantic import BaseModel
from typing_extensions import override

from ledfx.color import (
    LEDFX_COLOR_IDS,
    LEDFX_COLORS,
    LEDFX_GRADIENT_IDS,
    LEDFX_GRADIENTS,
    has_no_colors,
    validate_color,
    validate_gradient,
)
from ledfx.configuration.fields import EnumSource, LiveIds, palette_settings
from ledfx.configuration.models import SavedColor, SavedGradient
from ledfx.configuration.plugin import PluginConfig
from ledfx.errors import Conflict, InUse, Invalid, NotFound, told_in
from ledfx.events import ColorsUpdatedEvent, Resource, ResourceChangedEvent
from ledfx.ids import IdKind, new_id
from ledfx.log_records import Named
from ledfx.loop_thread import assert_loop_thread
from ledfx.messages import Sentence
from ledfx.names import NAME_IN_BODY, ensure_unique_name
from ledfx.usage import UsedBy

if TYPE_CHECKING:
    from ledfx.core import LedFxCore
    from ledfx.events import ResourceChange

_LOGGER = logging.getLogger(__name__)

# What LedFx refuses, by kind.
_IN_USE = {
    "color": Sentence("color_in_use", 'The color "{name}" is used by {users}'),
    "gradient": Sentence("gradient_in_use", 'The gradient "{name}" is used by {users}'),
}
_NOT_CHANGEABLE = {
    "color": Sentence(
        "builtin_color_not_changeable", "Cannot change built-in color: {name}"
    ),
    "gradient": Sentence(
        "builtin_gradient_not_changeable", "Cannot change built-in gradient: {name}"
    ),
}
_NOT_DELETABLE = {
    "color": Sentence(
        "builtin_color_not_deletable", "Cannot delete built-in color: {name}"
    ),
    "gradient": Sentence(
        "builtin_gradient_not_deletable", "Cannot delete built-in gradient: {name}"
    ),
}
_NAME_IS_BUILT_IN = {
    "color": Sentence(
        "color_name_is_builtin", "Cannot overwrite built-in color: {name}"
    ),
    "gradient": Sentence(
        "gradient_name_is_builtin", "Cannot overwrite built-in gradient: {name}"
    ),
}

Saved = TypeVar("Saved", SavedColor, SavedGradient)


@dataclass(frozen=True)
class PaletteEntry:
    """A color or a gradient."""

    id: str
    name: str
    value: str
    builtin: bool


def _built_in(values: Mapping[str, str], ids: Mapping[str, str]) -> list[PaletteEntry]:
    return [
        PaletteEntry(ids[name], name, value, True) for name, value in values.items()
    ]


class PaletteEntries(ABC, Generic[Saved]):
    """The colors, or the gradients. The built-in ones are read-only.

    Every change is saved, reaches the lights that use the entry, and is
    announced. The methods that take a name are for API v1. For it a name of a
    built-in is the built-in, also when an old config has an entry of the user
    under it. In safe mode a change by name counts until LedFx stops."""

    kind: ClassVar[str]
    id_kind: ClassVar[IdKind]
    resource: ClassVar[Resource]
    built_in: ClassVar[Mapping[str, str]]
    built_in_entries: ClassVar[list[PaletteEntry]]

    def __init__(self, ledfx: "LedFxCore") -> None:
        self._ledfx = ledfx
        self._put_in_order_of_names()

    def _put_in_order_of_names(self) -> None:
        """config.json has the user's own in the order of their ids, which says
        nothing to anyone. Later ones come after them until the next start."""
        by_name = sorted(self._stored.items(), key=lambda item: item[1].name)
        self._stored.clear()
        self._stored.update(by_name)

    @property
    @abstractmethod
    def _stored(self) -> dict[str, Saved]:
        """The user's own, in the config."""

    @abstractmethod
    def _checked(self, value: str) -> str:
        """value as it is stored. Raises ValueError when it is not of this
        kind."""

    @abstractmethod
    def _to_store(self, name: str, value: str) -> Saved:
        """An entry for the config."""

    # ---- by id -------------------------------------------------------------

    def entries(self) -> list[PaletteEntry]:
        """Every entry: the built-in ones, then the user's in stored order."""
        return [*self.built_in_entries, *self._own_entries()]

    def _own_entries(self) -> list[PaletteEntry]:
        # A gradient saved by v1 can have a built-in's name as its value.
        return [
            PaletteEntry(
                entry_id, saved.name, self.built_in.get(saved.value, saved.value), False
            )
            for entry_id, saved in self._stored.items()
        ]

    def ids(self) -> list[str]:
        return [entry.id for entry in self.entries()]

    def enum_source(self) -> EnumSource:
        """These entries as the ones a setting may refer to. The core registers
        it as the "colors" or the "gradients" enum source."""
        return EnumSource(options=self.ids, validate=LiveIds(self.kind, self.ids))

    def get(self, entry_id: str) -> PaletteEntry | None:
        for entry in self.entries():
            if entry.id == entry_id:
                return entry
        return None

    def get_or_raise(self, entry_id: str) -> PaletteEntry:
        entry = self.get(entry_id)
        if entry is None:
            raise NotFound(self.kind, entry_id)
        return entry

    def create(self, name: str, value: str) -> PaletteEntry:
        """Raises Invalid for a blank name or a value that is not of this kind,
        and Conflict for a name that is taken, ignoring case."""
        assert_loop_thread(self._ledfx.loop)
        self._ensure_free(name)
        return self._add(name, self._checked_or_raise(value))

    def update(
        self, entry_id: str, *, name: str | None = None, value: str | None = None
    ) -> PaletteEntry:
        """Change an entry of the user. Raises as create does, NotFound for an
        unknown id, and Conflict for a built-in."""
        assert_loop_thread(self._ledfx.loop)
        entry = self._own_or_raise(entry_id, _NOT_CHANGEABLE)
        if name is not None:
            self._ensure_free(name, renamed_id=entry_id)
        new_value = entry.value if value is None else self._checked_or_raise(value)
        self._store(entry_id, entry.name if name is None else name, new_value)
        return self.get_or_raise(entry_id)

    def delete(self, entry_id: str) -> None:
        """Delete an entry of the user. A light that used it before keeps its
        value in the history, and a draft with it does too.

        Raises NotFound for an unknown id, Conflict for a built-in, and InUse
        while a light, a scene, a preset or a saved effect uses it."""
        assert_loop_thread(self._ledfx.loop)
        entry = self._own_or_raise(entry_id, _NOT_DELETABLE)
        if refusal := self.in_use(entry_id):
            raise refusal
        self._ledfx.virtuals.replace_in_effect_history(entry_id, entry.value)
        self._ledfx.saved_effects.replace_in_definitions(entry_id, entry.value)
        self._ledfx.drafts.replace_in_definitions(entry_id, entry.value)
        del self._stored[entry_id]
        _LOGGER.info("Deleted %s: %s", self.kind, Named(entry.name))
        self._changed(entry_id, "removed")

    def usage(self, entry_id: str) -> UsedBy:
        """What uses an entry, a built-in one too: what a new value changes, and
        what keeps an entry from being deleted. NotFound for an unknown id."""
        self.get_or_raise(entry_id)

        def uses_it(_effect_type: str, settings: Mapping[str, object]) -> bool:
            return entry_id in settings.values()

        return UsedBy(
            virtuals=self._ledfx.virtuals.using(uses_it),
            scenes=self._ledfx.scenes.using(uses_it),
            presets=self._ledfx.presets.using(uses_it),
            effects=self._ledfx.saved_effects.using(entry_id),
        )

    def in_use(self, entry_id: str) -> InUse | None:
        """Why an entry can't be deleted: what uses it. None if nothing does."""
        name = self.get_or_raise(entry_id).name
        return self.usage(entry_id).refusal(_IN_USE[self.kind], name)

    def _own_or_raise(
        self, entry_id: str, refusals: Mapping[str, Sentence]
    ) -> PaletteEntry:
        """The entry. Raises Conflict, with the refusal for this kind, when it is
        built in."""
        entry = self.get_or_raise(entry_id)
        if entry.builtin:
            raise Conflict(refusals[self.kind](name=entry.name))
        return entry

    def _ensure_free(self, name: str, renamed_id: str | None = None) -> None:
        names = {entry.id: entry.name for entry in self.entries()}
        ensure_unique_name(
            self.kind, name, names, exclude_id=renamed_id, loc=NAME_IN_BODY
        )

    def _checked_or_raise(self, value: str) -> str:
        try:
            return self._checked(value)
        except ValueError as err:
            raise Invalid(told_in(err), loc=("body", "value")) from err

    def _add(self, name: str, value: str) -> PaletteEntry:
        entry_id = new_id(self.id_kind, self.ids())
        self._store(entry_id, name, value)
        return self.get_or_raise(entry_id)

    def _store(self, entry_id: str, name: str, value: str) -> None:
        self._stored[entry_id] = self._to_store(name, value)
        _LOGGER.info("Saved %s: %s", self.kind, Named(name))
        self._ledfx.virtuals.redraw_users_of(entry_id)
        self._ledfx.drafts.redraw_users_of(entry_id)
        self._changed(entry_id, "changed")

    def _changed(self, entry_id: str, change: "ResourceChange") -> None:
        self._ledfx.config_store.request_save()
        self._ledfx.events.fire_event(ColorsUpdatedEvent())
        self._ledfx.events.fire_event(
            ResourceChangedEvent(self.resource, entry_id, change)
        )

    # ---- by name, for API v1 -----------------------------------------------

    @property
    def own(self) -> dict[str, str]:
        """The values of the user's own, by name."""
        return {saved.name: saved.value for saved in self._stored.values()}

    def __contains__(self, name: str) -> bool:
        return name in self.built_in or name in self.own

    def is_users_own(self, name: str) -> bool:
        """Whether name is an entry that the user can change and delete."""
        return name in self.own and name not in self.built_in

    def named(self, name: str) -> PaletteEntry | None:
        """The entry with this name. The user's own comes before a built-in of
        its name."""
        for entry in [*self._own_entries(), *self.built_in_entries]:
            if entry.name == name:
                return entry
        return None

    def in_use_by_name(self, name: str) -> str | None:
        """in_use for the entry with this name, in v1's words."""
        entry = self.named(name)
        refusal = None if entry is None else self.in_use(entry.id)
        return None if refusal is None else str(refusal)

    def values_by_name(self) -> dict[str, str]:
        """Every entry. The user's own wins over a built-in of its name."""
        return {**self.built_in, **self.own}

    def ensure_not_built_in(self, name: str) -> None:
        """Raise Conflict when nothing can be saved under name."""
        if name in self.built_in:
            raise Conflict(_NAME_IS_BUILT_IN[self.kind](name=name))

    def save_by_name(self, name: str, value: str) -> None:
        """Store value under name, in place of the user's entry that has it.

        Raises Conflict for a built-in's name, and Invalid for a value that
        is not of this kind."""
        assert_loop_thread(self._ledfx.loop)
        self.ensure_not_built_in(name)
        checked = self._checked_or_raise(value)
        entry = self.named(name)
        if entry is None:
            self._add(name, checked)
        else:
            self._store(entry.id, name, checked)

    def delete_by_name(self, name: str) -> None:
        """Raises as delete does."""
        assert_loop_thread(self._ledfx.loop)
        if name in self.built_in:
            raise Conflict(_NOT_DELETABLE[self.kind](name=name))
        entry = self.named(name)
        if entry is None:
            raise NotFound(self.kind, name)
        self.delete(entry.id)


class Colors(PaletteEntries[SavedColor]):
    """The colors, as hex."""

    kind = "color"
    id_kind = IdKind.COLOR
    resource = Resource.COLOR
    built_in = LEDFX_COLORS
    built_in_entries = _built_in(LEDFX_COLORS, LEDFX_COLOR_IDS)

    @property
    @override
    def _stored(self) -> dict[str, SavedColor]:
        return self._ledfx.config.user_colors

    @override
    def _checked(self, value: str) -> str:
        return validate_color(value)

    @override
    def _to_store(self, name: str, value: str) -> SavedColor:
        return SavedColor(name=name, value=value)


class Gradients(PaletteEntries[SavedGradient]):
    """The gradients, as CSS."""

    kind = "gradient"
    id_kind = IdKind.GRADIENT
    resource = Resource.GRADIENT
    built_in = LEDFX_GRADIENTS
    built_in_entries = _built_in(LEDFX_GRADIENTS, LEDFX_GRADIENT_IDS)

    @property
    @override
    def _stored(self) -> dict[str, SavedGradient]:
        return self._ledfx.config.user_gradients

    @override
    def _checked(self, value: str) -> str:
        return validate_gradient(value)

    @override
    def _to_store(self, name: str, value: str) -> SavedGradient:
        return SavedGradient(name=name, value=value)


class Palette:
    """Owns the user's own colors and gradients (config.user_colors and
    config.user_gradients)."""

    def __init__(self, ledfx: "LedFxCore") -> None:
        self._ledfx = ledfx
        self.colors = Colors(ledfx)
        self.gradients = Gradients(ledfx)

    def colors_to_cycle_through(self) -> list[str]:
        """The values of the user's own colors, or of the built-in ones when
        there are none."""
        return list((self.colors.own or self.colors.built_in).values())

    def value_of(self, entry_id: str) -> str | None:
        """The value of a color or a gradient, or None for an unknown id."""
        entry = self.colors.get(entry_id) or self.gradients.get(entry_id)
        return None if entry is None else entry.value

    def drawn(self, config: PluginConfig) -> PluginConfig:
        """An effect's config with a value in place of each palette id. The
        setting's default stands in for an entry that is gone."""
        model = type(config)
        values: dict[str, object] = {}
        for setting, entry_id in palette_ids_in(config).items():
            value = self.value_of(entry_id)
            if value is None:
                _LOGGER.warning("%s refers to %s, which is gone", setting, entry_id)
                value = model.model_fields[setting].get_default()
            values[setting] = value
        return config.with_values(**values) if values else config

    def plain_settings(
        self, effect_type: str, settings: Mapping[str, object]
    ) -> dict[str, object]:
        """Stored settings of an effect with values in place of ids and of the
        names of built-in gradients. A setting whose entry is gone is left out,
        so its default applies. An effect type that isn't registered has no
        known settings, so its own stay as they are."""
        plain = dict(settings)
        if not self._ledfx.effects.knows(effect_type):
            return plain
        model = self._ledfx.effects.get_class(effect_type).config_model()
        for name, setting in palette_settings(model).items():
            stored = plain.get(name)
            if not isinstance(stored, str):
                continue
            if setting.id_kind is IdKind.GRADIENT and has_no_colors(stored):
                # It counts as not set, as where settings are checked.
                stored = model.model_fields[name].get_default()
            if setting.is_reference(stored):
                value = self.value_of(stored)
                if value is None:
                    del plain[name]
                else:
                    plain[name] = value
            elif setting.id_kind is IdKind.GRADIENT:
                plain[name] = LEDFX_GRADIENTS.get(stored, stored)
        return plain

    def with_ids_kept(
        self, stored: Mapping[str, object], sent: Mapping[str, object]
    ) -> dict[str, object]:
        """What a v1 client sent, which saw values only: a setting it sends back
        with the value it was shown keeps the id that is stored."""
        kept = dict(sent)
        for name, value in sent.items():
            entry_id = stored.get(name)
            if (
                isinstance(entry_id, str)
                and isinstance(value, str)
                and self.value_of(entry_id) == value
            ):
                kept[name] = entry_id
        return kept


def palette_ids_in(config: BaseModel) -> dict[str, str]:
    """The settings of an effect, or of a node of a built one, that refer to a
    palette entry, with its id."""
    settings = palette_settings(type(config))
    return {
        name: value
        for name, value in config
        if name in settings and settings[name].is_reference(value)
    }
