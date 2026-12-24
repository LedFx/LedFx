"""v1 goldens for the devices family: /api/devices, /api/devices/{device_id}
and /api/ping/{device_id}.

Recorded before the family's logic moved into the DeviceManager; every later
change must keep these bytes, except where a commit re-records a golden on
purpose and says so. Each golden ends with the device entries LedFx stored,
and whether it asked for a save. Regenerate with:

    LEDFX_UPDATE_GOLDENS=1 uv run pytest tests/v1_golden -q
"""

import json
from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from ledfx.api import RestEndpoint
from ledfx.api.device import DeviceEndpoint
from ledfx.api.devices import DevicesEndpoint
from ledfx.api.ping import InfoEndpoint as PingEndpoint
from ledfx.api.virtual import VirtualEndpoint
from ledfx.devices import Device
from tests.test_nanoleaf_answers import BROKEN_HTTP, CUT_OFF, panel_that_answers
from tests.test_utilities.device_core import (
    NO_PERMISSION_ADDRESS,
    STRIP_ADDRESS,
    core_on_a_fake_network,
)
from tests.test_utilities.fake_nanoleaf import TOKEN, running_nanoleaf
from tests.test_utilities.virtuals_core import enter_safe_mode
from tests.v1_golden.harness import (
    Raw,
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
    PingEndpoint,
    VirtualEndpoint,
)

# "desk-lamp" is a device whose own virtual has another id; it runs an effect.
CONFIG: dict[str, object] = {
    "devices": [
        {
            "id": "desk-lamp",
            "type": "dummy",
            "config": {"name": "Desk", "pixel_count": 10},
        },
        {
            "id": "strip",
            "type": "ddp",
            "config": {
                "name": "Strip",
                "ip_address": STRIP_ADDRESS,
                "pixel_count": 20,
            },
        },
        {
            "id": "attic",
            "type": "ddp",
            "config": {"name": "Attic", "ip_address": "gone.invalid"},
        },
        {
            "id": "garage",
            "type": "ddp",
            "config": {"name": "Garage", "ip_address": NO_PERMISSION_ADDRESS},
        },
        {
            "id": "tree",
            "type": "e131",
            "config": {"name": "Tree", "transmission": "multicast", "universe": 1},
        },
        {
            "id": "arch",
            "type": "e131",
            "config": {"name": "Arch", "transmission": "multicast", "universe": 10},
        },
    ],
    "virtuals": [
        {
            "id": "desk-light",
            "is_device": "desk-lamp",
            "config": {"name": "Desk"},
            "segments": [["desk-lamp", 0, 9, False]],
            "effect": {"type": "single_color", "config": {}},
        },
        {
            "id": "strip",
            "is_device": "strip",
            "config": {"name": "Strip"},
            "segments": [["strip", 0, 19, False]],
        },
        {
            "id": "shelf",
            "config": {"name": "Shelf"},
            "segments": [["strip", 0, 4, False], ["desk-lamp", 0, 4, False]],
        },
    ],
}

D = "/api/devices"
DESK = f"{D}/desk-lamp"
DESK_LIGHT = "/api/virtuals/desk-light"
DESK_LAYOUT = {"segments": [["desk-lamp", 5, 9, True], ["desk-lamp", 0, 3, False]]}
WHOLE_DESK = {"segments": [["desk-lamp", 0, 9, False]]}


def dummy(**config: object) -> dict[str, object]:
    """The body that creates a dummy device."""
    return {"type": "dummy", "config": config}


def ddp(ip_address: object) -> dict[str, object]:
    return {"type": "ddp", "config": {"name": "New", "ip_address": ip_address}}


def ten_pixels(device_type: str, ip_address: str) -> dict[str, object]:
    config = {"name": device_type, "ip_address": ip_address, "pixel_count": 10}
    return {"type": device_type, "config": config}


def wled(**config: object) -> dict[str, object]:
    return {"type": "wled", "config": config}


