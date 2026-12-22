"""Each core owns its VirtualManager: a plain instance the core creates,
not a singleton shared by every core."""

from unittest.mock import MagicMock

import pytest

from ledfx.events import Event
from ledfx.virtuals import Virtual, VirtualManager
from tests.test_utilities.fake_ledfx import core_device_frames, fake_ledfx
from tests.test_utilities.virtuals_core import (
    add_virtual,
    install_virtuals,
    no_render,
    stop_virtuals,
)


def listeners_for(core: MagicMock, event_type: str) -> list[object]:
    """The callbacks the core's (mocked) event bus was given for event_type."""
    return [
        call.args[0]
        for call in core.events.add_listener.call_args_list
        if call.args[1] == event_type
    ]


def test_each_core_gets_its_own_virtual_manager() -> None:
    first_core = fake_ledfx()
    second_core = fake_ledfx()
    for core in (first_core, second_core):
        core.events.add_listener.reset_mock()  # the found list listens too

    first = VirtualManager(first_core, core_device_frames(first_core))
    second = VirtualManager(second_core, core_device_frames(second_core))

    assert first is not second
    # Each listens on its own core's event bus, once.
    assert listeners_for(first_core, Event.LEDFX_SHUTDOWN) == [first._on_shutdown]
    assert listeners_for(second_core, Event.LEDFX_SHUTDOWN) == [second._on_shutdown]
    assert listeners_for(second_core, Event.DEVICE_GEOMETRY_CHANGED) == [
        second._on_device_geometry_changed
    ]
    # Its temporary effects end on its own core's effect cycles.
    assert listeners_for(second_core, Event.EFFECT_CYCLE_COMPLETE) == [
        second._temporary_effects._on_effect_cycle_complete
    ]


def test_a_second_core_leaves_the_first_cores_virtuals_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(Virtual, "draw_frame", no_render)
    first_core = install_virtuals(fake_ledfx())
    add_virtual(first_core, "dj bird", "DJ Bird", [["strip", 0, 49, False]])
    second_core = install_virtuals(fake_ledfx())
    try:
        assert [virtual.id for virtual in first_core.virtuals.values()] == ["dj bird"]
        assert list(second_core.virtuals.values()) == []
    finally:
        stop_virtuals(first_core)
        stop_virtuals(second_core)


def test_its_enum_source_lists_its_own_virtuals(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(Virtual, "draw_frame", no_render)
    core = install_virtuals(fake_ledfx())
    add_virtual(core, "dj bird", "DJ Bird", [["strip", 0, 49, False]])
    add_virtual(core, "mirror", "Mirror", [["strip", 0, 9, False]])
    try:
        source = core.virtuals.enum_source()
        assert source.options() == ["dj bird", "mirror"]
        assert source.names is not None
        assert source.names() == ["DJ Bird", "Mirror"]
    finally:
        stop_virtuals(core)
