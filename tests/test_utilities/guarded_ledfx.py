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


def on_loopback(question: object) -> list[tuple[IPv4Address | None, IPv4Address]]:
    """Where a search asks by UDP."""
    return [(None, IPv4Address("127.0.0.1"))]


def note_its_ports() -> None:
    """Writes into LedFx's log where it listens, for tests that wait for it."""
    start = web.TCPSite.start

    async def start_and_note(site: web.TCPSite) -> None:
        try:
            await start(site)
        except OSError as error:
            if error.errno == errno.EADDRINUSE:
                print(PORT_TAKEN, flush=True)
            raise
        print(f"{LISTENS_ON}{site.name}", flush=True)

    web.TCPSite.start = start_and_note


if __name__ == "__main__":
    note_its_ports()
    loopback_guard.install()
    audio_input_guard.install()
    # Before LedFx's modules import the names.
    zeroconf.asyncio.AsyncZeroconf = LoopbackZeroconf
    from ledfx import udp_search
    from ledfx.__main__ import main
    from ledfx.loop_thread import raise_off_the_loop

    udp_search.destinations = on_loopback
    raise_off_the_loop()

    sys.exit(main())
