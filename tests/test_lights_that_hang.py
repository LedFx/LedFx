"""An effect that hangs holds up its own light only, not the loop: the light takes
a new effect, and LedFx stops (#2721).

Real managers and a real drawing thread. The frame that hangs holds the lock of
its light and of its effect, as in LedFx."""

import asyncio
import gc
import logging
import threading
import time
from collections.abc import AsyncIterator, Iterable, Iterator
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import GlobalEffectUpdate
from ledfx.devices import Device, DeviceManager
from ledfx.drawing import HANG_AFTER_S, Drawn
from ledfx.effect_builder.effect import BuiltEffect
from ledfx.effects import Effect, EffectRegistry
from ledfx.effects.rainbow import RainbowEffect
from ledfx.effects.single_color import SingleColorEffect
from ledfx.errors import Invalid, RefusedSetting
from ledfx.events import Event, Events, LedFxShutdownEvent
from ledfx.virtuals import Virtual, VirtualManager
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.fake_ledfx import core_device_frames, fake_ledfx
from tests.test_utilities.logged import logged
from tests.test_utilities.virtuals_core import (
    add_virtual,
    cfg,
    stop_virtuals,
    temporary_effects_of,
)
from tests.test_utilities.waiting import until

RED, GREEN = [255.0, 0.0, 0.0], [0.0, 255.0, 0.0]
HALF_RED = [127.5, 0.0, 0.0]
STRIP = VirtualId("strip")
# How long a frame or a step may take here before it hangs. What waits for it
# until it ends takes far longer.
HANGS_AFTER_S = 0.6
# So long that it surely hangs: on Windows with Python 3.11, asyncio.sleep may end
# a tick of 16 ms too early.
LONG_ENOUGH_S = HANGS_AFTER_S + 0.1
AT_ONCE_S = 0.45
TICK_S = 0.01


class Hang:
    """A red Single Color at full brightness hangs as it is drawn, until let_go."""

    def __init__(self) -> None:
        self.began = threading.Event()
        self.each_began = threading.Semaphore(0)
        self.let_go = threading.Event()
        self.raises = False
        # A clock that stops while the whole computer stands still, as a virtual one
        # on GitHub did for 4 s. How long LedFx waited shows on it all the same.
        self.clock_s = 0.0
        self.is_over = False

    def run_clock(self) -> None:
        """On a thread of its own."""
        before = time.perf_counter()
        while not self.is_over:
            time.sleep(TICK_S)
            now = time.perf_counter()
            self.clock_s += min(now - before, 2 * TICK_S)
            before = now
            # So that a test of code that waits for the frame fails, and does not hang.
            if self.clock_s > 5:
                self.let_go.set()

    def wait(self) -> None:
        self.began.set()
        self.each_began.release()
        self.let_go.wait(20)
        if self.raises:
            raise ValueError("it broke")


@pytest.fixture
def hang(monkeypatch: pytest.MonkeyPatch) -> Iterator[Hang]:
    hang = Hang()
    draw = SingleColorEffect.render

    def render(self: SingleColorEffect) -> None:
        if self.config.color == "#ff0000" and self.config.brightness == 1.0:
            hang.wait()
        draw(self)

    monkeypatch.setattr(SingleColorEffect, "render", render)
    monkeypatch.setattr("ledfx.virtuals.FRAME_STOP_SECONDS", HANGS_AFTER_S)
    monkeypatch.setattr("ledfx.effects.temporal.STEP_STOP_SECONDS", HANGS_AFTER_S)
    # After thousands of other tests, one collection takes 0.3 s and more. In the
    # middle of a frame it looks like one that hangs.
    gc.collect()
    gc.disable()
    yield hang
    gc.enable()
    hang.let_go.set()


