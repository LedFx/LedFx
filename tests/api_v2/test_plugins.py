"""The v2 plugin variants, over every registered plugin."""

import json
import os
import subprocess
import sys
from typing import get_args

import pytest
from annotated_types import MaxLen
from jsonschema import Draft202012Validator
from pydantic import BaseModel, TypeAdapter, ValidationError

from ledfx.api.v2.core.registry import build_standalone_spec
from ledfx.api.v2.models.plugins import (
    MAX_TEXT,
    EffectConfigBody,
    PluginKind,
    UnknownPlugin,
    config_partial_union,
    config_union,
    effect_state,
    plugin_variant,
    shown_config,
    state_models,
    state_union,
    variants,
)
from ledfx.configuration.fields import secret_fields
from ledfx.configuration.jsonshape import as_dict
from ledfx.configuration.models import HUB_SETTINGS
from ledfx.devices import Device
from ledfx.effects import Effect, EffectRegistry
from ledfx.integrations import Integration
from tests.test_utilities.fake_ledfx import fake_ledfx

KINDS: tuple[PluginKind, ...] = ("effect", "device", "integration")
PREFIX = {"effect": "Effect", "device": "Device", "integration": "Integration"}
BASES = {"effect": Effect, "device": Device, "integration": Integration}
# The registry sizes in the canonical environment (Linux, Python 3.14, every
# extra); elsewhere plugins with a missing optional dependency don't load.
COUNTS = {"effect": 67, "device": 20, "integration": 7}
CANONICAL = os.environ.get("LEDFX_CANONICAL_SPEC") == "1"
# Device configs require these (no defaults).
REQUIRED = {
    "name": "Strip",
    "ip_address": "192.0.2.50",
    "group_name": "Group",
    "topic": "ledfx",  # by default empty in MQTT, which v2 refuses
}
SPEC = build_standalone_spec()
EFFECTS = EffectRegistry(fake_ledfx())
CASES = [(kind, type_id) for kind in KINDS for type_id in variants(kind)]


def _defaults(kind: PluginKind, type_id: str) -> dict[str, object]:
    """The plugin's own model's defaults, dumped to JSON types."""
    model = BASES[kind].registry()[type_id].config_model()
    required = {k: v for k, v in REQUIRED.items() if k in model.model_fields}
    return model.model_validate(required).model_dump(mode="json")


@pytest.mark.parametrize("kind", KINDS)
def test_every_registered_plugin_has_a_variant(kind: PluginKind) -> None:
    count = len(variants(kind))
    if CANONICAL:
        assert count == COUNTS[kind]
    else:
        assert 0 < count <= COUNTS[kind]


@pytest.mark.parametrize(("kind", "type_id"), CASES)
def test_variant_is_strict_closed_and_complete(kind: PluginKind, type_id: str) -> None:
    model = BASES[kind].registry()[type_id].config_model()
    variant = plugin_variant(kind, type_id, model)
    assert variant is variants(kind)[type_id]
    assert variant.__name__ == f"{PREFIX[kind]}Config_{type_id}"
    # A setting that LedFx finds out itself is no setting in v2, but a secret is.
    # Neither is one that a bridge or server has for its devices.
    of_hub = HUB_SETTINGS.get(type_id, frozenset())
    found_out = {
        name
        for name in model.model_fields
        if name not in model.model_json_schema()["properties"]
    } - secret_fields(model)
    assert set(variant.model_fields) == set(model.model_fields) - found_out - of_hub

    defaults = {
        name: value
        for name, value in _defaults(kind, type_id).items()
        if name in variant.model_fields
    }
    variant.model_validate_json(json.dumps(defaults), strict=True)

    with pytest.raises(ValidationError) as unknown:
        variant.model_validate_json(json.dumps({**defaults, "not_a_setting": 1}))
    assert unknown.value.errors()[0]["type"] == "extra_forbidden"

    floats = [n for n, f in variant.model_fields.items() if f.annotation is float]
    if floats:
        with pytest.raises(ValidationError) as text:
            variant.model_validate_json(json.dumps({**defaults, floats[0]: "0.5"}))
        assert text.value.errors()[0]["loc"] == (floats[0],)


def test_type_coercions_are_dropped_and_checks_kept() -> None:
    single = variants("effect")["single_color"]
    with pytest.raises(ValidationError):
        single.model_validate_json('{"brightness": "1"}', strict=True)
    # validate_color still runs, after strict str validation.
    assert (
        single.model_validate_json('{"color": "red"}').model_dump()["color"]
        == "#ff0000"
    )
    with pytest.raises(ValidationError):
        single.model_validate_json('{"color": "notacolor"}')


def test_unbounded_text_is_capped() -> None:
    texter = variants("effect")["texter2d"]
    assert MaxLen(MAX_TEXT) in texter.model_fields["text"].metadata
    # A typed id (a NewType of str) is text too.
    radial = variants("effect")["radial"]
    assert MaxLen(MAX_TEXT) in radial.model_fields["source_virtual"].metadata
    with pytest.raises(ValidationError) as caught:
        texter.model_validate_json(json.dumps({"text": "x" * (MAX_TEXT + 1)}))
    assert caught.value.errors()[0]["type"] == "string_too_long"


def test_state_models_are_named_per_kind() -> None:
    assert state_models("effect")["rainbow"].__name__ == "EffectState_rainbow"
    device_type = next(iter(variants("device")))
    assert state_models("device")[device_type].__name__ == f"DeviceState_{device_type}"


