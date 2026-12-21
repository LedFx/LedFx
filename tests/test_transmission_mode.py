"""transmission_mode can be changed without a restart."""

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import numpy as np

from ledfx.api.config import ConfigEndpoint
from ledfx.configuration.models import RESTART_FIELDS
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
