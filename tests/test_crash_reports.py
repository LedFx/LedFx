"""Crash reports: what is in one, and that none goes out without a yes."""

import asyncio
import json
import logging
import os
import socket
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import requests
import sentry_sdk
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from pydantic import ValidationError
from sentry_sdk.envelope import Envelope
from sentry_sdk.spotlight import SpotlightClient
from sentry_sdk.transport import HttpTransport, Transport
from typing_extensions import override

from ledfx.api.config import ConfigEndpoint
from ledfx.api.schema import SchemaEndpoint
from ledfx.configuration.migrations import CURRENT_SCHEMA_VERSION
from ledfx.configuration.models import RESTART_FIELDS, LedFxConfig
from ledfx.configuration.schema import export_schema
from ledfx.configuration.store import ConfigStore
from ledfx.core import LedFxCore
from ledfx.crash_reports import (
    example_report,
    start_crash_reports,
    stop_crash_reports,
)
from ledfx.log_queue import LogQueue
from tests.test_utilities.fake_ledfx import fake_ledfx, give_real_store
from tests.v1_golden.harness import build_app

_LOGGER = logging.getLogger("ledfx.test")


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[Envelope]]:
    """Everything a release hands to Sentry's transport, in place of sending."""
    envelopes: list[Envelope] = []

    class Recorder(Transport):
        @override
        def capture_envelope(self, envelope: Envelope) -> None:
            envelopes.append(envelope)

    monkeypatch.setenv("IS_RELEASE", "true")
    monkeypatch.setattr("ledfx.crash_reports._ReportSender", Recorder)
    # As LedFx sets the root logger.
    monkeypatch.setattr(_LOGGER, "level", logging.DEBUG)
    with sentry_sdk.isolation_scope():
        yield envelopes
        stop_crash_reports()


def reports(sent: list[Envelope]) -> list[dict[str, object]]:
    """Each report as it goes out."""
    found = [envelope.get_event() for envelope in sent]
    return [json.loads(json.dumps(event)) for event in found if event is not None]


def fail(error: Exception) -> None:
    try:
        raise error
    except Exception:
        _LOGGER.exception("Exception in core event loop")


# ---- what is in a report ----


@pytest.mark.parametrize("error", [ConnectionResetError, ConnectionAbortedError])
def test_client_disconnects_are_not_sent(
    sent: list[Envelope], error: type[OSError]
) -> None:
    start_crash_reports()
    fail(error("peer went away"))
    sentry_sdk.capture_exception(error("peer went away"))
    assert sent == []


def test_an_audio_servers_faults_are_not_sent(sent: list[Envelope]) -> None:
    start_crash_reports()
    logging.getLogger("aiosendspin.client.connection").error("Protocol error")
    assert sent == []


def test_a_report_says_what_went_wrong_and_where(sent: list[Envelope]) -> None:
    start_crash_reports()
    logging.getLogger("ledfx.core").warning("Adding device %s", "Anna's bedroom")
    fail(OSError(28, "No space left on device"))

    [report] = reports(sent)
    text = json.dumps(report)
    assert '"type": "OSError"' in text
    assert '"value": "ENOSPC"' in text
    assert "tests/test_crash_reports.py" in text
    # The line of the log before it.
    assert "ledfx.core, test_a_report_says_what_went_wrong_and_where, line" in text
    assert str(report["release"]).startswith("ledfx@")


def test_a_report_holds_only_the_parts_that_are_named(sent: list[Envelope]) -> None:
    start_crash_reports()
    scope = sentry_sdk.get_isolation_scope()
    scope.set_user({"id": "anna"})
    scope.set_tag("room", "bedroom")
    scope.set_extra("more", "bedroom")
    scope.set_context("home", {"room": "bedroom"})
    fail(RuntimeError("boom"))

    [report] = reports(sent)
    assert set(report) == {
        "event_id",
        "timestamp",
        "platform",
        "level",
        "release",
        "environment",
        "sdk",
        "contexts",
        "logentry",
        "exception",
        "breadcrumbs",
    }
    contexts = report["contexts"]
    assert isinstance(contexts, dict)
    assert set(contexts) == {"runtime", "os"}
    assert set(contexts["os"]) == {"name"}