@pytest.fixture
async def core(hang: Hang) -> MagicMock:
    ledfx = fake_ledfx()
    ledfx.preview_sampler.wants.return_value = False
    ledfx.loop = asyncio.get_running_loop()
    ledfx.events = Events(ledfx)
    ledfx.devices = DeviceManager(ledfx, context_of_core(ledfx))
    ledfx.effects = EffectRegistry(ledfx)
    ledfx.virtuals = VirtualManager(ledfx, core_device_frames(ledfx))
    return ledfx


@pytest.fixture(autouse=True)
async def stopped(core: MagicMock, hang: Hang) -> AsyncIterator[None]:
    clock = threading.Thread(target=hang.run_clock)
    clock.start()
    yield
    hang.is_over = True
    clock.join()
    hang.let_go.set()
    stop_virtuals(core)
    assert await asyncio.to_thread(core.drawing.stop, 5)


Frames = list[NDArray[np.float64]]


def strip_of(
    core: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    name: str = "strip",
    **config: object,
) -> tuple[Virtual, Frames]:
    """A light of 10 pixels without an effect, and what its device was sent."""
    device = core.devices.create(
        id=name,
        type="dummy",
        config={"name": name, "pixel_count": 10},
        context=context_of_core(core),
    )
    assert isinstance(device, Device)
    sent: Frames = []

    def flush(data: NDArray[np.float64]) -> None:
        sent.append(data.copy())  # the device uses its buffer again

    monkeypatch.setattr(device, "flush", flush)
    light = add_virtual(core, name, name, [[name, 0, 9, False]], is_device=name)
    if config:
        light.replace_config(light.config.model_copy(update=config))
    return light, sent


def start(core: MagicMock, color: str, **how: float) -> None:
    core.virtuals.set_effect(STRIP, "single_color", cfg({"color": color}), **how)


async def hangs(hang: Hang, *, for_long: bool = True) -> None:
    assert await asyncio.to_thread(hang.began.wait, 5)
    if for_long:
        await asyncio.sleep(LONG_ENOUGH_S)


