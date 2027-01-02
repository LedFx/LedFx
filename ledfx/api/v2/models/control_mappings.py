"""v2 models of buttons and faders outside LedFx, and what they do. Closed and bounded."""

from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field

from ledfx.actions import Action, Outcome, Result
from ledfx.api.v2.core.message import WHICH_SENTENCE, MessageKey, message_key
from ledfx.api.v2.core.partial import SentWhole
from ledfx.api.v2.core.problem import LOC_WITHOUT_MODEL
from ledfx.controls.mappings import ControlMappingSettings, OscControl
from ledfx.messages import Told

_CLOSED = ConfigDict(extra="forbid", frozen=True)


class ControlMappingBody(ControlMappingSettings):
    """POST and PATCH /control-mappings."""

    control: Annotated[OscControl, SentWhole()] = Field(
        description="The button or the fader. What a fader sends at its bottom and top "
        "is the same for all its mappings: leave it out to keep it, and a change is one "
        "for all of them"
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
        "run now, or another mapping of the same fader goes first; done; or failed"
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
