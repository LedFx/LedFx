"""Channels of a lighting desk that are buttons and faders."""

from collections.abc import AsyncIterator
from unittest.mock import MagicMock

import pytest

from ledfx.actions import (
    Action,
    Brightness,
    EffectSlider,
    LightsOff,
    Outcome,
    PressPad,
)
from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import IntegrationEntry
from ledfx.controls import controls, finding
from ledfx.controls.finding import Used
from ledfx.controls.mappings import ControlMapping, ControlMappingSettings, DmxKey
from ledfx.integrations import IntegrationManager, dmx_input
from ledfx.integrations.dmx_input import (
    MAX_UNMAPPED_UNIVERSES,
    DMXInput,
    compute_dmx_mapped,
)
from tests.test_utilities.clock import HandClock
from tests.test_utilities.controlled_core import PAD_SET, controlled_core
from tests.test_utilities.virtuals_core import cfg, deliver_events
from tests.test_utilities.waiting import until

DESK = "int_desk000000"
BIRD, MIRROR = VirtualId("dj bird"), VirtualId("mirror")
BRIGHTNESS = Brightness(type="brightness", virtual_id=BIRD)
SPEED = EffectSlider(type="effect_slider", virtual_id=BIRD, setting="speed")
ALL_SPEEDS = EffectSlider(type="effect_slider", setting="speed")
OFF_WHILE_HELD = LightsOff(type="lights_off", when_pressed="follow")
OFF = LightsOff(type="lights_off")
PAD = PressPad(type="press_pad", pad_set_id=PAD_SET, pad_index=1)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> HandClock:
    clock = HandClock()
    monkeypatch.setattr(dmx_input, "time", clock)
    return clock


@pytest.fixture
async def ledfx(
    monkeypatch: pytest.MonkeyPatch, clock: HandClock
) -> AsyncIterator[MagicMock]:
    monkeypatch.setattr(controls, "PRESS_PAUSE", 0.0)
    monkeypatch.setattr(controls, "FADER_PAUSE", 0.0)
    for core in controlled_core(monkeypatch):
        deliver_events(core)
        core.config.integrations.append(IntegrationEntry(id=DESK, type="dmx_input"))
        core.integrations = IntegrationManager(core)
        core.integrations.create_from_config(core.config.integrations)
        yield core
        desk_of(core)._release_all()


def desk_of(core: MagicMock) -> DMXInput:
    return core.integrations.get_of_type(DESK, DMXInput)


def set_up(
    core: MagicMock, channel: int, action: Action, universe: int = 0
) -> ControlMapping:
    control = {"type": "dmx", "universe": universe, "channel": channel}
    return core.controls.create(
        ControlMappingSettings.model_validate({"control": control, "action": action})
    )


async def send(core: MagicMock, *values: int, universe: int = 0) -> None:
    desk = desk_of(core)
    desk._on_dmx("192.0.2.9", universe, bytes(values))
    desk._process()
    await until(lambda: not core.controls.is_working())


def brightness(core: MagicMock) -> float:
    return core.virtuals.get(BIRD).config.max_brightness


def outcome(core: MagicMock, channel: int) -> Outcome:
    return core.controls.state(DmxKey(0, channel)).result.outcome


async def test_a_fader_follows_its_channel(ledfx: MagicMock) -> None:
    set_up(ledfx, 2, BRIGHTNESS)
    before = brightness(ledfx)
    await send(ledfx, 0, 51, 0)  # where the faders are
    assert brightness(ledfx) == before
    await send(ledfx, 9, 51, 9)  # others
    assert brightness(ledfx) == before
    await send(ledfx, 9, 102, 9)
    assert brightness(ledfx) == pytest.approx(0.4)
    await send(ledfx, 9, 255, 9)
    assert brightness(ledfx) == 1


