"""The moments of songs in a test's config, and as the triggers that v1 shows."""

from unittest.mock import MagicMock

from ledfx.configuration.migrations.report import MigrationReport
from ledfx.configuration.migrations.song_moments import give_ledfx_the_song_moments
from ledfx.integrations.spotify import Triggers, as_triggers, others_in


def with_song_moments(config: dict[str, object]) -> dict[str, object]:
    """config, whose Spotify integration has triggers in its data, as it is stored."""
    return give_ledfx_the_song_moments(config, MigrationReport())


def stored_triggers(ledfx: MagicMock) -> Triggers:
    """What is stored of the triggers of the one Spotify integration."""
    [entry] = [each for each in ledfx.config.integrations if each.type == "spotify"]
    return as_triggers(ledfx.config, entry.id, others_in(entry.data))
