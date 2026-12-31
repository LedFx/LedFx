import json
import re
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp import web
from aiohttp.test_utils import make_mocked_request

from ledfx.api.config import ConfigEndpoint
from ledfx.api.integration_spotify import QLCEndpoint as SpotifyEndpoint
from ledfx.api.integrations import IntegrationsEndpoint
from ledfx.api.scenes import ScenesEndpoint
from ledfx.configuration.migrations import CURRENT_SCHEMA_VERSION
from ledfx.configuration.models import LedFxConfig
from ledfx.integrations import IntegrationManager
from ledfx.integrations.spotify import Spotify
from ledfx.scenes import SceneManager
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.song_moments import stored_triggers
from tests.test_utilities.v1_requests import call_v1, v1_reason


def _request(method: str, body: object) -> MagicMock:
    request = MagicMock(spec=web.Request, method=method)
    request.json = AsyncMock(return_value=body)
    return request


def _endpoint(
    config: dict[str, object] | None = None,
) -> tuple[ConfigEndpoint, MagicMock]:
    ledfx = fake_ledfx(config)
    ledfx.hosts = ["10.0.0.2"]
    return ConfigEndpoint(ledfx), ledfx


async def test_put_unknown_key_is_rejected_with_legacy_snackbar() -> None:
    # invalid_request keeps its legacy 200 + "failed" shape so the snackbar shows it
    endpoint, ledfx = _endpoint()
    response = await endpoint.put(_request("PUT", {"bogus": 1}))
    body = json.loads(response.text or "")
    assert response.status == 200
    assert body["status"] == "failed" and "bogus" in body["payload"]["reason"]
    ledfx.config_store.request_save.assert_not_called()


async def test_put_sets_the_tempo_method() -> None:
    endpoint, ledfx = _endpoint()
    ledfx.audio_service.apply_audio_config = MagicMock()
    response = await endpoint.put(
        _request("PUT", {"audio": {"tempo_method": "beatnn"}})
    )
    assert json.loads(response.text or "")["status"] == "success"
    assert ledfx.config.audio.tempo_method == "beatnn"
    # the audio service gets it, and builds its tracker with it
    applied = ledfx.audio_service.apply_audio_config.call_args.args[0]
    assert applied.tempo_method == "beatnn"


async def test_put_readonly_key_is_rejected() -> None:
    endpoint, _ = _endpoint()
    response = await endpoint.put(_request("PUT", {"instance_id": "x"}))
    body = json.loads(response.text or "")
    assert response.status == 200
    assert body["status"] == "failed" and "instance_id" in body["payload"]["reason"]


# Core keys PUT /api/config rejects: everything outside PERMITTED_KEYS["core"],
# except the sections it merges (audio, melbanks, wled_preferences) and
# user_presets, which it replaces whole.
@pytest.mark.parametrize(
    "key",
    [
        "devices",
        "virtuals",
        "scenes",
        "playlists",
        "integrations",
        "user_colors",
        "user_gradients",
        "sendspin_servers",
        "now_playing",
        "image_cache",
        "debug_asyncio",
        "instance_id",
        "migration_report",
    ],
)
async def test_put_non_permitted_core_key_is_rejected(key: str) -> None:
    endpoint, ledfx = _endpoint()
    response = await endpoint.put(_request("PUT", {key: None}))
    body = json.loads(response.text or "")
    assert response.status == 200
    assert body["status"] == "failed" and key in body["payload"]["reason"]
    ledfx.config_store.request_save.assert_not_called()


async def test_put_invalid_value_returns_structured_errors_and_changes_nothing() -> (
    None
):
    endpoint, ledfx = _endpoint()
    response = await endpoint.put(
        _request("PUT", {"global_brightness": 5, "scan_on_startup": True})
    )
    body = json.loads(response.text or "")
    assert response.status == 400
    assert body["errors"][0]["loc"] == ["global_brightness"]
    assert ledfx.config.scan_on_startup is False  # nothing applied


@pytest.mark.parametrize("setting", ["port", "port_s"])
@pytest.mark.parametrize("port", [-1, 65_536, 84_430])
async def test_put_refuses_a_port_that_does_not_exist(setting: str, port: int) -> None:
    endpoint, ledfx = _endpoint()
    before = ledfx.config.model_copy(deep=True)

    response = await endpoint.put(_request("PUT", {setting: port}))

    body = json.loads(response.text or "")
    assert response.status == 200
    assert body["status"] == "failed"
    # Whole words: "port" is in "port_s" too.
    assert {setting, str(port)} <= set(re.findall(r"[\w-]+", body["payload"]["reason"]))
    assert ledfx.config == before
    ledfx.loop.call_soon_threadsafe.assert_not_called()


