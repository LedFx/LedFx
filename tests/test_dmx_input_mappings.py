"""What DMX mappings do to real virtuals and venues, and their v1 API."""

import json
from collections.abc import Iterator
from typing import cast
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest
from aiohttp import web
from pydantic import ValidationError

from ledfx.api.integration_dmx_input import DMXInputEndpoint
from ledfx.configuration.fields import VirtualIdStr
from ledfx.configuration.models import IntegrationEntry
from ledfx.errors import SafeMode
from ledfx.events import Resource, ResourceChangedEvent
from ledfx.integrations import IntegrationManager
from ledfx.integrations.dmx_input import DMXInput
from ledfx.venues import VenueManager
from ledfx.virtuals import Virtual
from tests.test_utilities.virtuals_core import enter_safe_mode, running_core

DESK = "10.0.0.2"
RED = bytes([255, 255, 0, 0])
BLUE = bytes([255, 0, 0, 255])

Stored = dict[str, object]

BUTTON: Stored = {
    "name": "Button",
    "type": "trigger",
    "channels": [1],
    "venue_id": "stage",
    "pad_index": 0,
}
WASH: Stored = {
    "name": "Wash",
    "type": "fixture",
    "channels": {"dimmer": 1, "r": 2, "g": 3, "b": 4},
    "virtual_id": "dj bird",
}
COLOR: Stored = {
    "name": "Colour",
    "type": "color",
    "channels": [2, 3, 4],
    "virtual_id": "dj bird",
}


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr("ledfx.integrations.dmx_input.time.monotonic", clock)
    return clock


@pytest.fixture
def core(monkeypatch: pytest.MonkeyPatch, clock: Clock) -> Iterator[MagicMock]:
    """A core with the venue "stage" (two pads) that has "dj bird" in it."""
    for core in running_core(monkeypatch):
        core.venues = VenueManager(core)
        core.venues.create("Stage", rows=1, cols=2)
        core.venues.add_virtual("stage", VirtualIdStr("dj bird"))
        yield core


def dmx_input(core: MagicMock, *mappings: Stored) -> DMXInput:
    return DMXInput(core, DMXInput.Config(), False, list(mappings))


def listening(core: MagicMock, *mappings: Stored) -> DMXInput:
    """One that has heard universe 0 already, with every channel at 0."""
    integration = dmx_input(core, *mappings)
    send(integration, bytes(4))
    return integration


def send(integration: DMXInput, dmx: bytes) -> None:
    integration._on_dmx(DESK, 0, dmx)
    integration._process()


def bird(core: MagicMock) -> Virtual:
    return core.virtuals.get("dj bird")


def wash_of(virtual: Virtual) -> list[float] | None:
    wash = virtual._dmx_wash
    return None if wash is None else wash.tolist()


@pytest.mark.parametrize("mapping", [WASH, COLOR, BUTTON])
@pytest.mark.parametrize("change", ["delete", "retarget", "switch off", "stop"])
async def test_a_mapping_that_ends_lets_go_of_its_lights(
    core: MagicMock, mapping: Stored, change: str
) -> None:
    integration = listening(core, mapping)
    send(integration, RED)
    assert wash_of(bird(core)) or bird(core).color_override

    if change == "delete":
        integration.delete_mapping(0)
    elif change == "retarget":
        integration.replace_mapping(
            0, {**mapping, "virtual_id": "matrix", "venue_id": "elsewhere"}
        )
    elif change == "switch off":
        integration.replace_mapping(0, {**mapping, "active": False})
    else:
        await integration.disconnect()

    assert wash_of(bird(core)) is None
    assert bird(core).color_override is None
    assert core.venues.active_pad("stage") is None


def test_deleting_a_mapping_leaves_the_state_of_the_next_ones(core: MagicMock) -> None:
    integration = listening(core, COLOR, BUTTON)
    send(integration, RED)
    integration.delete_mapping(0)
    send(integration, bytes(4))  # the button is let go
    assert core.venues.active_pad("stage") is None


