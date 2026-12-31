import asyncio
import json
import logging
import threading
import time
from collections.abc import (
    Awaitable,
    Callable,
    Collection,
    Generator,
    Iterable,
    Mapping,
    Sequence,
)
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass
from functools import cached_property
from ipaddress import IPv4Address
from typing import (
    TYPE_CHECKING,
    Annotated,
    ClassVar,
    Generic,
    TypeVar,
    TypeVarTuple,
    final,
)

import aiohttp
import numpy as np
import serial
import serial.tools.list_ports
from icmplib import Host as PingResult
from icmplib import async_ping
from ledfx_senders.e131_packet import DEFAULT_PORT
from numpy.typing import NDArray
from pydantic import Field, TypeAdapter, ValidationError
from typing_extensions import override

from ledfx.beat import FRAME_RATES
from ledfx.configuration.fields import (
    RUNTIME_CONTEXT,
    X_REQUIRED,
    DeviceId,
    EnumSource,
    Fps,
    FromSource,
    InForms,
    LiveIds,
    OutputSetting,
    output_setting_fields,
    register_enum_source,
)
from ledfx.configuration.hubs import (
    all_settings,
    hub_of,
    hub_with_same,
    own_settings,
    settings_from,
)
from ledfx.configuration.models import DeviceEntry, HubEntry, PatternPart
from ledfx.configuration.plugin import PluginConfig, TypedConfig
from ledfx.device_patterns import CONNECT_TIMEOUT_S, DevicePatterns
from ledfx.devices.addresses import (
    Host,
    address_not_found,
    address_text,
    normalise_host,
)
from ledfx.devices.context import DeviceContext
from ledfx.devices.frame_sender import FrameSender, WaitingFrame
from ledfx.devices.output_supervisor import (
    FrameDropped,
    OpenAttempt,
    OutputHooks,
    OutputLost,
    OutputNotReady,
    OutputSupervisor,
    OutputT,
    OutputUnsupported,
)
from ledfx.devices.universes import (
    UNIVERSE_SETTING_DIFFERS,
    UniverseUse,
    channels_overlap,
    have_a_universe_in_common,
    why_not_beside,
)
from ledfx.errors import (
    AddressInUse,
    Conflict,
    LedFxError,
    NeedsPairing,
    NotFound,
    NotReady,
    RefusedConfig,
    ensure_writable,
    told_in,
    unknown_type,
)
from ledfx.events import (
    DeviceCreatedEvent,
    DeviceGeometryChangedEvent,
    DevicesUpdatedEvent,
    Resource,
    ResourceChangedEvent,
)
from ledfx.finding import Finder
from ledfx.ids import IdKind, new_id
from ledfx.keep_sending import Repeater
from ledfx.loop_thread import (
    Generation,
    GenerationTicket,
    apply_if_current,
    assert_loop_thread,
    start_on_loop,
)
from ledfx.messages import BadValue, Message, Told
from ledfx.names import (
    ensure_unique_name,
    first_free_name,
    is_blank,
    is_same_name,
    name_and_id,
    stored_name_and_id,
)
from ledfx.preview import PreviewKind
from ledfx.trouble import NO_ANSWER, Contact, Trouble
from ledfx.utils import (
    WLED,
    BaseRegistry,
    RegistryLoader,
    WLEDNoAnswer,
    WLEDRefused,
    clean_ip,
    get_icon_name,
    wled_support_DDP,
)

if TYPE_CHECKING:
    from ledfx.virtuals import Virtual

_LOGGER = logging.getLogger(__name__)

# The result and the arguments of a call _run_blocking runs.
_T = TypeVar("_T")
_Args = TypeVarTuple("_Args")
# Checks a device's new config, (device id, old config, new config), before
# update_config stores it, and refuses it by raising ValueError.
ConfigCheck = Callable[[str, PluginConfig | None, PluginConfig], None]
# Validates a host on its own, as add_new_device does for WLED.
_HOST: TypeAdapter[Host] = TypeAdapter(Host)
_MISSING = object()  # a key absent from the stored config
# Seconds a write to a serial port may block before it fails.
SERIAL_WRITE_TIMEOUT_S = 1.0


@contextmanager
def try_lock(lock: threading.RLock) -> Generator[bool, None, None]:
    """Hold lock if it is free now, without waiting. Yields whether it was;
    releases it on exit if so."""
    acquired = lock.acquire(blocking=False)
    try:
        yield acquired
    finally:
        if acquired:
            lock.release()


@dataclass(frozen=True)
class Preparation:
    """One run of a device's prepare hook (Device._prepare,
    AddressLookupDevice._prepare_at): for one open attempt, in one probe
    generation. The hook stores what it found only while is_current(),
    checked under device_lock: a deactivate, a config change or a new
    address (_prepare_again) since it started makes it stale."""

    attempt: OpenAttempt
    # The probe generation the run started in.
    probe: GenerationTicket

    def is_current(self) -> bool:
        return self.attempt.is_current() and self.probe.is_current()


@dataclass(frozen=True)
class MatrixShape:
    """The grid that LEDs form: a device's, as it reports it, or a virtual's."""

    rows: int
    columns: int


# One segment's pixels, as a virtual hands them to Device.update_pixels:
# (pixels, first device pixel, last device pixel) for a run of pixels, or
# (pixels, device pixel indices) for a scatter (complex segments).
SegmentPixels = (
    tuple[NDArray[np.float64], int, int] | tuple[NDArray[np.float64], NDArray[np.intp]]
)


@dataclass
class SubVirtual:
    """A part of a new device that gets a virtual of its own: a WLED
    segment, a LIFX Mirror ring, a Launchpad pad group. The device finds
    its parts (Device.find_sub_virtuals); the VirtualManager names and
    creates their virtuals (VirtualManager.add_for_device)."""

    # The device's own key for the part, which stays the same while the
    # part exists: "segment-<WLED segment id>", "front", "topbar". The
    # part's virtual records it (VirtualEntry.part_of).
    part: str
    name: str
    # Used when the virtual's name suggests no icon of its own.
    icon_name: str | None
    # (first pixel, last pixel) on the device, one virtual segment each.
    pixel_ranges: list[tuple[int, int]]
    rows: int


# The order in which forms show the settings of a device: the same for every type, among
# those shown at once and among the advanced ones. A setting that isn't here comes after
# these, where its type declares it.
SETTINGS_IN_ORDER = (
    "name",
    "icon_name",
    # Which device it is, or where it is connected.
    "ip_address",
    "com_port",
    "baudrate",
    "gpio_pin",
    "spi_bus",
    "group_name",
    "openrgb_id",
    "port",
    "udp_port",
    "sync_mode",
    # What it has.
    "pixel_count",
    "color_order",
    "rgb_order",
    "white_mode",
    # What LedFx sends.
    "refresh_rate",
    "center_offset",
    "packet_size",
    "universe_size",
    "dmx_start_address",
    "channel_offset",
    "pre_amble",
    "post_amble",
    "pixels_per_device",
)

# What the choices of WHITE_LEDS do (ledfx/devices/utils/rgbw_conversion.py).
WHITE_LED_LINES = {
    "None": "For RGB strips, which only have red, green and blue.",
    "Zero": "White is mixed from red, green and blue.",
    "Brighter": "They light up in addition to red, green and blue.",
    "Accurate": "They make the white part of a color, instead of red, green and blue "
    "together.",
}

# How forms show settings that several device types have.
LED_COUNT = InForms(
    title="Number of LEDs",
    help="How many LEDs the device has. With too low a number, the last ones stay dark.",
)
ICON = InForms(title="Icon", help="The picture beside its name.")
# Strips wired to this computer show these two at once: nothing else can set them there.
COLOR_ORDER = InForms(
    title="Color order",
    help="The order in which the LEDs expect red, green and blue. Try another one if "
    "colors are swapped.",
    advanced=True,
)
WHITE_LEDS = InForms(
    title="White LEDs",
    help="For RGBW strips, which have white LEDs beside the red, green and blue ones. "
    'If yours has none, leave this at "No white LEDs".',
    choice_help=WHITE_LED_LINES,
    advanced=True,
)
FIRST_UNIVERSE = InForms(
    help="DMX sends its data in blocks called universes, each with room for 170 RGB "
    "LEDs. Enter the first one that your device is set to."
)
CHANNELS_BEFORE_LEDS = InForms(
    title="Channels before the LEDs",
    help="For devices that need something before the colors, such as 255 for a dimmer. "
    "Enter values from 0 to 255, separated by commas. Check the device's manual, "
    "because a wrong value can make the light flash constantly.",
    advanced=True,
)
CHANNELS_AFTER_LEDS = InForms(
    title="Channels after the LEDs",
    help="For devices that need something after the colors, such as 255 for a dimmer. "
    "Enter values from 0 to 255, separated by commas, as the device's manual says.",
    advanced=True,
)
LEDS_FOR_EACH_DEVICE = InForms(
    title="LEDs for each device",
    help="For several devices of the same kind in a row: how many LEDs each one has. "
    "LedFx then sends the channels before and after the LEDs for each of them. With 0, "
    "one device has them all.",
    advanced=True,
)
UNIVERSE_CHANNELS = InForms(
    title="Channels in a universe",
    help="How many channels LedFx fills in each universe. 510 is right for most: "
    "that's 170 LEDs with three colors. Use 512 for strips with white LEDs.",
    advanced=True,
)
FRAMES_PER_SECOND = InForms(
    title="Frames per second",
    help="How many pictures LedFx sends per second, at most. More looks smoother. "
    "Choose fewer if the light can't keep up.",
    choice_help={
        "120": "For effects that move on their own. LedFx only checks the music 60 "
        "times a second."
    },
    advanced=True,
)
RATE_DESCRIPTION = (
    "How many frames a second the device gets, at most: "
    f"{', '.join(map(str, FRAME_RATES[:-1]))} or {FRAME_RATES[-1]}. Any other number "
    "becomes the next lower one of these, or the lowest"
)


