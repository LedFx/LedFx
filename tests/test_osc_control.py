"""What OSC messages do with the lights, and what LedFx keeps of them."""

import asyncio
import logging
from collections.abc import AsyncIterator
from unittest.mock import MagicMock

import pytest

from ledfx.actions import (
    Action,
    Brightness,
    EffectSlider,
    LightsOff,
    NextScene,
    Outcome,
    PressPad,
    Result,
    StartScene,
)
from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import IntegrationEntry
from ledfx.controls import controls
from ledfx.integrations import IntegrationManager, osc_control
from ledfx.integrations.osc_control import (
    MAX_KEPT,
    HeardMessage,
    OSCControl,
)
from ledfx.osc_messages import OscMessage
from tests.test_utilities.buttons_and_faders import change, set_up
from tests.test_utilities.clock import HandClock
from tests.test_utilities.controlled_core import PAD_SET, controlled_core
from tests.test_utilities.sentences import key_of
from tests.test_utilities.virtuals_core import cfg, deliver_events, enter_safe_mode
from tests.test_utilities.waiting import until

OSC = "int_0sc0000000"
LIGHTS_OFF = LightsOff(type="lights_off")
ALL_LIGHTS = Brightness(type="brightness")
BIRD = VirtualId("dj bird")


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> HandClock:
    clock = HandClock()
    monkeypatch.setattr(osc_control, "time", clock)
    return clock


@pytest.fixture
async def ledfx(
    monkeypatch: pytest.MonkeyPatch, clock: HandClock
) -> AsyncIterator[MagicMock]:
    monkeypatch.setattr(controls, "PRESS_PAUSE", 0.0)
    monkeypatch.setattr(controls, "FADER_PAUSE", 0.0)
    for core in controlled_core(monkeypatch):
        deliver_events(core)
        core.config.integrations.append(IntegrationEntry(id=OSC, type="osc_control"))
        core.integrations = IntegrationManager(core)
        core.integrations.create_from_config(core.config.integrations)
        yield core
        await osc_of(core).deactivate_and_wait()


def osc_of(core: MagicMock) -> OSCControl:
    return core.integrations.get_of_type(OSC, OSCControl)


@pytest.fixture
def osc(ledfx: MagicMock) -> OSCControl:
    return osc_of(ledfx)


async def send(ledfx: MagicMock, name: str, *values: float | None) -> None:
    """Each of them, and wait until what it does is done."""
    for value in values:
        osc_of(ledfx).take(OscMessage(name, value))
        await until(lambda: not ledfx.controls.is_working())


def heard(ledfx: MagicMock, name: str) -> HeardMessage:
    (message,) = [m for m in osc_of(ledfx).live().messages if m.name == name]
    return message


def result(ledfx: MagicMock, name: str) -> Result:
    return heard(ledfx, name).did.result


# ---- buttons ----


async def test_a_press_does_it_and_a_0_does_not(ledfx: MagicMock) -> None:
    set_up(ledfx, "/off", LIGHTS_OFF)
    await send(ledfx, "/off", 1.0)
    assert ledfx.devices.lights_off
    await send(ledfx, "/off", 0.0)
    assert ledfx.devices.lights_off
    await send(ledfx, "/off", 1.0)
    assert not ledfx.devices.lights_off


async def test_a_message_without_a_value_is_always_a_press(ledfx: MagicMock) -> None:
    set_up(ledfx, "/off", LIGHTS_OFF)
    for off in (True, False, True):
        await send(ledfx, "/off", None)
        assert ledfx.devices.lights_off is off


async def test_a_repeat_is_no_second_press(ledfx: MagicMock, clock: HandClock) -> None:
    set_up(ledfx, "/off", LIGHTS_OFF)
    for _ in range(10):  # a desk that says all it has, again and again
        await send(ledfx, "/off", 1.0)
        clock.now += 0.4
    assert ledfx.devices.lights_off

    clock.now += 0.2  # QLab sends no 0: the same cue once more
    await send(ledfx, "/off", 1.0)
    assert not ledfx.devices.lights_off


async def test_a_pad_that_feels_how_hard_it_is_pressed_presses_once(
    ledfx: MagicMock, clock: HandClock
) -> None:
    set_up(ledfx, "/off", LIGHTS_OFF)
    for force in (0.2, 0.7, 0.4, 0.0):
        await send(ledfx, "/off", force)
        clock.now += 0.01
    assert ledfx.devices.lights_off


