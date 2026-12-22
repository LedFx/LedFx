"""v1 goldens for the presets of an effect type, and for saving a new one.

Recorded before the preset handlers moved onto the PresetManager; every
later change must keep these bytes, except where a commit re-records a
golden on purpose and says so. Regenerate with:

    LEDFX_UPDATE_GOLDENS=1 uv run pytest tests/v1_golden -q
"""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.api import RestEndpoint
from ledfx.api.preset_delete import PresetDeleteEndpoint
from ledfx.api.presets import PresetsEndpoint
from ledfx.api.virtual_presets import VirtualPresetsEndpoint
from ledfx.configuration.models import Preset
from tests.test_utilities.virtuals_core import enter_safe_mode, running_core
from tests.v1_golden.harness import (
    Raw,
    Step,
    build_app,
    check,
    golden_names,
    replay,
    updating,
)

ENDPOINTS: tuple[type[RestEndpoint], ...] = (
    PresetsEndpoint,
    PresetDeleteEndpoint,
    VirtualPresetsEndpoint,
)

BIRD_PRESETS = "/api/virtuals/dj%20bird/presets"
RAINBOW = "/api/effects/rainbow/presets"
SINGLE_COLOR = "/api/effects/single_color/presets"


def start_rainbow() -> Step:
    return (
        "PUT",
        BIRD_PRESETS,
        {"category": "ledfx_presets", "effect_id": "rainbow", "preset_id": "reset"},
    )


def rename(preset_id: object, name: object, category: object = "user_presets") -> Step:
    return (
        "PUT",
        RAINBOW,
        {"category": category, "preset_id": preset_id, "name": name},
    )


def delete(path: str, preset_id: object, category: object = "user_presets") -> Step:
    return ("DELETE", path, {"category": category, "preset_id": preset_id})


SCENARIOS: dict[str, list[Step]] = {
    # Built-in presets and the user's, with the settings that a preset leaves
    # out filled in. "reset", the effect's defaults, is every type's first.
    "read": [
        ("GET", RAINBOW, None),
        ("GET", SINGLE_COLOR, None),
        ("GET", "/api/effects/rain/presets", None),
        ("GET", "/api/effects/spotlight/presets", None),
        # Types with no built-in preset but "reset".
        ("GET", "/api/effects/metro/presets", None),
        ("GET", "/api/effects/random_flash/presets", None),
        ("GET", "/api/effects/nosuchtype/presets", None),
        # The same answer the second time.
        ("GET", SINGLE_COLOR, None),
    ],
    "safe_mode": [
        ("POST", BIRD_PRESETS, {"name": "My Rainbow"}),
        rename("slow", "Very Slow"),
        delete(RAINBOW, "slow"),
        ("DELETE", f"{RAINBOW}/slow", None),
        ("GET", RAINBOW, None),
    ],
    # POST saves the running effect's settings as a user preset.
    "create": [
        ("POST", BIRD_PRESETS, {"name": "My Rainbow"}),
        start_rainbow(),
        ("POST", BIRD_PRESETS, {"name": "My Rainbow"}),
        ("GET", RAINBOW, None),
        # The same name again replaces the preset of that id.
        ("POST", BIRD_PRESETS, {"name": "my rainbow"}),
        ("GET", RAINBOW, None),
        ("POST", BIRD_PRESETS, {"name": 5}),
        ("POST", BIRD_PRESETS, {}),
        ("POST", BIRD_PRESETS, Raw("{not json")),
        ("POST", "/api/virtuals/ghost/presets", {"name": "Ghost"}),
        ("GET", RAINBOW, None),
    ],
    "rename": [
        rename("slow", "Very Slow"),
        ("GET", RAINBOW, None),
        ("PUT", RAINBOW, {"preset_id": "slow", "name": "X"}),
        ("PUT", RAINBOW, {"category": "user_presets", "name": "X"}),
        ("PUT", RAINBOW, {"category": "user_presets", "preset_id": "slow"}),
        rename(5, "X"),
        rename("slow", 5),
        rename("slow", "X", "elsewhere"),
        rename("reset", "X", "ledfx_presets"),
        ("PUT", "/api/effects/nosuchtype/presets", rename("slow", "X")[2]),
        rename("no-such-preset", "X"),
        # Another rainbow preset's name, ignoring case and spaces.
        rename("slow", " FAST"),
        ("PUT", SINGLE_COLOR, rename("slow", "X")[2]),
        ("PUT", RAINBOW, Raw("{not json")),
        ("GET", RAINBOW, None),
    ],
    "delete": [
        delete(RAINBOW, "slow"),
        ("GET", RAINBOW, None),
        delete(RAINBOW, "slow"),
        # Deleting an effect's last preset keeps its (empty) entry.
        delete(RAINBOW, "fast"),
        delete(RAINBOW, "fast"),
        ("GET", RAINBOW, None),
        delete("/api/effects/scroll/presets", "any"),
        ("DELETE", RAINBOW, {"preset_id": "slow"}),
        delete(SINGLE_COLOR, "red", "elsewhere"),
        delete(SINGLE_COLOR, "reset", "ledfx_presets"),
        delete("/api/effects/nosuchtype/presets", "red"),
        delete(SINGLE_COLOR, 5),
        ("DELETE", SINGLE_COLOR, {"category": "user_presets"}),
        ("DELETE", SINGLE_COLOR, Raw("{not json")),
        ("GET", SINGLE_COLOR, None),
    ],
    "delete_by_id": [
        ("DELETE", f"{SINGLE_COLOR}/red", None),
        ("GET", SINGLE_COLOR, None),
        ("DELETE", f"{SINGLE_COLOR}/red", None),
        ("DELETE", "/api/effects/scroll/presets/red", None),
        ("DELETE", "/api/effects/nosuchtype/presets/red", None),
        ("DELETE", f"{RAINBOW}/slow", None),
        ("DELETE", f"{RAINBOW}/fast", None),
        ("DELETE", f"{RAINBOW}/fast", None),
        ("GET", RAINBOW, None),
    ],
}


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


@pytest.mark.parametrize("name", sorted(SCENARIOS))
async def test_v1_presets_are_unchanged(name: str, ledfx: MagicMock) -> None:
    ledfx.config.user_presets["rainbow"] = {
        "slow": Preset(name="Slow", config={"speed": 0.5}),
        "fast": Preset(name="Fast", config={"speed": 4.0}),
    }
    ledfx.config.user_presets["single_color"] = {
        "red": Preset(name="Red", config={"color": "#ff0000"}),
    }
    if name == "safe_mode":
        # Start from a running effect, then lock the config.
        ledfx.virtuals.set_effect("dj bird", "rainbow", None)
        enter_safe_mode(ledfx)
    records = await replay(build_app(ledfx, ENDPOINTS), SCENARIOS[name])
    check("presets", name, records)


def test_every_golden_has_a_scenario() -> None:
    if not updating():
        assert golden_names("presets") == set(SCENARIOS)
