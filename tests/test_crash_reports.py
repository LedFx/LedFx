"""Crash reports: what is in one."""

import asyncio
import json
import logging
import os
import socket
import threading
from collections.abc import Iterator

import pytest
import requests
import sentry_sdk
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from sentry_sdk.envelope import Envelope
from sentry_sdk.transport import HttpTransport, Transport
from typing_extensions import override

from ledfx.api.config import ConfigEndpoint
from ledfx.api.schema import SchemaEndpoint
from ledfx.configuration.models import LedFxConfig
from ledfx.configuration.schema import export_schema
from ledfx.crash_reports import (
    start_crash_reports,
    stop_crash_reports,
)
from tests.test_utilities.fake_ledfx import fake_ledfx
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
    _LOGGER.warning(f"Device Anna's lamp at {in_her_bedroom} is slow")  # noqa: G004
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


def test_what_waits_when_the_user_says_no_is_not_sent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Closing Sentry's client alone would still send it."""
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


# ---- API v1, which is frozen ----


@pytest.mark.parametrize("name", ["check_for_updates"])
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
