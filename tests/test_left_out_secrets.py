"""Exports without secrets, and imports that put the stored ones back."""

import copy
from typing import Annotated

import pytest

from ledfx.api.v2.core.registry import load_plugin_registries
from ledfx.configuration.fields import Secret, secret_fields
from ledfx.configuration.models import LedFxConfig
from ledfx.configuration.plugin import PluginConfig
from ledfx.devices import Device
from ledfx.integrations import Integration
from ledfx.left_out_secrets import (
    SecretsToEnter,
    destination_settings,
    leave_out_secrets,
    put_back_secrets,
)

load_plugin_registries()

Entry = dict[str, object]


def entry(type_id: str, **config: object) -> Entry:
    return {"id": f"my-{type_id}", "type": type_id, "config": config}


MQTT = entry("mqtt", name="M", ip_address="10.0.0.2", port=1883, password="hunter2")
NANOLEAF = entry("nanoleaf", name="N", ip_address="10.0.0.3", auth_token="t0ken")
HUE = entry(
    "hue",
    name="H",
    ip_address="10.0.0.4",
    username="u5er",
    clientkey="key-of-the-bridge",
    udp_port=1,
)
# Its module is gone, so nothing says which of its settings are secret.
GONE = entry("gone", name="G", ip_address="10.0.0.5", api_key="s3cret")
RAINBOW = entry("dummy", name="D", pixel_count=5)


def a_config(*integrations: Entry, devices: tuple[Entry, ...] = ()) -> Entry:
    return copy.deepcopy({"integrations": list(integrations), "devices": list(devices)})


def exported(config: Entry) -> Entry:
    file = copy.deepcopy(config)
    leave_out_secrets(file)
    return file


def the_config_of(file: Entry, section: str = "integrations") -> Entry:
    """The config of the only entry in a section."""
    entries = file[section]
    assert isinstance(entries, list)
    (only,) = entries
    return only["config"]


def imported(file: Entry, stored: Entry) -> tuple[Entry, list[SecretsToEnter]]:
    config = copy.deepcopy(file)
    to_enter = put_back_secrets(config, LedFxConfig.model_validate(stored))
    LedFxConfig.model_validate(config)  # no mark is left in it
    return config, to_enter


EVERYTHING = a_config(MQTT, GONE, devices=(NANOLEAF, HUE, RAINBOW))
NOTHING = a_config()


def test_the_export_holds_no_secret_and_says_which_it_left_out() -> None:
    file = exported(EVERYTHING)

    for secret in ("hunter2", "t0ken", "u5er", "key-of-the-bridge", "s3cret"):
        assert secret not in str(file)
    assert file["integrations"] == [
        {
            "id": "my-mqtt",
            "type": "mqtt",
            "config": {"name": "M", "ip_address": "10.0.0.2", "port": 1883},
            "secrets_left_out": ["password"],
        },
        {
            "id": "my-gone",
            "type": "gone",
            "config": {},
            "secrets_left_out": ["api_key", "ip_address", "name"],
        },
    ]
    devices = file["devices"]
    assert isinstance(devices, list)
    assert [device.get("secrets_left_out") for device in devices] == [
        ["auth_token"],
        ["clientkey", "username"],
        None,
    ]


@pytest.mark.parametrize("unset", ["", None])
def test_the_export_does_not_name_a_secret_that_is_not_set(unset: str | None) -> None:
    config = a_config(entry("mqtt", name="M", password=unset))

    assert exported(config) == config


def test_the_round_trip_into_the_same_ledfx_loses_nothing() -> None:
    config, to_enter = imported(exported(EVERYTHING), stored=EVERYTHING)

    assert config == EVERYTHING
    assert to_enter == []


def test_the_round_trip_into_another_ledfx_names_what_to_enter() -> None:
    config, to_enter = imported(exported(EVERYTHING), stored=NOTHING)

    assert to_enter == [
        SecretsToEnter("devices", "my-nanoleaf", "nanoleaf", ("auth_token",)),
        SecretsToEnter("devices", "my-hue", "hue", ("clientkey", "username")),
        SecretsToEnter("integrations", "my-mqtt", "mqtt", ("password",)),
        SecretsToEnter(
            "integrations", "my-gone", "gone", ("api_key", "ip_address", "name")
        ),
    ]
    assert the_config_of(a_config(MQTT))["password"] == "hunter2"
    assert "hunter2" not in str(config)


