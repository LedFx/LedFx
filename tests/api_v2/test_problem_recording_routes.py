"""/system/problem-recording: somebody starts it, makes the problem happen and comes back."""

import asyncio
import json
import logging
import threading
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient

from ledfx import core
from ledfx.api.v2 import problem_recording, recording, support_package
from ledfx.drawing import Drawn
from ledfx.events import Event, Resource, ResourceChangedEvent
from ledfx.support_package import Facts, SupportPackage, build
from ledfx.virtuals import Virtual
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import deliver_events
from tests.test_utilities.waiting import until

Client = TestClient[web.Request, web.Application]
PATH = "/api/v2/system/problem-recording"
PACKAGE = "/api/v2/system/support-package"


@pytest.fixture
def v2_ledfx(tmp_path: Path) -> Iterator[MagicMock]:
    ledfx = fake_ledfx({"venues": {"ven_0000000001": {"name": "Zoes Bar"}}})
    ledfx.config_dir = str(tmp_path)
    ledfx.config_store.serialise.side_effect = lambda: (
        ledfx.config_store.data.model_dump_json()
    )
    ledfx.config_store.not_saved = None
    ledfx.devices.lights_off = False
    ledfx.virtuals.values.return_value = list[Virtual]()
    handlers = list(logging.getLogger().handlers)
    yield ledfx
    ledfx.drawing.stop(5)
    assert logging.getLogger().handlers == handlers
    assert ledfx.drawing._recorders == ()


async def files_of(client: Client, query: str = "") -> dict[str, str]:
    said = await (await client.get(PACKAGE + query)).json()
    return {file["name"]: file["text"] for file in said["files"]}


async def state_of(client: Client) -> str:
    return (await (await client.get(PATH)).json())["state"]


def log_as_ledfx(text: str, *values: str) -> None:
    logger = logging.getLogger("ledfx.core")
    said_by = "ledfx.core", logging.DEBUG, core.__file__, 1
    logger.handle(logger.makeRecord(*said_by, text, values, None))


