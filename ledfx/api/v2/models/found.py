"""What LedFx found on the network, as v2 lists it."""

from typing import Self

from pydantic import BaseModel, ConfigDict, Field

from ledfx.api.v2.core.message import WHICH_SENTENCE, MessageKey, message_key
from ledfx.found import FoundDevice, FoundList, ListState


class FoundDevices(BaseModel):
    """What LedFx found, and whether it looks."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    state: ListState = Field(
        description="listening: LedFx hears what announces itself, and searches "
        "every ten minutes. starting: the first search comes some seconds after "
        "LedFx's start. off: the setting find_devices is off. offline: LedFx runs "
        "with --offline. failed: it can't look; reason says why, and it tries again"
    )
    reason: str | None = Field(
        description="Why it is so, or what keeps LedFx from finding anything or "
        "some kinds of devices, for people to read. Null when all is well"
    )
    message: MessageKey | None = Field(description=WHICH_SENTENCE.format("reason"))
    searching: bool = Field(description="Whether one of LedFx's own searches runs now")
    items: list[FoundDevice] = Field(description="By name")

    @classmethod
    def of(cls, found: FoundList) -> Self:
        state = found.state()
        return cls(
            state=state.state,
            reason=None if state.reason is None else str(state.reason),
            message=message_key(state.reason),
            searching=state.searching,
            items=found.items(),
        )


class FoundDeviceUpdate(BaseModel):
    """PATCH /found-devices/{key}."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    ignored: bool = Field(
        description="True: nobody wants to be offered it. It stays in the list, "
        "also after a restart, for people to bring it back with false"
    )
