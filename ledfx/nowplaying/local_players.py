"""Whether LedFx can read what the media players on its computer play."""

import sys

from ledfx.effects.audio import SENDSPIN_ONLY

# Those with a provider: SMTC on Windows, MPRIS on Linux.
PLATFORMS = ("win32", "linux")


def can_read_local_players() -> bool:
    """Whether the switch for them (now_playing_enabled) has an effect here.
    Where it has none, clients hide it."""
    return sys.platform in PLATFORMS and not SENDSPIN_ONLY
