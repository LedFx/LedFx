"""Temporary (fallback) effects, owned on the loop by TemporaryEffects.

The fake core's loop runs nothing itself: run_end_timer runs a temporary
effect's end timer as the loop would when it is due, even one that was
cancelled, as a timer racing its cancellation would."""

import asyncio
import threading
from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING, TypeVar
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import Segment, replace_model
from ledfx.effects import DummyEffect, Effect
from ledfx.effects.audio import AudioInputSource
from ledfx.effects.single_color import SingleColorEffect
from ledfx.effects.texter2d import Texter2d
from ledfx.errors import Conflict
from ledfx.events import EffectCycleCompleteEvent
from ledfx.nowplaying.providers.sendspin import SendspinNowPlayingProvider
from ledfx.nowplaying.service import NowPlayingService
from ledfx.temporary_effects import TemporaryEffect
from ledfx.virtuals import EffectRejected, Virtual
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.loop_in_thread import (
    LoopInThread,
    loop_running_in_another_thread,
)
from tests.test_utilities.virtuals_core import (
    add_virtual,
    another_light,
    cfg,
    install_virtuals,
    lights_shown,
    no_render,
    running_core,
    seed_standard,
    stop_virtuals,
    temporary_effects_of,
)

if TYPE_CHECKING:
    from aiosendspin.models.core import ServerStatePayload

BIRD = VirtualId("dj bird")
MIRROR = VirtualId("mirror")
EMPTY = VirtualId("empty")
MATRIX = VirtualId("matrix")
TAIL = VirtualId("tail")
T = TypeVar("T")


def new_timer_handle(
    delay: float, callback: Callable[..., object], *args: object
) -> MagicMock:
    return MagicMock(spec=asyncio.TimerHandle)


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    for core in running_core(monkeypatch):
        # A handle of its own for each timer, to tell which was cancelled.
        core.loop.call_later.side_effect = new_timer_handle
        yield core


def run_end_timer(ledfx: MagicMock, temporary: TemporaryEffect) -> None:
    """Run the end timer scheduled for temporary, as the loop would."""
    for scheduled in ledfx.loop.call_later.call_args_list:
        _delay, callback, *args = scheduled.args
        if args == [temporary]:
            callback(*args)
            return
    raise AssertionError("no end timer was scheduled for that temporary effect")


def end_timer_of(temporary: TemporaryEffect) -> MagicMock:
    """The fake loop's handle for temporary's end timer."""
    handle = temporary.end_timer
    assert isinstance(handle, MagicMock)
    return handle


def start_temporary(
    ledfx: MagicMock, virtual_id: VirtualId, type_id: str, seconds: float = 30.0
) -> TemporaryEffect:
    virtual = ledfx.virtuals.set_effect(virtual_id, type_id, cfg({}), fallback=seconds)
    temporary = temporary_effects_of(ledfx).running_on(virtual)
    assert temporary is not None
    return temporary


def running_type(ledfx: MagicMock, virtual_id: VirtualId) -> str | None:
    effect = ledfx.virtuals.get_or_raise(virtual_id).active_effect
    return effect.type if isinstance(effect, Effect) else None


def test_the_end_timer_brings_the_previous_effect_back(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "single_color", cfg({"color": "#00ff00"}))
    temporary = start_temporary(ledfx, BIRD, "rainbow")

    run_end_timer(ledfx, temporary)

    virtual = ledfx.virtuals.get_or_raise(BIRD)
    assert running_type(ledfx, BIRD) == "single_color"
    assert virtual.active_effect.config.color == "#00ff00"
    assert temporary_effects_of(ledfx).running_on(virtual) is None


@pytest.mark.parametrize("step", ["__init__", "activate"])
@pytest.mark.parametrize("error", [ValueError("boom"), IndexError("boom")])
def test_one_goes_also_when_the_effect_before_it_can_not_come_back(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch, step: str, error: Exception
) -> None:
    ledfx.virtuals.set_effect(BIRD, "single_color", cfg({}))
    temporary = start_temporary(ledfx, BIRD, "rainbow")
    monkeypatch.setattr(SingleColorEffect, step, MagicMock(side_effect=error))
    run_end_timer(ledfx, temporary)
    virtual = ledfx.virtuals.get_or_raise(BIRD)
    assert virtual.active_effect is None
    assert not virtual.active
    # A restart tries it again.
    assert virtual.entry is not None and virtual.entry.effect is not None
    assert virtual.entry.effect.type == "single_color"


