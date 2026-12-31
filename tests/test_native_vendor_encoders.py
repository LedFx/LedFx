"""Actual adapter boundaries retain session ownership and validate before I/O."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from ipaddress import IPv4Address
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest
from ledfx_senders import HueSender

from ledfx.devices.adalight import AdalightOutput
from ledfx.devices.addresses import Host
from ledfx.devices.context import DeviceContext
from ledfx.devices.govee import GoveeOutput
from ledfx.devices.hue import HueOutput, HueSettings, HueZoneLease, SharedZone
from ledfx.devices.nanoleaf import NanoleafDevice
from ledfx.devices.output_supervisor import OpenAttempt
from ledfx.devices.twinkly_squares import TwinklySquaresDevice
from ledfx.devices.zengee import ZenggeOutput
from ledfx.events import DeviceGeometryChangedEvent
from ledfx.hue_bridge import BridgeAccess
from ledfx.messages import BadValue
from tests.test_utilities.device_context import (
    RecordingEvents,
    context_of_core,
    device_context,
    device_context_parts,
)
from tests.test_utilities.device_output import settle
from tests.test_utilities.fake_nanoleaf import (
    MOVED_ADDRESS,
    TOKEN,
    CaptureNanoleafSenders,
    FakeNanoleaf,
    require_moved_address,
    running_nanoleaf,
)
from tests.test_utilities.sentences import refused_with


def govee_output(sock: MagicMock) -> GoveeOutput:
    return GoveeOutput(sock, "127.0.0.1", stretch_to_fit=False)


def hue_output(sender: HueSender) -> HueOutput:
    settings = HueSettings(
        access=BridgeAccess(
            host="127.0.0.1",
            address=IPv4Address("127.0.0.1"),
            certificate=None,
            username="user",
            clientkey="00",
            application_id="opaque",
        ),
        entertainment_id="00000000-0000-0000-0000-000000000000",
        channel_ids=(7,),
    )
    return HueOutput(sender, HueZoneLease(settings, SharedZone()))


def rgb_order() -> str:
    return "RGB"


def test_adalight_adapter_preserves_inclusive_count() -> None:
    port = MagicMock()
    output = AdalightOutput(port, rgb_order)
    output.send(np.array([[1, 2, 3]]))
    port.write.assert_called_once_with(b"Ada\0\0\x55\1\2\3")
    assert isinstance(port.write.call_args.args[0], bytes)


def test_govee_invalid_frame_never_reaches_shared_socket() -> None:
    sink = MagicMock()
    output = govee_output(sink)
    with pytest.raises(ValueError):
        output.send(np.array([[1, 2, np.nan]]))
    sink.sendto.assert_not_called()
    sink.send.assert_not_called()


def test_hue_native_validation_preserves_nonfinite_error_precedence() -> None:
    sender = HueSender(
        destination="127.0.0.1",
        psk_identity=b"opaque",
        client_key=b"key",
        entertainment_id="00000000-0000-0000-0000-000000000000",
        channel_ids=(7,),
    )
    output = hue_output(sender)
    try:
        with pytest.raises(OverflowError):
            output.send(np.array([[256, np.inf, 0]]))
        assert not sender.connected
    finally:
        sender.close()


def test_hue_output_passes_the_array_to_its_sender() -> None:
    sender = MagicMock(spec=HueSender)
    output = hue_output(sender)
    frame = np.array([[17, 34, 51]])
    output.send(frame)
    sender.send.assert_called_once()
    assert sender.send.call_args.args[0] is frame
    with pytest.raises(TypeError):
        output.send(bytes([1, 2, 3]))  # pyrefly: ignore[bad-argument-type]


def test_zengge_converts_only_first_pixel() -> None:
    frame = MagicMock(spec=np.ndarray)
    frame.astype.side_effect = AssertionError("whole-frame conversion")
    frame.__getitem__.return_value = np.array([257.9, -1.9, 17.2])
    bulb = MagicMock()
    ZenggeOutput(bulb, "127.0.0.1").send(frame)
    frame.__getitem__.assert_called_once_with(0)
    bulb.setRgb.assert_called_once_with(1, 255, 17, persist=False, retry=0)


class FakeDns:
    """Stands in for look_up: a name in answers resolves to its answer,
    and an address to itself. The fake panel answers at 127.0.0.1 and
    at MOVED_ADDRESS (127.0.0.2) where that is a local address."""

    def __init__(self) -> None:
        self.answers: dict[str, IPv4Address] = {}

    async def look_up(self, host: Host, timeout: float = 3) -> IPv4Address:
        if host in self.answers:
            return self.answers[host]
        return IPv4Address(host)


def nanoleaf_device(
    panel: FakeNanoleaf, panel_ids: list[int], address: str = "127.0.0.1"
) -> NanoleafDevice:
    config = NanoleafDevice.Config.model_validate(
        {
            "name": "test",
            "ip_address": address,
            "port": panel.port,
            "auth_token": TOKEN,
            "model": "NL22",
            "pixel_layout": [{"panelId": panel_id} for panel_id in panel_ids],
            "pixel_count": len(panel_ids),
        }
    )
    return NanoleafDevice(device_context(), config)


@asynccontextmanager
async def nanoleaf_panel(
    capture: CaptureNanoleafSenders,
) -> AsyncGenerator[FakeNanoleaf, None]:
    async with running_nanoleaf() as panel:
        with patch("ledfx.devices.nanoleaf.NanoleafSender", side_effect=capture.sender):
            yield panel


async def test_nanoleaf_udp_uses_native_sender_and_rejects_short_frame() -> None:
    capture = CaptureNanoleafSenders()
    async with nanoleaf_panel(capture) as panel:
        device = nanoleaf_device(panel, [7, 9])
        device.activate()
        await settle(device)
        native = capture.senders[0]
        device.flush(np.array([[17, 34, 51], [68, 85, 102]]))
        assert native._engine.captures()[0][0] == bytes.fromhex(
            "020701112233000109014455660001"
        )
        with pytest.raises(ValueError):
            device.flush(np.array([[1, 2, 3]]))
        assert len(native._engine.captures()) == 1
        await device.async_shutdown()
    assert native.closed


@pytest.mark.parametrize(
    "panel_ids",
    [
        pytest.param([7, 7], id="repeated panel ID"),
        pytest.param([7, 256], id="panel ID out of range"),
    ],
)
async def test_nanoleaf_rejected_layout_keeps_the_live_sender(
    panel_ids: list[int],
) -> None:
    capture = CaptureNanoleafSenders()
    async with nanoleaf_panel(capture) as panel:
        device = nanoleaf_device(panel, [7])
        device.activate()
        await settle(device)
        new_layout = [{"panelId": panel_id} for panel_id in panel_ids]
        with refused_with(BadValue, "nanoleaf_layout_not_usable"):
            device.update_config(
                {"pixel_layout": new_layout, "pixel_count": len(panel_ids)}
            )
        await settle(device)
        assert len(capture.senders) == 1 and not capture.senders[0].closed
        assert device.config.as_dict()["pixel_count"] == 1
        await device.async_shutdown()


@pytest.mark.parametrize(
    "cleared_layout",
    [pytest.param([], id="empty layout"), pytest.param(None, id="no layout")],
)
async def test_nanoleaf_clearing_the_layout_keeps_the_live_sender(
    cleared_layout: list[dict[str, int]] | None,
) -> None:
    """Regression: once setup has read the panels, an edit that clears the
    layout is refused, as building the sender refused it on main, so the
    running output is kept."""
    capture = CaptureNanoleafSenders()
    async with nanoleaf_panel(capture) as panel:
        device = nanoleaf_device(panel, [7])
        device.activate()
        await settle(device)
        with refused_with(BadValue, "nanoleaf_layout_not_clearable"):
            device.update_config({"pixel_layout": cleared_layout})
        await settle(device)
        assert len(capture.senders) == 1 and not capture.senders[0].closed
        await device.async_shutdown()


async def test_nanoleaf_new_address_sends_the_udp_command_there() -> None:
    capture = CaptureNanoleafSenders()
    async with nanoleaf_panel(capture) as panel:
        require_moved_address(panel)
        device = nanoleaf_device(panel, [7])
        device.activate()
        await settle(device)
        device.update_config({"ip_address": MOVED_ADDRESS})
        await settle(device)
        commands = [request for request in panel.requests if request.method == "PUT"]
        assert [command.host for command in commands] == [
            f"127.0.0.1:{panel.port}",
            f"{MOVED_ADDRESS}:{panel.port}",
        ]
        first, second = capture.senders
        assert first.closed and not second.closed
        await device.async_shutdown()


async def test_nanoleaf_learns_who_is_at_a_new_address() -> None:
    """Somebody typed it in, so it can be another one's."""
    async with nanoleaf_panel(CaptureNanoleafSenders()) as panel:
        require_moved_address(panel)
        panel.info["name"] = "Canvas ADF9"
        device = nanoleaf_device(panel, [7])
        device.activate()
        await settle(device)
        assert device.hardware_id == "Canvas ADF9"
        panel.info["name"] = "Shapes 1234"
        device.update_config({"ip_address": MOVED_ADDRESS})
        assert device.hardware_id is None
        await settle(device)
        assert device.hardware_id == "Shapes 1234"
        await device.async_shutdown()


