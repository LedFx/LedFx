"""/api/v2/integrations over the real IntegrationManager. Nothing connects: the
connect of each type that would is replaced."""

import asyncio
import socket
from collections.abc import AsyncIterator
from datetime import datetime
from typing import NotRequired, TypedDict
from unittest.mock import AsyncMock, MagicMock

import pytest

from ledfx.configuration.models import IntegrationEntry
from ledfx.integrations import IntegrationManager
from ledfx.integrations.mqtt import MQTT
from ledfx.integrations.mqtt_hass import MQTT_HASS
from ledfx.integrations.qlc import QLC
from ledfx.trouble import TroubleCode
from tests.api_v2.virtuals_client import Client, core_of, expect_problem
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.stored_listeners import without_ids
from tests.test_utilities.virtuals_core import enter_safe_mode

URL = "/api/v2/integrations"
SECRET = "do-not-show"
RAINBOW = ["effect_set", {"effect_name": "Rainbow"}, True, {"1": 255}]
CONFIG: dict[str, object] = {
    "integrations": [
        {"id": "int_mvs1c00000", "type": "spotify", "config": {"name": "Music"}},
        {
            "id": "int_desk000000",
            "type": "qlc",
            "config": {"name": "Desk", "ip_address": "192.0.2.7"},
            "data": [RAINBOW],
        },
        {
            "id": "int_01d0000000",
            "type": "gone",
            "config": {"name": "Old", "password": SECRET},
        },
        {
            "id": "int_br0ker0000",
            "type": "mqtt",
            "config": {
                "name": "Broker",
                "topic": "",  # v1 stores one
                "username": "me",
                "password": SECRET,
            },
        },
    ],
}


class TroubleJson(TypedDict):
    code: str
    reason: str
    since: str


class IntegrationJson(TypedDict):
    id: str
    name: str
    type: str
    config: NotRequired[dict[str, object]]
    active: NotRequired[bool]
    status: NotRequired[str]
    trouble: NotRequired[TroubleJson | None]
    secrets_set: NotRequired[list[str]]
    available: bool


@pytest.fixture
async def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    for integration_class in (MQTT, MQTT_HASS, QLC):
        monkeypatch.setattr(integration_class, "connect", AsyncMock())
    core = fake_ledfx(CONFIG)
    core.loop = asyncio.get_running_loop()
    core.integrations = IntegrationManager(core)
    core.integrations.create_from_config(core.config.integrations)
    yield core
    await core.integrations.close_all_connections()


def stored(client: Client, integration_id: str) -> IntegrationEntry:
    entries: list[IntegrationEntry] = core_of(client).config.integrations
    return next(entry for entry in entries if entry.id == integration_id)


async def get(client: Client, integration_id: str) -> IntegrationJson:
    resp = await client.get(f"{URL}/{integration_id}")
    assert resp.status == 200, await resp.text()
    integration: IntegrationJson = await resp.json()
    return integration


async def patch(client: Client, integration_id: str, body: object) -> IntegrationJson:
    resp = await client.patch(f"{URL}/{integration_id}", json=body)
    assert resp.status == 200, await resp.text()
    integration: IntegrationJson = await resp.json()
    return integration


# Reading


async def test_the_list_shows_every_integration_as_its_own_get_does(
    v2_client: Client,
) -> None:
    resp = await v2_client.get(URL)
    assert resp.status == 200, await resp.text()
    integrations: list[IntegrationJson] = await resp.json()
    # The one that did not load comes last.
    assert [item["id"] for item in integrations] == [
        "int_mvs1c00000",
        "int_desk000000",
        "int_br0ker0000",
        "int_01d0000000",
    ]
    for integration in integrations:
        assert await get(v2_client, integration["id"]) == integration