async def test_what_happens_until_somebody_stops_it_is_in_the_file(
    v2_client: Client, v2_ledfx: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    assert await state_of(v2_client) == "none"
    log_as_ledfx("Before")
    started = await (await v2_client.post(f"{PATH}/start")).json()
    assert (started["state"], started["ended_by_itself"]) == ("running", False)
    v2_ledfx.drawing.add(Drawn("Virtual a", lambda: 0.01, light_id="vrt_a"))
    log_as_ledfx("Meanwhile, and %s", "Zoes new light")  # it was renamed since
    assert "Meanwhile" in (await files_of(v2_client))["recording.log"]
    log_as_ledfx("Later")
    stopped = await (await v2_client.post(f"{PATH}/stop")).json()
    assert (stopped["state"], stopped["started_at"]) == (
        "stopped",
        started["started_at"],
    )
    log_as_ledfx("Afterwards")

    files = await files_of(v2_client)
    log = files["recording.log"]
    assert [one in log for one in ("Before", "Meanwhile", "Later", "Afterwards")] == [
        False,
        True,
        True,
        False,
    ]
    assert "frame," in files["frames.csv"]
    assert "Zoes" not in json.dumps(files)
    again = await files_of(v2_client)  # on another computer
    assert again["recording.txt"] == files["recording.txt"]


async def test_a_second_page_shares_the_one_that_runs(v2_client: Client) -> None:
    first = await (await v2_client.post(f"{PATH}/start")).json()
    second = await (await v2_client.post(f"{PATH}/start")).json()
    assert second["started_at"] == first["started_at"]
    await v2_client.post(f"{PATH}/stop")
    third = await (await v2_client.post(f"{PATH}/start")).json()
    assert third["state"] == "running"
    assert third["started_at"] > first["started_at"]
    await v2_client.delete(PATH)


async def test_whoever_throws_it_away_has_none(v2_client: Client) -> None:
    await v2_client.post(f"{PATH}/start")
    assert (await v2_client.delete(PATH)).status == 204
    assert (await v2_client.delete(PATH)).status == 204
    assert await state_of(v2_client) == "none"
    assert (await v2_client.post(f"{PATH}/stop")).status == 409


async def test_one_that_is_forgotten_ends_by_itself(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(problem_recording, "LONGEST_S", 0.05)
    await v2_client.post(f"{PATH}/start")
    async with asyncio.timeout(10):
        while (said := await (await v2_client.get(PATH)).json())["state"] == "running":
            pass
    assert (said["state"], said["ended_by_itself"]) == ("stopped", True)


async def test_one_that_nobody_wants_goes_after_a_while(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(problem_recording, "KEPT_FOR_S", 0.05)
    await v2_client.post(f"{PATH}/start")
    await v2_client.post(f"{PATH}/stop")
    async with asyncio.timeout(10):
        while await state_of(v2_client) != "none":
            pass


async def test_one_whose_lights_cant_be_read_any_more_still_ends(
    v2_client: Client, v2_ledfx: MagicMock
) -> None:
    await v2_client.post(f"{PATH}/start")
    v2_ledfx.virtuals.values.side_effect = RuntimeError
    assert (await v2_client.post(f"{PATH}/stop")).status == 200
    assert await state_of(v2_client) == "stopped"
    v2_ledfx.virtuals.values.side_effect = None
    await v2_client.post(f"{PATH}/start")
    v2_ledfx.virtuals.values.side_effect = RuntimeError
    assert (await v2_client.delete(PATH)).status == 204
    assert await state_of(v2_client) == "none"


async def test_a_file_that_is_made_meanwhile_is_among_what_happened(
    v2_client: Client,
) -> None:
    """Making it holds the lights up. Whoever makes one later should know why."""
    await v2_client.post(f"{PATH}/start")
    await files_of(v2_client)
    await v2_client.post(f"{PATH}/stop")
    figures = json.loads((await files_of(v2_client))["recording.json"])
    of_a_file = [
        one for one in figures["happened"] if one["what"] == support_package._A_FILE
    ]
    # Not the one that came after it. One that takes long is there more than once.
    assert of_a_file
    assert all(one["at_s"] <= figures["duration_s"] for one in of_a_file)
    await v2_client.delete(PATH)


async def test_a_file_that_is_still_being_made_is_in_the_next_recording_too(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    goes_on = threading.Event()

    def build_slowly(config_dir: str, facts: Facts) -> SupportPackage:
        assert goes_on.wait(10)
        return build(config_dir, facts)

    monkeypatch.setattr(support_package, "build", build_slowly)
    monkeypatch.setattr(support_package, "_NOTE_EVERY_S", 0.01)
    await v2_client.post(f"{PATH}/start")
    being_made = asyncio.create_task(files_of(v2_client))
    await until(lambda: bool(support_package._being_made))
    await v2_client.post(f"{PATH}/stop")
    await v2_client.post(f"{PATH}/start")
    await asyncio.sleep(0.1)
    await v2_client.post(f"{PATH}/stop")
    goes_on.set()
    await being_made
    figures = json.loads((await files_of(v2_client))["recording.json"])
    assert [
        one for one in figures["happened"] if one["what"] == support_package._A_FILE
    ]
    await v2_client.delete(PATH)


async def test_the_pages_hear_of_it(v2_client: Client, v2_ledfx: MagicMock) -> None:
    heard: list[Resource] = []

    def hear(event: ResourceChangedEvent) -> None:
        heard.append(event.resource)

    deliver_events(v2_ledfx)
    v2_ledfx.events.add_listener(hear, Event.RESOURCE_CHANGED)
    await v2_client.post(f"{PATH}/start")
    await until(lambda: len(heard) == 1)
    await v2_client.post(f"{PATH}/stop")
    await until(lambda: len(heard) == 2)
    await v2_client.delete(PATH)
    await until(lambda: len(heard) == 3)
    assert set(heard) == {Resource.PROBLEM_RECORDING}


async def test_whoever_only_wants_the_log_does_not_wait(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(recording, "RECORD_FOR_S", 1000.0)
    files = await files_of(v2_client, "?record=false")
    assert "ledfx.log" in files
    assert "recording.txt" not in files
