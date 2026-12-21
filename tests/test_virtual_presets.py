"""When a preset has the settings of a running effect (configs_match)."""

import pytest

from ledfx.configuration.presets import configs_match

SETTINGS = {"speed": 2, "color": "red"}


def test_the_same_settings_match_in_any_order() -> None:
    assert configs_match(SETTINGS, {"color": "red", "speed": 2})


@pytest.mark.parametrize(
    "other",
    [
        {"speed": 3, "color": "red"},
        {"speed": 2, "color": "Red"},
        {"speed": "2", "color": "red"},
        {"speed": 2},
        {"speed": 2, "color": "red", "blur": 1},
        {},
    ],
    ids=["value", "case", "type", "one-less", "one-more", "none"],
)
def test_any_other_setting_is_a_difference(other: dict[str, object]) -> None:
    assert not configs_match(SETTINGS, other)
    assert not configs_match(other, SETTINGS)


@pytest.mark.parametrize("key", ["advanced", "diag", "gradient_name"])
def test_a_setting_only_the_ui_uses_is_ignored(key: str) -> None:
    assert configs_match(SETTINGS, {**SETTINGS, key: True})
    assert configs_match({**SETTINGS, key: False}, {**SETTINGS, key: True})
    assert not configs_match(SETTINGS, {"speed": 3, "color": "red", key: True})
