import asyncio
import logging
import math
import secrets
from collections.abc import Callable
from dataclasses import dataclass, replace
from ipaddress import IPv4Address
from itertools import combinations
from typing import TYPE_CHECKING, Annotated, Protocol

import numpy as np
from ledfx_senders import LifxSender
from numpy.typing import NDArray
from pydantic import Field
from pydantic.json_schema import JsonDict
from typing_extensions import override

from ledfx.beat import frames_drawn
from ledfx.configuration.fields import (
    X_LEGACY,
    X_OMIT_DEFAULT,
    X_READONLY,
    Fps,
    InForms,
)
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import (
    FRAMES_PER_SECOND,
    RATE_DESCRIPTION,
    MatrixShape,
    NetworkedDevice,
    Preparation,
    SubVirtual,
)
from ledfx.devices.context import DeviceContext
from ledfx.devices.native_packet import ConnectionlessOutput
from ledfx.devices.output_supervisor import (
    FrameDropped,
    OpenAttempt,
    OutputNotReady,
    OutputUnsupported,
)
from ledfx.events import DeviceGeometryChangedEvent
from ledfx.lifx_discovery import LIFX_FINDER, LIFX_UDP_PORT, find_by_ip
from ledfx.lifx_library import load_lifx
from ledfx.loop_thread import start_on_loop
from ledfx.messages import Message

if TYPE_CHECKING:
    from lifx import Device as LifxApiDevice
    from lifx import Light, MatrixLight, MultiZoneLight, TileInfo
    from lifx.devices.base import DeviceState
    from lifx.products import MirrorComponentLayout
    from lifx.protocol import packets

_LOGGER = logging.getLogger(__name__)

# LIFX_UDP_PORT is lifx_discovery's, imported above: a test sets it
# here to reach an emulator on a port of its own.


# find_by_ip is lifx_discovery's, imported above: a test puts its own
# network at ledfx.devices.lifx.find_by_ip instead.


# A config value the device detects: shown read-only, left out of the saved
# config until detected, and not in the legacy schema.
_DETECTED: JsonDict = {X_READONLY: True, X_OMIT_DEFAULT: True, X_LEGACY: {"omit": True}}


# Max refresh rate for single bulbs (prevents strobing)
MAX_FPS_LIGHT = 20
# How often async_initialize detects again when the address changes while
# it is detecting.
DETECTION_ATTEMPTS = 3

# Map lifx-async device types to internal type identifiers
LIFX_TYPE_MAP = {
    "Light": "light",
    "HevLight": "light",
    "InfraredLight": "light",
    "MultiZoneLight": "strip",
    "MatrixLight": "matrix",
    "CeilingLight": "matrix",
    "MirrorLight": "mirror",
    "Device": "light",  # Fallback
}

# The lifx-async class a device is driven as, by the class name it was
# found as. Names, not the classes: those are in the library, which is
# not loaded until a light is used. A test may put a class of its own
# here instead of a name.
LIFX_CLASS_MAP: dict[str, "str | type[Light]"] = {
    "MatrixLight": "MatrixLight",
    "CeilingLight": "CeilingLight",
    "MirrorLight": "MirrorLight",
    "MultiZoneLight": "MultiZoneLight",
    "Light": "Light",
    "HevLight": "HevLight",
    "InfraredLight": "InfraredLight",
}
# The class a device of each type is driven as when its own class is not
# in LIFX_CLASS_MAP.
LIFX_CLASS_BY_TYPE: dict[str, "str | type[Light]"] = {
    "light": "Light",
    "strip": "MultiZoneLight",
    "matrix": "MatrixLight",
    "mirror": "MirrorLight",
}


# LIFX chains up to 5 tiles. A picture this many tile widths wide or high has room
# for two tiles and more between each of them.
MOST_TILE_WIDTHS = 16


def are_arranged(tiles: list["TileInfo"]) -> bool:
    """Whether the places of a chain's tiles can be where they hang. Not if one
    lies on another by more than a fifth: nobody has arranged them in the LIFX
    app. Less is only an arrangement by hand, and leaves a chain of 5 so many
    pixels that a virtual on 64 for each tile still has some."""
    places = [(tile.user_x, tile.user_y) for tile in tiles]
    if not all(math.isfinite(x) and math.isfinite(y) for x, y in places):
        return False
    distances = [
        max(abs(x - other_x), abs(y - other_y))
        for (x, y), (other_x, other_y) in combinations(places, 2)
    ]
    return all(0.8 <= distance <= MOST_TILE_WIDTHS - 1 for distance in distances)


