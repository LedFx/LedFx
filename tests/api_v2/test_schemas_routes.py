"""/api/v2/schemas: every settings schema, as v1 has it, in typed answers."""

import ast
import hashlib
import inspect
import json
import re
import sys
from collections.abc import Callable
from functools import cache
from itertools import combinations
from pathlib import Path
from typing import get_args
from unittest.mock import ANY

import pytest
from aiohttp.test_utils import TestClient, TestServer
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from ledfx.__main__ import main
from ledfx.api.schema import SchemaEndpoint
from ledfx.api.schemas import SchemasEndpoint, build_schemas
from ledfx.api.schemas_kind import SchemasKindEndpoint
from ledfx.api.v2.core.registry import (
    build_standalone_schemas,
    build_standalone_spec,
    load_plugin_registries,
)
from ledfx.api.v2.core.router import discover_routers
from ledfx.api.v2.models.config import (
    AudioSettingsUpdate,
    ConfigUpdate,
    MelbankSettingsUpdate,
    MelbanksSettingsUpdate,
)
from ledfx.api.v2.models.hubs import HueBridgeSettings, OpenRGBServerSettings
from ledfx.api.v2.models.now_playing import (
    NowPlayingAlbumArtUpdate,
    NowPlayingGradientUpdate,
    NowPlayingSettings,
    NowPlayingTrackTextUpdate,
)
from ledfx.api.v2.models.plugins import PluginKind, plugin_variant
from ledfx.api.v2.models.schema_texts import with_texts
from ledfx.api.v2.models.schemas import (
    ConfigSchema,
    DeviceSchema,
    EffectSchema,
    SchemaKind,
)
from ledfx.api.v2.models.sendspin_servers import SendspinServerCreate
from ledfx.api.v2.models.snapcast_servers import SnapcastServerCreate
from ledfx.api.v2.models.virtuals import VirtualConfig
from ledfx.configuration.fields import (
    REQUIRED_WHEN_ERROR,
    X_CHOICE_HELP,
    X_LABELS,
    X_LEADS,
    X_PERCENT_OF,
    X_REQUIRED_WHEN,
    in_forms,
)
from ledfx.configuration.jsonshape import as_dict, as_list
from ledfx.configuration.labels import labels_for
from ledfx.configuration.models import (
    HUB_SETTINGS,
    RESTART_FIELDS,
    LedFxConfig,
    MelbankConfig,
    NowPlayingConfig,
    SilenceSceneConfig,
)
from ledfx.configuration.permitted_keys import PERMITTED_KEYS
from ledfx.configuration.schema import (
    CONFIG_SECTIONS,
    V1_ONLY_SETTINGS,
    V2_ONLY_SETTINGS,
    export_schema,
    registered,
)
from ledfx.configuration.store import new_config
from ledfx.devices import Device
from ledfx.effects import FLASHING_NOTE, Effect
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.blender import Blender
from ledfx.effects.scan_multi import ScanMultiAudioEffect
from ledfx.effects.texter2d import Texter2d
from ledfx.integrations import Integration
from ledfx.utils import generate_title, plain_title
from tests.api_v2.virtuals_client import Client, expect_problem
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.v1_golden.harness import build_app

load_plugin_registries()

SCHEMAS = "/api/v2/schemas"
V1_KIND = {"effect": "effects", "device": "devices", "integration": "integrations"}


async def _get(client: Client, path: str) -> list[dict[str, object]]:
    response = await client.get(path)
    assert response.status == 200, await response.text()
    body: list[dict[str, object]] = await response.json()
    return body


async def _get_one(client: Client, path: str) -> dict[str, object]:
    response = await client.get(f"{SCHEMAS}/{path}")
    assert response.status == 200, await response.text()
    body: dict[str, object] = await response.json()
    return body


