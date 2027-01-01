"""Lets WLED's own sound effects follow what LedFx hears, over WLED's audio sync.

A WLED keeps the last sound that it was told, however long ago that was. So when the
sound ends, or LedFx stops sending for another reason, it tells the WLEDs of the
silence before it says no more.
"""

import asyncio
import logging
import socket
import sys
import time
from collections import Counter
from collections.abc import Callable, Collection, Sequence
from contextlib import suppress
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Interface
from typing import TYPE_CHECKING, Annotated, Literal, NamedTuple

from pydantic import Field
from typing_extensions import override

from ledfx.configuration.fields import (
    HIDDEN,
    X_REQUIRED,
    CoercedInt,
    DeviceId,
    FromSource,
    InForms,
)
from ledfx.configuration.plugin import PluginConfig, TypedConfig
from ledfx.devices.addresses import Host, address_text, look_up
from ledfx.devices.output_supervisor import OutputNotReady
from ledfx.devices.wled import WLEDDevice
from ledfx.effects.audio import AudioAnalysisSource
from ledfx.errors import Conflict, NotFound, NotReady
from ledfx.events import (
    DeviceGeometryChangedEvent,
    Event,
    GlobalPauseEvent,
    Resource,
    ResourceChangedEvent,
)
from ledfx.integrations import Integration, Status, StoredData
from ledfx.loop_thread import call_on_loop
from ledfx.messages import Message, Sentence, Told
from ledfx.sound_watch import SoundWatch
from ledfx.trouble import TroubleCode, trouble_after_failure
from ledfx.udp_reading import read_packet_and_port
from ledfx.utils import WLED, WLEDNoAnswer, own_networks
from ledfx.wled_audio_reactive import (
    ANOTHER_WLED,
    NEEDS_RESTART,
    NO_ANSWER,
    NO_SOUND_EFFECTS,
    RESTARTING,
    CannotSetUp,
    LockedWithPin,
    NotRestarted,
    NotSeenAgain,
    Reading,
    SettingChange,
    UnknownSettings,
    WledSetUp,
    filled_in_page,
    read,
    set_up,
)
from ledfx.wled_effects import WledEffects, choose_effect, read_effects
from ledfx.wled_sound import (
    SILENCE,
    WLED_SOUND_GROUP,
    WLED_SOUND_PORT,
    WledSound,
    is_wled_sound,
)

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

# How often it looks up the addresses again, and whether another device sends too.
LOOK_AGAIN_SECONDS = 15.0
# The silence is told more than once, as Wi-Fi loses packets.
SILENCE_PAUSES_SECONDS = (0.05, 0.05)
# Another device counts as sending once it did so for this long, and until it has not
# for this long. A LedFx that is being switched off sends a few last packets.
OTHER_SENDS_AFTER_SECONDS = 2.0
OTHER_GONE_AFTER_SECONDS = 5.0
# A network that takes none of this many packets in a row takes none at all.
REFUSED_PACKETS = 40
# How often it asks each chosen WLED whether it can follow the sound.
ASK_AGAIN_SECONDS = 30.0
# A WLED that LedFx has sent to for this long, and that is on for this long, should
# say that it gets the sound: after its start it opens the port within 15 seconds.
HEARS_WITHIN_SECONDS = 5.0
STARTED_WITHIN_SECONDS = 20


class _Destination(NamedTuple):
    to: IPv4Address
    # For the multicast group: this computer's address on the network it goes out to.
    own_address: IPv4Address | None = None


