"""v1 goldens for the scenes family.

Recorded before the SceneManager moved onto the VirtualManager; every later change
must keep these bytes, except where a commit re-records a golden on purpose
and says so. Regenerate with:

    LEDFX_UPDATE_GOLDENS=1 uv run pytest tests/v1_golden -q
"""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.api import RestEndpoint
from ledfx.api.config import ConfigEndpoint
from ledfx.api.scenes import ScenesEndpoint
from ledfx.api.scenes_id import SceneEndpoint
from ledfx.api.virtual import VirtualEndpoint
from ledfx.configuration.models import Preset, Scene
from ledfx.playlists import PlaylistManager
from ledfx.scenes import SceneManager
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
    ScenesEndpoint,
    SceneEndpoint,
    VirtualEndpoint,
    ConfigEndpoint,
)

S = "/api/scenes"
BIRD = "/api/virtuals/dj%20bird"
RED = {"color": "#ff0000"}


def put(scene_id: str, action: str) -> Step:
    return ("PUT", S, {"id": scene_id, "action": action})


SCENE_CONFIGS: dict[str, dict[str, object]] = {
    "plain": {
        "name": "Plain",
        "virtuals": {
            "dj bird": {"type": "singleColor", "config": RED},
            "matrix": {"type": "rainbow", "config": {}},
        },
    },
    # The first entry of every list below is refused by the empty virtual
    # (no segments); the others must still be applied.
    "refused": {
        "name": "Refused",
        "virtuals": {
            "empty": {"type": "singleColor", "config": RED},
            "dj bird": {"type": "singleColor", "config": RED},
            "matrix": {"type": "rainbow", "config": {}},
        },
    },
    "ghost": {
        "name": "Ghost",
        "virtuals": {
            "ghost": {"type": "singleColor", "config": RED},
            "dj bird": {"type": "singleColor", "config": RED},
        },
    },
    "presets": {
        "name": "Presets",
        "virtuals": {
            "dj bird": {"type": "singleColor", "preset": "black"},
            "matrix": {"type": "rainbow", "preset": "no-such-preset"},
        },
    },
    "actions": {
        "name": "Actions",
        "virtuals": {
            "dj bird": {"action": "forceblack"},
            "matrix": {"action": "ignore"},
            "mirror": {"action": "stop"},
        },
    },
    "stopper": {
        "name": "Stopper",
        "virtuals": {"dj bird": {"action": "stop"}, "matrix": {}},
    },
}

# An unregistered type and a config its model refuses: both are skipped.
BAD_ENTRIES: dict[str, object] = {
    "name": "Bad entries",
    "virtuals": {
        "mirror": {"type": "nosuchtype", "config": {}},
        "matrix": {"type": "rainbow", "config": {"speed": "x"}},
        "dj bird": {"type": "singleColor", "config": RED},
    },
}

GONE_TYPE: dict[str, object] = {
    "name": "Gone",
    "virtuals": {"dj bird": {"type": "nosuchtype", "config": {"speed": 1}}},
}

# A user preset is compared as it is stored, and so is the scene's entry: neither
# gets the defaults of the settings it leaves out.
PRESETS_OF_RAINBOW = {
    "partial": Preset(name="Partial", config={"speed": 0.25}),
    "blurred": Preset(name="Blurred", config={"blur": 3.0, "speed": 0.5}),
}
MATCHED_SCENES: dict[str, dict[str, object]] = {
    "partial": {
        "name": "Partial",
        "virtuals": {
            "dj bird": {"type": "rainbow", "config": {"speed": 0.25}},
            "matrix": {"type": "rainbow", "config": {"speed": 0.5, "blur": 3.0}},
            "mirror": {"type": "rainbow", "config": {"speed": 0.5}},
            "empty": {"type": "singleColor", "config": {"color": "#000000"}},
        },
    },
    "filled": {
        "name": "Filled",
        "virtuals": {"dj bird": {"type": "rainbow", "config": {}}},
    },
}