@BaseRegistry.no_registration
class Device(BaseRegistry, Generic[OutputT]):
    """A device LedFx sends frames to, through one output of type OutputT.

    The output lifecycle is the same for every device. activate and
    deactivate only say whether output is wanted; an OutputSupervisor
    (ledfx/devices/output_supervisor.py) opens and closes the output on
    the event loop, retrying with backoff while the device is unreachable,
    and flush sends through whatever output is open. A device implements
    the hooks, not the lifecycle:

    - _prepare(preparation): probe the device before its first connect
      (its type, its layout). Runs again only when asked to
      (_prepare_again). A device that can connect from what its config
      holds (_can_connect_before_preparing) is prepared in the background
      once its output is published instead. A device with a probe period
      (_probe_period) is probed again every period while its output is
      published, at once after a loss, and again each time output is
      wanted after it was not.
    - _connect(attempt): open the output, blocking calls in the executor
      (_run_blocking).
    - _disconnect(output): close an output _connect returned.
    - _drain(): wait for the device's own background work at shutdown.
    - Config fields marked OutputSetting: the output is opened from them,
      and a change to one reopens it. A device whose output also depends
      on an inherited field adds it in _output_setting_names.

    attempt is the open in flight (OpenAttempt): work that is slow, or
    that stores what it found after an await, checks attempt.is_current()
    first. It goes stale on deactivate, a config change or shutdown. A
    prepare hook gets a Preparation instead, the attempt with the probe
    generation it runs in, which also goes stale on _prepare_again.

    Failures: _prepare and _connect raise OutputNotReady when the device
    cannot be reached yet (retried with backoff), and OutputUnsupported
    when the config can never work (bad settings, refused credentials, a
    missing driver: retried after a config change). Anything else is a
    bug, logged with its traceback. Once open, an output's send raises
    OutputLost when a connection-oriented output stopped working; a
    connectionless (UDP) one keeps sending and reports whether its peer
    answers (report_unreachable, report_reachable). No output catches and
    logs every frame.

    The supervisor holds the output state (wanted, the published output,
    online); the device reads it from there. activate, deactivate, flush,
    online, is_active, async_shutdown and _stop_output are the template:
    devices do not override them.
    """

    # Its type, for people, and what it is for, in one sentence. Every device type
    # of LedFx sets both; one of an extension may not.
    NAME: ClassVar[str] = ""
    SUMMARY: ClassVar[str | None] = None
    # Settings that only find_sub_virtuals reads, so a later change does nothing.
    ONLY_COUNT_WHEN_ADDED: ClassVar[tuple[str, ...]] = ()
    # Settings that such a device can't tell, and whose default is hardly ever right:
    # v2 adds none without them.
    NOT_TOLD: ClassVar[tuple[str, ...]] = ()
    # How LedFx finds such devices by itself, if it can.
    FINDER: ClassVar[Finder | None] = None

    class Config(PluginConfig):
        name: Annotated[str, InForms(help="What you want to call it.")] = Field(
            description="Friendly name for the device",
            json_schema_extra={X_REQUIRED: True},
        )
        icon_name: Annotated[str, ICON] = Field(
            "mdi:led-strip",
            description="https://material-ui.com/components/material-icons/",
        )
        center_offset: Annotated[
            int,
            InForms(
                title="Shift along the device",
                help="Moves the effect along the device by this many LEDs. What goes past "
                "the end comes in again at the start. Below 0, it moves the other way.",
                advanced=True,
            ),
        ] = Field(
            0, description="Number of pixels from the perceived center of the device"
        )
        refresh_rate: Annotated[Fps, FRAMES_PER_SECOND] = Field(
            60, description=RATE_DESCRIPTION
        )

        def multicast_universes(self) -> frozenset[int]:
            """The sACN universes the device sends to their multicast
            groups: none, except for an E1.31 device set to multicast."""
            return frozenset()

        def universe_use(self) -> UniverseUse | None:
            """What an Art-Net or sACN device takes of its universes: None for any
            other device."""
            return None

    config = TypedConfig(Config)

    # DeviceEntry.hardware_id, for a type that tells it.
    hardware_id: str | None = None

    # The config the running output was opened from: its output settings
    # (_output_setting_names) are compared with the current config's.
    # Written when the device is built and when a config change is applied.
    _built_from: PluginConfig | None = None
    # Seconds async_shutdown waits for the output to close.
    OUTPUT_CLOSE_TIMEOUT_S: ClassVar[float] = 4.0
    # Seconds the whole of async_shutdown may take (closing the output,
    # then draining) before the device manager gives up on the device.
    SHUTDOWN_TIMEOUT_S: ClassVar[float] = 5.0
    # Whether a send can wait: on a serial line, a TCP connection, a DTLS
    # stream or a strip's driver. Such a device sends from a thread of its
    # own (FrameSender), while output is wanted, and the light is drawn
    # without waiting for it. A UDP send never waits. Every device class
    # says which it is (tests/test_frame_sender.py checks).
    SENDS_CAN_WAIT: ClassVar[bool] = False
    # Seconds until take_back tries again, while a send holds device_lock.
    TAKE_BACK_AGAIN_S: ClassVar[float] = 0.02
    # Seconds between two log lines about sends that fail with a bug.
    SEND_ERROR_LOG_INTERVAL_S: ClassVar[float] = 5.0

    def __init__(self, context: DeviceContext, config: PluginConfig) -> None:
        self._context = context
        self._config = config
        self._segments = []
        # Held while _virtuals_objs is worked out and kept, or forgotten.
        self._virtuals_objs_lock = threading.Lock()
        # The _virtuals_objs that priority_virtual chose from, and its choice. None
        # after a change of the segments, until it chooses again.
        self._priority_choice: tuple[list[Virtual] | None, Virtual | None] = (
            None,
            None,
        )
        self._pixels = None
        # Held while a light writes its pixels in there, and while they are copied to
        # be sent: another thread may draw another light of this device. A leaf.
        self._pixels_lock = threading.Lock()
        # Sent in place of _pixels while a test pattern shows (DevicePatterns).
        self._pattern: NDArray[np.float64] | None = None
        # Whether the light is let go (let_go), and whether it was in use then,
        # or something has come to use it since. Changed under device_lock.
        self._is_let_go = False
        self._used_while_let_go = False
        # Whether black is sent in place of what is drawn (show_black).
        self._shows_black = False
        # Whether a frame has gone out to it since LedFx started.
        self._was_sent_a_frame = False
        # The next try of a take_back that a send held up. Loop only.
        self._taking_back: asyncio.TimerHandle | None = None
        # How many times turn_unused_pixels_black blacked out lit pixels, and
        # how many of those the last frame sent by update_pixels included.
        self._blackouts = 0
        self._blackouts_sent = 0
        self.lock = threading.Lock()
        self._built_from = self.config
        # Held while a frame is sent and while the config changes, so no
        # frame is sent from, and no output opens for, a half-applied
        # config. An output closes only after the sends using it finish
        # (the supervisor counts them in sending()). The output state is
        # the supervisor's, behind its own lock: reading it never waits for
        # a send.
        self.device_lock = threading.RLock()
        # Sends the frames while output is wanted, for a device whose sends
        # can wait (SENDS_CAN_WAIT). Changed under device_lock.
        self._frame_sender: FrameSender[OutputT] | None = None
        # When the sender last logged a send that failed with a bug.
        self._send_error_logged_at = float("-inf")
        self._deleted = False  # see mark_deleted
        # Nobody knows it yet, and nobody will if adding it fails.
        self.is_being_added = False
        # Advanced by _prepare_again: what _prepare found out is out of
        # date (a new address).
        self._probe_generation = Generation()
        # The probe generation _prepare last succeeded in, if any.
        self._prepared_in: GenerationTicket | None = None
        # Holds the output state: whether output is wanted, the published
        # output, and whether the device is online.
        self._supervisor: OutputSupervisor[OutputT] = OutputSupervisor(
            context.loop,
            OutputHooks(
                device_name=self._name_for_log,
                address=self._address_for_people,
                open_output=self._open_output,
                close_output=self._disconnect,
                online_changed=self._announce_online_state,
                interrupt_open=self._interrupt_open,
                prepare_published=self._prepare_published,
                probe_period=self._probe_period,
                probe_published=self._probe_published,
            ),
        )

    def update_config(
        self,
        config: Mapping[str, object],
        *,
        runtime: bool = False,
        before_applying: ConfigCheck | None = None,
        _expected_config: PluginConfig | None = None,
    ) -> None:
        """runtime=True for API writes: also check the live choices (serial ports)
        this update changes. Unchanged ones are not rechecked, as a port may be
        unplugged, and the frontend sends the whole stored config back.

        before_applying(device id, old config, new config) runs once the
        new config is validated, before it is stored, and refuses it by
        raising ValueError."""
        # Only publication/output replacement belongs under device locks.
        # Virtual callbacks can join rendering or acquire Virtual.lock.
        with self.lock:
            old_config = self._config
            # Reject stale executor results before any update context can alter
            # the running output. Virtual callbacks remain outside both locks.
            if _expected_config is not None and old_config is not _expected_config:
                return
            stored = (
                old_config.as_dict() if old_config is not None else dict[str, object]()
            )
            changed = frozenset(
                k for k, v in config.items() if stored.get(k, _MISSING) != v
            )
            with self._config_update_context(changed):
                context = {**RUNTIME_CONTEXT, "fields": changed} if runtime else None
                config = stored | dict(config)

                validated_config = (
                    type(self).config_model().model_validate(config, context=context)
                )
                if before_applying is not None:
                    before_applying(self.id, old_config, validated_config)
                self._config = validated_config

                # Each override passes the config on with super(), so every
                # class in the hierarchy hears about it once.
                try:
                    self.config_updated(validated_config)
                except Exception:
                    # The update failed; keep the config the device is running with.
                    self._config = old_config
                    raise

                self._apply_new_config()

        # Names only: configs can hold credentials such as a Hue DTLS key.
        _LOGGER.info(
            "Device %s config updated (changed keys: %s).", self.name, sorted(changed)
        )

        # Fired outside the device locks. The VirtualManager fits the
        # virtuals on this device to its new config (VirtualManager.
        # fit_to_device): segments, refresh rate, a rebuilt output.
        self._context.events.fire_event(DeviceGeometryChangedEvent(self.id))

    @override
    def _set_config_values(self, **changes: object) -> None:
        """Store values the device found out itself (a probed pixel count),
        and reopen the output if one it was opened from changed. For every
        device that probes (WLED, LIFX, Twinkly, E1.31's channel layout).
        It does not refit the virtuals on the device: a device whose probe
        can change its geometry fires DeviceGeometryChangedEvent itself,
        outside device_lock, as WLED and LIFX do."""
        with self.device_lock:
            super()._set_config_values(**changes)
            self._apply_new_config()

    @override
    def _save_config(self) -> None:
        if self.id:
            self._context.save_device_config(self.id, self._config)

    @classmethod
    def mac_address_of(cls, hardware_id: str | None) -> str | None:
        """The MAC address that a hardware_id of this type is, as
        aa:bb:cc:dd:ee:ff. None unless a type says that its hardware_id is one: it
        can be a name or a serial number, and what looks like a MAC address can be
        another one than that of the light's network card."""
        return None

    @property
    def mac_address(self) -> str | None:
        """None while LedFx doesn't know it, or can't be sure of it."""
        return self.mac_address_of(self.hardware_id)

    def store_hardware_id(self, hardware_id: str | None) -> None:
        """Remember which one it is (DeviceEntry.hardware_id), also over a restart.
        None forgets it."""
        before = self.mac_address
        self.hardware_id = hardware_id
        self._context.save_hardware_id(self.id, hardware_id)
        # Only v2 shows the MAC address, so only v2's clients hear of a change.
        if self.mac_address != before and not (self._deleted or self.is_being_added):
            self._context.events.fire_event(
                ResourceChangedEvent(Resource.DEVICE, self.id)
            )

    def _apply_new_config(self) -> None:
        """Bring the output and the pixel buffer up to the config just
        stored. The caller holds device_lock."""
        # Reopen the output when a setting it was opened from changed.
        # Under device_lock: from here on, the open output gets no frames,
        # which are rendered for the new config.
        if self._output_changed():
            self._built_from = self.config
            self._supervisor.config_changed()
        # The pixel buffer is sized on activate; resize a live one here so
        # segment writes and clears match the new pixel count.
        if self._pixels is not None and len(self._pixels) != self.pixel_count:
            self._pixels = np.zeros((self.pixel_count, 3))

    @contextmanager
    def _config_update_context(
        self, changed: frozenset[str]
    ) -> Generator[None, None, None]:
        """Output ownership/rollback boundary, excluding virtual callbacks:
        the config changes under device_lock, so no output opens or sends
        from a half-applied config. changed holds the keys the update
        writes a new value to. An override wraps this one."""
        with self.device_lock:
            yield

    def keep_to(self, hub: HubEntry) -> None:
        """The device is behind hub, which may know its bridge by now: nobody else
        gets a request."""

    def config_updated(self, config):
        """The device's config changed to config (already self.config).
        An override rebuilds what the change affects, and calls
        super().config_updated(config) first."""

    def _output_setting_names(self) -> frozenset[str]:
        """The names of the config fields the output is opened from: those
        marked OutputSetting. A device whose output also depends on an
        inherited field adds its name in an override."""
        return frozenset(output_setting_fields(type(self.config)))

    def _output_changed(self) -> bool:
        """Whether an output setting differs from the config the running
        output was opened from."""
        built_from = self._built_from
        if built_from is None:
            return True
        names = set(self._output_setting_names())
        settings_now = self.config.model_dump(include=names)
        return settings_now != built_from.model_dump(include=names)

    @property
    def pixel_count(self) -> int:
        return int(getattr(self.config, "pixel_count"))  # noqa: B009 - declared by subclasses

    @property
    def known_pixel_count(self) -> int | None:
        """pixel_count, or None while LedFx has yet to read it from the device
        (a WLED's LEDs, a Hue zone's lights)."""
        return getattr(self.config, "pixel_count", None)

    @property
    def matrix_shape(self) -> MatrixShape | None:
        """The grid the device's LEDs form, as the device itself reports it
        (a WLED set up as a matrix, a LIFX tile, a Twinkly curtain). None when
        it reports none, or LedFx has yet to read it. Its own virtual's rows
        are the user's to change, and may differ."""
        return None

    @property
    def address(self) -> str | None:
        """Where the device is, for people to read: a host, a serial port or
        the universes it listens to. None when there is nothing to tell."""
        return None

    @final
    def is_active(self) -> bool:
        """Whether output is wanted (activate), whether or not it has
        opened yet: frames are rendered for the device meanwhile. So they are
        while the light is let go: the previews show them."""
        return self._supervisor.wanted or self._used_while_let_go

    def update_pixels(
        self,
        virtual_id: str,
        data: Sequence[SegmentPixels],
        copy_sent_frame: bool = False,
    ) -> NDArray[np.float64] | None:
        """Write a virtual's segments into the device's frame; when the
        virtual is the device's priority virtual, send the frame.

        Returns a copy of the frame sent, taken before the flush (some
        senders convert the frame in place), when copy_sent_frame is set
        and this call sent a frame; otherwise None. The virtual publishes
        that copy (DeviceFrames.publish)."""
        # Read once: a deactivate on another thread may drop the buffer
        # after the check.
        frame_buffer = self._pixels
        if not self.is_active() or frame_buffer is None:
            _LOGGER.warning("Cannot update pixels of inactive device %s", self.name)
            return None

        # update each segment from this virtual, and nobody sends a part of them
        with self._pixels_lock:
            for item in data:
                if len(item) == 2:
                    # New scatter mode: (pixels, dst_indices)
                    pixels, dst_indices = item
                    if pixels.shape[0] != 0:
                        try:
                            frame_buffer[dst_indices] = pixels
                        except (IndexError, ValueError, TypeError) as e:
                            _LOGGER.warning(
                                "Device %s: scatter assignment failed - "
                                "dst_indices shape: %s, "
                                "pixels shape: %s, error: %s",
                                self.name,
                                np.shape(dst_indices),
                                pixels.shape,
                                e,
                            )
                else:
                    # Legacy range mode: (pixels, start, end)
                    pixels, start, end = item
                    # protect against an empty race condition
                    if pixels.shape[0] != 0 and (
                        np.shape(pixels) == (3,)
                        or np.shape(frame_buffer[start : end + 1]) == np.shape(pixels)
                    ):
                        frame_buffer[start : end + 1] = pixels

        # Only the priority virtual should flush to prevent multiple virtuals
        # from fighting over the device buffer
        priority_virtual = self.priority_virtual
        if priority_virtual:
            if virtual_id == priority_virtual.id:
                # Priority virtual flushes after all virtuals have updated their pixels
                # Read before the frame: a clear after this point may be
                # missing from it, so it isn't counted as sent.
                blackouts_in_frame = self._blackouts
                # Read before the frame too: a pattern that starts after this
                # point may be missing from it.
                pattern_in_frame = self.shows_pattern
                frame = self._frame_to_send()
                if frame is None:  # deactivated by another thread meanwhile
                    return None
                sent_frame = frame.copy() if copy_sent_frame else None
                self._flush_assembled(frame, is_pattern=pattern_in_frame)
                self._blackouts_sent = blackouts_in_frame
                return sent_frame
        else:
            _LOGGER.warning(
                "Flush skipped as %s has no priority_virtual", self.log_name
            )
        return None

    def _frame_to_send(self) -> NDArray[np.float64] | None:
        """The assembled frame, which no other light of this device changes while it
        is sent. None while no output is wanted."""
        registered, _ = self._priority_choice
        # None: the segments changed just now, and there may be more lights.
        if registered is not None and len(registered) < 2:
            return self.assemble_frame()
        with self._pixels_lock:
            frame = self.assemble_frame()
            return None if frame is None else frame.copy()

    def _flush_assembled(self, frame: NDArray[np.float64], *, is_pattern: bool) -> None:
        """Send frame, or black in its place while the light shows black. A test
        pattern always shows. A light that is let go gets nothing else, though it
        may be open for one."""
        if is_pattern:
            self.flush(frame)
        elif self._shows_black:
            self.flush(np.zeros_like(frame))
        elif not self._is_let_go:
            self.flush(frame)

    @property
    def is_lit_by_a_virtual(self) -> bool:
        """Whether a virtual that runs sends it frames: not one that is only
        drawn for its preview."""
        return any(
            virtual.runs and not virtual.config.preview_only
            for virtual in self._virtuals_objs
        )

    @property
    def may_show_the_last_frame(self) -> bool:
        """Whether the light may still show what LedFx sent it last, also when
        nothing uses it now."""
        return self._was_sent_a_frame and self.keeps_last_frame

    @final
    def show_black(self, shows_black: bool) -> None:
        """Send black in place of what is drawn from the next frame on, or what
        is drawn again. The previews show that all the time. A light that is let
        go shows black too, and closes again afterwards. Loop only."""
        assert_loop_thread(self._context.loop)
        self._shows_black = shows_black
        if not shows_black:
            self._close_if_let_go()

    @final
    def keep_showing_black(self) -> None:
        """Send black again after show_black. The output of a light that is let go
        opens for that; while a send holds device_lock it stays closed, until this
        is called again. Loop only."""
        assert_loop_thread(self._context.loop)
        with try_lock(self.device_lock) as locked:
            if locked and self._used_while_let_go and not self._supervisor.wanted:
                self._want_output()
        self.repeat_frame()

    def assemble_frame(self):
        """
        Assembles the frame to be flushed. Currently this will just return
        the active channels pixels, but will eventually handle things like
        merging multiple segments segments and alpha blending channels.
        A test pattern shows in place of them, unless the number of pixels
        has just changed (DevicePatterns makes a new one then).
        """
        frame = self._pixels
        if frame is None:  # no output is wanted
            return None
        pattern = self._pattern
        if pattern is not None and len(pattern) == len(frame):
            frame = pattern

        if self.config.center_offset:
            frame = np.roll(frame, self.config.center_offset, axis=0)
        return frame

    def shown_frame(self) -> NDArray[np.float64] | None:
        """A copy of what the device shows now, for a preview that starts. None
        while no output is wanted."""
        frame = self.assemble_frame()
        return None if frame is None else frame.copy()

    @property
    def shows_pattern(self) -> bool:
        """Whether a test pattern shows: the device is in use then, also when
        no virtual runs on it."""
        return self._pattern is not None

    @final
    def open_for_pattern(self) -> None:
        """Want output for a test pattern, which also a light that is let go
        shows, until end_pattern. Loop only."""
        assert_loop_thread(self._context.loop)
        with self.device_lock:
            if not self.is_active():
                self.activate()
            if self._is_let_go:
                self._want_output()

    def show_pattern(self, frame: NDArray[np.float64]) -> None:
        """Send frame in place of what the virtuals draw, from the next frame
        on, until end_pattern."""
        self._pattern = frame

    async def send_pattern(self) -> None:
        """Send the test pattern now, if one shows. Loop only."""
        await self._run_blocking(self._send_shown_pattern)

    def _send_shown_pattern(self) -> None:
        # Under device_lock, so that none goes out after end_pattern.
        with self.device_lock:
            if self.shows_pattern:
                self._send_assembled_frame()

    @final
    def close_unless_pattern(self) -> None:
        """Close a light that is let go again, when no test pattern came after
        open_for_pattern."""
        self._close_if_let_go()

    def end_pattern(self, *, to_black: bool = False) -> None:
        """Send what the virtuals drew last: they may not draw now. With to_black
        send black instead, as LedFx stops. A light that is let go closes again
        instead."""
        with self.device_lock:
            self._pattern = None
            if to_black:
                self._turn_pixels_black()
            if self._is_let_go and not self._shows_black:
                self._close_let_go()
            else:
                self._send_assembled_frame()

    def _send_assembled_frame(self) -> None:
        frame = self.assemble_frame()
        if frame is not None:
            self._flush_assembled(frame, is_pattern=self.shows_pattern)

    @final
    def activate(self) -> None:
        """Want output. The supervisor opens it on the loop: frames sent
        before it opens are dropped. While the light is let go, it opens
        when the light is taken back. Safe from any thread."""
        # The buffer frames are assembled in exists while output is wanted:
        # both change under device_lock, so a deactivate on another thread
        # cannot come between them. want only queues work on the loop.
        with self.device_lock:
            self._pixels = np.zeros((self.pixel_count, 3))
            if self._is_let_go:
                self._used_while_let_go = True
            else:
                self._want_output()

    def _want_output(self) -> None:
        """Have the supervisor open the output. The caller holds
        device_lock."""
        if not self._supervisor.wanted and self._probe_period() is not None:
            # A device probed while it streams may have changed while
            # it was not wanted (a reflashed WLED): probe it again
            # before, or behind, its next output.
            self._prepare_again()
        self._supervisor.want()
        # want does nothing once the device is shutting down: a sender
        # made then would never be told to end.
        wanted = self._supervisor.wanted
        if wanted and self.SENDS_CAN_WAIT and self._frame_sender is None:
            self._frame_sender = FrameSender(
                self._name_for_log(), self._send_waiting, self._drop_waiting
            )

    @final
    def deactivate(self) -> None:
        """Close the output, on the loop. Safe from any thread."""
        with self.device_lock:
            self._used_while_let_go = False
            self._supervisor.unwant()
            self._pixels = None
            self._finish_frame_sender()

    @property
    def keeps_last_frame(self) -> bool:
        """Whether the light may go on showing the last frame it got, once
        its output has closed. False for one that then goes back to what it
        does by itself, or that closing the output turns off."""
        return True

    @property
    def stays_black(self) -> bool:
        """Whether the light stays black after a black frame, when no other
        comes or its output closes. False for one that then goes back to what it
        does by itself, or may, as LedFx can't tell what receives the frames."""
        return True

    @final
    def let_go(self) -> None:
        """Close the output, for something else to light the device, until
        take_back. What runs on the device goes on, and its previews; no
        frame is sent. A light that would keep the last frame gets a black
        one first. Loop only."""
        assert_loop_thread(self._context.loop)
        self._stop_taking_back()
        with self._locked_for_letting_go():
            if self._is_let_go:
                return
            self._is_let_go = True
            self._used_while_let_go = self._supervisor.wanted
            self._close_if_let_go()

    def _locked_for_letting_go(self) -> AbstractContextManager[object]:
        """A sender holds device_lock for as long as its send takes, and the loop
        must not wait for that. What let_go changes, it changes on the loop alone,
        and the sender lets no frame follow the black one (FrameSender.finish).
        Without a sender, device_lock sees to that."""
        return nullcontext() if self.SENDS_CAN_WAIT else self.device_lock

    def _close_if_let_go(self) -> None:
        """Close a light that is let go, unless it shows a test pattern or
        black (show_black)."""
        with self._locked_for_letting_go():
            if self._is_let_go and not self.shows_pattern and not self._shows_black:
                self._close_let_go()

    def _close_let_go(self) -> None:
        """Close the output of a light that is let go. The caller holds
        device_lock, or is let_go."""
        if not self._supervisor.wanted:
            return
        if self.keeps_last_frame:
            self._send_black_and_no_more()
        self._supervisor.unwant()
        self._finish_frame_sender()

    @final
    def take_back(self) -> None:
        """Open the output again after let_go, if anything uses the device.
        While a send holds device_lock, which can take a second on a serial
        line, the light stays let go and this is tried again: the loop must
        not wait for the send. Loop only."""
        assert_loop_thread(self._context.loop)
        self._stop_taking_back()
        with try_lock(self.device_lock) as locked:
            if not locked:
                self._taking_back = self._context.loop.call_later(
                    self.TAKE_BACK_AGAIN_S, self.take_back
                )
                return
            self._is_let_go = False
            if self._used_while_let_go:
                self._want_output()
                self._used_while_let_go = False

    def _stop_taking_back(self) -> None:
        """Drop the next try of take_back, if one is to come. Loop only."""
        if self._taking_back is not None:
            self._taking_back.cancel()
            self._taking_back = None

    def _send_black_and_no_more(self) -> None:
        """Send a black frame that nothing drawn meanwhile comes after. The
        caller is _close_let_go, which then stops wanting output."""
        black = np.zeros((self.pixel_count, 3))
        if self._frame_sender is not None:
            opened = self._supervisor.start_send()
            if opened is not None:
                self._frame_sender.finish(WaitingFrame(black, opened))
            return
        try:
            self.flush(black)
        except Exception:
            _LOGGER.warning(
                "Device %s: could not send black before letting it go",
                self.log_name,
                exc_info=True,
            )

    def _finish_frame_sender(self) -> None:
        """Let the sender send the frame that waits, the black one when the
        lights go out, and end. The caller holds device_lock."""
        if self._frame_sender is not None:
            self._frame_sender.finish()
            self._frame_sender = None

    @final
    def flush(self, data: NDArray[np.generic]) -> None:
        """Send a frame through the published output. The frame is dropped
        while none is open for the current config. Holding device_lock
        while sending keeps the config from changing under the frame; the
        supervisor does not close the output until the send has finished.

        A device whose sends can wait (SENDS_CAN_WAIT) hands a copy to its
        sender instead, and returns at once: the caller never waits for its
        output, nor for device_lock while the sender holds it."""
        if self.SENDS_CAN_WAIT:
            self._hand_over(data)
            return
        with self._locked_for_sending() as locked:
            if not locked:
                return
            opened = self._supervisor.start_send()
            if opened is None:
                return
            sent = False
            try:
                sent = self._send_through(opened.output, data)
            finally:
                self._supervisor.finish_send(opened.output, sent)

    def _hand_over(self, data: NDArray[np.generic]) -> None:
        """Give the sender a copy of the frame: the drawing goes on in the
        buffer it came from, and some outputs convert a frame in place."""
        sender = self._frame_sender
        if sender is None:  # output is not wanted
            return
        opened = self._supervisor.start_send()
        if opened is None:
            return
        sender.hand_over(WaitingFrame(np.array(data, copy=True), opened))

    def _send_waiting(self, waiting: WaitingFrame[OutputT]) -> None:
        """Send a frame handed over, on the sender's thread: unless the
        config has changed since (the frame was drawn for the old one), and
        also once output is no longer wanted, so that the black frame goes
        out before the output closes. Never raises."""
        output = waiting.opened.output
        sent = False
        try:
            with self._locked_for_sending() as locked:
                if locked and waiting.opened.ticket.is_current():
                    sent = self._send_through(output, waiting.frame)
        except Exception:
            now = time.monotonic()
            if now - self._send_error_logged_at >= self.SEND_ERROR_LOG_INTERVAL_S:
                self._send_error_logged_at = now
                _LOGGER.exception("Device %s: sending a frame failed", self.name)
        finally:
            self._supervisor.finish_send(output, sent)

    def _drop_waiting(self, waiting: WaitingFrame[OutputT]) -> None:
        """A frame handed over is not sent: a newer one took its place."""
        self._supervisor.finish_send(waiting.opened.output, False)

    def _send_through(self, output: OutputT, data: NDArray[np.generic]) -> bool:
        """Send data through output, with device_lock held. Returns whether
        the frame went through. An output that stopped working is reported
        lost: the supervisor reopens it."""
        try:
            output.send(data)
            self._was_sent_a_frame = True
        except FrameDropped:
            return False
        except OutputLost as error:
            self._supervisor.report_lost(output, error, told=error.told)
        return True

    async def wait_until_output_settles(self, timeout: float) -> bool:
        """Wait, at most timeout seconds, until the output has done what
        was last asked of it: opened, closed, or failed and is waiting to
        retry. Returns whether it got there. Loop only."""
        return await self._supervisor.wait_until_idle(timeout)

    @contextmanager
    def _locked_for_sending(self) -> Generator[bool, None, None]:
        """Hold device_lock for one send; yields whether it is held. A
        device that would rather drop a frame than wait yields False while
        another thread holds it."""
        with self.device_lock:
            yield True

    def _prepare_again(self) -> None:
        """Run _prepare before the next connect: what it probed may have
        changed (a new address). The caller holds device_lock."""
        self._probe_generation.next()

    @final
    async def async_shutdown(self) -> None:
        """Stop the device's output, then drain its background work, before
        the core stops its executor. Loop only.

        Subclasses override the steps, not this method, so the order
        holds for every device and no override has to chain to super()."""
        self._shutdown_begins()
        await self._stop_output()
        await self._drain()

    @final
    async def _stop_output(self) -> None:
        """Stop wanting output, and wait for the supervisor to close it.
        Called by async_shutdown after _shutdown_begins. Loop only."""
        self._stop_taking_back()
        with self.device_lock:
            self._used_while_let_go = False
            self._finish_frame_sender()
        await self._supervisor.shutdown(self.OUTPUT_CLOSE_TIMEOUT_S)

    def leave_anothers_light(self) -> None:
        """See AddressLookupDevice: the others have no address to lose."""

    # Implemented by each device (see the class docstring).

    def _shutdown_begins(self) -> None:
        """Called by async_shutdown before anything else, for a device that
        limits how long its shutdown takes. Loop only."""

    async def _prepare(self, preparation: Preparation) -> None:
        """Probe the device before its first connect, and again after
        _prepare_again. Store what it finds only while preparation
        is_current(); otherwise, or if the device can't be probed, raise
        OutputNotReady, and it runs again before the next connect. Loop
        only."""

    async def _connect(self, attempt: OpenAttempt) -> OutputT:
        """Open the output. Loop only."""
        raise NotImplementedError

    async def _disconnect(self, output: OutputT) -> None:
        """Close an output _connect returned. Loop only."""
        output.close()

    async def _drain(self) -> None:
        """Wait for the device's own background work (service tasks, cleanup
        retries). Called last by async_shutdown, once _stop_output has
        returned, which it does at its timeout with the output maybe
        still closing: this must not rely on the output being closed.
        Loop only."""

    async def _run_blocking(
        self,
        function: Callable[[*_Args], _T],
        *args: *_Args,
        discard: Callable[[_T], None] | None = None,
    ) -> _T:
        """Run function(*args) in the executor, and return its result, as
        DeviceContext.run_blocking. discard closes the result of a call
        whose waiter was cancelled. Loop only."""
        return await self._context.run_blocking(function, *args, discard=discard)

    # Called by the supervisor (OutputHooks).

    async def _open_output(self, attempt: OpenAttempt) -> OutputT:
        """Prepare the device if it is not yet, then connect. Loop only.
        AddressLookupDevice looks its address up first."""
        if not self._put_off_preparing(attempt):
            await self._prepare_once(attempt)
        return await self._connect(attempt)

    def _can_connect_before_preparing(self) -> bool:
        """Whether an open may connect before the prepare hook has run,
        from what the config already holds (a WLED's stored LED count).
        The supervisor then prepares the device in the background once
        the output is published. By default, no: the device is prepared
        first. Called with device_lock held."""
        return False

    @final
    def _put_off_preparing(self, attempt: OpenAttempt) -> bool:
        """Whether this open connects without preparing first: the device
        needs preparing, and can connect before it is. If so, attempt asks
        the supervisor to prepare it once the output is published. Loop
        only."""
        with self.device_lock:
            if not self._can_connect_before_preparing():
                return False
            if self._preparation_needed(attempt) is None:
                return False
        attempt.prepare_after_publishing()
        return True

    async def _prepare_published(self, attempt: OpenAttempt) -> None:
        """Prepare the device behind the output attempt published
        (OutputHooks.prepare_published). Loop only."""
        await self._prepare_once(attempt)

    def _probe_period(self) -> float | None:
        """Seconds between probes of the device while its output is
        published, to notice behind the output that it changed (a new
        LED count) or stopped answering; it is also probed at once after
        a loss, and again each time output is wanted after it was not.
        None, the default: it is prepared only until that first succeeds.
        Any thread."""
        return None

    @final
    async def _probe_published(self, attempt: OpenAttempt) -> None:
        """Run the prepare hook again behind the output attempt published,
        whether or not it has succeeded (OutputHooks.probe_published).
        Loop only."""
        with self.device_lock:
            self._prepare_again()
        await self._prepare_published(attempt)

    @final
    async def _prepare_once(self, attempt: OpenAttempt) -> None:
        """Run _prepare, unless it has succeeded since the last
        _prepare_again. Raises OutputNotReady if attempt went stale
        meanwhile (see _mark_prepared). Loop only."""
        preparation = self._preparation_needed(attempt)
        if preparation is not None:
            await self._prepare(preparation)
            self._mark_prepared(preparation)

    def _preparation_needed(self, attempt: OpenAttempt) -> Preparation | None:
        """A preparation for attempt, in the probe generation now, or None
        if the prepare hook has succeeded since the last _prepare_again."""
        with self.device_lock:
            if self._is_prepared():
                return None
            return Preparation(attempt, self._probe_generation.current())

    def _is_prepared(self) -> bool:
        """Whether the prepare hook has succeeded since the last
        _prepare_again."""
        with self.device_lock:
            return self._prepared_in is not None and self._prepared_in.is_current()

    def _mark_prepared(self, preparation: Preparation) -> None:
        """Record that the prepare hook succeeded in preparation's probe
        generation: still out of date if _prepare_again ran meanwhile. A
        config change that the probe itself stored (a new LED count) does
        not make it run again. Raises OutputNotReady if the attempt went
        stale meanwhile, so it connects for no config it was not opened
        for: the supervisor opens anew at once if output is still
        wanted."""
        with self.device_lock:
            self._prepared_in = preparation.probe
            if not preparation.attempt.is_current():
                raise OutputNotReady("superseded while preparing")

    def _name_for_log(self) -> str:
        return self.name

    def _address_for_people(self) -> str | None:
        return self.address

    def _announce_online_state(self) -> None:
        """Tell the frontend the device's online state may have changed,
        unless the device is deleted."""
        if not self._deleted:
            self._context.events.fire_event(DevicesUpdatedEvent(self.id))

    def mark_deleted(self) -> None:
        """The device has left the registry: what its output still reports
        while it closes is told to nobody. Loop only."""
        self._deleted = True

    def _interrupt_open(self) -> None:
        """End an open in flight early, if it can be: a device whose
        connect blocks for seconds (Hue's DTLS handshake) closes what it
        is connecting. By default the open finishes, and its output is
        closed unpublished. Called once per open that goes stale, on the
        loop."""

    @property
    @override
    def id(self) -> DeviceId:
        return DeviceId(super().id)

    @property
    def name(self):
        return self.config.name

    @property
    def log_name(self) -> str:
        """The device as the log shows it, where its name alone may not say
        which one it is."""
        return name_and_id(self.name, self.id)

    @property
    def max_refresh_rate(self):
        """How many frames a second it can get. What a light says needn't be a rate
        that LedFx draws (frames_drawn)."""
        return self.config.refresh_rate

    @property
    def refresh_rate(self):
        priority_virtual = self.priority_virtual
        if priority_virtual:
            return priority_virtual.refresh_rate
        else:
            _LOGGER.warning(
                "refresh_rate() set 30 as %s has no priority_virtual", self.log_name
            )
            return 30

    @property
    def priority_virtual(self):
        """The virtual whose frames the device sends: of those that ran when
        the segments changed last, the first with the highest refresh rate."""
        with self._virtuals_objs_lock:
            registered = self._virtuals_objs
        chosen_from, chosen = self._priority_choice
        if chosen_from is not registered:
            chosen = max(
                (virtual for virtual in registered if virtual.runs),
                key=lambda virtual: virtual.refresh_rate,
                default=None,
            )
            with self._virtuals_objs_lock:
                # Not after a change meanwhile: a light in there may be removed.
                if self.__dict__.get("_virtuals_objs") is registered:
                    self._priority_choice = (registered, chosen)
        return chosen

    @cached_property
    def _virtuals_objs(self):
        """The virtuals registered here, skipping any the VirtualManager no
        longer has."""
        registered = []
        for virtual_id in self.virtuals:
            virtual = self._context.virtuals.get(virtual_id)
            if virtual is not None:
                registered.append(virtual)
        return registered

    @property
    def active_virtuals(self):
        """
        list of id of the virtuals active on this device.
        it's a list bc there can be more than one virtual streaming
        to a device.
        """
        return [virtual.id for virtual in self._virtuals_objs if virtual.active]

    @property
    @final
    def online(self) -> bool:
        """Whether the device answers: an output opened, or its address
        resolved, since it last failed. Never waits for a frame being
        sent."""
        return self._supervisor.online

    @property
    @final
    def trouble(self) -> Trouble | None:
        """Why the device is offline, in a sentence for people, and since
        when; None exactly while it is online. Never waits for a frame
        being sent."""
        return self._supervisor.trouble

    @property
    def contact(self) -> Contact:
        """Whether the device answered when LedFx last asked it something.
        By default LedFx asks nothing, and can't know."""
        return "unknown"

    @cached_property
    def virtuals(self):
        return [segment[0] for segment in self._segments]

    def overlapping_virtuals(
        self, virtual_id: str, pixel_ranges: Sequence[tuple[int, int]]
    ) -> set[str]:
        """The ids of the other virtuals registered here whose pixels overlap
        pixel_ranges (inclusive start and end pixels). Changes nothing: the
        VirtualManager decides what runs."""
        overlapping: set[str] = set()
        for other_id, segment_start, segment_end in self._segments:
            if other_id == virtual_id:
                continue
            for start_pixel, end_pixel in pixel_ranges:
                if segment_start <= end_pixel and start_pixel <= segment_end:
                    overlapping.add(other_id)
        return overlapping

    def add_segments_batch(
        self, virtual_id: str, segments: Sequence[tuple[int, int]]
    ) -> None:
        """Register a virtual's segments (inclusive start and end pixels) on
        this device. It does not check for overlaps: the VirtualManager
        pauses the virtuals in the way (see overlapping_virtuals)."""
        needs_cache_invalidation = virtual_id not in (
            segment[0] for segment in self._segments
        )
        for start_pixel, end_pixel in segments:
            self._segments.append((virtual_id, start_pixel, end_pixel))

        if needs_cache_invalidation:
            self.invalidate_cached_props()

    def clear_virtual_segments(self, virtual_id):
        """Its pixels stay as they are until turn_unused_pixels_black: another
        virtual may be about to take them."""
        self._segments = [
            segment for segment in self._segments if segment[0] != virtual_id
        ]

        self.invalidate_cached_props()

    def turn_pixels_black_of(self, virtual_id: str) -> None:
        """They stay its own. The next frame shows it."""
        pixels = self._pixels
        if pixels is None:
            return
        for owner_id, start, end in self._segments:
            if owner_id == virtual_id:
                pixels[start : end + 1] = 0

    def turn_unused_pixels_black(self) -> None:
        """With flush_on_deactivate, turn the pixels black that no virtual has.
        The next frame shows it, or flush_cleared_frame when none follows."""
        pixels = self._pixels
        if pixels is None or not self._context.settings.flush_on_deactivate:
            return
        is_unused = np.ones(len(pixels), dtype=bool)
        for _virtual_id, start, end in self._segments:
            is_unused[start : end + 1] = False
        if pixels[is_unused].any():
            pixels[is_unused] = 0
            # Counted after the zero fill, so a frame that reads this count
            # already holds the black pixels.
            self._blackouts += 1

    def flush_cleared_frame(self) -> None:
        """Send one black frame for pixels turned black since the last flush.

        Call before deactivating a device no active virtual uses:
        turn_unused_pixels_black only zeroes the buffer, and no renderer is
        left to send it. A virtual whose clear_frame already flushed black
        leaves nothing unsent.
        """
        if self._blackouts_sent == self._blackouts:
            return
        self._blackouts_sent = self._blackouts
        if not self.is_active():
            return
        try:
            self.flush(np.zeros((self.pixel_count, 3)))
        except Exception:
            _LOGGER.warning(
                "Device %s: could not send black before deactivating",
                self.name,
                exc_info=True,
            )

    def send_black(self) -> NDArray[np.float64] | None:
        """Turn every pixel black and send that, once: everything was just
        paused, so no renderer sends another frame. The segments stay. A test
        pattern goes on in place of the black, which shows once it ends.

        Returns a black frame for the previews: also when the light is offline,
        as after any other frame, and under a test pattern, as nothing gives
        them another when it ends. None for a device in no use, or when the
        send raised."""
        self._turn_pixels_black()
        frame = self._send_pixels(on_error=logging.WARNING)
        return None if frame is None else np.zeros((len(frame), 3))

    def keep_black(self) -> None:
        """Send black again, as send_black did, to a light that nothing draws
        for."""
        self._turn_pixels_black()
        self._send_pixels(on_error=logging.DEBUG)

    def repeat_frame(self) -> None:
        """Send again what the light shows, while nothing draws for it."""
        self._send_pixels(on_error=logging.DEBUG)

    def _turn_pixels_black(self) -> None:
        if self._pixels is not None:
            self._pixels[:] = 0

    def _send_pixels(self, *, on_error: int) -> NDArray[np.float64] | None:
        """Send the pixels as they are, or the test pattern in their place, and
        return the frame. None for a device in no use, or after an error: that is
        logged at the level on_error, and costs no other device its frame. Waits
        for no send that hangs."""
        if not self.is_active() or self._pixels is None:
            return None
        try:
            frame = self.assemble_frame()
            if frame is None:
                return None
            # A copy: some senders convert the frame in place.
            self._flush_assembled(frame.copy(), is_pattern=self.shows_pattern)
        except Exception:
            _LOGGER.log(
                on_error,
                "Device %s: could not send to it while nothing draws",
                self.log_name,
                exc_info=True,
            )
            return None
        return frame

    def invalidate_cached_props(self):
        # Without the lock, the drawing thread could keep what it worked out from
        # the segments before a change.
        with self._virtuals_objs_lock:
            for prop in ["_virtuals_objs", "virtuals"]:
                self.__dict__.pop(prop, None)
            # A light names its devices too: with both, a removed one would stay, with
            # its pictures, until Python looks for such circles.
            self._priority_choice = (None, None)

    async def find_sub_virtuals(self) -> list[SubVirtual]:
        """The parts of this new device that get a virtual of their own.

        DeviceManager.add_new_device asks once, when the device is set up,
        and makes their virtuals with the device's own
        (VirtualManager.add_for_device).
        A device with parts (WLED segments, LIFX Mirror rings) overrides
        this; most have none."""
        return []


