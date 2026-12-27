"""Tests for SnapcastAudioStream against an in-process fake snapserver.

The fake server's clock runs SERVER_CLOCK_OFFSET seconds ahead of the local
monotonic clock, so these tests also prove that the client's time sync maps
server timestamps back onto local time correctly.
"""

import asyncio
import bisect
import statistics
import struct
import threading
import time
from collections.abc import Callable
from contextlib import AbstractContextManager, ExitStack
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from ledfx.messages import Message, Told
from ledfx.snapcast import protocol
from ledfx.snapcast.protocol import MessageType
from ledfx.snapcast.stream import SnapcastAudioStream, SnapcastServerDict, _LedFx
from tests.test_utilities.flac_streams import BLOCK, flac_stream

RATE = 48000
SERVER_CLOCK_OFFSET = 100.0
BUFFER_MS = 300
TONE_SECONDS = 0.4
# Each half of it outlasts a busy machine's stall of most of a second
RISING_SECONDS = 2.0
CHUNK_SECONDS = 0.02


def server_now():
    return time.monotonic() + SERVER_CLOCK_OFFSET


def _blob(data: bytes) -> bytes:
    return struct.pack("<I", len(data)) + data


def tone(seconds: float = TONE_SECONDS, amplitude: float = 0.5) -> np.ndarray:
    """Stereo int16 440 Hz tone, shape (samples, 2)."""
    t = np.arange(int(seconds * RATE)) / RATE
    mono = (amplitude * np.sin(2 * np.pi * 440 * t) * 32767).astype(np.int16)
    return np.stack([mono, mono], axis=1)


def rising_level(low: float = 0.4, high: float = 0.9) -> np.ndarray:
    """RISING_SECONDS of stereo int16 audio whose level tells the position."""
    level = np.linspace(low, high, int(RISING_SECONDS * RATE), endpoint=False)
    mono = (level * 32767).astype(np.int16)
    return np.stack([mono, mono], axis=1)


def position_of(level: float, low: float = 0.4, high: float = 0.9) -> float:
    """The second of rising_level() at which it has this level."""
    return (level - low) / (high - low) * RISING_SECONDS


def wav_header(channels: int = 2, bits: int = 16, rate: int = RATE) -> bytes:
    align = channels * bits // 8
    fmt = struct.pack("<HHIIHH", 1, channels, rate, rate * align, align, bits)
    return (
        b"RIFF"
        + struct.pack("<I", 36)
        + b"WAVE"
        + b"fmt "
        + struct.pack("<I", 16)
        + fmt
        + b"data"
        + struct.pack("<I", 0)
    )


def pcm_stream(samples: np.ndarray) -> list[tuple[float, bytes]]:
    """Split interleaved int16 audio into (duration, bytes) wire chunks."""
    per_chunk = int(CHUNK_SECONDS * RATE)
    return [
        (len(block) / RATE, block.tobytes())
        for block in (
            samples[i : i + per_chunk] for i in range(0, len(samples), per_chunk)
        )
    ]


