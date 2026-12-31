"""The palette: the built-in and the user's own colors and gradients."""

from collections.abc import Iterator, Mapping
from unittest.mock import MagicMock

import pytest

from ledfx.color import (
    LEDFX_COLOR_IDS,
    LEDFX_COLORS,
    LEDFX_GRADIENT_IDS,
    LEDFX_GRADIENTS,
    build_gradient_config,
)
from ledfx.configuration.models import Preset
from ledfx.errors import Conflict, Invalid, NotFound
from ledfx.events import ColorsUpdatedEvent, Resource, ResourceChangedEvent
from ledfx.ids import IdKind, is_id
from ledfx.messages import BadValue
from ledfx.palette import Colors, Gradients, Palette, PaletteEntry
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.palette import (
    color_id,
    gradient_id,
    saved_colors,
    saved_gradients,
    values_by_name,
)
from tests.test_utilities.sentences import refused_with
from tests.test_utilities.virtuals_core import running_core

DAWN = "linear-gradient(90deg, #ff0000 0%, #ffff00 100%)"
DUSK = "linear-gradient(90deg, #0000ff 0%, #800080 100%)"
MINE = color_id(0)


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


@pytest.fixture
def palette(ledfx: MagicMock) -> Palette:
    return ledfx.palette


def with_colors(ledfx: MagicMock, values: Mapping[str, str]) -> Colors:
    ledfx.config.user_colors.update(saved_colors(values))
    return ledfx.palette.colors


def with_gradients(ledfx: MagicMock, values: Mapping[str, str]) -> Gradients:
    ledfx.config.user_gradients.update(saved_gradients(values))
    return ledfx.palette.gradients


# ---- the built-in ones ----


def test_every_built_in_has_an_id_of_its_own() -> None:
    for kind, values, ids in (
        (IdKind.COLOR, LEDFX_COLORS, LEDFX_COLOR_IDS),
        (IdKind.GRADIENT, LEDFX_GRADIENTS, LEDFX_GRADIENT_IDS),
    ):
        assert ids.keys() == values.keys()
        assert len(set(ids.values())) == len(ids)
        assert all(is_id(kind, entry_id) for entry_id in ids.values())


def test_the_ids_of_the_built_ins_never_change() -> None:
    """Configs refer to them. A new one gets the next free number."""
    assert LEDFX_COLOR_IDS["red"] == "col_0000000001"
    assert LEDFX_COLOR_IDS["violetred"] == "col_0000000037"
    assert LEDFX_GRADIENT_IDS["Rainbow"] == "grd_0000000001"
    assert LEDFX_GRADIENT_IDS["Winamp"] == "grd_0000000013"


# ---- by id ----


def test_the_entries_are_the_built_ins_and_then_the_users(ledfx: MagicMock) -> None:
    entries = with_colors(ledfx, {"mine": "#010203"}).entries()
    assert entries[0] == PaletteEntry("col_0000000001", "red", "#ff0000", True)
    assert entries[-1] == PaletteEntry(MINE, "mine", "#010203", False)


def test_a_new_entry_gets_an_id(ledfx: MagicMock, palette: Palette) -> None:
    color = palette.colors.create("Teal", "teal")
    assert is_id(IdKind.COLOR, color.id)
    assert color == PaletteEntry(color.id, "Teal", "#008080", False)
    assert palette.colors.get_or_raise(color.id) == color
    assert values_by_name(ledfx.config.user_colors) == {"Teal": "#008080"}


@pytest.mark.parametrize("name", ["mine", " MINE ", "Red"])
def test_a_new_entry_needs_a_free_name(ledfx: MagicMock, name: str) -> None:
    colors = with_colors(ledfx, {"mine": "#010203"})
    with refused_with(Conflict, "color_name_taken"):
        colors.create(name, "#ffffff")


def test_a_name_may_not_be_blank(palette: Palette) -> None:
    with pytest.raises(Invalid):
        palette.colors.create(" ", "#ffffff")


def test_a_value_that_does_not_parse_is_refused(palette: Palette) -> None:
    with pytest.raises(Invalid):
        palette.colors.create("bad", "not a color")
    with pytest.raises(Invalid):
        palette.gradients.create("bad", "not a gradient")
    # An entry never refers to another one.
    with pytest.raises(Invalid):
        palette.colors.create("bad", LEDFX_COLOR_IDS["red"])


def test_a_changed_entry_keeps_its_id(ledfx: MagicMock) -> None:
    colors = with_colors(ledfx, {"mine": "#010203"})
    assert colors.update(MINE, name="Ours") == PaletteEntry(
        MINE, "Ours", "#010203", False
    )
    assert colors.update(MINE, value="white").value == "#ffffff"
    assert colors.get_or_raise(MINE).name == "Ours"


def test_two_entries_an_old_config_gave_one_name_can_be_changed(
    ledfx: MagicMock,
) -> None:
    colors = with_colors(ledfx, {"mine": "#010203", "MINE": "#040506"})
    assert colors.update(color_id(1), value="#ffffff").name == "MINE"
    assert colors.update(color_id(1), name="MINE").name == "MINE"
    with pytest.raises(Conflict):
        colors.update(color_id(1), name="Red")


def test_a_built_in_can_be_neither_changed_nor_deleted(palette: Palette) -> None:
    red = LEDFX_COLOR_IDS["red"]
    with refused_with(Conflict, "builtin_color_not_changeable"):
        palette.colors.update(red, value="#000000")
    with refused_with(Conflict, "builtin_color_not_deletable"):
        palette.colors.delete(red)


