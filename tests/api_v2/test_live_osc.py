"""subscribe_osc over the websocket."""

import socket
from collections.abc import AsyncIterator
from unittest.mock import MagicMock

import pytest

from ledfx.actions import NextScene
from ledfx.configuration.models import IntegrationEntry
from ledfx.events import Event, LedFxShutdownEvent
from ledfx.integrations import IntegrationManager
from ledfx.integrations.osc_control import OSCControl
from ledfx.osc_messages import OscMessage
from tests.api_v2.live_client import LiveClient, greeted
from tests.api_v2.virtuals_client import IDS, Client
from tests.test_osc_listener import settings, settled
from tests.test_utilities.buttons_and_faders import set_up
from tests.test_utilities.controlled_core import controlled_core
from tests.test_utilities.ports import port_of_its_own
from tests.test_utilities.virtuals_core import deliver_events
from tests.test_utilities.waiting import until

OSC = "int_0sc0000000"


@pytest.fixture
async def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    """OSC control listens on this computer only. Another program has TCP."""
    port = port_of_its_own()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as other:
        other.bind(("127.0.0.1", port))
        other.listen()
        for core in controlled_core(monkeypatch, IDS):
            deliver_events(core)
            core.config.integrations.append(
                IntegrationEntry(
                    id=OSC, type="osc_control", active=True, config=settings(port)
                )
            )
            core.integrations = IntegrationManager(core)
            core.integrations.create_from_config(core.config.integrations)
            await core.integrations.activate_integrations()
            await settled(osc_of(core))
            yield core
            await core.integrations.close_all_connections()


@pytest.fixture
async def live(v2_client: Client, v2_ledfx: MagicMock) -> AsyncIterator[LiveClient]:
    client = await greeted(await v2_client.ws_connect("/api/v2/websocket"))
    yield client
    v2_ledfx.events.fire_event(LedFxShutdownEvent())


def osc_of(core: MagicMock) -> OSCControl:
    return core.integrations.get_of_type(OSC, OSCControl)


async def heard(live: LiveClient) -> dict[str, object]:
    message = await live.receive()
    assert (message["type"], message["id"]) == ("osc", 7)
    osc = message["osc"]
    assert isinstance(osc, dict)
    return osc


def outcomes(osc: dict[str, object]) -> list[tuple[object, object, object]]:
    messages = osc["messages"]
    assert isinstance(messages, list)
    return [(one["message"], one["times"], one["outcome"]) for one in messages]


async def test_what_is_there_comes_first_and_then_each_change(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    osc = osc_of(v2_ledfx)
    osc.take(OscMessage("/go", None))
    assert (await live.ask("subscribe_osc", 7, integration_id=OSC))["type"] == "ok"
    first = await heard(live)
    assert outcomes(first) == [("/go", 1, "not_set_up")]
    assert first["udp"] == {"listens": True, "why_not": None}
    why_not = first["tcp"]
    assert isinstance(why_not, dict)
    assert why_not["why_not"]["message"]["key"] == "port_in_use"

    set_up(v2_ledfx, "/go", NextScene(type="next_scene"))
    osc.take(OscMessage("/go", None))
    osc.take(OscMessage("/clock", 1.0))
    last = [("/clock", 1, "not_set_up"), ("/go", 2, "failed")]
    while outcomes(await heard(live)) != last:
        pass
    await live.expect_nothing_more()


async def test_nothing_is_heard_once_it_is_off(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    osc_of(v2_ledfx).take(OscMessage("/go", None))
    await live.ask("subscribe_osc", 7, integration_id=OSC)
    await heard(live)
    await v2_ledfx.integrations.set_active(OSC, False)
    off = await heard(live)
    assert off["messages"] == []
    assert off["udp"] == off["tcp"] == {"listens": False, "why_not": None}


async def test_what_it_counted_is_gone_once_it_is_off(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    """Whoever watches would else go on seeing it: after a change of the settings, an
    integration that is off tells of nothing."""
    osc_of(v2_ledfx).read_udp(b"no OSC")
    await live.ask("subscribe_osc", 7, integration_id=OSC)
    assert (await heard(live))["unreadable"] == 1
    await v2_ledfx.integrations.set_active(OSC, False)
    assert (await heard(live))["unreadable"] == 0


async def test_why_it_cannot_listen_at_all_is_told(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    """To somebody who watched while it was off. TCP is taken all along."""
    osc = osc_of(v2_ledfx)
    await v2_ledfx.integrations.set_active(OSC, False)
    await live.ask("subscribe_osc", 7, integration_id=OSC)
    await heard(live)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as other:
        other.bind(("127.0.0.1", osc.config.port))
        await v2_ledfx.integrations.set_active(OSC, True)
        failed = await heard(live)
    for port in (failed["udp"], failed["tcp"]):
        assert isinstance(port, dict)
        assert port["why_not"]["message"]["key"] == "port_in_use"


async def test_nothing_is_told_once_nobody_listens(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    await live.ask("subscribe_osc", 7, integration_id=OSC)
    await heard(live)
    assert v2_ledfx.events.has_listeners(Event.OSC_HEARD)
    await live.ask("close", 7)
    await until(lambda: not v2_ledfx.events.has_listeners(Event.OSC_HEARD))


async def test_what_is_no_osc_control_is_a_404(live: LiveClient) -> None:
    answer = await live.ask("subscribe_osc", 7, integration_id="int_gh0st00000")
    problem = answer["problem"]
    assert isinstance(problem, dict)
    assert problem["status"] == 404
