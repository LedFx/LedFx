"""MQTT Home Assistant commands change virtuals only through the VirtualManager
manager."""

import inspect
import json
import logging
from collections.abc import Callable, Iterator
from unittest.mock import MagicMock

import pytest

import ledfx.integrations.mqtt_hass as hass_module
from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import EffectPart, Preset, Scene
from ledfx.effect_builder.description import read_description
from ledfx.effects import Effect
from ledfx.integrations.mqtt_hass import MQTT_HASS
from ledfx.scenes import SceneManager
from ledfx.virtuals import Virtual
from tests.test_utilities.mqtt_message import mqtt_message
from tests.test_utilities.virtuals_core import (
    add_virtual,
    enter_safe_mode,
    reload_virtual,
    running_core,
)

BIRD = VirtualId("dj bird")
# An effect that draws nothing.
NOTHING = read_description({"version": 1, "nodes": [], "output": None})


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    monkeypatch.setattr(hass_module, "get_primary_ip", lambda: "127.0.0.1")
    yield from running_core(monkeypatch)


@pytest.fixture
def integration(ledfx: MagicMock) -> MQTT_HASS:
    return MQTT_HASS(ledfx, MQTT_HASS.Config(name="HA", topic="ha"), False, None)


def send(integration: MQTT_HASS, target: str, payload: object) -> None:
    integration._handle_message(
        MagicMock(),
        mqtt_message(f"ha/light/{target}/set", json.dumps(payload).encode()),
    )


def running(ledfx: MagicMock, virtual_id: str) -> str | None:
    effect = ledfx.virtuals.get_or_raise(VirtualId(virtual_id)).active_effect
    return effect.type if effect else None


def test_a_color_sets_the_effect_and_the_state(
    ledfx: MagicMock, integration: MQTT_HASS
) -> None:
    send(integration, "dj bird", {"state": "on", "color": [255, 0, 0]})

    bird = ledfx.virtuals.get_or_raise(BIRD)
    assert running(ledfx, "dj bird") == "single_color"
    assert bird.active_effect.config.color == "#ff0000"
    assert bird.active is True
    assert bird.entry is not None
    assert bird.entry.active is True
    assert bird.entry.effect is not None
    assert bird.entry.effect.config == {**bird.active_effect.config.as_dict()}
    ledfx.config_store.request_save.assert_called()

    send(integration, "dj bird", {"state": "off", "color": [0, 255, 0]})
    assert bird.active is False


def test_an_effect_is_applied(ledfx: MagicMock, integration: MQTT_HASS) -> None:
    send(integration, "dj bird", {"state": "on", "effect": "rainbow"})
    assert running(ledfx, "dj bird") == "rainbow"
    assert ledfx.virtuals.get_or_raise(BIRD).active is True


def test_a_saved_effect_is_chosen_by_its_name(
    ledfx: MagicMock, integration: MQTT_HASS
) -> None:
    effect_id = ledfx.saved_effects.create('My "wave"', NOTHING).id
    [name] = set(integration._effect_list()) - ledfx.effects.classes().keys()
    # Home Assistant puts what is chosen into the command as it is.
    command = json.loads('{"state": "on", "effect": "' + name + '"}')
    send(integration, "dj bird", command)
    assert running(ledfx, "dj bird") == effect_id


def test_a_saved_effect_can_have_the_old_name_of_a_built_in_one(
    ledfx: MagicMock, integration: MQTT_HASS
) -> None:
    send(integration, "dj bird", {"state": "on", "effect": "singleColor"})
    assert running(ledfx, "dj bird") == "single_color"
    effect_id = ledfx.saved_effects.create("singleColor", NOTHING).id
    send(integration, "dj bird", {"state": "on", "effect": "singleColor"})
    assert running(ledfx, "dj bird") == effect_id


def last_offered(client: MagicMock) -> list[str]:
    """The effects in the last announcement of a light."""
    return json.loads(client.publish.call_args.args[1])["effect_list"]