async def test_put_restarts_only_when_a_restart_field_changed() -> None:
    endpoint, ledfx = _endpoint({"port": 8888})
    await endpoint.put(_request("PUT", {"port": 8888, "global_brightness": 0.5}))
    ledfx.loop.call_soon_threadsafe.assert_not_called()
    await endpoint.put(_request("PUT", {"port": 9999}))
    ledfx.loop.call_soon_threadsafe.assert_called_once()


async def test_get_includes_runtime_keys() -> None:
    endpoint, _ = _endpoint()
    request = make_mocked_request("GET", "/api/config")
    body = json.loads((await endpoint.get(request)).text or "")
    assert body["hosts"] == ["10.0.0.2"] and body["configuration_version"] == "2.3.6"
    assert "ledfx_presets" in body


async def test_get_shows_a_key_with_half_an_emoji() -> None:
    audio = {"later": {"\ud83d": "\ud83d"}}
    endpoint, _ = _endpoint({"audio": audio})
    request = make_mocked_request("GET", "/api/config")
    body = json.loads((await endpoint.get(request)).text or "")
    assert body["audio"]["later"] == audio["later"]


async def test_post_import_is_lenient_and_replaces() -> None:
    endpoint, ledfx = _endpoint()
    ledfx.config_store.replace = AsyncMock()
    response = await endpoint.post(
        _request(
            "POST",
            {
                "configuration_version": "2.3.6",
                "port": 1,
                "visualisation_fps": 999,
                "flush_on_deactivate": True,
            },
        )
    )
    assert response.status == 200
    (imported,), _ = ledfx.config_store.replace.call_args
    assert (
        imported.port == 1 and imported.visualisation_fps == 30
    )  # bad value defaulted
    ledfx.config_store.quarantine.assert_called()


async def test_post_import_migrates_an_e131_multicast_device(
    tmp_path: Path,
) -> None:
    endpoint, ledfx = _endpoint()
    ledfx.config_store.config_dir = str(tmp_path)
    ledfx.config_store.replace = AsyncMock()
    device = {
        "id": "strip",
        "type": "e131",
        "config": {"name": "Strip", "ip_address": "multicast", "pixel_count": 3},
    }
    response = await endpoint.post(
        _request("POST", {"schema_version": 2, "devices": [device]})
    )
    assert response.status == 200
    (imported,), _ = ledfx.config_store.replace.call_args
    (stored,) = imported.devices
    assert stored.config["transmission"] == "multicast"
    assert "ip_address" not in stored.config


async def test_v1_neither_shows_nor_takes_let_go() -> None:
    endpoint, ledfx = _endpoint({"silence_scene": {"let_go": True}})

    shown = (await _full_export(endpoint))["silence_scene"]
    status, answer = await call_v1(
        endpoint, "PUT", {"silence_scene": {"let_go": False}}
    )

    assert shown == {"enabled": False, "scene_id": None, "timeout_seconds": 5.0}
    assert (status, answer["status"]) == (200, "failed")
    assert answer["payload"]["type"] == "error"
    assert "let_go" in v1_reason(answer)
    assert ledfx.config.silence_scene.let_go


async def test_v1s_event_of_a_change_leaves_let_go_out() -> None:
    _, ledfx = _endpoint()

    ledfx.settings.update({"silence_scene": {"let_go": True, "enabled": True}})

    (event,) = [call.args[0] for call in ledfx.events.fire_event.call_args_list]
    assert event.config == {"silence_scene": {"enabled": True}}


async def test_v1_neither_shows_nor_takes_beat_hold_s() -> None:
    endpoint, ledfx = _endpoint({"audio": {"beat_hold_s": 4}})
    ledfx.audio_service.apply_audio_config = MagicMock()

    shown = (await _full_export(endpoint))["audio"]
    for name in ("beat_hold_s", "no_such_setting"):
        status, answer = await call_v1(endpoint, "PUT", {"audio": {name: 3}})
        assert (status, answer["status"]) == (200, "failed")
        assert answer["payload"]["type"] == "error"
        assert name in v1_reason(answer)

    assert isinstance(shown, dict) and "beat_advance_ms" in shown
    assert "beat_hold_s" not in shown
    assert ledfx.config.audio.beat_hold_s == 4

    ledfx.settings.update({"audio": {"beat_hold_s": 3, "min_volume": 0.3}})
    (event,) = [call.args[0] for call in ledfx.events.fire_event.call_args_list]
    assert event.config == {"audio": {"min_volume": 0.3}}


async def _full_export(endpoint: ConfigEndpoint) -> dict[str, object]:
    """The whole config, as the frontend's export button saves it."""
    request = make_mocked_request("GET", "/api/config")
    return json.loads((await endpoint.get(request)).text or "")


async def test_full_export_names_its_schema_version() -> None:
    endpoint, _ = _endpoint()
    assert (await _full_export(endpoint))["schema_version"] == CURRENT_SCHEMA_VERSION


