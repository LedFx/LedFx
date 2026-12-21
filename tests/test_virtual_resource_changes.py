"""The VirtualManager says which virtual changed where no other event does."""

from collections.abc import Iterator, Mapping
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import DeviceIdStr, VirtualIdStr
from ledfx.configuration.models import Segment, replace_model
from ledfx.errors import NotFound, SafeMode
from ledfx.virtuals import VirtualChanges
from tests.test_utilities.resource_changes import resource_changes
from tests.test_utilities.virtuals_core import (
    add_virtual,
    enter_safe_mode,
    running_core,
)

BIRD = VirtualIdStr("dj bird")
EMPTY = VirtualIdStr("empty")
SINGLE_COLOR: Mapping[str, Mapping[str, object]] = {
    "singleColor": {"type": "singleColor", "config": {}}
}


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    for ledfx in running_core(monkeypatch):
        ledfx.events.fire_event.reset_mock()
        yield ledfx


def test_new_segments_change_their_virtual(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_segments(EMPTY, [Segment("strip", 0, 9, False)])
    assert resource_changes(ledfx) == [("virtual", "empty", "changed")]


def test_a_patch_of_segments_changes_the_virtual(ledfx: MagicMock) -> None:
    ledfx.virtuals.patch(
        EMPTY, VirtualChanges(segments=[Segment("strip", 0, 9, False)])
    )
    assert resource_changes(ledfx) == [("virtual", "empty", "changed")]


def test_the_same_segments_change_nothing(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_segments(BIRD, [Segment("strip", 0, 49, False)])
    assert resource_changes(ledfx) == []


def test_a_device_that_shrank_changes_the_virtuals_it_clamps(ledfx: MagicMock) -> None:
    ledfx.devices.get("strip").pixel_count = 20
    ledfx.virtuals.fit_to_device(DeviceIdStr("strip"))
    assert resource_changes(ledfx) == [("virtual", "dj bird", "changed")]


def test_a_shared_transition_changes_the_virtuals_that_take_it(
    ledfx: MagicMock,
) -> None:
    ledfx.config.global_transitions = True
    bird = ledfx.virtuals.get_or_raise(BIRD)
    ledfx.virtuals.set_config(BIRD, replace_model(bird.config, transition_time=3.0))
    # dj bird itself has its virtual_config_update.
    assert resource_changes(ledfx) == [
        ("virtual", "mirror", "changed"),
        ("virtual", "matrix", "changed"),
    ]


def test_a_virtual_that_has_the_shared_transition_already_did_not_change(
    ledfx: MagicMock,
) -> None:
    ledfx.virtuals.get_or_raise(VirtualIdStr("mirror")).take_transition("Add", 3.0)
    ledfx.events.fire_event.reset_mock()
    ledfx.config.global_transitions = True
    bird = ledfx.virtuals.get_or_raise(BIRD)
    ledfx.virtuals.set_config(
        BIRD, replace_model(bird.config, transition_mode="Add", transition_time=3.0)
    )
    assert resource_changes(ledfx) == [("virtual", "matrix", "changed")]


def test_a_forgotten_effect_changes_the_virtual(ledfx: MagicMock) -> None:
    add_virtual(ledfx, "old", "Old", [], effects=SINGLE_COLOR)
    ledfx.events.fire_event.reset_mock()
    ledfx.virtuals.delete_effect_history(VirtualIdStr("old"), "singleColor")
    assert resource_changes(ledfx) == [("virtual", "old", "changed")]


def test_a_refused_change_says_nothing(ledfx: MagicMock) -> None:
    with pytest.raises(NotFound):
        ledfx.virtuals.delete_effect_history(BIRD, "singleColor")
    enter_safe_mode(ledfx)
    with pytest.raises(SafeMode):
        ledfx.virtuals.set_segments(EMPTY, [Segment("strip", 0, 9, False)])
    assert resource_changes(ledfx) == []


def test_a_deleted_virtual_changes_those_whose_stored_effects_named_it(
    ledfx: MagicMock,
) -> None:
    add_virtual(
        ledfx,
        "blend",
        "Blend",
        [],
        effects={"blender": {"type": "blender", "config": {"mask": "mirror"}}},
    )
    ledfx.events.fire_event.reset_mock()
    ledfx.virtuals.remove(VirtualIdStr("mirror"))
    assert resource_changes(ledfx) == [("virtual", "blend", "changed")]


def test_a_deleted_device_changes_the_part_of_it_that_stays(ledfx: MagicMock) -> None:
    add_virtual(
        ledfx,
        "part",
        "Part",
        [["strip", 0, 9, False]],
        part_of={"device_id": "matrix", "part": "a"},
    )
    ledfx.events.fire_event.reset_mock()
    ledfx.virtuals.remove_device(DeviceIdStr("matrix"))
    assert ("virtual", "part", "changed") in resource_changes(ledfx)