@BaseRegistry.no_registration
class AddressLookupDevice(Device[OutputT]):
    """A device reached over the network at an address it looks up.
    Opening its output looks up its address (_address: a host name or an
    IP), unless a refresh has just done so, then prepares the device for
    the result and connects to it: a subclass implements
    _prepare_at(destination, preparation) and _connect_to(destination,
    attempt). _prepare and _connect are not used, and are final here so
    that nothing implements them by mistake. A device with no address to
    look up (E1.31 multicast) connects through _connect_without_address.
    A change of address, or a lookup that finds a new destination for the
    same address, prepares the device again, and reopens its output.
    """

    def __init__(self, context: DeviceContext, config: PluginConfig) -> None:
        super().__init__(context, config)
        # What the address last resolved to, written by every lookup (the
        # one an open makes, and resolve_address). None before one succeeds,
        # after the address changes, and while there is no address to look
        # up. Guarded by device_lock.
        self._destination: IPv4Address | None = None
        # A new destination a refresh (resolve_address) found, for the
        # next open to connect to without looking it up again. Guarded by
        # device_lock.
        self._refreshed_destination: IPv4Address | None = None
        # What came of the last question (_asking), and the address that it
        # went to: another one may be another device. Always written as a
        # whole, so that it is read without device_lock: a frame that waits for
        # the device holds that.
        self._last_contact: tuple[IPv4Address, Contact] | None = None

    async def async_initialize(self):
        await self.resolve_address()

    @property
    @override
    def contact(self) -> Contact:
        last_contact = self._last_contact
        if last_contact is None:
            return "unknown"
        asked_at, contact = last_contact
        return contact if asked_at == self._destination else "unknown"

    def _note_contact(self, asked_at: IPv4Address, contact: Contact) -> None:
        """What came of a question to the device at this address. Loop only."""
        if asked_at != self._destination:
            return  # it has another address by now
        before = self.contact
        self._last_contact = (asked_at, contact)
        self._tell_new_contact(before)

    def _is_now_at(self, destination: IPv4Address) -> None:
        """Take on what the address resolved to. What another address answered
        no longer counts. The caller holds device_lock. Loop only."""
        before = self.contact
        self._destination = destination
        self._tell_new_contact(before)

    def _tell_new_contact(self, before: Contact) -> None:
        """Only v2 shows contact, so only v2's clients hear of a change."""
        if self.contact != before and not (self._deleted or self.is_being_added):
            self._context.events.fire_event(
                ResourceChangedEvent(Resource.DEVICE, self.id)
            )

    @contextmanager
    def _asking(
        self,
        destination: IPv4Address,
        *,
        no_answer: type[Exception] | tuple[type[Exception], ...],
        answered: type[Exception] | tuple[type[Exception], ...] = (),
    ) -> Generator[None, None, None]:
        """Around one question to the device at destination, and nothing else:
        notes whether it answered. no_answer is what the question raises when
        the device does not, but for the kinds of it in answered. Any other error
        is about its answer. Loop only."""
        try:
            yield
        except answered:
            self._note_contact(destination, "answered")
            raise
        except no_answer:
            self._note_contact(destination, "no_answer")
            raise
        except Exception:
            self._note_contact(destination, "answered")
            raise
        self._note_contact(destination, "answered")

    def _address(self) -> Host | None:
        """The address to look up, or None if the output needs none. Called
        with device_lock held."""
        raise NotImplementedError

    def _address_settings(self) -> frozenset[str]:
        """The config fields _address reads."""
        raise NotImplementedError

    @contextmanager
    @override
    def _config_update_context(
        self, changed: frozenset[str]
    ) -> Generator[None, None, None]:
        with super()._config_update_context(changed):
            old_address = self._address()
            old_destination = self._destination
            if changed & self._address_settings():
                # Maybe not the new address's: config_updated must not
                # use it.
                self._destination = None
            try:
                yield
            finally:
                if self._address() == old_address:
                    # Rejected, or no change of address.
                    self._destination = old_destination
            if "port" in changed:
                # Nobody was asked at the new one.
                self._last_contact = None
            if self._address() != old_address:
                # The new address may be another device.
                self._refreshed_destination = None
                if self.hardware_id is not None:
                    self.store_hardware_id(None)
                self._prepare_again()

    @property
    def destination(self) -> IPv4Address | None:
        """What the address last resolved to, or None until a lookup
        succeeds."""
        return self._destination

    async def resolve_address(self) -> None:
        """Look the address up again now (a refresh). A new result reopens
        the output to it; a wanted output that is failing is retried at
        once. Loop only."""
        with self.device_lock:
            address = self._address()
            config = self._supervisor.config_ticket()
        if address is None:
            return
        await apply_if_current(
            self._look_up(address),
            lock=self.device_lock,
            is_current=config.is_current,
            apply=self._use_destination,
            failure=OutputNotReady,
            on_failure=self._mark_unresolved,
        )

    @final
    async def _prepare_after_adding(self) -> None:
        """Look the address up and prepare the device there, as its first
        open would: for async_initialize, so that what the prepare hook
        finds (an LED count, a zone) is known before the device's
        virtuals are made. Raises OutputNotReady if the address does not
        resolve or the hook is not ready, and OutputUnsupported as the
        hook does.

        A value the hook stores can reopen the output, which makes this
        preparation's own attempt stale: that is no failure, as long as
        the device is still prepared in the probe generation the hook ran
        in (no new address came meanwhile). Loop only."""
        await self.resolve_address()
        with self.device_lock:
            # After the lookup, which reopens the output to a new address.
            attempt = OpenAttempt(self._supervisor.config_ticket())
            destination = self.destination
            address = self._address()
        if destination is None:
            told = address_not_found(address) if address else NO_ADDRESS
            raise OutputNotReady("its address did not resolve", told=told)
        try:
            await self._prepare_at_once(destination, attempt)
        except OutputNotReady:
            if not self._is_prepared():
                raise

    @final
    async def _look_up(self, address: Host) -> IPv4Address:
        """What address resolves to now (DeviceContext.look_up). The one
        lookup the device makes: an open and a refresh both use it. Raises
        OutputNotReady if it does not resolve. Loop only."""
        return await self._context.look_up(address)

    def _use_destination(self, destination: IPv4Address) -> None:
        """Act on what a refresh found. The caller holds device_lock."""
        _LOGGER.info("Device %s: Resolved destination to %s", self.name, destination)
        if destination != self._destination:
            self._is_now_at(destination)
            # An output open, or opening, to the old address reopens to
            # this one, without looking it up again.
            self._refreshed_destination = destination
            # The same host at a new address may be another device.
            self._prepare_again()
            self._supervisor.config_changed()
        self._supervisor.report_lookup(found=True)
        self._supervisor.retry_now()

    def _mark_unresolved(self, error: OutputNotReady) -> None:
        """A refresh did not find the address. The caller holds
        device_lock."""
        _LOGGER.warning("Device %s: %s", self.name, error)
        self._supervisor.report_lookup(found=False, told=error.told)

    @final
    @override
    async def _open_output(self, attempt: OpenAttempt) -> OutputT:
        """Look the address up, unless a refresh has just found it, then
        prepare the device for it if it is not yet, and connect to it.
        Loop only."""
        with self.device_lock:
            address = self._address()
            destination = self._refreshed_destination
            self._refreshed_destination = None
        if address is None:
            return await self._connect_without_address(attempt)
        if destination is None:
            destination = await self._look_up(address)
            with self.device_lock:
                # Don't keep or use an address looked up for a config, or a
                # wish, that changed meanwhile: the supervisor opens anew.
                if not attempt.is_current():
                    raise OutputNotReady("superseded while looking up the address")
                if destination != self._destination:
                    # The same host at a new address may be another device.
                    self._prepare_again()
                self._is_now_at(destination)
        if self._is_anothers_light(destination):
            raise OutputNotReady(
                "the light of another device has its address",
                told=Message(
                    "device_address_has_another_light",
                    "Another device's light is at this address.",
                ),
            )
        if not self._put_off_preparing(attempt):
            await self._prepare_at_once(destination, attempt)
        return await self._connect_to(destination, attempt)

    def _is_anothers_light(self, destination: IPv4Address) -> bool:
        # One whose own light isn't known can be a second device for that one.
        return self.hardware_id is not None and self._context.lights.is_anothers(
            self.type, self.id, self.hardware_id, str(destination)
        )

    @final
    @override
    def leave_anothers_light(self) -> None:
        """Stop sending to the address of the device's light when the light of
        another device answers there. Loop only."""
        with self.device_lock:
            output, destination = self._supervisor.output, self._destination
        if (
            output is not None
            and destination is not None
            and self._is_anothers_light(destination)
        ):
            self._supervisor.report_lost(
                output,
                "the light of another device has its address",
                told=Message(
                    "device_address_has_another_light",
                    "Another device's light is at this address.",
                ),
            )

    def _has_left(self, address: str) -> bool:
        """Whether the light at this address isn't the device's own any more. Then
        an output closes without a word to it: another device may light it. Loop
        only."""
        return self._context.lights.has_left(
            self.type, self.id, self.hardware_id, address
        )

    @override
    async def _prepare_published(self, attempt: OpenAttempt) -> None:
        """Prepare the device at the destination its published output was
        opened to: a new destination makes attempt stale. Loop only."""
        with self.device_lock:
            if not attempt.is_current():
                raise OutputNotReady("superseded before preparing")
            destination = self._destination
        if destination is None:
            # Opened without an address (E1.31 multicast): nothing to probe.
            return
        await self._prepare_at_once(destination, attempt)

    @final
    async def _prepare_at_once(
        self, destination: IPv4Address, attempt: OpenAttempt
    ) -> None:
        """Run _prepare_at for destination, unless it has succeeded since
        the last _prepare_again. Raises OutputNotReady if attempt went
        stale meanwhile (see _mark_prepared). Loop only."""
        preparation = self._preparation_needed(attempt)
        if preparation is not None:
            await self._prepare_at(destination, preparation)
            self._mark_prepared(preparation)

    @final
    @override
    async def _prepare(self, preparation: Preparation) -> None:
        """Not used: an AddressLookupDevice prepares in _prepare_at."""
        raise NotImplementedError("an AddressLookupDevice prepares in _prepare_at")

    @final
    @override
    async def _connect(self, attempt: OpenAttempt) -> OutputT:
        """Not used: an AddressLookupDevice connects in _connect_to."""
        raise NotImplementedError("an AddressLookupDevice connects in _connect_to")

    async def _prepare_at(
        self, destination: IPv4Address, preparation: Preparation
    ) -> None:
        """Probe the device at destination, a looked-up address, before its
        first connect (see Device._prepare). Loop only."""

    async def _connect_to(
        self, destination: IPv4Address, attempt: OpenAttempt
    ) -> OutputT:
        """Open the output to destination, a looked-up address. Loop
        only."""
        raise NotImplementedError

    async def _connect_without_address(self, attempt: OpenAttempt) -> OutputT:
        """Open the output when _address is None: no lookup is needed (E1.31
        multicast). By default there is no output without an address.
        Loop only."""
        raise OutputUnsupported("no address is configured", told=NO_ADDRESS)


