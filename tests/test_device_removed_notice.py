"""A deleted device is told of as removed, and says nothing after that."""

import asyncio
from collections.abc import AsyncIterator
from unittest.mock import MagicMock

import pytest

from ledfx.api.v2.resource_notices import event_types_about, notices_of
from ledfx.configuration.fields import DeviceIdStr
from ledfx.events import Event, Resource
from tests.test_utilities.device_core import core_on_a_fake_network

STRIP = DeviceIdStr("strip")


@pytest.fixture
async def ledfx(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    """The device strip, in use."""
    dummy = {"type": "dummy", "config": {"name": "Strip", "pixel_count": 50}}
    config: dict[str, object] = {
        "devices": [{"id": STRIP, **dummy}],
        "virtuals": [
            {
                "id": STRIP,
                "is_device": STRIP,
                "config": {"name": "Strip"},
                "segments": [[STRIP, 0, 49, False]],
            }
        ],
    }
    async with core_on_a_fake_network(monkeypatch, config) as core:
        yield core


async def test_a_state_told_too_late_does_not_follow_the_removal(
    ledfx: MagicMock,
) -> None:
    told: list[str] = []

    def listen(event: Event) -> None:
        told.extend(
            notice.change
            for notice in notices_of(event)
            if notice.resource is Resource.DEVICE and notice.id == STRIP
        )

    for event_type in event_types_about([Resource.DEVICE]):
        ledfx.events.add_listener(listen, event_type)
    # An output's thread tells the loop that the light went offline, and the
    # loop is just deleting it.
    ledfx.devices.get(STRIP)._supervisor.report_unreachable("no route to host")
    ledfx.virtuals.remove_device(STRIP)
    await asyncio.sleep(0.1)
    assert told[-1] == "removed"
