"""What a button or a fader of a phone, a lighting desk or a show program does: as people
set it up, and as config.json has it."""

from typing import Annotated, Literal, NamedTuple, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from ledfx.actions import Action
from ledfx.errors import Invalid
from ledfx.ids import IdKind, id_pattern
from ledfx.messages import BadValue, Message
from ledfx.osc_messages import MAX_NAME

_CLOSED = ConfigDict(extra="forbid", frozen=True)

_FaderValue = Annotated[float, Field(ge=-1e9, le=1e9)]


def _without_what_cannot_be_seen(message: str) -> str:
    """Such as a line break: LedFx doesn't read a message that has one."""
    return "".join(filter(str.isprintable, message)).strip()


MessageName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=MAX_NAME, pattern="^/"),
    AfterValidator(_without_what_cannot_be_seen),
]


class OscKey(NamedTuple):
    """Which button or fader it is, whatever it does."""

    message: str


class DmxKey(NamedTuple):
    """The same for one on a lighting desk."""

    universe: int
    channel: int
    protocol: str = "artnet"


ControlKey = OscKey | DmxKey
Press = Literal["press", "let_go"]

_RANGE = frozenset({"sends_at_bottom", "sends_at_top"})
_NO_RANGE = Message(
    "osc_fader_without_a_range",
    "A fader can't send the same number at its bottom and at its top",
)


class OscControl(BaseModel):
    """A button or a fader that sends an OSC message."""

    model_config = _CLOSED

    type: Literal["osc"]
    message: MessageName = Field(
        description="The address, and behind it the texts that come with it, each after "
        "a space: /1/push1, or /13.13.1.6.1 Flash"
    )
    sends_at_bottom: _FaderValue = Field(
        0.0,
        description="What a fader sends at its bottom. It can be more than at its top. "
        "Buttons don't use it",
    )
    sends_at_top: _FaderValue = Field(1.0, description="What a fader sends at its top")

    @model_validator(mode="after")
    def _has_a_range(self) -> Self:
        # With one of them, with_range_of finds out the other, and then checks.
        if (
            self.model_fields_set >= _RANGE
            and self.sends_at_bottom == self.sends_at_top
        ):
            raise BadValue(_NO_RANGE)
        return self

    @property
    def key(self) -> ControlKey:
        return OscKey(self.message)

    def is_down_at(self, value: float | None, before: bool) -> bool:
        """Whether a button is down that sends value. before: whether it was."""
        return value != 0

    def press_in(
        self, value: float | None, last: float | None, *, is_down: bool
    ) -> Press | None:
        """What a button does that sends value now, and sent last just before."""
        if value == 0:
            return "let_go" if value != last else None
        return "press" if value is None or not last else None

    def share_at(self, value: float) -> float:
        """How far up the fader is, 0 to 1."""
        way = self.sends_at_top - self.sends_at_bottom
        return min(1.0, max(0.0, (value - self.sends_at_bottom) / way))

    def with_range_of(self, known: "Control | None") -> Self:
        """This one, with both ends of its range: where it was given none, that of the
        same fader, if known. Raises Invalid when they are the same number."""
        values = self.model_dump()
        if isinstance(known, OscControl):
            values |= known.model_dump(include={*_RANGE - self.model_fields_set})
        if values["sends_at_bottom"] == values["sends_at_top"]:
            raise Invalid(_NO_RANGE, loc=("body", "control"))
        return type(self).model_validate(values)


# A button on a desk is pressed from here on,
_DOWN_FROM = 128
# and let go at this. Between them it stays as it is.
_UP_AT = 96


class DmxControl(BaseModel):
    """A button or a fader that is a channel of DMX."""

    model_config = _CLOSED

    type: Literal["dmx"]
    universe: int = Field(
        ge=0,
        le=32767,
        description="Its number, as a DMX input shows it. Some programs count from 1 "
        "what others count from 0",
    )
    channel: int = Field(ge=1, le=512)
    protocol: Literal["artnet"] = Field(
        "artnet", description="What it comes over. Each has universes of its own"
    )

    @property
    def key(self) -> ControlKey:
        return DmxKey(self.universe, self.channel, self.protocol)

    def is_down_at(self, value: float | None, before: bool) -> bool:
        """Whether a button is down that sends value. before: whether it was."""
        if value is None:
            return before
        return value >= _DOWN_FROM or (before and value > _UP_AT)

    def press_in(
        self, value: float | None, last: float | None, *, is_down: bool
    ) -> Press | None:
        """What a button does that sends value now. is_down: whether it was."""
        if is_down == self.is_down_at(value, is_down):
            return None
        return "let_go" if is_down else "press"

    def share_at(self, value: float) -> float:
        """How far up the fader is, 0 to 1."""
        return value / 255

    def with_range_of(self, known: "Control | None") -> Self:
        """It always goes from 0 to 255."""
        return self


Control = OscControl | DmxControl


class ControlMappingSettings(BaseModel):
    """What one button or fader does."""

    model_config = _CLOSED

    active: bool = True
    control: Control = Field(discriminator="type")
    action: Action = Field(discriminator="type")


class ControlMapping(ControlMappingSettings):
    """What one button or fader does, as LedFx stores it."""

    id: str = Field(pattern=id_pattern(IdKind.CONTROL_MAPPING))
