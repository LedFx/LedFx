"""The messages of the v2 websocket that every connection uses. The messages
of one family are beside its handlers, in ledfx/api/v2/live/."""

import json
import struct
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Annotated, Literal, NamedTuple, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
)

from ledfx.api.client_messages import MAX_NAME_LENGTH, BroadcastType, ClientType
from ledfx.api.v2.core.problem import Problem
from ledfx.api.v2.models.control_mappings import UsedControl
from ledfx.api.v2.models.dmx_input import Universe
from ledfx.api.v2.models.osc_control import LiveOsc
from ledfx.effect_builder.follow import Signals
from ledfx.effect_builder.sources import SourceName
from ledfx.events import Resource, ResourceChange
from ledfx.song_parts import SongPart

LogLevel = Literal["info", "warning", "error", "critical"]
MAX_ID = 2**32 - 1  # it has 4 bytes in a binary message
StreamId = Annotated[int, Field(ge=0, le=MAX_ID)]


# What people call a client, or a stream that it opens.
GivenName = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=MAX_NAME_LENGTH,
        pattern=r"^[^\x00-\x1f\x7f-\x9f]*$",  # no control characters
    ),
]

BinaryType = Literal["uint8", "int16", "uint16", "uint32", "float32"]
_STRUCT_CODES: dict[BinaryType, str] = {
    "uint8": "B",
    "int16": "h",
    "uint16": "H",
    "uint32": "I",
    "float32": "f",
}
# What each binary message begins with. None: reserved, sent as 0. The data
# starts at byte 12, where a Float32Array can begin. There is no version: the
# layout of a kind never changes, and another layout gets a kind of its own.
_HEADER_FIELDS: tuple[tuple[str | None, BinaryType], ...] = (
    ("kind", "uint8"),
    (None, "uint8"),
    ("rows", "uint16"),
    ("columns", "uint16"),
    (None, "uint16"),
    ("id", "uint32"),
)
_BINARY_HEADER = struct.Struct(
    "<" + "".join(_STRUCT_CODES[type] for _, type in _HEADER_FIELDS)
)
_HEADER_LAYOUT = (
    "Little-endian. Byte 0: {kind}, the kind, whose layout never changes. 1:"
    " reserved. 2-3: rows. 4-5: columns. 6-7: reserved. 8-11: the id of the"
    " message that opened it. From 12: "
)


class BinaryHeader(NamedTuple):
    """What a binary message says of itself."""

    kind: int
    rows: int
    columns: int
    id: int

    @classmethod
    def of(cls, message: bytes) -> Self | None:
        """The header of message, or None if it is too short for one."""
        if len(message) < _BINARY_HEADER.size:
            return None
        kind, _, rows, columns, _, id = _BINARY_HEADER.unpack_from(message)
        return cls(kind, rows, columns, id)


@dataclass(frozen=True)
class BinaryMessage:
    """A kind of binary message, from LedFx or to it. name is its key in the
    AsyncAPI document."""

    kind: int
    name: str
    summary: str
    data: str  # what follows the header
    data_type: BinaryType
    values_per_cell: int  # a cell is one column of one row

    @property
    def description(self) -> str:
        return _HEADER_LAYOUT.format(kind=self.kind) + self.data

    def pack(self, id: int, rows: int, columns: int, data: bytes) -> bytes:
        return _BINARY_HEADER.pack(self.kind, 0, rows, columns, 0, id) + data

    def length(self, header: BinaryHeader) -> int:
        """How many bytes a message with this header has."""
        value = struct.calcsize(_STRUCT_CODES[self.data_type])
        cells = header.rows * header.columns
        return _BINARY_HEADER.size + cells * self.values_per_cell * value

    @staticmethod
    def data_of(message: bytes) -> memoryview:
        """What follows the header, without a copy."""
        return memoryview(message)[_BINARY_HEADER.size :]


