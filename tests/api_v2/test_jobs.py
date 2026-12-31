"""The job store: what a job's status, result and problem say, and when a job
is forgotten."""

import asyncio
import logging
from unittest.mock import MagicMock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from ledfx.api.v2.core import jobs as jobs_module
from ledfx.api.v2.core.jobs import JOBS_KEY, GrowingList, Jobs, Progress, add_jobs
from ledfx.api.v2.core.message import MessageKey
from ledfx.api.v2.models.jobs import Job
from ledfx.api.v2.models.jobs import WaitingFor as ShownStep
from ledfx.configuration.fields import JobId
from ledfx.errors import NotFound, Unavailable
from ledfx.events import Events, Resource
from ledfx.finding import NETWORK_NOT_SEARCHED
from ledfx.messages import Message
from ledfx.pairing import Paired, WaitingFor
from ledfx.wled_discovery import FoundWLED
from tests.api_v2.virtuals_client import expect_problem
from tests.test_utilities.logged import logged

Client = TestClient[web.Request, web.Application]

J = "/api/v2/jobs"
KITCHEN = FoundWLED(
    type="wled",
    name="Kitchen",
    address="kitchen.test",
    config={"ip_address": "kitchen.test"},
    device_id=None,
)


async def nothing() -> None:
    """Work that is done at once."""


async def fail(error: Exception) -> None:
    raise error


async def has_ended(job: Job) -> None:
    async with asyncio.timeout(5):
        while job.status == "running":
            await asyncio.sleep(0)


async def test_a_job_shows_its_result_while_it_runs_and_after() -> None:
    jobs = Jobs()
    found: list[FoundWLED] = []
    go_on = asyncio.Event()

    async def search() -> None:
        found.append(KITCHEN)
        await go_on.wait()

    job = jobs.start("discover-wled", search(), result=found)
    assert (job.status, job.result) == ("running", [])
    await asyncio.sleep(0)
    assert (job.status, job.result) == ("running", [KITCHEN])
    assert jobs.running("discover-wled") is job
    go_on.set()
    await has_ended(job)
    assert (job.status, job.result, job.problem) == ("succeeded", [KITCHEN], None)
    assert jobs.running("discover-wled") is None
    assert jobs.get_or_raise(job.id) is job


