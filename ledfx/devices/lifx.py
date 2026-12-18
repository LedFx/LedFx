import logging
from dataclasses import dataclass

import numpy as np
from lifx import (
    HSBK,
    Animator,
    CeilingLight,
    HevLight,
    InfraredLight,
    LifxError,
    Light,
    MatrixLight,
    MirrorLight,
    MultiZoneLight,
    TileInfo,
    find_by_ip,
)
from lifx import Device as LifxApiDevice
from lifx.const import LIFX_UDP_PORT
from lifx.devices.base import DeviceState
from lifx.exceptions import LifxNetworkError, LifxTimeoutError
from lifx.protocol import packets
from numpy.typing import NDArray
from pydantic import Field
from pydantic.json_schema import JsonDict
from typing_extensions import override

from ledfx.configuration.fields import X_LEGACY, X_OMIT_DEFAULT, X_READONLY, Fps
from ledfx.configuration.plugin import TypedConfig
from ledfx.devices import LegacyNetworkedDevice, NetworkedDevice, SubVirtual
from ledfx.events import DeviceGeometryChangedEvent
from ledfx.loop_thread import apply_if_current
from ledfx.utils import AVAILABLE_FPS, async_fire_and_forget, generate_id

_LOGGER = logging.getLogger(__name__)

# A config value the device detects: shown read-only, left out of the saved
# config until detected, and not in the legacy schema.
_DETECTED: JsonDict = {X_READONLY: True, X_OMIT_DEFAULT: True, X_LEGACY: {"omit": True}}


# Max refresh rate for single bulbs (prevents strobing)
MAX_FPS_LIGHT = 20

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

# Map class names to lifx-async device classes for direct instantiation
LIFX_CLASS_MAP = {
    "MatrixLight": MatrixLight,
    "CeilingLight": CeilingLight,
    "MirrorLight": MirrorLight,
    "MultiZoneLight": MultiZoneLight,
    "Light": Light,
    "HevLight": HevLight,
    "InfraredLight": InfraredLight,
}


def numpy_rgb_to_hsbk(rgb_array: np.ndarray, kelvin: int = 3500) -> list:
    """Convert NumPy RGB array to protocol-ready HSBK list.

    Args:
        rgb_array: Shape (N, 3) with RGB values 0-255
        kelvin: Color temperature

    Returns:
        List of (hue, sat, bright, kelvin) tuples for send_frame()
    """
    rgb_norm = rgb_array.astype(np.float32) / 255.0
    r, g, b = rgb_norm[:, 0], rgb_norm[:, 1], rgb_norm[:, 2]

    maxc = np.maximum(np.maximum(r, g), b)
    minc = np.minimum(np.minimum(r, g), b)
    delta = maxc - minc

    v = maxc  # Brightness
    s = np.zeros_like(maxc)
    np.divide(delta, maxc, out=s, where=maxc > 0)  # Saturation

    h = np.zeros_like(r)
    mask = delta > 0

    red_max = mask & (maxc == r)
    h[red_max] = ((g[red_max] - b[red_max]) / delta[red_max]) % 6

    green_max = mask & (maxc == g)
    h[green_max] = (b[green_max] - r[green_max]) / delta[green_max] + 2

    blue_max = mask & (maxc == b)
    h[blue_max] = (r[blue_max] - g[blue_max]) / delta[blue_max] + 4

    h = h / 6  # Normalize to 0-1

    hue_proto = (h * 65535).astype(np.uint16)
    sat_proto = (s * 65535).astype(np.uint16)
    bright_proto = (v * 65535).astype(np.uint16)

    return [
        (int(hue_proto[i]), int(sat_proto[i]), int(bright_proto[i]), kelvin)
        for i in range(len(rgb_array))
    ]


@dataclass
class MatrixLayout:
    """Where a matrix's pixels sit: its width and height, and for each LIFX
    pixel (tile by tile), its index in LedFx's row-major frame."""

    permutation: NDArray[np.int64]
    width: int
    height: int


