"""An audio effect subscribes through the audio service (#2200).

The service returns the source once the effect's callback is subscribed,
so a frame can reach the callback before activate has stored the source.
"""

from collections.abc import Callable, Iterator
from unittest.mock import MagicMock, patch

import pytest

from ledfx.configuration.fields import VirtualIdStr
from ledfx.configuration.plugin import PluginConfig
from tests.test_utilities.virtuals_core import running_core

BIRD = VirtualIdStr("dj bird")  # all of the strip (seed_standard)


def a_frame_arrives(callback: Callable[[], None]) -> None:
    """Stands in for AudioAnalysisSource.subscribe when the audio thread
    delivers a frame before subscribe returns."""
    callback()


@pytest.fixture
def core(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


def test_a_frame_during_subscribe_waits_for_the_source(core: MagicMock) -> None:
    source = core.audio_service.source  # running_core gave it a stand-in
    assert source is not None

    with patch.object(source, "subscribe", side_effect=a_frame_arrives):
        core.virtuals.set_effect(BIRD, "energy", PluginConfig.model_validate({}))

    effect = core.virtuals.get_or_raise(BIRD).active_effect
    assert effect is not None and effect.type == "energy"
    assert effect.audio is source
