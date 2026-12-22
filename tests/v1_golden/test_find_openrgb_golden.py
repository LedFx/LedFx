"""v1 goldens for OpenRGB discovery: what /api/find_openrgb answers.

Recorded before the search moved out of the handler; every later change must
keep these bytes. Regenerate with:

    LEDFX_UPDATE_GOLDENS=1 uv run pytest tests/v1_golden -q
"""

import pytest
from openrgb.utils import DeviceType

from ledfx import openrgb_discovery
from ledfx.api.find_openrgb import FindOpenRGBDevicesEndpoint
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_openrgb import FakeOpenRGB, ServerDevice
from tests.v1_golden.harness import (
    Raw,
    Step,
    build_app,
    check,
    golden_names,
    replay,
)

FIND = "/api/find_openrgb"
KEYBOARD = ServerDevice(0, "Keyboard", DeviceType.KEYBOARD, 104)
HUB = ServerDevice(1, "Hub without lights", DeviceType.UNKNOWN, 0)

SCENARIOS: dict[str, tuple[int, list[Step]]] = {
    # The port the server listens on, and what is asked.
    "default_port": (
        6742,
        [
            ("GET", FIND, None),
            ("POST", FIND, {}),
            ("POST", FIND, Raw("not json")),
            ("POST", FIND, {"server": "127.0.0.1", "port": "6742"}),
        ],
    ),
    "other_port": (
        6800,
        [
            ("GET", FIND, None),
            ("POST", FIND, {"server": "127.0.0.1", "port": 6800}),
            ("POST", FIND, {"server": "127.0.0.2", "port": 6800}),
            ("POST", FIND, {"port": "lights"}),
            ("POST", FIND, {"port": None}),
        ],
    ),
}


@pytest.mark.parametrize("name", sorted(SCENARIOS))
async def test_v1_find_openrgb_is_unchanged(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    port, steps = SCENARIOS[name]
    server = FakeOpenRGB("127.0.0.1", port, KEYBOARD, HUB)
    server.install(monkeypatch, openrgb_discovery)
    app = build_app(fake_ledfx(), (FindOpenRGBDevicesEndpoint,))
    check("find_openrgb", name, await replay(app, steps))
    assert server.open_clients == 0


def test_every_golden_has_a_scenario() -> None:
    assert golden_names("find_openrgb") == set(SCENARIOS)
