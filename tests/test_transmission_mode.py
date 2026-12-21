"""transmission_mode: changeable without a restart, and the binary_rgb frame."""

import json
import struct
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest

from ledfx.api.config import ConfigEndpoint
from ledfx.api.websocket import binary_vis_frame
from ledfx.configuration.models import RESTART_FIELDS, LedFxConfig
from ledfx.events import Event, Events, VisualisationUpdateEvent
from ledfx.preview import PreviewSampler
from tests.test_utilities.fake_ledfx import fake_ledfx, give_real_store
from tests.test_utilities.fake_loop import FakeLoop


def test_changing_it_needs_no_restart():
    assert "transmission_mode" not in RESTART_FIELDS


async def test_a_running_preview_switches_at_its_next_frame(tmp_path: Path) -> None:
    core = fake_ledfx()
    store = give_real_store(core, tmp_path)
    loop = core.loop = FakeLoop()
    core.events = Events(core)
    sampler = PreviewSampler(core)
    received: list[VisualisationUpdateEvent] = []
    core.events.add_listener(received.append, Event.VISUALISATION_UPDATE)

    def show_a_frame() -> None:
        sampler.submit(False, "strip", np.full((2, 3), 7), 1)
        loop.run_ready()
        loop.advance(1)

    show_a_frame()
    request = MagicMock()
    request.json = AsyncMock(return_value={"transmission_mode": "uncompressed"})
    response = await ConfigEndpoint(core).put(request)
    show_a_frame()

    assert response.text is not None
    assert json.loads(response.text)["payload"]["reason"] == "Configuration Updated"
    assert [event.pixels for event in received] == ["BwcHBwcH", [[7, 7]] * 3]
    core.stop.assert_not_called()
    assert store.save_now()
    saved = json.loads((tmp_path / "config.json").read_text())
    assert saved["transmission_mode"] == "uncompressed"


def test_compressed_stays_the_default():
    assert LedFxConfig().transmission_mode == "compressed"


def test_binary_rgb_is_accepted():
    assert LedFxConfig(transmission_mode="binary_rgb").transmission_mode == "binary_rgb"


def test_binary_frame_layout():
    pixels = bytes(range(12))
    frame = binary_vis_frame(
        {"id": 7, "pixels": pixels, "shape": (2, 2), "is_device": True}
    )
    assert struct.unpack("<BBBBIHH", frame[:12]) == (0x4C, 1, 1, 3, 7, 2, 2)
    assert frame[12:] == pixels


def test_oversized_dimension_raises_struct_error():
    with pytest.raises(struct.error):
        binary_vis_frame({"id": 1, "pixels": b"\0" * 3, "shape": (1, 70000)})


def test_a_frame_leaves_out_the_pixels_after_its_last_full_row():
    """7 pixels in 4 rows have the shape (4, 1)."""
    frame = binary_vis_frame({"id": 7, "pixels": bytes(range(21)), "shape": (4, 1)})
    assert struct.unpack("<BBBBIHH", frame[:12]) == (0x4C, 1, 0, 3, 7, 4, 1)
    assert frame[12:] == bytes(range(12))


def test_a_shape_without_pixels_raises_struct_error():
    with pytest.raises(struct.error):
        binary_vis_frame({"id": 1, "pixels": b"\0" * 9, "shape": (4, 0)})
