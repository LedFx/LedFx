"""Crash reports, which go to LedFx's developers at Sentry (sentry.io).

Nothing goes out before start_crash_reports, which LedFxCore calls once the user
has agreed (the setting crash_reports), and nothing after stop_crash_reports.

A report is made from a list of what may be in it (clean_report), and nothing
but reports is sent (_ReportSender), so nothing that a new version of sentry_sdk
adds gets out by itself. No text is on that list, neither an error's nor a log
line's: any of them can hold a name, an address or a password, and no pattern
finds them all. Of a thread's name, a report has only what the thread does, and
only if that is in THREADS.
"""

import errno
import logging
import os
import platform
import re
import subprocess
import sys
import threading
from typing import TYPE_CHECKING, cast

import sentry_sdk
from sentry_sdk.envelope import Envelope
from sentry_sdk.integrations.atexit import AtexitIntegration
from sentry_sdk.integrations.dedupe import DedupeIntegration
from sentry_sdk.integrations.excepthook import ExcepthookIntegration
from sentry_sdk.integrations.logging import (
    LoggingIntegration,
    ignore_logger_for_events,
)
from sentry_sdk.integrations.threading import ThreadingIntegration
from sentry_sdk.transport import HttpTransport, Transport
from typing_extensions import override

from ledfx.consts import PROJECT_VERSION
from ledfx.updates import is_release
from ledfx.utils import currently_frozen

if TYPE_CHECKING:
    from sentry_sdk.types import Breadcrumb, BreadcrumbHint, Event, Hint

_LOGGER = logging.getLogger(__name__)

_RELEASES_DSN = (
    "https://dc6070345a8dfa1f2f24433d16f7a133@o482797.ingest.sentry.io/4506350233321472"
)
_DEVELOPMENT_DSN = (
    "https://b192934eebd517c86bf7e9c512b3888a@o482797.ingest.sentry.io/4506350241841152"
)

# ---- what is in a report ----

_REPORT = (
    "event_id",
    "timestamp",
    "platform",  # the language: python
    "level",
    "release",
    "environment",
)
# Sentry's own. Its settings are left out: one of them lets Sentry store the address
# that a report comes from.
_SDK = ("name", "version", "packages", "integrations")
_ERROR = ("type", "module")
# The last four say which error of an exception group, or of a chain, it is.
_MECHANISM = (
    "type",
    "handled",
    "exception_id",
    "parent_id",
    "is_exception_group",
    "source",
)
_FRAME = ("function", "module", "lineno", "in_app")
_LOG_LINE = ("type", "level", "timestamp")
# What LedFx's threads do: their names without the device, host or app that they work
# for, and without a pool's number. What stands after a colon here is LedFx's own text. docs/developer/threading_model.md explains them.
THREADS = frozenset(
    {
        "Audio: PortAudio",
        "Audio: Sendspin",
        "Audio: Snapcast",
        "Audio change",
        "Audio devices",
        "Console log",
        "Cover download",
        "Drawing 1",
        "Drawing 2",
        "Drawing slow lights",
        "Drawing watch",
        "Ending workers",
        "Live beat",
        "MIDI search",
        "MQTT",
        "MQTT stop",
        "Main loop",
        "MainThread",
        "Name lookup",
        "Now playing",
        "Own name lookup",
        "Pictures",
        "Preview",
        "Sender",
        "Sendspin work",
        "Silence journal",
        "Update check",
        "Update download",
        "Update install",
        "Update list",
        "Update list wait",
        "Update question",
        "Worker",
    }
)


def _only(parts: object, names: tuple[str, ...]) -> dict[str, object]:
    """The entries of parts, one part of a report, that are in names."""
    if not isinstance(parts, dict):
        return {}
    return {name: parts[name] for name in names if name in parts}


def _where_it_was_logged(record: logging.LogRecord) -> str:
    """The place in the code that logged a line, in place of its text. The name of
    a logger that is no module can hold the name or address of a device."""
    module = record.name if record.name in sys.modules else record.module
    return f"{module}, {record.funcName}, line {record.lineno}"


