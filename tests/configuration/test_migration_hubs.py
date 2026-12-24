"""The step that stores a Hue bridge or an OpenRGB server once."""

import copy
import json

import pytest

from ledfx.configuration.migrations import MIGRATIONS, run_migrations
from ledfx.configuration.migrations.hubs import give_devices_hubs
from ledfx.configuration.migrations.report import MigrationReport
from ledfx.configuration.models import LedFxConfig
from ledfx.ids import IdKind, is_id

Entry = dict[str, object]

LOGIN = {"username": "u5er", "clientkey": "key-of-the-bridge"}


def hue(device_id: str, **changes: object) -> Entry:
    config = {"name": device_id, "ip_address": "10.0.0.4", "group_name": device_id}
    return {"id": device_id, "type": "hue", "config": {**config, **LOGIN, **changes}}


def openrgb(device_id: str, **changes: object) -> Entry:
    config = {"name": device_id, "ip_address": "10.0.0.5", "port": 6742}
    return {"id": device_id, "type": "openrgb", "config": {**config, **changes}}


def carried_over(*devices: object) -> LedFxConfig:
    raw = give_devices_hubs({"devices": list(devices)}, MigrationReport())
    return LedFxConfig.model_validate(raw)


def test_the_devices_of_one_bridge_share_its_address_and_login() -> None:
    config = carried_over(hue("lounge", udp_port=2101), hue("hall"))

    (bridge,) = config.hubs
    assert is_id(IdKind.HUB, bridge.id)
    assert (bridge.type, bridge.name) == ("hue", "Philips Hue bridge")
    assert (bridge.address, bridge.port) == ("10.0.0.4", 443)
    assert bridge.login is not None
    assert bridge.login.model_dump() == LOGIN
    assert [device.hub_id for device in config.devices] == [bridge.id, bridge.id]
    # The port of the stream is the device's own.
    assert config.devices[0].config == {
        "name": "lounge",
        "group_name": "lounge",
        "udp_port": 2101,
    }


def test_the_devices_of_one_openrgb_server_share_its_address_and_port() -> None:
    config = carried_over(openrgb("board", openrgb_id=0), openrgb("fans", openrgb_id=1))

    (server,) = config.hubs
    assert (server.type, server.name) == ("openrgb", "OpenRGB server")
    assert (server.address, server.port, server.login) == ("10.0.0.5", 6742, None)
    assert config.devices[1].config == {"name": "fans", "openrgb_id": 1}


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (hue("a"), hue("b", username="another")),
        (hue("a"), hue("b", clientkey="another")),
        (hue("a"), hue("b", ip_address="10.0.0.9")),
        (openrgb("a"), openrgb("b", port=6743)),
        (openrgb("a"), openrgb("b", ip_address="10.0.0.9")),
        (hue("a"), openrgb("b", ip_address="10.0.0.4")),
    ],
)
def test_another_address_port_or_login_is_another_hub(
    first: Entry, second: Entry
) -> None:
    config = carried_over(first, second)
    assert len({device.hub_id for device in config.devices}) == 2
    assert len({hub.id for hub in config.hubs}) == 2
    assert len({hub.name for hub in config.hubs}) == 2


def test_one_host_written_in_two_ways_is_one_hub() -> None:
    config = carried_over(
        hue("a", ip_address="Bridge.Local."), hue("b", ip_address="bridge.local")
    )
    assert [hub.address for hub in config.hubs] == ["bridge.local"]


def test_a_hue_that_was_never_paired_has_a_hub_without_a_login() -> None:
    config = carried_over(hue("a", username=None, clientkey=None))
    assert [hub.login for hub in config.hubs] == [None]


@pytest.mark.parametrize(
    "device",
    [
        hue("a", ip_address=None),
        hue("a", username=5),
        hue("a", clientkey=["key-of-the-bridge"]),
        openrgb("a", port="six"),
        openrgb("a", port=0),
        openrgb("a", port=True),
    ],
)
def test_a_device_it_cannot_read_stays_and_is_reported(device: Entry) -> None:
    raw: Entry = {"devices": [device, hue("b")]}
    report = MigrationReport()
    out = give_devices_hubs(copy.deepcopy(raw), report)

    devices = out["devices"]
    assert isinstance(devices, list)
    assert devices[0] == device
    assert "hub_id" in devices[1]
    (kept,) = report.kept
    assert kept["path"] == "devices.a.config"
    assert kept["code"] == "unreadable_hub"
    assert kept["thing"] == {"kind": "device", "id": "a"}
    assert "key-of-the-bridge" not in json.dumps(report.kept)


@pytest.mark.parametrize(
    "raw",
    [
        {},
        {"devices": "none"},
        {"devices": [None, 7, {}, {"type": "hue"}, {"id": 5, "type": "hue"}]},
        {"devices": [{"id": "a", "type": "hue", "config": None}]},
        {"devices": [{"id": "a", "type": ["hue"], "config": {}}]},
        {"devices": [{"id": "a", "type": "wled", "config": {"ip_address": "w"}}]},
        {"devices": [hue("a")], "hubs": "none"},
    ],
)
def test_what_is_no_hue_or_openrgb_device_is_left_alone(raw: Entry) -> None:
    report = MigrationReport()
    assert give_devices_hubs(copy.deepcopy(raw), report) == raw
    assert report.is_empty


def test_the_same_file_gives_the_same_ids_and_a_second_run_changes_nothing() -> None:
    raw: Entry = {"devices": [hue("a"), hue("b"), openrgb("c")]}
    before = copy.deepcopy(raw)
    once = give_devices_hubs(raw, MigrationReport())
    assert raw == before
    assert give_devices_hubs(raw, MigrationReport()) == once
    assert give_devices_hubs(once, MigrationReport()) == once


def test_a_device_without_a_hub_joins_a_file_that_has_hubs() -> None:
    once = give_devices_hubs({"devices": [hue("a")]}, MigrationReport())
    devices = once["devices"]
    assert isinstance(devices, list)
    # The same id: its hub's id would be the one that is there.
    mixed: Entry = {**once, "devices": [*devices, hue("a", ip_address="10.0.0.9")]}
    config = LedFxConfig.model_validate(give_devices_hubs(mixed, MigrationReport()))
    assert len({hub.id for hub in config.hubs}) == 2
    assert [hub.name for hub in config.hubs] == [
        "Philips Hue bridge",
        "Philips Hue bridge (2)",
    ]


def test_the_mark_of_a_login_that_was_left_out_goes_to_the_hub() -> None:
    entry = hue("a", username=None, clientkey=None)
    marked = {**entry, "secrets_left_out": ["clientkey", "username"]}
    out = give_devices_hubs({"devices": [marked, hue("b")]}, MigrationReport())
    hubs, devices = out["hubs"], out["devices"]
    assert isinstance(hubs, list)
    assert isinstance(devices, list)
    assert hubs[0]["secrets_left_out"] == ["clientkey", "username"]
    assert "secrets_left_out" not in hubs[1]
    assert "secrets_left_out" not in devices[0]


def test_a_config_of_an_old_version_gets_hubs() -> None:
    raw: Entry = {
        "configuration_version": "2.3.6",
        "devices": [hue("lounge"), hue("hall")],
    }
    out = run_migrations(raw)
    config = LedFxConfig.model_validate({k: out[k] for k in ("hubs", "devices")})
    assert len(config.hubs) == 1
    assert out == run_migrations(raw)
    assert any(step.migrate is give_devices_hubs for step in MIGRATIONS)