async def test_it_follows_a_chase(ledfx: MagicMock) -> None:
    """Once it is set up, whatever moves the channel counts, also after something else
    changed the light."""
    set_up(ledfx, 1, BRIGHTNESS)
    await send(ledfx, 0)
    for value in (255, 0, 255, 0, 128):
        await send(ledfx, value)
        assert brightness(ledfx) == pytest.approx(value / 255)
    set_up(ledfx, 2, Brightness(type="brightness", virtual_id=BIRD))
    await send(ledfx, 128, 51)
    await send(ledfx, 153, 51)
    assert brightness(ledfx) == pytest.approx(0.6)


async def test_a_button_is_pressed_once_however_it_trembles(ledfx: MagicMock) -> None:
    set_up(ledfx, 1, OFF)
    await send(ledfx, 255)  # it is down already when LedFx begins to listen
    await send(ledfx, 250)
    assert not ledfx.devices.lights_off
    for value, is_off in (
        (0, False),
        (127, False),
        (128, True),
        (100, True),
        (130, True),
        (255, True),
        (96, True),  # let go
        (200, False),
    ):
        await send(ledfx, value)
        assert ledfx.devices.lights_off is is_off, value


async def test_a_button_that_is_down_at_the_start_has_to_come_up_first(
    ledfx: MagicMock,
) -> None:
    set_up(ledfx, 1, OFF)
    for value in (255, 250, 110, 130, 255):
        await send(ledfx, value)
    assert not ledfx.devices.lights_off
    await send(ledfx, 0)
    await send(ledfx, 255)
    assert ledfx.devices.lights_off


async def test_lights_off_while_a_button_is_held(ledfx: MagicMock) -> None:
    set_up(ledfx, 1, OFF_WHILE_HELD)
    for value, is_off in ((0, False), (255, True), (97, True), (96, False)):
        await send(ledfx, value)
        assert ledfx.devices.lights_off is is_off, value


@pytest.mark.parametrize("hold", [False, True])
async def test_a_button_that_is_held_as_the_desk_goes(
    ledfx: MagicMock, clock: HandClock, hold: bool
) -> None:
    desk = desk_of(ledfx)
    desk._config = desk.config.model_copy(update={"hold_last_look": hold})
    set_up(ledfx, 1, OFF_WHILE_HELD)
    await send(ledfx, 0)
    await send(ledfx, 255)
    clock.now += 6
    desk._process()
    assert ledfx.devices.lights_off is hold
    await send(ledfx, 255)  # it is held still
    assert ledfx.devices.lights_off is hold
    clock.now += 6
    desk._process()
    await send(ledfx, 0)
    assert not ledfx.devices.lights_off


async def test_where_the_faders_are_after_a_silence_is_no_move(
    ledfx: MagicMock, clock: HandClock
) -> None:
    set_up(ledfx, 1, BRIGHTNESS)
    await send(ledfx, 0)
    await send(ledfx, 255)
    clock.now += 6
    desk_of(ledfx)._process()
    await send(ledfx, 0)  # the desk has started again
    assert brightness(ledfx) == 1
    await send(ledfx, 51)
    assert brightness(ledfx) == pytest.approx(0.2)


async def test_what_ends_what_a_held_button_does(ledfx: MagicMock) -> None:
    desk = desk_of(ledfx)
    set_up(ledfx, 1, OFF_WHILE_HELD)
    await send(ledfx, 0)
    await send(ledfx, 255)
    desk.set_paused(True)
    assert not ledfx.devices.lights_off
    await send(ledfx, 0)
    await send(ledfx, 255)
    desk.set_paused(False)
    await send(ledfx, 255)
    assert not ledfx.devices.lights_off
    await send(ledfx, 0)
    await send(ledfx, 255)
    assert ledfx.devices.lights_off
    await desk.disconnect()
    assert not ledfx.devices.lights_off


