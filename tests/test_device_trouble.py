"""What a device tells people about why it is offline (Device.trouble)."""

import ast
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
import serial
from ledfx_senders.e131_packet import DEFAULT_PORT
from serial.urlhandler import protocol_loop

import ledfx
from ledfx.devices import Device
from ledfx.devices.adalight import AdalightDevice
from ledfx.devices.e131 import E131Device
from ledfx.devices.govee import Govee
from ledfx.devices.open_pixel_control import OpenPixelControl
from ledfx.devices.openrgb import OpenRGB
from ledfx.devices.output_supervisor import OutputNotReady, OutputT
from ledfx.devices.udp import UDPRealtimeDevice
from tests.test_utilities.device_context import device_context
from tests.test_utilities.device_output import flush_and_wait, settle

# What a library's error can hold, and a person must never be shown.
SECRET_ERROR = "GET http://192.0.2.9/api/secret-token/state failed"


def openrgb(address: str = "127.0.0.1") -> OpenRGB:
    config = {"name": "PC", "ip_address": address, "pixel_count": 1}
    return OpenRGB(device_context(), OpenRGB.Config.model_validate(config))


def adalight(com_port: str) -> AdalightDevice:
    config = {"name": "Strip", "com_port": com_port, "pixel_count": 1}
    return AdalightDevice(
        device_context(), AdalightDevice.Config.model_validate(config)
    )


async def reason_after_opening(device: Device[OutputT]) -> str:
    device.activate()
    await settle(device)
    trouble = device.trouble
    await device.async_shutdown()
    assert trouble is not None and not device.online
    assert "secret-token" not in trouble.reason and "192.0.2.9" not in trouble.reason
    return trouble.reason


async def test_a_device_nobody_has_tried_has_no_trouble() -> None:
    device = openrgb()
    assert device.online and device.trouble is None
    await device.async_shutdown()


async def test_an_address_that_is_not_found_says_so() -> None:
    device = openrgb("pc.test")
    failed = OutputNotReady(SECRET_ERROR, told="Its address could not be found")
    with patch("ledfx.devices.context.look_up", side_effect=failed):
        # Looked up by a refresh, then by an open.
        await device.resolve_address()
        assert device.trouble is not None
        assert device.trouble.reason == "Its address could not be found"
        assert await reason_after_opening(device) == "Its address could not be found"


async def test_a_server_that_does_not_answer_is_named_by_its_address() -> None:
    with patch(
        "ledfx.devices.openrgb.EndingOpenRGBClient", side_effect=OSError(SECRET_ERROR)
    ):
        reason = await reason_after_opening(openrgb())
    assert reason == "No answer from 127.0.0.1."


async def test_a_serial_port_that_does_not_open_says_so() -> None:
    with patch("serial.Serial", side_effect=serial.SerialException(SECRET_ERROR)):
        reason = await reason_after_opening(adalight("/dev/ttyTEST"))
    assert reason == "The serial port could not be opened. Is the device plugged in?"


async def test_a_device_without_a_serial_port_asks_for_one() -> None:
    assert await reason_after_opening(adalight("")) == "No serial port is chosen."


async def test_a_lost_port_is_named_and_the_error_is_not_quoted() -> None:
    device = adalight("loop://")
    port = protocol_loop.Serial("loop://")
    with patch("serial.Serial", return_value=port):
        device.activate()
        await settle(device)
        with patch.object(
            port, "write", side_effect=serial.SerialException(SECRET_ERROR)
        ):
            flush_and_wait(device, np.zeros((1, 3)))
    assert device.trouble is not None
    assert device.trouble.reason == "The connection to loop:// was lost."
    await device.async_shutdown()


async def test_a_bug_in_an_open_does_not_blame_the_device() -> None:
    config = {"name": "Lamp", "ip_address": "127.0.0.1", "pixel_count": 1}
    device = Govee(device_context(), Govee.Config.model_validate(config))
    with patch.object(device, "_connect_to", side_effect=RuntimeError(SECRET_ERROR)):
        reason = await reason_after_opening(device)
    assert reason == "LedFx could not connect to 127.0.0.1."


@pytest.mark.parametrize(
    ("changes", "address"),
    [
        ({"transmission": "unicast", "ip_address": "192.0.2.1"}, "192.0.2.1"),
        ({"transmission": "multicast"}, "universe 1"),
        ({"transmission": "multicast", "pixel_count": 400}, "universes 1-3"),
    ],
)
async def test_the_address_of_an_e131_device(
    changes: dict[str, object], address: str
) -> None:
    config = {"name": "sACN", "pixel_count": 10, "port": DEFAULT_PORT, **changes}
    device = E131Device(device_context(), E131Device.Config.model_validate(config))
    assert device.address == address
    await device.async_shutdown()


@pytest.mark.parametrize(
    ("device_class", "pixels", "reason"),
    [
        (
            UDPRealtimeDevice,
            65537,
            "The UDP realtime protocol takes 65536 LEDs at most.",
        ),
        (OpenPixelControl, 21846, "Open Pixel Control takes 21845 LEDs at most."),
    ],
)
async def test_too_many_pixels_for_the_protocol_are_named(
    device_class: type[Device[OutputT]], pixels: int, reason: str
) -> None:
    config = {"name": "Wall", "ip_address": "127.0.0.1", "pixel_count": pixels}
    device = device_class(device_context(), device_class.Config.model_validate(config))
    assert await reason_after_opening(device) == reason


async def test_a_stored_light_with_too_many_leds_for_hyperhdr_says_so() -> None:
    config = {
        "name": "Wall",
        "ip_address": "127.0.0.1",
        "pixel_count": 501,
        "udp_packet_type": "RGB (HyperHDR)",
    }
    device = UDPRealtimeDevice(
        device_context(), UDPRealtimeDevice.Config.model_validate(config)
    )
    assert await reason_after_opening(device) == (
        "HyperHDR takes 500 LEDs at most. For another receiver, choose another format."
    )


async def test_a_stored_light_without_room_for_white_says_so() -> None:
    config = {
        "name": "Wall",
        "ip_address": "127.0.0.1",
        "pixel_count": 365,
        "udp_packet_type": "DRGBW",
        "white_mode": "Accurate",
    }
    device = UDPRealtimeDevice(
        device_context(), UDPRealtimeDevice.Config.model_validate(config)
    )
    assert await reason_after_opening(device) == (
        "White LEDs need the format DRGBW, which takes 364 LEDs at most."
    )


def _is_written_out(told: ast.expr) -> bool:
    """A plain text, a Message, or one that is written out elsewhere, by its name.
    tests/test_messages.py checks what stands in a Message or a Sentence."""
    match told:
        case ast.Constant() | ast.Call(func=ast.Name(id="Message")):
            return True
        case ast.IfExp(body=body, orelse=orelse):
            return _is_written_out(body) and _is_written_out(orelse)
        case ast.Name(id=name) | ast.Call(func=ast.Name(id=name)):
            return name.isupper()
    return False


def test_every_sentence_for_people_is_written_out_in_the_code() -> None:
    """Never put together from a value: that could be a library's error,
    with a token in it."""
    wrong: list[str] = []
    sentences = 0
    for path in Path(ledfx.__file__).parent.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.keyword) or node.arg != "told":
                continue
            written_out = _is_written_out(node.value)
            passed_on = ast.unparse(node.value) in {
                "told",
                "error.told",
                "self.message",
            }
            sentences += written_out
            if not written_out and not passed_on:
                wrong.append(f"{path.name}:{node.value.lineno}")
    assert sentences > 0 and wrong == []
