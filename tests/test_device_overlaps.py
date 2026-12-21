"""Which virtuals run on a device: the device reports, the VirtualManager
decides (#2198).

Device.overlapping_virtuals names the other virtuals registered on the
device whose pixels overlap a virtual's, and changes nothing. When a
virtual starts running, or changes its segments while running, the
VirtualManager pauses the virtuals in its way: those overlapping its pixels
and, on each device, the device's own virtual when another virtual streams
to it, or every other virtual when the own virtual runs.
"""

from collections.abc import Iterator, Sequence
from unittest.mock import MagicMock

import numpy as np
import pytest

from ledfx.configuration.fields import DeviceIdStr, VirtualIdStr
from ledfx.configuration.models import Segment, VirtualEntry
from ledfx.devices.dummy import DummyDevice
from ledfx.effects.rainbow import RainbowEffect
from ledfx.errors import Conflict, Invalid
from ledfx.events import VirtualPauseEvent
from ledfx.preview import PreviewSampler
from ledfx.virtuals import EffectRejected, Virtual
from tests.test_api_validation_responses import _devices
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import (
    add_virtual,
    cfg,
    install_virtuals,
    no_render,
    stop_virtuals,
)

KITCHEN = DeviceIdStr("kitchen")
PORCH = DeviceIdStr("porch")


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    """Dummy devices "kitchen" (50 px) and "porch" (30 px).

    On kitchen: its own virtual "kitchen-1", "left" (0..24), "right"
    (25..49) and "middle" (20..29). On porch: a virtual "kitchen", which a
    user named before the device, so it took the id first and the device's
    own virtual became "kitchen-1"."""
    monkeypatch.setattr(Virtual, "thread_function", no_render)
    core = install_virtuals(fake_ledfx())
    devices = _devices(core)
    devices._objects = {}
    for device_id, pixel_count in ((KITCHEN, 50), (PORCH, 30)):
        devices.create(
            id=device_id,
            type="dummy",
            config={"name": device_id, "pixel_count": pixel_count},
            context=context_of_core(core),
        )
    add_virtual(
        core, "kitchen-1", "Kitchen", [["kitchen", 0, 49, False]], is_device="kitchen"
    )
    add_virtual(core, "left", "left", [["kitchen", 0, 24, False]])
    add_virtual(core, "right", "right", [["kitchen", 25, 49, False]])
    add_virtual(core, "middle", "middle", [["kitchen", 20, 29, False]])
    add_virtual(core, "kitchen", "kitchen", [["porch", 0, 29, False]])
    yield core
    stop_virtuals(core)


def kitchen(core: MagicMock) -> DummyDevice:
    device = core.devices.get(KITCHEN)
    assert isinstance(device, DummyDevice)
    return device


def start(core: MagicMock, virtual_id: str) -> None:
    core.virtuals.set_effect(VirtualIdStr(virtual_id), "rainbow", cfg({}))


def running(core: MagicMock) -> set[str]:
    return {virtual.id for virtual in core.virtuals.values() if virtual.active}


def pauses_from_now(core: MagicMock) -> list[str]:
    """From now on, collect the id of each virtual that pauses or runs again."""
    pauses: list[str] = []

    def event_fired(event: object) -> None:
        if isinstance(event, VirtualPauseEvent):
            pauses.append(event.virtual_id)

    core.events.fire_event.side_effect = event_fired
    return pauses


def test_overlapping_virtuals_reports_and_changes_nothing(ledfx: MagicMock) -> None:
    start(ledfx, "left")
    start(ledfx, "right")
    registered_before = list(kitchen(ledfx)._segments)
    assert kitchen(ledfx).overlapping_virtuals("middle", [(20, 29)]) == {
        "left",
        "right",
    }
    assert kitchen(ledfx).overlapping_virtuals("middle", [(10, 10)]) == {"left"}
    assert kitchen(ledfx).overlapping_virtuals("left", [(0, 24)]) == set()
    assert running(ledfx) == {"left", "right"}
    assert kitchen(ledfx)._segments == registered_before


