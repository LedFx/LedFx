"""The text of a log record, for every place LedFx sends its log."""

import logging
import re

from typing_extensions import override

from ledfx.utilities.security_utils import without_url_secrets

# The time at the start of a line in ledfx.log. LedFx 2 wrote a comma where the point
# is, and passwords and keys. So a line says by itself which of them it is from, and a
# support package has only those with a point (ledfx.support_package.log).
FILE_LINE_START = r"(?P<time>\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}) "

# What would end or garble a line: control characters such as a line break,
# the line and paragraph separators, and half an emoji, which UTF-8 has no
# bytes for.
_NOT_ON_A_LINE = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff]")


def _as_python_writes_it(found: re.Match[str]) -> str:
    return ascii(found[0])[1:-1]


class LogFormatter(logging.Formatter):
    """Formats a record without the login, query and fragment of any URL, in its
    message as in its traceback, whichever library logged it.

    It keeps the message on one line. Clients choose names, ids and paths, and
    what follows a line break in one would look like a line of LedFx's own. Such
    characters are written as in Python, "\\n". A traceback, which follows its
    message, keeps its lines.

    A handler formats only the records it writes, so no other costs anything."""

    @override
    def format(self, record: logging.LogRecord) -> str:
        return without_url_secrets(super().format(record))

    @override
    def formatMessage(self, record: logging.LogRecord) -> str:
        return _NOT_ON_A_LINE.sub(_as_python_writes_it, super().formatMessage(record))


class FileLogFormatter(LogFormatter):
    """Formats a record for ledfx.log: see FILE_LINE_START."""

    default_msec_format = "%s.%03d"

    def __init__(self) -> None:
        super().__init__("%(asctime)-8s %(name)-30s %(levelname)-8s %(message)s")
