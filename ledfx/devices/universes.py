"""What Art-Net and sACN devices take of their universes, and which of them go together."""

from dataclasses import dataclass
from typing import Generic

from ledfx_senders.sharing import (
    ChannelsTaken,
    UniverseLayout,
    check_can_share,
    shared_universes,
)
from typing_extensions import TypeVar

from ledfx.messages import Message

LayoutT = TypeVar("LayoutT", bound=UniverseLayout, default=UniverseLayout)
LayoutT_co = TypeVar(
    "LayoutT_co", bound=UniverseLayout, default=UniverseLayout, covariant=True
)


@dataclass(frozen=True)
class UniverseUse(Generic[LayoutT_co]):
    """What a device takes of its universes."""

    layout: LayoutT_co
    # How many levels a frame of the device has.
    frame_size: int
    # Where it listens.
    port: int
    # Only sACN has one. Devices that share a universe are sent with the highest.
    priority: int = 0
    # Whether the device wants all its universes shown at once, with ArtSync. Devices
    # that share a universe all get it if one wants it.
    sync: bool = False


def have_a_universe_in_common(use: UniverseUse, other: UniverseUse) -> bool:
    return bool(shared_universes(use.layout, other.layout))


def why_not_beside(use: UniverseUse, other: UniverseUse, name: str) -> Message | None:
    """Why one sender can't send both, for people, or None if it can. other is what the
    device called name takes."""
    try:
        check_can_share(use.layout, other.layout)
    except ChannelsTaken as taken:
        return _taken(taken, use, name)
    return None


def _taken(taken: ChannelsTaken, use: UniverseUse, name: str) -> Message:
    if len(use.layout.universes) == len(taken.layout.universes) == 1:
        return Message(
            "universe_channels_taken",
            '"{name}" is already using channels {first} to {last}.',
            first=taken.first,
            last=taken.last,
            name=name,
        )
    return Message(
        "universe_channels_taken_in",
        '"{name}" is already using channels {first} to {last} of universe {universe}.',
        first=taken.first,
        last=taken.last,
        universe=taken.universe,
        name=name,
    )
