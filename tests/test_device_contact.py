"""Whether a device answered when LedFx last asked it (Device.contact). Every
question here is one that LedFx asks anyway, when the device is set up or its
output opens."""

import asyncio
import json
from collections.abc import Mapping
from contextlib import suppress
from ipaddress import IPv4Address
from unittest.mock import AsyncMock, Mock

import pytest
import requests
from lifx.exceptions import LifxProtocolError, LifxTimeoutError

from ledfx.devices import AddressLookupDevice, lifx, openrgb, twinkly_squares, zengee
from ledfx.devices.ddp import DDPDevice
from ledfx.devices.dummy import DummyDevice
from ledfx.devices.e131 import E131Device
from ledfx.devices.govee import Govee
from ledfx.devices.hue import HueAnotherBridge, HueAppNeeded, HueDevice, HueRejected
from ledfx.devices.lifx import LifxDevice, NoTilesYet
from ledfx.devices.nanoleaf import NanoleafDevice
from ledfx.devices.openrgb import OpenRGB, ServerNotReached
from ledfx.devices.output_supervisor import OutputNotReady, OutputT, OutputUnsupported
from ledfx.devices.twinkly import TwinklyDevice
from ledfx.devices.twinkly_client import NoAnswer, RequestRefused, TwinklyClient
from ledfx.devices.twinkly_squares import TwinklySquaresDevice
from ledfx.devices.wled import WLEDDevice
from ledfx.devices.zengee import ZenggeDevice
from ledfx.events import Event, Resource, ResourceChangedEvent
from ledfx.messages import Message
from ledfx.trouble import Contact
from ledfx.utils import WLED, WLEDNoAnswer, WLEDRefused
from tests.test_govee_lifecycle import FakeGoveeSocket, FakeSockets, govee_sockets
from tests.test_utilities.device_context import (
    TestDeviceContext,
    device_context_parts,
)
from tests.test_utilities.device_output import settle, use_fast_retries, wait_until
from tests.test_utilities.fake_nanoleaf import TOKEN, running_nanoleaf
from tests.test_utilities.fake_wled import wled_info
from tests.test_utilities.ports import port_of_its_own

HERE = IPv4Address("127.0.0.1")
ONE_LED = {"pixel_count": 1}
FOUR_LEDS = {"pixel_count": 4}
TOLD = Message("device_address_missing", "The device has no address in its settings.")


@pytest.fixture(autouse=True)
def fast_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    use_fast_retries(monkeypatch)


def a_device(
    of_type: type[AddressLookupDevice[OutputT]],
    settings: Mapping[str, object] | None = None,
    parts: TestDeviceContext | None = None,
) -> AddressLookupDevice[OutputT]:
    config = of_type.config_model().model_validate(
        {"name": "lamp", "ip_address": str(HERE), **(settings or {})}
    )
    return of_type((parts or device_context_parts()).context, config)


async def set_up(device: AddressLookupDevice[OutputT]) -> None:
    """As when LedFx starts: one that fails is kept."""
    with suppress(ValueError, OSError):
        await device.async_initialize()


def changes_told(parts: TestDeviceContext) -> list[Event]:
    return [
        event
        for event in parts.events.fired
        if isinstance(event, ResourceChangedEvent) and event.resource == Resource.DEVICE
    ]


# ---- a WLED, which LedFx asks when it starts


def wled_answers(monkeypatch: pytest.MonkeyPatch, answer: object) -> None:
    monkeypatch.setattr(WLED, "get_config", AsyncMock(side_effect=[answer] * 9))


async def test_nobody_asked_yet() -> None:
    assert a_device(WLEDDevice).contact == "unknown"


@pytest.mark.parametrize(
    ("answer", "contact"),
    [
        pytest.param(wled_info(4), "answered", id="it answers"),
        pytest.param(WLEDNoAnswer("off"), "no_answer", id="it is off"),
        pytest.param(WLEDRefused("busy", 503), "answered", id="it refuses"),
        pytest.param({"leds": {}}, "answered", id="it answers oddly"),
        pytest.param(
            json.JSONDecodeError("a page", "<html>", 0), "no_answer", id="a router"
        ),
    ],
)
async def test_an_unused_wled_says_whether_it_answered(
    monkeypatch: pytest.MonkeyPatch, answer: object, contact: Contact
) -> None:
    wled_answers(monkeypatch, answer)
    device = a_device(WLEDDevice, FOUR_LEDS)
    await set_up(device)
    assert device.contact == contact
    # As before, also in v1.
    assert device.online
    assert device.trouble is None