def test_a_renewal_keeps_what_the_first_brings_back(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "single_color", cfg({}))
    first = start_temporary(ledfx, BIRD, "rainbow")
    second = start_temporary(ledfx, BIRD, "scroll")

    end_timer_of(first).cancel.assert_called_once()
    assert second.previous is not None and second.previous.type == "single_color"
    run_end_timer(ledfx, first)  # late: the renewal replaced it
    assert running_type(ledfx, BIRD) == "scroll"
    run_end_timer(ledfx, second)
    assert running_type(ledfx, BIRD) == "single_color"


def test_a_deleted_virtual_leaves_the_effect_to_bring_back(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(
        MATRIX,
        "blender",
        cfg({}),
        parts={"mask": another_light(BIRD), "foreground": another_light(MIRROR)},
    )
    temporary = start_temporary(ledfx, MATRIX, "rainbow")

    temporary_effects_of(ledfx).forget_virtual(MIRROR)
    run_end_timer(ledfx, temporary)

    blender = ledfx.virtuals.get_or_raise(MATRIX).active_effect
    assert blender.type == "blender"
    shown = lights_shown(blender.to_store().parts)
    assert shown == {"mask": BIRD, "foreground": ""}


def test_a_resume_before_the_end_leaves_it_to_end(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "single_color", cfg({}))
    temporary = start_temporary(ledfx, BIRD, "rainbow")
    ledfx.virtuals.set_active(BIRD, False)
    ledfx.virtuals.set_active(BIRD, True)

    assert running_type(ledfx, BIRD) == "rainbow"
    run_end_timer(ledfx, temporary)
    assert running_type(ledfx, BIRD) == "single_color"


def test_a_late_timer_after_an_early_end_changes_nothing(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "single_color", cfg({}))
    temporary = start_temporary(ledfx, BIRD, "rainbow")
    ledfx.virtuals.fire_fallback(BIRD)
    ledfx.virtuals.set_effect(BIRD, "scroll", cfg({}))

    run_end_timer(ledfx, temporary)

    assert running_type(ledfx, BIRD) == "scroll"


def test_a_start_after_an_early_end_outlives_the_first_timer(
    ledfx: MagicMock,
) -> None:
    ledfx.virtuals.set_effect(BIRD, "single_color", cfg({}))
    first = start_temporary(ledfx, BIRD, "rainbow")
    ledfx.virtuals.fire_fallback(BIRD)
    second = start_temporary(ledfx, BIRD, "scroll")

    run_end_timer(ledfx, first)

    assert running_type(ledfx, BIRD) == "scroll"
    assert temporary_effects_of(ledfx).running_on(
        ledfx.virtuals.get_or_raise(BIRD)
    ) is (second)


def test_removing_a_virtual_cancels_its_timer(ledfx: MagicMock) -> None:
    temporary = start_temporary(ledfx, MIRROR, "rainbow")

    ledfx.virtuals.remove(MIRROR)

    end_timer_of(temporary).cancel.assert_called_once()
    run_end_timer(ledfx, temporary)  # late: changes nothing
    assert ledfx.virtuals.get(MIRROR) is None


def test_a_late_timer_leaves_a_virtual_that_replaced_its_own(
    ledfx: MagicMock,
) -> None:
    old = start_temporary(ledfx, MIRROR, "rainbow")
    ledfx.virtuals.remove(MIRROR)
    add_virtual(ledfx, MIRROR, "Mirror", [["strip", 0, 49, False]])
    ledfx.virtuals.set_effect(MIRROR, "single_color", cfg({}))
    new = start_temporary(ledfx, MIRROR, "scroll")

    run_end_timer(ledfx, old)

    assert running_type(ledfx, MIRROR) == "scroll"
    assert temporary_effects_of(ledfx).running_on(
        ledfx.virtuals.get_or_raise(MIRROR)
    ) is (new)


def test_a_refused_effect_starts_no_temporary_effect(ledfx: MagicMock) -> None:
    with pytest.raises(EffectRejected):
        ledfx.virtuals.set_effect(EMPTY, "rainbow", cfg({}), fallback=30.0)
    empty = ledfx.virtuals.get_or_raise(EMPTY)
    assert temporary_effects_of(ledfx).running_on(empty) is None
    ledfx.loop.call_later.assert_not_called()


def test_a_normal_effect_drops_the_temporary_one(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "single_color", cfg({}))
    temporary = start_temporary(ledfx, BIRD, "rainbow")
    ledfx.virtuals.set_effect(BIRD, "scroll", cfg({}))

    end_timer_of(temporary).cancel.assert_called_once()
    run_end_timer(ledfx, temporary)
    assert running_type(ledfx, BIRD) == "scroll"


def test_one_started_with_nothing_running_ends_by_clearing(ledfx: MagicMock) -> None:
    temporary = start_temporary(ledfx, BIRD, "rainbow")
    run_end_timer(ledfx, temporary)
    virtual = ledfx.virtuals.get_or_raise(BIRD)
    assert running_type(ledfx, BIRD) is None
    assert virtual.entry is not None and virtual.entry.effect is None


def test_one_started_while_a_clear_fades_out_counts_nothing_as_running(
    ledfx: MagicMock,
) -> None:
    virtual = ledfx.virtuals.set_effect(BIRD, "single_color", cfg({}))
    ledfx.virtuals.set_config(
        BIRD, replace_model(virtual.config, transition_mode="Add", transition_time=0.4)
    )
    ledfx.virtuals.clear_effect(BIRD)
    assert isinstance(virtual.active_effect, DummyEffect)

    temporary = start_temporary(ledfx, BIRD, "rainbow")
    assert temporary.previous is None
    run_end_timer(ledfx, temporary)
    assert running_type(ledfx, BIRD) is None


def test_shutdown_forgets_every_temporary_effect(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "single_color", cfg({}))
    ledfx.virtuals.set_effect(MIRROR, "scroll", cfg({}))
    temporary = [
        start_temporary(ledfx, virtual_id, "rainbow") for virtual_id in (BIRD, MIRROR)
    ]

    temporary_effects_of(ledfx).forget_all()

    for effect in temporary:
        end_timer_of(effect).cancel.assert_called_once()
        run_end_timer(ledfx, effect)
        assert effect.virtual.active_effect is effect.effect


# ---- the virtuals a temporary effect displaces ------------------------------
# "mirror" is on the first ten pixels of "dj bird"; "tail" is on the others.


def running(ledfx: MagicMock) -> set[str]:
    return {virtual.id for virtual in ledfx.virtuals.values() if virtual.active}


def add_tail(ledfx: MagicMock) -> None:
    add_virtual(ledfx, TAIL, "Tail", [["strip", 10, 49, False]])


def bird_displaced_by(ledfx: MagicMock, virtual_id: VirtualId) -> TemporaryEffect:
    """A temporary effect on virtual_id, which has paused dj bird for it."""
    ledfx.virtuals.set_effect(BIRD, "single_color", cfg({}))
    temporary = start_temporary(ledfx, virtual_id, "rainbow")
    assert running(ledfx) == {virtual_id}
    return temporary


def test_the_end_puts_back_the_virtual_it_displaced(ledfx: MagicMock) -> None:
    temporary = bird_displaced_by(ledfx, MIRROR)
    run_end_timer(ledfx, temporary)
    assert running(ledfx) == {BIRD}
    assert running_type(ledfx, BIRD) == "single_color"


def test_an_early_end_puts_it_back_too(ledfx: MagicMock) -> None:
    """Also when mirror was paused, not empty, before."""
    paused_running(ledfx, "rainbow", MIRROR)
    bird_displaced_by(ledfx, MIRROR)
    ledfx.virtuals.fire_fallback(MIRROR)
    assert running(ledfx) == {BIRD}
    assert running_type(ledfx, MIRROR) == "rainbow"


def test_a_renewal_still_puts_it_back(ledfx: MagicMock) -> None:
    bird_displaced_by(ledfx, MIRROR)
    renewed = start_temporary(ledfx, MIRROR, "scroll")
    run_end_timer(ledfx, renewed)
    assert running(ledfx) == {BIRD}


def test_new_segments_displace_too(ledfx: MagicMock) -> None:
    add_tail(ledfx)
    ledfx.virtuals.set_effect(TAIL, "single_color", cfg({}))
    temporary = start_temporary(ledfx, MIRROR, "rainbow")
    assert running(ledfx) == {MIRROR, TAIL}
    ledfx.virtuals.set_segments(MIRROR, [Segment("strip", 0, 19, False)])
    assert running(ledfx) == {MIRROR}

    run_end_timer(ledfx, temporary)
    assert running(ledfx) == {TAIL}


def test_changed_settings_come_back_with_the_virtual(ledfx: MagicMock) -> None:
    temporary = bird_displaced_by(ledfx, MIRROR)
    ledfx.virtuals.patch_effect(BIRD, cfg({"color": "#00ff00"}))
    assert running(ledfx) == {MIRROR}
    run_end_timer(ledfx, temporary)
    assert running(ledfx) == {BIRD}
    virtual = ledfx.virtuals.get_or_raise(BIRD)
    assert virtual.active_effect.config.color == "#00ff00"


def pause(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_active(BIRD, False)


def clear(ledfx: MagicMock) -> None:
    ledfx.virtuals.clear_effect(BIRD)


def delete(ledfx: MagicMock) -> None:
    ledfx.virtuals.remove(BIRD)


def clear_all(ledfx: MagicMock) -> None:
    ledfx.virtuals.clear_all_effects([BIRD])


def forget_its_effect(ledfx: MagicMock) -> None:
    ledfx.virtuals.delete_effect_history(BIRD, "single_color")


def pause_for_a_while(ledfx: MagicMock) -> None:
    """As the end of a silence scene does with a light that was off before it."""
    ledfx.virtuals.set_runtime_active(BIRD, False)


def start_then_pause(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_active(BIRD, True)
    ledfx.virtuals.set_active(BIRD, False)


@pytest.mark.parametrize(
    "change",
    [
        pause,
        clear,
        clear_all,
        forget_its_effect,
        delete,
        pause_for_a_while,
        start_then_pause,
    ],
)
def test_a_displaced_virtual_that_somebody_changed_is_left_alone(
    ledfx: MagicMock, change: Callable[[MagicMock], None]
) -> None:
    temporary = bird_displaced_by(ledfx, MIRROR)
    change(ledfx)
    run_end_timer(ledfx, temporary)
    assert running(ledfx) == set()


@pytest.mark.parametrize(
    "change", [pause, clear, clear_all, forget_its_effect, pause_for_a_while]
)
def test_a_displaced_virtual_that_was_stopped_will_not_run(
    ledfx: MagicMock, change: Callable[[MagicMock], None]
) -> None:
    """A silence scene that starts now remembers it so."""
    bird_displaced_by(ledfx, MIRROR)
    assert ledfx.virtuals.will_run(BIRD)
    change(ledfx)
    assert not ledfx.virtuals.will_run(BIRD)


def test_a_displaced_virtual_started_by_hand_runs_on(ledfx: MagicMock) -> None:
    temporary = bird_displaced_by(ledfx, MIRROR)
    ledfx.virtuals.set_effect(BIRD, "scroll", cfg({}))
    run_end_timer(ledfx, temporary)
    assert running(ledfx) == {BIRD}
    assert running_type(ledfx, BIRD) == "scroll"


def test_a_displaced_virtual_started_by_hand_is_not_put_back_later(
    ledfx: MagicMock,
) -> None:
    """Started by hand, dj bird is off since then for tail's lasting effect."""
    temporary = bird_displaced_by(ledfx, MIRROR)
    add_tail(ledfx)
    ledfx.virtuals.set_active(BIRD, True)
    ledfx.virtuals.set_effect(TAIL, "single_color", cfg({}))
    ledfx.virtuals.set_active(TAIL, False)
    run_end_timer(ledfx, temporary)
    assert running(ledfx) == set()


def test_a_new_virtual_with_a_deleted_ones_id_was_not_displaced(
    ledfx: MagicMock,
) -> None:
    bird_displaced_by(ledfx, MIRROR)
    ledfx.virtuals.remove(BIRD)
    add_virtual(ledfx, BIRD, "dj bird", [["strip", 0, 49, False]])
    assert ledfx.virtuals.will_run(BIRD) is False


def test_a_lasting_effect_in_its_way_keeps_it_paused_for_good(
    ledfx: MagicMock,
) -> None:
    temporary = bird_displaced_by(ledfx, MIRROR)
    add_tail(ledfx)
    ledfx.virtuals.set_effect(TAIL, "single_color", cfg({}))
    run_end_timer(ledfx, temporary)
    assert running(ledfx) == {TAIL}


def test_the_last_temporary_effect_in_its_way_puts_it_back(ledfx: MagicMock) -> None:
    first = bird_displaced_by(ledfx, MIRROR)
    add_tail(ledfx)
    second = start_temporary(ledfx, TAIL, "rainbow")

    run_end_timer(ledfx, first)
    assert running(ledfx) == {TAIL}
    run_end_timer(ledfx, second)
    assert running(ledfx) == {BIRD}


def test_a_displaced_temporary_effect_shows_again_until_its_own_end(
    ledfx: MagicMock,
) -> None:
    ledfx.virtuals.set_effect(BIRD, "single_color", cfg({}))
    of_bird = start_temporary(ledfx, BIRD, "scroll")
    of_mirror = start_temporary(ledfx, MIRROR, "rainbow")

    run_end_timer(ledfx, of_mirror)
    assert (running(ledfx), running_type(ledfx, BIRD)) == ({BIRD}, "scroll")
    run_end_timer(ledfx, of_bird)
    assert (running(ledfx), running_type(ledfx, BIRD)) == ({BIRD}, "single_color")


@pytest.mark.parametrize("birds_ends_first", [True, False])
def test_a_displaced_virtual_runs_on_after_its_own_temporary_effect(
    ledfx: MagicMock, birds_ends_first: bool
) -> None:
    """dj bird was off only for mirror's temporary effect when its own began."""
    of_mirror = bird_displaced_by(ledfx, MIRROR)
    of_bird = start_temporary(ledfx, BIRD, "scroll")
    assert running(ledfx) == {BIRD}

    in_order = [of_bird, of_mirror] if birds_ends_first else [of_mirror, of_bird]
    for temporary in in_order:
        run_end_timer(ledfx, temporary)
    assert (running(ledfx), running_type(ledfx, BIRD)) == ({BIRD}, "single_color")


def test_a_virtual_paused_before_its_own_temporary_effect_stays_paused(
    ledfx: MagicMock,
) -> None:
    """dj bird ran only for its temporary effect, which ended while displaced."""
    paused_running(ledfx, "single_color")
    of_bird = start_temporary(ledfx, BIRD, "scroll")
    of_mirror = start_temporary(ledfx, MIRROR, "rainbow")
    run_end_timer(ledfx, of_bird)
    run_end_timer(ledfx, of_mirror)
    assert running(ledfx) == set()


def test_a_virtual_paused_by_hand_stays_paused_while_another_is_displaced(
    ledfx: MagicMock,
) -> None:
    paused_running(ledfx, "single_color", MATRIX)
    bird_displaced_by(ledfx, MIRROR)
    of_matrix = start_temporary(ledfx, MATRIX, "rainbow")
    run_end_timer(ledfx, of_matrix)
    assert running(ledfx) == {MIRROR}


@pytest.mark.parametrize("lasting", [True, False])
def test_one_that_is_replaced_or_stopped_puts_nothing_back(
    ledfx: MagicMock, lasting: bool
) -> None:
    bird_displaced_by(ledfx, MIRROR)
    if lasting:
        ledfx.virtuals.set_effect(MIRROR, "scroll", cfg({}))
        assert running(ledfx) == {MIRROR}
    ledfx.virtuals.clear_effect(MIRROR)
    ledfx.virtuals.get_or_raise(MIRROR).clear_frame()
    assert running(ledfx) == set()


def test_shutdown_puts_no_displaced_virtual_back(ledfx: MagicMock) -> None:
    bird_displaced_by(ledfx, MIRROR)
    effects = temporary_effects_of(ledfx)
    effects.forget_all()
    effects.put_back_displaced_by(ledfx.virtuals.get_or_raise(MIRROR))
    assert running(ledfx) == {MIRROR}


def test_its_finished_cycle_ends_a_temporary_effect(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "single_color", cfg({}))
    temporary = start_temporary(ledfx, BIRD, "rainbow")

    temporary_effects_of(ledfx)._on_effect_cycle_complete(
        EffectCycleCompleteEvent(
            BIRD, temporary.effect.id, temporary.effect.instance_number
        )
    )

    assert running_type(ledfx, BIRD) == "single_color"


def leaving_type(ledfx: MagicMock) -> str | None:
    """The type of the effect that BIRD's transition mixes with the one it runs."""
    leaving = ledfx.virtuals.get_or_raise(BIRD).leaving_effect
    return leaving.type if isinstance(leaving, Effect) else None


@pytest.mark.parametrize("transition", [None, False, True])
def test_one_shows_the_lights_transition_if_it_is_asked_to(
    ledfx: MagicMock, transition: bool | None
) -> None:
    ledfx.virtuals.set_effect(BIRD, "single_color", cfg({}))
    bird = ledfx.virtuals.set_effect(
        BIRD, "rainbow", cfg({}), fallback=30.0, transition=transition
    )
    assert leaving_type(ledfx) == ("single_color" if transition else None)

    temporary = temporary_effects_of(ledfx).running_on(bird)
    assert temporary is not None
    run_end_timer(ledfx, temporary)

    assert running_type(ledfx, BIRD) == "single_color"
    assert leaving_type(ledfx) == ("rainbow" if transition else None)


@pytest.mark.parametrize("transition", [None, True])
def test_a_renewal_shows_the_transition_only_if_it_is_asked_to(
    ledfx: MagicMock, transition: bool | None
) -> None:
    ledfx.virtuals.set_effect(BIRD, "single_color", cfg({}))
    start_temporary(ledfx, BIRD, "rainbow")
    ledfx.virtuals.set_effect(
        BIRD, "scroll", cfg({}), fallback=30.0, transition=transition
    )
    assert leaving_type(ledfx) == ("rainbow" if transition else None)


def test_a_text_that_scrolled_past_does_not_begin_again_while_it_leaves(
    ledfx: MagicMock,
) -> None:
    ledfx.virtuals.set_effect(BIRD, "single_color", cfg({}))
    bird = ledfx.virtuals.set_effect(
        BIRD, "texter2d", cfg({}), fallback=30.0, transition=True
    )
    text = bird.active_effect

    temporary_effects_of(ledfx)._on_effect_cycle_complete(
        EffectCycleCompleteEvent(BIRD, text.id, text.instance_number)
    )

    assert [effect.type for effect in bird.shown_effects()] == ["single_color"]
    assert isinstance(bird.leaving_effect, DummyEffect)  # out of black, not at once


def test_a_normal_effect_can_cut_in(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "single_color", cfg({}))
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}), transition=False)
    assert ledfx.virtuals.get_or_raise(BIRD).leaving_effect is None


