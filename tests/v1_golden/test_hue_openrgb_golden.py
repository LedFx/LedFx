"""v1 goldens for the devices that share a bridge or a server: Philips Hue and
OpenRGB, in /api/devices, /api/devices/{device_id} and /api/config.

Recorded before LedFx stored the bridge or server of its own; every later change
must keep these bytes. How LedFx stores them may change, so only what v1 answers
is recorded. Regenerate with:

    LEDFX_UPDATE_GOLDENS=1 uv run pytest tests/v1_golden -q
"""

import json
from collections.abc import AsyncIterator, Iterator
from functools import partial
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests
from typing_extensions import override

from ledfx.api import RestEndpoint
from ledfx.api.config import ConfigEndpoint
from ledfx.api.device import DeviceEndpoint
from ledfx.api.devices import DevicesEndpoint
from ledfx.configuration.migrations.hubs import give_devices_hubs
from ledfx.configuration.migrations.report import MigrationReport
from ledfx.devices.hue import HueDevice
from ledfx.devices.openrgb import OpenRGB
from ledfx.ids import id_from_place
from tests.test_hue_native_lifecycle import OTHER_ZONE, ZONE, FakeBridge, FakeSenders
from tests.test_openrgb_lifecycle import (
    FakeClient,
    FakeOpenRGBServer,
    FakeRGBDevice,
    openrgb_server,
)
from tests.test_utilities.device_core import core_on_a_fake_network
from tests.test_utilities.device_output import settle
from tests.test_utilities.fake_ledfx import fake_ledfx, give_real_store
from tests.v1_golden.harness import (
    Step,
    build_app,
    check,
    golden_names,
    replay,
    updating,
)

ENDPOINTS: tuple[type[RestEndpoint], ...] = (
    DevicesEndpoint,
    DeviceEndpoint,
    ConfigEndpoint,
)

BRIDGE = "127.0.0.1"
OTHER_BRIDGE = "127.0.0.8"
SERVER = "127.0.0.9"
OTHER_SERVER = "127.0.0.10"


def paired_hue(**changes: object) -> dict[str, object]:
    """The settings of a Hue device, as LedFx stores them."""
    settings = {
        "name": "Lounge",
        "ip_address": BRIDGE,
        "group_name": "Room",
        "username": "first-login",
        "clientkey": "11" * 16,
        "hue_application_id": "first-application",
        "entertainment_id": ZONE,
        "pixel_count": 2,
        "channel_ids": [7, 12],
        "pixel_lights": {"7": [0.0, 0.0, 0.0], "12": [0.0, 0.0, 0.0]},
        "group_id": "1",
        **changes,
    }
    return HueDevice.Config.model_validate(settings).as_dict(mode="json")


def openrgb(**changes: object) -> dict[str, object]:
    return {
        "name": "Board",
        "ip_address": SERVER,
        "port": 6742,
        "openrgb_id": 0,
        "pixel_count": 2,
        **changes,
    }


def stored_openrgb(**changes: object) -> dict[str, object]:
    settings = openrgb(**changes)
    return OpenRGB.Config.model_validate(settings).as_dict(mode="json")


KITCHEN = {"name": "Kitchen", "group_name": "Kitchen", "entertainment_id": OTHER_ZONE}
SECOND_LOGIN = {"username": "second-login", "clientkey": "33" * 16}
THIRD_LOGIN = {"username": "third-login", "clientkey": "44" * 16}

# Two areas of one bridge, one more with a login of its own, and a bridge that is
# stored by its host name. Two devices of one server, and one of a server at
# another port.
DEVICES: list[object] = [
    {"id": "lounge", "type": "hue", "config": paired_hue()},
    {"id": "kitchen", "type": "hue", "config": paired_hue(**KITCHEN)},
    {
        "id": "guests",
        "type": "hue",
        "config": paired_hue(
            name="Guests", udp_port=2101, group_name="Guests", **SECOND_LOGIN
        ),
    },
    {
        "id": "attic",
        "type": "hue",
        "config": paired_hue(name="Attic", ip_address="hue.test"),
    },
    {"id": "board", "type": "openrgb", "config": stored_openrgb()},
    {
        "id": "fans",
        "type": "openrgb",
        "config": stored_openrgb(name="Fans", openrgb_id=1),
    },
    {"id": "pc", "type": "openrgb", "config": stored_openrgb(name="PC", port=6743)},
]

# As a hand, or a LedFx that stopped too early, can leave them: a Hue that was
# never paired, and two OpenRGB devices that are the same one.
NOT_WHOLE: list[object] = [
    {
        "id": "unpaired",
        "type": "hue",
        "config": {"name": "Unpaired", "ip_address": BRIDGE, "group_name": "Room"},
    },
    {"id": "board", "type": "openrgb", "config": stored_openrgb()},
    {"id": "again", "type": "openrgb", "config": stored_openrgb(name="Again")},
]