def put_in_a_row_unless_arranged(tiles: list["TileInfo"]) -> bool:
    """Give the tiles of a chain that nobody has arranged places side by side,
    in the chain's order. lifx-async lays a frame out by this very list, if it is
    a device's own. Returns whether they needed it."""
    if are_arranged(tiles):
        return False
    tiles[:] = [
        replace(tile, user_x=float(number), user_y=0.0)
        for number, tile in enumerate(tiles)
    ]
    return True


def mirror_positions(layout: "MirrorComponentLayout") -> NDArray[np.intp]:
    """The buffer position of each pixel LedFx drives a Mirror with: the
    front ring, then the back ring reversed. The back ring runs the
    opposite way to the front, so pixel k of each ring then sits in the
    same spot."""
    return np.array(layout.front_positions + layout.back_positions[::-1], dtype=np.intp)


@dataclass(frozen=True)
class LifxSize:
    """How big a LIFX device said it is. A count it does not have, or did
    not report, is 0."""

    pixel_count: int = 0
    zone_count: int = 0
    front_zone_count: int = 0
    # Set when the matrix reported its tiles: the size of the picture they are
    # parts of. Its pixel_count includes the gaps between them.
    matrix_width: int = 0
    matrix_height: int = 0
    extended_multizone: bool = False


@dataclass(frozen=True)
class LifxDetection:
    """What a LIFX device reported about itself, read in one go before it
    is applied to the device."""

    serial: str
    # The lifx-async class name, to connect to it as that class.
    lifx_class: str
    # The type saved in the config (LIFX_TYPE_MAP's, by class name).
    saved_type: str
    # The type it runs as: "light", "strip", "matrix" or "mirror".
    lifx_type: str
    size: LifxSize


def identify(device: "LifxApiDevice[DeviceState]") -> str:
    """The type a LIFX device runs as. The library is loaded already:
    the device was found with it."""
    from lifx import (
        HevLight,
        InfraredLight,
        Light,
        MatrixLight,
        MirrorLight,
        MultiZoneLight,
    )

    # CeilingLight and MirrorLight are subclasses of MatrixLight
    if isinstance(device, MirrorLight):
        return "mirror"
    if isinstance(device, MatrixLight):
        return "matrix"
    if isinstance(device, MultiZoneLight):
        return "strip"
    if isinstance(device, (Light, HevLight, InfraredLight)):
        return "light"
    return LIFX_TYPE_MAP.get(type(device).__name__, "light")


class NoLifxThere(OutputNotReady):
    """No LIFX device was found at the address."""


def no_lifx_answered() -> tuple[type[Exception], ...]:
    """What a question to a LIFX device raises when it does not answer.
    The library is loaded already when this is asked."""
    from lifx.exceptions import (
        LifxConnectionError,
        LifxNetworkError,
        LifxTimeoutError,
    )

    return (
        NoLifxThere,
        LifxTimeoutError,
        LifxConnectionError,
        LifxNetworkError,
        OSError,
    )


class NoTilesYet(Exception):
    """A matrix answered, but has not found its tiles yet. LedFx's own
    error, not the library's: it is raised and caught by name, and the
    class must be the same one before the library is loaded as after."""