async def test_another_wled_at_its_address_is_no_answer_of_its_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wled_answers(monkeypatch, {**wled_info(4), "mac": "aabbccddeeff"})
    parts = device_context_parts()
    device = a_device(WLEDDevice, FOUR_LEDS, parts)
    device.hardware_id = "112233445566"
    monkeypatch.setattr(
        type(device._context.lights), "is_another_light", AsyncMock(return_value=True)
    )
    await set_up(device)
    assert device.contact == "no_answer"
    # Not that it answered, and then that it didn't.
    assert len(changes_told(parts)) == 1


async def test_a_wled_that_answers_again_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wled_answers(monkeypatch, WLEDNoAnswer("off"))
    parts = device_context_parts()
    device = a_device(WLEDDevice, FOUR_LEDS, parts)
    await set_up(device)
    assert device.contact == "no_answer"
    wled_answers(monkeypatch, wled_info(4))
    device.activate()
    await settle(device)
    await wait_until(lambda: device.contact == "answered")
    await device.async_shutdown()
    # Once for each change, and to v2 only: v1 has no such event.
    assert len(changes_told(parts)) == 2


async def test_the_same_answer_again_is_told_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wled_answers(monkeypatch, WLEDNoAnswer("off"))
    parts = device_context_parts()
    device = a_device(WLEDDevice, FOUR_LEDS, parts)
    await set_up(device)
    fired = [event.event_type for event in parts.events.fired]
    assert fired == [Event.RESOURCE_CHANGED]
    await set_up(device)
    assert len(changes_told(parts)) == 1


async def test_a_new_address_is_not_known_yet(monkeypatch: pytest.MonkeyPatch) -> None:
    wled_answers(monkeypatch, wled_info(4))
    device = a_device(WLEDDevice, FOUR_LEDS)
    await set_up(device)
    device.update_config({"name": "shelf"})
    assert device.contact == "answered"
    device.update_config({"ip_address": "127.0.0.2"})
    assert device.contact == "unknown"


async def test_an_answer_from_the_address_before_does_not_count() -> None:
    device = a_device(WLEDDevice, FOUR_LEDS)
    await device.resolve_address()
    with device._asking(HERE, no_answer=WLEDNoAnswer):
        device.update_config({"ip_address": "127.0.0.2"})
        await device.resolve_address()
        assert device.contact == "unknown"
        with (
            suppress(WLEDNoAnswer),
            device._asking(IPv4Address("127.0.0.2"), no_answer=WLEDNoAnswer),
        ):
            raise WLEDNoAnswer("off")
    assert device.contact == "no_answer"


async def test_a_question_that_is_cancelled_says_nothing() -> None:
    device = a_device(WLEDDevice, FOUR_LEDS)
    await device.resolve_address()
    with (
        pytest.raises(asyncio.CancelledError),
        device._asking(HERE, no_answer=WLEDNoAnswer),
    ):
        raise asyncio.CancelledError
    assert device.contact == "unknown"


# ---- the types that LedFx can't ask


async def test_ddp_never_answers() -> None:
    assert await used(a_device(DDPDevice, FOUR_LEDS)) == "unknown"


async def test_multicast_never_answers() -> None:
    settings = {"transmission": "multicast", **FOUR_LEDS}
    assert await used(a_device(E131Device, settings)) == "unknown"


async def test_a_type_without_an_address_is_not_asked() -> None:
    config = DummyDevice.Config.model_validate({"name": "lamp", **FOUR_LEDS})
    assert DummyDevice(device_context_parts().context, config).contact == "unknown"


# ---- the others that LedFx asks when it starts


@pytest.mark.parametrize(
    ("answer", "contact"),
    [
        pytest.param(None, "no_answer", id="none found"),
        pytest.param(LifxTimeoutError("late"), "no_answer", id="too late"),
        pytest.param(NoTilesYet("none"), "answered", id="no tiles yet"),
        pytest.param(LifxProtocolError("odd"), "answered", id="an odd answer"),
    ],
)
async def test_an_unused_lifx(
    monkeypatch: pytest.MonkeyPatch, answer: object, contact: Contact
) -> None:
    monkeypatch.setattr(lifx, "detect_lifx_device", AsyncMock(side_effect=[answer] * 9))
    device = a_device(LifxDevice)
    await set_up(device)
    assert device.contact == contact


