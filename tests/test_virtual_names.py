"""Virtual names are unique, ignoring case and surrounding spaces, on create
and on rename; a stored config that already holds duplicates loads as it
is (finding 18 of the ids plan: renames never checked names)."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import DeviceId, VirtualId
from ledfx.configuration.models import VirtualConfig, replace_model
from ledfx.devices import SubVirtual
from ledfx.errors import Conflict, Invalid
from ledfx.virtuals import VirtualChanges
from tests.test_utilities.sentences import refused_with
from tests.test_utilities.virtuals_core import add_virtual, entry_ids, running_core

MIRROR = VirtualId("mirror")


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


@pytest.mark.parametrize("name", ["Mirror", "mirror", "  MIRROR "])
def test_a_new_virtual_may_not_take_a_name_in_use(ledfx: MagicMock, name: str) -> None:
    before = entry_ids(ledfx)
    with pytest.raises(Conflict) as clash:
        ledfx.virtuals.add(VirtualConfig(name=name))
    assert clash.value.message is not None
    assert clash.value.message.key == "light_name_taken"
    assert clash.value.message.values == {"name": "Mirror"}
    assert clash.value.loc == ("body", "config", "name")
    assert entry_ids(ledfx) == before
    ledfx.config_store.request_save.assert_not_called()


def test_a_virtual_needs_a_name(ledfx: MagicMock) -> None:
    before = entry_ids(ledfx)
    with refused_with(Invalid, "light_name_missing"):
        ledfx.virtuals.add(VirtualConfig(name=" "))
    mirror = ledfx.virtuals.get_or_raise(MIRROR)
    with refused_with(Invalid, "light_name_missing"):
        ledfx.virtuals.set_config(MIRROR, replace_model(mirror.config, name=""))
    assert (entry_ids(ledfx), mirror.name) == (before, "Mirror")
    ledfx.config_store.request_save.assert_not_called()


def test_a_stored_virtual_without_a_name_stays_editable(ledfx: MagicMock) -> None:
    nameless = add_virtual(ledfx, "default", "", [["strip", 0, 9, False]])
    dimmer = replace_model(nameless.config, max_brightness=0.5)
    ledfx.virtuals.set_config(VirtualId("default"), dimmer)
    assert nameless.config.max_brightness == 0.5
    ledfx.virtuals.set_config(
        VirtualId("default"), replace_model(nameless.config, name="Shelf")
    )
    assert nameless.name == "Shelf"


def test_a_stored_virtual_without_a_name_may_not_get_another_blank_name(
    ledfx: MagicMock,
) -> None:
    nameless = add_virtual(ledfx, "default", "", [["strip", 0, 9, False]])
    with refused_with(Invalid, "light_name_missing"):
        ledfx.virtuals.set_config(
            VirtualId("default"), replace_model(nameless.config, name="  ")
        )
    assert nameless.name == ""


def test_a_rename_may_not_take_another_virtuals_name(ledfx: MagicMock) -> None:
    mirror = ledfx.virtuals.get_or_raise(MIRROR)
    renamed = replace_model(mirror.config, name="EMPTY")
    with refused_with(Conflict, "light_name_taken"):
        ledfx.virtuals.set_config(MIRROR, renamed)
    with refused_with(Conflict, "light_name_taken"):
        ledfx.virtuals.patch(MIRROR, VirtualChanges(config=renamed))
    assert mirror.name == "Mirror"
    ledfx.config_store.request_save.assert_not_called()


def test_a_virtual_may_keep_its_name_or_change_its_case(ledfx: MagicMock) -> None:
    mirror = ledfx.virtuals.get_or_raise(MIRROR)
    ledfx.virtuals.set_config(MIRROR, replace_model(mirror.config, name="Mirror"))
    ledfx.virtuals.set_config(MIRROR, replace_model(mirror.config, name="MIRROR"))
    assert ledfx.virtuals.get_or_raise(MIRROR).name == "MIRROR"


def test_stored_duplicate_names_load_and_stay_editable(ledfx: MagicMock) -> None:
    """Uniqueness is checked on create and rename only: a config saved
    before it holds duplicates, which load unchanged, unquarantined, and can
    still be edited without a rename."""
    first = add_virtual(ledfx, "kitchen", "Kitchen", [["strip", 0, 9, False]])
    second = add_virtual(ledfx, "kitchen-1", " kitchen", [["strip", 10, 19, False]])
    ledfx.config_store.quarantine.assert_not_called()
    assert (first.name, second.name) == ("Kitchen", " kitchen")

    brighter = replace_model(second.config, max_brightness=0.5)
    ledfx.virtuals.set_config(VirtualId("kitchen-1"), brighter)

    assert second.config.max_brightness == 0.5
    assert second.name == " kitchen"

    ledfx.virtuals.set_config(
        VirtualId("kitchen-1"), replace_model(second.config, name="KITCHEN")
    )
    assert second.name == "KITCHEN"


def test_a_part_takes_the_first_free_name(ledfx: MagicMock) -> None:
    """A part's virtual is named by LedFx, so a clash numbers it instead of
    refusing it: a device added again finds its old parts' names taken by
    the virtuals that outlived it."""
    add_virtual(ledfx, "strip-front", "strip-Front", [["strip", 0, 9, False]])

    ledfx.virtuals.add_sub_virtuals(
        DeviceId("strip"), [SubVirtual("front", "Front", None, [(0, 9)], rows=1)]
    )

    part = ledfx.virtuals.part_virtual(DeviceId("strip"), "front")
    assert part is not None
    assert part.name == "strip-Front (2)"