async def read_size(device: "LifxApiDevice[DeviceState]", name: str) -> LifxSize:
    """Ask a connected device how big it is: zones, tiles or one pixel. A
    matrix and a strip are asked over the network. Raises the library's
    LifxError if one does not answer, or NoTilesYet if a matrix has not
    found its tiles yet."""
    from lifx import (
        HevLight,
        InfraredLight,
        Light,
        MatrixLight,
        MirrorLight,
        MultiZoneLight,
    )
    from lifx.animation import FrameBuffer

    if isinstance(device, MirrorLight):
        layout = device.layout
        _LOGGER.info(
            "LIFX %s: Mirror with %d zones (front %d, back %d)",
            name,
            layout.zone_count,
            device.front_zone_count,
            device.back_zone_count,
        )
        return LifxSize(
            pixel_count=layout.zone_count,
            zone_count=layout.zone_count,
            front_zone_count=device.front_zone_count,
        )
    if isinstance(device, MatrixLight):
        tiles = await device.get_device_chain()
        if not tiles:
            raise NoTilesYet("the matrix reported no tiles")
        if put_in_a_row_unless_arranged(tiles):
            _LOGGER.warning(
                "LIFX %s: its tiles are not arranged in the LIFX app, so LedFx "
                "takes them to hang side by side",
                name,
            )
        # What the Animator cuts each tile's part of a frame out of.
        canvas = await FrameBuffer.for_matrix(device)
        _LOGGER.info(
            "LIFX %s: Matrix %dx%d (%d pixels)",
            name,
            canvas.canvas_width,
            canvas.canvas_height,
            canvas.canvas_size,
        )
        return LifxSize(
            pixel_count=canvas.canvas_size,
            matrix_width=canvas.canvas_width,
            matrix_height=canvas.canvas_height,
        )
    if isinstance(device, MultiZoneLight):
        zone_count = await device.get_zone_count()
        if not device.capabilities:
            await device.ensure_capabilities()
        extended = bool(
            device.capabilities and device.capabilities.has_extended_multizone
        )
        _LOGGER.info(
            "LIFX %s: Strip with %d zones (extended=%s)", name, zone_count, extended
        )
        return LifxSize(
            pixel_count=zone_count,
            zone_count=zone_count,
            extended_multizone=extended,
        )
    if isinstance(device, (Light, HevLight, InfraredLight)):
        _LOGGER.info("LIFX %s: Single bulb", name)
        return LifxSize(pixel_count=1)
    return LifxSize()


async def detect_lifx_device(ip: str, port: int, name: str) -> LifxDetection | None:
    """Ask the LIFX device at ip what it is and how big it is, or None if
    none answers. Raises the library's LifxError if it does not say how
    big it is: it is not driven at a size it did not report."""
    await load_lifx()
    from lifx.exceptions import LifxNetworkError

    try:
        device = await find_by_ip(ip=ip, port=port)
        if device is None:
            _LOGGER.warning("LIFX %s: No device found at %s during detection", name, ip)
            return None
        async with device:
            lifx_class = type(device).__name__
            saved_type = LIFX_TYPE_MAP.get(lifx_class, "light")
            _LOGGER.info(
                "LIFX %s: Detected %s (%s) serial=%s",
                name,
                lifx_class,
                saved_type,
                device.serial,
            )
            lifx_type = identify(device)
            size = await read_size(device, name)
            return LifxDetection(
                serial=device.serial,
                lifx_class=lifx_class,
                saved_type=saved_type,
                lifx_type=lifx_type,
                size=size,
            )
    except OSError as error:
        # A socket error here is a LIFX network error.
        raise LifxNetworkError(str(error)) from error


def class_to_connect(detection: LifxDetection) -> "type[Light]":
    """The lifx-async class to drive a detected device as: the one it was
    found as, or the usual one for its type. The library is loaded
    already: the device was detected with it."""
    import lifx

    chosen = LIFX_CLASS_MAP.get(
        detection.lifx_class, LIFX_CLASS_BY_TYPE[detection.lifx_type]
    )
    return chosen if isinstance(chosen, type) else getattr(lifx, chosen)


@dataclass(frozen=True)
class LedOrder:
    """The LEDs of a strip or matrix in the order the light takes them."""

    # The width and height of each tile, or None for a strip.
    tile_size: tuple[int, int] | None
    # For each LED, its place on the canvas the tiles form: turned tiles and
    # where they hang are worked in.
    places: tuple[int, ...]

    def source_pixels(self, pixel_count: int) -> tuple[int | None, ...]:
        """For each LED, its pixel in a frame of pixel_count that starts at the
        canvas's first place. LEDs beyond the frame stay dark."""
        return tuple(place if place < pixel_count else None for place in self.places)

    def mirror_pixels(self, layout: "MirrorComponentLayout") -> tuple[int | None, ...]:
        """For each buffer position of a Mirror, its pixel in the frame (front
        ring, then back ring). The unused ones stay dark."""
        positions = mirror_positions(layout).tolist()
        pixel_at = {position: pixel for pixel, position in enumerate(positions)}
        return tuple(pixel_at.get(place) for place in self.places)


