"""The layers of an effect that people build can do what a Blender does: the same three
effects, one of them as a mask, give the same frames to the last bit."""

import random
from collections.abc import Callable, Iterator, Mapping
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx.configuration.models import EffectPart, replace_model
from ledfx.effect_builder.description import read_description
from ledfx.effect_builder.effect import BuiltEffect
from ledfx.effect_builder.version import version_of
from ledfx.effects import Effect, EffectRegistry, is_usable_as_layer
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.blender import Blender
from ledfx.effects.temporal import TemporalEffect
from ledfx.effects.twod import Twod
from ledfx.virtuals import Virtual
from tests.test_every_effect_at_two_frame_rates import (
    BLOCKS_A_SECOND,
    Clock,
    SameEachTime,
    music,
)
from tests.test_on_demand_analysis import Player
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import (
    FakeDevice,
    add_virtual,
    running_core,
)

Frames = NDArray[np.floating]
Json = dict[str, object]

PARTS = ("mask", "foreground", "background")
GRADIENT = {"gradient": "linear-gradient(90deg, #000000 0%, #ff8040 50%, #ffffff 100%)"}
USUAL = {
    "mask": EffectPart(type="gradient", config=GRADIENT),
    "foreground": EffectPart(type="noise2d"),
    "background": EffectPart(type="rainbow"),
}
# At 60 a second.
FRAMES = 24


def effect_types() -> list[str]:
    registry = EffectRegistry(fake_ledfx())
    return sorted(
        effect_type
        for effect_type, effect_class in registry.classes().items()
        if is_usable_as_layer(effect_class)
    )


def matrix_effects() -> list[str]:
    classes = EffectRegistry(fake_ledfx()).classes()
    return [name for name in effect_types() if issubclass(classes[name], Twod)]


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    for core in running_core(monkeypatch):
        core.drawing.stop(
            1
        )  # the test takes the steps of those that have their own pace
        yield core


