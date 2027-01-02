"""OSC control: buttons and faders of lighting desks, show programs and phones operate
the lights.

LedFx hears messages on one port number, over UDP and TCP. A mapping says what one of
them does, and ledfx.actions does it.

Whoever can reach the port can send messages: OSC knows no login. So they can only do
what somebody set up, each limit here holds for all senders together, or each connection
gets its share of it, LedFx never answers, and nothing of a message goes into the log,
which people send along with a report."""

import asyncio
import logging
import socket
import time
from collections.abc import Awaitable, Coroutine, Iterator
from datetime import UTC, datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Annotated, Literal, NamedTuple, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)
from typing_extensions import override

from ledfx.actions import Action, Brightness, Button, set_brightness
from ledfx.configuration.fields import HIDDEN, X_REQUIRED, CoercedInt, InForms
from ledfx.configuration.plugin import PluginConfig, TypedConfig
from ledfx.errors import InUse, LedFxError, NotFound, ensure_writable
from ledfx.events import Event, OscHeardEvent
from ledfx.ids import IdKind, id_pattern, new_id
from ledfx.integrations import Integration, Status
from ledfx.listening import open_tcp_port, open_udp_port, why_not_listening
from ledfx.loop_thread import assert_loop_thread, start_on_loop
from ledfx.messages import BadValue, Message, Told
from ledfx.osc_connections import Allowance, OscConnections, TooMuch
from ledfx.osc_messages import (
    MAX_NAME,
    BadFrame,
    NoFrameEnd,
    NotOsc,
    OscMessage,
    TooLarge,
    messages_in,
)
from ledfx.trouble import TroubleCode, trouble_after_failure
from ledfx.udp_reading import MAX_PACKET, read_packet

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

MAX_KEPT = 100  # messages, for the page on which one chooses what they do
# Some programs send a message again and again. Within this many seconds it is the same
# press, and the same place of a fader.
REPEATS_WITHIN = 0.5
PRESS_PAUSE = 1 / 10  # seconds from one press of a button to the next
FADER_PAUSE = 1 / 30  # the same for a fader, and for a light that follows a button
_TELL_EVERY = 1 / 10  # seconds
# Seconds in which packets gather, after the first one was read at once. Each time the
# event loop wakes up, the threads that draw the lights wait for it: at 2,000 packets a
# second, each with a wake of its own, 60 lights got half of their frames.
GATHER_FOR = 1 / 100
_MOST_TOGETHER = 500  # packets

_FaderValue = Annotated[float, Field(ge=-1e9, le=1e9)]


def _without_what_cannot_be_seen(message: str) -> str:
    """Such as a line break: LedFx doesn't read a message that has one."""
    return "".join(filter(str.isprintable, message)).strip()


MessageName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=MAX_NAME, pattern="^/"),
    AfterValidator(_without_what_cannot_be_seen),
]


