"""What LedFx logged, for tests: how often and by whom, whatever its words are."""

import logging

import pytest


def logged(
    caplog: pytest.LogCaptureFixture, logger: str, level: int = logging.WARNING
) -> list[logging.LogRecord]:
    """What this logger logged at this level."""
    return [r for r in caplog.records if r.name == logger and r.levelno == level]
