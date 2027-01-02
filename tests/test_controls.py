"""The list of what buttons and faders do, for the integrations that hear them."""

import asyncio
import math
from collections.abc import AsyncIterator
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from ledfx.actions import (
    Brightness,
    EffectSlider,
    LightsOff,
    Outcome,
    PressPad,
    StartScene,
)
from ledfx.configuration.fields import VirtualId
from ledfx.controls import controls
from ledfx.controls.controls import Controls
from ledfx.controls.mappings import (
    ControlMappingSettings,
    OscControl,
    OscKey,
)
from ledfx.errors import InUse, NotFound, SafeMode
from ledfx.events import Event, ResourceChangedEvent
from ledfx.messages import BadValue
from tests.test_utilities.buttons_and_faders import change, set_up
from tests.test_utilities.clock import HandClock
from tests.test_utilities.controlled_core import PAD_SET, controlled_core
from tests.test_utilities.sentences import key_of, refused_with
from tests.test_utilities.virtuals_core import (
    cfg,
    deliver_events,
    enter_safe_mode,
)
from tests.test_utilities.waiting import until

PHONE, DESK = "int_ph0ne00000", "int_desk000000"
BIRD, MIRROR = VirtualId("dj bird"), VirtualId("mirror")
LIGHTS_OFF = LightsOff(type="lights_off")
ALL_LIGHTS = Brightness(type="brightness")
SPEED = EffectSlider(type="effect_slider", virtual_id=BIRD, setting="speed")
COUNT = EffectSlider(type="effect_slider", virtual_id=BIRD, setting="count")