def test_a_restarted_temporary_effect_ends_with_its_own_cycle(
    ledfx: MagicMock,
) -> None:
    ledfx.virtuals.set_effect(BIRD, "single_color", cfg({}))
    before = start_temporary(ledfx, BIRD, "texter2d").effect
    ledfx.virtuals.reset_effect(BIRD)
    now = ledfx.virtuals.get_or_raise(BIRD).active_effect
    cycle_of = temporary_effects_of(ledfx)._on_effect_cycle_complete

    cycle_of(EffectCycleCompleteEvent(BIRD, before.id, before.instance_number))
    assert running_type(ledfx, BIRD) == "texter2d"
    cycle_of(EffectCycleCompleteEvent(BIRD, now.id, now.instance_number))
    assert running_type(ledfx, BIRD) == "single_color"


def test_a_cycle_of_another_effect_changes_nothing(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "single_color", cfg({}))
    first = start_temporary(ledfx, BIRD, "rainbow")
    start_temporary(ledfx, BIRD, "scroll")  # renewal: first no longer runs
    ledfx.virtuals.set_effect(MIRROR, "rainbow", cfg({}))  # not temporary
    mirror_effect = ledfx.virtuals.get_or_raise(MIRROR).active_effect

    for event in (
        EffectCycleCompleteEvent(BIRD, first.effect.id, first.effect.instance_number),
        EffectCycleCompleteEvent(
            MIRROR, mirror_effect.id, mirror_effect.instance_number
        ),
    ):
        temporary_effects_of(ledfx)._on_effect_cycle_complete(event)

    assert running_type(ledfx, BIRD) == "scroll"
    assert running_type(ledfx, MIRROR) == "rainbow"