async def test_schema_version_can_be_asked_for_by_key() -> None:
    endpoint, _ = _endpoint()
    request = _request("GET", "schema_version")
    request.can_read_body = True
    body = json.loads((await endpoint.get(request)).text or "")
    assert body == {"schema_version": CURRENT_SCHEMA_VERSION}


async def test_an_older_release_refuses_an_export_of_this_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    endpoint, ledfx = _endpoint()
    exported = await _full_export(endpoint)
    ledfx.config_store.replace = AsyncMock()
    monkeypatch.setattr(
        "ledfx.settings.CURRENT_SCHEMA_VERSION", CURRENT_SCHEMA_VERSION - 1
    )

    response = await endpoint.post(_request("POST", exported))

    body = json.loads(response.text or "")
    assert response.status == 200
    assert body["status"] == "failed"
    ledfx.config_store.replace.assert_not_called()


async def test_an_export_of_this_release_imports_into_it() -> None:
    endpoint, ledfx = _endpoint({"port": 1234})
    exported = await _full_export(endpoint)
    ledfx.config_store.replace = AsyncMock()

    response = await endpoint.post(_request("POST", exported))

    assert json.loads(response.text or "")["status"] == "success"
    (imported,), _ = ledfx.config_store.replace.call_args
    assert imported.port == 1234
    ledfx.config_store.quarantine.assert_not_called()


async def test_post_import_rejects_a_newer_schema_version() -> None:
    endpoint, ledfx = _endpoint()
    ledfx.config_store.replace = AsyncMock()
    future = {"schema_version": CURRENT_SCHEMA_VERSION + 1, "port": 1, "new": 1}
    response = await endpoint.post(_request("POST", future))
    body = json.loads(response.text or "")
    assert response.status == 200
    assert body["status"] == "failed"
    ledfx.config_store.replace.assert_not_called()
    ledfx.config_store.backup.assert_not_called()


async def test_put_rolls_back_every_field_when_a_runtime_update_fails() -> None:
    endpoint, ledfx = _endpoint()
    before = ledfx.config.model_copy(deep=True)
    ledfx.events.fire_event.side_effect = RuntimeError("listener failed")
    response = await endpoint.put(
        _request(
            "PUT",
            {
                "global_brightness": 0.5,
                "melbanks": {"max_frequencies": [500, 2000, 8000]},
            },
        )
    )
    assert response.status == 500
    assert ledfx.config == before
    ledfx.config_store.request_save.assert_not_called()


@pytest.mark.parametrize(
    ("patch", "loc", "kind"),
    [
        (
            {"melbank_collection": [{"id": "m", "config": {}}]},
            ["melbank_collection"],
            "value_error",
        ),
        (
            {"melbanks": {"max_frequencies": [500]}},
            ["max_frequencies"],
            "too_short",
        ),
        (
            {"melbanks": {"max_frequencies": [20, 2000, 15000]}},
            ["max_frequencies", 0],
            "greater_than_equal",
        ),
        ({"melbanks": {"samples": 0}}, ["samples"], "greater_than_equal"),
        (
            {
                "melbank_collection": [
                    {"id": "m", "config": {}},
                    {"id": "n", "config": {}},
                    {"id": "o", "config": {"min_frequency": 500, "max_frequency": 400}},
                ]
            },
            ["melbank_collection", 2, "config", "max_frequency"],
            "value_error",
        ),
    ],
)
async def test_put_refuses_melbank_settings_that_would_stop_the_audio(
    patch: dict[str, object], loc: list[str | int], kind: str
) -> None:
    endpoint, ledfx = _endpoint()
    before = ledfx.config.model_copy(deep=True)

    response = await endpoint.put(_request("PUT", {"global_brightness": 0.5, **patch}))

    error = json.loads(response.text or "")["errors"][0]
    assert response.status == 400
    assert (error["loc"], error["type"]) == (loc, kind)
    assert ledfx.config == before
    ledfx.config_store.request_save.assert_not_called()


async def test_an_import_takes_the_defaults_for_such_melbank_settings() -> None:
    endpoint, ledfx = _endpoint()
    raw = {
        "melbanks": {"max_frequencies": [500]},
        "global_brightness": 0.5,
        "flush_on_deactivate": True,
    }

    response = await endpoint.post(_request("POST", raw))

    assert response.status == 200
    imported = ledfx.config_store.replace.call_args.args[0]
    assert imported.melbanks == LedFxConfig().melbanks
    assert imported.global_brightness == 0.5


async def test_scene_rename_reports_the_old_name() -> None:
    ledfx = fake_ledfx({"scenes": {"s1": {"name": "Old"}}})
    ledfx.scenes = SceneManager(ledfx)
    body = {"id": "s1", "action": "rename", "name": "New"}
    response = await ScenesEndpoint(ledfx).put(_request("PUT", body))
    reason = json.loads(response.text or "")["payload"]["reason"]
    assert "Old" in reason and "New" in reason
    assert ledfx.config.scenes["s1"].name == "New"


