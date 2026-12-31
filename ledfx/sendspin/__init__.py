"""Sendspin audio source integration for LedFx.

This module provides integration with Sendspin synchronized multi-room audio servers.

Requirements:
    - Python 3.12+ (aiosendspin dependency)
    - Running Sendspin server

For Python < 3.12, the module will gracefully no-op and Sendspin won't appear
as an available audio source.
"""

import logging
import sys

from ledfx.errors import Unavailable
from ledfx.messages import Message

_LOGGER = logging.getLogger(__name__)
__all__: list[str] = []

# Only expose Sendspin functionality on Python 3.12+
if sys.version_info >= (3, 12):
    try:
        from ledfx.sendspin.stream import SendspinAudioStream

        __all__ = ["SendspinAudioStream"]
        SENDSPIN_AVAILABLE = True
    except (ImportError, OSError) as _exc:
        # aiosendspin not available, or a native library failed to load
        SENDSPIN_AVAILABLE = False
        _LOGGER.warning(
            "Sendspin import failed: %s",
            _exc,
            exc_info=_exc,
        )
else:
    SENDSPIN_AVAILABLE = False


def ensure_sendspin_available() -> None:
    """Raise Unavailable when this LedFx can't use Sendspin."""
    if not SENDSPIN_AVAILABLE:
        raise Unavailable(
            "Sendspin",
            told=Message(
                "sendspin_not_available", "This copy of LedFx can't use Sendspin."
            ),
        )
