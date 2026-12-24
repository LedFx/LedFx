"""Clients that say who they are."""

from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from ledfx.api.client_messages import (
    ClientMetadata,
    ClientType,
    default_name,
    name_taken,
)
from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.live import LiveRouter
from ledfx.api.v2.core.live_connection import Connection
from ledfx.api.v2.models.live import ClientMessage, Ok
from ledfx.api.websocket import WebsocketConnection
from ledfx.errors import Conflict
from ledfx.events import ClientsUpdatedEvent
from ledfx.messages import Message

live = LiveRouter(tag="clients")

ClientName = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=64,
        pattern=r"^[^\x00-\x1f\x7f-\x9f]*$",  # no control characters
    ),
]


@dataclass(frozen=True)
class _Joined:
    """How a connection joined: with which message, and as whom."""

    message_id: int
    client: ClientMetadata


# By the id of the client. Loop only.
_JOINED: dict[str, _Joined] = {}


class JoinClients(ClientMessage):
    """Say who you are, and join the clients that know of each other.

    GET /clients lists the client until it closes this id or its connection ends.
    The clients of the API v1's websocket are among them. A name that another
    client has is refused. To change the name or the type, send this again with the
    same id.
    """

    type: Literal["join_clients"]
    name: ClientName | None = Field(
        description="What people call this client. Null for a name that LedFx makes"
        " from the client's id"
    )
    client_type: ClientType = Field(description="What kind of client it is")


@live.on()
def join_clients(message: JoinClients, connection: Connection, ledfx: LedFxDep) -> Ok:
    clients, client_id = WebsocketConnection.client_metadata, connection.client_id
    before = _JOINED.get(client_id)
    if before is not None and before.message_id != message.id:
        raise Conflict(
            Message(
                "client_joined_already",
                "This client has joined already, with the id {id}",
                id=before.message_id,
            )
        )
    name = message.name or default_name(client_id)
    # Nothing here awaits, so no other client can take the name in between.
    if name_taken(name, clients, client_id):
        raise Conflict(
            Message(
                "client_name_in_use", "Another client is called '{name}'", name=name
            )
        )

    joined = _Joined(
        message.id,
        ClientMetadata(
            ip=connection.request.remote,
            name=name,
            type=message.client_type,
            device_id=None,
            connected_at=connection.connected_at,
        ),
    )

    def leave() -> None:
        if _JOINED.get(client_id) is joined:  # else it joined again, with this id
            del _JOINED[client_id], clients[client_id]
            ledfx.events.fire_event(ClientsUpdatedEvent())

    _JOINED[client_id], clients[client_id] = joined, joined.client
    connection.on_close(leave)
    ledfx.events.fire_event(ClientsUpdatedEvent())
    return Ok(id=message.id)
