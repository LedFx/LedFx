"""OSC control: buttons and faders of lighting desks, show programs and phones operate
the lights.

LedFx hears messages on one port number, over UDP and TCP. ledfx.controls has what each of
them does.

Whoever can reach the port can send messages: OSC knows no login. So they can only do
what somebody set up, each limit here holds for all senders together, or each connection
gets its share of it, LedFx never answers, and nothing of a message goes into the log,
which people send along with a report."""

import asyncio
import logging
import math
import socket
import time
from collections.abc import Awaitable, Coroutine, Iterator
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Annotated, NamedTuple

from pydantic import Field
from typing_extensions import override

from ledfx.configuration.fields import HIDDEN, X_REQUIRED, CoercedInt, InForms
from ledfx.configuration.plugin import PluginConfig, TypedConfig
from ledfx.controls.controls import ControlState
from ledfx.controls.mappings import OscKey
from ledfx.events import Event, OscHeardEvent
from ledfx.integrations import Integration, Status
from ledfx.listening import open_tcp_port, open_udp_port, why_not_listening
from ledfx.loop_thread import start_on_loop
from ledfx.messages import Message, Told
from ledfx.osc_connections import Allowance, OscConnections, TooMuch
from ledfx.osc_messages import (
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
_TELL_EVERY = 1 / 10  # seconds
# Seconds in which packets gather, after the first one was read at once. Each time the
# event loop wakes up, the threads that draw the lights wait for it: at 2,000 packets a
# second, each with a wake of its own, 60 lights got half of their frames.
GATHER_FOR = 1 / 100
_MOST_TOGETHER = 500  # packets


class HeardMessage(NamedTuple):
    name: str
    value: float | None  # the newest
    times: int  # that it came
    at: datetime  # when it came last, in UTC
    did: ControlState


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

    # ---- the messages ----

    def take(self, message: OscMessage) -> None:
        """Do what somebody set up for it."""
        now = time.monotonic()
        before = self._heard.pop(message.name, None)
        if before is None:
            self._make_room()
        times = 1 if before is None else before.times + 1
        self._heard[message.name] = _Heard(message.value, now, datetime.now(UTC), times)
        quiet_for = math.inf if before is None else now - before.at
        lately = quiet_for < REPEATS_WITHIN
        self._ledfx.controls.heard(
            OscKey(message.name),
            message.value,
            last=before.value if before is not None and lately else None,
            quiet_for=quiet_for,
            source=self.id,
        )

    def _make_room(self) -> None:
        """Before a message is added: forget the one that was silent longest, of those
        that do nothing."""
        if len(self._heard) < MAX_KEPT:
            return
        is_set_up = self._ledfx.controls.is_set_up
        oldest = next((n for n in self._heard if not is_set_up(OscKey(n))), None)
        if oldest is not None:
            del self._heard[oldest]

    def live(self) -> OscLive:
        messages = tuple(
            HeardMessage(
                name,
                heard.value,
                heard.times,
                heard.at_utc,
                self._ledfx.controls.state(OscKey(name)),
            )
            for name, heard in reversed(self._heard.items())
        )
        return OscLive(
            self._udp,
            self._tcp,
            messages,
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
            self._ledfx.controls.silent(self.id)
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
