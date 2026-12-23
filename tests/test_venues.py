"""Tests for the Venues system: CRUD, exclusive virtual membership, and
color/gradient override activation."""

import json
import threading
from collections.abc import Callable
from functools import partial
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest
from aiohttp import web
from pydantic import ValidationError

from ledfx.api.venues import VenuesEndpoint
from ledfx.configuration.fields import VirtualIdStr
from ledfx.configuration.models import (
    VENUE_GRID_MAX,
    Venue,
    VenueColorPads,
    VenuePad,
    VirtualConfig,
    replace_model,
)
from ledfx.core import LedFxCore
from ledfx.errors import InUse, Invalid, NotFound, SafeMode
from ledfx.events import Resource, ResourceChangedEvent
from ledfx.ids import IdKind, id_from_number, ids_from, is_id
from ledfx.venues import VenueManager, rainbow_pads
from ledfx.virtuals import Virtual, VirtualManager
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.listed_ids import ListedIdSource
from tests.test_utilities.virtuals_core import (
    add_venue,
    enter_safe_mode,
    running_core,
)


def _make_ledfx() -> MagicMock:
    """A fake core with an in-memory config and a virtuals registry mock."""
    ledfx = fake_ledfx()
    virtuals_by_id: dict[str, MagicMock] = {}
    ledfx._virtuals_by_id = virtuals_by_id
    ledfx.virtuals.get.side_effect = virtuals_by_id.get
    ledfx.virtuals._virtuals = virtuals_by_id
    ledfx.virtuals.ensure_known.side_effect = partial(
        VirtualManager.ensure_known, ledfx.virtuals
    )
    return ledfx


def _add_virtual(ledfx: MagicMock, virtual_id: str) -> MagicMock:
    v = MagicMock()
    ledfx._virtuals_by_id[virtual_id] = v
    return v


@pytest.fixture
def ledfx() -> MagicMock:
    return _make_ledfx()


@pytest.fixture
def mgr(ledfx: MagicMock) -> VenueManager:
    return VenueManager(ledfx)


def test_rainbow_pads_length_and_shape() -> None:
    pads = rainbow_pads(2, 3).pads
    assert len(pads) == 6
    for pad in pads:
        assert pad.color is not None
        assert pad.color.startswith("#")
        assert len(pad.color) == 7


def test_create_venue_defaults(mgr: VenueManager) -> None:
    _, venue = mgr.create(name="Living Room")
    assert venue.name == "Living Room"
    assert venue.virtual_ids == []
    assert venue.color_pads.rows == 4
    assert venue.color_pads.cols == 4
    assert len(venue.color_pads.pads) == 16


def test_a_venue_gets_an_id_that_its_name_says_nothing_about(
    mgr: VenueManager,
) -> None:
    v1_id, _ = mgr.create(name="Patio")
    v2_id, _ = mgr.create(name="Patio")
    assert v1_id != v2_id
    assert is_id(IdKind.VENUE, v1_id) and is_id(IdKind.VENUE, v2_id)


def test_two_venues_never_get_one_id(mgr: VenueManager) -> None:
    with ids_from(ListedIdSource(iter([1, 1, 2]))):
        first_id, _ = mgr.create(name="Patio")
        second_id, _ = mgr.create(name="Deck")
    assert first_id == id_from_number(IdKind.VENUE, 1)
    assert second_id == id_from_number(IdKind.VENUE, 2)
    assert [venue.name for venue in mgr.list_venues().values()] == ["Patio", "Deck"]


def test_list_and_get_venue(mgr: VenueManager) -> None:
    venue_id, _ = mgr.create(name="Deck", rows=2, cols=2)

    listed = mgr.list_venues()
    assert venue_id in listed

    assert mgr.get_or_raise(venue_id).name == "Deck"
    with pytest.raises(NotFound):
        mgr.get_or_raise("does-not-exist")


def test_update_venue_name_and_grid(mgr: VenueManager) -> None:
    venue_id, _ = mgr.create(name="Garage", rows=2, cols=2)

    updated = mgr.update(venue_id, name="Garage 2")
    assert updated.name == "Garage 2"

    resized = mgr.update(venue_id, color_pads=rainbow_pads(3, 3))
    assert resized.color_pads == rainbow_pads(3, 3)
    assert resized.name == "Garage 2"