def matrix_layout(tiles: list[TileInfo]) -> MatrixLayout:
    """Map LedFx's row-major pixel order to the LIFX tile layout, using
    each tile's position (user_x, user_y)."""
    coords = []
    for tile in tiles:
        tile_x = int(tile.user_x)
        tile_y = int(tile.user_y)
        for local_idx in range(tile.width * tile.height):
            local_x = local_idx % tile.width
            local_y = local_idx // tile.width
            coords.append((tile_x + local_x, tile_y + local_y))

    positions = np.array(coords, dtype=np.float32)
    x_min, x_max = positions[:, 0].min(), positions[:, 0].max()
    y_min, y_max = positions[:, 1].min(), positions[:, 1].max()
    width = int(x_max - x_min + 1)
    height = int(y_max - y_min + 1)

    cols = (positions[:, 0] - x_min).astype(np.int32)
    rows = (positions[:, 1] - y_min).astype(np.int32)
    raster_idx = rows * width + cols
    return MatrixLayout(raster_idx.astype(np.int64), width, height)


@dataclass
class LifxDetection:
    """What a LIFX device reported about itself when it was added. Read
    first, then applied to the device in one step. A field left None was
    not reported for this kind of device."""

    serial: str
    # The lifx-async class name, for a direct connect next time.
    lifx_class: str
    # The type saved in the config (LIFX_TYPE_MAP's, by class name).
    saved_type: str
    # The type the device runs as: "light", "strip", "matrix" or "mirror".
    lifx_type: str
    device_type: str | None = None
    zone_count: int | None = None
    front_zone_count: int | None = None
    has_extended: bool = False
    tiles: list[dict[str, int | float]] | None = None
    total_pixels: int | None = None
    matrix: MatrixLayout | None = None
    pixel_count: int | None = None