def test_a_report_holds_nothing_about_the_user_or_the_computer(
    sent: list[Envelope],
) -> None:
    song = os.path.expanduser("~/Music/Anna and Tom's wedding.mp3")
    in_her_bedroom = "192.0.2.50"
    start_crash_reports()
    _LOGGER.info("Adding device %s at %s", "Anna's lamp", in_her_bedroom)
    _LOGGER.warning(f"Device Anna's lamp at {in_her_bedroom} is slow")  # noqa: G004 - a message already filled in
    logging.getLogger("a.library").warning("Slow", extra={"peer": "Anna's lamp"})
    _LOGGER.error("Could not reach %s at %s", "Anna's lamp", in_her_bedroom)
    fail(FileNotFoundError(2, "No such file or directory", song))
    fail(OSError(f"{socket.gethostname()} can't reach {in_her_bedroom}"))

    assert len(reports(sent)) == 3
    text = json.dumps(reports(sent))
    home, here = os.path.expanduser("~"), os.path.dirname(__file__)
    for personal in ("Anna", in_her_bedroom, home, here, socket.gethostname()):
        assert json.dumps(personal)[1:-1] not in text


@pytest.mark.parametrize("path", ["/srv/anna/my_effect.py", "C:\\anna\\my_effect.py"])
def test_a_report_names_code_outside_of_a_package_without_its_folder(
    sent: list[Envelope], path: str
) -> None:
    start_crash_reports()
    code = compile("raise RuntimeError('boom')", path, "exec")
    try:
        exec(code, {})  # noqa: S102 - code that is in no package
    except RuntimeError:
        _LOGGER.exception("An effect failed")
    [report] = reports(sent)
    text = json.dumps(report)
    assert '"filename": "my_effect.py"' in text
    assert "anna" not in text


def test_a_report_has_the_stack_of_an_error_without_an_exception(
    sent: list[Envelope],
) -> None:
    start_crash_reports()
    _LOGGER.error("Not on the loop", stack_info=True)
    [report] = reports(sent)
    text = json.dumps(report)
    assert "test_a_report_has_the_stack_of_an_error" in json.dumps(report["threads"])
    assert os.path.dirname(__file__) not in text


async def test_a_report_holds_nothing_of_the_request(sent: list[Envelope]) -> None:
    async def handler(_request: web.Request) -> web.Response:
        raise RuntimeError("boom")

    start_crash_reports()
    app = web.Application()
    app.router.add_get("/api/assets/download", handler)
    async with TestClient(TestServer(app)) as client:
        await client.get(
            "/api/assets/download",
            params={"path": "http://me:5ec2e7@ha.example/a.png"},
            headers={"Referer": "http://ha.example/?token=5ec2e7"},
        )

    [report] = reports(sent)
    text = json.dumps(report)
    assert "RuntimeError" in text
    for part in ("ha.example", "5ec2e7", "/api/assets", "127.0.0.1"):
        assert part not in text


def test_no_text_is_in_a_report(sent: list[Envelope]) -> None:
    """Any text can hold a name, an address or a password."""
    start_crash_reports()
    noted = RuntimeError("Anna 1")
    noted.add_note("Anna 2")
    noted.__cause__ = OSError("Anna 3", "Anna 4", "Anna 5")
    fail(ExceptionGroup("Anna 6", [noted, KeyError("Anna 7")]))
    sentry_sdk.capture_exception(ValueError("Anna 8"))
    _LOGGER.error("Anna 9")
    _LOGGER.error("Anna 10 %s", "Anna 11", stack_info=True)

    assert len(reports(sent)) == 4
    text = json.dumps(reports(sent))
    for kind in ("RuntimeError", "OSError", "ExceptionGroup", "KeyError", "ValueError"):
        assert f'"type": "{kind}"' in text
    assert "Anna" not in text