def test_overlapping_virtuals_checks_each_segment_of_a_virtual(
    ledfx: MagicMock,
) -> None:
    """A virtual with several segments, registered in any order, overlaps
    when one of them shares a pixel; ends that touch share that pixel."""
    device = kitchen(ledfx)
    assert device._segments == []
    device.add_segments_batch("split", [(40, 44), (5, 9)])
    assert device.overlapping_virtuals("probe", [(10, 39)]) == set()
    assert device.overlapping_virtuals("probe", [(9, 9)]) == {"split"}
    assert device.overlapping_virtuals("probe", [(30, 40)]) == {"split"}
    assert device.overlapping_virtuals("probe", [(45, 49), (0, 4)]) == set()
    assert device.overlapping_virtuals("probe", [(0, 4), (44, 49)]) == {"split"}
    assert device.overlapping_virtuals("split", [(0, 49)]) == set()


def test_a_gap_device_keeps_no_virtual_from_running(ledfx: MagicMock) -> None:
    """A gap device is a placeholder, not hardware: virtuals sharing its
    pixels run together."""
    ledfx.devices.create(
        id=DeviceIdStr("gap-1"),
        type="dummy",
        config={"name": "gap-1", "pixel_count": 10},
        context=context_of_core(ledfx),
    )
    add_virtual(
        ledfx, "above", "above", [["kitchen", 0, 4, False], ["gap-1", 0, 9, False]]
    )
    add_virtual(
        ledfx, "below", "below", [["kitchen", 25, 29, False], ["gap-1", 0, 9, False]]
    )
    start(ledfx, "above")
    start(ledfx, "below")
    assert running(ledfx) == {"above", "below"}


def test_virtuals_side_by_side_run_together(ledfx: MagicMock) -> None:
    start(ledfx, "left")
    start(ledfx, "right")
    assert running(ledfx) == {"left", "right"}


def test_a_virtual_pauses_the_virtuals_whose_pixels_it_takes(
    ledfx: MagicMock,
) -> None:
    start(ledfx, "left")
    start(ledfx, "right")
    start(ledfx, "middle")
    assert running(ledfx) == {"middle"}
    assert kitchen(ledfx).virtuals == ["middle"]


def test_new_segments_pause_the_virtuals_they_overlap(ledfx: MagicMock) -> None:
    start(ledfx, "left")
    start(ledfx, "right")
    ledfx.virtuals.set_segments(
        VirtualIdStr("left"), [Segment("kitchen", 0, 30, False)]
    )
    assert running(ledfx) == {"left"}


def test_the_own_virtual_pauses_the_virtuals_streaming_to_its_device(
    ledfx: MagicMock,
) -> None:
    start(ledfx, "left")
    start(ledfx, "kitchen-1")
    assert running(ledfx) == {"kitchen-1"}


def test_a_virtual_streaming_to_a_device_pauses_its_own_virtual(
    ledfx: MagicMock,
) -> None:
    start(ledfx, "kitchen-1")
    start(ledfx, "left")
    assert running(ledfx) == {"left"}


def test_a_virtual_named_like_a_device_is_not_its_own_virtual(
    ledfx: MagicMock,
) -> None:
    """Bug fix: the device took the virtual whose id equals its own for its
    own virtual, so a virtual streaming to kitchen paused "kitchen", a
    virtual on another device. The own virtual is the one whose is_device
    names the device."""
    start(ledfx, "kitchen")
    start(ledfx, "left")
    assert running(ledfx) == {"kitchen", "left"}


def test_a_device_skips_a_virtual_the_manager_no_longer_has(
    ledfx: MagicMock,
) -> None:
    """Bug fix: priority_virtual and active_virtuals read every virtual the
    device lists, and one the VirtualManager no longer has raised
    AttributeError on None."""
    start(ledfx, "left")
    device = kitchen(ledfx)
    device.add_segments_batch("ghost", [(40, 49)])
    assert device.active_virtuals == ["left"]
    priority_virtual = device.priority_virtual
    assert priority_virtual is not None and priority_virtual.id == "left"