@pytest.mark.parametrize("sync_mode", ["UDP", "TCP"])
async def test_nanoleaf_is_known_again_after_a_wrong_address(sync_mode: str) -> None:
    async with nanoleaf_panel(CaptureNanoleafSenders()) as panel:
        panel.info["name"] = "Canvas ADF9"
        device = nanoleaf_device(panel, [7])
        device.update_config({"sync_mode": sync_mode})
        device.activate()
        await settle(device)
        device.deactivate()  # so it asks nobody at the wrong one
        device.update_config({"ip_address": "127.0.0.9"})
        device.update_config({"ip_address": "127.0.0.1"})
        assert device.hardware_id is None
        device.activate()
        await settle(device)
        assert device.hardware_id == "Canvas ADF9"
        await device.async_shutdown()


async def test_nanoleaf_is_asked_again_when_its_host_name_leads_elsewhere() -> None:
    resolved = [IPv4Address("127.0.0.1"), IPv4Address(MOVED_ADDRESS)]
    async with nanoleaf_panel(CaptureNanoleafSenders()) as panel:
        require_moved_address(panel)
        panel.info["name"] = "Canvas ADF9"
        device = nanoleaf_device(panel, [7], address="panels.test")
        with patch("ledfx.devices.context.look_up", AsyncMock(side_effect=resolved)):
            device.activate()
            await settle(device)
            assert device.hardware_id == "Canvas ADF9"
            panel.info["name"] = "Shapes 1234"
            await device.resolve_address()
            await settle(device)
        assert device.hardware_id == "Shapes 1234"
        await device.async_shutdown()


