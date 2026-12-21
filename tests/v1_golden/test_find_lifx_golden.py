"""v1 goldens for LIFX discovery: what /api/find_lifx answers and adds.

Recorded before the search moved out of the handler; every later change must
keep these bytes. Each golden ends with the device entries LedFx stored.
Regenerate with:

    LEDFX_UPDATE_GOLDENS=1 uv run pytest tests/v1_golden -q
"""

from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, MagicMock

import pytest

from ledfx.api import find_lifx
from ledfx.api.find_lifx import FindLifxEndpoint
from ledfx.devices import DeviceManager
from ledfx.virtuals import Virtual
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_lifx_network import FakeLifxNetwork, Light, MatrixLight
from tests.test_utilities.virtuals_core import (
    deliver_events,
    install_virtuals,
    no_render,
    stop_virtuals,
)
from tests.v1_golden.harness import Step, build_app, check, golden_names, replay

FIND = "/api/find_lifx?discovery_timeout=0.1"
KNOWN_SERIAL = "d073d5000009"

SCENARIOS: dict[str, list[Step]] = {
    "find": [("GET", FIND, None)],
    "find_and_add": [("GET", f"{FIND}&add=true", None)],
    "find_and_add_again": [
        ("GET", f"{FIND}&add=true", None),
        ("GET", f"{FIND}&add=true&method=mdns", None),
    ],
    "find_mdns": [("GET", f"{FIND}&method=mdns", None)],
    "find_both": [("GET", f"{FIND}&method=BOTH&add=TRUE", None)],
    "refused_queries": [
        ("GET", "/api/find_lifx?method=wifi", None),
        ("GET", "/api/find_lifx?discovery_timeout=0", None),
        ("GET", "/api/find_lifx?discovery_timeout=301", None),
        ("GET", "/api/find_lifx?discovery_timeout=soon", None),
        ("GET", "/api/find_lifx?broadcast_address=everyone", None),
    ],
}


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> FakeLifxNetwork:
    # Every address is loopback: no test here may reach a device.
    lamp = Light("d073d5000001", "127.0.0.2", "Lamp")
    network = FakeLifxNetwork(
        by_broadcast=[
            lamp,
            MatrixLight("d073d5000002", "127.0.0.3", "Lamp"),
            Light("d073d5000003", "127.0.0.4", None),
            Light(KNOWN_SERIAL, "127.0.0.5", "Hall"),
        ],
        by_mdns=[MatrixLight("d073d5000004", "127.0.0.6", " "), lamp],
    )
    network.install(monkeypatch, find_lifx)
    return network


@pytest.fixture
async def core(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    """A fake core on the running loop with the real device and virtual
    managers, which already has a bulb, at an address it no longer uses."""
    monkeypatch.setattr(Virtual, "thread_function", no_render)
    # A bulb that is added is asked what it is: none answers.
    monkeypatch.setattr("ledfx.devices.lifx.find_by_ip", AsyncMock(return_value=None))
    fake = fake_ledfx()
    deliver_events(fake)
    fake.thread_executor = None  # the loop's own
    install_virtuals(fake)
    fake.devices = DeviceManager(fake, context_of_core(fake))
    await fake.devices.add_new_device(
        "lifx",
        {"name": "Hall lamp", "ip_address": "127.0.0.9", "serial": KNOWN_SERIAL},
    )
    yield fake
    stop_virtuals(fake)
    await fake.devices.async_shutdown_devices()


def stored(core: MagicMock) -> object:
    return {"stored": [entry.model_dump(mode="json") for entry in core.config.devices]}


async def replay_find(core: MagicMock, steps: list[Step]) -> list[object]:
    return await replay(build_app(core, (FindLifxEndpoint,)), steps)


@pytest.mark.parametrize("name", sorted(SCENARIOS))
async def test_v1_find_lifx_is_unchanged(
    name: str, core: MagicMock, network: FakeLifxNetwork
) -> None:
    records = await replay_find(core, SCENARIOS[name])
    check("find_lifx", name, [*records, stored(core)])
    # Every bulb that the search opened is closed again.
    if name != "refused_queries":
        assert all(
            bulb.closed
            for bulb in (network.by_mdns if "mdns" in name else network.by_broadcast)
        )


async def test_v1_find_lifx_survives_a_scan_that_fails(
    core: MagicMock, network: FakeLifxNetwork
) -> None:
    network.broadcast_error = OSError("Network is unreachable")
    records = await replay_find(core, SCENARIOS["find_both"])
    check("find_lifx", "find_both_without_broadcast", [*records, stored(core)])


def test_every_golden_has_a_scenario() -> None:
    assert golden_names("find_lifx") == {*SCENARIOS, "find_both_without_broadcast"}
