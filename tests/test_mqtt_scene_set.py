"""What the plain MQTT integration publishes when it connects, and its scene set: that
activates through the SceneManager, not its own copy of the logic."""

import json
import logging
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.models import Scene
from ledfx.errors import SafeMode
from ledfx.integrations.mqtt import MQTT
from ledfx.scenes import SceneManager
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.mqtt_message import mqtt_message


def test_mqtt_scene_set_routes_through_scenes_activate(
    caplog: pytest.LogCaptureFixture,
) -> None:
    ledfx = fake_ledfx()
    ledfx.config.scenes["plain"] = Scene.model_validate({"name": "Plain"})
    ledfx.scenes = MagicMock()
    integration = object.__new__(MQTT)
    integration._active = False
    integration._ledfx = ledfx
    integration._config = SimpleNamespace(topic="led")

    integration._handle_message(MagicMock(), mqtt_message("led/SCENE", b"plain"))
    ledfx.scenes.activate.assert_called_once_with("plain")

    ledfx.scenes.activate.side_effect = SafeMode("read-only")
    with caplog.at_level(logging.DEBUG):
        integration._handle_message(MagicMock(), mqtt_message("led/SCENE", b"plain"))
    scene_logs = [r for r in caplog.records if "not activated" in r.getMessage()]
    assert [r.levelno for r in scene_logs] == [logging.DEBUG]


def test_mqtt_scene_set_with_a_name_instead_of_an_id_only_warns(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledfx = fake_ledfx({"scenes": {"plain": {"name": "Plain"}}})
    ledfx.scenes = SceneManager(ledfx)
    activate = MagicMock()
    monkeypatch.setattr(ledfx.scenes, "activate", activate)
    integration = object.__new__(MQTT)
    integration._active = False
    integration._ledfx = ledfx
    integration._config = SimpleNamespace(topic="led")

    integration._handle_message(MagicMock(), mqtt_message("led/SCENE", b"Plain"))

    activate.assert_not_called()
    (warning,) = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert 'Scene "Plain" does not exist' in warning.getMessage()


def test_scenes_and_virtuals_are_published_as_json() -> None:
    config: dict[str, object] = {
        "scenes": {"plain": {"name": "It's plain"}},
        "virtuals": [{"id": "strip", "config": {"name": "Strip"}, "active": False}],
    }
    ledfx = fake_ledfx(config)
    client = MagicMock()

    MQTT(ledfx, MQTT.Config(topic="led"), False, None)._handle_connect(client)

    published = dict(call.args for call in client.publish.call_args_list)
    assert published["led/STAT"] == "online"
    scenes = json.loads(published["led/SCENES"])
    assert scenes["plain"]["name"] == "It's plain"
    (virtual,) = json.loads(published["led/DEVICES"])
    assert (virtual["id"], virtual["active"]) == ("strip", False)
