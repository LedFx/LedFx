"""What Art-Net and sACN devices take of their universes, and which of them go together."""

from dataclasses import dataclass
from typing import Generic

from ledfx_senders.sharing import (
    ChannelsTaken,
    UniverseLayout,
    UniverseSettingsDiffer,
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
    # Only sACN has one.
    priority: int | None = None
    # Whether the device wants all its universes shown at once, with ArtSync.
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
    except UniverseSettingsDiffer as differ:
        return _other_settings(differ, use, name)
    shared = shared_universes(use.layout, other.layout)
    if shared and use.priority != other.priority:
        return Message(
            "universe_priority_differs",
            '"{name}" uses priority {priority} in universe {universe}. Devices that '
            "share a universe need the same priority.",
            name=name,
            universe=shared[0],
            priority=str(other.priority),
        )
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


def _other_settings(
    differ: UniverseSettingsDiffer, use: UniverseUse, name: str
) -> Message:
    channels = differ.layout.universe_settings[0]
    if channels != use.layout.universe_settings[0]:
        return Message(
            "universe_size_differs",
            '"{name}" is in universe {universe} too, with {channels} under "Channels in '
            'a universe". Devices that share a universe need the same number.',
            name=name,
            channels=channels,
            universe=differ.universe,
        )
    return Message(
        "universe_even_channels_differ",
        '"{name}" is in universe {universe} too. "Even number of channels" has to be '
        "the same for both.",
        name=name,
        universe=differ.universe,
    )
