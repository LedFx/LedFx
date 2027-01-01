import json
import logging
import math
import os
import time
from abc import ABC, abstractmethod
from collections.abc import Generator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field, replace
from ipaddress import IPv4Address
from typing import Annotated, Literal, NotRequired, assert_never

from led_protocols import DDPSender, UDPRealtimeSender
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StrictInt,
    TypeAdapter,
    ValidationError,
)
from pydantic.json_schema import SkipJsonSchema
from typing_extensions import TypedDict, override

from ledfx.configuration.fields import HIDDEN, InForms, OutputSetting
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import ICON, MatrixShape, NetworkedDevice, Preparation, SubVirtual
from ledfx.devices.addresses import address_text
from ledfx.devices.context import DeviceContext
from ledfx.devices.ddp import DDPDevice, check_ddp_config, ddp_sender
from ledfx.devices.e131 import (
    E131Device,
    E131Output,
    channel_layout,
    e131_sender,
    start_e131_output,
)
from ledfx.devices.native_packet import (
    ConnectionlessOutput,
    NativePacketDevice,
    PacedOutput,
)
from ledfx.devices.output_supervisor import OutputNotReady
from ledfx.devices.udp import (
    UDPPacketType,
    UDPRealtimeDevice,
    check_udp_realtime_config,
    udp_realtime_sender,
)
from ledfx.errors import RefusedConfig
from ledfx.events import DeviceGeometryChangedEvent, DevicesUpdatedEvent
from ledfx.messages import Message
from ledfx.utils import WLED, WLEDNoAnswer, WLEDRefused
from ledfx.wled_discovery import WLED_FINDER, mac_or_none

_LOGGER = logging.getLogger(__name__)
# Statuses at WLED's JSON API that mean another server: WLED has no
# login there, and every version LedFx can use has /json/info.
NOT_WLED_STATUSES = {401, 404}
# What Arduino's Wi-Fi library tells while it doesn't know it.
NO_MAC_ADDRESS = "000000000000"
NOT_A_WLED = Message("wled_not_at_address", "The device at this address isn't a WLED.")


def wled_refused_because(error: WLEDRefused) -> Message:
    """What to tell people about an HTTP error in place of the WLED's info."""
    if error.status in NOT_WLED_STATUSES:
        return NOT_A_WLED
    return Message("wled_refused_request", "The WLED refused LedFx's request.")


class WLEDMatrix(TypedDict):
    """The matrix in WLED's json/info "leds", from WLED 0.14 on, when its
    LEDs are set up as one: columns and rows. It spans all of its panels,
    with the gaps between them."""

    w: Annotated[StrictInt, Field(ge=1)]
    h: Annotated[StrictInt, Field(ge=1)]


WLED_MATRIX = TypeAdapter(WLEDMatrix)


def reported_matrix(leds: dict[str, JsonValue]) -> MatrixShape | None:
    """The matrix that WLED's json/info "leds" names, or None if it names
    none, or one that can't be."""
    try:
        matrix = WLED_MATRIX.validate_python(leds.get("matrix"))
    except ValidationError:
        return None
    return MatrixShape(rows=matrix["h"], columns=matrix["w"])


class _Part(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True)


class WledLeds(_Part):
    fps: int | None = None
    count: int | None = None


class WledWifi(_Part):
    rssi: int | None = None
    signal: int | None = None


class WledInfo(_Part):
    """What LedFx shows of a WLED's /json/info."""

    ver: str | None = None
    name: str | None = None
    leds: WledLeds = WledLeds()
    wifi: WledWifi = WledWifi()

    def without_fps(self) -> "WledInfo":
        leds = self.leds.model_copy(update={"fps": None})
        return self.model_copy(update={"leds": leds})


@dataclass(frozen=True)
class WledAnswer:
    """What a WLED said of itself, and when, on time.monotonic()'s clock."""

    info: WledInfo
    at: float


class WLEDSegment(TypedDict):
    """A segment in WLED's json/state "seg": the pixels from start up to stop,
    or on a matrix the columns, with the rows up to stopY."""

    id: StrictInt
    start: StrictInt
    stop: StrictInt
    stopY: NotRequired[StrictInt]
    n: NotRequired[str]  # its name


WLED_SEGMENTS = TypeAdapter(list[WLEDSegment])

# Seconds between probes of a WLED device while it streams: one that was
# given a new LED count is refitted, and one whose HTTP API stops
# answering shows offline.
WLED_PROBE_PERIOD_S = 30.0
# Names seconds to use instead of WLED_PROBE_PERIOD_S: the test rig
# probes more often, to see a new LED count within seconds.
PROBE_PERIOD_VARIABLE = "LEDFX_WLED_PROBE_PERIOD_S"


