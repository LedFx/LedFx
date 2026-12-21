"""The palette: the built-in and the user's own colours and gradients."""

import pytest

from ledfx.color import LEDFX_COLORS, LEDFX_GRADIENTS, build_gradient_config
from ledfx.errors import Conflict, Invalid, NotFound
from ledfx.events import ColorsUpdatedEvent
from ledfx.palette import Palette, PaletteEntries
from tests.test_utilities.fake_ledfx import fake_ledfx

DAWN = "linear-gradient(90deg, #ff0000 0%, #ffff00 100%)"


def test_a_saved_colour_is_stored_as_hex() -> None:
    ledfx = fake_ledfx()
    Palette(ledfx).colors.save("mine", "teal")
    assert ledfx.config.user_colors == {"mine": "#008080"}


def test_a_saved_gradient_is_stored_as_it_is() -> None:
    ledfx = fake_ledfx()
    Palette(ledfx).gradients.save("Dawn", DAWN)
    assert ledfx.config.user_gradients == {"Dawn": DAWN}


def test_a_value_that_does_not_parse_is_refused() -> None:
    ledfx = fake_ledfx()
    palette = Palette(ledfx)
    with pytest.raises(Invalid):
        palette.colors.save("bad", "not a colour")
    with pytest.raises(Invalid):
        palette.gradients.save("bad", "not a gradient")
    assert ledfx.config.user_colors == {}
    assert ledfx.config.user_gradients == {}


def test_saving_under_a_name_that_is_there_replaces_its_value() -> None:
    ledfx = fake_ledfx({"user_colors": {"mine": "#010203"}})
    Palette(ledfx).colors.save("mine", "#ffffff")
    assert ledfx.config.user_colors == {"mine": "#ffffff"}


def test_a_deleted_entry_is_gone() -> None:
    ledfx = fake_ledfx({"user_colors": {"mine": "#010203", "keep": "#040506"}})
    palette = Palette(ledfx)
    palette.colors.delete("mine")
    assert ledfx.config.user_colors == {"keep": "#040506"}
    assert "mine" not in palette.colors


def test_deleting_an_unknown_name_is_not_found() -> None:
    with pytest.raises(NotFound, match="color 'ghost' not found"):
        Palette(fake_ledfx()).colors.delete("ghost")


@pytest.mark.parametrize(
    ("section", "name", "value"),
    [("colors", "red", "#010101"), ("gradients", "Rainbow", DAWN)],
)
def test_a_built_in_can_be_neither_replaced_nor_deleted(
    section: str, name: str, value: str
) -> None:
    # Only an old config can have the user's own entry under a built-in's name.
    ledfx = fake_ledfx({f"user_{section}": {name: value}})
    palette = Palette(ledfx)
    entries = {"colors": palette.colors, "gradients": palette.gradients}[section]
    with pytest.raises(Conflict, match="Cannot overwrite built-in"):
        entries.save(name, value)
    with pytest.raises(Conflict, match="Cannot delete built-in"):
        entries.delete(name)
    assert not entries.is_users_own(name)
    assert entries.own == {name: value}


def test_every_change_is_saved_and_announced_once() -> None:
    ledfx = fake_ledfx()
    gradients = Palette(ledfx).gradients

    def changes() -> tuple[int, int]:
        fired = [call.args[0] for call in ledfx.events.fire_event.call_args_list]
        return (
            ledfx.config_store.request_save.call_count,
            sum(isinstance(event, ColorsUpdatedEvent) for event in fired),
        )

    gradients.save("Dawn", DAWN)
    assert changes() == (1, 1)
    gradients.delete("Dawn")
    assert changes() == (2, 2)
    with pytest.raises(NotFound):
        gradients.delete("Dawn")
    assert changes() == (2, 2)


def test_values_by_name_has_both_the_built_ins_and_the_users_own() -> None:
    gradients: PaletteEntries = Palette(
        fake_ledfx({"user_gradients": {"Dawn": DAWN}})
    ).gradients
    assert gradients.values_by_name() == {**LEDFX_GRADIENTS, "Dawn": DAWN}


def test_a_colour_cycler_takes_the_users_own_colours_if_there_are_any() -> None:
    ledfx = fake_ledfx()
    palette = Palette(ledfx)
    assert palette.colors_to_cycle_through() == list(LEDFX_COLORS.values())
    palette.colors.save("mine", "#010203")
    assert palette.colors_to_cycle_through() == ["#010203"]


def test_the_sampled_colours_are_those_of_the_gradient_that_is_applied() -> None:
    """An old config can hold the user's own gradient under a built-in's name."""
    gradients = Palette(fake_ledfx({"user_gradients": {"Rainbow": DAWN}})).gradients
    changes = build_gradient_config(" Rainbow ", gradients.values_by_name())
    assert changes["gradient"] == DAWN
    assert changes["color_high"] == "#ffff00"


def test_a_gradient_that_is_neither_saved_nor_css_is_refused() -> None:
    with pytest.raises(ValueError, match="Invalid gradient: ghost"):
        build_gradient_config("ghost", LEDFX_GRADIENTS)
