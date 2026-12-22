"""The messages of the v2 websocket that every connection uses. The messages
of one family are beside its handlers, in ledfx/api/v2/live/."""

import json
import struct
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from ledfx.api.v2.core.problem import Problem
from ledfx.events import Resource, ResourceChange

MAX_ID = 2**32 - 1  # it has 4 bytes in a binary message
StreamId = Annotated[int, Field(ge=0, le=MAX_ID)]


# Little-endian: the kind, 0, rows, columns, 0, and the id it belongs to. The
# data starts at byte 12, where a Float32Array can begin.
_BINARY_HEADER = struct.Struct("<BBHHHI")
_HEADER_LAYOUT = (
    "Little-endian. Byte 0: {kind}, the kind. 1: 0. 2-3: rows. 4-5: columns."
    " 6-7: 0. 8-11: the id of the message that opened it. From 12: "
)


@dataclass(frozen=True)
class BinaryMessage:
    """A kind of binary message from LedFx. name is its key in the AsyncAPI
    document."""

    kind: int
    name: str
    summary: str
    data: str  # what follows the header

    @property
    def description(self) -> str:
        return _HEADER_LAYOUT.format(kind=self.kind) + self.data

    def pack(self, id: int, rows: int, columns: int, data: bytes) -> bytes:
        return _BINARY_HEADER.pack(self.kind, 0, rows, columns, 0, id) + data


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
    fps: int | None = Field(
        default=None,
        description="For a preview, the most frames a second it gets: the lowest of"
        " what it asked for, the setting preview_max_fps and the light's refresh"
        " rate. Else null",
    )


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


class LightDiagnostics(ServerMessage):
    """What a light says of itself. Null for what it does not say."""

    fps: int | None = Field(description="Frames a second that it shows")
    firmware_version: str | None
    pixel_count: int | None
    name: str | None
    rssi_dbm: int | None = Field(description="Strength of its Wi-Fi signal")
    signal_percent: int | None = Field(description="Quality of its Wi-Fi signal")


class VirtualDiagnostics(ServerMessage):
    """How fast a virtual rendered in the last second."""

    type: Literal["virtual_diagnostics"] = "virtual_diagnostics"
    id: StreamId
    fps: int
    render_ms_average: float
    render_ms_min: float
    render_ms_max: float
    cycle_ms: float = Field(description="The last frame, with the wait before it")
    sleep_ms: float = Field(description="The wait before the last frame")
    light: LightDiagnostics | None = Field(
        description="Null when the light says nothing of itself. Only WLED does,"
        " for a virtual that is a device's own."
    )


class Changes(ServerMessage):
    """What changed since the last one of these, each thing once."""

    type: Literal["changes"] = "changes"
    id: StreamId
    changes: list[ResourceNotice]
