"""Crash reports: what is in one, and that none goes out without a yes."""

import asyncio
import gzip
import inspect
import json
import logging
import os
import re
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import requests
import sentry_sdk
import sentry_sdk.logger
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from pydantic import ValidationError
from sentry_sdk.consts import EndpointType
from sentry_sdk.crons import capture_checkin
from sentry_sdk.envelope import Envelope
from sentry_sdk.integrations import logging as sentry_logging
from sentry_sdk.spotlight import SpotlightClient
from sentry_sdk.transport import HttpTransport
from sentry_sdk.types import Event
from typing_extensions import override

from ledfx.__main__ import log_the_end_of_a_thread
from ledfx.api.config import ConfigEndpoint
from ledfx.api.schema import SchemaEndpoint
from ledfx.configuration.jsonshape import as_dict, as_list
from ledfx.configuration.migrations import CURRENT_SCHEMA_VERSION
from ledfx.configuration.models import RESTART_FIELDS, LedFxConfig
from ledfx.configuration.schema import export_schema
from ledfx.configuration.store import ConfigStore
from ledfx.core import LedFxCore
from ledfx.crash_reports import (
    MOST_KINDS,
    _ReportSender,
    _SentLately,
    clean_report,
    example_report,
    start_crash_reports,
    stop_crash_reports,
)
from ledfx.log_queue import LogQueue
from ledfx.virtuals import Virtual
from tests.test_utilities.fake_ledfx import fake_ledfx, give_real_store
from tests.test_utilities.logged import logged
from tests.test_utilities.virtuals_core import (
    add_virtual,
    install_virtuals,
    stop_virtuals,
)
from tests.v1_golden.harness import build_app

_LOGGER = logging.getLogger("ledfx.test")


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[Envelope]]:
    """Everything a release would send."""
    envelopes: list[Envelope] = []

    def keep(_sender: HttpTransport, envelope: Envelope) -> None:
        envelopes.append(envelope)

    monkeypatch.setenv("IS_RELEASE", "true")
    monkeypatch.setattr(HttpTransport, "capture_envelope", keep)
    # As LedFx sets the root logger.
    monkeypatch.setattr(_LOGGER, "level", logging.DEBUG)
    with sentry_sdk.isolation_scope():
        yield envelopes
        stop_crash_reports()


def reports(sent: list[Envelope]) -> list[dict[str, object]]:
    """Each report as it goes out."""
    found = [envelope.get_event() for envelope in sent]
    return [json.loads(json.dumps(event)) for event in found if event is not None]


def names_in(part: object, path: str = "") -> set[str]:
    """The name of every entry in part, with the names that lead to it."""
    if isinstance(part, dict) and part:
        return {
            name
            for key, value in part.items()
            for name in names_in(value, f"{path}.{key}" if path else key)
        }
    if isinstance(part, list) and part:
        return {name for value in part for name in names_in(value, path)}
    return {path}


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


def numbers_of_log_lines(report: dict[str, object], logger: str) -> list[int]:
    """The numbers in what a report says of this logger's lines: where in the file
    they were logged."""
    crumbs = as_list(as_dict(report["breadcrumbs"])["values"])
    places = [str(as_dict(crumb)["message"]) for crumb in crumbs]
    told = " ".join(place for place in places if place.startswith(logger))
    return [int(number) for number in re.findall(r"\d+", told)]


def test_a_report_says_what_went_wrong_and_where(
    sent: list[Envelope], caplog: pytest.LogCaptureFixture
) -> None:
    start_crash_reports()
    logging.getLogger("ledfx.core").warning("Adding device %s", "Anna's bedroom")
    fail(OSError(28, "No space left on device"))

    [report] = reports(sent)
    text = json.dumps(report)
    assert '"type": "OSError"' in text
    assert '"value": "ENOSPC"' in text
    assert "tests/test_crash_reports.py" in text
    # The line of the log before it.
    assert "ledfx.core, test_a_report_says_what_went_wrong_and_where" in text
    [warning] = logged(caplog, "ledfx.core")
    assert numbers_of_log_lines(report, "ledfx.core") == [warning.lineno]
    assert str(report["release"]).startswith("ledfx@")


