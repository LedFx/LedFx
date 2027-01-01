"""LedFx's log once more, in parts: ledfx.log.json, beside ledfx.log.

A line of ledfx.log is one text, in which nobody can tell LedFx's own words from the
name of a light any more. The logger still knows them apart, so this file keeps them
apart: the text as it stands in the code, and each value. A support package is made from
it (ledfx.support_package), and it is as private as ledfx.log itself.

That only holds if the text is never put together before it is logged.
tests/test_log_texts.py checks all of LedFx's code for that.
"""

import json
import logging
import sys
import traceback
from collections import Counter, deque
from collections.abc import Mapping, Sequence
from contextlib import nullcontext
from logging.handlers import RotatingFileHandler
from numbers import Real
from pathlib import Path
from types import FrameType

from typing_extensions import override

from ledfx.messages import Message
from ledfx.utilities.security_utils import without_url_secrets

_LOGGER = logging.getLogger(__name__)

_MOST_BYTES = 500_000
_OLDER_FILES = 3
_LONGEST_LINE = 20_000
_LONGEST_TEXT = 300
_LONGEST_LIST = 50
_MOST_FRAMES = 12
_MOST_FRAMES_OF_A_STACK = 40
_MOST_CAUSES = 4
_MOST_LINES_OF_A_PLACE = 200  # in so many seconds:
_COUNTS_FOR_S = 10.0
_MOST_BYTES_RECORDED = 3_000_000


class Said:
    """A text with its values that is itself a value of a line in the log:

    _LOGGER.warning("Device %s: %s", name, Said("cannot send: %s", error))"""

    def __init__(self, text: str, *values: object) -> None:
        self.text = text
        self.values = values

    @override
    def __str__(self) -> str:
        return self.text % self.values if self.values else self.text


class Stack:
    """Where a thread is, as a value of a line in the log. ledfx.log has it as Python
    writes it, with folders; a support package only the names in the code."""

    def __init__(self, innermost: FrameType) -> None:
        """innermost: the frame that runs now. It is read at once, as it goes on."""
        self.text = "".join(traceback.format_stack(innermost))
        # The module, the function and the line, the innermost last.
        self.frames: list[tuple[str, str, int]] = [
            (_module_of(frame), frame.f_code.co_qualname, line)
            for frame, line in traceback.walk_stack(innermost)
        ][::-1]

    @override
    def __str__(self) -> str:
        return self.text


def _module_of(frame: FrameType) -> str:
    return str(frame.f_globals.get("__name__"))


class Named(str):
    """The name or the id of something that isn't LedFx's, also if LedFx has such a word:
    a song or a light on the network can be called "Rainbow". A support package never
    shows it as it is. A name with its id beside it doesn't need this."""

    __slots__ = ()


class VersionText(str):
    """The version of a program, as a value of a line in the log. A support package shows
    only what is marked as one: "7.5.2016" can also be the name of a light."""

    __slots__ = ()


def _value(value: object) -> object:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, Real):
        return float(value)  # one of numpy's
    if isinstance(value, Said):
        return {"text": value.text, "values": [_value(one) for one in value.values]}
    if isinstance(value, Stack):
        return {"stack": value.frames[-_MOST_FRAMES_OF_A_STACK:]}
    if isinstance(value, VersionText):
        return {"version": value[:_LONGEST_TEXT]}
    if isinstance(value, Named):
        return {"name": without_url_secrets(value)[:_LONGEST_TEXT]}
    if isinstance(value, Message):
        return _message(value)
    if isinstance(value, BaseException):
        return _error(value)
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_value(one) for one in list(value)[:_LONGEST_LIST]]
    return without_url_secrets(str(value))[:_LONGEST_TEXT]


def _message(message: Message) -> dict[str, object]:
    values = {name: _value(value) for name, value in message.values.items()}
    return {"text": message.english, "values": values}


def _error(error: BaseException, causes: int = _MOST_CAUSES) -> dict[str, object]:
    """What an error is and where it came from. Its own text is there only if it is a
    Message: any other can quote anything."""
    kind = type(error)
    frames: list[tuple[str, int]] = []
    at = error.__traceback__
    while at is not None:
        frames.append((_module_of(at.tb_frame), at.tb_lineno))
        at = at.tb_next
    parts: dict[str, object] = {
        "error": kind.__name__,
        "of": kind.__module__,
        "frames": frames[-_MOST_FRAMES:],
    }
    if isinstance(error, OSError) and isinstance(error.errno, int):
        parts["errno"] = error.errno
    for told in (getattr(error, "told", None), getattr(error, "message", None)):
        if isinstance(told, Message):
            parts["said"] = _message(told)
            break
    cause = error.__cause__ or (
        None if error.__suppress_context__ else error.__context__
    )
    if cause is not None and causes:
        parts["cause"] = _error(cause, causes - 1)
    if isinstance(error, BaseExceptionGroup) and causes:
        some = error.exceptions[:_MOST_CAUSES]
        parts["errors"] = [_error(one, causes - 1) for one in some]
    return parts


