import asyncio
import ctypes
import logging
import math
import queue
import sys
import threading
import time
import timeit
from collections import deque
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from functools import cache, cached_property, lru_cache, partial
from typing import (
    TYPE_CHECKING,
    Annotated,
    ClassVar,
    Generic,
    Literal,
    Protocol,
    Self,
    TypeVar,
    TypeVarTuple,
    cast,
    overload,
)

import aubio
import numpy as np
import samplerate
from audio_hotplug import add_loopback
from numpy.typing import NDArray
from typing_extensions import Buffer, override

from ledfx import audio_devices
from ledfx.audio_devices import (
    _OWN_HOST_APIS,
    NETWORK_AUDIO_SOURCES,  # noqa: F401
    SENDSPIN_ONLY,
    SENDSPIN_SERVERS,  # noqa: F401
    SNAPCAST_SERVERS,  # noqa: F401
    SYSTEM_AUDIO,
    HostApi,  # noqa: F401
    NetworkSourceKind,
    PortAudioDevice,  # noqa: F401
    PortAudioDevices,
    is_snapcast_device,
    name_for_people,
    network_audio_source,
    network_device_name,
)
from loopback import use_own_portaudio

_sounddevice_error: Exception | None = None
try:
    if SENDSPIN_ONLY:
        sd = None
    else:
        # Before sounddevice starts PortAudio, which looks for devices only then.
        add_loopback(SYSTEM_AUDIO)
        use_own_portaudio()
        import sounddevice as sd
except Exception as err:  # noqa: BLE001
    # sounddevice starts PortAudio when it is imported. Without a PortAudio
    # library, or with one that cannot start (Ubuntu 26.04's fails when no
    # PulseAudio server is running), LedFx runs without local audio input
    # rather than not at all; _load_sounddevice() can try again later.
    sd = None
    _sounddevice_error = err

import ledfx.api.websocket
from ledfx.api.web_audio import WebAudioStream
from ledfx.audio_inputs import (
    SENDSPIN,
    WEB_AUDIO,
    AudioInput,
    find_again,
    find_same_card,
    find_very_same,
    input_id,
    list_inputs,
    split_name,
)
from ledfx.configuration.fields import (
    RUNTIME_CONTEXT,
    EnumSource,
    InForms,
    OneOf,
    register_enum_source,
)
from ledfx.configuration.models import (
    AudioConfig,
    MelbanksConfig,
    replace_model,
)
from ledfx.effects import Effect
from ledfx.effects.demand import Demand
from ledfx.effects.live_beat import LiveBeat
from ledfx.effects.lows_clock import LowsClock
from ledfx.effects.math import ExpFilter
from ledfx.effects.melbank import FFT_SIZE, MIC_RATE, Melbanks
from ledfx.events import (
    AudioDeviceChangeEvent,
    AudioDeviceListChangedEvent,
    AudioSourceErrorEvent,
    Resource,
    ResourceChangedEvent,
)
from ledfx.loop_thread import (
    Generation,
    GenerationTicket,
    call_on_loop,
    off_the_loop,
)
from ledfx.messages import BadValue, Message, Told
from ledfx.pipewire_route import is_stalled_when_quiet
from ledfx.portaudio_retry import PortAudioRetry
from ledfx.sendspin import SENDSPIN_AVAILABLE
from ledfx.sendspin.config import is_always_on as is_sendspin_device
from ledfx.silence_feed import SilenceFeed
from ledfx.snapcast.config import HOSTAPI_NAME as SNAPCAST_HOSTAPI
from ledfx.snapcast.stream import SnapcastAudioStream
from ledfx.song_parts import SongPart
from ledfx.stall_watch import SeenInput, StallWatch

if TYPE_CHECKING:
    from sounddevice import CallbackFlags

    from ledfx.core import LedFxCore
    from ledfx.plugin_host import SoundFeed

# How long the audio stream stays open after its last subscriber leaves, so
# changing an audio effect does not close and reopen the device.
STREAM_IDLE_SECONDS = 5.0
# How long a stop waits for the stream to close. A Sendspin stream's close
# takes 10 s at worst; a PortAudio open can hang in the driver.
SHUTDOWN_CLOSE_SECONDS = 15.0

_Args = TypeVarTuple("_Args")

# Told when something asked for is done: the error if it failed, else None.
OnDone = Callable[[Exception | None], None]

# Lost input audio is warned about at most once in this time.
OVERFLOW_WARNING_SECONDS = 60.0

# After this long without a block, the last volume says nothing about now: a web
# audio client can stay connected and send nothing.
VOLUME_VALID_SECONDS = 1.0

# An effect that was drawing for long is told of a second's blocks at most.
MOST_LATE_BLOCKS = 60
# What a subscriber returns that hears the block later.
PUT_OFF = object()

_LOGGER = logging.getLogger(__name__)


@contextmanager
def _logged_at_debug(*levels: int) -> Generator[None, None, None]:
    """Lower what this thread logs here at these levels to debug, for work that
    says the same each time."""
    thread = threading.get_ident()

    def lower(record: logging.LogRecord) -> bool:
        if record.thread != thread or record.levelno not in levels:
            return True
        record.levelno, record.levelname = logging.DEBUG, "DEBUG"
        return _LOGGER.isEnabledFor(logging.DEBUG)

    _LOGGER.addFilter(lower)
    try:
        yield
    finally:
        _LOGGER.removeFilter(lower)


@contextmanager
def com_on_this_thread() -> Generator[None, None, None]:
    """Let PortAudio start a stream on this thread, on Windows. It can start a WASAPI
    one only on a thread that has COM, and gives it only to the one that started
    PortAudio itself. LedFx opens each stream on another."""
    ole32 = ctypes.windll.ole32 if sys.platform == "win32" else None
    apartment_threaded = 2  # as PortAudio asks for it
    # Negative: the thread has it already, of another kind.
    is_given = ole32 and ole32.CoInitializeEx(None, apartment_threaded) >= 0
    try:
        yield
    finally:
        if ole32 and is_given:
            ole32.CoUninitialize()


# The shelf's corners in pre_emphasis_filter.
SHELF_ZERO_HZ = 700
SHELF_POLE_HZ = 2000


def pre_emphasis_filter(coeffs_type: str) -> aubio.digital_filter:
    """The filter ahead of the melbanks, which keeps bass, the loudest part of
    most music, from hiding the higher bands.

    matt_mel and scott_mel also scale each band by its width, so their narrow
    low bands read highest and need a stronger cut than the other types' do.
    """
    emphasis = aubio.digital_filter(3)
    if coeffs_type in ("matt_mel", "scott_mel"):
        # First-order high-pass: -3 dB at 1972 Hz, 6 dB less per octave below.
        emphasis.set_biquad(0.8268, -1.6536, 0.8268, -1.6536, 0.6536)
    else:
        # First-order shelf: -9 dB in the bass, rising to 0 dB at the top.
        zero = math.exp(-2 * math.pi * SHELF_ZERO_HZ / MIC_RATE)
        pole = math.exp(-2 * math.pi * SHELF_POLE_HZ / MIC_RATE)
        gain = (1 + pole) / (1 + zero)
        emphasis.set_biquad(gain, -gain * zero, 0.0, -pole, 0.0)
    return emphasis


if _sounddevice_error is not None:
    _LOGGER.warning(
        "Local audio input is unavailable: PortAudio did not start (%s). "
        "Web audio, Sendspin and Snapcast sources still work. LedFx tries again "
        "from time to time, as effects start.",
        _sounddevice_error,
    )


_portaudio_retry = PortAudioRetry()
if _sounddevice_error is not None:
    _portaudio_retry.failed()


def _load_sounddevice():
    """
    Return the sounddevice module, or None while PortAudio cannot start. After a
    failed start it is imported again only when PortAudioRetry allows it.
    """
    global sd
    if SENDSPIN_ONLY:
        return None
    if sd is None:
        if not _portaudio_retry.may_try():
            return None
        try:
            import sounddevice
        except Exception as err:  # noqa: BLE001
            _portaudio_retry.failed()
            _LOGGER.warning("Local audio input is still unavailable: %s", err)
            return None
        sd = sounddevice
        audio_devices._portaudio_devices = _list_portaudio_devices()
        _LOGGER.info("PortAudio started: local audio input is available")
    return sd


class PortAudioStream(Protocol):
    @property
    def active(self) -> bool: ...


def _list_portaudio_devices() -> PortAudioDevices:
    if sd is None:
        return PortAudioDevices()
    default = sd.default.device
    try:
        return PortAudioDevices(
            sd.query_hostapis(),
            sd.query_devices(),
            default["input"],
            default["output"],
        )
    except Exception as err:  # noqa: BLE001 - this module's import runs it
        _LOGGER.warning("PortAudio did not list its devices: %s", err)
        return PortAudioDevices()


audio_devices._portaudio_devices = _list_portaudio_devices()


# The process has one PortAudio, which the cores of in-place restarts share.
# Held while it starts or restarts.
_portaudio_lock = threading.Lock()


MIN_MIDI = 21
MAX_MIDI = 108


def create_pitch(method: str, tolerance: float, *fft_params: int):
    """aubio's pitch detector for method, reporting MIDI note numbers."""
    pitch = aubio.pitch(method, *fft_params)
    pitch.set_unit("midi")
    # pyinfft has no tolerance (get_tolerance() returns 1); setting one is
    # harmless.
    pitch.set_tolerance(tolerance)
    return pitch


class SilenceObserver(Protocol):
    """Told every sample's volume, and what a Sendspin stream knows of its
    playback, to notice silence. The audio service is the source's
    observer and passes each report on to the core's
    SilenceSceneController. Each method is safe from any thread: the audio
    callback and the Sendspin stream's thread call them."""

    def report_volume(self, volume: float | None) -> None:
        """A sample's filtered volume."""
        ...

    def report_source_silence(self, reason: str) -> None:
        """The source is silent whatever the samples say: playback paused
        or disconnected."""
        ...

    def report_source_unknown(self, reason: str) -> None:
        """The source may be playing: go by the samples' volume again."""
        ...


def _cannot_open(full_name: str) -> str:
    """The problem of an input that is listed but does not open."""
    name = name_for_people(full_name)
    return (
        f"LedFx could not open {name or 'any audio input'}. "
        "Another program may be using it, or it is unplugged."
    )


# What PortAudio makes of Windows' error when a WASAPI input doesn't open, and
# that error if another program uses the device in exclusive mode.
_PA_INVALID_DEVICE = -9996
_PA_INSUFFICIENT_MEMORY = -9992
_AUDCLNT_E_DEVICE_IN_USE = 0x8889000A


@dataclass(frozen=True)
class RefusedInput:
    """An input that didn't open."""

    id: str
    in_use: bool  # another program has it to itself


def _wasapi_error(err: Exception) -> tuple[int, str] | None:
    """Windows' own error, number and name, when a WASAPI input failed with one of
    these two: sounddevice leaves it out. None for the others, as PortAudio can then
    still have an older one."""
    told = err.args[1:2] in ((_PA_INVALID_DEVICE,), (_PA_INSUFFICIENT_MEMORY,))
    if sd is None or not told:
        return None
    try:
        info = sd._lib.Pa_GetLastHostErrorInfo()
        if info.hostApiType != sd._lib.paWASAPI:
            return None
        name = cast("bytes", sd._ffi.string(info.errorText))
        return info.errorCode & 0xFFFFFFFF, name.decode()
    except Exception as private:  # noqa: BLE001 - another sounddevice can lack these
        _LOGGER.debug("sounddevice did not give Windows' error: %s", private)
        return None


class InputOverflows:
    """Counts the times the input lost audio because LedFx read it too late.

    count_one runs on the audio thread, so it only counts, and now and then
    hands the count to the loop, which writes the warning.
    """

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._not_warned_about = 0
        self._next_warning_at = time.monotonic()

    def count_one(self) -> None:
        self._not_warned_about += 1
        now = time.monotonic()
        if now < self._next_warning_at:
            return
        call_on_loop(self._loop, self._warn, self._not_warned_about)
        self._not_warned_about = 0
        self._next_warning_at = now + OVERFLOW_WARNING_SECONDS

    @staticmethod
    def _warn(count: int) -> None:
        _LOGGER.warning(
            "LedFx read the audio input too late and lost audio %s time(s), so "
            "it can miss beats and onsets. The computer may be too busy.",
            count,
        )


