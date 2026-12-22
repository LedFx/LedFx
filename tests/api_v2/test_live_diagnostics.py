"""subscribe_virtual_diagnostics over the websocket."""

from collections.abc import AsyncIterator
from unittest.mock import MagicMock

import pytest

from ledfx.effects.utils.logsec_helper import Phy
from ledfx.events import LedFxShutdownEvent, VirtualDiagEvent
from tests.api_v2.live_client import LiveClient, greeted, until
from tests.api_v2.virtuals_client import IDS, NO_VIRTUAL, Client
from tests.test_utilities.virtuals_core import deliver_events, running_core

PATH = "/api/v2/websocket"


@pytest.fixture
async def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    for core in running_core(monkeypatch, IDS):
        deliver_events(core)
        yield core


@pytest.fixture
async def live(v2_client: Client, v2_ledfx: MagicMock) -> AsyncIterator[LiveClient]:
    client = await greeted(await v2_client.ws_connect(PATH))
    yield client
    v2_ledfx.events.fire_event(LedFxShutdownEvent())


def measured(virtual_id: str, phy: Phy) -> VirtualDiagEvent:
    """What an effect with diag on says once a second. Times are in seconds."""
    return VirtualDiagEvent(
        virtual_id, 58, 0.004, 0.0025, 0.0125, 0.017, 0.013, phy.snapshot()
    )


async def test_times_come_in_milliseconds_with_what_the_light_says(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    answer = await live.ask("subscribe_virtual_diagnostics", 3, virtual_id=IDS.bird)
    assert answer["type"] == "ok"

    v2_ledfx.events.fire_event(
        measured(IDS.bird, Phy(55, "0.15.3", 1024, "wall", -61, 78))
    )
    # Another virtual's, after it: the newest would take its place.
    v2_ledfx.events.fire_event(measured(IDS.matrix, Phy()))

    message = await live.receive()
    light = message.pop("light")
    assert message == {
        "type": "virtual_diagnostics",
        "id": 3,
        "fps": 58,
        "render_ms_average": pytest.approx(4),
        "render_ms_min": pytest.approx(2.5),
        "render_ms_max": pytest.approx(12.5),
        "cycle_ms": pytest.approx(17),
        "sleep_ms": pytest.approx(13),
    }
    assert light == {
        "fps": 55,
        "firmware_version": "0.15.3",
        "pixel_count": 1024,
        "name": "wall",
        "rssi_dbm": -61,
        "signal_percent": 78,
    }
    await live.expect_nothing_more()


async def test_a_light_that_says_nothing_of_itself_is_null(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    await live.ask("subscribe_virtual_diagnostics", 1, virtual_id=IDS.bird)
    v2_ledfx.events.fire_event(measured(IDS.bird, Phy()))
    message = await live.receive()
    assert message["light"] is None


async def test_an_unknown_virtual_is_a_404(live: LiveClient) -> None:
    answer = await live.ask("subscribe_virtual_diagnostics", 1, virtual_id=NO_VIRTUAL)
    problem = answer["problem"]
    assert isinstance(problem, dict)
    assert problem["status"] == 404


@pytest.mark.parametrize("ends", ["close", "gone"])
async def test_ended_diagnostics_are_no_longer_made(
    live: LiveClient, v2_ledfx: MagicMock, ends: str
) -> None:
    def wanted() -> bool:
        return v2_ledfx.events.may_have_listeners(
            "virtual_diag", {"virtual_id": IDS.bird}
        )

    await live.ask("subscribe_virtual_diagnostics", 1, virtual_id=IDS.bird)
    assert wanted()
    if ends == "close":
        await live.ask("close", 1)
    else:
        await live.socket.close()
    await until(lambda: not wanted())
