"""Snapcast audio stream implementation for LedFx.

Connects to a snapserver as a regular Snapcast client and feeds the received
audio to LedFx's AudioInputSource.  Audio is released to LedFx at the moment
the snapserver schedules it to be played, so visualisation stays in sync with
the speakers of the other clients in the same group.
"""

import asyncio
import collections
import logging
import platform
import socket
import statistics
import threading
from collections.abc import Callable, Coroutine
from typing import Protocol, TypedDict

import numpy as np
from numpy.typing import NDArray

from ledfx import flac
from ledfx.consts import PROJECT_VERSION
from ledfx.events import AudioSourceErrorEvent, Events
from ledfx.loop_thread import call_on_loop, log_failure_of
from ledfx.messages import Message, Told
from ledfx.name_lookup import LedFxLoop
from ledfx.snapcast import protocol
from ledfx.snapcast.config import DEFAULT_CLIENT_NAME, DEFAULT_PORT
from ledfx.snapcast.protocol import MessageType
from ledfx.trouble import ATTEMPTS_BEFORE_NOT_REACHED, SOUND_SERVER_NOT_REACHED

_LOGGER = logging.getLogger(__name__)

# Audio is delivered to LedFx in blocks of sample_rate / 60 samples so the
# FFT / beat detection runs at ~60 Hz, the same as a local input device.
_BLOCKS_PER_SECOND = 60

# The sample sizes LedFx can read, in bits. libsndfile reads no 32-bit FLAC.
_BIT_DEPTHS = {"pcm": (16, 24, 32), "flac": (16, 24)}

AudioCallback = Callable[[NDArray[np.float32], int, object | None, object | None], None]


# More than any buffer or latency that a snapserver can be set to.
_MAX_SETTING_MS = 3_600_000

# How much of a text from the server goes into a message. Codec names have up to
# 4 characters.
_MAX_CODEC_SHOWN = 20
_MAX_ERROR_SHOWN = 100


def _json_ms(value: object) -> int:
    """Milliseconds from a JSON value. Raises TypeError for null, arrays and
    objects, and ValueError for what can't be a delay."""
    if not isinstance(value, int | float | str):
        raise TypeError(f"expected a number, got {type(value).__name__}")
    number = float(value)
    if not abs(number) <= _MAX_SETTING_MS:
        raise ValueError(f"{value} ms is out of range")
    return int(number)


class SnapcastServerDict(TypedDict, total=False):
    """A dumped SnapcastServerConfig."""

    host: str
    port: int
    client_name: str


class _LedFx(Protocol):
    """LedFx state used to report errors to the frontend."""

    @property
    def events(self) -> Events: ...


