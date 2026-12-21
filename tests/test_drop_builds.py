"""What every Drop Pulse build style keeps to, whatever it looks like. A new
module in ledfx/effects/drop_builds is run through all of this by being there;
what is its own goes in tests/test_drop_build_<name>.py."""

import json
import logging
from types import SimpleNamespace

import numpy as np
import pytest

from ledfx.configuration.schema import export_schema, legacy_schema
from ledfx.effects import drop_builds
from ledfx.effects.audio import (
    SECTION_BREAKDOWN,
    SECTION_BUILDUP,
    SECTION_DROP,
    SongSection,
)
from ledfx.effects.drop_pulse import DropPulse
from tests.drop_pulse_helpers import (
    DROP,
    banded_melbank,
    flat_melbank,
    make_data,
    make_effect,
    most_flashes,
    play,
    run,
    uneven_times,
)

STYLES = drop_builds.styles()
RISER = SongSection(SECTION_BUILDUP, 0.6, 0.6, False)
HIT = SongSection(SECTION_DROP, 0.9, 0.0, True)


def test_the_default_style_is_there_and_first() -> None:
    assert STYLES[0] == drop_builds.DEFAULT == DropPulse.Config().build_style


@pytest.mark.parametrize("name", STYLES)
def test_the_settings_page_offers_every_style(name: str) -> None:
    assert name in legacy_schema(DropPulse.Config)["properties"]["build_style"]["enum"]


def test_the_exported_schema_does_not_list_the_styles() -> None:
    """So that adding one changes no generated file."""
    field = export_schema(DropPulse.Config)["properties"]["build_style"]
    assert field["type"] == "string" and "enum" not in field
    assert not [s for s in STYLES[1:] if s in json.dumps(field)]


def test_a_style_this_ledfx_does_not_have_plays_as_the_default(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="ledfx.effects.drop_builds"):
        effect = make_effect(monkeypatch, build_style="from_a_newer_ledfx")
    assert type(effect.style) is type(
        drop_builds.create(drop_builds.DEFAULT, effect.idx)
    )
    assert "from_a_newer_ledfx" in caplog.text


@pytest.mark.parametrize("name", STYLES)
def test_a_changed_setting_changes_the_style(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    effect = make_effect(monkeypatch)
    effect.config = DropPulse.Config(build_style=name)
    run(effect, make_data(RISER))
    assert type(effect.style).__module__.endswith(f".{name}")


# fps None: as unevenly as in a real run
@pytest.mark.parametrize(
    ("n", "rows", "fps"),
    [(1, 1, 60), (30, 1, None), (144, 1, 90), (300, 1, None), (256, 16, None)],
)
@pytest.mark.parametrize("name", STYLES)
def test_a_restless_song_flashes_large_areas_at_most_three_times_a_second(
    monkeypatch: pytest.MonkeyPatch, name: str, n: int, rows: int, fps: int | None
) -> None:
    """At 200 bpm, the level jumping, a kick and a snare several times a second:
    a build, a drop, a breakdown, a build and a drop. In a real run frames also
    reach the LEDs up to 10 ms late, and one in fifty is lost."""
    effect = make_effect(monkeypatch, n, rows, build_style=name)
    rng = np.random.default_rng(1)
    calm = SongSection(SECTION_BREAKDOWN, 0.2, 0.0, False)
    parts = [(RISER, 360), (HIT, 1), (DROP, 200), (calm, 300), (RISER, 360), (HIT, 1)]
    song = [section for section, blocks in [*parts, (DROP, 200)] for _ in range(blocks)]

    def heard(i: int) -> SimpleNamespace:
        low = 0.0 if song[i] is calm else float(rng.choice([0.05, 0.9]))
        bands = np.r_[np.full(10, low), rng.uniform(0, 0.8, 22)]
        effect.melbank = banded_melbank(bands)
        beat, kick, snare = i % 18 == 0, i % 9 == 0, i % 5 == 0
        return make_data(song[i], beat=beat, kick=kick, snare=snare)

    if fps:
        drawn = np.array(play(effect, len(song), heard, fps))
        most = most_flashes(drawn, fps, rows)
    else:
        pace = np.random.default_rng(n)
        at, shown, kept = uneven_times(pace, 2 * len(song), late=0.01, lost=0.02)
        drawn = np.array(play(effect, len(song), heard, times=at))
        shown, kept = shown[: len(drawn)], kept[: len(drawn)]
        most = most_flashes(drawn[kept], rows=rows, times=shown[kept])
    assert drawn.shape[1:] == (n, 3) and np.isfinite(drawn).all()
    assert drawn.min() >= 0 and drawn.max() <= 255
    assert 1 <= most <= 3


def _up_to_a_drop(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    bpm: int,
    late: int = 1,
    riser: float = 0.8,
    n: int = 256,
) -> tuple[np.ndarray, np.ndarray, list[int]]:
    """A 64-beat build whose riser climbs to riser, and four beats or two seconds
    of the drop that lands late blocks after its last one: the frames of each, 60
    a second, and the drop's kicks, by frame."""
    effect = make_effect(monkeypatch, n, build_style=name)
    beats = [round(k * 3600 / bpm) for k in range(65)]
    kicks = beats[:5]

    def rising(i: int) -> SimpleNamespace:
        on = any(0 <= i - beat < 4 for beat in beats)
        effect.melbank = flat_melbank(0.6 if on else 0.15)
        section = SongSection(SECTION_BUILDUP, 0.6, min(riser, i / 1800), False)
        return make_data(section, beat=i in beats, kick=False)

    def dropped(i: int) -> SimpleNamespace:
        effect.melbank = flat_melbank(
            0.9 if any(0 <= i - k < 5 for k in kicks) else 0.1
        )
        return make_data(DROP if i else HIT, beat=i in kicks, kick=i in kicks)

    build = play(effect, beats[-1] + late, rising)
    drop = play(effect, max(120, kicks[-1]), dropped)
    return np.array(build), np.array(drop), kicks


@pytest.mark.parametrize("bpm", [120, 128, 150, 171])
@pytest.mark.parametrize("name", STYLES)
def test_the_drop_is_brighter_than_the_build_and_hits_the_whole_strip(
    monkeypatch: pytest.MonkeyPatch, name: str, bpm: int
) -> None:
    build, drop, _ = _up_to_a_drop(monkeypatch, name, bpm)
    assert (drop[0].min(-1) > 200).all()  # all of it white, a frame after a beat
    # the LED level, two seconds each side: the rig's "drop impact"
    before, after = (x.max(-1).mean() / 255 for x in (build[-120:], drop[:120]))
    assert after > before


@pytest.mark.parametrize(
    ("bpm", "late", "riser", "n"),
    [
        (80, 1, 0.8, 256),
        (120, 1, 0.1, 256),
        (128, 5, 0.8, 30),
        (140, 9, 0.1, 256),
        (150, 1, 0.1, 30),
        (165, 1, 0.8, 256),
        (171, 5, 0.1, 30),
        (180, 1, 0.8, 256),
    ],
)
@pytest.mark.parametrize("name", STYLES)
def test_the_build_leaves_the_drop_all_its_kicks(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    bpm: int,
    late: int,
    riser: float,
    n: int,
) -> None:
    """FlashGuard would hold a kick back if the style had just used up its flash,
    wherever in the beat the drop lands and however far the riser got."""
    _, drop, kicks = _up_to_a_drop(monkeypatch, name, bpm, late, riser, n)
    level = drop.max(-1).mean(1)
    peaks = [level[k:][:6].max() for k in kicks[1:4]]
    assert min(peaks) > 0.7 * max(peaks)
