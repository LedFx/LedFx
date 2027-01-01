"""A core for what a button or a fader outside LedFx can do."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import Playlist, Scene
from ledfx.playlists import PlaylistManager
from ledfx.scenes import SceneManager
from ledfx.venues import VenueManager
from tests.test_utilities.virtuals_core import (
    PLAIN_IDS,
    CoreIds,
    add_venue,
    running_core,
)

PAD_SET = "ven_stage00000"


def controlled_core(
    monkeypatch: pytest.MonkeyPatch, ids: CoreIds = PLAIN_IDS
) -> Iterator[MagicMock]:
    """Fixture body: running_core with the real managers, the scenes "red" and "blue", a
    playlist "show" of them, and a set of four pads on the light "dj bird"."""
    bird = VirtualId(ids.bird)
    for core in running_core(monkeypatch, ids):
        for name, color in (("red", "#ff0000"), ("blue", "#0000ff")):
            effect = {"type": "single_color", "config": {"color": color}}
            core.config.scenes[name] = Scene.model_validate(
                {"name": name, "virtuals": {bird: effect}}
            )
        items = [{"scene_id": name, "duration_ms": 60_000} for name in ("red", "blue")]
        core.config.playlists["show"] = Playlist.model_validate(
            {"id": "show", "name": "Show", "items": items}
        )
        add_venue(core, PAD_SET, "Stage", 2, 2)
        core.scenes = SceneManager(core)
        core.playlists = PlaylistManager(core)
        core.venues = VenueManager(core)
        core.venues.add_virtual(PAD_SET, bird)
        yield core
