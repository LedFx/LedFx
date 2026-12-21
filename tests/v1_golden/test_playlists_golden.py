"""v1 goldens for the playlists family: /api/playlists and
/api/playlists/{id}.

Recorded before the handlers' logic moved into the PlaylistManager; every later
change must keep these bytes, except where a commit re-records a golden on
purpose and says so. Each golden ends with the playlists LedFx stored, the
startup playlist, and whether it asked for a save. Regenerate with:

    LEDFX_UPDATE_GOLDENS=1 uv run pytest tests/v1_golden -q

A clock of the test's own stands still but for STEP_MS before each request, and
every item lasts far longer than the test: the times in the answers are exact.
"""

import random
from collections.abc import AsyncIterator, Sequence
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from aiohttp import web
from aiohttp.typedefs import Handler

from ledfx.api import RestEndpoint
from ledfx.api.playlists import PlaylistsEndpoint
from ledfx.api.playlists_id import PlaylistEndpoint
from ledfx.playlists import PlaylistManager
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import enter_safe_mode
from tests.v1_golden.harness import (
    Raw,
    Step,
    build_app,
    check,
    golden_names,
    replay,
    updating,
)

ENDPOINTS: tuple[type[RestEndpoint], ...] = (PlaylistsEndpoint, PlaylistEndpoint)

P = "/api/playlists"
# Exact as a binary fraction of a second, so the answers have no rounding.
STEP_MS = 250
MINUTE = 60_000

CONFIG: dict[str, object] = {
    "scenes": {
        scene_id: {"name": scene_id.title(), "virtuals": {}}
        for scene_id in ("dawn", "noon", "dusk")
    },
    "playlists": {
        "day": {
            "id": "day",
            "name": "Day",
            "items": [
                {"scene_id": "dawn", "duration_ms": MINUTE},
                {"scene_id": "noon"},
                {"scene_id": "dusk", "duration_ms": 3 * MINUTE},
            ],
            "default_duration_ms": 2 * MINUTE,
        },
        "mixed": {
            "id": "mixed",
            "name": "Mixed",
            "items": [
                {"scene_id": "dawn", "duration_ms": MINUTE},
                {"scene_id": "noon", "duration_ms": 2 * MINUTE},
            ],
            "mode": "shuffle",
            "timing": {
                "jitter": {"enabled": True, "factor_min": 2.0, "factor_max": 2.0}
            },
            "tags": ["party"],
            "image": None,
        },
        # No items means every scene.
        "all": {
            "id": "all",
            "name": "All",
            "items": [],
            "default_duration_ms": MINUTE,
        },
    },
    "startup_playlist_id": "day",
}
NO_SCENES: dict[str, object] = {**CONFIG, "scenes": {}}


def do(action: str, **fields: object) -> Step:
    return ("PUT", P, {"action": action, **fields})


STATE = do("state")
GET_ALL: Step = ("GET", P, None)
GET_DAY: Step = ("GET", f"{P}/day", None)