def test_a_report_holds_only_the_parts_that_are_named(sent: list[Envelope]) -> None:
    start_crash_reports()
    scope = sentry_sdk.get_isolation_scope()
    scope.set_user({"id": "anna"})
    scope.set_tag("room", "bedroom")
    scope.set_extra("more", "bedroom")
    scope.set_context("home", {"room": "bedroom"})
    failed = RuntimeError("boom")
    failed.__cause__ = OSError(28, "No space left on device")
    _LOGGER.info("Adding device %s", "Anna's lamp")
    fail(ExceptionGroup("two", [failed, KeyError("a")]))

    [report] = reports(sent)
    error = "exception.values"
    assert names_in(report) == {
        "event_id",
        "timestamp",
        "platform",
        "level",
        "release",
        "environment",
        "sdk.name",
        "sdk.version",
        "sdk.packages.name",
        "sdk.packages.version",
        "sdk.integrations",
        "contexts.runtime.name",
        "contexts.runtime.version",
        "contexts.os.name",
        "tags.thread",
        "logentry.message",
        f"{error}.type",
        f"{error}.module",
        f"{error}.value",
        f"{error}.mechanism.type",
        f"{error}.mechanism.handled",
        f"{error}.mechanism.exception_id",
        f"{error}.mechanism.parent_id",
        f"{error}.mechanism.is_exception_group",
        f"{error}.mechanism.source",
        f"{error}.stacktrace.frames",  # of an error that nobody raised
        f"{error}.stacktrace.frames.function",
        f"{error}.stacktrace.frames.module",
        f"{error}.stacktrace.frames.lineno",
        f"{error}.stacktrace.frames.in_app",
        f"{error}.stacktrace.frames.filename",
        "breadcrumbs.values.type",
        "breadcrumbs.values.level",
        "breadcrumbs.values.timestamp",
        "breadcrumbs.values.message",
    }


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


def test_a_report_has_the_stack_of_an_error_that_asks_for_it(
    sent: list[Envelope],
) -> None:
    start_crash_reports()
    _LOGGER.error("Not good")
    _LOGGER.error("Not on the loop", stack_info=True)
    [without, report] = reports(sent)
    assert "threads" not in without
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
    sender = threading.Thread(
        name="Sender: Anna 12",
        target=lambda: _LOGGER.error("Anna 13", stack_info=True),
    )
    sender.start()
    sender.join()

    assert len(reports(sent)) == 5
    text = json.dumps(reports(sent))
    for kind in ("RuntimeError", "OSError", "ExceptionGroup", "KeyError", "ValueError"):
        assert f'"type": "{kind}"' in text
    assert "Anna" not in text


def in_a_thread(name: str, work: Callable[[], object]) -> None:
    thread = threading.Thread(target=work, name=name)
    thread.start()
    thread.join()


@pytest.mark.parametrize(
    ("name", "shown"),
    [
        ("Sender: Anna", "Sender"),
        ("Name lookup: annas-nas", "Name lookup"),
        ("Worker_3", "Worker"),
        ("Main loop", "Main loop"),
        ("Drawing 2", "Drawing 2"),
        ("Audio: Sendspin", "Audio: Sendspin"),
        ("Audio: Anna", "other"),
        ("Drawing 1 after hang", "Drawing 1"),
        ("Drawing 1 after hang 2", "Drawing 1"),
        ("Drawing slow lights after hang", "Drawing slow lights"),
        ("Drawing 3", "other"),
        ("Dummy-1", "other"),
        ("Anna: Sender", "other"),
        ("Sender Anna", "other"),
        ("", "other"),
    ],
)
def test_a_report_says_what_the_thread_does_and_not_for_what(
    sent: list[Envelope], name: str, shown: str
) -> None:
    start_crash_reports()
    in_a_thread(name, lambda: fail(RuntimeError("logged")))
    in_a_thread(name, lambda: sentry_sdk.capture_exception(RuntimeError("caught")))
    assert [report["tags"] for report in reports(sent)] == [{"thread": shown}] * 2
    assert "Anna" not in json.dumps(reports(sent))


