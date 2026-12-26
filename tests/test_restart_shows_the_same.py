"""What a restart shows is what was lit before: of lights that share LEDs, one
that is off because another took its place stays off."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import Scene, Segment
from ledfx.scenes import SceneManager
from ledfx.virtuals import OffBecause, VirtualChanges
from tests.api_v2.virtuals_client import IDS
from tests.test_utilities.virtuals_core import add_virtual, running_core

# Two parts of the strip and the whole of it, as a group has the LEDs of others.
# The first group comes before its parts in the config, the last one after them.
FIRST_GROUP = VirtualId(IDS.bird)
LEFT = VirtualId("vrt_1eft000000")
RIGHT = VirtualId("vrt_r1ght00000")
LAST_GROUP = VirtualId("vrt_1astgr0up0")
MATRIX = VirtualId(IDS.matrix)
ALL = (FIRST_GROUP, LEFT, RIGHT, LAST_GROUP, MATRIX)


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    for core in running_core(monkeypatch, IDS):
        end = core.virtuals.get_or_raise(FIRST_GROUP).segments[0][2]
        half = end // 2
        core.virtuals.set_segments(MATRIX, [Segment(IDS.matrix_device, 0, 31, False)])
        add_virtual(core, LEFT, "Left", [[IDS.strip, 0, half, False]])
        add_virtual(core, RIGHT, "Right", [[IDS.strip, half + 1, end, False]])
        add_virtual(core, LAST_GROUP, "Everything", [[IDS.strip, 0, end, False]])
        yield core


def start(ledfx: MagicMock, *lights: VirtualId) -> None:
    for light in lights:
        ledfx.virtuals.set_effect(light, "rainbow", None)


def lit(ledfx: MagicMock) -> set[VirtualId]:
    return {light for light in ALL if ledfx.virtuals.get_or_raise(light).active}


def restart(ledfx: MagicMock, *, pause_all: bool = False) -> None:
    virtuals = ledfx.virtuals
    entries = [
        type(virtual.entry).model_validate_json(virtual.entry.model_dump_json())
        for virtual in virtuals.values()
    ]
    for entry in entries:
        virtuals.get_or_raise(entry.id).active = False
        virtuals.destroy(entry.id)
    ledfx.config.virtuals[:] = entries
    virtuals.create_from_config(entries, pause_all=pause_all)


@pytest.mark.parametrize("group", [FIRST_GROUP, LAST_GROUP])
def test_what_was_dark_stays_dark(ledfx: MagicMock, group: VirtualId) -> None:
    start(ledfx, group, LEFT)
    ledfx.virtuals.set_active(LEFT, False)
    assert lit(ledfx) == set()

    restart(ledfx)

    assert lit(ledfx) == set()


@pytest.mark.parametrize("group", [FIRST_GROUP, LAST_GROUP])
def test_the_part_stays_lit_and_the_group_off(
    ledfx: MagicMock, group: VirtualId
) -> None:
    start(ledfx, group, LEFT)

    restart(ledfx)

    assert lit(ledfx) == {LEFT}
    assert ledfx.virtuals.get_or_raise(group).off_because == OffBecause(
        group, LEFT, "same_leds"
    )


@pytest.mark.parametrize("group", [FIRST_GROUP, LAST_GROUP])
def test_the_group_stays_lit_and_its_parts_off(
    ledfx: MagicMock, group: VirtualId
) -> None:
    start(ledfx, LEFT, RIGHT, group)
    restart(ledfx)
    assert lit(ledfx) == {group}


def test_of_two_groups_the_later_start_stays_lit(ledfx: MagicMock) -> None:
    start(ledfx, LAST_GROUP, FIRST_GROUP)
    restart(ledfx)
    assert lit(ledfx) == {FIRST_GROUP}


def test_lights_that_share_nothing_stay_lit(ledfx: MagicMock) -> None:
    start(ledfx, MATRIX, LEFT, RIGHT)
    restart(ledfx)
    assert lit(ledfx) == {MATRIX, LEFT, RIGHT}


def test_a_light_that_is_switched_on_again_stays_lit(ledfx: MagicMock) -> None:
    start(ledfx, LAST_GROUP, LEFT)
    ledfx.virtuals.set_active(LAST_GROUP, True)
    restart(ledfx)
    assert lit(ledfx) == {LAST_GROUP}


def test_new_segments_that_take_another_ones_place(ledfx: MagicMock) -> None:
    start(ledfx, RIGHT, LEFT)
    whole = ledfx.virtuals.get_or_raise(LAST_GROUP).segments
    ledfx.virtuals.patch(
        LEFT, VirtualChanges(segments=[Segment(*segment) for segment in whole])
    )
    restart(ledfx)
    assert lit(ledfx) == {LEFT}


def test_a_config_that_has_both_as_lit(ledfx: MagicMock) -> None:
    """As LedFx stored it before 3.0. The later one runs, as it did there. Once
    somebody switches that off, the other one stays off too."""
    start(ledfx, LAST_GROUP, LEFT)
    for light in (LAST_GROUP, LEFT):
        ledfx.virtuals.get_or_raise(light).entry.active = True
    restart(ledfx)
    assert lit(ledfx) == {LAST_GROUP}

    ledfx.virtuals.set_active(LAST_GROUP, False)
    restart(ledfx)

    assert lit(ledfx) == set()


def test_a_scene_that_starts_a_part_after_the_group(ledfx: MagicMock) -> None:
    on = {"action": "activate", "type": "rainbow", "config": {"speed": 1.0}}
    ledfx.config.scenes = {
        "scn_ev3n1ng000": Scene.model_validate(
            {"name": "Evening", "virtuals": {LAST_GROUP: on, LEFT: on}}
        )
    }
    ledfx.scenes = SceneManager(ledfx)
    ledfx.scenes.activate("scn_ev3n1ng000")
    before = lit(ledfx)

    restart(ledfx)

    assert lit(ledfx) == before == {LEFT}


def test_a_copy_is_off_for_no_other_light(ledfx: MagicMock) -> None:
    start(ledfx, LEFT)
    assert ledfx.virtuals.duplicate(LEFT, "Copy").off_because is None


def test_a_restart_in_a_pause(ledfx: MagicMock) -> None:
    start(ledfx, LAST_GROUP, LEFT)
    ledfx.virtuals.set_active(LEFT, False)
    restart(ledfx, pause_all=True)
    assert lit(ledfx) == set()


def test_a_light_started_in_a_silence_gets_its_place_back(ledfx: MagicMock) -> None:
    """As SilenceSceneManager puts back what was there before, and then the light
    that somebody started since."""
    start(ledfx, LAST_GROUP)
    before = ledfx.virtuals.lasting_effect(LAST_GROUP)
    ledfx.virtuals.clear_effect(LAST_GROUP, store=False)
    start(ledfx, LEFT)
    ledfx.virtuals.bring_back_effect(LAST_GROUP, before, run=True)
    ledfx.virtuals.set_runtime_active(LEFT, True)
    assert lit(ledfx) == {LEFT}

    restart(ledfx)

    assert lit(ledfx) == {LEFT}


# ---- what is only for a while ----


def test_a_temporary_effect_took_the_place(ledfx: MagicMock) -> None:
    start(ledfx, LAST_GROUP)
    ledfx.virtuals.set_effect(LEFT, "rainbow", None, fallback=60)
    assert lit(ledfx) == {LEFT}

    restart(ledfx)

    assert lit(ledfx) == {LAST_GROUP}


def test_a_lasting_effect_follows_the_temporary_one(ledfx: MagicMock) -> None:
    start(ledfx, LAST_GROUP)
    ledfx.virtuals.set_effect(LEFT, "rainbow", None, fallback=60)
    start(ledfx, LEFT)
    restart(ledfx)
    assert lit(ledfx) == {LEFT}


def test_switched_on_for_good_while_its_temporary_effect_runs(
    ledfx: MagicMock,
) -> None:
    start(ledfx, LEFT, LAST_GROUP)
    ledfx.virtuals.set_effect(LEFT, "rainbow", None, fallback=60)
    ledfx.virtuals.set_active(LEFT, True)
    ledfx.virtuals.fire_fallback(LEFT)
    assert lit(ledfx) == {LEFT}

    restart(ledfx)

    assert lit(ledfx) == {LEFT}


def test_a_light_that_comes_back_by_itself_stays_lit(ledfx: MagicMock) -> None:
    """The right part took LEDs of the group for good, and was switched off before
    the temporary effect of the left one ended."""
    start(ledfx, LAST_GROUP)
    ledfx.virtuals.set_effect(LEFT, "rainbow", None, fallback=60)
    start(ledfx, RIGHT)
    ledfx.virtuals.set_active(RIGHT, False)
    ledfx.virtuals.fire_fallback(LEFT)
    assert lit(ledfx) == {LAST_GROUP}

    restart(ledfx)

    assert lit(ledfx) == {LAST_GROUP}


def test_its_own_effect_comes_back_after_the_temporary_one(ledfx: MagicMock) -> None:
    start(ledfx, LAST_GROUP)
    ledfx.virtuals.set_effect(LAST_GROUP, "rainbow", None, fallback=60)
    start(ledfx, LEFT)
    ledfx.virtuals.set_active(LEFT, False)
    ledfx.virtuals.fire_fallback(LAST_GROUP)
    before = lit(ledfx)

    restart(ledfx)

    assert lit(ledfx) == before == {LAST_GROUP}


def test_something_that_is_not_stored_took_the_place(ledfx: MagicMock) -> None:
    """The cover of a song, or a silence scene. A restart forgets it."""
    start(ledfx, LAST_GROUP)
    ledfx.virtuals.set_effect(LEFT, "rainbow", None, store=False)
    start(ledfx, MATRIX)  # a stored start elsewhere changes nothing about it
    assert lit(ledfx) == {LEFT, MATRIX}

    restart(ledfx)

    assert lit(ledfx) == {LAST_GROUP, MATRIX}


def test_a_refused_start_stores_nothing(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    start(ledfx, LAST_GROUP)
    left = ledfx.virtuals.get_or_raise(LEFT)
    with monkeypatch.context() as refusing:
        refusing.setattr(left, "activate", MagicMock(side_effect=RuntimeError("no")))
        with pytest.raises(Exception, match="no"):
            start(ledfx, LEFT)
    restart(ledfx)
    assert lit(ledfx) == {LAST_GROUP}