SCENARIOS: dict[str, list[Step]] = {
    "read": [
        GET_ALL,
        GET_DAY,
        ("GET", f"{P}/mixed", None),
        # Found by its id exactly as given.
        ("GET", f"{P}/Day", None),
        ("GET", f"{P}/nope", None),
        STATE,
    ],
    # POST without an id creates a playlist, under an id made from its name.
    "create": [
        ("POST", P, {"name": "Night Show", "items": [{"scene_id": "dusk"}]}),
        # Another name that gives the same id.
        ("POST", P, {"name": "Night, show!", "items": []}),
        ("POST", P, {"name": "Empty id", "id": "", "items": []}),
        (
            "POST",
            P,
            {
                "name": "Everything",
                "items": [{"scene_id": "dawn", "duration_ms": 500}],
                "default_duration_ms": 700,
                "mode": "shuffle",
                "timing": {
                    "jitter": {"enabled": True, "factor_min": 0.5, "factor_max": 1.5}
                },
                "tags": ["a", 1],
                "image": "image.png",
                "not_a_setting": True,
            },
        ),
        # A scene that does not exist is not refused.
        ("POST", P, {"name": "Ghosts", "items": [{"scene_id": "ghost"}]}),
        # An id of the client's own, for a playlist that does not exist yet.
        ("POST", P, {"id": "My Own", "name": "Own", "items": []}),
        GET_ALL,
    ],
    "create_refused": [
        ("POST", P, {}),
        ("POST", P, {"name": 5, "items": []}),
        ("POST", P, {"name": "", "items": []}),
        ("POST", P, {"name": "   ", "items": []}),
        ("POST", P, {"name": "No items"}),
        ("POST", P, {"name": "Bad items", "items": "dawn"}),
        ("POST", P, {"name": "No scene", "items": [{"duration_ms": 1000}]}),
        ("POST", P, {"name": "Short", "items": [{"scene_id": "a", "duration_ms": 9}]}),
        ("POST", P, {"name": "Short", "items": [], "default_duration_ms": 499}),
        ("POST", P, {"name": "Mode", "items": [], "mode": "backwards"}),
        (
            "POST",
            P,
            {
                "name": "Jitter",
                "items": [],
                "timing": {"jitter": {"factor_min": 2, "factor_max": 1}},
            },
        ),
        ("POST", P, {"id": 5, "name": "Five", "items": []}),
        # A name another playlist has, ignoring case and surrounding spaces.
        ("POST", P, {"name": " day ", "items": []}),
        ("POST", P, Raw("{not json")),
        ("POST", P, []),
        GET_ALL,
    ],
    # POST with an id replaces all of it: what is left out gets its default.
    "replace": [
        ("POST", P, {"id": "mixed", "name": "MIXED", "items": []}),
        ("GET", f"{P}/mixed", None),
        ("POST", P, {"id": "mixed", "name": "Day", "items": []}),
        ("POST", P, {"id": "mixed", "items": []}),
        ("POST", P, {"id": "mixed", "name": "Mixed"}),
        ("GET", f"{P}/mixed", None),
    ],
    "delete": [
        ("DELETE", P, {"id": "day"}),
        ("DELETE", P, {"id": "day"}),
        ("DELETE", P, {}),
        ("DELETE", P, {"id": 5}),
        ("DELETE", P, Raw("{not json")),
        ("DELETE", P, None),
        ("DELETE", f"{P}/mixed", None),
        ("DELETE", f"{P}/mixed", None),
        GET_ALL,
    ],
    "player": [
        do("start", id="day"),
        STATE,
        do("pause"),
        STATE,
        do("pause"),
        STATE,
        do("resume"),
        STATE,
        do("next"),
        STATE,
        do("next"),
        STATE,
        # Past the last item: the first again, and back.
        do("next"),
        STATE,
        do("prev"),
        STATE,
        do("stop"),
        STATE,
        do("stop"),
    ],
    # The next scene starts, and its time left stands still until the resume.
    "player_next_while_paused": [
        do("start", id="day"),
        do("pause"),
        do("next"),
        STATE,
        STATE,
        do("resume"),
        STATE,
    ],
    "player_idle": [
        do("pause"),
        do("resume"),
        do("next"),
        do("prev"),
        do("stop"),
        STATE,
    ],
    # The playlist's own mode and timing, then those of the start.
    "start_options": [
        do("start", id="mixed"),
        STATE,
        do("start", id="mixed", mode="sequence"),
        STATE,
        do("start", id="mixed", timing={}),
        STATE,
        do(
            "start",
            id="day",
            mode="shuffle",
            timing={"jitter": {"enabled": True, "factor_min": 3, "factor_max": 3}},
        ),
        STATE,
        do("start", id="day", mode=None, timing=None),
        STATE,
        # Every scene.
        do("start", id="all"),
        STATE,
    ],
    "start_refused": [
        do("start", id="day"),
        do("start"),
        do("start", id=""),
        do("start", id=5),
        do("start", id="nope"),
        do("start", id="mixed", mode="backwards"),
        do("start", id="mixed", mode=5),
        do("start", id="mixed", timing=5),
        do("start", id="mixed", timing={"jitter": {"factor_min": 2, "factor_max": 1}}),
        # The one that was playing still is.
        STATE,
    ],
    "start_without_scenes": [
        do("start", id="day"),
        do("start", id="all"),
        STATE,
    ],
    "bad_action": [
        do("dance"),
        ("PUT", P, {}),
        ("PUT", P, {"action": ""}),
        ("PUT", P, {"action": 5}),
        ("PUT", P, Raw("{not json")),
        ("PUT", P, []),
    ],
    # A change to a playlist that is playing counts at once. Its scene is gone
    # from the list, so the next one starts.
    "replace_while_playing": [
        do("start", id="day"),
        (
            "POST",
            P,
            {
                "id": "day",
                "name": "Day",
                "items": [{"scene_id": "dusk", "duration_ms": 5 * MINUTE}],
                "default_duration_ms": 4 * MINUTE,
                "mode": "shuffle",
                "timing": {
                    "jitter": {"enabled": True, "factor_min": 2, "factor_max": 2}
                },
            },
        ),
        STATE,
        do("next"),
        STATE,
        do("next"),
        do("next"),
        STATE,
        do("start", id="day"),
        STATE,
    ],
    "delete_while_playing": [
        do("start", id="day"),
        ("DELETE", P, {"id": "mixed"}),
        STATE,
        ("DELETE", P, {"id": "day"}),
        STATE,
        do("resume"),
    ],
    # v1 refuses only a start. The rest changes what LedFx holds until it stops,
    # and the store writes none of it.
    "safe_mode": [
        do("start", id="day"),
        ("POST", P, {"name": "Night", "items": []}),
        ("DELETE", P, {"id": "mixed"}),
        do("stop"),
        STATE,
        GET_ALL,
    ],
}