def test_a_file_with_its_secrets_is_taken_as_it_is() -> None:
    config, to_enter = imported(EVERYTHING, stored=NOTHING)

    assert config == EVERYTHING
    assert to_enter == []


def test_a_secret_missing_without_a_mark_was_never_set() -> None:
    file = a_config(entry("mqtt", name="M", ip_address="10.0.0.2", port=1883))

    config, to_enter = imported(file, stored=a_config(MQTT))

    assert config == file
    assert to_enter == []


@pytest.mark.parametrize(
    "elsewhere",
    [
        {"ip_address": "10.6.6.6"},
        {"port": 1884},
        {"port": "1883"},
        {"ip_address": "10.0.0.2 "},
    ],
)
def test_a_stored_secret_never_goes_to_another_destination(
    elsewhere: dict[str, object],
) -> None:
    file = exported(a_config(MQTT))
    the_config_of(file).update(elsewhere)

    config, to_enter = imported(file, stored=a_config(MQTT))

    assert "hunter2" not in str(config)
    assert to_enter == [
        SecretsToEnter("integrations", "my-mqtt", "mqtt", ("password",))
    ]


MQTT_OVER_TLS = entry(
    "mqtt", name="M", ip_address="10.0.0.2", port=1883, password="hunter2", tls=True
)


@pytest.mark.parametrize("off", [False, None, "false", 0, "maybe"])
def test_a_stored_secret_does_not_come_back_without_tls(off: object) -> None:
    file = exported(a_config(MQTT_OVER_TLS))
    if off is None:
        del the_config_of(file)["tls"]
    else:
        the_config_of(file)["tls"] = off

    config, to_enter = imported(file, stored=a_config(MQTT_OVER_TLS))

    assert "hunter2" not in str(config)
    assert to_enter == [
        SecretsToEnter("integrations", "my-mqtt", "mqtt", ("password",))
    ]


@pytest.mark.parametrize("on", ["true", 1, "on"])
def test_tls_that_is_written_another_way_is_on_too(on: object) -> None:
    file = exported(a_config(MQTT_OVER_TLS))
    the_config_of(file)["tls"] = on
    config, to_enter = imported(file, stored=a_config(MQTT_OVER_TLS))
    assert the_config_of(config)["password"] == "hunter2"
    assert to_enter == []

    # Stored that way too, by hand.
    stored = a_config(MQTT_OVER_TLS)
    the_config_of(stored)["tls"] = on
    the_config_of(file)["tls"] = False
    config, to_enter = imported(file, stored=stored)
    assert "hunter2" not in str(config)
    assert [secrets.settings for secrets in to_enter] == [("password",)]


def test_a_stored_secret_comes_back_when_the_file_switches_tls_on() -> None:
    config, to_enter = imported(
        exported(a_config(MQTT_OVER_TLS)), stored=a_config(MQTT)
    )
    assert the_config_of(config)["password"] == "hunter2"
    assert to_enter == []


@pytest.mark.parametrize("setting", ["ip_address", "port"])
def test_a_destination_the_file_leaves_out_is_another_one(setting: str) -> None:
    file = exported(a_config(MQTT))
    del the_config_of(file)[setting]

    config, to_enter = imported(file, stored=a_config(MQTT))

    assert "hunter2" not in str(config)
    assert len(to_enter) == 1


def test_a_stored_secret_never_goes_to_another_type() -> None:
    file = exported(a_config(MQTT))
    integrations = file["integrations"]
    assert isinstance(integrations, list)
    integrations[0]["type"] = "mqtt_hass"

    config, to_enter = imported(file, stored=a_config(MQTT))

    assert "hunter2" not in str(config)
    assert len(to_enter) == 1


def test_a_stored_secret_never_goes_to_another_id() -> None:
    file = exported(a_config({**MQTT, "id": "another"}))

    config, to_enter = imported(file, stored=a_config(MQTT))

    assert "hunter2" not in str(config)
    assert to_enter == [
        SecretsToEnter("integrations", "another", "mqtt", ("password",))
    ]


class NoKnownAddress(PluginConfig):
    """Its address setting is called something LedFx doesn't know."""

    name: str
    port: int = 1883
    host: str = ""
    password: Annotated[str, Secret()] = ""


class NoDestination(PluginConfig):
    name: str
    password: Annotated[str, Secret()] = ""