@pytest.fixture(autouse=True)
def same_chance(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each effect has dice of its own, and the same ones in both, so that it doesn't
    count what is drawn before it."""
    new_part, new_rng = EffectRegistry.new_part, np.random.default_rng

    def with_own_dice(registry: EffectRegistry, part: EffectPart) -> Effect:
        random.seed(0)
        np.random.seed(0)
        effect = new_part(registry, part)
        dice = random.getstate(), np.random.get_state()

        def rolling(method: Callable[..., object]) -> Callable[..., object]:
            def call(*args: object) -> object:
                nonlocal dice
                of_others = random.getstate(), np.random.get_state()
                random.setstate(dice[0])
                np.random.set_state(dice[1])
                try:
                    return method(*args)
                finally:
                    dice = random.getstate(), np.random.get_state()
                    random.setstate(of_others[0])
                    np.random.set_state(of_others[1])

            return call

        for name in ("activate", "_render", "step", "_audio_data_updated"):
            if hasattr(effect, name):
                monkeypatch.setattr(effect, name, rolling(getattr(effect, name)))
        return effect

    monkeypatch.setattr(EffectRegistry, "new_part", with_own_dice)
    monkeypatch.setattr(np.random, "default_rng", lambda seed=None: new_rng(0))
    monkeypatch.setattr(np.random, "RandomState", SameEachTime)


def _light(ledfx: MagicMock, rows: int, columns: int, rotate: int = 0) -> Virtual:
    pixels = rows * columns
    ledfx.devices._objects["wall"] = FakeDevice(ledfx, "wall", pixels)
    segments: list[list[object]] = [["wall", 0, pixels - 1, False]]
    light = add_virtual(ledfx, "wall", "Wall", segments, is_device="wall")
    light.replace_config(replace_model(light.config, rows=rows, rotate=rotate))
    return light


def _blender(
    ledfx: MagicMock,
    light: Virtual,
    parts: Mapping[str, EffectPart],
    settings: Mapping[str, object],
) -> Blender:
    blender = Blender(ledfx, settings)
    for name, part in parts.items():
        blender.put_part(name, ledfx.effects.new_part(part))
    blender.activate(light)
    return blender


def _as_layers(
    ledfx: MagicMock,
    light: Virtual,
    parts: Mapping[str, EffectPart],
    settings: Mapping[str, object],
) -> BuiltEffect:
    nodes: list[Json] = [
        {"id": name, "type": "effect", "params": {"effect": part.model_dump()}}
        for name, part in parts.items()
    ]
    above: Json = {"below": "lowest", "image": "foreground", "mask": "mask"}
    nodes += [
        {"id": "lowest", "type": "layer", "inputs": {"image": "background"}},
        {"id": "top", "type": "layer", "inputs": above, "params": dict(settings)},
    ]
    description = read_description(
        {"version": 1, "nodes": nodes, "output": "top"}, ledfx.effects.settings_of_layer
    )
    layers = BuiltEffect(ledfx, {}, version_of(description, ledfx.palette))
    layers.activate(light)
    return layers


def _film(
    ledfx: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    clock: Clock,
    *effects: tuple[Effect, Mapping[str, Effect]],
) -> list[Frames]:
    """What each effect shows, side by side: with one clock and one song. Each comes with
    the effects that run in it."""
    start = clock.now
    monkeypatch.setattr(ledfx.audio_service, "tempo_bpm", lambda: 120.0)
    monkeypatch.setattr(type(ledfx.audio_service), "min_volume", 0.2)
    player = Player()
    monkeypatch.setattr(player.source, "volume", player.volume)
    monkeypatch.setattr(player.source, "_audio_stream_active", True, raising=False)
    running = [one for _effect, parts in effects for one in parts.values()]
    for one in running:
        if isinstance(one, AudioReactiveEffect):
            one.audio = player.source
    shown: list[list[NDArray[np.floating]]] = [[] for _ in effects]
    for number, block in enumerate(music()[:FRAMES], start=1):
        clock.now = start + number / BLOCKS_A_SECOND
        player.play(block, level=float(np.abs(block).max()))
        for one in running:
            if isinstance(one, AudioReactiveEffect):
                one._audio_data_updated()
            if isinstance(one, TemporalEffect) and number % 2:
                one.step()
        for (effect, _parts), frames in zip(effects, shown, strict=True):
            effect._render()
            pixels = effect.get_pixels()
            assert pixels is not None
            frames.append(np.clip(pixels, 0, 255))
    player.source._invalidate_caches()
    for effect, _parts in effects:
        effect._deactivate()
    return [np.array(frames) for frames in shown]


def _assert_same(
    ledfx: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    light: Virtual,
    parts: Mapping[str, EffectPart],
    settings: Mapping[str, object],
    in_layers: Mapping[str, EffectPart] | None = None,
) -> Frames:
    """in_layers: the effects as layers, if they have other settings there."""
    clock = Clock(monkeypatch)  # before they start: each remembers when it did
    blender = _blender(ledfx, light, parts, settings)
    layers = _as_layers(ledfx, light, in_layers or parts, settings)
    of_blender, of_layers = _film(
        ledfx,
        monkeypatch,
        clock,
        (blender, blender.parts),
        (layers, layers.whole_effects),
    )
    np.testing.assert_array_equal(of_layers, of_blender)
    return of_layers


@pytest.mark.parametrize("place", PARTS)
@pytest.mark.parametrize("effect_type", effect_types())
def test_every_effect_in_every_place(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch, effect_type: str, place: str
) -> None:
    parts = {**USUAL, place: EffectPart(type=effect_type)}
    _assert_same(ledfx, monkeypatch, _light(ledfx, 16, 24), parts, {})


@pytest.mark.parametrize(
    "settings",
    [
        {"invert_mask": True},
        # Of these 255 * (1 - 0.8) is a little less than 51.
        {"mask_cutoff": 0.8},
        {"mask_cutoff": 0.5},
        {"mask_cutoff": 0.9, "invert_mask": True},
        {"mask_cutoff": 0.01},
    ],
    ids=str,
)
@pytest.mark.parametrize(
    ("rows", "columns", "rotate"),
    [(1, 300, 0), (64, 64, 0), (16, 24, 1), (16, 24, 2), (16, 24, 3), (7, 9, 1)],
)
def test_every_setting_of_the_mask_on_every_shape(
    ledfx: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    settings: Json,
    rows: int,
    columns: int,
    rotate: int,
) -> None:
    light = _light(ledfx, rows, columns, rotate)
    parts = {**USUAL, "background": EffectPart(type="plasma2d")}
    frames = _assert_same(ledfx, monkeypatch, light, parts, settings)
    assert frames.any()


@pytest.mark.parametrize("place", PARTS)
@pytest.mark.parametrize("mode", ["additive", "overwrite"])
@pytest.mark.parametrize("effect_type", matrix_effects())
def test_a_background_that_a_blender_left_out_is_black_in_a_layer(
    ledfx: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    effect_type: str,
    mode: str,
    place: str,
) -> None:
    """As the page turns a Blender into layers: ui/src/lib/builder/from-blender.ts."""
    config = {"background_color": "#402010", "background_mode": mode}
    # Waterfall draws it itself, so a Blender shows it.
    is_left_out = mode == "additive" and effect_type != "waterfall2d"
    black = {**config, "background_color": "#000000"} if is_left_out else config
    parts = {**USUAL, place: EffectPart(type=effect_type, config=config)}
    in_layers = {**USUAL, place: EffectPart(type=effect_type, config=black)}
    light = _light(ledfx, 16, 24)
    _assert_same(ledfx, monkeypatch, light, parts, {}, in_layers)
