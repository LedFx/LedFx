"""The effects that people built and saved, and the one place that changes
them.

A saved effect has an id, a name and a description. Its id is an effect type like
any other (ledfx.effect_builder.saved_type), so lights, scenes and presets name
it by that, and a change of it changes every light that runs it.
"""

import logging
from collections.abc import Callable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from ledfx.configuration.models import EffectDefinition
from ledfx.effect_builder.description import (
    Description,
    DescriptionRefused,
    Document,
    Problem,
    has_palette_id,
    hidden_dials,
    palette_ids,
    read_description,
    with_palette_id_replaced,
    without_dials,
)
from ledfx.effect_builder.program import all_pictures, pictures_to_have
from ledfx.effect_builder.saved_type import (
    EffectChange,
    SavedEffect,
    become,
    new_saved_type,
)
from ledfx.errors import Conflict, NotFound, ensure_writable
from ledfx.events import Resource, ResourceChangedEvent
from ledfx.ids import IdKind, is_id, new_id
from ledfx.log_records import Named
from ledfx.loop_thread import assert_loop_thread
from ledfx.messages import Message, Sentence
from ledfx.names import (
    NAME_IN_BODY,
    ensure_unique_name,
    is_same_name,
    keeps_its_name,
)
from ledfx.usage import UsedBy

if TYPE_CHECKING:
    from ledfx.core import LedFxCore
    from ledfx.events import ResourceChange

_LOGGER = logging.getLogger(__name__)

_IN_USE = Sentence("effect_in_use", 'The effect "{name}" is used by {users}')
NOT_CHANGEABLE = Sentence(
    "builtin_effect_not_changeable", "Cannot change built-in effect: {name}"
)
_NOT_DELETABLE = Sentence(
    "builtin_effect_not_deletable", "Cannot delete built-in effect: {name}"
)

# In Home Assistant it leads from the presets of an effect back to the effects.
_BACK = "back"


@dataclass(frozen=True)
class SavedEntry:
    """A saved effect as it is stored."""

    id: str
    name: str
    document: Document
    # Why no light can run it: a newer LedFx made it, or a hand edited it.
    problems: Sequence[Problem]
    # The src of each picture in it.
    pictures: AbstractSet[str] = frozenset()


HolderKind = Literal["virtual", "scene", "preset"]


@dataclass(frozen=True)
class Holder:
    """Something that has settings for a saved effect."""

    kind: HolderKind
    id: str


@dataclass(frozen=True)
class SavedChange:
    """What a change of a saved effect did."""

    entry: SavedEntry
    # What had a value for a dial that is gone, or one that no longer fits.
    adjusted: Sequence[Holder] = ()


def _not_usable(told: Message) -> DescriptionRefused:
    return DescriptionRefused([Problem.of((), told)])


