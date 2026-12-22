"""v1 goldens for saved colours and gradients, and for the settings of effects
that hold one.

Recorded before the collections became a manager; every later change must
keep these bytes, except where a commit re-records a golden on purpose and
says so. Regenerate with:

    LEDFX_UPDATE_GOLDENS=1 uv run pytest tests/v1_golden -q

Each golden ends with what is stored afterwards, how often a save was asked
for, and how many colors_updated events were fired.
"""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.api import RestEndpoint
from ledfx.api.colors import ColorEndpoint
from ledfx.api.colors_delete import ColorDeleteEndpoint
from ledfx.api.effects import EffectsEndpoint
from ledfx.api.virtual_effects import EffectsEndpoint as VirtualEffectsEndpoint
from ledfx.events import ColorsUpdatedEvent
from tests.test_utilities.palette import (
    saved_colors,
    saved_gradients,
    values_by_name,
)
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
    ColorEndpoint,
    ColorDeleteEndpoint,
    EffectsEndpoint,
    VirtualEffectsEndpoint,
)

COLORS = "/api/colors"
EFFECTS = "/api/effects"
BIRD_EFFECT = "/api/virtuals/dj%20bird/effects"

DAWN = "linear-gradient(90deg, #ff0000 0%, #ffff00 100%)"
DUSK = "linear-gradient(90deg, #0000ff 0%, #800080 100%)"


def start(effect_type: str, **settings: object) -> Step:
    return ("POST", BIRD_EFFECT, {"type": effect_type, "config": settings})


def change(effect_type: str, **settings: object) -> Step:
    return ("PUT", BIRD_EFFECT, {"type": effect_type, "config": settings})


