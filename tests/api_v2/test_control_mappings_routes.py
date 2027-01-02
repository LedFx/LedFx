"""/api/v2/control-mappings: what the buttons and faders outside LedFx do."""

import asyncio
from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.controls.mappings import DmxKey
from tests.api_v2.virtuals_client import (
    IDS,
    NO_VIRTUAL,
    Client,
    core_of,
    expect_problem,
)
from tests.test_utilities.controlled_core import PAD_SET, controlled_core
from tests.test_utilities.virtuals_core import enter_safe_mode
from tests.test_utilities.waiting import until

URL = "/api/v2/control-mappings"
FADER: dict[str, object] = {
    "control": {"type": "osc", "message": "/1/fader1"},
    "action": {"type": "brightness", "virtual_id": IDS.bird},
}
OFF: dict[str, object] = {
    "control": {"type": "osc", "message": "/off"},
    "action": {"type": "lights_off"},
}
SPEED: dict[str, object] = {
    "type": "effect_slider",
    "virtual_id": IDS.bird,
    "setting": "speed",
}


@pytest.fixture
def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from controlled_core(monkeypatch, IDS)


async def created(client: Client, body: object) -> dict[str, object]:
    resp = await client.post(URL, json=body)
    assert resp.status == 201, await resp.text()
    mapping: dict[str, object] = await resp.json()
    return mapping


def of_fader(**sends: float) -> dict[str, object]:
    return {"type": "osc", "message": "/1/fader1", **sends}


async def test_a_mapping_from_first_to_last(v2_client: Client) -> None:
    fader = await created(v2_client, FADER)
    assert fader == {
        "id": fader["id"],
        "active": True,
        "control": of_fader(sends_at_bottom=0, sends_at_top=1),
        "action": FADER["action"],
    }
    off = await created(v2_client, OFF)
    assert off["action"] == {"type": "lights_off", "when_pressed": "switch"}
    assert await (await v2_client.get(URL)).json() == [fader, off]

    one = f"{URL}/{fader['id']}"
    assert await (await v2_client.get(one)).json() == fader
    control = of_fader(sends_at_bottom=0, sends_at_top=100)
    resp = await v2_client.patch(one, json={"control": control, "active": False})
    assert resp.status == 200, await resp.text()
    assert await resp.json() == {**fader, "control": control, "active": False}
    resp = await v2_client.patch(
        one, json={"action": {"type": "start_scene", "scene_id": "red"}}
    )
    changed = await resp.json()
    assert changed["action"] == {"type": "start_scene", "scene_id": "red"}
    assert changed["control"] == control

    assert (await v2_client.delete(one)).status == 204
    assert await (await v2_client.get(URL)).json() == [off]
    await expect_problem(await v2_client.get(one), 404, "not-found")
    await expect_problem(await v2_client.patch(one, json={}), 404, "not-found")
    await expect_problem(await v2_client.delete(one), 404, "not-found")


async def test_a_fader_keeps_its_range(v2_client: Client) -> None:
    """One that isn't given is the one the fader has."""
    first = await created(v2_client, {**FADER, "control": of_fader(sends_at_top=100)})
    second = await created(v2_client, {**FADER, "action": SPEED})
    assert second["control"] == first["control"]
    resp = await v2_client.patch(
        f"{URL}/{second['id']}", json={"control": of_fader(sends_at_top=127)}
    )
    assert (await resp.json())["control"]["sends_at_top"] == 127
    one = await (await v2_client.get(f"{URL}/{first['id']}")).json()
    assert one["control"]["sends_at_top"] == 127


async def test_a_channel_of_a_desk(v2_client: Client) -> None:
    control = {"type": "dmx", "universe": 0, "channel": 5, "protocol": "artnet"}
    fader = await created(v2_client, {**FADER, "control": control})
    assert fader["control"] == control
    one = f"{URL}/{fader['id']}"
    another = {**control, "channel": 6}
    resp = await v2_client.patch(one, json={"control": another})
    assert (await resp.json())["control"] == another
    # Another kind takes the place of the whole control.
    for changed in (of_fader(sends_at_bottom=0, sends_at_top=1), control):
        resp = await v2_client.patch(one, json={"control": changed})
        assert resp.status == 200, await resp.text()
        assert (await resp.json())["control"] == changed
    for wrong in ({"channel": 0}, {"channel": 513}, {"universe": 32768}):
        resp = await v2_client.patch(one, json={"control": {**control, **wrong}})
        problem = await expect_problem(resp, 422, "validation")
        assert problem["errors"][0]["loc"] == ["body", "control", *wrong]
    resp = await v2_client.post(URL, json={"control": control, "action": SPEED})
    assert resp.status == 201
    resp = await v2_client.post(URL, json={"control": control, "action": SPEED})
    await expect_problem(resp, 409, "conflict")