async def test_a_button_that_is_held_while_it_is_set_up_is_not_pressed(
    ledfx: MagicMock, clock: HandClock
) -> None:
    await send(ledfx, "/off", 1.0)
    clock.now += 0.02
    set_up(ledfx, "/off", LIGHTS_OFF)
    await send(ledfx, "/off", 1.0)
    assert not ledfx.devices.lights_off


async def test_a_press_is_left_out_while_the_last_one_is_at_work(
    ledfx: MagicMock, osc: OSCControl
) -> None:
    set_up(ledfx, "/off", LIGHTS_OFF)
    for _ in range(2):  # the second would switch them on again
        osc.take(OscMessage("/off", None))
    await until(lambda: not ledfx.controls.is_working())
    assert ledfx.devices.lights_off


async def test_the_last_state_of_a_button_counts(
    ledfx: MagicMock, osc: OSCControl
) -> None:
    """All of it in one packet."""
    set_up(ledfx, "/off", LightsOff(type="lights_off", when_pressed="follow"))
    for value in (1.0, 0.0, 1.0, 0.0):
        osc.take(OscMessage("/off", value))
    await until(lambda: not ledfx.controls.is_working())
    assert not ledfx.devices.lights_off
    for value in (1.0, 0.0, 1.0):
        osc.take(OscMessage("/off", value))
    await until(lambda: not ledfx.controls.is_working())
    assert ledfx.devices.lights_off


@pytest.mark.parametrize("how", ["changed", "switched off", "removed", "stopped"])
async def test_a_button_that_is_gone_is_not_held(
    ledfx: MagicMock, osc: OSCControl, how: str
) -> None:
    follow = PressPad(
        type="press_pad", pad_set_id=PAD_SET, pad_index=1, when_pressed="follow"
    )
    mapping = set_up(ledfx, "/pad", follow)
    await send(ledfx, "/pad", 1.0)
    assert ledfx.venues.active_pad(PAD_SET) == 1

    match how:
        case "changed":
            change(ledfx, mapping, action=LIGHTS_OFF)
        case "switched off":
            change(ledfx, mapping, active=False)
        case "removed":
            ledfx.controls.remove(mapping.id)
        case _:
            await osc.deactivate_and_wait()
    assert ledfx.venues.active_pad(PAD_SET) is None


# ---- faders ----


async def test_only_the_newest_value_of_a_fader_waits(
    ledfx: MagicMock, osc: OSCControl, monkeypatch: pytest.MonkeyPatch
) -> None:
    update = MagicMock(wraps=ledfx.settings.update)
    monkeypatch.setattr(ledfx.settings, "update", update)
    set_up(ledfx, "/fader", ALL_LIGHTS)
    for step in range(200):
        osc.take(OscMessage("/fader", step / 199))
        if step == 100:
            await asyncio.sleep(0)
    await until(lambda: not ledfx.controls.is_working())
    assert update.call_count == 2
    assert ledfx.config.global_brightness == 1


async def test_a_fader_moves_a_slider_of_an_effect(ledfx: MagicMock) -> None:
    speed = EffectSlider(type="effect_slider", virtual_id=BIRD, setting="speed")
    set_up(ledfx, "/fader", speed, sends_at_top=255)
    await send(ledfx, "/fader", 255)
    assert key_of(result(ledfx, "/fader").why) == "light_without_effect"

    ledfx.virtuals.set_effect(BIRD, "scan", cfg({}))
    await send(ledfx, "/fader", 51)
    assert result(ledfx, "/fader").outcome == Outcome.DONE
    effect = ledfx.virtuals.get_or_raise(BIRD).running_effect
    assert effect.config.speed == pytest.approx(20)


async def test_a_fader_that_repeats_itself_lets_others_change_it(
    ledfx: MagicMock, clock: HandClock
) -> None:
    set_up(ledfx, "/fader", ALL_LIGHTS)
    await send(ledfx, "/fader", 0.5)
    ledfx.settings.update({"global_brightness": 0.9})  # on the page
    for _ in range(5):
        clock.now += 0.1
        await send(ledfx, "/fader", 0.5)
    assert ledfx.config.global_brightness == 0.9

    clock.now += 1  # a cue that is sent again
    await send(ledfx, "/fader", 0.5)
    assert ledfx.config.global_brightness == 0.5


