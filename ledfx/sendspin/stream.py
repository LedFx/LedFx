"""Sendspin audio stream implementation for LedFx.

This module implements the audio stream interface expected by LedFx's AudioInputSource,
receiving audio from a Sendspin server and converting it to LedFx's expected format.
"""

import asyncio
import heapq
import logging
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from ledfx.consts import PROJECT_VERSION
from ledfx.events import AudioSourceErrorEvent, Events
from ledfx.loop_thread import call_on_loop, log_failure_of
from ledfx.messages import Message, Told
from ledfx.name_lookup import LedFxLoop
from ledfx.nowplaying.providers.sendspin import (
    LedFxNowPlaying,
    SendspinNowPlayingProvider,
)
from ledfx.sendspin.config import BUFFER_CAPACITY, MANUFACTURER, PRODUCT_NAME
from ledfx.sendspin.identity import load_or_create_identity
from ledfx.utilities.security_utils import url_for_log

try:
    import pyflac
except (ImportError, OSError):
    pyflac = None

from aiosendspin.client import SendspinClient
from aiosendspin.client.models import AudioFormat
from aiosendspin.models import AudioCodec, PlayerCommand, Roles
from aiosendspin.models.artwork import ArtworkChannel, ArtworkStatePayload
from aiosendspin.models.core import (
    DeviceInfo,
    GroupUpdatePayload,
    ServerCommandPayload,
    ServerStatePayload,
    StreamClearMessage,
    StreamStartMessage,
)
from aiosendspin.models.metadata import MetadataStatePayload
from aiosendspin.models.player import ClientHelloPlayerSupport, SupportedAudioFormat
from aiosendspin.models.types import ArtworkSource, PictureFormat
from aiosendspin.noise import (
    ClientPairingStore,
    FileClientPairingStore,
    HandshakeAbortedError,
    Identity,
    InitRejectedError,
    InMemoryClientPairingStore,
)

_LOGGER = logging.getLogger(__name__)

# Maximum samples per sub-chunk delivered to LedFx.
# Large FLAC frames (e.g. 4608 samples = 96ms) are split into pieces
# of this size so the FFT / beat-detection updates at ~60 Hz,
# matching sounddevice's blocksize = device_rate / sample_rate
# (e.g. 44100/60 = 735 for local mic, 48000/60 = 800 for Sendspin).
_SUB_CHUNK_SAMPLES = 800  # ~16.7 ms at 48 kHz → 60 Hz update rate

# Late sub-chunks are dropped silently unless they are this far behind,
# in which case a throttled warning is logged (timing is likely broken).
_LATE_WARN_THRESHOLD_US = 1_000_000
_LATE_WARN_INTERVAL_S = 30.0

_SERVER_TOO_OLD = Message(
    "sendspin_server_too_old",
    "This Sendspin server is too old for LedFx. Update Music Assistant to version "
    "2.10.14 or newer. If it is that new already, something else answers at the "
    "server's address.",
)
# A server that is stopping can look like an old one, but not twice in a row.
_ATTEMPTS_BEFORE_TOO_OLD = 2
_TOO_OLD_RETRY_SECONDS = 60.0

# Longer than a decoder needs for all the audio that can wait in it.
_FLAC_END_SECONDS = 2.0
# How soon a decoder that gave up gets a successor, if it was new itself.
_FLAC_RESTART_SECONDS = 1.0


class _ServerTooOldError(ConnectionError):
    """The server seems to speak a Sendspin version from before aiosendspin 11."""


class _LedFxConfig(LedFxNowPlaying, Protocol):
    """LedFx fields needed to persist Sendspin state."""

    @property
    def config_dir(self) -> str: ...

    @property
    def events(self) -> Events: ...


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


class _FlacDecoder(Protocol):
    """Operations used from pyflac's decoder, which has no typed API."""

    @property
    def state(self) -> object: ...

    def process(self, data: bytes) -> None: ...

    def finish(self) -> None: ...