async def test_the_latest_job_on_a_target_is_known_until_it_is_forgotten(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(jobs_module, "FINISHED_JOBS_KEPT", 2)
    jobs = Jobs()
    assert jobs.latest("set-up-wled", "shelf") is None
    first = jobs.start("set-up-wled", nothing(), target="shelf")
    await has_ended(first)
    other = jobs.start("set-up-wled", nothing(), target="lamp")
    await has_ended(other)
    assert jobs.latest("set-up-wled", "shelf") is first

    again = jobs.start("set-up-wled", nothing(), target="shelf")
    assert jobs.latest("set-up-wled", "shelf") is again
    await has_ended(again)
    assert jobs.latest("set-up-wled", "shelf") is again
    assert jobs.latest("discover-wled", "shelf") is None

    for _ in range(2):
        await has_ended(jobs.start("discover-wled", nothing()))
    assert jobs.latest("set-up-wled", "shelf") is None


PRESS_IT = Message("button_needed", "Press it.")


async def test_a_pairing_says_what_to_do_and_then_with_what_it_paired() -> None:
    events = MagicMock(spec=Events)
    jobs = Jobs(events)
    progress = Progress()
    pressed = asyncio.Event()

    async def pair() -> Paired:
        for _ in range(3):
            progress.tell(WaitingFor("button", PRESS_IT))
        await pressed.wait()
        return Paired(hub_id="hub_1")

    job = jobs.start("pair", pair(), progress=progress)
    assert (job.progress, job.result) == (None, None)
    await asyncio.sleep(0)
    assert job.progress == ShownStep(
        "button", "Press it.", MessageKey(key="button_needed", params={})
    )
    assert events.fire_event.call_count == 2  # it began, and one step
    pressed.set()
    await has_ended(job)
    assert (job.status, job.progress) == ("succeeded", None)
    assert job.result == Paired(hub_id="hub_1")


async def test_who_listens_hears_of_each_change_of_a_job(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(jobs_module, "FINISHED_JOBS_KEPT", 1)
    events = MagicMock(spec=Events)
    jobs = Jobs(events)

    def heard() -> list[tuple[object, str]]:
        told = [call.args[0] for call in events.fire_event.call_args_list]
        assert {event.resource for event in told} == {Resource.JOB}
        events.fire_event.reset_mock()
        return [(event.id, event.change) for event in told]

    found = GrowingList[FoundWLED]()
    go_on = asyncio.Event()

    async def search() -> None:
        await go_on.wait()
        found.append(KITCHEN)

    job = jobs.start("discover-wled", search(), result=found)
    assert heard() == [(job.id, "changed")]
    await asyncio.sleep(0)
    go_on.set()
    await has_ended(job)
    assert heard() == [(job.id, "changed"), (job.id, "changed")]

    second = jobs.start("discover-wled", nothing())
    await has_ended(second)
    assert heard() == [
        (second.id, "changed"),
        (second.id, "changed"),
        (job.id, "removed"),
    ]


async def test_a_failed_job_says_why() -> None:
    error = Unavailable("mDNS", "no network", told=NETWORK_NOT_SEARCHED)
    job = Jobs().start("discover-wled", fail(error))
    await has_ended(job)
    assert job.status == "failed"
    assert job.problem is not None
    assert job.problem.type == "urn:ledfx:problem:unavailable"
    assert job.problem.message == MessageKey(key="network_not_searched", params={})


async def test_a_job_that_crashes_is_logged_but_does_not_tell_the_client(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.ERROR, logger="ledfx.api.v2.core.problem"):
        job = Jobs().start("discover-wled", fail(RuntimeError("secret path")))
        await has_ended(job)
    assert job.problem is not None
    assert job.problem.message == MessageKey(key="internal_error", params={})
    [record] = logged(caplog, "ledfx.api.v2.core.problem", logging.ERROR)
    assert "discover-wled" in record.getMessage()
    assert job.problem.instance in record.getMessage()
    assert "secret path" in caplog.text


async def test_whoever_owns_the_work_can_cancel_it() -> None:
    """As a scene does with the start it was to make later."""

    async def give_up() -> None:
        raise asyncio.CancelledError

    job = Jobs().start("discover-wled", give_up())
    await has_ended(job)
    assert (job.status, job.problem) == ("cancelled", None)


async def test_the_oldest_finished_jobs_are_forgotten_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(jobs_module, "FINISHED_JOBS_KEPT", 2)
    jobs = Jobs()
    go_on = asyncio.Event()

    async def wait() -> None:
        await go_on.wait()

    long = jobs.start("discover-wled", wait())
    short = [jobs.start("discover-wled", nothing()) for _ in range(3)]
    await has_ended(short[-1])
    with pytest.raises(NotFound):
        jobs.get_or_raise(short[0].id)
    # Started first, but still running: it is kept, and finishes last.
    assert jobs.get_or_raise(long.id) is long
    go_on.set()
    await has_ended(long)
    with pytest.raises(NotFound):
        jobs.get_or_raise(short[1].id)
    assert [jobs.get_or_raise(job.id) for job in (short[2], long)] == [short[2], long]


async def test_the_app_ends_its_jobs_when_it_shuts_down() -> None:
    cleaned_up = False

    async def search() -> None:
        nonlocal cleaned_up
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0)  # closing a socket, say
            cleaned_up = True

    app = web.Application()
    add_jobs(app)
    async with TestClient(TestServer(app)):
        running = app[JOBS_KEY].start("discover-wled", search())
        await asyncio.sleep(0)
        just_started = app[JOBS_KEY].start("discover-wled", search())
    assert (running.status, just_started.status) == ("cancelled", "cancelled")
    assert cleaned_up


async def wait_for_ever() -> None:
    await asyncio.Event().wait()


async def test_a_cancelled_job_has_cleaned_up_and_keeps_what_it_found(
    v2_client: Client,
) -> None:
    jobs = v2_client.app[JOBS_KEY]
    found: list[FoundWLED] = []
    cleaned_up = False

    async def search() -> None:
        nonlocal cleaned_up
        found.append(KITCHEN)
        try:
            await wait_for_ever()
        finally:
            await asyncio.sleep(0.01)  # closing a socket, say
            cleaned_up = True

    job = jobs.start("discover-wled", search(), result=found, can_cancel=True)
    await asyncio.sleep(0)
    response = await v2_client.post(f"{J}/{job.id}/cancel")
    assert cleaned_up
    assert response.status == 200
    answer = await response.json()
    assert (answer["id"], answer["status"]) == (job.id, "cancelled")
    assert [wled["name"] for wled in answer["result"]] == ["Kitchen"]
    assert await (await v2_client.get(f"{J}/{job.id}")).json() == answer


async def test_cancelling_twice_does_not_cut_the_clean_up_short() -> None:
    jobs = Jobs()
    is_cleaning_up = asyncio.Event()
    go_on = asyncio.Event()
    cleaned_up = False

    async def search() -> None:
        nonlocal cleaned_up
        try:
            await wait_for_ever()
        finally:
            is_cleaning_up.set()
            await go_on.wait()
            cleaned_up = True

    job = jobs.start("discover-wled", search(), can_cancel=True)
    await asyncio.sleep(0)
    first = asyncio.create_task(jobs.cancel(job.id))
    await is_cleaning_up.wait()
    second = asyncio.create_task(jobs.cancel(job.id))
    shutdown = asyncio.create_task(jobs.cancel_all())
    await asyncio.sleep(0)
    # Whoever searches now gets a search that will find something.
    assert jobs.running("discover-wled") is None
    go_on.set()
    await asyncio.gather(first, second, shutdown)
    assert cleaned_up
    assert job.status == "cancelled"


async def test_a_job_is_cancelled_also_while_a_time_limit_in_it_runs_out() -> None:
    """The limit cancels the task too, which must not be taken for ours."""
    jobs = Jobs()
    ran_out = asyncio.Event()

    async def search() -> None:
        try:
            async with asyncio.timeout(0):
                try:
                    await wait_for_ever()
                finally:
                    ran_out.set()
                    await asyncio.sleep(0)
        except TimeoutError:
            await wait_for_ever()

    job = jobs.start("discover-wled", search(), can_cancel=True)
    await ran_out.wait()
    async with asyncio.timeout(5):
        await jobs.cancel(job.id)
    assert job.status == "cancelled"


async def test_a_finished_job_stays_as_it_is(v2_client: Client) -> None:
    jobs = v2_client.app[JOBS_KEY]
    for can_cancel in (True, False):
        job = jobs.start("discover-wled", nothing(), can_cancel=can_cancel)
        await has_ended(job)
        response = await v2_client.post(f"{J}/{job.id}/cancel")
        assert response.status == 200
        assert (await response.json())["status"] == "succeeded"


async def test_a_job_that_cannot_be_cancelled_says_so(v2_client: Client) -> None:
    jobs = v2_client.app[JOBS_KEY]
    job = jobs.start("discover-launchpad", wait_for_ever())
    assert (await (await v2_client.get(f"{J}/{job.id}")).json())["can_cancel"] is False
    refused = await v2_client.post(f"{J}/{job.id}/cancel")
    await expect_problem(refused, 409, "conflict")
    assert job.status == "running"


async def test_get_a_job(v2_client: Client) -> None:
    jobs = v2_client.app[JOBS_KEY]
    job = jobs.start("discover-wled", nothing(), result=[KITCHEN])
    await has_ended(job)
    response = await v2_client.get(f"{J}/{job.id}")
    assert response.status == 200
    assert await response.json() == {
        "id": job.id,
        "kind": "discover-wled",
        "status": "succeeded",
        "can_cancel": False,
        "result": [
            {
                "type": "wled",
                "name": "Kitchen",
                "address": "kitchen.test",
                "config": {"ip_address": "kitchen.test"},
                "device_id": None,
            }
        ],
        "problem": None,
        "progress": None,
    }


async def test_an_unknown_job_is_a_404_and_a_malformed_id_a_422(
    v2_client: Client,
) -> None:
    unknown = JobId("11111111-1111-4111-8111-111111111111")
    await expect_problem(await v2_client.get(f"{J}/{unknown}"), 404, "not-found")
    await expect_problem(await v2_client.get(f"{J}/nope"), 422, "validation")
    cancelled = await v2_client.post(f"{J}/{unknown}/cancel")
    await expect_problem(cancelled, 404, "not-found")
