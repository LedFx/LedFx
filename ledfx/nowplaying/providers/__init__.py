"""The sources of what plays. Each is a module here that says with add_source() what
LedFx has to know of it."""

from typing import TYPE_CHECKING, Protocol

from ledfx.nowplaying.providers import (
    mpris,
    music_assistant,
    sendspin,
    smtc,
    soloist,
)

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

__all__ = [
    "LocalPlayers",
    "local_players",
    "mpris",
    "music_assistant",
    "sendspin",
    "smtc",
    "soloist",
]


class LocalPlayers(Protocol):
    """Asks the system what the media players on LedFx's computer play."""

    def start(self) -> None: ...

    def stop(self) -> None: ...


def local_players(ledfx: "LedFxCore") -> list[LocalPlayers]:
    """One for each system. It does nothing on another."""
    return [smtc.SMTCNowPlayingProvider(ledfx), mpris.MPRISNowPlayingProvider(ledfx)]
