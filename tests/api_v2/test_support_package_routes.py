"""GET /system/support-package: what one sees is what one saves, and nothing is kept."""

import asyncio
import base64
import io
import json
import logging
import threading
import zipfile
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient

from ledfx import core
from ledfx.api.v2 import recording
from ledfx.api.v2 import support_package as made_here
from ledfx.drawing import Drawn
from ledfx.integrations.mqtt import MQTT
from ledfx.log_records import RecordHandler
from ledfx.messages import Message
from ledfx.support_package import Facts, SupportPackage, build
from ledfx.support_package.recording import Recording
from ledfx.trouble import Trouble, TroubleCode
from ledfx.virtuals import Virtual
from tests.test_utilities.fake_ledfx import fake_ledfx

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

Client = TestClient[web.Request, web.Application]
PATH = "/api/v2/system/support-package"


@pytest.fixture
def v2_ledfx(tmp_path: Path) -> MagicMock:
    ledfx = fake_ledfx({"venues": {"ven_0000000001": {"name": "Zoes Bar"}}})
    ledfx.config_dir = str(tmp_path)
    ledfx.config_store.serialise.side_effect = lambda: (
        ledfx.config_store.data.model_dump_json()
    )
    ledfx.config_store.not_saved = None
    ledfx.devices.lights_off = False
    ledfx.virtuals.values.return_value = list[Virtual]()
    handler = RecordHandler(str(tmp_path / "ledfx.log"))
    handler.handle(
        logging.makeLogRecord(
            {"name": "ledfx.core", "module": "core", "msg": "Stopping LedFx."}
        )
    )
    handler.close()
    return ledfx


async def test_the_zip_has_the_files_that_are_shown(v2_client: Client) -> None:
    resp = await v2_client.get(PATH)
    assert resp.status == 200
    # It says much about a person's setup.
    assert resp.headers["Cache-Control"] == "no-store"
    said = await resp.json()
    assert said.keys() == {"file_name", "files", "zip_base64"}
    assert said["file_name"].startswith("ledfx-support-")
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(said["zip_base64"]))) as archive:
        saved = [
            {"name": name, "text": archive.read(name).decode()}
            for name in archive.namelist()
        ]
    assert saved == said["files"]
    texts = {file["name"]: file["text"] for file in said["files"]}
    assert list(texts) == [
        "read-me.txt",
        "about.json",
        "lights.json",
        "settings.json",
        "ledfx.log",
        "recording.txt",
        "recording.json",
        "recording.log",
        "frames.csv",
    ]
    assert "Stopping LedFx." in texts["ledfx.log"]
    assert json.loads(texts["about.json"])["made_by"] == "LedFx while it ran"
    settings = json.loads(texts["settings.json"])
    assert settings["venues"]["[Venue 1]"]["name"] == "[Venue 1]"
    assert "Zoes" not in json.dumps(said)