class SnapcastAudioStream:
    """
    Audio stream that receives audio from a snapserver and feeds LedFx.

    Implements the same interface as WebAudioStream / SendspinAudioStream
    (start / stop / close) to work with LedFx's AudioInputSource system.

    Args:
        config: Configuration dict with host, port and client_name.
        callback: LedFx's _audio_sample_callback(data, frame_count, time_info, status)
        instance_id: Persistent LedFx installation UUID.  Used to form a
            stable client ID so the snapserver remembers this client's name,
            group, volume and latency across restarts.
        ledfx: LedFx core instance, used to report errors to the frontend.
        name: Server id, used to name this source in error reports.
        on_problem: Called from the stream's thread with why the server can't be
            heard, in a sentence for people: LedFx can't reach it, or can't read
            its format. With None once it can. The stream goes on trying, and
            hears when the server changes its format.
    """

    CONNECT_TIMEOUT = 5.0
    # Snapserver answers a time sync request every second, so a connection
    # with no traffic for this long is dead.
    READ_TIMEOUT = 10.0
    MAX_BACKOFF = 30.0
    # Time sync: a quick burst to converge, then one request per second
    TIME_SYNC_BURST = 10
    TIME_SYNC_BURST_INTERVAL = 0.1
    TIME_SYNC_INTERVAL = 1.0
    TIME_SYNC_SAMPLES = 50
    # A time reply this far from the others, twice in a row, means that one of
    # the clocks was set or stood still (the computer slept).
    MAX_CLOCK_STEP = 1.0
    # Audio joins what is left of the chunk before it when their times fit as
    # well as this. More is a gap: the server's source stalled.
    MAX_JOIN_ERROR = 0.005
    # More audio than this waiting to be played is no snapserver's buffer.
    MAX_PENDING_SECONDS = 60
    # Audio released later than this is stale and dropped
    MAX_LATE = 0.1
    # Feed silence once no audio has been due for this long, so effects
    # settle when the stream is idle or muted instead of freezing
    SILENCE_AFTER = 0.25
    DEFAULT_SAMPLE_RATE = 48000

    def __init__(
        self,
        config: SnapcastServerDict,
        callback: AudioCallback,
        instance_id: str = "",
        ledfx: _LedFx | None = None,
        name: str = "",
        on_problem: Callable[[Told | None], None] | None = None,
    ) -> None:
        self.config = config
        self._on_problem = on_problem
        self._device_name = f"SNAPCAST: {name}" if name else "SNAPCAST"
        self.callback = callback
        self._ledfx = ledfx
        self._client_id = f"ledfx-{instance_id[:8] or socket.gethostname()}"

        self._active = False
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._main_task: asyncio.Task[None] | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._not_reached = 0  # attempts to connect in a row
        self._msg_id = 0

        # Server settings (updated by ServerSettings messages)
        self._buffer_ms = 1000
        self._latency_ms = 0
        self._muted = False

        # Clock sync: server clock minus local clock, in seconds
        self._offsets: collections.deque[float] = collections.deque(
            maxlen=self.TIME_SYNC_SAMPLES
        )
        self._offset: float | None = None
        self._stepped_offset: float | None = None

        # Stream format (from CodecHeader)
        self._codec: str | None = None
        self._codec_header = b""
        self._format: protocol.PcmFormat | None = None
        self._last_chunk_ts: float | None = None

        # Decoded audio waiting to be released: (local play time, samples)
        self._pending: collections.deque[tuple[float, NDArray[np.float32]]] = (
            collections.deque()
        )
        self._leftover: NDArray[np.float32] = np.array([], dtype=np.float32)
        self._leftover_ts = 0.0

        _LOGGER.info(
            "Snapcast stream initialized for server %s:%s (id=%s)",
            config.get("host", "unknown"),
            config.get("port", DEFAULT_PORT),
            id(self),
        )

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def start(self):
        """Start receiving audio from the snapserver."""
        if self._active:
            _LOGGER.warning("Snapcast stream already active")
            return
        self._active = True
        self._thread = threading.Thread(
            target=self._run, daemon=True, name="SnapcastAudioThread"
        )
        self._thread.start()

    def stop(self):
        """Stop receiving audio. Safe to call multiple times."""
        if not self._active:
            return
        self._active = False
        loop, task = self._loop, self._main_task
        if loop is not None and task is not None:
            call_on_loop(loop, task.cancel)

    def close(self):
        """Stop and wait for the background thread to exit."""
        self.stop()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=5.0)
            if self._thread.is_alive():
                _LOGGER.error(
                    "Snapcast thread did not exit within 5 s (id=%s)", id(self)
                )
        _LOGGER.info("Snapcast stream closed (id=%s)", id(self))

    # ------------------------------------------------------------------
    # Connection handling
    # ------------------------------------------------------------------

    def _run(self):
        self._loop = LedFxLoop()
        asyncio.set_event_loop(self._loop)
        try:
            self._main_task = self._loop.create_task(self._reconnect_loop())
            # stop() may have been called before the task existed
            if not self._active:
                self._main_task.cancel()
            self._loop.run_until_complete(self._main_task)
        except asyncio.CancelledError:
            pass
        except Exception:
            _LOGGER.exception("Snapcast client error")
        finally:
            self._main_task = None
            self._loop.close()

    async def _reconnect_loop(self):
        """Stay connected. The playback runs all the while: it plays what is
        left when a connection ends, then silence, so effects settle."""
        backoff = 1.0
        playback = self._start_playback()
        try:
            while self._active:
                if playback.done():
                    playback = self._start_playback()
                started = asyncio.get_running_loop().time()
                error = await self._connect_once(playback)
                if not self._active:
                    break
                if asyncio.get_running_loop().time() - started > self.MAX_BACKOFF:
                    backoff = 1.0  # it was a good connection, not one more failure
                _LOGGER.warning("%s; reconnecting in %.0fs", error, backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, self.MAX_BACKOFF)
        finally:
            await self._cancel(playback)

    def _start_playback(self) -> asyncio.Task[None]:
        return self._start_task(self._playback_scheduler(), "playback")

    @staticmethod
    def _start_task(
        coroutine: Coroutine[object, object, None], name: str
    ) -> asyncio.Task[None]:
        """Run a loop that only ends by a failure, which is logged."""
        task = asyncio.create_task(coroutine, name=name)
        log_failure_of(task)
        return task

    @staticmethod
    async def _cancel(*tasks: asyncio.Task[None]) -> None:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _connect_once(self, playback: asyncio.Task[None]) -> str:
        """Connect and receive until the connection ends, and return why it
        did, for the log."""
        host = self.config.get("host")
        port = self.config.get("port", DEFAULT_PORT)
        server = f"snapserver {host}:{port}"
        try:
            await self._connect_and_receive(host, port, playback)
        except (TimeoutError, OSError) as exc:
            return f"Connection to {server} lost: {str(exc) or type(exc).__name__}"
        except protocol.ProtocolError as exc:
            return f"Protocol error from {server}: {exc}"
        except Exception:
            # Never let an unexpected error end the client thread: the
            # audio source would stay "active" but silent for good.
            _LOGGER.exception("Unexpected Snapcast client error with %s", server)
            return f"Connection to {server} given up"
        return f"Connection to {server} closed"

    async def _connect_and_receive(
        self, host: str | None, port: int, playback: asyncio.Task[None]
    ) -> None:
        """Returns once the stream is stopped, and raises when the connection
        ends in any other way. It ends too when the playback or the time sync
        fails, as nothing would be heard, or not in time."""
        _LOGGER.info(
            "Connecting to snapserver %s:%s as '%s' (client id %s)",
            host,
            port,
            self.config.get("client_name", DEFAULT_CLIENT_NAME),
            self._client_id,
        )
        try:
            async with asyncio.timeout(self.CONNECT_TIMEOUT):
                reader, writer = await asyncio.open_connection(host, port)
        except OSError:
            self._not_reached += 1
            if self._not_reached == ATTEMPTS_BEFORE_NOT_REACHED:
                self._tell_problem(SOUND_SERVER_NOT_REACHED(address=f"{host}:{port}"))
            raise
        if self._not_reached >= ATTEMPTS_BEFORE_NOT_REACHED:
            self._tell_problem(None)
        self._not_reached = 0
        self._writer = writer
        self._reset_stream_state()
        own_tasks: list[asyncio.Task[None]] = []
        try:
            self._send(
                MessageType.HELLO,
                protocol.encode_hello(
                    client_id=self._client_id,
                    host_name=self.config.get("client_name", DEFAULT_CLIENT_NAME),
                    version=PROJECT_VERSION,
                    os_name=platform.system(),
                    arch=platform.machine(),
                ),
            )
            receiving = asyncio.create_task(self._receive(reader))
            time_sync = self._start_task(self._time_sync_loop(), "time sync")
            own_tasks += [receiving, time_sync]
            _LOGGER.info("Connected to snapserver %s:%s", host, port)

            ended, _ = await asyncio.wait(
                (receiving, time_sync, playback), return_when=asyncio.FIRST_COMPLETED
            )
            if receiving in ended:
                receiving.result()  # raises what ended it
                return
            names = " and ".join(sorted(task.get_name() for task in ended))
            raise ConnectionAbortedError(f"LedFx's {names} failed")
        finally:
            await self._cancel(*own_tasks)
            self._writer = None
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:  # noqa: BLE001, S110
                pass

    async def _receive(self, reader: asyncio.StreamReader) -> None:
        """Handle the server's messages until the connection ends."""
        # Not asyncio.wait_for: on Python 3.11 it drops a cancellation that
        # comes as the data does, and this would go on reading.
        try:
            while self._active:
                async with asyncio.timeout(self.READ_TIMEOUT):
                    raw = await reader.readexactly(protocol.HEADER_SIZE)
                header = protocol.decode_header(raw)
                header.received = asyncio.get_running_loop().time()
                async with asyncio.timeout(self.READ_TIMEOUT):
                    payload = await reader.readexactly(header.size)
                self._handle_message(header, payload)
        except asyncio.IncompleteReadError as exc:
            raise ConnectionResetError("snapserver closed the connection") from exc

    def _send(self, msg_type: int, payload: bytes, refers_to: int = 0) -> None:
        if self._writer is None:
            return
        self._msg_id = (self._msg_id + 1) & 0xFFFF
        self._writer.write(
            protocol.encode_message(
                msg_type,
                payload,
                msg_id=self._msg_id,
                refers_to=refers_to,
                sent=asyncio.get_running_loop().time(),
            )
        )

    async def _time_sync_loop(self):
        for _ in range(self.TIME_SYNC_BURST):
            self._send(MessageType.TIME, protocol.encode_time())
            await asyncio.sleep(self.TIME_SYNC_BURST_INTERVAL)
        while True:
            self._send(MessageType.TIME, protocol.encode_time())
            await asyncio.sleep(self.TIME_SYNC_INTERVAL)

    def _reset_stream_state(self):
        self._offsets.clear()
        self._offset = None
        self._stepped_offset = None
        self._codec = None
        self._format = None
        self._last_chunk_ts = None
        self._clear_pending()

    def _clear_pending(self):
        self._pending.clear()
        self._leftover = np.array([], dtype=np.float32)

    # ------------------------------------------------------------------
    # Message handling
    # ------------------------------------------------------------------

    def _handle_message(self, header: protocol.Header, payload: bytes) -> None:
        if header.type == MessageType.WIRE_CHUNK:
            self._on_wire_chunk(*protocol.decode_wire_chunk(payload))
        elif header.type == MessageType.TIME:
            self._on_time(header, protocol.decode_time(payload))
        elif header.type == MessageType.CODEC_HEADER:
            self._on_codec_header(*protocol.decode_codec_header(payload))
        elif header.type == MessageType.SERVER_SETTINGS:
            self._on_server_settings(protocol.decode_json(payload))
        else:
            _LOGGER.debug("Ignoring snapcast message type %s", header.type)

    def _on_time(self, header: protocol.Header, latency: float) -> None:
        # latency = server receive - client send (c2s transit + offset)
        # s2c     = client receive - server send (s2c transit - offset)
        # With symmetric transit, (c2s - s2c) / 2 is the clock offset.
        s2c = header.received - header.sent
        offset = (latency - s2c) / 2
        if self._offset is not None and self._is_step(self._offset, offset):
            stepped, self._stepped_offset = self._stepped_offset, offset
            if stepped is None or self._is_step(stepped, offset):
                return  # one late reply, perhaps
            _LOGGER.info("The clock moved by %.1fs", offset - self._offset)
            self._offsets.clear()
            self._clear_pending()  # placed by the old clock
        self._stepped_offset = None
        self._offsets.append(offset)
        self._offset = statistics.median(self._offsets)

    def _is_step(self, before: float, after: float) -> bool:
        return abs(after - before) > self.MAX_CLOCK_STEP

    def _on_server_settings(self, settings: dict[str, object]) -> None:
        try:
            buffer_ms = _json_ms(settings.get("bufferMs", self._buffer_ms))
            latency_ms = _json_ms(settings.get("latency", self._latency_ms))
        except (TypeError, ValueError, OverflowError) as exc:
            reason = str(exc)[:_MAX_ERROR_SHOWN]  # it can quote the server's text
            raise protocol.ProtocolError(f"invalid server settings: {reason}") from exc
        self._buffer_ms = buffer_ms
        self._latency_ms = latency_ms
        muted = bool(settings.get("muted", False))
        if muted and not self._muted:
            self._clear_pending()
        self._muted = muted
        _LOGGER.info(
            "Snapcast server settings: buffer=%dms latency=%dms muted=%s",
            self._buffer_ms,
            self._latency_ms,
            self._muted,
        )

    def _on_codec_header(self, codec: str, header: bytes) -> None:
        self._clear_pending()
        self._codec = codec
        self._codec_header = header
        self._format = None
        self._last_chunk_ts = None
        try:
            if codec == "pcm":
                self._format = protocol.parse_wav_header(header)
            elif codec == "flac":
                if not flac.FLAC_AVAILABLE:
                    self._report_error(
                        "snapcast_codec_unavailable",
                        "The snapserver stream uses FLAC, but LedFx can't find "
                        "the libsndfile library. Install it or set the stream "
                        "codec to pcm.",
                    )
                    return
                self._format = protocol.parse_flac_header(header)
            else:
                shown = repr(codec[:_MAX_CODEC_SHOWN])  # on one line
                self._report_error(
                    "snapcast_codec_unsupported",
                    f"The snapserver stream uses the {shown} codec, which "
                    "LedFx does not support. Set the stream codec to flac or "
                    "pcm in snapserver.conf.",
                )
                return
        except protocol.ProtocolError as exc:
            self._report_error(
                "snapcast_codec_invalid",
                f"Could not read the snapserver '{codec}' stream header: {exc}",
            )
            return
        bit_depth = self._format.bit_depth
        if bit_depth not in _BIT_DEPTHS[codec]:
            self._format = None  # so its chunks are left alone
            self._report_error(
                "snapcast_codec_unsupported",
                f"The snapserver stream has {bit_depth}-bit samples in {codec}, "
                "which LedFx does not support. Set its sampleformat to 48000:16:2 "
                "or 48000:24:2 in snapserver.conf.",
            )
            return
        _LOGGER.info(
            "Snapcast stream format: %s %dHz %dbit %dch",
            codec,
            self._format.sample_rate,
            self._format.bit_depth,
            self._format.channels,
        )
        self._tell_problem(None)

    def _on_wire_chunk(self, timestamp: float, data: bytes) -> None:
        if self._format is None or self._muted:
            return

        last = self._last_chunk_ts
        self._last_chunk_ts = timestamp
        if last is not None and timestamp < last:
            # The server started its stream again: this replaces what waits.
            self._clear_pending()

        if self._codec == "pcm":
            self._schedule(self._decode_pcm(data), timestamp)
        else:
            try:
                samples = flac.decode(self._codec_header, data)
            except flac.FlacError as err:
                raise protocol.ProtocolError(str(err)) from err
            self._schedule(samples, timestamp)

    # ------------------------------------------------------------------
    # Decoding
    # ------------------------------------------------------------------

    def _decode_pcm(self, data: bytes) -> NDArray[np.float32]:
        fmt = self._format
        assert fmt is not None  # _on_wire_chunk only decodes with a format
        # Drop any trailing partial frame rather than failing the whole chunk
        # snapserver sends a 24-bit sample in the low 3 of 4 bytes
        sample_bytes = 2 if fmt.bit_depth == 16 else 4
        frame_bytes = sample_bytes * fmt.channels
        data = data[: len(data) - len(data) % frame_bytes]
        if fmt.bit_depth == 16:
            audio = np.frombuffer(data, dtype="<i2").astype(np.float32)
        elif fmt.bit_depth == 24:
            # Shifted up and down again, as the 4th byte may not hold the sign
            low = np.frombuffer(data, dtype="<i4") << 8 >> 8
            audio = low.astype(np.float32)
        else:
            audio = np.frombuffer(data, dtype="<i4").astype(np.float32)
        audio /= float(1 << (fmt.bit_depth - 1))
        return self._to_mono(audio, fmt.channels)

    @staticmethod
    def _to_mono(audio: NDArray[np.float32], channels: int) -> NDArray[np.float32]:
        if channels > 1:
            usable = len(audio) - len(audio) % channels
            audio = audio[:usable].reshape(-1, channels).mean(axis=1)
        return audio.astype(np.float32, copy=False)

    # ------------------------------------------------------------------
    # Playback scheduling
    # ------------------------------------------------------------------

    def _block_size(self):
        rate = self._format.sample_rate if self._format else None
        return max(1, (rate or self.DEFAULT_SAMPLE_RATE) // _BLOCKS_PER_SECOND)

    def _pending_seconds(self) -> float:
        return len(self._pending) / _BLOCKS_PER_SECOND

    def _play_delay(self):
        return (self._buffer_ms - self._latency_ms) / 1000

    def _schedule(self, samples: NDArray[np.float32], server_ts: float) -> None:
        """Split decoded mono audio into LedFx-sized blocks and queue each
        one for release at its local play time."""
        offset = self._offset
        if offset is None or self._format is None:
            return  # clock not synced yet; audio cannot be placed in time
        rate = self._format.sample_rate
        if self._pending_seconds() + len(samples) / rate > self.MAX_PENDING_SECONDS:
            raise protocol.ProtocolError("it sends audio faster than it is played")
        block = self._block_size()
        play_time = server_ts + self._play_delay() - offset

        leftover_end = self._leftover_ts + len(self._leftover) / rate
        fits = abs(play_time - leftover_end) <= self.MAX_JOIN_ERROR
        if len(self._leftover) and fits:
            samples = np.concatenate([self._leftover, samples])
            play_time = self._leftover_ts
        n_blocks = len(samples) // block
        for i in range(n_blocks):
            self._pending.append(
                (
                    play_time + i * block / rate,
                    samples[i * block : (i + 1) * block],
                )
            )
        self._leftover = samples[n_blocks * block :].copy()
        self._leftover_ts = play_time + n_blocks * block / rate

    async def _playback_scheduler(self):
        """Release queued audio to LedFx at its play time, and feed silence
        when nothing is playing."""
        loop = asyncio.get_running_loop()
        last_release = loop.time()
        silence_next = 0.0
        while True:
            now = loop.time()
            due = None
            while self._pending and self._pending[0][0] <= now:
                play_time, samples = self._pending.popleft()
                if now - play_time <= self.MAX_LATE:
                    due = samples
                    break
            next_time = self._pending[0][0] if self._pending else None

            if due is not None:
                self._deliver(due)
                last_release = now
                continue

            if now - last_release >= self.SILENCE_AFTER:
                # Step from the previous block and catch up on any that are
                # due, so silence keeps a steady 60 Hz even where the timer
                # is coarse (asyncio.sleep resolves to ~15.6 ms on Windows).
                if now - silence_next > self.MAX_LATE:
                    silence_next = now
                while silence_next <= now:
                    self._deliver(np.zeros(self._block_size(), dtype=np.float32))
                    silence_next += 1 / _BLOCKS_PER_SECOND

            wait = 0.005
            if next_time is not None:
                wait = min(wait, max(0.0, next_time - now))
            await asyncio.sleep(wait)

    def _deliver(self, samples: NDArray[np.float32]) -> None:
        try:
            self.callback(samples, len(samples), None, None)
        except Exception:
            _LOGGER.exception("Error in LedFx audio callback")

    def _tell_problem(self, problem: Message | None) -> None:
        if self._on_problem is not None:
            self._on_problem(problem)

    def _report_error(self, error_type: str, message: str) -> None:
        _LOGGER.warning("Snapcast: %s", message)
        if self._on_problem is not None:
            self._on_problem(message)
        if self._ledfx is not None:
            self._ledfx.events.fire_event(
                AudioSourceErrorEvent(
                    error_type=error_type,
                    message=message,
                    device_name=self._device_name,
                )
            )