class RunningOnceRegistered:
    """Records which other virtuals run each time a given virtual has just
    registered its segments on its devices: from then on, its frames reach
    those pixels."""

    def __init__(
        self, ledfx: MagicMock, virtual_id: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self.others_running: list[set[str]] = []
        register = Virtual.activate_segments

        def register_then_record(virtual: Virtual, segments: Sequence[Segment]) -> None:
            register(virtual, segments)
            if virtual.id == virtual_id:
                self.others_running.append(running(ledfx) - {virtual_id})

        monkeypatch.setattr(Virtual, "activate_segments", register_then_record)


def test_the_virtuals_in_the_way_pause_before_a_new_one_starts(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No frame mixes two virtuals: left, whose pixels middle takes, has
    stopped by the time middle's frames can reach them, as when the device
    paused it while registering middle's segments."""
    start(ledfx, "left")
    start(ledfx, "kitchen")
    recorded = RunningOnceRegistered(ledfx, "middle", monkeypatch)
    start(ledfx, "middle")
    assert recorded.others_running == [{"kitchen"}]


def test_the_own_virtual_pauses_before_a_streaming_virtual_starts(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    start(ledfx, "kitchen-1")
    recorded = RunningOnceRegistered(ledfx, "left", monkeypatch)
    start(ledfx, "left")
    assert recorded.others_running == [set()]


def test_the_virtuals_in_the_way_pause_before_new_segments_register(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    start(ledfx, "left")
    start(ledfx, "right")
    recorded = RunningOnceRegistered(ledfx, "left", monkeypatch)
    ledfx.virtuals.set_segments(
        VirtualIdStr("left"), [Segment("kitchen", 0, 30, False)]
    )
    assert recorded.others_running == [set()]


def test_resuming_a_virtual_pauses_the_ones_in_its_way_first(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    start(ledfx, "left")
    ledfx.virtuals.set_active(VirtualIdStr("left"), False)
    start(ledfx, "middle")
    recorded = RunningOnceRegistered(ledfx, "left", monkeypatch)
    ledfx.virtuals.set_active(VirtualIdStr("left"), True)
    assert recorded.others_running == [set()]
    assert running(ledfx) == {"left"}


@pytest.mark.parametrize("ran_before", [True, False])
def test_the_end_of_a_temporary_effect_takes_no_pixels_back(
    ledfx: MagicMock, ran_before: bool
) -> None:
    """Bug fix: "kitchen-1", started by hand during left's temporary effect, was
    paused when that ended: left took its pixels to get its effect back."""
    start(ledfx, "left")
    if not ran_before:
        ledfx.virtuals.set_active(VirtualIdStr("left"), False)
    ledfx.virtuals.set_effect(
        VirtualIdStr("left"), "singleColor", cfg({}), fallback=30.0
    )
    start(ledfx, "kitchen-1")
    pauses = pauses_from_now(ledfx)

    ledfx.virtuals.fire_fallback(VirtualIdStr("left"))

    left = ledfx.virtuals.get_or_raise(VirtualIdStr("left"))
    assert running(ledfx) == {"kitchen-1"}
    assert left.active_effect.type == "rainbow"
    assert left.entry is not None and left.entry.active is ran_before
    assert pauses == []


def test_the_end_of_a_temporary_effect_runs_a_virtual_whose_pixels_are_free(
    ledfx: MagicMock,
) -> None:
    start(ledfx, "left")
    ledfx.virtuals.set_effect(
        VirtualIdStr("left"), "singleColor", cfg({}), fallback=30.0
    )
    start(ledfx, "kitchen-1")
    ledfx.virtuals.set_active(VirtualIdStr("kitchen-1"), False)

    ledfx.virtuals.fire_fallback(VirtualIdStr("left"))

    assert running(ledfx) == {"left"}


def test_a_device_turns_off_when_a_paused_virtual_refuses_its_effect_back(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """left ran only for its temporary effect, so nothing uses kitchen after."""
    start(ledfx, "left")
    ledfx.virtuals.set_active(VirtualIdStr("left"), False)
    ledfx.virtuals.set_effect(
        VirtualIdStr("left"), "singleColor", cfg({}), fallback=30.0
    )
    assert kitchen(ledfx).is_active()

    def refuse(effect: RainbowEffect, virtual: Virtual) -> None:
        raise RuntimeError("no rainbow today")

    monkeypatch.setattr(RainbowEffect, "activate", refuse)
    ledfx.virtuals.fire_fallback(VirtualIdStr("left"))

    assert running(ledfx) == set()
    assert not kitchen(ledfx).is_active()


def test_a_device_turns_off_when_the_silence_scene_gives_a_refused_effect_back(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """left was paused and ran in the silence scene only."""
    start(ledfx, "left")
    before = ledfx.virtuals.lasting_effect(VirtualIdStr("left"))
    ledfx.virtuals.set_effect(VirtualIdStr("left"), "singleColor", cfg({}))
    assert kitchen(ledfx).is_active()

    def refuse(effect: RainbowEffect, virtual: Virtual) -> None:
        raise RuntimeError("no rainbow today")

    monkeypatch.setattr(RainbowEffect, "activate", refuse)
    with pytest.raises(EffectRejected):
        ledfx.virtuals.bring_back_effect(VirtualIdStr("left"), before, run=False)

    assert running(ledfx) == set()
    assert not kitchen(ledfx).is_active()


@pytest.mark.parametrize("ran_before", [True, False])
def test_a_device_stays_on_while_a_temporary_effect_gives_it_back(
    ledfx: MagicMock, ran_before: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Off and on again would open a new connection (a Hue's takes seconds)."""
    if ran_before:
        start(ledfx, "left")
    start(ledfx, "kitchen-1")
    ledfx.virtuals.set_effect(
        VirtualIdStr("left"), "singleColor", cfg({}), fallback=30.0
    )
    turned_off = MagicMock()
    monkeypatch.setattr(kitchen(ledfx)._supervisor, "unwant", turned_off)

    ledfx.virtuals.fire_fallback(VirtualIdStr("left"))

    assert running(ledfx) == {"kitchen-1"}
    turned_off.assert_not_called()


def test_the_end_of_a_temporary_effect_stores_no_pause(ledfx: MagicMock) -> None:
    """Bug fix: left, stored as running, is paused only because kitchen-1 runs
    on its pixels. A temporary effect on it stored that pause at its end."""
    start(ledfx, "left")
    start(ledfx, "kitchen-1")
    ledfx.virtuals.set_effect(
        VirtualIdStr("left"), "singleColor", cfg({}), fallback=30.0
    )

    ledfx.virtuals.fire_fallback(VirtualIdStr("left"))

    left = ledfx.virtuals.get_or_raise(VirtualIdStr("left"))
    assert left.active is False
    assert left.entry is not None and left.entry.active is True


def test_a_new_colour_for_a_paused_virtual_takes_no_pixels(ledfx: MagicMock) -> None:
    """Bug fix: a colour restarts the effect, which ran left for a moment and
    paused "kitchen-1" for good."""
    ledfx.virtuals.set_effect(VirtualIdStr("left"), "singleColor", cfg({}))
    start(ledfx, "kitchen-1")
    pauses = pauses_from_now(ledfx)

    ledfx.virtuals.patch_effect(VirtualIdStr("left"), cfg({"color": "#00ff00"}))

    left = ledfx.virtuals.get_or_raise(VirtualIdStr("left"))
    assert running(ledfx) == {"kitchen-1"}
    assert left.active_effect.config.color == "#00ff00"
    assert pauses == []


def test_a_paused_virtual_takes_no_pixels_when_ledfx_starts(ledfx: MagicMock) -> None:
    """Bug fix: "late", stored as paused, paused left while its effect was put
    back, and left stayed dark."""
    start(ledfx, "left")
    pauses = pauses_from_now(ledfx)
    late = VirtualEntry.model_validate(
        {
            "id": "late",
            "config": {"name": "late"},
            "segments": [["kitchen", 0, 9, False]],
            "effect": {"type": "rainbow", "config": {}},
            "active": False,
        }
    )
    ledfx.config.virtuals.append(late)

    ledfx.virtuals.create_from_config([late])

    assert running(ledfx) == {"left"}
    effect = ledfx.virtuals.get_or_raise(VirtualIdStr("late")).active_effect
    assert effect is not None and effect.type == "rainbow"
    assert pauses == []


def test_a_virtual_that_cannot_start_leaves_the_others_running(
    ledfx: MagicMock,
) -> None:
    """middle has no effect to resume, so it cannot start: left, paused
    to make way for it, runs again."""
    start(ledfx, "left")
    with pytest.raises(Conflict):
        ledfx.virtuals.set_active(VirtualIdStr("middle"), True)
    assert running(ledfx) == {"left"}
    assert kitchen(ledfx).is_active()


def refuse_to_activate(core: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
    """porch refuses to start, as a Twinkly with a layout collision does."""
    porch = core.devices.get(PORCH)
    assert isinstance(porch, DummyDevice)

    def layout_collision() -> None:
        raise ValueError("porch: layout collision")

    monkeypatch.setattr(porch, "activate", layout_collision)


def test_a_start_that_never_reaches_a_device_leaves_its_virtuals_running(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ "both" starts on porch first, which refuses, so it never registers
    on kitchen: left, which it would have displaced there, keeps running."""
    add_virtual(
        ledfx, "both", "both", [["porch", 0, 9, False], ["kitchen", 20, 29, False]]
    )
    start(ledfx, "left")
    refuse_to_activate(ledfx, monkeypatch)
    start(ledfx, "both")
    assert "left" in running(ledfx)
    assert kitchen(ledfx).virtuals == ["left"]


def test_a_refused_segment_change_leaves_its_virtuals_running(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """left's new segments start on porch, which refuses, so left keeps
    its old ones: right, which the new ones would have displaced, keeps
    running."""
    start(ledfx, "left")
    start(ledfx, "right")
    refuse_to_activate(ledfx, monkeypatch)
    with pytest.raises(Invalid, match="layout collision"):
        ledfx.virtuals.set_segments(
            VirtualIdStr("left"),
            [Segment("porch", 0, 9, False), Segment("kitchen", 0, 30, False)],
        )
    assert ledfx.virtuals.get_or_raise(VirtualIdStr("left")).segments == [
        ["kitchen", 0, 24, False]
    ]
    assert running(ledfx) == {"left", "right"}


def test_a_device_in_use_marks_its_own_virtual_streaming(ledfx: MagicMock) -> None:
    """Bug fix (#2210): the streaming flag went to the virtual whose id
    equals the device's, "kitchen" on porch, instead of kitchen's own
    virtual "kitchen-1"."""
    start(ledfx, "left")
    ledfx.virtuals.check_and_deactivate_devices()
    assert ledfx.virtuals.get_or_raise(VirtualIdStr("kitchen-1")).streaming
    assert not ledfx.virtuals.get_or_raise(VirtualIdStr("kitchen")).streaming


def test_the_device_preview_has_its_own_virtuals_rows(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bug fix (#2210): the device preview took its rows from the virtual
    whose id equals the device's, "kitchen" on porch (one row), instead of
    kitchen's own virtual, even while another virtual streams to it."""
    ledfx.virtuals.set_device_rows(KITCHEN, 2)
    start(ledfx, "left")
    sampler = PreviewSampler(ledfx)
    submitted = MagicMock()
    monkeypatch.setattr(sampler, "submit", submitted)
    # What CoreDeviceFrames.publish does with the frame left sent to kitchen.
    sampler.submit_device(KITCHEN, np.zeros((25, 3)))
    submitted_rows = submitted.call_args.args[3]
    assert submitted_rows == 2


def test_force_color_fills_each_devices_own_virtual(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bug fix: force_color without a virtual filled the virtuals whose id
    equals their is_device, missing "kitchen-1", kitchen's own virtual."""
    filled: list[str] = []

    def record_fill(virtual: Virtual, rgb: tuple[int, int, int]) -> None:
        filled.append(virtual.id)

    monkeypatch.setattr(Virtual, "force_frame", record_fill)
    ledfx.virtuals.force_color(None, "red")
    assert filled == ["kitchen-1"]
