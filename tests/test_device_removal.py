"""Removing a device, through the v1 DELETE /api/devices/{id} and through
removing the device's own virtual.

The fake core holds devices "strip" (50 px) and "matrix" (64 px) and these
virtuals:
- "dj bird", "mirror": only on strip;
- "strip": the strip device's own virtual;
- "strip-top": a sub-virtual, the top 10 px of strip;
- "span": 10 px of strip, then all of matrix;
- "matrix": the matrix device's own virtual;
- "empty": no segments.
Scene "show" names "dj bird", "span" and "matrix".
"""

from collections.abc import Awaitable, Callable, Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.api.device import DeviceEndpoint
from ledfx.configuration.fields import DeviceIdStr, VirtualIdStr
from ledfx.configuration.models import Scene, Segment
from ledfx.effects import DummyEffect, Effect
from ledfx.errors import Conflict, NotFound, SafeMode
from ledfx.events import EffectClearedEvent
from ledfx.scenes import SceneManager
from ledfx.venues import VenueManager
from ledfx.virtuals import Virtual
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.v1_requests import call_v1, v1_reason
from tests.test_utilities.virtuals_core import (
    FakeDevice,
    add_virtual,
    cfg,
    enter_safe_mode,
    entry_ids,
    install_virtuals,
    no_render,
    saves_and_removals,
    seed_standard,
    stop_virtuals,
)

# In the order they go: the device's own virtual last.
GONE_WITH_STRIP = ["dj bird", "mirror", "strip-top", "strip"]


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    monkeypatch.setattr(Virtual, "draw_frame", no_render)
    core = install_virtuals(
        fake_ledfx(
            {
                "devices": [
                    {"id": "strip", "type": "fake", "config": {}},
                    {"id": "matrix", "type": "fake", "config": {}},
                ]
            }
        )
    )
    seed_standard(core)
    add_virtual(core, "strip", "strip", [["strip", 0, 49, False]], is_device="strip")
    add_virtual(core, "strip-top", "strip-top", [["strip", 40, 49, False]])
    add_virtual(
        core,
        "span",
        "Span",
        [["strip", 0, 9, False], ["matrix", 0, 63, False]],
        effect={"type": "single_color", "config": {}},
    )
    core.config.scenes["show"] = Scene.model_validate(
        {
            "name": "Show",
            "virtuals": {
                "dj bird": {"type": "single_color", "config": {}},
                "span": {"type": "single_color", "config": {}},
                "matrix": {"type": "single_color", "config": {}},
            },
        }
    )
    yield core
    stop_virtuals(core)


async def delete_through_v1_route(ledfx: MagicMock) -> None:
    status, body = await call_v1(DeviceEndpoint(ledfx), "DELETE", {}, device_id="strip")
    assert (status, body) == (200, {"status": "success"})


async def remove_own_virtual(ledfx: MagicMock) -> None:
    ledfx.virtuals.remove(VirtualIdStr("strip"))


async def remove_through_the_manager(ledfx: MagicMock) -> None:
    ledfx.virtuals.remove_device(DeviceIdStr("strip"))


REMOVE_STRIP: dict[str, Callable[[MagicMock], Awaitable[None]]] = {
    "v1-route": delete_through_v1_route,
    "own-virtual": remove_own_virtual,
    "manager": remove_through_the_manager,
}

remove_strip_ways = pytest.mark.parametrize(
    "remove_strip", list(REMOVE_STRIP.values()), ids=list(REMOVE_STRIP)
)


def device_ids(ledfx: MagicMock) -> list[str]:
    """The ids of the stored device entries."""
    return [entry.id for entry in ledfx.config.devices]


@remove_strip_ways
async def test_the_device_and_its_entry_go(
    ledfx: MagicMock, remove_strip: Callable[[MagicMock], Awaitable[None]]
) -> None:
    await remove_strip(ledfx)
    assert ledfx.devices.get("strip") is None
    assert device_ids(ledfx) == ["matrix"]


@remove_strip_ways
async def test_virtuals_only_on_the_device_go_with_it(
    ledfx: MagicMock, remove_strip: Callable[[MagicMock], Awaitable[None]]
) -> None:
    """Its own virtual, its sub-virtual and every virtual it alone held up."""
    await remove_strip(ledfx)
    for virtual_id in GONE_WITH_STRIP:
        assert ledfx.virtuals.get(virtual_id) is None
    assert entry_ids(ledfx) == ["empty", "matrix", "span"]