def ends_once_it_is_waited_for(
    hang: Hang, light: Virtual, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Not before: then nobody would have had to wait."""
    # The frame mustn't seem to hang because the computer stood still.
    monkeypatch.setattr("ledfx.virtuals.FRAME_STOP_SECONDS", 10.0)
    longest_wait = light._longest_wait

    def wait() -> float:
        threading.Timer(0.05, hang.let_go.set).start()
        return longest_wait()

    monkeypatch.setattr(light, "_longest_wait", wait)


def shows(sent: Frames, color: list[float]) -> bool:
    return bool(sent) and sent[-1].tolist() == [color] * 10


async def test_a_light_that_hangs_takes_a_new_effect_at_once(
    core: MagicMock, hang: Hang, monkeypatch: pytest.MonkeyPatch
) -> None:
    light, sent = strip_of(core, monkeypatch)
    start(core, "#ff0000")
    await hangs(hang)
    hung, its_frames = light.active_effect, light._frames
    assert isinstance(hung, Effect) and its_frames is not None

    changed_at = time.perf_counter()
    asked_at = hang.clock_s
    start(core, "#00ff00")
    assert hang.clock_s - asked_at < AT_ONCE_S

    await until(lambda: shows(sent, GREEN))
    assert light.active
    assert core.effects.get(hung.id) is not hung
    assert not any(core.drawing.is_drawn(drawn) for drawn in hung.own_draws)
    assert not hang.let_go.is_set()

    # The frame ends after all: nothing of it is sent, and its effect is stopped.
    assert hung.is_active
    hang.let_go.set()
    await until(lambda: not hung.is_active)
    sent.clear()
    await until(lambda: len(sent) > 3)
    assert all(frame.tolist() == [GREEN] * 10 for frame in sent)
    assert light._left_behind == {}
    assert not core.drawing.is_drawn(its_frames)
    # Nor does it count as a slow frame of the new effect.
    began = [call.args[1] for call in core.frame_timer.drew.call_args_list]
    assert began and min(began) > changed_at


async def test_a_frame_that_has_just_begun_is_waited_for(
    core: MagicMock, hang: Hang, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It may only be slow: then its light goes on as ever."""
    light, _ = strip_of(core, monkeypatch)
    start(core, "#ff0000")
    await hangs(hang, for_long=False)
    lock = light.lock
    ends_once_it_is_waited_for(hang, light, monkeypatch)

    start(core, "#00ff00")

    assert light.lock is lock
    assert light._left_behind == {}


@pytest.mark.parametrize("raises", [False, True])
async def test_nothing_of_a_frame_that_was_left_behind_is_sent(
    core: MagicMock,
    hang: Hang,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    raises: bool,
) -> None:
    light, sent = strip_of(core, monkeypatch)
    start(core, "#ff0000")
    await hangs(hang)
    hung, its_frames = light.active_effect, light._frames
    assert isinstance(hung, Effect) and its_frames is not None
    start(core, "#00ff00")
    await until(lambda: shows(sent, GREEN))

    hang.raises = raises
    hang.let_go.set()
    await until(lambda: not hung.is_active)
    await until(lambda: not core.drawing.is_drawn(its_frames))

    assert not any(frame[:, 0].any() for frame in sent)
    assert logged(caplog, "ledfx.virtuals", logging.ERROR) == []


async def test_a_light_that_hangs_has_no_transition(
    core: MagicMock, hang: Hang, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The new effect would fade in over the one that hangs, and hang too."""
    _, sent = strip_of(core, monkeypatch, transition_mode="Add", transition_time=5.0)
    start(core, "#ff0000")
    await hangs(hang)
    start(core, "#00ff00")
    await until(lambda: shows(sent, GREEN))
    assert not hang.let_go.is_set()


async def test_one_that_hangs_while_it_fades_out_makes_way_too(
    core: MagicMock, hang: Hang, monkeypatch: pytest.MonkeyPatch
) -> None:
    light, sent = strip_of(
        core, monkeypatch, transition_mode="Add", transition_time=5.0
    )
    effect = core.effects.create(
        ledfx=core, type="single_color", config=cfg({"color": "#ff0000"})
    )
    start(core, "#0000ff")
    effect.activate(light)
    with light.lock:
        light._begin_transition(effect, 5.0)
    await hangs(hang)

    asked_at = hang.clock_s
    start(core, "#00ff00")
    assert hang.clock_s - asked_at < AT_ONCE_S
    await until(lambda: shows(sent, GREEN))

    get_pixels = MagicMock(wraps=effect.get_pixels)
    monkeypatch.setattr(effect, "get_pixels", get_pixels)
    hang.let_go.set()
    await until(lambda: not effect.is_active)
    get_pixels.assert_not_called()


async def test_an_effect_that_hangs_can_be_cleared(
    core: MagicMock, hang: Hang, monkeypatch: pytest.MonkeyPatch
) -> None:
    light, sent = strip_of(core, monkeypatch)
    start(core, "#ff0000")
    await hangs(hang)

    asked_at = hang.clock_s
    core.virtuals.clear_effect(STRIP)
    assert hang.clock_s - asked_at < AT_ONCE_S
    assert light.leaving_effect is None  # it would hang as it fades out

    await until(lambda: not light.active)
    assert shows(sent, [0.0, 0.0, 0.0])
    assert not hang.let_go.is_set()
    hang.let_go.set()
    await until(lambda: light._left_behind == {})
    assert shows(sent, [0.0, 0.0, 0.0])


async def test_lights_are_cleared_beside_one_that_hangs(
    core: MagicMock, hang: Hang, monkeypatch: pytest.MonkeyPatch
) -> None:
    light, sent = strip_of(core, monkeypatch)
    start(core, "#ff0000")
    await hangs(hang)
    core.virtuals.clear_all_effects()
    assert shows(sent, [0.0, 0.0, 0.0])
    assert not light.active
    assert not hang.let_go.is_set()


async def test_the_effect_comes_back_after_a_temporary_one_that_hangs(
    core: MagicMock, hang: Hang, monkeypatch: pytest.MonkeyPatch
) -> None:
    light, sent = strip_of(core, monkeypatch)
    start(core, "#00ff00")
    start(core, "#ff0000", fallback=60.0)
    await hangs(hang)
    sent.clear()
    temporary_effects_of(core).end(light)  # as its timer does
    await until(lambda: shows(sent, GREEN))
    assert light.active
    assert not hang.let_go.is_set()


async def test_a_light_that_hangs_shows_a_draft(
    core: MagicMock, hang: Hang, monkeypatch: pytest.MonkeyPatch
) -> None:
    light, sent = strip_of(core, monkeypatch)
    start(core, "#ff0000")
    await hangs(hang)
    hung = light.active_effect
    draft = MagicMock(spec=BuiltEffect, is_active=True, is_dark=False)
    draft.get_pixels.side_effect = lambda: np.zeros((10, 3))

    asked_at = hang.clock_s
    core.virtuals.show_draft(STRIP, draft, MagicMock())
    assert hang.clock_s - asked_at < AT_ONCE_S
    await until(lambda: draft._render.called)

    # The effect is still the light's own: it goes on once its frame has ended.
    hang.let_go.set()
    await until(lambda: light._left_behind == {})
    assert light.active_effect is hung
    assert isinstance(hung, Effect) and hung.is_active
    assert not any(frame.any() for frame in sent), "it was sent over the draft"


async def test_a_frame_that_ends_as_it_is_left_behind_is_no_leak(
    core: MagicMock, hang: Hang, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It ends after the wait for it, and before the light has a new lock."""
    light, _ = strip_of(core, monkeypatch)
    start(core, "#0000ff")
    before = light.active_effect
    assert isinstance(before, Effect)
    core.drawing.remove(light._frames, 5)
    assert not light.lock.locked()

    light._leave_frame_behind().release()
    start(core, "#00ff00")

    await until(lambda: not before.is_active)
    assert light._left_behind == {}


async def test_a_light_that_hangs_again_and_again_is_logged_once(
    core: MagicMock,
    hang: Hang,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """With a whole stack each time. Each effect has new frames."""
    strip_of(core, monkeypatch)
    for _ in range(3):
        hang.began.clear()
        start(core, "#ff0000")
        await hangs(hang)
        await until(lambda: logged(caplog, "ledfx.drawing") != [])
    assert len(logged(caplog, "ledfx.drawing")) == 1


async def test_an_effect_that_two_frames_draw_is_stopped_after_both(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second one waits for the effect's lock, which the first one holds."""
    light, _ = strip_of(core, monkeypatch)
    effect = core.effects.create(ledfx=core, type="single_color", config=cfg({}))
    effect.activate(light)
    first, second = threading.Lock(), threading.Lock()
    light._left_behind = {first: [effect], second: [effect]}
    light._left_frame_ended(first)
    assert effect.is_active
    light._left_frame_ended(second)
    assert not effect.is_active


@pytest.fixture
def steps(monkeypatch: pytest.MonkeyPatch, hang: Hang) -> threading.Semaphore:
    """Each step of a Rainbow hangs. Released once for each that began."""
    began = threading.Semaphore(0)

    def effect_loop(self: RainbowEffect) -> None:
        began.release()
        hang.wait()

    monkeypatch.setattr(RainbowEffect, "effect_loop", effect_loop)
    return began


async def test_a_step_that_hangs_does_not_hold_up_a_new_effect(
    core: MagicMock,
    hang: Hang,
    steps: threading.Semaphore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Without a transition the effect is stopped at once, not once it has faded.
    _, sent = strip_of(core, monkeypatch, transition_time=0.0)
    core.virtuals.set_effect(STRIP, "rainbow", cfg({}))
    assert await asyncio.to_thread(steps.acquire, timeout=5)
    await asyncio.sleep(LONG_ENOUGH_S)

    asked_at = hang.clock_s
    start(core, "#00ff00")
    assert hang.clock_s - asked_at < AT_ONCE_S
    await until(lambda: shows(sent, GREEN))


async def test_a_step_that_was_given_up_on_fails_unseen(
    core: MagicMock,
    hang: Hang,
    steps: threading.Semaphore,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The effect that nobody shows any more lost its pixels under it."""
    light, _ = strip_of(core, monkeypatch, transition_time=0.0)
    core.virtuals.set_effect(STRIP, "rainbow", cfg({}))
    assert await asyncio.to_thread(steps.acquire, timeout=5)
    await asyncio.sleep(LONG_ENOUGH_S)
    rainbow = light.active_effect
    assert isinstance(rainbow, Effect)
    start(core, "#00ff00")
    assert rainbow.pixels is None

    hang.raises = True
    hang.let_go.set()

    (its_steps,) = rainbow.own_draws
    await until(lambda: not core.drawing.is_drawn(its_steps))
    assert logged(caplog, "ledfx.effects.temporal", logging.ERROR) == []


@pytest.mark.parametrize("for_long", [False, True])
async def test_steps_that_hang_are_waited_for_at_the_same_time_at_the_stop(
    core: MagicMock,
    hang: Hang,
    steps: threading.Semaphore,
    monkeypatch: pytest.MonkeyPatch,
    for_long: bool,
) -> None:
    lights = [strip_of(core, monkeypatch, f"strip-{n}") for n in range(8)]
    for light, _ in lights:
        core.virtuals.set_effect(light.id, "rainbow", cfg({}))
    for _ in lights:
        assert await asyncio.to_thread(steps.acquire, timeout=5)
    if for_long:
        await asyncio.sleep(LONG_ENOUGH_S)

    asked_at = hang.clock_s
    core.virtuals._on_shutdown(LedFxShutdownEvent())
    took = hang.clock_s - asked_at

    # Once for all of them, not once for each: that would be 4.8 s.
    assert took < (AT_ONCE_S if for_long else HANGS_AFTER_S + AT_ONCE_S)
    assert not hang.let_go.is_set()
    for light, sent in lights:
        assert not light.active
        assert sent and not sent[-1].any()


async def test_slow_steps_are_waited_for_at_the_same_time_at_the_stop(
    core: MagicMock, hang: Hang, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each ends 0.2 s after LedFx no longer wants it."""
    monkeypatch.setattr("ledfx.virtuals.FRAME_STOP_SECONDS", 3.0)
    monkeypatch.setattr("ledfx.effects.temporal.STEP_STOP_SECONDS", 3.0)
    began = threading.Semaphore(0)
    ends: dict[Drawn, threading.Event] = {}

    def effect_loop(self: RainbowEffect) -> None:
        end = ends.setdefault(self.own_draws[0], threading.Event())
        began.release()
        end.wait(10)

    monkeypatch.setattr(RainbowEffect, "effect_loop", effect_loop)
    for n in range(8):
        light, _ = strip_of(core, monkeypatch, f"strip-{n}")
        core.virtuals.set_effect(light.id, "rainbow", cfg({}))
    for _ in range(8):
        assert await asyncio.to_thread(began.acquire, timeout=5)
    remove_all = core.drawing.remove_all

    def remove(all_drawn: Iterable[Drawn], timeout: float) -> list[Drawn]:
        asked_for = list(all_drawn)
        for drawn in asked_for:
            if drawn in ends:
                threading.Timer(0.2, ends[drawn].set).start()
        return remove_all(asked_for, timeout)

    monkeypatch.setattr(core.drawing, "remove_all", remove)
    asked_at = hang.clock_s
    core.virtuals._on_shutdown(LedFxShutdownEvent())
    assert hang.clock_s - asked_at < 1  # and not eight times 0.2 s


# ---- other settings for an effect that hangs ---------------------------------


def patch(core: MagicMock, **settings: object) -> Virtual:
    return core.virtuals.patch_effect(STRIP, cfg(settings))


async def test_other_settings_start_an_effect_that_hangs_anew(
    core: MagicMock, hang: Hang, monkeypatch: pytest.MonkeyPatch
) -> None:
    light, sent = strip_of(core, monkeypatch)
    start(core, "#ff0000")
    await hangs(hang)
    hung = light.active_effect
    assert isinstance(hung, Effect)

    told = MagicMock()
    core.events.add_listener(told.updated, Event.EFFECT_UPDATED)
    core.events.add_listener(told.set, Event.EFFECT_SET)

    asked_at = hang.clock_s
    patch(core, brightness=0.5)
    assert hang.clock_s - asked_at < AT_ONCE_S

    await until(lambda: shows(sent, HALF_RED))
    assert not hang.let_go.is_set()
    # Nobody chose an effect: QLC+ and a silence scene would act on that.
    told.updated.assert_called_once()
    told.set.assert_not_called()
    # As after any change: the other settings stay, and all of them are stored.
    effect = light.active_effect
    assert isinstance(effect, Effect) and effect is not hung
    assert effect.config.as_dict() == hung.config.as_dict() | {"brightness": 0.5}
    assert core.effects.get(effect.id) is effect
    assert light.entry is not None and light.entry.effect is not None
    assert light.entry.effect.config["brightness"] == 0.5
    assert not effect.runs_unstored


async def test_an_effect_that_does_not_hang_is_changed_as_it_runs(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    light, sent = strip_of(core, monkeypatch)
    start(core, "#00ff00")
    effect = light.active_effect
    patch(core, brightness=0.5)
    assert light.active_effect is effect
    await until(lambda: shows(sent, [0.0, 127.5, 0.0]))


async def test_a_change_waits_for_a_frame_that_has_just_begun(
    core: MagicMock, hang: Hang, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It may only be slow: starting it anew would begin its picture again."""
    light, _ = strip_of(core, monkeypatch)
    start(core, "#ff0000")
    await hangs(hang, for_long=False)
    effect = light.active_effect
    ends_once_it_is_waited_for(hang, light, monkeypatch)
    patch(core, brightness=0.5)
    assert light.active_effect is effect


async def test_a_slow_frame_does_not_start_an_effect_anew(
    core: MagicMock, hang: Hang, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One that takes longer than the drawing thread waits for it, but is within the
    limit of a light."""
    light, _ = strip_of(core, monkeypatch)
    start(core, "#ff0000")
    await hangs(hang, for_long=False)
    await asyncio.sleep(HANG_AFTER_S * 2)
    effect = light.active_effect
    assert isinstance(effect, Effect)
    ends_once_it_is_waited_for(hang, light, monkeypatch)
    patch(core, brightness=0.5)
    assert light.active_effect is effect
    assert effect.config.brightness == 0.5


async def test_an_effect_whose_frame_hangs_in_the_send_is_changed_as_it_runs(
    core: MagicMock, hang: Hang, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The device has the frame: the effect is free."""
    light, sent = strip_of(core, monkeypatch)
    device = core.devices.get("strip")
    send = device.flush

    def hangs_as_it_sends(data: NDArray[np.float64]) -> None:
        hang.wait()
        send(data)

    monkeypatch.setattr(device, "flush", hangs_as_it_sends)
    start(core, "#00ff00")
    await hangs(hang)
    effect = light.active_effect
    assert isinstance(effect, Effect)

    asked_at = hang.clock_s
    patch(core, brightness=0.5)
    assert hang.clock_s - asked_at < AT_ONCE_S

    assert light.active_effect is effect
    assert effect.config.brightness == 0.5
    assert not hang.let_go.is_set()
    hang.let_go.set()
    await until(lambda: shows(sent, [0.0, 127.5, 0.0]))


async def test_an_effect_that_hangs_keeps_its_saved_color(
    core: MagicMock, hang: Hang, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The new one follows it too when it gets another value."""
    light, sent = strip_of(core, monkeypatch)
    saved = core.palette.colors.create("Signal", "#ff0000").id
    start(core, saved)
    await hangs(hang)
    hung = light.active_effect
    patch(core, brightness=0.5)
    effect = light.active_effect
    assert isinstance(effect, Effect) and effect is not hung
    assert effect.uses_palette_entry(saved)
    assert light.entry is not None and light.entry.effect is not None
    assert light.entry.effect.config["color"] == saved

    core.palette.colors.update(saved, value="#00ff00")
    await until(lambda: shows(sent, [0.0, 127.5, 0.0]))


async def test_a_setting_that_is_refused_leaves_the_effect_that_hangs(
    core: MagicMock, hang: Hang, monkeypatch: pytest.MonkeyPatch
) -> None:
    light, _ = strip_of(core, monkeypatch)
    start(core, "#ff0000")
    await hangs(hang)
    hung = light.active_effect
    with pytest.raises(RefusedSetting):
        patch(core, brightness=7)
    assert light.active_effect is hung


async def test_a_light_that_is_off_stays_off(
    core: MagicMock, hang: Hang, monkeypatch: pytest.MonkeyPatch
) -> None:
    light, sent = strip_of(core, monkeypatch)
    start(core, "#ff0000")
    await hangs(hang)
    light.active = False
    sent.clear()
    patch(core, brightness=0.5)
    await asyncio.sleep(0.1)
    assert not light.active
    assert sent == []
    core.virtuals.set_active(STRIP, True)
    await until(lambda: shows(sent, HALF_RED))


async def test_a_temporary_effect_that_hangs_stays_temporary(
    core: MagicMock, hang: Hang, monkeypatch: pytest.MonkeyPatch
) -> None:
    light, sent = strip_of(core, monkeypatch)
    start(core, "#00ff00")
    start(core, "#ff0000", fallback=60.0)
    await hangs(hang)
    patch(core, brightness=0.5)
    await until(lambda: shows(sent, HALF_RED))
    effect = light.active_effect
    assert isinstance(effect, Effect) and effect.runs_unstored
    # Whose end is told by its instance: a text that has scrolled past.
    temporary = temporary_effects_of(core).running_on(light)
    assert temporary is not None and temporary.effect is effect
    temporary_effects_of(core).end(light)  # as its timer does
    await until(lambda: shows(sent, GREEN))


async def test_a_light_that_takes_no_effect_any_more_keeps_no_new_one(
    core: MagicMock, hang: Hang, monkeypatch: pytest.MonkeyPatch
) -> None:
    light, _ = strip_of(core, monkeypatch)
    start(core, "#ff0000")
    await hangs(hang)
    hung = light.active_effect
    light.retire()
    with pytest.raises(Invalid):
        patch(core, brightness=0.5)
    assert light.active_effect is hung
    assert list(core.effects.values()) == [hung]


async def test_other_settings_for_an_effect_that_hangs_under_a_draft(
    core: MagicMock, hang: Hang, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The frames of the draft go on, but the effect is still held."""
    light, _ = strip_of(core, monkeypatch)
    start(core, "#ff0000")
    await hangs(hang)
    hung = light.active_effect
    draft = MagicMock(spec=BuiltEffect, is_active=True, is_dark=False)
    draft.get_pixels.side_effect = lambda: np.zeros((10, 3))
    core.virtuals.show_draft(STRIP, draft, MagicMock())

    asked_at = hang.clock_s
    core.virtuals.apply_global_config(GlobalEffectUpdate(flip=True))
    assert hang.clock_s - asked_at < AT_ONCE_S
    assert light.active_effect is not hung
    assert not hang.let_go.is_set()


async def test_a_change_for_all_lights_does_not_wait_for_one_that_hangs(
    core: MagicMock, hang: Hang, monkeypatch: pytest.MonkeyPatch
) -> None:
    light, sent = strip_of(core, monkeypatch)
    other, others = strip_of(core, monkeypatch, "other")
    start(core, "#ff0000")
    core.virtuals.set_effect(
        VirtualId("other"), "single_color", cfg({"color": "#00ff00"})
    )
    await hangs(hang)

    asked_at = hang.clock_s
    result = core.virtuals.apply_global_config(GlobalEffectUpdate(brightness=0.5))
    assert hang.clock_s - asked_at < AT_ONCE_S

    assert result == (2, 0, 0)
    for changed in (light, other):
        assert changed.entry is not None and changed.entry.effect is not None
        assert changed.entry.effect.config["brightness"] == 0.5
    await until(lambda: shows(sent, HALF_RED))
    await until(lambda: shows(others, [0.0, 127.5, 0.0]))
    assert not hang.let_go.is_set()


async def test_a_new_value_of_a_saved_color_does_not_wait_for_a_light_that_hangs(
    core: MagicMock, hang: Hang, monkeypatch: pytest.MonkeyPatch
) -> None:
    light, _ = strip_of(core, monkeypatch)
    start(core, "#ff0000")
    await hangs(hang)
    hung = light.active_effect
    monkeypatch.setattr(Effect, "uses_palette_entry", MagicMock(return_value=True))

    asked_at = hang.clock_s
    core.virtuals.redraw_users_of("col_1")
    assert hang.clock_s - asked_at < AT_ONCE_S

    assert light.active_effect is not hung
    assert not hang.let_go.is_set()


async def test_a_light_is_deleted_that_an_effect_that_hangs_names(
    core: MagicMock, hang: Hang, monkeypatch: pytest.MonkeyPatch
) -> None:
    light, sent = strip_of(core, monkeypatch)
    start(core, "#ff0000")
    await hangs(hang)
    monkeypatch.setattr(
        "ledfx.virtuals.settings_without_virtual",
        MagicMock(return_value={"brightness": 0.5}),
    )
    core.virtuals._reset_shown_settings_naming(VirtualId("gone"), light)
    await until(lambda: shows(sent, HALF_RED))
    assert not hang.let_go.is_set()


async def test_one_that_hangs_as_it_fades_out_is_left_as_it_is(
    core: MagicMock, hang: Hang, monkeypatch: pytest.MonkeyPatch
) -> None:
    light, _ = strip_of(core, monkeypatch)
    start(core, "#0000ff")
    fading = core.effects.create(
        ledfx=core, type="single_color", config=cfg({"color": "#ff0000"})
    )
    fading.activate(light)
    with light.lock:
        light._begin_transition(fading, 5.0)
    running = light.active_effect
    await hangs(hang)
    assert core.virtuals._change_settings(light, fading, {"speed": 2.0}) is fading
    assert light.active_effect is running
    assert not hang.let_go.is_set()


async def test_many_changes_that_do_not_help_do_not_add_up(
    core: MagicMock, hang: Hang, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Somebody drags a slider, and each new effect hangs as the last one did."""
    monkeypatch.setattr("ledfx.virtuals.FRAME_STOP_SECONDS", 1.0)
    strip_of(core, monkeypatch)
    start(core, "#ff0000")
    asked_at = hang.clock_s
    for speed in range(1, 9):
        assert await asyncio.to_thread(hang.each_began.acquire, timeout=5)
        patch(core, speed=float(speed))
    # A second for the first one, and 0.1 s for each of the others.
    assert hang.clock_s - asked_at < 2.5
    assert not hang.let_go.is_set()


async def test_other_settings_for_an_effect_whose_step_hangs(
    core: MagicMock,
    hang: Hang,
    steps: threading.Semaphore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Its frames go on, but it stands still: with new settings it moves again."""
    light, _ = strip_of(core, monkeypatch)
    core.virtuals.set_effect(STRIP, "rainbow", cfg({}))
    assert await asyncio.to_thread(steps.acquire, timeout=5)
    await asyncio.sleep(LONG_ENOUGH_S)
    hung = light.active_effect
    asked_at = hang.clock_s
    patch(core, speed=2.0)
    assert hang.clock_s - asked_at < AT_ONCE_S
    assert light.active_effect is not hung
    assert await asyncio.to_thread(steps.acquire, timeout=5)
