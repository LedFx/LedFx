"""Sample the newest frame per preview source and encode it on one loop tick."""

from __future__ import annotations

import asyncio
import logging
import math
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, NamedTuple, Protocol

import numpy as np
import pybase64
from numpy.typing import NDArray

from ledfx.configuration.models import LedFxConfig
from ledfx.configuration.paths import Transmission
from ledfx.events import DeviceUpdateEvent, Event, Events, VisualisationUpdateEvent
from ledfx.loop_thread import call_on_loop
from ledfx.utils import pixels_boost, resize_pixels, shape_to_fit_len

if TYPE_CHECKING:
    from ledfx.plugin_host import VirtualLookup

_LOGGER = logging.getLogger(__name__)

_Source = tuple[bool, str]  # is it a device, and its id
_Frame = tuple[NDArray[np.generic], int]  # pixels and rows, as submitted


@dataclass(frozen=True)
class PreviewStream:
    """The frames of a virtual, or those a device sent, at one size and rate."""

    is_device: bool
    source_id: str
    max_pixels: int | None  # None for as many as the light has
    fps: int


@dataclass(frozen=True)
class _EventStream:
    """The ``visualisation_update`` events of one source, at the size and rate
    of the visualisation_* settings."""

    is_device: bool
    source_id: str


_Stream = PreviewStream | _EventStream