SCENARIOS: dict[str, list[Step]] = {
    "read": [
        ("GET", D, None),
        ("GET", DESK, None),
        ("GET", f"{D}/strip", None),
        ("GET", f"{D}/nope", None),
    ],
    "create": [
        ("POST", D, dummy(name="Lamp", pixel_count=5)),
        ("POST", D, dummy(name=" lamp", pixel_count=5)),
        ("POST", D, dummy(name="Shelf", pixel_count=5)),
        ("POST", D, dummy(name=" ", pixel_count=5)),
        ("POST", D, dummy(pixel_count=5)),
        ("POST", D, dummy(name="Zero", pixel_count=0)),
        ("POST", D, {}),
        ("POST", D, {"type": "dummy"}),
        ("POST", D, {"config": {}}),
        ("POST", D, {"type": "nosuch", "config": {}}),
        ("POST", D, {"type": 5, "config": {}}),
        ("POST", D, {"type": "dummy", "config": "x"}),
        ("POST", D, Raw("not json")),
        ("POST", D, [1, 2]),
        ("GET", D, None),
    ],
    # Refused by address, by universe, or because the host is not known.
    "create_address": [
        ("POST", D, ddp(STRIP_ADDRESS)),
        ("POST", D, ddp(5)),
        ("POST", D, ddp("::1")),
        ("POST", D, ddp("gone.invalid")),
        ("POST", D, ddp("not a host")),
        (
            "POST",
            D,
            {
                "type": "e131",
                "config": {"name": "New", "transmission": "multicast", "universe": 1},
            },
        ),
    ],
    "create_wled": [
        ("POST", D, wled(ip_address="wled.test")),
        ("POST", D, wled(ip_address="wled.test", name="Again")),
        ("POST", D, wled()),
        ("POST", D, wled(ip_address="silent.test")),
        ("POST", D, wled(ip_address="printer.test")),
        ("GET", f"{D}/dev_0000000001", None),
        ("POST", f"{D}/dev_0000000001", None),
    ],
    "update": [
        ("PUT", DESK, {"config": {"pixel_count": 8}}),
        ("PUT", DESK, {"config": {"center_offset": 2}}),
        ("PUT", DESK, {"config": {}}),
        ("PUT", DESK, {"config": {"nosuch": 1}}),
        ("PUT", DESK, {"config": {"pixel_count": 0}}),
        ("PUT", DESK, {"config": {"name": "Table"}}),
        ("PUT", DESK, {"config": {"name": "TABLE"}}),
        ("PUT", DESK, {"config": {"name": "strip"}}),
        ("PUT", DESK, {"config": {"name": "Shelf"}}),
        ("PUT", DESK, {"config": {"name": " "}}),
        ("PUT", DESK, {}),
        ("PUT", DESK, {"config": None}),
        ("PUT", DESK, {"config": [1]}),
        ("PUT", DESK, Raw("not json")),
        ("PUT", DESK, [1, 2]),
        ("PUT", f"{D}/arch", {"config": {"universe": 1}}),
        ("PUT", f"{D}/nope", {"config": {}}),
        ("GET", DESK, None),
        ("GET", D, None),
    ],
    # More pixels than the device's protocol takes.
    "update_too_many_pixels": [
        ("PUT", f"{D}/strip", {"config": {"pixel_count": 1431655766}}),
        ("POST", D, ten_pixels("udp", "192.0.2.77")),
        ("PUT", f"{D}/dev_0000000001", {"config": {"pixel_count": 65537}}),
        ("POST", D, ten_pixels("open_pixel_control", "192.0.2.78")),
        ("PUT", f"{D}/dev_0000000003", {"config": {"pixel_count": 21846}}),
        (
            "PUT",
            f"{D}/dev_0000000003",
            {"config": {"pixel_count": 21835, "sync_mode": "UDP"}},
        ),
    ],
    # What a device's new settings do to the segments of its own light.
    "update_own_light": [
        ("POST", DESK_LIGHT, DESK_LAYOUT),
        ("PUT", DESK, {"config": {"center_offset": 2}}),
        ("GET", DESK_LIGHT, None),
        ("POST", DESK_LIGHT, DESK_LAYOUT),
        ("PUT", DESK, {"config": {"pixel_count": 8}}),
        ("GET", DESK_LIGHT, None),
        ("PUT", DESK, {"config": {"pixel_count": 10}}),
        ("POST", DESK_LIGHT, WHOLE_DESK),
        ("PUT", DESK, {"config": {"pixel_count": 12}}),
        ("GET", DESK_LIGHT, None),
    ],
    "activate": [
        ("POST", DESK, None),
        ("POST", f"{D}/nope", None),
    ],
    "delete": [
        ("DELETE", f"{D}/strip", None),
        ("DELETE", f"{D}/strip", None),
        ("DELETE", DESK, None),
        ("GET", D, None),
    ],
    "ping": [
        ("GET", "/api/ping/strip", None),
        ("GET", "/api/ping/desk-lamp", None),
        ("GET", "/api/ping/attic", None),
        ("GET", "/api/ping/garage", None),
        ("GET", "/api/ping/nope", None),
    ],
    # v1 applies a changed config in safe mode, though nothing is saved.
    "safe_mode": [
        ("PUT", DESK, {"config": {"center_offset": 2}}),
        ("PUT", DESK, {"config": {"name": "Table"}}),
        ("POST", DESK, None),
        ("DELETE", DESK, None),
        ("POST", D, dummy(name="Lamp", pixel_count=5)),
        ("GET", D, None),
    ],
}


