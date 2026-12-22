"""v2 devices models: closed and bounded.

A device is one of Device_<type>, built per registered type, so a client that
looks at type knows the settings in config. One that LedFx could not load is a
DeviceNotLoaded.
"""

from collections.abc import Sequence
from functools import partial
from typing import TYPE_CHECKING, Annotated, Self

from icmplib import Host as PingResult
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ledfx.api.v2.models.plugins import (
    DeviceConfigBody,
    Lazy,
    PluginNotLoaded,
    TypeId,
    loaded_models,
    loaded_or_not,
    secrets_set,
    shown_config,
)
from ledfx.api.v2.models.trouble import Trouble
from ledfx.api.v2.models.virtuals import (
    MAX_SEGMENTS,
    ColorStr,
    Pixel,
    ToolSeconds,
    start_after_end,
)
from ledfx.virtuals import DeviceRemoval as PlannedRemoval

if TYPE_CHECKING:
    from ledfx.devices import Device as DeviceObject
    from ledfx.virtuals import Virtual

_CLOSED = ConfigDict(extra="forbid", frozen=True)
# As in models/virtuals.py: built on first use, after the plugins have loaded.
_LAZY = ConfigDict(extra="forbid", frozen=True, defer_build=True)


class DeviceCreate(BaseModel):
    """POST /devices. LedFx makes the id."""

    model_config = _LAZY

    type: TypeId
    config: DeviceConfigBody


class DeviceUpdate(BaseModel):
    """PATCH /devices/{device_id}: change some of its settings."""

    model_config = _LAZY

    config: DeviceConfigBody


class _LoadedDevice(BaseModel):
    """What every loaded device has, besides its type and its config."""

    model_config = _CLOSED

    id: str
    name: str
    online: bool = Field(
        description="False when LedFx last failed to reach the device. LedFx "
        "only tries while something uses the device, so on an unused one true "
        "means that nothing is known to be wrong."
    )
    trouble: Trouble | None = Field(
        description="Why the device is offline, and since when. Null exactly "
        "when online is true. It may be old: a device keeps its last trouble "
        "while nothing uses it, and since shows how old it is."
    )
    address: str | None = Field(
        description="Where the device is, for people to read: an IP address or "
        "host name, a serial port, or the universes it listens to. Null when "
        "there is nothing to tell."
    )
    pixel_count: int | None = Field(
        description="Null while LedFx has yet to read it from the device"
    )
    rows: int | None = Field(
        description="The rows of the grid the device's LEDs form, as the device "
        "reports it: a WLED set up as a matrix, a LIFX tile, Twinkly Squares. "
        "Null when it reports none, or LedFx has yet to read it. The rows of "
        "its own virtual are the user's choice, and can differ."
    )
    columns: int | None = Field(
        description="The columns of that grid. Null exactly when rows is."
    )
    virtuals: list[str] = Field(
        description="The ids of the virtuals with pixels on the device"
    )
    active_virtuals: list[str] = Field(
        description="The ids of the active virtuals on the device"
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
    more, or its settings are unusable. LedFx can't tell which of its settings
    are secret, so it shows none. It can only be shown and deleted."""


if TYPE_CHECKING:
    Device = BaseModel
else:
    Device = Annotated[
        object, Lazy(partial(loaded_or_not, "device", _LoadedDevice, DeviceNotLoaded))
    ]


def shown_device(
    device: "DeviceObject",
    virtuals: "Sequence[Virtual]",
    own_virtual: "Virtual | None",
) -> Device:
    # Read once: another thread can take the device offline meanwhile.
    trouble = device.trouble
    matrix = device.matrix_shape
    return loaded_models("device", _LoadedDevice)[device.type].model_construct(
        id=device.id,
        name=device.name,
        type=device.type,
        config=shown_config("device", device.type, device.config.as_dict(mode="json")),
        online=trouble is None,
        trouble=Trouble.of(trouble),
        address=device.address,
        pixel_count=device.known_pixel_count,
        rows=matrix.rows if matrix is not None else None,
        columns=matrix.columns if matrix is not None else None,
        virtuals=[virtual.id for virtual in virtuals],
        active_virtuals=[virtual.id for virtual in virtuals if virtual.active],
        own_virtual_id=own_virtual.id if own_virtual is not None else None,
        secrets_set=secrets_set(device.config),
    )


class DeviceRemoval(BaseModel):
    """What goes when a device is deleted."""

    model_config = _CLOSED

    device_ids: list[str] = Field(
        description="The device, and each other device that goes with it: one "
        "whose own virtual would be left without pixels"
    )
    virtual_ids: list[str] = Field(description="The virtuals that are deleted")
    shortened_virtual_ids: list[str] = Field(
        description="The virtuals that stay, without their pixels on those devices"
    )

    @classmethod
    def of(cls, removal: PlannedRemoval) -> Self:
        return cls(
            device_ids=list(removal.device_ids),
            virtual_ids=[virtual.id for virtual in removal.virtuals_to_remove],
            shortened_virtual_ids=removal.shrinking_virtual_ids(),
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
    """The device's pixels start..end (inclusive) in one colour."""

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
