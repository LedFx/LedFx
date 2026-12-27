"""v2 scenes models.

A client may send an entry back as it read it, so an entry in a request can
hold what LedFx itself would not take in a new one: a virtual or an effect type
that is gone. SceneEntryBody therefore checks only the form; new_entry checks
the rest, for the entries that changed.
"""

from collections.abc import Mapping
from functools import cache
from typing import TYPE_CHECKING, Annotated, Literal, Self
from weakref import WeakKeyDictionary

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator
from pydantic_core import PydanticKnownError

from ledfx.api.v2.core.problem import LOC_WITHOUT_MODEL
from ledfx.api.v2.models.images import OWN_PICTURE, OwnPicture
from ledfx.api.v2.models.names import MAX_NAME_LENGTH, Name, trimmed
from ledfx.api.v2.models.plugins import (
    MAX_TEXT,
    EffectConfigBody,
    EffectPartsBody,
    checked_config,
    checked_parts,
    effect_state,
    effect_variant,
    sent_parts,
)
from ledfx.api.v2.models.virtuals import (
    MAX_TARGETS,
    EffectHistoryItem,
    SwitchedOff,
    VirtualIds,
    VirtualNotSet,
)
from ledfx.configuration.fields import JsonExtra, VirtualId
from ledfx.configuration.models import EffectPart, SceneVirtual
from ledfx.configuration.models import Scene as StoredScene
from ledfx.configuration.presets import PresetSettings
from ledfx.errors import Invalid, NotFound, UnknownId
from ledfx.images import picture_of
from ledfx.messages import BadValue, Message
from ledfx.scenes import StartedEffect, scene_action

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_CLOSED = ConfigDict(extra="forbid", frozen=True)
# Models holding an effect union: its schema is built on first use, after the
# plugin registries have loaded (see ledfx.api.v2.models.plugins).
_LAZY = ConfigDict(extra="forbid", frozen=True, defer_build=True)

Text = Annotated[str, Field(max_length=MAX_TEXT)]
# The effect type or preset id of an entry. Not TypeId or PresetIdParam: v1
# stores longer ones, and an empty type. _new_entry refuses an unknown one.
EntryName = Annotated[str, Field(max_length=MAX_TEXT)]
# Not VirtualIdParam: a stored entry can name a virtual that is gone, or have an
# id that is too long for a path.
EntryVirtualId = Annotated[
    VirtualId, Field(min_length=1, max_length=MAX_TEXT, description="A virtual's id")
]


class SceneSwitch(BaseModel):
    """What a scene does with a virtual that it starts no effect on: clear its
    effect (stop), show black (forceblack), or leave it as it is (ignore)."""

    model_config = _CLOSED

    virtual_id: EntryVirtualId
    action: Literal["stop", "forceblack", "ignore"]


class EntryPreset(BaseModel):
    """The preset an entry follows: an effect type and one of its presets."""

    model_config = _CLOSED

    type: EntryName
    preset_id: EntryName


class SceneEffect(BaseModel):
    """The effect that a scene starts on a virtual."""

    model_config = _LAZY

    virtual_id: EntryVirtualId
    action: Literal["activate"]
    effect: EffectHistoryItem | None = Field(
        description="What it starts, with every setting; null when it starts nothing"
    )
    preset: EntryPreset | None = Field(
        description="The preset it follows: later changes to it reach the scene"
    )
    matching_preset_id: str | None = Field(
        description="The first preset with the settings of effect"
    )


class EffectSettings(BaseModel):
    """An effect type and settings for it. Settings left out take their
    defaults. Parts left out stay as the entry has them: send {} for none."""

    model_config = _LAZY

    type: EntryName
    config: EffectConfigBody
    parts: EffectPartsBody | None = None
    available: bool = Field(
        True, description="Ignored. An effect whose type is gone answers false"
    )


