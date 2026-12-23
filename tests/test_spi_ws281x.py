"""Strips over SPI: what goes out on the wire, read back as a strip reads it
by its data sheet's times, and the device on the output lifecycle."""

import asyncio
import logging
import math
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

from ledfx.devices.spi_ws281x import SPI_WS281X
from tests.test_utilities.device_context import device_context
from tests.test_utilities.device_output import flush_and_wait, settle, use_fast_retries

# The clocks the kernel divides for the SPI bus: a Pi 5's, and a Pi core's at
# the speeds the models before it run at.
PI_5_HZ = 200e6
BUS_CLOCKS_HZ = [PI_5_HZ, 250e6, 400e6, 500e6]
# fcntl's, which Windows does not have.
LOCK_EX = 2
LOCK_NB = 4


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


class SpiRecord:
    """What the FakeSpiDevs were asked to do."""

    def __init__(self) -> None:
        self.events: list[str] = []
        self.opened_on: list[threading.Thread] = []
        self.asked_hz = 0
        self.frames: list[bytes] = []
        # Raised by each open, and each write, if set.
        self.open_error: OSError | None = None
        self.write_error: OSError | SystemError | None = None
        # The buses that are locked.
        self.held: set[int] = set()
        # Each open waits for this.
        self.may_open = threading.Event()
        self.may_open.set()


class FakeSpiDev:
    """Stands in for spidev.SpiDev."""

    def __init__(self, record: SpiRecord) -> None:
        self.record = record
        self.mode = 3
        self.bus = -1
        self.holds_bus = False

    def open(self, bus: int, device: int) -> None:
        if self.record.open_error is not None:
            raise self.record.open_error
        self.record.opened_on.append(threading.current_thread())
        self.record.may_open.wait(timeout=5)
        self.record.events.append(f"open {bus}.{device}")
        self.bus = bus

    def fileno(self) -> "FakeSpiDev":
        """Itself, for flock to lock."""
        return self

    def flock(self, operation: int) -> None:
        """Stands in for fcntl.flock."""
        assert operation == LOCK_EX | LOCK_NB
        if self.bus in self.record.held:
            raise BlockingIOError
        self.record.held.add(self.bus)
        self.holds_bus = True

    @property
    def max_speed_hz(self) -> int:
        return self.record.asked_hz

    @max_speed_hz.setter
    def max_speed_hz(self, hz: int) -> None:
        self.record.asked_hz = hz

    def writebytes2(self, values: NDArray[np.uint8]) -> None:
        if self.record.write_error is not None:
            raise self.record.write_error
        assert self.mode == 0
        # spidev takes a contiguous buffer of bytes as it is, and goes
        # through anything else one number at a time.
        assert values.dtype == np.uint8 and values.flags.c_contiguous
        self.record.frames.append(values.tobytes())

    def close(self) -> None:
        self.record.events.append("close")
        if self.holds_bus:
            self.record.held.remove(self.bus)
            self.holds_bus = False


@contextmanager
def an_spi_bus(largest_write: Path | None = None) -> Generator[SpiRecord, None, None]:
    """The spidev package, faked: it is missing where it is not installed
    (Windows, macOS). The kernel's limit is read from largest_write."""
    record = SpiRecord()
    fake = SimpleNamespace(SpiDev=lambda: FakeSpiDev(record))
    fake_fcntl = SimpleNamespace(
        LOCK_EX=LOCK_EX, LOCK_NB=LOCK_NB, flock=FakeSpiDev.flock
    )
    limit_file = Path("/nonexistent/bufsiz") if largest_write is None else largest_write
    with (
        patch("ledfx.devices.spi_ws281x.spidev_installed", True),
        patch("ledfx.devices.spi_ws281x.spidev", fake, create=True),
        patch("ledfx.devices.spi_ws281x.fcntl", fake_fcntl, create=True),
        patch("ledfx.devices.spi_ws281x.LARGEST_WRITE_FILE", limit_file),
    ):
        yield record


def strip(**changes: object) -> SPI_WS281X:
    config = {"name": "strip", "pixel_count": 2, **changes}
    return SPI_WS281X(device_context(), SPI_WS281X.Config.model_validate(config))


async def wire_for(
    frame: NDArray[np.generic], **changes: object
) -> tuple[bytes, float]:
    """What a strip with these settings sends for frame, and the SPI clock
    it asks for."""
    with an_spi_bus() as record:
        device = strip(pixel_count=len(frame), **changes)
        device.activate()
        await settle(device)
        flush_and_wait(device, frame)
        await device.async_shutdown()
    [sent] = record.frames
    return sent, record.asked_hz


def every_value() -> NDArray[np.float64]:
    """256 LEDs, on which each colour takes every value."""
    values = np.arange(256.0)
    return np.stack([values, values[::-1], np.roll(values, 100)], axis=1)


@pytest.mark.parametrize("bus_clock_hz", BUS_CLOCKS_HZ)
async def test_an_rgb_strip_reads_the_colours_by_its_data_sheet(
    bus_clock_hz: float,
) -> None:
    frame = every_value()
    sent, asked_hz = await wire_for(frame)
    read = read_by_a_strip(sent, real_clock_hz(bus_clock_hz, asked_hz), WS2812B)
    assert read == frame[:, [1, 0, 2]].astype(int).ravel().tolist()