class _Sender:
    """Sends packets to every destination."""

    def __init__(self, port: int) -> None:
        self.destinations: list[_Destination] = []
        # Since when each has been told of sound, and of no silence.
        self.told_sound_since: dict[_Destination, float] = {}
        # This computer's. Asking the system for them with each packet would hold up
        # the drawing.
        self.own_addresses: frozenset[IPv4Address] = frozenset()
        self._port = port
        self._refused_in_a_row: Counter[_Destination] = Counter()
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._socket.setblocking(False)
        # Now, as is_from_here asks for the port. nosem: py/bind-socket-all-network-interfaces
        self._socket.bind(("", 0))
        self._own_port: int = self._socket.getsockname()[1]

    def send_sound(self, packet: bytes) -> None:
        now = time.monotonic()
        for destination in self.destinations:
            if self._send(destination, packet):
                self.told_sound_since.setdefault(destination, now)

    def send_silence(self, destinations: Collection[_Destination]) -> None:
        for destination in destinations:
            self._send(destination, SILENCE)

    def _send(self, destination: _Destination, packet: bytes) -> bool:
        """Whether this computer could send it."""
        try:
            self._send_to(destination, packet)
        except OSError as error:
            self._refused_in_a_row[destination] += 1
            if self._refused_in_a_row[destination] == 1:  # not with every packet
                _LOGGER.warning(
                    "Could not send the sound to %s: %s", destination.to, error
                )
            return False
        del self._refused_in_a_row[destination]
        return True

    def unreachable(self) -> set[_Destination]:
        """Those to which this computer can send nothing."""
        return {
            destination
            for destination in self.destinations
            if self._refused_in_a_row[destination] >= REFUSED_PACKETS
        }

    def try_all_again(self) -> None:
        self._refused_in_a_row.clear()

    def _send_to(self, destination: _Destination, packet: bytes) -> None:
        if destination.own_address is not None:
            self._socket.setsockopt(
                socket.IPPROTO_IP,
                socket.IP_MULTICAST_IF,
                destination.own_address.packed,
            )
        self._socket.sendto(packet, (str(destination.to), self._port))

    def is_from_here(self, address: str, port: int) -> bool:
        return port == self._own_port and self.is_this_computer(address)

    def is_this_computer(self, address: str) -> bool:
        ip = IPv4Address(address)
        return ip.is_loopback or ip in self.own_addresses

    def close(self) -> None:
        self._socket.close()


@dataclass
class _OtherSender:
    address: str
    port: int
    since: float
    last_heard: float


class _OtherSenders:
    """Hears whether another device sends to all WLEDs on the same port."""

    def __init__(self, port: int, is_own: Callable[[str, int], bool]) -> None:
        self._is_own = is_own
        self._latest: _OtherSender | None = None
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self._socket.setblocking(False)
            # Another LedFx on this computer listens there too.
            self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if sys.platform == "darwin":
                self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            # The group is heard on each network. nosem: py/bind-socket-all-network-interfaces
            self._socket.bind(("", port))
        except OSError:
            self._socket.close()
            raise

    def join(self, networks: list[IPv4Interface]) -> None:
        for network in networks:
            with suppress(OSError):  # joined already, or the network is gone
                self._socket.setsockopt(
                    socket.IPPROTO_IP,
                    socket.IP_ADD_MEMBERSHIP,
                    WLED_SOUND_GROUP.packed + network.ip.packed,
                )

    async def listen(self) -> None:
        """Until cancelled. Raises OSError once the port gives errors only."""
        while True:
            data, address, port = await read_packet_and_port(self._socket)
            if is_wled_sound(data) and not self._is_own(address, port):
                self._heard(address, port)

    def _heard(self, address: str, port: int) -> None:
        now = time.monotonic()
        latest = self._latest
        if latest is None or not self._is_there(latest, now):
            self._latest = _OtherSender(address, port, since=now, last_heard=now)
        elif (latest.address, latest.port) == (address, port):
            latest.last_heard = now

    def _is_there(self, sender: _OtherSender, now: float) -> bool:
        return now - sender.last_heard < OTHER_GONE_AFTER_SECONDS

    def sender(self) -> _OtherSender | None:
        """The one that sends now, if any."""
        latest = self._latest
        if latest is None or not self._is_there(latest, time.monotonic()):
            return None
        if latest.last_heard - latest.since < OTHER_SENDS_AFTER_SECONDS:
            return None
        return latest

    def close(self) -> None:
        self._socket.close()


WledState = Literal[
    "ready",
    "lit_by_ledfx",
    "off",
    "not_receiving",
    "other_port",
    "not_hearing",
    "no_sound_effects",
    "unknown_settings",
    "cannot_set_up",
    "locked",
    "no_answer",
    "restarting",
    "not_checked",
]


