"""The text of a log record, for every place LedFx sends its log."""

import logging

from typing_extensions import override

from ledfx.utilities.security_utils import without_url_secrets


class LogFormatter(logging.Formatter):
    """Formats a record without the login, query and fragment of any URL, in its
    message as in its traceback, whichever library logged it.

    A handler formats only the records it writes, so no other costs anything."""

    @override
    def format(self, record: logging.LogRecord) -> str:
        return without_url_secrets(super().format(record))
