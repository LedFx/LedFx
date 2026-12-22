"""The step that makes a QLC+ listener name an effect by its type."""

import pytest

from ledfx.configuration.jsonshape import as_dict, as_list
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


def test_a_listener_by_type_to_another_event_is_not_in_the_way() -> None:
    other = ["effect_cleared", {"effect_type": "rainbow"}, True, SENT]
    raw = qlc(other, ["effect_set", {"effect_name": "Rainbow"}, True, SENT])
    by_type = ["effect_set", {"effect_type": "rainbow"}, True, SENT]
    assert name_effects_by_type(raw) == qlc(other, by_type)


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
        # A filter with both.
        qlc(["effect_set", {"effect_name": "Bar", "effect_type": "fade"}, True, SENT]),
        {
            "integrations": [
                {
                    "type": "spotify",
                    "data": [["effect_set", {"effect_name": "Bar"}, True, SENT]],
                }
            ]
        },
    ],
)
def test_what_it_does_not_know_stays(raw: dict[str, object]) -> None:
    assert name_effects_by_type(raw) == raw


def test_a_file_of_schema_9_gets_the_types() -> None:
    event = ["effect_set", {"effect_name": "Rainbow"}, True, SENT]
    out = run_migrations({"schema_version": 9, **qlc(event)})
    [integration] = as_list(out["integrations"])
    listener = ["effect_set", {"effect_type": "rainbow"}, True, SENT]
    assert as_dict(integration)["data"] == [listener]


# The effects whose type isn't their name in small letters with underscores.
TYPES_UNLIKE_THE_NAME = {
    "Blade Power+": "blade_power_plus",
    "BPM Strobe": "strobe",
    "Digital Rain": "digitalrain2d",
    "Energy 2": "energy2",
    "Flame": "flame2d",
    "GIF Player": "gifplayer",
    "Image": "imagespin",
    "Multicolor Bar": "multiBar",
    "Noise": "noise2d",
    "Pitch Spectrum": "pitchSpectrum",
    "PlasmaWled2d": "plasmawled",
    "Scroll+": "scroll_plus",
    "Single Color": "singleColor",
    "Smoke": "smoke2d",
    "Soap": "soap2d",
    "Strobe": "real_strobe",
    "Texter": "texter2d",
    "Waterfall": "waterfall2d",
}


def test_the_names_are_frozen() -> None:
    """They are the names that files hold. A later rename changes none."""
    assert len(EFFECT_TYPES_BY_NAME) == 64
    for name, effect_type in EFFECT_TYPES_BY_NAME.items():
        usual = name.lower().replace(" ", "_")
        assert effect_type == TYPES_UNLIKE_THE_NAME.get(name, usual)
    assert TYPES_UNLIKE_THE_NAME.keys() <= EFFECT_TYPES_BY_NAME.keys()