async def test_an_integration(v2_client: Client) -> None:
    assert await get(v2_client, "int_br0ker0000") == {
        "id": "int_br0ker0000",
        "name": "Broker",
        "type": "mqtt",
        "available": True,
        "config": {
            "name": "Broker",
            "topic": "",
            "ip_address": "127.0.0.1",
            "port": 1883,
            "username": "me",
            "tls": False,
            "ca_certificate": "",
        },
        "active": False,
        "status": "off",
        "trouble": None,
        "secrets_set": ["password"],
        "dmx_paused": None,
        "devices": None,
    }


async def test_one_that_did_not_load_shows_no_settings(v2_client: Client) -> None:
    """LedFx can't know which of them are secret."""
    assert await get(v2_client, "int_01d0000000") == {
        "id": "int_01d0000000",
        "name": "Old",
        "type": "gone",
        "available": False,
    }


# Secrets


async def test_no_answer_holds_a_secret(v2_client: Client) -> None:
    path = f"{URL}/int_br0ker0000"
    answers = [
        await v2_client.get(URL),
        await v2_client.get(path),
        await v2_client.patch(path, json={"config": {"username": "you"}}),
        await v2_client.patch(path, json={"config": {"port": 1884}}),
        await v2_client.patch(path, json={"config": {"nosuch": SECRET}}),
        await v2_client.patch(path, json={"config": {"password": [SECRET]}}),
        await v2_client.get(f"{URL}/int_01d0000000"),
    ]
    for answer in answers:
        assert SECRET not in await answer.text()


@pytest.mark.parametrize("empty", ["", None])
async def test_a_secret_is_kept_until_it_is_sent(
    v2_client: Client, empty: str | None
) -> None:
    changed = await patch(v2_client, "int_br0ker0000", {"config": {"username": "you"}})
    assert changed["secrets_set"] == ["password"]
    assert stored(v2_client, "int_br0ker0000").config["password"] == SECRET

    changed = await patch(v2_client, "int_br0ker0000", {"config": {"password": empty}})
    assert changed["secrets_set"] == []
    assert stored(v2_client, "int_br0ker0000").config["password"] == ""


_MOVED = ("secret_needed_address_changed", "the address or port has changed")
ELSEWHERE = [
    ({"ip_address": "192.0.2.9"}, *_MOVED),
    ({"port": 1884}, *_MOVED),
    ({"tls": False}, "secret_needed_tls_off", "TLS is off now"),
]


@pytest.mark.parametrize(("change", "error_type", "why"), ELSEWHERE)
async def test_a_stored_secret_goes_only_to_the_address_it_was_entered_for(
    v2_client: Client, change: dict[str, object], error_type: str, why: str
) -> None:
    broker = "int_br0ker0000"
    await patch(v2_client, broker, {"config": {"tls": True, "username": "you"}})
    before = dict(stored(v2_client, broker).config)
    assert before["password"] == SECRET  # switching TLS on kept it

    resp = await v2_client.patch(f"{URL}/{broker}", json={"config": change})

    assert resp.status == 422
    assert (await resp.json())["errors"] == [
        {
            "loc": ["body", "config", "password"],
            "msg": f"Enter the password again: {why}",
            "type": error_type,
            "params": {"secret": "password"},
        }
    ]
    assert stored(v2_client, broker).config == before

    for sent in ("entered again", "", None):
        await patch(v2_client, broker, {"config": {**change, "password": sent}})
        assert stored(v2_client, broker).config["password"] == (sent or "")
        await core_of(v2_client).integrations.update(broker, before)


@pytest.mark.parametrize("change", [change for change, _, _ in ELSEWHERE])
async def test_without_a_stored_secret_there_is_none_to_send(
    v2_client: Client, change: dict[str, object]
) -> None:
    broker = "int_br0ker0000"
    await patch(v2_client, broker, {"config": {"tls": True, "password": None}})
    changed = await patch(v2_client, broker, {"config": change})
    assert changed["secrets_set"] == []


async def test_the_host_of_an_address_with_a_login_is_no_other_address(
    v2_client: Client,
) -> None:
    """v2 shows the host alone, and a client may send it back."""
    broker = "int_br0ker0000"
    integration = core_of(v2_client).integrations.get(broker)
    settings = integration.config.as_dict()
    await core_of(v2_client).integrations.update(
        broker, {**settings, "ip_address": "mqtt://me@broker.test"}
    )
    changed = await patch(v2_client, broker, {"config": {"ip_address": "broker.test"}})
    assert changed["secrets_set"] == ["password"]


