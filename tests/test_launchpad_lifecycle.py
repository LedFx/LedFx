"""A Launchpad on the Device output lifecycle: its MIDI ports open off
the event loop when its output opens, each frame is sent to it, and it is
blanked and closed when it stops or a frame fails."""

import threading
from collections.abc import Generator
from contextlib import contextmanager
from typing import ClassVar
from unittest.mock import patch

import numpy as np
import pytest
from numpy.typing import NDArray
from typing_extensions import override

import ledfx.devices.launchpad_lib as launchpad
from ledfx.devices import SubVirtual
from ledfx.devices.launchpad import (
    LaunchpadDevice,
    LaunchpadModel,
    open_launchpad,
)
from ledfx.devices.output_supervisor import OutputNotReady, OutputUnsupported
from tests.test_utilities.device_context import device_context
from tests.test_utilities.device_output import flush_and_wait, settle
from tests.test_utilities.sentences import key_of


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
def a_launchpad() -> Generator[None, None, None]:
    """One FakePad, found by its MIDI port name."""
    PAD.clear()
    models = [LaunchpadModel("Fake Pad", "fake", 0, FakePad())]
    with (
        patch("ledfx.devices.launchpad.launchpads", models),
        patch("ledfx.devices.launchpad.launchpad.Launchpad", FakePad),
        patch("ledfx.devices.launchpad.launchpad.LaunchpadBase", FakePad),
    ):
        yield


def unsupported_pad() -> LaunchpadModel:
    pad = FakePad()
    pad.supported = False
    return LaunchpadModel("Old Pad", "fake", 0, pad)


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
        flush_and_wait(device, np.ones((4, 3)))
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
        assert device.trouble is not None and not device.online
        assert key_of(device.trouble.told) == "launchpad_not_connected"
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
        flush_and_wait(device, np.ones((4, 3)))
        await settle(device)
        assert PAD.calls == ["open", "close"]
        assert device.trouble is not None and not device.online
        assert key_of(device.trouble.told) == "launchpad_connection_lost"
        await device.async_shutdown()


@pytest.mark.parametrize(
    ("opens", "key"),
    [(False, "launchpad_not_opened"), (True, "launchpad_not_supported")],
)
async def test_a_launchpad_that_cannot_be_used_says_why(opens: bool, key: str) -> None:
    with (
        a_launchpad(),
        patch.object(FakePad, "Open", return_value=opens),
        patch("ledfx.devices.launchpad.launchpads", [unsupported_pad()]),
    ):
        device = launchpad_device()
        device.activate()
        await settle(device)
        assert device.trouble is not None and not device.online
        assert key_of(device.trouble.told) == key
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


class FakePort:
    """An open MIDI port that is not real."""

    def __init__(self) -> None:
        self.is_open = True
        self.sent: list[bytes | list[int]] = []
        # Raised by every message sent, if set.
        self.send_error: Exception | None = None

    def send_message(self, message: bytes | list[int]) -> None:
        if self.send_error is not None:
            raise self.send_error
        self.sent.append(message)

    def close_port(self) -> None:
        self.is_open = False


class FakeMidi(launchpad.RtmidiWrap):
    """The MIDI of an attached pad, with no real ports. An output or input
    that does not open is one another program holds."""

    def __init__(self, *, output_opens: bool = True, input_opens: bool = True) -> None:
        super().__init__()
        self.output_opens = output_opens
        self.input_opens = input_opens
        self.output_port = FakePort()
        self.input_port = FakePort()

    @override
    def SearchDevices(
        self, name: str, output: bool = True, input: bool = True, quiet: bool = True
    ) -> list[int]:
        return [0, 1]

    @override
    def OpenOutput(self, midi_id: int) -> bool:
        if self.output_opens:
            self.devOut = self.output_port
        return self.output_opens

    @override
    def OpenInput(self, midi_id: int) -> bool:
        if self.input_opens:
            self.devIn = self.input_port
        return self.input_opens

    def holds_a_port(self) -> bool:
        return self.devIn is not None or self.devOut is not None


def open_the_pad(pad: launchpad.LaunchpadBase, midi: FakeMidi) -> LaunchpadModel:
    """open_launchpad, with pad the one attached, on midi."""
    pad.midi = midi
    models = [LaunchpadModel("Fake Pad", "fake", 0, pad)]
    with (
        patch("ledfx.devices.launchpad.launchpads", models),
        patch("ledfx.devices.launchpad.launchpad.Launchpad", FakePad),
    ):
        PAD.clear()
        return open_launchpad()


def test_closing_a_pro_mk3_closes_its_ports() -> None:
    midi = FakeMidi()
    pad = launchpad.LaunchpadProMk3()
    with pytest.raises(OutputUnsupported):
        open_the_pad(pad, midi)
    assert not midi.output_port.is_open and not midi.input_port.is_open
    # Its last message puts it back in live mode.
    assert midi.output_port.sent[-1] == bytes([0xF0, 0, 32, 41, 2, 14, 14, 0, 0xF7])


def test_a_pro_mk3_that_takes_no_message_still_closes_its_ports() -> None:
    pad = launchpad.LaunchpadProMk3()
    midi = FakeMidi()
    pad.midi = midi
    assert pad.Open()
    midi.output_port.send_error = RuntimeError("unplugged")
    with pytest.raises(RuntimeError, match="unplugged"):
        pad.Close()
    assert not midi.holds_a_port()


@pytest.mark.parametrize("pad_class", [launchpad.LaunchpadMk2, launchpad.LaunchpadS])
def test_a_pad_whose_input_does_not_open_lets_go_of_its_output(
    pad_class: type[launchpad.LaunchpadBase],
) -> None:
    midi = FakeMidi(input_opens=False)
    # Held, as LedFx's pads are: a pad nothing holds closes as it goes.
    pad = pad_class()
    with pytest.raises(OutputNotReady):
        open_the_pad(pad, midi)
    assert not midi.output_port.is_open and not midi.holds_a_port()


def test_a_pad_that_refuses_its_mode_lets_go_of_both_ports() -> None:
    midi = FakeMidi()
    midi.output_port.send_error = RuntimeError("unplugged")
    pad = launchpad.LaunchpadLPX()
    with pytest.raises(RuntimeError, match="unplugged"):
        open_the_pad(pad, midi)
    assert not midi.output_port.is_open and not midi.input_port.is_open


def test_a_launchpad_s_whose_output_is_taken_is_tried_again_later() -> None:
    with pytest.raises(OutputNotReady):
        open_the_pad(launchpad.LaunchpadS(), FakeMidi(output_opens=False))


async def test_a_blank_frame_that_fails_still_closes_the_ports() -> None:
    """An unplugged pad can fail its last frame with any error."""
    with a_launchpad():
        device = launchpad_device()
        device.activate()
        await settle(device)
        with patch.object(FakePad, "flush", side_effect=OSError("unplugged")):
            await device.async_shutdown()
        assert PAD.calls == ["open", "close"]
