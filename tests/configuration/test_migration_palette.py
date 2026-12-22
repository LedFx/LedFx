"""The step to the palette: saved colours and gradients get ids, and lights that
show one of the user's gradients refer to it."""

import copy

from ledfx.color import LEDFX_GRADIENT_IDS
from ledfx.configuration.fields import VirtualIdStr, palette_settings
from ledfx.configuration.lenient import lenient_validate
from ledfx.configuration.migrations import run_migrations
from ledfx.configuration.migrations.palette import give_the_palette_ids
from ledfx.configuration.migrations.report import MigrationReport
from ledfx.configuration.models import LedFxConfig
from ledfx.ids import IdKind, is_id
from tests.configuration.model_schema import _registry_by_kind

Raw = dict[str, object]

DAWN = "linear-gradient(90deg, #ff0000 0%, #ffff00 100%)"
DUSK = "linear-gradient(90deg, #0000ff 0%, #800080 100%)"
DANCEFLOOR = LEDFX_GRADIENT_IDS["Dancefloor"]


def migrated(raw: Raw, report: MigrationReport | None = None) -> LedFxConfig:
    refused: list[str] = []
    config = lenient_validate(
        LedFxConfig,
        give_the_palette_ids(raw, report or MigrationReport()),
        "",
        lambda path, _value, _errors: refused.append(path),
    )
    assert config is not None
    assert refused == []
    return config


def id_of(config: LedFxConfig, gradient_name: str) -> str:
    (entry_id,) = [
        entry_id
        for entry_id, entry in config.user_gradients.items()
        if entry.name == gradient_name
    ]
    return entry_id


def light(gradient: object) -> Raw:
    settings = {"gradient": gradient, "gradient_name": "Rainbow", "speed": 1}
    effect = {"type": "gradient", "config": settings}
    return {
        "id": "v",
        "config": {"name": "V"},
        "effect": effect,
        "effects": {"gradient": copy.deepcopy(effect)},
    }


def test_the_saved_entries_get_ids_and_keep_their_names_and_order() -> None:
    config = migrated(
        {
            "user_colors": {"mine": "#010203", "MINE": "#040506", "": "#070809"},
            "user_gradients": {"red": DAWN},
        }
    )
    colors = config.user_colors
    assert all(is_id(IdKind.COLOR, color_id) for color_id in colors)
    assert [(color.name, color.value) for color in colors.values()] == [
        ("mine", "#010203"),
        ("MINE", "#040506"),
        ("", "#070809"),
    ]
    assert is_id(IdKind.GRADIENT, id_of(config, "red"))
    assert config.user_gradients[id_of(config, "red")].value == DAWN


def test_the_ids_are_the_same_each_time() -> None:
    """A config that could not be saved is migrated again at the next start."""
    raw: Raw = {"user_colors": {"mine": "#010203"}}
    assert migrated(raw).user_colors.keys() == migrated(raw).user_colors.keys()


def test_every_place_that_stores_a_gradient_refers_to_the_users_own() -> None:
    settings = {"gradient": DAWN}
    config = migrated(
        {
            "user_gradients": {"Dawn": DAWN},
            "virtuals": [light(DAWN)],
            "scenes": {
                "s": {"name": "S", "virtuals": {"v": {"type": "x", "config": settings}}}
            },
            "user_presets": {"gradient": {"p": {"name": "P", "config": settings}}},
        }
    )
    dawn = id_of(config, "Dawn")
    (virtual,) = config.virtuals
    assert virtual.effect is not None
    assert virtual.effect.config["gradient"] == dawn
    assert virtual.effects["gradient"].config["gradient"] == dawn
    in_the_scene = config.scenes["s"].virtuals[VirtualIdStr("v")].config
    assert in_the_scene is not None
    assert in_the_scene["gradient"] == dawn
    assert config.user_presets["gradient"]["p"].config["gradient"] == dawn


def _gradient_of_light(raw: Raw) -> object:
    (virtual,) = migrated(raw).virtuals
    assert virtual.effect is not None
    return virtual.effect.config["gradient"]


def test_a_built_in_gradients_name_becomes_its_id() -> None:
    assert _gradient_of_light({"virtuals": [light("Dancefloor")]}) == DANCEFLOOR


