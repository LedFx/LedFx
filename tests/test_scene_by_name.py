"""v1 finds a scene by its name too, as LedFx did up to 2.2.1."""

from collections.abc import Mapping
from unittest.mock import MagicMock

import pytest

from ledfx.api.scenes import ScenesEndpoint
from ledfx.api.scenes_id import SceneEndpoint
from ledfx.integrations.mqtt import MQTT
from ledfx.integrations.mqtt_hass import MQTT_HASS
from ledfx.playlists import PlaylistManager
from ledfx.preset_manager import PresetManager
from ledfx.scenes import SceneManager
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.mqtt_message import mqtt_message
from tests.test_utilities.v1_requests import call_v1

MOVIE = "scn_m0v1e00000"
PARTY_BANG = "scn_party00001"
PARTY = "scn_party00002"
NIGHT = "scn_n1ght00000"
CALM = "scn_ca1m000000"
SCENES = {
    MOVIE: {"name": "Movie Night"},
    PARTY_BANG: {"name": "Party!"},
    PARTY: {"name": "Party"},
    NIGHT: {"name": "夜"},
    CALM: {"name": "Calm"},
}


@pytest.fixture
def ledfx() -> MagicMock:
    core = fake_ledfx({"scenes": SCENES})
    core.scenes = SceneManager(core)
    core.playlists = PlaylistManager(core)
    core.presets = PresetManager(core)
    return core


async def scenes(ledfx: MagicMock, method: str, body: Mapping[str, object]) -> str:
    _, reply = await call_v1(ScenesEndpoint(ledfx), method, body)
    return reason_of(reply)


async def scene(ledfx: MagicMock, method: str, scene_id: str) -> str:
    _, reply = await call_v1(SceneEndpoint(ledfx), method, {}, scene_id=scene_id)
    return reason_of(reply)


def reason_of(reply: dict[str, dict[str, str]]) -> str:
    """The id of the scene that a success is about, else the reason."""
    if "scene" in reply:
        return reply["scene"]["id"]
    return reply["payload"]["reason"] if "payload" in reply else str(reply["status"])


# The name, 2.2.1's id of it, and other spellings of that.
@pytest.mark.parametrize("sent", [MOVIE, "Movie Night", "movie-night", "MOVIE_NIGHT"])
async def test_a_scene_is_shown_and_started_by_name(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch, sent: str
) -> None:
    for action in ("activate", "deactivate", "activate_in"):
        monkeypatch.setattr(ledfx.scenes, action, MagicMock(return_value=True))

    assert await scene(ledfx, "GET", sent) == MOVIE
    put = {"id": sent, "action": "activate"}
    assert await scenes(ledfx, "PUT", put) == "Activated Movie Night"
    ledfx.scenes.activate.assert_called_once_with(MOVIE)
    put = {"id": sent, "action": "deactivate"}
    assert await scenes(ledfx, "PUT", put) == "Deactivated Movie Night"
    ledfx.scenes.deactivate.assert_called_once_with(MOVIE)
    put = {"id": sent, "action": "activate_in", "ms": 5}
    assert await scenes(ledfx, "PUT", put) == "Scene Movie Night will activate in 5s"
    ledfx.scenes.activate_in.assert_called_once_with(MOVIE, 5)
    put = {"id": sent, "action": "rename", "name": "Film"}
    assert await scenes(ledfx, "PUT", put) == "Renamed Movie Night to Film"
    assert ledfx.config.scenes[MOVIE].name == "Film"


@pytest.mark.parametrize("sent", ["Movie Night", "movie-night", "Party", ""])
async def test_a_name_deletes_and_overwrites_nothing(
    ledfx: MagicMock, sent: str
) -> None:
    """The name could be another scene's by now, and that one would be lost."""
    ledfx.config.scenes[CALM].name = ""  # as an old config can have it
    before = ledfx.config.model_dump()
    assert await scenes(ledfx, "DELETE", {"id": sent}) == f"Scene {sent} does not exist"
    assert await scene(ledfx, "DELETE", sent) == "Scene not found"
    if sent:  # without an id, the request makes a new scene
        refused = await scenes(ledfx, "POST", {"id": sent, "virtuals": {}})
        assert refused.startswith(f"Scene with id '{sent}' does not exist.")
    assert ledfx.config.model_dump() == before


async def test_an_id_comes_before_a_name(ledfx: MagicMock) -> None:
    ledfx.config.scenes[CALM].name = MOVIE
    assert await scene(ledfx, "GET", MOVIE) == MOVIE
    assert ledfx.scenes.id_of_typed(MOVIE) == MOVIE


async def test_a_spelling_that_fits_two_scenes_names_both(ledfx: MagicMock) -> None:
    assert await scene(ledfx, "GET", "Party") == PARTY
    refused = (
        f'"party" fits more than one scene: Party! ({PARTY_BANG}), Party ({PARTY})'
    )
    assert await scene(ledfx, "GET", "party") == refused
    body = {"id": "party", "action": "activate"}
    assert await scenes(ledfx, "PUT", body) == refused


