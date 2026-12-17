"""The audio service: one owner for the audio source (step 5, #2200).

The core owns one AudioService. Effects read the audio state through its
accessors (EffectHost.audio_service in ledfx/plugin_host.py) instead of
the source's private attributes, and the audio callback reports each
sample's volume to the silence observer the core attached here.

It does not own the source's lifecycle yet. Four places still create the
source and assign ``core.audio``: EffectRegistry.__init__,
AudioReactiveEffect.activate, sendspin_eager_start and
SilenceSceneController._ensure_audio_monitor. The service reads whatever
source ``core.audio`` holds now. Moving those assignments here is the
second part of #2200.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

import numpy as np
from numpy.typing import NDArray

from ledfx.effects.audio import AudioInputSource

if TYPE_CHECKING:
    from ledfx.core import LedFxCore
    from ledfx.effects.audio import AudioAnalysisSource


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
