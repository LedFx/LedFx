"""Sample the newest frame per preview source, on the ticks of the loop."""

from __future__ import annotations

import asyncio
import logging
import math
import threading
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from enum import Enum, auto
from functools import cached_property
from typing import TYPE_CHECKING, NamedTuple, Protocol

import numpy as np
import pybase64
from numpy.typing import NDArray
from PIL import Image

from ledfx.configuration.models import LedFxConfig
from ledfx.configuration.paths import Transmission
from ledfx.events import DeviceUpdateEvent, Event, Events, VisualisationUpdateEvent
from ledfx.loop_thread import assert_loop_thread, call_on_loop
from ledfx.utils import pixels_boost, resize_pixels, shape_to_fit_len

if TYPE_CHECKING:
    from ledfx.plugin_host import VirtualLookup

_LOGGER = logging.getLogger(__name__)

_Source = tuple["PreviewKind", str]  # what it is, and its id
_Frame = tuple[NDArray[np.generic], int]  # pixels and rows, as submitted
_Size = tuple[int | None, int | None]  # the rows and max_pixels of a stream


MAX_FPS = 120  # the most frames a second of a preview
MAX_SIDE = 65535  # the most rows or columns a preview frame has


class PreviewKind(Enum):
    """What a preview shows."""

    VIRTUAL = auto()
    DEVICE = auto()  # the frames that it sent
    DRAFT = auto()  # an effect that is being made, before it is on a light
    PART = auto()  # an effect that another one runs itself: see id_of_part


def id_of_part(virtual_id: str, part: str) -> str:
    """The source_id of a part of the effect that a virtual runs."""
    return f"{virtual_id}/{part}"


@dataclass(frozen=True)
class PreviewStream:
    """The frames of a virtual, of a part of its effect or of a draft, or those a
    device sent, at one size and rate."""

    kind: PreviewKind
    source_id: str
    max_pixels: int | None  # None for as many as the light has
    fps: int  # at most: see PreviewSampler.fps_of()
    rows: int | None = None  # None for those that the source has

    @property
    def size(self) -> _Size:
        return self.rows, self.max_pixels


@dataclass(frozen=True)
class _EventStream:
    """The ``visualisation_update`` events of one source, at the size and rate
    of the visualisation_* settings."""

    kind: PreviewKind
    source_id: str


_Stream = PreviewStream | _EventStream


class PreviewClient(NamedTuple):
    """Who watches a stream: one websocket, so a page or a browser source of OBS."""

    client_id: str
    is_obs: bool


class SentPreview(NamedTuple):
    """The size of a frame of a preview that was handed to who watches."""

    stream: PreviewStream
    rows: int
    columns: int
    watchers: int
    is_event: bool  # visualisation_update of API v1: Events knows who listens
    clients: tuple[PreviewClient, ...] = ()  # those of the watchers that are known


class _Watcher(NamedTuple):
    deliver: Callable[[PreviewFrame], None]
    client: PreviewClient | None


def _clients_of(watchers: Iterable[_Watcher]) -> tuple[PreviewClient, ...]:
    return tuple(one.client for one in watchers if one.client is not None)


class PreviewFrame(NamedTuple):
    """The colors as the light gets them, row by row, a byte each for red,
    green and blue."""

    rows: int
    columns: int
    rgb: bytes


class _PreviewHost(Protocol):
    @property
    def loop(self) -> asyncio.AbstractEventLoop: ...

    @property
    def events(self) -> Events: ...

    @property
    def config(self) -> LedFxConfig: ...

    @property
    def virtuals(self) -> VirtualLookup: ...


