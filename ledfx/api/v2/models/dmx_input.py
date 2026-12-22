"""v2 models of a DMX input: its mappings, and the DMX it hears. Closed and
bounded."""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from ledfx.api.v2.core.problem import (
    MAX_PROBLEM_ERRORS,
    ProblemDetailError,
    validation_errors,
)
from ledfx.configuration.models import VENUE_GRID_MAX
from ledfx.integrations.dmx_input import (
    DMX_CHANNELS,
    Channel,
    ColorSettings,
    FixtureChannels,
    FixtureSettings,
    StoredMapping,
    TriggerSettings,
)

_CLOSED = ConfigDict(extra="forbid", frozen=True)

_Name = Annotated[str, StringConstraints(max_length=128)]
_Id = Annotated[str, StringConstraints(min_length=1, max_length=128)]
_Channels = Annotated[list[Channel], Field(max_length=DMX_CHANNELS)]


class TriggerMappingBody(TriggerSettings):
    """A channel that presses a venue's colour pad when it reaches on_threshold,
    and releases it at off_threshold or below. Only the first of channels counts."""

    model_config = _CLOSED

    name: _Name | None = None
    channels: _Channels = Field([1], min_length=1)
    venue_id: _Id | None = None
    pad_index: int | None = Field(None, ge=0, le=VENUE_GRID_MAX * VENUE_GRID_MAX - 1)


class ColorMappingBody(ColorSettings):
    """Three channels (red, green, blue) that colour a virtual, or every
    virtual of a venue."""

    model_config = _CLOSED

    name: _Name | None = None
    channels: _Channels = Field([1, 2, 3], min_length=3)
    venue_id: _Id | None = None
    virtual_id: _Id | None = None


class FixtureChannelsBody(FixtureChannels):
    """The channel of the dimmer, and of red, green and blue."""

    model_config = _CLOSED


class FixtureMappingBody(BaseModel):
    """A virtual, or every virtual of a venue, as a wash light: a dimmer and
    red, green and blue channels. FixtureSettings, closed: its channels are
    an object of their own."""

    model_config = _CLOSED

    type: Literal["fixture"]
    name: _Name | None = None
    active: bool = True
    universe: int = Field(0, ge=0, le=0x7FFF)
    channels: FixtureChannelsBody = FixtureChannelsBody()
    venue_id: _Id | None = None
    virtual_id: _Id | None = None
    strobe_probability: float = Field(1.0, ge=0.0, le=1.0)


MappingBody = Annotated[
    TriggerMappingBody | ColorMappingBody | FixtureMappingBody,
    Field(discriminator="type"),
]


# The answers are the settings as stored, closed, without the bounds of a
# body: v1 stores what a body refuses (a longer name, a pad below 0, more
# channels), and LedFx uses it, so such a mapping is shown as it is and still
# is of its declared type.


class TriggerMapping(TriggerSettings):
    model_config = _CLOSED

    id: str


class ColorMapping(ColorSettings):
    model_config = _CLOSED

    id: str


class FixtureMapping(FixtureSettings):
    model_config = _CLOSED

    id: str


class UnusableMapping(BaseModel):
    """A stored mapping that LedFx can't use, as v1 stored it. It does
    nothing; PUT a usable one in its place, or delete it."""

    model_config = _CLOSED

    id: str
    stored: dict[str, object]
    usable: Literal[False] = False
    errors: list[ProblemDetailError] = Field(
        description="Why LedFx can't use it, as a 422 says it. Each loc begins with "
        f"stored. At most the first {MAX_PROBLEM_ERRORS}."
    )


_USABLE: dict[str, type[TriggerMapping | ColorMapping | FixtureMapping]] = {
    "trigger": TriggerMapping,
    "color": ColorMapping,
    "fixture": FixtureMapping,
}

Mapping = (
    Annotated[
        TriggerMapping | ColorMapping | FixtureMapping, Field(discriminator="type")
    ]
    | UnusableMapping
)


def shown_mapping(mapping: StoredMapping) -> Mapping:
    """What v2 shows of a stored mapping."""
    if mapping.refused is not None:
        return UnusableMapping(
            id=mapping.id,
            stored={k: v for k, v in mapping.stored.items() if k != "id"},
            errors=validation_errors(mapping.refused, prefix=("stored",))[
                :MAX_PROBLEM_ERRORS
            ],
        )
    assert mapping.settings is not None  # it was not refused
    model = _USABLE[mapping.settings.type]
    return model.model_construct(id=mapping.id, **dict(mapping.settings))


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
