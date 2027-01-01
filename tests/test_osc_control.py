"""What OSC messages do with the lights, and what LedFx keeps of them."""

import asyncio
import logging
from collections.abc import AsyncIterator
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from ledfx.actions import (
    Action,
    Brightness,
    LightsOff,
    NextScene,
    PressPad,
    StartScene,
)
from ledfx.configuration.models import IntegrationEntry
from ledfx.errors import InUse, NotFound, SafeMode
from ledfx.integrations import IntegrationManager, osc_control
from ledfx.integrations.osc_control import (
    MAX_KEPT,
    HeardMessage,
    OSCControl,
    OscMappingSettings,
    Outcome,
)
from ledfx.messages import BadValue
from ledfx.osc_messages import OscMessage
from tests.test_utilities.clock import HandClock
from tests.test_utilities.controlled_core import PAD_SET, controlled_core
from tests.test_utilities.sentences import key_of, refused_with
from tests.test_utilities.virtuals_core import deliver_events, enter_safe_mode
from tests.test_utilities.waiting import until

OSC = "int_0sc0000000"
LIGHTS_OFF = LightsOff(type="lights_off")
ALL_LIGHTS = Brightness(type="brightness")


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> HandClock:
    clock = HandClock()
    monkeypatch.setattr(osc_control, "time", clock)
    return clock


