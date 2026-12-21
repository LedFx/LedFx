"""A Launchpad on the Device output lifecycle: its MIDI ports open off
the event loop when its output opens, each frame is sent to it, and it is
blanked and closed when it stops or a frame fails."""

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import ClassVar
from unittest.mock import patch

import numpy as np
from numpy.typing import NDArray
from typing_extensions import override

import ledfx.devices.launchpad_lib as launchpad
from ledfx.devices import SubVirtual
from ledfx.devices.launchpad import LaunchpadDevice, LaunchpadModel
from tests.test_utilities.device_context import device_context
from tests.test_utilities.device_output import settle


class PadRecord:
    """What the FakePad was asked, and how it answers."""

    def __init__(self) -> None:
        self.clear()

    def clear(self) -> None:
        self.attached = True
        self.flush_works = True
        self.calls: list[str] = []
        self.frames: list[NDArray[np.generic]] = []
        self.opened_on: list[threading.Thread] = []
        self.checked_on: list[threading.Thread] = []
        self.closed_on: list[threading.Thread] = []


PAD = PadRecord()


class FakePad(launchpad.LaunchpadBase):
    """A Launchpad whose MIDI ports are not real: it records what it is
    asked in PAD."""

    segments: ClassVar[list[tuple[str, str, list[list[int]], int]]] = [
        ("Grid", "mdi:grid", [[0, 63]], 8),
        ("Top", "mdi:arrow-up", [[64, 72]], 1),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.supported = True
        self.is_open = False

    @override
    def Check(self, number: int = 0, name: str = "Launchpad") -> bool:
        PAD.checked_on.append(threading.current_thread())
        return PAD.attached

    @override
    def Open(self, number: int = 0, name: str = "Launchpad") -> bool:
        PAD.calls.append("open")
        PAD.opened_on.append(threading.current_thread())
        self.is_open = True
        return True

    @override
    def flush(self, data: NDArray[np.generic], alpha: bool, diag: bool) -> bool:
        PAD.frames.append(data)
        return PAD.flush_works

    @override
    def Close(self) -> None:
        """Also called by __del__: a probe that never opened its ports
        closes nothing."""
        if self.is_open:
            PAD.calls.append("close")
            PAD.closed_on.append(threading.current_thread())
            self.is_open = False


@contextmanager
def a_launchpad() -> Iterator[None]:
    """One FakePad, found by its MIDI port name."""
    PAD.clear()
    models = [LaunchpadModel("Fake Pad", "fake", 0, FakePad())]
    with (
        patch("ledfx.devices.launchpad.launchpads", models),
        patch("ledfx.devices.launchpad.launchpad.Launchpad", FakePad),
        patch("ledfx.devices.launchpad.launchpad.LaunchpadBase", FakePad),
    ):
        yield


def launchpad_device(create_segments: bool = False) -> LaunchpadDevice:
    config = LaunchpadDevice.Config.model_validate(
        {"name": "pad", "pixel_count": 4, "create_segments": create_segments}
    )
    return LaunchpadDevice(device_context(), config)


async def test_a_launchpad_opens_off_the_loop_and_gets_each_frame() -> None:
    with a_launchpad():
        device = launchpad_device()
        device.activate()
        await settle(device)
        device.flush(np.ones((4, 3)))
        assert device.online
        assert PAD.calls == ["open"]
        assert PAD.opened_on != [threading.current_thread()]
        assert len(PAD.frames) == 1
        await device.async_shutdown()


async def test_a_launchpad_whose_size_grew_is_blanked_whole() -> None:
    with a_launchpad():
        device = launchpad_device()
        device.activate()
        await settle(device)
        device.update_config({"pixel_count": 81})
        await settle(device)
        device.deactivate()
        await settle(device)
        # Each blank frame covers the size its output was opened for, so
        # the last one darkens every pad.
        blanks = [frame for frame in PAD.frames if not frame.any()]
        assert len(blanks[-1]) == 81
        await device.async_shutdown()


async def test_a_launchpad_is_blanked_and_closed_when_it_stops() -> None:
    with a_launchpad():
        device = launchpad_device()
        device.activate()
        await settle(device)
        device.deactivate()
        await settle(device)
        assert PAD.calls == ["open", "close"]
        (blank,) = PAD.frames
        assert not blank.any()
        await device.async_shutdown()


async def test_a_launchpad_closes_off_the_loop() -> None:
    with a_launchpad():
        device = launchpad_device()
        device.activate()
        await settle(device)
        await device.async_shutdown()
        [closed_on] = PAD.closed_on
        assert closed_on is not threading.current_thread()


async def test_no_launchpad_attached_leaves_the_device_offline() -> None:
    with a_launchpad():
        PAD.attached = False
        device = launchpad_device()
        device.activate()
        await settle(device)
        assert not device.online
        assert PAD.calls == []
        await device.async_shutdown()


async def test_a_failed_frame_closes_the_launchpad() -> None:
    """Before, a failed frame set the device offline for good; now its
    output is lost, closed, and opened again with backoff."""
    with a_launchpad():
        device = launchpad_device()
        device.activate()
        await settle(device)
        PAD.flush_works = False
        device.flush(np.ones((4, 3)))
        await settle(device)
        assert PAD.calls == ["open", "close"]
        await device.async_shutdown()


async def test_launchpad_segments_skipped_without_device() -> None:
    with a_launchpad():
        PAD.attached = False
        device = launchpad_device(create_segments=True)
        assert await device.find_sub_virtuals() == []


async def test_launchpad_segments_are_found_without_opening_it() -> None:
    with a_launchpad():
        device = launchpad_device(create_segments=True)
        assert await device.find_sub_virtuals() == [
            SubVirtual("grid", "Grid", "mdi:grid", [(0, 63)], rows=8),
            SubVirtual("top", "Top", "mdi:arrow-up", [(64, 72)], rows=1),
        ]
        assert PAD.calls == []


async def test_the_ports_are_searched_off_the_loop() -> None:
    with a_launchpad():
        device = launchpad_device(create_segments=True)
        await device.find_sub_virtuals()
        assert PAD.checked_on
        assert threading.current_thread() not in PAD.checked_on
