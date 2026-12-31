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
from tests.test_utilities.logged import logged
from tests.test_utilities.mqtt_message import mqtt_message


def test_mqtt_scene_set_routes_through_scenes_activate(
    caplog: pytest.LogCaptureFixture,
) -> None:
    ledfx = fake_ledfx()
    ledfx.config.scenes["plain"] = Scene.model_validate({"name": "Plain"})
    ledfx.scenes = MagicMock()
    ledfx.scenes.id_of_typed.return_value = "plain"
    integration = object.__new__(MQTT)
    integration._active = False
    integration._ledfx = ledfx
    integration._config = SimpleNamespace(topic="led")

    integration._handle_message(MagicMock(), mqtt_message("led/SCENE", b"plain"))
    ledfx.scenes.activate.assert_called_once_with("plain")

    ledfx.scenes.activate.side_effect = SafeMode("read-only")
    with caplog.at_level(logging.DEBUG):
        integration._handle_message(MagicMock(), mqtt_message("led/SCENE", b"plain"))
    assert len(logged(caplog, "ledfx.integrations.mqtt", logging.DEBUG)) == 1
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


@pytest.mark.parametrize(
    ("sent", "started"),
    [
        ("scn-1", "scn-1"),
        ("Movie Night", "scn-1"),
        (" movie night", "scn-1"),
        ("Kitchen", "scn-2"),  # an old config can hold both spellings
        ("kitchen", "scn-3"),
        ("Party", "Party"),  # an id, before the scene with this name
    ],
)
def test_a_scene_starts_by_its_id_or_its_name(
    sent: str, started: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    integration, activate = listening_with_scenes(monkeypatch)
    integration._handle_message(MagicMock(), mqtt_message("led/SCENE", sent.encode()))
    activate.assert_called_once_with(started)


def test_a_scene_that_is_no_text_starts_nothing(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    integration, activate = listening_with_scenes(monkeypatch)
    integration._handle_message(MagicMock(), mqtt_message("led/SCENE", b"\xff\xfe"))
    activate.assert_not_called()
    (warning,) = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert "led/SCENE" in warning.getMessage()


@pytest.mark.parametrize("sent", ["Films", "", " "])
def test_an_unknown_scene_only_warns(
    sent: str, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    integration, activate = listening_with_scenes(monkeypatch)
    integration._handle_message(MagicMock(), mqtt_message("led/SCENE", sent.encode()))

    activate.assert_not_called()
    (warning,) = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert sent in warning.getMessage()


def test_the_warning_quotes_only_the_start_of_a_long_scene_name(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    integration, _activate = listening_with_scenes(monkeypatch)
    integration._handle_message(MagicMock(), mqtt_message("led/SCENE", b"x" * 100_000))
    (warning,) = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert "x" * 200 in warning.getMessage()
    assert "x" * 201 not in warning.getMessage()


def listening_with_scenes(monkeypatch: pytest.MonkeyPatch) -> tuple[MQTT, MagicMock]:
    """An integration on the topic led, and its core's scenes.activate."""
    scenes = {
        "scn-1": {"name": "Movie Night"},
        "scn-2": {"name": "Kitchen"},
        "scn-3": {"name": "kitchen"},
        "scn-4": {"name": "Party"},
        "Party": {"name": "Dinner"},
        "scn-5": {"name": ""},
    }
    ledfx = fake_ledfx({"scenes": scenes})
    ledfx.scenes = SceneManager(ledfx)
    activate = MagicMock()
    monkeypatch.setattr(ledfx.scenes, "activate", activate)
    return MQTT(ledfx, MQTT.Config(topic="led"), False, None), activate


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
