"""Notifications to whoever sits at the computer LedFx runs on."""

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)


def notify(ledfx: "LedFxCore", title: object, text: object) -> None:
    """Show a notification in the tray, where LedFx has one that can. It is in
    the log either way."""
    _LOGGER.info("notify: %r --- %r", title, text)
    icon = ledfx.icon
    if icon is not None and icon.HAS_NOTIFICATION:
        icon.notify(f"{title}:\n{text}")