@BaseRegistry.no_registration
class NetworkedDevice(AddressLookupDevice[OutputT]):
    """A device reached at the address in its config (ip_address)."""

    class Config(Device.Config):
        ip_address: Annotated[
            Host,
            OutputSetting(),
            InForms(
                title="Address",
                help="The device's IP address or host name. Your router usually lists it.",
            ),
        ] = Field(
            description="Hostname or IP address of the device",
            json_schema_extra={X_REQUIRED: True},
        )

    config = TypedConfig(Config)

    @property
    @override
    def address(self) -> str:
        return self.config.ip_address

    @override
    def _address(self) -> Host:
        return self.config.ip_address

    @override
    def _address_settings(self) -> frozenset[str]:
        return frozenset({"ip_address"})


NO_ADDRESS = Message(
    "device_address_missing", "The device has no address in its settings."
)


def _no_answer(error: BaseException) -> Told:
    """What to tell a user about an error: the words that LedFx has for it, or for its
    cause, if any. Not its text: a library's can hold the URL of the request, and a
    Nanoleaf's holds its token."""
    cause = error.__cause__ or error
    for one in (error, cause):
        told: Told | None = getattr(one, "told", None)
        if told is not None:
            return told
    _LOGGER.warning("The device did not answer as expected (%s)", type(cause).__name__)
    return Message(
        "device_answer_not_expected",
        "The device didn't answer, or didn't answer the way LedFx expects.",
    )


