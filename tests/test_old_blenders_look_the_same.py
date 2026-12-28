"""A Blender whose lights without LEDs moved into it draws what it drew with them.

Each effect runs once on such a light, which the Blender shows, and once in the Blender
itself, as the step of the migration (blender_parts) stores it."""

import random
from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx.configuration.fields import VirtualId
from ledfx.configuration.migrations.blender_parts import (
    CAN_BE_PARTS,
    give_blenders_parts,
)
from ledfx.configuration.migrations.leftover_blender_lights import (
    take_in_leftover_lights,
)
from ledfx.configuration.migrations.report import MigrationReport
from ledfx.configuration.models import VirtualEntry
from ledfx.effects import Effect, clone
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.frontend import FrontendEffect
from ledfx.effects.temporal import TemporalEffect
from ledfx.effects.utils.image_asset import (
    FrameRecipe,
    ImageAsset,
    ImageAssetOwner,
    load_image,
)
from ledfx.virtuals import Virtual
from tests.test_every_effect_at_two_frame_rates import Clock, SameEachTime, music
from tests.test_on_demand_analysis import Player
from tests.test_utilities.virtuals_core import FakeDevice, running_core

Raw = dict[str, object]
LIGHT, HELPER = VirtualId("vrt_light"), VirtualId("vrt_helper")
SOURCE = VirtualId("dj bird")  # of the core
# What an effect needs to show something, or to show it as people use it.
SETTINGS: dict[str, Raw] = {
    "gifplayer": {"image_location": "builtin://moonman.gif"},
    "imagespin": {"image_source": "builtin://skull.gif"},
    "keybeat2d": {"image_location": "builtin://catfixed.gif"},
    "radial": {"source_virtual": SOURCE},
    "random_flash": {"hit_probability_per_sec": 1.0, "speed": 10.0},
}
LEDS, ROWS = 64, 4
FRAMES = 90
Pixels = NDArray[np.floating]


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    for core in running_core(monkeypatch):
        core.drawing.stop(1)
        core.devices._objects["dummy"] = FakeDevice(core, "dummy", LEDS)
        core.virtuals.destroy(VirtualId("matrix"))
        monkeypatch.setattr(type(core.audio_service), "min_volume", 0.2)
        monkeypatch.setattr(ImageAsset, "request", load_at_once)
        monkeypatch.setattr(clone.mss, "mss", Screen)
        yield core


def load_at_once(
    asset: ImageAsset,
    owner: ImageAssetOwner,
    location: str,
    frame_recipe: FrameRecipe | None = None,
) -> None:
    if asset._held is None:
        config_dir = asset._ledfx.config_dir
        asset._held = load_image(
            location, asset._fallback_path, config_dir, frame_recipe
        )
        owner.image_loaded(asset._held)


def picture(number: int, rows: int, columns: int, channels: int) -> NDArray[np.uint8]:
    """Another one for each number."""
    values = np.arange(rows * columns * channels) * 37 + number * 11
    return (values % 256).astype(np.uint8).reshape(rows, columns, channels)


class Screen:
    """The screen of the computer, for Clone. Another picture each time."""

    monitors = ({"top": 0, "left": 0},) * 2

    def __init__(self) -> None:
        self.grabbed = 0

    def grab(self, part: dict[str, int]) -> SimpleNamespace:
        self.grabbed += 1
        rows, columns = part["height"], part["width"]
        bgra = picture(self.grabbed, rows, columns, 4).tobytes()
        return SimpleNamespace(size=(columns, rows), bgra=bgra)

    def close(self) -> None:
        pass


def stored(
    effect_type: str, settings: Raw, helper: Raw | None = None, light: Raw | None = None
) -> Raw:
    """A config with a Blender that shows the effect on another light as its
    foreground."""
    at_once = {"rows": ROWS, "transition_time": 0}
    plain = {"mask": "", "background": ""}
    blender: Raw = {
        "type": "blender",
        "config": {**plain, "foreground": HELPER},
        "parts": {
            "mask": {"type": "single_color", "config": {"color": "#ffffff"}},
            "background": {"type": "single_color", "config": {"color": "#000000"}},
        },
    }
    return {
        "devices": [
            {"id": "matrix", "type": "ddp", "config": {}},
            {"id": "dummy", "type": "dummy", "config": {}},
        ],
        "virtuals": [
            {
                "id": HELPER,
                "config": {
                    "name": "Matrix-foreground",
                    "icon_name": "mdi:star",
                    **at_once,
                    **(helper or {}),
                },
                "segments": [["dummy", 0, LEDS - 1, False]],
                "is_device": "dummy",
                "effect": {"type": effect_type, "config": settings},
            },
            {
                "id": LIGHT,
                "config": {"name": "Matrix", **at_once, **(light or {})},
                "segments": [["matrix", 0, LEDS - 1, False]],
                "is_device": "matrix",
                "effect": blender,
            },
        ],
    }