async def read_led_order(
    device: "MatrixLight | MultiZoneLight",
) -> LedOrder:
    """Ask a connected light for the order of its LEDs, as lifx-async has it."""
    await load_lifx()
    from lifx import MatrixLight, MultiZoneLight
    from lifx.animation import FrameBuffer

    tile_size = None
    if isinstance(device, MatrixLight):
        tiles = await device.get_device_chain()
        if not tiles:
            raise NoTilesYet("the matrix reported no tiles")
        put_in_a_row_unless_arranged(tiles)
        tile_size = (tiles[0].width, tiles[0].height)
        if any((tile.width, tile.height) != tile_size for tile in tiles):
            raise OutputUnsupported(
                "its tiles have different sizes",
                told=Message(
                    "lifx_tiles_of_different_size",
                    "LedFx can't drive LIFX tiles of different sizes together.",
                ),
            )
    # Also tells lifx-async that frames go to the light without it.
    await device.animator.prepare()
    if isinstance(device, MultiZoneLight):
        canvas = await FrameBuffer.for_multizone(device)
    elif isinstance(device, MatrixLight):
        canvas = await FrameBuffer.for_matrix(device)
    else:
        raise OutputUnsupported(f"{type(device).__name__} takes no frames")
    # apply puts the colors of a canvas in the light's order. Each place's
    # number, sent through it as a color, tells that order.
    numbered = [(place, 0, 0, 0) for place in range(canvas.canvas_size)]
    places = tuple(place for place, _, _, _ in canvas.apply(numbered))
    return LedOrder(tile_size, places)


class LifxFrames:
    """The frames of a matrix, strip or Mirror. lifx-async holds the
    connection for everything else."""

    def __init__(self, device: "Light", sender: LifxSender, pixel_count: int) -> None:
        self.device = device
        self._sender = sender
        self._pixel_count = pixel_count

    def send(self, frame: NDArray[np.generic]) -> None:
        if len(frame) != self._pixel_count:
            raise FrameDropped(f"rendered for {len(frame)} pixels")
        if not self._sender.send(frame):
            raise FrameDropped("the device is behind with its answers")

    def close(self) -> None:
        self._sender.close()


class LossReports(Protocol):
    """Where a bulb's output reports that its colors cannot be sent: the
    device's OutputSupervisor."""

    def report_lost(self, output: "LifxLightOutput", reason: str, /) -> None: ...


class LifxLightOutput:
    """A single bulb: each frame's first pixel is sent as its color, from
    the loop, without waiting for an answer. A color that cannot be sent
    reports the output lost."""

    def __init__(
        self,
        device: "Light",
        loop: asyncio.AbstractEventLoop,
        name: str,
        fade_ms: Callable[[], int],
        losses: LossReports,
    ) -> None:
        self.device = device
        # The packet a color is sent as. The library is loaded already:
        # a bulb is only opened with it.
        from lifx import HSBK, LifxError
        from lifx.protocol import packets

        self._HSBK = HSBK
        self._LifxError = LifxError

        self._set_color = packets.Light.SetColor
        self.loop = loop
        self.name = name
        # How long the bulb fades to each color, read for each frame.
        self.fade_ms = fade_ms
        self.losses = losses
        # The colors being sent, and whether the output closed. Loop
        # only.
        self._sending: set[asyncio.Task[None]] = set()
        self._closed = False

    def send(self, frame: NDArray[np.generic]) -> None:
        pixels = frame.astype(np.dtype("B")).reshape(-1, 3)
        if len(pixels) == 0:
            return
        red, green, blue = pixels[0]
        color = self._HSBK.from_rgb(
            red / 255.0, green / 255.0, blue / 255.0
        ).to_protocol()
        packet = self._set_color(color=color, duration=self.fade_ms())
        start_on_loop(self.loop, self._send_packet(packet))

    async def _send_packet(self, packet: "packets.Light.SetColor") -> None:
        if self._closed:
            return
        this_send = asyncio.current_task()
        if this_send is not None:
            self._sending.add(this_send)
        try:
            await self.device.connection.send_packet(packet)
        except (self._LifxError, OSError) as error:
            self.losses.report_lost(self, f"cannot send to it: {error}")
        finally:
            if this_send is not None:
                self._sending.discard(this_send)

    def close(self) -> None:
        """Cancel the colors still being sent. LifxDevice._disconnect
        then powers the bulb off and closes its connection. Loop only."""
        self._closed = True
        for still_sending in list(self._sending):
            still_sending.cancel()


