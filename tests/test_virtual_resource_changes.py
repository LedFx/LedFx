"""The VirtualManager says which virtual changed where no other event does."""

import logging
from collections.abc import Iterator, Mapping
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import DeviceId, VirtualId
from ledfx.configuration.models import Segment, replace_model
from ledfx.errors import NotFound, SafeMode
from ledfx.virtuals import VirtualChanges
from tests.test_utilities.resource_changes import resource_changes
from tests.test_utilities.virtuals_core import (
    add_virtual,
    another_light,
    enter_safe_mode,
    running_core,
)

BIRD = VirtualId("dj bird")
EMPTY = VirtualId("empty")
MATRIX = VirtualId("matrix")  # the matrix device's own
OVER_MATRIX = VirtualId("over")
SINGLE_COLOR: Mapping[str, Mapping[str, object]] = {
    "single_color": {"type": "single_color", "config": {}}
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


def told_of_matrix(ledfx: MagicMock) -> bool:
    """Whether matrix was said to have changed since the last call."""
    told = ("virtual", "matrix", "changed") in resource_changes(ledfx)
    ledfx.events.fire_event.reset_mock()
    return told


def test_a_virtual_changes_as_another_takes_its_device_and_leaves_it(
    ledfx: MagicMock,
) -> None:
    matrix = ledfx.virtuals.get_or_raise(MATRIX)
    add_virtual(ledfx, OVER_MATRIX, "Over", [["matrix", 0, 63, False]])
    ledfx.virtuals.set_effect(OVER_MATRIX, "single_color", None)
    assert (matrix.streaming, told_of_matrix(ledfx)) == (True, True)
    ledfx.virtuals.set_active(OVER_MATRIX, False)
    assert (matrix.streaming, told_of_matrix(ledfx)) == (False, True)
    ledfx.virtuals.set_active(OVER_MATRIX, True)
    assert (matrix.streaming, told_of_matrix(ledfx)) == (True, True)
    ledfx.virtuals.check_and_deactivate_devices()
    assert (matrix.streaming, told_of_matrix(ledfx)) == (True, False)
    ledfx.virtuals.remove(OVER_MATRIX)
    assert (matrix.streaming, told_of_matrix(ledfx)) == (False, True)


def test_the_log_says_only_which_lights_changed(
    ledfx: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    """A list of them all, each time one did, left room for nothing else."""

    def logged_about() -> list[str]:
        told = [
            str(value)
            for line in caplog.records
            if line.name == "ledfx.virtuals"
            for value in line.args or ()
        ]
        caplog.clear()
        return sorted(told)

    caplog.set_level(logging.INFO, logger="ledfx.virtuals")
    matrix = ledfx.virtuals.get_or_raise(MATRIX)
    over = add_virtual(ledfx, OVER_MATRIX, "Over", [["matrix", 0, 63, False]])
    both_and_the_device = sorted(
        [matrix.log_name, over.log_name, ledfx.devices.get("matrix").log_name]
    )
    logged_about()

    ledfx.virtuals.set_effect(OVER_MATRIX, "single_color", None)
    assert logged_about() == both_and_the_device
    ledfx.virtuals.check_and_deactivate_devices()
    ledfx.virtuals.set_effect(OVER_MATRIX, "rainbow", None)
    assert logged_about() == []
    ledfx.virtuals.set_active(OVER_MATRIX, False)
    assert logged_about() == both_and_the_device
    ledfx.virtuals.check_and_deactivate_devices()
    assert logged_about() == []


def test_clearing_the_effect_of_a_virtual_that_is_off_changes_it(
    ledfx: MagicMock,
) -> None:
    ledfx.virtuals.set_effect(MATRIX, "single_color", None)
    ledfx.virtuals.set_active(MATRIX, False)
    ledfx.events.fire_event.reset_mock()
    ledfx.virtuals.clear_all_effects([MATRIX])
    assert ledfx.virtuals.get_or_raise(MATRIX).active_effect is None
    assert resource_changes(ledfx) == [("virtual", "matrix", "changed")]
    ledfx.events.fire_event.reset_mock()
    ledfx.virtuals.clear_all_effects([MATRIX])
    assert resource_changes(ledfx) == []


def test_the_same_segments_change_nothing(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_segments(BIRD, [Segment("strip", 0, 49, False)])
    assert resource_changes(ledfx) == []


def test_a_device_that_shrank_changes_the_virtuals_it_clamps(ledfx: MagicMock) -> None:
    ledfx.devices.get("strip").pixel_count = 20
    ledfx.virtuals.fit_to_device(DeviceId("strip"))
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
        ("virtual", "empty", "changed"),
        ("virtual", "matrix", "changed"),
    ]


def test_a_virtual_that_has_the_shared_transition_already_did_not_change(
    ledfx: MagicMock,
) -> None:
    ledfx.virtuals.get_or_raise(VirtualId("mirror")).take_transition("Add", 3.0)
    ledfx.events.fire_event.reset_mock()
    ledfx.config.global_transitions = True
    bird = ledfx.virtuals.get_or_raise(BIRD)
    ledfx.virtuals.set_config(
        BIRD, replace_model(bird.config, transition_mode="Add", transition_time=3.0)
    )
    assert resource_changes(ledfx) == [
        ("virtual", "empty", "changed"),
        ("virtual", "matrix", "changed"),
    ]


def test_a_forgotten_effect_changes_the_virtual(ledfx: MagicMock) -> None:
    add_virtual(ledfx, "old", "Old", [], effects=SINGLE_COLOR)
    ledfx.events.fire_event.reset_mock()
    ledfx.virtuals.delete_effect_history(VirtualId("old"), "single_color")
    assert resource_changes(ledfx) == [("virtual", "old", "changed")]


def test_a_refused_change_says_nothing(ledfx: MagicMock) -> None:
    with pytest.raises(NotFound):
        ledfx.virtuals.delete_effect_history(BIRD, "single_color")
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
        effects={
            "blender": {
                "type": "blender",
                "config": {},
                "parts": {"mask": another_light("mirror")},
            }
        },
    )
    ledfx.events.fire_event.reset_mock()
    ledfx.virtuals.remove(VirtualId("mirror"))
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
    ledfx.virtuals.remove_device(DeviceId("matrix"))
    assert ("virtual", "part", "changed") in resource_changes(ledfx)