@pytest.mark.parametrize("model", [NoKnownAddress, NoDestination])
def test_a_type_without_a_known_address_gets_no_stored_secret(
    model: type[PluginConfig], monkeypatch: pytest.MonkeyPatch
) -> None:
    """LedFx can't tell whether the file sends it elsewhere."""
    monkeypatch.setattr(Integration.registry()["mqtt"], "config_model", lambda: model)
    stored = a_config(entry("mqtt", name="M", password="hunter2"))

    config, to_enter = imported(exported(stored), stored)

    assert "hunter2" not in str(config)
    assert to_enter == [
        SecretsToEnter("integrations", "my-mqtt", "mqtt", ("password",))
    ]


def test_a_name_from_the_file_forges_no_line_in_the_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    line = "x\nERROR forged"
    file = a_config({**GONE, "id": line, "secrets_left_out": [line]})

    imported(file, stored=NOTHING)

    (record,) = caplog.records
    assert "\n" not in record.getMessage()


def test_a_value_in_the_file_wins_over_its_mark() -> None:
    file = exported(a_config(MQTT))
    the_config_of(file)["password"] = "mine"

    config, to_enter = imported(file, stored=a_config(MQTT))

    assert the_config_of(config)["password"] == "mine"
    assert to_enter == []


def test_a_mark_brings_back_secrets_only() -> None:
    """A file can name any setting; only a secret is ever left out of one."""
    file = exported(a_config(MQTT))
    integrations = file["integrations"]
    assert isinstance(integrations, list)
    integrations[0]["secrets_left_out"] = ["username"]
    stored = a_config(
        entry("mqtt", **{**the_config_of(a_config(MQTT)), "username": "me"})
    )

    config, to_enter = imported(file, stored)

    assert "username" not in the_config_of(config)
    assert to_enter == [
        SecretsToEnter("integrations", "my-mqtt", "mqtt", ("username",))
    ]


def test_a_type_that_is_gone_keeps_its_stored_config() -> None:
    config, to_enter = imported(exported(a_config(GONE)), stored=a_config(GONE))

    assert config == a_config(GONE)
    assert to_enter == []


def test_a_type_that_is_gone_never_mixes_the_file_with_what_is_stored() -> None:
    file = exported(a_config(GONE))
    the_config_of(file)["ip_address"] = "10.6.6.6"

    config, to_enter = imported(file, stored=a_config(GONE))

    assert the_config_of(config) == {"ip_address": "10.6.6.6"}
    assert to_enter == [
        SecretsToEnter("integrations", "my-gone", "gone", ("api_key", "name"))
    ]


@pytest.mark.parametrize("mark", [None, 5, "password", [5], {"password": 1}])
def test_a_mark_that_is_no_list_of_names_is_dropped(mark: object) -> None:
    file = a_config({**MQTT, "secrets_left_out": mark})

    config, to_enter = imported(file, stored=NOTHING)

    assert config == a_config(MQTT)
    assert to_enter == []


@pytest.mark.parametrize("odd", [None, "x", {"a": 1}, ["x", None], [{"config": 5}]])
def test_entries_that_are_not_entries_are_left_to_the_validation(odd: object) -> None:
    file: Entry = {"integrations": odd, "devices": []}

    leave_out_secrets(file)

    assert put_back_secrets(file, LedFxConfig()) == []
    assert file == {"integrations": odd, "devices": []}


def test_every_type_with_a_secret_has_a_destination() -> None:
    """Without one, LedFx could not tell where a secret goes. A type that
    calls its address something else adds it to ADDRESS_SETTINGS."""
    destinations = {
        type_id: destination_settings(plugin.config_model())
        for registry in (Device.registry(), Integration.registry())
        for type_id, plugin in registry.items()
        if secret_fields(plugin.config_model())
    }
    assert destinations == {
        "nanoleaf": {"ip_address", "port", "udp_port"},
        "hue": {"ip_address", "udp_port"},
        "mqtt": {"ip_address", "port"},
        "mqtt_hass": {"ip_address", "port"},
        "music_assistant": {"ip_address", "port"},
    }


# An address with a login in it


WITH_LOGIN = "mqtt://me:hunter2@broker.local"
LOGIN_ALONE = "me:hunter2"  # LedFx can't tell whether a host is in it
LOGINS = a_config(
    entry("mqtt", name="A", ip_address=WITH_LOGIN, port=1, password="p4ss"),
    entry("qlc", name="B", ip_address=LOGIN_ALONE),
    devices=(entry("ddp", name="C", ip_address="me:hunter2@strip.local"),),
)


