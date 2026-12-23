"""The login of a Hue bridge in exports without secrets, and in imports."""

import copy

import pytest

from ledfx.api.v2.core.registry import load_plugin_registries
from ledfx.configuration.migrations.hubs import give_devices_hubs
from ledfx.configuration.migrations.report import MigrationReport
from ledfx.configuration.models import LedFxConfig
from ledfx.left_out_secrets import SecretsToEnter, leave_out_secrets, put_back_secrets

load_plugin_registries()

Entry = dict[str, object]

LOGIN = {"username": "u5er", "clientkey": "k3y"}
HUB: Entry = {
    "id": "hub_0123456789",
    "type": "hue",
    "name": "Philips Hue bridge",
    "address": "10.0.0.4",
    "port": 443,
    "login": LOGIN,
}


def device(device_id: str, **config: object) -> Entry:
    return {"id": device_id, "type": "hue", "config": {"name": device_id, **config}}


def behind(device_id: str) -> Entry:
    return {**device(device_id), "hub_id": HUB["id"]}


def a_config(**hub_changes: object) -> Entry:
    return copy.deepcopy(
        {"hubs": [{**HUB, **hub_changes}], "devices": [behind("a"), behind("b")]}
    )


def exported(config: Entry) -> Entry:
    file = copy.deepcopy(config)
    leave_out_secrets(file)
    return file


def the_hub_of(file: Entry) -> Entry:
    hubs = file["hubs"]
    assert isinstance(hubs, list)
    (only,) = hubs
    return only


def imported(file: Entry, stored: Entry) -> tuple[LedFxConfig, list[SecretsToEnter]]:
    config = give_devices_hubs(copy.deepcopy(file), MigrationReport())
    to_enter = put_back_secrets(config, LedFxConfig.model_validate(stored))
    return LedFxConfig.model_validate(config), to_enter


def login_in(config: LedFxConfig) -> dict[str, object] | None:
    (hub,) = config.hubs
    return None if hub.login is None else hub.login.model_dump()


TO_PAIR = [
    SecretsToEnter("devices", "a", "hue", ("clientkey", "username")),
    SecretsToEnter("devices", "b", "hue", ("clientkey", "username")),
]


def test_the_export_leaves_the_login_out_and_marks_the_hub() -> None:
    file = exported(a_config())
    assert "u5er" not in str(file)
    assert "k3y" not in str(file)
    assert the_hub_of(file)["secrets_left_out"] == ["clientkey", "username"]


@pytest.mark.parametrize("login", [None, {}, {"username": ""}])
def test_a_hub_without_a_login_gets_no_mark(login: Entry | None) -> None:
    config = a_config(login=login)
    assert exported(config) == config


def test_the_same_ledfx_puts_the_login_back() -> None:
    config, to_enter = imported(exported(a_config()), a_config())
    assert login_in(config) == LOGIN
    assert to_enter == []


def test_a_file_does_not_say_which_bridge_the_stored_login_follows() -> None:
    own = {
        "bridge_id": "001788fffeaabbcc",
        "certificate": "a" * 64,
        "found_at": HUB["address"],
    }
    file = exported(a_config())
    the_hub_of(file).update(bridge_id="001788fffe000000", certificate="b" * 64)
    config, _to_enter = imported(file, a_config(**own))
    (hub,) = config.hubs
    assert login_in(config) == LOGIN
    assert hub.model_dump(include=set(own)) == own


def test_another_ledfx_names_every_device_to_pair() -> None:
    config, to_enter = imported(exported(a_config()), {})
    assert login_in(config) is None
    assert to_enter == TO_PAIR


@pytest.mark.parametrize("elsewhere", [{"address": "10.6.6.6"}, {"port": 444}])
def test_a_stored_login_never_goes_to_another_place(elsewhere: Entry) -> None:
    file = exported(a_config())
    the_hub_of(file).update(elsewhere)
    config, to_enter = imported(file, a_config())
    assert login_in(config) is None
    assert to_enter == TO_PAIR


def test_a_stored_login_never_goes_to_a_hub_that_is_not_known() -> None:
    file = exported(a_config(id="hub_9876543210"))
    file["devices"] = [{**behind("c"), "hub_id": "hub_9876543210"}]
    config, to_enter = imported(file, a_config())
    assert login_in(config) is None
    assert [secrets.id for secrets in to_enter] == ["c"]


def test_a_login_in_the_file_wins_over_its_mark() -> None:
    file = exported(a_config())
    mine = {"username": "mine", "clientkey": "too"}
    the_hub_of(file)["login"] = mine
    config, to_enter = imported(file, a_config())
    assert login_in(config) == mine
    assert to_enter == []


def test_an_export_from_before_the_hubs_gets_the_login_back() -> None:
    """It knows the devices' ids, but not those of the hubs."""
    file: Entry = {
        "devices": [
            {
                **device("b", ip_address="10.0.0.4"),
                "secrets_left_out": ["clientkey", "username"],
            }
        ]
    }
    config, to_enter = imported(file, a_config())
    assert login_in(config) == LOGIN
    assert to_enter == []


def test_two_devices_with_two_logins_are_paired_again_after_such_an_export() -> None:
    """One can't have the login of the other: it would show the lights nothing."""
    marked = {"secrets_left_out": ["clientkey", "username"]}
    file: Entry = {
        "devices": [
            {**device(device_id, ip_address="10.0.0.4"), **marked}
            for device_id in ("a", "b")
        ]
    }
    other_hub = {**HUB, "id": "hub_other", "login": {**LOGIN, "username": "other"}}
    stored: Entry = {
        "hubs": [HUB, other_hub],
        "devices": [behind("a"), {**behind("b"), "hub_id": "hub_other"}],
    }
    config, to_enter = imported(file, stored)
    assert login_in(config) is None
    assert to_enter == TO_PAIR


def test_the_hub_of_the_file_counts_more_than_where_its_devices_are_now() -> None:
    other_hub = {**HUB, "id": "hub_other", "login": {**LOGIN, "username": "other"}}
    stored: Entry = {
        "hubs": [other_hub, HUB],
        "devices": [behind("a"), {**behind("b"), "hub_id": "hub_other"}],
    }
    config, _to_enter = imported(exported(a_config()), stored)
    assert login_in(config) == LOGIN


def test_an_address_from_the_file_forges_no_line_in_the_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    imported(exported(a_config(address="x\nERROR forged")), {})
    (record,) = caplog.records
    assert "\n" not in record.getMessage()


@pytest.mark.parametrize("odd", [None, "x", {"a": 1}, ["x", None], [{"id": 5}]])
def test_hubs_that_are_no_hubs_are_left_to_the_validation(odd: object) -> None:
    file: Entry = {"hubs": odd, "devices": []}
    leave_out_secrets(file)
    assert put_back_secrets(file, LedFxConfig()) == []
    assert file == {"hubs": odd, "devices": []}