@pytest.mark.parametrize(
    ("address", "shown"),
    [(f"mqtt://me:{SECRET}@broker", "broker"), (f"me:{SECRET}", "")],
)
async def test_an_address_with_a_login_shows_its_host_alone(
    v2_client: Client, address: str, shown: str
) -> None:
    """v1 stores one, and a change to something else keeps it."""
    config = {"name": "Typed", "topic": "ledfx", "ip_address": address}
    added = core_of(v2_client).integrations.add("mqtt", config)
    integration = await get(v2_client, added.id)
    assert integration["config"]["ip_address"] == shown
    changed = await patch(v2_client, added.id, {"config": {"port": 1884}})
    assert changed["config"]["ip_address"] == shown
    assert stored(v2_client, added.id).config["ip_address"] == address


@pytest.mark.parametrize(
    "refused",
    [
        f"mqtt://me:{SECRET}@broker",
        f"me:{SECRET}",
        "broker:1883",
        "mqtt://broker",
        "http://broker:8095/",
        "[::1]",
        "broker..local",
        f"fe80::1%eth0?token={SECRET}",
        "b" * 64 + ".local",
        "",
    ],
)
async def test_an_address_is_a_host_alone(v2_client: Client, refused: str) -> None:
    address = {"ip_address": refused}
    new = {"type": "qlc", "config": {"name": "New", **address}}
    for resp in (
        await v2_client.post(URL, json=new),
        await v2_client.patch(f"{URL}/int_br0ker0000", json={"config": address}),
    ):
        problem = await expect_problem(resp, 422, "validation")
        assert [error["loc"] for error in problem["errors"]] == [
            ["body", "config", "ip_address"]
        ]
        assert "the port has a setting of its own" in problem["errors"][0]["msg"]
        assert SECRET not in await resp.text()
    assert "ip_address" not in stored(v2_client, "int_br0ker0000").config


@pytest.mark.parametrize(
    ("address", "shown"),
    [
        ("mqtt://broker.local:1883", "mqtt://broker.local:1883"),
        ("broker.local:1883", "broker.local:1883"),
        ("2001:0DB8::1", "2001:0DB8::1"),
        ("[::1]", "[::1]"),
        ("hunter2://broker.local", "broker.local"),
        ("broker.local?token=hunter2", "broker.local"),
    ],
)
async def test_an_address_without_a_login_is_shown_as_it_is(
    v2_client: Client, address: str, shown: str
) -> None:
    """v1 stores one; only what can hold a login or a token goes."""
    config = {"name": "Typed", "topic": "ledfx", "ip_address": address}
    added = core_of(v2_client).integrations.add("mqtt", config)
    assert (await get(v2_client, added.id))["config"]["ip_address"] == shown


@pytest.mark.parametrize("typed", [" broker.local ", "http://broker.local/"])
async def test_an_address_can_be_copied_from_a_browser(
    v2_client: Client, typed: str
) -> None:
    config = {"ip_address": typed, "password": SECRET}
    await patch(v2_client, "int_br0ker0000", {"config": config})
    assert stored(v2_client, "int_br0ker0000").config["ip_address"] == "broker.local"
    # It is the same address then, so no password is asked for again.
    changed = await patch(
        v2_client, "int_br0ker0000", {"config": {"ip_address": typed}}
    )
    assert changed["secrets_set"] == ["password"]


@pytest.mark.parametrize("host", ["küche_1.local", "192.0.2.7", "::1", "fe80::1%eth0"])
async def test_an_address_can_be_any_host(v2_client: Client, host: str) -> None:
    config = {"ip_address": host, "password": SECRET}
    changed = await patch(v2_client, "int_br0ker0000", {"config": config})
    assert changed["config"]["ip_address"] == host


