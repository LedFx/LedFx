"""v2 models of a DMX input: its mappings, and the DMX it hears. Closed and
bounded."""

from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from ledfx.api.v2.core.problem import (
    LOC_WITHOUT_MODEL,
    MAX_PROBLEM_ERRORS,
    ProblemDetailError,
    validation_errors,
)
from ledfx.api.v2.models.names import Label
from ledfx.configuration.models import VENUE_GRID_MAX
from ledfx.integrations.dmx_input import (
    DMX_CHANNELS,
    Channel,
    ColorSettings,
    DmxValue,
    MappingSettings,
    StoredMapping,
    TriggerSettings,
    check_thresholds,
)

_CLOSED = ConfigDict(extra="forbid", frozen=True)

_Id = Annotated[str, StringConstraints(min_length=1, max_length=128)]
_UniverseNumber = Annotated[int, Field(ge=0, le=0x7FFF)]
_PadIndex = Annotated[int, Field(ge=0, le=VENUE_GRID_MAX * VENUE_GRID_MAX - 1)]
_Probability = Annotated[float, Field(ge=0.0, le=1.0)]


# What a request sends. Each type of mapping has the settings that LedFx reads
# (TriggerSettings and so on), with an object that names its channels: v1 stores
# a list for some of them.


class TriggerChannelsBody(BaseModel):
    """The channel of the desk's button."""

    model_config = _CLOSED

    button: Channel


class ColorChannelsBody(BaseModel):
    """The channels of red, green and blue."""

    model_config = _CLOSED

    r: Channel
    g: Channel
    b: Channel


class FixtureChannelsBody(BaseModel):
    """The channel of the dimmer, and of red, green and blue."""

    model_config = _CLOSED

    dimmer: Channel
    r: Channel
    g: Channel
    b: Channel


class TriggerMappingBody(BaseModel):
    """A channel that presses a color pad when it reaches on_threshold,
    and releases it at off_threshold or below."""

    model_config = _CLOSED

    type: Literal["trigger"]
    name: Label = None
    active: bool = True
    universe: _UniverseNumber = 0
    channels: TriggerChannelsBody
    pad_set_id: _Id | None = None
    pad_index: _PadIndex | None = None
    on_threshold: DmxValue = 128
    off_threshold: DmxValue = 96

    @model_validator(mode="after")
    def _off_is_below_on(self) -> Self:
        check_thresholds(self.on_threshold, self.off_threshold)
        return self


class ColorMappingBody(BaseModel):
    """Three channels (red, green, blue) that color a virtual, or every
    virtual of a set of pads."""

    model_config = _CLOSED

    type: Literal["color"]
    name: Label = None
    active: bool = True
    universe: _UniverseNumber = 0
    channels: ColorChannelsBody
    pad_set_id: _Id | None = None
    virtual_id: _Id | None = None


class FixtureMappingBody(BaseModel):
    """A virtual, or every virtual of a set of pads, as a wash light: a dimmer and
    red, green and blue channels."""

    model_config = _CLOSED

    type: Literal["fixture"]
    name: Label = None
    active: bool = True
    universe: _UniverseNumber = 0
    channels: FixtureChannelsBody
    pad_set_id: _Id | None = None
    virtual_id: _Id | None = None
    strobe_probability: _Probability = 1.0


MappingBody = Annotated[
    TriggerMappingBody | ColorMappingBody | FixtureMappingBody,
    Field(discriminator="type"),
    LOC_WITHOUT_MODEL,
]


class MappingChannelsUpdate(BaseModel):
    """Any of the channels that the mapping's type has."""

    model_config = _CLOSED

    button: Channel = Field(description="Of a trigger")
    dimmer: Channel = Field(description="Of a fixture")
    r: Channel = Field(description="Of a color or a fixture")
    g: Channel = Field(description="Of a color or a fixture")
    b: Channel = Field(description="Of a color or a fixture")


class MappingUpdate(BaseModel):
    """PATCH /integrations/{integration_id}/mappings/{mapping_id}: any of these
    that the mapping's type has. The type stays: PUT a mapping of another type in
    its place."""

    model_config = _CLOSED

    name: Label
    active: bool
    universe: _UniverseNumber
    channels: MappingChannelsUpdate
    pad_set_id: _Id | None
    virtual_id: _Id | None = Field(description="Of a color or a fixture")
    pad_index: _PadIndex | None = Field(description="Of a trigger")
    on_threshold: DmxValue = Field(description="Of a trigger")
    off_threshold: DmxValue = Field(description="Of a trigger")
    strobe_probability: _Probability = Field(description="Of a fixture")


# What an answer shows, without the bounds of a request: v1 stores what a
# request can't have (a longer name, a pad below 0), and LedFx uses it.


class TriggerChannels(BaseModel):
    """The channel of the desk's button."""

    model_config = _CLOSED

    button: int


