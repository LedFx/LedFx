"""v2 models of what OSC control hears. Closed and bounded."""

from typing import Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from ledfx.actions import Outcome
from ledfx.api.v2.models.control_mappings import MappingDid, WhyNot
from ledfx.integrations.osc_control import HeardMessage, OscLive, PortState
from ledfx.osc_connections import MAX_A_SECOND

_CLOSED = ConfigDict(extra="forbid", frozen=True)


class OscPort(BaseModel):
    """Whether LedFx listens on the port, over UDP or TCP."""

    model_config = _CLOSED

    listens: bool
    why_not: WhyNot | None = Field(
        description="Null when it listens, and while the integration is off"
    )

    @classmethod
    def of(cls, state: PortState) -> Self:
        return cls(listens=state.listens, why_not=WhyNot.saying(state.why_not))


class OscHeardMessage(BaseModel):
    """A message, and what it did."""

    model_config = _CLOSED

    message: str = Field(description="As the control of a mapping names it")
    value: float | None = Field(
        description="The last number in it, the newest time. Null when it has none"
    )
    times: int = Field(description="How often it came since LedFx listens")
    last_heard_at: AwareDatetime = Field(
        description="In UTC, by the clock of the machine LedFx runs on"
    )
    outcome: Outcome = Field(
        description="What came of it: not_set_up, when no mapping has it, or as in "
        "mappings. Of several, it is the first of done, failed, not_now, nothing and "
        "switched_off"
    )
    why: WhyNot | None = Field(description="Why it failed")
    mappings: list[MappingDid] = Field(
        description="What each mapping with this message did last"
    )

    @classmethod
    def of(cls, heard: HeardMessage) -> Self:
        return cls(
            message=heard.name,
            value=heard.value,
            times=heard.times,
            last_heard_at=heard.at,
            outcome=heard.did.result.outcome,
            why=WhyNot.saying(heard.did.result.why),
            mappings=[MappingDid.of(*one) for one in heard.did.by_mapping],
        )


class LiveOsc(BaseModel):
    """GET /integrations/{integration_id}/osc."""

    model_config = _CLOSED

    udp: OscPort
    tcp: OscPort
    messages: list[OscHeardMessage] = Field(
        description="Those that came last, newest first, each once"
    )
    unreadable: int = Field(
        description="How much came that was no OSC, or over a limit"
    )
    left_out: int = Field(
        description=f"How often more than {MAX_A_SECOND} messages a second came, where "
        "a large one counts as several: the packets over UDP that LedFx left out, and "
        "the TCP connections that it closed as they went on with it"
    )
    tcp_without_frames: bool = Field(
        description="Whether a program sent OSC over TCP without saying where a message "
        "ends, so that LedFx can't read it. It needs frames as in OSC 1.0 (the length "
        "first) or OSC 1.1 (SLIP)"
    )

    @classmethod
    def of(cls, live: OscLive) -> Self:
        return cls(
            udp=OscPort.of(live.udp),
            tcp=OscPort.of(live.tcp),
            messages=[OscHeardMessage.of(message) for message in live.messages],
            unreadable=live.unreadable,
            left_out=live.left_out,
            tcp_without_frames=live.tcp_without_frames,
        )