@pytest.mark.parametrize(
    ("name", "offered"), [("Loud", "Loud"), ("Party", "Party (preset)")]
)
def test_the_presets_of_a_saved_effect_can_be_chosen(
    ledfx: MagicMock, integration: MQTT_HASS, name: str, offered: str
) -> None:
    """Also one with the name of the effect."""
    effect_id = ledfx.saved_effects.create("Party", NOTHING).id
    ledfx.presets.create(effect_id, name, {"brightness": 0.3})
    client = MagicMock()
    integration._handle_message(
        client, mqtt_message("ha/light/dj bird/set", b'{"effect": "Party"}')
    )
    assert last_offered(client) == ["back", offered]

    send(integration, "dj bird", {"state": "on", "effect": offered})
    assert running(ledfx, "dj bird") == effect_id
    assert ledfx.virtuals.get_or_raise(BIRD).active_effect.config.brightness == 0.3


def test_a_choice_means_what_the_light_shows(
    ledfx: MagicMock, integration: MQTT_HASS
) -> None:
    """A saved effect can have the name of a built-in preset."""
    effect_id = ledfx.saved_effects.create("cascade", NOTHING).id
    send(integration, "dj bird", {"state": "on", "effect": "rainbow"})
    send(integration, "dj bird", {"state": "on", "effect": "cascade"})
    assert running(ledfx, "dj bird") == "rainbow"

    send(integration, "dj bird", {"state": "on", "effect": "back"})
    send(integration, "dj bird", {"state": "on", "effect": "cascade"})
    assert running(ledfx, "dj bird") == effect_id


def test_the_list_that_was_announced_last_counts(
    ledfx: MagicMock, integration: MQTT_HASS
) -> None:
    """Somebody chooses a preset, and LedFx has just changed the effect."""
    ledfx.presets.create("rainbow", "Mine", {"blur": 3.3})
    send(integration, "dj bird", {"state": "on", "effect": "rainbow"})
    ledfx.virtuals.set_effect(BIRD, "fade", None)
    send(integration, "dj bird", {"state": "on", "effect": "Mine"})
    assert running(ledfx, "dj bird") == "rainbow"
    assert ledfx.virtuals.get_or_raise(BIRD).active_effect.config.blur == 3.3

    # From another list, a script's choice goes by the effect that runs.
    send(integration, "dj bird", {"state": "on", "effect": "back"})
    send(integration, "dj bird", {"state": "on", "effect": "Mine"})
    assert running(ledfx, "dj bird") == "rainbow"


def test_a_built_in_effect_wins_over_a_saved_one_of_that_name(
    ledfx: MagicMock, integration: MQTT_HASS
) -> None:
    """Which a later LedFx can bring."""
    effect_id = ledfx.saved_effects.create("Mine", NOTHING).id
    ledfx.effects.get_class(effect_id).NAME = "rainbow"
    assert integration._effect_list().count("rainbow") == 1
    send(integration, "dj bird", {"state": "on", "effect": "rainbow"})
    assert running(ledfx, "dj bird") == "rainbow"


def test_home_assistants_off_switches_the_virtual_off(
    ledfx: MagicMock, integration: MQTT_HASS
) -> None:
    send(integration, "dj bird", {"state": "on", "effect": "rainbow"})
    bird = ledfx.virtuals.get_or_raise(BIRD)
    assert bird.active is True

    # HA's command_off_template: no color, no effect.
    send(integration, "dj bird", {"state": "off"})

    assert bird.active is False
    assert bird.entry is not None and bird.entry.active is False
    assert reload_virtual(ledfx, BIRD).active is False


def test_a_bare_on_switches_a_paused_virtual_on(
    ledfx: MagicMock, integration: MQTT_HASS
) -> None:
    send(integration, "dj bird", {"state": "on", "effect": "rainbow"})
    ledfx.virtuals.set_active(BIRD, False)
    bird = ledfx.virtuals.get_or_raise(BIRD)

    send(integration, "dj bird", {"state": "on"})

    assert bird.active is True
    assert bird.entry is not None and bird.entry.active is True
    assert running(ledfx, "dj bird") == "rainbow"
    assert reload_virtual(ledfx, BIRD).active is True


