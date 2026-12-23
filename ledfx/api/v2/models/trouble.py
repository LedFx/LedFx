"""What v2 shows of a Trouble: for devices and integrations."""

from typing import Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from ledfx.api.v2.core.message import WHICH_SENTENCE, MessageKey, message_key
from ledfx.trouble import Trouble as KnownTrouble
from ledfx.trouble import TroubleCode


class Trouble(BaseModel):
    """Why something that LedFx connects to does not work, and since when."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: TroubleCode | None = Field(
        description="What kind of trouble it is. An integration always has one. For "
        "a device it is hub or null"
    )
    reason: str = Field(
        description="A sentence for people, in English. Show it as it is: the "
        "wording can change."
    )
    message: MessageKey | None = Field(description=WHICH_SENTENCE.format("reason"))
    since: AwareDatetime = Field(
        description="When it stopped working, in UTC, by the clock of the machine "
        "LedFx runs on"
    )

    @classmethod
    def of(cls, trouble: KnownTrouble | None) -> Self | None:
        if trouble is None:
            return None
        return cls(
            code=trouble.code,
            reason=trouble.reason,
            message=message_key(trouble.told),
            since=trouble.since,
        )
