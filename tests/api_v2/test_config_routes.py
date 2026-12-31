"""/api/v2/config over the real Settings manager and a real store on disk."""

import logging
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from aiohttp.client import ClientResponse

from ledfx import audio_devices
from ledfx.api.v2.models.config import ConfigUpdate
from ledfx.audio_inputs import input_id
from ledfx.configuration.fields import _ENUM_SOURCES, EnumSource, LiveIds
from ledfx.configuration.migrations import CURRENT_SCHEMA_VERSION
from ledfx.configuration.models import AudioConfig, LedFxConfig
from ledfx.configuration.permitted_keys import PERMITTED_KEYS
from ledfx.configuration.store import ConfigStore
from ledfx.effects.audio import AudioAnalysisSource
from tests.api_v2.conftest import ServeCore
from tests.api_v2.virtuals_client import Client, core_of, expect_problem
from tests.test_utilities.fake_ledfx import (
    fake_ledfx,
    give_audio_source,
    give_real_store,
)
from tests.test_utilities.virtuals_core import enter_safe_mode

CONFIG = "/api/v2/config"
SECTIONS = {"audio", "melbanks", "silence_scene"}
# v2 chooses the audio input by its id, where v1 takes its index.
AUDIO_SETTINGS = {*PERMITTED_KEYS["audio"], "audio_device_id"} - {"audio_device"}
# Nothing in v2 heeds them. scan_on_startup does nothing in v1 either.
ONLY_V1_HEEDS = {
    "transmission_mode": "uncompressed",
    "visualisation_fps": 20,
    "visualisation_maxlen": 50,
    "ui_brightness_boost": 0.5,
    "lifx_discovery_timeout": 20,
    "scan_on_startup": True,
}
# Whether LedFx reads the players of this computer is a setting of /now-playing.
CORE_SETTINGS = (
    set(PERMITTED_KEYS["core"]) - set(ONLY_V1_HEEDS) - {"now_playing_enabled"}
)
MIC, MONITOR = "ALSA: mic", "ALSA: monitor"


@pytest.fixture
def v2_ledfx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    def input_devices() -> dict[int, str]:
        return {0: MIC, 5: MONITOR}

    monkeypatch.setattr(audio_devices, "input_devices", input_devices)
    core = fake_ledfx()
    give_real_store(core, tmp_path)
    return core


def stored(client: Client) -> LedFxConfig:
    """The config in config.json, as a restart would read it."""
    return ConfigStore.load(core_of(client).config_store.config_dir).data


async def test_get_answers_ledfx_own_settings(v2_client: Client) -> None:
    resp = await v2_client.get(CONFIG)

    assert resp.status == 200
    body = await resp.json()
    assert set(body) == CORE_SETTINGS | SECTIONS
    assert body["port"] == 8888
    assert body["audio"]["audio_device_id"] is None
    assert set(body["audio"]) == {
        *AUDIO_SETTINGS,
        "audio_device_name",
        "sample_rate",
        "mic_rate",
        "fft_size",
    }


async def test_get_answers_only_the_settings_asked_for(v2_client: Client) -> None:
    one = await v2_client.get(CONFIG, params={"key": "audio"})
    two = await v2_client.get(f"{CONFIG}?key=melbanks&key=port")

    assert set(await one.json()) == {"audio"}
    assert set(await two.json()) == {"melbanks", "port"}


@pytest.mark.parametrize(
    "key",
    ["devices", "integrations", "wled_preferences", "now_playing_enabled", "x"],
)
async def test_get_refuses_a_key_that_is_no_setting(
    v2_client: Client, key: str
) -> None:
    resp = await v2_client.get(CONFIG, params={"key": key})

    body = await expect_problem(resp, 422, "validation")
    assert body["errors"][0]["loc"] == ["query", "key", 0]


async def test_patch_changes_only_what_it_sends(v2_client: Client) -> None:
    core_of(v2_client).settings.update({"audio": {"delay_ms": 20}})

    resp = await v2_client.patch(
        CONFIG,
        json={
            "global_brightness": 0.5,
            "audio": {"min_volume": 0.4},
            "melbanks": {"max_frequencies": [500, 4000, 9000]},
        },
    )

    assert resp.status == 200
    body = await resp.json()
    assert body["restart_required"] is False
    assert body["config"]["global_brightness"] == 0.5
    assert body["config"]["audio"]["delay_ms"] == 20
    assert body["config"]["audio"]["min_volume"] == 0.4
    assert body["config"]["melbanks"]["max_frequencies"] == [500, 4000, 9000]
    assert body["config"]["melbanks"]["samples"] == 24
    assert stored(v2_client).audio.min_volume == 0.4


