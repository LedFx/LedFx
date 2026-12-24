"""Which plugin settings are secrets."""

from ledfx.api.v2.core.registry import load_plugin_registries
from ledfx.configuration.fields import secret_fields
from ledfx.configuration.schema import export_schema
from ledfx.devices import Device
from ledfx.effects import Effect
from ledfx.integrations import Integration


def test_the_settings_that_are_secret() -> None:
    """A new plugin setting that holds a password or a token goes here, and
    takes the Secret marker: without it, the v2 API shows the value."""
    load_plugin_registries()
    marked = {
        type_id: secret_fields(plugin.config_model())
        for registry in (Device.registry(), Integration.registry(), Effect.registry())
        for type_id, plugin in registry.items()
    }
    assert {type_id: names for type_id, names in marked.items() if names} == {
        "nanoleaf": {"auth_token"},
        "hue": {"username", "clientkey"},
        "mqtt": {"password"},
        "mqtt_hass": {"password"},
        "music_assistant": {"token"},
    }


def test_a_setting_named_like_a_secret_is_marked() -> None:
    """Catches the obvious omission in a new plugin."""
    load_plugin_registries()
    telling = ("password", "token", "secret", "api_key", "apikey", "clientkey")
    unmarked = [
        f"{type_id}.{name}"
        for registry in (Device.registry(), Integration.registry(), Effect.registry())
        for type_id, plugin in registry.items()
        for name in plugin.config_model().model_fields
        if any(word in name.lower() for word in telling)
        and name not in secret_fields(plugin.config_model())
    ]
    assert unmarked == []


def test_the_settings_schemas_say_which_are_secret() -> None:
    """The Hue secrets come from its setup, and are in no schema."""
    load_plugin_registries()
    write_only = {
        (type_id, name)
        for registry in (Device.registry(), Integration.registry(), Effect.registry())
        for type_id, plugin in registry.items()
        for name, setting in export_schema(plugin.config_model())["properties"].items()
        if setting.get("writeOnly")
    }
    assert write_only == {
        ("nanoleaf", "auth_token"),
        ("mqtt", "password"),
        ("mqtt_hass", "password"),
        ("music_assistant", "token"),
    }
