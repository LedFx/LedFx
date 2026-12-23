"""Reading UDP packets on the event loop, on every system."""

import asyncio
import logging
import socket

_LOGGER = logging.getLogger(__name__)

# The most that a UDP packet holds.
MAX_PACKET = 65536
# Errors without a packet between them after which the port counts as lost. An
# answer that nobody takes is one error on Windows, so there can be a few.
MAX_ERRORS_IN_A_ROW = 100


async def read_packet(sock: socket.socket) -> tuple[bytes, str]:
    """As read_packet_and_port, for who doesn't need the port."""
    data, address, _port = await read_packet_and_port(sock)
    return data, address


async def read_packet_and_port(sock: socket.socket) -> tuple[bytes, str, int]:
    """The next packet, and the IP address and the port of who sent it. sock
    doesn't block. Raises OSError once it gives errors only.

    Not with an asyncio.DatagramProtocol: with Windows' event loop, one of those
    reads nothing more after an error. There a packet sent to a program that is
    gone is such an error."""
    loop = asyncio.get_running_loop()
    errors = 0
    while True:
        # Reading doesn't wait while there are packets, and the rest of LedFx
        # needs its turn.
        await asyncio.sleep(0)
        try:
            data, address = await loop.sock_recvfrom(sock, MAX_PACKET)
            if address is None:  # Windows: asyncio raises nothing for this one
                raise ConnectionResetError("nobody took an answer")
        except OSError as error:
            errors += 1
            if errors == MAX_ERRORS_IN_A_ROW:
                raise
            _LOGGER.debug("Could not read from a UDP port: %s", error)
        else:
            return data, str(address[0]), int(address[1])
