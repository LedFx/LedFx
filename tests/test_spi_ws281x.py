"""Strips over SPI: what goes out on the wire, read back as a strip reads it
by its data sheet's times, and the device on the output lifecycle."""

import asyncio
import errno
import logging
import math
import sys
import threading
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pytest
from numpy.typing import NDArray
from typing_extensions import Buffer

from ledfx.devices.spi_ws281x import SPI_WS281X
from tests.test_utilities.device_context import device_context
from tests.test_utilities.device_output import (
    flush_and_wait,
    key_offline,
    settle,
    use_fast_retries,
)

# The clocks the kernel divides for the SPI bus: a Pi 5's, and a Pi core's at
# the speeds the models before it run at.
PI_5_HZ = 200e6
BUS_CLOCKS_HZ = [PI_5_HZ, 250e6, 400e6, 500e6]


def iow(number: int, size: int) -> int:
    """_IOW('k', number, a type of size bytes) of Linux's asm-generic/ioctl.h,
    the number of an ioctl that sets something of an SPI bus."""
    return 1 << 30 | size << 16 | ord("k") << 8 | number


# From linux/spi/spidev.h: one takes a __u8, the other a __u32.
SPI_IOC_WR_MODE = iow(1, 1)
SPI_IOC_WR_MAX_SPEED_HZ = iow(4, 4)


@dataclass(frozen=True)
class DataSheet:
    """The shortest and longest times, in ns, a chip takes for each half of a
    bit, and the shortest low that ends a frame."""

    zero_high: tuple[float, float]
    zero_low: tuple[float, float]
    one_high: tuple[float, float]
    one_low: tuple[float, float]
    reset: float


# https://cdn-shop.adafruit.com/datasheets/WS2812B.pdf, with the longer reset
# of the WS2812B-V5.
WS2812B = DataSheet((250, 550), (700, 1000), (650, 950), (300, 600), 280_000)
# https://cdn-shop.adafruit.com/product-files/1138/SK6812+LED+datasheet+.pdf
SK6812 = DataSheet((150, 450), (750, 1050), (450, 750), (450, 750), 80_000)
# https://suntechlite.com/wp-content/uploads/2025/07/SK6812-RGBW-5V-Specification-Datasheet.pdf
SK6812_2025 = DataSheet(
    (200, 400), (800, math.inf), (650, 1000), (200, math.inf), 200_000
)


def real_clock_hz(bus_clock_hz: float, asked_hz: float) -> float:
    """What the kernel makes of the clock asked for: it divides the bus's
    clock by an even number, rounded up (spi-bcm2835.c, spi-dw-core.c)."""
    divider = math.ceil(bus_clock_hz / asked_hz)
    return bus_clock_hz / (divider + divider % 2)


def read_by_a_strip(sent: bytes, clock_hz: float, sheet: DataSheet) -> list[int]:
    """The bytes a strip reads from one frame on the wire. Fails on a time
    the data sheet does not allow, and on a frame not ended by a reset."""
    wire = np.unpackbits(np.frombuffer(sent, dtype=np.uint8)).astype(np.int8)
    edges = np.diff(wire, prepend=0, append=1)
    rises = np.flatnonzero(edges == 1)
    falls = np.flatnonzero(edges == -1)
    assert rises[0] == 0, "the frame does not start with a bit"
    bit_ns = 1e9 / clock_hz
    highs = (falls - rises[:-1]) * bit_ns
    lows = (rises[1:] - falls) * bit_ns
    assert lows[-1] >= sheet.reset, "the strip does not show the frame"
    bits: list[int] = []
    for position, (high, low) in enumerate(zip(highs, lows, strict=True)):
        # The last bit's low runs on into the reset.
        is_last = position == len(highs) - 1
        for bit, high_range, low_range in (
            (0, sheet.zero_high, sheet.zero_low),
            (1, sheet.one_high, sheet.one_low),
        ):
            if high_range[0] <= high <= high_range[1] and (
                is_last or low_range[0] <= low <= low_range[1]
            ):
                bits.append(bit)
                break
        else:
            pytest.fail(f"bit {position}: {high:.0f} ns high, {low:.0f} ns low")
    return np.packbits(np.array(bits, dtype=np.uint8)).tolist()


