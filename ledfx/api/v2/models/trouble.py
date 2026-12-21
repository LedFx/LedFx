"""What v2 shows of a Trouble: for devices and integrations."""

from typing import Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from ledfx.trouble import Trouble as KnownTrouble


class Trouble(BaseModel):
    """Why something that LedFx connects to does not work, and since when."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    reason: str = Field(
        description="A sentence for people, in English. Show it as it is: the "
        "wording can change."
    )
    since: AwareDatetime = Field(
        description="When it stopped working, in UTC, by the clock of the machine "
        "LedFx runs on"
    )

    @classmethod
    def of(cls, trouble: KnownTrouble | None) -> Self | None:
        if trouble is None:
            return None
        return cls(reason=trouble.reason, since=trouble.since)