async def test_nanoleaf_that_does_not_say_who_it_is_gets_frames() -> None:
    """An odd answer, as from one that is busy: it is asked again the next time."""
    capture = CaptureNanoleafSenders()
    async with nanoleaf_panel(capture) as panel:
        info = dict(panel.info)
        panel.info.clear()
        device = nanoleaf_device(panel, [7])
        device.activate()
        await settle(device)
        assert device.hardware_id is None
        assert len(capture.senders) == 1
        panel.info.update(info, name="Canvas ADF9")
        device.deactivate()
        await settle(device)
        device.activate()
        await settle(device)
        assert device.hardware_id == "Canvas ADF9"
        await device.async_shutdown()


async def test_nanoleaf_without_a_name_is_asked_once() -> None:
    async with nanoleaf_panel(CaptureNanoleafSenders()) as panel:
        device = nanoleaf_device(panel, [7])
        for _ in range(2):
            device.activate()
            await settle(device)
            device.deactivate()
            await settle(device)
        asked = [request.path for request in panel.requests if request.method == "GET"]
        assert asked == [f"/api/v1/{TOKEN}"]
        await device.async_shutdown()


async def test_nanoleaf_that_answers_too_late_names_nobody() -> None:
    """The device can have another address by then."""
    async with nanoleaf_panel(CaptureNanoleafSenders()) as panel:
        panel.info["name"] = "Canvas ADF9"
        device = nanoleaf_device(panel, [7])
        question = (device.url(TOKEN), "127.0.0.1", IPv4Address("127.0.0.1"))
        late = MagicMock(spec=OpenAttempt)
        late.is_current.return_value = False
        await device._ask_who_it_is(*question, late)
        assert device.hardware_id is None
        late.is_current.return_value = True
        await device._ask_who_it_is(*question, late)
        assert device.hardware_id == "Canvas ADF9"
        await device.async_shutdown()