class SavedEffects:
    """Owns config.effect_definitions. Loop only."""

    def __init__(self, ledfx: "LedFxCore") -> None:
        self._ledfx = ledfx
        # Of each saved effect that can run.
        self._types: dict[str, type[SavedEffect]] = {}
        self._problems: dict[str, Sequence[Problem]] = {}
        for effect_id, stored in self._stored.items():
            try:
                self._offer_stored(effect_id, stored)
            except DescriptionRefused as refused:
                self._problems[effect_id] = refused.problems
                _LOGGER.warning("Effect %s can't be used: %s", stored.name, refused)

    @property
    def _stored(self) -> dict[str, EffectDefinition]:
        return self._ledfx.config.effect_definitions

    # ---- reading

    def entries(self) -> list[SavedEntry]:
        """Every saved effect, in stored order."""
        return [self.get_or_raise(effect_id) for effect_id in self._stored]

    def get_or_raise(self, effect_id: str) -> SavedEntry:
        stored = self._stored.get(effect_id)
        if stored is None:
            raise NotFound("Effect", effect_id)
        problems = self._problems.get(effect_id, ())
        saved_type = self._types.get(effect_id)
        pictures = pictures_to_have(saved_type.DESCRIPTION) if saved_type else set()
        return SavedEntry(effect_id, stored.name, stored.definition, problems, pictures)

    def own_or_raise(self, effect_id: str, refusal: Sentence) -> SavedEntry:
        """A saved effect. Raises Conflict with refusal for a built-in one."""
        built_in = self._ledfx.effects.classes().get(effect_id)
        if built_in is not None:
            raise Conflict(refusal(name=built_in.NAME))
        return self.get_or_raise(effect_id)

    def using(self, palette_id: str) -> dict[str, str]:
        """The names, by id, of the saved effects that draw a color or gradient
        whatever their settings are."""
        return {
            effect_id: saved_type.NAME
            for effect_id, saved_type in self._types.items()
            if palette_id in palette_ids(saved_type.DESCRIPTION)
        }

    def drawing_picture(self, is_it: Callable[[str], bool]) -> dict[str, str]:
        """The names, by id, of the saved effects that draw a picture whatever their
        settings are. is_it says whether a src is that of the picture."""
        assert_loop_thread(self._ledfx.loop)
        return {
            effect_id: saved_type.NAME
            for effect_id, saved_type in self._types.items()
            if any(is_it(src) for src in all_pictures(saved_type.DESCRIPTION))
        }

    def usage(self, effect_id: str) -> UsedBy:
        """What uses an effect, a built-in one too: the lights that run it or will,
        the scenes that start it, and the user's presets of it or with it as a part.
        NotFound for an unknown id."""
        assert_loop_thread(self._ledfx.loop)
        if effect_id not in self._ledfx.effects.classes():
            self.get_or_raise(effect_id)
        return UsedBy(
            virtuals=self._ledfx.virtuals.using_type(effect_id),
            scenes=self._ledfx.scenes.using_type(effect_id),
            presets=self._ledfx.presets.using_type(effect_id),
        )

    # ---- changing

    def create(self, name: str, description: Description) -> SavedEntry:
        """Raises Invalid for a blank name and Conflict for a name that another
        effect has, ignoring case."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        self._ensure_free(name)
        effect_id = new_id(IdKind.SAVED_EFFECT, self._stored)
        self._store(effect_id, name, description)
        return self.get_or_raise(effect_id)

    def update(
        self,
        effect_id: str,
        *,
        name: str | None = None,
        description: Description | None = None,
    ) -> SavedChange:
        """Change a saved effect, on every light that runs it too, with every
        setting that is stored for it. Raises as create does, and NotFound for an
        unknown id."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        entry = self.get_or_raise(effect_id)
        if name is not None:
            self._ensure_free(name, renamed_id=effect_id)
        new_name = entry.name if name is None else name
        adjusted: Sequence[Holder] = ()
        if description is not None:
            adjusted = self._store(effect_id, new_name, description)
        elif new_name != entry.name:
            self._rename(effect_id, new_name)
        return SavedChange(self.get_or_raise(effect_id), adjusted)

    def delete(self, effect_id: str) -> None:
        """Delete a saved effect with its presets. The lights that ran it before
        forget their settings for it.

        Raises NotFound for an unknown id, and InUse while a light, a scene or the
        preset of another effect uses it: the detail names each, and the error the first."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        name = self.own_or_raise(effect_id, _NOT_DELETABLE).name
        usage = self.usage(effect_id)
        # Its own presets go with it.
        others = {
            key: preset_name
            for key, preset_name in usage.presets.items()
            if key.effect_type != effect_id
        }
        in_the_way = UsedBy(usage.virtuals, usage.scenes, others)
        if refusal := in_the_way.refusal(_IN_USE, name):
            raise refusal
        self._ledfx.virtuals.forget_type(effect_id)
        self._ledfx.presets.forget_type(effect_id)
        self._ledfx.effects.remove_type(effect_id)
        self._types.pop(effect_id, None)
        self._problems.pop(effect_id, None)
        del self._stored[effect_id]
        _LOGGER.info("Deleted effect: %s", Named(name))
        self._changed(effect_id, "removed")

    def replace_in_definitions(self, palette_id: str, value: str) -> None:
        """A color or gradient that no saved effect draws is about to be deleted.
        Those with it in a node that isn't drawn keep its value: a definition with an
        id that is gone would be refused."""
        assert_loop_thread(self._ledfx.loop)
        for effect_id, saved_type in list(self._types.items()):
            description = saved_type.DESCRIPTION
            if has_palette_id(description, palette_id):
                mended = with_palette_id_replaced(
                    description,
                    palette_id,
                    value,
                    self._ledfx.effects.settings_of_layer,
                )
                self._store(effect_id, saved_type.NAME, mended)

    def _ensure_free(self, name: str, renamed_id: str | None = None) -> None:
        if renamed_id and keeps_its_name(self._stored[renamed_id].name, name):
            return
        # Home Assistant lists the built-in effects by their types, and the
        # saved ones by their names.
        if is_same_name(name, _BACK):
            raise Conflict(
                Message(
                    "effect_name_not_allowed",
                    'An effect can\'t be called "{name}"',
                    name=name.strip(),
                ),
                loc=NAME_IN_BODY,
            )
        built_in = self._ledfx.effects.classes()
        types = {type_id: type_id for type_id in built_in}
        names = {type_id: effect.NAME for type_id, effect in built_in.items()}
        saved = {effect_id: stored.name for effect_id, stored in self._stored.items()}
        for existing in (types, names | saved):
            ensure_unique_name(
                "effect", name, existing, exclude_id=renamed_id, loc=NAME_IN_BODY
            )

    def _store(
        self, effect_id: str, name: str, description: Description
    ) -> list[Holder]:
        change = self._offer(effect_id, name, description)
        self._stored[effect_id] = EffectDefinition(
            name=name, definition=dict(description.document)
        )
        self._problems.pop(effect_id, None)
        _LOGGER.info("Saved effect: %s", Named(name))
        holders: Mapping[HolderKind, Sequence[str]] = {
            "virtual": self._ledfx.virtuals.follow_change(effect_id, change),
            "scene": self._ledfx.scenes.follow_change(effect_id, change),
            "preset": self._ledfx.presets.follow_change(effect_id, change),
        }
        self._changed(effect_id, "changed")
        return [Holder(kind, id) for kind, ids in holders.items() for id in ids]

    def _rename(self, effect_id: str, name: str) -> None:
        self._stored[effect_id].name = name
        saved_type = self._types.get(effect_id)
        if saved_type is not None:
            saved_type.NAME = Named(name)
        self._changed(effect_id, "changed")

    def _offer_stored(self, effect_id: str, stored: EffectDefinition) -> None:
        """Let lights run an effect from the config, where a hand or a newer LedFx
        can have put anything. Raises DescriptionRefused whatever is wrong, so that
        one effect can't stop LedFx."""
        if not is_id(IdKind.SAVED_EFFECT, effect_id):
            raise _not_usable(
                Message(
                    "effect_id_not_valid",
                    "'{id}' isn't the id of a saved effect",
                    id=effect_id,
                )
            )
        try:
            effects = self._ledfx.effects
            description = read_description(stored.definition, effects.settings_of_layer)
            # An older LedFx showed them, or a hand wrote them.
            if dead := hidden_dials(description, effects.hidden_settings_of):
                description = without_dials(
                    description, dead, effects.settings_of_layer
                )
                _LOGGER.warning(
                    "Effect %s: left out the dials %s, as forms don't offer them",
                    Named(stored.name),
                    ", ".join(dial.id for dial in dead),
                )
                stored.definition = dict(description.document)
            self._offer(effect_id, stored.name, description)
        except DescriptionRefused:
            raise
        except Exception as error:
            _LOGGER.warning("LedFx can't make the effect %s", effect_id, exc_info=error)
            raise _not_usable(
                Message(
                    "effect_not_usable",
                    "LedFx can't create this effect. See the log for details.",
                )
            ) from error

    def _offer(
        self, effect_id: str, name: str, description: Description
    ) -> EffectChange:
        """Let lights run it. When that fails, everything is as it was."""
        saved_type = self._types.get(effect_id) or new_saved_type(effect_id)
        change = become(saved_type, name, description)
        self._types[effect_id] = saved_type
        self._ledfx.effects.add_type(effect_id, saved_type)
        return change

    def _changed(self, effect_id: str, change: "ResourceChange") -> None:
        self._ledfx.config_store.request_save()
        for resource, resource_id in (
            (Resource.EFFECT, effect_id),
            (Resource.SCHEMA, f"effect/{effect_id}"),
        ):
            self._ledfx.events.fire_event(
                ResourceChangedEvent(resource, resource_id, change)
            )
