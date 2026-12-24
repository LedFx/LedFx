"""What a Sendspin stream plays: the audio that waits for its time, and whether it
can be heard."""

import heapq
import logging
import time
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

_LOGGER = logging.getLogger(__name__)

# Maximum samples per sub-chunk delivered to LedFx.
# Large FLAC frames (e.g. 4608 samples = 96ms) are split into pieces
# of this size so the FFT / beat-detection updates at ~60 Hz,
# matching sounddevice's blocksize = device_rate / sample_rate
# (e.g. 44100/60 = 735 for local mic, 48000/60 = 800 for Sendspin).
SUB_CHUNK_SAMPLES = 800  # ~16.7 ms at 48 kHz → 60 Hz update rate

# Allow 5 ms of jitter between chunks, as Snapcast does.
MAX_JOIN_ERROR_US = 5_000

# Late sub-chunks are dropped silently unless they are this far behind,
# in which case a throttled warning is logged (timing is likely broken).
_LATE_WARN_THRESHOLD_US = 1_000_000
_LATE_WARN_INTERVAL_S = 30.0


class PlaybackBuffer:
    """Decoded audio, cut into sub-chunks, until its play time.

    All times are microseconds on the clock of aiosendspin's client
    (CLOCK_MONOTONIC_RAW on Linux). ``loop.time()`` is CLOCK_MONOTONIC, which is
    slewed by NTP: on long-running hosts the two drift apart by seconds.
    """

    def __init__(self) -> None:
        # A heap of play times, a number to tell equal ones apart, and the audio.
        self._queued: list[tuple[int, int, NDArray[np.float32]]] = []
        self._number = 0
        # What is too short for a sub-chunk yet, and when it plays.
        self.drop_leftover()
        # Since the last warning about late audio, and when that was.
        self._late_dropped = 0
        self._late_warn_time: float | None = None

    def add(
        self,
        samples: NDArray[np.float32],
        play_time_us: int,
        sample_rate: int,
        now_us: int,
    ) -> None:
        """Queue audio at play_time_us. Join it to what the last chunk left over
        only if the times and sample rates agree. Drop late sub-chunks."""
        if len(samples) == 0:
            return
        if len(self._leftover):
            # Compare before dividing so fractional microseconds count at the boundary.
            total_before = self._origin_samples + len(self._leftover)
            if (
                sample_rate == self._leftover_rate
                and abs(
                    (play_time_us - self._origin_us) * sample_rate
                    - total_before * 1_000_000
                )
                <= MAX_JOIN_ERROR_US * sample_rate
            ):
                samples = np.concatenate([self._leftover, samples])
            else:
                self.drop_leftover()
        if not len(self._leftover):
            self._origin_us = play_time_us
            self._origin_samples = 0
            self._leftover_rate = sample_rate

        whole = len(samples) - len(samples) % SUB_CHUNK_SAMPLES
        for start in range(0, whole, SUB_CHUNK_SAMPLES):
            chunk_play_us = self._origin_us + (
                (self._origin_samples + start) * 1_000_000 // sample_rate
            )
            if chunk_play_us < now_us:
                self._warn_late_drop(now_us - chunk_play_us)
            else:
                self._number += 1
                sub_chunk = samples[start : start + SUB_CHUNK_SAMPLES].copy()
                heapq.heappush(self._queued, (chunk_play_us, self._number, sub_chunk))

        if whole < len(samples):
            self._origin_samples += whole
            self._leftover = samples[whole:].copy()
        else:
            self.drop_leftover()

    def take_due(self, now_us: int) -> NDArray[np.float32] | None:
        """The first sub-chunk whose play time has come, if there is one."""
        if self._queued and self._queued[0][0] <= now_us:
            _, _, sub_chunk = heapq.heappop(self._queued)
            return sub_chunk
        return None

    def drop_leftover(self) -> None:
        """For when the next audio doesn't follow the last."""
        self._origin_us: int = 0
        self._origin_samples: int = 0
        self._leftover: NDArray[np.float32] = np.array([], dtype=np.float32)
        self._leftover_rate: int = 0

    def clear(self, from_us: int | None = None) -> int:
        """Discard all audio, or what plays from this time on. Returns how many
        sub-chunks that were."""
        self.drop_leftover()  # the newest audio, so it goes in any case
        there = len(self._queued)
        self._queued = [
            queued
            for queued in self._queued
            if from_us is not None and queued[0] < from_us
        ]
        heapq.heapify(self._queued)
        return there - len(self._queued)

    def _warn_late_drop(self, late_us: int) -> None:
        """Log a throttled warning when sub-chunks arrive far too late."""
        self._late_dropped += 1
        if late_us < _LATE_WARN_THRESHOLD_US:
            return
        now = time.monotonic()
        if (
            self._late_warn_time is not None
            and now - self._late_warn_time < _LATE_WARN_INTERVAL_S
        ):
            return
        self._late_warn_time = now
        _LOGGER.warning(
            "Sendspin audio arriving %.1f s past its play time; "
            "dropped %d late sub-chunks",
            late_us / 1_000_000,
            self._late_dropped,
        )
        self._late_dropped = 0


