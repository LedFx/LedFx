"""The audio service: one owner for the audio source (step 5, #2200).

The core owns one AudioService, and the service owns the one audio source.
It creates the source when something first subscribes (an audio effect,
the silence scene) or when Sendspin's always-on wants the stream open, and
keeps it for the life of LedFx. Nothing else creates a source.

Effects subscribe through the service and read the audio state through
its accessors (EffectHost.audio_service in ledfx/plugin_host.py) instead
of the source's private attributes. The audio callback and the Sendspin
stream report to the silence observer the core attached here.

Choosing the audio input device goes through select_device, which the v1
API and MQTT both call.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Protocol

import numpy as np
from numpy.typing import NDArray

from ledfx.effects.audio import (
    AudioAnalysisSource,
    AudioInputSource,
    SilenceObserver,
)
from ledfx.errors import Invalid, ensure_writable
from ledfx.events import AudioDeviceListChangedEvent
from ledfx.loop_thread import Generation, assert_loop_thread
from ledfx.sendspin.config import is_always_on as is_sendspin_device

if TYPE_CHECKING:
    from ledfx.configuration.models import AudioConfig, MelbanksConfig
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)


class Spectrum(Protocol):
    """One frame's spectrum, as aubio's cvec holds it (aubio has no stubs)."""

    @property
    def norm(self) -> NDArray[np.float32]:
        """The magnitude of each frequency bin."""
        ...

    @property
    def phas(self) -> NDArray[np.float32]:
        """The phase of each frequency bin."""
        ...


AudioCallback = Callable[[], None]
"""Called on every audio frame, on the audio thread."""


class AudioService:
    """The audio source's public face. Its accessors are safe from any
    thread: they read values the audio thread replaces whole."""

    def __init__(self, core: LedFxCore) -> None:
        self._core = core
        self._silence_observer: SilenceObserver | None = None
        self._source: AudioAnalysisSource | None = None
        # Effects subscribe from the loop and from render threads, so two
        # first subscribers must not both create a source. Creating one opens
        # no stream, so nothing waits here for an open.
        self._source_lock = threading.Lock()
        # Guards the shared audio config between the loop, which stores the
        # configs it accepts, and the source's stream changes, which write
        # back what they resolve from one. Each store starts a generation;
        # the source holds the ticket of the store it last took
        # (take_audio_config).
        self._audio_config_lock = threading.Lock()
        self._audio_config_stores = Generation()
        self._audio_config_taken = self._audio_config_stores.current()

    def attach_silence_observer(self, observer: SilenceObserver) -> None:
        """Tell observer every sample's volume from now on. Loop only: the
        core attaches its silence scene controller when it creates it."""
        self._silence_observer = observer

    def report_volume(self, volume: float | None) -> None:
        """Pass a sample's filtered volume to the silence observer, if one
        is attached. Called by the audio callback; safe from any thread."""
        observer = self._silence_observer
        if observer is not None:
            observer.report_volume(volume)

    def report_source_silence(self, reason: str) -> None:
        """Tell the silence observer, if one is attached, that the source is
        silent (a Sendspin stream paused, muted or disconnected). Safe from
        any thread."""
        observer = self._silence_observer
        if observer is not None:
            observer.report_source_silence(reason)

    def report_source_unknown(self, reason: str) -> None:
        """Tell the silence observer, if one is attached, to go by the
        samples' volume again. Safe from any thread."""
        observer = self._silence_observer
        if observer is not None:
            observer.report_source_unknown(reason)

    def subscribe(self, callback: AudioCallback) -> AudioAnalysisSource:
        """Call callback on every audio frame from now on, starting the
        source (and its stream) if need be. Returns the source, to read the
        analysis from. Safe from any thread."""
        source = self.start_source()
        source.subscribe(callback)
        return source

    def unsubscribe(self, callback: AudioCallback) -> None:
        """Stop calling callback. The stream closes a while after its last
        subscriber leaves (AudioInputSource.unsubscribe). Safe from any
        thread."""
        source = self._source
        if source is not None:
            source.unsubscribe(callback)

    def _finished_source(self) -> AudioAnalysisSource | None:
        """The source, or None if there is none: a source being started on
        another thread (from the config as it was) is waited for, so a
        config change reaches it instead of being lost."""
        with self._source_lock:
            return self._source

    def start_source(self) -> AudioAnalysisSource:
        """The source, created from the audio config if there is none yet.
        Safe from any thread: two first callers get the same source. A new
        source's stream is closed: its first subscribe, or open_stream,
        opens it."""
        with self._source_lock:
            if self._source is None:
                self._source = AudioAnalysisSource(
                    self._core,
                    self._core.config.audio.model_dump(),
                    silence_observer=self,
                )
            return self._source

    def apply_audio_config(self, audio: AudioConfig) -> None:
        """The API stored a new audio config: the source, if there is one,
        takes it, and Sendspin's always-on is checked again, as the device
        may now be a Sendspin server. Loop only.

        It stores the config the API accepted again, under the audio config
        lock: a write-back from an older stream change may have landed over
        it, and none lands after."""
        self._store_audio_config(audio)
        source = self._finished_source()
        if source is not None:
            source.update_config_in_turn(audio.model_dump())
        self.reconcile_sendspin_always_on()

    def apply_melbanks_config(self, melbanks: MelbanksConfig) -> None:
        """The API stored new melbank settings: the source's melbanks are
        rebuilt with them. A source started later reads them itself. Loop
        only."""
        source = self._finished_source()
        if source is not None:
            source.change_melbanks(melbanks)

    def reconcile_sendspin_always_on(self) -> None:
        """Keep the stream open while Sendspin's always-on asks for it, and
        let it go when it no longer does. Loop only: startup, a change to
        the Sendspin servers and a config change call it.

        With always-on set and a Sendspin device chosen, the source starts
        (or takes the config again) and opens its stream. With always-on
        off, an open stream nothing listens to stops, off the loop.
        """
        config = self._core.config
        if not config.sendspin_always_on:
            source = self._source
            if source is not None:
                source.release_unused_stream()
            return
        if not self._sendspin_device_chosen(config.audio):
            return
        _LOGGER.info(
            "Sendspin always-on: starting audio (device %s, name=%r)",
            config.audio.audio_device,
            config.audio.audio_device_name,
        )
        source = self._source
        try:
            if source is None:
                self.start_source().open_stream()
            else:
                source.update_config_in_turn(config.audio.model_dump())
        except Exception as exc:  # noqa: BLE001 - startup goes on without it
            _LOGGER.warning("Sendspin always-on could not start audio: %s", exc)

    @staticmethod
    def _sendspin_device_chosen(audio: AudioConfig) -> bool:
        """Whether the chosen input device is a Sendspin server: by name,
        or by index for configs from before the name was stored. The name
        goes first, as indexes move when the device list changes."""
        return audio.audio_device_name.startswith("SENDSPIN:") or is_sendspin_device(
            audio.audio_device,
            AudioInputSource.query_devices,
            AudioInputSource.query_hostapis,
        )

    def handle_device_list_change(self) -> None:
        """The system's audio devices changed: refresh the list and, with a
        source, find its device again and open its stream if something
        wants it, in turn with its other stream changes. Then it fires
        AudioDeviceListChangedEvent, so a listener that reads the device
        list gets the new one. Loop only: the core's audio-hotplug monitor
        calls it."""
        with self._source_lock:
            source = self._source
            if source is None:
                # Under the lock, a first source waits for the rescan.
                AudioInputSource.refresh_device_list()
                self._core.events.fire_event(AudioDeviceListChangedEvent())
                return
        source.handle_device_list_change_in_turn()

    def select_device(self, index: int) -> None:
        """Choose the audio input device: store its index and name, switch
        the running source to it and save. Loop only.

        Raises SafeMode in safe mode, then Invalid when no input device has
        this index now. Storing the device's current name replaces a stale
        one, so the choice is found by name if the indexes move before the
        next start. A source started later reads the stored choice.
        """
        assert_loop_thread(self._core.loop)
        ensure_writable(self._core)
        if (
            isinstance(index, bool)
            or index not in AudioInputSource.valid_device_indexes()
        ):
            raise Invalid(f"Invalid device index [{index}]")
        device_index = int(index)  # JSON may name device 2 as 2.0
        # Under the source lock, a source being started finishes first (it
        # stores the config it started from), and one started after this
        # starts from the choice.
        with self._source_lock:
            source = self._source
            config = self._core.config
            selected = config.audio.model_copy(
                update={
                    "audio_device": device_index,
                    "audio_device_name": self.device_name(device_index),
                }
            )
            self._store_audio_config(selected)
        if source is not None:
            source.update_config_in_turn(selected.model_dump())
        self._core.config_store.request_save()

    def _store_audio_config(self, audio: AudioConfig) -> None:
        """Make audio the shared audio config. Loop only. A write-back from
        a stream change that took an earlier config is dropped from now on:
        this config is queued behind it."""
        with self._audio_config_lock:
            self._core.config.audio = audio
            self._audio_config_stores.next()

    def take_audio_config(self, config: Mapping[str, object]) -> None:
        """The source begins a config change with config. If it is the
        shared config as stored now, the source's write-backs land from now
        on, until the loop stores another. If not, the loop has stored a
        newer one since this change was queued, and its own change is
        queued behind: the write-backs are dropped till it begins."""
        with self._audio_config_lock:
            if config == self._core.config.audio.model_dump():
                self._audio_config_taken = self._audio_config_stores.current()

    def write_back_audio_config(self, audio: AudioConfig) -> bool:
        """Store what the source resolved from the config it took: a device
        index, a normalised config. Safe from any thread. Returns False, and
        stores nothing, if the loop has stored a newer config since."""
        with self._audio_config_lock:
            if not self._audio_config_taken.is_current():
                return False
            self._core.config.audio = audio
            return True

    def restart_sendspin_stream(self, server_id: str) -> None:
        """Reopen the stream if it uses this Sendspin server, so it connects
        with the server's settings as they are now (a new address or client
        name). Loop only: the server API calls it after saving the change.

        The stream opens again only if something still wants it: an effect
        listening, or Sendspin's always-on.
        """
        source = self.source
        if source is None or not self._uses_sendspin_server(server_id):
            return
        _LOGGER.info("Sendspin server '%s' changed; reopening its stream.", server_id)
        source.reopen_stream()

    def close_sendspin_stream(self, server_id: str) -> None:
        """Close the stream if it uses this Sendspin server, which has been
        removed. Loop only."""
        source = self.source
        if source is None or not self._uses_sendspin_server(server_id):
            return
        _LOGGER.info("Sendspin server '%s' removed; closing its stream.", server_id)
        source.close_stream()

    def _uses_sendspin_server(self, server_id: str) -> bool:
        return self.active_device_name == f"SENDSPIN: {server_id}"

    @staticmethod
    def device_name(index: int) -> str:
        """The name stored with a device index: the name of the input device
        with that index now, or "" when there is none."""
        return AudioInputSource.input_devices().get(index, "")

    @property
    def source(self) -> AudioAnalysisSource | None:
        """The audio source, or None until something starts one."""
        return self._source

    def measured_volume(self) -> float | None:
        """The latest sample's filtered volume, or None before a source has
        measured one."""
        source = self._source
        if source is None:
            return None
        return source.measured_volume()

    @property
    def min_volume(self) -> float:
        """The volume below which audio counts as silence."""
        source = self.source
        if source is None:
            return self._core.config.audio.min_volume
        return source.min_volume

    def frequency_domain(self) -> Spectrum | None:
        """The latest frame's spectrum, or None without a source."""
        source = self.source
        if source is None:
            return None
        return source.frequency_domain()

    def tempo_bpm(self) -> float:
        """The tempo the beat tracker hears, in beats per minute; 0.0
        without a source."""
        source = self.source
        if source is None:
            return 0.0
        return source.tempo_bpm()

    def tempo_confidence(self) -> float:
        """How sure the beat tracker is of its tempo; 0.0 without a source."""
        source = self.source
        if source is None:
            return 0.0
        return source.tempo_confidence()

    @property
    def stream_active(self) -> bool:
        """Whether an audio stream is open."""
        return AudioInputSource.stream_active()

    @property
    def active_device_name(self) -> str | None:
        """The name of the device the open stream uses, or None."""
        return AudioInputSource.active_device_name()
