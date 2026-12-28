"""v2 devices models: closed and bounded.

A device is one of Device_<type>, built per registered type, so a client that
looks at type knows the settings in config. One that LedFx could not load is a
DeviceNotLoaded.
"""

from collections.abc import Sequence
from functools import partial
from typing import TYPE_CHECKING, Annotated, Literal, Self

from icmplib import Host as PingResult
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ledfx.api.v2.core.message import WHICH_SENTENCE, MessageKey, message_key
from ledfx.api.v2.models.ids import HubIdParam
from ledfx.api.v2.models.plugins import (
    DeviceConfigBody,
    Lazy,
    PluginNotLoaded,
    TypeId,
    loaded_models,
    loaded_or_not,
    secrets_set,
    shown_config,
    shown_name,
)
from ledfx.api.v2.models.trouble import Trouble
from ledfx.api.v2.models.virtuals import (
    MAX_SEGMENTS,
    ColorStr,
    Pixel,
    ToolSeconds,
    start_after_end,
)
from ledfx.beat import frames_drawn
from ledfx.configuration.models import DeviceEntry
from ledfx.messages import Told
from ledfx.trouble import Contact
from ledfx.trouble import Trouble as KnownTrouble

if TYPE_CHECKING:
    from ledfx.devices import Device as DeviceObject
    from ledfx.virtuals import Virtual

_CLOSED = ConfigDict(extra="forbid", frozen=True)
# As in models/virtuals.py: built on first use, after the plugins have loaded.
_LAZY = ConfigDict(extra="forbid", frozen=True, defer_build=True)

MAC_ADDRESS = (
    "Its MAC address, as aa:bb:cc:dd:ee:ff in lower case. Another program can tell by "
    "it that it has the same light. A WLED tells LedFx that of its Wi-Fi, also when it "
    "is on a cable. Null while LedFx doesn't know it, as before it first reached the "
    "device at its address, and for a type that LedFx can't be sure of: at present all "
    "but WLED."
)


class DeviceCreate(BaseModel):
    """POST /devices. LedFx makes the id."""

    model_config = _LAZY

    type: TypeId
    hub_id: HubIdParam | None = Field(
        None,
        description="The bridge or server that the device is behind, for a type with "
        "a hub_type in its schema. Null for any other",
    )
    config: DeviceConfigBody


class DeviceUpdate(BaseModel):
    """PATCH /devices/{device_id}: change some of its settings."""

    model_config = _LAZY

    config: DeviceConfigBody


class DeviceBase(BaseModel):
    """What every loaded device has, besides its type and its config."""

    model_config = _CLOSED

    id: str
    name: str
    available: Literal[True] = Field(
        description="False for one that LedFx could not load (DeviceNotLoaded)"
    )
    hub_id: str | None = Field(
        description="The bridge or server that it is behind, which has its address. "
        "Null for one that LedFx reaches by itself"
    )
    online: bool = Field(
        description="False when LedFx last failed to reach the device, or the bridge "
        "or server that it is behind. LedFx "
        "only tries while something uses the device, so on an unused one true "
        "means that nothing is known to be wrong. contact says whether it answered."
    )
    contact: Contact = Field(
        description="Whether the device, or the bridge or server that it is behind, "
        "answered when LedFx last asked it something: when LedFx started or the "
        "device was added, when something began to use it, and for a WLED also "
        "while it is used. A ping, and what LedFx asks while a light streams or when "
        "it lets go, don't count. It can be old. unknown: "
        "LedFx has not asked at this address, or can't tell. Some types are only "
        "asked once something uses them, and with most that take plain UDP, such as "
        "Art-Net, DDP and E1.31, nothing ever answers."
    )
    trouble: Trouble | None = Field(
        description="Why the device is offline, and since when. Null exactly "
        "when online is true. With the code hub, trouble in GET /hubs/{hub_id} says "
        "why. It may be old: a device keeps its last trouble "
        "while nothing uses it, and since shows how old it is."
    )
    address: str | None = Field(
        description="Where the device is, for people to read: an IP address or "
        "host name, a serial port, or the universes it listens to. Null when "
        "there is nothing to tell."
    )
    mac_address: str | None = Field(description=MAC_ADDRESS)
    pixel_count: int | None = Field(
        description="Null while LedFx has yet to read it from the device"
    )
    rows: int | None = Field(
        description="The rows of the grid the device's LEDs form, as the device "
        "reports it: a WLED set up as a matrix, a LIFX tile, a Twinkly curtain. "
        "Null when it reports none, or LedFx has yet to read it. The rows of "
        "its own virtual are the user's choice, and can differ."
    )
    columns: int | None = Field(
        description="The columns of that grid. Null exactly when rows is."
    )
    frame_rate: int = Field(
        description="How many frames a second it gets at most: its refresh_rate, or "
        "fewer if the light says that it can't show so many. A virtual on several "
        "devices is drawn at the lowest of theirs."
    )
    virtual_ids: list[str] = Field(description="The virtuals with pixels on the device")
    active_virtual_ids: list[str] = Field(
        description="The active virtuals on the device"
    )
    own_virtual_id: str | None = Field(
        description="The id of the virtual that LedFx made for the whole device"
    )
    secrets_set: list[str] = Field(
        description="The names of the secret settings that have a value. config "
        "never has a secret: to change one, send it; to clear it, send null."
    )


