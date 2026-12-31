"""Notifications to whoever sits at the computer LedFx runs on."""

import logging
from typing import TYPE_CHECKING

from ledfx.log_records import Named

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)


def notify(ledfx: "LedFxCore", title: object, text: object) -> None:
    """Show a notification in the tray, where LedFx has one that can. It is in
    the log either way."""
    _LOGGER.info("notify: %r --- %r", Named(title), Named(text))
    show_in_tray(ledfx, f"{title}:\n{text}")


def show_in_tray(ledfx: "LedFxCore", text: str) -> None:
    """Show text as a notification of the tray, where LedFx has one that can. One
    that fails stops nothing."""
    icon = ledfx.icon
    if icon is None or not icon.HAS_NOTIFICATION:
        return
    try:
        # pystray fails on a Mac without a title.
        icon.notify(text, title="LedFx")
    except Exception as error:  # noqa: BLE001 - each system has errors of its own
        _LOGGER.warning("Could not show a notification: %s", error)
