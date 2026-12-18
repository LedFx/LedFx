"""The audio service: one owner for the audio source (step 5, #2200).

The core owns one AudioService. Effects read the audio state through its
accessors (EffectHost.audio_service in ledfx/plugin_host.py) instead of
the source's private attributes, and the audio callback reports each
sample's volume to the silence observer the core attached here.

Choosing the audio input device goes through select_device, which the
v1 API and MQTT both call.

It does not own the source's lifecycle yet. Four places still create the
source and assign ``core.audio``: EffectRegistry.__init__,
AudioReactiveEffect.activate, sendspin_eager_start and
SilenceSceneController._ensure_audio_monitor. The service reads whatever
source ``core.audio`` holds now. Moving those assignments here is the
second part of #2200.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Protocol

import numpy as np
from numpy.typing import NDArray

from ledfx.effects.audio import AudioInputSource
from ledfx.errors import Invalid, ensure_writable
from ledfx.loop_thread import assert_loop_thread

if TYPE_CHECKING:
    from ledfx.core import LedFxCore
    from ledfx.effects.audio import AudioAnalysisSource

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


class SilenceObserver(Protocol):
    """Told every sample's volume, to notice silence: the core's
    SilenceSceneController."""

    def report_volume(self, volume: float | None) -> None:
        """Safe from any thread: the audio callback calls it."""
        ...


class AudioService:
    """The audio source's public face. Its accessors are safe from any
    thread: they read values the audio thread replaces whole."""

    def __init__(self, core: LedFxCore) -> None:
        self._core = core
        self._silence_observer: SilenceObserver | None = None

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
        config = self._core.config
        config.audio = config.audio.model_copy(
            update={
                "audio_device": device_index,
                "audio_device_name": self.device_name(device_index),
            }
        )
        source = self.source
        if source is not None:
            source.update_config(config.audio.model_dump())
        self._core.config_store.request_save()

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
        source.deactivate()
        if source.wants_stream():
            source.activate()

    def close_sendspin_stream(self, server_id: str) -> None:
        """Close the stream if it uses this Sendspin server, which has been
        removed. Loop only."""
        source = self.source
        if source is None or not self._uses_sendspin_server(server_id):
            return
        _LOGGER.info("Sendspin server '%s' removed; closing its stream.", server_id)
        source.deactivate()

    def _uses_sendspin_server(self, server_id: str) -> bool:
        return self.active_device_name == f"SENDSPIN: {server_id}"

    @staticmethod
    def device_name(index: int) -> str:
        """The name stored with a device index: the name of the input device
        with that index now, or "" when there is none."""
        return AudioInputSource.input_devices().get(index, "")

    @property
    def source(self) -> AudioAnalysisSource | None:
        """The audio source now, or None until something starts one."""
        return self._core.audio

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