class Clock:
    """Stands in for the time module in ledfx.playlists."""

    def __init__(self) -> None:
        self.now_ms = 1_000_000

    def monotonic(self) -> float:
        return self.now_ms / 1000


def backwards(population: Sequence[int], k: int) -> list[int]:
    """Stands in for random.sample: a shuffle that is the same each time."""
    assert k == len(population)
    return list(reversed(population))


def first_place(first: int, _last: int) -> int:
    """Stands in for random.randint."""
    return first


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr("ledfx.playlists.time", clock)
    monkeypatch.setattr(
        "ledfx.playlists.random",
        SimpleNamespace(sample=backwards, uniform=random.uniform),
    )
    monkeypatch.setattr(
        "ledfx.playlist_order.random",
        SimpleNamespace(sample=backwards, randint=first_place),
    )
    return clock


@pytest.fixture
async def ledfx(request: pytest.FixtureRequest) -> AsyncIterator[MagicMock]:
    """A fake core with the real PlaylistManager. Its scenes are only named:
    what a scene does as it starts is the scenes family's."""
    core = fake_ledfx(request.param)
    core.playlists = PlaylistManager(core)
    yield core
    await core.playlists.stop()


def app_on(clock: Clock, ledfx: MagicMock) -> web.Application:
    """v1's playlists, with STEP_MS passing before each request."""

    @web.middleware
    async def let_time_pass(
        request: web.Request, handler: Handler
    ) -> web.StreamResponse:
        clock.now_ms += STEP_MS
        return await handler(request)

    app = build_app(ledfx, ENDPOINTS)
    app.middlewares.append(let_time_pass)
    return app


@pytest.mark.parametrize(
    ("name", "ledfx"),
    [
        (name, NO_SCENES if name == "start_without_scenes" else CONFIG)
        for name in sorted(SCENARIOS)
    ],
    indirect=["ledfx"],
    ids=sorted(SCENARIOS),
)
async def test_v1_playlists_family_is_unchanged(
    name: str, ledfx: MagicMock, clock: Clock
) -> None:
    if name == "safe_mode":
        enter_safe_mode(ledfx)
    records = await replay(app_on(clock, ledfx), SCENARIOS[name])
    config = ledfx.config
    records.append(
        {
            "stored": {
                playlist_id: playlist.model_dump(mode="json")
                for playlist_id, playlist in config.playlists.items()
            },
            "startup_playlist_id": config.startup_playlist_id,
            "save_requested": ledfx.config_store.request_save.called,
        }
    )
    check("playlists", name, records)


def test_every_golden_has_a_scenario() -> None:
    if not updating():
        assert golden_names("playlists") == set(SCENARIOS)