class FakeSpiBuses:
    """Stands in for os and fcntl, as Linux has them, with SPI buses to open."""

    O_RDWR = 0o2
    O_CLOEXEC = 0o2000000
    LOCK_EX = 2
    LOCK_NB = 4

    def __init__(self, largest_write: int) -> None:
        # The kernel takes no more bytes than this at once.
        self.largest_write = largest_write
        self.events: list[str] = []
        self.opened_on: list[threading.Thread] = []
        # The arguments of the last ioctl for each number.
        self.settings: dict[int, bytes] = {}
        self.writes: list[bytes] = []
        # Raised by each open, each ioctl and each write, if set.
        self.open_error: OSError | None = None
        self.ioctl_error: OSError | None = None
        self.write_error: OSError | None = None
        # Each write takes all of its bytes but these.
        self.left_out = 0
        # The path of each open descriptor, and those that hold a lock.
        self.open_paths: dict[int, str] = {}
        self.locked: set[int] = set()
        # Each open waits for this.
        self.may_open = threading.Event()
        self.may_open.set()

    @property
    def asked_hz(self) -> int:
        return int.from_bytes(self.settings[SPI_IOC_WR_MAX_SPEED_HZ], sys.byteorder)

    def open(self, path: str, flags: int) -> int:
        assert flags == self.O_RDWR | self.O_CLOEXEC
        if self.open_error is not None:
            raise self.open_error
        self.opened_on.append(threading.current_thread())
        self.may_open.wait(timeout=5)
        self.events.append(f"open {path}")
        descriptor = 100 + len(self.opened_on)
        self.open_paths[descriptor] = path
        return descriptor

    def flock(self, descriptor: int, operation: int) -> None:
        assert operation == self.LOCK_EX | self.LOCK_NB
        path = self.open_paths[descriptor]
        if any(self.open_paths[other] == path for other in self.locked):
            raise BlockingIOError
        self.locked.add(descriptor)

    def ioctl(self, descriptor: int, request: int, argument: bytes) -> int:
        assert descriptor in self.locked
        if self.ioctl_error is not None:
            raise self.ioctl_error
        self.settings[request] = argument
        return 0

    def write(self, descriptor: int, data: Buffer) -> int:
        assert descriptor in self.locked
        if self.write_error is not None:
            raise self.write_error
        sent = bytes(data)
        if len(sent) > self.largest_write:
            raise OSError(errno.EMSGSIZE, "Message too long")
        self.writes.append(sent)
        return len(sent) - self.left_out

    def close(self, descriptor: int) -> None:
        self.events.append("close")
        del self.open_paths[descriptor]
        self.locked.discard(descriptor)


@contextmanager
def an_spi_bus(limit_file: Path | None = None) -> Generator[FakeSpiBuses, None, None]:
    """A Linux computer with SPI, faked. The kernel's limit is what
    limit_file says, and its default without one."""
    largest_write = 4096
    if limit_file is None:
        limit_file = Path("/nonexistent/bufsiz")
    else:
        largest_write = int(limit_file.read_text(encoding="ascii"))
    buses = FakeSpiBuses(largest_write)
    with (
        patch("ledfx.devices.spi_ws281x.sys", SimpleNamespace(platform="linux")),
        patch("ledfx.devices.spi_ws281x.os", buses, create=True),
        patch("ledfx.devices.spi_ws281x.fcntl", buses, create=True),
        patch("ledfx.devices.spi_ws281x.LARGEST_WRITE_FILE", limit_file),
    ):
        yield buses


