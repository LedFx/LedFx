"""LIFX discovery: what a LIFX device reports about itself when it is
added (serial, class, type, zones, matrix size) is kept only while the
device still has the address it was read from (#2186)."""

import asyncio
from typing import Self
from unittest.mock import MagicMock, patch

import pytest
from lifx import Light, MatrixLight, MultiZoneLight, TileInfo
from lifx.exceptions import LifxTimeoutError
from typing_extensions import override

from ledfx.devices.lifx import LifxDevice


class AnsweringBulb(Light):
    """A single bulb that answers detection without a network."""

    @override
    async def __aenter__(self) -> Self:
        return self

    @override
    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: object,
    ) -> None:
        return None


def bulb_device() -> LifxDevice:
    config = LifxDevice.Config.model_validate(
        {"name": "bulb", "ip_address": "192.0.2.1"}
    )
    return LifxDevice(MagicMock(), config)


class SlowDiscovery:
    """find_by_ip, answering only once the test releases it."""

    def __init__(self) -> None:
        self.asked = asyncio.Event()
        self.release = asyncio.Event()

    async def find_by_ip(self, ip: str, port: int) -> Light:
        self.asked.set()
        await self.release.wait()
        return AnsweringBulb(serial="d073d5000001", ip=ip, port=port)


async def test_discovery_saves_what_the_device_reports() -> None:
    device = bulb_device()
    discovery = SlowDiscovery()
    discovery.release.set()
    with patch("ledfx.devices.lifx.find_by_ip", new=discovery.find_by_ip):
        await device._detect_device_type()
    assert device.config.serial == "d073d5000001"
    assert device.config.lifx_type == "light"


async def test_discovery_from_an_address_the_device_no_longer_has_is_dropped() -> None:
    """Bug fix: the device changed address while it was being read, and
    the old address's answer was saved over the new config."""
    device = bulb_device()
    discovery = SlowDiscovery()
    with patch("ledfx.devices.lifx.find_by_ip", new=discovery.find_by_ip):
        detecting = asyncio.create_task(device._detect_device_type())
        await asyncio.wait_for(discovery.asked.wait(), 2)
        device.update_config({"ip_address": "192.0.2.2"})
        discovery.release.set()
        await asyncio.wait_for(detecting, 2)
    assert device.config.serial is None
    assert device.config.lifx_type is None


class MatrixWithoutTiles(MatrixLight):
    """A matrix whose tile query times out."""

    @override
    async def __aenter__(self) -> Self:
        return self

    @override
    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: object,
    ) -> None:
        return None

    @override
    async def get_device_chain(self) -> list[TileInfo]:
        raise LifxTimeoutError("no tiles")


class StripWithoutZones(MultiZoneLight):
    """A strip whose zone count query times out."""

    @override
    async def __aenter__(self) -> Self:
        return self

    @override
    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: object,
    ) -> None:
        return None

    @override
    async def get_zone_count(self) -> int:
        raise LifxTimeoutError("no zones")


@pytest.mark.parametrize(
    ("silent_device", "lifx_type"),
    [(MatrixWithoutTiles, "matrix"), (StripWithoutZones, "strip")],
)
async def test_a_failed_size_query_keeps_the_detected_type(
    silent_device: type[MatrixWithoutTiles | StripWithoutZones], lifx_type: str
) -> None:
    """The device said what it is, then did not answer how big it is: it
    is still driven, and saved, as that type."""
    device = bulb_device()

    async def find_by_ip(ip: str, port: int) -> MatrixLight | MultiZoneLight:
        return silent_device(serial="d073d5000002", ip=ip, port=port)

    with patch("ledfx.devices.lifx.find_by_ip", new=find_by_ip):
        await device._detect_device_type()
    assert device._lifx_type == lifx_type
    assert device.config.serial == "d073d5000002"
    assert device.config.lifx_class == silent_device.__name__
