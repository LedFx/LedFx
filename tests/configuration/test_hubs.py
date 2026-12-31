"""Devices that share a bridge or a server, as the config stores them."""

from pathlib import Path

import pytest

from ledfx.configuration.hubs import all_settings
from ledfx.configuration.models import DeviceEntry, HubEntry, LedFxConfig
from ledfx.configuration.store import ConfigStore

HUE = {
    "name": "Lounge",
    "ip_address": "10.0.0.4",
    "group_name": "Lounge",
    "username": "u5er",
    "clientkey": "key-of-the-bridge",
}
OPENRGB = {"name": "Board", "ip_address": "10.0.0.5", "port": 6742, "openrgb_id": 0}


@pytest.fixture
def store(tmp_path: Path) -> ConfigStore:
    return ConfigStore(str(tmp_path), LedFxConfig())


def add(store: ConfigStore, device_id: str, type_id: str, **config: object) -> None:
    entry = DeviceEntry.model_validate(
        {"id": device_id, "type": type_id, "config": config}
    )
    store.add_device(entry)


def settings_of(store: ConfigStore, device_id: str) -> dict[str, object] | None:
    entry = store.device_entry(device_id)
    assert entry is not None
    return all_settings(entry, store.data)


def hub_ids(store: ConfigStore) -> list[str | None]:
    return [entry.hub_id for entry in store.data.devices]


def test_a_new_device_goes_behind_the_hub_with_its_address_and_login(
    store: ConfigStore,
) -> None:
    add(store, "a", "hue", **HUE)
    add(store, "b", "hue", **{**HUE, "name": "Hall"})
    add(store, "c", "hue", **{**HUE, "username": "another"})
    add(store, "d", "openrgb", **OPENRGB)
    add(store, "e", "wled", name="Strip", ip_address="10.0.0.4")

    a, b, c, d, e = hub_ids(store)
    assert a == b
    assert len({a, c, d}) == 3
    assert e is None
    assert len(store.data.hubs) == 3
    assert settings_of(store, "a") == HUE
    assert settings_of(store, "d") == OPENRGB
    assert settings_of(store, "e") == {"name": "Strip", "ip_address": "10.0.0.4"}


def test_a_device_with_another_address_leaves_the_others_where_they_are(
    store: ConfigStore,
) -> None:
    add(store, "a", "hue", **HUE)
    add(store, "b", "hue", **HUE)
    moved = {**HUE, "ip_address": "10.0.0.9"}

    store.store_device_settings("a", moved)

    assert settings_of(store, "a") == moved
    assert settings_of(store, "b") == HUE
    store.store_device_settings("a", HUE)
    assert len(set(hub_ids(store))) == 1
    # Nothing is behind the other one any more, so its login is not kept.
    assert len(store.data.hubs) == 1


async def test_what_runs_changes_nothing_in_an_imported_config(
    store: ConfigStore,
) -> None:
    """A pairing can end after the import, before LedFx restarts."""
    imported = LedFxConfig()
    assert await store.replace(imported)
    add(store, "a", "hue", **{**HUE, "username": None, "clientkey": None})
    store.store_device_settings("a", HUE)
    assert [hub.login for hub in store.data.hubs] == [None]


@pytest.mark.parametrize(
    "changes",
    [{"username": "new-login", "clientkey": "ff"}, {"ip_address": "10.0.0.9"}],
)
def test_a_hub_keeps_its_id_and_name_with_its_only_device(
    store: ConfigStore, changes: dict[str, object]
) -> None:
    add(store, "a", "hue", **HUE)
    add(store, "b", "openrgb", **OPENRGB)
    hue_id, server_id = hub_ids(store)
    bridge, server = store.data.hubs
    bridge.name, name_of_server = "Upstairs", server.name
    store.store_device_settings("a", {**HUE, **changes})
    assert hub_ids(store) == [hue_id, server_id]
    assert [hub.name for hub in store.data.hubs] == ["Upstairs", name_of_server]
    assert settings_of(store, "a") == {**HUE, **changes}


