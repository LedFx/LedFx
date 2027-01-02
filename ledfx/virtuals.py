import asyncio
import logging
import threading
import time
from collections.abc import (
    Callable,
    Collection,
    Generator,
    Iterable,
    Iterator,
    Mapping,
    Sequence,
)
from contextlib import contextmanager
from contextvars import copy_context
from dataclasses import dataclass, fields, replace
from enum import StrEnum
from functools import cached_property, partial
from typing import TYPE_CHECKING, Literal, Protocol

import numpy as np
from numpy.typing import NDArray
from pydantic import ValidationError

from ledfx import now_playing_references
from ledfx.beat import FRAME_RATES, frames_drawn
from ledfx.color import (
    RGB,
    Gradient,
    build_gradient_config,
    parse_color,
    parse_gradient,
    validate_color,
    validate_gradient,
)
from ledfx.configuration.fields import (
    DeviceId,
    EnumSource,
    LiveIds,
    VirtualId,
    register_enum_source,
)
from ledfx.configuration.models import (
    LOWEST_FREQUENCY_TOO_HIGH,
    ROTATE_WITHOUT_ROWS,
    ApplyConfigResult,
    DeviceEntry,
    DevicePart,
    EffectEntry,
    EffectPart,
    GlobalEffectUpdate,
    Highlight,
    OneshotParams,
    Segment,
    SetEffectAllResult,
    VirtualConfig,
    VirtualEntry,
    effects_in,
    replace_model,
    segment_format_problem,
)
from ledfx.configuration.plugin import PluginConfig
from ledfx.configuration.randomize import randomize_effect_config
from ledfx.configuration.store import QUARANTINE_FILE_NAME
from ledfx.devices import Device, MatrixShape, SegmentPixels, SubVirtual
from ledfx.drafts import LightLost
from ledfx.drawing import HANG_AFTER_S, ON_TIME, Drawn, LeftOut, NothingDrawn
from ledfx.effect_builder.effect import BuiltEffect
from ledfx.effect_transition import Switching, Transition
from ledfx.effects import DummyEffect, Effect, settings_without_virtual
from ledfx.effects.math import CalibratorPatternCache, interpolate_pixels
from ledfx.effects.melbank import (
    MAX_FREQ,
    FrequencyRange,
)
from ledfx.effects.oneshots.oneshot import Flash, Oneshot
from ledfx.effects.parts import EffectWithParts
from ledfx.effects.utils.frame_memory import FrameMemory
from ledfx.errors import (
    Conflict,
    Invalid,
    NotFound,
    RefusedSetting,
    UnknownId,
    ensure_writable,
    told_in,
)
from ledfx.events import (
    DeviceGeometryChangedEvent,
    EffectClearedEvent,
    EffectSetEvent,
    EffectUpdatedEvent,
    Event,
    GlobalPauseEvent,
    Resource,
    ResourceChangedEvent,
    VirtualConfigUpdateEvent,
    VirtualPauseEvent,
    VirtualRemovedEvent,
    VirtualUpdateEvent,
    is_automated,
)
from ledfx.ids import IdKind, is_id, new_id
from ledfx.keep_sending import Repeater
from ledfx.loop_thread import assert_loop_thread, call_on_loop
from ledfx.messages import BadValue, Message, Told
from ledfx.names import (
    NAME_IN_BODY,
    NAME_IN_CONFIG,
    ensure_unique_name,
    first_free_name,
    keeps_its_name,
    name_and_id,
)
from ledfx.now_playing_references import NowPlayingPart
from ledfx.preview import DeviceFrames, PreviewKind, id_of_part
from ledfx.temporary_effects import (
    PreviousEffect,
    TemporaryEffects,
    effect_to_bring_back,
)
from ledfx.transitions import Transitions
from ledfx.utils import (
    GAP,
    START_AFTER_END,
    Teleplot,
    get_icon_name,
    pixel_range_problem,
)

if TYPE_CHECKING:
    from PIL import Image

    from ledfx.core import LedFxCore
    from ledfx.effect_builder.saved_type import EffectChange
    from ledfx.usage import UsesIt

_LOGGER = logging.getLogger(__name__)

# The most pixels a virtual's gaps may take together in a request: a matrix
# of 512 x 512. No device bounds a gap, and the effect draws its pixels too.
MAX_GAP_PIXELS = 512 * 512

# A frame that has been drawn for this long hangs: whoever stops the light or
# changes its effect waits for it no longer.
FRAME_STOP_SECONDS = 1.0
# How often a pause looks whether the frames that were being drawn have ended.
LOOK_AT_FRAMES_S = 0.02

# How long the drawing thread waits before it tries a frame again whose
# virtual's lock the loop holds: it never waits for the lock.
LOCK_RETRY_S = 0.001
# A frame that begins late takes at most this much off the pause before the next, so
# that a light keeps its frame rate although each wait ends a little late. Making up
# for more would give lights that wait for each other unequal shares, and devices
# two frames at once.
MADE_UP_AT_MOST_S = 0.001
# How long after its time the last frame of a transition may come.
LAST_FRAME_WITHIN_S = 0.25

# From this many frames in a row that raised on, a light is black (it would
# otherwise hold its last frame), until a frame works again.
FAILED_FRAMES_BEFORE_DARK = 10

# A frame goes to the devices segment by segment, or all pixels of a device at
# once through index arrays (_compile_device_remap). A segment costs about as
# much as 40 pixels through the arrays, and with few segments either way is
# quick. Measured on Python 3.11 and 3.14 with 64 to 65,536 pixels.
AT_ONCE_FROM_SEGMENTS = 16
AT_ONCE_BELOW_PIXELS_A_SEGMENT = 40

# The most one-shots (flashes) a virtual runs at once. Each runs on every
# frame inside the virtual's lock, so a flood of them slows the drawing thread
# and then the API, which takes the same lock to add one (#2040).
MAX_ONESHOTS_PER_VIRTUAL = 64


class EffectRejected(Conflict):
    """The virtual cannot run an effect (no segments, a device error)."""

    def __init__(self, effect: Effect, virtual: "Virtual", err: Exception) -> None:
        super().__init__(_why_it_cannot_run(virtual, err), with_ids=str(err))
        self.effect = effect


class _CannotRun(RuntimeError):
    """A virtual that can't be activated."""

    def __init__(self, virtual: "Virtual", told: Message, of_v1: str) -> None:
        super().__init__(f"Virtual {virtual.id}: {of_v1}")
        self.told = told


_NO_SEGMENTS = Message(
    "light_without_segments",
    "This light doesn't use any device's LEDs, so it can't run.",
)
_NO_SEGMENTS_OF_V1 = "Cannot activate, no configured device segments"


def _why_it_cannot_run(virtual: "Virtual", err: Exception) -> Told:
    """What virtual raised as it was to run. The text of another error, such as a
    device's, goes to the log alone."""
    if isinstance(err, (BadValue, _CannotRun)):
        return err.told
    _LOGGER.warning("Virtual %s can't run: %s", virtual.log_name, err)
    return Message(
        "light_cannot_run", "LedFx can't run this light. See the log for details."
    )


def runs_nothing(virtual: "Virtual") -> Conflict:
    return Conflict(
        Message(
            "light_without_effect",
            '"{light}" has no active effect.',
            light=virtual.name,
        ),
        with_ids=f"Virtual {virtual.id} has no active effect",
    )


def _streamed_to(virtual: "Virtual") -> Conflict:
    return Conflict(
        Message(
            "light_streamed_to", '"{light}" is being streamed to.', light=virtual.name
        ),
        with_ids=f"Virtual {virtual.id} is being streamed to",
    )


def new_flash(params: OneshotParams) -> Flash:
    """The Flash oneshot for params."""
    return Flash(
        parse_color(params.color),
        params.ramp_ms,
        params.hold_ms,
        params.fade_ms,
        params.brightness,
    )


def _settle(entry: VirtualEntry, type_id: str, change: "EffectChange") -> bool:
    """Settle what is stored on a virtual for a saved effect, its history too.
    Whether that changed anything."""
    changed = False
    for stored in (entry.effect, *entry.effects.values()):
        if stored is None:
            continue
        for effect_type, effect in effects_in(stored.type, stored):
            if effect_type != type_id:
                continue
            settled = change.settled(effect.config)
            changed |= settled != effect.config
            effect.config = settled
    return changed


def restarts_effect(effect: Effect, patch: PluginConfig) -> bool:
    """Whether patch restarts the running effect: a color change on an effect
    that blends colors restarts it, so the change transitions. A switch or a number,
    such as the color step, is no color."""
    if effect.CHANGES_COLORS_ITSELF:
        return False
    return any(
        "color" in key and not isinstance(value, (bool, int, float))
        for key, value in patch.as_dict().items()
    ) and bool(getattr(effect.config, "color_blend", True))


def stale_stored(err: ValidationError) -> Conflict:
    """A stored effect config that no longer validates: the stored field is the
    problem, not the request."""
    loc = ("config", *err.errors()[0]["loc"])
    return Conflict(
        Message(
            "stored_setting_not_valid",
            "Stored field '{setting}' is invalid",
            setting=".".join(map(str, loc)),
        ),
        loc=loc,
    )


@dataclass(frozen=True)
class VirtualChanges:
    """What VirtualManager.patch changes: only the parts that are set."""

    config: VirtualConfig | None = None
    segments: list[Segment] | None = None
    active: bool | None = None
    dmx_paused: bool | None = None


def stored_pixel_counts(devices: Sequence[DeviceEntry]) -> dict[DeviceId, int]:
    """How many pixels config.json gives each device, by id: 1 for one that LedFx
    has never reached (a Hue zone, a WLED), as such a device has."""
    counts: dict[DeviceId, int] = {}
    for entry in devices:
        count = entry.config.get("pixel_count")
        counts[entry.id] = count if isinstance(count, int) else 1
    return counts


class PadNotShown(StrEnum):
    """Why a light doesn't show the pad that is on."""

    SWITCHED_OFF = "switched_off"  # it has an effect, which doesn't run
    # Another light runs on them, or on a device that can't show both
    # (VirtualManager._cannot_run_beside).
    PIXELS_IN_USE = "pixels_in_use"
    NO_PIXELS = "no_pixels"
    SILENCE = "silence"  # the lights are dark until the sound is back
    DRAFT = "draft"  # it shows a draft, which nothing tints
    DMX_COLOR = "dmx_color"  # a DMX mapping sets its color, or makes it a wash
    DMX_PAUSED = "dmx_paused"  # DMX pressed the pad, and is held off this light


def is_gap(device_id: str) -> bool:
    """Whether a segment with this device id is a gap: pixels of the effect
    that go to no device."""
    return device_id == GAP


def segment_problem(
    devices,
    device_id: str,
    start: int,
    end: int,
    *,
    loc: tuple[str | int, ...] = (),
    exempt_gaps: bool = True,
) -> Invalid | None:
    """The first thing wrong with a run of a device's pixels, or None. loc is
    where the run is in the request. Gaps (see is_gap) are exempt from the checks
    unless exempt_gaps is False (a highlight lights real pixels). The one rule
    behind the strict request checks (segments, highlight) and the load path's
    repair."""
    if exempt_gaps and is_gap(device_id):
        return None
    device_loc = (*loc, "device_id")
    v1_text = f"Unknown device: {device_id}"
    try:
        device = devices.get_or_raise(device_id)
    except NotFound:
        return UnknownId("device", device_id, loc=device_loc, with_ids=v1_text)
    except Conflict as not_loaded:
        return Invalid(not_loaded.told, loc=device_loc, with_ids=v1_text)
    problem = pixel_range_problem(device.pixel_count, start, end)
    if problem is None:
        return None
    field, reason, reason_of_v1 = problem
    return Invalid(reason, loc=(*loc, field), with_ids=reason_of_v1)


def repaired_frequency(config: VirtualConfig) -> VirtualConfig:
    """config with frequency_min < frequency_max: equal values are widened by
    1 Hz, reversed ones swapped. For stored and legacy input; the manager's
    request methods refuse such a range instead."""
    low, high = config.frequency_min, config.frequency_max
    if low == high:
        if high < MAX_FREQ:
            high += 1
        else:
            low -= 1
        _LOGGER.warning(
            "Frequency range was zero-width. Adjusted to %s-%s Hz.", low, high
        )
    elif low > high:
        _LOGGER.warning(
            "frequency_min (%s) must be less than frequency_max (%s). Swapping values.",
            low,
            high,
        )
        low, high = high, low
    if (low, high) == (config.frequency_min, config.frequency_max):
        return config
    return replace_model(config, frequency_min=low, frequency_max=high)


def repaired_config(config: VirtualConfig) -> VirtualConfig:
    """config as stored data is repaired: the frequency range made valid (see
    repaired_frequency) and a rotate on one row zeroed. For the rows a device
    measures (set_device_rows); the manager's request methods refuse such a
    config."""
    config = repaired_frequency(config)
    if config.rows <= 1 and config.rotate != 0:
        config = replace_model(config, rotate=0)
    return config


def _apply_gradient_override(
    frame: np.ndarray, lut: np.ndarray, lut_size: int
) -> np.ndarray:
    """Recolor *frame* using a gradient LUT indexed by per-pixel hue.

    The effect's per-pixel **brightness** (HSV value = max RGB channel) is
    preserved so beats, scrolls, and animations continue to show motion.
    The *hue* of each pixel is used to select which gradient color to use,
    so a scrolling rainbow remaps cleanly to the override gradient palette.

    Args:
        frame:    N×3 float array (0–255), the assembled effect output.
        lut:      L×3 float array (0–255), pre-sampled gradient at L positions.
        lut_size: number of LUT entries (L).

    Returns:
        N×3 float array with gradient colors scaled by the effect's brightness.
    """
    f = frame / 255.0  # (N, 3) in [0, 1]
    r, g, b = f[:, 0], f[:, 1], f[:, 2]
    maxc = np.maximum(np.maximum(r, g), b)  # HSV value (brightness)
    minc = np.minimum(np.minimum(r, g), b)
    diff = maxc - minc

    hue = np.zeros(len(frame), dtype=float)
    chromatic = diff > 1e-6
    mr = chromatic & (r == maxc)
    mg = chromatic & (g == maxc) & ~mr
    mb = chromatic & (b == maxc) & ~mr & ~mg
    hue[mr] = ((g[mr] - b[mr]) / diff[mr]) % 6
    hue[mg] = (b[mg] - r[mg]) / diff[mg] + 2
    hue[mb] = (r[mb] - g[mb]) / diff[mb] + 4
    hue /= 6.0  # normalise to [0, 1]

    indices = np.clip((hue * (lut_size - 1)).astype(int), 0, lut_size - 1)
    # Scale gradient color by the effect's per-pixel brightness
    return lut[indices] * maxc[:, np.newaxis]


@dataclass(frozen=True)
class OffBecause:
    """LedFx switched a light off, as another one took its place."""

    virtual_id: str
    by_virtual_id: str
    # They share LEDs; or a device shows either its own light or those that
    # others put on it (VirtualManager._cannot_run_beside).
    reason: Literal["same_leds", "same_device"]


