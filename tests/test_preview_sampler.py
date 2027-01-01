"""The preview sampler keeps the newest frame per source and encodes on a tick."""

import asyncio
import base64
import logging
import threading
from collections.abc import Callable
from types import SimpleNamespace
from typing import cast

import numpy as np
import pytest

from ledfx.events import Event, Events, VisualisationUpdateEvent
from ledfx.preview import (
    PreviewClient,
    PreviewFrame,
    PreviewKind,
    PreviewSampler,
    PreviewStream,
    SentPreview,
)
from ledfx.utils import pixels_boost, resize_pixels, shape_to_fit_len
from tests.test_utilities.fake_loop import FakeLoop
from tests.test_utilities.logged import logged

VIRTUAL, DEVICE, DRAFT = PreviewKind.VIRTUAL, PreviewKind.DEVICE, PreviewKind.DRAFT


def make_sampler(**config: object) -> tuple[PreviewSampler, SimpleNamespace]:
    host = SimpleNamespace(
        loop=FakeLoop(),
        config=SimpleNamespace(
            visualisation_fps=60,
            preview_max_fps=60,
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
    sampler.submit(VIRTUAL, "strip", np.zeros((10, 3)), 1)

    assert host.loop.run_ready() == 0
    assert host.loop.armed_timers == []


def test_delayed_loop_encodes_only_newest_frame():
    sampler, host = make_sampler()
    received, _ = listen(host)

    for value in range(1000):
        sampler.submit(VIRTUAL, "strip", np.full((10, 3), value % 256), 1)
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
        sampler.submit(VIRTUAL, "strip", np.zeros((1, 3)), 1)
        # A duplicate at the same instant must not burst.
        sampler.submit(VIRTUAL, "strip", np.zeros((1, 3)), 1)
        host.loop.run_ready()

    assert abs(len(received) - 2 * min(source_fps, 60)) <= 1


def test_idle_gap_does_not_replay():
    sampler, host = make_sampler()
    received, _ = listen(host)

    sampler.submit(VIRTUAL, "strip", np.zeros((1, 3)), 1)
    host.loop.run_ready()
    host.loop.advance(100)
    for _ in range(100):
        sampler.submit(VIRTUAL, "strip", np.zeros((1, 3)), 1)
    host.loop.advance(1)

    assert len(received) == 2


def test_device_and_virtual_with_same_id_keep_separate_streams():
    sampler, host = make_sampler()
    received, _ = listen(host)

    sampler.submit(DEVICE, "x", np.full((2, 3), 10), 1)
    sampler.submit(VIRTUAL, "x", np.full((2, 3), 20), 1)
    host.loop.run_ready()

    streams = {(event.is_device, event.vis_id): decoded(event) for event in received}
    assert streams == {(True, "x"): bytes([10] * 6), (False, "x"): bytes([20] * 6)}


@pytest.mark.parametrize("kind", [DEVICE, VIRTUAL])
@pytest.mark.parametrize("dtype", [np.float64, np.uint8])
def test_rows_and_strided_rgb_bytes(kind: PreviewKind, dtype: type):
    sampler, host = make_sampler()
    received, _ = listen(host)
    strided = np.arange(36, dtype=dtype).reshape(12, 3)[::2]
    original = strided.copy()

    sampler.submit(kind, "strip", strided, 1)
    sampler.submit(kind, "matrix", np.zeros((64, 3), dtype=dtype), 8)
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

    sampler.submit(VIRTUAL, "strip", pixels, 1)
    host.loop.run_ready()
    # Config is read when encoding, so a changed mode applies to the next frame.
    host.config.transmission_mode = "uncompressed"
    host.loop.advance(1)
    sampler.submit(VIRTUAL, "strip", pixels, 1)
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

    sampler.submit(VIRTUAL, "light", np.full((count, 3), 7.0), rows)
    host.loop.run_ready()

    [event] = received
    assert event.shape == shape
    assert decoded(event) == bytes([7]) * (3 * shape[0] * shape[1])


def test_interest_removed_releases_pending_at_next_tick():
    sampler, host = make_sampler()
    received, dispose = listen(host)

    sampler.submit(VIRTUAL, "strip", np.zeros((10, 3)), 1)
    dispose()
    host.loop.run_ready()

    assert received == []
    # No public surface holds the pending frames; this is the retention check.
    assert sampler._pending == {}
    assert host.loop.armed_timers == []


def test_forget_from_thread_drops_pending_without_touching_timers():
    sampler, host = make_sampler()
    received, _ = listen(host)
    sampler.submit(VIRTUAL, "strip", np.zeros((1, 3)), 1)
    host.loop.run_ready()
    sampler.submit(VIRTUAL, "strip", np.ones((1, 3)), 1)
    host.loop.run_ready()
    [timer] = host.loop.armed_timers

    thread = threading.Thread(target=sampler.forget, args=(VIRTUAL, "strip"))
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

    sampler.submit(VIRTUAL, "strip", np.zeros((1, 3)), 1)
    sampler.close()
    sampler.close()
    host.loop.run_ready()
    assert not sampler.wants_virtual("strip")
    sampler.submit(VIRTUAL, "strip", np.zeros((1, 3)), 1)

    assert host.loop.run_ready() == 0
    assert received == []


def test_failing_source_does_not_starve_others_and_logs_once_a_second(
    caplog: pytest.LogCaptureFixture,
):
    sampler, host = make_sampler()
    received, _ = listen(host)
    caplog.set_level("ERROR", logger="ledfx.preview")

    for _ in range(120):
        sampler.submit(VIRTUAL, "bad", np.zeros((100, 2)), 1)  # no blue
        sampler.submit(VIRTUAL, "good", np.zeros((10, 3)), 1)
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

    sampler.submit(VIRTUAL, "strip", np.zeros((10, 3)), 1)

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

    sampler.submit(VIRTUAL, "light", ramp, rows)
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


def watch(
    sampler: PreviewSampler,
    source_id: str = "light",
    *,
    kind: PreviewKind = VIRTUAL,
    max_pixels: int | None = None,
    fps: int = 60,
) -> tuple[list[PreviewFrame], Callable[[], None]]:
    frames: list[PreviewFrame] = []
    stop = sampler.watch(PreviewStream(kind, source_id, max_pixels, fps), frames.append)
    return frames, stop


def settle(host: SimpleNamespace) -> None:
    """Run the loop, and the threads that make the frames, until both are idle."""
    while host.loop.run_ready() or host.loop.run_executor_jobs():
        pass


def test_frames_are_made_off_the_loop_one_of_each_light_at_a_time() -> None:
    sampler, host = make_sampler()
    whole, _ = watch(sampler)
    small, _ = watch(sampler, max_pixels=1)

    def show(color: int) -> None:
        sampler.submit(VIRTUAL, "light", np.full((4, 3), color, float), 2)
        host.loop.advance(1)

    show(1)
    assert (len(host.loop.executor_jobs), whole, small) == (1, [], [])
    show(2)
    show(3)
    assert len(host.loop.executor_jobs) == 1  # the first is still being made
    sampler.submit(VIRTUAL, "other", np.zeros((1, 3)), 1)
    host.loop.run_ready()
    assert len(host.loop.executor_jobs) == 1  # which nobody watches
    settle(host)

    # The first, and of those that came meanwhile the newest.
    assert [frame.rgb for frame in whole] == [bytes([1]) * 12, bytes([3]) * 12]
    assert [frame.rgb for frame in small] == [bytes([1]) * 3, bytes([3]) * 3]


def test_a_frame_that_cannot_be_made_is_logged_and_the_next_one_comes(
    caplog: pytest.LogCaptureFixture,
) -> None:
    sampler, host = make_sampler()
    frames, _ = watch(sampler, max_pixels=1)
    sampler.submit(VIRTUAL, "light", np.zeros((4, 2)), 2)  # no blue
    settle(host)
    host.loop.advance(1)
    [failure] = logged(caplog, "ledfx.preview", logging.ERROR)
    assert "light" in failure.getMessage()

    sampler.submit(VIRTUAL, "light", np.zeros((4, 3)), 2)
    settle(host)
    assert [frame.rgb for frame in frames] == [bytes(3)]


def test_a_watcher_gets_the_true_colors_whatever_v1s_settings_say() -> None:
    sampler, host = make_sampler(visualisation_maxlen=2, ui_brightness_boost=0.5)
    frames, _ = watch(sampler)
    assert sampler.wants_virtual("light")
    assert not sampler.wants_device("light")
    pixels = np.arange(18, dtype=float).reshape(6, 3)

    sampler.submit(VIRTUAL, "light", pixels, 2)
    settle(host)

    assert frames == [PreviewFrame(2, 3, bytes(range(18)))]


@pytest.mark.parametrize(
    ("rows", "count", "max_pixels", "size"),
    [
        (1, 300, 100, (1, 100)),
        (1, 300, 300, (1, 300)),
        (1, 300, 65535, (1, 300)),  # nothing is enlarged
        (128, 128 * 128, 100 * 100, (100, 100)),  # v1 stops at 64 a side
        (10, 1000, 250, (5, 50)),
        (2, 2000, 100, (1, 100)),
        (500, 1000, 100, (100, 1)),
        (16, 256, 1, (1, 1)),
        (3, 10, None, (3, 3)),  # a last row that is not full is left out
        (5, 3, None, (3, 1)),  # more rows than pixels
        (1, 0, None, (1, 0)),
        (0, 4, None, (1, 4)),
        (4, 400_000, 300_000, (2, 65535)),  # more than 65535 pixels, not on a side
        (1, 70_000, None, (1, 65535)),  # the most a binary message can say
    ],
)
def test_a_frame_fits_the_size_its_watcher_asked_for(
    rows: int, count: int, max_pixels: int | None, size: tuple[int, int]
) -> None:
    sampler, host = make_sampler()
    frames, _ = watch(sampler, max_pixels=max_pixels)

    sampler.submit(VIRTUAL, "light", np.full((count, 3), 7.0), rows)
    settle(host)

    [frame] = frames
    assert (frame.rows, frame.columns) == size
    assert frame.rgb == bytes([7]) * (3 * size[0] * size[1])


def test_a_pixel_of_a_smaller_frame_is_the_mean_of_those_it_stands_for() -> None:
    """Whole blocks are averaged, so no lit pixel is lost. It takes a third of
    the time that Pillow's smooth filter takes over the whole frame."""
    sampler, host = make_sampler()
    frames, _ = watch(sampler, max_pixels=16)
    pixels = np.zeros((8, 8, 3))
    pixels[2, 2] = (200, 100, 40)

    sampler.submit(VIRTUAL, "light", pixels.reshape(-1, 3), 8)
    settle(host)

    [frame] = frames
    shown = np.frombuffer(frame.rgb, np.uint8).reshape(4, 4, 3)
    assert shown[1, 1].tolist() == [50, 25, 10]
    shown_elsewhere = shown.sum() - shown[1, 1].sum()
    assert shown_elsewhere == 0


def test_each_watcher_has_its_own_rate_beside_v1s() -> None:
    sampler, host = make_sampler(visualisation_fps=30)
    received, _ = listen(host)
    slow, _ = watch(sampler, fps=5)
    fast, _ = watch(sampler, fps=60)

    for _ in range(120):
        sampler.submit(VIRTUAL, "light", np.zeros((1, 3)), 1)
        settle(host)
        host.loop.advance(1 / 60)
        settle(host)

    assert abs(len(received) - 60) <= 1
    assert abs(len(slow) - 10) <= 1
    assert abs(len(fast) - 120) <= 1


def test_a_slow_watcher_does_not_delay_the_first_frame_of_another() -> None:
    sampler, host = make_sampler()
    watch(sampler, "slow", fps=1)
    first, _ = watch(sampler, "other")
    for _ in range(2):  # the second waits for a timer, most of a second
        sampler.submit(VIRTUAL, "slow", np.zeros((1, 3)), 1)
        settle(host)

    sampler.submit(VIRTUAL, "other", np.zeros((1, 3)), 1)
    settle(host)

    assert len(first) == 1
    assert len(host.loop.armed_timers) == 1


def test_watchers_of_one_stream_share_its_bytes() -> None:
    sampler, host = make_sampler()
    first, _ = watch(sampler, max_pixels=4)
    second, _ = watch(sampler, max_pixels=4)
    slower, _ = watch(sampler, max_pixels=4, fps=10)

    sampler.submit(VIRTUAL, "light", np.zeros((100, 3)), 1)
    settle(host)

    assert first[0].rgb is second[0].rgb
    assert first[0].rgb is slower[0].rgb


def test_a_watcher_that_stops_gets_nothing_more_and_leaves_the_others() -> None:
    sampler, host = make_sampler()
    stopped, stop = watch(sampler)
    staying, stop_staying = watch(sampler)
    sampler.submit(VIRTUAL, "light", np.zeros((1, 3)), 1)
    stop()
    stop()
    settle(host)
    assert (len(stopped), len(staying)) == (0, 1)

    stop_staying()
    assert not sampler.wants_virtual("light")
    assert host.loop.run_ready() == 0


def test_a_watcher_that_stops_while_its_frame_is_made_does_not_get_it() -> None:
    sampler, host = make_sampler()
    stopped, stop = watch(sampler)
    staying, _ = watch(sampler)
    sampler.submit(VIRTUAL, "light", np.zeros((1, 3)), 1)
    host.loop.run_ready()
    assert len(host.loop.executor_jobs) == 1
    stop()
    settle(host)
    assert (len(stopped), len(staying)) == (0, 1)


def test_a_light_that_comes_back_is_still_watched() -> None:
    sampler, host = make_sampler()
    frames, _ = watch(sampler, kind=DEVICE)
    sampler.submit(DEVICE, "light", np.zeros((1, 3)), 1)
    settle(host)
    sampler.forget(DEVICE, "light")

    sampler.submit(DEVICE, "light", np.ones((1, 3)), 1)
    settle(host)

    assert [frame.rgb for frame in frames] == [b"\0\0\0", b"\1\1\1"]


def test_a_watcher_that_fails_does_not_stop_the_others(
    caplog: pytest.LogCaptureFixture,
) -> None:
    sampler, host = make_sampler()

    def fail(frame: PreviewFrame) -> None:
        raise RuntimeError("gone")

    sampler.watch(PreviewStream(VIRTUAL, "light", None, 60), fail)
    frames, _ = watch(sampler)
    sampler.submit(VIRTUAL, "light", np.zeros((1, 3)), 1)
    settle(host)

    assert len(frames) == 1
    assert "gone" in caplog.text


def test_who_records_is_told_what_was_sent_and_to_how_many() -> None:
    sampler, host = make_sampler()
    page = PreviewClient("a page", is_obs=False)
    source = PreviewClient("a source", is_obs=True)
    stream = PreviewStream(VIRTUAL, "light", None, 60)
    for client in (page, source):
        sampler.watch(stream, lambda _: None, client)
    listen(host)  # as a page of API v1 does
    sent: list[SentPreview] = []
    stop = sampler.record(sent.append)

    def show() -> None:
        sampler.submit(VIRTUAL, "light", np.zeros((6, 3)), 2)
        settle(host)
        host.loop.advance(1)

    show()
    stop()
    show()

    assert sampler.clients() == {page, source}
    assert sorted(
        (one.is_event, one.watchers, one.rows, one.columns, one.clients) for one in sent
    ) == [(False, 2, 2, 3, (page, source)), (True, 0, 2, 3, ())]


def test_what_nobody_gets_any_more_is_not_recorded() -> None:
    """Who watched it left while the picture was made."""
    sampler, host = make_sampler()
    frames, stop = watch(sampler)
    sent: list[SentPreview] = []
    sampler.record(sent.append)
    sampler.submit(VIRTUAL, "light", np.zeros((6, 3)), 2)
    host.loop.run_ready()
    assert host.loop.executor_jobs
    stop()
    settle(host)
    assert (frames, sent) == ([], [])


def test_a_frame_that_is_ready_when_it_closes_is_not_sent() -> None:
    sampler, host = make_sampler()
    frames, _ = watch(sampler)
    sampler.submit(VIRTUAL, "light", np.zeros((1, 3)), 1)
    host.loop.run_ready()
    host.loop.run_executor_jobs()
    sampler.close()
    settle(host)
    assert frames == []


def test_a_frame_made_after_the_loop_closed_is_dropped() -> None:
    """LedFx closes its loop once it has stopped. The maker may still finish."""
    sampler, host = make_sampler()
    frames, _ = watch(sampler)
    sampler.submit(VIRTUAL, "light", np.zeros((1, 3)), 1)
    host.loop.run_ready()

    def closed(*_: object) -> None:
        raise RuntimeError("Event loop is closed")

    host.loop.call_soon_threadsafe = closed
    host.loop.run_executor_jobs()
    assert frames == []


def test_nothing_comes_after_close() -> None:
    sampler, host = make_sampler()
    frames, stop = watch(sampler)
    sampler.submit(VIRTUAL, "light", np.zeros((1, 3)), 1)
    sampler.close()
    sampler.show(PreviewStream(VIRTUAL, "light", None, 60), np.zeros((1, 3)), 1)
    assert sampler._pending == {}
    settle(host)
    assert frames == []
    assert not sampler.wants_virtual("light")
    stop()


def test_a_draft_is_wanted_only_while_it_is_watched() -> None:
    sampler, host = make_sampler()
    received, _ = listen(host)  # to the events of every virtual and device
    assert not sampler.wants_draft("draft")

    frames, stop = watch(sampler, "draft", kind=DRAFT)
    assert sampler.wants_draft("draft")
    assert not sampler.wants_draft("another")
    sampler.submit(DRAFT, "draft", np.full((2, 3), 7.0), 1)
    settle(host)

    assert frames == [PreviewFrame(1, 2, bytes([7] * 6))]
    assert received == []  # v1's clients know no drafts
    stop()
    assert not sampler.wants_draft("draft")


def test_a_draft_and_a_virtual_with_the_same_id_are_two_sources() -> None:
    sampler, host = make_sampler()
    of_draft, _ = watch(sampler, "x", kind=DRAFT)
    of_virtual, _ = watch(sampler, "x", kind=VIRTUAL)

    sampler.submit(DRAFT, "x", np.full((1, 3), 1.0), 1)
    sampler.submit(VIRTUAL, "x", np.full((1, 3), 2.0), 1)
    settle(host)

    assert [frame.rgb for frame in of_draft] == [b"\1\1\1"]
    assert [frame.rgb for frame in of_virtual] == [b"\2\2\2"]


def test_a_draft_that_has_ended_sends_nothing_more() -> None:
    """The thread that draws can be in submit() while the loop ends the draft."""
    sampler, host = make_sampler()
    frames, stop = watch(sampler, "draft", kind=DRAFT)
    sampler.submit(DRAFT, "draft", np.zeros((1, 3)), 1)
    host.loop.run_ready()  # its frame is being made

    sampler.forget(DRAFT, "draft")
    sampler.submit(DRAFT, "draft", np.ones((1, 3)), 1)
    settle(host)

    assert frames == []
    assert not sampler.wants_draft("draft")
    assert sampler.fps_wanted(DRAFT, "draft") is None
    assert host.loop.armed_timers == []
    stop()  # its client leaves later


def test_fps_wanted_is_the_highest_rate_that_a_watcher_gets() -> None:
    sampler, host = make_sampler(preview_max_fps=50)
    assert sampler.fps_wanted(DRAFT, "draft") is None

    _, stop_slow = watch(sampler, "draft", kind=DRAFT, fps=10)
    _, stop_fast = watch(sampler, "draft", kind=DRAFT, fps=30)
    _, stop_faster = watch(sampler, "draft", kind=DRAFT, fps=60, max_pixels=5)
    watch(sampler, "another", kind=DRAFT, fps=60)

    assert sampler.fps_wanted(DRAFT, "draft") == 50  # no more than the setting
    host.config.preview_max_fps = 40
    assert sampler.fps_wanted(DRAFT, "draft") == 40
    stop_faster()
    assert sampler.fps_wanted(DRAFT, "draft") == 30
    stop_fast()
    assert sampler.fps_wanted(DRAFT, "draft") == 10
    stop_slow()
    assert sampler.fps_wanted(DRAFT, "draft") is None


def test_what_a_light_shows_goes_to_that_stream_only() -> None:
    sampler, host = make_sampler()
    received, _ = listen(host)
    frames, _ = watch(sampler, max_pixels=2)
    others, _ = watch(sampler)

    sampler.show(PreviewStream(VIRTUAL, "light", 2, 60), np.full((4, 3), 7.0), 1)
    settle(host)

    assert frames == [PreviewFrame(1, 2, bytes([7] * 6))]
    assert (others, received) == ([], [])


def test_what_a_light_shows_does_not_replace_a_newer_frame() -> None:
    sampler, host = make_sampler()
    frames, _ = watch(sampler)

    sampler.submit(VIRTUAL, "light", np.full((1, 3), 2.0), 1)
    sampler.show(PreviewStream(VIRTUAL, "light", None, 60), np.full((1, 3), 1.0), 1)
    settle(host)

    assert [frame.rgb for frame in frames] == [b"\2\2\2"]
