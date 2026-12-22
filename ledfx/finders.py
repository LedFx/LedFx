"""How LedFx finds what is attached to its own computer. The searches need the device
classes that name these as their FINDER, so they import them when they run."""

from typing import TYPE_CHECKING

from ledfx.finding import Finder, Seen, has_device_at

if TYPE_CHECKING:
    from ledfx.core import LedFxCore


async def _look_for_launchpad(ledfx: "LedFxCore") -> None:
    from ledfx.launchpad_discovery import look_for_launchpad

    await look_for_launchpad(ledfx)


def _has_launchpad(ledfx: "LedFxCore", seen: Seen) -> bool:
    """A Launchpad device uses the first one attached: there is no second."""
    return any(device.type == "launchpad" for device in ledfx.devices.values())


LAUNCHPAD_FINDER = Finder(
    kind="device",
    next_step="add",
    is_in_use=_has_launchpad,
    search=_look_for_launchpad,
)


async def _look_for_openrgb(ledfx: "LedFxCore") -> None:
    from ledfx.openrgb_discovery import look_for_own_server

    await look_for_own_server(ledfx)


def _uses_openrgb(ledfx: "LedFxCore", seen: Seen) -> bool:
    from ledfx.devices.openrgb import OpenRGB

    return has_device_at(ledfx, seen) and any(
        isinstance(device, OpenRGB) and device.config.port == seen.to_add["port"]
        for device in ledfx.devices.values()
    )


OPENRGB_FINDER = Finder(
    kind="hub",
    next_step="choose",
    is_in_use=_uses_openrgb,
    search=_look_for_openrgb,
    is_on_this_computer=True,
    has_to_be_on="Start the SDK server in OpenRGB, on the computer that runs LedFx",
)