def strip(**changes: object) -> SPI_WS281X:
    config = {"name": "strip", "pixel_count": 2, **changes}
    return SPI_WS281X(device_context(), SPI_WS281X.Config.model_validate(config))


async def wire_for(
    frame: NDArray[np.generic], **changes: object
) -> tuple[bytes, float]:
    """What a strip with these settings sends for frame, and the SPI clock
    it asks for."""
    with an_spi_bus() as buses:
        device = strip(pixel_count=len(frame), **changes)
        device.activate()
        await settle(device)
        flush_and_wait(device, frame)
        await device.async_shutdown()
    return b"".join(buses.writes), buses.asked_hz


def every_value() -> NDArray[np.float64]:
    """256 LEDs, on which each color takes every value."""
    values = np.arange(256.0)
    return np.stack([values, values[::-1], np.roll(values, 100)], axis=1)


@pytest.mark.parametrize("bus_clock_hz", BUS_CLOCKS_HZ)
async def test_an_rgb_strip_reads_the_colors_by_its_data_sheet(
    bus_clock_hz: float,
) -> None:
    frame = every_value()
    sent, asked_hz = await wire_for(frame)
    read = read_by_a_strip(sent, real_clock_hz(bus_clock_hz, asked_hz), WS2812B)
    assert read == frame[:, [1, 0, 2]].astype(int).ravel().tolist()


@pytest.mark.parametrize("sheet", [SK6812, SK6812_2025])
@pytest.mark.parametrize("bus_clock_hz", BUS_CLOCKS_HZ)
async def test_an_rgbw_strip_reads_the_colors_by_its_data_sheets(
    bus_clock_hz: float, sheet: DataSheet
) -> None:
    frame = every_value()
    sent, asked_hz = await wire_for(frame, white_mode="Accurate")
    read = read_by_a_strip(sent, real_clock_hz(bus_clock_hz, asked_hz), sheet)
    white = frame.min(axis=1, keepdims=True)
    expected = np.hstack([(frame - white)[:, [1, 0, 2]], white])
    assert read == expected.astype(int).ravel().tolist()


@pytest.mark.parametrize(
    ("changes", "read"),
    [
        ({"color_order": "RGB"}, [200, 100, 50]),
        ({"color_order": "BRG"}, [50, 200, 100]),
        ({"color_order": "RGB", "white_mode": "Zero"}, [200, 100, 50, 0]),
        ({"color_order": "RGB", "white_mode": "Brighter"}, [200, 100, 50, 50]),
        ({"color_order": "RGB", "white_mode": "Accurate"}, [150, 50, 0, 50]),
    ],
)
async def test_the_color_order_and_white_mode(
    changes: dict[str, object], read: list[int]
) -> None:
    sent, asked_hz = await wire_for(np.array([[200.0, 100.0, 50.0]]), **changes)
    sheet = SK6812 if "white_mode" in changes else WS2812B
    assert read_by_a_strip(sent, real_clock_hz(PI_5_HZ, asked_hz), sheet) == read


async def test_colors_are_rounded_and_stay_within_a_byte() -> None:
    sent, asked_hz = await wire_for(np.array([[254.6, -3.0, 300.0]]), color_order="RGB")
    clock_hz = real_clock_hz(PI_5_HZ, asked_hz)
    assert read_by_a_strip(sent, clock_hz, WS2812B) == [255, 0, 255]


async def test_the_bus_is_opened_off_the_loop() -> None:
    with an_spi_bus() as buses:
        device = strip()
        assert buses.events == []
        device.activate()
        await settle(device)
        assert device.online
        assert buses.opened_on != [threading.current_thread()]
        await device.async_shutdown()
    assert buses.events == ["open /dev/spidev0.0", "close"]


async def test_another_bus_is_opened_once_the_old_one_is_closed() -> None:
    with an_spi_bus() as buses:
        device = strip()
        device.activate()
        await settle(device)
        device.update_config({"spi_bus": 1})
        await settle(device)
        assert buses.events == ["open /dev/spidev0.0", "close", "open /dev/spidev1.0"]
        assert device.address == "/dev/spidev1.0"
        await device.async_shutdown()


