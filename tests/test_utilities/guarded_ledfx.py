"""LedFx as "python -m ledfx" starts it, for tests that need a live one: under
the loopback guard, with fake audio inputs, and with every search for devices on
loopback, where it works and finds nothing. The default is the network."""

import sys

import lifx.network
import zeroconf.asyncio
from lifx.network.address import SocketAddress
from typing_extensions import override

from tests.test_utilities import audio_input_guard, loopback_guard


class LoopbackZeroconf(zeroconf.asyncio.AsyncZeroconf):
    def __init__(self) -> None:
        super().__init__(interfaces=["127.0.0.1"])

    @override
    async def async_update_interfaces(self, *_: object, **__: object) -> None:
        """Whichever LedFx asks for: it wants all."""
        await super().async_update_interfaces(["127.0.0.1"])


class LoopbackUdpTransport(lifx.network.UdpTransport):
    """What a search for LIFX devices broadcasts with."""

    @override
    async def send(self, data: bytes, address: SocketAddress) -> None:
        await super().send(data, ("127.0.0.1", address[1]))


if __name__ == "__main__":
    loopback_guard.install()
    audio_input_guard.install()
    # Before LedFx's modules import the names.
    zeroconf.asyncio.AsyncZeroconf = LoopbackZeroconf
    lifx.network.UdpTransport = LoopbackUdpTransport
    from ledfx.__main__ import main
    from ledfx.loop_thread import raise_off_the_loop

    raise_off_the_loop()

    sys.exit(main())