def test_a_hub_with_its_only_device_at_another_address_forgets_its_bridge(
    store: ConfigStore,
) -> None:
    """Another bridge can be there."""
    add(store, "a", "hue", **HUE)
    hub = store.data.hubs[0]
    hub.bridge_id, hub.certificate = "0" * 16, "a" * 64
    store.store_device_settings("a", {**HUE, "ip_address": "10.0.0.9"})
    (hub,) = store.data.hubs
    assert (hub.bridge_id, hub.certificate) == (None, None)


def test_a_hub_with_a_new_login_can_be_another_bridge(store: ConfigStore) -> None:
    """Somebody has entered it: LedFx learns whose it is."""
    add(store, "a", "hue", **HUE)
    hub = store.data.hubs[0]
    hub.bridge_id, hub.certificate = "0" * 16, "a" * 64
    store.store_device_settings("a", {**HUE, "username": "new-login"})
    (hub,) = store.data.hubs
    assert (hub.bridge_id, hub.certificate) == (None, None)


def test_a_hub_goes_only_without_a_device(store: ConfigStore) -> None:
    add(store, "a", "hue", **HUE)
    add(store, "b", "hue", **HUE)
    (hub,) = store.data.hubs
    store.remove_device("a")
    store.drop_unused_hubs([hub.id])
    assert store.data.hubs == [hub]
    store.remove_device("b")
    assert store.data.hubs == [hub]
    store.drop_unused_hubs([hub.id])
    assert store.data.hubs == []
    assert "key-of-the-bridge" not in store.serialise()


def test_a_device_whose_hub_is_gone_has_no_settings_to_run_with(
    store: ConfigStore,
) -> None:
    add(store, "a", "hue", **HUE)
    store.data.hubs = []
    assert settings_of(store, "a") is None


def test_a_devices_own_entry_never_changes_what_its_hub_says(
    store: ConfigStore,
) -> None:
    """The entry drops them when it is made. Were they in it all the same, they
    would not count."""
    add(store, "a", "hue", **HUE)
    entry = store.device_entry("a")
    assert entry is not None
    entry.config.update({"ip_address": "10.6.6.6", "username": "x"})
    assert settings_of(store, "a") == HUE

    (hub,) = store.data.hubs
    store.data.hubs = [hub.model_copy(update={"login": None})]
    without_login = {"name": "Lounge", "ip_address": "10.0.0.4", "group_name": "Lounge"}
    assert settings_of(store, "a") == without_login


def test_a_hub_is_none_for_a_device_of_another_type(store: ConfigStore) -> None:
    add(store, "a", "hue", **HUE)
    add(store, "b", "openrgb", **OPENRGB)
    bridge, server = store.data.devices
    server.hub_id = bridge.hub_id
    assert settings_of(store, "b") is None


def test_a_hub_of_a_development_version_is_read() -> None:
    hub = {"id": "hub_1", "type": "hue", "name": "Bridge", "port": 443}
    stored = {**hub, "address": "192.0.2.4", "found_at": "192.0.2.4"}
    entry = HubEntry.model_validate(stored)
    assert entry.address == "192.0.2.4"
    assert "found_at" not in entry.model_dump()


def test_no_login_is_in_the_text_of_an_entry(store: ConfigStore) -> None:
    add(store, "a", "hue", **HUE)
    for text in (repr(store.data.hubs), repr(store.data.devices), str(store.data)):
        assert "key-of-the-bridge" not in text
        assert "u5er" not in text


def test_the_config_reads_what_it_wrote(store: ConfigStore) -> None:
    add(store, "a", "hue", **HUE)
    add(store, "b", "openrgb", **OPENRGB)
    assert store.save_now()
    again = ConfigStore.load(store.config_dir)
    assert again.data.hubs == store.data.hubs
    assert again.data.devices == store.data.devices
