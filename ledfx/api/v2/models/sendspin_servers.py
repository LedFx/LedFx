"""v2 models of the Sendspin servers."""

from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field

from ledfx.configuration.models import SendspinServerConfig
from ledfx.sendspin.config import DEFAULT_CLIENT_NAME

_CLOSED = ConfigDict(extra="forbid", frozen=True)

SendspinServerIdParam = Annotated[str, Field(min_length=1, max_length=128)]
ServerUrl = Annotated[
    str,
    Field(
        min_length=1,
        max_length=2048,
        pattern=r"^\S+$",
        description="Where the server listens, as ws:// or wss://",
        examples=["ws://music.local:8927/sendspin"],
    ),
]
ClientName = Annotated[
    str,
    Field(min_length=1, max_length=128, description="What the server calls this LedFx"),
]


class SendspinServer(BaseModel):
    """A Sendspin server that LedFx can take its audio from."""

    model_config = _CLOSED

    id: str
    server_url: str
    client_name: str

    @classmethod
    def of(cls, server_id: str, server: SendspinServerConfig) -> Self:
        return cls(
            id=server_id, server_url=server.server_url, client_name=server.client_name
        )


class SendspinServerCreate(BaseModel):
    """POST /sendspin-servers. The id comes from the name."""

    model_config = _CLOSED

    name: Annotated[str, Field(min_length=1, max_length=128)]
    server_url: ServerUrl
    client_name: ClientName = DEFAULT_CLIENT_NAME


class SendspinServerUpdate(BaseModel):
    """PATCH /sendspin-servers/{server_id}: any of these."""

    model_config = _CLOSED

    server_url: ServerUrl
    client_name: ClientName


class SendspinServerUpdateView(SendspinServerUpdate):
    """SendspinServerUpdate without the request bounds: what a PATCH is
    checked against for the settings it does not change."""

    server_url: str
    client_name: str
