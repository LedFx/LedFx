"""Lets the lights go on while a support package is put together."""

import time

_PAUSE_S = 0.003


def pause() -> None:
    """Every few ms of computing, or the lights stand still for as long as it takes:
    on Windows that was 0.16 s, and twice that with a hundred lights."""
    time.sleep(_PAUSE_S)
