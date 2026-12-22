"""The name rules every manager shares (ledfx.names): unique within a kind,
ignoring case and surrounding spaces."""

import pytest

from ledfx.errors import Conflict, Invalid
from ledfx.names import (
    ensure_unique_name,
    first_free_name,
    is_same_name,
    name_and_id,
    stored_name_and_id,
)


@pytest.mark.parametrize(
    ("first", "second"),
    [("Kitchen", "kitchen"), ("Kitchen", " KITCHEN  "), ("Straße", "STRASSE")],
)
def test_names_that_differ_in_case_or_spaces_are_the_same(
    first: str, second: str
) -> None:
    assert is_same_name(first, second)


@pytest.mark.parametrize(
    ("first", "second"), [("Kitchen", "Kitchen 2"), ("dj bird", "dj-bird")]
)
def test_names_that_differ_otherwise_are_not(first: str, second: str) -> None:
    assert not is_same_name(first, second)


def test_a_taken_name_is_a_conflict_naming_the_holder() -> None:
    existing = {"kitchen": "Kitchen", "desk": "Desk"}
    with pytest.raises(Conflict) as clash:
        ensure_unique_name("virtual", " kitchen", existing)
    # v2 answers the detail, for people. v1 answers the text with the id.
    assert clash.value.detail == 'A light called "Kitchen" already exists'
    assert str(clash.value) == 'A virtual called "Kitchen" already exists (kitchen)'
    assert clash.value.loc == ("body", "config", "name")


def test_a_renamed_entry_may_keep_its_name_or_change_its_case() -> None:
    existing = {"kitchen": "Kitchen", "desk": "Desk"}
    ensure_unique_name("virtual", "Kitchen", existing, exclude_id="kitchen")
    ensure_unique_name("virtual", "KITCHEN", existing, exclude_id="kitchen")
    with pytest.raises(Conflict):
        ensure_unique_name("virtual", "desk", existing, exclude_id="kitchen")


def test_a_stored_duplicate_may_keep_its_name_or_change_its_case() -> None:
    """The entry already shares its name with another: that is not a clash
    its new spelling makes."""
    existing = {"kitchen": "Kitchen", "kitchen-1": "kitchen ", "desk": "Desk"}
    ensure_unique_name("virtual", "kitchen ", existing, exclude_id="kitchen-1")
    ensure_unique_name("virtual", "KITCHEN", existing, exclude_id="kitchen-1")
    with pytest.raises(Conflict):
        ensure_unique_name("virtual", "desk", existing, exclude_id="kitchen-1")


@pytest.mark.parametrize("blank", ["", "  ", "\t\n"])
def test_a_blank_name_is_invalid(blank: str) -> None:
    existing = {"kitchen": "Kitchen"}
    # The text that v1 answers, and the detail, which v2 does.
    with pytest.raises(Invalid, match="A virtual needs a name") as refusal:
        ensure_unique_name("virtual", blank, existing)
    assert refusal.value.detail == "A light needs a name"
    assert refusal.value.loc == ("body", "config", "name")
    with pytest.raises(Invalid):
        ensure_unique_name("virtual", blank, existing, exclude_id="kitchen")


def test_a_stored_blank_name_may_stay_or_be_replaced() -> None:
    existing = {"old": "", "kitchen": "Kitchen"}
    ensure_unique_name("virtual", "", existing, exclude_id="old")
    ensure_unique_name("virtual", "Desk", existing, exclude_id="old")
    with pytest.raises(Invalid):
        ensure_unique_name("virtual", "", existing)


def test_a_stored_blank_name_may_not_become_another_blank_name() -> None:
    existing = {"old": "", "kitchen": "Kitchen"}
    with pytest.raises(Invalid, match="A virtual needs a name"):
        ensure_unique_name("virtual", "   ", existing, exclude_id="old")


def test_the_first_free_name_numbers_past_the_taken_ones() -> None:
    assert first_free_name("Desk", ["Kitchen"]) == "Desk"
    assert first_free_name("Desk", ["desk"]) == "Desk (2)"
    assert first_free_name("Desk", ["DESK", "desk (2)", "Desk (3)"]) == "Desk (4)"


def test_the_log_shows_a_name_with_its_id() -> None:
    assert name_and_id("Kitchen", "vrt_7k2m9x4qwe") == "Kitchen (vrt_7k2m9x4qwe)"
    assert name_and_id(None, "vrt_7k2m9x4qwe") == "vrt_7k2m9x4qwe"
    assert name_and_id(" ", "vrt_7k2m9x4qwe") == "vrt_7k2m9x4qwe"


@pytest.mark.parametrize(
    ("config", "shown"),
    [({"name": "Lamp"}, "Lamp (lamp-1)"), ({"name": 5}, "lamp-1"), ({}, "lamp-1")],
)
def test_the_log_shows_a_stored_config_that_is_not_valid(
    config: dict[str, object], shown: str
) -> None:
    assert stored_name_and_id(config, "lamp-1") == shown
