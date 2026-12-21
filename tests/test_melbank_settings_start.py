"""Saved melbank settings never stop the audio, and with it LedFx, from starting."""

import json
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.store import ConfigStore
from ledfx.effects.melbank import Melbanks
from tests.test_melbank_live_change import (
    bands_read,
    core,
    listening_effect,
    play_a_block,
    playing_source,
)

__all__ = ["core"]  # a fixture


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
    assert "Audio subscriber" not in caplog.text


def start_with(core: MagicMock, saved: dict[str, object], config_dir: Path) -> None:
    """Load a saved config as LedFx does when it starts, then start the audio
    with an effect that listens to the melbanks."""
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


@pytest.mark.parametrize("top", [12000, 9999, 500, 21])
def test_the_highs_may_end_anywhere(
    core: MagicMock, tmp_path: Path, caplog: pytest.LogCaptureFixture, top: int
) -> None:
    """Also below the frequencies that the virtual and freq_power ask for."""
    start_with(core, {"melbanks": {"max_frequencies": [350, 2000, top]}}, tmp_path)

    assert core.config.melbanks.max_frequencies == (350, 2000, top)
    assert "Quarantined" not in caplog.text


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
    start_with(
        core,
        {"melbank_collection": collection, "melbanks": {"max_frequencies": maxima}},
        tmp_path,
    )

    assert len(core.config.melbank_collection) == len(collection)
