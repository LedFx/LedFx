"""v2 virtuals models: closed and bounded.

Request bodies are strict. Responses are built from the manager's objects
with model_construct (Virtual.of), and Virtual.config is a view without the
request bounds, so a stored value that breaks a v2 bound is shown as it is
(and still passes response validation) instead of failing the request.
"""

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Annotated, Literal, Self

from annotated_types import Ge, Le
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    model_validator,
)
from pydantic_core import InitErrorDetails

from ledfx.api.v2.core.message import WHICH_SENTENCE, MessageKey, message_key
from ledfx.api.v2.models.ids import (
    DeviceIdParam,
    SegmentDeviceIdParam,
    VirtualIdParam,
)
from ledfx.api.v2.models.names import NAME_RULES, Name
from ledfx.api.v2.models.plugins import (
    MAX_PIXEL,
    MAX_ROWS,
    EffectConfigBody,
    EffectConfigPatchBody,
    EffectPartsBody,
    EffectState,
    TypeId,
    UnknownPlugin,
    effect_state,
    strict_variant,
)
from ledfx.color import validate_color
from ledfx.configuration.fields import PaletteSetting
from ledfx.configuration.models import LOWEST_FREQUENCY_TOO_HIGH, ROTATE_WITHOUT_ROWS
from ledfx.configuration.models import VirtualConfig as StoredVirtualConfig
from ledfx.configuration.schema import V1_ONLY_SETTINGS
from ledfx.errors import as_pydantic
from ledfx.ids import IdKind
from ledfx.messages import BadValue, Message, Told
from ledfx.utils import START_AFTER_END
from ledfx.virtuals import runs_nothing

if TYPE_CHECKING:
    from ledfx.drafts import Draft
    from ledfx.effects import EffectRegistry
    from ledfx.virtuals import OffBecause
    from ledfx.virtuals import Virtual as VirtualObject

_CLOSED = ConfigDict(extra="forbid", frozen=True)
# Models holding an effect union: its schema is built on first use, after the
# plugin registries have loaded (see ledfx.api.v2.models.plugins).
_LAZY = ConfigDict(extra="forbid", frozen=True, defer_build=True)

MAX_SEGMENTS = 4096
MAX_TARGETS = 1024

if TYPE_CHECKING:
    VirtualConfig = StoredVirtualConfig
    VirtualConfigView = StoredVirtualConfig
else:
    _VirtualConfigFields = strict_variant(
        StoredVirtualConfig,
        "VirtualConfig",
        limits={
            "name": NAME_RULES,
            "grouping": (Le(4096),),
            "center_offset": (Ge(-MAX_PIXEL), Le(MAX_PIXEL)),
            "rows": (Ge(1), Le(MAX_ROWS)),
        },
        leave_out=V1_ONLY_SETTINGS,
    )

    class VirtualConfig(_VirtualConfigFields):
        """A virtual's settings. frequency_min must be below frequency_max,
        and rotate needs more than one row; neither is adjusted."""

        @model_validator(mode="after")
        def _consistent(self) -> Self:
            # The type and text of the manager's Invalid, which answers a
            # change that breaks a rule against a stored value.
            problems = []
            if self.frequency_min >= self.frequency_max:
                problems.append(
                    (
                        "frequency_min",
                        self.frequency_min,
                        LOWEST_FREQUENCY_TOO_HIGH,
                    )
                )
            if self.rotate != 0 and self.rows <= 1:
                problems.append(("rotate", self.rotate, ROTATE_WITHOUT_ROWS))
            if problems:
                raise ValidationError.from_exception_data(
                    "VirtualConfig",
                    [
                        InitErrorDetails(
                            type=as_pydantic(told),
                            loc=(field,),
                            input=value,
                        )
                        for field, value, told in problems
                    ],
                )
            return self


if not TYPE_CHECKING:

    class VirtualConfigView(
        strict_variant(
            StoredVirtualConfig, "VirtualConfigView", leave_out=V1_ONLY_SETTINGS
        )
    ):
        # What a response holds: strict and closed, without the request bounds,
        # so a config stored by v1 or an old file still validates. A response
        # has every setting, so the spec says that each is required.
        model_config = ConfigDict(json_schema_serialization_defaults_required=True)