SCENARIOS: dict[str, list[Step]] = {
    "activate": [
        ("GET", S, None),
        put("plain", "activate"),
        ("GET", BIRD, None),
        ("GET", f"{S}/plain", None),
        put("plain", "deactivate"),
        ("GET", BIRD, None),
        ("GET", f"{S}/plain", None),
        put("plain", "activate"),
        put("stopper", "activate"),
        ("GET", BIRD, None),
        put("actions", "activate"),
        ("GET", BIRD, None),
        ("GET", S, None),
    ],
    # A virtual with no segments refuses its entry.
    "refused": [
        put("refused", "activate"),
        ("GET", BIRD, None),
        ("GET", "/api/virtuals/matrix", None),
        ("GET", f"{S}/refused", None),
        put("refused", "deactivate"),
        ("GET", BIRD, None),
    ],
    # The scene's action for matrix is "ignore", or an empty entry in "stopper".
    "deactivate_ignored": [
        put("plain", "activate"),
        put("actions", "deactivate"),
        ("GET", BIRD, None),
        ("GET", "/api/virtuals/matrix", None),
        put("plain", "activate"),
        put("stopper", "deactivate"),
        ("GET", BIRD, None),
        ("GET", "/api/virtuals/matrix", None),
    ],
    "unknown_virtual": [
        put("ghost", "activate"),
        ("GET", BIRD, None),
        put("ghost", "deactivate"),
        put("nothere", "activate"),
        put("nothere", "deactivate"),
    ],
    "presets": [
        put("presets", "activate"),
        ("GET", BIRD, None),
        ("GET", "/api/virtuals/matrix", None),
        ("GET", f"{S}/presets", None),
    ],
    # An entry shows the first preset that has its settings, built-in ones first.
    "matched_presets": [
        ("GET", f"{S}/partial", None),
        ("GET", f"{S}/filled", None),
        # A snapshot holds every setting of what "presets" starts.
        put("presets", "activate"),
        ("POST", S, {"id": "plain", "snapshot": True}),
        ("GET", f"{S}/plain", None),
        ("GET", S, None),
    ],
    # An entry whose effect type is no longer registered, with stored settings.
    "gone_type": [
        ("GET", f"{S}/gone", None),
        ("GET", S, None),
    ],
    "bad_entries": [
        put("bad-entries", "activate"),
        ("GET", BIRD, None),
        ("GET", "/api/virtuals/matrix", None),
        ("GET", "/api/virtuals/mirror", None),
    ],
    # A virtual that is switched off keeps its effect, but doesn't show it: it
    # matches the scene that stops it, not the one that starts that effect.
    "switched_off": [
        put("plain", "activate"),
        ("GET", f"{S}/stopper", None),
        ("PUT", BIRD, {"active": False}),
        ("GET", f"{S}/stopper", None),
        ("GET", f"{S}/plain", None),
        ("PUT", BIRD, {"active": True}),
        ("GET", f"{S}/stopper", None),
    ],
    # What /api/config stores after a scene stops or deactivates an effect.
    "stored_effect": [
        put("plain", "activate"),
        ("GET", "/api/config", None),
        put("plain", "deactivate"),
        ("GET", "/api/config", None),
        put("plain", "activate"),
        put("stopper", "activate"),
        ("GET", "/api/config", None),
    ],
    # POST without an id creates a scene, under a new id made from its name.
    "create": [
        (
            "POST",
            S,
            {
                "name": "Fresh",
                "virtuals": {
                    "dj bird": {"type": "singleColor", "config": RED},
                    "matrix": {"action": "stop"},
                    # A preset without a type is dropped; a non-object entry
                    # is skipped.
                    "mirror": {"action": "activate", "preset": "black"},
                    "empty": "not an object",
                },
            },
        ),
        ("GET", f"{S}/fresh", None),
        # No virtuals: a snapshot of what every virtual runs now.
        put("plain", "activate"),
        # "Fresh!" and "Fresh?" are new names that give the id of "Fresh".
        ("POST", S, {"name": "Fresh!"}),
        ("GET", f"{S}/fresh-1", None),
        # snapshot wins over the virtuals sent with it.
        (
            "POST",
            S,
            {"name": "Fresh?", "snapshot": True, "virtuals": {"matrix": {}}},
        ),
        (
            "POST",
            S,
            {
                "name": "Dressed up!",
                "virtuals": {},
                "scene_image": "image.png",
                "scene_tags": "a,b",
                "scene_puturl": "http://example.invalid/hook",
                "scene_payload": "{}",
                "scene_midiactivate": "note 60",
            },
        ),
        ("GET", f"{S}/dressed-up", None),
    ],
    "create_refused": [
        ("POST", S, {"virtuals": {}}),
        ("POST", S, {"name": ""}),
        ("POST", S, {"name": 5}),
        ("POST", S, {"id": 5, "name": "Five"}),
        ("POST", S, {"name": "List", "virtuals": []}),
        ("POST", S, Raw("{not json")),
        ("POST", S, {"name": "Bad action", "virtuals": {"dj bird": {"action": 5}}}),
        ("POST", S, {"name": "Bad tags", "virtuals": {}, "scene_tags": 5}),
        # A name another scene has, ignoring case and surrounding spaces.
        ("POST", S, {"name": " plain ", "virtuals": {}}),
        ("GET", S, None),
    ],
    # POST with an id updates that scene: only the fields it sends change.
    "update": [
        ("POST", S, {"id": "plain", "name": "Plain Two"}),
        ("GET", f"{S}/plain", None),
        ("POST", S, {"id": "plain", "virtuals": {"matrix": {"action": "ignore"}}}),
        ("GET", f"{S}/plain", None),
        (
            "POST",
            S,
            {
                "id": "plain",
                "scene_image": "image.png",
                "scene_tags": "x",
                "scene_puturl": "http://example.invalid/hook",
                "scene_payload": "{}",
                "scene_midiactivate": "note 61",
            },
        ),
        put("stopper", "activate"),
        ("POST", S, {"id": "plain", "snapshot": True}),
        ("GET", f"{S}/plain", None),
        ("POST", S, {"id": "nothere", "name": "Nothere"}),
        ("POST", S, {"id": "plain", "name": "stopper"}),
        ("POST", S, {"id": "plain", "scene_tags": 5}),
        ("GET", f"{S}/plain", None),
    ],
    "rename": [
        ("PUT", S, {"id": "plain", "action": "rename", "name": "Renamed"}),
        ("GET", f"{S}/plain", None),
        ("PUT", S, {"id": "plain", "action": "rename"}),
        ("PUT", S, {"id": "plain", "action": "rename", "name": 5}),
        ("PUT", S, {"id": "nothere", "action": "rename", "name": "X"}),
        ("PUT", S, {"id": "plain", "action": "rename", "name": "STOPPER"}),
        ("GET", f"{S}/plain", None),
    ],
    "delete": [
        ("DELETE", S, {"id": "plain"}),
        ("DELETE", S, {"id": "plain"}),
        ("DELETE", S, {"id": "refused"}),
        ("DELETE", S, {}),
        ("DELETE", S, {"id": 5}),
        ("DELETE", S, Raw("{not json")),
        ("DELETE", f"{S}/stopper", None),
        ("DELETE", f"{S}/stopper", None),
        ("DELETE", f"{S}/actions", None),
        ("GET", S, None),
    ],
    # A scene is found by its id exactly as given: its name is not its id,
    # even when the id was made from it.
    "by_name": [
        ("GET", f"{S}/Plain", None),
        put("Plain", "activate"),
        put("Plain", "deactivate"),
        ("PUT", S, {"id": "Plain", "action": "activate_in", "ms": 5}),
        ("PUT", S, {"id": "Plain", "action": "rename", "name": "Renamed"}),
        ("POST", S, {"id": "Plain", "name": "Renamed"}),
        ("DELETE", S, {"id": "Plain"}),
        ("DELETE", f"{S}/Plain", None),
        ("GET", f"{S}/plain", None),
    ],
    "safe_mode": [
        put("plain", "activate"),
        ("GET", BIRD, None),
        put("plain", "deactivate"),
        put("stopper", "activate"),
        ("PUT", S, {"id": "plain", "action": "activate_in", "ms": 5}),
        ("GET", BIRD, None),
        ("GET", S, None),
    ],
}


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


