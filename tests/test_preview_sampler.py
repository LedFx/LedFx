"""The preview sampler keeps the newest frame per source and encodes on a tick."""

import asyncio
import base64
import threading
from types import SimpleNamespace
from typing import cast

import numpy as np
import pytest

from ledfx.events import Event, Events, VisualisationUpdateEvent
from ledfx.preview import PreviewSampler
from ledfx.utils import pixels_boost, resize_pixels, shape_to_fit_len
from tests.test_utilities.fake_loop import FakeLoop


def make_sampler(**config: object) -> tuple[PreviewSampler, SimpleNamespace]:
    host = SimpleNamespace(
        loop=FakeLoop(),
        config=SimpleNamespace(
            visualisation_fps=60,
            visualisation_maxlen=81,
            ui_brightness_boost=0,
            transmission_mode="compressed",
        ),
    )
    vars(host.config).update(config)
    host.events = Events(host)
    return PreviewSampler(host), host


def listen(host: SimpleNamespace, **event_filter: object):
    received: list[VisualisationUpdateEvent] = []
    dispose = host.events.add_listener(
        received.append, Event.VISUALISATION_UPDATE, event_filter
    )
    return received, dispose


def decoded(event: VisualisationUpdateEvent) -> bytes:
    return base64.b64decode(cast(str, event.pixels))


def test_no_interest_no_copy_no_wake():
    sampler, host = make_sampler()
    listen(host, vis_id="other")

    assert not sampler.wants_virtual("strip")
    sampler.submit(False, "strip", np.zeros((10, 3)), 1)

    assert host.loop.run_ready() == 0
    assert host.loop.armed_timers == []


def test_delayed_loop_encodes_only_newest_frame():
    sampler, host = make_sampler()
    received, _ = listen(host)

    for value in range(1000):
        sampler.submit(False, "strip", np.full((10, 3), value % 256), 1)
    host.loop.run_ready()

    assert len(received) == 1
    assert decoded(received[0]) == bytes([999 % 256] * 30)


@pytest.mark.parametrize("source_fps", [30, 60, 62, 100, 120])
def test_requested_average_rate(source_fps: int):
    sampler, host = make_sampler()
    received, _ = listen(host)
    start = host.loop.time()

    for frame in range(source_fps * 2):
        host.loop.advance(start + frame / source_fps - host.loop.time())
        sampler.submit(False, "strip", np.zeros((1, 3)), 1)
        # A duplicate at the same instant must not burst.
        sampler.submit(False, "strip", np.zeros((1, 3)), 1)
        host.loop.run_ready()

    assert abs(len(received) - 2 * min(source_fps, 60)) <= 1


def test_idle_gap_does_not_replay():
    sampler, host = make_sampler()
    received, _ = listen(host)

    sampler.submit(False, "strip", np.zeros((1, 3)), 1)
    host.loop.run_ready()
    host.loop.advance(100)
    for _ in range(100):
        sampler.submit(False, "strip", np.zeros((1, 3)), 1)
    host.loop.advance(1)

    assert len(received) == 2


def test_device_and_virtual_with_same_id_keep_separate_streams():
    sampler, host = make_sampler()
    received, _ = listen(host)

    sampler.submit(True, "x", np.full((2, 3), 10), 1)
    sampler.submit(False, "x", np.full((2, 3), 20), 1)
    host.loop.run_ready()

    streams = {(event.is_device, event.vis_id): decoded(event) for event in received}
    assert streams == {(True, "x"): bytes([10] * 6), (False, "x"): bytes([20] * 6)}


@pytest.mark.parametrize("is_device", [True, False])
@pytest.mark.parametrize("dtype", [np.float64, np.uint8])
def test_rows_and_strided_rgb_bytes(is_device: bool, dtype: type):
    sampler, host = make_sampler()
    received, _ = listen(host)
    strided = np.arange(36, dtype=dtype).reshape(12, 3)[::2]
    original = strided.copy()

    sampler.submit(is_device, "strip", strided, 1)
    sampler.submit(is_device, "matrix", np.zeros((64, 3), dtype=dtype), 8)
    host.loop.run_ready()

    by_id = {event.vis_id: event for event in received}
    assert by_id["strip"].shape == (1, 6)
    assert decoded(by_id["strip"]) == bytes(strided.astype(np.uint8).flatten())
    np.testing.assert_array_equal(strided, original)
    assert by_id["matrix"].shape == (8, 8)


def test_geometry_and_boost_match_main_math():
    sampler, host = make_sampler(ui_brightness_boost=0.5)
    received, _ = listen(host)
    pixels = np.random.default_rng(1).uniform(0, 255, (500, 3))
    shape, length = shape_to_fit_len(81, (1, 500), 500)
    expected = pixels_boost(resize_pixels(pixels[:length], (1, 500), shape), 0.5, 100)

    sampler.submit(False, "strip", pixels, 1)
    host.loop.run_ready()
    # Config is read when encoding, so a changed mode applies to the next frame.
    host.config.transmission_mode = "uncompressed"
    host.loop.advance(1)
    sampler.submit(False, "strip", pixels, 1)
    host.loop.run_ready()

    assert [event.shape for event in received] == [(1, 81), (1, 81)]
    assert decoded(received[0]) == expected.astype(np.uint8).tobytes()
    assert received[1].pixels == expected.astype(np.uint8).T.tolist()


