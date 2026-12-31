"""v2 hubs: the bridges and servers that devices are behind."""

from collections.abc import Sequence
from dataclasses import asdict
from typing import Annotated, Literal, Self

from annotated_types import MaxLen, MinLen
from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field
from pydantic.json_schema import JsonSchemaValue, SkipJsonSchema

from ledfx.api.v2.core.message import WHICH_SENTENCE, MessageKey, message_key
from ledfx.api.v2.models.trouble import Trouble
from ledfx.behind_hubs import BehindHub as KnownBehindHub
from ledfx.configuration.models import HubEntry, HubType
from ledfx.devices.addresses import host_as_typed, normalise_host
from ledfx.devices.openrgb import OPENRGB_PORT
from ledfx.trouble import Trouble as KnownTrouble
from ledfx.trouble import TroubleCode
from ledfx.utilities.security_utils import host_for_people

_CLOSED = ConfigDict(extra="forbid", frozen=True)

HubName = Annotated[str, MinLen(1), MaxLen(128), Field(title="Name")]
HubAddress = Annotated[
    str,
    Field(
        min_length=1,
        max_length=253,
        title="Address",
        description="Its IPv4 address or host name, without a port.",
        examples=["192.0.2.20"],
    ),
    BeforeValidator(host_as_typed),
    AfterValidator(normalise_host),
]
HubPort = Annotated[int, Field(ge=1, le=65535, title="Port")]


def _without_default(schema: JsonSchemaValue) -> None:
    schema.pop("default", None)


class Hub(BaseModel):
    """A bridge or a server with devices behind it: a Philips Hue bridge, an OpenRGB
    server. It has the address, and for a bridge the login, of all its devices."""

    model_config = _CLOSED

    id: str
    type: HubType
    name: str
    address: str = Field(
        description="Its host name or IP address. Empty when LedFx has an address "
        "from an old config in which it can't tell the host: enter it again"
    )
    port: int
    online: bool = Field(
        description="Whether it was there, and let LedFx in, when LedFx last asked: "
        "once a minute, and after each change. False with trouble null means that "
        "LedFx is still connecting."
    )
    trouble: Trouble | None = Field(
        description="Why LedFx can't use it, and since when. Null when online is true"
    )
    needs_pairing: bool = Field(
        description="Whether a new pairing ends its trouble: the bridge does not "
        "know LedFx, or no longer"
    )
    device_ids: list[str] = Field(
        description="The devices behind it, with those that LedFx could not load"
    )

    @classmethod
    def of(
        cls,
        hub: HubEntry,
        *,
        online: bool,
        trouble: KnownTrouble | None,
        device_ids: Sequence[str],
    ) -> Self:
        return cls(
            id=hub.id,
            type=hub.type,
            name=hub.name,
            # One taken over from an old config can be more than a host.
            address=host_for_people(hub.address) or "",
            port=hub.port,
            online=online,
            trouble=Trouble.of(trouble),
            needs_pairing=hub.type == "hue"
            and trouble is not None
            and trouble.code is TroubleCode.WRONG_LOGIN,
            device_ids=list(device_ids),
        )


class DeviceToAdd(BaseModel):
    """The body for POST /devices."""

    model_config = _CLOSED

    type: HubType
    hub_id: str
    config: dict[str, str | int] = Field(description="With a name that no device has")


class AvailableDevice(BaseModel):
    """An entertainment area of a Hue bridge, or a device of an OpenRGB server."""

    model_config = _CLOSED

    key: str = Field(
        description="Tells it from the others behind this hub. It stays the same "
        "when others come or go, except among devices of an OpenRGB server that are "
        "alike in name, serial number and place"
    )
    name: str
    light_count: int | None = Field(
        description="The lights in an entertainment area. Null for a device of an "
        "OpenRGB server"
    )
    led_count: int = Field(
        description="The LEDs that LedFx can give a color of their own: a "
        "gradient light in an entertainment area has several"
    )
    device_id: str | None = Field(
        description="The device that LedFx has for it, or null"
    )
    used_by_another_app: bool | None = Field(
        description="Whether another app streams to it now, which keeps LedFx out. "
        "Null when that can't be told: for an OpenRGB server"
    )
    add: DeviceToAdd | None = Field(
        description="What to send to POST /devices to have a device for it. Null "
        "while it can't be added"
    )
    cannot_add: str | None = Field(
        description="Why it can't be added, for people to read. Null when it can"
    )
    message: MessageKey | None = Field(description=WHICH_SENTENCE.format("cannot_add"))

    @classmethod
    def of(cls, known: KnownBehindHub) -> Self:
        shown = {
            **asdict(known),
            "cannot_add": None if known.cannot_add is None else str(known.cannot_add),
            "message": message_key(known.cannot_add),
        }
        return cls.model_validate(shown)


# What people enter for a Hue bridge. A docstring would be shown to them.
class HueBridgeSettings(BaseModel):
    model_config = _CLOSED

    name: HubName = Field(description="What you want to call it.")
    address: HubAddress


class HubUpdate(HueBridgeSettings):
    """PATCH /hubs/{hub_id}: any of these."""

    port: HubPort


class HubUpdateView(HubUpdate):
    """HubUpdate without the request bounds: what a PATCH is checked against for the
    settings it does not change."""

    name: str
    address: Annotated[str, BeforeValidator(host_as_typed)]
    port: int


class OpenRGBServerSettings(BaseModel):
    """Turn on the SDK server in OpenRGB first."""

    model_config = _CLOSED

    # None only when it is left out: PATCH can't take a name away.
    name: HubName | SkipJsonSchema[None] = Field(
        None,
        description="If you don't enter one, LedFx picks a name.",
        title="Name",
        json_schema_extra=_without_default,
    )
    address: HubAddress = Field(
        description="The computer that OpenRGB runs on: its host name or IPv4 address. "
        "127.0.0.1 is the one LedFx runs on."
    )
    port: HubPort = Field(
        OPENRGB_PORT,
        description="Where OpenRGB's SDK server listens. It's 6742 unless you've "
        "changed it.",
    )


class HubCreate(OpenRGBServerSettings):
    """POST /hubs. LedFx makes the id."""

    type: Literal["openrgb"]
