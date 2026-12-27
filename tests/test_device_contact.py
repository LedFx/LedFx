"""Whether a device answered when LedFx last asked it (Device.contact). Every
question here is one that LedFx asks anyway, when the device is set up or its
output opens."""

import asyncio
import json
import threading
from collections.abc import Mapping
from contextlib import suppress
from ipaddress import IPv4Address
from unittest.mock import AsyncMock, Mock, patch

import pytest
import requests
from aiohttp import web
from lifx.exceptions import (
    LifxConnectionError,
    LifxError,
    LifxNetworkError,
    LifxProtocolError,
    LifxTimeoutError,
)

from ledfx.devices import (
    AddressLookupDevice,
    hue,
    lifx,
    nanoleaf,
    openrgb,
    twinkly_squares,
    zengee,
)
from ledfx.devices.ddp import DDPDevice
from ledfx.devices.dummy import DummyDevice
from ledfx.devices.e131 import E131Device
from ledfx.devices.govee import Govee
from ledfx.devices.hue import (
    BridgeAccess,
    HueAnotherBridge,
    HueAppNeeded,
    HueDevice,
    HueHttpError,
    HueRejected,
)
from ledfx.devices.lifx import LifxDevice, NoTilesYet
from ledfx.devices.nanoleaf import NanoleafDevice, OddReply
from ledfx.devices.openrgb import OpenRGB, ServerNotReached
from ledfx.devices.output_supervisor import (
    OpenAttempt,
    OutputNotReady,
    OutputT,
    OutputUnsupported,
)
from ledfx.devices.twinkly import TwinklyDevice
from ledfx.devices.twinkly_client import NoAnswer, RequestRefused, TwinklyClient
from ledfx.devices.twinkly_squares import TwinklySquaresDevice
from ledfx.devices.wled import WLEDDevice
from ledfx.devices.zengee import ZenggeDevice
from ledfx.errors import RefusedConfig
from ledfx.events import Event, Resource, ResourceChangedEvent
from ledfx.messages import Message
from ledfx.openrgb_client import TooManyDevices
from ledfx.trouble import Contact
from ledfx.utils import WLED, WLEDNoAnswer, WLEDRefused
from tests.test_govee_lifecycle import FakeGoveeSocket, FakeSockets, govee_sockets
from tests.test_utilities.device_context import (
    TestDeviceContext,
    device_context_parts,
)
from tests.test_utilities.device_output import settle, use_fast_retries
from tests.test_utilities.fake_nanoleaf import TOKEN, FakeNanoleaf, running_nanoleaf
from tests.test_utilities.fake_wled import wled_info
from tests.test_utilities.ports import port_of_its_own
from tests.test_utilities.waiting import until
from tests.test_zengge_lifecycle import FakeBulb

HERE = IPv4Address("127.0.0.1")
ONE_LED = {"pixel_count": 1}
FOUR_LEDS = {"pixel_count": 4}
NOT_WLED = RefusedConfig(
    Message("device_not_wled", "Device is not WLED compatible"), setting="ip_address"
)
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


def an_attempt(device: AddressLookupDevice[OutputT]) -> OpenAttempt:
    return OpenAttempt(device._supervisor.config_ticket())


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
        pytest.param(WLEDRefused("no page", 404), "no_answer", id="a printer"),
        pytest.param(NOT_WLED, "no_answer", id="JSON of something else"),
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
    await until(lambda: device.contact == "answered")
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


async def test_a_device_that_is_being_added_tells_nobody() -> None:
    parts = device_context_parts()
    device = a_device(WLEDDevice, FOUR_LEDS, parts)
    await device.resolve_address()
    device.is_being_added = True
    device._note_contact(HERE, "no_answer")
    assert not changes_told(parts)
    device.mark_deleted()
    device.is_being_added = False
    device._note_contact(HERE, "answered")
    assert not changes_told(parts)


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