SCENARIOS: dict[str, list[Step]] = {
    "read": [("GET", COLORS, None)],
    "save": [
        ("POST", COLORS, {"Night": DUSK, "sky": "#87ceeb"}),
        # A name that is there already: its value is replaced.
        ("POST", COLORS, {"mine": "#ffffff"}),
        ("POST", COLORS, {"Dawn": DUSK}),
        # The value decides which of the two it is, so one name can be both.
        ("POST", COLORS, {"mine": DAWN}),
        # Names are told apart by capitals, and kept as they are.
        ("POST", COLORS, {"MINE": "#000001", " mine ": "#000002", "": "#000003"}),
        # A built-in gradient's name is a gradient; a CSS colour is a colour.
        ("POST", COLORS, {"party": "Dancefloor"}),
        ("POST", COLORS, {"tomato": "rgb(255, 99, 71)"}),
        # Only names of its own kind are taken.
        ("POST", COLORS, {"Rainbow": "#010101", "red": DAWN}),
        ("POST", COLORS, {"Rainbow": DAWN}),
        ("POST", COLORS, {"ok": "#ffffff", "red": "#010101"}),
        ("POST", COLORS, {"css": "linear-gradient(nonsense)"}),
        ("POST", COLORS, {}),
        ("POST", COLORS, []),
        ("POST", COLORS, Raw("null")),
        ("POST", COLORS, Raw("{not json")),
        ("GET", COLORS, None),
    ],
    "delete_listed": [
        ("DELETE", COLORS, ["mine", "Dawn"]),
        ("DELETE", COLORS, ["mine"]),
        # One that can't go keeps them all.
        ("DELETE", COLORS, ["other", "red"]),
        ("DELETE", COLORS, ["other", "Rainbow"]),
        ("DELETE", COLORS, ["other", "ghost"]),
        # A name that both have goes from both.
        ("DELETE", COLORS, ["both"]),
        # A built-in colour's name is free for a gradient, which can go.
        ("POST", COLORS, {"red": DAWN}),
        ("DELETE", COLORS, ["red"]),
        ("DELETE", COLORS, []),
        ("DELETE", COLORS, [5]),
        ("DELETE", COLORS, {"mine": 1}),
        ("DELETE", COLORS, Raw("{not json")),
        ("GET", COLORS, None),
    ],
    "delete_one": [
        ("DELETE", f"{COLORS}/mine", None),
        ("DELETE", f"{COLORS}/mine", None),
        ("DELETE", f"{COLORS}/Dawn", None),
        ("DELETE", f"{COLORS}/red", None),
        ("DELETE", f"{COLORS}/Rainbow", None),
        # The colour goes first, then the gradient.
        ("DELETE", f"{COLORS}/both", None),
        ("DELETE", f"{COLORS}/both", None),
        # Here the built-in colour hides the user's gradient, which stays.
        ("POST", COLORS, {"red": DAWN}),
        ("DELETE", f"{COLORS}/red", None),
        ("GET", COLORS, None),
    ],
    # The changes count until LedFx stops.
    "safe_mode": [
        ("POST", COLORS, {"new": "#123456", "mine": "#ffffff"}),
        ("DELETE", COLORS, ["other"]),
        ("DELETE", f"{COLORS}/Dawn", None),
        ("GET", COLORS, None),
    ],
    "in_effects": [
        start("single_color", color="green-forest"),
        change("single_color", color="mine"),
        change("single_color", color="tomato"),
        change("single_color", color="col_0123456789"),
        start("rainbow", background_color="Dawn"),
        start("gradient", gradient="Dancefloor"),
        change("gradient", gradient="Dawn"),
        change("gradient", gradient="dancefloor"),
        change("gradient", gradient="red"),
        change("gradient", gradient=DAWN),
    ],
    # A light that was given a saved gradient follows it, and holds it. A client
    # sees the value, and sends it back.
    "linked": [
        start("gradient"),
        ("PUT", EFFECTS, {"action": "apply_global", "gradient": "Dawn"}),
        change("gradient", gradient=DAWN, brightness=0.5),
        ("POST", COLORS, {"Dawn": DUSK}),
        ("GET", BIRD_EFFECT, None),
        ("DELETE", f"{COLORS}/Dawn", None),
        ("DELETE", COLORS, ["mine", "Dawn"]),
        # Another effect, and back to the settings the light last used.
        start("rainbow"),
        ("POST", BIRD_EFFECT, {"type": "gradient"}),
        ("DELETE", f"{COLORS}/Dawn", None),
        change("gradient", gradient=DAWN),
        ("DELETE", f"{COLORS}/Dawn", None),
        ("GET", BIRD_EFFECT, None),
    ],
    "apply_global": [
        start("gradient"),
        ("PUT", EFFECTS, {"action": "apply_global", "gradient": "Dawn"}),
        ("GET", BIRD_EFFECT, None),
        ("PUT", EFFECTS, {"action": "apply_global", "gradient": " Dancefloor "}),
        ("GET", BIRD_EFFECT, None),
        ("PUT", EFFECTS, {"action": "apply_global", "gradient": "ghost"}),
        ("PUT", EFFECTS, {"action": "apply_global", "background_color": "mine"}),
        ("PUT", EFFECTS, {"action": "apply_global", "background_color": "gold"}),
        ("GET", BIRD_EFFECT, None),
    ],
}


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


def _colors_updated_events(ledfx: MagicMock) -> int:
    fired = [call.args[0] for call in ledfx.events.fire_event.call_args_list]
    return sum(isinstance(event, ColorsUpdatedEvent) for event in fired)


@pytest.mark.parametrize("name", sorted(SCENARIOS))
async def test_v1_colors_are_unchanged(name: str, ledfx: MagicMock) -> None:
    ledfx.config.user_colors.update(
        saved_colors({"mine": "#010203", "other": "#040506", "both": "#070809"})
    )
    ledfx.config.user_gradients.update(saved_gradients({"Dawn": DAWN, "both": DUSK}))
    if name == "safe_mode":
        enter_safe_mode(ledfx)
    ledfx.config_store.request_save.reset_mock()
    records = await replay(build_app(ledfx, ENDPOINTS), SCENARIOS[name])
    records.append(
        {
            "user_colors": values_by_name(ledfx.config.user_colors),
            "user_gradients": values_by_name(ledfx.config.user_gradients),
            "saves": ledfx.config_store.request_save.call_count,
            "colors_updated": _colors_updated_events(ledfx),
        }
    )
    check("colors", name, records)


def test_every_golden_has_a_scenario() -> None:
    if not updating():
        assert golden_names("colors") == set(SCENARIOS)
