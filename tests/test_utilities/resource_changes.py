"""Which ResourceChangedEvents a mocked core fired."""

from unittest.mock import MagicMock

from ledfx.events import ResourceChangedEvent


def resource_changes(ledfx: MagicMock) -> list[tuple[str, str | None, str]]:
    """(resource, id, change) of each one fired so far, in order."""
    fired = [call.args[0] for call in ledfx.events.fire_event.call_args_list]
    return [
        (event.resource, event.id, event.change)
        for event in fired
        if isinstance(event, ResourceChangedEvent)
    ]