@pytest.fixture
async def ledfx(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    monkeypatch.setattr(osc_control, "PRESS_PAUSE", 0.0)
    monkeypatch.setattr(osc_control, "FADER_PAUSE", 0.0)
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
def osc(ledfx: MagicMock, clock: HandClock) -> OSCControl:
    return osc_of(ledfx)


async def send(osc: OSCControl, name: str, *values: float | None) -> None:
    """Each of them, and wait until what it does is done."""
    for value in values:
        osc.take(OscMessage(name, value))
        await until(lambda: not osc.is_working())


def heard(osc: OSCControl, name: str) -> HeardMessage:
    (message,) = [m for m in osc.live().messages if m.name == name]
    return message


# ---- buttons ----


async def test_a_press_does_it_and_a_0_does_not(
    ledfx: MagicMock, osc: OSCControl
) -> None:
    osc.create_mapping("/off", LIGHTS_OFF)
    await send(osc, "/off", 1.0)
    assert ledfx.devices.lights_off
    await send(osc, "/off", 0.0)
    assert ledfx.devices.lights_off
    await send(osc, "/off", 1.0)
    assert not ledfx.devices.lights_off


async def test_a_message_without_a_value_is_always_a_press(
    ledfx: MagicMock, osc: OSCControl
) -> None:
    osc.create_mapping("/off", LIGHTS_OFF)
    for off in (True, False, True):
        await send(osc, "/off", None)
        assert ledfx.devices.lights_off is off


async def test_a_repeat_is_no_second_press(
    ledfx: MagicMock, osc: OSCControl, clock: HandClock
) -> None:
    osc.create_mapping("/off", LIGHTS_OFF)
    for _ in range(10):  # a desk that says all it has, again and again
        await send(osc, "/off", 1.0)
        clock.now += 0.4
    assert ledfx.devices.lights_off

    clock.now += 0.2  # QLab sends no 0: the same cue once more
    await send(osc, "/off", 1.0)
    assert not ledfx.devices.lights_off


async def test_a_pad_that_feels_how_hard_it_is_pressed_presses_once(
    ledfx: MagicMock, osc: OSCControl, clock: HandClock
) -> None:
    osc.create_mapping("/off", LIGHTS_OFF)
    for force in (0.2, 0.7, 0.4, 0.0):
        await send(osc, "/off", force)
        clock.now += 0.01
    assert ledfx.devices.lights_off


async def test_a_button_that_is_held_while_it_is_set_up_is_not_pressed(
    ledfx: MagicMock, osc: OSCControl, clock: HandClock
) -> None:
    await send(osc, "/off", 1.0)
    clock.now += 0.02
    osc.create_mapping("/off", LIGHTS_OFF)
    await send(osc, "/off", 1.0)
    assert not ledfx.devices.lights_off


async def test_a_press_is_left_out_while_the_last_one_is_at_work(
    ledfx: MagicMock, osc: OSCControl
) -> None:
    osc.create_mapping("/off", LIGHTS_OFF)
    for _ in range(2):  # the second would switch them on again
        osc.take(OscMessage("/off", None))
    await until(lambda: not osc.is_working())
    assert ledfx.devices.lights_off


async def test_the_last_state_of_a_button_counts(
    ledfx: MagicMock, osc: OSCControl
) -> None:
    """All of it in one packet."""
    osc.create_mapping("/off", LightsOff(type="lights_off", when_pressed="follow"))
    for value in (1.0, 0.0, 1.0, 0.0):
        osc.take(OscMessage("/off", value))
    await until(lambda: not osc.is_working())
    assert not ledfx.devices.lights_off
    for value in (1.0, 0.0, 1.0):
        osc.take(OscMessage("/off", value))
    await until(lambda: not osc.is_working())
    assert ledfx.devices.lights_off


@pytest.mark.parametrize("how", ["changed", "switched off", "removed", "stopped"])
async def test_a_button_that_is_gone_is_not_held(
    ledfx: MagicMock, osc: OSCControl, how: str
) -> None:
    follow = PressPad(
        type="press_pad", pad_set_id=PAD_SET, pad_index=1, when_pressed="follow"
    )
    mapping = osc.create_mapping("/pad", follow)
    await send(osc, "/pad", 1.0)
    assert ledfx.venues.active_pad(PAD_SET) == 1

    match how:
        case "changed":
            osc.update_mapping(mapping.model_copy(update={"action": LIGHTS_OFF}))
        case "switched off":
            osc.update_mapping(mapping.model_copy(update={"active": False}))
        case "removed":
            osc.remove_mapping(mapping.id)
        case _:
            await osc.deactivate_and_wait()
    assert ledfx.venues.active_pad(PAD_SET) is None


# ---- faders ----


@pytest.mark.parametrize(
    ("dark_at", "full_at", "sent", "share"),
    [
        (0, 1, 0.25, 0.25),
        (0, 100, 50, 0.5),
        (0, 127, 200, 1),
        (20, 120, 0, 0),
        (1, 0, 0.25, 0.75),
        (100, 0, 100, 0),
    ],
)
async def test_the_range_of_a_fader(
    ledfx: MagicMock,
    osc: OSCControl,
    dark_at: float,
    full_at: float,
    sent: float,
    share: float,
) -> None:
    osc.create_mapping("/fader", ALL_LIGHTS, dark_at=dark_at, full_at=full_at)
    await send(osc, "/fader", sent)
    assert ledfx.config.global_brightness == pytest.approx(share)


async def test_only_the_newest_value_of_a_fader_waits(
    ledfx: MagicMock, osc: OSCControl, monkeypatch: pytest.MonkeyPatch
) -> None:
    update = MagicMock(wraps=ledfx.settings.update)
    monkeypatch.setattr(ledfx.settings, "update", update)
    osc.create_mapping("/fader", ALL_LIGHTS)
    for step in range(200):
        osc.take(OscMessage("/fader", step / 199))
        if step == 100:
            await asyncio.sleep(0)
    await until(lambda: not osc.is_working())
    assert update.call_count == 2
    assert ledfx.config.global_brightness == 1


async def test_a_fader_that_repeats_itself_lets_others_change_it(
    ledfx: MagicMock, osc: OSCControl, clock: HandClock
) -> None:
    osc.create_mapping("/fader", ALL_LIGHTS)
    await send(osc, "/fader", 0.5)
    ledfx.settings.update({"global_brightness": 0.9})  # on the page
    for _ in range(5):
        clock.now += 0.1
        await send(osc, "/fader", 0.5)
    assert ledfx.config.global_brightness == 0.9

    clock.now += 1  # a cue that is sent again
    await send(osc, "/fader", 0.5)
    assert ledfx.config.global_brightness == 0.5


async def test_an_old_value_does_not_wait_until_it_is_on_again(
    ledfx: MagicMock, osc: OSCControl
) -> None:
    osc.create_mapping("/fader", ALL_LIGHTS)
    osc.take(OscMessage("/fader", 0.1))
    osc.take(OscMessage("/fader", 0.2))  # waits for the first one
    await osc.deactivate_and_wait()
    await send(osc, "/fader", 0.9)
    assert ledfx.config.global_brightness == 0.9


async def test_a_press_is_nothing_for_a_fader(
    ledfx: MagicMock, osc: OSCControl
) -> None:
    osc.create_mapping("/fader", ALL_LIGHTS)
    await send(osc, "/fader", None)
    assert ledfx.config.global_brightness == 1
    assert heard(osc, "/fader").outcome == Outcome.NOTHING


# ---- what one sees of it ----


async def test_what_came_of_a_message(osc: OSCControl) -> None:
    await send(osc, "/off", 1.0, 0.0)
    assert heard(osc, "/off")[:3] == ("/off", 0.0, 2)
    assert heard(osc, "/off").outcome == Outcome.NOT_SET_UP

    mapping = osc.create_mapping("/off", LIGHTS_OFF)
    assert heard(osc, "/off").outcome == Outcome.NOTHING
    await send(osc, "/off", 1.0, 0.0)
    assert heard(osc, "/off").outcome == Outcome.DONE
    osc.update_mapping(mapping.model_copy(update={"active": False}))
    await send(osc, "/off", 1.0)
    assert heard(osc, "/off").outcome == Outcome.SWITCHED_OFF


@pytest.mark.parametrize(
    ("action", "key"),
    [
        (StartScene(type="start_scene", scene_id="gone"), "scene_not_found"),
        (NextScene(type="next_scene"), "no_playlist_playing"),
    ],
)
async def test_why_a_message_did_nothing(
    osc: OSCControl, caplog: pytest.LogCaptureFixture, action: Action, key: str
) -> None:
    osc.create_mapping("/go", action)
    await send(osc, "/go", 1.0, 0.0)
    message = heard(osc, "/go")
    assert (message.outcome, key_of(message.why)) == (Outcome.FAILED, key)
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


async def test_safe_mode_is_a_reason_too(ledfx: MagicMock, osc: OSCControl) -> None:
    osc.create_mapping("/fader", ALL_LIGHTS)
    enter_safe_mode(ledfx)
    await send(osc, "/fader", 0.5)
    assert key_of(heard(osc, "/fader").why) == "safe_mode_saves_nothing"


async def test_an_error_of_ledfx_is_told_and_the_next_press_works(
    ledfx: MagicMock, osc: OSCControl, monkeypatch: pytest.MonkeyPatch
) -> None:
    osc.create_mapping("/go", StartScene(type="start_scene", scene_id="red"))
    with monkeypatch.context() as broken:
        broken.setattr(ledfx.scenes, "start", MagicMock(side_effect=ValueError))
        await send(osc, "/go", None)
    assert key_of(heard(osc, "/go").why) == "osc_action_failed"
    await send(osc, "/go", None)
    assert heard(osc, "/go").outcome == Outcome.DONE


async def test_the_newest_messages_are_kept(osc: OSCControl) -> None:
    osc.create_mapping("/mine", LIGHTS_OFF)
    await send(osc, "/mine", 0.0)
    for number in range(MAX_KEPT + 50):
        osc.take(OscMessage(f"/{number}", 1.0))
    names = [message.name for message in osc.live().messages]
    assert len(names) == MAX_KEPT
    assert names[0] == f"/{MAX_KEPT + 49}"
    assert names[-1] == "/mine"


# ---- the mappings ----


def test_a_message_has_nothing_that_cannot_be_seen() -> None:
    """Such a message can't come."""
    settings = OscMappingSettings.model_validate(
        {"message": "/go\u200f\n on \u200e", "action": {"type": "lights_off"}}
    )
    assert settings.message == "/go on"


async def test_a_message_does_one_thing(osc: OSCControl) -> None:
    first = osc.create_mapping("/off", LIGHTS_OFF)
    second = osc.create_mapping("/fader", ALL_LIGHTS)
    with refused_with(InUse, "osc_message_taken"):
        osc.create_mapping("/off", ALL_LIGHTS)
    with refused_with(InUse, "osc_message_taken"):
        osc.update_mapping(second.model_copy(update={"message": "/off"}))
    osc.update_mapping(first.model_copy(update={"active": False}))  # its own
    assert [mapping.message for mapping in osc.mappings()] == ["/off", "/fader"]


async def test_a_mapping_with_another_message(
    ledfx: MagicMock, osc: OSCControl
) -> None:
    mapping = osc.create_mapping("/off", LIGHTS_OFF)
    osc.update_mapping(mapping.model_copy(update={"message": "/dark"}))
    await send(osc, "/off", 1.0)
    assert not ledfx.devices.lights_off
    await send(osc, "/dark", 1.0)
    assert ledfx.devices.lights_off


async def test_a_range_has_two_ends(osc: OSCControl) -> None:
    with pytest.raises(ValidationError) as refused:
        osc.create_mapping("/fader", ALL_LIGHTS, dark_at=1, full_at=1)
    (error,) = refused.value.errors()
    why = error.get("ctx", {}).get("error")
    assert isinstance(why, BadValue)
    assert key_of(why.told) == "osc_fader_without_a_range"


async def test_mappings_are_stored(ledfx: MagicMock, osc: OSCControl) -> None:
    mapping = osc.create_mapping("/fader", ALL_LIGHTS, full_at=100)
    entry = ledfx.config.integrations[0]
    assert entry.data == {"mappings": [mapping.model_dump(mode="json")]}

    ledfx.integrations = IntegrationManager(ledfx)
    ledfx.integrations.create_from_config(ledfx.config.integrations)
    assert osc_of(ledfx).mappings() == [mapping]

    osc_of(ledfx).remove_mapping(mapping.id)
    assert entry.data == {"mappings": []}


async def test_what_cannot_be_read_stays_in_the_file(ledfx: MagicMock) -> None:
    """Of a later LedFx, say."""
    later = {"id": "osc_0000000001", "message": "/x", "action": {"type": "sing"}}
    entry = ledfx.config.integrations[0]
    entry.data = {"mappings": [later]}
    ledfx.integrations = IntegrationManager(ledfx)
    ledfx.integrations.create_from_config(ledfx.config.integrations)
    osc = osc_of(ledfx)
    assert osc.mappings() == []
    mapping = osc.create_mapping("/off", LIGHTS_OFF)
    assert entry.data == {"mappings": [mapping.model_dump(mode="json"), later]}


async def test_changes_that_are_refused(ledfx: MagicMock, osc: OSCControl) -> None:
    mapping = osc.create_mapping("/off", LIGHTS_OFF)
    gone = mapping.model_copy(update={"id": "osc_0000000000"})
    with pytest.raises(NotFound):
        osc.update_mapping(gone)
    with pytest.raises(NotFound):
        osc.remove_mapping(gone.id)
    enter_safe_mode(ledfx)
    with pytest.raises(SafeMode):
        osc.create_mapping("/b", LIGHTS_OFF)
    with pytest.raises(SafeMode):
        osc.update_mapping(mapping)
    with pytest.raises(SafeMode):
        osc.remove_mapping(mapping.id)


async def test_the_log_has_nothing_of_a_message(
    ledfx: MagicMock, osc: OSCControl, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    osc.create_mapping("/secret", StartScene(type="start_scene", scene_id="gone"))
    await send(osc, "/secret", 0.424242, 0.0)
    await send(osc, "/secret/too", 0.424242)
    osc.read_udp(b"/secret packet")
    await osc.deactivate_and_wait()
    assert "secret" not in caplog.text
    assert "4242" not in caplog.text
