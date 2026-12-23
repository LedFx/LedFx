"""What is behind a hub: the entertainment areas of a Hue bridge, and the devices of
an OpenRGB server. The bridge or server is asked each time."""

import hashlib
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from openrgb.orgb import Device as ServerDevice

from ledfx.configuration.models import DeviceEntry, HubEntry
from ledfx.devices.hue import is_streamed_here
from ledfx.errors import NeedsPairing, NotReady
from ledfx.hue_bridge import Area, HubTrouble, areas_of, looked_up
from ledfx.names import reported_name
from ledfx.openrgb_discovery import ask_for_devices, can_be_driven
from ledfx.trouble import TroubleCode

if TYPE_CHECKING:
    from ledfx.core import LedFxCore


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
        said = f'"{hub.name}": {trouble.reason}'
        if trouble.code is TroubleCode.WRONG_LOGIN:
            raise NeedsPairing(said) from trouble
        raise NotReady(said) from trouble
    ledfx.hubs.ensure_still(hub)
    return behind


async def _areas(ledfx: "LedFxCore", hub: HubEntry) -> list[BehindHub]:
    access = await ledfx.hubs.access_to(hub)
    areas = await areas_of(access, hub.port)
    entries = _entries_behind(ledfx, hub)
    return [
        BehindHub(
            key=area.id,
            name=reported_name(area.name, otherwise="Entertainment area"),
            light_count=area.light_count,
            led_count=area.channel_count,
            device_id=_device_for(area, areas, entries),
            used_by_another_app=area.is_active
            and not is_streamed_here(access.address, area.id),
        )
        for area in areas
    ]


def _device_for(
    area: Area, areas: Sequence[Area], entries: Sequence[DeviceEntry]
) -> str | None:
    """The one that has streamed to it, or that will look for it by its name."""
    known = {other.id for other in areas}
    for entry in entries:
        streams_to = entry.config.get("entertainment_id")
        if streams_to == area.id:
            return entry.id
        looks_for = str(entry.config.get("group_name", "")).lower()
        if streams_to not in known and looks_for == area.name.lower():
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
    return [
        BehindHub(
            key=key,
            name=reported_name(device.name, otherwise=f"OpenRGB device {device.id}"),
            light_count=None,
            led_count=len(device.leds),
            device_id=ids.get(device.id),
            used_by_another_app=None,
        )
        for key, device in zip(_keys(devices), devices, strict=True)
        if can_be_driven(device)
    ]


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