async def test_an_old_value_does_not_wait_until_it_is_on_again(
    ledfx: MagicMock, osc: OSCControl
) -> None:
    set_up(ledfx, "/fader", ALL_LIGHTS)
    osc.take(OscMessage("/fader", 0.1))
    osc.take(OscMessage("/fader", 0.2))  # waits for the first one
    await osc.deactivate_and_wait()
    await send(ledfx, "/fader", 0.9)
    assert ledfx.config.global_brightness == 0.9


async def test_a_press_is_nothing_for_a_fader(ledfx: MagicMock) -> None:
    set_up(ledfx, "/fader", ALL_LIGHTS)
    await send(ledfx, "/fader", None)
    assert ledfx.config.global_brightness == 1
    assert result(ledfx, "/fader").outcome == Outcome.NOTHING


# ---- what one sees of it ----


async def test_what_came_of_a_message(ledfx: MagicMock) -> None:
    await send(ledfx, "/off", 1.0, 0.0)
    assert heard(ledfx, "/off")[:3] == ("/off", 0.0, 2)
    assert result(ledfx, "/off").outcome == Outcome.NOT_SET_UP

    mapping = set_up(ledfx, "/off", LIGHTS_OFF)
    assert result(ledfx, "/off").outcome == Outcome.NOTHING
    await send(ledfx, "/off", 1.0, 0.0)
    assert result(ledfx, "/off").outcome == Outcome.DONE
    change(ledfx, mapping, active=False)
    await send(ledfx, "/off", 1.0)
    assert result(ledfx, "/off").outcome == Outcome.SWITCHED_OFF


@pytest.mark.parametrize(
    ("action", "key"),
    [
        (StartScene(type="start_scene", scene_id="gone"), "scene_not_found"),
        (NextScene(type="next_scene"), "no_playlist_playing"),
    ],
)
async def test_why_a_message_did_nothing(
    ledfx: MagicMock, caplog: pytest.LogCaptureFixture, action: Action, key: str
) -> None:
    set_up(ledfx, "/go", action)
    await send(ledfx, "/go", 1.0, 0.0)
    came = result(ledfx, "/go")
    assert (came.outcome, key_of(came.why)) == (Outcome.FAILED, key)
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


async def test_safe_mode_is_a_reason_too(ledfx: MagicMock) -> None:
    set_up(ledfx, "/fader", ALL_LIGHTS)
    enter_safe_mode(ledfx)
    await send(ledfx, "/fader", 0.5)
    assert key_of(result(ledfx, "/fader").why) == "safe_mode_saves_nothing"


async def test_an_error_of_ledfx_is_told_and_the_next_press_works(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    set_up(ledfx, "/go", StartScene(type="start_scene", scene_id="red"))
    with monkeypatch.context() as broken:
        broken.setattr(ledfx.scenes, "start", MagicMock(side_effect=ValueError))
        await send(ledfx, "/go", None)
    assert key_of(result(ledfx, "/go").why) == "control_action_failed"
    await send(ledfx, "/go", None)
    assert result(ledfx, "/go").outcome == Outcome.DONE


async def test_the_newest_messages_are_kept(ledfx: MagicMock, osc: OSCControl) -> None:
    set_up(ledfx, "/mine", LIGHTS_OFF)
    await send(ledfx, "/mine", 0.0)
    for number in range(MAX_KEPT + 50):
        osc.take(OscMessage(f"/{number}", 1.0))
    names = [message.name for message in osc.live().messages]
    assert len(names) == MAX_KEPT
    assert names[0] == f"/{MAX_KEPT + 49}"
    assert names[-1] == "/mine"


async def test_the_log_has_nothing_of_a_message(
    ledfx: MagicMock, osc: OSCControl, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    set_up(ledfx, "/secret", StartScene(type="start_scene", scene_id="gone"))
    await send(ledfx, "/secret", 0.424242, 0.0)
    await send(ledfx, "/secret/too", 0.424242)
    osc.read_udp(b"/secret packet")
    await osc.deactivate_and_wait()
    assert "secret" not in caplog.text
    assert "4242" not in caplog.text