async def test_a_host_at_a_new_address_is_not_known_yet_and_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wled_answers(monkeypatch, wled_info(4))
    parts = device_context_parts()
    device = a_device(WLEDDevice, FOUR_LEDS, parts)
    await set_up(device)
    told = len(changes_told(parts))
    moved = AsyncMock(return_value=IPv4Address("127.0.0.2"))
    monkeypatch.setattr(AddressLookupDevice, "_look_up", moved)
    await device.resolve_address()
    assert device.contact == "unknown"
    assert len(changes_told(parts)) == told + 1


async def test_a_new_port_is_not_known_yet() -> None:
    device = a_device(OpenRGB, ONE_LED)
    await device.resolve_address()
    device._note_contact(HERE, "answered")
    device.update_config({"name": "shelf"})
    assert device.contact == "answered"
    device.update_config({"port": 6743})
    assert device.contact == "unknown"


async def test_reading_it_does_not_wait_for_a_frame() -> None:
    """A frame holds device_lock while the device takes it, and v2 reads
    contact on the event loop."""
    device = a_device(WLEDDevice, FOUR_LEDS)
    with device.device_lock:
        read = asyncio.to_thread(lambda: device.contact)
        assert await asyncio.wait_for(read, 5) == "unknown"


async def test_a_wled_without_leds_starts_no_search(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wled_answers(monkeypatch, {**wled_info(0), "mac": "aabbccddeeff"})
    device = a_device(WLEDDevice, FOUR_LEDS)
    device.hardware_id = "112233445566"
    search = AsyncMock(return_value=True)
    monkeypatch.setattr(type(device._context.lights), "is_another_light", search)
    await set_up(device)
    assert device.contact == "answered"
    search.assert_not_awaited()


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
        pytest.param(HueHttpError("503"), "answered", id="busy"),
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


async def test_a_hue_bridge_that_is_busy_answers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    busy = requests.Response()
    busy.status_code = 503
    monkeypatch.setattr(requests, "request", Mock(return_value=busy))
    device = a_device(HueDevice, {"group_name": "Room"})
    assert isinstance(device, HueDevice)
    with pytest.raises(HueHttpError):
        device._https_request(
            BridgeAccess(str(HERE), HERE, None, None, None, None), "GET", "/"
        )


async def test_an_unused_nanoleaf_that_is_busy(monkeypatch: pytest.MonkeyPatch) -> None:
    busy = AsyncMock(return_value=web.Response(status=503, text="busy"))
    monkeypatch.setattr(FakeNanoleaf, "get_info", busy)
    async with running_nanoleaf() as panel:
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


async def test_an_openrgb_server_with_too_many_devices_answered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    too_many = Mock(side_effect=TooManyDevices("1025 devices"))
    monkeypatch.setattr(openrgb, "EndingOpenRGBClient", too_many)
    assert await used(a_device(OpenRGB, ONE_LED)) == "answered"


async def test_a_govee_that_cannot_be_sent_to() -> None:
    lamp = FakeGoveeSocket()
    lamp.send_error = OSError("no route")
    with govee_sockets(FakeSockets(lamp)):
        assert await used(a_device(Govee, ONE_LED)) == "no_answer"


@pytest.mark.parametrize("tells_its_state", [True, False])
async def test_a_zengge_that_is_reached(tells_its_state: bool) -> None:
    class Bulb(FakeBulb):
        def __init__(self, address: str, connected_on: list[threading.Thread]) -> None:
            super().__init__(address, connected_on)
            self.available = tells_its_state

    def make_bulb(address: str) -> FakeBulb:
        return Bulb(address, [])

    with patch("ledfx.devices.zengee.flux_led.WifiLedBulb", side_effect=make_bulb):
        contact = await used(a_device(ZenggeDevice, ONE_LED))
    assert contact == ("answered" if tells_its_state else "no_answer")


# ---- the questions with which an output opens


async def test_a_silent_lifx_is_told_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lifx, "detect_lifx_device", AsyncMock(return_value=None))
    parts = device_context_parts()
    await set_up(a_device(LifxDevice, parts=parts))
    assert len(changes_told(parts)) == 1


