"""An OpenRGB server to ask for its devices, without a network: stands in for
EndingOpenRGBClient in a module."""

import threading
from dataclasses import dataclass
from types import ModuleType

import pytest
from openrgb.utils import DeviceType

from ledfx.devices.openrgb import PROTOCOL_VERSION


@dataclass(frozen=True)
class Mode:
    name: str


@dataclass(frozen=True)
class About:
    serial: str = ""
    location: str = ""


@dataclass(frozen=True)
class ServerDevice:
    """A device of an OpenRGB server, with so many LEDs."""

    id: int
    name: str
    type: DeviceType
    led_count: int
    modes: tuple[Mode, ...] = (Mode("Direct"), Mode("Rainbow"))
    metadata: About = About()

    @property
    def leds(self) -> list[None]:
        return [None] * self.led_count


class FakeOpenRGB:
    """An OpenRGB server at address and port; nothing answers elsewhere."""

    def __init__(self, address: str, port: int, *devices: ServerDevice) -> None:
        self.at = (address, port)
        self.devices = list(devices)
        self.open_clients = 0

    def install(self, monkeypatch: pytest.MonkeyPatch, module: ModuleType) -> None:
        """Make module find this server, and no other."""
        server = self

        class Client:
            def __init__(
                self,
                address: str,
                port: int,
                *,
                protocol_version: int,
                stop: threading.Event | None,
            ) -> None:
                assert protocol_version == PROTOCOL_VERSION
                if (address, port) != server.at:
                    raise ConnectionRefusedError(111, "Connection refused")
                server.open_clients += 1
                self.devices = server.devices

            def disconnect(self) -> None:
                server.open_clients -= 1

        monkeypatch.setattr(module, "EndingOpenRGBClient", Client)