class OscMappingSettings(BaseModel):
    """What one message does."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    message: MessageName = Field(
        description="The address, and behind it the texts that come with it, each after "
        "a space: /1/push1, or /13.13.1.6.1 Flash"
    )
    active: bool = True
    action: Action = Field(discriminator="type")
    dark_at: _FaderValue = Field(
        0.0,
        description="What a fader sends at 0%. It can be more than at 100%. Only the "
        "brightness reads it",
    )
    full_at: _FaderValue = Field(1.0, description="What a fader sends at 100%")

    @model_validator(mode="after")
    def _has_a_range(self) -> Self:
        if self.dark_at == self.full_at:
            raise BadValue(
                Message(
                    "osc_fader_without_a_range",
                    "A fader can't send the same number at 0% and at 100%",
                )
            )
        return self


class OscMapping(OscMappingSettings):
    """What one message does, as LedFx stores it."""

    id: str = Field(pattern=id_pattern(IdKind.OSC_MAPPING))


class Outcome(StrEnum):
    """What a message did last."""

    NOT_SET_UP = "not_set_up"  # no mapping has it
    SWITCHED_OFF = "switched_off"  # its mapping is
    NOTHING = "nothing"  # nothing yet, as it was only let go, say
    DONE = "done"
    FAILED = "failed"


class HeardMessage(NamedTuple):
    name: str
    value: float | None  # the newest
    times: int  # that it came
    at: datetime  # when it came last, in UTC
    outcome: Outcome
    why: Told | None  # it failed


class PortState(NamedTuple):
    listens: bool
    why_not: Told | None  # None while the integration is off, too


_CLOSED = PortState(False, None)


class OscLive(NamedTuple):
    """What it hears now."""

    udp: PortState
    tcp: PortState
    messages: tuple[HeardMessage, ...]  # newest first
    unreadable: int  # packets, and connections that LedFx ended
    left_out: int  # packets over UDP that were too many
    # The last thing over TCP was OSC without an end between its messages.
    tcp_without_frames: bool


class _Heard(NamedTuple):
    value: float | None
    at: float  # by time.monotonic
    at_utc: datetime
    times: int


_Wanted = float | Literal["press", "let_go"]


class _Control:
    """A mapping, and the button or the fader that sends its message. It does one thing
    at a time, and then waits a moment."""

    def __init__(self, ledfx: "LedFxCore", mapping: OscMapping) -> None:
        self._ledfx = ledfx
        self.mapping = mapping
        self.why_failed: Told | None = None
        self.has_worked = False
        action = mapping.action
        self._button = None if isinstance(action, Brightness) else Button(ledfx, action)
        self._follows = getattr(action, "when_pressed", None) == "follow"
        self._is_held = False  # and something follows it
        self._task: asyncio.Task[None] | None = None
        self._next: _Wanted | None = None

    @property
    def outcome(self) -> Outcome:
        if not self.mapping.active:
            return Outcome.SWITCHED_OFF
        if self.why_failed is not None:
            return Outcome.FAILED
        return Outcome.DONE if self.has_worked else Outcome.NOTHING

    def is_working(self) -> bool:
        return self._task is not None

    def take(self, value: float | None, before: _Heard | None, now: float) -> None:
        """A message came. before: the same one the last time."""
        if not self.mapping.active:
            return
        lately = before is not None and now - before.at < REPEATS_WITHIN
        last = before.value if before is not None and lately else None
        if self._button is None:
            if value is not None and value != last:
                self._want(self._share_at(value))
        elif value == 0:
            if self._follows and value != last:
                self._want("let_go")
        elif value is None or not last:
            self._want("press")

    def _share_at(self, value: float) -> float:
        mapping = self.mapping
        share = (value - mapping.dark_at) / (mapping.full_at - mapping.dark_at)
        return min(1.0, max(0.0, share))

    def _want(self, wanted: _Wanted) -> None:
        if self._task is None:
            self._task = self._ledfx.loop.create_task(self._work(wanted))
        elif self._follows or self._button is None:
            self._next = wanted  # the newest counts
        # Else it is at work on the last press.

    async def _work(self, wanted: _Wanted | None) -> None:
        pause = FADER_PAUSE if self._follows or self._button is None else PRESS_PAUSE
        while wanted is not None:
            await self._do(wanted)
            await asyncio.sleep(pause)
            wanted, self._next = self._next, None
        self._task = None

    async def _do(self, wanted: _Wanted) -> None:
        action = self.mapping.action
        try:
            if wanted == "let_go":
                self.let_go()
                return  # the press says whether it worked
            if isinstance(action, Brightness):
                assert isinstance(wanted, float)
                set_brightness(self._ledfx, action, wanted)
            elif self._button is not None:
                await self._button.press()
                self._is_held = self._follows
        except LedFxError as error:
            self.why_failed = error.told
        except Exception:
            _LOGGER.exception("OSC control: an action failed: %s", action.type)
            self.why_failed = Message(
                "osc_action_failed", "An error in LedFx. Its log says more."
            )
        else:
            self.why_failed = None
            self.has_worked = True

    def let_go(self) -> None:
        self._is_held = False
        if self._button is not None:
            self._button.let_go()

    def end(self) -> None:
        """It does nothing more, and nothing follows it any longer."""
        if self._task is not None:
            self._task.cancel()
            self._task = None
        self._next = None
        if self._is_held:
            self.let_go()


def _packets_waiting(sock: socket.socket) -> Iterator[bytes]:
    for _ in range(_MOST_TOGETHER):
        try:
            yield sock.recv(MAX_PACKET)
        except OSError:  # there are no more, or read_packet says what is wrong
            return


class OSCControl(Integration):
    beta = False

    NAME = "OSC control"
    DESCRIPTION = "Operate the lights with OSC messages, over UDP and TCP."
    TITLE = "OSC control"
    SUMMARY = (
        "Buttons and faders of a lighting desk, a phone or a show program operate your "
        "lights."
    )

    class Config(PluginConfig):
        name: Annotated[
            str, InForms(help="What you want to call it.", advanced=True)
        ] = Field(
            "OSC control",
            description="Name of this integration instance",
            json_schema_extra={X_REQUIRED: True},
        )
        description: Annotated[str, HIDDEN] = Field(
            "OSC control",
            description="Description of this integration",
            json_schema_extra={X_REQUIRED: True},
        )
        # Companion proposes it. LedFx's own OSC lights send to 9000.
        port: Annotated[
            CoercedInt,
            InForms(
                help="Enter this number in the program that sends. Only one program on a "
                "computer can listen on it.",
            ),
        ] = Field(
            8000,
            description="The port to listen on, for UDP and for TCP",
            ge=1,
            le=65535,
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
            description="Local address to listen on. Use 0.0.0.0 to accept messages "
            "from any machine on the network, and 127.0.0.1 to accept them only from the "
            "same machine.",
            json_schema_extra={X_REQUIRED: True},
        )

    config = TypedConfig(Config)

    def __init__(
        self, ledfx: "LedFxCore", config: Config, active: bool, data: object
    ) -> None:
        super().__init__(ledfx, config, active, data)
        self._ledfx = ledfx
        self._controls: list[_Control] = []
        self._not_read: list[object] = []  # of data, see _load
        self._load(data)

        # One opens or closes the port at a time.
        self._port_lock = asyncio.Lock()
        self._tasks: list[asyncio.Task[None]] = []
        self._udp_sock: socket.socket | None = None
        self._connections: OscConnections | None = None
        self._udp = self._tcp = _CLOSED

        self._over_udp = Allowance()
        self._heard: dict[str, _Heard] = {}  # oldest first
        self._unreadable = 0
        self._left_out = 0
        self._tcp_without_frames = False

    # ---- the mappings ----

    def _load(self, data: object) -> None:
        mappings = data.get("mappings") if isinstance(data, dict) else None
        for stored in mappings if isinstance(mappings, list) else ():
            try:
                mapping = OscMapping.model_validate(stored)
                self._check_not_taken(mapping)
            except (ValidationError, InUse):
                # A later LedFx can have stored it. It stays in config.json.
                self._not_read.append(stored)
            else:
                self._controls.append(_Control(self._ledfx, mapping))
        if self._not_read:
            _LOGGER.warning(
                "OSC control: LedFx can't use %s of the stored messages",
                len(self._not_read),
            )

    @property
    @override
    def data(self) -> dict[str, object]:
        stored = [mapping.model_dump(mode="json") for mapping in self.mappings()]
        return {"mappings": [*stored, *self._not_read]}

    @property
    @override
    def stored_data(self) -> dict[str, object]:
        return self.data

    def mappings(self) -> list[OscMapping]:
        return [control.mapping for control in self._controls]

    def mapping(self, mapping_id: str) -> OscMapping:
        """Raises NotFound when there is no such mapping."""
        return self._controls[self._index_of(mapping_id)].mapping

    def _index_of(self, mapping_id: str) -> int:
        for index, mapping in enumerate(self.mappings()):
            if mapping.id == mapping_id:
                return index
        raise NotFound("Mapping", mapping_id)

    def _check_not_taken(self, mapping: OscMapping) -> None:
        """Raises InUse when another mapping has the message."""
        other = self._control_of(mapping.message)
        if other is not None and other.mapping.id != mapping.id:
            raise InUse(
                Message(
                    "osc_message_taken",
                    "This message already does something else",
                ),
                "osc_mapping",
                other.mapping.id,
                loc=("body", "message"),
            )

    def _control_of(self, message: str) -> _Control | None:
        for control in self._controls:
            if control.mapping.message == message:
                return control
        return None

    def create_mapping(
        self,
        message: str,
        action: Action,
        *,
        active: bool = True,
        dark_at: float = 0.0,
        full_at: float = 1.0,
    ) -> OscMapping:
        """Have a message do something, and store that. Raises SafeMode, and InUse when
        it does something already."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        taken = {mapping.id for mapping in self.mappings()}
        mapping = OscMapping(
            id=new_id(IdKind.OSC_MAPPING, taken),
            message=message,
            active=active,
            action=action,
            dark_at=dark_at,
            full_at=full_at,
        )
        self._check_not_taken(mapping)
        self._controls.append(_Control(self._ledfx, mapping))
        self._ledfx.integrations.store_data(self.id)
        return mapping

    def update_mapping(self, mapping: OscMapping) -> None:
        """Put mapping in the place of the one with its id, and store it. Raises
        SafeMode, NotFound, and InUse when another one has its message."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        index = self._index_of(mapping.id)
        self._check_not_taken(mapping)
        self._controls[index].end()
        self._controls[index] = _Control(self._ledfx, mapping)
        self._ledfx.integrations.store_data(self.id)

    def remove_mapping(self, mapping_id: str) -> None:
        """Delete a mapping, and store that. Raises SafeMode and NotFound."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        self._controls.pop(self._index_of(mapping_id)).end()
        self._ledfx.integrations.store_data(self.id)

    # ---- the messages ----

    def take(self, message: OscMessage) -> None:
        """Do what somebody set up for it."""
        now = time.monotonic()
        before = self._heard.pop(message.name, None)
        control = self._control_of(message.name)
        if before is None:
            self._make_room()
        times = 1 if before is None else before.times + 1
        self._heard[message.name] = _Heard(message.value, now, datetime.now(UTC), times)
        if control is not None:
            control.take(message.value, before, now)

    def _make_room(self) -> None:
        """Before a message is added: forget the one that was silent longest, of those
        that do nothing."""
        if len(self._heard) < MAX_KEPT:
            return
        set_up = {mapping.message for mapping in self.mappings()}
        oldest = next((name for name in self._heard if name not in set_up), None)
        if oldest is not None:
            del self._heard[oldest]

    def is_working(self) -> bool:
        """Whether a message is still doing something."""
        return any(control.is_working() for control in self._controls)

    def live(self) -> OscLive:
        controls = {control.mapping.message: control for control in self._controls}
        messages: list[HeardMessage] = []
        for name, heard in reversed(self._heard.items()):
            control = controls.get(name)
            messages.append(
                HeardMessage(
                    name,
                    heard.value,
                    heard.times,
                    heard.at_utc,
                    Outcome.NOT_SET_UP if control is None else control.outcome,
                    None if control is None else control.why_failed,
                )
            )
        return OscLive(
            self._udp,
            self._tcp,
            tuple(messages),
            self._unreadable,
            self._left_out,
            self._tcp_without_frames,
        )

    async def _tell_now_and_then(self) -> None:
        while True:
            await asyncio.sleep(_TELL_EVERY)
            self._tell_what_it_hears()

    def _tell_what_it_hears(self) -> None:
        if self._ledfx.events.may_have_listeners(
            Event.OSC_HEARD, {"integration_id": self.id}
        ):
            self._ledfx.events.fire_event(OscHeardEvent(self.id, self.live()))

    # ---- the port ----

    @override
    async def connect(self, msg: str | None = None) -> None:
        bind, port = self.config.bind_address, self.config.port
        async with self._port_lock:
            if not self._active or self._tasks:
                return  # switched off meanwhile, or on twice
            udp, udp_trouble = await self._opened(open_udp_port(bind, port))
            tcp, tcp_trouble = await self._opened(open_tcp_port(bind, port))
            if not self._active:  # switched off meanwhile, and nobody may be waiting
                for sock in (udp, tcp):
                    if sock is not None:
                        sock.close()
                return
            self._udp = PortState(udp is not None, udp_trouble and udp_trouble[1])
            self._tcp = PortState(tcp is not None, tcp_trouble and tcp_trouble[1])
            for name, trouble in (("UDP", udp_trouble), ("TCP", tcp_trouble)):
                if trouble is not None:
                    _LOGGER.warning(
                        "%s does not listen for %s: %s", self.log_name, name, trouble[1]
                    )
            if udp_trouble is not None and tcp_trouble is not None:
                self._give_up(*udp_trouble)
                self._tell_what_it_hears()
                return
            if udp is not None:
                self._udp_sock = udp
                self._start(self._read_udp(udp))
            if tcp is not None:
                self._connections = OscConnections(
                    tcp, self.read_tcp, self._on_hang_up, self._on_tcp_trouble
                )
                self._start(self._connections.serve())
            self._start(self._tell_now_and_then())
            await super().connect(f"{self.log_name} listens for OSC on {bind}:{port}")

    async def _opened(
        self, opening: Awaitable[socket.socket]
    ) -> tuple[socket.socket | None, tuple[TroubleCode, Told] | None]:
        try:
            return await opening, None
        except OSError as error:
            _LOGGER.debug("%s: %s", self.log_name, error)
            return None, why_not_listening(
                error, self.config.bind_address, self.config.port
            )

    def _start(self, work: Coroutine[object, object, None]) -> None:
        self._tasks.append(self._ledfx.loop.create_task(work))

    @override
    async def deactivate(self) -> None:
        # Waits: the integration that takes this one's place after a change of its
        # settings needs the port.
        await self.deactivate_and_wait()

    @override
    async def disconnect(self, msg: str | None = None) -> None:
        async with self._port_lock:
            for task in self._tasks:
                task.cancel()
            if self._tasks:
                await asyncio.wait(self._tasks)
                self._tasks.clear()
            if self._udp_sock is not None:
                self._udp_sock.close()
                self._udp_sock = None
            if self._connections is not None:
                await self._connections.close()
                self._connections = None
            for control in self._controls:
                control.end()
            heard = sum(message.times for message in self._heard.values())
            stopped = (
                f"{self.log_name} stopped. Messages: {heard}, not readable: "
                f"{self._unreadable}, left out: {self._left_out}"
            )
            self._heard.clear()
            self._unreadable = self._left_out = 0
            self._tcp_without_frames = False
            if not self._active:  # else both broke, and why stays
                self._udp = self._tcp = _CLOSED
            self._tell_what_it_hears()
            await super().disconnect(stopped)

    def _broken(self, error: OSError) -> PortState:
        reason = Message(
            "port_not_readable",
            "LedFx can't read from port {port} anymore.",
            port=self.config.port,
        )
        _LOGGER.warning("%s: %s (%s)", self.log_name, reason, error)
        return PortState(False, reason)

    def _say_if_deaf(self, why: PortState) -> None:
        if self._udp.listens or self._tcp.listens or why.why_not is None:
            return
        if self._connections is not None:  # TCP is tried again
            trouble = trouble_after_failure(
                self._trouble, why.why_not, TroubleCode.LOCAL
            )
            self._set_state(Status.CONNECTING, trouble)
            return
        self._give_up(TroubleCode.LOCAL, why.why_not)
        # Not from here: disconnect waits for this task.
        start_on_loop(self._ledfx.loop, self.disconnect())

    async def _read_udp(self, sock: socket.socket) -> None:
        try:
            while True:
                packet, _sender = await read_packet(sock)
                self.read_udp(packet)
                for packet in _packets_waiting(sock):
                    self.read_udp(packet)
                await asyncio.sleep(GATHER_FOR)
        except OSError as error:
            self._udp = self._broken(error)
            self._say_if_deaf(self._udp)

    def _on_tcp_trouble(self, error: OSError | None) -> None:
        """None: it is over."""
        if error is not None:
            self._tcp = self._broken(error)
            self._say_if_deaf(self._tcp)
            return
        self._tcp = PortState(True, None)
        self._show_connected(True)
        _LOGGER.info("%s listens for TCP again", self.log_name)

    def read_udp(self, packet: bytes) -> None:
        """Leaves out what is too much: the newest value of a fader comes again, and a
        queue would only make all of it late."""
        if self._over_udp.is_used_up():
            self._left_out += 1
        else:
            self._read(packet, self._over_udp)

    def read_tcp(self, packet: bytes, allowance: Allowance) -> bool:
        is_osc = self._read(packet, allowance)
        if is_osc:
            self._tcp_without_frames = False
        return is_osc

    def _on_hang_up(self, error: BadFrame | TooMuch) -> None:
        if isinstance(error, TooMuch):
            self._left_out += 1
            return
        self._unreadable += 1
        self._tcp_without_frames = isinstance(error, NoFrameEnd)

    def _read(self, packet: bytes, allowance: Allowance) -> bool:
        """Returns whether it is OSC."""
        try:
            messages = messages_in(packet)
        except NotOsc as error:
            self._unreadable += 1
            allowance.use(1, 0 if isinstance(error, TooLarge) else len(packet))
            return False
        allowance.use(len(messages), len(packet))
        for message in messages:
            try:
                self.take(message)
            except Exception as error:  # noqa: BLE001 - it must not stop the rest
                # Without its text, which can have the message in it.
                _LOGGER.error(
                    "%s could not use a message: %s",
                    self.log_name,
                    type(error).__name__,
                )
        return True