ColorStr = Annotated[
    str, Field(min_length=1, max_length=256), AfterValidator(validate_color)
]
# A color, or the id of a saved or built-in one.
ColorSetting = Annotated[
    str,
    Field(min_length=1, max_length=256),
    AfterValidator(PaletteSetting(IdKind.COLOR, "colors", validate_color)),
]
Seconds = Annotated[float, Field(gt=0, le=86400)]
# How long a tool runs unless the client asks again: one that is gone doesn't.
ToolSeconds = Annotated[float, Field(ge=1, le=3600)]
Millis = Annotated[float, Field(ge=0, le=60000)]
Fraction = Annotated[float, Field(ge=0, le=1)]
Pixel = Annotated[int, Field(ge=0, le=MAX_PIXEL)]
VirtualIds = Annotated[
    list[VirtualIdParam], Field(min_length=1, max_length=MAX_TARGETS)
]

# One entry of GET /virtuals/{virtual_id}/effect-history: a registered type's
# settings, or an UnknownPlugin for a type that is gone.
EffectHistoryItem = EffectState | UnknownPlugin


def start_after_end(model: str, start: int) -> ValidationError:
    """The error every range reports when it is reversed, at ("start",)."""
    return ValidationError.from_exception_data(
        model,
        [
            InitErrorDetails(
                type=as_pydantic(START_AFTER_END),
                loc=("start",),
                input=start,
            )
        ],
    )


class VirtualSegment(BaseModel):
    """A run of one device's pixels, start and end inclusive; or, with "gap"
    as its device_id, pixels that go to no device (the empty cells of a
    matrix). A virtual's gaps take at most 262144 pixels together."""

    model_config = _CLOSED

    device_id: SegmentDeviceIdParam
    start: Pixel
    end: Pixel
    invert: bool = False

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.start > self.end:
            raise start_after_end("VirtualSegment", self.start)
        return self


# The segments a request gives a virtual, as its whole list.
VirtualSegments = Annotated[list[VirtualSegment], Field(max_length=MAX_SEGMENTS)]


class VirtualSegmentView(BaseModel):
    """VirtualSegment as LedFx holds it. The device_id of an edited
    config.json need not have the form of one that LedFx makes."""

    model_config = _CLOSED

    device_id: str = Field(description='A device\'s id, or "gap"')
    start: int
    end: int
    invert: bool


class VirtualCreate(BaseModel):
    """POST /virtuals. LedFx makes the id."""

    model_config = _CLOSED

    config: VirtualConfig
    segments: VirtualSegments = []


class VirtualDuplicate(BaseModel):
    """POST /virtuals/{virtual_id}/duplicate: the name of the copy. LedFx makes
    its id."""

    model_config = _CLOSED

    name: Name


class DevicePart(BaseModel):
    """A part of a device (a WLED segment, a LIFX Mirror ring)."""

    model_config = _CLOSED

    device_id: str
    part: str | None = Field(
        description="The device's own name for the part; null when unknown"
    )


def _device_part(virtual: "VirtualObject") -> DevicePart | None:
    if virtual.part_of is None:
        return None
    return DevicePart.model_construct(
        device_id=virtual.part_of.device_id, part=virtual.part_of.part
    )


def _segments(virtual: "VirtualObject") -> list[VirtualSegmentView]:
    return [
        VirtualSegmentView.model_construct(
            device_id=device_id, start=start, end=end, invert=invert
        )
        for device_id, start, end, invert in virtual.segments
    ]


class VirtualUpdate(BaseModel):
    """PATCH /virtuals/{virtual_id} (as Partial[VirtualUpdate]): any of these."""

    model_config = _CLOSED

    config: VirtualConfig
    segments: VirtualSegments
    active: bool
    dmx_paused: bool


