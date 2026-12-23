"""Finding the Launchpad attached to LedFx's machine. A search adds nothing."""

import asyncio
import logging
import os
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from typing_extensions import TypedDict

from ledfx.configuration.fields import DeviceIdStr
from ledfx.devices.launchpad import (
    LaunchpadDevice,
    LaunchpadModel,
    attached_launchpad,
)
from ledfx.errors import Unavailable
from ledfx.finding import Seen
from ledfx.loop_thread import start_on_a_daemon_thread
from ledfx.messages import Message

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

# How long the machine has to list its MIDI ports: it takes well under a second.
MIDI_TIMEOUT_S = 10.0
ALSA_MIDI = "/dev/snd/seq"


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
    model = await _attached_launchpad()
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
    config: LaunchpadConfigToAdd = {
        "name": name_to_add,
        "pixel_count": model.pad.layout["pixels"],
        "rows": model.pad.layout["rows"],
    }
    ledfx.found.note(
        "launchpad",
        Seen(
            id="",
            name=model.name,
            address=None,
            to_add={
                "name": name_to_add,
                "pixel_count": config["pixel_count"],
                "rows": config["rows"],
            },
        ),
    )
    found.append(
        FoundLaunchpad(
            type="launchpad",
            name=model.name,
            config=config,
            device_id=None if existing is None else existing.id,
        )
    )


def _has_midi() -> bool:
    """Whether this computer can have a MIDI device. On Linux, ALSA has them behind
    one file, which is there as soon as its MIDI part is, also without a device."""
    return sys.platform != "linux" or os.path.exists(ALSA_MIDI)


async def look_for_launchpad(ledfx: "LedFxCore") -> None:
    """Note the attached Launchpad in the found list, unless LedFx uses it. It is
    asked again and again, so not where the MIDI library could only complain."""
    if _has_midi() and not any(
        isinstance(one, LaunchpadDevice) for one in ledfx.devices.values()
    ):
        await find_launchpad(ledfx, [])


# The question that the MIDI system still has to answer. A search repeats: with
# a system that hangs, each new question would hold another thread.
_asked: asyncio.Future[LaunchpadModel | None] | None = None


async def _attached_launchpad() -> LaunchpadModel | None:
    global _asked
    loop = asyncio.get_running_loop()
    # The answer to a loop that was closed never comes: each test has its own.
    if _asked is None or _asked.done() or _asked.get_loop() is not loop:
        # LedFx's stop doesn't wait for a daemon thread.
        _asked = start_on_a_daemon_thread(loop, attached_launchpad, "MIDI search")
    asked = _asked
    await asyncio.wait([asked], timeout=MIDI_TIMEOUT_S)
    if not asked.done():
        raise Unavailable(
            "The MIDI system",
            f"no answer in {MIDI_TIMEOUT_S:g} s",
            told=Message(
                "midi_not_answering", "The MIDI system of this computer doesn't answer."
            ),
        )
    return asked.result()
