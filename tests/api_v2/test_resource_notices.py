"""The table from LedFx's events to v2's change notices."""

import asyncio
import inspect
from collections.abc import AsyncIterator
from unittest.mock import MagicMock

import pytest

from ledfx import events
from ledfx.api.v2.models.virtuals import Virtual
from ledfx.api.v2.resource_notices import (
    NOT_A_CHANGE,
    event_types_about,
    notices_of,
)
from ledfx.events import (
    BaseConfigUpdateEvent,
    Event,
    Resource,
    ResourceChangedEvent,
)
from tests.test_missing_device_segments import core_with_devices, load_room
from tests.test_utilities.virtuals_core import cfg, deliver_events

EVENT_TYPES = {
    value
    for name, value in vars(Event).items()
    if name.isupper() and isinstance(value, str)
}


def _every_event() -> list[Event]:
    """One of each event class, each id in it named after its field."""
    made: list[Event] = []
    for _, cls in inspect.getmembers(events, inspect.isclass):
        if not issubclass(cls, Event) or cls in (Event, ResourceChangedEvent):
            continue
        parameters = list(inspect.signature(cls.__init__).parameters)[1:]
        made.append(
            cls(
                **{
                    name: f"the {name}" if name.endswith("_id") else MagicMock()
                    for name in parameters
                }
            )
        )
    return made


EVERY_EVENT = _every_event()


def test_every_event_is_a_change_or_said_to_be_none() -> None:
    """A new event is put in the table, or in NOT_A_CHANGE."""
    changes = set(event_types_about(Resource))
    assert changes | NOT_A_CHANGE == EVENT_TYPES
    assert not changes & NOT_A_CHANGE


@pytest.mark.parametrize("event", EVERY_EVENT, ids=lambda event: event.event_type)
def test_a_notice_names_what_the_event_names(event: Event) -> None:
    for notice in notices_of(event):
        assert notice.id in (None, f"the {notice.resource}_id")


@pytest.mark.parametrize("resource", list(Resource))
def test_a_resource_is_told_of_by_the_events_that_name_it(resource: Resource) -> None:
    types = event_types_about([resource])
    for event in EVERY_EVENT:
        names_it = any(notice.resource == resource for notice in notices_of(event))
        assert names_it == (event.event_type in types)
    assert Event.RESOURCE_CHANGED in types


def test_new_settings_change_the_system_too() -> None:
    """It says whether a changed setting waits for a restart."""
    notices = notices_of(BaseConfigUpdateEvent({"port": 8899}))
    assert {notice.resource for notice in notices} == {"config", "system"}


def test_a_resource_change_is_passed_on_as_it_is() -> None:
    [notice] = notices_of(ResourceChangedEvent(Resource.ASSET, "a.png", "removed"))
    assert (notice.resource, notice.id, notice.change) == ("asset", "a.png", "removed")


@pytest.fixture
async def ledfx(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    """A core with a real event bus, and the devices "strip" and "desk"."""
    for core in core_with_devices(monkeypatch):
        deliver_events(core)
        core.events.add_listener(
            core.virtuals._on_device_geometry_changed, Event.DEVICE_GEOMETRY_CHANGED
        )
        yield core


def listen(ledfx: MagicMock, resource: Resource) -> list[tuple[str | None, str]]:
    """The id and the change of each notice about resource from now on."""
    heard: list[tuple[str | None, str]] = []

    def hear(event: Event) -> None:
        heard.extend(
            (notice.id, notice.change)
            for notice in notices_of(event)
            if notice.resource == resource
        )

    for event_type in event_types_about([resource]):
        ledfx.events.add_listener(hear, event_type)
    return heard


async def add_lamp(ledfx: MagicMock, pixel_count: int) -> None:
    config = {"name": "lamp", "pixel_count": pixel_count}
    await ledfx.devices.add_new_device("dummy", config)
    await asyncio.sleep(0.01)  # the listeners, and what they fire


async def test_a_new_device_is_named_once(ledfx: MagicMock) -> None:
    heard = listen(ledfx, Resource.DEVICE)
    await add_lamp(ledfx, 10)
    assert heard == [("lamp", "changed")]


@pytest.mark.parametrize(("pixel_count", "changes"), [(10, False), (5, True)])
async def test_a_virtual_is_named_if_a_device_that_is_back_changes_it(
    ledfx: MagicMock, pixel_count: int, changes: bool
) -> None:
    """Its segment on the lamp was kept while the lamp was missing."""
    room = load_room(ledfx)
    heard = listen(ledfx, Resource.VIRTUAL)
    before = Virtual.of(room, dmx_mapped=False, matching_preset_id=None)
    await add_lamp(ledfx, pixel_count)
    assert (
        Virtual.of(room, dmx_mapped=False, matching_preset_id=None) != before
    ) == changes
    assert ((room.id, "changed") in heard) == changes


async def test_a_change_of_the_palette_gives_one_notice(ledfx: MagicMock) -> None:
    """Also when v1 makes it, by name. The other kind did not change."""
    colors = listen(ledfx, Resource.COLOR)
    gradients = listen(ledfx, Resource.GRADIENT)
    palette = ledfx.palette
    mine = palette.colors.create("Mine", "#ff0000").id
    palette.colors.update(mine, value="#00ff00")
    palette.colors.save_by_name("Mine", "#0000ff")
    palette.colors.delete(mine)
    await asyncio.sleep(0.01)  # the listeners
    assert colors == [(mine, "changed")] * 3 + [(mine, "removed")]
    assert gradients == []

    css = "linear-gradient(90deg, #ff0000 0%, #ffff00 100%)"
    dawn = palette.gradients.create("Dawn", css).id
    palette.gradients.delete_by_name("Dawn")
    await asyncio.sleep(0.01)
    assert gradients == [(dawn, "changed"), (dawn, "removed")]
    assert len(colors) == 4


async def test_a_light_that_keeps_the_value_of_a_deleted_color_is_said(
    ledfx: MagicMock,
) -> None:
    """GET /virtuals/{virtual_id}/effects shows it."""
    room = load_room(ledfx)
    coral = ledfx.palette.colors.create("Coral", "#ff7f50").id
    ledfx.virtuals.set_effect(room.id, "singleColor", cfg({"color": coral}))
    ledfx.virtuals.set_effect(room.id, "rainbow", cfg({}))
    await asyncio.sleep(0.01)  # the listeners
    notices = listen(ledfx, Resource.VIRTUAL)
    ledfx.palette.colors.delete(coral)
    await asyncio.sleep(0.01)
    history = dict(ledfx.virtuals.effect_history(room.id))
    assert history["singleColor"].as_dict()["color"] == "#ff7f50"
    assert notices == [(room.id, "changed")]
