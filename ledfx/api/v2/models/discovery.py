"""What a search needs to know."""

from collections.abc import Mapping
from typing import Literal

IntegrationSearch = Literal["mqtt", "music-assistant"]
# The type of POST /discovery/{type} that finds what an integration connects to,
# by the integration's type.
INTEGRATION_SEARCHES: Mapping[str, IntegrationSearch] = {
    "mqtt": "mqtt",
    "mqtt_hass": "mqtt",
    "music_assistant": "music-assistant",
}
