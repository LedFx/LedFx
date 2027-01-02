"""subscribe_controls over the websocket."""

from collections.abc import AsyncIterator
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.models import IntegrationEntry
from ledfx.events import LedFxShutdownEvent
from ledfx.integrations import IntegrationManager
from ledfx.integrations.dmx_input import DMXInput
from ledfx.integrations.osc_control import OSCControl
from ledfx.osc_messages import OscMessage
from tests.api_v2.live_client import LiveClient, greeted
from tests.api_v2.virtuals_client import IDS, Client
from tests.test_utilities.controlled_core import controlled_core
from tests.test_utilities.virtuals_core import deliver_events
from tests.test_utilities.waiting import until

PHONE, DESK = "int_0sc0000000", "int_desk000000"


@pytest.fixture
async def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    for core in controlled_core(monkeypatch, IDS):
        deliver_events(core)
        core.config.integrations += [
            IntegrationEntry(id=PHONE, type="osc_control"),
            IntegrationEntry(id=DESK, type="dmx_input"),
        ]
        core.integrations = IntegrationManager(core)
        core.integrations.create_from_config(core.config.integrations)
        yield core


@pytest.fixture
async def live(v2_client: Client, v2_ledfx: MagicMock) -> AsyncIterator[LiveClient]:
    client = await greeted(await v2_client.ws_connect("/api/v2/websocket"))
    yield client
    v2_ledfx.events.fire_event(LedFxShutdownEvent())


def press(core: MagicMock, message: str, value: float) -> None:
    core.integrations.get_of_type(PHONE, OSCControl).take(OscMessage(message, value))


def move(core: MagicMock, *values: int) -> None:
    desk = core.integrations.get_of_type(DESK, DMXInput)
    desk._on_dmx("192.0.2.9", 0, bytes(values))
    desk._process()


async def used(live: LiveClient) -> object:
    message = await live.receive()
    assert (message["type"], message["id"]) == ("control_in_use", 7)
    return message["used"]


async def test_a_fader_of_a_phone_can_be_set_up(
    live: LiveClient, v2_client: Client, v2_ledfx: MagicMock
) -> None:
    press(v2_ledfx, "/before", 1)
    assert (await live.ask("subscribe_controls", 7))["type"] == "ok"
    await live.expect_nothing_more()
    press(v2_ledfx, "/1/fader1", 0.25)
    found = {
        "control": {"type": "osc", "message": "/1/fader1"},
        "value": 0.25,
        "lowest": 0.25,
        "highest": 0.25,
        "looks_like": "fader",
    }
    assert await used(live) == found
    press(v2_ledfx, "/1/fader2", 0.25)
    press(v2_ledfx, "/1/fader1", 0.75)
    assert await used(live) == {**found, "value": 0.75, "highest": 0.75}

    body = {"control": found["control"], "action": {"type": "brightness"}}
    resp = await v2_client.post("/api/v2/control-mappings", json=body)
    assert resp.status == 201, await resp.text()

    await live.ask("close", 7)
    assert not v2_ledfx.controls.is_finding()


async def test_a_desk_that_moves_several_and_then_one(
    live: LiveClient, v2_ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.controls.finding._DMX_QUIET", 0.0)
    monkeypatch.setattr("ledfx.controls.finding._LOOKS_FOR", 0.0)
    move(v2_ledfx, 0, 0, 0, 0)
    await live.ask("subscribe_controls", 7)
    monkeypatch.setattr("ledfx.controls.finding._DMX_QUIET", 0.01)
    await until(lambda: v2_ledfx.controls.is_finding())
    v2_ledfx.controls._finders[0]._began_at -= 1
    move(v2_ledfx, 255, 0, 255, 0)
    assert await used(live) is None
    v2_ledfx.loop.call_later(0.05, move, v2_ledfx, 255, 0, 255, 255)
    assert await used(live) == {
        "control": {"type": "dmx", "universe": 0, "channel": 4},
        "value": 255,
        "lowest": 0,
        "highest": 255,
        "looks_like": "button",
    }