@dataclass(frozen=True)
class ChosenWled:
    """Whether one of the chosen WLEDs can follow the sound, and why not. told is for
    people. changes is what set_up_wled would change in its settings."""

    device_id: str
    state: WledState
    told: Told
    lit_by_ledfx: bool
    changes: Sequence[SettingChange] = ()

    @property
    def reason(self) -> str:
        """The sentence, in English."""
        return str(self.told)


@dataclass(frozen=True)
class _Finding:
    """What the last look at a WLED found, whether LedFx lights it or not."""

    state: WledState
    told: Told
    changes: Sequence[SettingChange] = ()


_NOT_CHECKED = _Finding(
    "not_checked",
    Message("wled_not_checked_yet", "LedFx hasn't checked this WLED yet."),
)
_NOT_LOOKING = _Finding(
    "not_checked",
    Message(
        "wled_checked_once_on",
        "LedFx checks this WLED once the integration is switched on.",
    ),
)
_READY = _Finding(
    "ready",
    Message("wled_follows_sound", "This WLED follows the sound that LedFx hears."),
)
_NO_ANSWER = _Finding("no_answer", NO_ANSWER())
_RESTARTING = _Finding("restarting", RESTARTING())
_ANOTHER_ANSWERS = _Finding("no_answer", ANOTHER_WLED())
_NEEDS_RESTART = _Finding("not_hearing", NEEDS_RESTART())
_CANNOT_SEND = _Finding(
    "not_hearing",
    Message("wled_not_reachable", "This computer can't send to this WLED."),
)
_LIT_BY_LEDFX = Sentence(
    "wled_lit_by_light",
    "LedFx is lighting this WLED with \"{light}\", so the WLED's own effects don't show. "
    "They come back once LedFx stops.",
)


def _what_is_wrong_first(changes: Sequence[SettingChange]) -> tuple[WledState, Message]:
    """Of the settings that have to change."""
    first = changes[0]
    if first.setting == "enabled":
        return "off", Message(
            "wled_sound_switched_off", "AudioReactive is switched off in this WLED."
        )
    if first.setting == "mode":
        return "not_receiving", Message(
            "wled_not_receiving_sound", "This WLED is not set to receive sound."
        )
    return "other_port", Message(
        "wled_on_other_port",
        "This WLED listens on port {wled_port}, but LedFx sends on port {port}.",
        wled_port=first.now,
        port=first.then,
    )


async def _wait_for(event: asyncio.Event, seconds: float) -> None:
    """At most this long."""
    with suppress(TimeoutError):
        async with asyncio.timeout(seconds):
            await event.wait()
    event.clear()