async def test_nobody_changes_the_shared_schemas(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """export_schema hands every caller the same dict. Everything that answers with
    schemas runs here twice; one that changes them fails."""
    models = [
        *CONFIG_SECTIONS.values(),
        *(
            plugin.config_model()
            for base in (Effect, Device, Integration)
            for plugin in registered(base).values()
        ),
    ]
    export_schema.cache_clear()

    def exported() -> list[str]:
        return [
            json.dumps(schema)
            for model in models
            for schema in (export_schema(model), export_schema(model, api="v2"))
        ]

    before = exported()

    dump = tmp_path / "schemas.json"
    monkeypatch.setattr(sys, "argv", ["ledfx", "--dump-schemas", str(dump)])
    core = fake_ledfx()  # /api/schema reads the core's registries
    core.devices.classes = Device.registry
    core.effects.classes = Effect.registry
    core.integrations.classes = Integration.registry
    v1 = build_app(core, (SchemaEndpoint, SchemasEndpoint, SchemasKindEndpoint))
    v1_paths = ["/api/schema", "/api/schemas"]
    v1_paths += [f"/api/schemas/{kind}" for kind in build_schemas()]
    v2_paths = [SCHEMAS]
    for item in await _get(v2_client, SCHEMAS):
        v2_paths += [
            f"{SCHEMAS}/{item['kind']}",
            f"{SCHEMAS}/{item['kind']}/{item['type']}",
        ]
    async with TestClient(TestServer(v1)) as v1_client:
        for _ in range(2):
            assert main() == 0
            for path in v1_paths:
                assert (await v1_client.get(path)).status == 200
            for path in dict.fromkeys(v2_paths):
                assert (await v2_client.get(path)).status == 200

    assert exported() == before


SILENCE_ACTIONS = ("ActivateScene", "GoDark", "LetGo")


def _without_silence_scene(schema: object) -> dict[str, object]:
    """A copy of LedFxConfig's schema without what v2 has in a shape of its own
    (test_the_form_of_silence_scene_has_what_a_patch_takes)."""
    copy = as_dict(json.loads(json.dumps(schema)))
    del as_dict(copy["properties"])["silence_scene"]
    definitions = as_dict(copy["$defs"])
    for name in ("SilenceSceneConfig", "SilenceSceneSettings", *SILENCE_ACTIONS):
        definitions.pop(name, None)
    return copy


def _sorted_text(schema: object) -> str:
    """Text, not ==, which takes 1, 1.0 and true for the same."""
    return json.dumps(schema, sort_keys=True)


def _model(kind: str, type_id: str) -> type[BaseModel]:
    base = {"effect": Effect, "device": Device, "integration": Integration}[kind]
    return registered(base)[type_id].config_model()


# The models that the schema of the core has in $defs, by name.
_IN_CORE = {
    model.__name__: model for model in (*CONFIG_SECTIONS.values(), SilenceSceneConfig)
}


def _in_plain_words(v1_schema: object) -> dict[str, object]:
    """v1's schema, with v2's title and labels for each setting that has none of its
    own."""
    schema = dict(as_dict(v1_schema))
    if "properties" in schema:
        schema["properties"] = {
            name: _setting_in_plain_words(name, as_dict(setting))
            for name, setting in as_dict(schema["properties"]).items()
        }
    return schema


def _setting_in_plain_words(name: str, setting: dict[str, object]) -> dict[str, object]:
    words: dict[str, object] = {}
    if setting.get("title") == generate_title(name):
        words["title"] = plain_title(name)
    if labels := labels_for(name, as_list(setting.get("enum"))):
        words[X_LABELS] = labels
    return {**setting, **words}


def _as_v2_says(v1_schema: object, model: type[BaseModel]) -> dict[str, object]:
    """v1's schema, with what InForms says for v2."""
    schema = _in_plain_words(v1_schema)
    settings = dict(as_dict(schema["properties"]))
    for name, shown in in_forms(model).items():
        if name not in settings:
            continue  # v1 doesn't have it (V2_ONLY_SETTINGS)
        said: dict[str, object] = {
            "title": shown.title,
            "description": shown.help,
            "default": shown.default,
            X_LABELS: shown.labels,
            X_CHOICE_HELP: shown.choice_help,
            X_LEADS: shown.leads or None,
            X_PERCENT_OF: shown.percent_of,
        }
        settings[name] = {
            **as_dict(settings[name]),
            **{key: value for key, value in said.items() if value is not None},
        }
    schema["properties"] = settings
    if "$defs" in schema:
        schema["$defs"] = {
            name: _as_v2_says(part, _IN_CORE[name])
            if name in _IN_CORE
            else _in_plain_words(part)
            for name, part in as_dict(schema["$defs"]).items()
        }
    return schema


# While transmission is unicast, ip_address needs a value.
_E131_CONDITION = {
    "if": {"properties": {"transmission": {"const": "unicast"}}},
    "then": {
        "required": ["ip_address"],
        "properties": {"ip_address": {"type": "string", "minLength": 1}},
    },
}


def _with_the_address_required(type_id: str, schema: dict[str, object]) -> object:
    """The schema of a device or of Music Assistant, with what only v2 says about its
    address: it is not empty, always or on a condition. A device behind a hub has
    none."""
    settings = as_dict(schema["properties"])
    if type_id in HUB_SETTINGS:  # its hub has it
        of_hub = HUB_SETTINGS[type_id]
        own = {name: s for name, s in settings.items() if name not in of_hub}
        needed = [name for name in as_list(schema["required"]) if name not in of_hub]
        return {**schema, "properties": own, "required": needed}
    if type_id == "e131":  # v1 says it in a keyword of its own
        address = dict(as_dict(settings["ip_address"]))
        assert address.pop(X_REQUIRED_WHEN) == {"transmission": "unicast"}
        settings = {**settings, "ip_address": address}
        return {**schema, "properties": settings, **_E131_CONDITION}
    if "ip_address" not in settings:
        return schema
    address = {**as_dict(settings["ip_address"]), "minLength": 1}
    return {**schema, "properties": {**settings, "ip_address": address}}


def _with_what_is_not_told_required(type_id: str, schema: dict[str, object]) -> object:
    """A device's schema as v2 has it: without a default for what such a device
    can't tell."""
    not_told = registered(Device)[type_id].NOT_TOLD
    if not not_told:
        return schema
    settings = {
        name: {k: v for k, v in as_dict(setting).items() if k != "default"}
        if name in not_told
        else setting
        for name, setting in as_dict(schema["properties"]).items()
    }
    required = [*as_list(schema["required"]), *not_told]
    return {**schema, "properties": settings, "required": required}


def _number_in(setting: object) -> dict[str, object]:
    """The part of a setting's schema that has its limits, if it is a number."""
    branches = as_list(as_dict(setting).get("anyOf")) or [setting]
    return next(b for b in map(as_dict, branches) if b.get("type") != "null")


def _limits_of(setting: object) -> dict[str, object]:
    number = _number_in(setting)
    return {key: number[key] for key in ("minimum", "maximum") if key in number}


def _limits_of_a_request(kind: str, type_id: str) -> dict[str, dict[str, object]]:
    """What v2 checks each number with as it saves, by setting."""
    request = _request_for({"kind": kind, "type": type_id})
    checked = as_dict(export_schema(request, api="v2")["properties"])
    return {name: _limits_of(setting) for name, setting in checked.items()}


async def test_a_form_has_the_limits_that_saving_checks(v2_client: Client) -> None:
    """Or people only hear of one when they save."""
    forms: dict[object, dict[str, dict[str, object]]] = {}
    for kind in ("device", "integration"):
        for item in await _get(v2_client, f"{SCHEMAS}/{kind}"):
            type_id = str(item["type"])
            settings = as_dict(as_dict(item["schema"])["properties"])
            checked = _limits_of_a_request(kind, type_id)
            shown = {name: _limits_of(setting) for name, setting in settings.items()}
            assert shown == {name: checked[name] for name in shown}, type_id
            forms[type_id] = shown
    assert set(forms) == {*registered(Device), *registered(Integration)}
    assert forms["e131"]["universe_size"] == {"minimum": 1, "maximum": 512}
    # It can be null, and only LedFx sets it.
    assert forms["lifx"]["matrix_width"] == {"minimum": 1, "maximum": 4096}


def _with_the_limits_of_v2(
    kind: str, type_id: str, schema: dict[str, object]
) -> dict[str, object]:
    """v1's schema, with the limits that v2 adds to numbers."""
    schema = as_dict(json.loads(json.dumps(schema)))
    limits = _limits_of_a_request(kind, type_id)
    for name, setting in as_dict(schema["properties"]).items():
        if name in limits:  # but for what a hub has
            _number_in(setting).update(limits[name])
    return schema


async def test_every_schema_says_what_v1_says(v2_client: Client) -> None:
    """But for the limits of numbers (test_a_form_has_the_limits_that_saving_checks),
    MQTT's topic (test_mqtt_needs_a_topic), the Blender, which has settings in place of
    parts there, and what v1 has no schemas for: parts, hubs, audio servers and now
    playing. A keyword that SchemaNode doesn't have is a 500 here: add it."""
    v1 = build_schemas()
    listed = [
        item
        for item in await _get(v2_client, SCHEMAS)
        if item["kind"] not in ("effect_part", "hub", "audio_server", "now_playing")
    ]
    expected = {
        (kind, type_id): _as_v2_says(as_dict(entry)["schema"], _model(kind, type_id))
        for kind, v1_kind in V1_KIND.items()
        for type_id, entry in v1[v1_kind].items()
    } | {
        ("config", section): export_schema(model, api="v2")
        for section, model in CONFIG_SECTIONS.items()
    }
    listed = [item for item in listed if item["type"] != "blender"]
    del expected["effect", "blender"]
    assert [(item["kind"], item["type"]) for item in listed] == list(expected)
    mqtt = as_dict(json.loads(json.dumps(expected["integration", "mqtt"])))
    [listed_mqtt] = [item["schema"] for item in listed if item["type"] == "mqtt"]
    topic = as_dict(as_dict(listed_mqtt)["properties"])["topic"]
    as_dict(mqtt["properties"])["topic"] = topic
    expected["integration", "mqtt"] = {**mqtt, "required": ["topic"]}
    for item, (key, schema) in zip(listed, expected.items(), strict=True):
        sent = as_dict(item["schema"])
        if key[0] in ("device", "integration"):
            schema = _with_the_limits_of_v2(*key, as_dict(schema))
        if key[0] == "device" or key == ("integration", "music_assistant"):
            schema = _with_the_address_required(key[1], as_dict(schema))
        if key[0] == "device":
            schema = _with_what_is_not_told_required(key[1], as_dict(schema))
        if key == ("config", "core"):
            sent, schema = _without_silence_scene(sent), _without_silence_scene(schema)
        assert _sorted_text(sent) == _sorted_text(schema), key
        # Forms show the settings in this order. A device's have one of their own:
        # test_every_device_type_has_its_settings_in_the_same_order.
        settings = as_dict(as_dict(schema)["properties"])
        if key[0] != "device":
            assert list(as_dict(sent["properties"])) == list(settings), key


def _without_complex_segments(section: str, schema: object) -> dict[str, object]:
    """A copy of v1's schema of a section, without the setting that only v1 has."""
    copy = as_dict(json.loads(json.dumps(schema)))
    if section == "virtuals":
        del as_dict(copy["properties"])["complex_segments"]
    elif section == "core":
        virtual = as_dict(as_dict(copy["$defs"])["VirtualConfig"])
        del as_dict(virtual["properties"])["complex_segments"]
    return copy


async def test_a_form_chooses_the_audio_input_as_patch_config_takes_it(
    v2_client: Client,
) -> None:
    """By its id. The rest of the config's schemas is v1's, but for the texts and the
    settings that only one of them has."""
    for section, model in CONFIG_SECTIONS.items():
        [item] = [
            item
            for item in await _get(v2_client, f"{SCHEMAS}/config")
            if item["type"] == section
        ]
        schema = item["schema"]
        v1_schema = _without_complex_segments(
            section, _as_v2_says(export_schema(model), model)
        )
        audio, v1_audio = (
            _audio_settings(item),
            _audio_settings({**item, "schema": v1_schema}),
        )
        if audio is None or v1_audio is None:
            assert schema == v1_schema
            continue
        assert "audio_device" not in audio
        by_id = as_dict(audio.pop("audio_device_id"))
        assert by_id["x-ledfx-enum-source"] == "audio_devices"
        assert by_id["default"] is None
        assert by_id["anyOf"] == [{"type": "string"}, {"type": "null"}]
        del v1_audio["audio_device"]
        del audio["beat_hold_s"]  # v1 doesn't have it
        assert audio == v1_audio

        settings = as_dict(as_dict(schema)["properties"])
        v1_settings = as_dict(v1_schema["properties"])
        assert set(v1_settings) - set(settings) <= set(V1_ONLY_SETTINGS)
        assert set(settings) - set(v1_settings) <= set(V2_ONLY_SETTINGS)
        # v2 has the silence scene in a shape of its own.
        for name in set(settings) & set(v1_settings) - {"audio", "silence_scene"}:
            assert settings[name] == v1_settings[name], name


async def test_v2s_forms_leave_out_what_only_v1_heeds(v2_client: Client) -> None:
    core = await _get_one(v2_client, "config/core")
    v1s = {
        "transmission_mode",
        "visualisation_fps",
        "visualisation_maxlen",
        "ui_brightness_boost",
        "lifx_discovery_timeout",
        "scan_on_startup",
    }
    settings = as_dict(as_dict(core["schema"])["properties"])
    assert not v1s & set(settings)
    for names in ("advanced", "hidden", "changeable"):
        assert not v1s & set(as_list(core[names]))
    assert "preview_max_fps" in settings


async def test_the_dump_is_what_the_route_answers(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """In the order that forms show the settings in."""
    dump = tmp_path / "v2-schemas.json"
    monkeypatch.setattr(sys, "argv", ["ledfx", "--dump-v2-schemas", str(dump)])
    assert main() == 0

    dumped = json.loads(dump.read_text(encoding="utf-8"))
    assert dumped == build_standalone_schemas()
    assert json.dumps(dumped) == json.dumps(await _get(v2_client, SCHEMAS))


async def test_a_config_schema_names_what_not_to_show(v2_client: Client) -> None:
    """Nothing uses these."""
    sections = await _get(v2_client, f"{SCHEMAS}/config")
    hidden = {str(section["type"]): section["hidden"] for section in sections}
    assert {type_id: names for type_id, names in hidden.items() if names} == {
        "audio": ["mic_rate"],
        "melbanks": ["min_frequency"],
    }


def _audio_settings(item: dict[str, object]) -> dict[str, object] | None:
    """A copy of the audio settings in a schema of the config, if it has any."""
    schema = as_dict(item["schema"])
    if item["type"] == "core":
        schema = as_dict(as_dict(schema["$defs"])["AudioConfig"])
    elif item["type"] != "audio":
        return None
    return dict(as_dict(schema["properties"]))


def test_a_keyword_that_the_spec_lacks_is_refused_not_left_out() -> None:
    class Top(BaseModel):
        model_config = ConfigDict(json_schema_extra={"minProperties": 1})

    class Setting(BaseModel):
        level: int = Field(0, multiple_of=5)

    for model, keyword in ((Top, "minProperties"), (Setting, "multipleOf")):
        with pytest.raises(ValidationError, match=keyword):
            ConfigSchema.of("audio", model)


class UnknownKeyword(Device.Config):
    level: int = Field(0, multiple_of=5)


class NoSchema(Device.Config):
    """JSON Schema can't say what a function is."""

    curve: Callable[[float], float] = abs


@pytest.mark.parametrize(
    ("config", "reason"),
    [
        (
            UnknownKeyword,
            "properties.level.multipleOf: Extra inputs are not permitted",
        ),
        (NoSchema, "Cannot generate a JsonSchema for core_schema.CallableSchema"),
    ],
)
async def test_a_plugin_without_a_usable_schema_costs_only_its_own_form(
    v2_client: Client,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    config: type[Device.Config],
    reason: str,
) -> None:
    """LedFx's own types must all be there: test_every_schema_says_what_v1_says."""

    @Device.no_registration
    class Homemade(Device):
        Config = config

    before = await _get(v2_client, SCHEMAS)
    monkeypatch.setitem(Device.registry(), "homemade", Homemade)
    for _ in range(2):
        assert await _get(v2_client, SCHEMAS) == before
    await expect_problem(
        await v2_client.get(f"{SCHEMAS}/device/homemade"), 404, "not-found"
    )
    [line] = [r.getMessage() for r in caplog.records if "homemade" in r.getMessage()]
    assert line == f"No settings form for the device type homemade: {reason}"


async def test_a_kind_and_a_type_are_parts_of_the_whole_list(
    v2_client: Client,
) -> None:
    listed = await _get(v2_client, SCHEMAS)
    by_kind = [
        item
        for kind in get_args(SchemaKind)
        for item in await _get(v2_client, f"{SCHEMAS}/{kind}")
    ]
    assert by_kind == listed
    for item in listed:
        response = await v2_client.get(f"{SCHEMAS}/{item['kind']}/{item['type']}")
        assert await response.json() == item


async def test_what_leaves_the_light_dark_says_so(v2_client: Client) -> None:
    schema = as_dict((await _get_one(v2_client, "effect/radial"))["schema"])
    source = as_dict(as_dict(schema["properties"])["source_virtual"])
    parts = as_list((await _get_one(v2_client, "effect/blender"))["parts"])
    assert [as_dict(part)["key"] for part in parts] == list(Blender.PARTS)
    for shown in (source, *map(as_dict, parts)):
        assert "this light stays dark" in str(shown["description"])


async def test_the_parts_of_an_effect_come_in_another_language(
    v2_client: Client,
) -> None:
    schema = EffectSchema.of("blender", Blender)
    said = with_texts(schema, lambda keys, text: f"{keys[0]}: {text}")
    assert isinstance(said, EffectSchema)
    mask, before = said.parts[0], schema.parts[0]
    assert (mask.key, mask.title) == ("mask", f"schemas_mask_title: {before.title}")
    assert mask.description == f"schemas_mask_help: {before.description}"


async def test_an_effect_says_what_its_form_shows(v2_client: Client) -> None:
    effects = {e["type"]: e for e in await _get(v2_client, f"{SCHEMAS}/effect")}
    blender = {
        k: v for k, v in effects["blender"].items() if k not in ("schema", "parts")
    }
    assert blender == {
        "kind": "effect",
        "type": "blender",
        "name": "Blender",
        "summary": ANY,
        "search_words": ["mask", "overlay", "layers", "combine"],
        "category": "Matrix",
        "category_name": "Matrix",
        "uses_melbank_range": False,
        "uses_rows": True,
        "usable_as_part": False,
        "advanced": ["diag"],
        # "advanced" is the UI's own state, not a setting.
        "hidden": ["background_color", "background_brightness", "blur", "advanced"],
    }
    assert effects["rainbow"]["hidden"] == ["advanced"]
    assert effects["rainbow"]["uses_rows"] is False
    # Those of the class, then those that a setting itself says are.
    assert effects["scan_multi"]["advanced"] == [
        *ScanMultiAudioEffect.ADVANCED_KEYS,
        "gradient_source",
        "gradient_roll_bass",
    ]


async def test_every_kind_names_what_to_show_on_request_and_what_to_hide(
    v2_client: Client,
) -> None:
    for item in await _get(v2_client, SCHEMAS):
        told = [*as_list(item["advanced"]), *as_list(item.get("hidden"))]
        if item["kind"] == "effect":
            assert "diag" in told
            continue  # its lists may name settings it doesn't have
        settings = as_dict(as_dict(item["schema"])["properties"])
        assert set(told) <= set(settings), item["type"]
        assert len(set(told)) == len(told), item["type"]
        if item["kind"] == "device":  # also one with a refresh_rate of its own
            assert {"center_offset", "refresh_rate"} <= set(told)
        if item["kind"] == "integration" and "description" in settings:
            assert item["hidden"] == ["description"]


def _request_for(item: dict[str, object]) -> type[BaseModel]:
    """What checks the settings of this form when a client sends them."""
    kind, type_id = item["kind"], str(item["type"])
    if kind == "audio_server":
        return {"sendspin": SendspinServerCreate, "snapcast": SnapcastServerCreate}[
            type_id
        ]
    if kind == "hub":
        return {"hue": HueBridgeSettings, "openrgb": OpenRGBServerSettings}[type_id]
    if kind == "now_playing":
        return {
            "gradient": NowPlayingGradientUpdate,
            "track_text": NowPlayingTrackTextUpdate,
            "album_art": NowPlayingAlbumArtUpdate,
        }[type_id]
    if kind == "config":
        return {
            "audio": AudioSettingsUpdate,
            "melbanks": MelbanksSettingsUpdate,
            "melbank_collection": MelbankSettingsUpdate,
            "virtuals": VirtualConfig,
            "core": ConfigUpdate,
        }[type_id]
    if kind == "effect_part":
        return plugin_variant("effect", type_id, _model("effect", type_id))
    plugin_kind = TypeAdapter[PluginKind](PluginKind).validate_python(kind)
    return plugin_variant(plugin_kind, type_id, _model(plugin_kind, type_id))


async def test_a_whole_form_can_be_sent(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A request takes every setting that its form shows, at its default. One
    without a default is the client's to fill in."""
    monkeypatch.setattr("ledfx.sendspin.SENDSPIN_AVAILABLE", True)
    seen: set[object] = set()
    for item in await _get(v2_client, SCHEMAS):
        form = f"{item['kind']}/{item['type']}"
        if form == "config/wled_preferences":
            continue  # no request changes these
        seen.add(item["kind"])
        shown = as_dict(as_dict(item["schema"])["properties"])
        if item["kind"] == "config" and item["type"] != "virtuals":
            # A section of core with a form of its own is sent as that form says.
            shown = {
                name: shown[str(name)]
                for name in as_list(item["changeable"])
                if name not in CONFIG_SECTIONS
            }
        request = _request_for(item)
        assert set(shown) <= set(request.model_fields), form
        defaults = {
            name: as_dict(setting)["default"]
            for name, setting in shown.items()
            if "default" in as_dict(setting)
        }
        try:
            request.model_validate(defaults)
        except ValidationError as err:
            to_fill_in = ("missing", REQUIRED_WHEN_ERROR)
            refused = [e for e in err.errors() if e["type"] not in to_fill_in]
            assert refused == [], form
    assert seen == set(get_args(SchemaKind)) | set(get_args(PluginKind))


async def test_the_config_shows_the_everyday_settings_first(v2_client: Client) -> None:
    listed = await _get(v2_client, f"{SCHEMAS}/config")
    everyday = {
        item["type"]: set(as_list(item["changeable"]))
        - set(as_list(item["advanced"]))
        - set(as_list(item["hidden"]))
        for item in listed
    }
    assert everyday["audio"] == {"audio_device_id", "delay_ms", "min_volume"}
    assert everyday["melbanks"] == {"samples", "max_frequencies", "normalization"}
    assert {"find_devices", "startup_scene_id", "global_brightness"} <= everyday["core"]
    assert everyday["core"].isdisjoint({"host", "port", "allowed_origins"})


def _set_anew(new: BaseModel, model: BaseModel) -> dict[tuple[str, ...], object]:
    """What a new config has where the model has another default: each value by its
    place, and what holds it too, as the audio of a method in it."""
    found: dict[tuple[str, ...], object] = {}
    for name in type(model).model_fields:
        ours, theirs = getattr(new, name), getattr(model, name)
        if ours == theirs:
            continue
        not_in_v2 = {name: set(V1_ONLY_SETTINGS)}
        found[(name,)] = new.model_dump(mode="json", exclude=not_in_v2)[name]
        if isinstance(ours, BaseModel) and type(ours) is type(theirs):
            inner = _set_anew(ours, theirs)
            found |= {(name, *place): value for place, value in inner.items()}
    return found


def _default_at(form: dict[str, object], place: tuple[str, ...]) -> object:
    """The default that a form shows for the setting there."""
    settings = as_dict(form["properties"])
    for name in place[:-1]:
        definition = str(as_dict(settings[name])["$ref"]).rpartition("/")[2]
        settings = as_dict(as_dict(as_dict(form["$defs"])[definition])["properties"])
    return as_dict(settings[place[-1]]).get("default")


async def test_a_form_goes_back_to_what_a_new_config_has(v2_client: Client) -> None:
    """The page offers the default beside a setting that has another value. v1 is
    frozen, and says what a config that leaves the setting out has."""
    forms = {
        str(item["type"]): as_dict(item["schema"])
        for item in await _get(v2_client, f"{SCHEMAS}/config")
    }
    core = forms["core"]
    set_anew = {
        place: value
        for place, value in _set_anew(new_config(), LedFxConfig()).items()
        if place[0] not in V1_ONLY_SETTINGS
    }
    assert {("flush_on_deactivate",), ("audio", "tempo_method")} <= set(set_anew)
    for section, model in CONFIG_SECTIONS.items():
        for name, said in in_forms(model).items():
            place = (name,) if section == "core" else (section, name)
            assert said.default is None or place in set_anew, place
    for place, value in set_anew.items():
        shown = {"core": _default_at(core, place)}
        if len(place) > 1 and place[0] in forms:  # it has a form of its own too
            shown[place[0]] = _default_at(forms[place[0]], place[1:])
        assert shown == dict.fromkeys(shown, value), place


def _check_choice_help(setting: dict[str, object]) -> None:
    """A line stands under its label: short, and no repeat of it."""
    labels = as_dict(setting[X_LABELS])
    lines = as_dict(setting.get(X_CHOICE_HELP))
    assert set(lines) <= set(labels)
    for value, line in lines.items():
        assert len(str(line)) < 80, line
        assert str(labels[value]).lower() not in str(line).lower(), line


def _choices(setting: dict[str, object]) -> set[object]:
    """The values of a choice, or the types of a union. Of a text that LedFx offers
    some values for, those."""
    if "discriminator" in setting:
        return set(as_dict(as_dict(setting["discriminator"])["mapping"]))
    return set(as_list(setting.get("enum", setting.get("examples"))))


# Their values are names already: of colors in an order, of fonts, of algorithms that
# the help names too, and in the whole config the type of a bridge.
NAMES = {"color_order", "rgb_order", "font", "pitch_method", "type"}


async def test_every_choice_has_labels(v2_client: Client) -> None:
    bare: set[str] = set()
    for item in await _get(v2_client, SCHEMAS):
        schema = as_dict(item["schema"])
        for part in (schema, *as_dict(schema.get("$defs")).values()):
            for name, setting in as_dict(as_dict(part).get("properties")).items():
                values = as_list(as_dict(setting).get("enum"))
                if not any(isinstance(value, str) for value in values):
                    continue
                labels = as_dict(as_dict(setting).get(X_LABELS))
                if not labels:
                    bare.add(name)
                assert len(set(map(str, labels.values()))) == len(labels), name
    assert bare == NAMES


def test_a_choice_of_an_extension_keeps_its_own_values() -> None:
    assert labels_for("mode", ["wipe", "bounce"]) == {
        "wipe": "Wipe",
        "bounce": "Back and forth",
    }
    assert labels_for("mode", ["wipe", "explode"]) is None
    assert labels_for("no_such_setting", ["a"]) is None


async def test_the_labels_of_a_choice_name_each_value(v2_client: Client) -> None:
    labelled: set[str] = set()
    for item in await _get(v2_client, SCHEMAS):
        schema = as_dict(item["schema"])
        for part in (schema, *as_dict(schema.get("$defs")).values()):
            for name, setting in as_dict(as_dict(part).get("properties")).items():
                labels = as_dict(setting).get(X_LABELS)
                if labels is not None:
                    values = _choices(as_dict(setting))
                    assert set(as_dict(labels)) == values, f"{item['type']}.{name}"
                    labelled.add(name)
                    _check_choice_help(as_dict(setting))
    assert {
        "gradient_source",
        "transmission",
        "tempo_range",
        "mapping",
        "action",
    } <= labelled


async def test_v2_has_a_text_of_its_own_and_v1_keeps_its(v2_client: Client) -> None:
    [melbanks] = [
        item
        for item in await _get(v2_client, f"{SCHEMAS}/config")
        if item["type"] == "melbanks"
    ]
    samples = as_dict(as_dict(as_dict(melbanks["schema"])["properties"])["samples"])
    assert samples["title"] == "Bands"
    assert "description" in samples
    v1 = as_dict(as_dict(build_schemas()["melbanks"]["schema"])["properties"])
    assert v1["samples"] == {
        "default": 24,
        "maximum": 100,
        "minimum": 1,
        "title": "Samples",
        "type": "integer",
    }


async def test_titles_are_in_sentence_case_and_name_no_id(v2_client: Client) -> None:
    """A name that is written like a word, such as Snapcast, keeps its capital."""
    names = {"LedFx", "Nanoleaf", "Sendspin", "Snapcast"}
    titles = {
        str(as_dict(setting)["title"])
        for item in await _get(v2_client, SCHEMAS)
        for part in (
            item["schema"],
            *as_dict(as_dict(item["schema"]).get("$defs")).values(),
        )
        for setting in as_dict(as_dict(part).get("properties")).values()
        if "title" in as_dict(setting)
    }
    assert "Flip horizontal" in titles
    capital = {
        title
        for title in titles
        if any(w[:1].isupper() and w[1:].islower() for w in title.split()[1:])
        and names.isdisjoint(title.split())
    }
    assert not capital
    # An id that people compare with one that they see elsewhere.
    ids = {"Bridge ID", "Hardware ID"}
    assert {title for title in titles if title.endswith((" ID", " Id"))} == ids


@pytest.mark.parametrize(
    ("name", "title"),
    [
        ("flip_horizontal", "Flip horizontal"),
        ("ip_address", "IP address"),
        ("scene_id", "Scene"),
        ("virtual_ids", "Lights"),
        ("entry_ids", "Entries"),
        ("venue_ids", "Pads"),
        ("id", "ID"),
        ("fade_ms", "Fade (ms)"),
        ("decay_per_sec", "Decay per second"),
        ("grad_power", "Gradient power"),
        ("max_size_mb", "Max size (MB)"),
    ],
)
def test_a_setting_without_a_title_gets_a_plain_one(name: str, title: str) -> None:
    assert plain_title(name) == title


async def test_a_switch_that_does_nothing_is_hidden_in_v2_alone(
    v2_client: Client,
) -> None:
    texter = await (await v2_client.get("/api/v2/schemas/effect/texter2d")).json()
    assert "option_2" in texter["hidden"]
    assert "option_2" in texter["schema"]["properties"]  # a stored one still loads
    assert "option_2" not in Texter2d.HIDDEN_KEYS  # v1's


async def test_the_texts_of_a_form_are_in_a_persons_words(v2_client: Client) -> None:
    """They say light, as a person does, or a word that fits it and a device.
    v1 has its old texts."""
    api_words = re.compile(r"\b(virtuals?|null|instance|friendly)\b", re.IGNORECASE)
    in_forms: dict[str, dict[str, object]] = {}
    for item in await _get(v2_client, SCHEMAS):
        settings = as_dict(as_dict(item["schema"])["properties"])
        if item["type"] == "core":  # the rest has routes of its own
            shown = set(as_list(item["changeable"])) - set(as_list(item["advanced"]))
            settings = {name: settings[name] for name in settings if name in shown}
        for name, setting in settings.items():
            in_forms[f"{item['type']}.{name}"] = as_dict(setting)
    wrong = {
        name: text
        for name, setting in in_forms.items()
        for text in (str(setting.get("title")), str(setting.get("description")))
        if api_words.search(text)
    }
    assert wrong == {}
    of_a_light = {k: v for k, v in in_forms.items() if k.startswith("virtuals.")}
    assert "virtuals.name" in of_a_light
    for name, setting in of_a_light.items():
        assert "for the device" not in str(setting.get("description")), name


async def _settings_in_forms(client: Client) -> dict[str, dict[str, object]]:
    """Every setting that a form can show, also behind "advanced", by where it is."""
    shown: dict[str, dict[str, object]] = {}
    for item in await _get(client, SCHEMAS):
        settings = as_dict(as_dict(item["schema"])["properties"])
        hidden = set(as_list(item.get("hidden", [])))
        if item["kind"] == "config":  # the rest is what LedFx stores for itself
            hidden |= set(settings) - set(as_list(item["changeable"]))
        for name, setting in settings.items():
            if name not in hidden:
                shown[f"{item['kind']}/{item['type']}.{name}"] = as_dict(setting)
    return shown


async def test_every_setting_in_a_form_has_a_help_text(v2_client: Client) -> None:
    in_forms = await _settings_in_forms(v2_client)
    assert "effect/fire.speed" in in_forms
    assert "config/core.global_brightness" in in_forms
    assert [
        n for n, setting in in_forms.items() if not setting.get("description")
    ] == []


@pytest.mark.parametrize("setting", ["speed", "reactivity"])
async def test_a_setting_that_does_something_else_in_each_effect_says_what(
    v2_client: Client, setting: str
) -> None:
    """In each effect it moves something of its own."""
    effects_by_text: dict[object, list[str]] = {}
    for name, shown in (await _settings_in_forms(v2_client)).items():
        if name.startswith("effect/") and name.endswith(f".{setting}"):
            effects_by_text.setdefault(shown["description"], []).append(name)
    assert len(effects_by_text) > 5
    shared = [names for names in effects_by_text.values() if len(names) > 1]
    the_same = [["effect/scan.speed", "effect/scan_and_flare.speed"]]
    assert shared == (the_same if setting == "speed" else [])


# From 0 to 1, or a part of that, and still no share of anything.
_PLAIN_NUMBERS = {
    "effect/melt_and_sparkle.strobe_rate",
    "effect/plasma2d.density_vertical",
    "effect/plasma2d.lower",
    "effect/plasma2d.radius",
    "effect/plasma2d.twist",
    "effect/radial.rotation",
    "effect/radial.spin",
    "effect/radial.star",
    "effect/texter2d.value_option_1",
}


async def test_a_share_is_shown_as_a_percentage(v2_client: Client) -> None:
    """A new setting from 0 to 1 is a share, a speed, a time, or in the list above."""
    in_forms = await _settings_in_forms(v2_client)
    up_to_1 = {
        name: setting
        for name, setting in in_forms.items()
        if setting.get("type") == "number"
        and isinstance(maximum := setting.get("maximum"), (int, float))
        and maximum <= 1
    }
    marked = {name for name, setting in in_forms.items() if X_PERCENT_OF in setting}
    plain = {
        name
        for name, setting in up_to_1.items()
        if name not in marked
        and not re.search(r"speed|\(seconds\)", str(setting["title"]), re.IGNORECASE)
    }
    assert plain == _PLAIN_NUMBERS
    assert in_forms["config/core.global_brightness"][X_PERCENT_OF] == 1
    assert in_forms["effect/spotlight.spot_width"][X_PERCENT_OF] == 100
    # The unit stands behind the number, so not in the name too.
    assert [name for name in marked if "%)" in str(in_forms[name]["title"])] == []


async def test_every_time_in_a_form_says_its_unit(v2_client: Client) -> None:
    a_time = re.compile(r"_(time|duration|period|delay|timeout|interval|secs|ms)$")
    unit = re.compile(r"\b(seconds|secs|ms)\b", re.IGNORECASE)
    times = {
        name: f"{setting.get('title')} {setting.get('description')}"
        for name, setting in (await _settings_in_forms(v2_client)).items()
        if a_time.search(name) and setting.get("type") in ("number", "integer")
    }
    assert "effect/bleep.scroll_time" in times
    assert [name for name, text in times.items() if not unit.search(text)] == []


async def test_the_switch_of_the_silence_scene_leads_its_settings(
    v2_client: Client,
) -> None:
    [core] = [
        item
        for item in await _get(v2_client, f"{SCHEMAS}/config")
        if item["type"] == "core"
    ]
    silence = as_dict(as_dict(as_dict(core["schema"])["$defs"])["SilenceSceneSettings"])
    leading = [
        name
        for name, setting in as_dict(silence["properties"]).items()
        if as_dict(setting).get(X_LEADS)
    ]
    assert leading == ["enabled"]


async def test_a_setting_says_when_it_is_required(v2_client: Client) -> None:
    [e131] = [
        d for d in await _get(v2_client, f"{SCHEMAS}/device") if d["type"] == "e131"
    ]
    schema = as_dict(e131["schema"])
    assert {key: schema[key] for key in _E131_CONDITION} == _E131_CONDITION
    # In JSON Schema's own words only.
    assert X_REQUIRED_WHEN not in json.dumps([schema, build_standalone_spec()])


async def test_uses_melbank_range_is_what_v1_says(v2_client: Client) -> None:
    listed = await _get(v2_client, f"{SCHEMAS}/effect")
    v1 = build_schemas()["effects"]
    uses = {effect["type"]: effect["uses_melbank_range"] for effect in listed}
    assert uses == {t: entry["uses_melbank_range"] for t, entry in v1.items()}
    assert set(uses.values()) == {True, False}


@cache
def _reads_rows(module: str) -> bool:
    """Whether the module's code reads .rows of anything but self, such as
    self._virtual.config.rows. A self.rows is a copy of one read before."""
    source = inspect.getsource(sys.modules[module])
    return any(
        isinstance(node, ast.Attribute)
        and node.attr == "rows"
        and not (isinstance(node.value, ast.Name) and node.value.id == "self")
        for node in ast.walk(ast.parse(source))
    )


def test_uses_rows_is_true_of_the_effects_that_read_them() -> None:
    """Set USES_ROWS on an effect that this names. It sees a read in the module of
    the effect or of a base class, not one in a helper from elsewhere."""
    effects = registered(Effect)
    reads_rows = {
        type_id
        for type_id, effect in effects.items()
        if any(
            _reads_rows(base.__module__)
            for base in effect.__mro__
            if base.__module__.startswith("ledfx.effects")
        )
    }
    flagged = {type_id for type_id, effect in effects.items() if effect.USES_ROWS}
    assert flagged == reads_rows
    assert {"blender", "number", "texter2d"} <= flagged
    assert flagged.isdisjoint({"bands", "bands_matrix", "blocks", "equalizer"})


async def test_mqtt_needs_a_topic(v2_client: Client) -> None:
    """v1's default is an empty one, which a request of v2 can't send."""
    schema = (await _get_one(v2_client, "integration/mqtt"))["schema"]
    topic = as_dict(as_dict(as_dict(schema)["properties"])["topic"])
    assert as_dict(schema)["required"] == ["topic"]
    assert "default" not in topic
    assert topic["examples"] == ["ledfx"]
    assert "Left empty" not in str(topic["description"])

    v1_schema = as_dict(as_dict(build_schemas()["integrations"])["mqtt"])["schema"]
    v1_topic = as_dict(as_dict(as_dict(v1_schema)["properties"])["topic"])
    assert v1_topic.keys() == {"default", "description", "title", "type"}
    assert v1_topic["default"] == ""

    components = as_dict(as_dict(build_standalone_spec()["components"])["schemas"])
    body = as_dict(as_dict(components["IntegrationConfig_mqtt"])["properties"])
    assert as_dict(body["topic"])["examples"] == ["ledfx"]


class Unnamed(Device.Config):
    name: str = ""


async def test_a_device_needs_what_its_default_leaves_empty(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As an integration does: a request can't send an empty name."""

    @Device.no_registration
    class Homemade(Device):
        Config = Unnamed

    monkeypatch.setitem(Device.registry(), "homemade", Homemade)
    schema = as_dict((await _get_one(v2_client, "device/homemade"))["schema"])
    assert as_list(schema["required"]) == ["name"]
    assert "default" not in as_dict(as_dict(schema["properties"])["name"])


def test_every_integration_says_what_people_get_from_it() -> None:
    integrations = registered(Integration)
    titles = [integration.TITLE for integration in integrations.values()]
    assert all(titles)
    assert len(set(titles)) == len(titles)
    for type_id, integration in integrations.items():
        assert integration.SUMMARY.endswith("."), type_id
        assert integration.SUMMARY.count(".") == 1, type_id
        assert integration.WORKS_BY_ITSELF, type_id


async def test_discoverable_is_true_of_the_devices_that_have_a_search(
    v2_client: Client,
) -> None:
    devices = await _get(v2_client, f"{SCHEMAS}/device")
    discoverable = {device["type"] for device in devices if device["discoverable"]}
    builtins, _extensions = discover_routers()
    searches = {
        spec.path.removeprefix("/discovery/")
        for router in builtins
        for spec in router.routes
        if spec.path.startswith("/discovery/")
    }
    assert discoverable == searches - {
        "sendspin",
        "mqtt",
        "music-assistant",
    }  # these are no devices
    # GET /hubs/{hub_id}/available-devices lists these.
    assert "openrgb" not in discoverable
    assert "wled" in discoverable
    assert "e131" not in discoverable


async def test_an_integration_says_which_search_finds_what_it_connects_to(
    v2_client: Client,
) -> None:
    integrations = await _get(v2_client, f"{SCHEMAS}/integration")
    searches = {i["type"]: i["discoverable_with"] for i in integrations}
    assert {t: search for t, search in searches.items() if search is not None} == {
        "mqtt": "mqtt",
        "mqtt_hass": "mqtt",
        "music_assistant": "music-assistant",
    }
    paths = as_dict(build_standalone_spec()["paths"])
    for search in set(searches.values()) - {None}:
        assert f"/api/v2/discovery/{search}" in paths


async def test_each_help_ends_as_a_sentence(v2_client: Client) -> None:
    for item in await _get(v2_client, SCHEMAS):
        settings = as_dict(as_dict(item["schema"])["properties"])
        for name in set(settings) - set(as_list(item.get("hidden", []))):
            help_text = str(as_dict(settings[name]).get("description", "."))
            assert help_text.endswith((".", "?", "…")), f"{item['type']}: {name}"


async def test_an_address_and_a_port_look_the_same_everywhere(
    v2_client: Client,
) -> None:
    """For whoever has filled in one thing, the next one looks familiar."""
    titles: dict[str, set[object]] = {"address": set(), "port": set()}
    in_sight = set()
    for kind in ("device", "integration", "hub", "audio_server"):
        for item in await _get(v2_client, f"{SCHEMAS}/{kind}"):
            settings = as_dict(as_dict(item["schema"])["properties"])
            for name, setting in settings.items():
                if name in ("ip_address", "address", "host", "server_url"):
                    titles["address"].add(as_dict(setting)["title"])
                if name == "port":
                    titles["port"].add(as_dict(setting)["title"])
                    assert "listen" in str(as_dict(setting)["description"])
                    if name not in as_list(item["advanced"]):
                        in_sight.add(item["type"])
    assert titles == {"address": {"Address"}, "port": {"Port"}}
    # No port is usual for OSC: each program has its own.
    assert in_sight == {"osc"}


# What somebody has to say before the first light, or can only say then. A new setting
# belongs under Advanced, unless the light stays dark without it (ui/docs/design.md).
AT_ONCE = {"name", "icon_name", "ip_address", "pixel_count", "create_segments"}
ALSO_AT_ONCE = {
    # Wired to this computer: nothing else can set the order of the colors.
    "adalight": {"com_port", "baudrate", "color_order"},
    "rpi_ws281x": {"gpio_pin", "color_order", "white_mode"},
    "spi_ws281x": {"spi_bus", "color_order", "white_mode"},
    "artnet": {"universe"},
    "e131": {"transmission", "universe"},
    "hue": {"group_name"},
    "launchpad": {"rows"},
    "nanoleaf": {"auth_token"},  # its help says how to get one
    "openrgb": {"openrgb_id"},
    "osc": {"port", "send_type", "starting_addr", "path"},  # no program is like another
    "twinkly_squares": {"panel_count"},
    "udp": {"udp_packet_type"},  # the device has to support it
}


async def _device_forms(client: Client) -> dict[str, tuple[list[str], list[str]]]:
    """The settings that the form of each device type shows at once, and those under
    Advanced, in the order of the schema."""
    forms = {}
    for item in await _get(client, f"{SCHEMAS}/device"):
        names = list(as_dict(as_dict(item["schema"])["properties"]))
        advanced = [str(name) for name in as_list(item["advanced"])]
        hidden = as_list(item["hidden"])
        at_once = [name for name in names if name not in (*advanced, *hidden)]
        assert [name for name in names if name in advanced] == advanced, item["type"]
        forms[str(item["type"])] = (at_once, advanced)
    return forms


async def test_a_device_shows_at_once_only_what_the_first_light_needs(
    v2_client: Client,
) -> None:
    forms = await _device_forms(v2_client)
    also = {type_id: set(at_once) - AT_ONCE for type_id, (at_once, _) in forms.items()}
    assert {type_id: names for type_id, names in also.items() if names} == ALSO_AT_ONCE
    for type_id, (_, advanced) in forms.items():
        assert not AT_ONCE & set(advanced), type_id


def test_every_setting_of_a_device_has_a_help_text_of_its_own() -> None:
    """Without one, v2 would show the description that v1 has, for programmers. A choice
    has a line under each value, unless the values are names or numbers."""
    for type_id, device in registered(Device).items():
        model = device.config_model()
        shown = in_forms(model)
        settings = as_dict(export_schema(model, api="v2")["properties"])
        for name, setting in settings.items():
            assert name in shown and shown[name].help, f"{type_id}.{name}"
            values = as_list(as_dict(setting).get("enum"))
            if name in NAMES or not any(isinstance(value, str) for value in values):
                continue
            lines = as_dict(as_dict(setting).get(X_CHOICE_HELP))
            assert set(lines) == set(values), f"{type_id}.{name}"


async def test_every_device_type_has_its_settings_in_the_same_order(
    v2_client: Client,
) -> None:
    """Of two settings, the same one comes first in every type that has both."""
    same = {"color_order": "rgb_order"}  # one setting with two keys
    first_in: dict[tuple[str, str], str] = {}
    for type_id, form in (await _device_forms(v2_client)).items():
        assert form[0][:2] == ["name", "icon_name"], type_id
        for names in form:
            for before, after in combinations([same.get(n, n) for n in names], 2):
                first_in.setdefault((before, after), type_id)
                other = first_in.get((after, before))
                assert other is None, f"{before} and {after}: {type_id}, not as {other}"


async def test_making_lights_of_the_parts_is_asked_in_a_persons_words(
    v2_client: Client,
) -> None:
    titles = {}
    for type_id in ("launchpad", "openrgb", "wled"):
        schema = as_dict((await _get_one(v2_client, f"device/{type_id}"))["schema"])
        setting = as_dict(as_dict(schema["properties"])["create_segments"])
        titles[type_id] = setting["title"]
        assert str(setting["description"]).startswith("Only when you add")
    assert titles == {
        "launchpad": "Also make a light for each group of pads",
        "openrgb": "Also make a light for each zone",
        "wled": "Also make a light for each segment",
    }


# LedFx can't ask such a device how many LEDs or segments it has.
TELL_NO_LED_COUNT = (
    "adalight",
    "artnet",
    "ddp",
    "dummy",
    "e131",
    "govee",
    "open_pixel_control",
    "rpi_ws281x",
    "spi_ws281x",
    "udp",
)


async def test_a_device_type_says_what_to_ask_when_adding_one(
    v2_client: Client,
) -> None:
    devices = await _get(v2_client, f"{SCHEMAS}/device")
    asks = {d["type"]: d["ask_when_adding"] for d in devices if d["ask_when_adding"]}
    assert asks == {
        **{type_id: ["pixel_count"] for type_id in TELL_NO_LED_COUNT},
        "launchpad": ["create_segments"],
        "openrgb": ["create_segments"],
        "wled": ["create_segments"],
    }


async def test_what_a_device_does_not_tell_has_to_be_filled_in(
    v2_client: Client,
) -> None:
    """With a default beside it, a form would be sent with a number that nobody
    looked at."""
    asked: dict[str, tuple[str, ...]] = {}
    for item in await _get(v2_client, f"{SCHEMAS}/device"):
        type_id = str(item["type"])
        schema = as_dict(item["schema"])
        for name in registered(Device)[type_id].NOT_TOLD:
            asked[type_id] = (*asked.get(type_id, ()), name)
            assert name in as_list(schema["required"]), type_id
            assert "default" not in as_dict(as_dict(schema["properties"])[name])
            assert name in as_list(item["ask_when_adding"]), type_id
    assert asked == dict.fromkeys(TELL_NO_LED_COUNT, ("pixel_count",))


def test_what_only_counts_when_a_device_is_added_is_a_setting_it_has() -> None:
    """Every type that can make virtuals of its parts asks whether it should."""
    for type_id, device in registered(Device).items():
        settings = device.config_model().model_fields
        has_the_setting = "create_segments" in settings
        assert ("create_segments" in device.ONLY_COUNT_WHEN_ADDED) == has_the_setting, (
            type_id
        )
        assert set(device.ONLY_COUNT_WHEN_ADDED) <= set(settings), type_id


async def test_other_kinds_say_what_a_form_needs(v2_client: Client) -> None:
    def named(item: dict[str, object]) -> dict[str, object]:
        return {key: value for key, value in item.items() if key != "schema"}

    devices = {d["type"]: named(d) for d in await _get(v2_client, f"{SCHEMAS}/device")}
    assert devices["e131"] == {
        "kind": "device",
        "type": "e131",
        "name": "E1.31 (sACN)",
        "summary": ANY,
        "advanced": [
            "rgb_order",
            "white_mode",
            "refresh_rate",
            "center_offset",
            "universe_size",
            "channel_offset",
            "pre_amble",
            "post_amble",
            "pixels_per_device",
            "packet_priority",
        ],
        "hidden": [],
        "secret": [],
        "discoverable": False,
        "found_by_itself": False,
        "has_to_be_on": None,
        "ask_when_adding": ["pixel_count"],
        "hub_type": None,
    }
    assert {t: d["hub_type"] for t, d in devices.items() if d["hub_type"]} == {
        "hue": "hue",
        "openrgb": "openrgb",
    }
    assert {type for type, item in devices.items() if item["found_by_itself"]} == {
        "artnet",
        "govee",
        "hue",
        "launchpad",
        "lifx",
        "nanoleaf",
        "openrgb",
        "twinkly_squares",
        "wled",
        "zengee",
    }
    assert "SDK server" in str(devices["openrgb"]["has_to_be_on"])
    integrations = await _get(v2_client, f"{SCHEMAS}/integration")
    [mqtt] = [item for item in integrations if item["type"] == "mqtt"]
    assert named(mqtt) == {
        "kind": "integration",
        "type": "mqtt",
        "name": "MQTT",
        "summary": ANY,
        "can_add": True,
        "beta": True,
        "discoverable_with": "mqtt",
        "advanced": ["name", "port"],
        "hidden": [],
        "secret": ["password"],
    }
    others = {item["type"]: (item["name"], item["can_add"]) for item in integrations}
    assert others["mqtt_hass"] == ("Home Assistant", True)
    assert others["spotify"] == ("Spotify", True)
    restart = {
        item["type"]: item["restart"]
        for item in await _get(v2_client, f"{SCHEMAS}/config")
    }
    assert restart == {
        "audio": [],
        "melbanks": [],
        # core's melbank_collection needs a restart, so every setting in it does.
        "melbank_collection": ["name", "min_frequency", "max_frequency"],
        "wled_preferences": [],
        "virtuals": [],
        "core": sorted(RESTART_FIELDS),
    }


async def test_a_hub_has_its_form_and_the_words_for_it(v2_client: Client) -> None:
    listed = await _get(v2_client, f"{SCHEMAS}/hub")
    settings = {
        str(item["type"]): as_dict(as_dict(item.pop("schema"))["properties"])
        for item in listed
    }
    assert {name: list(each) for name, each in settings.items()} == {
        "hue": ["name", "address"],
        "openrgb": ["name", "address", "port"],
    }
    assert as_dict(settings["openrgb"]["port"])["default"] == 6742
    for each in settings.values():  # as PATCH takes it: a name can't be null
        assert as_dict(each["name"])["type"] == "string"
        assert "default" not in as_dict(each["name"])
    assert [
        (item["name"], item["word"], item["can_add"], item["advanced"])
        for item in listed
    ] == [
        ("Philips Hue bridge", "bridge", False, []),
        ("OpenRGB server", "server", True, ["port"]),
    ]
    assert [item["changeable"] for item in listed] == [
        list(s) for s in settings.values()
    ]
    assert "entertainment area" in str(listed[0]["nothing_behind"])


async def test_an_audio_server_has_the_form_that_adds_it(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.sendspin.SENDSPIN_AVAILABLE", True)
    listed = await _get(v2_client, f"{SCHEMAS}/audio_server")
    schemas = [as_dict(item.pop("schema")) for item in listed]
    assert listed == [
        {
            "kind": "audio_server",
            "type": "sendspin",
            "name": "Sendspin",
            "summary": "Plays what Music Assistant or another Sendspin server plays.",
            "advanced": ["client_name"],
            "changeable": ["name", "server_url", "client_name"],
            "secret_parts": ["server_url"],
        },
        {
            "kind": "audio_server",
            "type": "snapcast",
            "name": "Snapcast",
            "summary": "Plays what a Snapserver plays in several rooms at once.",
            "advanced": ["port", "client_name"],
            "changeable": ["name", "host", "port", "client_name"],
            "secret_parts": [],
        },
    ]
    settings = [as_dict(schema["properties"]) for schema in schemas]
    assert [list(each) for each in settings] == [
        ["name", "server_url", "client_name"],
        ["name", "host", "port", "client_name"],
    ]
    assert [schema["required"] for schema in schemas] == [
        ["name", "server_url"],
        ["name", "host"],
    ]
    sendspin, snapcast = settings
    assert as_dict(sendspin["server_url"])["title"] == "Address"
    assert as_dict(snapcast["port"])["default"] == 1704


@pytest.mark.parametrize(
    ("server", "routes"),
    [
        (
            {"name": "Kitchen", "server_url": "ws://192.0.2.7:8927/sendspin"},
            "sendspin-servers",
        ),
        ({"name": "Kitchen", "host": "192.0.2.7"}, "snapcast-servers"),
    ],
)
async def test_an_audio_servers_form_has_what_its_routes_take(
    v2_client: Client,
    monkeypatch: pytest.MonkeyPatch,
    server: dict[str, str],
    routes: str,
) -> None:
    monkeypatch.setattr("ledfx.sendspin.SENDSPIN_AVAILABLE", True)
    [form] = [
        item
        for item in await _get(v2_client, f"{SCHEMAS}/audio_server")
        if f"{item['type']}-servers" == routes
    ]
    assert as_dict(form["schema"])["required"] == list(server)
    added = await v2_client.post(f"/api/v2/{routes}", json=server)
    assert added.status == 201, await added.text()
    shown = await added.json()
    kitchen = f"/api/v2/{routes}/{shown['id']}"
    for setting in as_dict(as_dict(form["schema"])["properties"]):
        change = {setting: shown.get(setting, "Bath")}
        status = (await v2_client.patch(kitchen, json=change)).status
        assert status == (200 if setting in as_list(form["changeable"]) else 422)


@pytest.mark.parametrize(
    ("url", "fits"),
    [
        ("ws://music.local", True),
        ("WSS://me:hunter2@music.local:8927/sendspin?token=x", True),
        ("music.local:8927", False),
        ("http://music.local", False),
        ("ws://music.local/a b", False),
        ("ws://", False),
    ],
)
async def test_the_sendspin_form_knows_a_good_address(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch, url: str, fits: bool
) -> None:
    monkeypatch.setattr("ledfx.sendspin.SENDSPIN_AVAILABLE", True)
    form = (await _get(v2_client, f"{SCHEMAS}/audio_server"))[0]
    address = as_dict(as_dict(as_dict(form["schema"])["properties"])["server_url"])
    assert bool(re.search(str(address["pattern"]), url)) == fits
    server = {"name": "Kitchen", "server_url": url}
    added = await v2_client.post("/api/v2/sendspin-servers", json=server)
    assert added.status == (201 if fits else 422), await added.text()


async def test_there_is_no_sendspin_form_where_ledfx_cant_use_it(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.sendspin.SENDSPIN_AVAILABLE", False)
    listed = await _get(v2_client, f"{SCHEMAS}/audio_server")
    assert [item["type"] for item in listed] == ["snapcast"]
    await expect_problem(
        await v2_client.get(f"{SCHEMAS}/audio_server/sendspin"), 404, "not-found"
    )


async def test_secret_names_the_passwords_and_tokens(v2_client: Client) -> None:
    named = {
        item["type"]: item["secret"]
        for kind in ("device", "integration")
        for item in await _get(v2_client, f"{SCHEMAS}/{kind}")
        if item["secret"]
    }
    assert named == {
        "nanoleaf": ["auth_token"],
        "mqtt": ["password"],
        "mqtt_hass": ["password"],
        "music_assistant": ["token"],
    }


async def test_now_playing_has_a_form_for_each_part(v2_client: Client) -> None:
    parts = {
        item["type"]: item for item in await _get(v2_client, f"{SCHEMAS}/now_playing")
    }
    told = {
        name: (item["name"], item["effect_id"], item["uses_rows"], item["advanced"])
        for name, item in parts.items()
    }
    assert told == {
        "gradient": ("Gradient", None, False, []),
        "track_text": ("Track text", "texter2d", True, []),
        "album_art": ("Album art", "imagespin", True, []),
    }


async def test_the_now_playing_forms_have_the_limits_and_defaults(
    v2_client: Client,
) -> None:
    forms = {
        str(item["type"]): as_dict(item["schema"])
        for item in await _get(v2_client, f"{SCHEMAS}/now_playing")
    }
    settings = {name: as_dict(form["properties"]) for name, form in forms.items()}
    defaults = {
        name: {key: as_dict(setting)["default"] for key, setting in part.items()}
        for name, part in settings.items()
    }
    shown = NowPlayingSettings.of(NowPlayingConfig())
    assert defaults == shown.model_dump(mode="json")
    assert not any("required" in form for form in forms.values())
    for part in settings.values():
        assert as_dict(part["enabled"])[X_LEADS] is True
        assert all("description" in as_dict(setting) for setting in part.values())

    for name in ("track_text", "album_art"):
        duration = as_dict(settings[name]["duration_s"])
        assert (duration["minimum"], duration["maximum"]) == (0, 60)
        lights = as_dict(settings[name]["virtual_ids"])
        assert (lights["type"], lights["maxItems"]) == ("array", 1024)
    some, every = as_list(as_dict(settings["gradient"]["virtual_ids"])["anyOf"])
    assert (as_dict(some)["minItems"], every) == (1, {"type": "null"})
    assert set(as_dict(as_dict(settings["gradient"]["variant"])[X_LABELS])) == {
        "led_safe",
        "led_punchy",
        "led_max",
    }
    preset_id = as_dict(settings["track_text"]["preset_id"])
    assert preset_id["x-ledfx-enum-source"] == "presets"


async def test_changeable_names_what_patch_config_takes(v2_client: Client) -> None:
    sections = {
        item["type"]: item for item in await _get(v2_client, f"{SCHEMAS}/config")
    }
    changeable = {
        name: set(as_list(item["changeable"])) for name, item in sections.items()
    }

    assert changeable["audio"] == {*PERMITTED_KEYS["audio"], "audio_device_id"} - {
        "audio_device"
    }
    assert changeable["melbanks"] == set(PERMITTED_KEYS["melbanks"])
    assert changeable["melbank_collection"] == set(MelbankConfig.model_fields)
    assert changeable["core"] == {
        *PERMITTED_KEYS["core"],
        "audio",
        "melbanks",
        "silence_scene",
    } - set(V1_ONLY_SETTINGS)
    core_settings = as_dict(as_dict(sections["core"]["schema"])["properties"])
    assert "now_playing_enabled" not in core_settings  # local_players of /now-playing
    # Virtuals have routes of their own, and nothing reads the WLED preferences.
    assert changeable["virtuals"] == changeable["wled_preferences"] == set()
    for name, item in sections.items():
        assert changeable[name] <= set(
            as_dict(as_dict(item["schema"])["properties"])
        ), name


@pytest.mark.parametrize("kind", get_args(SchemaKind))
def test_the_spec_says_that_kind_is_always_sent(kind: str) -> None:
    components = as_dict(as_dict(build_standalone_spec()["components"])["schemas"])
    schema = as_dict(components[f"{kind.title().replace('_', '')}Schema"])
    assert "kind" in as_list(schema["required"])


def test_a_patch_says_what_the_value_default_is() -> None:
    """It has no default, but still says what the value "default" means."""
    openapi = Path(__file__).parents[2] / "openapi" / "ledfx-v2.json"
    spec = as_dict(json.loads(openapi.read_text(encoding="utf-8")))
    parts = as_dict(as_dict(spec["components"])["schemas"])
    audio = as_dict(as_dict(parts["AudioSettingsUpdatePartial"])["properties"])
    method = as_dict(audio["tempo_method"])
    assert "default" not in method
    assert "default" in as_dict(method[X_LABELS])
    assert "default" in as_dict(method[X_CHOICE_HELP])


async def test_settings_that_people_did_not_get_say_what_they_do(
    v2_client: Client,
) -> None:
    """Each has a name or a help that v1 doesn't: #2950."""
    not_understood = {
        "effect/bands": ["gradient_roll", "gradient_roll_bass", "band_count"],
        "effect/blocks": ["block_count", "flip", "mirror", "background_brightness"],
        "effect/power": ["mirror"],  # it has the setting anew
        "effect/drop_pulse": ["riser_floor", "surge", "drop_hit_s"],
        "effect/fire": ["fix_hues"],
        "config/audio": ["tempo_method", "pitch_method", "min_volume", "delay_ms"],
        "config/virtuals": ["max_brightness", "center_offset"],
        "device/ddp": ["pixel_count", "refresh_rate", "center_offset"],
        "device/wled": ["sync_mode"],
        "device/nanoleaf": ["sync_mode"],
        "device/udp": ["timeout"],
    }
    v1 = build_schemas()
    for path, names in not_understood.items():
        kind, type_id = path.split("/")
        in_v1 = v1[type_id] if kind == "config" else v1[f"{kind}s"][type_id]
        before = as_dict(as_dict(in_v1["schema"])["properties"])
        now = as_dict(
            as_dict((await _get_one(v2_client, path))["schema"])["properties"]
        )
        for name in names:
            old, new = as_dict(before[name]), as_dict(now[name])
            assert new["description"], (path, name)
            assert new["description"] != old.get("description"), (path, name)


async def test_forms_leave_out_the_timeout_of_a_wled(v2_client: Client) -> None:
    """Nothing uses it. That of a UDP device is sent to it."""
    wled = await _get_one(v2_client, "device/wled")
    assert wled["hidden"] == ["timeout"]
    assert "timeout" in as_dict(as_dict(wled["schema"])["properties"])
    assert (await _get_one(v2_client, "device/udp"))["hidden"] == []


async def test_forms_leave_out_settings_that_change_nothing(v2_client: Client) -> None:
    """v1 shows them as before, and requests still take them."""
    v1 = build_schemas()
    concentric = await _get_one(v2_client, "effect/concentric")
    assert "background_mode" in as_list(concentric["hidden"])
    assert "background_mode" in as_dict(as_dict(concentric["schema"])["properties"])
    in_v1 = as_dict(v1["effects"]["concentric"])
    assert "background_mode" not in as_list(in_v1["hidden_keys"])
    # The others that show it draw on a background.
    bleep = await _get_one(v2_client, "effect/bleep")
    assert "background_mode" not in as_list(bleep["hidden"])

    melbanks = await _get_one(v2_client, "config/melbanks")
    assert melbanks["hidden"] == ["min_frequency"]
    assert "min_frequency" in as_list(melbanks["changeable"])


def test_every_device_type_has_a_name_of_its_own() -> None:
    names = [device.NAME for device in registered(Device).values()]
    assert all(names)
    assert len(set(names)) == len(names)


def test_every_device_type_says_what_it_is_for() -> None:
    summaries = {t: device.SUMMARY for t, device in registered(Device).items()}
    assert len(set(summaries.values())) == len(summaries)
    for type_id, summary in summaries.items():
        assert summary is not None, type_id
        assert summary.endswith("."), type_id
        assert summary.count(".") == 1, type_id
        assert len(summary) < 80, type_id
        assert "virtual" not in summary.lower(), type_id


def test_effects_that_flash_a_whole_light_say_that_it_can_harm() -> None:
    assert {
        type_id
        for type_id, effect in registered(Effect).items()
        if (EffectSchema.of(type_id, effect).summary or "").endswith(FLASHING_NOTE)
    } == {
        "drop_pulse",
        "filter",
        "hierarchy",
        "magnitude",
        "melt_and_sparkle",
        "metro",
        "rain",
        "random_flash",
        "real_strobe",
        "spotlight",
        "strobe",
    }


def test_every_effect_type_says_what_it_shows_and_follows() -> None:
    effects = registered(Effect)
    summaries = {
        t: (effect.SUMMARY or "").removesuffix(f" {FLASHING_NOTE}")
        for t, effect in effects.items()
    }
    assert len(set(summaries.values())) == len(summaries)
    follows_nothing = set()
    for type_id, summary in summaries.items():
        assert summary is not None, type_id
        assert summary.endswith("."), type_id
        assert summary.count(".") == 1, type_id
        assert len(summary) <= 110, type_id
        assert "virtual" not in summary.lower(), type_id
        assert re.search("beat|bass|volume|loud|note|sound|music", summary), type_id
        if summary.endswith(", whatever the music does."):
            follows_nothing.add(type_id)
    hear_nothing = {
        type_id
        for type_id, effect in effects.items()
        if not issubclass(effect, AudioReactiveEffect)
    }
    assert hear_nothing == {
        "another_light",
        "blender",
        "fade",
        "gradient",
        "pixels",
        "rainbow",
        "random_flash",
        "single_color",
    }
    # These hear nothing themselves, but show what does.
    show_others = {"another_light", "blender"}
    # Told of the sound, and do nothing with it.
    others = {"clone", "gifplayer", "metro"}
    assert follows_nothing == hear_nothing - show_others | others


async def test_another_light_is_only_a_part(v2_client: Client) -> None:
    """Whoever offers the effects for a light, as Home Assistant's integration does,
    has them from GET /schemas/effect."""
    assert "another_light" not in {
        effect["type"] for effect in await _get(v2_client, f"{SCHEMAS}/effect")
    }
    [schema] = await _get(v2_client, f"{SCHEMAS}/effect_part")
    assert schema["type"] == "another_light"
    assert schema["search_words"] == ["copy", "mirror", "strip", "virtual"]
    settings = as_dict(as_dict(schema["schema"])["properties"])
    hidden = schema["hidden"]
    assert isinstance(hidden, list)
    assert settings.keys() - set(hidden) == {"virtual_id", "fit"}
    assert "another_light" not in as_dict(build_schemas()["effects"])


def test_every_effect_type_has_other_words_to_find_it_by() -> None:
    for type_id, effect in registered(Effect).items():
        words = effect.SEARCH_WORDS
        assert len(words) >= 3, type_id
        assert len(set(words)) == len(words), type_id
        found_anyway = f"{effect.NAME} {effect.SUMMARY}".lower()
        for word in words:
            assert word == word.lower().strip(), type_id
            assert word not in found_anyway, (type_id, word)


@pytest.mark.parametrize(
    ("word", "effect"),
    [("photo", "imagespin"), ("picture", "imagespin"), ("beat", "strobe")],
)
def test_what_people_looked_for_is_found(word: str, effect: str) -> None:
    schema = EffectSchema.of(effect, registered(Effect)[effect])
    assert word in f"{schema.name} {schema.summary} {schema.search_words}"


def test_an_effect_type_of_an_extension_needs_no_summary() -> None:
    @Effect.no_registration
    class Silent(Effect):
        NAME = "Silent"
        CATEGORY = "Classic"

    schema = EffectSchema.of("silent", Silent)
    assert (schema.summary, schema.search_words) == (None, [])


def test_a_device_type_without_a_name_goes_by_its_type() -> None:
    """Such as one of an extension, which doesn't say what it is for either."""

    @Device.no_registration
    class Nameless(Device):
        pass

    schema = DeviceSchema.of("nameless", Nameless)
    assert (schema.name, schema.summary) == ("nameless", None)


async def test_unknown_types_and_kinds(v2_client: Client) -> None:
    body = await expect_problem(
        await v2_client.get(f"{SCHEMAS}/effect/nope"), 404, "not-found"
    )
    assert body["detail"] == "Schema 'effect/nope' not found"
    # A type of another kind.
    await expect_problem(
        await v2_client.get(f"{SCHEMAS}/device/rainbow"), 404, "not-found"
    )
    refused = await expect_problem(
        await v2_client.get(f"{SCHEMAS}/effects"), 422, "validation"
    )
    assert refused["errors"][0]["loc"] == ["path", "kind"]


@pytest.mark.parametrize("path", ["", "/effect", "/effect/rainbow"])
async def test_an_etag_saves_sending_it_again(v2_client: Client, path: str) -> None:
    first = await v2_client.get(SCHEMAS + path)
    etag = first.headers["ETag"]
    assert etag == f'W/"{hashlib.sha256(await first.read()).hexdigest()}"'
    again = await v2_client.get(SCHEMAS + path, headers={"If-None-Match": etag})
    assert (again.status, await again.read()) == (304, b"")
    assert again.headers["ETag"] == etag
    stale = await v2_client.get(SCHEMAS + path, headers={"If-None-Match": '"old"'})
    assert (stale.status, await stale.read()) == (200, await first.read())


async def test_the_form_of_silence_scene_has_what_a_patch_takes(
    v2_client: Client,
) -> None:
    (core,) = [
        s for s in await _get(v2_client, f"{SCHEMAS}/config") if s["type"] == "core"
    ]
    schema = as_dict(core["schema"])
    setting = as_dict(as_dict(schema["properties"])["silence_scene"])
    definitions = as_dict(schema["$defs"])
    shown = as_dict(definitions[str(setting["$ref"]).rsplit("/", 1)[-1]])
    action = as_dict(as_dict(shown["properties"])["action"])

    assert set(as_dict(shown["properties"])) == {"enabled", "timeout_s", "action"}
    assert setting["default"] == {
        "enabled": False,
        "timeout_s": 5.0,
        "action": {"type": "dark"},
    }
    refs = [f"#/$defs/{name}" for name in SILENCE_ACTIONS]
    assert action["oneOf"] == [{"$ref": ref} for ref in refs]
    assert action["discriminator"] == {
        "propertyName": "type",
        "mapping": dict(zip(("scene", "dark", "let_go"), refs, strict=True)),
    }
    assert set(SILENCE_ACTIONS) < set(definitions)
    assert "SilenceSceneConfig" not in definitions