@pytest.mark.parametrize(
    ("error", "contact"),
    [
        pytest.param(ConnectionError("off"), "no_answer", id="off"),
        pytest.param(HueAnotherBridge("other"), "no_answer", id="another bridge"),
        pytest.param(HueRejected("no", told=TOLD), "answered", id="refused"),
        pytest.param(HueAppNeeded("old", told=TOLD), "answered", id="too old"),
    ],
)
@pytest.mark.parametrize("question", ["_hue_register", "_discover_zone"])
async def test_an_unused_hue_says_whether_its_bridge_answered(
    monkeypatch: pytest.MonkeyPatch, question: str, error: Exception, contact: Contact
) -> None:
    monkeypatch.setattr(HueDevice, "_hue_register", Mock(return_value=None))
    monkeypatch.setattr(HueDevice, question, Mock(side_effect=error))
    device = a_device(
        HueDevice, {"group_name": "Room", "username": "me", "clientkey": "1" * 32}
    )
    with suppress(HueRejected, OutputUnsupported):
        await set_up(device)
    assert device.contact == contact


async def test_an_unused_nanoleaf_answers() -> None:
    async with running_nanoleaf({"model": "NL29"}) as panel:
        device = a_device(NanoleafDevice, {"port": panel.port, "auth_token": TOKEN})
        await set_up(device)
        assert device.contact == "answered"
        await device.async_shutdown()


async def test_an_unused_nanoleaf_that_is_off() -> None:
    device = a_device(NanoleafDevice, {"port": port_of_its_own(), "auth_token": TOKEN})
    await set_up(device)
    assert device.contact == "no_answer"
    await device.async_shutdown()


# ---- those that are asked only once something uses them


async def used(device: AddressLookupDevice[OutputT]) -> Contact:
    """What it says before something uses it, and then."""
    await set_up(device)
    assert device.contact == "unknown"
    device.activate()
    await settle(device)
    contact = device.contact
    await device.async_shutdown()
    return contact


@pytest.mark.parametrize(
    ("error", "contact"),
    [
        pytest.param(NoAnswer("off"), "no_answer", id="off"),
        pytest.param(RequestRefused("no", status=500), "answered", id="refused"),
    ],
)
async def test_a_twinkly_that_was_read_before(
    monkeypatch: pytest.MonkeyPatch, error: Exception, contact: Contact
) -> None:
    monkeypatch.setattr(TwinklyClient, "read_info", AsyncMock(side_effect=error))
    assert await used(a_device(TwinklyDevice, FOUR_LEDS)) == contact


@pytest.mark.parametrize(
    ("error", "contact"),
    [
        pytest.param(requests.ConnectTimeout(), "no_answer", id="off"),
        pytest.param(requests.HTTPError(), "answered", id="refused"),
        pytest.param(KeyError("coordinates"), "answered", id="an odd answer"),
    ],
)
async def test_squares(
    monkeypatch: pytest.MonkeyPatch, error: Exception, contact: Contact
) -> None:
    monkeypatch.setattr(
        twinkly_squares, "read_led_coordinates", Mock(side_effect=error)
    )
    assert await used(a_device(TwinklySquaresDevice, {"panel_count": 1})) == contact


@pytest.mark.parametrize("answers", [True, False])
async def test_a_govee(answers: bool) -> None:
    lamp = FakeGoveeSocket() if answers else FakeGoveeSocket(reply_from=None)
    with govee_sockets(FakeSockets(lamp)):
        contact = await used(a_device(Govee, ONE_LED))
    assert contact == ("answered" if answers else "no_answer")


async def test_a_govee_whose_status_is_ignored_stays_unknown() -> None:
    with govee_sockets(FakeSockets(FakeGoveeSocket())):
        contact = await used(a_device(Govee, {"ignore_status": True, **ONE_LED}))
    assert contact == "unknown"


async def test_a_zengge_that_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    off = Mock(side_effect=OutputNotReady("cannot reach the bulb"))
    monkeypatch.setattr(zengee, "connect_to_bulb", off)
    assert await used(a_device(ZenggeDevice, ONE_LED)) == "no_answer"


@pytest.mark.parametrize(
    ("error", "contact"),
    [
        pytest.param(ServerNotReached("off"), "no_answer", id="no server"),
        pytest.param(OutputNotReady("not listed"), "answered", id="not listed"),
    ],
)
async def test_an_openrgb_device_says_whether_its_server_answered(
    monkeypatch: pytest.MonkeyPatch, error: Exception, contact: Contact
) -> None:
    monkeypatch.setattr(openrgb, "connect_to_server", Mock(side_effect=error))
    assert await used(a_device(OpenRGB, ONE_LED)) == contact