@pytest.mark.parametrize("sheet", [SK6812, SK6812_2025])
@pytest.mark.parametrize("bus_clock_hz", BUS_CLOCKS_HZ)
async def test_an_rgbw_strip_reads_the_colours_by_its_data_sheets(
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
async def test_the_colour_order_and_white_mode(
    changes: dict[str, object], read: list[int]
) -> None:
    sent, asked_hz = await wire_for(np.array([[200.0, 100.0, 50.0]]), **changes)
    sheet = SK6812 if "white_mode" in changes else WS2812B
    assert read_by_a_strip(sent, real_clock_hz(PI_5_HZ, asked_hz), sheet) == read


async def test_colours_are_rounded_and_stay_within_a_byte() -> None:
    sent, asked_hz = await wire_for(np.array([[254.6, -3.0, 300.0]]), color_order="RGB")
    clock_hz = real_clock_hz(PI_5_HZ, asked_hz)
    assert read_by_a_strip(sent, clock_hz, WS2812B) == [255, 0, 255]


async def test_the_bus_is_opened_off_the_loop() -> None:
    with an_spi_bus() as record:
        device = strip()
        assert record.events == []
        device.activate()
        await settle(device)
        assert device.online
        assert record.opened_on != [threading.current_thread()]
        await device.async_shutdown()
    assert record.events == ["open 0.0", "close"]


async def test_another_bus_is_opened_once_the_old_one_is_closed() -> None:
    with an_spi_bus() as record:
        device = strip()
        device.activate()
        await settle(device)
        device.update_config({"spi_bus": 1})
        await settle(device)
        assert record.events == ["open 0.0", "close", "open 1.0"]
        assert device.address == "/dev/spidev1.0"
        await device.async_shutdown()


async def test_a_bus_that_opens_while_ledfx_stops_is_closed() -> None:
    with an_spi_bus() as record:
        record.may_open.clear()
        device = strip()
        device.activate()
        async with asyncio.timeout(2):
            while not record.opened_on:
                await asyncio.sleep(0.01)
        # As the core does when it stops, with a bus still being opened.
        for task in asyncio.all_tasks() - {asyncio.current_task()}:
            task.cancel()
        record.may_open.set()
        await wait_for_event(record, "close")
        assert record.events == ["open 0.0", "close"]


@pytest.mark.parametrize(
    ("error", "bus", "says"),
    [
        (FileNotFoundError(), 0, "raspi-config"),
        (FileNotFoundError(), 1, "dtoverlay=spi1-1cs"),
        (PermissionError(), 0, "group spi"),
        (OSError("GET http://192.0.2.9/secret"), 0, "could not be opened"),
    ],
)
async def test_a_bus_that_does_not_open_says_what_to_do(
    error: OSError, bus: int, says: str
) -> None:
    with an_spi_bus() as record:
        record.open_error = error
        device = strip(spi_bus=bus)
        device.activate()
        await settle(device)
        assert device.trouble is not None and not device.online
        assert says in device.trouble.reason
        assert "secret" not in device.trouble.reason
        # Nothing stays open.
        assert record.events == ["close"]
        await device.async_shutdown()


async def test_a_second_strip_waits_until_the_bus_is_free(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_fast_retries(monkeypatch)
    with an_spi_bus() as record:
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
        assert record.held == set()


@pytest.mark.parametrize(
    ("platform", "says"), [("linux", "ledfx[spi]"), ("win32", "Raspberry Pi")]
)
async def test_without_spidev_the_strip_says_what_is_missing(
    platform: str, says: str
) -> None:
    with (
        patch("ledfx.devices.spi_ws281x.spidev_installed", False),
        patch("ledfx.devices.spi_ws281x.sys", SimpleNamespace(platform=platform)),
    ):
        device = strip()
        device.activate()
        await settle(device)
        assert device.trouble is not None and says in device.trouble.reason
        await device.async_shutdown()


async def test_a_strip_works_once_spi_is_turned_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_fast_retries(monkeypatch)
    with an_spi_bus() as record:
        record.open_error = FileNotFoundError()
        device = strip()
        device.activate()
        await settle(device)
        assert not device.online
        record.open_error = None
        await wait_for_event(record, "open 0.0")
        await settle(device)
        assert device.online
        await device.async_shutdown()


@pytest.mark.parametrize(
    "error",
    [
        OSError("SPI transfer failed"),
        # What spidev raises after a write that sent part of the frame.
        SystemError("returned NULL without setting an exception"),
    ],
)
async def test_a_bus_that_stops_taking_frames_is_opened_again(
    error: OSError | SystemError, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_fast_retries(monkeypatch)
    with an_spi_bus() as record:
        device = strip()
        device.activate()
        await settle(device)
        record.write_error = error
        flush_and_wait(device, np.zeros((2, 3)))
        assert device.trouble is not None
        assert device.trouble.reason == "The connection to /dev/spidev0.0 was lost."
        record.write_error = None
        record.events.clear()
        await wait_for_event(record, "open 0.0")
        await settle(device)
        flush_and_wait(device, np.zeros((2, 3)))
        assert record.events == ["close", "open 0.0"] and device.online
        await device.async_shutdown()


async def wait_for_event(record: SpiRecord, event: str) -> None:
    async with asyncio.timeout(2):
        while event not in record.events:
            await asyncio.sleep(0.01)


@pytest.mark.parametrize(
    ("limit", "white_mode", "leds", "can_be_raised"),
    [
        (None, "None", 341, True),
        (None, "Accurate", 256, True),
        ("32768\n", "None", 2730, False),
        # spidev itself pauses after 65535 bytes.
        ("1000000\n", "None", 5461, False),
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
