"""What /api/v2 answers of the WLEDs that Sound for WLED sends to, and setting one up.
The WLED is a stand-in on loopback, and LedFx is on no network."""

import asyncio
import copy
from collections.abc import AsyncIterator
from ipaddress import IPv4Address
from typing import Literal, cast
from unittest.mock import MagicMock

import pytest

from ledfx import wled_audio_reactive
from ledfx.api.v2.core.jobs import JOBS_KEY
from ledfx.api.v2.routes.integrations import set_up_wled
from ledfx.configuration.fields import _ENUM_SOURCES, DeviceIdStr
from ledfx.configuration.models import IntegrationEntry
from ledfx.integrations import IntegrationManager, wled_audio_sync
from tests.api_v2.virtuals_client import Client, core_of, expect_problem
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.device_core import core_with_devices
from tests.test_utilities.stand_in_wled import StandInWled, on_loopback

SOUND = "int_s0vnd00000"
SHELF = DeviceIdStr("dev_she1f00000")
STRIP = "dev_str1p00000"
URL = f"/api/v2/integrations/{SOUND}"


@pytest.fixture
async def shelf(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[StandInWled]:
    wled = StandInWled()
    async with on_loopback(wled, monkeypatch):
        yield wled


@pytest.fixture
async def v2_ledfx(
    shelf: StandInWled, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[MagicMock]:
    monkeypatch.setattr(wled_audio_sync, "own_networks", list)
    monkeypatch.setattr(wled_audio_reactive, "_SECONDS_BETWEEN_LOOKS", 0.02)
    async with core_with_devices(monkeypatch) as core:
        for device_id, type_id, config in (
            (SHELF, "wled", {"name": "Shelf", "ip_address": "127.0.0.1"}),
            (STRIP, "dummy", {"name": "Strip", "pixel_count": 5}),
        ):
            core.devices.create(
                id=device_id, type=type_id, config=config, context=context_of_core(core)
            )
        core.audio_service = MagicMock()  # hears nothing
        # As LedFxCore registers it.
        monkeypatch.setitem(_ENUM_SOURCES, "devices", core.devices.enum_source())
        core.config.integrations = [
            IntegrationEntry(
                id=SOUND,
                type="wled_audio_sync",
                active=False,
                config={"name": "Sound", "send_to": "chosen", "device_ids": [SHELF]},
            )
        ]
        core.integrations = IntegrationManager(core)
        core.integrations.create_from_config(core.config.integrations)
        yield core
        await core.integrations.close_all_connections()


async def the_shelf(
    client: Client, *, once_not: str, url: str = URL
) -> dict[str, object]:
    """What GET says of it, once its state is another one."""
    async with asyncio.timeout(5):
        while True:
            integration = await (await client.get(url)).json()
            [wled] = integration["devices"]
            if wled["state"] != once_not:
                return wled
            await asyncio.sleep(0.02)


async def test_a_wled_is_set_up_after_a_look_at_what_changes(
    v2_client: Client, shelf: StandInWled
) -> None:
    set_up = f"{URL}/devices/{SHELF}/set-up"
    assert (await (await v2_client.get(URL)).json())["devices"] == [
        {
            "device_id": SHELF,
            "state": "not_checked",
            "reason": "LedFx looks at this WLED once the integration is switched on.",
            "message": {"key": "wled_checked_once_on", "params": {}},
            "lit_by_ledfx": False,
            "changes": [],
            "set_up_job_id": None,
        }
    ]
    await expect_problem(await v2_client.post(set_up), 409, "conflict")

    assert (await v2_client.patch(URL, json={"active": True})).status == 200
    changes = [
        {"setting": "enabled", "now": False, "then": True},
        {"setting": "mode", "now": "off", "then": "receive"},
    ]
    assert await the_shelf(v2_client, once_not="not_checked") == {
        "device_id": SHELF,
        "state": "off",
        "reason": "AudioReactive is switched off in this WLED.",
        "message": {"key": "wled_sound_switched_off", "params": {}},
        "lit_by_ledfx": False,
        "changes": changes,
        "set_up_job_id": None,
    }
    assert shelf.written == []

    resp = await v2_client.post(set_up)
    assert resp.status == 202
    job = await resp.json()
    # Also for a client that comes only now.
    while_it_restarts = await the_shelf(v2_client, once_not="off")
    assert while_it_restarts["state"] == "restarting"
    assert while_it_restarts["changes"] == []
    assert while_it_restarts["set_up_job_id"] == job["id"]
    assert (job["kind"], job["can_cancel"]) == ("set-up-wled", False)
    again = await (await v2_client.post(set_up)).json()
    assert again["id"] == job["id"]
    async with asyncio.timeout(5):
        while job["status"] == "running":
            await asyncio.sleep(0.02)
            job = await (await v2_client.get(f"/api/v2/jobs/{job['id']}")).json()
    assert job["status"] == "succeeded", job["problem"]
    assert job["result"] == {
        "device_id": SHELF,
        "changed": changes,
        "also_changed": [],
    }
    assert shelf.restarts == 1
    after = await the_shelf(v2_client, once_not="restarting")
    assert (after["state"], after["set_up_job_id"]) == ("ready", job["id"])


async def test_two_integrations_dont_set_up_one_wled_at_once(
    v2_client: Client, shelf: StandInWled
) -> None:
    """They can have different ports, and the first job says nothing of the second."""
    config = {"name": "Other", "send_to": "chosen", "device_ids": [SHELF]}
    body = {"type": "wled_audio_sync", "active": True, "config": config | {"port": 5}}
    resp = await v2_client.post("/api/v2/integrations", json=body)
    other = f"/api/v2/integrations/{(await resp.json())['id']}"
    assert (await v2_client.patch(URL, json={"active": True})).status == 200
    for url in (URL, other):
        await the_shelf(v2_client, once_not="not_checked", url=url)

    assert (await v2_client.post(f"{URL}/devices/{SHELF}/set-up")).status == 202
    resp = await v2_client.post(f"{other}/devices/{SHELF}/set-up")
    problem = await expect_problem(resp, 409, "conflict")
    assert "LedFx is setting up this WLED already" in str(problem)
    async with asyncio.timeout(5):
        while shelf.restarts == 0:
            await asyncio.sleep(0.02)
    assert len(shelf.written) == 1


async def test_two_presses_at_once_get_the_same_job(
    v2_client: Client, shelf: StandInWled
) -> None:
    """The second comes before the job has begun."""
    assert (await v2_client.patch(URL, json={"active": True})).status == 200
    await the_shelf(v2_client, once_not="not_checked")
    core, jobs = core_of(v2_client), v2_client.app[JOBS_KEY]
    first = await set_up_wled(SOUND, SHELF, core, jobs)
    assert await set_up_wled(SOUND, SHELF, core, jobs) is first

    # One that ends before it has begun leaves nothing behind.
    await jobs.cancel_all()
    assert (first.status, shelf.written) == ("cancelled", [])
    assert (await the_shelf(v2_client, once_not="not_checked"))["state"] == "off"
    second = await set_up_wled(SOUND, SHELF, core, jobs)
    assert second is not first
    async with asyncio.timeout(5):
        while second.status == "running":
            await asyncio.sleep(0.02)
    assert (second.status, len(shelf.written)) == ("succeeded", 1)


async def test_a_change_of_settings_starts_no_second_set_up(
    v2_client: Client, shelf: StandInWled
) -> None:
    """The integration is another object after it."""
    shelf.seconds_away = 1
    assert (await v2_client.patch(URL, json={"active": True})).status == 200
    await the_shelf(v2_client, once_not="not_checked")
    set_up = f"{URL}/devices/{SHELF}/set-up"
    job = await (await v2_client.post(set_up)).json()

    assert (await v2_client.patch(URL, json={"config": {"port": 5}})).status == 200
    meanwhile = await the_shelf(v2_client, once_not="not_checked")
    assert meanwhile["set_up_job_id"] == job["id"]
    problem = await expect_problem(await v2_client.post(set_up), 409, "conflict")
    assert "LedFx is setting up this WLED already" in str(problem)
    async with asyncio.timeout(5):
        while job["status"] == "running":
            await asyncio.sleep(0.02)
            job = await (await v2_client.get(f"/api/v2/jobs/{job['id']}")).json()
    assert (job["status"], len(shelf.written)) == ("succeeded", 1)


async def test_switched_off_and_on_it_still_has_its_job(
    v2_client: Client, shelf: StandInWled
) -> None:
    shelf.seconds_away = 1
    assert (await v2_client.patch(URL, json={"active": True})).status == 200
    await the_shelf(v2_client, once_not="not_checked")
    set_up = f"{URL}/devices/{SHELF}/set-up"
    job = await (await v2_client.post(set_up)).json()
    for active in (False, True):
        assert (await v2_client.patch(URL, json={"active": active})).status == 200
        [listed] = await (await v2_client.get("/api/v2/integrations")).json()
        [wled] = listed["devices"]
        assert (wled["state"], wled["set_up_job_id"]) == ("restarting", job["id"])
    assert (await (await v2_client.post(set_up)).json())["id"] == job["id"]

    refused = await v2_client.post(f"/api/v2/jobs/{job['id']}/cancel")
    problem = await expect_problem(refused, 409, "conflict")
    assert problem["detail"] == "This job can't be cancelled: it ends by itself."


async def test_only_a_chosen_wled_is_set_up(v2_client: Client) -> None:
    resp = await v2_client.post(f"{URL}/devices/{STRIP}/set-up")
    await expect_problem(resp, 404, "not-found")


async def test_only_a_wled_can_be_chosen(v2_client: Client) -> None:
    for wrong, why in (
        (STRIP, "Only these types fit here: wled. This one is of the type dummy."),
        ("dev_g0ne000000", "No device has the id 'dev_g0ne000000'"),
    ):
        resp = await v2_client.patch(URL, json={"config": {"device_ids": [wrong]}})
        problem = await expect_problem(resp, 422, "validation")
        assert why in str(problem)


async def test_a_deleted_wled_leaves_the_list_as_its_removal_says(
    v2_client: Client,
) -> None:
    async def goes_with(device_id: str) -> object:
        resp = await v2_client.get(f"/api/v2/devices/{device_id}/removal")
        return (await resp.json())["integration_ids"]

    assert await goes_with(SHELF) == [SOUND]
    assert await goes_with(STRIP) == []

    assert (await v2_client.delete(f"/api/v2/devices/{SHELF}")).status == 204

    integration = await (await v2_client.get(URL)).json()
    assert integration["config"]["device_ids"] == []
    assert integration["devices"] == []
    [entry] = core_of(v2_client).config.integrations
    assert entry.config["device_ids"] == []


# ---- its own effects ------------------------------------------------------------

WLED_EFFECT_URL = f"{URL}/devices/{SHELF}/wled-effect"


async def test_the_own_effects_of_a_wled(v2_client: Client, shelf: StandInWled) -> None:
    """Also while the integration is off: it is about the WLED only."""
    for_strips = {"needs_matrix": False}
    resp = await v2_client.get(WLED_EFFECT_URL)
    assert resp.status == 200
    assert await resp.json() == {
        "is_on": True,
        "runs_playlist": False,
        "effects": [
            {"id": 0, "name": "Solid", "follows": [], **for_strips},
            {"id": 1, "name": "Blink", "follows": [], **for_strips},
            {"id": 4, "name": "Gravcenter", "follows": ["volume"], **for_strips},
            {"id": 6, "name": "Rocktaves", "follows": ["frequencies"], **for_strips},
            {"id": 7, "name": "Drip", "follows": [], **for_strips},
        ],
        "segments": [
            {
                "id": 0,
                "name": None,
                "is_on": True,
                "wled_effect_id": 0,
                "is_matrix": False,
            },
            {
                "id": 2,
                "name": "Edge",
                "is_on": False,
                "wled_effect_id": 1,
                "is_matrix": False,
            },
        ],
    }
    assert shelf.state_writes == []


async def test_a_matrix_with_a_strip_beside_it(
    v2_client: Client, shelf: StandInWled
) -> None:
    matrix, strip = shelf.state["seg"]
    matrix.update({"start": 0, "stop": 16, "startY": 0, "stopY": 16})
    strip.update({"start": 256, "stop": 300, "startY": 0, "stopY": 1})
    column = copy.copy(matrix)
    column.update({"id": 3, "start": 15})
    shelf.state["seg"].append(column)
    shown = await (await v2_client.get(WLED_EFFECT_URL)).json()
    assert [each["is_matrix"] for each in shown["segments"]] == [True, False, False]
    need_it = [each["name"] for each in shown["effects"] if each["needs_matrix"]]
    assert need_it == ["Hiphotic", "GEQ"]


async def test_a_wled_that_is_off_says_so(
    v2_client: Client, shelf: StandInWled
) -> None:
    shelf.state["on"] = False
    assert not (await (await v2_client.get(WLED_EFFECT_URL)).json())["is_on"]


async def test_an_effect_is_chosen_for_one_segment(
    v2_client: Client, shelf: StandInWled
) -> None:
    before = copy.deepcopy(shelf.state)
    resp = await v2_client.patch(
        WLED_EFFECT_URL, json={"segment_id": 2, "wled_effect_id": 4}
    )
    assert resp.status == 200
    segments = (await resp.json())["segments"]
    assert [(each["id"], each["wled_effect_id"]) for each in segments] == [
        (0, 0),
        (2, 4),
    ]
    # Nothing else goes along, and this change isn't passed on to other WLEDs.
    [write] = shelf.state_writes
    assert write == {"seg": {"id": 2, "fx": 4, "fxdef": True}, "udpn": {"nn": True}}
    # Its colours, the other segment, the brightness and on or off stay.
    before["seg"][1].update({"fx": 4, "sx": 128, "ix": 128})
    before["ps"] = -1  # it no longer shows its preset as it is saved
    assert shelf.state == before


async def test_an_effect_comes_with_its_own_settings(
    v2_client: Client, shelf: StandInWled
) -> None:
    """As in WLED. In WLED 16 Pixelwave is dark at half the volume with another
    sensitivity than its own."""
    shelf.effects[6] = "Pixelwave@!,Sensitivity;!,!;!;1v;ix=64,m12=2,si=0"
    shelf.effects[7] = "Fire 2012@Cooling,Spark rate;;!;1;pal=35,sx=64,ix=160,m12=1"
    _, edge = shelf.state["seg"]
    shown: list[tuple[int, int, int]] = []
    for effect in (6, 7):
        body = {"segment_id": 2, "wled_effect_id": effect}
        assert (await v2_client.patch(WLED_EFFECT_URL, json=body)).status == 200
        shown.append((edge["sx"], edge["ix"], edge["pal"]))
    assert shown == [(128, 64, 6), (64, 160, 35)]  # one brings a palette


@pytest.mark.parametrize("playlist", [0, 7])  # 0 is one that isn't saved
async def test_a_playlist_is_told_of_before_it_ends(
    v2_client: Client, shelf: StandInWled, playlist: int
) -> None:
    shelf.state["pl"] = playlist
    assert (await (await v2_client.get(WLED_EFFECT_URL)).json())["runs_playlist"]
    resp = await v2_client.patch(
        WLED_EFFECT_URL, json={"segment_id": 0, "wled_effect_id": 4}
    )
    assert not (await resp.json())["runs_playlist"]


@pytest.mark.parametrize(
    ("segment_id", "wled_effect_id", "field"),
    [
        (0, 99, "wled_effect_id"),
        (0, 2, "wled_effect_id"),
        (0, 8, "wled_effect_id"),
        (0, 9, "wled_effect_id"),
        (0, 5, "wled_effect_id"),
        (1, 4, "segment_id"),
    ],
    ids=["unknown", "RSVD", "-", "RSVD 2", "for a matrix", "no such segment"],
)
async def test_what_the_wled_does_not_have_is_not_sent(
    v2_client: Client,
    shelf: StandInWled,
    segment_id: int,
    wled_effect_id: int,
    field: str,
) -> None:
    body = {"segment_id": segment_id, "wled_effect_id": wled_effect_id}
    resp = await v2_client.patch(WLED_EFFECT_URL, json=body)
    problem = await expect_problem(resp, 422, "validation")
    assert [error["loc"] for error in problem["errors"]] == [["body", field]]
    assert shelf.state_writes == []


async def test_a_segment_that_is_gone_after_the_choice(
    v2_client: Client, shelf: StandInWled
) -> None:
    shelf.with_a_choice = "has no segments"
    resp = await v2_client.patch(
        WLED_EFFECT_URL, json={"segment_id": 0, "wled_effect_id": 4}
    )
    problem = await expect_problem(resp, 422, "validation")
    assert "This WLED has no such segment." in str(problem)


async def test_the_effects_fit_the_segments_after_the_choice(
    v2_client: Client, shelf: StandInWled
) -> None:
    """Somebody changes them in the WLED at the same time."""
    matrix, _ = shelf.state["seg"]
    matrix.update({"start": 0, "stop": 16, "startY": 0, "stopY": 16})
    shelf.with_a_choice = "has strips only"
    body = {"segment_id": 0, "wled_effect_id": 4}
    shown = await (await v2_client.patch(WLED_EFFECT_URL, json=body)).json()
    assert not any(segment["is_matrix"] for segment in shown["segments"])
    assert not any(effect["needs_matrix"] for effect in shown["effects"])


async def test_a_wled_that_shows_another_effect_after_the_choice(
    v2_client: Client, shelf: StandInWled
) -> None:
    shelf.with_a_choice = "ignores"
    resp = await v2_client.patch(
        WLED_EFFECT_URL, json={"segment_id": 0, "wled_effect_id": 4}
    )
    problem = await expect_problem(resp, 409, "conflict")
    assert problem["detail"] == (
        "This WLED shows another effect than the chosen one. Try again."
    )


async def test_a_wled_that_ledfx_does_not_know_is_left_alone(
    v2_client: Client, shelf: StandInWled
) -> None:
    shelf.version = "17.0.0"
    for resp in (
        await v2_client.get(WLED_EFFECT_URL),
        await v2_client.patch(
            WLED_EFFECT_URL, json={"segment_id": 0, "wled_effect_id": 4}
        ),
    ):
        problem = await expect_problem(resp, 409, "conflict")
        assert problem["detail"] == (
            "LedFx doesn't know WLED 17.0.0. Choose the effect in the WLED itself."
        )
    assert shelf.state_writes == []


async def test_another_wled_at_the_address_keeps_its_effect(
    v2_client: Client, shelf: StandInWled
) -> None:
    core_of(v2_client).devices.get(SHELF).hardware_id = "112233445566"
    body = {"segment_id": 0, "wled_effect_id": 4}
    problem = await expect_problem(
        await v2_client.patch(WLED_EFFECT_URL, json=body), 409, "conflict"
    )
    assert "Another WLED answers" in problem["detail"]
    assert shelf.state_writes == []


async def test_another_wled_keeps_its_effect_when_the_device_is_deleted_meanwhile(
    v2_client: Client, shelf: StandInWled, monkeypatch: pytest.MonkeyPatch
) -> None:
    device = core_of(v2_client).devices.get(SHELF)
    device.hardware_id = "112233445566"

    async def look_up(host: str) -> IPv4Address:
        device.hardware_id = None
        return IPv4Address(host)

    monkeypatch.setattr(wled_audio_sync, "look_up", look_up)
    body = {"segment_id": 0, "wled_effect_id": 4}
    problem = await expect_problem(
        await v2_client.patch(WLED_EFFECT_URL, json=body), 409, "conflict"
    )
    assert "Another WLED answers" in problem["detail"]
    assert shelf.state_writes == []


async def test_something_else_answers_at_the_address(
    v2_client: Client, shelf: StandInWled
) -> None:
    """A router's page, say: it has no list of effects."""
    cast("dict[str, object]", shelf.state).clear()
    problem = await expect_problem(
        await v2_client.get(WLED_EFFECT_URL), 409, "conflict"
    )
    assert problem["detail"] == "What answers at the address of this WLED is none."


async def test_a_list_of_effects_that_ends_early_is_asked_for_again(
    v2_client: Client, shelf: StandInWled
) -> None:
    """WLED 16 cuts json/fxdata now and then. It comes after json/info and
    json/effects."""
    whole = await (await v2_client.get(WLED_EFFECT_URL)).json()
    cut_four_times: list[Literal["good", "busy", "half"]]
    cut_four_times = ["good", "good", "half", "half", "half", "half"]
    shelf.next_answers = cut_four_times.copy()
    assert await (await v2_client.get(WLED_EFFECT_URL)).json() == whole
    assert shelf.next_answers == []

    shelf.next_answers = cut_four_times.copy()
    choice = {"segment_id": 0, "wled_effect_id": 6}
    assert (await v2_client.patch(WLED_EFFECT_URL, json=choice)).status == 200
    assert len(shelf.state_writes) == 1


@pytest.mark.parametrize(
    "answers", [["good", "busy"], ["good", "half"], ["good", "good", *["half"] * 5]]
)
async def test_a_wled_that_does_not_tell_its_effects_now(
    v2_client: Client,
    shelf: StandInWled,
    answers: list[Literal["good", "busy", "half"]],
) -> None:
    """It answers, so LedFx doesn't say that it does not."""
    shelf.next_answers = answers
    problem = await expect_problem(
        await v2_client.get(WLED_EFFECT_URL), 503, "unavailable"
    )
    assert problem["detail"] == (
        "This WLED is busy, or its answer was cut off. Try again."
    )


async def test_a_wled_that_is_gone_does_not_answer(
    v2_client: Client, shelf: StandInWled
) -> None:
    shelf.is_there = False
    problem = await expect_problem(
        await v2_client.get(WLED_EFFECT_URL), 503, "unavailable"
    )
    assert problem["detail"] == "This WLED does not answer."


async def test_no_effect_is_chosen_while_it_is_set_up(
    v2_client: Client, shelf: StandInWled
) -> None:
    """Also when another integration sets it up."""
    config = {"name": "Other", "send_to": "chosen", "device_ids": [SHELF]}
    new = {"type": "wled_audio_sync", "config": config}
    other = (await (await v2_client.post("/api/v2/integrations", json=new)).json())[
        "id"
    ]
    shelf.seconds_away = 1
    assert (await v2_client.patch(URL, json={"active": True})).status == 200
    await the_shelf(v2_client, once_not="not_checked")
    job = await (await v2_client.post(f"{URL}/devices/{SHELF}/set-up")).json()
    body = {"segment_id": 0, "wled_effect_id": 4}
    for url in (WLED_EFFECT_URL, WLED_EFFECT_URL.replace(SOUND, other)):
        for resp in (await v2_client.get(url), await v2_client.patch(url, json=body)):
            problem = await expect_problem(resp, 409, "conflict")
            assert "LedFx is setting up this WLED already" in problem["detail"]
    async with asyncio.timeout(5):
        while job["status"] == "running":
            await asyncio.sleep(0.02)
            job = await (await v2_client.get(f"/api/v2/jobs/{job['id']}")).json()
    assert shelf.state_writes == []


async def test_only_a_chosen_wled_shows_its_effects(v2_client: Client) -> None:
    url = f"{URL}/devices/{STRIP}/wled-effect"
    await expect_problem(await v2_client.get(url), 404, "not-found")


async def test_no_wled_shows_its_effects_while_ledfx_sends_to_all(
    v2_client: Client,
) -> None:
    """Also one that is still in the list."""
    resp = await v2_client.patch(URL, json={"config": {"send_to": "all"}})
    assert resp.status == 200
    await expect_problem(await v2_client.get(WLED_EFFECT_URL), 404, "not-found")
