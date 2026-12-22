"""The step that makes a QLC+ listener name an effect by its type."""

import pytest

from ledfx.configuration.migrations import run_migrations
from ledfx.configuration.migrations.qlc_effect_types import (
    EFFECT_TYPES_BY_NAME,
    name_effects_by_type,
)

SENT = {"1": 255}


def qlc(*events: object) -> dict[str, object]:
    return {"integrations": [{"id": "desk", "type": "qlc", "data": list(events)}]}


def test_a_listener_names_the_effect_by_its_type_and_keeps_the_rest() -> None:
    scene = ["scene_activated", {"scene_id": "party"}, True, SENT]
    by_name = {"effect_name": "Digital Rain", "virtual_id": "strip"}
    by_type = {"effect_type": "digitalrain2d", "virtual_id": "strip"}
    raw = qlc(scene, ["effect_set", by_name, False, SENT])
    assert name_effects_by_type(raw) == qlc(scene, ["effect_set", by_type, False, SENT])


def test_a_second_run_changes_nothing() -> None:
    once = name_effects_by_type(
        qlc(["effect_set", {"effect_name": "Strobe"}, True, SENT])
    )
    assert once == qlc(["effect_set", {"effect_type": "real_strobe"}, True, SENT])
    assert name_effects_by_type(once) == once


def test_two_listeners_to_one_effect_both_stay() -> None:
    """Both worked, and an event with its filter has one listener at most."""
    raw = qlc(
        ["effect_set", {"effect_name": "Rainbow"}, True, SENT],
        ["effect_set", {"effect_type": "rainbow"}, True, {"2": 0}],
    )
    assert name_effects_by_type(raw) == raw


@pytest.mark.parametrize(
    "raw",
    [
        {"integrations": "x"},
        {"integrations": ["x", {"type": "qlc"}, {"type": "qlc", "data": {}}]},
        qlc("x", ["effect_set"], ["effect_set", None, True, SENT]),
        qlc(["effect_set", {"effect_name": ["Rainbow"]}, True, SENT]),
        # An effect that did not come with LedFx.
        qlc(["effect_set", {"effect_name": "My Own"}, True, SENT]),
        {"integrations": [{"type": "spotify", "data": [["", {"effect_name": "Bar"}]]}]},
    ],
)
def test_what_it_does_not_know_stays(raw: dict[str, object]) -> None:
    assert name_effects_by_type(raw) == raw


def test_a_file_of_schema_9_gets_the_types() -> None:
    event = ["effect_set", {"effect_name": "Rainbow"}, True, SENT]
    out = run_migrations({"schema_version": 9, **qlc(event)})
    assert (
        out["integrations"]
        == qlc(["effect_set", {"effect_type": "rainbow"}, True, SENT])["integrations"]
    )


def test_the_names_are_frozen() -> None:
    """They are the names that files hold. A later rename changes none."""
    assert len(EFFECT_TYPES_BY_NAME) == 64
    assert len(set(EFFECT_TYPES_BY_NAME.values())) == 64