def what_a_thread_does(name: str) -> str:
    """The entry of THREADS for a thread's name: "Sender" for "Sender: Kitchen",
    "Worker" for "Worker_3" and "Drawing 1" for "Drawing 1 after hang 2". "other" for
    a thread that isn't LedFx's own, as its name can hold anything."""
    does = name if name in THREADS else name.partition(":")[0]
    if does not in THREADS:
        does = re.sub(r"( after hang)?([ _]\d+)?$", "", does)
    return does if does in THREADS else "other"


def _system_error(error: dict[str, object]) -> str:
    """The name of an error of the operating system, such as ENOSPC."""
    found = error.get("mechanism")
    for name in ("meta", "errno", "number"):
        found = found.get(name) if isinstance(found, dict) else None
    return errno.errorcode.get(found, "") if isinstance(found, int) else ""


def _clean_frame(frame: dict[str, object]) -> dict[str, object]:
    # A file outside of every package has its whole path here.
    file = re.split(r"[\\/]", str(frame.get("filename")))
    absolute = file[0] == "" or file[0].endswith(":")
    return {
        **_only(frame, _FRAME),
        "filename": file[-1] if absolute else "/".join(file),
    }


def _listed(part: object, name: str) -> list[dict[str, object]]:
    """The entries that part has as a list under name."""
    return (part.get(name) or []) if isinstance(part, dict) else []


def _clean_stack(part: dict[str, object]) -> dict[str, object]:
    frames = _listed(part.get("stacktrace"), "frames")
    return {"frames": [_clean_frame(frame) for frame in frames]}


def _clean_error(error: dict[str, object]) -> dict[str, object]:
    return {
        **_only(error, _ERROR),
        "value": _system_error(error),
        "mechanism": _only(error.get("mechanism"), _MECHANISM),
        "stacktrace": _clean_stack(error),
    }


def clean_report(event: "Event", hint: "Hint") -> "Event":
    """The report to send for event: only what is named here."""
    whole = cast("dict[str, object]", event)
    report = _only(whole, _REPORT)
    report["sdk"] = _only(whole.get("sdk"), _SDK)
    report["contexts"] = {
        "runtime": {
            "name": platform.python_implementation(),
            "version": platform.python_version(),
        },
        "os": {"name": platform.system()},
    }
    # The SDK calls this in the thread that has the error.
    thread = threading.current_thread().name
    if (record := hint.get("log_record")) is not None:
        report["logentry"] = {"message": _where_it_was_logged(record)}
        thread = record.threadName or ""
    report["tags"] = {"thread": what_a_thread_does(thread)}
    if errors := event.get("exception", {}).get("values"):
        report["exception"] = {"values": [_clean_error(error) for error in errors]}
    if threads := _listed(whole.get("threads"), "values"):  # logged with stack_info
        report["threads"] = {
            "values": [{"stacktrace": _clean_stack(thread)} for thread in threads]
        }
    # They come from clean_log_line.
    report["breadcrumbs"] = whole.get("breadcrumbs", {"values": []})
    return cast("Event", report)


def clean_log_line(crumb: "Breadcrumb", hint: "BreadcrumbHint") -> "Breadcrumb | None":
    """A line of the log as a report shows it, or None to leave it out."""
    record = hint.get("log_record")
    if record is None:
        return None
    return {**_only(crumb, _LOG_LINE), "message": _where_it_was_logged(record)}


# ---- sending them ----


class _ReportSender(HttpTransport):
    """Sends reports in a thread, nothing but reports, and none that still waits
    once it is killed."""

    stopped = False

    @override
    def capture_envelope(self, envelope: Envelope) -> None:
        # The SDK's own lines of the log, times and counts didn't pass clean_report, nor
        # did a file beside a report. Nothing in LedFx adds one.
        if not self.stopped and [item.type for item in envelope.items] == ["event"]:
            super().capture_envelope(envelope)

    @override
    def kill(self) -> None:
        self.stopped = True
        super().kill()

    @override
    def _send_envelope(self, envelope: Envelope) -> None:
        if not self.stopped:
            super()._send_envelope(envelope)


