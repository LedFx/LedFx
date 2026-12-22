"""Finding the Launchpad attached to LedFx's machine. A search adds nothing."""

import asyncio
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from typing_extensions import TypedDict

from ledfx.configuration.fields import DeviceIdStr
from ledfx.devices.launchpad import LaunchpadDevice, attached_launchpad
from ledfx.errors import Unavailable

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

# How long the machine has to list its MIDI ports: it takes well under a second.
MIDI_TIMEOUT_S = 10.0


class LaunchpadConfigToAdd(TypedDict):
    """All that adding a Launchpad takes."""

    # Its model's name, numbered if that is in use: "Launchpad Mk2 (2)".
    name: str
    pixel_count: int
    rows: int


@dataclass(frozen=True)
class FoundLaunchpad:
    """The Launchpad attached to LedFx's machine. To add it, create a device
    with this type and config."""

    type: Literal["launchpad"]
    name: str
    config: LaunchpadConfigToAdd
    # The device LedFx had for it when it was found.
    device_id: DeviceIdStr | None


async def find_launchpad(ledfx: "LedFxCore", found: list[FoundLaunchpad]) -> None:
    """Append the Launchpad to found, if one is attached that LedFx can drive.
    A Launchpad device has no address: it uses the first Launchpad attached,
    so there is never a second. Adds no device. Raises Unavailable when the
    MIDI system does not answer."""
    try:
        async with asyncio.timeout(MIDI_TIMEOUT_S):
            model = await asyncio.to_thread(attached_launchpad)
    except TimeoutError as error:
        raise Unavailable(
            "The MIDI system", f"no answer in {MIDI_TIMEOUT_S:g} s"
        ) from error
    if model is None:
        return
    if not model.pad.supported:
        _LOGGER.info("%s found, which LedFx cannot drive", model.name)
        return
    existing = next(
        (
            device
            for device in ledfx.devices.values()
            if isinstance(device, LaunchpadDevice)
        ),
        None,
    )
    name_to_add = model.name
    if existing is None:
        name_to_add = ledfx.devices.first_free_name(model.name)
    found.append(
        FoundLaunchpad(
            type="launchpad",
            name=model.name,
            config={
                "name": name_to_add,
                "pixel_count": model.pad.layout["pixels"],
                "rows": model.pad.layout["rows"],
            },
            device_id=None if existing is None else existing.id,
        )
    )
