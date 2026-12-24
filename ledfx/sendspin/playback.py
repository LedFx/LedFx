"""The audio of a Sendspin stream that waits for its time."""

import heapq
import logging
import time

import numpy as np
from numpy.typing import NDArray

_LOGGER = logging.getLogger(__name__)

# Maximum samples per sub-chunk delivered to LedFx.
# Large FLAC frames (e.g. 4608 samples = 96ms) are split into pieces
# of this size so the FFT / beat-detection updates at ~60 Hz,
# matching sounddevice's blocksize = device_rate / sample_rate
# (e.g. 44100/60 = 735 for local mic, 48000/60 = 800 for Sendspin).
SUB_CHUNK_SAMPLES = 800  # ~16.7 ms at 48 kHz → 60 Hz update rate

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
        # Timestamp-sorted playback buffer: heap of (play_time_us, seq, audio)
        self._chunk_buffer: list[tuple[int, int, NDArray[np.float32]]] = []
        self._chunk_seq: int = 0

        # Leftover samples from previous frame, carried over so every
        # callback receives exactly SUB_CHUNK_SAMPLES samples.
        self._leftover: NDArray[np.float32] = np.array([], dtype=np.float32)
        self._leftover_ts: int = 0  # play-time (us) of leftover samples

        # Throttling state for the "sub-chunks dropped as late" warning.
        self._late_dropped: int = 0
        self._late_warn_time: float | None = None

    def add(
        self,
        samples: NDArray[np.float32],
        play_time_us: int,
        sample_rate: int,
        now_us: int,
    ) -> None:
        """
        Schedule decoded mono float32 samples into the heap playback buffer.

        Args:
            samples:      Mono float32 numpy array of decoded audio.
            play_time_us: Intended play time (µs) for the first sample in
                          *samples*.  Ignored when leftover samples from the
                          previous chunk are prepended - in that case the
                          leftover's saved timestamp is used as the base.
            sample_rate:  Sample rate of *samples* in Hz.
            now_us:       The time now, on the clock of the play times.
        """
        sub_duration_us = int(SUB_CHUNK_SAMPLES / sample_rate * 1_000_000)

        # Prepend any leftover samples from the previous frame and use
        # the leftover's original timestamp as the base so carryover
        # samples keep their scheduled play time.
        if len(self._leftover) > 0:
            samples = np.concatenate([self._leftover, samples])
            base_ts = self._leftover_ts
            self._leftover = np.array([], dtype=np.float32)
        else:
            base_ts = play_time_us

        total_samples = len(samples)
        n_full = total_samples // SUB_CHUNK_SAMPLES
        remainder = total_samples % SUB_CHUNK_SAMPLES

        # Per-sub-chunk late check: drop only sub-chunks whose play time
        # is already in the past instead of discarding the entire packet.
        if n_full > 0:
            for i in range(n_full):
                sub_play = base_ts + i * sub_duration_us
                if sub_play < now_us:
                    self._warn_late_drop(now_us - sub_play)
                    continue
                start = i * SUB_CHUNK_SAMPLES
                end = start + SUB_CHUNK_SAMPLES
                self._chunk_seq += 1
                heapq.heappush(
                    self._chunk_buffer,
                    (
                        sub_play,
                        self._chunk_seq,
                        samples[start:end].copy(),
                    ),
                )

        # Save leftover samples with their scheduled play time.
        if remainder > 0:
            self._leftover = samples[n_full * SUB_CHUNK_SAMPLES :].copy()
            self._leftover_ts = base_ts + n_full * sub_duration_us

    def take_due(self, now_us: int) -> NDArray[np.float32] | None:
        """The first sub-chunk whose play time has come, if there is one."""
        if self._chunk_buffer and self._chunk_buffer[0][0] <= now_us:
            _, _, chunk = heapq.heappop(self._chunk_buffer)
            return chunk
        return None

    def drop_leftover(self) -> None:
        """Forget the partial chunk: what comes next doesn't follow it."""
        self._leftover = np.array([], dtype=np.float32)
        self._leftover_ts = 0

    def clear(self) -> int:
        """Discard queued audio and any partial chunk from the previous stream."""
        self._leftover = np.array([], dtype=np.float32)
        self._leftover_ts = 0
        discarded = len(self._chunk_buffer)
        self._chunk_buffer.clear()
        return discarded

    def clear_from(self, cutoff: int) -> int:
        """Discard the queued audio from this play time on."""
        # The partial chunk is the newest audio, so it goes in any case.
        self.drop_leftover()
        kept = [queued for queued in self._chunk_buffer if queued[0] < cutoff]
        discarded = len(self._chunk_buffer) - len(kept)
        heapq.heapify(kept)
        self._chunk_buffer = kept
        return discarded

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