def test_a_virtual_that_leaves_the_venue_loses_its_wash(core: MagicMock) -> None:
    on_the_venue = {**WASH, "virtual_id": None, "venue_id": "stage"}
    integration = listening(core, on_the_venue)
    send(integration, RED)
    assert wash_of(bird(core)) == [255, 0, 0]
    core.venues.update("stage", virtual_ids=[VirtualIdStr("matrix")])
    integration._process()
    assert wash_of(bird(core)) is None
    assert wash_of(core.virtuals.get("matrix")) == [255, 0, 0]


def test_a_button_that_is_down_at_the_start_presses_nothing(core: MagicMock) -> None:
    integration = dmx_input(core, WASH, BUTTON)
    for _ in range(3):
        send(integration, RED)
    assert core.venues.active_pad("stage") is None
    send(integration, bytes(4))
    send(integration, RED)
    assert core.venues.active_pad("stage") == 0


def test_a_pad_pressed_by_hand_outlives_the_button(core: MagicMock) -> None:
    integration = listening(core, BUTTON)
    send(integration, RED)
    core.venues.activate_override("stage", 1)
    send(integration, bytes(4))
    assert core.venues.active_pad("stage") == 1


def test_a_mapping_that_ends_leaves_someone_elses_colour(core: MagicMock) -> None:
    integration = listening(core, COLOR)
    send(integration, RED)
    bird(core).set_color_override("#123456")
    integration.delete_mapping(0)
    assert bird(core).color_override == "#123456"


def test_the_venues_colour_is_back_when_the_live_colour_ends(
    core: MagicMock, clock: Clock
) -> None:
    core.venues.activate_override("stage", 1)
    pad_color = bird(core).color_override
    integration = listening(core, COLOR)
    send(integration, RED)
    assert bird(core).color_override == "#ff0000"
    clock.now += 6
    integration._process()
    assert bird(core).color_override == pad_color


def test_a_pad_pressed_by_hand_shows_until_the_live_colour_changes(
    core: MagicMock,
) -> None:
    integration = listening(core, COLOR)
    send(integration, RED)
    core.venues.activate_override("stage", 1)
    pad_color = bird(core).color_override
    send(integration, RED)
    assert bird(core).color_override == pad_color
    core.venues.clear_override("stage")
    send(integration, RED)
    assert bird(core).color_override == "#ff0000"


def test_a_live_colour_does_not_tell_of_every_shade(core: MagicMock) -> None:
    integration = listening(core, COLOR)
    core.events.fire_event.reset_mock()
    for shade in range(1, 50):
        send(integration, bytes([0, shade, 0, 0]))
    fired = [call.args[0] for call in core.events.fire_event.call_args_list]
    changes = [e for e in fired if isinstance(e, ResourceChangedEvent)]
    assert [(e.resource, e.id) for e in changes] == [(Resource.VIRTUAL, "dj bird")]


def test_neither_colour_nor_wash_waits_for_a_frame(core: MagicMock) -> None:
    """The render holds the virtual's lock; the loop must not wait for it."""
    integration = listening(core, COLOR, WASH)
    with bird(core).lock:
        send(integration, RED)
    assert bird(core).color_override == "#ff0000"
    assert wash_of(bird(core)) == [255, 0, 0]


