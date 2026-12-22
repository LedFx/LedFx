"""LIFX bulbs that a search finds without a network: stands in for lifx-async
in a module."""

import asyncio
from collections.abc import AsyncIterator
from ipaddress import IPv4Address
from types import ModuleType
from typing import Self

import pytest
from lifx import LifxTimeoutError
from lifx.network import create_message
from lifx.protocol import packets
from lifx.protocol.protocol_types import DeviceService


class FakeBulb:
    """A bulb found by a search: its class name says what it is, as
    lifx-async's do. label None: it doesn't answer when asked for it."""

    def __init__(self, serial: str, ip: str, label: str | None) -> None:
        self.serial = serial
        self.ip = ip
        self.closed = 0
        self._label = label

    async def get_label(self) -> str:
        if self._label is None:
            raise LifxTimeoutError("no label")
        return self._label

    async def close(self) -> None:
        self.closed += 1


class Light(FakeBulb):
    pass


class MatrixLight(FakeBulb):
    pass


class FakeLifxNetwork:
    """The bulbs that answer a broadcast and those that answer mDNS. A search
    fails with broadcast_error or mdns_error if set."""

    def __init__(
        self, by_broadcast: list[FakeBulb], by_mdns: list[FakeBulb] | None = None
    ) -> None:
        self.by_broadcast = by_broadcast
        self.by_mdns = by_mdns or []
        self.broadcast_error: OSError | None = None
        self.mdns_error: OSError | None = None
        self.broadcasts: list[tuple[str, int]] = []  # where each one was sent

    def install(self, monkeypatch: pytest.MonkeyPatch, module: ModuleType) -> None:
        """Make module search here instead of on the network."""
        network = self

        class UdpTransport:
            def __init__(self, broadcast: bool) -> None:
                assert broadcast
                self._replies = [
                    (_service_reply(bulb), (bulb.ip, 56700))
                    for bulb in network.by_broadcast
                ]

            async def __aenter__(self) -> Self:
                return self

            async def __aexit__(self, *exc_info: object) -> None:
                pass

            async def send(self, message: bytes, address: tuple[str, int]) -> None:
                if network.broadcast_error is not None:
                    raise network.broadcast_error
                network.broadcasts.append(address)

            async def receive(self, timeout: float) -> tuple[bytes, tuple[str, int]]:
                if self._replies:
                    return self._replies.pop(0)
                await asyncio.sleep(timeout)
                raise LifxTimeoutError("no more replies")

        async def find_by_ip(ip: str) -> FakeBulb | None:
            assert IPv4Address(ip)
            for bulb in network.by_broadcast:
                if bulb.ip == ip:
                    return bulb
            return None

        async def discover_mdns(timeout: float) -> AsyncIterator[FakeBulb]:
            if network.mdns_error is not None:
                raise network.mdns_error
            for bulb in network.by_mdns:
                yield bulb

        monkeypatch.setattr(module, "UdpTransport", UdpTransport)
        monkeypatch.setattr(module, "find_by_ip", find_by_ip)
        monkeypatch.setattr(module, "discover_mdns", discover_mdns)
        monkeypatch.setattr(module, "UDP_BROADCAST_DELAY", 0.0)


def _service_reply(bulb: FakeBulb) -> bytes:
    """The bulb's answer to a broadcast that asks who is there."""
    return create_message(
        packets.Device.StateService(service=DeviceService.UDP, port=56700),
        source=2,
        target=bytes.fromhex(bulb.serial) + bytes(2),
    )