@pytest.mark.parametrize("effect", [["rainbow"], {"name": "rainbow"}, 7])
def test_a_malformed_effect_does_not_skip_off(
    ledfx: MagicMock,
    integration: MQTT_HASS,
    caplog: pytest.LogCaptureFixture,
    effect: object,
) -> None:
    send(integration, "dj bird", {"state": "on", "effect": "rainbow"})
    bird = ledfx.virtuals.get_or_raise(BIRD)

    with caplog.at_level(logging.WARNING):
        send(integration, "dj bird", {"state": "off", "effect": effect})

    assert [r.levelno for r in caplog.records] == [logging.WARNING]
    assert "malformed effect" in caplog.text
    assert running(ledfx, "dj bird") == "rainbow"
    assert bird.active is False
    assert bird.entry is not None and bird.entry.active is False


@pytest.mark.parametrize("color", ["not a color", [None, 1, 2]])
def test_a_malformed_color_does_not_skip_off(
    ledfx: MagicMock,
    integration: MQTT_HASS,
    caplog: pytest.LogCaptureFixture,
    color: object,
) -> None:
    send(integration, "dj bird", {"state": "on", "effect": "rainbow"})
    bird = ledfx.virtuals.get_or_raise(BIRD)

    with caplog.at_level(logging.WARNING):
        send(integration, "dj bird", {"state": "off", "color": color})

    assert [r.levelno for r in caplog.records] == [logging.WARNING]
    assert running(ledfx, "dj bird") == "rainbow"
    assert bird.active is False
    assert bird.entry is not None and bird.entry.active is False


def test_a_color_without_a_state_keeps_the_virtual_on(
    ledfx: MagicMock, integration: MQTT_HASS
) -> None:
    send(integration, "dj bird", {"state": "on", "effect": "rainbow"})

    send(integration, "dj bird", {"color": [0, 255, 0]})

    bird = ledfx.virtuals.get_or_raise(BIRD)
    assert running(ledfx, "dj bird") == "single_color"
    assert bird.active is True
    assert bird.entry is not None and bird.entry.active is True


@pytest.mark.parametrize("effect", ["rainbow", "cascade", "back"])
def test_off_wins_over_an_effect_in_the_same_command(
    ledfx: MagicMock, integration: MQTT_HASS, effect: str
) -> None:
    """An effect or preset activates the virtual; the state is applied after
    it, including on the paths that do not republish the HA config."""
    send(integration, "dj bird", {"state": "on", "effect": "rainbow"})

    send(integration, "dj bird", {"state": "off", "effect": effect})

    bird = ledfx.virtuals.get_or_raise(BIRD)
    assert running(ledfx, "dj bird") == "rainbow"
    assert bird.active is False
    assert bird.entry is not None and bird.entry.active is False


def test_off_reaches_a_virtual_home_assistant_does_not_list(
    ledfx: MagicMock, integration: MQTT_HASS
) -> None:
    add_virtual(ledfx, "gap", "gap-1", [["strip", 0, 9, False]])
    send(integration, "gap", {"state": "on", "effect": "rainbow"})

    send(integration, "gap", {"state": "off", "effect": "rainbow"})

    gap = ledfx.virtuals.get_or_raise(VirtualId("gap"))
    assert gap.active is False