def test_the_export_has_the_host_alone_of_an_address_with_a_login() -> None:
    file = exported(LOGINS)

    assert "hunter2" not in str(file)
    assert file["integrations"] == [
        {
            "id": "my-mqtt",
            "type": "mqtt",
            "config": {"name": "A", "ip_address": "broker.local", "port": 1},
            "secrets_left_out": ["ip_address", "password"],
        },
        {
            "id": "my-qlc",
            "type": "qlc",
            "config": {"name": "B", "ip_address": ""},
            "secrets_left_out": ["ip_address"],
        },
    ]
    assert the_config_of(file, "devices")["ip_address"] == "strip.local"


@pytest.mark.parametrize(
    "address",
    [
        "10.0.0.2",
        " broker.local ",
        "2001:0DB8::1",
        "fe80::1%eth0",
        # v1 takes these too.
        "broker.local:1883",
        "mqtt://broker.local/",
        "MQTTS://broker.local:8883",
        "wss://broker.local",
        "tcp://broker.local:1883",
        "[::1]",
        "[2001:db8::1]:1883",
        "",
        None,
    ],
)
def test_the_export_keeps_an_address_without_a_login(address: str | None) -> None:
    config = a_config(entry("mqtt", name="M", ip_address=address))

    assert exported(config) == config


@pytest.mark.parametrize(
    ("address", "host"),
    [
        ("broker.local?token=hunter2", "broker.local"),
        ("broker.local/hunter2", "broker.local"),
        ("broker.local#hunter2", "broker.local"),
        ("[fe80::1%eth0]?token=hunter2", "fe80::1%eth0"),
        ("hunter2://broker.local", "broker.local"),
        ("http://broker.local", "broker.local"),
        ("fe80::1%eth0?token=hunter2", ""),
    ],
)
def test_the_export_has_the_host_alone_of_an_address_with_more(
    address: str, host: str
) -> None:
    """A token can be anywhere after the host."""
    file = exported(a_config(entry("mqtt", name="M", ip_address=address)))

    assert file["integrations"] == [
        {
            "id": "my-mqtt",
            "type": "mqtt",
            "config": {"name": "M", "ip_address": host},
            "secrets_left_out": ["ip_address"],
        }
    ]


def test_an_address_with_a_login_comes_back_into_the_same_ledfx() -> None:
    config, to_enter = imported(exported(LOGINS), stored=LOGINS)

    assert config == LOGINS
    assert to_enter == []


def test_another_ledfx_uses_the_host_and_names_an_address_without_one() -> None:
    config, to_enter = imported(exported(LOGINS), stored=NOTHING)

    assert "hunter2" not in str(config)
    assert the_config_of(config, "devices")["ip_address"] == "strip.local"
    assert to_enter == [
        SecretsToEnter("integrations", "my-mqtt", "mqtt", ("password",)),
        SecretsToEnter("integrations", "my-qlc", "qlc", ("ip_address",)),
    ]


@pytest.mark.parametrize("elsewhere", [{"ip_address": "10.6.6.6"}, {"port": 2}])
def test_a_stored_login_never_goes_to_another_destination(
    elsewhere: dict[str, object],
) -> None:
    stored = a_config(entry("mqtt", name="A", ip_address=WITH_LOGIN, port=1))
    file = exported(stored)
    the_config_of(file).update(elsewhere)

    config, to_enter = imported(file, stored)

    assert "hunter2" not in str(config)
    # So that someone enters it again.
    assert to_enter == [
        SecretsToEnter("integrations", "my-mqtt", "mqtt", ("ip_address",))
    ]


# The URL of a Sendspin server


KITCHEN = "ws://me:hunter2@music.local:8927/sendspin"
KEY_IN_PATH = "ws://music.local:8927/hunter2/sendspin"


def servers(url: str) -> Entry:
    return {"sendspin_servers": {"kitchen": {"server_url": url, "client_name": "L"}}}


def server_of(config: Entry) -> Entry:
    found = config["sendspin_servers"]
    assert isinstance(found, dict)
    server: Entry = found["kitchen"]
    return server


