"""What /api/v2 answers of the WLEDs that Sound for WLED sends to, and setting one up.
The WLED is a stand-in on loopback, and LedFx is on no network."""

import asyncio
from collections.abc import AsyncIterator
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
