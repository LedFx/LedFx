"""Clients that say who they are, and send each other messages."""

import logging
import uuid
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
)

from ledfx.api.client_messages import (
    MAX_PAYLOAD_SIZE,
    BroadcastType,
    ClientMetadata,
    ClientType,
    TargetConfig,
    default_name,
    filter_targets,
    name_taken,
    payload_size,
)
from ledfx.api.v2.core.backlog import Backlog
from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.live import LiveRouter
from ledfx.api.v2.core.live_connection import Connection
from ledfx.api.v2.core.problem import ProblemError
from ledfx.api.v2.models.live import (
    ClientMessage,
    ClientMessages,
    MessageFromClient,
    MessageSender,
    Ok,
)
from ledfx.api.v2.models.system import as_text
from ledfx.api.websocket import WebsocketConnection
from ledfx.configuration.fields import JsonExtra
from ledfx.errors import Conflict
from ledfx.events import ClientBroadcastEvent, ClientsUpdatedEvent, Event
from ledfx.messages import Message

_LOGGER = logging.getLogger(__name__)

live = LiveRouter(tag="clients")

MAX_WAITING_MESSAGES = 64  # for a slow client
MAX_TARGETS = 256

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
    waiting: Backlog[MessageFromClient]


# By the id of the client. Loop only.
_JOINED: dict[str, _Joined] = {}


class JoinClients(ClientMessage):
    """Say who you are, and hear what other clients send you.

    GET /clients lists the client until it closes this id or its connection ends.
    The clients of the API v1's websocket are among them. A name that another
    client has is refused. To change the name or the type, send this again with the
    same id. Messages that wait for a slow client come together, and the oldest are
    left out when there are too many.
    """

    type: Literal["join_clients"]
    name: ClientName | None = Field(
        description="What people call this client. Null for a name that LedFx makes"
        " from the client's id"
    )
    client_type: ClientType = Field(description="What kind of client it is")


@live.on(sends=[ClientMessages])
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
        # What waits for a client that changes its name still comes.
        Backlog(MAX_WAITING_MESSAGES) if before is None else before.waiting,
    )
    waiting = joined.waiting

    def receive(event: ClientBroadcastEvent) -> None:
        if client_id in event.target_uuids and (told := _told(event)) is not None:
            waiting.add(told)
            connection.send_newest(message.id, take_messages)

    def take_messages() -> str:
        messages, missed = waiting.take()
        return ClientMessages(id=message.id, messages=messages, missed=missed).as_json()

    def leave() -> None:
        if _JOINED.get(client_id) is joined:  # else it joined again, with this id
            del _JOINED[client_id], clients[client_id]
            ledfx.events.fire_event(ClientsUpdatedEvent())

    _JOINED[client_id], clients[client_id] = joined, joined.client
    connection.on_close(leave)
    connection.on_close(ledfx.events.add_listener(receive, Event.CLIENT_BROADCAST))
    if waiting:
        connection.send_newest(message.id, take_messages)
    ledfx.events.fire_event(ClientsUpdatedEvent())
    return Ok(id=message.id)


def _told(event: ClientBroadcastEvent) -> MessageFromClient | None:
    """What event carries, or None if JSON can't hold it: v1 takes a NaN, and
    objects nested without end."""
    try:
        told = MessageFromClient(
            sender=MessageSender(
                id=event.sender_uuid,
                name=as_text(event.sender_name) or default_name(event.sender_uuid),
                client_type=event.sender_type,
            ),
            topic=event.broadcast_type,
            payload=event.payload,
        )
        told.as_json()
    except (ValueError, RecursionError) as error:
        _LOGGER.debug(
            "A message of client %s is not JSON: %s", event.sender_uuid, error
        )
        return None
    return told


class _Target(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class EveryOtherClient(_Target):
    """All clients but the sender."""

    mode: Literal["all"]

    def as_config(self) -> TargetConfig:
        return {"mode": "all"}


class ClientsOfType(_Target):
    """The clients of one type, the sender too if it is of that type."""

    mode: Literal["type"]
    client_type: ClientType

    def as_config(self) -> TargetConfig:
        return {"mode": "type", "value": self.client_type}


class ClientsByName(_Target):
    """The clients with these names. A name that no client has is no error."""

    mode: Literal["names"]
    names: Annotated[list[ClientName], Field(min_length=1, max_length=MAX_TARGETS)]

    def as_config(self) -> TargetConfig:
        return {"mode": "names", "names": self.names}


class ClientsById(_Target):
    """The clients with these ids. An id that no client has is no error."""

    mode: Literal["ids"]
    client_ids: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=64)]],
        Field(min_length=1, max_length=MAX_TARGETS),
    ]

    def as_config(self) -> TargetConfig:
        # Each once, also if it is listed twice.
        return {"mode": "uuids", "uuids": list(dict.fromkeys(self.client_ids))}


class SendClientMessage(ClientMessage):
    """Send a message to other clients that joined, of v2 or of v1.

    The sender joins first (join_clients), so that the others know who it is. It is
    refused when no client gets it. The ok says that LedFx passed it on, not that a
    client read it.
    """

    type: Literal["send_client_message"]
    topic: BroadcastType = Field(description="What it is about")
    to: Annotated[
        EveryOtherClient | ClientsOfType | ClientsByName | ClientsById,
        # Draft 7, which AsyncAPI has, doesn't know the word discriminator.
        Field(
            discriminator="mode",
            json_schema_extra=lambda schema: schema.pop("discriminator", None),
        ),
    ]
    payload: Annotated[
        dict[str, JsonValue], JsonExtra({"x-ledfx-max-json-bytes": MAX_PAYLOAD_SIZE})
    ] = Field(
        description="Whatever the clients agreed on, up to 2 KB as JSON. LedFx passes"
        " it on, and doesn't look at it"
    )


@live.on()
def send_client_message(
    message: SendClientMessage, connection: Connection, ledfx: LedFxDep
) -> Ok:
    size = payload_size(message.payload)
    if size > MAX_PAYLOAD_SIZE:
        raise ProblemError(
            413,
            "too-large",
            Message(
                "client_message_too_large",
                "A message to other clients can have {most_bytes} bytes, and this one"
                " has {bytes}",
                most_bytes=MAX_PAYLOAD_SIZE,
                bytes=size,
            ),
        )
    sender = _JOINED.get(connection.client_id)
    if sender is None:
        raise Conflict(
            Message(
                "client_not_joined",
                "A client says who it is (join_clients) before it sends a message",
            )
        )
    client_ids = filter_targets(
        message.to.as_config(),
        WebsocketConnection.client_metadata,
        connection.client_id,
    )
    if not client_ids:
        raise Conflict(
            Message("no_client_for_message", "No client is there to get this message")
        )
    ledfx.events.fire_event(
        ClientBroadcastEvent(
            broadcast_type=message.topic,
            broadcast_id=f"b-{uuid.uuid4()}",
            sender_uuid=connection.client_id,
            sender_name=sender.client["name"],
            sender_type=sender.client["type"],
            target_uuids=client_ids,
            payload=message.payload,
        )
    )
    return Ok(id=message.id)
