"""DMX Input bridge integration.

Listens for incoming Art-Net DMX (e.g. from SoundSwitch outputting Art-Net to
127.0.0.1 in parallel with its USB-DMX output) and maps DMX channels onto LedFx
actions:

  * **trigger**  — a button / static-look channel toggles a venue color-override
    pad (edge-detected with hysteresis).
  * **color**    — an RGB fixture recolors a target virtual live, while the
    effect keeps animating.
  * **fixture**  — a dimmer + RGB turn a virtual into a dumb DMX wash fixture
    (solid color × brightness), so an LED run can be programmed in
    SoundSwitch alongside real wash fixtures. The wash is engaged
    unconditionally as soon as its universe is receiving data, and tracks
    live dimmer/RGB continuously (dimmer 0 = solid black, no threshold gate);
    it is only released back to the running effect when the DMX stream
    itself goes stale or the mapping is deactivated.

The incoming Art-Net "signal" is just DMX; no reverse engineering of SoundSwitch
internals is required. SoundSwitch is configured to mirror its USB universe to
Art-Net on the loopback interface.

Besides these, a channel can be a button or a fader of ledfx.controls, which knows what it
does. DMX says all the time where every channel is, so only a change counts.

Mappings are persisted in the integration ``data`` blob (mirroring the QLC+
integration pattern) as a list of dicts, exactly as the editor sent them. See
``MappingSettings`` for what LedFx reads of them.

Anyone who can reach the port can send Art-Net: it knows no login. So what is
kept (MAX_UNMAPPED_UNIVERSES) and what is answered (MAX_REPLIES_PER_SECOND) has
a limit, and a second sender can't take over a universe that is in use.
"""

import asyncio
import logging
import math
import random
import socket
import struct
import time
from collections.abc import Callable, Generator, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from ipaddress import IPv4Address
from typing import TYPE_CHECKING, Annotated, Literal, NamedTuple, Self

from pydantic import (
    BaseModel,
    Field,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)
from typing_extensions import override

from ledfx.actions import PadPress
from ledfx.configuration.fields import (
    HIDDEN,
    X_REQUIRED,
    CoercedFloat,
    CoercedInt,
    InForms,
)
from ledfx.configuration.migrations.dmx_mapping_ids import data_with_mapping_ids
from ledfx.configuration.plugin import PluginConfig, TypedConfig
from ledfx.controls.finding import Universe
from ledfx.controls.mappings import DmxKey
from ledfx.controls.moves import Moves
from ledfx.errors import LedFxError, NotFound, Unavailable, ensure_writable
from ledfx.events import DmxHeardEvent, Event, Resource, ResourceChangedEvent
from ledfx.ids import IdKind, is_id, new_id
from ledfx.integrations import Integration, StoredData
from ledfx.listening import open_udp_port, why_not_listening
from ledfx.loop_thread import assert_loop_thread, start_on_loop
from ledfx.messages import BadValue, Message
from ledfx.trouble import TroubleCode
from ledfx.udp_reading import read_packet
from ledfx.udp_search import MOST_ANSWERS, OnAnswer, Question, ask_through
from ledfx.utils import get_local_ip

if TYPE_CHECKING:
    from ledfx.core import LedFxCore
    from ledfx.virtuals import Virtual

_LOGGER = logging.getLogger(__name__)

PROTOCOL = "artnet"  # as a DmxControl names it
ARTNET_ID = b"Art-Net\x00"
OPCODE_ARTDMX = 0x5000
OPCODE_ARTPOLL = 0x2000
OPCODE_ARTPOLLREPLY = 0x2100
ARTNET_MIN_PROTO = 14
ARTNET_PORT = 6454

DMX_CHANNELS = 512  # in one universe

# A controller polls every few seconds. More answers would let a stranger, with
# a forged sender address, have LedFx flood someone else.
MAX_REPLIES_PER_SECOND = 10

# Universes that no mapping uses are kept too, for the live view in which one
# looks for a channel. Only so many: a stranger can send all 32768.
MAX_UNMAPPED_UNIVERSES = 64

# Seconds a sender may be silent before another one can have its universe.
# Art-Net repeats DMX that does not change at least every 4 seconds.
SOURCE_TIMEOUT = 4.0
# Seconds from one look at what the channels do to the next, see _look_for_moves.
LOOK_EVERY = 0.1

# Seconds from one warning about a second sender to the next, for all universes
# together: a stranger can send every one of them.
SECOND_SENDER_WARNING_EVERY = 5.0

# A DMX channel, from 1. 0 is no channel: its value is always 0.
Channel = Annotated[int, Field(ge=0, le=DMX_CHANNELS)]
DmxValue = Annotated[int, Field(ge=0, le=255)]


class _MappingBase(BaseModel):
    name: str | None = None
    active: bool = True
    universe: int = Field(0, ge=0, le=0x7FFF)
    venue_id: str | None = None


def check_thresholds(on_threshold: int, off_threshold: int) -> None:
    """Raises ValueError when a value between the two would press and release
    with every frame."""
    if off_threshold >= on_threshold:
        raise BadValue(
            Message(
                "dmx_off_threshold_too_high",
                "off_threshold must be below on_threshold",
            )
        )


class TriggerSettings(_MappingBase):
    """A channel that presses a venue's color pad."""

    type: Literal["trigger"]
    channels: list[Channel] = Field([1], min_length=1)
    pad_index: int | None = None
    on_threshold: DmxValue = 128
    off_threshold: DmxValue = 96

    @model_validator(mode="after")
    def _off_is_below_on(self) -> Self:
        check_thresholds(self.on_threshold, self.off_threshold)
        return self


