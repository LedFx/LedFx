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

from ledfx.configuration.fields import fps_validator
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
KNOWN_BRIDGE = {"bridge_id", "certificate"}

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
    return own_settings(entry, entry.config) | settings_from(hub)


def settings_from(hub: HubEntry) -> dict[str, object]:
    """What a device behind hub has in its config from it."""
    if hub.type == "openrgb":
        return {"ip_address": hub.address, "port": hub.port}
    login = {} if hub.login is None else hub.login.model_dump()
    return {"ip_address": hub.address, **login}


def own_settings(
    entry: DeviceEntry, settings: Mapping[str, object]
) -> dict[str, object]:
    """Of all settings of a device, those that its entry has.

    A frame rate that an older LedFx saved stays as it is until somebody chooses another:
    the device runs with the next lower one that LedFx draws, 60 for 62."""
    saved = entry.config.get("refresh_rate")
    if isinstance(saved, int) and fps_validator(saved) == settings.get("refresh_rate"):
        settings = {**settings, "refresh_rate": saved}
    if entry.hub_id is None:
        return dict(settings)
    from_hub = HUB_SETTINGS.get(entry.type, frozenset())
    return {name: value for name, value in settings.items() if name not in from_hub}


def store_settings(
    config: LedFxConfig, entry: DeviceEntry, settings: Mapping[str, object]
) -> None:
    """Store all settings of a device: its own in entry, the others in a hub that
    has the same. When there is none, the hub that entry had gets them, or a new one
    while other devices are behind that: none of those changes with it. The hub that
    entry had goes when nothing is behind it any more."""
    left = entry.hub_id
    if entry.type == "hue" or entry.type == "openrgb":
        before = hub_of(entry, config)
        others = [other for other in config.devices if other is not entry]
        is_alone = all(other.hub_id != left for other in others)
        hub = _hub_with(config, entry.type, settings, before, is_alone=is_alone)
        entry.hub_id = hub.id
    entry.config = own_settings(entry, settings)
    drop_if_unused(config, left)


def drop_if_unused(config: LedFxConfig, hub_id: str | None) -> None:
    """Remove a hub, unless a device is behind it."""
    if hub_id is None or any(entry.hub_id == hub_id for entry in config.devices):
        return
    config.hubs = [hub for hub in config.hubs if hub.id != hub_id]


def hub_with_same(
    config: LedFxConfig, hub_type: str, settings: Mapping[str, object]
) -> HubEntry | None:
    """The hub that has the address and login of these settings of a device."""
    from_hub = {
        name: value
        for name, value in settings.items()
        if name in HUB_SETTINGS.get(hub_type, ()) and value is not None
    }
    for hub in config.hubs:
        if hub.type == hub_type and settings_from(hub) == from_hub:
            return hub
    return None


def _hub_with(
    config: LedFxConfig,
    hub_type: HubType,
    settings: Mapping[str, object],
    before: HubEntry | None,
    *,
    is_alone: bool,
) -> HubEntry:
    """The hub with these settings, made when there is none. before is the one that
    the device had. When it is alone there, that one changes, and keeps its id and
    the name that people gave it. Which bridge accepts another login, LedFx has to
    learn first."""
    from_hub = {
        name: value
        for name, value in settings.items()
        if name in HUB_SETTINGS[hub_type] and value is not None
    }
    same = hub_with_same(config, hub_type, settings)
    if same is not None:
        return same
    login = {
        name: value for name, value in from_hub.items() if name in HubLogin.model_fields
    }
    address, port = from_hub["ip_address"], from_hub.get("port", HUE_BRIDGE_PORT)
    keeps_hub = before is not None and is_alone
    names = {hub.id: hub.name for hub in config.hubs}
    hub = HubEntry.model_validate(
        {
            "id": before.id if keeps_hub else new_id(IdKind.HUB, taken=names),
            "type": hub_type,
            "name": before.name
            if keeps_hub
            else first_free_name(HUB_NAMES[hub_type], names.values()),
            "address": address,
            "port": port,
            "login": login or None,
        }
    )
    if hub.id in names:
        config.hubs = [hub if own.id == hub.id else own for own in config.hubs]
    else:
        config.hubs = [*config.hubs, hub]
    return hub