@pytest.mark.parametrize(("kind", "type_id"), CASES)
def test_no_answer_has_a_field_for_a_secret(kind: PluginKind, type_id: str) -> None:
    secrets = secret_fields(BASES[kind].registry()[type_id].config_model())
    view = state_models(kind)[type_id].model_fields["config"].annotation
    assert isinstance(view, type)
    assert issubclass(view, BaseModel)
    assert not secrets & set(view.model_fields)
    # A request can set one.
    of_hub = HUB_SETTINGS.get(type_id, frozenset())
    assert secrets - of_hub <= set(variants(kind)[type_id].model_fields)


def test_effect_state_union_is_discriminated_by_type() -> None:
    adapter: TypeAdapter[object] = TypeAdapter(state_union("effect"))
    state = adapter.validate_json('{"type": "rainbow", "config": {}}', strict=True)
    assert type(state).__name__ == "EffectState_rainbow"
    with pytest.raises(ValidationError) as caught:
        adapter.validate_json('{"type": "gone", "config": {}}')
    assert caught.value.errors()[0]["type"] == "union_tag_invalid"


def test_the_partial_union_accepts_any_subset() -> None:
    adapter: TypeAdapter[object] = TypeAdapter(config_partial_union("effect"))
    adapter.validate_json("{}", strict=True)
    adapter.validate_json('{"speed": 2.0}', strict=True)


def test_a_view_has_no_text_limit() -> None:
    """A stored text is shown as it is, however long."""
    long_text = "a" * (MAX_TEXT + 1)
    view = type(shown_config("device", "ddp", {}))
    assert view.model_validate({"name": long_text, "ip_address": "192.0.2.1"})


ANSWERS = {"effect": "EffectState", "device": "Device", "integration": "Integration"}


@pytest.mark.parametrize(("kind", "type_id"), CASES)
def test_an_answer_has_every_setting_that_the_spec_requires(
    kind: PluginKind, type_id: str
) -> None:
    """Checked against the type's own component: the union also takes an answer
    that only UnknownPlugin fits."""
    components = as_dict(SPEC["components"])
    component = as_dict(as_dict(components["schemas"])[f"{ANSWERS[kind]}_{type_id}"])
    config = as_dict(as_dict(component["properties"])["config"])
    answer = shown_config(kind, type_id, _defaults(kind, type_id))
    schema = Draft202012Validator({**config, "components": components})
    errors = schema.iter_errors(answer.model_dump(mode="json"))
    assert [error.message for error in errors] == []


def test_a_setting_that_answers_leave_out_shows_no_default() -> None:
    """openapi-typescript takes one with a default for always there."""
    components = as_dict(as_dict(SPEC["components"])["schemas"])
    for name, left_out in (
        ("EffectConfig_rainbow", "advanced"),
        ("DeviceConfigView_lifx", "serial"),
    ):
        setting = as_dict(as_dict(components[name])["properties"])[left_out]
        assert "default" not in as_dict(setting), name


def test_the_partial_union_reuses_variants_with_nothing_required() -> None:
    # Every effect setting has a default, so each variant already takes any
    # subset: the PATCH body documents the variants, not a copy of each.
    assert get_args(config_partial_union("effect")) == get_args(config_union("effect"))


def test_effect_state_of_a_registered_type_keeps_declared_keys() -> None:
    state = effect_state("rainbow", {"speed": 2.0, "gone_setting": 1}, EFFECTS)
    config = state.model_dump(mode="json")["config"]
    assert config["speed"] == 2.0
    assert "gone_setting" not in config


def test_an_unregistered_stored_type_is_an_unknown_plugin() -> None:
    state = effect_state("gone", {"x": 1}, EFFECTS)
    assert isinstance(state, UnknownPlugin)
    assert state.model_dump(mode="json") == {
        "type": "gone",
        "config": {"x": 1},
        "available": False,
    }
    with pytest.raises(ValidationError):
        UnknownPlugin.model_validate({"type": "gone", "config": {}, "available": True})


def test_the_partial_documents_no_null_and_refuses_it() -> None:
    adapter: TypeAdapter[object] = TypeAdapter(config_partial_union("effect"))
    adapter.validate_json("{}", strict=True)
    with pytest.raises(ValidationError):
        adapter.validate_json('{"speed": null}')
    speeds = [
        d["properties"]["speed"]
        for d in adapter.json_schema()["$defs"].values()
        if "speed" in d.get("properties", {})
    ]
    assert speeds
    assert all("null" not in json.dumps(v) for v in speeds)


def test_unbounded_optional_text_is_capped() -> None:
    token = variants("device")["nanoleaf"].model_fields["auth_token"]
    assert MaxLen(MAX_TEXT) in token.metadata


def test_a_config_body_must_be_an_object() -> None:
    adapter: TypeAdapter[object] = TypeAdapter(EffectConfigBody)
    assert adapter.validate_json('{"speed": 1}') == {"speed": 1}
    with pytest.raises(ValidationError):
        adapter.validate_json("[1]")
    with pytest.raises(ValidationError):
        adapter.validate_json('"text"')


def test_importing_builds_nothing() -> None:
    code = (
        "from ledfx.api.v2.models import plugins as p;"
        "assert p.variants.cache_info().currsize == 0;"
        "assert p.state_models.cache_info().currsize == 0"
    )
    subprocess.run([sys.executable, "-c", code], check=True)