def binary_header_layout() -> dict[str, object]:
    """The header of every binary message, for a program that reads it."""
    fields: list[dict[str, object]] = []
    offset = 0
    for name, type in _HEADER_FIELDS:
        if name is not None:
            fields.append({"name": name, "offset": offset, "type": type})
        offset += struct.calcsize(_STRUCT_CODES[type])
    return {"byte_order": "little", "length": offset, "fields": fields}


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
        " rate. For the spectrum and the signals, the lower of what it asked for and how often"
        " LedFx reads the sound. Else null",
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


class DeviceDiagnostics(ServerMessage):
    """A WLED that a virtual sends to. All but its device_id and sent_fps is what
    it says of itself, at most 15 seconds ago, and null while it has not answered or
    no longer does."""

    device_id: str
    sent_fps: float | None = Field(
        description="Frames a second that LedFx sent to it, from all virtuals."
        " Lower than fps of the virtual for a still picture: the sync mode UDP"
        " leaves out a frame that repeats the one before, but for a few that keep"
        " the light listening, which don't count here. Null until it is counted"
        " for a second, and while the device is offline."
    )
    fps: int | None = Field(
        description="Frames a second that it shows. Null also until it was asked since"
        " LedFx sends to it"
    )
    firmware_version: str | None
    pixel_count: int | None
    name: str | None
    rssi_dbm: int | None = Field(description="Strength of its Wi-Fi signal")
    signal_percent: int | None = Field(description="Quality of its Wi-Fi signal")
    wifi_sleeps: bool | None = Field(
        description="Its setting that lets its Wi-Fi sleep is on. The access point then"
        " keeps frames back for a moment, and they can arrive in bunches. Read when"
        " someone begins to listen, and then every 10 minutes"
    )


class VirtualDiagnostics(ServerMessage):
    """How fast a virtual was drawn in the last second."""

    type: Literal["virtual_diagnostics"] = "virtual_diagnostics"
    id: StreamId
    fps: float = Field(description="Frames a second that were drawn")
    target_fps: int = Field(
        description="Frames a second that it aims for: the lowest refresh rate of"
        " its devices"
    )
    sends_frames: bool = Field(
        description="False while it is drawn for its preview only: sending_paused"
        " of GET /system or preview_only is on"
    )
    render_ms_average: float = Field(
        description="What its effect took for a frame, with its blur and mirror"
    )
    render_ms_min: float
    render_ms_max: float
    longest_gap_ms: float = Field(
        description="The longest time from the start of a frame to the start of"
        " the next"
    )
    late_ms_average: float = Field(
        description="How long after it was due a frame was begun: high when LedFx"
        " is busy with other lights"
    )
    late_ms_max: float
    slow_lane: bool = Field(
        description="True while LedFx draws it on a second thread, so that the other"
        " lights don't wait for it: it takes 25 ms or more, or it takes the longest"
        " when one thread was too slow for all of them"
    )
    devices: list[DeviceDiagnostics] = Field(
        description="Each WLED that it has a segment on. Other devices say nothing"
        " of themselves and are not in the list."
    )


class Dmx(ServerMessage):
    """The DMX that a DMX input hears."""

    type: Literal["dmx"] = "dmx"
    id: StreamId
    universes: list[Universe] = Field(
        description="Each universe that LedFx has heard since the DMX input was"
        " switched on, by number. Empty once it is off"
    )


class Osc(ServerMessage):
    """What OSC control hears: the messages of buttons and faders."""

    type: Literal["osc"] = "osc"
    id: StreamId
    osc: LiveOsc


class ControlInUse(ServerMessage):
    """The button or the fader that somebody uses now."""

    type: Literal["control_in_use"] = "control_in_use"
    id: StreamId
    used: UsedControl | None = Field(
        description="Null when so much moves on a desk, as with a chase that has just "
        "begun, that LedFx can't tell which channel somebody moves. A later message can "
        "name another one than this"
    )


class SpectrumBands(ServerMessage):
    """The bands of the spectrum, before its first frame and whenever they change."""

    type: Literal["spectrum_bands"] = "spectrum_bands"
    id: StreamId
    frequencies_hz: list[int] = Field(
        description="The middle of each band, from low to high: one for each column"
        " of the SpectrumFrames that follow"
    )