class ItsWLEDNotThere(OutputNotReady):
    """Nobody answers at the address, or something else than the device does:
    another WLED, or a router's page."""


@contextmanager
def probe_failures_told() -> Generator[None, None, None]:
    """Around reading what a WLED tells of itself. None of the failures is a bug:
    the probe is retried with backoff."""
    try:
        yield
    except WLEDNoAnswer as error:
        raise ItsWLEDNotThere(f"probing it failed: {error}") from error
    except WLEDRefused as error:
        told = wled_refused_because(error)
        failure = ItsWLEDNotThere if told is NOT_A_WLED else OutputNotReady
        raise failure(f"probing it failed: {error}", told=told) from error
    except (RefusedConfig, json.JSONDecodeError) as error:
        # JSON without a brand, or no JSON at all: a router's page, say.
        raise ItsWLEDNotThere(f"probing it failed: {error}", told=NOT_A_WLED) from error
    except (ValueError, KeyError, TypeError) as error:
        # JSON without the LED info (KeyError), or of the wrong shape
        # (TypeError).
        raise OutputNotReady(
            f"probing it failed: {error}",
            told=Message(
                "wled_answer_not_readable", "LedFx could not read the WLED's answer."
            ),
        ) from error


def wled_probe_period() -> float:
    """The seconds between probes of a streaming WLED device: those
    LEDFX_WLED_PROBE_PERIOD_S gives, if it gives a positive, finite
    number, else WLED_PROBE_PERIOD_S."""
    text = os.environ.get(PROBE_PERIOD_VARIABLE)
    if text is None:
        return WLED_PROBE_PERIOD_S
    try:
        seconds = float(text)
    except ValueError:
        seconds = 0.0
    if not (seconds > 0 and math.isfinite(seconds)):
        _LOGGER.warning(
            "%s=%r is not a positive, finite number of seconds: probing every %s s",
            PROBE_PERIOD_VARIABLE,
            text,
            WLED_PROBE_PERIOD_S,
        )
        return WLED_PROBE_PERIOD_S
    return seconds


# What a WLED device streams through, by sync mode.
WLEDSender = PacedOutput[UDPRealtimeSender] | DDPSender | E131Output
SyncModeName = Literal["DDP", "UDP", "E131"]


@dataclass(frozen=True)
class SenderRuntime:
    """Where a sender's background work runs: an E1.31 sender is serviced
    every 0.25 s, on the loop and in the executor."""

    device_name: str  # an E1.31 sender tells it to whoever listens
    log_name: str
    context: DeviceContext


class SyncMode(ABC):
    """How a WLED device streams in one sync mode: the sender settings it
    adds to the device's own, their check, and the sender it opens."""

    @abstractmethod
    def check(self, wled: "WLEDDevice.Config") -> None:
        """Raise ValueError unless the device's config can stream in this
        mode."""

    @abstractmethod
    def open(
        self,
        wled: "WLEDDevice.Config",
        destination: IPv4Address,
        runtime: SenderRuntime,
    ) -> WLEDSender:
        """The sender for the device's config, to destination. Loop
        only."""


@dataclass
class UDPRealtimeMode(SyncMode):
    """WLED's UDP realtime protocol, for builds before 0.13."""

    port: int = 21324
    udp_packet_type: UDPPacketType = "DNRGB"
    timeout: int = 1
    minimise_traffic: bool = True

    def sender_config(self, wled: "WLEDDevice.Config") -> UDPRealtimeDevice.Config:
        return UDPRealtimeDevice.Config(
            name=wled.name,
            ip_address=wled.ip_address,
            pixel_count=wled.led_count(),
            refresh_rate=wled.refresh_rate,
            port=self.port,
            udp_packet_type=self.udp_packet_type,
            timeout=self.timeout,
            minimise_traffic=self.minimise_traffic,
        )

    @override
    def check(self, wled: "WLEDDevice.Config") -> None:
        check_udp_realtime_config(self.sender_config(wled))

    @override
    def open(
        self,
        wled: "WLEDDevice.Config",
        destination: IPv4Address,
        runtime: SenderRuntime,
    ) -> WLEDSender:
        return PacedOutput(udp_realtime_sender(self.sender_config(wled), destination))