# Adding


async def test_add_answers_with_the_integration_switched_off(
    v2_client: Client,
) -> None:
    body = {"type": "mqtt", "config": {"name": "New", "topic": "ledfx"}}
    resp = await v2_client.post(URL, json=body)
    assert resp.status == 201, await resp.text()
    added: IntegrationJson = await resp.json()
    assert resp.headers["Location"] == f"{URL}/{added['id']}"
    assert added["active"] is False
    assert added["status"] == "off"
    assert await get(v2_client, added["id"]) == added
    assert stored(v2_client, added["id"]).config == {
        "name": "New",
        "topic": "ledfx",
        "ip_address": "127.0.0.1",
        "port": 1883,
        "username": "",
        "password": "",
        "tls": False,
        "ca_certificate": "",
    }


async def test_add_switches_it_on_when_asked(v2_client: Client) -> None:
    body = {"type": "qlc", "config": {"name": "New"}, "active": True}
    resp = await v2_client.post(URL, json=body)
    assert resp.status == 201, await resp.text()
    added: IntegrationJson = await resp.json()
    assert (added["active"], added["status"]) == (True, "connecting")
    assert stored(v2_client, added["id"]).active is True
    await asyncio.sleep(0)
    connect = QLC.connect
    assert isinstance(connect, AsyncMock)
    connect.assert_awaited_once()


async def test_a_type_whose_settings_all_have_defaults_needs_none(
    v2_client: Client,
) -> None:
    resp = await v2_client.post(URL, json={"type": "mqtt_hass", "config": {}})
    assert resp.status == 201, await resp.text()
    added: IntegrationJson = await resp.json()
    assert added["config"]["topic"] == "homeassistant"


@pytest.mark.parametrize(
    ("body", "loc"),
    [
        ({"type": "nosuch", "config": {}}, ["body", "type"]),
        ({"type": "mqtt"}, ["body", "config"]),
        ({"type": "mqtt", "config": {"name": "New"}}, ["body", "config", "topic"]),
        (
            {"type": "mqtt", "config": {"name": "New", "topic": ""}},
            ["body", "config", "topic"],
        ),
        ({"type": "qlc", "config": {"name": " "}}, ["body", "config", "name"]),
        ({"type": "qlc", "config": {"port": "1"}}, ["body", "config", "port"]),
        ({"type": "qlc", "config": {"port": 0}}, ["body", "config", "port"]),
        ({"type": "qlc", "config": {"nosuch": 1}}, ["body", "config", "nosuch"]),
        ({"type": "qlc", "config": {}, "active": "yes"}, ["body", "active"]),
    ],
)
async def test_add_refuses_a_bad_body(
    v2_client: Client, body: dict[str, object], loc: list[str]
) -> None:
    core = core_of(v2_client)
    before = core.config.model_dump()
    problem = await expect_problem(
        await v2_client.post(URL, json=body), 422, "validation"
    )
    assert problem["errors"][0]["loc"] == loc
    assert core.config.model_dump() == before


async def test_a_name_in_use_is_a_conflict(v2_client: Client) -> None:
    resp = await v2_client.post(URL, json={"type": "qlc", "config": {"name": " desk"}})
    await expect_problem(resp, 409, "conflict")
    resp = await v2_client.patch(
        f"{URL}/int_mvs1c00000", json={"config": {"name": "DESK"}}
    )
    await expect_problem(resp, 409, "conflict")
    assert (await get(v2_client, "int_mvs1c00000"))["name"] == "Music"


# Changing


async def test_patch_changes_only_what_is_sent(v2_client: Client) -> None:
    before = await get(v2_client, "int_desk000000")
    after = await patch(v2_client, "int_desk000000", {"config": {"port": 9998}})
    assert after == {**before, "config": {**before["config"], "port": 9998}}
    entry = stored(v2_client, "int_desk000000")
    assert entry.config["port"] == 9998
    assert without_ids(entry.data) == [RAINBOW]


