"""v2 models of buttons and faders outside LedFx, and what they do. Closed and bounded."""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field

from ledfx.actions import Action, Outcome, Result
from ledfx.api.v2.core.message import WHICH_SENTENCE, MessageKey, message_key
from ledfx.api.v2.core.problem import LOC_WITHOUT_MODEL
from ledfx.controls.finding import LooksLike
from ledfx.controls.finding import Used as UsedNow
from ledfx.controls.mappings import (
    Control,
    ControlMappingSettings,
    DmxControl,
    OscKey,
)
from ledfx.messages import Told

_CLOSED = ConfigDict(extra="forbid", frozen=True)


class ControlMappingBody(ControlMappingSettings):
    """POST and PATCH /control-mappings."""

    control: Annotated[Control, Field(discriminator="type"), LOC_WITHOUT_MODEL] = Field(
        description="The button or the fader: an OSC message, or a channel of DMX as "
        "from a lighting desk. What a fader sends over OSC at its bottom and top is the "
        "same for all its mappings: leave it out to keep it, and a change is one for all "
        "of them"
    )
    action: Annotated[Action, Field(discriminator="type"), LOC_WITHOUT_MODEL] = Field(
        description="What LedFx does. brightness and effect_slider are for a fader, and "
        "the others are for a button"
    )


class WhyNot(BaseModel):
    """Why something does not work."""

    model_config = _CLOSED

    reason: str = Field(description="A sentence for people, in English")
    message: MessageKey | None = Field(description=WHICH_SENTENCE.format("reason"))

    @classmethod
    def saying(cls, told: Told | None) -> Self | None:
        if told is None:
            return None
        return cls(reason=str(told), message=message_key(told))


class MappingDid(BaseModel):
    """What one mapping of a button or a fader did last."""

    model_config = _CLOSED

    control_mapping_id: str
    outcome: Outcome = Field(
        description="switched_off, when it is; nothing, when it did nothing yet, as "
        "with a button that was only let go; not_now, when it isn't for the effects that "
        "run now, another mapping of the same fader goes first, or its light keeps DMX off; "
        "done; or failed"
    )
    why: WhyNot | None = Field(
        description="Why it failed, or did nothing with the effects that run now"
    )

    @classmethod
    def of(cls, mapping_id: str, result: Result) -> Self:
        return cls(
            control_mapping_id=mapping_id,
            outcome=result.outcome,
            why=WhyNot.saying(result.why),
        )


class UsedOsc(BaseModel):
    """The button or the fader that sends an OSC message."""

    model_config = _CLOSED

    type: Literal["osc"]
    message: str


class UsedControl(BaseModel):
    """The button or the fader that somebody uses."""

    model_config = _CLOSED

    control: UsedOsc | DmxControl = Field(
        description="As a new control mapping takes it"
    )
    value: float | None = Field(
        description="What it sends now. Null when that is no number"
    )
    lowest: float | None = Field(description="The lowest that it sent")
    highest: float | None = Field(description="The highest that it sent")
    looks_like: LooksLike = Field(
        description="What it is, going by what it sent until now: a button sends two "
        "numbers, or one, or none"
    )

    @classmethod
    def of(cls, used: UsedNow) -> Self:
        key = used.key
        control = (
            UsedOsc(type="osc", message=key.message)
            if isinstance(key, OscKey)
            else DmxControl(type="dmx", universe=key.universe, channel=key.channel)
        )
        return cls(
            control=control,
            value=used.value,
            lowest=used.lowest,
            highest=used.highest,
            looks_like=used.looks_like,
        )