class SourceSilenceObserver(Protocol):
    """Told what the stream knows of playback: the audio service, which
    passes it to the silence scene. Called on the stream's thread."""

    def report_source_silence(self, reason: str) -> None:
        """Playback is silent whatever the samples say: paused, muted, at
        volume 0 or disconnected."""
        ...

    def report_source_unknown(self, reason: str) -> None:
        """Playback may be audible: go by the samples' volume again."""
        ...


class PlaybackState:
    """Whether the server plays, as far as its messages tell. Each change goes to
    the observer."""

    def __init__(self, observer: SourceSilenceObserver | None) -> None:
        self._observer = observer
        self._has_connected = False
        self._is_gone = False
        self._is_paused = False
        self._is_muted = False
        self._volume = 100
        # When audio last came or was announced. None while none is expected.
        self._last_audio: float | None = None

    def connected(self) -> None:
        self._has_connected = True
        self._is_gone = False
        self._report("sendspin_connected")

    def disconnected(self) -> None:
        if self._has_connected:
            self._is_gone = True
            self._report("sendspin_disconnected")

    def stream_started(self) -> None:
        self._last_audio = time.monotonic()
        self._is_paused = False
        self._is_gone = False
        self._report("sendspin_stream_started")

    def stream_ended(self) -> None:
        self._last_audio = None
        self._is_paused = True
        self._report("sendspin_stream_ended")

    def audio_arrived(self) -> None:
        was_expected = self._last_audio is not None
        self._last_audio = time.monotonic()
        if not was_expected:  # the start of the stream was missed
            self._report("sendspin_audio_received")

    def audio_timed_out(self) -> None:
        self._last_audio = None
        self._is_gone = True
        self._report("sendspin_audio_timeout")

    def expect_no_audio(self) -> None:
        self._last_audio = None

    def seconds_without_audio(self) -> float:
        """0 while none is expected."""
        return 0 if self._last_audio is None else time.monotonic() - self._last_audio

    def progress_told(self, playback_speed: int | None) -> bool:
        """None is for a track without progress. Returns whether playback is paused."""
        if playback_speed is not None or self._is_paused:
            self._is_paused = playback_speed == 0
            self._report(
                "sendspin_paused" if self._is_paused else "sendspin_playback_resumed"
            )
        return self._is_paused

    def mute_told(self, mute: bool) -> None:
        self._is_muted = mute
        self._report("sendspin_muted" if mute else "sendspin_unmuted")

    def volume_told(self, volume: int) -> None:
        self._volume = volume
        self._report("sendspin_volume_changed")

    def _report(self, reason: str) -> None:
        if self._observer is None:
            return
        if (
            self._is_gone
            or self._is_paused
            or self._is_muted
            or self._volume == 0
            or self._last_audio is None
        ):
            self._observer.report_source_silence(reason)
        else:
            self._observer.report_source_unknown(reason)
