"""Sendspin audio stream implementation for LedFx.

This module implements the audio stream interface expected by LedFx's AudioInputSource,
receiving audio from a Sendspin server and converting it to LedFx's expected format.
"""

import asyncio
import logging
import threading
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Protocol

import numpy as np
from aiohttp import ClientConnectorCertificateError, ClientError
from aiosendspin.client import SendspinClient
from aiosendspin.client.models import AudioFormat
from aiosendspin.models import AudioCodec
from aiosendspin.models.core import (
    GroupUpdatePayload,
    ServerStatePayload,
    StreamClearMessage,
    StreamStartMessage,
)
from aiosendspin.models.metadata import MetadataStatePayload
from aiosendspin.models.types import GoodbyeReason
from aiosendspin.noise import (
    ClientPairingStore,
    Identity,
)
from numpy.typing import NDArray
from yarl import URL

from ledfx import flac
from ledfx.events import AudioSourceErrorEvent, Events
from ledfx.loop_thread import call_on_loop, log_failure_of
from ledfx.messages import Message, Told
from ledfx.name_lookup import LedFxLoop
from ledfx.nowplaying.providers.sendspin import (
    LedFxNowPlaying,
    SendspinNowPlayingProvider,
)
from ledfx.sendspin.connection import (
    SendspinConnection,
    ServerTooOldError,
    ServerVersionCheck,
    new_client,
)
from ledfx.sendspin.identity import load_identity_and_pairings
from ledfx.sendspin.playback import (
    SUB_CHUNK_SAMPLES,
    PlaybackBuffer,
    PlaybackState,
    SourceSilenceObserver,
)
from ledfx.trouble import ATTEMPTS_BEFORE_NOT_REACHED, SOUND_SERVER_NOT_REACHED
from ledfx.utilities.security_utils import url_for_log

if TYPE_CHECKING:
    from ledfx.configuration.models import LedFxConfig

_LOGGER = logging.getLogger(__name__)

# What LedFx asks for first (new_client): the codec, bits and channels.
_PLAIN_SOUND = (AudioCodec.PCM, 16, 1)

_SERVER_TOO_OLD = Message(
    "sendspin_server_too_old",
    "This Sendspin server is too old for LedFx. Update Music Assistant to version 2.11 "
    "or newer. If it's already that new, something else is answering at the server's "
    "address.",
)
_TOO_OLD_RETRY_SECONDS = 60.0
_MAX_RETRY_SECONDS = 30.0

_WATCHDOG_INTERVAL_S = 10.0
# Without audio, before the stream connects again.
_WATCHDOG_TIMEOUT_S = 15.0

DEFAULT_SAMPLE_RATE = 48000


def _certificate_refused(error: Exception) -> Message:
    why = str(getattr(error, "verify_message", error))
    return Message(
        "sendspin_certificate_refused",
        "LedFx doesn't accept this Sendspin server's certificate: {why}. The server "
        "needs a certificate that the computer running LedFx trusts.",
        why=why.removesuffix("."),  # one of OpenSSL's reasons ends with it
    )


class _LedFxConfig(LedFxNowPlaying, Protocol):
    """What a stream needs of LedFx."""

    @property
    def config(self) -> "LedFxConfig": ...

    @property
    def config_dir(self) -> str: ...

    @property
    def events(self) -> Events: ...

    @property
    def quitting(self) -> bool: ...


async def _tell_position(
    client: SendspinClient, provider: SendspinNowPlayingProvider
) -> None:
    """Tell where the track is once the client knows the server's clock: the first
    metadata after a connect can come before that."""
    while not client.is_time_synchronized():
        await asyncio.sleep(0.1)
    provider.on_position(client.current_track_position())


