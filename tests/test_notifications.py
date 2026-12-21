"""Notifications from clients: one line each in the log."""

import logging

import pytest

from ledfx.notifications import notify
from tests.test_utilities.fake_ledfx import fake_ledfx


def test_a_notification_is_one_line_in_the_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    core = fake_ledfx()
    core.icon = None

    notify(core, "Hi\nthere", "all\nwell")

    assert caplog.messages == [r"notify: 'Hi\nthere' --- 'all\nwell'"]
