"""What a search needs to know."""

from collections.abc import Mapping
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ledfx.devices.addresses import Host


# A form shows its text and those of its fields (search_schema in GET /schemas).
class OpenRGBServer(BaseModel):
    """Turn on the SDK server in OpenRGB first."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    ip_address: Host = Field(
        "127.0.0.1",
        max_length=253,
        title="Address",
        description="The computer that OpenRGB runs on: its host name or IPv4 address. "
        "127.0.0.1 is the one LedFx runs on.",
    )
    port: int = Field(6742, ge=1, le=65535)


# What POST /discovery/{type} takes, for the device types whose search takes a
# body.
SEARCH_BODIES: Mapping[str, type[BaseModel]] = {"openrgb": OpenRGBServer}

IntegrationSearch = Literal["mqtt"]
# The type of POST /discovery/{type} that finds what an integration connects to,
# by the integration's type.
INTEGRATION_SEARCHES: Mapping[str, IntegrationSearch] = {
    "mqtt": "mqtt",
    "mqtt_hass": "mqtt",
}