class Virtual:
    # Set by VirtualManager.create.
    _id: VirtualId
    is_device: DeviceId | Literal[False] = False
    auto_generated: bool = False
    # The device part this virtual was made for, if any.
    part_of: DevicePart | None = None

    _paused = False
    # Whether a pause turns this light black once more, when the frame that was
    # being drawn has ended (VirtualManager._black_after). Loop only.
    black_is_due = False
    _active = False
    # Set while it is off for another virtual, and not because somebody
    # switched it off. The VirtualManager sets it. Not stored: a restart finds
    # it again (VirtualManager._find_why_off).
    off_because: OffBecause | None = None
    _retired = False  # set by retire
    _active_effect = None
    # Changed on the loop only, under self.lock while its last frame isn't drawn.
    _transition: Transition | None = None
    # While it fades in or out for its switch. Changed as _transition.
    _switching: Switching | None = None
    # What it shows in place of its effect (show_draft).
    _draft: "BuiltEffect | None" = None
    # Whether it runs without an effect, for the color of its venue's pad only
    # (show_pad).
    _shows_pad_only = False

    _last_render_error = float("-inf")
    # Its frames on the drawing thread, while it is active.
    _frames: Drawn | None = None
    # When its next frame is due (time.perf_counter). Only draw_frame uses it.
    _frame_due = float("-inf")
    # When the frame that is drawn now was due, or MADE_UP_AT_MOST_S before it began if
    # that is later. From one to the next is the time that the frame rate gives, unless
    # one was missed or late. None before the first.
    frame_at: float | None = None
    # Frames in a row that raised (_frame_failed).
    _failed_frames = 0
    # The last frame that was shown. Not a copy: nothing writes to it any more,
    # as no other frame gets its memory while it is kept here (FrameMemory).
    _shown_frame: NDArray[np.floating] | None = None
    # assembled_frame, and the main brightness that is in it. One pair, as a Blender may
    # read it on another thread. Not there before the first frame.
    _assembled: tuple[NDArray[np.floating] | None, float]
    # The main brightness as the frame that is drawn now has it.
    _dimmed_by: float = 1.0

    def _checked_frequency_range(self, config: VirtualConfig) -> VirtualConfig:
        """Set frequency_range from config, repaired (see repaired_frequency);
        the repaired config is returned."""
        config = repaired_frequency(config)
        self.frequency_range = FrequencyRange(
            config.frequency_min, config.frequency_max
        )
        return config

    def __init__(self, ledfx, config: VirtualConfig, device_frames: DeviceFrames):
        self._ledfx = ledfx
        self._config = config
        # Where the frames this virtual's devices send go (_send_to_device).
        self._device_frames = device_frames
        self._segments = []
        # Whether these are the whole of the device this is the own virtual of,
        # by the size it had when they were set (VirtualManager.fit_to_device).
        self.spans_own_device = False
        self._calibration = False
        # Ends calibration that runs for a limited time.
        self._calibration_end: asyncio.TimerHandle | None = None
        self._hl_state = False
        self._hl_device = None
        self._hl_start = 0
        self._hl_end = 0
        self._hl_step = 1
        self._oneshots = []
        self.lock = threading.Lock()
        # The effects that frames which hang may be drawing, by the lock such a
        # frame holds (_leave_frame_behind). Loop only.
        self._left_behind: dict[threading.Lock, list[Effect]] = {}
        self._streaming = False

        # Precompiled device remap structure for fast pixel mapping
        # Maps virtual indices to device indices per device
        self._device_remap: dict = {}

        # Color override: when set, overpaints assembled_frame before flush.
        # Effects keep running in the background; override is instant on/off.
        self._color_override: str | None = None
        self._color_override_frame: np.ndarray | None = None
        # For gradient overrides: 1024-entry LUT sampled by per-pixel hue.
        self._color_override_lut: np.ndarray | None = None
        # The override of follow_color, which the next frame takes up. Written
        # on the loop only.
        self._followed_color: str | None = None

        # DMX wash takeover (fixture mode): when set, the assembled frame is
        # fully replaced by this solid color (3 floats, 0-255) before flush, so
        # the virtual behaves like a dumb DMX wash fixture. The running effect is
        # suppressed (not removed) and is revealed again the moment the takeover
        # is cleared. Driven externally (e.g. the DMX input integration).
        # Replaced whole, never changed, so it needs no lock.
        self._dmx_wash: np.ndarray | None = None

        # DMX pause (device-level mute): when True, the DMX input integration
        # must not apply any mapping (wash, color, or venue-trigger override)
        # to this virtual. Stored in its entry, as "active" is.
        self._dmx_paused: bool = False

        self._debug_flush_total = 0.0
        self._debug_last_report = time.perf_counter()
        self._debug_flush_frames = 0

        self._preview_memory = FrameMemory()

        # Initialize calibration cache per instance to avoid concurrent access issues
        self._calibration_cache = CalibratorPatternCache()

        # Validate, adjust, and initialize frequency range
        self._config = self._checked_frequency_range(config)

        # Initialize transitions - will be resized in _reactivate_effect() when effect activates
        self.transitions = Transitions(0)

    def activate_segments(self, segments):
        assert_loop_thread(self._ledfx.loop)
        # Always use optimized batch mode for segment activation
        # Group segments by device for batch adding
        segments_by_device = {}
        for device_id, start_pixel, end_pixel, _invert in segments:
            # A gap has no device to activate.
            device = self._ledfx.devices.get(device_id)
            if device is None:
                continue
            if device_id not in segments_by_device:
                segments_by_device[device_id] = []
            segments_by_device[device_id].append((start_pixel, end_pixel))

        # Activate devices and add all segments in batch
        for device_id, device_segments in segments_by_device.items():
            device = self._ledfx.devices.get(device_id)
            if not device.is_active():
                device.activate()
            device.add_segments_batch(self.id, device_segments)

    def deactivate_segments(self):
        assert_loop_thread(self._ledfx.loop)
        for device in self._devices:
            device.clear_virtual_segments(self.id)

    def validate_segment(self, segment):
        format_problem = segment_format_problem(segment)
        if format_problem is not None:
            _LOGGER.warning("%s", format_problem)
            raise ValueError(format_problem)

        device_id, start_pixel, end_pixel, invert = segment

        problem = segment_problem(
            self._ledfx.devices, device_id, start_pixel, end_pixel
        )
        if problem is None:
            return segment
        device = self._ledfx.devices.get(device_id)
        if device is None:
            # Kept as it is, so that the other segments keep their pixels of
            # the effect, and nothing is lost if the device comes back.
            _LOGGER.warning(
                "Virtual '%s': its segment on %s lights nothing, as there is no "
                "such device",
                self.log_name,
                device_id,
            )
            return segment
        _LOGGER.warning(
            "Invalid segment pixels in Virtual '%s': segment('%s' (%s, %s)) valid pixels between (0, %s)",
            self.log_name,
            device.log_name,
            start_pixel,
            end_pixel,
            device.pixel_count - 1,
        )
        start_pixel = max(start_pixel, 0)
        end_pixel = max(end_pixel, 0)
        start_pixel = min(start_pixel, end_pixel)
        if start_pixel >= device.pixel_count:
            start_pixel = device.pixel_count - 1
        if end_pixel >= device.pixel_count:
            end_pixel = device.pixel_count - 1
        segment = [device_id, start_pixel, end_pixel, invert]
        _LOGGER.warning("Fixed to %s", segment)
        return segment

    def invalidate_cached_props(self):
        assert_loop_thread(self._ledfx.loop)
        # invalidate cached properties
        for prop in [
            "pixel_count",
            "refresh_rate",
            "_devices",
            "_segments_by_device",
            "effective_pixel_count",
            "group_size",
        ]:
            self.__dict__.pop(prop, None)
        if self._frames is not None:
            self._ledfx.drawing.has_changed(self._frames)

    def _reactivate_effect(self):
        self._cut_transition()
        self.transitions = Transitions(self.effective_pixel_count)
        for effect in (self._active_effect, self._draft):
            if effect is not None:
                effect._deactivate()
                if self.pixel_count > 0:
                    effect.activate(self)
        # Grouping changes the frame size, so rebuild any active override.
        if self._color_override is not None:
            self._apply_color_override_to_effect()

    def update_segments(self, segments_config):
        """
        Update the segments of the virtual with the given configuration.

        Args:
            segments_config (list): A list of segment configurations.

        Raises:
            ValueError: If the new set of segments cannot be activated.

        Returns:
            None
        """
        assert_loop_thread(self._ledfx.loop)
        with self.lock:
            if not isinstance(segments_config, (list, tuple)):
                raise ValueError(  # noqa: TRY004 - callers catch ValueError
                    f"Invalid segments: {segments_config}, should be a list of segments"
                )
            segments_config = [
                list(item) if isinstance(item, (list, tuple)) else item
                for item in segments_config
            ]
            _segments = [self.validate_segment(s) for s in segments_config]
            changed = _segments != self._segments

            _pixel_count = self.pixel_count

            if changed:
                if self.runs:
                    self.deactivate_segments()
                    # try to register this new set of segments
                    # if it fails, restore previous segments and raise the error
                    try:
                        self.activate_segments(_segments)
                    except ValueError:
                        self.deactivate_segments()
                        self.activate_segments(self._segments)
                        raise

                old_segments = self._segments
                self._segments = _segments

                self.invalidate_cached_props()

                # Compile device remap structure for fast pixel mapping
                self._compile_device_remap()

                # Restart active effect if total pixel count has changed
                # eg. devices might be reordered, but total pixel count is same
                # so no need to restart the effect
                if self.pixel_count != _pixel_count:
                    # chenging segments is a deep edit, just flush any transition
                    try:
                        self._reactivate_effect()
                    except Exception:
                        # Roll back fully: device segments, our segments, and
                        # the effect restarted at the old size.
                        if self.runs:
                            self.deactivate_segments()
                            self.activate_segments(old_segments)
                        self._segments = old_segments
                        self.invalidate_cached_props()
                        self._compile_device_remap()
                        try:
                            self._reactivate_effect()
                        except Exception:
                            # Same effect, same fault: report the original.
                            _LOGGER.exception(
                                "Virtual %s: effect did not restart after the "
                                "segment rollback",
                                self.log_name,
                            )
                        # The VirtualManager turns off devices only the new
                        # segments activated (check_and_deactivate_devices).
                        raise

            self.spans_own_device = self._is_on_whole_own_device()
            # Update internal config with new segment if it exists, device creation only substantiates this later, so we need the test
            entry = self.entry
            if entry is not None:
                entry.segments = self._segments

            _LOGGER.debug(
                "Virtual %s: updated with %s segments, totalling %s pixels",
                self.log_name,
                len(self._segments),
                self.pixel_count,
            )
        if changed:
            self._ledfx.events.fire_event(
                ResourceChangedEvent(Resource.VIRTUAL, self.id)
            )

    def _is_on_whole_own_device(self) -> bool:
        if len(self._segments) != 1:
            return False
        device_id, start_pixel, end_pixel, _invert = self._segments[0]
        device = self._ledfx.devices.get(device_id)
        return (
            device is not None
            and device_id == self.is_device
            and (start_pixel, end_pixel) == (0, device.pixel_count - 1)
        )

    def _is_quicker_at_once(self) -> bool:
        """Whether a frame reaches the devices quicker through index arrays
        than segment by segment: with many short segments."""
        widths = [
            end - start + 1
            for device_id, start, end, _ in self._segments
            if not is_gap(device_id)
        ]
        return len(widths) >= AT_ONCE_FROM_SEGMENTS and sum(
            widths
        ) < AT_ONCE_BELOW_PIXELS_A_SEGMENT * len(widths)

    def _compile_device_remap(self):
        """
        Precompile device remap structure for fast pixel mapping in flush(),
        when it is the quicker way (_is_quicker_at_once).
        Builds src (virtual indices) and dst (device indices) arrays per device.
        """
        device_remap = {}

        # Only compile for span mode - copy mode needs different handling
        if self._config.mapping != "span" or not self._is_quicker_at_once():
            self._device_remap = {}
            return

        _LOGGER.debug("Virtual %s: compiling device remap", self.log_name)

        # Group segments by device and build index arrays
        device_buffers = {}  # {device_id: {"src": list, "dst": list}}
        virtual_offset = 0

        for device_id, device_start, device_end, reverse in self._segments:
            segment_width = device_end - device_start + 1

            # Skip gaps - they are placeholders for empty space
            # But still advance virtual_offset to consume those pixels from the virtual's buffer
            if is_gap(device_id):
                virtual_offset += segment_width
                continue

            # Skip segments with invalid width
            if segment_width <= 0:
                continue

            # Build virtual indices for this segment
            virtual_indices = np.arange(
                virtual_offset, virtual_offset + segment_width, dtype=np.int32
            )

            # Build device indices for this segment
            device_indices = np.arange(device_start, device_end + 1, dtype=np.int32)

            # Handle reverse flag by reversing virtual indices
            if reverse:
                virtual_indices = virtual_indices[::-1]

            # Initialize device buffer if needed
            if device_id not in device_buffers:
                device_buffers[device_id] = {"src": [], "dst": []}

            # Append indices to device buffers
            device_buffers[device_id]["src"].append(virtual_indices)
            device_buffers[device_id]["dst"].append(device_indices)

            virtual_offset += segment_width

        # Convert lists to numpy arrays
        for device_id, buffers in device_buffers.items():
            device_remap[device_id] = {
                "src": (
                    np.concatenate(buffers["src"])
                    if buffers["src"]
                    else np.array([], dtype=np.int32)
                ),
                "dst": (
                    np.concatenate(buffers["dst"])
                    if buffers["dst"]
                    else np.array([], dtype=np.int32)
                ),
            }

        # Filter out devices that don't exist
        device_remap = {
            device_id: remap
            for device_id, remap in device_remap.items()
            if self._ledfx.devices.get(device_id) is not None
        }

        self._device_remap = device_remap

    def set_effect(
        self,
        effect,
        *,
        transition: bool = True,
        run: bool = True,
        only_settings_change: bool = False,
    ):
        """
        Sets the active effect for the virtual device.

        Args:
            effect: The effect to set as the active effect.
            transition: Whether to blend from the previous effect (with the
                        virtual's transition settings).
            run: Whether to run the virtual, which takes its pixels. Without
                 it a paused virtual gets the effect and stays paused.
            only_settings_change: Whether it is the running effect started anew
                 with other settings, and told as a change of those: nobody
                 chose an effect.

        A primitive: only the VirtualManager calls it (TemporaryEffects
        changes effects through the manager), and the manager decides the
        transition (VirtualManager._swap_effect): a temporary effect cuts in and
        out, unless it was asked to show one.

        Raises:
            ValueError: If no configured device segments are available.
            RuntimeError: If an error occurs while setting the active effect.

        """
        assert_loop_thread(self._ledfx.loop)
        self._refuse_once_retired()
        with self._between_frames():
            if not self._devices:
                _LOGGER.warning(
                    "Virtual %s: cannot activate, no configured device segments",
                    self.log_name,
                )
                raise BadValue(
                    _NO_SEGMENTS, v1_text=f"Virtual {self.id}: {_NO_SEGMENTS_OF_V1}"
                )

            if effect is not None:
                # Before the one that runs goes: that stays if this one refuses.
                try:
                    effect.activate(self)
                except Exception:
                    self._discard_effect(effect)
                    raise

            if not (self._active or self.fades_out):
                self.clear_active_effect()  # a light that is dark begins from black
            if transition and self._can_mix():
                self._begin_transition(
                    self._active_effect or DummyEffect(self.effective_pixel_count),
                    self._config.transition_time,
                )
            else:
                self.clear_active_effect()
                self.end_transition()

            self._active_effect = effect
            if self._active_effect is None:
                _LOGGER.warning(
                    "No effect was set (effect is None). Skipping activation for virtual '%s'.",
                    self.log_name,
                )
                return
            if self._frames is not None and not only_settings_change:
                self._ledfx.drawing.draws_something_else(self._frames)
            # Re-apply any active color override to the new effect
            if self._color_override is not None:
                self._apply_color_override_to_effect()
            self._ledfx.events.fire_event(
                EffectUpdatedEvent(self._active_effect.id, self.id)
                if only_settings_change
                else EffectSetEvent(
                    self._active_effect.name,
                    self._active_effect.id,
                    self.id,
                    self._active_effect.type,
                    self._active,
                    self._streaming,
                )
            )
        if not run:
            return
        try:
            if transition and self.fades_out and self.has_transition:
                self.fade_in()
            else:
                self.active = True
            if not transition:
                self._end_switching()  # it cuts in, also on a light that fades in
        except RuntimeError:
            self.active = False
            raise

    def clear_effect(
        self, *, transition: bool = True, then: "Callable[[Virtual], object]"
    ) -> None:
        """Stop the running effect: fade it out (unless transition is
        False). Once that is over, the loop calls then, which blanks and pauses
        the virtual (clear_frame). A new effect before that cancels it.

        A primitive: only the VirtualManager calls it (TemporaryEffects
        changes effects through the manager), and the manager decides the
        transition (VirtualManager._stop_effect)."""
        assert_loop_thread(self._ledfx.loop)
        with self._between_frames():
            self._ledfx.events.fire_event(EffectClearedEvent(self.id))
            # The drawing thread, which ends the fade, knows nothing of automated().
            when_over = partial(copy_context().run, then, self)
            if transition and self._can_mix():
                self._begin_transition(
                    self._active_effect, self._config.transition_time, when_over
                )
                self._active_effect = DummyEffect(self.effective_pixel_count)
            else:
                self.clear_active_effect()
                self._begin_transition(None, 0, when_over)

    def go_black(self) -> None:
        """Draw nothing in place of the running effect, so that the next one comes
        out of black. A primitive: only TemporaryEffects calls it, and then brings
        back what ran before."""
        assert_loop_thread(self._ledfx.loop)
        with self._between_frames():
            self.clear_active_effect()
            self._active_effect = DummyEffect(self.effective_pixel_count)

    def _can_mix(self) -> bool:
        """Whether the light has a transition that its effect can leave with."""
        return self.has_transition and not self._is_left_behind(self._active_effect)

    @property
    def has_transition(self) -> bool:
        """Whether changes of this light take time, by its settings."""
        config = self._config
        return config.transition_mode != "None" and config.transition_time > 0

    def _begin_transition(
        self,
        leaving: Effect | DummyEffect | None,
        seconds: float,
        when_over: Callable[[], object] | None = None,
    ) -> None:
        """Mix leaving with the effect that comes, in place of what was mixed until
        now. The caller holds self.lock."""
        self.end_transition()
        fps = self.refresh_rate or 1  # none without a device, but nothing draws then
        self._transition = transition = Transition(
            leaving, seconds, first_step_s=1 / fps, when_over=when_over
        )
        if when_over is not None:
            draws_the_end = leaving is not None and self.runs
            transition.timer = self._ledfx.loop.call_later(
                seconds + (LAST_FRAME_WITHIN_S if draws_the_end else 0),
                self._transition_is_over,
                transition,
            )

    def _transition_is_over(self, transition: Transition) -> None:
        """Its last frame is drawn, or none comes any more."""
        if transition is not self._transition:
            return  # another one took its place
        if transition.when_over is None:
            self.end_transition()
        else:
            transition.when_over()

    def end_transition(self) -> None:
        """Show only what comes, and don't switch the light off after it."""
        assert_loop_thread(self._ledfx.loop)
        self._cut_transition()
        transition, self._transition = self._transition, None
        if transition is not None and transition.timer is not None:
            transition.timer.cancel()

    def _cut_transition(self) -> None:
        """Show only what comes. After an effect that was stopped, the light still
        goes off."""
        assert_loop_thread(self._ledfx.loop)
        if self._transition is not None:
            leaving, self._transition.leaving = self._transition.leaving, None
            self._discard_effect(leaving)

    @property
    def leaving_effect(self) -> Effect | DummyEffect | None:
        """What a transition mixes with the effect that comes."""
        return None if self._transition is None else self._transition.leaving

    def shown_effects(self) -> list[Effect]:
        """The running effect and the one fading out. A transition's
        placeholder (DummyEffect) is none."""
        shown = (self._active_effect, self.leaving_effect)
        return [effect for effect in shown if isinstance(effect, Effect)]

    def clear_active_effect(self):
        assert_loop_thread(self._ledfx.loop)
        effect, self._active_effect = self._active_effect, None
        self._discard_effect(effect)

    def _discard_effect(self, effect: Effect | DummyEffect | None) -> None:
        # The slot is already empty, so a failure here cannot wedge the virtual.
        if effect is None:
            return
        # Save effect_id before deactivating (in case deactivate clears it)
        effect_id = getattr(effect, "id", None)
        if isinstance(effect, Effect) and self._is_left_behind(effect):
            # A frame that hangs holds its lock: _left_frame_ended stops it.
            self._ledfx.drawing.remove_all(effect.own_draws, 0)
        else:
            self._end_effect(effect)
        # CRITICAL: Remove effect from registry to allow garbage collection
        # Only destroy if it has an ID (DummyEffect doesn't have one), and only
        # this effect's entry: ids are reused once destroyed.
        if effect_id is not None and self._ledfx.effects.get(effect_id) is effect:
            self._ledfx.effects.destroy(effect_id)

    def _end_effect(self, effect: Effect | DummyEffect) -> None:
        try:
            effect._deactivate()
        except Exception:  # whoever takes its place runs all the same
            _LOGGER.exception("Virtual %s: an effect did not stop", self.log_name)

    @contextmanager
    def _between_frames(self) -> Generator[None]:
        """Hold self.lock, for a change of the effect. A frame that hangs holds it
        too, perhaps for good. That one is left behind: the light goes on with a
        new lock and new frames."""
        lock = self.lock
        if not lock.acquire(timeout=self._longest_wait()):
            lock = self._leave_frame_behind()
        try:
            yield
        finally:
            lock.release()

    def _longest_wait(self) -> float:
        """How long to wait for the frame that is drawn at this moment, in seconds.
        Not long while an earlier one still hangs: whoever drags a slider asks for
        many changes, and each may hang again."""
        hangs_after = HANG_AFTER_S if self._left_behind else FRAME_STOP_SECONDS
        frames = self._frames
        drawn_for = 0.0 if frames is None else self._ledfx.drawing.has_run_for(frames)
        return max(hangs_after - drawn_for, 0.0)

    def try_to_change(self, effect: Effect, changes: Mapping[str, object]) -> bool:
        """Change some settings of effect, which this light shows. False if it
        hangs, and then nothing is changed: a frame that hangs holds its lock.
        Raises as Effect.update_config."""
        assert_loop_thread(self._ledfx.loop)
        if self._has_hanging_step(effect):
            return False
        has_changed = effect.update_config(changes, timeout=self._longest_wait())
        if has_changed and self._frames is not None:
            self._ledfx.drawing.has_changed(self._frames)
        return has_changed

    def try_to_put_part(
        self, effect: EffectWithParts, name: str, part: Effect | None
    ) -> bool:
        """EffectWithParts.put_part for an effect that this light shows. False if it
        hangs, as with try_to_change."""
        assert_loop_thread(self._ledfx.loop)
        if self._has_hanging_step(effect):
            return False
        is_put = effect.put_part(name, part, timeout=self._longest_wait())
        if is_put and self._frames is not None:
            self._ledfx.drawing.has_changed(self._frames)
        return is_put

    def _has_hanging_step(self, effect: Effect) -> bool:
        """A step holds no lock, but goes on hanging."""
        has_run_for = self._ledfx.drawing.has_run_for
        return any(has_run_for(d) >= FRAME_STOP_SECONDS for d in effect.own_draws)

    def _leave_frame_behind(self) -> threading.Lock:
        """Draw this light anew, while a frame of it hangs. Returns the new
        self.lock, which the caller holds.

        The frame keeps the old lock, and those of the effects it draws. Once it
        ends, it sends nothing (draw_frame), unless it was sending already, and
        those effects can be stopped."""
        self._log_frame_hangs()
        left = self.lock
        self._left_behind[left] = self.shown_effects()
        if self._frames is not None:
            self._ledfx.drawing.remove(self._frames, 0)
            self._frames = replace(self._frames)
        lock = threading.Lock()
        lock.acquire()  # before a new frame can take it
        self.lock = lock
        if not left.locked():
            # It ended just now, and may not have seen that it was left behind.
            call_on_loop(self._ledfx.loop, self._left_frame_ended, left)
        if self.runs:
            self._start_frames()
        return lock

    def _is_left_behind(self, effect: Effect | DummyEffect | None) -> bool:
        """Whether a frame that was left behind may be drawing effect."""
        return any(effect in effects for effects in self._left_behind.values())

    def _left_frame_ended(self, lock: threading.Lock) -> None:
        """The frame that was left behind with lock has ended after all: stop the
        effects that were replaced meanwhile."""
        for effect in self._left_behind.pop(lock, ()):
            is_shown = effect in (self._active_effect, self.leaving_effect)
            if not is_shown and not self._is_left_behind(effect):
                self._end_effect(effect)

    def clear_frame(self):
        """
        Clears the frame by performing the following steps:
        1. Clears the active effect.
        2. Clears the transition effect.
        3. If the virtual device is active:
           - Clears all the pixel data by setting it to zeros.
           - Flushes the assembled frame to the device.
           - Fires a VirtualUpdateEvent to notify listeners of the updated frame.
           - Releases the lock.
           - Deactivates the virtual device.
        A virtual that is off already only loses its effect, and says so. One
        that shows a draft goes on showing it.
        """
        assert_loop_thread(self._ledfx.loop)
        # Little tricky logic here - we need to clear the active effect and
        # transition effect before we flush the frame, but we need to flush
        # the frame before we deactivate the virtual device. We also need to
        # make sure that we don't clear the frame if the virtual device is
        # not active.
        # All of this requires thread lock management that's a bit unwieldy

        with self._between_frames():
            # Not a DummyEffect: clear_effect has told of the one it faded out.
            had_effect = self.running_effect is not None
            was_active = self._active or self.fades_out
            self.clear_active_effect()
            self.end_transition()
            if was_active:
                if self._draft is None:
                    self._send_black()
            elif had_effect:
                self._ledfx.events.fire_event(
                    ResourceChangedEvent(Resource.VIRTUAL, self.id)
                )

        # Deactivate the device - this requires the thread lock
        # Hence why we do it outside of the lock and after the frame is cleared
        # This is because the deactivate method will join the thread
        # and we don't want to call join while holding the lock
        if was_active:
            self.deactivate()

    def _send_black(self) -> None:
        """The last frame before it stops. The caller holds self.lock."""
        # A flash would be drawn over it, and stay on the light.
        for oneshot in self._oneshots:
            oneshot.active = False
        self._oneshots.clear()
        black = np.zeros((self.pixel_count, 3))
        self.flush(black)
        self._fire_update_event(black)

    def show_black_while_paused(self) -> None:
        """Show black in the previews. The devices get theirs from the manager."""
        assert_loop_thread(self._ledfx.loop)
        self._fire_update_event(np.zeros((self.effective_pixel_count, 3)))

    def is_drawing_a_frame(self) -> bool:
        """Whether a frame is being drawn at this moment. Never waits."""
        assert_loop_thread(self._ledfx.loop)
        if not self.lock.acquire(blocking=False):
            return True
        self.lock.release()
        return False

    def force_frame(self, color):
        """
        Force all pixels in device to color
        Use for pre-clearing in calibration scenarios
        """
        assert_loop_thread(self._ledfx.loop)
        self.black_is_due = False
        with self.lock:  # as the drawing thread draws its frames
            # Not whole numbers: a flash is blended into it.
            self.assembled_frame = np.full(
                (self.effective_pixel_count, 3), color, dtype=float
            )
            self.flush(self.assembled_frame)
            self._fire_update_event()

    _GRADIENT_LUT_SIZE = 1024

    def _build_override_frame(self):
        """Build override data from the stored color/gradient string.

        Returns:
            (spatial_frame, gradient_lut) where:
            - spatial_frame: N×3 float array, gradient sampled at pixel positions.
              Used for solid colors, and as the static "preview" for gradients.
            - gradient_lut: 1024×3 float array sampled uniformly 0→1, or None for
              solid colors. Used at render time: per-pixel hue → LUT index → color.
        """
        # Frames are assembled at the grouped size, so match it here.
        n = self.effective_pixel_count
        if self._color_override is None or not n:
            return None, None

        parsed = parse_gradient(self._valid_color_override())

        if isinstance(parsed, RGB):
            spatial = np.tile([parsed.red, parsed.green, parsed.blue], (n, 1)).astype(
                float
            )
            return spatial, None  # solid color: no LUT needed

        # Gradient: build spatial frame (for static pad preview) + LUT
        def _sample_hex(gradient: Gradient, pos: float) -> tuple[int, int, int]:
            hex_c = gradient.sample(pos)
            return (
                int(hex_c[1:3], 16),
                int(hex_c[3:5], 16),
                int(hex_c[5:7], 16),
            )

        spatial = np.empty((n, 3), dtype=float)
        for i in range(n):
            r, g, b = _sample_hex(parsed, i / max(n - 1, 1))
            spatial[i] = [r, g, b]

        lut_size = self._GRADIENT_LUT_SIZE
        lut = np.empty((lut_size, 3), dtype=float)
        for i in range(lut_size):
            r, g, b = _sample_hex(parsed, i / (lut_size - 1))
            lut[i] = [r, g, b]

        return spatial, lut

    def _valid_color_override(self) -> str:
        """The override, or white if it does not parse or is a gradient with
        no colors (same for every effect)."""
        override = self._color_override or ""
        try:
            validate_gradient(override)
        except ValueError:
            _LOGGER.warning(
                "Virtual %s: invalid color override '%s', using white",
                self.log_name,
                override,
            )
            return "#ffffff"
        return override

    def _apply_color_override_to_effect(self):
        """Internal: route override to the effect or to post-processing.

        Called (inside self.lock) whenever the override is activated or the
        pixel count changes while an override is active.
        """
        from ledfx.effects.gradient import GradientEffect

        if self._color_override is None:
            return

        if isinstance(self._active_effect, GradientEffect):
            # The effect handles color natively — inject the override gradient
            # so animations (roll, modulation, etc.) continue unaffected.
            self._active_effect.set_gradient_override(self._valid_color_override())
            # No post-processing needed
            self._color_override_frame = None
            self._color_override_lut = None
        else:
            # Fallback: post-process the assembled frame for effects that don't
            # expose a gradient config (e.g. Energy, custom solid-color effects).
            self._color_override_frame, self._color_override_lut = (
                self._build_override_frame()
            )

    @property
    def color_override(self) -> str | None:
        """The color or gradient this virtual shows in place of its
        effect's own, or None."""
        return self._followed_color or self._color_override

    def set_color_override(self, color_or_gradient: str):
        """Activate a persistent color override on this virtual.

        For GradientEffect-based effects the override is injected directly into
        the effect's gradient curve, so all animations continue in the new
        colors (identical to changing the effect's color via the UI).

        For other effects the assembled frame is post-processed each cycle
        using a luminance-preserving tint.
        """
        assert_loop_thread(self._ledfx.loop)
        with self.lock:
            # Also when it had this color from DMX, and has it from a pad now.
            changed = (
                self._followed_color is not None
                or self._color_override != color_or_gradient
            )
            self._followed_color = None
            self._color_override = color_or_gradient
            self._apply_color_override_to_effect()
        if changed:
            self._ledfx.events.fire_event(
                ResourceChangedEvent(Resource.VIRTUAL, self.id)
            )

    def clear_color_override(self):
        """Remove the color override; the running effect is immediately visible again."""
        assert_loop_thread(self._ledfx.loop)
        from ledfx.effects.gradient import GradientEffect

        with self.lock:
            changed = self.color_override is not None
            self._followed_color = None
            self._color_override = None
            self._color_override_frame = None
            self._color_override_lut = None
            if isinstance(self._active_effect, GradientEffect):
                self._active_effect.clear_gradient_override()
        if changed:
            self._ledfx.events.fire_event(
                ResourceChangedEvent(Resource.VIRTUAL, self.id)
            )

    def follow_color(self, color: str) -> None:
        """Loop only: set_color_override for a color that changes many times
        a second, such as live DMX. The next frame takes it up, so this never
        waits for a frame that is being rendered. It tells that the virtual
        changed when it takes over from nothing or from a pad, but not of every
        shade."""
        assert_loop_thread(self._ledfx.loop)
        takes_over = self._followed_color is None
        self._followed_color = color
        if takes_over:
            self._ledfx.events.fire_event(
                ResourceChangedEvent(Resource.VIRTUAL, self.id)
            )

    def _take_up_followed_color(self) -> None:
        """Inside self.lock, before a frame."""
        color = self._followed_color
        if color is not None and color != self._color_override:
            self._color_override = color
            self._apply_color_override_to_effect()

    def set_dmx_wash(self, rgb: Sequence[float], dimmer: float = 1.0) -> None:
        """Take the virtual over as a solid DMX wash fixture.

        While active, the drawing thread replaces the assembled frame with a
        solid ``rgb * dimmer`` color, suppressing (but not removing) the
        running effect. Intended for external DMX control (e.g. SoundSwitch via
        the DMX input integration), so an LED run can be programmed alongside
        real wash fixtures.

        Args:
            rgb: iterable of 3 values in the 0-255 range (R, G, B).
            dimmer: master brightness multiplier in the 0.0-1.0 range.
        """
        assert_loop_thread(self._ledfx.loop)
        full = np.clip(np.asarray(rgb, dtype=float), 0, 255)
        takes_over = self._dmx_wash is None
        self._dmx_wash = full * float(np.clip(dimmer, 0.0, 1.0))
        if takes_over:
            self._ledfx.derived_changes.look_soon()  # it no longer shows its pad

    def clear_dmx_wash(self) -> None:
        """Release the DMX wash takeover; the running effect is visible again."""
        assert_loop_thread(self._ledfx.loop)
        if self._dmx_wash is not None:
            self._dmx_wash = None
            self._ledfx.derived_changes.look_soon()

    @property
    def gets_color_from_dmx(self) -> bool:
        """Whether a DMX mapping sets its color now, or makes it a wash light."""
        return self._dmx_wash is not None or self._followed_color is not None

    def set_dmx_paused(self, paused: bool) -> None:
        """Mute (or unmute) DMX Input for this virtual. The DMX Input
        integration reads it with every frame of DMX: it lets go of its wash
        and color on a paused virtual, and leaves a color from someone else.
        Stored by VirtualManager.set_dmx_paused."""
        assert_loop_thread(self._ledfx.loop)
        self._dmx_paused = paused

    def is_dmx_paused(self) -> bool:
        return self._dmx_paused

    def shown_frame(self) -> NDArray[np.floating] | None:
        """A copy of what the virtual shows now, for a preview that starts:
        the last frame that was sent, also while LedFx is paused. None when it
        has not shown anything yet."""
        frame = self._shown_frame
        if frame is None:
            return None
        if not self.runs and self._ledfx.config.flush_on_deactivate:
            return np.zeros_like(frame)  # its lights went dark when it stopped
        return frame.copy()

    def shown_part(self, name: str) -> tuple[NDArray[np.uint8], int] | None:
        """What a part of the effect showed last, for a preview that starts: its pixels
        and rows. None when it has not shown anything."""
        picture = self._pictures_of_parts().get(name)
        return None if picture is None else self._pixels_of_part(picture)

    def _pixels_of_part(self, picture: "Image.Image") -> tuple[NDArray[np.uint8], int]:
        """Its pixels, row by row, as many as the light shows, and how many rows."""
        drawn = np.array(picture.convert("RGB")).reshape(-1, 3)
        # The last row can be missing, if it isn't whole. The light is black there.
        missing = max(self.effective_pixel_count - len(drawn), 0)
        pixels = np.pad(drawn, ((0, missing), (0, 0)))
        return self._effective_to_physical_pixels(pixels), picture.height

    def _pictures_of_parts(self) -> "Mapping[str, Image.Image]":
        effect = self._active_effect
        return effect.shown_parts if isinstance(effect, EffectWithParts) else {}

    def _fire_update_event(self, frame=None):
        if frame is None:
            frame = self.assembled_frame

        physical = self._effective_to_physical_pixels(frame)
        self._shown_frame = physical
        sampler = self._ledfx.preview_sampler
        if sampler.wants_virtual(self.id):
            # The renderer reuses its buffer, so the sampler gets its own copy.
            copy = self._preview_memory.copy_of(physical)
            sampler.submit(PreviewKind.VIRTUAL, self.id, copy, self.rows)
        for name, picture in self._pictures_of_parts().items():
            if sampler.wants_part(self.id, name):
                part_id = id_of_part(self.id, name)
                sampler.submit(
                    PreviewKind.PART, part_id, *self._pixels_of_part(picture)
                )
        if self._ledfx.events.has_listeners(Event.VIRTUAL_UPDATE):
            self._ledfx.events.fire_event(
                VirtualUpdateEvent(self.id, physical, rows=self.rows)
            )

    def set_calibration(
        self, calibration: bool, *, duration_s: float | None = None
    ) -> None:
        """Turn calibration mode on or off; on, it ends after duration_s
        seconds (None: it does not). On again, it runs that long from now, and
        a highlight stays. Loop only."""
        assert_loop_thread(self._ledfx.loop)
        if self._calibration_end is not None:
            self._calibration_end.cancel()
            self._calibration_end = None
        self._calibration = calibration
        if not calibration:
            self._hl_state = False
        elif duration_s is not None:
            self._calibration_end = self._ledfx.loop.call_later(
                duration_s, self.set_calibration, False
            )

    @property
    def calibrating(self) -> bool:
        return self._calibration is not False

    def clear_highlight(self) -> None:
        assert_loop_thread(self._ledfx.loop)
        self._hl_state = False

    def set_highlight(self, h: Highlight) -> None:
        """Light a device's pixel range. Raises Invalid (at body.device_id,
        body.start or body.end, see segment_problem) for an unknown device or
        a range the device lacks, then Conflict when not calibrating; a
        refused highlight changes nothing."""
        assert_loop_thread(self._ledfx.loop)
        device_id = h.device_id.lower()
        problem = segment_problem(
            self._ledfx.devices,
            device_id,
            h.start,
            h.end,
            loc=("body",),
            exempt_gaps=False,
        )
        if problem is not None:
            raise problem
        if not self.calibrating:
            raise Conflict(
                Message(
                    "light_not_calibrating",
                    "Cannot set highlight when {light} is not in calibration mode",
                    light=self.name,
                )
            )

        # The drawing thread reads the range once _hl_state is on: set it last.
        self._hl_device = device_id
        self._hl_start = h.start
        self._hl_end = h.end
        self._hl_step = -1 if h.flip else 1
        self._hl_state = True

    @property
    def active_effect(self):
        return self._active_effect

    @property
    def running_effect(self) -> Effect | None:
        """The effect that runs. None also while the last one fades out: a
        DummyEffect is the active effect then."""
        effect = self._active_effect
        return None if isinstance(effect, DummyEffect) else effect

    @property
    def draft(self) -> "BuiltEffect | None":
        """What it shows in place of its effect, if anything."""
        return self._draft

    @property
    def runs(self) -> bool:
        """Whether its frames are drawn and it has its pixels: it is active, or
        shows a draft, or a pad without an effect, or still fades out. Only what
        shares out pixels and devices asks this. active is the user's choice, which
        is shown and stored, and the others leave that alone."""
        return (
            self._active
            or self._draft is not None
            or self._shows_pad_only
            or self.fades_out
        )

    @property
    def fades_out(self) -> bool:
        """Whether it was switched off, and its LEDs are not dark yet."""
        switching = self._switching  # once: the loop may end it meanwhile
        return switching is not None and not switching.on

    def fade_in(self) -> None:
        """Switch it on, over its transition time. A primitive: only the
        VirtualManager calls it. Raises as activate."""
        assert_loop_thread(self._ledfx.loop)
        with self._between_frames():
            level = self._brightness()
            self.active = True
            self._begin_switching(level, on=True)

    def fade_out(self, then: "Callable[[Virtual], object]") -> None:
        """Switch it off, over its transition time. It keeps its pixels until the
        loop calls then, which deactivates it. A primitive: only the VirtualManager
        calls it."""
        assert_loop_thread(self._ledfx.loop)
        with self._between_frames():
            level = self._brightness()
            self._begin_switching(level, on=False, when_over=partial(then, self))
            self._active = False
        self._ledfx.events.fire_event(VirtualPauseEvent(self.id, paused=True))

    def hide_fade_out(self) -> None:
        """Be dark at once, if it fades out. Waits for no frame, as one may hang. A
        primitive: only the VirtualManager calls it."""
        assert_loop_thread(self._ledfx.loop)
        if self._switching is not None and not self._switching.on:
            self._switching.skip_to_its_end()
            # Its device may send them again before the next frame of this light.
            for device in self._devices:
                device.turn_pixels_black_of(self.id)

    def _brightness(self) -> float:
        """From 0 for a light that is off to 1 for one that is on."""
        return float(self.runs) if self._switching is None else self._switching.level

    def _begin_switching(
        self, level: float, *, on: bool, when_over: Callable[[], object] | None = None
    ) -> None:
        """Get brighter or darker, from level. The caller holds self.lock."""
        self._end_switching()
        seconds = self._config.transition_time
        fps = self.refresh_rate or 1  # none without a device, but nothing draws then
        self._switching = switching = Switching(
            level, seconds, on=on, first_step_s=1 / fps, when_over=when_over
        )
        if not on:
            switching.timer = self._ledfx.loop.call_later(
                level * seconds + LAST_FRAME_WITHIN_S,
                self._switching_is_over,
                switching,
            )

    def _switching_is_over(self, switching: Switching) -> None:
        """Its last frame is sent, or none comes any more."""
        if switching is not self._switching:
            return  # it was switched again
        if switching.when_over is None:
            self._end_switching()
        else:
            switching.when_over()

    def _end_switching(self) -> None:
        switching, self._switching = self._switching, None
        if switching is not None and switching.timer is not None:
            switching.timer.cancel()

    @property
    def shows_pad_only(self) -> bool:
        """Whether it runs without an effect, for the color of its venue's pad."""
        return self._shows_pad_only

    def show_pad(self) -> None:
        """Show the color override as it is, on a light that doesn't run.

        A primitive: only the VirtualManager calls it, when nothing else has the
        pixels."""
        assert_loop_thread(self._ledfx.loop)
        self._refuse_once_retired()
        with self.lock:
            # A gradient effect that is gone took the color itself: no frame was
            # made of it.
            self._apply_color_override_to_effect()
            self._shows_pad_only = True
        self._take_pixels()
        self._start_frames()

    def take_pad_off(self) -> None:
        """Go dark, if it runs for a pad only. A primitive: only the VirtualManager
        calls it."""
        assert_loop_thread(self._ledfx.loop)
        if not self._shows_pad_only:
            return
        try:
            with self.lock:
                try:
                    # Now, as a device sends nothing for a virtual that has stopped.
                    self._send_black()
                finally:
                    self._shows_pad_only = False
        finally:
            self._stop_frames()

    def show_draft(self, draft: "BuiltEffect") -> None:
        """Show draft in place of the effect and of the draft it shows. The effect
        stays where it is, undrawn, and goes on when the draft is taken off. A
        virtual without one, or that is paused, runs for the draft.

        A primitive: only the VirtualManager calls it. Raises as set_effect."""
        assert_loop_thread(self._ledfx.loop)
        self._refuse_once_retired()
        if not self._devices:
            raise BadValue(_NO_SEGMENTS)
        ran = self.runs
        with self._between_frames():
            # Its last frame would be drawn when the draft is gone.
            self._cut_transition()
            self._end_switching()
            draft.activate(self)
            before, self._draft = self._draft, draft
            self._shows_pad_only = False
            if before is not None:
                before._deactivate()
        if not ran:
            self._take_pixels()
            self._start_frames()

    def take_draft_off(self) -> None:
        """Show the effect again, or go dark if the virtual ran for the draft
        only. A primitive: only the VirtualManager calls it."""
        assert_loop_thread(self._ledfx.loop)
        draft = self._draft
        if draft is None:
            return
        try:
            with self.lock:
                try:
                    if not self._active:
                        # Now, as a device sends nothing for a virtual that has
                        # stopped.
                        self._send_black()
                finally:
                    self._draft = None
                    draft._deactivate()
        finally:
            if not self._active:
                self._stop_frames()

    def draw_frame(self) -> float | None:
        """Draw one frame and send it: Drawn.draw, on the drawing thread
        (ledfx/drawing.py). Returns the seconds until the next frame is due,
        or None once the virtual no longer runs.

        Never waits for self.lock: while the loop holds it (a new effect, new
        segments), the frame is tried again LOCK_RETRY_S later."""
        if not self.runs:
            return None
        switching = self._switching
        if switching is not None and switching.is_drawn and not switching.on:
            # Dark: the loop stops it, and need not wait for one more frame.
            return self._between_two_frames()
        start_time = time.perf_counter()
        lock = self.lock
        if not lock.acquire(blocking=False):
            return NothingDrawn(LOCK_RETRY_S)
        frame_at = max(min(start_time, self._frame_due), start_time - MADE_UP_AT_MOST_S)
        self.frame_at = frame_at
        has_failed = has_left_out = False
        try:
            switching = self._switching
            if switching is not None:
                switching.take_step(start_time)
            if self._has_something_to_draw():
                self._take_up_followed_color()
                frame = self.assemble_frame()
                if self.lock is not lock:
                    return None  # it hung, and was left behind
                has_left_out = self._has_left_out_a_frame()
                wash = None if self._paused else self._dmx_wash
                if frame is not None and not self._paused:
                    # DMX wash takeover (fixture mode) wins over everything:
                    # replace the frame with a solid color × dimmer.
                    if wash is not None:
                        frame = np.tile(wash, (len(frame), 1))
                    # Nothing tints a draft: people see the colors they build. Nor
                    # a frame that is the pad's color itself.
                    elif self._shows_pad_only or (
                        self._draft is not None and not self._draft.is_dark
                    ):
                        pass
                    # Apply color override as a gel/tint keeping the effect's animation.
                    elif self._color_override_lut is not None:
                        # Gradient override: map each pixel's hue to the gradient LUT,
                        # preserving the effect's per-pixel brightness (animation).
                        frame = _apply_gradient_override(
                            frame,
                            self._color_override_lut,
                            self._GRADIENT_LUT_SIZE,
                        )
                    elif self._color_override_frame is not None:
                        # Solid color override: tint by per-pixel luminance so the
                        # effect's brightness pattern (beats, pulses) is preserved.
                        luminance = np.max(frame, axis=1, keepdims=True) / 255.0
                        frame = self._color_override_frame * luminance
                # Only now, as it is: a Blender may read it on another thread.
                self._assembled = (frame, self._dimmed_by if wash is None else 1)
                if frame is not None and not self._paused:
                    if not self._config.preview_only:
                        self.flush()

                    self._fire_update_event()
                self._frame_worked()
            if (
                switching is not None
                and not switching.is_drawn
                and switching.progress(start_time) == 1
            ):
                switching.is_drawn = True
                call_on_loop(self._ledfx.loop, self._switching_is_over, switching)
        except Exception:  # noqa: BLE001 - logged by _frame_failed
            # A failing frame must not freeze the light: logged, and after a
            # few the light goes dark until a frame works again.
            has_failed = True
            if self.lock is lock:
                self._frame_failed(start_time)
        finally:
            lock.release()
            if self.lock is not lock:
                call_on_loop(self._ledfx.loop, self._left_frame_ended, lock)

        # The least pause is 1 ms.
        now = time.perf_counter()
        due_in = max(0.001, frame_at + self._between_two_frames() - now)
        self._frame_due = now + due_in
        if has_failed:
            return NothingDrawn(due_in)
        return LeftOut(due_in) if has_left_out else due_in

    def _has_left_out_a_frame(self) -> bool:
        """Whether the frame just now only shows the one before again. The caller holds
        self.lock."""
        draft, effect = self._draft, self._active_effect
        if draft is not None and draft.is_active and not draft.is_dark:
            effect = draft
        # One that fades out was drawn in any case.
        is_alone = self.leaving_effect is None
        return is_alone and effect is not None and effect.left_out_a_frame

    @property
    def sends_frames(self) -> bool:
        """Whether its frames go to its devices, and not only to the previews."""
        return not self._paused and not self._config.preview_only

    def _between_two_frames(self) -> float:
        """In seconds. Without a device it has no rate, and nothing draws."""
        return 1 / (self.refresh_rate or FRAME_RATES[-1])

    def _has_something_to_draw(self) -> bool:
        """Whether a frame can be drawn now. The caller holds self.lock."""
        if self._draft is not None and self._draft.is_active:
            return True
        if self._shows_pad_only:
            return True
        effect = self._active_effect
        return bool(effect and effect.is_active and hasattr(effect, "pixels"))

    def _frame_failed(self, start_time: float) -> None:
        """A frame raised. Logged at most every 5 s. From
        FAILED_FRAMES_BEFORE_DARK in a row on, each sends black: some lights
        go back to a picture of their own when no frame comes. The caller
        holds self.lock."""
        if start_time - self._last_render_error >= 5:
            self._last_render_error = start_time
            _LOGGER.exception("Virtual %s: frame render failed", self.log_name)
        self._failed_frames += 1
        if self._failed_frames < FAILED_FRAMES_BEFORE_DARK:
            return
        if self._failed_frames == FAILED_FRAMES_BEFORE_DARK:
            _LOGGER.warning(
                "Virtual %s: its effect failed %d frames in a row; the light is "
                "dark until a frame works again",
                self.log_name,
                FAILED_FRAMES_BEFORE_DARK,
            )
        if self._paused:
            return
        try:
            black = np.zeros((self.effective_pixel_count, 3))
            if not self._config.preview_only:
                self.flush(black)
            self._fire_update_event(black)
        except Exception:
            _LOGGER.debug(
                "Virtual %s: could not send black", self.log_name, exc_info=True
            )

    def _frame_worked(self) -> None:
        """A frame went through: a light that was dark for failing frames
        says it draws again. The caller holds self.lock."""
        if self._failed_frames >= FAILED_FRAMES_BEFORE_DARK:
            _LOGGER.warning("Virtual %s: its effect draws again", self.log_name)
        self._failed_frames = 0

    def _next_pixels(self) -> NDArray[np.floating] | None:
        """A draft that can't be drawn gives way to the effect in the same frame."""
        draft = self._draft
        if draft is not None and draft.is_active:
            draft._render()
            if not draft.is_dark or self._active_effect is None:
                return draft.get_pixels()
        if self._shows_pad_only:
            pad = self._color_override_frame
            return None if pad is None else pad.copy()  # the caller writes to it
        effect = self._active_effect
        if effect is None:
            return None
        effect._render()
        if self._active_effect is not effect:
            return None  # it hung, and another one took its place
        return effect.get_pixels()

    def _draw_effect(self) -> NDArray[np.floating] | None:
        """The next pixels of the draft or the active effect, which the frame
        starts from, and how long they took. The caller holds self.lock."""
        began = time.perf_counter()
        pixels = self._next_pixels()
        if pixels is None:
            return None
        frames = self._frames
        standing = ON_TIME if frames is None else self._ledfx.drawing.standing(frames)
        self._ledfx.frame_timer.drew(
            self.id,
            began,
            target_fps=self.refresh_rate,
            sends_frames=self.sends_frames,
            standing=standing,
        )
        return pixels

    def _draw_leaving(
        self, leaving: Effect | DummyEffect
    ) -> NDArray[np.floating] | None:
        """The next pixels of the effect that leaves. None if it fails: that must not
        keep the light from the effect that comes. The caller holds self.lock."""
        try:
            leaving._render()
            # Once it hung and is gone, nobody asks it for more.
            return leaving.get_pixels() if self.leaving_effect is leaving else None
        except Exception:
            if self.leaving_effect is leaving:
                _LOGGER.exception(
                    "Virtual %s: the effect that leaves failed; the new one shows at "
                    "once",
                    self.log_name,
                )
            return None

    def _transition_is_drawn(self, transition: Transition) -> None:
        """No more frames of transition. This is the drawing thread: the loop stops
        the effect that faded out, and takes it out of its registry."""
        transition.is_drawn = True
        call_on_loop(self._ledfx.loop, self._transition_is_over, transition)

    def assemble_frame(self):
        """
        Assembles the frame to be flushed.
        """
        frame = self._draw_effect()
        if frame is not None:
            np.clip(frame, 0, 255, out=frame)

            if self._config.center_offset:
                frame = np.roll(frame, self._config.center_offset, axis=0)

            # This part handles blending two effects together
            transition = self._transition
            leaving = None if transition is None else transition.leaving
            transition_frame = None
            if (
                transition is not None
                and not transition.is_drawn
                and leaving is not None
                and leaving.is_active
                and hasattr(leaving, "pixels")
            ):
                transition_frame = self._draw_leaving(leaving)
                if transition.leaving is not leaving:
                    return None  # it hung, and is gone
                if transition_frame is None:
                    self._transition_is_drawn(transition)
            if transition is not None and transition_frame is not None:
                np.clip(transition_frame, 0, 255, out=transition_frame)

                if self._config.center_offset:
                    transition_frame = np.roll(
                        transition_frame,
                        self._config.center_offset,
                        axis=0,
                    )

                # 0 = previous effect and 1 = next effect
                weight = transition.progress(time.perf_counter())

                # the effective pixel count can change without _reactivate_effect,
                # so rebuild the masks when they no longer fit the frame
                if self.transitions.pixel_count != len(frame):
                    self.transitions = Transitions(len(frame))

                # we will pre validate the transition, which will generate a sentry report if it fails and return False
                if self.transitions.pre_validate(frame, transition_frame):
                    # only call the transition effect if it will not crash
                    mix = self.transitions[self._config.transition_mode]
                    mix(self.transitions, frame, transition_frame, weight)
                if weight == 1:
                    self._transition_is_drawn(transition)

            if self._config.max_brightness != 1:
                np.multiply(frame, self._config.max_brightness, frame)
            main_brightness = self._ledfx.config.global_brightness
            if main_brightness != 1:
                np.multiply(frame, main_brightness, frame)
            self._dimmed_by = main_brightness
        return frame

    @property
    def assembled_frame(self) -> NDArray[np.floating] | None:
        """The last frame that was drawn. No such attribute before the first."""
        return self._assembled[0]

    @assembled_frame.setter
    def assembled_frame(self, frame: NDArray[np.floating] | None) -> None:
        self._assembled = (frame, 1)

    @property
    def is_recolored(self) -> bool:
        """Whether a pad's color or a DMX wash lies over what the effect draws. Safe
        from any thread."""
        return (
            self._dmx_wash is not None
            or self._color_override_lut is not None
            or self._color_override_frame is not None
        )

    @property
    def undimmed_frame(self) -> NDArray[np.floating] | None:
        """assembled_frame as it is before the main brightness, for another light that
        shows it: that dims it itself. None before the first frame. Safe from any
        thread."""
        frame, brightness = getattr(self, "_assembled", (None, 1))
        if frame is None or brightness in (0, 1):
            return frame
        # Rounded, or 200 * 0.3 / 0.3 is a little below 200, so 199 as a whole number.
        # No more than 255: a flash comes into the frame after the main brightness.
        return np.minimum(np.round(frame / brightness, 6), 255)

    def retire(self) -> None:
        """LedFx is stopping: refuse every effect and activation from now on.

        The loop still runs for seconds after the lights have gone dark. An
        effect started then would light them again."""
        assert_loop_thread(self._ledfx.loop)
        self._retired = True

    def _refuse_once_retired(self) -> None:
        if self._retired:
            stopping = Message("ledfx_is_stopping", "LedFx is stopping.")
            raise _CannotRun(self, stopping, "LedFx is stopping")

    def activate(self):
        assert_loop_thread(self._ledfx.loop)
        self._refuse_once_retired()
        if not self._devices:
            _LOGGER.warning(
                "Virtual %s: cannot activate, no configured device segments",
                self.log_name,
            )
            raise _CannotRun(self, _NO_SEGMENTS, _NO_SEGMENTS_OF_V1)
        if not self._active_effect:
            _LOGGER.warning(
                "Virtual %s: cannot activate, no configured effect", self.log_name
            )
            raise _CannotRun(
                self,
                Message(
                    "light_without_stored_effect",
                    "This light has no effect to run.",
                ),
                "Cannot activate, no configured effect",
            )

        if not self._active:
            ran = self.runs
            self._active = True
            self._shows_pad_only = False
            if self.fades_out:
                self._end_switching()
            if not ran:
                self._take_pixels()
        self._start_frames()
        self._ledfx.events.fire_event(VirtualPauseEvent(self.id, not self._active))

    def _take_pixels(self) -> None:
        try:
            self.activate_segments(self._segments)
        except ValueError as e:
            _LOGGER.error("%s", e)

    def _start_frames(self) -> None:
        """Drawn on the drawing thread from now on. A frame from before that
        still hangs is drawn to its end first."""
        if self._frames is None:
            self._frames = Drawn(
                f"Virtual {self.log_name}", self.draw_frame, light_id=self.id
            )
        self._ledfx.drawing.add(self._frames)

    def deactivate(self, *, frame_hangs: bool = False) -> None:
        """Draw no more frames until the next activate. frame_hangs: one is
        known to hang, so don't wait for it (again)."""
        assert_loop_thread(self._ledfx.loop)
        self._active = False
        if self._draft is None:
            self._stop_frames(frame_hangs=frame_hangs)
        self._end_switching()  # after its last frame, which would be bright
        self._ledfx.events.fire_event(VirtualPauseEvent(self.id, not self._active))

    def _stop_frames(self, *, frame_hangs: bool = False) -> None:
        """Draw no more, and give the pixels back. Waits for a frame that is
        drawn at this moment, not for the time between two frames."""
        if not frame_hangs and self._frames is not None:
            if self._ledfx.drawing.remove(self._frames, FRAME_STOP_SECONDS):
                # They name the light too: with both, a removed one would stay, with its
                # effect, until Python looks for such circles.
                self._frames = None
            else:
                self._log_frame_hangs()
        self.deactivate_segments()

    def _log_frame_hangs(self) -> None:
        _LOGGER.warning(
            "Virtual %s: its frame did not end within %.1f s; going on without it",
            self.log_name,
            FRAME_STOP_SECONDS,
        )

    def flush(self, pixels=None):
        """
        Flushes the provided data to the devices.
        """
        if pixels is None:
            pixels = self.assembled_frame
        if pixels is None:  # no frame yet
            return

        self._advance_oneshots()

        if self._config.mapping == "span":
            # In span mode we can calculate the final pixels once for all segments
            pixels = self._effective_to_physical_pixels(pixels)

        debug_track = (
            self._active_effect
            and self._active_effect.logsec
            and self._active_effect.logsec.diag
        )

        if debug_track:
            flush_start = time.perf_counter()

        if (
            self._config.mapping == "span"
            and self._device_remap
            and not self._calibration
        ):
            self._flush_at_once(pixels)
        else:
            self._flush_by_segment(pixels)

        if debug_track:
            flush_time = time.perf_counter() - flush_start
            self._debug_flush_total += flush_time
            self._debug_flush_frames += 1

            current_time = time.perf_counter()
            if current_time - self._debug_last_report >= 1.0:
                avg_flush_ms = (
                    self._debug_flush_total / self._debug_flush_frames * 1000.0
                )
                Teleplot.send(f"flush_{self.id}:{avg_flush_ms}")
                self._debug_last_report = current_time
                self._debug_flush_total = 0.0
                self._debug_flush_frames = 0

    def _flush_by_segment(self, pixels):
        """
        Flush segment by segment.
        Handles calibration, span mode, and copy mode.
        """
        for device_id, segments in self._segments_by_device.items():
            data = []
            device = self._ledfx.devices.get(device_id)
            if device is not None and device.is_active():
                if self._calibration:
                    # Reset color sequence for each device to maintain consistency
                    self._calibration_cache.reset_color_sequence()
                    self.render_calibration(data, device, segments, device_id)
                elif self._config.mapping == "span":
                    for (
                        start,
                        stop,
                        step,
                        device_start,
                        device_end,
                    ) in segments:
                        seg = pixels[start:stop:step]
                        # Where we override segment
                        for oneshot in self._oneshots:
                            oneshot.apply(seg, start, stop)
                        data.append((self._dimmed(seg), device_start, device_end))
                elif self._config.mapping == "copy":
                    for (
                        start,
                        stop,
                        step,
                        device_start,
                        device_end,
                    ) in segments:
                        target_physical_len = device_end - device_start + 1
                        target_effect_len = self._get_effective_pixel_count(
                            target_physical_len
                        )
                        # In copy mode, we need to scale the effect and afterwards expand the
                        # pixel groups separately for every segment, because pre-calculating once
                        # and scaling would lead to incorrect pixel group lengths.
                        seg = interpolate_pixels(pixels, target_effect_len)[::step]
                        seg = self._effective_to_physical_pixels(
                            seg, target_physical_len
                        )
                        for oneshot in self._oneshots:
                            oneshot.apply(seg, start, stop)
                        data.append((self._dimmed(seg), device_start, device_end))
                self._send_to_device(device, data)

    def _flush_at_once(self, pixels: NDArray[np.floating]) -> None:
        """
        Flush all pixels of a device at once, through the precompiled device
        remap: the same pixels as _flush_by_segment, quicker with many short
        segments (span mode only).
        """
        for device_id, remap in self._device_remap.items():
            device = self._ledfx.devices.get(device_id)
            if device is not None and device.is_active():
                # Use precompiled indices for fast pixel mapping
                src_indices = remap["src"]
                dst_indices = remap["dst"]

                if len(src_indices) > 0:
                    # Extract pixels using fancy indexing
                    seg = pixels[src_indices]

                    # Apply oneshots to the entire device pixel set
                    # Virtual range spans from min to max of src_indices
                    for oneshot in self._oneshots:
                        virtual_start = int(src_indices.min())
                        virtual_end = int(src_indices.max())
                        oneshot.apply(seg, virtual_start, virtual_end)
                    if self._oneshots:
                        # Segment by segment, a one-shot draws into the frame
                        # itself, which the preview shows afterwards.
                        pixels[src_indices] = seg

                    # Use new scatter mode: send pixels with dst indices
                    data = [(self._dimmed(seg), dst_indices)]

                    self._send_to_device(device, data)

    def _dimmed(self, pixels: NDArray[np.float64]) -> NDArray[np.float64]:
        """What of pixels goes to the LEDs while the light is switched on or off."""
        switching = self._switching  # once: the loop may end it meanwhile
        return pixels if switching is None else pixels * switching.level

    def _send_to_device(self, device: Device, data: Sequence[SegmentPixels]) -> None:
        """Hand this virtual's segments to the device. When the device sends
        its frame (this is its priority virtual), publish that frame: the
        device preview and DeviceUpdateEvent, on the drawing thread."""
        sent_frame = device.update_pixels(
            self.id, data, copy_sent_frame=self._device_frames.wanted(device.id)
        )
        if sent_frame is not None:
            self._device_frames.publish(device.id, sent_frame)

    def render_calibration(self, data, device, segments, device_id):
        """
        Renders the calibration data to the virtual output
        """

        # set data to black for full length of led strip allow other segments to overwrite
        data.append(
            (
                self._calibration_cache.black_color,
                0,
                device.pixel_count - 1,
            )
        )

        # Collect all segment data for batch processing
        batch_data = []
        device_positions = []
        for _, _, step, device_start, device_end in segments:
            color = self._calibration_cache.get_next_color()
            segment_length = device_end - device_start + 1
            batch_data.append((color, segment_length, step))
            device_positions.append((device_start, device_end))

        # Generate all patterns with one shared timer call
        patterns = self._calibration_cache.get_pattern_batch(batch_data)

        # Append patterns to data
        for pattern, (device_start, device_end) in zip(patterns, device_positions):
            data.append((self._dimmed(pattern), device_start, device_end))

        # render the highlight
        if self._hl_state and device_id == self._hl_device:
            color = self._calibration_cache.white_color
            hl_length = self._hl_end - self._hl_start + 1

            pattern = self._calibration_cache.get_pattern(
                color,
                hl_length,
                self._hl_step,
            )

            data.append((self._dimmed(pattern), self._hl_start, self._hl_end))

    def add_oneshot(self, oneshot: Oneshot) -> bool:
        """Start a one-shot. False if the virtual is not active, or already
        runs MAX_ONESHOTS_PER_VIRTUAL of them."""
        assert_loop_thread(self._ledfx.loop)
        if not self._active:
            return False

        oneshot.pixel_count = self.pixel_count
        oneshot.init()
        with self.lock:
            # Without frames (paused, preview only) nothing else drops the
            # flashes that have ended.
            self._advance_oneshots()
            if len(self._oneshots) >= MAX_ONESHOTS_PER_VIRTUAL:
                return False
            self._oneshots.append(oneshot)
        return True

    def _advance_oneshots(self) -> None:
        """Bring each one-shot to now and drop those that have ended: their
        envelope elapsed, or they were cleared. Call with self.lock held."""
        oneshot_index = 0
        while oneshot_index < len(self._oneshots):
            oneshot = self._oneshots[oneshot_index]
            oneshot.update()
            if not oneshot.active:
                self._oneshots.remove(oneshot)
            else:
                oneshot_index += 1

    @property
    def name(self):
        return self._config.name

    @property
    def log_name(self) -> str:
        """The virtual as the log shows it."""
        return name_and_id(self.name, self.id)

    @property
    def active(self):
        return self._active

    @property
    def streaming(self):
        return self._streaming

    @streaming.setter
    def streaming(self, streaming: bool) -> None:
        """Whether another virtual streams to this virtual's device. The
        VirtualManager decides it (check_and_deactivate_devices)."""
        assert_loop_thread(self._ledfx.loop)
        self._streaming = streaming

    @active.setter
    def active(self, active):
        assert_loop_thread(self._ledfx.loop)
        active = bool(active)
        if active and not self._active:
            self.activate()
        if not active and (self._active or self.fades_out):
            self.deactivate()
        self._active = active
        if active:
            self.off_because = None

    @property
    def id(self) -> VirtualId:
        """Returns the id for the virtual"""
        return self._id

    @property
    def segments(self):
        return self._segments

    @property
    def oneshots(self):
        return self._oneshots

    @cached_property
    def _segments_by_device(self):
        """
        List to help split effect output to the correct pixels of each device
        """
        data_start = 0
        segments_by_device = {}
        for device_id, device_start, device_end, inverse in self._segments:
            segment_width = device_end - device_start + 1

            # Skip gaps - they are placeholders for empty space
            # But still advance data_start to consume those pixels from the virtual's buffer
            if is_gap(device_id):
                data_start += segment_width
                continue

            if not inverse:
                start = data_start
                stop = data_start + segment_width
                step = 1
            else:
                start = data_start + segment_width - 1
                stop = None if data_start == 0 else data_start - 1
                step = -1
            segment_info = (
                start,
                stop,
                step,
                device_start,
                device_end,
            )
            if device_id in segments_by_device:
                segments_by_device[device_id].append(segment_info)
            else:
                segments_by_device[device_id] = [segment_info]
            data_start += segment_width
        return segments_by_device

    @cached_property
    def _devices(self):
        """
        Return an iterable of the device object of each segment of the virtual
        """
        return [
            self._ledfx.devices.get(device_id)
            for device_id in {segment[0] for segment in self._segments}
            if not is_gap(device_id) and self._ledfx.devices.get(device_id) is not None
        ]

    @cached_property
    def refresh_rate(self):
        """The frames a second that are drawn: as many as its slowest device takes, or
        fewer (ledfx/beat.py)."""
        if not self._devices:
            return False
        return frames_drawn(min(device.max_refresh_rate for device in self._devices))

    @property
    def led_count(self) -> int:
        """How many device pixels its segments hold, without the gaps; a
        pixel that two segments share counts once. pixel_count is what the
        effect draws. A segment on a missing device counts, as in
        pixel_count, so the count doesn't change when the device comes back."""
        ranges_by_device: dict[str, list[tuple[int, int]]] = {}
        for device_id, start, end, _invert in self._segments:
            if not is_gap(device_id):
                ranges_by_device.setdefault(device_id, []).append((start, end))
        count = 0
        for ranges in ranges_by_device.values():
            counted_up_to = -1
            for start, end in sorted(ranges):
                if end > counted_up_to:
                    count += end - max(start, counted_up_to + 1) + 1
                    counted_up_to = end
        return count

    @cached_property
    def pixel_count(self):
        if self._config.mapping == "span":
            total = 0
            for device_id, start_pixel, end_pixel, invert in self._segments:
                # Include ALL pixels, even those of gaps
                # Gap pixels are rendered but not displayed - they create empty space in the layout
                total += end_pixel - start_pixel + 1
            return total
        elif self._config.mapping == "copy":
            if self._segments:
                # For copy mode, use the maximum segment size (including gaps)
                all_segments = [
                    (end_pixel - start_pixel + 1)
                    for device_id, start_pixel, end_pixel, _ in self._segments
                ]
                return max(all_segments) if all_segments else 0
            else:
                return 0

    def update_effect_config(self, effect):
        """
        Update the effect configuration of a virtual
        Handle both an active effect and the effects history

        Args:
            effect (Effect): The effect object containing the updated configuration.

        Returns:
            None
        """
        assert_loop_thread(self._ledfx.loop)
        # Store as both the active effect to protect existing code, and one of effects
        entry = self.entry
        if entry is not None:
            before = entry.effect
            if before is None or before.type != effect.type:
                before = entry.effects.get(effect.type)
            entry.effect = self._to_store(effect, before)
            entry.effects[effect.type] = self._to_store(effect, before)
            entry.last_effect = effect.type
            effect.runs_unstored = False
            self._ledfx.config_store.request_save()

    def remember_settings(self, effect: Effect) -> None:
        """Store effect's settings as those its type starts with on this
        virtual when none are given. The virtual's stored effect stays."""
        assert_loop_thread(self._ledfx.loop)
        entry = self.entry
        if entry is not None:
            before = entry.effects.get(effect.type)
            entry.effects[effect.type] = self._to_store(effect, before)

    def _to_store(self, effect: Effect, before: EffectEntry | None) -> EffectEntry:
        """effect, for the place where before is stored. A part in that which LedFx
        can't run now, such as one whose effect it doesn't know, stays unless somebody
        has said what is to be there: its settings are nowhere else."""
        stored = effect.to_store()
        usable = self._ledfx.effects.is_usable_part
        for name, part in ({} if before is None else before.parts).items():
            said = name in stored.parts or name in effect.chosen_places
            if not said and not usable(effect.type, name, part):
                stored.parts[name] = part.model_copy(deep=True)
        return stored

    def get_effects_config(self, effect_type):
        """
        Search the virtuals effects config backing store and return its config if found

        Args:
            effect_type: String name for effect to recover

        Returns:
            effect config or empty dict {}
        """
        entry = self.entry
        if entry is None or effect_type not in entry.effects:
            return {}
        return entry.effects[effect_type].config

    def last_parts(self, effect_type: str) -> Mapping[str, EffectPart]:
        """The parts that an effect of this type had here last."""
        entry = self.entry
        if entry is None or effect_type not in entry.effects:
            return {}
        return entry.effects[effect_type].parts

    @property
    def entry(self) -> VirtualEntry | None:
        """This virtual's persisted entry (looked up by id; never cached)."""
        return self._ledfx.config_store.virtual_entry(self.id)

    @property
    def config(self) -> VirtualConfig:
        """The virtual's settings (frozen: change them with VirtualManager.set_config)."""
        return self._config

    def _sync_entry(self) -> None:
        """Keep the saved entry on the same config instance as the virtual."""
        entry = self.entry
        if entry is not None:
            entry.config = self._config

    def replace_config(self, new: VirtualConfig) -> None:
        """Make new the config, as it is (no repair), and apply what changed."""
        assert_loop_thread(self._ledfx.loop)
        # The drawing thread draws each frame under this lock: it sees all of the
        # change or none of it. A frame halfway would work out the sizes again,
        # and keep them, from a config that is only half applied.
        with self.lock:
            old = self._config
            self._config = new
            self._sync_entry()
            reactivate_effect = False
            mapping_changed = new.mapping != old.mapping
            if mapping_changed or new.grouping != old.grouping:
                self.invalidate_cached_props()
                reactivate_effect = True

            if (new.frequency_min, new.frequency_max) != (
                old.frequency_min,
                old.frequency_max,
            ):
                self.frequency_range = FrequencyRange(
                    new.frequency_min, new.frequency_max
                )
                # Clear cached effect properties so the changes take effect
                for effect in (*self.shown_effects(), self._draft):
                    if effect is not None and hasattr(
                        effect, "frequency_range_changed"
                    ):
                        effect.frequency_range_changed()

            # if a virtual level config change impacts a 2d effect layout, then trigger an init
            if new.rows != old.rows or new.rotate != old.rotate:
                for effect in (*self.shown_effects(), self._draft):
                    if effect is not None and hasattr(effect, "set_init"):
                        effect.set_init()

            if mapping_changed:
                self._compile_device_remap()

            self._ledfx.events.fire_event(
                VirtualConfigUpdateEvent(self.id, self._config)
            )

            if reactivate_effect:
                self._reactivate_effect()

    def take_transition(self, transition_mode: str, transition_time: float) -> None:
        """Run this transition, at runtime and in the stored entry; nothing
        else in the config changes. The VirtualManager shares one virtual's
        transition this way (global_transitions), and puts one back."""
        assert_loop_thread(self._ledfx.loop)
        old = self._config
        self._config = replace_model(
            old,
            transition_mode=transition_mode,
            transition_time=transition_time,
        )
        self._sync_entry()
        if self._config != old:
            self._ledfx.events.fire_event(
                ResourceChangedEvent(Resource.VIRTUAL, self.id)
            )

    @cached_property
    def effective_pixel_count(self):
        """The number of pixels to calculate by effects.

        Can be less than the number of physical pixels (:attr:`~pixel_count`) when
        pixel grouping (:attr:`~group_size`) is activated.
        """
        return self._get_effective_pixel_count(self.pixel_count)

    @cached_property
    def group_size(self):
        """The number of physical pixels to group into virtual effect pixels."""
        grouping = self._config.grouping

        if grouping is None or grouping < 1:
            return 1

        return grouping

    def _get_effective_pixel_count(self, physical_pixel_count):
        """Calculates the number of effective pixels for a given number of physical pixels, considering pixel grouping."""
        return int(np.ceil(physical_pixel_count / self.group_size))

    def _effective_to_physical_pixels(self, effective_pixels, pixel_count=None):
        """Projects an array of effective pixels into an array of pixels for physical rendering, considering pixel grouping."""
        if self.group_size <= 1:
            return effective_pixels

        if not pixel_count:
            pixel_count = self.pixel_count

        effective_pixels = np.repeat(effective_pixels, self.group_size, axis=0)[
            :pixel_count, :
        ]

        return effective_pixels

    @property
    def rows(self) -> int:
        """
        Property that returns the number of rows from the configuration.
        Returns:
            int: The number of rows specified in the configuration.
        """
        return self._config.rows

    @property
    def shape(self) -> MatrixShape:
        """What its effects draw on. The rows are never more than the pixels: a light can
        lose LEDs, or have groups that are longer than a row."""
        rows = max(1, min(self._config.rows, self.effective_pixel_count))
        return MatrixShape(rows, columns=max(1, self.effective_pixel_count // rows))


class _ShrinkingVirtual:
    """A virtual that keeps its segments on the devices that stay, when a
    device is removed (see VirtualManager.remove_device)."""

    def __init__(self, virtual: Virtual, kept_segments: list[list[object]]) -> None:
        self.virtual = virtual
        self.segments_before: list[list[object]] = list(virtual.segments)
        self.kept_segments = kept_segments

    def shrink(self) -> None:
        """Keep only the kept segments, through the normal segment path: it
        remaps the pixels, restarts the effect at the new size and stores
        the segments. Raises ValueError, unchanged, if they are refused."""
        self.virtual.update_segments(self.kept_segments)

    def put_segments_back(self, gone_device_ids: Collection[str]) -> None:
        """Undo shrink(): the segments it had before, the same way, but none on
        a device that is gone by now."""
        self.virtual.update_segments(
            [
                segment
                for segment in self.segments_before
                if segment[0] not in gone_device_ids
            ]
        )


@dataclass(frozen=True)
class VirtualReferences:
    """What names virtuals, or the devices that go with them, and so changes when
    they are deleted (see VirtualManager.references_to)."""

    scene_ids: list[str]
    venue_ids: list[str]
    virtual_ids: list[str]  # others, with an effect setting that names one
    now_playing: list[NowPlayingPart]
    # The ids of the DMX mappings on them, by the integration's id. These stay
    # as they are.
    dmx_mappings: dict[str, list[str]]
    integration_ids: list[str]  # those that use one of the devices
    # The ids of what buttons and faders do with them. These stay too.
    control_mapping_ids: list[str]


class Removal:
    """What removing a device or a virtual takes with it, worked out before
    anything changes (see VirtualManager.remove_device and remove)."""

    def __init__(self, *device_ids: DeviceId) -> None:
        self.device_ids: list[DeviceId] = list(device_ids)
        self.virtuals_to_remove: list[Virtual] = []
        self.virtuals_to_shrink: list[_ShrinkingVirtual] = []

    def kept_segments(self, virtual: Virtual) -> list[list[object]]:
        """The virtual's segments on devices that stay."""
        return [
            segment for segment in virtual.segments if segment[0] not in self.device_ids
        ]

    def uses_a_removed_device(self, virtual: Virtual) -> bool:
        return any(segment[0] in self.device_ids for segment in virtual.segments)

    def must_remove(self, virtual: Virtual) -> bool:
        """A removed device's own virtual, and a virtual it leaves with no
        segments, go."""
        if virtual.is_device in self.device_ids:
            return True
        return self.uses_a_removed_device(virtual) and self.kept_segments(virtual) == []

    def own_virtuals(self, device_id: DeviceId) -> list[Virtual]:
        """The virtuals to remove that are the device's own."""
        return [
            virtual
            for virtual in self.virtuals_to_remove
            if virtual.is_device == device_id
        ]

    def other_virtuals(self) -> list[Virtual]:
        """The virtuals to remove that are no removed device's own."""
        return [
            virtual
            for virtual in self.virtuals_to_remove
            if virtual.is_device not in self.device_ids
        ]

    def shrinking_virtual_ids(self) -> list[str]:
        return [
            virtual_to_shrink.virtual.id
            for virtual_to_shrink in self.virtuals_to_shrink
        ]


@dataclass(frozen=True)
class _TransitionSnapshot:
    """A virtual's own transition before a change that global_transitions
    may share another to (see VirtualManager._share_transition). Only these two
    fields are kept: the share overwrites nothing else."""

    virtual: Virtual
    transition_mode: str
    transition_time: float


class VirtualManager:
    """The core's virtuals, their stored entries and the effects they run.
    The core creates one and owns it as core.virtuals."""

    PACKAGE_NAME = "ledfx.virtuals"

    def __init__(self, ledfx, device_frames: DeviceFrames):
        self._ledfx = ledfx
        # Handed to every virtual this creates.
        self._device_frames = device_frames
        self._virtuals = {}
        self._paused = False
        # Runs while a pause keeps the lights black.
        self._frames_while_paused = Repeater(ledfx.loop, self._repeat_frames)
        # Set at shutdown: no virtual may run an effect again (Virtual.retire).
        self._retired = False
        # Set while pixels change hands (turning_devices_off_afterwards).
        self._keeps_devices_on = False
        self._holds_pads_back = False
        # What the log said last: whether each virtual is active, and whether another
        # one streams to its device; and the devices in use.
        self._logged_as: dict[VirtualId, tuple[bool, bool]] = {}
        self._devices_logged_in_use: set[DeviceId] = set()
        # The virtuals switched off for others, for each noting_switched_off.
        self._noting: list[list[Virtual]] = []
        # Whom to tell when the draft on a light has to leave it.
        self._on_draft_lost: dict[VirtualId, Callable[[LightLost], None]] = {}
        self._ledfx.events.add_listener(self._on_shutdown, Event.LEDFX_SHUTDOWN)
        self._ledfx.events.add_listener(
            self._on_device_geometry_changed, Event.DEVICE_GEOMETRY_CHANGED
        )
        self._temporary_effects = TemporaryEffects(
            self, self._ledfx.effects, self._ledfx.loop, self._ledfx.events
        )

    def _on_device_geometry_changed(self, event: DeviceGeometryChangedEvent) -> None:
        device_id = event.device_id
        if event.rows is None:
            # The device's config changed.
            self.fit_to_device(device_id)
        else:
            # A matrix device measured its rows.
            self.set_device_rows(device_id, event.rows)

    def _on_shutdown(self, e: Event) -> None:
        """Blank every virtual for good, then deactivate the devices.

        Whoever asks for an effect after this is refused, on a virtual
        created later too.

        The black frame reaches only active devices, so the devices are
        deactivated here, after it, and not by a listener of their own.
        """
        try:
            virtuals = list(self.values())
            # First: a frame that began after _stop_drawing, for an effect that
            # starts or comes back, would be one that nobody waits for.
            self._retired = True  # for a virtual that is created later
            for virtual in virtuals:
                virtual.retire()
            self._temporary_effects.forget_all()
            # Whatever takes the lock of a virtual whose frame hangs would wait for
            # good.
            hanging = self._stop_drawing(virtuals)
            self._end_test_patterns_for_shutdown()
            self._frames_while_paused.stop()
            for virtual in virtuals:
                self._blank_for_shutdown(virtual, frame_hangs=virtual in hanging)
            # Devices whose cleared segments were not flushed send black.
            self.check_and_deactivate_devices()
        finally:
            devices = getattr(self._ledfx, "devices", None)
            if devices is not None:
                devices.deactivate_devices()

    def _end_test_patterns_for_shutdown(self) -> None:
        """A test pattern would show in place of the black frame."""
        try:
            self._ledfx.devices.end_patterns()
        except Exception:  # the lights must go dark all the same
            _LOGGER.exception("Could not end the test patterns at shutdown")

    def _stop_drawing(self, virtuals: Sequence[Virtual]) -> list[Virtual]:
        """Draw no more frames of virtuals, nor steps of their effects. Returns
        those whose frame hangs, and logs them. All are waited for at the same
        time, as docker stop kills LedFx after 10 s."""
        frames = {v._frames: v for v in virtuals if v._frames is not None}
        steps = [
            drawn
            for virtual in virtuals
            for effect in virtual.shown_effects()
            for drawn in effect.own_draws
        ]
        running = self._ledfx.drawing.remove_all([*frames, *steps], FRAME_STOP_SECONDS)
        hanging = [frames[drawn] for drawn in running if drawn in frames]
        for virtual in hanging:
            virtual._log_frame_hangs()
        return hanging

    def _blank_for_shutdown(self, virtual: Virtual, *, frame_hangs: bool) -> None:
        """Send one virtual's last, black frame and stop drawing it.

        A frame that hangs holds virtual.lock: do without. What it still sends
        once it ends goes nowhere, as its devices are closed."""
        # A flash or a calibration pattern would be applied over the black
        # frame, and nothing is sent after it.
        if frame_hangs:
            virtual.oneshots.clear()
        else:
            with virtual.lock:
                virtual.oneshots.clear()
        virtual.set_calibration(False)
        try:
            if frame_hangs:
                virtual.flush(np.zeros((virtual.effective_pixel_count, 3)))
            else:
                self._take_draft_from(virtual, LightLost.GONE)
                virtual.take_pad_off()
                virtual.clear_frame()
        except Exception:
            _LOGGER.warning(
                "Could not blank virtual %s at shutdown",
                virtual.log_name,
                exc_info=True,
            )
        if frame_hangs:
            virtual._draft = None  # not deactivated: its frame holds its lock
            virtual._shows_pad_only = False
        if virtual.runs:
            # clear_frame did it, unless it failed.
            virtual.deactivate(frame_hangs=frame_hangs)

    def keep_own_virtuals_whole(
        self, pixel_counts_before: Mapping[DeviceId, int]
    ) -> None:
        """A device may find out at the start that it has more pixels than
        config.json says. The stored own virtual that spanned all of them then
        spans all it has now, as fit_to_device does it for one that is loaded.
        The core calls this between setting up the devices and loading their
        virtuals, with what stored_pixel_counts gave before it created the
        devices. Fewer pixels need nothing: loading shortens the segments."""
        assert_loop_thread(self._ledfx.loop)
        for entry in self._ledfx.config.virtuals:
            device_id = entry.is_device
            device = self._ledfx.devices.get(device_id) if device_id else None
            if device is None:
                continue  # none of its own, or one that could not be created
            last_then = pixel_counts_before[device.id] - 1
            last_now = device.pixel_count - 1
            if last_now > last_then and entry.segments in (
                [[device.id, 0, last_then, False]],
                [[device.id, 0, last_then, True]],
            ):
                entry.segments = [[device.id, 0, last_now, entry.segments[0][3]]]
                self._ledfx.config_store.request_save()

    def create_from_config(
        self, config: list[VirtualEntry], pause_all: bool = False
    ) -> None:
        assert_loop_thread(self._ledfx.loop)
        for entry in config:
            _LOGGER.debug("Loading virtual from config: %s", entry.id)
            if entry.id in self._virtuals:
                _LOGGER.warning("Left out a second virtual with the id %s", entry.id)
                continue
            new_virtual = self._ledfx.virtuals.create(
                id=entry.id,
                config=entry.config,
                is_device=entry.is_device,
                auto_generated=entry.auto_generated,
                part_of=entry.part_of,
                ledfx=self._ledfx,
            )
            # The global pause, not the virtual's own. Before its effect starts:
            # that is drawn from then on, on another thread.
            if pause_all:
                new_virtual._paused = True

            # Update the entry with the validated config in case initialization
            # adjusted frequencies
            entry.config = new_virtual.config
            self._repair_effect_history(entry)

            if "segments" in entry.model_fields_set:
                try:
                    new_virtual.update_segments(entry.segments)
                except (RuntimeError, ValueError) as e:
                    _LOGGER.warning(
                        "Virtual %s: failed to restore segments: %s",
                        name_and_id(entry.config.name, entry.id),
                        e,
                    )
                    continue

            # Pre-check: skip effect restore if the virtual has no valid
            # device segments.  This prevents a ValueError crash when a
            # poisoned config (e.g. virtual whose device was deleted) is
            # loaded at startup.
            if entry.effect is not None and not new_virtual._devices:
                _LOGGER.warning(
                    "Virtual %s has no device segments; skipping "
                    "effect restore to avoid startup crash",
                    name_and_id(entry.config.name, entry.id),
                )
            elif entry.effect is not None:
                try:
                    effect = self._ledfx.effects.create(
                        ledfx=self._ledfx,
                        type=entry.effect.type,
                        config=entry.effect.config,
                        lenient=self._ledfx.config_store.quarantine,
                        lenient_path=f"virtuals.{entry.id}.effect.config",
                        lenient_entry=entry.effect,
                    )
                    if isinstance(effect, EffectWithParts):
                        self._load_parts(effect, entry)
                    if effect is not None and entry.active is False:
                        new_virtual.set_effect(effect, run=False)
                    elif effect is not None:
                        # A later virtual takes an earlier one's pixels.
                        with self._making_way_for(new_virtual, new_virtual.segments):
                            new_virtual.set_effect(effect)
                except (RuntimeError, ValueError) as e:
                    _LOGGER.warning(
                        "Virtual %s: failed to restore effect: %s",
                        name_and_id(entry.config.name, entry.id),
                        e,
                    )

            # Restore persisted DMX Input device-level pause flag.
            if entry.dmx_paused:
                new_virtual.set_dmx_paused(True)

            self._ledfx.events.fire_event(
                VirtualConfigUpdateEvent(entry.id, new_virtual.config)
            )
        self._store_those_off_for_good()
        for entry in config:
            self._find_why_off(self._virtuals[entry.id])
        # Turn off the devices that no virtual started above uses.
        self.check_and_deactivate_devices()

    def _load_parts(self, effect: EffectWithParts, entry: VirtualEntry) -> None:
        """Startup: the parts of a virtual's stored effect, each as leniently as the
        effect itself. One that can't be used is left out."""
        assert entry.effect is not None
        repaired = self._repair_parts(
            entry.effect, entry.id, f"virtuals.{entry.id}.effect"
        )
        effects = self._ledfx.effects
        for name, part in effects.usable_parts(effect.type, repaired).items():
            effect.put_part(name, effects.new_part(part))

    def _repair_parts(
        self, stored: EffectEntry, virtual_id: str, path: str
    ) -> dict[str, EffectPart]:
        """The parts as they can start. stored gets the same settings, unless the
        wrong values in it could not be noted elsewhere."""
        effects = self._ledfx.effects
        repaired = dict(stored.parts)
        for name, part in stored.parts.items():
            if effects.knows(part.type):
                config = effects.validate_leniently(
                    effects.get_class(part.type),
                    part.type,
                    virtual_id,
                    dict(part.config),
                    self._ledfx.config_store.quarantine,
                    f"{path}.parts.{name}.config",
                    part,
                )
                if config is not None:
                    repaired[name] = EffectPart(type=part.type, config=config.as_dict())
        return repaired

    def _repair_effect_history(self, entry: VirtualEntry) -> None:
        """Startup: validate each stored effect config leniently, as the active
        one is, so switching back to an effect never meets a bad value. A slot
        whose effect type is no longer registered is left untouched."""
        effects = self._ledfx.effects
        for effect_type, slot in entry.effects.items():
            if not effects.knows(effect_type):
                continue
            effects.validate_leniently(
                effects.get_class(effect_type),
                effect_type,
                entry.id,
                dict(slot.config),
                self._ledfx.config_store.quarantine,
                f"virtuals.{entry.id}.effects.{effect_type}.config",
                slot,
            )
            self._repair_parts(
                slot, entry.id, f"virtuals.{entry.id}.effects.{effect_type}"
            )

    def create(
        self,
        id: VirtualId,
        *,
        ledfx: "LedFxCore",
        config: VirtualConfig | Mapping[str, object],
        is_device: DeviceId | Literal[False] = False,
        auto_generated: bool = False,
        part_of: DevicePart | None = None,
    ) -> Virtual:
        """Creates a virtual. Raises ValueError when there is one with this
        id."""
        assert_loop_thread(self._ledfx.loop)
        if id in self._virtuals:
            raise ValueError(f"There is a virtual {id} already")

        obj = Virtual(
            ledfx=ledfx,
            config=VirtualConfig.model_validate(config),
            device_frames=self._device_frames,
        )
        obj._id = id
        obj.is_device = is_device
        obj.auto_generated = auto_generated
        obj.part_of = part_of
        obj._paused = self._paused
        if self._retired:
            obj.retire()

        # Store the object into the internal list and return it
        self._virtuals[id] = obj
        return obj

    def destroy(self, id):
        assert_loop_thread(self._ledfx.loop)
        if id not in self._virtuals:
            raise AttributeError(f"Object with id '{id}' does not exist.")
        # Its temporary effect's timer must not run once it is gone.
        self._temporary_effects.drop(self._virtuals[id])
        self._temporary_effects.no_longer_displaced(self._virtuals[id])
        self._ledfx.preview_sampler.forget(PreviewKind.VIRTUAL, id)
        del self._virtuals[id]
        for virtual in self.values():
            if virtual.off_because and virtual.off_because.by_virtual_id == id:
                self._forget_why_off(virtual)

    def __iter__(self):
        return iter(self._virtuals)

    def values(self):
        return self._virtuals.values()

    def own_virtual(self, device_id: str) -> Virtual | None:
        """The device's own virtual: the one whose is_device names the
        device. Its id may differ from the device's ("kitchen-1" when a
        virtual "kitchen" existed before the device). Safe from any thread:
        it looks through a copy of the registry, taken in one step."""
        for virtual in tuple(self._virtuals.values()):
            if virtual.is_device == device_id:
                return virtual
        return None

    def part_virtual(self, device_id: str, part: str) -> Virtual | None:
        """The virtual made for a part of the device (VirtualEntry.part_of),
        or None. Safe from any thread, as own_virtual."""
        for virtual in tuple(self._virtuals.values()):
            part_of = virtual.part_of
            if (
                part_of is not None
                and part_of.device_id == device_id
                and part_of.part == part
            ):
                return virtual
        return None

    def get(self, virtual_id: str) -> Virtual | None:
        """The virtual with this id, or None.

        Safe from any thread: one dict lookup, which the loop's adds and
        removals cannot tear. The drawing thread uses it to read a source virtual
        (Blender, Radial)."""
        return self._virtuals.get(virtual_id)

    def log_name(self, virtual_id: str) -> str:
        """The virtual as the log shows it; only its id when it is gone."""
        virtual = self.get(virtual_id)
        return virtual_id if virtual is None else virtual.log_name

    # ---- manager API (v1 and v2 call these) -------------------------------
    # Mutators check safe mode first and never await, so no other request can
    # run between their change and its save.

    @property
    def paused(self) -> bool:
        """The global pause (runtime only, never saved)."""
        return self._paused

    def set_paused(self, paused: bool) -> bool:
        """Pause or resume every virtual. Runtime only, so allowed in safe mode.

        A pause leaves the lights as they are, or turns them black and keeps
        them so when the setting "Deactivate to black" (flush_on_deactivate) is
        on."""
        assert_loop_thread(self._ledfx.loop)
        pauses_now = paused and not self._paused
        if pauses_now:
            self.hide_fades_out()
        self._paused = paused
        for virtual in self.values():
            virtual._paused = paused
        if pauses_now and self._ledfx.config.flush_on_deactivate:
            self._turn_lights_black()
            self._frames_while_paused.start()
        elif not paused:
            self._frames_while_paused.stop()
        self._ledfx.events.fire_event(GlobalPauseEvent(paused))
        return paused

    def _turn_lights_black(self) -> None:
        """Send black to every device in use, after everything was paused.

        Waits for no frame, as one may hang. One that is being drawn may still
        put its picture back: its devices get black again once it ends."""
        virtuals = [virtual for virtual in self.values() if virtual.runs]
        # Before the black, as a frame may end while that is sent.
        drawing = [virtual for virtual in virtuals if virtual.is_drawing_a_frame()]
        for virtual in virtuals:
            virtual.show_black_while_paused()
        self._send_black(self._ledfx.devices.values())
        for virtual in drawing:
            virtual.black_is_due = True
        if drawing:
            self._black_after(drawing)

    def _repeat_frames(self) -> None:
        """Send what the lights show again: black, or the color that one was
        given since. Some go back to a picture of their own when no frame comes,
        and may do so once flush_on_deactivate is switched off."""
        if not self._ledfx.config.flush_on_deactivate:
            return
        for device in self._ledfx.devices.values():
            if not device.stays_black:
                device.repeat_frame()

    def _black_after(self, drawing: Sequence[Virtual]) -> None:
        """Turn what each of drawing lights black once its frame has ended,
        unless LedFx goes on before, or the light gets a color of its own."""
        if not self._paused or self._retired:
            return
        still_drawing: list[Virtual] = []
        for virtual in drawing:
            if not virtual.black_is_due:
                continue
            if virtual.is_drawing_a_frame():
                still_drawing.append(virtual)
                continue
            virtual.black_is_due = False
            if virtual.runs:
                virtual.show_black_while_paused()
                self._send_black(virtual._devices)
        if still_drawing:
            self._ledfx.loop.call_later(
                LOOK_AT_FRAMES_S, self._black_after, still_drawing
            )

    def _send_black(self, devices: Iterable[Device]) -> None:
        for device in devices:
            sent_frame = device.send_black()
            if sent_frame is not None:
                self._device_frames.publish(device.id, sent_frame)

    def ensure_known(self, ids: Sequence[VirtualId] | None) -> None:
        """Raise one NotFound naming every unknown id once, before any change."""
        missing = list(dict.fromkeys(v for v in ids or () if v not in self._virtuals))
        if missing:
            raise NotFound("Virtual", *missing)

    def get_or_raise(self, virtual_id: VirtualId) -> Virtual:
        virtual = self._virtuals.get(virtual_id)
        if virtual is None:
            raise NotFound("Virtual", virtual_id)
        return virtual

    def add(self, config: VirtualConfig, segments: Sequence[Segment] = ()) -> Virtual:
        """Create a virtual with a new id, and store it.

        Raises Invalid (loc body.config.<field>) for a frequency range with
        min >= max or a rotate with one row, and Conflict (loc
        body.config.name) when another virtual has the name (check_name);
        for segments, Invalid like set_segments. Nothing is created then."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        self._check_config(config, None)
        self._check_segments(segments)
        self.check_name(config.name)
        virtual = self.create(
            id=self._new_id(),
            config=config,
            is_device=False,
            ledfx=self._ledfx,
        )
        try:
            self._apply_segments(virtual, segments)
        except Exception:
            self.destroy(virtual.id)
            raise
        self._ledfx.config_store.add_virtual(
            VirtualEntry(
                id=virtual.id,
                config=virtual.config,
                segments=virtual.segments,
                is_device=virtual.is_device,
                auto_generated=virtual.auto_generated,
            )
        )
        self._ledfx.events.fire_event(
            VirtualConfigUpdateEvent(virtual.id, virtual.config)
        )
        return virtual

    def duplicate(self, virtual_id: VirtualId, name: str) -> Virtual:
        """Make a copy of a virtual, called name, and store it: with its
        settings, its segments (also those on a device that is missing), its
        stored effect, and the settings it remembers for other effects.

        The copy is off, so what runs on those pixels runs on. It is a virtual
        of the user's: it does not go with a device, as the original may. It is
        in no scene and no venue, and its DMX input is not paused.

        Raises NotFound, Invalid (loc body.name) when the name is blank, and
        Conflict (loc body.name) when it is taken (check_name). Nothing is
        created then."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        original = self.get_or_raise(virtual_id)
        self.check_name(name, loc=NAME_IN_BODY)
        stored = original.entry
        assert stored is not None
        entry = VirtualEntry(
            id=self._new_id(),
            config=replace_model(stored.config, name=name),
            segments=stored.segments,
            active=False,
            effect=stored.effect,
            effects=stored.effects,
            last_effect=stored.last_effect,
        ).model_copy(deep=True)
        self._ledfx.config_store.add_virtual(entry)
        self.create_from_config([entry], pause_all=self._paused)
        copy = self.get_or_raise(entry.id)
        self._forget_why_off(copy)  # it never ran
        return copy

    def add_missing_own_virtuals(self) -> None:
        """Give each device that has no own virtual one, as an add does, with
        all its pixels and no effect. The core calls this once the devices
        and virtuals of config.json exist.

        An add that failed before adds were all or nothing left such a
        device, and an edited config.json can hold one. The UI shows and
        deletes a device through its virtual, so the user could do nothing
        about it.

        A device whose own virtual is in the quarantine file gets none: the
        user can put that one back. No device gets one at this start when
        something was dropped that is not in that file: it may have been
        its virtual. A device that was never reached gets one pixel, and
        fit_to_device gives the virtual all of them once the device reports
        its size."""
        assert_loop_thread(self._ledfx.loop)
        devices_with_one = {entry.is_device for entry in self._ledfx.config.virtuals}
        devices_without = [
            device
            for device in self._ledfx.devices.values()
            if device.id not in devices_with_one
        ]
        if not devices_without:
            return
        if self._ledfx.config_store.quarantine_failed:
            _LOGGER.warning(
                "Devices without a virtual get none, since something that was "
                "dropped from config.json could not be written to %s",
                QUARANTINE_FILE_NAME,
            )
            return
        try:
            quarantined = self._ledfx.config_store.devices_of_quarantined_virtuals()
        except OSError as err:
            _LOGGER.warning(
                "Devices without a virtual get none, since %s can't be read: %s",
                QUARANTINE_FILE_NAME,
                err,
            )
            return
        for device in devices_without:
            if device.id in quarantined:
                _LOGGER.warning(
                    "Device %s has no virtual: the one in config.json was not "
                    "valid, and is in %s. Correct it and put it back, or delete "
                    "its line there to get a new one at the next start",
                    device.log_name,
                    QUARANTINE_FILE_NAME,
                )
                continue
            try:
                self.add_for_device(device, sub_virtuals=())
            except (RuntimeError, ValueError):
                _LOGGER.exception("Device %s still has no virtual", device.log_name)
        # A virtual already running may stream to a device that got one.
        self.check_and_deactivate_devices()

    def add_for_device(
        self,
        device: Device,
        sub_virtuals: Sequence[SubVirtual],
        wled_matrix: MatrixShape | None = None,
    ) -> None:
        """Create and store a new device's own virtual, which spans the
        whole device, and a virtual for each of its parts
        (add_sub_virtuals): all of them or, when one fails, none. Like the
        rest of device creation it runs in safe mode. wled_matrix is what a
        WLED said when the add began: it may not have answered again since."""
        assert_loop_thread(self._ledfx.loop)
        config = self._ledfx.config
        entries_before = list(config.virtuals)
        ids_before = set(self._virtuals)
        try:
            self._add_own_virtual(device, wled_matrix)
            self.add_sub_virtuals(device.id, sub_virtuals)
        except BaseException:
            config.virtuals = entries_before
            for added_id in set(self._virtuals) - ids_before:
                self.destroy(added_id)
            raise

    def _add_own_virtual(self, device: Device, wled_matrix: MatrixShape | None) -> None:
        _LOGGER.info("Creating a virtual for device %s", device.log_name)
        matrix = device.matrix_shape
        if matrix is None:
            matrix = wled_matrix
        rows = getattr(device.config, "rows", 1) if matrix is None else matrix.rows
        virtual = self.create(
            id=self._new_id(),
            config={
                # An add has refused a name that a virtual has; a device in
                # config.json may have one.
                "name": first_free_name(device.name, self.names()),
                "icon_name": device.config.icon_name,
                "rows": rows,
            },
            ledfx=self._ledfx,
            is_device=device.id,
        )
        virtual.update_segments([[device.id, 0, device.pixel_count - 1, False]])
        self._ledfx.config_store.add_virtual(
            VirtualEntry(
                id=virtual.id,
                config=virtual.config,
                segments=virtual.segments,
                is_device=device.id,
                auto_generated=False,
            )
        )

    def add_sub_virtuals(
        self, device_id: DeviceId, sub_virtuals: Sequence[SubVirtual]
    ) -> None:
        """Create and store a virtual for each part of a new device (see
        Device.find_sub_virtuals) that has none yet. The config store saves
        each one it adds.

        Each is named "<device name>-<part name>", spans the part's pixels,
        has no transition, is auto-generated, and records its device and
        part (part_of): a part that has a virtual is found by that link,
        never by name. add_for_device calls this once the device and its own
        virtual exist; like the rest of device creation it runs in safe
        mode, where the save is not written. Raises what get_or_raise of the
        devices raises."""
        assert_loop_thread(self._ledfx.loop)
        device = self._ledfx.devices.get_or_raise(device_id)
        for sub_virtual in sub_virtuals:
            if self.part_virtual(device_id, sub_virtual.part) is None:
                self._add_sub_virtual(device, sub_virtual)

    def _add_sub_virtual(self, device: Device, sub_virtual: SubVirtual) -> None:
        taken_names = [*self._names().values(), *self._device_names().values()]
        name = first_free_name(f"{device.name}-{sub_virtual.name}", taken_names)
        part_of = DevicePart(device_id=device.id, part=sub_virtual.part)
        _LOGGER.info("Creating a virtual for device %s", name)
        icon_name = get_icon_name(name)
        if icon_name == "wled" and sub_virtual.icon_name is not None:
            icon_name = sub_virtual.icon_name
        virtual = self.create(
            id=self._new_id(),
            config={
                "name": name,
                "icon_name": icon_name,
                "transition_time": 0,
                "rows": sub_virtual.rows,
            },
            ledfx=self._ledfx,
            auto_generated=True,
            part_of=part_of,
        )
        virtual.update_segments(
            [[device.id, start, end, False] for start, end in sub_virtual.pixel_ranges]
        )
        self._ledfx.config_store.add_virtual(
            VirtualEntry(
                id=virtual.id,
                config=virtual.config,
                segments=virtual.segments,
                is_device=False,
                auto_generated=True,
                part_of=part_of,
            )
        )

    def set_segments(self, virtual_id: VirtualId, segments: list[Segment]) -> Virtual:
        """Replace the segments.

        Raises Invalid (loc body.segments.<i>.<field>) for a segment that
        names an unknown device (but one the virtual has already may stay) or
        pixels outside it, for gaps that take too many pixels (see
        _check_segments), or when the new set cannot be activated; nothing
        changes then.
        """
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        virtual = self.get_or_raise(virtual_id)
        self._check_segments(segments, virtual.segments)
        self._apply_segments(virtual, segments)
        self._ledfx.config_store.request_save()
        return virtual

    def set_config(self, virtual_id: VirtualId, config: VirtualConfig) -> Virtual:
        """Replace the config.

        Raises Invalid (loc body.config.<field>) when the change sets
        frequency_min >= frequency_max, or a rotate with one row, and
        Conflict when it renames the virtual to another virtual's name
        (check_name); nothing changes then. A stored value the change leaves
        alone is not checked.
        """
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        virtual = self.get_or_raise(virtual_id)
        self._check_config(config, virtual.config)
        self.check_name(config.name, renamed=virtual)
        self._apply_config(virtual, config)
        self._ledfx.config_store.request_save()
        return virtual

    def rename(self, virtual_id: VirtualId, name: str) -> Virtual:
        """Give a virtual a new name, and save. Raises Conflict like
        set_config."""
        assert_loop_thread(self._ledfx.loop)
        virtual = self.get_or_raise(virtual_id)
        return self.set_config(virtual_id, replace_model(virtual.config, name=name))

    def set_active(self, virtual_id: VirtualId, active: bool) -> Virtual:
        """Activate or deactivate. Raises Conflict when activating is refused
        (no segments, no effect to restore, a stale stored config); the refused
        change is undone."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        virtual = self.get_or_raise(virtual_id)
        self._apply_active(virtual, active)  # its transaction saves
        return virtual

    def set_runtime_active(
        self,
        virtual_id: VirtualId,
        active: bool,
        *,
        off_because: OffBecause | None = None,
    ) -> Virtual:
        """Set a virtual's runtime active flag without changing its stored entry.
        off_because is for a caller that puts it back to off: why it was off
        before (see lasting_off_because)."""
        assert_loop_thread(self._ledfx.loop)
        virtual = self.get_or_raise(virtual_id)
        if not active:
            self._temporary_effects.no_longer_displaced(virtual)
            self._set_why_off(virtual, off_because)
        # Activating takes the virtual's pixels; pausing takes none.
        pixels_to_take = virtual.segments if active else []
        with self._making_way_for(virtual, pixels_to_take):
            virtual.active = active
        return virtual

    def patch(self, virtual_id: VirtualId, changes: VirtualChanges) -> Virtual:
        """Apply the parts of changes that are set: segments, config, active,
        dmx_paused.

        All or nothing: if a step raises, the steps before it are undone and
        nothing is saved. Raises Invalid like set_segments and set_config, and
        Conflict like set_config and set_active.
        """
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        virtual = self.get_or_raise(virtual_id)
        old_segments = list(virtual.segments)
        old_config = virtual.config
        # Every request input is checked before the first change.
        if changes.segments is not None:
            self._check_segments(changes.segments, virtual.segments)
        if changes.config is not None:
            self._check_config(changes.config, old_config)
            self.check_name(changes.config.name, renamed=virtual)
        # A new transition is shared to every other virtual.
        shared = (
            self._snapshot_transitions(virtual) if changes.config is not None else []
        )
        attempted: list[str] = []
        try:
            # Saves once at the end; when a step raises, the transaction puts
            # this virtual's stored entry back and saves nothing.
            with self._ledfx.config_store.transaction(virtuals=[virtual.id]):
                if changes.segments is not None:
                    attempted.append("segments")
                    self._apply_segments(virtual, changes.segments)
                if changes.config is not None:
                    attempted.append("config")
                    self._apply_config(virtual, changes.config)
                if changes.active is not None:
                    # _apply_active undoes itself when it raises.
                    self._apply_active(virtual, changes.active)
        except Exception:
            # A step may have changed state before it raised, so every step
            # tried is restored, unchecked: what was stored (v1 can store what
            # v2 refuses) must come back; a restore that fails must not hide
            # the error. This runs after the transaction's restore, so the
            # old segments and config are stored again as they apply now (a
            # device that shrank clamps the segments, as a reload would).
            for step in reversed(attempted):
                try:
                    if step == "config":
                        self._apply_config(virtual, old_config)
                    elif list(virtual.segments) != old_segments:
                        self._apply_segments(virtual, old_segments)
                except Exception:
                    _LOGGER.exception(
                        "Could not undo %s of virtual %s", step, virtual.log_name
                    )
            # After the config undo, which shares this virtual's old
            # transition: the others get their own back.
            if "config" in attempted:
                self._restore_transitions(shared)
            raise
        if changes.dmx_paused is not None:
            self.set_dmx_paused(virtual_id, changes.dmx_paused)
        return virtual

    def _snapshot_transitions(self, changed: Virtual) -> list[_TransitionSnapshot]:
        """The transitions a change to changed's can overwrite: every other
        virtual's (see _share_transition)."""
        return [
            _TransitionSnapshot(
                virtual,
                transition_mode=virtual.config.transition_mode,
                transition_time=virtual.config.transition_time,
            )
            for virtual in self.values()
            if virtual is not changed
        ]

    def _restore_transitions(self, snapshots: list[_TransitionSnapshot]) -> None:
        """Put back each virtual's transition, at runtime and in its entry.
        Any other change made to its config meanwhile stays."""
        for snapshot in snapshots:
            virtual = snapshot.virtual
            try:
                # patch's transaction covers only the changed virtual, and its
                # config undo shared that virtual's old transition into this
                # entry: this stores this virtual's own transition again.
                virtual.take_transition(
                    snapshot.transition_mode, snapshot.transition_time
                )
            except Exception:
                _LOGGER.exception(
                    "Could not undo the transition of virtual %s", virtual.log_name
                )

    def remove(self, virtual_id: VirtualId) -> None:
        """Delete a virtual and every stored reference to it
        (_forget_references), save once, then fire VirtualRemovedEvent. A
        device's own virtual goes with its device (see remove_device). When a
        step raises, the virtual is still there, stopped, and the delete can
        be repeated."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        virtual = self.get_or_raise(virtual_id)
        owner_id = self._owner_device_id(virtual)
        if owner_id is not None:
            self.remove_device(owner_id)
            return
        with self._ledfx.config_store.transaction(virtuals=()):
            self._delete_virtual(virtual)
        self._ledfx.events.fire_event(VirtualRemovedEvent(virtual.id))

    def remove_device(self, device_id: DeviceId) -> None:
        """Delete a device and what only it held up.

        Its segments leave every virtual that has them, through
        Virtual.update_segments, so the effect restarts at the new size.
        Its own virtual, and each virtual it leaves with no segments, is
        deleted as remove() deletes one; such a virtual that is another
        device's own takes that device too. Saves once, then fires
        VirtualRemovedEvent for each deleted virtual; when a later step
        raises, it still fires for each virtual deleted before it.

        The device goes right after its own virtual, and those two go last:
        the UI deletes a device through that virtual, so a removal that
        failed can be repeated. Another device that goes too does so in the
        same way before, so none is left without its own virtual.

        Raises NotFound for an unknown device, and Conflict when a virtual
        refuses its remaining segments (its effect does not restart on
        them); nothing changes then.
        """
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        removal = self.plan_device_removal(device_id)
        device = self._ledfx.devices.get(device_id)
        # Only the id for one that could not be loaded.
        removed_device = device_id if device is None else device.log_name
        deleted_virtuals: list[Virtual] = []
        try:
            # Saves once at the end; when shrinking a virtual fails, the
            # stored entries of the virtuals named here come back and
            # nothing is saved.
            with self._ledfx.config_store.transaction(
                virtuals=removal.shrinking_virtual_ids()
            ):
                self._shrink_virtuals(device_id, removal.virtuals_to_shrink)
                for virtual in removal.other_virtuals():
                    self._delete_virtual(virtual)
                    deleted_virtuals.append(virtual)
                # device_id is the first of them.
                for removed_device_id in reversed(removal.device_ids):
                    for virtual in removal.own_virtuals(removed_device_id):
                        self._delete_virtual(virtual)
                        deleted_virtuals.append(virtual)
                    self._delete_device(removed_device_id)
        except BaseException:
            # A repeated removal shrinks them again, and stores that. After the
            # transaction, which puts back entries that name a deleted device.
            self._put_segments_back(removal.virtuals_to_shrink, removal.device_ids)
            self.check_and_deactivate_devices()
            raise
        finally:
            # Also after an error: a virtual deleted before it is gone from
            # the registry, and the listeners must still hear of it.
            for virtual in deleted_virtuals:
                _LOGGER.info(
                    "Virtual %s removed with device %s",
                    virtual.log_name,
                    removed_device,
                )
                self._ledfx.events.fire_event(VirtualRemovedEvent(virtual.id))

    def _delete_device(self, device_id: DeviceId) -> None:
        """Remove a device that has no virtuals any more, and its entry. A
        part of it that stays (shrunk, or moved off it by the user) becomes
        an ordinary virtual."""
        for virtual in self.values():
            if virtual.part_of is None or virtual.part_of.device_id != device_id:
                continue
            virtual.part_of = None
            entry = virtual.entry
            if entry is not None:
                entry.part_of = None
            self._ledfx.events.fire_event(
                ResourceChangedEvent(Resource.VIRTUAL, virtual.id)
            )
        if self._ledfx.devices.get(device_id) is not None:
            self._ledfx.devices.destroy(device_id)
        self._ledfx.config_store.remove_device(device_id)
        self._ledfx.integrations.forget_device(device_id)
        self._ledfx.events.fire_event(
            ResourceChangedEvent(Resource.DEVICE, device_id, "removed")
        )

    def fit_to_device(self, device_id: DeviceId) -> None:
        """Fit the virtuals on a device to its config, as a reload would. The
        DeviceGeometryChangedEvent listener calls this after the device is
        added or its config changes.

        The device's own virtual reads its refresh rate again. One that spanned
        the whole device still does; one that a user laid out otherwise keeps
        what fits of that (_own_segments_that_fit). Another virtual's segments
        past the device's end are clamped to it (Virtual.update_segments); a
        running virtual the clamp would put on another running virtual's pixels
        pauses. Each active virtual on the device registers its segments again,
        as the device may have rebuilt its output: at once, so that the next
        virtual is checked against them. Saves when segments changed; like the
        device's own config change it runs in safe mode, where the save is
        not written.
        Does nothing for a device removed meanwhile.

        It reads the device's pixel count when it runs: the event that asked
        for it was fired earlier, and the device may have changed again since.
        """
        assert_loop_thread(self._ledfx.loop)
        device = self._ledfx.devices.get(device_id)
        if device is None:
            return
        segments_changed = False
        for virtual in self.values():
            if self._uses_device(virtual, device.id):
                virtual.take_pad_off()  # it is no reason to pause another one
        for virtual in list(self.values()):
            if virtual.is_device == device.id:
                # Nothing is in its way: no other virtual runs on the device
                # while its own virtual does (_cannot_run_beside).
                if self._refit_segments(
                    virtual, self._own_segments_that_fit(virtual, device)
                ):
                    segments_changed = True
                virtual.invalidate_cached_props()
            elif self._uses_device(virtual, device.id):
                # The refresh rate is the lowest of its devices'.
                virtual.invalidate_cached_props()
                # Clamped once, for both the overlap check and the refit, so
                # each clamp is logged once.
                clamped_segments = [
                    virtual.validate_segment(segment) for segment in virtual.segments
                ]
                if virtual.runs and self._pushed_onto_running_pixels(
                    virtual, device, clamped_segments
                ):
                    _LOGGER.info(
                        "Virtual %s paused: fitted to device %s, its pixels "
                        "would overlap another running virtual's",
                        virtual.log_name,
                        device.log_name,
                    )
                    self._take_draft_from(virtual, LightLost.OTHER_LIGHT)
                    virtual.active = False
                if self._refit_segments(virtual, clamped_segments):
                    segments_changed = True
            if virtual.runs and self._uses_device(virtual, device.id):
                virtual.deactivate_segments()
                virtual.activate_segments(virtual.segments)
        self.check_and_deactivate_devices()
        if segments_changed:
            self._ledfx.config_store.request_save()

    def _own_segments_that_fit(self, own: Virtual, device: Device) -> list[Segment]:
        """The segments that device's own virtual gets now that device may have
        another size: the whole device if it had that, in the same direction.
        Otherwise its own, without those past the end (update_segments shortens
        one that crosses it), or the whole device when that leaves no light."""
        last = device.pixel_count - 1
        if own.spans_own_device:
            invert = own.segments[0][3]
            return [Segment(device.id, 0, last, invert)]
        fitting = [
            Segment(*segment)
            for segment in own.segments
            if segment[0] != device.id or segment[1] <= last
        ]
        lights_something = any(not is_gap(segment.device_id) for segment in fitting)
        if len(fitting) < len(own.segments) and not lights_something:
            return [Segment(device.id, 0, last, False)]
        return fitting

    def _pushed_onto_running_pixels(
        self, virtual: Virtual, device: Device, clamped_segments: Sequence[Segment]
    ) -> bool:
        """Whether virtual's segments, clamped to device's size, would share
        pixels with a virtual running on it. A shrink moves only the
        virtuals past the new end, so these pause, not the ones already
        on those pixels."""
        fitted_pixel_ranges = self._pixel_ranges_by_device(clamped_segments).get(
            device.id, []
        )
        return bool(device.overlapping_virtuals(virtual.id, fitted_pixel_ranges))

    def set_device_rows(self, device_id: DeviceId, rows: int) -> None:
        """A matrix device measured its rows (LIFX, Twinkly): its own
        virtual takes them, and the change is saved, as set_config saves it.

        Unlike set_config, it applies in safe mode too (at runtime, unsaved),
        and zeroes a rotate that one row cannot have instead of refusing it
        (repaired_config), as a device's report always was applied.
        """
        assert_loop_thread(self._ledfx.loop)
        for virtual in self.values():
            if virtual.is_device != device_id:
                continue
            if virtual.config.rows != rows:
                _LOGGER.info(
                    "Updating virtual %s rows from %s to %s",
                    virtual.log_name,
                    virtual.config.rows,
                    rows,
                )
                self._apply_config(
                    virtual, repaired_config(replace_model(virtual.config, rows=rows))
                )
                self._ledfx.config_store.request_save()
            return

    def on_device(self, device_id: str) -> list[Virtual]:
        """The virtuals with pixels on a device, active or not."""
        return [
            virtual
            for virtual in self.values()
            if self._uses_device(virtual, device_id)
        ]

    @staticmethod
    def _uses_device(virtual: Virtual, device_id: str) -> bool:
        return any(segment[0] == device_id for segment in virtual.segments)

    def _refit_segments(self, virtual: Virtual, segments: Sequence[Segment]) -> bool:
        """Give virtual these segments, clamped to its devices; whether its
        segments changed. A virtual that refuses them keeps its own."""
        segments_before = list(virtual.segments)
        try:
            # Validates (clamps) first, restores on a failure and stores.
            virtual.update_segments(segments)
        except ValueError as err:
            self._log_kept_segments(virtual, err)
        return list(virtual.segments) != segments_before

    @staticmethod
    def _log_kept_segments(virtual: Virtual, err: ValueError) -> None:
        _LOGGER.warning(
            "Virtual %s kept its segments after a device change: %s",
            virtual.log_name,
            err,
        )

    def _owner_device_id(self, virtual: Virtual) -> DeviceId | None:
        """The device whose own virtual this is, if that device exists."""
        if virtual.is_device is False:
            return None
        if self._ledfx.devices.get(virtual.is_device) is None:
            return None
        return virtual.is_device

    def plan_removal(self, virtual_id: VirtualId) -> Removal:
        """What goes with a virtual: a device's own takes its device with it.
        Changes nothing. NotFound for an unknown virtual."""
        virtual = self.get_or_raise(virtual_id)
        owner_id = self._owner_device_id(virtual)
        if owner_id is not None:
            return self.plan_device_removal(owner_id)
        removal = Removal()
        removal.virtuals_to_remove.append(virtual)
        return removal

    def references_to(self, removal: Removal) -> VirtualReferences:
        """What _forget_references changes, once the virtuals of removal are deleted,
        of what LedFx shows: not the settings that a virtual remembers for
        effects it doesn't run, nor those of an effect that fades out. And the
        DMX mappings that then do nothing, and the integrations that lose a
        device."""
        virtuals = removal.virtuals_to_remove
        virtual_ids = [virtual.id for virtual in virtuals]
        return VirtualReferences(
            scene_ids=self._ledfx.scenes.naming(virtual_ids),
            venue_ids=self._ledfx.venues.holding(virtual_ids),
            virtual_ids=[
                other.id
                for other in self.values()
                if other not in virtuals and self._effects_name(other, virtual_ids)
            ],
            now_playing=now_playing_references.parts_showing_on(
                self._ledfx, virtual_ids
            ),
            dmx_mappings=self._ledfx.integrations.entries_for_virtuals(virtual_ids),
            integration_ids=self._ledfx.integrations.using_devices(removal.device_ids),
            control_mapping_ids=self._ledfx.controls.naming_virtuals(virtual_ids),
        )

    def _effects_name(self, virtual: Virtual, virtual_ids: Sequence[VirtualId]) -> bool:
        """Whether a setting of an effect in use on virtual names one of
        virtual_ids."""
        return any(
            self._ledfx.effects.stored_settings_without_virtual(
                effect_type, settings, virtual_id
            )
            for effect_type, settings in self._effects_in_use(virtual)
            for virtual_id in virtual_ids
        )

    def plan_device_removal(self, device_id: DeviceId) -> Removal:
        """Which devices and virtuals go with a device, and which virtuals
        shrink. Changes nothing. NotFound for an unknown device; one that could
        not be loaded can be removed too."""
        if (
            self._ledfx.devices.get(device_id) is None
            and self._ledfx.config_store.device_entry(device_id) is None
        ):
            raise NotFound("Device", device_id)
        return self.plan_removal_of_devices([device_id])

    def plan_removal_of_devices(self, device_ids: Iterable[DeviceId]) -> Removal:
        """plan_device_removal for devices that are removed one after the other."""
        removal = Removal(*device_ids)
        # A removed virtual can take another device with it, which can leave
        # more virtuals empty: look again until nothing more goes.
        found_more = True
        while found_more:
            found_more = False
            for virtual in self.values():
                if virtual in removal.virtuals_to_remove:
                    continue
                if not removal.must_remove(virtual):
                    continue
                removal.virtuals_to_remove.append(virtual)
                found_more = True
                owner_id = self._owner_device_id(virtual)
                if owner_id is not None and owner_id not in removal.device_ids:
                    removal.device_ids.append(owner_id)
        for virtual in self.values():
            if virtual in removal.virtuals_to_remove:
                continue
            if removal.uses_a_removed_device(virtual):
                kept_segments = removal.kept_segments(virtual)
                removal.virtuals_to_shrink.append(
                    _ShrinkingVirtual(virtual, kept_segments)
                )
        return removal

    def _shrink_virtuals(
        self, device_id: DeviceId, virtuals_to_shrink: list[_ShrinkingVirtual]
    ) -> None:
        """Shrink each virtual to its kept segments, all or nothing: when one
        refuses, those shrunk before it get their segments back. Then the
        devices no active virtual uses any more turn off."""
        shrunk: list[_ShrinkingVirtual] = []
        try:
            for virtual_to_shrink in virtuals_to_shrink:
                try:
                    virtual_to_shrink.shrink()
                except ValueError as err:
                    self._put_segments_back(shrunk)
                    virtual = virtual_to_shrink.virtual
                    refused = f"refused its remaining segments: {err}"
                    _LOGGER.warning("Virtual %s %s", virtual.log_name, refused)
                    raise Conflict(
                        Message(
                            "device_needed_by_light",
                            "The device can't be removed: \"{light}\" wouldn't work with "
                            "the segments that would be left. See the log for details.",
                            light=virtual.name,
                        ),
                        with_ids=f"Device {device_id} cannot be removed: virtual "
                        f"{virtual.id} {refused}",
                    ) from err
                except Exception:
                    self._put_segments_back(shrunk)
                    raise
                shrunk.append(virtual_to_shrink)
            for shrunk_virtual in shrunk:
                self._take_draft_off_without_pixels(shrunk_virtual.virtual)
        finally:
            self.check_and_deactivate_devices()

    def _put_segments_back(
        self, shrunk: list[_ShrinkingVirtual], going_device_ids: Iterable[str] = ()
    ) -> None:
        """Undo shrinking, but for the segments on those of the going devices that
        are deleted already. A virtual that cannot be restored is logged, so
        the error that stopped the removal is the one raised."""
        store = self._ledfx.config_store
        gone = [id for id in going_device_ids if store.device_entry(id) is None]
        for shrunk_virtual in reversed(shrunk):
            try:
                shrunk_virtual.put_segments_back(gone)
            except Exception:
                _LOGGER.exception(
                    "Could not give virtual %s its segments back",
                    shrunk_virtual.virtual.log_name,
                )

    def _delete_virtual(self, virtual: Virtual) -> None:
        """Stop a virtual, clear it off its devices, drop every reference to
        it, and then the virtual itself: last, so that a delete that failed
        can be repeated. Does not save, and does not fire
        VirtualRemovedEvent: the caller fires it once the change is saved."""
        virtual.clear_color_override()  # or it would show its venue's pad
        with self._ledfx.events.automated():  # or it would end a silence scene
            self._stop_effect(virtual)
        # After that, as the virtuals which the draft displaced get their pixels back.
        self._take_draft_from(virtual, LightLost.GONE)
        # Calibration would flush its pattern instead of the black frame.
        virtual.set_calibration(False)
        # Now, not after the fade: that would flush through devices whose segments
        # still name this virtual.
        virtual.clear_frame()
        # While the devices still exist: those it leaves unused send their
        # last black frame and turn off.
        self.check_and_deactivate_devices()
        self._forget_references(virtual.id)
        self.destroy(virtual.id)
        config = self._ledfx.config
        config.virtuals = [entry for entry in config.virtuals if entry.id != virtual.id]

    def using(self, uses_it: "UsesIt") -> dict[str, str]:
        """The names, by id, of the virtuals whose effect uses something, such
        as a color: the running one, the stored one, or one that comes back
        later. The effect history doesn't count."""
        return {
            virtual.id: virtual.name
            for virtual in self.values()
            if any(
                uses_it(effect_type, settings)
                for effect_type, settings in self._effects_in_use(virtual)
            )
        }

    def _effects_in_use(
        self, virtual: Virtual
    ) -> Iterator[tuple[str, Mapping[str, object]]]:
        """The type and settings of each, and of each of its parts."""
        # The effect that fades out goes on with the values it draws.
        running = virtual.running_effect
        if running is not None:
            yield from self._settings_in(running.to_store())
        yield from self._settings_in_use_later(virtual)

    def _settings_in_use_later(
        self, virtual: Virtual
    ) -> Iterator[tuple[str, Mapping[str, object]]]:
        """The same for the stored effect, and one that comes back."""
        if virtual.entry is not None and virtual.entry.effect is not None:
            yield from self._settings_in(virtual.entry.effect)
        previous = self._temporary_effects.brings_back(virtual)
        if previous is not None:
            yield from self._settings_in(previous.to_store())

    @staticmethod
    def _settings_in(
        stored: EffectEntry,
    ) -> Iterator[tuple[str, Mapping[str, object]]]:
        for effect_type, effect in effects_in(stored.type, stored):
            yield effect_type, effect.config

    def redraw_users_of(self, palette_id: str) -> None:
        """A color or gradient changed: the running effects that use it draw
        its new value. Nobody operated those lights, so a silence scene that
        shows it goes on (its controller takes other effect changes as the
        user's)."""
        assert_loop_thread(self._ledfx.loop)

        def uses_it(effect: Effect) -> bool:
            return effect.uses_palette_entry(palette_id)

        self._redraw(uses_it)

    def follow_change(self, type_id: str, change: "EffectChange") -> list[str]:
        """A saved effect changed: the lights that run it take it over and go on
        from where they are, and every setting stored for it is settled. As with a
        palette change, nobody operated them. The caller saves.

        Returns the ids of the virtuals that use it and had a value that no longer
        fits."""
        assert_loop_thread(self._ledfx.loop)
        losing = [
            virtual.id
            for virtual in self.values()
            if any(
                change.loses_something_of(settings)
                for settings in self._settings_in_use_for(virtual, type_id)
            )
        ]
        for virtual in self.values():
            if virtual.entry is not None and _settle(virtual.entry, type_id, change):
                self._ledfx.events.fire_event(
                    ResourceChangedEvent(Resource.VIRTUAL, virtual.id)
                )

        def is_one(effect: Effect) -> bool:
            return effect.type == type_id

        def unturned(effect: Effect) -> dict[str, object]:
            return change.of_unturned_dials(effect.stored_config.as_dict())

        self._redraw(is_one, unturned)
        self._temporary_effects.follow_change(type_id, change)
        return losing

    def _settings_in_use_for(
        self, virtual: Virtual, type_id: str
    ) -> Iterator[Mapping[str, object]]:
        """What a virtual has for the type now or will have, without its
        history."""
        for shown in virtual.shown_effects():
            for _, effect in shown.with_parts():
                if effect.type == type_id:
                    yield effect.stored_config.as_dict()
        for effect_type, settings in self._settings_in_use_later(virtual):
            if effect_type == type_id:
                yield settings

    def _redraw(
        self,
        is_concerned: Callable[[Effect], bool],
        changes_of: Callable[[Effect], dict[str, object]] = lambda _effect: {},
    ) -> None:
        concerned = [
            (virtual, shown, part)
            for virtual in self.values()
            for shown in virtual.shown_effects()
            for part, effect in shown.with_parts()
            if is_concerned(effect)
        ]
        # What has started anew, as it hung, in place of what was shown.
        now: dict[Effect, Effect] = {}
        with self._ledfx.events.automated():
            for virtual, shown, part in concerned:
                effect = now.get(shown, shown)
                changes = changes_of(effect if part is None else effect.parts[part])
                try:
                    now[shown] = self._change_settings(
                        virtual, effect, changes, part=part
                    )
                except (ValueError, RuntimeError) as err:
                    _LOGGER.warning(
                        "The effect on %s refused a change of what it draws: %s",
                        virtual.log_name,
                        err,
                    )

    def using_type(self, type_id: str) -> dict[str, str]:
        """The names, by id, of the virtuals with an effect of this type: the
        running one, the stored one, or one that comes back later. The effect
        history doesn't count."""
        assert_loop_thread(self._ledfx.loop)
        return {
            virtual.id: virtual.name
            for virtual in self.values()
            if any(used == type_id for used, _ in self._effects_in_use(virtual))
        }

    def forget_type(self, type_id: str) -> None:
        """A saved effect is about to be deleted, and none of the virtuals uses
        it: they forget the settings they last had for it. The caller saves."""
        assert_loop_thread(self._ledfx.loop)
        for virtual in self.values():
            entry = virtual.entry
            if entry is None:
                continue
            if entry.last_effect == type_id:
                entry.last_effect = None
            forgotten = entry.effects.pop(type_id, None) is not None
            for effect in entry.effects.values():
                parts = {n: p for n, p in effect.parts.items() if p.type != type_id}
                forgotten = forgotten or parts != effect.parts
                effect.parts = parts
            if forgotten:
                self._ledfx.events.fire_event(
                    ResourceChangedEvent(Resource.VIRTUAL, virtual.id)
                )

    def replace_in_effect_history(self, palette_id: str, value: str) -> None:
        """A color or gradient is about to be deleted: the settings each
        virtual last used for a type keep its value. The caller saves."""
        assert_loop_thread(self._ledfx.loop)
        for virtual in self.values():
            if virtual.entry is None:
                continue
            changed = False
            for stored in virtual.entry.effects.values():
                for _, effect in effects_in(stored.type, stored):
                    for setting, stored_value in effect.config.items():
                        if stored_value == palette_id:
                            effect.config[setting] = value
                            changed = True
            if changed:
                self._ledfx.events.fire_event(
                    ResourceChangedEvent(Resource.VIRTUAL, virtual.id)
                )

    def _forget_references(self, virtual_id: VirtualId) -> None:
        """Drop a deleted virtual from all that names it: the scenes, its
        venue, the now-playing settings, and the effects of the other virtuals. An
        effect setting that names it takes its default, in the running
        effect, the stored ones and the one a temporary effect brings back.
        User presets keep it. The caller saves.

        Nobody operated the other lights, so a silence goes on."""
        self._ledfx.scenes.forget_virtual(virtual_id)
        self._ledfx.venues.cleanup_virtual(virtual_id)
        now_playing_references.forget_virtual(self._ledfx, virtual_id)
        self._temporary_effects.forget_virtual(virtual_id)
        with self._ledfx.events.automated():
            for virtual in self.values():
                self._reset_shown_settings_naming(virtual_id, virtual)
                if virtual.entry is not None:
                    self._reset_stored_settings_naming(virtual_id, virtual.entry)

    def _reset_shown_settings_naming(
        self, deleted_id: VirtualId, virtual: Virtual
    ) -> None:
        """In the running effect and in the one fading out. Stores nothing."""
        for shown in virtual.shown_effects():
            now = shown
            for part, effect in list(shown.with_parts()):
                changes = settings_without_virtual(
                    effect.config_model(), effect.config.as_dict(), deleted_id
                )
                if changes:
                    now = self._change_settings(virtual, now, changes, part=part)

    def _reset_stored_settings_naming(
        self, deleted_id: VirtualId, entry: VirtualEntry
    ) -> None:
        changed = False
        for stored in (entry.effect, *entry.effects.values()):
            if stored is None:
                continue
            for effect_type, effect in effects_in(stored.type, stored):
                changes = self._ledfx.effects.stored_settings_without_virtual(
                    effect_type, effect.config, deleted_id
                )
                effect.config.update(changes)
                changed = changed or bool(changes)
        if changed:
            self._ledfx.events.fire_event(
                ResourceChangedEvent(Resource.VIRTUAL, entry.id)
            )

    def check_name(
        self,
        name: str,
        renamed: Virtual | None = None,
        *,
        loc: tuple[str | int, ...] = NAME_IN_CONFIG,
    ) -> None:
        """Conflict (at loc) when another virtual, or a device
        other than the virtual's own, is called name, ignoring case and
        surrounding spaces: a device holds its name even once its own
        virtual is renamed. renamed is the virtual being renamed, or None
        for a new one: it may keep its name or change its case, even when a
        config stored before names were unique gives another the same."""
        if renamed is None:
            ensure_unique_name("virtual", name, self._names(), loc=loc)
            ensure_unique_name("device", name, self._device_names(), loc=loc)
        elif not keeps_its_name(renamed.name, name):
            ensure_unique_name(
                "virtual", name, self._names(), exclude_id=renamed.id, loc=loc
            )
            ensure_unique_name(
                "device",
                name,
                self._device_names(leaving_out=renamed.is_device),
                loc=loc,
            )

    def check_name_for_device(self, name: str, own_virtual: Virtual | None) -> None:
        """Conflict when a virtual other than own_virtual is called name,
        which own_virtual's device is about to take. Unlike check_name, it
        refuses a name own_virtual already shares with another virtual: the
        device doesn't have it yet."""
        names = self._names()
        if own_virtual is not None:
            del names[own_virtual.id]
        ensure_unique_name("virtual", name, names)

    def _names(self) -> dict[str, str]:
        """Each virtual's name by its id."""
        return {virtual.id: virtual.name for virtual in self.values()}

    def _device_names(
        self, leaving_out: str | Literal[False] = False
    ) -> dict[str, str]:
        """The name of each device, and of each one being added, by its id,
        leaving out the device whose id is leaving_out (a virtual's
        is_device: False for a user virtual)."""
        return {
            device_id: name
            for device_id, name in self._ledfx.devices.names().items()
            if device_id != leaving_out
        }

    def _check_config(
        self, config: VirtualConfig, current: VirtualConfig | None
    ) -> None:
        """Invalid for a frequency range or a rotate that config sets wrongly.

        Only what differs from current is checked: v1 can store a rotate on
        one row, and changing something else must not be refused for it. With
        no current config (a new virtual) everything is checked."""
        self._check_frequency(config, current)
        if (
            (
                current is None
                or (config.rotate, config.rows) != (current.rotate, current.rows)
            )
            and config.rotate != 0
            and config.rows <= 1
        ):
            # Blame rows when only rows changed (the rotate was stored).
            stored = current is not None and config.rotate == current.rotate
            field = "rows" if stored else "rotate"
            raise Invalid(ROTATE_WITHOUT_ROWS, loc=("body", "config", field))

    def _check_frequency(
        self, config: VirtualConfig, current: VirtualConfig | None
    ) -> None:
        """Invalid for a frequency range that config sets to min >= max (a
        new virtual, current None, is always checked)."""
        if (
            current is None
            or (config.frequency_min, config.frequency_max)
            != (current.frequency_min, current.frequency_max)
        ) and config.frequency_min >= config.frequency_max:
            raise Invalid(
                LOWEST_FREQUENCY_TOO_HIGH,
                loc=("body", "config", "frequency_min"),
                with_ids="frequency_min must be below frequency_max",
            )

    def _apply_config(self, virtual: Virtual, config: VirtualConfig) -> None:
        """Apply config as it is; callers check request input first. With
        global_transitions, a new transition is shared to every other
        virtual."""
        old = virtual.config
        transition_changed = (config.transition_mode, config.transition_time) != (
            old.transition_mode,
            old.transition_time,
        )
        if transition_changed and self._ledfx.config.global_transitions:
            self._share_transition(virtual, config)
        virtual.replace_config(config)

    def _share_transition(self, changed: Virtual, config: VirtualConfig) -> None:
        """global_transitions: every other virtual takes config's transition."""
        for virtual in self.values():
            if virtual is not changed:
                virtual.take_transition(config.transition_mode, config.transition_time)

    def _check_segments(
        self, segments: Sequence[Segment], current: Sequence[Sequence[object]] = ()
    ) -> None:
        """Invalid for a segment on an unknown device or outside its pixels
        (see segment_problem), and for a gap that ends before it starts or
        takes the virtual's gaps past MAX_GAP_PIXELS. One of the virtual's
        current segments may stay as it is when its device is missing."""
        devices = self._ledfx.devices
        may_stay = [
            segment for segment in current if devices.get(str(segment[0])) is None
        ]
        gap_pixels = 0
        for index, segment in enumerate(segments):
            loc = ("body", "segments", index)
            problem = segment_problem(
                devices, segment.device_id, segment.start, segment.end, loc=loc
            )
            if list(segment) in may_stay:
                may_stay.remove(list(segment))
                problem = None
            if is_gap(segment.device_id):
                gap_pixels += segment.end - segment.start + 1
                if segment.start > segment.end:
                    problem = Invalid(START_AFTER_END, loc=(*loc, "start"))
                elif gap_pixels > MAX_GAP_PIXELS:
                    raise Invalid(
                        Message(
                            "light_gaps_too_long",
                            "A light's gaps can cover at most {most} LEDs",
                            most=MAX_GAP_PIXELS,
                        ),
                        loc=(*loc, "end"),
                        with_ids=f"a virtual's gaps take at most {MAX_GAP_PIXELS} pixels",
                    )
            if problem is not None:
                raise problem

    def _apply_segments(self, virtual: Virtual, segments: Sequence[Segment]) -> None:
        """Apply segments as they are; callers check request input first."""
        # A pad pauses no other light. It is shown again if the new pixels are free.
        virtual.take_pad_off()
        if virtual.fades_out:
            virtual.active = False
        # A running virtual takes the new segments' pixels at once.
        pixels_to_take = segments if virtual.runs else []
        try:
            with self._making_way_for(virtual, pixels_to_take):
                # update_segments validates first and restores on a failure.
                virtual.update_segments(segments)
        except ValueError as err:
            raise Invalid(told_in(err), loc=("body", "segments")) from err
        entry = virtual.entry
        if entry is not None:
            entry.segments = virtual.segments
        self._store_those_off_for_good()
        self._take_draft_off_without_pixels(virtual)

    def _apply_active(self, virtual: Virtual, active: bool) -> None:
        """Activate or deactivate, all or nothing, in a config store
        transaction (patch's, when patch calls it), which saves.

        When it raises, the transaction puts the stored entry back; the
        running effect and the active flag are undone here."""
        old_active = virtual.active
        old_effect = virtual._active_effect
        temporary = self._temporary_effects.running_on(virtual)
        old_resume_active = temporary.resume_active if temporary else old_active
        old_off_because = temporary.off_because if temporary else None
        # A temporary effect that ends later leaves the virtual in this state.
        self._temporary_effects.set_resume_active(virtual, active)
        if not active:
            self._off_by_choice(virtual)
        with self._ledfx.config_store.transaction(virtuals=[virtual.id]):
            try:
                self._set_active(virtual, active)
            except Exception:
                try:
                    self._temporary_effects.set_resume_active(
                        virtual, old_resume_active, old_off_because
                    )
                    if virtual._active_effect is not old_effect:
                        virtual.clear_active_effect()
                        virtual._active_effect = old_effect
                    virtual.active = old_active
                except Exception:
                    _LOGGER.exception(
                        "Could not undo the activation of %s", virtual.log_name
                    )
                raise
            finally:
                # The undo may have paused the virtual again.
                self.check_and_deactivate_devices()
        if not active:
            self._draft_makes_way(virtual, LightLost.OFF)
        elif not old_active:
            self._draft_makes_way(virtual)

    def _set_active(self, virtual: Virtual, active: bool) -> None:
        effect = None
        if active and virtual.running_effect is None:
            # Restore the last effect; a stale stored config refuses here too.
            entry = virtual.entry
            last_effect = entry.last_effect if entry is not None else None
            effect_config = (
                virtual.get_effects_config(last_effect) if last_effect else None
            )
            if last_effect and effect_config:
                try:
                    effect = self._ledfx.effects.create(
                        ledfx=self._ledfx, type=last_effect, config=effect_config
                    )
                except ValidationError as err:
                    raise stale_stored(err) from err
                if effect is not None:
                    self._give_parts(effect, self.parts_as_last(virtual, last_effect))
        # Activating takes the virtual's pixels; pausing takes none.
        pixels_to_take = virtual.segments if active else []
        try:
            with self._making_way_for(virtual, pixels_to_take):
                if effect is not None:
                    self._swap_effect(virtual, effect)
                    # A normal effect replaces a temporary one.
                    self._temporary_effects.drop(virtual)
                if not self._fades_when_switched(virtual):
                    virtual.active = active
                elif active and not virtual.active:
                    virtual.fade_in()
                elif virtual.active and not active:
                    virtual.fade_out(then=self._stop_when_dark)
        except (ValueError, RuntimeError) as err:  # the virtual cannot run
            if effect is not None:
                self._discard_refused(virtual, effect)
            raise Conflict(_why_it_cannot_run(virtual, err), with_ids=str(err)) from err
        if effect is not None:
            virtual.update_effect_config(effect)
        entry = virtual.entry
        if entry is not None:
            entry.active = virtual.active
        self._store_those_off_for_good()

    def _fades_when_switched(self, virtual: Virtual) -> bool:
        """Whether virtual fades when somebody switches it on or off. Not if a light
        that stops is to keep its last picture, nor while nothing shows."""
        devices = self._ledfx.devices
        return (
            virtual.has_transition
            and self._ledfx.config.flush_on_deactivate
            and not (self._paused or devices.lights_off or devices.lights_let_go)
            and not self._changes_cut(virtual)
        )

    def hide_fades_out(self) -> None:
        """The lights show nothing for a while: one that is off must not come back
        after that, for the rest of its fade."""
        assert_loop_thread(self._ledfx.loop)
        for virtual in self.values():
            virtual.hide_fade_out()

    def _stop_when_dark(self, virtual: Virtual) -> None:
        """A virtual that was switched off has faded out: stop it, and turn off the
        devices it leaves unused."""
        with self._ledfx.events.automated():
            virtual.deactivate()
        self.check_and_deactivate_devices()

    def set_dmx_paused(self, virtual_id: VirtualId, paused: bool) -> Virtual:
        """Mute DMX Input on a virtual, or unmute it, and store that. Raises
        NotFound."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        virtual = self.get_or_raise(virtual_id)
        if virtual.is_dmx_paused() == paused:
            return virtual
        virtual.set_dmx_paused(paused)
        entry = virtual.entry
        if entry is not None:
            entry.dmx_paused = paused
        self._ledfx.config_store.request_save()
        self._ledfx.events.fire_event(
            ResourceChangedEvent(Resource.VIRTUAL, virtual_id)
        )
        return virtual

    # ---- the running effect ------------------------------------------------

    def set_effect(
        self,
        virtual_id: VirtualId,
        type_id: str,
        config: PluginConfig | None,
        *,
        parts: Mapping[str, EffectPart] | None = None,
        fallback: float | None = None,
        transition: bool | None = None,
        store: bool = True,
        goes_on_from: "BuiltEffect | None" = None,
    ) -> Virtual:
        """Start an effect; config None restores the type's stored config.

        parts are the effects that it runs itself. None, for a caller that knows
        nothing of them: those that the type had last on this virtual.

        config is already checked by the caller; a config the type's model
        refuses is Invalid at body.config.<field>. With fallback (seconds) the
        current effect comes back afterwards. Raises Invalid for an
        unregistered type, Conflict for a fallback on a virtual that is
        streamed to or for a stored config that no longer validates, and
        EffectRejected when the virtual cannot run the effect. Every check
        runs before an effect is created. transition is whether the virtual's
        transition is shown, with fallback also when the current effect comes back;
        None shows it only without fallback. With store False the effect only
        runs: nothing is stored or saved, so a restart brings back the stored
        effect. A built effect draws on from where goes_on_from is, and takes over the
        effects of LedFx in it. When that raises, call goes_on_from.goes_on_itself.
        """
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        virtual = self.get_or_raise(virtual_id)
        self._ensure_type(type_id)
        if config is not None:
            self._check_effect_config(type_id, config)
        if parts is not None:
            parts = self._ledfx.effects.checked_parts(type_id, parts)
        if fallback is not None and virtual.streaming:
            raise _streamed_to(virtual)
        somebody_chose = parts is not None
        if parts is None:
            parts = self.parts_as_last(virtual, type_id)
        if config is None:
            config = self._stored_config(virtual, type_id)
        effect = self._create_effect(type_id, config, parts)
        if somebody_chose:
            effect.chosen_places = effect.PARTS
        if goes_on_from is not None and isinstance(effect, BuiltEffect):
            effect.take_over_from(goes_on_from)
        self._start_effect(
            virtual, effect, fallback, transition=transition, store=store
        )
        if store:
            self._ledfx.config_store.request_save()
        return virtual

    def bring_back_effect(
        self, virtual_id: VirtualId, previous: PreviousEffect, *, run: bool
    ) -> None:
        """Give a virtual the effect it had before something else took over for
        a while (a silence scene), and run it or leave it paused. Nothing is
        stored; a later change is, unless the effect ran unstored before too.
        Raises as set_effect does."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        virtual = self.get_or_raise(virtual_id)
        self._ensure_type(previous.type)
        self._put_effect_back(virtual, previous, run=run)
        self._temporary_effects.drop(virtual)

    def _put_effect_back(
        self,
        virtual: Virtual,
        previous: PreviousEffect,
        *,
        run: bool,
        transition: bool | None = None,
    ) -> Effect:
        """Give virtual the effect it had before. Paused, it takes no pixels:
        the virtuals running there run on. Raises EffectRejected."""
        effect = self._create_effect(previous.type, previous.config, previous.parts)
        try:
            if run:
                self._swap_effect(virtual, effect, transition=transition)
            else:
                virtual.active = False
                try:
                    virtual.set_effect(effect, transition=False, run=False)
                finally:
                    self.check_and_deactivate_devices()
        except (ValueError, RuntimeError) as err:
            self._discard_refused(virtual, effect)
            raise EffectRejected(effect, virtual, err) from err
        effect.runs_unstored = previous.runs_unstored
        return effect

    def patch_effect(
        self,
        virtual_id: VirtualId,
        patch: PluginConfig,
        *,
        type_id: str | None = None,
    ) -> Virtual:
        """Change some settings of the running effect.

        patch holds only the settings to change, already validated. A color
        change on an effect that blends colors restarts it, so the change
        transitions (see restarts_effect and, for the pause state,
        _start_effect). One that hangs is restarted by any change
        (_change_settings). type_id is the type the caller
        checked the patch against. Raises Conflict when no effect runs or
        another type runs (a fallback can end in between), Invalid when the
        effect refuses a value, and EffectRejected when the virtual refuses
        the restarted effect.
        """
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        virtual = self.get_or_raise(virtual_id)
        effect = self._running_effect(virtual, of_type=type_id)
        if restarts_effect(effect, patch):
            try:
                merged = effect.stored_config.with_values(**patch.as_dict())
            except ValidationError as err:
                raise RefusedSetting(err.errors()[0]) from err
            self._start_effect(
                virtual,
                self._create_effect(effect.type, merged, effect.to_store().parts),
                keep_active=True,
            )
        else:
            self._change_and_store(virtual, effect, patch)
        self._ledfx.config_store.request_save()
        return virtual

    def _change_and_store(
        self,
        virtual: Virtual,
        effect: Effect,
        patch: PluginConfig,
        *,
        part: str | None = None,
    ) -> None:
        """_change_settings as a client asked for it, of the running effect or of one of
        its parts. Raises Invalid when that refuses a value. The caller saves."""
        try:
            effect = self._change_settings(virtual, effect, patch.as_dict(), part=part)
        except ValidationError as err:
            raise RefusedSetting(err.errors()[0]) from err
        except (ValueError, RuntimeError) as err:
            raise Invalid(told_in(err), loc=("body", "config")) from err
        self._store_change(virtual, effect)

    def _store_change(self, virtual: Virtual, effect: Effect) -> None:
        """The running effect, or a part of it, has changed. The caller saves."""
        if self._temporary_effects.is_running(virtual):
            virtual.remember_settings(effect)
        else:
            virtual.update_effect_config(effect)
            self._store_that_it_runs(virtual)
            self._store_those_off_for_good()
        self._draft_makes_way(virtual)

    # ---- the parts of the running effect

    def running(
        self, virtual_id: VirtualId, name: str | None, *, of_type: str | None = None
    ) -> Effect:
        """The running effect, or what that runs itself in the place name
        (EffectWithParts).

        Raises Conflict when no effect runs or none is chosen there, and with of_type
        when one of another type is; and NotFound when the running effect has no such
        part."""
        virtual = self.get_or_raise(virtual_id)
        if name is None:
            return self._running_effect(virtual, of_type=of_type)
        part = self.effect_with_part(virtual_id, name).parts.get(name)
        if part is None:
            raise Conflict(
                Message(
                    "effect_part_not_chosen",
                    'No effect is chosen for the {part} of "{light}"',
                    part=name,
                    light=virtual.name,
                )
            )
        self._ensure_type_runs(virtual, part, of_type)
        return part

    def set_part(
        self, virtual_id: VirtualId, name: str, part: EffectPart | None
    ) -> Virtual:
        """Have the running effect run part itself in the place name, from its next
        frame on. None: have no part there.

        Raises Conflict when no effect runs, NotFound for a name it doesn't have, and
        Invalid for a part that the effect can't have or that doesn't start. Nothing
        changes then."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        virtual = self.get_or_raise(virtual_id)
        effect = self.effect_with_part(virtual_id, name)
        if (
            part is None
            and name not in effect.parts
            and name not in virtual.last_parts(effect.type)  # one that can't run now
        ):
            return virtual
        if part is not None:
            part = self._ledfx.effects.checked_part(effect.type, name, part)
        try:
            now = self._put_part(virtual, effect, name, part)
        except (ValueError, RuntimeError) as err:
            raise Invalid(told_in(err), loc=("body",)) from err
        now.chosen_places = {*now.chosen_places, name}
        self._store_change(virtual, now)
        self._ledfx.config_store.request_save()
        self._ledfx.events.fire_event(EffectUpdatedEvent(now.id, virtual.id))
        return virtual

    def patch_part(
        self,
        virtual_id: VirtualId,
        name: str,
        patch: PluginConfig,
        *,
        type_id: str | None = None,
    ) -> Virtual:
        """patch_effect for a part of the running effect. It never restarts."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        self.running(virtual_id, name, of_type=type_id)
        virtual = self.get_or_raise(virtual_id)
        effect = self._running_effect(virtual)
        self._change_and_store(virtual, effect, patch, part=name)
        self._ledfx.config_store.request_save()
        return virtual

    def effect_with_part(self, virtual_id: VirtualId, name: str) -> EffectWithParts:
        """The running effect, which can run another itself in the place name. Raises
        Conflict when none runs, and NotFound when it has no such part."""
        effect = self._running_effect(self.get_or_raise(virtual_id))
        if not isinstance(effect, EffectWithParts) or name not in effect.PARTS:
            raise NotFound("Part", name)
        return effect

    def _put_part(
        self,
        virtual: Virtual,
        effect: EffectWithParts,
        name: str,
        part: EffectPart | None,
    ) -> Effect:
        """EffectWithParts.put_part. Returns the effect that has it now: one that hangs
        is started anew, as with _change_settings. Stores nothing."""
        new = None if part is None else self._ledfx.effects.new_part(part)
        if virtual.try_to_put_part(effect, name, new):
            return effect
        stored = effect.to_store()
        stored.parts.pop(name, None)
        if part is not None:
            stored.parts[name] = part
        return self._start_anew(virtual, effect, stored)

    def _change_settings(
        self,
        virtual: Virtual,
        effect: Effect,
        changes: Mapping[str, object],
        *,
        part: str | None = None,
    ) -> Effect:
        """Change some settings of an effect that virtual shows, or of one of its
        parts, and return the effect that has them now. One that hangs is started anew
        with them. Stores nothing. Raises as Effect.update_config."""
        changing = effect if part is None else effect.parts[part]
        if virtual.try_to_change(changing, changes):
            if part is not None and not changing.is_active:  # it can't say so itself
                self._ledfx.events.fire_event(EffectUpdatedEvent(effect.id, virtual.id))
            return effect
        if effect is not virtual.running_effect:
            return effect  # it hangs as it fades out: a new effect ends that
        # Not with_values of its config: a saved effect that has just changed has
        # another model now.
        stored = effect.to_store()
        changed = stored if part is None else stored.parts[part]
        changed.config = {**changed.config, **changes}
        return self._start_anew(virtual, effect, stored)

    def _start_anew(
        self, virtual: Virtual, effect: Effect, stored: EffectEntry
    ) -> Effect:
        """Run stored in place of effect, which hangs, on a light that keeps its pause
        state and its temporary effect. Stores nothing."""
        anew = self._ledfx.effects.create(
            ledfx=self._ledfx, type=stored.type, config=stored.config
        )
        self._give_parts(anew, stored.parts)
        anew.runs_unstored = effect.runs_unstored
        try:
            virtual.set_effect(
                anew, transition=False, run=False, only_settings_change=True
            )
        except Exception:
            self._discard_refused(virtual, anew)
            raise
        self._temporary_effects.restarted(virtual, anew)
        return anew

    def randomize_effect(self, virtual_id: VirtualId) -> Virtual:
        """Random values for the running effect's settings (not brightness)."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        effect = self._running_effect(self.get_or_raise(virtual_id))
        model = self._ledfx.effects.get_class(effect.type).config_model()
        return self.patch_effect(
            virtual_id,
            PluginConfig.model_validate(randomize_effect_config(model, ["brightness"])),
        )

    def reset_effect(self, virtual_id: VirtualId) -> Virtual:
        """Restart the running effect with its default settings (a restart:
        see _start_effect). Its parts go on as they are."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        virtual = self.get_or_raise(virtual_id)
        effect = self._running_effect(virtual)
        defaults = self._defaults(effect.type)
        self._start_effect(
            virtual,
            self._create_effect(effect.type, defaults, effect.to_store().parts),
            keep_active=True,
        )
        self._ledfx.config_store.request_save()
        return virtual

    def _ensure_type(self, type_id: str) -> None:
        self._ledfx.effects.ensure_lights_can_run(type_id)

    def _defaults(self, type_id: str) -> PluginConfig:
        return self._ledfx.effects.validate_config(type_id, {})

    def _stored_config(self, virtual: Virtual, type_id: str) -> PluginConfig:
        """The config this virtual last used for the type; Conflict when it no
        longer validates (the stored field is the problem, not the request)."""
        try:
            return self._ledfx.effects.validate_config(
                type_id, virtual.get_effects_config(type_id)
            )
        except ValidationError as err:
            raise stale_stored(err) from err

    def _check_effect_config(self, type_id: str, config: PluginConfig) -> None:
        """Invalid when the type's model refuses config, before anything is
        created (the model is the one _create_effect builds the effect with)."""
        try:
            self._ledfx.effects.validate_config(type_id, config.as_dict())
        except ValidationError as err:
            raise RefusedSetting(err.errors()[0]) from err

    def parts_as_last(self, virtual: Virtual, type_id: str) -> Mapping[str, EffectPart]:
        """Those that the type has on virtual, or had last, without any that can't be
        used now."""
        assert_loop_thread(self._ledfx.loop)
        running = virtual.running_effect
        if running is not None and running.type == type_id:
            return running.to_store().parts
        return self._ledfx.effects.usable_parts(type_id, virtual.last_parts(type_id))

    def _create_effect(
        self, type_id: str, config: PluginConfig, parts: Mapping[str, EffectPart]
    ) -> Effect:
        """parts are checked already (EffectRegistry.checked_parts)."""
        try:
            effect = self._ledfx.effects.create(
                ledfx=self._ledfx, type=type_id, config=config
            )
        except ValidationError as err:
            raise RefusedSetting(err.errors()[0]) from err
        self._give_parts(effect, parts)
        return effect

    def _give_parts(self, effect: Effect, parts: Mapping[str, EffectPart]) -> None:
        """Give a new effect its parts. When one can't be made, the effect goes."""
        if not isinstance(effect, EffectWithParts):
            return
        try:
            for name, part in parts.items():
                effect.put_part(name, self._ledfx.effects.new_part(part))
        except Exception:
            self._ledfx.effects.destroy(effect.id)
            raise

    def clear_effect(self, virtual_id: VirtualId, *, store: bool = True) -> Virtual:
        """Stop the running effect (it stays in the history)."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        virtual = self.get_or_raise(virtual_id)
        self._stop_effect(virtual)
        self._off_by_choice(virtual)
        if store:
            entry = virtual.entry
            if entry is not None:
                entry.effect = None
            self._ledfx.config_store.request_save()
        self._draft_makes_way(virtual)
        return virtual

    def effect_history(self, virtual_id: VirtualId) -> list[tuple[str, EffectEntry]]:
        """The stored settings and parts of every effect type this virtual has run.

        A type may be unregistered (its plugin is gone), so each has every stored
        key."""
        entry = self.get_or_raise(virtual_id).entry
        if entry is None:
            return []
        return list(entry.effects.items())

    def remember_settings(
        self, virtual_id: VirtualId, type_id: str, settings: Mapping[str, object]
    ) -> None:
        """Store what a virtual, if it is still there, starts an effect type with once
        somebody chooses it. Settings left out take their defaults."""
        assert_loop_thread(self._ledfx.loop)
        virtual = self.get(virtual_id)
        if virtual is None or virtual.entry is None:
            return
        config = self._ledfx.effects.validate_config(type_id, settings).as_dict()
        virtual.entry.effects[type_id] = EffectEntry(type=type_id, config=config)
        self._ledfx.config_store.request_save()

    def delete_effect_history(self, virtual_id: VirtualId, type_id: str) -> None:
        """Forget an effect type's stored config, stopping it if it runs.

        NotFound for a type the virtual has neither stored nor running. A
        failure to stop the effect propagates and nothing is forgotten."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        virtual = self.get_or_raise(virtual_id)
        entry = virtual.entry
        effect = virtual.running_effect
        running = effect is not None and effect.type == type_id
        if not running and (entry is None or type_id not in entry.effects):
            raise NotFound("Effect", type_id)
        _LOGGER.info(
            "Deleting effect %s for virtual %s from effects",
            type_id,
            self.log_name(virtual_id),
        )
        if running:
            self._stop_effect(virtual)
            self._off_by_choice(virtual)
            self._draft_makes_way(virtual)
            if entry is not None:
                entry.effect = None
        if entry is not None:
            entry.effects.pop(type_id, None)
        self._ledfx.config_store.request_save()
        self._ledfx.events.fire_event(
            ResourceChangedEvent(Resource.VIRTUAL, virtual.id)
        )

    def fire_fallback(self, virtual_id: VirtualId) -> None:
        """End a temporary effect now (runtime only, allowed in safe mode)."""
        assert_loop_thread(self._ledfx.loop)
        _LOGGER.info("Fire fallback for virtual %s", self.log_name(virtual_id))
        virtual = self.get_or_raise(virtual_id)
        self._temporary_effects.end(virtual)
        self._draft_makes_way(virtual)

    def _swap_effect(
        self, virtual: Virtual, effect: Effect, *, transition: bool | None = None
    ) -> list[Virtual]:
        """Run effect on virtual: the one place the manager swaps effects
        in. It cuts in if transition is False, and under a draft. None: also while a
        temporary effect runs. Otherwise the virtual's transition settings apply. Returns the virtuals that are paused now,
        as it took their pixels. Raises what Virtual.set_effect raises."""
        # Starting an effect runs the virtual on its pixels.
        with self._making_way_for(virtual, virtual.segments) as paused:
            if transition is None:
                transition = not self._changes_cut(virtual)
            elif virtual.draft is not None:
                transition = False
            virtual.set_effect(effect, transition=transition)
        return [other for other in paused if not other.active]

    def _stop_effect(self, virtual: Virtual) -> None:
        """Stop virtual's running effect: the one place the manager clears
        effects. A temporary effect running there stops with no transition,
        as _swap_effect, and nothing comes back after it. Stores nothing."""
        if self._temporary_effects.is_running(virtual):
            self._fade_out_then_pause(virtual, transition=False)
            # A clear drops the temporary effect: nothing comes back.
            self._temporary_effects.drop(virtual)
        else:
            transition = not self._changes_cut(virtual)
            self._fade_out_then_pause(virtual, transition=transition)

    def _changes_cut(self, virtual: Virtual) -> bool:
        """Whether a change of virtual's effect has no transition: under a draft
        it would play once that is gone."""
        return self._temporary_effects.is_running(virtual) or virtual.draft is not None

    def _fade_out_then_pause(self, virtual: Virtual, *, transition: bool) -> None:
        """Clear virtual's effect, fading it out unless transition is False;
        once the fade is over, blank and pause the virtual
        (_pause_after_fade). A new effect before then cancels the pause."""
        virtual.clear_effect(transition=transition, then=self._pause_after_fade)
        if virtual.draft is not None:
            # At once: the virtuals that the draft displaced get their pixels back
            # when it leaves, which a clear can bring about.
            self._pause_after_fade(virtual)

    def _pause_after_fade(self, virtual: Virtual) -> None:
        """Blank and pause virtual, then turn off the devices it leaves unused."""
        virtual.clear_frame()
        self.check_and_deactivate_devices()

    def restore_after_temporary(
        self,
        virtual: Virtual,
        previous: PreviousEffect | None,
        resume_active: bool,
        off_because: OffBecause | None,
        *,
        transition: bool = False,
    ) -> None:
        """A temporary effect on virtual has ended (TemporaryEffects calls
        this, on the loop): bring back previous, the effect it replaced, or
        clear the virtual if nothing ran before it. The virtual runs if
        resume_active, unless another one has taken its pixels meanwhile: it
        takes none back. The temporary effect cuts out, unless transition asks
        for the virtual's own (TemporaryEffects has already let it go, so
        _swap_effect would not know). One that leaves the virtual off always cuts:
        those that it displaced get their pixels back at once. What it brings back is stored as the virtual's
        effect, unless it ran unstored before; the stored pause state is the
        user's, which a temporary effect leaves alone. off_because is why it was
        off before."""
        assert_loop_thread(self._ledfx.loop)
        with self._ledfx.config_store.transaction(virtuals=[virtual.id]):
            if previous is None or not resume_active:
                # One that took its pixels meanwhile is not why it is off now.
                self._set_why_off(virtual, off_because)
            if previous is None:
                virtual.clear_effect(transition=False, then=self._pause_after_fade)
                # At once: the virtuals it displaced get their pixels back.
                self._pause_after_fade(virtual)
                return
            pixels_are_free = not self.running_in_the_way_of(virtual)
            try:
                effect = self._put_effect_back(
                    virtual,
                    previous,
                    run=resume_active and pixels_are_free,
                    transition=transition,
                )
            except Exception as err:
                # The temporary effect still runs, and nothing else ends it.
                self._forget_why_off(virtual)
                virtual.clear_effect(transition=False, then=self._pause_after_fade)
                self._pause_after_fade(virtual)
                refused = isinstance(err, EffectRejected)
                _LOGGER.log(
                    logging.WARNING if refused else logging.ERROR,
                    "Virtual %s: could not bring back %s after its temporary "
                    "effect: %s",
                    virtual.log_name,
                    previous.type,
                    err,
                    exc_info=not refused,
                )
                return
            if not previous.runs_unstored:
                virtual.update_effect_config(effect)
                self._store_that_it_runs(virtual)

    def _start_effect(
        self,
        virtual: Virtual,
        effect: Effect,
        fallback: float | None = None,
        *,
        transition: bool | None = None,
        store: bool = True,
        keep_active: bool = False,
    ) -> None:
        """Run a freshly created effect on a virtual and store its config
        (unless store is False).

        Starting an effect makes the virtual active, and that is stored with
        the config, except for a fallback (temporary) effect, which stores
        nothing: its end brings back the previous effect and pause state.
        transition is as in set_effect.
        keep_active is for a restart of the running effect
        (a color patch, randomize, reset): the virtual keeps its pause state,
        at runtime and stored. A temporary effect stays one: its time runs on,
        and only its settings are remembered for its type.

        Raises EffectRejected (the effect unregistered) when the virtual
        refuses it, and then no temporary effect starts."""
        was_active = virtual.active
        # Read before the swap: once virtual runs, it is no longer displaced.
        was_displaced = self._temporary_effects.is_displaced(virtual)
        previous = effect_to_bring_back(virtual)
        off_because = virtual.off_because
        starts_temporary = fallback is not None
        if transition is None and starts_temporary:
            transition = False
        restarts_temporary = keep_active and self._temporary_effects.is_running(virtual)
        displaced: list[Virtual] = []
        try:
            if keep_active and not was_active:
                virtual.set_effect(effect, transition=False, run=False)
            else:
                displaced = self._swap_effect(virtual, effect, transition=transition)
        except (ValueError, RuntimeError) as err:
            self._discard_refused(virtual, effect)
            raise EffectRejected(effect, virtual, err) from err
        if fallback is not None:
            self._temporary_effects.start(
                virtual,
                effect,
                fallback,
                previous,
                resume_active=was_active or was_displaced,
                off_because=off_because,
                displaced=displaced,
                transition=transition is True,
            )
        elif restarts_temporary:
            self._temporary_effects.restarted(virtual, effect)
        else:
            self._temporary_effects.drop(virtual)
        # A temporary effect stores nothing: its end brings back what is
        # stored, effect and pause state.
        stores_effect = store and not starts_temporary and not restarts_temporary
        effect.runs_unstored = not stores_effect
        if stores_effect:
            virtual.update_effect_config(effect)
            if not keep_active and virtual.entry is not None:
                virtual.entry.active = virtual.active
            else:
                self._store_that_it_runs(virtual)
            self._store_those_off_for_good()
        elif restarts_temporary:
            virtual.remember_settings(effect)
        self._draft_makes_way(virtual)

    def _discard_refused(self, virtual: Virtual, effect: Effect) -> None:
        """Unregister a refused effect, unless the virtual already holds it
        (activate() failed after it was assigned)."""
        effects = self._ledfx.effects
        if effects.get(effect.id) is effect and virtual.active_effect is not effect:
            effects.destroy(effect.id)

    def running_effect(self, virtual_id: VirtualId) -> tuple[str, PluginConfig]:
        """The running effect's type and settings; Conflict when none runs."""
        effect = self._running_effect(self.get_or_raise(virtual_id))
        return effect.type, effect.config

    def running_effect_as_stored(
        self, virtual_id: VirtualId, *, of_type: str | None = None
    ) -> tuple[str, PluginConfig]:
        """As running_effect, with the settings as they are stored
        (Effect.stored_config). With of_type, also Conflict when an effect of
        another type runs."""
        effect = self._running_effect(self.get_or_raise(virtual_id), of_type=of_type)
        return effect.type, effect.stored_config

    def lasting_effect(self, virtual_id: VirtualId) -> PreviousEffect | None:
        """The effect a virtual runs, also while it is paused, with its settings
        as they are stored. While a temporary effect runs, the one that its end
        brings back. None when there is none."""
        virtual = self.get_or_raise(virtual_id)
        temporary = self._temporary_effects.running_on(virtual)
        if temporary is not None:
            return temporary.previous
        return effect_to_bring_back(virtual)

    def will_run(self, virtual_id: VirtualId) -> bool:
        """Whether a virtual runs now or, while temporary effects run, once
        they are over."""
        return self._temporary_effects.will_run(self.get_or_raise(virtual_id))

    def lasting_off_because(self, virtual_id: VirtualId) -> OffBecause | None:
        """For which other virtual this one is off, also once the temporary
        effects are over. None when it runs then, or is off for another reason."""
        assert_loop_thread(self._ledfx.loop)
        virtual = self.get_or_raise(virtual_id)
        temporary = self._temporary_effects.running_on(virtual)
        if temporary is not None and not temporary.resume_active:
            return temporary.off_because
        if self._temporary_effects.is_displaced(virtual):
            by = self._temporary_effects.lasting_in_the_way_of(virtual)
            return None if by is None else self._why_off(virtual, by)
        return virtual.off_because

    def stays_off(self, virtual: Virtual, by: Virtual) -> None:
        """What took virtual's pixels for a while is over, but by has some of them
        now (TemporaryEffects calls this)."""
        assert_loop_thread(self._ledfx.loop)
        self._set_why_off(virtual, self._why_off(virtual, by))
        self._store_those_off_for_good()

    def _running_effect(
        self, virtual: Virtual, *, of_type: str | None = None
    ) -> Effect:
        """The effect that a change of settings changes: while a temporary
        effect runs, that one. Raises Conflict when none runs, and with
        of_type when one of another type runs."""
        effect = virtual.running_effect
        if effect is None:
            raise runs_nothing(virtual)
        self._ensure_type_runs(virtual, effect, of_type)
        return effect

    @staticmethod
    def _ensure_type_runs(
        virtual: Virtual, effect: Effect, type_id: str | None
    ) -> None:
        """Raise Conflict when effect, which virtual runs, is of another type."""
        if type_id is not None and effect.type != type_id:
            raise Conflict(
                Message(
                    "light_runs_other_effect",
                    '"{light}" is running {running}, not {sent}',
                    light=virtual.name,
                    running=effect.type,
                    sent=type_id,
                )
            )

    # ---- drafts --------------------------------------------------------------

    def show_draft(
        self,
        virtual_id: VirtualId,
        draft: "BuiltEffect",
        on_lost: Callable[[LightLost], None],
    ) -> None:
        """Show draft on a light in place of its effect, until end_draft. Runtime
        only, so allowed in safe mode, and nothing that is stored or told of the
        light changes. on_lost is called when it has to leave the light before that:
        a person operates the light, or something else gets its pixels. What LedFx
        starts by itself, such as a playlist's next scene, runs unseen under it.

        Raises NotFound, and Conflict for a light that is streamed to or can't
        run."""
        assert_loop_thread(self._ledfx.loop)
        virtual = self.can_show_draft(virtual_id)
        tell_draft_before = self._on_draft_lost.pop(virtual_id, None)
        try:
            with self._making_way_for(virtual, virtual.segments):
                virtual.show_draft(draft)
        except Exception as err:
            self._take_draft_off(virtual)
            if isinstance(err, (ValueError, RuntimeError)):
                raise Conflict(
                    _why_it_cannot_run(virtual, err), with_ids=str(err)
                ) from err
            raise
        finally:
            if tell_draft_before is not None:
                tell_draft_before(LightLost.OTHER_DRAFT)
        self._on_draft_lost[virtual_id] = on_lost
        self.ask_for_light()
        self._ledfx.events.fire_event(
            ResourceChangedEvent(Resource.VIRTUAL, virtual_id)
        )

    def can_show_draft(self, virtual_id: VirtualId) -> Virtual:
        """The light, if it can show a draft now. Raises as show_draft does."""
        assert_loop_thread(self._ledfx.loop)
        virtual = self.get_or_raise(virtual_id)
        if virtual.streaming:
            raise _streamed_to(virtual)
        if virtual.pixel_count == 0:
            raise Conflict(
                Message(
                    "light_without_pixels",
                    '"{light}" has no LEDs',
                    light=virtual.name,
                )
            )
        if all(is_gap(segment[0]) for segment in virtual.segments):
            raise Conflict(
                Message(
                    "light_without_lamps",
                    '"{light}" has no LED that can light up',
                    light=virtual.name,
                )
            )
        if not virtual._devices:
            raise Conflict(
                Message(
                    "light_without_devices",
                    'LedFx doesn\'t have the devices that "{light}" uses',
                    light=virtual.name,
                )
            )
        return virtual

    def is_switched_off(self, virtual_id: VirtualId) -> bool:
        """Whether somebody paused the light, or another one took its pixels for
        good: it has an effect that doesn't run. A light that has none isn't."""
        assert_loop_thread(self._ledfx.loop)
        virtual = self.get_or_raise(virtual_id)
        return (
            not virtual.active
            and virtual.running_effect is not None
            and not self._temporary_effects.is_displaced(virtual)
        )

    def end_draft(self, virtual_id: VirtualId, draft: "BuiltEffect") -> None:
        """Take draft off a light, which shows its own effect again. Does nothing
        when the light doesn't show it."""
        assert_loop_thread(self._ledfx.loop)
        virtual = self.get(virtual_id)
        if virtual is not None and virtual.draft is draft:
            self._on_draft_lost.pop(virtual_id, None)
            self._take_draft_off(virtual)

    def _draft_makes_way(
        self, virtual: Virtual, reason: LightLost = LightLost.EFFECT
    ) -> None:
        """virtual was operated. The draft it shows leaves if a person did that."""
        if not is_automated():
            self._take_draft_from(virtual, reason)

    def _take_draft_from(self, virtual: Virtual, reason: LightLost) -> None:
        """Take the draft that virtual shows off, if any, and tell its owner."""
        on_lost = self._on_draft_lost.pop(VirtualId(virtual.id), None)
        self._take_draft_off(virtual)
        if on_lost is not None:
            on_lost(reason)

    def _take_draft_off(self, virtual: Virtual) -> None:
        if virtual.draft is None:
            return
        with self.turning_devices_off_afterwards():
            virtual.take_draft_off()
            self._temporary_effects.put_back_displaced_by(virtual)
        self._ledfx.events.fire_event(
            ResourceChangedEvent(Resource.VIRTUAL, virtual.id)
        )

    def _take_draft_off_without_pixels(self, virtual: Virtual) -> None:
        if not virtual._devices:
            self._take_draft_from(virtual, LightLost.GONE)

    # ---- pads on lights without an effect --------------------------------------

    def follow_pads(self) -> None:
        """A pad of a venue was pressed or released, or its lights changed: those
        without an effect show it, or go dark. Runtime only."""
        assert_loop_thread(self._ledfx.loop)
        if self._show_pads():
            self.check_and_deactivate_devices()

    def hold_pads_back(self, held_back: bool) -> None:
        """Light nothing with a pad alone while a silence keeps the lights dark, or
        show the pads that are on by then. Runtime only."""
        assert_loop_thread(self._ledfx.loop)
        self._holds_pads_back = held_back
        self.follow_pads()
        self._ledfx.derived_changes.look_soon()  # it is why a pad isn't shown

    def _show_pads(self) -> bool:
        """Show the pads that are on, on the lights without an effect whose pixels no
        other light has, and take them off all others. Returns whether a light
        changed."""
        changed = False
        for virtual in self.values():
            if virtual.shows_pad_only and (
                not self._is_for_its_pad(virtual)
                or self._virtuals_in_the_way(virtual, virtual.segments)
            ):
                virtual.take_pad_off()
                changed = True
        for virtual in self.values():
            if (
                not virtual.runs
                and self._is_for_its_pad(virtual)
                and not self._virtuals_in_the_way(virtual, virtual.segments)
            ):
                virtual.show_pad()
                changed = True
        return changed

    def _is_for_its_pad(self, virtual: Virtual) -> bool:
        """Whether virtual has nothing to show but the pad that is on in its venue. A
        DMX mapping can give it a color too, which lights nothing by itself."""
        entry = virtual.entry
        return (
            virtual.color_override is not None
            and not self._retired
            and not self._holds_pads_back
            and not virtual.active
            and virtual.draft is None
            and virtual.running_effect is None
            # One that is only stored was blanked, or a silence scene cleared it.
            and (entry is None or entry.effect is None)
            and self._ledfx.venues.shown_on(virtual.id) is not None
            and _has_pixels(virtual)
        )

    def why_pad_is_not_shown(self, virtual_id: VirtualId) -> PadNotShown | None:
        """Why a light doesn't show the pad that is on in its venue. None when it
        does."""
        assert_loop_thread(self._ledfx.loop)
        virtual = self.get_or_raise(virtual_id)
        shown = self._ledfx.venues.shown_on(virtual_id)
        if shown is None:
            return None  # no pad is on
        if virtual.color_override is None:
            return PadNotShown.DMX_PAUSED
        if not _has_pixels(virtual):
            return PadNotShown.NO_PIXELS  # it can be on all the same
        if virtual.runs:
            if virtual.draft is not None:
                return PadNotShown.DRAFT
            if virtual.gets_color_from_dmx:
                return PadNotShown.DMX_COLOR
            if virtual.color_override != shown:
                # It still shows the pad that somebody pressed before the desk.
                return PadNotShown.DMX_PAUSED
            return None
        if self._holds_pads_back:
            return PadNotShown.SILENCE
        if self._virtuals_in_the_way(virtual, virtual.segments):
            return PadNotShown.PIXELS_IN_USE
        return PadNotShown.SWITCHED_OFF

    # ---- bulk actions and tools --------------------------------------------

    def is_config_read_only(self) -> bool:
        """Return whether safe mode prevents virtual configuration changes."""
        return self._ledfx.config_store.read_only

    def clear_all_effects(self, virtual_ids: Sequence[VirtualId] | None = None) -> None:
        """Blank the output of every virtual, or of those listed (runtime only:
        the stored effects come back on restart). Raises NotFound for an
        unknown id, before anything is cleared."""
        assert_loop_thread(self._ledfx.loop)
        self.ensure_known(virtual_ids)
        try:
            for virtual in self.values():
                if virtual_ids is None or virtual.id in virtual_ids:
                    self._off_by_choice(virtual)
                    virtual.clear_frame()
                    self._draft_makes_way(virtual)
        finally:
            # Also when one clear raises: those cleared before it are paused.
            self.check_and_deactivate_devices()

    def apply_global_config(
        self,
        update: GlobalEffectUpdate,
        virtual_ids: Sequence[VirtualId] | None = None,
        *,
        automatic: bool = False,
    ) -> ApplyConfigResult:
        """Write the given settings into every running effect that has them.

        Returns the counts: skipped effects have none of the settings, failed
        ones refused them.
        A gradient also sets the colors sampled from it, except those given.
        One given by its id or name stays linked to the lights; the sampled
        colors are values. Raises NotFound for an unknown id.
        automatic: LedFx does it by itself, so effects whose gradient a person
        picked are skipped.
        """
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        self.ensure_known(virtual_ids)
        given = {
            field.name: getattr(update, field.name)
            for field in fields(update)
            if getattr(update, field.name) is not None
        }
        color = update.background_color
        if (
            color is not None
            and is_id(IdKind.COLOR, color)
            and self._ledfx.palette.colors.get(color) is None
        ):
            raise UnknownId("color", color, loc=("body", "background_color"))
        changes: dict[str, object] = {}
        for key, value in given.items():
            if key != "gradient":
                changes[key] = value
                continue
            gradients = self._ledfx.palette.gradients
            saved = gradients.get(value) or gradients.named(value.strip())
            try:
                changes.update(
                    build_gradient_config(
                        value if saved is None else saved.value,
                        gradients.values_by_name(),
                        skip_keys=set(given),
                    )
                )
            except ValueError as err:
                raise Invalid(told_in(err), loc=("body", "gradient")) from err
            if saved is not None:
                changes["gradient"] = saved.id
        result = _apply_to_running_effects(
            self._ledfx.drawing.in_turns(self.values()),
            changes,
            self._change_settings,
            target_ids=virtual_ids,
            automatic=automatic,
        )
        if result.updated > 0:
            self._ledfx.config_store.request_save()
        for virtual in self.values():
            if virtual_ids is None or virtual.id in virtual_ids:
                self._draft_makes_way(virtual)
        return result

    def set_effect_all(
        self,
        type_id: str,
        config: PluginConfig | None,
        virtual_ids: Sequence[VirtualId] | None = None,
        *,
        parts: Mapping[str, EffectPart] | None = None,
        parts_on: Mapping[VirtualId, Mapping[str, EffectPart]] | None = None,
        fallback: float | None = None,
    ) -> SetEffectAllResult:
        """Start one effect on every virtual, or on those listed (config None:
        the defaults; otherwise already validated by the type's model). parts_on has
        the parts for single virtuals, and parts those for the others. Without either,
        a virtual keeps those that the type had there last.

        Raises Invalid for an unregistered type and NotFound for an unknown id,
        both before any virtual changes. A repeated id is applied once. With a
        fallback, streamed-to virtuals are blocked; virtuals that refuse the
        effect failed.
        """
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        ids = list(
            dict.fromkeys(self._virtuals if virtual_ids is None else virtual_ids)
        )
        self.ensure_known(ids)
        self._ensure_type(type_id)
        if config is None:
            config = self._defaults(type_id)
        check = self._ledfx.effects.checked_parts
        if parts is not None:
            parts = check(type_id, parts)
        checked_on = {
            virtual_id: check(type_id, own)
            for virtual_id, own in (parts_on or {}).items()
        }
        applied = blocked = failed = 0
        for virtual_id in ids:
            virtual = self._virtuals[virtual_id]
            if fallback is not None and virtual.streaming:
                _LOGGER.debug(
                    "Skipping virtual %s: streaming active and fallback provided",
                    self.log_name(virtual_id),
                )
                blocked += 1
                continue
            chosen = checked_on.get(virtual_id, parts)
            try:
                effect = self._create_effect(
                    type_id,
                    config,
                    self.parts_as_last(virtual, type_id) if chosen is None else chosen,
                )
                if chosen is not None:
                    effect.chosen_places = effect.PARTS
                self._start_effect(virtual, effect, fallback)
                applied += 1
            except EffectRejected as err:
                _LOGGER.warning(
                    "Unable to set effect on virtual %s: %s",
                    self.log_name(virtual_id),
                    err,
                )
                failed += 1
        if applied > 0:
            self._ledfx.config_store.request_save()
        return SetEffectAllResult(applied, blocked, failed)

    def oneshot(self, virtual_id: VirtualId | None, params: OneshotParams) -> None:
        """Flash one virtual (Conflict if it is not active, or already runs
        MAX_ONESHOTS_PER_VIRTUAL flashes), or every active one that has room."""
        assert_loop_thread(self._ledfx.loop)
        if virtual_id is None:
            for virtual in self.values():
                virtual.add_oneshot(new_flash(params))
            self.ask_for_light()
            return
        virtual = self.get_or_raise(virtual_id)
        if not virtual.active:
            raise Conflict(
                Message(
                    "light_not_active", '"{light}" is not active', light=virtual.name
                ),
                with_ids=f"Virtual {virtual_id} is not active",
            )
        if virtual.add_oneshot(new_flash(params)) is False:
            raise Conflict(
                Message(
                    "too_many_flashes",
                    '"{light}" is already running {most} flashes',
                    light=virtual.name,
                    most=MAX_ONESHOTS_PER_VIRTUAL,
                ),
                with_ids=f"Virtual {virtual_id} already runs "
                f"{MAX_ONESHOTS_PER_VIRTUAL} flashes",
            )
        self.ask_for_light()

    def ask_for_light(self) -> None:
        """Take the lights back if the silence let go of them: somebody asks to
        see something."""
        assert_loop_thread(self._ledfx.loop)
        if self._ledfx.silence_scene is not None:
            self._ledfx.silence_scene.someone_asks_for_light()

    def clear_oneshots(self, virtual_id: VirtualId | None) -> bool:
        """End the flashes on one virtual or all; False if none were running."""
        assert_loop_thread(self._ledfx.loop)
        virtuals = (
            self.values() if virtual_id is None else [self.get_or_raise(virtual_id)]
        )
        found = False
        for virtual in virtuals:
            # A copy, as the drawing thread drops those that have ended.
            for oneshot in list(virtual.oneshots):
                if isinstance(oneshot, Flash):
                    oneshot.active = False
                    found = True
        return found

    def force_color(self, virtual_id: VirtualId | None, color: str) -> None:
        """Fill one virtual, or every device's own virtual, with a color."""
        assert_loop_thread(self._ledfx.loop)
        target = None if virtual_id is None else self.get_or_raise(virtual_id)
        try:
            rgb = parse_color(validate_color(color))
        except ValueError as err:
            raise Invalid(told_in(err), loc=("body", "color")) from err
        self.ask_for_light()
        if target is not None:
            target.force_frame(rgb)
            return
        for device in self._ledfx.devices.values():
            own_virtual = self.own_virtual(device.id)
            if own_virtual is not None:
                own_virtual.force_frame(rgb)

    def set_calibration(
        self,
        virtual_id: VirtualId,
        enabled: bool,
        *,
        duration_s: float | None = None,
    ) -> None:
        """Calibration mode, where highlights are allowed (runtime only). It
        ends after duration_s seconds, or lasts (None, as v1 has it)."""
        assert_loop_thread(self._ledfx.loop)
        self.get_or_raise(virtual_id).set_calibration(enabled, duration_s=duration_s)

    def set_highlight(self, virtual_id: VirtualId, h: Highlight | None) -> None:
        """Light a device's pixel range on a calibrating virtual (None: off).

        Raises Conflict when the virtual is not calibrating, Invalid for an
        unknown device or a range past its end; a refused highlight changes
        nothing. None turns the highlight off, calibrating or not."""
        assert_loop_thread(self._ledfx.loop)
        virtual = self.get_or_raise(virtual_id)
        if h is None:
            virtual.clear_highlight()
        else:
            virtual.set_highlight(h)

    def copy_effect(
        self, virtual_id: VirtualId, targets: Sequence[VirtualId]
    ) -> dict[str, Told]:
        """Start the source's effect, with its settings and parts, on each target.
        Answers why, by id, for each target that refused it; the others run it.

        Raises NotFound for an unknown target before anything starts, and
        Conflict if the source runs nothing. A repeated target is copied to
        once."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        virtual = self.get_or_raise(virtual_id)
        source = virtual.running_effect
        self.ensure_known(targets)
        if source is None:
            raise runs_nothing(virtual)
        not_set: dict[str, Told] = {}
        target_ids = list(dict.fromkeys(targets))  # a repeated target once
        for target_id in target_ids:
            try:
                effect = self._create_effect(
                    source.type, source.stored_config, source.to_store().parts
                )
                effect.chosen_places = effect.PARTS
                self._start_effect(self._virtuals[target_id], effect)
            except EffectRejected as err:
                _LOGGER.warning(
                    "Unable to copy effect to virtual %s: %s",
                    self.log_name(target_id),
                    err,
                )
                not_set[target_id] = err.told
        if len(not_set) < len(target_ids):
            self._ledfx.config_store.request_save()
        return not_set

    def _new_id(self) -> VirtualId:
        return VirtualId(new_id(IdKind.VIRTUAL, self._virtuals))

    def ids(self) -> list[VirtualId]:
        """The ids of the virtuals, in the order they were added."""
        return list(self._virtuals)

    def names(self) -> list[str]:
        """The names of the virtuals, in the order of ids()."""
        return [virtual.name for virtual in self._virtuals.values()]

    def enum_source(self) -> EnumSource:
        """These virtuals as the choices of a setting that names a virtual
        (radial's source_virtual, blender's mask), as the legacy /api/schema
        lists them. An API write may name only one of them, or none (""). The
        core registers it as the "virtuals" enum source."""
        return EnumSource(
            options=self.ids, names=self.names, validate=LiveIds("virtual", self.ids)
        )

    @contextmanager
    def _making_way_for(
        self, virtual: Virtual, segments: Sequence[Segment]
    ) -> Generator[Sequence[Virtual], None, None]:
        """Around a step that runs virtual on segments (starts it, or gives
        a running virtual new ones; pass no segments for a step that takes
        no pixels).

        Before the step, the virtuals in its way pause, so no frame mixes
        theirs with virtual's: those it gives the step. If the step raises and
        leaves virtual not running, they run again. Those that stay paused run
        again at the end of virtual's temporary effect, if one runs there.
        After the step, the devices no running virtual uses turn off."""
        paused = self._pause_virtuals_in_the_way(virtual, segments)
        try:
            yield paused
        finally:
            self._resume_unless_still_in_the_way(virtual, paused)
            displaced = [other for other in paused if not other.active]
            self._temporary_effects.add_displaced(virtual, displaced)
            for other in displaced:
                self._note_why_off(other, virtual)
            if virtual.active:
                self._temporary_effects.no_longer_displaced(virtual)
            self.check_and_deactivate_devices()

    def _note_why_off(self, off: Virtual, by: Virtual) -> None:
        """off has just been switched off for by."""
        off_because = self._why_off(off, by)
        if off_because is None:
            return
        off.off_because = off_because
        for noted in self._noting:
            noted.append(off)

    def _why_off(self, off: Virtual, by: Virtual) -> OffBecause | None:
        """None when off showed nothing any more: its effect was fading out."""
        if off.running_effect is None:
            return None
        reason = "same_leds" if self._share_pixels(off, by) else "same_device"
        return OffBecause(off.id, by.id, reason)

    def _share_pixels(self, one: Virtual, other: Virtual) -> bool:
        """Whether their segments share a pixel of a device, whatever runs."""
        ranges_of_one = self._pixel_ranges_by_device(one.segments)
        return any(
            start <= other_end and other_start <= end
            for device, pixel_ranges in self._pixel_ranges_on_hardware(other.segments)
            for other_start, other_end in pixel_ranges
            for start, end in ranges_of_one.get(device.id, [])
        )

    def store_which_run(self) -> None:
        """A silence has put back what was lit before it, one light after the
        other: store which of them run after a restart."""
        assert_loop_thread(self._ledfx.loop)
        for virtual in self.values():
            self._store_that_it_runs(virtual)
        self._store_those_off_for_good()

    def _store_those_off_for_good(self) -> None:
        """Store the virtuals that are off for another one as off: at a restart
        they would start again, also if that one is off by then. Those that are off
        only for a while, or for an effect that a restart forgets, stay as they
        are."""
        for virtual in self.values():
            if virtual.off_because is None:
                continue
            entry = virtual.entry
            if virtual.active or entry is None or entry.active is False:
                continue
            if self._off_for_a_stored_light(virtual):
                entry.active = False
                self._ledfx.config_store.request_save()

    def _off_for_a_stored_light(self, virtual: Virtual) -> bool:
        """Whether another light with a stored effect has virtual's place: either
        the one that put it out, or one that took those pixels since."""
        off_because = self.lasting_off_because(virtual.id)
        if off_because is not None:
            shown_instead = self.lasting_effect(VirtualId(off_because.by_virtual_id))
            if shown_instead is not None and not shown_instead.runs_unstored:
                return True
        return any(
            self._runs_stored(other) for other in self.running_in_the_way_of(virtual)
        )

    def _runs_stored(self, virtual: Virtual) -> bool:
        """Whether virtual runs a stored effect for good (not only a temporary
        effect, a draft, or an unstored effect)."""
        entry = virtual.entry
        if entry is None or entry.active is False:
            return False  # a restart doesn't start it
        if not self._temporary_effects.will_run(virtual):
            return False
        shown = self.lasting_effect(virtual.id)
        return shown is not None and not shown.runs_unstored

    def _find_why_off(self, virtual: Virtual) -> None:
        """After a restart, the one that has the place of a virtual that is off is
        why, whoever switched it off before."""
        in_the_way = [] if virtual.active else self.running_in_the_way_of(virtual)
        if in_the_way and virtual.off_because is None:
            virtual.off_because = self._why_off(virtual, in_the_way[0])

    def _store_that_it_runs(self, virtual: Virtual) -> None:
        """If it does. It can run again by itself, and still be stored as off for
        another virtual (_store_those_off_for_good)."""
        effect, entry = virtual.running_effect, virtual.entry
        if not virtual.active or effect is None or effect.runs_unstored:
            return
        if entry is not None and entry.active is False:
            entry.active = True
            self._ledfx.config_store.request_save()

    def _off_by_choice(self, virtual: Virtual) -> None:
        """Somebody switched virtual off, or stopped its effect. Then it doesn't
        come back when a temporary effect ends, and no other virtual is why it
        is off."""
        self._temporary_effects.no_longer_displaced(virtual)
        self._forget_why_off(virtual)

    def _forget_why_off(self, virtual: Virtual) -> None:
        self._set_why_off(virtual, None)

    def _set_why_off(self, virtual: Virtual, off_because: OffBecause | None) -> None:
        """None also when the other virtual is gone by now."""
        if off_because and off_because.by_virtual_id not in self._virtuals:
            off_because = None
        if virtual.off_because == off_because:
            return
        virtual.off_because = off_because
        self._ledfx.events.fire_event(
            ResourceChangedEvent(Resource.VIRTUAL, virtual.id)
        )

    @contextmanager
    def noting_switched_off(self) -> Generator[list[OffBecause], None, None]:
        """Around steps that switch virtuals on: afterwards the list has those
        that went off for them and still are, each once. The steps must not
        await, or it has those of others too."""
        assert_loop_thread(self._ledfx.loop)
        switched_off: list[OffBecause] = []
        noted: list[Virtual] = []
        self._noting.append(noted)
        try:
            yield switched_off
        finally:
            self._noting.pop()
        switched_off.extend(
            virtual.off_because
            for virtual in dict.fromkeys(noted)
            if virtual.off_because is not None
        )

    def running_in_the_way_of(self, virtual: Virtual) -> list[Virtual]:
        """The running virtuals that would pause if virtual ran."""
        return [
            other
            for other in self._virtuals_in_the_way(virtual, virtual.segments)
            if not other.shows_pad_only and not other.fades_out
        ]

    def paused_by(self) -> dict[str, set[str]]:
        """For each virtual's id, those of the virtuals that pause it when they
        start. As _virtuals_in_the_way, but for all, and whatever runs now."""
        pixels_on: dict[str, list[tuple[str, int, int]]] = {}
        for virtual in self.values():
            for device_id, start, end, _invert in virtual.segments:
                pixels_on.setdefault(device_id, []).append((virtual.id, start, end))
        paused_by: dict[str, set[str]] = {
            virtual.id: set() for virtual in self.values()
        }
        for starting in self.values():
            for device, pixel_ranges in self._pixel_ranges_on_hardware(
                starting.segments
            ):
                paused = self._cannot_run_beside(starting, device.id)
                paused |= {
                    other_id
                    for other_id, other_start, other_end in pixels_on[device.id]
                    for start, end in pixel_ranges
                    if other_start <= end and start <= other_end
                }
                for other_id in paused - {starting.id}:
                    paused_by[other_id].add(starting.id)
        return paused_by

    def run_again(self, virtual: Virtual) -> None:
        """Run a virtual that was paused for another's temporary effect, now
        that its pixels are free (TemporaryEffects calls this). One whose
        effect was cleared meanwhile stays off."""
        assert_loop_thread(self._ledfx.loop)
        if virtual.running_effect is None:
            return
        self._take_pads_off_for(virtual, virtual.segments)
        try:
            virtual.active = True
        except RuntimeError:
            _LOGGER.exception("Could not run virtual %s again", virtual.log_name)
            return
        self._store_that_it_runs(virtual)

    def _pause_virtuals_in_the_way(
        self, virtual: Virtual, segments: Sequence[Segment]
    ) -> list[Virtual]:
        """Pause the virtuals in the way of virtual running on segments, and
        return them. Their drafts leave them first, and what had to make way for
        those can be in the way then."""
        for other in self._virtuals_in_the_way(virtual, segments):
            self._take_draft_from(other, LightLost.OTHER_LIGHT)
        # After the drafts, as a light that loses one can show its pad.
        self._take_pads_off_for(virtual, segments)
        in_the_way = self._virtuals_in_the_way(virtual, segments)
        for other in in_the_way:
            _LOGGER.info(
                "Virtual %s paused: virtual %s runs on its pixels",
                other.log_name,
                virtual.log_name,
            )
            other.active = False
        return in_the_way

    def _take_pads_off_for(self, virtual: Virtual, segments: Sequence[Segment]) -> None:
        """A light that shows a pad without an effect, or still fades out, gives way
        to any that runs."""
        for other in self._virtuals_in_the_way(virtual, segments):
            other.take_pad_off()
            if other.fades_out:
                other.active = False

    def _virtuals_in_the_way(
        self, virtual: Virtual, segments: Sequence[Segment]
    ) -> list[Virtual]:
        """The running virtuals in the way of virtual running on segments. On
        each device, those are the virtuals whose pixels overlap the segments
        (Device.overlapping_virtuals), and those that cannot run beside virtual
        there (_cannot_run_beside)."""
        in_the_way: set[str] = set()
        for device, pixel_ranges in self._pixel_ranges_on_hardware(segments):
            in_the_way.update(device.overlapping_virtuals(virtual.id, pixel_ranges))
            in_the_way.update(self._cannot_run_beside(virtual, device.id))
        return [
            other for other in self.values() if other.id in in_the_way and other.runs
        ]

    def _resume_unless_still_in_the_way(
        self, virtual: Virtual, paused: list[Virtual]
    ) -> None:
        """Run again each virtual paused for virtual that virtual does not
        keep from running after all: virtual did not start, its new
        segments were refused and it kept its old ones, or a device refused
        to start, so it never took those pixels."""
        for paused_virtual in paused:
            if self._keeps_from_running(virtual, paused_virtual):
                continue
            try:
                paused_virtual.active = True
            except Exception:
                _LOGGER.exception(
                    "Could not resume virtual %s", paused_virtual.log_name
                )

    def _keeps_from_running(self, virtual: Virtual, paused: Virtual) -> bool:
        """Whether virtual, as it is registered on the devices now, keeps
        paused from running: it holds pixels paused runs on, or it holds
        pixels on a device where the two cannot run together
        (_cannot_run_beside)."""
        if not virtual.runs:
            return False
        for device, pixel_ranges in self._pixel_ranges_on_hardware(paused.segments):
            if virtual.id in device.overlapping_virtuals(paused.id, pixel_ranges):
                return True
            whole_device = [(0, device.pixel_count - 1)]
            holds_pixels_here = virtual.id in device.overlapping_virtuals(
                paused.id, whole_device
            )
            cannot_run_together = paused.id in self._cannot_run_beside(
                virtual, device.id
            )
            if holds_pixels_here and cannot_run_together:
                return True
        return False

    @staticmethod
    def _pixel_ranges_by_device(
        segments: Sequence[Segment],
    ) -> dict[str, list[tuple[int, int]]]:
        """segments as (start, end) pixel ranges, by device id."""
        pixel_ranges_by_device: dict[str, list[tuple[int, int]]] = {}
        for device_id, start_pixel, end_pixel, _invert in segments:
            pixel_ranges = pixel_ranges_by_device.setdefault(device_id, [])
            pixel_ranges.append((start_pixel, end_pixel))
        return pixel_ranges_by_device

    def _pixel_ranges_on_hardware(
        self, segments: Sequence[Segment]
    ) -> list[tuple[Device, list[tuple[int, int]]]]:
        """Each device segments name, with their (start, end) pixel ranges
        on it. Leaves out gaps, and a device that is gone."""
        ranges_on_hardware: list[tuple[Device, list[tuple[int, int]]]] = []
        for device_id, pixel_ranges in self._pixel_ranges_by_device(segments).items():
            device = self._ledfx.devices.get(device_id)
            if device is None:
                continue
            ranges_on_hardware.append((device, pixel_ranges))
        return ranges_on_hardware

    def _cannot_run_beside(self, virtual: Virtual, device_id: str) -> set[str]:
        """The virtuals that may not run on the device while virtual does.

        A device shows either its own virtual or the virtuals streaming to
        it, never both: when its own virtual runs, every other virtual on
        it pauses; when another virtual streams to it, its own virtual
        pauses. The own virtual is the one whose is_device names the
        device; its id may differ from the device's."""
        if virtual.is_device == device_id:
            return {
                other.id
                for other in self.values()
                if other is not virtual and self._uses_device(other, device_id)
            }
        return {other.id for other in self.values() if other.is_device == device_id}

    @contextmanager
    def turning_devices_off_afterwards(self) -> Generator[None, None, None]:
        """Around steps that pause a virtual and run another on its pixels:
        the devices that no running virtual uses turn off after the last step,
        so one that changes hands stays on, and keeps its connection. With
        flush_on_deactivate, pixels that no virtual has turn black then too."""
        assert_loop_thread(self._ledfx.loop)
        kept_on_before = self._keeps_devices_on
        self._keeps_devices_on = True
        try:
            yield
        finally:
            self._keeps_devices_on = kept_on_before
            self.check_and_deactivate_devices()

    def check_and_deactivate_devices(self):
        """
        Checks all active virtuals and segments to compile a list of active devices,
        then deactivates any active devices not in that list. Pixels that no virtual
        has turn black if flush_on_deactivate is on, also on a device that stays on.

        This process ensures that devices are only deactivated if no virtual or segment
        is using them, which is especially relevant during virtual or segment deactivation
        or reconfiguration.

        It also walks through all virtuals, if they are in the active devices list, but not active, they will be marked as streaming

        A light that has no effect and is in a venue with a pad that is on can have
        got its pixels, or its effect is gone: it shows the pad from now on.

        Note: This is a relatively expensive operation but only runs when a virtual
        is deactivated or segments are modified.
        """
        assert_loop_thread(self._ledfx.loop)
        if self._keeps_devices_on:
            return
        self._show_pads()

        active_devices = set()
        streamed_to = set()  # not by one that only fades out: it makes way
        for virtual in self.values():
            if virtual.runs:
                for device_id, _, _, _ in virtual.segments:
                    if self._ledfx.devices.get(device_id) is not None:
                        active_devices.add(device_id)
                        if not virtual.fades_out:
                            streamed_to.add(device_id)

        for device in self._ledfx.devices.values():
            device.turn_unused_pixels_black()
            in_use = (
                device.id in active_devices
                or device.shows_pattern
                or self._ledfx.devices.is_kept_dark(device)
            )
            if not in_use and device.is_active():
                _LOGGER.info(
                    "Deactivating device %s as it is not in use by any active virtuals",
                    device.log_name,
                )
                device.flush_cleared_frame()
                device.deactivate()

        # go through each device in the registry and work out its streaming state
        # if it has segments, but its paired virtual is not active, then it should it must be streaming
        for virtual in self.values():
            # A device's own virtual is streamed to when another virtual
            # uses its device. Its id may differ from the device's.
            streaming = virtual.is_device in streamed_to and not virtual.runs
            if streaming != virtual.streaming:
                virtual.streaming = streaming
                self._ledfx.events.fire_event(
                    ResourceChangedEvent(Resource.VIRTUAL, virtual.id)
                )
        self._log_changes(active_devices)

    def _log_changes(self, devices_in_use: set[DeviceId]) -> None:
        """Log which lights and devices are on now and weren't before, or the other way
        round. Not all of them each time: with many lights, there would be room for
        little else in the log. That a device is off is logged as it is deactivated."""
        logged_before, self._logged_as = self._logged_as, {}
        for virtual in self.values():
            is_now = (virtual.active, virtual.streaming)
            self._logged_as[virtual.id] = is_now
            if is_now == logged_before.get(virtual.id, (False, False)):
                continue
            if virtual.active:
                _LOGGER.info("Virtual %s is on", virtual.log_name)
            elif virtual.streaming:
                _LOGGER.info(
                    "Virtual %s: another one uses its device", virtual.log_name
                )
            else:
                _LOGGER.info("Virtual %s is off", virtual.log_name)
        newly_in_use = devices_in_use - self._devices_logged_in_use
        for device in self._ledfx.devices.values():
            if device.id in newly_in_use:
                _LOGGER.info("Device %s is in use", device.log_name)
        self._devices_logged_in_use = devices_in_use


def _has_pixels(virtual: Virtual) -> bool:
    """Whether virtual has any pixel of a device that is there."""
    return virtual.pixel_count > 0 and bool(virtual._devices)


class ChangeSettings(Protocol):
    """VirtualManager._change_settings."""

    def __call__(
        self,
        virtual: Virtual,
        effect: Effect,
        changes: Mapping[str, object],
        *,
        part: str | None,
    ) -> Effect: ...


def _settings_for_each(
    effect: Effect, config_updates: Mapping[str, object], *, automatic: bool
) -> dict[str | None, dict[str, object]]:
    """What of config_updates goes to effect, under None, and to each of its parts.
    What effect takes itself, such as the brightness, works on its parts already."""
    left = dict(config_updates)
    for_each: dict[str | None, dict[str, object]] = {}
    for part, one in effect.with_parts():
        if part is not None and part in effect.PARTS_WITHOUT_COLORS:
            continue
        hidden = one.HIDDEN_KEYS or ()
        fields_shown = one.config_model().model_fields.keys() - set(hidden)
        mine = {key: value for key, value in left.items() if key in fields_shown}
        if part is None:
            left = {key: value for key, value in left.items() if key not in mine}
        mine = {
            key: value
            for key, value in mine.items()
            if one.joins_change_of_all(key, automatic=automatic)
        }
        if mine:
            for_each[part] = mine
    return for_each


def _apply_to_running_effects(
    virtuals,
    config_updates: dict,
    change_settings: ChangeSettings,
    target_ids: Collection[str] | None = None,
    automatic: bool = False,
) -> ApplyConfigResult:
    """Apply *config_updates* to every active effect on the given virtuals.

    For each virtual the function:
    1. Skips virtuals not in *target_ids* (when provided).
    2. Skips virtuals that run no effect.
    3. Filters *config_updates* against the schema and ``HIDDEN_KEYS`` of the
       effect and of its parts.
    4. Calls ``change_settings``, and ``update_effect_config`` unless the
       effect runs unstored.

    Args:
        virtuals: iterable of ``Virtual`` instances (e.g. ``ledfx.virtuals.values()``).
        config_updates: key/value pairs to push into each compatible effect.
        change_settings: gives an effect the settings, and returns the effect
            that has them (``VirtualManager._change_settings``).
        target_ids: when not ``None``, only update virtuals whose ``.id``
            is in this set.
        automatic: skip effects whose ``gradient_source`` isn't "auto", also in a
            layer.

    Returns:
        The ``ApplyConfigResult`` counts: skipped effects have none of the
        settings, failed ones refused them.

    Only ``ValueError``/``RuntimeError`` from an effect count as a refusal;
    anything else is a bug and propagates, leaving the effects already visited
    updated in memory and not saved.
    """
    updated = 0
    skipped = 0
    failed = 0

    for virtual in virtuals:
        if target_ids is not None and virtual.id not in target_ids:
            continue

        eff = virtual.running_effect
        if eff is None:
            continue

        for_each = _settings_for_each(eff, config_updates, automatic=automatic)
        if not for_each:
            skipped += 1
            continue

        changed = False
        try:
            for part, changes in for_each.items():
                eff = change_settings(virtual, eff, changes, part=part)
                changed = True
            updated += 1
        except (ValueError, RuntimeError) as exc:
            _LOGGER.warning(
                "Effect on virtual %s refused the config: %s",
                virtual.log_name,
                exc,
            )
            failed += 1
        if changed and not eff.runs_unstored:
            virtual.update_effect_config(eff)

    return ApplyConfigResult(updated, skipped, failed)


# No virtuals until a core starts: LedFxCore registers its VirtualManager's
# enum_source() in place of this one.
register_enum_source("virtuals", EnumSource(options=list, names=list))