class SceneEffectBody(BaseModel):
    """Start an effect on a virtual: with the settings of effect, or with those
    a preset has when the scene is activated. An entry read from a scene has
    both; then they must be the same settings."""

    model_config = _LAZY

    virtual_id: EntryVirtualId
    action: Literal["activate"]
    effect: EffectSettings | None = None
    preset: EntryPreset | None = None
    matching_preset_id: Text | None = Field(
        None, description="Ignored: it does not choose a preset"
    )


SceneEntry = Annotated[SceneEffect | SceneSwitch, Field(discriminator="action")]
SceneEntryBody = Annotated[
    SceneEffectBody | SceneSwitch, Field(discriminator="action"), LOC_WITHOUT_MODEL
]
SceneEntries = Annotated[list[SceneEntryBody], Field(max_length=MAX_TARGETS)]
# LedFx stores the tags of a scene in one text, with commas between them.
_NO_COMMA = "^[^,]+$"


def _tag(tag: str) -> str:
    """As a name, but not blank and without a comma."""
    tag = trimmed(tag)
    if not tag:
        raise PydanticKnownError("string_too_short", {"min_length": 1})
    if "," in tag:
        raise PydanticKnownError("string_pattern_mismatch", {"pattern": _NO_COMMA})
    return tag


Tag = Annotated[
    str,
    JsonExtra({"minLength": 1, "maxLength": MAX_NAME_LENGTH, "pattern": _NO_COMMA}),
    AfterValidator(_tag),
]
Tags = Annotated[list[Tag], Field(max_length=100)]


def _shown_tags(stored: str | None) -> list[str]:
    return [tag for part in (stored or "").split(",") if (tag := part.strip())]


def stored_tags(tags: list[str]) -> str | None:
    return ",".join(tag.strip() for tag in tags) or None


# A StartedEffect is one entry's, and a new one when anything in it changes.
_SHOWN: WeakKeyDictionary[StartedEffect, SceneEffect] = WeakKeyDictionary()


def _shown_entry(
    virtual_id: VirtualId,
    entry: SceneVirtual,
    ledfx: "LedFxCore",
    started: StartedEffect | None = None,
) -> SceneEffect | SceneSwitch:
    """An entry as v2 shows it. With started, what it starts as the SceneManager
    remembers it, the answer is remembered too."""
    if started is not None:
        shown = _SHOWN.get(started)
        if shown is None:
            shown = _SHOWN[started] = _with_effect(
                virtual_id,
                started.presets.effect_type,
                entry.preset,
                PresetSettings(dict(started.settings), started.parts),
                started.matching_preset_id,
                ledfx,
            )
        return shown
    action = scene_action(entry)
    if action == "stop" or action == "forceblack":
        return SceneSwitch(virtual_id=virtual_id, action=action)
    if action != "activate":  # "ignore", and what an activation doesn't know
        return SceneSwitch(virtual_id=virtual_id, action="ignore")
    settings = ledfx.scenes.settings_started_by(entry)
    if entry.type is None or settings is None:
        return SceneEffect(
            virtual_id=virtual_id,
            action="activate",
            effect=None,
            preset=None,
            matching_preset_id=None,
        )
    matching = ledfx.presets.matching(entry.type, settings.config, settings.parts)
    return _with_effect(
        virtual_id,
        entry.type,
        entry.preset,
        settings,
        matching.id if matching else None,
        ledfx,
    )


def _with_effect(
    virtual_id: VirtualId,
    effect_type: str,
    preset_id: str | None,
    settings: PresetSettings,
    matching_preset_id: str | None,
    ledfx: "LedFxCore",
) -> SceneEffect:
    return SceneEffect.model_construct(
        virtual_id=virtual_id,
        action="activate",
        effect=effect_state(
            effect_type, settings.config, ledfx.effects, settings.parts
        ),
        preset=(
            EntryPreset.model_construct(type=effect_type, preset_id=preset_id)
            if preset_id
            else None
        ),
        matching_preset_id=matching_preset_id,
    )


