"""LIFX devices that answer detection and connection without a network,
for tests of LifxDevice. Each records what it was asked."""

from collections.abc import Generator
from contextlib import contextmanager
from typing import Self
from unittest.mock import patch

from lifx import MatrixLight, MirrorLight, TileInfo
from lifx.products import MirrorComponentLayout, get_mirror_layout, get_product
from typing_extensions import override

MIRROR_PRODUCT_ID = 267  # LIFX Mirror
MIRROR_SERIAL = "d073d9000002"
MATRIX_SERIAL = "d073d5000003"
_layout = get_mirror_layout(MIRROR_PRODUCT_ID)
assert _layout is not None
MIRROR_LAYOUT: MirrorComponentLayout = _layout


class MirrorRecord:
    """What the FakeMirrors were told."""

    def __init__(self) -> None:
        self.clear()

    def clear(self) -> None:
        self.powered: list[bool | int] = []
        self.closed = 0


MIRRORS = MirrorRecord()


class FakeMirror(MirrorLight):
    """A Mirror that answers without a network, and records its power
    and whether it was closed in MIRRORS."""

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

    @property
    @override
    def layout(self) -> MirrorComponentLayout:
        return MIRROR_LAYOUT

    @property
    @override
    def front_zone_count(self) -> int:
        return 25

    @property
    @override
    def back_zone_count(self) -> int:
        return 25

    @override
    async def set_power(self, level: bool | int, duration: float = 0.0) -> None:
        MIRRORS.powered.append(level)

    @override
    async def close(self) -> None:
        MIRRORS.closed += 1


async def find_mirror(ip: str, port: int) -> FakeMirror:
    return FakeMirror(serial=MIRROR_SERIAL, ip=ip, port=port)


@contextmanager
def a_mirror_on_the_network() -> Generator[None, None, None]:
    """find_by_ip finds a FakeMirror, which a LifxDevice then connects to
    as its own class."""
    MIRRORS.clear()
    with (
        patch("ledfx.devices.lifx.find_by_ip", new=find_mirror),
        patch.dict("ledfx.devices.lifx.LIFX_CLASS_MAP", {"FakeMirror": FakeMirror}),
    ):
        yield


TILE_PRODUCT_ID = 55


def tile(user_y: float) -> TileInfo:
    """An 8x8 tile at user_y, which is in tile widths and upwards."""
    return TileInfo(
        tile_index=0,
        accel_meas_x=0,
        accel_meas_y=0,
        accel_meas_z=0,
        user_x=0.0,
        user_y=user_y,
        width=8,
        height=8,
        supported_frame_buffers=1,
        device_version_vendor=1,
        device_version_product=TILE_PRODUCT_ID,
        device_version_version=0,
        firmware_build=0,
        firmware_version_minor=0,
        firmware_version_major=3,
    )


class FakeMatrix(MatrixLight):
    """A matrix that answers detection with its tiles, without a network."""

    def __init__(self, tiles: list[TileInfo], serial: str, ip: str, port: int) -> None:
        super().__init__(serial=serial, ip=ip, port=port)
        self.tiles = tiles
        self._capabilities = get_product(TILE_PRODUCT_ID)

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
        self._device_chain = self.tiles
        return self.tiles


class MatrixFinder:
    """find_by_ip for a network with one FakeMatrix of the given tiles."""

    def __init__(self, tiles: list[TileInfo]) -> None:
        self.tiles = tiles

    async def find_by_ip(self, ip: str, port: int) -> FakeMatrix:
        return FakeMatrix(self.tiles, serial=MATRIX_SERIAL, ip=ip, port=port)


@contextmanager
def a_matrix_on_the_network(tiles: list[TileInfo]) -> Generator[None, None, None]:
    """find_by_ip finds a FakeMatrix with tiles."""
    finder = MatrixFinder(tiles)
    with patch("ledfx.devices.lifx.find_by_ip", new=finder.find_by_ip):
        yield