LifxOutput = ConnectionlessOutput[LifxFrames] | LifxLightOutput


class LifxDevice(NetworkedDevice[LifxOutput]):
    """Unified LIFX device with auto-detection.

    Detects the device's type (bulb, strip, matrix or mirror), size and
    serial before its first connect (_prepare_at), and again after its
    address changes, and configures itself appropriately. Users only need
    to provide an IP.

    The LIFX Mirror reports a 4x13 matrix, but its buffer interleaves two
    closed rings (front and back) rather than forming a spatial grid. LedFx
    drives it as a 50-pixel strip (front zones 0-24, then back zones 49-25)
    and scatters each frame into the device buffer on flush. The back ring is
    reversed because it runs the opposite way to the front, so both rings
    animate in the same direction.
    When a Mirror is added, a "Front" and a "Back" 25-pixel strip virtual are
    created so each ring can run its own effect.
    """

    NAME = "LIFX"
    SUMMARY = "LIFX bulbs, strips, tiles and other lights."
    FINDER = LIFX_FINDER
    # A UDP send never waits.
    SENDS_CAN_WAIT = False

    class Config(NetworkedDevice.Config):
        pixel_count: Annotated[
            int,
            InForms(
                title="Number of LEDs",
                help="LedFx reads it from the light when it connects, so you don't have "
                "to enter it.",
            ),
        ] = Field(1, description="Number of pixels (auto-detected on connect)", ge=1)
        refresh_rate: Annotated[Fps, FRAMES_PER_SECOND] = Field(
            30, description=RATE_DESCRIPTION
        )
        # Detected before the first connect (_prepare_at). Shown, not edited.
        serial: Annotated[
            str | None,
            InForms(
                title="Serial number",
                help="LedFx reads it from the light. It helps you tell several lights "
                "apart.",
                advanced=True,
            ),
        ] = Field(
            None, description="Device serial (detected)", json_schema_extra=_DETECTED
        )
        lifx_class: Annotated[
            str | None,
            InForms(
                title="LIFX class",
                help="What LedFx's LIFX library calls this type of light. Useful when you "
                "report a problem.",
                advanced=True,
            ),
        ] = Field(
            None,
            description="lifx-async device class (detected)",
            json_schema_extra=_DETECTED,
        )
        lifx_type: Annotated[
            str | None,
            InForms(
                title="Kind of light",
                help="What LedFx found: a light with one color, a strip, a matrix or a "
                "mirror.",
                advanced=True,
            ),
        ] = Field(
            None,
            description="Light, strip, matrix or mirror (detected)",
            json_schema_extra=_DETECTED,
        )
        matrix_width: Annotated[
            int | None,
            InForms(
                title="Width (LEDs)",
                help="How many LEDs a matrix has side by side. Other lights have no width.",
                advanced=True,
            ),
        ] = Field(
            None, description="Matrix width (detected)", json_schema_extra=_DETECTED
        )
        matrix_height: Annotated[
            int | None,
            InForms(
                title="Height (LEDs)",
                help="How many rows of LEDs a matrix has. Other lights have no height.",
                advanced=True,
            ),
        ] = Field(
            None, description="Matrix height (detected)", json_schema_extra=_DETECTED
        )

    config = TypedConfig(Config)

    @property
    @override
    def keeps_last_frame(self) -> bool:
        # Closing turns it off.
        return False

    def __init__(self, context: DeviceContext, config: Config) -> None:
        super().__init__(context, config)
        # What the device last reported about itself, and the address it
        # reported it from; None until it has been detected. Guarded by
        # device_lock.
        self._detection: LifxDetection | None = None
        self._detected_at: IPv4Address | None = None

    @property
    def _port(self) -> int:
        """The device's UDP port.

        Deliberately not a schema field: real LIFX devices always listen
        on 56700. The test suite sets it to reach an emulator bound to an
        OS-assigned port.
        """
        return getattr(self.config, "port", LIFX_UDP_PORT)

    @override
    async def async_initialize(self) -> None:
        """Look the address up, and detect the device when it is added or
        loaded, so its size and rings are known before its virtuals are
        made. A config change while it is detected (a new address, or
        what the detection stored) has it look the address up and detect
        again if it still needs to; past DETECTION_ATTEMPTS, the first
        connect detects it."""
        for _attempt in range(DETECTION_ATTEMPTS):
            lookup_config = self._supervisor.config_ticket()
            await self.resolve_address()
            with self.device_lock:
                attempt = OpenAttempt(self._supervisor.config_ticket())
                destination = self.destination
            if destination is None:
                if lookup_config.is_current():
                    # It did not resolve: resolve_address logged why.
                    return
                # The address changed while it was looked up: look the
                # new one up.
                continue
            try:
                await self._prepare_at_once(destination, attempt)
                return
            except OutputNotReady as reason:
                if attempt.is_current():
                    # Detected again before the output first opens.
                    _LOGGER.warning(
                        "LIFX %s: Detection failed: %s", self.log_name, reason
                    )
                    return

    @override
    async def _prepare_at(
        self, destination: IPv4Address, preparation: Preparation
    ) -> None:
        """Detect what the device is, and store it, unless the config
        changed meanwhile."""
        await load_lifx()
        from lifx import LifxError

        try:
            with self._asking(destination, no_answer=no_lifx_answered()):
                detection = await detect_lifx_device(
                    str(destination), self._port, self.log_name
                )
                if detection is None:
                    raise NoLifxThere(f"no LIFX device answered at {destination}")
        except NoTilesYet as error:
            raise OutputNotReady(
                str(error),
                told=Message(
                    "lifx_tiles_not_found",
                    "The LIFX device has not found its tiles yet.",
                ),
            ) from error
        except LifxError as error:
            raise OutputNotReady(str(error)) from error
        with self.device_lock:
            if not preparation.is_current():
                raise OutputNotReady("the config changed while detecting")
            count_before = self.config.pixel_count
            self._use_detection(detection, destination)
            size_changed = self.config.pixel_count != count_before
        # Outside device_lock: the virtuals take their own locks.
        if size_changed:
            # Refit the virtuals' segments to the detected size.
            self._context.events.fire_event(DeviceGeometryChangedEvent(self.id))
        if detection.lifx_type == "matrix":
            self._report_matrix_rows()

    def _use_detection(
        self, detection: LifxDetection, destination: IPv4Address
    ) -> None:
        """Take on what the device at destination reported, and save it.
        The caller holds device_lock."""
        self._detection = detection
        self._detected_at = destination
        size = detection.size
        self._set_config_values(
            serial=detection.serial,
            lifx_class=detection.lifx_class,
            lifx_type=detection.saved_type,
        )
        if size.matrix_height:
            self._set_config_values(
                pixel_count=size.pixel_count,
                matrix_width=size.matrix_width,
                matrix_height=size.matrix_height,
            )
        elif size.pixel_count:
            self._set_config_values(pixel_count=size.pixel_count)

    @override
    def config_updated(self, config: "LifxDevice.Config") -> None:
        super().config_updated(config)
        measured_pixel_count = self._measured_pixel_count()
        if (
            measured_pixel_count is not None
            and self.config.pixel_count != measured_pixel_count
        ):
            # The size the device reported wins over an edit, as on main:
            # frames are never sized for pixels it did not report.
            self._set_config_values(pixel_count=measured_pixel_count)

    def _measured_pixel_count(self) -> int | None:
        """The pixel count the device reported, or None before it is
        detected, or when the device is not at the address it was detected
        at: during an edit that changes the address, the destination is
        unknown until it is looked up again."""
        with self.device_lock:
            detection = self._detection
            detected_here = self._detected_at == self.destination
        if detection is None or not detected_here or not detection.size.pixel_count:
            return None
        return detection.size.pixel_count

    @property
    def running_type(self) -> str | None:
        """The type the device runs as ("light", "strip", "matrix" or
        "mirror"), or None before it is detected."""
        with self.device_lock:
            detection = self._detection
        if detection is None:
            return None
        return detection.lifx_type

    @override
    async def find_sub_virtuals(self) -> list[SubVirtual]:
        """A strip virtual for each ring of a LIFX Mirror. The VirtualManager
        skips a ring that has its virtual already."""
        with self.device_lock:
            detection = self._detection
        if detection is None or detection.lifx_type != "mirror":
            return []
        zone_count = detection.size.zone_count
        if zone_count < 2:
            return []

        front_count = detection.size.front_zone_count or zone_count // 2
        rings = (
            ("front", "Front", 0, front_count - 1),
            ("back", "Back", front_count, zone_count - 1),
        )
        sub_virtuals: list[SubVirtual] = []
        for part, name, start, end in rings:
            sub_virtuals.append(
                SubVirtual(
                    part=part,
                    name=name,
                    icon_name="mdi:mirror",
                    pixel_ranges=[(start, end)],
                    rows=1,
                )
            )
        return sub_virtuals

    @property
    @override
    def matrix_shape(self) -> MatrixShape | None:
        """A LIFX matrix's tiles, once detected, and while the device is at
        the address it was detected at."""
        with self.device_lock:
            detection = self._detection
            detected_here = self._detected_at == self.destination
        if detection is None or not detected_here or detection.lifx_type != "matrix":
            return None
        size = detection.size
        if size.matrix_height < 1 or size.matrix_width < 1:
            return None
        return MatrixShape(rows=size.matrix_height, columns=size.matrix_width)

    @property
    def matrix_width(self):
        with self.device_lock:
            detection = self._detection
        if detection is None or detection.lifx_type != "matrix":
            return 0
        return detection.size.matrix_width

    @property
    def matrix_height(self):
        with self.device_lock:
            detection = self._detection
        if detection is None or detection.lifx_type != "matrix":
            return 0
        return detection.size.matrix_height

    def _report_matrix_rows(self) -> None:
        """Report the matrix height as the device's rows; the VirtualManager
        gives them to the device's own virtual and saves.

        A device that is not a detected matrix has no height: report
        nothing, since a virtual needs at least one row.
        """
        if self.matrix_height < 1:
            return
        self._context.events.fire_event(
            DeviceGeometryChangedEvent(self.id, rows=self.matrix_height)
        )

    @override
    async def _connect_to(
        self, destination: IPv4Address, attempt: OpenAttempt
    ) -> LifxOutput:
        """Connect to the device as the class it was detected as, power it
        on, and stream to it: a color per frame for a single bulb, or the
        whole frame through a LifxSender. Break-before-make: the supervisor
        powers the old connection off first."""
        with self.device_lock:
            detection = self._detection
            pixel_count = self.pixel_count
        if detection is None:
            raise OutputNotReady("the device has not been detected")
        if detection.lifx_type == "strip" and not detection.size.extended_multizone:
            # LifxSender drives only extended multizone strips, and
            # detection read the strip's capabilities: retrying cannot help.
            raise OutputUnsupported(
                "the strip does not support extended multizone",
                told=Message(
                    "lifx_strip_not_supported",
                    "This LIFX strip has no extended multizone mode, which LedFx needs.",
                ),
            )
        await load_lifx()
        device_class = class_to_connect(detection)
        device = device_class(
            serial=detection.serial, ip=str(destination), port=self._port
        )
        try:
            if detection.lifx_type == "light":
                output = await self._open_light(device, destination)
            else:
                output = await self._open_stream(device, destination, pixel_count)
        except BaseException:
            await self._close_after_failure(device)
            raise
        if detection.lifx_type == "matrix":
            self._report_matrix_rows()
        return output

    async def _open_light(
        self, device: "Light", destination: IPv4Address
    ) -> LifxLightOutput:
        """Power a single bulb on. It not answering is expected: no
        traceback."""
        await load_lifx()
        from lifx import LifxError

        try:
            with self._asking(destination, no_answer=no_lifx_answered()):
                await device.ensure_capabilities()
                _LOGGER.info("LIFX %s: Configured as single bulb", self.log_name)
                await device.set_power(True)
        except (LifxError, OSError) as error:
            raise OutputNotReady(f"Connection failed: {error}") from error
        return LifxLightOutput(
            device,
            self._context.loop,
            self.log_name,
            self._fade_ms,
            self._supervisor,
        )

    async def _open_stream(
        self, device: "Light", destination: IPv4Address, pixel_count: int
    ) -> ConnectionlessOutput[LifxFrames]:
        """Power a matrix, Mirror or strip on, and open its stream. A device
        that does not answer is expected (no traceback); another failure keeps
        its traceback."""
        await load_lifx()
        from lifx import CeilingLight
        from lifx.exceptions import LifxTimeoutError

        try:
            with self._asking(destination, no_answer=no_lifx_answered()):
                if isinstance(device, CeilingLight):
                    # Usually done by entering CeilingLight as an async context
                    # manager; built directly for speed, its state is read here,
                    # before set_power.
                    await device.refresh_state()
                # For a Mirror this initialises the state, whose version gives
                # its component layout.
                await device.set_power(True)
            try:
                with self._asking(destination, no_answer=no_lifx_answered()):
                    sender = await self._make_sender(device, destination, pixel_count)
            except BaseException:
                # No output is published, so _disconnect won't do it.
                await self._power_off(device)
                raise
        except NoTilesYet as error:
            told = Message(
                "lifx_tiles_not_found", "The LIFX device has not found its tiles yet."
            )
            raise OutputNotReady(
                f"could not read its layout: {error}", told=told
            ) from error
        except LifxTimeoutError as error:
            raise OutputNotReady(f"could not read its layout: {error}") from error
        frames = LifxFrames(device, sender, pixel_count)
        return ConnectionlessOutput(frames, self._supervisor, self.log_name)

    async def _make_sender(
        self, device: "Light", destination: IPv4Address, pixel_count: int
    ) -> LifxSender:
        await load_lifx()
        from lifx import MatrixLight, MirrorLight, MultiZoneLight

        if not isinstance(device, (MatrixLight, MultiZoneLight)):
            raise OutputUnsupported(f"{type(device).__name__} takes no frames")
        order = await read_led_order(device)
        if isinstance(device, MirrorLight):
            source_pixels = order.mirror_pixels(device.layout)
        else:
            source_pixels = order.source_pixels(pixel_count)
        _LOGGER.info(
            "LIFX %s: streaming %d pixels to %d LEDs",
            self.log_name,
            pixel_count,
            len(source_pixels),
        )
        return LifxSender(
            destination=destination,
            port=self._port,
            serial=bytes.fromhex(device.serial),
            # Names this sender in the light's answers. 0 and 1 are reserved.
            source=secrets.randbelow(2**32 - 2) + 2,
            tile_size=order.tile_size,
            pixel_count=pixel_count,
            source_pixels=source_pixels,
        )

    async def _power_off(self, device: "Light") -> None:
        """Power the device off; a failure is only logged."""
        from lifx import LifxError

        try:
            await device.set_power(False)
        except TimeoutError:
            _LOGGER.warning("LIFX %s: Power off timed out", self.log_name)
        except (LifxError, OSError) as e:
            _LOGGER.warning("LIFX %s: Power off error: %s", self.log_name, e)

    async def _close_after_failure(self, device: "Light") -> None:
        from lifx import LifxError

        try:
            await device.close()
        except (LifxError, OSError):
            _LOGGER.debug("LIFX %s: Device close failed after an error", self.log_name)

    @override
    async def _disconnect(self, output: LifxOutput) -> None:
        """Stop streaming, power the device off and close the connection,
        even if the core cancels the power off at shutdown."""
        from lifx import LifxError

        output.close()
        if isinstance(output, ConnectionlessOutput):
            device = output.sender.device
        else:
            device = output.device
        try:
            await self._power_off(device)
        finally:
            try:
                await device.close()
            except (LifxError, OSError) as e:
                _LOGGER.warning("LIFX %s: Close error: %s", self.log_name, e)

    @property
    def effective_refresh_rate(self):
        """Get refresh rate capped by device type."""
        # Use virtual's rate if available, otherwise device's configured rate
        priority_virtual = self.priority_virtual
        if priority_virtual:
            rate = priority_virtual.refresh_rate
        else:
            rate = frames_drawn(self.max_refresh_rate)

        # Only cap single bulbs to prevent strobing
        if self.running_type == "light":
            return min(rate, MAX_FPS_LIGHT)
        return rate

    @property
    def frame_duration_ms(self):
        """Frame duration in milliseconds for hardware interpolation.

        Subtract 2ms buffer so interpolation completes before next frame arrives.
        """
        return max(1, int(1000 / self.effective_refresh_rate) - 2)

    def _fade_ms(self) -> int:
        """How long a bulb fades to each frame's color: a frame's duration."""
        return self.frame_duration_ms