class DeviceNotLoaded(PluginNotLoaded):
    """A stored device that LedFx could not load: its type is not there any
    more, its settings are unusable, or the bridge or server that it is behind is
    gone. LedFx can't tell which of its settings are secret, so it shows none. It
    can only be shown and deleted."""

    hub_id: str | None = Field(
        description="The bridge or server that it is behind, which can be gone, or null"
    )
    mac_address: str | None = Field(description=MAC_ADDRESS)
    reason: str = Field(description="Why LedFx could not load it, for people")
    message: MessageKey | None = Field(description=WHICH_SENTENCE.format("reason"))

    @classmethod
    def because(
        cls, entry: DeviceEntry, reason: Told, *, mac_address: str | None
    ) -> Self:
        return cls(
            id=entry.id,
            name=shown_name(entry),
            type=entry.type,
            available=False,
            hub_id=entry.hub_id,
            mac_address=mac_address,
            reason=str(reason),
            message=message_key(reason),
        )


if TYPE_CHECKING:
    Device = BaseModel
else:
    Device = Annotated[
        object, Lazy(partial(loaded_or_not, "device", DeviceBase, DeviceNotLoaded))
    ]


def shown_device(
    device: "DeviceObject",
    virtuals: "Sequence[Virtual]",
    own_virtual: "Virtual | None",
    *,
    hub_id: str | None,
    trouble: KnownTrouble | None,
) -> Device:
    matrix = device.matrix_shape
    return loaded_models("device", DeviceBase)[device.type].model_construct(
        id=device.id,
        name=device.name,
        available=True,
        type=device.type,
        hub_id=hub_id,
        config=shown_config("device", device.type, device.config.as_dict(mode="json")),
        online=trouble is None,
        contact=device.contact,
        trouble=Trouble.of(trouble),
        address=device.address,
        mac_address=device.mac_address,
        pixel_count=device.known_pixel_count,
        rows=matrix.rows if matrix is not None else None,
        columns=matrix.columns if matrix is not None else None,
        frame_rate=frames_drawn(device.max_refresh_rate),
        virtual_ids=[virtual.id for virtual in virtuals],
        active_virtual_ids=[virtual.id for virtual in virtuals if virtual.active],
        own_virtual_id=own_virtual.id if own_virtual is not None else None,
        secrets_set=secrets_set("device", device.type, device.config),
    )


class Ping(BaseModel):
    """How a device answered a few pings. The times are null when it answered
    none."""

    model_config = _CLOSED

    packets_sent: int
    packets_received: int
    min_ms: float | None
    avg_ms: float | None
    max_ms: float | None

    @classmethod
    def of(cls, result: PingResult) -> Self:
        answered = result.is_alive
        return cls(
            packets_sent=result.packets_sent,
            packets_received=result.packets_received,
            min_ms=result.min_rtt if answered else None,
            avg_ms=result.avg_rtt if answered else None,
            max_ms=result.max_rtt if answered else None,
        )


class DevicePatternPart(BaseModel):
    """The device's pixels start..end (inclusive) in one color."""

    model_config = _CLOSED

    start: Pixel
    end: Pixel
    color: ColorStr

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.start > self.end:
            raise start_after_end("DevicePatternPart", self.start)
        return self


class DevicePattern(BaseModel):
    """PUT /devices/{device_id}/test-pattern: what the device shows for
    duration_s seconds. A later part covers an earlier one, and the rest is
    black."""

    model_config = _CLOSED

    parts: Annotated[list[DevicePatternPart], Field(max_length=MAX_SEGMENTS)]
    duration_s: ToolSeconds = 60