class WledAudioSync(Integration):
    """Sends what LedFx hears to WLEDs, for their own sound effects"""

    beta = False

    NAME = "WLED Audio Sync"
    DESCRIPTION = "WLED's own sound effects follow what LedFx hears"
    TITLE = "Sound for WLED"
    SUMMARY = (
        "WLED's own sound effects follow what LedFx hears, even on a WLED without a "
        "microphone."
    )

    class Config(PluginConfig):
        name: Annotated[
            str, InForms(help="What you want to call it.", advanced=True)
        ] = Field(
            "Sound for WLED",
            description="Name of this integration instance",
            json_schema_extra={X_REQUIRED: True},
        )
        description: Annotated[str, HIDDEN] = Field(
            "Sends what LedFx hears to WLED's sound effects",
            description="Description of this integration",
            json_schema_extra={X_REQUIRED: True},
        )
        send_to: Annotated[
            Literal["all", "chosen"],
            InForms(
                title="Send to",
                labels={
                    "all": "All WLEDs in the network",
                    "chosen": "The WLEDs that I choose",
                },
                help="All: every WLED on your network that is set to receive.",
            ),
        ] = Field("all", description="Which WLEDs get the sound")
        device_ids: Annotated[
            list[
                Annotated[
                    DeviceId,
                    Field(min_length=1, max_length=128),
                    FromSource("devices", types=("wled",)),
                ]
            ],
            InForms(title="WLEDs", help="Only if you choose the WLEDs yourself."),
        ] = Field(
            list[DeviceId](),
            description="The WLEDs to send to, by the ids of their devices",
            max_length=100,
        )
        port: Annotated[
            CoercedInt,
            InForms(
                help="Where the WLEDs listen. It's 11988 unless you've changed it. "
                "Only one device may send on a port: with two, the lights jump between "
                "them.",
                advanced=True,
            ),
        ] = Field(
            WLED_SOUND_PORT,
            description="UDP port of WLED's audio sync",
            ge=1,
            le=65535,
        )

    config = TypedConfig(Config)

    def __init__(
        self, ledfx: "LedFxCore", config: Config, active: bool, data: StoredData | None
    ) -> None:
        super().__init__(ledfx, config, active, data)
        # One connects or disconnects at a time.
        self._lock = asyncio.Lock()
        self._sender: _Sender | None = None
        self._others: _OtherSenders | None = None
        self._found: dict[Host, IPv4Address] = {}
        self._tasks: list[asyncio.Task[None]] = []
        self._stop_listeners: list[Callable[[], None]] = []
        self._saying_silence: asyncio.Task[None] | None = None
        self._shown_unreachable: set[_Destination] = set()

        # Each with the address that its device had: see _finding.
        self._findings: dict[DeviceId, tuple[Host | None, _Finding]] = {}
        self._missed: set[DeviceId] = set()  # did not answer when last asked
        self._being_set_up: set[DeviceId] = set()
        # When, for those that then ignored that they should restart.
        self._saved_without_restart: dict[DeviceId, float] = {}
        self._look_now = asyncio.Event()
        self._ask_now = asyncio.Event()

        self._listens = False
        self._audio: AudioAnalysisSource | None = None
        self._sound = SoundWatch(self._on_sound_changed)
        self._wled_sound = WledSound()

    @override
    async def connect(self, msg: str | None = None) -> None:
        async with self._lock:
            if self._active and self._sender is None:
                self._start()

    def _start(self) -> None:
        self._findings = {}
        self._shown_unreachable = set()
        self._sender = _Sender(self.config.port)
        events = self._ledfx.events
        self._stop_listeners = [
            events.add_listener(self._on_pause, Event.GLOBAL_PAUSE),
            events.add_listener(self._on_device_change, Event.DEVICE_GEOMETRY_CHANGED),
        ]
        self._tasks = [
            asyncio.create_task(self._keep_looking(self._sender)),
            asyncio.create_task(self._keep_asking()),
        ]
        try:
            self._others = _OtherSenders(self.config.port, self._sender.is_from_here)
        except OSError as error:
            # It sends all the same.
            _LOGGER.info("%s can't tell whether others send: %s", self.log_name, error)
        else:
            self._tasks.append(asyncio.create_task(self._hear_others(self._others)))

    @override
    async def disconnect(self, msg: str | None = None) -> None:
        async with self._lock:
            await self._stop()
            await super().disconnect(msg)

    async def _stop(self) -> None:
        self._listen(False)
        for stop in self._stop_listeners:
            stop()
        self._stop_listeners = []
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            await asyncio.wait(self._tasks)
            self._tasks = []
        if self._others is not None:
            self._others.close()
            self._others = None
        self._say_silence()
        if self._saying_silence is not None:
            await asyncio.wait([self._saying_silence])
        if self._sender is not None:
            self._sender.close()
            self._sender = None

    # ---- where to send, and whether that works ----------------------------

    async def _keep_looking(self, sender: _Sender) -> None:
        while True:
            networks = own_networks()
            own_addresses = frozenset(network.ip for network in networks)
            if own_addresses != sender.own_addresses:
                sender.own_addresses = own_addresses
                sender.try_all_again()
            if self._others is not None:
                self._others.join(networks)
            if self.config.send_to == "chosen":
                await self._look_up_addresses()
                # Two devices can be one WLED.
                destinations = [
                    _Destination(ip)
                    for ip in {self._address_of(id) for id in self._chosen()}
                    if ip is not None
                ]
            else:
                # This computer can be on one network twice, by cable and Wi-Fi.
                once_each = {each.network: each.ip for each in networks}
                destinations = [
                    _Destination(WLED_SOUND_GROUP, own_address)
                    for own_address in once_each.values()
                ]
            sender.destinations = destinations
            # The sound input stays closed while there is nobody to send to.
            self._listen(bool(sender.destinations))
            gone = sender.told_sound_since.keys() - set(destinations)
            if gone:
                for destination in gone:
                    del sender.told_sound_since[destination]
                await self._send_silence(sender, gone)
            self._show_how_it_goes(sender)
            self._say_if_unreachable_changed(sender)
            await _wait_for(self._look_now, LOOK_AGAIN_SECONDS)

    def _chosen(self) -> list[DeviceId]:
        return list(dict.fromkeys(self.config.device_ids))

    def _host_of(self, device_id: DeviceId) -> Host | None:
        """The address that the device has now. None for one that LedFx could not
        load."""
        device = self._ledfx.devices.get(device_id)
        return device.config.ip_address if isinstance(device, WLEDDevice) else None

    def _name_of(self, device_id: DeviceId) -> str:
        device = self._ledfx.devices.get(device_id)
        return device_id if device is None else f'"{device.name}"'

    def _address_of(self, device_id: DeviceId) -> IPv4Address | None:
        """Where to send for it. None while that isn't known, or another WLED is
        there."""
        host = self._host_of(device_id)
        if host is None or self._finding(device_id) is _ANOTHER_ANSWERS:
            return None
        return self._found.get(host)

    async def _look_up_addresses(self) -> None:
        """One that isn't found now keeps the address it had."""

        async def look_up_one(host: Host) -> None:
            try:
                self._found[host] = await look_up(host)
            except OutputNotReady as error:
                _LOGGER.debug("%s: %s", self.log_name, error)

        hosts = {self._host_of(device_id) for device_id in self._chosen()}
        await asyncio.gather(*(look_up_one(host) for host in hosts if host is not None))

    def _show_how_it_goes(self, sender: _Sender) -> None:
        if not self._active:
            return  # it is being switched off
        wrong = self._what_is_wrong(sender)
        if wrong is None:
            self._set_state(Status.CONNECTED, None)
        elif wrong[0] is TroubleCode.SETTINGS:
            self._give_up(*wrong)
        else:
            code, told = wrong
            self._set_state(
                Status.CONNECTING, trouble_after_failure(self._trouble, told, code)
            )

    def _what_is_wrong(self, sender: _Sender) -> tuple[TroubleCode, Told] | None:
        if self.config.send_to == "chosen":
            if not self._chosen():
                return (
                    TroubleCode.SETTINGS,
                    Message(
                        "no_wled_chosen",
                        "No WLED is chosen, so LedFx isn't sending to any.",
                    ),
                )
            missing = [id for id in self._chosen() if self._address_of(id) is None]
            if missing:
                names = ", ".join(map(self._name_of, missing))
                return (
                    TroubleCode.UNKNOWN_HOST,
                    Message(
                        "wleds_not_found", "LedFx can't find {names}.", names=names
                    ),
                )
        if not sender.destinations:
            return (
                TroubleCode.LOCAL,
                Message(
                    "computer_on_no_network",
                    "This computer isn't connected to a network.",
                ),
            )
        if sender.unreachable() == set(sender.destinations):
            return (
                TroubleCode.LOCAL,
                Message(
                    "network_not_reachable", "This computer can't reach its network."
                ),
            )
        other = self._others.sender() if self._others is not None else None
        if other is None:
            return None
        return TroubleCode.IN_USE, self._who_else_sends(other, sender)

    def _who_else_sends(self, other: _OtherSender, sender: _Sender) -> Message:
        port = self.config.port
        if not sender.is_this_computer(other.address):
            return Message(
                "sound_port_used_by_device",
                "{address} sends sound to WLEDs on port {port} too, so the lights jump "
                "between the two.",
                address=other.address,
                port=port,
            )
        for integration in self._ledfx.integrations.values():
            if (
                isinstance(integration, WledAudioSync)
                and integration._sender is not None
                and integration._sender.is_from_here(other.address, other.port)
            ):
                return Message(
                    "sound_port_used_by_integration",
                    '"{name}" sends sound to WLEDs on port {port} too, so the lights '
                    "jump between the two.",
                    name=integration.name,
                    port=port,
                )
        return Message(
            "sound_port_used_on_computer",
            "Something else on this computer sends sound to WLEDs on port {port} too, so "
            "the lights jump between the two.",
            port=port,
        )

    async def _hear_others(self, others: _OtherSenders) -> None:
        try:
            await others.listen()
        except OSError as error:
            _LOGGER.info("%s no longer hears who else sends: %s", self.log_name, error)

    # ---- the chosen WLEDs --------------------------------------------------

    def chosen_wleds(self) -> list[ChosenWled]:
        """What LedFx knows of each. Empty when it sends to all in the network."""
        if self.config.send_to == "all":
            return []
        lights = self.lights_on()
        return [self._shown(id, lights.get(id)) for id in self._chosen()]

    def lights_on(self) -> dict[DeviceId, str]:
        """The name of a light with which LedFx lights a chosen WLED, by the id of the
        WLED. That one doesn't show its own effects."""
        if self.config.send_to == "all":
            return {}
        return {
            device_id: virtual.name
            for device_id in self._chosen()
            for virtual in self._ledfx.virtuals.on_device(device_id)
            # A light that is off can show a draft or a pad. A preview sends nothing.
            if virtual.runs and not virtual.config.preview_only
        }

    def _finding(self, device_id: DeviceId) -> _Finding | None:
        """The last one, if its device still has the address that LedFx asked."""
        if device_id not in self._findings:
            return None
        host, finding = self._findings[device_id]
        return finding if host == self._host_of(device_id) else None

    def _on_device_change(self, event: DeviceGeometryChangedEvent) -> None:
        """Its address can be another one now, also while LedFx asks the old one."""
        id = event.device_id
        if self.uses_device(id) and self._finding(id) is None:
            self._ask_now.set()
            self._look_now.set()
            self._say_changed()

    def _shown(self, device_id: DeviceId, light: str | None) -> ChosenWled:
        if self.is_setting_up(device_id):
            finding = _RESTARTING
        elif self._active:
            finding = self._finding(device_id) or _NOT_CHECKED
        else:
            finding = _NOT_LOOKING
        if finding is _READY and self._cannot_send_to(device_id):
            finding = _CANNOT_SEND
        if light is not None and finding is _READY:
            finding = _Finding("lit_by_ledfx", _LIT_BY_LEDFX(light=light))
        return ChosenWled(
            device_id,
            finding.state,
            finding.told,
            lit_by_ledfx=light is not None,
            changes=finding.changes,
        )

    def _cannot_send_to(self, device_id: DeviceId) -> bool:
        address = self._address_of(device_id)
        return (
            self._sender is not None
            and address is not None
            and _Destination(address) in self._sender.unreachable()
        )

    def _say_if_unreachable_changed(self, sender: _Sender) -> None:
        unreachable = sender.unreachable()
        if unreachable != self._shown_unreachable:
            self._shown_unreachable = unreachable
            self._say_changed()

    async def _keep_asking(self) -> None:
        while True:
            if self.config.send_to == "chosen":
                before = dict(self._findings)
                await asyncio.gather(*map(self._ask, self._chosen()))
                if self._findings != before:
                    self._say_changed()
                    self._look_now.set()  # another WLED may be at an address
            await _wait_for(self._ask_now, ASK_AGAIN_SECONDS)

    async def _ask(self, device_id: DeviceId) -> None:
        if device_id in self._being_set_up:
            return
        host = self._host_of(device_id)
        try:
            finding = await self._found_at(await self._wled(device_id), device_id)
        except (OutputNotReady, WLEDNoAnswer):
            # One answer can get lost.
            known = None if device_id in self._missed else self._finding(device_id)
            self._missed.add(device_id)
            finding = known or _NO_ANSWER
        except UnknownSettings as error:
            self._missed.discard(device_id)
            finding = _Finding("unknown_settings", error.told(self.config.port))
        else:
            self._missed.discard(device_id)
        # It can have left the list, or be restarting for its set-up, since.
        if device_id in self._chosen() and device_id not in self._being_set_up:
            self._findings[device_id] = (host, finding)

    async def _wled(self, device_id: DeviceId) -> WLED:
        host = self._host_of(device_id)
        if host is None:
            raise OutputNotReady("LedFx could not load it")
        return WLED(address_text(await look_up(host)))

    def _mac_of(self, device_id: DeviceId) -> str | None:
        device = self._ledfx.devices.get(device_id)
        return None if device is None else device.hardware_id

    async def _found_at(self, wled: WLED, device_id: DeviceId) -> _Finding:
        reading = await read(wled)
        if reading.is_another_than(self._mac_of(device_id)):
            return _ANOTHER_ANSWERS
        if reading.audio is None:
            return _Finding("no_sound_effects", NO_SOUND_EFFECTS())
        changes = reading.changes_for(self.config.port)
        if changes:
            try:
                await filled_in_page(wled, reading, self.config.port)
            except LockedWithPin as error:
                return _Finding("locked", error.told, changes)
            except CannotSetUp as error:
                return _Finding("cannot_set_up", error.told)
            state, told = _what_is_wrong_first(changes)
            return _Finding(state, told, changes)
        if self._still_needs_restart(device_id, reading):
            return _NEEDS_RESTART
        if self._should_hear(device_id, reading) and not reading.gets_sound:
            return _Finding(
                "not_hearing",
                Message(
                    "wled_gets_no_sound",
                    "This WLED isn't receiving sound on port {port}. After you change "
                    "the port, it needs a restart.",
                    port=self.config.port,
                ),
            )
        return _READY

    def _still_needs_restart(self, device_id: DeviceId, reading: Reading) -> bool:
        saved_at = self._saved_without_restart.get(device_id)
        if saved_at is None:
            return False
        if time.monotonic() - reading.uptime < saved_at:
            return True
        del self._saved_without_restart[device_id]
        return False

    def _should_hear(self, device_id: DeviceId, reading: Reading) -> bool:
        address = self._address_of(device_id)
        if self._sender is None or address is None:
            return False
        since = self._sender.told_sound_since.get(_Destination(address))
        return (
            since is not None
            and time.monotonic() - since > HEARS_WITHIN_SECONDS
            and reading.uptime > STARTED_WITHIN_SECONDS
        )

    async def set_up_wled(self, device_id: DeviceId) -> WledSetUp:
        """Change what chosen_wleds says that this WLED needs, and restart it. Only for
        a person who asked for it. Raises as ledfx.wled_audio_reactive.set_up does."""
        # What the person saw. The device can be deleted meanwhile.
        port, mac = self.config.port, self._mac_of(device_id)
        host = self._host_of(device_id)
        self._being_set_up.add(device_id)
        self._say_set_up_changed(device_id)
        try:
            wled = await self._wled_for_a_person(device_id)

            async def find_again() -> WLED:
                nonlocal wled, host
                host_now = self._host_of(device_id)
                with suppress(OutputNotReady):  # or its device is deleted
                    wled = await self._wled(device_id)
                    host = host_now
                return wled

            done = await set_up(wled, device_id, port, mac=mac, find_again=find_again)
        except NotRestarted:
            self._saved_without_restart[device_id] = time.monotonic()
            raise
        except NotSeenAgain:
            # What LedFx found before says no more what the WLED needs.
            self._findings[device_id] = (host, _NO_ANSWER)
            raise
        else:
            self._findings[device_id] = (host, _READY)
            return done
        finally:
            self._being_set_up.discard(device_id)
            self._say_set_up_changed(device_id)

    async def wled_effects(self, device_id: DeviceId) -> WledEffects:
        """The effects that a chosen WLED draws itself, also while the integration is
        off. Raises NotFound for one that is not chosen, and as
        ledfx.wled_effects.read_effects does."""
        self._check_chosen(device_id)
        mac = self._mac_of(device_id)  # the device can be deleted meanwhile
        return await read_effects(await self._wled_for_a_person(device_id), mac)

    async def choose_wled_effect(
        self, device_id: DeviceId, *, segment_id: int, wled_effect_id: int
    ) -> WledEffects:
        """Only for a person who asked for it. Raises as wled_effects, and Invalid for
        what the WLED doesn't have."""
        self._check_chosen(device_id)
        mac = self._mac_of(device_id)  # as above
        wled = await self._wled_for_a_person(device_id)
        return await choose_effect(
            wled, mac, segment_id=segment_id, wled_effect_id=wled_effect_id
        )

    async def _wled_for_a_person(self, device_id: DeviceId) -> WLED:
        try:
            return await self._wled(device_id)
        except OutputNotReady as error:
            raise NotReady(
                Message("wled_not_found", "LedFx can't find this WLED.")
            ) from error

    def _check_chosen(self, device_id: DeviceId) -> None:
        if self.config.send_to == "all" or device_id not in self._chosen():
            raise NotFound("Device", device_id)

    def is_setting_up(self, device_id: DeviceId) -> bool:
        return device_id in self._being_set_up

    def check_can_set_up(self, device_id: DeviceId) -> None:
        """Raise NotFound for a WLED that is not chosen, and Conflict while LedFx has
        not told what it would change."""
        self._check_chosen(device_id)
        if not self._active:
            raise Conflict(
                Message(
                    "wled_checked_by_active_integration",
                    "Switch the integration on first, so LedFx can check the WLED.",
                )
            )
        if self._finding(device_id) is None and not self.is_setting_up(device_id):
            raise Conflict(_NOT_CHECKED.told)

    @override
    def uses_device(self, device_id: str) -> bool:
        return self.config.send_to == "chosen" and device_id in self.config.device_ids

    @override
    def forget_device(self, device_id: str) -> bool:
        if device_id not in self.config.device_ids:
            return False
        kept = [id for id in self.config.device_ids if id != device_id]
        self._config = self.config.model_copy(update={"device_ids": kept})
        self._findings.pop(DeviceId(device_id), None)
        self._look_now.set()
        return True

    def _say_set_up_changed(self, device_id: DeviceId) -> None:
        """Each integration that sends to the WLED shows the job that sets it up, and
        looks at the WLED again."""
        for integration in self._ledfx.integrations.values():
            if isinstance(integration, WledAudioSync) and (
                integration.uses_device(device_id)
            ):
                integration._ask_now.set()
                integration._say_changed()

    def _say_changed(self) -> None:
        if self._ledfx.integrations.get(self.id) is self:
            self._ledfx.events.fire_event(
                ResourceChangedEvent(Resource.INTEGRATION, self.id)
            )

    # ---- the sound ---------------------------------------------------------

    def _listen(self, listen: bool) -> None:
        if listen == self._listens:
            return
        self._listens = listen
        if listen:
            self._audio = self._ledfx.audio_service.subscribe(self._on_block)
        else:
            self._ledfx.audio_service.unsubscribe(self._on_block)
            self._audio = None

    def _on_block(self) -> None:
        """A block of sound came. Audio thread."""
        audio = self._audio
        if audio is None:
            return  # it is still subscribing
        if audio.is_loud():
            self._sound.heard(self._ledfx.loop)
        packet = self._wled_sound.next_packet(audio)
        if packet is not None and self._may_send():
            call_on_loop(self._ledfx.loop, self._send, packet)

    def _may_send(self) -> bool:
        """Safe from any thread."""
        return self._sound.hears_sound() and not self._ledfx.virtuals.paused

    def _send(self, packet: bytes) -> None:
        # It may have been switched off, or LedFx paused, since the block came.
        if self._sender is None or not self._listens or not self._may_send():
            return
        if self._saying_silence is not None:
            self._saying_silence.cancel()
        self._sender.send_sound(packet)
        self._say_if_unreachable_changed(self._sender)

    def _on_sound_changed(self) -> None:
        if not self._sound.hears_sound():
            self._say_silence()

    def _on_pause(self, event: GlobalPauseEvent) -> None:
        if event.paused:
            self._say_silence()

    def _say_silence(self) -> None:
        """Tell the WLEDs, unless they know."""
        if self._sender is not None and self._sender.told_sound_since:
            told = set(self._sender.told_sound_since)
            self._sender.told_sound_since.clear()
            self._saying_silence = asyncio.create_task(
                self._send_silence(self._sender, told)
            )

    async def _send_silence(
        self, sender: _Sender, destinations: Collection[_Destination]
    ) -> None:
        sender.send_silence(destinations)
        for pause in SILENCE_PAUSES_SECONDS:
            await asyncio.sleep(pause)
            sender.send_silence(destinations)