D = "/api/devices"
CONFIG = "/api/config"
ALL_SHOWN: list[Step] = [("GET", D, None), ("GET", CONFIG, ["devices"])]


def add(type_id: str, **config: object) -> Step:
    return ("POST", D, {"type": type_id, "config": config})


def change(device_id: str, **config: object) -> Step:
    return ("PUT", f"{D}/{device_id}", {"config": config})


SCENARIOS: dict[str, list[Step]] = {
    "read": [
        *ALL_SHOWN,
        *[
            ("GET", f"{D}/{device_id}", None)
            for device_id in ("lounge", "guests", "attic", "board", "pc")
        ],
    ],
    "add_hue": [
        # Another area of a bridge that LedFx has, and of one that is new.
        add("hue", name="Hall", ip_address=BRIDGE, group_name="Hall"),
        add("hue", name="Shed", ip_address=OTHER_BRIDGE, group_name="Room", udp_port=9),
        ("GET", f"{D}/dev_0000000001", None),
        *ALL_SHOWN,
        # Refused: the same area, no such area, no bridge, a taken name.
        add("hue", name="Twin", ip_address=BRIDGE, group_name="Room"),
        add("hue", name="Twin", ip_address="hue.test", group_name="Room"),
        add("hue", name="None", ip_address=OTHER_BRIDGE, group_name="Nowhere"),
        add("hue", name="None", ip_address="gone.invalid", group_name="Room"),
        add("hue", name="lounge", ip_address=OTHER_BRIDGE, group_name="Hall"),
        add("hue", name="None", ip_address=OTHER_BRIDGE),
        *ALL_SHOWN,
    ],
    "add_hue_without_the_button": [
        add("hue", name="Hall", ip_address=BRIDGE, group_name="Hall"),
        add("hue", name="Shed", ip_address=OTHER_BRIDGE, group_name="Room"),
        ("GET", D, None),
    ],
    "change_hue": [
        change("lounge", name="Living room"),
        change("lounge", udp_port=2102),
        change("lounge", pixel_order="position"),
        change("lounge", group_name="Hall"),
        # Only this device moves, and it takes its login along.
        change("kitchen", ip_address=OTHER_BRIDGE),
        change("kitchen", ip_address="hue.test"),
        change("kitchen", ip_address="not a host"),
        change("kitchen", ip_address=BRIDGE),
        change("guests", **THIRD_LOGIN),
        ("GET", f"{D}/lounge", None),
        *ALL_SHOWN,
    ],
    # Kitchen has the same login at the same bridge, and keeps it.
    "change_a_shared_login": [change("lounge", **THIRD_LOGIN), *ALL_SHOWN],
    "add_hue_with_a_login": [
        add("hue", name="A", ip_address=BRIDGE, group_name="Hall", **THIRD_LOGIN),
        add("hue", name="B", ip_address=OTHER_BRIDGE, group_name="Room", **THIRD_LOGIN),
        *ALL_SHOWN,
    ],
    "activate": [
        ("POST", f"{D}/{device_id}", {}) for device_id in ("lounge", "attic", "board")
    ],
    "delete_hue": [
        ("DELETE", f"{D}/lounge", None),
        ("DELETE", f"{D}/kitchen", None),
        ("DELETE", f"{D}/guests", None),
        ("GET", D, None),
        # The last device of the bridge is gone, so it is paired anew.
        add("hue", name="Lounge", ip_address=BRIDGE, group_name="Room"),
        *ALL_SHOWN,
    ],
    "add_openrgb": [
        add("openrgb", **openrgb(name="Mouse", openrgb_id=2)),
        add("openrgb", **openrgb(name="Elsewhere", ip_address=OTHER_SERVER, port=6800)),
        ("GET", f"{D}/dev_0000000001", None),
        *ALL_SHOWN,
        # Refused: the same device, and settings that are no good.
        add("openrgb", **openrgb(name="Twin")),
        add("openrgb", **openrgb(name="None", port=0, openrgb_id=3)),
        add("openrgb", **openrgb(name="None", openrgb_id=-1)),
        add("openrgb", **openrgb(name="None", ip_address="gone.invalid")),
        add("openrgb", name="None"),
        *ALL_SHOWN,
    ],
    "change_openrgb": [
        change("board", name="Mainboard"),
        change("board", openrgb_id=2),
        change("board", port=6743, openrgb_id=5),
        change("fans", ip_address=OTHER_SERVER),
        change("fans", port=70000),
        ("GET", f"{D}/board", None),
        *ALL_SHOWN,
    ],
    "delete_openrgb": [
        ("DELETE", f"{D}/board", None),
        ("DELETE", f"{D}/fans", None),
        *ALL_SHOWN,
        # The PC has another port, and yet v1 refuses the same number there.
        add("openrgb", **openrgb()),
        ("DELETE", f"{D}/pc", None),
        add("openrgb", **openrgb()),
        *ALL_SHOWN,
    ],
}