def finish_a_cycle(ledfx: MagicMock, effect: Effect) -> EffectCycleCompleteEvent:
    """Scroll a texter2d's text past once, as its render thread does, and
    return the cycle event it fires (not yet delivered)."""
    assert isinstance(effect, Texter2d)
    effect._render()  # the first frame lays the text out
    effect.sentence.wordblocks[-1].pose.x = -100  # off the left edge
    ledfx.events.fire_event.reset_mock()
    effect.side_scroll_func()
    fired = [call.args[0] for call in ledfx.events.fire_event.call_args_list]
    [cycle_event] = [e for e in fired if isinstance(e, EffectCycleCompleteEvent)]
    return cycle_event


def test_a_late_cycle_event_leaves_a_new_effect_with_the_same_id(
    ledfx: MagicMock,
) -> None:
    """Track changes start texter2d after texter2d. The first one's cycle
    event is still queued when a second takes the id it freed."""
    ledfx.virtuals.set_effect(MATRIX, "single_color", cfg({}))
    first = start_temporary(ledfx, MATRIX, "texter2d")
    late_event = finish_a_cycle(ledfx, first.effect)
    start_temporary(ledfx, MATRIX, "rainbow")  # first is gone, its id free
    second = start_temporary(ledfx, MATRIX, "texter2d")
    assert second.effect.id == first.effect.id

    temporary_effects_of(ledfx)._on_effect_cycle_complete(late_event)

    matrix = ledfx.virtuals.get_or_raise(MATRIX)
    assert temporary_effects_of(ledfx).running_on(matrix) is second
    assert running_type(ledfx, MATRIX) == "texter2d"


