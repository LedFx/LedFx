"""v1 goldens for /api/now-playing: what plays, and the settings.

Recorded before v2 got the same; every later change must keep these bytes,
except where a commit re-records a golden on purpose and says so. Regenerate
with:

    LEDFX_UPDATE_GOLDENS=1 uv run pytest tests/v1_golden -q
"""

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ledfx.api.now_playing import NowPlayingEndpoint
from ledfx.nowplaying.models import ArtworkReference, NowPlayingState, TrackMetadata
from ledfx.nowplaying.service import NowPlayingService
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

NOW_PLAYING = "/api/now-playing"
READ: Step = ("GET", NOW_PLAYING, None)
SAFE = "linear-gradient(90deg, rgb(10, 0, 0) 0%, rgb(0, 0, 10) 100%)"
PUNCHY = "linear-gradient(90deg, rgb(20, 0, 0) 0%, rgb(0, 0, 20) 100%)"


def put(section: str, value: object) -> Step:
    return ("PUT", NOW_PLAYING, {section: value})


def playing() -> NowPlayingState:
    """A track with its cover."""
    return NowPlayingState(
        active_source_id="sendspin",
        metadata=TrackMetadata(
            source_id="sendspin",
            title="Song",
            artist="Artist",
            album="Album",
            track_id="track-1",
            artwork_url="https://music.example/a.png",
            updated_at=1000.0,
        ),
        artwork=ArtworkReference(
            source_id="sendspin",
            url="https://music.example/a.png",
            cache_key="/config/assets/now_playing/now_playing.png",
            content_type="image/png",
            hash="0123456789abcdef",
            width=64,
            height=64,
            gradients={
                "led_safe": {"gradient": SAFE},
                "led_punchy": {"gradient": PUNCHY},
            },
        ),
        current_gradient=PUNCHY,
        updated_at=1001.5,
    )


SCENARIOS: dict[str, list[Step]] = {
    "read": [READ],
    "read_playing": [READ],
    "change": [
        put("gradient", {"enabled": True, "virtual_ids": ["dj bird"]}),
        put("track_text", {"duration": 5, "preset": "reset"}),
        put("album_art", {"enabled": False}),
        (
            "PUT",
            NOW_PLAYING,
            {"gradient": {"variant": "led_max"}, "album_art": {"duration": 0}},
        ),
        # Ids of virtuals that don't exist are kept.
        put("album_art", {"virtual_ids": ["ghost"]}),
        ("PUT", NOW_PLAYING, {}),
        READ,
    ],
    "change_playing": [put("gradient", {"variant": "led_safe"}), READ],
    "odd_values": [
        put("no_such_section", {"enabled": True}),
        put("gradient", {"no_such_setting": 1}),
        put("track_text", {"duration": "7"}),
        READ,
    ],
    "refused": [
        put("gradient", {"variant": "loud"}),
        put("gradient", {"enabled": "perhaps"}),
        put("track_text", {"duration": 61}),
        put("album_art", {"duration": -1}),
        put("album_art", {"virtual_ids": "dj bird"}),
        put("gradient", 5),
        put("gradient", None),
        ("PUT", NOW_PLAYING, Raw("{not json")),
        READ,
    ],
    # v1 changes a config that can't be saved.
    "safe_mode": [put("album_art", {"enabled": False}), READ],
}


@pytest.fixture
def ledfx(tmp_path: Path) -> MagicMock:
    ledfx = fake_ledfx()
    ledfx.config_dir = str(tmp_path)
    ledfx.now_playing = NowPlayingService(ledfx)
    return ledfx


@pytest.mark.parametrize("name", sorted(SCENARIOS))
async def test_v1_now_playing_is_unchanged(name: str, ledfx: MagicMock) -> None:
    if name in ("read_playing", "change_playing"):
        ledfx.now_playing._state = playing()
    if name == "safe_mode":
        enter_safe_mode(ledfx)

    records = await replay(build_app(ledfx, (NowPlayingEndpoint,)), SCENARIOS[name])

    check("now_playing", name, records)


def test_every_golden_has_a_scenario() -> None:
    if not updating():
        assert golden_names("now_playing") == set(SCENARIOS)