class VirtualUpdateView(BaseModel):
    """VirtualUpdate with the request bounds left out: what a PATCH is checked
    against for the settings it does not change."""

    model_config = _CLOSED

    config: VirtualConfigView
    segments: list[VirtualSegmentView]
    active: bool
    dmx_paused: bool

    @classmethod
    def of(cls, virtual: "VirtualObject") -> Self:
        """The virtual's current state: what a PATCH is applied to."""
        return cls.model_construct(
            config=VirtualConfigView.model_construct(**virtual.config.model_dump()),
            segments=_segments(virtual),
            active=virtual.active,
            dmx_paused=virtual.is_dmx_paused(),
        )


class SwitchedOff(BaseModel):
    """A light that LedFx switched off, as another one took its place. It keeps
    its effect: active true switches it on again, and the other one off."""

    model_config = _CLOSED

    virtual_id: str
    by_virtual_id: str = Field(description="The light that took its place")
    reason: Literal["same_leds", "same_device"] = Field(
        description="same_leds: they share LEDs. same_device: a device shows "
        "either its own light or those that others put on it"
    )

    @classmethod
    def of(cls, because: "OffBecause") -> Self:
        return cls(
            virtual_id=because.virtual_id,
            by_virtual_id=because.by_virtual_id,
            reason=because.reason,
        )

    @classmethod
    def each(cls, switched_off: "Sequence[OffBecause]") -> list[Self]:
        return [cls.of(because) for because in switched_off]


def current_effect(
    virtual: "VirtualObject", effects: "EffectRegistry"
) -> BaseModel | None:
    """The running effect; else a stored effect whose type is not registered
    (which cannot run, so only the config shows it); else None."""
    effect = virtual.running_effect
    if effect is not None:
        return effect_state(
            effect.type,
            effect.stored_config.as_dict(mode="json"),
            effects,
            effect.to_store().parts,
        )
    entry = virtual.entry
    if entry is not None and entry.effect is not None:
        state = effect_state(entry.effect.type, entry.effect.config, effects)
        if isinstance(state, UnknownPlugin):
            return state
    return None


def shown_effect(virtual: "VirtualObject", effects: "EffectRegistry") -> BaseModel:
    """current_effect for a virtual that just got one: Conflict when it has
    none."""
    state = current_effect(virtual, effects)
    if state is None:
        raise runs_nothing(virtual)
    return state


class DraftOnLight(BaseModel):
    """The draft that a virtual shows in place of its effect."""

    model_config = _LAZY

    id: str
    name: str | None