def _is_as_shown(
    sent: SceneEffectBody | SceneSwitch, shown: SceneEffect | SceneSwitch
) -> bool:
    """Whether a client sent an entry back as it read it."""
    return _without_ignored(sent) == _without_ignored(shown)


def _without_ignored(
    entry: SceneEffectBody | SceneSwitch | SceneEffect,
) -> dict[str, object]:
    """entry without what a request doesn't need. An effect without parts may have an
    empty object for them."""
    dump = entry.model_dump(mode="json", exclude={"matching_preset_id"})
    effect = dump.get("effect")
    if effect is not None:
        parts = effect.pop("parts", None) or {}
        for each in (effect, *parts.values()):
            if each is not None:
                each.pop("available", None)
        effect["parts"] = {name: part for name, part in parts.items() if part}
    return dump


def _new_entry(
    sent: SceneEffectBody | SceneSwitch,
    kept: SceneVirtual | None,
    at: tuple[str | int, ...],
    ledfx: "LedFxCore",
) -> SceneVirtual:
    """sent as it is stored, in place of kept: a client that knows nothing of parts
    leaves those of the effect as they are. Invalid, at its place in the body, when it
    cannot work."""
    if ledfx.virtuals.get(sent.virtual_id) is None:
        raise UnknownId("virtual", sent.virtual_id, loc=(*at, "virtual_id"))
    if isinstance(sent, SceneSwitch):
        return SceneVirtual(action=sent.action)
    if sent.preset is not None:
        _check_preset(sent.preset, sent.effect, at, ledfx)
        return SceneVirtual(
            action="activate", type=sent.preset.type, preset=sent.preset.preset_id
        )
    if sent.effect is None:
        raise Invalid(
            Message("scene_entry_without_effect", "Send effect, or a preset to follow"),
            loc=at,
        )
    ledfx.effects.ensure_lights_can_run(sent.effect.type, at=(*at, "effect"))
    variant = effect_variant(sent.effect.type, ledfx.effects, at=(*at, "effect"))
    config = checked_config(
        variant, sent.effect.config, sent.effect.config, at=(*at, "effect", "config")
    )
    parts: Mapping[str, EffectPart] = {}
    if kept is not None and kept.type == sent.effect.type:
        parts = ledfx.scenes.parts_started_by(sent.virtual_id, kept)
    if sent.effect.parts is not None:
        at = (*at, "effect", "parts")
        parts = checked_parts(sent.effect.parts, sent.effect.type, ledfx.effects, at=at)
    return SceneVirtual(
        action="activate", type=sent.effect.type, config=config, parts=parts
    )


def _check_preset(
    ref: EntryPreset,
    effect: EffectSettings | None,
    at: tuple[str | int, ...],
    ledfx: "LedFxCore",
) -> None:
    """Invalid when ref names no preset, or when effect has other settings: the
    preset wins, so the client's change to them would be lost."""
    try:
        preset = ledfx.presets.get_or_raise(ref.type, ref.preset_id)
    except NotFound as err:
        raise Invalid(err.told, loc=(*at, "preset")) from None
    if effect is None:
        return
    if effect.type != ref.type or not ledfx.presets.is_shown_by(
        preset,
        ledfx.presets.look(
            effect.type,
            effect.config,
            preset.parts if effect.parts is None else _as_stored(effect.parts),
        ),
    ):
        raise Invalid(
            Message(
                "settings_not_of_preset",
                'These are not the settings of the preset "{preset}": '
                "send preset null to use these settings",
                preset=preset.name,
            ),
            loc=(*at, "effect"),
        )


def _as_stored(parts: EffectPartsBody) -> dict[str, EffectPart]:
    return {
        name: EffectPart(type=part.type, config=part.config or {})
        for name, part in sent_parts(parts).items()
    }