def _commit() -> str:
    """The commit that this development build is of."""
    if currently_frozen():
        return os.getenv("GITHUB_SHA", "unknown")[:7]
    try:
        head = subprocess.run(
            ["git", "rev-parse", "--short=7", "HEAD"],
            cwd=os.path.dirname(__file__),
            capture_output=True,
            text=True,
            timeout=2,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return head.stdout.strip()


def _reporter(transport: type[Transport] | Transport) -> sentry_sdk.Client:
    """A Sentry client that makes our reports, and hands them to transport."""
    # Its errors are the audio server's faults. One that is too old for LedFx
    # brings the same one again and again.
    ignore_logger_for_events("aiosendspin.client.connection")
    released = is_release()
    return sentry_sdk.Client(
        _RELEASES_DSN if released else _DEVELOPMENT_DSN,
        transport=transport,
        # The SDK takes this from a variable of the environment if it isn't given.
        environment="production",
        release=f"ledfx@{PROJECT_VERSION}" + ("" if released else f"-{_commit()}"),
        # Only what finds errors. The others add the installed packages and the
        # command line, and headers of Sentry's to every request LedFx makes.
        default_integrations=False,
        auto_enabling_integrations=False,
        integrations=[
            LoggingIntegration(
                level=None,  # of lines to send without any error
                event_level=logging.ERROR,
                breadcrumb_level=logging.INFO,
            ),
            ExcepthookIntegration(),
            ThreadingIntegration(),
            AtexitIntegration(),
            DedupeIntegration(),
        ],
        # These would go out without any error.
        auto_session_tracking=False,
        send_client_reports=False,
        # A copy of each report for a program on this computer. Without this, a
        # variable of the environment turns it on.
        spotlight=False,
        # A line of the log has a stack only if it asks for one (stack_info).
        attach_stacktrace=False,
        # A peer dropping its socket (a browser tab reloading, a script
        # exiting mid-request) is expected; Windows reports it as these.
        # Applies to captured exceptions and to error logs with exc_info.
        ignore_errors=[ConnectionResetError, ConnectionAbortedError],
        # The rest of data_collection is for integrations that LedFx doesn't use.
        data_collection={"stack_frame_variables": False, "frame_context_lines": 0},
        before_breadcrumb=clean_log_line,
        before_send=clean_report,
    )


def start_crash_reports() -> None:
    """Report every error from now on. Only for a user who has agreed."""
    if sentry_sdk.get_client().is_active():
        return
    sentry_sdk.get_global_scope().set_client(_reporter(_ReportSender))
    _LOGGER.info("Crash reports are on: LedFx sends them to its developers.")


def stop_crash_reports() -> None:
    """Send nothing more, also no report that still waits to be sent."""
    client = sentry_sdk.get_client()
    if not client.is_active():
        return
    if client.transport is not None:
        client.transport.kill()  # first: close() sends what the SDK has collected
    sentry_sdk.get_global_scope().set_client(None)
    client.close(timeout=0)
    _LOGGER.info("Crash reports are off.")


# ---- showing one ----


class _Kept(Transport):
    """Keeps what would be sent."""

    def __init__(self) -> None:
        super().__init__()
        self.reports: list[Event] = []

    @override
    def capture_envelope(self, envelope: Envelope) -> None:
        if (event := envelope.get_event()) is not None:
            self.reports.append(event)


def example_report() -> dict[str, object]:
    """What LedFx would send for an error, made as a real report is. It is not
    sent, whatever the user has chosen. Reads files: not for the loop."""
    kept = _Kept()
    client = _reporter(kept)
    line = logging.LogRecord(
        "ledfx.devices",
        logging.INFO,
        __file__,
        sys._getframe().f_lineno,
        "Adding device %s at %s",
        ("Kitchen", "192.0.2.20"),
        None,
        "example_report",
    )
    with sentry_sdk.new_scope() as scope:
        scope.set_client(client)
        crumb: Breadcrumb = {
            "type": "log",
            "level": "info",
            "category": line.name,
            "timestamp": line.created,
        }
        scope.add_breadcrumb(crumb, hint={"log_record": line})
        try:
            raise OSError(28, "No space left on device", os.path.expanduser("~/a.png"))
        except OSError as error:
            scope.capture_exception(error)
    client.close(timeout=0)
    return cast("dict[str, object]", kept.reports[0])
