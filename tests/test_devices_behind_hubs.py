"""Hue and OpenRGB devices that run while their bridge or server is a hub in the
config."""

import copy
import json
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from ledfx.api.config import ConfigEndpoint
from ledfx.configuration.hubs import all_settings
from ledfx.configuration.migrations import CURRENT_SCHEMA_VERSION
from ledfx.configuration.migrations.hubs import give_devices_hubs
from ledfx.configuration.migrations.report import MigrationReport
from ledfx.configuration.models import DeviceEntry, HubEntry, LedFxConfig
from ledfx.devices import Device
from ledfx.devices.hue import HueDevice
from ledfx.errors import NotReady
from ledfx.hubs import _Answer
from ledfx.hue_bridge import ANOTHER_BRIDGE
from ledfx.trouble import trouble_after_failure
from tests.test_hue_native_lifecycle import ZONE, FakeBridge, FakeSenders
from tests.test_utilities.device_core import core_on_a_fake_network
from tests.test_utilities.fake_ledfx import fake_ledfx, give_real_store
from tests.test_utilities.logged import logged
from tests.v1_golden.harness import Step, build_app, replay

Entry = dict[str, object]


def hue(device_id: str, **changes: object) -> Entry:
    config = {
        "name": device_id,
        "ip_address": "127.0.0.1",
        "group_name": "Room",
        "username": "user",
        "clientkey": "11" * 16,
        "entertainment_id": ZONE,
        "pixel_count": 2,
        "channel_ids": [7, 12],
    }
    return {"id": device_id, "type": "hue", "config": {**config, **changes}}


@pytest.fixture
def bridge() -> Iterator[FakeBridge]:
    fake = FakeBridge()
    fake.zone_names = ["Room", "Hall"]
    with (
        patch("ledfx.devices.hue.requests.request", side_effect=fake.request),
        patch("ledfx.devices.hue.connected_only_to", fake.connected_only_to),
        patch("ledfx.devices.hue.HueSender", side_effect=FakeSenders()),
    ):
        yield fake