def test_govee_real_flush_keeps_shared_socket_owner() -> None:
    sink = MagicMock()
    output = govee_output(sink)
    output.send(np.array([[17, 34, 51]], dtype=np.uint8))
    sink.sendto.assert_called_once_with(
        b'{"msg": {"cmd": "razer", "data": {"pt": "uwAFsAABESIzDw=="}}}',
        ("127.0.0.1", 4003),
        timeout=0,  # a frame never waits
    )
    sink.release.assert_not_called()


async def test_nanoleaf_mode_change_closes_the_old_output_first() -> None:
    capture = CaptureNanoleafSenders()
    async with nanoleaf_panel(capture) as panel:
        device = nanoleaf_device(panel, [7])
        device.activate()
        await settle(device)
        udp = capture.senders[0]
        device.update_config({"sync_mode": "TCP"})
        await settle(device)
        assert udp.closed
        device.flush(np.array([[17, 34, 51]]))
        await panel.wait_for_frames(1)
        assert panel.frames == ["1 7 1 17 34 51 0 0"]
        device.update_config({"sync_mode": "UDP"})
        await settle(device)
        assert panel.history == ["command", "frame", "command"]
        assert len(capture.senders) == 2 and not capture.senders[1].closed
        await device.async_shutdown()
    assert capture.senders[1].closed


def twinkly_control(coordinates: list[dict[str, int]]) -> MagicMock:
    """An xled HighControlInterface for a device with LEDs at coordinates."""
    ctrl = MagicMock()
    info = MagicMock()
    info.__getitem__.return_value = len(coordinates)
    ctrl.get_device_info.return_value = info
    ctrl.get_led_layout.return_value = {"coordinates": coordinates}
    return ctrl


GRID_2X2 = [{"x": 1, "y": 1}, {"x": -1, "y": -1}, {"x": -1, "y": 1}, {"x": 1, "y": -1}]


def twinkly_device(context: DeviceContext | None = None) -> TwinklySquaresDevice:
    device = TwinklySquaresDevice(
        context if context is not None else device_context(),
        TwinklySquaresDevice.Config.model_validate(
            {"name": "test", "ip_address": "127.0.0.1", "panel_count": 1}
        ),
    )
    return device


def geometry_reports(events: RecordingEvents) -> list[tuple[str, int | None]]:
    """The geometry events fired: (device id, rows)."""
    return [
        (event.device_id, event.rows)
        for event in events.fired
        if isinstance(event, DeviceGeometryChangedEvent)
    ]


async def test_twinkly_streams_in_its_reported_led_order() -> None:
    parts = device_context_parts()
    device = twinkly_device(parts.context)
    ctrl = twinkly_control(GRID_2X2)
    with patch("ledfx.devices.twinkly_squares.TwinklyController", return_value=ctrl):
        device.activate()
        await settle(device)
    # The 2x2 grid's rows go to the VirtualManager, which saves them, after
    # the new size (4 LEDs, not one panel's 64).
    assert geometry_reports(parts.events) == [(device.id, None), (device.id, 2)]
    ctrl.set_mode.assert_called_once_with("rt")
    frame = np.array([[1, 2, 3], [4, 5, 6], [257, -1, 17], [10, 11, 12]])
    device.flush(frame)
    received = ctrl.set_rt_frame_socket.call_args
    assert received.kwargs == {"version": 3}
    assert received.args[0].getvalue() == bytes(
        [4, 5, 6, 1, 255, 17, 1, 2, 3, 10, 11, 12]
    )
    with pytest.raises(ValueError):
        device.flush(np.full((4, 3), np.nan))
    assert ctrl.set_rt_frame_socket.call_count == 1
    device.deactivate()
    # No HTTP on the caller's thread: the loop switches the device back.
    ctrl.set_mode.assert_called_once_with("rt")
    await settle(device)
    ctrl.set_mode.assert_called_with("movie")
    await device.async_shutdown()