class SendspinAudioStream:
    """
    Audio stream that receives Sendspin audio chunks and feeds LedFx.

    Implements the same interface as WebAudioStream to work with LedFx's
    AudioInputSource system.

    Args:
        config: Configuration dict with server_url, client_name, etc.
        callback: LedFx's _audio_sample_callback(data, frame_count, time_info, status)
        instance_id: Persistent LedFx installation UUID from top-level config.
            Only checked: the server knows LedFx by its Sendspin identity.
        name: The server's name in LedFx, for the error event.
        on_problem: Called from the stream's thread with why the server can't be
            used, in a sentence for people, and with None once it can.
    """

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
        ``silence_observer`` is told when playback is paused or disconnected,
        and when it may be audible again.
        """
        self.config = config
        self.callback = callback
        self._ledfx = ledfx
        self._server_id = name
        self._device_name = f"SENDSPIN: {name}" if name else "SENDSPIN"
        self._on_problem = on_problem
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
        self._reconnect_task: asyncio.Task[None] | None = None
        # When the server answered, on the clock of the stream's loop. None while
        # it hasn't in this attempt.
        self._connected_at: float | None = None

        self._buffer = PlaybackBuffer()
        self._state = PlaybackState(silence_observer)
        self._version = ServerVersionCheck()
        self._problem_told = False
        self._not_reached = 0  # attempts in a row
        self._unusable_told = False

        # When the scheduler last handed LedFx audio (time.monotonic()), or
        # None before the first: the silence feed fills the gaps. Stream
        # loop only.
        self._last_delivery: float | None = None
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

        self._state.audio_arrived()
        try:
            play_time_us = self._client.compute_play_time(timestamp)
            pcm = audio_format.pcm_format

            if audio_format.codec == AudioCodec.FLAC:
                mono = flac.decode(audio_format.codec_header or b"", chunk_data)
            elif (audio_format.codec, pcm.bit_depth, pcm.channels) == _PLAIN_SOUND:
                samples = np.frombuffer(chunk_data, dtype="<i2")
                mono = samples.astype(np.float32) / np.float32(32768)
            else:
                self._tell_unusable(
                    f"LedFx didn't ask for {audio_format.codec.value} "
                    f"with {pcm.bit_depth} bits and {pcm.channels} channel(s)"
                )
                return
            self._buffer.add(mono, play_time_us, pcm.sample_rate, self._client.now_us())
        except flac.FlacError as err:
            # What comes next doesn't follow the audio before.
            self._buffer.drop_leftover()
            self._tell_unusable(str(err))
        except Exception as e:
            _LOGGER.warning(
                "Error processing audio chunk (codec=%s): %s",
                getattr(audio_format, "codec", "unknown"),
                e,
                exc_info=True,
            )

    def _tell_unusable(self, why: str) -> None:
        """Once a stream, as each chunk can be so."""
        if not self._unusable_told:
            self._unusable_told = True
            _LOGGER.warning("Sendspin sent audio that LedFx can't use: %s", why)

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

        self._unusable_told = False
        self._buffer.clear()
        self._state.stream_started()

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
        # Flush buffered audio so visualisation stops immediately.
        buf_len = self._buffer.clear()
        if buf_len:
            _LOGGER.info(
                "Playback buffer flushed on stream end (discarded_chunks=%d, id=%s)",
                buf_len,
                id(self),
            )
        self._state.stream_ended()

    def _stream_clear_handler(self, message: StreamClearMessage) -> None:
        """Called on stream/clear (e.g. seek). Flush the playback buffer."""
        roles = message.payload.roles
        if roles is not None and "player" not in roles:
            return
        begin = message.payload.from_timestamp
        if begin is not None and self._client is not None:
            begin = self._client.compute_play_time(begin)
        buf_len = self._buffer.clear(begin)
        _LOGGER.info(
            "Playback buffer cleared (stream/clear, roles=%s, discarded_chunks=%d)",
            roles,
            buf_len,
        )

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
        speed = None if progress is None else progress.playback_speed
        if not self._state.progress_told(speed):
            return

        # playback_speed == 0 → paused: flush buffered audio immediately.
        buf_len = self._buffer.clear()
        if buf_len:
            _LOGGER.info(
                "Playback paused — flushed %d buffered chunks (id=%s)",
                buf_len,
                id(self),
            )

    def _disconnect_handler(self) -> None:
        if self._active and self._version.too_old:
            _LOGGER.debug("Sendspin server is still too old (id=%s)", id(self))
        elif self._active:
            _LOGGER.warning(
                "Sendspin server disconnected (id=%s), triggering reconnect", id(self)
            )
        else:
            # LedFx closed the stream: the client's own disconnect
            # tells this listener too.
            _LOGGER.debug("Sendspin connection closed (id=%s)", id(self))
        self._state.disconnected()

    def _group_update_handler(self, _group: GroupUpdatePayload) -> None:
        """Only a server that speaks LedFx's Sendspin version gets this far."""
        if self._problem_told:
            self._tell_problem(None)
        self._version.server_fits()

    def _configured_sample_rate(self) -> int:
        """The sample rate LedFx asks the server for."""
        configured = self.config.get("sample_rate")
        return configured if isinstance(configured, int) else DEFAULT_SAMPLE_RATE

    def _deliver(self, chunk: NDArray[np.float32]) -> None:
        """Hand one sub-chunk to LedFx's audio callback."""
        try:
            self.callback(chunk, len(chunk), None, None)
        except Exception:
            _LOGGER.exception("Error in LedFx audio callback")

    async def _feed_silence(self) -> None:
        """While the stream is open, fill gaps in the audio with silence at
        the rate audio arrives, as a microphone in a quiet room does, so
        effects fade out instead of holding their last frame (#2249). Before the
        first audio there is no frame to hold, and the silence scene keeps the
        volume unknown."""
        period = SUB_CHUNK_SAMPLES / self._configured_sample_rate()
        while self._active:
            last = self._last_delivery
            if last is not None and time.monotonic() - last >= 2 * period:
                self._deliver(np.zeros(SUB_CHUNK_SAMPLES, dtype=np.float32))
            await asyncio.sleep(period)

    async def _playback_scheduler(self, client: SendspinClient) -> None:
        """Release buffered chunks to LedFx at their scheduled play time."""
        while self._active:
            chunk = self._buffer.take_due(client.now_us())
            if chunk is not None:
                self._deliver(chunk)
                self._last_delivery = time.monotonic()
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
        self._reconnect_task = None

        # Start background thread with asyncio event loop
        self._thread = threading.Thread(
            target=self._run_client, daemon=True, name="Audio: Sendspin"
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

        # Interrupts a connect() and a wait between two attempts too.
        task = self._reconnect_task  # the stream's thread clears it as it ends
        if self._loop is not None and task is not None:
            call_on_loop(self._loop, task.cancel)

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
        self._loop.set_default_executor(
            ThreadPoolExecutor(thread_name_prefix="Sendspin work")
        )
        asyncio.set_event_loop(self._loop)

        try:
            # Wrap _reconnect_loop in a task so stop() can cancel it.
            self._reconnect_task = self._loop.create_task(self._reconnect_loop())
            # For the stream's lifetime, whether it is connected or not.
            background = [
                self._loop.create_task(self._watchdog()),
                self._loop.create_task(self._feed_silence()),
            ]
            for task in background:
                log_failure_of(task)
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
            _LOGGER.debug("Sendspin event loop closed (id=%s)", id(self))

    async def _watchdog(self) -> None:
        """Connect again when the server says that it plays, but no audio comes."""
        while self._active:
            since_last = self._state.seconds_without_audio()
            # Between two attempts there is no client, and nothing to end.
            if since_last > _WATCHDOG_TIMEOUT_S and self._client is not None:
                _LOGGER.warning(
                    "Sendspin watchdog: No audio received for %.1fs (id=%s). "
                    "Triggering reconnect.",
                    since_last,
                    id(self),
                )
                self._state.audio_timed_out()
                if self._reconnect_task and not self._reconnect_task.done():
                    self._reconnect_task.cancel()
            await asyncio.sleep(_WATCHDOG_INTERVAL_S)

    async def _reconnect_loop(self) -> None:
        """Reconnect to Sendspin server with exponential backoff and watchdog support."""
        backoff = 1.0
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
                        and loop.time() - self._connected_at > _MAX_RETRY_SECONDS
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
                    isinstance(e, ServerTooOldError) and self._version.too_old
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
                await asyncio.sleep(wait)
                if not still_too_old:
                    backoff = min(backoff * 2, _MAX_RETRY_SECONDS)

    def _tell_problem(self, problem: Message | None) -> None:
        self._problem_told = problem is not None
        if self._on_problem is not None:
            self._on_problem(problem)

    def _note_whether_reached(self, error: Exception, server_url: str) -> None:
        """Tell that the server can't be reached, after some attempts that ended so in
        a row. What was told of a server that answered says more, and stays."""
        if (
            self._connected_at is None
            and isinstance(error, OSError | ClientError)
            and not isinstance(error, ServerTooOldError)
        ):
            self._not_reached += 1
        else:
            self._not_reached = 0
        if self._not_reached >= ATTEMPTS_BEFORE_NOT_REACHED and not self._problem_told:
            self._tell_problem(
                SOUND_SERVER_NOT_REACHED(address=url_for_log(server_url))
            )

    def _tell_too_old(self) -> None:
        _LOGGER.warning("Sendspin: %s", _SERVER_TOO_OLD)
        self._tell_problem(_SERVER_TOO_OLD)
        if self._ledfx is not None:
            self._ledfx.events.fire_event(
                AudioSourceErrorEvent(
                    error_type="sendspin_server_too_old",
                    message=str(_SERVER_TOO_OLD),
                    device_name=self._device_name,
                )
            )

    def _goodbye_reason(self) -> GoodbyeReason:
        """After RESTART the server keeps LedFx's place in its group for 3 minutes.
        So LedFx says it unless somebody has quit LedFx, chosen another input or
        removed this server: then nobody waits for it."""
        ledfx = self._ledfx
        if ledfx is not None and (
            ledfx.quitting
            or ledfx.config.audio.audio_device_name != self._device_name
            or self._server_id not in ledfx.config.sendspin_servers
        ):
            return GoodbyeReason.SHUTDOWN
        return GoodbyeReason.RESTART

    async def _connect_and_receive(self) -> None:
        """Connect to the server and play what it sends. Raises why that ended."""
        server_url = self.config.get("server_url")
        if not isinstance(server_url, str) or not server_url:
            raise ValueError("server_url must be a non-empty string")
        client_name = self.config.get("client_name", "LedFx")
        if not isinstance(client_name, str) or not client_name:
            client_name = "LedFx"
        if self._identity_and_pairings is None:
            self._identity_and_pairings = await load_identity_and_pairings(
                self._ledfx.config_dir if self._ledfx is not None else None
            )
        identity, pairing_store = self._identity_and_pairings
        _LOGGER.info(
            "Connecting to Sendspin server: %s as '%s' (id=%s) %s",
            url_for_log(server_url),
            client_name,
            id(self),
            identity.peer_id,
        )

        sample_rate = self._configured_sample_rate()
        client = new_client(
            client_name,
            sample_rate,
            identity,
            pairing_store,
        )
        client.add_audio_chunk_listener(self._audio_chunk_handler)
        client.add_stream_start_listener(self._stream_start_handler)
        client.add_stream_end_listener(self._stream_end_handler)
        client.add_stream_clear_listener(self._stream_clear_handler)
        client.add_disconnect_listener(self._disconnect_handler)
        client.add_group_update_listener(self._group_update_handler)
        client.add_metadata_listener(self._metadata_pause_handler)
        provider = self._now_playing_provider
        if provider is not None:
            client.add_metadata_listener(
                lambda state: provider.on_metadata(
                    state, client.current_track_position()
                )
            )
            client.add_artwork_listener(provider.on_artwork)
        connection = SendspinConnection(client)
        self._client = client
        tasks: list[asyncio.Task[None]] = []
        try:
            # The log hides a key in the path of an address up to a space, and aiosendspin
            # logs what it gets. This is the same address without a space in it.
            await connection.open(str(URL(server_url)))
            self._connected_at = asyncio.get_running_loop().time()
            self._not_reached = 0
            self._state.connected()
            server_info = client.server_info
            _LOGGER.info(
                "Connected to Sendspin server %s as '%s'",
                server_info.name if server_info else url_for_log(server_url),
                client_name,
            )
            tasks = [
                asyncio.create_task(self._playback_scheduler(client)),
                asyncio.create_task(connection.wait_until_it_ends()),
            ]
            if provider is not None:
                tasks.append(asyncio.create_task(_tell_position(client, provider)))
            await asyncio.gather(*tasks)
        except asyncio.CancelledError:
            _LOGGER.debug("_connect_and_receive cancelled (id=%s)", id(self))
            raise
        except Exception as e:
            known_too_old = self._version.too_old
            self._version.attempt_failed(e)
            if self._version.too_old and not known_too_old:
                self._tell_too_old()
            if isinstance(e, ClientConnectorCertificateError):
                self._tell_problem(_certificate_refused(e.certificate_error))
            self._note_whether_reached(e, server_url)
            if not isinstance(e, ServerTooOldError):
                _LOGGER.warning(
                    "Sendspin connection attempt failed (id=%s, exc_type=%s): %s",
                    id(self),
                    type(e).__name__,
                    e,
                )
            raise
        finally:
            for task in tasks:
                task.cancel()
            await connection.close(self._goodbye_reason())
            self._client = None
            # Only now, as audio can come until it is closed. The wait for the next
            # attempt is no gap in the audio: the watchdog must not end it.
            self._buffer.clear()
            self._state.expect_no_audio()
            if self._now_playing_provider is not None:
                self._now_playing_provider.clear()
