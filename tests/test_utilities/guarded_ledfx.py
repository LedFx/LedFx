"""LedFx as "python -m ledfx" starts it, for tests that need a live one: under
the loopback guard, with fake audio inputs, and with every mDNS search on
loopback, where it works and finds nothing. The default is every network
interface."""

import sys

import zeroconf.asyncio

from tests.test_utilities import audio_input_guard, loopback_guard


class LoopbackZeroconf(zeroconf.asyncio.AsyncZeroconf):
    def __init__(self) -> None:
        super().__init__(interfaces=["127.0.0.1"])


if __name__ == "__main__":
    loopback_guard.install()
    audio_input_guard.install()
    # Before LedFx's modules import the name.
    zeroconf.asyncio.AsyncZeroconf = LoopbackZeroconf
    from ledfx.__main__ import main
    from ledfx.loop_thread import raise_off_the_loop

    raise_off_the_loop()

    sys.exit(main())