async def test_a_bus_that_opens_while_ledfx_stops_is_closed() -> None:
    with an_spi_bus() as buses:
        buses.may_open.clear()
        device = strip()
        device.activate()
        async with asyncio.timeout(2):
            while not buses.opened_on:
                await asyncio.sleep(0.01)
        # As the core does when it stops, with a bus still being opened.
        for task in asyncio.all_tasks() - {asyncio.current_task()}:
            task.cancel()
        buses.may_open.set()
        await wait_for_event(buses, "close")
        assert buses.events == ["open /dev/spidev0.0", "close"]


@pytest.mark.parametrize(
    ("error", "bus", "key"),
    [
        (FileNotFoundError(), 0, "spi_turned_off"),
        (FileNotFoundError(), 1, "spi_bus_1_turned_off"),
        (PermissionError(), 0, "spi_not_allowed"),
        (OSError("GET http://192.0.2.9/secret"), 0, "spi_bus_not_opened"),
    ],
)
async def test_a_bus_that_does_not_open_says_what_to_do(
    error: OSError, bus: int, key: str
) -> None:
    with an_spi_bus() as buses:
        buses.open_error = error
        device = strip(spi_bus=bus)
        device.activate()
        await settle(device)
        assert key_offline(device) == key
        assert device.trouble is not None
        assert "secret" not in device.trouble.reason
        await device.async_shutdown()


@pytest.mark.parametrize("failing", ["a setting", "the lock"])
async def test_a_bus_that_fails_once_open_is_closed(failing: str) -> None:
    with an_spi_bus() as buses:
        if failing == "a setting":
            buses.ioctl_error = OSError(errno.EINVAL, "Invalid argument")
        else:
            # Another program's.
            buses.open_paths[1] = "/dev/spidev0.0"
            buses.locked.add(1)
        others = dict(buses.open_paths)
        device = strip()
        device.activate()
        await settle(device)
        assert device.trouble is not None and not device.online
        assert buses.events == ["open /dev/spidev0.0", "close"]
        assert buses.open_paths == others
        await device.async_shutdown()


@pytest.mark.parametrize(
    ("white_mode", "clock_hz"), [("None", 3_230_000), ("Accurate", 3_050_000)]
)
async def test_only_the_mode_and_the_clock_are_set(
    white_mode: str, clock_hz: int
) -> None:
    with an_spi_bus() as buses:
        device = strip(white_mode=white_mode)
        device.activate()
        await settle(device)
        # The bits per word stay at the kernel's 8.
        assert buses.settings == {
            SPI_IOC_WR_MODE: bytes([0]),
            SPI_IOC_WR_MAX_SPEED_HZ: clock_hz.to_bytes(4, sys.byteorder),
        }
        await device.async_shutdown()


@pytest.mark.parametrize(
    ("limit", "leds", "pieces"),
    [
        (4096, 300, [3600 + 122]),
        (4096, 700, [4096, 4096, 208 + 122]),
        (32768, 3000, [32768, 3232 + 122]),
        (100_000, 6000, [72000 + 122]),
    ],
)
async def test_a_frame_goes_out_in_as_few_writes_as_the_kernel_takes(
    limit: int, leds: int, pieces: list[int], tmp_path: Path
) -> None:
    limit_file = tmp_path / "bufsiz"
    limit_file.write_text(f"{limit}\n", encoding="ascii")
    frame = np.random.default_rng(1).integers(0, 256, (leds, 3))
    with an_spi_bus(limit_file) as buses:
        device = strip(pixel_count=leds, color_order="RGB")
        device.activate()
        await settle(device)
        flush_and_wait(device, frame)
        await device.async_shutdown()
    assert [len(piece) for piece in buses.writes] == pieces
    clock_hz = real_clock_hz(PI_5_HZ, buses.asked_hz)
    read = read_by_a_strip(b"".join(buses.writes), clock_hz, WS2812B)
    assert read == frame.ravel().tolist()