def test_update_missing_venue_raises(mgr: VenueManager) -> None:
    with pytest.raises(NotFound):
        mgr.update("nope", name="x")


def test_add_virtual_success(mgr: VenueManager, ledfx: MagicMock) -> None:
    venue_id, _ = mgr.create(name="Studio")
    _add_virtual(ledfx, "v1")

    updated = mgr.add_virtual(venue_id, VirtualIdStr("v1"))
    assert "v1" in updated.virtual_ids


def test_add_virtual_missing_virtual_raises(mgr: VenueManager) -> None:
    venue_id, _ = mgr.create(name="Studio2")
    with pytest.raises(NotFound):
        mgr.add_virtual(venue_id, VirtualIdStr("ghost"))


def test_add_virtual_exclusive_membership(mgr: VenueManager, ledfx: MagicMock) -> None:
    venue_a_id, _ = mgr.create(name="A")
    venue_b_id, _ = mgr.create(name="B")
    _add_virtual(ledfx, "v1")

    mgr.add_virtual(venue_a_id, VirtualIdStr("v1"))
    with pytest.raises(InUse, match='is already in "A"') as caught:
        mgr.add_virtual(venue_b_id, VirtualIdStr("v1"))
    assert (caught.value.kind, caught.value.holder_id) == ("pad_set", venue_a_id)


def test_remove_virtual_clears_override(mgr: VenueManager, ledfx: MagicMock) -> None:
    venue_id, _ = mgr.create(name="C")
    v1 = _add_virtual(ledfx, "v1")
    mgr.add_virtual(venue_id, VirtualIdStr("v1"))

    mgr.remove_virtual(venue_id, VirtualIdStr("v1"))
    v1.clear_color_override.assert_called_once()
    assert "v1" not in mgr._venues[venue_id].virtual_ids


def test_cleanup_virtual_removes_from_owning_venue(
    mgr: VenueManager, ledfx: MagicMock
) -> None:
    venue_id, _ = mgr.create(name="D")
    v1 = _add_virtual(ledfx, "v1")
    mgr.add_virtual(venue_id, VirtualIdStr("v1"))

    mgr.cleanup_virtual(VirtualIdStr("v1"))
    assert "v1" not in mgr._venues[venue_id].virtual_ids
    v1.clear_color_override.assert_called_once()


def test_delete_venue_clears_overrides_and_removes(
    mgr: VenueManager, ledfx: MagicMock
) -> None:
    venue_id, _ = mgr.create(name="E")
    v1 = _add_virtual(ledfx, "v1")
    mgr.add_virtual(venue_id, VirtualIdStr("v1"))

    mgr.delete(venue_id)
    v1.clear_color_override.assert_called_once()
    assert mgr.list_venues() == {}
    with pytest.raises(NotFound):
        mgr.delete(venue_id)


def test_activate_override_solid_color(mgr: VenueManager, ledfx: MagicMock) -> None:
    venue_id, _ = mgr.create(name="F", rows=1, cols=1)
    v1 = _add_virtual(ledfx, "v1")
    mgr.add_virtual(venue_id, VirtualIdStr("v1"))

    pad_color = mgr._venues[venue_id].color_pads.pads[0].color
    mgr.activate_override(venue_id, 0)
    v1.set_color_override.assert_called_once_with(pad_color)


def test_activate_override_gradient_pad(mgr: VenueManager, ledfx: MagicMock) -> None:
    venue_id, _ = mgr.create(name="G", rows=1, cols=1)
    v1 = _add_virtual(ledfx, "v1")
    mgr.add_virtual(venue_id, VirtualIdStr("v1"))

    gradient = "linear-gradient(90deg, #ff0000 0%, #0000ff 100%)"
    mgr._venues[venue_id].color_pads.pads[0] = VenuePad(gradient=gradient)

    mgr.activate_override(venue_id, 0)
    v1.set_color_override.assert_called_once_with(gradient)


