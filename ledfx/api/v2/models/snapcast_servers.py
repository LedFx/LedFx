"""v2 models of the Snapcast servers."""

from typing import Annotated, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from ledfx.api.v2.models.network_audio_servers import (
    ClientName,
    InputId,
    ServerName,
    input_id_of,
)
from ledfx.configuration.models import SnapcastServerConfig
from ledfx.snapcast.config import (
    DEFAULT_CLIENT_NAME,
    DEFAULT_PORT,
    checked_client_name,
    checked_host,
)

_CLOSED = ConfigDict(extra="forbid", frozen=True)

Host = Annotated[
    str,
    Field(
        min_length=1,
        max_length=255,
        title="Address",
        description="The host name or IP address of the snapserver, without a port",
        examples=["music.local"],
    ),
    AfterValidator(checked_host),
]
Port = Annotated[
    int,
    Field(ge=1, le=65535, description="Where the snapserver listens for its clients"),
]
SnapcastClientName = Annotated[ClientName, AfterValidator(checked_client_name)]


class SnapcastServer(BaseModel):
    """A Snapcast server that LedFx can take its audio from."""

    model_config = _CLOSED

    id: str
    input_id: InputId
    host: str
    port: int
    client_name: str

    @classmethod
    def of(cls, server_id: str, server: SnapcastServerConfig) -> Self:
        return cls(
            id=server_id,
            input_id=input_id_of("Snapcast", server_id),
            host=server.host,
            port=server.port,
            client_name=server.client_name,
        )


class SnapcastServerCreate(BaseModel):
    """A Snapcast server to add. Its id comes from its name."""

    model_config = _CLOSED

    name: ServerName
    host: Host
    port: Port = DEFAULT_PORT
    client_name: SnapcastClientName = DEFAULT_CLIENT_NAME


class SnapcastServerUpdate(BaseModel):
    """PATCH /snapcast-servers/{server_id}: any of these."""

    model_config = _CLOSED

    host: Host
    port: Port
    client_name: SnapcastClientName


class SnapcastServerUpdateView(SnapcastServerUpdate):
    """SnapcastServerUpdate without the request bounds: what a PATCH is
    checked against for the settings it does not change."""

    host: str
    port: int
    client_name: str