class PreviewSampler:
    """Turn producer frames into previews: ``visualisation_update`` events, and
    the frames of each PreviewStream that is watched.

    Producers ask ``wants_virtual``, ``wants_device``, ``wants_draft`` or ``wants_part``
    before copying a frame and hand the copy to ``submit`` from any thread. Only the newest
    frame per stream is kept. One tick of the loop takes the due frames, each
    stream at its own rate, reading the preview config live. Timer handles are
    created only on the loop.

    A ``visualisation_update`` event is encoded in the tick. The frames of a
    PreviewStream can be large, so a thread makes them, one of each source at a
    time in all the sizes that are due: meanwhile newer frames replace the one
    that waits. It is one thread because more of them slow the effects down:
    they all wait for Python's lock.
    """

    def __init__(self, ledfx: _PreviewHost) -> None:
        self._ledfx = ledfx
        self._lock = threading.Lock()
        self._pending: dict[_Stream, _Frame] = {}
        self._due: dict[_Stream, float] = {}
        # Who gets the frames of each watched stream, by its source.
        self._watched: dict[_Source, dict[PreviewStream, list[_Watcher]]] = {}
        self._recorders: tuple[Callable[[SentPreview], None], ...] = ()  # loop only
        # When the next tick runs: 0 when it is asked for, None without one.
        self._next_tick: float | None = None
        self._timer: asyncio.TimerHandle | None = None  # loop only
        self._maker = ThreadPoolExecutor(1, thread_name_prefix="Preview")
        self._in_the_making: set[_Source] = set()  # loop only
        self._closed = False
        # Loop-only: (last report time, failures since) per exception class.
        self._errors: dict[str, tuple[float, int]] = {}

    def watch(
        self,
        stream: PreviewStream,
        on_frame: Callable[[PreviewFrame], None],
        client: PreviewClient | None = None,
    ) -> Callable[[], None]:
        """Call on_frame, on the loop, with the frames of stream until the
        returned function is called. A light that is deleted and made again
        is still watched. client: for whom, for a support package."""
        source = (stream.kind, stream.source_id)

        def deliver(frame: PreviewFrame) -> None:  # one of its own for each watch()
            on_frame(frame)

        watcher = _Watcher(deliver, client)
        with self._lock:
            self._watched.setdefault(source, {}).setdefault(stream, []).append(watcher)

        def stop() -> None:
            with self._lock:
                streams = self._watched.get(source, {})
                watchers = streams.get(stream, [])
                if watcher not in watchers:
                    return
                watchers.remove(watcher)
                if not watchers:
                    del streams[stream]
                    self._pending.pop(stream, None)
                    self._due.pop(stream, None)
                if not streams:
                    del self._watched[source]

        return stop

    def clients(self) -> set[PreviewClient]:
        """Who watches a stream now, also one of which there are no frames."""
        with self._lock:
            return {
                client
                for streams in self._watched.values()
                for watchers in streams.values()
                for client in _clients_of(watchers)
            }

    def record(self, on_sent: Callable[[SentPreview], None]) -> Callable[[], None]:
        """Call on_sent for each frame that is handed out, until the returned function
        is called. Loop only."""
        assert_loop_thread(self._ledfx.loop)

        def recorder(sent: SentPreview) -> None:  # one of its own for each record()
            on_sent(sent)

        self._recorders += (recorder,)

        def stop() -> None:
            self._recorders = tuple(
                one for one in self._recorders if one is not recorder
            )

        return stop

    def fps_of(self, stream: PreviewStream) -> int:
        """The most frames a second that a watcher of stream gets."""
        return min(stream.fps, self._ledfx.config.preview_max_fps)

    def wants_virtual(self, virtual_id: str) -> bool:
        """Whether a preview could want this virtual's frames."""
        return self._wants((PreviewKind.VIRTUAL, virtual_id))

    def wants_device(self, device_id: str) -> bool:
        """Whether a preview could want the frames this device sends."""
        return self._wants((PreviewKind.DEVICE, device_id))

    def wants_draft(self, draft_id: str) -> bool:
        """Whether anyone watches this draft."""
        return self._wants((PreviewKind.DRAFT, draft_id))

    def wants_part(self, virtual_id: str, part: str) -> bool:
        """Whether anyone watches this part of the effect that a virtual runs."""
        return self._wants((PreviewKind.PART, id_of_part(virtual_id, part)))

    def fps_wanted(self, kind: PreviewKind, source_id: str) -> int | None:
        """The most frames a second that any PreviewStream of this source gets,
        so that a draft is not drawn more often. None when nobody watches."""
        with self._lock:
            streams = [*self._watched.get((kind, source_id), ())]
        return max((self.fps_of(stream) for stream in streams), default=None)

    def _wants(self, source: _Source) -> bool:
        return not self._closed and (
            source in self._watched or self._wants_events(source)
        )

    def _wants_events(self, source: _Source) -> bool:
        """Whether a ``visualisation_update`` subscriber could match this source."""
        kind, source_id = source
        # The event can only name a virtual or a device.
        if kind in (PreviewKind.DRAFT, PreviewKind.PART):
            return False
        return self._ledfx.events.may_have_listeners(
            Event.VISUALISATION_UPDATE,
            {"is_device": kind is PreviewKind.DEVICE, "vis_id": source_id},
        )

    def submit(
        self,
        kind: PreviewKind,
        source_id: str,
        pixels: NDArray[np.generic],
        rows: int,
    ) -> None:
        """Keep ``pixels`` (a private copy the caller gives up) as the newest frame."""
        source = (kind, source_id)
        frame = (pixels, rows)
        wants_events = self._wants_events(source)
        with self._lock:
            if self._closed:
                return
            streams: list[_Stream] = [*self._watched.get(source, ())]
            if wants_events:
                streams.append(_EventStream(kind, source_id))
            wake = False
            for stream in streams:
                wake |= self._keep(stream, frame)
        if wake:
            call_on_loop(self._ledfx.loop, self._tick)

    def show(
        self, stream: PreviewStream, pixels: NDArray[np.generic], rows: int
    ) -> None:
        """Give a stream that was just watched what its source shows already (a
        private copy the caller gives up), as the next frame may be far off. A
        newer frame that waits stays."""
        with self._lock:
            if self._closed or stream in self._pending:
                return
            wake = self._keep(stream, (pixels, rows))
        if wake:
            call_on_loop(self._ledfx.loop, self._tick)

    def _keep(self, stream: _Stream, frame: _Frame) -> bool:
        """Let frame wait for its turn. Returns whether the caller must call for
        a tick. The caller holds the lock."""
        self._pending[stream] = frame
        if self._next_tick is not None and self._due.get(stream, 0) >= self._next_tick:
            return False
        self._next_tick = 0
        return True

    def submit_device(self, device_id: str, pixels: NDArray[np.generic]) -> None:
        """Keep a frame the device sent (a private copy the caller gives up),
        shown with the rows of the device's own virtual: 1 when it has
        none. Safe from the drawing thread, as own_virtual is."""
        self.submit(
            PreviewKind.DEVICE, device_id, pixels, self.rows_of_device(device_id)
        )

    def rows_of_device(self, device_id: str) -> int:
        own_virtual = self._ledfx.virtuals.own_virtual(device_id)
        return own_virtual.rows if own_virtual is not None else 1

    def forget(self, kind: PreviewKind, source_id: str) -> None:
        """Drop a deleted source's pending frames and schedule.

        A virtual or device can come back with its id, so its watchers stay. A
        draft never does: they go, and a frame that comes late goes nowhere."""
        source = (kind, source_id)
        with self._lock:
            for stream in (*self._watched.get(source, ()), _EventStream(*source)):
                self._pending.pop(stream, None)
                self._due.pop(stream, None)
            if kind is PreviewKind.DRAFT:
                self._watched.pop(source, None)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._pending.clear()
            self._due.clear()
        self._maker.shutdown(wait=False, cancel_futures=True)

    def _tick(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        now = self._ledfx.loop.time()
        ready: list[tuple[_Stream, _Frame]] = []
        with self._lock:
            waiting = [s for s in self._pending if not self._is_in_the_making(s)]
            for stream in waiting:
                due = self._due.get(stream, now)
                if due <= now:
                    ready.append((stream, self._pending.pop(stream)))
                    # Advance the schedule, not the arrival time, so a 62 Hz
                    # source keeps 60 Hz, and skip slots missed while idle.
                    interval = self._interval(stream)
                    self._due[stream] = now + interval - (now - due) % interval
            for stream, due in list(self._due.items()):
                if due <= now and stream not in self._pending:
                    del self._due[stream]
            # One in the making has a tick when it is made.
            self._next_tick = min(
                (self._due[stream] for stream in waiting if stream in self._pending),
                default=None,
            )
            next_tick = self._next_tick
        # Arm before encoding so a failing frame cannot stall later previews.
        if next_tick is not None:
            self._timer = self._ledfx.loop.call_at(next_tick, self._tick)
        due_streams: dict[_Source, tuple[_Frame, list[PreviewStream]]] = {}
        for stream, frame in ready:
            if isinstance(stream, _EventStream):
                self._send_event(stream, frame, now)
            else:
                # They all wait for the newest frame of the source.
                source = (stream.kind, stream.source_id)
                due_streams.setdefault(source, (frame, []))[1].append(stream)
        for source, (frame, streams) in due_streams.items():
            self._in_the_making.add(source)
            self._ledfx.loop.run_in_executor(
                self._maker, self._make, source, frame, streams
            )

    def _is_in_the_making(self, stream: _Stream) -> bool:
        source = (stream.kind, stream.source_id)
        return isinstance(stream, PreviewStream) and source in self._in_the_making

    def _interval(self, stream: _Stream) -> float:
        if isinstance(stream, PreviewStream):
            return 1 / self.fps_of(stream)
        return 1 / self._ledfx.config.visualisation_fps

    def _send_event(self, stream: _EventStream, frame: _Frame, now: float) -> None:
        source = (stream.kind, stream.source_id)
        if self._closed or not self._wants_events(source):
            return
        try:
            event = self._encode(*source, *frame)
            self._ledfx.events.fire_event(event)
            fps = self._ledfx.config.visualisation_fps
            rows, columns = event.shape
            for tell in self._recorders:
                sent = PreviewStream(*source, max_pixels=None, fps=fps)
                tell(SentPreview(sent, rows, columns, watchers=0, is_event=True))
        except Exception as error:  # noqa: BLE001 - one bad source must not starve the rest
            self._report_error(stream.source_id, error, now)

    def _make(
        self, source: _Source, frame: _Frame, streams: list[PreviewStream]
    ) -> None:
        """In the maker's thread: make the frame in each size that streams want,
        and hand them to the loop."""
        made: dict[_Size, PreviewFrame] = {}
        error: Exception | None = None
        pixels, rows_of_source = frame
        in_rows: dict[int | None, _WholeFrame] = {}
        try:
            for stream in streams:
                if stream.size in made:
                    continue
                if stream.rows not in in_rows:
                    rows = stream.rows or rows_of_source
                    in_rows[stream.rows] = _WholeFrame(pixels, rows)
                whole = in_rows[stream.rows]
                made[stream.size] = whole.to_fit(stream.max_pixels)
        except Exception as err:  # noqa: BLE001 - the loop reports it
            error = err
        if not self._closed:
            call_on_loop(self._ledfx.loop, self._send, source, made, streams, error)

    def _send(
        self,
        source: _Source,
        made: Mapping[_Size, PreviewFrame],
        streams: list[PreviewStream],
        error: Exception | None,
    ) -> None:
        """Hand the frames to who watches the streams now, and start on the next."""
        if self._closed:
            return
        self._in_the_making.discard(source)
        now = self._ledfx.loop.time()
        _, source_id = source
        if error is not None:
            self._report_error(source_id, error, now)
        with self._lock:
            watched = self._watched.get(source, {})
            deliveries = [
                (stream, tuple(watched[stream]))
                for stream in streams
                if stream.size in made and stream in watched
            ]
        for stream, watchers in deliveries:
            frame = made[stream.size]
            for watcher in watchers:
                self._deliver(watcher.deliver, frame, source_id, now)
            if self._recorders:
                size, clients = (frame.rows, frame.columns), _clients_of(watchers)
                sent = SentPreview(stream, *size, len(watchers), False, clients)
                for tell in self._recorders:
                    tell(sent)
        self._tick()

    def _deliver(
        self,
        deliver: Callable[[PreviewFrame], None],
        frame: PreviewFrame,
        source_id: str,
        now: float,
    ) -> None:
        try:
            deliver(frame)
        except Exception as error:  # noqa: BLE001 - the others still get it
            self._report_error(source_id, error, now)

    def _report_error(self, source_id: str, exc: Exception, now: float) -> None:
        """Log at most once per second per exception class, like Events listeners."""
        category = type(exc).__name__
        last_report, count = self._errors.get(category, (None, 0))
        count += 1
        if last_report is not None and now - last_report < 1.0:
            self._errors[category] = (last_report, count)
            return
        self._errors[category] = (now, 0)
        _LOGGER.error(
            "Preview for %s failed to encode (%d errors since last report)",
            source_id,
            count,
            exc_info=exc,
        )

    def _encode(
        self,
        kind: PreviewKind,
        source_id: str,
        pixels: NDArray[np.generic],
        rows: int,
    ) -> VisualisationUpdateEvent:
        config = self._ledfx.config
        pixels_len = len(pixels)
        rows = max(1, min(rows, pixels_len))
        shape = (rows, int(pixels_len / rows))

        if pixels_len > config.visualisation_maxlen:
            new_shape, pixels_len = shape_to_fit_len(
                config.visualisation_maxlen, shape, pixels_len
            )
            pixels = resize_pixels(pixels[:pixels_len], shape, new_shape)
            shape = new_shape

        if config.ui_brightness_boost != 0:
            pixels = pixels_boost(pixels, config.ui_brightness_boost, 100)

        colors = pixels.astype(np.uint8, copy=False)
        rgb = colors.tobytes()
        encoded: str | list[list[int]]
        if config.transmission_mode == Transmission.BASE64_COMPRESSED:
            encoded = pybase64.b64encode(rgb).decode("ASCII")
        else:
            encoded = colors.T.tolist()

        is_device = kind is PreviewKind.DEVICE
        return VisualisationUpdateEvent(is_device, source_id, encoded, shape, rgb)


class _WholeFrame:
    """A frame as its light gets it, to make previews of."""

    def __init__(self, pixels: NDArray[np.generic], rows: int) -> None:
        """Pixels after the last full row are left out."""
        self._rows = max(1, min(rows, len(pixels)))
        self._columns = len(pixels) // self._rows
        self._colors = (
            pixels[: self._rows * self._columns]
            .astype(np.uint8, copy=False)
            .reshape(self._rows, self._columns, 3)
        )

    @cached_property
    def _image(self) -> Image.Image:
        """One for every size: it takes a while for a big light."""
        return Image.fromarray(self._colors)

    def to_fit(self, max_pixels: int | None) -> PreviewFrame:
        """The frame with at most max_pixels pixels, in its own proportions.
        Never enlarged."""
        rows, columns = _shape_to_fit(self._rows, self._columns, max_pixels)
        if (rows, columns) == (self._rows, self._columns):
            return PreviewFrame(rows, columns, self._colors.tobytes())
        # A gap of 1.0 averages whole blocks first: up to three times as fast.
        smaller = self._image.resize(
            (columns, rows), Image.Resampling.BILINEAR, reducing_gap=1.0
        )
        return PreviewFrame(rows, columns, smaller.tobytes())


def _shape_to_fit(rows: int, columns: int, max_pixels: int | None) -> tuple[int, int]:
    """rows and columns scaled down alike, each at least 1 and at most
    MAX_SIDE, with at most max_pixels together."""
    count = rows * columns
    if max_pixels is None:
        max_pixels = count
    if count <= max_pixels and max(rows, columns) <= MAX_SIDE:
        return rows, columns
    scale = min(math.sqrt(max_pixels / count), MAX_SIDE / max(rows, columns))
    new_rows, new_columns = int(rows * scale), int(columns * scale)
    if new_rows < 1:  # a strip, or nearly one
        return 1, min(columns, max_pixels, MAX_SIDE)
    if new_columns < 1:
        return min(rows, max_pixels, MAX_SIDE), 1
    return new_rows, new_columns


class DeviceFrames(Protocol):
    """Where a virtual sends the frames a device sent for it: the device
    preview and DeviceUpdateEvent's listeners. A virtual asks wanted()
    before the device sends, so the device copies its frame only when
    someone watches, and hands that copy to publish()."""

    def wanted(self, device_id: str) -> bool:
        """Whether anything watches the frames this device sends."""
        ...

    def publish(self, device_id: str, frame: NDArray[np.float64]) -> None:
        """Give a frame the device sent (a copy, taken before the flush,
        that the caller gives up) to whatever watches it."""
        ...


class CoreDeviceFrames:
    """DeviceFrames for the core: its preview sampler and its event bus.

    publish() asks again who watches: a watcher that went away since
    wanted() gets nothing, and one that came since gets the next frame."""

    def __init__(self, sampler: PreviewSampler, events: Events) -> None:
        self._sampler = sampler
        self._events = events

    def wanted(self, device_id: str) -> bool:
        return self._sampler.wants_device(device_id) or self._events.has_listeners(
            Event.DEVICE_UPDATE
        )

    def publish(self, device_id: str, frame: NDArray[np.float64]) -> None:
        if self._sampler.wants_device(device_id):
            self._sampler.submit_device(device_id, frame)
        if self._events.has_listeners(Event.DEVICE_UPDATE):
            self._events.fire_event(DeviceUpdateEvent(device_id, frame))
