"""Effect types that got another name, for what still sends the old one: scripts,
buttons that a browser remembers, automations in Home Assistant.

v1, MQTT and the websocket take the old names, and answer the new ones. v2 knows
only the new ones. In the config, the migration has replaced them.
"""

from collections.abc import Mapping
from typing import TypeVar

from ledfx.configuration.migrations.effect_type_names import NEW_NAMES

Sent = TypeVar("Sent")

__all__ = ["NEW_NAMES", "current_effect_type", "filter_with_current_type"]


def current_effect_type(sent: Sent) -> Sent | str:
    """The type that an effect has now. Anything but an old name comes back as
    it is."""
    return NEW_NAMES.get(sent, sent) if isinstance(sent, str) else sent


def filter_with_current_type(event_filter: Mapping[str, object]) -> dict[str, object]:
    """A filter for events, with the type that its effect has now."""
    return {
        key: current_effect_type(value)
        if key in ("effect_type", "effect_id")
        else value
        for key, value in event_filter.items()
    }
