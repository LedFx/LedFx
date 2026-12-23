"""v2 pad sets models: closed and bounded. v1 and the config call a set of pads a
venue.

As in models/virtuals.py, a stored value that breaks a v2 bound is shown as
it is: what a response holds has no request bounds.
"""

from collections.abc import Mapping
from typing import Annotated, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)

from ledfx.api.v2.models.ids import ListedVirtualIdParam
from ledfx.api.v2.models.names import Name
from ledfx.api.v2.models.palette import drawable_gradient
from ledfx.api.v2.models.virtuals import MAX_TARGETS, ColorStr
from ledfx.color import RGB, parse_gradient
from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import VENUE_GRID_MAX
from ledfx.configuration.models import Venue as StoredVenue
from ledfx.configuration.models import VenueColorPads as StoredColorPads
from ledfx.configuration.models import VenuePad as StoredPad
from ledfx.messages import BadValue, Message
from ledfx.venues import pad_shows
from ledfx.virtuals import PadNotShown

_CLOSED = ConfigDict(extra="forbid", frozen=True)


def _is_color(color_or_gradient: str) -> bool:
    return isinstance(parse_gradient(color_or_gradient), RGB)


def _validate_gradient(value: str) -> str:
    drawable_gradient(value)
    if _is_color(value):
        raise BadValue(
            Message("gradient_is_a_color", "This is a colour: send it as color")
        )
    return value


GridSide = Annotated[int, Field(ge=1, le=VENUE_GRID_MAX)]
PadIndex = Annotated[
    int, Field(ge=0, lt=VENUE_GRID_MAX**2, description="Counted from 0, row by row")
]
PadSetVirtualIds = Annotated[list[ListedVirtualIdParam], Field(max_length=MAX_TARGETS)]
Move = Annotated[
    bool,
    Field(
        description="Take the virtuals in virtual_ids that are in another set "
        "of pads out of it. Without it, such a virtual is a 409"
    ),
]
GradientStr = Annotated[
    str, Field(min_length=1, max_length=4096), AfterValidator(_validate_gradient)
]


class Pad(BaseModel):
    """What a pad gives the lights: a colour or a gradient."""

    model_config = _CLOSED

    color: str | None = None
    gradient: str | None = None

    @classmethod
    def of(cls, pad: StoredPad) -> Self:
        shown = pad_shows(pad)
        if _is_color(shown):
            return cls.model_construct(color=shown, gradient=None)
        return cls.model_construct(color=None, gradient=shown)


class PadPut(BaseModel):
    """A pad: a colour or a gradient, not both."""

    model_config = _CLOSED

    color: ColorStr | None = None
    gradient: GradientStr | None = None

    @model_validator(mode="after")
    def _one_of_them(self) -> Self:
        if (self.color is None) == (self.gradient is None):
            raise BadValue(
                Message(
                    "pad_not_one_color", "A pad needs a color or a gradient, not both"
                )
            )
        return self

    def stored(self) -> StoredPad:
        """This as LedFx stores it, and v1 shows it."""
        return StoredPad(color=self.color, gradient=self.gradient)


class PadChange(PadPut):
    """One pad of the grid, and what it is to give the lights."""

    pad_index: PadIndex


ChangedPads = Annotated[
    list[PadChange],
    Field(
        max_length=VENUE_GRID_MAX**2,
        description="Only these pads change, and all others stay, also those that "
        "another client has just changed. Not together with grid",
    ),
]


class PadGrid(BaseModel):
    """The grid of pads, row by row."""

    model_config = _CLOSED

    rows: int
    columns: int
    pads: list[Pad]

    @classmethod
    def of(cls, color_pads: StoredColorPads) -> Self:
        return cls.model_construct(
            rows=color_pads.rows,
            columns=color_pads.cols,
            pads=[Pad.of(pad) for pad in color_pads.pads],
        )


