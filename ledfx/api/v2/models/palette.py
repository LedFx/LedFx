"""v2 models of the palette: saved and built-in colours and gradients."""

import math
from typing import Annotated, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from ledfx.api.v2.models.names import Name
from ledfx.api.v2.models.virtuals import ColorStr
from ledfx.color import Gradient as ParsedGradient
from ledfx.color import parse_gradient
from ledfx.messages import BadValue, Message
from ledfx.palette import PaletteEntry

_CLOSED = ConfigDict(extra="forbid", frozen=True)


def drawable_gradient(value: str) -> str:
    """A gradient with colours, each at a position that is a number. A single
    colour works too."""
    parsed = parse_gradient(value)
    if isinstance(parsed, ParsedGradient):
        if not parsed.colors:
            raise BadValue(
                Message(
                    "gradient_without_colors", "A gradient needs at least one colour"
                )
            )
        if not all(math.isfinite(position) for _, position in parsed.colors):
            raise BadValue(
                Message(
                    "gradient_position_missing",
                    "Each colour of a gradient needs a position",
                )
            )
    return value


GradientStr = Annotated[
    str, Field(min_length=1, max_length=4096), AfterValidator(drawable_gradient)
]


class _Entry(BaseModel):
    model_config = _CLOSED

    id: str = Field(description="What the settings of an effect refer to.")
    name: str
    value: str
    builtin: bool = Field(description="Whether it comes with LedFx: it can't change.")

    @classmethod
    def of(cls, entry: PaletteEntry) -> Self:
        return cls(
            id=entry.id, name=entry.name, value=entry.value, builtin=entry.builtin
        )


class Color(_Entry):
    """A colour, as hex."""


class Gradient(_Entry):
    """A gradient, as CSS."""


class ColorCreate(BaseModel):
    """POST /colors."""

    model_config = _CLOSED

    name: Name
    value: ColorStr


class ColorUpdate(ColorCreate):
    """PATCH /colors/{color_id} (as Partial[ColorUpdate]): any of these."""


class GradientCreate(BaseModel):
    """POST /gradients."""

    model_config = _CLOSED

    name: Name
    value: GradientStr


class GradientUpdate(GradientCreate):
    """PATCH /gradients/{gradient_id} (as Partial[GradientUpdate]): any of
    these."""


class StoredEntry(BaseModel):
    """What a PATCH is applied to, without the bounds of a request: v1 and old
    configs have names that v2 refuses."""

    model_config = _CLOSED

    name: str
    value: str
