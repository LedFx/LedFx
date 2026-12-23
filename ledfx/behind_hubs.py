"""What is behind a hub: the entertainment areas of a Hue bridge, and the devices of
an OpenRGB server. The bridge or server is asked each time."""

import hashlib
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from openrgb.orgb import Device as ServerDevice

from ledfx.configuration.models import DeviceEntry, HubEntry, HubType
from ledfx.devices.hue import is_streamed_here
from ledfx.hue_bridge import Area, HubTrouble, areas_of, looked_up
from ledfx.names import reported_name
from ledfx.openrgb_discovery import ask_for_devices, can_be_driven
from ledfx.trouble import TroubleCode

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

NAME_IS_TAKEN = "Another area has this name already: rename this one in the Hue app"


@dataclass(frozen=True)
class DeviceToAdd:
    """All that adding a device behind a hub takes."""

    type: HubType
    hub_id: str
    config: dict[str, str | int]


@dataclass(frozen=True)
class BehindHub:
    """What LedFx can have as a device behind a hub."""

    # Stays the same from one time to the next, when others come or go that the hub
    # can tell from it.
    key: str
    name: str
    # None for a device of an OpenRGB server, which doesn't say.
    light_count: int | None
    # The colours that LedFx sends: one for each pixel of the device.
    led_count: int
    # The device that LedFx has for it.
    device_id: str | None
    # None when it can't be told.
    used_by_another_app: bool | None
    # None while it can't be added, and cannot_add says why.
    add: DeviceToAdd | None
    cannot_add: str | None


async def what_is_behind(ledfx: "LedFxCore", hub_id: str) -> list[BehindHub]:
    """Raises NotFound without such a hub, NeedsPairing when a bridge doesn't accept
    LedFx, NotReady when the bridge or server can't be used, and Conflict when the
    hub was changed meanwhile. Loop only."""
    hub = ledfx.hubs.get_or_raise(hub_id)
    try:
        if hub.type == "hue":
            behind = await _areas(ledfx, hub)
        else:
            behind = await _devices_of_server(ledfx, hub)
    except HubTrouble as trouble:
        raise ledfx.hubs.refusal(hub, trouble) from trouble
    ledfx.hubs.ensure_still(hub)
    ledfx.hubs.answered(hub)
    return behind


async def _areas(ledfx: "LedFxCore", hub: HubEntry) -> list[BehindHub]:
    access = await ledfx.hubs.access_to(hub)
    areas = await areas_of(access, hub.port)
    entries = _entries_behind(ledfx, hub)
    names = [reported_name(area.name, otherwise="Entertainment area") for area in areas]
    # A device finds its area by the name, and there is one device for each name.
    taken = {_group_name(entry) for entry in entries}
    behind: list[BehindHub] = []
    for area, name, free_name in zip(
        areas, names, _free_names(ledfx, names), strict=True
    ):
        device_id = _device_for(area, areas, entries)
        is_taken = device_id is None and area.name.lower() in taken
        taken.add(area.name.lower())
        to_add = DeviceToAdd(
            "hue", hub.id, {"name": free_name, "group_name": area.name}
        )
        behind.append(
            BehindHub(
                key=area.id,
                name=name,
                light_count=area.light_count,
                led_count=area.channel_count,
                device_id=device_id,
                used_by_another_app=area.is_active
                and not is_streamed_here(access.address, area.id),
                add=None if is_taken else to_add,
                cannot_add=NAME_IS_TAKEN if is_taken else None,
            )
        )
    return behind


def _group_name(entry: DeviceEntry) -> str:
    """Of the area that a Hue device looks for, as the names are compared."""
    return str(entry.config.get("group_name", "")).lower()


def _device_for(
    area: Area, areas: Sequence[Area], entries: Sequence[DeviceEntry]
) -> str | None:
    """The one that has streamed to it, or that will look for it by its name."""
    known = {other.id for other in areas}
    for entry in entries:
        streams_to = entry.config.get("entertainment_id")
        if streams_to == area.id:
            return entry.id
        if streams_to not in known and _group_name(entry) == area.name.lower():
            return entry.id
    return None


async def _devices_of_server(ledfx: "LedFxCore", hub: HubEntry) -> list[BehindHub]:
    address = await looked_up(hub.address)
    try:
        devices = await ask_for_devices(address, hub.port)
    except OSError as error:
        raise HubTrouble(
            "No OpenRGB server answers at its address", TroubleCode.NO_ANSWER
        ) from error
    ids = {
        entry.config.get("openrgb_id", 0): entry.id
        for entry in _entries_behind(ledfx, hub)
    }
    drivable = [
        (key, device)
        for key, device in zip(_keys(devices), devices, strict=True)
        if can_be_driven(device)
    ]
    names = _numbered(
        [
            reported_name(device.name, otherwise=f"OpenRGB device {device.id}")
            for _, device in drivable
        ]
    )
    return [
        BehindHub(
            key=key,
            name=name,
            light_count=None,
            led_count=len(device.leds),
            device_id=ids.get(device.id),
            used_by_another_app=None,
            add=DeviceToAdd(
                "openrgb",
                hub.id,
                {
                    "name": free_name,
                    "openrgb_id": device.id,
                    "pixel_count": len(device.leds),
                },
            ),
            cannot_add=None,
        )
        for (key, device), name, free_name in zip(
            drivable, names, _free_names(ledfx, names), strict=True
        )
    ]


def _numbered(names: Sequence[str]) -> list[str]:
    """Those that several devices have get a number: "RAM 1" and "RAM 2"."""
    count = Counter(names)
    before = Counter[str]()
    numbered: list[str] = []
    for name in names:
        before[name] += 1
        numbered.append(f"{name} {before[name]}" if count[name] > 1 else name)
    return numbered


def _free_names(ledfx: "LedFxCore", names: Sequence[str]) -> list[str]:
    """A name for each device to add, which no other has: they can all be added."""
    free: list[str] = []
    for name in names:
        free.append(ledfx.devices.first_free_name(name, also_taken=free))
    return free


def _keys(devices: Sequence[ServerDevice]) -> list[str]:
    """The server numbers its devices anew when one comes or goes. What it says of
    each stays: its name, serial number and place in the computer. Those that are
    the same in all three are told apart by their order."""
    same = Counter[str]()
    keys: list[str] = []
    for device in devices:
        about = device.metadata
        said = repr((device.name, about.serial, about.location)).encode()
        digest = hashlib.blake2s(said, digest_size=8).hexdigest()
        same[digest] += 1
        keys.append(f"{digest}-{same[digest]}")
    return keys


def _entries_behind(ledfx: "LedFxCore", hub: HubEntry) -> list[DeviceEntry]:
    return [entry for entry in ledfx.config.devices if entry.hub_id == hub.id]