def test_one_mapping_that_fails_does_not_stop_the_next(
    core: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    integration = listening(core, BUTTON, WASH)
    core.venues.activate_override = MagicMock(side_effect=RuntimeError("broken"))
    for dmx in (RED, bytes(4), RED):
        send(integration, dmx)
    assert wash_of(bird(core)) == [255, 0, 0]


def test_a_stored_mapping_that_is_not_valid_stays_and_does_nothing(
    core: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    broken: Stored = {**BUTTON, "name": "Broken", "channels": []}
    integration = listening(core, broken, WASH)
    send(integration, RED)
    assert wash_of(bird(core)) == [255, 0, 0]
    assert integration.stored_data == {"mappings": [broken, WASH], "paused": False}
    warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1
    assert "Broken" in warnings[0]


@pytest.mark.parametrize(
    "wrong",
    [
        {"type": "laser"},
        {"channels": []},
        {"channels": [513]},
        {"universe": 40000},
        {"on_threshold": 100, "off_threshold": 100},
    ],
)
def test_a_mapping_that_can_not_work_is_refused(core: MagicMock, wrong: Stored) -> None:
    integration = dmx_input(core, BUTTON)
    with pytest.raises(ValidationError):
        integration.add_mapping({**BUTTON, **wrong})
    with pytest.raises(ValidationError):
        integration.replace_mapping(0, {**BUTTON, **wrong})
    assert integration.get_mappings() == [BUTTON]


def test_fixture_channels_may_be_a_list(core: MagicMock) -> None:
    integration = listening(core, {**WASH, "channels": [4, 3, 2, 1]})
    send(integration, bytes([10, 20, 30, 255]))
    assert wash_of(bird(core)) == [30, 20, 10]


def test_a_frame_shows_the_live_colour_and_the_wash_wins() -> None:
    virtual = object.__new__(Virtual)
    virtual._followed_color = "#00ff00"
    virtual._color_override = None
    applied: list[str | None] = []
    virtual._apply_color_override_to_effect = lambda: applied.append(
        virtual._color_override
    )
    virtual._take_up_followed_color()
    virtual._take_up_followed_color()
    assert applied == ["#00ff00"]

    virtual.set_dmx_wash((300, 100, 0), 0.5)
    assert virtual._dmx_wash is not None
    np.testing.assert_array_equal(virtual._dmx_wash, [127.5, 50, 0])


# The v1 API


@pytest.fixture
def api(core: MagicMock) -> DMXInputEndpoint:
    entry = IntegrationEntry(id="dmx", type="dmx_input", data=[dict(BUTTON)])
    core.config.integrations.append(entry)
    core.integrations = IntegrationManager(core)
    core.integrations.create_from_config(core.config.integrations)
    return DMXInputEndpoint(core)


def request(body: object) -> web.Request:
    return cast(web.Request, MagicMock(json=AsyncMock(return_value=body)))


def answer(response: web.Response) -> dict[str, object]:
    assert response.text is not None
    return json.loads(response.text)


def stored(core: MagicMock) -> object:
    return core.config.integrations[0].data["mappings"]


async def test_the_api_adds_changes_and_deletes_a_mapping(
    core: MagicMock, api: DMXInputEndpoint
) -> None:
    added = answer(await api.post("dmx", request({"mapping": WASH})))
    assert added["status"] == "success"
    assert stored(core) == [BUTTON, WASH]
    await api.post("dmx", request({"mapping": COLOR, "index": 0}))
    assert stored(core) == [COLOR, WASH]
    await api.delete("dmx", request({"index": 1}))
    assert stored(core) == [COLOR]
    shown = answer(await api.get("dmx"))
    assert shown["mappings"] == [COLOR]
    assert set(shown) == {"mappings", "live_dmx", "venues", "virtuals"}


async def test_the_api_says_what_is_wrong_with_a_mapping(
    core: MagicMock, api: DMXInputEndpoint
) -> None:
    refused = answer(
        await api.post("dmx", request({"mapping": {**WASH, "universe": -1}}))
    )
    assert refused["status"] == "failed"
    assert "fixture.universe" in str(refused["payload"])
    assert core.integrations.get("dmx").get_mappings() == [BUTTON]


async def test_safe_mode_refuses_a_change_before_it_is_made(
    core: MagicMock, api: DMXInputEndpoint
) -> None:
    enter_safe_mode(core)
    with pytest.raises(SafeMode):
        await api.post("dmx", request({"mapping": WASH}))
    with pytest.raises(SafeMode):
        await api.delete("dmx", request({"index": 0}))
    assert core.integrations.get("dmx").get_mappings() == [BUTTON]
