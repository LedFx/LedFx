"""v1 goldens for the integrations.

Recorded before the integration handlers moved onto the
IntegrationManager; every later change must keep these bytes, except
where a commit re-records a golden on purpose and says so. Regenerate
with:

    LEDFX_UPDATE_GOLDENS=1 uv run pytest tests/v1_golden -q

Only the Spotify integration is switched on: it only looks
for a Soloist on this computer.
"""

import asyncio
from collections.abc import AsyncIterator
from unittest.mock import MagicMock

import pytest

from ledfx.api import RestEndpoint
from ledfx.api.config import ConfigEndpoint
from ledfx.api.integration_qlc import QLCEndpoint
from ledfx.api.integration_spotify import QLCEndpoint as SpotifyEndpoint
from ledfx.api.integrations import IntegrationsEndpoint
from ledfx.effects.rainbow import RainbowEffect as Rainbow
from ledfx.integrations import IntegrationManager
from ledfx.scenes import SceneManager
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.song_moments import with_song_moments
from tests.v1_golden.harness import (
    Raw,
    Step,
    build_app,
    check,
    golden_names,
    replay,
    updating,
)

ENDPOINTS: tuple[type[RestEndpoint], ...] = (
    IntegrationsEndpoint,
    QLCEndpoint,
    SpotifyEndpoint,
    ConfigEndpoint,
)

INTEGRATIONS = "/api/integrations"
QLC = "/api/integrations/qlc/qlc"
SPOTIFY = "/api/integrations/spotify/spotify"
STORED: Step = ("GET", "/api/config", None)
LISTED: Step = ("GET", INTEGRATIONS, None)

CONFIG: dict[str, object] = {
    "scenes": {
        "party": {"name": "Party", "virtuals": {}},
        "chill": {"name": "Chill", "virtuals": {}},
    },
    "integrations": [
        {
            "id": "spotify",
            "type": "spotify",
            "active": False,
            "config": {"name": "Spotify", "description": "Songs"},
            "data": {"party": {"song1-0": ["song1", "Song One", 0]}},
        },
        {
            "id": "qlc",
            "type": "qlc",
            "active": False,
            "config": {"name": "QLC+", "ip_address": "127.0.0.1", "port": 9999},
            "data": [["effect_set", {"effect_type": "rainbow"}, True, {"1": 255}]],
        },
    ],
}

RAINBOW_SET = {"event_type": "effect_set", "event_filter": {"effect_name": "Rainbow"}}
PARTY_SET = {"event_type": "scene_activated", "event_filter": {"scene_id": "party"}}

MQTT = {"name": "Broker", "topic": "ledfx", "username": "me", "password": "secret"}
MQTT_HASS = {"name": "Home", "username": "me", "password": "secret"}


def trigger(scene_id: str, song_name: str = "Song Two") -> dict[str, object]:
    return {
        "scene_id": scene_id,
        "song_id": "song2",
        "song_name": song_name,
        "song_position": 1000,
    }


