"""What a QLC+ integration stores, without the ids that LedFx made."""

from ledfx.integrations.qlc import stored_event


def without_ids(data: object) -> list[object]:
    """data, with a list of type, filter, active and payload for each event. A
    damaged one, which has no id, stays as it is."""
    assert isinstance(data, list)
    events = [(entry, stored_event(entry)) for entry in data]
    assert all(event is None or event.id for _, event in events)
    return [entry if event is None else list(event)[:4] for entry, event in events]