QUIET = {"type": "scene", "scene_id": "quiet"}


@pytest.fixture
def scenes(monkeypatch: pytest.MonkeyPatch) -> None:
    """The only scene is "quiet"."""
    source = EnumSource(options=list, validate=LiveIds("scene", lambda: ["quiet"]))
    monkeypatch.setitem(_ENUM_SOURCES, "scenes", source)


async def in_silence(client: Client) -> dict[str, object]:
    """What GET /config shows of silence_scene."""
    response = await client.get(CONFIG, params={"key": "silence_scene"})
    assert response.status == 200, await response.text()
    shown: dict[str, object] = (await response.json())["silence_scene"]
    return shown


async def change_silence(client: Client, changes: object) -> ClientResponse:
    return await client.patch(CONFIG, json={"silence_scene": changes})


@pytest.mark.parametrize("action", [QUIET, {"type": "dark"}, {"type": "let_go"}])
@pytest.mark.parametrize("before", [QUIET, {"type": "dark"}, {"type": "let_go"}])
@pytest.mark.usefixtures("scenes")
async def test_an_action_for_silence_replaces_the_one_before(
    v2_client: Client, before: dict[str, str], action: dict[str, str]
) -> None:
    await change_silence(v2_client, {"enabled": True, "action": before})

    response = await change_silence(v2_client, {"action": action})

    assert response.status == 200, await response.text()
    expected = {"enabled": True, "timeout_s": 5.0, "action": action}
    assert (await response.json())["config"]["silence_scene"] == expected
    assert await in_silence(v2_client) == expected
    assert stored(v2_client).silence_scene.action == action["type"]


@pytest.mark.parametrize("action", [QUIET, {"type": "let_go"}])
@pytest.mark.usefixtures("scenes")
async def test_switching_silence_off_keeps_the_action(
    v2_client: Client, action: dict[str, str]
) -> None:
    await change_silence(v2_client, {"enabled": True, "action": action})

    await change_silence(v2_client, {"enabled": False, "timeout_s": 9.0})

    shown = await in_silence(v2_client)
    assert shown == {"enabled": False, "timeout_s": 9.0, "action": action}


@pytest.mark.parametrize(
    ("changes", "loc"),
    [
        ({"action": {"type": "scene"}}, ["action", "scene_id"]),
        (
            {"action": {"type": "scene", "scene_id": "ghost"}},
            ["action", "scene_id"],
        ),
        (
            {"action": {"type": "scene", "scene_id": ""}},
            ["action", "scene_id"],
        ),
        (
            {"action": {"type": "dark", "scene_id": "quiet"}},
            ["action", "scene_id"],
        ),
        ({"action": {"type": "other"}}, ["action"]),
        ({"action": None}, ["action"]),
        ({"scene_id": "quiet"}, ["scene_id"]),
        ({"let_go": True}, ["let_go"]),
        ({"timeout_seconds": 9.0}, ["timeout_seconds"]),
    ],
)
@pytest.mark.usefixtures("scenes")
async def test_a_wrong_action_for_silence_changes_nothing(
    v2_client: Client, changes: dict[str, object], loc: list[str]
) -> None:
    await change_silence(v2_client, {"action": QUIET})
    before = await in_silence(v2_client)

    response = await change_silence(v2_client, changes)

    body = await expect_problem(response, 422, "validation")
    assert body["errors"][0]["loc"] == ["body", "silence_scene", *loc]
    assert await in_silence(v2_client) == before


@pytest.mark.usefixtures("scenes")
async def test_a_silence_scene_that_is_gone_stays_as_it_is(v2_client: Client) -> None:
    """As it was stored: only a new choice must name a scene."""
    core_of(v2_client).settings.update({"silence_scene": {"scene_id": "ghost"}})
    ghost = {"type": "scene", "scene_id": "ghost"}

    response = await change_silence(v2_client, {"timeout_s": 9.0})

    assert response.status == 200, await response.text()
    assert stored(v2_client).silence_scene.timeout_seconds == 9.0
    assert (await in_silence(v2_client))["action"] == ghost