async def test_patch_switches_it_on_and_off(v2_client: Client) -> None:
    on = await patch(v2_client, "int_desk000000", {"active": True})
    assert (on["active"], on["status"]) == (True, "connecting")
    assert stored(v2_client, "int_desk000000").active

    off = await patch(v2_client, "int_desk000000", {"active": False})
    assert (off["active"], off["status"]) == (False, "off")
    assert not stored(v2_client, "int_desk000000").active


async def status_of(client: Client, integration_id: str) -> object:
    return (await get(client, integration_id))["status"]


async def test_one_that_tries_again_is_connecting_and_one_that_gave_up_has_failed(
    v2_client: Client,
) -> None:
    await patch(v2_client, "int_desk000000", {"active": True})
    desk = core_of(v2_client).integrations.get("int_desk000000")

    desk._failed(TroubleCode.NO_ANSWER, "No answer from 192.0.2.1")
    assert await status_of(v2_client, "int_desk000000") == "connecting"
    desk._show_connected(True)
    assert await status_of(v2_client, "int_desk000000") == "connected"
    desk._show_connected(False)
    assert await status_of(v2_client, "int_desk000000") == "connecting"

    desk._give_up(TroubleCode.UNKNOWN_HOST, "192.0.2.1 is not the name of a host")
    assert await status_of(v2_client, "int_desk000000") == "failed"
    off = await patch(v2_client, "int_desk000000", {"active": False})
    assert (off["status"], off["trouble"]) == ("off", None)


async def test_one_that_is_on_and_not_started_yet_is_connecting(
    v2_client: Client,
) -> None:
    """LedFx answers requests a moment before it connects its integrations."""
    core_of(v2_client).integrations.get("int_desk000000")._active = True
    assert await status_of(v2_client, "int_desk000000") == "connecting"


async def test_one_that_still_closes_its_connection_is_off(v2_client: Client) -> None:
    core_of(v2_client).integrations.get("int_desk000000")._begin_deactivating()
    assert await status_of(v2_client, "int_desk000000") == "off"


async def test_a_dmx_input_whose_port_is_taken_has_failed(v2_client: Client) -> None:
    core_of(v2_client).loop = asyncio.get_running_loop()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as other_program:
        other_program.bind(("127.0.0.1", 0))
        config = {"bind_address": "127.0.0.1", "port": other_program.getsockname()[1]}
        body = {"type": "dmx_input", "config": config, "active": True}
        resp = await v2_client.post(URL, json=body)
        assert resp.status == 201, await resp.text()
        added: IntegrationJson = await resp.json()
        assert added["status"] == "connecting"
        async with asyncio.timeout(5):
            while (shown := await get(v2_client, added["id"]))["status"] != "failed":
                await asyncio.sleep(0.01)
    assert shown["trouble"] is not None
    assert shown["trouble"]["code"] == "in_use"


async def test_it_says_why_it_is_not_connected_and_since_when(
    v2_client: Client,
) -> None:
    await patch(v2_client, "int_desk000000", {"active": True})
    assert (await get(v2_client, "int_desk000000"))["trouble"] is None

    desk = core_of(v2_client).integrations.get("int_desk000000")
    desk._failed(TroubleCode.NO_ANSWER, "No answer from 192.0.2.1")
    trouble = (await get(v2_client, "int_desk000000"))["trouble"]
    assert trouble is not None
    assert trouble["code"] == "no_answer"
    assert trouble["reason"] == "No answer from 192.0.2.1"
    assert datetime.fromisoformat(trouble["since"]) == desk.trouble.since

    off = await patch(v2_client, "int_desk000000", {"active": False})
    assert off["trouble"] is None


async def test_switching_on_what_is_on_keeps_its_connection(v2_client: Client) -> None:
    await patch(v2_client, "int_desk000000", {"active": True})
    await asyncio.sleep(0)
    await patch(v2_client, "int_desk000000", {"active": True})
    await asyncio.sleep(0)
    connect = QLC.connect
    assert isinstance(connect, AsyncMock)
    connect.assert_awaited_once()