def test_the_cycle_listener_is_registered(ledfx: MagicMock) -> None:
    listeners = [call.args[0] for call in ledfx.events.add_listener.call_args_list]
    assert temporary_effects_of(ledfx)._on_effect_cycle_complete in listeners


# ---- pause state and what is stored (#2050) ---------------------------


def paused_running(
    ledfx: MagicMock, type_id: str, virtual_id: VirtualId = BIRD
) -> Virtual:
    """The virtual paused, with type_id as its effect."""
    ledfx.virtuals.set_effect(virtual_id, type_id, cfg({}))
    virtual = ledfx.virtuals.set_active(virtual_id, False)
    assert virtual.active is False
    return virtual


def test_one_ending_on_a_paused_virtual_pauses_it_again(ledfx: MagicMock) -> None:
    virtual = paused_running(ledfx, "rainbow")
    temporary = start_temporary(ledfx, BIRD, "single_color")
    assert virtual.active is True  # the temporary effect shows

    run_end_timer(ledfx, temporary)

    assert running_type(ledfx, BIRD) == "rainbow"
    assert virtual.active is False
    assert virtual.entry is not None and virtual.entry.active is False


def test_a_temporary_effect_is_not_stored(ledfx: MagicMock) -> None:
    virtual = paused_running(ledfx, "rainbow")
    start_temporary(ledfx, BIRD, "single_color")

    entry = virtual.entry
    assert entry is not None
    assert entry.effect is not None and entry.effect.type == "rainbow"
    assert entry.last_effect == "rainbow"
    assert list(entry.effects) == ["rainbow"]
    assert entry.active is False