def test_the_name_of_a_logger_shows_only_when_it_is_a_module(
    sent: list[Envelope],
) -> None:
    """A library can name one after what it talks to."""
    logger = logging.getLogger("a.library.annas-phone")
    start_crash_reports()
    logger.warning("Slow")
    logger.error("Gone")
    [report] = reports(sent)
    text = json.dumps(report)
    assert text.count("test_crash_reports, test_the_name_of_a_logger_shows") == 2
    assert "annas-phone" not in text


async def test_a_failed_callback_is_reported_without_its_arguments(
    sent: list[Envelope],
) -> None:
    """The text that asyncio logs for one shows them."""

    def callback(_device: str, _login: dict[str, str]) -> None:
        raise RuntimeError("boom")

    start_crash_reports()
    asyncio.get_running_loop().call_soon(callback, "Anna's lamp", {"key": "5ec2e7"})
    await asyncio.sleep(0)

    [report] = reports(sent)
    text = json.dumps(report)
    assert "RuntimeError" in text
    assert "Anna" not in text
    assert "5ec2e7" not in text


async def test_nothing_but_reports_goes_out(sent: list[Envelope]) -> None:
    """No count of requests, and no header of Sentry's on LedFx's own ones."""
    received: list[str] = []

    async def handler(request: web.Request) -> web.Response:
        received.extend(name.lower() for name in request.headers)
        return web.Response()

    start_crash_reports()
    app = web.Application()
    app.router.add_get("/", handler)
    async with TestClient(TestServer(app)) as client:
        await client.get("/")
        await asyncio.to_thread(requests.get, str(client.make_url("/")), timeout=5)
    client_of_sentry = sentry_sdk.get_client()
    client_of_sentry.flush()
    assert client_of_sentry.options["auto_session_tracking"] is False
    assert client_of_sentry.options["include_local_variables"] is False
    assert client_of_sentry.options["send_client_reports"] is False
    assert set(client_of_sentry.integrations) == {
        "atexit",
        "dedupe",
        "excepthook",
        "logging",
        "threading",
    }

    assert sent == []
    assert {"sentry-trace", "baggage"}.isdisjoint(received)


def test_the_example_is_what_a_real_report_looks_like(sent: list[Envelope]) -> None:
    example = example_report()
    assert sent == []

    start_crash_reports()
    _LOGGER.info("Adding device %s", "Kitchen")
    fail(OSError(28, "No space left on device"))
    [report] = reports(sent)
    # The example is an error that nobody logged.
    assert set(example) == set(report) - {"logentry"}
    text = json.dumps(example)
    assert "ENOSPC" in text
    assert "ledfx.devices, example_report, line" in text
    for personal in ("Kitchen", "192.0.2.20", os.path.expanduser("~")):
        assert personal not in text


def test_an_example_sends_nothing_later_either(sent: list[Envelope]) -> None:
    example_report()
    fail(RuntimeError("boom"))
    assert sent == []


# ---- variables of Sentry's on the computer ----