class ColorSettings(_MappingBase):
    """Three channels (R, G, B) that recolor a virtual or a venue."""

    type: Literal["color"]
    channels: list[Channel] = Field([1, 2, 3], min_length=3)
    virtual_id: str | None = None


class FixtureChannels(BaseModel):
    dimmer: Channel = 1
    r: Channel = 2
    g: Channel = 3
    b: Channel = 4


class FixtureSettings(_MappingBase):
    """A virtual, or a venue, as a wash light."""

    type: Literal["fixture"]
    channels: FixtureChannels = FixtureChannels()
    virtual_id: str | None = None
    strobe_probability: float = Field(1.0, ge=0.0, le=1.0)

    @field_validator("channels", mode="before")
    @classmethod
    def _from_a_list(cls, channels: object) -> object:
        """Four channels may also come as a list."""
        if isinstance(channels, list):
            return dict(zip(FixtureChannels.model_fields, channels, strict=False))
        return channels


MappingSettings = TriggerSettings | ColorSettings | FixtureSettings
_SETTINGS: TypeAdapter[MappingSettings] = TypeAdapter(
    Annotated[MappingSettings, Field(discriminator="type")]
)


def mapping_settings(stored: Mapping[str, object]) -> MappingSettings:
    """What LedFx reads of a mapping; it may have more keys (the editor keeps
    ``_type_field_cache`` there). Raises ValidationError."""
    return _SETTINGS.validate_python(stored)


class StoredMapping(NamedTuple):
    """A mapping as it is stored, and what LedFx reads of it."""

    id: str
    stored: dict[str, object]  # as the editor sent it, with the id
    settings: MappingSettings | None  # None: LedFx can't use it
    refused: ValidationError | None  # why it can't


@dataclass(eq=False)
class _Mapping:
    """A mapping, and what it does to the lights now."""

    stored: dict[str, object]  # as the editor sent it, with an id
    settings: MappingSettings | None  # None: LedFx can't use it
    refused: ValidationError | None = None  # why it can't
    failing: bool = False
    # trigger
    triggered: bool = False
    pad: PadPress | None = None  # that it pressed last
    # color: the color that each virtual got from it, by virtual id
    colored: dict[str, str] = field(default_factory=dict)
    # fixture
    washed: set[str] = field(default_factory=set)
    # The color and the dimmer of the last packet
    wash: tuple[int, int, int, float] | None = None
    strobe_pulse_on: bool = False
    strobe_pulse_render: bool = True

    @property
    def name(self) -> object:
        return self.stored.get("name") or self.stored.get("type")

    @property
    def id(self) -> str:
        return str(self.stored["id"])


@dataclass
class _Stream:
    """The DMX of one universe."""

    source: str
    dmx: bytes
    heard_at: float
    # Whether the mappings have seen it, see DMXInput._process.
    is_new: bool = True
    # What ledfx.controls knows of it. None: what comes next is where the faders are.
    told: bytes | None = None
    # What its channels did lately, for whoever looks for a fader.
    moves: Moves | None = None
    # When they were looked at last, and what they were then.
    looked_at: float = 0.0
    seen: bytes = b""
    told_of_second_source: bool = False


def build_artpollreply(local_ip: str, port: int = ARTNET_PORT) -> bytes:
    """Build a 239-byte ArtPollReply advertising one DMX output port.

    SoundSwitch (and other Art-Net controllers) broadcast ArtPoll to discover
    nodes.  Without this reply LedFx is invisible to them and they report
    "no device found".

    We advertise a single output port on universe 0 (StNode style).  Once
    SoundSwitch selects this node it sends ArtDMX to our IP regardless of
    which universe/channel is active, so no multi-universe advertising is
    needed.
    """
    pkt = bytearray(239)
    pkt[0:8] = ARTNET_ID
    # OpCode 0x2100 – stored little-endian
    pkt[8] = 0x00
    pkt[9] = 0x21
    # IP address (network byte order / big-endian)
    try:
        pkt[10:14] = socket.inet_aton(local_ip)
    except OSError:
        pkt[10:14] = bytes(4)
    # Port – little-endian
    struct.pack_into("<H", pkt, 14, port)
    # VersInfo – firmware version big-endian; just use 1
    struct.pack_into(">H", pkt, 16, 1)
    # NetSwitch / SubSwitch – universe 0
    pkt[18] = 0
    pkt[19] = 0
    # OemHi / Oem – 0x00 0xFF = unknown/experimental
    pkt[20] = 0x00
    pkt[21] = 0xFF
    # ShortName (18 bytes, null-padded)
    short = b"LedFx DMX Input"
    pkt[26 : 26 + len(short)] = short
    # LongName (64 bytes, null-padded)
    long_n = b"LedFx Art-Net DMX Input Bridge"
    pkt[44 : 44 + len(long_n)] = long_n
    # NodeReport (64 bytes)
    report = b"#0001 [0000] LedFx DMX Input active"
    pkt[108 : 108 + len(report)] = report
    # NumPorts – 1
    pkt[172] = 0
    pkt[173] = 1
    # PortTypes[0] – 0x80 = output port (receives DMX from network → LedFx)
    pkt[174] = 0x80
    # GoodOutput[0] – 0x80 = data being transmitted
    pkt[182] = 0x80
    # SwOut[0] – universe 0
    pkt[190] = 0
    # Style – 0x00 = StNode
    pkt[200] = 0x00
    # BindIp – same as our IP
    try:
        pkt[207:211] = socket.inet_aton(local_ip)
    except OSError:
        pkt[207:211] = bytes(4)
    # BindIndex – 1
    pkt[211] = 1
    # Status2 – 0x08 = takes 15-bit Port-Addresses
    pkt[212] = 0x08
    return bytes(pkt)