@remove_strip_ways
async def test_each_removed_virtual_is_announced_once_after_the_save(
    ledfx: MagicMock, remove_strip: Callable[[MagicMock], Awaitable[None]]
) -> None:
    record = saves_and_removals(ledfx)
    await remove_strip(ledfx)
    assert record == ["save", *[f"removed {gone}" for gone in GONE_WITH_STRIP]]


def test_a_virtual_deleted_before_a_failure_is_still_announced(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """dj bird is deleted, then clearing mirror raises: dj bird is gone
    from the registry all the same, so the listeners must hear of it."""
    mirror = ledfx.virtuals.get_or_raise(VirtualIdStr("mirror"))

    def clear_frame_fails() -> None:
        raise RuntimeError("clear failed")

    monkeypatch.setattr(mirror, "clear_frame", clear_frame_fails)
    record = saves_and_removals(ledfx)

    with pytest.raises(RuntimeError, match="clear failed"):
        ledfx.virtuals.remove_device(DeviceIdStr("strip"))

    assert ledfx.virtuals.get("dj bird") is None
    assert record == ["removed dj bird"]


@remove_strip_ways
async def test_scenes_forget_the_removed_virtuals(
    ledfx: MagicMock, remove_strip: Callable[[MagicMock], Awaitable[None]]
) -> None:
    ledfx.scenes = SceneManager(ledfx)
    await remove_strip(ledfx)
    assert list(ledfx.config.scenes["show"].virtuals) == ["span", "matrix"]


@remove_strip_ways
async def test_a_virtual_on_other_devices_keeps_those_segments(
    ledfx: MagicMock, remove_strip: Callable[[MagicMock], Awaitable[None]]
) -> None:
    await remove_strip(ledfx)
    span = ledfx.virtuals.get_or_raise(VirtualIdStr("span"))
    assert span.segments == [["matrix", 0, 63, False]]
    assert span.pixel_count == 64
    assert span.entry is not None
    assert span.entry.segments == [["matrix", 0, 63, False]]


@remove_strip_ways
async def test_other_virtuals_are_left_alone(
    ledfx: MagicMock, remove_strip: Callable[[MagicMock], Awaitable[None]]
) -> None:
    await remove_strip(ledfx)
    matrix = ledfx.virtuals.get_or_raise(VirtualIdStr("matrix"))
    assert matrix.segments == [["matrix", 0, 63, False]]
    empty = ledfx.virtuals.get_or_raise(VirtualIdStr("empty"))
    assert empty.segments == []


@remove_strip_ways
async def test_the_config_is_saved_once(
    ledfx: MagicMock, remove_strip: Callable[[MagicMock], Awaitable[None]]
) -> None:
    await remove_strip(ledfx)
    ledfx.config_store.request_save.assert_called_once()


async def test_an_emptied_device_virtual_takes_its_device_too(
    ledfx: MagicMock,
) -> None:
    """The matrix device's own virtual, moved onto strip, is emptied when
    strip goes, so the matrix device goes too, and with it what only it
    held up (span)."""
    ledfx.scenes = SceneManager(ledfx)
    ledfx.virtuals.set_segments(VirtualIdStr("matrix"), [Segment("strip", 0, 9, False)])
    await delete_through_v1_route(ledfx)
    assert ledfx.devices.get("matrix") is None
    assert device_ids(ledfx) == []
    assert entry_ids(ledfx) == ["empty"]
    assert list(ledfx.config.scenes["show"].virtuals) == []


async def test_v1_route_refuses_in_safe_mode(ledfx: MagicMock) -> None:
    """As removing a virtual does: nothing could be saved."""
    enter_safe_mode(ledfx)
    status, body = await call_v1(DeviceEndpoint(ledfx), "DELETE", {}, device_id="strip")
    assert (status, body["status"]) == (200, "failed")
    assert v1_reason(body) == (
        "Config changes are disabled in safe mode: config.json is not valid JSON"
    )
    assert ledfx.devices.get("strip") is not None
    assert device_ids(ledfx) == ["strip", "matrix"]
    for virtual_id in GONE_WITH_STRIP:
        assert ledfx.virtuals.get(virtual_id) is not None
    ledfx.config_store.request_save.assert_not_called()


def cleared_virtual_ids(ledfx: MagicMock) -> list[str]:
    """The virtual of each EffectClearedEvent fired, in order."""
    cleared: list[str] = []
    for fired in ledfx.events.fire_event.call_args_list:
        event = fired.args[0]
        if isinstance(event, EffectClearedEvent):
            cleared.append(event.virtual_id)
    return cleared


@remove_strip_ways
async def test_each_removed_virtual_clears_its_effect_once(
    ledfx: MagicMock, remove_strip: Callable[[MagicMock], Awaitable[None]]
) -> None:
    ledfx.events.fire_event.reset_mock()
    await remove_strip(ledfx)
    assert sorted(cleared_virtual_ids(ledfx)) == sorted(GONE_WITH_STRIP)


@remove_strip_ways
async def test_a_removed_virtual_has_no_clear_frame_left_to_run(
    ledfx: MagicMock, remove_strip: Callable[[MagicMock], Awaitable[None]]
) -> None:
    """A deferred clear_frame would run after the virtual is gone and flush
    through devices whose segments still name it; it is run at once."""
    removed = [
        ledfx.virtuals.get_or_raise(VirtualIdStr(virtual_id))
        for virtual_id in GONE_WITH_STRIP
    ]
    await remove_strip(ledfx)
    for virtual in removed:
        assert virtual.clear_handle is None, virtual.id


@remove_strip_ways
async def test_a_kept_virtual_restarts_its_effect_on_what_is_left(
    ledfx: MagicMock, remove_strip: Callable[[MagicMock], Awaitable[None]]
) -> None:
    """Its segments change through Virtual.update_segments, which restarts
    the effect at the new size (74 px before, 64 after)."""
    span = ledfx.virtuals.get_or_raise(VirtualIdStr("span"))
    assert span.active_effect is not None
    assert span.active_effect.pixel_count == 74
    await remove_strip(ledfx)
    assert span.active_effect is not None
    assert span.active_effect.pixel_count == 64


def test_the_manager_refuses_in_safe_mode(ledfx: MagicMock) -> None:
    enter_safe_mode(ledfx)
    with pytest.raises(SafeMode):
        ledfx.virtuals.remove_device(DeviceIdStr("strip"))
    assert ledfx.devices.get("strip") is not None
    assert device_ids(ledfx) == ["strip", "matrix"]
    ledfx.config_store.request_save.assert_not_called()


def test_an_unknown_device_is_not_found(ledfx: MagicMock) -> None:
    with pytest.raises(NotFound, match="Device 'nope' not found"):
        ledfx.virtuals.remove_device(DeviceIdStr("nope"))
    ledfx.config_store.request_save.assert_not_called()


class FirstActivationRefused:
    """An effect's activate that refuses the first call and runs the real
    activate on every later one; attempts counts the calls."""

    def __init__(self, effect: Effect) -> None:
        self.real_activate = effect.activate
        self.attempts = 0

    def activate(self, virtual: Virtual) -> None:
        self.attempts += 1
        if self.attempts == 1:
            raise ValueError("too few pixels")
        self.real_activate(virtual)


def test_a_virtual_that_refuses_its_kept_segments_stops_the_removal(
    ledfx: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Nothing changes: the virtuals shrunk before it get their segments
    back, nothing is removed and nothing is saved."""
    ledfx.virtuals.set_segments(
        VirtualIdStr("matrix"),
        [Segment("matrix", 0, 63, False), Segment("strip", 0, 9, False)],
    )
    both_devices = [["matrix", 0, 63, False], ["strip", 0, 9, False]]
    ledfx.config_store.request_save.reset_mock()
    span = ledfx.virtuals.get_or_raise(VirtualIdStr("span"))
    effect = span.active_effect
    assert isinstance(effect, Effect)
    # Refuses the smaller size, then really restarts at the old one.
    first_refused = FirstActivationRefused(effect)
    monkeypatch.setattr(effect, "activate", first_refused.activate)

    with pytest.raises(Conflict) as refused:
        ledfx.virtuals.remove_device(DeviceIdStr("strip"))
    assert refused.value.detail == (
        f'The device cannot be removed: "{span.name}" does not work with the '
        "segments it would have left. The log has the details."
    )
    assert "refused its remaining segments: too few pixels" in str(refused.value)
    assert "refused its remaining segments: too few pixels" in caplog.text

    matrix = ledfx.virtuals.get_or_raise(VirtualIdStr("matrix"))
    assert matrix.segments == both_devices
    assert matrix.entry is not None
    assert matrix.entry.segments == both_devices
    assert span.segments == [["strip", 0, 9, False], ["matrix", 0, 63, False]]
    # The same effect runs again on span, at the restored 74 px.
    assert first_refused.attempts == 2
    assert span.active_effect is effect
    assert effect.is_active
    assert effect._virtual is span
    assert effect.pixels is not None
    assert effect.pixels.shape == (74, 3)
    assert ledfx.devices.get("strip") is not None
    for virtual_id in GONE_WITH_STRIP:
        assert ledfx.virtuals.get(virtual_id) is not None
    ledfx.config_store.request_save.assert_not_called()


def diagnostics_a_second_later(effect: Effect) -> None:
    """Run the effect's per-frame diagnostics step as if a second had passed
    since its last frame: the step that reports, and reads its virtual."""
    effect.logsec.log_sec(effect.logsec.lasttime + 1.0)


def test_diagnostics_turned_on_after_a_restart_report(ledfx: MagicMock) -> None:
    """Effect.deactivate() detaches the diagnostics helper; activate() must
    attach it again, or turning diag on makes every frame raise."""
    span = ledfx.virtuals.get_or_raise(VirtualIdStr("span"))
    effect = span.active_effect
    assert isinstance(effect, Effect)
    effect._deactivate()
    effect.activate(span)
    effect.update_config({"diag": True})
    diagnostics_a_second_later(effect)
    assert effect.logsec.log


def test_a_restarted_effect_keeps_its_diagnostics_on(ledfx: MagicMock) -> None:
    span = ledfx.virtuals.get_or_raise(VirtualIdStr("span"))
    effect = span.active_effect
    assert isinstance(effect, Effect)
    effect.update_config({"diag": True})
    effect._deactivate()
    effect.activate(span)
    assert effect.logsec.diag
    diagnostics_a_second_later(effect)
    assert effect.logsec.log


@remove_strip_ways
async def test_a_kept_virtual_effect_keeps_its_diagnostics_on(
    ledfx: MagicMock, remove_strip: Callable[[MagicMock], Awaitable[None]]
) -> None:
    """Removing a device restarts the effect of a virtual it shrinks."""
    span = ledfx.virtuals.get_or_raise(VirtualIdStr("span"))
    effect = span.active_effect
    assert isinstance(effect, Effect)
    effect.update_config({"diag": True})
    await remove_strip(ledfx)
    assert span.active_effect is effect
    assert effect.logsec.diag
    diagnostics_a_second_later(effect)
    assert effect.logsec.log


@remove_strip_ways
async def test_a_virtual_fading_out_can_lose_a_device(
    ledfx: MagicMock, remove_strip: Callable[[MagicMock], Awaitable[None]]
) -> None:
    """After clear_effect, until its deferred clear_frame runs, the virtual
    holds a DummyEffect placeholder while the old effect fades. Shrinking
    the virtual resizes the placeholder."""
    ledfx.virtuals.clear_effect(VirtualIdStr("span"))
    span = ledfx.virtuals.get_or_raise(VirtualIdStr("span"))
    placeholder = span.active_effect
    assert isinstance(placeholder, DummyEffect)
    await remove_strip(ledfx)
    assert ledfx.devices.get("strip") is None
    assert span.segments == [["matrix", 0, 63, False]]
    assert span.active_effect is placeholder
    assert placeholder.is_active
    assert placeholder.pixel_count == 64
    assert placeholder.pixels is not None
    assert placeholder.pixels.shape == (64, 3)


class FailsOnce:
    """A step of a delete that raises the first time it runs."""

    def __init__(self, step: Callable[..., None]) -> None:
        self.step = step
        self.failed = False

    def __call__(self, *args: object) -> None:
        if not self.failed:
            self.failed = True
            raise RuntimeError("no luck")
        self.step(*args)


@pytest.fixture(params=["scenes.forget_virtual", "preview_sampler.forget"])
def failing_step(
    request: pytest.FixtureRequest, ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A step of a virtual's delete fails once: one in the middle, or one at
    its end."""
    owner_name, method = str(request.param).split(".")
    owner = getattr(ledfx, owner_name)
    monkeypatch.setattr(owner, method, FailsOnce(getattr(owner, method)))


@pytest.mark.usefixtures("failing_step")
def test_a_virtual_delete_that_failed_can_be_repeated(ledfx: MagicMock) -> None:
    """The virtual itself goes last, so it is still there to delete."""
    mirror = VirtualIdStr("mirror")
    record = saves_and_removals(ledfx)
    with pytest.raises(RuntimeError, match="no luck"):
        ledfx.virtuals.remove(mirror)
    assert ledfx.virtuals.get("mirror") is not None
    assert "mirror" in entry_ids(ledfx)
    assert record == []

    ledfx.virtuals.remove(mirror)

    assert ledfx.virtuals.get("mirror") is None
    assert "mirror" not in entry_ids(ledfx)
    assert record == ["save", "removed mirror"]


@pytest.mark.usefixtures("failing_step")
def test_a_device_removal_that_failed_can_be_repeated(ledfx: MagicMock) -> None:
    """And every virtual that goes with the device is announced once."""
    strip = DeviceIdStr("strip")
    record = saves_and_removals(ledfx)
    with pytest.raises(RuntimeError, match="no luck"):
        ledfx.virtuals.remove_device(strip)

    ledfx.virtuals.remove_device(strip)

    assert ledfx.devices.get("strip") is None
    assert device_ids(ledfx) == ["matrix"]
    assert entry_ids(ledfx) == ["empty", "matrix", "span"]
    assert record == ["save", *[f"removed {gone}" for gone in GONE_WITH_STRIP]]


@pytest.mark.parametrize(
    "step", ["scenes.forget_virtual", "preview_sampler.forget", "devices.destroy"]
)
def test_a_virtual_that_stays_forgets_the_device_at_a_repeated_removal(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    """The failed removal has shrunk it, and its stored entry came back: were it
    to stay shrunk in memory, the second would have nothing to store."""
    owner_name, method = step.split(".")
    owner = getattr(ledfx, owner_name)
    monkeypatch.setattr(owner, method, FailsOnce(getattr(owner, method)))
    span = ledfx.virtuals.get_or_raise(VirtualIdStr("span"))
    assert span.entry is not None
    both_devices = [["strip", 0, 9, False], ["matrix", 0, 63, False]]
    with pytest.raises(RuntimeError, match="no luck"):
        ledfx.virtuals.remove_device(DeviceIdStr("strip"))
    assert (span.segments, span.entry.segments) == (both_devices, both_devices)

    ledfx.virtuals.remove_device(DeviceIdStr("strip"))

    only_matrix = [["matrix", 0, 63, False]]
    assert (span.segments, span.entry.segments) == (only_matrix, only_matrix)


def fail_once_for(
    monkeypatch: pytest.MonkeyPatch, ledfx: MagicMock, failing_id: str
) -> None:
    """The delete of this virtual fails the first time."""
    forget = ledfx.scenes.forget_virtual
    fails_once = FailsOnce(forget)

    def forget_virtual(virtual_id: str) -> None:
        if virtual_id == failing_id:
            fails_once(virtual_id)
        else:
            forget(virtual_id)

    monkeypatch.setattr(ledfx.scenes, "forget_virtual", forget_virtual)


def test_a_device_delete_from_the_ui_can_be_repeated(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The UI deletes a device through its own virtual, so that one has to be
    there until everything else is gone."""
    strip = VirtualIdStr("strip")
    fail_once_for(monkeypatch, ledfx, "strip-top")
    with pytest.raises(RuntimeError, match="no luck"):
        ledfx.virtuals.remove(strip)

    ledfx.virtuals.remove(strip)

    assert ledfx.devices.get("strip") is None
    assert device_ids(ledfx) == ["matrix"]
    assert entry_ids(ledfx) == ["empty", "matrix", "span"]


def test_a_delete_that_takes_two_devices_can_be_repeated(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The matrix's own virtual is only on strip, so the matrix goes too. It
    is gone as a whole, or not at all, when strip's own virtual fails. Its
    part, which is on another device by now, is nobody's part."""
    ledfx.devices._objects["lamp"] = FakeDevice(ledfx, "lamp", 5)
    moved = add_virtual(
        ledfx,
        "moved",
        "Moved",
        [["lamp", 0, 4, False]],
        part_of={"device_id": "matrix", "part": "a"},
    )
    ledfx.virtuals.set_segments(VirtualIdStr("matrix"), [Segment("strip", 0, 9, False)])
    strip = VirtualIdStr("strip")
    fail_once_for(monkeypatch, ledfx, "strip")
    with pytest.raises(RuntimeError, match="no luck"):
        ledfx.virtuals.remove(strip)
    assert ledfx.virtuals.get("matrix") is None
    assert ledfx.devices.get("matrix") is None
    assert device_ids(ledfx) == ["strip"]
    assert moved.part_of is None

    ledfx.virtuals.remove(strip)

    assert device_ids(ledfx) == []
    assert entry_ids(ledfx) == ["empty", "moved"]


def test_a_failed_removal_brings_no_deleted_device_back(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The matrix goes with strip, and is gone when strip's own virtual fails. A
    virtual that stays gets its piece of strip back, and none of the matrix."""
    ledfx.devices._objects["lamp"] = FakeDevice(ledfx, "lamp", 5)
    lamp: list[object] = ["lamp", 0, 4, False]
    strip: list[object] = ["strip", 0, 9, False]
    on_matrix: list[object] = ["matrix", 0, 9, False]
    all_three = add_virtual(ledfx, "all-three", "All", [lamp, on_matrix, strip])
    two = add_virtual(ledfx, "two", "Two", [lamp, on_matrix])
    ledfx.virtuals.set_segments(VirtualIdStr("matrix"), [Segment("strip", 0, 9, False)])
    fail_once_for(monkeypatch, ledfx, "strip")
    with pytest.raises(RuntimeError, match="no luck"):
        ledfx.virtuals.remove(VirtualIdStr("strip"))
    assert ledfx.devices.get("matrix") is None
    for virtual, segments in ((all_three, [lamp, strip]), (two, [lamp])):
        assert virtual.entry is not None
        assert (virtual.segments, virtual.entry.segments) == (segments, segments)

    ledfx.virtuals.remove(VirtualIdStr("strip"))

    for virtual in (all_three, two):
        assert virtual.entry is not None
        assert (virtual.segments, virtual.entry.segments) == ([lamp], [lamp])


def test_a_failed_removal_leaves_the_device_to_the_virtual_that_spans_it(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The span lights strip again, so strip's own virtual shows as streaming."""
    ledfx.virtuals.set_effect(VirtualIdStr("span"), "single_color", cfg({}))
    own = ledfx.virtuals.get_or_raise(VirtualIdStr("strip"))
    ledfx.virtuals.check_and_deactivate_devices()
    assert own.streaming
    fail_once_for(monkeypatch, ledfx, "strip-top")
    with pytest.raises(RuntimeError, match="no luck"):
        ledfx.virtuals.remove_device(DeviceIdStr("strip"))
    assert own.streaming


def test_an_own_virtual_on_a_device_that_goes_before_it(ledfx: MagicMock) -> None:
    """Strip's own virtual is on the matrix too, which is gone by the time
    this one is deleted."""
    ledfx.virtuals.set_segments(
        VirtualIdStr("strip"),
        [Segment("strip", 0, 9, False), Segment("matrix", 0, 9, False)],
    )
    ledfx.virtuals.set_segments(VirtualIdStr("matrix"), [Segment("strip", 0, 9, False)])
    ledfx.virtuals.set_effect(VirtualIdStr("strip"), "single_color", cfg({}))
    ledfx.virtuals.remove(VirtualIdStr("strip"))
    assert device_ids(ledfx) == []
    assert entry_ids(ledfx) == ["empty"]


def test_a_removed_virtual_leaves_its_venue(ledfx: MagicMock) -> None:
    """v1 and v2 deletes both go through VirtualManager.remove."""
    ledfx.venues = VenueManager(ledfx)
    venue_id, _ = ledfx.venues.create("Stage")
    ledfx.venues.add_virtual(venue_id, VirtualIdStr("mirror"))

    ledfx.virtuals.remove(VirtualIdStr("mirror"))

    assert ledfx.config.venues[venue_id].virtual_ids == []


def test_a_removed_device_takes_its_virtuals_out_of_their_venue(
    ledfx: MagicMock,
) -> None:
    ledfx.venues = VenueManager(ledfx)
    venue_id, _ = ledfx.venues.create("Stage")
    ledfx.venues.add_virtual(venue_id, VirtualIdStr("dj bird"))
    ledfx.venues.add_virtual(venue_id, VirtualIdStr("span"))

    ledfx.virtuals.remove_device(DeviceIdStr("strip"))

    assert ledfx.config.venues[venue_id].virtual_ids == ["span"]
