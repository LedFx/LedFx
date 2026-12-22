"""Stored scenes that name an effect type LedFx no longer has, as after an
upgrade that dropped or renamed the effect."""

import asyncio
import json
from collections.abc import Iterator
from unittest.mock import MagicMock, patch

import pytest

from ledfx.api.scenes import ScenesEndpoint
from ledfx.api.scenes_id import SceneEndpoint
from ledfx.configuration.models import Playlist, Preset, Scene
from ledfx.configuration.plugin import PluginConfig
from ledfx.effects.audio import AudioInputSource
from ledfx.integrations.mqtt_hass import MQTT_HASS
from ledfx.playlists import PlaylistManager
from ledfx.scenes import SceneManager
from tests.test_utilities.virtuals_core import deliver_events, running_core

RED = {"color": "#ff0000"}


@pytest.fixture
def core(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    for ledfx in running_core(monkeypatch):
        ledfx.config.scenes = {
            "gone": Scene.model_validate(
                {
                    "name": "Gone",
                    "virtuals": {
                        "matrix": {"type": "nosuchtype", "config": {"speed": 1}},
                        "dj bird": {"type": "single_color", "config": RED},
                    },
                }
            ),
            "other": Scene.model_validate(
                {
                    "name": "Other",
                    "virtuals": {
                        "dj bird": {"type": "rainbow", "config": {"speed": 2}}
                    },
                }
            ),
        }
        # Presets of the type stay behind as well.
        ledfx.config.user_presets = {
            "nosuchtype": {"mine": Preset(name="Mine", config={"speed": 1})}
        }
        ledfx.scenes = SceneManager(ledfx)
        yield ledfx


def running_type(core: MagicMock, virtual_id: str) -> str | None:
    effect = core.virtuals.get(virtual_id).active_effect
    return None if effect is None else effect.type


async def test_every_scene_is_still_listed(core: MagicMock) -> None:
    response = await ScenesEndpoint(core).get()

    assert response.status == 200
    assert response.text is not None
    scenes = json.loads(response.text)["scenes"]
    assert list(scenes) == ["gone", "other"]
    # The entry is shown as stored: no preset, as none can start.
    assert scenes["gone"]["virtuals"]["matrix"]["type"] == "nosuchtype"
    assert scenes["gone"]["virtuals"]["matrix"]["config"] == {"speed": 1}
    assert "preset" not in scenes["gone"]["virtuals"]["matrix"]
    assert scenes["gone"]["active"] is False


async def test_the_scene_itself_can_be_read(core: MagicMock) -> None:
    response = await SceneEndpoint(core).get("gone")

    assert response.status == 200
    assert response.text is not None
    assert json.loads(response.text)["scene"]["id"] == "gone"


def test_starting_the_scene_starts_its_other_effects(
    core: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    assert core.scenes.activate("gone")

    assert running_type(core, "dj bird") == "single_color"
    assert running_type(core, "matrix") is None
    assert "Unknown effect type: nosuchtype" in caplog.text


async def test_a_playlist_plays_the_scene_and_goes_on(core: MagicMock) -> None:
    deliver_events(core)
    core.config.playlists = {
        "evening": Playlist.model_validate(
            {
                "id": "evening",
                "name": "Evening",
                "items": [{"scene_id": "gone"}, {"scene_id": "other"}],
                "default_duration_ms": 60_000,
            }
        )
    }
    playlists = PlaylistManager(core)

    assert await playlists.start("evening")
    await asyncio.sleep(0)
    assert running_type(core, "dj bird") == "single_color"

    assert await playlists.next()
    await asyncio.sleep(0)
    assert core.scenes.last_activated().name == "Other"
    await playlists.stop()


async def test_home_assistant_still_gets_every_scene(core: MagicMock) -> None:
    deliver_events(core)
    config = MQTT_HASS.config_model().model_validate({"name": "HA", "topic": "ha"})
    assert isinstance(config, PluginConfig)
    client = MagicMock()
    with patch.object(AudioInputSource, "input_devices", return_value={}):
        MQTT_HASS(core, config, False, None)._handle_connect(client)

    (selector,) = [
        json.loads(call.args[1])
        for call in client.publish.call_args_list
        if call.args[0] == "ha/select/ledfxsceneselect/config"
    ]
    assert selector["options"] == ["Gone", "Other"]