@pytest.mark.parametrize("started", ["before", "after"])
def test_an_error_that_ends_a_thread_is_reported_once(
    sent: list[Envelope], monkeypatch: pytest.MonkeyPatch, started: str
) -> None:
    """Sentry's SDK sees it only in threads that start after the user's yes, and LedFx
    logs each."""
    monkeypatch.setattr(threading, "excepthook", log_the_end_of_a_thread)
    go = threading.Event()

    def end() -> None:
        go.wait(10)
        raise RuntimeError("Anna 1")

    thread = threading.Thread(target=end, name="Sender: Anna")
    if started == "before":
        thread.start()
    start_crash_reports()
    if started == "after":
        thread.start()
    go.set()
    thread.join()

    [report] = reports(sent)
    assert report["tags"] == {"thread": "Sender"}
    text = json.dumps(report)
    assert '"type": "RuntimeError"' in text
    assert '"function": "end"' in text
    assert "Anna" not in text


@pytest.mark.parametrize(
    ("error", "logged"), [("RuntimeError", 1), ("KeyboardInterrupt", 0)]
)
def test_an_error_that_ends_the_main_thread_is_logged_and_reported_once(
    tmp_path: Path, error: str, logged: int
) -> None:
    """In a Python of its own, as the SDK takes over sys.excepthook once for all."""
    code = f"""
from sentry_sdk.transport import HttpTransport
from ledfx.__main__ import setup_logging
from ledfx.crash_reports import start_crash_reports

def keep(_sender, envelope):
    print(envelope.get_event()["tags"])

HttpTransport.capture_envelope = keep
setup_logging(0, {str(tmp_path)!r})
start_crash_reports()
raise {error}("boom")
"""
    ended = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert ended.returncode != 0
    assert ended.stdout.splitlines() == ["{'thread': 'MainThread'}"]
    assert ended.stderr.count(f"{error}: boom") == 1
    log = (tmp_path / "ledfx.log").read_text(encoding="utf-8")
    assert log.count(f"{error}: boom") == logged


def test_a_failed_callback_is_reported_with_the_thread_of_the_loop(
    sent: list[Envelope], make_core: Callable[..., LedFxCore]
) -> None:
    core = make_core()
    start_crash_reports()
    core.loop.call_soon(int, "Anna")
    in_a_thread("Main loop", lambda: let_listeners_run(core))

    [report] = reports(sent)
    assert report["tags"] == {"thread": "Main loop"}
    assert '"type": "ValueError"' in json.dumps(report)


def test_an_error_of_a_worker_shows_its_pool_in_the_stack(
    sent: list[Envelope],
) -> None:
    """It is raised again in the thread that waits for the worker, and logged there."""
    start_crash_reports()

    def wait() -> None:
        with ThreadPoolExecutor(1, thread_name_prefix="Worker") as pool:
            try:
                pool.submit(int, "Anna").result()
            except ValueError:
                _LOGGER.exception("It failed")

    in_a_thread("Main loop", wait)
    [report] = reports(sent)
    assert report["tags"] == {"thread": "Main loop"}
    assert "concurrent/futures/thread.py" in json.dumps(report)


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
    assert client_of_sentry.options["send_client_reports"] is False
    collected = client_of_sentry.options["data_collection"]
    assert collected["stack_frame_variables"] is False
    assert collected["frame_context_lines"] == 0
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
    assert "ledfx.devices, example_report" in text
    lines, first = inspect.getsourcelines(example_report)
    [number] = numbers_of_log_lines(example, "ledfx.devices")
    assert number in range(first, first + len(lines))
    for personal in ("Kitchen", "192.0.2.20", os.path.expanduser("~")):
        assert personal not in text


def test_an_example_while_reports_are_on(sent: list[Envelope]) -> None:
    start_crash_reports()
    _LOGGER.info("Adding device %s", "Anna's lamp")
    for _ in range(2):
        text = json.dumps(example_report())
        assert "ENOSPC" in text
        assert "Adding device" not in text
        assert "Anna" not in text
    assert sent == []

    fail(OSError(28, "No space left on device"))
    assert len(reports(sent)) == 1


def test_an_example_sends_nothing_later_either(sent: list[Envelope]) -> None:
    example_report()
    fail(RuntimeError("boom"))
    assert sent == []


def test_a_report_leaves_out_the_settings_of_a_later_sdk() -> None:
    settings = {"infer_ip": "auto"}  # Sentry may store the address of the sender
    event: Event = {"sdk": {"name": "sentry.python", "settings": settings}}
    assert clean_report(event, {})["sdk"] == {"name": "sentry.python"}


