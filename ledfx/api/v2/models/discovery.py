"""What a search needs to know."""

from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, Field

from ledfx.devices.addresses import Host


class OpenRGBServer(BaseModel):
    """Where an OpenRGB server listens: on this machine unless you say so."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    ip_address: Host = Field(
        "127.0.0.1", max_length=253, description="Its IPv4 address or host name"
    )
    port: int = Field(6742, ge=1, le=65535)


# What POST /discovery/{type} takes, for the device types whose search takes a
# body.
SEARCH_BODIES: Mapping[str, type[BaseModel]] = {"openrgb": OpenRGBServer}
