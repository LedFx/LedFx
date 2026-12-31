"""v2 pairing: what LedFx should pair with."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from ledfx.api.v2.core.problem import LOC_WITHOUT_MODEL
from ledfx.api.v2.models.hubs import HubAddress, HubName, HubPort

_CLOSED = ConfigDict(extra="forbid", frozen=True)


class HuePairing(BaseModel):
    """A Philips Hue bridge."""

    model_config = _CLOSED

    type: Literal["hue"]
    address: HubAddress
    name: HubName | None = Field(
        None, description="Left out, a new one is called what the bridge says"
    )


class NanoleafPairing(BaseModel):
    """A Nanoleaf, which becomes a device."""

    model_config = _CLOSED

    type: Literal["nanoleaf"]
    address: HubAddress
    port: HubPort = 16021
    name: HubName | None = Field(
        None, description="If you don't enter one, LedFx picks a name."
    )


PairingCreate = Annotated[
    HuePairing | NanoleafPairing, Field(discriminator="type"), LOC_WITHOUT_MODEL
]
