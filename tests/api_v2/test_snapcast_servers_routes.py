"""/api/v2/snapcast-servers over the real manager."""

from unittest.mock import MagicMock, call

import pytest

from ledfx.audio_inputs import input_id
from ledfx.events import Resource
from tests.api_v2.virtuals_client import Client, core_of, expect_problem, told
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import enter_safe_mode

SERVERS = "/api/v2/snapcast-servers"
KITCHEN = f"{SERVERS}/kitchen"
GHOST = f"{SERVERS}/ghost"
STORED = {
    "id": "kitchen",
    "input_id": input_id("SNAPCAST: kitchen"),
    "host": "192.0.2.1",
    "port": 1704,
    "client_name": "LedFx",
}


@pytest.fixture
def v2_ledfx() -> MagicMock:
    ledfx = fake_ledfx({"snapcast_servers": {"kitchen": {"host": STORED["host"]}}})
    ledfx.audio_service = MagicMock()
    return ledfx


async def test_list_and_read(v2_client: Client) -> None:
    assert await (await v2_client.get(SERVERS)).json() == [STORED]
    assert await (await v2_client.get(KITCHEN)).json() == STORED
    await expect_problem(await v2_client.get(GHOST), 404, "not-found")


async def test_add(v2_client: Client) -> None:
    resp = await v2_client.post(
        SERVERS, json={"name": "Bath Room", "host": " [2001:db8::7] ", "port": 1800}
    )
    assert resp.status == 201
    added = {
        "id": "bath-room",
        "input_id": input_id("SNAPCAST: bath-room"),
        "host": "2001:db8::7",
        "port": 1800,
        "client_name": "LedFx",
    }
    assert await resp.json() == added
    followed = await v2_client.get(resp.headers["Location"])
    assert await followed.json() == added
    core = core_of(v2_client)
    core.config_store.request_save.assert_called_once()
    core.snapcast_servers.load.assert_called_once()
    assert told(v2_client) == [(Resource.SNAPCAST_SERVER, "bath-room", "changed")]


async def test_a_name_that_gives_a_used_id_is_a_409(v2_client: Client) -> None:
    resp = await v2_client.post(SERVERS, json={"name": "Kitchen!", "host": "x"})
    problem = await expect_problem(resp, 409, "conflict")
    assert problem["in_use_by"] == {"kind": "snapcast_server", "id": "kitchen"}
    assert await (await v2_client.get(KITCHEN)).json() == STORED


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("host", ""),
        ("host", "http://192.0.2.7/"),
        ("host", "192.0.2.7:1704"),
        ("host", "living room"),
        ("host", 5),
        ("port", 0),
        ("port", 65536),
        ("port", "1704"),
        ("client_name", " "),
    ],
)
async def test_a_bad_value_is_a_422(
    v2_client: Client, field: str, value: object
) -> None:
    before = core_of(v2_client).config.model_dump()
    for resp in (
        await v2_client.post(
            SERVERS, json={"name": "Office", "host": "192.0.2.7", field: value}
        ),
        await v2_client.patch(KITCHEN, json={field: value}),
    ):
        problem = await expect_problem(resp, 422, "validation")
        assert [e["loc"] for e in problem["errors"]] == [["body", field]]
    assert core_of(v2_client).config.model_dump() == before
    assert told(v2_client) == []


async def test_change(v2_client: Client) -> None:
    resp = await v2_client.patch(KITCHEN, json={"port": 1800})
    assert resp.status == 200
    assert await resp.json() == {**STORED, "port": 1800}
    core = core_of(v2_client)
    assert core.audio_service.restart_server_stream.mock_calls == [
        call("Snapcast", "kitchen")
    ]
    assert told(v2_client) == [(Resource.SNAPCAST_SERVER, "kitchen", "changed")]
    await expect_problem(
        await v2_client.patch(GHOST, json={"port": 1800}), 404, "not-found"
    )


async def test_a_change_to_the_same_value_restarts_nothing(v2_client: Client) -> None:
    resp = await v2_client.patch(KITCHEN, json={"port": 1704})
    assert await resp.json() == STORED
    core_of(v2_client).audio_service.restart_server_stream.assert_not_called()
    assert told(v2_client) == []


async def test_remove(v2_client: Client) -> None:
    assert (await v2_client.delete(KITCHEN)).status == 204
    assert await (await v2_client.get(SERVERS)).json() == []
    core = core_of(v2_client)
    assert core.audio_service.close_server_stream.mock_calls == [
        call("Snapcast", "kitchen")
    ]
    assert told(v2_client) == [(Resource.SNAPCAST_SERVER, "kitchen", "removed")]
    await expect_problem(await v2_client.delete(KITCHEN), 404, "not-found")


async def test_safe_mode_refuses_changes(v2_client: Client) -> None:
    enter_safe_mode(core_of(v2_client))
    for resp in (
        await v2_client.post(SERVERS, json={"name": "Office", "host": "192.0.2.7"}),
        await v2_client.patch(GHOST, json={"port": 1800}),
        await v2_client.delete(KITCHEN),
    ):
        await expect_problem(resp, 409, "safe-mode")
    assert await (await v2_client.get(SERVERS)).json() == [STORED]


async def test_a_name_too_long_for_v2_can_stay(v2_client: Client) -> None:
    servers = core_of(v2_client).snapcast_servers
    servers.update("kitchen", {"client_name": "x" * 200})
    resp = await v2_client.patch(KITCHEN, json={"port": 1800})
    assert resp.status == 200
    assert await resp.json() == {**STORED, "port": 1800, "client_name": "x" * 200}