def test_a_report_with_a_file_is_not_sent(sent: list[Envelope]) -> None:
    start_crash_reports()
    sentry_sdk.get_isolation_scope().add_attachment(bytes=b"Anna", filename="a.txt")
    fail(RuntimeError("boom"))
    assert sent == []


# ---- what goes on failing ----

MINUTE = 60.0
HOUR = 60 * MINUTE


@pytest.fixture
def wait(monkeypatch: pytest.MonkeyPatch) -> Callable[[float], None]:
    """Moves on the clocks of the lights and of the reports. They stand still
    otherwise."""
    now = 1000.0

    def moved_on(seconds: float) -> None:
        nonlocal now
        now += seconds

    monkeypatch.setattr(time, "perf_counter", lambda: now)
    monkeypatch.setattr("ledfx.crash_reports.monotonic", lambda: now)
    return moved_on


@pytest.fixture
def light() -> Iterator[Virtual]:
    core = install_virtuals(fake_ledfx())
    core.drawing = MagicMock()  # only a test draws a frame
    color = {"type": "single_color", "config": {"color": "#ff0000"}}
    yield add_virtual(core, "strip", "strip", [["strip", 0, 7, False]], effect=color)
    stop_virtuals(core)


def fails() -> None:
    raise ValueError("an effect's bug")


def fails_elsewhere() -> None:
    raise ValueError("an effect's bug")