@pytest.mark.parametrize("was_on", [True, False])
async def test_patch_takes_settings_and_active_together(
    v2_client: Client, was_on: bool
) -> None:
    await patch(v2_client, "int_desk000000", {"active": was_on})
    changed = await patch(
        v2_client, "int_desk000000", {"config": {"port": 9998}, "active": not was_on}
    )
    assert changed["active"] is not was_on
    assert changed["config"]["port"] == 9998
    entry = stored(v2_client, "int_desk000000")
    assert (entry.active, entry.config["port"]) == (not was_on, 9998)


async def test_new_settings_leave_it_on(v2_client: Client) -> None:
    await patch(v2_client, "int_desk000000", {"active": True})
    assert (await patch(v2_client, "int_desk000000", {"config": {"port": 9998}}))[
        "active"
    ]


@pytest.mark.parametrize("body", [{}, {"config": {}}])
async def test_an_empty_patch_changes_nothing(
    v2_client: Client, body: dict[str, object]
) -> None:
    await patch(v2_client, "int_desk000000", {"active": True})
    running = core_of(v2_client).integrations.get("int_desk000000")
    before = await get(v2_client, "int_desk000000")
    assert await patch(v2_client, "int_desk000000", body) == before
    assert core_of(v2_client).integrations.get("int_desk000000") is running


@pytest.mark.parametrize(
    ("integration_id", "body", "loc"),
    [
        ("int_desk000000", {"active": None}, ["body", "active"]),
        ("int_desk000000", {"active": 1}, ["body", "active"]),
        ("int_desk000000", {"config": None}, ["body", "config"]),
        ("int_desk000000", {"config": {"port": None}}, ["body", "config", "port"]),
        (
            "int_desk000000",
            {"config": {"nosuch": 1}, "active": True},
            ["body", "config", "nosuch"],
        ),
        (
            "int_desk000000",
            {"config": {"port": 9998}, "active": "on"},
            ["body", "active"],
        ),
        ("int_desk000000", {"config": {"name": " "}}, ["body", "config", "name"]),
        ("int_desk000000", {"nosuch": 1}, ["body", "nosuch"]),
        ("int_br0ker0000", {"config": {"topic": ""}}, ["body", "config", "topic"]),
    ],
)
async def test_a_refused_patch_changes_nothing(
    v2_client: Client, integration_id: str, body: dict[str, object], loc: list[str]
) -> None:
    core = core_of(v2_client)
    before = (core.config.model_dump(), await get(v2_client, integration_id))
    resp = await v2_client.patch(f"{URL}/{integration_id}", json=body)
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == loc
    assert (core.config.model_dump(), await get(v2_client, integration_id)) == before


async def test_a_stored_empty_topic_blocks_no_other_change(v2_client: Client) -> None:
    changed = await patch(v2_client, "int_br0ker0000", {"config": {"username": "you"}})
    config = changed["config"]
    assert (config["topic"], config["username"]) == ("", "you")


# A topic with a wildcard: LedFx could not publish to it

NO_WILDCARD = {
    "mqtt": "The topic can't have + or # in it: a broker takes no message for it then",
    "mqtt_hass": "The discovery prefix can't have + or # in it: a broker takes no "
    "message for it then",
}
both_kinds = pytest.mark.parametrize("kind", ["mqtt", "mqtt_hass"])


@both_kinds
@pytest.mark.parametrize("topic", ["home/#", "+/ledfx", "a+b"])
async def test_add_refuses_a_wildcard_in_the_topic(
    v2_client: Client, kind: str, topic: str
) -> None:
    before = core_of(v2_client).config.model_dump()
    body = {"type": kind, "config": {"name": "New", "topic": topic}}
    resp = await v2_client.post(URL, json=body)
    problem = await expect_problem(resp, 422, "validation")
    [error] = problem["errors"]
    assert error["loc"] == ["body", "config", "topic"]
    assert error["msg"] == NO_WILDCARD[kind]
    assert core_of(v2_client).config.model_dump() == before