class FakeSnapserver:
    """Minimal snapserver: answers Hello and Time, then streams chunks in
    real time with server-clock timestamps."""

    def __init__(
        self,
        codec: str,
        codec_header: bytes,
        chunks: list[tuple[float, bytes]],
        muted: bool = False,
        drop_connection: bool = False,
        settings: dict[str, object] | None = None,
    ) -> None:
        self.codec = codec
        self.codec_header = codec_header
        self.chunks = chunks
        self.muted = muted
        self.drop_connection = drop_connection
        self.settings = settings
        self.hellos: list[dict[str, object]] = []
        self.first_chunk_local_time: float | None = None
        self._ready = threading.Event()
        self._handlers: set[asyncio.Task[object]] = set()

    def __enter__(self):
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        assert self._ready.wait(5)
        return self

    def __exit__(self, *exc: object) -> None:
        self._loop.call_soon_threadsafe(self._stopping.set)
        self._thread.join(5)

    def _run(self):
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._serve())
        self._loop.close()

    async def _serve(self):
        self._stopping = asyncio.Event()
        server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = server.sockets[0].getsockname()[1]
        self._ready.set()
        await self._stopping.wait()
        server.close()
        for task in self._handlers:
            task.cancel()
        await asyncio.gather(*self._handlers, return_exceptions=True)
        await server.wait_closed()

    def _send(
        self,
        writer: asyncio.StreamWriter,
        msg_type: int,
        payload: bytes,
        refers_to: int = 0,
    ) -> None:
        writer.write(
            protocol.encode_message(
                msg_type, payload, refers_to=refers_to, sent=server_now()
            )
        )

    async def _read(
        self, reader: asyncio.StreamReader
    ) -> tuple[protocol.Header, bytes]:
        header = protocol.decode_header(await reader.readexactly(protocol.HEADER_SIZE))
        header.received = server_now()
        return header, await reader.readexactly(header.size)

    async def _handle(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        task = asyncio.current_task()
        assert task is not None
        self._handlers.add(task)
        try:
            await self._converse(reader, writer)
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except (ConnectionError, asyncio.CancelledError):
                pass

    async def _converse(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        header, payload = await self._read(reader)
        assert header.type == MessageType.HELLO
        self.hellos.append(protocol.decode_json(payload))
        if self.drop_connection:
            return

        settings = self.settings or {
            "bufferMs": BUFFER_MS,
            "latency": 0,
            "muted": self.muted,
        }
        self._send(writer, MessageType.SERVER_SETTINGS, protocol.encode_json(settings))
        self._send(
            writer,
            MessageType.CODEC_HEADER,
            _blob(self.codec.encode()) + _blob(self.codec_header),
        )
        streaming = asyncio.ensure_future(self._stream_chunks(writer))
        try:
            while True:
                header, payload = await self._read(reader)
                if header.type == MessageType.TIME:
                    latency = header.received - header.sent
                    self._send(
                        writer,
                        MessageType.TIME,
                        protocol.encode_time(latency),
                        refers_to=header.id,
                    )
        finally:
            streaming.cancel()

    async def _stream_chunks(self, writer: asyncio.StreamWriter) -> None:
        # Give the client's time sync burst a moment, like a real server
        # whose stream is already running when the client joins.
        await asyncio.sleep(0.2)
        start_local = time.monotonic()
        self.first_chunk_local_time = start_local
        ts = start_local + SERVER_CLOCK_OFFSET
        elapsed = 0.0
        for duration, data in self.chunks:
            self._send(
                writer,
                MessageType.WIRE_CHUNK,
                struct.pack("<ii", *protocol.to_tv(ts)) + _blob(data),
            )
            ts += duration
            elapsed += duration
            await asyncio.sleep(max(0, start_local + elapsed - time.monotonic()))


class Recorder:
    def __init__(self) -> None:
        self.started = time.monotonic()  # just before the stream starts
        self.calls: list[tuple[float, int, float]] = []

    def __call__(
        self,
        data: np.ndarray,
        frame_count: int,
        time_info: object | None,
        status: object | None,
    ) -> None:
        assert frame_count == len(data)
        self.calls.append(
            (time.monotonic(), len(data), float(np.sqrt(np.mean(data**2))))
        )

    def loud(self):
        return [c for c in self.calls if c[2] > 0.3]


def wait_until(true: Callable[[], bool], seconds: float = 10) -> bool:
    """Whether it gets true in time, on a busy machine too."""
    end = time.monotonic() + seconds
    while not (is_true := true()) and time.monotonic() < end:
        time.sleep(0.01)
    return is_true


def run_stream(
    server: FakeSnapserver,
    seconds: float,
    ledfx: _LedFx | None = None,
    until: Callable[[Recorder], bool] | None = None,
) -> tuple[SnapcastAudioStream, Recorder]:
    """Run a stream for seconds or, with until, till that is true."""
    recorder = Recorder()
    stream = SnapcastAudioStream(
        {"host": "127.0.0.1", "port": server.port, "client_name": "Test LEDs"},
        recorder,
        instance_id="abcdef123456",
        ledfx=ledfx,
        name="test-server",
    )
    stream.start()
    try:
        if until is None:
            time.sleep(seconds)
        elif not wait_until(lambda: until(recorder), seconds):
            pytest.fail(f"What the test waits for didn't come in {seconds} s")
    finally:
        stream.close()
    return stream, recorder


def steady_stretches(calls: list[tuple[float, int, float]]) -> list[list[float]]:
    """When the blocks came, split where a busy machine held them up for longer
    than MAX_LATE. LedFx leaves out most blocks of such a gap, and sends the
    rest at once after it: a stretch starts after them."""
    stretches: list[list[float]] = []
    for at, _, _ in calls:
        if stretches and len(stretches[-1]) == 1 and at - stretches[-1][0] < 0.001:
            stretches[-1] = [at]  # caught up after the gap
        elif stretches and at - stretches[-1][-1] <= SnapcastAudioStream.MAX_LATE:
            stretches[-1].append(at)
        else:
            stretches.append([at])
    return stretches


def steady_seconds(calls: list[tuple[float, int, float]]) -> float:
    return sum(s[-1] - s[0] for s in steady_stretches(calls))


def steady_rate(calls: list[tuple[float, int, float]]) -> float:
    """Blocks per second, where nothing held them up."""
    blocks = sum(len(s) - 1 for s in steady_stretches(calls))
    return blocks / steady_seconds(calls)


class ClockWatch:
    """How far off each time reply put the stream's clock, and the offset with
    which the stream placed each chunk, by the chunk's server time. A busy
    machine can hold up a time reply, and so move the estimate for a while."""

    def __init__(self) -> None:
        self.sample_errors: list[float] = []
        self.server_times: list[float] = []
        self.offsets: list[float] = []
        self.placed_until = 0.0
        # FLAC audio is placed on the decoder's thread: this keeps a time
        # reply from changing the offset between the watch and the stream.
        self._lock = threading.Lock()

    def watch(self) -> AbstractContextManager[object]:
        on_time = SnapcastAudioStream._on_time
        place = SnapcastAudioStream._schedule

        def timed(
            stream: SnapcastAudioStream, header: protocol.Header, latency: float
        ) -> None:
            # This reply on its own: the offset as halfway between its two ways
            s2c = header.received - header.sent
            with self._lock:
                self.sample_errors.append((latency - s2c) / 2 - SERVER_CLOCK_OFFSET)
                on_time(stream, header, latency)

        def placed(
            stream: SnapcastAudioStream, samples: np.ndarray, server_ts: float
        ) -> None:
            with self._lock:
                if stream._offset is not None:
                    self.server_times.append(server_ts)
                    self.offsets.append(stream._offset)
                    self.placed_until = server_ts + len(samples) / RATE
                place(stream, samples, server_ts)

        stack = ExitStack()
        stack.enter_context(patch.object(SnapcastAudioStream, "_on_time", timed))
        stack.enter_context(patch.object(SnapcastAudioStream, "_schedule", placed))
        return stack

    def offset_at(self, server_ts: float) -> float:
        """The offset that placed the chunk holding this moment."""
        index = bisect.bisect_right(self.server_times, server_ts) - 1
        assert index >= 0, "no audio placed by then"
        return self.offsets[index]


def played_through(
    server: FakeSnapserver, clock: ClockWatch
) -> Callable[[Recorder], bool]:
    """Until the end of rising_level() was placed, and was due by the clock it
    was placed with, and was played or left out."""

    def until(recorder: Recorder) -> bool:
        start = server.first_chunk_local_time
        if start is None or not recorder.calls:
            return False
        end_ts = start + SERVER_CLOCK_OFFSET + RISING_SECONDS
        last_sample = end_ts - 0.5 / RATE
        if clock.placed_until < last_sample:
            return False
        due = end_ts + BUFFER_MS / 1000 - clock.offset_at(last_sample)
        return recorder.calls[-1][0] > due + SnapcastAudioStream.MAX_LATE

    return until


def assert_in_sync(
    server: FakeSnapserver,
    stream: SnapcastAudioStream,
    recorder: Recorder,
    clock: ClockWatch,
) -> None:
    """For a server that played rising_level()."""
    # The median of its recent time replies, each judged on its own
    recent = clock.sample_errors[-SnapcastAudioStream.TIME_SYNC_SAMPLES :]
    expected = SERVER_CLOCK_OFFSET + statistics.median(recent)
    assert stream._offset == pytest.approx(expected, abs=0.005)
    loud = recorder.loud()
    assert {c[1] for c in loud} == {RATE // 60}
    # Which block of RATE // 60 samples each is, from the level halfway in
    blocks = [round(position_of(level) * 60 - 0.5) for _, _, level in loud]
    assert blocks == sorted(set(blocks))
    positions = [block / 60 for block in blocks]
    # Released when the snapserver schedules it to play: bufferMs after it was
    # timestamped, on the clock as the stream knew it then.
    assert server.first_chunk_local_time is not None
    first_ts = server.first_chunk_local_time + SERVER_CLOCK_OFFSET
    late = []
    for (at, _, _), position in zip(loud, positions, strict=True):
        server_ts = first_ts + position
        # Its first sample's chunk, clear of rounding at a chunk's start
        offset = clock.offset_at(server_ts + 0.5 / RATE)
        due = server_ts + BUFFER_MS / 1000 - offset
        late.append(at - due)
    # A busy machine holds up some blocks, and those over MAX_LATE are left
    # out. The others are on time, at the end as at the start.
    half = RISING_SECONDS / 2
    first = [s for s, p in zip(late, positions, strict=True) if p < half]
    second = [s for s, p in zip(late, positions, strict=True) if p >= half]
    assert first, "a stall left out the whole first half"
    assert second, "a stall left out the whole second half"
    assert min(first) == pytest.approx(0, abs=0.03)
    assert min(second) == pytest.approx(0, abs=0.03)


class TestSnapcastStream:
    def test_hello_identifies_client(self):
        with FakeSnapserver("pcm", wav_header(), []) as server:
            run_stream(server, 20, until=lambda _: len(server.hellos) >= 1)
        assert server.hellos[0]["ID"] == "ledfx-abcdef12"
        assert server.hellos[0]["HostName"] == "Test LEDs"
        assert server.hellos[0]["ClientName"] == "LedFx"

    def test_pcm_audio_delivered_in_sync(self):
        chunks = pcm_stream(rising_level())
        clock = ClockWatch()
        with FakeSnapserver("pcm", wav_header(), chunks) as server, clock.watch():
            stream, recorder = run_stream(
                server, 20, until=played_through(server, clock)
            )
        assert_in_sync(server, stream, recorder, clock)

    def test_flac_audio_delivered_in_sync(self):
        header, frames = flac_stream(rising_level())
        chunks = [(BLOCK / RATE, frame) for frame in frames]
        clock = ClockWatch()
        with FakeSnapserver("flac", header, chunks) as server, clock.watch():
            stream, recorder = run_stream(
                server, 20, until=played_through(server, clock)
            )
        assert stream._format == protocol.PcmFormat(RATE, 16, 2)
        assert_in_sync(server, stream, recorder, clock)

    def test_silence_when_muted(self):
        chunks = pcm_stream(tone())
        with FakeSnapserver("pcm", wav_header(), chunks, muted=True) as server:

            def past_the_tone(recorder: Recorder) -> bool:
                """When the tone would have played, and silence came instead."""
                start = server.first_chunk_local_time
                return (
                    start is not None
                    and len(recorder.calls) > 40
                    and recorder.calls[-1][0] > start + BUFFER_MS / 1000 + TONE_SECONDS
                )

            _, recorder = run_stream(server, 20, until=past_the_tone)
        assert recorder.loud() == []
        # Silence comes 0.25 s after the stream starts, and keeps flowing, so
        # effects settle rather than freeze. The rest of the second is room for
        # a busy machine.
        first_silence = recorder.calls[0][0] - recorder.started
        assert first_silence < 1.0
        assert len(recorder.calls) > 40
        assert all(c[2] == 0 for c in recorder.calls)

    def test_silence_rate_with_coarse_timer(self):
        """Windows timers resolve asyncio.sleep to ~15.6 ms ticks; silence
        must still be delivered at ~60 blocks per second."""
        real_sleep = asyncio.sleep
        tick = 0.0156

        async def coarse_sleep(delay: float) -> None:
            ticks = max(1, -(-delay // tick)) if delay > 0 else 0
            await real_sleep(ticks * tick)

        stream_asyncio = SimpleNamespace(
            **{n: getattr(asyncio, n) for n in dir(asyncio) if n[0] != "_"}
        )
        stream_asyncio.sleep = coarse_sleep
        chunks = pcm_stream(tone())
        with (
            FakeSnapserver("pcm", wav_header(), chunks, muted=True) as server,
            patch("ledfx.snapcast.stream.asyncio", stream_asyncio),
        ):
            _, recorder = run_stream(
                server, 20, until=lambda r: steady_seconds(r.calls) >= 1.0
            )
        assert all(c[2] == 0 for c in recorder.calls)
        assert steady_rate(recorder.calls) == pytest.approx(60, abs=6)

    def test_reconnects_after_malformed_settings(self):
        bad_settings: dict[str, object] = {"bufferMs": "not a number", "latency": 0}
        with FakeSnapserver("pcm", wav_header(), [], settings=bad_settings) as server:
            run_stream(server, 20, until=lambda _: len(server.hellos) >= 2)
        assert len(server.hellos) >= 2

    def test_recovers_from_unexpected_error(self):
        """An unexpected exception must not end the client thread."""
        with (
            FakeSnapserver("pcm", wav_header(), []) as server,
            patch.object(
                SnapcastAudioStream,
                "_on_codec_header",
                side_effect=RuntimeError("boom"),
            ),
        ):
            run_stream(server, 20, until=lambda _: len(server.hellos) >= 2)
        assert len(server.hellos) >= 2

    @pytest.mark.parametrize("loop", ["_time_sync_loop", "_playback_scheduler"])
    def test_a_failed_loop_is_logged_and_the_stream_reconnects(
        self, loop: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        works = getattr(SnapcastAudioStream, loop)
        failed: list[bool] = []

        async def fails_once(self: SnapcastAudioStream) -> None:
            if not failed:
                failed.append(True)
                await asyncio.sleep(0.2)
                raise RuntimeError("boom")
            await works(self)

        chunks = pcm_stream(tone(5))
        with (
            FakeSnapserver("pcm", wav_header(), chunks) as server,
            patch.object(SnapcastAudioStream, loop, fails_once),
        ):
            # The second connection plays the tone. Blocks that a busy machine
            # holds up for too long are left out, so any 20 will do.
            _, recorder = run_stream(server, 20, until=lambda r: len(r.loud()) >= 20)

        logged = [r.getMessage() for r in caplog.records if r.exc_info]
        assert any("fails_once" in m and m.endswith("failed") for m in logged)
        assert "boom" in caplog.text
        assert len(server.hellos) == 2
        assert len(recorder.loud()) >= 20

    @pytest.mark.parametrize("turns", range(5))
    def test_receiving_can_be_cancelled_as_data_comes(self, turns: int) -> None:
        """Else a connection whose playback failed stays open, in silence."""
        stream = SnapcastAudioStream({"host": "x"}, lambda *a: None)
        stream._active = True
        settings = protocol.encode_json({"bufferMs": BUFFER_MS})

        async def cancel_as_data_comes() -> bool:
            reader = asyncio.StreamReader()
            receiving = asyncio.create_task(stream._receive(reader))
            await asyncio.sleep(0.01)
            reader.feed_data(
                protocol.encode_message(MessageType.SERVER_SETTINGS, settings)
            )
            for _ in range(turns):
                await asyncio.sleep(0)
            receiving.cancel()
            await asyncio.wait([receiving], timeout=1)
            return receiving.cancelled()

        assert asyncio.run(cancel_as_data_comes())

    def test_silence_goes_on_while_the_server_is_gone(self) -> None:
        """Between connections too, so effects fade out."""
        with FakeSnapserver("pcm", wav_header(), [], drop_connection=True) as server:
            _, recorder = run_stream(server, 20, until=lambda r: len(r.calls) >= 30)
        assert len(recorder.calls) >= 30
        assert all(c[2] == 0 for c in recorder.calls)

    @pytest.mark.parametrize(
        ("codec", "header", "bits"),
        [
            ("pcm", wav_header(bits=8), "8-bit"),
            # STREAMINFO of a 48 kHz stereo stream with 32-bit samples
            (
                "flac",
                b"fLaC\x80\x00\x00\x22"
                + b"\x00" * 10
                + ((RATE << 44) | (1 << 41) | (31 << 36)).to_bytes(8, "big")
                + b"\x00" * 16,
                "32-bit",
            ),
        ],
    )
    def test_unsupported_sample_size_reports_error_once(
        self, codec: str, header: bytes, bits: str
    ) -> None:
        """Not a protocol error, which would reconnect without end."""
        ledfx = SimpleNamespace(events=MagicMock())
        chunks = pcm_stream(tone())
        with FakeSnapserver(codec, header, chunks) as server:
            run_stream(server, 1.5, ledfx=ledfx)
        assert len(server.hellos) == 1
        ledfx.events.fire_event.assert_called_once()
        event = ledfx.events.fire_event.call_args.args[0]
        assert event.error_type == "snapcast_codec_unsupported"
        assert bits in event.message

    def test_pcm_24_bit_samples_take_4_bytes(self) -> None:
        """As a real snapserver sends them. The 4th byte says nothing."""
        stream = SnapcastAudioStream({"host": "x"}, lambda *a: None)
        stream._on_codec_header("pcm", wav_header(channels=1, bits=24))
        samples = np.array([1 << 22, -(1 << 22), 0xC00000], dtype="<i4")
        assert stream._decode_pcm(samples.tobytes()) == pytest.approx([0.5, -0.5, -0.5])

    def test_partial_frame_is_dropped(self):
        stream = SnapcastAudioStream({"host": "x"}, lambda *a: None)
        stream._on_codec_header("pcm", wav_header(channels=2))
        frames = np.array([[16384, 16384]], dtype="<i2").tobytes()
        mono = stream._decode_pcm(frames + b"\x01\x02\x03")
        assert mono == pytest.approx([0.5])

    def test_each_format_is_told(self) -> None:
        """What LedFx can't read, and that it can again."""
        told: list[Told | None] = []
        stream = SnapcastAudioStream(
            {"host": "x"}, lambda *a: None, on_problem=told.append
        )
        stream._on_codec_header("opus", b"OPUS")
        stream._on_codec_header("pcm", b"no wav")
        stream._on_codec_header("pcm", wav_header())
        assert "opus" in str(told[0])
        assert "header" in str(told[1])
        assert told[2:] == [None]

    def test_a_server_that_is_not_there_is_told_until_it_is(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(SnapcastAudioStream, "MAX_BACKOFF", 0.05)
        told: list[Told | None] = []
        with FakeSnapserver("pcm", wav_header(), []) as gone:
            port = gone.port
        config: SnapcastServerDict = {"host": "127.0.0.1", "port": port}
        stream = SnapcastAudioStream(config, lambda *a: None, on_problem=told.append)
        stream.start()
        try:
            wait_until(lambda: bool(told))
            (problem,) = told
            assert isinstance(problem, Message)
            assert problem.key == "sound_server_not_reached"
            assert problem.values == {"address": f"127.0.0.1:{port}"}
            with FakeSnapserver("pcm", wav_header(), []) as server:
                config["port"] = server.port
                assert wait_until(lambda: told[-1] is None)
                assert told.count(problem) == 1
        finally:
            stream.close()

    def test_unsupported_codec_reports_error(self):
        ledfx = SimpleNamespace(events=MagicMock())
        with FakeSnapserver("opus", b"OPUS", []) as server:
            run_stream(
                server,
                20,
                ledfx=ledfx,
                until=lambda _: ledfx.events.fire_event.called,
            )
        event = ledfx.events.fire_event.call_args.args[0]
        assert event.error_type == "snapcast_codec_unsupported"
        assert event.device_name == "SNAPCAST: test-server"
        assert "opus" in event.message

    def test_a_codec_name_is_cut_and_kept_on_one_line(self) -> None:
        ledfx = SimpleNamespace(events=MagicMock())
        with FakeSnapserver("opus\nForged" + "x" * 5000, b"OPUS", []) as server:
            run_stream(
                server,
                20,
                ledfx=ledfx,
                until=lambda _: ledfx.events.fire_event.called,
            )
        event = ledfx.events.fire_event.call_args.args[0]
        assert r" 'opus\nForgedxxxxxxxxx' " in event.message
        assert event.message.isprintable()
        assert len(event.message) < 200

    def test_a_rate_that_no_server_sends_is_refused(self) -> None:
        """At 50 Hz a block is a single sample, so each would wait on its own."""
        ledfx = SimpleNamespace(events=MagicMock())
        header = wav_header(channels=1, rate=50)
        chunk = np.zeros(100_000, dtype="<i2").tobytes()
        with FakeSnapserver("pcm", header, [(0.0, chunk)]) as server:
            stream, _ = run_stream(server, 1.5, ledfx=ledfx)
        assert not stream._pending
        assert len(server.hellos) == 1
        ledfx.events.fire_event.assert_called_once()
        event = ledfx.events.fire_event.call_args.args[0]
        assert event.error_type == "snapcast_codec_invalid"
        assert "50 Hz" in event.message

    def test_flac_without_libsndfile_reports_error(self) -> None:
        ledfx = SimpleNamespace(events=MagicMock())
        header, _ = flac_stream(tone())
        with (
            patch("ledfx.flac.FLAC_AVAILABLE", False),
            FakeSnapserver("flac", header, []) as server,
        ):
            run_stream(
                server,
                20,
                ledfx=ledfx,
                until=lambda _: ledfx.events.fire_event.called,
            )
        event = ledfx.events.fire_event.call_args.args[0]
        assert event.error_type == "snapcast_codec_unavailable"
        assert "libsndfile" in event.message

    def test_reconnects_after_disconnect(self):
        with FakeSnapserver("pcm", wav_header(), [], drop_connection=True) as server:
            run_stream(server, 20, until=lambda _: len(server.hellos) >= 2)
        assert len(server.hellos) >= 2

    def test_close_without_server(self):
        stream = SnapcastAudioStream({"host": "127.0.0.1", "port": 1}, lambda *a: None)
        stream.start()
        time.sleep(0.2)
        started = time.monotonic()
        stream.close()
        assert time.monotonic() - started < 1
        assert stream._thread is not None
        assert not stream._thread.is_alive()


class TestFlacTiming:
    """Each chunk plays at its own time, whatever came before it."""

    FRAME = BLOCK / RATE

    def feed(
        self, timestamps: list[float], chunks: list[bytes], header: bytes
    ) -> list[float]:
        """The play times of the blocks, with the clocks equal and no buffer."""
        stream = SnapcastAudioStream({"host": "x"}, lambda *a: None)
        stream._offset = 0.0
        stream._buffer_ms = 0
        stream._on_codec_header("flac", header)
        for timestamp, chunk in zip(timestamps, chunks, strict=True):
            stream._on_wire_chunk(timestamp, chunk)
        return [t for t, _ in stream._pending]

    def test_short_stalls_do_not_add_up(self) -> None:
        header, chunks = flac_stream(tone(1))
        # The source stalls 0.3 s after every tenth chunk.
        timestamps = [10 + i * self.FRAME + i // 10 * 0.3 for i in range(len(chunks))]
        times = self.feed(timestamps, chunks, header)
        for i in range(0, len(chunks), 10):
            assert min(abs(t - timestamps[i]) for t in times) < 0.001
        assert times[-1] == pytest.approx(timestamps[-1], abs=self.FRAME)

    def test_chunks_that_the_server_left_out(self) -> None:
        """It drops old ones for a client that was slow to read."""
        header, chunks = flac_stream(tone(1))
        numbered = [(10 + i * self.FRAME, data) for i, data in enumerate(chunks)]
        kept = numbered[:10] + numbered[30:]
        times = self.feed([t for t, _ in kept], [data for _, data in kept], header)
        assert min(abs(t - numbered[30][0]) for t in times) < 0.001
        assert times[-1] == pytest.approx(kept[-1][0], abs=self.FRAME)

    def test_chunks_of_one_and_of_two_frames(self) -> None:
        """As a chunk_ms that is no multiple of the frame makes them."""
        header, frames = flac_stream(tone(0.4))
        chunks: list[bytes] = []
        timestamps: list[float] = []
        at = 0
        while at < len(frames):
            size = 2 if len(chunks) % 3 == 2 else 1
            chunks.append(b"".join(frames[at : at + size]))
            timestamps.append(10 + at * self.FRAME)
            at += size
        times = self.feed(timestamps, chunks, header)
        blocks = [10 + i / 60 for i in range(len(times))]
        assert times == pytest.approx(blocks, abs=0.001)
        assert len(times) == 24

    @pytest.mark.parametrize("data", [b"", b"\x00" * 300, b"\xff\xf8"])
    def test_bad_data_is_a_protocol_error(self, data: bytes) -> None:
        header, _ = flac_stream(tone())
        with pytest.raises(protocol.ProtocolError):
            self.feed([10.0], [data], header)

    def test_a_damaged_chunk_is_a_protocol_error(self) -> None:
        header, chunks = flac_stream(tone())
        chunks[3] = chunks[3][:12] + b"\x55" * (len(chunks[3]) - 12)
        timestamps = [10 + i * self.FRAME for i in range(len(chunks))]
        with pytest.raises(protocol.ProtocolError, match="unreadable flac data"):
            self.feed(timestamps, chunks, header)

    def test_24_bit_samples(self) -> None:
        samples = tone(1).astype(np.int32) << 16
        header, chunks = flac_stream(samples, bits=24)
        timestamps = [10 + i * self.FRAME for i in range(len(chunks))]
        assert len(self.feed(timestamps, chunks, header)) == 60


def tell_offset(stream: SnapcastAudioStream, offset: float) -> None:
    """A time reply from a server whose clock is this far ahead."""
    header = protocol.Header(MessageType.TIME, 1, 1, 0.0, 0.0, 8)
    stream._on_time(header, latency=2 * offset)


async def test_a_server_that_says_nothing_is_given_up() -> None:
    stream = SnapcastAudioStream({"host": "x"}, lambda *a: None)
    stream._active = True
    stream.READ_TIMEOUT = 0.05
    receiving = asyncio.create_task(stream._receive(asyncio.StreamReader()))
    await asyncio.wait({receiving}, timeout=5)
    assert receiving.done()
    assert isinstance(receiving.exception(), TimeoutError)


async def test_audio_that_is_late_is_not_played() -> None:
    played: list[float] = []
    stream = SnapcastAudioStream({"host": "x"}, lambda data, *a: played.append(data[0]))
    now = asyncio.get_running_loop().time()
    for late, value in ((5.0, 0.5), (0.2, 0.4), (0.0, 0.3)):
        stream._pending.append((now - late, np.full(800, value, dtype=np.float32)))
    playback = asyncio.create_task(stream._playback_scheduler())
    await asyncio.sleep(0.02)
    playback.cancel()
    assert played == pytest.approx([0.3])


async def test_nothing_of_a_connection_outlives_it() -> None:
    stream = SnapcastAudioStream({"host": "127.0.0.1"}, lambda *a: None)
    stream._active = True
    stream._offset = 5.0
    stream._offsets.append(5.0)
    stream._pending.append((0.0, np.zeros(800, dtype=np.float32)))
    playback = asyncio.create_task(asyncio.sleep(60))
    with (
        FakeSnapserver("pcm", wav_header(), [], drop_connection=True) as server,
        pytest.raises(ConnectionResetError),
    ):
        await stream._connect_and_receive("127.0.0.1", server.port, playback)
    playback.cancel()
    assert stream._offset is None
    assert not stream._offsets
    assert not stream._pending


async def test_the_wait_grows_until_a_connection_lasts() -> None:
    """The third connection lasts a minute, the others end at once."""
    stream = SnapcastAudioStream({"host": "x"}, lambda *a: None)
    stream._active = True
    now = 0.0
    connections = 0
    waits: list[float] = []

    async def connect(playback: asyncio.Task[None]) -> str:
        nonlocal now, connections
        connections += 1
        now += 60 if connections == 3 else 0
        return "gone"

    async def wait(seconds: float) -> None:
        waits.append(seconds)
        stream._active = len(waits) < 9

    stream_asyncio = SimpleNamespace(
        **{n: getattr(asyncio, n) for n in dir(asyncio) if n[0] != "_"}
    )
    stream_asyncio.sleep = wait
    stream_asyncio.get_running_loop = lambda: SimpleNamespace(time=lambda: now)
    playback = asyncio.create_task(asyncio.sleep(60))
    with (
        patch.object(stream, "_connect_once", connect),
        patch.object(stream, "_start_playback", return_value=playback),
        patch("ledfx.snapcast.stream.asyncio", stream_asyncio),
    ):
        await stream._reconnect_loop()
    assert waits == [1, 2, 1, 2, 4, 8, 16, 30, 30]


async def test_a_timeout_is_named_in_the_log() -> None:
    """It has no text of its own."""
    stream = SnapcastAudioStream({"host": "x"}, lambda *a: None)
    playback = asyncio.create_task(asyncio.sleep(0))
    with patch.object(stream, "_connect_and_receive", side_effect=TimeoutError()):
        error = await stream._connect_once(playback)
    assert error == "Connection to snapserver x:1704 lost: TimeoutError"


class TestTiming:
    """Handler-level checks that don't need a network connection."""

    def make_stream(self):
        stream = SnapcastAudioStream({"host": "x"}, lambda *a: None)
        stream._on_codec_header("pcm", wav_header(channels=1))
        return stream

    def test_clock_offset_from_time_reply(self):
        stream = self.make_stream()
        # Client sent at local 10.0; server (clock +100) received at 110.01
        # and replied at 110.02; client received at local 10.03.
        header = protocol.Header(
            type=MessageType.TIME,
            id=1,
            refers_to=1,
            sent=110.02,
            received=10.03,
            size=8,
        )
        stream._on_time(header, latency=110.01 - 10.0)
        assert stream._offset == pytest.approx(100.0)

    def test_offset_uses_median(self):
        stream = self.make_stream()
        for sample in (1.0, 1.0, 50.0):
            header = protocol.Header(MessageType.TIME, 1, 1, 0.0, 0.0, 8)
            stream._on_time(header, latency=2 * sample)
        assert stream._offset == pytest.approx(1.0)

    def test_blocks_scheduled_at_play_time(self):
        stream = self.make_stream()
        stream._offset = 100.0
        stream._on_server_settings({"bufferMs": 1000, "latency": 200})
        samples = np.zeros(RATE // 60 * 3 + 10, dtype=np.float32)
        stream._schedule(samples, server_ts=150.0)
        times = [t for t, _ in stream._pending]
        # server 150.0 + (1000 - 200) ms buffer -> local 50.8
        assert times == pytest.approx([50.8, 50.8 + 1 / 60, 50.8 + 2 / 60])
        assert len(stream._leftover) == 10

    def test_a_stream_that_starts_again_drops_pending_audio(self):
        stream = self.make_stream()
        stream._offset = 0.0
        block = np.zeros(RATE // 60, dtype="<i2").tobytes()
        stream._on_wire_chunk(20.0, block)
        assert len(stream._pending) == 1
        stream._on_wire_chunk(10.0, block)
        assert [t for t, _ in stream._pending] == pytest.approx([11.0])

    def test_a_pause_keeps_the_audio_before_it(self) -> None:
        """It is still to be played, and what comes after has its own time."""
        stream = self.make_stream()
        stream._offset = 0.0
        block = np.zeros(RATE // 60 + 100, dtype="<i2").tobytes()
        for timestamp in (10.0, 10.3, 20.0):
            stream._on_wire_chunk(timestamp, block)
        times = [t for t, _ in stream._pending]
        assert times == pytest.approx([11.0, 11.3, 21.0])

    def test_one_late_reply_does_not_move_the_clock(self) -> None:
        stream = self.make_stream()
        for offset in (100.0, 130.0, 100.0, 130.0):
            tell_offset(stream, offset)
        assert stream._offset == pytest.approx(100.0)

    @pytest.mark.parametrize("moved", [130.0, 70.0])
    def test_a_clock_that_moved_is_followed_at_once(self, moved: float) -> None:
        """A computer that slept: its clock stood still."""
        stream = self.make_stream()
        for _ in range(stream.TIME_SYNC_SAMPLES):
            tell_offset(stream, 100.0)
        stream._on_wire_chunk(150.0, np.zeros(RATE, dtype="<i2").tobytes())
        for _ in range(2):
            tell_offset(stream, moved)
        assert stream._offset == pytest.approx(moved)
        assert not stream._pending  # placed by the old clock

    def test_audio_without_end_is_a_protocol_error(self) -> None:
        stream = self.make_stream()
        stream._offset = 0.0
        second = np.zeros(RATE, dtype="<i2").tobytes()
        with pytest.raises(protocol.ProtocolError, match="faster than it is played"):
            for timestamp in range(100):
                stream._on_wire_chunk(timestamp, second)
        assert len(stream._pending) <= 61 * 60

    def test_a_chunk_of_over_a_minute_is_a_protocol_error(self) -> None:
        rate = 8000
        stream = SnapcastAudioStream({"host": "x"}, lambda *a: None)
        stream._on_codec_header("pcm", wav_header(channels=1, rate=rate))
        stream._offset = 0.0
        chunk = np.zeros(61 * rate, dtype="<i2").tobytes()
        with pytest.raises(protocol.ProtocolError, match="faster than it is played"):
            stream._on_wire_chunk(10.0, chunk)
        assert not stream._pending

    def test_text_in_the_settings_is_cut_in_the_error(self) -> None:
        stream = self.make_stream()
        with pytest.raises(protocol.ProtocolError) as error:
            stream._on_server_settings({"bufferMs": "x" * 5000})
        assert len(str(error.value)) < 200

    @pytest.mark.parametrize(
        "settings",
        [
            {"bufferMs": "abc"},
            {"latency": None},
            {"bufferMs": float("inf")},
            {"bufferMs": float("nan")},
            {"latency": 10**400},
            {"bufferMs": 3_600_001},
            {"latency": -3_600_001},
        ],
    )
    def test_invalid_settings_are_a_protocol_error(
        self, settings: dict[str, object]
    ) -> None:
        stream = self.make_stream()
        with pytest.raises(protocol.ProtocolError):
            stream._on_server_settings(settings)
        assert stream._buffer_ms == 1000

    def test_a_part_of_a_block_is_cleared_too(self) -> None:
        stream = self.make_stream()
        stream._offset = 0.0
        stream._on_wire_chunk(10.0, np.ones(100, dtype="<i2").tobytes())
        stream._on_wire_chunk(9.999, np.zeros(800, dtype="<i2").tobytes())
        assert len(stream._pending) == 1
        assert not stream._pending[0][1].any()

    def test_mute_clears_pending_audio(self):
        stream = self.make_stream()
        stream._offset = 0.0
        stream._on_wire_chunk(10.0, np.zeros(RATE, dtype="<i2").tobytes())
        assert stream._pending
        stream._on_server_settings({"muted": True})
        assert not stream._pending
        stream._on_wire_chunk(11.0, np.zeros(RATE, dtype="<i2").tobytes())
        assert not stream._pending

    def test_pcm_downmix(self):
        stream = SnapcastAudioStream({"host": "x"}, lambda *a: None)
        stream._on_codec_header("pcm", wav_header(channels=2))
        frames = np.array([[16384, -16384], [16384, 16384]], dtype="<i2")
        mono = stream._decode_pcm(frames.tobytes())
        assert mono == pytest.approx([0.0, 0.5])
