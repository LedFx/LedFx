"""Finding the attached Launchpad: the config it is added with, and the device
LedFx already has for it. The route's tests and v1's goldens cover the rest."""

import threading

import pytest

from ledfx import launchpad_discovery
from ledfx.errors import Unavailable
from ledfx.launchpad_discovery import FoundLaunchpad, find_launchpad
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.device_core import core_with_devices
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_midi import midi_ports


async def test_a_found_launchpad_can_be_added_and_is_then_known(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    midi_ports(monkeypatch, ["Launchpad Mk2"])
    async with core_with_devices(monkeypatch) as core:
        before: list[FoundLaunchpad] = []
        await find_launchpad(core, before)
        (launchpad,) = before
        core.devices.create(
            id="pad",
            type=launchpad.type,
            config=launchpad.config,
            context=context_of_core(core),
        )
        after: list[FoundLaunchpad] = []
        await find_launchpad(core, after)
    assert launchpad.device_id is None
    assert [device.device_id for device in after] == ["pad"]


async def test_a_midi_system_that_hangs_is_given_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_over = threading.Event()

    def hang() -> None:
        test_over.wait(30)

    monkeypatch.setattr(launchpad_discovery, "attached_launchpad", hang)
    monkeypatch.setattr(launchpad_discovery, "MIDI_TIMEOUT_S", 0.05)
    try:
        with pytest.raises(Unavailable, match="The MIDI system"):
            await find_launchpad(fake_ledfx(), [])
    finally:
        test_over.set()