@pytest.fixture
async def ledfx(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    monkeypatch.setattr(controls, "PRESS_PAUSE", 0.0)
    monkeypatch.setattr(controls, "FADER_PAUSE", 0.0)
    for core in controlled_core(monkeypatch):
        deliver_events(core)
        yield core
        for source in (PHONE, DESK):
            core.controls.silent(source)


async def send(
    ledfx: MagicMock, name: str, value: float | None, source: str = PHONE
) -> None:
    ledfx.controls.heard(
        OscKey(name), value, last=None, quiet_for=math.inf, source=source
    )
    await until(lambda: not ledfx.controls.is_working())


def started_again(ledfx: MagicMock) -> Controls:
    ledfx.controls = Controls(ledfx)
    return ledfx.controls


# ---- what a fader sends ----


@pytest.mark.parametrize(
    ("sends_at_bottom", "sends_at_top", "sent", "share"),
    [
        (0, 1, 0.25, 0.25),
        (0, 100, 50, 0.5),
        (0, 127, 200, 1),
        (20, 120, 0, 0),
        (1, 0, 0.25, 0.75),
        (100, 0, 100, 0),
    ],
)
def test_the_range_of_a_fader(
    sends_at_bottom: float, sends_at_top: float, sent: float, share: float
) -> None:
    fader = OscControl(
        type="osc",
        message="/fader",
        sends_at_bottom=sends_at_bottom,
        sends_at_top=sends_at_top,
    )
    assert fader.share_at(sent) == pytest.approx(share)


def test_a_range_has_two_ends() -> None:
    with pytest.raises(ValidationError) as refused:
        OscControl(type="osc", message="/fader", sends_at_bottom=1, sends_at_top=1)
    (error,) = refused.value.errors()
    why = error.get("ctx", {}).get("error")
    assert isinstance(why, BadValue)
    assert key_of(why.told) == "osc_fader_without_a_range"


def test_a_message_has_nothing_that_cannot_be_seen() -> None:
    """Such a message can't come."""
    assert OscControl(type="osc", message="/go\u200f\n on \u200e").message == "/go on"


async def test_all_that_a_fader_does_has_one_range(ledfx: MagicMock) -> None:
    first = set_up(ledfx, "/fader", SPEED, sends_at_top=100)
    second = set_up(ledfx, "/fader", COUNT)
    other = set_up(ledfx, "/other", ALL_LIGHTS)
    assert second.control == first.control

    change(
        ledfx, second, control={"type": "osc", "message": "/fader", "sends_at_top": 127}
    )
    get = ledfx.controls.get_or_raise
    assert get(first.id).control.sends_at_top == 127
    assert get(other.id).control.sends_at_top == 1
    stored = [one["control"]["sends_at_top"] for one in ledfx.config.control_mappings]
    assert stored == [127, 127, 1]


# ---- what can be beside what ----


async def test_a_button_does_one_thing(ledfx: MagicMock) -> None:
    button = set_up(ledfx, "/off", LIGHTS_OFF)
    fader = set_up(ledfx, "/fader", ALL_LIGHTS)
    for action in (ALL_LIGHTS, StartScene(type="start_scene", scene_id="red")):
        with refused_with(InUse, "control_taken"):
            set_up(ledfx, "/off", action)
    with refused_with(InUse, "control_taken"):
        change(ledfx, fader, action=LIGHTS_OFF, control=button.control)
    change(ledfx, button, active=False)  # its own
    assert ledfx.controls.mappings() == [
        button.model_copy(update={"active": False}),
        fader,
    ]


async def test_a_fader_does_nothing_twice(ledfx: MagicMock) -> None:
    set_up(ledfx, "/fader", SPEED)
    brightness = set_up(ledfx, "/fader", ALL_LIGHTS)
    set_up(ledfx, "/fader", SPEED.model_copy(update={"effect_type": "scan"}))
    for action in (
        SPEED.model_copy(update={"to_share": 0.5}),
        SPEED.model_copy(update={"effect_type": "scan", "to_share": 0.5}),
        ALL_LIGHTS,
    ):
        with refused_with(InUse, "control_does_that"):
            set_up(ledfx, "/fader", action)
    with refused_with(InUse, "control_does_that"):
        change(ledfx, brightness, action=SPEED)
    assert ledfx.controls.get_or_raise(brightness.id) == brightness


# ---- what each did ----


async def test_what_came_of_each(ledfx: MagicMock) -> None:
    speed = set_up(ledfx, "/fader", SPEED.model_copy(update={"effect_type": "scan"}))
    brightness = set_up(ledfx, "/fader", ALL_LIGHTS)
    key = OscKey("/fader")
    assert ledfx.controls.state(key).result.outcome == Outcome.NOTHING

    await send(ledfx, "/fader", 0.5)
    state = ledfx.controls.state(key)
    assert state.result.outcome == Outcome.DONE
    assert [(row, result.outcome) for row, result in state.by_mapping] == [
        (speed.id, Outcome.NOT_NOW),
        (brightness.id, Outcome.DONE),
    ]

    change(ledfx, brightness, active=False)
    await send(ledfx, "/fader", 0.7)
    state = ledfx.controls.state(key)
    assert state.result.outcome == Outcome.NOT_NOW
    assert state.by_mapping[1][1].outcome == Outcome.SWITCHED_OFF
    assert ledfx.config.global_brightness == 0.5


async def test_only_what_an_integration_heard_ends_with_it(ledfx: MagicMock) -> None:
    follow = PressPad(
        type="press_pad", pad_set_id=PAD_SET, pad_index=1, when_pressed="follow"
    )
    set_up(ledfx, "/pad", follow)
    await send(ledfx, "/pad", 1.0, source=DESK)
    ledfx.controls.silent(PHONE)
    assert ledfx.venues.active_pad(PAD_SET) == 1
    ledfx.controls.silent(DESK)
    assert ledfx.venues.active_pad(PAD_SET) is None


async def test_a_fader_that_moves_much_leaves_time_to_draw(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = HandClock()
    waited: list[float] = []

    async def sleep(seconds: float) -> None:
        waited.append(seconds)

    def moves(_changes: object) -> None:
        clock.now += 0.02

    monkeypatch.setattr(controls.time, "perf_counter", clock)
    monkeypatch.setattr(controls.asyncio, "sleep", sleep)
    monkeypatch.setattr(ledfx.settings, "update", moves)
    set_up(ledfx, "/fader", ALL_LIGHTS)
    ledfx.controls.heard(
        OscKey("/fader"), 0.5, last=None, quiet_for=math.inf, source=PHONE
    )
    work = [task for task in asyncio.all_tasks() if task is not asyncio.current_task()]
    await asyncio.gather(*work)
    assert waited == [pytest.approx(0.02 * controls.WAIT_PER_STEP)]


async def test_faders_that_move_together_take_one_step(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As with a cue: what LedFx spends on them doesn't grow with how many there are."""
    monkeypatch.setattr(controls, "FADER_PAUSE", 10.0)
    ledfx.virtuals.set_effect(BIRD, "scan", cfg({}))
    patch = MagicMock(wraps=ledfx.virtuals.patch_effect)
    monkeypatch.setattr(ledfx.virtuals, "patch_effect", patch)
    for name, action in (("/1", SPEED), ("/2", COUNT), ("/light", ALL_LIGHTS)):
        set_up(ledfx, name, action)

    def move(name: str, value: float) -> None:
        ledfx.controls.heard(
            OscKey(name), value, last=None, quiet_for=math.inf, source=PHONE
        )

    for value in (0.1, 0.5, 1.0):
        move("/1", value)
        move("/2", value)
    await until(lambda: bool(patch.call_args_list))
    patch.assert_called_once()
    assert ledfx.virtuals.get(BIRD).running_effect.config.speed == 100

    # The sliders wait now, and the brightness doesn't wait for them.
    move("/1", 0.0)
    move("/light", 0.25)
    await until(lambda: ledfx.config.global_brightness == 0.25)
    patch.assert_called_once()


# ---- what is stored ----


async def test_it_is_stored(ledfx: MagicMock) -> None:
    mapping = set_up(ledfx, "/fader", SPEED, sends_at_top=100)
    assert ledfx.config.control_mappings == [mapping.model_dump(mode="json")]
    assert started_again(ledfx).mappings() == [mapping]

    ledfx.controls.remove(mapping.id)
    assert ledfx.config.control_mappings == []


async def test_what_cannot_be_read_stays_in_the_file(ledfx: MagicMock) -> None:
    """Of a later LedFx, say."""
    button = {"type": "osc", "message": "/off"}
    later: list[dict[str, object]] = [
        {"id": "ctl_0000000001", "control": button, "action": {"type": "sing"}},
        {
            "id": "ctl_0000000002",
            "control": {"type": "piano", "key": 7},
            "action": {"type": "lights_off"},
        },
    ]
    ledfx.config.control_mappings = list(later)
    started_again(ledfx)
    assert ledfx.controls.mappings() == []
    mapping = set_up(ledfx, "/off", LIGHTS_OFF)
    assert ledfx.config.control_mappings == [mapping.model_dump(mode="json"), *later]


async def test_a_change_to_the_same_writes_nothing(ledfx: MagicMock) -> None:
    mapping = set_up(ledfx, "/off", LIGHTS_OFF)
    ledfx.config_store.request_save.reset_mock()
    change(ledfx, mapping)
    ledfx.config_store.request_save.assert_not_called()


async def test_other_pages_are_told(ledfx: MagicMock) -> None:
    told: list[object] = []

    def note(event: Event) -> None:
        assert isinstance(event, ResourceChangedEvent)
        told.append((event.resource, event.id, event.change))

    ledfx.events.add_listener(note, Event.RESOURCE_CHANGED)
    first = set_up(ledfx, "/fader", SPEED)
    second = set_up(ledfx, "/fader", COUNT)
    await asyncio.sleep(0)
    told.clear()
    change(
        ledfx, second, control={"type": "osc", "message": "/fader", "sends_at_top": 9}
    )
    await asyncio.sleep(0)
    both = sorted([first.id, second.id])
    assert told == [("control_mapping", one, "changed") for one in both]  # its range
    told.clear()
    ledfx.controls.remove(first.id)
    await asyncio.sleep(0)
    assert told == [("control_mapping", first.id, "removed")]


async def test_changes_that_are_refused(ledfx: MagicMock) -> None:
    mapping = set_up(ledfx, "/off", LIGHTS_OFF)
    gone = mapping.model_copy(update={"id": "ctl_0000000000"})
    with pytest.raises(NotFound):
        change(ledfx, gone)
    with pytest.raises(NotFound):
        ledfx.controls.remove(gone.id)
    enter_safe_mode(ledfx)
    with pytest.raises(SafeMode):
        set_up(ledfx, "/b", LIGHTS_OFF)
    with pytest.raises(SafeMode):
        change(ledfx, gone)
    with pytest.raises(SafeMode):
        ledfx.controls.remove(mapping.id)


# ---- what is deleted ----


async def test_what_a_mapping_is_for_can_be_deleted(ledfx: MagicMock) -> None:
    speed = set_up(ledfx, "/a", SPEED)
    brightness = set_up(ledfx, "/b", Brightness(type="brightness", virtual_id=MIRROR))
    everywhere = set_up(ledfx, "/c", ALL_LIGHTS)
    scene = set_up(ledfx, "/d", StartScene(type="start_scene", scene_id="red"))
    both = [BIRD, MIRROR]
    assert ledfx.controls.naming_virtuals(both) == [speed.id, brightness.id]
    assert ledfx.controls.naming_virtuals([MIRROR]) == [brightness.id]
    assert ledfx.controls.naming_scene("red") == [scene.id]
    assert ledfx.controls.naming_scene("blue") == []

    await ledfx.scenes.destroy("red")
    ledfx.virtuals.destroy(BIRD)
    await send(ledfx, "/a", 1.0)
    await send(ledfx, "/d", 1.0)
    for name, why in (("/a", "light_not_found"), ("/d", "scene_not_found")):
        result = ledfx.controls.state(OscKey(name)).result
        assert (result.outcome, key_of(result.why)) == (Outcome.FAILED, why)
    assert ledfx.controls.mappings() == [speed, brightness, everywhere, scene]


def test_settings_have_no_more_than_they_can() -> None:
    with pytest.raises(ValidationError):
        ControlMappingSettings.model_validate(
            {"control": {"type": "osc", "message": "/a"}, "action": {"type": "restart"}}
        )