class PadGridPut(BaseModel):
    """The grid of pads, row by row: exactly rows x columns of them."""

    model_config = _CLOSED

    rows: GridSide
    columns: GridSide
    pads: Annotated[list[PadPut], Field(max_length=VENUE_GRID_MAX**2)]

    def stored(self) -> StoredColorPads:
        """These as LedFx stores them, and v1 shows them."""
        return StoredColorPads(
            rows=self.rows,
            cols=self.columns,
            pads=[pad.stored() for pad in self.pads],
        )


class PadSetCreate(BaseModel):
    """POST /pad-sets."""

    model_config = _CLOSED

    name: Name
    rows: GridSide = 4
    columns: GridSide = 4
    virtual_ids: PadSetVirtualIds = []
    move: Move = False


class PadSetUpdate(BaseModel):
    """PATCH /pad-sets/{pad_set_id} (as Partial[PadSetUpdate]): any of these."""

    model_config = _CLOSED

    name: Name
    virtual_ids: PadSetVirtualIds
    move: Move
    grid: PadGridPut
    changed_pads: ChangedPads
    dmx_paused: bool


class PadSetUpdateView(BaseModel):
    """What a PATCH is applied to, and checked against for what it does not
    change: PadSetUpdate without the request bounds. A set has no move and no
    changed_pads: they are off and empty unless the request has them."""

    model_config = _CLOSED

    name: str
    virtual_ids: list[str]
    move: bool
    grid: PadGrid
    changed_pads: list[PadChange]
    dmx_paused: bool

    @classmethod
    def of(cls, stored: StoredVenue) -> Self:
        return cls.model_construct(
            name=stored.name,
            virtual_ids=list(stored.virtual_ids),
            move=False,
            grid=PadGrid.of(stored.color_pads),
            changed_pads=[],
            dmx_paused=stored.paused,
        )


class PadNotShownOn(BaseModel):
    """A light that doesn't show the pad that is on."""

    model_config = _CLOSED

    virtual_id: str
    reason: PadNotShown = Field(
        description="switched_off: it has an effect that doesn't run. pixels_in_use: "
        "another light runs on its pixels, or on a device that can't show both. "
        "no_pixels: it has none, or their devices are gone. silence: the silence "
        "scene keeps the lights dark until the sound is back. draft: it shows a "
        "draft of an effect. dmx_color: a DMX mapping sets its colour. "
        "dmx_paused: DMX pressed the pad, and is held off this light."
    )


class PadSet(BaseModel):
    """A named set of colour pads, and the virtuals that they all recolour. A
    virtual is in one set at most."""

    model_config = _CLOSED

    id: str
    name: str
    virtual_ids: list[str]
    grid: PadGrid
    active_pad_index: int | None = Field(
        description="The index of the pad that is on: the one pressed last, "
        "until it is released. Null when none is."
    )
    pad_not_shown_on: list[PadNotShownOn] = Field(
        description="The set's virtuals that don't show the pad that is on. Empty "
        "when no pad is. What holds for all lights, as when they are off or LedFx is "
        "paused, isn't named here."
    )
    dmx_mapped: bool = Field(
        description="Whether a DMX input controls the set or one of its virtuals"
    )
    dmx_paused: bool = Field(
        description="Whether the DMX input is kept off the set's virtuals"
    )

    @classmethod
    def of(
        cls,
        pad_set_id: str,
        stored: StoredVenue,
        *,
        active_pad_index: int | None,
        pad_not_shown_on: Mapping[VirtualId, PadNotShown],
        dmx_mapped: bool,
    ) -> Self:
        return cls.model_construct(
            id=pad_set_id,
            name=stored.name,
            virtual_ids=list(stored.virtual_ids),
            grid=PadGrid.of(stored.color_pads),
            active_pad_index=active_pad_index,
            pad_not_shown_on=[
                PadNotShownOn.model_construct(virtual_id=virtual_id, reason=reason)
                for virtual_id, reason in pad_not_shown_on.items()
            ],
            dmx_mapped=dmx_mapped,
            dmx_paused=stored.paused,
        )


class ActivePadPut(BaseModel):
    """PUT /pad-sets/{pad_set_id}/active-pad: press a pad."""

    model_config = _CLOSED

    pad_index: PadIndex