async def test_two_old_scenes_with_one_name_are_both_named(ledfx: MagicMock) -> None:
    ledfx.config.scenes[CALM].name = "Party"
    refused = f'"Party" fits more than one scene: Party ({PARTY}), Party ({CALM})'
    assert await scene(ledfx, "GET", "Party") == refused


# 2.2.1 took all but the blank ones for "default".
@pytest.mark.parametrize("sent", ["朝", "default", "!", "", " "])
async def test_a_name_without_latin_letters_or_a_blank_one_is_not_guessed(
    ledfx: MagicMock, sent: str
) -> None:
    ledfx.config.scenes[CALM].name = ""  # as an old config can have it
    body = {"id": sent, "action": "activate"}
    assert await scenes(ledfx, "PUT", body) == f"Scene {sent} does not exist"
    assert await scene(ledfx, "GET", "夜") == NIGHT


async def test_the_id_of_2_2_1_fits_a_name_with_a_dotted_capital_i(
    ledfx: MagicMock,
) -> None:
    """In lower case it is an "i" and a dot, but 2.2.1 took the letter out first."""
    ledfx.config.scenes[CALM].name = "İstanbul"
    assert await scene(ledfx, "GET", "stanbul") == CALM
    assert await scene(ledfx, "GET", " İSTANBUL!") == CALM


@pytest.mark.parametrize("sent", ["Movie—Night", "Movie\u00a0Night", "🎬 movie night"])
async def test_what_is_no_letter_stands_between_words(
    ledfx: MagicMock, sent: str
) -> None:
    """So it did in 2.2.1's ids."""
    assert await scene(ledfx, "GET", sent) == MOVIE
    ledfx.config.scenes[MOVIE].name = sent
    assert await scene(ledfx, "GET", "movie-night") == MOVIE


async def test_a_name_that_is_spelled_otherwise_in_another_scene(
    ledfx: MagicMock,
) -> None:
    """2.2.1's id for "Party!" was "party"."""
    ledfx.config.scenes[PARTY].name = "Kitchen"
    for sent in ("party", "Party", "PARTY!"):
        assert await scene(ledfx, "GET", sent) == PARTY_BANG


async def test_other_letters_are_compared_too(ledfx: MagicMock) -> None:
    ledfx.config.scenes[NIGHT].name = "夜 1"
    assert await scene(ledfx, "GET", "朝 1") == "Scene 朝 1 does not exist"
    assert await scene(ledfx, "GET", "夜-1") == NIGHT
    ledfx.config.scenes[CALM].name = "Été"
    assert await scene(ledfx, "GET", "ÉTÉ") == CALM
    assert await scene(ledfx, "GET", "t") == CALM  # its id in 2.2.1


def mqtt(ledfx: MagicMock) -> MQTT:
    integration = object.__new__(MQTT)
    integration._active = False
    integration._ledfx = ledfx
    integration._config = MQTT.Config(name="MQTT", topic="led")
    return integration


@pytest.mark.parametrize(
    ("sent", "started"), [("movie-night", MOVIE), ("Party", PARTY), ("PARTY", None)]
)
def test_mqtt_starts_what_a_request_would(
    ledfx: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    sent: str,
    started: str | None,
) -> None:
    activate = MagicMock()
    monkeypatch.setattr(ledfx.scenes, "activate", activate)
    mqtt(ledfx)._handle_message(MagicMock(), mqtt_message("led/SCENE", sent.encode()))
    if started is None:
        activate.assert_not_called()
        assert (
            f'"{sent}" fits more than one scene: Party! ({PARTY_BANG})' in caplog.text
        )
    else:
        activate.assert_called_once_with(started)


@pytest.mark.parametrize(
    ("sent", "meant"),
    [
        ("Movie Night", MOVIE),
        ("movie-night", MOVIE),
        (MOVIE, MOVIE),
        ("p.arty", "p.arty"),
    ],
)
def test_home_assistants_selector_takes_another_spelling(
    ledfx: MagicMock, sent: str, meant: str
) -> None:
    """2.2.1 offered the ids, so automations send them."""
    assert home_assistant(ledfx)._chosen_scene_id(sent, sent) == meant


def test_home_assistants_selector_starts_neither_of_two(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    activate = MagicMock()
    monkeypatch.setattr(ledfx.scenes, "activate", activate)
    message = mqtt_message("ha/select/ledfxsceneselect/set", b"PARTY")
    home_assistant(ledfx)._handle_message(MagicMock(), message)
    activate.assert_not_called()
    assert '"PARTY" fits more than one scene' in caplog.text


def home_assistant(ledfx: MagicMock) -> MQTT_HASS:
    integration = object.__new__(MQTT_HASS)
    integration._active = False
    integration._ledfx = ledfx
    integration._config = MQTT_HASS.Config(name="HA", topic="ha")
    return integration