SCENARIOS: dict[str, list[Step]] = {
    # PUT switches an integration on or off.
    "toggle": [
        ("PUT", INTEGRATIONS, {"id": "spotify"}),
        LISTED,
        STORED,
        ("PUT", INTEGRATIONS, {"id": "spotify"}),
        LISTED,
        STORED,
        ("PUT", INTEGRATIONS, {"id": "ghost"}),
        ("PUT", INTEGRATIONS, {}),
        ("PUT", INTEGRATIONS, {"id": 5}),
        ("PUT", INTEGRATIONS, Raw("{not json")),
    ],
    # POST without an id creates an integration, switched off.
    "create": [
        ("POST", INTEGRATIONS, {"type": "spotify", "config": {"name": "My Spotify"}}),
        ("POST", INTEGRATIONS, {"type": "spotify", "config": {"name": "My Spotify"}}),
        ("POST", INTEGRATIONS, {"type": "spotify", "config": {}}),
        (
            "POST",
            INTEGRATIONS,
            {"type": "qlc", "config": {"name": "Desk", "port": "1234"}},
        ),
        ("POST", INTEGRATIONS, {"type": "spotify"}),
        ("POST", INTEGRATIONS, {"config": {}}),
        ("POST", INTEGRATIONS, {"type": "nosuchtype", "config": {}}),
        ("POST", INTEGRATIONS, {"type": "qlc", "config": {"port": "x"}}),
        ("POST", INTEGRATIONS, {"id": 5, "type": "spotify", "config": {}}),
        ("POST", INTEGRATIONS, Raw("{not json")),
        LISTED,
        STORED,
    ],
    # POST with an id replaces that integration's config, keeping its data.
    "update": [
        (
            "POST",
            INTEGRATIONS,
            {"id": "qlc", "type": "qlc", "config": {"name": "Desk", "port": 1234}},
        ),
        LISTED,
        STORED,
        ("POST", INTEGRATIONS, {"id": "qlc", "type": "spotify", "config": {}}),
        ("POST", INTEGRATIONS, {"id": "ghost", "type": "spotify", "config": {}}),
        ("POST", INTEGRATIONS, {"id": "", "type": "spotify", "config": {}}),
        # A running integration is restarted with its new config.
        ("PUT", INTEGRATIONS, {"id": "spotify"}),
        (
            "POST",
            INTEGRATIONS,
            {"id": "spotify", "type": "spotify", "config": {"name": "Renamed"}},
        ),
        LISTED,
        STORED,
    ],
    "delete": [
        ("DELETE", INTEGRATIONS, {"id": "qlc"}),
        ("DELETE", INTEGRATIONS, {"id": "qlc"}),
        ("DELETE", INTEGRATIONS, {}),
        ("DELETE", INTEGRATIONS, Raw("{not json")),
        LISTED,
        STORED,
    ],
    # QLC+ event listeners: switched off and on (PUT), added (POST), deleted.
    "qlc": [
        ("PUT", QLC, RAINBOW_SET),
        STORED,
        ("PUT", QLC, PARTY_SET),
        ("PUT", QLC, {"event_type": "effect_set"}),
        ("PUT", QLC, {"event_type": "effect_set", "event_filter": "Rainbow"}),
        ("POST", QLC, {**PARTY_SET, "qlc_payload": {"2": 0}}),
        ("POST", QLC, PARTY_SET),
        ("POST", QLC, {**PARTY_SET, "event_filter": [], "qlc_payload": {}}),
        STORED,
        ("DELETE", QLC, RAINBOW_SET),
        ("DELETE", QLC, RAINBOW_SET),
        ("DELETE", QLC, {"event_type": "effect_set"}),
        ("DELETE", QLC, {"event_type": "effect_set", "event_filter": 5}),
        ("PUT", "/api/integrations/qlc/spotify", RAINBOW_SET),
        ("POST", "/api/integrations/qlc/ghost", RAINBOW_SET),
        ("PUT", QLC, Raw("{not json")),
        STORED,
    ],
    # Spotify song triggers: added (POST), moved (PUT) and deleted.
    "spotify": [
        ("GET", SPOTIFY, None),
        ("POST", SPOTIFY, trigger("chill")),
        ("POST", SPOTIFY, trigger("party")),
        ("POST", SPOTIFY, {"scene_id": "party"}),
        ("POST", SPOTIFY, trigger("nosuchscene")),
        ("PUT", SPOTIFY, trigger("party", "Song 2")),
        ("PUT", SPOTIFY, {**trigger("party"), "song_position": 5}),
        ("DELETE", SPOTIFY, {"trigger_id": "song1-0"}),
        ("DELETE", SPOTIFY, {}),
        ("POST", "/api/integrations/spotify/qlc", trigger("party")),
        ("POST", SPOTIFY, Raw("{not json")),
        ("GET", SPOTIFY, None),
        STORED,
    ],
    # The same moment of a song again: a new name (POST), then moved to the
    # scene it has. One that is unknown is deleted without complaint.
    "spotify_again": [
        ("POST", SPOTIFY, trigger("party")),
        ("POST", SPOTIFY, {**trigger("party"), "song_id": "song1", "song_position": 0}),
        STORED,
        ("PUT", SPOTIFY, {**trigger("party"), "song_id": "song1", "song_position": 0}),
        STORED,
        ("DELETE", SPOTIFY, {"trigger_id": "nosuchtrigger"}),
        ("POST", SPOTIFY, {**trigger("chill"), "song_position": 1.5}),
        ("PUT", SPOTIFY, {**trigger("party"), "song_position": "1.5"}),
        STORED,
    ],
    "read": [
        ("POST", INTEGRATIONS, {"type": "mqtt", "config": MQTT}),
        ("POST", INTEGRATIONS, {"type": "mqtt_hass", "config": MQTT_HASS}),
        LISTED,
        ("GET", INTEGRATIONS, {"info": "status"}),
        ("GET", INTEGRATIONS, {"info": "nosuchinfo"}),
        ("GET", INTEGRATIONS, {}),
        ("GET", INTEGRATIONS, ["status"]),
        ("GET", INTEGRATIONS, Raw("{not json")),
        ("GET", QLC, None),
        ("GET", "/api/integrations/qlc/spotify", None),
        ("GET", "/api/integrations/qlc/ghost", None),
        ("GET", "/api/integrations/spotify/qlc", None),
        ("GET", "/api/integrations/spotify/ghost", None),
    ],
}


@pytest.fixture
async def ledfx(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    """A fake core with the real SceneManager and IntegrationManager on the
    running loop, holding a Spotify and a QLC+ integration, both switched off."""
    core = fake_ledfx(with_song_moments(CONFIG))
    core.loop = asyncio.get_running_loop()
    core.scenes = SceneManager(core)
    core.integrations = IntegrationManager(core)
    core.integrations.create_from_config(core.config.integrations)
    # QLC+'s page offers the name of every effect.
    core.effects.classes.return_value = {"rainbow": Rainbow}
    # GET /api/config dumps every key in set order: keep only the integrations.
    monkeypatch.setattr("ledfx.api.config.CONFIG_KEYS", frozenset({"integrations"}))
    yield core
    await core.integrations.close_all_connections()


@pytest.mark.parametrize("name", sorted(SCENARIOS))
async def test_v1_integrations_family_is_unchanged(name: str, ledfx: MagicMock) -> None:
    records = await replay(build_app(ledfx, ENDPOINTS), SCENARIOS[name])
    check("integrations", name, records)


def test_every_golden_has_a_scenario() -> None:
    if not updating():
        assert golden_names("integrations") == set(SCENARIOS)
