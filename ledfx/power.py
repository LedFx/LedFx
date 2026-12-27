"""Shutting LedFx down, and restarting it."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

# What LedFx exits with. __main__ starts it again after RESTART_EXIT_CODE.
SHUTDOWN_EXIT_CODE = 3
RESTART_EXIT_CODE = 4
# LedFx ends so that an update can take its place, and is back soon after.
UPDATE_EXIT_CODE = 7

# The longest a shutdown or restart can be put off, in seconds.
MAX_STOP_DELAY_S = 3600


def stop_later(ledfx: "LedFxCore", exit_code: int, delay_s: float) -> None:
    """Stop LedFx in delay_s seconds. Loop only."""
    ledfx.loop.call_later(delay_s, ledfx.stop, exit_code)