def test_activate_override_invalid_pad_index_raises(
    mgr: VenueManager, ledfx: MagicMock
) -> None:
    venue_id, _ = mgr.create(name="H", rows=1, cols=1)
    _add_virtual(ledfx, "v1")
    mgr.add_virtual(venue_id, VirtualIdStr("v1"))

    with pytest.raises(
        Invalid, match=r"^Pad index 99 out of range \(0-0\)$"
    ) as refused:
        mgr.activate_override(venue_id, 99)
    assert refused.value.detail == (
        '"H" has no pad with this number. Number of its pads: 1'
    )
    assert mgr.active_pad(venue_id) is None


def test_a_virtual_added_while_a_pad_is_on_gets_its_color(
    mgr: VenueManager, ledfx: MagicMock
) -> None:
    venue_id, _ = mgr.create(name="Stage", rows=1, cols=1)
    late, later, last = (_add_virtual(ledfx, v) for v in ("late", "later", "last"))
    mgr.activate_override(venue_id, 0)
    mgr.add_virtual(venue_id, VirtualIdStr("late"))
    late.set_color_override.assert_called_once_with("#ff0000")

    # A changed pad counts from the next press: until then a virtual gets the
    # colour that the others have.
    blue = VenueColorPads(rows=1, cols=1, pads=[VenuePad(color="#0000ff")])
    mgr.update(venue_id, color_pads=blue)
    mgr.add_virtual(venue_id, VirtualIdStr("later"))
    later.set_color_override.assert_called_once_with("#ff0000")

    mgr.clear_override(venue_id)
    mgr.add_virtual(venue_id, VirtualIdStr("last"))
    last.set_color_override.assert_not_called()


def test_a_new_venue_does_not_have_the_color_of_a_deleted_one(
    mgr: VenueManager, ledfx: MagicMock
) -> None:
    light = _add_virtual(ledfx, "light")
    deleted_id, _ = mgr.create(name="Stage")
    mgr.activate_override(deleted_id, 0)
    mgr.delete(deleted_id)
    venue_id, _ = mgr.create(name="Stage")
    mgr.add_virtual(venue_id, VirtualIdStr("light"))
    light.set_color_override.assert_not_called()


def test_clear_override_calls_clear_on_all_virtuals(
    mgr: VenueManager, ledfx: MagicMock
) -> None:
    venue_id, _ = mgr.create(name="I")
    v1 = _add_virtual(ledfx, "v1")
    v2 = _add_virtual(ledfx, "v2")
    mgr.add_virtual(venue_id, VirtualIdStr("v1"))
    mgr.add_virtual(venue_id, VirtualIdStr("v2"))

    mgr.clear_override(venue_id)
    v1.clear_color_override.assert_called_once()
    v2.clear_color_override.assert_called_once()


def test_clear_override_missing_venue_raises(mgr: VenueManager) -> None:
    with pytest.raises(NotFound):
        mgr.clear_override("nope")


# Review-feedback regressions


async def _post_venue(ledfx: MagicMock, body: dict[str, object]):
    request = MagicMock(spec=web.Request, method="POST", path="/api/venues")
    request.headers = dict[str, str]()
    request.has_body = True
    request.content_type = "application/json"
    request.json = AsyncMock(return_value=body)
    request.match_info = dict[str, str]()
    response = await VenuesEndpoint(ledfx).handler(request)
    return response.status, json.loads(response.text or "")


@pytest.mark.parametrize(
    "grid", [{"rows": "abc"}, {"cols": None}, {"rows": 0}, {"cols": VENUE_GRID_MAX + 1}]
)
async def test_create_venue_bad_grid_is_a_validation_error(
    ledfx: MagicMock, grid: dict[str, object]
) -> None:
    ledfx.venues = VenueManager(ledfx)
    status, body = await _post_venue(ledfx, {"name": "Bad", **grid})
    assert status == 400
    assert body["errors"]
    assert ledfx.config.venues == {}


