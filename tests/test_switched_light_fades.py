"""A light that is switched off fades out, and fades in when it is switched on. The
tests look at every frame that is sent, not only at the last one."""

import asyncio
import contextlib
import socket
import threading
from collections.abc import Callable, Iterator, Sequence
from itertools import pairwise
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx.configuration.fields import DeviceId, VirtualId
from ledfx.configuration.models import Highlight, Scene, Segment, replace_model
from ledfx.devices import Device, SegmentPixels
from ledfx.drawing import Drawing
from ledfx.effect_transition import Switching
from ledfx.effects.temporal import TemporalEffect
from ledfx.events import LedFxShutdownEvent, VirtualPauseEvent
from ledfx.frame_layers import FinishedFrame
from ledfx.scenes import SceneManager
from ledfx.virtuals import Virtual, VirtualChanges
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.device_core import add_device, real_devices
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_loop import FakeLoop
from tests.test_utilities.virtuals_core import (
    add_virtual,
    another_light,
    cfg,
    install_virtuals,
    stop_virtuals,
)

STRIP = VirtualId("strip")
LEFT = VirtualId("left")
RED = {"type": "single_color", "config": {"color": "#ff0000"}}
BLUE = {"color": "#0000ff"}
FRAME_S = 1 / 60
FADE_S = 0.4
LONG = 60
# How far a fade goes from one frame to the next, and what rounding adds.
STEP = FRAME_S / FADE_S + 1e-6

Frame = NDArray[np.float64]


