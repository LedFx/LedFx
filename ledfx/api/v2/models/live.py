"""The messages of the v2 websocket that every connection uses. The messages
of one family are beside its handlers, in ledfx/api/v2/live/."""

import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from ledfx.api.v2.core.problem import Problem
from ledfx.events import Resource, ResourceChange

MAX_ID = 2**32 - 1  # it has 4 bytes in a binary message
StreamId = Annotated[int, Field(ge=0, le=MAX_ID)]


class ClientMessage(BaseModel):
    """A message to LedFx. A subclass adds its ``type``, a Literal."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: StreamId = Field(
        description="Chosen by the client. It names what this message opens until"
        " a close or the end of the connection; used again, it replaces that."
    )


class ServerMessage(BaseModel):
    """A message from LedFx. A subclass adds its ``type``, a Literal with a
    default."""

    model_config = ConfigDict(
        extra="forbid", frozen=True, json_schema_serialization_defaults_required=True
    )

    def as_json(self) -> str:
        """The text that is sent. It is all ASCII: a stored id or name can hold
        half an emoji, which JSON can spell and UTF-8 can't."""
        return json.dumps(
            self.model_dump(mode="json"), allow_nan=False, separators=(",", ":")
        )


class Hello(ServerMessage):
    """Always the first message."""

    type: Literal["hello"] = "hello"
    client_id: str
    api_version: str


class Ok(ServerMessage):
    """The message with this id was accepted."""

    type: Literal["ok"] = "ok"
    id: StreamId


class Refused(ServerMessage):
    """A message was refused, and changed nothing. The connection stays open."""

    type: Literal["error"] = "error"
    id: StreamId | None = Field(description="Null when the message had no valid id")
    problem: Problem


class ResourceNotice(ServerMessage):
    """One thing to read again."""

    resource: Resource | str = Field(
        description="A later version of LedFx can name others: ignore those."
    )
    id: str | None = Field(
        description="Null for a resource that exists once, or for all of them"
    )
    change: ResourceChange


class Changes(ServerMessage):
    """What changed since the last one of these, each thing once."""

    type: Literal["changes"] = "changes"
    id: StreamId
    changes: list[ResourceNotice]