def test_on_with_an_effect_sets_the_effect_before_the_state(
    ledfx: MagicMock, integration: MQTT_HASS, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Switching on first would restore the stored effect, then replace it."""
    send(integration, "dj bird", {"state": "on", "effect": "rainbow"})
    ledfx.virtuals.set_active(BIRD, False)
    calls: list[str] = []
    for name in ("set_effect", "set_active"):
        original = getattr(ledfx.virtuals, name)

        def spy(
            *args: object,
            _name: str = name,
            _original: Callable[..., object] = original,
        ) -> object:
            calls.append(_name)
            return _original(*args)

        monkeypatch.setattr(ledfx.virtuals, name, spy)

    send(integration, "dj bird", {"state": "on", "effect": "scroll"})

    assert calls == ["set_effect", "set_active"]
    assert running(ledfx, "dj bird") == "scroll"
    assert ledfx.virtuals.get_or_raise(BIRD).active is True


@pytest.mark.parametrize(
    ("state", "initial", "expected", "restore"),
    [
        ("off", True, False, False),
        ("on", False, True, False),
        # No state: the active state is left as it was.
        (None, True, True, False),
        ("on", False, True, True),
    ],
)
def test_a_refused_color_does_not_skip_the_state(
    ledfx: MagicMock,
    integration: MQTT_HASS,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    state: str | None,
    initial: bool,
    expected: bool,
    restore: bool,
) -> None:
    send(integration, "dj bird", {"state": "on", "effect": "rainbow"})
    ledfx.virtuals.set_active(BIRD, initial)
    bird = ledfx.virtuals.get_or_raise(BIRD)
    assert bird.entry is not None
    stored_effect = bird.entry.effect
    if restore:
        ledfx.virtuals.clear_effect(BIRD, store=False)
    # The real manager refuses this color without replacing the old effect.
    monkeypatch.delitem(Effect.registry(), "single_color")
    ledfx.config_store.request_save.reset_mock()
    payload: dict[str, object] = {"color": [255, 0, 0]}
    if state is not None:
        payload["state"] = state

    with caplog.at_level(logging.WARNING):
        send(integration, "dj bird", payload)

    assert "Unknown effect type: single_color" in caplog.text
    assert [r.levelno for r in caplog.records] == [logging.WARNING]
    assert bird.active is expected
    assert bird.entry.active is expected
    assert bird.entry.effect == stored_effect
    assert running(ledfx, "dj bird") == "rainbow"
    if state is None:
        ledfx.config_store.request_save.assert_not_called()
    else:
        ledfx.config_store.request_save.assert_called()
    restored = reload_virtual(ledfx, BIRD)
    assert restored.active is expected


def test_an_effect_activation_refusal_does_not_skip_off(
    ledfx: MagicMock,
    integration: MQTT_HASS,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    send(integration, "dj bird", {"state": "on", "effect": "rainbow"})
    monkeypatch.setattr(
        ledfx.effects.get_class("single_color"),
        "activate",
        MagicMock(side_effect=RuntimeError("effect activation refused")),
    )
    ledfx.config_store.request_save.reset_mock()

    with caplog.at_level(logging.WARNING):
        send(integration, "dj bird", {"state": "off", "color": [255, 0, 0]})

    bird = ledfx.virtuals.get_or_raise(BIRD)
    assert "effect activation refused" in caplog.text
    assert {r.levelno for r in caplog.records} == {logging.WARNING}
    assert bird.active is False
    assert bird.entry is not None and bird.entry.active is False
    ledfx.config_store.request_save.assert_called_once()


@pytest.mark.parametrize("state", ["off", "on"])
def test_an_error_after_starting_a_color_does_not_skip_the_state(
    ledfx: MagicMock,
    integration: MQTT_HASS,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    state: str,
) -> None:
    send(integration, "dj bird", {"state": "on", "effect": "rainbow"})
    bird = ledfx.virtuals.get_or_raise(BIRD)
    assert bird.entry is not None
    stored_effect = bird.entry.effect
    monkeypatch.setattr(
        bird, "update_effect_config", MagicMock(side_effect=ValueError("store failed"))
    )
    ledfx.config_store.request_save.reset_mock()

    with caplog.at_level(logging.WARNING):
        send(integration, "dj bird", {"state": state, "color": [255, 0, 0]})

    expected = state == "on"
    assert running(ledfx, "dj bird") == "single_color"
    assert bird.active is expected
    assert bird.entry.active is expected
    # The failed effect update is not rolled back or persisted by the state change.
    assert bird.entry.effect == stored_effect
    ledfx.config_store.request_save.assert_called_once()
    assert [r.levelno for r in caplog.records] == [logging.ERROR]
    assert caplog.records[0].exc_info is not None
    restored = reload_virtual(ledfx, BIRD)
    assert restored.active is expected
    assert running(ledfx, "dj bird") == "rainbow"


def test_a_system_preset_is_applied(ledfx: MagicMock, integration: MQTT_HASS) -> None:
    send(integration, "dj bird", {"state": "on", "effect": "rainbow"})
    bird = ledfx.virtuals.get_or_raise(BIRD)
    assert bird.active_effect.config.blur != 7.7

    send(integration, "dj bird", {"state": "on", "effect": "cascade"})

    assert running(ledfx, "dj bird") == "rainbow"
    assert bird.active_effect.config.blur == 7.7
    assert bird.active_effect.config.speed == 0.3
    assert bird.entry is not None
    assert bird.entry.effect is not None
    assert bird.entry.effect.config["blur"] == 7.7


# Home Assistant sends back what the light's effect list offered, and an
# automation may hold the id.
@pytest.mark.parametrize("chosen", ["Mine", "pst_7k2m9x4qwe"])
def test_a_user_preset_is_applied(
    ledfx: MagicMock, integration: MQTT_HASS, chosen: str
) -> None:
    ledfx.config.user_presets["rainbow"] = {
        "pst_7k2m9x4qwe": Preset(name="Mine", config={"blur": 3.3, "speed": 2.2})
    }
    send(integration, "dj bird", {"state": "on", "effect": "rainbow"})

    send(integration, "dj bird", {"state": "on", "effect": chosen})

    bird = ledfx.virtuals.get_or_raise(BIRD)
    assert bird.active_effect.config.blur == 3.3
    assert bird.active_effect.config.speed == 2.2


def test_a_preset_brings_the_parts_of_a_blender(
    ledfx: MagicMock, integration: MQTT_HASS
) -> None:
    parts = {"mask": EffectPart(type="fire")}
    ledfx.presets.create("blender", "Mine", {}, parts=parts)
    send(integration, "matrix", {"state": "on", "effect": "blender"})

    send(integration, "matrix", {"state": "on", "effect": "Mine"})

    blender = ledfx.virtuals.get_or_raise(VirtualId("matrix")).active_effect
    assert blender.parts["mask"].type == "fire"


def test_home_assistant_offers_user_presets_by_name(
    ledfx: MagicMock, integration: MQTT_HASS
) -> None:
    ledfx.config.user_presets["rainbow"] = {
        "pst_7k2m9x4qwe": Preset(name="Mine", config={})
    }
    client = MagicMock()
    command = json.dumps({"state": "on", "effect": "rainbow"}).encode()
    integration._handle_message(client, mqtt_message("ha/light/dj bird/set", command))

    announced = json.loads(client.publish.call_args.args[1])
    assert announced["effect_list"][0] == "back"
    assert "cascade" in announced["effect_list"]
    assert announced["effect_list"][-1] == "Mine"


@pytest.mark.parametrize("name", ["fade", "singleColor", "cascade", "reset", "back"])
def test_a_user_preset_named_like_another_choice_can_be_chosen(
    ledfx: MagicMock, integration: MQTT_HASS, name: str
) -> None:
    """An effect type, a built-in preset and "back" come first, so the preset
    is offered under a name that is none of them."""
    ledfx.config.user_presets["rainbow"] = {
        "pst_7k2m9x4qwe": Preset(name=name, config={"blur": 3.3})
    }
    client = MagicMock()
    command = json.dumps({"state": "on", "effect": "rainbow"}).encode()
    integration._handle_message(client, mqtt_message("ha/light/dj bird/set", command))
    offered = json.loads(client.publish.call_args.args[1])["effect_list"][-1]
    assert offered == f"{name} (preset)"

    send(integration, "dj bird", {"state": "on", "effect": offered})

    assert running(ledfx, "dj bird") == "rainbow"
    assert ledfx.virtuals.get_or_raise(BIRD).active_effect.config.blur == 3.3


@pytest.mark.parametrize(
    "names", [["fade", "fade (preset)"], ["fade (preset)", "fade"]]
)
def test_every_user_preset_has_a_label_of_its_own(
    ledfx: MagicMock, integration: MQTT_HASS, names: list[str]
) -> None:
    """A preset that is called what another would be offered as keeps its name."""
    ids = {name: ledfx.presets.create("rainbow", name, {}) for name in names}
    ledfx.saved_effects.create("fade (preset) (2)", NOTHING)
    assert integration._offered_user_presets("rainbow") == {
        "fade (preset)": ids["fade (preset)"],
        "fade (preset) (3)": ids["fade"],
    }


def test_reset_restores_the_running_effects_defaults(
    ledfx: MagicMock, integration: MQTT_HASS
) -> None:
    """A preset named reset gives the running effect its defaults, as in v1."""
    send(integration, "dj bird", {"state": "on", "effect": "rainbow"})
    send(integration, "dj bird", {"state": "on", "effect": "cascade"})
    bird = ledfx.virtuals.get_or_raise(BIRD)
    assert bird.active_effect.config.blur == 7.7

    send(integration, "dj bird", {"state": "on", "effect": "reset"})

    defaults = ledfx.effects.get_class("rainbow").config_model().model_validate({})
    assert running(ledfx, "dj bird") == "rainbow"
    assert bird.active_effect.config.blur == defaults.blur
    assert bird.active_effect.config.speed == defaults.speed


def test_reset_wins_over_a_user_preset_named_reset(
    ledfx: MagicMock, integration: MQTT_HASS
) -> None:
    """Built-in presets come first, as everywhere else."""
    ledfx.config.user_presets["rainbow"] = {
        "reset": Preset(name="reset", config={"blur": 3.3, "speed": 2.2})
    }
    send(integration, "dj bird", {"state": "on", "effect": "rainbow"})

    send(integration, "dj bird", {"state": "on", "effect": "reset"})

    defaults = ledfx.effects.get_class("rainbow").config_model().model_validate({})
    bird = ledfx.virtuals.get_or_raise(BIRD)
    assert bird.active_effect.config.blur == defaults.blur
    assert bird.active_effect.config.speed == defaults.speed


def test_reset_without_a_running_effect_changes_nothing(
    ledfx: MagicMock, integration: MQTT_HASS
) -> None:
    send(integration, "dj bird", {"effect": "reset"})

    assert running(ledfx, "dj bird") is None


def test_a_refusing_virtual_leaks_no_effect(
    ledfx: MagicMock, integration: MQTT_HASS, caplog: pytest.LogCaptureFixture
) -> None:
    before = len(ledfx.effects.values())

    with caplog.at_level(logging.DEBUG):
        send(integration, "empty", {"state": "on", "color": [255, 0, 0]})
        send(integration, "empty", {"state": "on", "effect": "rainbow"})

    assert len(ledfx.effects.values()) == before
    assert running(ledfx, "empty") is None
    warnings = [
        r
        for r in caplog.records
        if r.name == hass_module.__name__ and r.levelno >= logging.WARNING
    ]
    # The color and the effect, each followed by the refused "on".
    assert [r.levelno for r in warnings] == [logging.WARNING] * 4


def test_a_bad_color_is_a_warning_and_changes_nothing(
    ledfx: MagicMock, integration: MQTT_HASS, caplog: pytest.LogCaptureFixture
) -> None:
    # Running, so the "on" that HA sends with every color is accepted.
    send(integration, "dj bird", {"state": "on", "effect": "rainbow"})

    with caplog.at_level(logging.WARNING):
        send(integration, "dj bird", {"state": "on", "color": "not a color"})

    assert running(ledfx, "dj bird") == "rainbow"
    assert ledfx.virtuals.get_or_raise(BIRD).active is True
    assert [r.levelno for r in caplog.records] == [logging.WARNING]


def test_safe_mode_changes_nothing_and_logs_at_debug(
    ledfx: MagicMock, integration: MQTT_HASS, caplog: pytest.LogCaptureFixture
) -> None:
    send(integration, "dj bird", {"state": "on", "color": [255, 0, 0]})
    enter_safe_mode(ledfx)
    bird = ledfx.virtuals.get_or_raise(BIRD)
    stored = bird.entry.model_copy(deep=True) if bird.entry else None
    before = bird.config

    with caplog.at_level(logging.DEBUG):
        send(integration, "dj bird", {"state": "off", "color": [0, 0, 255]})
        send(integration, "dj bird", {"state": "on", "effect": "rainbow"})
        for target, value in (
            ("ledfxtransitiontype", "Push"),
            ("ledfxtransitiontime", "2"),
        ):
            integration._handle_message(
                MagicMock(), mqtt_message(f"ha/number/{target}/set", value.encode())
            )

    assert running(ledfx, "dj bird") == "single_color"
    assert bird.active_effect.config.color == "#ff0000"
    assert bird.active is True
    assert bird.entry == stored
    assert bird.config == before
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert any("safe mode" in r.getMessage() for r in caplog.records)


def test_a_transition_applies_to_every_virtual_without_a_leaked_toggle(
    ledfx: MagicMock, integration: MQTT_HASS
) -> None:
    ledfx.config.global_transitions = False

    for target, value in (
        ("ledfxtransitiontype", "Add"),
        ("ledfxtransitiontime", "1.5"),
    ):
        integration._handle_message(
            MagicMock(), mqtt_message(f"ha/number/{target}/set", value.encode())
        )

    for virtual in ledfx.virtuals.values():
        assert virtual.config.transition_mode == "Add"
        assert virtual.config.transition_time == 1.5
    assert ledfx.config.global_transitions is False


@pytest.mark.parametrize(
    ("target", "payload"),
    [
        ("ledfxtransitiontype", b"Sideways"),
        ("ledfxtransitiontime", b"abc"),
        ("ledfxtransitiontime", b'{"a": 1}'),
        pytest.param("ledfxtransitiontime", b"1" * 400, id="more than a float holds"),
    ],
)
def test_a_bad_transition_is_a_warning(
    ledfx: MagicMock,
    integration: MQTT_HASS,
    caplog: pytest.LogCaptureFixture,
    target: str,
    payload: bytes,
) -> None:
    before = {virtual.id: virtual.config for virtual in ledfx.virtuals.values()}

    with caplog.at_level(logging.WARNING):
        integration._handle_message(
            MagicMock(), mqtt_message(f"ha/number/{target}/set", payload)
        )

    assert {virtual.id: virtual.config for virtual in ledfx.virtuals.values()} == (
        before
    )
    # One warning for the payload, not one per virtual.
    ours = [r for r in caplog.records if r.name == hass_module.__name__]
    assert [r.levelno for r in ours] == [logging.WARNING]


LONG = "x" * 100_000


@pytest.mark.parametrize(
    ("target", "payload"),
    [
        ("ledfxlights", LONG),
        ("ledfxplay", LONG),
        ("ledfxtransitiontype", LONG),
        ("ledfxtransitiontime", LONG),
        ("ledfxsceneselect", LONG),
        ("dj bird", {"color": LONG}),
        ("dj bird", {"color": {LONG: 1}}),
        ("dj bird", {"effect": [LONG]}),
        ("dj bird", {"effect": "rainbow", "effect_config": LONG}),
        ("dj bird", {"effect": "rainbow", "effect_config": {"speed": LONG}}),
    ],
    # Not the payload: Windows refuses so long a name of a test.
    ids=[
        "lights",
        "play",
        "transition type",
        "transition time",
        "scene",
        "color",
        "color as an object",
        "effect",
        "effect settings",
        "an effect setting",
    ],
)
def test_the_log_quotes_only_the_start_of_a_refused_payload(
    ledfx: MagicMock,
    integration: MQTT_HASS,
    caplog: pytest.LogCaptureFixture,
    target: str,
    payload: object,
) -> None:
    ledfx.scenes = SceneManager(ledfx)
    integration._handle_message(
        MagicMock(), mqtt_message(f"ha/any/{target}/set", json.dumps(payload).encode())
    )

    told = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(told) == 1, [line[:300] for line in told]
    assert len(told[0]) < 600, told[0][:300]


def test_commands_go_through_the_manager(
    ledfx: MagicMock, integration: MQTT_HASS, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A direct Virtual.set_effect or replace_config makes the counts differ."""
    direct: dict[str, list[object]] = {"set_effect": [], "replace_config": []}

    def spy(name: str) -> Callable[..., object]:
        original = getattr(Virtual, name)

        def wrapper(virtual: Virtual, *args: object, **kwargs: object) -> object:
            direct[name].append(virtual.id)
            return original(virtual, *args, **kwargs)

        return wrapper

    managed = {
        name: MagicMock(wraps=getattr(ledfx.virtuals, name))
        for name in ("set_effect", "set_active", "set_config")
    }
    for name in direct:
        monkeypatch.setattr(Virtual, name, spy(name))
    for name, mock in managed.items():
        monkeypatch.setattr(ledfx.virtuals, name, mock)

    send(integration, "dj bird", {"state": "on", "color": [255, 0, 0]})
    send(integration, "dj bird", {"state": "on", "effect": "rainbow"})
    integration._handle_message(
        MagicMock(), mqtt_message("ha/number/ledfxtransitiontime/set", b"1")
    )

    assert managed["set_effect"].call_count == 2
    # The color and the effect each carry HA's "state": "on".
    assert managed["set_active"].call_count == 2
    assert managed["set_config"].call_count == len(ledfx.virtuals.values())
    # Each manager call reaches the virtual once; nothing reaches it directly.
    assert len(direct["set_effect"]) == 2
    assert len(direct["replace_config"]) == managed["set_config"].call_count


def test_source_has_no_direct_virtual_changes() -> None:
    source = inspect.getsource(hass_module)
    assert "effects.create(" not in source
    assert "update_config(" not in source.replace("audio.update_config(", "")
    assert "virtual.active =" not in source
    assert "global_transitions" not in source
    assert source.count(".set_effect(") == source.count("virtuals.set_effect(")


def test_an_effect_on_a_paused_virtual_stays_active_after_a_restart(
    ledfx: MagicMock, integration: MQTT_HASS
) -> None:
    ledfx.virtuals.set_active(BIRD, False)

    send(integration, "dj bird", {"state": "on", "effect": "rainbow"})

    entry = ledfx.virtuals.get_or_raise(BIRD).entry
    assert entry is not None and entry.active is True
    restored = reload_virtual(ledfx, BIRD)
    assert restored.active is True
    assert running(ledfx, "dj bird") == "rainbow"


def test_a_bad_effect_config_is_one_warning_and_changes_nothing(
    ledfx: MagicMock, integration: MQTT_HASS, caplog: pytest.LogCaptureFixture
) -> None:
    # Running, so the "on" in the command is accepted.
    send(integration, "dj bird", {"state": "on", "color": [255, 0, 0]})
    before = len(ledfx.effects.values())
    with caplog.at_level(logging.WARNING):
        send(
            integration,
            "dj bird",
            {"state": "on", "effect": "rainbow", "effect_config": 5},
        )

    assert running(ledfx, "dj bird") == "single_color"
    assert len(ledfx.effects.values()) == before
    assert [r.levelno for r in caplog.records] == [logging.WARNING]


def test_a_value_error_from_the_manager_is_not_a_refusal(
    ledfx: MagicMock,
    integration: MQTT_HASS,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(
        ledfx.virtuals, "set_effect", MagicMock(side_effect=ValueError("boom"))
    )
    with caplog.at_level(logging.WARNING):
        send(integration, "dj bird", {"state": "on", "color": [255, 0, 0]})

    # An unexpected manager error keeps its traceback.
    assert [r.levelno for r in caplog.records] == [
        logging.ERROR,
        logging.WARNING,
        logging.WARNING,
    ]
    assert caplog.records[0].exc_info is not None
    assert "state of virtual dj bird" in caplog.records[2].getMessage()


def test_a_color_list_with_a_non_number_is_one_warning(
    ledfx: MagicMock, integration: MQTT_HASS, caplog: pytest.LogCaptureFixture
) -> None:
    # Running, so the "on" that HA sends with every color is accepted.
    send(integration, "dj bird", {"state": "on", "effect": "rainbow"})

    with caplog.at_level(logging.WARNING):
        send(integration, "dj bird", {"state": "on", "color": [None, 1, 2]})

    assert running(ledfx, "dj bird") == "rainbow"
    assert [r.levelno for r in caplog.records] == [logging.WARNING]


def test_connecting_with_no_virtuals(
    ledfx: MagicMock, integration: MQTT_HASS, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ledfx.virtuals, "_virtuals", {})
    monkeypatch.setattr(
        hass_module.audio_devices, "input_devices", MagicMock(return_value={})
    )
    ledfx.scenes.names.return_value = list[str]()  # published as JSON
    client = MagicMock()

    integration._handle_connect(client)

    published = [c.args[0] for c in client.publish.call_args_list]
    assert "ha/switch/ledfxplay/state" in published
    assert "ha/select/ledfxtransitiontype/state" not in published


def test_the_scene_selector_offers_every_scene(
    ledfx: MagicMock, integration: MQTT_HASS, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        hass_module.audio_devices, "input_devices", MagicMock(return_value={})
    )
    ledfx.scenes = SceneManager(ledfx)
    ledfx.config.scenes["party"] = Scene(name="Party")
    ledfx.config.scenes["chill"] = Scene(name="Chill")
    client = MagicMock()

    integration._handle_connect(client)

    selector_configs = [
        call.args[1]
        for call in client.publish.call_args_list
        if call.args[0] == "ha/select/ledfxsceneselect/config"
    ]
    assert len(selector_configs) == 1
    assert json.loads(selector_configs[0])["options"] == ["Party", "Chill"]