def stored_entries(
    sent: list[SceneEffectBody | SceneSwitch],
    current: Mapping[VirtualId, SceneVirtual],
    ledfx: "LedFxCore",
) -> dict[VirtualId, SceneVirtual]:
    """The entries of a request as they are stored, by virtual id. One that is
    as current shows it stays as it is stored. Invalid for a new one that cannot
    work, and for a second one for the same virtual."""
    stored: dict[VirtualId, SceneVirtual] = {}
    for index, entry in enumerate(sent):
        at = ("body", "virtuals", index)
        virtual_id = entry.virtual_id
        if virtual_id in stored:
            raise Invalid(
                Message("light_listed_twice", "This light has an entry already"),
                loc=(*at, "virtual_id"),
            )
        kept = current.get(virtual_id)
        if kept is not None and _is_as_shown(
            entry, _shown_entry(virtual_id, kept, ledfx)
        ):
            stored[virtual_id] = kept
        else:
            stored[virtual_id] = _new_entry(entry, kept, at, ledfx)
    return stored


class Scene(BaseModel):
    """A scene: what each of its virtuals gets when it is activated."""

    model_config = _LAZY

    id: str
    name: str
    image: str | None = Field(description=OWN_PICTURE)
    tags: list[str] = Field(description="Words to sort and find scenes by")
    active: bool = Field(
        description="Whether its virtuals show what it gives them. Virtuals that "
        "are gone don't count, and with none left it is not active"
    )
    virtuals: list[SceneEntry]

    @classmethod
    def of(
        cls, scene_id: str, scene: StoredScene, ledfx: "LedFxCore", *, active: bool
    ) -> Self:
        presets_of = cache(ledfx.presets.drawn)
        return cls.model_construct(
            id=scene_id,
            name=scene.name,
            image=picture_of(scene.scene_image),
            tags=_shown_tags(scene.scene_tags),
            active=active,
            virtuals=[
                _shown_entry(
                    virtual_id,
                    entry,
                    ledfx,
                    ledfx.scenes.started_effect(scene_id, virtual_id, presets_of),
                )
                for virtual_id, entry in scene.virtuals.items()
            ],
        )


class SceneCreate(BaseModel):
    """POST /scenes. virtuals says what each virtual gets. Without it the scene
    takes what the virtuals of virtual_ids (default: all) run now."""

    model_config = _LAZY

    name: Name
    image: OwnPicture = None
    tags: Tags = Field(default_factory=list)
    virtuals: SceneEntries | None = None
    virtual_ids: VirtualIds | None = None

    @model_validator(mode="after")
    def _one_way_to_choose(self) -> Self:
        if self.virtuals is not None and self.virtual_ids is not None:
            raise BadValue(
                Message(
                    "scene_lights_sent_twice", "Send virtuals or virtual_ids, not both"
                )
            )
        return self


class SceneUpdate(BaseModel):
    """PATCH /scenes/{scene_id} (as Partial[SceneUpdate]): any of these.
    virtuals replaces the whole list."""

    model_config = _LAZY

    name: Name
    image: OwnPicture
    tags: Tags
    virtuals: SceneEntries


class SceneUpdateView(BaseModel):
    """SceneUpdate with the request bounds left out: what a PATCH is checked
    against for the settings it does not change."""

    model_config = _LAZY

    name: str
    image: str | None
    tags: list[str]
    virtuals: list[SceneEntryBody]

    @classmethod
    def of(cls, scene: Scene) -> Self:
        """The scene's current state: what a PATCH is applied to."""
        return cls.model_validate(
            scene.model_dump(mode="json", include=set(cls.model_fields))
        )


class SceneSnapshot(BaseModel):
    """POST /scenes/{scene_id}/snapshot: the virtuals the scene is to have
    (default: those it has), and a new name for it (default: the one it has)."""

    model_config = _CLOSED

    virtual_ids: VirtualIds | None = None
    name: Name | None = None


class SceneActivation(BaseModel):
    """What activating a scene did not manage; the other virtuals are set."""

    model_config = _CLOSED

    not_set: list[VirtualNotSet]
    switched_off: list[SwitchedOff]