@pytest.mark.parametrize(
    ("flat", "action"),
    [
        ({"enabled": True, "scene_id": "quiet"}, QUIET),
        ({"enabled": True, "scene_id": None}, {"type": "dark"}),
        ({"enabled": True, "scene_id": ""}, {"type": "dark"}),
        ({}, {"type": "dark"}),
    ],
)
async def test_v2_shows_a_silence_scene_stored_before_the_actions(
    v2_client: Client, flat: dict[str, object], action: dict[str, str]
) -> None:
    imported = {
        "schema_version": CURRENT_SCHEMA_VERSION,
        "silence_scene": {**flat, "timeout_seconds": 7.0},
    }
    await core_of(v2_client).settings.import_config(
        imported, take_access_settings=False
    )

    assert await in_silence(v2_client) == {
        "enabled": flat.get("enabled", False),
        "timeout_s": 7.0,
        "action": action,
    }


async def test_v1_changes_the_action_only_with_a_scene(v2_client: Client) -> None:
    """v1 shows "let go" as no scene, so sending that back changes nothing."""
    update = core_of(v2_client).settings.update
    await change_silence(v2_client, {"enabled": True, "action": {"type": "let_go"}})

    update({"silence_scene": {"scene_id": None, "timeout_seconds": 9}})
    assert (await in_silence(v2_client))["action"] == {"type": "let_go"}

    update({"silence_scene": {"scene_id": "quiet"}})
    assert (await in_silence(v2_client))["action"] == QUIET

    update({"silence_scene": {"scene_id": None}})
    assert (await in_silence(v2_client))["action"] == {"type": "dark"}


async def test_patch_says_when_a_restart_is_needed_and_does_not_restart(
    v2_client: Client,
) -> None:
    async def patch(changes: dict[str, object]) -> bool:
        resp = await v2_client.patch(CONFIG, json=changes)
        assert resp.status == 200, await resp.text()
        return (await resp.json())["restart_required"]

    assert await patch({"port": 8888}) is False  # as it was
    assert await patch({"port": 9999}) is True
    assert await patch({"global_brightness": 0.5}) is True  # still
    assert await patch({"port": 7777}) is True
    assert await patch({"port": 8888}) is False  # what LedFx runs with
    core_of(v2_client).loop.call_soon_threadsafe.assert_not_called()


async def test_new_melbank_settings_bring_the_stored_melbanks_into_use(
    v2_client: Client,
) -> None:
    """They rebuild the melbanks, from the stored melbank_collection."""
    give_audio_source(core_of(v2_client), MagicMock(spec=AudioAnalysisSource))

    async def patch(changes: dict[str, object]) -> bool:
        resp = await v2_client.patch(CONFIG, json=changes)
        assert resp.status == 200, await resp.text()
        return (await resp.json())["restart_required"]

    config = {"min_frequency": 20, "max_frequency": 15000}
    three = [{"id": name, "config": config} for name in ("bass", "mids", "highs")]
    assert await patch({"melbank_collection": three}) is True
    assert await patch({"port": 9999, "melbanks": {"samples": 30}}) is True  # the port
    assert await patch({"port": 8888}) is False
    assert await patch({"melbank_collection": []}) is True  # the three still run
    assert (
        await patch({"melbank_collection": three[::-1], "melbanks": {"samples": 24}})
        is False
    )