class SendspinAudioStream:
    """
    Audio stream that receives Sendspin audio chunks and feeds LedFx.

    Implements the same interface as WebAudioStream to work with LedFx's
    AudioInputSource system.

    Args:
        config: Configuration dict with server_url, client_name, etc.
        callback: LedFx's _audio_sample_callback(data, frame_count, time_info, status)
        instance_id: Persistent LedFx installation UUID from top-level config.
            Retained for compatibility with LedFx's persistent installation config.
        name: The server's name in LedFx, for the error event.
        on_problem: Called from the stream's thread with why the server can't be
            used, in a sentence for people, and with None once it can.
    """

    # Watchdog constants
    _HEARTBEAT_INTERVAL = 10.0  # seconds between watchdog checks
    _WATCHDOG_TIMEOUT = 15.0  # seconds without audio before auto-reconnect
    DEFAULT_SAMPLE_RATE = 48000

    def __init__(
        self,
        config: Mapping[str, object],
        callback: Callable[
            [NDArray[np.float32], int, object | None, object | None], None
        ],
        instance_id: str = "",
        ledfx: _LedFxConfig | None = None,
        silence_observer: SourceSilenceObserver | None = None,
        name: str = "",
        on_problem: Callable[[Told | None], None] | None = None,
    ) -> None:
        """Set up stream state; see the class docstring for the arguments.

        ``ledfx`` is optional and enables the Now Playing bridge.
        ``silence_observer`` is told when playback is paused, muted or
        disconnected, and when it may be audible again.
        """
        self.config = config
        self.callback = callback
        self._instance_id = instance_id
        self._ledfx = ledfx
        self._silence_observer = silence_observer
        self._device_name = f"SENDSPIN: {name}" if name else "SENDSPIN"
        self._on_problem = on_problem
        # Attempts in a row that ended as those with an old server do.
        self._too_old_attempts = 0
        if not instance_id:
            raise ValueError("instance_id must be provided and non-empty")

        # Now Playing provider (bridges metadata to NowPlayingService)
        self._now_playing_provider: SendspinNowPlayingProvider | None = (
            SendspinNowPlayingProvider(ledfx) if ledfx is not None else None
        )
        self._active: bool = False
        self._client: SendspinClient | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._stop_event: asyncio.Event | None = None
        self._reconnect_task: asyncio.Task[None] | None = None
        # When the server answered, on the clock of the stream's loop. None while
        # it hasn't in this attempt.
        self._connected_at: float | None = None

        # Timestamp-sorted playback buffer: heap of (play_time_us, seq, audio)
        self._chunk_buffer: list[tuple[int, int, NDArray[np.float32]]] = []
        self._chunk_seq: int = 0
        self._buffer_lock = threading.Lock()
        self._scheduler_task: asyncio.Task[None] | None = None

        # FLAC decoder (persistent across chunks within a stream).
        # Recreated on _stream_start_handler; None until first FLAC chunk.
        self._flac_decoder: _FlacDecoder | None = None
        self._flac_bit_depth: int = 16  # bit depth negotiated with server
        self._flac_fmt_logged: bool = False
        self._flac_started_at: float = 0.0
        # pyFLAC decodes in a thread of its own, some time after a chunk was
        # given to it. So the play times of the chunks wait here for their audio.
        # Each decoder has a queue of its own.
        self._flac_play_times_us: deque[int] = deque()
        # Where the audio decoded last ends. Only pyFLAC's thread uses it.
        self._flac_decoded_until_us: int = 0

        # Leftover samples from previous frame, carried over so every
        # callback receives exactly _SUB_CHUNK_SAMPLES samples.
        self._leftover: NDArray[np.float32] = np.array([], dtype=np.float32)
        self._leftover_ts: int = 0  # play-time (us) of leftover samples

        # Throttling state for the "sub-chunks dropped as late" warning.
        self._late_dropped: int = 0
        self._late_warn_time: float | None = None

        # When the scheduler last handed LedFx audio (time.monotonic()), or
        # None before the first: the silence feed fills the gaps. Stream
        # loop only.
        self._last_delivery: float | None = None
        self._silence_task: asyncio.Task[None] | None = None

        # Heartbeat/watchdog state.
        # _last_audio_chunk_time is None until the first audio chunk after a
        # stream_start event.  The watchdog only fires when _expecting_audio is
        # True so that idle / paused streams do not trigger constant reconnects.
        self._last_audio_chunk_time: float | None = None
        self._expecting_audio: bool = False
        self._has_connected: bool = False
        self._sendspin_paused = False
        self._sendspin_muted = False
        self._sendspin_volume = 100
        self._sendspin_disconnected = False
        self._heartbeat_task: asyncio.Task[None] | None = None
        self._identity: Identity | None = None
        self._pairing_store: ClientPairingStore | None = None

        _LOGGER.info(
            "Sendspin stream initialized for server: %s (id=%s)",
            url_for_log(str(config.get("server_url", "unknown"))),
            id(self),
        )

    def _audio_chunk_handler(
        self,
        timestamp: int,
        chunk_data: bytes,
        audio_format: AudioFormat,
        send_ahead_us: int,
    ) -> None:
        """
        Called by aiosendspin when an audio chunk arrives.

        Converts the audio to float32 mono and inserts it into a
        timestamp-sorted buffer.  The scheduler loop releases chunks
        to LedFx at the correct play time so visualisation stays in
        sync with speakers playing the same stream.

        Args:
            timestamp: Server timestamp in microseconds (raw, not offset-adjusted)
            chunk_data: Raw audio bytes from Sendspin
            audio_format: Audio format description for this chunk
            send_ahead_us: How long before its play time the server sent it (unused)
        """
        if not self._active or self._client is None:
            return
        if not chunk_data:
            return  # pyFLAC would wait for its audio for ever

        # Heartbeat/watchdog: record the time of this chunk so the watchdog
        # knows audio is still flowing.  Also ensure _expecting_audio stays
        # True while chunks are arriving (guards against a missed stream_start).
        now_mono = time.monotonic()
        self._last_audio_chunk_time = now_mono
        was_expecting_audio = self._expecting_audio
        self._expecting_audio = True
        if not was_expecting_audio:
            self._report_sendspin_state("sendspin_audio_received")

        try:
            play_time_us = self._client.compute_play_time(timestamp)
            sample_rate = audio_format.pcm_format.sample_rate

            if audio_format.codec == AudioCodec.FLAC:
                # pyFLAC path: decoded PCM is delivered to
                # _flac_write_callback which calls _schedule_mono_samples
                # directly.
                if self._flac_has_given_up():
                    if now_mono - self._flac_started_at < _FLAC_RESTART_SECONDS:
                        return
                    self._finish_flac_decoder("damaged audio")
                    # What comes now doesn't follow the audio before.
                    self._leftover = np.array([], dtype=np.float32)
                if self._flac_decoder is None:
                    _LOGGER.info(
                        "Initialising FLAC decoder on first chunk "
                        "(codec=%s rate=%d bit_depth=%d channels=%d)",
                        audio_format.codec,
                        audio_format.pcm_format.sample_rate,
                        audio_format.pcm_format.bit_depth,
                        audio_format.pcm_format.channels,
                    )
                    self._init_flac_decoder(audio_format)
                try:
                    decoder = self._flac_decoder
                    if decoder is None:
                        raise RuntimeError("FLAC decoder failed to initialize")
                    # First, since the callback can come before process() returns.
                    self._flac_play_times_us.append(play_time_us)
                    decoder.process(chunk_data)
                except Exception as e:
                    _LOGGER.warning(
                        "Error processing FLAC audio chunk: %s",
                        e,
                        exc_info=True,
                    )
            else:
                # PCM path: decode synchronously then schedule.
                audio_float32 = self._convert_to_float32_mono(chunk_data, audio_format)
                self._schedule_mono_samples(audio_float32, play_time_us, sample_rate)
        except Exception as e:
            _LOGGER.warning(
                "Error processing audio chunk (codec=%s): %s",
                getattr(audio_format, "codec", "unknown"),
                e,
                exc_info=True,
            )

    def _now_us(self, loop: asyncio.AbstractEventLoop) -> int:
        """Return "now" in the same clock domain as ``compute_play_time()``.

        aiosendspin computes play times with the client's own clock
        (``RawMonotonicClock`` = CLOCK_MONOTONIC_RAW on Linux), while
        ``loop.time()`` is CLOCK_MONOTONIC, which is slewed by NTP.  On
        long-running hosts the two drift apart by seconds, so comparing
        a play time against ``loop.time()`` drops every chunk with less
        lead time than the drift, or delays chunks by the drift.
        The loop clock is only a fallback when no client exists.
        """
        client = self._client
        if client is not None:
            return client.now_us()
        return int(loop.time() * 1_000_000)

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
            "dropped %d late sub-chunks (id=%s)",
            late_us / 1_000_000,
            self._late_dropped,
            id(self),
        )
        self._late_dropped = 0

    def _schedule_mono_samples(
        self,
        samples: NDArray[np.float32],
        play_time_us: int,
        sample_rate: int,
    ) -> None:
        """
        Schedule decoded mono float32 samples into the heap playback buffer.

        Extracted so both the PCM path and the callback-driven FLAC backend
        (Stage 2) share identical leftover-handling and scheduling logic
        without duplication.  Keeping the scheduling in one place also means
        the FLAC backend can be purely callback-driven (pyFLAC fires this
        in its own thread) without any duplicate heap/leftover state.

        Args:
            samples:      Mono float32 numpy array of decoded audio.
            play_time_us: Intended play time (µs) for the first sample in
                          *samples*.  Ignored when leftover samples from the
                          previous chunk are prepended - in that case the
                          leftover's saved timestamp is used as the base.
            sample_rate:  Sample rate of *samples* in Hz.
        """
        sub_duration_us = int(_SUB_CHUNK_SAMPLES / sample_rate * 1_000_000)
        loop = self._loop
        if loop is None:
            return
        now_us = self._now_us(loop)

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
        n_full = total_samples // _SUB_CHUNK_SAMPLES
        remainder = total_samples % _SUB_CHUNK_SAMPLES

        # Per-sub-chunk late check: drop only sub-chunks whose play time
        # is already in the past instead of discarding the entire packet.
        if n_full > 0:
            with self._buffer_lock:
                for i in range(n_full):
                    sub_play = base_ts + i * sub_duration_us
                    if sub_play < now_us:
                        self._warn_late_drop(now_us - sub_play)
                        continue
                    start = i * _SUB_CHUNK_SAMPLES
                    end = start + _SUB_CHUNK_SAMPLES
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
            self._leftover = samples[n_full * _SUB_CHUNK_SAMPLES :].copy()
            self._leftover_ts = base_ts + n_full * sub_duration_us

    def _convert_to_float32_mono(
        self, data: bytes, audio_format: AudioFormat
    ) -> NDArray[np.float32]:
        """
        Convert Sendspin PCM audio to LedFx format (float32 mono).

        FLAC chunks are no longer routed here - they go directly through
        the pyFLAC decoder in _audio_chunk_handler.

        Args:
            data: Raw audio bytes
            audio_format: Audio format information from Sendspin

        Returns:
            numpy array of float32 mono audio samples
        """
        codec = audio_format.codec
        pcm = audio_format.pcm_format
        bit_depth = pcm.bit_depth
        channels = pcm.channels

        # Handle PCM (most common)
        if codec == AudioCodec.PCM:
            if bit_depth == 16:
                # int16 PCM
                audio = np.frombuffer(data, dtype=np.int16)
                audio_float = audio.astype(np.float32) / 32768.0
            elif bit_depth == 24:
                # 24-bit packed as 3 bytes per sample
                audio = self._unpack_int24(data)
                audio_float = audio.astype(np.float32) / 8388608.0
            elif bit_depth == 32:
                # int32 PCM
                audio = np.frombuffer(data, dtype=np.int32)
                audio_float = audio.astype(np.float32) / 2147483648.0
            else:
                raise ValueError(f"Unsupported bit depth: {bit_depth}")

        else:
            raise ValueError(f"Unsupported codec: {codec}")

        # Convert stereo to mono if needed
        if channels == 2:
            # Reshape to (samples, 2) and average across channels
            audio_float = np.mean(audio_float.reshape(-1, 2), axis=1)
        elif channels > 2:
            # Multi-channel: take first channel
            audio_float = audio_float[::channels]

        return audio_float.astype(np.float32)

    def _init_flac_decoder(self, audio_format: AudioFormat) -> None:
        """
        Create a new persistent pyFLAC StreamDecoder for this stream.

        Feeds the FLAC stream header (STREAMINFO + metadata blocks) to the
        decoder immediately so subsequent audio-frame process() calls can be
        decoded without requiring the decoder to resync from scratch.
        """
        if pyflac is None:
            raise ImportError(
                "pyFLAC is required for FLAC decoding but is not installed. "
                "Install it with: uv add 'pyflac>=2.2.0'"
            )
        pcm = audio_format.pcm_format
        self._flac_bit_depth = pcm.bit_depth

        _LOGGER.info(
            "Creating pyFLAC StreamDecoder (bit_depth=%d, pyflac=%s)",
            self._flac_bit_depth,
            getattr(pyflac, "__version__", "unknown"),
        )
        decoder = pyflac.StreamDecoder(
            write_callback=partial(self._flac_write_callback, self._flac_play_times_us),
        )
        self._flac_decoder = decoder
        self._flac_started_at = time.monotonic()

        # Prime the decoder with the FLAC stream header (fLaC marker +
        # STREAMINFO block) that Sendspin sends ahead of audio frames.
        codec_header = audio_format.codec_header
        if codec_header:
            if codec_header[:4] != b"fLaC":
                # Reconstruct a minimal valid FLAC stream header from the
                # raw STREAMINFO bytes supplied by the server.
                # FLAC metadata block header: 1 byte (type | last-flag) +
                # 3-byte big-endian block length.
                hdr_len = len(codec_header)
                block_hdr = bytes(
                    [
                        0x80,  # type=STREAMINFO (0), last-metadata-block flag
                        (hdr_len >> 16) & 0xFF,
                        (hdr_len >> 8) & 0xFF,
                        hdr_len & 0xFF,
                    ]
                )
                codec_header = b"fLaC" + block_hdr + codec_header
            # Header contains only metadata — no audio expected.
            try:
                decoder.process(codec_header)
                _LOGGER.debug(
                    "FLAC stream header processed OK (%d bytes)",
                    len(codec_header),
                )
            except Exception as e:  # noqa: BLE001
                _LOGGER.warning(
                    "pyFLAC: ignoring %s while processing stream header (%d bytes): %s",
                    type(e).__name__,
                    len(codec_header),
                    e,
                )

        _LOGGER.info(
            "FLAC decoder initialized: %dHz %dch %dbit (header=%s)",
            pcm.sample_rate,
            pcm.channels,
            pcm.bit_depth,
            "present" if audio_format.codec_header else "absent",
        )

    def _flac_has_given_up(self) -> bool:
        """pyFLAC's decoder ends at a damaged chunk, and takes no more."""
        decoder = self._flac_decoder
        return (
            decoder is not None
            and pyflac is not None
            and decoder.state is pyflac.DecoderState.ABORTED
        )

    def _flac_write_callback(
        self,
        play_times_us: deque[int],
        audio: NDArray[np.int16] | NDArray[np.int32],
        sample_rate: int,
        num_channels: int,
        num_samples: int,
    ) -> None:
        """
        pyFLAC write callback - called in pyFLAC's own thread, for one block.
        ``play_times_us`` is the queue of the decoder that calls.

        ``audio`` is a NumPy array of shape ``(num_samples, num_channels)``
        with dtype ``int16`` (or matching the source bit depth).  Sample
        values are scaled to the source bit depth range
        (e.g. 16-bit FLAC yields values in ``[-32768, 32767]``).

        Timing: each block takes the play time of the next chunk, as
        aiosendspin puts one block in a chunk.  When no chunk waits, the block
        is a further one of the last chunk and follows the audio before it.
        libFLAC puts in silent blocks for missing ones, so there can be more
        blocks than chunks.
        """
        if play_times_us is not self._flac_play_times_us:
            return  # LedFx has given this decoder up
        try:
            if play_times_us:
                play_time_us = play_times_us.popleft()
            else:
                play_time_us = self._flac_decoded_until_us
            self._flac_decoded_until_us = play_time_us + int(
                num_samples / sample_rate * 1_000_000
            )

            if not self._flac_fmt_logged:
                _LOGGER.info(
                    "pyFLAC first block: dtype=%s shape=%s rate=%d "
                    "channels=%d num_samples=%d",
                    audio.dtype,
                    audio.shape,
                    sample_rate,
                    num_channels,
                    num_samples,
                )
                self._flac_fmt_logged = True

            # Normalise to float32 in approximately [-1.0, 1.0].
            # pyFLAC delivers int32 with values in the range of the source
            # bit depth; divide by 2^(bit_depth-1).
            scale = float(1 << (self._flac_bit_depth - 1))

            # pyFLAC delivers shape (num_samples, num_channels) - row-per-sample.
            # Average across channels (axis=1) to downmix to mono.
            if num_channels >= 2:
                mono = np.mean(audio.astype(np.float32), axis=1) / scale
            else:
                mono = audio.flatten().astype(np.float32) / scale

            self._schedule_mono_samples(mono, play_time_us, sample_rate)

        except Exception:
            _LOGGER.exception("Error in pyFLAC write callback")

    def _finish_flac_decoder(self, reason: str) -> None:
        """Finish and discard the pyFLAC decoder if one is active.

        Calls ``finish()`` to release libFLAC resources, logs any error
        without propagating, and resets all FLAC-related bookkeeping so the
        next FLAC chunk triggers a fresh ``_init_flac_decoder()``.  finish()
        has no limit of its own, so a decoder that doesn't end is left behind.

        Safe to call when no decoder exists (returns immediately).
        """
        decoder = self._flac_decoder
        if decoder is None:
            return
        _LOGGER.info(
            "Finishing FLAC decoder (reason=%s)",
            reason,
        )

        def finish() -> None:
            try:
                decoder.finish()
                _LOGGER.debug("FLAC decoder finish() succeeded")
            except Exception as e:  # noqa: BLE001
                _LOGGER.warning("FLAC decoder finish(%s) failed: %s", reason, e)

        finishing = threading.Thread(
            target=finish, name="SendspinFlacFinish", daemon=True
        )
        finishing.start()
        finishing.join(_FLAC_END_SECONDS)
        if finishing.is_alive():
            _LOGGER.warning(
                "The FLAC decoder did not end within %.0f s (%s). LedFx goes on "
                "without it.",
                _FLAC_END_SECONDS,
                reason,
            )
        self._flac_decoder = None
        self._flac_fmt_logged = False
        # A decoder that is left behind keeps its queue, so LedFx knows its audio.
        self._flac_play_times_us = deque()

    @staticmethod
    def _unpack_int24(data: bytes) -> NDArray[np.int32]:
        """
        Unpack 24-bit little-endian signed integers.

        Args:
            data: Bytes containing packed 24-bit samples

        Returns:
            numpy array of int32 values
        """
        # Reshape to (n_samples, 3) for vectorized processing
        raw = np.frombuffer(data, dtype=np.uint8)
        raw = raw[: len(raw) - len(raw) % 3].reshape(-1, 3)
        # Combine bytes: little-endian 24-bit
        samples = (
            raw[:, 0].astype(np.int32)
            | (raw[:, 1].astype(np.int32) << 8)
            | (raw[:, 2].astype(np.int32) << 16)
        )
        # Sign-extend from 24-bit
        samples = (samples ^ 0x800000) - 0x800000
        return samples.astype(np.int32)

    def _clear_playback_buffer(self) -> int:
        """Discard queued audio and any partial chunk from the previous stream."""
        self._leftover = np.array([], dtype=np.float32)
        self._leftover_ts = 0
        with self._buffer_lock:
            discarded = len(self._chunk_buffer)
            self._chunk_buffer.clear()
        return discarded

    def _stream_start_handler(self, stream_start_msg: StreamStartMessage) -> None:
        """
        Called when stream starts.

        Args:
            stream_start_msg: StreamStartMessage from Sendspin
        """
        player = stream_start_msg.payload.player
        if player:
            _LOGGER.info(
                "Sendspin stream started: %s %dHz %dbit %dch",
                player.codec.value,
                player.sample_rate,
                player.bit_depth,
                player.channels,
            )
        else:
            # Artwork starts independently, even while the player is idle.
            return

        # Reset pyFLAC decoder on new stream (format may have changed).
        self._finish_flac_decoder("stream start")
        self._clear_playback_buffer()

        # Arm the watchdog: we now expect audio chunks to arrive.
        self._expecting_audio = True
        self._last_audio_chunk_time = time.monotonic()
        self._sendspin_paused = False
        self._sendspin_disconnected = False
        self._report_sendspin_state("sendspin_stream_started")

    def _stream_end_handler(self, roles: list[str] | None) -> None:
        """Called when the stream ends (track stopped, paused, or server idle).

        Music Assistant ends the Sendspin stream on pause/seek/stop, so
        flushing the buffer here stops the visualiser immediately rather than
        letting buffered audio drain for ~2 seconds.  A subsequent
        ``stream/start`` (on resume or next track) reloads the buffer with
        fresh audio via ``_stream_start_handler``.

        Also disarms the watchdog so an idle always-on connection does not
        repeatedly reconnect just because no audio is playing.
        """
        if roles is not None and "player" not in roles:
            return
        _LOGGER.info("Sendspin stream ended (id=%s)", id(self))
        self._expecting_audio = False
        self._last_audio_chunk_time = None
        self._sendspin_paused = True
        # Flush buffered audio so visualisation stops immediately.
        buf_len = self._clear_playback_buffer()
        if buf_len:
            _LOGGER.info(
                "Playback buffer flushed on stream end (discarded_chunks=%d, id=%s)",
                buf_len,
                id(self),
            )
        self._report_sendspin_state("sendspin_stream_ended")

    def _drop_playback_from(self, server_timestamp: int | None) -> int:
        """Discard the queued audio from this server time on, all with None."""
        client = self._client
        if server_timestamp is None or client is None:
            return self._clear_playback_buffer()
        cutoff = client.compute_play_time(server_timestamp)
        # The partial chunk is the newest audio, so it goes in any case.
        self._leftover = np.array([], dtype=np.float32)
        self._leftover_ts = 0
        with self._buffer_lock:
            kept = [queued for queued in self._chunk_buffer if queued[0] < cutoff]
            discarded = len(self._chunk_buffer) - len(kept)
            heapq.heapify(kept)
            self._chunk_buffer = kept
        return discarded

    def _stream_clear_handler(self, message: StreamClearMessage) -> None:
        """Called on stream/clear (e.g. seek). Flush the playback buffer.

        Also finishes the FLAC decoder so a subsequent audio chunk triggers
        a fresh ``_init_flac_decoder()`` with the new stream header.
        Without this the decoder can accumulate stale internal state across
        seeks/discontinuities, eventually causing decode failures.
        """
        roles = message.payload.roles
        if roles is not None and "player" not in roles:
            return
        self._finish_flac_decoder("stream clear")
        buf_len = self._drop_playback_from(message.payload.from_timestamp)
        _LOGGER.info(
            "Playback buffer cleared (stream/clear, roles=%s, discarded_chunks=%d)",
            roles,
            buf_len,
        )

    def _report_sendspin_state(self, reason: str) -> None:
        observer = self._silence_observer
        if observer is None:
            return
        if (
            self._sendspin_disconnected
            or self._sendspin_paused
            or self._sendspin_muted
            or self._sendspin_volume == 0
        ) or not self._expecting_audio:
            observer.report_source_silence(reason)
        else:
            self._report_sendspin_unknown(reason)

    def _report_sendspin_unknown(self, reason: str) -> None:
        observer = self._silence_observer
        if observer is not None:
            observer.report_source_unknown(reason)

    def _handle_sendspin_volume(self, volume: int | None) -> None:
        if volume is None:
            return
        self._sendspin_volume = volume
        self._report_sendspin_state("sendspin_volume_changed")

    def _metadata_pause_handler(
        self, server_state_payload: ServerStatePayload | None
    ) -> None:
        """Belt-and-suspenders flush when metadata reports playback_speed == 0.

        The primary pause flush happens in ``_stream_end_handler`` because
        Music Assistant ends the Sendspin stream on pause/seek/stop, which
        fires before this metadata callback arrives.

        This handler catches any implementation where the stream stays open
        during pause (e.g., future MA versions or non-MA Sendspin servers)
        but the server sends ``playback_speed = 0`` in the progress field.

        Unlike ``_stream_clear_handler`` (seek), we do **not** reset the FLAC
        decoder here because the stream will resume without a new stream_start.
        """
        if server_state_payload is None:
            return
        metadata = server_state_payload.metadata
        if not isinstance(metadata, MetadataStatePayload):
            return

        progress = metadata.progress
        if progress is None and not self._sendspin_paused:
            return

        self._sendspin_paused = progress is not None and progress.playback_speed == 0
        self._report_sendspin_state(
            "sendspin_paused" if self._sendspin_paused else "sendspin_playback_resumed"
        )
        if not self._sendspin_paused:
            return

        # playback_speed == 0 → paused: flush buffered audio immediately.
        buf_len = self._clear_playback_buffer()
        if buf_len:
            _LOGGER.info(
                "Playback paused — flushed %d buffered chunks (id=%s)",
                buf_len,
                id(self),
            )

    def _configured_sample_rate(self) -> int:
        """The sample rate LedFx asks the server for."""
        configured = self.config.get("sample_rate", self.DEFAULT_SAMPLE_RATE)
        return configured if isinstance(configured, int) else self.DEFAULT_SAMPLE_RATE

    def _sub_chunk_period(self) -> float:
        """Seconds of audio in one sub-chunk: how often LedFx hears audio."""
        return _SUB_CHUNK_SAMPLES / self._configured_sample_rate()

    def _deliver(self, chunk: NDArray[np.float32]) -> None:
        """Hand one sub-chunk to LedFx's audio callback."""
        try:
            self.callback(chunk, len(chunk), None, None)
        except Exception:
            _LOGGER.exception("Error in LedFx audio callback")

    def _audio_delivered(self, at: float) -> None:
        """Note that audio reached LedFx at time.monotonic() at."""
        self._last_delivery = at

    def _deliver_silence_if_quiet(self, now: float) -> None:
        """Hand LedFx a sub-chunk of silence if audio has reached it before
        but not for two sub-chunk periods (paused, stopped, or between
        connections). Before the first audio there is no frame to hold, and
        the silence scene keeps the volume unknown."""
        last = self._last_delivery
        if last is None or now - last < 2 * self._sub_chunk_period():
            return
        self._deliver(np.zeros(_SUB_CHUNK_SAMPLES, dtype=np.float32))

    async def _feed_silence(self) -> None:
        """While the stream is open, fill gaps in the audio with silence at
        the rate audio arrives, as a microphone in a quiet room does, so
        effects fade out instead of holding their last frame (#2249)."""
        period = self._sub_chunk_period()
        while self._active:
            self._deliver_silence_if_quiet(time.monotonic())
            await asyncio.sleep(period)

    async def _playback_scheduler(self) -> None:
        """Release buffered chunks to LedFx at their scheduled play time."""
        while self._active:
            chunk = None
            with self._buffer_lock:
                if self._chunk_buffer:
                    play_time_us = self._chunk_buffer[0][0]
                    loop = self._loop
                    if loop is None:
                        break
                    now_us = self._now_us(loop)
                    if play_time_us <= now_us:
                        _, _, chunk = heapq.heappop(self._chunk_buffer)

            if chunk is not None:
                self._deliver(chunk)
                self._audio_delivered(time.monotonic())
                # Check immediately for more ready chunks
                continue

            # Nothing ready — sleep briefly before re-checking.
            # 5 ms keeps CPU negligible while limiting scheduling jitter
            # to well within acceptable limits for LED visualisation.
            await asyncio.sleep(0.005)

    def start(self) -> None:
        """Start receiving audio from Sendspin server."""
        if self._active:
            _LOGGER.warning("Sendspin stream already active")
            return

        _LOGGER.info(
            "Starting Sendspin stream (id=%s, thread=%s)...",
            id(self),
            threading.current_thread().name,
        )
        self._active = True
        self._stop_event = None
        self._reconnect_task = None

        # Start background thread with asyncio event loop
        self._thread = threading.Thread(
            target=self._run_client, daemon=True, name="SendspinAudioThread"
        )
        self._thread.start()

    def stop(self) -> None:
        """Stop receiving audio.

        Idempotent — safe to call multiple times or when not active.
        Signals the background event loop to cancel the reconnect task
        gracefully rather than relying on force-stopping the loop.
        """
        if not self._active:
            _LOGGER.debug("stop() called but stream not active (id=%s)", id(self))
            return

        _LOGGER.info(
            "Stopping Sendspin stream (id=%s, decoder=%s, thread=%s, loop_running=%s)",
            id(self),
            "alive" if self._flac_decoder is not None else "None",
            threading.current_thread().name,
            self._loop.is_running() if self._loop else "no-loop",
        )
        self._active = False

        loop = self._loop
        if loop is None:
            return
        # Signal the stop event so sleeping coroutines wake immediately.
        if self._stop_event is not None:
            call_on_loop(loop, self._stop_event.set)
        # Cancel the reconnect task so blocked connect() / sleep() are
        # interrupted via CancelledError rather than waiting for timeout.
        for task in (self._reconnect_task, self._heartbeat_task):
            if task is not None:
                call_on_loop(loop, task.cancel)

    def close(self) -> None:
        """Clean shutdown of the stream.

        Idempotent — safe to call multiple times or after stop().
        Waits for the background thread to exit gracefully.  Only
        force-stops the event loop as a last resort, and never reuses
        client/session state after a forced shutdown.
        """
        self.stop()

        thread = self._thread
        if thread is not None and thread.is_alive():
            # Wait for the thread to exit.  The reconnect_task cancellation
            # from stop() should cause _run_client → run_until_complete to
            # finish promptly.
            thread.join(timeout=7.0)

            if thread.is_alive():
                # Thread did not finish — force-stop the loop.
                _LOGGER.warning(
                    "Sendspin thread did not exit within 7 s; "
                    "force-stopping event loop (id=%s)",
                    id(self),
                )
                if self._loop is not None:
                    call_on_loop(self._loop, self._loop.stop)
                thread.join(timeout=3.0)
                if thread.is_alive():
                    _LOGGER.error(
                        "Sendspin thread still alive after force-stop (id=%s). "
                        "Abandoning thread.",
                        id(self),
                    )

        # Clean up pyFLAC decoder once the stream thread has fully stopped.
        self._finish_flac_decoder("close")
        self._clear_playback_buffer()

        # Ensure no stale client/loop references survive.
        self._client = None
        self._loop = None
        self._heartbeat_task = None

        # Clear Now Playing state when stream is fully closed
        if self._now_playing_provider is not None:
            self._now_playing_provider.stop()

        _LOGGER.info("Sendspin stream closed (id=%s)", id(self))

    def _run_client(self) -> None:
        """Background thread running asyncio event loop with reconnect.

        Creates a dedicated event loop, runs the reconnect task, and
        ensures clean shutdown even if stop() cancels the task mid-flight.
        """
        self._loop = LedFxLoop()
        asyncio.set_event_loop(self._loop)

        try:
            # Create a stop event that stop() can signal from another thread.
            self._stop_event = self._loop.run_until_complete(self._create_stop_event())
            # Wrap _reconnect_loop in a task so stop() can cancel it.
            self._reconnect_task = self._loop.create_task(self._reconnect_loop())
            # Start heartbeat/watchdog task
            self._heartbeat_task = self._loop.create_task(
                self._heartbeat_watchdog_loop()
            )
            log_failure_of(self._heartbeat_task)
            # Silence whenever no audio arrives, for the stream's lifetime.
            self._silence_task = self._loop.create_task(self._feed_silence())
            log_failure_of(self._silence_task)
            self._loop.run_until_complete(self._reconnect_task)
        except asyncio.CancelledError:
            _LOGGER.info("Sendspin reconnect task cancelled (id=%s)", id(self))
        except Exception as e:
            if self._active:
                _LOGGER.exception(
                    "Sendspin client error (id=%s)",
                    id(self),
                )
            else:
                _LOGGER.info(
                    "Sendspin client exiting during shutdown (id=%s): %s",
                    id(self),
                    e,
                )
        finally:
            # Cancel any remaining tasks before closing the loop.
            pending = asyncio.all_tasks(self._loop)
            for task in pending:
                task.cancel()
            if pending:
                try:
                    self._loop.run_until_complete(
                        asyncio.gather(*pending, return_exceptions=True)
                    )
                except Exception:  # noqa: BLE001, S110
                    pass
            self._loop.close()
            self._reconnect_task = None
            self._heartbeat_task = None
            self._silence_task = None
            _LOGGER.debug("Sendspin event loop closed (id=%s)", id(self))

    async def _heartbeat_watchdog_loop(self) -> None:
        """Periodically check for audio chunk receipt and reconnect if stale.

        Only fires when ``_expecting_audio`` is True (set by ``_stream_start_handler``
        and cleared by ``_stream_end_handler``).  This prevents constant reconnects
        when an always-on connection is idle because music is paused or stopped.
        """
        while self._active:
            if self._expecting_audio and self._last_audio_chunk_time is not None:
                now = time.monotonic()
                since_last = now - self._last_audio_chunk_time
                if since_last > self._WATCHDOG_TIMEOUT:
                    _LOGGER.warning(
                        "Sendspin watchdog: No audio received for %.1fs (id=%s). "
                        "Triggering reconnect.",
                        since_last,
                        id(self),
                    )
                    # Disarm until the reconnected stream sends stream_start again.
                    self._expecting_audio = False
                    self._last_audio_chunk_time = None
                    self._sendspin_disconnected = True
                    self._report_sendspin_state("sendspin_audio_timeout")
                    # Cancel the reconnect task so the loop retries the connection
                    # immediately instead of sleeping through a long backoff.
                    if self._reconnect_task and not self._reconnect_task.done():
                        self._reconnect_task.cancel()
            await asyncio.sleep(self._HEARTBEAT_INTERVAL)

    async def _create_stop_event(self) -> asyncio.Event:
        """Create an asyncio.Event inside the event loop context."""
        return asyncio.Event()

    async def _reconnect_loop(self) -> None:
        """Reconnect to Sendspin server with exponential backoff and watchdog support."""
        backoff = 1.0
        max_backoff = 30.0
        attempt = 0
        loop = asyncio.get_running_loop()
        while self._active:
            attempt += 1
            self._connected_at = None
            try:
                try:
                    await self._connect_and_receive()
                finally:
                    # An attempt that gets no answer can take as long: it is
                    # one more failure.
                    if (
                        self._connected_at is not None
                        and loop.time() - self._connected_at > max_backoff
                    ):
                        backoff = 1.0
                        attempt = 1
            except asyncio.CancelledError:
                # Only exit if self._active is False (i.e., explicit stop/close)
                if not self._active:
                    _LOGGER.info(
                        "Reconnect loop cancelled (attempt=%d, active=%s)",
                        attempt,
                        self._active,
                    )
                    raise  # Propagate so _run_client sees CancelledError
                else:
                    # Watchdog or internal reconnect: just continue loop.
                    # Python 3.12: task.cancel() increments an internal counter
                    # that re-throws CancelledError into the very next await
                    # unless we call task.uncancel() to decrement it first.
                    task = asyncio.current_task()
                    if task is not None:
                        task.uncancel()
                    _LOGGER.info(
                        "Reconnect task cancelled by watchdog (attempt=%d, id=%s), restarting connect.",
                        attempt,
                        id(self),
                    )
                    await asyncio.sleep(0.5)
                    continue
            except Exception as e:  # noqa: BLE001
                if not self._active:
                    break
                still_too_old = (
                    isinstance(e, _ServerTooOldError) and self._known_too_old
                )
                wait = _TOO_OLD_RETRY_SECONDS if still_too_old else backoff
                _LOGGER.log(
                    logging.DEBUG if still_too_old else logging.WARNING,
                    "Sendspin connection lost (attempt=%d), "
                    "retrying in %.0fs (decoder=%s, "
                    "exc_type=%s): %s",
                    attempt,
                    wait,
                    "alive" if self._flac_decoder is not None else "None",
                    type(e).__name__,
                    e,
                )
                # Use stop_event.wait with timeout so stop() can wake us
                # immediately instead of waiting the full period.
                try:
                    stop_event = self._stop_event
                    if stop_event is None:
                        break
                    await asyncio.wait_for(stop_event.wait(), timeout=wait)
                    # If we get here, stop_event was set → exit
                    break
                except TimeoutError:
                    pass  # Normal: the wait is over, retry
                except asyncio.CancelledError:
                    if not self._active:
                        raise
                    task = asyncio.current_task()
                    if task is not None:
                        task.uncancel()
                    # Otherwise, treat as reconnect
                    continue
                if not still_too_old:
                    backoff = min(backoff * 2, max_backoff)

    @property
    def _known_too_old(self) -> bool:
        """The last attempts all ended as those with an old server do."""
        return self._too_old_attempts >= _ATTEMPTS_BEFORE_TOO_OLD

    def _server_seems_too_old(self) -> None:
        """Tell the user once, when it happened often enough to be sure."""
        self._too_old_attempts += 1
        if self._too_old_attempts != _ATTEMPTS_BEFORE_TOO_OLD:
            return
        _LOGGER.warning("Sendspin: %s", _SERVER_TOO_OLD)
        if self._on_problem is not None:
            self._on_problem(_SERVER_TOO_OLD)
        if self._ledfx is not None:
            self._ledfx.events.fire_event(
                AudioSourceErrorEvent(
                    error_type="sendspin_server_too_old",
                    message=str(_SERVER_TOO_OLD),
                    device_name=self._device_name,
                )
            )

    def _server_fits(self) -> None:
        """The server speaks LedFx's Sendspin version."""
        told = self._known_too_old
        self._too_old_attempts = 0
        if told and self._on_problem is not None:
            self._on_problem(None)

    async def _get_identity_and_pairing_store(
        self,
    ) -> tuple[Identity, ClientPairingStore]:
        """Return the stable client identity and pairing store for this stream."""
        if self._identity is not None and self._pairing_store is not None:
            return self._identity, self._pairing_store

        config_dir = self._ledfx.config_dir if self._ledfx is not None else None
        identity: Identity | None = None
        pairing_store: ClientPairingStore | None = None
        # A read failure must not block connecting: the reconnect loop would
        # retry it forever. Fall back to a session-only identity/pairing store.
        if config_dir:
            directory = Path(config_dir)
            try:
                identity = await asyncio.to_thread(load_or_create_identity, directory)
            except OSError as err:
                _LOGGER.warning(
                    "Sendspin identity unavailable (%s); using a temporary one", err
                )
            try:
                pairing_store = await FileClientPairingStore.open(
                    directory / "sendspin_pairings.json"
                )
            except (OSError, ValueError, TypeError, KeyError) as err:
                _LOGGER.warning(
                    "Sendspin pairing store unavailable (%s); pairings won't be saved",
                    err,
                )
        if identity is None:
            identity = Identity.generate()
        if pairing_store is None:
            pairing_store = InMemoryClientPairingStore()

        self._identity = identity
        self._pairing_store = pairing_store
        return identity, pairing_store

    async def _connect_and_receive(self) -> None:
        """Connect to Sendspin server and start receiving audio."""
        server_url = self.config.get("server_url")
        if not isinstance(server_url, str) or not server_url:
            raise ValueError("server_url must be a non-empty string")
        client_name = self.config.get("client_name", "LedFx")
        if not isinstance(client_name, str) or not client_name:
            client_name = "LedFx"
        sample_rate = self._configured_sample_rate()
        buffer_capacity = BUFFER_CAPACITY

        # Ensure stop_event exists (needed when called from _run_client
        # but also when called directly in tests).
        if self._stop_event is None:
            self._stop_event = asyncio.Event()

        identity, pairing_store = await self._get_identity_and_pairing_store()
        pairing_config = await pairing_store.get_pairing_config()
        if not pairing_config.unpaired_access_enabled:
            await pairing_store.store_pairing_config(
                replace(pairing_config, unpaired_access_enabled=True)
            )
        _LOGGER.info(
            "Connecting to Sendspin server: %s as '%s' (id=%s) %s",
            url_for_log(server_url),
            client_name,
            id(self),
            identity.peer_id,
        )

        try:
            # Build supported format list — prefer FLAC (lower bandwidth)
            # then fall back to PCM. Server picks the first mutually supported.
            # Request mono since LedFx downmixes to mono anyway.
            supported_formats: list[SupportedAudioFormat] = []
            if pyflac is not None:
                supported_formats.append(
                    SupportedAudioFormat(
                        codec=AudioCodec.FLAC,
                        channels=1,
                        sample_rate=sample_rate,
                        bit_depth=16,
                    ),
                )
            supported_formats.append(
                SupportedAudioFormat(
                    codec=AudioCodec.PCM,
                    channels=1,
                    sample_rate=sample_rate,
                    bit_depth=16,
                ),
            )

            player_support = ClientHelloPlayerSupport(
                supported_formats=supported_formats,
                buffer_capacity=buffer_capacity,
            )

            client = SendspinClient(
                identity=identity,
                client_name=client_name,
                roles=[Roles.PLAYER, Roles.METADATA, Roles.ARTWORK],
                artwork_state=ArtworkStatePayload(
                    channels=[
                        ArtworkChannel(
                            source=ArtworkSource.ALBUM,
                            format=PictureFormat.JPEG,
                            width=512,
                            height=512,
                        )
                    ]
                ),
                pairing_store=pairing_store,
                device_info=DeviceInfo(
                    product_name=PRODUCT_NAME,
                    manufacturer=MANUFACTURER,
                    software_version=PROJECT_VERSION,
                ),
                player_support=player_support,
                state_supported_commands=[PlayerCommand.VOLUME, PlayerCommand.MUTE],
            )
            self._client = client

            # Per-connection event set by the disconnect callback so the
            # keep-alive loop below exits immediately when the server drops.
            _disconnect_event = asyncio.Event()
            # A server tells the group as soon as a client connects. The client
            # closes the connection over an old server's, without passing it on.
            group_told = asyncio.Event()

            def _group_update_handler(_group: GroupUpdatePayload) -> None:
                group_told.set()
                self._server_fits()

            def _disconnect_handler() -> None:
                if self._active and self._known_too_old:
                    _LOGGER.debug("Sendspin server is still too old (id=%s)", id(self))
                elif self._active:
                    _LOGGER.warning(
                        "Sendspin server disconnected (id=%s), triggering reconnect",
                        id(self),
                    )
                else:
                    # LedFx closed the stream: the client's own disconnect
                    # tells this listener too.
                    _LOGGER.debug("Sendspin connection closed (id=%s)", id(self))
                if self._has_connected:
                    self._sendspin_disconnected = True
                    self._expecting_audio = False
                    self._report_sendspin_state("sendspin_disconnected")
                _disconnect_event.set()

            def _server_command_handler(command_payload: ServerCommandPayload) -> None:
                player_command = getattr(command_payload, "player", None)
                if player_command is None:
                    return
                if player_command.command == PlayerCommand.MUTE:
                    self._sendspin_muted = bool(player_command.mute)
                    self._report_sendspin_state(
                        "sendspin_muted" if self._sendspin_muted else "sendspin_unmuted"
                    )
                elif player_command.command == PlayerCommand.VOLUME:
                    self._handle_sendspin_volume(player_command.volume)

            # Register event handlers
            client.add_audio_chunk_listener(self._audio_chunk_handler)
            client.add_stream_start_listener(self._stream_start_handler)
            client.add_stream_end_listener(self._stream_end_handler)
            client.add_stream_clear_listener(self._stream_clear_handler)
            client.add_disconnect_listener(_disconnect_handler)
            client.add_group_update_listener(_group_update_handler)
            client.add_metadata_listener(self._metadata_pause_handler)
            client.add_server_command_listener(_server_command_handler)
            if self._now_playing_provider is not None:
                client.add_metadata_listener(self._now_playing_provider.on_metadata)
                client.add_artwork_listener(self._now_playing_provider.on_artwork)

            # Connect to server
            try:
                await client.connect(server_url)
            except HandshakeAbortedError as error:
                refused = isinstance(error, InitRejectedError)
                timed_out = isinstance(error.__cause__, TimeoutError)
                if refused or timed_out:
                    raise
                raise _ServerTooOldError(str(error)) from error
            self._connected_at = asyncio.get_running_loop().time()
            self._has_connected = True
            self._sendspin_disconnected = False
            self._report_sendspin_state("sendspin_connected")

            server_info = client.server_info
            _LOGGER.info(
                "Connected to Sendspin server %s as '%s'",
                server_info.name if server_info else server_url,
                client_name,
            )

            # Start the playback scheduler that drains the buffer at the
            # correct timestamps.
            self._scheduler_task = asyncio.ensure_future(self._playback_scheduler())

            # Keep connection alive — exit if stop() signals or the server
            # disconnects (detected via the disconnect callback above).
            while self._active:
                if _disconnect_event.is_set():
                    if not group_told.is_set():
                        raise _ServerTooOldError(
                            "disconnected before the server told its group"
                        )
                    raise ConnectionError("Sendspin server disconnected")
                if self._scheduler_task.done():
                    self._scheduler_task.result()  # raises what ended it
                try:
                    stop_event = self._stop_event
                    if stop_event is None:
                        break
                    await asyncio.wait_for(stop_event.wait(), timeout=0.1)
                    break  # stop_event set
                except TimeoutError:
                    pass

        except asyncio.CancelledError:
            _LOGGER.debug("_connect_and_receive cancelled (id=%s)", id(self))
            raise
        except _ServerTooOldError:
            self._server_seems_too_old()
            raise
        except Exception as e:
            if not self._known_too_old:
                self._too_old_attempts = 0
            _LOGGER.warning(
                "Sendspin connection attempt failed "
                "(decoder=%s, id=%s, exc_type=%s): %s",
                "alive" if self._flac_decoder is not None else "None",
                id(self),
                type(e).__name__,
                e,
            )
            raise
        finally:
            if self._scheduler_task and not self._scheduler_task.done():
                self._scheduler_task.cancel()
                try:
                    await self._scheduler_task
                except asyncio.CancelledError:
                    pass
            self._scheduler_task = None

            self._clear_playback_buffer()

            # Disarm the watchdog whenever a connection tears down so that the
            # reconnect delay (backoff sleep) is not mistaken for "no audio".
            self._expecting_audio = False
            self._last_audio_chunk_time = None

            if self._client:
                try:
                    await self._client.disconnect()
                except asyncio.CancelledError:
                    pass
                except Exception as e:
                    _LOGGER.warning(
                        "Sendspin disconnect failed during teardown: %s",
                        e,
                        exc_info=True,
                    )
            self._client = None
            if self._now_playing_provider is not None:
                self._now_playing_provider.clear()