class OddReply(BadValue):
    """The device answered something else than it should. The ValidationError
    of the answer, which is not one of the user's settings, is its cause or,
    when the answer can hold a token, its bad_answer: a traceback quotes the
    cause. An answer that is not even JSON has neither."""

    def __init__(
        self, reason: str, *, told: Message, bad_answer: ValidationError | None = None
    ) -> None:
        super().__init__(told, v1_text=reason)
        self.bad_answer = bad_answer


class NotPaired(Exception):
    """The device lets LedFx in only once someone has pressed its button. Its
    text is what v1 answers; told is for that person, and says what to do."""

    def __init__(self, reason: str, *, told: Message) -> None:
        super().__init__(reason)
        self.told = told


# Shutdowns that outlived their device's SHUTDOWN_TIMEOUT_S, by the name
# of their device: held so they are not garbage collected while they run
# on.
_shutdowns_left_running: dict[asyncio.Task[None], str] = {}


def _shutdown_left_running_finished(shutdown: asyncio.Task[None]) -> None:
    """Forget a shutdown that outlived its deadline, now it has finished,
    and log the failure it ended in, naming its device."""
    device_name = _shutdowns_left_running.pop(shutdown)
    if shutdown.cancelled():
        return
    error = shutdown.exception()
    if error is not None:
        _LOGGER.warning(
            "Device %s: async shutdown failed after it was left running",
            device_name,
            exc_info=error,
        )


async def shut_down(device: Device) -> None:
    """Shut device down, giving up after its SHUTDOWN_TIMEOUT_S, and
    logging a failure: the other devices still shut down.

    A shutdown that runs over is left running, not cancelled: a blocking
    call in it (_run_blocking) cannot be cut short, and would hold up a
    cancel just as long. The core's executor still waits for such a call
    when it shuts down."""
    shutdown = asyncio.create_task(device.async_shutdown())
    finished, _ = await asyncio.wait({shutdown}, timeout=device.SHUTDOWN_TIMEOUT_S)
    if shutdown not in finished:
        _shutdowns_left_running[shutdown] = device.name
        shutdown.add_done_callback(_shutdown_left_running_finished)
        _LOGGER.warning(
            "Device %s: shutdown did not finish within %s s; left running",
            device.name,
            device.SHUTDOWN_TIMEOUT_S,
        )
        return
    error = shutdown.exception()
    if error is not None:
        _LOGGER.warning("Device %s: async shutdown failed", device.name, exc_info=error)


def looked_up_destination(device: Device) -> IPv4Address | None:
    """What device's address last resolved to, if it looks one up."""
    if isinstance(device, AddressLookupDevice):
        return device.destination
    return None


def serial_ports() -> list[str]:
    """The serial ports present now. Asks the system: slow on some."""
    return [port.device for port in serial.tools.list_ports.comports() if port.device]


def available_com_ports() -> list[str]:
    """No port ("") plus the serial ports present now."""
    return ["", *serial_ports()]


def _available_com_port(value: object) -> object:
    if value not in available_com_ports():
        raise BadValue(
            Message(
                "serial_port_not_available",
                "'{port}' is not an available serial port",
                port=str(value),
            ),
            v1_text=f"{value!r} is not an available serial port",
        )
    return value


register_enum_source(
    "com_ports",
    EnumSource(options=available_com_ports, validate=_available_com_port),
)


@BaseRegistry.no_registration
class SerialDevice(Device[OutputT]):
    """A device on a serial port. Its output is opened from the port: a
    subclass builds it (_make_output)."""

    # A serial write waits for the port.
    SENDS_CAN_WAIT = True

    class Config(Device.Config):
        com_port: Annotated[
            str,
            FromSource("com_ports", legacy=True),
            OutputSetting(),
            InForms(
                title="Serial port",
                help="The port that the device is plugged into. It has a name such as "
                "COM3 on Windows, or /dev/ttyUSB0 on Linux.",
            ),
        ] = Field(
            "",
            description="COM port for Adalight compatible device",
            json_schema_extra={X_REQUIRED: True},
        )
        baudrate: Annotated[
            int,
            OutputSetting(),
            InForms(
                title="Baud rate",
                help="How many bits per second LedFx sends. Enter the number that is set "
                "in the device's own program, or it can't read the colors.",
            ),
        ] = Field(
            500000,
            description="baudrate",
            ge=115200,
            json_schema_extra={X_REQUIRED: True},
        )

    config = TypedConfig(Config)

    @property
    @override
    def address(self) -> str | None:
        return self.config.com_port or None

    @override
    async def _connect(self, attempt: OpenAttempt) -> OutputT:
        with self.device_lock:
            com_port = self.config.com_port
            baudrate = self.config.baudrate
        if not com_port:
            raise OutputUnsupported(
                "no serial port is selected",
                told=Message("serial_port_missing", "No serial port is chosen."),
            )
        try:
            port = await self._run_blocking(
                open_serial_port, com_port, baudrate, discard=close_serial_port
            )
        except serial.SerialException as error:
            raise OutputNotReady(
                f"Serial error on {com_port}: {error}. Please ensure your device "
                "is connected, functioning and the correct COM port is selected.",
                told=Message(
                    "serial_port_not_opened",
                    "The serial port could not be opened. Is the device plugged in?",
                ),
            ) from error
        return self._make_output(port)

    def _make_output(self, port: serial.Serial) -> OutputT:
        """Build the output that sends through the open port."""
        raise NotImplementedError

    @override
    async def _disconnect(self, output: OutputT) -> None:
        """Close the port, off the loop: the system first waits until the
        bytes written to it are sent, up to 30 s on Linux."""
        await self._run_blocking(output.close)


def open_serial_port(com_port: str, baudrate: int) -> serial.Serial:
    """Open com_port. A write that blocks for SERIAL_WRITE_TIMEOUT_S
    raises (serial.SerialTimeoutException) instead of hanging: a stuck port
    then reports its output lost rather than holding the send lock."""
    return serial.Serial(com_port, baudrate, write_timeout=SERIAL_WRITE_TIMEOUT_S)


def close_serial_port(port: serial.Serial) -> None:
    """Close a port open_serial_port opened, for which no output was made."""
    port.close()


def store_host_as_loaded(entry: DeviceEntry, device: Device) -> None:
    """Store the host in entry as the device loaded it: one stored before
    hosts were normalised ("Strip.Local.") is stored normalised
    ("strip.local"), and written so at the next save. An add or an update
    stores it normalised already. A stored host the device could not load
    is left for the user to see."""
    stored = entry.config.get("ip_address")
    loaded = device.config.as_dict().get("ip_address")
    if not isinstance(stored, str) or stored == loaded:
        return
    try:
        normalised = normalise_host(stored)
    except ValueError:
        return
    if normalised == loaded:
        entry.config["ip_address"] = normalised