class Virtual(BaseModel):
    """A virtual: its settings, where its pixels go and what it shows."""

    model_config = _LAZY

    id: str
    name: str
    config: VirtualConfigView
    device_id: str | None = Field(
        description="The device whose own virtual this is. Null for any other, "
        "whichever devices its segments are on"
    )
    part_of: DevicePart | None = Field(
        description="The part of a device that this virtual was made for"
    )
    auto_generated: bool
    blender_helper: bool = Field(
        description="Always false: a Blender runs its effects itself, and needs no other "
        "virtuals for that. It is here for the integration for Home Assistant 1.0.0, "
        "which reads it"
    )
    segments: list[VirtualSegmentView]
    pixel_count: int = Field(
        description="How many pixels the effect draws: with the gaps, and with "
        "the mapping copy only the longest segment"
    )
    led_count: int = Field(
        description="How many device pixels the segments hold, without the "
        "gaps; a pixel that two segments share counts once"
    )
    active: bool
    off_because: SwitchedOff | None = Field(
        description="Why it is off, if LedFx switched it off for another light. Null "
        "while it is on, when somebody switched it off, and once the other light is "
        "deleted. After a restart it names the light that has its place, whoever "
        "switched it off"
    )
    streaming: bool
    last_effect_id: str | None
    effect: EffectState | UnknownPlugin | None
    matching_preset_id: str | None = Field(
        description="The first preset of the effect's type with the settings of "
        "effect, or null"
    )
    matching_part_preset_ids: dict[str, str | None] = Field(
        description="The same for each effect that effect runs itself: the names in its "
        "parts. Empty when it can't run any"
    )
    color_override: str | None = Field(
        description="The color or gradient that recolors this virtual, from a color "
        "pad or a DMX mapping, or null. A virtual without an effect shows a pad's as "
        "it is, though it is not active; one that is switched off shows nothing "
        "(pad_not_shown_on of its pad set)"
    )
    dmx_mapped: bool = Field(
        description="Whether a DMX input controls this virtual, itself or by its pads"
    )
    draft: DraftOnLight | None = Field(
        description="An effect that somebody makes at this moment and that shows in "
        "place of this virtual's (GET /effect-drafts/{draft_id}), also while it is not "
        "active. Everything else here is as without it."
    )
    dmx_paused: bool = Field(
        description="Whether the DMX input is kept off this virtual. A pause of its "
        "pads or of the DMX input does not show here."
    )

    @classmethod
    def of(
        cls,
        virtual: "VirtualObject",
        effects: "EffectRegistry",
        *,
        dmx_mapped: bool,
        matching_preset_id: str | None,
        matching_part_preset_ids: dict[str, str | None],
        draft: "Draft | None" = None,
    ) -> Self:
        entry = virtual.entry
        return cls.model_construct(
            id=virtual.id,
            name=virtual.name,
            config=VirtualConfigView.model_construct(**virtual.config.model_dump()),
            device_id=virtual.is_device or None,
            part_of=_device_part(virtual),
            auto_generated=virtual.auto_generated,
            blender_helper=False,
            segments=_segments(virtual),
            pixel_count=virtual.pixel_count,
            led_count=virtual.led_count,
            active=virtual.active,
            off_because=(
                SwitchedOff.of(virtual.off_because) if virtual.off_because else None
            ),
            streaming=virtual.streaming,
            last_effect_id=entry.last_effect if entry is not None else None,
            effect=current_effect(virtual, effects),
            matching_preset_id=matching_preset_id,
            matching_part_preset_ids=matching_part_preset_ids,
            color_override=virtual.color_override,
            dmx_mapped=dmx_mapped,
            draft=DraftOnLight.model_construct(id=draft.id, name=draft.name)
            if draft is not None
            else None,
            dmx_paused=virtual.is_dmx_paused(),
        )


class VirtualUpdated(Virtual):
    """A virtual after a change, and the lights that LedFx switched off for it."""

    switched_off: list[SwitchedOff]

    @classmethod
    def after(cls, shown: Virtual, switched_off: "Sequence[OffBecause]") -> Self:
        return cls.model_construct(
            **dict(shown), switched_off=SwitchedOff.each(switched_off)
        )


class EffectStarted(BaseModel):
    """The effect that a virtual runs now, and the lights that LedFx switched off
    for it."""

    model_config = _LAZY

    effect: EffectState | UnknownPlugin
    switched_off: list[SwitchedOff]

    @classmethod
    def on(
        cls,
        virtual: "VirtualObject",
        effects: "EffectRegistry",
        switched_off: "Sequence[OffBecause]",
    ) -> Self:
        return cls.model_construct(
            effect=shown_effect(virtual, effects),
            switched_off=SwitchedOff.each(switched_off),
        )


class EffectPut(BaseModel):
    """PUT /virtuals/{virtual_id}/effect: start an effect.

    config is checked against the type's settings; without it the type's
    stored settings are used, and without parts the stored parts. With restore_after_s
    the current effect comes back after that many seconds."""

    model_config = _LAZY

    type: TypeId
    config: EffectConfigBody | None = None
    parts: EffectPartsBody | None = None
    restore_after_s: Seconds | None = None
    transition: bool | None = Field(
        default=None,
        description="Whether the virtual's transition is shown. Null: it is, but not "
        "with restore_after_s. True with restore_after_s: also when the effect from "
        "before comes back. A virtual that was off goes dark at once",
    )