@pytest.fixture
async def core(
    bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[MagicMock]:
    """Lounge and Hall are behind one hub."""
    devices: list[object] = [hue("Lounge"), hue("Hall", group_name="Hall")]
    stored = give_devices_hubs({"devices": devices}, MigrationReport())
    async with core_on_a_fake_network(monkeypatch, stored) as core:
        yield core


def device_of(core: MagicMock, device_id: str) -> HueDevice:
    device = core.devices.get(device_id)
    assert isinstance(device, HueDevice)
    return device


def stored_settings(core: MagicMock, device_id: str) -> dict[str, object]:
    entry = core.config_store.device_entry(device_id)
    settings = all_settings(entry, core.config)
    assert settings is not None
    return settings


def logins_in(core: MagicMock) -> list[str | None]:
    return [hub.login.username for hub in core.config.hubs if hub.login is not None]


async def test_a_device_runs_with_its_hubs_address_and_login(core: MagicMock) -> None:
    assert len(core.config.hubs) == 1
    config = device_of(core, "Hall").config
    assert config.ip_address == "127.0.0.1"
    assert config.username == "user"
    assert config.group_name == "Hall"


async def test_a_new_login_of_one_device_leaves_the_others_alone(
    core: MagicMock,
) -> None:
    changes = {"username": "mine", "clientkey": "33" * 16}
    core.devices.update_device_config(device_of(core, "Lounge"), changes)

    assert stored_settings(core, "Lounge")["username"] == "mine"
    assert stored_settings(core, "Hall")["username"] == "user"
    assert logins_in(core) == ["user", "mine"]


async def test_what_a_device_finds_out_itself_leaves_its_hub_alone(
    core: MagicMock,
) -> None:
    """It can store that from another thread, where no hub may be made."""
    device = device_of(core, "Lounge")
    hubs = copy.deepcopy(core.config.hubs)
    entry = core.config_store.device_entry("Lounge")

    device._set_config_values(pixel_count=7)

    assert entry.config["pixel_count"] == 7
    assert not {"ip_address", "username", "clientkey"} & entry.config.keys()
    assert core.config.hubs == hubs


async def test_a_login_from_a_new_pairing_at_the_start_is_stored(
    core: MagicMock, bridge: FakeBridge
) -> None:
    bridge.revoked_usernames = {"user"}
    await core.devices.async_initialize_devices()

    assert stored_settings(core, "Lounge")["username"] == "paired"
    assert stored_settings(core, "Hall")["username"] == "paired"
    assert logins_in(core) == ["paired"]


async def test_a_bridge_makes_one_login_for_all_of_its_devices(
    core: MagicMock, bridge: FakeBridge
) -> None:
    """One asks for it at the start, and the others have it then. The hub stays the
    one that people named."""
    core.config.hubs[0].name = "Upstairs"
    before = core.config.hubs[0].id
    trouble = trouble_after_failure(None, "Pair it again")
    core.hubs._answers[before] = _Answer(core.config.hubs[0], trouble)
    bridge.revoked_usernames = {"user"}
    bridge.next_usernames = ["first", "second"]
    not_loaded = core.config.devices[0].model_copy(update={"id": "odd"}, deep=True)
    not_loaded.config["hue_application_id"] = "old"
    core.config.devices.append(not_loaded)
    await core.devices.async_initialize_devices()

    (hub,) = core.config.hubs
    assert (hub.id, hub.name) == (before, "Upstairs")
    assert core.hubs.trouble_of(hub.id) is None
    assert hub.login.username == "first"
    assert bridge.next_usernames == ["second"]
    for device_id in ("Lounge", "Hall"):
        assert device_of(core, device_id).config.username == hub.login.username
        assert stored_settings(core, device_id)["username"] == hub.login.username
    assert "hue_application_id" not in not_loaded.config


async def test_the_first_device_behind_a_bridge_fails_and_the_others_go_on(
    core: MagicMock, bridge: FakeBridge, caplog: pytest.LogCaptureFixture
) -> None:
    bridge.zone_names = ["Hall"]
    await core.devices.async_initialize_devices()
    (warning,) = logged(caplog, "ledfx.devices")
    assert "Lounge" in warning.getMessage()
    assert stored_settings(core, "Hall")["entertainment_id"]


async def test_only_devices_behind_a_hue_bridge_wait_for_the_first(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A server makes no login."""
    core.config.hubs[0] = core.config.hubs[0].model_copy(update={"type": "openrgb"})
    together: list[list[str]] = []
    set_up = core.devices._set_up_together

    async def noted(devices: list[Device]) -> list[tuple[Device, BaseException | None]]:
        together.append([device.id for device in devices])
        return await set_up(devices)

    monkeypatch.setattr(core.devices, "_set_up_together", noted)
    await core.devices.async_initialize_devices()
    assert sorted(together) == [["Hall"], ["Lounge"]]


async def test_a_login_from_a_new_pairing_is_stored_when_the_area_is_not_found(
    core: MagicMock, bridge: FakeBridge
) -> None:
    bridge.revoked_usernames = {"user"}
    bridge.zone_names = ["Hall"]
    await core.devices.async_initialize_devices()

    assert stored_settings(core, "Lounge")["username"] == "paired"


def start_with_a_known_bridge(core: MagicMock) -> None:
    (hub,) = core.config.hubs
    hub.bridge_id, hub.certificate = "001788fffeaabbcc", "c" * 64
    for device_id in ("Lounge", "Hall"):
        core.devices.destroy(device_id)
    core.devices.create_from_config(core.config.devices)


async def test_only_the_bridge_that_a_hub_knows_gets_requests(
    core: MagicMock, bridge: FakeBridge
) -> None:
    start_with_a_known_bridge(core)
    await core.devices.async_initialize_devices()
    assert set(bridge.insisted) == {("127.0.0.1", "c" * 64)}


async def test_a_new_login_that_somebody_enters_is_for_whoever_is_there(
    core: MagicMock, bridge: FakeBridge
) -> None:
    start_with_a_known_bridge(core)
    core.virtuals.remove_device("Hall")
    changes = {"username": "its", "clientkey": "33" * 16}
    core.devices.update_device_config(device_of(core, "Lounge"), changes)
    (hub,) = core.config.hubs
    assert (hub.login.username, hub.certificate) == ("its", None)
    assert device_of(core, "Lounge")._certificate() is None


async def test_another_bridge_gets_no_device_and_the_reason_is_for_people(
    core: MagicMock, bridge: FakeBridge
) -> None:
    core.virtuals.remove_device("Hall")
    (hub,) = core.config.hubs
    hub.bridge_id, hub.certificate = "001788fffeaabbcc", "c" * 64
    bridge.certificate = "d" * 64
    hall = hue("Hall", group_name="Hall")["config"]
    with pytest.raises(NotReady) as refused:
        await core.devices.add("hue", hall)
    assert refused.value.told == ANOTHER_BRIDGE


async def test_a_login_that_a_bridge_makes_while_a_device_is_added_is_its_hubs(
    core: MagicMock, bridge: FakeBridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bridge forgot LedFx just after it was asked."""
    core.virtuals.remove_device("Hall")
    monkeypatch.setattr(core.hubs, "ensure_usable", AsyncMock())
    (hub,) = core.config.hubs
    bridge.revoked_usernames = {"user"}
    config = {"name": "Hall", "group_name": "Hall"}
    device = await core.devices.add("hue", config, hub)

    (now,) = core.config.hubs
    assert (now.id, now.login.username) == (hub.id, "paired")
    assert core.hubs.id_for_device(device.id) == hub.id
    assert {d.config.username for d in core.devices.values()} == {"paired"}


async def test_a_device_added_behind_a_known_bridge_keeps_to_it(
    core: MagicMock, bridge: FakeBridge
) -> None:
    start_with_a_known_bridge(core)
    core.virtuals.remove_device("Hall")
    hall = hue("Hall", group_name="Hall")["config"]
    added = await core.devices.add_new_device("hue", hall)
    assert device_of(core, added.id)._certificate() == "c" * 64
    # From its first request on.
    assert set(bridge.insisted) == {("127.0.0.1", "c" * 64)}


async def test_a_new_pairing_keeps_which_bridge_it_is(
    core: MagicMock, bridge: FakeBridge
) -> None:
    start_with_a_known_bridge(core)
    bridge.revoked_usernames = {"user"}
    await core.devices.async_initialize_devices()
    (hub,) = core.config.hubs
    assert logins_in(core) == ["paired"]
    assert (hub.bridge_id, hub.certificate) == ("001788fffeaabbcc", "c" * 64)


async def test_an_address_set_by_hand_may_have_any_bridge(core: MagicMock) -> None:
    start_with_a_known_bridge(core)
    changes = {"ip_address": "127.0.0.2"}
    core.devices.update_device_config(device_of(core, "Lounge"), changes)
    (_, hub) = core.config.hubs
    assert (hub.address, hub.bridge_id, hub.certificate) == ("127.0.0.2", None, None)


async def test_an_add_that_fails_leaves_no_hub(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Nothing is behind this one, and it stays.
    core.config.hubs.append(
        HubEntry(
            id="hub_empty", type="openrgb", name="PC", address="192.0.2.9", port=6742
        )
    )
    hubs = list(core.config.hubs)
    failing = MagicMock(side_effect=RuntimeError("no virtual"))
    monkeypatch.setattr(core.virtuals, "add_for_device", failing)
    new = {"name": "New", "ip_address": "127.0.0.8", "group_name": "Room"}

    with pytest.raises(RuntimeError, match="no virtual"):
        await core.devices.add_new_device("hue", new)

    assert core.config.hubs == hubs
    assert len(core.config.devices) == 2


async def test_a_hub_with_a_new_login_or_device_is_asked_at_once(
    core: MagicMock, bridge: FakeBridge
) -> None:
    with patch.object(core.hubs, "check_changed") as check_changed:
        bridge.revoked_usernames = {"user"}
        await core.devices.async_initialize_devices()
        check_changed.assert_called_with()
        check_changed.reset_mock()
        new = {"name": "New", "ip_address": "127.0.0.8", "group_name": "Room"}
        await core.devices.add_new_device("hue", new)
        check_changed.assert_called_once_with()


async def test_a_device_whose_hub_is_gone_is_not_loaded(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    stored = give_devices_hubs({"devices": [hue("Lounge")]}, MigrationReport())
    async with core_on_a_fake_network(monkeypatch, {**stored, "hubs": []}) as core:
        assert core.devices.get("Lounge") is None
        assert [entry.id for entry in core.devices.not_loaded()] == ["Lounge"]
        (warning,) = logged(caplog, "ledfx.devices")
        assert "Lounge" in warning.getMessage()


async def test_a_repaired_setting_does_not_bring_the_login_into_the_device(
    monkeypatch: pytest.MonkeyPatch, bridge: FakeBridge
) -> None:
    broken = hue("Lounge", refresh_rate="fast")
    stored = give_devices_hubs({"devices": [broken]}, MigrationReport())
    async with core_on_a_fake_network(monkeypatch, stored) as core:
        assert device_of(core, "Lounge").config.username == "user"
        (entry,) = core.config.devices
        assert not {"ip_address", "username", "clientkey"} & entry.config.keys()
        assert isinstance(entry.config["refresh_rate"], int)


async def test_v1_shows_a_device_of_no_known_type_that_names_a_hub(
    core: MagicMock,
) -> None:
    entry = {"id": "odd", "type": "gone", "hub_id": "hub_0", "config": {"name": "Odd"}}
    core.config.devices.append(DeviceEntry.model_validate(entry))
    steps: list[Step] = [("GET", "/api/config", ["devices"])]
    (answer,) = await replay(build_app(core, (ConfigEndpoint,)), steps)
    assert '\\"id\\": \\"odd\\", \\"type\\": \\"gone\\"' in json.dumps(answer)


@pytest.mark.parametrize("version", [13, CURRENT_SCHEMA_VERSION])
async def test_what_v1_exports_comes_back_with_hubs(
    tmp_path: Path, version: int
) -> None:
    """v1 exports whole devices, in a file that says it is of the version that LedFx
    had then."""
    core = fake_ledfx()
    give_real_store(core, tmp_path)
    exported: Entry = {
        "schema_version": version,
        "devices": [hue("Lounge"), hue("Hall", group_name="Hall")],
    }
    await core.settings.import_config(exported, take_access_settings=False)

    config = core.config
    assert isinstance(config, LedFxConfig)
    assert len(config.hubs) == 1
    assert {device.hub_id for device in config.devices} == {config.hubs[0].id}