@dataclass(frozen=True)
class _DeviceBeingAdded:
    """A device that is set up before it is registered, and what its address
    resolved to: its own lookup may still be running."""

    device: Device
    destination: IPv4Address | None


class DeviceManager(RegistryLoader[Device]):
    """Thin wrapper around the device registry that manages devices"""

    PACKAGE_NAME = "ledfx.devices"

    def __init__(self, ledfx, context: DeviceContext) -> None:
        super().__init__(ledfx, Device, self.PACKAGE_NAME)
        # What every device it creates is given of the core.
        self._context = context
        # The devices being added, by id: each holds its id, its name and its
        # address, but is not registered until it is ready (add_new_device).
        self._being_added: dict[str, _DeviceBeingAdded] = {}
        self._patterns = DevicePatterns(ledfx)
        self._lights_let_go = False
        # The devices that get black frames until end_dark.
        self._kept_dark: list[DeviceId] = []
        self._lights_off = False
        # The devices that get black frames while the lights are off: those that
        # LedFx lit then, or has come to light since.
        self._turned_off: set[DeviceId] = set()
        # The devices that nothing uses, while each gets one black frame.
        self._getting_black: set[DeviceId] = set()
        self._black_frames = Repeater(ledfx.loop, self._send_black_frames)
        # The VirtualManager deactivates the devices on shutdown, after the
        # virtuals' black frame: a listener here would run first and drop it.

    def create_from_config(self, config: list[DeviceEntry]) -> None:
        assert_loop_thread(self._ledfx.loop)
        for device in config:
            _LOGGER.info("Loading device from config: %s", device)
            settings = all_settings(device, self._ledfx.config)
            if settings is None:
                _LOGGER.warning(
                    "Failed to load device %s: its bridge or server is gone from the"
                    " config",
                    stored_name_and_id(device.config, device.id),
                )
                continue
            try:
                created = self._ledfx.devices.create(
                    id=device.id,
                    type=device.type,
                    config=settings,
                    context=self._context,
                    lenient=self._ledfx.config_store.quarantine,
                    lenient_entry=device,
                )
            except Exception as e:  # noqa: BLE001
                # be very prolific on ignoring devices if they are bad
                _LOGGER.warning(
                    "Failed to load device %s: %s",
                    stored_name_and_id(device.config, device.id),
                    e,
                )
                continue
            # None for a type that is not registered, or a config held back.
            if isinstance(created, Device):
                created.hardware_id = device.hardware_id
                store_host_as_loaded(device, created)
                hub = hub_of(device, self._ledfx.config)
                if hub is not None:
                    created.keep_to(hub)
        self._log_clashing_multicast_devices()

    @property
    def lights_let_go(self) -> bool:
        return self._lights_let_go

    def let_go(self) -> None:
        """Stop sending to every light, for something else to light them,
        until take_back; also to one that is added meanwhile. Loop only."""
        assert_loop_thread(self._ledfx.loop)
        self._lights_let_go = True
        self._ledfx.virtuals.hide_fades_out()
        for device in self._known_devices():
            device.let_go()

    def take_back(self) -> None:
        """Light the lights again after let_go. Loop only."""
        assert_loop_thread(self._ledfx.loop)
        self._lights_let_go = False
        for device in self._known_devices():
            device.take_back()

    @property
    def lights_off(self) -> bool:
        return self._lights_off

    def set_lights_off(self, off: bool) -> None:
        """Turn off the lights that LedFx lights, and those that it comes to light
        meanwhile, or turn them on again. What runs on them goes on, with its
        previews, and shows at once when they are on. Runtime only, so allowed in
        safe mode. Loop only.

        A light that LedFx doesn't use stays as it is: it may be somebody's
        lamp. But one that may still show LedFx's last picture gets black, once,
        and nothing when the lights are on again. Only a test pattern shows while
        the lights are off."""
        assert_loop_thread(self._ledfx.loop)
        if off == self._lights_off:
            return
        self._lights_off = off
        if off:
            self._ledfx.virtuals.hide_fades_out()
        for device in self._known_devices():
            device.show_black(off)
        if off:
            self._turned_off = {
                DeviceId(device.id)
                for device in self.values()
                if device.is_active() and device.id in self._kept_dark
            }
            self._send_black_frames()
            self._black_frames.start()
            self._turn_last_pictures_black()
        else:
            were_off, self._turned_off = self._turned_off, set()
            self._stop_unneeded_black_frames()
            # First, so that one that nothing uses any more doesn't light up.
            self._ledfx.virtuals.check_and_deactivate_devices()
            for device in self.values():
                if device.id in were_off:
                    device.repeat_frame()
        self._ledfx.events.fire_event(ResourceChangedEvent(Resource.SYSTEM, None))

    def _turn_last_pictures_black(self) -> None:
        for device in self.values():
            device_id = DeviceId(device.id)
            if (
                device.may_show_the_last_frame
                and not device.shows_pattern
                and not self.is_kept_dark(device)
            ):
                self._getting_black.add(device_id)
                if not device.is_active():
                    device.activate()
                device.keep_showing_black()
                start_on_loop(self._ledfx.loop, self._send_one_black_frame(device))

    async def _send_one_black_frame(self, device: Device) -> None:
        """Send it once the output is open, and turn the device off again, unless
        something has come to use it. One that is offline gets none."""
        try:
            await device.wait_until_output_settles(CONNECT_TIMEOUT_S)
            device.repeat_frame()
        finally:
            self._getting_black.discard(DeviceId(device.id))
            self._ledfx.virtuals.check_and_deactivate_devices()

    def keep_dark(self) -> None:
        """Keep the lights that are in use now black until end_dark, whenever
        nothing draws for them. One that stays black by itself needs nothing for
        that. Called again, it adds those in use since. No pad lights one that has
        no effect meanwhile. Loop only."""
        assert_loop_thread(self._ledfx.loop)
        self._kept_dark = [
            DeviceId(device.id)
            for device in self.values()
            if device.is_active() and not device.stays_black
        ]
        if self._kept_dark:
            self._black_frames.start()
        # After that, as the lights which showed a pad are among them.
        self._ledfx.virtuals.hold_pads_back(True)

    def end_dark(self) -> None:
        """Send no more black frames after keep_dark, and turn off the devices
        that nothing uses. Loop only."""
        assert_loop_thread(self._ledfx.loop)
        had_kept_some = bool(self._kept_dark)
        self._forget_dark()
        self._ledfx.virtuals.hold_pads_back(False)
        if had_kept_some:
            self._ledfx.virtuals.check_and_deactivate_devices()

    def is_kept_dark(self, device: Device) -> bool:
        """Whether it stays on for black frames, although nothing uses it."""
        return (
            device.id in self._kept_dark
            or device.id in self._turned_off
            or device.id in self._getting_black
        )

    def _forget_dark(self) -> None:
        self._kept_dark = []
        self._stop_unneeded_black_frames()

    def _stop_unneeded_black_frames(self) -> None:
        if not self._kept_dark and not self._lights_off:
            self._black_frames.stop()

    def _send_black_frames(self) -> None:
        self._keep_black()
        if self._lights_off:
            self._keep_lights_off()

    def _keep_lights_off(self) -> None:
        for device in self.values():
            if device.is_lit_by_a_virtual:
                self._turned_off.add(DeviceId(device.id))
            if device.id in self._turned_off:
                device.keep_showing_black()

    def _keep_black(self) -> None:
        for device_id in self._kept_dark:
            device = self.get(device_id)
            # One that a virtual uses again gets its frames.
            if isinstance(device, Device) and device.priority_virtual is None:
                device.keep_black()

    @override
    def destroy(self, id: str) -> None:
        """Remove the device, and shut it down: once it leaves the
        registry nothing else would stop its output or its background
        work (a probe retrying with backoff)."""
        assert_loop_thread(self._ledfx.loop)
        device = self.get(id)
        self._patterns.end(DeviceId(id))
        self._ledfx.preview_sampler.forget(PreviewKind.DEVICE, id)
        super().destroy(id)
        if isinstance(device, Device):
            device.mark_deleted()
            start_on_loop(self._ledfx.loop, shut_down(device))

    async def show_pattern(
        self, device_id: DeviceId, parts: Sequence[PatternPart], duration_s: float
    ) -> None:
        """Show a test pattern on a device for duration_s seconds, in place of
        what runs there. Raises NotFound, NotReady when the device is offline,
        and Invalid for a part past its last pixel."""
        await self._patterns.show(device_id, parts, duration_s)

    def end_pattern(self, device_id: DeviceId) -> None:
        """End a device's test pattern, if it shows one. Raises NotFound."""
        assert_loop_thread(self._ledfx.loop)
        self.get_or_raise(device_id)
        self._patterns.end(device_id)

    def end_patterns(self) -> None:
        """End every test pattern, as LedFx stops: its device goes black."""
        assert_loop_thread(self._ledfx.loop)
        self._patterns.end_all()

    def deactivate_devices(self):
        assert_loop_thread(self._ledfx.loop)
        self._kept_dark = []
        self._turned_off.clear()
        self._getting_black.clear()
        self._black_frames.stop()
        for device in self.values():
            device.deactivate()

    def get_or_raise(self, device_id: DeviceId) -> Device:
        """The device; NotFound when there is none, and Conflict when it is
        stored but could not be loaded (not_loaded)."""
        device = self.get(device_id)
        if device is not None:
            return device
        if self._ledfx.config_store.device_entry(device_id) is not None:
            raise Conflict(
                Message("device_not_loaded", "The device could not be loaded")
            )
        raise NotFound("Device", device_id)

    def not_loaded(self) -> list[DeviceEntry]:
        """The stored devices that LedFx could not load: their type is not
        there any more, or their settings are unusable."""
        return [
            entry for entry in self._ledfx.config.devices if self.get(entry.id) is None
        ]

    def why_not_loaded(self, entry: DeviceEntry) -> Told:
        """What is wrong with a device of not_loaded, for people."""
        if not self.knows(entry.type):
            return Message(
                "device_type_not_here",
                "This copy of LedFx doesn't support this type of device.",
            )
        if all_settings(entry, self._ledfx.config) is None:
            return Message(
                "device_hub_missing",
                "LedFx no longer has the bridge or server that this device is behind.",
            )
        return Message(
            "device_settings_not_usable", "LedFx can't use this device's settings."
        )

    def mac_address_of_stored(self, entry: DeviceEntry) -> str | None:
        """The MAC address of a device of not_loaded, if LedFx knows it."""
        if not self.knows(entry.type):
            return None
        return self.get_class(entry.type).mac_address_of(entry.hardware_id)

    async def async_shutdown_devices(self) -> None:
        """Shut every device down at once, those being added too. Each gets
        up to its own SHUTDOWN_TIMEOUT_S: together, not one after another."""
        await asyncio.gather(*(shut_down(device) for device in self._known_devices()))

    async def _store_login_from(self, device: Device, set_up: Awaitable[None]) -> None:
        """Wait until a loaded device is set up. Its bridge may give it a new
        login, which is stored at once, also when a later step fails."""
        config = device.config
        try:
            await set_up
        finally:
            if device.config is not config and self.get(device.id) is device:
                self._ledfx.hubs.share_login_of(device)
                self._ledfx.config_store.store_device_settings(
                    device.id, device.config.as_dict()
                )
                self._ledfx.hubs.check_changed()

    async def _set_up_together(
        self, behind_one: list[Device]
    ) -> list[tuple[Device, BaseException | None]]:
        """Set up the devices behind one Hue bridge, or one other device: each with
        what failed. The first goes alone: its bridge may make a new login, which is
        then that of all."""
        first, *others = behind_one
        failure = await self._set_up(first)
        failures = await asyncio.gather(*(self._set_up(other) for other in others))
        return list(zip(behind_one, [failure, *failures], strict=True))

    async def _set_up(self, device: Device) -> BaseException | None:
        """What failed, if anything did."""
        if not hasattr(device, "async_initialize"):
            return None
        set_up = self._store_login_from(device, device.async_initialize())
        [failure] = await asyncio.gather(set_up, return_exceptions=True)
        return failure

    async def async_initialize_devices(self):
        """Set up the loaded devices, all at once. One that fails is kept,
        and warned about."""
        devices = [
            device for device in self.values() if hasattr(device, "async_initialize")
        ]
        bridges = {hub.id for hub in self._ledfx.config.hubs if hub.type == "hue"}
        behind_one: dict[str, list[Device]] = {}
        for device in devices:
            entry = self._ledfx.config_store.device_entry(device.id)
            hub_id = None if entry is None else entry.hub_id
            together = hub_id if hub_id in bridges else None
            behind_one.setdefault(together or device.id, []).append(device)
        results = await asyncio.gather(
            *(self._set_up_together(group) for group in behind_one.values())
        )
        for device, result in (each for group in results for each in group):
            if isinstance(result, ValidationError):
                # Its text quotes what the device answered: maybe a token.
                _LOGGER.warning(
                    "Device %s: setting it up failed: an unexpected %s",
                    device.name,
                    result.title,
                )
            elif isinstance(result, BaseException):
                _LOGGER.warning(
                    "Device %s: setting it up failed: %s", device.name, result
                )

    async def add(
        self, device_type: str, config: dict[str, object], hub: HubEntry | None = None
    ) -> Device:
        """add_new_device, with the reason for a refusal: a pydantic
        ValidationError or RefusedConfig for a bad config, AddressInUse, a
        Conflict or Invalid for its name, SafeMode, NeedsPairing, or NotReady
        when the device could not be set up now. Behind hub, which has the address
        and the login, also a Conflict or NotFound when that changed or went
        meanwhile."""
        ensure_writable(self._ledfx)
        if hub is not None:
            await self._ledfx.hubs.ensure_usable(hub)
            self._ledfx.hubs.ensure_still(hub)
            config = config | settings_from(hub)
        try:
            return await self.add_new_device(device_type, config, hub)
        except (LedFxError, ValidationError):
            raise
        except (OSError, aiohttp.ClientError) as err:
            raise NotReady(_no_answer(err)) from err
        except NotPaired as err:
            raise NeedsPairing(err.told) from err
        except json.JSONDecodeError as err:
            raise NotReady(_no_answer(err)) from err
        except (KeyError, TypeError) as err:
            # A WLED's info without what an add reads from it. The traceback
            # tells it from a mistake in LedFx.
            _LOGGER.warning("Could not add the %s device", device_type, exc_info=err)
            raise NotReady(_no_answer(err)) from err
        except WLEDNoAnswer as err:
            told = NO_ANSWER(address=str(config["ip_address"]))
            raise NotReady(told, with_ids=str(err)) from err
        except WLEDRefused as err:
            # Here: that module needs this one.
            from ledfx.devices.wled import wled_refused_because

            raise NotReady(wled_refused_because(err), with_ids=str(err)) from err
        except ValueError as err:
            if err.__cause__ is None:
                _LOGGER.warning("Could not add the %s device: %s", device_type, err)
            raise NotReady(_no_answer(err)) from err

    async def add_new_device(self, device_type, device_config, hub=None):
        """
        Creates a new device, its own virtual and a virtual for each of its
        parts: all of them or, when the add fails or is cancelled, none.

        The device is listed, and can be used, once it has them all: not
        while it is set up and its parts are read, which can take seconds.
        Meanwhile it holds its name and its address against other adds.

        Raises ValueError (a pydantic ValidationError for a bad config) when
        the device can't be created.
        """
        if not isinstance(device_config, dict):
            raise ValueError("Device config must be an object")  # noqa: TRY004 - callers catch ValueError
        try:
            device_class = self.get_class(device_type)
        except (KeyError, TypeError):
            raise BadValue(unknown_type("device", device_type)) from None
        if device_config.get("ip_address") is not None:
            if not isinstance(device_config["ip_address"], str):
                raise ValueError("ip_address must be a string")
            device_config["ip_address"] = clean_ip(device_config["ip_address"])
        # Validated before anything is decided from it, so a bad config is
        # explained by the validator (an old client's "multicast" address
        # gets the transmission setting's guidance). WLED's config is filled
        # in from the device below, and validated then.
        validated = (
            None
            if device_type == "wled"
            else device_class.Config.model_validate(device_config)
        )
        if validated is None and device_config.get("ip_address") is not None:
            # WLED's address alone, then: the lookup and the comparison with
            # stored hosts below use it normalised, and an IPv6 address gets
            # the IPv4-only guidance.
            device_config["ip_address"] = _HOST.validate_python(
                device_config["ip_address"]
            )
        # First, we try to make sure this device doesn't share a destination with any existing device
        resolved_dest: IPv4Address | None = None
        if validated is not None and validated.multicast_universes():
            # No address: its channels are what may clash.
            self._refuse_taken_channels(validated)
        elif device_config.get("ip_address") is not None:
            # The IP tests read type-specific keys (universe, port...), so give
            # them the validated config with its defaults. WLED fills its
            # config from the device below and only compares the address.
            checked = device_config if validated is None else validated.as_dict()
            # The host as stored (normalised: no trailing dot), so the
            # lookup and the comparison with stored hosts agree.
            device_ip = checked["ip_address"]
            try:
                resolved_dest = await self._context.look_up(device_ip)
            except OutputNotReady:
                _LOGGER.warning(
                    "Discarding device %s as it could not be resolved.", device_ip
                )
                raise RefusedConfig(
                    Message(
                        "device_address_not_resolved",
                        "Could not resolve {address}",
                        address=device_ip,
                    ),
                    setting="ip_address",
                ) from None
            gone = await self._not_listed_by(hub)
            self.check_shared_address(device_type, checked, resolved_dest, gone)
            if validated is not None:
                self._refuse_taken_channels(validated, resolved_dest)

        # If WLED device, get all the necessary config from the device itself
        wled_matrix: MatrixShape | None = None
        if device_type == "wled":
            if resolved_dest is None:
                raise RefusedConfig(
                    Message("wled_address_missing", "Enter the address of the WLED."),
                    setting="ip_address",
                    with_ids="WLED devices require an ip_address",
                )
            # Here: that module needs this one.
            from ledfx.devices.wled import reported_matrix

            wled = WLED(address_text(resolved_dest))
            wled_config = await wled.get_config()
            # Another add of this address may have registered its device
            # while this one waited for the reply.
            self.check_shared_address(device_type, device_config, resolved_dest)

            led_info = wled_config["leds"]
            # If we've found the device via WLED scan, it won't have a custom name from the frontend
            # However if it's "WLED" (i.e, Default) then we will name the device exactly how WLED does, by using the second half of it's MAC address
            # A name the user typed is kept, and refused below when in use. A blank
            # one counts as none, and a WLED without a name as one called "WLED".
            # The bundled UI adds each WLED it found under the name the WLED
            # reports (AddWledDialog): LedFx picked that name, so it is numbered.
            # I turned black off as this logic is clearer on one line
            # fmt: off
            posted_name = device_config.get("name")
            if isinstance(posted_name, str) and is_blank(posted_name):
                posted_name = None
            reported_name = wled_config.get("name")
            if not isinstance(reported_name, str) or is_blank(reported_name):
                reported_name = "WLED"
            if posted_name is not None and posted_name != reported_name:
                wled_name = posted_name
            elif posted_name is not None:
                wled_name = self.first_free_name(posted_name)
            elif reported_name == "WLED":
                wled_name = self.first_free_name(f"WLED-{wled_config['mac'][6:]}".upper())
            else:
                wled_name = self.first_free_name(reported_name)
            # fmt: on
            wled_count = led_info["count"]
            if type(wled_count) is not int or wled_count < 1:
                # A device still starting up can report no LEDs: there is
                # nothing to add yet.
                raise BadValue(
                    Message(
                        "wled_led_count_not_usable",
                        "The WLED at {address} reports no LEDs that LedFx can use. "
                        "Try again once it has started.",
                        address=address_text(resolved_dest),
                    ),
                    v1_text=f"WLED at {address_text(resolved_dest)} reported "
                    f"{wled_count!r} LEDs; try again once it has started",
                )
            wled_rgbmode = led_info["rgbw"]
            wled_matrix = reported_matrix(led_info)
            wled_build = wled_config["vid"]

            if wled_support_DDP(wled_build):
                _LOGGER.info("WLED build Supports DDP: %s", wled_build)
                sync_mode = "DDP"
            else:
                _LOGGER.info("WLED build pre DDP, default to UDP: %s", wled_build)
                sync_mode = "UDP"

            icon_name = get_icon_name(wled_name)

            wled_config = {
                "name": wled_name,
                "pixel_count": wled_count,
                "icon_name": icon_name,
                "rgbw_led": wled_rgbmode,
                "sync_mode": sync_mode,
            }

            device_config.update(wled_config)

        # Validate before anything is created, so a bad config changes nothing.
        # A new device (POST /api/devices, mDNS discovery, find_lifx): live choices
        # such as a serial port must exist now. Nothing is stored yet, so every
        # key is new; the default com_port "" (no port) always passes.
        config = device_class.config_model().model_validate(
            device_config, context=RUNTIME_CONTEXT
        )
        self.check_name(device_config["name"])

        # Create the device
        _LOGGER.info(
            "Adding device of type %s with config %s",
            device_type,
            config,
        )
        device: Device = device_class(context=self._context, config=config)
        taken_ids = [known.id for known in self._known_devices()]
        device.identify(new_id(IdKind.DEVICE, taken_ids), device_type)
        self._being_added[device.id] = _DeviceBeingAdded(device, resolved_dest)
        device.is_being_added = True
        if self._lights_let_go:
            device.let_go()
        if self._lights_off:
            device.show_black(True)
        try:
            same = hub or hub_with_same(
                self._ledfx.config, device_type, config.as_dict()
            )
            if same is not None:
                device.keep_to(same)
            # All the waiting: nothing is registered or stored before it ends.
            if hasattr(device, "async_initialize"):
                await device.async_initialize()
            sub_virtuals = await device.find_sub_virtuals()
            self._store_new_device(device, wled_matrix, sub_virtuals, hub)
            device.is_being_added = False
        except BaseException:
            start_on_loop(self._ledfx.loop, shut_down(device))
            raise
        finally:
            del self._being_added[device.id]
        self._ledfx.events.fire_event(DeviceCreatedEvent(device.name))
        # This one has the id, for a client that lists the devices.
        self._ledfx.events.fire_event(DeviceGeometryChangedEvent(device.id))
        return device

    async def _not_listed_by(self, hub: HubEntry | None) -> frozenset[str]:
        """The ids of the devices behind an OpenRGB server that it doesn't list now:
        another device can have their numbers. The others get the numbers that they
        have there now. None for any other hub, or without one."""
        if hub is None or hub.type != "openrgb":
            return frozenset()
        # Here: that module needs this one.
        from ledfx.behind_hubs import note_new_numbers

        return await note_new_numbers(self._ledfx, hub)

    def _store_new_device(
        self,
        device: Device,
        wled_matrix: MatrixShape | None,
        sub_virtuals: Sequence[SubVirtual],
        hub: HubEntry | None,
    ) -> None:
        """Register and store a device that is set up, with its virtuals, in
        one step: nothing awaits, so nobody sees a part of it. When any of it
        fails, the device and its entry go again. Raises ValueError once
        LedFx is stopping: nothing would shut the device down any more. And
        once a reset or an import has replaced the config: the device would
        go into the new one."""
        if self._ledfx.stopping:
            raise BadValue(
                Message("ledfx_is_stopping", "LedFx is stopping."),
                v1_text="LedFx is stopping",
            )
        if self._ledfx.config_store.replaced:
            raise BadValue(
                Message(
                    "ledfx_is_restarting",
                    "LedFx is restarting. Try again when it's back.",
                ),
                v1_text="LedFx restarts with another config",
            )
        if hub is not None:
            self._ledfx.hubs.ensure_still(hub)
        hub_id = None if hub is None else hub.id
        entry = DeviceEntry(
            id=device.id,
            type=device.type,
            hub_id=hub_id,
            config={},
            hardware_id=device.hardware_id,
        )
        entry.config = own_settings(entry, device.config.as_dict())
        hubs_before = {hub.id for hub in self._ledfx.config.hubs}
        with self._ledfx.config_store.transaction(virtuals=()):
            self._objects[device.id] = device
            try:
                self._ledfx.config_store.add_device(entry)
                self._ledfx.virtuals.add_for_device(device, sub_virtuals, wled_matrix)
            except BaseException:
                super().destroy(device.id)
                self._ledfx.config_store.remove_device(device.id)
                made = {hub.id for hub in self._ledfx.config.hubs} - hubs_before
                self._ledfx.config_store.drop_unused_hubs(made)
                raise
        if hub is not None:
            # The bridge can have made a new one while the device was set up.
            self._ledfx.hubs.share_login_of(device)
        self._ledfx.hubs.check_changed()

    def _known_devices(self) -> list[Device]:
        """The devices, and those being added."""
        return [
            *self.values(),
            *(adding.device for adding in self._being_added.values()),
        ]

    def destinations_of(self, device: Device) -> set[IPv4Address]:
        """What the address of a device, or of one being added, resolved
        to: for one being added, at its add and in its own lookup since."""
        destinations: set[IPv4Address] = set()
        looked_up = looked_up_destination(device)
        if looked_up is not None:
            destinations.add(looked_up)
        being_added = self._being_added.get(device.id)
        if being_added is not None and being_added.destination is not None:
            destinations.add(being_added.destination)
        return destinations

    def generate_device_ip_tests(self, new_type, new_config, pre_device):
        """
        Generate tests to check if the devices are compatible with each other on a common IP

        There are various scenarios where devices can coexist on the same IP address
        1) device types with different port numbers or other access methods
        2) common device types that have secondary checks that must be performed
           for example e131 / artnet universe or openrgb openrgb_id
           port number could also be considered here

        Explicit device approval tests should be added prior to the final is_general_port_separated test
        which is a catch-all for any device type that does not have a specific test

        Args:
            new_type (_type_): new_config does not carry device type so must be explicit
            new_config (_type_): config from creation of new device
            pre_device (_type_): config from pre-existing device

        Yields:
            bool: True if the devices can explicity coexist, False if there is no rejection
            AddressInUse: if the devices cannot coexist due to a hard failure
        """
        for test in [
            self.is_wled_duplicate,
            self.is_universe_separated,
            self.is_openrgb_id_separated,
            self.is_osc_port_path_separated,
            self.is_ddp_destination_separated,
            self.is_hue_group_separated,
            self.is_general_port_separated,
        ]:
            yield test(new_type, new_config, pre_device)

    def check_shared_address(
        self,
        new_type: str,
        new_config: dict[str, object],
        resolved_dest: IPv4Address | None,
        gone: frozenset[str] = frozenset(),
    ) -> None:
        """Raise ValueError if the new device may not share its address
        with a device already there, or being added there
        (run_device_ip_tests). gone are the ids of those that don't count."""
        for existing_device in self.devices_at(new_config["ip_address"], resolved_dest):
            if existing_device.id in gone:
                continue
            self.run_device_ip_tests(new_type, new_config, existing_device)

    def devices_at(self, host: object, address: IPv4Address | None) -> list[Device]:
        """The devices, and those being added, that send to host or to
        address, which is what host resolves to (None when not known)."""
        # A device configured by the address that host resolves to.
        address_as_host = None if address is None else address_text(address)
        found: list[Device] = []
        for device in self._known_devices():
            if device.config.multicast_universes():
                continue  # sends to its universes' groups, not its address
            device_host = getattr(device.config, "ip_address", None)
            if device_host is not None and (
                device_host == host
                or device_host == address_as_host
                or address in self.destinations_of(device)
            ):
                found.append(device)
        return found

    def registered_device_at(
        self, host: object, *addresses: IPv4Address
    ) -> Device | None:
        """The first registered device that sends to host or to one of its
        addresses. Not one still being added: that can fail."""
        for address in addresses or (None,):
            for device in self.devices_at(host, address):
                if self.get(device.id) is device:
                    return device
        return None

    def update_device_config(
        self, device: Device, changes: Mapping[str, object]
    ) -> None:
        """Apply an API update to device's config, and store the whole
        config that results: changes need not name every setting. Raises
        ValueError (a pydantic ValidationError for a bad config), and refuses
        an update that gives device a multicast universe another device sends
        to.

        A new name renames the device's own virtual too. It is refused
        with Conflict when another device, or a virtual other than the
        own one, has it (check_name), and with SafeMode in safe mode, where
        the own virtual can't be renamed. A name sent unchanged, as the UI
        sends the whole config back, renames nothing."""
        assert_loop_thread(self._ledfx.loop)
        new_name = self._new_name(device, changes)
        if new_name is not None:
            ensure_writable(self._ledfx)
            self.check_name(new_name, renamed=device)
        try:
            device.update_config(
                changes,
                runtime=True,
                before_applying=self._refuse_newly_taken_channels,
            )
        except (LedFxError, ValidationError):
            raise
        except ValueError as err:
            raise RefusedConfig(told_in(err), with_ids=str(err)) from err
        if new_name is not None:
            self._rename_own_virtual(device)
        self._ledfx.config_store.store_device_settings(
            device.id, device.config.as_dict()
        )
        self._ledfx.hubs.check_changed()

    def follow_to(self, device: Device, address: str) -> None:
        """Use the device at another address, where the same light answers now.
        Unlike a change by hand, it stays the device of that light."""
        assert_loop_thread(self._ledfx.loop)
        hardware_id = device.hardware_id
        self.update_device_config(device, {"ip_address": address})
        device.store_hardware_id(hardware_id)

    async def refresh_address(self, device: Device) -> None:
        """Look a WLED's address up again, before it is activated: it may
        have moved. Any other device keeps the address it has. Loop only."""
        if device.type == "wled" and isinstance(device, NetworkedDevice):
            await device.resolve_address()

    async def ping_device(
        self,
        device: Device,
        *,
        count: int = 10,
        interval: float = 1.0,
        timeout: float = 0.5,
    ) -> PingResult:
        """Ping device's address count times, interval seconds apart, and wait
        up to timeout seconds for each answer. Raises Conflict when it has no
        address, and NotReady when its host does not resolve. Loop only."""
        host = getattr(device.config, "ip_address", None)
        if not host:
            raise Conflict(
                Message(
                    "device_without_address",
                    '"{name}" has no IP address.',
                    name=device.name,
                ),
                with_ids=f"Device {device.id} has no IP address",
            )
        try:
            address = await self._context.look_up(host)
        except OutputNotReady as err:
            raise NotReady(address_not_found(host), with_ids=str(err)) from err
        return await async_ping(
            address=address_text(address),
            count=count,
            interval=interval,
            privileged=False,
            timeout=timeout,
        )

    @staticmethod
    def _new_name(device: Device, changes: Mapping[str, object]) -> str | None:
        """The name changes gives device, or None when it keeps its name.
        A name that is not a string is left to the config's validation."""
        name = changes.get("name")
        if isinstance(name, str) and name != device.name:
            return name
        return None

    def _rename_own_virtual(self, device: Device) -> None:
        own_virtual = self._ledfx.virtuals.own_virtual(device.id)
        if own_virtual is not None:
            self._ledfx.virtuals.rename(own_virtual.id, device.name)

    def check_name(self, name: str, renamed: Device | None = None) -> None:
        """Conflict when another device is called name, or a virtual other
        than the device's own is: its own virtual carries its name.
        Compared ignoring case and surrounding spaces. renamed is the
        device being renamed, which may change the case of its name, or None
        for a new one."""
        if renamed is None:
            ensure_unique_name("device", name, self.names())
            self._ledfx.virtuals.check_name(name)
            return
        ensure_unique_name("device", name, self.names(), exclude_id=renamed.id)
        own_virtual = self._ledfx.virtuals.own_virtual(renamed.id)
        if not is_same_name(name, renamed.name):
            self._ledfx.virtuals.check_name_for_device(name, own_virtual)
        elif own_virtual is not None:
            self._ledfx.virtuals.check_name(name, renamed=own_virtual)

    def first_free_name(self, name: str, also_taken: Iterable[str] = ()) -> str:
        """name, or the first of "name (2)", "name (3)", ... that no device
        and no virtual has, nor is in also_taken, for a new device named by
        the device itself (a WLED found by its address), where refusing would
        lose it."""
        device_names = self.names().values()
        virtual_names = [virtual.name for virtual in self._ledfx.virtuals.values()]
        return first_free_name(name, [*device_names, *virtual_names, *also_taken])

    def names(self) -> dict[str, str]:
        """The name of each device, and of each one being added, by its id."""
        return {device.id: device.name for device in self._known_devices()}

    def ids(self) -> list[str]:
        """The id of every device, in the order they were added."""
        return [device.id for device in self.values()]

    def enum_source(self) -> EnumSource:
        """These devices as the choices of a setting that names a device (a
        part's device, a virtual's own device). An API write may name only
        one of them, or none (""). The core registers it as the "devices"
        enum source."""
        return EnumSource(
            options=self.ids,
            validate=LiveIds("device", self.ids),
            type_of=lambda device_id: self.get_or_raise(DeviceId(device_id)).type,
        )

    def _refuse_newly_taken_channels(
        self,
        device_id: str,
        old_config: PluginConfig | None,
        new_config: PluginConfig,
    ) -> None:
        """Refuse new_config if it clashes with a device that old_config didn't clash
        with: an old config can hold such a clash, and editing anything else must still
        work. Devices that already share a universe may change its shared settings
        (size, even channels, priority) one after the other as long as their channels
        do not overlap."""
        if not isinstance(new_config, Device.Config):
            return
        clashed: set[str] = set()
        shared_before: set[str] = set()
        address: IPv4Address | None = None
        if isinstance(old_config, Device.Config):
            device = self.get(device_id)
            found = None if device is None else looked_up_destination(device)
            old_use = old_config.universe_use()
            if old_use is not None:
                for other in self._nearby_universe_devices(old_config, found):
                    its_use = other.config.universe_use()
                    if (
                        other.id == device_id
                        or its_use is None
                        or its_use.port != old_use.port
                    ):
                        continue
                    if have_a_universe_in_common(old_use, its_use):
                        shared_before.add(other.id)
                    if why_not_beside(old_use, its_use, other.name) is not None:
                        clashed.add(other.id)
            if getattr(old_config, "ip_address", None) == getattr(
                new_config, "ip_address", None
            ):
                address = found
        self._refuse_taken_channels(
            new_config,
            address,
            device_id=device_id,
            may_clash_with=clashed,
            may_differ_settings_with=shared_before,
        )

    def _refuse_taken_channels(
        self,
        config: "Device.Config",
        address: IPv4Address | None = None,
        *,
        device_id: str | None = None,
        may_clash_with: Collection[str] = (),
        may_differ_settings_with: Collection[str] = (),
    ) -> None:
        """Raise AddressInUse if another device has one of the channels that config
        takes in an Art-Net or sACN universe, or another setting of that universe."""
        use = config.universe_use()
        for other, clash in self._clashes(config, device_id, address):
            if other.id in may_clash_with:
                continue
            if (
                other.id in may_differ_settings_with
                and clash.key in UNIVERSE_SETTING_DIFFERS
                and use is not None
            ):
                its_use = other.config.universe_use()
                overlap = (
                    None
                    if its_use is None
                    else channels_overlap(use, its_use, other.name)
                )
                if overlap is None:
                    continue
                clash = overlap
            target = (
                "multicast"
                if config.multicast_universes()
                else getattr(config, "ip_address", None)
            )
            msg = (
                f"Ignoring {target}: can't share a universe with existing device "
                f"{other.name}. {clash}"
            )
            _LOGGER.info("%s", msg)
            raise AddressInUse(clash, "device", other.id, with_ids=msg)

    def _nearby_universe_devices(
        self,
        config: "Device.Config",
        address: IPv4Address | None = None,
    ) -> list[Device]:
        if config.multicast_universes():
            return [
                known
                for known in self._known_devices()
                if known.config.multicast_universes()
            ]
        return self.devices_at(getattr(config, "ip_address", None), address)

    def _clashes(
        self,
        config: "Device.Config",
        device_id: str | None,
        address: IPv4Address | None = None,
    ) -> list[tuple[Device, Message]]:
        """The devices whose Art-Net or sACN universes config can't share, and why. Not
        the one with device_id. address is what its host resolves to, if that is
        known."""
        use = config.universe_use()
        if use is None:
            return []
        nearby = self._nearby_universe_devices(config, address)
        clashes: list[tuple[Device, Message]] = []
        for other in nearby:
            its_use = other.config.universe_use()
            if other.id == device_id or its_use is None or its_use.port != use.port:
                continue
            clash = why_not_beside(use, its_use, other.name)
            if clash is not None:
                clashes.append((other, clash))
        return clashes

    def _log_clashing_multicast_devices(self) -> None:
        """Warn about multicast devices that can't share a universe. Only an old
        config can hold them: adds and updates refuse them."""
        for device in self.values():
            if not device.config.multicast_universes():
                continue
            for other, clash in self._clashes(device.config, device.id):
                _LOGGER.warning(
                    "Device %s can't share a universe with %s: %s Only the first one to "
                    "open will light up",
                    device.name,
                    other.name,
                    clash,
                )

    def run_device_ip_tests(self, new_type, new_config, pre_device):
        """
        Run tests to check if the devices are compatible with each other on a common IP
        This function will reach the end and return if no tests hard succeeded or hard failed
        Individual tests with will
            return False for a soft fail = coexistance was not covered by the test for success or hard fail
            return True for success = coexistance is viable and device should be created
            raise AddressInUse with suitable message for hard fail = coexistance is not viable and device should not be created

        Args:
            new_type (_type_): new_config does not carry device type so must be explicit
            new_config (_type_): config from creation of new device
            pre_device (_type_): config from pre-existing device
        """

        for result in self.generate_device_ip_tests(new_type, new_config, pre_device):
            if result:
                return

        # No test explicitly approved coexistence - reject by default
        msg = f"Ignoring {new_config.get('ip_address', 'unknown')}: Shares IP with existing device {pre_device.name} and no coexistence rule matched"
        _LOGGER.info("%s", msg)
        raise AddressInUse(
            Message(
                "device_address_taken",
                '"{name}" already has this address, and LedFx can\'t tell the two '
                "apart.",
                name=pre_device.name,
            ),
            "device",
            pre_device.id,
            with_ids=msg,
        )

    def is_wled_duplicate(self, new_type, new_config, pre_device):
        """
        Check if the new WLED device is a duplicate of an existing WLED device
        on the same IP address.
        """
        if new_type == "wled" and pre_device.type == "wled":
            msg = f"Ignoring {new_config['ip_address']}: WLED device already exists as {pre_device.name}"
            _LOGGER.info("%s", msg)
            raise AddressInUse(
                Message(
                    "wled_added_already",
                    'This WLED is already in LedFx: "{name}".',
                    name=pre_device.name,
                ),
                "device",
                pre_device.id,
                with_ids=msg,
            )
        return False

    def is_universe_separated(self, new_type, new_config, pre_device):
        """
        Check if the new device is universe separated from the pre-existing device
        """
        if new_type == pre_device.type and new_type in ["e131", "artnet"]:
            # They can share a universe: _refuse_taken_channels looks at the channels.
            return True
        if new_type in ["e131", "artnet"] and pre_device.type in [
            "e131",
            "artnet",
        ]:
            if new_config["universe"] == pre_device.config.universe:
                target = new_config.get("ip_address") or "multicast"
                msg = f"Ignoring {target}: Shares IP and port {new_config.get('port', DEFAULT_PORT)} and starting universe with existing device {pre_device.name}"
                _LOGGER.info("%s", msg)
                raise AddressInUse(
                    Message(
                        "device_universe_taken",
                        '"{name}" already has this address, port and first universe.',
                        name=pre_device.name,
                    ),
                    "device",
                    pre_device.id,
                    with_ids=msg,
                )
            return True
        return False

    def is_openrgb_id_separated(self, new_type, new_config, pre_device):
        """
        Check if the new device is openrgb_id separated from the pre-existing device
        """
        if new_type == "openrgb" and pre_device.type == "openrgb":
            if new_config["openrgb_id"] == pre_device.config.openrgb_id:
                msg = f"Ignoring {new_config['ip_address']}: Shares IP and OpenRGB ID with existing device {pre_device.name}"
                _LOGGER.info("%s", msg)
                raise AddressInUse(
                    Message(
                        "openrgb_device_added_already",
                        'This OpenRGB device is already in LedFx: "{name}".',
                        name=pre_device.name,
                    ),
                    "device",
                    pre_device.id,
                    with_ids=msg,
                )
            return True
        return False

    def is_osc_port_path_separated(self, new_type, new_config, pre_device):
        """
        Check if the new device is osc port and path separated from the pre-existing device
        """
        if new_type == "osc" and pre_device.type == "osc":
            if (
                new_config["port"] == pre_device.config.port
                and new_config["path"] == pre_device.config.path
                and new_config["starting_addr"] == pre_device.config.starting_addr
            ):
                msg = f"Ignoring {new_config['ip_address']}: Shares IP, Port, Path and starting address with existing device {pre_device.name}"
                _LOGGER.info("%s", msg)
                raise AddressInUse(
                    Message(
                        "osc_destination_taken",
                        '"{name}" already has this address, port, path and first '
                        "number.",
                        name=pre_device.name,
                    ),
                    "device",
                    pre_device.id,
                    with_ids=msg,
                )
            return True
        return False

    def is_ddp_destination_separated(self, new_type, new_config, pre_device):
        """
        Check if the new device is DDP destination_id separated from the pre-existing device
        """
        if new_type == "ddp" and pre_device.type == "ddp":
            if (
                new_config["port"] == pre_device.config.port
                and new_config.get("destination_id", 1)
                == pre_device.config.destination_id
            ):
                msg = f"Ignoring {new_config['ip_address']}: Shares IP, port {new_config['port']} and destination_id with existing device {pre_device.name}"
                _LOGGER.info("%s", msg)
                raise AddressInUse(
                    Message(
                        "ddp_destination_taken",
                        '"{name}" already has this address, port and output.',
                        name=pre_device.name,
                    ),
                    "device",
                    pre_device.id,
                    with_ids=msg,
                )
            return True
        return False

    def is_hue_group_separated(self, new_type, new_config, pre_device):
        """
        Check if the new Hue device is group_name separated from the pre-existing Hue device
        """
        if new_type == "hue" and pre_device.type == "hue":
            if new_config["group_name"] == pre_device.config.group_name:
                msg = f"Ignoring {new_config['ip_address']}: Shares IP and group_name with existing device {pre_device.name}"
                _LOGGER.info("%s", msg)
                raise AddressInUse(
                    Message(
                        "hue_area_added_already",
                        'This entertainment area is already in LedFx: "{name}".',
                        name=pre_device.name,
                    ),
                    "device",
                    pre_device.id,
                    with_ids=msg,
                )
            return True
        return False

    def is_general_port_separated(self, new_type, new_config, pre_device):
        """
        Check if the new device is port separated from the pre-existing device
        """
        # e131 is a special case as its port number is not in the config, but in the library
        new_port = None
        pre_port = None
        if new_type == "e131":
            new_port = DEFAULT_PORT
        if pre_device.type == "e131":
            pre_port = DEFAULT_PORT
        if "port" in new_config:
            new_port = new_config["port"]
        if getattr(pre_device.config, "port", None) is not None:
            pre_port = pre_device.config.port

        if new_port is not None and pre_port is not None:
            if new_port == pre_port:
                msg = f"Ignoring {new_config['ip_address']}: Shares IP and port with existing device {pre_device.name}"
                _LOGGER.info("%s", msg)
                raise AddressInUse(
                    Message(
                        "device_port_taken",
                        '"{name}" already has this address and port.',
                        name=pre_device.name,
                    ),
                    "device",
                    pre_device.id,
                    with_ids=msg,
                )
            return True
        return False
