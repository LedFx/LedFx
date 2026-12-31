"""Saved melbank settings never stop the audio, and with it LedFx, from starting.

A setting it can't run with goes back to its default, with a warning that names
it. The value stays in the quarantine file, and every other setting is kept."""

import json
import logging
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.models import LedFxConfig, MelbanksConfig
from ledfx.configuration.store import QUARANTINE_FILE_NAME, ConfigStore
from ledfx.effects.audio import AudioAnalysisSource
from ledfx.effects.melbank import Melbanks
from tests.test_melbank_live_change import (
    bands_read,
    core,
    listening_effect,
    play_a_block,
    playing_source,
)

__all__ = ["core"]  # a fixture

DEFAULT_MAXIMA = LedFxConfig().melbanks.max_frequencies


def melbank(name: str, low: int, high: int) -> dict[str, object]:
    config = {"name": name, "min_frequency": low, "max_frequency": high}
    return {"id": name, "config": config}


BASS, MIDS, HIGHS = (
    melbank("bass", 20, 350),
    melbank("mids", 20, 2000),
    melbank("highs", 20, 15000),
)


@pytest.fixture(autouse=True)
def no_audio_subscriber_fails(caplog: pytest.LogCaptureFixture) -> Iterator[None]:
    """The audio thread logs what its subscribers raise, and goes on."""
    yield
    errors = [r for r in caplog.get_records("call") if r.levelno >= logging.ERROR]
    assert [r for r in errors if r.name == "ledfx.effects.audio"] == []


def start_with(
    core: MagicMock, saved: dict[str, object], config_dir: Path
) -> AudioAnalysisSource:
    """Load a saved config as LedFx does when it starts, then start the audio
    with an effect that listens to the melbanks. Returns the audio source."""
    (config_dir / "config.json").write_text(
        json.dumps({"global_brightness": 0.5, **saved})
    )
    store = ConfigStore.load(str(config_dir))
    assert store.error is None  # no safe mode
    assert store.data.global_brightness == 0.5
    core.config.melbanks = store.data.melbanks
    core.config.melbank_collection = store.data.melbank_collection

    source = playing_source(core)
    effect = listening_effect(core, source)
    for _ in range(Melbanks.UNREAD_INTERVAL):  # so each melbank is computed
        play_a_block(source)
    bands_read(source, effect)
    return source


def test_a_missing_melbank_brings_the_default_ones_back(
    core: MagicMock, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    for collection in ([BASS], [BASS, HIGHS]):
        start_with(
            core,
            {"melbank_collection": collection, "melbanks": {"samples": 30}},
            tmp_path,
        )

        built = core.config.melbank_collection
        assert [entry.config.max_frequency for entry in built] == [*DEFAULT_MAXIMA]
        assert core.config.melbanks.samples == 30
        assert "melbank_collection" in caplog.text
        kept = (tmp_path / QUARANTINE_FILE_NAME).read_text().splitlines()
        record = json.loads(kept[-1])
        assert (record["path"], record["value"]) == ("melbank_collection", collection)


@pytest.mark.parametrize(
    "maxima", [[], [500], [350, 2000], [0, 2000, 15000], [20, 2000, 15000]]
)
def test_unusable_maxima_go_back_to_the_defaults(
    core: MagicMock,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    maxima: list[int],
) -> None:
    melbanks = {"max_frequencies": maxima, "samples": 30, "coeffs_type": "mel"}

    start_with(core, {"melbanks": melbanks}, tmp_path)

    assert core.config.melbanks.max_frequencies == DEFAULT_MAXIMA
    assert core.config.melbanks.samples == 30
    assert "melbanks.max_frequencies" in caplog.text


def test_melbanks_without_bands_go_back_to_the_default(
    core: MagicMock, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    start_with(core, {"melbanks": {"samples": 0, "peak_isolation": 0.5}}, tmp_path)

    assert core.config.melbanks.samples == MelbanksConfig().samples
    assert core.config.melbanks.peak_isolation == 0.5
    assert "melbanks.samples" in caplog.text


@pytest.mark.parametrize("coeffs_type", ["matt_mel", "mel"])
@pytest.mark.parametrize("high", [3000, 9000])
def test_a_melbank_that_ends_where_it_begins_goes_up_to_the_top(
    core: MagicMock,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    coeffs_type: str,
    high: int,
) -> None:
    start_with(
        core,
        {
            "melbank_collection": [BASS, MIDS, melbank("highs", 9000, high)],
            "melbanks": {"coeffs_type": coeffs_type},
        },
        tmp_path,
    )

    highs = core.config.melbank_collection[2]
    assert (highs.id, highs.config.min_frequency) == ("highs", 9000)
    assert highs.config.max_frequency == 15000
    assert "melbank_collection.2.config.max_frequency" in caplog.text


@pytest.mark.parametrize("coeffs_type", ["matt_mel", "mel"])
def test_a_melbank_that_begins_at_the_top_begins_at_the_bottom(
    core: MagicMock,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    coeffs_type: str,
) -> None:
    """Not even the default maximum is above it, so the minimum gives way."""
    collection = [BASS, MIDS, melbank("highs", 15000, 15000)]
    melbanks = {"coeffs_type": coeffs_type}

    start_with(core, {"melbank_collection": collection, "melbanks": melbanks}, tmp_path)

    assert [entry.id for entry in core.config.melbank_collection] == [
        "bass",
        "mids",
        "highs",
    ]
    highs = core.config.melbank_collection[2].config
    assert (highs.min_frequency, highs.max_frequency) == (20, 15000)
    assert "melbank_collection.2.config.min_frequency" in caplog.text


@pytest.mark.parametrize("top", [12000, 9999, 500, 21])
def test_the_highs_may_end_anywhere(core: MagicMock, tmp_path: Path, top: int) -> None:
    """Also below the frequencies that the virtual and freq_power ask for."""
    start_with(core, {"melbanks": {"max_frequencies": [350, 2000, top]}}, tmp_path)

    assert core.config.melbanks.max_frequencies == (350, 2000, top)
    assert not (tmp_path / QUARANTINE_FILE_NAME).exists()


@pytest.mark.parametrize(
    ("collection", "maxima"),
    [
        ([BASS, MIDS, melbank("more", 20, 5000), HIGHS], [350, 2000, 15000]),
        ([BASS, MIDS, melbank("highs", 20, 9000)], [350, 2000, 9000, 15000]),
    ],
)
def test_the_stored_melbanks_need_not_match_the_maxima(
    core: MagicMock,
    tmp_path: Path,
    collection: list[dict[str, object]],
    maxima: list[int],
) -> None:
    source = start_with(
        core,
        {"melbank_collection": collection, "melbanks": {"max_frequencies": maxima}},
        tmp_path,
    )

    assert len(core.config.melbank_collection) == len(collection)
    # Each one there is can be read, and holds this block.
    melbanks = source.melbanks
    for index in range(len(collection)):
        melbanks.want(index)
        assert melbanks.melbanks[index].any()
    assert len(melbanks.melbanks) == len(collection)