@dataclass
class DDPMode(SyncMode):
    """DDP, which WLED 0.13 and later receive."""

    port: int = 4048
    destination_id: int = 1

    def sender_config(self, wled: "WLEDDevice.Config") -> DDPDevice.Config:
        return DDPDevice.Config(
            name=wled.name,
            ip_address=wled.ip_address,
            pixel_count=wled.led_count(),
            refresh_rate=wled.refresh_rate,
            port=self.port,
            destination_id=self.destination_id,
        )

    @override
    def check(self, wled: "WLEDDevice.Config") -> None:
        check_ddp_config(self.sender_config(wled))

    @override
    def open(
        self,
        wled: "WLEDDevice.Config",
        destination: IPv4Address,
        runtime: SenderRuntime,
    ) -> WLEDSender:
        return ddp_sender(self.sender_config(wled), destination)


@dataclass
class E131Mode(SyncMode):
    """E1.31 (sACN), unicast to the device."""

    universe: int = 1
    universe_size: int = 510
    channel_offset: int = 0
    packet_priority: int = 100

    def sender_config(self, wled: "WLEDDevice.Config") -> E131Device.Config:
        return E131Device.Config(
            name=wled.name,
            ip_address=wled.ip_address,
            pixel_count=wled.led_count(),
            refresh_rate=wled.refresh_rate,
            universe=self.universe,
            universe_size=self.universe_size,
            channel_offset=self.channel_offset,
            packet_priority=self.packet_priority,
        )

    @override
    def check(self, wled: "WLEDDevice.Config") -> None:
        channel_layout(self.sender_config(wled))

    @override
    def open(
        self,
        wled: "WLEDDevice.Config",
        destination: IPv4Address,
        runtime: SenderRuntime,
    ) -> WLEDSender:
        sender = e131_sender(self.sender_config(wled), destination, runtime.device_name)
        return start_e131_output(sender, runtime.context, runtime.log_name)


@dataclass
class SyncModes:
    """A WLED device's sync modes, with the sender settings of each. One
    set per device, so a change to one device's (a test's port) leaves
    the others alone."""

    udp: UDPRealtimeMode = field(default_factory=UDPRealtimeMode)
    ddp: DDPMode = field(default_factory=DDPMode)
    e131: E131Mode = field(default_factory=E131Mode)

    def named(self, name: SyncModeName) -> SyncMode:
        """The mode the config's sync_mode names."""
        match name:
            case "UDP":
                return self.udp
            case "DDP":
                return self.ddp
            case "E131":
                return self.e131
            case _:
                assert_never(name)