class ServerWithThreeDevices(FakeOpenRGBServer):
    @override
    def connect(
        self, address: str, port: int, name: str, protocol_version: int
    ) -> FakeClient:
        super().connect(address, port, name, protocol_version)
        return FakeClient(
            [
                FakeRGBDevice(number, self.modes, self.sock, self.zones)
                for number in range(3)
            ]
        )


@pytest.fixture
def bridge() -> Iterator[FakeBridge]:
    """One bridge that answers at every address, and one OpenRGB server."""
    fake = FakeBridge()
    fake.zone_names = ["Room", "Kitchen", "Hall"]
    with (
        patch("ledfx.devices.hue.requests.request", side_effect=fake.request),
        patch("ledfx.devices.hue.HueSender", side_effect=FakeSenders()),
        openrgb_server(ServerWithThreeDevices(["Direct"])),
    ):
        yield fake


@pytest.fixture
async def ledfx(
    bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[MagicMock]:
    # v1 doesn't show the ids of hubs, so they take none of the listed ones.
    monkeypatch.setattr(
        "ledfx.configuration.hubs.new_id", partial(id_from_place, owner_id="", place=0)
    )
    stored = give_devices_hubs({"devices": DEVICES}, MigrationReport())
    async with core_on_a_fake_network(monkeypatch, stored) as core:
        yield core


@pytest.mark.parametrize("name", sorted(SCENARIOS))
async def test_v1_hue_and_openrgb_devices_are_unchanged(
    name: str, ledfx: MagicMock, bridge: FakeBridge
) -> None:
    bridge.link_button_pressed = name != "add_hue_without_the_button"
    records = await replay(build_app(ledfx, ENDPOINTS), SCENARIOS[name])
    check("hue_openrgb", name, records)


async def test_v1_shows_hues_that_paired_anew_at_the_start_unchanged(
    ledfx: MagicMock, bridge: FakeBridge
) -> None:
    """The bridge refuses the login of all but one, and its button is pressed."""
    bridge.revoked_usernames = {"first-login"}
    await ledfx.devices.async_initialize_devices()
    records = await replay(build_app(ledfx, ENDPOINTS), ALL_SHOWN)
    check("hue_openrgb", "paired_anew", records)


async def test_v1_shows_devices_that_are_offline_unchanged(ledfx: MagicMock) -> None:
    silent = requests.ConnectionError("no answer")
    server = ServerWithThreeDevices(["Direct"])
    server.refusing = True
    with (
        patch("ledfx.devices.hue.requests.request", side_effect=silent),
        openrgb_server(server),
    ):
        await ledfx.devices.async_initialize_devices()
        for device in ledfx.devices.values():
            device.activate()
            await settle(device)
        records = await replay(build_app(ledfx, ENDPOINTS), ALL_SHOWN)
    check("hue_openrgb", "offline", records)


async def test_v1_shows_devices_that_are_not_whole_unchanged(
    bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    stored = give_devices_hubs({"devices": NOT_WHOLE}, MigrationReport())
    async with core_on_a_fake_network(monkeypatch, stored) as core:
        records = await replay(build_app(core, ENDPOINTS), ALL_SHOWN)
        check("hue_openrgb", "not_whole", records)


@pytest.mark.parametrize(
    ("name", "devices"), [("import", DEVICES), ("import_not_whole", NOT_WHOLE)]
)
async def test_v1_shows_the_devices_of_an_imported_config_unchanged(
    tmp_path: Path, name: str, devices: list[object]
) -> None:
    core = fake_ledfx()
    give_real_store(core, tmp_path)
    imported: list[Step] = [
        ("POST", CONFIG, {"devices": devices}),
        ("GET", CONFIG, ["devices"]),
    ]
    records = await replay(build_app(core, (ConfigEndpoint,)), imported)
    check("hue_openrgb", name, records)


async def test_v1_names_the_same_parts_of_the_config(ledfx: MagicMock) -> None:
    """What people export with it. A part that v1 doesn't know, which may hold a
    login, stays out. Only the names, as the rest changes with every release."""

    def names_only(body: str) -> str:
        return json.dumps(sorted(json.loads(body)))

    whole: list[Step] = [("GET", CONFIG, None)]
    records = await replay(build_app(ledfx, ENDPOINTS), whole, names_only)
    check("hue_openrgb", "config_names", records)


def test_every_golden_has_a_scenario() -> None:
    others = {
        "import",
        "import_not_whole",
        "not_whole",
        "offline",
        "paired_anew",
        "config_names",
    }
    if not updating():
        assert golden_names("hue_openrgb") == {*SCENARIOS, *others}