@pytest.mark.parametrize(
    ("rows", "count", "maxlen", "shape"),
    [
        (200, 100, 81, (64, 1)),  # more rows than pixels, and too large
        (200, 50, 81, (50, 1)),  # more rows than pixels
        (9, 10, 5, (6, 1)),  # less than one pixel wide once it is made smaller
        (2, 60, 5, (1, 8)),  # less than one pixel high
    ],
)
def test_a_light_of_an_odd_shape_is_shown(
    rows: int, count: int, maxlen: int, shape: tuple[int, int]
) -> None:
    sampler, host = make_sampler(visualisation_maxlen=maxlen)
    received, _ = listen(host)

    sampler.submit(False, "light", np.full((count, 3), 7.0), rows)
    host.loop.run_ready()

    [event] = received
    assert event.shape == shape
    assert decoded(event) == bytes([7]) * (3 * shape[0] * shape[1])


def test_interest_removed_releases_pending_at_next_tick():
    sampler, host = make_sampler()
    received, dispose = listen(host)

    sampler.submit(False, "strip", np.zeros((10, 3)), 1)
    dispose()
    host.loop.run_ready()

    assert received == []
    # No public surface holds the pending frames; this is the retention check.
    assert sampler._pending == {}
    assert host.loop.armed_timers == []


def test_forget_from_thread_drops_pending_without_touching_timers():
    sampler, host = make_sampler()
    received, _ = listen(host)
    sampler.submit(False, "strip", np.zeros((1, 3)), 1)
    host.loop.run_ready()
    sampler.submit(False, "strip", np.ones((1, 3)), 1)
    host.loop.run_ready()
    [timer] = host.loop.armed_timers

    thread = threading.Thread(target=sampler.forget, args=(False, "strip"))
    thread.start()
    thread.join(5)
    assert not thread.is_alive()
    assert not timer.cancelled
    host.loop.advance(1)

    assert len(received) == 1
    assert host.loop.armed_timers == []


def test_close_is_idempotent_and_stops_delivery():
    sampler, host = make_sampler()
    received, _ = listen(host)

    sampler.submit(False, "strip", np.zeros((1, 3)), 1)
    sampler.close()
    sampler.close()
    host.loop.run_ready()
    assert not sampler.wants_virtual("strip")
    sampler.submit(False, "strip", np.zeros((1, 3)), 1)

    assert host.loop.run_ready() == 0
    assert received == []


def test_failing_source_does_not_starve_others_and_logs_once_a_second(
    caplog: pytest.LogCaptureFixture,
):
    sampler, host = make_sampler()
    received, _ = listen(host)
    caplog.set_level("ERROR", logger="ledfx.preview")

    for _ in range(120):
        sampler.submit(False, "bad", np.zeros((100, 2)), 1)  # no blue
        sampler.submit(False, "good", np.zeros((10, 3)), 1)
        host.loop.advance(1 / 60)

    assert {event.vis_id for event in received} == {"good"}
    assert len(received) >= 119
    errors = [r for r in caplog.records if r.name == "ledfx.preview"]
    assert 2 <= len(errors) <= 3
    assert all(r.exc_info for r in errors)


def test_a_frame_after_the_loop_closed_is_dropped() -> None:
    """A driver's thread can outlive LedFx's stop."""
    sampler, host = make_sampler()
    received, _ = listen(host)
    host.loop = asyncio.new_event_loop()
    host.loop.close()

    sampler.submit(False, "strip", np.zeros((10, 3)), 1)

    assert received == []


RAMP_BASE64 = (
    "AAIEBgkLDRASFBcZGx0gIiQnKSsuMDI0Nzk7PkBCRUdJS05QUlVXWVxeYGJlZ2lsbnBydXd5"
    "fH6Ag4WHioyOkJOVl5qcnqGjpaeqrK6xs7W4ury+wcPFyMrMztHT1dja3N/h4+Xo6uzv8fP2"
)


@pytest.mark.parametrize(
    ("rows", "config", "pixels", "shape"),
    [
        (1, {}, RAMP_BASE64, (1, 36)),
        (6, {}, RAMP_BASE64, (6, 6)),
        (1, {"visualisation_maxlen": 5}, "GhweR0lLeHt9qqyv19nc", (1, 5)),
        (
            6,
            {"visualisation_maxlen": 9},
            "IiQmLzEzOz0/bG5xeXt9hYeJtri7w8XHz9HT",
            (3, 3),
        ),
        (
            6,
            {"visualisation_maxlen": 9, "ui_brightness_boost": 0.5},
            "a21veHl7goOFpaeprq+wtre41NXX3N3e4+Tl",
            (3, 3),
        ),
        (
            6,
            {"visualisation_maxlen": 4, "transmission_mode": "uncompressed"},
            [[60, 77, 164, 180], [62, 79, 166, 183], [65, 82, 168, 185]],
            (2, 2),
        ),
    ],
)
def test_v1s_message_stays_as_it_was(
    rows: int, config: dict[str, object], pixels: object, shape: tuple[int, int]
) -> None:
    """Recorded from LedFx before v2 had previews."""
    sampler, host = make_sampler(**config)
    received, _ = listen(host)
    ramp = np.arange(36 * 3, dtype=float).reshape(36, 3) * 2.3

    sampler.submit(False, "light", ramp, rows)
    host.loop.run_ready()

    assert [event.to_dict() for event in received] == [
        {
            "event_type": "visualisation_update",
            "is_device": False,
            "vis_id": "light",
            "pixels": pixels,
            "shape": shape,
        }
    ]