class ColorChannels(BaseModel):
    """The channels of red, green and blue."""

    model_config = _CLOSED

    r: int
    g: int
    b: int


class FixtureChannels(BaseModel):
    """The channel of the dimmer, and of red, green and blue."""

    model_config = _CLOSED

    dimmer: int
    r: int
    g: int
    b: int


class _MappingView(BaseModel):
    model_config = _CLOSED

    name: str | None
    active: bool
    universe: int
    pad_set_id: str | None


class TriggerMappingView(_MappingView):
    type: Literal["trigger"]
    channels: TriggerChannels
    pad_index: int | None
    on_threshold: int
    off_threshold: int

    @model_validator(mode="after")
    def _off_is_below_on(self) -> Self:
        # No bound of a request: LedFx itself can't use a mapping that breaks it.
        check_thresholds(self.on_threshold, self.off_threshold)
        return self


class ColorMappingView(_MappingView):
    type: Literal["color"]
    channels: ColorChannels
    virtual_id: str | None


class FixtureMappingView(_MappingView):
    type: Literal["fixture"]
    channels: FixtureChannels
    virtual_id: str | None
    strobe_probability: float


class TriggerMapping(TriggerMappingView):
    """A mapping of type trigger, as POST takes it."""

    id: str


class ColorMapping(ColorMappingView):
    """A mapping of type color, as POST takes it."""

    id: str


class FixtureMapping(FixtureMappingView):
    """A mapping of type fixture, as POST takes it."""

    id: str


class UnusableMapping(BaseModel):
    """A stored mapping that LedFx can't use, as v1 stored it. It does
    nothing; PUT a usable one in its place, or delete it."""

    model_config = _CLOSED

    type: Literal["unusable"]
    id: str
    stored: dict[str, object] = Field(description="It can have a type of its own")
    errors: list[ProblemDetailError] = Field(
        description="Why LedFx can't use it, as a 422 says it. Each loc begins with "
        f"stored. At most the first {MAX_PROBLEM_ERRORS}."
    )


Mapping = Annotated[
    TriggerMapping | ColorMapping | FixtureMapping | UnusableMapping,
    Field(discriminator="type"),
]


MappingView = TriggerMappingView | ColorMappingView | FixtureMappingView


def mapping_view(settings: MappingSettings) -> MappingView:
    """The settings that LedFx reads of a stored mapping, as v2 shows them."""
    shown = settings.model_dump()
    shown["pad_set_id"] = shown.pop("venue_id")
    match settings:
        case TriggerSettings():
            channels = {"button": settings.channels[0]}
            return TriggerMappingView.model_validate({**shown, "channels": channels})
        case ColorSettings():
            r, g, b = settings.channels[:3]  # v1 stores more, which do nothing
            channels = {"r": r, "g": g, "b": b}
            return ColorMappingView.model_validate({**shown, "channels": channels})
        case _:
            return FixtureMappingView.model_validate(shown)


def stored_channels(channels: dict[str, int], mapping_type: str) -> object:
    """The named channels of a mapping, as v1 stores and shows them."""
    match mapping_type:
        case "trigger":
            return [channels["button"]]
        case "color":
            return [channels["r"], channels["g"], channels["b"]]
        case _:
            return channels


def shown_mapping(mapping: StoredMapping) -> Mapping:
    """What v2 shows of a stored mapping."""
    if mapping.refused is not None:
        errors = validation_errors(mapping.refused, prefix=("stored",))
        for error in errors:
            del error.loc[1:2]  # the type of the mapping, which is no place in it
        return UnusableMapping(
            type="unusable",
            id=mapping.id,
            stored={k: v for k, v in mapping.stored.items() if k != "id"},
            errors=errors[:MAX_PROBLEM_ERRORS],
        )
    assert mapping.settings is not None  # it was not refused
    match mapping_view(mapping.settings):
        case TriggerMappingView() as view:
            return TriggerMapping(id=mapping.id, **dict(view))
        case ColorMappingView() as view:
            return ColorMapping(id=mapping.id, **dict(view))
        case view:
            return FixtureMapping(id=mapping.id, **dict(view))


class Universe(BaseModel):
    """The DMX that LedFx heard last in one universe."""

    model_config = _CLOSED

    universe: int
    values: list[int] = Field(
        description="The channels that the sender sent, from channel 1",
        max_length=DMX_CHANNELS,
    )


class LiveDmx(BaseModel):
    """GET /integrations/{integration_id}/dmx."""

    model_config = _CLOSED

    universes: list[Universe] = Field(
        description="Each universe that LedFx has heard since the DMX input was "
        "switched on, by number"
    )

    @classmethod
    def of(cls, live: dict[str, list[int]]) -> Self:
        return cls(
            universes=[
                Universe(universe=int(universe), values=values)
                for universe, values in sorted(live.items(), key=lambda u: int(u[0]))
            ]
        )