@pytest.mark.parametrize(
    ("changes", "loc"),
    [
        ({"port": "9999"}, ["port"]),
        ({"port": 0}, ["port"]),
        ({"port_s": 65536}, ["port_s"]),
        ({"global_brightness": 2}, ["global_brightness"]),
        ({"instance_id": "x"}, ["instance_id"]),
        ({"devices": []}, ["devices"]),
        ({"user_presets": {}}, ["user_presets"]),
        ({"wled_preferences": {}}, ["wled_preferences"]),
        ({"audio": None}, ["audio"]),
        ({"audio": {"sample_rate": 30}}, ["audio", "sample_rate"]),
        ({"audio": {"min_volume": "0.4"}}, ["audio", "min_volume"]),
        ({"audio": {"tempo_method": "x" * 65}}, ["audio", "tempo_method"]),
        ({"audio": {"tempo_method": "nonsense"}}, ["audio", "tempo_method"]),
        # No input has it. LedFx would run on the default one instead.
        (
            {"audio": {"audio_device_id": input_id("ALSA: gone")}},
            ["audio", "audio_device_id"],
        ),
        ({"audio": {"audio_device_id": ""}}, ["audio", "audio_device_id"]),
        ({"audio": {"audio_device_id": 5}}, ["audio", "audio_device_id"]),
        ({"audio": {"audio_device": 5}}, ["audio", "audio_device"]),
        (
            {"melbanks": {"max_frequencies": [500.5, 4000, 9000]}},
            ["melbanks", "max_frequencies", 0],
        ),
        (
            {"melbanks": {"max_frequencies": [20, 4000, 9000]}},
            ["melbanks", "max_frequencies", 0],
        ),
        # LedFx can't start its audio with these.
        (
            {"melbanks": {"max_frequencies": [500, 9000]}},
            ["melbanks", "max_frequencies"],
        ),
        ({"melbanks": {"samples": 0}}, ["melbanks", "samples"]),
        ({"melbank_collection": [{"id": "m", "config": {}}]}, ["melbank_collection"]),
        (
            {
                "melbank_collection": [
                    {"id": "bass", "config": {"max_frequency": 350}},
                    {
                        "id": "mids",
                        "config": {"min_frequency": 99, "max_frequency": 99},
                    },
                    {"id": "highs", "config": {}},
                ]
            },
            ["melbank_collection", 1, "config", "max_frequency"],
        ),
        ({"allowed_hosts": [5]}, ["allowed_hosts", 0]),
        ({"startup_scene_id": 5}, ["startup_scene_id"]),
        (
            {"melbank_collection": [{"id": "m", "config": {"bogus": 1}}]},
            ["melbank_collection", 0, "config", "bogus"],
        ),
    ],
)
async def test_patch_refuses_a_bad_change_whole(
    v2_client: Client, changes: dict[str, object], loc: list[str | int]
) -> None:
    before = core_of(v2_client).config.model_dump()

    resp = await v2_client.patch(CONFIG, json={"create_segments": True, **changes})

    body = await expect_problem(resp, 422, "validation")
    assert [error["loc"] for error in body["errors"]] == [["body", *loc]]
    assert core_of(v2_client).config.model_dump() == before


@pytest.mark.parametrize("name", ONLY_V1_HEEDS)
async def test_what_only_v1_heeds_is_v1s_alone(v2_client: Client, name: str) -> None:
    value = ONLY_V1_HEEDS[name]
    core_of(v2_client).settings.update({name: value})  # as v1 does

    read = await v2_client.get(f"{CONFIG}?key={name}")
    changed = await v2_client.patch(CONFIG, json={name: value})
    other = await v2_client.patch(CONFIG, json={"global_brightness": 0.5})

    await expect_problem(read, 422, "validation")
    [error] = (await expect_problem(changed, 422, "validation"))["errors"]
    assert error["loc"] == ["body", name]
    assert name not in (await other.json())["config"]
    assert getattr(stored(v2_client), name) == value


async def test_a_tempo_method_that_aubio_does_not_know(v2_client: Client) -> None:
    """A stored one stays, and is in no way of another change. Sent, it is refused
    with the ones to choose from."""
    core_of(v2_client).settings.update({"audio": {"tempo_method": "gone"}})

    other = await v2_client.patch(CONFIG, json={"audio": {"delay_ms": 20}})
    again = await v2_client.patch(CONFIG, json={"audio": {"tempo_method": "gone"}})
    # aubio takes the names of its onset methods too.
    known = await v2_client.patch(CONFIG, json={"audio": {"tempo_method": "hfc"}})

    assert other.status == 200, await other.text()
    assert (await other.json())["config"]["audio"]["tempo_method"] == "gone"
    [error] = (await expect_problem(again, 422, "validation"))["errors"]
    assert error["type"] == "tempo_method_unknown"
    assert "beatnn" in str(error["params"]["methods"])
    assert known.status == 200, await known.text()
    assert stored(v2_client).audio.tempo_method == "hfc"


async def test_patch_chooses_an_audio_input(v2_client: Client) -> None:
    chosen = await v2_client.patch(
        CONFIG, json={"audio": {"audio_device_id": input_id(MONITOR), "delay_ms": 20}}
    )

    shown = (await chosen.json())["config"]["audio"]
    assert shown["audio_device_id"] == input_id(MONITOR)
    assert (shown["audio_device_name"], shown["delay_ms"]) == (MONITOR, 20)
    audio = core_of(v2_client).config.audio  # as when v1 chooses it
    assert (audio.audio_device, audio.audio_device_id) == (5, input_id(MONITOR))

    default = await v2_client.patch(CONFIG, json={"audio": {"audio_device_id": None}})

    shown = (await default.json())["config"]["audio"]
    assert (shown["audio_device_id"], shown["audio_device_name"]) == (None, "")
    assert core_of(v2_client).config.audio.audio_device is None


