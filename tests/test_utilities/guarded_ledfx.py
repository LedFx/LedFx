"""LedFx as "python -m ledfx" starts it, for tests that need a live one: under
the loopback guard, with fake audio inputs, and with every search for devices on
loopback, where it works and finds nothing. The default is the network."""

import errno
import sys
from ipaddress import IPv4Address

import zeroconf.asyncio
from aiohttp import web
from typing_extensions import override

from tests.test_utilities import audio_input_guard, loopback_guard
from tests.test_utilities.running_ledfx import LISTENS_ON, PORT_TAKEN


class LoopbackZeroconf(zeroconf.asyncio.AsyncZeroconf):
    def __init__(self) -> None:
        super().__init__(interfaces=["127.0.0.1"])

    @override
    async def async_update_interfaces(self, *_: object, **__: object) -> None:
        """Whichever LedFx asks for: it wants all."""
        await super().async_update_interfaces(["127.0.0.1"])


class NotedSite(web.TCPSite):
    """Writes into LedFx's log where it listens, for tests that wait for it."""

    @override
    async def start(self) -> None:
        try:
            await super().start()
        except OSError as error:
            if error.errno == errno.EADDRINUSE:
                print(PORT_TAKEN, flush=True)
            raise
        print(f"{LISTENS_ON}{self.name}", flush=True)


def on_loopback(question: object) -> list[tuple[IPv4Address | None, IPv4Address]]:
    """Where a search asks by UDP."""
    return [(None, IPv4Address("127.0.0.1"))]


if __name__ == "__main__":
    loopback_guard.install()
    audio_input_guard.install()
    # Before LedFx's modules import the names.
    zeroconf.asyncio.AsyncZeroconf = LoopbackZeroconf
    web.TCPSite = NotedSite
    from ledfx import udp_search
    from ledfx.__main__ import main
    from ledfx.loop_thread import raise_off_the_loop

    udp_search.destinations = on_loopback
    raise_off_the_loop()

    sys.exit(main())