async def test_patch_refuses_a_wildcard_in_the_topic(v2_client: Client) -> None:
    before = await get(v2_client, "int_br0ker0000")
    body = {"config": {"topic": "ledfx/#"}}
    resp = await v2_client.patch(f"{URL}/int_br0ker0000", json=body)
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", "config", "topic"]
    assert await get(v2_client, "int_br0ker0000") == before


@both_kinds
async def test_a_stored_wildcard_loads_says_why_and_can_be_mended(
    v2_client: Client, kind: str
) -> None:
    core = core_of(v2_client)
    config: dict[str, object] = {"name": "Stored", "topic": "home/#"}
    entry = IntegrationEntry(id="int_st0red0000", type=kind, active=True, config=config)
    core.config.integrations.append(entry)
    core.integrations.create_from_config([entry])
    await core.integrations.activate_integrations()
    await asyncio.sleep(0)

    shown = await get(v2_client, entry.id)
    assert (shown["active"], shown["status"]) == (True, "failed")
    trouble = shown["trouble"]
    assert trouble is not None
    assert (trouble["code"], trouble["reason"]) == ("settings", NO_WILDCARD[kind])

    renamed = await patch(v2_client, entry.id, {"config": {"name": "Renamed"}})
    assert (renamed["name"], renamed["config"]["topic"]) == ("Renamed", "home/#")
    connect = core.integrations.get(entry.id).connect
    connect.assert_not_awaited()

    mended = await patch(v2_client, entry.id, {"config": {"topic": "home"}})
    assert (mended["status"], mended["trouble"]) == ("connecting", None)
    await asyncio.sleep(0)
    connect.assert_awaited_once()


# Deleting


@pytest.mark.parametrize("integration_id", ["int_desk000000", "int_01d0000000"])
async def test_delete(v2_client: Client, integration_id: str) -> None:
    """One that did not load goes too."""
    resp = await v2_client.delete(f"{URL}/{integration_id}")
    assert resp.status == 204
    resp = await v2_client.get(f"{URL}/{integration_id}")
    await expect_problem(resp, 404, "not-found")
    ids = [entry.id for entry in core_of(v2_client).config.integrations]
    assert integration_id not in ids
    assert len(ids) == 3


# Every route


@pytest.mark.parametrize(
    ("method", "body"), [("GET", None), ("PATCH", {"active": True}), ("DELETE", None)]
)
async def test_an_unknown_integration_is_a_404(
    v2_client: Client, method: str, body: object
) -> None:
    resp = await v2_client.request(method, f"{URL}/int_n0svch0000", json=body)
    problem = await expect_problem(resp, 404, "not-found")
    assert problem["detail"] == "Integration 'int_n0svch0000' not found"


@pytest.mark.parametrize("body", [{"active": True}, {"config": {"name": "New"}}])
async def test_one_that_did_not_load_can_not_be_changed(
    v2_client: Client, body: object
) -> None:
    resp = await v2_client.patch(f"{URL}/int_01d0000000", json=body)
    problem = await expect_problem(resp, 409, "conflict")
    assert problem["detail"] == "The integration could not be loaded"


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "", {"type": "spotify", "config": {"name": "New"}}),
        ("POST", "", {"type": "nosuch", "config": {}}),
        ("PATCH", "/int_desk000000", {"active": True}),
        ("PATCH", "/int_desk000000", {"config": {"port": 1}}),
        ("PATCH", "/int_n0svch0000", {}),
        ("DELETE", "/int_desk000000", None),
        ("DELETE", "/int_01d0000000", None),
    ],
)
async def test_safe_mode_refuses_every_change(
    v2_client: Client, method: str, path: str, body: object
) -> None:
    core = core_of(v2_client)
    enter_safe_mode(core)
    before = (core.config.model_dump(), await get(v2_client, "int_desk000000"))
    resp = await v2_client.request(method, f"{URL}{path}", json=body)
    await expect_problem(resp, 409, "safe-mode")
    assert (core.config.model_dump(), await get(v2_client, "int_desk000000")) == before
