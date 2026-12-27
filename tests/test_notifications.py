"""Notifications from clients: one line each in the log."""

import logging
import subprocess
from unittest.mock import MagicMock

import pytest

from ledfx.notifications import notify, show_in_tray
from tests.test_utilities.fake_ledfx import fake_ledfx


def test_a_notification_is_one_line_in_the_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    core = fake_ledfx()
    core.icon = None

    notify(core, "Hi\nthere", "all\nwell")

    assert caplog.messages == [r"notify: 'Hi\nthere' --- 'all\nwell'"]


def test_a_notification_has_a_title() -> None:
    """On a Mac, pystray fails without one."""
    core = fake_ledfx()
    core.icon = MagicMock(HAS_NOTIFICATION=True)

    notify(core, "Hello", "world")

    core.icon.notify.assert_called_once_with("Hello:\nworld", title="LedFx")


def test_a_notification_that_fails_is_a_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The Mac's own program for them can fail."""
    core = fake_ledfx()
    core.icon = MagicMock(HAS_NOTIFICATION=True)
    core.icon.notify.side_effect = subprocess.CalledProcessError(1, "osascript")

    show_in_tray(core, "LedFx is up to date")

    [record] = caplog.records
    assert record.levelno == logging.WARNING
    assert "Could not show a notification" in record.getMessage()


def test_nothing_shows_in_a_tray_that_has_no_notifications() -> None:
    core = fake_ledfx()
    core.icon = MagicMock(HAS_NOTIFICATION=False)

    show_in_tray(core, "LedFx is up to date")

    core.icon.notify.assert_not_called()