@pytest.mark.parametrize("axis", ["rows", "cols"])
def test_oversized_grid_is_rejected_before_building_pads(
    mgr: VenueManager, axis: str
) -> None:
    huge = {"rows": 4, "cols": 4, axis: 100_000}
    with (
        patch("ledfx.venues.VenuePad") as pad,
        pytest.raises(ValidationError),
    ):
        mgr.create(name="Huge", rows=huge["rows"], cols=huge["cols"])
    pad.assert_not_called()
    assert mgr.list_venues() == {}
    assert mgr.create(name="Max", rows=VENUE_GRID_MAX, cols=VENUE_GRID_MAX)


def test_core_creates_the_venue_manager(tmp_path: Path) -> None:
    # Deleting a virtual before any venue request must still clean venues.
    with patch("ledfx.core.HttpServer"):  # other tests register stub endpoints
        core = LedFxCore(config_dir=str(tmp_path))
    try:
        assert isinstance(core.venues, VenueManager)
    finally:
        core.loop.close()


def test_solid_override_matches_the_grouped_frame_size(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    virtual = object.__new__(Virtual)
    virtual._ledfx = fake_ledfx()
    virtual._color_override = None
    virtual._config = VirtualConfig(name="v", grouping=4, preview_only=True)
    virtual.lock = threading.Lock()
    virtual._active_effect = MagicMock(is_active=True, pixels=None)
    virtual._paused = False
    virtual._dmx_wash = None
    virtual._followed_color = None
    virtual._last_render_error = 0.0
    monkeypatch.setattr(virtual, "_fire_update_event", MagicMock())

    def assemble() -> np.ndarray:
        virtual._active = False  # render a single frame
        return np.full((virtual.effective_pixel_count, 3), 255.0)

    monkeypatch.setattr(virtual, "assemble_frame", assemble)
    with (
        patch.object(Virtual, "pixel_count", 10),
        patch.object(Virtual, "refresh_rate", 1000),
        patch.object(Virtual, "id", "v"),
    ):
        virtual.set_color_override("#ff0000")
        virtual._active = True
        virtual.draw_frame()
        frame = virtual.assembled_frame
        assert frame is not None
        np.testing.assert_array_equal(frame, [[255, 0, 0]] * 3)

        # Changing the grouping reactivates the effect; the override follows.
        virtual._config = replace_model(virtual._config, grouping=2)
        for prop in ("group_size", "effective_pixel_count"):
            virtual.__dict__.pop(prop)
        monkeypatch.setattr(virtual, "clear_transition_effect", MagicMock())
        with patch("ledfx.virtuals.Transitions"):
            virtual._reactivate_effect()
        assert virtual._color_override_frame is not None
        assert virtual._color_override_frame.shape == (5, 3)


def test_invalid_override_falls_back_to_white_for_gradient_effects() -> None:
    # GradientEffect takes the override natively; a bad pad string must still
    # become white, as it does for every other effect.
    from ledfx.effects.gradient import GradientEffect

    virtual = object.__new__(Virtual)
    virtual._color_override = "not-a-colour"
    virtual._active_effect = MagicMock(spec=GradientEffect)
    with patch.object(Virtual, "log_name", "v"):
        virtual._apply_color_override_to_effect()
    virtual._active_effect.set_gradient_override.assert_called_once_with("#ffffff")


@pytest.mark.parametrize(
    "pad",
    [
        {"color": "not a colour"},
        {"gradient": "linear-gradient(90deg,)"},
    ],
)
def test_a_pad_that_draws_nothing_is_refused(pad: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        VenuePad.model_validate(pad)


def test_an_empty_gradient_override_falls_back_to_white() -> None:
    # A stored override from before pads were validated must not raise in
    # the render path.
    virtual = object.__new__(Virtual)
    virtual._color_override = "linear-gradient(90deg,)"
    with patch.object(Virtual, "log_name", "v"):
        assert virtual._valid_color_override() == "#ffffff"


VENUE_CHANGES: dict[str, Callable[[VenueManager], object]] = {
    "create": lambda venues: venues.create(name="New"),
    "update": lambda venues: venues.update("stage", name="Renamed"),
    "delete": lambda venues: venues.delete("stage"),
    "add_virtual": lambda venues: venues.add_virtual("stage", VirtualIdStr("outside")),
    "remove_virtual": lambda venues: venues.remove_virtual(
        "stage", VirtualIdStr("member")
    ),
}


@pytest.mark.parametrize("change", VENUE_CHANGES)
def test_safe_mode_refuses_every_venue_change(
    mgr: VenueManager, ledfx: MagicMock, change: str
) -> None:
    """Nothing could be saved, so nothing changes, overrides included."""
    member = _add_virtual(ledfx, "member")
    _add_virtual(ledfx, "outside")
    stage = Venue(name="Stage", virtual_ids=[VirtualIdStr("member")])
    ledfx.config.venues["stage"] = stage
    before = ledfx.config.model_dump()["venues"]
    enter_safe_mode(ledfx)

    with pytest.raises(SafeMode):
        VENUE_CHANGES[change](mgr)

    assert ledfx.config.model_dump()["venues"] == before
    member.clear_color_override.assert_not_called()


@pytest.mark.parametrize("change", VENUE_CHANGES)
def test_every_venue_change_is_saved(
    mgr: VenueManager, ledfx: MagicMock, change: str
) -> None:
    _add_virtual(ledfx, "member")
    _add_virtual(ledfx, "outside")
    add_venue(ledfx, "stage", "Stage", 4, 4)
    mgr.add_virtual("stage", VirtualIdStr("member"))
    ledfx.config_store.request_save.reset_mock()

    VENUE_CHANGES[change](mgr)

    ledfx.config_store.request_save.assert_called_once_with()


async def test_a_venue_post_in_safe_mode_answers_failed(ledfx: MagicMock) -> None:
    ledfx.venues = VenueManager(ledfx)
    enter_safe_mode(ledfx)
    status, body = await _post_venue(ledfx, {"name": "New"})
    assert (status, body["status"]) == (200, "failed")
    assert "safe mode" in body["payload"]["reason"]


def test_an_update_needs_a_pad_for_every_cell(mgr: VenueManager) -> None:
    venue_id, venue = mgr.create(name="Stage", rows=2, cols=2)
    too_few = venue.color_pads.model_copy(update={"rows": 3})
    with pytest.raises(Invalid, match="3 x 2 cells need 6 pads, not 4") as caught:
        mgr.update(venue_id, name="Hall", color_pads=too_few)
    assert caught.value.loc == ("body", "grid", "pads")
    assert mgr.get_or_raise(venue_id) == venue


def test_replacing_the_virtuals_is_all_or_nothing(
    mgr: VenueManager, ledfx: MagicMock
) -> None:
    left, right, free = (VirtualIdStr(v) for v in ("left", "right", "free"))
    left_light = _add_virtual(ledfx, left)
    _add_virtual(ledfx, right)
    _add_virtual(ledfx, free)
    stage_id, _ = mgr.create(name="Stage")
    bar_id, _ = mgr.create(name="Bar")
    mgr.update(stage_id, virtual_ids=[left])
    mgr.update(bar_id, virtual_ids=[right])

    with pytest.raises(InUse):
        mgr.update(stage_id, virtual_ids=[free, right])
    with pytest.raises(NotFound):
        mgr.update(stage_id, virtual_ids=[free, VirtualIdStr("ghost")])
    assert mgr.get_or_raise(stage_id).virtual_ids == [left]
    left_light.clear_color_override.assert_not_called()

    assert mgr.update(stage_id, virtual_ids=[free, free]).virtual_ids == [free]
    left_light.clear_color_override.assert_called_once()


def _stage_and_bar(mgr: VenueManager, ledfx: MagicMock) -> dict[str, MagicMock]:
    """The venue "stage" with the light "left", and "bar" with "right" and
    "far". Answers the lights, and one that is in no venue, by id."""
    lights = {v: _add_virtual(ledfx, v) for v in ("left", "right", "far", "free")}
    add_venue(ledfx, "stage", "Stage", 1, 2)
    add_venue(ledfx, "bar", "Bar", 1, 2)
    mgr.update("stage", virtual_ids=[VirtualIdStr("left")])
    mgr.update("bar", virtual_ids=[VirtualIdStr("right"), VirtualIdStr("far")])
    return lights


def test_a_move_takes_a_virtual_out_of_its_venue(
    mgr: VenueManager, ledfx: MagicMock
) -> None:
    _stage_and_bar(mgr, ledfx)
    _venue_events(ledfx)
    ledfx.config_store.request_save.reset_mock()

    ids = [VirtualIdStr(v) for v in ("left", "right", "free")]
    assert mgr.update("stage", virtual_ids=ids, move=True).virtual_ids == ids

    assert mgr.get_or_raise("bar").virtual_ids == ["far"]
    assert _venue_events(ledfx) == [("bar", "changed"), ("stage", "changed")]
    ledfx.config_store.request_save.assert_called_once_with()


def test_a_moved_virtual_gets_the_colour_of_its_new_venue(
    mgr: VenueManager, ledfx: MagicMock
) -> None:
    lights = _stage_and_bar(mgr, ledfx)
    mgr.activate_override("bar", 0)
    mgr.update("stage", virtual_ids=[VirtualIdStr("right")], move=True)
    lights["right"].clear_color_override.assert_called_once_with()
    lights["far"].clear_color_override.assert_not_called()
    assert mgr.active_pad("bar") == 0

    # Straight from one colour to the other, with no frame in between.
    mgr.activate_override("stage", 1)
    lights["far"].set_color_override.reset_mock()
    mgr.update("stage", virtual_ids=[VirtualIdStr("far")], move=True)
    lights["far"].clear_color_override.assert_not_called()
    lights["far"].set_color_override.assert_called_once_with("#00feff")


def test_a_refused_move_changes_nothing(mgr: VenueManager, ledfx: MagicMock) -> None:
    lights = _stage_and_bar(mgr, ledfx)
    before = ledfx.config.model_dump()["venues"]
    _venue_events(ledfx)
    ledfx.config_store.request_save.reset_mock()
    right = VirtualIdStr("right")

    with pytest.raises(NotFound):
        mgr.update("stage", virtual_ids=[right, VirtualIdStr("ghost")], move=True)
    with pytest.raises(Invalid):
        too_few = VenueColorPads(rows=1, cols=2)
        mgr.update("stage", virtual_ids=[right], color_pads=too_few, move=True)
    with pytest.raises(NotFound):
        mgr.create("New", virtual_ids=[right, VirtualIdStr("ghost")], move=True)
    with pytest.raises(ValidationError):
        mgr.create("New", rows=VENUE_GRID_MAX + 1, virtual_ids=[right], move=True)
    with pytest.raises(InUse) as caught:
        mgr.create("New", virtual_ids=[VirtualIdStr("free"), right])
    assert (caught.value.kind, caught.value.holder_id) == ("pad_set", "bar")

    assert ledfx.config.model_dump()["venues"] == before
    assert _venue_events(ledfx) == []
    ledfx.config_store.request_save.assert_not_called()
    lights["right"].clear_color_override.assert_not_called()


def test_a_venue_is_made_with_its_virtuals(mgr: VenueManager, ledfx: MagicMock) -> None:
    lights = _stage_and_bar(mgr, ledfx)
    mgr.activate_override("bar", 0)
    _venue_events(ledfx)
    ledfx.config_store.request_save.reset_mock()

    ids = [VirtualIdStr(v) for v in ("free", "right", "free")]
    venue_id, venue = mgr.create("New", virtual_ids=ids, move=True)

    assert venue.virtual_ids == ["free", "right"]
    assert mgr.get_or_raise(venue_id) == venue
    assert mgr.get_or_raise("bar").virtual_ids == ["far"]
    assert _venue_events(ledfx) == [("bar", "changed"), (venue_id, "changed")]
    ledfx.config_store.request_save.assert_called_once_with()
    lights["right"].clear_color_override.assert_called_once_with()
    lights["free"].clear_color_override.assert_not_called()


def _venue_events(ledfx: MagicMock) -> list[tuple[str | None, str]]:
    """The venue changes fired since the last look: (id, change)."""
    fired = [call.args[0] for call in ledfx.events.fire_event.call_args_list]
    ledfx.events.fire_event.reset_mock()
    return [
        (event.id, event.change)
        for event in fired
        if isinstance(event, ResourceChangedEvent)
        and event.resource is Resource.PAD_SET
    ]


def test_every_change_of_a_venue_fires_one_event(
    mgr: VenueManager, ledfx: MagicMock
) -> None:
    light = VirtualIdStr("light")
    _add_virtual(ledfx, light)

    stage_id, _ = mgr.create(name="Stage", rows=1, cols=2)
    changed = [(stage_id, "changed")]
    assert _venue_events(ledfx) == changed
    mgr.update(stage_id, name="Hall")
    assert _venue_events(ledfx) == changed
    mgr.update(stage_id, name="Hall")
    assert _venue_events(ledfx) == []
    mgr.add_virtual(stage_id, light)
    assert _venue_events(ledfx) == changed
    mgr.activate_override(stage_id, 1)
    assert _venue_events(ledfx) == changed
    mgr.activate_override(stage_id, 1)
    assert _venue_events(ledfx) == []
    mgr.clear_override(stage_id)
    assert _venue_events(ledfx) == changed
    mgr.clear_override(stage_id)
    assert _venue_events(ledfx) == []
    mgr.cleanup_virtual(light)
    assert _venue_events(ledfx) == changed
    mgr.delete(stage_id)
    assert _venue_events(ledfx) == [(stage_id, "removed")]


def test_the_active_pad_is_the_one_pressed_last(mgr: VenueManager) -> None:
    stage_id, _ = mgr.create(name="Stage", rows=1, cols=2)
    assert mgr.active_pad(stage_id) is None
    mgr.activate_override(stage_id, 0)
    mgr.activate_override(stage_id, 1)
    assert mgr.active_pad(stage_id) == 1
    # The lights keep the colour, so the pad is still on.
    mgr.update(stage_id, color_pads=rainbow_pads(1, 1))
    assert mgr.active_pad(stage_id) == 1
    mgr.clear_override(stage_id)
    assert mgr.active_pad(stage_id) is None

    mgr.activate_override(stage_id, 0)
    mgr.delete(stage_id)
    assert mgr.active_pad(stage_id) is None


def test_a_virtual_tells_when_its_override_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for core in running_core(monkeypatch):
        bird = core.virtuals.get("dj bird")
        core.events = MagicMock()
        assert bird.color_override is None
        for color in ("#ff0000", "#ff0000", None, None):
            if color is None:
                bird.clear_color_override()
            else:
                bird.set_color_override(color)
            assert bird.color_override == color
        fired = [call.args[0] for call in core.events.fire_event.call_args_list]
        assert [(e.resource, e.id) for e in fired] == [
            (Resource.VIRTUAL, "dj bird")
        ] * 2


def test_set_paused_clears_override_and_persists(
    mgr: VenueManager, ledfx: MagicMock
) -> None:
    venue_id, _ = mgr.create(name="J", rows=1, cols=1)
    v1 = _add_virtual(ledfx, "v1")
    mgr.add_virtual(venue_id, VirtualIdStr("v1"))
    mgr.activate_override(venue_id, 0)

    updated = mgr.set_paused(venue_id, True)
    assert updated.paused is True
    v1.clear_color_override.assert_called_once()
    assert mgr.is_paused(venue_id) is True


def test_set_paused_false_does_not_clear_override(
    mgr: VenueManager, ledfx: MagicMock
) -> None:
    venue_id, _ = mgr.create(name="K", rows=1, cols=1)
    v1 = _add_virtual(ledfx, "v1")
    mgr.add_virtual(venue_id, VirtualIdStr("v1"))
    mgr.activate_override(venue_id, 0)
    v1.clear_color_override.reset_mock()

    updated = mgr.set_paused(venue_id, False)
    assert updated.paused is False
    v1.clear_color_override.assert_not_called()
    assert mgr.is_paused(venue_id) is False


def test_set_paused_missing_venue_raises(mgr: VenueManager) -> None:
    with pytest.raises(NotFound):
        mgr.set_paused("nope", True)


def test_is_paused_defaults_false_for_new_venue_and_missing_venue(
    mgr: VenueManager,
) -> None:
    venue_id, _ = mgr.create(name="L")
    assert mgr.is_paused(venue_id) is False
    assert mgr.is_paused("nope") is False