def test_the_name_of_an_environment_is_not_in_a_report(
    sent: list[Envelope], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SENTRY_ENVIRONMENT", "Anna's")
    start_crash_reports()
    fail(RuntimeError("boom"))
    [report] = reports(sent)
    assert report["environment"] == "production"


def test_no_copy_of_a_report_goes_to_spotlight(
    sent: list[Envelope], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A program for developers, which shows what the SDK sends."""
    copies: list[Envelope] = []

    def keep(_spotlight: SpotlightClient, envelope: Envelope) -> None:
        copies.append(envelope)

    monkeypatch.setattr(SpotlightClient, "capture_envelope", keep)
    monkeypatch.setenv("SENTRY_SPOTLIGHT", "http://127.0.0.1:9/stream")
    example_report()
    start_crash_reports()
    fail(RuntimeError("boom"))
    assert len(sent) == 1
    assert copies == []


# ---- when one goes out ----


@pytest.fixture
def make_core(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Callable[..., LedFxCore]]:
    monkeypatch.setattr(LogQueue, "install", MagicMock())
    monkeypatch.setattr("ledfx.core.HttpServer", MagicMock())
    cores: list[LedFxCore] = []

    def make(stored: dict[str, object] | None = None, **kwargs: bool) -> LedFxCore:
        if stored is not None:
            (tmp_path / "config.json").write_text(json.dumps(stored))
        core = LedFxCore(str(tmp_path), **kwargs)
        cores.append(core)
        return core

    yield make
    for core in cores:
        core.thread_executor.shutdown()
        core.loop.close()
    asyncio.set_event_loop(None)


def let_listeners_run(core: LedFxCore) -> None:
    core.loop.run_until_complete(asyncio.sleep(0))


@pytest.mark.parametrize(
    ("stored", "goes_out"),
    [
        ({}, False),
        ({"crash_reports": None}, False),
        ({"crash_reports": False}, False),
        ({"crash_reports": "maybe"}, False),
        ({"crash_reports": True}, True),
    ],
)
def test_only_a_yes_sends_reports(
    sent: list[Envelope],
    make_core: Callable[..., LedFxCore],
    stored: dict[str, object],
    goes_out: bool,
) -> None:
    make_core(stored)
    fail(RuntimeError("boom"))
    assert len(reports(sent)) == goes_out


def test_a_config_that_does_not_load_is_no_yes(
    sent: list[Envelope], make_core: Callable[..., LedFxCore], tmp_path: Path
) -> None:
    (tmp_path / "config.json").write_text('{"crash_reports": true')
    make_core()
    fail(RuntimeError("boom"))
    assert sent == []


def test_offline_wins_over_a_yes(
    sent: list[Envelope], make_core: Callable[..., LedFxCore]
) -> None:
    core = make_core({"crash_reports": True}, offline_mode=True)
    core.settings.update({"crash_reports": False})
    core.settings.update({"crash_reports": True})
    let_listeners_run(core)
    fail(RuntimeError("boom"))
    assert sent == []


def test_a_change_holds_at_once(
    sent: list[Envelope], make_core: Callable[..., LedFxCore]
) -> None:
    core = make_core({})
    for answer, so_far in ((True, 1), (False, 1), (True, 2), (None, 2)):
        core.settings.update({"crash_reports": answer})
        let_listeners_run(core)
        fail(RuntimeError(f"boom {answer}"))
        assert len(reports(sent)) == so_far
    assert "crash_reports" not in RESTART_FIELDS


def test_a_restart_without_a_yes_stops_the_reports(
    sent: list[Envelope], make_core: Callable[..., LedFxCore]
) -> None:
    """A reset restarts LedFx in the same process."""
    make_core({"crash_reports": True})
    make_core({})
    fail(RuntimeError("boom"))
    assert sent == []


@pytest.mark.parametrize("answer", [True, False])
def test_the_answer_on_the_command_line_is_stored(
    sent: list[Envelope],
    make_core: Callable[..., LedFxCore],
    tmp_path: Path,
    answer: bool,
) -> None:
    make_core({"crash_reports": not answer}, crash_reports=answer)
    fail(RuntimeError("boom"))
    assert len(reports(sent)) == answer
    stored = json.loads((tmp_path / "config.json").read_text())
    assert stored["crash_reports"] is answer


@pytest.mark.parametrize(
    ("said", "before", "after"),
    [
        ("yes", None, True),
        ("yes\r\n", False, True),
        ("no", True, False),
        ("", None, None),
        ("\xff", None, None),
        ("perhaps", True, True),
    ],
)
def test_the_answer_given_in_the_setup_counts_once(
    sent: list[Envelope],
    make_core: Callable[..., LedFxCore],
    tmp_path: Path,
    said: str,
    before: bool | None,
    after: bool | None,
) -> None:
    left_by_the_setup = tmp_path / "crash-reports-answer.txt"
    left_by_the_setup.write_bytes(said.encode("latin-1"))
    core = make_core({"crash_reports": before})
    assert core.config.crash_reports is after
    assert not left_by_the_setup.exists()
    fail(RuntimeError("boom"))
    assert len(reports(sent)) == (after is True)

    stored = json.loads((tmp_path / "config.json").read_text())
    assert stored["crash_reports"] is after


@pytest.mark.parametrize(("said", "after"), [("yes", None), ("no", False)])
def test_only_a_no_counts_when_its_file_can_not_be_deleted(
    sent: list[Envelope],
    make_core: Callable[..., LedFxCore],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    said: str,
    after: bool | None,
) -> None:
    """A yes that stays would undo a later no at every start."""

    def refuse(_path: str) -> None:
        raise PermissionError

    (tmp_path / "crash-reports-answer.txt").write_text(said)
    monkeypatch.setattr("ledfx.setup_answers.os.remove", refuse)
    before = None if said == "yes" else True
    assert make_core({"crash_reports": before}).config.crash_reports is after
    fail(RuntimeError("boom"))
    assert sent == []


@pytest.mark.parametrize(
    ("said", "counts", "stays"), [("yes", None, False), ("no", False, True)]
)
def test_only_a_no_counts_when_the_config_can_not_be_saved(
    sent: list[Envelope],
    make_core: Callable[..., LedFxCore],
    tmp_path: Path,
    said: str,
    counts: bool | None,
    stays: bool,
) -> None:
    """A yes has to be stored, so LedFx asks again. A no waits until it can be."""
    left_by_the_setup = tmp_path / "crash-reports-answer.txt"
    left_by_the_setup.write_text(said)
    (tmp_path / "config.json").write_text("{ broken")
    assert make_core().config.crash_reports is counts
    assert left_by_the_setup.exists() is stays
    fail(RuntimeError("boom"))
    assert sent == []


def test_a_no_waits_until_it_is_written(
    make_core: Callable[..., LedFxCore],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """As on a full disk: config.json still says yes, and the next start reads it."""
    files = [
        tmp_path / "crash-reports-answer.txt",
        tmp_path / "check-for-updates-answer.txt",
    ]
    for left_by_the_setup in files:
        left_by_the_setup.write_text("no")
    yes = {"crash_reports": True, "check_for_updates": True}
    with monkeypatch.context() as full_disk:
        full_disk.setattr(ConfigStore, "_write", MagicMock(side_effect=OSError))
        core = make_core({"schema_version": CURRENT_SCHEMA_VERSION, **yes})
    assert core.config.crash_reports is core.config.check_for_updates is False
    assert all(left_by_the_setup.exists() for left_by_the_setup in files)

    core = make_core()
    assert core.config.crash_reports is core.config.check_for_updates is False
    assert not any(left_by_the_setup.exists() for left_by_the_setup in files)


def test_the_command_line_has_the_last_word_over_the_setup(
    make_core: Callable[..., LedFxCore], tmp_path: Path
) -> None:
    (tmp_path / "crash-reports-answer.txt").write_text("yes")
    assert make_core({}, crash_reports=False).config.crash_reports is False
    assert make_core().config.crash_reports is False


# ---- the look for updates, which needs an answer too ----


@pytest.mark.parametrize(
    ("said", "before", "after"),
    [("yes", None, True), ("no", True, False), ("perhaps", None, None)],
)
def test_the_setup_answers_both_questions(
    make_core: Callable[..., LedFxCore],
    tmp_path: Path,
    said: str,
    before: bool | None,
    after: bool | None,
) -> None:
    left_by_the_setup = tmp_path / "check-for-updates-answer.txt"
    left_by_the_setup.write_text(said)
    (tmp_path / "crash-reports-answer.txt").write_text("no")
    version = CURRENT_SCHEMA_VERSION
    make_core({"schema_version": version, "check_for_updates": before})
    assert not left_by_the_setup.exists()
    stored = json.loads((tmp_path / "config.json").read_text())
    assert stored["check_for_updates"] is after
    assert stored["crash_reports"] is False


@pytest.mark.parametrize("answer", [True, False])
def test_the_command_line_answers_for_the_look_too(
    make_core: Callable[..., LedFxCore], tmp_path: Path, answer: bool
) -> None:
    left_by_the_setup = tmp_path / "check-for-updates-answer.txt"
    left_by_the_setup.write_text("no" if answer else "yes")
    core = make_core({}, check_for_updates=answer)
    assert core.config.check_for_updates is answer
    assert core.config.crash_reports is None
    assert make_core().config.check_for_updates is answer


def test_one_change_answers_both_questions(
    sent: list[Envelope],
    make_core: Callable[..., LedFxCore],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked = asyncio.Event()

    def look() -> None:
        if core.config.check_for_updates:
            core.loop.call_soon_threadsafe(asked.set)

    async def answer() -> None:
        looking = asyncio.create_task(core.updates.look_every_day(look))
        await asyncio.sleep(0.05)
        assert not asked.is_set()
        with pytest.raises(ValidationError):
            core.settings.update({"crash_reports": True, "check_for_updates": "often"})
        assert core.config.crash_reports is core.config.check_for_updates is None
        core.settings.update({"crash_reports": True, "check_for_updates": True})
        async with asyncio.timeout(5):
            await asked.wait()
        looking.cancel()

    core = make_core({})
    core.loop.run_until_complete(answer())
    fail(RuntimeError("boom"))
    assert len(reports(sent)) == 1


@pytest.mark.parametrize("print_them", ["0", "1"])
def test_what_waits_when_the_user_says_no_is_not_sent(
    monkeypatch: pytest.MonkeyPatch, print_them: str
) -> None:
    """Closing Sentry's client alone would still send it. The SDK can print what it
    sends, for developers, and then has a transport of its own around LedFx's."""
    monkeypatch.setenv("SENTRY_PRINT_ENVELOPES", print_them)
    sending, let_go = threading.Event(), threading.Event()
    requests: list[bytes] = []

    def send(_transport: HttpTransport, body: bytes, **_kwargs: object) -> None:
        requests.append(body)
        sending.set()
        let_go.wait(10)

    monkeypatch.setattr(HttpTransport, "_send_request", send)
    start_crash_reports()
    try:
        fail(RuntimeError("first"))
        assert sending.wait(10)
        fail(RuntimeError("second"))
        [worker] = [
            thread
            for thread in threading.enumerate()
            if thread.name == "sentry-sdk.BackgroundWorker"
        ]
    finally:
        stop_crash_reports()
        let_go.set()
    worker.join(10)
    assert not worker.is_alive()
    assert len(requests) == 1


@pytest.mark.parametrize("take_access_settings", [True, False])
@pytest.mark.parametrize("own", [None, False, True])
@pytest.mark.parametrize("name", ["crash_reports", "check_for_updates"])
async def test_an_import_keeps_the_answer_ledfx_has(
    tmp_path: Path, name: str, own: bool | None, take_access_settings: bool
) -> None:
    ledfx = fake_ledfx()
    store = give_real_store(ledfx, tmp_path)
    setattr(store.data, name, own)
    theirs = {"schema_version": CURRENT_SCHEMA_VERSION, name: own is not True}
    await ledfx.settings.import_config(
        {**theirs, "ui_brightness_boost": 0.5},
        take_access_settings=take_access_settings,
    )
    assert store.data.ui_brightness_boost == 0.5
    assert getattr(store.data, name) is own


async def test_a_reset_forgets_the_answers(tmp_path: Path) -> None:
    ledfx = fake_ledfx()
    store = give_real_store(ledfx, tmp_path)
    store.data.crash_reports = store.data.check_for_updates = True
    await ledfx.settings.reset()
    assert store.data.crash_reports is None
    assert store.data.check_for_updates is None


# ---- API v1, which is frozen ----


@pytest.mark.parametrize("name", ["crash_reports", "check_for_updates"])
async def test_v1_neither_shows_nor_takes_the_setting(name: str) -> None:
    ledfx = fake_ledfx()
    before = getattr(ledfx.config, name)
    app = build_app(ledfx, [ConfigEndpoint, SchemaEndpoint])
    async with TestClient(TestServer(app)) as client:
        config = await (await client.get("/api/config")).text()
        form = await (await client.get("/api/schema", json="core")).text()
        answers = [
            await (await client.put("/api/config", json={key: False})).text()
            for key in (name, "no_such_setting")
        ]
    for shown in (config, form, str(export_schema(LedFxConfig))):
        assert "visualisation_fps" in shown
        assert name not in shown
    assert answers[0] == answers[1].replace("no_such_setting", name)
    assert getattr(ledfx.config, name) == before
