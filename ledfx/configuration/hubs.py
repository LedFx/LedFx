"""Hubs: a bridge or a server that several devices share, stored once.

config.json has a hub's address and login in "hubs". The entry of a device behind
it has the hub's id and only the settings of its own:

    "hubs": [{"id": "hub_...", "type": "hue", "name": "Philips Hue bridge",
              "address": "192.0.2.20", "port": 443, "login": {...}}],
    "devices": [{"id": "dev_...", "type": "hue", "hub_id": "hub_...",
                 "config": {"name": "Lounge", "group_name": "Lounge", ...}}]

A running device has both parts in its config, and so has a device in v1, which
knows no hubs. An entry without a hub_id has all its settings itself.
"""

from collections.abc import Mapping

from ledfx.configuration.models import (
    HUB_SETTINGS,
    DeviceEntry,
    HubEntry,
    HubLogin,
    HubType,
    LedFxConfig,
)
from ledfx.ids import IdKind, new_id
from ledfx.names import first_free_name

# Hue bridges take requests at the port of HTTPS alone.
HUE_BRIDGE_PORT = 443

# What a hub has of the bridge at its address, whatever the login is.
KNOWN_BRIDGE = {"bridge_id", "certificate", "found_at"}

HUB_NAMES: Mapping[HubType, str] = {
    "hue": "Philips Hue bridge",
    "openrgb": "OpenRGB server",
}


def hub_of(entry: DeviceEntry, config: LedFxConfig) -> HubEntry | None:
    """The hub that entry names, or None when it names none or it is gone. A hub
    of another type is none for it."""
    for hub in config.hubs:
        if hub.id == entry.hub_id and hub.type == entry.type:
            return hub
    return None


def all_settings(entry: DeviceEntry, config: LedFxConfig) -> dict[str, object] | None:
    """The settings of a stored device with those of its hub, whose address and
    login always count. None when its hub is gone: nothing says then where the
    device is. The only place where both parts come together."""
    if entry.hub_id is None:
        return entry.config
    hub = hub_of(entry, config)
    if hub is None:
        return None
    return own_settings(entry, entry.config) | _settings_from(hub)


def _settings_from(hub: HubEntry) -> dict[str, object]:
    """What a device behind hub has in its config from it."""
    if hub.type == "openrgb":
        return {"ip_address": hub.address, "port": hub.port}
    login = {} if hub.login is None else hub.login.model_dump()
    return {"ip_address": hub.address, **login}


def own_settings(
    entry: DeviceEntry, settings: Mapping[str, object]
) -> dict[str, object]:
    """Of all settings of a device, those that its entry has."""
    if entry.hub_id is None:
        return dict(settings)
    from_hub = HUB_SETTINGS.get(entry.type, frozenset())
    return {name: value for name, value in settings.items() if name not in from_hub}


def store_settings(
    config: LedFxConfig, entry: DeviceEntry, settings: Mapping[str, object]
) -> None:
    """Store all settings of a device: its own in entry, the others in a hub that
    has the same, which is made when there is none. No other device changes with
    it. The hub that entry had goes when nothing is behind it any more."""
    left = entry.hub_id
    if entry.type == "hue" or entry.type == "openrgb":
        hub = _hub_with(config, entry.type, settings, hub_of(entry, config))
        entry.hub_id = hub.id
    entry.config = own_settings(entry, settings)
    _drop_if_unused(config, left)


def remove_device(config: LedFxConfig, device_id: str) -> None:
    """Remove a device's entry, and its hub with the last device behind it."""
    hub_ids = [entry.hub_id for entry in config.devices if entry.id == device_id]
    config.devices = [entry for entry in config.devices if entry.id != device_id]
    for hub_id in hub_ids:
        _drop_if_unused(config, hub_id)


def _hub_with(
    config: LedFxConfig,
    hub_type: HubType,
    settings: Mapping[str, object],
    before: HubEntry | None,
) -> HubEntry:
    """The hub with these settings, made when there is none. before is the one that
    the device had."""
    from_hub = {
        name: value
        for name, value in settings.items()
        if name in HUB_SETTINGS[hub_type] and value is not None
    }
    for hub in config.hubs:
        if hub.type == hub_type and _settings_from(hub) == from_hub:
            return hub
    login = {
        name: value for name, value in from_hub.items() if name in HubLogin.model_fields
    }
    address, port = from_hub["ip_address"], from_hub.get("port", HUE_BRIDGE_PORT)
    # At an address that LedFx found itself, only the known bridge can have given a
    # new login. Anywhere else it can be another bridge by now.
    known: dict[str, object] = {}
    if before is not None and before.was_followed and before.address == address:
        known = before.model_dump(include=KNOWN_BRIDGE)
    hub = HubEntry.model_validate(
        {
            **known,
            "id": new_id(IdKind.HUB, taken={hub.id for hub in config.hubs}),
            "type": hub_type,
            "name": first_free_name(
                HUB_NAMES[hub_type], [hub.name for hub in config.hubs]
            ),
            "address": address,
            "port": port,
            "login": login or None,
        }
    )
    config.hubs = [*config.hubs, hub]
    return hub


def _drop_if_unused(config: LedFxConfig, hub_id: str | None) -> None:
    if hub_id is None or any(entry.hub_id == hub_id for entry in config.devices):
        return
    config.hubs = [hub for hub in config.hubs if hub.id != hub_id]