async def test_it_records_what_ledfx_does_meanwhile(
    v2_client: Client,
    v2_ledfx: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """All of the log and each draw, but only while it records."""
    monkeypatch.setattr(recording, "RECORD_FOR_S", 0.3)
    caplog.set_level(logging.DEBUG)  # as LedFx sets it: its handlers leave out more
    root, logger = logging.getLogger(), logging.getLogger("ledfx.core")
    handlers = list(root.handlers)
    written = RecordHandler(str(Path(v2_ledfx.config_dir) / "ledfx.log"))
    written.setLevel(logging.INFO)
    root.addHandler(written)
    v2_ledfx.drawing.add(Drawn("Virtual a", lambda: 0.01, light_id="vrt_a"))
    try:
        logger.debug("Before")
        making = asyncio.create_task(v2_client.get(PATH))
        async with asyncio.timeout(10):
            while len(root.handlers) == len(handlers) + 1:
                await asyncio.sleep(0.001)
        said_by = "ledfx.core", logging.DEBUG, core.__file__, 1  # as if LedFx did
        meanwhile = ("Meanwhile, and %s", ("Zoes light",), None)
        logger.handle(logger.makeRecord(*said_by, *meanwhile))
        said = await (await making).json()
        logger.debug("Afterwards")
    finally:
        root.removeHandler(written)
        written.close()
        v2_ledfx.drawing.stop(5)

    assert root.handlers == handlers
    assert v2_ledfx.drawing._recorders == ()
    texts = {file["name"]: file["text"] for file in said["files"]}
    assert "Meanwhile" in texts["recording.log"]
    assert "Before" not in texts["recording.log"]
    assert "Meanwhile" not in texts["ledfx.log"]
    assert texts["frames.csv"].count("frame,") > 5
    assert "Zoes" not in json.dumps(said)


async def test_whoever_asks_while_it_records_gets_that_one(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(recording, "RECORD_FOR_S", 0.3)
    recorded: list[object] = []
    record = recording.record_for_a_while

    async def counted(ledfx: "LedFxCore") -> Recording:
        recorded.append(ledfx)
        return await record(ledfx)

    monkeypatch.setattr(made_here, "record_for_a_while", counted)
    first = asyncio.create_task(v2_client.get(PATH))
    await until_built(recorded)
    answers = [await v2_client.get(PATH), await first]
    assert len(recorded) == 1
    assert await answers[0].text() == await answers[1].text()


async def test_it_is_made_without_a_recording_when_that_fails(
    v2_client: Client, v2_ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    failing = MagicMock(side_effect=RuntimeError("Zoes light"))
    monkeypatch.setattr(v2_ledfx.preview_sampler, "record", failing)
    handlers = list(logging.getLogger().handlers)
    texts = {
        file["name"]: file["text"]
        for file in (await (await v2_client.get(PATH)).json())["files"]
    }
    assert logging.getLogger().handlers == handlers
    assert "RuntimeError" in texts["recording.txt"]
    assert "Stopping LedFx." in texts["ledfx.log"]
    assert "Zoes" not in json.dumps(texts)


async def test_it_is_made_when_a_part_of_ledfx_is_broken(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = MagicMock(side_effect=RuntimeError("Zoes light"))
    monkeypatch.setattr(made_here, "list_devices", broken)
    said = await (await v2_client.get(PATH)).json()
    lights = json.loads(said["files"][2]["text"])
    assert lights["devices"] == {"not_known": "RuntimeError"}
    assert "Zoes" not in json.dumps(said)


async def test_a_connection_says_why_it_does_not_work(
    v2_client: Client, v2_ledfx: MagicMock
) -> None:
    settings = {"name": "Zoes broker", "password": "Zoes key"}
    mqtt = MQTT(v2_ledfx, MQTT.config_model().model_validate(settings), True, {})
    mqtt._id, mqtt._type = "int_0000000001", "mqtt"
    refused = Message("a_key", "{name} refused the login.", name="Zoes broker")
    mqtt._trouble = Trouble(refused, datetime.now(UTC), TroubleCode.WRONG_LOGIN)
    v2_ledfx.integrations.values.return_value = [mqtt]
    v2_ledfx.integrations.get.return_value = mqtt
    v2_ledfx.integrations.not_loaded.return_value = list[object]()

    said = await (await v2_client.get(PATH)).json()

    [shown] = json.loads(said["files"][2]["text"])["connections"]
    assert shown.pop("trouble_since")
    assert shown == {
        "connection": "[...]",  # it is in no setting here
        "type": "mqtt",
        "active": True,
        "status": "failed",
        "trouble": "a_key",
        "trouble_code": "wrong_login",
    }
    assert "Zoes" not in json.dumps(said)


async def test_what_ones_own_device_says_is_not_shown(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    class ZoesError(Exception):
        pass

    monkeypatch.setattr(made_here, "list_devices", MagicMock(side_effect=ZoesError))
    said = await (await v2_client.get(PATH)).json()
    assert json.loads(said["files"][2]["text"])["devices"] == {"not_known": "[...]"}


@pytest.fixture
def slow_build(monkeypatch: pytest.MonkeyPatch) -> tuple[list[str], threading.Event]:
    """What was built, and the event that lets it finish."""
    built: list[str] = []
    go_on = threading.Event()

    def slow(config_dir: str, facts: Facts | None = None) -> SupportPackage:
        built.append(config_dir)
        assert go_on.wait(10)
        return build(config_dir, facts)

    monkeypatch.setattr(made_here, "build", slow)
    return built, go_on


async def until_built(built: Sequence[object], times: int = 1) -> None:
    async with asyncio.timeout(10):
        while len(built) < times:
            await asyncio.sleep(0.01)


async def test_two_at_once_get_the_same_one(
    v2_client: Client, slow_build: tuple[list[str], threading.Event]
) -> None:
    built, go_on = slow_build
    first = asyncio.create_task(v2_client.get(PATH))
    await until_built(built)
    second = asyncio.create_task(v2_client.get(PATH))
    await asyncio.sleep(0.1)
    go_on.set()
    answers = [await (await one).text() for one in (first, second)]
    assert len(built) == 1
    assert answers[0] == answers[1]


async def test_nothing_is_left_of_one_whose_page_was_closed(
    v2_client: Client,
    slow_build: tuple[list[str], threading.Event],
) -> None:
    built, go_on = slow_build
    closed = asyncio.create_task(v2_client.get(PATH))
    await until_built(built)
    closed.cancel()
    go_on.set()
    async with asyncio.timeout(10):
        while made_here._being_made:
            await asyncio.sleep(0.01)
    # The next one is made anew.
    assert (await v2_client.get(PATH)).status == 200
    assert len(built) == 2


async def test_a_failure_does_not_stay(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(made_here, "build", MagicMock(side_effect=OSError("disk")))
    assert (await v2_client.get(PATH)).status == 500
    monkeypatch.setattr(made_here, "build", build)
    assert (await v2_client.get(PATH)).status == 200