class EffectPatch(BaseModel):
    """PATCH /virtuals/{virtual_id}/effect: change some settings of the
    running effect (checked against its type's settings)."""

    model_config = _LAZY

    type: TypeId | None = Field(
        default=None,
        description="The effect type the change is for: when another one runs, "
        "or none, it is a 409 and nothing changes",
    )
    config: EffectConfigPatchBody


class ClearEffects(BaseModel):
    """POST /virtuals/clear-effects: blank these virtuals (default: all)."""

    model_config = _CLOSED

    virtual_ids: VirtualIds | None = None


_GLOBAL_SETTINGS = (
    "gradient",
    "background_color",
    "background_brightness",
    "brightness",
    "flip",
    "mirror",
)


class ApplyConfig(BaseModel):
    """POST /virtuals/apply-config: write these settings into every running
    effect that has them (default: on all virtuals). gradient is a gradient,
    or the id or name of a saved or built-in one; background_color a color or
    the id of one. flip and mirror are explicit booleans: v2 has no
    "toggle"."""

    model_config = _CLOSED

    virtual_ids: VirtualIds | None = None
    gradient: Annotated[str, Field(min_length=1, max_length=4096)] | None = None
    background_color: ColorSetting | None = None
    background_brightness: Fraction | None = None
    brightness: Fraction | None = None
    flip: bool | None = None
    mirror: bool | None = None

    @model_validator(mode="after")
    def _one_setting(self) -> Self:
        if all(getattr(self, name) is None for name in _GLOBAL_SETTINGS):
            raise BadValue(
                Message(
                    "effect_settings_missing",
                    "Give at least one of {settings}",
                    settings=", ".join(_GLOBAL_SETTINGS),
                )
            )
        return self


class ApplyConfigCounts(BaseModel):
    """Effects updated, skipped (they have none of the settings) and failed
    (they refused the settings)."""

    model_config = _CLOSED

    updated: int
    skipped: int
    failed: int


class SetEffectAll(BaseModel):
    """POST /virtuals/set-effect: start one effect on these virtuals
    (default: all). Without config, the type's defaults start."""

    model_config = _LAZY

    type: TypeId
    config: EffectConfigBody | None = None
    virtual_ids: VirtualIds | None = None
    restore_after_s: Seconds | None = None


class SetEffectAllCounts(BaseModel):
    """Per virtual: applied; blocked (streamed to, with a fallback); failed
    (refused the effect, e.g. no segments)."""

    model_config = _CLOSED

    applied: int
    blocked: int
    failed: int
    switched_off: list[SwitchedOff]


class ForceColor(BaseModel):
    model_config = _CLOSED

    color: ColorStr


class Calibration(BaseModel):
    """PUT /virtuals/{virtual_id}/calibration: calibration mode, for duration_s
    seconds."""

    model_config = _CLOSED

    duration_s: ToolSeconds


class Highlight(BaseModel):
    """Light a device's pixels start..end (inclusive) on a calibrating virtual."""

    model_config = _CLOSED

    device_id: DeviceIdParam
    start: Pixel
    end: Pixel
    invert: bool = False

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.start > self.end:
            raise start_after_end("Highlight", self.start)
        return self


class CopyEffect(BaseModel):
    """POST /virtuals/{virtual_id}/copy-effect: start this virtual's effect,
    with its settings, on virtual_ids."""

    model_config = _CLOSED

    virtual_ids: VirtualIds


class VirtualNotSet(BaseModel):
    """A virtual that an action could not set, and why."""

    model_config = _CLOSED

    virtual_id: str
    reason: str
    message: MessageKey | None = Field(description=WHICH_SENTENCE.format("reason"))

    @classmethod
    def each(cls, reasons: Mapping[str, Told]) -> list[Self]:
        """One for each virtual in reasons, which has the reason by id."""
        return [
            cls(
                virtual_id=virtual_id,
                reason=str(reason),
                message=message_key(reason),
            )
            for virtual_id, reason in reasons.items()
        ]


class CopyEffectResult(BaseModel):
    """What copying an effect did not manage; the others run it."""

    model_config = _CLOSED

    not_set: list[VirtualNotSet]
    switched_off: list[SwitchedOff]
