"""/api/v2/sendspin-servers over the real manager."""

from unittest.mock import MagicMock, call

import pytest

from ledfx.audio_inputs import input_id
from ledfx.configuration.models import SendspinServerConfig
from ledfx.events import Resource
from tests.api_v2.virtuals_client import Client, core_of, expect_problem, told
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import enter_safe_mode

SERVERS = "/api/v2/sendspin-servers"
KITCHEN = f"{SERVERS}/kitchen"
GHOST = f"{SERVERS}/ghost"
URL = "ws://192.0.2.7:8927/sendspin"
STORED: dict[str, object] = {
    "id": "kitchen",
    "input_id": input_id("SENDSPIN: kitchen"),
    "name": "kitchen",
    "server_url": "ws://192.0.2.1:8927/sendspin",
    "client_name": "LedFx",
    "secrets_set": [],
}


@pytest.fixture(autouse=True)
def sendspin(monkeypatch: pytest.MonkeyPatch) -> None:
    """Sendspin is there, also on a Python that can't have it."""
    monkeypatch.setattr("ledfx.sendspin.SENDSPIN_AVAILABLE", True)


@pytest.fixture
def v2_ledfx() -> MagicMock:
    ledfx = fake_ledfx(
        {"sendspin_servers": {"kitchen": {"server_url": STORED["server_url"]}}}
    )
    ledfx.audio_service = MagicMock()
    return ledfx


async def test_list_and_read(v2_client: Client) -> None:
    assert await (await v2_client.get(SERVERS)).json() == [STORED]
    assert await (await v2_client.get(KITCHEN)).json() == STORED
    await expect_problem(await v2_client.get(GHOST), 404, "not-found")


async def test_add(v2_client: Client) -> None:
    resp = await v2_client.post(SERVERS, json={"name": "Bath Room", "server_url": URL})
    assert resp.status == 201
    added: dict[str, object] = {
        "id": "bath-room",
        "input_id": input_id("SENDSPIN: bath-room"),
        "name": "Bath Room",
        "server_url": URL,
        "client_name": "LedFx",
        "secrets_set": [],
    }
    assert await resp.json() == added
    followed = await v2_client.get(resp.headers["Location"])
    assert await followed.json() == added
    core = core_of(v2_client)
    core.config_store.request_save.assert_called_once()
    core.sendspin_servers.load.assert_called_once()
    assert told(v2_client) == [(Resource.SENDSPIN_SERVER, "bath-room", "changed")]


@pytest.mark.parametrize(
    "url",
    ["", "http://192.0.2.7/", "ws:///sendspin", "ws://192.0.2.7:99999/", f"{URL} x", 5],
)
async def test_a_bad_url_is_a_422(v2_client: Client, url: object) -> None:
    before = core_of(v2_client).config.model_dump()
    for resp in (
        await v2_client.post(SERVERS, json={"name": "Office", "server_url": url}),
        await v2_client.patch(KITCHEN, json={"server_url": url}),
    ):
        problem = await expect_problem(resp, 422, "validation")
        assert [e["loc"] for e in problem["errors"]] == [["body", "server_url"]]
    assert core_of(v2_client).config.model_dump() == before
    assert told(v2_client) == []


async def test_spaces_around_a_url_are_left_out(v2_client: Client) -> None:
    typed = f" {URL}\n"
    added = await v2_client.post(SERVERS, json={"name": "Den", "server_url": typed})
    assert (added.status, (await added.json()).get("server_url")) == (201, URL)
    changed = await v2_client.patch(KITCHEN, json={"server_url": typed})
    assert (changed.status, (await changed.json()).get("server_url")) == (200, URL)


@pytest.mark.parametrize("url", ["192.0.2.7", "192.0.2.7:8927", "http://192.0.2.7/"])
async def test_a_url_without_ws_is_told_what_it_looks_like(
    v2_client: Client, url: str
) -> None:
    resp = await v2_client.post(SERVERS, json={"name": "Office", "server_url": url})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["msg"] == (
        "The address starts with ws:// or wss://, as in ws://music.local:8927/sendspin."
    )


async def test_a_refused_url_is_not_repeated(
    v2_client: Client, caplog: pytest.LogCaptureFixture
) -> None:
    """It can hold a password."""
    caplog.set_level("DEBUG", logger="ledfx")
    url = "http://me:s3cret@192.0.2.7/"
    for resp in (
        await v2_client.post(SERVERS, json={"name": "Office", "server_url": url}),
        await v2_client.patch(KITCHEN, json={"server_url": url}),
    ):
        assert resp.status == 422
        assert "s3cret" not in await resp.text()
    assert "s3cret" not in caplog.text


async def test_change(v2_client: Client) -> None:
    resp = await v2_client.patch(KITCHEN, json={"client_name": "Oven"})
    assert resp.status == 200
    assert await resp.json() == {**STORED, "client_name": "Oven"}
    core = core_of(v2_client)
    assert core.audio_service.restart_server_stream.mock_calls == [
        call("Sendspin", "kitchen")
    ]
    assert told(v2_client) == [(Resource.SENDSPIN_SERVER, "kitchen", "changed")]
    await expect_problem(
        await v2_client.patch(GHOST, json={"client_name": "Oven"}), 404, "not-found"
    )


async def test_a_change_to_the_same_value_restarts_nothing(v2_client: Client) -> None:
    resp = await v2_client.patch(KITCHEN, json={"client_name": "LedFx"})
    assert await resp.json() == STORED
    core_of(v2_client).audio_service.restart_server_stream.assert_not_called()
    assert told(v2_client) == []


