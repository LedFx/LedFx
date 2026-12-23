"""Which device of an OpenRGB server is which. The server numbers its devices anew when
one comes or goes, and each time it starts."""

import hashlib
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from openrgb.orgb import Device as ServerDevice

from ledfx.names import reported_name

# In place of a key: somebody chose the device by its number, and LedFx has not
# reached it since.
CHOSEN_BY_NUMBER = "chosen by number"


@dataclass(frozen=True)
class Wanted:
    """The device of a server that a device of LedFx stands for."""

    # Where it was the last time, or where somebody says it is.
    number: int
    # From keys_of, or CHOSEN_BY_NUMBER. None until LedFx is sure which one it is.
    key: str | None
    # What tells it from the others while there is no key.
    name: str
    led_count: int
    # The keys that the other devices of LedFx at this server have.
    taken: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Identified:
    device: ServerDevice
    # None when only the number says that it is this one.
    key: str | None


def keys_of(devices: Sequence[ServerDevice]) -> list[str]:
    """What the server says of each stays when the numbers change: its name, its serial
    number, and its place in the computer. Those that are the same in all three are told
    apart by their order."""
    same = Counter[str]()
    keys: list[str] = []
    for device in devices:
        about = device.metadata
        key = f"{_digest(device.name, about.serial)}-{_digest(about.location)}"
        same[key] += 1
        keys.append(f"{key}-{same[key]}")
    return keys


def identify(devices: Sequence[ServerDevice], wanted: Wanted) -> Identified | None:
    """The one that is wanted, wherever it is in the list now."""
    keys = dict(zip(keys_of(devices), devices, strict=True))
    at_number = [key for key, device in keys.items() if device.id == wanted.number]
    if wanted.key == CHOSEN_BY_NUMBER:
        fitting = at_number
    elif wanted.key is None:
        free = [key for key in keys if key not in wanted.taken]
        fitting = [key for key in free if _looks_like(keys[key], wanted)]
        if len(fitting) > 1:
            fitting = [key for key in fitting if key in at_number]
        if not fitting:
            by_number = [keys[key] for key in at_number if key in free]
            return next((Identified(device, None) for device in by_number), None)
    elif wanted.key in keys:
        fitting = [wanted.key]
    else:
        # A place such as /dev/hidraw3 can be another one after each start. But when one
        # of two equal devices is gone, the other one does not stand in for it.
        kind = _kind(wanted.key)
        fitting = [k for k in keys if _kind(k) == kind and k not in wanted.taken]
        if len(fitting) > 1:
            fitting = [key for key in fitting if key in at_number]
    return next((Identified(keys[key], key) for key in fitting), None)


def _looks_like(device: ServerDevice, wanted: Wanted) -> bool:
    """LedFx gives a new device the name that the server has for it."""
    name = reported_name(device.name, otherwise="")
    return (name, len(device.leds)) == (wanted.name, wanted.led_count)


def _kind(key: str) -> str:
    """Of a key, what stays when the device gets another place."""
    return key.partition("-")[0]


def _digest(*said: str) -> str:
    return hashlib.blake2s(repr(said).encode(), digest_size=8).hexdigest()
