"""LIFX discovery: what a LIFX device reports about itself when it is
added (serial, class, type, zones, matrix size) is kept only while the
device still has the address it was read from (#2186), and is read again
at its new address."""

import asyncio
from typing import Self
from unittest.mock import patch

import pytest
from lifx import Light, MatrixLight, MultiZoneLight, TileInfo
from lifx.exceptions import LifxTimeoutError
from typing_extensions import override

from ledfx.devices.lifx import LifxDevice
from tests.test_utilities.device_context import device_context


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
    return LifxDevice(device_context(), config)


# The serial of the bulb at each address.
SERIALS = {"192.0.2.1": "d073d5000001", "192.0.2.2": "d073d5000002"}


class SlowDiscovery:
    """find_by_ip, answering only once the test releases it."""

    def __init__(self) -> None:
        self.asked = asyncio.Event()
        self.release = asyncio.Event()
        self.addresses: list[str] = []

    async def find_by_ip(self, ip: str, port: int) -> Light:
        self.addresses.append(ip)
        self.asked.set()
        await self.release.wait()
        return AnsweringBulb(serial=SERIALS[ip], ip=ip, port=port)


async def test_discovery_saves_what_the_device_reports() -> None:
    device = bulb_device()
    discovery = SlowDiscovery()
    discovery.release.set()
    with patch("ledfx.devices.lifx.find_by_ip", new=discovery.find_by_ip):
        await device.async_initialize()
    assert device.config.serial == "d073d5000001"
    assert device.config.lifx_type == "light"
    assert device.running_type == "light"
    await device.async_shutdown()


async def test_an_address_change_during_detection_detects_at_the_new_address() -> None:
    """Bug fix: the device changed address while it was being read, and
    the old address's answer was saved over the new config (#2186). Then
    the device was left undetected. Now the old answer is dropped, and the
    device is asked again at its new address."""
    device = bulb_device()
    discovery = SlowDiscovery()
    with patch("ledfx.devices.lifx.find_by_ip", new=discovery.find_by_ip):
        initializing = asyncio.create_task(device.async_initialize())
        await asyncio.wait_for(discovery.asked.wait(), 2)
        device.update_config({"ip_address": "192.0.2.2"})
        discovery.release.set()
        await asyncio.wait_for(initializing, 2)
    assert discovery.addresses == ["192.0.2.1", "192.0.2.2"]
    assert device.config.serial == "d073d5000002"
    assert device.config.lifx_type == "light"
    assert device.running_type == "light"
    await device.async_shutdown()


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
async def test_a_failed_size_query_leaves_the_device_undetected(
    silent_device: type[MatrixWithoutTiles | StripWithoutZones], lifx_type: str
) -> None:
    """The device said what it is, then did not answer how big it is: it
    is not driven at the size its config holds, nor saved as detected,
    until a detection reads its size."""
    device = bulb_device()

    async def find_by_ip(ip: str, port: int) -> MatrixLight | MultiZoneLight:
        return silent_device(serial="d073d5000002", ip=ip, port=port)

    with patch("ledfx.devices.lifx.find_by_ip", new=find_by_ip):
        await device.async_initialize()
    assert device.running_type is None
    assert device.config.serial is None
    assert device.config.lifx_type is None
    await device.async_shutdown()


class StripWithFiftyZones(MultiZoneLight):
    """A strip that answers detection with 50 zones, without a network."""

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
        return 50

    @override
    async def ensure_capabilities(self) -> None:
        return None


async def test_a_pixel_count_edit_keeps_the_measured_size() -> None:
    """Regression: once the strip has said it has 50 zones, an edit of
    pixel_count does not size its frames for pixels it did not report
    (main's pixel_count returned the measured count)."""
    device = bulb_device()

    async def find_by_ip(ip: str, port: int) -> MultiZoneLight:
        return StripWithFiftyZones(serial="d073d5000003", ip=ip, port=port)

    with patch("ledfx.devices.lifx.find_by_ip", new=find_by_ip):
        await device.async_initialize()
    assert device.pixel_count == 50
    device.update_config({"pixel_count": 1})
    assert device.pixel_count == 50
    assert device.config.pixel_count == 50
    await device.async_shutdown()


async def test_an_edit_that_moves_the_device_keeps_its_pixel_count() -> None:
    """Regression: the size measured at the old address is not written
    into an edit that also moves the device to another address."""
    device = bulb_device()

    async def find_by_ip(ip: str, port: int) -> MultiZoneLight:
        return StripWithFiftyZones(serial="d073d5000003", ip=ip, port=port)

    with patch("ledfx.devices.lifx.find_by_ip", new=find_by_ip):
        await device.async_initialize()
    device.update_config({"ip_address": "192.0.2.2", "pixel_count": 64})
    assert device.config.pixel_count == 64
    await device.async_shutdown()
