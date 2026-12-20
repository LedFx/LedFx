"""NanoleafDevice talks to the panel's HTTP API through one aiohttp
session with keep-alive, on the event loop: setup, the switch to
streaming and TCP frames reuse one connection, which closes when the
output stops."""

import asyncio
from unittest.mock import patch

import numpy as np
import pytest

from ledfx.devices.nanoleaf import NanoleafDevice
from tests.test_utilities.device_context import device_context
from tests.test_utilities.device_output import settle
from tests.test_utilities.fake_nanoleaf import (
    TOKEN,
    CaptureNanoleafSenders,
    FakeNanoleaf,
    running_nanoleaf,
)

PANELS = {
    "layout": {
        "positionData": [
            {"x": 0, "y": 0, "panelId": 7},
            {"x": 1, "y": 0, "panelId": 9},
        ]
    }
}


def nanoleaf(panel: FakeNanoleaf, **settings: object) -> NanoleafDevice:
    config = NanoleafDevice.Config.model_validate(
        {"name": "panels", "ip_address": "127.0.0.1", "port": panel.port, **settings}
    )
    return NanoleafDevice(device_context(), config)


async def wait_until_closed(panel: FakeNanoleaf) -> None:
    async with asyncio.timeout(2):
        while panel.open_connections():
            await asyncio.sleep(0.01)


async def test_setup_and_tcp_frames_share_one_connection() -> None:
    async with running_nanoleaf({"model": "NL29", "panelLayout": PANELS}) as panel:
        device = nanoleaf(panel, sync_mode="TCP")
        await device.async_initialize()
        await settle(device)
        device.flush(np.array([[1, 2, 3], [4, 5, 6]]))
        await panel.wait_for_frames(1)
        device.flush(np.array([[7, 8, 9], [10, 11, 12]]))
        await panel.wait_for_frames(2)
        assert [request.method for request in panel.requests] == [
            "POST",
            "GET",
            "PUT",
            "PUT",
        ]
        assert len(panel.connections) == 1
        await device.async_shutdown()
        await wait_until_closed(panel)


async def test_the_connection_closes_when_the_output_stops() -> None:
    async with running_nanoleaf({"model": "NL29"}) as panel:
        device = nanoleaf(
            panel,
            auth_token="token",
            sync_mode="TCP",
            pixel_layout=[{"panelId": 7}],
            pixel_count=1,
        )
        device.activate()
        await settle(device)
        device.flush(np.array([[1, 2, 3]]))
        await panel.wait_for_frames(1)
        assert panel.open_connections() == 1
        device.deactivate()
        await settle(device)
        await wait_until_closed(panel)
        await device.async_shutdown()


async def test_the_streaming_command_goes_through_the_session() -> None:
    async with running_nanoleaf({"model": "NL29", "panelLayout": PANELS}) as panel:
        device = nanoleaf(panel, sync_mode="UDP")
        await device.async_initialize()
        await settle(device)
        assert panel.commands == ["v2"]
        assert len(panel.connections) == 1
        await device.async_shutdown()
        await wait_until_closed(panel)


@pytest.mark.parametrize(
    ("model", "named_port", "streams_to"),
    [
        # A v1 panel (Light Panels) names its stream port in its reply.
        ("NL22", 60300, 60300),
        # A v2 panel names none: the configured udp_port.
        ("NL29", 60300, 60222),
        # Nor does a v1 reply without the port.
        ("NL22", None, 60222),
    ],
)
async def test_udp_streams_to_the_port_the_panel_names(
    model: str, named_port: int | None, streams_to: int
) -> None:
    capture = CaptureNanoleafSenders()
    async with running_nanoleaf({"model": model, "panelLayout": PANELS}) as panel:
        panel.stream_port = named_port
        device = nanoleaf(panel, auth_token=TOKEN, sync_mode="UDP")
        with patch("ledfx.devices.nanoleaf.NanoleafSender", side_effect=capture.sender):
            await device.async_initialize()
            await settle(device)
            assert device.online
            await device.async_shutdown()
    assert capture.ports == [streams_to]
    assert device.config.udp_port == 60222