@pytest.fixture
async def ledfx(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    async with core_on_a_fake_network(monkeypatch, CONFIG) as core:
        yield core


@pytest.mark.parametrize("name", sorted(SCENARIOS))
async def test_v1_devices_family_is_unchanged(name: str, ledfx: MagicMock) -> None:
    if name.startswith("safe_mode"):
        enter_safe_mode(ledfx)
    records = await replay(build_app(ledfx, ENDPOINTS), SCENARIOS[name])
    records.append(
        {
            "stored": [
                # hardware_id came with v2.
                entry.model_dump(mode="json", exclude={"hardware_id"})
                for entry in ledfx.config.devices
            ],
            "save_requested": ledfx.config_store.request_save.called,
        }
    )
    check("devices", name, records)


@pytest.mark.parametrize(
    ("auth_token", "info", "reason", "error"),
    [
        (
            "refused",
            {},
            (
                "The Nanoleaf does not accept this auth_token. Clear it, hold the "
                "Nanoleaf's power button for 5 to 7 seconds, until its lights "
                "flash, then try again"
            ),
            {
                "type": "dict_type",
                "loc": [],
                "msg": "Input should be a valid dictionary",
                "input": None,
            },
        ),
        (
            TOKEN,
            {"name": "Wall"},
            (
                "Wall: something answered, but not like a Nanoleaf (HTTP 200). "
                "Check its IP address and port"
            ),
            {
                "type": "missing",
                "loc": ["model"],
                "msg": "Field required",
                "input": {"name": "Wall"},
            },
        ),
    ],
)
async def test_an_odd_reply_of_a_nanoleaf_is_told_as_a_bad_value(
    ledfx: MagicMock,
    auth_token: str,
    info: dict[str, object],
    reason: str,
    error: object,
) -> None:
    async with running_nanoleaf(info) as panel:
        config = {
            "name": "Wall",
            "ip_address": "127.0.0.1",
            "port": panel.port,
            "auth_token": auth_token,
        }
        [record] = await replay(
            build_app(ledfx, ENDPOINTS),
            [("POST", D, {"type": "nanoleaf", "config": config})],
        )
    assert isinstance(record, dict)
    assert record["status"] == 400
    assert json.loads(str(record["body"])) == {
        "status": "failed",
        "payload": {"type": "error", "reason": reason},
        "errors": [error],
    }


@pytest.mark.parametrize("answer", [BROKEN_HTTP, CUT_OFF], ids=["not HTTP", "cut off"])
async def test_a_broken_answer_of_a_nanoleaf_that_is_paired(
    ledfx: MagicMock, answer: bytes
) -> None:
    async with panel_that_answers(answer) as port:
        config = {"name": "Wall", "ip_address": "127.0.0.1", "port": port}
        [record] = await replay(
            build_app(ledfx, ENDPOINTS),
            [("POST", D, {"type": "nanoleaf", "config": config})],
        )
    assert isinstance(record, dict)
    body = json.loads(str(record["body"]))
    assert body["status"] == "failed"
    reason = body["payload"]["reason"]
    assert "Error creating device: Wall could not fetch Nanoleaf auth token" in reason
    assert "s3cret" not in reason


async def test_a_nanoleaf_that_has_no_leds_is_told_as_a_bad_value(
    ledfx: MagicMock,
) -> None:
    async with running_nanoleaf({"model": "NL72"}) as panel:
        panel.led_count = 0
        config = {"name": "Wall", "ip_address": "127.0.0.1", "port": panel.port}
        [record] = await replay(
            build_app(ledfx, ENDPOINTS),
            [("POST", D, {"type": "nanoleaf", "config": config})],
        )
    assert isinstance(record, dict)
    assert record["status"] == 400
    [error] = json.loads(str(record["body"]))["errors"]
    assert (error["type"], error["loc"]) == ("greater_than_equal", ["pixel_count"])


async def post_with_a_failing(
    ledfx: MagicMock, device: Device, step: str
) -> tuple[object, object, MagicMock]:
    """POST device while its step (a method) raises ValueError: the status,
    the reason, and the device's activate."""
    activate = MagicMock()
    methods = {"activate": activate, "resolve_address": AsyncMock()}
    methods[step].side_effect = ValueError("no luck")
    with patch.multiple(type(device), **methods):
        [record] = await replay(
            build_app(ledfx, ENDPOINTS), [("POST", f"{D}/{device.id}", None)]
        )
    assert isinstance(record, dict)
    body = json.loads(str(record["body"]))
    return record["status"], body["payload"]["reason"], activate


async def test_a_failed_activation_answers_as_any_unexpected_error(
    ledfx: MagicMock,
) -> None:
    device = await ledfx.devices.add_new_device("wled", {"ip_address": "wled.test"})
    status, reason, _ = await post_with_a_failing(ledfx, device, "activate")
    assert (status, reason) == (202, "no luck")


async def test_a_failed_lookup_answers_500_and_activates_nothing(
    ledfx: MagicMock,
) -> None:
    device = await ledfx.devices.add_new_device("wled", {"ip_address": "wled.test"})
    status, reason, activate = await post_with_a_failing(
        ledfx, device, "resolve_address"
    )
    assert (status, reason) == (500, f"Error creating device {device.id}: no luck")
    activate.assert_not_called()


def test_every_golden_has_a_scenario() -> None:
    if not updating():
        assert golden_names("devices") == set(SCENARIOS)