class PreviewFrame(NamedTuple):
    """The colours as the light gets them, row by row, a byte each for red,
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

    Producers ask ``wants_virtual`` or ``wants_device`` before copying a
    frame and hand the copy to ``submit`` from any thread. Only the newest
    frame per stream is kept. The loop encodes due frames on one tick, each
    stream at its own rate, reading the preview config live. Timer handles are
    created only on the loop.
    """

    def __init__(self, ledfx: _PreviewHost) -> None:
        self._ledfx = ledfx
        self._lock = threading.Lock()
        self._pending: dict[_Stream, _Frame] = {}
        self._due: dict[_Stream, float] = {}
        # Who gets the frames of each watched stream, by its source.
        self._watched: dict[
            _Source, dict[PreviewStream, list[Callable[[PreviewFrame], None]]]
        ] = {}
        # When the next tick runs: 0 when it is asked for, None without one.
        self._next_tick: float | None = None
        self._timer: asyncio.TimerHandle | None = None  # loop only
        self._closed = False
        # Loop-only: (last report time, failures since) per exception class.
        self._errors: dict[str, tuple[float, int]] = {}

    def watch(
        self, stream: PreviewStream, on_frame: Callable[[PreviewFrame], None]
    ) -> Callable[[], None]:
        """Call on_frame, on the loop, with the frames of stream until the
        returned function is called. A light that is deleted and made again
        is still watched."""
        source = (stream.is_device, stream.source_id)

        def deliver(frame: PreviewFrame) -> None:  # one of its own for each watch()
            on_frame(frame)

        with self._lock:
            self._watched.setdefault(source, {}).setdefault(stream, []).append(deliver)

        def stop() -> None:
            with self._lock:
                streams = self._watched.get(source, {})
                watchers = streams.get(stream, [])
                if deliver not in watchers:
                    return
                watchers.remove(deliver)
                if not watchers:
                    del streams[stream]
                    self._pending.pop(stream, None)
                    self._due.pop(stream, None)
                if not streams:
                    del self._watched[source]

        return stop

    def wants_virtual(self, virtual_id: str) -> bool:
        """Whether a preview could want this virtual's frames."""
        return self._wants((False, virtual_id))

    def wants_device(self, device_id: str) -> bool:
        """Whether a preview could want the frames this device sends."""
        return self._wants((True, device_id))

    def _wants(self, source: _Source) -> bool:
        return not self._closed and (
            source in self._watched or self._wants_events(source)
        )

    def _wants_events(self, source: _Source) -> bool:
        """Whether a ``visualisation_update`` subscriber could match this source."""
        is_device, source_id = source
        return self._ledfx.events.may_have_listeners(
            Event.VISUALISATION_UPDATE, {"is_device": is_device, "vis_id": source_id}
        )

    def submit(
        self, is_device: bool, source_id: str, pixels: NDArray[np.generic], rows: int
    ) -> None:
        """Keep ``pixels`` (a private copy the caller gives up) as the newest frame."""
        source = (is_device, source_id)
        frame = (pixels, rows)
        wants_events = self._wants_events(source)
        with self._lock:
            if self._closed:
                return
            streams: list[_Stream] = [*self._watched.get(source, ())]
            if wants_events:
                streams.append(_EventStream(is_device, source_id))
            wake = False
            for stream in streams:
                self._pending[stream] = frame
                if (
                    self._next_tick is None
                    or self._due.get(stream, 0) < self._next_tick
                ):
                    self._next_tick = 0
                    wake = True
        if wake:
            call_on_loop(self._ledfx.loop, self._tick)

    def submit_device(self, device_id: str, pixels: NDArray[np.generic]) -> None:
        """Keep a frame the device sent (a private copy the caller gives up),
        shown with the rows of the device's own virtual: 1 when it has
        none. Safe from a render thread, as own_virtual is."""
        own_virtual = self._ledfx.virtuals.own_virtual(device_id)
        rows = own_virtual.rows if own_virtual is not None else 1
        self.submit(True, device_id, pixels, rows)

    def forget(self, is_device: bool, source_id: str) -> None:
        """Drop a deleted source's pending frames and schedule."""
        source = (is_device, source_id)
        with self._lock:
            for stream in (*self._watched.get(source, ()), _EventStream(*source)):
                self._pending.pop(stream, None)
                self._due.pop(stream, None)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._pending.clear()
            self._due.clear()

    def _tick(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        now = self._ledfx.loop.time()
        ready: list[tuple[_Stream, _Frame]] = []
        with self._lock:
            for stream in list(self._pending):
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
            self._next_tick = min(
                (self._due[stream] for stream in self._pending), default=None
            )
            next_tick = self._next_tick
        # Arm before encoding so a failing frame cannot stall later previews.
        if next_tick is not None:
            self._timer = self._ledfx.loop.call_at(next_tick, self._tick)
        self._send(ready, now)

    def _interval(self, stream: _Stream) -> float:
        if isinstance(stream, PreviewStream):
            return 1 / stream.fps
        return 1 / self._ledfx.config.visualisation_fps

    def _send(self, ready: list[tuple[_Stream, _Frame]], now: float) -> None:
        """Encode the due frames and hand them on. Streams that differ only in
        rate share the bytes of a frame."""
        encoded: dict[tuple[_Source, int | None], tuple[_Frame, PreviewFrame]] = {}
        for stream, frame in ready:
            source = (stream.is_device, stream.source_id)
            try:
                if isinstance(stream, _EventStream):
                    if self._closed or not self._wants_events(source):
                        continue
                    self._ledfx.events.fire_event(self._encode(*source, *frame))
                    continue
                with self._lock:
                    watchers = [*self._watched.get(source, {}).get(stream, ())]
                if self._closed or not watchers:
                    continue
                key = (source, stream.max_pixels)
                if key not in encoded or encoded[key][0] is not frame:
                    encoded[key] = (frame, _frame_to_fit(*frame, stream.max_pixels))
                for deliver in watchers:
                    self._deliver(deliver, encoded[key][1], stream.source_id, now)
            except Exception as error:  # noqa: BLE001 - one bad source must not starve the rest
                self._report_error(stream.source_id, error, now)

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
        self, is_device: bool, source_id: str, pixels: NDArray[np.generic], rows: int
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

        colours = pixels.astype(np.uint8, copy=False)
        rgb = colours.tobytes()
        encoded: str | list[list[int]]
        if config.transmission_mode == Transmission.BASE64_COMPRESSED:
            encoded = pybase64.b64encode(rgb).decode("ASCII")
        else:
            encoded = colours.T.tolist()

        return VisualisationUpdateEvent(is_device, source_id, encoded, shape, rgb)


def _frame_to_fit(
    pixels: NDArray[np.generic], rows: int, max_pixels: int | None
) -> PreviewFrame:
    """The frame with at most max_pixels pixels, in its own proportions. Never
    enlarged. Pixels after the last full row are left out."""
    rows = max(1, min(rows, len(pixels)))
    columns = len(pixels) // rows
    pixels = pixels[: rows * columns]
    if max_pixels is not None and rows * columns > max_pixels:
        shape = _shape_to_fit(rows, columns, max_pixels)
        pixels = resize_pixels(pixels, (rows, columns), shape)
        rows, columns = shape
    return PreviewFrame(rows, columns, pixels.astype(np.uint8, copy=False).tobytes())


def _shape_to_fit(rows: int, columns: int, max_pixels: int) -> tuple[int, int]:
    """rows and columns scaled down alike, each at least 1."""
    scale = math.sqrt(max_pixels / (rows * columns))
    new_rows, new_columns = int(rows * scale), int(columns * scale)
    if new_rows < 1:  # a strip, or nearly one
        return 1, max(1, min(new_columns, max_pixels))
    if new_columns < 1:
        return min(new_rows, max_pixels), 1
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