def parse_artdmx(data: bytes) -> tuple[int, bytes] | None:
    """Strictly parse an ArtDMX packet.

    Returns ``(universe, dmx_bytes)`` or ``None`` if the packet is not a valid
    ArtDMX frame. The DMX length field is honored (not assumed to be 512).
    A packet can be 64 KB: one that claims more than a universe is refused.
    """
    if len(data) < 18:
        return None
    if data[:8] != ARTNET_ID:
        return None
    # OpCode is little-endian; ArtDMX == 0x5000
    opcode = data[8] | (data[9] << 8)
    if opcode != OPCODE_ARTDMX:
        return None
    # Protocol version is big-endian at bytes 10-11
    proto = (data[10] << 8) | data[11]
    if proto < ARTNET_MIN_PROTO:
        return None
    # Port-Address (universe) is little-endian, 15 bits, at bytes 14-15
    universe = (data[14] | (data[15] << 8)) & 0x7FFF
    # Length is big-endian at bytes 16-17
    length = (data[16] << 8) | data[17]
    if length > DMX_CHANNELS:
        return None
    return universe, data[18 : 18 + length]


class _ArtNetPort:
    """The open port. It hands on the DMX that arrives, and answers ArtPoll, so
    Art-Net controllers (e.g. SoundSwitch) find LedFx by themselves and nobody
    has to type in its address.

    An answer to a program that is gone gives an error on Windows, which
    read_packet copes with. A second socket for the answers would keep it away,
    but Art-Net wants them sent from this port too.
    """

    def __init__(
        self,
        sock: socket.socket,
        on_dmx: Callable[[str, int, bytes], None],
        local_ip: str,
        port: int,
    ) -> None:
        self._sock = sock
        # ask_nodes asks all of a network at once.
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        self._on_dmx = on_dmx
        self._reply = build_artpollreply(local_ip, port)
        self._replies_since = 0.0
        self._replies = 0
        # What other nodes answered, while a search for them asks.
        self._node_answers: asyncio.Queue[tuple[bytes, str]] | None = None

    def hears_nodes(self) -> bool:
        """Whether the answers of nodes on the network come to this port."""
        if self._sock.family != socket.AF_INET:
            return False
        address, port = self._sock.getsockname()
        return port == ARTNET_PORT and not IPv4Address(address).is_loopback

    async def ask_nodes(
        self, question: Question, seconds: float, on_answer: OnAnswer
    ) -> None:
        """As ask_the_network. One search at a time."""
        self._node_answers = answers = asyncio.Queue(MOST_ANSWERS)
        try:
            await ask_through(self._sock, answers.get, question, seconds, on_answer)
        finally:
            self._node_answers = None

    async def read(self) -> None:
        """Take what arrives, until cancelled. Raises OSError once the port
        gives errors only."""
        while True:
            data, sender = await read_packet(self._sock)
            try:
                self.take(data, sender)
            except Exception:  # one packet must not stop the rest
                _LOGGER.exception("DMX Input: could not use a packet")

    def close(self) -> None:
        self._sock.close()

    def take(self, data: bytes, sender: str) -> None:
        """A packet from the IP address sender."""
        if len(data) < 10 or data[:8] != ARTNET_ID:
            return
        opcode = data[8] | (data[9] << 8)
        if opcode == OPCODE_ARTPOLL:
            if self._may_reply():
                self._answer(sender)
        elif opcode == OPCODE_ARTDMX:
            parsed = parse_artdmx(data)
            if parsed is not None:
                universe, dmx = parsed
                self._on_dmx(sender, universe, dmx)
        elif opcode == OPCODE_ARTPOLLREPLY:
            answers = self._node_answers
            if answers is not None and not answers.full():
                answers.put_nowait((data, sender))

    def _answer(self, sender: str) -> None:
        try:
            self._sock.sendto(self._reply, (sender, ARTNET_PORT))
        except OSError as e:
            _LOGGER.debug("DMX Input: could not answer %s: %s", sender, e)
        else:
            _LOGGER.debug("DMX Input: ArtPoll from %s, replied", sender)

    def _may_reply(self) -> bool:
        now = time.monotonic()
        if now - self._replies_since >= 1.0:
            self._replies_since = now
            self._replies = 0
        self._replies += 1
        return self._replies <= MAX_REPLIES_PER_SECOND


def _channel(dmx: bytes, ch: int) -> int:
    """Return the value of 1-based DMX channel *ch* (0 if out of range)."""
    idx = ch - 1
    if 0 <= idx < len(dmx):
        return dmx[idx]
    return 0


def compute_dmx_mapped(
    ledfx: "LedFxCore", *, also: "DMXInput | None" = None
) -> tuple[set[str], set[str]]:
    """Cross-reference every ``dmx_input`` integration's mappings, and the
    buttons and faders that are channels of DMX, to find which virtuals and
    venues are currently targeted by DMX Input.

    also is one that is not in LedFx any more.

    Used by the virtuals/venues REST endpoints to compute a ``dmx_mapped``
    flag per item, so the frontend can only render pause controls where DMX
    actually applies.

    Returns:
        (mapped_virtual_ids, mapped_venue_ids): a tuple of sets. A venue is
        included if any mapping targets it directly by ``venue_id``, or if
        it owns a virtual targeted directly by ``virtual_id``. A virtual is
        included if any mapping targets it directly, or targets a venue it
        belongs to.
    """
    mapped_virtual_ids, mapped_venue_ids = ledfx.controls.moved_by_dmx()

    for integration in (*ledfx.integrations.values(), also):
        if isinstance(integration, DMXInput):
            virtual_ids, venue_ids = integration.mapped_ids()
            mapped_virtual_ids |= virtual_ids
            mapped_venue_ids |= venue_ids

    # Expand venue-targeted mappings to their member virtuals, and mark a
    # venue as mapped if it owns a directly-targeted virtual.
    for venue_id, cfg in ledfx.venues.list_venues().items():
        virtual_ids = cfg.virtual_ids
        if venue_id in mapped_venue_ids:
            mapped_virtual_ids.update(virtual_ids)
        elif mapped_virtual_ids.intersection(virtual_ids):
            mapped_venue_ids.add(venue_id)

    return mapped_virtual_ids, mapped_venue_ids