class AudioInputSource:
    _audio_stream_active = False
    _audio = None
    _stream = None
    _processed_audio_sample = None
    # Volume is 0 (silence) to 1. A start of -90 (dB, from before it was
    # scaled) kept the first frame's filtered volume below min_volume.
    _volume = 0.0
    _volume_filter = ExpFilter(0.0, alpha_decay=0.99, alpha_rise=0.99)
    _subscriber_threshold = 0
    _last_active = None
    # Track device by name, not index (indices can change)
    _last_device_name = None
    # the same one, as it was listed
    _last_input: ClassVar[AudioInput | None] = None
    # Why the source hears nothing, for people, or None.
    _problem: Told | None = None
    # Why LedFx can't read what the open stream gets, for people, or None.
    _stream_problem: Told | None = None
    # The PortAudio stream this source opened last: the only kind that can stall.
    # Web audio pauses, and Sendspin and Snapcast reconnect by themselves.
    _portaudio_stream: "PortAudioStream | None" = None
    # Gives the silence while that stream sends nothing. None before the first one.
    _silence_feed: SilenceFeed | None = None
    # Whether it can be well and send nothing: a WASAPI loopback while the computer
    # plays nothing, or one that may come through PipeWire (is_stalled_when_quiet).
    _may_pause = False
    # An input that didn't open, while the stream is on another one instead.
    refused_input: RefusedInput | None = None
    # Whether the input stalled and has not opened again since. LedFx then waits
    # for it: each open lists the devices again, and takes no stand-in. For stream
    # changes only.
    _input_away = False
    # The chosen input as it was listed when it was last found, or None.
    _chosen_input: AudioInput | None = None
    # How many inputs were chosen after the first. For stream changes to write.
    _choices = 0
    # Written by the audio thread: the blocks it is done with, without those that
    # failed or were discarded, and whether it is at work on one.
    _blocks_done = 0
    _in_callback = False
    # The number of the newest block. Read it with block_lock held.
    block_number = 0
    _class_lock = threading.Lock()  # Class-level lock for shared state
    # Set when a stream starts; the analysis runs without one when it is None.
    pre_emphasis: aubio.digital_filter | None

    @staticmethod
    def let_portaudio_try_again() -> None:
        """If PortAudio failed to start, the next open tries it at once, however
        long it would have waited: a sound server may run by now. For a choice of
        input and a change of the system's devices, not for each open. Safe from
        any thread."""
        _portaudio_retry.start_over()

    @staticmethod
    def restart_portaudio(core: "LedFxCore") -> bool:
        """Restart PortAudio, the only way to make it look at the devices again,
        or start it if it has not started. Returns whether it runs now.

        This ends every PortAudio stream of the process, so the caller has closed
        its own. A core that is stopping may not: the next core may have opened
        one by now. Can take seconds: never on the loop.

        An open waits for a restart, but a restart does not wait for an open: with
        a driver that hangs in one, the next core would stay silent.
        """
        with _portaudio_lock:
            if core.stopping:
                return False
            if sd is None:
                AudioInputSource.let_portaudio_try_again()
                return _load_sounddevice() is not None
            try:
                sd._terminate()
            except Exception as err:  # noqa: BLE001
                # It did not start again the last time.
                _LOGGER.debug("PortAudio was not running: %s", err)
            try:
                sd._initialize()
                audio_devices._portaudio_devices = _list_portaudio_devices()
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("PortAudio did not restart: %s", err)
                return False
            return True

    @staticmethod
    def refresh_device_list(core: "LedFxCore") -> bool:
        """
        Force sounddevice/PortAudio to rescan audio devices.
        This is necessary because PortAudio caches the device list at initialization.

        If an audio stream is active, it will be gracefully stopped before refreshing.

        A source runs it as one of its stream changes
        (handle_device_list_change_in_turn), so it opens no stream meanwhile.
        Does nothing once core is stopping: the stream may be the next core's.

        Returns:
            bool: True if an audio stream was active before refresh (and should be reactivated),
                  False otherwise
        """
        if core.stopping:
            return False

        was_active = AudioInputSource._audio_stream_active
        AudioInputSource.deactivate()

        if AudioInputSource.restart_portaudio(core):
            _LOGGER.info("Audio device list refreshed")

        return was_active

    def _persist_config(self):
        """
        Sync audio config to central config and persist to disk.
        No-op when _ledfx is not available (e.g. in tests), when the
        loop has stored a newer config since this source took its own, and
        while LedFx is stopping: the next core may have saved its own by now.
        Returns True on success, False otherwise.
        """
        if not (hasattr(self, "_ledfx") and self._ledfx):
            return False
        if self._ledfx.stopping:
            return False
        if self._input_away and self._config == self._ledfx.config.audio:
            return False  # each try would save the same
        try:
            if not self._ledfx.audio_service.write_back_audio_config(self._config):
                return False
            self._ledfx.config_store.request_save()
            return True
        except Exception as e:  # noqa: BLE001
            _LOGGER.warning("Failed to persist audio config: %s", e)
            return False

    def _set_config(self, **changes):
        """Swap in a re-validated copy of the (frozen) config with changes.

        Replacing the whole model keeps related fields (device index and name)
        consistent for readers on other threads. No runtime context: these
        values come from the device list itself, so the device hook is skipped.
        """
        self._config = replace_model(self._config, **changes)

    def _update_device_config(self, device_idx):
        """
        Update the runtime-resolved device index without changing preference.

        Args:
            device_idx: The device index to set, or None to clear
        """
        self._set_config(audio_device=device_idx)
        self._persist_config()

    def _persist_active_device_config(self):
        """Persist the active index, upgrading name-less legacy configs once."""
        with AudioInputSource._class_lock:
            current_name = AudioInputSource._last_device_name
            current_idx = AudioInputSource._last_active
            current_input = AudioInputSource._last_input

        if not current_name or current_idx is None:
            return

        changes = {"audio_device": current_idx}
        if not self._config.audio_device_name:
            changes["audio_device_name"] = current_name
            changes["audio_device_id"] = audio_devices.input_id(current_idx)
            self._chosen_input = current_input

        if any(getattr(self._config, key) != value for key, value in changes.items()):
            self._set_config(**changes)
            if self._persist_config():
                _LOGGER.info(
                    "Persisted active audio index %s (device '%s')",
                    current_idx,
                    current_name,
                )

    def recover_device_after_list_change(self) -> bool:
        """
        Handle audio device list changes with automatic stream recovery.

        This method encapsulates the full lifecycle:
        1. Stop active stream and refresh device list
        2. Find previously active device by name (indices may have shifted)
        3. Update config with new device index if changed
        4. Reactivate stream with correct device

        This keeps all audio recovery logic in one place rather than split
        across core.py and audio.py.

        Returns whether the stream may open again: not when the device to
        recover is a network server no longer listed, nor when LedFx waits
        for it after a stall. Run it in turn with the other stream changes
        (handle_device_list_change_in_turn).
        """
        chosen_before = self._chosen_input
        # Stop any active stream and refresh the device list
        was_active = self.refresh_device_list(self._ledfx)

        # The preferred name wins over the last active name, which may belong
        # to a temporary fallback used while that preference was unavailable.
        with AudioInputSource._class_lock:
            last_device_name = AudioInputSource._last_device_name
            last_device_idx = AudioInputSource._last_active
        preferred_name = self._config.audio_device_name or last_device_name

        if not preferred_name:
            # None was chosen, and none has been open: LedFx had no input until
            # now, say. An open takes the default one: an index without a name
            # may belong to another input by now.
            self._update_device_config(None)
            return True

        _LOGGER.info(
            "Attempting to recover audio device '%s' (was at index %s)",
            preferred_name,
            last_device_idx,
        )
        same_card = None
        if chosen_before is not None:
            same_card = find_same_card(audio_devices.inputs(), chosen_before)
        if same_card is None:
            found_idx = self._index_of_chosen(preferred_name)
        else:
            found_idx = same_card.index
            self._set_config(audio_device_id=same_card.id)
        self._note_chosen()

        if found_idx == -1:
            # For network audio sources, never silently switch to a real
            # audio device — they may simply be temporarily unreachable rather
            # than permanently removed.  Notify the frontend instead.
            network_source = network_audio_source(preferred_name)
            if network_source:
                kind, server_id = network_source
                self._report_server_missing(kind, server_id)
                return False

            if self._input_away and self._stand_in_index() is None:
                _LOGGER.warning("Audio device '%s' is not listed now", preferred_name)
                self._note_problem(_cannot_open(preferred_name))
                # Another input can have its index by now.
                self._update_device_config(None)
                return False

            _LOGGER.warning(
                "Previously active device '%s' no longer available after device list change. "
                "Will use default device.",
                preferred_name,
            )
            # Use default device logic (prefers loopback of default output, then default input)
            fallback_idx = self._stand_in_index()
            if fallback_idx is not None:
                _LOGGER.info("Using fallback device at index %s", fallback_idx)
                self._update_device_config(fallback_idx)
            else:
                # Keep the preferred name even when no device is currently usable.
                _LOGGER.warning("No fallback device available")
                self._update_device_config(None)
        else:
            self._problem = None
            current_config_idx = self._config.audio_device
            if found_idx != current_config_idx:
                _LOGGER.info(
                    "Device list changed: '%s' moved from index %s to %s",
                    preferred_name,
                    current_config_idx,
                    found_idx,
                )
            else:
                _LOGGER.info(
                    "Device list changed: '%s' still at index %s",
                    preferred_name,
                    found_idx,
                )

            self._update_device_config(found_idx)

        # Refresh closes an active stream; do not open a new one for an
        # inactive source. Its resolved index will be used on next activation.
        if was_active:
            try:
                _LOGGER.info("Reactivating audio stream after device list refresh")
                self.activate()
            except Exception as e:  # noqa: BLE001
                _LOGGER.error(
                    "Failed to reactivate audio stream after device change: %s", e
                )
        return True

    @staticmethod
    def device_index_validator(val):
        """
        Validates device index in case the saved setting is no longer valid.
        Accepts None (schema default) and resolves to the default device,
        without a warning: nobody has chosen one. If a name is stored, it is
        looked for next, and one that is gone is told
        (_resolve_device_from_name).
        """
        if val is None:
            return audio_devices.default_device_index()
        valid = audio_devices.valid_device_indexes()
        _LOGGER.debug(
            "device_index_validator: val=%s valid_indexes=%s",
            val,
            valid,
        )
        if val in valid:
            _LOGGER.debug("device_index_validator: accepted %s as-is", val)
            return val
        else:
            default = audio_devices.default_device_index()
            _LOGGER.warning(
                "device_index_validator: val=%s not in valid indexes — "
                "falling back to default %s",
                val,
                default,
            )
            return default

    def _note_problem(self, message: Told) -> None:
        """Keep why no input could be opened. A core that is stopping has no
        problem with that."""
        if not self._ledfx.stopping:
            self._problem = message

    def _note_stream_problem(self, message: Told | None) -> None:
        """Keep why the open stream can't be read, or with None that it can,
        and tell the clients if that is news. Called from the stream's thread,
        which has ended before another stream opens."""
        if self._ledfx.stopping or message == self._stream_problem:
            return
        self._stream_problem = message
        self._ledfx.events.fire_event(ResourceChangedEvent(Resource.AUDIO_DEVICE, None))

    def _report_problem(self, error_type: str, message: Told, device_name: str) -> None:
        """Keep why the chosen input can't be opened, and tell the clients."""
        self._note_problem(message)
        self._ledfx.events.fire_event(
            AudioSourceErrorEvent(
                error_type=error_type, message=str(message), device_name=device_name
            )
        )

    def _report_server_missing(self, kind: NetworkSourceKind, server_id: str) -> None:
        """The chosen server isn't in the list: it was removed, or isn't loaded
        yet."""
        self._report_server(
            f"{kind.lower()}_device_not_found",
            kind,
            server_id,
            "was not found",
            Message(
                "audio_server_missing",
                "{kind} audio source '{id}' was not found. Check your {kind} server "
                "configuration or select a different audio source.",
                kind=kind,
                id=server_id,
            ),
        )

    def _report_server_unavailable(
        self, kind: NetworkSourceKind, server_id: str
    ) -> None:
        """The chosen server isn't there, or its stream didn't open."""
        self._report_server(
            f"{kind.lower()}_device_unavailable",
            kind,
            server_id,
            "is not available",
            Message(
                "audio_server_not_available",
                "{kind} audio source '{name}' is not available. Check your {kind} server "
                "configuration or select a different audio source.",
                kind=kind,
                name=name_for_people(network_device_name(kind, server_id)),
            ),
        )

    def _report_server(
        self,
        error_type: str,
        kind: NetworkSourceKind,
        server_id: str,
        trouble: str,
        told: Message,
    ) -> None:
        """No local device takes the server's place: LedFx tells the clients, so
        the user can act. trouble is for the log."""
        device_name = network_device_name(kind, server_id)
        _LOGGER.warning(
            "%s audio device '%s' %s. Not falling back to default audio device.",
            kind,
            device_name,
            trouble,
        )
        self._report_problem(error_type, told, device_name)

    def input_problem(self) -> Told | None:
        """Why LedFx can't read the open input, or why none could be opened when
        one was last needed, in a sentence for people, or None. Safe from any
        thread."""
        return self._stream_problem if self.stream_active() else self._problem

    def _find_chosen(self, full_name: str) -> AudioInput | None:
        """The input with this name, if it is there now. The stored id tells
        inputs with the same name apart. After a stall only the very one: a try
        lists the devices when nobody plugged one in or out."""
        if self._input_away:
            host_api, name = split_name(full_name)
            id = self._config.audio_device_id or input_id(full_name)
            as_stored = AudioInput(id=id, host_api=host_api, name=name, index=-1)
            return find_very_same(
                audio_devices.inputs(), self._chosen_input or as_stored
            )
        return audio_devices.find_stored_input(
            full_name, self._config.audio_device_id, self._config.audio_device
        )

    def _note_chosen(self) -> None:
        """Remember the chosen input as it is listed now. If it isn't after a
        stall, it stays as it was."""
        found = self._find_chosen(self._config.audio_device_name)
        if found is not None or not self._input_away:
            self._chosen_input = found

    def find_chosen_by(self, audio: AudioConfig) -> AudioInput | None:
        """The input that audio chooses, if it is there now: while LedFx waits for
        it, only the one that it waits for. Safe from any thread. While a stream change
        runs, the answer can be wrong until the next call."""
        if self._is_another_choice(self._config, audio):
            return audio_devices.find_stored_input(
                audio.audio_device_name, audio.audio_device_id, audio.audio_device
            )
        return self._find_chosen(audio.audio_device_name)

    def _stand_in_index(self) -> int | None:
        """The input to open when the chosen one can't be: the default one. After
        a stall only the one that was open before it, as LedFx would stay on any
        other when the chosen one is back."""
        if not self._input_away:
            return audio_devices.default_device_index()
        with AudioInputSource._class_lock:
            last = AudioInputSource._last_input
        found = None if last is None else find_very_same(audio_devices.inputs(), last)
        return None if found is None else found.index

    def _index_of_chosen(self, full_name: str) -> int:
        """The index the input with this name has now, or -1."""
        found = self._find_chosen(full_name)
        return -1 if found is None else found.index

    def __init__(self, ledfx, config, silence_observer: SilenceObserver):
        self._ledfx = ledfx
        self._set_up_telling(silence_observer)
        self.lock = threading.Lock()
        self._input_overflows = InputOverflows(ledfx.loop)
        # Whatever opens or closes the stream is a stream change: a
        # subscribe's open, the idle stop's close, a config change, a
        # Sendspin server change and a hotplug refresh. They run one at a
        # time, in the order asked for, outside any lock (_change_stream).
        # So the stop never closes a stream a subscriber has just found
        # open, and nobody waits for a close: a change asked for during one
        # runs after it, on the thread making it.
        self._stream_lock = threading.Lock()  # guards the two below
        self._stream_changes: deque[partial[None]] = deque()
        self._changing_stream = False
        # The stream's deferred stop, armed when its last subscriber leaves
        # (_arm_idle_stop). Loop only.
        self._idle_stop: asyncio.TimerHandle | None = None
        # Each subscribe and unsubscribe starts a new idle period, on the
        # caller's thread, so a stop still queued for the executor from an
        # earlier one does nothing.
        self._idle_period = Generation()
        self._stall_watch = StallWatch(
            ledfx.loop, self._see_input_on_the_loop, self._reopen_after_a_stall
        )
        self.update_config(config)

    def _set_up_telling(self, silence_observer: SilenceObserver) -> None:
        """What it takes to work out blocks and to tell others about them, with or
        without a stream that they come from."""
        # Told each sample's volume and a Sendspin stream's playback: the
        # audio service, which creates the source.
        self._silence_observer = silence_observer
        # When the last block was measured (time.monotonic).
        self._volume_measured_at: float | None = None
        # Called on every block for their effect; any result is ignored. The
        # audio thread goes through them without the lock, so a change
        # replaces the tuple.
        self._callbacks: tuple[Callable[[], object], ...] = ()
        self._callbacks_lock = threading.Lock()  # held to replace it
        # Held while a block is worked out and told to all. Who reads the analysis on
        # another thread takes it, or finds some of it from the next block. A drawing
        # thread only tries to.
        self.block_lock = threading.Lock()
        # The callbacks that failed on the last block.
        self._failing_callbacks: set[Callable[[], object]] = set()

    def _prepare_for_blocks(self) -> None:
        """Begin with the config as it is now, as if there had been no sound."""
        self.pre_emphasis = pre_emphasis_filter(self._ledfx.config.melbanks.coeffs_type)

        self._raw_audio_sample = np.zeros(
            MIC_RATE // self._config.sample_rate,
            dtype=np.float32,
        )

        # Setup the phase vocoder to perform a windowed FFT
        self._phase_vocoder = aubio.pvoc(
            self._config.fft_size,
            MIC_RATE // self._config.sample_rate,
        )
        self._frequency_domain_null = aubio.cvec(self._config.fft_size)
        self._frequency_domain = self._frequency_domain_null

    def _resolve_device_from_name(self):
        """
        Resolve the audio device by name from config.
        Called at startup/config-update to handle index drift across restarts.

        Resolution order:
        1. No name stored (legacy config) — use index as-is
        2. The stored input (find_stored_input) — update the index if it moved
        3. Not found — fall through to existing index/default logic
        """
        saved_name = self._config.audio_device_name
        saved_idx = self._config.audio_device

        if not saved_name:
            # No name stored (legacy config or first run) — use index as-is
            return

        found_idx = self._index_of_chosen(saved_name)
        if found_idx != -1:
            self._problem = None
        if found_idx != -1 and not self._config.audio_device_id:
            # A config from before the ids. It is saved with the next change.
            self._set_config(audio_device_id=audio_devices.input_id(found_idx))

        if found_idx == saved_idx:
            _LOGGER.debug(
                "Audio device '%s' confirmed at index %s",
                saved_name,
                saved_idx,
            )
            return

        if found_idx != -1:
            active = self.active_input()
            if active is not None and active.index != found_idx:
                # A stand-in is open, and its index stays: with the chosen one's,
                # choosing that again would look like no change.
                return
            _LOGGER.info(
                "Audio device '%s' moved from index %s to %s (enumeration changed)",
                saved_name,
                saved_idx,
                found_idx,
            )
            self._set_config(audio_device=found_idx)
            # Persist the corrected index
            self._persist_config()
            return

        # Device not found by name at all. Keep the preference and use a
        # temporary runtime index until it becomes available again.
        # For network audio sources: do NOT fall back to a real audio device.
        # Silently switching to a microphone/loopback when the user intended
        # a network source is confusing and hard to diagnose.  Report the
        # error and leave the config unchanged so the user can fix it.
        network_source = network_audio_source(saved_name)
        if network_source:
            kind, server_id = network_source
            self._report_server_missing(kind, server_id)
            return

        if self._input_away:
            return  # no stand-in is opened for it

        # Do not discard the preferred name or persist the fallback as identity.
        default_idx = audio_devices.default_device_index()
        _LOGGER.warning(
            "Saved audio device '%s' not found in current device list. "
            "Using temporary default device (index %s).",
            saved_name,
            default_idx,
        )
        self._set_config(audio_device=default_idx)
        self._persist_config()

    def update_config(self, config):
        """Deactivate the audio, update the config, then reactivate"""
        # The very object the service handed over, which it knows it by: a
        # config the loop has since replaced writes nothing back.
        self._ledfx.audio_service.take_audio_config(config)
        explicit_index_change = (
            hasattr(self, "_config")
            and "audio_device" in config
            and "audio_device_name" not in config
            and config["audio_device"] != self._config.audio_device
        )
        # Merge the incoming (possibly partial) update over the existing config
        # before validation. Without this, a partial update such as
        # {"delay_ms": N} re-validates a bare dict and the schema injects
        # defaults for every absent key (audio_device -> the default device,
        # audio_device_name -> ""), silently resetting the active device. The
        # name-based restore below cannot recover it because the name has
        # already been cleared.
        if hasattr(self, "_config"):
            config = {**self._config.model_dump(), **config}
            if explicit_index_change:
                config["audio_device_name"] = audio_devices.input_devices().get(
                    config["audio_device"], ""
                )
                config["audio_device_id"] = audio_devices.input_id(
                    config["audio_device"]
                )
        new_config = AudioConfig.model_validate(config, context=RUNTIME_CONTEXT)

        device_changing = False
        pipeline_changing = False
        # work out if it is new. during first start, there will be no self._config
        if hasattr(self, "_config"):
            old_config = self._config
            # Pipeline-affecting keys require rebuilding internal audio objects even when the audio stream should stay active.
            _PIPELINE_KEYS = ("delay_ms", "sample_rate", "fft_size")
            pipeline_changing = any(
                getattr(old_config, k) != getattr(new_config, k) for k in _PIPELINE_KEYS
            )

            if (
                old_config.audio_device != new_config.audio_device
                and not self._name_the_same_server(old_config, new_config)
            ):
                device_changing = True
        else:
            old_config = None

        if AudioInputSource._audio_stream_active and (
            device_changing
            or pipeline_changing
            or self._names_another_device(old_config, new_config)
        ):
            self.deactivate()

        # The other one of two can have got the chosen one's id when that went.
        index = config.get("audio_device")
        if old_config is not None and (
            self._is_another_choice(old_config, new_config)
            or (
                self._input_away
                and index not in (None, old_config.audio_device)
                and audio_devices.input_id(index) == (old_config.audio_device_id or "")
                and audio_devices.input_devices().get(index)
                == new_config.audio_device_name
            )
        ):
            self._choices += 1
            self._input_away = False
            if not AudioInputSource._audio_stream_active:
                # What was open before says nothing of the new choice, and is no
                # stand-in for it.
                self._may_pause = False
                with AudioInputSource._class_lock:
                    AudioInputSource._last_device_name = None
                    AudioInputSource._last_input = None
        self._config = new_config
        # Resolve device by name if available (handles index drift across restarts)
        self._resolve_device_from_name()
        self._note_chosen()

        # cache up last active and lets see if it changes
        # Read _last_active with class lock protection
        with AudioInputSource._class_lock:
            last_active = AudioInputSource._last_active

        # Activate outside the lock to avoid deadlock. The analysis's own
        # callbacks do not count: only an effect or always-on wants a stream.
        # The first config opens nothing: whoever starts the source opens
        # its stream after (AudioService).
        if (
            old_config is not None
            and self.wants_stream()
            and not AudioInputSource._audio_stream_active
        ):
            self.activate()
        # A stream left open that nothing wants stops after the idle window.
        call_on_loop(self._ledfx.loop, self._arm_idle_stop)

        # Tell listeners of a new device: one chosen, or one the stream
        # opened. A choice opens nothing if nothing wants the stream.
        with AudioInputSource._class_lock:
            if device_changing or last_active != AudioInputSource._last_active:
                self._ledfx.events.fire_event(
                    AudioDeviceChangeEvent(
                        audio_devices.get_index_name(self._config.audio_device)
                    )
                )

        # Shared, not copied: AudioConfig is frozen.
        self._ledfx.audio_service.write_back_audio_config(self._config)

    @staticmethod
    def _is_another_choice(old: AudioConfig, new: AudioConfig) -> bool:
        """Whether someone chose another input than old's. LedFx itself stores
        another index when the input moved, fills in an id, and corrects one: it
        counts the inputs with the same name. A config from before that still
        leads to the same input."""
        if new.audio_device_name != old.audio_device_name:
            return True
        if new.audio_device_id in (None, old.audio_device_id):
            return False
        found = audio_devices.find_stored_input(
            new.audio_device_name, new.audio_device_id, new.audio_device
        )
        return found is None or found.id != old.audio_device_id

    @staticmethod
    def _name_the_same_server(old: AudioConfig, new: AudioConfig) -> bool:
        """Whether both choose the same Sendspin or Snapcast server, whatever their
        indexes say (index_now)."""
        return (
            old.audio_device_name == new.audio_device_name
            and network_audio_source(new.audio_device_name) is not None
        )

    @staticmethod
    def _names_another_device(old: AudioConfig | None, new: AudioConfig) -> bool:
        """Whether new names a device that old did not and the open stream is
        not on. The index can be the same: when a Sendspin server is removed,
        the next one takes its index."""
        return (
            old is not None
            and new.audio_device_name not in ("", old.audio_device_name)
            and new.audio_device_name != AudioInputSource.active_device_name()
        )

    def activate(self, list_again: bool = True):
        """Open the stream. A stream change (_change_stream): one at a time.
        If the input is away, PortAudio looks at the devices again first, unless
        list_again is False: they can have gone with the sound server, and come
        back with it."""
        was_away = self._input_away
        listed_before = audio_devices.portaudio_devices()
        try:
            if (
                not was_away
                or not list_again
                or self.recover_device_after_list_change()
            ):
                self._activate_inner()
        except Exception:
            self._note_problem(_cannot_open(self._config.audio_device_name))
            raise
        finally:
            if (
                was_away
                and audio_devices.portaudio_devices() != listed_before
                and not self._ledfx.stopping
            ):
                self._ledfx.events.fire_event(AudioDeviceListChangedEvent())

    def _activate_inner(self):

        # A restart under way ends first: a stream opened during it would not
        # outlive it, and the devices' indexes may change.
        with _portaudio_lock:
            portaudio_was_down = sd is None
            if self._audio is None:
                # None while PortAudio cannot start: only web audio and Sendspin
                # devices are listed then, so no PortAudio stream is opened.
                self._audio = _load_sounddevice()
        # PortAudio's devices are listed first, so if it has just started,
        # every saved index may now point at a different device.
        portaudio_started = portaudio_was_down and sd is not None

        # Enumerate all of the input devices and find the one matching the
        # configured host api and device name
        # One list for both: a device's hostapi is an index into its own.
        portaudio = audio_devices.portaudio_devices()
        input_devices = audio_devices.query_devices(portaudio)

        hostapis = audio_devices.query_hostapis(portaudio)
        # An input added since the list above was read isn't in it yet.
        valid_device_indexes = tuple(
            index
            for index in audio_devices.valid_device_indexes()
            if index < len(input_devices)
        )
        if not valid_device_indexes:
            # There are no valid audio input devices, so we can't activate the audio source.
            # We should never get here, as we check for devices on start-up.
            # This likely just captures if a device is removed after start-up.
            _LOGGER.warning(
                "Audio input device not found. Unable to activate audio source. Deactivating."
            )
            self.deactivate()
            self._note_problem(
                Message("audio_inputs_missing", "LedFx found no audio input.")
            )
            return
        _LOGGER.debug("********************************************")
        _LOGGER.debug("Valid audio input devices:")
        for index in valid_device_indexes:
            hostapi_name = hostapis[input_devices[index]["hostapi"]]["name"]
            device_name = input_devices[index]["name"]
            input_channels = input_devices[index]["max_input_channels"]
            _LOGGER.debug(
                "  [%s] %s: %s (channels: %s)",
                index,
                hostapi_name,
                device_name,
                input_channels,
            )
        _LOGGER.debug("********************************************")
        device_idx = self._config.audio_device
        _LOGGER.info(
            "_activate_inner: configured audio_device=%s "
            "audio_device_name=%r valid_indexes=%s",
            device_idx,
            self._config.audio_device_name,
            valid_device_indexes,
        )

        configured_name = self._config.audio_device_name
        if SENDSPIN_ONLY and not configured_name.startswith(f"{SENDSPIN}:"):
            _LOGGER.warning("Select a Sendspin input to replace %r", configured_name)
            self._note_problem(
                Message(
                    "audio_input_not_sendspin",
                    "LedFx uses only Sendspin inputs here. Choose one of them.",
                )
            )
            return
        network_source = network_audio_source(configured_name)
        if network_source:
            # Its place in input_devices, which the stream opens from: the API
            # can change the servers, and so the indexes, meanwhile.
            device_idx = next(
                (
                    idx
                    for idx, device in enumerate(input_devices)
                    if f"{hostapis[device['hostapi']]['name']}: {device['name']}"
                    == configured_name
                ),
                None,
            )
        elif configured_name and (
            portaudio_started or configured_name.startswith(f"{WEB_AUDIO}:")
        ):
            # Web audio devices follow PortAudio's in the list, and any saved
            # index moves when PortAudio starts after LedFx: go by the name,
            # keeping the saved index when the name is not listed.
            named_idx = self._index_of_chosen(configured_name)
            if named_idx != -1:
                device_idx = named_idx
            self._note_chosen()

        if network_source:
            is_there = device_idx is not None
        else:
            is_there = device_idx in valid_device_indexes
        if not is_there:
            if network_source:
                self._report_server_unavailable(*network_source)
                return

            # Configured device is invalid — resolve the default now
            default_device = self._stand_in_index()
            if device_idx is not None and device_idx > max(valid_device_indexes):
                _LOGGER.warning(
                    "Audio device index %s out of range (max valid: %s). "
                    "Falling back to default device index %s",
                    device_idx,
                    max(valid_device_indexes),
                    default_device,
                )
            else:
                # Get device name safely (input_devices is a tuple, not dict)
                try:
                    device_name = input_devices[device_idx].get(
                        "name", f"index {device_idx}"
                    )
                except (IndexError, KeyError, TypeError):
                    device_name = f"index {device_idx}"
                _LOGGER.warning(
                    "Audio device [%s] '%s' not in valid devices. "
                    "Falling back to default device index %s",
                    device_idx,
                    device_name,
                    default_device,
                )
            device_idx = default_device

        self._prepare_for_blocks()

        samples_to_delay = int(0.001 * self._config.delay_ms * self._config.sample_rate)
        if samples_to_delay:
            self.delay_queue = queue.Queue(maxsize=samples_to_delay)
        else:
            self.delay_queue = None

        def update_device_tracking(device_idx):
            """
            Update class-level tracking of active device index and name.
            Thread-safe with class lock protection.
            """
            inputs = list_inputs(audio_devices.input_devices(portaudio))
            with AudioInputSource._class_lock:
                AudioInputSource._last_active = device_idx
                AudioInputSource._last_input = next(
                    (i for i in inputs if i.index == device_idx), None
                )
                device_name = input_devices[device_idx].get("name", None)
                AudioInputSource._last_device_name = (
                    f"{hostapis[input_devices[device_idx]['hostapi']]['name']}: {device_name}"
                    if device_name
                    else None
                )

        def open_audio_stream(device_idx):
            """
            Opens an audio stream for the specified input device.
            Parameters:
            device_idx (int): The index of the input device to open the audio stream for.
            Behavior:
            - Detects if the device is a Windows WASAPI Loopback device and logs its name and channel count.
            - If the device is a WEB AUDIO device, initializes a WebAudioStream and sets it as the active audio stream.
            - For other devices, initializes an InputStream with the device's default sample rate and other parameters.
            - Initializes a resampler with the "sinc_medium" algorithm, for the mix of the channels.
            - Logs the name of the opened audio source.
            - Starts the audio stream and sets the audio stream active flag to True.
            """

            device = input_devices[device_idx]
            is_wasapi = hostapis[device["hostapi"]]["name"] == "Windows WASAPI"
            is_loopback = is_wasapi and "Loopback" in device["name"]
            # None is all channels: _take_block mixes them. Asked for one of a
            # WASAPI input, PortAudio takes the left one of two, and refuses more.
            # On Mac and Linux, more than one behaved poorly.
            channels = None if is_wasapi else 1
            if is_loopback:
                _LOGGER.info(
                    "Loopback device detected: %s with %s channels",
                    device["name"],
                    device["max_input_channels"],
                )

            # Web audio, Sendspin and Snapcast fill their gaps themselves.
            silence_feed: SilenceFeed | None = None
            if hostapis[device["hostapi"]]["name"] == WEB_AUDIO:
                stream = ledfx.api.websocket.ACTIVE_AUDIO_STREAM = WebAudioStream(
                    device["client"],
                    self._audio_sample_callback,
                    self._config.sample_rate,
                    self._ledfx.loop,
                )
            elif SENDSPIN_AVAILABLE and hostapis[device["hostapi"]]["name"] == SENDSPIN:
                from ledfx.sendspin.stream import SendspinAudioStream

                _LOGGER.debug(
                    "Opening SendspinAudioStream for '%s'",
                    device["name"],
                )
                stream = SendspinAudioStream(
                    device["sendspin_config"],
                    self._audio_sample_callback,
                    instance_id=self._ledfx.config.instance_id,
                    ledfx=self._ledfx,
                    silence_observer=self._silence_observer,
                    name=device["name"],
                    on_problem=self._note_stream_problem,
                )
            elif hostapis[device["hostapi"]]["name"] == SNAPCAST_HOSTAPI:
                stream = SnapcastAudioStream(
                    device["snapcast_config"],
                    self._audio_sample_callback,
                    instance_id=self._ledfx.config.instance_id,
                    ledfx=self._ledfx,
                    name=device["name"],
                    on_problem=self._note_stream_problem,
                )
                # A missing server counts as silence until told otherwise.
                self._silence_observer.report_source_unknown("snapcast_opened")
            elif self._audio is None:
                raise OSError("PortAudio is not running")
            else:
                # One for all streams: a quiet input can be opened again and again.
                if self._silence_feed is None:
                    self._silence_feed = SilenceFeed(
                        self._ledfx.loop, self._hear_silence
                    )
                silence_feed = self._silence_feed
                stream = self._audio.InputStream(
                    samplerate=int(device["default_samplerate"]),
                    device=device_idx,
                    callback=self._portaudio_callback(),
                    dtype=np.float32,
                    latency="low",
                    blocksize=int(
                        device["default_samplerate"] / self._config.sample_rate
                    ),
                    # only pass channels if we set it to something other than None
                    **({"channels": channels} if channels is not None else {}),
                )
                self._portaudio_stream = stream
                # Until now the answer for the last stream stood here, but the stall
                # watch reopens nothing during a stream change.
                self._may_pause = is_loopback or not is_stalled_when_quiet(
                    hostapis[device["hostapi"]]["name"], device["name"]
                )

            if self._ledfx.stopping:
                # The driver was slow to make it. The next core may have
                # opened its own by now.
                stream.close()
                return
            AudioInputSource._stream = stream

            # Flat to 13 kHz. sinc_fastest falls off from 11 kHz, which costs the
            # high melbank's top band more than half its level. sinc_best would
            # hold the sound back 5 ms; this one holds it back 1.5 ms.
            self.resampler = samplerate.Resampler("sinc_medium", channels=1)

            _LOGGER.info(
                "Audio source opened: %s: %s",
                hostapis[device["hostapi"]]["name"],
                device.get("name", device.get("client")),
            )

            self._stream_problem = None
            stream.start()
            with AudioInputSource._class_lock:
                wanted = not self._ledfx.stopping
                if wanted:
                    AudioInputSource._audio_stream_active = True
                elif AudioInputSource._stream is stream:
                    AudioInputSource._stream = None
            if not wanted:
                stream.close()
                return
            self._problem = None
            # A stand-in can open again without a new try of the chosen one.
            chosen_idx = self._index_of_chosen(self._config.audio_device_name)
            if chosen_idx in (-1, device_idx):
                self.refused_input = None
            self._input_away = False
            call_on_loop(self._ledfx.loop, self._stall_watch.start)
            if silence_feed is not None:
                call_on_loop(
                    self._ledfx.loop,
                    silence_feed.start,
                    lambda: AudioInputSource._stream is stream,
                    self._config.sample_rate,
                )

        def restart_and_list_again() -> bool:
            """Restart PortAudio (clears poisoned state from WDM-KS devices)
            and read the devices again: the indexes from before may belong to
            other devices now. Returns whether PortAudio runs. One that never
            started is not to blame, and stays as it is."""
            nonlocal portaudio, input_devices, hostapis
            if self._ledfx.stopping or sd is None:
                return False
            self.deactivate()
            if not self.restart_portaudio(self._ledfx):
                return False
            portaudio = audio_devices.portaudio_devices()
            input_devices = audio_devices.query_devices(portaudio)
            hostapis = audio_devices.query_hostapis(portaudio)
            return True

        is_in_use = False  # whether another program has the one that failed last

        def try_open_device(dev_idx: int | None) -> bool:
            """Open an audio device, if there is one. Returns whether it
            opened."""
            nonlocal is_in_use
            if dev_idx is None or self._ledfx.stopping:
                return False
            try:
                with com_on_this_thread():
                    open_audio_stream(dev_idx)
                if not self._ledfx.stopping:
                    update_device_tracking(dev_idx)
                return True
            except (getattr(sd, "PortAudioError", OSError), OSError) as err:
                host_api = hostapis[input_devices[dev_idx]["hostapi"]]["name"]
                own = _wasapi_error(err) if host_api == "Windows WASAPI" else None
                is_in_use = own is not None and own[0] == _AUDCLNT_E_DEVICE_IN_USE
                _LOGGER.warning(
                    "Audio device [%s] failed: %s%s",
                    dev_idx,
                    err,
                    "" if own is None else f" (Windows: {own[0]:#x} {own[1]})",
                )
                return False

        # Audio device startup sequence:
        # PortAudio's internal state may be poisoned at startup
        # (e.g. WDM-KS devices interfere during initial enumeration).
        # Recovery: try configured → reinit + retry configured → reinit + fallback
        if try_open_device(device_idx):
            self._persist_active_device_config()
            return

        if network_source:
            if not self._ledfx.stopping:
                self.deactivate()
                self._report_server_unavailable(*network_source)
            return

        _LOGGER.info("Reinitializing PortAudio and retrying device [%s]...", device_idx)
        listed = list_inputs(audio_devices.input_devices(portaudio))
        tried = next((i for i in listed if i.index == device_idx), None)
        failed_idx = device_idx
        if tried is not None and restart_and_list_again():
            find = find_very_same if self._input_away else find_again
            found = find(list_inputs(audio_devices.input_devices(portaudio)), tried)
            failed_idx = None if found is None else found.index
            if found is not None and try_open_device(found.index):
                same_card = find_same_card([found], tried)
                if same_card and self._config.audio_device_id == tried.id:
                    # Its id counts the equal cards, which may have changed.
                    self._set_config(audio_device_id=same_card.id)
                    self._persist_config()
                _LOGGER.info(
                    "Audio device [%s] opened successfully after PortAudio reinit.",
                    found.index,
                )
                self._persist_active_device_config()
                return

        # After a stall, the stand-in can be the very input that has just failed.
        has_stand_in = not self._input_away or (
            self._stand_in_index() not in (None, failed_idx)
        )
        if has_stand_in and restart_and_list_again():
            fallback_device = self._stand_in_index()
            _LOGGER.info("Falling back to default device [%s]...", fallback_device)
            if try_open_device(fallback_device):
                self.refused_input = (
                    None if tried is None else RefusedInput(tried.id, is_in_use)
                )
                self._persist_active_device_config()
                return

        if self._ledfx.stopping:
            return
        _LOGGER.warning(
            "All audio devices failed - please retry or select a different device."
        )
        if self._input_away:
            # Another input can have its index by now.
            found_idx = self._index_of_chosen(configured_name)
            self._update_device_config(None if found_idx == -1 else found_idx)
        self.deactivate()
        self._note_problem(_cannot_open(configured_name))

    @staticmethod
    def deactivate() -> None:
        """Close the stream, if one is open. A driver that fails to is logged:
        its device may be gone."""
        # Outside the lock, to avoid deadlock with the audio callback: its
        # thread may be waiting to complete, and if it needs any locks, holding
        # the lock while closing the stream creates a circular wait.
        # Every kind of stream stops as it closes. No stop() first: PortAudio's
        # waits for the blocks under way, for ever if PipeWire has restarted.
        stream_to_close = None
        with AudioInputSource._class_lock:
            if AudioInputSource._stream:
                stream_to_close = AudioInputSource._stream
                AudioInputSource._stream = None
            AudioInputSource._audio_stream_active = False

        if stream_to_close is None:
            return
        try:
            stream_to_close.close()
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("The audio stream did not close: %s", err)
        else:
            _LOGGER.info("Audio source closed.")

    def _should_always_keep_active(self):
        """Check if the current audio source should stay active regardless of subscribers."""
        configured_name = (
            self._config.audio_device_name if hasattr(self, "_config") else ""
        )
        if is_snapcast_device(configured_name):
            return self._ledfx.config.snapcast_always_on and not SENDSPIN_ONLY
        return (
            self._ledfx.config.sendspin_always_on
            and hasattr(self, "_config")
            and self.sendspin_chosen(self._config)
        )

    @staticmethod
    def sendspin_chosen(audio: AudioConfig) -> bool:
        """Whether the chosen input is a Sendspin server: by name, or by index
        for configs from before the name was stored. A stored name decides
        alone, as indexes move when the device list changes."""
        if audio.audio_device_name or SENDSPIN_ONLY:
            return audio.audio_device_name.startswith(f"{SENDSPIN}:")
        return is_sendspin_device(
            audio.audio_device,
            audio_devices.query_devices,
            audio_devices.query_hostapis,
        )

    def subscribe(self, callback: Callable[[], object]) -> Self:
        """Registers a callback with the input source, and opens the stream
        if it is closed, in turn with other stream changes: during a close,
        the subscribe returns at once and the stream opens again once the
        close is done. A stop armed when the last subscriber left is
        cancelled, on the loop: asked for before the open, whose own idle
        check may arm a new one. Returns this source, as a SoundFeed does."""
        self._add_callback(callback)
        self._idle_period.next()
        call_on_loop(self._ledfx.loop, self._cancel_idle_stop)
        self._change_stream(self._open_if_wanted)
        return self

    def _add_callback(self, callback: Callable[[], object]) -> None:
        with self._callbacks_lock:
            self._callbacks = (*self._callbacks, callback)

    def _remove_callback(self, callback: Callable[[], object]) -> None:
        with self._callbacks_lock:
            left = list(self._callbacks)
            if callback in left:
                left.remove(callback)
            self._callbacks = tuple(left)
        self._failing_callbacks.discard(callback)

    def _add_own_callbacks(self, *callbacks: Callable[[], object]) -> None:
        """Register the source's own work on every block, as the analysis
        does. It runs while the stream is open but does not keep it open,
        so building a source opens no stream."""
        with self._callbacks_lock:
            self._callbacks = (*self._callbacks, *callbacks)
            self._subscriber_threshold = len(self._callbacks)

    def unsubscribe(self, callback: Callable[[], object]) -> None:
        """Unregisters a callback with the input source. Safe from any
        thread: a render thread lets go of a transition's old effect. The
        loop then arms the stream's stop, if nothing else listens."""
        self._remove_callback(callback)
        self._idle_period.next()
        call_on_loop(self._ledfx.loop, self._arm_idle_stop)

    def update_config_in_turn(self, config):
        """update_config, as a stream change: a close under way finishes
        first, then the stream is opened again if the new config wants it.
        The audio service's way to change the config."""
        self._change_stream(self.update_config, config)

    def open_stream(self) -> None:
        """Open the stream if something wants it, as a stream change. The
        audio service calls it once it has started the source."""
        self._change_stream(self._open_if_wanted)

    def reopen_stream(self) -> None:
        """Close the stream and open it again if something still wants it
        (an effect listening, or Sendspin's always-on), as a stream change.
        The stream reads its settings when it opens."""
        self._change_stream(self._reopen)

    def reopen_stream_on(self, device_name: str) -> None:
        """reopen_stream, if the stream is on this device by then: its settings
        changed. If it is not, but the device is the chosen input, open_stream:
        the stream may have failed to open with the old settings."""
        self._change_stream(self._reopen_if_on, device_name)

    def open_stream_on(self, device_name: str) -> None:
        """open_stream, if this device is the chosen input by then: it has just
        been added."""
        self._change_stream(self._open_if_chosen, device_name)

    def take_up(self, device_name: str) -> None:
        """open_stream_on, also when the stream is on another input, which was
        opened while this device was away."""
        self._change_stream(self._take_up_if_chosen, device_name)

    def close_stream(self, device_name: str) -> None:
        """Close the stream if it is on this device, as a stream change."""
        self._change_stream(self._close_if_on, device_name)

    def handle_device_list_change_in_turn(self, on_done: OnDone | None = None) -> None:
        """recover_device_after_list_change, as a stream change, then open the
        stream if something wants it, whether or not it was open before. on_done
        is called after that, on any thread, with the error if it failed."""
        if on_done is None:
            self._change_stream(self._recover_after_device_list_change)
        else:
            self._change_stream(self._recover_and_tell, on_done)

    def _change_stream(self, change: Callable[[*_Args], None], *args: *_Args) -> None:
        """Make change(*args), in turn with the other stream changes. Safe
        from any thread. With no change under way, it runs on this thread, or
        off the loop if this is the loop's, with any others asked for
        meanwhile. Otherwise this returns at once, and the thread making the
        change under way makes this one after it."""
        with self._stream_lock:
            self._stream_changes.append(partial(change, *args))
            if self._changing_stream:
                return
            self._changing_stream = True
        off_the_loop(self._ledfx.loop, self._make_stream_changes, name="Audio change")

    def _make_stream_changes(self) -> None:
        """Make the stream changes asked for, in order, until none is left.
        Outside the lock: a Sendspin stream's close can take seconds. A
        change that fails is logged and the next one runs. After a
        KeyboardInterrupt or SystemExit in a change, the ones left wait for
        the next change asked for: LedFx is exiting, and its shutdown asks
        for one."""
        while True:
            with self._stream_lock:
                # Let go of the turn under the same lock as the check, so a
                # change asked for just after is not left to nobody.
                if not self._stream_changes:
                    self._changing_stream = False
                    return
                change = self._stream_changes.popleft()
            try:
                self._make_and_tell(change)
            except Exception:
                _LOGGER.exception("Audio stream change %s failed", change.func.__name__)
            except BaseException:
                # KeyboardInterrupt or SystemExit goes on to the caller. The
                # next caller takes the turn and makes the changes left.
                with self._stream_lock:
                    self._changing_stream = False
                raise

    def _make_and_tell(self, change: Callable[[], None]) -> None:
        """Make a stream change, and tell the clients if they would see it, also
        when it fails."""
        before = self._input_state()
        try:
            change()
        finally:
            if self._input_state() != before and not self._ledfx.stopping:
                self._ledfx.events.fire_event(
                    ResourceChangedEvent(Resource.AUDIO_DEVICE, None)
                )

    def _input_state(self) -> tuple[bool, str | None, RefusedInput | None, Told | None]:
        """What clients see of the stream: whether it is open, on which input,
        in place of which one, and what is wrong."""
        return (
            self.stream_active(),
            self.active_device_name(),
            self.refused_input,
            self.input_problem(),
        )

    def _open_if_wanted(self) -> None:
        """A stream change: open the stream if it is closed and something
        wants it. Then the loop checks for the idle stop again: a subscriber
        that left while the stream opened, here or in a hotplug's reopen,
        found no open stream to stop."""
        if self.wants_stream() and not AudioInputSource._audio_stream_active:
            self.activate()
        call_on_loop(self._ledfx.loop, self._arm_idle_stop)

    def _close_if_on(self, device_name: str) -> None:
        """A stream change: close the stream, unless a change made since has
        opened one on another device."""
        if AudioInputSource._last_device_name == device_name:
            _LOGGER.info("%s was removed; closing its stream.", device_name)
            self.deactivate()

    def _reopen_if_on(self, device_name: str) -> None:
        """A stream change: _reopen if the stream is on this device, or else
        _open_if_chosen."""
        if AudioInputSource._last_device_name == device_name:
            _LOGGER.info("%s changed; reopening its stream.", device_name)
            self._reopen()
        else:
            self._open_if_chosen(device_name)

    def _open_if_chosen(self, device_name: str) -> None:
        """A stream change: _open_if_wanted, if this device is the chosen
        input. A newer choice wins, also one still waiting its turn: the
        shared config has it already, and its own change opens its stream."""
        if self._is_chosen(device_name):
            self._open_if_wanted()

    def _take_up_if_chosen(self, device_name: str) -> None:
        """A stream change: _open_if_chosen, and leave another input for it."""
        if not self._is_chosen(device_name):
            return
        if self.stream_active() and self.active_device_name() != device_name:
            self._reopen()
        else:
            self._open_if_wanted()

    def _is_chosen(self, device_name: str) -> bool:
        """Whether this device is the chosen input, and no newer choice waits its
        turn."""
        chosen = self._ledfx.config.audio.audio_device_name
        return self._config.audio_device_name == device_name == chosen

    def _reopen(self) -> None:
        """A stream change: close the stream, then open it if wanted."""
        self.deactivate()
        self._open_if_wanted()

    def _see_input(self) -> SeenInput | None:
        """What the stall watch goes by, or None if the open stream or, without
        one, the chosen input isn't PortAudio's, or LedFx is stopping. Safe from
        any thread."""
        if self._ledfx.stopping:
            return None
        ended = False
        # A stream is closed only after it was taken from here, under this lock.
        # So PortAudio still has it while it is asked.
        with AudioInputSource._class_lock:
            stream = (
                AudioInputSource._stream
                if AudioInputSource._audio_stream_active
                else None
            )
            if stream is not None:
                own = self._portaudio_stream
                if own is None or stream is not own:
                    return None
                try:
                    ended = not own.active
                except Exception as err:  # noqa: BLE001
                    _LOGGER.debug("PortAudio does not know the stream: %s", err)
                    ended = True
        audio = self._ledfx.config.audio
        host_api, _name = split_name(audio.audio_device_name)
        if stream is None and host_api in _OWN_HOST_APIS:
            return None
        waits_its_turn = self._is_another_choice(self._config, audio)
        return SeenInput(
            chosen=audio if waits_its_turn else self._choices,
            stream=stream,
            blocks=self._blocks_done,
            ended=ended,
            should_send=self._should_send(is_open=stream is not None and not ended),
        )

    def _should_send(self, is_open: bool) -> bool:
        """Whether something is wrong if no block comes."""
        # A close would wait for a callback at work, for ever if an effect hangs
        # in it.
        if not self.wants_stream() or self._in_callback:
            return False
        if not self._may_pause:
            return True
        # While PipeWire is away, PipeWireWatch goes first.
        return not is_open and not self._ledfx.audio_service.pipewire_is_away()

    def _see_input_on_the_loop(self) -> SeenInput | None:
        """The same between two stream changes: during one, no block is due."""
        seen = self._see_input()
        if seen is None or not self._changing_stream:
            return seen
        return replace(seen, should_send=False)

    def _reopen_after_a_stall(self, seen: SeenInput) -> None:
        self._change_stream(self._reopen_if_still_stalled, seen)

    def _reopen_if_still_stalled(self, seen: SeenInput) -> None:
        """A stream change: _reopen, if the input is as the stall watch saw it.
        A newer choice of input wins, also one still waiting its turn. The first
        try that fails says why, and those after it say the same at debug."""
        now = self._see_input()
        if (
            now is None
            or not now.should_send
            or (now.chosen, now.stream, now.blocks)
            != (seen.chosen, seen.stream, seen.blocks)
        ):
            return
        call_on_loop(self._ledfx.loop, self._stall_watch.tried)
        repeated = (logging.WARNING,) if self._input_away else ()
        self._input_away = True
        with _logged_at_debug(logging.INFO, *repeated):
            self.deactivate()
            # An open that fails restarts PortAudio by itself, so it is needed at
            # once only if the last one failed. But pipewire-pulse takes the name of
            # a source that is gone, and gives the default one.
            self.activate(list_again=seen.stream is None or self._may_pause)
        call_on_loop(self._ledfx.loop, self._arm_idle_stop)

    def _recover_after_device_list_change(self) -> None:
        """A stream change: a hotplug refresh. Listeners hear of the new
        list once it is rescanned, and a subscriber that came during the
        refresh gets its stream here. An input that was away can have been
        unplugged: a stand-in may open again."""
        self._note_chosen()  # before the list changes, and strictly after a stall
        self._input_away = False
        may_open = self.recover_device_after_list_change()
        if self._ledfx.stopping:
            return
        self._ledfx.events.fire_event(AudioDeviceListChangedEvent())
        if may_open:
            self._open_if_wanted()

    def _recover_and_tell(self, on_done: OnDone) -> None:
        """A stream change: the same, for one who waits for its end."""
        try:
            self._recover_after_device_list_change()
        except Exception as error:
            on_done(error)
            raise
        on_done(None)

    def release_unused_stream(self) -> None:
        """Sendspin's always-on no longer holds the stream open: stop it now,
        off the loop, if nothing but the analysis listens. Loop only."""
        self._cancel_idle_stop()
        if self._is_idle():
            self._stop_if_idle(self._idle_period.current())

    def wants_stream(self) -> bool:
        """Whether something keeps the stream open: an effect listening, or
        Sendspin's always-on. Nothing does once LedFx is stopping."""
        if self._ledfx.stopping:
            return False
        return (
            len(self._callbacks) > self._subscriber_threshold
            or self._should_always_keep_active()
        )

    def _is_idle(self) -> bool:
        """Whether the stream is open with no subscriber but the analysis."""
        return (
            len(self._callbacks) <= self._subscriber_threshold
            and AudioInputSource._audio_stream_active
        )

    def _arm_idle_stop(self) -> None:
        """Loop only. If the stream is idle, stop it STREAM_IDLE_SECONDS from
        now. Replaces a stop already armed. Not while LedFx is stopping:
        close_for_shutdown closes the stream, idle or not."""
        self._cancel_idle_stop()
        if self._ledfx.stopping or not self._is_idle():
            return
        self._idle_stop = self._ledfx.loop.call_later(
            STREAM_IDLE_SECONDS, self._stop_if_idle, self._idle_period.current()
        )

    def _cancel_idle_stop(self) -> None:
        """Loop only."""
        if self._idle_stop is not None:
            self._idle_stop.cancel()
            self._idle_stop = None

    def _stop_if_idle(self, idle_period: GenerationTicket) -> None:
        """Loop only. The stop, as a stream change, for the idle period it was
        armed in."""
        self._idle_stop = None
        self._change_stream(self._close_if_still_idle, idle_period)

    def _close_if_still_idle(self, idle_period: GenerationTicket) -> None:
        """A stream change: check_and_deactivate, unless a subscribe or an
        unsubscribe has started a new idle period since the stop was queued
        (the new one arms its own stop)."""
        if idle_period.is_current():
            self.check_and_deactivate()

    async def close_for_shutdown(self) -> None:
        """Loop only. Close the stream, whoever listens, and wait for it, but
        at most SHUTDOWN_CLOSE_SECONDS. The next core of an in-place restart
        shares the class's stream state: a stream left open looks open to it,
        and it opens none of its own.

        LedFx is stopping, so nothing opens the stream after this
        (wants_stream). An open or a close under way on another thread
        finishes first. No stream change runs in the executor, as the stop
        waits for all of its work: a driver can hang."""
        self._cancel_idle_stop()
        self._stall_watch.stop()
        if self._silence_feed is not None:
            self._silence_feed.stop()
        loop = asyncio.get_running_loop()
        closed = asyncio.Event()
        off_the_loop(
            loop,
            self._change_stream,
            self._close_and_tell,
            loop,
            closed,
            name="Audio change",
        )
        try:
            await asyncio.wait_for(closed.wait(), SHUTDOWN_CLOSE_SECONDS)
        except TimeoutError:
            _LOGGER.warning(
                "The audio stream is still busy after %s s; LedFx stops without "
                "waiting for it.",
                SHUTDOWN_CLOSE_SECONDS,
            )
            # Later, these would find the next core's stream and close it. An
            # open still under way closes its own (open_audio_stream).
            with self._stream_lock:
                self._stream_changes.clear()

    def _close_and_tell(
        self, loop: asyncio.AbstractEventLoop, closed: asyncio.Event
    ) -> None:
        """A stream change: close the stream, then set closed on the loop."""
        try:
            self.deactivate()
        finally:
            call_on_loop(loop, closed.set)

    def check_and_deactivate(self):
        """Stop the stream if nothing but the analysis listens and Sendspin's
        always-on does not keep it open. Blocks while the stream closes."""
        if self._should_always_keep_active():
            _LOGGER.debug("Network audio always-on active, skipping deactivate")
            return
        if self._is_idle():
            self.deactivate()

    def _portaudio_callback(self) -> Callable[..., None]:
        """_audio_sample_callback for a new stream of PortAudio, which starts the
        stream's thread itself. The first block names that."""
        has_a_name = False

        def callback(*block: object) -> None:
            nonlocal has_a_name
            if not has_a_name:
                has_a_name = True
                threading.current_thread().name = "Audio: PortAudio"
            self._audio_sample_callback(*block)

        return callback

    def _audio_sample_callback(self, in_data, frame_count, time_info, status):
        """Callback for when a new audio sample is acquired"""
        if self._silence_feed is not None:
            self._silence_feed.sound_came()
        self._in_callback = True
        try:
            self._take_block(in_data, status)
        finally:
            self._in_callback = False

    def _take_block(self, in_data: Buffer, status: "CallbackFlags | None") -> None:
        # Web audio and Sendspin have no status: only PortAudio reports one.
        if status and status.input_overflow:
            self._input_overflows.count_one()

        if isinstance(in_data, np.ndarray) and in_data.ndim == 2:
            # PortAudio's: a row for each moment, with a column for each channel.
            in_data = in_data.mean(axis=1)
        raw_sample = np.frombuffer(in_data, dtype=np.float32)

        in_sample_len = len(raw_sample)
        out_sample_len = MIC_RATE // self._config.sample_rate

        if in_sample_len != out_sample_len:
            # Simple resampling
            processed_audio_sample = self.resampler.process(
                raw_sample,
                out_sample_len / in_sample_len,
            )
        else:
            processed_audio_sample = raw_sample

        if len(processed_audio_sample) != out_sample_len:
            _LOGGER.debug(
                "Discarded malformed audio frame - %s samples, expected %s",
                len(processed_audio_sample),
                out_sample_len,
            )
            return

        with self.block_lock:
            self._delay_and_analyse(processed_audio_sample)
        self._blocks_done += 1

    def _hear_silence(self) -> None:
        """Hear a block of silence, as the open stream sends nothing. The stall watch
        doesn't count it. Loop only."""
        # Never wait for the audio thread: an effect can hang in its block.
        if not self.block_lock.acquire(blocking=False):
            return
        try:
            self._delay_and_analyse(
                np.zeros(MIC_RATE // self._config.sample_rate, dtype=np.float32)
            )
        except Exception as err:  # noqa: BLE001 - sound fails too: the stall watch says so
            _LOGGER.debug("Could not hear the silence: %r", err)
        finally:
            self.block_lock.release()

    def _delay_and_analyse(self, sample: NDArray[np.float32]) -> None:
        """Work out this block, or with a delay the one whose time has come. The caller
        holds block_lock."""
        if self.delay_queue:
            # A block that needed no resampling is a view of PortAudio's
            # buffer, which the next block overwrites.
            delayed_sample = sample.copy()
            try:
                self.delay_queue.put_nowait(delayed_sample)
            except queue.Full:
                self._raw_audio_sample = self.delay_queue.get_nowait()
                self.delay_queue.put_nowait(delayed_sample)
                self._analyse()
        else:
            self._raw_audio_sample = sample
            self._analyse()

    def _analyse(self) -> None:
        """Work out the new block and tell everybody. The caller holds block_lock."""
        self.block_number += 1
        self.pre_process_audio()
        self._invalidate_caches()
        self._invoke_callbacks()

    def _invoke_callbacks(self):
        """Tell every subscriber about the new block."""
        put_off = [callback for callback in self._callbacks if not self.tell(callback)]
        for callback in put_off:
            self.tell(callback)  # its frame may have ended meanwhile

    def tell(self, callback: Callable[[], object]) -> bool:
        """Tell one subscriber about the new block. False if it puts it off. The
        caller holds block_lock.

        One that fails is logged and skipped: PortAudio ends a stream whose
        callback raises. It is logged again only once it has worked since,
        or a broken effect would fill the log 60 times a second.
        """
        try:
            has_heard = callback() is not PUT_OFF
        except Exception:
            if callback not in self._failing_callbacks:
                self._failing_callbacks.add(callback)
                _LOGGER.exception("Audio subscriber %r failed", callback)
            return True
        if has_heard:
            self._failing_callbacks.discard(callback)
        return has_heard

    def _invalidate_caches(self):
        """Invalidates the necessary cache"""

    def pre_process_audio(self):
        """
        Pre-processing stage that will run on every sample, only
        core functionality that will be used for every audio effect
        should be done here. Everything else should be deferred until
        queried by an effect.
        """
        # clean up nans that have been mysteriously appearing..
        self._raw_audio_sample[np.isnan(self._raw_audio_sample)] = 0

        # Calculate the current volume for silence detection
        self._volume = 1 + aubio.db_spl(self._raw_audio_sample) / 100
        self._volume = max(0, min(1, self._volume))
        self._volume_filter.update(self._volume)
        self._volume_measured_at = time.monotonic()

        # Calculate the frequency domain from the filtered data and
        # force all zeros when below the volume threshold
        self._silence_observer.report_volume(self._volume_filter.value)
        if self.is_loud():
            self._processed_audio_sample = self._raw_audio_sample

            # Perform a pre-emphasis to balance the highs and lows
            if self.pre_emphasis:
                self._processed_audio_sample = self.pre_emphasis(self._raw_audio_sample)

            # Pass into the phase vocoder to get a windowed FFT
            self._frequency_domain = self._phase_vocoder(self._processed_audio_sample)
        else:
            self._frequency_domain = self._frequency_domain_null

    @overload
    def audio_sample(self, raw: Literal[True]) -> NDArray[np.float32]: ...
    @overload
    def audio_sample(self, raw: bool = False) -> NDArray[np.float32] | None: ...
    def audio_sample(self, raw: bool = False) -> NDArray[np.float32] | None:
        """Returns the raw audio sample"""

        if raw:
            return self._raw_audio_sample
        return self._processed_audio_sample

    def frequency_domain(self):
        return self._frequency_domain

    @property
    def min_volume(self) -> float:
        """The volume below which a sample counts as silence."""
        return self._config.min_volume

    @staticmethod
    def stream_active() -> bool:
        """Whether an audio stream is open. Every source shares the one stream."""
        return AudioInputSource._audio_stream_active

    @staticmethod
    def active_device_name() -> str | None:
        """The name of the device the open stream uses, or None."""
        with AudioInputSource._class_lock:
            if not AudioInputSource._audio_stream_active:
                return None
            return AudioInputSource._last_device_name

    @staticmethod
    def active_input() -> AudioInput | None:
        """The input that is open, or None when none is, or when it has left
        the list. Safe from any thread."""
        with AudioInputSource._class_lock:
            if not AudioInputSource._audio_stream_active:
                return None
            full_name = AudioInputSource._last_device_name
            index = AudioInputSource._last_active
        if full_name is None:
            return None
        return audio_devices.find_stored_input(full_name, "", index)

    def measured_volume(self) -> float | None:
        """The filtered volume LedFx hears now, or None while it hears
        nothing: the stream is closed, or has sent no block for
        VOLUME_VALID_SECONDS. Safe from any thread."""
        measured_at = self._volume_measured_at
        if (
            measured_at is None
            or not self.stream_active()
            or time.monotonic() - measured_at > VOLUME_VALID_SECONDS
        ):
            return None
        return self._volume_filter.value

    def volume(self, filtered=True):
        if filtered:
            return self._volume_filter.value
        return self._volume

    def is_loud(self) -> bool:
        """Whether this block counts as sound: it is louder than min_volume."""
        volume = self.volume()
        return volume is not None and volume > self.min_volume


# Centre of aubio's tempo prior for each tempo_range choice, in bpm. "auto"
# keeps aubio's own prior, and "custom" takes tempo_bpm.
AUBIO_DEFAULT_TEMPO_PRIOR_BPM = 120.0
TEMPO_RANGE_BPM: dict[str, float] = {"slow": 90.0, "house": 128.0, "fast": 170.0}

# Song sections, as aubio.sections reports them (SongSection.section).
SECTION_OTHER, SECTION_BUILDUP, SECTION_DROP, SECTION_BREAKDOWN = 0, 1, 2, 3
_PART_OF_SECTION: dict[int, SongPart] = {
    SECTION_OTHER: "normal",
    SECTION_BUILDUP: "build",
    SECTION_DROP: "drop",
    SECTION_BREAKDOWN: "breakdown",
}
# aubio.sections' model is trained on 1024-point windows: built with LedFx's
# fft_size (4096) instead, it misses breakdowns and drops it finds at 1024.
# Its window stays 1024 whatever fft_size is; hop and rate are the analysis's.
SECTIONS_WIN = 1024
# The model also learned from the beats of this tracker, with a window of FFT_SIZE:
# with beatnn's it finds fewer drops.
SECTIONS_TEMPO_METHOD = "specflux"


@dataclass(frozen=True)
class SongSection:
    """One audio block's reading of aubio-ledfx's section tracker."""

    section: int  # SECTION_OTHER, SECTION_BUILDUP, SECTION_DROP or SECTION_BREAKDOWN
    intensity: float  # 0 (breakdown) to 1 (drop)
    riser: float  # 0 to 1: rises over the beats before an expected drop
    drop_start: bool  # a drop starts on this block

    @property
    def part(self) -> SongPart:
        """The section, as clients are told it."""
        return _PART_OF_SECTION[self.section]


@dataclass(frozen=True)
class HeldNotes:
    """The notes aubio-ledfx's note finder holds on one audio block, one slot
    each (aubio.notefinder.MAXNOTES slots)."""

    positions: np.ndarray  # 0 (C) to 12 on the circle of pitch classes; -1: no note
    strengths: np.ndarray  # fast strength, 0 to 1
    slow_strengths: np.ndarray  # slow strength, 0 to 1
    ids: np.ndarray  # kept while the note lasts; 0: no note


# The tempo methods that API v1 offers. aubio takes the names of its onset methods
# too; a config may still use one.
TEMPO_METHODS = ["default", "beatnn"]
# The settings page offers this one too: a larger network, on a thread of its own
# (ledfx/effects/live_beat.py). beatnn runs beside it, for when it has no answer.
LIVE_BEAT = "livebeat"


def aubio_tempo_method(name: str) -> str:
    """What aubio calls the tempo method that LedFx calls name. "default" is the
    beat tracker of LedFx 2. aubio's own "default" is another one from aubio-ledfx
    1.2.0 on."""
    return "specflux" if name == "default" else name


@lru_cache(maxsize=64)
def known_tempo_method(name: str) -> str:
    """name, when aubio can find beats with it: also a method that the settings
    page does not offer. A ValueError otherwise."""
    if name == LIVE_BEAT:
        return name
    try:
        aubio.tempo(aubio_tempo_method(name), FFT_SIZE, MIC_RATE // 60, MIC_RATE)
    except (RuntimeError, ValueError):  # a ValueError for a NUL character
        offered = ", ".join([*TEMPO_METHODS, LIVE_BEAT])
        raise BadValue(
            Message(
                "tempo_method_unknown",
                "LedFx doesn't know this tempo method. Use {methods}",
                methods=offered,
            )
        ) from None
    return name


# Where in a beat the oscillators rest when no more beats come: just before the
# next one.
_END_OF_BEAT = 0.999

# Analysis settings a running analysis takes without being rebuilt. A rebuild
# starts a new tempo tracker, which needs a few seconds to find the beat again.
_LIVE_ANALYSIS_KEYS = frozenset(
    {
        "min_volume",
        "tempo_range",
        "tempo_bpm",
        "beat_oscillator_source",
        "beat_advance_ms",
        "beat_hold_s",
    }
)


def tempo_prior_bpm(config: AudioConfig) -> float | None:
    """The prior centre config asks for, or None to keep aubio's own."""
    if config.tempo_range == "auto":
        return None
    if config.tempo_range == "custom":
        return float(config.tempo_bpm)
    return TEMPO_RANGE_BPM[config.tempo_range]


def apply_tempo_prior(tempo: aubio.tempo, config: AudioConfig) -> None:
    """Centre the tempo's prior on config's tempo range. aubio takes a
    new prior while it tracks, from its next tempo estimate. A fresh tracker
    on "auto" is left alone; one with another centre goes back to aubio's
    120 bpm. Also has it report its beats config.beat_advance_ms early, and go on
    with them through config.beat_hold_s of silence."""
    centre = tempo_prior_bpm(config)
    tempo.set_phase_advance_ms(config.beat_advance_ms)
    tempo.set_hold_s(config.beat_hold_s)
    if centre is None:
        centre = AUBIO_DEFAULT_TEMPO_PRIOR_BPM
    if tempo.get_prior() == centre and tempo.get_prior_width() == 1.0:
        return
    try:
        tempo.set_prior(centre, 1.0)
    except ValueError as e:
        # Only when the tracker's tempo range, set by the audio frame rate,
        # leaves the centre out.
        _LOGGER.warning("Could not centre the tempo prior on %s bpm: %s", centre, e)


def phase_oscillator_enabled(config: AudioConfig) -> bool:
    """Whether config's beat oscillator follows aubio's beat phase."""
    return config.beat_oscillator_source == "phase"


# Onset detection window, in samples at MIC_RATE (the hop stays one frame).
# Measured on 2026-12-17 on the 23 full mixes of MDB Drums at 30 kHz and hop
# 500: hfc with the 4096-sample window reported onsets a median 103 ms late
# and caught 42% of them within 100 ms; at 1024 with the threshold below,
# 63 ms and 83%.
ONSET_WINDOW = 1024
# Thresholds for ONSET_WINDOW, chosen on synthetic music and checked on MDB
# Drums. phase, wphase and specdiff did no better than with aubio's default
# threshold, so they keep it.
ONSET_THRESHOLDS: dict[str, float] = {
    "hfc": 0.0145,
    "complex": 0.0375,
    "energy": 0.075,
    "kl": 0.0875,
    "mkl": 0.0125,
    "specflux": 0.54,
}


def onset_window(hop: int) -> int:
    """ONSET_WINDOW, doubled until it holds a hop: aubio refuses a window
    shorter than its hop, which a sample_rate below 30 fps would give."""
    window = ONSET_WINDOW
    while window < hop:
        window *= 2
    return window


# aubio.drums (aubio-ledfx 0.6.0): kick, snare and hi-hat hits on each frame,
# tuned at 30 kHz, hop 500 and a 1024-point window on the raw (not
# pre-emphasised) signal, so it has a phase vocoder of its own at the onset
# window. LedFx runs do_kick, which also takes the hop's samples: its kick
# classifier tells a kick drum from a bass note, 2 hops after the hit. drums()
# gives the kick, snare and hi-hat hit strengths (0 for no hit), then each
# band's onset over its recent mean (about 1 when steady).
DRUMS_OUTPUTS = 6
# The detector runs only while an effect reads it: dropped after this long
# with no read, so it costs nothing when no effect uses it.
DRUMS_IDLE_S = 1.0


# superflux is never run with a shorter window: at 1024 samples no threshold
# kept it quiet on sustained pads without losing most drum onsets (2026-12-17).
SUPERFLUX_MIN_WINDOW = 4096


def create_onset(
    method: str,
    low_latency: str,
    window: int,
    hop: int,
    samplerate: int,
    thresholds: Mapping[str, float] | None = None,
):
    """aubio's onset detector for method, with the low-latency peak picker on
    or off as low_latency says ("auto": as aubio chooses for the method).

    The low-latency picker keeps aubio's threshold for the method and window:
    a copy here would undo what a newer aubio tunes. The default picker takes
    its threshold from thresholds (by method) when given, else aubio's own.
    """
    if method == "superflux":
        window = max(window, SUPERFLUX_MIN_WINDOW)
    onset = aubio.onset(method, window, hop, samplerate)
    if low_latency != "auto":
        # Before the threshold: it resets that to the picker's default.
        onset.set_low_latency(int(low_latency == "on"))
    if thresholds and method in thresholds and not onset.get_low_latency():
        onset.set_threshold(thresholds[method])
    return onset


_Source = TypeVar("_Source")
_Result = TypeVar("_Result")
_Kept_co = TypeVar("_Kept_co", covariant=True)


class _OnceABlock(Protocol[_Kept_co]):
    def __call__(self) -> _Kept_co: ...
    def cache_clear(self) -> None: ...


class once_a_block(Generic[_Source, _Result]):
    """Work out a method without arguments once, until cache_clear().

    Like functools.cache, but each source has a cache of its own: a block of one is no
    new block for another, whose detectors would hear theirs twice."""

    def __init__(self, work: Callable[[_Source], _Result]) -> None:
        self.__wrapped__: Callable[..., _Result] = work
        self.__doc__ = work.__doc__
        self._name = work.__name__

    def __call__(self, source: _Source) -> _Result:
        """As any method can be called: AudioAnalysisSource.onset(source)."""
        return getattr(source, self._name)()

    @overload
    def __get__(self, source: None, owner: type[_Source]) -> Self: ...
    @overload
    def __get__(
        self, source: _Source, owner: type[_Source]
    ) -> _OnceABlock[_Result]: ...
    def __get__(
        self, source: _Source | None, owner: type[_Source]
    ) -> Self | _OnceABlock[_Result]:
        if source is None:
            return self
        kept = cache(partial(self.__wrapped__, source))
        # From now on the source finds it there, before this.
        source.__dict__[self._name] = kept
        return kept


class AudioAnalysisSource(AudioInputSource):
    # some frequency constants
    # beat, bass, mids, high
    freq_max_mels: ClassVar[list[int]] = [
        100,
        250,
        3000,
        10000,
    ]
    # aubio's drums detector and its phase vocoder: None until an effect
    # reads drums(), and again once none has for DRUMS_IDLE_S.
    _drums: aubio.drums | None
    _drums_pvoc: aubio.pvoc | None
    # The live beat network, if it is chosen, and whether LedFx goes by its beats now.
    _live_beat: LiveBeat | None = None
    _live_beat_counts = False

    def __init__(self, ledfx, config, silence_observer: SilenceObserver):
        super().__init__(ledfx, config, silence_observer)
        self._last_block_with: dict[str, int] = {}
        self.initialise_analysis()

        # Functions to be run on every frame of audio
        self._add_own_callbacks(
            *self._steps(), self._tell_signals, self._tell_song_part
        )

    def _steps(self) -> tuple[Callable[[], object], ...]:
        """Those of the analysis of a block, in their order."""
        return (
            self._update_melbanks,
            self._pitch_tick,
            self.onset,
            self.bar_oscillator,
            self._volume_beat_tick,
            self.freq_power,
            self._held_notes_tick,
            self._sections_tick,
            self._drums_frame,
            self._note_hits,
        )

    def _note_hits(self) -> None:
        """Note which hits this block has, of those that are listened for: an effect
        whose frames take longer than a block hears of several blocks at once."""
        hits = {"onset": self.onset(), "bpm_beat_now": self.bpm_beat_now()}
        if not self._volume_beat_demand.lapsed:
            hits["volume_beat_now"] = self._volume_beat_compute()
        drums = self._drums
        if drums is not None and self._drums_step() and self.is_loud():
            hits["kick_now"] = drums.get_kick() > 0
            hits["kick_filtered_now"] = drums.get_filtered_kick() > 0
            hits["snare_now"] = drums.get_snare() > 0
            hits["hat_now"] = drums.get_hat() > 0
        for name, came in hits.items():
            if came:
                self._last_block_with[name] = self.block_number

    def had_hit_since(self, name: str, block_number: int) -> bool:
        """Whether a block after that one had this hit ("onset", "kick_now", ...)."""
        return self._last_block_with.get(name, 0) > block_number

    def _tell_signals(self) -> None:
        self._ledfx.signals.hear(self)

    def _tell_song_part(self) -> None:
        self._ledfx.song_parts.hear(self)

    def initialise_analysis(self):
        # melbanks
        if not hasattr(self, "melbanks"):
            self.melbanks = Melbanks(
                self._ledfx, self, self._ledfx.config.melbanks.model_dump()
            )
            self._chosen_melbanks = self.melbanks

        fft_params = (
            self._config.fft_size,
            MIC_RATE // self._config.sample_rate,
            MIC_RATE,
        )

        # pitch, tempo, onset
        self._tempo_method = aubio_tempo_method(self._config.tempo_method)
        self._choose_live_beat(fft_params[1])
        try:
            self._tempo = aubio.tempo(self._tempo_method, *fft_params)
        except RuntimeError as err:
            # tempo_method is free text, and aubio raises for a method it
            # does not know: keep the audio running on "default".
            _LOGGER.error(
                "Unknown tempo method %r (%s): using the default.",
                self._config.tempo_method,
                err,
            )
            self._tempo_method = aubio_tempo_method("default")
            self._tempo = aubio.tempo(self._tempo_method, *fft_params)
        # A new tracker waits for sound: it hears no silence before it.
        self._tempo_waiting = True
        self._silent_frames = 0
        # Onsets use a short window of their own: with the 4096-sample one,
        # most onsets were reported more than 100 ms late. ONSET_THRESHOLDS
        # applies with aubio's default peak picker only; the low-latency one has
        # aubio's own threshold.
        self._onset = create_onset(
            self._config.onset_method,
            self._config.onset_low_latency,
            onset_window(fft_params[1]),
            *fft_params[1:],
            thresholds=ONSET_THRESHOLDS,
        )
        self._pitch = create_pitch(
            self._config.pitch_method, self._config.pitch_tolerance, *fft_params
        )
        apply_tempo_prior(self._tempo, self._config)
        # The drums detector depends on the hop: a new one if it runs.
        self._reset_drums()

        # bar oscillator
        self.beat_counter = 0

        # beat oscillator
        self.beat_timestamp = timeit.default_timer()  # on block_time's clock
        self.beat_period = 2
        self._beat_rests = True
        self._phase_oscillator = phase_oscillator_enabled(self._config)
        self._last_phase: float | None = None
        self._phase_shown: float | None = None
        self._phase_count = 0

        self._pitch_demand = Demand()
        self._volume_beat_demand = Demand()
        self._freq_power_demand = Demand()
        # aubio-ledfx's note finder: built on the first read of held_notes()
        # (for this analysis's FFT size), and only fed while read.
        self._held_notes_demand = Demand()
        self._note_finder: aubio.notefinder | None = None
        # aubio's song-section tracker: built on the first read of sections()
        # (with this analysis's window and hop), and only fed while read.
        self._sections_demand = Demand()
        self._sections: aubio.sections | None = None
        # Its beat tracker, while self._tempo doesn't find the same beats.
        self._sections_tempo: aubio.tempo | None = None

        # freq power
        self.freq_power_raw = np.zeros(len(self.freq_max_mels))
        self.freq_power_filter = ExpFilter(
            np.zeros(len(self.freq_max_mels)), alpha_decay=0.2, alpha_rise=0.97
        )
        self._index_melbanks()

        self.beat_min_percent_diff = 0.5
        self.beat_min_time_since = 0.1
        self.beat_min_amplitude = 0.5
        self.beat_power_history_len = int(self._config.sample_rate * 0.2)

        self.beat_prev_time = timeit.default_timer()  # on block_time's clock
        self.beat_power_history = deque(maxlen=self.beat_power_history_len)

    def _choose_live_beat(self, hop: int) -> None:
        """Have the live beat network ready if it is chosen. Sound starts it."""
        before, self._live_beat = self._live_beat, None
        if before is not None:
            before.close()
            if before.problem is not None:
                self._tell_beat_problem()
        self._live_beat_counts = False
        if self._tempo_method != LIVE_BEAT:
            return
        self._tempo_method = "beatnn"
        self._live_beat = LiveBeat(
            hop, MIC_RATE, self._config.beat_hold_s, self._tell_beat_problem
        )

    def _tell_beat_problem(self) -> None:
        """The clients read beat_problem() again."""
        if not self._ledfx.stopping:
            self._ledfx.events.fire_event(
                ResourceChangedEvent(Resource.AUDIO_DEVICE, None)
            )

    def _heard_live(self) -> LiveBeat | None:
        """The live beat network, while LedFx goes by its beats."""
        return self._live_beat if self._live_beat_counts else None

    def beat_problem(self) -> Told | None:
        """Why LedFx doesn't find the beat in the way that is chosen, for people. Safe
        from any thread."""
        return None if self._live_beat is None else self._live_beat.problem

    @override
    def _analyse(self) -> None:
        super()._analyse()
        # Last, so that the network's thread takes no time from this block. Like the
        # tracker, it hears no silence before the music.
        live_beat = self._live_beat
        if live_beat is not None and not self._tempo_waiting:
            live_beat.hand_over(self._raw_audio_sample)

    def _index_melbanks(self) -> None:
        """Find the bands of the melbanks that freq_power and
        volume_beat_now read."""
        self.freq_mel_indexes = []

        for freq in self.freq_max_mels:
            self.freq_mel_indexes.append(
                next(
                    (
                        i
                        for i, f in enumerate(
                            self.melbanks.melbank_processors[2].melbank_frequencies
                        )
                        if f > freq
                    ),
                    len(self.melbanks.melbank_processors[2].melbank_frequencies),
                )
            )
        # The bands freq_power averages for each range: those centred in it, or
        # when none is (a bank with few bands, or mel/htk centring its first band
        # above 100 Hz), the next band up, so no range averages an empty slice.
        band_count = len(self.melbanks.melbank_processors[2].melbank_frequencies)
        self.freq_mel_slices = []
        start = 0
        for stop in self.freq_mel_indexes:
            first = min(start, band_count - 1)
            self.freq_mel_slices.append(slice(first, max(stop, first + 1)))
            start = stop

        # volume based beat detection: the bands below the beat cutoff, less
        # the last of them. At least one, since a bank with few bands can
        # centre its first band above the cutoff.
        beat_frequencies = self.melbanks.melbank_processors[0].melbank_frequencies
        self.beat_max_mel_index = max(
            1,
            next(
                (
                    i - 1
                    for i, f in enumerate(beat_frequencies)
                    if f > self.freq_max_mels[0]
                ),
                len(beat_frequencies),
            ),
        )

    def change_melbanks(self, melbanks: MelbanksConfig) -> None:
        """Build melbanks with new settings. The audio thread takes them at
        its next block (_update_melbanks), so no block sees half a change."""
        self._chosen_melbanks = Melbanks(self._ledfx, self, melbanks.model_dump())

    def _update_melbanks(self) -> None:
        """The first subscriber to each block. Audio thread."""
        chosen = self._chosen_melbanks
        if self.melbanks is not chosen:
            self.melbanks = chosen
            self._index_melbanks()
            self.pre_emphasis = pre_emphasis_filter(chosen.melbanks_config.coeffs_type)
        self.melbanks()

    def update_config(self, config):
        old_config = getattr(self, "_config", None)
        super().update_config(config)
        if old_config is not None and hasattr(self, "_tempo"):
            old, new = old_config.model_dump(), self._config.model_dump()
            changed = {k for k in old.keys() | new.keys() if old.get(k) != new.get(k)}
            if changed and changed <= _LIVE_ANALYSIS_KEYS:
                # Keep the tracker, and the beat it has found.
                apply_tempo_prior(self._tempo, self._config)
                if self._live_beat is not None:
                    self._live_beat.hold_s = self._config.beat_hold_s
                phase = phase_oscillator_enabled(self._config)
                if phase != self._phase_oscillator:
                    self._phase_oscillator = phase
                    self._last_phase = None
                    self._phase_shown = None
                return
        self.initialise_analysis()

    def tempo_bpm(self) -> float:
        """The tempo the beat tracker hears, in beats per minute."""
        if (live := self._heard_live()) is not None:
            return live.answer.bpm
        return self._tempo.get_bpm()

    def tempo_confidence(self) -> float:
        """How sure the beat tracker is of its tempo."""
        if (live := self._heard_live()) is not None:
            return live.answer.confidence
        return self._tempo.get_confidence()

    def _tempo_period_s(self) -> float:
        """Seconds from beat to beat."""
        if (live := self._heard_live()) is not None:
            period = live.answer.period_s
            if period > 0:
                return period
            # Its first beats come before either of them knows a tempo.
            return self._tempo.get_period_s() or self.beat_period
        return self._tempo.get_period_s()

    def _invalidate_caches(self):
        """Invalidates the cache for all melbank related data"""
        super()._invalidate_caches()

        self.pitch.cache_clear()
        self._pitch_compute.cache_clear()
        self.onset.cache_clear()
        self._drums_step.cache_clear()
        self.bpm_beat_now.cache_clear()
        self.volume_beat_now.cache_clear()
        self._volume_beat_compute.cache_clear()
        self.bar_oscillator.cache_clear()
        self.block_time.cache_clear()
        self.sections.cache_clear()
        self._sections_compute.cache_clear()
        self.lows_clock.cache_clear()
        self.slow_lows_clock.cache_clear()
        self.held_notes.cache_clear()
        self._held_notes_compute.cache_clear()

    def _held_notes_tick(self) -> None:
        """Keep the note finder fed while something reads held_notes()."""
        if self._held_notes_demand.next_block():
            self._held_notes_compute()

    @once_a_block
    def _held_notes_compute(self) -> "HeldNotes | None":
        finder = self._note_finder
        if finder is None:
            return None
        try:
            finder(self.frequency_domain())
        except ValueError as e:
            _LOGGER.warning("%s", e)
            return None
        return HeldNotes(
            positions=np.array(finder.get_positions(), dtype=np.float32),
            strengths=np.array(finder.get_amplitudes(), dtype=np.float32),
            slow_strengths=np.array(finder.get_slow_amplitudes(), dtype=np.float32),
            ids=np.array(finder.get_ids(), dtype=np.float32),
        )

    @once_a_block
    def held_notes(self) -> "HeldNotes | None":
        """The notes aubio-ledfx's note finder holds on this block (several at
        once: chords), from the spectrum this analysis already computes. None
        when it can't read the block. Built on the first read and only fed
        while something reads it."""
        if self._note_finder is None:
            self._note_finder = aubio.notefinder(self._config.fft_size, MIC_RATE)
        self._held_notes_demand.read()
        return self._held_notes_compute()

    def _sections_tick(self) -> None:
        """Keep aubio's section tracker fed while something reads sections()."""
        if self._sections_demand.next_block():
            self._sections_compute()

    def _tempo_suits_sections(self) -> bool:
        """Whether self._tempo finds the very beats that the section tracker needs."""
        config = self._config
        return (
            self._tempo_method == SECTIONS_TEMPO_METHOD
            and config.fft_size == FFT_SIZE
            and tempo_prior_bpm(config) in (None, AUBIO_DEFAULT_TEMPO_PRIOR_BPM)
            and config.beat_advance_ms == 0
        )

    def _run_sections_tempo(self) -> aubio.tempo:
        """The beat tracker for the section tracker, run on this block: self._tempo
        if it suits, else one of its own. That one waits for sound and starts afresh
        with self._tempo, but takes none of the other settings for the lights' beats."""
        self.bpm_beat_now()  # runs self._tempo, or finds that it waits for sound
        if self._tempo_suits_sections():
            self._sections_tempo = None
            return self._tempo
        tempo = self._sections_tempo
        if tempo is None:
            hop = MIC_RATE // self._config.sample_rate
            tempo = aubio.tempo(SECTIONS_TEMPO_METHOD, FFT_SIZE, hop, MIC_RATE)
            self._sections_tempo = tempo
        if not self._tempo_waiting:
            tempo(self.audio_sample(raw=True))
        return tempo

    @once_a_block
    def _sections_compute(self) -> "SongSection | None":
        finder = self._sections
        if finder is None:
            return None
        try:
            finder(self.audio_sample(raw=True), self._run_sections_tempo())
        except (ValueError, TypeError) as e:
            _LOGGER.warning("%s", e)
            return None
        return SongSection(
            section=finder.get_section(),
            intensity=float(finder.get_intensity()),
            riser=float(finder.get_riser()),
            drop_start=finder.get_drop_start(),
        )

    @once_a_block
    def block_time(self) -> float:
        """When this block of audio came, on the clock Effect.now reads
        (timeit.default_timer), as the lows clock hears it: an effect that times
        what it hears by this and draws by Effect.now has one timeline."""
        return timeit.default_timer()

    @once_a_block
    def sections(self) -> "SongSection | None":
        """Where the song is, from aubio-ledfx's section tracker (aubio.sections):
        the section, its intensity, the riser before an expected drop, and
        whether a drop starts on this block. None when a block is longer than
        the tracker's window, which it does not take (an audio sample_rate under
        30). Its beats don't depend on the settings for the lights' beats, but for
        beat_hold_s (_run_sections_tempo). Built on the first read, and only fed
        while something reads it."""
        if self._sections is None:
            hop = MIC_RATE // self._config.sample_rate
            if hop > SECTIONS_WIN:
                return None
            self._sections = aubio.sections(SECTIONS_WIN, hop, MIC_RATE)
        self._sections_demand.read()
        return self._sections_compute()

    def _pitch_tick(self):
        """Keep aubio's pitch detector fed while something reads pitch()."""
        if self._pitch_demand.next_block():
            self._pitch_compute()

    @once_a_block
    def _pitch_compute(self):
        # The MIDI note, or 0 when there is no pitch: silence, a frame below
        # yinfft's tolerance, or one pyinfft judges unvoiced.
        # If our audio handler is returning null, then we just return 0 for midi_value and wait for the device starts sending audio.
        try:
            pitch = self._pitch
            pitch(self.audio_sample(raw=True))
            return pitch.get_pitch()
        except ValueError as e:
            _LOGGER.warning("%s", e)
            return 0

    @once_a_block
    def pitch(self):
        # After a lapse, aubio's window (8 blocks) still holds old audio: the
        # pitch is right again once it has passed.
        self._pitch_demand.read()
        return self._pitch_compute()

    @once_a_block
    def onset(self):
        try:
            # It hears the quiet blocks too, to know the music when it is back.
            onset = self._onset
            onset(self.audio_sample(raw=True))
            return onset.is_onset() and self.is_loud()
        except ValueError as e:
            _LOGGER.warning("%s", e)
            return 0

    def _restart_tempo(self):
        """The beat trackers forget what they have heard, as new ones with the same
        settings, and wait for sound."""
        self._tempo.reset()
        if self._sections_tempo is not None:
            self._sections_tempo.reset()
        self._tempo_waiting = True
        if self._live_beat is not None:
            self._live_beat.start_anew()
            self._live_beat_counts = False
        # The oscillators finish the beat that they are in, and rest.
        beats = int(self._beats_since_counted())
        self.beat_counter = (self.beat_counter + beats) % 4
        self.beat_timestamp += beats * self.beat_period
        self._beat_rests = True
        # The drums' running means would carry the silence over too.
        self._reset_drums()

    def _build_drums(self):
        """aubio's kick, snare and hi-hat detector, with a phase vocoder of
        its own at the onset window, for the raw sample."""
        hop = MIC_RATE // self._config.sample_rate
        window = onset_window(hop)
        self._drums_pvoc = aubio.pvoc(window, hop)
        self._drums = aubio.drums(window, hop, MIC_RATE)
        self._drums_idle_frames = 0

    def _reset_drums(self):
        """A new drums detector if one is running; none otherwise."""
        if getattr(self, "_drums", None) is not None:
            self._build_drums()
        else:
            self._drums = None
            self._drums_pvoc = None
            self._drums_idle_frames = 0

    def _drums_frame(self):
        """Per frame: feed the drums detector while an effect reads it, so it
        sees every frame; drop it DRUMS_IDLE_S after the last read."""
        if self._drums is None:
            return
        self._drums_idle_frames += 1
        if self._drums_idle_frames > DRUMS_IDLE_S * self._config.sample_rate:
            self._drums = None
            self._drums_pvoc = None
            return
        self._drums_step()

    @once_a_block
    def _drums_step(self) -> bool:
        """Run the drums detector on this frame's raw sample, once a frame:
        its spectrum, and the samples themselves for the kick classifier.
        Whether it ran; its getters then read this frame's values."""
        drums, pvoc = self._drums, self._drums_pvoc
        if drums is None or pvoc is None:
            return False
        sample = self.audio_sample(raw=True)
        try:
            drums.do_kick(pvoc(sample), sample)
        except ValueError as e:
            _LOGGER.warning("%s", e)
            return False
        return True

    def _read_drums(self) -> aubio.drums | None:
        """The drums detector after this frame's step, or None if the step
        failed or the frame counts as silence, which the detector hears too.
        The first read starts the detector."""
        if self._drums is None:
            self._build_drums()
        self._drums_idle_frames = 0
        return self._drums if self._drums_step() and self.is_loud() else None

    def drums(self) -> np.ndarray:
        """This frame's kick, snare and hi-hat hit strengths (0 for no hit),
        then the three bands' continuous levels (about 1 when steady). All 0
        in silence."""
        drums = self._read_drums()
        if drums is None:
            return np.zeros(DRUMS_OUTPUTS, dtype=np.float32)
        return np.array(
            [
                drums.get_kick(),
                drums.get_snare(),
                drums.get_hat(),
                drums.get_kick_flux(),
                drums.get_snare_flux(),
                drums.get_hat_flux(),
            ],
            dtype=np.float32,
        )

    def kick_now(self) -> bool:
        """Whether aubio heard a kick on this frame. On dense music the
        bassline moves the kick band too: see kick_filtered_now()."""
        drums = self._read_drums()
        return drums is not None and drums.get_kick() > 0

    def kick_filtered_now(self) -> bool:
        """Whether aubio's classifier judged a kick hit a kick drum, not a
        bass note. It reports the hit of 2 frames ago (get_kick_delay()):
        about 33 ms later than kick_now()."""
        drums = self._read_drums()
        return drums is not None and drums.get_filtered_kick() > 0

    def kick_probability(self) -> float:
        """For the kick hit of 2 frames ago, the probability that it was a
        kick drum and not a bass note; 0 if that frame had none."""
        drums = self._read_drums()
        return float(drums.get_kick_probability()) if drums is not None else 0.0

    def snare_now(self) -> bool:
        """Whether aubio heard a snare (or a clap, tom or rim shot)."""
        drums = self._read_drums()
        return drums is not None and drums.get_snare() > 0

    def hat_now(self) -> bool:
        """Whether aubio heard a hi-hat or cymbal."""
        drums = self._read_drums()
        return drums is not None and drums.get_hat() > 0

    def _frames_to_hold_the_beat(self) -> int:
        """How many silent frames in a row end the beat."""
        return round(self._config.beat_hold_s * self._config.sample_rate)

    @once_a_block
    def bpm_beat_now(self):
        """
        Returns True if a beat is expected now based on BPM data

        The tracker carries its state from frame to frame, so where it locks
        on to the music depended on how many silent frames it had run on
        before it: the same clip, after a different length of silence, was
        tracked on the beat or off it. So a tracker hears no silence before
        the sound it follows: a new one waits for sound, and after
        config.beat_hold_s of silence (volume at or below min_volume) the
        tracker forgets all it has heard. In a shorter gap, a break in a song,
        it goes on with the beat it has found.
        """
        if self.is_loud():
            self._silent_frames = 0
            self._tempo_waiting = False
        else:
            self._silent_frames += 1
            if (
                not self._tempo_waiting
                and self._silent_frames >= self._frames_to_hold_the_beat()
            ):
                self._restart_tempo()
            if self._tempo_waiting:
                return False
        try:
            tempo = self._tempo
            tempo(self.audio_sample(raw=True))
            beat = tempo.is_beat()
        except ValueError as e:
            _LOGGER.warning("%s", e)
            beat = False
        live_beat = self._live_beat
        if live_beat is None:
            return beat
        live = live_beat.hear(self._config.beat_advance_ms / 1000)
        if self._live_beat_counts != (live is not None):
            self._live_beat_counts = live is not None
            # The phase of the one isn't that of the other. The count goes on.
            self._last_phase = None
            self._phase_shown = None
        return beat if live is None else live

    def _volume_beat_tick(self):
        """Keep the beat power history going while something reads
        volume_beat_now()."""
        if self._volume_beat_demand.next_block():
            self._volume_beat_compute()

    @once_a_block
    def volume_beat_now(self):
        if self._volume_beat_demand.read():
            self.beat_power_history.clear()
        return self._volume_beat_compute()

    @once_a_block
    def _volume_beat_compute(self):
        """
        Returns True if a beat is expected now based on volume of the beat freq region
        This algorithm is a bit weird, but works quite nicely.
        I've tried my best to optimise it from the original
        implementation in systematic_leds
        """

        time_now = self.block_time()
        self.melbanks.want(0)
        melbank = self.melbanks.melbanks[0][: self.beat_max_mel_index]
        beat_power = np.sum(melbank)
        melbank_max = np.max(melbank)

        # calculates the % difference of the first value of the channel to the average for the channel
        # With part of its history, steady power would look like a beat.
        history_is_full = len(self.beat_power_history) == self.beat_power_history_len
        if history_is_full and sum(self.beat_power_history) > 0:
            difference = (
                beat_power * self.beat_power_history_len / sum(self.beat_power_history)
                - 1
            )
        else:
            difference = 0

        self.beat_power_history.appendleft(beat_power)

        if (
            difference >= self.beat_min_percent_diff
            and melbank_max >= self.beat_min_amplitude
            and time_now - self.beat_prev_time > self.beat_min_time_since
        ):
            self.beat_prev_time = time_now
            return True
        else:
            return False

    def freq_power(self):
        """Compute the band powers while something reads them."""
        if self._freq_power_demand.next_block():
            self._compute_freq_power()

    def _compute_freq_power(self) -> None:
        # hard coded this bc i'm tired and it'll run faster

        self.melbanks.want(2)
        melbank = self.melbanks.melbanks[2]

        for i, bands in enumerate(self.freq_mel_slices):
            self.freq_power_raw[i] = np.average(melbank[bands])
        np.minimum(self.freq_power_raw, 1, out=self.freq_power_raw)
        self.freq_power_filter.update(self.freq_power_raw)

    def get_freq_power(self, i, filtered=True):
        if self._freq_power_demand.read():
            # Skipped until now: start the smoothing from this block.
            self.freq_power_filter.value = np.zeros(len(self.freq_max_mels))
            self._compute_freq_power()
        if filtered:
            value = self.freq_power_filter.value[i]
        else:
            value = self.freq_power_raw[i]

        return value if not np.isnan(value) else 0.0

    def beat_power(self, filtered=True):
        """
        Returns a float (0<=x<=1) corresponding to the beat power
        """
        return self.get_freq_power(0, filtered)

    def bass_power(self, filtered=True):
        """
        Returns a float (0<=x<=1) corresponding to the bass power
        """
        return self.get_freq_power(1, filtered)

    def lows_power(self, filtered=True):
        """
        Returns a float (0<=x<=1) corresponding to the lows power.
        this is just the sum of bass and beat power.
        """
        return (
            self.get_freq_power(0, filtered) + self.get_freq_power(1, filtered)
        ) * 0.5

    @cached_property
    def _lows_clock(self) -> LowsClock:
        return LowsClock()

    @cached_property
    def _slow_lows_clock(self) -> LowsClock:
        return LowsClock()

    @cached_property
    def _slow_lows_filter(self) -> ExpFilter:
        return ExpFilter(0.0, alpha_decay=0.1, alpha_rise=0.1)

    @once_a_block
    def lows_clock(self) -> LowsClock:
        """A clock that runs as fast as lows_power() is high. All effects share it.
        Get it in each block: it stands still while nobody does."""
        self._lows_clock.hear(self.lows_power(), timeit.default_timer())
        return self._lows_clock

    @once_a_block
    def slow_lows_clock(self) -> LowsClock:
        """lows_clock for bass that rises and falls over about 10 blocks, so that
        a single beat gives no jerk."""
        lows = self._slow_lows_filter.update(self.lows_power(filtered=False))
        self._slow_lows_clock.hear(lows, timeit.default_timer())
        return self._slow_lows_clock

    def mids_power(self, filtered=True):
        """
        Returns a float (0<=x<=1) corresponding to the mids power
        """
        return self.get_freq_power(2, filtered)

    def high_power(self, filtered=True):
        """
        Returns a float (0<=x<=1) corresponding to the highs power
        """
        return self.get_freq_power(3, filtered)

    def has_beat(self) -> bool:
        """Whether the oscillators move with a beat. After config.beat_hold_s of
        silence, and before the first sound, they finish the beat that they are in and
        rest at its end, until the tracker finds the next one."""
        return not self._beat_rests

    def _beats_since_counted(self) -> float:
        """How many beats ago, at the last tempo, beat_counter moved on. At rest it
        stays below 1."""
        beats = (self.block_time() - self.beat_timestamp) / self.beat_period
        return min(beats, _END_OF_BEAT) if self._beat_rests else beats

    @once_a_block
    def bar_oscillator(self):
        """
        Returns a float (0<=x<4) corresponding to the position of the beat
        tracker in the musical bar (4 beats)
        This is synced and quantized to the bpm of whatever is playing.
        While the beat number might not necessarily be accurate, the
        relative position of the tracker between beats will be quite accurate.

        NOTE: currently this makes no attempt to guess which beat is the first
        in the bar. It simple counts to four with each beat that is detected.
        The actual value of the current beat in the bar is completely arbitrary,
        but in time with each beat. Without a beat it rests: see has_beat().

        0           1           2           3
        {----------time for one bar---------}
               ^    -->      -->      -->
            value of
        beat grid pointer
        """
        # update tempo and oscillator
        beat_now = self.bpm_beat_now()  # runs the tracker on this frame
        if self._phase_oscillator or self._heard_live() is not None:
            oscillator = self._phase_bar_oscillator()
            if oscillator is not None:
                return oscillator
        if beat_now:
            # The tracker can leave beats out, as while it looks for the tempo, and
            # the oscillator ran on: it goes on from there.
            beats = max(1, round(self._beats_since_counted()))
            self._beat_rests = False
            self.beat_counter = (self.beat_counter + beats) % 4
            self.beat_period = self._tempo_period_s()
            self.beat_timestamp = self.block_time()
            oscillator = self.beat_counter
        else:
            oscillator = self._beats_since_counted() + self.beat_counter
            # ensure it's between [0 and 4). useful when audio cuts
            oscillator = oscillator % 4
        return oscillator

    # In beats: a smaller step back of aubio's phase is held, not drawn.
    _PHASE_HOLD = 0.15

    def _phase_bar_oscillator(self):
        """
        The bar oscillator from aubio's beat phase, or None while aubio has no
        phase (no tempo found yet, or silence), when the beat counting above
        takes over from where the phase left it.

        The phase is in [0, 1) and 0 on the beat, so the beat count moves on
        when it wraps. It is estimated afresh every frame and often steps back
        a little (a median of 0.03-0.09 beat on drum recordings): a step back
        smaller than _PHASE_HOLD is noise, and the oscillator holds still
        until the phase passes it again. A larger step back is a re-sync and
        is followed; across 0 it takes the count back too, so the oscillator
        never jumps by a whole beat.
        """
        if (live := self._heard_live()) is not None:
            live_phase = live.phase(self._config.beat_advance_ms / 1000)
            phase, has_phase = live_phase or 0.0, live_phase is not None
        else:
            phase = float(self._tempo.get_phase())
            has_phase = phase != 0.0 or self._tempo.get_pulse() != 0.0
        if not has_phase:
            # aubio reports a phase of 0 with a pulse of 0 only when it has
            # none: on the beat (phase 0) the pulse is 1.
            self._last_phase = None
            self._phase_shown = None
            return None
        # Wraps are counted on _phase_count from the previous frame's phase,
        # holds from the value shown, so a re-sync after a hold is not read as
        # a wrap. beat_counter and beat_timestamp follow only what is shown,
        # so the counting fallback carries on from there.
        last = self._last_phase
        if last is None:
            # The counting ran on without the phase, as before there was a tempo: go on
            # from there. At rest it is at the end of a beat, and goes on with the next.
            beats = max(0, round(self._beats_since_counted() - phase))
            self._phase_count = (self.beat_counter + beats) % 4
        elif last - phase > 0.5:
            self._phase_count = (self._phase_count + 1) % 4
        elif phase - last > 0.5:
            self._phase_count = (self._phase_count - 1) % 4
        self._last_phase = phase
        position = self._phase_count + phase
        shown = self._phase_shown
        if shown is not None:
            step = (position - shown + 2.0) % 4.0 - 2.0
            if -self._PHASE_HOLD < step < 0.0:
                # The counting fallback goes on from the held value, now.
                since_beat = (shown % 1.0) * self.beat_period
                self.beat_timestamp = self.block_time() - since_beat
                return shown
        self._phase_shown = position
        self._beat_rests = False
        self.beat_counter = self._phase_count
        # Where the counting fallback starts from if the phase drops out.
        self.beat_period = self._tempo_period_s()
        self.beat_timestamp = self.block_time() - phase * self.beat_period
        return position

    def beat_oscillator(self):
        """
        returns a float (0<=x<1) corresponding to the relative position of the
        bar oscillator in the current beat.

        0                0.5                 <1
        {----------time for one beat---------}
               ^    -->      -->      -->
            value of
           oscillator
        """
        return self.bar_oscillator() % 1


class LateBlock:
    """The newest block of audio, for an effect that didn't hear those before it, as it
    was drawing. It is told of each of them, as many filter and count from block to
    block. All have the sound of the newest, but a hit comes only once: with the first."""

    def __init__(self, audio: AudioAnalysisSource, heard: int, *, is_first: bool):
        self._audio = audio
        self._heard = heard  # the number of the last block that it heard
        self._is_first = is_first

    def __getattr__(self, name: str) -> object:
        return getattr(self._audio, name)

    def _hit(self, name: str) -> bool:
        # Read in any case: the analysis looks only for what somebody reads.
        now = bool(getattr(self._audio, name)())
        return self._is_first and (now or self._audio.had_hit_since(name, self._heard))

    def onset(self) -> bool:
        return self._hit("onset")

    def bpm_beat_now(self) -> bool:
        return self._hit("bpm_beat_now")

    def volume_beat_now(self) -> bool:
        return self._hit("volume_beat_now")

    def kick_now(self) -> bool:
        return self._hit("kick_now")

    def kick_filtered_now(self) -> bool:
        return self._hit("kick_filtered_now")

    def snare_now(self) -> bool:
        return self._hit("snare_now")

    def hat_now(self) -> bool:
        return self._hit("hat_now")


@Effect.no_registration
class AudioReactiveEffect(Effect):
    """
    Base for audio reactive effects. This really just subscribes
    to the melbank input source and forwards input along to the
    subclasses. This can be expanded to do the common r/g/b filters.
    """

    # this can be used by inheriting classes for power func selection in schema
    # see magnitude or scan effect for examples
    POWER_FUNCS_MAPPING: ClassVar[dict[str, str]] = {
        "Beat": "beat_power",
        "Bass": "bass_power",
        "Lows (beat+bass)": "lows_power",
        "Mids": "mids_power",
        "High": "high_power",
    }

    def __init__(self, ledfx, config):
        super().__init__(ledfx, config)
        # protect against possible deactivate race condition
        self.audio = None
        # Where it gets the sound from. None: from LedFx's audio service.
        self._feed: SoundFeed | None = None
        # The melbanks the cached band indexes below were worked out for. None
        # to have them worked out again.
        self._indexed_melbanks: Melbanks | None = None
        self._block_to_hear = False
        self._block_heard: int | None = None  # its number

    def activate(self, channel):
        _LOGGER.info("Activating AudioReactiveEffect.")
        super().activate(channel)
        self._block_to_hear, self._block_heard = False, None
        self.audio = self._feed_now.subscribe(self._audio_data_updated)

    @property
    def _feed_now(self) -> "SoundFeed":
        return self._ledfx.audio_service if self._feed is None else self._feed

    def listen_to(self, feed: "SoundFeed | None") -> None:
        """Hear this from now on, also while it runs. None: what LedFx hears. Loop
        only."""
        if feed is self._feed:
            return
        before, self._feed = self._feed_now, feed
        if self.audio is not None:
            self.audio = self._feed_now.subscribe(self._audio_data_updated)
            self._block_heard = None  # the numbers of its blocks are others
            before.unsubscribe(self._audio_data_updated)

    def deactivate(self):
        _LOGGER.info("Deactivating AudioReactiveEffect.")

        self._active = False

        if self.audio:
            self._feed_now.unsubscribe(self._audio_data_updated)
        self.audio = None
        self.clear_melbank_freq_props()
        # It is one for all effects, and would keep this one until the next block.
        self.melbank.cache_clear()
        super().deactivate()

    @override
    def _go_on_from(self, before: Mapping[str, object]) -> None:
        """A filter that config_updated made anew goes on from where the last one was:
        somebody who drags a slider changes the config many times a second."""
        super()._go_on_from(before)
        for name, old in before.items():
            new = getattr(self, name, None)
            if isinstance(old, ExpFilter) and isinstance(new, ExpFilter):
                new.value = old.value

    def create_filter(self, alpha_decay, alpha_rise):
        # TODO: Since most effects reuse the same general filters it would be
        # nice for all that computation to be shared. This mean that shared
        # filters are needed, or if there is really just a small set of filters
        # that those get added to the Melbank input source instead.
        return ExpFilter(alpha_decay=alpha_decay, alpha_rise=alpha_rise)

    def _audio_data_updated(self) -> object:
        """A new block of audio. It doesn't wait for a frame that is being drawn: the
        analysis, and with it every other light, would wait too. The drawing thread
        then hands the block over when the frame has ended (_hear_what_came)."""
        self._block_to_hear = True
        self.melbank.cache_clear()
        if not self.lock.acquire(blocking=False):
            if self._block_heard is None and self.audio is not None:
                # The first one since it was switched on: count from here.
                self._block_heard = self.audio.block_number - 1
            return PUT_OFF
        try:
            self._block_to_hear = False
            # A frame can arrive while activate is still subscribing: the
            # source is stored once subscribe returns it.
            if self.is_active and self.audio is not None:
                self._hear(self.audio)
        finally:
            self.lock.release()
        return None

    def _hear_what_came(self) -> None:
        """Hear the newest block, if one came while this thread held the lock. It
        doesn't wait for the audio thread either, which may be at work on the next
        one for long: the other lights would wait too."""
        audio = self.audio
        if (
            self._block_to_hear
            and audio is not None
            and audio.block_lock.acquire(blocking=False)
        ):
            try:
                if self._block_to_hear:  # the audio thread hasn't told of it by now
                    audio.tell(self._audio_data_updated)
            finally:
                audio.block_lock.release()

    def _hear(self, audio: AudioAnalysisSource) -> None:
        if self._indexed_melbanks is not audio.melbanks:
            self._indexed_melbanks = audio.melbanks
            self.clear_melbank_freq_props()
        self.follow_audio(audio)
        heard, self._block_heard = self._block_heard, audio.block_number
        passed = 1 if heard is None else audio.block_number - heard
        if heard is None or passed <= 1:
            self.audio_data_updated(audio)
            return
        for i in range(min(passed, MOST_LATE_BLOCKS)):
            self.audio_data_updated(LateBlock(audio, heard, is_first=i == 0))

    @override
    def _render(self) -> None:
        self._hear_what_came()  # nobody reads the picture of some drafts
        super()._render()

    @override
    def get_pixels(self) -> np.ndarray | None:
        pixels = super().get_pixels()
        # Not sooner: some effects write what they hear into the picture itself.
        self._hear_what_came()
        return pixels

    def audio_data_updated(self, data):
        """
        Callback for when the audio data is updated. Should
        be implemented by subclasses
        """

    def frequency_range_changed(self) -> None:
        """The virtual has a new frequency range. Safe from any thread: the
        audio thread, which may be using the cached data, clears it at the
        next block."""
        self._indexed_melbanks = None

    def clear_melbank_freq_props(self):
        """
        Clears the cached data for selecting and interpolating melbank.
        Almost all the properties used to build the melbank are cached
        to try and ease computational load. Call with self.lock held.
        """

        for prop in [
            "_selected_melbank",
            "_melbank_min_idx",
            "_melbank_max_idx",
            "_input_mel_length",
            "_interp_linspaces",
        ]:
            # Not hasattr: it would work the value out first.
            self.__dict__.pop(prop, None)

    @cached_property
    def _selected_melbank(self):
        assert self.audio is not None  # read while the effect listens
        max_frequencies = self.audio.melbanks.max_frequencies
        return next(
            (
                i
                for i, x in enumerate(max_frequencies)
                if x >= self._virtual.frequency_range.max
            ),
            len(max_frequencies) - 1,  # none reaches that high: the last comes closest
        )

    @cached_property
    def _melbank_min_idx(self):
        frequencies = self.audio.melbanks.melbank_processors[
            self._selected_melbank
        ].melbank_frequencies
        return next(
            (
                idx
                for idx, freq in enumerate(frequencies)
                if freq >= self._virtual.frequency_range.min
            ),
            len(frequencies) - 1,  # none reaches that high: the top band is nearest
        )

    @cached_property
    def _melbank_max_idx(self):
        max_idx = next(
            (
                idx
                for idx, freq in enumerate(
                    self.audio.melbanks.melbank_processors[
                        self._selected_melbank
                    ].melbank_frequencies
                )
                if freq >= self._virtual.frequency_range.max
            ),
            len(
                self.audio.melbanks.melbank_processors[
                    self._selected_melbank
                ].melbank_frequencies
            ),
        )
        # Ensure max_idx is always at least min_idx + 1 to prevent empty slices
        return max(max_idx, self._melbank_min_idx + 1)

    @cached_property
    def _input_mel_length(self):
        length = self._melbank_max_idx - self._melbank_min_idx
        # Ensure we have at least 1 frequency bin to avoid crashes
        if length < 1:
            _LOGGER.warning(
                "Frequency range %s-%sHz resulted in %s melbank bins. Adjusting to minimum of 1 bin. Consider using a wider frequency range.",
                self._virtual.frequency_range.min,
                self._virtual.frequency_range.max,
                length,
            )
            return 1
        return length

    @cached_property
    def _interp_linspaces(self) -> dict[int, tuple[np.ndarray, np.ndarray]]:
        """What _melbank_interp_linspaces has worked out, by size. The effect's own,
        as a cache for all of them would be too small for many lights."""
        return {}

    def _melbank_interp_linspaces(self, size: int) -> tuple[np.ndarray, np.ndarray]:
        linspaces = self._interp_linspaces.get(size)
        if linspaces is None:
            old = np.linspace(0, 1, self._input_mel_length)
            new = np.linspace(0, 1, size)
            linspaces = self._interp_linspaces[size] = (new, old)
        return linspaces

    def melbank_no_nan(self, melbank):
        # Check for NaN values in the melbank array, replace with 0 in place
        # Difficult to determine why this happens, but it seems to be related to
        # the audio input device.
        # TODO: Investigate why NaNs are present in the melbank array for some people/devices
        if np.isnan(melbank).any():
            _LOGGER.warning(
                "NaN values detected in the melbank array and replaced with 0."
            )
            # Replace NaN values with 0
            np.nan_to_num(melbank, copy=False)

    @cache  # noqa: B019
    def melbank(self, filtered=False, size=0):
        """
        This little bit of code pulls together information from the effect's
        virtual (which controls the audio frequency range), and uses that
        to deliver the melbank, correctly selected and interpolated, to the effect

        size, int      : interpolate the melbank to the target size. value of 0 is no interpolation
        filtered, bool : melbank with smoothed attack and decay

        The array is the effect's own: it may write to it, and keep it to
        compare with the next block.
        """
        audio = self.audio
        if audio is not None:
            audio.melbanks.want(self._selected_melbank)
        if filtered:
            melbank = self.audio.melbanks.melbanks_filtered[self._selected_melbank][
                self._melbank_min_idx : self._melbank_max_idx
            ]
        else:
            melbank = self.audio.melbanks.melbanks[self._selected_melbank][
                self._melbank_min_idx : self._melbank_max_idx
            ]

        self.melbank_no_nan(melbank)

        if size and (self._input_mel_length != size):
            return np.interp(*self._melbank_interp_linspaces(size), melbank)
        # Not the slice: it is the buffer that every effect reads and the next
        # block of audio overwrites.
        return melbank.copy()

    def melbank_thirds(self, **kwargs):
        """
        Returns the melbank split into three sections (unequal length)
        Useful for effects that use lows, mids, and highs

        Returns three arrays guaranteed to be safe for max/mean operations
        (empty arrays replaced with array containing 0.0)
        """
        melbank = self.melbank(**kwargs)
        mel_length = len(melbank)
        splits = tuple(int(i * mel_length) for i in [0.2, 0.5])

        thirds = np.split(melbank, splits)

        # Ensure each third has at least one element to prevent NaN from max/mean
        # on empty arrays (can happen with very narrow frequency ranges)
        return tuple(arr if len(arr) > 0 else np.array([0.0]) for arr in thirds)


FrequencyRange = Annotated[
    str,
    OneOf(list(AudioReactiveEffect.POWER_FUNCS_MAPPING)),
    InForms(help="The part of the sound that the effect follows."),
]


register_enum_source(
    "audio_devices",
    # Lambdas look the methods up at call time, so tests that patch them still work.
    # {**...} widens dict[int, str] to the dict[object, str] the source declares.
    EnumSource(
        options=lambda: {**audio_devices.input_devices()},
        validate=lambda v: AudioInputSource.device_index_validator(v),
    ),
)
register_enum_source("tempo_methods", EnumSource(options=lambda: TEMPO_METHODS))