class Room:
    """Lights on dummy devices, drawn a frame at a time. What reaches each device
    is in sent."""

    def __init__(
        self, core: MagicMock, loop: FakeLoop, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._monkeypatch = monkeypatch
        self.core = core
        self.loop = loop
        self.sent: dict[str, list[Frame]] = {}

    def add_device(self, device_id: str, pixels: int = 4) -> None:
        device = add_device(self.core, device_id, {"pixel_count": pixels})
        frames = self.sent[device_id] = list[Frame]()

        def record(data: NDArray[np.generic]) -> None:
            frames.append(data.astype(np.float64))

        self._monkeypatch.setattr(device, "flush", record)

    def add_light(self, light: str, *segments: list[object]) -> Virtual:
        return add_virtual(self.core, light, light, list(segments), effect=RED)

    def draw(self, seconds: float) -> None:
        """Let this much time pass, with a frame of each light that runs every
        60th of a second."""
        for _ in range(round(seconds / FRAME_S)):
            self.loop.advance(FRAME_S)
            for light in list(self.core.virtuals.values()):
                for effect in light.shown_effects():
                    if isinstance(effect, TemporalEffect):
                        effect.step()
                light.draw_frame()

    def switch(self, on: bool, light: VirtualId = STRIP) -> None:
        self.core.virtuals.set_active(light, on)

    def levels(self, device_id: str = "lamp") -> list[float]:
        """How bright each frame was, from 0 to 1, and forget them."""
        frames = self.sent[device_id]
        levels = [float(frame.max()) / 255 for frame in frames]
        frames.clear()
        return levels


@pytest.fixture
def room(monkeypatch: pytest.MonkeyPatch) -> Iterator[Room]:
    core = install_virtuals(fake_ledfx({"flush_on_deactivate": True}))
    core.loop = loop = FakeLoop()
    core.drawing = MagicMock(spec=Drawing)
    core.drawing.has_run_for.return_value = 0.0
    core.drawing.remove_all.return_value = list[object]()
    clock = SimpleNamespace(monotonic=loop.time, perf_counter=loop.time)
    monkeypatch.setattr("ledfx.virtuals.time", clock)
    real_devices(core)
    room = Room(core, loop, monkeypatch)
    room.add_device("lamp")
    room.add_light(STRIP, ["lamp", 0, 3, False])
    room.draw(0.5)
    assert room.levels()[-1] == 1
    yield room
    stop_virtuals(core)


def strip_of(room: Room) -> Virtual:
    return room.core.virtuals.get_or_raise(STRIP)


def set_transition(room: Room, *, mode: str = "Add", seconds: float = FADE_S) -> None:
    for light in room.core.virtuals.values():
        light.take_transition(mode, seconds)


def goes_smoothly(levels: list[float], started_at: float) -> bool:
    return all(abs(b - a) <= STEP for a, b in pairwise([started_at, *levels]))


def test_a_light_that_is_switched_off_fades_to_black(room: Room) -> None:
    room.switch(False)
    room.draw(1)

    levels = room.levels()
    assert len(levels) >= FADE_S / FRAME_S - 1
    assert goes_smoothly(levels, 1)
    assert levels == sorted(levels, reverse=True) and levels[-1] == 0
    # And then it is as any light that is off: nothing is drawn or sent.
    assert not strip_of(room).runs
    assert not room.core.devices.get("lamp").is_active()
    assert room.loop.armed_timers == []


def test_a_light_that_keeps_its_last_picture_does_not_fade(room: Room) -> None:
    """With "Dark when a light stops" off."""
    room.core.config.flush_on_deactivate = False
    room.switch(False)
    assert not strip_of(room).runs
    room.draw(0.1)
    assert room.levels() == []

    room.switch(True)
    room.draw(0.1)
    assert set(room.levels()) == {1}


def test_ledfx_says_at_once_that_it_is_off_and_keeps_its_effect(room: Room) -> None:
    light = strip_of(room)
    entry = light.entry
    assert entry is not None

    room.switch(False)

    for _ in range(2):  # while it fades, and after that
        assert not light.active and entry.active is False
        assert light.running_effect is not None and entry.effect is not None
        room.draw(1)


def test_it_fades_in_when_it_is_switched_on(room: Room) -> None:
    room.switch(False)
    room.draw(1)
    room.levels()

    room.switch(True)
    assert strip_of(room).active
    room.draw(1)

    levels = room.levels()
    assert goes_smoothly(levels, 0)
    assert levels == sorted(levels) and levels[-1] == 1


@pytest.mark.parametrize("transition", [("None", FADE_S), ("Add", 0)])
def test_without_a_transition_it_changes_at_once(
    room: Room, transition: tuple[str, float]
) -> None:
    mode, seconds = transition
    set_transition(room, mode=mode, seconds=seconds)

    room.switch(False)
    assert not strip_of(room).runs
    room.draw(0.1)
    assert room.levels() == [0]

    room.switch(True)
    room.draw(0.1)
    assert set(room.levels()) == {1}


@pytest.mark.parametrize("mode", ["Through White", "Push", "Dissolve"])
def test_it_gets_darker_whatever_the_transition_between_effects(
    room: Room, mode: str
) -> None:
    set_transition(room, mode=mode)
    room.switch(False)
    room.draw(1)
    frames = list(room.sent["lamp"])
    assert all((frame == frame[0]).all() for frame in frames)
    assert all(not frame[:, 1:].any() for frame in frames)  # red, never white
    assert goes_smoothly(room.levels(), 1)


def test_switched_on_again_while_it_fades_it_goes_on_from_there(room: Room) -> None:
    room.switch(False)
    room.draw(FADE_S / 2)
    down = room.levels()
    room.switch(True)
    room.draw(1)
    up = room.levels()

    assert goes_smoothly(down, 1) and goes_smoothly(up, down[-1])
    assert min(down + up) > 0.4 and up[-1] == 1


def test_switched_off_again_while_it_fades_in_it_goes_on_from_there(
    room: Room,
) -> None:
    room.switch(False)
    room.draw(1)
    room.switch(True)
    room.draw(FADE_S / 2)
    room.levels()
    at = room.sent["lamp"]
    room.draw(FRAME_S)
    level = float(at[-1].max()) / 255
    room.levels()

    room.switch(False)
    room.draw(1)

    levels = room.levels()
    assert goes_smoothly(levels, level) and max(levels) < 0.7 and levels[-1] == 0


def test_quick_presses_never_jump(room: Room) -> None:
    level = 1.0
    for press in range(21):
        room.switch(press % 2 == 1)
        room.draw(FRAME_S * (press * 7 % 11))
        levels = room.levels()
        assert goes_smoothly(levels, level)
        level = levels[-1] if levels else level
    room.draw(1)
    levels = room.levels()
    assert goes_smoothly(levels, level) and levels[-1] == 0
    assert not strip_of(room).runs


def test_an_effect_that_starts_while_it_fades_out_lights_it_again(room: Room) -> None:
    room.switch(False)
    room.draw(FADE_S / 2)
    level = room.levels()[-1]

    room.core.virtuals.set_effect(STRIP, "single_color", cfg({"color": "#ff0000"}))
    room.draw(1)

    levels = room.levels()
    assert goes_smoothly(levels, level) and min(levels) > 0.4 and levels[-1] == 1
    assert strip_of(room).active


def test_an_effect_that_is_stopped_while_it_fades_out(room: Room) -> None:
    room.switch(False)
    room.draw(FADE_S / 2)
    room.levels()

    room.core.virtuals.clear_effect(STRIP)
    room.draw(1)

    levels = room.levels()
    assert levels == sorted(levels, reverse=True) and levels[-1] == 0
    assert not strip_of(room).runs and strip_of(room).running_effect is None
    assert room.loop.armed_timers == []


def test_another_light_that_takes_its_leds_does_not_wait(room: Room) -> None:
    left = room.add_light(LEFT, ["lamp", 0, 1, False])  # it takes them from strip
    left.take_transition("None", 0)
    room.switch(True)
    room.draw(1)
    room.levels()
    room.switch(False)
    room.draw(FADE_S / 4)
    room.levels()

    room.core.virtuals.set_effect(LEFT, "single_color", cfg(BLUE))
    assert not strip_of(room).runs
    frames = room.sent["lamp"]
    room.draw(1)

    # No red with the blue, and the LEDs that nobody took are dark.
    assert not any(frame[:, 0].any() for frame in frames)
    assert frames[-1][:2, 2].all() and not frames[-1][2:].any()
    # It was off before that light came: nothing else switched it off.
    assert strip_of(room).off_because is None


def test_a_scene_takes_the_leds_of_a_light_that_fades_out(room: Room) -> None:
    room.add_light(LEFT, ["lamp", 0, 1, False]).take_transition("None", 0)
    room.switch(True)
    room.draw(1)
    room.core.scenes = SceneManager(room.core)
    room.core.config.scenes["blue"] = Scene.model_validate(
        {"name": "Blue", "virtuals": {LEFT: {"type": "single_color", "config": BLUE}}}
    )
    room.switch(False)
    room.draw(FADE_S / 4)
    room.levels()

    room.core.scenes.activate("blue")
    room.draw(1)

    assert not any(frame[:, 0].any() for frame in room.sent["lamp"])
    assert room.sent["lamp"][-1][:2, 2].all()


def pause(room: Room, on: bool) -> None:
    room.core.virtuals.set_paused(on)


def turn_lights_off(room: Room, on: bool) -> None:
    room.core.devices.set_lights_off(on)


def let_go(room: Room, on: bool) -> None:
    if on:
        room.core.devices.let_go()
    else:
        room.core.devices.take_back()


@pytest.mark.parametrize("nothing_shows", [pause, turn_lights_off, let_go])
def test_a_light_that_is_off_does_not_come_back(
    room: Room, nothing_shows: Callable[[Room, bool], None]
) -> None:
    """Whatever keeps the lights dark for a while ends the fade. It waits for no
    frame, so it can't take the light's pixels at once."""
    set_transition(room, seconds=2)
    room.switch(False)
    room.draw(0.5)
    assert room.levels()[-1] > 0.7

    nothing_shows(room, True)
    room.draw(0.5)
    nothing_shows(room, False)
    room.levels()
    room.draw(1.5)
    assert not any(room.levels())
    assert not strip_of(room).runs and room.loop.armed_timers == []

    room.switch(True)
    room.draw(3)
    levels = room.levels()
    assert levels == sorted(levels) and levels[-1] == 1


def test_switched_on_while_nothing_shows_it_is_lit_afterwards(room: Room) -> None:
    set_transition(room, seconds=2)
    room.switch(False)
    room.draw(0.5)
    pause(room, True)
    room.switch(True)
    pause(room, False)
    room.draw(3)
    assert room.levels()[-1] == 1


@pytest.mark.parametrize("nothing_shows", [pause, turn_lights_off, let_go])
def test_a_light_that_is_off_does_not_come_back_before_its_next_frame(
    room: Room, nothing_shows: Callable[[Room, bool], None]
) -> None:
    """Its last picture is sent again when the lights are on. That of another light
    on the device stays."""
    room.add_device("desk")
    room.add_light(LEFT, ["desk", 0, 1, False])
    going = room.add_light("going", ["desk", 2, 3, False])
    set_transition(room, seconds=2)
    room.draw(1)
    room.switch(False, going.id)
    room.draw(0.5)
    frames = room.sent["desk"]
    assert frames[-1][2:, 0].all()
    frames.clear()

    nothing_shows(room, True)
    nothing_shows(room, False)
    assert not any(frame[2:].any() for frame in frames)
    room.draw(0.5)
    assert not any(frame[2:].any() for frame in frames)
    assert (frames[-1][:2, 0] == 255).all()


def test_a_frame_that_is_being_drawn_when_nothing_shows_any_more_is_dark(
    room: Room, monkeypatch: pytest.MonkeyPatch
) -> None:
    strip = strip_of(room)
    room.switch(False)
    room.draw(FADE_S / 4)
    room.levels()
    draw_effect = strip._draw_effect

    def draw_meanwhile() -> NDArray[np.floating] | FinishedFrame | None:
        turn_lights_off(room, True)
        turn_lights_off(room, False)
        return draw_effect()

    monkeypatch.setattr(strip, "_draw_effect", draw_meanwhile)
    strip.draw_frame()
    assert not any(room.levels())


def test_a_calibration_pattern_fades_too(room: Room) -> None:
    strip = strip_of(room)
    strip.set_calibration(True)
    room.draw(0.1)
    before = room.levels()[-1]
    assert before > 0
    room.switch(False)
    room.draw(FADE_S / 2)
    levels = room.levels()
    assert levels == sorted(levels, reverse=True)
    assert 0 < levels[-1] < 0.6 * before


def copied(room: Room, strip: Virtual) -> None:
    strip.replace_config(strip.config.model_copy(update={"mapping": "copy"}))


def on_many_short_segments(room: Room, strip: Virtual) -> None:
    segments = [Segment(DeviceId("lamp"), i, i, i % 2 == 0) for i in range(LONG)]
    room.core.virtuals.set_segments(STRIP, segments)
    assert strip._device_remap  # they are sent all at once


def with_a_highlight(room: Room, strip: Virtual) -> None:
    strip.set_calibration(True)
    lamp = Highlight(device_id=DeviceId("lamp"), start=0, end=LONG - 1, flip=False)
    strip.set_highlight(lamp)


@pytest.mark.parametrize("shown", [copied, on_many_short_segments, with_a_highlight])
def test_it_fades_whichever_way_its_leds_get_their_colors(
    room: Room, shown: Callable[[Room, Virtual], None]
) -> None:
    room.core.devices.get("lamp").update_config({"pixel_count": LONG})
    strip = strip_of(room)
    shown(room, strip)
    room.draw(0.1)
    before = room.levels()[-1]
    assert before > 0

    room.switch(False)
    room.draw(FADE_S / 2)

    levels = room.levels()
    assert levels == sorted(levels, reverse=True)
    assert 0 < levels[-1] < 0.6 * before


def test_a_fade_that_is_cut_short_during_a_frame_is_dark_on_the_next_device(
    room: Room, monkeypatch: pytest.MonkeyPatch
) -> None:
    room.add_device("desk")
    segments = [Segment(DeviceId(device), 0, 3, False) for device in ("lamp", "desk")]
    room.core.virtuals.set_segments(STRIP, segments)
    strip = strip_of(room)
    room.switch(False)
    room.draw(FADE_S / 4)
    assert room.levels("desk")[-1] > 0
    lamp = room.core.devices.get("lamp")
    send = lamp.update_pixels

    def cut_short_behind_it(
        virtual_id: str, data: Sequence[SegmentPixels], *, copy_sent_frame: bool
    ) -> Frame | None:
        sent = send(virtual_id, data, copy_sent_frame=copy_sent_frame)
        strip.hide_fade_out()
        return sent

    monkeypatch.setattr(lamp, "update_pixels", cut_short_behind_it)
    room.draw(FRAME_S)

    assert room.levels("desk") == [0]


@pytest.mark.parametrize("nothing_shows", [pause, turn_lights_off, let_go])
def test_switched_off_while_nothing_shows_it_is_off_at_once(
    room: Room, nothing_shows: Callable[[Room, bool], None]
) -> None:
    nothing_shows(room, True)
    room.levels()
    room.switch(False)
    assert not strip_of(room).runs
    nothing_shows(room, False)
    room.draw(1)
    assert not any(room.levels())


def test_a_stop_of_ledfx_does_not_wait_for_it(room: Room) -> None:
    room.switch(False)
    room.draw(FADE_S / 4)
    room.levels()

    room.core.virtuals._on_shutdown(LedFxShutdownEvent())
    assert room.levels()[-1] == 0
    room.draw(1)
    assert room.levels() == [] and room.loop.armed_timers == []


def test_a_light_can_be_deleted_while_it_fades_out(room: Room) -> None:
    room.switch(False)
    room.draw(FADE_S / 4)
    room.levels()

    room.core.virtuals._delete_virtual(strip_of(room))
    assert room.levels()[-1] == 0
    room.draw(1)
    assert room.levels() == [] and room.loop.armed_timers == []


def test_other_leds_for_a_light_that_fades_out_stay_dark(room: Room) -> None:
    room.add_device("desk")
    room.switch(False)
    room.draw(FADE_S / 4)

    room.core.virtuals.set_segments(STRIP, [Segment("desk", 0, 3, False)])
    assert not strip_of(room).runs
    room.draw(1)
    assert room.levels()[-1] == 0
    assert not any(room.levels("desk"))


def test_a_frame_that_is_being_drawn_does_not_flash(
    room: Room, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A light fades in, and another one takes its LEDs while it draws a frame."""
    set_transition(room, seconds=5)
    left = room.add_light(LEFT, ["lamp", 0, 1, False])
    left.take_transition("None", 0)
    strip = strip_of(room)
    sent: list[float] = []

    def record(_device: Device, data: Sequence[SegmentPixels]) -> None:
        sent.extend(float(pixels.max()) / 255 for pixels, *_ in data)

    monkeypatch.setattr(strip, "_send_to_device", record)
    is_drawing, go_on = threading.Event(), threading.Event()
    draw_effect = strip._draw_effect

    def wait_and_draw() -> NDArray[np.floating] | FinishedFrame | None:
        is_drawing.set()
        go_on.wait(5)
        return draw_effect()

    monkeypatch.setattr(strip, "_draw_effect", wait_and_draw)
    room.core.drawing = Drawing()
    room.switch(True)
    assert is_drawing.wait(5)
    threading.Timer(0.05, go_on.set).start()

    room.core.virtuals.set_effect(LEFT, "single_color", cfg(BLUE))

    assert not strip.runs
    assert sent and max(sent) < 0.1
    room.core.virtuals.clear_all_effects()
    assert room.core.drawing.stop(5)


@pytest.mark.parametrize(
    "effect",
    [
        {"type": "blender", "config": {}, "parts": {"mask": another_light(STRIP)}},
        {"type": "radial", "config": {"source_virtual": STRIP}},
    ],
)
def test_a_light_that_another_one_draws_with_does_not_get_dark_there(
    room: Room, effect: dict[str, object]
) -> None:
    """That one goes on with its last picture."""
    room.add_device("desk")
    add_virtual(room.core, "desk", "desk", [["desk", 0, 3, False]], effect=effect)
    room.switch(False)
    room.draw(1)
    assert room.levels()[-1] == 0
    frame = strip_of(room).assembled_frame
    assert frame is not None and frame.max() == 255


def test_a_temporary_effect_on_a_light_that_fades_out_shows_at_once(
    room: Room,
) -> None:
    room.switch(False)
    room.draw(FADE_S / 2)
    room.levels()
    room.core.virtuals.set_effect(STRIP, "single_color", cfg(BLUE), fallback=30)
    room.draw(0.2)
    assert set(room.levels()) == {1}


@pytest.mark.parametrize("transition", [("None", FADE_S), ("Add", 0)])
def test_an_effect_that_starts_in_a_fade_after_the_transition_is_taken_away(
    room: Room, transition: tuple[str, float]
) -> None:
    room.switch(False)
    room.draw(FADE_S / 2)
    room.levels()
    strip_of(room).take_transition(*transition)
    room.core.virtuals.set_effect(STRIP, "single_color", cfg(BLUE))
    room.draw(0.2)
    assert set(room.levels()) == {1}


def test_the_shared_transition_is_taken_away_in_a_fade(room: Room) -> None:
    room.add_device("desk")
    desk = room.add_light("desk", ["desk", 0, 3, False])
    room.core.config.global_transitions = True
    room.switch(False)
    room.draw(FADE_S / 2)
    room.levels()
    at_once = replace_model(desk.config, transition_time=0)
    room.core.virtuals.patch(desk.id, VirtualChanges(config=at_once))
    room.core.virtuals.set_effect(STRIP, "single_color", cfg(BLUE))
    room.draw(0.2)
    assert set(room.levels()) == {1}


@pytest.mark.parametrize("on", [False, True])
def test_a_switch_of_no_time_is_over_with_its_first_frame(on: bool) -> None:
    switching = Switching(0.5, 0, on=on, first_step_s=0.1)
    switching.take_step(now=1.0)
    assert switching.level == on


def test_a_temporary_effect_on_a_light_that_fades_in_shows_at_once(
    room: Room,
) -> None:
    room.switch(False)
    room.draw(1)
    room.switch(True)
    room.draw(FADE_S / 4)
    room.levels()
    room.core.virtuals.set_effect(STRIP, "single_color", cfg(BLUE), fallback=30)
    room.draw(0.2)
    assert set(room.levels()) == {1}


def test_a_temporary_effect_on_a_light_that_a_span_leaves(room: Room) -> None:
    """The span is off: its LEDs aren't its own any more while it fades out."""
    room.add_device("desk")
    own = room.add_light("desk", ["desk", 0, 3, False])
    own.is_device = DeviceId("desk")
    span = room.add_light("span", ["lamp", 0, 3, False], ["desk", 0, 3, False])
    set_transition(room)
    room.core.virtuals.set_active(span.id, True)
    room.draw(1)
    assert own.streaming and not own.active
    room.core.virtuals.set_active(span.id, False)
    room.draw(FADE_S / 4)

    room.core.virtuals.set_effect(own.id, "single_color", cfg(BLUE), fallback=30)

    room.draw(0.2)
    assert own.active and room.sent["desk"][-1][:, 2].all()


def test_what_follows_from_the_switch_is_told_at_the_end(room: Room) -> None:
    """Such as that LedFx doesn't light a WLED any more: DerivedChanges looks again
    after a VirtualPauseEvent."""
    told: list[bool] = []

    def look(event: object) -> None:
        if isinstance(event, VirtualPauseEvent):
            told.append(strip_of(room).runs)

    room.core.events.fire_event.side_effect = look
    room.switch(False)
    room.draw(1)
    assert told == [True, False]


async def test_black_arrives_also_when_the_device_opens_its_output_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    receiver = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    receiver.bind(("127.0.0.1", 0))
    receiver.setblocking(False)
    core = install_virtuals(fake_ledfx({"flush_on_deactivate": True}))
    core.loop = asyncio.get_running_loop()
    core.drawing = Drawing()
    real_devices(core)
    device = core.devices.create(
        id="lamp",
        type="udp",
        config={
            "name": "lamp",
            "ip_address": "127.0.0.1",
            "port": receiver.getsockname()[1],
            "pixel_count": 4,
            "udp_packet_type": "DRGB",
            "minimise_traffic": False,
        },
        context=context_of_core(core),
    )
    light = add_virtual(core, STRIP, STRIP, [["lamp", 0, 3, False]], effect=RED)
    packets: list[bytes] = []

    async def receive_until(is_it: Callable[[], bool]) -> None:
        async with asyncio.timeout(10):
            while not is_it():
                with contextlib.suppress(BlockingIOError):
                    while True:
                        packets.append(receiver.recv(2000))
                await asyncio.sleep(0.005)

    try:
        await receive_until(lambda: bool(packets) and max(packets[-1][2:]) == 255)
        light.take_transition("Add", 1)
        core.virtuals.set_active(STRIP, False)
        await receive_until(lambda: max(packets[-1][2:]) < 200)

        device.update_config({"pixel_count": 3})
        core.virtuals.fit_to_device(DeviceId("lamp"))

        await receive_until(lambda: not light.runs and not any(packets[-1][2:]))
        assert len(packets[-1]) == 2 + 3 * 3
    finally:
        core.virtuals.clear_all_effects()
        await device.async_shutdown()
        stop_virtuals(core)
        assert core.drawing.stop(5)
        receiver.close()


def test_the_previews_keep_the_picture(room: Room) -> None:
    shown: list[float] = []

    def look(_kind: object, _id: str, pixels: Frame, _rows: int) -> None:
        shown.append(float(pixels.max()) / 255)

    room.core.preview_sampler.submit.side_effect = look
    room.switch(False)
    room.draw(1)

    assert set(shown) == {1} and room.levels()[-1] == 0


def test_a_slow_light_fades_in_its_time_too(room: Room) -> None:
    set_transition(room, seconds=1)
    for on in (False, True):
        room.switch(on)
        for _ in range(12):
            room.loop.advance(0.1)
            strip_of(room).draw_frame()
        levels = room.levels()
        steps = np.abs(np.diff([not on, *levels]))
        assert steps.max() < 0.11 and levels[-1] == on
        assert len(set(levels)) > 8


def test_once_it_is_dark_it_draws_nothing_that_the_loop_would_wait_for(
    room: Room,
) -> None:
    room.switch(False)
    for _ in range(40):  # the loop runs nothing meanwhile
        room.loop._now += FRAME_S
        strip_of(room).draw_frame()
    levels = room.levels()
    assert levels.count(0) == 1 and levels[-1] == 0
    room.loop.run_ready()
    assert not strip_of(room).runs


def test_a_light_that_shows_a_temporary_effect_is_off_at_once(room: Room) -> None:
    """As each change of such an effect: it cuts."""
    room.core.virtuals.set_effect(STRIP, "single_color", cfg(BLUE), fallback=30)
    room.draw(1)
    room.switch(False)
    assert not strip_of(room).runs


def test_a_displaced_light_comes_back_on_leds_that_fade_out(room: Room) -> None:
    """The one that fades is off: it keeps nobody from running."""
    left = room.add_light(LEFT, ["lamp", 0, 1, False])
    room.switch(True)
    room.draw(1)
    room.core.virtuals.set_effect(LEFT, "single_color", cfg(BLUE))
    room.core.virtuals.set_effect(STRIP, "single_color", cfg(BLUE), fallback=30)
    assert not left.active
    room.core.virtuals.set_effect(STRIP, "single_color", cfg(BLUE))
    room.draw(1)
    room.switch(False)
    room.draw(FADE_S / 4)

    room.core.virtuals.run_again(left)

    assert left.active and not strip_of(room).runs