@contextmanager
def telling_what_dmx_maps(
    ledfx: "LedFxCore", *, deleted: "DMXInput | None" = None
) -> Generator[None, None, None]:
    """Around a change to mappings or to the virtuals of venues: say which
    virtuals and venues the DMX input controls now, or not any more. deleted
    counts as there before the change."""
    virtuals_before, venues_before = compute_dmx_mapped(ledfx, also=deleted)
    yield
    virtuals_after, venues_after = compute_dmx_mapped(ledfx)
    changed = [
        *((Resource.VIRTUAL, i) for i in sorted(virtuals_before ^ virtuals_after)),
        *((Resource.PAD_SET, i) for i in sorted(venues_before ^ venues_after)),
    ]
    for resource, changed_id in changed:
        known = (
            ledfx.virtuals.get(changed_id) is not None
            if resource == Resource.VIRTUAL
            else changed_id in ledfx.venues.list_venues()
        )
        if known:
            ledfx.events.fire_event(ResourceChangedEvent(resource, changed_id))


class DMXInput(Integration):
    """Bridge incoming Art-Net DMX onto LedFx venue overrides and virtuals."""

    beta = False

    NAME = "DMX Input"
    DESCRIPTION = (
        "Control LedFx from a DMX source (e.g. SoundSwitch via Art-Net): "
        "venue color overrides, live color passthrough, and DMX wash fixtures."
    )
    TITLE = "Lighting desk (DMX)"
    SUMMARY = "Buttons and faders of a lighting desk color your lights."

    class Config(PluginConfig):
        name: Annotated[
            str, InForms(help="What you want to call it.", advanced=True)
        ] = Field(
            "DMX Input",
            description="Name of this integration instance",
            json_schema_extra={X_REQUIRED: True},
        )
        description: Annotated[str, HIDDEN] = Field(
            "Art-Net DMX input bridge",
            description="Description of this integration",
            json_schema_extra={X_REQUIRED: True},
        )
        bind_address: Annotated[
            str,
            InForms(
                title="Listen on",
                help="An address of the computer LedFx runs on. 0.0.0.0 is all of them, and 127.0.0.1 is for programs on that computer only.",
                advanced=True,
            ),
        ] = Field(
            "0.0.0.0",
            description="Local address to listen on. Use 0.0.0.0 to accept Art-Net "
            "from any machine on the network (e.g. SoundSwitch on a separate PC). "
            "Use 127.0.0.1 to accept only from the same machine.",
            json_schema_extra={X_REQUIRED: True},
        )
        port: Annotated[
            CoercedInt,
            InForms(
                help="Art-Net uses 6454. Only one program on a computer can listen on "
                "it.",
                advanced=True,
            ),
        ] = Field(
            ARTNET_PORT,
            description="Art-Net UDP port",
            ge=1,
            le=65535,
            json_schema_extra={X_REQUIRED: True},
        )
        update_fps: Annotated[
            CoercedInt,
            InForms(
                title="Changes per second",
                help="How often LedFx applies what the desk sends, at most.",
                advanced=True,
            ),
        ] = Field(
            60,
            description="How often incoming DMX is applied to LedFx",
            ge=1,
            le=120,
        )
        # Art-Net repeats DMX that does not change only every 4 seconds; QLC+
        # does so every 2.
        stale_timeout: Annotated[
            CoercedFloat,
            InForms(
                title="Desk timeout (seconds)",
                help="0: never. Some desks only repeat themselves every 4 seconds.",
                advanced=True,
            ),
        ] = Field(
            5.0,
            description="Seconds without DMX before owned overrides are "
            "released (0 disables)",
            ge=0.0,
            le=60.0,
        )
        hold_last_look: Annotated[
            bool,
            InForms(
                title="Keep the last color when the desk stops",
                help="Otherwise the lights go back to their effects.",
            ),
        ] = Field(
            False,
            description="Keep the last look when the DMX stream stops "
            "instead of releasing it",
        )

    config = TypedConfig(Config)

    def __init__(
        self, ledfx: "LedFxCore", config: Config, active: bool, data: object
    ) -> None:
        super().__init__(ledfx, config, active, data)
        self._ledfx = ledfx
        self._mappings: list[_Mapping] = []
        # data is {"mappings": [...], "paused": bool}. The first version of this
        # integration kept a bare list of mappings.
        self._paused = False
        if isinstance(data, dict):
            self._paused = bool(data.get("paused", False))
            data = data.get("mappings")
        if isinstance(data, list):
            for stored in data:
                if isinstance(stored, dict):
                    self._mappings.append(self._from_config(stored))

        # One opens or closes the port at a time.
        self._port_lock = asyncio.Lock()
        self._port: _ArtNetPort | None = None
        self._read_task: asyncio.Task[None] | None = None
        self._update_task: asyncio.Task[None] | None = None

        self._streams: dict[int, _Stream] = {}  # by universe
        self._warned_of_second_sender_at = -math.inf

    # ------------------------------------------------------------------
    # Mapping management
    # ------------------------------------------------------------------

    @property
    @override
    def data(self) -> dict[str, object]:
        """Persisted state: mapping list plus the global pause flag."""
        return {"mappings": self.get_mappings(), "paused": self._paused}

    @property
    @override
    def stored_data(self) -> dict[str, object]:
        return self.data

    @classmethod
    @override
    def with_ids(cls, integration_id: str, data: StoredData) -> StoredData:
        # The migration gave them ids; one added to config.json by hand has none.
        return data_with_mapping_ids(integration_id, data)

    def get_mappings(self) -> list[dict[str, object]]:
        """The mappings as the editor sent them, each with its id."""
        return [mapping.stored for mapping in self._mappings]

    def stored_mappings(self) -> list[StoredMapping]:
        return [
            StoredMapping(mapping.id, mapping.stored, mapping.settings, mapping.refused)
            for mapping in self._mappings
        ]

    def stored_mapping(self, mapping_id: str) -> StoredMapping:
        """Raises NotFound when there is no such mapping."""
        return self.stored_mappings()[self._index_of(mapping_id)]

    def _index_of(self, mapping_id: str) -> int:
        for index, mapping in enumerate(self._mappings):
            if mapping.id == mapping_id:
                return index
        raise NotFound("Mapping", mapping_id)

    def _with_new_id(self, stored: dict[str, object]) -> dict[str, object]:
        taken = {mapping.id for mapping in self._mappings}
        return {**stored, "id": new_id(IdKind.DMX_MAPPING, taken)}

    def _from_config(self, stored: dict[str, object]) -> _Mapping:
        """A mapping from config.json: one that LedFx can't use stays, so it
        can be repaired in the editor. One without an id gets one, a new one
        each time: with_ids gives every mapping in config.json its id, so only
        data that did not come from there lacks it."""
        stored_id = stored.get("id")
        if not isinstance(stored_id, str) or not is_id(IdKind.DMX_MAPPING, stored_id):
            stored = self._with_new_id(stored)
        try:
            return _Mapping(stored, mapping_settings(stored))
        except ValidationError as e:
            _LOGGER.warning(
                "DMX Input: mapping '%s' does nothing, it is not valid: %s",
                stored.get("name"),
                e.errors(include_url=False, include_input=False),
            )
            return _Mapping(stored, None, refused=e)

    def create_mapping(self, stored: dict[str, object]) -> str:
        """Add a mapping and store it. Returns its id, a new one: an id in
        stored is not taken. Raises SafeMode, and ValidationError when LedFx
        can't use it."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        stored = self._with_new_id(stored)
        mapping = _Mapping(stored, mapping_settings(stored))
        with telling_what_dmx_maps(self._ledfx):
            self._mappings.append(mapping)
        self._ledfx.integrations.store_data(self.id)
        return mapping.id

    def update_mapping(self, mapping_id: str, stored: dict[str, object]) -> None:
        """Put another mapping in the place of one, under its id, and store
        it. It lets go of the lights of the old one. Raises SafeMode, NotFound
        when there is no such mapping, and ValidationError when LedFx can't use
        the new one."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        index = self._index_of(mapping_id)
        stored = {**stored, "id": mapping_id}
        replacement = _Mapping(stored, mapping_settings(stored))
        self._release_mapping(self._mappings[index])
        with telling_what_dmx_maps(self._ledfx):
            self._mappings[index] = replacement
        self._ledfx.integrations.store_data(self.id)

    def remove_mapping(self, mapping_id: str) -> None:
        """Delete a mapping, and store that. It lets go of its lights. Raises
        SafeMode, and NotFound when there is no such mapping."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        index = self._index_of(mapping_id)
        with telling_what_dmx_maps(self._ledfx):
            mapping = self._mappings.pop(index)
        self._release_mapping(mapping)
        self._ledfx.integrations.store_data(self.id)

    def mapped_ids(self) -> tuple[set[str], set[str]]:
        """The virtuals and the venues that mappings name."""
        virtual_ids: set[str] = set()
        venue_ids: set[str] = set()
        for mapping in self._mappings:
            match mapping.settings:
                case (
                    ColorSettings(virtual_id=str(virtual_id))
                    | FixtureSettings(virtual_id=str(virtual_id))
                ) if virtual_id:
                    virtual_ids.add(virtual_id)
                case (
                    TriggerSettings(venue_id=str(venue_id))
                    | ColorSettings(venue_id=str(venue_id))
                    | FixtureSettings(venue_id=str(venue_id))
                ):
                    venue_ids.add(venue_id)
        return virtual_ids, venue_ids

    @override
    def entries_for_virtual(self, virtual_id: str) -> list[str]:
        """The ids of the mappings on the virtual itself, not on its venue. When
        it is deleted they stay, and do nothing."""
        return [
            mapping.id
            for mapping in self._mappings
            if isinstance(mapping.settings, ColorSettings | FixtureSettings)
            and mapping.settings.virtual_id == virtual_id
        ]

    def get_live_dmx(self) -> dict[str, list[int]]:
        """Return the latest DMX values per universe (for monitor / learn UI)."""
        return {str(u): list(stream.dmx) for u, stream in self._streams.items()}

    @property
    def paused(self) -> bool:
        return self._paused

    def set_paused(self, paused: bool) -> None:
        """Globally mute (or unmute) this integration's DMX takeover.

        The Art-Net UDP listener keeps running and still replies to
        ArtPoll (so SoundSwitch stays "connected") — pausing only stops
        mapping dispatch. Pausing releases every mapping's currently owned
        wash/color override/venue-trigger immediately, so all target
        virtuals revert right away instead of waiting for the next
        stale-stream timeout. Unpausing needs no special action: the next
        DMX tick re-engages mappings naturally. Raises SafeMode.
        """
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        if paused == self._paused:
            return
        self._paused = paused
        if paused:
            self._release_all()
        self._ledfx.integrations.store_data(self.id)

    @override
    def on_removed(self) -> None:
        assert_loop_thread(self._ledfx.loop)
        # At once: while it stops, a virtual can leave a venue that it maps.
        with telling_what_dmx_maps(self._ledfx, deleted=self):
            pass  # it is gone already

    # ------------------------------------------------------------------
    # The search for Art-Net nodes, whose answers come to this port
    # ------------------------------------------------------------------

    def hears_nodes(self) -> bool:
        return self._port is not None and self._port.hears_nodes()

    async def ask_nodes(
        self, question: Question, seconds: float, on_answer: OnAnswer
    ) -> None:
        """As ask_the_network, through the open port: LedFx can't open it twice."""
        assert_loop_thread(self._ledfx.loop)
        port = self._port
        if port is not None:
            await port.ask_nodes(question, seconds, on_answer)
        if port is None or port is not self._port:
            # Who didn't answer isn't gone.
            raise Unavailable(
                "Searching the network",
                "DMX Input closed its port",
                told=Message(
                    "dmx_input_closed_its_port",
                    "DMX Input closed its port while LedFx was searching the network.",
                ),
            )

    # ------------------------------------------------------------------
    # Connection lifecycle
    # ------------------------------------------------------------------

    @override
    async def connect(self, msg: str | None = None) -> None:
        bind = self.config.bind_address
        port = self.config.port
        local_ip = get_local_ip() if bind == "0.0.0.0" else bind
        async with self._port_lock:
            if not self._active or self._port is not None:
                return  # switched off meanwhile, or on twice
            try:
                sock = await open_udp_port(bind, port)
            except OSError as e:
                code, reason = why_not_listening(e, bind, port)
                _LOGGER.warning("%s: %s (%s)", self.log_name, reason, e)
                self._give_up(code, reason)
                return
            self._port = _ArtNetPort(sock, self._on_dmx, local_ip, port)
            self._read_task = self._ledfx.loop.create_task(self._read(self._port))
            self._update_task = self._ledfx.loop.create_task(self._update_loop())
            await super().connect(
                f"{self.log_name} listens for Art-Net on {bind}:{port}, "
                f"and answers ArtPoll as {local_ip}"
            )

    @override
    async def deactivate(self) -> None:
        # Waits: the integration that takes this one's place after a change of
        # its settings needs the port.
        await self.deactivate_and_wait()

    @override
    async def disconnect(self, msg: str | None = None) -> None:
        async with self._port_lock:
            if self._update_task is not None:
                self._update_task.cancel()
                self._update_task = None
            if self._read_task is not None:
                self._read_task.cancel()
                await asyncio.wait([self._read_task])
                self._read_task = None
            if self._port is not None:
                self._port.close()
                self._port = None
            self._release_all()
            self._streams.clear()
            self._tell_what_it_hears()
            await super().disconnect(f"{self.log_name} stopped")

    # ------------------------------------------------------------------
    # Art-Net intake (runs on the loop thread, kept tiny)
    # ------------------------------------------------------------------

    async def _read(self, port: _ArtNetPort) -> None:
        try:
            await port.read()
        except OSError as e:
            reason = Message(
                "port_not_readable",
                "LedFx can't read from port {port} anymore.",
                port=self.config.port,
            )
            _LOGGER.warning("%s: %s (%s)", self.log_name, reason, e)
            self._give_up(TroubleCode.LOCAL, reason)
            # Not from here: disconnect waits for this task.
            start_on_loop(self._ledfx.loop, self.disconnect())

    def _on_dmx(self, source: str, universe: int, dmx: bytes) -> None:
        now = time.monotonic()
        stream = self._streams.get(universe)
        if stream is None:
            self._make_room()
            self._streams[universe] = _Stream(source, dmx, now)
            return
        if source != stream.source:
            if now - stream.heard_at < SOURCE_TIMEOUT:
                last_warning = self._warned_of_second_sender_at
                if (
                    not stream.told_of_second_source
                    and now - last_warning >= SECOND_SENDER_WARNING_EVERY
                ):
                    stream.told_of_second_source = True
                    self._warned_of_second_sender_at = now
                    _LOGGER.warning(
                        "%s: %s sends DMX for universe %s, which %s sends "
                        "already. LedFx follows the first one",
                        self.log_name,
                        source,
                        universe,
                        stream.source,
                    )
                return
            stream.source = source
            stream.told = None  # its faders may be elsewhere, and that is no move
        elif self._has_stopped(stream):
            self._tell_of_silence(universe, stream)
        stream.dmx = dmx
        stream.heard_at = now

    def _make_room(self) -> None:
        """Before a universe is added: forget the one that was silent longest
        when there are too many that no mapping uses."""
        mapped = {m.settings.universe for m in self._mappings if m.settings}
        mapped |= self._ledfx.controls.dmx_channels(PROTOCOL).keys()
        unmapped = self._streams.keys() - mapped
        if len(unmapped) >= MAX_UNMAPPED_UNIVERSES:
            oldest = min(unmapped, key=lambda u: self._streams[u].heard_at)
            del self._streams[oldest]
            self._ledfx.controls.silent(self._place_of(oldest))

    # ------------------------------------------------------------------
    # Coalesced processing loop
    # ------------------------------------------------------------------

    async def _update_loop(self) -> None:
        while True:
            await asyncio.sleep(1.0 / self.config.update_fps)
            self._process()
            self._tell_what_it_hears()

    def _tell_what_it_hears(self) -> None:
        if self._ledfx.events.may_have_listeners(
            Event.DMX_HEARD, {"integration_id": self.id}
        ):
            self._ledfx.events.fire_event(DmxHeardEvent(self.id, self.get_live_dmx()))

    def _process(self) -> None:
        """Apply the latest DMX with every mapping."""
        # Global pause: the UDP listener and update loop keep running (so
        # ArtPoll replies and DMX intake are unaffected and SoundSwitch
        # stays "connected"), but no mapping is dispatched.
        if self._paused:
            return
        for mapping in self._mappings:
            try:
                self._apply(mapping)
                mapping.failing = False
            except Exception:  # one mapping must not stop the rest
                if not mapping.failing:  # not again with every frame
                    _LOGGER.exception("DMX Input: mapping '%s' failed", mapping.name)
                mapping.failing = True
        for universe, stream in self._streams.items():
            stream.is_new = False
            self._tell_controls(universe, stream)

    def _has_stopped(self, stream: _Stream) -> bool:
        """Whether the desk was silent for too long. Always False with 0."""
        silent = time.monotonic() - stream.heard_at
        return 0 < self.config.stale_timeout < silent

    def _tell_of_silence(self, universe: int, stream: _Stream) -> None:
        """The desk has stopped: what comes next is where its faders are."""
        if stream.told is not None and not self.config.hold_last_look:
            self._ledfx.controls.silent(self._place_of(universe))
        stream.told = None

    def _tell_controls(self, universe: int, stream: _Stream) -> None:
        """Say which channels changed, of those that somebody set up or looks for."""
        controls = self._ledfx.controls
        if self._has_stopped(stream):
            self._tell_of_silence(universe, stream)
            return
        before = stream.told
        # Some programs send only the channels up to the last one that they use.
        now = stream.dmx + (before or b"")[len(stream.dmx) :]
        stream.told = now
        channels = controls.dmx_channels(PROTOCOL).get(universe, ())
        at = time.monotonic()  # as the time of the loop, which whoever looks goes by
        if before is None or stream.moves is None:
            stream.moves = Moves(now, at)
            stream.looked_at, stream.seen = at, now
            for channel in channels:
                controls.stands_at(
                    DmxKey(universe, channel, PROTOCOL), _channel(now, channel)
                )
            return
        self._look_for_moves(universe, stream, now, at)
        if now == before:
            return
        for channel in channels:
            value, last = _channel(now, channel), _channel(before, channel)
            if value != last:
                controls.heard(
                    DmxKey(universe, channel, PROTOCOL),
                    value,
                    last=last,
                    quiet_for=0.0,  # a desk sends all the time
                    source=self._place_of(universe),
                )

    def _look_for_moves(
        self, universe: int, stream: _Stream, now: bytes, at: float
    ) -> None:
        """What the channels do, for whoever looks for a fader. While nobody does, a few
        looks a second tell enough."""
        controls = self._ledfx.controls
        is_finding = controls.is_finding()
        if stream.moves is None or now == stream.seen:
            return
        if not is_finding and at - stream.looked_at < LOOK_EVERY:
            return
        stream.looked_at, stream.seen = at, now
        went_far = stream.moves.add(now, at)
        if is_finding:
            heard = Universe(PROTOCOL, universe, stream.moves)
            controls.desk_sent(self._place_of(universe), heard, went_far=went_far)

    def _place_of(self, universe: int) -> str:
        """Where its buttons and faders are, for ledfx.controls."""
        return f"{self.id}/{universe}"

    def _apply(self, mapping: _Mapping) -> None:
        settings = mapping.settings
        if settings is None:
            return
        if not settings.active:
            self._release_mapping(mapping)
            return
        stream = self._streams.get(settings.universe)
        if stream is None:
            return
        if stream.is_new:
            # A channel that is high already when LedFx starts to listen is
            # not a press of the button.
            if isinstance(settings, TriggerSettings):
                value = _channel(stream.dmx, settings.channels[0])
                mapping.triggered = value >= settings.on_threshold
            return

        # Stale-stream handling: release owned looks if the source stopped.
        if self._has_stopped(stream) and not self.config.hold_last_look:
            self._release_mapping(mapping)
            return

        match settings:
            case TriggerSettings():
                self._apply_trigger(mapping, settings, stream.dmx)
            case ColorSettings():
                self._apply_color(mapping, settings, stream.dmx)
            case FixtureSettings():
                self._apply_fixture(mapping, settings, stream.dmx)

    # ------------------------------------------------------------------
    # Per-type handlers
    # ------------------------------------------------------------------

    def _apply_trigger(
        self, mapping: _Mapping, settings: TriggerSettings, dmx: bytes
    ) -> None:
        if settings.venue_id is None or settings.pad_index is None:
            return
        if self._ledfx.venues.is_paused(settings.venue_id):
            self._release_pad(mapping)
            return
        value = _channel(dmx, settings.channels[0])
        if mapping.triggered:
            if value <= settings.off_threshold:
                self._release_pad(mapping)
        elif value >= settings.on_threshold:
            mapping.triggered = True
            try:
                mapping.pad = PadPress.make(
                    self._ledfx.venues,
                    settings.venue_id,
                    settings.pad_index,
                    by_dmx=True,
                )
            except LedFxError as e:  # no such venue or pad
                _LOGGER.warning("DMX Input: '%s' pressed no pad: %s", mapping.name, e)

    def _apply_color(
        self, mapping: _Mapping, settings: ColorSettings, dmx: bytes
    ) -> None:
        r, g, b = (_channel(dmx, channel) for channel in settings.channels[:3])
        color = f"#{r:02x}{g:02x}{b:02x}"
        targets = {v.id: v for v in self._targets(settings)}
        for virtual_id in mapping.colored.keys() - targets.keys():
            self._release_color(mapping, virtual_id)
        for virtual_id, virtual in targets.items():
            # A pad that someone presses by hand shows until the DMX changes.
            if (
                mapping.colored.get(virtual_id) != color
                or virtual.color_override is None
            ):
                virtual.follow_color(color)
                mapping.colored[virtual_id] = color

    def _apply_fixture(
        self, mapping: _Mapping, settings: FixtureSettings, dmx: bytes
    ) -> None:
        """Drive a virtual as a continuous DMX wash fixture.

        As soon as this mapping's universe is receiving data, the target
        virtual(s) are engaged as a wash fixture and driven continuously by
        the live dimmer/RGB values on every packet — a dimmer of 0 naturally
        renders solid black (rgb * 0). There is no on/off threshold gate:
        the wash is engaged unconditionally while the DMX stream is live, and
        only released back to the running effect via the stale-stream
        timeout (SoundSwitch stops sending entirely) or the mapping being
        deactivated/removed, handled by ``_release_mapping``. This avoids a
        bright "flash" of the underlying effect whenever the operator dims a
        fixture down to (near) zero.
        """
        channels = settings.channels
        dimmer = _channel(dmx, channels.dimmer) / 255.0
        rgb = (
            _channel(dmx, channels.r),
            _channel(dmx, channels.g),
            _channel(dmx, channels.b),
        )
        if not self._strobe_pulse_shows(mapping, settings, dimmer > 0.0):
            dimmer = 0.0

        targets = {v.id: v for v in self._targets(settings)}
        for virtual_id in mapping.washed - targets.keys():
            self._release_wash(mapping, virtual_id)
        for virtual_id, virtual in targets.items():
            virtual.set_dmx_wash(rgb, dimmer)
            mapping.washed.add(virtual_id)
        # Not at every packet: a desk goes on sending a wash that stays as it is.
        wash = (*rgb, dimmer)
        if targets and wash != mapping.wash and any(rgb) and dimmer > 0.0:
            self._ledfx.virtuals.ask_for_light()
        mapping.wash = wash

    def _strobe_pulse_shows(
        self, mapping: _Mapping, settings: FixtureSettings, pulse_on: bool
    ) -> bool:
        """Whether the strobe pulse that is on now is one to show.

        Real DMX fixtures each strobe on their own independent onboard
        oscillator, so multiple real fixtures visibly drift out of sync with
        each other even when fed identical DMX — whereas LedFx mirrors the
        incoming dimmer frame-perfectly, looking artificially "locked".
        ``strobe_probability`` below 1.0 draws once per pulse (the dimmer
        rising from 0) and keeps a pulse black with probability
        ``1 - strobe_probability``.
        """
        if settings.strobe_probability >= 1.0:
            return True
        if pulse_on and not mapping.strobe_pulse_on:
            # Held until the pulse's falling edge, so a single intended flash
            # isn't chopped into flicker by re-rolling every frame.
            mapping.strobe_pulse_render = random.random() < settings.strobe_probability
        mapping.strobe_pulse_on = pulse_on
        return mapping.strobe_pulse_render or not pulse_on

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _members(self, venue_id: str) -> list["Virtual"]:
        """The virtuals of a venue."""
        venue = self._ledfx.venues.list_venues().get(venue_id)
        if venue is None:
            return []
        members = (self._ledfx.virtuals.get(v) for v in venue.virtual_ids)
        return [virtual for virtual in members if virtual is not None]

    def _targets(
        self, settings: ColorSettings | FixtureSettings
    ) -> Iterator["Virtual"]:
        """Yield target virtuals for a color/fixture mapping.

        A mapping targets either a single ``virtual_id`` or every virtual in a
        ``venue_id``. A virtual that is paused, or in a venue that is paused,
        is left out however it was targeted; what a mapping holds on it is then
        released.
        """
        if settings.virtual_id:
            virtual = self._ledfx.virtuals.get(settings.virtual_id)
            if virtual is None:
                return
            virtuals = [virtual]
        elif settings.venue_id:
            virtuals = self._members(settings.venue_id)
        else:
            return
        for virtual in virtuals:
            if not self._ledfx.venues.keep_dmx_off(virtual):
                yield virtual

    def _release_mapping(self, mapping: _Mapping) -> None:
        """Let go of the lights that a mapping holds. Someone else's color on
        them stays."""
        if isinstance(mapping.settings, TriggerSettings) and mapping.triggered:
            self._release_pad(mapping)
        for virtual_id in list(mapping.colored):
            self._release_color(mapping, virtual_id)
        for virtual_id in list(mapping.washed):
            self._release_wash(mapping, virtual_id)
        mapping.wash = None

    def _release_pad(self, mapping: _Mapping) -> None:
        mapping.triggered = False
        if mapping.pad is not None:
            mapping.pad.let_go()
        mapping.pad = None

    def _release_color(self, mapping: _Mapping, virtual_id: str) -> None:
        color = mapping.colored.pop(virtual_id)
        virtual = self._ledfx.virtuals.get(virtual_id)
        if virtual is None or virtual.color_override != color:
            return
        pad_shown = self._ledfx.venues.pad_for(virtual.id)
        if pad_shown is None:
            virtual.clear_color_override()
        else:
            virtual.set_color_override(pad_shown)
        self._ledfx.virtuals.follow_pads()

    def _release_wash(self, mapping: _Mapping, virtual_id: str) -> None:
        mapping.washed.discard(virtual_id)
        virtual = self._ledfx.virtuals.get(virtual_id)
        if virtual is not None:
            virtual.clear_dmx_wash()

    def _release_all(self) -> None:
        """Release every override / takeover this integration owns."""
        for mapping in self._mappings:
            self._release_mapping(mapping)
        for universe, stream in self._streams.items():
            stream.told = None
            self._ledfx.controls.silent(self._place_of(universe))