async def test_choosing_the_same_input_again_tries_to_open_it_again(
    v2_client: Client,
) -> None:
    """For a user whose input failed: the audio service opens it if it is closed."""
    core = core_of(v2_client)
    core.settings.update({"audio": {"audio_device": 5}})
    core.audio_service.apply_audio_config = MagicMock()

    resp = await v2_client.patch(
        CONFIG, json={"audio": {"audio_device_id": input_id(MONITOR)}}
    )

    assert resp.status == 200, await resp.text()
    core.audio_service.apply_audio_config.assert_called_once_with(core.config.audio)
    assert core.config.audio.audio_device == 5


async def test_a_chosen_input_that_is_unplugged_can_be_sent_back(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    core_of(v2_client).settings.update({"audio": {"audio_device": 5}})
    monkeypatch.setattr(audio_devices, "input_devices", lambda: {0: MIC})

    for changes in (
        {"delay_ms": 20},
        {"delay_ms": 30, "audio_device_id": input_id(MONITOR)},
        {"audio_device_id": input_id(MONITOR)},
    ):
        resp = await v2_client.patch(CONFIG, json={"audio": changes})

        assert resp.status == 200, await resp.text()
        shown = (await resp.json())["config"]["audio"]
        assert shown["audio_device_id"] == input_id(MONITOR)

    audio = core_of(v2_client).config.audio
    assert (audio.audio_device_name, audio.delay_ms) == (MONITOR, 30)


async def test_the_id_of_a_chosen_card_that_is_away_never_chooses_the_other_one(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The equal card that is there has got the chosen one's id by then."""
    card_1, card_2 = "ALSA: USB Audio: - (hw:1,0)", "ALSA: USB Audio: - (hw:2,0)"
    core = core_of(v2_client)
    source = MagicMock(spec=AudioAnalysisSource)
    give_audio_source(core, source)
    monkeypatch.setattr(audio_devices, "input_devices", lambda: {0: card_1, 1: card_2})
    core.settings.update({"audio": {"audio_device": 0}})
    chosen = core.config.audio
    assert chosen.audio_device_id == input_id(card_1)

    monkeypatch.setattr(audio_devices, "input_devices", lambda: {0: card_2})
    source.find_chosen_by.return_value = None
    body = await (await v2_client.get(CONFIG, params={"key": "audio"})).json()
    shown = {"audio_device_id": body["audio"]["audio_device_id"]}
    assert shown["audio_device_id"] != input_id(card_2)
    sent_back = await v2_client.patch(CONFIG, json={"audio": shown})
    assert sent_back.status == 200, await sent_back.text()
    assert core.config.audio == chosen

    # A client can also send it when both are there again.
    monkeypatch.setattr(audio_devices, "input_devices", lambda: {0: card_1, 1: card_2})
    source.find_chosen_by.return_value = audio_devices.inputs()[0]
    late = await v2_client.patch(CONFIG, json={"audio": shown})
    assert late.status == 422, await late.text()
    assert core.config.audio == chosen


async def test_the_input_of_a_config_from_before_the_ids_has_its_id(
    v2_client: Client,
) -> None:
    core = core_of(v2_client)
    core.config.audio = AudioConfig(audio_device=0, audio_device_name=MONITOR)

    body = await (await v2_client.get(CONFIG, params={"key": "audio"})).json()
    changed = await v2_client.patch(CONFIG, json={"global_brightness": 0.5})

    assert body["audio"]["audio_device_id"] == input_id(MONITOR)
    shown = (await changed.json())["config"]["audio"]
    assert shown["audio_device_id"] == input_id(MONITOR)


async def test_a_stored_value_beyond_the_bounds_blocks_no_other_change(
    v2_client: Client,
) -> None:
    core_of(v2_client).settings.update({"port": 70000})

    resp = await v2_client.patch(CONFIG, json={"global_brightness": 0.5})

    assert resp.status == 200
    assert (await resp.json())["config"]["port"] == 70000


@pytest.mark.parametrize(
    "config",
    [
        {"melbank_collection": [{"id": "m" * 200, "config": {}}]},
        {"melbank_collection": [{"id": "", "config": {"name": "x", "later": 1}}]},
        {"audio": {"later": 1}, "melbanks": {"later": 1}},
        {"silence_scene": {"timeout_seconds": 1e9, "scene_id": "s" * 200}},
        {"startup_scene_id": "s" * 9000},
        {"host": "", "devices": []},
    ],
)
async def test_a_stored_value_beyond_the_bounds_can_be_read(
    v2_client: Client, config: dict[str, object]
) -> None:
    await core_of(v2_client).settings.import_config(config, take_access_settings=False)

    read = await v2_client.get(CONFIG)
    changed = await v2_client.patch(CONFIG, json={"global_brightness": 0.5})

    assert (read.status, changed.status) == (200, 200)


@pytest.mark.parametrize(
    "config",
    [
        {"host": "ledfx\ud83d"},
        {"allowed_hosts": ["ledfx", "灯\ud83d😀"]},
        {
            "melbank_collection": [
                {"id": melbank_id, "config": {"name": "Low \ud83d"}}
                for melbank_id in ("low", "mid", "high")
            ]
        },
    ],
    ids=["text", "list", "melbank"],
)
async def test_half_an_emoji_in_a_setting_stands_nothing_in_the_way(
    v2_client: Client, config: dict[str, object]
) -> None:
    core_of(v2_client).settings.update(config)
    [name] = config
    stored_before = core_of(v2_client).config.model_dump(mode="json")[name]

    read = await v2_client.get(CONFIG)
    changed = await v2_client.patch(CONFIG, json={"global_brightness": 0.5})

    assert (read.status, changed.status) == (200, 200)
    assert (await read.json())[name] == stored_before
    assert (await changed.json())["config"][name] == stored_before
    assert core_of(v2_client).config.model_dump(mode="json")[name] == stored_before


async def test_patch_is_refused_in_safe_mode(v2_client: Client) -> None:
    enter_safe_mode(core_of(v2_client))

    resp = await v2_client.patch(CONFIG, json={"global_brightness": 0.5})

    await expect_problem(resp, 409, "safe-mode")
    assert core_of(v2_client).config.global_brightness == 1.0


def test_patch_takes_exactly_the_settings_that_can_be_changed() -> None:
    fields = ConfigUpdate.model_fields

    assert set(fields) == CORE_SETTINGS | SECTIONS
    settings_of = {
        "audio": AUDIO_SETTINGS,
        "melbanks": set(PERMITTED_KEYS["melbanks"]),
        "silence_scene": {"enabled", "timeout_s", "action"},
    }
    for section, settings in settings_of.items():
        model = fields[section].annotation
        assert isinstance(model, type)
        assert set(model.model_fields) == settings


MQTT = {
    "id": "mqtt",
    "type": "mqtt",
    "config": {
        "name": "MQTT",
        "ip_address": "10.0.0.2",
        "port": 1883,
        "password": "hunter2",
    },
}


async def test_the_export_leaves_secrets_out_unless_asked(v2_client: Client) -> None:
    await core_of(v2_client).settings.import_config(
        {"integrations": [MQTT]}, take_access_settings=False
    )

    without = await v2_client.get(f"{CONFIG}/export")
    with_them = await v2_client.get(f"{CONFIG}/export?include_secrets=true")

    assert without.status == with_them.status == 200
    assert "hunter2" not in await without.text()
    (entry,) = (await without.json())["integrations"]
    assert entry["secrets_left_out"] == ["password"]
    (entry,) = (await with_them.json())["integrations"]
    assert entry["config"]["password"] == "hunter2"


async def test_import_takes_the_exported_file_and_restarts(v2_client: Client) -> None:
    core = core_of(v2_client)
    await core.settings.import_config(
        {"port": 7777, "integrations": [MQTT]}, take_access_settings=False
    )
    exported = await (await v2_client.get(f"{CONFIG}/export")).json()
    [integration] = exported["integrations"]
    await core.settings.reset()
    core.loop.call_soon_threadsafe.reset_mock()

    resp = await v2_client.post(f"{CONFIG}/import", json=exported)

    assert resp.status == 202
    assert await resp.json() == {
        "secrets_to_enter": [
            {
                "section": "integrations",
                "id": integration["id"],
                "type": "mqtt",
                "settings": ["password"],
            }
        ],
        "settings_kept": [],
    }
    assert stored(v2_client).port == 7777
    core.loop.call_soon_threadsafe.assert_called_once_with(core.stop, 4)


WEBSITE = "https://elsewhere.example"
OPEN_TO_ALL = {
    "host": "elsewhere.example",
    "allowed_origins": [WEBSITE],
    "allowed_hosts": ["elsewhere.example"],
    "allow_null_origin": True,
}


@pytest.mark.parametrize("own", [{}, {"allowed_origins": ["https://mine.example"]}])
async def test_import_keeps_who_may_reach_ledfx(
    v2_client: Client, own: dict[str, object]
) -> None:
    core_of(v2_client).settings.update(own)
    before = stored(v2_client)

    resp = await v2_client.post(
        f"{CONFIG}/import", json={**OPEN_TO_ALL, "global_brightness": 0.5}
    )

    assert resp.status == 202
    assert (await resp.json())["settings_kept"] == [*OPEN_TO_ALL]
    after = stored(v2_client)
    assert after.global_brightness == 0.5
    assert {name: getattr(after, name) for name in OPEN_TO_ALL} == {
        name: getattr(before, name) for name in OPEN_TO_ALL
    }


@pytest.mark.parametrize(
    "file",
    [{"devices": []}, {"allowed_origins": [WEBSITE], "allow_null_origin": False}],
)
async def test_import_names_only_the_settings_that_differ(
    v2_client: Client, file: dict[str, object]
) -> None:
    core_of(v2_client).settings.update({"allowed_origins": [WEBSITE]})

    resp = await v2_client.post(f"{CONFIG}/import", json=file)

    assert (await resp.json())["settings_kept"] == []
    assert stored(v2_client).allowed_origins == [WEBSITE]


async def test_an_import_lets_no_website_read_the_secrets(
    v2_client: Client, serve_core: ServeCore
) -> None:
    core = core_of(v2_client)
    core.settings.update({"allowed_origins": ["https://mine.example"]})
    core.config_store.data.integrations = LedFxConfig.model_validate(
        {"integrations": [MQTT]}
    ).integrations
    file = await (await v2_client.get(f"{CONFIG}/export")).json()
    resp = await v2_client.post(f"{CONFIG}/import", json={**file, **OPEN_TO_ALL})
    assert (await resp.json())["secrets_to_enter"] == []  # it came back

    # LedFx after the restart, reading what the import wrote.
    restarted = fake_ledfx()
    give_real_store(restarted, Path(core.config_store.config_dir))
    client = await serve_core(restarted)

    async def export(**headers: str) -> ClientResponse:
        return await client.get(
            f"{CONFIG}/export?include_secrets=true", headers=headers
        )

    allow = "Access-Control-Allow-Origin"
    mine = await export(Origin="https://mine.example")
    assert "hunter2" in await mine.text()
    assert mine.headers[allow] == "https://mine.example"
    # Without the header, a browser doesn't let the page read the answer.
    assert allow not in (await export(Origin=WEBSITE)).headers
    assert allow not in (await export(Origin="null")).headers
    assert (await export(Host="elsewhere.example")).status == 403


async def test_import_refuses_a_config_of_a_newer_version(v2_client: Client) -> None:
    resp = await v2_client.post(f"{CONFIG}/import", json={"schema_version": 9999})

    body = await expect_problem(resp, 422, "validation")
    assert body["message"]["key"] == "imported_file_too_new"


async def test_import_refuses_a_file_of_another_program(v2_client: Client) -> None:
    core = core_of(v2_client)
    core.settings.update({"port": 7777})

    resp = await v2_client.post(f"{CONFIG}/import", json={"zz": 1})

    body = await expect_problem(resp, 422, "validation")
    assert body["message"]["key"] == "imported_file_not_of_ledfx"
    assert stored(v2_client).port == 7777
    core.loop.call_soon_threadsafe.assert_not_called()


async def test_reset_restarts(v2_client: Client) -> None:
    core = core_of(v2_client)
    core.settings.update({"port": 7777})

    resp = await v2_client.post(f"{CONFIG}/reset")

    assert resp.status == 202
    assert stored(v2_client).port == 8888
    core.loop.call_soon_threadsafe.assert_called_once_with(core.stop, 4)


async def test_there_is_no_export_of_a_config_that_did_not_load(
    v2_client: Client, serve_core: ServeCore, tmp_path: Path
) -> None:
    """LedFx runs on the default settings then: no backup of anything."""
    (tmp_path / "config.json").write_text("{")
    core = fake_ledfx()
    give_real_store(core, tmp_path)
    client = await serve_core(core)

    refused = await client.get(f"{CONFIG}/export")

    body = await expect_problem(refused, 409, "config-not-loaded")
    assert body["message"]["key"] == "settings_not_loaded"
    assert (await client.post(f"{CONFIG}/import", json={"devices": []})).status == 202
    assert (await client.get(f"{CONFIG}/export")).status == 200


@pytest.mark.parametrize(
    ("host", "after"),
    [
        ("127.0.0.1", "127.0.0.1"),
        ("127.0.0.2", "127.0.0.2"),
        ("::1", "::1"),
        ("localhost", "localhost"),
        ("192.0.2.1", "0.0.0.0"),
        # LedFx can't listen on these: it would not start again.
        ("::ffff:127.0.0.1", "0.0.0.0"),
        ("::1%lo", "0.0.0.0"),
        ("127.0.0.1.elsewhere.example", "0.0.0.0"),
        ("localhost.elsewhere.example", "0.0.0.0"),
    ],
)
async def test_an_import_keeps_ledfx_to_its_own_computer_after_a_failed_load(
    serve_core: ServeCore, tmp_path: Path, host: str, after: str
) -> None:
    """What LedFx would keep is the default, which lets the whole network in.
    A loopback address only narrows that."""
    (tmp_path / "config.json").write_text("{")
    core = fake_ledfx()
    give_real_store(core, tmp_path)
    client = await serve_core(core)

    resp = await client.post(f"{CONFIG}/import", json={**OPEN_TO_ALL, "host": host})

    assert resp.status == 202
    others = ["allowed_origins", "allowed_hosts", "allow_null_origin"]
    kept = others if after == host else ["host", *others]
    assert (await resp.json())["settings_kept"] == kept
    config = ConfigStore.load(str(tmp_path)).data
    assert config.host == after
    assert (config.allowed_origins, config.allowed_hosts) == ([], [])
    assert config.allow_null_origin is False


async def test_an_import_does_not_take_a_loopback_host_over_ledfx_own(
    v2_client: Client,
) -> None:
    resp = await v2_client.post(
        f"{CONFIG}/import", json={"host": "127.0.0.1", "devices": []}
    )

    assert (await resp.json())["settings_kept"] == ["host"]
    assert stored(v2_client).host == "0.0.0.0"


async def test_a_config_that_only_cannot_be_saved_can_be_exported(
    v2_client: Client,
) -> None:
    enter_safe_mode(core_of(v2_client))

    assert (await v2_client.get(f"{CONFIG}/export")).status == 200


@pytest.mark.parametrize("action", ["import", "reset"])
async def test_import_and_reset_work_in_safe_mode(
    v2_client: Client, action: str
) -> None:
    enter_safe_mode(core_of(v2_client))

    resp = await v2_client.post(
        f"{CONFIG}/{action}", json={"devices": []} if action == "import" else None
    )

    assert resp.status == 202
    assert core_of(v2_client).config_store.error is None


@pytest.mark.parametrize("action", ["import", "reset"])
async def test_a_full_disk_is_a_problem_that_says_so(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    def disk_full(_seq: int, _text: str) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(core_of(v2_client).config_store, "_write", disk_full)

    resp = await v2_client.post(
        f"{CONFIG}/{action}", json={"devices": []} if action == "import" else None
    )

    body = await expect_problem(resp, 500, "config-not-written")
    assert body["message"]["key"] == "settings_not_written"


@pytest.mark.parametrize(
    "file",
    [
        {"integrations": [{**MQTT, "config": "hunter2"}]},
        {"integrations": [{**MQTT, "id": ["hunter2"]}]},
        {"integrations": "hunter2"},
        {"integrations": [{**MQTT, "config": {"password": ["hunter2"]}}]},
        {
            "integrations": [{**MQTT, "later": "hunter2"}],
            "devices": [],
            "later": "hunter2",
        },
        {"schema_version": 9999, "integrations": [MQTT]},
        {
            "integrations": [
                {**MQTT, "secrets_left_out": ["password", {"x": "hunter2"}]}
            ]
        },
    ],
)
async def test_an_import_tells_no_secret(
    v2_client: Client, caplog: pytest.LogCaptureFixture, file: dict[str, object]
) -> None:
    """Neither the answer, the log nor an event quotes what the file holds."""
    caplog.set_level(logging.DEBUG)

    resp = await v2_client.post(f"{CONFIG}/import", json=file)

    assert "hunter2" not in await resp.text()
    assert "hunter2" not in caplog.text
    assert "hunter2" not in str(core_of(v2_client).events.mock_calls)