class WLEDDevice(NativePacketDevice[WLEDSender]):
    """
    Dedicated WLED device support
    This class fetches its config (px count, etc) from the WLED device
    at launch, and lets the user choose a sync mode to use. It streams
    through the UDP realtime, DDP or E1.31 sender for that mode.
    """

    NAME = "WLED"
    SUMMARY = "LED strips and matrices on a controller running WLED."
    FINDER = WLED_FINDER
    ONLY_COUNT_WHEN_ADDED = ("create_segments",)

    class Config(NetworkedDevice.Config):
        sync_mode: Annotated[
            SyncModeName,
            OutputSetting(),
            InForms(
                title="How LedFx sends to WLED",
                help="DDP is right for most. Choose UDP only if your WLED is older than "
                "version 0.13.",
                choice_help={
                    "DDP": "Best for WLED 0.13 and later.",
                    "UDP": "For older versions.",
                    "E131": "Needs matching settings under Sync Interfaces in WLED.",
                },
                advanced=True,
            ),
        ] = Field(
            "DDP",
            description="Streaming protocol to WLED device. Recommended: DDP for 0.13 or later. Use UDP for older versions.",
        )
        timeout: Annotated[
            int,
            replace(
                HIDDEN,
                title="Time until its own effect (seconds)",
                help="Not used: WLED decides when it goes back to its own effect.",
            ),
        ] = Field(
            1,
            description="Time between LedFx effect off and WLED effect activate",
            ge=0,
            le=255,
        )
        create_segments: Annotated[
            bool,
            InForms(
                title="Also make a light for each segment",
                help="Only when you add the WLED, and if it is a strip with more than "
                "one segment. Each segment can then have an effect of its own.",
            ),
        ] = Field(False, description="Import WLED segments into LedFx")
        icon_name: Annotated[str, ICON] = Field(
            "wled", description="Icon for the device*"
        )
        # Read from the device by its probe, not set by the user: left out
        # of the schema. None until a probe has found it.
        pixel_count: Annotated[SkipJsonSchema[int | None], OutputSetting()] = Field(
            None, ge=1
        )

        def led_count(self) -> int:
            """The LED count to stream: the probed one, or 1 until a probe
            finds it."""
            if self.pixel_count is None:
                return 1
            return self.pixel_count

    config = TypedConfig(Config)

    @classmethod
    @override
    def mac_address_of(cls, hardware_id: str | None) -> str | None:
        # A WLED always tells the one of its Wi-Fi, also when it is on a cable.
        mac = mac_or_none(hardware_id)
        if mac is None or mac == NO_MAC_ADDRESS:
            return None
        return ":".join(mac[i : i + 2] for i in range(0, len(mac), 2))

    @property
    @override
    def keeps_last_frame(self) -> bool:
        # It goes back to its own effect. Also over UDP: LedFx tells it to wait 1 s
        # (UDPRealtimeMode), whatever the timeout setting says.
        return False

    def __init__(self, context: DeviceContext, config: Config) -> None:
        super().__init__(context, config)
        self.sync_modes = SyncModes()
        # The matrix it reported at its last probe, if any, and the address
        # it answered at. Guarded by device_lock.
        self._matrix_shape: MatrixShape | None = None
        self._matrix_read_at: IPv4Address | None = None
        # Whether the last probe found another light at its address.
        self._is_another_light = False
        # Set on the loop, whole, so any thread can read it.
        self._last_answer: WledAnswer | None = None

    @property
    def wled(self) -> WLED:
        """The device's JSON API: at the address its host last resolved
        to, or at the host itself until a lookup finds it. Made afresh
        each time, so it follows an address change."""
        with self.device_lock:
            destination = self.destination
            host = self.config.ip_address
        if destination is None:
            return WLED(host)
        return WLED(address_text(destination))

    @property
    def last_answer(self) -> WledAnswer | None:
        """What it last said of itself, to whichever part of LedFx asked: its probe
        does while it streams. It may have stopped answering since."""
        return self._last_answer

    def keep_answer(self, said: object, at: float) -> None:
        """Keep what it answered to /json/info. Loop only. Raises ValueError if that
        isn't what a WLED says."""
        self._last_answer = WledAnswer(WledInfo.model_validate(said), at)

    @property
    def open_output(self) -> ConnectionlessOutput[WLEDSender] | None:
        """What its frames go out through now. None while it is offline or
        not in use."""
        return self._supervisor.output

    @property
    @override
    def pixel_count(self) -> int:
        return self.config.led_count()

    @property
    @override
    def matrix_shape(self) -> MatrixShape | None:
        """The matrix it reported, or None at another address than the one
        it was read at: that may be another WLED."""
        with self.device_lock:
            if self._matrix_read_at != self.destination:
                return None
            return self._matrix_shape

    @override
    def _output_setting_names(self) -> frozenset[str]:
        # Also in the sender's settings (SyncMode.sender_config): the E1.31
        # source name, and the UDP keepalive interval.
        return super()._output_setting_names() | {"name", "refresh_rate"}

    def _sync_mode(self) -> SyncMode:
        return self.sync_modes.named(self.config.sync_mode)

    @override
    def _validate_configuration(self) -> None:
        self._sync_mode().check(self.config)

    @override
    def _make_sender(self, destination: IPv4Address) -> WLEDSender:
        runtime = SenderRuntime(self.name, self.log_name, self._context)
        return self._sync_mode().open(self.config, destination, runtime)

    @override
    async def _disconnect(self, output: ConnectionlessOutput[WLEDSender]) -> None:
        # Chosen by the output, not by the config's sync mode: the output
        # closing may be one the config has since left.
        if isinstance(output.sender, E131Output):
            await output.sender.stop_service()
        output.close()

    @override
    async def _prepare_at(
        self, destination: IPv4Address, preparation: Preparation
    ) -> None:
        """Read the LED count, color mode and matrix from the device, and
        store them: a new LED count reopens the output, and refits the
        virtuals on the device. Raises OutputNotReady if the device does
        not answer, or the preparation went stale meanwhile: the probe runs
        again, before the next connect, or behind the output (see
        _can_connect_before_preparing)."""
        with self._asking(destination, no_answer=ItsWLEDNotThere):
            with probe_failures_told():
                wled_config = await WLED(address_text(destination)).get_config()
                led_count = wled_config["leds"]["count"]
                rgbw = wled_config["leds"]["rgbw"]
                matrix_shape = reported_matrix(wled_config["leds"])
                mac = mac_or_none(wled_config.get("mac"))
            if type(led_count) is not int or led_count < 1:
                # A device still starting up can report no LEDs. Keep the
                # stored count, and probe again with backoff.
                raise OutputNotReady(
                    f"probing it failed: it reported {led_count!r} LEDs",
                    told=Message("wled_without_leds", "The WLED reports no LEDs."),
                )
            has_new_board = await self._has_new_board(mac)
        with self.device_lock:
            if not preparation.is_current():
                raise OutputNotReady("superseded while probing")
            led_count_changed = led_count != self.config.pixel_count
            # Not the firmware name: the stored name is the user's choice.
            self._set_config_values(pixel_count=led_count, rgbw_led=rgbw)
            # Not given to its own virtual: its rows are the user's choice.
            matrix_changed = matrix_shape != self.matrix_shape
            self._matrix_shape = matrix_shape
            self._matrix_read_at = destination
            with suppress(ValueError):
                self.keep_answer(wled_config, time.monotonic())
            if mac is not None and mac != self.hardware_id:
                self.store_hardware_id(mac)
        if has_new_board:
            _LOGGER.info(
                "%s has another MAC address than before, and LedFx doesn't find the one "
                "from before. It takes this one as the replacement",
                self.log_name,
            )
        if led_count_changed:
            # Outside device_lock: the virtuals take their own locks.
            self._context.events.fire_event(DeviceGeometryChangedEvent(self.id))
        if matrix_changed:
            self._context.events.fire_event(DevicesUpdatedEvent(self.id))

    async def _has_new_board(self, mac: str | None) -> bool:
        """Whether the WLED that answers with this MAC address replaces the one the
        device had. Raises ItsWLEDNotThere when it is another light: a router can
        give one the address that another had."""
        its_own = self.hardware_id
        if mac is None or its_own is None or mac == its_own:
            self._is_another_light = False
            return False
        self._is_another_light = await self._context.lights.is_another_light(
            self.type, self.id, its_own, mac
        )
        if self._is_another_light:
            told = Message(
                "wled_is_another", "A different WLED is answering at this address."
            )
            output = self.open_output
            if output is not None:  # which sends to the other one
                self._supervisor.report_lost(output, "another WLED answers", told=told)
            raise ItsWLEDNotThere("probing it failed: another WLED answers", told=told)
        return True

    @override
    def _probe_period(self) -> float | None:
        """A streaming WLED is probed every wled_probe_period(): a new
        LED count refits its virtuals, and one whose HTTP API stops
        answering (within WLED_INFO_TIMEOUT_S) shows offline."""
        return wled_probe_period()

    @override
    def _can_connect_before_preparing(self) -> bool:
        """A device whose LED count is stored streams from it at once, and
        is probed behind its output; one never probed waits for its
        probe. So does one where another light answered: that gets no frames."""
        return self.config.pixel_count is not None and not self._is_another_light

    @override
    async def async_initialize(self) -> None:
        """Look the address up and probe the device when it is added or
        loaded, so its LED count is known before its virtuals are made. If
        it does not answer, that is logged at info (nothing is failing to
        stream yet), and its first open probes it."""
        try:
            await self._prepare_after_adding()
        except OutputNotReady as reason:
            _LOGGER.info("Device %s: not probed: %s", self.log_name, reason)

    @override
    async def find_sub_virtuals(self) -> list[SubVirtual]:
        """A virtual for each WLED segment (create_segments), when the
        device is a strip with more than one. Segments of a matrix get none."""
        _LOGGER.debug("Doing post creation things for WLED...")
        sub_virtuals: list[SubVirtual] = []
        if self.config.pixel_count is None:
            _LOGGER.info(
                "Device %s: its segments were not imported: it was never probed",
                self.log_name,
            )
            return sub_virtuals
        if self.config.create_segments or self._context.settings.create_segments:
            try:
                segments = WLED_SEGMENTS.validate_python(await self.wled.get_segments())
            except ValidationError as error:
                # Without the error's text, which quotes what the device sent.
                _LOGGER.warning(
                    "Device %s: its segments were not imported: LedFx could not "
                    "read them (%s faults)",
                    self.log_name,
                    error.error_count(),
                )
                return sub_virtuals
            except (ValueError, KeyError, TypeError) as error:
                # The device is added without them, as before.
                _LOGGER.warning(
                    "Device %s: its segments were not imported: %s",
                    self.log_name,
                    error,
                )
                return sub_virtuals
            if not segments:
                return sub_virtuals
            isMatrix = segments[0].get("stopY", 0) > 0
            if len(segments) > 1 or isMatrix:
                for seg in segments:
                    if seg["stop"] - seg["start"] > 0:
                        name = seg.get("n", f"Seg-{seg['id']}")
                        if seg.get("stopY", 1) <= 1:
                            sub_virtuals.append(
                                SubVirtual(
                                    # WLED's segment id, a slot that keeps its
                                    # number when the segment is renamed.
                                    part=f"segment-{seg['id']}",
                                    name=name,
                                    icon_name=None,
                                    pixel_ranges=[(seg["start"], seg["stop"] - 1)],
                                    rows=1,
                                )
                            )
        return sub_virtuals
