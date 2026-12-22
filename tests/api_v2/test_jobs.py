"""The job store: what a job's status, result and problem say, and when a job
is forgotten."""

import asyncio
import logging
from unittest.mock import MagicMock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from ledfx.api.v2.core import jobs as jobs_module
from ledfx.api.v2.core.jobs import JOBS_KEY, GrowingList, Jobs, add_jobs
from ledfx.api.v2.models.jobs import Job
from ledfx.configuration.fields import JobId
from ledfx.errors import NotFound, Unavailable
from ledfx.events import Events, Resource
from ledfx.mdns_manager import FoundWLED
from tests.api_v2.virtuals_client import expect_problem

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
    job = Jobs().start("discover-wled", fail(Unavailable("mDNS", "no network")))
    await has_ended(job)
    assert job.status == "failed"
    assert job.problem is not None
    assert job.problem.type == "urn:ledfx:problem:unavailable"
    assert job.problem.detail == "mDNS is not available: no network"


async def test_a_job_that_crashes_is_logged_but_does_not_tell_the_client(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.ERROR, logger="ledfx.api.v2.core.problem"):
        job = Jobs().start("discover-wled", fail(RuntimeError("secret path")))
        await has_ended(job)
    assert job.problem is not None
    assert job.problem.detail == "Internal error"
    assert "v2 job discover-wled failed" in caplog.text
    assert job.problem.instance in caplog.text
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


async def test_get_a_job(v2_client: TestClient[web.Request, web.Application]) -> None:
    jobs = v2_client.app[JOBS_KEY]
    job = jobs.start("discover-wled", nothing(), result=[KITCHEN])
    await has_ended(job)
    response = await v2_client.get(f"{J}/{job.id}")
    assert response.status == 200
    assert await response.json() == {
        "id": job.id,
        "kind": "discover-wled",
        "status": "succeeded",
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
    }


async def test_an_unknown_job_is_a_404_and_a_malformed_id_a_422(
    v2_client: TestClient[web.Request, web.Application],
) -> None:
    unknown = JobId("11111111-1111-4111-8111-111111111111")
    await expect_problem(await v2_client.get(f"{J}/{unknown}"), 404, "not-found")
    await expect_problem(await v2_client.get(f"{J}/nope"), 422, "validation")