async def test_what_each_mapping_did_last(v2_client: Client) -> None:
    """Whatever its button or fader sends."""
    core = core_of(v2_client)
    core.loop = asyncio.get_running_loop()
    channel = {"type": "dmx", "universe": 0, "channel": 5}
    of_desk = await created(v2_client, {**FADER, "control": channel})
    of_phone = await created(v2_client, {**FADER, "control": of_fader()})

    async def outcomes() -> dict[str, str]:
        listed = await (await v2_client.get(f"{URL}/outcomes")).json()
        return {one["control_mapping_id"]: one["outcome"] for one in listed}

    assert await outcomes() == {of_desk["id"]: "nothing", of_phone["id"]: "nothing"}
    key = DmxKey(0, 5)
    core.controls.heard(key, 51, last=0, quiet_for=0.0, source="desk")
    await until(lambda: not core.controls.is_working())
    assert await outcomes() == {of_desk["id"]: "done", of_phone["id"]: "nothing"}


async def test_a_light_says_that_a_desk_operates_it(v2_client: Client) -> None:
    bird = f"/api/v2/virtuals/{IDS.bird}"
    core = core_of(v2_client)

    async def is_mapped() -> object:
        return (await (await v2_client.get(bird)).json())["dmx_mapped"]

    def tells_of_the_light() -> bool:
        told = [call.args[0] for call in core.events.fire_event.call_args_list]
        core.events.fire_event.reset_mock()
        return IDS.bird in [getattr(event, "id", None) for event in told]

    assert await is_mapped() is False
    control = {"type": "dmx", "universe": 0, "channel": 5}
    mapping = await created(v2_client, {"control": control, "action": SPEED})
    assert await is_mapped() is True
    assert tells_of_the_light()
    await v2_client.delete(f"{URL}/{mapping['id']}")
    assert await is_mapped() is False
    assert tells_of_the_light()


async def test_one_end_of_a_range(v2_client: Client) -> None:
    """The other one is that of the fader, or the usual one."""
    resp = await v2_client.post(
        URL, json={**FADER, "control": of_fader(sends_at_bottom=1)}
    )
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"][:2] == ["body", "control"]
    first = await created(
        v2_client, {**FADER, "control": of_fader(sends_at_bottom=2, sends_at_top=100)}
    )
    one = f"{URL}/{first['id']}"
    resp = await v2_client.patch(one, json={"control": of_fader(sends_at_bottom=1)})
    assert (await resp.json())["control"] == of_fader(
        sends_at_bottom=1, sends_at_top=100
    )
    for refused in (
        await v2_client.patch(one, json={"control": of_fader(sends_at_top=1)}),
        await v2_client.post(
            URL, json={"action": SPEED, "control": of_fader(sends_at_top=1)}
        ),
    ):
        problem = await expect_problem(refused, 422, "validation")
        assert problem["errors"][0]["loc"][:2] == ["body", "control"]


@pytest.mark.parametrize(
    ("action", "field"),
    [
        ({"type": "start_scene", "scene_id": "gone"}, "scene_id"),
        ({"type": "start_playlist", "playlist_id": "gone"}, "playlist_id"),
        ({"type": "press_pad", "pad_set_id": "gone", "pad_index": 0}, "pad_set_id"),
        ({"type": "press_pad", "pad_set_id": PAD_SET, "pad_index": 4}, "pad_index"),
        ({"type": "brightness", "virtual_id": NO_VIRTUAL}, "virtual_id"),
        ({**SPEED, "virtual_id": NO_VIRTUAL}, "virtual_id"),
        ({**SPEED, "effect_type": "gone"}, "effect_type"),
        ({**SPEED, "effect_type": "bar", "setting": "mode"}, "setting"),
        ({"type": "effect_slider"}, "setting"),
        ({"type": "start_scene"}, "scene_id"),
        ({"type": "lights_off", "when_pressed": "never"}, "when_pressed"),
    ],
)
async def test_what_an_action_needs(
    v2_client: Client, action: dict[str, object], field: str
) -> None:
    there = await created(v2_client, OFF)
    for resp in (
        await v2_client.post(URL, json={**FADER, "action": action}),
        await v2_client.patch(f"{URL}/{there['id']}", json={"action": action}),
    ):
        problem = await expect_problem(resp, 422, "validation")
        assert problem["errors"][0]["loc"] == ["body", "action", field]


@pytest.mark.parametrize(
    "changes",
    [
        {"control": {"type": "osc", "message": "off"}},
        {"control": {"type": "osc", "message": "/" + "a" * 200}},
        {"control": of_fader(sends_at_bottom=1, sends_at_top=1)},
        {"control": {"type": "piano", "key": 7}},
        {"action": {"type": "restart"}},
        {"does": "more"},
    ],
)
async def test_what_is_refused(v2_client: Client, changes: dict[str, object]) -> None:
    resp = await v2_client.post(URL, json={**OFF, **changes})
    await expect_problem(resp, 422, "validation")


async def test_a_button_that_is_taken(v2_client: Client) -> None:
    off = await created(v2_client, OFF)
    fader = await created(v2_client, FADER)
    control = {"type": "osc", "message": " /off "}
    for resp in (
        await v2_client.post(URL, json={**FADER, "control": control}),
        await v2_client.patch(f"{URL}/{fader['id']}", json={"control": control}),
    ):
        problem = await expect_problem(resp, 409, "conflict")
        assert problem["message"]["key"] == "control_taken"
        assert problem["in_use_by"] == {"kind": "control_mapping", "id": off["id"]}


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