@pytest.mark.parametrize(
    "error",
    [LifxTimeoutError("late"), LifxConnectionError("cut"), LifxNetworkError("")],
)
async def test_a_lifx_that_does_not_open(error: Exception) -> None:
    light = AsyncMock()
    light.set_power.side_effect = error
    bulb = a_device(LifxDevice)
    assert isinstance(bulb, LifxDevice)
    await bulb.resolve_address()
    with pytest.raises(OutputNotReady):
        await bulb._open_light(light, HERE)
    assert bulb.contact == "no_answer"
    strip = a_device(LifxDevice)
    assert isinstance(strip, LifxDevice)
    await strip.resolve_address()
    with pytest.raises((OutputNotReady, LifxError)):
        await strip._open_stream(light, HERE, 4)
    assert strip.contact == "no_answer"


async def test_a_lifx_that_does_not_tell_its_layout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    device = a_device(LifxDevice)
    assert isinstance(device, LifxDevice)
    await device.resolve_address()
    silent = AsyncMock(side_effect=LifxTimeoutError("late"))
    monkeypatch.setattr(device, "_make_sender", silent)
    with pytest.raises(OutputNotReady):
        await device._open_stream(AsyncMock(), HERE, 4)
    assert device.contact == "no_answer"


@pytest.mark.parametrize("error", [TimeoutError(), OddReply("a page", told=TOLD)])
async def test_a_nanoleaf_that_does_not_start(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    device = a_device(NanoleafDevice, {"auth_token": TOKEN, "sync_mode": "UDP"})
    assert isinstance(device, NanoleafDevice)
    await device.resolve_address()
    monkeypatch.setattr(device, "_panel_ids", Mock(return_value=[1]))
    monkeypatch.setattr(nanoleaf, "put_udp_command", AsyncMock(side_effect=error))
    with pytest.raises((OutputNotReady, OddReply)):
        await device._connect_to(HERE, an_attempt(device))
    assert device.contact == "no_answer"
    await device.async_shutdown()


@pytest.mark.parametrize(
    ("error", "contact"),
    [(ConnectionError("off"), "no_answer"), (HueHttpError("503"), "answered")],
)
async def test_a_hue_whose_zone_does_not_start(
    monkeypatch: pytest.MonkeyPatch, error: Exception, contact: Contact
) -> None:
    device = a_device(HueDevice, {"group_name": "Room"})
    assert isinstance(device, HueDevice)
    await device.resolve_address()
    monkeypatch.setattr(device, "_settings_snapshot", Mock())
    monkeypatch.setattr(hue, "shared_zone", Mock())
    monkeypatch.setattr(HueDevice, "_start_zone_sync", Mock(side_effect=error))
    with suppress(OutputNotReady, OSError):
        await device._connect_to(HERE, an_attempt(device))
    assert device.contact == contact


async def test_a_twinkly_that_does_not_start(monkeypatch: pytest.MonkeyPatch) -> None:
    device = a_device(TwinklyDevice, FOUR_LEDS)
    assert isinstance(device, TwinklyDevice)
    await device.resolve_address()
    monkeypatch.setattr(device, "_light", Mock())
    silent = AsyncMock(side_effect=NoAnswer("off"))
    monkeypatch.setattr(device, "_start_real_time", silent)
    with pytest.raises(OutputNotReady):
        await device._connect_to(HERE, an_attempt(device))
    assert device.contact == "no_answer"


async def test_squares_that_do_not_start(monkeypatch: pytest.MonkeyPatch) -> None:
    device = a_device(TwinklySquaresDevice, {"panel_count": 1})
    assert isinstance(device, TwinklySquaresDevice)
    await device.resolve_address()
    monkeypatch.setattr(device, "_layout", Mock())
    silent = Mock(side_effect=requests.ConnectTimeout())
    monkeypatch.setattr(twinkly_squares, "start_real_time", silent)
    with pytest.raises(OutputNotReady):
        await device._connect_to(HERE, an_attempt(device))
    assert device.contact == "no_answer"


async def test_an_openrgb_server_that_does_not_tell_the_layout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    device = a_device(OpenRGB, ONE_LED)
    assert isinstance(device, OpenRGB)
    await device.resolve_address()
    monkeypatch.setattr(
        openrgb, "read_layout", Mock(side_effect=ServerNotReached("off"))
    )
    assert await device._ask_for_layout() is None
    assert device.contact == "no_answer"
