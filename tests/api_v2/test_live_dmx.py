"""subscribe_dmx over the websocket."""

import asyncio
from collections.abc import AsyncIterator
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.models import IntegrationEntry
from ledfx.events import DmxHeardEvent, Event, LedFxShutdownEvent
from ledfx.integrations import IntegrationManager
from ledfx.integrations.dmx_input import DMXInput
from tests.api_v2.live_client import LiveClient, greeted
from tests.api_v2.virtuals_client import IDS, Client
from tests.test_dmx_input_listener import settings, settled
from tests.test_utilities.ports import port_of_its_own
from tests.test_utilities.virtuals_core import deliver_events, running_core
from tests.test_utilities.waiting import until

DESK = "int_desk000000"
SPOTIFY = "int_mvs1c00000"


@pytest.fixture
async def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    """ "Desk" listens on this computer only."""
    for core in running_core(monkeypatch, IDS):
        deliver_events(core)
        core.config.integrations += [
            IntegrationEntry(
                id=DESK,
                type="dmx_input",
                active=True,
                config=settings(port_of_its_own()),
            ),
            IntegrationEntry(id=SPOTIFY, type="spotify", config={"name": "Music"}),
        ]
        core.integrations = IntegrationManager(core)
        core.integrations.create_from_config(core.config.integrations)
        await core.integrations.activate_integrations()
        await settled(desk(core))
        yield core
        await core.integrations.close_all_connections()


@pytest.fixture
async def live(v2_client: Client, v2_ledfx: MagicMock) -> AsyncIterator[LiveClient]:
    client = await greeted(await v2_client.ws_connect("/api/v2/websocket"))
    yield client
    v2_ledfx.events.fire_event(LedFxShutdownEvent())


def desk(core: MagicMock) -> DMXInput:
    return core.integrations.get_of_type(DESK, DMXInput)


def hear(core: MagicMock, universe: int, *values: int) -> None:
    desk(core)._on_dmx("192.0.2.9", universe, bytes(values))


async def universes(live: LiveClient) -> object:
    message = await live.receive()
    assert (message["type"], message["id"]) == ("dmx", 7)
    return message["universes"]


async def test_what_was_heard_comes_first_and_then_each_change(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    hear(v2_ledfx, 1, 10, 20)
    answer = await live.ask("subscribe_dmx", 7, integration_id=DESK)
    assert answer["type"] == "ok"
    assert await universes(live) == [{"universe": 1, "values": [10, 20]}]

    hear(v2_ledfx, 1, 10, 20)  # as a desk repeats itself
    await asyncio.sleep(0.05)  # for a few of its updates
    await live.expect_nothing_more()
    hear(v2_ledfx, 0, 5)
    assert await universes(live) == [
        {"universe": 0, "values": [5]},
        {"universe": 1, "values": [10, 20]},
    ]


async def test_a_new_value_comes_once_and_so_does_a_change_back(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    hear(v2_ledfx, 1, 10)
    await live.ask("subscribe_dmx", 7, integration_id=DESK)
    await universes(live)

    hear(v2_ledfx, 1, 11)
    assert await universes(live) == [{"universe": 1, "values": [11]}]
    hear(v2_ledfx, 1, 11)
    await asyncio.sleep(0.05)  # for a few of its updates
    await live.expect_nothing_more()
    hear(v2_ledfx, 1, 10)
    assert await universes(live) == [{"universe": 1, "values": [10]}]


async def test_it_goes_on_after_a_change_of_the_settings(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    hear(v2_ledfx, 1, 10)
    await live.ask("subscribe_dmx", 7, integration_id=DESK)
    await universes(live)

    before = desk(v2_ledfx)
    await v2_ledfx.integrations.update(
        DESK, settings(before.config.port, update_fps=30)
    )
    assert await universes(live) == []
    assert desk(v2_ledfx) is not before
    await settled(desk(v2_ledfx))
    hear(v2_ledfx, 1, 11)
    assert await universes(live) == [{"universe": 1, "values": [11]}]


async def test_nothing_is_heard_once_it_is_off(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    hear(v2_ledfx, 1, 10)
    await live.ask("subscribe_dmx", 7, integration_id=DESK)
    await universes(live)
    await v2_ledfx.integrations.set_active(DESK, False)
    assert await universes(live) == []


async def test_another_input_is_not_followed(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    await live.ask("subscribe_dmx", 7, integration_id=DESK)
    assert await universes(live) == []
    v2_ledfx.events.fire_event(DmxHeardEvent("int_0ther00000", {"1": [10]}))
    await live.expect_nothing_more()


async def test_nothing_is_copied_while_nobody_follows_the_input(
    live: LiveClient, v2_ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    copied = MagicMock(wraps=desk(v2_ledfx).get_live_dmx)
    monkeypatch.setattr(desk(v2_ledfx), "get_live_dmx", copied)
    other = {"integration_id": "int_0ther00000"}
    v2_ledfx.events.add_listener(MagicMock(), Event.DMX_HEARD, other)
    hear(v2_ledfx, 1, 10)
    desk(v2_ledfx)._tell_what_it_hears()
    copied.assert_not_called()

    await live.ask("subscribe_dmx", 7, integration_id=DESK)
    copied.reset_mock()  # what it answers with at once
    desk(v2_ledfx)._tell_what_it_hears()
    copied.assert_called_once_with()


@pytest.mark.parametrize("ends", ["close", "gone"])
async def test_nothing_is_told_once_nobody_listens(
    live: LiveClient, v2_ledfx: MagicMock, ends: str
) -> None:
    await live.ask("subscribe_dmx", 7, integration_id=DESK)
    assert await universes(live) == []
    assert v2_ledfx.events.has_listeners(Event.DMX_HEARD)
    if ends == "close":
        await live.ask("close", 7)
    else:
        await live.socket.close()
    await until(lambda: not v2_ledfx.events.has_listeners(Event.DMX_HEARD))


@pytest.mark.parametrize("integration_id", ["int_gh0st00000", SPOTIFY])
async def test_what_is_no_dmx_input_is_a_404(
    live: LiveClient, integration_id: str
) -> None:
    answer = await live.ask("subscribe_dmx", 7, integration_id=integration_id)
    problem = answer["problem"]
    assert isinstance(problem, dict)
    assert problem["status"] == 404