def frames(ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch, raw: Raw) -> Pixels:
    """What the light with the Blender sends, frame by frame. The same chance, sound
    and clock each time."""
    monkeypatch.setattr(np.random, "RandomState", SameEachTime)
    generator = np.random.default_rng
    monkeypatch.setattr(np.random, "default_rng", lambda _seed=None: generator(0))
    clock = Clock(monkeypatch)
    monkeypatch.setattr(ledfx.audio_service, "tempo_bpm", lambda: 100 + clock.now % 50)
    player = Player()
    monkeypatch.setattr(player.source, "volume", player.volume)
    monkeypatch.setattr(player.source, "_audio_stream_active", True, raising=False)
    ledfx.audio = player.source
    np.random.seed(0)
    random.seed(0)
    lights = load(ledfx, raw)
    effects = [
        effect
        for light in lights
        if light.active_effect is not None
        for effect in (light.active_effect, *light.active_effect.parts.values())
    ]
    for effect in effects:
        if isinstance(effect, AudioReactiveEffect):
            effect.audio = player.source
    np.random.seed(0)
    random.seed(0)
    source = ledfx.virtuals.get_or_raise(SOURCE)
    shown = []
    for number, block in enumerate(music()[:FRAMES]):
        clock.now += 1 / 60
        source.assembled_frame = picture(number, 1, 16, 3)[0].astype(float)
        player.play(block, level=float(np.abs(block).max()))
        for effect in effects:
            if isinstance(effect, FrontendEffect):
                effect._incoming_pixels = picture(number, 8, 16, 3)
            hear_and_step(effect)
        for light in lights:
            light.assembled_frame = light.assemble_frame()
        shown.append(lights[-1].assembled_frame)
    monkeypatch.setattr(np.random, "default_rng", generator)
    for light in lights:
        ledfx.virtuals.destroy(light.id)
    return np.array(shown)


def load(ledfx: MagicMock, raw: Raw) -> list[Virtual]:
    entries = raw["virtuals"]
    assert isinstance(entries, list)
    models = [VirtualEntry.model_validate(entry) for entry in entries]
    ledfx.config.virtuals[:] = models
    ledfx.virtuals.create_from_config(models)
    return [ledfx.virtuals.get_or_raise(VirtualId(entry.id)) for entry in models]


def hear_and_step(effect: Effect) -> None:
    if not effect.is_active:
        return
    if isinstance(effect, AudioReactiveEffect):
        effect._audio_data_updated()
    if isinstance(effect, TemporalEffect):
        effect.step()


def both(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch, raw: Raw
) -> tuple[Pixels, Pixels]:
    """With "Another light" as the part, and with the effect itself."""
    # A set of pads uses the light, so it stays.
    pads: Raw = {"venues": {"pads": {"virtual_ids": [HELPER]}}}
    stays = give_blenders_parts(raw | pads, MigrationReport())
    moves = give_blenders_parts(raw, MigrationReport())
    assert (lights_in(stays), lights_in(moves)) == ([HELPER, LIGHT], [LIGHT])
    return frames(ledfx, monkeypatch, stays), frames(ledfx, monkeypatch, moves)


def lights_in(raw: Raw) -> list[str]:
    lights = raw["virtuals"]
    assert isinstance(lights, list)
    return [light["id"] for light in lights]


@pytest.mark.parametrize("effect_type", sorted(CAN_BE_PARTS))
def test_an_effect_looks_the_same(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch, effect_type: str
) -> None:
    raw = stored(effect_type, SETTINGS.get(effect_type, {}))
    before, after = both(ledfx, monkeypatch, raw)
    assert before.any()
    np.testing.assert_array_equal(before, after)


GRADIENT = {"gradient": "linear-gradient(90deg, #000000 0%, #ff8040 100%)"}


@pytest.mark.parametrize("grouping", [1, 4])
@pytest.mark.parametrize("light", [{}, {"rotate": 1}])
@pytest.mark.parametrize("helper", [{}, {"rotate": 3}])
@pytest.mark.parametrize(
    ("effect_type", "settings"),
    [
        (
            "gradient",
            {
                **GRADIENT,
                "flip": True,
                "mirror": True,
                "blur": 3.0,
                "brightness": 0.7,
                "background_color": "#101010",
            },
        ),
        ("texter2d", {"text": "LedFx", "rotate": 1, "brightness": 0.7}),
        ("equalizer2d", {}),
    ],
)
def test_a_light_that_was_set_looks_the_same(
    ledfx: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    effect_type: str,
    settings: Raw,
    helper: Raw,
    light: Raw,
    grouping: int,
) -> None:
    grouped = {"grouping": grouping}
    raw = stored(effect_type, settings, {**helper, **grouped}, {**light, **grouped})
    before, after = both(ledfx, monkeypatch, raw)
    np.testing.assert_allclose(before, after, atol=1)


def test_a_dimmed_light_looks_the_same(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its brightness doesn't count for a 2D effect in a Blender."""
    raw = stored("equalizer2d", {}, {"max_brightness": 0.5})
    before, after = both(ledfx, monkeypatch, raw)
    assert before.any()
    np.testing.assert_array_equal(before, after)


@pytest.mark.parametrize(
    ("effect_type", "settings"),
    [
        ("energy", {}),
        ("scroll", {}),
        ("gradient", {**GRADIENT, "blur": 3.0, "brightness": 0.7, "mirror": True}),
        ("fire", {}),
    ],
)
def test_the_next_step_keeps_the_brightness_of_a_light(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch, effect_type: str, settings: Raw
) -> None:
    """leftover_blender_lights: it is the brightness of the effect then."""
    raw = stored(effect_type, settings, {"max_brightness": 0.5})
    stays = give_blenders_parts(raw, MigrationReport())
    moves = take_in_leftover_lights(stays, MigrationReport())
    assert (lights_in(stays), lights_in(moves)) == ([HELPER, LIGHT], [LIGHT])
    before = frames(ledfx, monkeypatch, stays)
    after = frames(ledfx, monkeypatch, moves)
    assert before.any()
    np.testing.assert_allclose(before, after, atol=1)