async def test_a_second_strip_waits_until_the_bus_is_free(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_fast_retries(monkeypatch)
    with an_spi_bus() as buses:
        first, second = strip(name="first"), strip(name="second")
        first.activate()
        await settle(first)
        second.activate()
        await settle(second)
        assert first.online and not second.online
        assert second.trouble is not None
        assert "already uses this SPI bus" in second.trouble.reason
        await first.async_shutdown()
        async with asyncio.timeout(2):
            while not second.online:
                await asyncio.sleep(0.01)
        await second.async_shutdown()
        assert buses.open_paths == {}


@pytest.mark.parametrize("platform", ["win32", "darwin"])
async def test_a_computer_without_linux_says_that_it_needs_one(platform: str) -> None:
    with (
        an_spi_bus() as buses,
        patch("ledfx.devices.spi_ws281x.sys", SimpleNamespace(platform=platform)),
    ):
        device = strip()
        device.activate()
        await settle(device)
        assert device.trouble is not None
        assert "Raspberry Pi" in device.trouble.reason
        assert buses.events == []
        await device.async_shutdown()


async def test_a_strip_works_once_spi_is_turned_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_fast_retries(monkeypatch)
    with an_spi_bus() as buses:
        buses.open_error = FileNotFoundError()
        device = strip()
        device.activate()
        await settle(device)
        assert not device.online
        buses.open_error = None
        await wait_for_event(buses, "open /dev/spidev0.0")
        await settle(device)
        assert device.online
        await device.async_shutdown()


@pytest.mark.parametrize("failing", ["fails", "sends only a part"])
async def test_a_bus_that_stops_taking_frames_is_opened_again(
    failing: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_fast_retries(monkeypatch)
    with an_spi_bus() as buses:
        device = strip()
        device.activate()
        await settle(device)
        if failing == "fails":
            buses.write_error = OSError(errno.EIO, "Input/output error")
        else:
            buses.left_out = 1
        flush_and_wait(device, np.zeros((2, 3)))
        assert device.trouble is not None
        assert device.trouble.reason == "The connection to /dev/spidev0.0 was lost."
        buses.write_error = None
        buses.left_out = 0
        buses.events.clear()
        await wait_for_event(buses, "open /dev/spidev0.0")
        await settle(device)
        flush_and_wait(device, np.zeros((2, 3)))
        assert buses.events == ["close", "open /dev/spidev0.0"] and device.online
        await device.async_shutdown()


async def wait_for_event(buses: FakeSpiBuses, event: str) -> None:
    async with asyncio.timeout(2):
        while event not in buses.events:
            await asyncio.sleep(0.01)


@pytest.mark.parametrize(
    ("limit", "white_mode", "leds", "can_be_raised"),
    [
        (None, "None", 341, True),
        (None, "Accurate", 256, True),
        ("32768\n", "None", 2730, False),
        ("98304\n", "None", 8192, False),
    ],
)
async def test_a_strip_too_long_for_one_write_is_warned_about(
    limit: str | None,
    white_mode: str,
    leds: int,
    can_be_raised: bool,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    limit_file = None
    if limit is not None:
        limit_file = tmp_path / "bufsiz"
        limit_file.write_text(limit, encoding="ascii")
    with an_spi_bus(limit_file), caplog.at_level(logging.WARNING):
        device = strip(pixel_count=leds, white_mode=white_mode)
        device.activate()
        await settle(device)
        assert caplog.messages == []
        device.update_config({"pixel_count": leds + 1})
        await settle(device)
        [warning] = caplog.messages
        assert f"{leds} LEDs go out" in warning
        assert ("spidev.bufsiz" in warning) == can_be_raised
        assert device.online
        await device.async_shutdown()