def test_a_light_that_fails_for_hours_sends_one_report(
    sent: list[Envelope],
    light: Virtual,
    wait: Callable[[float], None],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    start_crash_reports()

    def draw(hours: float, render: Callable[[], None]) -> None:
        monkeypatch.setattr(light.active_effect, "_render", render)
        for _ in range(int(hours * HOUR / 5)):
            wait(5)
            light.draw_frame()

    draw(4, fails)
    assert len(reports(sent)) == 1
    # The log has all of them.
    assert len(logged(caplog, "ledfx.virtuals", logging.ERROR)) == 4 * HOUR / 5

    for _ in range(3):  # also when they take turns
        draw(0.1, fails_elsewhere)
        draw(0.1, fails)
    assert len(reports(sent)) == 2

    draw(0.4, lambda: None)
    draw(0.1, fails)
    assert len(reports(sent)) == 2  # it was quiet for less than half an hour

    draw(0.5, lambda: None)
    draw(4, fails)
    assert len(reports(sent)) == 3


def test_what_never_goes_quiet_sends_one_report_a_day(
    sent: list[Envelope], wait: Callable[[float], None]
) -> None:
    start_crash_reports()
    for _ in range(3 * 24 * 6):
        fail(RuntimeError("boom"))
        wait(10 * MINUTE)
    assert len(reports(sent)) == 3


def test_no_report_is_made_to_be_dropped(
    sent: list[Envelope], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without free file handles, asyncio has over a thousand errors a second. If this
    fails with a new version of the SDK, see _ErrorsInTheLog."""
    made = MagicMock(wraps=sentry_logging.event_from_exception)
    monkeypatch.setattr(sentry_logging, "event_from_exception", made)
    start_crash_reports()
    for _ in range(1000):
        fail(OSError(24, "Too many open files"))
    assert len(reports(sent)) == 1
    made.assert_called_once()


def test_errors_that_nobody_catches_are_dropped_too(
    sent: list[Envelope],
) -> None:
    start_crash_reports()
    for _ in range(3):
        try:
            fails()
        except ValueError as error:
            sentry_sdk.capture_exception(error)
    assert len(reports(sent)) == 1


def test_what_fails_in_many_threads_at_once_sends_one_report(
    sent: list[Envelope],
) -> None:
    start_crash_reports()
    all_ready = threading.Barrier(8)

    def work() -> None:
        all_ready.wait(10)
        fail(RuntimeError("boom"))

    threads = [threading.Thread(target=work) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert len(reports(sent)) == 1


def test_lines_without_an_error_are_told_apart_by_their_place(
    sent: list[Envelope],
) -> None:
    start_crash_reports()
    for attempt in range(5):
        _LOGGER.error("Could not save %d", attempt)
    assert len(reports(sent)) == 1
    _LOGGER.error("Could not save %d", 0)
    assert len(reports(sent)) == 2


def test_the_way_to_a_line_tells_it_apart(sent: list[Envelope]) -> None:
    """assert_loop_thread logs for whoever calls it, with the stack."""

    def report() -> None:
        _LOGGER.error("Not on the loop", stack_info=True)

    start_crash_reports()
    for _ in range(3):
        report()
    report()
    assert len(reports(sent)) == 2


def test_two_faults_that_end_in_the_same_library_are_told_apart(
    sent: list[Envelope],
) -> None:
    """A library raises the same error at the same place for all that call it."""
    start_crash_reports()
    for module in ("ledfx.scenes", "ledfx.playlists") * 3:
        of_ledfx = {"__name__": module, "json": json}
        try:
            exec("json.loads('{')", of_ledfx)  # noqa: S102
        except ValueError:
            _LOGGER.exception("Can't read it")
    assert len(reports(sent)) == 2


def test_an_error_with_another_cause_is_another_one(sent: list[Envelope]) -> None:
    start_crash_reports()
    for cause in (fails, fails_elsewhere, fails):
        try:
            try:
                cause()
            except ValueError as error:
                raise RuntimeError("could not be drawn") from error
        except RuntimeError:
            _LOGGER.exception("A part failed")
    assert len(reports(sent)) == 2


def test_reports_that_are_turned_on_again_start_anew(sent: list[Envelope]) -> None:
    for turn in range(1, 3):
        start_crash_reports()
        for _ in range(3):
            fail(RuntimeError("boom"))
        assert len(reports(sent)) == turn
        stop_crash_reports()


def test_only_so_many_kinds_are_remembered() -> None:
    sent_lately = _SentLately()
    for kind in range(3 * MOST_KINDS):
        assert sent_lately.add("often") == (kind == 0)
        assert sent_lately.add(kind)
    assert len(sent_lately._kinds) == MOST_KINDS


# ---- what goes over the wire ----


@dataclass
class Request:
    path: str
    headers: set[str]
    envelope: Envelope
    body: str


@pytest.fixture
def our_sentry(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[Request]]:
    """Every request that a release sends, to a Sentry on this computer."""
    received: list[Request] = []

    class Sentry(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["Content-Length"]))
            if self.headers["Content-Encoding"] == "gzip":
                body = gzip.decompress(body)
            received.append(
                Request(
                    self.path,
                    {name.lower() for name in self.headers},
                    Envelope.deserialize(body),
                    body.decode(),
                )
            )
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        @override
        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Sentry)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    address = f"127.0.0.1:{server.server_port}"
    monkeypatch.setenv("IS_RELEASE", "true")
    monkeypatch.setattr("ledfx.crash_reports._RELEASES_DSN", f"http://key@{address}/1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setenv("SENTRY_SPOTLIGHT", f"http://{address}/spotlight")
    monkeypatch.setenv("SENTRY_ENVIRONMENT", "Anna's")
    monkeypatch.setattr(_LOGGER, "level", logging.DEBUG)
    with sentry_sdk.isolation_scope():
        yield received
        stop_crash_reports()
    server.shutdown()
    server.server_close()


def test_a_report_that_can_not_be_sent_is_tried_again(
    our_sentry: list[Request], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without free file handles there is no connection to Sentry either. Once there
    are some, the errors end, and no other report would say it."""
    monkeypatch.setattr("ledfx.crash_reports.TRIES_AFTER_S", (0.0, 0.01, 0.01))
    request = HttpTransport._request
    tries: list[OSError] = []

    def connect(
        sender: HttpTransport,
        method: str,
        endpoint_type: EndpointType,
        body: bytes,
        headers: Mapping[str, str],
    ) -> object:
        if len(tries) < 2:
            tries.append(OSError(24, "Too many open files"))
            raise tries[-1]
        return request(sender, method, endpoint_type, body, headers)

    monkeypatch.setattr(HttpTransport, "_request", connect)
    start_crash_reports()
    for _ in range(100):
        fail(OSError(24, "Too many open files"))
    sentry_sdk.flush(10)
    assert len(our_sentry) == 1


def test_a_report_that_waits_for_its_next_try_ends_with_the_reports(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tried = threading.Event()

    def no_connection(*_args: object) -> None:
        tried.set()
        raise OSError(24, "Too many open files")

    monkeypatch.setattr(HttpTransport, "_request", no_connection)
    start_crash_reports()
    try:
        fail(RuntimeError("boom"))
        assert tried.wait(10)
        [worker] = [
            thread
            for thread in threading.enumerate()
            if thread.name == "sentry-sdk.BackgroundWorker"
        ]
    finally:
        stop_crash_reports()
    worker.join(5)  # the next try is due after 10 s
    assert not worker.is_alive()


def use_all_of_the_sdk() -> None:
    """Make one of everything that the SDK can send apart from a report."""
    scope = sentry_sdk.get_isolation_scope()
    sentry_sdk.logger.error("Anna's log")
    sentry_sdk.metrics.count("Anna's metric", 1)
    with sentry_sdk.start_span(name="Anna's span"):
        pass
    scope.start_session()
    scope.end_session()
    capture_checkin(monitor_slug="annas-job", status="ok")
    transport = sentry_sdk.get_client().transport
    assert transport is not None
    transport.record_lost_event("queue_overflow", "error")


def test_one_report_is_all_that_goes_out(our_sentry: list[Request]) -> None:
    start_crash_reports()
    use_all_of_the_sdk()
    _LOGGER.info("Adding device %s", "Anna's lamp")
    fail(RuntimeError("Anna 1"))
    sentry_sdk.flush(10)

    [request] = our_sentry
    assert request.path == "/api/1/envelope/"
    assert request.headers == {
        "host",
        "user-agent",
        "x-sentry-auth",
        "accept-encoding",
        "content-type",
        "content-encoding",
        "content-length",
    }
    assert set(request.envelope.headers) == {"event_id", "sent_at"}
    [item] = request.envelope.items
    assert item.type == "event"
    assert set(item.headers) == {"type", "content_type", "length"}
    assert "Anna" not in request.body
    assert '"tags":{"thread":"MainThread"}' in request.body


def test_the_sdk_makes_nothing_but_reports(
    our_sentry: list[Request], monkeypatch: pytest.MonkeyPatch
) -> None:
    """_ReportSender would keep the rest back, but it should not be there at all."""
    made: list[str | None] = []

    def keep(_sender: _ReportSender, envelope: Envelope) -> None:
        made.extend(item.type for item in envelope.items)

    monkeypatch.setattr(_ReportSender, "capture_envelope", keep)
    start_crash_reports()
    _LOGGER.info("Adding device %s", "Anna's lamp")
    failing = threading.Thread(target=fail, args=(RuntimeError("boom"),))
    failing.start()
    failing.join()
    _LOGGER.error("Could not reach %s", "Anna's lamp")
    stop_crash_reports()
    assert made == ["event", "event"]
    assert our_sentry == []


def test_starting_and_stopping_again_leaves_no_thread(
    our_sentry: list[Request],
) -> None:
    before = set(threading.enumerate())
    for turn in range(1, 4):
        start_crash_reports()
        fail(RuntimeError("boom"))
        sentry_sdk.flush(10)
        [sending] = [
            thread
            for thread in threading.enumerate()
            if thread.name == "sentry-sdk.BackgroundWorker"
        ]
        sender = sentry_sdk.get_client().transport
        assert sender is not None
        stop_crash_reports()
        sending.join(10)
        fail(RuntimeError("after the stop"))
        # A thread that was making a report when LedFx stopped.
        sender.capture_envelope(our_sentry[0].envelope)
        assert len(our_sentry) == turn
    # The server has a thread for each connection until that is closed.
    left = {
        thread
        for thread in set(threading.enumerate()) - before
        if "process_request_thread" not in thread.name
    }
    assert left == set()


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
        fail(ValueError("second"))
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
        answer = await client.put("/api/config", json={name: False})
        refused = await answer.json()
    for shown in (config, form, str(export_schema(LedFxConfig))):
        assert "visualisation_fps" in shown
        assert name not in shown
    assert (answer.status, refused["status"]) == (200, "failed")
    assert refused["payload"]["type"] == "error"
    assert name in refused["payload"]["reason"]
    assert getattr(ledfx.config, name) == before