@pytest.mark.parametrize("name", sorted(SCENARIOS))
async def test_v1_scenes_family_is_unchanged(
    name: str, ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledfx.scenes = SceneManager(ledfx)
    ledfx.playlists = PlaylistManager(ledfx)
    for scene_id, config in SCENE_CONFIGS.items():
        ledfx.config.scenes[scene_id] = Scene.model_validate(config)
    if name == "bad_entries":
        ledfx.config.scenes["bad-entries"] = Scene.model_validate(BAD_ENTRIES)
    if name == "gone_type":
        ledfx.config.scenes["gone"] = Scene.model_validate(GONE_TYPE)
    if name == "matched_presets":
        ledfx.config.user_presets["rainbow"] = dict(PRESETS_OF_RAINBOW)
        for scene_id, config in MATCHED_SCENES.items():
            ledfx.config.scenes[scene_id] = Scene.model_validate(config)
        # Every setting of the preset "partial", as a snapshot of it holds.
        ledfx.config.scenes["filled"].virtuals[
            "dj bird"
        ].config = ledfx.effects.validate_config("rainbow", {"speed": 0.25}).as_dict()
    if name == "stored_effect":
        # GET /api/config dumps every key in set order: keep only the virtuals.
        monkeypatch.setattr("ledfx.api.config.CONFIG_KEYS", frozenset({"virtuals"}))
    if name == "safe_mode":
        enter_safe_mode(ledfx)
    records = await replay(build_app(ledfx, ENDPOINTS), SCENARIOS[name])
    check("scenes", name, records)


def test_every_golden_has_a_scenario() -> None:
    if not updating():
        assert golden_names("scenes") == set(SCENARIOS)