async def test_a_program_that_sends_fewer_channels(ledfx: MagicMock) -> None:
    """Some send the channels up to the last one that they use, and no more."""
    set_up(ledfx, 3, BRIGHTNESS)
    await send(ledfx, 0)
    await send(ledfx, 0, 0, 51)
    assert brightness(ledfx) == pytest.approx(0.2)
    await send(ledfx, 9)
    assert brightness(ledfx) == pytest.approx(0.2)


async def test_a_light_that_keeps_the_desk_off(ledfx: MagicMock) -> None:
    for virtual_id in (BIRD, MIRROR):
        ledfx.virtuals.set_effect(virtual_id, "scan", cfg({"speed": 5}))
    set_up(ledfx, 1, BRIGHTNESS)
    set_up(ledfx, 2, SPEED)
    set_up(ledfx, 3, ALL_SPEEDS)
    await send(ledfx, 255, 255, 255)
    before = brightness(ledfx)

    def speeds() -> list[float]:
        effects = (ledfx.virtuals.get(one).running_effect for one in (BIRD, MIRROR))
        return [effect.config.speed for effect in effects]

    def keep_off(is_off: bool) -> None:
        ledfx.virtuals.set_dmx_paused(BIRD, is_off)

    def keep_off_its_set(is_off: bool) -> None:
        ledfx.venues.set_paused(PAD_SET, is_off)

    for keep in (keep_off, keep_off_its_set):
        keep(True)
        await send(ledfx, 0, 0, 255)
        assert brightness(ledfx) == before
        assert speeds()[0] == 5
        assert [outcome(ledfx, 1), outcome(ledfx, 2)] == [Outcome.NOT_NOW] * 2
        await send(ledfx, 0, 0, 0)
        assert speeds()[0] == 5
        assert speeds()[1] != 5
        assert outcome(ledfx, 3) == Outcome.DONE
        keep(False)
        await send(ledfx, 255, 0, 0)
        assert brightness(ledfx) == 1


async def test_a_light_that_keeps_the_desk_off_shows_no_pad(ledfx: MagicMock) -> None:
    set_up(ledfx, 1, PAD)
    await send(ledfx, 0)
    await send(ledfx, 255)
    bird = ledfx.virtuals.get(BIRD)
    shown = bird.color_override
    assert shown is not None
    ledfx.virtuals.set_dmx_paused(BIRD, True)
    assert bird.color_override is None
    ledfx.virtuals.set_dmx_paused(BIRD, False)
    assert bird.color_override == shown

    ledfx.venues.set_paused(PAD_SET, True)
    await send(ledfx, 0)
    await send(ledfx, 255)
    assert bird.color_override is None
    assert outcome(ledfx, 1) == Outcome.NOT_NOW


async def test_a_pad_of_a_hand_on_a_light_that_keeps_the_desk_off(
    ledfx: MagicMock,
) -> None:
    set_up(ledfx, 1, PAD)
    ledfx.virtuals.set_dmx_paused(BIRD, True)
    ledfx.venues.activate_override(PAD_SET, 1)
    shown = ledfx.virtuals.get(BIRD).color_override
    await send(ledfx, 0)
    await send(ledfx, 255)
    assert ledfx.virtuals.get(BIRD).color_override == shown
    assert ledfx.venues.active_pad(PAD_SET) == 1
    assert outcome(ledfx, 1) == Outcome.NOT_NOW


@pytest.mark.parametrize("when_pressed", ["switch", "follow"])
async def test_a_desk_takes_off_only_what_it_gave(
    ledfx: MagicMock, when_pressed: str
) -> None:
    """A light that keeps it off goes on with the color that a hand gave it."""
    set_up(ledfx, 1, PAD.model_copy(update={"when_pressed": when_pressed}))
    ledfx.venues.add_virtual(PAD_SET, MIRROR)
    ledfx.virtuals.set_dmx_paused(BIRD, True)
    ledfx.venues.activate_override(PAD_SET, 0)
    bird, mirror = ledfx.virtuals.get(BIRD), ledfx.virtuals.get(MIRROR)
    of_hand = bird.color_override
    assert of_hand is not None
    await send(ledfx, 0)
    await send(ledfx, 255)
    assert bird.color_override == of_hand
    assert mirror.color_override not in (None, of_hand)
    await send(ledfx, 0)
    if when_pressed == "switch":
        await send(ledfx, 255)
    assert ledfx.venues.active_pad(PAD_SET) is None
    assert bird.color_override == of_hand
    assert mirror.color_override is None
    ledfx.venues.clear_override(PAD_SET)
    assert bird.color_override is None


