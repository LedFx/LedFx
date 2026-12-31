"""Settings of effects that refer to the palette: they draw the entry's value,
follow its changes, and never go dark when it is gone."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from ledfx.color import LEDFX_GRADIENT_IDS, LEDFX_GRADIENTS
from ledfx.configuration.fields import RUNTIME_CONTEXT, VirtualId
from ledfx.configuration.models import GlobalEffectUpdate, Scene
from ledfx.configuration.plugin import PluginConfig
from ledfx.effects.gradient import GradientEffect
from ledfx.errors import Conflict, InUse, Invalid, field_error
from ledfx.nowplaying.models import NowPlayingState
from ledfx.nowplaying.service import NowPlayingService
from ledfx.scenes import SceneManager
from ledfx.virtuals import Virtual
from tests.test_utilities.palette import (
    color_id,
    gradient_id,
    saved_colors,
    saved_gradients,
)
from tests.test_utilities.sentences import refused_with
from tests.test_utilities.virtuals_core import cfg, running_core

DAWN = "linear-gradient(90deg, #ff0000 0%, #ffff00 100%)"
DUSK = "linear-gradient(90deg, #0000ff 0%, #800080 100%)"
COVER = "linear-gradient(90deg, #00ff00 0%, #ffffff 100%)"
BIRD = VirtualId("dj bird")
MINE = color_id(0)
DAWN_ID = gradient_id(0)
GONE = gradient_id(9)


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    for core in running_core(monkeypatch):
        core.config.user_colors.update(saved_colors({"mine": "#010203"}))
        core.config.user_gradients.update(saved_gradients({"Dawn": DAWN}))
        core.scenes = SceneManager(core)
        yield core


def shown(virtual: Virtual) -> PluginConfig:
    assert virtual.active_effect is not None
    return virtual.active_effect.config


def stored(virtual: Virtual) -> dict[str, object]:
    assert virtual.active_effect is not None
    return virtual.active_effect.stored_config.as_dict()


def test_an_effect_draws_the_value_and_stores_the_id(ledfx: MagicMock) -> None:
    bird = ledfx.virtuals.set_effect(BIRD, "gradient", cfg({"gradient": DAWN_ID}))
    assert shown(bird).as_dict()["gradient"] == DAWN
    assert stored(bird)["gradient"] == DAWN_ID
    assert bird.entry.effect.config["gradient"] == DAWN_ID
    assert bird.entry.effects["gradient"].config["gradient"] == DAWN_ID


def test_an_effect_that_uses_a_color_draws_its_value(ledfx: MagicMock) -> None:
    bird = ledfx.virtuals.set_effect(BIRD, "single_color", cfg({"color": MINE}))
    assert shown(bird).as_dict()["color"] == "#010203"


def test_a_change_of_an_entry_reaches_the_lights_that_use_it(
    ledfx: MagicMock,
) -> None:
    bird = ledfx.virtuals.set_effect(BIRD, "gradient", cfg({"gradient": DAWN_ID}))
    matrix = ledfx.virtuals.set_effect(
        VirtualId("matrix"), "gradient", cfg({"gradient": DAWN})
    )
    ledfx.palette.gradients.update(DAWN_ID, value=DUSK)
    assert shown(bird).as_dict()["gradient"] == DUSK
    assert stored(bird)["gradient"] == DAWN_ID
    # A value is not a reference.
    assert shown(matrix).as_dict()["gradient"] == DAWN


def test_a_change_reaches_the_effect_under_a_temporary_one(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "gradient", cfg({"gradient": DAWN_ID}))
    bird = ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}), fallback=60)
    with pytest.raises(InUse) as refused:
        ledfx.palette.gradients.delete(DAWN_ID)
    assert refused.value.holder_id == BIRD
    ledfx.palette.gradients.update(DAWN_ID, value=DUSK)
    ledfx.virtuals.fire_fallback(BIRD)
    assert shown(bird).as_dict()["gradient"] == DUSK


def first_color(virtual: Virtual) -> list[float]:
    """What the running effect draws at the start of its gradient."""
    effect = virtual.active_effect
    assert isinstance(effect, GradientEffect)
    return effect.get_gradient_color(0).tolist()


def test_a_change_is_there_when_the_gradient_of_an_album_goes(
    ledfx: MagicMock,
) -> None:
    """The cover's gradient lies over the light's own, which stays in use."""
    ledfx.now_playing = MagicMock(spec=NowPlayingService)
    ledfx.now_playing.album_gradient_enabled.return_value = True
    playing = NowPlayingState(current_gradient=COVER)
    ledfx.now_playing.get_current.return_value = playing
    bird = ledfx.virtuals.set_effect(
        BIRD, "gradient", cfg({"gradient": DAWN_ID, "gradient_source": "album"})
    )
    assert first_color(bird) == [0, 255, 0]
    assert stored(bird)["gradient"] == DAWN_ID
    with pytest.raises(InUse) as refused:
        ledfx.palette.gradients.delete(DAWN_ID)
    assert refused.value.holder_id == BIRD

    ledfx.palette.gradients.update(DAWN_ID, value=DUSK)
    assert first_color(bird) == [0, 255, 0]
    playing.current_gradient = None
    assert first_color(bird) == [0, 0, 255]
    assert stored(bird)["gradient"] == DAWN_ID


def test_an_entry_that_only_the_end_of_a_temporary_effect_shows_is_in_use(
    ledfx: MagicMock,
) -> None:
    # A playlist's scene, say, starts effects that are not stored.
    ledfx.virtuals.set_effect(BIRD, "gradient", cfg({"gradient": DAWN_ID}), store=False)
    ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}), fallback=60)
    with pytest.raises(InUse) as refused:
        ledfx.palette.gradients.delete(DAWN_ID)
    assert refused.value.holder_id == BIRD


def test_the_name_of_a_built_in_gradient_is_stored_as_its_id(
    ledfx: MagicMock,
) -> None:
    bird = ledfx.virtuals.set_effect(BIRD, "gradient", cfg({"gradient": "Dancefloor"}))
    assert stored(bird)["gradient"] == LEDFX_GRADIENT_IDS["Dancefloor"]
    assert shown(bird).as_dict()["gradient"] == LEDFX_GRADIENTS["Dancefloor"]


def test_an_id_that_is_gone_draws_the_default_and_is_kept(ledfx: MagicMock) -> None:
    """From an imported scene or preset, or a config edited by hand. The id is
    kept, so the light is right again when the entry comes back."""
    bird = ledfx.virtuals.set_effect(BIRD, "gradient", cfg({"gradient": GONE}))
    model = ledfx.effects.get_class("gradient").config_model()
    default = model.model_validate({}).as_dict()["gradient"]
    assert shown(bird).as_dict()["gradient"] == default
    assert stored(bird)["gradient"] == GONE


def key_of_the_only(refused: ValidationError) -> str:
    [problem] = refused.errors()
    return field_error(problem).type


def test_an_api_write_must_name_an_entry_that_exists(ledfx: MagicMock) -> None:
    model = ledfx.effects.get_class("gradient").config_model()
    with pytest.raises(ValidationError) as refused:
        model.model_validate({"gradient": GONE}, context=RUNTIME_CONTEXT)
    assert key_of_the_only(refused.value) == "gradient_id_unknown"
    # An id of the other kind is no gradient.
    with pytest.raises(ValidationError) as refused:
        model.model_validate({"gradient": MINE}, context=RUNTIME_CONTEXT)
    assert key_of_the_only(refused.value) == "gradient_not_valid"


def test_a_client_that_knows_no_ids_cannot_send_one(ledfx: MagicMock) -> None:
    with pytest.raises(ValidationError) as refused:
        ledfx.effects.validate_plain_config("gradient", {"gradient": DAWN_ID})
    assert key_of_the_only(refused.value) == "gradient_not_valid"


def test_a_deleted_entry_leaves_its_value_in_the_history(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "gradient", cfg({"gradient": DAWN_ID}))
    bird = ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    ledfx.palette.gradients.delete(DAWN_ID)
    assert bird.entry.effects["gradient"].config["gradient"] == DAWN


def test_an_entry_a_light_or_a_scene_uses_stays(ledfx: MagicMock) -> None:
    ledfx.virtuals.set_effect(BIRD, "gradient", cfg({"gradient": DAWN_ID}))
    scene_id = ledfx.scenes.create(
        Scene.model_validate(
            {
                "name": "Evening",
                "virtuals": {
                    "dj bird": {"type": "gradient", "config": {"gradient": DAWN_ID}}
                },
            }
        )
    )
    with pytest.raises(Conflict) as refused:
        ledfx.palette.gradients.delete(DAWN_ID)
    message = refused.value.message
    assert message and message.values["users"] == '"dj bird", "Evening"'
    del ledfx.config.scenes[scene_id]
    ledfx.virtuals.clear_effect(BIRD)
    ledfx.palette.gradients.delete(DAWN_ID)


def test_a_scene_with_an_id_is_active_while_its_value_is_drawn(
    ledfx: MagicMock,
) -> None:
    ledfx.virtuals.set_effect(BIRD, "gradient", cfg({"gradient": DAWN_ID}))
    scene_id = ledfx.scenes.create(
        Scene(name="Evening", virtuals=ledfx.scenes.snapshot_virtuals())
    )
    assert ledfx.scenes.get(scene_id).virtuals[BIRD].config["gradient"] == DAWN_ID
    assert ledfx.scenes.is_active(scene_id)


def test_a_preset_with_an_id_matches_the_light_that_draws_its_value(
    ledfx: MagicMock,
) -> None:
    ledfx.virtuals.set_effect(BIRD, "gradient", cfg({"gradient": DAWN_ID}))
    preset_id = ledfx.presets.save_running_effect(BIRD, "Calm")
    preset = ledfx.config.user_presets["gradient"][preset_id]
    assert preset.config["gradient"] == DAWN_ID
    _, config = ledfx.virtuals.running_effect(BIRD)
    matching = ledfx.presets.matching("gradient", config.as_dict())
    assert matching is not None
    assert matching.id == preset_id


def test_a_saved_background_for_all_lights_stays_linked(ledfx: MagicMock) -> None:
    bird = ledfx.virtuals.set_effect(BIRD, "gradient", cfg({}))
    ledfx.virtuals.apply_global_config(GlobalEffectUpdate(background_color=MINE))
    assert stored(bird)["background_color"] == MINE
    assert shown(bird).as_dict()["background_color"] == "#010203"
    with refused_with(Invalid, "color_id_unknown"):
        ledfx.virtuals.apply_global_config(
            GlobalEffectUpdate(background_color=color_id(9))
        )


@pytest.mark.parametrize("sent", [DAWN_ID, "Dawn", " Dawn "])
def test_a_saved_gradient_for_all_lights_stays_linked(
    ledfx: MagicMock, sent: str
) -> None:
    bird = ledfx.virtuals.set_effect(BIRD, "gradient", cfg({}))
    ledfx.virtuals.apply_global_config(GlobalEffectUpdate(gradient=sent))
    assert stored(bird)["gradient"] == DAWN_ID
    assert shown(bird).as_dict()["gradient"] == DAWN


def test_a_color_given_beside_a_gradient_wins_over_the_sampled_one(
    ledfx: MagicMock,
) -> None:
    bird = ledfx.virtuals.set_effect(BIRD, "energy", cfg({}))
    update = GlobalEffectUpdate(gradient=DAWN_ID, background_color="#112233")
    ledfx.virtuals.apply_global_config(update)
    settings = shown(bird).as_dict()
    assert settings["background_color"] == "#112233"
    assert settings["color_lows"] == "#ff0000"
    assert settings["color_high"] == "#ffff00"


def test_energys_color_cycler_takes_the_users_own_colors(ledfx: MagicMock) -> None:
    bird = ledfx.virtuals.set_effect(BIRD, "energy", cfg({"color_cycler": True}))
    energy = bird.active_effect
    for _ in range(3):  # the lows, the mids and the highs in turn
        energy.beat_now = True
        energy.render()
    for color in (energy.lows_color, energy.mids_color, energy.high_color):
        assert tuple(color) == (1, 2, 3)