class LifxDevice(LegacyNetworkedDevice):
    """Unified LIFX device with auto-detection.

    Automatically detects device type (bulb, strip, matrix, or mirror) on
    connection and configures itself appropriately. Users only need to provide
    an IP.

    The LIFX Mirror reports a 4x13 matrix, but its buffer interleaves two
    closed rings (front and back) rather than forming a spatial grid. LedFx
    drives it as a 50-pixel strip (front zones 0-24, then back zones 49-25)
    and scatters each frame into the device buffer on flush. The back ring is
    reversed because it runs the opposite way to the front, so both rings
    animate in the same direction.
    When a Mirror is added, a "Front" and a "Back" 25-pixel strip virtual are
    created so each ring can run its own effect.
    """

    class Config(NetworkedDevice.Config):
        pixel_count: int = Field(
            1, description="Number of pixels (auto-detected on connect)", ge=1
        )
        refresh_rate: Fps = Field(
            next(
                (f for f in AVAILABLE_FPS if f >= 30),
                list(AVAILABLE_FPS)[-1],
            ),
            description="Target rate that pixels are sent to the device",
        )
        # Detected when the device is added (_detect_device_type), so a later
        # connect can skip discovery. Shown, not edited.
        serial: str | None = Field(
            None, description="Device serial (detected)", json_schema_extra=_DETECTED
        )
        lifx_class: str | None = Field(
            None,
            description="lifx-async device class (detected)",
            json_schema_extra=_DETECTED,
        )
        lifx_type: str | None = Field(
            None,
            description="Light, strip, matrix or mirror (detected)",
            json_schema_extra=_DETECTED,
        )
        matrix_width: int | None = Field(
            None, description="Matrix width (detected)", json_schema_extra=_DETECTED
        )
        matrix_height: int | None = Field(
            None, description="Matrix height (detected)", json_schema_extra=_DETECTED
        )

    config = TypedConfig(Config)

    def __init__(self, ledfx, config):
        super().__init__(ledfx, config)
        self._device_type = "LIFX"
        self._device = None  # The lifx-async device object
        self._lifx_type = None  # "light", "strip", or "matrix"
        self._connected = False

        # Strip-specific
        self._zone_count = 1
        self._has_extended = False

        # Matrix-specific
        self._tiles = []
        self._total_pixels = self.config.pixel_count
        self._matrix_width = 0
        self._matrix_height = 0
        self._perm = None

        # Mirror-specific: buffer position of each strip pixel
        self._mirror_positions: np.ndarray | None = None
        self._front_zone_count = 0

        # Animation module for matrix/strip (high performance)
        self._animator = None

    @property
    def _port(self) -> int:
        """The device's UDP port.

        Deliberately not a schema field: real LIFX devices always listen
        on 56700. The test suite sets it to reach an emulator bound to an
        OS-assigned port.
        """
        return getattr(self.config, "port", LIFX_UDP_PORT)

    async def async_initialize(self):
        """Initialize device and auto-detect type during creation."""
        await super().async_initialize()
        await self._detect_device_type()

        # Update virtual rows for matrix devices after detection
        if self._lifx_type == "matrix" and self._matrix_height > 0:
            self._report_matrix_rows()

    async def _detect_device_type(self) -> None:
        """Detect the LIFX device's type, size and serial, and save them, unless
        the device's address changed while it was being read."""
        with self.device_lock:
            lookup = self._address_lookup()
        await apply_if_current(
            self._read_device_type(lookup.address),
            lock=self.device_lock,
            is_current=lookup.is_current,
            apply=self._use_detection,
            failure=LifxError,
            on_failure=self._detection_failed,
        )

    async def _read_device_type(self, ip: str) -> LifxDetection | None:
        """Ask the LIFX device at ip what it is, or None if none answers.
        Changes nothing on this device."""
        try:
            device = await find_by_ip(ip=ip, port=self._port)
            if device is None:
                _LOGGER.warning(
                    "LIFX %s: No device found at %s during detection",
                    self.config.name,
                    ip,
                )
                return None
            async with device:
                return await self._describe(device)
        except OSError as error:
            # A socket error here is a LIFX network error: the one failure
            # _detect_device_type reports.
            raise LifxNetworkError(str(error)) from error

    async def _describe(self, device: LifxApiDevice[DeviceState]) -> LifxDetection:
        """What a connected LIFX device reports about itself. Its type is
        kept even if it then fails to say how big it is, as before the
        detection moved off the device."""
        detection = self._identify(device)
        try:
            await self._read_size(device, detection)
        except (LifxError, OSError) as error:
            _LOGGER.warning(
                "LIFX %s: Could not read the size of the %s: %s",
                self.config.name,
                detection.lifx_type,
                error,
            )
        return detection

    def _identify(self, device: LifxApiDevice[DeviceState]) -> LifxDetection:
        """The device's serial and type, which it reported on connecting."""
        lifx_class = type(device).__name__
        saved_type = LIFX_TYPE_MAP.get(lifx_class, "light")
        detection = LifxDetection(
            serial=device.serial,
            lifx_class=lifx_class,
            saved_type=saved_type,
            lifx_type=saved_type,
        )
        _LOGGER.info(
            "LIFX %s: Detected %s (%s) serial=%s",
            self.config.name,
            lifx_class,
            saved_type,
            device.serial,
        )

        # CeilingLight and MirrorLight are subclasses of MatrixLight
        if isinstance(device, MirrorLight):
            detection.lifx_type = "mirror"
            detection.device_type = "LIFX Mirror"
        elif isinstance(device, MatrixLight):
            detection.lifx_type = "matrix"
            detection.device_type = "LIFX Matrix"
        elif isinstance(device, MultiZoneLight):
            detection.lifx_type = "strip"
            detection.device_type = "LIFX Strip"
        elif isinstance(device, (Light, HevLight, InfraredLight)):
            detection.lifx_type = "light"
            detection.device_type = "LIFX Light"
        return detection

    async def _read_size(
        self, device: LifxApiDevice[DeviceState], detection: LifxDetection
    ) -> None:
        """Add the device's size to detection: zones, tiles or one pixel.
        A matrix and a strip are asked over the network."""
        if isinstance(device, MirrorLight):
            detection.zone_count = device.layout.zone_count
            detection.front_zone_count = device.front_zone_count
            detection.pixel_count = device.layout.zone_count
            _LOGGER.info(
                "LIFX %s: Mirror with %d zones (front %d, back %d)",
                self.config.name,
                device.layout.zone_count,
                device.front_zone_count,
                device.back_zone_count,
            )

        elif isinstance(device, MatrixLight):
            tiles = await device.get_device_chain()
            detection.tiles, detection.total_pixels = self._collect_tile_info(tiles)
            if tiles:
                detection.matrix = matrix_layout(tiles)
                detection.pixel_count = detection.total_pixels
                _LOGGER.info(
                    "LIFX %s: Matrix %dx%d (%d pixels)",
                    self.config.name,
                    detection.matrix.width,
                    detection.matrix.height,
                    detection.total_pixels,
                )
            else:
                _LOGGER.warning(
                    "LIFX %s: Matrix device returned no tiles",
                    self.config.name,
                )

        elif isinstance(device, MultiZoneLight):
            zone_count = await device.get_zone_count()
            detection.zone_count = zone_count
            detection.pixel_count = zone_count
            if not device.capabilities:
                await device.ensure_capabilities()
            detection.has_extended = bool(
                device.capabilities and device.capabilities.has_extended_multizone
            )
            _LOGGER.info(
                "LIFX %s: Strip with %d zones (extended=%s)",
                self.config.name,
                zone_count,
                detection.has_extended,
            )

        elif isinstance(device, (Light, HevLight, InfraredLight)):
            detection.pixel_count = 1
            _LOGGER.info("LIFX %s: Single bulb", self.config.name)

    def _use_detection(self, detection: LifxDetection | None) -> None:
        """Take on what the device reported, and save it. The caller holds
        device_lock."""
        if detection is None:
            return
        self._lifx_type = detection.lifx_type
        if detection.device_type is not None:
            self._device_type = detection.device_type
        if detection.zone_count is not None:
            self._zone_count = detection.zone_count
        if detection.front_zone_count is not None:
            self._front_zone_count = detection.front_zone_count
        if detection.has_extended:
            self._has_extended = True
        if detection.tiles is not None:
            self._tiles = detection.tiles
        if detection.total_pixels is not None:
            self._total_pixels = detection.total_pixels
        if detection.matrix is not None:
            self._perm = detection.matrix.permutation
            self._matrix_width = detection.matrix.width
            self._matrix_height = detection.matrix.height

        self._set_config_values(
            serial=detection.serial,
            lifx_class=detection.lifx_class,
            lifx_type=detection.saved_type,
        )
        if detection.matrix is not None:
            self._set_config_values(
                pixel_count=detection.total_pixels,
                matrix_width=detection.matrix.width,
                matrix_height=detection.matrix.height,
            )
        elif detection.pixel_count is not None:
            self._set_config_values(pixel_count=detection.pixel_count)

    def _detection_failed(self, error: LifxError) -> None:
        """The caller holds device_lock."""
        _LOGGER.warning("LIFX %s: Detection failed: %s", self.config.name, error)

    @override
    async def find_sub_virtuals(self) -> list[SubVirtual]:
        """A strip virtual for each ring of a LIFX Mirror that has none yet."""
        if self._lifx_type != "mirror" or self._zone_count < 2:
            return []

        front_count = self._front_zone_count or self._zone_count // 2
        rings = (
            ("Front", 0, front_count - 1),
            ("Back", front_count, self._zone_count - 1),
        )
        sub_virtuals: list[SubVirtual] = []
        for name, start, end in rings:
            if self._ledfx.virtuals.get(generate_id(f"{self.name}-{name}")):
                continue
            sub_virtuals.append(
                SubVirtual(
                    name=name,
                    icon_name="mdi:mirror",
                    pixel_ranges=[(start, end)],
                    rows=1,
                )
            )
        return sub_virtuals

    @property
    def pixel_count(self):
        if self._lifx_type == "matrix":
            return self._total_pixels
        elif self._lifx_type in ("strip", "mirror"):
            return self._zone_count
        return self.config.pixel_count

    @property
    def is_matrix(self):
        return self._lifx_type == "matrix"

    @property
    def matrix_width(self):
        return self._matrix_width if self._lifx_type == "matrix" else 0

    @property
    def matrix_height(self):
        return self._matrix_height if self._lifx_type == "matrix" else 0

    def _collect_tile_info(self, tiles):
        """Collect tile metadata and compute total pixels.

        Args:
            tiles: List of tile objects from device.get_device_chain()

        Returns:
            Tuple of (tile_list, total_pixels)
        """
        tile_list = []
        total_pixels = 0

        for tile in tiles:
            tile_pixels = tile.width * tile.height
            tile_list.append(
                {
                    "index": tile.tile_index,
                    "width": tile.width,
                    "height": tile.height,
                    "pixels": tile_pixels,
                    "offset": total_pixels,
                    "user_x": tile.user_x,
                    "user_y": tile.user_y,
                }
            )
            total_pixels += tile_pixels

        return tile_list, total_pixels

    async def _create_animator(self):
        """Create Animator for high-performance frame delivery."""
        try:
            ip = self.config.ip_address
            serial = self.config.serial

            if self._lifx_type == "matrix":
                # "" is no key, like a missing lifx_class: both give MatrixLight.
                lifx_class = self.config.lifx_class or ""
                device_cls = LIFX_CLASS_MAP.get(lifx_class, MatrixLight)

                if serial:
                    self._device = device_cls(serial=serial, ip=ip, port=self._port)
                else:
                    self._device = await device_cls.from_ip(ip, port=self._port)

                # This is usually handled by instantiating CeilingLight via an async context manager
                # but for performance reasons, we instantiate directly, so we have to manually update
                # the state before calling set_power.
                if device_cls is CeilingLight:
                    await self._device.refresh_state()

                await self._device.set_power(True)

                self._animator = await Animator.for_matrix(self._device)

            elif self._lifx_type == "mirror":
                if serial:
                    self._device = MirrorLight(serial=serial, ip=ip, port=self._port)
                else:
                    self._device = await MirrorLight.from_ip(ip, port=self._port)

                # set_power() initialises state, which populates the version
                # needed to look up the component layout
                await self._device.set_power(True)

                layout = self._device.layout
                self._zone_count = layout.zone_count
                # The back ring runs the opposite way to the front, so
                # reverse it: pixel k of each ring then sits in the same spot
                self._mirror_positions = np.array(
                    layout.front_positions + layout.back_positions[::-1],
                    dtype=np.intp,
                )
                self._animator = await Animator.for_matrix(self._device)

            elif self._lifx_type == "strip":
                if serial:
                    self._device = MultiZoneLight(serial=serial, ip=ip, port=self._port)
                else:
                    self._device = await MultiZoneLight.from_ip(ip, port=self._port)

                await self._device.set_power(True)
                self._animator = await Animator.for_multizone(self._device)

            self._connected = True
            self._online = True

            _LOGGER.info(
                "LIFX %s: Animator ready (%dx%d, %d pixels)",
                self.name,
                self._animator.canvas_width,
                self._animator.canvas_height,
                self._animator.pixel_count,
            )

            # Update virtual rows for matrix devices
            if self._lifx_type == "matrix":
                self._report_matrix_rows()

        except (LifxError, LifxTimeoutError, OSError) as e:
            _LOGGER.warning(
                "LIFX %s: Animator creation failed: %s",
                self.name,
                e,
                # An offline device is expected; only unexpected errors
                # need a traceback
                exc_info=not isinstance(e, LifxTimeoutError),
            )
            if self._device:
                try:
                    await self._device.close()
                except (LifxError, OSError):
                    _LOGGER.debug(
                        "LIFX %s: Device close failed after animator error",
                        self.name,
                    )
                self._device = None
            self._animator = None
            self._mirror_positions = None
            self._connected = False
            self._online = False

    async def _async_connect(self):
        """Connect to device using saved serial/type for speed."""
        try:
            ip = self.config.ip_address
            serial = self.config.serial
            lifx_type = self.config.lifx_type

            # Use saved info for direct instantiation (faster)
            lifx_class = self.config.lifx_class
            if serial and lifx_type and lifx_class:
                device_cls = LIFX_CLASS_MAP.get(lifx_class, Light)
                self._device = device_cls(serial=serial, ip=ip, port=self._port)
                self._lifx_type = lifx_type
                _LOGGER.info(
                    "LIFX %s: Direct connect as %s (%s)",
                    self.config.name,
                    lifx_class,
                    lifx_type,
                )
            else:
                # Fallback to discovery (slower, 2+ round trips)
                self._device = await find_by_ip(ip=ip, port=self._port)
                if self._device is None:
                    _LOGGER.warning(
                        "LIFX %s: No device found at %s",
                        self.config.name,
                        ip,
                    )
                    self._connected = False
                    self._online = False
                    return
                lifx_class = type(self._device).__name__
                self._lifx_type = LIFX_TYPE_MAP.get(lifx_class, "light")
                _LOGGER.info(
                    "LIFX %s: Discovery connect as %s (%s)",
                    self.config.name,
                    lifx_class,
                    self._lifx_type,
                )

            # Ensure capabilities are populated (strips check extended multizone)
            await self._device.ensure_capabilities()

            # Configure based on type
            if self._lifx_type == "matrix":
                await self._setup_matrix()
            elif self._lifx_type == "strip":
                await self._setup_strip()
            else:
                await self._setup_light()

            # Turn on device
            await self._device.set_power(True)
            self._connected = True
            self._online = True

            # Update virtual rows for matrix devices
            if self._lifx_type == "matrix":
                self._report_matrix_rows()

        except (LifxError, OSError) as e:
            _LOGGER.warning(
                "LIFX %s: Connection failed: %s",
                self.config.name,
                e,
            )
            self._connected = False
            self._online = False

    async def _setup_light(self):
        """Configure for single bulb device."""
        self._device_type = "LIFX Light"
        _LOGGER.info(
            "LIFX %s: Configured as single bulb",
            self.config.name,
        )

    async def _setup_strip(self):
        """Configure for multizone strip device."""
        if not isinstance(self._device, MultiZoneLight):
            return

        self._device_type = "LIFX Strip"
        self._zone_count = await self._device.get_zone_count()

        # Check for extended multizone capability
        if not self._device.capabilities:
            await self._device.ensure_capabilities()

        if (
            self._device.capabilities
            and self._device.capabilities.has_extended_multizone
        ):
            self._has_extended = True

        _LOGGER.info(
            "LIFX %s: Configured as strip with %d zones (extended=%s)",
            self.config.name,
            self._zone_count,
            self._has_extended,
        )

    async def _setup_matrix(self):
        """Configure for matrix device (Tile, Ceiling, etc.)."""
        if isinstance(self._device, (MatrixLight, CeilingLight)):
            self._device_type = "LIFX Matrix"

            # Use saved config if available (from async_initialize)
            if self._tiles and self._perm is not None:
                self._matrix_width = self.config.matrix_width or 0
                self._matrix_height = self.config.matrix_height or 0
                _LOGGER.info(
                    "LIFX %s: Using saved matrix config %dx%d (%d pixels)",
                    self.config.name,
                    self._matrix_width,
                    self._matrix_height,
                    self._total_pixels,
                )
                return

            # Otherwise query the device
            tiles = await self._device.get_device_chain()
            self._tiles, self._total_pixels = self._collect_tile_info(tiles)

            if self._tiles:
                layout = matrix_layout(tiles)
                self._perm = layout.permutation
                self._matrix_width = layout.width
                self._matrix_height = layout.height
                tile_info = ", ".join(
                    f"Tile {t['index']}: {t['width']}x{t['height']} "
                    f"@({t['user_x']},{t['user_y']})"
                    for t in self._tiles
                )
                _LOGGER.info(
                    "LIFX %s: Matrix %dx%d (%d pixels) [%s]",
                    self.config.name,
                    self._matrix_width,
                    self._matrix_height,
                    self._total_pixels,
                    tile_info,
                )
            else:
                _LOGGER.warning(
                    "LIFX %s: Matrix device returned no tiles",
                    self.config.name,
                )

    def _report_matrix_rows(self) -> None:
        """Report the matrix height as the device's rows; the VirtualManager
        gives them to the device's own virtual and saves.

        A matrix that reported no tiles has no height: report nothing, since
        a virtual needs at least one row.
        """
        if self._matrix_height < 1:
            return
        self._ledfx.events.fire_event(
            DeviceGeometryChangedEvent(self.id, rows=self._matrix_height)
        )

    async def _async_disconnect(self):
        """Disconnect from device."""
        if self._device:
            try:
                await self._device.set_power(False)
            except TimeoutError:
                _LOGGER.warning("LIFX %s: Power off timed out", self.name)
            except (LifxError, OSError) as e:
                _LOGGER.warning("LIFX %s: Power off error: %s", self.name, e)
            try:
                await self._device.close()
            except (LifxError, OSError) as e:
                _LOGGER.warning("LIFX %s: Close error: %s", self.name, e)
            self._device = None
            self._connected = False

    def activate(self):
        if self._destination is None:
            super().activate()
            return

        super().activate()
        _LOGGER.debug(
            "LIFX %s: Activating with config refresh_rate=%s, max_refresh_rate=%s",
            self.name,
            self.config.refresh_rate,
            self.max_refresh_rate,
        )

        # Use Animator for matrix/strip (high performance)
        # Keep connection-based for single bulbs
        if self._lifx_type in ("matrix", "strip", "mirror"):
            async_fire_and_forget(
                self._create_animator(),
                loop=self._ledfx.loop,
            )
        else:
            async_fire_and_forget(
                self._async_connect(),
                loop=self._ledfx.loop,
            )

    def deactivate(self):
        if self._animator:
            self._animator.close()
            self._animator = None
        if self._device:
            async_fire_and_forget(
                self._async_disconnect(),
                loop=self._ledfx.loop,
            )
        super().deactivate()

    async def _async_flush(self, data):
        """Send pixel data to single bulb device."""
        if not self._device or not self._connected:
            return
        await self._flush_light(data)

    @property
    def effective_refresh_rate(self):
        """Get refresh rate capped by device type."""
        # Use virtual's rate if available, otherwise device's configured rate
        if self.priority_virtual:
            rate = self.priority_virtual.refresh_rate
        else:
            rate = self.max_refresh_rate

        # Only cap single bulbs to prevent strobing
        if self._lifx_type == "light":
            return min(rate, MAX_FPS_LIGHT)
        return rate

    @property
    def frame_duration_ms(self):
        """Frame duration in milliseconds for hardware interpolation.

        Subtract 2ms buffer so interpolation completes before next frame arrives.
        """
        return max(1, int(1000 / self.effective_refresh_rate) - 2)

    async def _flush_light(self, data):
        """Send color to single bulb - fire and forget, no ack."""
        if not isinstance(self._device, Light):
            return

        try:
            pixels = data.astype(np.dtype("B")).reshape(-1, 3)
            if len(pixels) > 0:
                r, g, b = pixels[0]
                color = HSBK.from_rgb(r / 255.0, g / 255.0, b / 255.0).to_protocol()
                packet = packets.Light.SetColor(
                    color=color, duration=self.frame_duration_ms
                )
                await self._device.connection.send_packet(packet)
        except (LifxError, OSError) as e:
            _LOGGER.warning("LIFX %s: Light flush error: %s", self.config.name, e)

    @override
    def flush(self, data):
        if self._animator:
            # Animation module (synchronous, high performance)
            try:
                pixels = data.astype(np.dtype("B")).reshape(-1, 3)
                if self._mirror_positions is not None:
                    # Scatter zone-ordered pixels into the Mirror's buffer;
                    # unused buffer positions stay black
                    positions = self._mirror_positions[: len(pixels)]
                    canvas = np.zeros((self._animator.pixel_count, 3), dtype=np.uint8)
                    canvas[positions] = pixels[: len(positions)]
                    pixels = canvas
                pixel_count = min(len(pixels), self._animator.pixel_count)
                hsbk_data = numpy_rgb_to_hsbk(pixels[:pixel_count])

                # Pad if needed
                while len(hsbk_data) < self._animator.pixel_count:
                    hsbk_data.append((0, 0, 0, 3500))

                self._animator.send_frame(hsbk_data)
            except (LifxError, LifxTimeoutError, OSError, ValueError) as e:
                _LOGGER.warning(
                    "LIFX %s: Frame send error: %s",
                    self.name,
                    e,
                    exc_info=not isinstance(e, LifxTimeoutError),
                )

        elif self._device and self._connected:
            # Fallback for single bulbs or Animator failure
            async_fire_and_forget(
                self._async_flush(data),
                loop=self._ledfx.loop,
            )