async def test_post_import_rejects_a_non_object_body() -> None:
    endpoint, ledfx = _endpoint()
    ledfx.config_store.replace = AsyncMock()
    for body in ([1, 2], "config", None):
        response = await endpoint.post(_request("POST", body))
        payload = json.loads(response.text or "")
        assert response.status == 200 and payload["status"] == "failed"
    ledfx.config_store.replace.assert_not_called()


def _spotify_endpoint() -> tuple[SpotifyEndpoint, Spotify, MagicMock]:
    ledfx = fake_ledfx(
        {
            "scenes": {"s1": {"name": "S1"}},
            "integrations": [{"id": "sp", "type": "spotify", "data": {}}],
        }
    )
    ledfx.integrations = IntegrationManager(ledfx)
    ledfx.integrations.create_from_config(ledfx.config.integrations)
    spotify = ledfx.integrations.get("sp")
    assert isinstance(spotify, Spotify)
    return SpotifyEndpoint(ledfx), spotify, ledfx


async def test_spotify_trigger_add_and_delete_persist() -> None:
    endpoint, spotify, ledfx = _spotify_endpoint()
    trigger = {
        "scene_id": "s1",
        "song_id": "abc",
        "song_name": "Song",
        "song_position": 1000,
    }
    await endpoint.post("sp", _request("POST", trigger))
    assert stored_triggers(ledfx) == {"s1": {"abc-1000": ["abc", "Song", 1000]}}
    assert spotify.get_triggers() == {
        "s1": {"name": "S1", "abc-1000": ["abc", "Song", 1000]}
    }
    ledfx.config_store.request_save.assert_called()
    ledfx.config_store.request_save.reset_mock()
    await endpoint.delete("sp", _request("DELETE", {"trigger_id": "abc-1000"}))
    assert stored_triggers(ledfx) == {"s1": {}}
    ledfx.config_store.request_save.assert_called()


async def test_integration_update_keeps_stored_data() -> None:
    ledfx = fake_ledfx(
        {"integrations": [{"id": "sp", "type": "spotify", "data": {"s1": {}}}]}
    )
    ledfx.integrations = IntegrationManager(ledfx)
    ledfx.integrations.create_from_config(ledfx.config.integrations)
    body = {"id": "sp", "type": "spotify", "config": {"name": "Renamed"}}
    await IntegrationsEndpoint(ledfx).post(_request("POST", body))
    rebuilt = ledfx.integrations.get("sp")
    assert rebuilt is not None and rebuilt.stored_data == {"s1": {}}
    assert ledfx.config.integrations[0].config["name"] == "Renamed"


async def test_invalid_integration_update_keeps_the_running_integration() -> None:
    ledfx = fake_ledfx({"integrations": [{"id": "sp", "type": "spotify"}]})
    ledfx.integrations.get_class.return_value = Spotify
    body = {"id": "sp", "type": "spotify", "config": {"name": ["not", "a", "name"]}}
    response = await IntegrationsEndpoint(ledfx).post(_request("POST", body))
    assert response.status == 400
    assert json.loads(response.text or "")["status"] == "failed"
    ledfx.integrations.destroy.assert_not_called()
    ledfx.integrations.create.assert_not_called()


@pytest.mark.parametrize("config", ["abc", 5, [["name", "x"]]])
async def test_non_object_integration_config_is_a_validation_error(
    config: object,
) -> None:
    ledfx = fake_ledfx()
    ledfx.integrations.get_class.return_value = Spotify
    body = {"type": "spotify", "config": config}
    response = await IntegrationsEndpoint(ledfx).post(_request("POST", body))
    assert response.status == 400
    ledfx.integrations.create.assert_not_called()


async def test_new_integration_stores_raw_data_not_display_data(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ledfx = fake_ledfx({"scenes": {"s1": {"name": "S1"}}})
    config = Spotify.config_model().model_validate({"name": "Spotify"})
    spotify = Spotify(ledfx, config, False, None)
    vars(spotify).update(_id="sp", _type="spotify")  # set by the registry
    spotify.add_trigger("s1", "abc", "Song", 1000)
    ledfx.integrations = IntegrationManager(ledfx)
    # The new integration has a trigger, so what it shows adds the scene names.
    monkeypatch.setattr(ledfx.integrations, "create", MagicMock(return_value=spotify))
    body = {"type": "spotify", "config": {"name": "Spotify"}}
    await IntegrationsEndpoint(ledfx).post(_request("POST", body))
    assert ledfx.config.integrations[0].data == {"s1": {}}
    assert stored_triggers(ledfx) == {"s1": {"abc-1000": ["abc", "Song", 1000]}}