def test_what_a_desk_operates(ledfx: MagicMock) -> None:
    others = {virtual.id for virtual in ledfx.virtuals.values()} - {BIRD}
    assert compute_dmx_mapped(ledfx) == (set(), set())
    everything = set_up(ledfx, 1, Brightness(type="brightness"))
    # Nothing can be kept off that.
    assert compute_dmx_mapped(ledfx) == (set(), set())
    ledfx.controls.remove(everything.id)

    for action, virtual_ids in (
        (BRIGHTNESS, {BIRD}),
        (SPEED, {BIRD}),
        (PAD, {BIRD}),
        (ALL_SPEEDS, {BIRD, *others}),
    ):
        mapping = set_up(ledfx, 1, action)
        assert compute_dmx_mapped(ledfx) == (virtual_ids, {PAD_SET})
        ledfx.controls.remove(mapping.id)


def test_a_universe_that_is_in_use_stays(ledfx: MagicMock, clock: HandClock) -> None:
    set_up(ledfx, 1, BRIGHTNESS, universe=3)
    desk = desk_of(ledfx)
    desk._on_dmx("192.0.2.9", 3, bytes([1]))
    for universe in range(100, 100 + 2 * MAX_UNMAPPED_UNIVERSES):
        clock.now += 1
        desk._on_dmx("192.0.2.9", universe, bytes([1]))
    assert "3" in desk.get_live_dmx()


async def test_a_channel_that_nothing_is_set_up_for_is_found(
    ledfx: MagicMock, clock: HandClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(finding, "_KNOWS_AFTER", 0.0)
    clock.now = ledfx.loop.time()
    told: list[Used | None] = []
    await send(ledfx, 0, 0, universe=7)
    end = ledfx.controls.find(told.append)
    clock.now = ledfx.loop.time()
    await send(ledfx, 0, 255, universe=7)
    await until(lambda: bool(told))
    assert told[0] is not None
    assert told[0].key == DmxKey(7, 2)
    end()
    assert not ledfx.controls.is_finding()


async def test_another_desk_takes_over(ledfx: MagicMock, clock: HandClock) -> None:
    """Its faders are elsewhere, and nobody moved them."""
    set_up(ledfx, 1, BRIGHTNESS)
    await send(ledfx, 0)
    await send(ledfx, 200)
    before = brightness(ledfx)
    clock.now += dmx_input.SOURCE_TIMEOUT + 0.5
    desk = desk_of(ledfx)
    desk._on_dmx("192.0.2.10", 0, bytes([77]))
    desk._process()
    await until(lambda: not ledfx.controls.is_working())
    assert brightness(ledfx) == before
    desk._on_dmx("192.0.2.10", 0, bytes([102]))
    desk._process()
    await until(lambda: not ledfx.controls.is_working())
    assert brightness(ledfx) == pytest.approx(0.4)


async def test_a_desk_that_comes_back_before_ledfx_looks_again(
    ledfx: MagicMock, clock: HandClock
) -> None:
    """LedFx looks a few times a second whether the desk has stopped."""
    set_up(ledfx, 1, BRIGHTNESS)
    await send(ledfx, 0)
    before = brightness(ledfx)
    clock.now += desk_of(ledfx).config.stale_timeout + 0.1
    await send(ledfx, 102)
    assert brightness(ledfx) == before
    clock.now += 0.1
    await send(ledfx, 51)
    assert brightness(ledfx) == pytest.approx(0.2)
