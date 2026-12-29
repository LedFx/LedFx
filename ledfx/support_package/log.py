"""LedFx's log for a support package: which lines of the files, and how they read.

A line has the module that wrote it, and a text of that module's own code with values
in it. The text stays, and each value is cleaned. Of a traceback, the files, lines and
functions of LedFx and its libraries stay, and the message of the error is cleaned.
"""

import logging
import re
from collections.abc import Iterator, Sequence
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import NamedTuple

from ledfx.log_formatter import FILE_LINE_START
from ledfx.support_package.cleaning import Cleaner
from ledfx.support_package.own_texts import OwnTexts
from ledfx.support_package.private_values import LEFT_OUT

# LedFx keeps five files of 500 kB. An older one can be of any size.
_MOST_BYTES_OF_A_FILE = 1_000_000

_LINE = re.compile(
    FILE_LINE_START + r"(?P<logger>\S+) +(?P<level>DEBUG|INFO|WARNING|ERROR|CRITICAL) "
    r"+(?P<message>.*)"
)
# As every LedFx before wrote it, and other programs do: with a comma.
_LINE_OF_ANOTHER = re.compile(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\D")
# A group of errors has a frame of lines and signs around it.
_FRAME_OF_A_GROUP = r"(?P<group>[ |+-]*)"
_PLACE_IN_CODE = re.compile(
    _FRAME_OF_A_GROUP
    + r'File "(?P<file>.*)", line (?P<line>\d+)(?:, in (?P<name>\S+))?'
)
_ERROR = re.compile(
    _FRAME_OF_A_GROUP + r"(?P<error>[A-Za-z_][\w.]*)(?:: (?P<said>.*))?"
)
_OF_PYTHON = frozenset(
    {
        "Traceback (most recent call last):",
        "Exception Group Traceback (most recent call last):",
        "Stack (most recent call last):",
        "During handling of the above exception, another exception occurred:",
        "The above exception was the direct cause of the following exception:",
    }
)


class ReadLog(NamedTuple):
    """The lines of the log's files that LedFx 3 wrote, from old to new."""

    lines: list[str]
    of_older: int  # how many lines somebody else wrote
    not_read: int  # how many files could not be read


def read_log(log_file: Path) -> ReadLog:
    """Reads the files of the log. LedFx may write to them meanwhile."""
    lines: list[str] = []
    of_older = not_read = 0
    with _no_new_file_of(log_file):
        contents = [_content_of(file) for file in _files_of(log_file)]
    before: bytes | None = None
    of_files: list[bytes] = []
    for content in contents:
        if content is None:
            not_read += 1
        # Another LedFx began a new file between the two reads, so this is the one
        # from before, under its next name.
        elif not (before and content.startswith(before)):
            of_files.append(content)
            before = content
        else:
            of_files[-1] = before = content
    for content in reversed(of_files):
        is_ours = False
        for line in content.decode("utf-8", "replace").splitlines():
            if _LINE.fullmatch(line) is not None:
                is_ours = True
            elif _LINE_OF_ANOTHER.match(line) is not None:
                is_ours = False
            if is_ours:
                lines.append(line)
            else:
                of_older += 1
    return ReadLog(lines, of_older, not_read)


def _files_of(log_file: Path) -> list[Path]:
    """The files from new to old."""
    older = [log_file.with_name(f"{log_file.name}.{number}") for number in range(1, 6)]
    return [file for file in (log_file, *older) if file.is_file()]


def _content_of(file: Path) -> bytes | None:
    try:
        with file.open("rb") as opened:
            size = opened.seek(0, 2)
            opened.seek(max(0, size - _MOST_BYTES_OF_A_FILE))
            return opened.read()
    except OSError:
        return None


class _no_new_file_of:
    """Keeps this LedFx from beginning a new file of its log while the files are read.
    Windows can't rename one that is open. Lines wait meanwhile, some milliseconds."""

    def __init__(self, log_file: Path) -> None:
        self._handlers = [
            handler
            for handler in logging.getLogger().handlers
            if isinstance(handler, RotatingFileHandler)
            and Path(handler.baseFilename) == log_file
        ]

    def __enter__(self) -> None:
        for handler in self._handlers:
            handler.acquire()

    def __exit__(self, *_error: object) -> None:
        for handler in self._handlers:
            handler.release()


def clean_log(lines: Sequence[str], cleaner: Cleaner, own: OwnTexts) -> Iterator[str]:
    """The lines as everybody may read them."""
    left_out = 0
    for line in lines:
        found = _LINE.fullmatch(line)
        shown = (
            _clean_below(line, cleaner, own)
            if found is None
            else _clean_line(found, cleaner, own)
        )
        if shown is None:
            left_out += 1
            continue
        if left_out:
            yield _not_shown(left_out)
            left_out = 0
        yield shown
    if left_out:
        yield _not_shown(left_out)


def _not_shown(count: int) -> str:
    return f"    {LEFT_OUT} {count} {'line' if count == 1 else 'lines'}"


def _module(logger: str) -> str:
    # The name when somebody starts it with python -m ledfx.
    return "ledfx.__main__" if logger == "__main__" else logger


def _clean_line(found: re.Match[str], cleaner: Cleaner, own: OwnTexts) -> str:
    module = _module(found["logger"])
    is_known = module in own.modules or module in own.words
    message = found["message"]
    said = cleaner.value(message)
    for text in own.log_texts(module):
        values = text.values_in(message)
        if values is not None:
            said = cleaner.own_text(text.parts[0])
            for value, after in zip(values, text.parts[1:], strict=True):
                said += cleaner.value(value) + cleaner.own_text(after)
            break
    logger = module if is_known else LEFT_OUT
    return f"{found['time']} {logger:<30} {found['level']:<8} {said}"


def _clean_below(line: str, cleaner: Cleaner, own: OwnTexts) -> str | None:
    """A line of a traceback, or None for one that LedFx can't tell from the user's
    texts. A line of code is one too: its number says where to find it."""
    if line.strip(" |+-") in _OF_PYTHON or not line.strip(" |+-^~"):
        return line if line.strip(" |+-^~") else None
    place = _PLACE_IN_CODE.fullmatch(line)
    if place is not None:
        file = _known_file(place["file"], own)
        name = place["name"]
        if file is None:
            return f'{place["group"]}File "{LEFT_OUT}"'
        return f'{place["group"]}File "{file}", line {place["line"]}' + (
            f", in {name}" if name in own.functions else ""
        )
    error = _ERROR.fullmatch(line)
    if error is not None and error["error"].rpartition(".")[2] in own.words:
        kind = error["error"]
        kind = kind if kind.rpartition(".")[0] in own.modules else kind.split(".")[-1]
        if not kind[0].isupper() and "." not in kind:
            return None
        said = "" if error["said"] is None else f": {cleaner.value(error['said'])}"
        return f"{error['group']}{kind}{said}"
    return None


def _known_file(file: str, own: OwnTexts) -> str | None:
    """The end of a path, from the package on, if it is a file of LedFx's or of a
    library. The folders before it are the user's."""
    parts = re.split(r"[\\/]", file)
    for start in range(len(parts)):
        module = ".".join(parts[start:]).removesuffix(".py").removesuffix(".__init__")
        if module in own.modules:
            return "/".join(parts[start:])
    return None