def test_resuming_during_one_keeps_the_virtual_running(ledfx: MagicMock) -> None:
    virtual = paused_running(ledfx, "rainbow")
    temporary = start_temporary(ledfx, BIRD, "single_color")
    ledfx.virtuals.set_active(BIRD, True)

    run_end_timer(ledfx, temporary)

    assert running_type(ledfx, BIRD) == "rainbow"
    assert virtual.active is True
    assert virtual.entry is not None and virtual.entry.active is True


def test_pausing_during_one_keeps_the_virtual_paused(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    temporary = start_temporary(ledfx, BIRD, "single_color")
    virtual = ledfx.virtuals.set_active(BIRD, False)

    run_end_timer(ledfx, temporary)

    assert running_type(ledfx, BIRD) == "rainbow"
    assert virtual.active is False
    assert virtual.entry is not None and virtual.entry.active is False


def test_a_failed_resume_leaves_it_ending_paused(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    virtual = paused_running(ledfx, "rainbow")
    temporary = start_temporary(ledfx, BIRD, "single_color")

    def refuse(virtual: Virtual, active: bool) -> None:
        raise Conflict("the virtual cannot run")

    monkeypatch.setattr(ledfx.virtuals, "_set_active", refuse)
    with pytest.raises(Conflict):
        ledfx.virtuals.set_active(BIRD, True)
    monkeypatch.undo()

    run_end_timer(ledfx, temporary)
    assert virtual.active is False


def test_one_ending_under_the_global_pause_stays_paused(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    ledfx.virtuals.set_paused(True)
    temporary = start_temporary(ledfx, BIRD, "single_color")

    run_end_timer(ledfx, temporary)

    virtual = ledfx.virtuals.get_or_raise(BIRD)
    assert running_type(ledfx, BIRD) == "rainbow"
    assert ledfx.virtuals.paused is True
    assert virtual._paused is True


def test_a_clear_drops_it_and_brings_nothing_back(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    temporary = start_temporary(ledfx, BIRD, "single_color")

    virtual = ledfx.virtuals.clear_effect(BIRD)

    assert temporary_effects_of(ledfx).running_on(virtual) is None
    end_timer_of(temporary).cancel.assert_called_once()
    run_end_timer(ledfx, temporary)  # late: changes nothing
    assert running_type(ledfx, BIRD) is None


# ---- the loop thread ---------------------------------------------------


def on_the_loop(running: LoopInThread, call: Callable[[], T]) -> T:
    """Run call on running's loop thread, after anything handed to it
    before, and return what it returned."""

    async def run_call() -> T:
        return call()

    return asyncio.run_coroutine_threadsafe(run_call(), running.loop).result(timeout=5)


@pytest.fixture
def core_on_a_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[MagicMock, LoopInThread]]:
    """A core like the ledfx fixture's, whose VirtualManager was made on a
    real event loop running on another thread; the test runs off it, as
    Sendspin's thread does."""
    monkeypatch.setattr(Virtual, "draw_frame", no_render)
    with loop_running_in_another_thread() as running:
        core = fake_ledfx()
        core.loop = running.loop
        on_the_loop(running, lambda: install_virtuals(core))
        on_the_loop(running, lambda: seed_standard(core))
        yield core, running
        on_the_loop(running, lambda: stop_virtuals(core))


def read_running_on(core: MagicMock, virtual: Virtual) -> None:
    temporary_effects_of(core).running_on(virtual)


def end(core: MagicMock, virtual: Virtual) -> None:
    temporary_effects_of(core).end(virtual)


def forget_all(core: MagicMock, virtual: Virtual) -> None:
    temporary_effects_of(core).forget_all()


def fire_fallback(core: MagicMock, virtual: Virtual) -> None:
    core.virtuals.fire_fallback(VirtualId(virtual.id))


def is_running(core: MagicMock, virtual: Virtual) -> None:
    temporary_effects_of(core).is_running(virtual)


def start(core: MagicMock, virtual: Virtual) -> None:
    temporary_effects_of(core).start(
        virtual, MagicMock(spec=Effect), 30.0, None, resume_active=True, displaced=[]
    )


def drop(core: MagicMock, virtual: Virtual) -> None:
    temporary_effects_of(core).drop(virtual)


def is_displaced(core: MagicMock, virtual: Virtual) -> None:
    temporary_effects_of(core).is_displaced(virtual)


def will_run(core: MagicMock, virtual: Virtual) -> None:
    temporary_effects_of(core).will_run(virtual)


def add_displaced(core: MagicMock, virtual: Virtual) -> None:
    temporary_effects_of(core).add_displaced(virtual, [])


def no_longer_displaced(core: MagicMock, virtual: Virtual) -> None:
    temporary_effects_of(core).no_longer_displaced(virtual)


@pytest.mark.parametrize(
    "call",
    [
        read_running_on,
        is_running,
        is_displaced,
        will_run,
        start,
        add_displaced,
        no_longer_displaced,
        drop,
        end,
        forget_all,
        fire_fallback,
    ],
)
def test_its_methods_raise_off_the_loop(
    core_on_a_loop: tuple[MagicMock, LoopInThread],
    call: Callable[[MagicMock, Virtual], None],
) -> None:
    core, _running = core_on_a_loop
    virtual = core.virtuals.get_or_raise(BIRD)
    with pytest.raises(RuntimeError, match="event loop thread"):
        call(core, virtual)


@pytest.fixture
def sendspin(
    core_on_a_loop: tuple[MagicMock, LoopInThread], monkeypatch: pytest.MonkeyPatch
) -> SendspinNowPlayingProvider:
    """Sendspin's provider, whose tracks show as text on BIRD for 30 s; the
    test's thread stands for Sendspin's."""
    # Not installed everywhere: Sendspin needs Python 3.12.
    pytest.importorskip("aiosendspin", exc_type=ImportError)
    core, running = core_on_a_loop
    monkeypatch.setattr(AudioInputSource, "_audio_stream_active", True)
    core.now_playing = NowPlayingService(core)
    track_text = {"enabled": True, "virtual_ids": [BIRD], "duration": 30}
    on_the_loop(
        running, lambda: core.now_playing.update_config({"track_text": track_text})
    )
    return SendspinNowPlayingProvider(core)


def track(title: str) -> "ServerStatePayload":
    from aiosendspin.models.core import ServerStatePayload
    from aiosendspin.models.metadata import MetadataStatePayload

    return ServerStatePayload(
        metadata=MetadataStatePayload(timestamp=0, title=title, artist="Artist")
    )


def test_two_queued_tracks_bring_the_lights_own_effect_back(
    core_on_a_loop: tuple[MagicMock, LoopInThread],
    sendspin: SendspinNowPlayingProvider,
) -> None:
    core, running = core_on_a_loop
    on_the_loop(running, lambda: core.virtuals.set_effect(BIRD, "scroll", cfg({})))
    loop_may_go_on = threading.Event()
    running.loop.call_soon_threadsafe(loop_may_go_on.wait)
    sendspin.on_metadata(track("First"))
    sendspin.on_metadata(track("Second"))
    loop_may_go_on.set()

    text = on_the_loop(
        running, lambda: core.virtuals.get_or_raise(BIRD).active_effect.config.text
    )
    on_the_loop(running, lambda: core.virtuals.fire_fallback(BIRD))

    assert text == "Artist - Second"
    assert running_type(core, BIRD) == "scroll"


def test_a_late_end_of_a_tracks_text_leaves_the_effect_picked_since(
    core_on_a_loop: tuple[MagicMock, LoopInThread],
    sendspin: SendspinNowPlayingProvider,
) -> None:
    core, running = core_on_a_loop
    temporary_effects = temporary_effects_of(core)
    virtual = core.virtuals.get_or_raise(BIRD)
    sendspin.on_metadata(track("First"))

    def pick_then_end() -> None:
        text = temporary_effects.running_on(virtual)
        assert text is not None
        core.virtuals.set_effect(BIRD, "scroll", cfg({}))
        temporary_effects._time_is_up(text)
        temporary_effects._on_effect_cycle_complete(
            EffectCycleCompleteEvent(BIRD, text.effect.id, text.effect.instance_number)
        )

    on_the_loop(running, pick_then_end)

    assert running_type(core, BIRD) == "scroll"