def test_any_other_gradient_stays_as_it_is() -> None:
    saved = {"Dawn": DAWN}
    for gradient in (DUSK, "red", "#ff0000", LEDFX_GRADIENTS_CSS):
        raw: Raw = {"user_gradients": saved, "virtuals": [light(gradient)]}
        assert _gradient_of_light(raw) == gradient


LEDFX_GRADIENTS_CSS = "linear-gradient(90deg, rgb(0, 255, 255) 0%, rgb(0, 0, 255) 100%)"


def test_a_colour_that_equals_a_saved_one_stays_as_it_is() -> None:
    effect = {"type": "singleColor", "config": {"color": "#ff0000"}}
    raw: Raw = {
        "user_colors": {"mine": "#ff0000"},
        "virtuals": [{"id": "v", "config": {"name": "V"}, "effect": effect}],
    }
    (virtual,) = migrated(raw).virtuals
    assert virtual.effect is not None
    assert virtual.effect.config["color"] == "#ff0000"


def test_of_two_equal_gradients_the_first_is_taken_and_reported() -> None:
    report = MigrationReport()
    config = migrated(
        {
            "user_gradients": {"Dusk": DUSK, "First": DAWN, "Second": DAWN},
            "virtuals": [light(DAWN)],
        },
        report,
    )
    (virtual,) = config.virtuals
    assert virtual.effect is not None
    assert virtual.effect.config["gradient"] == id_of(config, "First")
    assert report.kept == [
        {
            "path": "user_gradients.Second",
            "reason": "It equals another saved gradient, which lights refer to now",
            "code": "equal_gradient",
            "missing": None,
            "thing": {"kind": "gradient", "id": id_of(config, "Second")},
            "value": "First",
        }
    ]


def test_a_config_with_nothing_to_tell_has_no_report() -> None:
    report = MigrationReport()
    migrated({"user_colors": {"mine": "#010203"}, "virtuals": [light(DAWN)]}, report)
    assert report.is_empty


def test_the_gradients_name_beside_it_goes() -> None:
    (virtual,) = migrated({"virtuals": [light(DAWN)]}).virtuals
    assert virtual.effect is not None
    assert virtual.effect.config == {"gradient": DAWN, "speed": 1}


def test_a_second_time_changes_nothing() -> None:
    """LedFx 2.1.9 keeps what it doesn't know, and the file is then migrated
    from the start again."""
    raw: Raw = {
        "user_colors": {"mine": "#010203"},
        "user_gradients": {"Dawn": DAWN},
        "virtuals": [light(DAWN)],
    }
    once = give_the_palette_ids(raw, MigrationReport())
    assert give_the_palette_ids(once, MigrationReport()) == once


def test_what_cannot_be_read_is_left_for_validation() -> None:
    raw: Raw = {
        "user_colors": {"mine": 5},
        "user_gradients": ["Dawn"],
        "virtuals": [5, {"effect": {"config": 5}, "effects": 5}],
        "scenes": {"s": {"virtuals": {"v": None}}},
        "user_presets": {"gradient": {"p": None}, "x": 5},
    }
    after = give_the_palette_ids(raw, MigrationReport())
    for section in ("user_gradients", "virtuals", "scenes", "user_presets"):
        assert after[section] == raw[section]


def test_the_one_setting_that_holds_a_gradient_is_called_gradient() -> None:
    """The step finds it by its name."""
    for effect_type, effect in _registry_by_kind()["effects"]:
        settings = palette_settings(effect.config_model())
        holds_a_gradient = {
            name
            for name, setting in settings.items()
            if setting.id_kind is IdKind.GRADIENT
        }
        assert holds_a_gradient <= {"gradient"}, effect_type


def test_a_config_from_just_before_the_palette_gets_its_ids() -> None:
    """Schema 7 is what LedFx wrote before the palette: the step to the
    palette comes after it, and runs on it."""
    raw = run_migrations(
        {
            "schema_version": 7,
            "user_gradients": {"Dawn": DAWN},
            "virtuals": [light(DAWN)],
        }
    )
    config = lenient_validate(LedFxConfig, raw, "", lambda *_: None)
    assert config is not None
    (virtual,) = config.virtuals
    assert virtual.effect is not None
    assert virtual.effect.config["gradient"] == id_of(config, "Dawn")
