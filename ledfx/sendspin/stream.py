"""Sendspin audio stream implementation for LedFx.

This module implements the audio stream interface expected by LedFx's AudioInputSource,
receiving audio from a Sendspin server and converting it to LedFx's expected format.
"""

import asyncio
import logging
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Protocol

import numpy as np
from aiosendspin.client import SendspinClient
from aiosendspin.client.models import AudioFormat
from aiosendspin.models import AudioCodec, PlayerCommand
from aiosendspin.models.core import (
    GroupUpdatePayload,
    ServerCommandPayload,
    ServerStatePayload,
    StreamClearMessage,
    StreamStartMessage,
)
from aiosendspin.models.metadata import MetadataStatePayload
from aiosendspin.noise import (
    ClientPairingStore,
    HandshakeAbortedError,
    Identity,
    InitRejectedError,
)
from numpy.typing import NDArray

from ledfx import flac
from ledfx.events import AudioSourceErrorEvent, Events
from ledfx.loop_thread import call_on_loop, log_failure_of
from ledfx.messages import Message, Told
from ledfx.name_lookup import LedFxLoop
from ledfx.nowplaying.providers.sendspin import (
    LedFxNowPlaying,
    SendspinNowPlayingProvider,
)
from ledfx.sendspin.connection import new_client
from ledfx.sendspin.identity import load_identity_and_pairings
from ledfx.sendspin.pcm import to_float32_mono
from ledfx.sendspin.playback import SUB_CHUNK_SAMPLES, PlaybackBuffer
from ledfx.utilities.security_utils import url_for_log

_LOGGER = logging.getLogger(__name__)

_SERVER_TOO_OLD = Message(
    "sendspin_server_too_old",
    "This Sendspin server is too old for LedFx. Update Music Assistant to version "
    "2.10.14 or newer. If it is that new already, something else answers at the "
    "server's address.",
)
# A server that is stopping can look like an old one, but not twice in a row.
_ATTEMPTS_BEFORE_TOO_OLD = 2
_TOO_OLD_RETRY_SECONDS = 60.0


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

        self._buffer = PlaybackBuffer()
        self._scheduler_task: asyncio.Task[None] | None = None

        self._damage_told = False  # once a stream, that it sent damaged audio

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
        self._identity_and_pairings: tuple[Identity, ClientPairingStore] | None = None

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
            return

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
                mono = flac.decode(audio_format.codec_header or b"", chunk_data)
            else:
                mono = to_float32_mono(chunk_data, audio_format)
            self._buffer.add(mono, play_time_us, sample_rate, self._client.now_us())
        except flac.FlacError as err:
            # What comes next doesn't follow the audio before.
            self._buffer.drop_leftover()
            if not self._damage_told:
                self._damage_told = True
                _LOGGER.warning("Sendspin sent damaged audio: %s", err)
        except Exception as e:
            _LOGGER.warning(
                "Error processing audio chunk (codec=%s): %s",
                getattr(audio_format, "codec", "unknown"),
                e,
                exc_info=True,
            )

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

        self._damage_told = False
        self._buffer.clear()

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
        buf_len = self._buffer.clear()
        if buf_len:
            _LOGGER.info(
                "Playback buffer flushed on stream end (discarded_chunks=%d, id=%s)",
                buf_len,
                id(self),
            )
        self._report_sendspin_state("sendspin_stream_ended")

    def _stream_clear_handler(self, message: StreamClearMessage) -> None:
        """Called on stream/clear (e.g. seek). Flush the playback buffer."""
        roles = message.payload.roles
        if roles is not None and "player" not in roles:
            return
        buffer, begin, client = (
            self._buffer,
            message.payload.from_timestamp,
            self._client,
        )
        if begin is None or client is None:
            buf_len = buffer.clear()
        else:
            buf_len = buffer.clear_from(client.compute_play_time(begin))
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
        buf_len = self._buffer.clear()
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
        return SUB_CHUNK_SAMPLES / self._configured_sample_rate()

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
        self._deliver(np.zeros(SUB_CHUNK_SAMPLES, dtype=np.float32))

    async def _feed_silence(self) -> None:
        """While the stream is open, fill gaps in the audio with silence at
        the rate audio arrives, as a microphone in a quiet room does, so
        effects fade out instead of holding their last frame (#2249)."""
        period = self._sub_chunk_period()
        while self._active:
            self._deliver_silence_if_quiet(time.monotonic())
            await asyncio.sleep(period)

    async def _playback_scheduler(self, client: SendspinClient) -> None:
        """Release buffered chunks to LedFx at their scheduled play time."""
        while self._active:
            chunk = self._buffer.take_due(client.now_us())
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
            "Stopping Sendspin stream (id=%s, thread=%s, loop_running=%s)",
            id(self),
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

        self._buffer.clear()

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
                    "retrying in %.0fs (exc_type=%s): %s",
                    attempt,
                    wait,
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

    async def _connect_and_receive(self) -> None:
        """Connect to Sendspin server and start receiving audio."""
        server_url = self.config.get("server_url")
        if not isinstance(server_url, str) or not server_url:
            raise ValueError("server_url must be a non-empty string")
        client_name = self.config.get("client_name", "LedFx")
        if not isinstance(client_name, str) or not client_name:
            client_name = "LedFx"
        sample_rate = self._configured_sample_rate()

        # Ensure stop_event exists (needed when called from _run_client
        # but also when called directly in tests).
        if self._stop_event is None:
            self._stop_event = asyncio.Event()

        if self._identity_and_pairings is None:
            self._identity_and_pairings = await load_identity_and_pairings(
                self._ledfx.config_dir if self._ledfx is not None else None
            )
        identity, pairing_store = self._identity_and_pairings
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
            client = new_client(client_name, sample_rate, identity, pairing_store)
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
            self._scheduler_task = asyncio.ensure_future(
                self._playback_scheduler(client)
            )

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
                "Sendspin connection attempt failed (id=%s, exc_type=%s): %s",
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

            self._buffer.clear()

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
