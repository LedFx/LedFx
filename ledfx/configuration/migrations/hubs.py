"""schema_version 12 -> 13: a Hue bridge or an OpenRGB server is stored once.

Every device had the address of its bridge or server, and a Hue the login too.
Now they are in a hub, which the device names (ledfx.configuration.hubs). Hue
devices with one address and one login get one hub, and so do OpenRGB devices
with one address and one port.

A hub's id is computed from the id of its first device, so the same file always
gives the same ids. The mark of an export without secrets goes to the hub with
the login that was left out.

The step is idempotent: a device that names a hub is left alone. So is one whose
address, port or login can't be read. It works as before, or fails as before, and
the report says so. An import runs the step on every file: v1 exports devices
without hubs in a file of the current version.
"""

from dataclasses import dataclass

from ledfx.configuration.migrations.report import (
    Cause,
    MigrationReport,
    id_in_path,
    thing_with_old_id,
)
from ledfx.ids import IdKind, id_from_place
from ledfx.names import first_free_name

RawEntry = dict[str, object]

_HUE_PORT = 443
_OPENRGB_PORT = 6742
_LOGIN = ("clientkey", "username")
_FROM_HUB = {"hue": {"ip_address", *_LOGIN}, "openrgb": {"ip_address", "port"}}
_NAMES = {"hue": "Philips Hue bridge", "openrgb": "OpenRGB server"}
_MARK = "secrets_left_out"
_UNREADABLE = Cause(
    "unreadable_hub",
    "LedFx can't read the address, port or login of its bridge or server:"
    " enter the address again, or remove the device and add it again",
)


@dataclass(frozen=True)
class _Place:
    """Where a device says its bridge or server is, and its login there."""

    type: str
    address: str
    port: int
    username: str | None
    clientkey: str | None


def give_devices_hubs(raw: RawEntry, report: MigrationReport) -> RawEntry:
    devices = raw.get("devices")
    stored_hubs = raw.get("hubs", [])
    if not isinstance(devices, list) or not isinstance(stored_hubs, list):
        return raw
    hubs: list[object] = list(stored_hubs)
    hub_at: dict[_Place, RawEntry] = {}
    out: list[object] = []
    for device in devices:
        if not _is_behind_a_hub(device):
            out.append(device)
            continue
        device_id, config = str(device["id"]), dict(device["config"])
        place = _place_of(str(device["type"]), config)
        if place is None:
            report.add_kept(
                f"devices.{id_in_path(device_id)}.config",
                _UNREADABLE,
                thing_with_old_id("device", device_id),
            )
            out.append(device)
            continue
        hub = hub_at.get(place)
        if hub is None:
            hub = hub_at[place] = _new_hub(place, device_id, hubs)
            hubs.append(hub)
        out.append(_behind(hub, device, config))
    if not hub_at:
        return raw
    return {**raw, "hubs": hubs, "devices": out}


def _is_behind_a_hub(device: object) -> bool:
    return (
        isinstance(device, dict)
        and device.get("type") in ("hue", "openrgb")
        and device.get("hub_id") is None
        and isinstance(device.get("id"), str)
        and isinstance(device.get("config"), dict)
    )


def _place_of(type_id: str, config: RawEntry) -> _Place | None:
    """None when a part of it can't be read."""
    host = config.get("ip_address")
    if not isinstance(host, str):
        return None
    # As a device's config writes a host name.
    address = host.removesuffix(".").lower()
    if type_id == "openrgb":
        port = config.get("port", _OPENRGB_PORT)
        if type(port) is not int or not 1 <= port <= 65535:
            return None
        return _Place(type_id, address, port, None, None)
    username, clientkey = config.get("username"), config.get("clientkey")
    if not isinstance(username, str | None) or not isinstance(clientkey, str | None):
        return None
    return _Place(type_id, address, _HUE_PORT, username, clientkey)


def _new_hub(place: _Place, device_id: str, hubs: list[object]) -> RawEntry:
    stored = [hub for hub in hubs if isinstance(hub, dict)]
    login = {
        name: value
        for name, value in (
            ("username", place.username),
            ("clientkey", place.clientkey),
        )
        if value is not None
    }
    return {
        "id": id_from_place(
            IdKind.HUB, device_id, 0, {str(hub.get("id")) for hub in stored}
        ),
        "type": place.type,
        "name": first_free_name(
            _NAMES[place.type], [str(hub.get("name")) for hub in stored]
        ),
        "address": place.address,
        "port": place.port,
        "login": login or None,
    }


def _behind(hub: RawEntry, device: RawEntry, config: RawEntry) -> RawEntry:
    """device without what hub has. Its mark for a login goes to hub."""
    from_hub = _FROM_HUB[str(hub["type"])]
    moved = {
        **device,
        "hub_id": hub["id"],
        "config": {name: v for name, v in config.items() if name not in from_hub},
    }
    mark = device.get(_MARK)
    if hub["type"] == "hue" and isinstance(mark, list):
        login_left_out = [name for name in _LOGIN if name in mark]
        if login_left_out:
            hub[_MARK] = login_left_out
        others = [name for name in mark if name not in _LOGIN]
        moved.pop(_MARK)
        if others:
            moved[_MARK] = others
    return moved
