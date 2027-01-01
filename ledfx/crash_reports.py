"""Crash reports, which go to LedFx's developers at Sentry (sentry.io).

What goes on failing, such as each frame of a light, sends one report and not
thousands (_SentLately).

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
import traceback
from collections import OrderedDict
from collections.abc import Hashable, Iterator
from time import monotonic
from typing import TYPE_CHECKING, NamedTuple, cast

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

_RELEASES_DSN = "https://c06069794ae37cfa592386f87fc73d9b@o482797.ingest.us.sentry.io/4512701405921280"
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


# ---- one report for what goes on failing ----

# After so long without it, a fault that comes back is reported again. One that comes
# now and then, such as with each loud beat, isn't back: it never went away.
QUIET_FOR_S = 30 * 60.0
# One that never goes away is reported again after so long.
STILL_THERE_AFTER_S = 24 * 60 * 60.0
# So many kinds of reports are remembered: those that came last.
MOST_KINDS = 500


class _Times(NamedTuple):
    sent: float
    seen: float


def _errors_of(error: BaseException) -> Iterator[BaseException]:
    """error, those it was raised from and those in its group: what a report has."""
    left, known = [error], set[int]()
    while left:
        one = left.pop()
        if id(one) in known:
            continue
        known.add(id(one))
        yield one
        cause = one.__cause__ if one.__suppress_context__ else one.__context__
        if cause is not None:
            left.append(cause)
        if isinstance(one, BaseExceptionGroup):
            left += one.exceptions


def _places_of(error: BaseException) -> Iterator[tuple[str, str, int]]:
    """The line that raised it, and the last one of LedFx's own code on the way there,
    as a library raises the same error at the same line for all that call it."""
    last = last_of_ledfx = None
    for frame, line in traceback.walk_tb(error.__traceback__):
        module = str(frame.f_globals.get("__name__"))
        last = (module, frame.f_code.co_filename, line)
        if module.startswith("ledfx"):
            last_of_ledfx = last
    if last is not None:
        yield last
    if last_of_ledfx is not None:
        yield last_of_ledfx


def _kind_of(
    error: BaseException | None, record: logging.LogRecord | None
) -> Hashable | None:
    """What the reports of one fault have in common, never a text of it. None if
    nothing tells."""
    if error is not None and error.__traceback__ is not None:
        return frozenset(
            (type(one).__module__, type(one).__qualname__, *_places_of(one))
            for one in _errors_of(error)
        )
    if record is None:
        return None
    # The way there is in stack_info, if the line has it.
    return type(error).__name__, record.pathname, record.lineno, record.stack_info


class _SentLately:
    """Which kinds of reports one client has sent. Safe from any thread."""

    def __init__(self) -> None:
        # Reentrant: Python can clean up at any moment, and asyncio logs an error
        # then if a task failed and nobody looked.
        self._lock = threading.RLock()
        # The one that came last is at the end.
        self._kinds: OrderedDict[Hashable, _Times] = OrderedDict()

    def has(self, kind: Hashable) -> bool:
        """Whether one of this kind, which came now, is to be dropped."""
        with self._lock:
            now = monotonic()
            before = self._kinds.get(kind)
            if (
                before is None
                or now - before.seen >= QUIET_FOR_S
                or now - before.sent >= STILL_THERE_AFTER_S
            ):
                return False
            self._kinds[kind] = _Times(before.sent, seen=now)
            self._kinds.move_to_end(kind)
            return True

    def add(self, kind: Hashable) -> bool:
        """One of this kind is to be sent now. False if another thread was first."""
        with self._lock:
            if self.has(kind):
                return False
            now = monotonic()
            self._kinds[kind] = _Times(sent=now, seen=now)
            self._kinds.move_to_end(kind)
            if len(self._kinds) > MOST_KINDS:
                self._kinds.popitem(last=False)
            return True

    def clean_news(self, event: "Event", hint: "Hint") -> "Event | None":
        """The report to send for event, or None if one of its kind went out lately."""
        _, error, _ = hint.get("exc_info") or (None, None, None)
        kind = _kind_of(error, hint.get("log_record"))
        if kind is not None and not self.add(kind):
            return None
        return clean_report(event, hint)


class _ErrorsInTheLog(LoggingIntegration):
    """Makes reports of the errors in the log, but none that clean_news would drop.
    Some errors come more than a thousand times a second, and the SDK takes long to
    make a report. If a later SDK doesn't ask this any more, clean_news still drops
    them."""

    def __init__(self, sent_lately: _SentLately) -> None:
        super().__init__(
            level=None,  # of lines to send without any error
            event_level=logging.ERROR,
            breadcrumb_level=logging.INFO,
        )
        self._sent_lately = sent_lately

    @override
    def _handle_event_record(self, record: logging.LogRecord) -> None:
        if record.levelno < logging.ERROR:
            return
        _, error, _ = record.exc_info or (None, None, None)
        if not self._sent_lately.has(_kind_of(error, record)):
            super()._handle_event_record(record)


# ---- sending them ----

# The pauses before each try. Another report of the same kind may not come: when LedFx
# has no free file handles, it can't connect, and once it has some the errors end.
TRIES_AFTER_S = (0.0, 10.0, 60.0, 600.0)


class _ReportSender(HttpTransport):
    """Sends reports in a thread, nothing but reports, and none that still waits
    once it is killed."""

    def __init__(self, options: dict[str, object]) -> None:
        super().__init__(options)
        self._stopped = threading.Event()

    @override
    def capture_envelope(self, envelope: Envelope) -> None:
        # The SDK's own lines of the log, times and counts didn't pass clean_report, nor
        # did a file beside a report. Nothing in LedFx adds one.
        if not self._stopped.is_set() and [item.type for item in envelope.items] == [
            "event"
        ]:
            super().capture_envelope(envelope)

    @override
    def kill(self) -> None:
        self._stopped.set()
        super().kill()

    @override
    def _send_envelope(self, envelope: Envelope) -> None:
        for pause in TRIES_AFTER_S:
            if self._stopped.wait(pause):
                return
            try:
                return super()._send_envelope(envelope)
            except Exception as error:  # noqa: BLE001 - urllib3's and the system's
                _LOGGER.debug("A crash report could not be sent: %r", error)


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
    sent_lately = _SentLately()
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
            _ErrorsInTheLog(sent_lately),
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
        before_send=sent_lately.clean_news,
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
