"""A job: work that goes on after the request that started it."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Literal, Self, get_args, get_type_hints

from pydantic import Field

from ledfx.api.v2.core.message import WHICH_SENTENCE, MessageKey, message_key
from ledfx.api.v2.core.problem import Problem
from ledfx.configuration.fields import JobId
from ledfx.launchpad_discovery import FoundLaunchpad
from ledfx.lifx_discovery import FoundLIFX
from ledfx.mqtt_discovery import FoundBroker, FoundHomeAssistant
from ledfx.music_assistant_discovery import FoundMusicAssistant
from ledfx.pairing import Paired
from ledfx.pairing import WaitingFor as KnownStep
from ledfx.self_update import InstallStep, StartedInstall
from ledfx.sendspin.discovery import FoundSendspinServer
from ledfx.wled_audio_reactive import WledSetUp
from ledfx.wled_discovery import FoundWLED

JobKind = Literal[
    "discover-wled",
    "discover-lifx",
    "discover-launchpad",
    "discover-sendspin",
    "discover-mqtt",
    "discover-music-assistant",
    "refresh-audio-devices",
    "pair",
    "set-up-wled",
    "install-update",
]
JobStatus = Literal["running", "succeeded", "failed", "cancelled"]

FoundDevice = Annotated[
    FoundWLED | FoundLIFX | FoundLaunchpad,
    Field(discriminator="type"),
]
FoundForMQTT = Annotated[FoundBroker | FoundHomeAssistant, Field(discriminator="found")]
# What the search of a job has found: devices, Sendspin servers, MQTT brokers and
# Home Assistants, or Music Assistant servers.
Found = (
    Sequence[FoundDevice]
    | Sequence[FoundSendspinServer]
    | Sequence[FoundForMQTT]
    | Sequence[FoundMusicAssistant]
)


def discoverable_types() -> frozenset[str]:
    """The device types that a search finds: the type of each FoundDevice."""
    found_classes = get_args(get_args(FoundDevice)[0])
    return frozenset(
        type_id
        for found_class in found_classes
        for type_id in get_args(get_type_hints(found_class)["type"])
    )


@dataclass(frozen=True)
class WaitingFor:
    """What somebody has to do before the work goes on."""

    waiting_for: Literal["button"]
    what_to_do: str
    message: Annotated[
        MessageKey | None, Field(description=WHICH_SENTENCE.format("what_to_do"))
    ]

    @classmethod
    def of(cls, step: KnownStep) -> Self:
        return cls(step.waiting_for, str(step.what_to_do), message_key(step.what_to_do))


# A dataclass, not a model: a running job's result is the list its work appends
# to, and a model would copy it.
@dataclass
class Job:
    """Work that goes on after the request that started it. result holds what
    a search has found so far, or what a pairing that has succeeded paired with:
    hub_id for a Hue bridge, device_id for a device. Or what setting up a WLED has
    changed. Or from which version to which an update goes, once LedFx has handed it
    over. progress says what somebody has to do before the job goes on, or how far an
    update is, or is null. can_cancel says whether POST /jobs/{job_id}/cancel can end it before
    its time, which can change while it runs. problem says why a failed job failed."""

    id: JobId
    kind: JobKind
    status: JobStatus
    can_cancel: bool
    result: Found | Paired | WledSetUp | StartedInstall | None
    problem: Problem | None
    progress: WaitingFor | InstallStep | None = None