async def test_a_change_keeps_a_stored_value_v2_would_refuse(
    v2_client: Client,
) -> None:
    core_of(v2_client).config.sendspin_servers["kitchen"] = SendspinServerConfig(
        server_url="http://old.example/", client_name=""
    )
    # Shown as "": a token can be written as a scheme too.
    kept = {
        "id": "kitchen",
        "input_id": STORED["input_id"],
        "name": "kitchen",
        "server_url": "",
        "client_name": "Oven",
        "secrets_set": ["server_url"],
    }
    resp = await v2_client.patch(KITCHEN, json={"client_name": "Oven"})
    assert await resp.json() == kept
    # A client that sends back what it read.
    resp = await v2_client.patch(KITCHEN, json={"server_url": ""})
    assert await resp.json() == kept
    stored = core_of(v2_client).config.sendspin_servers["kitchen"]
    assert stored.server_url == "http://old.example/"


async def test_remove(v2_client: Client) -> None:
    assert (await v2_client.delete(KITCHEN)).status == 204
    assert await (await v2_client.get(SERVERS)).json() == []
    core = core_of(v2_client)
    assert core.audio_service.close_server_stream.mock_calls == [
        call("Sendspin", "kitchen")
    ]
    assert told(v2_client) == [(Resource.SENDSPIN_SERVER, "kitchen", "removed")]
    await expect_problem(await v2_client.delete(KITCHEN), 404, "not-found")


async def test_safe_mode_refuses_changes(v2_client: Client) -> None:
    enter_safe_mode(core_of(v2_client))
    for resp in (
        await v2_client.post(SERVERS, json={"name": "Office", "server_url": URL}),
        await v2_client.patch(GHOST, json={"client_name": "Oven"}),
        await v2_client.delete(KITCHEN),
    ):
        await expect_problem(resp, 409, "safe-mode")
    assert await (await v2_client.get(SERVERS)).json() == [STORED]


async def test_without_sendspin_every_route_is_a_503(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.sendspin.SENDSPIN_AVAILABLE", False)
    for resp in (
        await v2_client.get(SERVERS),
        await v2_client.get(KITCHEN),
        await v2_client.post(SERVERS, json={"name": "Office", "server_url": URL}),
        await v2_client.patch(KITCHEN, json={"client_name": "Oven"}),
        await v2_client.delete(KITCHEN),
    ):
        problem = await expect_problem(resp, 503, "unavailable")
        assert problem["detail"] == "This LedFx can't use Sendspin."
    assert list(core_of(v2_client).config.sendspin_servers) == ["kitchen"]


WITH_LOGIN = "ws://me:hunter2@192.0.2.1:8927/sendspin?token=hunter2"


async def test_a_login_or_token_is_never_shown(v2_client: Client) -> None:
    resp = await v2_client.patch(KITCHEN, json={"server_url": WITH_LOGIN})
    assert resp.status == 200, await resp.text()
    shown = {**STORED, "secrets_set": ["server_url"]}
    assert await resp.json() == shown
    assert await (await v2_client.get(KITCHEN)).json() == shown
    assert "hunter2" not in await (await v2_client.get(SERVERS)).text()


async def test_the_url_as_shown_keeps_the_stored_one(v2_client: Client) -> None:
    await v2_client.patch(KITCHEN, json={"server_url": WITH_LOGIN})
    for body in (
        {"server_url": STORED["server_url"]},
        {"server_url": STORED["server_url"], "client_name": "Den"},
        {"client_name": "Kitchen"},
    ):
        resp = await v2_client.patch(KITCHEN, json=body)
        assert resp.status == 200, await resp.text()
        stored = core_of(v2_client).config.sendspin_servers["kitchen"]
        assert stored.server_url == WITH_LOGIN
    resp = await v2_client.patch(KITCHEN, json={"server_url": URL})
    assert (await resp.json())["secrets_set"] == []
    assert core_of(v2_client).config.sendspin_servers["kitchen"].server_url == URL


@pytest.mark.parametrize(
    ("stored", "sent"),
    [
        (WITH_LOGIN, "WS://192.0.2.1:8927/sendspin"),
        (WITH_LOGIN, "ws://192.0.2.1:8927/sendspin?"),
        (WITH_LOGIN, "ws://192.0.2.1:8927/sendspin#"),
        ("ws://me:hunter2@192.0.2.1:8927", "ws://192.0.2.1:8927/"),
        ("ws://192.0.2.1:8927/?token=hunter2", "ws://192.0.2.1:8927"),
    ],
)
async def test_the_url_as_a_browser_writes_it_keeps_the_stored_one(
    v2_client: Client, stored: str, sent: str
) -> None:
    servers = core_of(v2_client).config.sendspin_servers
    servers["kitchen"] = SendspinServerConfig(server_url=stored)

    resp = await v2_client.patch(KITCHEN, json={"server_url": sent})

    assert resp.status == 200, await resp.text()
    assert (await resp.json())["secrets_set"] == ["server_url"]
    assert servers["kitchen"].server_url == stored


@pytest.mark.parametrize(
    "sent",
    [
        "ws://192.0.2.1:8927/sendspin/",
        "wss://192.0.2.1:8927/sendspin",
        "ws://you:s3cret@192.0.2.1:8927/sendspin",
        "ws://192.0.2.1:8927/sendspin?token=new",
    ],
)
async def test_another_url_replaces_a_stored_login(
    v2_client: Client, sent: str
) -> None:
    servers = core_of(v2_client).config.sendspin_servers
    servers["kitchen"] = SendspinServerConfig(server_url=WITH_LOGIN)

    resp = await v2_client.patch(KITCHEN, json={"server_url": sent})

    assert resp.status == 200, await resp.text()
    assert servers["kitchen"].server_url == sent