@pytest.mark.parametrize(
    ("url", "shown"),
    [
        (KITCHEN, "ws://music.local:8927/sendspin"),
        ("wss://music.local/sendspin?token=hunter2", "wss://music.local/sendspin"),
        ("ws://music.local/sendspin#hunter2", "ws://music.local/sendspin"),
        ("ws://music.local:8927/hunter2/sendspin", "ws://music.local:8927"),
        ("wss://me:hunter2@music.local/hunter2", "wss://music.local"),
        ("ws://music.local/sendspin;token=hunter2", "ws://music.local"),
        ("http://hunter2.local/sendspin", ""),
        ("ws://[fe80::1%hunter2?]/sendspin", ""),
        ("ws://[fe80::1%me:hunter2]/sendspin", ""),
        ("hunter2://music.local/sendspin", ""),
        ("ws://hunter2/x@music.local", ""),
    ],
)
def test_the_export_leaves_out_the_login_of_a_sendspin_server(
    url: str, shown: str
) -> None:
    file = exported(servers(url))

    assert "hunter2" not in str(file)
    assert server_of(file) == {
        "server_url": shown,
        "client_name": "L",
        "secrets_left_out": ["server_url"],
    }


@pytest.mark.parametrize(
    "url",
    [
        "ws://music.local:8927/sendspin",
        "WS://music.local/sendspin",
        "ws://music.local/sendspin?",
        "ws://[fe80::1%eth0]:8927/sendspin",
        "ws://music.local:8927",
        "ws://music.local:8927/sendspin/",
    ],
)
def test_the_export_keeps_a_sendspin_url_without_a_login(url: str) -> None:
    config = servers(url)

    assert exported(config) == config


@pytest.mark.parametrize("url", [KITCHEN, KEY_IN_PATH])
def test_the_login_of_a_sendspin_server_comes_back_into_the_same_ledfx(
    url: str,
) -> None:
    config, to_enter = imported(exported(servers(url)), stored=servers(url))

    assert server_of(config)["server_url"] == url
    assert to_enter == []


def test_a_sendspin_login_written_into_the_file_is_taken() -> None:
    file = exported(servers(KITCHEN))
    server_of(file)["server_url"] = "ws://you:s3cret@music.local:8927/sendspin"

    config, to_enter = imported(file, stored=NOTHING)

    assert (
        server_of(config)["server_url"] == "ws://you:s3cret@music.local:8927/sendspin"
    )
    assert to_enter == []


BOTH = "ws://me:hunter2@music.local:8927/ma/sendspin"


def a_file_that_kept_the_path() -> Entry:
    """As the export was before it left out the path."""
    file = exported(servers(BOTH))
    server_of(file)["server_url"] = "ws://music.local:8927/ma/sendspin"
    return file


def test_a_login_comes_back_to_a_file_that_kept_the_path() -> None:
    config, to_enter = imported(a_file_that_kept_the_path(), stored=servers(BOTH))

    assert server_of(config)["server_url"] == BOTH
    assert to_enter == []


def test_a_login_that_ledfx_has_not_either_is_named() -> None:
    """As after an import into another LedFx, when nobody has entered it yet."""
    stored = servers("ws://music.local:8927/sendspin")
    _config, to_enter = imported(exported(servers(KITCHEN)), stored=stored)

    assert to_enter == [
        SecretsToEnter("sendspin_servers", "kitchen", "sendspin", ("server_url",))
    ]


def test_a_login_lost_from_a_file_that_kept_the_path_is_named() -> None:
    config, to_enter = imported(a_file_that_kept_the_path(), stored=NOTHING)

    assert server_of(config)["server_url"] == "ws://music.local:8927/ma/sendspin"
    assert to_enter == [
        SecretsToEnter("sendspin_servers", "kitchen", "sendspin", ("server_url",))
    ]


@pytest.mark.parametrize("stored", [NOTHING, servers("ws://other.local/hunter2")])
def test_a_key_in_the_path_goes_to_no_other_server(stored: Entry) -> None:
    config, to_enter = imported(exported(servers(KEY_IN_PATH)), stored=stored)

    assert server_of(config)["server_url"] == "ws://music.local:8927"
    assert to_enter == [
        SecretsToEnter("sendspin_servers", "kitchen", "sendspin", ("server_url",))
    ]


@pytest.mark.parametrize("stored", [NOTHING, servers("ws://me:hunter2@other.local")])
def test_a_sendspin_login_goes_to_no_other_server(stored: Entry) -> None:
    config, to_enter = imported(exported(servers(KITCHEN)), stored=stored)

    assert server_of(config)["server_url"] == "ws://music.local:8927/sendspin"
    assert to_enter == [
        SecretsToEnter("sendspin_servers", "kitchen", "sendspin", ("server_url",))
    ]