def test_an_unknown_id_is_not_found(palette: Palette) -> None:
    with pytest.raises(NotFound):
        palette.colors.get_or_raise(MINE)
    with pytest.raises(NotFound):
        palette.colors.update(MINE, name="x")
    with pytest.raises(NotFound):
        palette.colors.delete(MINE)


def test_every_change_is_saved_and_announced_once(
    ledfx: MagicMock, palette: Palette
) -> None:
    ledfx.config_store.request_save.reset_mock()

    def announced() -> list[ResourceChangedEvent]:
        fired = [call.args[0] for call in ledfx.events.fire_event.call_args_list]
        ledfx.events.fire_event.reset_mock()
        assert sum(isinstance(event, ColorsUpdatedEvent) for event in fired) == 1
        assert ledfx.config_store.request_save.call_count == 1
        ledfx.config_store.request_save.reset_mock()
        return [event for event in fired if isinstance(event, ResourceChangedEvent)]

    ledfx.events.fire_event.reset_mock()
    dawn = palette.gradients.create("Dawn", DAWN).id
    palette_changes = [
        (event.resource, event.id, event.change) for event in announced()
    ]
    assert palette_changes == [(Resource.GRADIENT, dawn, "changed")]
    palette.gradients.delete(dawn)
    palette_changes = [
        (event.resource, event.id, event.change) for event in announced()
    ]
    assert palette_changes == [(Resource.GRADIENT, dawn, "removed")]


# ---- in use ----


def test_an_entry_that_is_used_stays(ledfx: MagicMock) -> None:
    colors = with_colors(ledfx, {"mine": "#010203"})
    settings: dict[str, object] = {"color": MINE}
    ledfx.scenes.using.return_value = {"evening": "Evening"}
    ledfx.config.user_presets["single_color"] = {
        "p": Preset(name="Calm", config=settings)
    }
    with pytest.raises(Conflict) as refused:
        colors.delete(MINE)
    message = refused.value.message
    assert message and message.values == {"name": "mine", "users": '"Evening", "Calm"'}
    assert colors.get(MINE) is not None


# ---- by name, for v1 ----


def test_a_name_is_taken_as_it_is(ledfx: MagicMock, palette: Palette) -> None:
    for name in ("mine", "MINE", " mine ", ""):
        palette.colors.save_by_name(name, "#010203")
    assert list(palette.colors.own) == ["mine", "MINE", " mine ", ""]


def test_a_start_puts_the_users_own_in_the_order_of_their_names() -> None:
    """config.json has them in the order of their ids."""
    saved = saved_colors({"Zeta": "#000001", "alpha": "#000002", "Dawn": "#000003"})
    colors = Palette(fake_ledfx({"user_colors": saved})).colors
    assert list(colors.own) == ["Dawn", "Zeta", "alpha"]
    colors.save_by_name("Best", "#000004")
    own = [entry.name for entry in colors.entries() if not entry.builtin]
    assert own == ["Dawn", "Zeta", "alpha", "Best"]


def test_saving_under_a_name_that_is_there_replaces_its_value(
    ledfx: MagicMock,
) -> None:
    colors = with_colors(ledfx, {"mine": "#010203"})
    colors.save_by_name("mine", "#ffffff")
    assert colors.get_or_raise(MINE).value == "#ffffff"
    assert colors.own == {"mine": "#ffffff"}


def test_deleting_by_name(ledfx: MagicMock) -> None:
    colors = with_colors(ledfx, {"mine": "#010203", "keep": "#040506"})
    colors.delete_by_name("mine")
    assert colors.own == {"keep": "#040506"}
    assert "mine" not in colors
    with pytest.raises(NotFound):
        colors.delete_by_name("mine")


def test_a_built_ins_name_is_the_built_in(ledfx: MagicMock) -> None:
    # Only an old config can have the user's own entry under a built-in's name.
    colors = with_colors(ledfx, {"red": "#010101"})
    gradients = with_gradients(ledfx, {"Rainbow": DAWN})
    with refused_with(Conflict, "color_name_is_builtin"):
        colors.save_by_name("red", "#010101")
    with refused_with(Conflict, "builtin_gradient_not_deletable"):
        gradients.delete_by_name("Rainbow")
    assert not colors.is_users_own("red")
    assert colors.own == {"red": "#010101"}
    assert gradients.values_by_name() == {**LEDFX_GRADIENTS, "Rainbow": DAWN}


def test_a_gradient_saved_as_a_built_ins_name_is_drawn_as_that_one(
    ledfx: MagicMock,
) -> None:
    gradients = with_gradients(ledfx, {"party": "Dancefloor"})
    assert gradients.own == {"party": "Dancefloor"}
    assert gradients.get_or_raise(gradient_id(0)).value == LEDFX_GRADIENTS["Dancefloor"]


# ---- the rest ----


def test_a_color_cycler_takes_the_users_own_colors_if_there_are_any(
    palette: Palette,
) -> None:
    assert palette.colors_to_cycle_through() == list(LEDFX_COLORS.values())
    palette.colors.create("mine", "#010203")
    assert palette.colors_to_cycle_through() == ["#010203"]


def test_the_sampled_colors_are_those_of_the_gradient_that_is_applied() -> None:
    """An old config can hold the user's own gradient under a built-in's name."""
    config: dict[str, object] = {"user_gradients": saved_gradients({"Rainbow": DAWN})}
    gradients = Palette(fake_ledfx(config)).gradients
    changes = build_gradient_config(" Rainbow ", gradients.values_by_name())
    assert changes["gradient"] == DAWN
    assert changes["color_high"] == "#ffff00"


def test_a_gradient_that_is_neither_saved_nor_css_is_refused() -> None:
    with refused_with(BadValue, "gradient_not_valid"):
        build_gradient_config("ghost", LEDFX_GRADIENTS)