class AudioLevel(ServerMessage):
    """How loud the sound is that LedFx hears now."""

    type: Literal["audio_level"] = "audio_level"
    id: StreamId
    level: float | None = Field(
        description="0 to 1, on the scale of the audio setting min_volume: 1 plus a"
        " hundredth of the level in dB, so 1 is 0 dB, as loud as an input can be, and"
        " 0.2 is -80 dB. The dB are of the average power of the latest block of"
        " sound, which is as long as 1 / sample_rate, after LedFx's filter for"
        " min_volume, which smooths it hardly at all. An open input that sends nothing"
        " counts as silent: 0. null while no input is open, and for a moment after one"
        " opens; with Sendspin until its first sound. null comes once, until there is"
        " a number again"
    )


class SongPartHeard(ServerMessage):
    """Which part of a song LedFx hears now."""

    type: Literal["song_part"] = "song_part"
    id: StreamId
    part: SongPart | None = Field(
        description="build leads up to a drop, breakdown is a calm part, and normal is"
        " all else. LedFx learned them from electronic music, goes by the beat and is"
        " sometimes wrong; it hears a drop about a second late. null while LedFx hears"
        " nothing: no input is open, or it has been silent for a second"
    )


class SoundSignals(ServerMessage):
    """What a setting can follow in the sound now.

    It has the sources that were asked for."""

    type: Literal["sound_signals"] = "sound_signals"
    id: StreamId
    levels: dict[SourceName, float] = Field(
        description="From 0 to 1, for each source of the kinds level and ramp"
    )
    hits: dict[SourceName, int] = Field(
        description="For each source of the kind hit, how often it has come: a count"
        " that differs from the one before means that it came. It can start again"
    )

    @classmethod
    def of(cls, id: int, signals: Signals, sources: Collection[SourceName]) -> Self:
        return cls(
            id=id,
            levels={
                name: round(level, 4)
                for name, level in signals.levels.items()
                if name in sources
            },
            hits={
                name: count for name, count in signals.hits.items() if name in sources
            },
        )


class LogLine(ServerMessage):
    """A line of LedFx's log."""

    time: AwareDatetime
    level: LogLevel
    source: str = Field(description="What logged it, such as ledfx.core")
    text: str = Field(
        description="Without the login and query of any URL. An error can have a"
        " traceback, on more lines."
    )


class Log(ServerMessage):
    """New lines of LedFx's log, oldest first."""

    type: Literal["log"] = "log"
    id: StreamId
    lines: list[LogLine]
    missed: int = Field(
        description="How many lines before these were left out, as the client was"
        " too slow for them"
    )


class MessageSender(ServerMessage):
    """The client that sent a message, as LedFx knows it."""

    id: str = Field(description="As in GET /clients")
    name: str
    client_type: ClientType


class MessageFromClient(ServerMessage):
    """What another client sent."""

    sender: MessageSender
    topic: BroadcastType
    payload: dict[str, JsonValue] = Field(
        description="Whatever the clients agreed on: LedFx doesn't look at it"
    )


class ClientMessages(ServerMessage):
    """New messages from other clients, oldest first."""

    type: Literal["client_messages"] = "client_messages"
    id: StreamId
    messages: list[MessageFromClient]
    missed: int = Field(
        description="How many messages before these were left out, as the client was"
        " too slow for them"
    )

    @classmethod
    def json_of(cls, id: int, messages: Sequence[str], missed: int) -> str:
        """The text of one, from messages that are JSON already."""
        without = cls(id=id, messages=[], missed=missed).as_json()
        return without.replace('"messages":[]', f'"messages":[{",".join(messages)}]')


class Changes(ServerMessage):
    """What changed since the last one of these, each thing once."""

    type: Literal["changes"] = "changes"
    id: StreamId
    changes: list[ResourceNotice]
