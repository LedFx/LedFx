"""/api/v2/integrations/{integration_id}/osc-mappings and /osc: what OSC messages do,
and which ones come."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.models import IntegrationEntry
from ledfx.integrations import IntegrationManager
from ledfx.integrations.osc_control import OSCControl
from ledfx.osc_messages import OscMessage
from tests.api_v2.virtuals_client import (
    IDS,
    NO_VIRTUAL,
    Client,
    core_of,
    expect_problem,
)
from tests.test_utilities.controlled_core import PAD_SET, controlled_core
from tests.test_utilities.virtuals_core import enter_safe_mode

OSC = "int_0sc0000000"
URL = f"/api/v2/integrations/{OSC}/osc-mappings"
LIVE = f"/api/v2/integrations/{OSC}/osc"
SPOTIFY = "int_mvs1c00000"
FADER: dict[str, object] = {
    "message": "/1/fader1",
    "action": {"type": "brightness", "virtual_id": IDS.bird},
}
OFF: dict[str, object] = {"message": "/off", "action": {"type": "lights_off"}}


@pytest.fixture
def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    for core in controlled_core(monkeypatch, IDS):
        core.config.integrations += [
            IntegrationEntry(id=OSC, type="osc_control"),
            IntegrationEntry(id=SPOTIFY, type="spotify", config={"name": "Music"}),
        ]
        core.integrations = IntegrationManager(core)
        core.integrations.create_from_config(core.config.integrations)
        yield core


async def created(client: Client, body: object) -> dict[str, object]:
    resp = await client.post(URL, json=body)
    assert resp.status == 201, await resp.text()
    mapping: dict[str, object] = await resp.json()
    return mapping


async def test_a_mapping_from_first_to_last(v2_client: Client) -> None:
    fader = await created(v2_client, FADER)
    assert fader == {
        **FADER,
        "id": fader["id"],
        "active": True,
        "dark_at": 0,
        "full_at": 1,
    }
    off = await created(v2_client, OFF)
    assert off["action"] == {"type": "lights_off", "when_pressed": "switch"}
    assert await (await v2_client.get(URL)).json() == [fader, off]

    one = f"{URL}/{fader['id']}"
    assert await (await v2_client.get(one)).json() == fader
    resp = await v2_client.patch(one, json={"full_at": 100, "active": False})
    assert resp.status == 200, await resp.text()
    assert await resp.json() == {**fader, "full_at": 100, "active": False}
    resp = await v2_client.patch(
        one, json={"action": {"type": "start_scene", "scene_id": "red"}}
    )
    changed = await resp.json()
    assert changed["action"] == {"type": "start_scene", "scene_id": "red"}

    assert (await v2_client.delete(one)).status == 204
    assert await (await v2_client.get(URL)).json() == [off]
    await expect_problem(await v2_client.get(one), 404, "not-found")
    await expect_problem(await v2_client.patch(one, json={}), 404, "not-found")
    await expect_problem(await v2_client.delete(one), 404, "not-found")


@pytest.mark.parametrize(
    ("action", "field"),
    [
        ({"type": "start_scene", "scene_id": "gone"}, "scene_id"),
        ({"type": "start_playlist", "playlist_id": "gone"}, "playlist_id"),
        ({"type": "press_pad", "pad_set_id": "gone", "pad_index": 0}, "pad_set_id"),
        ({"type": "press_pad", "pad_set_id": PAD_SET, "pad_index": 4}, "pad_index"),
        ({"type": "brightness", "virtual_id": NO_VIRTUAL}, "virtual_id"),
        ({"type": "start_scene"}, "scene_id"),
        ({"type": "lights_off", "when_pressed": "never"}, "when_pressed"),
    ],
)
async def test_what_an_action_needs(
    v2_client: Client, action: dict[str, object], field: str
) -> None:
    there = await created(v2_client, OFF)
    for resp in (
        await v2_client.post(URL, json={"message": "/a", "action": action}),
        await v2_client.patch(f"{URL}/{there['id']}", json={"action": action}),
    ):
        problem = await expect_problem(resp, 422, "validation")
        assert problem["errors"][0]["loc"] == ["body", "action", field]


@pytest.mark.parametrize(
    "changes",
    [
        {"message": "off"},
        {"message": "/" + "a" * 200},
        {"action": {"type": "restart"}},
        {"dark_at": 1, "full_at": 1},
        {"does": "more"},
    ],
)
async def test_what_is_refused(v2_client: Client, changes: dict[str, object]) -> None:
    resp = await v2_client.post(URL, json={**OFF, **changes})
    await expect_problem(resp, 422, "validation")


async def test_a_message_that_is_taken(v2_client: Client) -> None:
    off = await created(v2_client, OFF)
    fader = await created(v2_client, FADER)
    for resp in (
        await v2_client.post(URL, json={**FADER, "message": " /off "}),
        await v2_client.patch(f"{URL}/{fader['id']}", json={"message": "/off"}),
    ):
        problem = await expect_problem(resp, 409, "conflict")
        assert problem["message"]["key"] == "osc_message_taken"
        assert problem["in_use_by"] == {"kind": "osc_mapping", "id": off["id"]}


async def test_what_is_gone_can_get_another_one(v2_client: Client) -> None:
    fader = await created(v2_client, FADER)
    core_of(v2_client).virtuals.destroy(IDS.bird)
    assert await (await v2_client.get(URL)).json() == [fader]
    one = f"{URL}/{fader['id']}"
    assert (await v2_client.patch(one, json={"active": False})).status == 200
    other = {"type": "brightness", "virtual_id": IDS.mirror}
    resp = await v2_client.patch(one, json={"action": other})
    assert (await resp.json())["action"] == other


async def test_safe_mode(v2_client: Client) -> None:
    off = await created(v2_client, OFF)
    enter_safe_mode(core_of(v2_client))
    one = f"{URL}/{off['id']}"
    for resp in (
        await v2_client.post(URL, json=FADER),
        await v2_client.patch(one, json={"active": False}),
        await v2_client.delete(one),
    ):
        await expect_problem(resp, 409, "safe-mode")
    assert await (await v2_client.get(URL)).json() == [off]


async def test_another_integration_has_none(v2_client: Client) -> None:
    for integration_id in (SPOTIFY, "int_gh0st00000"):
        for path in ("osc", "osc-mappings"):
            resp = await v2_client.get(f"/api/v2/integrations/{integration_id}/{path}")
            await expect_problem(resp, 404, "not-found")


async def test_what_it_hears(v2_client: Client) -> None:
    osc = core_of(v2_client).integrations.get_of_type(OSC, OSCControl)
    osc.take(OscMessage("/a", 0.5))
    osc.take(OscMessage("/go", None))
    osc.read_udp(b"no OSC")
    live = await (await v2_client.get(LIVE)).json()
    newest, older = live.pop("messages")
    assert live == {
        "udp": {"listens": False, "why_not": None},
        "tcp": {"listens": False, "why_not": None},
        "unreadable": 1,
        "left_out": 0,
        "tcp_without_frames": False,
    }
    assert (newest["message"], newest["value"]) == ("/go", None)
    assert older == {
        "message": "/a",
        "value": 0.5,
        "times": 1,
        "last_heard_at": older["last_heard_at"],
        "outcome": "not_set_up",
        "why": None,
    }
