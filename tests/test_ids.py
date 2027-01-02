"""Ids of what LedFx stores: their form, and how new ones are made."""

import random

import pytest

from ledfx.ids import (
    ID_BITS,
    IdKind,
    RandomIdSource,
    id_from_number,
    id_pattern,
    ids_from,
    is_id,
    new_id,
)
from tests.test_utilities.listed_ids import ListedIdSource


def test_the_prefixes_never_change() -> None:
    """They are in every stored config."""
    assert {kind.name: kind.value for kind in IdKind} == {
        "VIRTUAL": "vrt",
        "DEVICE": "dev",
        "HUB": "hub",
        "SCENE": "scn",
        "USER_PRESET": "pst",
        "PLAYLIST": "pls",
        "INTEGRATION": "int",
        "VENUE": "ven",
        "COLOR": "col",
        "GRADIENT": "grd",
        "DMX_MAPPING": "dmx",
        "CONTROL_MAPPING": "ctl",
        "QLC_LISTENER": "lst",
        "SAVED_EFFECT": "eff",
        "DRAFT": "drf",
        "FLASH": "fls",
        "SONG_MOMENT": "mom",
    }


@pytest.mark.parametrize(
    ("number", "virtual_id"),
    [
        (0, "vrt_0000000000"),
        (1, "vrt_0000000001"),
        (32, "vrt_0000000010"),
        (2**ID_BITS - 1, "vrt_zzzzzzzzzz"),
    ],
)
def test_a_number_has_one_id(number: int, virtual_id: str) -> None:
    assert id_from_number(IdKind.VIRTUAL, number) == virtual_id


@pytest.mark.parametrize("number", [-1, 2**ID_BITS])
def test_a_number_that_does_not_fit_is_refused(number: int) -> None:
    with pytest.raises(ValueError):
        id_from_number(IdKind.VIRTUAL, number)


@pytest.mark.parametrize("kind", list(IdKind))
def test_a_new_id_has_its_kinds_form_and_no_others(kind: IdKind) -> None:
    made = new_id(kind, taken=())
    assert [other for other in IdKind if is_id(other, made)] == [kind]


@pytest.mark.parametrize(
    "text",
    [
        "",
        "kitchen",
        "vrt-0000000000",
        "vrt_000000000",
        "vrt_00000000000",
        "vrt_000000000O",
        "vrt_000000000u",
        "VRT_0000000000",
        "dev_0000000000",
        "vrt_0000000000\n",
        " vrt_0000000000",
    ],
)
def test_what_is_not_the_id_of_a_virtual(text: str) -> None:
    assert not is_id(IdKind.VIRTUAL, text)


def test_a_taken_id_is_drawn_again() -> None:
    with ids_from(ListedIdSource([7, 7, 8])):
        first = new_id(IdKind.SCENE, taken=())
        second = new_id(IdKind.SCENE, taken={first})
    assert (first, second) == ("scn_0000000007", "scn_0000000008")


def test_every_bit_of_a_random_number_can_be_set_or_not() -> None:
    """Not a constant, and not random in only some of its bits."""
    numbers = [RandomIdSource().next_number() for _ in range(200)]
    ever_set = 0
    always_set = 2**ID_BITS - 1
    for number in numbers:
        ever_set |= number
        always_set &= number
    assert (ever_set, always_set) == (2**ID_BITS - 1, 0)


def test_the_source_is_put_back_after_an_error() -> None:
    with pytest.raises(StopIteration), ids_from(ListedIdSource([])):
        new_id(IdKind.SCENE, taken=())
    assert is_id(IdKind.SCENE, new_id(IdKind.SCENE, taken=()))


def test_no_id_can_come_from_a_name() -> None:
    """Ids made from names, as before, hold no underscore. So the step to
    new ids can tell which a config already has."""
    from ledfx.configuration.migrations.legacy import generate_id

    names = ["vrt_0000000000", "Kitchen", "a_b", "灯", "x" * 200]
    assert not any("_" in generate_id(name) for name in names)
    assert "_" in id_pattern(random.choice(list(IdKind)))