async def test_twinkly_reports_a_detected_pixel_count_as_new_geometry() -> None:
    """Bug fix (#2210): Twinkly stored the pixel count it detected without
    update_config, so no geometry event fired and its own virtual kept the
    old size. A later config update then put the panels' count back."""
    parts = device_context_parts()
    device = twinkly_device(parts.context)
    assert device.pixel_count == 64
    with patch(
        "ledfx.devices.twinkly_squares.TwinklyController",
        return_value=twinkly_control(GRID_2X2),
    ):
        device.activate()
        await settle(device)
    assert device.pixel_count == 4
    assert geometry_reports(parts.events) == [(device.id, None), (device.id, 2)]
    device.update_config({"name": "renamed"})
    assert device.pixel_count == 4
    await device.async_shutdown()


async def test_twinkly_with_a_layout_collision_stays_offline() -> None:
    device = twinkly_device()
    ctrl = twinkly_control([{"x": 1, "y": 1}, {"x": 1, "y": 1}, {"x": -1, "y": -1}])
    with patch("ledfx.devices.twinkly_squares.TwinklyController", return_value=ctrl):
        device.activate()
        await settle(device)
    assert not device.online
    ctrl.set_mode.assert_not_called()
    await device.async_shutdown()


async def test_twinkly_saves_a_detected_pixel_count_in_the_stored_entry() -> None:
    """The LED count Twinkly detects reaches the stored device entry, so it
    is saved, as well as the running config."""
    from ledfx.configuration.models import DeviceEntry
    from tests.test_utilities.fake_ledfx import fake_ledfx

    core = fake_ledfx()
    core.loop = asyncio.get_running_loop()
    core.thread_executor = None
    stored = {
        "name": "squares",
        "ip_address": "127.0.0.1",
        "panel_count": 1,
        "pixel_count": 64,
    }
    core.config.devices.append(
        DeviceEntry(id="squares", type="twinkly_squares", config=dict(stored))
    )
    device = TwinklySquaresDevice(
        context_of_core(core), TwinklySquaresDevice.Config.model_validate(stored)
    )
    device.__dict__["_id"] = "squares"
    ctrl = MagicMock()
    info = MagicMock()
    info.__getitem__.return_value = 128
    ctrl.get_device_info.return_value = info
    # A 16 x 8 grid of LEDs.
    ctrl.get_led_layout.return_value = {
        "coordinates": [
            {"x": column / 15 * 2 - 1, "y": row / 7 * 2 - 1}
            for row in range(8)
            for column in range(16)
        ]
    }
    core.config_store.request_save.reset_mock()
    with (
        patch("ledfx.devices.twinkly_squares.TwinklyController", return_value=ctrl),
    ):
        device.activate()
        await settle(device)
    assert device.pixel_count == 128
    entry = core.config_store.device_entry("squares")
    assert entry is not None
    assert entry.config["pixel_count"] == 128
    core.config_store.request_save.assert_called()
    await device.async_shutdown()


@pytest.mark.parametrize("status", [302, 401, 403, 500])
@pytest.mark.parametrize("replacement", ["config", "dns"])
async def test_nanoleaf_rejected_streaming_command_closes_its_sender(
    status: int, replacement: str
) -> None:
    capture = CaptureNanoleafSenders()
    dns = FakeDns()
    dns.answers["panel.local"] = IPv4Address("127.0.0.1")
    async with nanoleaf_panel(capture) as panel:
        require_moved_address(panel)
        device = nanoleaf_device(panel, [7], address="panel.local")
        with patch("ledfx.devices.context.look_up", dns.look_up):
            device.activate()
            await settle(device)
            original = capture.senders[0]
            panel.command_status = status
            if replacement == "config":
                device.update_config({"ip_address": MOVED_ADDRESS})
            else:
                dns.answers["panel.local"] = IPv4Address(MOVED_ADDRESS)
                await device.resolve_address()
            await settle(device)
        # Break-before-make: the old session closed for the new address,
        # and no sender is built for a refused command. Still wanted: it
        # retries.
        assert original.closed and len(capture.senders) == 1
        assert not device.online and device.is_active()
        assert device.destination == IPv4Address(MOVED_ADDRESS)
        await device.async_shutdown()