def is_ours(record: logging.LogRecord) -> bool:
    """Whether LedFx logged it, and no library."""
    return record.name.partition(".")[0] in ("ledfx", "__main__")


def in_parts(record: logging.LogRecord) -> str:
    """A line of the log as one JSON object."""
    # Of a library, a support package shows no text, and it can have a login in it.
    has_text = is_ours(record)
    args = (record.args or ()) if has_text else ()
    parts: dict[str, object] = {
        "time": record.created,
        "module": record.name,
        "file": record.module,
        "line": record.lineno,
        "level": record.levelname,
        "text": without_url_secrets(str(record.msg)) if has_text else "",
        "values": {name: _value(value) for name, value in args.items()}
        if isinstance(args, Mapping)
        else [_value(value) for value in args],
    }
    if record.exc_info and record.exc_info[1] is not None:
        parts["error"] = _error(record.exc_info[1])
    line = json.dumps(parts)
    if len(line) > _LONGEST_LINE:  # lists in lists
        parts |= {"text": "a line that is too long", "values": [], "error": None}
        return json.dumps(parts)
    return line


def records_file(log_file: str) -> str:
    return f"{log_file}.json"


class RecordHandler(RotatingFileHandler):
    """Writes each line as one JSON object. LedFx runs without this file too, so a disk
    that is full or read-only is told once, and stops nothing."""

    def __init__(self, log_file: str) -> None:
        super().__init__(
            records_file(log_file),
            maxBytes=_MOST_BYTES,
            backupCount=_OLDER_FILES,
            encoding="utf8",
            delay=True,  # a file that can't be opened is told as one that is full
        )
        self._has_failed = False

    @override
    def format(self, record: logging.LogRecord) -> str:
        return in_parts(record)

    @override
    def shouldRollover(self, record: logging.LogRecord) -> bool:
        # Not as the one of Python, which formats each line a second time for this.
        if self.stream is None:
            self.stream = self._open()
        return self.stream.tell() >= self.maxBytes

    @override
    def handleError(self, record: logging.LogRecord) -> None:
        if not self._has_failed:
            self._has_failed = True
            error = sys.exc_info()[1]
            _LOGGER.warning("Can't write %s: %s", self.baseFilename, error)


class RecordedLines(logging.Handler):
    """Keeps every line for some minutes, for a support package: also those of LedFx
    that ledfx.log leaves out. While it is installed, each costs the time to write it as
    JSON, so what logs again and again is left out for a while. When there are too many,
    the oldest go."""

    def __init__(self) -> None:
        super().__init__()
        self._lines: deque[bytes] = deque()
        self.left_out = 0
        self._bytes = 0
        self._of_a_place: Counter[tuple[str, int]] = Counter()
        self._counts_since = 0.0

    @override
    def emit(self, record: logging.LogRecord) -> None:
        # Of a library's line only the module is shown: hundreds of them say nothing.
        if record.levelno < logging.INFO and not is_ours(record):
            return
        if record.created - self._counts_since > _COUNTS_FOR_S:
            self._of_a_place.clear()
            self._counts_since = record.created
        place = (record.name, record.lineno)
        self._of_a_place[place] += 1
        if self._of_a_place[place] > _MOST_LINES_OF_A_PLACE:
            self.left_out += 1
            return
        try:
            line = in_parts(record).encode()
        except Exception:  # noqa: BLE001 - as every handler of Python does
            self.handleError(record)
            return
        self._bytes += len(line)
        self._lines.append(line)
        while self._bytes > _MOST_BYTES_RECORDED:
            self._bytes -= len(self._lines.popleft())
            self.left_out += 1

    @property
    def lines(self) -> Sequence[bytes]:
        with self.lock or nullcontext():  # other threads log meanwhile
            return list(self._lines)


def read_records(log_file: str) -> list[bytes]:
    """The lines from old to new. LedFx begins no new file meanwhile: Windows can't
    rename one that is open."""
    file = Path(records_file(log_file))
    files = [
        *(file.with_name(f"{file.name}.{n}") for n in range(_OLDER_FILES, 0, -1)),
        file,
    ]
    writing = [
        one for one in logging.getLogger().handlers if type(one) is RecordHandler
    ]
    for handler in writing:
        handler.acquire()
    try:
        return [
            line
            for one in files
            if one.is_file()
            for line in one.read_bytes().splitlines()
        ]
    finally:
        for handler in writing:
            handler.release()
